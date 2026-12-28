from __future__ import annotations

from pathlib import Path
import sys
import unittest

import numpy as np

GROUP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GROUP_ROOT / "src"))

from data_acquisition.errors import DatasetFormatError  # noqa: E402
from data_acquisition.features import (  # noqa: E402
    apply_robust_scaler,
    compute_window_features,
    fit_robust_scaler,
    impute_limited_gaps,
)


class FeatureMathTests(unittest.TestCase):
    def test_window_features_order_std_and_bounds(self) -> None:
        window = np.asarray([[1.0, 10.0], [3.0, 20.0], [5.0, 30.0]])
        result = compute_window_features(window, ("mean", "std", "min", "max"))
        expected = np.asarray(
            [
                3.0, np.sqrt(8.0 / 3.0), 1.0, 5.0,
                20.0, np.sqrt(200.0 / 3.0), 10.0, 30.0,
            ]
        )
        np.testing.assert_allclose(result, expected, rtol=1e-12, atol=1e-12)
        self.assertEqual(result.dtype, np.float64)

    def test_window_features_subset_and_channel_major_order(self) -> None:
        window = np.asarray([[1.0, 100.0], [2.0, 300.0]])
        result = compute_window_features(window, ("min", "max"))
        np.testing.assert_allclose(result, [1.0, 2.0, 100.0, 300.0])

    def test_window_features_reject_bad_input(self) -> None:
        with self.assertRaises(ValueError):
            compute_window_features(np.ones((2, 2)), ("median",))
        with self.assertRaises(ValueError):
            compute_window_features(np.ones((2, 2)), ("mean", "mean"))
        with self.assertRaises(DatasetFormatError):
            compute_window_features(np.asarray([[1.0, np.nan]]), ("mean",))
        with self.assertRaises(DatasetFormatError):
            compute_window_features(np.empty((0, 2)), ("mean",))

    def test_robust_scaler_median_mad_and_constant_fallback(self) -> None:
        matrix = np.asarray(
            [[1.0, 5.0, 7.0], [2.0, 5.0, 7.0], [3.0, 5.0, 7.0], [4.0, 5.0, 7.0]]
        )
        center, scale = fit_robust_scaler(matrix)
        np.testing.assert_allclose(center, [2.5, 5.0, 7.0])
        np.testing.assert_allclose(scale, [1.4826, 1.0, 1.0])
        normalized = apply_robust_scaler(matrix, center, scale)
        np.testing.assert_allclose(np.median(normalized, axis=0), 0.0, atol=1e-15)
        np.testing.assert_allclose(normalized[:, 1:], 0.0)

    def test_robust_scaler_falls_back_to_std_when_mad_is_zero(self) -> None:
        matrix = np.asarray([[0.0], [0.0], [0.0], [1.0]])
        center, scale = fit_robust_scaler(matrix)
        self.assertEqual(float(center[0]), 0.0)
        self.assertGreater(float(scale[0]), 0.0)
        np.testing.assert_allclose(scale[0], np.std(matrix[:, 0], ddof=0))

    def test_apply_scaler_validates_shapes(self) -> None:
        with self.assertRaises(DatasetFormatError):
            apply_robust_scaler(np.ones((2, 3)), [0.0, 0.0], [1.0, 1.0])
        with self.assertRaises(DatasetFormatError):
            apply_robust_scaler(np.ones((2, 2)), [0.0, 0.0], [1.0, 0.0])

    def test_impute_interior_and_boundary_gaps(self) -> None:
        result = impute_limited_gaps([1.0, np.nan, 3.0, np.nan, np.nan, 6.0], 2)
        np.testing.assert_allclose(result, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        result = impute_limited_gaps([np.nan, 2.0, 3.0, np.nan], 1)
        np.testing.assert_allclose(result, [2.0, 2.0, 3.0, 3.0])

    def test_impute_rejects_gap_longer_than_limit_or_no_data(self) -> None:
        with self.assertRaises(DatasetFormatError):
            impute_limited_gaps([1.0, np.nan, np.nan, 4.0], 1)
        with self.assertRaises(DatasetFormatError):
            impute_limited_gaps([1.0, np.nan], 0)
        with self.assertRaises(DatasetFormatError):
            impute_limited_gaps([np.nan, np.nan], 5)
        with self.assertRaises(DatasetFormatError):
            impute_limited_gaps([1.0, np.inf], 5)
        with self.assertRaises(ValueError):
            impute_limited_gaps([1.0, np.nan], -1)

    def test_clean_values_are_returned_as_copy(self) -> None:
        original = [1.0, 2.0, 3.0]
        result = impute_limited_gaps(original, 0)
        result[0] = 99.0
        self.assertEqual(original[0], 1.0)


if __name__ == "__main__":
    unittest.main()
