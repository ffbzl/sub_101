"""Local password-free identities and in-memory sessions.

Only names, employee IDs, roles and an optional department are persisted. There
is deliberately no password or credential hash in this local demonstration.
"""

from __future__ import annotations

from dataclasses import dataclass
import hmac
import json
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any

from .http_utils import GatewayError
from .roles import ROLE_ORDER, role_public
from .runtime import atomic_write_json, utc_now_iso

_EMPLOYEE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,23}$")
_MAX_NAME = 32
_MAX_DEPARTMENT = 48
SESSION_TTL_SECONDS = 12 * 60 * 60


def _clean_text(value: Any, field: str, *, min_len: int, max_len: int) -> str:
    if not isinstance(value, str):
        raise GatewayError(400, "invalid_" + field, f"{field} must be a string")
    collapsed = " ".join(value.strip().split())
    if len(collapsed) < min_len or len(collapsed) > max_len:
        raise GatewayError(
            400,
            "invalid_" + field,
            f"{field} 长度须在 {min_len}–{max_len} 个字符之间",
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in collapsed):
        raise GatewayError(400, "invalid_" + field, f"{field} 包含不可见控制字符")
    return collapsed


@dataclass(frozen=True)
class User:
    id: str
    name: str
    employee_id: str
    role: str
    department: str | None
    created_at: str

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "employee_id": self.employee_id,
            "role": self.role,
            "role_label": role_public(self.role)["label"],
            "department": self.department,
            "created_at": self.created_at,
        }

    def to_actor(self) -> dict[str, str]:
        return {
            "id": self.id,
            "name": self.name,
            "employee_id": self.employee_id,
            "role": self.role,
        }


@dataclass(frozen=True)
class Session:
    token: str
    csrf: str
    user_id: str
    created_at: float
    expires_at: float


class UserStore:
    """A small atomic JSON user registry owned by this group."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._users: dict[str, User] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            rows = raw.get("users") if isinstance(raw, dict) else None
            if not isinstance(rows, list):
                raise ValueError("missing users array")
            users: dict[str, User] = {}
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("user row must be an object")
                role = row["role"]
                if role not in ROLE_ORDER:
                    raise ValueError("unknown role")
                user = User(
                    id=str(row["id"]),
                    name=str(row["name"]),
                    employee_id=str(row["employee_id"]),
                    role=role,
                    department=row.get("department") if isinstance(row.get("department"), str) else None,
                    created_at=str(row["created_at"]),
                )
                if not user.id or not user.name or user.id in users:
                    raise ValueError("invalid user row")
                users[user.id] = user
            self._users = users
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise GatewayError(
                500,
                "user_store_corrupt",
                f"本机身份文件无法读取（{self.path}）：{exc}",
            ) from exc

    def _save(self) -> None:
        rows = [self._users[user_id].__dict__ for user_id in sorted(self._users)]
        atomic_write_json(self.path, {"version": 1, "users": rows})

    def public_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            role_rank = {role: index for index, role in enumerate(ROLE_ORDER)}
            ordered = sorted(
                self._users.values(),
                key=lambda user: (role_rank[user.role], user.created_at, user.name),
            )
            return [user.to_public() for user in ordered]

    def get(self, user_id: Any) -> User:
        if not isinstance(user_id, str) or not user_id:
            raise GatewayError(400, "invalid_user_id", "请选择一个本机账号")
        with self._lock:
            user = self._users.get(user_id)
            if user is None:
                raise GatewayError(404, "account_not_found", "未找到该本机账号，请刷新后重新选择")
            return user

    def register(self, payload: dict[str, Any]) -> User:
        name = _clean_text(payload.get("name"), "name", min_len=2, max_len=_MAX_NAME)
        employee_raw = payload.get("employee_id")
        if not isinstance(employee_raw, str):
            raise GatewayError(400, "invalid_employee_id", "工号必须是字符串")
        employee_id = employee_raw.strip()
        if not _EMPLOYEE_ID_RE.fullmatch(employee_id):
            raise GatewayError(
                400,
                "invalid_employee_id",
                "工号须为 2–24 位字母、数字、短横线或下划线，且以字母或数字开头",
            )
        role = payload.get("role")
        if role not in ROLE_ORDER:
            raise GatewayError(400, "invalid_role", "请选择有效的身份类型")
        department_raw = payload.get("department")
        if department_raw is None or department_raw == "":
            department = None
        elif isinstance(department_raw, str):
            cleaned = " ".join(department_raw.strip().split())
            if len(cleaned) > _MAX_DEPARTMENT:
                raise GatewayError(
                    400,
                    "invalid_department",
                    f"所属实验室/部门不能超过 {_MAX_DEPARTMENT} 个字符",
                )
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
                raise GatewayError(400, "invalid_department", "所属实验室/部门包含控制字符")
            department = cleaned or None
        else:
            raise GatewayError(400, "invalid_department", "所属实验室/部门必须是字符串")
        with self._lock:
            folded = employee_id.casefold()
            if any(user.employee_id.casefold() == folded for user in self._users.values()):
                raise GatewayError(409, "employee_exists", f"工号 {employee_id} 已注册，请直接登录")
            user = User(
                id="u_" + secrets.token_hex(8),
                name=name,
                employee_id=employee_id,
                role=role,  # type: ignore[arg-type]
                department=department,
                created_at=utc_now_iso(),
            )
            self._users[user.id] = user
            try:
                self._save()
            except Exception:
                self._users.pop(user.id, None)
                raise
            return user


class SessionStore:
    """In-memory sessions: a gateway restart asks users to choose identity again."""

    def __init__(self, *, ttl_seconds: int = SESSION_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}

    def create(self, user_id: str) -> Session:
        now = time.time()
        session = Session(
            token=secrets.token_urlsafe(32),
            csrf=secrets.token_urlsafe(24),
            user_id=user_id,
            created_at=now,
            expires_at=now + self.ttl_seconds,
        )
        with self._lock:
            self._prune_locked(now)
            self._sessions[session.token] = session
        return session

    def resolve(self, token: str | None) -> Session | None:
        if not token:
            return None
        now = time.time()
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return None
            if session.expires_at <= now:
                self._sessions.pop(token, None)
                return None
            return session

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self._sessions.pop(token, None)

    def verify_csrf(self, session: Session, candidate: str | None) -> bool:
        return isinstance(candidate, str) and hmac.compare_digest(session.csrf, candidate)

    def _prune_locked(self, now: float) -> None:
        for token in [token for token, session in self._sessions.items() if session.expires_at <= now]:
            self._sessions.pop(token, None)
