"""The database connection pool (`DB_POOL_MAX_SIZE`), against real PostgreSQL connections and a real
gunicorn.

A pool cannot be shown with mocks: what matters is how many connections the *server* sees, when a
connection goes back, and what a request meets when the server has closed the ones in the pool. So
the first half of this file is small unit tests (what a refusal looks like), and the second half
starts the production server, `gunicorn -k gthread` with one worker and eight threads, in a
subprocess against the test database, with a pool of two (`pool_settings.py`; the only differences
from production are a 1.5-second wait for a connection instead of 10, and an `application_name` on
the connections so they can be counted), and talks to it over HTTP:

* a subprocess because the pool is a property of a server process, and because the test client
  never fires Django's request signals, which are what give a connection back;
* the requests are the real ones: the REST API (session cookie, `ATOMIC_REQUESTS`), the assistant
  endpoint (bearer key, not atomic), the health probe (answered by a middleware), and a photo
  streamed from the media directory.

A connection that is borrowed and never returned would show here as the third request in a row
being refused (the pool holds two), which is how the "back in the pool" tests are written: they
send more requests of one kind than the pool has connections, and all must be answered.
"""

import http.client
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
from django.conf import settings as django_settings
from django.db import OperationalError, connection
from django.http import HttpResponse, StreamingHttpResponse
from django.test import Client
from PIL import Image
from psycopg_pool import PoolTimeout

from apps.accounts import services as account_services
from apps.catalog.models import Committee, Location
from apps.core import dbpool
from apps.core.middleware import DatabasePoolMiddleware
from apps.inventory import services as inventory_services
from apps.inventory.models import Item
from apps.mcp.tests.conftest import modern, modern_headers

BACKEND = Path(__file__).resolve().parents[3]
POOL_SIZE = 2
THREADS = 8
APPLICATION_NAME = "lt-pool-test"
POOL_WAIT = 1.5  # what pool_settings.py makes the pool wait for a connection
PATIENCE = 20  # seconds before a test decides something is stuck
# What opening a connection to replace a dead one may add to a request. psycopg_pool's own check
# (unlike config.database.check_connection) pauses for at least 0.9 s after the second dead
# connection it meets, so this is what tells the two apart.
QUICK = 0.75


# --- What a refusal looks like (no server) --------------------------------------------------------


def _timeout_error():
    """What Django raises when the pool times out: an OperationalError caused by the pool's."""
    try:
        try:
            raise PoolTimeout("couldn't get a connection after 10.00 sec")
        except PoolTimeout as exc:
            raise OperationalError(*exc.args) from exc
    except OperationalError as wrapped:
        return wrapped


class TestRefusal:
    def test_a_pool_timeout_is_recognised_by_its_cause(self):
        assert dbpool.is_pool_timeout(_timeout_error())

    @pytest.mark.parametrize(
        "exc",
        [
            OperationalError("server closed the connection unexpectedly"),
            PoolTimeout("not wrapped by Django, so not a request's error"),
            RuntimeError("anything else"),
        ],
    )
    def test_nothing_else_is(self, exc):
        assert not dbpool.is_pool_timeout(exc)

    def test_the_answer_is_a_503_in_the_apis_own_shape(self):
        response = dbpool.busy_response()
        assert response.status_code == 503
        assert json.loads(response.content) == {
            "detail": dbpool.BUSY_MESSAGE,
            "code": dbpool.BUSY_CODE,
        }
        assert response["Retry-After"] == str(dbpool.RETRY_AFTER_SECONDS)
        assert response["Cache-Control"] == "no-store"

    def test_the_middleware_answers_for_a_view_that_got_no_connection(self):
        middleware = DatabasePoolMiddleware(lambda request: HttpResponse())
        response = middleware.process_exception(None, _timeout_error())
        assert response.status_code == 503

    def test_the_middleware_leaves_every_other_error_alone(self):
        middleware = DatabasePoolMiddleware(lambda request: HttpResponse())
        assert middleware.process_exception(None, RuntimeError("a bug")) is None
        assert middleware.process_exception(None, OperationalError("down")) is None


