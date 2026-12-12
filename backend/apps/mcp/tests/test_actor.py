"""KeyActor: the owner as far as the key lets them act, which is what the REST helpers are given."""

import pytest

from apps.accounts.models import Role
from apps.accounts.permissions import READ_ONLY_CODES
from apps.accounts.scope import scope_to_committees
from apps.catalog.models import Committee
from apps.mcp.actor import KeyActor

pytestmark = pytest.mark.django_db


def actor_for(issue_key, user, scope):
    token, _secret = issue_key(user, scope)
    return KeyActor(token)


def test_a_read_and_act_key_is_its_owner_as_far_as_the_helpers_can_tell(issue_key, staff):
    actor = actor_for(issue_key, staff, "read_write")
    assert actor.user == staff and actor.pk == actor.id == staff.pk
    assert actor.is_authenticated is True
    assert actor.permission_codes == staff.permission_codes
    assert actor.committee_ids == staff.committee_ids
    assert actor.has_permission("loans.manage") and actor.has_any_permission("x.y", "loans.manage")


def test_a_read_only_key_keeps_the_owners_committees_but_only_the_looking_permissions(
    issue_key, staff
):
    actor = actor_for(issue_key, staff, "read")
    assert actor.committee_ids == staff.committee_ids
    assert actor.permission_codes == staff.permission_codes & READ_ONLY_CODES
    assert actor.has_permission("loans.view_all")
    assert not actor.has_permission("loans.manage")
    assert not actor.has_any_permission("loans.manage", "storage.manage", "inventory.manage")


def test_a_deactivated_owner_leaves_the_actor_with_no_permissions(issue_key, staff):
    token, _secret = issue_key(staff, "read_write")
    staff.is_active = False
    staff.save()
    token.user.refresh_from_db()
    token.user.__dict__.pop("permission_codes", None)
    assert KeyActor(token).permission_codes == frozenset()


def test_committee_scoping_with_an_actor_is_the_owners(issue_key, member, staff):
    from apps.loans.models import Loan

    wic, osc = Committee.objects.get(name="WIC"), Committee.objects.get(name="OSC")
    for committee in (wic, osc):
        Loan.objects.create(
            committee=committee,
            contact_name="x",
            needed_from="2026-12-20",
            due_date="2026-12-21",
        )
    everything = Loan.objects.all()

    mine = scope_to_committees(
        actor_for(issue_key, member, "read_write"), everything, view_all=("loans.view_all",)
    )
    assert {loan.committee_id for loan in mine} == {wic.pk}

    all_of_them = scope_to_committees(
        actor_for(issue_key, staff, "read"), everything, view_all=("loans.view_all",)
    )
    assert {loan.committee_id for loan in all_of_them} == {wic.pk, osc.pk}


def test_a_manage_only_role_sees_everything_with_a_read_and_act_key_but_not_with_a_read_key(
    issue_key, make_user
):
    """`loans.manage` lifts the committee scope for the owner. A read-only key does not hold it, so
    its view is no wider than its own permissions say: the key never sees more than its owner."""
    from apps.loans.models import Loan

    Role.objects.create(name="Manager without view", permissions=["loans.manage", "loans.view"])
    user = make_user("m@example.com", role="Manager without view", committees=["WIC"])
    for name in ("WIC", "OSC"):
        Loan.objects.create(
            committee=Committee.objects.get(name=name),
            contact_name="x",
            needed_from="2026-12-20",
            due_date="2026-12-21",
        )
    codes = ("loans.view_all", "loans.manage")
    wide = scope_to_committees(
        actor_for(issue_key, user, "read_write"), Loan.objects.all(), view_all=codes
    )
    narrow = scope_to_committees(
        actor_for(issue_key, user, "read"), Loan.objects.all(), view_all=codes
    )
    assert wide.count() == 2 and narrow.count() == 1


def test_the_repr_names_no_secret(issue_key, member):
    token, secret = issue_key(member, "read")
    assert secret not in repr(KeyActor(token)) and token.token_hash not in repr(KeyActor(token))
