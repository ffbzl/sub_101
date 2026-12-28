from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from work_order import (  # noqa: E402
    AcquisitionSourceError,
    AlertNotFoundError,
    CorruptStoreError,
    DeviceNotFoundError,
    InvalidActorError,
    InvalidRequestError,
    InvalidStateTransitionError,
    ModelLayerStateSource,
    ModelStateUnavailableError,
    NotificationNotFoundError,
    PermissionDeniedError,
    StorageError,
    TechnicianExistsError,
    TechnicianNotFoundError,
    TechnicianUnavailableError,
    WorkOrderNotFoundError,
    WorkOrderSystem,
    Actor,
    HealthPolicy,
    MaintenancePolicy,
    ModelStateSource,
    normalize_model_state,
)

ADMIN = {
    "id": "u-admin",
    "name": "实验室管理员甲",
    "employee_id": "ADM-001",
    "role": "lab_admin",
}
ADMIN2 = {
    "id": "u-sys",
    "name": "系统管理员丙",
    "employee_id": "ADM-002",
    "role": "system_admin",
}
TECH = {
    "id": "u-tech",
    "name": "维修员乙",
    "employee_id": "MNT-001",
    "role": "maintenance",
}
TECH2 = {
    "id": "u-tech2",
    "name": "维修员丁",
    "employee_id": "MNT-002",
    "role": "maintenance",
}
TECH3 = {
    "id": "u-tech3",
    "name": "维修员戊",
    "employee_id": "MNT-003",
    "role": "maintenance",
}
SIG = "实验室设备-间歇精馏装置-M202210"


class ManualClock:
    def __init__(self) -> None:
        self.value = datetime(2026, 12, 28, 8, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs: float) -> datetime:
        self.value = self.value + timedelta(**kwargs)
        return self.value


def model_info(
    signature: str = SIG,
    *,
    status: str = "active",
    active_version: int | None = 1,
    versions: list[int] | None = None,
    threshold: float | None = 0.5,
    contamination: float | None = 0.05,
    feature_dim: int | None = 3,
    training_samples: int = 10,
) -> dict:
    if versions is None:
        versions = [active_version] if active_version is not None else []
    return {
        "signature": signature,
        "status": status,
        "feature_dim": feature_dim,
        "training_samples": training_samples,
        "active_version": active_version,
        "next_version": (max(versions) + 1) if versions else 1,
        "available_versions": list(versions),
        "threshold": threshold,
        "contamination": contamination,
        "created_at": "2026-12-28T07:00:00.000+00:00",
        "updated_at": "2026-12-28T07:00:00.000+00:00",
    }


class FakeModelSource:
    def __init__(self, models: list[dict] | None = None) -> None:
        self.models: object = (
            [model_info()] if models is None else models
        )
        self.calls = 0

    def list_model_states(self) -> object:
        self.calls += 1
        if isinstance(self.models, BaseException):
            raise self.models
        return copy.deepcopy(self.models)


class FakeHistorySource:
    def __init__(self, events: object, *, wrapper: bool = False) -> None:
        self._events = events
        self._wrapper = wrapper
        self.limits: list[int] = []

    def history(self, *, limit: int = 20) -> object:
        self.limits.append(limit)
        if isinstance(self._events, BaseException):
            raise self._events
        payload = copy.deepcopy(self._events)
        if self._wrapper:
            return {"ok": True, "events": payload, "size": len(payload)}
        return payload


def prediction_event(
    *,
    event_id: int = 1,
    signature: str = SIG,
    is_anomaly: bool = True,
    score: float = 0.56,
    threshold: float = 0.5,
    model_version: int = 1,
    occurred_at: str = "2026-12-28T08:00:00.000+00:00",
    stream_id: str = "stream-1",
    input_kind: str = "anomaly",
    provenance: str = "source_anomaly",
    source_label: int | None = 1,
) -> dict:
    return {
        "event_id": event_id,
        "occurred_at": occurred_at,
        "trigger": "scheduled" if input_kind == "normal" else "immediate_anomaly",
        "stream_id": stream_id,
        "signature": signature,
        "profile_id": "lab_batch_distillation",
        "source_run": "run-1",
        "window_start": 0,
        "window_end": 59,
        "window_timestamp": "08:00:00",
        "input_kind": input_kind,
        "provenance": provenance,
        "source_label": source_label,
        "outcome_kind": "prediction",
        "outcome": {
            "kind": "prediction",
            "signature": signature,
            "model_version": model_version,
            "artifact_id": f"{signature}_v{model_version}",
            "threshold": threshold,
            "contamination": 0.05,
            "predictions": [
                {"is_anomaly": is_anomaly, "anomaly_score": score}
            ],
        },
        "ok": True,
        "error": None,
        "feature_dim": 3,
    }


def training_event(*, event_id: int = 1, signature: str = SIG) -> dict:
    return {
        "event_id": event_id,
        "occurred_at": "2026-12-28T08:00:00.000+00:00",
        "trigger": "start_device",
        "stream_id": "stream-1",
        "signature": signature,
        "profile_id": "lab_batch_distillation",
        "source_run": "run-1",
        "window_start": 0,
        "window_end": 59,
        "window_timestamp": "08:00:00",
        "input_kind": "normal",
        "provenance": "normal_pool",
        "source_label": None,
        "outcome_kind": "training",
        "outcome": {
            "kind": "training",
            "signature": signature,
            "accepted_count": 1,
            "total_samples": 1,
            "feature_dim": 3,
        },
        "ok": True,
        "error": None,
        "feature_dim": 3,
    }


def error_event(*, event_id: int = 2, signature: str = SIG) -> dict:
    return {
        "event_id": event_id,
        "occurred_at": "2026-12-28T08:00:01.000+00:00",
        "trigger": "scheduled",
        "stream_id": "stream-1",
        "signature": signature,
        "profile_id": "lab_batch_distillation",
        "source_run": "run-1",
        "window_start": 0,
        "window_end": 59,
        "window_timestamp": "08:00:01",
        "input_kind": "normal",
        "provenance": "normal_pool",
        "source_label": None,
        "outcome_kind": "error",
        "outcome": None,
        "ok": False,
        "error": "ModelManagerClosedError: manager is closed",
        "feature_dim": 3,
    }


def new_service(
    directory: str,
    *,
    clock: ManualClock | None = None,
    models: list[dict] | None = None,
    policy: MaintenancePolicy | None = None,
    model_source: object | None = None,
) -> WorkOrderSystem:
    source = (
        FakeModelSource(models if models is not None else [model_info()])
        if model_source is None
        else model_source
    )
    return WorkOrderSystem(
        directory,
        model_source=source,  # type: ignore[arg-type]
        policy=policy,
        clock=clock or ManualClock(),
    )


def register_tech(svc: WorkOrderSystem, actor: dict = TECH, **overrides: object) -> dict:
    fields = {
        "employee_id": actor["employee_id"],
        "name": actor["name"],
        "department": "设备处",
        "skills": ["离心机", "液压"],
        "on_duty": True,
        "max_open_work_orders": 5,
    }
    fields.update(overrides)
    return svc.register_technician(ADMIN, **fields)  # type: ignore[arg-type]


