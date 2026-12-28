from __future__ import annotations

from pathlib import Path
import sys
import unittest

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from work_order import (  # noqa: E402
    AlertGrade,
    AlertPolicy,
    HealthBand,
    HealthPolicy,
    InvalidRequestError,
    MaintenancePolicy,
    SlaPolicy,
    compute_health_score,
    excess_ratio,
    grade_observation,
    health_band_for,
    observation_severity,
    permissions_for_role,
    role_has_permission,
)


class PolicyTests(unittest.TestCase):
    def test_alert_grade_bands_are_half_open_and_monotonic(self) -> None:
        cases = [
            (0.50, "low"),      # ratio 0.00
            (0.524, "low"),     # ratio 0.048 < 0.05
            (0.5255, "medium"), # ratio 0.051 -> next band
            (0.574, "medium"),  # ratio 0.148 < 0.15
            (0.576, "high"),    # ratio 0.152
            (0.649, "high"),    # ratio 0.298 < 0.30
            (0.651, "critical"),# ratio 0.302
            (0.90, "critical"),
        ]
        grades = []
        for score, expected in cases:
            grade = grade_observation(True, score, 0.50)
            self.assertIsNotNone(grade)
            assert grade is not None
            self.assertEqual(grade.value, expected, f"score={score}")
            grades.append(grade)
        self.assertEqual(
            [grade.value for grade in grades],
            ["low", "low", "medium", "medium", "high", "high", "critical", "critical"],
        )
        self.assertIsNone(grade_observation(False, 99.0, 0.50))
        self.assertEqual(AlertGrade.LOW.value, "low")

    def test_excess_ratio_uses_threshold_magnitude_with_floor(self) -> None:
        self.assertAlmostEqual(excess_ratio(0.6, 0.5, scale_floor=0.05), 0.2)
        self.assertAlmostEqual(excess_ratio(0.49, 0.5, scale_floor=0.05), 0.0)
        # Zero and negative thresholds use abs(threshold) or the floor.
        self.assertAlmostEqual(excess_ratio(0.0025, 0.0, scale_floor=0.05), 0.05)
        self.assertEqual(grade_observation(True, 0.0024, 0.0).value, "low")
        # ratio 0.0026 / 0.05 = 0.052 -> medium (clear of the float boundary).
        self.assertEqual(grade_observation(True, 0.0026, 0.0).value, "medium")
        self.assertAlmostEqual(excess_ratio(-0.47, -0.5, scale_floor=0.05), 0.06)
        self.assertEqual(
            grade_observation(True, -0.47, -0.5).value, "medium"
        )
        # Extreme finite inputs must not turn into NaN/inf in severity.
        extreme = observation_severity(True, 1.7e308, 0.0)
        self.assertTrue(0.0 <= extreme <= 1.0)
        self.assertTrue(extreme == extreme)  # not NaN
        self.assertEqual(grade_observation(True, 1.7e308, 0.0).value, "critical")
        self.assertEqual(excess_ratio(1e308, -1e308, scale_floor=0.05), 1.0e12)

    def test_observation_severity_is_bounded_and_uses_raw_flag(self) -> None:
        self.assertEqual(observation_severity(False, 999.0, 0.5), 0.0)
        self.assertEqual(observation_severity(True, 0.5, 0.5), 0.2)
        low = observation_severity(True, 0.55, 0.5)
        high = observation_severity(True, 0.65, 0.5)
        self.assertGreater(high, low)
        self.assertGreater(low, 0.2)
        self.assertLessEqual(observation_severity(True, 1.0e12, 0.5), 1.0)
        custom = HealthPolicy(severity_floor=0.1, severity_half_point=0.1)
        self.assertAlmostEqual(observation_severity(True, 0.5, 0.5, custom), 0.1)

    def test_health_score_uses_decayed_window_and_recovers(self) -> None:
        policy = HealthPolicy()
        self.assertIsNone(compute_health_score([]))
        self.assertEqual(compute_health_score([0.0]), 100.0)
        self.assertEqual(compute_health_score([0.2]), 80.0)
        # Older anomaly, newer normal: weights 1.0 (normal) and 0.6 (anomaly).
        self.assertEqual(compute_health_score([0.2, 0.0]), 92.5)
        # Newer anomaly dominates; the older normal contributes no burden.
        self.assertEqual(compute_health_score([0.0, 0.2]), 87.5)
        # A full window of 20 anomalies saturates at 0.
        self.assertEqual(compute_health_score([1.0] * 20), 0.0)
        # Observations older than the window are dropped.
        severities = [1.0] * 5 + [0.0] * 20
        self.assertEqual(compute_health_score(severities, HealthPolicy(window_size=20)), 100.0)
        # Attenuation: a single recent anomaly weighs less in a longer history.
        many_normals = [0.0] * 19 + [0.2]
        self.assertGreater(compute_health_score(many_normals), compute_health_score([0.2]))

    def test_health_bands_include_boundaries_and_unknown(self) -> None:
        self.assertEqual(health_band_for(100.0), HealthBand.HEALTHY)
        self.assertEqual(health_band_for(85.0), HealthBand.HEALTHY)
        self.assertEqual(health_band_for(84.9), HealthBand.WATCH)
        self.assertEqual(health_band_for(70.0), HealthBand.WATCH)
        self.assertEqual(health_band_for(69.9), HealthBand.DEGRADED)
        self.assertEqual(health_band_for(40.0), HealthBand.DEGRADED)
        self.assertEqual(health_band_for(39.9), HealthBand.CRITICAL)
        self.assertEqual(health_band_for(0.0), HealthBand.CRITICAL)
        self.assertEqual(health_band_for(None), HealthBand.UNKNOWN)

    def test_invalid_inputs_and_invalid_policy_are_rejected(self) -> None:
        for bad in (True, float("nan"), float("inf"), "0.6", None):
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidRequestError):
                    grade_observation(True, bad, 0.5)
        with self.assertRaises(InvalidRequestError):
            grade_observation(1, 0.6, 0.5)  # bool flag is strict
        with self.assertRaises(InvalidRequestError):
            observation_severity(True, 0.6, float("-inf"))
        with self.assertRaises(InvalidRequestError):
            compute_health_score([0.1, 1.1])
        with self.assertRaises(InvalidRequestError):
            compute_health_score("not-a-sequence")
        with self.assertRaises(InvalidRequestError):
            health_band_for(100.1)
        def must_reject(factory) -> None:  # type: ignore[no-untyped-def]
            with self.assertRaises(InvalidRequestError):
                factory()

        must_reject(lambda: HealthPolicy(window_size=0))
        must_reject(lambda: HealthPolicy(decay=1.0))
        must_reject(lambda: HealthPolicy(decay=0.0))
        must_reject(lambda: HealthPolicy(scale_floor=0.0))
        must_reject(lambda: HealthPolicy(severity_floor=1.0))
        must_reject(lambda: HealthPolicy(severity_half_point=0.0))
        must_reject(lambda: HealthPolicy(healthy_min=60.0, watch_min=70.0))
        must_reject(lambda: HealthPolicy(healthy_min=101.0))
        must_reject(lambda: AlertPolicy(low_max_ratio=0.2, medium_max_ratio=0.1))
        must_reject(lambda: AlertPolicy(high_max_ratio=0.0))
        must_reject(lambda: AlertPolicy(low_max_ratio=float("nan")))
        must_reject(lambda: SlaPolicy(low_minutes=0))
        must_reject(lambda: MaintenancePolicy(auto_assign_alerts="yes"))  # type: ignore[arg-type]
        must_reject(lambda: MaintenancePolicy(dedupe_history_size=10))
        must_reject(lambda: MaintenancePolicy(health="not a policy"))  # type: ignore[arg-type]
        # SlaPolicy.minutes_for rejects bad levels.
        with self.assertRaises(InvalidRequestError):
            SlaPolicy().minutes_for("urgent")

    def test_policy_to_dict_and_role_permissions(self) -> None:
        policy = MaintenancePolicy()
        as_dict = policy.to_dict()
        self.assertEqual(as_dict["health"]["window_size"], 20)
        self.assertEqual(as_dict["alerts"]["low_max_ratio"], 0.05)
        self.assertEqual(as_dict["sla"]["critical_minutes"], 120)
        self.assertTrue(as_dict["auto_assign_alerts"])
        self.assertEqual(as_dict["dedupe_history_size"], 1000)

        admin = set(permissions_for_role("system_admin"))
        lab = set(permissions_for_role("lab_admin"))
        maint = set(permissions_for_role("maintenance"))
        self.assertEqual(admin, lab)
        self.assertTrue({"alerts.acknowledge", "work_orders.create", "work_orders.verify"} <= lab)
        self.assertIn("work_orders.accept", maint)
        self.assertIn("work_orders.claim", maint)
        self.assertNotIn("work_orders.create", maint)
        self.assertNotIn("alerts.acknowledge", maint)
        self.assertNotIn("work_orders.accept", admin)
        self.assertNotIn("work_orders.complete", lab)
        self.assertIn("work_orders.record", lab)
        self.assertTrue(role_has_permission("maintenance", "state.read"))
        self.assertFalse(role_has_permission("maintenance", "technicians.manage"))
        self.assertFalse(role_has_permission("unknown", "state.read"))
        with self.assertRaises(ValueError):
            permissions_for_role("unknown")


if __name__ == "__main__":
    unittest.main()
