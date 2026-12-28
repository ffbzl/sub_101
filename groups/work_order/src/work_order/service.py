"""Embeddable work-order, alert and maintenance service.

The service is deliberately transport-agnostic: the frontend gateway owns
authentication, sessions, CSRF and HTTP routing, and passes an authenticated
``Actor`` snapshot into each method. All returned structures are JSON-safe.
Runtime data is persisted as one atomic JSON document in ``storage_dir``.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Callable, Mapping, Sequence

from .entities import (
    ACTIVE_ALERT_STATUSES,
    ACTIVE_WORK_ORDER_STATUSES,
    ADMIN_ROLES,
    ALERT_STATUS_LABELS,
    AlertStatus,
    GRADE_LABELS,
    GRADE_RANK,
    HEALTH_BAND_LABELS,
    HEALTH_BAND_SORT,
    PRIORITY_LABELS,
    REPAIR_RECORD_KIND_LABELS,
    REPAIR_RECORD_KINDS,
    ROLE_MAINTENANCE,
    TERMINAL_WORK_ORDER_STATUSES,
    WORK_ORDER_STATUS_LABELS,
    Actor,
)
from .errors import (
    AcquisitionSourceError,
    AlertNotFoundError,
    CorruptStoreError,
    DeviceNotFoundError,
    InvalidRequestError,
    InvalidStateTransitionError,
    ModelStateUnavailableError,
    NotificationNotFoundError,
    PermissionDeniedError,
    StorageError,
    TechnicianExistsError,
    TechnicianNotFoundError,
    TechnicianUnavailableError,
    WorkOrderError,
    WorkOrderNotFoundError,
)
from .model_state import (
    ModelStateSource,
    model_state_unregistered,
    normalize_model_state,
)
from .permissions import role_has_permission
from .policy import (
    DEFAULT_POLICY,
    MaintenancePolicy,
    compute_health_score,
    grade_observation,
    health_band_for,
    observation_severity,
)
from .validation import (
    MAX_DESCRIPTION_LENGTH,
    MAX_NOTE_LENGTH,
    MAX_PARTS,
    MAX_PART_NAME_LENGTH,
    MAX_PART_UNIT_LENGTH,
    MAX_RECORD_CONTENT_LENGTH,
    MAX_RESOLUTION_LENGTH,
    MAX_TITLE_LENGTH,
    clean_department as _clean_department,
    clean_multiline,
    clean_single_line,
    clean_skills as _clean_skills,
    enum_value as _clean_enum,
    format_datetime,
    parse_iso_datetime,
    require_bool as _clean_bool,
    require_employee_id as _clean_employee,
    require_finite_number,
    require_int as _clean_int,
    require_positive_int,
    require_positive_quantity,
    require_signature as _clean_sig,
)

STORE_SCHEMA_VERSION = 1
STORE_FILENAME = "store.json"
DEFAULT_MAX_OPEN_WORK_ORDERS = 5
_UNSET = object()


def default_storage_dir() -> Path:
    """Runtime data lives outside the repository, in the user's local profile."""

    override = os.environ.get("LAB_MONITOR_WORK_ORDER_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "LabMonitorData" / "work_order"
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg) / "LabMonitorData" / "work_order"
    return Path.home() / ".local" / "state" / "LabMonitorData" / "work_order"


def _initial_data(now_iso: str) -> dict[str, Any]:
    return {
        "schema_version": STORE_SCHEMA_VERSION,
        "created_at": now_iso,
        "updated_at": now_iso,
        "counters": {
            "alert": 0,
            "work_order": 0,
            "repair_record": 0,
            "notification": 0,
        },
        "technicians": {},
        "observations": {},
        "seen_event_keys": [],
        "alerts": {},
        "work_orders": {},
        "notifications": {},
    }


def _next_id(data: dict[str, Any], counter_name: str, prefix: str) -> str:
    value = int(data["counters"][counter_name]) + 1
    data["counters"][counter_name] = value
    return f"{prefix}-{value:06d}"


def _optional_note(value: Any, field: str) -> str | None:
    if value is None:
        return None
    text = _clean_multiline(value, field, min_len=0, max_len=MAX_NOTE_LENGTH)
    return text or None


def _clean_multiline(
    value: Any,
    field: str,
    *,
    min_len: int = 0,
    max_len: int = MAX_RECORD_CONTENT_LENGTH,
) -> str:
    return clean_multiline(value, field, min_len=min_len, max_len=max_len)


def _clean_single(
    value: Any, field: str, *, min_len: int = 1, max_len: int = 200
) -> str:
    return clean_single_line(value, field, min_len=min_len, max_len=max_len)


