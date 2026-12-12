"""Personal access tokens: format, hashing, creation, revocation and authentication.

The API side (session-only management, one-time reveal, rejection by every REST endpoint) is in
`test_token_api.py`.
"""

import hashlib
import re
import threading
from datetime import timedelta

import pytest
from django.db import connections, transaction
from django.utils import timezone
from django.views.debug import SafeExceptionReporterFilter
from freezegun import freeze_time

from apps.accounts import services, tokens
from apps.accounts.models import AccessToken, Role, TokenScope, TokenStatus
from apps.accounts.permissions import PERMISSION_CODES, READ_ONLY_CODES
from apps.audit.models import AuditEntry
from apps.core.exceptions import Conflict, DomainError

TOKEN_SHAPE = re.compile(r"\Alt_pat_[A-Za-z0-9_-]{43}\Z")


@pytest.fixture
def issued(member):
    return services.create_token(member, name="Laptop assistant")


def _every_stored_value(token: AccessToken) -> list[str]:
    """Everything the database holds about a token, as text (to prove the secret is not in it)."""
    row = AccessToken.objects.filter(pk=token.pk).values().get()
    return [str(value) for value in row.values()]


# --- Format and helpers ------------------------------------------------------------------------
def test_generated_tokens_have_the_agreed_shape_and_are_unique():
    seen = {tokens.generate_token() for _ in range(200)}
    assert len(seen) == 200
    assert all(TOKEN_SHAPE.match(value) for value in seen)
    assert all(len(value) == tokens.TOKEN_LENGTH == 50 for value in seen)


def test_the_stored_digest_is_sha256_hex():
    raw = tokens.generate_token()
    assert tokens.hash_token(raw) == hashlib.sha256(raw.encode()).hexdigest()
    assert len(tokens.hash_token(raw)) == 64


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "lt_pat_",
        "lt_pat_" + "a" * 42,  # one short
        "lt_pat_" + "a" * 44,  # one long
        "lt_pat_" + "a" * 43 + "\n",  # a trailing newline is not forgiven
        " lt_pat_" + "a" * 43,
        "LT_PAT_" + "a" * 43,
        "xx_pat_" + "a" * 43,
        "lt_pat_" + "a" * 42 + "!",
        "lt_pat_" + "a" * 42 + "é",
        12345,
    ],
)
def test_malformed_tokens_are_refused_before_any_lookup(value):
    assert tokens.has_token_format(value) is False


def test_a_well_formed_token_is_accepted():
    assert tokens.has_token_format(tokens.generate_token()) is True


def test_the_display_prefix_is_the_first_eight_random_characters():
    raw = "lt_pat_" + "ABCDEFGH" + "x" * 35
    assert tokens.display_prefix(raw) == "ABCDEFGH"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer abc", "abc"),
        ("bearer abc", "abc"),
        ("BEARER   abc", "abc"),
        ("  Bearer abc  ", "abc"),
        ("Bearer", None),
        ("Bearer ", None),
        ("Bearer a b", None),
        ("Basic abc", None),
        ("abc", None),
        ("", None),
        (None, None),
    ],
)
def test_parsing_the_authorization_header(header, expected):
    assert tokens.parse_bearer_header(header) == expected


# --- Creating a token --------------------------------------------------------------------------
@pytest.mark.django_db
def test_creating_a_token_returns_the_secret_once_and_stores_only_its_hash(member):
    issued = services.create_token(member, name="  Laptop assistant  ", expires_in_days=30)
    token = issued.token

    assert TOKEN_SHAPE.match(issued.secret)
    assert token.token_hash == tokens.hash_token(issued.secret)
    assert token.prefix == issued.secret[7:15]
    assert (token.name, token.scope, token.user) == ("Laptop assistant", "read", member)
    assert token.last_used_at is None and token.revoked_at is None
    assert token.status == TokenStatus.ACTIVE

    # No column of the stored row, and nothing else in the database, holds the secret.
    stored = _every_stored_value(token)
    assert not any(issued.secret in value or issued.secret[7:] in value for value in stored)
    assert tokens.hash_token(issued.secret) in stored


@pytest.mark.django_db
def test_the_default_scope_is_read_only_and_the_default_life_is_90_days(member):
    with freeze_time("2026-12-12 10:00:00"):
        token = services.create_token(member, name="Default").token
        assert token.expires_at - timezone.now() == timedelta(days=90)
    assert token.scope == TokenScope.READ
    assert services.DEFAULT_TOKEN_EXPIRY_DAYS == 90


