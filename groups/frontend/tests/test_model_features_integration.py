"""Gateway integration for the model_layer 0.1.1 feature increment.

Covers training-time anomaly declaration, 24h lazy auto-promotion metadata,
training/prediction feedback fine-tuning, persisted artifact fields, role
checks, error mapping and audit, using real model/data modules only through
their public APIs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import quote

import numpy as np

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from frontend.paths import ensure_backend_paths
from tests.support import Client, GatewayProcess, wait_for, wait_services

SIGNATURE = "模型反馈集成-循环泵"


def _training_event(events: list[dict], signature: str) -> dict | None:
    for event in reversed(events):
        if (
            event.get("signature") == signature
            and event.get("ok")
            and event.get("outcome_kind") == "training"
            and event.get("outcome", {}).get("sample_ids")
        ):
            return event
    return None


def _prediction_event(
    events: list[dict],
    signature: str,
    *,
    version: int,
    anomaly: bool,
) -> dict | None:
    for event in reversed(events):
        outcome = event.get("outcome") or {}
        predictions = outcome.get("predictions") or []
        if (
            event.get("signature") == signature
            and event.get("ok")
            and event.get("outcome_kind") == "prediction"
            and outcome.get("model_version") == version
            and outcome.get("feedback_available") is True
            and predictions
            and predictions[0].get("is_anomaly") is anomaly
            and isinstance(predictions[0].get("sample_id"), str)
        ):
            return event
    return None


class ModelFeedbackIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(
            prefix="lab-monitor-model-feedback-", ignore_cleanup_errors=True
        )
        cls.gateway = GatewayProcess(cls._tmp.name, services=True, timeout=45)
        cls.base_url = cls.gateway.url
        cls.admin = Client(cls.base_url)
        cls.admin.register("模型反馈管理员", "MF-ADM-01", "system_admin", "模型评测实验室")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.gateway.close()
        cls._tmp.cleanup()

    def test_training_anomaly_and_feedback_flow(self) -> None:
        admin = self.admin
        wait_services(admin, timeout=60)

        me = admin.ok("GET", "/api/auth/me")
        self.assertIn("models.training_anomaly", me["permissions"])
        self.assertIn("models.fine_tune", me["permissions"])
        runtime = admin.ok("GET", "/api/system/processes")["runtime"]
        self.assertEqual(runtime["model_layer_version"], "0.1.1")
        for capability in ("auto_promote_24h", "training_anomaly", "feedback_fine_tune"):
            self.assertIn(capability, runtime["model_capabilities"])

        admin.ok("POST", "/api/acquisition/interval", {"seconds": 0.05}, csrf=True)
        started = admin.ok(
            "POST",
            "/api/acquisition/start",
            {"profile_id": "lab_circulation_loop_skab", "signature": SIGNATURE},
            csrf=True,
        )["event"]
        stream_id = started["stream_id"]
        self.assertEqual(started["outcome_kind"], "training")
        self.assertIsInstance(started["outcome"]["sample_ids"][0], str)
        self.assertIn("auto_promote_at", started["outcome"])

        training = wait_for(
            lambda: next(
                (
                    item
                    for item in admin.ok("GET", "/api/models?status=training")["models"]
                    if item["signature"] == SIGNATURE and item["training_samples"] >= 3
                ),
                None,
            ),
            timeout=20,
            message="training model did not accumulate samples",
        )
        self.assertEqual(training["status"], "training")
        self.assertTrue(training["auto_promote_at"])
        self.assertGreater(training["auto_promote_remaining_seconds"], 0)
        self.assertLessEqual(training["auto_promote_remaining_seconds"], 86400)
        self.assertFalse(training["dataset_has_anomalies"])
        self.assertEqual(training["training_anomaly_count"], 0)
        self.assertEqual(training["feedback_count"], 0)
        self.assertIsNone(training["promotion_mode"])

        training_event = wait_for(
            lambda: _training_event(
                admin.ok("GET", "/api/acquisition/history?limit=200")["events"],
                SIGNATURE,
            ),
            timeout=15,
            message="training receipt with sample_ids was not found",
        )
        training_sample_id = training_event["outcome"]["sample_ids"][0]

        declared = admin.ok(
            "POST",
            "/api/models/training-errors",
            {"signature": SIGNATURE, "sample_id": training_sample_id},
            csrf=True,
        )["result"]
        self.assertEqual(declared["sample_id"], training_sample_id)
        self.assertTrue(declared["newly_labeled"])
        self.assertEqual(declared["training_anomaly_count"], 1)
        self.assertTrue(declared["dataset_has_anomalies"])

        repeated = admin.ok(
            "POST",
            "/api/models/training-errors",
            {"signature": SIGNATURE, "sample_id": training_sample_id},
            csrf=True,
        )["result"]
        self.assertFalse(repeated["newly_labeled"])
        self.assertEqual(repeated["training_anomaly_count"], 1)

        status, payload = admin.call(
            "POST", "/api/models/training-errors", {"signature": SIGNATURE}, csrf=True
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "feedback_request_error")

        admin.ok("POST", "/api/acquisition/pause", {}, csrf=True)
        activation = admin.ok(
            "POST", "/api/models/promote", {"signature": SIGNATURE}, csrf=True
        )["activation"]
        self.assertEqual(activation["version"], 1)

        detail = admin.ok(
            "GET",
            "/api/models/detail?signature=" + quote(SIGNATURE, safe=""),
        )
        model = detail["model"]
        self.assertEqual(model["status"], "active")
        self.assertEqual(model["promotion_mode"], "manual")
        self.assertEqual(model["training_anomaly_count"], 1)
        self.assertTrue(model["dataset_has_anomalies"])
        self.assertEqual(model["feedback_count"], 0)
        artifact = detail["artifacts"][0]
        self.assertEqual(artifact["training_anomaly_count"], 1)
        self.assertEqual(artifact["feedback_count"], 0)
        self.assertEqual(artifact["promotion_mode"], "manual")

        # A training sample ID remains usable after promotion and explicit
        # feedback overrides the older manual label's threshold constraint.
        first_feedback = admin.ok(
            "POST",
            "/api/models/fine-tune",
            {
                "signature": SIGNATURE,
                "feedback_type": "false_positive",
                "sample_id": training_sample_id,
            },
            csrf=True,
        )["result"]
        self.assertEqual(first_feedback["version"], 2)
        self.assertEqual(first_feedback["previous_version"], 1)
        self.assertEqual(first_feedback["feedback_type"], "false_positive")
        self.assertTrue(first_feedback["applied"])
        self.assertGreater(first_feedback["new_threshold"], first_feedback["old_threshold"])
        self.assertEqual(first_feedback["feedback_count"], 1)
        self.assertTrue(first_feedback["dataset_has_anomalies"])

        # Normal scheduled samples provide a prediction receipt to report a
        # false negative; injected anomaly windows provide a false positive.
        admin.ok("POST", "/api/acquisition/resume", {}, csrf=True)
        normal_event = wait_for(
            lambda: _prediction_event(
                admin.ok("GET", "/api/acquisition/history?limit=200")["events"],
                SIGNATURE,
                version=2,
                anomaly=False,
            ),
            timeout=20,
            message="normal prediction receipt with sample_id was not found",
        )
        admin.ok("POST", "/api/acquisition/pause", {}, csrf=True)
        anomaly_event = None
        for _ in range(100):
            injected = admin.ok(
                "POST", "/api/acquisition/inject", {"stream_id": stream_id}, csrf=True
            )["event"]
            outcome = injected.get("outcome") or {}
            predictions = outcome.get("predictions") or []
            if (
                injected.get("ok")
                and injected.get("outcome_kind") == "prediction"
                and outcome.get("model_version") == 2
                and outcome.get("feedback_available") is True
                and predictions
                and predictions[0].get("is_anomaly") is True
                and predictions[0].get("sample_id")
            ):
                anomaly_event = injected
                break
        self.assertIsNotNone(anomaly_event, "anomalous prediction receipt was not found")

        normal_prediction = normal_event["outcome"]["predictions"][0]
        self.assertTrue(normal_prediction["sample_id"])
        false_negative = admin.ok(
            "POST",
            "/api/models/fine-tune",
            {
                "signature": SIGNATURE,
                "feedback_type": "false_negative",
                "sample_id": normal_prediction["sample_id"],
            },
            csrf=True,
        )["result"]
        self.assertEqual(false_negative["version"], 3)
        self.assertEqual(false_negative["feedback_type"], "false_negative")
        self.assertTrue(false_negative["applied"])
        self.assertLess(false_negative["new_threshold"], false_negative["old_threshold"])
        self.assertLessEqual(false_negative["new_threshold"], normal_prediction["anomaly_score"])
        self.assertEqual(false_negative["feedback_count"], 2)

        anomaly_prediction = anomaly_event["outcome"]["predictions"][0]
        false_positive = admin.ok(
            "POST",
            "/api/models/fine-tune",
            {
                "signature": SIGNATURE,
                "feedback_type": "false_positive",
                "sample_id": anomaly_prediction["sample_id"],
            },
            csrf=True,
        )["result"]
        self.assertEqual(false_positive["version"], 4)
        self.assertEqual(false_positive["feedback_type"], "false_positive")
        self.assertTrue(false_positive["applied"])
        self.assertGreater(false_positive["new_threshold"], anomaly_prediction["anomaly_score"])
        self.assertEqual(false_positive["feedback_count"], 3)

        detail = admin.ok(
            "GET",
            "/api/models/detail?signature=" + quote(SIGNATURE, safe=""),
        )
        self.assertEqual(detail["model"]["active_version"], 4)
        self.assertEqual(detail["model"]["feedback_count"], 3)
        self.assertEqual(detail["model"]["training_anomaly_count"], 1)
        self.assertTrue(detail["model"]["dataset_has_anomalies"])

        # Fallback restores the chosen artifact's threshold and feedback
        # snapshot while the model-level anomaly flag remains cumulative.
        fallback = admin.ok(
            "POST",
            "/api/models/fallback",
            {"signature": SIGNATURE, "version": 2},
            csrf=True,
        )["activation"]
        self.assertEqual(fallback["version"], 2)
        self.assertAlmostEqual(fallback["threshold"], first_feedback["new_threshold"])
        restored = admin.ok(
            "GET",
            "/api/models/detail?signature=" + quote(SIGNATURE, safe=""),
        )
        self.assertEqual(restored["model"]["feedback_count"], 1)
        self.assertTrue(restored["model"]["dataset_has_anomalies"])
        self.assertEqual(restored["model"]["training_anomaly_count"], 1)

        status, payload = admin.call(
            "POST",
            "/api/models/fine-tune",
            {
                "signature": SIGNATURE,
                "feedback_type": "false_positive",
                "sample_id": "pred:missing:0",
            },
            csrf=True,
        )
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "unknown_sample_error")
        status, payload = admin.call(
            "POST",
            "/api/models/fine-tune",
            {
                "signature": SIGNATURE,
                "feedback_type": "not_a_feedback",
                "sample_id": training_sample_id,
            },
            csrf=True,
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_feedback_type_error")
        status, payload = admin.call(
            "POST",
            "/api/models/training-errors",
            {"signature": SIGNATURE, "sample_id": training_sample_id},
            csrf=True,
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "model_not_training_error")

        maintenance = Client(self.base_url)
        maintenance.register("模型反馈维修员", "MF-MNT-01", "maintenance", "设备处")
        for path, body in (
            (
                "/api/models/training-errors",
                {"signature": SIGNATURE, "sample_id": training_sample_id},
            ),
            (
                "/api/models/fine-tune",
                {
                    "signature": SIGNATURE,
                    "feedback_type": "false_negative",
                    "sample_id": training_sample_id,
                },
            ),
        ):
            status, payload = maintenance.call("POST", path, body, csrf=True)
            self.assertEqual(status, 403, f"maintenance POST {path}: {payload}")
            self.assertEqual(payload["error"]["code"], "forbidden")

        audit = admin.ok("GET", "/api/audit?limit=200")["entries"]
        actions = {entry["action"] for entry in audit}
        self.assertIn("models.training_anomaly", actions)
        self.assertIn("models.fine_tune", actions)
        self.assertTrue(
            any(
                entry["action"] == "models.fine_tune" and entry["outcome"] == "error"
                for entry in audit
            ),
            "failed feedback requests must be audited",
        )

        admin.ok("POST", "/api/acquisition/stop", {"stream_id": stream_id}, csrf=True)


class AutoPromotionIntegrationTests(unittest.TestCase):
    def test_expired_training_model_is_promoted_on_model_host_start(self) -> None:
        ensure_backend_paths()
        from model_layer import ModelManager

        with tempfile.TemporaryDirectory(
            prefix="lab-monitor-auto-promote-", ignore_cleanup_errors=True
        ) as tmp:
            now = datetime.now(timezone.utc)
            clock = [now - timedelta(hours=25)]
            features = np.random.default_rng(42).normal(size=(20, 3))
            manager = ModelManager(Path(tmp) / "model_store", clock=lambda: clock[0])
            try:
                expired = manager.process("自动转正-到期模型", features)
                self.assertEqual(expired.total_samples, 20)
                clock[0] = now - timedelta(hours=1)
                fresh = manager.process("自动转正-未到期模型", features)
                self.assertEqual(fresh.total_samples, 20)
            finally:
                manager.close()

            gateway = GatewayProcess(tmp, services=True, timeout=45)
            try:
                admin = Client(gateway.url)
                admin.register("自动转正管理员", "AP-ADM-01", "system_admin")
                wait_services(admin, timeout=60)
                by_signature = {
                    item["signature"]: item
                    for item in admin.ok("GET", "/api/models")["models"]
                }
                expired_model = by_signature["自动转正-到期模型"]
                self.assertEqual(expired_model["status"], "active")
                self.assertEqual(expired_model["active_version"], 1)
                self.assertEqual(expired_model["available_versions"], [1])
                self.assertEqual(expired_model["promotion_mode"], "auto_24h")
                self.assertIsNotNone(expired_model["auto_promote_at"])
                self.assertIsNone(expired_model["auto_promote_remaining_seconds"])

                fresh_model = by_signature["自动转正-未到期模型"]
                self.assertEqual(fresh_model["status"], "training")
                self.assertIsNone(fresh_model["active_version"])
                self.assertIsNone(fresh_model["promotion_mode"])
                self.assertGreater(fresh_model["auto_promote_remaining_seconds"], 0)
                self.assertLessEqual(fresh_model["auto_promote_remaining_seconds"], 86400)

                status, payload = admin.call(
                    "POST",
                    "/api/models/promote",
                    {"signature": "自动转正-到期模型"},
                    csrf=True,
                )
                self.assertEqual(status, 409)
                self.assertEqual(payload["error"]["code"], "model_already_active_error")
            finally:
                gateway.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