@pytest.mark.django_db
class TestStreamingRelease:
    """Without a pool nothing is given back early: the connection is Django's own, for reuse."""

    def test_without_a_pool_a_stream_keeps_the_persistent_connection(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        assert not connection.settings_dict["OPTIONS"].get("pool")
        before = connection.connection
        dbpool.release_before_streaming(StreamingHttpResponse(iter([b"x"])))
        assert connection.connection is before

    def test_a_response_held_in_memory_is_never_a_reason(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        before = connection.connection
        dbpool.release_before_streaming(HttpResponse(b"x"))
        assert connection.connection is before


# --- The real server ------------------------------------------------------------------------------


class Reply:
    def __init__(self, status, headers, body, seconds):
        self.status = status
        self.headers = headers
        self.body = body
        self.seconds = seconds

    def json(self):
        return json.loads(self.body)

    def __repr__(self):
        return f"<Reply {self.status} in {self.seconds:.2f}s {self.body[:200]!r}>"


class Server:
    """A running gunicorn, and the means to look at the connections it holds."""

    def __init__(self, port: int, dsn: str, log: Path):
        self.port = port
        self.dsn = dsn
        self.log = log

    def request(self, method, path, *, cookie=None, bearer=None, body=None, headers=None):
        started = time.monotonic()
        http_connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=PATIENCE)
        sent = dict(headers or {})
        if cookie:
            sent["Cookie"] = cookie
        if bearer:
            sent["Authorization"] = f"Bearer {bearer}"
        if body is not None:
            body = json.dumps(body)
            sent["Content-Type"] = "application/json"
        try:
            http_connection.request(method, path, body=body, headers=sent)
            response = http_connection.getresponse()
            data = response.read()
            return Reply(
                response.status, dict(response.getheaders()), data, time.monotonic() - started
            )
        finally:
            http_connection.close()

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def mcp(self, key, message):
        return self.request(
            "POST", "/api/mcp", bearer=key, body=message, headers=modern_headers(message)
        )

    def sql(self, statement, params=()):
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            return conn.execute(statement, params).fetchall()

    def backends(self):
        """(state,) of each of the server's own connections to the database."""
        return self.sql(
            "SELECT state FROM pg_stat_activity WHERE application_name = %s", [APPLICATION_NAME]
        )

    def count(self):
        return len(self.backends())

    def kill_connections(self):
        self.sql(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = %s",
            [APPLICATION_NAME],
        )

    def wait_for(self, condition, what, seconds=PATIENCE):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        raise AssertionError(
            f"Gave up waiting for {what}. Backends: {self.backends()}\n{self.tail()}"
        )

    def tail(self):
        return self.log.read_text(errors="replace")[-3000:]


class Sampler:
    """Counts the server's database connections every few milliseconds, and keeps the largest."""

    def __init__(self, server: Server):
        self.server = server
        self.maximum = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        with psycopg.connect(self.server.dsn, autocommit=True) as conn:
            while not self._stop.is_set():
                (count,) = conn.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s",
                    [APPLICATION_NAME],
                ).fetchone()
                self.maximum = max(self.maximum, count)
                time.sleep(0.01)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(PATIENCE)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="module")
