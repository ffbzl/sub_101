"""基于 scikit-learn 1.9.1 孤立森林的实验室设备异常检测模型底层模块。

典型入口是 :class:`ModelManager`。模块只负责设备-模型表、运行时训练、24 小时
到期自动转正、训练期模型级异常报告（决定拟合假设）、阈值再适应/反馈微调、
有界滑动训练数据集、成果版本与回退；不包含用户权限、告警、工单、
健康度换算等上层业务。
"""

from __future__ import annotations

from .config import DEFAULT_DATASET_CAPACITY, ModelConfig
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
    ModelLayerError,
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
from .manager import (
    AUTO_PROMOTE_AFTER_SECONDS,
    DEFAULT_FEEDBACK_CAPACITY,
    REQUIRED_SKLEARN_VERSION,
    ModelManager,
)

__all__ = [
    "ActivationResult",
    "ArtifactInfo",
    "ArtifactLoadError",
    "AUTO_PROMOTE_AFTER_SECONDS",
    "DEFAULT_DATASET_CAPACITY",
    "DEFAULT_FEEDBACK_CAPACITY",
    "FeedbackRequestError",
    "FeedbackStoreError",
    "FeedbackType",
    "FineTuneResult",
    "IncompatibleDependencyError",
    "InsufficientTrainingDataError",
    "InvalidConfigError",
    "InvalidContaminationError",
    "InvalidFeedbackTypeError",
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
    "TrainingAnomalyResult",
    "UnknownSampleError",
]

__version__ = "0.3.0"
