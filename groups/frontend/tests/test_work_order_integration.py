"""Real frontend-gateway integration with work_order 0.1.0.

Covers the RPC adapters, background/opportunistic history sync, roster,
alert -> work order -> repair -> reopen -> verify closure, permissions,
notifications, statistics, model-version stale health and model-host outage.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import quote

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from tests.support import Client, GatewayProcess, wait_for, wait_services

SIGNATURE = "工单集成-循环泵-主模型"
TECH_ID = "WO-MNT-001"


class WorkOrderGatewayIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(
            prefix="lab-monitor-work-order-test-", ignore_cleanup_errors=True
        )
        cls.gateway = GatewayProcess(cls._tmp.name, services=True, timeout=45)
        cls.base_url = cls.gateway.url
        cls.admin = Client(cls.base_url)
        admin = cls.admin.register("工单管理员", "WO-ADM-001", "system_admin", "集成测试实验室")
        cls.admin_id = admin["user"]["id"]
        wait_services(cls.admin, timeout=60)
        cls.tech = Client(cls.base_url)
        tech = cls.tech.register("工单维修员", TECH_ID, "maintenance", "设备处")
        cls.tech_id = tech["user"]["id"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.gateway.close()
        cls._tmp.cleanup()

    def test_full_work_order_integration_flow(self) -> None:
        admin, tech = self.admin, self.tech

        meta = admin.ok("GET", "/api/work-orders/meta")
        self.assertEqual(meta["module"], "work_order")
        self.assertEqual(meta["version"], "0.1.0")
        self.assertIn("work_orders.create", meta["permissions"])
        self.assertEqual(meta["labels"]["grades"]["critical"], "紧急")
        tech_meta = tech.ok("GET", "/api/work-orders/meta")
        self.assertIn("work_orders.claim", tech_meta["permissions"])
        self.assertNotIn("work_orders.verify", tech_meta["permissions"])
        self.assertEqual(meta["orders"]["active_work_order_statuses"], ["assigned", "completed", "in_progress", "open"])

        # Technician roster belongs to work_order; identity signing up alone is not enough.
        created = admin.ok(
            "POST",
            "/api/work-orders/technicians",
            {
                "employee_id": TECH_ID,
                "name": "工单维修员",
                "department": "设备处",
                "skills": ["循环泵", "振动分析"],
                "on_duty": True,
                "max_open_work_orders": 5,
            },
            csrf=True,
        )
        self.assertEqual(created["employee_id"], TECH_ID)
        self.assertEqual(created["load"], 0)
        status, duplicate = admin.call(
            "POST",
            "/api/work-orders/technicians",
            {"employee_id": TECH_ID, "name": "重复人员"},
            csrf=True,
        )
        self.assertEqual(status, 409)
        self.assertEqual(duplicate["error"]["code"], "technician_exists")

        # PATCH partial update; explicit False must survive.
        off_duty = admin.ok(
            "PATCH", f"/api/work-orders/technicians/{TECH_ID}", {"on_duty": False}, csrf=True
        )
        self.assertFalse(off_duty["on_duty"])
        on_duty = admin.ok(
            "PATCH", f"/api/work-orders/technicians/{TECH_ID}", {"on_duty": True}, csrf=True
        )
        self.assertTrue(on_duty["on_duty"])
        status, bad = admin.call(
            "PATCH",
            f"/api/work-orders/technicians/{TECH_ID}",
            {"unknown_field": 1},
            csrf=True,
        )
        self.assertEqual(status, 400)
        self.assertEqual(bad["error"]["code"], "invalid_request")

        # Real model training -> administration sees training device, maintenance does not.
        admin.ok("POST", "/api/acquisition/interval", {"seconds": 0.05}, csrf=True)
        started = admin.ok(
            "POST",
            "/api/acquisition/start",
            {"profile_id": "lab_circulation_loop_skab", "signature": SIGNATURE},
            csrf=True,
        )["event"]
        stream_id = started["stream_id"]
        self.assertEqual(started["outcome_kind"], "training")

        training_state = wait_for(
            lambda: (
                lambda state: next(
                    (item for item in state["devices"] if item["signature"] == SIGNATURE and item["model"]["state"] == "training"),
                    None,
                )
            )(admin.ok("GET", "/api/work-orders/state")),
            timeout=20,
            message="admin state should expose the training device",
        )
        self.assertFalse(training_state["health"]["available"])
        self.assertIsNone(training_state["health"]["score"])
        self.assertEqual(training_state["health"]["stale_reasons"], ["model_training"])
        tech_state = tech.ok("GET", "/api/work-orders/state")
        self.assertNotIn(SIGNATURE, {item["signature"] for item in tech_state["devices"]})

        wait_for(
            lambda: (
                lambda models: next(
                    (m for m in models if m["signature"] == SIGNATURE and m["training_samples"] >= 4),
                    None,
                )
            )(admin.ok("GET", "/api/models?status=training")["models"]),
            timeout=20,
            message="training samples did not accumulate",
        )
        promoted = admin.ok(
            "POST", "/api/models/promote", {"signature": SIGNATURE}, csrf=True
        )["activation"]
        self.assertEqual(promoted["version"], 1)

        def fresh_health():
            state = admin.ok("GET", "/api/work-orders/state")
            device = next((item for item in state["devices"] if item["signature"] == SIGNATURE), None)
            if device and device["model"]["state"] == "active" and device["health"]["available"]:
                if device["health"]["observation_count"] >= 1 and device["health"]["latest_observation"]["model_version"] == 1:
                    return device
            return None

        device = wait_for(fresh_health, timeout=25, message="health did not become available for v1 predictions")
        self.assertGreaterEqual(device["health"]["score"], 0.0)
        self.assertLessEqual(device["health"]["score"], 100.0)
        self.assertIn(device["health"]["band"], {"healthy", "watch", "degraded", "critical"})
        self.assertFalse(device["health"]["stale"])
        self.assertIsNotNone(device["health"]["latest_observation"]["severity"])

        # Trigger real anomalous predictions until work_order creates an alert.
        alert = None
        for _ in range(50):
            injected = admin.ok(
                "POST", "/api/acquisition/inject", {"stream_id": stream_id}, csrf=True
            )["event"]
            self.assertTrue(injected["ok"], injected)
            active = admin.ok("GET", "/api/work-orders/alerts?active_only=1&limit=5")["alerts"]
            if active:
                alert = active[0]
                break
        self.assertIsNotNone(alert, "model anomalies did not produce an alert")
        alert_id = alert["id"]
        self.assertEqual(alert["device_signature"], SIGNATURE)
        self.assertIn(alert["grade"], {"low", "medium", "high", "critical"})
        self.assertEqual(alert["responsible_employee_id"], TECH_ID)
        self.assertTrue(alert["is_active"])
        self.assertGreaterEqual(alert["occurrences"], 1)
        self.assertEqual(alert["model_version"], 1)

        # Maintenance cannot perform admin alert transitions.
        status, denied = tech.call(
            "POST", f"/api/work-orders/alerts/{alert_id}/ack", {"note": "x"}, csrf=True
        )
        self.assertEqual(status, 403)
        self.assertEqual(denied["error"]["code"], "forbidden")
        status, denied = tech.call("POST", "/api/work-orders", {"signature": "x", "title": "x"}, csrf=True)
        self.assertEqual(status, 403)

        acked = admin.ok(
            "POST", f"/api/work-orders/alerts/{alert_id}/ack", {"note": "已确认，安排检修"}, csrf=True
        )
        self.assertEqual(acked["status"], "acknowledged")
        converted = admin.ok(
            "POST", f"/api/work-orders/alerts/{alert_id}/convert", {}, csrf=True
        )
        wo_id = converted["id"]
        self.assertEqual(converted["source"], "alert")
        self.assertEqual(converted["source_alert_id"], alert_id)
        self.assertEqual(converted["assignee_employee_id"], TECH_ID)
        self.assertEqual(converted["status"], "assigned")
        self.assertEqual(converted["alert_context"]["model_version"], 1)
        repeated = admin.ok(
            "POST", f"/api/work-orders/alerts/{alert_id}/convert", {}, csrf=True
        )
        self.assertEqual(repeated["id"], wo_id, "conversion must be idempotent while linked order is active")
        converted_alert = admin.ok("GET", f"/api/work-orders/alerts/{alert_id}")
        self.assertEqual(converted_alert["status"], "converted")
        self.assertEqual(converted_alert["work_order_id"], wo_id)

        # Manual work order: maintenance claims, accepts, admin cancels.
        manual = admin.ok(
            "POST",
            "/api/work-orders",
            {
                "signature": "手动点检设备-WO",
                "title": "手动点检与润滑",
                "description": "按季度计划执行。",
                "priority": "low",
            },
            csrf=True,
        )
        self.assertEqual(manual["status"], "open")
        self.assertEqual(manual["source"], "manual")
        self.assertIsNone(manual["assignee_employee_id"])
        claimed = tech.ok(
            "POST", f"/api/work-orders/{manual['id']}/claim", {}, csrf=True
        )
        self.assertEqual(claimed["status"], "assigned")
        self.assertEqual(claimed["assignee_employee_id"], TECH_ID)
        accepted = tech.ok(
            "POST", f"/api/work-orders/{manual['id']}/accept", {}, csrf=True
        )
        self.assertEqual(accepted["status"], "in_progress")
        cancelled = admin.ok(
            "POST",
            f"/api/work-orders/{manual['id']}/cancel",
            {"reason": "计划调整，改期执行"},
            csrf=True,
        )
        self.assertEqual(cancelled["status"], "cancelled")

        # Main alert-linked work order: accept -> record -> complete -> reopen -> complete -> verify.
        accepted_wo = tech.ok("POST", f"/api/work-orders/{wo_id}/accept", {}, csrf=True)
        self.assertEqual(accepted_wo["status"], "in_progress")
        self.assertIsNotNone(accepted_wo["accepted_at"])
        detail = tech.ok("GET", f"/api/work-orders/{wo_id}")
        self.assertEqual(detail["alert_context"]["alert_id"], alert_id)
        note = tech.ok(
            "POST",
            f"/api/work-orders/{wo_id}/records",
            {"content": "检查轴承与联轴器，准备更换轴承。", "kind": "diagnosis"},
            csrf=True,
        )
        self.assertEqual(note["kind"], "diagnosis")
        part_record = tech.ok(
            "POST",
            f"/api/work-orders/{wo_id}/records",
            {
                "content": "更换主轴轴承并补充润滑脂，试运行振动恢复正常。",
                "kind": "part_replacement",
                "parts": [{"name": "轴承 6205", "quantity": 2, "unit": "件"}],
            },
            csrf=True,
        )
        self.assertEqual(part_record["parts"][0]["name"], "轴承 6205")
        status, invalid_part = tech.call(
            "POST",
            f"/api/work-orders/{wo_id}/records",
            {"content": "出错记录", "kind": "part_replacement"},
            csrf=True,
        )
        self.assertEqual(status, 400)
        self.assertEqual(invalid_part["error"]["code"], "invalid_request")
        status, denied = tech.call(
            "POST", f"/api/work-orders/{wo_id}/assign", {"employee_id": TECH_ID}, csrf=True
        )
        self.assertEqual(status, 403)
        completed = tech.ok(
            "POST",
            f"/api/work-orders/{wo_id}/complete",
            {"resolution_summary": "更换轴承并试运行正常"},
            csrf=True,
        )
        self.assertEqual(completed["status"], "completed")
        reopened = admin.ok(
            "POST",
            f"/api/work-orders/{wo_id}/reopen",
            {"reason": "请补充连续运行观察记录"},
            csrf=True,
        )
        self.assertEqual(reopened["status"], "in_progress")
        self.assertEqual(reopened["reopen_count"], 1)
        self.assertIsNone(reopened["completed_at"])
        tech.ok(
            "POST",
            f"/api/work-orders/{wo_id}/records",
            {"content": "补充试运行 30 分钟观察，振动与温度稳定。", "kind": "repair"},
            csrf=True,
        )
        completed_again = tech.ok(
            "POST",
            f"/api/work-orders/{wo_id}/complete",
            {"resolution_summary": "补充观察后运行稳定"},
            csrf=True,
        )
        self.assertEqual(completed_again["status"], "completed")
        closed = admin.ok(
            "POST", f"/api/work-orders/{wo_id}/verify", {"note": "验收通过"}, csrf=True
        )
        self.assertEqual(closed["status"], "closed")
        self.assertIsNotNone(closed["closed_at"])
        self.assertEqual(len(closed["repair_records"]), 3)
        resolved_alert = admin.ok("GET", f"/api/work-orders/alerts/{alert_id}")
        self.assertEqual(resolved_alert["status"], "resolved")
        self.assertEqual(resolved_alert["resolution"]["kind"], "work_order_closed")
        self.assertEqual(resolved_alert["resolution"]["work_order_id"], wo_id)

        # Notifications are audience-filtered and individually/all markable.
        admin_notifications = admin.ok("GET", "/api/work-orders/notifications?unread_only=1&limit=100")
        self.assertGreaterEqual(admin_notifications["unread_count"], 1)
        self.assertTrue(any(item["kind"] == "work_order_completed" for item in admin_notifications["notifications"]))
        first_notice = admin_notifications["notifications"][0]
        marked = admin.ok(
            "POST", f"/api/work-orders/notifications/{first_notice['id']}/read", {}, csrf=True
        )
        self.assertTrue(marked["read"])
        after_one = admin.ok("GET", "/api/work-orders/notifications?limit=1")
        self.assertEqual(after_one["unread_count"], admin_notifications["unread_count"] - 1)
        marked_all = admin.ok(
            "POST", "/api/work-orders/notifications/read-all", {}, csrf=True
        )
        self.assertEqual(marked_all["unread_count"], 0)
        tech_notifications = tech.ok("GET", "/api/work-orders/notifications?limit=100")
        self.assertTrue(any(item["audience"] == "technician" for item in tech_notifications["notifications"]))
        # An admin-visible notification is not leaked to the technician audience.
        status, hidden = tech.call(
            "POST", f"/api/work-orders/notifications/{first_notice['id']}/read", {}, csrf=True
        )
        self.assertEqual(status, 404)
        self.assertEqual(hidden["error"]["code"], "notification_not_found")

        stats = admin.ok("GET", "/api/work-orders/statistics")
        self.assertGreaterEqual(stats["totals"]["alerts"], 1)
        self.assertGreaterEqual(stats["totals"]["work_orders"], 2)
        self.assertGreaterEqual(stats["totals"]["repair_records"], 3)
        self.assertEqual(stats["work_orders_by_status"]["closed"], 1)
        self.assertEqual(stats["work_orders_by_status"]["cancelled"], 1)
        self.assertIsNotNone(stats["mttr_minutes"])
        self.assertGreaterEqual(stats["mttr_sample_size"], 1)
        self.assertIsNotNone(stats["mean_response_minutes"])
        self.assertTrue(any(part["name"] == "轴承 6205" and part["quantity"] == 2 for part in stats["parts_usage"]))
        self.assertTrue(any(fault["signature"] == SIGNATURE for fault in stats["device_faults"]))
        team = admin.ok("GET", "/api/work-orders/technicians")
        self.assertEqual(team["technicians"][0]["employee_id"], TECH_ID)
        self.assertEqual(team["technicians"][0]["active_work_order_count"], 0)

        # Readapt -> v2 must make old health stale until a v2 observation arrives.
        admin.ok("POST", "/api/acquisition/pause", {}, csrf=True)
        readapted = admin.ok(
            "POST",
            "/api/models/readapt",
            {"signature": SIGNATURE, "contamination": 0.1},
            csrf=True,
        )["activation"]
        self.assertEqual(readapted["version"], 2)
        stale_state = admin.ok("GET", "/api/work-orders/state")
        stale_device = next(item for item in stale_state["devices"] if item["signature"] == SIGNATURE)
        stale_health = stale_device["health"]
        self.assertFalse(stale_health["available"])
        self.assertTrue(stale_health["stale"])
        self.assertIn("model_version_changed", stale_health["stale_reasons"])
        self.assertIsNone(stale_health["score"])
        self.assertIsNotNone(stale_health["last_known_score"])
        admin.ok("POST", "/api/acquisition/resume", {}, csrf=True)

        def v2_health():
            state = admin.ok("GET", "/api/work-orders/state")
            device = next((item for item in state["devices"] if item["signature"] == SIGNATURE), None)
            health = device["health"] if device else None
            if (
                health
                and health["available"]
                and health["latest_observation"]
                and health["latest_observation"]["model_version"] == 2
            ):
                return device
            return None

        v2_device = wait_for(v2_health, timeout=25, message="health did not recover on v2 observations")
        self.assertEqual(v2_device["model"]["active_version"], 2)
        self.assertFalse(v2_device["health"]["stale"])
        self.assertGreaterEqual(v2_device["health"]["observation_count"], 1)

        # Model host outage: state is 503, alert/work-order lists remain available.
        admin.ok("POST", "/api/acquisition/stop", {"stream_id": stream_id}, csrf=True)
        stopped = admin.ok("POST", "/api/system/stop", {"targets": ["model"]}, csrf=True, timeout=30.0)
        self.assertEqual({item["name"]: item["state"] for item in stopped["processes"]}["model"], "stopped")
        status, error = admin.call("GET", "/api/work-orders/state")
        self.assertEqual(status, 503)
        self.assertEqual(error["error"]["code"], "model_state_unavailable")
        self.assertGreaterEqual(admin.ok("GET", "/api/work-orders/alerts?limit=5")["total"], 1)
        self.assertGreaterEqual(admin.ok("GET", "/api/work-orders?limit=5")["total"], 2)
        self.assertGreaterEqual(admin.ok("GET", "/api/work-orders/statistics")["totals"]["work_orders"], 2)
        admin.ok("POST", "/api/system/start", {"targets": ["model"]}, csrf=True, timeout=60.0)
        wait_services(admin, states={"model": "running", "acquisition": "running"}, timeout=60)
        restored = admin.ok("GET", "/api/work-orders/state")
        self.assertIn(SIGNATURE, {item["signature"] for item in restored["devices"]})
        detail = admin.ok("GET", f"/api/work-orders/{wo_id}")
        self.assertEqual(detail["status"], "closed")

        # Audit includes write actions and their failures (invalid part record).
        audit = admin.ok("GET", "/api/audit?limit=200")["entries"]
        actions = {entry["action"] for entry in audit}
        for expected in (
            "work_orders.register_technician",
            "work_orders.update_technician",
            "work_orders.acknowledge_alert",
            "work_orders.create_from_alert",
            "work_orders.claim",
            "work_orders.accept",
            "work_orders.add_record",
            "work_orders.complete",
            "work_orders.reopen",
            "work_orders.verify",
            "work_orders.cancel",
            "work_orders.notifications.read_all",
        ):
            self.assertIn(expected, actions)
        self.assertTrue(any(entry["outcome"] == "error" for entry in audit if entry["action"] == "work_orders.add_record"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
