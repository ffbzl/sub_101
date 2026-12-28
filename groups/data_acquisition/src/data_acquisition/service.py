"""Background acquisition process and its loopback-only JSON control service."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import signal
import sys
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .catalog import DatasetCatalog, default_dataset_dir
from .engine import (
    DEFAULT_INTERVAL_SECONDS,
    AcquisitionEngine,
    validate_interval,
)
from .errors import (
    DataAcquisitionError,
    InvalidRequestError,
    ServiceAlreadyRunningError,
)
from .model_port import ModelLayerPort
from .runtime import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    LOG_FILENAME,
    LOCK_FILENAME,
    default_state_dir,
    remove_service_state,
    write_service_state,
)

logger = logging.getLogger("data_acquisition.service")
_MAX_REQUEST_BYTES = 64 * 1024


class _InstanceLock:
    """Cross-process single-writer lock for one runtime state directory."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle = path.open("a+b")
        self._handle.seek(0, os.SEEK_END)
        if self._handle.tell() == 0:
            self._handle.write(b"\0")
            self._handle.flush()
        self._handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._handle.close()
            raise ServiceAlreadyRunningError(
                f"状态目录 {path.parent} 已被另一个数据获取服务占用"
            ) from exc
        self._locked = True

    def release(self) -> None:
        if not getattr(self, "_locked", False):
            return
        try:
            self._handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._locked = False


class _ServiceContext:
    def __init__(
        self,
        engine: AcquisitionEngine,
        *,
        enable_dev_controls: bool,
        stop_event: threading.Event,
    ) -> None:
        self.engine = engine
        self.enable_dev_controls = enable_dev_controls
        self.stop_event = stop_event


class _ControlHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    context: _ServiceContext


def create_control_server(
    engine: AcquisitionEngine,
    *,
    host: str = DEFAULT_HOST,
    port: int = 0,
    enable_dev_controls: bool = False,
    stop_event: threading.Event | None = None,
) -> _ControlHTTPServer:
    """Build a loopback control server around an engine owned by the caller.

    This is the embedded-integration entry point: a host process may keep its
    own single ``ModelManager``, wrap it in :class:`ModelLayerPort`, construct
    :class:`AcquisitionEngine`, and serve the same debug/control API in a
    background thread.  The caller owns the returned server's lifecycle
    (``serve_forever``/``shutdown``/``server_close``) and the model port.
    """

    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("the control server may bind only to loopback")
    context = _ServiceContext(
        engine,
        enable_dev_controls=enable_dev_controls,
        stop_event=stop_event if stop_event is not None else threading.Event(),
    )
    server = _ControlHTTPServer((host, port), _ControlHandler)
    server.context = context
    return server


