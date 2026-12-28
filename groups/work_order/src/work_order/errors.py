"""Typed exceptions for the work-order and maintenance module.

Every error carries a stable machine-readable ``code`` so that an outer HTTP
gateway can map failures without parsing human-readable messages.
"""

from __future__ import annotations

from typing import Any, Mapping


class WorkOrderError(Exception):
    """Base class for all module-defined failures."""

    code = "work_order_error"

    def __init__(
        self,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        self.details = dict(details) if details is not None else None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            payload["details"] = dict(self.details)
        return payload


class InvalidRequestError(WorkOrderError):
    """Malformed input or invalid argument value."""

    code = "invalid_request"


class InvalidActorError(InvalidRequestError):
    """The caller-supplied actor snapshot is malformed."""

    code = "invalid_actor"


class PermissionDeniedError(WorkOrderError):
    """The authenticated role is not allowed to perform the operation."""

    code = "permission_denied"


class NotFoundError(WorkOrderError):
    """A referenced object does not exist."""

    code = "not_found"


class AlertNotFoundError(NotFoundError):
    code = "alert_not_found"


class WorkOrderNotFoundError(NotFoundError):
    code = "work_order_not_found"


class TechnicianNotFoundError(NotFoundError):
    code = "technician_not_found"


class NotificationNotFoundError(NotFoundError):
    code = "notification_not_found"


class DeviceNotFoundError(NotFoundError):
    code = "device_not_found"


class ConflictError(WorkOrderError):
    """The request conflicts with the current persistent state."""

    code = "conflict"


class InvalidStateTransitionError(ConflictError):
    """The requested lifecycle transition is not allowed from this state."""

    code = "invalid_state_transition"


class TechnicianExistsError(ConflictError):
    code = "technician_exists"


class TechnicianUnavailableError(ConflictError):
    code = "technician_unavailable"


class ModelStateUnavailableError(WorkOrderError):
    """The read-only model state source could not produce a usable snapshot."""

    code = "model_state_unavailable"


class AcquisitionSourceError(WorkOrderError):
    """The public data-acquisition history source could not be read."""

    code = "acquisition_source_unavailable"


class StorageError(WorkOrderError):
    """The persistent store could not be read or written."""

    code = "storage_error"


class CorruptStoreError(StorageError):
    """The persistent store exists but is not a valid store for this version."""

    code = "corrupt_store"


__all__ = [
    "WorkOrderError",
    "InvalidRequestError",
    "InvalidActorError",
    "PermissionDeniedError",
    "NotFoundError",
    "AlertNotFoundError",
    "WorkOrderNotFoundError",
    "TechnicianNotFoundError",
    "NotificationNotFoundError",
    "DeviceNotFoundError",
    "ConflictError",
    "InvalidStateTransitionError",
    "TechnicianExistsError",
    "TechnicianUnavailableError",
    "ModelStateUnavailableError",
    "AcquisitionSourceError",
    "StorageError",
    "CorruptStoreError",
]