class IngestionAndAlertTests(unittest.TestCase):
    def test_ingestion_updates_health_alert_occurrences_escalation_and_dedupe(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc)

            normal = svc.record_prediction(
                signature=SIG,
                is_anomaly=False,
                anomaly_score=0.45,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                occurred_at="2026-12-28T08:00:00.000+00:00",
                event_key="n1",
            )
            self.assertTrue(normal["accepted"])
            self.assertFalse(normal["duplicate"])
            self.assertEqual(normal["health"], {"score": 100.0, "band": "healthy", "label": "健康"})
            self.assertEqual(normal["alerts_created"], 0)
            self.assertEqual(normal["observations"][0]["severity"], 0.0)
            self.assertIsNone(normal["observations"][0]["alert"])

            clock.advance(minutes=1)
            first = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                occurred_at=clock().isoformat(),
                event_key="a1",
                input_kind="anomaly",
                provenance="source_anomaly",
                source_label=1,
            )
            self.assertEqual(first["alerts_created"], 1)
            self.assertEqual(first["alerts_updated"], 0)
            self.assertEqual(first["observations"][0]["grade"], "medium")
            self.assertEqual(first["health"]["score"], 71.3)
            self.assertEqual(first["health"]["band"], "watch")
            self.assertTrue(first["observations"][0]["alert"]["created"])

            duplicate = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                occurred_at=clock().isoformat(),
                event_key="a1",
            )
            self.assertFalse(duplicate["accepted"])
            self.assertTrue(duplicate["duplicate"])
            self.assertEqual(duplicate["ignored_reason"], "duplicate")
            self.assertEqual(duplicate["predictions_processed"], 0)
            self.assertEqual(duplicate["alerts_created"], 0)
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertEqual(alert["occurrences"], 1)
            self.assertEqual(alert["grade"], "medium")
            self.assertEqual(alert["grade_label"], "一般")
            self.assertEqual(alert["status"], "open")
            self.assertEqual(alert["responsible_employee_id"], "MNT-001")
            self.assertEqual(alert["responsible_name"], TECH["name"])
            self.assertEqual(alert["latest_score"], 0.56)
            self.assertEqual(alert["threshold"], 0.5)
            self.assertEqual(alert["model_version"], 1)
            self.assertEqual(alert["artifact_id"], SIG + "_v1")
            self.assertEqual(
                [entry["action"] for entry in alert["history"]],
                ["created", "auto_assigned"],
            )
            self.assertEqual(alert["source"]["input_kind"], "anomaly")
            self.assertEqual(alert["source"]["provenance"], "source_anomaly")
            self.assertEqual(alert["source"]["source_label"], 1)

            clock.advance(minutes=1)
            second = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.651,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                occurred_at=clock().isoformat(),
                event_key="a2",
            )
            self.assertTrue(second["accepted"])
            self.assertEqual(second["alerts_created"], 0)
            self.assertEqual(second["alerts_updated"], 1)
            self.assertTrue(second["observations"][0]["alert"]["escalated"])
            self.assertEqual(second["observations"][0]["alert"]["grade"], "critical")
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertEqual(alert["grade"], "critical")
            self.assertEqual(alert["grade_label"], "紧急")
            self.assertEqual(alert["max_grade"], "critical")
            self.assertEqual(alert["occurrences"], 2)
            self.assertEqual(alert["latest_score"], 0.651)
            self.assertEqual(alert["max_score"], 0.651)
            self.assertEqual(alert["history"][-1]["action"], "escalated")

            clock.advance(minutes=1)
            third = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.51,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                occurred_at=clock().isoformat(),
                event_key="a3",
            )
            self.assertEqual(third["alerts_updated"], 1)
            self.assertFalse(third["observations"][0]["alert"]["escalated"])
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertEqual(alert["grade"], "critical")
            self.assertEqual(alert["occurrences"], 3)
            self.assertEqual(alert["latest_score"], 0.51)

            clock.advance(minutes=1)
            recovered = svc.record_prediction(
                signature=SIG,
                is_anomaly=False,
                anomaly_score=0.9,  # normal flag is authoritative
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                occurred_at=clock().isoformat(),
                event_key="n2",
            )
            self.assertTrue(recovered["accepted"])
            self.assertEqual(recovered["alerts_created"], 0)
            self.assertEqual(recovered["alerts_updated"], 0)
            self.assertIsNone(recovered["observations"][0]["grade"])
            self.assertEqual(recovered["observations"][0]["severity"], 0.0)
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertEqual(alert["occurrences"], 3)
            self.assertEqual(svc.list_alerts(ADMIN)["total"], 1)

            tech_notifications = svc.list_notifications(TECH)
            self.assertEqual(
                [item["kind"] for item in tech_notifications["notifications"]],
                ["alert_escalated", "alert_created"],
            )
            self.assertEqual(tech_notifications["unread_count"], 2)
            admin_notifications = svc.list_notifications(ADMIN)
            self.assertEqual(admin_notifications["total"], 0)
            marker = tech_notifications["notifications"][0]["id"]
            marked = svc.mark_notification_read(TECH, marker)
            self.assertTrue(marked["read"])
            self.assertEqual(svc.list_notifications(TECH)["unread_count"], 1)

            state = svc.get_device_state(ADMIN, SIG)
            self.assertEqual(state["health"]["observation_count"], 5)
            self.assertEqual(state["health"]["anomaly_count"], 3)
            self.assertTrue(state["health"]["available"])
            self.assertFalse(state["health"]["stale"])
            self.assertEqual(state["alerts"]["active_count"], 1)
            self.assertEqual(state["alerts"]["latest"]["id"], "AL-000001")
            self.assertEqual(state["status"], state["health"]["band"])

    def test_training_failed_and_malformed_events_do_not_change_health(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            models = [model_info(SIG, status="training", active_version=None, versions=[], threshold=None, contamination=None)]
            svc = new_service(temporary, models=models)
            training = svc.ingest_acquisition_event(training_event())
            self.assertFalse(training["accepted"])
            self.assertEqual(training["ignored_reason"], "training_no_prediction")
            failed = svc.ingest_acquisition_event(error_event())
            self.assertFalse(failed["accepted"])
            self.assertEqual(failed["ignored_reason"], "model_call_failed")
            self.assertIn("ModelManagerClosedError", failed["ignored_detail"])
            self.assertEqual(svc.list_alerts(ADMIN)["total"], 0)
            self.assertEqual(svc.get_statistics(ADMIN)["totals"]["repair_records"], 0)

            store_before = Path(svc.store_path).read_text(encoding="utf-8")
            bad_events = []
            missing_outcome = prediction_event()
            missing_outcome["outcome"] = None
            bad_events.append(missing_outcome)
            wrong_kind = prediction_event()
            wrong_kind["outcome"]["kind"] = "training"
            bad_events.append(wrong_kind)
            mismatched = prediction_event()
            mismatched["outcome"]["signature"] = "other"
            bad_events.append(mismatched)
            bad_contamination = prediction_event()
            bad_contamination["outcome"]["contamination"] = 0.9
            bad_events.append(bad_contamination)
            empty_predictions = prediction_event()
            empty_predictions["outcome"]["predictions"] = []
            bad_events.append(empty_predictions)
            bad_flag = prediction_event()
            bad_flag["outcome"]["predictions"] = [{"is_anomaly": 1, "anomaly_score": 0.6}]
            bad_events.append(bad_flag)
            bad_ok = prediction_event()
            bad_ok["ok"] = "yes"
            bad_events.append(bad_ok)
            bad_time = prediction_event()
            bad_time["occurred_at"] = "not-a-time"
            bad_events.append(bad_time)
            for index, event in enumerate(bad_events):
                with self.subTest(index=index):
                    with self.assertRaises(InvalidRequestError):
                        svc.ingest_acquisition_event(event)
            self.assertEqual(Path(svc.store_path).read_text(encoding="utf-8"), store_before)
            state = svc.get_current_state(ADMIN)
            training_device = next(d for d in state["devices"] if d["signature"] == SIG)
            self.assertEqual(training_device["health"]["observation_count"], 0)
            self.assertFalse(training_device["health"]["available"])
            self.assertEqual(training_device["health"]["stale_reasons"], ["model_training"])
            self.assertEqual(training_device["model"]["state"], "training")

    def test_sync_accepts_engine_and_client_shapes_and_reports_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary)
            register_tech(svc)
            events = [
                training_event(event_id=1),
                prediction_event(event_id=2, is_anomaly=False, score=0.45, input_kind="normal", provenance="normal_pool", source_label=None),
                prediction_event(event_id=3, is_anomaly=True, score=0.56),
                prediction_event(event_id=3, is_anomaly=True, score=0.56),  # in-batch duplicate
            ]
            source = FakeHistorySource(events)
            first = svc.sync_from_acquisition(source, limit=10)
            self.assertEqual(source.limits, [10])
            self.assertEqual(first["source_events"], 4)
            self.assertEqual(first["accepted_events"], 2)
            self.assertEqual(first["duplicate_events"], 1)
            self.assertEqual(first["ignored_events"], 1)
            self.assertEqual(first["ignored_reasons"], {"training_no_prediction": 1})
            self.assertEqual(first["predictions_processed"], 2)
            self.assertEqual(first["alerts_created"], 1)
            self.assertEqual(first["alerts_updated"], 0)

            second = svc.sync_from_acquisition(source, limit=20)
            self.assertEqual(second["source_events"], 4)
            self.assertEqual(second["accepted_events"], 0)
            self.assertEqual(second["duplicate_events"], 3)
            self.assertEqual(second["ignored_events"], 1)
            self.assertEqual(second["predictions_processed"], 0)
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertEqual(alert["occurrences"], 1)

            wrapped = FakeHistorySource(
                [prediction_event(event_id=4, is_anomaly=False, score=0.46, input_kind="normal", provenance="normal_pool", source_label=None)],
                wrapper=True,
            )
            third = svc.sync_from_acquisition(wrapped)
            self.assertEqual(third["accepted_events"], 1)
            self.assertEqual(third["predictions_processed"], 1)

            with self.assertRaises(InvalidRequestError):
                svc.sync_from_acquisition(object())
            with self.assertRaises(InvalidRequestError):
                svc.sync_from_acquisition(source, limit=0)
            with self.assertRaises(AcquisitionSourceError):
                svc.sync_from_acquisition(FakeHistorySource(RuntimeError("host down")))
            with self.assertRaises(AcquisitionSourceError):
                svc.sync_from_acquisition(FakeHistorySource("not-a-list"))

            class NotOkSource:
                def history(self, *, limit: int = 20) -> dict:
                    return {"ok": False, "error": "unreachable"}

            with self.assertRaises(AcquisitionSourceError):
                svc.sync_from_acquisition(NotOkSource())


