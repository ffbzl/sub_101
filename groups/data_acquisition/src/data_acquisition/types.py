"""Data structures exposed by the data acquisition module."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class ChannelSpec:
    """Description of one numeric coarse-data column."""

    name: str
    description: str
    unit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "unit": self.unit}


@dataclass(frozen=True)
class RunSpec:
    """One original experiment / run included in a profile's coarse table."""

    run_id: str
    role: str
    source_file: str
    rows: int
    label_counts: Mapping[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "role": self.role,
            "source_file": self.source_file,
            "rows": self.rows,
            "label_counts": dict(self.label_counts),
        }


@dataclass(frozen=True)
class FeatureConfig:
    """Configuration for turning coarse rows into model-ready feature vectors."""

    window_size: int
    stride: int
    stats: tuple[str, ...]
    max_missing_gap: int = 0
    scaler: str = "robust_median_mad"

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_size": self.window_size,
            "stride": self.stride,
            "stats": list(self.stats),
            "max_missing_gap": self.max_missing_gap,
            "scaler": self.scaler,
        }


@dataclass(frozen=True)
class DatasetProfile:
    """A validated dataset profile loaded from the packaged manifest."""

    profile_id: str
    signature: str
    display_name: str
    equipment_class: str
    equipment_class_label: str
    description: str
    coarse_path: Path
    coarse_sha256: str
    channels: tuple[ChannelSpec, ...]
    sampling: Mapping[str, Any]
    source: Mapping[str, Any]
    runs: tuple[RunSpec, ...]
    feature_config: FeatureConfig
    provenance_summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "signature": self.signature,
            "display_name": self.display_name,
            "equipment_class": self.equipment_class,
            "equipment_class_label": self.equipment_class_label,
            "description": self.description,
            "channels": [item.to_dict() for item in self.channels],
            "sampling": dict(self.sampling),
            "source": dict(self.source),
            "runs": [item.to_dict() for item in self.runs],
            "feature_config": self.feature_config.to_dict(),
            "provenance_summary": self.provenance_summary,
        }


@dataclass(frozen=True)
class FeatureSchema:
    """Feature names and the baseline scaler learned from normal windows only."""

    profile_id: str
    signature: str
    feature_names: tuple[str, ...]
    window_size: int
    stride: int
    stats: tuple[str, ...]
    scaler: str
    center: tuple[float, ...]
    scale: tuple[float, ...]
    baseline_windows: int
    anomaly_windows: int

    @property
    def feature_dim(self) -> int:
        return len(self.feature_names)

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "signature": self.signature,
            "feature_names": list(self.feature_names),
            "feature_dim": self.feature_dim,
            "window_size": self.window_size,
            "stride": self.stride,
            "stats": list(self.stats),
            "scaler": self.scaler,
            "center": list(self.center),
            "scale": list(self.scale),
            "baseline_windows": self.baseline_windows,
            "anomaly_windows": self.anomaly_windows,
        }


@dataclass(frozen=True)
class PreciseSample:
    """One normalized, fixed-length feature vector ready for ModelManager."""

    profile_id: str
    signature: str
    features: tuple[float, ...]
    source_run: str
    window_start: int
    window_end: int
    timestamp: str | None
    source_label: int | None
    pool: str

    @property
    def feature_dim(self) -> int:
        return len(self.features)

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "signature": self.signature,
            "feature_dim": self.feature_dim,
            "source_run": self.source_run,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "timestamp": self.timestamp,
            "source_label": self.source_label,
            "pool": self.pool,
        }


@dataclass(frozen=True)
class SampleEvent:
    """Bounded, JSON-serializable record of one attempted model input."""

    event_id: int
    occurred_at: str
    trigger: str
    stream_id: str
    signature: str
    profile_id: str
    source_run: str
    window_start: int
    window_end: int
    window_timestamp: str | None
    input_kind: str
    provenance: str
    source_label: int | None
    outcome_kind: str
    outcome: Mapping[str, Any] | None
    ok: bool
    error: str | None = None
    feature_dim: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "occurred_at": self.occurred_at,
            "trigger": self.trigger,
            "stream_id": self.stream_id,
            "signature": self.signature,
            "profile_id": self.profile_id,
            "source_run": self.source_run,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "window_timestamp": self.window_timestamp,
            "input_kind": self.input_kind,
            "provenance": self.provenance,
            "source_label": self.source_label,
            "outcome_kind": self.outcome_kind,
            "outcome": dict(self.outcome) if self.outcome is not None else None,
            "ok": self.ok,
            "error": self.error,
            "feature_dim": self.feature_dim,
        }
