"""Dedicated model-module process exposing only public ModelManager operations.

The host is intentionally private: it binds only loopback, requires a
per-launch token, and is reached by the frontend gateway or the acquisition
host. It never reads or writes registry/artifacts directly.
"""

from __future__ import annotations

import argparse
import logging
import math
import os
from pathlib import Path
import sys
import threading
from typing import Any

from ..paths import ensure_backend_paths, default_data_dir

ensure_backend_paths()

import model_layer  # noqa: E402
from model_layer import (  # noqa: E402
    ArtifactLoadError,
    FeedbackRequestError,
    FeedbackStoreError,
    IncompatibleDependencyError,
    InsufficientTrainingDataError,
    InvalidConfigError,
    InvalidContaminationError,
    InvalidFeedbackTypeError,
    InvalidFeatureError,
    InvalidSignatureError,
    InvalidVersionError,
    ModelAlreadyActiveError,
    ModelConfig,
    ModelFitError,
    ModelLayerError,
    ModelManager,
    ModelManagerClosedError,
    ModelNotFoundError,
    ModelNotActiveError,
    ModelNotTrainingError,
    NoArtifactsError,
    RegistryError,
    StorageError,
    UnknownSampleError,
)

from .base import (  # noqa: E402
    BaseInternalHandler,
    HostBusinessError,
    InternalHTTPServer,
    require_text,
    schedule_shutdown,
    start_parent_watchdog,
)

logger = logging.getLogger("frontend.adapters.model_host")

_CONFLICT_ERRORS = (
    InsufficientTrainingDataError,
    ModelAlreadyActiveError,
    ModelNotActiveError,
    ModelNotTrainingError,
)
_BAD_INPUT_ERRORS = (
    InvalidSignatureError,
    InvalidFeatureError,
    InvalidConfigError,
    InvalidContaminationError,
    InvalidFeedbackTypeError,
    FeedbackRequestError,
    InvalidVersionError,
)


def _map_model_error(exc: ModelLayerError) -> HostBusinessError:
    if isinstance(exc, ModelNotFoundError):
        status = 404
    elif isinstance(exc, UnknownSampleError):
        status = 404
    elif isinstance(exc, _BAD_INPUT_ERRORS):
        status = 400
    elif isinstance(exc, _CONFLICT_ERRORS):
        status = 409
    elif isinstance(exc, NoArtifactsError):
        status = 503
    elif isinstance(exc, IncompatibleDependencyError):
        status = 503
    elif isinstance(
        exc,
        (
            ArtifactLoadError,
            RegistryError,
            StorageError,
            FeedbackStoreError,
            ModelFitError,
            ModelManagerClosedError,
        ),
    ):
        status = 500
    else:
        status = 500
    return HostBusinessError(status, type(exc).__name__, str(exc))


