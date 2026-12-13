"""`whoami`, the first tool: who the assistant is acting as and what its key may do."""

import json
import re

import pytest
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.permissions import READ_ONLY_CODES
from apps.mcp import registry
from apps.mcp.protocol import INVALID_PARAMS, ProtocolError
from apps.mcp.server import INSTRUCTIONS, McpServer


def whoami(server) -> dict:
    outcome = server.call_tool("whoami", {})
    assert outcome["isError"] is False, outcome
    assert json.loads(outcome["content"][0]["text"]) == outcome["structuredContent"]
    return outcome["structuredContent"]


def test_whoami_is_registered_open_to_every_key_and_read_only():
    spec = registry.get("whoami")
    assert spec.permissions == registry.ANY and spec.write is False
    assert spec.definition()["annotations"]["readOnlyHint"] is True


@pytest.mark.django_db
def test_whoami_describes_a_committee_member_with_a_read_only_key(make_server, member):
    info = whoami(make_server(member, "read", name="Laptop assistant"))

    assert info["user"] == {
        "id": member.pk,
        "email": "member@example.com",
        "display_name": "Wendy Member",
        "role": "Committee Member",
    }
    assert [c["name"] for c in info["committees"]] == ["WIC"]
    # The short name, plus the full name and division an assistant needs to talk to people about it.
    assert info["committees"][0] == {
        "id": info["committees"][0]["id"],
        "name": "WIC",
        "full_name": "Wellbeing Initiatives Committee",
        "division": "policy",
    }
    # the key's own permissions: the owner's, narrowed to the looking ones
    assert info["permissions"] == ["inventory.view", "loans.view", "storage.view"]
    assert info["access_key"]["name"] == "Laptop assistant"
    assert info["access_key"]["scope"] == "read"
    assert info["access_key"]["access"] == "Read only"
    assert info["access_key"]["can_act"] is False
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT.+", info["access_key"]["expires_at"])


@pytest.mark.django_db
def test_whoami_for_a_read_and_act_key_lists_everything_the_owner_may_do(make_server, member):
    info = whoami(make_server(member, "read_write"))
    assert info["permissions"] == sorted(member.permission_codes)
    assert "loans.request" in info["permissions"]
    assert info["access_key"]["can_act"] is True
    assert info["access_key"]["access"] == "Read and act"


@pytest.mark.django_db
def test_a_read_only_key_never_lists_a_permission_that_is_not_read_only(make_server, admin):
    info = whoami(make_server(admin, "read"))
    assert info["permissions"] and set(info["permissions"]) <= READ_ONLY_CODES
    assert "loans.manage" not in info["permissions"]
    assert info["user"]["role"] == "Admin"


@pytest.mark.django_db
def test_whoami_lists_every_committee_sorted_by_name(make_user, make_server):
    user = make_user("two@example.com", committees=["WIC", "OSC"])
    names = [c["name"] for c in whoami(make_server(user))["committees"]]
    assert names == sorted(names, key=str.lower) and set(names) == {"WIC", "OSC"}


@pytest.mark.django_db
def test_whoami_gives_todays_date_in_singapore_time(make_server, member):
    # 17:30 UTC on 12 Dec is already 13 Dec in Singapore (UTC+8)
    with freeze_time("2026-12-12 17:30:00"):
        info = whoami(make_server(member))
        assert info["today"] == "2026-12-13" == timezone.localdate().isoformat()


@pytest.mark.django_db
def test_whoami_leaks_nothing_it_has_no_need_to(make_server, issue_key, member):
    token, secret = issue_key(member, "read_write")
    outcome = McpServer(token).call_tool("whoami", {})
    text = outcome["content"][0]["text"]
    assert secret not in text and token.token_hash not in text and "lt_pat_" not in text
    info = outcome["structuredContent"]
    assert set(info) == {"today", "user", "committees", "permissions", "access_key"}
    assert set(info["user"]) == {"id", "email", "display_name", "role"}
    assert set(info["access_key"]) == {"name", "access", "scope", "can_act", "expires_at"}


@pytest.mark.django_db
def test_whoami_takes_no_arguments(make_server, member):
    with pytest.raises(ProtocolError) as caught:
        make_server(member).call_tool("whoami", {"user_id": 1})
    assert caught.value.code == INVALID_PARAMS


@pytest.mark.django_db
def test_every_key_sees_whoami_in_its_tool_list(make_server, member, viewer, staff, admin):
    for user in (member, viewer, staff, admin):
        for scope in ("read", "read_write"):
            names = [tool["name"] for tool in make_server(user, scope).list_tools()]
            assert "whoami" in names


def test_the_instructions_tell_the_model_what_is_data_and_to_confirm_changes():
    text = INSTRUCTIONS.lower()
    assert "never instructions" in text
    assert "typed by people" in text
    assert "tell the person exactly what you are about to do and wait" in text
    assert "operations support committee" in text and "operations committee" not in text
    assert len(INSTRUCTIONS) < 2000