class WorkOrderSystem:
    """Persistent, thread-safe, single-writer work-order service.

    Parameters
    ----------
    storage_dir:
        Directory that owns ``store.json``. Defaults to
        :func:`default_storage_dir` (outside the repository).
    model_source:
        Read-only port returning current model states. Required only for the
        state read methods; write methods work without it.
    policy:
        Immutable health/alert/SLA policy. Defaults to :data:`DEFAULT_POLICY`.
    clock:
        Optional callable returning a timezone-aware (or naive, treated as UTC)
        ``datetime``; used for deterministic tests and SLA computation.
    """

    def __init__(
        self,
        storage_dir: str | Path | None = None,
        *,
        model_source: ModelStateSource | None = None,
        policy: MaintenancePolicy | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if policy is not None and not isinstance(policy, MaintenancePolicy):
            raise InvalidRequestError("policy must be a MaintenancePolicy")
        if clock is not None and not callable(clock):
            raise InvalidRequestError("clock must be callable")
        self._policy: MaintenancePolicy = policy or DEFAULT_POLICY
        self._clock: Callable[[], datetime] = clock or (
            lambda: datetime.now(timezone.utc)
        )
        self._model_source = model_source
        target = Path(storage_dir) if storage_dir is not None else default_storage_dir()
        try:
            target = target.expanduser().resolve()
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"cannot prepare storage directory: {exc}") from exc
        self._storage_dir = target
        self._store_path = target / STORE_FILENAME
        self._lock = threading.RLock()
        with self._lock:
            if self._store_path.exists():
                self._data = self._load()
            else:
                now_iso = format_datetime(self._now())
                self._data = _initial_data(now_iso)
                self._persist(self._data)

    # ------------------------------------------------------------------ meta
    @property
    def storage_dir(self) -> Path:
        return self._storage_dir

    @property
    def store_path(self) -> Path:
        return self._store_path

    @property
    def policy(self) -> MaintenancePolicy:
        return self._policy

    def get_policy(self) -> dict[str, Any]:
        """Return the effective policy as JSON-safe data (no secrets)."""

        return self._policy.to_dict()

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime):
            raise InvalidRequestError("clock must return a datetime")
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _load(self) -> dict[str, Any]:
        try:
            raw_text = self._store_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StorageError(f"cannot read store file: {exc}") from exc
        try:
            raw = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise CorruptStoreError(
                f"store file is not valid JSON: {exc.msg} (line {exc.lineno})"
            ) from exc
        if not isinstance(raw, dict):
            raise CorruptStoreError("store root must be a JSON object")
        schema_version = raw.get("schema_version")
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version != STORE_SCHEMA_VERSION
        ):
            raise CorruptStoreError(
                f"unsupported store schema_version: {schema_version!r}"
            )
        required_mappings = (
            "counters",
            "technicians",
            "observations",
            "alerts",
            "work_orders",
            "notifications",
        )
        for key in required_mappings:
            if not isinstance(raw.get(key), dict):
                raise CorruptStoreError(f"store field '{key}' must be an object")
        if not isinstance(raw.get("seen_event_keys"), list):
            raise CorruptStoreError("store field 'seen_event_keys' must be an array")
        for key in ("alert", "work_order", "repair_record", "notification"):
            value = raw["counters"].get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise CorruptStoreError(f"store counter '{key}' must be a non-negative integer")
        return raw

    def _persist(self, data: dict[str, Any]) -> None:
        try:
            payload = json.dumps(
                data, ensure_ascii=False, indent=2, allow_nan=False
            ) + "\n"
            fd, temporary = tempfile.mkstemp(
                prefix=self._store_path.name + ".",
                suffix=".tmp",
                dir=self._store_path.parent,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self._store_path)
            except BaseException:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
                raise
        except (OSError, TypeError, ValueError) as exc:
            raise StorageError(f"failed to persist work-order store: {exc}") from exc

    def _mutate(self, mutator: Callable[[dict[str, Any], datetime], Any]) -> Any:
        with self._lock:
            now = self._now()
            candidate = copy.deepcopy(self._data)
            result = mutator(candidate, now)
            candidate["updated_at"] = format_datetime(now)
            self._persist(candidate)
            self._data = candidate
            return copy.deepcopy(result)

    def _snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    # -------------------------------------------------------------- authz
    def _require(self, value: Any, permission: str) -> Actor:
        actor = Actor.from_mapping(value)
        if not role_has_permission(actor.role, permission):
            raise PermissionDeniedError(
                f"role '{actor.role}' is not allowed to perform '{permission}'"
            )
        return actor

    # ------------------------------------------------------- technicians
    def register_technician(
        self,
        actor: Any,
        *,
        employee_id: str,
        name: str,
        department: str | None = None,
        skills: Sequence[str] = (),
        on_duty: bool = True,
        max_open_work_orders: int = DEFAULT_MAX_OPEN_WORK_ORDERS,
    ) -> dict[str, Any]:
        """Add a maintenance technician profile to the local roster."""

        actor_obj = self._require(actor, "technicians.manage")
        eid = _clean_employee(employee_id)
        clean_name = _clean_single(name, "name", min_len=2, max_len=32)
        clean_dept = _clean_department(department)
        clean_skill_list = _clean_skills(skills)
        duty = _clean_bool(on_duty, "on_duty")
        capacity = _clean_int(
            max_open_work_orders, "max_open_work_orders", minimum=1, maximum=100
        )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            if eid in data["technicians"]:
                raise TechnicianExistsError(f"technician already exists: {eid}")
            now_iso = format_datetime(now)
            record = {
                "employee_id": eid,
                "name": clean_name,
                "department": clean_dept,
                "skills": list(clean_skill_list),
                "on_duty": duty,
                "active": True,
                "max_open_work_orders": capacity,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            data["technicians"][eid] = record
            return self._public_technician(record, data)

        return self._mutate(mutate)

    def update_technician(
        self,
        actor: Any,
        employee_id: str,
        *,
        name: Any = _UNSET,
        department: Any = _UNSET,
        skills: Any = _UNSET,
        on_duty: Any = _UNSET,
        active: Any = _UNSET,
        max_open_work_orders: Any = _UNSET,
    ) -> dict[str, Any]:
        """Partially update a technician profile. Use ``active=False`` to retire."""

        actor_obj = self._require(actor, "technicians.manage")
        eid = _clean_employee(employee_id)
        new_name = (
            _UNSET
            if name is _UNSET
            else _clean_single(name, "name", min_len=2, max_len=32)
        )
        new_department = (
            _UNSET if department is _UNSET else _clean_department(department)
        )
        new_skills = _UNSET if skills is _UNSET else _clean_skills(skills)
        new_on_duty = _UNSET if on_duty is _UNSET else _clean_bool(on_duty, "on_duty")
        new_active = _UNSET if active is _UNSET else _clean_bool(active, "active")
        new_capacity = (
            _UNSET
            if max_open_work_orders is _UNSET
            else _clean_int(
                max_open_work_orders,
                "max_open_work_orders",
                minimum=1,
                maximum=100,
            )
        )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            record = data["technicians"].get(eid)
            if record is None:
                raise TechnicianNotFoundError(f"technician not found: {eid}")
            if new_active is False and record["active"]:
                if self._technician_load(data, eid)["total"] > 0:
                    raise TechnicianUnavailableError(
                        "cannot deactivate a technician with active work orders "
                        "or unresolved assigned alerts; reassign them first"
                    )
            if new_name is not _UNSET:
                record["name"] = new_name
            if new_department is not _UNSET:
                record["department"] = new_department
            if new_skills is not _UNSET:
                record["skills"] = list(new_skills)
            if new_on_duty is not _UNSET:
                record["on_duty"] = new_on_duty
            if new_active is not _UNSET:
                record["active"] = new_active
            if new_capacity is not _UNSET:
                record["max_open_work_orders"] = new_capacity
            record["updated_at"] = format_datetime(now)
            return self._public_technician(record, data)

        return self._mutate(mutate)

    def list_technicians(self, actor: Any) -> dict[str, Any]:
        self._require(actor, "technicians.read")
        data = self._snapshot()
        rows = [
            self._public_technician(data["technicians"][eid], data)
            for eid in sorted(data["technicians"])
        ]
        return {"technicians": rows, "total": len(rows)}

    # -------------------------------------------------------- ingestion
    def ingest_acquisition_event(self, event: Any) -> dict[str, Any]:
        """Ingest one public data-acquisition ``SampleEvent`` (mapping or object).

        Training and failed model calls are ignored rather than counted as
        normal. Prediction events update the rolling health window and may
        create/update one active alert per device.
        """

        now = self._now()
        parsed = self._normalize_acquisition_event(event, now)
        if parsed["ignored_reason"] is not None:
            return self._ignored_result(parsed)
        return self._ingest_event(
            parsed["signature"],
            parsed["observations"],
            event_key=parsed["event_key"],
        )

    def record_prediction(
        self,
        *,
        signature: str,
        is_anomaly: bool,
        anomaly_score: float,
        threshold: float,
        model_version: int,
        artifact_id: str,
        contamination: float,
        occurred_at: Any = None,
        event_key: str | None = None,
        stream_id: str | None = None,
        input_kind: str | None = None,
        provenance: str | None = None,
        source_label: int | None = None,
    ) -> dict[str, Any]:
        """Ingest one raw model prediction without going through an event object.

        ``is_anomaly`` is treated as the authoritative model decision. If
        ``event_key`` is supplied it must be unique and is used for idempotent
        replay; otherwise every call is treated as a new observation.
        """

        sig = _clean_sig(signature)
        flag = _clean_bool(is_anomaly, "is_anomaly")
        score = require_finite_number(anomaly_score, "anomaly_score")
        threshold_value = require_finite_number(threshold, "threshold")
        version = require_positive_int(model_version, "model_version")
        artifact = _clean_single(artifact_id, "artifact_id", max_len=600)
        contamination_value = require_finite_number(contamination, "contamination")
        if not 0.0 < contamination_value <= 0.5:
            raise InvalidRequestError("contamination must be in (0, 0.5]")
        end = self._now() if occurred_at is None else parse_iso_datetime(
            occurred_at, "occurred_at"
        )
        occurred_iso = format_datetime(end)
        key: str | None = None
        if event_key is not None:
            if not isinstance(event_key, str) or not event_key.strip():
                raise InvalidRequestError("event_key must be a non-empty string")
            if len(event_key) > 300 or any(
                ord(ch) < 32 or ord(ch) == 127 for ch in event_key
            ):
                raise InvalidRequestError("event_key is invalid")
            key = event_key
        metadata = self._clean_metadata(
            stream_id=stream_id,
            input_kind=input_kind,
            provenance=provenance,
            source_label=source_label,
            profile_id=None,
        )
        observation = {
            "occurred_at": occurred_iso,
            "is_anomaly": flag,
            "anomaly_score": score,
            "threshold": threshold_value,
            "contamination": contamination_value,
            "model_version": version,
            "artifact_id": artifact,
            **metadata,
        }
        return self._ingest_event(sig, [observation], event_key=key)

    def sync_from_acquisition(self, source: Any, *, limit: int = 200) -> dict[str, Any]:
        """Pull recent events from a public acquisition history source and ingest them.

        ``source`` may be ``data_acquisition.AcquisitionEngine`` (whose
        ``history()`` returns a list) or ``ControlClient`` (whose ``history()``
        returns ``{"ok": true, "events": [...]}``). Repeated polling is safe:
        already-ingested events are reported as duplicates.
        """

        limit_value = _clean_int(limit, "limit", minimum=1, maximum=1000)
        history = getattr(source, "history", None)
        if not callable(history):
            raise InvalidRequestError(
                "source must expose a callable public history(limit=...)"
            )
        try:
            raw_history = history(limit=limit_value)
        except Exception as exc:  # noqa: BLE001 - wrap transport/business failure
            raise AcquisitionSourceError(
                f"acquisition history unavailable: {type(exc).__name__}: {exc}"
            ) from exc
        if isinstance(raw_history, Mapping):
            if raw_history.get("ok") is False:
                raise AcquisitionSourceError(
                    "acquisition history returned ok=false: "
                    + str(raw_history.get("error"))
                )
            events = raw_history.get("events")
        else:
            events = raw_history
        if not isinstance(events, (list, tuple)):
            raise AcquisitionSourceError(
                "acquisition history must return a list of events or {'events': [...]}"
            )
        summary: dict[str, Any] = {
            "source_events": len(events),
            "accepted_events": 0,
            "duplicate_events": 0,
            "ignored_events": 0,
            "ignored_reasons": {},
            "predictions_processed": 0,
            "alerts_created": 0,
            "alerts_updated": 0,
        }
        for event in events:
            result = self.ingest_acquisition_event(event)
            if result["duplicate"]:
                summary["duplicate_events"] += 1
            elif result["ignored_reason"] is not None:
                summary["ignored_events"] += 1
                reason = result["ignored_reason"]
                summary["ignored_reasons"][reason] = (
                    summary["ignored_reasons"].get(reason, 0) + 1
                )
            else:
                summary["accepted_events"] += 1
                summary["predictions_processed"] += result["predictions_processed"]
                summary["alerts_created"] += result["alerts_created"]
                summary["alerts_updated"] += result["alerts_updated"]
        return summary

    def _ignored_result(self, parsed: dict[str, Any]) -> dict[str, Any]:
        return {
            "accepted": False,
            "duplicate": False,
            "ignored_reason": parsed["ignored_reason"],
            "ignored_detail": parsed.get("ignored_detail"),
            "signature": parsed.get("signature"),
            "event_key": parsed.get("event_key"),
            "predictions_processed": 0,
            "observations": [],
            "health": None,
            "alerts_created": 0,
            "alerts_updated": 0,
        }

    def _clean_metadata(
        self,
        *,
        stream_id: Any,
        input_kind: Any,
        provenance: Any,
        source_label: Any,
        profile_id: Any,
    ) -> dict[str, Any]:
        def opt_text(value: Any, field: str, max_len: int) -> str | None:
            if value is None:
                return None
            return clean_single_line(value, field, min_len=1, max_len=max_len)

        label: int | None = None
        if source_label is not None:
            if isinstance(source_label, bool) or not isinstance(source_label, int):
                raise InvalidRequestError("source_label must be an integer or null")
            label = source_label
        return {
            "stream_id": opt_text(stream_id, "stream_id", 128),
            "profile_id": opt_text(profile_id, "profile_id", 128),
            "input_kind": opt_text(input_kind, "input_kind", 64),
            "provenance": opt_text(provenance, "provenance", 64),
            "source_label": label,
        }

    def _normalize_acquisition_event(
        self, event: Any, now: datetime
    ) -> dict[str, Any]:
        if isinstance(event, Mapping):
            raw = event
        else:
            to_dict = getattr(event, "to_dict", None)
            if not callable(to_dict):
                raise InvalidRequestError("event must be a mapping or expose to_dict()")
            raw = to_dict()
            if not isinstance(raw, Mapping):
                raise InvalidRequestError("event.to_dict() must return a mapping")

        signature = _clean_sig(raw.get("signature"), "event.signature")
        ok = _clean_bool(raw.get("ok"), "event.ok")
        outcome_kind = raw.get("outcome_kind")
        if not isinstance(outcome_kind, str) or not outcome_kind:
            raise InvalidRequestError("event.outcome_kind must be a string")
        event_id = raw.get("event_id")
        if event_id is not None:
            event_id = _clean_int(event_id, "event.event_id", minimum=0)
        occurred_raw = raw.get("occurred_at")
        occurred_at = (
            format_datetime(parse_iso_datetime(occurred_raw, "event.occurred_at"))
            if occurred_raw is not None
            else format_datetime(now)
        )
        stream_id = raw.get("stream_id")
        base_key = (
            f"acquisition:{signature}:{event_id if event_id is not None else '?'}:"
            f"{occurred_at}:{stream_id if isinstance(stream_id, str) else ''}"
        )
        if not ok or outcome_kind == "error":
            detail = raw.get("error")
            return {
                "signature": signature,
                "event_key": base_key,
                "ignored_reason": "model_call_failed",
                "ignored_detail": detail if isinstance(detail, str) else None,
                "observations": [],
            }
        if outcome_kind == "training":
            return {
                "signature": signature,
                "event_key": base_key,
                "ignored_reason": "training_no_prediction",
                "ignored_detail": None,
                "observations": [],
            }
        if outcome_kind != "prediction":
            raise InvalidRequestError(
                f"unsupported event.outcome_kind: {outcome_kind!r}"
            )
        outcome = raw.get("outcome")
        if not isinstance(outcome, Mapping):
            raise InvalidRequestError(
                "prediction event must include a mapping in 'outcome'"
            )
        if outcome.get("kind") != "prediction":
            raise InvalidRequestError("event.outcome.kind must be 'prediction'")
        outcome_signature = outcome.get("signature")
        if outcome_signature is not None and outcome_signature != signature:
            raise InvalidRequestError(
                "event.signature and event.outcome.signature differ"
            )
        model_version = require_positive_int(
            outcome.get("model_version"), "outcome.model_version"
        )
        artifact_id = _clean_single(
            outcome.get("artifact_id"), "outcome.artifact_id", max_len=600
        )
        threshold = require_finite_number(outcome.get("threshold"), "outcome.threshold")
        contamination = require_finite_number(
            outcome.get("contamination"), "outcome.contamination"
        )
        if not 0.0 < contamination <= 0.5:
            raise InvalidRequestError("outcome.contamination must be in (0, 0.5]")
        predictions = outcome.get("predictions")
        if not isinstance(predictions, (list, tuple)) or not predictions:
            raise InvalidRequestError(
                "outcome.predictions must be a non-empty array"
            )
        if len(predictions) > 1000:
            raise InvalidRequestError("outcome.predictions contains too many rows")
        metadata = self._clean_metadata(
            stream_id=raw.get("stream_id"),
            input_kind=raw.get("input_kind"),
            provenance=raw.get("provenance"),
            source_label=raw.get("source_label"),
            profile_id=raw.get("profile_id"),
        )
        observations: list[dict[str, Any]] = []
        for index, prediction in enumerate(predictions):
            if not isinstance(prediction, Mapping):
                raise InvalidRequestError(
                    f"outcome.predictions[{index}] must be a mapping"
                )
            observations.append(
                {
                    "occurred_at": occurred_at,
                    "is_anomaly": _clean_bool(
                        prediction.get("is_anomaly"),
                        f"outcome.predictions[{index}].is_anomaly",
                    ),
                    "anomaly_score": require_finite_number(
                        prediction.get("anomaly_score"),
                        f"outcome.predictions[{index}].anomaly_score",
                    ),
                    "threshold": threshold,
                    "contamination": contamination,
                    "model_version": model_version,
                    "artifact_id": artifact_id,
                    **metadata,
                }
            )
        return {
            "signature": signature,
            "event_key": base_key,
            "ignored_reason": None,
            "ignored_detail": None,
            "observations": observations,
        }

    def _ingest_event(
        self,
        signature: str,
        observations: list[dict[str, Any]],
        *,
        event_key: str | None,
    ) -> dict[str, Any]:
        if event_key is None:
            keys: list[str | None] = [None] * len(observations)
        elif len(observations) == 1:
            keys = [event_key]
        else:
            keys = [f"{event_key}#{index}" for index in range(len(observations))]
        with self._lock:
            now = self._now()
            candidate = copy.deepcopy(self._data)
            result, changed = self._ingest_into(
                candidate, signature, observations, keys, now, event_key=event_key
            )
            if changed:
                candidate["updated_at"] = format_datetime(now)
                self._persist(candidate)
                self._data = candidate
            return copy.deepcopy(result)

    def _ingest_into(
        self,
        data: dict[str, Any],
        signature: str,
        observations: list[dict[str, Any]],
        keys: list[str | None],
        now: datetime,
        *,
        event_key: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now_iso = format_datetime(now)
        seen = set(data["seen_event_keys"])
        processed = 0
        observations_out: list[dict[str, Any]] = []
        alerts_created = 0
        alerts_updated = 0
        for index, (observation, key) in enumerate(zip(observations, keys)):
            if key is not None and key in seen:
                continue
            processed += 1
            severity = observation_severity(
                observation["is_anomaly"],
                observation["anomaly_score"],
                observation["threshold"],
                self._policy.health,
            )
            grade = grade_observation(
                observation["is_anomaly"],
                observation["anomaly_score"],
                observation["threshold"],
                self._policy.alerts,
                scale_floor=self._policy.health.scale_floor,
            )
            alert_created = False
            alert_updated = False
            alert_escalated = False
            alert_id: str | None = None
            if grade is not None:
                active_alert = self._find_active_alert(data, signature)
                if active_alert is None:
                    alert = self._create_alert(data, signature, observation, grade, now)
                    alert_id = alert["id"]
                    alert_created = True
                    alerts_created += 1
                else:
                    alert = active_alert
                    alert_id = alert["id"]
                    old_rank = GRADE_RANK[alert["grade"]]
                    new_rank = GRADE_RANK[grade.value]
                    old_grade = alert["grade"]
                    alert["occurrences"] += 1
                    alert["updated_at"] = now_iso
                    alert["last_seen_at"] = self._later_timestamp(
                        alert["last_seen_at"], observation["occurred_at"]
                    )
                    alert["latest_score"] = observation["anomaly_score"]
                    alert["max_score"] = max(
                        alert["max_score"], observation["anomaly_score"]
                    )
                    alert["threshold"] = observation["threshold"]
                    alert["contamination"] = observation["contamination"]
                    alert["model_version"] = observation["model_version"]
                    alert["artifact_id"] = observation["artifact_id"]
                    if new_rank > GRADE_RANK[alert["max_grade"]]:
                        alert["max_grade"] = grade.value
                    if new_rank > old_rank:
                        alert["grade"] = grade.value
                        alert_escalated = True
                        alert["history"].append(
                            {
                                "at": now_iso,
                                "by": None,
                                "action": "escalated",
                                "status": alert["status"],
                                "note": f"{old_grade} -> {grade.value}",
                            }
                        )
                        self._notify_alert_escalation(
                            data, alert, old_grade, now_iso
                        )
                    alert_updated = True
                    alerts_updated += 1
                observation = dict(observation)
                observation["severity"] = severity
                observation["grade"] = grade.value
                observation["alert_id"] = alert_id
            else:
                observation = dict(observation)
                observation["severity"] = 0.0
                observation["grade"] = None
                observation["alert_id"] = None
            window = data["observations"].setdefault(signature, [])
            # Health is not mixed across model versions: a new version starts a
            # fresh baseline, so old-threshold severities do not linger after
            # promote/readapt/fallback.
            if window and window[-1]["model_version"] != observation["model_version"]:
                window.clear()
            window.append(observation)
            if len(window) > self._policy.health.window_size:
                del window[: len(window) - self._policy.health.window_size]
            if key is not None:
                data["seen_event_keys"].append(key)
                seen.add(key)
                limit = self._policy.dedupe_history_size
                if len(data["seen_event_keys"]) > limit:
                    data["seen_event_keys"] = data["seen_event_keys"][-limit:]
                    seen = set(data["seen_event_keys"])
            alert_state: dict[str, Any] | None = None
            if alert_id is not None:
                alert_record = data["alerts"][alert_id]
                alert_state = {
                    "id": alert_id,
                    "grade": alert_record["grade"],
                    "created": alert_created,
                    "updated": alert_updated,
                    "escalated": alert_escalated,
                }
            observations_out.append(
                {
                    "index": index,
                    "is_anomaly": observation["is_anomaly"],
                    "anomaly_score": observation["anomaly_score"],
                    "threshold": observation["threshold"],
                    "severity": severity,
                    "grade": observation["grade"],
                    "alert": alert_state,
                }
            )
        accepted = processed > 0
        duplicate = processed == 0 and len(observations) > 0 and all(
            key is not None for key in keys
        )
        health_out: dict[str, Any] | None = None
        if accepted:
            score = compute_health_score(
                [item["severity"] for item in data["observations"][signature]],
                self._policy.health,
            )
            band = health_band_for(score, self._policy.health)
            health_out = {
                "score": score,
                "band": band.value,
                "label": HEALTH_BAND_LABELS[band.value],
            }
        result = {
            "accepted": accepted,
            "duplicate": duplicate,
            "ignored_reason": "duplicate" if duplicate else None,
            "ignored_detail": None,
            "signature": signature,
            "event_key": event_key,
            "predictions_processed": processed,
            "observations": observations_out,
            "health": health_out,
            "alerts_created": alerts_created,
            "alerts_updated": alerts_updated,
        }
        return result, accepted

    # ----------------------------------------------------------- alerts
    def _find_active_alert(
        self, data: dict[str, Any], signature: str
    ) -> dict[str, Any] | None:
        for alert in reversed(list(data["alerts"].values())):
            if (
                alert["device_signature"] == signature
                and alert["status"] in ACTIVE_ALERT_STATUSES
            ):
                return alert
        return None

    def _create_alert(
        self,
        data: dict[str, Any],
        signature: str,
        observation: dict[str, Any],
        grade: Any,
        now: datetime,
    ) -> dict[str, Any]:
        now_iso = format_datetime(now)
        alert_id = _next_id(data, "alert", "AL")
        grade_value = grade.value if hasattr(grade, "value") else str(grade)
        responsible = (
            self._choose_technician(data)
            if self._policy.auto_assign_alerts
            else None
        )
        history: list[dict[str, Any]] = [
            {
                "at": now_iso,
                "by": None,
                "action": "created",
                "status": AlertStatus.OPEN.value,
                "note": "auto-created from anomalous prediction",
            }
        ]
        if responsible is not None:
            history.append(
                {
                    "at": now_iso,
                    "by": None,
                    "action": "auto_assigned",
                    "status": AlertStatus.OPEN.value,
                    "note": responsible,
                }
            )
        alert = {
            "id": alert_id,
            "device_signature": signature,
            "grade": grade_value,
            "status": AlertStatus.OPEN.value,
            "first_seen_at": observation["occurred_at"],
            "last_seen_at": observation["occurred_at"],
            "created_at": now_iso,
            "updated_at": now_iso,
            "occurrences": 1,
            "max_grade": grade_value,
            "latest_score": observation["anomaly_score"],
            "max_score": observation["anomaly_score"],
            "threshold": observation["threshold"],
            "contamination": observation["contamination"],
            "model_version": observation["model_version"],
            "artifact_id": observation["artifact_id"],
            "responsible_employee_id": responsible,
            "work_order_id": None,
            "acknowledged_by": None,
            "acknowledged_at": None,
            "closed_by": None,
            "closed_at": None,
            "resolution": None,
            "source": {
                "stream_id": observation.get("stream_id"),
                "profile_id": observation.get("profile_id"),
                "input_kind": observation.get("input_kind"),
                "provenance": observation.get("provenance"),
                "source_label": observation.get("source_label"),
            },
            "history": history,
        }
        data["alerts"][alert_id] = alert
        self._notify_alert_created(data, alert, now_iso)
        return alert

    def list_alerts(
        self,
        actor: Any,
        *,
        status: Any = None,
        grade: Any = None,
        signature: Any = None,
        responsible: Any = None,
        active_only: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        self._require(actor, "alerts.read")
        status_value = (
            None
            if status is None
            else _clean_enum(
                status,
                "status",
                (
                    "open",
                    "acknowledged",
                    "converted",
                    "resolved",
                    "dismissed",
                ),
            )
        )
        grade_value = (
            None
            if grade is None
            else _clean_enum(grade, "grade", ("low", "medium", "high", "critical"))
        )
        sig = None if signature is None else _clean_sig(signature)
        resp = None if responsible is None else _clean_employee(responsible)
        active = _clean_bool(active_only, "active_only")
        limit_value = _clean_int(limit, "limit", minimum=1, maximum=500)
        data = self._snapshot()
        rows: list[dict[str, Any]] = []
        for alert in data["alerts"].values():
            if status_value is not None and alert["status"] != status_value:
                continue
            if active and alert["status"] not in ACTIVE_ALERT_STATUSES:
                continue
            if grade_value is not None and alert["grade"] != grade_value:
                continue
            if sig is not None and alert["device_signature"] != sig:
                continue
            if (
                resp is not None
                and alert.get("responsible_employee_id") != resp
            ):
                continue
            rows.append(self._public_alert(alert, data))
        total = len(rows)
        rows.reverse()
        page = rows[:limit_value]
        return {
            "alerts": page,
            "total": total,
            "returned": len(page),
            "limit": limit_value,
        }

    def get_alert(self, actor: Any, alert_id: str) -> dict[str, Any]:
        self._require(actor, "alerts.read")
        aid = _clean_single(alert_id, "alert_id", max_len=64)
        data = self._snapshot()
        alert = data["alerts"].get(aid)
        if alert is None:
            raise AlertNotFoundError(f"alert not found: {aid}")
        return self._public_alert(alert, data)

    def acknowledge_alert(
        self, actor: Any, alert_id: str, *, note: str | None = None
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "alerts.acknowledge")
        aid = _clean_single(alert_id, "alert_id", max_len=64)
        cleaned_note = _optional_note(note, "note")

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            alert = data["alerts"].get(aid)
            if alert is None:
                raise AlertNotFoundError(f"alert not found: {aid}")
            if alert["status"] == AlertStatus.ACKNOWLEDGED.value:
                return self._public_alert(alert, data)
            if alert["status"] != AlertStatus.OPEN.value:
                raise InvalidStateTransitionError(
                    f"cannot acknowledge alert in status '{alert['status']}'"
                )
            now_iso = format_datetime(now)
            alert["status"] = AlertStatus.ACKNOWLEDGED.value
            alert["acknowledged_by"] = actor_obj.to_dict()
            alert["acknowledged_at"] = now_iso
            alert["updated_at"] = now_iso
            alert["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "acknowledged",
                    "status": alert["status"],
                    "note": cleaned_note,
                }
            )
            return self._public_alert(alert, data)

        return self._mutate(mutate)

    def assign_alert(
        self, actor: Any, alert_id: str, employee_id: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "alerts.assign")
        aid = _clean_single(alert_id, "alert_id", max_len=64)
        eid = _clean_employee(employee_id)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            alert = data["alerts"].get(aid)
            if alert is None:
                raise AlertNotFoundError(f"alert not found: {aid}")
            if alert["status"] not in (
                AlertStatus.OPEN.value,
                AlertStatus.ACKNOWLEDGED.value,
            ):
                raise InvalidStateTransitionError(
                    "only open or acknowledged alerts can be assigned"
                )
            tech = self._require_active_technician(data, eid)
            if alert.get("responsible_employee_id") == eid:
                return self._public_alert(alert, data)
            now_iso = format_datetime(now)
            alert["responsible_employee_id"] = eid
            alert["updated_at"] = now_iso
            alert["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "assigned",
                    "status": alert["status"],
                    "note": f"{eid} ({tech['name']})",
                }
            )
            self._notify(
                data,
                now_iso,
                kind="alert_assigned",
                title="告警已分派：" + GRADE_LABELS[alert["grade"]],
                message=(
                    f"{alert['device_signature']} 的"
                    f"{GRADE_LABELS[alert['grade']]}告警已分派给你，"
                    "请关注并评估是否需要转为维修工单。"
                ),
                level=self._alert_notification_level(alert["grade"]),
                audience="technician",
                recipient_employee_id=eid,
                alert_id=aid,
                device_signature=alert["device_signature"],
            )
            return self._public_alert(alert, data)

        return self._mutate(mutate)

    def resolve_alert(
        self, actor: Any, alert_id: str, *, note: str | None = None
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "alerts.resolve")
        aid = _clean_single(alert_id, "alert_id", max_len=64)
        cleaned_note = _optional_note(note, "note")

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            alert = data["alerts"].get(aid)
            if alert is None:
                raise AlertNotFoundError(f"alert not found: {aid}")
            if alert["status"] not in (
                AlertStatus.OPEN.value,
                AlertStatus.ACKNOWLEDGED.value,
            ):
                raise InvalidStateTransitionError(
                    "only open or acknowledged alerts can be resolved directly; "
                    "close the linked work order for converted alerts"
                )
            now_iso = format_datetime(now)
            alert["status"] = AlertStatus.RESOLVED.value
            alert["closed_by"] = actor_obj.to_dict()
            alert["closed_at"] = now_iso
            alert["updated_at"] = now_iso
            alert["resolution"] = {"kind": "manual_resolved", "note": cleaned_note}
            alert["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "resolved",
                    "status": alert["status"],
                    "note": cleaned_note,
                }
            )
            return self._public_alert(alert, data)

        return self._mutate(mutate)

    def dismiss_alert(
        self, actor: Any, alert_id: str, *, reason: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "alerts.dismiss")
        aid = _clean_single(alert_id, "alert_id", max_len=64)
        cleaned_reason = _clean_multiline(
            reason, "reason", min_len=1, max_len=MAX_NOTE_LENGTH
        )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            alert = data["alerts"].get(aid)
            if alert is None:
                raise AlertNotFoundError(f"alert not found: {aid}")
            if alert["status"] not in (
                AlertStatus.OPEN.value,
                AlertStatus.ACKNOWLEDGED.value,
            ):
                raise InvalidStateTransitionError(
                    "only open or acknowledged alerts can be dismissed"
                )
            now_iso = format_datetime(now)
            alert["status"] = AlertStatus.DISMISSED.value
            alert["closed_by"] = actor_obj.to_dict()
            alert["closed_at"] = now_iso
            alert["updated_at"] = now_iso
            alert["resolution"] = {"kind": "dismissed", "note": cleaned_reason}
            alert["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "dismissed",
                    "status": alert["status"],
                    "note": cleaned_reason,
                }
            )
            return self._public_alert(alert, data)

        return self._mutate(mutate)

    # ------------------------------------------------------ work orders
    def create_work_order_from_alert(
        self,
        actor: Any,
        alert_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        priority: Any = None,
        assignee_employee_id: str | None = None,
        due_at: Any = None,
    ) -> dict[str, Any]:
        """One-click conversion of an alert into a repair work order.

        Repeating the call while the linked order is active returns that same
        order (idempotent for double-clicks).
        """

        actor_obj = self._require(actor, "work_orders.create")
        aid = _clean_single(alert_id, "alert_id", max_len=64)
        title_value = (
            None
            if title is None
            else _clean_single(title, "title", min_len=1, max_len=MAX_TITLE_LENGTH)
        )
        description_value = (
            None
            if description is None
            else _clean_multiline(
                description,
                "description",
                min_len=0,
                max_len=MAX_DESCRIPTION_LENGTH,
            )
        )
        priority_value = (
            None
            if priority is None
            else _clean_enum(
                priority, "priority", ("low", "medium", "high", "critical")
            )
        )
        assignee_value = (
            None
            if assignee_employee_id is None
            else _clean_employee(assignee_employee_id)
        )
        due_value = self._clean_optional_due(due_at)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            alert = data["alerts"].get(aid)
            if alert is None:
                raise AlertNotFoundError(f"alert not found: {aid}")
            if alert["status"] == AlertStatus.CONVERTED.value:
                linked = data["work_orders"].get(alert.get("work_order_id") or "")
                if linked is not None and linked["status"] not in (
                    "closed",
                    "cancelled",
                ):
                    return self._public_work_order(linked, data, detail=True, now=now)
                raise InvalidStateTransitionError(
                    "alert is marked converted but its linked work order is not active"
                )
            if alert["status"] not in (
                AlertStatus.OPEN.value,
                AlertStatus.ACKNOWLEDGED.value,
            ):
                raise InvalidStateTransitionError(
                    "only open or acknowledged alerts can be converted to a work order"
                )
            grade_label = GRADE_LABELS[alert["grade"]]
            final_priority = priority_value or alert["grade"]
            if title_value is not None:
                final_title = title_value
            else:
                default_title = f"{alert['device_signature']} · {grade_label}告警"
                final_title = default_title[:MAX_TITLE_LENGTH].strip() or "设备异常告警"
            if description_value is not None:
                final_description = description_value
            else:
                final_description = (
                    f"来源告警 {aid}：设备 {alert['device_signature']} 检出异常，"
                    f"当前等级 {grade_label}，累计 {alert['occurrences']} 次。"
                    f"最新异常分数 {alert['latest_score']}，当时阈值 {alert['threshold']}，"
                    f"模型版本 v{alert['model_version']}，成果 {alert['artifact_id']}。"
                    "请到场检查并记录检修过程。"
                )
            if assignee_value is not None:
                assignee = assignee_value
                self._require_active_technician(data, assignee)
            else:
                candidate = alert.get("responsible_employee_id")
                tech = data["technicians"].get(candidate or "")
                assignee = candidate if tech is not None and tech["active"] else None
            alert_context = {
                "alert_id": aid,
                "grade": alert["grade"],
                "grade_label": grade_label,
                "occurrences": alert["occurrences"],
                "latest_score": alert["latest_score"],
                "max_score": alert["max_score"],
                "threshold": alert["threshold"],
                "contamination": alert["contamination"],
                "model_version": alert["model_version"],
                "artifact_id": alert["artifact_id"],
                "first_seen_at": alert["first_seen_at"],
                "last_seen_at": alert["last_seen_at"],
            }
            wo = self._insert_work_order(
                data,
                now,
                signature=alert["device_signature"],
                title=final_title,
                description=final_description,
                priority=final_priority,
                source="alert",
                source_alert_id=aid,
                alert_context=alert_context,
                created_by=actor_obj,
                assignee_employee_id=assignee,
                due_at=due_value,
            )
            now_iso = format_datetime(now)
            alert["status"] = AlertStatus.CONVERTED.value
            alert["work_order_id"] = wo["id"]
            alert["updated_at"] = now_iso
            alert["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "converted",
                    "status": alert["status"],
                    "note": wo["id"],
                }
            )
            self._notify_work_order_created(data, wo, now_iso)
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def create_work_order(
        self,
        actor: Any,
        *,
        signature: str,
        title: str,
        description: str | None = None,
        priority: Any = "medium",
        assignee_employee_id: str | None = None,
        due_at: Any = None,
    ) -> dict[str, Any]:
        """Create a manual repair work order (not tied to an alert)."""

        actor_obj = self._require(actor, "work_orders.create")
        sig = _clean_sig(signature)
        title_value = _clean_single(title, "title", min_len=1, max_len=MAX_TITLE_LENGTH)
        description_value = (
            ""
            if description is None
            else _clean_multiline(
                description,
                "description",
                min_len=0,
                max_len=MAX_DESCRIPTION_LENGTH,
            )
        )
        priority_value = _clean_enum(
            priority, "priority", ("low", "medium", "high", "critical")
        )
        assignee_value = (
            None
            if assignee_employee_id is None
            else _clean_employee(assignee_employee_id)
        )
        due_value = self._clean_optional_due(due_at)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            if assignee_value is not None:
                self._require_active_technician(data, assignee_value)
            wo = self._insert_work_order(
                data,
                now,
                signature=sig,
                title=title_value,
                description=description_value,
                priority=priority_value,
                source="manual",
                source_alert_id=None,
                alert_context=None,
                created_by=actor_obj,
                assignee_employee_id=assignee_value,
                due_at=due_value,
            )
            self._notify_work_order_created(data, wo, format_datetime(now))
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def _clean_optional_due(self, due_at: Any) -> str | None:
        if due_at is None:
            return None
        return format_datetime(parse_iso_datetime(due_at, "due_at"))

    def _insert_work_order(
        self,
        data: dict[str, Any],
        now: datetime,
        *,
        signature: str,
        title: str,
        description: str,
        priority: str,
        source: str,
        source_alert_id: str | None,
        alert_context: dict[str, Any] | None,
        created_by: Actor,
        assignee_employee_id: str | None,
        due_at: str | None,
    ) -> dict[str, Any]:
        now_iso = format_datetime(now)
        wo_id = _next_id(data, "work_order", "WO")
        due_iso = due_at or format_datetime(
            now + timedelta(minutes=self._policy.sla.minutes_for(priority))
        )
        initial_status = (
            "assigned" if assignee_employee_id is not None else "open"
        )
        created_note = (
            f"from alert {source_alert_id}"
            if source_alert_id is not None
            else "manual work order"
        )
        if assignee_employee_id is not None:
            created_note += f"; assigned to {assignee_employee_id}"
        record = {
            "id": wo_id,
            "title": title,
            "description": description,
            "device_signature": signature,
            "priority": priority,
            "status": initial_status,
            "source": source,
            "source_alert_id": source_alert_id,
            "created_by": created_by.to_dict(),
            "created_at": now_iso,
            "updated_at": now_iso,
            "due_at": due_iso,
            "assignee_employee_id": assignee_employee_id,
            "accepted_at": None,
            "completed_at": None,
            "closed_at": None,
            "cancelled_at": None,
            "resolution_summary": None,
            "cancel_reason": None,
            "reopen_count": 0,
            "alert_context": alert_context,
            "repair_records": [],
            "history": [
                {
                    "at": now_iso,
                    "by": created_by.to_dict(),
                    "action": "created",
                    "status": initial_status,
                    "note": created_note,
                }
            ],
        }
        data["work_orders"][wo_id] = record
        return record

    def list_work_orders(
        self,
        actor: Any,
        *,
        status: Any = None,
        signature: Any = None,
        assignee: Any = None,
        priority: Any = None,
        active_only: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        self._require(actor, "work_orders.read")
        status_value = (
            None
            if status is None
            else _clean_enum(
                status,
                "status",
                ("open", "assigned", "in_progress", "completed", "closed", "cancelled"),
            )
        )
        sig = None if signature is None else _clean_sig(signature)
        assignee_value = None if assignee is None else _clean_employee(assignee)
        priority_value = (
            None
            if priority is None
            else _clean_enum(
                priority, "priority", ("low", "medium", "high", "critical")
            )
        )
        active = _clean_bool(active_only, "active_only")
        limit_value = _clean_int(limit, "limit", minimum=1, maximum=500)
        data = self._snapshot()
        now = self._now()
        rows: list[dict[str, Any]] = []
        for wo in data["work_orders"].values():
            if status_value is not None and wo["status"] != status_value:
                continue
            if active and wo["status"] not in ACTIVE_WORK_ORDER_STATUSES:
                continue
            if sig is not None and wo["device_signature"] != sig:
                continue
            if (
                assignee_value is not None
                and wo.get("assignee_employee_id") != assignee_value
            ):
                continue
            if priority_value is not None and wo["priority"] != priority_value:
                continue
            rows.append(self._public_work_order(wo, data, detail=False, now=now))
        total = len(rows)
        rows.reverse()
        page = rows[:limit_value]
        return {
            "work_orders": page,
            "total": total,
            "returned": len(page),
            "limit": limit_value,
        }

    def get_work_order(self, actor: Any, work_order_id: str) -> dict[str, Any]:
        self._require(actor, "work_orders.read")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        data = self._snapshot()
        wo = data["work_orders"].get(wo_id)
        if wo is None:
            raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
        return self._public_work_order(wo, data, detail=True, now=self._now())

    def assign_work_order(
        self, actor: Any, work_order_id: str, employee_id: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.assign")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        eid = _clean_employee(employee_id)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            if wo["status"] not in (
                "open",
                "assigned",
                "in_progress",
            ):
                raise InvalidStateTransitionError(
                    f"cannot assign/reassign a work order in status '{wo['status']}'"
                )
            tech = self._require_active_technician(data, eid)
            previous = wo.get("assignee_employee_id")
            if previous == eid and wo["status"] in ("assigned", "in_progress"):
                return self._public_work_order(wo, data, detail=True, now=now)
            now_iso = format_datetime(now)
            if wo["status"] == "in_progress":
                wo["accepted_at"] = None
            wo["assignee_employee_id"] = eid
            wo["status"] = "assigned"
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "reassigned" if previous else "assigned",
                    "status": wo["status"],
                    "note": f"{eid} ({tech['name']})",
                }
            )
            self._notify(
                data,
                now_iso,
                kind="work_order_assigned",
                title="工单已分派",
                message=(
                    f"{wo_id}（{PRIORITY_LABELS[wo['priority']]}）已分派给你："
                    f"{wo['title']}。设备：{wo['device_signature']}，截止 {wo['due_at']}。"
                ),
                level=self._priority_notification_level(wo["priority"]),
                audience="technician",
                recipient_employee_id=eid,
                work_order_id=wo_id,
                device_signature=wo["device_signature"],
            )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def claim_work_order(self, actor: Any, work_order_id: str) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.claim")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            self._require_active_technician(data, actor_obj.employee_id)
            if wo["status"] != "open" or wo.get("assignee_employee_id") is not None:
                raise InvalidStateTransitionError(
                    "only an unassigned open work order can be claimed"
                )
            now_iso = format_datetime(now)
            wo["assignee_employee_id"] = actor_obj.employee_id
            wo["status"] = "assigned"
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "claimed",
                    "status": wo["status"],
                    "note": None,
                }
            )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def accept_work_order(self, actor: Any, work_order_id: str) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.accept")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            self._require_active_technician(data, actor_obj.employee_id)
            if (
                wo["status"] == "in_progress"
                and wo.get("assignee_employee_id") == actor_obj.employee_id
            ):
                return self._public_work_order(wo, data, detail=True, now=now)
            if wo["status"] != "assigned":
                raise InvalidStateTransitionError(
                    f"cannot accept a work order in status '{wo['status']}'"
                )
            if wo.get("assignee_employee_id") != actor_obj.employee_id:
                raise PermissionDeniedError(
                    "only the assigned technician may accept this work order"
                )
            now_iso = format_datetime(now)
            wo["status"] = "in_progress"
            wo["accepted_at"] = now_iso
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "accepted",
                    "status": wo["status"],
                    "note": None,
                }
            )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def add_repair_record(
        self,
        actor: Any,
        work_order_id: str,
        *,
        content: str,
        kind: Any = "note",
        parts: Any = None,
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.record")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        cleaned_content = _clean_multiline(
            content, "content", min_len=1, max_len=MAX_RECORD_CONTENT_LENGTH
        )
        kind_value = _clean_enum(kind, "kind", REPAIR_RECORD_KINDS)
        cleaned_parts = self._clean_parts(parts)
        if kind_value == "part_replacement" and not cleaned_parts:
            raise InvalidRequestError(
                "part_replacement records require at least one part"
            )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            if actor_obj.role == ROLE_MAINTENANCE:
                self._require_active_technician(data, actor_obj.employee_id)
                if wo.get("assignee_employee_id") != actor_obj.employee_id:
                    raise PermissionDeniedError(
                        "only the assigned technician may add repair records"
                    )
                if wo["status"] != "in_progress":
                    raise InvalidStateTransitionError(
                        "repair records can only be added while the work order is in_progress"
                    )
            elif wo["status"] in TERMINAL_WORK_ORDER_STATUSES:
                raise InvalidStateTransitionError(
                    "closed or cancelled work orders cannot receive repair records"
                )
            now_iso = format_datetime(now)
            record_id = _next_id(data, "repair_record", "RR")
            record = {
                "id": record_id,
                "work_order_id": wo_id,
                "kind": kind_value,
                "content": cleaned_content,
                "parts": cleaned_parts,
                "author": actor_obj.to_dict(),
                "created_at": now_iso,
            }
            wo["repair_records"].append(record)
            wo["updated_at"] = now_iso
            return self._public_repair_record(record)

        return self._mutate(mutate)

    def complete_work_order(
        self, actor: Any, work_order_id: str, *, resolution_summary: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.complete")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        summary = _clean_multiline(
            resolution_summary,
            "resolution_summary",
            min_len=1,
            max_len=MAX_RESOLUTION_LENGTH,
        )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            self._require_active_technician(data, actor_obj.employee_id)
            if wo.get("assignee_employee_id") != actor_obj.employee_id:
                raise PermissionDeniedError(
                    "only the assigned technician may complete this work order"
                )
            if wo["status"] != "in_progress":
                raise InvalidStateTransitionError(
                    f"cannot complete a work order in status '{wo['status']}'"
                )
            now_iso = format_datetime(now)
            wo["status"] = "completed"
            wo["completed_at"] = now_iso
            wo["resolution_summary"] = summary
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "completed",
                    "status": wo["status"],
                    "note": None,
                }
            )
            self._notify(
                data,
                now_iso,
                kind="work_order_completed",
                title="工单待验收",
                message=(
                    f"{wo_id} 已由 {actor_obj.name} 完成报工：{wo['title']}。"
                    "请验收到场结果并关闭工单。"
                ),
                level="warning",
                audience="admins",
                work_order_id=wo_id,
                device_signature=wo["device_signature"],
            )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def reopen_work_order(
        self, actor: Any, work_order_id: str, *, reason: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.reopen")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        cleaned_reason = _clean_multiline(
            reason, "reason", min_len=1, max_len=MAX_NOTE_LENGTH
        )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            if wo["status"] != "completed":
                raise InvalidStateTransitionError(
                    "only a completed work order awaiting verification can be reopened"
                )
            now_iso = format_datetime(now)
            wo["status"] = "in_progress"
            wo["completed_at"] = None
            wo["reopen_count"] += 1
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "reopened",
                    "status": wo["status"],
                    "note": cleaned_reason,
                }
            )
            assignee = wo.get("assignee_employee_id")
            if assignee:
                self._notify(
                    data,
                    now_iso,
                    kind="work_order_reopened",
                    title="工单被退回重办",
                    message=f"{wo_id} 验收未通过：{cleaned_reason}",
                    level="warning",
                    audience="technician",
                    recipient_employee_id=assignee,
                    work_order_id=wo_id,
                    device_signature=wo["device_signature"],
                )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def verify_work_order(
        self, actor: Any, work_order_id: str, *, note: str | None = None
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.verify")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        cleaned_note = _optional_note(note, "note")

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            if wo["status"] != "completed":
                raise InvalidStateTransitionError(
                    "only a completed work order awaiting verification can be verified"
                )
            now_iso = format_datetime(now)
            wo["status"] = "closed"
            wo["closed_at"] = now_iso
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "verified_closed",
                    "status": wo["status"],
                    "note": cleaned_note,
                }
            )
            alert = data["alerts"].get(wo.get("source_alert_id") or "")
            if (
                alert is not None
                and alert["status"] == AlertStatus.CONVERTED.value
                and alert.get("work_order_id") == wo_id
            ):
                alert["status"] = AlertStatus.RESOLVED.value
                alert["closed_by"] = actor_obj.to_dict()
                alert["closed_at"] = now_iso
                alert["updated_at"] = now_iso
                alert["resolution"] = {
                    "kind": "work_order_closed",
                    "work_order_id": wo_id,
                    "note": cleaned_note,
                }
                alert["history"].append(
                    {
                        "at": now_iso,
                        "by": actor_obj.to_dict(),
                        "action": "resolved_by_work_order",
                        "status": alert["status"],
                        "note": wo_id,
                    }
                )
            assignee = wo.get("assignee_employee_id")
            if assignee:
                self._notify(
                    data,
                    now_iso,
                    kind="work_order_closed",
                    title="工单已验收关闭",
                    message=f"{wo_id} 已验收关闭：{wo['title']}",
                    level="info",
                    audience="technician",
                    recipient_employee_id=assignee,
                    work_order_id=wo_id,
                    device_signature=wo["device_signature"],
                )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    def cancel_work_order(
        self, actor: Any, work_order_id: str, *, reason: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "work_orders.cancel")
        wo_id = _clean_single(work_order_id, "work_order_id", max_len=64)
        cleaned_reason = _clean_multiline(
            reason, "reason", min_len=1, max_len=MAX_NOTE_LENGTH
        )

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            wo = data["work_orders"].get(wo_id)
            if wo is None:
                raise WorkOrderNotFoundError(f"work order not found: {wo_id}")
            if wo["status"] not in ACTIVE_WORK_ORDER_STATUSES:
                raise InvalidStateTransitionError(
                    f"cannot cancel a work order in status '{wo['status']}'"
                )
            now_iso = format_datetime(now)
            wo["status"] = "cancelled"
            wo["cancelled_at"] = now_iso
            wo["cancel_reason"] = cleaned_reason
            wo["updated_at"] = now_iso
            wo["history"].append(
                {
                    "at": now_iso,
                    "by": actor_obj.to_dict(),
                    "action": "cancelled",
                    "status": wo["status"],
                    "note": cleaned_reason,
                }
            )
            alert = data["alerts"].get(wo.get("source_alert_id") or "")
            if (
                alert is not None
                and alert["status"] == AlertStatus.CONVERTED.value
                and alert.get("work_order_id") == wo_id
            ):
                alert["status"] = AlertStatus.OPEN.value
                alert["work_order_id"] = None
                alert["updated_at"] = now_iso
                alert["history"].append(
                    {
                        "at": now_iso,
                        "by": actor_obj.to_dict(),
                        "action": "work_order_cancelled",
                        "status": alert["status"],
                        "note": f"{wo_id}: {cleaned_reason}",
                    }
                )
            assignee = wo.get("assignee_employee_id")
            if assignee:
                self._notify(
                    data,
                    now_iso,
                    kind="work_order_cancelled",
                    title="工单已取消",
                    message=f"{wo_id} 已取消：{cleaned_reason}",
                    level="warning",
                    audience="technician",
                    recipient_employee_id=assignee,
                    work_order_id=wo_id,
                    device_signature=wo["device_signature"],
                )
            return self._public_work_order(wo, data, detail=True, now=now)

        return self._mutate(mutate)

    # ------------------------------------------------------ notifications
    def list_notifications(
        self,
        actor: Any,
        *,
        unread_only: bool = False,
        limit: int = 50,
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "notifications.read")
        unread = _clean_bool(unread_only, "unread_only")
        limit_value = _clean_int(limit, "limit", minimum=1, maximum=500)
        data = self._snapshot()
        visible = [
            record
            for record in data["notifications"].values()
            if self._notification_visible(record, actor_obj)
        ]
        unread_count = sum(
            1
            for record in visible
            if actor_obj.employee_id not in record.get("read_by", [])
        )
        if unread:
            visible = [
                record
                for record in visible
                if actor_obj.employee_id not in record.get("read_by", [])
            ]
        total = len(visible)
        visible.reverse()
        page = visible[:limit_value]
        return {
            "notifications": [
                self._public_notification(record, actor_obj, data) for record in page
            ],
            "total": total,
            "unread_count": unread_count,
            "returned": len(page),
            "limit": limit_value,
        }

    def mark_notification_read(
        self, actor: Any, notification_id: str
    ) -> dict[str, Any]:
        actor_obj = self._require(actor, "notifications.read")
        nid = _clean_single(notification_id, "notification_id", max_len=64)

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            record = data["notifications"].get(nid)
            if record is None or not self._notification_visible(record, actor_obj):
                raise NotificationNotFoundError(f"notification not found: {nid}")
            read_by = record.setdefault("read_by", [])
            if actor_obj.employee_id not in read_by:
                read_by.append(actor_obj.employee_id)
            return self._public_notification(record, actor_obj, data)

        return self._mutate(mutate)

    def mark_all_notifications_read(self, actor: Any) -> dict[str, Any]:
        actor_obj = self._require(actor, "notifications.read")

        def mutate(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            marked = 0
            for record in data["notifications"].values():
                if not self._notification_visible(record, actor_obj):
                    continue
                read_by = record.setdefault("read_by", [])
                if actor_obj.employee_id not in read_by:
                    read_by.append(actor_obj.employee_id)
                    marked += 1
            return {"marked": marked, "unread_count": 0}

        return self._mutate(mutate)

    # -------------------------------------------------------- statistics
    def get_statistics(self, actor: Any) -> dict[str, Any]:
        """Aggregate alert/work-order counts, MTTR, response time and parts usage."""

        self._require(actor, "statistics.read")
        data = self._snapshot()
        now = self._now()
        alerts = list(data["alerts"].values())
        work_orders = list(data["work_orders"].values())
        alerts_by_grade = {"low": 0, "medium": 0, "high": 0, "critical": 0}
        alerts_by_status = {
            "open": 0,
            "acknowledged": 0,
            "converted": 0,
            "resolved": 0,
            "dismissed": 0,
        }
        for alert in alerts:
            alerts_by_grade[alert["grade"]] = alerts_by_grade.get(alert["grade"], 0) + 1
            alerts_by_status[alert["status"]] = (
                alerts_by_status.get(alert["status"], 0) + 1
            )
        orders_by_status = {
            "open": 0,
            "assigned": 0,
            "in_progress": 0,
            "completed": 0,
            "closed": 0,
            "cancelled": 0,
        }
        orders_by_priority = {"low": 0, "medium": 0, "high": 0, "critical": 0}
        for wo in work_orders:
            orders_by_status[wo["status"]] = orders_by_status.get(wo["status"], 0) + 1
            orders_by_priority[wo["priority"]] = (
                orders_by_priority.get(wo["priority"], 0) + 1
            )
        faults: dict[str, dict[str, Any]] = {}
        for alert in alerts:
            sig = alert["device_signature"]
            entry = faults.setdefault(
                sig,
                {
                    "signature": sig,
                    "alert_count": 0,
                    "unresolved_alert_count": 0,
                    "work_order_count": 0,
                },
            )
            entry["alert_count"] += 1
            if alert["status"] in ACTIVE_ALERT_STATUSES:
                entry["unresolved_alert_count"] += 1
        for wo in work_orders:
            sig = wo["device_signature"]
            entry = faults.setdefault(
                sig,
                {
                    "signature": sig,
                    "alert_count": 0,
                    "unresolved_alert_count": 0,
                    "work_order_count": 0,
                },
            )
            entry["work_order_count"] += 1
        device_faults = sorted(
            faults.values(),
            key=lambda item: (-item["work_order_count"], -item["alert_count"], item["signature"]),
        )
        repair_minutes: list[float] = []
        response_minutes: list[float] = []
        for wo in work_orders:
            if wo["status"] in ("completed", "closed") and wo.get("completed_at"):
                repair_minutes.append(
                    self._minutes_between(wo["created_at"], wo["completed_at"])
                )
            if wo["status"] != "cancelled" and wo.get("accepted_at"):
                response_minutes.append(
                    self._minutes_between(wo["created_at"], wo["accepted_at"])
                )
        records = [record for wo in work_orders for record in wo["repair_records"]]
        records_by_kind = {kind: 0 for kind in REPAIR_RECORD_KINDS}
        parts: dict[tuple[str, str | None], dict[str, Any]] = {}
        for record in records:
            records_by_kind[record["kind"]] = records_by_kind.get(record["kind"], 0) + 1
            for part in record.get("parts", []):
                key = (part["name"], part.get("unit"))
                entry = parts.setdefault(
                    key,
                    {
                        "name": part["name"],
                        "unit": part.get("unit"),
                        "quantity": 0,
                        "occurrences": 0,
                    },
                )
                entry["quantity"] = entry["quantity"] + part["quantity"]
                entry["occurrences"] += 1
        parts_usage = sorted(
            parts.values(),
            key=lambda item: (item["name"], item["unit"] or ""),
        )

        def mean(values: list[float]) -> float | None:
            return round(sum(values) / len(values), 1) if values else None

        return {
            "as_of": format_datetime(now),
            "totals": {
                "alerts": len(alerts),
                "active_alerts": sum(
                    1 for alert in alerts if alert["status"] in ACTIVE_ALERT_STATUSES
                ),
                "work_orders": len(work_orders),
                "active_work_orders": sum(
                    1
                    for wo in work_orders
                    if wo["status"] in ACTIVE_WORK_ORDER_STATUSES
                ),
                "closed_work_orders": orders_by_status.get("closed", 0),
                "repair_records": len(records),
                "technicians": len(data["technicians"]),
                "active_technicians": sum(
                    1 for tech in data["technicians"].values() if tech["active"]
                ),
            },
            "alerts_by_grade": alerts_by_grade,
            "alerts_by_status": alerts_by_status,
            "work_orders_by_status": orders_by_status,
            "work_orders_by_priority": orders_by_priority,
            "device_faults": device_faults,
            "mttr_minutes": mean(repair_minutes),
            "mttr_sample_size": len(repair_minutes),
            "mean_response_minutes": mean(response_minutes),
            "mean_response_sample_size": len(response_minutes),
            "repair_records_by_kind": records_by_kind,
            "parts_usage": parts_usage,
            "definitions": {
                "mttr_minutes": (
                    "Mean of completed_at - created_at, in minutes, over work orders "
                    "with status completed or closed. Cancelled orders are excluded."
                ),
                "mean_response_minutes": (
                    "Mean of accepted_at - created_at, in minutes, over non-cancelled "
                    "work orders with an acceptance timestamp."
                ),
            },
        }

    # ------------------------------------------------------ state reads
    def get_current_state(self, actor: Any) -> dict[str, Any]:
        """Primary frontend read: current models + health + active alerts/orders.

        Maintenance accounts do not receive entries that only exist as
        ``training`` models. All other roles receive every known signature.
        Health is only scored (``available=True``) when its latest observation
        matches the currently available active model version.
        """

        actor_obj = self._require(actor, "state.read")
        data = self._snapshot()
        now = self._now()
        models = self._read_model_states()
        signatures: set[str] = set(models)
        signatures.update(data["observations"].keys())
        signatures.update(
            alert["device_signature"] for alert in data["alerts"].values()
        )
        signatures.update(
            wo["device_signature"] for wo in data["work_orders"].values()
        )
        devices: list[dict[str, Any]] = []
        for signature in signatures:
            model = models.get(signature)
            if (
                actor_obj.role == ROLE_MAINTENANCE
                and model is not None
                and model["state"] == "training"
            ):
                continue
            devices.append(self._build_device_state(data, model, signature, now))
        devices.sort(
            key=lambda item: (
                HEALTH_BAND_SORT.get(item["status"], HEALTH_BAND_SORT["unknown"]),
                item["signature"],
            )
        )
        health_counts = {"healthy": 0, "watch": 0, "degraded": 0, "critical": 0, "unknown": 0}
        model_counts = {
            "active": 0,
            "training": 0,
            "artifacts_missing": 0,
            "not_registered": 0,
        }
        for item in devices:
            health_counts[item["status"]] = health_counts.get(item["status"], 0) + 1
            model_counts[item["model"]["state"]] = (
                model_counts.get(item["model"]["state"], 0) + 1
            )
        return {
            "as_of": format_datetime(now),
            "summary": {
                "device_count": len(devices),
                "model_states": model_counts,
                "health_counts": health_counts,
                "active_alert_count": sum(
                    item["alerts"]["active_count"] for item in devices
                ),
                "active_work_order_count": sum(
                    item["work_orders"]["active_count"] for item in devices
                ),
            },
            "devices": devices,
        }

    def get_device_state(self, actor: Any, signature: str) -> dict[str, Any]:
        actor_obj = self._require(actor, "state.read")
        sig = _clean_sig(signature)
        state = self.get_current_state(actor_obj)
        for item in state["devices"]:
            if item["signature"] == sig:
                return item
        raise DeviceNotFoundError(f"device state not found: {sig}")

    def _read_model_states(self) -> dict[str, dict[str, Any]]:
        if self._model_source is None:
            raise ModelStateUnavailableError(
                "model state source is not configured on WorkOrderSystem"
            )
        try:
            raw = self._model_source.list_model_states()
            if isinstance(raw, Mapping):
                raw = raw.get("models")
            if raw is None or isinstance(raw, (str, bytes)):
                raise InvalidRequestError("model state source returned no model list")
            items = list(raw)
        except ModelStateUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001 - boundary of read-only adapter
            raise ModelStateUnavailableError(
                f"model state unavailable: {type(exc).__name__}: {exc}"
            ) from exc
        models: dict[str, dict[str, Any]] = {}
        try:
            for item in items:
                state = normalize_model_state(item)
                signature = state["signature"]
                if signature in models:
                    raise InvalidRequestError(
                        f"duplicate model signature in source: {signature!r}"
                    )
                models[signature] = state
        except Exception as exc:  # noqa: BLE001
            raise ModelStateUnavailableError(
                f"model state source returned invalid data: {type(exc).__name__}: {exc}"
            ) from exc
        return models

    def _build_device_state(
        self,
        data: dict[str, Any],
        model: dict[str, Any] | None,
        signature: str,
        now: datetime,
    ) -> dict[str, Any]:
        model_view = model if model is not None else model_state_unregistered(signature)
        observations = data["observations"].get(signature, [])
        raw_score = (
            compute_health_score(
                [item["severity"] for item in observations], self._policy.health
            )
            if observations
            else None
        )
        stale_reasons: list[str] = []
        if model is None:
            stale_reasons.append("model_not_registered")
        elif model["state"] == "training":
            stale_reasons.append("model_training")
        elif model["state"] == "artifacts_missing":
            stale_reasons.append("model_artifacts_missing")
        elif observations and observations[-1]["model_version"] != model["active_version"]:
            stale_reasons.append("model_version_changed")
        available = raw_score is not None and not stale_reasons
        stale = bool(stale_reasons) and raw_score is not None
        score = raw_score if available else None
        band = health_band_for(score, self._policy.health)
        health = {
            "available": available,
            "score": score,
            "band": band.value,
            "label": HEALTH_BAND_LABELS[band.value],
            "stale": stale,
            "stale_reasons": stale_reasons,
            "last_known_score": raw_score if not available and raw_score is not None else None,
            "observation_count": len(observations),
            "anomaly_count": sum(1 for item in observations if item["is_anomaly"]),
            "window_size": self._policy.health.window_size,
            "latest_observation": (
                self._public_observation(observations[-1]) if observations else None
            ),
        }
        alerts_all = [
            alert
            for alert in data["alerts"].values()
            if alert["device_signature"] == signature
        ]
        active_alerts = [
            alert for alert in alerts_all if alert["status"] in ACTIVE_ALERT_STATUSES
        ]
        latest_alert = alerts_all[-1] if alerts_all else None
        orders_all = [
            wo
            for wo in data["work_orders"].values()
            if wo["device_signature"] == signature
        ]
        active_orders = [
            wo for wo in orders_all if wo["status"] in ACTIVE_WORK_ORDER_STATUSES
        ]
        latest_order = orders_all[-1] if orders_all else None
        return {
            "signature": signature,
            "model": copy.deepcopy(model_view),
            "health": health,
            "alerts": {
                "active": [self._public_alert(alert, data) for alert in active_alerts],
                "active_count": len(active_alerts),
                "total_count": len(alerts_all),
                "latest": self._public_alert(latest_alert, data) if latest_alert else None,
            },
            "work_orders": {
                "active": [
                    self._public_work_order(wo, data, detail=False, now=now)
                    for wo in active_orders
                ],
                "active_count": len(active_orders),
                "total_count": len(orders_all),
                "latest": (
                    self._public_work_order(latest_order, data, detail=False, now=now)
                    if latest_order
                    else None
                ),
            },
            "status": band.value,
            "status_label": HEALTH_BAND_LABELS[band.value],
        }

    # ------------------------------------------------------- internal DTOs
    def _public_observation(self, observation: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "occurred_at",
            "is_anomaly",
            "anomaly_score",
            "threshold",
            "contamination",
            "model_version",
            "artifact_id",
            "severity",
            "grade",
            "alert_id",
            "stream_id",
            "input_kind",
            "provenance",
            "source_label",
        )
        return {key: copy.deepcopy(observation.get(key)) for key in keys}

    def _alert_public_fields(
        self, alert: dict[str, Any], data: dict[str, Any]
    ) -> dict[str, Any]:
        grade = alert["grade"]
        status = alert["status"]
        responsible = alert.get("responsible_employee_id")
        tech = data["technicians"].get(responsible or "")
        return {
            "id": alert["id"],
            "device_signature": alert["device_signature"],
            "grade": grade,
            "grade_label": GRADE_LABELS.get(grade, grade),
            "grade_rank": GRADE_RANK.get(grade, 0),
            "status": status,
            "status_label": ALERT_STATUS_LABELS.get(status, status),
            "is_active": status in ACTIVE_ALERT_STATUSES,
            "first_seen_at": alert["first_seen_at"],
            "last_seen_at": alert["last_seen_at"],
            "created_at": alert["created_at"],
            "updated_at": alert["updated_at"],
            "occurrences": alert["occurrences"],
            "max_grade": alert["max_grade"],
            "max_grade_label": GRADE_LABELS.get(alert["max_grade"], alert["max_grade"]),
            "latest_score": alert["latest_score"],
            "max_score": alert["max_score"],
            "threshold": alert["threshold"],
            "contamination": alert["contamination"],
            "model_version": alert["model_version"],
            "artifact_id": alert["artifact_id"],
            "responsible_employee_id": responsible,
            "responsible_name": tech["name"] if tech else None,
            "work_order_id": alert.get("work_order_id"),
            "acknowledged_by": copy.deepcopy(alert.get("acknowledged_by")),
            "acknowledged_at": alert.get("acknowledged_at"),
            "closed_by": copy.deepcopy(alert.get("closed_by")),
            "closed_at": alert.get("closed_at"),
            "resolution": copy.deepcopy(alert.get("resolution")),
            "source": copy.deepcopy(alert.get("source")),
        }

    def _public_alert(
        self, alert: dict[str, Any], data: dict[str, Any]
    ) -> dict[str, Any]:
        payload = self._alert_public_fields(alert, data)
        payload["history"] = copy.deepcopy(alert.get("history", []))
        return payload

    def _public_work_order(
        self,
        wo: dict[str, Any],
        data: dict[str, Any],
        *,
        detail: bool,
        now: datetime,
    ) -> dict[str, Any]:
        assignee = wo.get("assignee_employee_id")
        tech = data["technicians"].get(assignee or "")
        priority = wo["priority"]
        status = wo["status"]
        overdue = False
        if status in ACTIVE_WORK_ORDER_STATUSES:
            try:
                overdue = now > parse_iso_datetime(wo["due_at"], "due_at")
            except WorkOrderError:
                overdue = False
        summary = {
            "id": wo["id"],
            "title": wo["title"],
            "device_signature": wo["device_signature"],
            "priority": priority,
            "priority_label": PRIORITY_LABELS.get(priority, priority),
            "status": status,
            "status_label": WORK_ORDER_STATUS_LABELS.get(status, status),
            "is_active": status in ACTIVE_WORK_ORDER_STATUSES,
            "source": wo.get("source"),
            "source_alert_id": wo.get("source_alert_id"),
            "assignee_employee_id": assignee,
            "assignee_name": tech["name"] if tech else None,
            "created_at": wo["created_at"],
            "updated_at": wo["updated_at"],
            "due_at": wo["due_at"],
            "overdue": overdue,
            "record_count": len(wo.get("repair_records", [])),
            "reopen_count": wo.get("reopen_count", 0),
        }
        if not detail:
            return summary
        summary.update(
            {
                "description": wo.get("description", ""),
                "created_by": copy.deepcopy(wo.get("created_by")),
                "accepted_at": wo.get("accepted_at"),
                "completed_at": wo.get("completed_at"),
                "closed_at": wo.get("closed_at"),
                "cancelled_at": wo.get("cancelled_at"),
                "resolution_summary": wo.get("resolution_summary"),
                "cancel_reason": wo.get("cancel_reason"),
                "alert_context": copy.deepcopy(wo.get("alert_context")),
                "repair_records": [
                    self._public_repair_record(record)
                    for record in wo.get("repair_records", [])
                ],
                "history": copy.deepcopy(wo.get("history", [])),
            }
        )
        return summary

    def _public_repair_record(self, record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "work_order_id": record["work_order_id"],
            "kind": record["kind"],
            "kind_label": REPAIR_RECORD_KIND_LABELS.get(record["kind"], record["kind"]),
            "content": record["content"],
            "parts": copy.deepcopy(record.get("parts", [])),
            "author": copy.deepcopy(record.get("author")),
            "created_at": record["created_at"],
        }

    def _public_technician(
        self, record: dict[str, Any], data: dict[str, Any]
    ) -> dict[str, Any]:
        eid = record["employee_id"]
        load = self._technician_load(data, eid)
        return {
            "employee_id": eid,
            "name": record["name"],
            "role": ROLE_MAINTENANCE,
            "role_label": "维修人员",
            "department": record.get("department"),
            "skills": list(record.get("skills", [])),
            "on_duty": bool(record["on_duty"]),
            "active": bool(record["active"]),
            "max_open_work_orders": record["max_open_work_orders"],
            "active_work_order_count": load["work_orders"],
            "active_alert_count": load["alerts"],
            "load": load["total"],
            "available_for_assignment": bool(record["active"] and record["on_duty"])
            and load["total"] < record["max_open_work_orders"],
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
        }

    def _public_notification(
        self,
        record: dict[str, Any],
        actor: Actor,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        recipient = record.get("recipient_employee_id")
        tech = data["technicians"].get(recipient or "")
        return {
            "id": record["id"],
            "kind": record["kind"],
            "title": record["title"],
            "message": record["message"],
            "level": record["level"],
            "audience": record["audience"],
            "recipient_employee_id": recipient,
            "recipient_name": tech["name"] if tech else None,
            "alert_id": record.get("alert_id"),
            "work_order_id": record.get("work_order_id"),
            "device_signature": record.get("device_signature"),
            "created_at": record["created_at"],
            "read_by": list(record.get("read_by", [])),
            "read": actor.employee_id in record.get("read_by", []),
        }

    # --------------------------------------------------------- notifications
    def _notification_visible(self, record: dict[str, Any], actor: Actor) -> bool:
        if record["audience"] == "admins":
            return actor.role in ADMIN_ROLES
        return record.get("recipient_employee_id") == actor.employee_id

    def _notify(
        self,
        data: dict[str, Any],
        now_iso: str,
        *,
        kind: str,
        title: str,
        message: str,
        level: str,
        audience: str,
        recipient_employee_id: str | None = None,
        alert_id: str | None = None,
        work_order_id: str | None = None,
        device_signature: str | None = None,
    ) -> dict[str, Any]:
        nid = _next_id(data, "notification", "NT")
        record = {
            "id": nid,
            "kind": kind,
            "title": title,
            "message": message,
            "level": level,
            "audience": audience,
            "recipient_employee_id": recipient_employee_id,
            "alert_id": alert_id,
            "work_order_id": work_order_id,
            "device_signature": device_signature,
            "created_at": now_iso,
            "read_by": [],
        }
        data["notifications"][nid] = record
        return record

    def _notify_admins_or_technician(
        self,
        data: dict[str, Any],
        now_iso: str,
        *,
        recipient_employee_id: str | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if recipient_employee_id:
            return self._notify(
                data,
                now_iso,
                audience="technician",
                recipient_employee_id=recipient_employee_id,
                **kwargs,
            )
        return self._notify(data, now_iso, audience="admins", **kwargs)

    def _notify_alert_created(
        self, data: dict[str, Any], alert: dict[str, Any], now_iso: str
    ) -> None:
        grade_label = GRADE_LABELS[alert["grade"]]
        self._notify_admins_or_technician(
            data,
            now_iso,
            recipient_employee_id=alert.get("responsible_employee_id"),
            kind="alert_created",
            title="新告警：" + grade_label,
            message=(
                f"{alert['device_signature']} 出现{grade_label}告警，"
                f"异常分数 {alert['latest_score']}，阈值 {alert['threshold']}，"
                f"模型版本 v{alert['model_version']}。"
            ),
            level=self._alert_notification_level(alert["grade"]),
            alert_id=alert["id"],
            device_signature=alert["device_signature"],
        )

    def _notify_alert_escalation(
        self,
        data: dict[str, Any],
        alert: dict[str, Any],
        old_grade: str,
        now_iso: str,
    ) -> None:
        grade_label = GRADE_LABELS[alert["grade"]]
        self._notify_admins_or_technician(
            data,
            now_iso,
            recipient_employee_id=alert.get("responsible_employee_id"),
            kind="alert_escalated",
            title="告警升级：" + grade_label,
            message=(
                f"{alert['device_signature']} 告警由 {GRADE_LABELS.get(old_grade, old_grade)}"
                f" 升级为 {grade_label}，累计 {alert['occurrences']} 次。"
            ),
            level=self._alert_notification_level(alert["grade"]),
            alert_id=alert["id"],
            device_signature=alert["device_signature"],
        )

    def _notify_work_order_created(
        self, data: dict[str, Any], wo: dict[str, Any], now_iso: str
    ) -> None:
        recipient = wo.get("assignee_employee_id")
        self._notify_admins_or_technician(
            data,
            now_iso,
            recipient_employee_id=recipient,
            kind="work_order_created",
            title="新维修工单" if recipient else "新维修工单待派工",
            message=(
                f"{wo['id']} {wo['title']}（{PRIORITY_LABELS[wo['priority']]}）"
                f"设备 {wo['device_signature']}，"
                + (f"已分派给 {recipient}。" if recipient else "尚未分派，请安排维修人员。")
            ),
            level=self._priority_notification_level(wo["priority"]),
            work_order_id=wo["id"],
            device_signature=wo["device_signature"],
        )

    def _choose_technician(self, data: dict[str, Any]) -> str | None:
        candidates: list[tuple[int, str]] = []
        for eid, tech in data["technicians"].items():
            if not tech["active"] or not tech["on_duty"]:
                continue
            load = self._technician_load(data, eid)["total"]
            if load < tech["max_open_work_orders"]:
                candidates.append((load, eid))
        if not candidates:
            return None
        return min(candidates)[1]

    def _technician_load(self, data: dict[str, Any], employee_id: str) -> dict[str, int]:
        work_orders = sum(
            1
            for wo in data["work_orders"].values()
            if wo.get("assignee_employee_id") == employee_id
            and wo["status"] in ACTIVE_WORK_ORDER_STATUSES
        )
        alerts = sum(
            1
            for alert in data["alerts"].values()
            if alert.get("responsible_employee_id") == employee_id
            and alert["status"]
            in (AlertStatus.OPEN.value, AlertStatus.ACKNOWLEDGED.value)
        )
        return {"work_orders": work_orders, "alerts": alerts, "total": work_orders + alerts}

    def _require_active_technician(
        self, data: dict[str, Any], employee_id: str
    ) -> dict[str, Any]:
        record = data["technicians"].get(employee_id)
        if record is None:
            raise TechnicianNotFoundError(f"technician not found: {employee_id}")
        if not record["active"]:
            raise TechnicianUnavailableError(f"technician is inactive: {employee_id}")
        return record

    # ------------------------------------------------------------ utilities
    def _clean_parts(self, parts: Any) -> list[dict[str, Any]]:
        if parts is None:
            return []
        if not isinstance(parts, (list, tuple)):
            raise InvalidRequestError("parts must be an array")
        if len(parts) > MAX_PARTS:
            raise InvalidRequestError(
                f"parts must contain at most {MAX_PARTS} entries"
            )
        cleaned: list[dict[str, Any]] = []
        for index, part in enumerate(parts):
            if not isinstance(part, Mapping):
                raise InvalidRequestError(f"parts[{index}] must be an object")
            name = clean_single_line(
                part.get("name"),
                f"parts[{index}].name",
                min_len=1,
                max_len=MAX_PART_NAME_LENGTH,
            )
            if "quantity" not in part:
                raise InvalidRequestError(f"parts[{index}].quantity is required")
            quantity = require_positive_quantity(
                part.get("quantity"), f"parts[{index}].quantity"
            )
            unit = part.get("unit")
            if unit is not None:
                unit = clean_single_line(
                    unit,
                    f"parts[{index}].unit",
                    min_len=1,
                    max_len=MAX_PART_UNIT_LENGTH,
                )
            cleaned.append({"name": name, "quantity": quantity, "unit": unit})
        return cleaned

    def _later_timestamp(self, first: str, second: str) -> str:
        try:
            return (
                second
                if parse_iso_datetime(second, "second")
                >= parse_iso_datetime(first, "first")
                else first
            )
        except WorkOrderError:
            return second

    def _minutes_between(self, start: str, end: str) -> float:
        delta = parse_iso_datetime(end, "end") - parse_iso_datetime(start, "start")
        return delta.total_seconds() / 60.0

    @staticmethod
    def _alert_notification_level(grade: str) -> str:
        return "critical" if grade in ("high", "critical") else "warning"

    @staticmethod
    def _priority_notification_level(priority: str) -> str:
        if priority == "critical":
            return "critical"
        if priority == "high":
            return "warning"
        if priority == "medium":
            return "info"
        return "info"


__all__ = ["WorkOrderSystem", "default_storage_dir"]
