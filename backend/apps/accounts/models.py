from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.utils.functional import cached_property

from apps.core.models import TimeStampedModel

from .permissions import PERMISSION_CODES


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
        email = self.normalize_email(email).lower()
        if not email:
            raise ValueError("An email address is required.")
        if "role" not in extra and "role_id" not in extra:
            raise ValueError("A role is required.")
        user = self.model(email=email, display_name=display_name or email.split("@")[0], **extra)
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
    phone = models.CharField(max_length=40, blank=True)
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
