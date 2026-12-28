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


@dataclass(frozen=True, slots=True)
class TrainingAccepted:
    """训练期接收一批数据后的回执；此时不会产生预测结果。"""

    kind: ClassVar[str] = "training"

    signature: str
    accepted_count: int
    total_samples: int
    feature_dim: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "signature": self.signature,
            "accepted_count": self.accepted_count,
            "total_samples": self.total_samples,
            "feature_dim": self.feature_dim,
        }


@dataclass(frozen=True, slots=True)
class PredictionRecord:
    """单个样本的原始模型结果。"""

    is_anomaly: bool
    anomaly_score: float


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
            "predictions": [
                {
                    "is_anomaly": item.is_anomaly,
                    "anomaly_score": item.anomaly_score,
                }
                for item in self.predictions
            ],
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
        }
