from __future__ import annotations

import json
from pathlib import Path
import random
import subprocess
import sys
import unittest

import numpy as np

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from data_acquisition import (  # noqa: E402
    DatasetCatalog,
    RANDOM_GENERATED_ANOMALY_PROVENANCE,
    generate_random_anomaly,
    validate_synthetic_sigma,
)


class RandomAnomalyGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = DatasetCatalog()
        cls.hydraulic = cls.catalog.prepare("general_hydraulic_test_rig")
        cls.labeled = cls.catalog.prepare("lab_circulation_loop_skab")

    def test_labeled_and_unlabeled_profiles_are_distinguished(self) -> None:
        self.assertTrue(self.labeled.has_annotations)
        self.assertTrue(self.labeled.anomaly_samples)
        self.assertFalse(self.hydraulic.has_annotations)
        self.assertEqual(self.hydraulic.schema.anomaly_windows, 0)
        self.assertEqual(self.labeled.summary()["has_annotations"], True)
        self.assertEqual(self.hydraulic.summary()["has_annotations"], False)
        self.assertEqual(self.hydraulic.summary()["random_anomaly_available"], True)

    def test_generator_is_deterministic_seeded_and_stays_finite(self) -> None:
        base = self.hydraulic.normal_samples[0]
        left = generate_random_anomaly(
            self.hydraulic, base, rng=random.Random(2026), sigma=8.0
        )
        right = generate_random_anomaly(
            self.hydraulic, base, rng=random.Random(2026), sigma=8.0
        )
        other = generate_random_anomaly(
            self.hydraulic, base, rng=random.Random(2027), sigma=8.0
        )
        self.assertEqual(left.features, right.features)
        self.assertNotEqual(left.features, other.features)
        self.assertEqual(left.feature_dim, self.hydraulic.schema.feature_dim)
        self.assertTrue(np.isfinite(np.asarray(left.features)).all())
        self.assertNotEqual(left.features, base.features)
        self.assertEqual(left.pool, "anomaly")
        self.assertIsNone(left.source_label)
        self.assertEqual(left.source_run, base.source_run)
        self.assertEqual(left.window_start, base.window_start)
        self.assertEqual(left.window_end, base.window_end)
        # Every feature receives a signed shift in sigma * [0.85, 1.15].
        delta = np.abs(np.asarray(left.features) - np.asarray(base.features))
        self.assertTrue((delta >= 8.0 * 0.85 - 1e-12).all())
        self.assertTrue((delta <= 8.0 * 1.15 + 1e-12).all())

    def test_generator_defaults_to_baseline_draw_and_rejects_bad_inputs(self) -> None:
        sample = generate_random_anomaly(self.hydraulic, rng=random.Random(3))
        self.assertEqual(sample.feature_dim, 136)
        self.assertEqual(sample.pool, "anomaly")
        with self.assertRaises(ValueError):
            validate_synthetic_sigma(0)
        with self.assertRaises(ValueError):
            validate_synthetic_sigma(True)
        with self.assertRaises(ValueError):
            validate_synthetic_sigma(float("nan"))
        with self.assertRaises(ValueError):
            generate_random_anomaly(
                self.hydraulic,
                self.labeled.normal_samples[0],
                rng=random.Random(1),
            )
        with self.assertRaises(TypeError):
            generate_random_anomaly(self.hydraulic, rng=None)  # type: ignore[arg-type]

    def test_script_generates_one_anomaly_sample_for_unlabeled_profile(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(GROUP_ROOT / "scripts" / "generate_random_anomaly.py"),
                "--profile",
                "general_hydraulic_test_rig",
                "--seed",
                "11",
            ],
            cwd=GROUP_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["profile_id"], "general_hydraulic_test_rig")
        self.assertEqual(payload["provenance"], RANDOM_GENERATED_ANOMALY_PROVENANCE)
        self.assertEqual(payload["pool"], "anomaly")
        self.assertIsNone(payload["source_label"])
        self.assertFalse(payload["has_annotations"])
        self.assertEqual(payload["feature_dim"], 136)
        self.assertEqual(len(payload["features"]), 136)
        self.assertEqual(payload["seed"], 11)
        self.assertTrue(np.isfinite(np.asarray(payload["features"])).all())
        # Re-running with the same seed reproduces the same random sample.
        again = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(GROUP_ROOT / "scripts" / "generate_random_anomaly.py"),
                "--profile",
                "general_hydraulic_test_rig",
                "--seed",
                "11",
            ],
            cwd=GROUP_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(json.loads(again.stdout)["features"], payload["features"])

    def test_script_refuses_annotated_profile_without_override(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(GROUP_ROOT / "scripts" / "generate_random_anomaly.py"),
                "--profile",
                "lab_circulation_loop_skab",
                "--seed",
                "1",
            ],
            cwd=GROUP_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("带有标注", completed.stderr)


if __name__ == "__main__":
    unittest.main()
