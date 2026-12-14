"""An access key that a client puts in a URL by mistake must not stay in the request log.

The endpoint ignores `?token=...` (it answers `401`), but the web server has by then written the
request line. In development that is Django's `runserver` (the `django.server` logger); in
production it is gunicorn's access log, whose format is set in `backend/Dockerfile`.
"""

import io
import logging
import re
from pathlib import Path

import pytest

from apps.accounts import services, tokens
from apps.accounts.logfilters import RedactAccessKeys

TOKEN = tokens.TOKEN_PREFIX + "A" * tokens.RANDOM_LENGTH


def _record(message: str, *args) -> logging.LogRecord:
    return logging.LogRecord("t", logging.INFO, __file__, 1, message, args or None, None)


# --- tokens.redact -----------------------------------------------------------------------------
def test_redact_replaces_a_key_wherever_it_is_in_a_text():
    text = f'"POST /api/mcp?token={TOKEN}&x=1 HTTP/1.1" 401 152'
    assert tokens.redact(text) == '"POST /api/mcp?token=lt_pat_[removed]&x=1 HTTP/1.1" 401 152'


def test_redact_replaces_every_key_and_a_partial_one_and_leaves_other_text_alone():
    assert tokens.redact(f"{TOKEN} {TOKEN}") == "lt_pat_[removed] lt_pat_[removed]"
    assert tokens.redact("lt_pat_abc") == "lt_pat_[removed]"  # a truncated key is still a secret
    assert tokens.redact("GET /api/v1/items/?search=lt_pat") == "GET /api/v1/items/?search=lt_pat"
    assert tokens.redact("") == ""


def test_redact_removes_a_real_issued_key(member):
    secret = services.create_token(member, name="Laptop assistant").secret
    assert secret not in tokens.redact(f"GET /x?token={secret}")


# --- the filter --------------------------------------------------------------------------------
def test_the_filter_redacts_a_key_in_the_message_and_in_its_arguments():
    in_args = _record('"%s" %s %s', f"POST /api/mcp?token={TOKEN} HTTP/1.1", "401", "152")
    assert RedactAccessKeys().filter(in_args) is True
    assert in_args.getMessage() == '"POST /api/mcp?token=lt_pat_[removed] HTTP/1.1" 401 152'

    in_message = _record(f"key {TOKEN} was sent")
    assert RedactAccessKeys().filter(in_message) is True
    assert in_message.getMessage() == "key lt_pat_[removed] was sent"


def test_the_filter_handles_a_message_with_percent_signs_and_named_arguments():
    percent = _record(f"GET /a%20b?token={TOKEN}")  # no arguments, so the % is not a format code
    RedactAccessKeys().filter(percent)
    assert percent.getMessage() == "GET /a%20b?token=lt_pat_[removed]"

    named = logging.LogRecord("t", logging.INFO, __file__, 1, "%(url)s", ({"url": TOKEN},), None)
    RedactAccessKeys().filter(named)
    assert named.getMessage() == "lt_pat_[removed]"


def test_the_filter_leaves_a_record_without_a_key_untouched():
    record = _record("%s %d", "GET /api/v1/items/", 200)
    RedactAccessKeys().filter(record)
    assert record.msg == "%s %d" and record.args == ("GET /api/v1/items/", 200)


# --- the dev server's log, as configured ---------------------------------------------------------
def _request_log(monkeypatch) -> io.StringIO:
    """The stream the dev server's request lines are written to, replaced by one we can read.

    pytest adds its own capture handlers to every logger, so ours is the one with the filter. Naming
    the logger in LOGGING must also have replaced Django's default handler, which has none."""
    handlers = logging.getLogger("django.server").handlers
    ours = [h for h in handlers if any(isinstance(f, RedactAccessKeys) for f in h.filters)]
    assert len(ours) == 1
    stream = io.StringIO()
    monkeypatch.setattr(ours[0], "stream", stream)
    return stream


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)  # Django colours a request line by its status


def test_the_dev_servers_request_log_never_holds_a_key(monkeypatch):
    stream = _request_log(monkeypatch)

    logging.getLogger("django.server").warning(
        '"%s" %s %s',
        f"POST /api/mcp?token={TOKEN} HTTP/1.1",
        "401",
        "152",
        extra={"server_time": "13/Dec/2026 03:27:34", "status_code": 401},
    )

    written = _plain(stream.getvalue())
    assert TOKEN not in written
    assert re.search(
        r'\[13/Dec/2026 03:27:34\] "POST /api/mcp\?token=lt_pat_\[removed\] HTTP/1\.1" 401', written
    )


def test_the_dev_servers_log_keeps_its_django_format_for_an_ordinary_request(monkeypatch):
    stream = _request_log(monkeypatch)
    logging.getLogger("django.server").info(
        '"%s" %s %s',
        "GET /healthz HTTP/1.1",
        "200",
        "2",
        extra={"server_time": "13/Dec/2026 03:27:34", "status_code": 200},
    )
    assert '[13/Dec/2026 03:27:34] "GET /healthz HTTP/1.1" 200 2' in _plain(stream.getvalue())


# --- production's access log ---------------------------------------------------------------------
def test_production_logs_the_path_without_the_query_string():
    # The Cloud Run image's gunicorn settings. They are not under backend/, so the test is skipped
    # where only backend/ is mounted (the dev api container).
    config = Path(__file__).resolve().parents[4] / "deploy" / "gcp" / "gunicorn.conf.py"
    if not config.exists():
        pytest.skip("deploy/ is not mounted here (the dev api container)")
    log_format = re.search(r"""^access_log_format = '([^']*)'""", config.read_text("utf-8"), re.M)
    assert log_format, "the production gunicorn settings must set access_log_format"
    format_string = log_format.group(1)
    assert "%(r)s" not in format_string  # the request line, which carries the query string
    assert "%(U)s" in format_string  # the path only
    assert "%(q)s" not in format_string and "%(Q)s" not in format_string
