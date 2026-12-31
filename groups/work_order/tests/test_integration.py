from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from work_order import (  # noqa: E402
    ModelLayerStateSource,
    WorkOrderSystem,
)

ADMIN = {
    "id": "u-admin",
    "name": "实验室管理员甲",
    "employee_id": "ADM-001",
    "role": "lab_admin",
}
TECH = {
    "id": "u-tech",
    "name": "维修员乙",
    "employee_id": "MNT-001",
    "role": "maintenance",
}


class AcquisitionClock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


class RealModelAndAcquisitionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        groups = GROUP_ROOT.parent
        for relative in ("model_layer/src", "data_acquisition/src"):
            candidate = groups / relative
            text = str(candidate)
            if candidate.is_dir() and text not in sys.path:
                sys.path.insert(0, text)
        try:
            import data_acquisition  # type: ignore[import-not-found]
            import model_layer  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover - depends on sibling assets
            raise unittest.SkipTest(f"sibling modules unavailable: {exc}") from exc
        cls.data_acquisition = data_acquisition
        cls.model_layer = model_layer

    def test_real_state_health_alert_conversion_and_version_staleness(self) -> None:
        model_layer = self.model_layer
        data_acquisition = self.data_acquisition
        self.assertEqual(model_layer.__version__, "0.3.0")
        self.assertEqual(data_acquisition.__version__, "0.1.0")
        acquisition_clock = AcquisitionClock()
        wall_now = datetime(2026, 12, 28, 9, 0, 0, tzinfo=timezone.utc)
        wo_now = {"value": wall_now}

        with tempfile.TemporaryDirectory(prefix="work_order_real_") as temporary:
            root = Path(temporary)
            manager = model_layer.ModelManager(
                root / "model_store",
                config=model_layer.ModelConfig(random_state=42),
            )
            try:
                port = data_acquisition.ModelLayerPort(manager)
                engine = data_acquisition.AcquisitionEngine(
                    data_acquisition.DatasetCatalog(),
                    port,
                    interval_seconds=1.0,
                    seed=42,
                    max_history=2000,
                    clock=acquisition_clock,
                    wall_clock=lambda: wo_now["value"],
                )
                svc = WorkOrderSystem(
                    root / "work_order",
                    model_source=ModelLayerStateSource(manager),
                    clock=lambda: wo_now["value"],
                )
                svc.register_technician(
                    ADMIN,
                    employee_id=TECH["employee_id"],
                    name=TECH["name"],
                    department="设备处",
                    skills=["精馏装置"],
                )

                event = engine.start_device("lab_batch_distillation")
                signature = event.signature
                self.assertTrue(event.ok)
                self.assertEqual(event.outcome_kind, "training")
                first = svc.ingest_acquisition_event(event)
                self.assertFalse(first["accepted"])
                self.assertEqual(first["ignored_reason"], "training_no_prediction")

                for _ in range(59):
                    acquisition_clock.value += 1.0
                    wo_now["value"] += timedelta(seconds=1)
                    for item in engine.tick():
                        result = svc.ingest_acquisition_event(item)
                        self.assertEqual(result["ignored_reason"], "training_no_prediction")

                admin_state = svc.get_current_state(ADMIN)
                training_device = svc.get_device_state(ADMIN, signature)
                self.assertEqual(training_device["model"]["state"], "training")
                self.assertFalse(training_device["health"]["available"])
                self.assertIsNone(training_device["health"]["score"])
                self.assertEqual(
                    training_device["health"]["stale_reasons"], ["model_training"]
                )
                # The frontend policy hides pure training models from maintenance users.
                maintenance_state = svc.get_current_state(TECH)
                self.assertNotIn(
                    signature, [item["signature"] for item in maintenance_state["devices"]]
                )
                self.assertEqual(
                    admin_state["summary"]["model_states"]["training"], 1
                )

                activation = manager.promote(signature)
                self.assertEqual(activation.version, 1)
                active_before_predictions = svc.get_device_state(ADMIN, signature)
                self.assertEqual(active_before_predictions["model"]["state"], "active")
                self.assertTrue(active_before_predictions["model"]["available"])
                self.assertFalse(active_before_predictions["health"]["available"])
                self.assertIsNone(active_before_predictions["health"]["score"])

                flagged_total = 0
                for _ in range(20):
                    acquisition_clock.value += 1.0
                    wo_now["value"] += timedelta(seconds=1)
                    for item in engine.tick():
                        self.assertTrue(item.ok)
                        self.assertEqual(item.outcome_kind, "prediction")
                        prediction = item.outcome["predictions"][0]
                        result = svc.ingest_acquisition_event(item)
                        self.assertTrue(result["accepted"])
                        if prediction["is_anomaly"]:
                            flagged_total += 1

                for _ in range(10):
                    acquisition_clock.value += 1.0
                    wo_now["value"] += timedelta(seconds=1)
                    item = engine.inject_anomaly()
                    self.assertTrue(item.ok)
                    self.assertEqual(item.outcome_kind, "prediction")
                    prediction = item.outcome["predictions"][0]
                    result = svc.ingest_acquisition_event(item)
                    self.assertTrue(result["accepted"])
                    if prediction["is_anomaly"]:
                        flagged_total += 1
                self.assertGreaterEqual(
                    flagged_total, 1, "the seeded run must flag at least one anomaly"
                )

                device = svc.get_device_state(ADMIN, signature)
                self.assertTrue(device["model"]["available"])
                self.assertEqual(device["model"]["active_version"], 1)
                self.assertEqual(device["model"]["available_versions"], [1])
                self.assertTrue(device["health"]["available"])
                self.assertFalse(device["health"]["stale"])
                self.assertIsNotNone(device["health"]["score"])
                self.assertEqual(
                    device["health"]["latest_observation"]["model_version"], 1
                )
                self.assertEqual(device["health"]["anomaly_count"], flagged_total)
                self.assertEqual(device["alerts"]["active_count"], 1)
                active_alert = device["alerts"]["active"][0]
                self.assertEqual(active_alert["occurrences"], flagged_total)
                self.assertEqual(active_alert["model_version"], 1)
                self.assertEqual(active_alert["responsible_employee_id"], "MNT-001")
                self.assertEqual(
                    active_alert["threshold"], device["model"]["threshold"]
                )
                self.assertEqual(active_alert["grade"] in ("low", "medium", "high", "critical"), True)

                # Polling the public acquisition history again is idempotent.
                history = engine.history(limit=1000)
                summary = svc.sync_from_acquisition(engine, limit=1000)
                prediction_events = [
                    item
                    for item in history
                    if item["ok"] and item["outcome_kind"] == "prediction"
                ]
                self.assertEqual(summary["source_events"], len(history))
                self.assertEqual(summary["accepted_events"], 0)
                self.assertEqual(summary["predictions_processed"], 0)
                self.assertEqual(summary["duplicate_events"], len(prediction_events))
                self.assertEqual(
                    summary["ignored_events"], len(history) - len(prediction_events)
                )
                self.assertEqual(svc.get_alert(ADMIN, active_alert["id"])["occurrences"], flagged_total)

                work_order = svc.create_work_order_from_alert(ADMIN, active_alert["id"])
                self.assertEqual(work_order["source"], "alert")
                self.assertEqual(work_order["assignee_employee_id"], "MNT-001")
                self.assertEqual(work_order["status"], "assigned")
                self.assertEqual(work_order["alert_context"]["model_version"], 1)
                self.assertEqual(
                    svc.get_alert(ADMIN, active_alert["id"])["status"], "converted"
                )
                accepted = svc.accept_work_order(TECH, work_order["id"])
                self.assertEqual(accepted["status"], "in_progress")
                svc.add_repair_record(
                    TECH,
                    work_order["id"],
                    content="根据告警检查精馏塔温控回路并更换传感器。",
                    kind="repair",
                )
                svc.complete_work_order(
                    TECH,
                    work_order["id"],
                    resolution_summary="已处理，待管理员验收。",
                )

                # readapt produces v2: previously computed health is stale until a
                # fresh v2 prediction arrives; then the version baseline resets.
                readapted = manager.readapt(signature)
                self.assertEqual(readapted.version, 2)
                stale = svc.get_device_state(ADMIN, signature)
                self.assertEqual(stale["model"]["active_version"], 2)
                self.assertEqual(stale["model"]["available_versions"], [1, 2])
                self.assertEqual(stale["model"]["state"], "active")
                self.assertFalse(stale["health"]["available"])
                self.assertTrue(stale["health"]["stale"])
                self.assertIsNone(stale["health"]["score"])
                self.assertEqual(stale["health"]["band"], "unknown")
                self.assertEqual(
                    stale["health"]["stale_reasons"], ["model_version_changed"]
                )
                self.assertEqual(
                    stale["health"]["last_known_score"], device["health"]["score"]
                )
                self.assertTrue(stale["health"]["latest_observation"]["model_version"] == 1)

                acquisition_clock.value += 1.0
                wo_now["value"] += timedelta(seconds=1)
                fresh_event = engine.inject_anomaly()
                fresh_result = svc.ingest_acquisition_event(fresh_event)
                self.assertTrue(fresh_result["accepted"])
                fresh = svc.get_device_state(ADMIN, signature)
                self.assertTrue(fresh["health"]["available"])
                self.assertFalse(fresh["health"]["stale"])
                self.assertEqual(fresh["health"]["stale_reasons"], [])
                self.assertIsNotNone(fresh["health"]["score"])
                self.assertEqual(fresh["health"]["observation_count"], 1)
                self.assertEqual(
                    fresh["health"]["latest_observation"]["model_version"], 2
                )
                self.assertEqual(
                    fresh["health"]["latest_observation"]["artifact_id"],
                    f"{signature}_v2",
                )
                self.assertEqual(fresh["model"]["active_version"], 2)
                self.assertEqual(fresh["alerts"]["active"][0]["id"], active_alert["id"])
                self.assertEqual(fresh["model"]["threshold"], readapted.threshold)

                closed = svc.verify_work_order(ADMIN, work_order["id"], note="验收通过")
                self.assertEqual(closed["status"], "closed")
                alert_after_close = svc.get_alert(ADMIN, active_alert["id"])
                self.assertEqual(alert_after_close["status"], "resolved")

                stats = svc.get_statistics(ADMIN)
                self.assertEqual(stats["totals"]["work_orders"], 1)
                self.assertEqual(stats["totals"]["closed_work_orders"], 1)
                self.assertEqual(stats["mttr_sample_size"], 1)
                # Runtime data was written only inside the temporary directory.
                self.assertTrue((root / "work_order" / "store.json").is_file())
                self.assertTrue((root / "model_store").is_dir())
            finally:
                manager.close()


if __name__ == "__main__":
    unittest.main()