class WorkOrderLifecycleTests(unittest.TestCase):
    def test_manual_work_order_full_lifecycle_permissions_and_audit(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc, TECH)
            register_tech(svc, TECH2)

            with self.assertRaises(PermissionDeniedError):
                svc.create_work_order(
                    TECH, signature=SIG, title="维修人员不能直接建单"
                )

            created = svc.create_work_order(
                ADMIN,
                signature=SIG,
                title="更换离心机主轴轴承",
                description="运行异响，\r\n疑似轴承磨损。",
                priority="high",
            )
            self.assertEqual(created["id"], "WO-000001")
            self.assertEqual(created["status"], "open")
            self.assertEqual(created["status_label"], "待派工")
            self.assertEqual(created["priority"], "high")
            self.assertEqual(created["priority_label"], "高")
            self.assertTrue(created["is_active"])
            self.assertEqual(created["source"], "manual")
            self.assertIsNone(created["source_alert_id"])
            self.assertIsNone(created["assignee_employee_id"])
            self.assertIsNone(created["assignee_name"])
            self.assertEqual(created["description"], "运行异响，\n疑似轴承磨损。")
            self.assertEqual(created["created_at"], "2026-12-28T08:00:00.000+00:00")
            self.assertEqual(created["due_at"], "2026-12-28T16:00:00.000+00:00")
            self.assertFalse(created["overdue"])
            self.assertEqual(created["created_by"], Actor.from_mapping(ADMIN).to_dict())
            self.assertEqual(created["repair_records"], [])
            self.assertEqual(created["history"][0]["action"], "created")
            self.assertEqual(created["history"][0]["status"], "open")
            self.assertIsNone(created["alert_context"])
            self.assertEqual(
                created["device_signature"], SIG
            )
            self.assertEqual(svc.list_alerts(ADMIN)["total"], 0)

            admin_notes = svc.list_notifications(ADMIN)
            self.assertEqual(admin_notes["unread_count"], 1)
            self.assertEqual(admin_notes["notifications"][0]["kind"], "work_order_created")
            self.assertEqual(admin_notes["notifications"][0]["audience"], "admins")
            self.assertIsNone(admin_notes["notifications"][0]["recipient_employee_id"])

            clock.advance(minutes=5)
            assigned = svc.assign_work_order(ADMIN, "WO-000001", TECH["employee_id"])
            self.assertEqual(assigned["status"], "assigned")
            self.assertEqual(assigned["assignee_employee_id"], TECH["employee_id"])
            self.assertEqual(assigned["assignee_name"], TECH["name"])
            self.assertEqual(assigned["history"][-1]["action"], "assigned")
            self.assertEqual(svc.list_notifications(TECH)["unread_count"], 1)
            self.assertEqual(
                svc.list_notifications(TECH)["notifications"][0]["kind"],
                "work_order_assigned",
            )
            self.assertEqual(svc.list_notifications(TECH2)["total"], 0)

            # Same-assignee assignment is a no-op.
            same = svc.assign_work_order(ADMIN, "WO-000001", TECH["employee_id"])
            self.assertEqual(same["updated_at"], assigned["updated_at"])

            with self.assertRaises(PermissionDeniedError):
                svc.accept_work_order(ADMIN, "WO-000001")
            with self.assertRaises(PermissionDeniedError):
                svc.accept_work_order(TECH2, "WO-000001")
            with self.assertRaises(PermissionDeniedError):
                svc.complete_work_order(
                    TECH2, "WO-000001", resolution_summary="非本人不能完成"
                )

            clock.advance(minutes=5)
            accepted = svc.accept_work_order(TECH, "WO-000001")
            self.assertEqual(accepted["status"], "in_progress")
            self.assertEqual(accepted["accepted_at"], "2026-12-28T08:10:00.000+00:00")
            self.assertEqual(accepted["history"][-1]["action"], "accepted")
            accepted_again = svc.accept_work_order(TECH, "WO-000001")
            self.assertEqual(accepted_again["accepted_at"], accepted["accepted_at"])
            self.assertEqual(len(accepted_again["history"]), len(accepted["history"]))

            clock.advance(minutes=20)
            note = svc.add_repair_record(
                TECH,
                "WO-000001",
                content="拆机检查，确认主轴轴承磨损。",
                kind="diagnosis",
            )
            self.assertEqual(note["id"], "RR-000001")
            self.assertEqual(note["kind"], "diagnosis")
            self.assertEqual(note["kind_label"], "故障诊断")
            self.assertEqual(note["author"], Actor.from_mapping(TECH).to_dict())
            self.assertEqual(note["parts"], [])
            self.assertEqual(note["created_at"], "2026-12-28T08:30:00.000+00:00")

            part_record = svc.add_repair_record(
                TECH,
                "WO-000001",
                content="更换同型号轴承并补充润滑脂。",
                kind="part_replacement",
                parts=[
                    {"name": "轴承 6205", "quantity": 2, "unit": "件"},
                    {"name": "润滑脂", "quantity": 0.5, "unit": "kg"},
                ],
            )
            self.assertEqual(part_record["id"], "RR-000002")
            self.assertEqual(part_record["kind_label"], "备件更换")
            self.assertEqual(len(part_record["parts"]), 2)
            self.assertEqual(part_record["parts"][0]["quantity"], 2)
            self.assertEqual(part_record["parts"][1]["quantity"], 0.5)

            with self.assertRaises(PermissionDeniedError):
                svc.add_repair_record(TECH2, "WO-000001", content="非负责人记录")
            with self.assertRaises(InvalidRequestError):
                svc.add_repair_record(
                    TECH, "WO-000001", content="缺少备件清单", kind="part_replacement"
                )
            with self.assertRaises(InvalidRequestError):
                svc.add_repair_record(
                    TECH,
                    "WO-000001",
                    content="数量非法",
                    parts=[{"name": "轴承", "quantity": 0}],
                )
            admin_note = svc.add_repair_record(
                ADMIN, "WO-000001", content="管理员现场复核备注。"
            )
            self.assertEqual(admin_note["id"], "RR-000003")
            self.assertEqual(admin_note["kind"], "note")

            clock.advance(minutes=10)
            completed = svc.complete_work_order(
                TECH,
                "WO-000001",
                resolution_summary="更换轴承并润滑后空载试运行 20 分钟，异响消失。",
            )
            self.assertEqual(completed["status"], "completed")
            self.assertEqual(completed["status_label"], "待验收")
            self.assertEqual(completed["completed_at"], "2026-12-28T08:40:00.000+00:00")
            self.assertEqual(completed["record_count"], 3)
            self.assertEqual(len(completed["repair_records"]), 3)
            self.assertEqual(completed["history"][-1]["action"], "completed")
            self.assertIn(
                "work_order_completed",
                [item["kind"] for item in svc.list_notifications(ADMIN)["notifications"]],
            )

            with self.assertRaises(InvalidStateTransitionError):
                svc.accept_work_order(TECH, "WO-000001")
            with self.assertRaises(InvalidStateTransitionError):
                svc.add_repair_record(TECH, "WO-000001", content="完成后不能再写")
            with self.assertRaises(InvalidStateTransitionError):
                svc.complete_work_order(TECH, "WO-000001", resolution_summary="重复完成")

            clock.advance(minutes=1)
            reopened = svc.reopen_work_order(
                ADMIN, "WO-000001", reason="验收时仍有轻微异响，请复查"
            )
            self.assertEqual(reopened["status"], "in_progress")
            self.assertIsNone(reopened["completed_at"])
            self.assertEqual(reopened["reopen_count"], 1)
            self.assertEqual(reopened["history"][-1]["action"], "reopened")
            self.assertIn(
                "work_order_reopened",
                [item["kind"] for item in svc.list_notifications(TECH)["notifications"]],
            )

            clock.advance(minutes=14)
            completed_again = svc.complete_work_order(
                TECH, "WO-000001", resolution_summary="重新校准同轴度后复测正常。"
            )
            self.assertEqual(completed_again["status"], "completed")
            self.assertEqual(completed_again["completed_at"], "2026-12-28T08:55:00.000+00:00")

            clock.advance(minutes=5)
            closed = svc.verify_work_order(ADMIN, "WO-000001", note="复测通过，验收关闭")
            self.assertEqual(closed["status"], "closed")
            self.assertEqual(closed["status_label"], "已关闭")
            self.assertEqual(closed["closed_at"], "2026-12-28T09:00:00.000+00:00")
            self.assertFalse(closed["is_active"])
            self.assertFalse(closed["overdue"])
            self.assertEqual(
                [entry["action"] for entry in closed["history"]],
                [
                    "created",
                    "assigned",
                    "accepted",
                    "completed",
                    "reopened",
                    "completed",
                    "verified_closed",
                ],
            )
            self.assertEqual(
                closed["history"][-1]["by"], Actor.from_mapping(ADMIN).to_dict()
            )
            self.assertIn(
                "work_order_closed",
                [item["kind"] for item in svc.list_notifications(TECH)["notifications"]],
            )

            with self.assertRaises(InvalidStateTransitionError):
                svc.verify_work_order(ADMIN, "WO-000001")
            with self.assertRaises(InvalidStateTransitionError):
                svc.reopen_work_order(ADMIN, "WO-000001", reason="已关闭不能再重开")
            with self.assertRaises(InvalidStateTransitionError):
                svc.cancel_work_order(ADMIN, "WO-000001", reason="已关闭不能取消")
            with self.assertRaises(InvalidStateTransitionError):
                svc.add_repair_record(ADMIN, "WO-000001", content="关闭后不可写")
            with self.assertRaises(InvalidStateTransitionError):
                svc.assign_work_order(ADMIN, "WO-000001", TECH["employee_id"])

            # DTOs are detached copies; mutating them must not change the store.
            detail = svc.get_work_order(ADMIN, "WO-000001")
            detail["title"] = "tampered"
            detail["repair_records"].append({"id": "fake"})
            detail["history"].clear()
            fresh = svc.get_work_order(ADMIN, "WO-000001")
            self.assertEqual(fresh["title"], "更换离心机主轴轴承")
            self.assertEqual(len(fresh["repair_records"]), 3)
            self.assertEqual(len(fresh["history"]), 7)

            listed = svc.list_work_orders(ADMIN, status="closed")
            self.assertEqual(listed["total"], 1)
            self.assertEqual(listed["returned"], 1)
            self.assertEqual(listed["limit"], 100)
            self.assertNotIn("repair_records", listed["work_orders"][0])
            self.assertEqual(listed["work_orders"][0]["record_count"], 3)
            self.assertEqual(
                svc.list_work_orders(ADMIN, assignee=TECH["employee_id"])["total"], 1
            )
            self.assertEqual(svc.list_work_orders(ADMIN, priority="high")["total"], 1)
            self.assertEqual(svc.list_work_orders(ADMIN, active_only=True)["total"], 0)
            self.assertEqual(svc.list_work_orders(TECH, limit=1)["returned"], 1)
            with self.assertRaises(InvalidRequestError):
                svc.list_work_orders(ADMIN, status="unknown")
            with self.assertRaises(InvalidRequestError):
                svc.list_work_orders(ADMIN, limit=0)
            with self.assertRaises(WorkOrderNotFoundError):
                svc.get_work_order(ADMIN, "WO-999999")

    def test_claim_cancel_notifications_and_overdue(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc, TECH)
            register_tech(svc, TECH2)
            wo = svc.create_work_order(
                ADMIN,
                signature="设备-B",
                title="检查冷却回路",
                priority="low",
                description=None,
            )
            self.assertEqual(wo["priority_label"], "低")
            self.assertEqual(wo["description"], "")
            self.assertEqual(wo["due_at"], "2026-12-31T08:00:00.000+00:00")
            with self.assertRaises(PermissionDeniedError):
                svc.claim_work_order(ADMIN, wo["id"])

            claimed = svc.claim_work_order(TECH, wo["id"])
            self.assertEqual(claimed["status"], "assigned")
            self.assertEqual(claimed["assignee_employee_id"], TECH["employee_id"])
            self.assertEqual(claimed["history"][-1]["action"], "claimed")
            with self.assertRaises(InvalidStateTransitionError):
                svc.claim_work_order(TECH2, wo["id"])

            # Overdue is computed against the injected clock and cleared on cancel.
            clock.advance(days=4)
            overdue = svc.get_work_order(ADMIN, wo["id"])
            self.assertTrue(overdue["overdue"])
            cancelled = svc.cancel_work_order(
                ADMIN, wo["id"], reason="设备已由实验室自行修复"
            )
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertEqual(cancelled["cancel_reason"], "设备已由实验室自行修复")
            self.assertEqual(
                cancelled["cancelled_at"], "2027-01-01T08:00:00.000+00:00"
            )
            self.assertFalse(cancelled["overdue"])
            self.assertFalse(cancelled["is_active"])
            with self.assertRaises(InvalidStateTransitionError):
                svc.cancel_work_order(ADMIN, wo["id"], reason="重复取消")
            with self.assertRaises(InvalidStateTransitionError):
                svc.assign_work_order(ADMIN, wo["id"], TECH2["employee_id"])
            with self.assertRaises(InvalidStateTransitionError):
                svc.add_repair_record(ADMIN, wo["id"], content="取消后不可写")
            with self.assertRaises(WorkOrderNotFoundError):
                svc.accept_work_order(TECH, "WO-404")
            with self.assertRaises(InvalidRequestError):
                svc.cancel_work_order(ADMIN, wo["id"], reason="   ")
            self.assertIn(
                "work_order_cancelled",
                [item["kind"] for item in svc.list_notifications(TECH)["notifications"]],
            )
            with self.assertRaises(InvalidStateTransitionError):
                svc.complete_work_order(
                    TECH, wo["id"], resolution_summary="已完成但要取消状态不合规"
                )


