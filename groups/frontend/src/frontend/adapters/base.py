"""Tiny token-protected loopback JSON server used by frontend host processes."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import logging
import os
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, urlsplit

_MAX_BODY_BYTES = 2 * 1024 * 1024


class HostBusinessError(Exception):
    def __init__(self, status: int, error_type: str, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.error_type = error_type
        self.message = message


class InternalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        service_name: str,
        token: str,
        context: dict[str, Any],
    ) -> None:
        super().__init__(address, handler)
        self.service_name = service_name
        self.token = token
        self.context = context


class BaseInternalHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LabMonitorInternal/0.1"
    sys_version = ""
    server: InternalHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        logging.getLogger(self.server.service_name).debug("internal http " + fmt, *args)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True

    def _send_error(self, status: int, error_type: str, message: str) -> None:
        self._send_json(
            status,
            {"ok": False, "error": {"type": error_type, "message": message}},
        )

    def _read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise HostBusinessError(400, "InvalidRequestError", "invalid Content-Length") from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise HostBusinessError(400, "InvalidRequestError", "request body is too large")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise HostBusinessError(
                400, "InvalidRequestError", f"request body must be valid JSON: {exc}"
            ) from exc
        if not isinstance(value, dict):
            raise HostBusinessError(400, "InvalidRequestError", "request body must be a JSON object")
        return value

    def _authorized(self) -> bool:
        supplied = self.headers.get("X-Internal-Token", "")
        return bool(supplied) and hmac.compare_digest(supplied, self.server.token)

    def _dispatch(self, method: str) -> None:
        if not self._authorized():
            self._send_error(401, "Unauthorized", "missing or invalid internal token")
            return
        try:
            parsed = urlsplit(self.path)
            raw_query = parse_qs(parsed.query, keep_blank_values=True)
            query = {key: values[-1] for key, values in raw_query.items()}
            payload = self._read_json() if method == "POST" else {}
            status, body = self.route(method, parsed.path, query, payload)
            merged = {"ok": True}
            merged.update(body)
            self._send_json(status, merged)
        except HostBusinessError as exc:
            self._send_error(exc.status, exc.error_type, exc.message)
        except Exception:  # noqa: BLE001 - host boundary must return a structured error
            logging.getLogger(self.server.service_name).exception(
                "unexpected %s %s", method, self.path
            )
            self._send_error(500, "InternalHostError", "internal host error; see host log")

    def route(
        self, method: str, path: str, query: dict[str, str], payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        raise NotImplementedError

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._dispatch("POST")


def require_text(payload: dict[str, Any], key: str, *, nonempty: bool = True) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or (nonempty and not value):
        raise HostBusinessError(400, "InvalidRequestError", f"missing/non-string field {key!r}")
    return value


def schedule_shutdown(server: InternalHTTPServer, stop_event: threading.Event) -> None:
    stop_event.set()

    def _stop() -> None:
        server.shutdown()

    threading.Timer(0.08, _stop).start()


def start_parent_watchdog() -> None:
    """Exit the host if its gateway parent dies and closes the stdin pipe."""

    if os.environ.get("LAB_MONITOR_WATCH_STDIN") != "1":
        return

    def _watch() -> None:
        logger = logging.getLogger("frontend.watchdog")
        try:
            # Use the raw descriptor, never sys.stdin.buffer: a daemon thread
            # blocked on the buffered reader can deadlock interpreter shutdown.
            fd = sys.stdin.fileno()
            while True:
                chunk = os.read(fd, 1)
                if chunk == b"":
                    break
        except Exception:  # noqa: BLE001 - any stdin failure means parent is gone
            pass
        logger.warning("gateway stdin closed; host pid=%s exiting to avoid orphan", os.getpid())
        try:
            logging.shutdown()
        finally:
            os._exit(0)

    threading.Thread(target=_watch, name="parent-watchdog", daemon=True).start()
