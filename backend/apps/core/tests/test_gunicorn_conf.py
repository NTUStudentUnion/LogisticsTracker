"""deploy/gcp/gunicorn.conf.py: the Cloud Run image's gunicorn settings.

The file lives outside backend/, so these tests are skipped where only backend/ is mounted (the dev
`api` container) and run in CI and wherever the whole repository is checked out.
"""

import runpy
from pathlib import Path

import pytest
from gunicorn.config import Config

CONF = Path(__file__).resolve().parents[4] / "deploy" / "gcp" / "gunicorn.conf.py"
pytestmark = pytest.mark.skipif(not CONF.exists(), reason="deploy/ is not mounted here")

ENVIRONMENT = (
    "PORT",
    "WEB_CONCURRENCY",
    "GUNICORN_THREADS",
    "GUNICORN_TIMEOUT",
    "GUNICORN_GRACEFUL_TIMEOUT",
    "GUNICORN_KEEPALIVE",
    "DB_POOL_MAX_SIZE",
)
# Every setting the file sets. Gunicorn ignores a name it does not know (a typo would do nothing),
# so each is checked against gunicorn's own list.
SETTINGS = (
    "bind",
    "workers",
    "threads",
    "worker_class",
    "preload_app",
    "timeout",
    "graceful_timeout",
    "keepalive",
    "max_requests",
    "max_requests_jitter",
    "forwarded_allow_ips",
    "control_socket_disable",
    "accesslog",
    "errorlog",
    "access_log_format",
    "on_starting",
)


@pytest.fixture
def load(monkeypatch):
    def _load(**env):
        for name in ENVIRONMENT:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return runpy.run_path(str(CONF))

    return _load


def test_the_defaults_suit_one_cpu_and_two_gibibytes(load):
    conf = load()
    assert conf["bind"] == "0.0.0.0:8000"
    assert conf["worker_class"] == "gthread"
    assert (conf["workers"], conf["threads"]) == (2, 4)
    assert conf["timeout"] == 120
    assert conf["forwarded_allow_ips"] == "*"


def test_cloud_run_sets_the_port(load):
    assert load(PORT="8080")["bind"] == "0.0.0.0:8080"


def test_the_numbers_can_be_changed_from_the_environment(load):
    conf = load(
        WEB_CONCURRENCY="1",
        GUNICORN_THREADS="2",
        GUNICORN_TIMEOUT="300",
        GUNICORN_GRACEFUL_TIMEOUT="5",
        GUNICORN_KEEPALIVE="10",
    )
    assert (conf["workers"], conf["threads"], conf["timeout"]) == (1, 2, 300)
    assert (conf["graceful_timeout"], conf["keepalive"]) == (5, 10)


def test_blank_means_the_default(load):
    conf = load(PORT="", WEB_CONCURRENCY="  ")
    assert conf["bind"] == "0.0.0.0:8000"
    assert conf["workers"] == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PORT", "0"),
        ("PORT", "65536"),
        ("PORT", "http"),
        ("WEB_CONCURRENCY", "0"),
        ("WEB_CONCURRENCY", "-1"),
        ("WEB_CONCURRENCY", "2.5"),
        ("WEB_CONCURRENCY", "100"),
        ("GUNICORN_THREADS", "many"),
        ("GUNICORN_TIMEOUT", "0"),
        ("GUNICORN_KEEPALIVE", "0"),
        # Cloud Run kills the container 10 seconds after SIGTERM, so a longer grace period would
        # never be used and would turn a clean stop into a SIGKILL.
        ("GUNICORN_GRACEFUL_TIMEOUT", "10"),
        ("GUNICORN_GRACEFUL_TIMEOUT", "0"),
    ],
)
def test_a_value_that_is_not_a_whole_number_in_range_stops_start_up(load, name, value):
    with pytest.raises(RuntimeError, match=name):
        load(**{name: value})


def test_the_default_grace_period_ends_before_cloud_run_s_ten_seconds(load):
    assert load()["graceful_timeout"] < 10


def test_every_setting_is_one_gunicorn_knows_and_accepts(load):
    conf = load()
    known = Config().settings
    config = Config()
    for name in SETTINGS:
        assert name in conf, name
        assert name in known, f"gunicorn has no setting {name!r}, so it would be ignored"
        config.set(name, conf[name])
    # And nothing in the file is a setting we forgot to list here.
    defined = {
        name
        for name, value in conf.items()
        if name in known and not name.startswith("_") and not callable(value)
    } | {"on_starting"}
    assert defined == set(SETTINGS)


def test_the_control_socket_is_not_opened(load):
    # gunicorn's management socket is one more thing in /tmp for a compromised worker to reach.
    assert load()["control_socket_disable"] is True


def test_the_access_log_leaves_the_query_string_out(load):
    log_format = load()["access_log_format"]
    assert "%(U)s" in log_format  # the path
    assert "%(r)s" not in log_format  # the request line, which holds ?token=...
    assert "%(q)s" not in log_format  # the query string


def test_start_up_says_what_the_instance_was_given(load):
    conf = load(WEB_CONCURRENCY="2", GUNICORN_THREADS="4")
    lines = []

    class Server:
        class log:
            @staticmethod
            def info(message, *args):
                lines.append(message % args)

    conf["on_starting"](Server)
    assert lines == [
        "Cloud Run settings: 2 workers x 4 threads (up to 8 database connections), "
        "graceful stop 8 s, request timeout 120 s"
    ]


def test_the_application_is_loaded_after_the_fork(load):
    # A database pool, with its threads and sockets, must be made by the process that uses it.
    assert load()["preload_app"] is False


def test_start_up_says_what_a_pool_makes_of_the_connections(load):
    conf = load(WEB_CONCURRENCY="2", GUNICORN_THREADS="8", DB_POOL_MAX_SIZE="3")
    lines = []

    class Server:
        class log:
            @staticmethod
            def info(message, *args):
                lines.append(message % args)

    conf["on_starting"](Server)
    assert lines == [
        "Cloud Run settings: 2 workers x 8 threads (up to 6 database connections, a pool of 3 "
        "in each worker), graceful stop 8 s, request timeout 120 s"
    ]


def test_a_pool_larger_than_the_threads_holds_no_more_than_the_threads(load):
    conf = load(WEB_CONCURRENCY="1", GUNICORN_THREADS="2", DB_POOL_MAX_SIZE="5")
    lines = []

    class Server:
        class log:
            @staticmethod
            def info(message, *args):
                lines.append(message % args)

    conf["on_starting"](Server)
    assert "up to 2 database connections" in lines[0]


@pytest.mark.parametrize("raw", ["-1", "lots", "65", "1.5"])
def test_a_bad_pool_size_stops_start_up_here_too(load, raw):
    with pytest.raises(RuntimeError, match="DB_POOL_MAX_SIZE"):
        load(DB_POOL_MAX_SIZE=raw)


def test_no_pool_is_the_default(load):
    assert load()["pool_size"] == 0
