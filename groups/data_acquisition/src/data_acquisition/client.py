"""Loopback JSON client and detached-process launcher for the debug service."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .engine import DEFAULT_INTERVAL_SECONDS, validate_interval
from .errors import (
    RemoteCommandError,
    ServiceStateError,
    ServiceUnavailableError,
)
from .runtime import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    default_state_dir,
    read_service_state,
    remove_service_state,
    state_path,
)

# Deliberately detached children must outlive this module-level reference;
# keeping their Popen objects also avoids ResourceWarning noise in debug CLIs.
_DETACHED_PROCESSES: list[subprocess.Popen[bytes]] = []


class ControlClient:
    """Small standard-library client for the local debug control API."""

    def __init__(self, base_url: str, *, timeout: float = 5.0) -> None:
        url = base_url.rstrip("/")
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("ControlClient received an invalid loopback URL") from exc
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username is not None
            or parsed.password is not None
            or port is None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("ControlClient only accepts a loopback http://127.0.0.1:<port> URL")
        self.base_url = url
        self.timeout = timeout
        self._opener = build_opener(ProxyHandler({}))

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = self.base_url + path
        if params:
            clean = {key: value for key, value in params.items() if value is not None}
            if clean:
                url += "?" + urlencode(clean)
        body: bytes | None = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
                status = response.status
        except HTTPError as exc:
            raw = exc.read()
            try:
                error_payload = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                error_payload = {}
            detail = error_payload.get("error") if isinstance(error_payload, dict) else None
            if isinstance(detail, dict):
                message = str(detail.get("message", f"HTTP {exc.code}"))
                error_type = detail.get("type")
            else:
                message = f"HTTP {exc.code}: {exc.reason}"
                error_type = None
            raise RemoteCommandError(
                message, status_code=exc.code, error_type=error_type
            ) from exc
        except (URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise ServiceUnavailableError(
                f"数据获取控制服务不可达（{self.base_url}）：{exc}"
            ) from exc
        if status != 200:
            raise RemoteCommandError(f"unexpected HTTP status {status}", status_code=status)
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise RemoteCommandError("control service returned non-JSON response") from exc
        if not isinstance(decoded, dict):
            raise RemoteCommandError("control service returned a non-object response")
        if decoded.get("ok") is not True:
            error = decoded.get("error")
            if isinstance(error, dict):
                raise RemoteCommandError(
                    str(error.get("message", "control command failed")),
                    status_code=status,
                    error_type=error.get("type"),
                )
            raise RemoteCommandError("control command failed without error detail")
        return decoded

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/status")

    def history(
        self, *, limit: int = 20, after_event_id: int | None = None
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            "/history",
            params={"limit": limit, "after_event_id": after_event_id},
        )

    def set_interval(self, seconds: float) -> dict[str, Any]:
        return self._request("POST", "/interval", payload={"seconds": seconds})

    def start_device(
        self,
        profile_id: str,
        *,
        signature: str | None = None,
        stream_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"profile_id": profile_id}
        if signature is not None:
            payload["signature"] = signature
        if stream_id is not None:
            payload["stream_id"] = stream_id
        return self._request("POST", "/devices", payload=payload)

    def stop_device(self, stream_id: str) -> dict[str, Any]:
        return self._request("POST", "/devices/stop", payload={"stream_id": stream_id})

    def inject_anomaly(
        self, *, stream_id: str | None = None, signature: str | None = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if stream_id is not None:
            payload["stream_id"] = stream_id
        if signature is not None:
            payload["signature"] = signature
        return self._request("POST", "/inject-anomaly", payload=payload)

    def pause(self) -> dict[str, Any]:
        return self._request("POST", "/pause", payload={})

    def resume(self) -> dict[str, Any]:
        return self._request("POST", "/resume", payload={})

    def promote_for_debug(self, signature: str) -> dict[str, Any]:
        return self._request("POST", "/dev/promote", payload={"signature": signature})

    def shutdown(self) -> dict[str, Any]:
        return self._request("POST", "/shutdown", payload={})


def client_from_state(state_dir: str | Path | None = None) -> tuple[ControlClient, dict[str, Any]]:
    directory = Path(state_dir) if state_dir is not None else default_state_dir()
    state = read_service_state(directory)
    if state is None:
        raise ServiceUnavailableError(
            f"未在状态目录发现运行中的服务：{directory / 'service.json'}。"
            "请先执行 start，或在代码中嵌入 AcquisitionEngine。"
        )
    return ControlClient(str(state["url"])), state


def _log_tail(path: Path, limit: int = 2500) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-limit:]


def launch_background(
    *,
    state_dir: str | Path | None = None,
    storage_dir: str | Path | None = None,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    seed: int = 0,
    startup_timeout: float = 20.0,
) -> dict[str, Any]:
    """Start a detached service process and wait until its loopback health check passes."""

    validate_interval(interval_seconds)
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("port must be an integer in 0..65535")
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("the debug service may bind only to loopback (127.0.0.1/localhost)")
    root = Path(state_dir) if state_dir is not None else default_state_dir()
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    existing = read_service_state(root)
    if existing is not None:
        try:
            ControlClient(str(existing["url"])).health()
            return {**existing, "ok": True, "already_running": True, "state_dir": str(root)}
        except ServiceUnavailableError:
            remove_service_state(root)

    store = (
        Path(storage_dir).expanduser().resolve()
        if storage_dir is not None
        else (root / "model_store")
    )
    src_dir = str(Path(__file__).resolve().parents[1])
    env = os.environ.copy()
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src_dir + (os.pathsep + previous if previous else "")
    stdout_path = root / "service_stdout.log"
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "data_acquisition.service",
        "--state-dir",
        str(root),
        "--storage-dir",
        str(store),
        "--host",
        host,
        "--port",
        str(port),
        "--interval",
        str(float(interval_seconds)),
        "--seed",
        str(seed),
    ]
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    log_handle = stdout_path.open("ab")
    try:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            cwd=str(root),
            env=env,
            creationflags=creationflags,
            close_fds=True,
        )
    finally:
        log_handle.close()
    _DETACHED_PROCESSES.append(process)

    deadline = time.monotonic() + startup_timeout
    last_error = ""
    while time.monotonic() < deadline:
        returncode = process.poll()
        if returncode is not None:
            raise ServiceStateError(
                f"数据获取后台进程启动即退出（exit={returncode}）。日志尾部："
                + _log_tail(stdout_path)
            )
        try:
            state = read_service_state(root)
        except ServiceStateError as exc:
            last_error = str(exc)
            state = None
        if state is not None and state.get("pid") == process.pid:
            try:
                health = ControlClient(str(state["url"]), timeout=1.0).health()
                if health.get("ok") is True:
                    return {
                        **state,
                        "ok": True,
                        "already_running": False,
                        "state_dir": str(root),
                        "stdout_log": str(stdout_path),
                    }
            except (ServiceUnavailableError, RemoteCommandError) as exc:
                last_error = str(exc)
        time.sleep(0.05)
    try:
        process.terminate()
    except OSError:
        pass
    try:
        process.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        pass
    remove_service_state(root, expected_pid=process.pid)
    raise ServiceStateError(
        f"等待后台服务启动超时（{startup_timeout}s）。{last_error} 日志尾部："
        + _log_tail(stdout_path)
    )


def stop_background(
    state_dir: str | Path | None = None, *, timeout: float = 10.0
) -> dict[str, Any]:
    root = Path(state_dir) if state_dir is not None else default_state_dir()
    state = read_service_state(root)
    if state is None:
        return {"ok": True, "already_stopped": True, "state_dir": str(root)}
    pid = state.get("pid")
    try:
        ControlClient(str(state["url"]), timeout=3.0).shutdown()
    except ServiceUnavailableError:
        remove_service_state(root, expected_pid=pid)
        return {"ok": True, "stopped": True, "pid": pid, "state_dir": str(root)}
    deadline = time.monotonic() + timeout
    url = str(state["url"])
    state_gone = False
    while time.monotonic() < deadline:
        if read_service_state(root) is None:
            state_gone = True
            try:
                ControlClient(url, timeout=0.5).health()
            except ServiceUnavailableError:
                return {"ok": True, "stopped": True, "pid": pid, "state_dir": str(root)}
            except RemoteCommandError:
                pass
        time.sleep(0.05)
    detail = "状态文件已清理，但端口仍在响应" if state_gone else "状态文件仍在"
    raise ServiceStateError(f"服务在 {timeout}s 内未停止（{detail}）：{url}")
