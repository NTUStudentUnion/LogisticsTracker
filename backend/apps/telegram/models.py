from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.accounts.models import TokenScope
from apps.core.models import TimeStampedModel


class LinkMethod(models.TextChoices):
    OTP_SITE = "otp_site", "Code sent by the bot (started on the site)"
    OTP_BOT = "otp_bot", "Code from the bot (started in Telegram)"
    OAUTH = "oauth", "Telegram login"


class TelegramAccount(TimeStampedModel):
    """One person's linked Telegram account. The identity is the numeric Telegram id, which never
    changes; the username is only what Telegram last said it was (people rename themselves), kept so
    the profile can show it and so the typed handle can be checked against it."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram_account"
    )
    telegram_id = models.BigIntegerField(unique=True)
    username = models.CharField(max_length=32, blank=True, help_text="Without the @. May be blank.")
    # What the bot may do for this person, chosen by them: read only until they say otherwise. It is
    # the same two choices an access key has, and works the same way (the owner's *current* role,
    # narrowed to the read-only permissions for "read").
    access = models.CharField(max_length=12, choices=TokenScope.choices, default=TokenScope.READ)
    method = models.CharField(max_length=10, choices=LinkMethod.choices)
    linked_at = models.DateTimeField(default=timezone.now)
    # False once Telegram refused a message because the person blocked the bot or never opened a
    # chat with it; true again as soon as they write to it.
    can_message = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"user {self.user_id} / telegram {self.telegram_id}"

    @property
    def allows_write(self) -> bool:
        return self.access == TokenScope.READ_WRITE


class LinkChallenge(TimeStampedModel):
    """A link being set up by a one-time code (OTP).

    `site`: a signed-in person asked for it (`user` set). They open a `t.me` link holding a random
    token, the bot tells the site which Telegram account pressed Start (`telegram_id` is filled in),
    sends that account a code, and the person types the code on the site.
    `bot`: someone sent the bot `/link` (`telegram_id` set, `user` empty). The bot gives them a code
    and they type it on their Profile page, which links *that* signed-in person to *that* account.

    Only keyed digests are stored (the code is eight digits, so a bare hash could be reversed; the
    key is the site's secret). A challenge is used once, expires in ten minutes and allows five
    wrong guesses."""

    class Origin(models.TextChoices):
        SITE = "site", "Started on the site"
        BOT = "bot", "Started in Telegram"

    origin = models.CharField(max_length=4, choices=Origin.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    telegram_id = models.BigIntegerField(null=True, blank=True)
    telegram_username = models.CharField(max_length=32, blank=True)
    start_token_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    code_hash = models.CharField(max_length=64, null=True, blank=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    # Set when the person has typed a right code and been shown which Telegram account it is; only
    # then can they confirm.
    verified_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["code_hash"]), models.Index(fields=["expires_at"])]

    def __str__(self) -> str:  # never the digests: this ends up in logs and error reports
        return f"{self.origin} link challenge {self.pk}"


class Pending(TimeStampedModel):
    """Something the person has to confirm with a tap, or a question the bot is waiting to have
    answered: one row each, bound to the Telegram account it was shown to and used once.

    `kind` is `confirm` (a change, with the tool and its arguments in `payload`) or `unlink`. The
    row's id is not a secret, but it is only ever honoured for the account it was made for, while
    that account is still linked, and until `expires_at`."""

    telegram_id = models.BigIntegerField(db_index=True)
    kind = models.CharField(max_length=20)
    payload = models.JSONField(default=dict)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.kind} for telegram {self.telegram_id}"


class Conversation(TimeStampedModel):
    """Where one person is in a guided request (one row per Telegram account): the flow, the step
    and what they have answered so far. Dropped after a quarter of an hour of silence."""

    telegram_id = models.BigIntegerField(unique=True)
    flow = models.CharField(max_length=30)
    state = models.JSONField(default=dict)
    expires_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"{self.flow} for telegram {self.telegram_id}"


class SeenUpdate(models.Model):
    """The updates the gateway has handled (Telegram's `update_id`), so a delivery that is repeated
    (a timeout, a retry) is answered with nothing instead of being done twice."""

    update_id = models.BigIntegerField(primary_key=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    def __str__(self) -> str:
        return f"update {self.update_id}"


class TelegramPreference(TimeStampedModel):
    """A person's explicit choice to receive one notification category on Telegram. No row means
    "use the default", which is on: whatever they get by email they also get here, once linked."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram_preferences"
    )
    category = models.CharField(max_length=40)
    enabled = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "category"], name="telegram_pref_unique")
        ]

    def __str__(self) -> str:
        return f"{self.user_id}:{self.category}={'on' if self.enabled else 'off'}"


class TelegramMessage(TimeStampedModel):
    """The Telegram outbox, like the email one: written in the same transaction as the change that
    caused it and delivered by the worker. It holds the chat id, not the person, so the note that
    says "you were unlinked" can still be delivered after the link is gone."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    chat_id = models.BigIntegerField()
    category = models.CharField(max_length=40, blank=True, help_text="Blank = not a category.")
    event = models.CharField(max_length=60)
    text = models.TextField(help_text="Telegram HTML.")
    buttons = models.JSONField(default=list, help_text="Rows of inline keyboard buttons.")
    related_type = models.CharField(max_length=40, blank=True)
    related_id = models.BigIntegerField(null=True, blank=True)
    dedupe_key = models.CharField(max_length=200, unique=True, null=True, blank=True)

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    last_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self) -> str:
        return f"{self.event} -> {self.chat_id} [{self.status}]"