def server(django_db_setup, tmp_path_factory):
    """gunicorn, one worker of eight threads, with a pool of two connections, on the test database.

    Started once for the module: starting Django takes a couple of seconds. The tests share it, and
    each leaves it as it found it (every request answered, nothing running)."""
    db = connection.settings_dict
    dsn = (
        f"postgres://{quote(db['USER'])}:{quote(db['PASSWORD'])}@{db['HOST']}:{db['PORT'] or 5432}"
        f"/{db['NAME']}"
    )
    media = tmp_path_factory.mktemp("pool-media")
    log = tmp_path_factory.mktemp("pool-log") / "gunicorn.log"
    port = _free_port()
    env = {name: value for name, value in os.environ.items() if not name.startswith("DB_")}
    env.update(
        DJANGO_SETTINGS_MODULE="apps.core.tests.pool_settings",
        PYTHONPATH=str(BACKEND),
        DATABASE_URL=dsn,
        DB_POOL_MAX_SIZE=str(POOL_SIZE),
        TEST_POOL_TIMEOUT=str(POOL_WAIT),
        DEBUG="true",
        MEDIA_BACKEND="filesystem",
        MEDIA_ROOT=str(media),
        SPA_DIST_DIR="",
        MCP_ENABLED="true",
        MCP_RATE_LIMIT_PER_MINUTE="0",
    )
    command = [
        sys.executable,
        "-m",
        "gunicorn",
        "--worker-class=gthread",
        "--workers=1",
        f"--threads={THREADS}",
        f"--bind=127.0.0.1:{port}",
        "--timeout=60",
        "--graceful-timeout=3",
        "--log-level=warning",
        "config.wsgi:application",
    ]
    with log.open("wb") as sink:
        process = subprocess.Popen(  # noqa: S603 (our own command line)
            command, cwd=BACKEND, env=env, stdout=sink, stderr=subprocess.STDOUT
        )
    running = Server(port, dsn, log)
    running.media = media
    try:
        deadline = time.monotonic() + 40
        while True:
            assert process.poll() is None, f"gunicorn stopped:\n{running.tail()}"
            try:
                if running.get("/api/live").status == 200:
                    break
            except OSError:
                pass
            assert time.monotonic() < deadline, f"gunicorn did not start:\n{running.tail()}"
            time.sleep(0.2)
        yield running
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    # A stopped server holds no connection: they close with the process.
    with psycopg.connect(dsn, autocommit=True) as conn:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            (left,) = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s",
                [APPLICATION_NAME],
            ).fetchone()
            if left == 0:
                break
            time.sleep(0.1)
        assert left == 0, "the connections outlived the server process"


server_test = pytest.mark.usefixtures("settled")
real_database = pytest.mark.django_db(transaction=True)


@pytest.fixture
def cookie(make_user):
    """A signed-in administrator's session cookie, as a request header."""
    user = make_user("pool-admin@example.com", role="Admin")
    client = Client()
    client.force_login(user)
    name = django_settings.SESSION_COOKIE_NAME
    return f"{name}={client.cookies[name].value}"


@pytest.fixture
def key(make_user):
    """An access key (the secret) for the assistant endpoint."""
    user = make_user("pool-assistant@example.com", role="Admin")
    return account_services.create_token(user, name="Pool test").secret


@pytest.fixture
def settled(server):
    """Each test starts, and must leave the server, with nothing in flight."""
    server.wait_for(
        lambda: all(state != "active" for (state,) in server.backends()),
        "the previous test's requests to finish",
    )
    yield
    server.wait_for(
        lambda: all(state != "active" for (state,) in server.backends()),
        "this test's requests to finish",
    )


@server_test
@real_database
class TestMoreThreadsThanConnections:
    def test_every_request_is_served_and_the_server_never_holds_more_than_the_pool(
        self, server, cookie
    ):
        paths = ["/api/_test/sleep?seconds=0.05", "/api/v1/items/", "/api/auth/me"] * 16
        with Sampler(server) as sampler, ThreadPoolExecutor(THREADS * 2) as clients:
            replies = list(clients.map(lambda path: server.get(path, cookie=cookie), paths))
        assert [reply.status for reply in replies] == [200] * len(paths), replies[:3]
        # The pool really was used to its limit (so the test was about contention) and no further.
        assert sampler.maximum == POOL_SIZE

    def test_requests_that_need_no_database_never_wait_for_one(self, server, cookie):
        # Both connections are held by slow requests; a probe that asks no question is not affected.
        with ThreadPoolExecutor(POOL_SIZE) as clients:
            slow = [
                clients.submit(server.get, "/api/_test/sleep?seconds=2.5", cookie=cookie)
                for _ in range(POOL_SIZE)
            ]
            server.wait_for(lambda: server.count() == POOL_SIZE, "both connections to be taken")
            live = server.get("/api/live")
            assert (live.status, live.seconds < 1) == (200, True), live
            assert [reply.result().status for reply in slow] == [200] * POOL_SIZE


