from __future__ import annotations

import csv
import gzip
import math
from pathlib import Path
import sys
import unittest

import numpy as np

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from data_acquisition import DatasetCatalog, default_dataset_dir  # noqa: E402
from data_acquisition.coarse import (  # noqa: E402
    expected_header,
    file_sha256,
    read_coarse,
)
from data_acquisition.errors import UnknownProfileError  # noqa: E402


class DatasetContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = DatasetCatalog()
        cls.profiles = {item.profile_id: item for item in cls.catalog.list_profiles()}
        cls.prepared = {
            profile_id: cls.catalog.prepare(profile_id) for profile_id in cls.profiles
        }

    def test_three_profiles_with_lab_first_and_one_general_machinery(self) -> None:
        self.assertEqual(
            set(self.profiles),
            {
                "lab_batch_distillation",
                "lab_circulation_loop_skab",
                "general_hydraulic_test_rig",
            },
        )
        classes = [item.equipment_class for item in self.profiles.values()]
        self.assertEqual(classes.count("laboratory_equipment"), 2)
        self.assertEqual(classes.count("general_machinery"), 1)
        self.assertEqual(len({item.signature for item in self.profiles.values()}), 3)
        self.assertTrue(all(item.signature for item in self.profiles.values()))

    def test_profile_dimensions_and_channels(self) -> None:
        expected = {
            "lab_batch_distillation": (18, 72, 60, 30),
            "lab_circulation_loop_skab": (8, 32, 60, 30),
            "general_hydraulic_test_rig": (34, 136, 8, 4),
        }
        for profile_id, (n_channels, dim, window, stride) in expected.items():
            profile = self.profiles[profile_id]
            cfg = profile.feature_config
            self.assertEqual(len(profile.channels), n_channels, profile_id)
            self.assertEqual(len(profile.channels) * len(cfg.stats), dim, profile_id)
            self.assertEqual(self.prepared[profile_id].schema.feature_dim, dim)
            self.assertEqual(cfg.window_size, window)
            self.assertEqual(cfg.stride, stride)
            self.assertEqual(cfg.stats, ("mean", "std", "min", "max"))
            self.assertEqual(cfg.scaler, "robust_median_mad")
            self.assertGreater(cfg.max_missing_gap, 0)

    def test_coarse_sha256_header_and_row_counts(self) -> None:
        for profile in self.profiles.values():
            self.assertTrue(profile.coarse_path.is_file(), profile.profile_id)
            self.assertEqual(file_sha256(profile.coarse_path), profile.coarse_sha256)
            with gzip.open(profile.coarse_path, "rt", encoding="utf-8", newline="") as handle:
                reader = csv.reader(handle)
                header = next(reader)
                self.assertEqual(header, expected_header(profile))
                rows = sum(1 for _ in reader)
            self.assertEqual(rows, sum(run.rows for run in profile.runs), profile.profile_id)

    def test_reader_returns_declared_runs_and_finite_cleaned_matrix(self) -> None:
        for profile in self.profiles.values():
            table = read_coarse(profile)
            self.assertEqual(list(table.runs), [run.run_id for run in profile.runs])
            for run_spec in profile.runs:
                run = table.runs[run_spec.run_id]
                self.assertEqual(run.values.shape, (run_spec.rows, len(profile.channels)))
                self.assertTrue(np.isfinite(run.values).all())
                self.assertEqual(len(run.timestamps), run_spec.rows)
                self.assertEqual(len(run.labels), run_spec.rows)
                self.assertTrue(set(np.unique(run.labels)).issubset({-1, 0, 1}))
                counts = {
                    "0": int(np.sum(run.labels == 0)),
                    "1": int(np.sum(run.labels == 1)),
                    "unknown": int(np.sum(run.labels == -1)),
                }
                self.assertEqual(counts, dict(run_spec.label_counts))

    def test_prepared_normal_and_anomaly_window_counts(self) -> None:
        expected = {
            "lab_batch_distillation": (453, 30),
            "lab_circulation_loop_skab": (334, 11),
            "general_hydraulic_test_rig": (550, 0),
        }
        for profile_id, (normal, anomaly) in expected.items():
            prepared = self.prepared[profile_id]
            self.assertEqual(prepared.schema.baseline_windows, normal, profile_id)
            self.assertEqual(prepared.schema.anomaly_windows, anomaly, profile_id)
            self.assertEqual(len(prepared.normal_samples), normal)
            self.assertEqual(len(prepared.anomaly_samples), anomaly)

    def test_all_precise_samples_are_finite_fixed_dimension_and_label_consistent(self) -> None:
        for profile_id, prepared in self.prepared.items():
            dim = prepared.schema.feature_dim
            self.assertEqual(len(prepared.schema.feature_names), dim)
            self.assertEqual(len(prepared.schema.center), dim)
            self.assertEqual(len(prepared.schema.scale), dim)
            self.assertTrue(all(s > 0 for s in prepared.schema.scale))
            self.assertTrue(all(math.isfinite(s) for s in prepared.schema.center))
            self.assertTrue(all(math.isfinite(s) for s in prepared.schema.scale))
            for sample in prepared.normal_samples:
                self.assertEqual(sample.pool, "normal")
                self.assertIn(sample.source_label, (0, None))
                self.assertEqual(sample.signature, prepared.profile.signature)
                self.assertEqual(sample.profile_id, profile_id)
                self.assertEqual(len(sample.features), dim)
                self.assertTrue(all(math.isfinite(v) for v in sample.features))
                self.assertEqual(
                    sample.window_end - sample.window_start + 1, prepared.schema.window_size
                )
            for sample in prepared.anomaly_samples:
                self.assertEqual(sample.pool, "anomaly")
                self.assertEqual(sample.source_label, 1)
                self.assertEqual(len(sample.features), dim)
                self.assertTrue(all(math.isfinite(v) for v in sample.features))

    def test_standardized_baseline_is_median_centered(self) -> None:
        for profile_id, prepared in self.prepared.items():
            matrix = np.asarray([sample.features for sample in prepared.normal_samples])
            med = np.median(matrix, axis=0)
            self.assertLess(float(np.max(np.abs(med))), 1e-9, profile_id)

    def test_reference_only_profile_has_blank_labels_and_no_anomaly_pool(self) -> None:
        prepared = self.prepared["general_hydraulic_test_rig"]
        self.assertEqual(prepared.schema.anomaly_windows, 0)
        self.assertTrue(all(sample.source_label is None for sample in prepared.normal_samples))
        self.assertEqual(prepared.profile.runs[0].role, "reference")
        self.assertEqual(prepared.profile.runs[0].label_counts["unknown"], 2205)

    def test_labeled_anomaly_pools_are_not_mixed_with_normal_windows(self) -> None:
        for profile_id in ("lab_batch_distillation", "lab_circulation_loop_skab"):
            prepared = self.prepared[profile_id]
            self.assertGreater(len(prepared.anomaly_samples), 0)
            normal_matrix = np.asarray([sample.features for sample in prepared.normal_samples])
            anomaly_matrix = np.asarray([sample.features for sample in prepared.anomaly_samples])
            self.assertEqual(normal_matrix.shape[1], anomaly_matrix.shape[1])
            self.assertFalse(
                all(sample.source_label == 1 for sample in prepared.normal_samples)
            )
            # No exact vector is shared between the two pools.
            normal_set = {tuple(np.round(row, 12)) for row in normal_matrix}
            self.assertTrue(
                all(tuple(np.round(row, 12)) not in normal_set for row in anomaly_matrix)
            )

    def test_windows_stay_inside_one_run_and_are_ordered(self) -> None:
        for prepared in self.prepared.values():
            for sample in (*prepared.normal_samples, *prepared.anomaly_samples):
                self.assertGreaterEqual(sample.window_start, 0)
                self.assertLessEqual(
                    sample.window_end,
                    next(
                        run.rows for run in prepared.profile.runs
                        if run.run_id == sample.source_run
                    ) - 1,
                )

    def test_preparation_is_deterministic(self) -> None:
        catalog = DatasetCatalog()
        again = catalog.prepare("lab_circulation_loop_skab")
        first = self.prepared["lab_circulation_loop_skab"]
        self.assertEqual(again.schema, first.schema)
        self.assertEqual(
            [sample.features for sample in again.normal_samples],
            [sample.features for sample in first.normal_samples],
        )
        self.assertEqual(
            [sample.features for sample in again.anomaly_samples],
            [sample.features for sample in first.anomaly_samples],
        )

    def test_manifest_sources_have_url_license_and_attribution(self) -> None:
        for profile in self.profiles.values():
            source = profile.source
            self.assertTrue(source.get("dataset_title"))
            self.assertTrue(str(source.get("url", "")).startswith("http"))
            self.assertIn(source.get("license"), {"CC-BY-4.0", "GPL-3.0"})
            self.assertTrue(source.get("license_url"))
            self.assertEqual(source.get("accessed_on"), "2026-12-25")
            self.assertTrue(profile.provenance_summary)
            self.assertTrue(source.get("authors"))
        self.assertTrue(
            (default_dataset_dir() / "licenses" / "SKAB-GPL-3.0.txt").read_text(
                encoding="utf-8"
            ).startswith("                    GNU GENERAL PUBLIC LICENSE")
        )

    def test_unknown_profile_raises(self) -> None:
        with self.assertRaises(UnknownProfileError):
            self.catalog.get("not_a_profile")
        with self.assertRaises(UnknownProfileError):
            self.catalog.prepare("not_a_profile")

    def test_packaged_source_hashes_match_builder_lock(self) -> None:
        # These are the checksums printed by scripts/fetch_and_build.py and recorded
        # in the manifest; the builder also pins archive hashes.
        self.assertEqual(
            self.profiles["lab_batch_distillation"].coarse_sha256,
            "cb3fe8132bdfd9f0e0fc2669605a1357d9de512892b14590bfe83ac038d723b3",
        )
        self.assertEqual(
            self.profiles["lab_circulation_loop_skab"].coarse_sha256,
            "673eeb15f0629064fd54be70f4952e01a26e832350ff596bf7bdacf30a669ea7",
        )
        self.assertEqual(
            self.profiles["general_hydraulic_test_rig"].coarse_sha256,
            "2048b3a2a8f29ddafeaee2e0e7b4c8a48e04d116e93bc3100085ca864cc8e39d",
        )


if __name__ == "__main__":
    unittest.main()
