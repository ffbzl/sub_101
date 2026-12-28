"""Public exception hierarchy for the data acquisition module.

Only failures raised by this module live here.  Exceptions raised inside the
model layer are passed through by :class:`ModelLayerPort`; the sampling engine
records them on the event instead of turning them into fake success results.
"""

from __future__ import annotations


class DataAcquisitionError(Exception):
    """Base class for all data-acquisition failures."""


class DatasetCatalogError(DataAcquisitionError):
    """The packaged dataset manifest is missing, malformed, or inconsistent."""


class DatasetFormatError(DataAcquisitionError):
    """A coarse dataset does not satisfy the declared format or contract."""


class UnknownProfileError(DataAcquisitionError):
    """The requested dataset profile id does not exist in the catalog."""


class DatasetIntegrityError(DatasetFormatError):
    """A packaged coarse dataset failed its SHA-256 integrity check."""


class InvalidIntervalError(DataAcquisitionError):
    """The requested input interval is outside the supported range."""


class InvalidDeviceSignatureError(DataAcquisitionError):
    """A device signature is not a non-empty UTF-8 string."""


class InvalidRequestError(DataAcquisitionError):
    """A control request is malformed or lacks a required field."""


class UnknownStreamError(DataAcquisitionError):
    """The requested stream id/signature has not been started."""


class DuplicateStreamError(DataAcquisitionError):
    """A stream id or signature is already being fed."""


class NoActiveStreamError(DataAcquisitionError):
    """An operation that targets a device was requested before any was started."""


class SamplingPoolEmptyError(DataAcquisitionError):
    """A required normal or anomaly sample pool is empty."""


class ModelLayerUnavailableError(DataAcquisitionError):
    """The public model_layer package could not be located or imported."""


class ServiceUnavailableError(DataAcquisitionError):
    """The local data-acquisition control service cannot be reached."""


class ServiceAlreadyRunningError(DataAcquisitionError):
    """Another acquisition service already owns this state directory."""


class ServiceStateError(DataAcquisitionError):
    """The runtime state file is invalid or inconsistent."""


class RemoteCommandError(DataAcquisitionError):
    """The control service answered a command with an error response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_type = error_type
