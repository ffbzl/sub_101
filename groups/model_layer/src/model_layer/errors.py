"""模型层的异常类型。

所有业务性错误都继承自 :class:`ModelLayerError`，上层可以按需捕获具体的
子类。模型层不包含鉴权失败之类的业务错误；是否允许调用某个接口由上层判断。
"""

from __future__ import annotations


class ModelLayerError(Exception):
    """模型层所有业务性错误的基类。"""


class InvalidConfigError(ModelLayerError, ValueError):
    """模型配置不合法。"""


class InvalidContaminationError(InvalidConfigError):
    """contamination 超出允许范围。"""


class IncompatibleDependencyError(ModelLayerError, RuntimeError):
    """运行环境的 scikit-learn 不是本模块要求的 1.9.1。"""


class InvalidSignatureError(ModelLayerError, ValueError):
    """设备签名字符串不合法。"""


class InvalidFeatureError(ModelLayerError, ValueError):
    """传入的特征矩阵不满足数据契约。"""


class InvalidVersionError(ModelLayerError, ValueError):
    """版本号不合法。"""


class ModelNotFoundError(ModelLayerError):
    """设备签名尚未登记在设备-模型表中。"""


class ModelStateError(ModelLayerError):
    """模型当前状态不允许该操作。"""


class ModelNotTrainingError(ModelStateError):
    """只有训练中的模型才能继续接收训练数据。"""


class ModelNotActiveError(ModelStateError):
    """只有已转正的模型才能预测、再适应或回退。"""


class ModelAlreadyActiveError(ModelStateError):
    """模型已经转正，不能重复转正。"""


class InsufficientTrainingDataError(ModelStateError):
    """训练中的模型还没有任何样本，无法转正。"""


class ModelFitError(ModelLayerError):
    """孤立森林拟合失败。"""


class NoArtifactsError(ModelLayerError):
    """已注册模型没有任何现存的训练成果。"""

    def __init__(self, signature: str) -> None:
        self.signature = signature
        super().__init__(
            f"已注册的模型 {signature!r} 没有任何可用的训练成果（可能已被手动删除）。"
        )


class ArtifactLoadError(ModelLayerError):
    """训练成果文件无法读取或内容不符合当前格式。"""

    def __init__(self, path: object, reason: str) -> None:
        self.path = str(path)
        super().__init__(f"无法加载训练成果 {self.path}：{reason}")


class RegistryError(ModelLayerError):
    """设备-模型表损坏或不符合当前格式。"""


class StorageError(ModelLayerError):
    """模型层持久化读写失败。"""


class ModelManagerAlreadyOpenError(StorageError):
    """同一进程已经存在占用该 storage_dir 的 ModelManager 实例。"""


class ModelManagerClosedError(StorageError):
    """试图使用已经 close() 的 ModelManager 实例。"""


class InvalidFeedbackTypeError(ModelLayerError, ValueError):
    """反馈类型不是支持的 false_positive / false_negative。"""


class FeedbackRequestError(ModelLayerError, ValueError):
    """反馈请求的定位参数缺失、重复或互相矛盾。"""


class UnknownSampleError(ModelLayerError):
    """反馈引用的 sample_id 不存在、已过期或不属于当前模型。"""

    def __init__(self, sample_id: str) -> None:
        self.sample_id = sample_id
        super().__init__(
            f"找不到 sample_id={sample_id!r} 对应的样本（可能不属于该模型、"
            "已被滚动窗口淘汰或输入有误）。"
        )


class FeedbackStoreError(StorageError):
    """预测反馈样本查找表损坏或无法读写。"""
