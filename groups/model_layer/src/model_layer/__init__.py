"""基于 scikit-learn 1.9.1 孤立森林的实验室设备异常检测模型底层模块。

典型入口是 :class:`ModelManager`。模块只负责设备-模型表、运行时训练、转正、
阈值再适应、成果版本与回退，不包含用户权限、告警、工单、健康度换算等上层业务。
"""

from __future__ import annotations

from .config import ModelConfig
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
    ModelLayerError,
    ModelManagerAlreadyOpenError,
    ModelManagerClosedError,
    ModelNotFoundError,
    ModelNotActiveError,
    ModelNotTrainingError,
    NoArtifactsError,
    RegistryError,
    StorageError,
)
from .manager import REQUIRED_SKLEARN_VERSION, ModelManager

__all__ = [
    "ActivationResult",
    "ArtifactInfo",
    "ArtifactLoadError",
    "IncompatibleDependencyError",
    "InsufficientTrainingDataError",
    "InvalidConfigError",
    "InvalidContaminationError",
    "InvalidFeatureError",
    "InvalidSignatureError",
    "InvalidVersionError",
    "ModelAlreadyActiveError",
    "ModelConfig",
    "ModelFitError",
    "ModelInfo",
    "ModelLayerError",
    "ModelManager",
    "ModelManagerAlreadyOpenError",
    "ModelManagerClosedError",
    "ModelNotFoundError",
    "ModelNotActiveError",
    "ModelNotTrainingError",
    "ModelStatus",
    "NoArtifactsError",
    "PredictionBatch",
    "PredictionRecord",
    "REQUIRED_SKLEARN_VERSION",
    "RegistryError",
    "StorageError",
    "TrainingAccepted",
]

__version__ = "0.1.1"
