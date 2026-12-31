"""Random anomaly generation for dataset profiles without labels.

Profiles that carry annotations inject one of their fully anomaly-labelled
windows (``PreparedProfile.anomaly_samples``).  Some profiles are deliberately
unlabelled reference distributions (for example the hydraulic test rig); they
have no anomaly window to pick.  This module is the single implementation used
both by :meth:`AcquisitionEngine.inject_anomaly` and by the standalone script
``scripts/generate_random_anomaly.py``.

The generated vector is a *synthetic input candidate*, not a real fault label:
it starts from one baseline window and applies a random signed feature-space
shift to every feature.  It never participates in fitting the robust scaler.
"""

from __future__ import annotations

import math
import numbers
import random
from typing import Any

import numpy as np

from .features import PreparedProfile
from .types import PreciseSample

RANDOM_GENERATED_ANOMALY_PROVENANCE = "random_generated_anomaly"
DEFAULT_SYNTHETIC_SIGMA = 8.0


def validate_synthetic_sigma(value: Any) -> float:
    """Return a positive finite sigma or raise ``ValueError``."""

    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError("synthetic_sigma must be a positive number")
    sigma = float(value)
    if not math.isfinite(sigma) or sigma <= 0:
        raise ValueError("synthetic_sigma must be a positive finite number")
    return sigma


def generate_random_anomaly(
    prepared: PreparedProfile,
    base: PreciseSample | None = None,
    *,
    rng: random.Random,
    sigma: float = DEFAULT_SYNTHETIC_SIGMA,
) -> PreciseSample:
    """Generate one synthetic anomaly sample for an unlabelled profile.

    ``base`` defaults to a random draw from the baseline pool.  Every feature
    receives a signed random magnitude in ``sigma × [0.85, 1.15]``; the sign
    is chosen independently per feature.  The supplied ``rng`` makes the
    output reproducible for a fixed seed.
    """

    if not isinstance(rng, random.Random):
        raise TypeError("rng must be a random.Random instance")
    strength = validate_synthetic_sigma(sigma)
    if base is None:
        base = prepared.choose_normal(rng)
    if base.profile_id != prepared.profile.profile_id:
        raise ValueError("base sample belongs to a different profile")
    vector = np.asarray(base.features, dtype=np.float64)
    expected_dim = prepared.schema.feature_dim
    if vector.ndim != 1 or vector.size != expected_dim or expected_dim < 1:
        raise ValueError("base sample feature dimension does not match the profile schema")
    if not np.isfinite(vector).all():
        raise ValueError("base sample features must be finite")
    n = vector.size
    mask = np.fromiter((rng.random() < 0.5 for _ in range(n)), dtype=bool, count=n)
    if not mask.any():
        mask[rng.randrange(n)] = True
    magnitudes = strength * np.fromiter(
        (0.85 + 0.3 * rng.random() for _ in range(n)),
        dtype=np.float64,
        count=n,
    )
    signs = np.where(mask, 1.0, -1.0)
    perturbed = vector + signs * magnitudes
    if not np.isfinite(perturbed).all():
        raise FloatingPointError("randomly generated anomaly vector is not finite")
    return PreciseSample(
        profile_id=prepared.profile.profile_id,
        signature=base.signature,
        features=tuple(float(item) for item in perturbed),
        source_run=base.source_run,
        window_start=base.window_start,
        window_end=base.window_end,
        timestamp=base.timestamp,
        source_label=None,
        pool="anomaly",
    )
