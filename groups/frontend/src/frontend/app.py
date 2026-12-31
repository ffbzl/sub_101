"""Local gateway HTTP application and role-checked JSON API."""

from __future__ import annotations

from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
import json
import logging
import math
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from . import APP_ID, __version__
from .audit import AuditLog
from .auth import Session, SessionStore, User, UserStore
from .http_utils import GatewayError
from .roles import ROLE_ORDER, has_permission, permissions_for, role_public
from .runtime import utc_now_iso
from .service_manager import ServiceManager, ServiceManagerError
from .work_order_api import (
    AcquisitionSourceError,
    RpcAcquisitionSource,
    WorkOrderAPI,
    build_work_order_system,
)

logger = logging.getLogger("frontend.app")
COOKIE_NAME = "lab_session"
COOKIE_MAX_AGE = 12 * 60 * 60


def _snake_case(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


@dataclass
class RequestContext:
    method: str
    path: str
    query: dict[str, str]
    payload: dict[str, Any]
    headers: Mapping[str, str]
    user: User | None = None
    session: Session | None = None
    response_headers: list[tuple[str, str]] = field(default_factory=list)


class FrontendApp:
    def __init__(
        self,
        data_dir: Path,
        *,
        services: ServiceManager | None = None,
        start_services: bool = True,
        gateway_info: dict[str, Any] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.users = UserStore(self.data_dir / "users.json")
        self.sessions = SessionStore(ttl_seconds=COOKIE_MAX_AGE)
        self.audit = AuditLog(self.data_dir / "audit.jsonl")
        self.services = services if services is not None else ServiceManager(
            self.data_dir, start_on_boot=start_services
        )
        self.gateway_info: dict[str, Any] = gateway_info or {}
        self._shutdown_callback: Callable[[], None] | None = None
        self._profiles_cache: list[dict[str, Any]] | None = None
        self._profiles_lock = threading.Lock()
        self.acquisition_source = RpcAcquisitionSource(self.services)
        self.work_order_system = build_work_order_system(
            self.data_dir / "work_order", self.services
        )
        self.work_orders = WorkOrderAPI(
            self.work_order_system,
            acquisition_source=self.acquisition_source,
            audit=self._audit,
            alert_links_path=self.data_dir / "alert_feedback_links.json",
        )
        self._sync_stop = threading.Event()
        self._sync_thread: threading.Thread | None = None
        if start_services:
            self._sync_thread = threading.Thread(
                target=self._work_order_sync_loop,
                name="frontend-work-order-sync",
                daemon=True,
            )
            self._sync_thread.start()
        self._routes: dict[tuple[str, str], tuple[Callable[[RequestContext], dict[str, Any]], bool, str | None]] = {
            ("GET", "/api/health"): (self._health, False, None),
            ("GET", "/api/auth/options"): (self._auth_options, False, None),
            ("POST", "/api/auth/register"): (self._auth_register, False, None),
            ("POST", "/api/auth/login"): (self._auth_login, False, None),
            ("POST", "/api/auth/logout"): (self._auth_logout, True, None),
            ("GET", "/api/auth/session"): (self._auth_session, False, None),
            ("GET", "/api/auth/me"): (self._auth_me, True, None),
            ("GET", "/api/models"): (self._models, True, "models.read"),
            ("GET", "/api/models/detail"): (self._model_detail, True, "models.read"),
            ("POST", "/api/models/promote"): (self._model_promote, True, "models.promote"),
            ("POST", "/api/models/readapt"): (self._model_readapt, True, "models.readapt"),
            ("POST", "/api/models/fallback"): (self._model_fallback, True, "models.fallback"),
            ("POST", "/api/models/training-errors"): (
                self._model_training_anomaly,
                True,
                "models.training_anomaly",
            ),
            ("POST", "/api/models/fine-tune"): (
                self._model_fine_tune,
                True,
                "models.fine_tune",
            ),
            ("GET", "/api/acquisition/status"): (
                self._acquisition_status,
                True,
                "acquisition.read",
            ),
            ("GET", "/api/acquisition/history"): (
                self._acquisition_history,
                True,
                "acquisition.read",
            ),
            ("GET", "/api/profiles"): (self._profiles, True, "acquisition.read"),
            ("POST", "/api/acquisition/start"): (
                self._acquisition_start,
                True,
                "acquisition.control",
            ),
            ("POST", "/api/acquisition/stop"): (
                self._acquisition_stop,
                True,
                "acquisition.control",
            ),
            ("POST", "/api/acquisition/inject"): (
                self._acquisition_inject,
                True,
                "acquisition.control",
            ),
            ("POST", "/api/acquisition/interval"): (
                self._acquisition_interval,
                True,
                "acquisition.control",
            ),
            ("POST", "/api/acquisition/pause"): (
                self._acquisition_pause,
                True,
                "acquisition.control",
            ),
            ("POST", "/api/acquisition/resume"): (
                self._acquisition_resume,
                True,
                "acquisition.control",
            ),
            ("GET", "/api/system/processes"): (self._system_processes, True, "system.read"),
            ("POST", "/api/system/start"): (self._system_start, True, "system.manage"),
            ("POST", "/api/system/stop"): (self._system_stop, True, "system.manage"),
            ("POST", "/api/system/shutdown"): (self._system_shutdown, True, "system.shutdown"),
            ("GET", "/api/audit"): (self._audit_list, True, "audit.read"),
        }

    # ------------------------------------------------------------- dispatch
    def _work_order_sync_loop(self) -> None:
        last_error_log = 0.0
        while not self._sync_stop.is_set():
            try:
                self.work_orders.sync_from_acquisition()
            except AcquisitionSourceError:
                pass
            except Exception as exc:  # noqa: BLE001 - background sync must keep running
                now = time.monotonic()
                if now - last_error_log > 10.0:
                    logger.warning("work-order background sync failed: %s", exc)
                    last_error_log = now
            self._sync_stop.wait(1.0)

    def close(self) -> None:
        self._sync_stop.set()
        thread = self._sync_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    def set_shutdown_callback(self, callback: Callable[[], None]) -> None:
        self._shutdown_callback = callback

    @staticmethod
    def _session_token(cookie_header: str | None) -> str | None:
        if not cookie_header:
            return None
        try:
            jar = SimpleCookie()
            jar.load(cookie_header)
            morsel = jar.get(COOKIE_NAME)
            return morsel.value if morsel is not None else None
        except CookieError:
            return None

    def dispatch(
        self,
        method: str,
        path: str,
        query: dict[str, str],
        payload: dict[str, Any],
        headers: Mapping[str, str],
    ) -> tuple[int, dict[str, Any], list[tuple[str, str]]]:
        route = self._routes.get((method, path))
        if route is None and (
            path == "/api/work-orders" or path.startswith("/api/work-orders/")
        ):
            route = (self._work_order_entry, True, None)
        if route is None:
            raise GatewayError(404, "not_found", "接口不存在")
        handler, requires_auth, permission = route
        session = self.sessions.resolve(self._session_token(headers.get("Cookie")))
        user: User | None = None
        if session is not None:
            try:
                user = self.users.get(session.user_id)
            except GatewayError:
                self.sessions.revoke(session.token)
                session = None
        if requires_auth and (user is None or session is None):
            raise GatewayError(401, "unauthorized", "登录已失效，请重新选择本机身份")
        context = RequestContext(
            method=method,
            path=path,
            query=query,
            payload=payload,
            headers=headers,
            user=user,
            session=session,
        )
        if requires_auth and method in {"POST", "PATCH", "DELETE"}:
            supplied_csrf = headers.get("X-CSRF-Token")
            if session is None or not self.sessions.verify_csrf(session, supplied_csrf):
                raise GatewayError(403, "csrf_invalid", "请求校验失败，请刷新页面后重试")
        if permission is not None:
            if user is None or not has_permission(user.role, permission):
                raise GatewayError(403, "forbidden", "当前身份无权执行此操作")
        result = handler(context)
        return 200, {"ok": True, **(result or {})}, context.response_headers

    def _work_order_entry(self, ctx: RequestContext) -> dict[str, Any]:
        return self.work_orders.handle(ctx)

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _require_text(payload: Mapping[str, Any], key: str, label: str) -> str:
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            raise GatewayError(400, "invalid_" + key, f"{label}不能为空")
        return value

    @staticmethod
    def _cookie(value: str, *, max_age: int) -> str:
        return f"{COOKIE_NAME}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict"

    def _issue_session(self, user: User) -> Session:
        return self.sessions.create(user.id)

    def _session_payload(self, user: User, session: Session) -> dict[str, Any]:
        return {
            "user": user.to_public(),
            "csrf": session.csrf,
            "permissions": list(permissions_for(user.role)),
        }

    def _audit(
        self,
        actor: User | dict[str, Any] | None,
        action: str,
        *,
        target: str = "",
        outcome: str = "ok",
        detail: dict[str, Any] | None = None,
    ) -> None:
        actor_dict = actor.to_actor() if isinstance(actor, User) else actor
        try:
            self.audit.append(actor_dict, action, target=target, outcome=outcome, detail=detail)
        except Exception:  # noqa: BLE001 - audit failure must not corrupt successful operations
            logger.exception("failed to append audit entry action=%s", action)

    def _call_host(
        self,
        name: str,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        try:
            return self.services.call_host(
                name,
                method,
                path,
                payload=payload,
                params=params,
                timeout=timeout,
            )
        except GatewayError:
            raise
        except Exception as exc:  # HostCallError / ServiceManagerError
            status = getattr(exc, "status_code", None)
            error_type = getattr(exc, "error_type", None) or type(exc).__name__
            message = getattr(exc, "message", None) or str(exc)
            if error_type == "ServiceUnavailable" or status is None:
                label = "模型模块进程" if name == "model" else "数据获取进程"
                raise GatewayError(
                    503,
                    "service_unavailable",
                    f"{label}当前不可用：{message}",
                ) from exc
            safe_status = status if isinstance(status, int) and 400 <= status <= 599 else 502
            code = "no_artifacts" if error_type == "NoArtifactsError" else _snake_case(error_type)
            raise GatewayError(safe_status, code, message) from exc

    # ---------------------------------------------------------------- auth
    def _health(self, ctx: RequestContext) -> dict[str, Any]:
        return {
            "app": APP_ID,
            "version": __version__,
            "time": utc_now_iso(),
            "service": "frontend_gateway",
        }

    def _auth_options(self, ctx: RequestContext) -> dict[str, Any]:
        return {
            "roles": [role_public(role) for role in ROLE_ORDER],
            "accounts": self.users.public_accounts(),
            "password_enabled": False,
        }

    def _auth_register(self, ctx: RequestContext) -> dict[str, Any]:
        user = self.users.register(ctx.payload)
        session = self._issue_session(user)
        ctx.response_headers.append(("Set-Cookie", self._cookie(session.token, max_age=COOKIE_MAX_AGE)))
        self._audit(
            user,
            "auth.register",
            target=user.employee_id,
            detail={"role": user.role},
        )
        return self._session_payload(user, session)

    def _auth_login(self, ctx: RequestContext) -> dict[str, Any]:
        user = self.users.get(ctx.payload.get("user_id"))
        session = self._issue_session(user)
        ctx.response_headers.append(("Set-Cookie", self._cookie(session.token, max_age=COOKIE_MAX_AGE)))
        self._audit(user, "auth.login", target=user.employee_id, detail={"role": user.role})
        return self._session_payload(user, session)

    def _auth_me(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None and ctx.session is not None
        return {
            "user": ctx.user.to_public(),
            "csrf": ctx.session.csrf,
            "permissions": list(permissions_for(ctx.user.role)),
        }

    def _auth_session(self, ctx: RequestContext) -> dict[str, Any]:
        if ctx.user is None or ctx.session is None:
            return {"authenticated": False}
        return {"authenticated": True, **self._session_payload(ctx.user, ctx.session)}

    def _auth_logout(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None and ctx.session is not None
        raw_targets = ctx.payload.get("close") or []
        if not isinstance(raw_targets, list) or any(
            item not in {"model", "acquisition"} for item in raw_targets
        ):
            raise GatewayError(400, "invalid_close_targets", "close 只能包含 model 与/或 acquisition")
        targets: list[str] = []
        for item in raw_targets:
            if item not in targets:
                targets.append(item)
        actor = ctx.user
        processes: list[dict[str, Any]] = []
        closed: list[str] = []
        if targets:
            processes = self.services.stop_targets(targets)
            closed = targets
        # Revoke only after optionally stopping hosts. This keeps concurrent
        # read-only page polls authenticated while a slow process shutdown is
        # in flight; the browser clears the cookie as soon as this responds.
        self.sessions.revoke(ctx.session.token)
        ctx.response_headers.append(("Set-Cookie", self._cookie("", max_age=0)))
        self._audit(actor, "auth.logout", target=actor.employee_id, detail={"closed": closed})
        return {
            "closed": closed,
            "processes": self._processes_for_user(processes, actor),
        }

    # -------------------------------------------------------------- models
    def _models(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        requested = ctx.query.get("status", "all")
        if requested not in {"all", "active", "training"}:
            raise GatewayError(400, "invalid_status", "status 只能是 all、active 或 training")
        if not has_permission(ctx.user.role, "models.training.read"):
            if requested == "training":
                raise GatewayError(403, "forbidden", "当前身份不能查看训练中模型")
            effective = "active"
        else:
            effective = requested
        response = self._call_host(
            "model", "GET", "/models", params={"status": None if effective == "all" else effective}
        )
        return {"models": response.get("models", [])}

    def _model_detail(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        signature = self._require_text(ctx.query, "signature", "设备签名")
        response = self._call_host("model", "GET", "/model", params={"signature": signature})
        model = response.get("model")
        if not has_permission(ctx.user.role, "models.training.read"):
            if not isinstance(model, dict) or model.get("status") != "active":
                raise GatewayError(403, "forbidden", "当前身份不能查看训练中模型")
        return {"model": model, "artifacts": response.get("artifacts", [])}

    def _model_promote(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        signature = self._require_text(ctx.payload, "signature", "设备签名")
        action = "models.promote"
        try:
            result = self._call_host(
                "model", "POST", "/promote", payload={"signature": signature}, timeout=180.0
            )
        except GatewayError as exc:
            self._audit(ctx.user, action, target=signature, outcome="error", detail={"code": exc.code})
            raise
        activation = result.get("activation", {})
        self._audit(ctx.user, action, target=signature, detail={"version": activation.get("version")})
        return {"activation": activation}

    def _model_readapt(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        signature = self._require_text(ctx.payload, "signature", "设备签名")
        forwarded: dict[str, Any] = {"signature": signature}
        if "contamination" in ctx.payload and ctx.payload["contamination"] is not None:
            value = ctx.payload["contamination"]
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise GatewayError(400, "invalid_contamination", "污染率必须是 (0, 0.5] 内的有限数值")
            forwarded["contamination"] = float(value)
        action = "models.readapt"
        try:
            result = self._call_host(
                "model", "POST", "/readapt", payload=forwarded, timeout=120.0
            )
        except GatewayError as exc:
            self._audit(ctx.user, action, target=signature, outcome="error", detail={"code": exc.code})
            raise
        activation = result.get("activation", {})
        self._audit(
            ctx.user,
            action,
            target=signature,
            detail={"version": activation.get("version"), "contamination": activation.get("contamination")},
        )
        return {"activation": activation}

    def _model_fallback(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        signature = self._require_text(ctx.payload, "signature", "设备签名")
        version = ctx.payload.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise GatewayError(400, "invalid_version", "版本号必须为正整数")
        action = "models.fallback"
        try:
            result = self._call_host(
                "model",
                "POST",
                "/fallback",
                payload={"signature": signature, "version": version},
                timeout=60.0,
            )
        except GatewayError as exc:
            self._audit(ctx.user, action, target=signature, outcome="error", detail={"code": exc.code})
            raise
        activation = result.get("activation", {})
        self._audit(
            ctx.user,
            action,
            target=signature,
            detail={
                "requested_version": version,
                "version": activation.get("version"),
            },
        )
        return {"activation": activation}

    @staticmethod
    def _sample_selector(payload: Mapping[str, Any]) -> dict[str, Any]:
        selector: dict[str, Any] = {}
        if payload.get("sample_id") is not None:
            selector["sample_id"] = payload["sample_id"]
        if payload.get("features") is not None:
            selector["features"] = payload["features"]
        if not selector:
            raise GatewayError(
                400,
                "feedback_request_error",
                "请求需要提供 sample_id 或 features 之一",
            )
        return selector

    def _model_training_anomaly(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        signature = self._require_text(ctx.payload, "signature", "设备签名")
        # 训练期报错是模型级声明，不接收/不转发任何具体样本选择器。
        # 旧客户端即使附带 sample_id/features 也不会被带进模型层或改写训练数据。
        action = "models.training_anomaly"
        try:
            response = self._call_host(
                "model",
                "POST",
                "/rpc/declare-training-error",
                payload={"signature": signature},
                timeout=60.0,
            )
        except GatewayError as exc:
            self._audit(
                ctx.user,
                action,
                target=signature,
                outcome="error",
                detail={"code": exc.code},
            )
            raise
        result = response.get("result", {})
        self._audit(
            ctx.user,
            action,
            target=signature,
            detail={
                "reported": result.get("reported"),
                "newly_reported": result.get("newly_reported"),
                "fit_mode": result.get("fit_mode"),
                "training_anomaly_count": result.get("training_anomaly_count"),
            },
        )
        return {"result": result}

    def _model_fine_tune(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        signature = self._require_text(ctx.payload, "signature", "设备签名")
        selector = self._sample_selector(ctx.payload)
        feedback_type = ctx.payload.get("feedback_type")
        if not isinstance(feedback_type, str) or not feedback_type.strip():
            raise GatewayError(
                400,
                "invalid_feedback_type_error",
                "feedback_type 必须是 false_positive 或 false_negative",
            )
        action = "models.fine_tune"
        try:
            response = self._call_host(
                "model",
                "POST",
                "/rpc/fine-tune",
                payload={
                    "signature": signature,
                    "feedback_type": feedback_type,
                    **selector,
                },
                timeout=120.0,
            )
        except GatewayError as exc:
            self._audit(
                ctx.user,
                action,
                target=signature,
                outcome="error",
                detail={"code": exc.code, "feedback_type": feedback_type},
            )
            raise
        result = response.get("result", {})
        self._audit(
            ctx.user,
            action,
            target=signature,
            detail={
                "feedback_type": result.get("feedback_type"),
                "version": result.get("version"),
                "applied": result.get("applied"),
                "feedback_count": result.get("feedback_count"),
            },
        )
        return {"result": result}

    # --------------------------------------------------------- acquisition
    def _acquisition_status(self, ctx: RequestContext) -> dict[str, Any]:
        response = self._call_host("acquisition", "GET", "/status", timeout=10.0)
        return {"status": response.get("status", {})}

    def _acquisition_history(self, ctx: RequestContext) -> dict[str, Any]:
        raw_limit = ctx.query.get("limit", "50")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError) as exc:
            raise GatewayError(400, "invalid_limit", "limit 必须是整数") from exc
        if limit < 1 or limit > 200:
            raise GatewayError(400, "invalid_limit", "limit 必须在 1–200 之间")
        response = self._call_host(
            "acquisition", "GET", "/history", params={"limit": limit}, timeout=10.0
        )
        return {"events": response.get("events", []), "size": response.get("size", 0)}

    def _profiles(self, ctx: RequestContext) -> dict[str, Any]:
        with self._profiles_lock:
            cached = self._profiles_cache
        if cached is not None:
            return {"profiles": cached}
        response = self._call_host("acquisition", "GET", "/profiles", timeout=60.0)
        profiles = response.get("profiles", [])
        if isinstance(profiles, list) and profiles:
            with self._profiles_lock:
                self._profiles_cache = profiles
        return {"profiles": profiles}

    def _acquisition_start(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        profile_id = self._require_text(ctx.payload, "profile_id", "数据配置")
        signature = ctx.payload.get("signature")
        forwarded: dict[str, Any] = {"profile_id": profile_id}
        if signature is not None:
            if not isinstance(signature, str):
                raise GatewayError(400, "invalid_signature", "设备签名必须是字符串")
            if not signature.strip():
                raise GatewayError(400, "invalid_signature", "设备签名不能为空")
            forwarded["signature"] = signature
        action = "acquisition.start_device"
        try:
            result = self._call_host(
                "acquisition", "POST", "/devices", payload=forwarded, timeout=60.0
            )
        except GatewayError as exc:
            self._audit(ctx.user, action, target=profile_id, outcome="error", detail={"code": exc.code})
            raise
        event = result.get("event", {})
        self._audit(
            ctx.user,
            action,
            target=str(event.get("signature", signature or profile_id)),
            detail={"profile_id": profile_id, "event_id": event.get("event_id")},
        )
        return {"event": event}

    def _acquisition_stop(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        stream_id = self._require_text(ctx.payload, "stream_id", "输入流")
        action = "acquisition.stop_device"
        try:
            result = self._call_host(
                "acquisition", "POST", "/devices/stop", payload={"stream_id": stream_id}
            )
        except GatewayError as exc:
            self._audit(ctx.user, action, target=stream_id, outcome="error", detail={"code": exc.code})
            raise
        self._audit(ctx.user, action, target=stream_id)
        return dict(result)

    def _acquisition_inject(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        forwarded: dict[str, Any] = {}
        for key in ("stream_id", "signature"):
            value = ctx.payload.get(key)
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise GatewayError(400, "invalid_" + key, f"{key} 必须是非空字符串")
                forwarded[key] = value
        action = "acquisition.inject_anomaly"
        # "立刻注入一次" means exactly one candidate per request.  Labeled
        # datasets inject one existing anomaly window; unlabeled datasets use
        # the data-acquisition random generator.  The gateway never retries
        # until the model happens to judge the candidate anomalous.
        try:
            result = self._call_host(
                "acquisition",
                "POST",
                "/inject-anomaly",
                payload=forwarded,
                timeout=60.0,
            )
        except GatewayError as exc:
            self._audit(
                ctx.user,
                action,
                target="target",
                outcome="error",
                detail={"code": exc.code, "attempts": 0},
            )
            raise
        candidate = result.get("event", {})
        event = candidate if isinstance(candidate, dict) else {}
        event_id = event.get("event_id")
        event_ids = (
            [event_id]
            if isinstance(event_id, int) and not isinstance(event_id, bool)
            else []
        )
        effective, reason = self._injection_outcome(event)
        self._audit(
            ctx.user,
            action,
            target=str(event.get("signature", "")),
            detail={
                "stream_id": event.get("stream_id"),
                "event_id": event.get("event_id"),
                "attempts": 1,
                "event_ids": event_ids,
                "effective": effective,
                "reason": reason,
            },
        )
        try:
            self.work_orders.sync_quiet()
        except Exception:  # noqa: BLE001 - the injection already succeeded
            logger.exception("immediate work-order sync after anomaly injection failed")
        return {
            "event": event,
            "attempts": 1,
            "event_ids": event_ids,
            "effective": effective,
            "reason": reason,
        }

    @staticmethod
    def _injection_outcome(event: Mapping[str, Any]) -> tuple[bool, str]:
        if not event.get("ok") or event.get("outcome_kind") == "error":
            return False, "model_error"
        if event.get("outcome_kind") == "training":
            return False, "training"
        if event.get("outcome_kind") == "prediction":
            outcome = event.get("outcome")
            predictions = (
                outcome.get("predictions") if isinstance(outcome, Mapping) else None
            )
            if isinstance(predictions, list) and any(
                isinstance(item, Mapping) and item.get("is_anomaly") is True
                for item in predictions
            ):
                return True, "anomaly_detected"
            return False, "model_judged_normal"
        return False, "unclassified"

    def _acquisition_interval(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        if "seconds" not in ctx.payload:
            raise GatewayError(400, "invalid_interval", "缺少输入间隔 seconds")
        seconds = ctx.payload["seconds"]
        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
            or not math.isfinite(float(seconds))
        ):
            raise GatewayError(400, "invalid_interval", "输入间隔必须是有限数值")
        action = "acquisition.set_interval"
        try:
            result = self._call_host(
                "acquisition", "POST", "/interval", payload={"seconds": seconds}
            )
        except GatewayError as exc:
            self._audit(ctx.user, action, target="interval", outcome="error", detail={"code": exc.code})
            raise
        self._audit(
            ctx.user,
            action,
            target="interval",
            detail={"interval_seconds": result.get("interval_seconds")},
        )
        return dict(result)

    def _acquisition_pause(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        try:
            result = self._call_host("acquisition", "POST", "/pause", payload={})
        except GatewayError as exc:
            self._audit(ctx.user, "acquisition.pause", outcome="error", detail={"code": exc.code})
            raise
        self._audit(ctx.user, "acquisition.pause")
        return {"paused": bool(result.get("paused", True))}

    def _acquisition_resume(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        try:
            result = self._call_host("acquisition", "POST", "/resume", payload={})
        except GatewayError as exc:
            self._audit(ctx.user, "acquisition.resume", outcome="error", detail={"code": exc.code})
            raise
        self._audit(ctx.user, "acquisition.resume")
        return {
            "paused": bool(result.get("paused", False)),
            "interval_seconds": result.get("interval_seconds"),
        }

    # -------------------------------------------------------------- system
    def _processes_for_user(
        self, processes: list[dict[str, Any]], user: User | None
    ) -> list[dict[str, Any]]:
        can_manage = user is not None and has_permission(user.role, "system.manage")
        if can_manage:
            return processes
        return [
            {
                "name": item.get("name"),
                "label": item.get("label"),
                "module": item.get("module"),
                "state": item.get("state"),
                "pid": item.get("pid"),
                "version": item.get("version"),
                "started_at": item.get("started_at"),
            }
            for item in processes
        ]

    def _system_state(self, ctx: RequestContext) -> dict[str, Any]:
        processes = self.services.snapshot()
        runtime = self.services.describe_runtime()
        return {
            "processes": self._processes_for_user(processes, ctx.user),
            "runtime": runtime,
            "gateway": {
                "app": APP_ID,
                "version": __version__,
                "pid": os.getpid(),
                "started_at": self.gateway_info.get("started_at"),
                "url": self.gateway_info.get("url"),
            },
        }

    def _system_processes(self, ctx: RequestContext) -> dict[str, Any]:
        return self._system_state(ctx)

    @staticmethod
    def _targets_from_payload(payload: Mapping[str, Any], *, default_all: bool = True) -> list[str]:
        if "targets" not in payload or payload["targets"] is None:
            return ["model", "acquisition"] if default_all else []
        targets = payload["targets"]
        if not isinstance(targets, list) or any(
            item not in {"model", "acquisition"} for item in targets
        ):
            raise GatewayError(
                400, "invalid_targets", "targets 只能包含 model 与/或 acquisition"
            )
        unique: list[str] = []
        for item in targets:
            if item not in unique:
                unique.append(item)
        return unique

    def _system_start(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        targets = self._targets_from_payload(ctx.payload)
        try:
            self.services.start_targets(targets)
        except ServiceManagerError as exc:
            raise GatewayError(400, "invalid_targets", str(exc)) from exc
        state = self._system_state(ctx)
        self._audit(ctx.user, "system.start", target=",".join(targets), detail={"targets": targets})
        return state

    def _system_stop(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        targets = self._targets_from_payload(ctx.payload)
        try:
            self.services.stop_targets(targets)
        except ServiceManagerError as exc:
            raise GatewayError(400, "invalid_targets", str(exc)) from exc
        state = self._system_state(ctx)
        self._audit(ctx.user, "system.stop", target=",".join(targets), detail={"targets": targets})
        return state

    def _system_shutdown(self, ctx: RequestContext) -> dict[str, Any]:
        assert ctx.user is not None
        self._audit(ctx.user, "system.shutdown", target="gateway")

        def _stop_later() -> None:
            time.sleep(0.12)
            if self._shutdown_callback is not None:
                try:
                    self._shutdown_callback()
                except Exception:  # noqa: BLE001
                    logger.exception("gateway shutdown callback failed")

        threading.Thread(target=_stop_later, name="frontend-gateway-shutdown", daemon=True).start()
        return {"stopping": True, "pid": os.getpid()}

    def _audit_list(self, ctx: RequestContext) -> dict[str, Any]:
        try:
            limit = int(ctx.query.get("limit", "30"))
        except (TypeError, ValueError) as exc:
            raise GatewayError(400, "invalid_limit", "limit 必须是整数") from exc
        if limit < 1 or limit > 200:
            raise GatewayError(400, "invalid_limit", "limit 必须在 1–200 之间")
        return {"entries": self.audit.tail(limit)}
