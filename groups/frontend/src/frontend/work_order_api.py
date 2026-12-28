"""Gateway adapter for the embedded work-order and maintenance module.

The gateway is the single writer of ``WorkOrderSystem``. Model state and
acquisition history are read through the existing private host RPCs; no
second model/data writer is created and no work-order internals are touched.
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Callable, Mapping
from urllib.parse import unquote

from .http_utils import GatewayError
from .paths import ensure_backend_paths

ensure_backend_paths()

import work_order  # noqa: E402
from work_order import (  # noqa: E402
    ACTIVE_ALERT_STATUSES,
    ACTIVE_WORK_ORDER_STATUSES,
    ALERT_STATUS_LABELS,
    AcquisitionSourceError,
    GRADE_LABELS,
    GRADE_ORDER,
    HEALTH_BAND_LABELS,
    HEALTH_BAND_ORDER,
    PRIORITY_LABELS,
    PRIORITY_ORDER,
    REPAIR_RECORD_KIND_LABELS,
    REPAIR_RECORD_KINDS,
    ROLE_LABELS,
    WORK_ORDER_STATUS_LABELS,
    WORK_ORDER_STATUS_ORDER,
    WorkOrderError,
    WorkOrderSystem,
    permissions_for_role,
    role_has_permission,
)

logger = __import__("logging").getLogger("frontend.work_order_api")

_STATUS_BY_CODE = {
    "invalid_request": 400,
    "invalid_actor": 400,
    "permission_denied": 403,
    "alert_not_found": 404,
    "work_order_not_found": 404,
    "technician_not_found": 404,
    "notification_not_found": 404,
    "device_not_found": 404,
    "not_found": 404,
    "invalid_state_transition": 409,
    "technician_exists": 409,
    "technician_unavailable": 409,
    "conflict": 409,
    "model_state_unavailable": 503,
    "acquisition_source_unavailable": 503,
    "storage_error": 500,
    "corrupt_store": 500,
    "work_order_error": 500,
}

_ALERT_ID = r"(?P<alert_id>[^/]+)"
_WORK_ORDER_ID = r"(?P<work_order_id>[^/]+)"
_TECHNICIAN_ID = r"(?P<employee_id>[^/]+)"
_NOTIFICATION_ID = r"(?P<notification_id>[^/]+)"
_DEVICE_ID = r"(?P<signature>[^/]+)"

_TECHNICIAN_UPDATE_FIELDS = {
    "name",
    "department",
    "skills",
    "on_duty",
    "active",
    "max_open_work_orders",
}


class RpcModelStateSource:
    """Read-only ``list_model_states`` port backed by ``model_host`` /models."""

    def __init__(self, services: Any) -> None:
        self._services = services

    def list_model_states(self) -> dict[str, Any]:
        return self._services.call_host("model", "GET", "/models")

    def describe(self) -> dict[str, Any]:
        return {"kind": "RpcModelStateSource", "source": "model_host GET /models"}


class RpcAcquisitionSource:
    """Public-history-shaped port backed by ``acquisition_host`` /history."""

    def __init__(self, services: Any) -> None:
        self._services = services

    def history(self, *, limit: int = 200) -> dict[str, Any]:
        return self._services.call_host(
            "acquisition", "GET", "/history", params={"limit": limit}
        )


def build_work_order_system(storage_dir: Path, services: Any) -> WorkOrderSystem:
    return WorkOrderSystem(storage_dir, model_source=RpcModelStateSource(services))


def _error(exc: WorkOrderError) -> GatewayError:
    status = _STATUS_BY_CODE.get(exc.code, 500)
    return GatewayError(status, exc.code, exc.message)


def _query_int(query: Mapping[str, str], key: str, default: int) -> int:
    raw = query.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise GatewayError(400, "invalid_request", f"查询参数 {key} 必须是整数") from exc


def _query_bool(query: Mapping[str, str], key: str, default: bool = False) -> bool:
    raw = query.get(key)
    if raw is None or raw == "":
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise GatewayError(400, "invalid_request", f"查询参数 {key} 必须是布尔值")


def _query_text(query: Mapping[str, str], key: str) -> str | None:
    raw = query.get(key)
    return raw if raw not in {None, ""} else None


class WorkOrderAPI:
    """Route the authenticated browser API to public WorkOrderSystem methods."""

    def __init__(
        self,
        service: WorkOrderSystem,
        *,
        acquisition_source: RpcAcquisitionSource,
        audit: Callable[..., None] | None = None,
    ) -> None:
        self.service = service
        self.acquisition_source = acquisition_source
        self._audit = audit

    # ------------------------------------------------------------- lifecycle
    def sync_from_acquisition(self) -> dict[str, Any]:
        return self.service.sync_from_acquisition(self.acquisition_source, limit=200)

    def sync_quiet(self) -> dict[str, Any] | None:
        """Best-effort sync for reads; a stopped acquisition host is not fatal."""

        try:
            return self.sync_from_acquisition()
        except AcquisitionSourceError:
            return None

    def _record_audit(
        self,
        actor: Any,
        action: str,
        *,
        target: str,
        outcome: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if self._audit is None:
            return
        try:
            self._audit(actor, action, target=target, outcome=outcome, detail=detail or {})
        except Exception:  # noqa: BLE001 - audit failure must not corrupt actions
            logger.exception("failed to append work-order audit action=%s", action)

    def _require_permission(self, ctx: Any, permission: str | None) -> None:
        if permission is None:
            return
        if ctx.user is None or not role_has_permission(ctx.user.role, permission):
            raise GatewayError(403, "forbidden", "当前身份无权执行此操作")

    def _read(self, ctx: Any, permission: str | None, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        self._require_permission(ctx, permission)
        return fn()

    def _write(
        self,
        ctx: Any,
        permission: str | None,
        action: str,
        target: str | Callable[[dict[str, Any]], str],
        fn: Callable[[], dict[str, Any]],
        *,
        detail: dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._require_permission(ctx, permission)
        static_target = target if isinstance(target, str) else ""
        try:
            result = fn()
        except WorkOrderError as exc:
            mapped = _error(exc)
            self._record_audit(
                ctx.user,
                action,
                target=static_target,
                outcome="error",
                detail={"code": mapped.code},
            )
            raise mapped from exc
        except GatewayError as exc:
            self._record_audit(
                ctx.user,
                action,
                target=static_target,
                outcome="error",
                detail={"code": exc.code},
            )
            raise
        final_target = target(result) if callable(target) else target
        final_detail = detail(result) if callable(detail) else (detail or {})
        self._record_audit(
            ctx.user,
            action,
            target=final_target,
            outcome="ok",
            detail=final_detail,
        )
        return result

    # --------------------------------------------------------------- routing
    def handle(self, ctx: Any) -> dict[str, Any]:
        """Return the module DTO (FrontendApp adds ``ok: true``)."""

        actor = ctx.user.to_actor() if ctx.user is not None else None
        method = ctx.method
        raw_path = ctx.path.rstrip("/") or "/"
        path = raw_path
        query = ctx.query
        body = ctx.payload if isinstance(ctx.payload, dict) else {}

        try:
            if method == "GET" and path == "/api/work-orders/meta":
                return self._meta(ctx)
            if method == "GET" and path == "/api/work-orders/policy":
                return self.service.get_policy()

            if method == "GET" and path == "/api/work-orders/state":
                self._require_permission(ctx, "state.read")
                self.sync_quiet()
                return self.service.get_current_state(actor)
            if method == "GET" and path == "/api/work-orders/statistics":
                self._require_permission(ctx, "statistics.read")
                self.sync_quiet()
                return self.service.get_statistics(actor)

            match = re.fullmatch(rf"/api/work-orders/devices/{_DEVICE_ID}", path)
            if method == "GET" and match:
                self._require_permission(ctx, "state.read")
                self.sync_quiet()
                return self.service.get_device_state(actor, unquote(match.group("signature")))

            # ------------------------------------------------------ technicians
            if path == "/api/work-orders/technicians":
                if method == "GET":
                    return self._read(
                        ctx, "technicians.read", lambda: self.service.list_technicians(actor)
                    )
                if method == "POST":
                    return self._write(
                        ctx,
                        "technicians.manage",
                        "work_orders.register_technician",
                        str(body.get("employee_id") or ""),
                        lambda: self.service.register_technician(
                            actor,
                            employee_id=body.get("employee_id"),
                            name=body.get("name"),
                            department=body.get("department"),
                            skills=body.get("skills", ()),
                            on_duty=body.get("on_duty", True),
                            max_open_work_orders=body.get("max_open_work_orders", 5),
                        ),
                        detail=lambda result: {
                            "employee_id": result.get("employee_id"),
                            "on_duty": result.get("on_duty"),
                        },
                    )
            match = re.fullmatch(rf"/api/work-orders/technicians/{_TECHNICIAN_ID}", path)
            if method == "PATCH" and match:
                employee_id = unquote(match.group("employee_id"))
                unknown = sorted(set(body) - _TECHNICIAN_UPDATE_FIELDS)
                if unknown:
                    raise GatewayError(
                        400,
                        "invalid_request",
                        "update technician 包含未知字段：" + ", ".join(unknown),
                    )
                kwargs = {key: body[key] for key in _TECHNICIAN_UPDATE_FIELDS if key in body}
                return self._write(
                    ctx,
                    "technicians.manage",
                    "work_orders.update_technician",
                    employee_id,
                    lambda: self.service.update_technician(actor, employee_id, **kwargs),
                    detail={"fields": sorted(kwargs)},
                )

            # ---------------------------------------------------------- alerts
            if method == "GET" and path == "/api/work-orders/alerts":
                self._require_permission(ctx, "alerts.read")
                self.sync_quiet()
                return self.service.list_alerts(
                    actor,
                    status=_query_text(query, "status"),
                    grade=_query_text(query, "grade"),
                    signature=_query_text(query, "signature"),
                    responsible=_query_text(query, "responsible"),
                    active_only=_query_bool(query, "active_only"),
                    limit=_query_int(query, "limit", 100),
                )
            match = re.fullmatch(rf"/api/work-orders/alerts/{_ALERT_ID}", path)
            if method == "GET" and match:
                aid = unquote(match.group("alert_id"))
                return self._read(ctx, "alerts.read", lambda: self.service.get_alert(actor, aid))

            for suffix, permission, action, call in (
                (
                    "ack",
                    "alerts.acknowledge",
                    "work_orders.acknowledge_alert",
                    lambda actor, aid, b: self.service.acknowledge_alert(
                        actor, aid, note=b.get("note")
                    ),
                ),
                (
                    "assign",
                    "alerts.assign",
                    "work_orders.assign_alert",
                    lambda actor, aid, b: self.service.assign_alert(
                        actor, aid, b.get("employee_id")
                    ),
                ),
                (
                    "resolve",
                    "alerts.resolve",
                    "work_orders.resolve_alert",
                    lambda actor, aid, b: self.service.resolve_alert(
                        actor, aid, note=b.get("note")
                    ),
                ),
                (
                    "dismiss",
                    "alerts.dismiss",
                    "work_orders.dismiss_alert",
                    lambda actor, aid, b: self.service.dismiss_alert(
                        actor, aid, reason=b.get("reason")
                    ),
                ),
                (
                    "convert",
                    "work_orders.create",
                    "work_orders.create_from_alert",
                    lambda actor, aid, b: self.service.create_work_order_from_alert(
                        actor,
                        aid,
                        title=b.get("title"),
                        description=b.get("description"),
                        priority=b.get("priority"),
                        assignee_employee_id=b.get("assignee_employee_id"),
                        due_at=b.get("due_at"),
                    ),
                ),
            ):
                match = re.fullmatch(
                    rf"/api/work-orders/alerts/{_ALERT_ID}/{suffix}", path
                )
                if method == "POST" and match:
                    aid = unquote(match.group("alert_id"))
                    return self._write(
                        ctx,
                        permission,
                        action,
                        aid,
                        lambda: call(actor, aid, body),
                        detail=lambda result: (
                            {"work_order_id": result.get("id")}
                            if action == "work_orders.create_from_alert"
                            else {}
                        ),
                    )

            # ----------------------------------------------------- notifications
            if method == "GET" and path == "/api/work-orders/notifications":
                self._require_permission(ctx, "notifications.read")
                self.sync_quiet()
                return self.service.list_notifications(
                    actor,
                    unread_only=_query_bool(query, "unread_only"),
                    limit=_query_int(query, "limit", 50),
                )
            if method == "POST" and path == "/api/work-orders/notifications/read-all":
                return self._write(
                    ctx,
                    "notifications.read",
                    "work_orders.notifications.read_all",
                    "all",
                    lambda: self.service.mark_all_notifications_read(actor),
                )
            match = re.fullmatch(
                rf"/api/work-orders/notifications/{_NOTIFICATION_ID}/read", path
            )
            if method == "POST" and match:
                nid = unquote(match.group("notification_id"))
                return self._write(
                    ctx,
                    "notifications.read",
                    "work_orders.notification.read",
                    nid,
                    lambda: self.service.mark_notification_read(actor, nid),
                )

            # ------------------------------------------------------- work orders
            if path == "/api/work-orders":
                if method == "GET":
                    self._require_permission(ctx, "work_orders.read")
                    self.sync_quiet()
                    return self.service.list_work_orders(
                        actor,
                        status=_query_text(query, "status"),
                        signature=_query_text(query, "signature"),
                        assignee=_query_text(query, "assignee"),
                        priority=_query_text(query, "priority"),
                        active_only=_query_bool(query, "active_only"),
                        limit=_query_int(query, "limit", 100),
                    )
                if method == "POST":
                    signature = str(body.get("signature") or "")
                    return self._write(
                        ctx,
                        "work_orders.create",
                        "work_orders.create",
                        lambda result: str(result.get("id") or signature),
                        lambda: self.service.create_work_order(
                            actor,
                            signature=body.get("signature"),
                            title=body.get("title"),
                            description=body.get("description"),
                            priority=body.get("priority", "medium"),
                            assignee_employee_id=body.get("assignee_employee_id"),
                            due_at=body.get("due_at"),
                        ),
                        detail={
                            "signature": signature,
                            "priority": body.get("priority", "medium"),
                        },
                    )

            for suffix, permission, action, call in (
                (
                    "assign",
                    "work_orders.assign",
                    "work_orders.assign",
                    lambda actor, wid, b: self.service.assign_work_order(
                        actor, wid, b.get("employee_id")
                    ),
                ),
                (
                    "claim",
                    "work_orders.claim",
                    "work_orders.claim",
                    lambda actor, wid, b: self.service.claim_work_order(actor, wid),
                ),
                (
                    "accept",
                    "work_orders.accept",
                    "work_orders.accept",
                    lambda actor, wid, b: self.service.accept_work_order(actor, wid),
                ),
                (
                    "records",
                    "work_orders.record",
                    "work_orders.add_record",
                    lambda actor, wid, b: self.service.add_repair_record(
                        actor,
                        wid,
                        content=b.get("content"),
                        kind=b.get("kind", "note"),
                        parts=b.get("parts"),
                    ),
                ),
                (
                    "complete",
                    "work_orders.complete",
                    "work_orders.complete",
                    lambda actor, wid, b: self.service.complete_work_order(
                        actor, wid, resolution_summary=b.get("resolution_summary")
                    ),
                ),
                (
                    "reopen",
                    "work_orders.reopen",
                    "work_orders.reopen",
                    lambda actor, wid, b: self.service.reopen_work_order(
                        actor, wid, reason=b.get("reason")
                    ),
                ),
                (
                    "verify",
                    "work_orders.verify",
                    "work_orders.verify",
                    lambda actor, wid, b: self.service.verify_work_order(
                        actor, wid, note=b.get("note")
                    ),
                ),
                (
                    "cancel",
                    "work_orders.cancel",
                    "work_orders.cancel",
                    lambda actor, wid, b: self.service.cancel_work_order(
                        actor, wid, reason=b.get("reason")
                    ),
                ),
            ):
                match = re.fullmatch(
                    rf"/api/work-orders/{_WORK_ORDER_ID}/{suffix}", path
                )
                if method == "POST" and match:
                    wid = unquote(match.group("work_order_id"))
                    return self._write(
                        ctx,
                        permission,
                        action,
                        wid,
                        lambda: call(actor, wid, body),
                        detail=(
                            {"kind": body.get("kind", "note")} if suffix == "records" else {}
                        ),
                    )

            match = re.fullmatch(rf"/api/work-orders/{_WORK_ORDER_ID}", path)
            if method == "GET" and match:
                wid = unquote(match.group("work_order_id"))
                return self._read(
                    ctx, "work_orders.read", lambda: self.service.get_work_order(actor, wid)
                )

            raise GatewayError(404, "not_found", "接口不存在")
        except WorkOrderError as exc:
            raise _error(exc) from exc

    # ------------------------------------------------------------------ meta
    def _meta(self, ctx: Any) -> dict[str, Any]:
        role = ctx.user.role
        return {
            "module": "work_order",
            "version": work_order.__version__,
            "permissions": list(permissions_for_role(role)),
            "labels": {
                "grades": dict(GRADE_LABELS),
                "alert_statuses": dict(ALERT_STATUS_LABELS),
                "priorities": dict(PRIORITY_LABELS),
                "work_order_statuses": dict(WORK_ORDER_STATUS_LABELS),
                "health_bands": dict(HEALTH_BAND_LABELS),
                "repair_kinds": dict(REPAIR_RECORD_KIND_LABELS),
                "roles": dict(ROLE_LABELS),
            },
            "orders": {
                "grades": list(GRADE_ORDER),
                "priorities": list(PRIORITY_ORDER),
                "work_order_statuses": list(WORK_ORDER_STATUS_ORDER),
                "health_bands": list(HEALTH_BAND_ORDER),
                "repair_kinds": list(REPAIR_RECORD_KINDS),
                "alert_statuses": list(ALERT_STATUS_LABELS.keys()),
                "active_alert_statuses": sorted(ACTIVE_ALERT_STATUSES),
                "active_work_order_statuses": sorted(ACTIVE_WORK_ORDER_STATUSES),
            },
        }
