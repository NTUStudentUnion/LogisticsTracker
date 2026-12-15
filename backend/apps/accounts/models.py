from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.functional import cached_property

from apps.core.models import TimeStampedModel

from .contacts import TELEGRAM_MAX_LENGTH, validate_telegram_handle
from .names import name_from_email
from .permissions import PERMISSION_CODES, READ_ONLY_CODES


class Role(TimeStampedModel):
    """A named bundle of permission codes. Configurable by administrators."""

    name = models.CharField(max_length=60)
    description = models.CharField(max_length=240, blank=True)
    permissions = models.JSONField(
        default=list, blank=True, help_text="List of permission codes from the registry."
    )
    grants_all = models.BooleanField(
        default=False,
        help_text="Holds every permission, including ones added in future. Not editable.",
    )
    is_system = models.BooleanField(
        default=False, help_text="Seeded role: cannot be renamed or deleted."
    )

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(Lower("name"), name="role_name_ci_unique")]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        unknown = sorted(set(self.permissions) - PERMISSION_CODES)
        if unknown:
            raise ValidationError(
                {"permissions": f"Unknown permission codes: {', '.join(unknown)}"}
            )

    @property
    def effective_permissions(self) -> frozenset[str]:
        if self.grants_all:
            return PERMISSION_CODES
        return frozenset(self.permissions) & PERMISSION_CODES


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def get_by_natural_key(self, email: str) -> "User":
        return self.get(email__iexact=email)

    def create_user(self, email: str, display_name: str = "", **extra) -> "User":
        """Without a display name the account is called by a name guessed from the email, and the
        person is asked to choose their own the first time they sign in
        (`display_name_confirmed`)."""
        email = self.normalize_email(email).lower()
        if not email:
            raise ValueError("An email address is required.")
        if "role" not in extra and "role_id" not in extra:
            raise ValueError("A role is required.")
        display_name = (display_name or "").strip()
        extra.setdefault("display_name_confirmed", bool(display_name))
        user = self.model(email=email, display_name=display_name or name_from_email(email), **extra)
        user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, display_name: str = "", password=None, **extra):
        role, _ = Role.objects.get_or_create(
            name="Admin",
            defaults={"grants_all": True, "is_system": True, "description": "Full access."},
        )
        user = self.create_user(email, display_name, role=role, **extra)
        if password:
            user.set_password(password)
            user.save(update_fields=["password"])
        return user


class Theme(models.TextChoices):
    """The colour scheme a person prefers. `system` follows the device and is the default."""

    SYSTEM = "system", "Follow my device"
    LIGHT = "light", "Light"
    DARK = "dark", "Dark"


