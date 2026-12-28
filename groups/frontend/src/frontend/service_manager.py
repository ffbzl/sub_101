"""Lifecycle manager for the two loopback host processes.

`model` hosts the public ModelManager API. `acquisition` hosts the embedded
AcquisitionEngine and sends samples to the model host's public `process` RPC.
Both child processes receive a private token and self-exit if this gateway dies.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlencode

from .http_utils import HostCallError, internal_json_request
from .paths import REPO_ROOT, child_env, default_data_dir
from .runtime import read_tail, utc_now_iso

SERVICE_NAMES = ("model", "acquisition")
SERVICE_LABELS = {"model": "模型模块进程", "acquisition": "数据获取进程"}
SERVICE_MODULES = {"model": "model_layer", "acquisition": "data_acquisition"}


class ServiceManagerError(Exception):
    """Programming/lifecycle error in process orchestration."""


@dataclass
class HostRecord:
    process: subprocess.Popen[bytes] | None = None
    state: str = "stopped"
    port: int = 0
    token: str = ""
    log_path: Path | None = None
    error: str | None = None
    started_at: str | None = None
    version: str | None = None
    last_health: dict[str, Any] | None = None
    launch_count: int = 0


def _free_port(exclude: set[int] | None = None) -> int:
    excluded = exclude or set()
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        if port not in excluded:
            return port
    raise ServiceManagerError("无法分配本地回环端口")


def _normalize_targets(targets: Any, *, default_all: bool = True) -> list[str]:
    if targets is None:
        targets = list(SERVICE_NAMES) if default_all else []
    if not isinstance(targets, (list, tuple)):
        raise ServiceManagerError("targets 必须是服务名数组")
    normalized: list[str] = []
    for item in targets:
        if item not in SERVICE_NAMES:
            raise ServiceManagerError(f"未知的后台服务：{item!r}")
        if item not in normalized:
            normalized.append(item)
    return normalized


class ServiceManager:
    def __init__(
        self,
        data_dir: Path | None = None,
        *,
        python_executable: str | None = None,
        start_on_boot: bool = True,
    ) -> None:
        self.data_dir = (data_dir or default_data_dir()).expanduser().resolve()
        self.log_dir = self.data_dir / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.python_executable = python_executable or sys.executable
        self._lock = threading.RLock()
        self._op_lock = threading.RLock()
        self._closing = False
        self._tokens = {name: secrets.token_urlsafe(32) for name in SERVICE_NAMES}
        model_port = _free_port()
        acquisition_port = _free_port({model_port})
        self._ports = {"model": model_port, "acquisition": acquisition_port}
        self._records: dict[str, HostRecord] = {}
        for name in SERVICE_NAMES:
            self._records[name] = HostRecord(
                port=self._ports[name],
                token=self._tokens[name],
                log_path=self.log_dir / f"{name}_host.log",
            )
        self._boot_thread: threading.Thread | None = None
        self._boot_checked = False
        if start_on_boot:
            self.bootstrap_async()

    # ---------------------------------------------------------------- boot
    def bootstrap_async(self) -> None:
        if self._boot_thread is not None and self._boot_thread.is_alive():
            return

        def _run() -> None:
            try:
                self.start_targets(["model", "acquisition"])
            except Exception:  # noqa: BLE001 - state is exposed to the gateway
                import logging

                logging.getLogger("frontend.service_manager").exception(
                    "bootstrap of backend hosts failed"
                )

        self._boot_thread = threading.Thread(
            target=_run, name="frontend-service-bootstrap", daemon=True
        )
        self._boot_thread.start()

    def wait_until_boot_checked(self, timeout: float = 40.0) -> None:
        thread = self._boot_thread
        if thread is not None:
            thread.join(timeout=timeout)

    # -------------------------------------------------------------- records
    def _record_copy(self, name: str) -> HostRecord:
        with self._lock:
            record = self._records[name]
            return HostRecord(
                process=record.process,
                state=record.state,
                port=record.port,
                token=record.token,
                log_path=record.log_path,
                error=record.error,
                started_at=record.started_at,
                version=record.version,
                last_health=dict(record.last_health) if record.last_health else None,
                launch_count=record.launch_count,
            )

    def _mark_start_failure(self, name: str, process: subprocess.Popen[bytes], message: str) -> None:
        with self._lock:
            record = self._records[name]
            if record.process is process:
                record.process = None
                record.state = "error"
                record.error = message[:2400]
                record.version = None
                record.last_health = None
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def _spawn(self, name: str) -> tuple[subprocess.Popen[bytes], HostRecord]:
        record = self._record_copy(name)
        if not record.log_path:
            raise ServiceManagerError("host record has no log path")
        record.log_path.parent.mkdir(parents=True, exist_ok=True)
        with record.log_path.open("ab") as marker:
            marker.write(
                f"\n=== {name} host start {utc_now_iso()} pid-parent={os.getpid()} ===\n".encode(
                    "utf-8"
                )
            )
        if name == "model":
            module = "frontend.adapters.model_host"
            args = [
                "--port",
                str(self._ports[name]),
                "--data-dir",
                str(self.data_dir),
            ]
            extra = {
                "LAB_MONITOR_INTERNAL_TOKEN": self._tokens[name],
                "LAB_MONITOR_WATCH_STDIN": "1",
            }
        else:
            module = "frontend.adapters.acquisition_host"
            args = [
                "--port",
                str(self._ports[name]),
                "--data-dir",
                str(self.data_dir),
            ]
            extra = {
                "LAB_MONITOR_INTERNAL_TOKEN": self._tokens[name],
                "LAB_MONITOR_MODEL_URL": f"http://127.0.0.1:{self._ports['model']}",
                "LAB_MONITOR_MODEL_TOKEN": self._tokens["model"],
                "LAB_MONITOR_WATCH_STDIN": "1",
            }
        cmd = [self.python_executable, "-X", "utf8", "-m", module, *args]
        env = child_env(extra)
        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        log_handle = record.log_path.open("ab")
        try:
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                cwd=str(REPO_ROOT),
                env=env,
                creationflags=creationflags,
                close_fds=True,
            )
        finally:
            log_handle.close()
        return process, record

    def _start_service(self, name: str, timeout: float = 45.0) -> bool:
        # Caller holds _op_lock.
        with self._lock:
            if self._closing:
                raise ServiceManagerError("网关正在关闭，无法启动后台进程")
            current = self._records[name]
            existing = current.process
            if existing is not None and existing.poll() is None:
                if current.state == "stopping":
                    return False
                if current.state in {"starting", "running", "unreachable"}:
                    # Do not spawn a duplicate writer. Verify health when possible.
                    health_url = f"http://127.0.0.1:{self._ports[name]}/health"
                    try:
                        health = internal_json_request(
                            health_url, token=self._tokens[name], timeout=1.0
                        )
                    except HostCallError:
                        return False
                    with self._lock:
                        if self._records[name].process is existing:
                            self._records[name].state = "running"
                            self._records[name].version = health.get("version")
                            self._records[name].last_health = health
                            self._records[name].error = None
                    return True
            # Existing record might still say error after a dead process.
            try:
                process, record = self._spawn(name)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._records[name].state = "error"
                    self._records[name].error = f"无法启动进程：{type(exc).__name__}: {exc}"
                return False
            with self._lock:
                current = self._records[name]
                current.process = process
                current.state = "starting"
                current.error = None
                current.started_at = utc_now_iso()
                current.version = None
                current.last_health = None
                current.launch_count += 1
                port = self._ports[name]
                token = self._tokens[name]
                log_path = current.log_path
            health_url = f"http://127.0.0.1:{port}/health"
            deadline = time.monotonic() + timeout
            last_error = ""
            while time.monotonic() < deadline:
                returncode = process.poll()
                if returncode is not None:
                    tail = read_tail(log_path) if log_path else ""
                    self._mark_start_failure(
                        name,
                        process,
                        f"进程启动即退出（exit={returncode}）。{tail}",
                    )
                    return False
                try:
                    health = internal_json_request(health_url, token=token, timeout=0.8)
                except HostCallError as exc:
                    last_error = exc.message
                    time.sleep(0.08)
                    continue
                with self._lock:
                    if self._records[name].process is process:
                        self._records[name].state = "running"
                        self._records[name].version = health.get("version")
                        self._records[name].last_health = health
                        self._records[name].error = None
                return True
            tail = read_tail(log_path) if log_path else ""
            self._mark_start_failure(
                name,
                process,
                f"等待后台进程就绪超时（{timeout:.0f}s）：{last_error}。{tail}",
            )
            return False

    def _stop_service(self, name: str, timeout: float = 10.0) -> None:
        # Caller holds _op_lock.
        with self._lock:
            record = self._records[name]
            process = record.process
            if process is None:
                record.state = "stopped"
                record.error = None
                record.version = None
                record.last_health = None
                return
            record.state = "stopping"
            port = self._ports[name]
            token = self._tokens[name]
        if process.poll() is None:
            try:
                internal_json_request(
                    f"http://127.0.0.1:{port}/shutdown",
                    method="POST",
                    payload={},
                    token=token,
                    timeout=3.0,
                )
            except HostCallError:
                pass
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    process.terminate()
                    process.wait(timeout=4.0)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        process.kill()
                        process.wait(timeout=3.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        with self._lock:
            record = self._records[name]
            if record.process is process:
                record.process = None
                record.state = "stopped"
                record.error = None
                record.version = None
                record.last_health = None

    # ------------------------------------------------------------ public ops
    def start_targets(self, targets: Any = None) -> list[dict[str, Any]]:
        requested = _normalize_targets(targets)
        with self._op_lock:
            model_requested = "model" in requested or "acquisition" in requested
            model_ready = True
            if model_requested:
                model_ready = self._start_service("model")
            if "acquisition" in requested:
                if model_ready:
                    self._start_service("acquisition")
                else:
                    with self._lock:
                        acq = self._records["acquisition"]
                        if acq.process is None:
                            acq.state = "error"
                            acq.error = "模型模块进程尚未就绪，数据获取进程未启动"
            return self.snapshot()

    def stop_targets(self, targets: Any = None) -> list[dict[str, Any]]:
        requested = _normalize_targets(targets)
        with self._op_lock:
            stop_order = [name for name in ("acquisition", "model") if name in requested]
            for name in stop_order:
                self._stop_service(name)
            return self.snapshot()

    def close_all(self) -> None:
        with self._op_lock:
            self._closing = True
            for name in ("acquisition", "model"):
                try:
                    self._stop_service(name, timeout=8.0)
                except Exception:  # noqa: BLE001 - gateway exit must still finish
                    import logging

                    logging.getLogger("frontend.service_manager").exception(
                        "failed to stop %s during gateway shutdown", name
                    )

    def snapshot(self, *, include_logs: bool = True) -> list[dict[str, Any]]:
        for name in SERVICE_NAMES:
            self._refresh_one(name)
        result: list[dict[str, Any]] = []
        with self._lock:
            for name in SERVICE_NAMES:
                record = self._records[name]
                running = record.process is not None and record.process.poll() is None
                info: dict[str, Any] = {
                    "name": name,
                    "label": SERVICE_LABELS[name],
                    "module": SERVICE_MODULES[name],
                    "state": record.state,
                    "pid": record.process.pid if running and record.process is not None else None,
                    "version": record.version,
                    "started_at": record.started_at,
                    "error": record.error,
                    "launch_count": record.launch_count,
                }
                if include_logs and record.log_path is not None:
                    info["log_file"] = str(record.log_path)
                result.append(info)
        return result

    def _refresh_one(self, name: str) -> None:
        with self._lock:
            record = self._records[name]
            process = record.process
            state = record.state
            if process is None:
                return
            port = self._ports[name]
            token = self._tokens[name]
            log_path = record.log_path
            returncode = process.poll()
        if returncode is not None:
            if state == "stopping":
                return
            with self._lock:
                if self._records[name].process is process:
                    self._records[name].state = "error"
                    self._records[name].error = (
                        f"进程已退出（exit={returncode}）。"
                        + (read_tail(log_path) if log_path else "")
                    )[:2400]
                    self._records[name].process = None
                    self._records[name].version = None
                    self._records[name].last_health = None
            return
        try:
            health = internal_json_request(
                f"http://127.0.0.1:{port}/health", token=token, timeout=0.7
            )
        except HostCallError as exc:
            if state in {"running", "unreachable"}:
                with self._lock:
                    if self._records[name].process is process:
                        self._records[name].state = "unreachable"
                        self._records[name].error = f"后台进程健康检查失败：{exc.message}"
            return
        with self._lock:
            if self._records[name].process is process:
                self._records[name].state = "running"
                self._records[name].version = health.get("version")
                self._records[name].last_health = health
                self._records[name].error = None

    def call_host(
        self,
        name: str,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        if name not in SERVICE_NAMES:
            raise ServiceManagerError(f"unknown host: {name}")
        with self._lock:
            record = self._records[name]
            process = record.process
            state = record.state
            port = self._ports[name]
            token = self._tokens[name]
            label = SERVICE_LABELS[name]
        if process is None or process.poll() is not None or state in {"stopped", "error", "stopping"}:
            raise HostCallError(
                f"{label}未运行，请先在“后台服务”中启动",
                status_code=503,
                error_type="ServiceUnavailable",
            )
        url = f"http://127.0.0.1:{port}{path}"
        if params:
            clean = {key: value for key, value in params.items() if value is not None}
            if clean:
                url += "?" + urlencode(clean)
        try:
            return internal_json_request(
                url,
                method=method,
                payload=payload,
                token=token,
                timeout=timeout,
            )
        except HostCallError as exc:
            if exc.status_code is None:
                raise HostCallError(
                    f"{label}暂不可达：{exc.message}",
                    status_code=503,
                    error_type="ServiceUnavailable",
                ) from exc
            raise

    def describe_runtime(self) -> dict[str, Any]:
        with self._lock:
            model = self._records["model"]
            acquisition = self._records["acquisition"]
            model_health = dict(model.last_health) if model.last_health else {}
            return {
                "data_dir": str(self.data_dir),
                "logs_dir": str(self.log_dir),
                "model_layer_version": model.version,
                "data_acquisition_version": acquisition.version,
                "sklearn_version": model_health.get("sklearn_version"),
                "model_capabilities": list(model_health.get("capabilities") or []),
                "service_labels": dict(SERVICE_LABELS),
            }
