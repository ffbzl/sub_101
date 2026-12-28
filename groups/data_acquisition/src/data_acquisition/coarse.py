"""Reader for the repository's canonical coarse CSV format.

Every packaged profile is one gzip-compressed UTF-8 CSV with this fixed frame:

``source_run,seq,timestamp,<channels in manifest order>,label``

Channel names are profile-specific; the frame columns and their order are not.
Rows are ordered by original source row, and windows never cross a source run.
"""

from __future__ import annotations

from dataclasses import dataclass
import csv
from pathlib import Path
import gzip
import hashlib
import io
import math
from typing import Mapping

import numpy as np

from .errors import DatasetFormatError, DatasetIntegrityError
from .features import impute_limited_gaps
from .types import DatasetProfile

COARSE_FRAME_COLUMNS: tuple[str, ...] = ("source_run", "seq", "timestamp")
COARSE_LABEL_COLUMN = "label"


@dataclass
class CoarseRun:
    """Rows of one original run after framing and gap handling."""

    run_id: str
    role: str
    values: np.ndarray
    timestamps: tuple[str, ...]
    labels: np.ndarray


@dataclass
class CoarseTable:
    runs: dict[str, CoarseRun]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_coarse_checksum(profile: DatasetProfile) -> None:
    path = profile.coarse_path
    if not path.is_file():
        raise DatasetFormatError(
            f"profile {profile.profile_id!r}: coarse file does not exist: {path}"
        )
    actual = file_sha256(path)
    if actual.lower() != profile.coarse_sha256.lower():
        raise DatasetIntegrityError(
            f"profile {profile.profile_id!r}: coarse SHA-256 mismatch "
            f"(expected {profile.coarse_sha256}, got {actual})"
        )


def expected_header(profile: DatasetProfile) -> list[str]:
    names = [channel.name for channel in profile.channels]
    return [*COARSE_FRAME_COLUMNS, *names, COARSE_LABEL_COLUMN]