class User(TimeStampedModel, AbstractBaseUser):
    """A person allowed to sign in. Created by invitation; bound to a Microsoft account on first
    sign-in (`microsoft_oid`). There are no passwords except for the optional break-glass Django
    admin login."""

    # `unique` satisfies Django's USERNAME_FIELD check; the Lower() constraint below also makes the
    # uniqueness case-insensitive at the database level.
    email = models.EmailField(max_length=254, unique=True)
    display_name = models.CharField(max_length=120)
    display_name_confirmed = models.BooleanField(
        default=True,
        db_default=True,
        help_text=(
            "False while the display name is only a guess (from the email, then from Microsoft"
            " at sign-in); the person is asked to choose their name, which sets it."
        ),
    )
    phone = models.CharField(max_length=40, blank=True)
    telegram = models.CharField(
        max_length=TELEGRAM_MAX_LENGTH,
        blank=True,
        db_default="",
        validators=[validate_telegram_handle],
        help_text="Telegram username, written with the @ in front (@example). Blank if not given.",
    )
    profile_completed = models.BooleanField(
        default=False,
        # In the database the column starts true: everyone who exists has already been through
        # sign-in, and the previous release's inserts do not know the column.
        db_default=True,
        help_text=(
            "False until the person has been through the welcome step that asks for their name,"
            " phone and Telegram at their first sign-in; the app shows it before anything else."
        ),
    )
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="users")
    committees = models.ManyToManyField("catalog.Committee", blank=True, related_name="members")
    microsoft_oid = models.CharField(max_length=64, null=True, blank=True, unique=True)
    is_active = models.BooleanField(default=True)
    theme = models.CharField(
        max_length=10,
        choices=Theme.choices,
        default=Theme.SYSTEM,
        help_text="Light or dark appearance; `system` follows the person's device.",
    )
    invited_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="invitees"
    )

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["display_name"]

    class Meta:
        ordering = ["display_name", "email"]
        constraints = [models.UniqueConstraint(Lower("email"), name="user_email_ci_unique")]

    def __str__(self) -> str:
        return self.display_name or self.email

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    # --- Role-based access ------------------------------------------------------------------
    @cached_property
    def permission_codes(self) -> frozenset[str]:
        if not self.is_active:
            return frozenset()
        return self.role.effective_permissions

    def has_permission(self, code: str) -> bool:
        return code in self.permission_codes

    def has_any_permission(self, *codes: str) -> bool:
        return any(code in self.permission_codes for code in codes)

    @cached_property
    def committee_ids(self) -> frozenset[int]:
        return frozenset(self.committees.values_list("id", flat=True))

    @property
    def invitation_pending(self) -> bool:
        return self.microsoft_oid is None

    # --- Django admin compatibility (break-glass only) --------------------------------------
    @property
    def is_staff(self) -> bool:
        return self.is_active and self.role.grants_all

    @property
    def is_superuser(self) -> bool:
        return self.is_staff

    def has_perm(self, perm: str, obj=None) -> bool:
        return self.is_staff

    def has_module_perms(self, app_label: str) -> bool:
        return self.is_staff


class TokenScope(models.TextChoices):
    """What a personal access token may do, whatever its owner's role allows."""

    READ = "read", "Read only"
    READ_WRITE = "read_write", "Read and act"


class TokenStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    EXPIRED = "expired", "Expired"
    REVOKED = "revoked", "Revoked"


class AccessTokenQuerySet(models.QuerySet["AccessToken"]):
    def active(self, now=None) -> "AccessTokenQuerySet":
        """Tokens that can still be used: not revoked and not yet expired."""
        return self.filter(revoked_at__isnull=True, expires_at__gt=now or timezone.now())


