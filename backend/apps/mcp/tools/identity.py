"""Who the assistant is acting as."""

from typing import Any

from django.utils import timezone

from apps.accounts.models import TokenScope
from apps.accounts.serializers import AccessTokenSerializer, MeSerializer
from apps.mcp.registry import ANY, NO_ARGUMENTS, ToolContext, tool


@tool(
    name="whoami",
    title="Who am I acting as",
    description=(
        "Shows who this access key acts as: the person's name, email and role, the committees "
        "they belong to, what this key may do right now (its permission codes, and whether it can "
        "only look or can also make requests and decisions), when it expires, and today's date in "
        "Singapore time. Call it first if you are unsure what you are able to do."
    ),
    input_schema=NO_ARGUMENTS,
    permissions=ANY,
)
def whoami(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    me = MeSerializer(ctx.user).data
    key = AccessTokenSerializer(ctx.token).data
    return {
        "today": timezone.localdate().isoformat(),
        "user": {
            "id": me["id"],
            "email": me["email"],
            "display_name": me["display_name"],
            "role": me["role"]["name"],
        },
        # An explicit list of fields, so one added to the session serializer later does not reach an
        # assistant unless someone decides it should. The full name and division are what let the
        # assistant say "the Operations Support Committee" to a person who only ever hears "OSC".
        "committees": [
            {field: committee[field] for field in ("id", "name", "full_name", "division")}
            for committee in sorted(
                me["committees"], key=lambda committee: committee["name"].lower()
            )
        ],
        # The key's own permissions, not its owner's: a read-only key lists only the looking ones.
        "permissions": sorted(ctx.token.effective_permissions),
        "access_key": {
            "name": key["name"],
            "access": TokenScope(key["scope"]).label,
            "scope": key["scope"],
            "can_act": ctx.token.allows_write,
            "expires_at": key["expires_at"],
        },
    }