class AlertConversionTests(unittest.TestCase):
    def test_alert_ack_resolve_dismiss_and_conversion_cycle(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc, TECH)
            register_tech(svc, TECH2)
            first = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                event_key="al1",
            )
            self.assertEqual(first["alerts_created"], 1)
            alert_id = "AL-000001"

            with self.assertRaises(PermissionDeniedError):
                svc.create_work_order_from_alert(TECH, alert_id)
            acknowledged = svc.acknowledge_alert(ADMIN, alert_id, note="已通知值班人员")
            self.assertEqual(acknowledged["status"], "acknowledged")
            self.assertEqual(acknowledged["status_label"], "已确认")
            self.assertEqual(acknowledged["acknowledged_by"], Actor.from_mapping(ADMIN).to_dict())
            acknowledged_again = svc.acknowledge_alert(ADMIN, alert_id)
            self.assertEqual(acknowledged_again["acknowledged_at"], acknowledged["acknowledged_at"])
            self.assertEqual(len(acknowledged_again["history"]), len(acknowledged["history"]))

            reassigned_alert = svc.assign_alert(ADMIN, alert_id, TECH2["employee_id"])
            self.assertEqual(reassigned_alert["responsible_employee_id"], TECH2["employee_id"])
            self.assertEqual(reassigned_alert["responsible_name"], TECH2["name"])
            self.assertEqual(reassigned_alert["history"][-1]["action"], "assigned")
            self.assertEqual(
                svc.list_notifications(TECH2)["notifications"][0]["kind"],
                "alert_assigned",
            )
            with self.assertRaises(TechnicianNotFoundError):
                svc.assign_alert(ADMIN, alert_id, "MNT-999")

            clock.advance(minutes=1)
            wo = svc.create_work_order_from_alert(ADMIN, alert_id)
            self.assertEqual(wo["id"], "WO-000001")
            self.assertEqual(wo["status"], "assigned")
            self.assertEqual(wo["assignee_employee_id"], TECH2["employee_id"])
            self.assertEqual(wo["priority"], "medium")
            self.assertEqual(wo["source"], "alert")
            self.assertEqual(wo["source_alert_id"], alert_id)
            self.assertEqual(wo["device_signature"], SIG)
            self.assertTrue(wo["title"].startswith(SIG))
            self.assertIn(alert_id, wo["description"])
            self.assertEqual(wo["alert_context"]["alert_id"], alert_id)
            self.assertEqual(wo["alert_context"]["grade"], "medium")
            self.assertEqual(wo["alert_context"]["occurrences"], 1)
            self.assertEqual(wo["due_at"], "2026-12-29T08:01:00.000+00:00")
            converted_alert = svc.get_alert(ADMIN, alert_id)
            self.assertEqual(converted_alert["status"], "converted")
            self.assertEqual(converted_alert["work_order_id"], "WO-000001")
            self.assertEqual(converted_alert["history"][-1]["action"], "converted")

            same = svc.create_work_order_from_alert(ADMIN, alert_id)
            self.assertEqual(same["id"], "WO-000001")
            self.assertEqual(svc.list_work_orders(ADMIN)["total"], 1)
            with self.assertRaises(InvalidStateTransitionError):
                svc.acknowledge_alert(ADMIN, alert_id)
            with self.assertRaises(InvalidStateTransitionError):
                svc.assign_alert(ADMIN, alert_id, TECH["employee_id"])
            with self.assertRaises(InvalidStateTransitionError):
                svc.resolve_alert(ADMIN, alert_id, note="已转工单应走关闭流程")
            with self.assertRaises(InvalidStateTransitionError):
                svc.dismiss_alert(ADMIN, alert_id, reason="已转工单不能直接忽略")

            cancelled = svc.cancel_work_order(ADMIN, "WO-000001", reason="误报，无需维修")
            self.assertEqual(cancelled["status"], "cancelled")
            reopened_alert = svc.get_alert(ADMIN, alert_id)
            self.assertEqual(reopened_alert["status"], "open")
            self.assertIsNone(reopened_alert["work_order_id"])
            self.assertIn("work_order_cancelled", reopened_alert["history"][-1]["action"])

            second_wo = svc.create_work_order_from_alert(
                ADMIN, alert_id, assignee_employee_id=TECH["employee_id"]
            )
            self.assertEqual(second_wo["id"], "WO-000002")
            self.assertEqual(second_wo["assignee_employee_id"], TECH["employee_id"])
            svc.accept_work_order(TECH, "WO-000002")
            svc.add_repair_record(TECH, "WO-000002", content="已复位传感器")
            svc.complete_work_order(TECH, "WO-000002", resolution_summary="复位后恢复正常")
            closed = svc.verify_work_order(ADMIN, "WO-000002", note="确认恢复")
            self.assertEqual(closed["status"], "closed")
            resolved_alert = svc.get_alert(ADMIN, alert_id)
            self.assertEqual(resolved_alert["status"], "resolved")
            self.assertEqual(resolved_alert["work_order_id"], "WO-000002")
            self.assertEqual(resolved_alert["closed_by"], Actor.from_mapping(ADMIN).to_dict())
            self.assertEqual(resolved_alert["resolution"]["kind"], "work_order_closed")
            self.assertEqual(resolved_alert["resolution"]["work_order_id"], "WO-000002")
            self.assertEqual(resolved_alert["history"][-1]["action"], "resolved_by_work_order")

            clock.advance(minutes=10)
            second_alert_result = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.7,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                event_key="al2",
            )
            self.assertEqual(second_alert_result["alerts_created"], 1)
            self.assertEqual(second_alert_result["observations"][0]["alert"]["id"], "AL-000002")

            with self.assertRaises(InvalidRequestError):
                svc.dismiss_alert(ADMIN, "AL-000002", reason="  ")
            with self.assertRaises(PermissionDeniedError):
                svc.dismiss_alert(TECH, "AL-000002", reason="无权忽略")
            dismissed = svc.dismiss_alert(ADMIN, "AL-000002", reason="确认为误报")
            self.assertEqual(dismissed["status"], "dismissed")
            self.assertEqual(dismissed["resolution"], {"kind": "dismissed", "note": "确认为误报"})
            with self.assertRaises(InvalidStateTransitionError):
                svc.resolve_alert(ADMIN, "AL-000002", note="已忽略")
            with self.assertRaises(AlertNotFoundError):
                svc.get_alert(ADMIN, "AL-999999")

            third_alert = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.51,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                event_key="al3",
            )
            self.assertEqual(third_alert["observations"][0]["alert"]["id"], "AL-000003")
            manually_resolved = svc.resolve_alert(
                ADMIN, "AL-000003", note="现场确认已恢复正常"
            )
            self.assertEqual(manually_resolved["status"], "resolved")
            self.assertEqual(
                manually_resolved["resolution"],
                {"kind": "manual_resolved", "note": "现场确认已恢复正常"},
            )
            with self.assertRaises(PermissionDeniedError):
                svc.resolve_alert(TECH, "AL-000002")
            self.assertEqual(svc.list_alerts(ADMIN)["total"], 3)
            self.assertEqual(svc.list_alerts(ADMIN, active_only=True)["total"], 0)
            self.assertEqual(svc.list_alerts(ADMIN, status="resolved")["total"], 2)
            self.assertEqual(svc.list_alerts(ADMIN, grade="critical")["total"], 1)
            with self.assertRaises(InvalidRequestError):
                svc.list_alerts(ADMIN, grade="urgent")


