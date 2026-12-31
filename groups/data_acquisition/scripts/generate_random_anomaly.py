#!/usr/bin/env python
"""随机生成脚本：为“无标注”数据集随机生成一份异常数据候选。

有标注的数据集应当直接选取其已标注的异常窗口（引擎的 inject_anomaly 会
这样选）；本脚本只服务于没有标签可选的参考分布（例如液压试验台）。生成
结果是一条标准化特征空间中的合成异常样本，不是真实故障标注。

用法（在 groups/data_acquisition 下）：

    python -X utf8 scripts/generate_random_anomaly.py
    python -X utf8 scripts/generate_random_anomaly.py --profile general_hydraulic_test_rig --seed 7
    python -X utf8 scripts/generate_random_anomaly.py --output anomaly.json

不带参数时自动选择清单中第一个无标注 profile。脚本与 AcquisitionEngine
的 inject_anomaly 复用同一个 data_acquisition.random_anomaly.generate_random_anomaly
实现，因此命令行生成的样本与前端“立刻注入一条异常数据”在无标注配置上的
生成口径一致。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from data_acquisition import DatasetCatalog, generate_random_anomaly  # noqa: E402
from data_acquisition.random_anomaly import (  # noqa: E402
    DEFAULT_SYNTHETIC_SIGMA,
    RANDOM_GENERATED_ANOMALY_PROVENANCE,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="generate_random_anomaly",
        description="为无标注数据集随机生成一份异常数据（标准化特征向量，JSON 输出）",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="数据配置 profile_id；省略时自动选择第一个无标注配置（液压）",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="随机种子；省略时随机选取并在输出 JSON 中报告",
    )
    parser.add_argument(
        "--sigma",
        type=float,
        default=DEFAULT_SYNTHETIC_SIGMA,
        help=f"特征偏移强度（默认 {DEFAULT_SYNTHETIC_SIGMA}）",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=None,
        help="写入的 JSON 文件路径；省略时打印到标准输出",
    )
    parser.add_argument(
        "--allow-labeled",
        action="store_true",
        help="仅调试：即使 profile 有标注也强制随机生成（正常异常注入不会用于有标注配置）",
    )
    return parser


def _choose_profile(catalog: DatasetCatalog, requested: str | None):
    if requested is not None:
        return catalog.get(requested)
    for profile in catalog.list_profiles():
        prepared = catalog.prepare(profile.profile_id)
        if not prepared.has_annotations:
            return profile
    raise SystemExit("清单中没有无标注数据集；请用 --profile 指定，或直接选取已标注异常窗口")


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    catalog = DatasetCatalog()
    profile = _choose_profile(catalog, args.profile)
    prepared = catalog.prepare(profile.profile_id)
    if prepared.has_annotations and not args.allow_labeled:
        raise SystemExit(
            f"profile {profile.profile_id!r} 带有标注，应按需求选取一条已标注异常窗口，"
            "而不是随机生成；如仅调试可显式加 --allow-labeled"
        )
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2**63)
    rng = random.Random(seed)
    sample = generate_random_anomaly(prepared, rng=rng, sigma=args.sigma)
    payload: dict[str, Any] = {
        "generator": "groups/data_acquisition/scripts/generate_random_anomaly.py",
        "provenance": RANDOM_GENERATED_ANOMALY_PROVENANCE,
        "profile_id": profile.profile_id,
        "signature": profile.signature,
        "pool": sample.pool,
        "source_label": sample.source_label,
        "feature_dim": sample.feature_dim,
        "source_run": sample.source_run,
        "window_start": sample.window_start,
        "window_end": sample.window_end,
        "timestamp": sample.timestamp,
        "sigma": args.sigma,
        "seed": seed,
        "has_annotations": prepared.has_annotations,
        "features": list(sample.features),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.expanduser().resolve().write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
