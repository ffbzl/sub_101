#!/usr/bin/env python3
"""Reproducibly fetch the three public sources and rebuild the coarse snapshots.

This is a development-time builder.  The runtime package only reads the
resulting pre-saved coarse tables and never needs network access.

Example (from the group root):
    python scripts/fetch_and_build.py --cache-dir D:\\dataset_cache
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import urllib.request
from typing import Any, Iterable
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = ROOT / "src" / "data_acquisition" / "datasets"
COARSE_DIR = DATASET_DIR / "coarse"
LICENSE_DIR = DATASET_DIR / "licenses"
ACCESS_DATE = "2026-12-25"

SKAB_COMMIT = "b2c0d46c2971dcbfe71e26087b6d231998bb91c2"
SKAB_ZIP = f"SKAB-{SKAB_COMMIT}.zip"
SKAB_URL = f"https://codeload.github.com/waico/SKAB/zip/{SKAB_COMMIT}"
SKAB_SHA256 = "45ac11b460e495ba2c1301c3f8e871b688b5ecfa6cd0770b4225594fe45efc80"

ZENODO_RECORD = "25055495"
ZENODO_RECORDS_URL = "https://zenodo.org/api/records/" + ZENODO_RECORD
ZENODO_DOI = "10.5281/zenodo.25055495"
ZENODO_CONCEPT_DOI = "10.5281/zenodo.17395543"
ZENODO_VERSION = "1.1.4"
ZENODO_FILES = {
    "01_Batch_Distillation_Plant_M-202210_Timeseries_Sensors.zip": {
        "sha256": "1f53b67401458735f4e12c51e84415a52a04104e150e4cc9d560ab9d39545d01",
        "size": 36470058,
    },
    "00_Batch_Distillation_Plant_M-202210_Timeseries_Label_Anomaly_Metadata.zip": {
        "sha256": "64005cf6209424183955591ba4b96a4ed4b8533ef480ba5a3376d5041b942540",
        "size": 1737200,
    },
}

UCI_ZIP = "hydraulic+system+condition+monitoring.zip"
UCI_URL = "https://archive.ics.uci.edu/static/public/447/condition+monitoring+of+hydraulic+systems.zip"
UCI_SHA256 = "24128aad2ee45eea7e6b63ebbd9992cdf25d0483a2cebefbfc13bc69079af1f2"
DIST_SYSTEM = "batch_dist_ternary_butan-1-ol+propan-2-ol+water"
DIST_OP = "operating_point_014"
DIST_SENSORS_PREFIX = "01_Batch_Distillation_Plant_M-202210_Timeseries_Sensors/Operation/"
DIST_LABELS_PREFIX = "00_Batch_Distillation_Plant_M-202210_Timeseries_Label_Anomaly_Metadata/Operation/"
DISTILLATION_CHANNELS = [
    "LS701", "LS702", "T701", "T702", "T703", "T704", "T706", "T708",
    "T709", "T711", "T712", "T705", "FT703", "FT704", "PDI701", "PDI702",
    "PY23", "FYI702",
]
DISTILLATION_DESCRIPTIONS = {
    "LS701": "液位传感器（Level sensor）",
    "LS702": "液位传感器（Level sensor）",
    "T701": "温度传感器（Temperature sensor）",
    "T702": "温度传感器（Temperature sensor）",
    "T703": "温度传感器（Temperature sensor）",
    "T704": "温度传感器（Temperature sensor）",
    "T706": "温度传感器（Temperature sensor）",
    "T708": "温度传感器（Temperature sensor）",
    "T709": "温度传感器（Temperature sensor）",
    "T711": "温度传感器（Temperature sensor）",
    "T712": "温度传感器（Temperature sensor）",
    "T705": "温度传感器（Temperature sensor）",
    "FT703": "质量流量传感器（Mass flux sensor）",
    "FT704": "质量流量传感器（Mass flux sensor）",
    "PDI701": "差压传感器（Differential pressure sensor）",
    "PDI702": "差压传感器（Differential pressure sensor）",
    "PY23": "压力传感器（Pressure sensor）",
    "FYI702": "流量传感器（Flux sensor）",
}

SKAB_CHANNELS = [
    "Accelerometer1RMS", "Accelerometer2RMS", "Current", "Pressure",
    "Temperature", "Thermocouple", "Voltage", "Volume Flow RateRMS",
]
SKAB_CHANNEL_INFO = {
    "Accelerometer1RMS": ("g", "振动加速度 RMS（Accelerometer 1）"),
    "Accelerometer2RMS": ("g", "振动加速度 RMS（Accelerometer 2）"),
    "Current": ("A", "电动机电流"),
    "Pressure": ("bar", "水泵后回路压力"),
    "Temperature": ("degC", "电动机机体温度"),
    "Thermocouple": ("degC", "循环回路流体热电偶温度"),
    "Voltage": ("V", "电动机电压"),
    "Volume Flow RateRMS": ("L/min", "回路体积流量 RMS"),
}

HYDRAULIC_SENSORS = [
    ("PS1", "bar", "压力传感器 PS1（100 Hz）"),
    ("PS2", "bar", "压力传感器 PS2（100 Hz）"),
    ("PS3", "bar", "压力传感器 PS3（100 Hz）"),
    ("PS4", "bar", "压力传感器 PS4（100 Hz）"),
    ("PS5", "bar", "压力传感器 PS5（100 Hz）"),
    ("PS6", "bar", "压力传感器 PS6（100 Hz）"),
    ("EPS1", "W", "电动机功率 EPS1（100 Hz）"),
    ("FS1", "L/min", "体积流量 FS1（10 Hz）"),
    ("FS2", "L/min", "体积流量 FS2（10 Hz）"),
    ("TS1", "degC", "温度 TS1（1 Hz）"),
    ("TS2", "degC", "温度 TS2（1 Hz）"),
    ("TS3", "degC", "温度 TS3（1 Hz）"),
    ("TS4", "degC", "温度 TS4（1 Hz）"),
    ("VS1", "mm/s", "振动速度 VS1（1 Hz）"),
    ("CE", "%", "冷却效率 CE（虚拟量，1 Hz）"),
    ("CP", "kW", "冷却功率 CP（虚拟量，1 Hz）"),
    ("SE", "%", "效率因子 SE（虚拟量，1 Hz）"),
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download(url: str, destination: Path, expected_sha256: str, *, refresh: bool) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not refresh:
        actual = sha256_file(destination)
        if actual.lower() != expected_sha256:
            raise RuntimeError(
                f"cached file checksum mismatch: {destination} ({actual} != {expected_sha256}); "
                "re-run with --refresh"
            )
        return destination
    temporary = destination.with_suffix(destination.suffix + ".part")
    print(f"download {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "lab-data-acquisition-builder/0.1"})
    with urllib.request.urlopen(request, timeout=180) as response, temporary.open("wb") as out:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            out.write(block)
    actual = sha256_file(temporary)
    if actual.lower() != expected_sha256:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"download checksum mismatch: {actual} != {expected_sha256}")
    os.replace(temporary, destination)
    return destination


def write_gzip_csv(path: Path, header: list[str], rows: Iterable[list[object]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
            text = io.TextIOWrapper(gz, encoding="utf-8", newline="")
            writer = csv.writer(text, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
            text.flush()
            text.detach()
    actual = sha256_file(temporary)
    os.replace(temporary, path)
    return actual


def _zenodo_file_urls(record_payload: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in record_payload.get("files", []):
        key = item.get("key")
        if key in ZENODO_FILES:
            result[key] = item["links"]["self"]
    missing = set(ZENODO_FILES) - set(result)
    if missing:
        raise RuntimeError(f"Zenodo record does not expose required files: {missing}")
    return result


def ensure_sources(cache_dir: Path, *, refresh: bool) -> dict[str, Path]:
    print("checking pinned data sources", flush=True)
    paths: dict[str, Path] = {}
    paths["skab"] = download(SKAB_URL, cache_dir / SKAB_ZIP, SKAB_SHA256, refresh=refresh)
    pending: dict[str, dict[str, object]] = {}
    for key, meta in ZENODO_FILES.items():
        cached = cache_dir / key
        if cached.exists() and not refresh:
            actual = sha256_file(cached)
            if actual.lower() != meta["sha256"]:
                raise RuntimeError(
                    f"cached file checksum mismatch: {cached} ({actual} != {meta['sha256']}); "
                    "re-run with --refresh"
                )
            paths[key] = cached
        else:
            pending[key] = meta
    # Zenodo links are resolved from the pinned API record only when needed.
    if pending:
        request = urllib.request.Request(
            ZENODO_RECORDS_URL, headers={"User-Agent": "lab-data-acquisition-builder/0.1"}
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
        links = _zenodo_file_urls(payload)
        for key, meta in pending.items():
            paths[key] = download(links[key], cache_dir / key, meta["sha256"], refresh=True)
    paths["uci"] = download(UCI_URL, cache_dir / UCI_ZIP, UCI_SHA256, refresh=refresh)
    return paths


def _zip_member(z: zipfile.ZipFile, suffix: str) -> str:
    matches = [name for name in z.namelist() if name.endswith(suffix)]
    if len(matches) != 1:
        raise RuntimeError(f"expected one zip member ending with {suffix!r}, got {matches!r}")
    return matches[0]


def _distillation_label(raw: str) -> str:
    value = raw.strip()
    if value == "0":
        return "0"
    if value in {"2", "3"}:
        return "1"
    if value == "1":
        return ""  # unobservable fault: not used as normal or as anomaly
    raise RuntimeError(f"unexpected distillation source label {raw!r}")


def build_distillation(sensor_zip: Path, label_zip: Path) -> dict[str, Any]:
    definitions = [
        ("op014_train_normal_001", "normal", "train_normal_experiment_001.csv"),
        ("op014_train_normal_002", "normal", "train_normal_experiment_002.csv"),
        ("op014_test_anormal_001", "mixed", "test_anormal_experiment_001.csv"),
    ]
    rows: list[list[object]] = []
    run_specs: list[dict[str, Any]] = []
    with zipfile.ZipFile(sensor_zip) as zs, zipfile.ZipFile(label_zip) as zl:
        for run_id, role, filename in definitions:
            rel = f"{DIST_SYSTEM}/{DIST_OP}/{filename}"
            sensor_name = _zip_member(zs, DIST_SENSORS_PREFIX + rel)
            label_name = _zip_member(zl, DIST_LABELS_PREFIX + rel)
            sensor_reader = csv.DictReader(
                io.StringIO(zs.read(sensor_name).decode("utf-8-sig"))
            )
            label_reader = csv.DictReader(
                io.StringIO(zl.read(label_name).decode("utf-8-sig"))
            )
            if sensor_reader.fieldnames != ["Time", *DISTILLATION_CHANNELS]:
                raise RuntimeError(f"unexpected distillation header: {sensor_reader.fieldnames}")
            if label_reader.fieldnames != ["Time", "Label (anomaly)"]:
                raise RuntimeError(f"unexpected label header: {label_reader.fieldnames}")
            counts = {"0": 0, "1": 0, "unknown": 0}
            n_rows = 0
            for seq, (srow, lrow) in enumerate(zip(sensor_reader, label_reader, strict=True)):
                if srow["Time"] != lrow["Time"]:
                    raise RuntimeError(f"{filename}: time mismatch at row {seq}")
                mapped = _distillation_label(lrow["Label (anomaly)"])
                counts["unknown" if mapped == "" else mapped] += 1
                values = [srow[channel].strip() for channel in DISTILLATION_CHANNELS]
                for channel, text in zip(DISTILLATION_CHANNELS, values, strict=True):
                    number = float(text)
                    if not np.isfinite(number):
                        raise RuntimeError(f"{filename}: non-finite {channel} at row {seq}")
                rows.append([run_id, seq, srow["Time"], *values, mapped])
                n_rows += 1
            run_specs.append(
                {
                    "run_id": run_id,
                    "role": role,
                    "source_file": f"{DIST_SYSTEM}/{DIST_OP}/{filename}",
                    "rows": n_rows,
                    "label_counts": counts,
                }
            )
            print(f"distillation {run_id}: {n_rows} rows, labels={counts}", flush=True)
    profile_id = "lab_batch_distillation"
    output = COARSE_DIR / f"{profile_id}.csv.gz"
    header = ["source_run", "seq", "timestamp", *DISTILLATION_CHANNELS, "label"]
    digest = write_gzip_csv(output, header, rows)
    source = {
        "dataset_title": "Batch Distillation Data for Developing Machine Learning Anomaly Detection Methods",
        "provider": "Zenodo / Rheinland-Pfälzische Technische Universität Kaiserslautern-Landau et al.",
        "url": f"https://zenodo.org/records/{ZENODO_RECORD}",
        "doi": ZENODO_DOI,
        "concept_doi": ZENODO_CONCEPT_DOI,
        "version": ZENODO_VERSION,
        "publication_date": "2026-12-16",
        "authors": [
            "Arweiler, Justus", "Jungjohann, Indra", "Werner, Jennifer",
            "Muraleedharan, Aparna", "Schmid, Jochen", "Leitte, Heike",
            "Burger, Jakob", "Münnemann, Kerstin", "Bortz, Michael",
            "Jirasek, Fabian", "Hasse, Hans",
        ],
        "license": "CC-BY-4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "accessed_on": ACCESS_DATE,
        "archives": [
            {
                "key": key,
                "sha256": meta["sha256"],
                "size": meta["size"],
            }
            for key, meta in ZENODO_FILES.items()
        ],
    }
    return {
        "profile_id": profile_id,
        "signature": "实验室设备-间歇精馏装置-M202210",
        "display_name": "实验室级间歇精馏装置（正丁醇/异丙醇/水，操作点014）",
        "equipment_class": "laboratory_equipment",
        "equipment_class_label": "实验室设备",
        "description": (
            "RPTU 等公开的实验室规模间歇精馏实验装置。选用正丁醇/异丙醇/水三元体系"
            "操作点014的两次无故障运行与一次含可观测异常运行；传感器为温度、压力、"
            "差压、液位与流量共18路。"
        ),
        "coarse_file": f"coarse/{profile_id}.csv.gz",
        "coarse_sha256": digest,
        "channels": [
            {"name": name, "unit": None, "description": DISTILLATION_DESCRIPTIONS[name]}
            for name in DISTILLATION_CHANNELS
        ],
        "sampling": {
            "nominal_hz": 1.0,
            "timestamp_kind": "time_of_day_only",
            "window_time_policy": "row_order",
            "notes": (
                "原始 Operation 阶段约 1 Hz；源时间列只有 HH:MM:SS、无日期，保留原字符串，"
                "不伪造日期；窗口按源行序切分且不跨运行。"
            ),
        },
        "source": source,
        "provenance_summary": (
            "Zenodo v1.1.4 的 Operation 传感器与标注；选取三元体系操作点014的 "
            "train_normal_experiment_001/002 与 test_anormal_experiment_001。"
            "标注 0→正常(0)，2/3→可观测异常(1)，1→未观测故障(空，不进正常/异常池)。"
        ),
        "runs": run_specs,
        "feature_config": {
            "window_size": 60,
            "stride": 30,
            "stats": ["mean", "std", "min", "max"],
            "max_missing_gap": 2,
            "scaler": "robust_median_mad",
        },
    }


def build_skab(skab_zip: Path) -> dict[str, Any]:
    rows: list[list[object]] = []
    run_specs: list[dict[str, Any]] = []
    definitions = [
        ("anomaly_free", "normal", "anomaly-free/anomaly-free.csv", "anomaly-free.csv"),
        ("valve1_0", "mixed", "valve1/0.csv", "valve1/0.csv"),
    ]
    with zipfile.ZipFile(skab_zip) as z:
        license_member = next(
            name for name in z.namelist()
            if name.count("/") == 1 and name.endswith("/LICENSE")
        )
        LICENSE_DIR.mkdir(parents=True, exist_ok=True)
        (LICENSE_DIR / "SKAB-GPL-3.0.txt").write_bytes(z.read(license_member))
        for run_id, role, relative, suffix in definitions:
            member = _zip_member(z, "/data/" + relative)
            reader = csv.DictReader(
                io.StringIO(z.read(member).decode("utf-8-sig")), delimiter=";"
            )
            expected = ["datetime", *SKAB_CHANNELS]
            if relative != "anomaly-free/anomaly-free.csv":
                expected += ["anomaly", "changepoint"]
            if reader.fieldnames != expected:
                raise RuntimeError(f"unexpected SKAB header in {relative}: {reader.fieldnames}")
            counts = {"0": 0, "1": 0, "unknown": 0}
            n_rows = 0
            for seq, source_row in enumerate(reader):
                if relative == "anomaly-free/anomaly-free.csv":
                    label = "0"
                else:
                    raw = source_row["anomaly"].strip()
                    if raw not in {"0", "1", "0.0", "1.0"}:
                        raise RuntimeError(f"{relative}: invalid anomaly label {raw!r}")
                    label = "1" if float(raw) == 1.0 else "0"
                counts[label] += 1
                values: list[str] = []
                for channel in SKAB_CHANNELS:
                    text = source_row[channel].strip()
                    number = float(text)
                    if not np.isfinite(number):
                        raise RuntimeError(f"{relative}: non-finite {channel} at row {seq}")
                    values.append(text)
                rows.append([run_id, seq, source_row["datetime"].strip(), *values, label])
                n_rows += 1
            run_specs.append(
                {
                    "run_id": run_id,
                    "role": role,
                    "source_file": relative,
                    "rows": n_rows,
                    "label_counts": counts,
                }
            )
            print(f"skab {run_id}: {n_rows} rows, labels={counts}", flush=True)
    profile_id = "lab_circulation_loop_skab"
    output = COARSE_DIR / f"{profile_id}.csv.gz"
    header = ["source_run", "seq", "timestamp", *SKAB_CHANNELS, "label"]
    digest = write_gzip_csv(output, header, rows)
    source = {
        "dataset_title": "Skoltech Anomaly Benchmark (SKAB)",
        "provider": "Skoltech / waico GitHub repository",
        "url": f"https://github.com/waico/SKAB/tree/{SKAB_COMMIT}",
        "doi": "10.34740/kaggle/dsv/1693952",
        "version": "v0.9 (repository snapshot)",
        "commit": SKAB_COMMIT,
        "authors": ["Katser, Iurii D.", "Kozitsin, Vyacheslav O."],
        "citation": (
            "Iurii D. Katser and Vyacheslav O. Kozitsin, “Skoltech Anomaly Benchmark (SKAB).” "
            "Kaggle, 2020, doi: 10.34740/KAGGLE/DSV/1693952."
        ),
        "license": "GPL-3.0",
        "license_url": "https://www.gnu.org/licenses/gpl-3.0.html",
        "accessed_on": ACCESS_DATE,
        "archives": [{"key": SKAB_ZIP, "sha256": SKAB_SHA256, "size": 5419930}],
    }
    return {
        "profile_id": profile_id,
        "signature": "实验室循环泵试验台-SKAB",
        "display_name": "SKAB 实验室循环泵试验台（水泵与调节阀回路）",
        "equipment_class": "laboratory_equipment",
        "equipment_class_label": "实验室设备",
        "description": (
            "Skoltech Anomaly Benchmark 的实验室循环泵试验台：水泵、回路与调节阀，"
            "采集双路振动加速度、电流、压力、机体/流体温度、电压和体积流量。"
            "它是实验室台架而非商用台式仪器，归入实验室设备属性。"
        ),
        "coarse_file": f"coarse/{profile_id}.csv.gz",
        "coarse_sha256": digest,
        "channels": [
            {"name": name, "unit": SKAB_CHANNEL_INFO[name][0], "description": SKAB_CHANNEL_INFO[name][1]}
            for name in SKAB_CHANNELS
        ],
        "sampling": {
            "nominal_hz": 1.0,
            "timestamp_kind": "iso_datetime",
            "window_time_policy": "row_order",
            "notes": (
                "源采样约 1 Hz，原始时间戳存在缺秒但并非伪造补点；窗口按源行序切分，"
                "不按时间重采样，不跨运行。"
            ),
        },
        "source": source,
        "provenance_summary": (
            "GitHub 固定提交快照。normal 池来自 anomaly-free/anomaly-free.csv（源文件声明无异常）"
            "以及 valve1/0.csv 的 anomaly=0 正常段（异常前与恢复后）；anomaly 池来自 "
            "valve1/0.csv 的 anomaly=1 标签段。"
            "另记录原始 changepoint 列未参与本项目；未修改原始数据文件。"
        ),
        "runs": run_specs,
        "feature_config": {
            "window_size": 60,
            "stride": 30,
            "stats": ["mean", "std", "min", "max"],
            "max_missing_gap": 2,
            "scaler": "robust_median_mad",
        },
    }


def _cycle_statistics(line: bytes) -> tuple[float, float]:
    text = line.decode("ascii").strip()
    if not text:
        raise RuntimeError("empty hydraulic data row")
    values = np.fromstring(text, sep="\t", dtype=np.float64)
    if values.size == 0 or not np.isfinite(values).all():
        raise RuntimeError("invalid hydraulic data row")
    return float(np.mean(values)), float(np.std(values, ddof=0))


def build_hydraulic(uci_zip: Path) -> dict[str, Any]:
    computed: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    with zipfile.ZipFile(uci_zip) as z:
        for sensor, _unit, _description in HYDRAULIC_SENSORS:
            means: list[float] = []
            stds: list[float] = []
            with z.open(f"{sensor}.txt") as handle:
                for line_no, line in enumerate(handle, start=1):
                    mean, std = _cycle_statistics(line)
                    means.append(mean)
                    stds.append(std)
            if len(means) != 2205:
                raise RuntimeError(f"{sensor}: expected 2205 cycles, got {len(means)}")
            computed[sensor] = (np.asarray(means), np.asarray(stds))
            print(f"hydraulic {sensor}: {len(means)} cycles summarised", flush=True)
    n_cycles = 2205
    rows: list[list[object]] = []
    run_id = "hydraulic_cycles_0001_2205"
    for index in range(n_cycles):
        values: list[str] = []
        for sensor, _unit, _description in HYDRAULIC_SENSORS:
            mean, std = computed[sensor]
            values.append(format(float(mean[index]), ".10g"))
            values.append(format(float(std[index]), ".10g"))
        rows.append([run_id, index, "", *values, ""])
    profile_id = "general_hydraulic_test_rig"
    output = COARSE_DIR / f"{profile_id}.csv.gz"
    channels: list[dict[str, Any]] = []
    for sensor, unit, description in HYDRAULIC_SENSORS:
        channels.append(
            {
                "name": f"{sensor}_mean",
                "unit": unit,
                "description": f"{description}；每 60 秒循环内全部原始采样点的均值",
            }
        )
        channels.append(
            {
                "name": f"{sensor}_std",
                "unit": unit,
                "description": f"{description}；每 60 秒循环内全部原始采样点的总体标准差（ddof=0）",
            }
        )
    header = ["source_run", "seq", "timestamp", *[item["name"] for item in channels], "label"]
    digest = write_gzip_csv(output, header, rows)
    source = {
        "dataset_title": "Condition monitoring of hydraulic systems",
        "provider": "UCI Machine Learning Repository / ZeMA gGmbH",
        "url": "https://archive.ics.uci.edu/dataset/447/condition+monitoring+of+hydraulic+systems",
        "doi": "10.24432/C5CW21",
        "version": "as downloaded (no dataset version field)",
        "authors": ["Nikolai Helwig", "Eliseo Pignanelli", "Andreas Schütze"],
        "citation": (
            "Helwig, N., Pignanelli, E., & Schütze, A. (2015). Condition monitoring of "
            "hydraulic systems [Dataset]. UCI Machine Learning Repository. "
            "https://doi.org/10.24432/C5CW21"
        ),
        "license": "CC-BY-4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "accessed_on": ACCESS_DATE,
        "archives": [{"key": UCI_ZIP, "sha256": UCI_SHA256, "size": 76601704}],
    }
    return {
        "profile_id": profile_id,
        "signature": "通用液压试验台-UCI",
        "display_name": "UCI 液压试验台（冷却/过滤回路与主工作回路）",
        "equipment_class": "general_machinery",
        "equipment_class_label": "泛机械设备",
        "description": (
            "UCI 液压系统状态监测公开数据：实验液压试验台，由主工作回路和二次冷却过滤回路"
            "组成，循环 60 秒负载并采集压力、流量、温度、振动、电机功率与冷却/效率指标。"
            "属于泛机械设备样本，不冒充实验室台式仪器。"
        ),
        "coarse_file": f"coarse/{profile_id}.csv.gz",
        "coarse_sha256": digest,
        "channels": channels,
        "sampling": {
            "nominal_hz": None,
            "cycle_seconds": 60.0,
            "timestamp_kind": "none_per_cycle_summary",
            "window_time_policy": "row_order",
            "notes": (
                "每行对应一个原 60 秒负载循环；17 路原始传感器先在循环内计算均值/总体标准差"
                "（100 Hz、10 Hz、1 Hz 按各自全部采样点），得到 34 个粗通道；再按行序"
                "取 8 个连续循环为窗口。源数据无每行时间戳，timestamp 留空、未伪造。"
            ),
        },
        "source": source,
        "provenance_summary": (
            "UCI id=447 的 17 个原始传感器文件全部 2205 个循环，逐循环取均值和总体标准差"
            "形成粗通道；源数据含叠加的渐进部件退化等级，未据此构造二值标签，"
            "全部 label 留空并仅作无标签参考分布，异常注入采用合成特征扰动。"
        ),
        "runs": [
            {
                "run_id": run_id,
                "role": "reference",
                "source_file": "PS1..PS6, EPS1, FS1, FS2, TS1..TS4, VS1, CE, CP, SE (.txt, 2205 cycles each)",
                "rows": n_cycles,
                "label_counts": {"0": 0, "1": 0, "unknown": n_cycles},
            }
        ],
        "feature_config": {
            "window_size": 8,
            "stride": 4,
            "stats": ["mean", "std", "min", "max"],
            "max_missing_gap": 2,
            "scaler": "robust_median_mad",
        },
    }


def write_manifest(profiles: list[dict[str, Any]]) -> None:
    manifest = {
        "schema_version": 1,
        "generated_on": ACCESS_DATE,
        "description": (
            "预保存的粗数据快照与数据获取配置。运行时不联网，仅从本清单声明的 profile "
            "随机抽样并加工为模型可用的定长数值特征。"
        ),
        "coarse_format": {
            "encoding": "UTF-8 (gzip-compressed CSV)",
            "columns": [
                "source_run", "seq", "timestamp", "<channel_1>", "...", "<channel_n>", "label"
            ],
            "label_values": {"0": "正常（源标签）", "1": "异常（源标签）", "空白": "未标注/不可观测/不作二值判定"},
            "run_boundary": "source_run 变换即运行边界；窗口不跨 source_run。",
            "seq": "每个 source_run 内从 0 开始连续递增，表示源文件行序。",
            "timestamp": "仅用于追溯展示；空串表示源数据无时间戳。窗口按行序而非时间戳。",
        },
        "profiles": profiles,
    }
    path = DATASET_DIR / "manifest.json"
    temporary = path.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--refresh", action="store_true", help="redownload archives even if cached")
    args = parser.parse_args(argv)
    cache_dir = args.cache_dir or (
        Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LabMonitorData" / "dataset_cache"
    )
    cache_dir = cache_dir.resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    COARSE_DIR.mkdir(parents=True, exist_ok=True)
    LICENSE_DIR.mkdir(parents=True, exist_ok=True)
    print(f"cache: {cache_dir}", flush=True)
    sources = ensure_sources(cache_dir, refresh=args.refresh)
    profiles = [
        build_distillation(
            sources["01_Batch_Distillation_Plant_M-202210_Timeseries_Sensors.zip"],
            sources["00_Batch_Distillation_Plant_M-202210_Timeseries_Label_Anomaly_Metadata.zip"],
        ),
        build_skab(sources["skab"]),
        build_hydraulic(sources["uci"]),
    ]
    write_manifest(profiles)
    print("manifest and coarse snapshots rebuilt:", flush=True)
    for profile in profiles:
        print(f"  {profile['profile_id']}: {profile['coarse_sha256']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
