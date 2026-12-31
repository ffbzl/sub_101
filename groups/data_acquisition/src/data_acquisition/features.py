"""Coarse-to-fine data preparation for the model layer.

The model layer only accepts finite numeric matrices.  This module is therefore
the caller-side boundary that performs the work the model contract assigns to
its caller: gap handling, row-order windowing, fixed-order window statistics,
and a baseline-only robust scale.
"""

from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Sequence

import numpy as np

from .errors import DatasetFormatError, SamplingPoolEmptyError
from .types import DatasetProfile, FeatureSchema, PreciseSample

SUPPORTED_STATS: tuple[str, ...] = ("mean", "std", "min", "max")
SCALER_NAME = "robust_median_mad"
_MAD_TO_SIGMA = 1.4826
_ZERO_SCALE_EPS = 1e-12


@dataclass
class PreparedProfile:
    """In-memory, read-only sample pools plus the fitted feature schema."""

    profile: DatasetProfile
    schema: FeatureSchema
    normal_samples: tuple[PreciseSample, ...]
    anomaly_samples: tuple[PreciseSample, ...]

    def choose_normal(self, rng: random.Random) -> PreciseSample:
        if not self.normal_samples:
            raise SamplingPoolEmptyError(
                f"profile {self.profile.profile_id!r} has no normal windows"
            )
        return rng.choice(self.normal_samples)

    def choose_anomaly(self, rng: random.Random) -> PreciseSample:
        if not self.anomaly_samples:
            raise SamplingPoolEmptyError(
                f"profile {self.profile.profile_id!r} has no source anomaly windows"
            )
        return rng.choice(self.anomaly_samples)

    @property
    def has_annotations(self) -> bool:
        """Whether the coarse dataset carries any known ``0``/``1`` labels.

        Unlabelled reference profiles (all labels blank) return ``False`` and
        are served by the random anomaly generator instead of a source window.
        Known labels that never form a complete anomaly window still count as
        annotated; ``choose_anomaly`` then fails explicitly rather than
        silently substituting synthetic data.
        """

        return any(
            int(run.label_counts.get("0", 0)) + int(run.label_counts.get("1", 0)) > 0
            for run in self.profile.runs
        )

    def summary(self) -> dict[str, object]:
        return {
            "profile_id": self.profile.profile_id,
            "signature": self.profile.signature,
            "display_name": self.profile.display_name,
            "equipment_class": self.profile.equipment_class,
            "equipment_class_label": self.profile.equipment_class_label,
            "description": self.profile.description,
            "source": dict(self.profile.source),
            "provenance_summary": self.profile.provenance_summary,
            "sampling": dict(self.profile.sampling),
            "channels": [channel.to_dict() for channel in self.profile.channels],
            "runs": [run.to_dict() for run in self.profile.runs],
            "prepared": True,
            "feature_dim": self.schema.feature_dim,
            "feature_names": list(self.schema.feature_names),
            "window_size": self.schema.window_size,
            "stride": self.schema.stride,
            "stats": list(self.schema.stats),
            "scaler": self.schema.scaler,
            "baseline_windows": self.schema.baseline_windows,
            "anomaly_windows": self.schema.anomaly_windows,
            "has_annotations": self.has_annotations,
            "synthetic_anomaly_available": not self.anomaly_samples,
            "random_anomaly_available": not self.anomaly_samples and not self.has_annotations,
        }


def impute_limited_gaps(values: Sequence[float] | np.ndarray, max_gap: int) -> np.ndarray:
    """Linearly interpolate bounded NaN gaps; fill short boundary gaps nearest.

    ``max_gap`` counts missing rows.  A gap longer than the limit raises instead
    of silently inventing a long stretch of data.  The returned array is float64
    and contains neither NaN nor infinity.
    """

    if isinstance(max_gap, bool) or not isinstance(max_gap, (int, np.integer)):
        raise ValueError("max_gap must be a non-negative integer")
    if max_gap < 0:
        raise ValueError("max_gap must be a non-negative integer")
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise DatasetFormatError("sensor channel must be non-empty and one-dimensional")
    if np.isinf(arr).any():
        raise DatasetFormatError("sensor channel contains infinity")
    missing = np.isnan(arr)
    if not missing.any():
        return arr.copy()
    valid = np.flatnonzero(~missing)
    if valid.size == 0:
        raise DatasetFormatError("sensor channel contains no finite observations")

    result = arr.copy()
    n = arr.size
    i = 0
    while i < n:
        if not missing[i]:
            i += 1
            continue
        start = i
        while i < n and missing[i]:
            i += 1
        stop = i
        gap = stop - start
        if gap > int(max_gap):
            raise DatasetFormatError(
                f"missing gap of {gap} rows exceeds max_missing_gap={max_gap}"
            )
        if start == 0:
            result[start:stop] = arr[valid[0]]
        elif stop == n:
            result[start:stop] = arr[valid[-1]]
        else:
            left = valid[valid < start][-1]
            right = valid[valid >= stop][0]
            for pos in range(start, stop):
                weight = (pos - left) / (right - left)
                result[pos] = arr[left] + weight * (arr[right] - arr[left])
    if not np.isfinite(result).all():
        raise DatasetFormatError("gap handling did not produce finite values")
    return result


