"""Health score, alert grading and SLA policy.

The formulas are deliberately small, deterministic and documented. They use
only the model layer's raw outputs (``is_anomaly``, ``anomaly_score``,
``threshold``) and never reinterpret ``anomaly_score`` as a probability or
recalculate ``is_anomaly``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import math
from typing import Any, Sequence

from .entities import AlertGrade, HealthBand
from .errors import InvalidRequestError
from .validation import require_bool, require_finite_number


def _finite_config(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRequestError(f"{field_name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise InvalidRequestError(f"{field_name} must be a finite number")
    return number


def _int_config(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidRequestError(f"{field_name} must be an integer")
    return value


@dataclass(frozen=True)
class HealthPolicy:
    """Parameters of the rolling health score.

    ``score = 100 * (1 - weighted mean of severities)`` over the latest
    ``window_size`` observations, with weights ``1, decay, decay**2, ...``
    from newest to oldest. Empty windows have no score.
    """

    window_size: int = 20
    decay: float = 0.6
    scale_floor: float = 0.05
    severity_floor: float = 0.2
    severity_half_point: float = 0.25
    healthy_min: float = 85.0
    watch_min: float = 70.0
    degraded_min: float = 40.0

    def __post_init__(self) -> None:
        _int_config(self.window_size, "health.window_size")
        if self.window_size < 1:
            raise InvalidRequestError("health.window_size must be >= 1")
        _finite_config(self.decay, "health.decay")
        if not 0.0 < self.decay < 1.0:
            raise InvalidRequestError("health.decay must be in (0, 1)")
        for name in ("scale_floor", "severity_floor", "severity_half_point"):
            _finite_config(getattr(self, name), f"health.{name}")
        if self.scale_floor <= 0.0:
            raise InvalidRequestError("health.scale_floor must be > 0")
        if not 0.0 < self.severity_floor < 1.0:
            raise InvalidRequestError("health.severity_floor must be in (0, 1)")
        if self.severity_half_point <= 0.0:
            raise InvalidRequestError("health.severity_half_point must be > 0")
        for name in ("healthy_min", "watch_min", "degraded_min"):
            _finite_config(getattr(self, name), f"health.{name}")
        if not (
            100.0 >= self.healthy_min > self.watch_min > self.degraded_min >= 0.0
        ):
            raise InvalidRequestError(
                "health bands must satisfy 100 >= healthy_min > watch_min > degraded_min >= 0"
            )

    def to_dict(self) -> dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


@dataclass(frozen=True)
class AlertPolicy:
    """Relative-excess bands for alert grading.

    For an anomaly: ``ratio = max(0, (anomaly_score - threshold)) / max(|threshold|, scale_floor)``.
    Bands are half-open: ``ratio < low_max_ratio`` is low, etc.
    """

    low_max_ratio: float = 0.05
    medium_max_ratio: float = 0.15
    high_max_ratio: float = 0.30

    def __post_init__(self) -> None:
        for name in ("low_max_ratio", "medium_max_ratio", "high_max_ratio"):
            _finite_config(getattr(self, name), f"alerts.{name}")
        if not (
            0.0 < self.low_max_ratio < self.medium_max_ratio < self.high_max_ratio
        ):
            raise InvalidRequestError(
                "alerts bands must satisfy 0 < low_max_ratio < medium_max_ratio < high_max_ratio"
            )

    def to_dict(self) -> dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


@dataclass(frozen=True)
class SlaPolicy:
    """Minutes from work-order creation to its due time, by grade/priority."""

    low_minutes: int = 4320
    medium_minutes: int = 1440
    high_minutes: int = 480
    critical_minutes: int = 120

    def __post_init__(self) -> None:
        for name in (
            "low_minutes",
            "medium_minutes",
            "high_minutes",
            "critical_minutes",
        ):
            _int_config(getattr(self, name), f"sla.{name}")
            if getattr(self, name) <= 0:
                raise InvalidRequestError(f"sla.{name} must be > 0")

    def minutes_for(self, level: str) -> int:
        mapping = {
            "low": self.low_minutes,
            "medium": self.medium_minutes,
            "high": self.high_minutes,
            "critical": self.critical_minutes,
        }
        if level not in mapping:
            raise InvalidRequestError(
                "level must be one of: low, medium, high, critical"
            )
        return mapping[level]

    def to_dict(self) -> dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


@dataclass(frozen=True)
class MaintenancePolicy:
    """Complete, immutable policy for scoring and routing."""

    health: HealthPolicy = field(default_factory=HealthPolicy)
    alerts: AlertPolicy = field(default_factory=AlertPolicy)
    sla: SlaPolicy = field(default_factory=SlaPolicy)
    auto_assign_alerts: bool = True
    dedupe_history_size: int = 1000

    def __post_init__(self) -> None:
        if not isinstance(self.health, HealthPolicy):
            raise InvalidRequestError("policy.health must be a HealthPolicy")
        if not isinstance(self.alerts, AlertPolicy):
            raise InvalidRequestError("policy.alerts must be an AlertPolicy")
        if not isinstance(self.sla, SlaPolicy):
            raise InvalidRequestError("policy.sla must be an SlaPolicy")
        if not isinstance(self.auto_assign_alerts, bool):
            raise InvalidRequestError("policy.auto_assign_alerts must be a boolean")
        _int_config(self.dedupe_history_size, "policy.dedupe_history_size")
        if self.dedupe_history_size < 200:
            raise InvalidRequestError(
                "policy.dedupe_history_size must be >= 200 (acquisition history cap)"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "health": self.health.to_dict(),
            "alerts": self.alerts.to_dict(),
            "sla": self.sla.to_dict(),
            "auto_assign_alerts": self.auto_assign_alerts,
            "dedupe_history_size": self.dedupe_history_size,
        }


DEFAULT_POLICY = MaintenancePolicy()


def excess_ratio(anomaly_score: Any, threshold: Any, *, scale_floor: float) -> float:
    """Normalized excess of a score above its threshold, clamped at zero.

    A lower bound on the scale keeps the ratio defined when ``threshold`` is
    zero or negative. The score is a raw model output, not a probability.
    """

    score = require_finite_number(anomaly_score, "anomaly_score")
    threshold_value = require_finite_number(threshold, "threshold")
    floor = _finite_config(scale_floor, "scale_floor")
    if floor <= 0.0:
        raise InvalidRequestError("scale_floor must be > 0")
    scale = max(abs(threshold_value), floor)
    difference = score - threshold_value
    if not math.isfinite(difference):
        # Huge finite operands can overflow the subtraction/division. Treat
        # that as a very large excess rather than letting NaN into severity.
        return 1.0e12
    ratio = max(0.0, difference / scale)
    if not math.isfinite(ratio):
        return 1.0e12
    return ratio


def observation_severity(
    is_anomaly: Any,
    anomaly_score: Any,
    threshold: Any,
    policy: HealthPolicy = HealthPolicy(),
) -> float:
    """Map one model result to a [0, 1] health-burden severity.

    Normal results always have severity 0. Anomalous results are never below
    ``policy.severity_floor`` and saturate smoothly towards 1 as the relative
    excess grows.
    """

    flag = require_bool(is_anomaly, "is_anomaly")
    require_finite_number(anomaly_score, "anomaly_score")
    require_finite_number(threshold, "threshold")
    if not isinstance(policy, HealthPolicy):
        raise InvalidRequestError("policy must be a HealthPolicy")
    if not flag:
        return 0.0
    ratio = excess_ratio(anomaly_score, threshold, scale_floor=policy.scale_floor)
    remaining = ratio / (ratio + policy.severity_half_point)
    severity = policy.severity_floor + (1.0 - policy.severity_floor) * remaining
    return min(1.0, max(policy.severity_floor, severity))


def grade_observation(
    is_anomaly: Any,
    anomaly_score: Any,
    threshold: Any,
    policy: AlertPolicy = AlertPolicy(),
    *,
    scale_floor: float = 0.05,
) -> AlertGrade | None:
    """Return ``None`` for a normal result, otherwise its alert grade."""

    flag = require_bool(is_anomaly, "is_anomaly")
    require_finite_number(anomaly_score, "anomaly_score")
    require_finite_number(threshold, "threshold")
    if not isinstance(policy, AlertPolicy):
        raise InvalidRequestError("policy must be an AlertPolicy")
    if not flag:
        return None
    ratio = excess_ratio(anomaly_score, threshold, scale_floor=scale_floor)
    if ratio < policy.low_max_ratio:
        return AlertGrade.LOW
    if ratio < policy.medium_max_ratio:
        return AlertGrade.MEDIUM
    if ratio < policy.high_max_ratio:
        return AlertGrade.HIGH
    return AlertGrade.CRITICAL


def compute_health_score(
    severities: Sequence[float],
    policy: HealthPolicy = HealthPolicy(),
) -> float | None:
    """Compute a rounded 0-100 health score from ordered severities (oldest first)."""

    if not isinstance(policy, HealthPolicy):
        raise InvalidRequestError("policy must be a HealthPolicy")
    if not isinstance(severities, Sequence) or isinstance(severities, (str, bytes)):
        raise InvalidRequestError("severities must be a sequence")
    window: list[float] = []
    for index, raw in enumerate(severities):
        value = require_finite_number(raw, f"severities[{index}]")
        if value < 0.0 or value > 1.0:
            raise InvalidRequestError("severities must be within [0, 1]")
        window.append(value)
    window = window[-policy.window_size :]
    if not window:
        return None
    total = 0.0
    weight_sum = 0.0
    weight = 1.0
    for severity in reversed(window):
        total += weight * severity
        weight_sum += weight
        weight *= policy.decay
    burden = total / weight_sum if weight_sum > 0 else 0.0
    score = max(0.0, min(100.0, 100.0 * (1.0 - burden)))
    return round(score, 1)


def health_band_for(
    score: float | None,
    policy: HealthPolicy = HealthPolicy(),
) -> HealthBand:
    """Classify a health score; ``None`` maps to ``unknown``."""

    if not isinstance(policy, HealthPolicy):
        raise InvalidRequestError("policy must be a HealthPolicy")
    if score is None:
        return HealthBand.UNKNOWN
    value = require_finite_number(score, "score")
    if value < 0.0 or value > 100.0:
        raise InvalidRequestError("score must be within [0, 100]")
    if value >= policy.healthy_min:
        return HealthBand.HEALTHY
    if value >= policy.watch_min:
        return HealthBand.WATCH
    if value >= policy.degraded_min:
        return HealthBand.DEGRADED
    return HealthBand.CRITICAL
