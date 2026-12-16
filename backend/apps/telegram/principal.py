"""The bot acts through the MCP tools, as the person, with their linked account's access.

The tools (`apps/mcp/tools`) are the one place that says what looking things up and carrying out
the loan and storage workflow means: who may use which, what they are shown, what is validated,
what is audited, what is emailed. An access key is what they normally run under.
`TelegramPrincipal` is what a linked Telegram account runs under: it answers the few questions a
key answers (whose is it, may it change things, what may it do right now) from the person's
*current* role and the access they chose, and it names itself in the audit log (`Telegram: <id>`,
which the site's audit page shows as "via Telegram"). Nothing here widens anything: a read account
holds only the read-only permissions, as a read-only key does, and a tool a person may not use is
refused by the same rule that hides it from an assistant.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

from apps.accounts.models import User
from apps.accounts.permissions import READ_ONLY_CODES
from apps.mcp.protocol import InvalidArguments, ProtocolError
from apps.mcp.server import McpServer

from .models import TelegramAccount

logger = logging.getLogger(__name__)


class TelegramPrincipal:
    """Stands in for an `AccessToken` for one request. Build it from an account loaded for this
    request: it reads the person's role from it, so a stale object would answer for a stale role."""

    name = "Telegram"

    def __init__(self, account: TelegramAccount) -> None:
        self.account = account
        self.pk = account.pk

    @property
    def user(self) -> User:
        return self.account.user

    @property
    def prefix(self) -> str:
        return str(self.account.telegram_id)

    @property
    def via_label(self) -> str:
        return f"Telegram: {self.account.telegram_id}"

    @property
    def allows_write(self) -> bool:
        return self.account.allows_write

    @property
    def effective_permissions(self) -> frozenset[str]:
        codes = self.user.permission_codes
        return codes if self.allows_write else codes & READ_ONLY_CODES

    def has_permission(self, code: str) -> bool:
        return code in self.effective_permissions

    def has_any_permission(self, *codes: str) -> bool:
        return any(code in self.effective_permissions for code in codes)


@dataclass
class Outcome:
    """What a tool call came to: the data, or why it did not."""

    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    code: str = ""

    @property
    def forbidden(self) -> bool:
        return self.code == "forbidden"


def call(account: TelegramAccount, tool: str, **arguments: Any) -> Outcome:
    """Run `tool` as the person. Never raises for what a person can fix (a refusal, a bad argument,
    a rule): those come back as `Outcome(ok=False)` with a message that is safe to show."""
    server = McpServer(TelegramPrincipal(account))
    try:
        result = server.call_tool(tool, arguments)
    except InvalidArguments as exc:
        return Outcome(False, message=str(exc)[:300], code="invalid_arguments")
    except ProtocolError:
        logger.error("The Telegram bot asked for a tool that does not exist: %s", tool)
        return Outcome(False, message="That is not something I can do.", code="unknown_tool")
    structured = result.get("structuredContent") or {}
    if result.get("isError"):
        error = structured.get("error") or {}
        return Outcome(
            False,
            message=str(error.get("detail", "That did not work."))[:500],
            code=error.get("code", ""),
        )
    return Outcome(True, data=structured)


def can(account: TelegramAccount, *codes: str) -> bool:
    return TelegramPrincipal(account).has_any_permission(*codes)