def compute_window_features(window: np.ndarray, stats: Sequence[str]) -> np.ndarray:
    """Return fixed-order statistics for a ``(window, channels)`` matrix.

    The feature order is channel-major: for every channel, all requested
    statistics in ``stats`` order.  Standard deviation is population std.
    """

    arr = np.asarray(window, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise DatasetFormatError("a window must have shape (rows>0, channels>0)")
    if not np.isfinite(arr).all():
        raise DatasetFormatError("a window contains NaN or infinity")
    if not stats:
        raise ValueError("stats must not be empty")
    parts: list[np.ndarray] = []
    seen: set[str] = set()
    for name in stats:
        if name in seen:
            raise ValueError(f"duplicate statistic: {name!r}")
        seen.add(name)
        if name == "mean":
            parts.append(np.mean(arr, axis=0))
        elif name == "std":
            parts.append(np.std(arr, axis=0, ddof=0))
        elif name == "min":
            parts.append(np.min(arr, axis=0))
        elif name == "max":
            parts.append(np.max(arr, axis=0))
        else:
            raise ValueError(f"unsupported statistic: {name!r}")
    # (channels, stats) -> channel-major flattened vector.
    result = np.stack(parts, axis=1).reshape(-1).astype(np.float64, copy=False)
    if not np.isfinite(result).all():
        raise DatasetFormatError("computed window features are not finite")
    return result


def fit_robust_scaler(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fit a median / scaled-MAD scaler on baseline windows only.

    If MAD is zero, population std is used; if the feature is constant, its
    scale falls back to 1.0 so the normalized baseline value is zero.
    """

    data = np.asarray(matrix, dtype=np.float64)
    if data.ndim != 2 or data.shape[0] == 0 or data.shape[1] == 0:
        raise DatasetFormatError("baseline feature matrix must be non-empty 2-D")
    if not np.isfinite(data).all():
        raise DatasetFormatError("baseline feature matrix contains non-finite values")
    center = np.median(data, axis=0)
    mad = np.median(np.abs(data - center), axis=0) * _MAD_TO_SIGMA
    std = np.std(data, axis=0, ddof=0)
    scale = np.where(mad > _ZERO_SCALE_EPS, mad, np.where(std > _ZERO_SCALE_EPS, std, 1.0))
    return center.astype(np.float64), scale.astype(np.float64)


def apply_robust_scaler(
    matrix: np.ndarray, center: Sequence[float] | np.ndarray, scale: Sequence[float] | np.ndarray
) -> np.ndarray:
    data = np.asarray(matrix, dtype=np.float64)
    c = np.asarray(center, dtype=np.float64)
    s = np.asarray(scale, dtype=np.float64)
    if data.ndim != 2 or c.ndim != 1 or s.ndim != 1 or data.shape[1] != c.size or c.size != s.size:
        raise DatasetFormatError("scaler shape does not match feature matrix")
    if not (np.isfinite(data).all() and np.isfinite(c).all() and np.isfinite(s).all()):
        raise DatasetFormatError("non-finite values in scaler or feature matrix")
    if (s <= 0).any():
        raise DatasetFormatError("scaler scales must be positive")
    result = (data - c) / s
    if not np.isfinite(result).all():
        raise DatasetFormatError("normalized feature matrix contains non-finite values")
    return result


def _feature_names(profile: DatasetProfile) -> tuple[str, ...]:
    names: list[str] = []
    for channel in profile.channels:
        for stat in profile.feature_config.stats:
            names.append(f"{channel.name}.{stat}")
    return tuple(names)


def prepare_profile(profile: DatasetProfile) -> PreparedProfile:
    """Read one coarse dataset and build normalized normal/anomaly sample pools."""

    # Local import avoids a coarse <-> features import cycle.
    from .coarse import read_coarse

    cfg = profile.feature_config
    table = read_coarse(profile)

    raw_normal: list[np.ndarray] = []
    raw_anomaly: list[np.ndarray] = []
    normal_meta: list[tuple[str, int, int, str | None, int | None]] = []
    anomaly_meta: list[tuple[str, int, int, str | None, int | None]] = []

    for run_spec in profile.runs:
        if run_spec.role not in {"normal", "anomaly", "mixed", "reference"}:
            raise DatasetFormatError(
                f"profile {profile.profile_id!r}: unknown run role {run_spec.role!r}"
            )
        run = table.runs[run_spec.run_id]
        n_rows = run.values.shape[0]
        # Windows are always contiguous in original source row order and never
        # cross an experiment/run boundary.
        for start in range(0, n_rows - cfg.window_size + 1, cfg.stride):
            end = start + cfg.window_size
            labels = run.labels[start:end]
            if np.all(labels == 0):
                pool = "normal"
                source_label: int | None = 0
            elif np.all(labels == 1):
                pool = "anomaly"
                source_label = 1
            elif np.all(labels == -1) and run_spec.role == "reference":
                pool = "normal"
                source_label = None
            else:
                # Transition windows, unobservable-fault windows, and labelled
                # runs with unknown labels are deliberately not used.
                continue
            vector = compute_window_features(run.values[start:end], cfg.stats)
            end_index = end - 1
            timestamp = run.timestamps[end_index] or None
            meta = (run_spec.run_id, start, end_index, timestamp, source_label)
            if pool == "normal":
                raw_normal.append(vector)
                normal_meta.append(meta)
            else:
                raw_anomaly.append(vector)
                anomaly_meta.append(meta)

    if not raw_normal:
        raise DatasetFormatError(
            f"profile {profile.profile_id!r} produced no normal baseline windows"
        )

    normal_raw_matrix = np.vstack(raw_normal)
    center, scale = fit_robust_scaler(normal_raw_matrix)
    normal_matrix = apply_robust_scaler(normal_raw_matrix, center, scale)
    if raw_anomaly:
        anomaly_raw_matrix = np.vstack(raw_anomaly)
        anomaly_matrix = apply_robust_scaler(anomaly_raw_matrix, center, scale)
    else:
        anomaly_matrix = np.empty((0, normal_matrix.shape[1]), dtype=np.float64)

    names = _feature_names(profile)
    expected_dim = len(profile.channels) * len(cfg.stats)
    if len(names) != expected_dim or normal_matrix.shape[1] != expected_dim:
        raise DatasetFormatError("feature dimension does not match channel/statistic declaration")

    def _samples(
        matrix: np.ndarray,
        metadata: list[tuple[str, int, int, str | None, int | None]],
        pool: str,
    ) -> tuple[PreciseSample, ...]:
        result: list[PreciseSample] = []
        for vector, (source_run, start, end_index, timestamp, source_label) in zip(
            matrix, metadata, strict=True
        ):
            result.append(
                PreciseSample(
                    profile_id=profile.profile_id,
                    signature=profile.signature,
                    features=tuple(float(v) for v in vector),
                    source_run=source_run,
                    window_start=start,
                    window_end=end_index,
                    timestamp=timestamp,
                    source_label=source_label,
                    pool=pool,
                )
            )
        return tuple(result)

    schema = FeatureSchema(
        profile_id=profile.profile_id,
        signature=profile.signature,
        feature_names=names,
        window_size=cfg.window_size,
        stride=cfg.stride,
        stats=tuple(cfg.stats),
        scaler=SCALER_NAME,
        center=tuple(float(v) for v in center),
        scale=tuple(float(v) for v in scale),
        baseline_windows=len(normal_meta),
        anomaly_windows=len(anomaly_meta),
    )
    return PreparedProfile(
        profile=profile,
        schema=schema,
        normal_samples=_samples(normal_matrix, normal_meta, "normal"),
        anomaly_samples=_samples(anomaly_matrix, anomaly_meta, "anomaly"),
    )
