"""Runtime state-directory helpers (never inside the source asset by default)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any

from .errors import ServiceStateError

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
STATE_FILENAME = "service.json"
LOG_FILENAME = "acquisition.log"
LOCK_FILENAME = "service.lock"


def default_state_dir() -> Path:
    """Return a per-user deployment directory outside the repository."""

    explicit = os.environ.get("DATA_ACQUISITION_STATE_DIR")
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return base / "LabMonitorData" / "data_acquisition"


def state_path(state_dir: str | Path | None = None) -> Path:
    return (Path(state_dir) if state_dir is not None else default_state_dir()) / STATE_FILENAME


def read_service_state(state_dir: str | Path | None = None) -> dict[str, Any] | None:
    path = state_path(state_dir)
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ServiceStateError(f"cannot read service state {path}: {exc}") from exc
    if not isinstance(state, dict):
        raise ServiceStateError(f"service state {path} is not a JSON object")
    for key in ("pid", "url", "port", "started_at"):
        if key not in state:
            raise ServiceStateError(f"service state {path} lacks required field {key!r}")
    if not isinstance(state["url"], str) or not state["url"].startswith("http://"):
        raise ServiceStateError(f"service state {path} has an invalid url")
    return state


def write_service_state(state_dir: str | Path, state: dict[str, Any]) -> Path:
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / STATE_FILENAME
    fd, temporary_name = tempfile.mkstemp(prefix=".service-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        Path(temporary_name).unlink(missing_ok=True)
        raise
    return path


def remove_service_state(state_dir: str | Path, *, expected_pid: int | None = None) -> bool:
    path = state_path(state_dir)
    if not path.exists():
        return False
    if expected_pid is not None:
        try:
            current = read_service_state(state_dir)
        except ServiceStateError:
            current = None
        if current is not None and current.get("pid") != expected_pid:
            return False
    path.unlink(missing_ok=True)
    return True