class TechnicianRosterTests(unittest.TestCase):
    def test_auto_assignment_roster_updates_and_deactivation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary)
            with self.assertRaises(PermissionDeniedError):
                svc.register_technician(
                    TECH, employee_id="MNT-001", name="维修员乙"
                )
            with self.assertRaises(InvalidRequestError):
                svc.register_technician(
                    ADMIN, employee_id="!", name="非法工号"
                )
            created = register_tech(svc, TECH)
            self.assertEqual(created["employee_id"], "MNT-001")
            self.assertEqual(created["role"], "maintenance")
            self.assertEqual(created["role_label"], "维修人员")
            self.assertTrue(created["active"])
            self.assertTrue(created["on_duty"])
            self.assertEqual(created["load"], 0)
            self.assertTrue(created["available_for_assignment"])
            with self.assertRaises(TechnicianExistsError):
                register_tech(svc, TECH)
            register_tech(svc, TECH2, on_duty=True)
            register_tech(svc, TECH3, on_duty=False)

            updated = svc.update_technician(
                ADMIN,
                "MNT-003",
                name="维修员戊（夜班）",
                department=None,
                skills=["电气"],
                max_open_work_orders=2,
            )
            self.assertEqual(updated["name"], "维修员戊（夜班）")
            self.assertIsNone(updated["department"])
            self.assertEqual(updated["skills"], ["电气"])
            self.assertEqual(updated["max_open_work_orders"], 2)
            self.assertFalse(updated["available_for_assignment"])
            with self.assertRaises(TechnicianNotFoundError):
                svc.update_technician(ADMIN, "MNT-999", name="无此人")
            with self.assertRaises(PermissionDeniedError):
                svc.update_technician(TECH, "MNT-001", name="无权修改")
            self.assertEqual(svc.list_technicians(TECH)["total"], 3)

            first = svc.record_prediction(
                signature="设备-A",
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-A_v1",
                contamination=0.05,
                event_key="r1",
            )
            self.assertEqual(first["alerts_created"], 1)
            alert_a = svc.get_alert(ADMIN, "AL-000001")
            # Ties go to the lexicographically smaller employee_id among on-duty staff.
            self.assertEqual(alert_a["responsible_employee_id"], "MNT-001")
            self.assertEqual(
                svc.list_notifications(TECH)["notifications"][0]["kind"],
                "alert_created",
            )
            second = svc.record_prediction(
                signature="设备-B",
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-B_v1",
                contamination=0.05,
                event_key="r2",
            )
            alert_b = svc.get_alert(ADMIN, "AL-000002")
            self.assertEqual(alert_b["responsible_employee_id"], "MNT-002")

            # Reassign A to MNT-002, then B (unrelated) and a new alert C are routed by load.
            svc.assign_alert(ADMIN, "AL-000001", "MNT-002")
            third = svc.record_prediction(
                signature="设备-C",
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-C_v1",
                contamination=0.05,
                event_key="r3",
            )
            self.assertEqual(
                svc.get_alert(ADMIN, third["observations"][0]["alert"]["id"])[
                    "responsible_employee_id"
                ],
                "MNT-001",
            )
            technicians = {
                item["employee_id"]: item
                for item in svc.list_technicians(ADMIN)["technicians"]
            }
            self.assertEqual(technicians["MNT-001"]["active_alert_count"], 1)
            self.assertEqual(technicians["MNT-002"]["active_alert_count"], 2)
            self.assertEqual(technicians["MNT-002"]["load"], 2)
            self.assertEqual(technicians["MNT-003"]["load"], 0)
            self.assertFalse(technicians["MNT-003"]["available_for_assignment"])

            with self.assertRaises(TechnicianUnavailableError):
                svc.update_technician(ADMIN, "MNT-002", active=False)
            retired_third = svc.update_technician(ADMIN, "MNT-003", active=False)
            self.assertFalse(retired_third["active"])
            with self.assertRaises(TechnicianUnavailableError):
                svc.assign_alert(ADMIN, "AL-000003", "MNT-003")
            svc.dismiss_alert(ADMIN, "AL-000001", reason="测试关闭")
            svc.dismiss_alert(ADMIN, "AL-000002", reason="测试关闭")
            svc.dismiss_alert(ADMIN, third["observations"][0]["alert"]["id"], reason="测试关闭")
            retired = svc.update_technician(ADMIN, "MNT-002", active=False)
            self.assertFalse(retired["active"])
            self.assertFalse(retired["available_for_assignment"])
            reactivated = svc.update_technician(
                ADMIN, "MNT-003", active=True, on_duty=True
            )
            self.assertTrue(reactivated["available_for_assignment"])
            self.assertEqual(reactivated["load"], 0)

    def test_policy_can_disable_auto_assignment_and_custom_health_window(self) -> None:
        policy = MaintenancePolicy(
            auto_assign_alerts=False,
            health=HealthPolicy(window_size=3),
        )
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, policy=policy)
            register_tech(svc, TECH)
            self.assertFalse(svc.get_policy()["auto_assign_alerts"])
            results = []
            for index in range(4):
                results.append(
                    svc.record_prediction(
                        signature="设备-A",
                        is_anomaly=index != 3,
                        anomaly_score=0.56 if index != 3 else 0.4,
                        threshold=0.5,
                        model_version=1,
                        artifact_id="设备-A_v1",
                        contamination=0.05,
                        event_key=f"c{index}",
                    )
                )
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertIsNone(alert["responsible_employee_id"])
            self.assertEqual(
                svc.list_notifications(ADMIN)["notifications"][0]["kind"],
                "alert_created",
            )
            self.assertEqual(svc.list_notifications(TECH)["total"], 0)
            converted = svc.create_work_order_from_alert(ADMIN, "AL-000001")
            self.assertEqual(converted["status"], "open")
            self.assertIsNone(converted["assignee_employee_id"])
            self.assertEqual(
                svc.list_notifications(ADMIN)["notifications"][0]["title"],
                "新维修工单待派工",
            )
            state = svc.get_device_state(ADMIN, "设备-A")
            self.assertEqual(state["health"]["observation_count"], 3)
            self.assertEqual(state["health"]["window_size"], 3)
            self.assertEqual(state["health"]["anomaly_count"], 2)


