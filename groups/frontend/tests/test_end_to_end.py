"""Real browser-free end-to-end flow against the actual model/data modules."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import quote

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from frontend import __version__ as FRONTEND_VERSION
from tests.support import (
    Client,
    GatewayProcess,
    processes_by_name,
    wait_for,
    wait_services,
)

SIGNATURE = "E2E-循环泵-主模型"
TRAINING_SIGNATURE = "E2E-训练期-仅管理员可见"
RESTART_SIGNATURE = "E2E-独立关闭-循环泵"


def detail_url(signature: str) -> str:
    return "/api/models/detail?signature=" + quote(signature, safe="")


class FrontendEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(
            prefix="lab-monitor-e2e-api-", ignore_cleanup_errors=True
        )
        cls.gateway = GatewayProcess(cls._tmp.name, services=True, timeout=45)
        cls.base_url = cls.gateway.url
        cls.admin = Client(cls.base_url)
        created = cls.admin.register("集成管理员", "E2E-ADM-01", "system_admin", "集成测试实验室")
        cls.admin_id = created["user"]["id"]
        wait_services(cls.admin, timeout=60)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.gateway.close()
        cls._tmp.cleanup()

    def test_full_frontend_flow(self) -> None:
        admin = self.admin
        processes = processes_by_name(admin)
        self.assertEqual(processes["model"]["state"], "running")
        self.assertEqual(processes["acquisition"]["state"], "running")
        system = admin.ok("GET", "/api/system/processes")
        self.assertEqual(system["runtime"]["model_layer_version"], "0.3.0")
        self.assertEqual(system["runtime"]["data_acquisition_version"], "0.1.0")
        self.assertEqual(system["runtime"]["sklearn_version"], "1.9.1")
        self.assertEqual(
            set(system["runtime"]["model_capabilities"]),
            {"auto_promote_24h", "training_anomaly", "feedback_fine_tune"},
        )
        self.assertEqual(system["gateway"]["version"], FRONTEND_VERSION)
        profiles = admin.ok("GET", "/api/profiles")["profiles"]
        self.assertEqual(len(profiles), 5)
        self.assertEqual(
            {profile["profile_id"] for profile in profiles},
            {
                "lab_batch_distillation",
                "lab_circulation_loop_skab",
                "general_hydraulic_test_rig",
                "lab_ult_freezer_806016",
                "lab_ult_freezer_806269",
            },
        )
        profiles_by_id = {profile["profile_id"]: profile for profile in profiles}
        self.assertEqual(
            profiles_by_id["lab_circulation_loop_skab"]["anomaly_injection_source"],
            "source_anomaly",
        )
        self.assertTrue(profiles_by_id["lab_circulation_loop_skab"]["has_annotations"])
        self.assertEqual(
            profiles_by_id["general_hydraulic_test_rig"]["anomaly_injection_source"],
            "random_generated_anomaly",
        )
        self.assertFalse(profiles_by_id["general_hydraulic_test_rig"]["has_annotations"])

        # 1) data acquisition -> training model ---------------------------------
        changed = admin.ok("POST", "/api/acquisition/interval", {"seconds": 0.05}, csrf=True)
        self.assertEqual(changed["interval_seconds"], 0.05)
        started = admin.ok(
            "POST",
            "/api/acquisition/start",
            {"profile_id": "lab_circulation_loop_skab", "signature": SIGNATURE},
            csrf=True,
        )
        first_event = started["event"]
        self.assertTrue(first_event["ok"])
        self.assertEqual(first_event["outcome_kind"], "training")
        self.assertEqual(first_event["feature_dim"], 32)
        stream_id = first_event["stream_id"]

        def training_ready():
            status = admin.ok("GET", "/api/acquisition/status")["status"]
            stream = next((item for item in status["streams"] if item["stream_id"] == stream_id), None)
            if not stream or stream["events_sent"] < 4:
                return None
            models = admin.ok("GET", "/api/models?status=training")["models"]
            model = next((item for item in models if item["signature"] == SIGNATURE), None)
            return model if model and model["training_samples"] >= 4 else None

        training_model = wait_for(training_ready, timeout=20, message="training samples did not accumulate")
        self.assertEqual(training_model["status"], "training")
        self.assertIsNone(training_model["active_version"])
        self.assertEqual(training_model["available_versions"], [])
        self.assertTrue(training_model["auto_promote_at"])
        self.assertGreater(training_model["auto_promote_remaining_seconds"], 0)
        self.assertFalse(training_model["dataset_has_anomalies"])
        self.assertEqual(training_model["training_anomaly_count"], 0)
        self.assertEqual(training_model["feedback_count"], 0)
        self.assertIsNone(training_model["promotion_mode"])
        detail = admin.ok("GET", detail_url(SIGNATURE))
        self.assertEqual(detail["model"]["status"], "training")
        self.assertEqual(detail["artifacts"], [])

        # 2) promote -> v1, then real raw predictions ----------------------------
        promoted = admin.ok(
            "POST", "/api/models/promote", {"signature": SIGNATURE}, csrf=True
        )["activation"]
        self.assertEqual(promoted["version"], 1)
        self.assertIsNone(promoted["previous_version"])
        self.assertEqual(promoted["contamination"], 0.05)
        detail = admin.ok("GET", detail_url(SIGNATURE))
        self.assertEqual(detail["model"]["status"], "active")
        self.assertEqual(detail["model"]["active_version"], 1)
        self.assertEqual(detail["model"]["available_versions"], [1])
        self.assertEqual(detail["model"]["promotion_mode"], "manual")
        self.assertEqual(detail["model"]["training_anomaly_count"], 0)
        self.assertEqual(detail["model"]["feedback_count"], 0)
        self.assertEqual(len(detail["artifacts"]), 1)
        self.assertEqual(detail["artifacts"][0]["promotion_mode"], "manual")
        self.assertAlmostEqual(detail["artifacts"][0]["threshold"], promoted["threshold"])
        self.assertAlmostEqual(detail["model"]["threshold"], promoted["threshold"])
        self.assertGreaterEqual(promoted["threshold"], -5.0)

        def predictions():
            events = admin.ok("GET", "/api/acquisition/history?limit=200")["events"]
            return [
                event
                for event in events
                if event["signature"] == SIGNATURE
                and event["ok"]
                and event["outcome_kind"] == "prediction"
            ]

        wait_for(lambda: len(predictions()) >= 2, timeout=15, message="model did not return predictions")
        injected_response = admin.ok(
            "POST", "/api/acquisition/inject", {"stream_id": stream_id}, csrf=True
        )
        self.assertEqual(injected_response["attempts"], 1)
        self.assertEqual(len(injected_response["event_ids"]), 1)
        injected = injected_response["event"]
        self.assertTrue(injected["ok"])
        self.assertEqual(injected["input_kind"], "anomaly")
        self.assertEqual(injected["provenance"], "source_anomaly")
        self.assertEqual(injected["outcome_kind"], "prediction")
        self.assertEqual(len(injected["outcome"]["predictions"]), 1)
        self.assertIsInstance(injected["outcome"]["predictions"][0]["is_anomaly"], bool)
        self.assertIsInstance(injected["outcome"]["predictions"][0]["anomaly_score"], float)
        self.assertEqual(injected["outcome"]["model_version"], 1)
        self.assertAlmostEqual(injected["outcome"]["threshold"], promoted["threshold"])

        # 3) readapt (threshold only), invalid contamination, fallback resolve ----
        readapted = admin.ok(
            "POST",
            "/api/models/readapt",
            {"signature": SIGNATURE, "contamination": 0.1},
            csrf=True,
        )["activation"]
        self.assertEqual(readapted["version"], 2)
        self.assertEqual(readapted["previous_version"], 1)
        self.assertEqual(readapted["contamination"], 0.1)
        self.assertEqual(admin.ok("GET", detail_url(SIGNATURE))["model"]["active_version"], 2)

        status, payload = admin.call(
            "POST",
            "/api/models/readapt",
            {"signature": SIGNATURE, "contamination": 0.6},
            csrf=True,
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertEqual(admin.ok("GET", detail_url(SIGNATURE))["model"]["active_version"], 2)

        fallback = admin.ok(
            "POST", "/api/models/fallback", {"signature": SIGNATURE, "version": 1}, csrf=True
        )["activation"]
        self.assertEqual(fallback["version"], 1)
        self.assertEqual(fallback["requested_version"], 1)
        self.assertEqual(fallback["previous_version"], 2)
        nearest = admin.ok(
            "POST", "/api/models/fallback", {"signature": SIGNATURE, "version": 99}, csrf=True
        )["activation"]
        self.assertEqual(nearest["version"], 2)
        self.assertEqual(nearest["requested_version"], 99)
        readapted_again = admin.ok(
            "POST", "/api/models/readapt", {"signature": SIGNATURE}, csrf=True
        )["activation"]
        self.assertEqual(readapted_again["version"], 3, "fallback must not consume next_version")
        self.assertEqual(readapted_again["previous_version"], 2)
        detail = admin.ok("GET", detail_url(SIGNATURE))
        self.assertEqual(detail["model"]["available_versions"], [1, 2, 3])
        self.assertEqual(detail["model"]["active_version"], 3)
        self.assertEqual(len(detail["artifacts"]), 3)
        self.assertEqual(admin.ok("POST", "/api/acquisition/stop", {"stream_id": stream_id}, csrf=True)["stopped_stream_id"], stream_id)
        status_after_stop = admin.ok("GET", "/api/acquisition/status")["status"]
        self.assertEqual(status_after_stop["streams"], [])

        # An unlabeled profile has no annotated anomaly window to select; the
        # data-acquisition random generator produces exactly one candidate.
        hydraulic_signature = "E2E-液压-无标注随机异常"
        hydraulic_started = admin.ok(
            "POST",
            "/api/acquisition/start",
            {
                "profile_id": "general_hydraulic_test_rig",
                "signature": hydraulic_signature,
            },
            csrf=True,
        )["event"]
        self.assertEqual(hydraulic_started["outcome_kind"], "training")
        self.assertEqual(hydraulic_started["feature_dim"], 136)
        hydraulic_stream_id = hydraulic_started["stream_id"]
        admin.ok("POST", "/api/models/promote", {"signature": hydraulic_signature}, csrf=True)
        hydraulic_response = admin.ok(
            "POST",
            "/api/acquisition/inject",
            {
                "stream_id": hydraulic_stream_id,
                # legacy retry options are ignored: exactly one candidate is sent
                "ensure_anomaly": True,
                "max_attempts": 20,
            },
            csrf=True,
        )
        self.assertEqual(hydraulic_response["attempts"], 1)
        self.assertEqual(len(hydraulic_response["event_ids"]), 1)
        hydraulic_event = hydraulic_response["event"]
        self.assertTrue(hydraulic_event["ok"])
        self.assertEqual(hydraulic_event["input_kind"], "anomaly")
        self.assertEqual(hydraulic_event["provenance"], "random_generated_anomaly")
        self.assertIsNone(hydraulic_event["source_label"])
        self.assertEqual(hydraulic_event["outcome_kind"], "prediction")
        self.assertEqual(hydraulic_event["feature_dim"], 136)
        admin.ok(
            "POST",
            "/api/acquisition/stop",
            {"stream_id": hydraulic_stream_id},
            csrf=True,
        )

        # 4) second signature stays in training for role visibility --------------
        second = admin.ok(
            "POST",
            "/api/acquisition/start",
            {"profile_id": "lab_circulation_loop_skab", "signature": TRAINING_SIGNATURE},
            csrf=True,
        )["event"]
        self.assertEqual(second["outcome_kind"], "training")
        training_stream_id = second["stream_id"]

        maintenance = Client(self.base_url)
        maintenance.register("集成维修员", "E2E-MNT-01", "maintenance")
        visible = maintenance.ok("GET", "/api/models")["models"]
        self.assertTrue(visible)
        self.assertTrue(all(item["status"] == "active" for item in visible))
        self.assertIn(SIGNATURE, {item["signature"] for item in visible})
        self.assertNotIn(TRAINING_SIGNATURE, {item["signature"] for item in visible})
        for path in ("/api/models?status=training", detail_url(TRAINING_SIGNATURE), "/api/audit?limit=5"):
            status, payload = maintenance.call("GET", path)
            self.assertEqual(status, 403, f"maintenance GET {path}: {payload}")
        maintenance.ok("GET", detail_url(SIGNATURE))
        for path, body in (
            ("/api/models/promote", {"signature": TRAINING_SIGNATURE}),
            ("/api/models/readapt", {"signature": SIGNATURE}),
            ("/api/models/fallback", {"signature": SIGNATURE, "version": 1}),
            ("/api/models/training-errors", {"signature": "x", "sample_id": "train:x"}),
            (
                "/api/models/fine-tune",
                {"signature": "x", "feedback_type": "false_positive", "sample_id": "train:x"},
            ),
            ("/api/acquisition/start", {"profile_id": "lab_circulation_loop_skab", "signature": "不能启动"}),
            ("/api/acquisition/inject", {"stream_id": training_stream_id}),
            ("/api/acquisition/pause", {}),
            ("/api/acquisition/interval", {"seconds": 2.0}),
            ("/api/system/start", {"targets": ["model"]}),
            ("/api/system/stop", {"targets": ["model"]}),
        ):
            status, payload = maintenance.call("POST", path, body, csrf=True)
            self.assertEqual(status, 403, f"maintenance POST {path}: {payload}")
        maintenance.ok("GET", "/api/acquisition/status")
        maintenance.ok("GET", "/api/acquisition/history?limit=5")
        maintenance.ok("GET", "/api/profiles")
        processes = maintenance.ok("GET", "/api/system/processes")["processes"]
        self.assertTrue(all("log_file" not in item for item in processes))

        lab_admin = Client(self.base_url)
        lab_admin.register("集成实验管理员", "E2E-LAB-01", "lab_admin", "集成测试实验室")
        lab_permissions = lab_admin.ok("GET", "/api/auth/me")["permissions"]
        self.assertIn("models.training_anomaly", lab_permissions)
        self.assertIn("models.fine_tune", lab_permissions)
        training_list = lab_admin.ok("GET", "/api/models?status=training")["models"]
        self.assertIn(TRAINING_SIGNATURE, {item["signature"] for item in training_list})
        status, payload = lab_admin.call("GET", "/api/audit?limit=5")
        self.assertEqual(status, 403)
        status, payload = lab_admin.call("POST", "/api/system/shutdown", {}, csrf=True)
        self.assertEqual(status, 403)
        self.assertTrue(lab_admin.ok("POST", "/api/acquisition/pause", {}, csrf=True)["paused"])
        self.assertFalse(lab_admin.ok("POST", "/api/acquisition/resume", {}, csrf=True)["paused"])
        readapt_by_lab = lab_admin.ok(
            "POST", "/api/models/readapt", {"signature": SIGNATURE}, csrf=True
        )["activation"]
        self.assertEqual(readapt_by_lab["version"], 4)

        audit = admin.ok("GET", "/api/audit?limit=200")["entries"]
        actions = {entry["action"] for entry in audit}
        for expected in (
            "auth.register",
            "acquisition.start_device",
            "acquisition.inject_anomaly",
            "acquisition.set_interval",
            "models.promote",
            "models.readapt",
            "models.fallback",
        ):
            self.assertIn(expected, actions)
        failed = [entry for entry in audit if entry["outcome"] == "error"]
        self.assertTrue(failed, "rejected host operations must remain visible in the local audit trail")

        # 5) logout may close both hosts; login again and start them from UI API --
        logout = admin.ok(
            "POST",
            "/api/auth/logout",
            {"close": ["model", "acquisition"]},
            csrf=True,
            timeout=30.0,
        )
        self.assertEqual(set(logout["closed"]), {"model", "acquisition"})
        self.assertEqual({item["state"] for item in logout["processes"]}, {"stopped"})
        status, payload = admin.call("GET", "/api/system/processes")
        self.assertEqual(status, 401)

        admin2 = Client(self.base_url)
        admin2.login(self.admin_id)
        self.assertEqual({item["state"] for item in processes_by_name(admin2).values()}, {"stopped"})
        admin2.ok(
            "POST",
            "/api/system/start",
            {"targets": ["model", "acquisition"]},
            csrf=True,
            timeout=60.0,
        )
        wait_services(admin2, timeout=60)
        detail = admin2.ok("GET", detail_url(SIGNATURE))
        self.assertEqual(detail["model"]["available_versions"], [1, 2, 3, 4])
        self.assertEqual(detail["model"]["active_version"], 4)
        self.assertEqual(admin2.ok("GET", "/api/acquisition/status")["status"]["streams"], [])

        # 6) model host alone can be stopped; acquisition records failed events ---
        restart_stream = admin2.ok(
            "POST",
            "/api/acquisition/start",
            {"profile_id": "lab_circulation_loop_skab", "signature": RESTART_SIGNATURE},
            csrf=True,
        )["event"]
        restart_stream_id = restart_stream["stream_id"]
        self.assertEqual(restart_stream["outcome_kind"], "training")
        single_stop = admin2.ok(
            "POST", "/api/system/stop", {"targets": ["model"]}, csrf=True, timeout=30.0
        )
        states = {item["name"]: item["state"] for item in single_stop["processes"]}
        self.assertEqual(states, {"model": "stopped", "acquisition": "running"})

        def failed_acquisition_events():
            events = admin2.ok("GET", "/api/acquisition/history?limit=100")["events"]
            return [
                event
                for event in events
                if event["signature"] == RESTART_SIGNATURE and not event["ok"]
            ]

        errors = wait_for(
            failed_acquisition_events,
            timeout=20,
            message="acquisition should report explicit failures while model host is down",
        )
        self.assertIn("RemoteModelCallError", errors[-1]["error"] or "")
        self.assertIsNone(errors[-1]["outcome"])
        admin2.ok(
            "POST", "/api/system/start", {"targets": ["model"]}, csrf=True, timeout=60.0
        )
        wait_services(admin2, states={"model": "running", "acquisition": "running"}, timeout=60)
        recovered = admin2.ok(
            "POST", "/api/acquisition/inject", {"stream_id": restart_stream_id}, csrf=True
        )["event"]
        self.assertTrue(recovered["ok"], recovered)
        self.assertEqual(recovered["outcome_kind"], "training")

        # 7) stop whole gateway, restart it on the same runtime directory ---------
        admin2.ok("POST", "/api/system/shutdown", {}, csrf=True)
        returncode = self.gateway.close(terminate=False)
        self.assertEqual(returncode, 0)
        type(self).gateway = GatewayProcess(self._tmp.name, services=True, timeout=45)
        admin3 = Client(self.gateway.url)
        admin3.login(self.admin_id)
        wait_services(admin3, timeout=60)
        models = admin3.ok("GET", "/api/models")["models"]
        by_signature = {item["signature"]: item for item in models}
        self.assertEqual(by_signature[SIGNATURE]["status"], "active")
        self.assertEqual(by_signature[SIGNATURE]["active_version"], 4)
        self.assertEqual(by_signature[SIGNATURE]["available_versions"], [1, 2, 3, 4])
        self.assertEqual(by_signature[TRAINING_SIGNATURE]["status"], "training")
        self.assertEqual(by_signature[RESTART_SIGNATURE]["status"], "training")
        self.assertEqual(admin3.ok("GET", "/api/acquisition/status")["status"]["streams"], [])
        admin3.ok("POST", "/api/auth/logout", {"close": ["model", "acquisition"]}, csrf=True, timeout=30.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
