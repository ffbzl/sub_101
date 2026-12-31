"""模型层核心实现：设备-模型表、训练、转正、再适应、回退和成果持久化。"""

from __future__ import annotations

import hashlib
import json
import math
import numbers
import os
import re
import tempfile
import threading
import uuid
import warnings
import weakref
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.utils.validation import check_is_fitted

from .config import (
    DEFAULT_DATASET_CAPACITY,
    ModelConfig,
    validate_contamination,
)
from .entities import (
    ActivationResult,
    ArtifactInfo,
    FeedbackType,
    FineTuneResult,
    ModelInfo,
    ModelStatus,
    PredictionBatch,
    PredictionRecord,
    TrainingAccepted,
    TrainingAnomalyResult,
)
from .errors import (
    ArtifactLoadError,
    FeedbackRequestError,
    FeedbackStoreError,
    IncompatibleDependencyError,
    InsufficientTrainingDataError,
    InvalidConfigError,
    InvalidContaminationError,
    InvalidFeedbackTypeError,
    InvalidFeatureError,
    InvalidSignatureError,
    InvalidVersionError,
    ModelAlreadyActiveError,
    ModelFitError,
    ModelManagerAlreadyOpenError,
    ModelManagerClosedError,
    ModelNotFoundError,
    ModelNotActiveError,
    ModelNotTrainingError,
    NoArtifactsError,
    RegistryError,
    StorageError,
    UnknownSampleError,
)

REQUIRED_SKLEARN_VERSION = "1.9.1"
AUTO_PROMOTE_AFTER_SECONDS = 24 * 60 * 60
DEFAULT_FEEDBACK_CAPACITY = 512

_REGISTRY_SCHEMA_VERSION = 4
_ARTIFACT_FORMAT_VERSION = 4
_DATASET_FORMAT_VERSION = 1
_SUPPORTED_REGISTRY_SCHEMA_VERSIONS = frozenset(
    {1, 2, 3, _REGISTRY_SCHEMA_VERSION}
)
_SUPPORTED_ARTIFACT_FORMAT_VERSIONS = frozenset(
    {1, 2, 3, _ARTIFACT_FORMAT_VERSION}
)
_FEEDBACK_STORE_FORMAT_VERSION = 1
_ARTIFACT_FILE_PATTERN = re.compile(r"^v([1-9][0-9]*)\.joblib$")

_FIT_MODE_PURE_NORMAL = "pure_normal"
_FIT_MODE_CONTAINS_ANOMALIES = "contains_anomalies"
_FIT_MODES = frozenset({_FIT_MODE_PURE_NORMAL, _FIT_MODE_CONTAINS_ANOMALIES})

# 进程级路径占用表：避免同进程内两个实例各自持有旧快照并相互覆盖 registry。
# 仅防同进程；跨进程唯一写者仍由部署层保证。弱引用使实例在释放/GC 后自动释放路径。
_PATH_OWNERS_LOCK = threading.RLock()
_PATH_OWNERS: weakref.WeakValueDictionary[str, ModelManager] = (
    weakref.WeakValueDictionary()
)


def _utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _utc_now() -> str:
    return _iso_utc(_utc_now_dt())


def _parse_iso_utc(value: Any, *, label: str = "时间戳") -> datetime:
    if not isinstance(value, str) or not value:
        raise RegistryError(f"{label} 非法：{value!r}。")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise RegistryError(f"{label} 无法解析：{value!r}。") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RegistryError(f"{label} 必须是带时区的 ISO-8601 时间：{value!r}。")
    return parsed.astimezone(timezone.utc)


def _sample_fingerprint(signature: str) -> str:
    return hashlib.sha256(signature.encode("utf-8")).hexdigest()[:16]


def _training_sample_id(signature: str, index: int) -> str:
    return f"train:{_sample_fingerprint(signature)}:{index}"


def _training_index_from_sample_id(signature: str, sample_id: str) -> int | None:
    prefix = f"train:{_sample_fingerprint(signature)}:"
    if not sample_id.startswith(prefix):
        return None
    suffix = sample_id[len(prefix) :]
    if not suffix or not suffix.isascii() or not suffix.isdigit():
        return None
    normalized = suffix.lstrip("0") or "0"
    if len(normalized) > 18:
        return None
    return int(normalized)


def _coerce_feedback_type(value: Any) -> FeedbackType:
    """接受 FeedbackType、规范英文值及前端可能使用的两个中文标签。"""

    if isinstance(value, FeedbackType):
        return value
    if isinstance(value, str):
        normalized = value.strip()
        aliases = {
            "false_positive": FeedbackType.FALSE_POSITIVE,
            "false_negative": FeedbackType.FALSE_NEGATIVE,
            "正常值报错": FeedbackType.FALSE_POSITIVE,
            "异常漏报": FeedbackType.FALSE_NEGATIVE,
        }
        found = aliases.get(normalized)
        if found is not None:
            return found
    raise InvalidFeedbackTypeError(
        "feedback_type 必须是 'false_positive'/'正常值报错' 或 "
        "'false_negative'/'异常漏报'。"
    )


def _validate_signature(signature: Any) -> str:
    if not isinstance(signature, str) or not signature.strip():
        raise InvalidSignatureError("设备签名必须是非空字符串。")
    try:
        signature.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InvalidSignatureError("设备签名不是合法的 UTF-8 字符串。") from exc
    return signature


def _coerce_features(features: Any) -> np.ndarray:
    """把 1D 样本或 2D 样本矩阵规范成有限浮点数的二维 C 连续数组。"""

    try:
        raw = np.asarray(features)
    except (TypeError, ValueError) as exc:
        raise InvalidFeatureError(f"特征数据无法转换为数值矩阵：{exc}") from exc

    if raw.dtype.kind not in ("i", "u", "f"):
        raise InvalidFeatureError(
            "特征数据必须是实数数值（整数或浮点数），不能是布尔、复数、字符串或对象。"
        )
    if raw.ndim == 1:
        matrix = raw.reshape(1, -1)
    elif raw.ndim == 2:
        matrix = raw
    else:
        raise InvalidFeatureError(
            f"特征数据必须是一维样本向量或二维样本矩阵，实际维度为 {raw.ndim}。"
        )
    if matrix.shape[0] == 0 or matrix.shape[1] == 0:
        raise InvalidFeatureError("特征矩阵不能为空（样本数和特征数都必须大于 0）。")
    try:
        result = matrix.astype(np.float64, copy=True, order="C")
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidFeatureError(f"特征数据无法转换为 float64：{exc}") from exc
    if not np.isfinite(result).all():
        raise InvalidFeatureError("特征数据不能包含 NaN、正无穷或负无穷。")
    return result


def _is_positive_int(value: Any) -> bool:
    return (
        isinstance(value, numbers.Integral)
        and not isinstance(value, bool)
        and int(value) >= 1
    )


def _select_existing_version(available: tuple[int, ...], target: int) -> int:
    """优先选不高于目标的最近版本；没有更低版本时选最近的更高版本。"""

    if not available:
        raise ValueError("available 不能为空")
    at_or_below = [version for version in available if version <= target]
    if at_or_below:
        return max(at_or_below)
    return min(available)


