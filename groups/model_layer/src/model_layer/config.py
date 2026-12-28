"""模型超参数与校验规则。"""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass
from typing import Any, Mapping

from .errors import InvalidConfigError, InvalidContaminationError


def validate_contamination(value: Any) -> float:
    """校验并规范化污染率（历史分数高分位对应的异常比例）。

    与 scikit-learn 的 ``IsolationForest`` 约束保持一致：取值范围为
    ``(0, 0.5]``。该值在这里只用于计算模型层自己的阈值，不写入 sklearn 的
    ``contamination`` 属性（后者固定使用 ``"auto"``）。
    """

    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise InvalidContaminationError("contamination 必须是 (0, 0.5] 内的数值。")
    result = float(value)
    if not math.isfinite(result) or not 0.0 < result <= 0.5:
        raise InvalidContaminationError(
            f"contamination 必须在 (0, 0.5] 内，收到 {value!r}。"
        )
    return result


@dataclass(frozen=True, slots=True)
class ModelConfig:
    """创建设备模型时采用的配置。

    ``contamination`` 是首次转正时计算阈值所用的默认比例。之后调用
    :meth:`ModelManager.readapt` 可以显式传入新的比例，新比例只保存在新成果中，
    不会改动旧成果。
    """

    n_estimators: int = 100
    contamination: float = 0.05
    random_state: int | None = 42

    def __post_init__(self) -> None:
        if (
            isinstance(self.n_estimators, bool)
            or not isinstance(self.n_estimators, numbers.Integral)
            or int(self.n_estimators) < 1
        ):
            raise InvalidConfigError("n_estimators 必须是大于 0 的整数。")
        normalized_n = int(self.n_estimators)

        normalized_contamination = validate_contamination(self.contamination)

        if self.random_state is not None:
            if (
                isinstance(self.random_state, bool)
                or not isinstance(self.random_state, numbers.Integral)
                or not 0 <= int(self.random_state) <= 2**32 - 1
            ):
                raise InvalidConfigError(
                    "random_state 必须是 None 或 0 到 2**32-1 之间的整数。"
                )
            normalized_random_state: int | None = int(self.random_state)
        else:
            normalized_random_state = None

        object.__setattr__(self, "n_estimators", normalized_n)
        object.__setattr__(self, "contamination", normalized_contamination)
        object.__setattr__(self, "random_state", normalized_random_state)

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_estimators": self.n_estimators,
            "contamination": self.contamination,
            "random_state": self.random_state,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ModelConfig:
        if not isinstance(raw, Mapping):
            raise InvalidConfigError("模型配置必须是对象。")
        try:
            return cls(
                n_estimators=raw["n_estimators"],
                contamination=raw["contamination"],
                random_state=raw["random_state"],
            )
        except KeyError as exc:
            raise InvalidConfigError(f"模型配置缺少字段：{exc.args[0]!r}。") from exc
        except InvalidConfigError:
            raise
        except (TypeError, ValueError) as exc:
            raise InvalidConfigError(f"模型配置不合法：{exc}") from exc