class ModelStateTests(unittest.TestCase):
    def test_state_visibility_staleness_and_missing_models(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            models = [
                model_info("设备-A"),
                model_info("设备-T", status="training", active_version=None, versions=[], threshold=None, contamination=None),
                model_info("设备-M", versions=[], threshold=None, contamination=None),
            ]
            source = FakeModelSource(models)
            svc = new_service(temporary, clock=clock, model_source=source)
            svc.record_prediction(
                signature="设备-A",
                is_anomaly=False,
                anomaly_score=0.45,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-A_v1",
                contamination=0.05,
                event_key="s1",
            )
            svc.record_prediction(
                signature="设备-A",
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-A_v1",
                contamination=0.05,
                event_key="s2",
            )
            svc.record_prediction(
                signature="设备-ORPHAN",
                is_anomaly=False,
                anomaly_score=0.45,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-ORPHAN_v1",
                contamination=0.05,
                event_key="s3",
            )
            admin_state = svc.get_current_state(ADMIN)
            self.assertEqual(admin_state["summary"]["device_count"], 4)
            self.assertEqual(admin_state["summary"]["model_states"]["training"], 1)
            self.assertEqual(admin_state["summary"]["model_states"]["artifacts_missing"], 1)
            self.assertEqual(admin_state["summary"]["model_states"]["not_registered"], 1)
            devices = {item["signature"]: item for item in admin_state["devices"]}
            a = devices["设备-A"]
            self.assertTrue(a["health"]["available"])
            self.assertEqual(a["health"]["score"], 71.3)
            self.assertEqual(a["health"]["band"], "watch")
            self.assertFalse(a["health"]["stale"])
            self.assertEqual(a["health"]["stale_reasons"], [])
            self.assertEqual(a["health"]["latest_observation"]["model_version"], 1)
            self.assertEqual(
                [item["signature"] for item in admin_state["devices"]][0], "设备-A"
            )
            training = devices["设备-T"]
            self.assertEqual(training["model"]["status"], "training")
            self.assertEqual(training["model"]["state"], "training")
            self.assertEqual(training["model"]["state_label"], "训练中")
            self.assertFalse(training["model"]["available"])
            self.assertFalse(training["health"]["available"])
            self.assertIsNone(training["health"]["score"])
            self.assertEqual(training["health"]["band"], "unknown")
            self.assertEqual(training["health"]["stale_reasons"], ["model_training"])
            missing = devices["设备-M"]
            self.assertEqual(missing["model"]["state"], "artifacts_missing")
            self.assertEqual(missing["health"]["stale_reasons"], ["model_artifacts_missing"])
            orphan = devices["设备-ORPHAN"]
            self.assertEqual(orphan["model"]["state"], "not_registered")
            self.assertFalse(orphan["health"]["available"])
            self.assertEqual(orphan["health"]["stale_reasons"], ["model_not_registered"])
            self.assertEqual(orphan["health"]["last_known_score"], 100.0)

            maintenance_state = svc.get_current_state(TECH)
            maintenance_sigs = {item["signature"] for item in maintenance_state["devices"]}
            self.assertNotIn("设备-T", maintenance_sigs)
            self.assertIn("设备-A", maintenance_sigs)
            self.assertIn("设备-M", maintenance_sigs)
            self.assertIn("设备-ORPHAN", maintenance_sigs)
            self.assertEqual(maintenance_state["summary"]["device_count"], 3)
            with self.assertRaises(DeviceNotFoundError):
                svc.get_device_state(TECH, "设备-T")
            training_admin = svc.get_device_state(ADMIN, "设备-T")
            self.assertEqual(training_admin["signature"], "设备-T")
            with self.assertRaises(DeviceNotFoundError):
                svc.get_device_state(ADMIN, "没有这个签名")
            with self.assertRaises(InvalidRequestError):
                svc.get_device_state(ADMIN, "")

            # A readapt changes active_version: old health becomes stale.
            source.models[0] = model_info(
                "设备-A", active_version=2, versions=[1, 2]
            )
            after_readapt = svc.get_device_state(ADMIN, "设备-A")
            self.assertTrue(after_readapt["health"]["stale"])
            self.assertFalse(after_readapt["health"]["available"])
            self.assertIsNone(after_readapt["health"]["score"])
            self.assertEqual(after_readapt["health"]["band"], "unknown")
            self.assertEqual(
                after_readapt["health"]["stale_reasons"], ["model_version_changed"]
            )
            self.assertEqual(after_readapt["health"]["last_known_score"], 71.3)
            self.assertEqual(after_readapt["model"]["active_version"], 2)

            # The first observation under v2 starts a fresh health baseline.
            fresh = svc.record_prediction(
                signature="设备-A",
                is_anomaly=False,
                anomaly_score=0.45,
                threshold=0.5,
                model_version=2,
                artifact_id="设备-A_v2",
                contamination=0.05,
                event_key="s4",
            )
            self.assertTrue(fresh["accepted"])
            self.assertEqual(fresh["health"]["score"], 100.0)
            refreshed = svc.get_device_state(ADMIN, "设备-A")
            self.assertTrue(refreshed["health"]["available"])
            self.assertEqual(refreshed["health"]["score"], 100.0)
            self.assertEqual(refreshed["health"]["observation_count"], 1)
            self.assertEqual(refreshed["health"]["stale_reasons"], [])

            # Missing artifacts makes the model unavailable even after a fallback.
            source.models[0] = model_info(
                "设备-A", versions=[], threshold=None, contamination=None
            )
            no_artifacts = svc.get_device_state(ADMIN, "设备-A")
            self.assertFalse(no_artifacts["model"]["available"])
            self.assertFalse(no_artifacts["health"]["available"])
            self.assertEqual(no_artifacts["health"]["stale_reasons"], ["model_artifacts_missing"])
            self.assertEqual(no_artifacts["health"]["last_known_score"], 100.0)

            # A source returning {"models": [...]} is accepted.
            class WrappedSource:
                def list_model_states(self) -> dict:
                    return {"models": [model_info("设备-A")]}

            svc._model_source = WrappedSource()  # type: ignore[assignment]
            wrapped_state = svc.get_current_state(ADMIN)
            self.assertEqual(
                {d["signature"] for d in wrapped_state["devices"]},
                {"设备-A", "设备-ORPHAN"},
            )

    def test_state_errors_and_duck_typed_model_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            svc = WorkOrderSystem(temporary, clock=ManualClock())
            with self.assertRaises(ModelStateUnavailableError):
                svc.get_current_state(ADMIN)
            with self.assertRaises(ModelStateUnavailableError):
                svc.get_device_state(ADMIN, SIG)
            with self.assertRaises(InvalidRequestError):
                svc.get_device_state(ADMIN, "")

            error_source = FakeModelSource([])
            error_source.models = RuntimeError("model host down")
            svc._model_source = error_source  # type: ignore[assignment]
            with self.assertRaises(ModelStateUnavailableError) as caught:
                svc.get_current_state(ADMIN)
            self.assertIn("RuntimeError", str(caught.exception))

            class BadDuplicates:
                def list_model_states(self) -> list[dict]:
                    return [model_info("duplicate"), model_info("duplicate")]

            svc._model_source = BadDuplicates()  # type: ignore[assignment]
            with self.assertRaises(ModelStateUnavailableError):
                svc.get_current_state(ADMIN)

            class BadPayload:
                def list_model_states(self) -> list[dict]:
                    return [{"signature": "x", "status": "weird"}]

            svc._model_source = BadPayload()  # type: ignore[assignment]
            with self.assertRaises(ModelStateUnavailableError):
                svc.get_current_state(ADMIN)

            class ManagerStub:
                def __init__(self) -> None:
                    self.calls = 0

                def list_models(self) -> list[object]:
                    self.calls += 1

                    class Info:
                        def to_dict(self) -> dict:
                            return model_info("stub-device")

                    return [Info()]

            manager = ManagerStub()
            source = ModelLayerStateSource(manager)
            self.assertTrue(isinstance(source, ModelStateSource))
            states = source.list_model_states()
            self.assertEqual(manager.calls, 1)
            self.assertEqual(states[0]["signature"], "stub-device")
            self.assertTrue(states[0]["available"])
            self.assertEqual(
                source.describe()["method"], "list_models"
            )
            with self.assertRaises(TypeError):
                ModelLayerStateSource(object())

            normalized = normalize_model_state(
                {**model_info("enum-status"), "status": type("S", (), {"value": "active"})()}
            )
            self.assertEqual(normalized["status"], "active")
            with self.assertRaises(InvalidRequestError):
                normalize_model_state({"signature": "x", "status": "bad"})


class PersistenceNotificationStatisticsTests(unittest.TestCase):
    def test_write_failure_rolls_back_candidate_and_reassignment_resets_acceptance(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc, TECH)
            register_tech(svc, TECH2)
            store_before = Path(svc.store_path).read_text(encoding="utf-8")
            with mock.patch(
                "work_order.service.os.replace",
                side_effect=OSError("simulated disk full"),
            ):
                with self.assertRaises(StorageError):
                    svc.create_work_order(
                        ADMIN, signature="设备-磁盘故障", title="不应落盘的工单"
                    )
            self.assertEqual(
                Path(svc.store_path).read_text(encoding="utf-8"), store_before
            )
            self.assertEqual(svc.list_work_orders(ADMIN)["total"], 0)
            self.assertEqual(
                sorted(path.name for path in Path(temporary).iterdir()),
                ["store.json"],
            )

            created = svc.create_work_order(
                ADMIN, signature="设备-恢复", title="恢复后的第一张工单"
            )
            self.assertEqual(created["id"], "WO-000001")
            svc.assign_work_order(ADMIN, created["id"], TECH["employee_id"])
            svc.accept_work_order(TECH, created["id"])
            self.assertIsNotNone(svc.get_work_order(ADMIN, created["id"])["accepted_at"])
            clock.advance(minutes=5)
            reassigned = svc.assign_work_order(
                ADMIN, created["id"], TECH2["employee_id"]
            )
            self.assertEqual(reassigned["status"], "assigned")
            self.assertEqual(reassigned["assignee_employee_id"], TECH2["employee_id"])
            self.assertIsNone(reassigned["accepted_at"])
            self.assertEqual(reassigned["history"][-1]["action"], "reassigned")
            self.assertIn(
                "work_order_assigned",
                [item["kind"] for item in svc.list_notifications(TECH2)["notifications"]],
            )
            clock.advance(minutes=5)
            accepted = svc.accept_work_order(TECH2, created["id"])
            self.assertEqual(accepted["status"], "in_progress")
            self.assertEqual(accepted["accepted_at"], "2026-12-28T08:10:00.000+00:00")

    def test_restart_preserves_everything_and_corruption_is_explicit(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc, TECH)
            normal = svc.record_prediction(
                signature=SIG,
                is_anomaly=False,
                anomaly_score=0.45,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                event_key="persist-n",
            )
            anomaly = svc.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                event_key="persist-a",
            )
            self.assertEqual(anomaly["alerts_created"], 1)
            wo = svc.create_work_order_from_alert(ADMIN, "AL-000001")
            svc.accept_work_order(TECH, wo["id"])
            svc.add_repair_record(
                TECH,
                wo["id"],
                content="记录备件更换",
                kind="part_replacement",
                parts=[{"name": "密封圈", "quantity": 2, "unit": "个"}],
            )
            svc.complete_work_order(TECH, wo["id"], resolution_summary="已更换密封圈")
            note = svc.list_notifications(TECH)["notifications"][0]
            svc.mark_notification_read(TECH, note["id"])
            state_before = svc.get_current_state(ADMIN)
            alerts_before = svc.list_alerts(ADMIN)
            orders_before = svc.list_work_orders(ADMIN)
            techs_before = svc.list_technicians(ADMIN)
            raw = json.loads(Path(svc.store_path).read_text(encoding="utf-8"))
            self.assertEqual(raw["schema_version"], 1)
            self.assertEqual(raw["counters"]["work_order"], 1)
            self.assertEqual(raw["counters"]["alert"], 1)
            self.assertEqual(raw["counters"]["repair_record"], 1)
            # Runtime state lives only under the supplied temp directory.
            self.assertEqual(len(list(Path(temporary).rglob("*.json"))), 1)

            restarted = WorkOrderSystem(
                temporary,
                model_source=FakeModelSource([model_info()]),
                clock=clock,
            )
            self.assertEqual(restarted.get_current_state(ADMIN), state_before)
            self.assertEqual(restarted.list_alerts(ADMIN), alerts_before)
            self.assertEqual(restarted.list_work_orders(ADMIN), orders_before)
            self.assertEqual(restarted.list_technicians(ADMIN), techs_before)
            self.assertEqual(restarted.get_work_order(ADMIN, wo["id"])["status"], "completed")
            self.assertTrue(restarted.list_notifications(TECH)["notifications"][0]["read"])
            duplicate = restarted.record_prediction(
                signature=SIG,
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id=SIG + "_v1",
                contamination=0.05,
                event_key="persist-a",
            )
            self.assertTrue(duplicate["duplicate"])
            new_wo = restarted.create_work_order(
                ADMIN, signature=SIG, title="重启后的第二张工单"
            )
            self.assertEqual(new_wo["id"], "WO-000002")
            self.assertEqual(
                restarted.list_notifications(ADMIN)["notifications"][0]["id"], "NT-000004"
            )
            self.assertEqual(
                restarted.get_alert(ADMIN, "AL-000001")["status"], "converted"
            )

            corrupt_dir = Path(temporary) / "corrupt"
            corrupt_dir.mkdir()
            (corrupt_dir / "store.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(CorruptStoreError):
                WorkOrderSystem(corrupt_dir, model_source=FakeModelSource())
            (corrupt_dir / "store.json").write_text(
                json.dumps({"schema_version": 99}), encoding="utf-8"
            )
            with self.assertRaises(CorruptStoreError):
                WorkOrderSystem(corrupt_dir, model_source=FakeModelSource())
            (corrupt_dir / "store.json").write_text(
                json.dumps({"schema_version": 1}), encoding="utf-8"
            )
            with self.assertRaises(CorruptStoreError):
                WorkOrderSystem(corrupt_dir, model_source=FakeModelSource())
            # The corrupt file is never silently overwritten.
            self.assertEqual(
                (corrupt_dir / "store.json").read_text(encoding="utf-8"),
                json.dumps({"schema_version": 1}),
            )

    def test_notification_visibility_per_recipient_and_read_flags(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary)
            register_tech(svc, TECH)
            svc.record_prediction(
                signature="设备-A",
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-A_v1",
                contamination=0.05,
                event_key="n1",
            )
            self.assertEqual(svc.list_notifications(ADMIN)["total"], 0)
            self.assertEqual(svc.list_notifications(TECH)["total"], 1)
            # An admin-audience notification is visible to both admins, independently.
            wo = svc.create_work_order(ADMIN, signature="设备-B", title="管理员待派工")
            self.assertEqual(wo["status"], "open")
            admin1 = svc.list_notifications(ADMIN)
            admin2 = svc.list_notifications(ADMIN2)
            self.assertEqual(admin1["total"], 1)
            self.assertEqual(admin2["total"], 1)
            self.assertEqual(admin1["unread_count"], 1)
            self.assertEqual(admin2["unread_count"], 1)
            admin_notice_id = admin1["notifications"][0]["id"]
            self.assertEqual(
                svc.list_notifications(TECH)["total"], 1
            )
            with self.assertRaises(NotificationNotFoundError):
                svc.mark_notification_read(TECH, admin_notice_id)
            read1 = svc.mark_notification_read(ADMIN, admin_notice_id)
            self.assertTrue(read1["read"])
            self.assertEqual(svc.list_notifications(ADMIN)["unread_count"], 0)
            admin2_after = svc.list_notifications(ADMIN2)
            self.assertEqual(admin2_after["unread_count"], 1)
            self.assertFalse(admin2_after["notifications"][0]["read"])
            read2 = svc.mark_notification_read(ADMIN2, admin_notice_id)
            self.assertTrue(read2["read"])
            self.assertEqual(
                sorted(svc.list_notifications(ADMIN)["notifications"][0]["read_by"]),
                ["ADM-001", "ADM-002"],
            )
            tech_notice_id = svc.list_notifications(TECH)["notifications"][0]["id"]
            with self.assertRaises(NotificationNotFoundError):
                svc.mark_notification_read(ADMIN, tech_notice_id)
            marked = svc.mark_all_notifications_read(TECH)
            self.assertEqual(marked["marked"], 1)
            self.assertEqual(svc.list_notifications(TECH)["unread_count"], 0)
            self.assertEqual(
                svc.list_notifications(TECH, unread_only=True)["total"], 0
            )
            with self.assertRaises(NotificationNotFoundError):
                svc.mark_notification_read(TECH, "NT-999999")
            with self.assertRaises(InvalidRequestError):
                svc.list_notifications(TECH, limit=0)

    def test_statistics_counts_mttr_response_parts_and_faults(self) -> None:
        clock = ManualClock()
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary, clock=clock)
            register_tech(svc, TECH)
            # Work order 1: alert -> alert WO; created 08:00, accepted 08:10,
            # completed 08:40, verified 08:50.
            svc.record_prediction(
                signature="设备-A",
                is_anomaly=True,
                anomaly_score=0.56,
                threshold=0.5,
                model_version=1,
                artifact_id="设备-A_v1",
                contamination=0.05,
                event_key="st1",
            )
            wo1 = svc.create_work_order_from_alert(ADMIN, "AL-000001")
            clock.advance(minutes=10)
            svc.accept_work_order(TECH, wo1["id"])
            clock.advance(minutes=30)
            svc.add_repair_record(
                TECH,
                wo1["id"],
                content="更换轴承",
                kind="part_replacement",
                parts=[
                    {"name": "轴承 6205", "quantity": 2, "unit": "件"},
                    {"name": "润滑脂", "quantity": 0.5, "unit": "kg"},
                ],
            )
            svc.complete_work_order(TECH, wo1["id"], resolution_summary="修复完成")
            clock.advance(minutes=10)
            svc.verify_work_order(ADMIN, wo1["id"])

            # Work order 2: cancelled.
            clock.advance(minutes=10)
            wo2 = svc.create_work_order(
                ADMIN, signature="设备-B", title="取消的工单"
            )
            clock.advance(minutes=5)
            svc.cancel_work_order(ADMIN, wo2["id"], reason="误报")

            # Work order 3: created 09:10, accepted 09:15, completed 09:25; left completed.
            clock.advance(minutes=5)
            wo3 = svc.create_work_order(
                ADMIN, signature="设备-C", title="待验收工单", priority="low"
            )
            svc.assign_work_order(ADMIN, wo3["id"], TECH["employee_id"])
            clock.advance(minutes=5)
            svc.accept_work_order(TECH, wo3["id"])
            clock.advance(minutes=10)
            svc.complete_work_order(TECH, wo3["id"], resolution_summary="处理完成待验收")
            clock.advance(minutes=5)
            stats = svc.get_statistics(ADMIN)
            self.assertEqual(stats["as_of"], "2026-12-28T09:30:00.000+00:00")
            self.assertEqual(stats["totals"]["alerts"], 1)
            self.assertEqual(stats["totals"]["active_alerts"], 0)
            self.assertEqual(stats["totals"]["work_orders"], 3)
            self.assertEqual(stats["totals"]["active_work_orders"], 1)
            self.assertEqual(stats["totals"]["closed_work_orders"], 1)
            self.assertEqual(stats["totals"]["repair_records"], 1)
            self.assertEqual(stats["totals"]["technicians"], 1)
            self.assertEqual(stats["totals"]["active_technicians"], 1)
            self.assertEqual(stats["alerts_by_grade"]["medium"], 1)
            self.assertEqual(stats["alerts_by_status"]["resolved"], 1)
            self.assertEqual(
                stats["work_orders_by_status"],
                {
                    "open": 0,
                    "assigned": 0,
                    "in_progress": 0,
                    "completed": 1,
                    "closed": 1,
                    "cancelled": 1,
                },
            )
            self.assertEqual(
                stats["work_orders_by_priority"],
                {"low": 1, "medium": 2, "high": 0, "critical": 0},
            )
            self.assertEqual(stats["mttr_sample_size"], 2)
            self.assertEqual(stats["mttr_minutes"], 27.5)
            self.assertEqual(stats["mean_response_sample_size"], 2)
            self.assertEqual(stats["mean_response_minutes"], 7.5)
            self.assertEqual(stats["repair_records_by_kind"]["part_replacement"], 1)
            self.assertEqual(stats["repair_records_by_kind"]["note"], 0)
            faults = {item["signature"]: item for item in stats["device_faults"]}
            self.assertEqual(faults["设备-A"]["alert_count"], 1)
            self.assertEqual(faults["设备-A"]["work_order_count"], 1)
            self.assertEqual(faults["设备-A"]["unresolved_alert_count"], 0)
            self.assertEqual(faults["设备-B"]["work_order_count"], 1)
            self.assertEqual(faults["设备-C"]["work_order_count"], 1)
            parts = {item["name"]: item for item in stats["parts_usage"]}
            self.assertEqual(parts["轴承 6205"]["quantity"], 2)
            self.assertEqual(parts["轴承 6205"]["occurrences"], 1)
            self.assertEqual(parts["润滑脂"]["quantity"], 0.5)
            self.assertIn("mttr_minutes", stats["definitions"])

    def test_concurrent_ingestion_is_serialized_with_unique_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary)
            register_tech(svc, TECH)

            def ingest(index: int) -> dict:
                return svc.record_prediction(
                    signature="设备-并发",
                    is_anomaly=True,
                    anomaly_score=0.56,
                    threshold=0.5,
                    model_version=1,
                    artifact_id="设备-并发_v1",
                    contamination=0.05,
                    event_key=f"concurrent-{index}",
                )

            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(ingest, range(80)))
            self.assertTrue(all(item["accepted"] for item in results))
            self.assertEqual(sum(item["alerts_created"] for item in results), 1)
            self.assertEqual(sum(item["alerts_updated"] for item in results), 79)
            alert = svc.get_alert(ADMIN, "AL-000001")
            self.assertEqual(alert["occurrences"], 80)
            state = svc.get_device_state(ADMIN, "设备-并发")
            self.assertEqual(state["health"]["observation_count"], 20)
            self.assertEqual(state["health"]["anomaly_count"], 20)
            self.assertEqual(state["alerts"]["active_count"], 1)
            reloaded = WorkOrderSystem(
                temporary,
                model_source=FakeModelSource([model_info("设备-并发")]),
                clock=ManualClock(),
            )
            self.assertEqual(reloaded.get_alert(ADMIN, "AL-000001")["occurrences"], 80)
            self.assertEqual(len(reloaded.list_notifications(TECH)["notifications"]), 1)