def _atomic_write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    fd, temp_name = tempfile.mkstemp(
        dir=os.fspath(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _atomic_write_joblib(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=os.fspath(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    os.close(fd)
    try:
        joblib.dump(payload, temp_name, compress=3)
        with open(temp_name, "rb+") as handle:
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _atomic_write_npy(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=os.fspath(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            np.save(handle, array, allow_pickle=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _atomic_write_npz(path: Path, arrays: Mapping[str, np.ndarray]) -> None:
    """把若干数组写入单个 npz（无压缩、不可 pickle），先写临时文件再替换。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=os.fspath(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            np.savez(handle, **arrays)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


@dataclass(slots=True)
class _RegistryEntry:
    signature: str
    status: ModelStatus
    feature_dim: int | None
    next_version: int
    active_version: int | None
    config: ModelConfig
    training_samples: int
    training_base_index: int
    dataset_has_anomalies: bool
    auto_promote_at: str
    committed_versions: list[int]
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "status": self.status.value,
            "feature_dim": self.feature_dim,
            "next_version": self.next_version,
            "active_version": self.active_version,
            "config": self.config.to_dict(),
            "training_samples": self.training_samples,
            "training_base_index": self.training_base_index,
            "dataset_has_anomalies": self.dataset_has_anomalies,
            "auto_promote_at": self.auto_promote_at,
            "committed_versions": list(self.committed_versions),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> _RegistryEntry:
        if not isinstance(raw, dict):
            raise RegistryError("设备-模型表中的每一项都必须是对象。")
        required = {
            "signature",
            "status",
            "feature_dim",
            "next_version",
            "active_version",
            "config",
            "training_samples",
            "committed_versions",
            "created_at",
            "updated_at",
        }
        missing = required.difference(raw)
        if missing:
            raise RegistryError(f"设备-模型表项缺少字段：{sorted(missing)!r}。")

        try:
            signature = _validate_signature(raw["signature"])
        except InvalidSignatureError as exc:
            raise RegistryError(f"设备-模型表中存在非法签名：{exc}") from exc
        try:
            status = ModelStatus(raw["status"])
        except (TypeError, ValueError) as exc:
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的状态非法：{raw['status']!r}。"
            ) from exc

        feature_dim = raw["feature_dim"]
        if feature_dim is not None and not _is_positive_int(feature_dim):
            raise RegistryError(f"设备-模型表项 {signature!r} 的 feature_dim 非法。")
        next_version = raw["next_version"]
        if not _is_positive_int(next_version):
            raise RegistryError(f"设备-模型表项 {signature!r} 的 next_version 非法。")
        active_version = raw["active_version"]
        if active_version is not None and not _is_positive_int(active_version):
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的 active_version 非法。"
            )
        training_samples = raw["training_samples"]
        if (
            isinstance(training_samples, bool)
            or not isinstance(training_samples, int)
            or training_samples < 0
        ):
            raise RegistryError(f"设备-模型表项 {signature!r} 的 training_samples 非法。")
        raw_training_base = raw.get("training_base_index", 0)
        if (
            isinstance(raw_training_base, bool)
            or not isinstance(raw_training_base, int)
            or raw_training_base < 0
        ):
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的 training_base_index 非法。"
            )
        training_base_index = int(raw_training_base)
        raw_committed = raw["committed_versions"]
        if not isinstance(raw_committed, list) or any(
            not _is_positive_int(item) for item in raw_committed
        ):
            raise RegistryError(f"设备-模型表项 {signature!r} 的 committed_versions 非法。")
        committed_versions = [int(item) for item in raw_committed]
        if committed_versions != sorted(set(committed_versions)):
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的 committed_versions 必须严格递增且不重复。"
            )
        if int(next_version) <= max(committed_versions, default=0):
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的 next_version 未大于已提交版本号。"
            )
        # schema 1/2 可能带有逐样本训练异常下标。新语义不保存具体异常样本：
        # 旧数据只在载入时折算成模型级“训练期已报告异常”标记，之后写回 schema 3。
        raw_anomaly_indices = raw.get("training_anomaly_indices", [])
        if not isinstance(raw_anomaly_indices, list) or any(
            isinstance(item, bool)
            or not isinstance(item, int)
            or item < 0
            for item in raw_anomaly_indices
        ):
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的 training_anomaly_indices 非法。"
            )
        dataset_has_anomalies = raw.get("dataset_has_anomalies", False)
        if not isinstance(dataset_has_anomalies, bool):
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的 dataset_has_anomalies 非布尔值。"
            )
        if raw_anomaly_indices:
            dataset_has_anomalies = True
        if status is ModelStatus.ACTIVE:
            if active_version is None or feature_dim is None:
                raise RegistryError(
                    f"已激活模型 {signature!r} 必须同时具有 feature_dim 和 active_version。"
                )
            if not committed_versions or int(active_version) not in committed_versions:
                raise RegistryError(
                    f"已激活模型 {signature!r} 的 active_version 不在已提交成果列表中。"
                )
            if training_samples != 0:
                raise RegistryError(f"已激活模型 {signature!r} 的 training_samples 应为 0。")
            if training_base_index != 0:
                raise RegistryError(
                    f"已激活模型 {signature!r} 的 training_base_index 应为 0。"
                )
        elif active_version is not None:
            raise RegistryError(f"训练中模型 {signature!r} 不应具有 active_version。")
        elif committed_versions:
            raise RegistryError(f"训练中模型 {signature!r} 不应具有已提交成果。")
        try:
            config = ModelConfig.from_dict(raw["config"])
        except InvalidConfigError as exc:
            raise RegistryError(
                f"设备-模型表项 {signature!r} 的配置非法：{exc}"
            ) from exc

        created_at = raw["created_at"]
        updated_at = raw["updated_at"]
        if not (
            isinstance(created_at, str)
            and created_at
            and isinstance(updated_at, str)
            and updated_at
        ):
            raise RegistryError(f"设备-模型表项 {signature!r} 的时间戳非法。")
        created_dt = _parse_iso_utc(created_at, label="created_at")
        _parse_iso_utc(updated_at, label="updated_at")
        raw_auto_promote_at = raw.get("auto_promote_at")
        if raw_auto_promote_at is None:
            auto_promote_at = _iso_utc(
                created_dt + timedelta(seconds=AUTO_PROMOTE_AFTER_SECONDS)
            )
        else:
            auto_promote_at = _iso_utc(
                _parse_iso_utc(raw_auto_promote_at, label="auto_promote_at")
            )

        return cls(
            signature=signature,
            status=status,
            feature_dim=None if feature_dim is None else int(feature_dim),
            next_version=int(next_version),
            active_version=None if active_version is None else int(active_version),
            config=config,
            training_samples=int(training_samples),
            training_base_index=training_base_index,
            dataset_has_anomalies=dataset_has_anomalies,
            auto_promote_at=auto_promote_at,
            committed_versions=committed_versions,
            created_at=created_at,
            updated_at=updated_at,
        )


@dataclass(slots=True)
class _FeedbackStore:
    """某个模型的近期预测样本查找表（用于 sample_id 反馈定位）。"""

    generation: str
    next_seq: int
    records: dict[str, dict[str, Any]]


@dataclass(slots=True)
class _DatasetState:
    """激活模型的滑动训练数据集：样本矩阵、首行全局序号、对应成果版本。"""

    samples: np.ndarray
    base_index: int
    artifact_version: int = 0

    @property
    def sample_count(self) -> int:
        return int(self.samples.shape[0])

    @property
    def next_index(self) -> int:
        return int(self.base_index) + self.sample_count


class _DatasetVersionReset(Exception):
    """训练集文件对应旧激活版本，但启动时已按规则切换到另一成果。"""


def _check_sklearn_version() -> None:
    if sklearn.__version__ != REQUIRED_SKLEARN_VERSION:
        raise IncompatibleDependencyError(
            "模型层要求 scikit-learn "
            f"{REQUIRED_SKLEARN_VERSION}，当前环境为 {sklearn.__version__}。"
        )


def _model_scores(model: IsolationForest, features: np.ndarray) -> np.ndarray:
    """返回越大越异常的原始异常分数。"""

    try:
        raw = model.score_samples(features)
    except Exception as exc:
        raise ModelFitError(f"孤立森林计算异常分数失败：{exc}") from exc
    scores = -np.asarray(raw, dtype=np.float64)
    if scores.shape != (features.shape[0],) or not np.isfinite(scores).all():
        raise ModelFitError("孤立森林返回了非法或非有限的异常分数。")
    return scores


def _calculate_threshold(
    model: IsolationForest,
    history: np.ndarray,
    contamination: float,
    *,
    fit_mode: str,
    feedback_events: Sequence[Mapping[str, Any]] = (),
) -> float:
    """按拟合假设计算阈值，再顺序重放显式预测反馈约束。

    - ``pure_normal``：训练例视为纯正常值，阈值必须严格高于全部训练样本
      的分数（``nextafter(max(scores), +inf)``），因此训练样本全部判常；
    - ``contains_anomalies``：训练例中已知存在异常值，按配置的污染率取历史
      分数的高分位作为基线，允许约 ``contamination`` 比例的训练样本判异。
    """

    if fit_mode not in _FIT_MODES:
        raise ModelFitError(f"未知的拟合假设：{fit_mode!r}。")
    scores = _model_scores(model, history)
    if fit_mode == _FIT_MODE_PURE_NORMAL:
        threshold = float(np.nextafter(np.max(scores), np.inf))
    else:
        threshold = float(np.quantile(scores, 1.0 - contamination, method="linear"))
    for event in feedback_events:
        feedback_type = _coerce_feedback_type(event["feedback_type"])
        score = float(event["anomaly_score"])
        if not math.isfinite(score):
            raise ModelFitError("反馈记录中的异常分数不是有限数值。")
        if feedback_type is FeedbackType.FALSE_NEGATIVE:
            # 漏报样本必须翻转为异常：threshold <= score。
            threshold = min(threshold, score)
        else:
            # 正常值报错样本必须翻转为正常：threshold > score。
            threshold = max(threshold, float(np.nextafter(score, np.inf)))
    if not math.isfinite(threshold):
        raise ModelFitError("根据历史分数计算出的阈值不是有限数值。")
    return threshold


def _make_artifact_payload(
    *,
    signature: str,
    version: int,
    created_at: str,
    model: IsolationForest,
    history: np.ndarray,
    threshold: float,
    contamination: float,
    fit_mode: str,
    feedback_events: Sequence[Mapping[str, Any]] = (),
    promotion_mode: str = "manual",
    history_base_index: int = 0,
) -> dict[str, Any]:
    if fit_mode not in _FIT_MODES:
        raise ModelFitError(f"未知的拟合假设：{fit_mode!r}。")
    # format 3 不再保存逐样本异常标签；保留全 false 掩码字段仅为兼容旧读取方。
    anomaly_mask = np.zeros(history.shape[0], dtype=bool)
    normalized_events = [dict(event) for event in feedback_events]
    return {
        "format_version": _ARTIFACT_FORMAT_VERSION,
        "signature": signature,
        "version": version,
        "artifact_id": f"{signature}_v{version}",
        "created_at": created_at,
        "sklearn_version": REQUIRED_SKLEARN_VERSION,
        "feature_dim": int(history.shape[1]),
        "training_samples": int(history.shape[0]),
        "threshold": float(threshold),
        "contamination": float(contamination),
        "model": model,
        "history": np.array(history, dtype=np.float64, copy=True, order="C"),
        "history_base_index": int(history_base_index),
        "history_anomaly_mask": np.array(anomaly_mask, dtype=bool, copy=True),
        "feedback_events": normalized_events,
        "promotion_mode": promotion_mode,
        "fit_mode": fit_mode,
    }


def _fit_isolation_forest(
    history: np.ndarray,
    *,
    config: ModelConfig,
    fit_mode: str,
    contamination: float,
) -> IsolationForest:
    """按拟合假设重新训练一棵孤立森林。"""

    if fit_mode not in _FIT_MODES:
        raise ModelFitError(f"未知的拟合假设：{fit_mode!r}。")
    model = IsolationForest(
        n_estimators=config.n_estimators,
        contamination=(
            contamination
            if fit_mode == _FIT_MODE_CONTAINS_ANOMALIES
            else "auto"
        ),
        random_state=config.random_state,
    )
    try:
        model.fit(history)
    except Exception as exc:
        raise ModelFitError(f"孤立森林拟合失败：{exc}") from exc
    return model


class ModelManager:
    """设备-模型表的唯一入口。

    同一个 ``storage_dir`` 在同一进程内同时只能有一个存活的 ``ModelManager``
    实例；重复创建会抛 ``ModelManagerAlreadyOpenError``。用 ``close()`` 显式释放
    实例后才能在同一进程重新打开该路径。类内部使用可重入锁保护线程安全；
    本版本不提供跨进程文件锁，因此也不要让多个进程同时写同一个目录。
    """

    def __init__(
        self,
        storage_dir: str | os.PathLike[str],
        *,
        config: ModelConfig | None = None,
        clock: Callable[[], datetime] | None = None,
        feedback_capacity: int = DEFAULT_FEEDBACK_CAPACITY,
    ) -> None:
        _check_sklearn_version()
        if config is None:
            config = ModelConfig()
        elif not isinstance(config, ModelConfig):
            raise TypeError("config 必须是 ModelConfig 或 None。")
        if clock is not None and not callable(clock):
            raise TypeError("clock 必须是返回带时区 datetime 的可调用对象或 None。")
        if (
            isinstance(feedback_capacity, bool)
            or not isinstance(feedback_capacity, int)
            or feedback_capacity < 1
        ):
            raise ValueError("feedback_capacity 必须是大于 0 的整数。")
        self._clock = clock or _utc_now_dt
        self._feedback_capacity = int(feedback_capacity)

        self._root = Path(storage_dir).expanduser().resolve()
        self._owner_key = os.path.normcase(str(self._root))
        self._closed = False
        with _PATH_OWNERS_LOCK:
            existing = _PATH_OWNERS.get(self._owner_key)
            if existing is not None:
                raise ModelManagerAlreadyOpenError(
                    f"同一进程已有 ModelManager 正在使用该目录：{self._root}。"
                    "请复用现有实例，或先对旧实例调用 close() 再重新打开。"
                )
            if self._root.exists() and not self._root.is_dir():
                raise StorageError(f"存储路径不是目录：{self._root}")
            try:
                self._root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StorageError(f"无法创建模型存储目录 {self._root}：{exc}") from exc

            self._default_config = config
            self._registry_path = self._root / "registry.json"
            self._artifacts_root = self._root / "artifacts"
            self._training_root = self._root / "training"
            self._datasets_root = self._root / "datasets"

            self._lock = threading.RLock()
            self._entries: dict[str, _RegistryEntry] = {}
            self._runtime: dict[str, dict[str, Any]] = {}
            self._training: dict[str, np.ndarray] = {}
            self._datasets: dict[str, _DatasetState] = {}
            self._feedback_stores: dict[str, _FeedbackStore] = {}

            with self._lock:
                registry_existed = self._registry_path.exists()
                self._load_registry()
                self._load_training_buffers()
                self._load_active_models()
                if not registry_existed:
                    self._write_registry()
                self._auto_promote_due_locked()
            _PATH_OWNERS[self._owner_key] = self

    # ------------------------------------------------------------------
    # 公共属性与查询接口
    # ------------------------------------------------------------------
    @property
    def storage_dir(self) -> Path:
        return self._root

    def _now_dt(self) -> datetime:
        value = self._clock()
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError("clock 必须返回带时区的 datetime。")
        return value.astimezone(timezone.utc)

    def _now_iso(self) -> str:
        return _iso_utc(self._now_dt())

    def close(self) -> None:
        """释放当前进程对该 ``storage_dir`` 的占用；可重复调用。

        关闭后的实例不能再调用任何读写/查询业务方法（抛
        ``ModelManagerClosedError``）。关闭与正在进行的操作互斥。
        """

        with _PATH_OWNERS_LOCK:
            with self._lock:
                if self._closed:
                    return
                self._closed = True
                if _PATH_OWNERS.get(self._owner_key) is self:
                    del _PATH_OWNERS[self._owner_key]

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise ModelManagerClosedError(
                "该 ModelManager 已关闭；请重新创建并复用新的实例。"
            )

    def process(
        self, signature: str, features: Any
    ) -> TrainingAccepted | PredictionBatch:
        """统一运行入口：新签名/训练中 -> 收训练数据；已激活 -> 返回预测。

        该方法不会在训练中模型上产生预测结果，也不会把已激活模型的预测样本追加
        到校准历史中。
        """

        _validate_signature(signature)
        matrix = _coerce_features(features)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._entries.get(signature)
            if entry is None or entry.status is ModelStatus.TRAINING:
                return self._observe_locked(signature, matrix)
            payload = self._runtime_payload_locked(signature, entry)
            return self._predict_payload(payload, matrix)

    def observe(self, signature: str, features: Any) -> TrainingAccepted:
        """显式向训练中的模型追加样本；未登记的签名会被自动登记为训练中。"""

        _validate_signature(signature)
        matrix = _coerce_features(features)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._entries.get(signature)
            if entry is not None and entry.status is not ModelStatus.TRAINING:
                raise ModelNotTrainingError(
                    f"模型 {signature!r} 已转正，不能再接收训练数据。"
                )
            return self._observe_locked(signature, matrix)

    def predict(self, signature: str, features: Any) -> PredictionBatch:
        """对已激活模型做纯预测；不会登记新签名。"""

        _validate_signature(signature)
        matrix = _coerce_features(features)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._require_entry_locked(signature)
            if entry.status is not ModelStatus.ACTIVE:
                raise ModelNotActiveError(
                    f"模型 {signature!r} 当前处于训练期，不参与对外预测；"
                    "请先调用 promote() 转正。"
                )
            payload = self._runtime_payload_locked(signature, entry)
            return self._predict_payload(payload, matrix)

    def get_model(self, signature: str) -> ModelInfo:
        _validate_signature(signature)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            return self._model_info_locked(self._require_entry_locked(signature))

    def list_models(
        self, *, status: ModelStatus | str | None = None
    ) -> tuple[ModelInfo, ...]:
        """列出设备-模型表；可按 training / active 过滤。"""

        wanted: ModelStatus | None
        if status is None or isinstance(status, ModelStatus):
            wanted = status
        else:
            try:
                wanted = ModelStatus(status)
            except ValueError as exc:
                raise ValueError("status 必须是 'training'、'active' 或 None。") from exc
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked()
            entries = [
                entry
                for entry in self._entries.values()
                if wanted is None or entry.status is wanted
            ]
            entries.sort(key=lambda item: item.signature)
            return tuple(self._model_info_locked(entry) for entry in entries)

    def list_training_models(self) -> tuple[ModelInfo, ...]:
        """列出所有训练中模型。

        本接口不在模型层做角色鉴权；上层仅应向系统管理员/实验室管理员开放。
        """

        return self.list_models(status=ModelStatus.TRAINING)

    def list_artifacts(self, signature: str) -> tuple[ArtifactInfo, ...]:
        """列出指定模型当前实际存在的训练成果（忽略已被删除的版本）。"""

        _validate_signature(signature)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            self._require_entry_locked(signature)
            versions = self._available_versions(signature)
            infos: list[ArtifactInfo] = []
            for version in versions:
                payload = self._load_artifact(signature, version)
                infos.append(
                    ArtifactInfo(
                        signature=signature,
                        version=version,
                        artifact_id=str(payload["artifact_id"]),
                        threshold=float(payload["threshold"]),
                        contamination=float(payload["contamination"]),
                        feature_dim=int(payload["feature_dim"]),
                        training_samples=int(payload["training_samples"]),
                        created_at=str(payload["created_at"]),
                        path=str(self._artifact_path(signature, version)),
                        training_anomaly_count=0,
                        feedback_count=len(payload["feedback_events"]),
                        promotion_mode=str(payload["promotion_mode"]),
                        fit_mode=str(payload["fit_mode"]),
                        history_base_index=int(
                            payload.get("history_base_index", 0)
                        ),
                    )
                )
            return tuple(infos)

    # ------------------------------------------------------------------
    # 生命周期接口
    # ------------------------------------------------------------------
    def promote(self, signature: str) -> ActivationResult:
        """将训练中模型转正：拟合一次孤立森林、计算阈值并保存首份成果。

        到期未转正模型会先在同一次调用中按 24 小时规则自动转正；
        因此到期后首次显式 promote 可能得到 ModelAlreadyActiveError。
        """

        _validate_signature(signature)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            return self._promote_locked(signature, promotion_mode="manual")

    def _promote_locked(self, signature: str, *, promotion_mode: str) -> ActivationResult:
        with self._lock:
            entry = self._require_entry_locked(signature)
            if entry.status is ModelStatus.ACTIVE:
                raise ModelAlreadyActiveError(f"模型 {signature!r} 已经转正。")
            history = self._training.get(signature)
            if history is None or history.shape[0] == 0:
                raise InsufficientTrainingDataError(
                    f"模型 {signature!r} 尚未积累任何训练样本，不能转正。"
                )
            if entry.feature_dim is None or history.shape[1] != entry.feature_dim:
                raise RegistryError(f"模型 {signature!r} 的训练数据维度与登记信息不一致。")

            config = entry.config
            # 管理员手动报告过训练期设备异常 -> 训练例中有异常值；否则训练例
            # 视为纯正常值。两者只改变拟合/阈值所依据的假设，不标记任何具体样本。
            fit_mode = (
                _FIT_MODE_CONTAINS_ANOMALIES
                if entry.dataset_has_anomalies
                else _FIT_MODE_PURE_NORMAL
            )
            history_base_index = int(entry.training_base_index)
            model = _fit_isolation_forest(
                history,
                config=config,
                fit_mode=fit_mode,
                contamination=config.contamination,
            )

            threshold = _calculate_threshold(
                model,
                history,
                config.contamination,
                fit_mode=fit_mode,
            )
            version = self._allocate_version(signature, entry)
            created_at = self._now_iso()
            payload = _make_artifact_payload(
                signature=signature,
                version=version,
                created_at=created_at,
                model=model,
                history=history,
                threshold=threshold,
                contamination=config.contamination,
                fit_mode=fit_mode,
                promotion_mode=promotion_mode,
                history_base_index=history_base_index,
            )
            artifact_path = self._artifact_path(signature, version)
            dataset_state = _DatasetState(
                samples=np.array(history, dtype=np.float64, copy=True, order="C"),
                base_index=history_base_index,
                artifact_version=version,
            )
            try:
                _atomic_write_joblib(artifact_path, payload)
            except OSError as exc:
                raise StorageError(f"保存训练成果失败：{exc}") from exc
            try:
                self._write_dataset_locked(signature, dataset_state)
            except OSError as exc:
                try:
                    artifact_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise StorageError(f"保存滑动训练数据集失败：{exc}") from exc

            old_state = (
                entry.status,
                entry.active_version,
                entry.next_version,
                entry.updated_at,
                entry.training_samples,
                entry.training_base_index,
                list(entry.committed_versions),
            )
            entry.status = ModelStatus.ACTIVE
            entry.active_version = version
            entry.next_version = version + 1
            entry.updated_at = created_at
            entry.training_samples = 0
            entry.training_base_index = 0
            entry.committed_versions.append(version)
            try:
                self._write_registry()
            except Exception:
                (
                    entry.status,
                    entry.active_version,
                    entry.next_version,
                    entry.updated_at,
                    entry.training_samples,
                    entry.training_base_index,
                    old_committed_versions,
                ) = old_state
                entry.committed_versions[:] = old_committed_versions
                try:
                    artifact_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    warnings.warn(
                        f"提交 {payload['artifact_id']} 失败，且未能清理未提交文件 "
                        f"{artifact_path}（{cleanup_error}）。该文件不在 "
                        "committed_versions 中，不会参与列表、加载、回退或版本分配。",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                try:
                    self._dataset_path(signature).unlink(missing_ok=True)
                except OSError:
                    pass
                raise

            self._runtime[signature] = payload
            self._datasets[signature] = dataset_state
            self._training.pop(signature, None)
            try:
                self._training_path(signature, history_base_index).unlink(
                    missing_ok=True
                )
            except OSError:
                pass

            return ActivationResult(
                signature=signature,
                version=version,
                previous_version=None,
                requested_version=None,
                threshold=threshold,
                contamination=config.contamination,
                artifact_id=payload["artifact_id"],
                created_at=created_at,
            )

    def _auto_promote_due_locked(self, signature: str | None = None) -> None:
        """将已满 24 小时训练窗口的模型自动转正。

        调用方必须已持有实例锁。模型层没有后台线程，因此这是懒触发的：
        任一公开 API（包括前端轮询 list_models / get_model）调用时检查到期项。
        """

        now = self._now_dt()
        if signature is not None:
            entry = self._entries.get(signature)
            entries = [entry] if entry is not None else []
        else:
            entries = list(self._entries.values())
        for entry in entries:
            if entry is None or entry.status is not ModelStatus.TRAINING:
                continue
            if entry.training_samples <= 0:
                continue
            deadline = _parse_iso_utc(
                entry.auto_promote_at, label="auto_promote_at"
            )
            if now >= deadline:
                self._promote_locked(
                    entry.signature, promotion_mode="auto_24h"
                )

    def readapt(
        self, signature: str, *, contamination: float | None = None
    ) -> ActivationResult:
        """再适应：在最新的滑动训练数据集上重新训练并保存新版本。

        - 训练数据集由当前激活成果的历史快照与激活后每次 predict/process 收到的
          运行时输入组成；超过 ``dataset_capacity`` 后先进先出淘汰最旧样本；
        - 默认沿用当前激活成果的 ``fit_mode`` 与 contamination；
        - 传入 ``contamination`` 时使用并保存新值，并把拟合假设切到
          ``contains_anomalies``；
        - 重新拟合新的孤立森林，重算阈值，并重评/重放该成果的反馈约束；
        - 每次调用都会产生一个版本号递增的新成果，旧成果保持不变。
        """

        _validate_signature(signature)
        override: float | None = None
        if contamination is not None:
            override = validate_contamination(contamination)

        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._require_entry_locked(signature)
            if entry.status is not ModelStatus.ACTIVE:
                raise ModelNotActiveError(
                    f"模型 {signature!r} 尚未转正，不能再适应。"
                )
            payload = self._runtime_payload_locked(signature, entry)
            dataset = self._dataset_state_locked(signature, entry, payload)
            history: np.ndarray = dataset.samples
            new_contamination = (
                float(payload["contamination"]) if override is None else override
            )
            # 不传 contamination 时保持成果原有的拟合假设；显式给出污染率表示
            # 调用方要求按该预期异常比例做分位校准（含异常值假设）。
            fit_mode = (
                str(payload["fit_mode"])
                if override is None
                else _FIT_MODE_CONTAINS_ANOMALIES
            )
            model = _fit_isolation_forest(
                history,
                config=entry.config,
                fit_mode=fit_mode,
                contamination=new_contamination,
            )
            feedback_events = self._rescore_feedback_events_locked(
                signature, entry, payload, model
            )
            threshold = _calculate_threshold(
                model,
                history,
                new_contamination,
                fit_mode=fit_mode,
                feedback_events=feedback_events,
            )

            version = self._allocate_version(signature, entry)
            created_at = self._now_iso()
            new_payload = _make_artifact_payload(
                signature=signature,
                version=version,
                created_at=created_at,
                model=model,
                history=history,
                threshold=threshold,
                contamination=new_contamination,
                fit_mode=fit_mode,
                feedback_events=feedback_events,
                promotion_mode=(
                    "manual"
                    if payload["promotion_mode"] == "legacy"
                    else str(payload["promotion_mode"])
                ),
                history_base_index=dataset.base_index,
            )
            artifact_path = self._artifact_path(signature, version)
            try:
                _atomic_write_joblib(artifact_path, new_payload)
            except OSError as exc:
                raise StorageError(f"保存再适应成果失败：{exc}") from exc

            old_active = entry.active_version
            old_next = entry.next_version
            old_updated = entry.updated_at
            old_committed_versions = list(entry.committed_versions)
            entry.active_version = version
            entry.next_version = version + 1
            entry.updated_at = created_at
            entry.committed_versions.append(version)
            try:
                self._write_registry()
            except Exception:
                entry.active_version = old_active
                entry.next_version = old_next
                entry.updated_at = old_updated
                entry.committed_versions[:] = old_committed_versions
                try:
                    artifact_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    warnings.warn(
                        f"提交 {new_payload['artifact_id']} 失败，且未能清理未提交文件 "
                        f"{artifact_path}（{cleanup_error}）。该文件不在 "
                        "committed_versions 中，不会参与列表、加载、回退或版本分配。",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                raise

            self._runtime[signature] = new_payload
            dataset = self._datasets.get(signature)
            if dataset is not None:
                dataset.artifact_version = version
                try:
                    self._write_dataset_locked(signature, dataset)
                except OSError as exc:
                    warnings.warn(
                        f"再适应成果提交后同步训练数据集版本标记失败（{exc}）；"
                        "重启时会从当前成果快照重建等价的训练集。",
                        RuntimeWarning,
                        stacklevel=2,
                    )
            return ActivationResult(
                signature=signature,
                version=version,
                previous_version=old_active,
                requested_version=None,
                threshold=threshold,
                contamination=new_contamination,
                artifact_id=new_payload["artifact_id"],
                created_at=created_at,
            )

    def fallback(self, signature: str, version: int) -> ActivationResult:
        """手动切换到指定版本附近的现存成果。

        若指定版本已被删除：优先取不高于它的最近版本；若不存在更低版本，则取
        最近的更高版本。只有该模型没有任何现存成果时才抛 NoArtifactsError。
        """

        _validate_signature(signature)
        if not _is_positive_int(version):
            raise InvalidVersionError("version 必须是大于 0 的整数。")
        requested = int(version)

        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._require_entry_locked(signature)
            if entry.status is not ModelStatus.ACTIVE:
                raise ModelNotActiveError(
                    f"模型 {signature!r} 尚未转正，没有可回退的成果。"
                )
            available = self._available_versions(signature)
            if not available:
                raise NoArtifactsError(signature)
            resolved = _select_existing_version(available, requested)
            payload = self._load_artifact(signature, resolved)
            # 回退同时恢复该成果自己的训练集快照：之后 readapt 基于该版本的
            # 历史样本（加上回退后新收到的运行时输入）重新训练。
            dataset_state = _DatasetState(
                samples=np.array(
                    payload["history"], dtype=np.float64, copy=True, order="C"
                ),
                base_index=int(payload.get("history_base_index", 0)),
                artifact_version=resolved,
            )
            old_dataset = self._datasets.get(signature)
            try:
                self._write_dataset_locked(signature, dataset_state)
            except OSError as exc:
                raise StorageError(f"恢复回退版本训练数据集失败：{exc}") from exc

            previous = entry.active_version
            old_updated = entry.updated_at
            entry.active_version = resolved
            entry.updated_at = self._now_iso()
            try:
                self._write_registry()
            except Exception:
                entry.active_version = previous
                entry.updated_at = old_updated
                if old_dataset is not None:
                    try:
                        self._write_dataset_locked(signature, old_dataset)
                    except OSError:
                        pass
                else:
                    try:
                        self._dataset_path(signature).unlink(missing_ok=True)
                    except OSError:
                        pass
                raise
            self._runtime[signature] = payload
            self._datasets[signature] = dataset_state

            return ActivationResult(
                signature=signature,
                version=resolved,
                previous_version=previous,
                requested_version=requested,
                threshold=float(payload["threshold"]),
                contamination=float(payload["contamination"]),
                artifact_id=str(payload["artifact_id"]),
                created_at=str(payload["created_at"]),
            )

    # ------------------------------------------------------------------
    # 前端反馈 / 训练期手动异常声明
    # ------------------------------------------------------------------
    def declare_training_error(
        self,
        signature: str,
        *,
        sample_id: str | None = None,
        features: Any = None,
    ) -> TrainingAnomalyResult:
        """训练期手动报告设备异常：只设置模型级“训练例含异常值”假设。

        该接口不接收、不记录任何具体异常样本：不修改训练样本、不追加样本、
        不生成逐样本标签。报告后，转正拟合按“训练例中有异常值”处理（以
        配置的 contamination 作为预期异常比例）；未报告时按“训练例为纯
        正常值”处理。重复报告幂等，不暂停或重置 24 小时自动转正期限。

        兼容说明：``sample_id`` / ``features`` 参数仅为旧调用方保留，会被
        完全忽略，不再校验、不参与训练或打标。
        """

        _validate_signature(signature)
        _ = (sample_id, features)
        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._require_entry_locked(signature)
            if entry.status is not ModelStatus.TRAINING:
                raise ModelNotTrainingError(
                    f"模型 {signature!r} 不是训练中状态；若模型已激活，"
                    "请改用 fine_tune(feedback_type='false_negative', ...)。"
                )
            old_flag = entry.dataset_has_anomalies
            old_updated = entry.updated_at
            newly_reported = not old_flag
            entry.dataset_has_anomalies = True
            entry.updated_at = self._now_iso()
            try:
                self._write_registry()
            except Exception:
                entry.dataset_has_anomalies = old_flag
                entry.updated_at = old_updated
                raise
            return TrainingAnomalyResult(
                signature=signature,
                reported=True,
                newly_reported=newly_reported,
                total_samples=entry.training_samples,
                dataset_has_anomalies=True,
                fit_mode=_FIT_MODE_CONTAINS_ANOMALIES,
                auto_promote_at=entry.auto_promote_at,
            )

    def fine_tune(
        self,
        signature: str,
        feedback_type: FeedbackType | str,
        *,
        sample_id: str | None = None,
        features: Any = None,
    ) -> FineTuneResult:
        """前端反馈触发阈值微调（不重训森林），保存一个新版本并应用。

        - ``false_positive`` / ``正常值报错``：把阈值抬高到该样本分数之上，
          使这个已知正常样本判为正常；
        - ``false_negative`` / ``异常漏报``：把阈值降到该样本分数处，使这个
          已知异常样本判为异常；
        - 两类反馈按提交顺序叠加，冲突时**后提交的约束覆盖先前的冲突约束**；
        - 反馈样本用预测回执中的 ``sample_id`` 定位（也支持原始训练样本 ID），
          或直接传单条 ``features``；两者同时给出时必须一致；
        - 每次调用都会新增一份成果版本；旧版本保留，可用 fallback 回退。
        """

        _validate_signature(signature)
        normalized_type = _coerce_feedback_type(feedback_type)
        if sample_id is not None and (
            not isinstance(sample_id, str) or not sample_id.strip()
        ):
            raise FeedbackRequestError("sample_id 必须是非空字符串。")
        supplied_features: np.ndarray | None = None
        if features is not None:
            matrix = _coerce_features(features)
            if matrix.shape[0] != 1:
                raise FeedbackRequestError("fine_tune 一次只能反馈一条样本。")
            supplied_features = matrix[0]
        if sample_id is None and supplied_features is None:
            raise FeedbackRequestError("fine_tune 需要 sample_id 或 features 之一。")

        with self._lock:
            self._ensure_open_locked()
            self._auto_promote_due_locked(signature)
            entry = self._require_entry_locked(signature)
            if entry.status is not ModelStatus.ACTIVE:
                raise ModelNotActiveError(
                    f"模型 {signature!r} 尚未转正；训练期请用 "
                    "declare_training_error() 报告训练期设备异常。"
                )
            payload = self._runtime_payload_locked(signature, entry)
            expected_dim = int(payload["feature_dim"])
            if sample_id is not None:
                vector = self._lookup_sample_features_locked(
                    signature, entry, sample_id
                )
                if vector.shape != (expected_dim,):
                    raise UnknownSampleError(sample_id)
                if supplied_features is not None and (
                    supplied_features.shape != vector.shape
                    or not np.allclose(
                        vector, supplied_features, rtol=1e-9, atol=1e-12
                    )
                ):
                    raise FeedbackRequestError(
                        "features 与 sample_id 指向的样本不一致。"
                    )
            else:
                assert supplied_features is not None
                vector = supplied_features
                if vector.shape != (expected_dim,):
                    raise InvalidFeatureError(
                        f"模型要求特征维度 {expected_dim}，实际收到 {vector.shape[0]}。"
                    )

            model: IsolationForest = payload["model"]
            score = float(_model_scores(model, vector.reshape(1, -1))[0])
            old_threshold = float(payload["threshold"])
            events = [dict(event) for event in payload["feedback_events"]]
            reported_at = self._now_iso()
            events.append(
                {
                    "feedback_type": normalized_type.value,
                    "anomaly_score": score,
                    "sample_id": sample_id,
                    "reported_at": reported_at,
                    "features": np.array(
                        vector, dtype=np.float64, copy=True, order="C"
                    ),
                }
            )
            threshold = _calculate_threshold(
                model,
                payload["history"],
                float(payload["contamination"]),
                fit_mode=str(payload["fit_mode"]),
                feedback_events=events,
            )

            version = self._allocate_version(signature, entry)
            new_payload = _make_artifact_payload(
                signature=signature,
                version=version,
                created_at=reported_at,
                model=model,
                history=payload["history"],
                threshold=threshold,
                contamination=float(payload["contamination"]),
                fit_mode=str(payload["fit_mode"]),
                feedback_events=events,
                promotion_mode=(
                    "manual"
                    if payload["promotion_mode"] == "legacy"
                    else str(payload["promotion_mode"])
                ),
                history_base_index=int(payload.get("history_base_index", 0)),
            )
            artifact_path = self._artifact_path(signature, version)
            try:
                _atomic_write_joblib(artifact_path, new_payload)
            except OSError as exc:
                raise StorageError(f"保存反馈微调成果失败：{exc}") from exc

            old_active = entry.active_version
            old_next = entry.next_version
            old_updated = entry.updated_at
            old_committed_versions = list(entry.committed_versions)
            entry.active_version = version
            entry.next_version = version + 1
            entry.updated_at = reported_at
            entry.committed_versions.append(version)
            try:
                self._write_registry()
            except Exception:
                entry.active_version = old_active
                entry.next_version = old_next
                entry.updated_at = old_updated
                entry.committed_versions[:] = old_committed_versions
                try:
                    artifact_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    warnings.warn(
                        f"提交 {new_payload['artifact_id']} 失败，且未能清理未提交文件 "
                        f"{artifact_path}（{cleanup_error}）。该文件不在 "
                        "committed_versions 中，不会参与列表、加载、回退或版本分配。",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                raise

            self._runtime[signature] = new_payload
            dataset = self._datasets.get(signature)
            if dataset is not None:
                dataset.artifact_version = version
                try:
                    self._write_dataset_locked(signature, dataset)
                except OSError as exc:
                    warnings.warn(
                        f"反馈微调成果提交后同步训练数据集版本标记失败（{exc}）；"
                        "重启时会从当前成果快照重建训练集，尚未重训的运行期样本可能不恢复。",
                        RuntimeWarning,
                        stacklevel=2,
                    )
            return FineTuneResult(
                signature=signature,
                feedback_type=normalized_type,
                sample_id=sample_id,
                version=version,
                previous_version=old_active,
                old_threshold=old_threshold,
                new_threshold=threshold,
                anomaly_score=score,
                applied=threshold != old_threshold,
                feedback_count=len(events),
                dataset_has_anomalies=entry.dataset_has_anomalies,
                artifact_id=str(new_payload["artifact_id"]),
                created_at=reported_at,
            )

    # ------------------------------------------------------------------
    # 内部：注册表、训练缓冲区、成果加载
    # ------------------------------------------------------------------
    def _load_registry(self) -> None:
        if not self._registry_path.exists():
            return
        try:
            raw_text = self._registry_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise RegistryError(f"读取设备-模型表失败：{exc}") from exc
        try:
            document = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise RegistryError(f"设备-模型表不是合法 JSON：{exc}") from exc
        if not isinstance(document, dict) or document.get("schema_version") not in (
            _SUPPORTED_REGISTRY_SCHEMA_VERSIONS
        ):
            raise RegistryError("设备-模型表格式或 schema_version 不受支持。")
        raw_models = document.get("models")
        if not isinstance(raw_models, list):
            raise RegistryError("设备-模型表中的 models 必须是数组。")

        entries: dict[str, _RegistryEntry] = {}
        for raw_entry in raw_models:
            entry = _RegistryEntry.from_dict(raw_entry)
            if entry.signature in entries:
                raise RegistryError(f"设备-模型表中存在重复签名：{entry.signature!r}。")
            entries[entry.signature] = entry
        self._entries = entries

    def _write_registry(self) -> None:
        document = {
            "schema_version": _REGISTRY_SCHEMA_VERSION,
            "models": [entry.to_dict() for entry in self._entries.values()],
        }
        try:
            _atomic_write_json(self._registry_path, document)
        except OSError as exc:
            raise StorageError(f"保存设备-模型表失败：{exc}") from exc

    def _load_training_buffers(self) -> None:
        for signature, entry in self._entries.items():
            if entry.status is not ModelStatus.TRAINING:
                continue
            path = self._training_path(signature, entry.training_base_index)
            if not path.exists():
                if entry.training_samples != 0:
                    raise StorageError(
                        f"模型 {signature!r} 的训练缓冲区缺失，但注册表记录有 "
                        f"{entry.training_samples} 条已提交样本；拒绝静默丢失训练历史。"
                    )
                self._training[signature] = np.empty(
                    (0, entry.feature_dim or 0), dtype=np.float64
                )
                continue
            try:
                array = np.load(path, allow_pickle=False)
            except Exception as exc:
                raise StorageError(
                    f"读取模型 {signature!r} 的训练缓冲区失败：{exc}"
                ) from exc
            if not isinstance(array, np.ndarray) or array.ndim != 2:
                raise StorageError(f"模型 {signature!r} 的训练缓冲区格式非法。")
            if array.dtype.kind != "f":
                array = array.astype(np.float64)
            else:
                array = array.astype(np.float64, copy=False)
            if not np.isfinite(array).all():
                raise StorageError(f"模型 {signature!r} 的训练缓冲区包含非有限数值。")
            if array.shape[0] < entry.training_samples:
                raise StorageError(
                    f"模型 {signature!r} 的训练缓冲区只有 {array.shape[0]} 行，"
                    f"少于注册表中的已提交样本数 {entry.training_samples}。"
                )
            if array.shape[0] > entry.training_samples:
                # 上次 observe 在写缓冲区之后、提交注册表之前失败时，多出来的
                # 尾部没有提交标记，不属于已接收数据，必须丢弃。
                array = array[: entry.training_samples].copy()
            if entry.feature_dim is None:
                if array.shape[0] != 0 or array.shape[1] == 0:
                    raise StorageError(
                        f"模型 {signature!r} 的训练缓冲区与设备-模型表不一致。"
                    )
            elif array.shape[1] != entry.feature_dim:
                raise StorageError(
                    f"模型 {signature!r} 的训练缓冲区特征维度与登记信息不一致。"
                )
            self._training[signature] = np.array(
                array, dtype=np.float64, copy=True, order="C"
            )

    def _load_active_models(self) -> None:
        loaded: dict[str, dict[str, Any]] = {}
        resolved_versions: dict[str, int] = {}
        version_reset: dict[str, bool] = {}
        for signature, entry in self._entries.items():
            if entry.status is not ModelStatus.ACTIVE:
                continue
            available = self._available_versions(signature)
            if not available:
                raise NoArtifactsError(signature)
            target = entry.active_version
            if target is None:
                raise RegistryError(
                    f"已激活模型 {signature!r} 没有 active_version。"
                )
            resolved = _select_existing_version(available, target)
            payload = self._load_artifact(signature, resolved)
            if entry.feature_dim != payload["feature_dim"]:
                raise RegistryError(
                    f"模型 {signature!r} 的注册特征维度与现存成果不一致。"
                )
            loaded[signature] = payload
            resolved_versions[signature] = resolved
            version_reset[signature] = resolved != target

        changed = False
        for signature, payload in loaded.items():
            entry = self._entries[signature]
            resolved = resolved_versions[signature]
            if entry.active_version != resolved:
                entry.active_version = resolved
                entry.updated_at = self._now_iso()
                changed = True
            self._runtime[signature] = payload
            self._datasets[signature] = self._load_dataset_state_locked(
                signature,
                entry,
                payload,
                expected_version_reset=version_reset.get(signature, False),
            )
        if changed:
            self._write_registry()

    def _load_artifact(self, signature: str, version: int) -> dict[str, Any]:
        path = self._artifact_path(signature, version)
        if not path.is_file():
            raise ArtifactLoadError(path, "文件不存在。")
        try:
            payload = joblib.load(path)
        except Exception as exc:
            raise ArtifactLoadError(
                path, f"读取失败（{type(exc).__name__}: {exc}）。"
            ) from exc
        return _validate_artifact_payload(payload, signature, version, path)

    def _available_versions(self, signature: str) -> tuple[int, ...]:
        entry = self._entries.get(signature)
        if entry is None:
            return ()
        committed = set(entry.committed_versions)
        directory = self._artifact_dir(signature)
        try:
            children = list(directory.iterdir())
        except FileNotFoundError:
            return ()
        except OSError as exc:
            raise StorageError(f"扫描训练成果失败：{exc}") from exc
        versions: set[int] = set()
        for child in children:
            match = _ARTIFACT_FILE_PATTERN.fullmatch(child.name)
            if match is not None:
                version = int(match.group(1))
                if version in committed and child.is_file():
                    versions.add(version)
        return tuple(sorted(versions))

    def _artifact_dir(self, signature: str) -> Path:
        digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        return self._artifacts_root / digest

    def _artifact_path(self, signature: str, version: int) -> Path:
        return self._artifact_dir(signature) / f"v{version}.joblib"

    def _training_path(self, signature: str, base_index: int = 0) -> Path:
        digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        if int(base_index) == 0:
            return self._training_root / f"{digest}.npy"
        # 开始 FIFO 淘汰后首行偏移改变，换用带代号的文件名，避免在注册表
        # 提交前覆盖旧缓冲区；旧文件在提交成功后才清理。
        return self._training_root / f"{digest}.b{int(base_index)}.npy"

    def _dataset_path(self, signature: str) -> Path:
        digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        return self._datasets_root / f"{digest}.npz"

    def _write_dataset_locked(
        self, signature: str, state: _DatasetState
    ) -> None:
        samples = np.ascontiguousarray(state.samples, dtype=np.float64)
        _atomic_write_npz(
            self._dataset_path(signature),
            {
                "format_version": np.array(
                    _DATASET_FORMAT_VERSION, dtype=np.int64
                ),
                "samples": samples,
                "base_index": np.array(int(state.base_index), dtype=np.int64),
                "artifact_version": np.array(
                    int(state.artifact_version), dtype=np.int64
                ),
            },
        )

    def _load_dataset_state_locked(
        self,
        signature: str,
        entry: _RegistryEntry,
        payload: Mapping[str, Any],
        *,
        expected_version_reset: bool = False,
    ) -> _DatasetState:
        """恢复激活模型的滑动训练集；缺失/损坏时退回当前成果的历史快照。"""

        path = self._dataset_path(signature)
        state: _DatasetState | None = None
        if path.exists():
            try:
                with np.load(path, allow_pickle=False) as archive:
                    keys = set(archive.files)
                    if not {"format_version", "samples", "base_index"} <= keys:
                        raise ValueError("缺少字段")
                    version = np.asarray(archive["format_version"])
                    if version.shape != () or int(version) != _DATASET_FORMAT_VERSION:
                        raise ValueError("格式版本不受支持")
                    samples = np.asarray(archive["samples"])
                    base_value = np.asarray(archive["base_index"])
                    if "artifact_version" not in keys:
                        raise ValueError("缺少 artifact_version")
                    artifact_value = np.asarray(archive["artifact_version"])
                    if (
                        base_value.shape != ()
                        or base_value.dtype.kind not in ("i", "u")
                        or int(base_value) < 0
                    ):
                        raise ValueError("base_index 非法")
                    if (
                        artifact_value.shape != ()
                        or artifact_value.dtype.kind not in ("i", "u")
                        or int(artifact_value) < 1
                    ):
                        raise ValueError("artifact_version 非法")
                    if int(artifact_value) != int(payload["version"]):
                        if expected_version_reset:
                            raise _DatasetVersionReset()
                        raise ValueError(
                            "训练集对应的成果版本与当前激活版本不一致"
                        )
                    if (
                        samples.ndim != 2
                        or samples.dtype.kind not in ("i", "u", "f")
                        or samples.shape[0] == 0
                        or samples.shape[1] != int(payload["feature_dim"])
                        or not np.isfinite(
                            np.asarray(samples, dtype=np.float64)
                        ).all()
                    ):
                        raise ValueError("样本矩阵非法")
                    state = _DatasetState(
                        samples=np.array(
                            samples, dtype=np.float64, copy=True, order="C"
                        ),
                        base_index=int(base_value),
                        artifact_version=int(artifact_value),
                    )
            except _DatasetVersionReset:
                # 启动时当前成果被删、已按就近规则切换到另一版本：训练集
                # 应随之恢复为所选成果快照，无需告警。
                state = None
            except Exception as exc:
                warnings.warn(
                    f"读取滑动训练数据集 {path} 失败（{exc}），已回退为当前成果"
                    "保存的训练历史快照；运行期追加的样本未能恢复。",
                    RuntimeWarning,
                    stacklevel=3,
                )
                state = None
        if state is None:
            state = _DatasetState(
                samples=np.array(
                    payload["history"], dtype=np.float64, copy=True, order="C"
                ),
                base_index=int(payload.get("history_base_index", 0)),
                artifact_version=int(payload["version"]),
            )
        capacity = entry.config.dataset_capacity
        if state.sample_count > capacity:
            drop = state.sample_count - capacity
            state = _DatasetState(
                samples=np.ascontiguousarray(state.samples[drop:]),
                base_index=state.base_index + drop,
                artifact_version=state.artifact_version,
            )
            try:
                self._write_dataset_locked(signature, state)
            except OSError as exc:
                warnings.warn(
                    f"裁剪超容量滑动训练数据集失败（{exc}）；内存中已按容量限制。",
                    RuntimeWarning,
                    stacklevel=3,
                )
        return state

    def _dataset_state_locked(
        self,
        signature: str,
        entry: _RegistryEntry,
        payload: Mapping[str, Any],
    ) -> _DatasetState:
        state = self._datasets.get(signature)
        if state is None:
            state = self._load_dataset_state_locked(signature, entry, payload)
            self._datasets[signature] = state
        return state

    def _rescore_feedback_events_locked(
        self,
        signature: str,
        entry: _RegistryEntry,
        payload: Mapping[str, Any],
        model: IsolationForest,
    ) -> list[dict[str, Any]]:
        """重训后将可用样本的反馈事件按新森林重新评分。

        新格式的反馈事件自带特征快照；旧事件按 sample_id 从当前数据集或
        预测反馈查找表取回特征。都取不到时保留事件里原有的异常分数。
        """

        expected_dim = int(payload["feature_dim"])
        events: list[dict[str, Any]] = []
        for raw_event in payload["feedback_events"]:
            event = dict(raw_event)
            vector: np.ndarray | None = event.get("features")
            if vector is None:
                sample_id = event.get("sample_id")
                if isinstance(sample_id, str) and sample_id:
                    try:
                        vector = self._lookup_sample_features_locked(
                            signature, entry, sample_id
                        )
                    except (UnknownSampleError, FeedbackStoreError):
                        vector = None
            if vector is not None:
                array = np.asarray(vector, dtype=np.float64)
                if (
                    array.ndim == 1
                    and array.shape[0] == expected_dim
                    and np.isfinite(array).all()
                ):
                    event["features"] = np.array(
                        array, dtype=np.float64, copy=True, order="C"
                    )
                    event["anomaly_score"] = float(
                        _model_scores(model, array.reshape(1, -1))[0]
                    )
            events.append(event)
        return events

    def _feedback_path(self, signature: str) -> Path:
        digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        return self._root / "feedback" / f"{digest}.joblib"

    def _load_feedback_store_locked(self, signature: str) -> _FeedbackStore:
        store = self._feedback_stores.get(signature)
        if store is not None:
            return store
        path = self._feedback_path(signature)
        if not path.exists():
            store = _FeedbackStore(
                generation=uuid.uuid4().hex, next_seq=1, records={}
            )
            self._feedback_stores[signature] = store
            return store
        entry = self._entries.get(signature)
        expected_dim = entry.feature_dim if entry is not None else None
        try:
            raw = joblib.load(path)
        except Exception as exc:
            raise FeedbackStoreError(
                f"读取预测反馈样本表 {path} 失败：{type(exc).__name__}: {exc}"
            ) from exc
        if (
            not isinstance(raw, dict)
            or raw.get("format_version") != _FEEDBACK_STORE_FORMAT_VERSION
            or not isinstance(raw.get("generation"), str)
            or not raw["generation"]
            or not _is_positive_int(raw.get("next_seq"))
            or not isinstance(raw.get("records"), list)
        ):
            raise FeedbackStoreError(f"预测反馈样本表格式非法：{path}")
        records: dict[str, dict[str, Any]] = {}
        for item in raw["records"]:
            if not isinstance(item, dict):
                raise FeedbackStoreError(f"预测反馈样本表记录非法：{path}")
            sid = item.get("sample_id")
            if not isinstance(sid, str) or not sid or sid in records:
                raise FeedbackStoreError(f"预测反馈样本表 sample_id 非法：{path}")
            try:
                vector = np.asarray(item.get("features"), dtype=np.float64)
            except (TypeError, ValueError) as exc:
                raise FeedbackStoreError(f"预测反馈样本特征非法：{path}") from exc
            if (
                expected_dim is None
                or vector.ndim != 1
                or vector.shape[0] != expected_dim
                or not np.isfinite(vector).all()
            ):
                raise FeedbackStoreError(f"预测反馈样本特征形状/数值非法：{path}")
            score = item.get("anomaly_score")
            if (
                isinstance(score, bool)
                or not isinstance(score, numbers.Real)
                or not math.isfinite(float(score))
            ):
                raise FeedbackStoreError(f"预测反馈样本分数非法：{path}")
            predicted = item.get("predicted_is_anomaly")
            if not isinstance(predicted, bool):
                raise FeedbackStoreError(f"预测反馈样本判定非法：{path}")
            version = item.get("model_version")
            if not _is_positive_int(version):
                raise FeedbackStoreError(f"预测反馈样本模型版本非法：{path}")
            records[sid] = {
                "sample_id": sid,
                "features": np.array(vector, dtype=np.float64, copy=True),
                "predicted_is_anomaly": predicted,
                "anomaly_score": float(score),
                "model_version": int(version),
                "artifact_id": str(item.get("artifact_id", "")),
                "created_at": str(item.get("created_at", "")),
            }
        trimmed = len(records) > self._feedback_capacity
        if trimmed:
            records = dict(list(records.items())[-self._feedback_capacity :])
        store = _FeedbackStore(
            generation=str(raw["generation"]),
            next_seq=int(raw["next_seq"]),
            records=records,
        )
        self._feedback_stores[signature] = store
        if trimmed:
            # 如果本次以更小容量打开，立即把裁剪后的表写回，避免下次换回大容量
            # 时被淘汰的旧记录又从旧文件复活。
            self._write_feedback_store_locked(signature, store)
        return store

    def _write_feedback_store_locked(
        self, signature: str, store: _FeedbackStore
    ) -> None:
        payload = {
            "format_version": _FEEDBACK_STORE_FORMAT_VERSION,
            "generation": store.generation,
            "next_seq": store.next_seq,
            "records": list(store.records.values()),
        }
        try:
            _atomic_write_joblib(self._feedback_path(signature), payload)
        except OSError as exc:
            raise FeedbackStoreError(
                f"保存预测反馈样本表失败：{exc}"
            ) from exc

    def _record_prediction_samples_locked(
        self,
        signature: str,
        payload: Mapping[str, Any],
        matrix: np.ndarray,
        scores: np.ndarray,
    ) -> tuple[str, ...]:
        """为已激活模型的每条预测生成可回传的 sample_id 并落盘查找表。"""

        store = self._load_feedback_store_locked(signature)
        old_next = store.next_seq
        old_records = dict(store.records)
        fingerprint = _sample_fingerprint(signature)
        now = self._now_iso()
        threshold = float(payload["threshold"])
        assigned: list[str] = []
        try:
            for index, score in enumerate(scores):
                seq = store.next_seq
                store.next_seq += 1
                sample_id = f"pred:{fingerprint}:{store.generation}:{seq}"
                store.records[sample_id] = {
                    "sample_id": sample_id,
                    "features": np.array(matrix[index], dtype=np.float64, copy=True),
                    "predicted_is_anomaly": bool(float(score) >= threshold),
                    "anomaly_score": float(score),
                    "model_version": int(payload["version"]),
                    "artifact_id": str(payload["artifact_id"]),
                    "created_at": now,
                }
                assigned.append(sample_id)
            # 当前批次的每条回执都必须可反馈：至少保留本批全部行；之后的正常
            # 小批量预测会恢复配置的容量窗口。重启/容量裁剪仍按 feedback_capacity。
            keep = max(self._feedback_capacity, int(matrix.shape[0]))
            if len(store.records) > keep:
                for stale_id in list(store.records)[: -keep]:
                    del store.records[stale_id]
            self._write_feedback_store_locked(signature, store)
        except Exception:
            store.next_seq = old_next
            store.records = old_records
            raise
        return tuple(assigned)

    def _lookup_sample_features_locked(
        self, signature: str, entry: _RegistryEntry, sample_id: str
    ) -> np.ndarray:
        """按训练样本 ID（全局序号）或近期预测 ID 取回特征。"""

        training_index = _training_index_from_sample_id(signature, sample_id)
        if training_index is not None:
            if entry.status is ModelStatus.TRAINING:
                array = self._training.get(signature)
                relative = training_index - entry.training_base_index
                if array is not None and 0 <= relative < array.shape[0]:
                    return np.array(
                        array[relative], dtype=np.float64, copy=True
                    )
            else:
                payload = self._runtime_payload_locked(signature, entry)
                state = self._dataset_state_locked(signature, entry, payload)
                relative = training_index - state.base_index
                if 0 <= relative < state.sample_count:
                    return np.array(
                        state.samples[relative], dtype=np.float64, copy=True
                    )
            raise UnknownSampleError(sample_id)
        store = self._load_feedback_store_locked(signature)
        record = store.records.get(sample_id)
        if record is None:
            raise UnknownSampleError(sample_id)
        return np.array(record["features"], dtype=np.float64, copy=True)

    # ------------------------------------------------------------------
    # 内部：训练、状态读取与预测
    # ------------------------------------------------------------------
    def _require_entry_locked(self, signature: str) -> _RegistryEntry:
        entry = self._entries.get(signature)
        if entry is None:
            raise ModelNotFoundError(f"设备签名 {signature!r} 尚未登记。")
        return entry

    def _observe_locked(
        self, signature: str, matrix: np.ndarray
    ) -> TrainingAccepted:
        entry = self._entries.get(signature)
        now_dt = self._now_dt()
        now = _iso_utc(now_dt)
        if entry is None:
            entry = _RegistryEntry(
                signature=signature,
                status=ModelStatus.TRAINING,
                feature_dim=int(matrix.shape[1]),
                next_version=1,
                active_version=None,
                config=self._default_config,
                training_samples=0,
                training_base_index=0,
                dataset_has_anomalies=False,
                auto_promote_at=_iso_utc(
                    now_dt + timedelta(seconds=AUTO_PROMOTE_AFTER_SECONDS)
                ),
                committed_versions=[],
                created_at=now,
                updated_at=now,
            )
            previous_array: np.ndarray | None = None
            old_feature_dim: int | None = int(matrix.shape[1])
            old_updated_at = now
            old_training_samples = 0
            old_training_base_index = 0
            old_dataset_has_anomalies = False
            is_new = True
        else:
            if entry.status is not ModelStatus.TRAINING:
                raise ModelNotTrainingError(
                    f"模型 {signature!r} 已转正，不能再接收训练数据。"
                )
            is_new = False
            previous_array = self._training.get(signature)
            if previous_array is None:
                previous_array = np.empty(
                    (0, entry.feature_dim or 0), dtype=np.float64
                )
            if previous_array.shape[0] != entry.training_samples:
                raise RegistryError(
                    f"模型 {signature!r} 的运行时训练样本数与设备-模型表不一致。"
                )
            if entry.feature_dim is None:
                if previous_array.shape[0] != 0 or previous_array.shape[1] != 0:
                    raise RegistryError(
                        f"模型 {signature!r} 的训练缓冲区与设备-模型表不一致。"
                    )
            elif matrix.shape[1] != entry.feature_dim:
                raise InvalidFeatureError(
                    f"模型 {signature!r} 要求特征维度 {entry.feature_dim}，"
                    f"收到 {matrix.shape[1]}。"
                )
            old_feature_dim = entry.feature_dim
            old_updated_at = entry.updated_at
            old_training_samples = entry.training_samples
            old_training_base_index = entry.training_base_index
            old_dataset_has_anomalies = entry.dataset_has_anomalies

        previous_count = (
            0 if previous_array is None else int(previous_array.shape[0])
        )
        start_index = (
            (0 if is_new else int(entry.training_base_index))
            + previous_count
        )

        if previous_array is None or previous_array.size == 0:
            combined = matrix.copy()
        else:
            combined = np.concatenate((previous_array, matrix), axis=0)
        capacity = int(entry.config.dataset_capacity)
        new_base_index = old_training_base_index if not is_new else 0
        if combined.shape[0] > capacity:
            drop = int(combined.shape[0]) - capacity
            combined = np.ascontiguousarray(combined[drop:])
            new_base_index = (old_training_base_index if not is_new else 0) + drop

        old_training_path = self._training_path(
            signature, old_training_base_index
        )
        new_training_path = self._training_path(signature, new_base_index)
        try:
            _atomic_write_npy(new_training_path, combined)
        except OSError as exc:
            raise StorageError(f"保存训练样本失败：{exc}") from exc

        if is_new:
            self._entries[signature] = entry
        self._training[signature] = combined
        entry.feature_dim = int(combined.shape[1])
        entry.training_samples = int(combined.shape[0])
        entry.training_base_index = int(new_base_index)
        entry.updated_at = now
        try:
            self._write_registry()
        except Exception:
            if is_new:
                self._entries.pop(signature, None)
                self._training.pop(signature, None)
            else:
                self._training[signature] = previous_array  # type: ignore[assignment]
                entry.feature_dim = old_feature_dim
                entry.updated_at = old_updated_at
            entry.training_samples = old_training_samples
            entry.training_base_index = old_training_base_index
            entry.dataset_has_anomalies = old_dataset_has_anomalies
            if new_training_path != old_training_path:
                try:
                    new_training_path.unlink(missing_ok=True)
                except OSError:
                    pass
            # 注册表中的 training_samples 是提交标记。磁盘缓冲区可能已经写入
            # 本次样本，但启动时会只读取前 training_samples 行，未提交的尾部不会
            # 被恢复成已接收数据；下一次成功 observe 也会直接覆盖该临时状态。
            raise

        if new_training_path != old_training_path:
            try:
                old_training_path.unlink(missing_ok=True)
            except OSError:
                pass
        return TrainingAccepted(
            signature=signature,
            accepted_count=int(matrix.shape[0]),
            total_samples=int(combined.shape[0]),
            feature_dim=int(combined.shape[1]),
            auto_promote_at=entry.auto_promote_at,
            dataset_has_anomalies=entry.dataset_has_anomalies,
            sample_ids=tuple(
                _training_sample_id(signature, index)
                for index in range(start_index, start_index + int(matrix.shape[0]))
            ),
        )

    def _model_info_locked(self, entry: _RegistryEntry) -> ModelInfo:
        signature = entry.signature
        runtime: dict[str, Any] | None = None
        if entry.status is ModelStatus.ACTIVE:
            # 查询视图也要反映“当前成果被删后就近解析”的真实状态，避免在
            # 管理员手工删掉当前激活成果后仍展示已不存在的版本号和旧阈值。
            runtime = self._resolve_active_payload_locked(signature, entry)
        available = self._available_versions(signature)
        remaining_seconds: float | None = None
        if entry.status is ModelStatus.TRAINING:
            remaining_seconds = max(
                0.0,
                (
                    _parse_iso_utc(entry.auto_promote_at, label="auto_promote_at")
                    - self._now_dt()
                ).total_seconds(),
            )
            dataset_samples = int(entry.training_samples)
            dataset_evicted = int(entry.training_base_index)
            pending_training_samples = 0
        else:
            state = self._datasets.get(signature)
            dataset_samples = state.sample_count if state is not None else 0
            dataset_evicted = state.base_index if state is not None else 0
            pending_training_samples = 0
            if state is not None and runtime is not None:
                artifact_end = int(
                    runtime.get("history_base_index", 0)
                ) + int(runtime["training_samples"])
                pending_training_samples = max(0, state.next_index - artifact_end)
        return ModelInfo(
            signature=signature,
            status=entry.status,
            feature_dim=entry.feature_dim,
            training_samples=entry.training_samples,
            active_version=entry.active_version,
            next_version=entry.next_version,
            available_versions=available,
            config=entry.config,
            threshold=float(runtime["threshold"]) if runtime is not None else None,
            contamination=(
                float(runtime["contamination"]) if runtime is not None else None
            ),
            created_at=entry.created_at,
            updated_at=entry.updated_at,
            auto_promote_at=entry.auto_promote_at,
            auto_promote_remaining_seconds=remaining_seconds,
            dataset_has_anomalies=entry.dataset_has_anomalies,
            training_anomaly_count=0,
            feedback_count=(
                len(runtime["feedback_events"]) if runtime is not None else 0
            ),
            promotion_mode=(
                str(runtime["promotion_mode"]) if runtime is not None else None
            ),
            fit_mode=(
                str(runtime["fit_mode"])
                if runtime is not None
                else (
                    _FIT_MODE_CONTAINS_ANOMALIES
                    if entry.dataset_has_anomalies
                    else _FIT_MODE_PURE_NORMAL
                )
            ),
            dataset_capacity=int(entry.config.dataset_capacity),
            dataset_samples=dataset_samples,
            dataset_evicted=dataset_evicted,
            pending_training_samples=pending_training_samples,
        )

    def _allocate_version(
        self, signature: str, entry: _RegistryEntry
    ) -> int:
        version = entry.next_version
        committed = set(entry.committed_versions)
        while version in committed:
            version += 1
        return version

    def _runtime_payload_locked(
        self, signature: str, entry: _RegistryEntry
    ) -> dict[str, Any]:
        """取运行时成果，并在管理员删除了当前成果时按规则就近重载。"""

        payload = self._resolve_active_payload_locked(signature, entry)
        if payload is None:
            raise NoArtifactsError(signature)
        return payload

    def _resolve_active_payload_locked(
        self, signature: str, entry: _RegistryEntry
    ) -> dict[str, Any] | None:
        """返回 active 的实际可用成果；所有现存成果都不存在时返回 None。"""

        if entry.status is not ModelStatus.ACTIVE:
            raise ModelNotActiveError(f"模型 {signature!r} 不是 active 状态。")
        active = entry.active_version
        if active is None:
            raise RegistryError(f"已激活模型 {signature!r} 没有 active_version。")
        payload = self._runtime.get(signature)
        active_path = self._artifact_path(signature, active)
        if payload is not None and active_path.is_file():
            return payload

        available = self._available_versions(signature)
        if not available:
            return None
        resolved = _select_existing_version(available, active)
        new_payload = self._load_artifact(signature, resolved)
        if resolved != active:
            old_updated_at = entry.updated_at
            entry.active_version = resolved
            entry.updated_at = self._now_iso()
            try:
                self._write_registry()
            except Exception:
                entry.active_version = active
                entry.updated_at = old_updated_at
                raise
        self._runtime[signature] = new_payload
        if resolved != active:
            # 当前成果文件被删后自动切到邻近成果：训练集也恢复为该成果的
            # 快照，避免把已失效版本的运行期样本带进后续再适应。
            dataset_state = _DatasetState(
                samples=np.array(
                    new_payload["history"], dtype=np.float64, copy=True, order="C"
                ),
                base_index=int(new_payload.get("history_base_index", 0)),
                artifact_version=resolved,
            )
            self._datasets[signature] = dataset_state
            try:
                self._write_dataset_locked(signature, dataset_state)
            except OSError as exc:
                warnings.warn(
                    f"切换当前成果后同步训练数据集失败（{exc}）；"
                    "内存中已使用所选成果的历史快照。",
                    RuntimeWarning,
                    stacklevel=2,
                )
        return new_payload

    def _predict_payload(
        self, payload: Mapping[str, Any], matrix: np.ndarray
    ) -> PredictionBatch:
        expected = int(payload["feature_dim"])
        if matrix.shape[1] != expected:
            raise InvalidFeatureError(
                f"模型要求特征维度 {expected}，实际收到 {matrix.shape[1]}。"
            )
        model: IsolationForest = payload["model"]
        scores = _model_scores(model, matrix)
        threshold = float(payload["threshold"])
        training_saved = self._record_runtime_samples_locked(
            str(payload["signature"]), payload, matrix
        )
        feedback_available = True
        try:
            sample_ids: tuple[str | None, ...] = self._record_prediction_samples_locked(
                str(payload["signature"]), payload, matrix, scores
            )
        except FeedbackStoreError as exc:
            feedback_available = False
            sample_ids = (None,) * int(scores.shape[0])
            warnings.warn(
                "预测反馈查找表不可用，本次预测仍返回但 sample_id 为 None、"
                f"无法按 sample_id 反馈（{exc}）。既有成果不受影响。",
                RuntimeWarning,
                stacklevel=2,
            )
        records = tuple(
            PredictionRecord(
                is_anomaly=bool(float(score) >= threshold),
                anomaly_score=float(score),
                sample_id=sample_id,
            )
            for score, sample_id in zip(scores, sample_ids)
        )
        return PredictionBatch(
            signature=str(payload["signature"]),
            model_version=int(payload["version"]),
            artifact_id=str(payload["artifact_id"]),
            threshold=threshold,
            contamination=float(payload["contamination"]),
            predictions=records,
            feedback_available=feedback_available,
            training_saved=training_saved,
        )

    def _record_runtime_samples_locked(
        self,
        signature: str,
        payload: Mapping[str, Any],
        matrix: np.ndarray,
    ) -> bool:
        """把激活模型本次预测的输入样本追加进滑动训练集，并按容量淘汰。"""

        entry = self._entries.get(signature)
        if entry is None or entry.status is not ModelStatus.ACTIVE:
            return True
        state = self._dataset_state_locked(signature, entry, payload)
        if state.samples.size == 0:
            combined = matrix.copy()
        else:
            combined = np.concatenate((state.samples, matrix), axis=0)
        capacity = int(entry.config.dataset_capacity)
        new_base = int(state.base_index)
        if combined.shape[0] > capacity:
            drop = int(combined.shape[0]) - capacity
            combined = np.ascontiguousarray(combined[drop:])
            new_base += drop
        new_state = _DatasetState(samples=combined, base_index=new_base)
        new_state.artifact_version = state.artifact_version
        try:
            self._write_dataset_locked(signature, new_state)
        except OSError as exc:
            warnings.warn(
                f"保存运行时输入样本到滑动训练数据集失败（{exc}）；"
                "本次预测仍返回，但这些样本未进入训练集。",
                RuntimeWarning,
                stacklevel=2,
            )
            return False
        self._datasets[signature] = new_state
        return True


def _validate_artifact_payload(
    payload: Any, signature: str, version: int, path: Path
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ArtifactLoadError(path, "成果内容不是字典。")
    required = {
        "format_version",
        "signature",
        "version",
        "artifact_id",
        "created_at",
        "sklearn_version",
        "feature_dim",
        "training_samples",
        "threshold",
        "contamination",
        "model",
        "history",
    }
    missing = required.difference(payload)
    if missing:
        raise ArtifactLoadError(path, f"缺少字段 {sorted(missing)!r}。")
    format_version = payload["format_version"]
    if (
        isinstance(format_version, bool)
        or not isinstance(format_version, int)
        or format_version not in _SUPPORTED_ARTIFACT_FORMAT_VERSIONS
    ):
        raise ArtifactLoadError(
            path, f"不支持的成果格式版本 {format_version!r}。"
        )
    if payload["signature"] != signature or payload["version"] != version:
        raise ArtifactLoadError(path, "成果中的签名或版本与文件名不一致。")
    if payload["artifact_id"] != f"{signature}_v{version}":
        raise ArtifactLoadError(path, "成果中的 artifact_id 非法。")
    if payload["sklearn_version"] != REQUIRED_SKLEARN_VERSION:
        raise ArtifactLoadError(
            path,
            f"成果使用 scikit-learn {payload['sklearn_version']!r} 保存，"
            f"当前要求 {REQUIRED_SKLEARN_VERSION}。",
        )
    if not isinstance(payload["created_at"], str) or not payload["created_at"]:
        raise ArtifactLoadError(path, "成果时间戳非法。")

    feature_dim = payload["feature_dim"]
    training_samples = payload["training_samples"]
    if not _is_positive_int(feature_dim) or not _is_positive_int(training_samples):
        raise ArtifactLoadError(path, "成果的维度或训练样本数非法。")
    feature_dim = int(feature_dim)
    training_samples = int(training_samples)

    model = payload["model"]
    if not isinstance(model, IsolationForest):
        raise ArtifactLoadError(path, "成果中的模型不是 IsolationForest。")
    try:
        check_is_fitted(model, attributes=["estimators_"])
    except Exception as exc:
        raise ArtifactLoadError(path, f"孤立森林模型未完成拟合：{exc}") from exc
    if int(getattr(model, "n_features_in_", -1)) != feature_dim:
        raise ArtifactLoadError(path, "模型特征维度与成果元数据不一致。")

    history = payload["history"]
    if not isinstance(history, np.ndarray) or history.ndim != 2:
        raise ArtifactLoadError(path, "历史校准样本必须是二维数组。")
    if history.dtype.kind != "f" or not np.isfinite(history).all():
        raise ArtifactLoadError(path, "历史校准样本必须是有限的浮点数组。")
    if history.shape != (training_samples, feature_dim):
        raise ArtifactLoadError(path, "历史校准样本的形状与成果元数据不一致。")
    raw_history_base = payload.get("history_base_index", 0)
    if (
        isinstance(raw_history_base, bool)
        or not isinstance(raw_history_base, int)
        or raw_history_base < 0
    ):
        raise ArtifactLoadError(path, "成果中的 history_base_index 非法。")
    history_base_index = int(raw_history_base)

    if format_version == 1:
        # 更早成果没有标签/反馈/自动转正字段：按旧版分位假设、零反馈读取。
        anomaly_mask = np.zeros((training_samples,), dtype=bool)
        feedback_events: list[dict[str, Any]] = []
        promotion_mode = "legacy"
        fit_mode = _FIT_MODE_CONTAINS_ANOMALIES
    else:
        raw_mask = payload.get("history_anomaly_mask")
        if format_version == 2:
            if (
                not isinstance(raw_mask, np.ndarray)
                or raw_mask.dtype != np.bool_
                or raw_mask.shape != (training_samples,)
            ):
                raise ArtifactLoadError(path, "成果中的历史异常标签掩码非法。")
            # 旧格式的逐样本标签不再保留；旧成果本身一直使用分位阈值假设，
            # 载入后统一折算为模型级“训练例含异常值”假设（掩码归零）。
            anomaly_mask = np.zeros((training_samples,), dtype=bool)
        else:
            # format 3/4 不再使用逐样本标签；若仍带该字段，必须是全 false。
            if raw_mask is not None:
                if (
                    not isinstance(raw_mask, np.ndarray)
                    or raw_mask.dtype != np.bool_
                    or raw_mask.shape != (training_samples,)
                    or bool(np.asarray(raw_mask, dtype=bool).any())
                ):
                    raise ArtifactLoadError(
                        path, "成果中的历史异常标签掩码非法（新格式不得标记具体异常样本）。"
                    )
            anomaly_mask = np.zeros((training_samples,), dtype=bool)
        raw_events = payload.get("feedback_events")
        if not isinstance(raw_events, list):
            raise ArtifactLoadError(path, "成果中的 feedback_events 必须是数组。")
        feedback_events = []
        for index, raw_event in enumerate(raw_events):
            if not isinstance(raw_event, Mapping):
                raise ArtifactLoadError(
                    path, f"feedback_events[{index}] 必须是对象。"
                )
            try:
                feedback_type = _coerce_feedback_type(
                    raw_event.get("feedback_type")
                )
            except InvalidFeedbackTypeError as exc:
                raise ArtifactLoadError(
                    path, f"feedback_events[{index}] 类型非法：{exc}"
                ) from exc
            event_score = raw_event.get("anomaly_score")
            if (
                isinstance(event_score, bool)
                or not isinstance(event_score, numbers.Real)
                or not math.isfinite(float(event_score))
            ):
                raise ArtifactLoadError(
                    path, f"feedback_events[{index}] 的 anomaly_score 非法。"
                )
            event_sample_id = raw_event.get("sample_id")
            if event_sample_id is not None and (
                not isinstance(event_sample_id, str) or not event_sample_id
            ):
                raise ArtifactLoadError(
                    path, f"feedback_events[{index}] 的 sample_id 非法。"
                )
            try:
                reported_dt = _parse_iso_utc(
                    raw_event.get("reported_at"),
                    label=f"feedback_events[{index}].reported_at",
                )
            except RegistryError as exc:
                raise ArtifactLoadError(path, str(exc)) from exc
            event = {
                "feedback_type": feedback_type.value,
                "anomaly_score": float(event_score),
                "sample_id": event_sample_id,
                "reported_at": _iso_utc(reported_dt),
            }
            raw_features = raw_event.get("features")
            if raw_features is not None:
                try:
                    event_features = np.asarray(raw_features, dtype=np.float64)
                except (TypeError, ValueError) as exc:
                    raise ArtifactLoadError(
                        path, f"feedback_events[{index}] 的特征快照非法：{exc}"
                    ) from exc
                if (
                    event_features.shape != (feature_dim,)
                    or not np.isfinite(event_features).all()
                ):
                    raise ArtifactLoadError(
                        path, f"feedback_events[{index}] 的特征快照形状/数值非法。"
                    )
                event["features"] = np.array(
                    event_features, dtype=np.float64, copy=True, order="C"
                )
            feedback_events.append(event)
        promotion_mode = payload.get("promotion_mode")
        if promotion_mode not in ("manual", "auto_24h"):
            raise ArtifactLoadError(path, "成果中的 promotion_mode 非法。")
        if format_version == 2:
            fit_mode = _FIT_MODE_CONTAINS_ANOMALIES
        else:
            raw_fit_mode = payload.get("fit_mode")
            if raw_fit_mode not in _FIT_MODES:
                raise ArtifactLoadError(path, "成果中的 fit_mode 非法。")
            fit_mode = str(raw_fit_mode)

    threshold = payload["threshold"]
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, numbers.Real)
        or not math.isfinite(float(threshold))
    ):
        raise ArtifactLoadError(path, "阈值不是有限数值。")
    try:
        contamination = validate_contamination(payload["contamination"])
    except InvalidContaminationError as exc:
        raise ArtifactLoadError(path, f"成果中的 contamination 非法：{exc}") from exc

    # 统一成普通 Python 标量，避免上层拿到 numpy 标量。
    payload["feature_dim"] = feature_dim
    payload["training_samples"] = training_samples
    payload["history_base_index"] = history_base_index
    payload["threshold"] = float(threshold)
    payload["contamination"] = contamination
    payload["history_anomaly_mask"] = anomaly_mask
    payload["feedback_events"] = feedback_events
    payload["promotion_mode"] = promotion_mode
    payload["fit_mode"] = fit_mode
    return payload
