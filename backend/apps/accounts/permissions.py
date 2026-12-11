"""The permission registry.

Permissions are fixed in code (so the API can enforce them); *roles* are data that administrators
configure by ticking permissions. To add a capability: add a `PermissionDef` here, enforce it in
the relevant viewset's `permission_map`, then grant it to roles (the seed grants it to the default
ones; administrators can tick it for custom roles in the UI).

Scoping convention
    `<module>.view`      see rows belonging to the user's own committees only
    `<module>.view_all`  see every committee's rows
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionDef:
    code: str
    label: str
    group: str
    description: str


PERMISSIONS: tuple[PermissionDef, ...] = (
    # Inventory
    PermissionDef(
        "inventory.view",
        "View inventory",
        "Inventory",
        "See union equipment and how many of each are available to borrow.",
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
    ),
    PermissionDef(
        "loans.view_all",
        "View all loans",
        "Loans",
        "See every committee's loans and requests.",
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
    ),
    PermissionDef(
        "storage.view_all",
        "View all storage",
        "Storage",
        "See every committee's stored items and storage requests.",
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
        "Receive operations notifications",
        "Notifications",
        "Be offered (and by default receive) new-request, stock alert and weekly digest emails.",
    ),
)

PERMISSION_CODES: frozenset[str] = frozenset(p.code for p in PERMISSIONS)


def is_valid_code(code: str) -> bool:
    return code in PERMISSION_CODES
