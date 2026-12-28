"""Load the packaged dataset manifest and lazily prepare profiles."""

from __future__ import annotations

import json
from pathlib import Path
import re
import threading
from typing import Any, Mapping

from .errors import DatasetCatalogError, UnknownProfileError
from .features import PreparedProfile, prepare_profile
from .types import ChannelSpec, DatasetProfile, FeatureConfig, RunSpec

_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")
_ROLES = {"normal", "anomaly", "mixed", "reference"}
_STATS = {"mean", "std", "min", "max"}
_RESERVED = {"source_run", "seq", "timestamp", "label"}


def default_dataset_dir() -> Path:
    """Directory bundled inside the package (also present in editable installs)."""

    return Path(__file__).resolve().parent / "datasets"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise DatasetCatalogError(f"dataset manifest not found: {path}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DatasetCatalogError(f"cannot read dataset manifest {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise DatasetCatalogError("dataset manifest root must be a JSON object")
    return value


def _require_str(mapping: Mapping[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise DatasetCatalogError(f"{context}: missing/non-string field {key!r}")
    return value


def _require_int(mapping: Mapping[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise DatasetCatalogError(f"{context}: missing/non-integer field {key!r}")
    return value


def _require_mapping(mapping: Mapping[str, Any], key: str, context: str) -> Mapping[str, Any]:
    value = mapping.get(key)
    if not isinstance(value, dict):
        raise DatasetCatalogError(f"{context}: missing/object field {key!r}")
    return value


def _parse_profile(raw: Mapping[str, Any], root: Path, index: int) -> DatasetProfile:
    context = f"profile[{index}]"
    profile_id = _require_str(raw, "profile_id", context)
    context = f"profile {profile_id!r}"
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise DatasetCatalogError(f"{context}: invalid profile_id")
    coarse_rel = _require_str(raw, "coarse_file", context)
    root_resolved = root.resolve()
    candidate = (root / coarse_rel).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise DatasetCatalogError(f"{context}: coarse_file escapes dataset root") from exc

    raw_channels = raw.get("channels")
    if not isinstance(raw_channels, list) or not raw_channels:
        raise DatasetCatalogError(f"{context}: channels must be a non-empty array")
    channels: list[ChannelSpec] = []
    channel_names: set[str] = set()
    for channel_index, item in enumerate(raw_channels):
        if not isinstance(item, dict):
            raise DatasetCatalogError(f"{context}: channel[{channel_index}] must be an object")
        name = _require_str(item, "name", f"{context} channel[{channel_index}]")
        if name in channel_names or name in _RESERVED or any(ch in name for ch in ",\r\n"):
            raise DatasetCatalogError(f"{context}: invalid or duplicate channel name {name!r}")
        channel_names.add(name)
        description = _require_str(item, "description", f"{context} channel[{channel_index}]")
        unit = item.get("unit")
        if unit is not None and not isinstance(unit, str):
            raise DatasetCatalogError(f"{context}: channel unit must be a string or null")
        channels.append(ChannelSpec(name=name, description=description, unit=unit))

    raw_cfg = _require_mapping(raw, "feature_config", context)
    window_size = _require_int(raw_cfg, "window_size", f"{context} feature_config")
    stride = _require_int(raw_cfg, "stride", f"{context} feature_config")
    max_missing_gap = _require_int(raw_cfg, "max_missing_gap", f"{context} feature_config")
    stats_raw = raw_cfg.get("stats")
    if not isinstance(stats_raw, list) or not stats_raw or not all(isinstance(x, str) for x in stats_raw):
        raise DatasetCatalogError(f"{context}: feature_config.stats must be a string array")
    stats = tuple(stats_raw)
    if len(set(stats)) != len(stats) or any(item not in _STATS for item in stats):
        raise DatasetCatalogError(f"{context}: unsupported or duplicate stats {stats!r}")
    scaler = _require_str(raw_cfg, "scaler", f"{context} feature_config")
    if scaler != "robust_median_mad":
        raise DatasetCatalogError(f"{context}: unsupported scaler {scaler!r}")
    if window_size < 1 or stride < 1 or max_missing_gap < 0:
        raise DatasetCatalogError(f"{context}: invalid window/stride/gap setting")
    feature_config = FeatureConfig(
        window_size=window_size,
        stride=stride,
        stats=stats,
        max_missing_gap=max_missing_gap,
        scaler=scaler,
    )

    raw_runs = raw.get("runs")
    if not isinstance(raw_runs, list) or not raw_runs:
        raise DatasetCatalogError(f"{context}: runs must be a non-empty array")
    runs: list[RunSpec] = []
    run_ids: set[str] = set()
    for run_index, item in enumerate(raw_runs):
        run_ctx = f"{context} runs[{run_index}]"
        if not isinstance(item, dict):
            raise DatasetCatalogError(f"{run_ctx}: must be an object")
        run_id = _require_str(item, "run_id", run_ctx)
        if run_id in run_ids:
            raise DatasetCatalogError(f"{context}: duplicate run_id {run_id!r}")
        run_ids.add(run_id)
        role = _require_str(item, "role", run_ctx)
        if role not in _ROLES:
            raise DatasetCatalogError(f"{run_ctx}: unsupported role {role!r}")
        source_file = _require_str(item, "source_file", run_ctx)
        rows = _require_int(item, "rows", run_ctx)
        if rows < 1:
            raise DatasetCatalogError(f"{run_ctx}: rows must be positive")
        raw_counts = item.get("label_counts", {})
        if not isinstance(raw_counts, dict):
            raise DatasetCatalogError(f"{run_ctx}: label_counts must be an object")
        counts: dict[str, int] = {}
        for key in ("0", "1", "unknown"):
            value = raw_counts.get(key, 0)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise DatasetCatalogError(f"{run_ctx}: invalid label count for {key!r}")
            counts[key] = value
        runs.append(
            RunSpec(
                run_id=run_id,
                role=role,
                source_file=source_file,
                rows=rows,
                label_counts=counts,
            )
        )

    sha = _require_str(raw, "coarse_sha256", context).lower()
    if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
        raise DatasetCatalogError(f"{context}: coarse_sha256 must be 64 hex characters")

    return DatasetProfile(
        profile_id=profile_id,
        signature=_require_str(raw, "signature", context),
        display_name=_require_str(raw, "display_name", context),
        equipment_class=_require_str(raw, "equipment_class", context),
        equipment_class_label=_require_str(raw, "equipment_class_label", context),
        description=_require_str(raw, "description", context),
        coarse_path=candidate,
        coarse_sha256=sha,
        channels=tuple(channels),
        sampling=dict(_require_mapping(raw, "sampling", context)),
        source=dict(_require_mapping(raw, "source", context)),
        runs=tuple(runs),
        feature_config=feature_config,
        provenance_summary=_require_str(raw, "provenance_summary", context),
    )


class DatasetCatalog:
    """Validated view of the packaged manifest and prepared-profile cache."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else default_dataset_dir()
        manifest = _read_json(self.root / "manifest.json")
        if manifest.get("schema_version") != 1:
            raise DatasetCatalogError("unsupported or missing dataset manifest schema_version")
        raw_profiles = manifest.get("profiles")
        if not isinstance(raw_profiles, list) or not raw_profiles:
            raise DatasetCatalogError("dataset manifest must contain a non-empty profiles array")
        profiles: list[DatasetProfile] = []
        seen_ids: set[str] = set()
        seen_signatures: set[str] = set()
        for index, raw in enumerate(raw_profiles):
            if not isinstance(raw, dict):
                raise DatasetCatalogError(f"profile[{index}] must be an object")
            profile = _parse_profile(raw, self.root, index)
            if profile.profile_id in seen_ids:
                raise DatasetCatalogError(f"duplicate profile_id {profile.profile_id!r}")
            seen_ids.add(profile.profile_id)
            if profile.signature in seen_signatures:
                raise DatasetCatalogError(f"duplicate profile signature {profile.signature!r}")
            seen_signatures.add(profile.signature)
            profiles.append(profile)
        self._profiles: tuple[DatasetProfile, ...] = tuple(profiles)
        self._by_id = {profile.profile_id: profile for profile in profiles}
        self._prepared: dict[str, PreparedProfile] = {}
        self._lock = threading.RLock()

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def list_profiles(self) -> tuple[DatasetProfile, ...]:
        return self._profiles

    def get(self, profile_id: str) -> DatasetProfile:
        try:
            return self._by_id[profile_id]
        except KeyError as exc:
            available = ", ".join(self._by_id)
            raise UnknownProfileError(
                f"unknown dataset profile {profile_id!r}; available: {available}"
            ) from exc

    def prepare(self, profile_id: str) -> PreparedProfile:
        profile = self.get(profile_id)
        with self._lock:
            prepared = self._prepared.get(profile_id)
            if prepared is None:
                prepared = prepare_profile(profile)
                self._prepared[profile_id] = prepared
            return prepared

    def is_prepared(self, profile_id: str) -> bool:
        with self._lock:
            return profile_id in self._prepared

    def profile_summaries(self, *, brief: bool = False) -> list[dict[str, Any]]:
        """Manifest-only summaries plus prepared counts when already available.

        ``brief=True`` is used inside the frequent status response and omits
        long lists of feature names, channels, and scaler vectors.
        """

        prepared_items: dict[str, PreparedProfile] = {}
        with self._lock:
            prepared_items = dict(self._prepared)
        summaries: list[dict[str, Any]] = []
        for profile in self._profiles:
            dim = len(profile.channels) * len(profile.feature_config.stats)
            summary: dict[str, Any] = {
                "profile_id": profile.profile_id,
                "signature": profile.signature,
                "display_name": profile.display_name,
                "equipment_class": profile.equipment_class,
                "equipment_class_label": profile.equipment_class_label,
                "description": profile.description,
                "source": dict(profile.source),
                "provenance_summary": profile.provenance_summary,
                "sampling": dict(profile.sampling),
                "feature_dim": dim,
                "window_size": profile.feature_config.window_size,
                "stride": profile.feature_config.stride,
                "stats": list(profile.feature_config.stats),
                "scaler": profile.feature_config.scaler,
                "baseline_windows": None,
                "anomaly_windows": None,
                "prepared": False,
            }
            if not brief:
                summary["channels"] = [channel.to_dict() for channel in profile.channels]
                summary["runs"] = [run.to_dict() for run in profile.runs]
                summary["feature_names"] = [
                    f"{channel.name}.{stat}"
                    for channel in profile.channels
                    for stat in profile.feature_config.stats
                ]
            prepared = prepared_items.get(profile.profile_id)
            if prepared is not None:
                summary["prepared"] = True
                summary["baseline_windows"] = prepared.schema.baseline_windows
                summary["anomaly_windows"] = prepared.schema.anomaly_windows
                if not brief:
                    summary["center"] = list(prepared.schema.center)
                    summary["scale"] = list(prepared.schema.scale)
            summaries.append(summary)
        return summaries
