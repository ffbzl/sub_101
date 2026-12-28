"""模型层对上层暴露的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, ClassVar

from .config import ModelConfig


class ModelStatus(str, Enum):
    """设备-模型表中的两种状态。"""

    TRAINING = "training"
    ACTIVE = "active"


class FeedbackType(str, Enum):
    """前端可提交的两类反馈。

    - ``FALSE_POSITIVE``：正常值报错，即模型把正常样本标为异常；
    - ``FALSE_NEGATIVE``：异常漏报，即模型把异常样本判为正常。
    """

    FALSE_POSITIVE = "false_positive"
    FALSE_NEGATIVE = "false_negative"


@dataclass(frozen=True, slots=True)
class TrainingAccepted:
    """训练期接收一批数据后的回执；此时不会产生预测结果。"""

    kind: ClassVar[str] = "training"

    signature: str
    accepted_count: int
    total_samples: int
    feature_dim: int
    auto_promote_at: str = ""
    dataset_has_anomalies: bool = False
    sample_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "signature": self.signature,
            "accepted_count": self.accepted_count,
            "total_samples": self.total_samples,
            "feature_dim": self.feature_dim,
            "auto_promote_at": self.auto_promote_at,
            "dataset_has_anomalies": self.dataset_has_anomalies,
            "sample_ids": list(self.sample_ids),
        }


@dataclass(frozen=True, slots=True)
class PredictionRecord:
    """单个样本的原始模型结果。"""

    is_anomaly: bool
    anomaly_score: float
    sample_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_anomaly": self.is_anomaly,
            "anomaly_score": self.anomaly_score,
            "sample_id": self.sample_id,
        }


@dataclass(frozen=True, slots=True)
class PredictionBatch:
    """一次预测的完整结果，样本顺序与输入行顺序一致。"""

    kind: ClassVar[str] = "prediction"

    signature: str
    model_version: int
    artifact_id: str
    threshold: float
    contamination: float
    predictions: tuple[PredictionRecord, ...]
    feedback_available: bool = True

    @property
    def sample_count(self) -> int:
        return len(self.predictions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "signature": self.signature,
            "model_version": self.model_version,
            "artifact_id": self.artifact_id,
            "threshold": self.threshold,
            "contamination": self.contamination,
            "predictions": [item.to_dict() for item in self.predictions],
            "feedback_available": self.feedback_available,
        }


@dataclass(frozen=True, slots=True)
class ActivationResult:
    """转正、再适应或回退后当前激活版本的信息。"""

    signature: str
    version: int
    previous_version: int | None
    requested_version: int | None
    threshold: float
    contamination: float
    artifact_id: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "version": self.version,
            "previous_version": self.previous_version,
            "requested_version": self.requested_version,
            "threshold": self.threshold,
            "contamination": self.contamination,
            "artifact_id": self.artifact_id,
            "created_at": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class FineTuneResult:
    """一次前端反馈触发阈值微调后的结果。"""

    signature: str
    feedback_type: FeedbackType
    sample_id: str | None
    version: int
    previous_version: int | None
    old_threshold: float
    new_threshold: float
    anomaly_score: float
    applied: bool
    feedback_count: int
    dataset_has_anomalies: bool
    artifact_id: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "feedback_type": self.feedback_type.value,
            "sample_id": self.sample_id,
            "version": self.version,
            "previous_version": self.previous_version,
            "old_threshold": self.old_threshold,
            "new_threshold": self.new_threshold,
            "anomaly_score": self.anomaly_score,
            "applied": self.applied,
            "feedback_count": self.feedback_count,
            "dataset_has_anomalies": self.dataset_has_anomalies,
            "artifact_id": self.artifact_id,
            "created_at": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class TrainingAnomalyResult:
    """训练期手动声明某条样本/数据集为异常的收据。"""

    kind: ClassVar[str] = "training_anomaly"

    signature: str
    sample_id: str
    newly_labeled: bool
    total_samples: int
    training_anomaly_count: int
    dataset_has_anomalies: bool
    auto_promote_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "signature": self.signature,
            "sample_id": self.sample_id,
            "newly_labeled": self.newly_labeled,
            "total_samples": self.total_samples,
            "training_anomaly_count": self.training_anomaly_count,
            "dataset_has_anomalies": self.dataset_has_anomalies,
            "auto_promote_at": self.auto_promote_at,
        }


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """设备-模型表中一项的只读视图。"""

    signature: str
    status: ModelStatus
    feature_dim: int | None
    training_samples: int
    active_version: int | None
    next_version: int
    available_versions: tuple[int, ...]
    config: ModelConfig
    threshold: float | None
    contamination: float | None
    created_at: str
    updated_at: str
    auto_promote_at: str = ""
    auto_promote_remaining_seconds: float | None = None
    dataset_has_anomalies: bool = False
    training_anomaly_count: int = 0
    feedback_count: int = 0
    promotion_mode: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "status": self.status.value,
            "feature_dim": self.feature_dim,
            "training_samples": self.training_samples,
            "active_version": self.active_version,
            "next_version": self.next_version,
            "available_versions": list(self.available_versions),
            "config": self.config.to_dict(),
            "threshold": self.threshold,
            "contamination": self.contamination,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "auto_promote_at": self.auto_promote_at,
            "auto_promote_remaining_seconds": self.auto_promote_remaining_seconds,
            "dataset_has_anomalies": self.dataset_has_anomalies,
            "training_anomaly_count": self.training_anomaly_count,
            "feedback_count": self.feedback_count,
            "promotion_mode": self.promotion_mode,
        }


@dataclass(frozen=True, slots=True)
class ArtifactInfo:
    """一份现存训练成果的元数据。"""

    signature: str
    version: int
    artifact_id: str
    threshold: float
    contamination: float
    feature_dim: int
    training_samples: int
    created_at: str
    path: str
    training_anomaly_count: int = 0
    feedback_count: int = 0
    promotion_mode: str = "manual"

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "version": self.version,
            "artifact_id": self.artifact_id,
            "threshold": self.threshold,
            "contamination": self.contamination,
            "feature_dim": self.feature_dim,
            "training_samples": self.training_samples,
            "created_at": self.created_at,
            "path": self.path,
            "training_anomaly_count": self.training_anomaly_count,
            "feedback_count": self.feedback_count,
            "promotion_mode": self.promotion_mode,
        }