@server_test
@real_database
class TestAConnectionGoesBack:
    """More requests of one kind than the pool has connections: a leak would refuse the third."""

    def kinds(self, server, cookie, key):
        tools_list = modern("tools/list")
        return {
            "an ordinary request": (lambda: server.get("/api/v1/items/", cookie=cookie), 200),
            "a request the API refuses": (
                lambda: server.get("/api/v1/items/999999/", cookie=cookie),
                404,
            ),
            "a request that fails with an error nothing handles": (
                lambda: server.get("/api/_test/boom"),
                500,
            ),
            "the health probe": (lambda: server.get("/api/health"), 200),
            "an assistant's call": (lambda: server.mcp(key, tools_list), 200),
            "a request that finds nobody signed in": (lambda: server.get("/api/auth/me"), 401),
        }

    @pytest.mark.parametrize(
        "kind",
        [
            "an ordinary request",
            "a request the API refuses",
            "a request that fails with an error nothing handles",
            "the health probe",
            "an assistant's call",
            "a request that finds nobody signed in",
        ],
    )
    def test_each_kind_gives_its_connection_back(self, server, cookie, key, kind):
        send, expected = self.kinds(server, cookie, key)[kind]
        statuses = [send().status for _ in range(POOL_SIZE * 3)]
        assert statuses == [expected] * (POOL_SIZE * 3), server.tail()
        # ...and nothing is left open in a transaction, or still running, on the server.
        server.wait_for(
            lambda: all(state == "idle" for (state,) in server.backends()),
            "every connection to be idle",
        )
        assert server.get("/api/v1/items/", cookie=cookie).status == 200

    def test_a_streamed_photo_gives_its_connection_back_before_the_transfer_ends(
        self, server, cookie, make_user, settings
    ):
        # The photo goes into the directory the server reads (the test's own is thrown away).
        settings.MEDIA_ROOT = str(server.media)
        item = Item.objects.create(
            name="Stanchion",
            owner=Committee.objects.get(is_default_owner=True),
            location=Location.objects.get(name="SU Store Room"),
            owned_qty=2,
        )
        picture = io.BytesIO()
        Image.new("RGB", (64, 48), (200, 40, 40)).save(picture, "JPEG")
        owner = make_user("pool-photographer@example.com", role="Admin")
        image = inventory_services.add_image(item_id=item.id, user=owner, data=picture.getvalue())
        # A file far larger than the socket buffers, so that the server is still sending it when
        # the client stops reading: a transfer that takes a long time.
        (server.media / image.full_key).write_bytes(b"\0" * (64 * 1024 * 1024))

        path = f"/api/v1/items/{item.id}/images/{image.id}/file/?size=full"
        streams = []
        try:
            # More simultaneous downloads than the pool has connections (and fewer than threads).
            for _ in range(POOL_SIZE + 2):
                sock = socket.socket()
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                sock.settimeout(PATIENCE)
                sock.connect(("127.0.0.1", server.port))
                sock.sendall(
                    f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nCookie: {cookie}\r\n\r\n".encode()
                )
                head = b""
                while b"\r\n\r\n" not in head:
                    chunk = sock.recv(512)
                    assert chunk, f"the server closed the connection:\n{server.tail()}"
                    head += chunk
                streams.append(sock)
                assert head.startswith(b"HTTP/1.1 200"), head[:200]
            # Every download is still in flight; none of them holds a connection.
            ordinary = server.get("/api/v1/items/", cookie=cookie)
            assert ordinary.status == 200 and ordinary.seconds < POOL_WAIT, ordinary
            server.wait_for(
                lambda: all(state == "idle" for (state,) in server.backends()),
                "the downloads' connections to be idle",
            )
        finally:
            for sock in streams:
                sock.close()
        # The abandoned downloads end with an error on the server's side and cost nothing more.
        assert server.get("/api/v1/items/", cookie=cookie).status == 200


