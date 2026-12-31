"""Dedicated data-acquisition process using the module's embedded public API.

The acquisition engine owns its ticker and calls only the model host's
``process`` RPC. Model management calls are deliberately not exposed here;
those are handled by the separate model host and the gateway's role checks.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

from ..http_utils import HostCallError, internal_json_request
from ..paths import default_data_dir, ensure_backend_paths

ensure_backend_paths()

from data_acquisition import (  # noqa: E402
    AcquisitionEngine,
    DatasetCatalog,
    DatasetCatalogError,
    DataAcquisitionError,
    DuplicateStreamError,
    NoActiveStreamError,
    UnknownStreamError,
)

from .base import (  # noqa: E402
    BaseInternalHandler,
    HostBusinessError,
    InternalHTTPServer,
    require_text,
    schedule_shutdown,
    start_parent_watchdog,
)

logger = logging.getLogger("frontend.adapters.acquisition_host")
_CONFLICT_ERRORS = (DuplicateStreamError, UnknownStreamError, NoActiveStreamError)


class RemoteModelCallError(RuntimeError):
    """Raised inside the engine when a remote public ``process`` call fails."""


class RemoteModelPort:
    """Implements the public ``process(signature, features)`` port protocol."""

    def __init__(self, base_url: str, token: str, model_version: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.model_version = model_version
        self._timeout = 45.0

    def process(self, signature: Any, features: Any) -> dict[str, Any]:
        values = features.tolist() if hasattr(features, "tolist") else features
        try:
            response = internal_json_request(
                self.base_url + "/rpc/process",
                method="POST",
                payload={"signature": signature, "features": values},
                token=self._token,
                timeout=self._timeout,
            )
        except HostCallError as exc:
            raise RemoteModelCallError(f"{exc.error_type}: {exc.message}") from exc
        outcome = response.get("outcome")
        if not isinstance(outcome, dict):
            raise RemoteModelCallError("ModelHostProtocolError: missing outcome object")
        return outcome

    def describe(self) -> dict[str, Any]:
        return {
            "kind": "RemoteModelPort",
            "model_layer_version": self.model_version,
            "transport": "loopback-internal-rpc",
            "public_call": "process",
        }


def _profile_details(catalog: DatasetCatalog) -> list[dict[str, Any]]:
    profiles: list[dict[str, Any]] = []
    for profile in catalog.list_profiles():
        prepared = catalog.prepare(profile.profile_id)
        detail = profile.to_dict()
        detail.update(
            {
                "channels_count": len(profile.channels),
                "feature_dim": len(profile.channels) * len(profile.feature_config.stats),
                "window_size": profile.feature_config.window_size,
                "stride": profile.feature_config.stride,
                "stats": list(profile.feature_config.stats),
                "baseline_windows": prepared.schema.baseline_windows,
                "anomaly_windows": prepared.schema.anomaly_windows,
                "has_annotations": prepared.has_annotations,
                "anomaly_injection_source": (
                    "source_anomaly"
                    if prepared.anomaly_samples
                    else (
                        "source_anomaly_unavailable"
                        if prepared.has_annotations
                        else "random_generated_anomaly"
                    )
                ),
            }
        )
        profiles.append(detail)
    return profiles


def _map_acquisition_error(exc: DataAcquisitionError) -> HostBusinessError:
    status = 409 if isinstance(exc, _CONFLICT_ERRORS) else 400
    return HostBusinessError(status, type(exc).__name__, str(exc))


class AcquisitionHostHandler(BaseInternalHandler):
    def route(
        self, method: str, path: str, query: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        context = self.server.context
        engine: AcquisitionEngine = context["engine"]
        catalog: DatasetCatalog = context["catalog"]
        stop_event: threading.Event = context["stop_event"]
        try:
            if method == "GET" and path == "/health":
                return 200, {
                    "service": "data_acquisition",
                    "version": context["data_acquisition_version"],
                    "pid": os.getpid(),
                    "profiles": len(catalog.list_profiles()),
                    "public_methods": [
                        "status",
                        "history",
                        "set_interval",
                        "start_device",
                        "stop_device",
                        "inject_anomaly",
                        "pause",
                        "resume",
                    ],
                }
            if method == "GET" and path == "/status":
                return 200, {"status": engine.status()}
            if method == "GET" and path == "/history":
                try:
                    limit = int(query.get("limit", "20"))
                    after_raw = query.get("after_event_id")
                    after = int(after_raw) if after_raw is not None else None
                except (TypeError, ValueError) as exc:
                    raise HostBusinessError(
                        400, "InvalidRequestError", "limit/after_event_id must be integers"
                    ) from exc
                if limit < 1 or limit > 1000:
                    raise HostBusinessError(
                        400, "InvalidRequestError", "limit must be in 1..1000"
                    )
                if after is not None and after < 0:
                    raise HostBusinessError(
                        400, "InvalidRequestError", "after_event_id must be non-negative"
                    )
                events = engine.history(limit=limit, after_event_id=after)
                return 200, {"events": events, "size": len(events)}
            if method == "GET" and path == "/profiles":
                return 200, {"profiles": _profile_details(catalog)}
            if method == "POST" and path == "/interval":
                if "seconds" not in payload:
                    raise HostBusinessError(400, "InvalidRequestError", "missing field 'seconds'")
                result = engine.set_interval(payload["seconds"])
                return 200, dict(result)
            if method == "POST" and path == "/devices":
                profile_id = require_text(payload, "profile_id")
                signature = payload.get("signature")
                stream_id = payload.get("stream_id")
                if signature is not None and not isinstance(signature, str):
                    raise HostBusinessError(
                        400, "InvalidRequestError", "signature must be a string"
                    )
                if stream_id is not None and not isinstance(stream_id, str):
                    raise HostBusinessError(
                        400, "InvalidRequestError", "stream_id must be a string"
                    )
                event = engine.start_device(
                    profile_id, signature=signature, stream_id=stream_id
                )
                return 200, {"event": event.to_dict()}
            if method == "POST" and path == "/devices/stop":
                stream_id = require_text(payload, "stream_id")
                result = engine.stop_device(stream_id)
                return 200, dict(result)
            if method == "POST" and path == "/inject-anomaly":
                stream_id = payload.get("stream_id")
                signature = payload.get("signature")
                if stream_id is not None and not isinstance(stream_id, str):
                    raise HostBusinessError(
                        400, "InvalidRequestError", "stream_id must be a string"
                    )
                if signature is not None and not isinstance(signature, str):
                    raise HostBusinessError(
                        400, "InvalidRequestError", "signature must be a string"
                    )
                event = engine.inject_anomaly(stream_id=stream_id, signature=signature)
                return 200, {"event": event.to_dict()}
            if method == "POST" and path == "/pause":
                return 200, dict(engine.pause())
            if method == "POST" and path == "/resume":
                return 200, dict(engine.resume())
            if method == "POST" and path == "/shutdown":
                schedule_shutdown(self.server, stop_event)
                return 200, {
                    "service": "data_acquisition",
                    "stopping": True,
                    "pid": os.getpid(),
                }
            raise HostBusinessError(404, "NotFound", "unknown acquisition-host route")
        except DataAcquisitionError as exc:
            raise _map_acquisition_error(exc) from exc
        except ValueError as exc:
            raise HostBusinessError(400, "ValueError", str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lab-monitor acquisition host")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=0)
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
    model_url = os.environ.get("LAB_MONITOR_MODEL_URL", "")
    model_token = os.environ.get("LAB_MONITOR_MODEL_TOKEN", "")
    if not token or not model_url or not model_token:
        logger.error("internal token, model URL and model token are required")
        return 2
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    import data_acquisition

    stop_event = threading.Event()
    ticker: threading.Thread | None = None
    server: InternalHTTPServer | None = None
    try:
        try:
            health = internal_json_request(model_url + "/health", token=model_token, timeout=6.0)
        except HostCallError as exc:
            logger.error("model host is not available at startup: %s", exc.message)
            return 3
        port_obj = RemoteModelPort(model_url, model_token, str(health.get("version", "unknown")))
        catalog = DatasetCatalog()
        engine = AcquisitionEngine(
            catalog,
            port_obj,
            interval_seconds=args.interval,
            seed=args.seed,
            max_history=200,
        )
        context = {
            "engine": engine,
            "catalog": catalog,
            "stop_event": stop_event,
            "data_acquisition_version": data_acquisition.__version__,
        }
        server = InternalHTTPServer(
            ("127.0.0.1", args.port),
            AcquisitionHostHandler,
            service_name="frontend.adapters.acquisition_host",
            token=token,
            context=context,
        )

        def _ticker_loop() -> None:
            last_error_log = 0.0
            while not stop_event.is_set():
                try:
                    engine.tick()
                except Exception:  # noqa: BLE001 - embedded ticker must stay alive
                    now = time.monotonic()
                    if now - last_error_log > 5.0:
                        logger.exception("acquisition ticker failed; will keep polling")
                        last_error_log = now
                stop_event.wait(max(0.005, min(0.05, engine.interval_seconds / 10.0)))

        ticker = threading.Thread(
            target=_ticker_loop, name="frontend-acquisition-ticker", daemon=True
        )
        ticker.start()
        logger.info(
            "acquisition host ready pid=%s port=%s version=%s remote_model=%s",
            os.getpid(),
            server.server_address[1],
            data_acquisition.__version__,
            port_obj.describe(),
        )
        try:
            server.serve_forever(poll_interval=0.2)
        finally:
            stop_event.set()
            server.server_close()
        return 0
    except (DataAcquisitionError, DatasetCatalogError, ValueError):  # noqa: BLE001
        logger.exception("acquisition host failed")
        return 3
    except Exception:  # noqa: BLE001
        logger.exception("acquisition host failed")
        return 3
    finally:
        stop_event.set()
        if ticker is not None:
            ticker.join(timeout=5.0)
        logger.info("acquisition host stopped pid=%s", os.getpid())


if __name__ == "__main__":
    raise SystemExit(main())