class _ControlHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DataAcquisitionDebug/" + __version__
    sys_version = ""
    server: _ControlHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        logger.debug("http " + fmt, *args)

    def _write_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True

    def _write_error(self, status: int, exc: BaseException) -> None:
        self._write_json(
            status,
            {
                "ok": False,
                "error": {"type": type(exc).__name__, "message": str(exc)},
            },
        )

    def _read_json(self) -> dict[str, Any]:
        length_text = self.headers.get("Content-Length", "0")
        try:
            length = int(length_text)
        except ValueError as exc:
            raise InvalidRequestError("invalid Content-Length") from exc
        if length < 0 or length > _MAX_REQUEST_BYTES:
            raise InvalidRequestError("request body is too large or has an invalid length")
        if length == 0:
            return {}
        body = self.rfile.read(length)
        try:
            value = json.loads(body.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise InvalidRequestError(f"request body must be valid JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise InvalidRequestError("request body must be a JSON object")
        return value

    def _require_text(self, payload: dict[str, Any], key: str) -> str:
        value = payload.get(key)
        if not isinstance(value, str) or not value:
            raise InvalidRequestError(f"missing/non-string field {key!r}")
        return value

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        try:
            parsed = urlsplit(self.path)
            if parsed.path == "/health":
                self._write_json(
                    200,
                    {
                        "ok": True,
                        "service": "data_acquisition",
                        "version": __version__,
                        "pid": os.getpid(),
                    },
                )
                return
            if parsed.path == "/status":
                self._write_json(200, self.server.context.engine.status())
                return
            if parsed.path == "/history":
                query = parse_qs(parsed.query)
                try:
                    limit = int(query.get("limit", ["20"])[0])
                    after_raw = query.get("after_event_id", [None])[0]
                    after = int(after_raw) if after_raw is not None else None
                except (TypeError, ValueError) as exc:
                    raise InvalidRequestError("history query values must be integers") from exc
                if limit < 1 or limit > 1000:
                    raise InvalidRequestError("history limit must be in 1..1000")
                if after is not None and after < 0:
                    raise InvalidRequestError("after_event_id must be non-negative")
                events = self.server.context.engine.history(limit=limit, after_event_id=after)
                self._write_json(200, {"ok": True, "events": events})
                return
            if parsed.path == "/profiles":
                self._write_json(
                    200, {"ok": True, "profiles": self.server.context.engine.status()["profiles"]}
                )
                return
            self._write_json(
                404, {"ok": False, "error": {"type": "NotFound", "message": "unknown GET route"}}
            )
        except DataAcquisitionError as exc:
            self._write_error(400, exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("unexpected error in GET %s", self.path)
            self._write_error(500, exc)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        context = self.server.context
        engine = context.engine
        try:
            parsed = urlsplit(self.path)
            path = parsed.path
            payload = self._read_json()
            if path == "/interval":
                if "seconds" not in payload:
                    raise InvalidRequestError("missing field 'seconds'")
                result = engine.set_interval(payload["seconds"])
                self._write_json(200, {"ok": True, **result})
                return
            if path == "/devices":
                profile_id = self._require_text(payload, "profile_id")
                signature = payload.get("signature")
                stream_id = payload.get("stream_id")
                if signature is not None and not isinstance(signature, str):
                    raise InvalidRequestError("signature must be a string")
                if stream_id is not None and not isinstance(stream_id, str):
                    raise InvalidRequestError("stream_id must be a string")
                event = engine.start_device(
                    profile_id, signature=signature, stream_id=stream_id
                )
                self._write_json(200, {"ok": True, "event": event.to_dict()})
                return
            if path == "/devices/stop":
                stream_id = self._require_text(payload, "stream_id")
                result = engine.stop_device(stream_id)
                self._write_json(200, {"ok": True, **result})
                return
            if path == "/inject-anomaly":
                stream_id = payload.get("stream_id")
                signature = payload.get("signature")
                if stream_id is not None and not isinstance(stream_id, str):
                    raise InvalidRequestError("stream_id must be a string")
                if signature is not None and not isinstance(signature, str):
                    raise InvalidRequestError("signature must be a string")
                event = engine.inject_anomaly(stream_id=stream_id, signature=signature)
                self._write_json(200, {"ok": True, "event": event.to_dict()})
                return
            if path == "/pause":
                result = engine.pause()
                self._write_json(200, {"ok": True, **result})
                return
            if path == "/resume":
                result = engine.resume()
                self._write_json(200, {"ok": True, **result})
                return
            if path == "/dev/promote":
                if not context.enable_dev_controls:
                    self._write_json(
                        404,
                        {
                            "ok": False,
                            "error": {"type": "NotFound", "message": "dev controls are disabled"},
                        },
                    )
                    return
                signature = self._require_text(payload, "signature")
                port = engine.model_port
                promote = getattr(port, "promote_for_debug", None)
                if not callable(promote):
                    raise InvalidRequestError("this model port exposes no debug promote")
                try:
                    activation = promote(signature)
                except Exception as exc:  # noqa: BLE001 - keep model-layer typed details
                    self._write_json(
                        409,
                        {
                            "ok": False,
                            "error": {
                                "type": type(exc).__name__,
                                "message": str(exc),
                            },
                        },
                    )
                    return
                self._write_json(
                    200, {"ok": True, "debug_only": True, "activation": activation}
                )
                return
            if path == "/shutdown":
                context.stop_event.set()
                threading.Timer(0.05, self.server.shutdown).start()
                self._write_json(200, {"ok": True, "stopping": True, "pid": os.getpid()})
                return
            self._write_json(
                404, {"ok": False, "error": {"type": "NotFound", "message": "unknown POST route"}}
            )
        except DataAcquisitionError as exc:
            self._write_error(400, exc)
        except ValueError as exc:
            self._write_error(400, exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("unexpected error in POST %s", self.path)
            self._write_error(500, exc)


def configure_logging(log_path: Path, *, level: int = logging.INFO) -> None:
    """Install this service's file + stderr handlers without disturbing other loggers."""

    root_logger = logging.getLogger("data_acquisition")
    root_logger.setLevel(level)
    for handler in list(root_logger.handlers):
        if getattr(handler, "_data_acquisition_handler", False):
            root_logger.removeHandler(handler)
            handler.close()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler._data_acquisition_handler = True  # type: ignore[attr-defined]
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler._data_acquisition_handler = True  # type: ignore[attr-defined]
    root_logger.addHandler(file_handler)
    root_logger.addHandler(stream_handler)
    root_logger.propagate = False


def run_service(
    *,
    state_dir: str | Path | None = None,
    storage_dir: str | Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    seed: int = 0,
    max_history: int = 200,
    enable_dev_controls: bool = True,
    model_src: str | Path | None = None,
    dataset_dir: str | Path | None = None,
) -> int:
    """Run the service until POST /shutdown (or KeyboardInterrupt), then clean up."""

    validate_interval(interval_seconds)
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("the debug control service may bind only to loopback")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("port must be an integer in 0..65535")
    root = (
        Path(state_dir).expanduser().resolve()
        if state_dir is not None
        else default_state_dir()
    )
    store = (
        Path(storage_dir).expanduser().resolve()
        if storage_dir is not None
        else root / "model_store"
    )
    root.mkdir(parents=True, exist_ok=True)
    store.mkdir(parents=True, exist_ok=True)
    configure_logging(root / LOG_FILENAME)
    instance_lock = _InstanceLock(root / LOCK_FILENAME)
    stop_event = threading.Event()
    server: _ControlHTTPServer | None = None
    ticker: threading.Thread | None = None
    port_obj: ModelLayerPort | None = None
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        catalog = DatasetCatalog(dataset_dir if dataset_dir is not None else default_dataset_dir())
        port_obj = ModelLayerPort.open(store, model_src=model_src)
        engine = AcquisitionEngine(
            catalog,
            port_obj,
            interval_seconds=interval_seconds,
            seed=seed,
            max_history=max_history,
        )
        server = create_control_server(
            engine,
            host=host,
            port=port,
            enable_dev_controls=enable_dev_controls,
            stop_event=stop_event,
        )
        actual_port = int(server.server_address[1])
        url_host = "127.0.0.1" if host == "localhost" else host
        state = {
            "service": "data_acquisition",
            "version": __version__,
            "pid": os.getpid(),
            "url": f"http://{url_host}:{actual_port}",
            "host": host,
            "port": actual_port,
            "started_at": started_at,
            "state_dir": str(root),
            "storage_dir": str(store),
            "interval_seconds": interval_seconds,
            "model_layer_version": port_obj.model_version,
            "dev_controls": enable_dev_controls,
        }
        write_service_state(root, state)
        logger.info(
            "service started pid=%s url=%s storage_dir=%s model_layer=%s",
            os.getpid(),
            state["url"],
            store,
            port_obj.model_version,
        )

        def _ticker_loop() -> None:
            last_error_log = 0.0
            while not stop_event.is_set():
                try:
                    engine.tick()
                except Exception:  # noqa: BLE001
                    now = time.monotonic()
                    if now - last_error_log > 5:
                        logger.exception("acquisition ticker failed; will keep polling")
                        last_error_log = now
                stop_event.wait(max(0.005, min(0.05, engine.interval_seconds / 10)))

        def _request_stop(signum: int | None = None, frame: Any = None) -> None:
            stop_event.set()
            if server is not None:
                threading.Thread(target=server.shutdown, daemon=True).start()

        ticker = threading.Thread(target=_ticker_loop, name="data-acquisition-ticker", daemon=True)
        ticker.start()
        try:
            signal.signal(signal.SIGINT, _request_stop)
            if hasattr(signal, "SIGTERM"):
                signal.signal(signal.SIGTERM, _request_stop)
        except (ValueError, OSError):
            # Embedded callers may run run_service in a non-main thread.
            pass
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        stop_event.set()
        if server is not None:
            try:
                server.server_close()
            except OSError:
                pass
        if ticker is not None:
            ticker.join(timeout=5.0)
        if port_obj is not None:
            try:
                port_obj.close()
            except Exception:  # noqa: BLE001
                logger.exception("error while closing model port")
        remove_service_state(root, expected_pid=os.getpid())
        instance_lock.release()
        logger.info("service stopped pid=%s", os.getpid())
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m data_acquisition.service",
        description="数据获取后台服务（回环地址 JSON 控制面；Ctrl+C 或 shutdown 结束）",
    )
    parser.add_argument("--state-dir", type=Path, default=None)
    parser.add_argument("--storage-dir", type=Path, default=None)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-history", type=int, default=200)
    parser.add_argument("--no-dev-controls", action="store_true")
    parser.add_argument("--model-src", type=Path, default=None)
    parser.add_argument("--dataset-dir", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return run_service(
            state_dir=args.state_dir,
            storage_dir=args.storage_dir,
            host=args.host,
            port=args.port,
            interval_seconds=args.interval,
            seed=args.seed,
            max_history=args.max_history,
            enable_dev_controls=not args.no_dev_controls,
            model_src=args.model_src,
            dataset_dir=args.dataset_dir,
        )
    except (DataAcquisitionError, ValueError) as exc:
        print(f"service error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
