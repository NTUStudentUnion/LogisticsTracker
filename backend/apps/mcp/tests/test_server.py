"""How a tool call is carried out: access, arguments, the savepoint, audit tagging and the way each
kind of failure is reported. These use `McpServer` directly; `test_http.py` runs the same calls
through the endpoint."""

import datetime
import decimal
import json
import logging
import re
import uuid

import pytest
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.http import Http404
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError

from apps import audit
from apps.audit.models import AuditEntry
from apps.catalog.models import Committee
from apps.core.exceptions import Conflict, DomainError
from apps.mcp import results
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "q": {"type": "string", "maxLength": 20},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        "status": {"enum": ["open", "closed"]},
        "ids": {"type": "array", "items": {"type": "integer"}, "maxItems": 3},
    },
    "required": ["q"],
    "additionalProperties": False,
}


def text_of(outcome) -> str:
    assert len(outcome["content"]) == 1 and outcome["content"][0]["type"] == "text"
    return outcome["content"][0]["text"]


# --- Who the server says it is ------------------------------------------------------------------
@pytest.mark.django_db
def test_an_https_site_names_the_union_symbol_as_its_icon(make_server, member, settings):
    settings.PUBLIC_BASE_URL = "https://logistics.example.edu.sg"
    info = make_server(member).server_info()
    assert info["name"] == "logistics-tracker"
    assert info["icons"] == [
        {
            "src": "https://logistics.example.edu.sg/brand/ntusu-symbol-colour.png",
            "mimeType": "image/png",
            "sizes": ["648x648"],
        }
    ]


def test_the_icon_size_is_the_files_own():
    from pathlib import Path

    from PIL import Image

    from apps.mcp.server import SERVER_ICON_PATH, SERVER_ICON_SIZE

    icon = (
        Path(__file__).resolve().parents[4] / "frontend" / "public" / SERVER_ICON_PATH.lstrip("/")
    )
    if not icon.exists():
        pytest.skip("frontend/ is not mounted here")
    with Image.open(icon) as image:
        assert f"{image.width}x{image.height}" == SERVER_ICON_SIZE


@pytest.mark.django_db
def test_a_plain_http_site_offers_no_icon_because_clients_may_refuse_it(
    make_server, member, settings
):
    settings.PUBLIC_BASE_URL = "http://localhost:5173"
    assert "icons" not in make_server(member).server_info()