class InputValidationTests(unittest.TestCase):
    def test_actor_validation_and_bad_inputs_leave_store_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            svc = new_service(temporary)
            for bad_actor, expected in [
                (None, InvalidActorError),
                ({}, InvalidActorError),
                ({**ADMIN, "role": "root"}, InvalidActorError),
                ({**ADMIN, "employee_id": "!"}, InvalidActorError),
                ("admin", InvalidActorError),
            ]:
                with self.subTest(actor=bad_actor):
                    with self.assertRaises(expected):
                        svc.get_current_state(bad_actor)
            with self.assertRaises(PermissionDeniedError):
                svc.register_technician(TECH, employee_id="MNT-001", name="维修员乙")
            before = Path(svc.store_path).read_text(encoding="utf-8")
            invalid_calls = [
                lambda: svc.record_prediction(
                    signature="",
                    is_anomaly=True,
                    anomaly_score=0.6,
                    threshold=0.5,
                    model_version=1,
                    artifact_id="x_v1",
                    contamination=0.05,
                ),
                lambda: svc.record_prediction(
                    signature=SIG,
                    is_anomaly="true",
                    anomaly_score=0.6,
                    threshold=0.5,
                    model_version=1,
                    artifact_id=SIG + "_v1",
                    contamination=0.05,
                ),
                lambda: svc.record_prediction(
                    signature=SIG,
                    is_anomaly=True,
                    anomaly_score=float("nan"),
                    threshold=0.5,
                    model_version=1,
                    artifact_id=SIG + "_v1",
                    contamination=0.05,
                ),
                lambda: svc.record_prediction(
                    signature=SIG,
                    is_anomaly=True,
                    anomaly_score=0.6,
                    threshold=0.5,
                    model_version=0,
                    artifact_id=SIG + "_v1",
                    contamination=0.05,
                ),
                lambda: svc.record_prediction(
                    signature=SIG,
                    is_anomaly=True,
                    anomaly_score=0.6,
                    threshold=0.5,
                    model_version=1,
                    artifact_id=SIG + "_v1",
                    contamination=0.9,
                ),
                lambda: svc.record_prediction(
                    signature=SIG,
                    is_anomaly=True,
                    anomaly_score=0.6,
                    threshold=0.5,
                    model_version=1,
                    artifact_id=SIG + "_v1",
                    contamination=0.05,
                    event_key=42,  # type: ignore[arg-type]
                ),
                lambda: svc.create_work_order(
                    ADMIN, signature=SIG, title="x" * 121
                ),
                lambda: svc.create_work_order(
                    ADMIN, signature=SIG, title="坏\x00标题"
                ),
                lambda: svc.create_work_order(
                    ADMIN, signature=SIG, title="坏时间", due_at="not-a-time"
                ),
                lambda: svc.create_work_order(
                    ADMIN, signature=SIG, title="坏优先级", priority="urgent"
                ),
                lambda: svc.acknowledge_alert(ADMIN, "AL-000001"),
                lambda: svc.get_work_order(ADMIN, "WO-000001"),
            ]
            for index, call in enumerate(invalid_calls):
                with self.subTest(index=index):
                    with self.assertRaises((InvalidRequestError, AlertNotFoundError, WorkOrderNotFoundError)):
                        call()
            self.assertEqual(Path(svc.store_path).read_text(encoding="utf-8"), before)

            # A failed mutation after entering the mutator (missing object) must
            # also leave the persisted file untouched.
            with self.assertRaises(WorkOrderNotFoundError):
                svc.assign_work_order(ADMIN, "WO-999999", TECH["employee_id"])
            self.assertEqual(Path(svc.store_path).read_text(encoding="utf-8"), before)
            self.assertEqual(svc.list_notifications(TECH)["total"], 0)
            self.assertEqual(svc.get_statistics(TECH)["totals"]["work_orders"], 0)


if __name__ == "__main__":
    unittest.main()