def read_coarse(profile: DatasetProfile, *, verify_checksum: bool = True) -> CoarseTable:
    """Read, frame-check, label-map, and gap-handle one profile's coarse table."""

    path = Path(profile.coarse_path)
    if verify_checksum:
        validate_coarse_checksum(profile)
    elif not path.is_file():
        raise DatasetFormatError(
            f"profile {profile.profile_id!r}: coarse file does not exist: {path}"
        )

    expected_cols = expected_header(profile)
    expected_run_ids = [run.run_id for run in profile.runs]
    expected_by_id = {run.run_id: run for run in profile.runs}
    channel_count = len(profile.channels)
    data: dict[str, dict[str, list[object]]] = {}
    with path.open("rb") as raw_handle:
        with gzip.GzipFile(fileobj=raw_handle) as gz_handle:
            text_handle = io.TextIOWrapper(gz_handle, encoding="utf-8-sig", newline="")
            reader = csv.DictReader(text_handle)
            try:
                header = reader.fieldnames
                if header != expected_cols:
                    raise DatasetFormatError(
                        f"profile {profile.profile_id!r}: header mismatch; "
                        f"expected {expected_cols!r}, got {header!r}"
                    )
                for line_no, row in enumerate(reader, start=2):
                    if None in row or any(value is None for value in row.values()):
                        raise DatasetFormatError(
                            f"profile {profile.profile_id!r}: malformed CSV row {line_no}"
                        )
                    run_id = row["source_run"]
                    if run_id not in expected_by_id:
                        raise DatasetFormatError(
                            f"profile {profile.profile_id!r}: run {run_id!r} at row {line_no} "
                            "is not declared in the manifest"
                        )
                    bucket = data.setdefault(
                        run_id,
                        {"seq": [], "timestamp": [], "rows": [], "labels": []},
                    )
                    seq_text = row["seq"]
                    try:
                        seq = int(seq_text)
                    except (TypeError, ValueError) as exc:
                        raise DatasetFormatError(
                            f"profile {profile.profile_id!r}: invalid seq {seq_text!r} "
                            f"at row {line_no}"
                        ) from exc
                    bucket["seq"].append(seq)  # type: ignore[union-attr]
                    bucket["timestamp"].append(row["timestamp"])  # type: ignore[union-attr]
                    bucket["labels"].append(row[COARSE_LABEL_COLUMN])  # type: ignore[union-attr]

                    values: list[float] = []
                    for channel in profile.channels:
                        text = row[channel.name].strip()
                        if text == "":
                            values.append(float("nan"))
                            continue
                        try:
                            number = float(text)
                        except ValueError as exc:
                            raise DatasetFormatError(
                                f"profile {profile.profile_id!r}: non-numeric value "
                                f"{text!r} for {channel.name!r} at row {line_no}"
                            ) from exc
                        if math.isinf(number):
                            raise DatasetFormatError(
                                f"profile {profile.profile_id!r}: infinite value for "
                                f"{channel.name!r} at row {line_no}"
                            )
                        values.append(number)
                    bucket["rows"].append(values)  # type: ignore[union-attr]
            except (csv.Error, UnicodeError, OSError, EOFError) as exc:
                raise DatasetFormatError(
                    f"profile {profile.profile_id!r}: cannot read coarse CSV: {exc}"
                ) from exc

    missing_runs = [run_id for run_id in expected_run_ids if run_id not in data]
    if missing_runs:
        raise DatasetFormatError(
            f"profile {profile.profile_id!r}: missing declared runs {missing_runs!r}"
        )

    runs: dict[str, CoarseRun] = {}
    for spec in profile.runs:
        bucket = data[spec.run_id]
        seqs: list[int] = bucket["seq"]  # type: ignore[assignment]
        if seqs != list(range(len(seqs))):
            raise DatasetFormatError(
                f"profile {profile.profile_id!r}: run {spec.run_id!r} must have "
                "contiguous seq values 0..n-1 in source order"
            )
        n_rows = len(seqs)
        if n_rows != spec.rows:
            raise DatasetFormatError(
                f"profile {profile.profile_id!r}: run {spec.run_id!r} has {n_rows} rows, "
                f"manifest declares {spec.rows}"
            )
        raw_labels: list[str] = bucket["labels"]  # type: ignore[assignment]
        labels = np.full(n_rows, -1, dtype=np.int8)
        counts = {"0": 0, "1": 0, "unknown": 0}
        for index, text in enumerate(raw_labels):
            value = text.strip()
            if value == "":
                labels[index] = -1
                counts["unknown"] += 1
                continue
            try:
                numeric = float(value)
            except ValueError as exc:
                raise DatasetFormatError(
                    f"profile {profile.profile_id!r}: run {spec.run_id!r} row {index}: "
                    f"invalid label {value!r}"
                ) from exc
            if numeric not in (0.0, 1.0):
                raise DatasetFormatError(
                    f"profile {profile.profile_id!r}: run {spec.run_id!r} row {index}: "
                    f"binary label must be 0, 1 or empty; got {value!r}"
                )
            labels[index] = int(numeric)
            counts[str(int(numeric))] += 1
        if spec.label_counts and dict(spec.label_counts) != counts:
            raise DatasetFormatError(
                f"profile {profile.profile_id!r}: run {spec.run_id!r} label counts "
                f"{counts} do not match manifest {dict(spec.label_counts)}"
            )
        rows: list[list[float]] = bucket["rows"]  # type: ignore[assignment]
        matrix = np.asarray(rows, dtype=np.float64)
        if matrix.shape != (n_rows, channel_count):
            raise DatasetFormatError(
                f"profile {profile.profile_id!r}: run {spec.run_id!r} has shape "
                f"{matrix.shape}, expected {(n_rows, channel_count)}"
            )
        cleaned_columns: list[np.ndarray] = []
        for column_index, channel in enumerate(profile.channels):
            try:
                cleaned = impute_limited_gaps(
                    matrix[:, column_index],
                    profile.feature_config.max_missing_gap,
                )
            except DatasetFormatError as exc:
                raise DatasetFormatError(
                    f"profile {profile.profile_id!r}: run {spec.run_id!r} "
                    f"channel {channel.name!r}: {exc}"
                ) from exc
            cleaned_columns.append(cleaned)
        cleaned_matrix = np.column_stack(cleaned_columns).astype(np.float64, copy=False)
        if not np.isfinite(cleaned_matrix).all():
            raise DatasetFormatError(
                f"profile {profile.profile_id!r}: run {spec.run_id!r} still has non-finite values"
            )
        runs[spec.run_id] = CoarseRun(
            run_id=spec.run_id,
            role=spec.role,
            values=cleaned_matrix,
            timestamps=tuple(bucket["timestamp"]),  # type: ignore[arg-type]
            labels=labels,
        )
    return CoarseTable(runs=runs)