class AccessToken(models.Model):
    """A personal access token: lets one person's AI assistant use the MCP endpoint as them.

    Only the SHA-256 digest of the token is stored (`token_hash`), plus a short non-secret `prefix`
    for display; the token itself is shown once, when it is created, and cannot be recovered. A
    token never holds permissions of its own: what it may do is the owner's *current* role
    permissions, narrowed by its scope (see `effective_permissions`). Revoked rows are kept for the
    audit trail.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="access_tokens")
    name = models.CharField(
        max_length=60, help_text="What the key is for, e.g. 'Laptop assistant'."
    )
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    prefix = models.CharField(
        max_length=12, editable=False, help_text="The first characters of the key, for display."
    )
    scope = models.CharField(max_length=12, choices=TokenScope.choices, default=TokenScope.READ)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    last_used_at = models.DateTimeField(null=True, blank=True, editable=False)
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Set for a token that an OAuth connection issued (an assistant that signed in, rather than one
    # given a key by hand). Those are short-lived and renewed behind the scenes, so they are not
    # "keys" as far as the person's list and the limit of ten are concerned.
    connection = models.ForeignKey(
        "OAuthConnection",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.CASCADE,
        related_name="access_tokens",
    )

    objects = AccessTokenQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        # Never the hash or the token: this ends up in logs, the Django admin and error reports.
        return f"{self.name} ({self.user_id})"

    def status_at(self, now=None) -> str:
        now = now or timezone.now()
        if self.revoked_at is not None:
            return TokenStatus.REVOKED
        if self.expires_at <= now:
            return TokenStatus.EXPIRED
        return TokenStatus.ACTIVE

    @property
    def status(self) -> str:
        return self.status_at()

    @property
    def is_active(self) -> bool:
        return self.status == TokenStatus.ACTIVE

    @property
    def allows_write(self) -> bool:
        return self.scope == TokenScope.READ_WRITE

    @property
    def effective_permissions(self) -> frozenset[str]:
        """What this token may do: the owner's role permissions as they are *now* (nothing at all
        once the owner is deactivated), narrowed to the read-only ones for a "read" token.

        Read it from a token loaded for this request: the owner's permissions are cached on the
        instance, so a long-lived token object would hold a stale answer."""
        codes = self.user.permission_codes
        return codes if self.allows_write else codes & READ_ONLY_CODES

    def has_permission(self, code: str) -> bool:
        return code in self.effective_permissions

    def has_any_permission(self, *codes: str) -> bool:
        return any(code in self.effective_permissions for code in codes)


class OAuthClient(models.Model):
    """An assistant app that registered itself (RFC 7591) so that people can sign it in.

    Registration is open to anyone who can reach the server, so a client proves nothing about who
    it is: its name is whatever it said, and all it holds is a list of places it may be sent back
    to. A person decides on the consent screen, which shows where the answer will go. Public clients
    only (no secret): they prove themselves with PKCE.
    """

    client_id = models.CharField(max_length=64, unique=True, editable=False)
    name = models.CharField(max_length=60)
    redirect_uris = models.JSONField(default=list)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.client_id})"


class OAuthConnection(models.Model):
    """One person's consent for one assistant: what it may do (`scope`) and until when.

    The assistant holds a short-lived access token (an `AccessToken` row pointing here) and a
    refresh token (only its hash is kept, `refresh_hash`) to get the next one. The refresh token is
    rotated each time it is used; presenting an old one again means it was copied, so the whole
    connection is revoked, except that the one just replaced is forgiven for a minute (a client that
    lost the response to its refresh asks again). A connection ends at `expires_at` whatever it is
    doing: there is no connection that never expires, as there is no such key.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="oauth_connections")
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name="connections")
    scope = models.CharField(max_length=12, choices=TokenScope.choices, default=TokenScope.READ)
    prefix = models.CharField(
        max_length=12,
        editable=False,
        help_text="Non-secret characters that name this connection in the audit log.",
    )
    refresh_hash = models.CharField(
        max_length=64, unique=True, null=True, blank=True, editable=False
    )
    previous_refresh_hash = models.CharField(max_length=64, null=True, blank=True, editable=False)
    # When `refresh_hash` was last replaced by a rotation. A refresh token that has just been
    # replaced is answered as a retry (not as a copy) for a short while after this moment; null
    # means "no grace", so a connection last rotated by a release that did not record it behaves
    # as it always did.
    refresh_rotated_at = models.DateTimeField(null=True, blank=True, editable=False)
    # A second refresh token that is still good beside `refresh_hash`: set when a retry is
    # answered, because the response it replays may have reached the client after all (two of its
    # workers refreshing at the same moment each hold one of the two). Using either one retires
    # the other.
    alternate_refresh_hash = models.CharField(max_length=64, null=True, blank=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.client.name} ({self.user_id})"

    def status_at(self, now=None) -> str:
        now = now or timezone.now()
        if self.revoked_at is not None:
            return TokenStatus.REVOKED
        if self.expires_at <= now:
            return TokenStatus.EXPIRED
        return TokenStatus.ACTIVE

    @property
    def status(self) -> str:
        return self.status_at()


class OAuthCode(models.Model):
    """A single-use authorisation code: what the person's consent turns into for a moment.

    Only its hash is stored. It is good for two minutes, once; trading it in (or trying to) uses it
    up, and a second try revokes the connection it made."""

    code_hash = models.CharField(max_length=64, unique=True, editable=False)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name="codes")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="oauth_codes")
    scope = models.CharField(max_length=12, choices=TokenScope.choices)
    redirect_uri = models.CharField(max_length=2000)
    code_challenge = models.CharField(max_length=128)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True, editable=False)
    connection = models.ForeignKey(
        OAuthConnection, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    def __str__(self) -> str:
        # Never the hash: this ends up in logs and error reports.
        return f"code for {self.client_id} ({self.user_id})"