@pytest.mark.django_db
@pytest.mark.parametrize("days", [30, 90, 365])
def test_the_offered_lifetimes_set_the_expiry(member, days):
    with freeze_time("2026-12-12 10:00:00"):
        token = services.create_token(member, name="Life", expires_in_days=days).token
        assert token.expires_at - timezone.now() == timedelta(days=days)


@pytest.mark.django_db
@pytest.mark.parametrize("days", [0, 1, 7, 91, 366, 3650, -30, None, "90", 90.5])
def test_other_lifetimes_and_never_expiring_tokens_are_refused(member, days):
    with pytest.raises(DomainError) as caught:
        services.create_token(member, name="Odd", expires_in_days=days)
    assert caught.value.code == "bad_expiry"
    assert not AccessToken.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["", "admin", "READ", "write", None])
def test_unknown_scopes_are_refused(member, scope):
    with pytest.raises(DomainError) as caught:
        services.create_token(member, name="Odd", scope=scope)
    assert caught.value.code == "bad_scope"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("", "name_required"),
        ("   ", "name_required"),
        (None, "name_required"),
        ("x" * 61, "name_too_long"),
        ("lt_pat_" + "a" * 43, "name_looks_like_key"),
        ("my key lt_pat_abc", "name_looks_like_key"),
    ],
)
def test_bad_names_are_refused(member, name, code):
    with pytest.raises(DomainError) as caught:
        services.create_token(member, name=name)
    assert caught.value.code == code
    assert not AccessToken.objects.exists()
    # The refusal never echoes what was typed, so a pasted key cannot come back out in an error.
    assert "lt_pat_" not in caught.value.message


@pytest.mark.django_db
def test_a_name_of_exactly_sixty_characters_is_fine(member):
    assert services.create_token(member, name="x" * 60).token.name == "x" * 60


@pytest.mark.django_db
def test_creation_is_audited_with_the_name_and_scope_but_never_the_secret(member):
    issued = services.create_token(member, name="Laptop assistant", scope="read_write")
    entry = AuditEntry.objects.get(action="token.created")
    assert entry.actor == member
    assert (entry.entity_type, entry.entity_id) == ("accesstoken", issued.token.pk)
    assert "Laptop assistant" in entry.summary and "read and act" in entry.summary
    assert entry.via == ""
    dump = " ".join([entry.summary, entry.actor_label, str(entry.changes)])
    assert issued.secret not in dump
    assert issued.secret[7:] not in dump
    assert issued.token.token_hash not in dump


# --- The limit of ten ----------------------------------------------------------------------------
@pytest.mark.django_db
def test_a_person_may_hold_ten_active_tokens_and_no_more(member, make_user):
    for number in range(10):
        services.create_token(member, name=f"Key {number}")
    with pytest.raises(Conflict) as caught:
        services.create_token(member, name="One too many")
    assert caught.value.code == "token_limit"
    assert caught.value.status_code == 409
    assert member.access_tokens.count() == 10

    # The limit is per person.
    other = make_user("other@example.com")
    assert services.create_token(other, name="Mine").token.user == other


@pytest.mark.django_db
def test_revoked_and_expired_tokens_do_not_count_towards_the_limit(member):
    created = [
        services.create_token(member, name=f"Key {n}", expires_in_days=30) for n in range(10)
    ]
    services.revoke_token(created[0].token, member)
    with freeze_time(timezone.now() + timedelta(days=31)):
        # Every one is now expired or revoked, so a full set of ten is allowed again.
        for number in range(10):
            services.create_token(member, name=f"Next {number}")
        with pytest.raises(Conflict):
            services.create_token(member, name="Next 11")


@pytest.mark.django_db
def test_revoking_a_token_frees_a_place(member):
    created = [services.create_token(member, name=f"Key {n}") for n in range(10)]
    services.revoke_token(created[3].token, member)
    assert services.create_token(member, name="Replacement").token.name == "Replacement"


# --- Revoking ------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_revoking_sets_revoked_at_keeps_the_row_and_is_audited(issued, member):
    services.revoke_token(issued.token, member)
    token = AccessToken.objects.get(pk=issued.token.pk)
    assert token.revoked_at is not None
    assert token.status == TokenStatus.REVOKED
    entry = AuditEntry.objects.get(action="token.revoked")
    assert entry.actor == member and entry.entity_id == token.pk
    assert "Laptop assistant" in entry.summary
    assert issued.secret not in entry.summary + str(entry.changes)
    assert token.token_hash not in entry.summary + str(entry.changes)


