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
import warnings
import weakref
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.utils.validation import check_is_fitted

from .config import ModelConfig, validate_contamination
from .entities import (
    ActivationResult,
    ArtifactInfo,
    ModelInfo,
    ModelStatus,
    PredictionBatch,
    PredictionRecord,
    TrainingAccepted,
)
from .errors import (
    ArtifactLoadError,
    IncompatibleDependencyError,
    InsufficientTrainingDataError,
    InvalidConfigError,
    InvalidContaminationError,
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
)

REQUIRED_SKLEARN_VERSION = "1.9.1"

_REGISTRY_SCHEMA_VERSION = 1
_ARTIFACT_FORMAT_VERSION = 1
_ARTIFACT_FILE_PATTERN = re.compile(r"^v([1-9][0-9]*)\.joblib$")

# 进程级路径占用表：避免同进程内两个实例各自持有旧快照并相互覆盖 registry。
# 仅防同进程；跨进程唯一写者仍由部署层保证。弱引用使实例在释放/GC 后自动释放路径。
_PATH_OWNERS_LOCK = threading.RLock()
_PATH_OWNERS: weakref.WeakValueDictionary[str, ModelManager] = (
    weakref.WeakValueDictionary()
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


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


@dataclass(slots=True)
class _RegistryEntry:
    signature: str
    status: ModelStatus
    feature_dim: int | None
    next_version: int
    active_version: int | None
    config: ModelConfig
    training_samples: int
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

        return cls(
            signature=signature,
            status=status,
            feature_dim=None if feature_dim is None else int(feature_dim),
            next_version=int(next_version),
            active_version=None if active_version is None else int(active_version),
            config=config,
            training_samples=int(training_samples),
            committed_versions=committed_versions,
            created_at=created_at,
            updated_at=updated_at,
        )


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
    model: IsolationForest, history: np.ndarray, contamination: float
) -> float:
    scores = _model_scores(model, history)
    threshold = float(np.quantile(scores, 1.0 - contamination, method="linear"))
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
) -> dict[str, Any]:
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
    }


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
    ) -> None:
        _check_sklearn_version()
        if config is None:
            config = ModelConfig()
        elif not isinstance(config, ModelConfig):
            raise TypeError("config 必须是 ModelConfig 或 None。")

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

            self._lock = threading.RLock()
            self._entries: dict[str, _RegistryEntry] = {}
            self._runtime: dict[str, dict[str, Any]] = {}
            self._training: dict[str, np.ndarray] = {}

            with self._lock:
                registry_existed = self._registry_path.exists()
                self._load_registry()
                self._load_training_buffers()
                self._load_active_models()
                if not registry_existed:
                    self._write_registry()
            _PATH_OWNERS[self._owner_key] = self

    # ------------------------------------------------------------------
    # 公共属性与查询接口
    # ------------------------------------------------------------------
    @property
    def storage_dir(self) -> Path:
        return self._root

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
                    )
                )
            return tuple(infos)

    # ------------------------------------------------------------------
    # 生命周期接口
    # ------------------------------------------------------------------
    def promote(self, signature: str) -> ActivationResult:
        """将训练中模型转正：拟合一次孤立森林、计算阈值并保存首份成果。"""

        _validate_signature(signature)
        with self._lock:
            self._ensure_open_locked()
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
            model = IsolationForest(
                n_estimators=config.n_estimators,
                contamination="auto",
                random_state=config.random_state,
            )
            try:
                model.fit(history)
            except Exception as exc:
                raise ModelFitError(f"孤立森林拟合失败：{exc}") from exc

            threshold = _calculate_threshold(
                model, history, config.contamination
            )
            version = self._allocate_version(signature, entry)
            created_at = _utc_now()
            payload = _make_artifact_payload(
                signature=signature,
                version=version,
                created_at=created_at,
                model=model,
                history=history,
                threshold=threshold,
                contamination=config.contamination,
            )
            artifact_path = self._artifact_path(signature, version)
            try:
                _atomic_write_joblib(artifact_path, payload)
            except OSError as exc:
                raise StorageError(f"保存训练成果失败：{exc}") from exc

            old_state = (
                entry.status,
                entry.active_version,
                entry.next_version,
                entry.updated_at,
                entry.training_samples,
                list(entry.committed_versions),
            )
            entry.status = ModelStatus.ACTIVE
            entry.active_version = version
            entry.next_version = version + 1
            entry.updated_at = created_at
            entry.training_samples = 0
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
                raise

            self._runtime[signature] = payload
            self._training.pop(signature, None)
            try:
                self._training_path(signature).unlink(missing_ok=True)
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

    def readapt(
        self, signature: str, *, contamination: float | None = None
    ) -> ActivationResult:
        """再适应：只重算并应用阈值，不重新拟合孤立森林。

        - 默认沿用当前激活成果中的 contamination；
        - 传入 ``contamination`` 时使用并保存新值；
        - 历史校准样本来自当前激活成果（而不是任意新收到的预测样本）；
        - 每次调用都会产生一个版本号递增的新成果，旧成果保持不变。
        """

        _validate_signature(signature)
        override: float | None = None
        if contamination is not None:
            override = validate_contamination(contamination)

        with self._lock:
            self._ensure_open_locked()
            entry = self._require_entry_locked(signature)
            if entry.status is not ModelStatus.ACTIVE:
                raise ModelNotActiveError(
                    f"模型 {signature!r} 尚未转正，不能再适应。"
                )
            payload = self._runtime_payload_locked(signature, entry)
            new_contamination = (
                float(payload["contamination"]) if override is None else override
            )
            model: IsolationForest = payload["model"]
            history: np.ndarray = payload["history"]
            threshold = _calculate_threshold(model, history, new_contamination)

            version = self._allocate_version(signature, entry)
            created_at = _utc_now()
            new_payload = _make_artifact_payload(
                signature=signature,
                version=version,
                created_at=created_at,
                model=model,
                history=history,
                threshold=threshold,
                contamination=new_contamination,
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

            previous = entry.active_version
            old_updated = entry.updated_at
            entry.active_version = resolved
            entry.updated_at = _utc_now()
            try:
                self._write_registry()
            except Exception:
                entry.active_version = previous
                entry.updated_at = old_updated
                raise
            self._runtime[signature] = payload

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
        if not isinstance(document, dict) or document.get("schema_version") != (
            _REGISTRY_SCHEMA_VERSION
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
            path = self._training_path(signature)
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

        changed = False
        for signature, payload in loaded.items():
            entry = self._entries[signature]
            resolved = resolved_versions[signature]
            if entry.active_version != resolved:
                entry.active_version = resolved
                entry.updated_at = _utc_now()
                changed = True
            self._runtime[signature] = payload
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

    def _training_path(self, signature: str) -> Path:
        digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        return self._training_root / f"{digest}.npy"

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
        now = _utc_now()
        if entry is None:
            entry = _RegistryEntry(
                signature=signature,
                status=ModelStatus.TRAINING,
                feature_dim=int(matrix.shape[1]),
                next_version=1,
                active_version=None,
                config=self._default_config,
                training_samples=0,
                committed_versions=[],
                created_at=now,
                updated_at=now,
            )
            previous_array: np.ndarray | None = None
            old_feature_dim: int | None = int(matrix.shape[1])
            old_updated_at = now
            old_training_samples = 0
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

        if previous_array is None or previous_array.size == 0:
            combined = matrix.copy()
        else:
            combined = np.concatenate((previous_array, matrix), axis=0)

        try:
            _atomic_write_npy(self._training_path(signature), combined)
        except OSError as exc:
            raise StorageError(f"保存训练样本失败：{exc}") from exc

        if is_new:
            self._entries[signature] = entry
        self._training[signature] = combined
        entry.feature_dim = int(combined.shape[1])
        entry.training_samples = int(combined.shape[0])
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
            # 注册表中的 training_samples 是提交标记。磁盘缓冲区可能已经写入
            # 本次样本，但启动时会只读取前 training_samples 行，未提交的尾部不会
            # 被恢复成已接收数据；下一次成功 observe 也会直接覆盖该临时状态。
            raise

        return TrainingAccepted(
            signature=signature,
            accepted_count=int(matrix.shape[0]),
            total_samples=int(combined.shape[0]),
            feature_dim=int(combined.shape[1]),
        )

    def _model_info_locked(self, entry: _RegistryEntry) -> ModelInfo:
        signature = entry.signature
        runtime: dict[str, Any] | None = None
        if entry.status is ModelStatus.ACTIVE:
            # 查询视图也要反映“当前成果被删后就近解析”的真实状态，避免在
            # 管理员手工删掉当前激活成果后仍展示已不存在的版本号和旧阈值。
            runtime = self._resolve_active_payload_locked(signature, entry)
        available = self._available_versions(signature)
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
            entry.updated_at = _utc_now()
            try:
                self._write_registry()
            except Exception:
                entry.active_version = active
                entry.updated_at = old_updated_at
                raise
        self._runtime[signature] = new_payload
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
        records = tuple(
            PredictionRecord(
                is_anomaly=bool(float(score) >= threshold),
                anomaly_score=float(score),
            )
            for score in scores
        )
        return PredictionBatch(
            signature=str(payload["signature"]),
            model_version=int(payload["version"]),
            artifact_id=str(payload["artifact_id"]),
            threshold=threshold,
            contamination=float(payload["contamination"]),
            predictions=records,
        )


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
    if payload["format_version"] != _ARTIFACT_FORMAT_VERSION:
        raise ArtifactLoadError(
            path, f"不支持的成果格式版本 {payload['format_version']!r}。"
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
    payload["threshold"] = float(threshold)
    payload["contamination"] = contamination
    return payload
