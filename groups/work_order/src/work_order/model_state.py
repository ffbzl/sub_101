"""Read-only adapter for the model layer's public state.

Only ``ModelManager.list_models()`` is used when adapting directly. Other
processes can implement :class:`ModelStateSource` over their own private RPC;
this module never reads model-layer files or imports private members.
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from .errors import InvalidRequestError
from .validation import (
    optional_finite_number,
    require_int,
    require_signature,
)

MODEL_STATE_LABELS = {
    "active": "运行中",
    "training": "训练中",
    "artifacts_missing": "成果缺失",
    "not_registered": "未登记模型",
}


def _raw_mapping(info: Any) -> Mapping[str, Any]:
    if isinstance(info, Mapping):
        return info
    to_dict = getattr(info, "to_dict", None)
    if callable(to_dict):
        result = to_dict()
        if isinstance(result, Mapping):
            return result
    raise InvalidRequestError(
        "model state entries must be mappings or objects with to_dict()"
    )


def normalize_model_state(info: Any) -> dict[str, Any]:
    """Normalize one public model-layer ``ModelInfo`` into a work-order view."""

    raw = _raw_mapping(info)
    signature = require_signature(raw.get("signature"), "model.signature")
    raw_status = raw.get("status")
    status = getattr(raw_status, "value", raw_status)
    if status not in ("training", "active"):
        raise InvalidRequestError("model.status must be 'training' or 'active'")

    def optional_int(name: str, *, minimum: int | None = None) -> int | None:
        value = raw.get(name)
        if value is None:
            return None
        return require_int(value, f"model.{name}", minimum=minimum)

    raw_versions = raw.get("available_versions")
    if raw_versions is None:
        versions: list[int] = []
    elif isinstance(raw_versions, (list, tuple)):
        versions = [
            require_int(item, f"model.available_versions[{index}]", minimum=1)
            for index, item in enumerate(raw_versions)
        ]
    else:
        raise InvalidRequestError("model.available_versions must be an array")

    threshold = optional_finite_number(raw.get("threshold"), "model.threshold")
    contamination = optional_finite_number(
        raw.get("contamination"), "model.contamination"
    )
    if contamination is not None and not 0.0 < contamination <= 0.5:
        raise InvalidRequestError("model.contamination must be in (0, 0.5]")

    feature_dim = optional_int("feature_dim", minimum=1)
    training_samples_raw = raw.get("training_samples", 0)
    training_samples = require_int(
        training_samples_raw, "model.training_samples", minimum=0
    )
    active_version = optional_int("active_version", minimum=1)
    next_version = optional_int("next_version", minimum=1)

    available = (
        status == "active"
        and len(versions) > 0
        and threshold is not None
        and contamination is not None
    )
    if available:
        state = "active"
    elif status == "training":
        state = "training"
    else:
        state = "artifacts_missing"

    created_at = raw.get("created_at")
    updated_at = raw.get("updated_at")
    return {
        "signature": signature,
        "status": status,
        "state": state,
        "state_label": MODEL_STATE_LABELS[state],
        "available": available,
        "active_version": active_version,
        "next_version": next_version,
        "available_versions": versions,
        "threshold": threshold,
        "contamination": contamination,
        "feature_dim": feature_dim,
        "training_samples": training_samples,
        "created_at": created_at if isinstance(created_at, str) else None,
        "updated_at": updated_at if isinstance(updated_at, str) else None,
    }


def model_state_unregistered(signature: str) -> dict[str, Any]:
    """A neutral placeholder for a signature seen only in observations/orders."""

    return {
        "signature": signature,
        "status": "missing",
        "state": "not_registered",
        "state_label": MODEL_STATE_LABELS["not_registered"],
        "available": False,
        "active_version": None,
        "next_version": None,
        "available_versions": [],
        "threshold": None,
        "contamination": None,
        "feature_dim": None,
        "training_samples": 0,
        "created_at": None,
        "updated_at": None,
    }


@runtime_checkable
class ModelStateSource(Protocol):
    """Port for reading current model state from another process."""

    def list_model_states(self) -> Sequence[Mapping[str, Any]]:
        """Return all model states known to the model layer."""

        ...


class ModelLayerStateSource:
    """Adapt a public ``model_layer.ModelManager`` to :class:`ModelStateSource`.

    ``manager`` is intentionally duck-typed so this package has no hard import
    dependency on ``model_layer``. The only method invoked is the public
    ``list_models()``; ``ModelInfo.to_dict()`` provides the fields.
    """

    def __init__(self, manager: Any) -> None:
        if not callable(getattr(manager, "list_models", None)):
            raise TypeError("manager must expose a callable public list_models()")
        self._manager = manager

    def list_model_states(self) -> list[dict[str, Any]]:
        models = self._manager.list_models()
        return [normalize_model_state(item) for item in models]

    def describe(self) -> dict[str, Any]:
        return {
            "source": "model_layer.ModelManager.list_models",
            "method": "list_models",
            "requires_same_process": True,
        }


__all__ = [
    "MODEL_STATE_LABELS",
    "ModelLayerStateSource",
    "ModelStateSource",
    "model_state_unregistered",
    "normalize_model_state",
]
