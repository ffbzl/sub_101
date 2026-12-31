"""Local role and permission matrix for the frontend gateway."""

from __future__ import annotations

from typing import Final

ALL_PERMISSIONS: Final[tuple[str, ...]] = (
    "models.read",
    "models.training.read",
    "models.promote",
    "models.readapt",
    "models.fallback",
    "models.training_anomaly",
    "models.fine_tune",
    "acquisition.read",
    "acquisition.control",
    "system.read",
    "system.manage",
    "audit.read",
    "system.shutdown",
)

_LAB_ADMIN_PERMISSIONS: Final[tuple[str, ...]] = (
    "models.read",
    "models.training.read",
    "models.promote",
    "models.readapt",
    "models.fallback",
    "models.training_anomaly",
    "models.fine_tune",
    "acquisition.read",
    "acquisition.control",
    "system.read",
    "system.manage",
)

_MAINTENANCE_PERMISSIONS: Final[tuple[str, ...]] = (
    "models.read",
    "acquisition.read",
    "system.read",
)

ROLE_ORDER: Final[tuple[str, ...]] = (
    "system_admin",
    "lab_admin",
    "maintenance",
)

ROLES: Final[dict[str, dict[str, object]]] = {
    "system_admin": {
        "label": "系统管理员",
        "short": "统筹平台",
        "description": "管理模型全生命周期、数据接入、后台进程与操作审计。",
        "glyph": "shield",
        "permissions": list(ALL_PERMISSIONS),
    },
    "lab_admin": {
        "label": "实验室管理员",
        "short": "掌管实验设备",
        "description": "查看训练中模型，执行转正、异常声明、反馈微调、再适应（重新训练）、版本回退与数据接入。",
        "glyph": "flask",
        "permissions": list(_LAB_ADMIN_PERMISSIONS),
    },
    "maintenance": {
        "label": "维修人员",
        "short": "观察运行状态",
        "description": "只读查看运行中模型、原始异常判定与监测事件。",
        "glyph": "wrench",
        "permissions": list(_MAINTENANCE_PERMISSIONS),
    },
}


def role_public(role_id: str) -> dict[str, object]:
    role = ROLES[role_id]
    return {
        "id": role_id,
        "label": role["label"],
        "short": role["short"],
        "description": role["description"],
        "glyph": role["glyph"],
    }


def permissions_for(role_id: str) -> tuple[str, ...]:
    return tuple(ROLES[role_id]["permissions"])  # type: ignore[arg-type]


def has_permission(role_id: str, permission: str) -> bool:
    return permission in ROLES.get(role_id, {}).get("permissions", ())