@pytest.mark.django_db
def test_revoking_twice_changes_nothing_and_adds_no_second_audit_entry(issued, member):
    with freeze_time("2026-12-12 10:00:00"):
        services.revoke_token(issued.token, member)
    first = AccessToken.objects.get(pk=issued.token.pk).revoked_at
    with freeze_time("2026-12-13 10:00:00"):
        services.revoke_token(issued.token, member)
    assert AccessToken.objects.get(pk=issued.token.pk).revoked_at == first
    assert AuditEntry.objects.filter(action="token.revoked").count() == 1


@pytest.mark.django_db
def test_nobody_can_revoke_somebody_elses_token(issued, make_user):
    other = make_user("other@example.com")
    with pytest.raises(DomainError) as caught:
        services.revoke_token(issued.token, other)
    assert caught.value.status_code == 403
    assert AccessToken.objects.get(pk=issued.token.pk).revoked_at is None


# --- Authenticating -----------------------------------------------------------------------------
@pytest.mark.django_db
def test_a_valid_token_authenticates_as_its_owner(issued, member):
    found = services.authenticate_bearer(issued.secret)
    assert found is not None
    token, user = found
    assert token.pk == issued.token.pk
    assert user == member


@pytest.mark.django_db
@pytest.mark.parametrize("raw", [None, "", "nonsense", "lt_pat_" + "a" * 43, "Bearer x"])
def test_unknown_and_malformed_tokens_do_not_authenticate(member, raw):
    services.create_token(member, name="Real one")
    assert services.authenticate_bearer(raw) is None


@pytest.mark.django_db
def test_the_token_is_found_by_its_hash_and_a_neighbouring_secret_does_not_work(issued, member):
    other = services.create_token(member, name="Second")
    assert services.authenticate_bearer(issued.secret)[0].pk == issued.token.pk
    assert services.authenticate_bearer(other.secret)[0].pk == other.token.pk
    # The stored hash is not itself a credential.
    assert services.authenticate_bearer(issued.token.token_hash) is None
    # Nor is the secret with a character changed.
    flipped = issued.secret[:-1] + ("A" if issued.secret[-1] != "A" else "B")
    assert services.authenticate_bearer(flipped) is None


@pytest.mark.django_db
def test_revoked_tokens_stop_working_at_once(issued, member):
    assert services.authenticate_bearer(issued.secret) is not None
    services.revoke_token(issued.token, member)
    assert services.authenticate_bearer(issued.secret) is None


@pytest.mark.django_db
def test_expired_tokens_stop_working_at_the_moment_they_expire(member):
    with freeze_time("2026-12-12 10:00:00"):
        issued = services.create_token(member, name="Short", expires_in_days=30)
    expiry = issued.token.expires_at
    with freeze_time(expiry - timedelta(seconds=1)):
        assert services.authenticate_bearer(issued.secret) is not None
    with freeze_time(expiry):
        assert services.authenticate_bearer(issued.secret) is None
    with freeze_time(expiry + timedelta(days=400)):
        assert services.authenticate_bearer(issued.secret) is None
        assert AccessToken.objects.get(pk=issued.token.pk).status == TokenStatus.EXPIRED


@pytest.mark.django_db
def test_tokens_of_deactivated_users_stop_working_and_resume_if_reactivated(issued, member):
    member.is_active = False
    member.save()
    assert services.authenticate_bearer(issued.secret) is None
    member.is_active = True
    member.save()
    assert services.authenticate_bearer(issued.secret) is not None


@pytest.mark.django_db
def test_deleting_a_user_deletes_their_tokens(make_user):
    pending = make_user("pending@example.com")
    issued = services.create_token(pending, name="Gone")
    pending.delete()
    assert not AccessToken.objects.filter(pk=issued.token.pk).exists()
    assert services.authenticate_bearer(issued.secret) is None


# --- last_used_at -------------------------------------------------------------------------------
def last_used(issued):
    return AccessToken.objects.get(pk=issued.token.pk).last_used_at


@pytest.mark.django_db
def test_last_used_is_set_on_first_use_then_at_most_once_a_minute(
    issued, django_capture_on_commit_callbacks
):
    """The write happens at commit, so each "request" here commits (`execute=True`)."""
    start = timezone.now().replace(microsecond=0)
    assert last_used(issued) is None

    def request_at(moment):
        with freeze_time(moment), django_capture_on_commit_callbacks(execute=True):
            services.authenticate_bearer(issued.secret)

    request_at(start)
    assert last_used(issued) == start
    request_at(start + timedelta(seconds=59))
    assert last_used(issued) == start
    request_at(start + timedelta(seconds=61))
    assert last_used(issued) == start + timedelta(seconds=61)