@server_test
@real_database
class TestAConnectionTheServerClosed:
    def test_the_next_request_is_served_on_a_fresh_connection(self, server, cookie):
        # Fill the pool: two requests that hold their connections together.
        with ThreadPoolExecutor(POOL_SIZE) as clients:
            warm = [
                clients.submit(server.get, "/api/_test/sleep?seconds=0.5", cookie=cookie)
                for _ in range(POOL_SIZE)
            ]
            assert [reply.result().status for reply in warm] == [200] * POOL_SIZE
        server.wait_for(lambda: server.count() == POOL_SIZE, "the pool to hold two connections")

        server.kill_connections()
        server.wait_for(lambda: server.count() == 0, "the server to have closed them")

        reply = server.get("/api/v1/items/", cookie=cookie)
        assert reply.status == 200, (reply, server.tail())
        assert reply.seconds < QUICK, reply
        # The dead ones were replaced, and the server is back to at most the pool's size.
        server.wait_for(lambda: 1 <= server.count() <= POOL_SIZE, "the pool to be refilled")

    def test_an_idle_pool_of_dead_connections_costs_no_more_than_one_connection_to_open(
        self, server, cookie
    ):
        # What psycopg_pool's own check turns into several seconds (database.check_connection).
        with ThreadPoolExecutor(POOL_SIZE) as clients:
            for reply in [
                clients.submit(server.get, "/api/_test/sleep?seconds=0.3", cookie=cookie)
                for _ in range(POOL_SIZE)
            ]:
                assert reply.result().status == 200
        server.kill_connections()
        server.wait_for(lambda: server.count() == 0, "the server to have closed them")
        replies = [server.get("/api/v1/items/", cookie=cookie) for _ in range(5)]
        assert [reply.status for reply in replies] == [200] * 5
        assert max(reply.seconds for reply in replies) < QUICK, replies


@server_test
@real_database
class TestAnExhaustedPool:
    def test_a_request_with_no_connection_is_refused_within_the_wait_and_the_service_recovers(
        self, server, cookie, key
    ):
        with ThreadPoolExecutor(POOL_SIZE + 3) as clients:
            slow = [
                clients.submit(server.get, "/api/_test/sleep?seconds=4", cookie=cookie)
                for _ in range(POOL_SIZE)
            ]
            server.wait_for(
                lambda: [state for (state,) in server.backends()] == ["active"] * POOL_SIZE,
                "both connections to be busy",
            )

            # Three clients ask while both connections are out: the REST API, an assistant and the
            # health probe (which has its own answer, the one Cloud Run's checks understand).
            asking = [
                clients.submit(server.get, "/api/v1/items/", cookie=cookie),
                clients.submit(server.mcp, key, modern("tools/list")),
                clients.submit(server.get, "/api/health"),
            ]
            api, assistant, probe = (reply.result() for reply in asking)

            assert api.status == 503, api
            assert api.json() == {"detail": dbpool.BUSY_MESSAGE, "code": dbpool.BUSY_CODE}
            assert api.headers["Retry-After"] == str(dbpool.RETRY_AFTER_SECONDS)
            assert POOL_WAIT <= api.seconds < POOL_WAIT + 2, api

            assert assistant.status == 503, assistant
            assert assistant.json()["error"]["data"]["code"] == dbpool.BUSY_CODE
            assert assistant.headers["Retry-After"] == str(dbpool.RETRY_AFTER_SECONDS)

            assert (probe.status, probe.json()) == (503, {"status": "unavailable"}), probe

            # What needs no database is untouched.
            assert server.get("/api/live").status == 200

            assert [reply.result().status for reply in slow] == [200] * POOL_SIZE

        # The requests that held the connections finished; nothing was lost on the way.
        assert server.get("/api/v1/items/", cookie=cookie).status == 200
        assert server.mcp(key, modern("tools/list")).status == 200
        assert server.get("/api/health").status == 200
