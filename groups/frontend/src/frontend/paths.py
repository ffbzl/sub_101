"""Locations owned by the frontend group and read-only integration roots."""

from __future__ import annotations

import os
from pathlib import Path
import sys

PACKAGE_DIR = Path(__file__).resolve().parent
GROUP_ROOT = PACKAGE_DIR.parents[1]
REPO_ROOT = PACKAGE_DIR.parents[3]
WEB_ROOT = GROUP_ROOT / "web"
MODEL_LAYER_SRC = REPO_ROOT / "groups" / "model_layer" / "src"
DATA_ACQUISITION_SRC = REPO_ROOT / "groups" / "data_acquisition" / "src"
WORK_ORDER_SRC = REPO_ROOT / "groups" / "work_order" / "src"


def ensure_backend_paths() -> None:
    """Make the read-only sibling packages importable for child host processes."""

    for candidate in (MODEL_LAYER_SRC, DATA_ACQUISITION_SRC, WORK_ORDER_SRC):
        text = str(candidate)
        if candidate.is_dir() and text not in sys.path:
            sys.path.insert(0, text)


def default_data_dir() -> Path:
    """Runtime data lives outside the repository, in the user's local profile."""

    override = os.environ.get("LAB_MONITOR_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "LabMonitorData" / "frontend"
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg) / "LabMonitorData" / "frontend"
    return Path.home() / ".local" / "state" / "LabMonitorData" / "frontend"


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for host children: frontend importable, no inherited secrets."""

    env = os.environ.copy()
    source_root = str(GROUP_ROOT / "src")
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = source_root + (os.pathsep + previous if previous else "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env