@pytest.mark.django_db
def test_a_burst_of_calls_writes_last_used_once(
    issued, django_assert_num_queries, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        services.authenticate_bearer(issued.secret)  # the first call writes
    # A later call inside the minute is a single read: no UPDATE, no extra lookups.
    with django_assert_num_queries(1), django_capture_on_commit_callbacks() as later:
        assert services.authenticate_bearer(issued.secret) is not None
    assert later == []  # and it did not even ask for one at commit


@pytest.mark.django_db
def test_the_last_used_write_waits_for_the_commit_so_the_token_row_is_not_locked_meanwhile(
    issued, django_capture_on_commit_callbacks
):
    """An `UPDATE` holds the row's lock until its transaction ends. Requests are one transaction
    each, so writing at once would hold the key's row for the whole tool call."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as during, django_capture_on_commit_callbacks() as later:
        services.authenticate_bearer(issued.secret)
    assert [q["sql"] for q in during.captured_queries if q["sql"].startswith("UPDATE")] == []
    assert len(later) == 1 and last_used(issued) is None  # queued, not written

    with CaptureQueriesContext(connection) as at_commit:
        later[0]()
    assert [q["sql"] for q in at_commit.captured_queries if q["sql"].startswith("UPDATE")]
    assert last_used(issued) is not None


@pytest.mark.django_db
def test_a_request_that_is_rolled_back_leaves_no_last_used_mark(
    issued, django_capture_on_commit_callbacks
):
    with (
        django_capture_on_commit_callbacks(execute=True) as callbacks,
        pytest.raises(RuntimeError),
        transaction.atomic(),
    ):
        services.authenticate_bearer(issued.secret)
        raise RuntimeError("the request failed")
    assert callbacks == [] and last_used(issued) is None


@pytest.mark.django_db(transaction=True)
def test_used_outside_any_transaction_it_is_written_at_once(issued):
    services.authenticate_bearer(issued.secret)
    assert last_used(issued) is not None


@pytest.mark.django_db(transaction=True)
def test_failing_to_note_the_time_never_fails_the_request(issued, monkeypatch, caplog):
    def broken(token, now):
        raise OSError("disk full")

    monkeypatch.setattr(services, "_write_last_used", broken)
    with caplog.at_level("ERROR"), transaction.atomic():
        assert services.authenticate_bearer(issued.secret) is not None  # the commit still happens
    assert "disk full" in caplog.text  # logged by Django, not raised
    assert last_used(issued) is None


@pytest.mark.django_db(transaction=True)
def test_parallel_requests_with_one_key_do_not_wait_for_each_other_or_block_a_revoke(
    issued, member
):
    """The behaviour the deferred write is for. One request holds its transaction open (a slow tool
    call) after authenticating; while it does, a second request with the same key, and the owner
    revoking the key, must both get through. With the `UPDATE` made at once they would wait for
    the first to finish: the second on the row lock, then for the whole call."""
    holding, release = threading.Event(), threading.Event()
    outcome: dict[str, object] = {}

    def slow_request():
        try:
            with transaction.atomic():
                services.authenticate_bearer(issued.secret)
                holding.set()
                release.wait(timeout=20)  # the tool call, still running
        finally:
            connections.close_all()

    def parallel_request():
        try:
            with transaction.atomic():
                outcome["second"] = services.authenticate_bearer(issued.secret) is not None
        finally:
            connections.close_all()

    def revoke():
        try:
            outcome["revoked"] = services.revoke_token(issued.token, member).revoked_at is not None
        finally:
            connections.close_all()

    slow = threading.Thread(target=slow_request)
    slow.start()
    try:
        assert holding.wait(timeout=10)
        others = [threading.Thread(target=parallel_request), threading.Thread(target=revoke)]
        for thread in others:
            thread.start()
        for thread in others:
            thread.join(timeout=8)
        assert not any(thread.is_alive() for thread in others), "a request waited for the lock"
    finally:
        release.set()
        slow.join(timeout=20)
    # The revoke may land before or after the second request authenticates, so the second is either
    # answered or refused; what matters is that neither waited.
    assert outcome["revoked"] is True and "second" in outcome


@pytest.mark.django_db
def test_failed_attempts_never_touch_last_used(issued):
    services.authenticate_bearer("lt_pat_" + "z" * 43)
    assert AccessToken.objects.get(pk=issued.token.pk).last_used_at is None


# --- What a token may do ------------------------------------------------------------------------
def test_read_only_codes_are_valid_and_contain_no_write_permission():
    assert READ_ONLY_CODES <= PERMISSION_CODES
    assert set(READ_ONLY_CODES) == {
        "inventory.view",
        "loans.view",
        "loans.view_all",
        "storage.view",
        "storage.view_all",
        "audit.view",
    }
    assert not {c for c in READ_ONLY_CODES if c.endswith((".manage", ".request", ".ops"))}


@pytest.mark.django_db
def test_a_read_token_holds_only_the_read_only_permissions_of_its_owner(make_user):
    staff = make_user("staff@example.com", role="OSC Staff")
    read = services.create_token(staff, name="Look").token
    write = services.create_token(staff, name="Act", scope="read_write").token
    read, write = (
        AccessToken.objects.select_related("user__role").get(pk=t.pk) for t in (read, write)
    )

    assert read.effective_permissions == staff.permission_codes & READ_ONLY_CODES
    assert read.effective_permissions
    assert not read.has_permission("loans.manage")
    assert read.has_permission("loans.view_all")
    assert write.effective_permissions == staff.permission_codes
    assert write.has_permission("loans.manage")


@pytest.mark.django_db
def test_a_token_never_exceeds_its_owners_role(member):
    write = AccessToken.objects.get(
        pk=services.create_token(member, name="Act", scope="read_write").token.pk
    )
    assert write.effective_permissions == member.permission_codes
    assert not write.has_permission("loans.manage")
    assert not write.has_permission("users.manage")


@pytest.mark.django_db
def test_an_administrators_read_token_is_still_only_read(make_user):
    admin = make_user("admin@example.com", role="Admin")
    token = services.create_token(admin, name="Look").token
    token = AccessToken.objects.select_related("user__role").get(pk=token.pk)
    assert token.effective_permissions == READ_ONLY_CODES


@pytest.mark.django_db
def test_permissions_follow_the_owners_role_live_on_every_authentication(make_user):
    role = Role.objects.create(name="Temp", permissions=["inventory.view", "loans.request"])
    user = make_user("temp@example.com", role="Temp")
    issued = services.create_token(user, name="Act", scope="read_write")

    token, _ = services.authenticate_bearer(issued.secret)
    assert token.has_permission("loans.request")

    role.permissions = ["inventory.view"]
    role.save()
    token, _ = services.authenticate_bearer(issued.secret)
    assert not token.has_permission("loans.request")
    assert token.has_permission("inventory.view")

    user.role = Role.objects.get(name="Viewer")
    user.save()
    token, _ = services.authenticate_bearer(issued.secret)
    assert token.effective_permissions == user.role.effective_permissions


@pytest.mark.django_db
def test_a_deactivated_owner_leaves_the_token_with_no_permissions(issued, member):
    token = AccessToken.objects.select_related("user__role").get(pk=issued.token.pk)
    assert token.effective_permissions
    member.is_active = False
    member.save()
    token = AccessToken.objects.select_related("user__role").get(pk=issued.token.pk)
    assert token.effective_permissions == frozenset()


# --- The secret does not leak -------------------------------------------------------------------
@pytest.mark.django_db
def test_nothing_printable_about_a_token_contains_the_secret(issued):
    secret = issued.secret
    assert secret not in repr(issued)
    assert secret not in str(issued)
    assert secret not in repr(issued.token) + str(issued.token)
    assert issued.token.token_hash not in repr(issued.token) + str(issued.token)
    # The field is still reachable by name: the API reads it from there for the one-time reveal.
    assert issued.secret == secret


@pytest.mark.django_db
def test_error_reports_hide_the_secret_when_creation_fails_part_way(member, monkeypatch, settings):
    """Django's debug page and error emails show local variables; the secret must not be there."""
    settings.DEBUG = False  # the safe filter only cleanses when DEBUG is off, as in production

    def boom(*args, **kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(services.audit, "record", boom)
    with pytest.raises(RuntimeError) as caught:
        services.create_token(member, name="Doomed")

    reporter = SafeExceptionReporterFilter()
    shown = []
    traceback = caught.value.__traceback__
    while traceback is not None:
        shown.append(reporter.get_traceback_frame_variables(None, traceback.tb_frame))
        traceback = traceback.tb_next
    assert "lt_pat_" not in repr(shown)
    assert not AccessToken.objects.exists()  # and nothing half-created is left behind


@pytest.mark.django_db
def test_failed_authentication_logs_nothing(issued, caplog):
    with caplog.at_level(0):
        services.authenticate_bearer(issued.secret[:-1] + "!")
        services.authenticate_bearer("lt_pat_" + "q" * 43)
    assert caplog.records == []
