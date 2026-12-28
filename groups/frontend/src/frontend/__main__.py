"""Run the local LabMonitor web gateway."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

from . import APP_ID, __version__
from .app import FrontendApp
from .http_utils import GatewayError
from .paths import WEB_ROOT, default_data_dir
from .runtime import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    atomic_write_json,
    gateway_state,
    gateway_state_path,
    utc_now_iso,
)
from .service_manager import ServiceManager

logger = logging.getLogger("frontend.gateway")

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}
_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
_MAX_API_BODY = 256 * 1024


class GatewayHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128
    app: FrontendApp

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler], app: FrontendApp) -> None:
        super().__init__(address, handler)
        self.app = app


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LabMonitorWeb/" + __version__
    sys_version = ""
    server: GatewayHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        logger.debug("http " + fmt, *args)

    def _allowed_hosts(self) -> set[str]:
        port = int(self.server.server_address[1])
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _allowed_origins(self) -> set[str]:
        port = int(self.server.server_address[1])
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self._security_headers()
            for key, value in extra_headers or []:
                self.send_header(key, value)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
        except (ConnectionError, OSError):
            # The browser navigated away or closed the tab mid-response.
            pass
        finally:
            self.close_connection = True

    def _send_api_error(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"ok": False, "error": {"code": code, "message": message}})

    def _host_ok(self) -> bool:
        if self.headers.get("Host", "") not in self._allowed_hosts():
            self._send_api_error(403, "invalid_host", "invalid Host header")
            return False
        return True

    def _read_json(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("application/json"):
            raise GatewayError(415, "unsupported_media_type", "请求体必须使用 application/json")
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise GatewayError(400, "invalid_content_length", "无效的 Content-Length") from exc
        if length < 0 or length > _MAX_API_BODY:
            raise GatewayError(413, "payload_too_large", "请求体过大")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise GatewayError(400, "invalid_json", f"请求 JSON 无法解析：{exc}") from exc
        if not isinstance(value, dict):
            raise GatewayError(400, "invalid_json", "请求 JSON 顶层必须是对象")
        return value

    def _serve_static(self, raw_path: str) -> None:
        if self.command != "GET":
            self._send_api_error(405, "method_not_allowed", "method not allowed")
            return
        decoded = unquote(raw_path)
        if "\x00" in decoded:
            self._send_api_error(400, "invalid_path", "invalid path")
            return
        relative = decoded.lstrip("/") or "index.html"
        try:
            candidate = (WEB_ROOT / relative).resolve()
            candidate.relative_to(WEB_ROOT.resolve())
        except (ValueError, OSError):
            self._send_api_error(404, "not_found", "resource not found")
            return
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            self._send_api_error(404, "not_found", "resource not found")
            return
        try:
            data = candidate.read_bytes()
        except OSError:
            self._send_api_error(500, "static_error", "cannot read static resource")
            return
        content_type = _MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self._security_headers()
        if candidate.suffix.lower() == ".html":
            self.send_header("Content-Security-Policy", _CSP)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        self.close_connection = True

    def _handle(self) -> None:
        if not self._host_ok():
            return
        parsed = urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            self._serve_static(parsed.path)
            return
        if self.command in {"POST", "PATCH", "DELETE"}:
            origin = self.headers.get("Origin")
            if origin is not None and origin not in self._allowed_origins():
                self._send_api_error(403, "invalid_origin", "cross-origin requests are not allowed")
                return
        try:
            if self.command == "GET":
                payload: dict[str, Any] = {}
            elif self.command in {"POST", "PATCH", "DELETE"}:
                payload = self._read_json()
            else:
                self._send_api_error(405, "method_not_allowed", "method not allowed")
                return
            query = {
                key: values[-1]
                for key, values in parse_qs(parsed.query, keep_blank_values=True).items()
            }
            status, body, extra_headers = self.server.app.dispatch(
                self.command, parsed.path, query, payload, self.headers
            )
            self._send_json(status, body, extra_headers)
        except GatewayError as exc:
            self._send_api_error(exc.status, exc.code, exc.message)
        except Exception:  # noqa: BLE001 - never leak stack traces to the browser
            logger.exception("unexpected gateway error for %s %s", self.command, self.path)
            self._send_api_error(500, "internal_error", "服务内部错误，请查看本机日志")

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_PUT(self) -> None:  # noqa: N802
        self._handle()

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle()

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send_api_error(405, "method_not_allowed", "CORS preflight is not enabled")


def configure_logging(data_dir: Path) -> None:
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("frontend")
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(
        log_dir / "frontend.log", maxBytes=3 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(handler)
    root.propagate = False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m frontend", description="实验室设备异常监测平台前端网关")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--no-services", action="store_true", help="仅启动身份与界面网关，不唤起后台进程")
    parser.add_argument("--open", action="store_true", help="就绪后打开默认浏览器")
    parser.add_argument("--version", action="version", version=f"LabMonitor frontend {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost"}:
        print("frontend gateway may bind only to loopback (127.0.0.1/localhost)", file=sys.stderr)
        return 2
    if isinstance(args.port, bool) or not isinstance(args.port, int) or not 0 <= args.port <= 65535:
        print("port must be an integer in 0..65535", file=sys.stderr)
        return 2
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"cannot create data directory {data_dir}: {exc}", file=sys.stderr)
        return 2
    configure_logging(data_dir)
    services: ServiceManager | None = None
    server: GatewayHTTPServer | None = None
    app: FrontendApp | None = None
    state_path = gateway_state_path(data_dir)
    started_at = utc_now_iso()
    try:
        services = ServiceManager(data_dir, start_on_boot=not args.no_services)
        app = FrontendApp(
            data_dir, services=services, start_services=not args.no_services
        )
        server = GatewayHTTPServer((args.host, args.port), GatewayHandler, app)
        actual_port = int(server.server_address[1])
        info = gateway_state(data_dir, actual_port)
        info["started_at"] = started_at
        info["host"] = args.host
        info["url"] = f"http://127.0.0.1:{actual_port}"
        app.gateway_info = info
        atomic_write_json(state_path, info)
        logger.info(
            "gateway started pid=%s url=%s data_dir=%s no_services=%s",
            os.getpid(),
            info["url"],
            data_dir,
            args.no_services,
        )
        if args.open:
            threading.Timer(0.6, lambda: webbrowser.open(info["url"])).start()

        def _request_stop(signum: int | None = None, frame: Any = None) -> None:
            logger.info("gateway stop requested signum=%s", signum)
            threading.Thread(target=server.shutdown, daemon=True).start()

        app.set_shutdown_callback(server.shutdown)
        try:
            signal.signal(signal.SIGINT, _request_stop)
            if hasattr(signal, "SIGTERM"):
                signal.signal(signal.SIGTERM, _request_stop)
        except (ValueError, OSError):
            pass
        server.serve_forever(poll_interval=0.25)
        return 0
    except OSError as exc:
        logger.exception("gateway failed to bind or initialize")
        print(f"frontend gateway startup failed: {exc}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001
        logger.exception("gateway failed to initialize")
        print("frontend gateway startup failed; see log", file=sys.stderr)
        return 3
    finally:
        if server is not None:
            try:
                server.server_close()
            except OSError:
                pass
        if app is not None:
            app.close()
        if services is not None:
            services.close_all()
        try:
            if state_path.exists():
                state = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(state, dict) and state.get("pid") == os.getpid():
                    state_path.unlink()
        except (OSError, json.JSONDecodeError):
            pass
        logger.info("gateway stopped pid=%s", os.getpid())
        logging.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