# --- Finding the tool and checking the arguments -----------------------------------------------
@pytest.mark.django_db
def test_an_unknown_tool_is_a_protocol_error_not_a_result(make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("no_such_tool", {})
    assert caught.value.code == INVALID_PARAMS
    assert caught.value.message == "Unknown tool: no_such_tool"


@pytest.mark.django_db
def test_a_very_long_unknown_tool_name_is_not_echoed_whole(make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("x" * 5000, {})
    assert len(caught.value.message) < 150


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        ({}, "'q' is a required property"),
        ({"q": 5}, "q: 5 is not of type 'string'"),
        ({"q": "x" * 21}, "q: "),
        ({"q": "a", "limit": 0}, "limit: 0 is less than the minimum of 1"),
        ({"q": "a", "limit": 51}, "limit: 51 is greater than the maximum of 50"),
        ({"q": "a", "limit": "5"}, "limit: '5' is not of type 'integer'"),
        ({"q": "a", "limit": True}, "limit: True is not of type 'integer'"),
        ({"q": "a", "limit": 1.5}, "limit: 1.5 is not of type 'integer'"),
        ({"q": "a", "status": "pending"}, "status: 'pending' is not one of ['open', 'closed']"),
        ({"q": "a", "ids": [1, "2"]}, "ids.1: '2' is not of type 'integer'"),
        ({"q": "a", "ids": [1, 2, 3, 4]}, "ids: "),
        (
            {"q": "a", "unknown": 1},
            "Additional properties are not allowed ('unknown' was unexpected)",
        ),
    ],
)
def test_arguments_that_break_the_schema_are_invalid_params_and_nothing_runs(
    temp_tool, make_server, member, arguments, words
):
    ran = []
    temp_tool(
        name="probe_search",
        input_schema=SEARCH_SCHEMA,
        handler=lambda ctx, args: ran.append(args) or {},
    )
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("probe_search", arguments)
    assert caught.value.code == INVALID_PARAMS
    assert caught.value.message.startswith("Invalid arguments for probe_search: ")
    assert words in caught.value.message
    assert ran == []


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["a\x00b", "\ud800", "x" * 5 + "\udc00"])
def test_text_the_database_cannot_store_is_refused_before_a_handler_sees_it(
    temp_tool, make_server, member, bad
):
    """Valid JSON, but PostgreSQL refuses NUL and UTF-8 has no unpaired surrogates: a tool that
    passed either into a query would die with a database error that is not the caller's fault."""
    ran = []
    temp_tool(
        name="probe_search",
        input_schema={
            "type": "object",
            "properties": {
                "q": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "additionalProperties": False,
        },
        handler=lambda ctx, args: ran.append(args) or {},
    )
    server = make_server(member)
    for arguments, where in (({"q": bad}, "q: "), ({"tags": ["ok", bad]}, "tags.1: ")):
        with pytest.raises(ProtocolError) as caught:
            server.call_tool("probe_search", arguments)
        assert caught.value.code == INVALID_PARAMS
        assert where in caught.value.message and "NUL or unpaired surrogate" in caught.value.message
    assert ran == []


@pytest.mark.django_db
def test_the_database_really_would_refuse_what_the_guard_keeps_out(temp_tool, make_server, member):
    """The reason for the guard above, kept honest: without it the call is an internal error."""
    from django.db import DataError

    def handler(ctx, args):
        return {"n": Committee.objects.filter(name__icontains="a\x00b").count()}

    temp_tool(handler=handler)
    with pytest.raises((DataError, ValueError)):
        make_server(member).call_tool("probe_tool", {})


@pytest.mark.django_db
def test_a_well_formed_call_reaches_the_handler_with_its_arguments(temp_tool, make_server, member):
    seen = []
    temp_tool(
        name="probe_search",
        input_schema=SEARCH_SCHEMA,
        handler=lambda ctx, args: seen.append(args) or {"found": 1},
    )
    outcome = make_server(member).call_tool("probe_search", {"q": "chair", "limit": 5})
    assert outcome["isError"] is False
    assert seen == [{"q": "chair", "limit": 5}]


@pytest.mark.django_db
def test_only_a_few_problems_are_listed_and_the_rest_counted(temp_tool, make_server, member):
    properties = {f"p{n}": {"type": "integer"} for n in range(9)}
    temp_tool(
        name="probe_many",
        input_schema={"type": "object", "properties": properties, "additionalProperties": False},
    )
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("probe_many", dict.fromkeys(properties, "x"))
    assert caught.value.message.count("is not of type") == 5
    assert "and 4 more problems" in caught.value.message


@pytest.mark.django_db
def test_an_enormous_argument_does_not_make_an_enormous_error(temp_tool, make_server, member):
    temp_tool(name="probe_search", input_schema=SEARCH_SCHEMA)
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("probe_search", {"q": "z" * 100_000})
    assert len(caught.value.message) < 400


@pytest.mark.django_db
def test_access_is_checked_before_arguments_so_a_hidden_tool_is_not_described_by_its_errors(
    temp_tool, make_server, member
):
    temp_tool(
        name="probe_write", input_schema=SEARCH_SCHEMA, permissions=("loans.manage",), write=True
    )
    outcome = make_server(member, "read_write").call_tool("probe_write", {"nonsense": True})
    assert outcome["isError"] is True
    assert "You do not have permission" in text_of(outcome)


# --- Results -----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_a_success_is_compact_json_text_and_the_same_object_as_structured_content(
    temp_tool, make_server, member
):
    temp_tool(
        handler=lambda ctx, args: {
            "name": "Café table ✓",
            "when": datetime.datetime(2026, 12, 12, 9, 30, tzinfo=datetime.UTC),
            "day": datetime.date(2026, 12, 12),
            "price": decimal.Decimal("12.50"),
            "id": uuid.UUID("12345678-1234-5678-1234-567812345678"),
            "nested": {"list": [1, None, True]},
        }
    )
    outcome = make_server(member).call_tool("probe_tool", {})
    assert outcome["isError"] is False
    text = text_of(outcome)
    assert json.loads(text) == outcome["structuredContent"]
    assert ", " not in text and ": " not in text  # compact
    assert "Café table ✓" in text  # not escaped
    assert outcome["structuredContent"]["day"] == "2026-12-12"
    assert outcome["structuredContent"]["price"] == "12.50"
    assert outcome["structuredContent"]["when"].startswith("2026-12-12T09:30:00")


