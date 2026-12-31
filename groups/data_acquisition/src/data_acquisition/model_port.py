"""Adapter to the model layer's public, in-process API only.

The data acquisition module never imports ``model_layer.manager`` or touches
its registry/artifacts.  It calls only ``ModelManager.process`` for normal
acquisition.  ``promote_for_debug`` is an explicit developer-tool shortcut to
the public ``ModelManager.promote`` method; it performs no authorization and is
not part of the production data-acquisition API.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
import sys
from typing import Any, Mapping

from .errors import ModelLayerUnavailableError


def _sibling_model_src() -> Path:
    # .../groups/data_acquisition/src/data_acquisition/model_port.py
    # parents[3] == .../groups
    return Path(__file__).resolve().parents[3] / "model_layer" / "src"


class ModelLayerPort:
    """Thin facade over a supplied or self-opened ``model_layer.ModelManager``."""

    def __init__(self, manager: Any, *, model_version: str | None = None) -> None:
        if not callable(getattr(manager, "process", None)):
            raise TypeError("model port requires an object with a public process(...) method")
        self._manager = manager
        self._model_version = model_version or "unknown"

    @property
    def manager(self) -> Any:
        """The public ModelManager supplied by the host (for admin integration)."""

        return self._manager

    @property
    def model_version(self) -> str:
        return self._model_version

    def process(self, signature: str, features: Any) -> Any:
        """Forward one model-ready numeric batch to the model layer's public flow."""

        return self._manager.process(signature, features)

    def promote_for_debug(self, signature: str) -> dict[str, Any]:
        """Developer-only passthrough to public ``promote``; no permission policy."""

        result = self._manager.promote(signature)
        if hasattr(result, "to_dict"):
            return dict(result.to_dict())
        if isinstance(result, Mapping):
            return dict(result)
        raise TypeError("model_layer.promote returned an unsupported result object")

    def close(self) -> None:
        """Close the owned manager through the model layer's public lifecycle API."""

        self._manager.close()

    def describe(self) -> dict[str, Any]:
        return {
            "kind": "model_layer",
            "model_layer_version": self._model_version,
            "manager_type": type(self._manager).__name__,
        }

    @classmethod
    def open(
        cls,
        storage_dir: str | Path,
        *,
        config: Any | None = None,
        model_src: str | Path | None = None,
    ) -> "ModelLayerPort":
        """Locate, import, and instantiate the public ModelManager.

        There is no standalone transport process in model_layer 0.3.0, so
        "starting the model process when absent" means lazily importing and
        creating its public in-process ``ModelManager`` here.  The storage
        directory is the caller's deployment data directory, never this asset.
        """

        if model_src is None:
            model_src = os.environ.get("MODEL_LAYER_SRC") or None
        candidates: list[Path] = []
        if model_src is not None:
            candidates.append(Path(model_src).resolve())
        else:
            candidates.append(_sibling_model_src())
        for candidate in candidates:
            if candidate.is_dir() and str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
        try:
            module = importlib.import_module("model_layer")
        except ImportError as exc:
            raise ModelLayerUnavailableError(
                "找不到模型模块 model_layer。请确认 groups/model_layer/src 存在，"
                "或通过 model_src 参数/ MODEL_LAYER_SRC 指明源码目录。"
            ) from exc
        if config is None:
            config = module.ModelConfig()
        try:
            manager = module.ModelManager(Path(storage_dir), config=config)
        except Exception:
            # Model-layer exceptions (incompatible sklearn, registry/storage
            # errors, etc.) stay typed and are not wrapped as fake success.
            raise
        return cls(manager, model_version=str(getattr(module, "__version__", "unknown")))
