"""Subprocess/browser-free HTTP helpers for frontend integration tests."""

from __future__ import annotations

from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

GROUP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = GROUP_ROOT.parents[1]
FRONTEND_SRC = GROUP_ROOT / "src"


class Client:
    """A cookie-aware JSON client; CSRF token is learned from login/register."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.jar = CookieJar()
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.jar))
        self.csrf: str | None = None

    def call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        csrf: bool = False,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, Any]]:
        data: bytes | None = None
        request_headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json; charset=utf-8"
        if csrf and self.csrf:
            request_headers["X-CSRF-Token"] = self.csrf
        if headers:
            request_headers.update(headers)
        request = Request(
            self.base_url + path, data=data, headers=request_headers, method=method
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                status = response.status
                raw = response.read()
        except HTTPError as exc:
            status = exc.code
            raw = exc.read()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            payload = {"_raw": raw[:500].decode("utf-8", errors="replace")}
        if isinstance(payload, dict) and isinstance(payload.get("csrf"), str):
            self.csrf = payload["csrf"]
        return status, payload

    def ok(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        csrf: bool = False,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        status, payload = self.call(method, path, body, csrf=csrf, timeout=timeout)
        if status != 200 or payload.get("ok") is not True:
            raise AssertionError(f"{method} {path} failed: HTTP {status} {payload}")
        return payload

    def register(
        self, name: str, employee_id: str, role: str, department: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name,
            "employee_id": employee_id,
            "role": role,
            "department": department or "",
        }
        return self.ok("POST", "/api/auth/register", body)

    def login(self, user_id: str) -> dict[str, Any]:
        return self.ok("POST", "/api/auth/login", {"user_id": user_id})


def wait_for(
    predicate: Callable[[], Any],
    *,
    timeout: float = 10.0,
    interval: float = 0.08,
    message: str = "condition was not met",
) -> Any:
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"{message} within {timeout}s; last={last!r}")


class GatewayProcess:
    """Spawn `python -m frontend --port 0` in an isolated runtime directory."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        services: bool = True,
        timeout: float = 30.0,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.stdout_path = self.data_dir / "gateway_test_stdout.log"
        self.stderr_path = self.data_dir / "gateway_test_stderr.log"
        self._stdout = self.stdout_path.open("ab")
        self._stderr = self.stderr_path.open("ab")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(FRONTEND_SRC)
        env["LAB_MONITOR_HOME"] = str(self.data_dir)
        env["PYTHONUTF8"] = "1"
        command = [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "frontend",
            "--port",
            "0",
            "--data-dir",
            str(self.data_dir),
        ]
        if not services:
            command.append("--no-services")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            command,
            cwd=str(REPO_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self._stdout,
            stderr=self._stderr,
            creationflags=creationflags,
        )
        self.url = ""
        self.port = 0
        self._wait_ready(timeout)

    def _wait_ready(self, timeout: float) -> None:
        state_path = self.data_dir / "gateway.json"
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + timeout
        last_error = ""
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"gateway exited early with {self.proc.returncode}: {self.tail(self.stderr_path)}"
                )
            if state_path.exists():
                try:
                    state = json.loads(state_path.read_text(encoding="utf-8"))
                    url = str(state["url"])
                    with opener.open(url + "/api/health", timeout=1.0) as response:
                        health = json.loads(response.read().decode("utf-8"))
                    if health.get("app") == "lab-monitor-frontend":
                        self.url = url
                        self.port = int(state["port"])
                        return
                except (OSError, ValueError, KeyError, json.JSONDecodeError, URLError) as exc:
                    last_error = str(exc)
            time.sleep(0.06)
        raise RuntimeError(
            f"gateway did not become ready ({last_error}): {self.tail(self.stderr_path)}"
        )

    @staticmethod
    def tail(path: Path, limit: int = 3000) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")[-limit:]
        except OSError:
            return ""

    def close(self, *, terminate: bool = True) -> int | None:
        if self.proc.poll() is None and terminate:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5.0)
        elif self.proc.poll() is None:
            try:
                self.proc.wait(timeout=15.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5.0)
        for handle in (self._stdout, self._stderr):
            try:
                handle.close()
            except OSError:
                pass
        return self.proc.returncode

    def __enter__(self) -> "GatewayProcess":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def processes_by_name(client: Client) -> dict[str, dict[str, Any]]:
    payload = client.ok("GET", "/api/system/processes")
    return {item["name"]: item for item in payload["processes"]}


def wait_services(
    client: Client,
    *,
    states: dict[str, str] | None = None,
    timeout: float = 60.0,
) -> dict[str, dict[str, Any]]:
    wanted = states or {"model": "running", "acquisition": "running"}
    last: dict[str, dict[str, Any]] = {}

    def _check() -> dict[str, dict[str, Any]] | None:
        nonlocal last
        last = processes_by_name(client)
        return last if all(last.get(name, {}).get("state") == state for name, state in wanted.items()) else None

    return wait_for(_check, timeout=timeout, interval=0.15, message="backend hosts did not reach expected states")