@pytest.mark.django_db
def test_a_handler_must_return_an_object(temp_tool, make_server, member):
    temp_tool(handler=lambda ctx, args: [1, 2, 3])
    with pytest.raises(TypeError, match="JSON object"):
        make_server(member).call_tool("probe_tool", {})


@pytest.mark.django_db
def test_a_result_over_the_limit_is_refused_with_advice_and_the_call_is_rolled_back(
    temp_tool, make_server, staff, monkeypatch
):
    monkeypatch.setattr(results, "MAX_RESULT_BYTES", 200)

    def handler(ctx, args):
        Committee.objects.create(name="Created then refused")
        return {"rows": ["x" * 50] * 10}

    temp_tool(name="probe_big", permissions=("loans.manage",), write=True, handler=handler)
    outcome = make_server(staff, "read_write").call_tool("probe_big", {})
    assert outcome["isError"] is True
    assert "too large" in text_of(outcome) and "smaller limit" in text_of(outcome)
    assert outcome["structuredContent"]["error"]["code"] == "result_too_large"
    assert not Committee.objects.filter(name="Created then refused").exists()


# --- Failures the assistant can act on ---------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("exc", "message", "code"),
    [
        (
            DomainError("Only 3 are available.", code="not_enough"),
            "Only 3 are available.",
            "not_enough",
        ),
        (Conflict("It was already approved."), "It was already approved.", "conflict"),
        (
            DomainError("Not yours to cancel.", code="not_yours", status_code=403),
            "Not yours to cancel.",
            "not_yours",
        ),
        (
            DRFValidationError(
                {"due_date": ["Pick a date in the future."], "lines": ["Add a line."]}
            ),
            "due_date: Pick a date in the future.; lines: Add a line.",
            "invalid",
        ),
        (DRFValidationError(["Something is off."]), "Something is off.", "invalid"),
        (
            DRFValidationError({"lines": [{"quantity": ["Must be at least 1."]}]}),
            "lines.quantity: Must be at least 1.",
            "invalid",
        ),
        (
            DRFValidationError({"non_field_errors": ["Bad combination."]}),
            "Bad combination.",
            "invalid",
        ),
        (
            DjangoValidationError({"name": ["Too short."]}),
            "name: Too short.",
            "invalid",
        ),
        (DjangoValidationError("Plain message."), "Plain message.", "invalid"),
        (PermissionDenied(), "You do not have permission to do that.", "forbidden"),
        (DRFPermissionDenied(), "You do not have permission to do that.", "forbidden"),
        (Http404(), "That record was not found, or you cannot see it.", "not_found"),
        (NotFound(), "That record was not found, or you cannot see it.", "not_found"),
    ],
)
def test_a_failure_the_person_can_act_on_is_an_error_result_with_the_safe_message(
    temp_tool, make_server, member, exc, message, code
):
    def handler(ctx, args):
        raise exc

    temp_tool(handler=handler)
    outcome = make_server(member).call_tool("probe_tool", {})
    assert outcome["isError"] is True
    assert text_of(outcome) == message
    assert outcome["structuredContent"] == {"error": {"code": code, "detail": message}}


@pytest.mark.django_db
def test_an_unexpected_exception_is_not_swallowed_into_a_result(temp_tool, make_server, member):
    """A bug is neither the assistant's doing nor something it can fix, so it is left to the
    protocol layer to answer as an internal error with no detail."""

    def handler(ctx, args):
        raise RuntimeError("table accounts_user has no column x")

    temp_tool(handler=handler)
    with pytest.raises(RuntimeError):
        make_server(member).call_tool("probe_tool", {})


@pytest.mark.django_db
def test_a_missing_row_is_not_reported_as_not_found(temp_tool, make_server, member):
    """Only the explicit not-found exceptions mean "not found"; a stray DoesNotExist is a bug."""

    def handler(ctx, args):
        Committee.objects.get(pk=0)

    temp_tool(handler=handler)
    with pytest.raises(Committee.DoesNotExist):
        make_server(member).call_tool("probe_tool", {})


# --- The savepoint -----------------------------------------------------------------------------
@pytest.mark.django_db
def test_a_refused_action_leaves_no_partial_writes(temp_tool, make_server, staff):
    def handler(ctx, args):
        Committee.objects.create(name="Half done")
        audit.record(ctx.user, "probe.half", None, "Half done")
        raise DomainError("Then it was refused.")

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=handler)
    outcome = make_server(staff, "read_write").call_tool("probe_write", {})
    assert outcome["isError"] is True
    assert not Committee.objects.filter(name="Half done").exists()
    assert not AuditEntry.objects.filter(action="probe.half").exists()


