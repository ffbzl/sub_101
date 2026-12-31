"""Alert-level shortcut feedback and effective anomaly injection integration."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import quote

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from tests.support import Client, GatewayProcess, wait_for, wait_services

SIGNATURE = "告警快捷反馈-循环泵"


class AlertModelFeedbackIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(
            prefix="lab-monitor-alert-feedback-", ignore_cleanup_errors=True
        )
        cls.gateway = GatewayProcess(cls._tmp.name, services=True, timeout=45)
        cls.admin = Client(cls.gateway.url)
        created = cls.admin.register(
            "告警反馈管理员", "AF-ADM-01", "system_admin", "告警评测实验室"
        )
        cls.admin_id = created["user"]["id"]
        wait_services(cls.admin, timeout=60)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.gateway.close()
        cls._tmp.cleanup()

    def test_effective_injection_and_alert_feedback_survives_restart(self) -> None:
        admin = self.admin
        interval = admin.ok(
            "POST", "/api/acquisition/interval", {"seconds": 0.05}, csrf=True
        )
        self.assertEqual(interval["interval_seconds"], 0.05)
        started = admin.ok(
            "POST",
            "/api/acquisition/start",
            {"profile_id": "lab_circulation_loop_skab", "signature": SIGNATURE},
            csrf=True,
        )["event"]
        stream_id = started["stream_id"]

        wait_for(
            lambda: (
                lambda models: next(
                    (
                        item
                        for item in models
                        if item["signature"] == SIGNATURE
                        and item["training_samples"] >= 6
                    ),
                    None,
                )
            )(admin.ok("GET", "/api/models?status=training")["models"]),
            timeout=25,
            message="training samples did not accumulate",
        )
        admin.ok("POST", "/api/acquisition/pause", {}, csrf=True)
        # 本用例训练样本中混有源异常候选；按新语义先做模型级训练期异常报告，
        # 使转正拟合按“训练例中有异常值”处理并可检出随后的注入异常。
        admin.ok(
            "POST",
            "/api/models/training-errors",
            {"signature": SIGNATURE},
            csrf=True,
        )
        admin.ok("POST", "/api/models/promote", {"signature": SIGNATURE}, csrf=True)

        # 每个注入请求只发送一条异常数据；旧前端的重试字段被忽略，不再
        # 在网关内循环到模型判异。测试需要判异告警时可显式多次点击/请求。
        injected = None
        for attempt in range(20):
            body = {"stream_id": stream_id}
            if attempt == 0:
                body.update({"ensure_anomaly": True, "max_attempts": 20})
            candidate = admin.ok(
                "POST", "/api/acquisition/inject", body, csrf=True
            )
            self.assertEqual(candidate["attempts"], 1)
            self.assertEqual(len(candidate["event_ids"]), 1)
            if candidate["effective"]:
                injected = candidate
                break
        self.assertIsNotNone(
            injected, "no single anomaly injection was judged anomalous within 20 requests"
        )
        assert injected is not None
        self.assertTrue(injected["effective"])
        self.assertEqual(injected["reason"], "anomaly_detected")
        self.assertEqual(injected["attempts"], 1)
        self.assertEqual(len(injected["event_ids"]), 1)
        final_event = injected["event"]
        self.assertEqual(final_event["outcome_kind"], "prediction")
        prediction = final_event["outcome"]["predictions"][0]
        self.assertTrue(prediction["is_anomaly"])
        self.assertIsInstance(prediction["sample_id"], str)
        sample_id = prediction["sample_id"]

        alert = wait_for(
            lambda: next(
                (
                    item
                    for item in admin.ok("GET", "/api/work-orders/alerts?limit=20")[
                        "alerts"
                    ]
                    if item["device_signature"] == SIGNATURE
                ),
                None,
            ),
            timeout=10,
            message="alert was not created after effective injection",
        )
        alert_id = alert["id"]
        reference = alert["model_feedback"]
        self.assertTrue(reference["available"])
        self.assertEqual(reference["signature"], SIGNATURE)
        self.assertEqual(reference["sample_id"], sample_id)
        self.assertEqual(reference["event_id"], final_event["event_id"])
        self.assertEqual(reference["model_version"], 1)
        self.assertEqual(reference["anomaly_score"], prediction["anomaly_score"])
        self.assertEqual(
            admin.ok(
                "GET", "/api/work-orders/alerts/" + quote(alert_id, safe="")
            )["model_feedback"]["sample_id"],
            sample_id,
        )

        state = admin.ok("GET", "/api/work-orders/state")
        device = next(
            item for item in state["devices"] if item["signature"] == SIGNATURE
        )
        active_alerts = device["alerts"]["active"]
        self.assertTrue(
            any(
                item["id"] == alert_id
                and item.get("model_feedback", {}).get("sample_id") == sample_id
                for item in active_alerts
            )
        )
        self.assertEqual(device["health"]["available"], True)
        self.assertEqual(state["summary"]["active_alert_count"], 1)

        model_before = admin.ok(
            "GET", "/api/models/detail?signature=" + quote(SIGNATURE, safe="")
        )["model"]
        self.assertEqual(model_before["active_version"], 1)
        self.assertEqual(model_before["feedback_count"], 0)
        admin.ok("POST", "/api/acquisition/stop", {"stream_id": stream_id}, csrf=True)

        links_path = Path(self._tmp.name) / "alert_feedback_links.json"
        self.assertTrue(links_path.is_file())
        admin.ok("POST", "/api/system/shutdown", {}, csrf=True)
        returncode = self.gateway.close(terminate=False)
        self.assertEqual(returncode, 0)

        type(self).gateway = GatewayProcess(self._tmp.name, services=True, timeout=45)
        restarted = Client(self.gateway.url)
        restarted.login(self.admin_id)
        type(self).admin = restarted
        wait_services(restarted, timeout=60)
        # The new acquisition host has no in-memory history; the link must come
        # from the frontend sidecar and still permit real model fine-tuning.
        self.assertEqual(
            restarted.ok("GET", "/api/acquisition/history?limit=200")["events"], []
        )
        restored_alert = restarted.ok(
            "GET", "/api/work-orders/alerts/" + quote(alert_id, safe="")
        )
        self.assertEqual(restored_alert["status"], "open")
        self.assertTrue(restored_alert["model_feedback"]["available"])
        self.assertEqual(restored_alert["model_feedback"]["sample_id"], sample_id)

        feedback = restarted.ok(
            "POST",
            "/api/models/fine-tune",
            {
                "signature": SIGNATURE,
                "feedback_type": "false_positive",
                "sample_id": sample_id,
            },
            csrf=True,
        )["result"]
        self.assertEqual(feedback["version"], 2)
        self.assertEqual(feedback["previous_version"], 1)
        self.assertEqual(feedback["feedback_type"], "false_positive")
        self.assertGreaterEqual(feedback["feedback_count"], 1)
        self.assertEqual(feedback["sample_id"], sample_id)
        detail = restarted.ok(
            "GET", "/api/models/detail?signature=" + quote(SIGNATURE, safe="")
        )
        self.assertEqual(detail["model"]["active_version"], 2)
        self.assertEqual(detail["model"]["feedback_count"], 1)
        self.assertTrue(detail["model"]["dataset_has_anomalies"])

        after_feedback = restarted.ok(
            "GET", "/api/work-orders/alerts/" + quote(alert_id, safe="")
        )
        self.assertEqual(after_feedback["status"], "open")
        self.assertEqual(after_feedback["model_feedback"]["sample_id"], sample_id)

        audit = restarted.ok("GET", "/api/audit?limit=100")["entries"]
        inject_entries = [
            entry for entry in audit if entry["action"] == "acquisition.inject_anomaly"
        ]
        self.assertTrue(inject_entries)
        self.assertTrue(all(entry["detail"]["attempts"] == 1 for entry in inject_entries))
        self.assertTrue(
            any(
                entry["detail"]["effective"] is True
                and entry["detail"]["event_id"] == final_event["event_id"]
                for entry in inject_entries
            )
        )
        self.assertNotIn("ensure_anomaly", inject_entries[0]["detail"])
        self.assertIn(
            "models.fine_tune", {entry["action"] for entry in audit}
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
