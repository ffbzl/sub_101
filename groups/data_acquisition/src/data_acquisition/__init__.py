"""数据获取模块：从预保存数据集随机抽样并送入模型层公开接口。

本模块不实现模型训练/转正/回读、权限、告警或前端；它负责数据集来源、
粗数据读入、固定窗口特征加工、定时输入、异常注入和开发期调试控制。
"""

from __future__ import annotations

from .catalog import DatasetCatalog, default_dataset_dir
from .client import ControlClient, client_from_state, launch_background, stop_background
from .engine import (
    DEFAULT_INTERVAL_SECONDS,
    DEFAULT_SYNTHETIC_SIGMA,
    MAX_INTERVAL_SECONDS,
    MIN_INTERVAL_SECONDS,
    AcquisitionEngine,
    validate_interval,
)
from .errors import (
    DataAcquisitionError,
    DatasetCatalogError,
    DatasetFormatError,
    DatasetIntegrityError,
    DuplicateStreamError,
    InvalidDeviceSignatureError,
    InvalidIntervalError,
    InvalidRequestError,
    ModelLayerUnavailableError,
    NoActiveStreamError,
    RemoteCommandError,
    SamplingPoolEmptyError,
    ServiceAlreadyRunningError,
    ServiceStateError,
    ServiceUnavailableError,
    UnknownProfileError,
    UnknownStreamError,
)
from .features import (
    PreparedProfile,
    apply_robust_scaler,
    compute_window_features,
    fit_robust_scaler,
    impute_limited_gaps,
    prepare_profile,
)
from .model_port import ModelLayerPort
from .random_anomaly import (
    RANDOM_GENERATED_ANOMALY_PROVENANCE,
    generate_random_anomaly,
    validate_synthetic_sigma,
)
from .runtime import default_state_dir, read_service_state
from .types import (
    ChannelSpec,
    DatasetProfile,
    FeatureConfig,
    FeatureSchema,
    PreciseSample,
    RunSpec,
    SampleEvent,
)

__version__ = "0.1.0"

__all__ = [
    "AcquisitionEngine",
    "ChannelSpec",
    "ControlClient",
    "DEFAULT_INTERVAL_SECONDS",
    "DEFAULT_SYNTHETIC_SIGMA",
    "DataAcquisitionError",
    "DatasetCatalog",
    "DatasetCatalogError",
    "DatasetFormatError",
    "DatasetIntegrityError",
    "DatasetProfile",
    "DuplicateStreamError",
    "FeatureConfig",
    "FeatureSchema",
    "InvalidDeviceSignatureError",
    "InvalidIntervalError",
    "InvalidRequestError",
    "MAX_INTERVAL_SECONDS",
    "MIN_INTERVAL_SECONDS",
    "ModelLayerPort",
    "ModelLayerUnavailableError",
    "NoActiveStreamError",
    "PreciseSample",
    "PreparedProfile",
    "RANDOM_GENERATED_ANOMALY_PROVENANCE",
    "RemoteCommandError",
    "RunSpec",
    "SampleEvent",
    "SamplingPoolEmptyError",
    "ServiceAlreadyRunningError",
    "ServiceStateError",
    "ServiceUnavailableError",
    "UnknownProfileError",
    "UnknownStreamError",
    "apply_robust_scaler",
    "client_from_state",
    "compute_window_features",
    "default_dataset_dir",
    "default_state_dir",
    "fit_robust_scaler",
    "generate_random_anomaly",
    "impute_limited_gaps",
    "launch_background",
    "prepare_profile",
    "read_service_state",
    "stop_background",
    "validate_interval",
    "validate_synthetic_sigma",
    "__version__",
]