class ModelHostHandler(BaseInternalHandler):
    def route(
        self, method: str, path: str, query: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        context = self.server.context
        manager: ModelManager = context["manager"]
        stop_event: threading.Event = context["stop_event"]
        try:
            if method == "GET" and path == "/health":
                capabilities = ["auto_promote_24h"] if hasattr(model_layer, "AUTO_PROMOTE_AFTER_SECONDS") else []
                for capability, method_name in (
                    ("training_anomaly", "declare_training_error"),
                    ("feedback_fine_tune", "fine_tune"),
                ):
                    if callable(getattr(manager, method_name, None)):
                        capabilities.append(capability)
                return 200, {
                    "service": "model_layer",
                    "version": context["model_layer_version"],
                    "sklearn_version": context["sklearn_version"],
                    "pid": os.getpid(),
                    "storage_dir": str(manager.storage_dir),
                    "public_methods": [
                        "process",
                        "promote",
                        "readapt",
                        "fallback",
                        "fine_tune",
                        "declare_training_error",
                        "list_models",
                        "get_model",
                        "list_artifacts",
                        "close",
                    ],
                    "capabilities": capabilities,
                }
            if method == "GET" and path == "/models":
                status_filter = query.get("status") or None
                models = manager.list_models(status=status_filter)
                return 200, {"models": [item.to_dict() for item in models]}
            if method == "GET" and path == "/model":
                signature = query.get("signature")
                if not isinstance(signature, str) or not signature:
                    raise HostBusinessError(400, "InvalidRequestError", "missing signature query")
                info = manager.get_model(signature)
                artifacts = manager.list_artifacts(signature)
                return 200, {
                    "model": info.to_dict(),
                    "artifacts": [item.to_dict() for item in artifacts],
                }
            if method == "POST" and path == "/rpc/process":
                signature = require_text(payload, "signature")
                if "features" not in payload:
                    raise HostBusinessError(400, "InvalidRequestError", "missing field 'features'")
                outcome = manager.process(signature, payload["features"])
                return 200, {"outcome": outcome.to_dict()}
            if method == "POST" and path == "/promote":
                signature = require_text(payload, "signature")
                activation = manager.promote(signature)
                return 200, {"activation": activation.to_dict()}
            if method == "POST" and path == "/readapt":
                signature = require_text(payload, "signature")
                contamination: Any = payload.get("contamination")
                if "contamination" in payload:
                    if (
                        isinstance(contamination, bool)
                        or not isinstance(contamination, (int, float))
                        or not math.isfinite(float(contamination))
                    ):
                        raise HostBusinessError(
                            400,
                            "InvalidContaminationError",
                            "contamination must be a finite number in (0, 0.5]",
                        )
                    contamination = float(contamination)
                else:
                    contamination = None
                activation = manager.readapt(signature, contamination=contamination)
                return 200, {"activation": activation.to_dict()}
            if method == "POST" and path == "/fallback":
                signature = require_text(payload, "signature")
                version = payload.get("version")
                if isinstance(version, bool) or not isinstance(version, int):
                    raise HostBusinessError(
                        400, "InvalidVersionError", "version must be a positive integer"
                    )
                activation = manager.fallback(signature, version)
                return 200, {"activation": activation.to_dict()}
            if method == "POST" and path == "/rpc/fine-tune":
                signature = require_text(payload, "signature")
                selector: dict[str, Any] = {}
                if payload.get("sample_id") is not None:
                    selector["sample_id"] = payload["sample_id"]
                if payload.get("features") is not None:
                    selector["features"] = payload["features"]
                result = manager.fine_tune(
                    signature, payload.get("feedback_type"), **selector
                )
                return 200, {"result": result.to_dict()}
            if method == "POST" and path == "/rpc/declare-training-error":
                signature = require_text(payload, "signature")
                selector = {}
                if payload.get("sample_id") is not None:
                    selector["sample_id"] = payload["sample_id"]
                if payload.get("features") is not None:
                    selector["features"] = payload["features"]
                result = manager.declare_training_error(signature, **selector)
                return 200, {"result": result.to_dict()}
            if method == "POST" and path == "/shutdown":
                schedule_shutdown(self.server, stop_event)
                return 200, {"service": "model_layer", "stopping": True, "pid": os.getpid()}
            raise HostBusinessError(404, "NotFound", "unknown model-host route")
        except ModelLayerError as exc:
            raise _map_model_error(exc) from exc
        except ValueError as exc:
            raise HostBusinessError(400, "ValueError", str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lab-monitor model host")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    start_parent_watchdog()
    args = _parser().parse_args(argv)
    token = os.environ.get("LAB_MONITOR_INTERNAL_TOKEN", "")
    if not token:
        logger.error("LAB_MONITOR_INTERNAL_TOKEN is required")
        return 2
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    import sklearn

    manager: ModelManager | None = None
    server: InternalHTTPServer | None = None
    stop_event = threading.Event()
    try:
        manager = ModelManager(data_dir / "model_store", config=ModelConfig())
        context = {
            "manager": manager,
            "stop_event": stop_event,
            "model_layer_version": model_layer.__version__,
            "sklearn_version": sklearn.__version__,
            "capabilities": sorted(
                name
                for name, supported in (
                    ("auto_promote_24h", hasattr(model_layer, "AUTO_PROMOTE_AFTER_SECONDS")),
                    ("training_anomaly", callable(getattr(manager, "declare_training_error", None))),
                    ("feedback_fine_tune", callable(getattr(manager, "fine_tune", None))),
                )
                if supported
            ),
        }
        server = InternalHTTPServer(
            ("127.0.0.1", args.port),
            ModelHostHandler,
            service_name="frontend.adapters.model_host",
            token=token,
            context=context,
        )
        logger.info(
            "model host ready pid=%s port=%s model_layer=%s sklearn=%s capabilities=%s storage=%s",
            os.getpid(),
            server.server_address[1],
            model_layer.__version__,
            sklearn.__version__,
            context["capabilities"],
            data_dir / "model_store",
        )
        try:
            server.serve_forever(poll_interval=0.2)
        finally:
            stop_event.set()
            server.server_close()
        return 0
    except Exception:  # noqa: BLE001 - startup failure must be visible in host log
        logger.exception("model host failed")
        return 3
    finally:
        if manager is not None:
            try:
                manager.close()
            except Exception:  # noqa: BLE001
                logger.exception("error while closing ModelManager")
        logger.info("model host stopped pid=%s", os.getpid())


if __name__ == "__main__":
    raise SystemExit(main())
