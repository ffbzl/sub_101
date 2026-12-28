"""Local permission matrix for work-order operations.

The frontend remains responsible for authentication, sessions and CSRF. This
matrix lets the module reject mismatched roles defensively and gives the
frontend a concrete list of permissions to add for the work-order pages.
"""

from __future__ import annotations

from types import MappingProxyType

from .entities import (
    ROLE_CODES,
    ROLE_LAB_ADMIN,
    ROLE_MAINTENANCE,
    ROLE_SYSTEM_ADMIN,
)

_READ_PERMISSIONS = (
    "state.read",
    "alerts.read",
    "work_orders.read",
    "technicians.read",
    "statistics.read",
    "notifications.read",
)
_ADMIN_PERMISSIONS = (
    "alerts.acknowledge",
    "alerts.assign",
    "alerts.resolve",
    "alerts.dismiss",
    "work_orders.create",
    "work_orders.assign",
    "work_orders.verify",
    "work_orders.reopen",
    "work_orders.cancel",
    "technicians.manage",
)
_RECORD_PERMISSIONS = ("work_orders.record",)
_MAINTENANCE_PERMISSIONS = (
    "work_orders.claim",
    "work_orders.accept",
    "work_orders.complete",
)

ROLE_PERMISSIONS = MappingProxyType(
    {
        ROLE_SYSTEM_ADMIN: tuple(
            _READ_PERMISSIONS + _ADMIN_PERMISSIONS + _RECORD_PERMISSIONS
        ),
        ROLE_LAB_ADMIN: tuple(
            _READ_PERMISSIONS + _ADMIN_PERMISSIONS + _RECORD_PERMISSIONS
        ),
        ROLE_MAINTENANCE: tuple(
            _READ_PERMISSIONS + _MAINTENANCE_PERMISSIONS + _RECORD_PERMISSIONS
        ),
    }
)
ALL_PERMISSIONS = tuple(
    dict.fromkeys(permission for items in ROLE_PERMISSIONS.values() for permission in items)
)


def permissions_for_role(role: str) -> tuple[str, ...]:
    """Return the permissions of a frontend role code.

    Raises ``ValueError`` for unknown roles so misconfiguration is visible.
    """

    if role not in ROLE_CODES:
        raise ValueError("unknown role: " + repr(role))
    return ROLE_PERMISSIONS[role]


def role_has_permission(role: str, permission: str) -> bool:
    if role not in ROLE_PERMISSIONS:
        return False
    return permission in ROLE_PERMISSIONS[role]


__all__ = [
    "ADMIN_ROLES",
    "ROLE_PERMISSIONS",
    "ALL_PERMISSIONS",
    "permissions_for_role",
    "role_has_permission",
]