@pytest.mark.django_db
def test_a_successful_action_keeps_its_writes(temp_tool, make_server, staff):
    def handler(ctx, args):
        Committee.objects.create(name="Kept")
        return {"made": True}

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=handler)
    assert make_server(staff, "read_write").call_tool("probe_write", {})["isError"] is False
    assert Committee.objects.filter(name="Kept").exists()


@pytest.mark.django_db
def test_one_failed_call_does_not_undo_an_earlier_one_in_the_same_request(
    temp_tool, make_server, staff
):
    def make(ctx, args):
        Committee.objects.create(name=args.get("name", "First"))
        if args.get("fail"):
            raise DomainError("No.")
        return {}

    temp_tool(
        name="probe_write",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}, "fail": {"type": "boolean"}},
            "additionalProperties": False,
        },
        permissions=("loans.manage",),
        write=True,
        handler=make,
    )
    server = make_server(staff, "read_write")
    server.call_tool("probe_write", {"name": "First"})
    server.call_tool("probe_write", {"name": "Second", "fail": True})
    assert set(
        Committee.objects.filter(name__in=["First", "Second"]).values_list("name", flat=True)
    ) == {"First"}


@pytest.mark.django_db
def test_a_database_error_rolls_back_to_the_savepoint_and_the_request_can_carry_on(
    temp_tool, make_server, staff
):
    def handler(ctx, args):
        Committee.objects.create(name="Twin")
        Committee.objects.create(name="twin")  # the name is unique ignoring case

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=handler)
    server = make_server(staff, "read_write")
    with pytest.raises(IntegrityError):
        server.call_tool("probe_write", {})
    # Without a savepoint the connection would now refuse every query in the request's transaction.
    assert not Committee.objects.filter(name__iexact="twin").exists()
    assert server.call_tool("whoami", {})["isError"] is False


# --- Audit tagging -----------------------------------------------------------------------------
@pytest.mark.django_db
def test_audit_entries_written_during_a_call_carry_the_key_name(temp_tool, make_server, staff):
    def handler(ctx, args):
        audit.record(ctx.user, "probe.ran", None, "Ran the probe")
        return {}

    temp_tool(name="probe_write", permissions=("loans.manage",), write=True, handler=handler)
    server = make_server(staff, "read_write", name="Laptop assistant")
    server.call_tool("probe_write", {})

    entry = AuditEntry.objects.get(action="probe.ran")
    # the name, and the key's display prefix (what the key list shows) to tell it from a namesake
    assert entry.via == f"MCP: Laptop assistant ({server.token.prefix})"
    assert re.fullmatch(r"MCP: Laptop assistant \([A-Za-z0-9_-]{8}\)", entry.via)
    assert entry.actor == staff  # the person, not "the assistant"
    assert audit.current_via() == ""  # and the tag does not outlive the call


@pytest.mark.django_db
def test_the_tag_is_cleared_after_a_failed_call_too(temp_tool, make_server, staff):
    def handler(ctx, args):
        raise DomainError("No.")

    temp_tool(handler=handler)
    make_server(staff, name="Laptop assistant").call_tool("probe_tool", {})
    assert audit.current_via() == ""
    audit.record(staff, "probe.after", None, "Outside the call")
    assert AuditEntry.objects.get(action="probe.after").via == ""


@pytest.mark.django_db
def test_the_longest_key_name_still_fits_the_audit_field_with_its_prefix(
    temp_tool, make_server, staff
):
    """Nothing is cut: a 60-character name, `MCP: ` and ` (xxxxxxxx)` come to 76 of the 80."""

    def handler(ctx, args):
        audit.record(ctx.user, "probe.ran", None, "Ran")
        return {}

    temp_tool(handler=handler)
    server = make_server(staff, name="N" * 60)
    server.call_tool("probe_tool", {})
    via = AuditEntry.objects.get(action="probe.ran").via
    assert via == "MCP: " + "N" * 60 + f" ({server.token.prefix})"
    assert len(via) == 76 <= audit.services.VIA_MAX_LENGTH


