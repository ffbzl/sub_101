"""Append-only local operation trace (JSON Lines)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any

from .runtime import utc_now_iso


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def append(
        self,
        actor: dict[str, Any] | None,
        action: str,
        *,
        target: str = "",
        outcome: str = "ok",
        detail: dict[str, Any] | None = None,
    ) -> None:
        entry = {
            "at": utc_now_iso(),
            "actor": actor,
            "action": action,
            "target": target,
            "outcome": outcome,
            "detail": detail or {},
        }
        try:
            line = json.dumps(entry, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            line = json.dumps(
                {**entry, "detail": {"unserializable": True}}, ensure_ascii=False, allow_nan=False
            )
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line + "\n")
                handle.flush()

    def tail(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                return []
            try:
                lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return []
        entries: list[dict[str, Any]] = []
        for line in reversed(lines[-max(1, limit) * 2 :]):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                entries.append(value)
            if len(entries) >= limit:
                break
        return entries
