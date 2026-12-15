"""Default roles and the first administrator. Idempotent; never overwrites edited roles."""

from django.conf import settings

from .models import Role, User
from .names import name_from_email

DEFAULT_ROLES = [
    {
        "name": "Admin",
        "description": "Full access, including users, roles and settings.",
        "grants_all": True,
        "permissions": [],
    },
    {
        "name": "OSC Manager",
        "description": "Runs the store room: all operations plus lists, users, audit and settings.",
        "permissions": [
            "inventory.view",
            "inventory.manage",
            "loans.view_all",
            "loans.request",
            "loans.manage",
            "storage.view_all",
            "storage.request",
            "storage.manage",
            "catalog.manage",
            "users.manage",
            "audit.view",
            "settings.manage",
            "notifications.ops",
        ],
    },
    {
        "name": "OSC Staff",
        "description": "Handles day-to-day loans and storage for every committee.",
        "permissions": [
            "inventory.view",
            "inventory.manage",
            "loans.view_all",
            "loans.request",
            "loans.manage",
            "storage.view_all",
            "storage.request",
            "storage.manage",
            "notifications.ops",
        ],
    },
    {
        "name": "Committee Member",
        "description": "Requests loans and storage for their own committee and follows them.",
        "permissions": [
            "inventory.view",
            "loans.view",
            "loans.request",
            "storage.view",
            "storage.request",
        ],
    },
    {
        "name": "Viewer",
        "description": "Read-only view of inventory, loans and storage across committees.",
        "permissions": ["inventory.view", "loans.view_all", "storage.view_all"],
    },
]

DEFAULT_MEMBER_ROLE = "Committee Member"


def seed_roles() -> None:
    for spec in DEFAULT_ROLES:
        Role.objects.get_or_create(
            name__iexact=spec["name"],
            defaults={**spec, "is_system": True},
        )


def seed_initial_admin() -> User | None:
    """Invite INITIAL_ADMIN_EMAIL as an Admin when no active admin exists yet."""
    email = (settings.INITIAL_ADMIN_EMAIL or "").strip().lower()
    if not email:
        return None
    if User.objects.filter(role__grants_all=True, is_active=True).exists():
        return None
    admin_role = Role.objects.get(grants_all=True)
    user, created = User.objects.get_or_create(
        email__iexact=email,
        defaults={
            "email": email,
            "display_name": name_from_email(email),
            "display_name_confirmed": False,
            "role": admin_role,
        },
    )
    if not created and user.role_id != admin_role.id:
        user.role = admin_role
        user.is_active = True
        user.save(update_fields=["role", "is_active", "updated_at"])
    return user
