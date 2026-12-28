"""Password-free local identities, sessions, CSRF, RBAC and static hygiene."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from urllib.request import Request

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from tests.support import Client, GatewayProcess


class AuthGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(
            prefix="lab-monitor-auth-test-", ignore_cleanup_errors=True
        )
        cls.gateway = GatewayProcess(cls._tmp.name, services=False)
        cls.base_url = cls.gateway.url
        cls.accounts: dict[str, dict] = {}
        fixtures = [
            ("system_admin", "系统管理员甲", "ADM-2026-01", "过程控制实验室"),
            ("lab_admin", "实验室管理员乙", "LAB-2026-02", "化工实验室"),
            ("maintenance", "维修人员丙", "MNT-2026-03", None),
        ]
        for role, name, employee_id, department in fixtures:
            client = Client(cls.base_url)
            payload = client.register(name, employee_id, role, department)
            cls.accounts[role] = payload["user"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.gateway.close()
        cls._tmp.cleanup()

    def client(self) -> Client:
        return Client(self.base_url)

    def login_as(self, role: str) -> Client:
        client = self.client()
        client.login(self.accounts[role]["id"])
        return client

    def test_health_options_and_unknown_session(self) -> None:
        client = self.client()
        health = client.ok("GET", "/api/health")
        self.assertEqual(health["app"], "lab-monitor-frontend")
        self.assertEqual(health["service"], "frontend_gateway")
        session = client.ok("GET", "/api/auth/session")
        self.assertFalse(session["authenticated"])
        status, payload = client.call("GET", "/api/auth/me")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"]["code"], "unauthorized")
        options = client.ok("GET", "/api/auth/options")
        self.assertFalse(options["password_enabled"])
        self.assertEqual([role["id"] for role in options["roles"]], ["system_admin", "lab_admin", "maintenance"])
        self.assertEqual(len(options["accounts"]), 3)
        for account in options["accounts"]:
            self.assertNotIn("password", account)
            self.assertEqual(set(account), {"id", "name", "employee_id", "role", "role_label", "department", "created_at"})

    def test_registration_validation_duplicate_and_plain_local_storage(self) -> None:
        client = self.client()
        status, payload = client.call(
            "POST", "/api/auth/register", {"name": "甲", "employee_id": "TMP-1001", "role": "maintenance"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_name")
        status, payload = client.call(
            "POST", "/api/auth/register", {"name": "测试用户", "employee_id": "!", "role": "maintenance"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_employee_id")
        status, payload = client.call(
            "POST", "/api/auth/register", {"name": "测试用户", "employee_id": "TMP-1002", "role": "root"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_role")
        status, payload = client.call(
            "POST", "/api/auth/register", {"name": "重复工号", "employee_id": "lab-2026-02", "role": "maintenance"}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "employee_exists")

        created = client.register("临时维修员", "TMP-1003", "maintenance", "设备处")
        self.assertEqual(created["user"]["role_label"], "维修人员")
        self.assertIsInstance(created["csrf"], str)
        status, payload = client.call(
            "POST", "/api/auth/register", {"name": "临时维修员二", "employee_id": "TMP-1003", "role": "maintenance"}
        )
        self.assertEqual(status, 409)
        users_file = Path(self._tmp.name) / "users.json"
        raw = users_file.read_text(encoding="utf-8")
        self.assertIn("TMP-1003", raw)
        self.assertNotIn("password", raw.lower())
        self.assertNotIn("password_hash", raw.lower())
        detail = client.ok("GET", "/api/auth/me")
        self.assertEqual(detail["user"]["employee_id"], "TMP-1003")
        self.assertIn("acquisition.read", detail["permissions"])
        self.assertNotIn("acquisition.control", detail["permissions"])

    def test_login_logout_csrf_and_session_invalidation(self) -> None:
        client = self.client()
        status, payload = client.call("POST", "/api/auth/login", {"user_id": "u_missing"})
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "account_not_found")
        client.login(self.accounts["system_admin"]["id"])
        me = client.ok("GET", "/api/auth/me")
        self.assertTrue(me["csrf"])
        self.assertIn("models.promote", me["permissions"])
        self.assertIn("models.training_anomaly", me["permissions"])
        self.assertIn("models.fine_tune", me["permissions"])
        status, payload = client.call(
            "POST", "/api/models/promote", {"signature": "x"}, csrf=False
        )
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["code"], "csrf_invalid")
        status, payload = client.call(
            "POST", "/api/models/promote", {"signature": "x"}, csrf=True
        )
        self.assertEqual(status, 503)
        self.assertEqual(payload["error"]["code"], "service_unavailable")
        status, payload = client.call(
            "POST", "/api/auth/logout", {"close": ["not-a-service"]}, csrf=True
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_close_targets")
        self.assertTrue(client.ok("GET", "/api/auth/session")["authenticated"])
        old_csrf = client.csrf
        logout = client.ok("POST", "/api/auth/logout", {"close": []}, csrf=True)
        self.assertEqual(logout["closed"], [])
        status, payload = client.call("GET", "/api/auth/me")
        self.assertEqual(status, 401)
        self.assertFalse(client.ok("GET", "/api/auth/session")["authenticated"])
        status, payload = client.call(
            "POST", "/api/models/promote", {"signature": "x"}, headers={"X-CSRF-Token": old_csrf or ""}
        )
        self.assertEqual(status, 401)

    def test_role_permissions_are_checked_before_service_access(self) -> None:
        maintenance = self.login_as("maintenance")
        status, payload = maintenance.call("GET", "/api/models?status=training")
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["code"], "forbidden")
        for path, body in (
            ("/api/models/promote", {"signature": "x"}),
            ("/api/models/readapt", {"signature": "x"}),
            ("/api/models/fallback", {"signature": "x", "version": 1}),
            ("/api/models/training-errors", {"signature": "x", "sample_id": "train:x"}),
            (
                "/api/models/fine-tune",
                {"signature": "x", "feedback_type": "false_positive", "sample_id": "train:x"},
            ),
            ("/api/acquisition/start", {"profile_id": "lab_batch_distillation"}),
            ("/api/acquisition/interval", {"seconds": 2.0}),
            ("/api/system/start", {"targets": []}),
            ("/api/system/stop", {"targets": []}),
        ):
            status, payload = maintenance.call("POST", path, body, csrf=True)
            self.assertEqual(status, 403, f"{path}: {payload}")
            self.assertEqual(payload["error"]["code"], "forbidden")
        status, payload = maintenance.call("GET", "/api/audit?limit=5")
        self.assertEqual(status, 403)
        status, payload = maintenance.call("GET", "/api/models")
        self.assertEqual(status, 503)
        self.assertEqual(payload["error"]["code"], "service_unavailable")
        processes = maintenance.ok("GET", "/api/system/processes")
        self.assertEqual({item["state"] for item in processes["processes"]}, {"stopped"})
        self.assertNotIn("error", processes["processes"][0])
        self.assertEqual(maintenance.ok("GET", "/api/health")["ok"], True)

        lab_admin = self.login_as("lab_admin")
        status, payload = lab_admin.call("GET", "/api/models?status=training")
        self.assertEqual(status, 503, "lab admin passes the role gate and reaches the stopped host")
        status, payload = lab_admin.call("POST", "/api/acquisition/pause", {}, csrf=True)
        self.assertEqual(status, 503)
        for path, body in (
            ("/api/models/training-errors", {"signature": "x", "sample_id": "train:x"}),
            (
                "/api/models/fine-tune",
                {"signature": "x", "feedback_type": "false_negative", "sample_id": "train:x"},
            ),
        ):
            status, payload = lab_admin.call("POST", path, body, csrf=True)
            self.assertEqual(status, 503, f"lab admin POST {path}: {payload}")
        status, payload = lab_admin.call("GET", "/api/audit?limit=5")
        self.assertEqual(status, 403)
        status, payload = lab_admin.call("POST", "/api/system/shutdown", {}, csrf=True)
        self.assertEqual(status, 403)
        processes = lab_admin.ok("GET", "/api/system/processes")
        self.assertIn("log_file", processes["processes"][0])

        system_admin = self.login_as("system_admin")
        audit = system_admin.ok("GET", "/api/audit?limit=50")
        actions = {entry["action"] for entry in audit["entries"]}
        self.assertIn("auth.register", actions)
        self.assertIn("auth.logout", actions)
        status, payload = system_admin.call(
            "POST", "/api/system/start", {"targets": ["not-a-service"]}, csrf=True
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_targets")
        status, payload = system_admin.call(
            "POST", "/api/models/fallback", {"signature": "x", "version": True}, csrf=True
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "invalid_version")

    def test_static_security_headers_and_request_guards(self) -> None:
        client = self.client()
        status, payload = client.call("GET", "/api/not-a-route")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "not_found")
        status, payload = client.call(
            "POST", "/api/auth/login", {"user_id": "x"}, headers={"Content-Type": "text/plain"}
        )
        self.assertEqual(status, 415)
        status, payload = client.call("GET", "/api/health", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        status, payload = client.call("GET", "/api/health", headers={"Origin": "https://evil.example"})
        # Origin is only meaningful for state-changing requests; GET stays usable.
        self.assertEqual(status, 200)
        request = Request(self.base_url + "/api/auth/login", data=b"{}", method="POST", headers={"Origin": "https://evil.example", "Content-Type": "application/json"})
        try:
            client.opener.open(request, timeout=5)
            raise AssertionError("cross-origin POST unexpectedly succeeded")
        except Exception as exc:  # noqa: BLE001
            self.assertEqual(getattr(exc, "code", None), 403)
        with client.opener.open(self.base_url + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("default-src 'self'", response.headers.get("Content-Security-Policy", ""))
            self.assertIn("衡析", html)
        with client.opener.open(self.base_url + "/js/app.js?v=1", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("text/javascript", response.headers.get("Content-Type", ""))
        status, payload = client.call("GET", "/..%2f..%2fREADME.md")
        self.assertEqual(status, 404)


class PersistenceTests(unittest.TestCase):
    def test_accounts_persist_while_sessions_are_in_memory(self) -> None:
        with tempfile.TemporaryDirectory(
            prefix="lab-monitor-persist-test-", ignore_cleanup_errors=True
        ) as tmp:
            first = GatewayProcess(tmp, services=False)
            try:
                client = Client(first.url)
                created = client.register("持久化管理员", "PER-2026-01", "system_admin")
                user_id = created["user"]["id"]
                client.ok("POST", "/api/auth/logout", {"close": []}, csrf=True)
            finally:
                first.close()
            second = GatewayProcess(tmp, services=False)
            try:
                fresh = Client(second.url)
                options = fresh.ok("GET", "/api/auth/options")
                self.assertIn(user_id, {item["id"] for item in options["accounts"]})
                login = fresh.login(user_id)
                self.assertEqual(login["user"]["employee_id"], "PER-2026-01")
                self.assertEqual(login["user"]["role"], "system_admin")
            finally:
                second.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
