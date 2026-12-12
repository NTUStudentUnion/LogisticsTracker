"""The person behind an access key, as far as the key lets them act.

The REST API's helpers (`scope_to_committees`, the serializers' `actions` flags, the dashboard)
decide what to show by asking a *user* what it may do. A key may do less than its owner: a read-only
key holds none of the owner's changing permissions. Handing those helpers the real `User` would
show a read-only key an "Approve" action it can never take, so a tool gives them a `KeyActor`
instead: the owner's committees, and exactly the permissions the key holds.

For a key with the *Read and act* scope the two are the same, which is what makes a tool's output
equal the REST API's for that person. Services and audit entries are different: they need the real
owner (`ToolContext.user`), because the person is who acted.
"""

from apps.accounts.models import AccessToken, User


class KeyActor:
    """Answers what the REST helpers ask of `request.user`, from the key's point of view."""

    is_authenticated = True

    def __init__(self, token: AccessToken) -> None:
        self._token = token

    @property
    def user(self) -> User:
        return self._token.user

    @property
    def pk(self) -> int:
        return self._token.user.pk

    id = pk

    @property
    def committee_ids(self) -> frozenset[int]:
        """The owner's own committees: committee scoping is theirs, whatever the key's scope."""
        return self._token.user.committee_ids

    @property
    def permission_codes(self) -> frozenset[str]:
        return self._token.effective_permissions

    def has_permission(self, code: str) -> bool:
        return self._token.has_permission(code)

    def has_any_permission(self, *codes: str) -> bool:
        return self._token.has_any_permission(*codes)

    def __repr__(self) -> str:
        return f"<KeyActor for user {self.pk}>"
