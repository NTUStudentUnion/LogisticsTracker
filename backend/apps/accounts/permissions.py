"""The permission registry.

Permissions are fixed in code (so the API can enforce them); *roles* are data that administrators
configure by ticking permissions. To add a capability: add a `PermissionDef` here, enforce it in
the relevant viewset's `permission_map`, then grant it to roles (the seed grants it to the default
ones; administrators can tick it for custom roles in the UI).

Scoping convention
    `<module>.view`      see rows belonging to the user's own committees only
    `<module>.view_all`  see every committee's rows

Read-only permissions
    A permission that can only *look* is marked `read_only=True`. A personal access token with the
    "read" scope holds only those (see `READ_ONLY_CODES`), whatever its owner's role grants. The
    default is False, so a new permission is never usable through a read-only token until someone
    decides it should be.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionDef:
    code: str
    label: str
    group: str
    description: str
    read_only: bool = False


PERMISSIONS: tuple[PermissionDef, ...] = (
    # Inventory
    PermissionDef(
        "inventory.view",
        "View inventory",
        "Inventory",
        "See union equipment and how many of each are available to borrow.",
        read_only=True,
    ),
    PermissionDef(
        "inventory.manage",
        "Manage inventory",
        "Inventory",
        "Add, edit and retire equipment; correct owned and damaged counts.",
    ),
    # Loans
    PermissionDef(
        "loans.view",
        "View own committee's loans",
        "Loans",
        "See loans and requests belonging to the user's own committees.",
        read_only=True,
    ),
    PermissionDef(
        "loans.view_all",
        "View all loans",
        "Loans",
        "See every committee's loans and requests.",
        read_only=True,
    ),
    PermissionDef(
        "loans.request",
        "Request loans",
        "Loans",
        "Submit loan requests for the user's own committees and cancel them while pending.",
    ),
    PermissionDef(
        "loans.manage",
        "Manage loans",
        "Loans",
        "Approve or reject requests, issue items, record returns, and record loans directly.",
    ),
    # Storage
    PermissionDef(
        "storage.view",
        "View own committee's storage",
        "Storage",
        "See items stored by, and storage requests from, the user's own committees.",
        read_only=True,
    ),
    PermissionDef(
        "storage.view_all",
        "View all storage",
        "Storage",
        "See every committee's stored items and storage requests.",
        read_only=True,
    ),
    PermissionDef(
        "storage.request",
        "Request storage changes",
        "Storage",
        "Ask to put items in or take them out for the user's own committees.",
    ),
    PermissionDef(
        "storage.manage",
        "Manage storage",
        "Storage",
        "Approve or reject storage requests and record put-ins and take-outs.",
    ),
    # Administration
    PermissionDef(
        "catalog.manage",
        "Manage lists",
        "Administration",
        "Edit committees, locations and return conditions.",
    ),
    PermissionDef(
        "users.manage",
        "Manage users",
        "Administration",
        "Invite users, assign roles and committees, and deactivate accounts.",
    ),
    PermissionDef(
        "roles.manage",
        "Manage roles",
        "Administration",
        "Create roles and choose which permissions they hold.",
    ),
    PermissionDef(
        "audit.view",
        "View audit log",
        "Administration",
        "See who changed what, and when.",
        read_only=True,
    ),
    PermissionDef(
        "settings.manage",
        "Manage settings",
        "Administration",
        "Change reminder timing and other system settings; inspect the email outbox.",
    ),
    # Notifications
    PermissionDef(
        "notifications.ops",
        "Receive OSC notifications",
        "Notifications",
        "Be offered (and by default receive) new-request, stock alert and weekly digest emails.",
    ),
)

PERMISSION_CODES: frozenset[str] = frozenset(p.code for p in PERMISSIONS)

# The codes a personal access token with the "read" scope may hold: looking, never changing.
READ_ONLY_CODES: frozenset[str] = frozenset(p.code for p in PERMISSIONS if p.read_only)


# Permissions that include a narrower one: whoever holds the key may also hand out the narrower
# one. `*.view_all` is `*.view` without the committee limit, and `*.manage` can already request on
# any committee's behalf. Used only to decide what a person may give to others (see
# `services.ensure_can_give_role`): nothing here grants anything to the holder.
IMPLIES: dict[str, frozenset[str]] = {
    "loans.view_all": frozenset({"loans.view"}),
    "storage.view_all": frozenset({"storage.view"}),
    "loans.manage": frozenset({"loans.request"}),
    "storage.manage": frozenset({"storage.request"}),
}


def with_implied(codes) -> frozenset[str]:
    """`codes` plus the narrower permissions they include."""
    held = set(codes)
    for code in list(held):
        held |= IMPLIES.get(code, frozenset())
    return frozenset(held)


def is_valid_code(code: str) -> bool:
    return code in PERMISSION_CODES