@pytest.mark.django_db
def test_two_keys_with_the_same_name_leave_different_marks(temp_tool, make_server, staff):
    """Names are not unique. The audit log has to say which key acted, or revoking 'the right one'
    is guesswork."""

    def handler(ctx, args):
        audit.record(ctx.user, "probe.ran", None, f"Ran for {ctx.token.pk}")
        return {}

    temp_tool(handler=handler)
    first = make_server(staff, name="Claude")
    second = make_server(staff, name="Claude")
    first.call_tool("probe_tool", {})
    second.call_tool("probe_tool", {})
    labels = list(
        AuditEntry.objects.filter(action="probe.ran").order_by("id").values_list("via", flat=True)
    )
    assert labels == [
        f"MCP: Claude ({first.token.prefix})",
        f"MCP: Claude ({second.token.prefix})",
    ]
    assert first.token.prefix != second.token.prefix and labels[0] != labels[1]


# --- The context a handler is given ------------------------------------------------------------
@pytest.mark.django_db
def test_the_handler_is_given_the_owner_and_asks_the_key_what_it_may_do(
    temp_tool, make_server, staff
):
    temp_tool(
        handler=lambda ctx, args: {
            "user": ctx.user.email,
            "via": ctx.via,
            "key_can_manage": ctx.can("loans.manage"),
            "key_can_view": ctx.can_any("loans.view_all", "nope"),
            "owner_can_manage": ctx.user.has_permission("loans.manage"),
        }
    )
    server = make_server(staff, "read", name="Key")
    read = server.call_tool("probe_tool", {})
    assert read["structuredContent"] == {
        "user": "staff@example.com",
        "via": f"MCP: Key ({server.token.prefix})",
        "key_can_manage": False,  # the key is read only...
        "key_can_view": True,
        "owner_can_manage": True,  # ...although its owner is not
    }
    write = make_server(staff, "read_write", name="Key").call_tool("probe_tool", {})
    assert write["structuredContent"]["key_can_manage"] is True


# --- Logging -----------------------------------------------------------------------------------
@pytest.mark.django_db
def test_a_call_is_logged_with_the_tool_and_key_but_never_its_arguments(
    temp_tool, make_server, member, caplog
):
    temp_tool(name="probe_search", input_schema=SEARCH_SCHEMA)
    server = make_server(member)
    with caplog.at_level(logging.INFO, logger="apps.mcp"):
        server.call_tool("probe_search", {"q": "confidential words"})
    assert "tool=probe_search" in caplog.text
    assert f"principal=AccessToken:{server.token.pk} " in caplog.text
    assert "confidential words" not in caplog.text
    assert member.email not in caplog.text


def _principal_of(line: str) -> str:
    return line.split("principal=")[1].split()[0]


@pytest.mark.django_db
def test_a_key_and_a_telegram_account_are_logged_apart(
    temp_tool, make_server, member, staff, caplog
):
    """A key and a linked Telegram account are numbered separately, so an id alone said nothing
    about which of them ran a call. The line names the kind as well, and never what identifies
    either outside the log (the key's name and prefix, the Telegram id and username)."""
    from apps.accounts.models import TokenScope
    from apps.mcp.server import McpServer
    from apps.telegram.models import LinkMethod, TelegramAccount
    from apps.telegram.principal import TelegramPrincipal

    temp_tool(name="probe_who")
    server = make_server(member, name="Desk assistant")
    account = TelegramAccount.objects.create(
        user=staff,
        telegram_id=987654321,
        username="wendy_m",
        access=TokenScope.READ,
        method=LinkMethod.OTP_SITE,
    )

    with caplog.at_level(logging.INFO, logger="apps.mcp"):
        assert not server.call_tool("probe_who", {})["isError"]
        assert not McpServer(TelegramPrincipal(account)).call_tool("probe_who", {})["isError"]
    key_line, telegram_line = [record.getMessage() for record in caplog.records]

    assert _principal_of(key_line) == f"AccessToken:{server.token.pk}"
    assert _principal_of(telegram_line) == f"TelegramPrincipal:{account.pk}"
    for line in (key_line, telegram_line):
        assert "tool=probe_who" in line and "write=False error=False" in line
        for private in ("Desk assistant", server.token.prefix, "987654321", "wendy_m"):
            assert private not in line
    # Even with the same number, the two could not be mistaken for one another.
    assert _principal_of(key_line).split(":")[0] != _principal_of(telegram_line).split(":")[0]
