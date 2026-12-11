"""Account emails. These are transactional (no category), so they cannot be switched off."""

from apps.notifications.content import EmailContent, link
from apps.notifications.service import recipients_for, send

from .models import User


def send_invitation(user: User, invited_by: User) -> None:
    committees = ", ".join(user.committees.values_list("name", flat=True)) or "None yet"
    content = EmailContent(
        subject="You have been invited to the NTUSU Logistics Tracker",
        heading="You have been invited",
        paragraphs=[
            f"{invited_by.display_name} has given you access to the NTUSU Logistics Tracker, "
            "where you can see which equipment the Union holds and request loans and storage.",
            "Sign in with your Microsoft account. Use the same email address this message was "
            "sent to.",
        ],
        details=[("Role", user.role.name), ("Committees", committees)],
        action_label="Sign in",
        action_url=link("/login"),
    )
    send(None, recipients_for(user), content, event="account.invited", related=("user", user.pk))
