"""Committee scoping: users without a `*.view_all` permission only see their own committees."""

from django.db.models import QuerySet


def scope_to_committees(
    user,
    queryset: QuerySet,
    *,
    view_all: str | tuple[str, ...],
    committee_field: str = "committee",
) -> QuerySet:
    """Return `queryset` as is for users holding any of the `view_all` permissions, else only the
    rows of the user's own committees."""
    codes = (view_all,) if isinstance(view_all, str) else tuple(view_all)
    if user.has_any_permission(*codes):
        return queryset
    return queryset.filter(**{f"{committee_field}__in": user.committee_ids})


def can_act_for_committee(user, committee_id: int, *, manage: str) -> bool:
    """True if `user` may create records for `committee_id`: managers for anyone, others only for
    committees they belong to."""
    return user.has_permission(manage) or committee_id in user.committee_ids
