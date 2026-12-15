"""Account emails. These are transactional (no category), so they cannot be switched off."""

from apps.notifications.content import EmailContent, link
from apps.notifications.service import recipients_for, send

from .models import User


def send_invitation(user: User, invited_by: User) -> None:
    """Tell someone they have been given access.

    The wording avoids what looks like a request for credentials: no "invited", no "Sign in" and no
    mention of Microsoft. NTU's Microsoft 365 tenant dropped the earlier invitation ("You have been
    invited", "Sign in with your Microsoft account", a "Sign in" button) without a trace, and tests
    sent to an NTU mailbox on 15 Dec 2026 showed the Microsoft sentence alone sends a message to
    Junk and the rest stacks on top of it; this wording reached the inbox (`docs/decisions.md`).
    The sign-in page itself says to use the Microsoft account.
    """
    committees = ", ".join(user.committees.values_list("name", flat=True)) or "None yet"
    content = EmailContent(
        subject="Your access to the NTUSU Logistics Tracker",
        heading="Welcome to the Logistics Tracker",
        paragraphs=[
            f"{invited_by.display_name} has given you access to the NTUSU Logistics Tracker, "
            "where you can see which equipment the Union holds and request loans and storage.",
            "Use this email address when you open it.",
        ],
        details=[("Role", user.role.name), ("Committees", committees)],
        action_label="Open the Logistics Tracker",
        action_url=link("/"),
    )
    send(None, recipients_for(user), content, event="account.invited", related=("user", user.pk))
