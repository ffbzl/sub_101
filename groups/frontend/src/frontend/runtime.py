"""Small runtime helpers shared by the gateway and host children."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from . import APP_ID, __version__

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8770


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat(timespec="milliseconds")


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_tail(path: Path, limit: int = 1400) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-limit:].strip()


def gateway_state_path(data_dir: Path) -> Path:
    return data_dir / "gateway.json"


def gateway_state(data_dir: Path, port: int) -> dict[str, Any]:
    return {
        "app": APP_ID,
        "version": __version__,
        "pid": os.getpid(),
        "host": DEFAULT_HOST,
        "port": port,
        "url": f"http://{DEFAULT_HOST}:{port}",
        "started_at": utc_now_iso(),
        "data_dir": str(data_dir),
    }
