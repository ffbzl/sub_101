"""Public enums, labels and actor snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Mapping

from .errors import InvalidActorError, InvalidRequestError
from .validation import (
    MAX_ACTOR_ID_LENGTH,
    MAX_ACTOR_NAME_LENGTH,
    clean_single_line,
    require_employee_id,
)

ROLE_SYSTEM_ADMIN = "system_admin"
ROLE_LAB_ADMIN = "lab_admin"
ROLE_MAINTENANCE = "maintenance"
ROLE_CODES = (ROLE_SYSTEM_ADMIN, ROLE_LAB_ADMIN, ROLE_MAINTENANCE)
ROLE_LABELS = MappingProxyType(
    {
        ROLE_SYSTEM_ADMIN: "系统管理员",
        ROLE_LAB_ADMIN: "实验室管理员",
        ROLE_MAINTENANCE: "维修人员",
    }
)
ADMIN_ROLES = frozenset({ROLE_SYSTEM_ADMIN, ROLE_LAB_ADMIN})


class AlertGrade(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


GRADE_LABELS = MappingProxyType(
    {
        "low": "提示",
        "medium": "一般",
        "high": "严重",
        "critical": "紧急",
    }
)
GRADE_RANK = MappingProxyType({"low": 1, "medium": 2, "high": 3, "critical": 4})
GRADE_ORDER = ("low", "medium", "high", "critical")


class AlertStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    CONVERTED = "converted"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


ALERT_STATUS_LABELS = MappingProxyType(
    {
        "open": "待处理",
        "acknowledged": "已确认",
        "converted": "已转工单",
        "resolved": "已解决",
        "dismissed": "已忽略",
    }
)
ACTIVE_ALERT_STATUSES = frozenset(
    {AlertStatus.OPEN.value, AlertStatus.ACKNOWLEDGED.value, AlertStatus.CONVERTED.value}
)


class WorkOrderPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


PRIORITY_LABELS = MappingProxyType(
    {
        "low": "低",
        "medium": "中",
        "high": "高",
        "critical": "紧急",
    }
)
PRIORITY_RANK = MappingProxyType({"low": 1, "medium": 2, "high": 3, "critical": 4})
PRIORITY_ORDER = ("low", "medium", "high", "critical")


class WorkOrderStatus(StrEnum):
    OPEN = "open"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CLOSED = "closed"
    CANCELLED = "cancelled"


WORK_ORDER_STATUS_LABELS = MappingProxyType(
    {
        "open": "待派工",
        "assigned": "已派工",
        "in_progress": "处理中",
        "completed": "待验收",
        "closed": "已关闭",
        "cancelled": "已取消",
    }
)
TERMINAL_WORK_ORDER_STATUSES = frozenset(
    {WorkOrderStatus.CLOSED.value, WorkOrderStatus.CANCELLED.value}
)
ACTIVE_WORK_ORDER_STATUSES = frozenset(
    {
        WorkOrderStatus.OPEN.value,
        WorkOrderStatus.ASSIGNED.value,
        WorkOrderStatus.IN_PROGRESS.value,
        WorkOrderStatus.COMPLETED.value,
    }
)
WORK_ORDER_STATUS_ORDER = (
    "open",
    "assigned",
    "in_progress",
    "completed",
    "closed",
    "cancelled",
)


class HealthBand(StrEnum):
    HEALTHY = "healthy"
    WATCH = "watch"
    DEGRADED = "degraded"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


HEALTH_BAND_LABELS = MappingProxyType(
    {
        "healthy": "健康",
        "watch": "需关注",
        "degraded": "较差",
        "critical": "危急",
        "unknown": "未知",
    }
)
HEALTH_BAND_ORDER = ("critical", "degraded", "watch", "healthy", "unknown")
HEALTH_BAND_SORT = MappingProxyType(
    {"critical": 0, "degraded": 1, "watch": 2, "healthy": 3, "unknown": 4}
)


class RepairRecordKind(StrEnum):
    NOTE = "note"
    DIAGNOSIS = "diagnosis"
    REPAIR = "repair"
    PART_REPLACEMENT = "part_replacement"


REPAIR_RECORD_KIND_LABELS = MappingProxyType(
    {
        "note": "备注",
        "diagnosis": "故障诊断",
        "repair": "维修处理",
        "part_replacement": "备件更换",
    }
)
REPAIR_RECORD_KINDS = ("note", "diagnosis", "repair", "part_replacement")


@dataclass(frozen=True, slots=True)
class Actor:
    """Caller-supplied, authenticated user snapshot.

    The frontend authenticates the user and passes its ``to_actor()`` mapping:
    ``id``, ``name``, ``employee_id`` and ``role``. This module never stores or
    verifies passwords or sessions.
    """

    id: str
    name: str
    employee_id: str
    role: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "name": self.name,
            "employee_id": self.employee_id,
            "role": self.role,
        }

    @classmethod
    def from_mapping(cls, value: Any) -> "Actor":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise InvalidActorError("actor must be an Actor or a mapping")
        try:
            raw_id = value["id"]
            raw_name = value["name"]
            raw_employee_id = value["employee_id"]
            raw_role = value["role"]
        except KeyError as exc:
            raise InvalidActorError(f"actor is missing field: {exc.args[0]}") from exc

        if not isinstance(raw_id, str) or not raw_id.strip():
            raise InvalidActorError("actor.id must be a non-empty string")
        if len(raw_id) > MAX_ACTOR_ID_LENGTH:
            raise InvalidActorError(
                f"actor.id must be at most {MAX_ACTOR_ID_LENGTH} characters"
            )
        try:
            name = clean_single_line(
                raw_name, "actor.name", min_len=2, max_len=MAX_ACTOR_NAME_LENGTH
            )
        except InvalidRequestError as exc:
            raise InvalidActorError(str(exc)) from exc
        try:
            employee_id = require_employee_id(raw_employee_id, "actor.employee_id")
        except InvalidRequestError as exc:
            raise InvalidActorError(str(exc)) from exc
        if not isinstance(raw_role, str) or raw_role not in ROLE_CODES:
            raise InvalidActorError(
                "actor.role must be one of: " + ", ".join(ROLE_CODES)
            )
        return cls(id=raw_id, name=name, employee_id=employee_id, role=raw_role)
