# 模型底层：其他小组 LLM 对接/开发文档

> **读者**：需要把模型底层接入监测平台的其他小组开发者/LLM 代理。
> **资产**：`groups/model_layer/`（负责人：模型层小组）。
> **版本**：`0.1.1`（2026-12-28 向后兼容功能增量：24h 自动转正、训练异常标签、前端反馈微调）；**最近自审计**：2026-12-28，结论见 [SELF_AUDIT.md](SELF_AUDIT.md)。
> **机器可读清单**：[ASSET_MANIFEST.json](../ASSET_MANIFEST.json)。
> **共享仓库全局规则（先读）**：[ASSET_MANAGEMENT_FOR_LLM.md](../../../ASSET_MANAGEMENT_FOR_LLM.md)。

## 0. 先读这一段

1. 本组只交付**模型底层**。请通过 `model_layer` 顶层导出的公开类/异常对接，不要导入 `model_layer.manager` 的内部私有对象，更不要直接读写本组的 `registry.json`、`artifacts/`、`training/` 或 `feedback/`。
2. 只读本组资产，不要修改 `groups/model_layer/**`。需要新字段、新接口或行为变化时，按第 12 节提交变更请求，由模型层小组修改、测试、升版。
3. 本文是给集成方的契约摘要；精确行为以公开源码、`README.md` 和本组单元测试为准。如发现不一致，立即停止接入并把具体场景反馈给模型层小组。
4. 共享根目录不是你的写入目标：其他小组应只在自己的 `groups/<group_id>/` 子树写代码，运行时模型成果也应指向部署数据目录，而不是仓库源码目录。

## 1. 职责边界（不要越界实现）

### 模型层负责

- 维护 `设备签名 -> 模型` 记录（`training` / `active`）；
- 运行时训练期接收数值特征并持久化，转正时拟合一次 `IsolationForest`；
- 按历史异常分数计算/重算阈值，保存版本化成果；
- 返回异常标记、异常分数、阈值、污染率、模型版本等**原始模型结果**；
- 首次接收数据满 24h 后懒触发自动转正；接受训练期手动异常声明；接受前端“正常值报错/异常漏报”反馈并做阈值微调；
- 成果回退、重启恢复，以及管理员手动删掉部分/全部成果后的版本解析。

### 调用方/其他小组负责

| 事项 | 由谁负责 | 说明 |
|---|---|---|
| 设备签名生成规则 | 调用方 | 模型层把非空字符串原样当主键；不自动拆解“设备类型/型号” |
| 日志解析、时间对齐、缺失补全、量纲归一化、滑窗/特征工程 | 调用方 | 模型层只吃定长数值特征向量/矩阵 |
| 用户/角色鉴权 | 上层 | 模型层无用户对象；查看训练中模型、转正、回退等授权由上层判定 |
| 是否提前转正、权限审批 | 管理员/上层 | 模型层只拒绝零样本转正；另有固定 **24h 自动转正**规则（见 5.7），手动报错也不暂停/重置 |
| 健康度评分、异常程度、告警等级、告警推送、工单、维保 | 上层 | 模型层只返回原始 `anomaly_score` 与 `is_anomaly` |
| 按钮/定时器调度 `readapt()`；调用新增的反馈/异常声明接口及鉴权 | 上层 | 模型层只提供同步公开方法并懒触发自动转正；没有后台线程/HTTP 路由/用户对象 |
| 部署进程编排/存储目录备份/跨进程互斥 | 部署方 | 模型层只有进程内锁，无跨进程写锁 |

模型层**不做**：健康度公式、检测率/误报率指标（需要标签/上层评估）、窗口长度参数、告警、权限、HTTP 接口、数据库；**不直接修改前端页面或数据获取代码**。

## 2. 环境与导入

### 2.1 必需运行环境

- Python `>=3.11`（本机验证：conda base 3.12.2）；
- `scikit-learn==1.9.1`（模型层启动时硬校验，换版本会抛 `IncompatibleDependencyError`）；
- `numpy>=1.24.1`、`joblib>=1.4.0`（scikit-learn 1.9.1 同时会带 `scipy>=1.10.0`）。

建议直接使用已有 conda 环境，不要为了接入而随意 `pip install -U scikit-learn`。不要绕过版本校验。

### 2.2 让 Python 找到 `model_layer`

本组采用 `src` 布局：包源在 `groups/model_layer/src/model_layer/`。以下两种方式二选一。

**方式 A：在进程初始化时加导入路径（适合不安装、单仓运行）**

```python
import sys
from pathlib import Path

REPO_ROOT = Path(r"E:\sub_101")  # 换机器时取实际共享仓库根；不要写死到业务逻辑深处
sys.path.insert(0, str(REPO_ROOT / "groups" / "model_layer" / "src"))

import model_layer
```

或在 PowerShell 进程里：

```powershell
$repo = 'E:\sub_101'
$env:PYTHONPATH = Join-Path $repo 'groups\model_layer\src'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -c "import model_layer; print(model_layer.__version__)"
```

**方式 B：安装成本组可编辑包（推荐给服务端进程，使用已装好依赖的 conda 环境）**

```powershell
& 'C:\Users\ffbzl\miniconda3\python.exe' -m pip install -e 'E:\sub_101\groups\model_layer' --no-deps --no-build-isolation
```

不要在共享根目录创建 `model_layer/` 包或通用 `tests/` 来“方便导入”；包只能位于 `groups/model_layer/src/model_layer/`，其他小组调用公开 API。

### 2.3 自检导入

```python
import model_layer
print(model_layer.__version__)                  # 0.1.1
print(model_layer.REQUIRED_SKLEARN_VERSION)     # 1.9.1
print(model_layer.__file__)                     # .../groups/model_layer/src/model_layer/__init__.py
```

## 3. 运行入口与实例生命周期

唯一运行入口是 `model_layer.ModelManager`。在服务启动时创建/复用，不要每个请求新建。

```python
from pathlib import Path
from model_layer import ModelManager, ModelConfig

manager = ModelManager(
    Path(r"D:\lab_monitor_data\model_store"),   # 部署数据目录，可写、持久化、不要放仓库里
    config=ModelConfig(
        n_estimators=100,
        contamination=0.05,    # 默认异常比例；可被 readapt(contamination=...) 覆盖于新版本
        random_state=42,
    ),
    # 可选：clock 仅用于测试/嵌入的确定性时间；默认系统 UTC。
    # clock=lambda: 一个带时区的 datetime
    # 可选：近期预测样本反馈查找表每个模型的容量，默认 512。
    feedback_capacity=512,
)
```

- `config` 只决定**新登记的模型**的初始配置和首次转正用的 `contamination`；已存在模型从 `registry.json` 恢复。
- `storage_dir` 会被创建（若不存在），必须可写且持久化。不要提交运行时数据；同进程/多进程部署约束见第 9 节。
- **每个进程、每个 `storage_dir` 同时只允许一个存活的 `ModelManager` 实例**：重复创建（即使只读）会抛 `ModelManagerAlreadyOpenError`。需要重新打开/模拟重启时先调用旧实例的 `close()`；服务优雅退出时也应调用 `manager.close()`。关闭后的实例在参数合法时任何业务调用都会抛 `ModelManagerClosedError`（非法参数可能先触参数校验，见第 7 节）。
- 初始化会为全部 `active` 模型加载当前激活成果；当前成果缺失时按“就近现存版本”解析。如果某个 active 模型一份成果都不存在，会抛 `NoArtifactsError`；**不要自动删除注册表或假装从来没有该模型**，交给管理员处置。
- 初始化同时检查 `training` 模型的 24h 截止时间，到期的立即自动转正。因此升级/重启旧进程时，旧 training 模型也可能在第一次初始化时变为 active。
- 初始化还可能抛 `RegistryError`、`ArtifactLoadError`、`StorageError`、`IncompatibleDependencyError`；它们是启动/数据完整性错误，不应吞掉后继续预测。

### 3.1 查询接口

查询接口一般只读元数据，但有**两种有意自动副作用**：

1. 对到期的 `training` 模型，初始化/`get_model`/`list_models`/`list_training_models`/`list_artifacts` 都会先触发 24h 自动转正（`list_*` 检查全部，单签名方法检查该签名），之后才按查询时状态返回。
2. 当 `active` 的当前成果文件已被管理员删除但仍有其他现存版本时，`get_model()`/`list_models()` 在返回前会按第 8.2 节解析并把新的激活指针/阈值写回，以免展示已不存在的版本。

`list_artifacts()` 不修复 active 指针，但会触发到期自动转正。

```python
manager.get_model(signature)                    # -> ModelInfo；未知签名 -> ModelNotFoundError
manager.list_models()                           # 全部设备-模型，按签名排序
manager.list_models(status="training")          # 或 "active"
manager.list_training_models()                  # 全部训练中模型
manager.list_artifacts(signature)               # -> tuple[ArtifactInfo, ...]，仅现存且已提交的版本
```

`list_training_models()` / `list_models()` 不做角色鉴权。**上层必须在调用前检查**：只有系统管理员/实验室管理员能查看训练中模型；管理员才可调用 `promote()`。

`ModelInfo` 常用字段：`status`（`ModelStatus.TRAINING`/`ACTIVE`）、`feature_dim`、`training_samples`、`active_version`、`next_version`、`available_versions`、`threshold`、`contamination`、`config`，以及新增 `auto_promote_at`、`auto_promote_remaining_seconds`、`dataset_has_anomalies`、`training_anomaly_count`、`feedback_count`、`promotion_mode`。`ArtifactInfo` 常用字段：`version`、`artifact_id`、`threshold`、`contamination`、`feature_dim`、`training_samples`、`path`，以及新增 `training_anomaly_count`、`feedback_count`、`promotion_mode`。两者都有 `to_dict()`。

字段语义补充：

- `ModelInfo.config` 是模型创建时的初始配置；若 `readapt(contamination=...)` 调整了当前成果的污染率，应读取 `ModelInfo.contamination`（当前实际值），不要误读 `config.contamination`。
- `ModelInfo.threshold` / `contamination` 是当前可用激活成果的值；当 active 模型所有成果都不存在时，`available_versions=()`、两字段为 `None`，`active_version` 仍保留注册表旧指针，调用方必须结合 `available_versions=()` 将其视为失效状态（详见 8.2）。
- `ActivationResult.created_at` 表示所采用成果的创建时间；`fallback` 不会把它改成当前时间。`promote()` / `readapt()` 的 `requested_version` 为 `None`。
- `ModelInfo.auto_promote_at` 是首次登记 + 24h 的截止时间（ISO-8601 UTC，active 后仍保留供追溯）。`auto_promote_remaining_seconds` 仅 training 为剩余秒数（已到期通常已被自动转正）；active 为 `None`。
- `dataset_has_anomalies` 是模型级累计标记：发生过训练期手动异常声明或 `false_negative` 反馈后为 `true`，fallback 不会清除。`training_anomaly_count` 是训练期异常标签数量；`feedback_count` 是当前激活成果内按顺序记录的反馈事件数；`promotion_mode` 为 `manual` / `auto_24h` / `legacy`（旧格式）。

## 4. 数据契约：什么能传、什么不能传

### 4.1 设备签名 `signature`

- 必须是非空 UTF-8 字符串；前后空格、大小写、标点都会保留，模型层不规范化。
- 它是设备类型/型号对应的模型键（例如原需求示例的离心机签名）。相同物理设备的具体台账编号是否合并成一个签名由上层设计；模型层只按字符串区分。
- 一旦登记，请保持同一设备类型始终使用同一签名；不要用随机 ID/一次性字符串，否则会不断新建训练中模型。

### 4.2 特征 `features`

模型层接收：

- 一维实数数组：一条样本，长度 `d`；
- 二维实数数组：形状 `(n_samples, d)`，第 `i` 行对应第 `i` 个结果；
- 可被 `numpy.asarray` 转成实数数值矩阵的等价嵌套列表。

必须满足：

1. 维度只能是 1 或 2，且样本数、特征数都大于 0；
2. 数值为有限实数（整数/浮点）；不接受 `NaN`、`±inf`、布尔、复数、字符串、对象、ragged 数组；
3. 同一 `signature` 的 `d` 由首次成功接收的数据锁定；后续训练和预测必须同维，不能中途换特征列数；
4. 特征列顺序要稳定，且训练与预测使用相同的预处理/归一化口径。

**请求方在此前必须完成**：时间对齐、缺失值补全、归一化、滑动窗口切分/统计特征计算。模型层不接收时间戳，不解析原始运行日志，也不知道窗口长度。一次传入多少行由上层决定，顺序原样保留到结果数组。

### 4.3 异常分数与阈值语义（极易接错）

实现定义（`README.md` 第 2.2、3.7、3.8 节）：

```text
anomaly_score = -IsolationForest.score_samples(X)      # 越大越异常
threshold_base = numpy.quantile(正常历史样本的 anomaly_score,
                                1 - contamination,
                                method="linear")
# 训练异常标签：threshold = min(threshold_base, min(异常标签分数))
# 按提交顺序重放 feedback_events：
#   false_positive -> threshold = max(threshold, nextafter(score, +inf))
#   false_negative -> threshold = min(threshold, score)
is_anomaly    = anomaly_score >= threshold
```

- `anomaly_score` 是原始连续分数，**不是概率，不保证在 [0,1]**；不要用“大于 0.5 就是异常”之类的猜测，直接使用返回的 `is_anomaly` 或自行按业务规则把 `anomaly_score`/`threshold` 映射为异常程度。
- 不要用 sklearn 模型自带的 `predict()` / `decision_function()` 或自己的阈值重算来覆盖 `is_anomaly`；本模块的阈值基于训练成果中保存的校准历史和 `contamination`，不是 sklearn 内置 `offset_`。
- `threshold`、`contamination`、`model_version`、`artifact_id` 是随 `PredictionBatch` 返回的；每条 `PredictionRecord` 还带 `sample_id`，展示或落库时应保留它和模型版本字段，供反馈/追溯使用。
- `fine_tune` 改的是 `threshold` 数值边界，不改变 `anomaly_score` 也不是概率；`readapt(contamination=...)` 重算分位基线时仍会重放当前成果的标签/反馈约束。
- 健康度 0–100、告警等级、异常时段聚合由本模块之外的业务层定义；模型层不提供健康度公式。

## 5. 方法契约

所有写方法在同一次调用内同步完成持久化更新；异常见第 7 节。每个业务方法在进入主要逻辑前都会做“24 小时到期检查”（单签名方法查该签名，list/初始化查全部），所以到期的 training 模型可能在同一调用内自动转成 active（见 5.7）。

### 5.1 实时数据入口：`process(signature, features)`

```python
outcome = manager.process(signature, features)
```

- **签名从未见过**：创建 `training` 模型，把本批数据作为首批训练样本，返回 `TrainingAccepted`；**不返回预测**。`TrainingAccepted` 带 `auto_promote_at`、`dataset_has_anomalies`、`sample_ids`（本批训练样本反馈引用）。
- **正在 training**：继续追加训练样本，返回新的 `TrainingAccepted`（带累计样本数）；**不返回预测**。
- **已经 active**（或本次调用前正好满 24h 被自动转正）：返回 `PredictionBatch`（本批每行的原始预测，带 `sample_id`）。
- `process` 是有副作用的入口：未知签名首次调用会登记、训练中调用会写盘、active 时写近期反馈查找表并可能更新激活指针。只对已验证的数值特征调用；如果只是对已有模型做纯推理，用 `predict()`。

### 5.2 `observe(signature, features)`

显式训练入口：未知签名会新建 training；training 会追加；**active（含本次检查刚自动转正）调用抛 `ModelNotTrainingError`**。适用于“只在训练期收集数据”的明确流程；如果同一入口既可能收新设备数据又可能对已转正模型预测，使用 `process()`。

### 5.3 `predict(signature, features)`

只对 active 模型预测，不登记新签名、不追加校准历史、不生成新版本。未知签名抛 `ModelNotFoundError`，未到期 training 抛 `ModelNotActiveError`；恰好到期会先自动转正再预测。若当前激活文件被管理员删除，会先落回就近现存版本并更新激活指针；一份现存成果也没有时抛 `NoArtifactsError`。返回 `PredictionBatch`，其中每条 `PredictionRecord.sample_id` 可用于反馈；本方法会尽力写 `feedback/*.joblib` 查找表。**若辅助表损坏/不可写，预测仍返回**：`feedback_available=False`、全部 `sample_id=None` 并发 `RuntimeWarning`；只有按**预测回执** `sample_id`（`pred:...`）的 `fine_tune` 才会抛 `FeedbackStoreError`（训练样本 ID `train:...` 查成果 `history`，不读该表）。

### 5.4 `promote(signature)`

仅 training → active；提前手动转正需管理员已授权/确认数据足够。

- 当前训练缓冲样本非空才可转正；空样本抛 `InsufficientTrainingDataError`；
- 若目标模型已满 24h，本方法会先自动转正，再因已 active 抛 `ModelAlreadyActiveError`（不是手动成功）；
- 使用该模型创建时的 `ModelConfig` 在全部训练样本（含手动标异常样本）上拟合一次 `IsolationForest`；
- 对未标异常历史取 `(1 - contamination)` 分位数基线，再把阈值降到所有训练异常标签分数之下；无标签时等价于原来的分位数；
- 生成第一份 `v1` 成果（`promotion_mode="manual"`，包含 `history_anomaly_mask`），返回 `ActivationResult`；
- 已 active 再调用抛 `ModelAlreadyActiveError`；训练中的模型不能再 `observe`；
- 转正后原训练缓冲区历史已保存在成果里，预测/再适应无需再提供。

### 5.5 `readapt(signature, *, contamination=None)`

仅 active 可用，返回 `ActivationResult`。

- **只重算阈值、不重新拟合孤立森林**；历史校准样本取当前激活成果中的 `history`，**不是**后来 `predict/process` 收到的数据，也不会追加新的预测样本；
- 使用当前激活成果的 `contamination`（或这次显式传入的新值）对正常历史重算分位基线，然后重放该成果的训练异常标签和 `feedback_events` 约束，生成版本号 +1 的新成果并成为当前激活版本；旧成果保留；因此再适应不会丢掉已应用的反馈约束；
- 每次调用都保存新成果，即使同历史同污染率得到相同数值的阈值；
- `contamination` 每次须在 `(0, 0.5]`，非法抛 `InvalidContaminationError`；不消耗版本号；
- 上层按钮/定时器何时调用由你决定；本模块不调度定时器。

### 5.6 `fallback(signature, version)`

仅 active 可用，`version` 必须是正整数，返回 `ActivationResult`。

- 目标版本不一定精确存在：在**已提交且文件存在**的版本中，优先取 `<= version` 的最大版本；若没有更低版本，取最近的更高版本（现存版本中的最小值）；
- 仅当该模型没有任何可用成果时抛 `NoArtifactsError`；非法版本号抛 `InvalidVersionError`；
- 实际采用的版本在返回的 `.version`，请求值在 `.requested_version`；不要假设两者相等；
- 不新增/修改/删除成果，不改变 `next_version`；刷新 `active_version` 并持久化，重启保持；后续 `readapt()` 使用更大版本号；切回旧成果时恢复旧成果自己的阈值、标签掩码与反馈列表（不会恢复模型级累计 `dataset_has_anomalies` 为 false）；
- fallback 是管理员动作；上层必须先做权限检查。

### 5.7 24 小时自动转正（时间规则）

- 首次创建 training 记录（`process/observe` 新签名）时记 `created_at`，并持久化 `auto_promote_at = created_at + 86400 秒`（`AUTO_PROMOTE_AFTER_SECONDS`）。
- **无后台线程**：到期后由下一次公开 API 调用懒触发。初始化、`process`、`predict`、`get_model`、`list_models`、`list_training_models`、`list_artifacts`、`promote`、`readapt`、`fallback`、`fine_tune`、`declare_training_error` 都先检查到期项。前端现有轮询 `list_models/get_model` 足够；如果上层长时间完全不访问模型层，转正会推迟到下一次访问，但使用当时已积累的样本。
- 到期时**即使存在训练期手动报错也照常自动转正**，并按 5.8 的异常标签校准阈值；手动报错不暂停、不重置 24h。
- 到期前手动 `promote()` → `promotion_mode="manual"`；到期后自动转正 → `promotion_mode="auto_24h"`。自动转正后再次手动 `promote()` 抛 `ModelAlreadyActiveError`。
- 到期后第一次 `process()` 会先自动转正既有历史，再把本次数据作为预测输入（返回 `PredictionBatch`，不是 `TrainingAccepted`）。
- 到期时至少要有训练样本（正常流程总有）；零样本不会自动转正。
- 前端可展示 `ModelInfo.auto_promote_at`（UTC ISO 时间）与 `auto_promote_remaining_seconds`（training 剩余秒数，active 为 `None`）；自动转正后的模型 `promotion_mode="auto_24h"` 可展示来源。

### 5.8 训练期手动报错：`declare_training_error(...)`

```python
declared = manager.declare_training_error(
    signature,
    sample_id="train:<fingerprint>:12",  # 与 features 二选一
    # features=[[...]],                 # 或直接给一条特征，会追加并标为异常
)
# -> TrainingAnomalyResult，to_dict() 含 sample_id / newly_labeled /
#    total_samples / training_anomaly_count / dataset_has_anomalies / auto_promote_at
```

- 仅**已登记的 `training` 模型**可用：未知签名抛 `ModelNotFoundError`（不会用 features 自动新建）；到期已自动转正的模型抛 `ModelNotTrainingError`，改走 `fine_tune(..., "false_negative")`）。
- `sample_id` 来自 `TrainingAccepted.sample_ids`（每批按输入顺序返回；确定性编码训练历史行号）。`features` 为单条向量，本调用会将其作为**带异常标签的新训练样本追加**；同时给两者必须一致。两者都没有/multi-row/不一致抛 `FeedbackRequestError`。
- 该样本进入训练异常标签集合，`dataset_has_anomalies` 永久为 true（模型级累计标记）；重复声明同一样本幂等，`newly_labeled=False`。
- 它不会暂停/重置自动转正。到转正时，森林仍拟合全部样本（包括标异常样本）；阈值使用未标异常历史的分位基线，并降到每个异常标签样本的分数（`score >= threshold`），因此所有手动声明的异常样本会被判为异常。标签掩码 `history_anomaly_mask` 存入成果。

### 5.9 前端反馈微调：`fine_tune(...)`

```python
from model_layer import FeedbackType

outcome = manager.fine_tune(
    signature,
    feedback_type=FeedbackType.FALSE_POSITIVE,   # 或 "false_positive"/"正常值报错"
    sample_id="pred:<fingerprint>:3",            # 或 features=[[...]]；见下
)
# -> FineTuneResult；to_dict() 含 old_threshold/new_threshold/anomaly_score/applied/version/...
```

- `feedback_type` 取值：
  - `FeedbackType.FALSE_POSITIVE` / `"false_positive"` / `"正常值报错"`：真实为正常但被模型标成异常 → 需要把该样本翻为正常；
  - `FeedbackType.FALSE_NEGATIVE` / `"false_negative"` / `"异常漏报"`：真实为异常但模型漏掉 → 需要把该样本翻为异常。
- 仅 active；24h 到期本调用也会先自动转正再继续。训练期（未到期）抛 `ModelNotActiveError`。
- 样本定位二选一：`sample_id` 引用某条预测回执（`PredictionRecord.sample_id`）或训练样本 ID（继承成果 `history` 的行号）；`features` 直接传单条原始特征（受信任调用方/离线测试用）。同时给两者时 `features` 必须与 ID 样本一致，否则 `FeedbackRequestError`。无定位/多余批量同样 `FeedbackRequestError`；未知/过期 `sample_id` 抛 `UnknownSampleError`；维度错抛 `InvalidFeatureError`。
- **只校正阈值、不重训森林**，也不改 `history`/`history_anomaly_mask`/`contamination`。从成果正常历史分位基线出发，先按训练异常标签取 min，再按 `feedback_events` 提交顺序重放：
  - `false_positive`：`threshold = max(threshold, nextafter(score, +inf))`，使 `score < threshold`（正常）；
  - `false_negative`：`threshold = min(threshold, score)`，使 `score >= threshold`（异常）。
- 若两类反馈冲突（例如先报正常值误报、后报一条更低分异常漏报），**后提交的约束生效，可覆盖先前冲突约束**；反馈按调用串行顺序保存，最新优先。显式反馈比训练期假设/手动标签更新：`false_positive` 也可能把阈值抬到早先某个 training 异常标签的分数之上，使其在新阈值下翻为正常（`dataset_has_anomalies`/`training_anomaly_count` 只增不减，阈值已按最新反馈）。若调整目标已经满足，`applied=False`，但仍按“每次微调生成新版本”保存成果。
- 每次调用都新增一个版本化成果；旧成果和旧反馈快照保留，`fallback()` 可回退。`readapt()` 会用当前成果的 `contamination` 重算基线并重放该成果自己的训练标签/反馈，不会丢失反馈；但新 `contamination` 可能改变基线，约束仍决定最终阈值。`dataset_has_anomalies` 在 `false_negative` 后置 true，并且是模型级累计标记，fallback 不回滚。
- `FineTuneResult`：`signature`、`feedback_type`、`sample_id`、`version`、`previous_version`、`old_threshold`、`new_threshold`、`anomaly_score`、`applied`、`feedback_count`、`dataset_has_anomalies`、`artifact_id`、`created_at`。
- **sample_id 的来源与有效期**：
  - 训练：`TrainingAccepted.sample_ids`（转正后仍可用训练样本 ID 反馈，因为成果 history 保留原顺序）；训练回执 `to_dict()` 中为 `sample_ids` 列表。
  - 预测：`PredictionRecord.sample_id`，`PredictionBatch.to_dict().predictions[i].sample_id`；数据获取模块把模型 `to_dict()` 原样放进 `SampleEvent.outcome`，所以前端历史里可直接读到。
  - 模型层在 `<storage_dir>/feedback/<sha256(signature)>.joblib` 持久化有界近期预测特征查找表。默认每模型容量 `DEFAULT_FEEDBACK_CAPACITY=512`，以 `ModelManager(..., feedback_capacity=N)` 配置；先进先出淘汰，重启后仍在窗口内的 ID 可反馈，被淘汰的旧 ID 抛 `UnknownSampleError`。
  - 文件内保存随机 `generation`（uuid hex）、`next_seq` 和 records；`sample_id` 形如 `pred:<signature fingerprint>:<generation>:<seq>`。**删除查找表后重启会生成新 generation，旧回执 ID 永远无法匹配新样本**（旧 ID 得 `UnknownSampleError`，不会复用到新样本）；同一 generation 内序号持久单调。容量调小并在加载时裁剪会立即回写裁剪结果。
  - 为满足“回执里返回的 ID 都能反馈”，**单批预测超过容量时保留该批全部记录**（同批所有 ID 立即有效）；下一次预测或重启加载时按配置容量裁剪、最旧优先。
  - `predict()`/active `process()` 在返回前尽力写这张**辅助**查找表；若损坏/不可写，不阻断核心预测：本次返回 `PredictionBatch.feedback_available=False`、每条 `sample_id=None`，并发 `RuntimeWarning`。此时按**预测回执** `sample_id`（`pred:...`）的 `fine_tune` 抛 `FeedbackStoreError`（`StorageError` 子类）；训练样本 ID `train:...` 查成果 `history`、`fine_tune(features=...)` 不依赖查找表，两者仍可调整阈值；已有成果/历史仍可用。删除表的后果是旧预测 ID 失效，不是预测失败。

### 5.10 返回对象速查

| 类型 | 关键字段 |
|---|---|
| `TrainingAccepted` | `kind == "training"`、`signature`、`accepted_count`、`total_samples`、`feature_dim`、`auto_promote_at`、`dataset_has_anomalies`、`sample_ids`（tuple[str]） |
| `PredictionBatch` | `kind == "prediction"`、`signature`、`model_version`、`artifact_id`、`threshold`、`contamination`、`predictions`（tuple）、`sample_count`（property）、`feedback_available`（bool；false 时 `sample_id` 全 None） |
| `PredictionRecord` | `is_anomaly`（bool）、`anomaly_score`（float）、`sample_id`（str 或 None） |
| `ActivationResult` | `signature`、`version`、`previous_version`、`requested_version`、`threshold`、`contamination`、`artifact_id`、`created_at` |
| `FineTuneResult` | `signature`、`feedback_type`、`sample_id`、`version`、`previous_version`、`old_threshold`、`new_threshold`、`anomaly_score`、`applied`、`feedback_count`、`dataset_has_anomalies`、`artifact_id`、`created_at` |
| `TrainingAnomalyResult` | `kind == "training_anomaly"`、`signature`、`sample_id`、`newly_labeled`、`total_samples`、`training_anomaly_count`、`dataset_has_anomalies`、`auto_promote_at` |

结果 dataclass 均冻结。`TrainingAccepted`、`PredictionBatch`、`PredictionRecord`、`ActivationResult`、`FineTuneResult`、`TrainingAnomalyResult`、`ModelInfo`、`ArtifactInfo` 有 `to_dict()`，输出可被 `json.dumps` 序列化。`ModelInfo` 新增字段见 3.1；`ArtifactInfo` 也带 `training_anomaly_count`、`feedback_count`、`promotion_mode`。

## 6. 建议的适配层写法

其他小组应在**自己的目录**实现适配层，把模型结果转成自己 API 的 DTO；不要直接暴露 `ModelManager` 给前端或让控制器随便调用写方法。

```python
from model_layer import (
    ModelManager,
    ModelConfig,
    FeedbackType,
    PredictionBatch,
    TrainingAccepted,
)

# 进程级单例：所有线程共享 manager（其内部有 RLock），不要每请求新建；
# 同一进程/同一 storage_dir 的第二个存活实例会抛 ModelManagerAlreadyOpenError。
manager = ModelManager(data_dir / "model_store", config=ModelConfig())


def ingest_device_features(signature: str, features: list[list[float]]) -> dict:
    outcome = manager.process(signature, features)
    if isinstance(outcome, TrainingAccepted):
        return {
            "state": "training",
            "signature": outcome.signature,
            "accepted_count": outcome.accepted_count,
            "total_samples": outcome.total_samples,
            "feature_dim": outcome.feature_dim,
            "auto_promote_at": outcome.auto_promote_at,
            "dataset_has_anomalies": outcome.dataset_has_anomalies,
            "sample_ids": list(outcome.sample_ids),
            "message": "模型训练中，暂不返回预测",
        }
    if isinstance(outcome, PredictionBatch):
        return {
            "state": "active",
            "signature": outcome.signature,
            "model_version": outcome.model_version,
            "artifact_id": outcome.artifact_id,
            "threshold": outcome.threshold,
            "contamination": outcome.contamination,
            "predictions": [
                {
                    "is_anomaly": item.is_anomaly,
                    "anomaly_score": item.anomaly_score,
                    "sample_id": item.sample_id,
                }
                for item in outcome.predictions
            ],
        }
    raise AssertionError("模型层返回了未预期的结果类型")


def admin_promote(actor, signature: str):
    if not actor.has_any_role("系统管理员", "实验室管理员"):
        raise PermissionError("仅系统管理员/实验室管理员可转正模型")
    return manager.promote(signature).to_dict()


def scheduled_readapt(actor, signature: str):
    if not actor.has_any_role("系统管理员", "实验室管理员"):
        raise PermissionError("仅管理员可触发再适应")
    return manager.readapt(signature).to_dict()


def admin_declare_training_error(actor, signature: str, sample_id: str):
    if not actor.has_any_role("系统管理员", "实验室管理员"):
        raise PermissionError("仅管理员可手动声明训练异常")
    return manager.declare_training_error(signature, sample_id=sample_id).to_dict()


def report_feedback(actor, signature: str, feedback_type: str, sample_id: str):
    # 权限策略由前端/项目所有者定义；示例仅管理员/实验室管理员可反馈。
    if not actor.has_any_role("系统管理员", "实验室管理员"):
        raise PermissionError("当前身份不能提交模型反馈")
    result = manager.fine_tune(signature, feedback_type, sample_id=sample_id)
    return result.to_dict()
```

上面的角色/适配方法只是调用方示例（使用你自己的权限体系）。模型层不提供 `has_any_role`。

### 6.1 前端组需要补接的公开面（当前尚未实现，属于前端资产）

现有 `groups/frontend` 的 `model_host` 只转发旧白名单方法，没有 `fine_tune` / `declare_training_error` 路由；模型层已经提供 Python 公共接口，前端组需在**自己的资产**中接入：

1. **样本引用来源**：
   - 训练期：数据获取历史事件 `event.outcome.sample_ids` 来自 `TrainingAccepted.to_dict()`；每条 `sample_ids[i]` 对应本批第 i 行。
   - 预测期：`event.outcome.predictions[i].sample_id` 来自 `PredictionRecord.to_dict()`，`event.outcome.feedback_available` 指示能否按 ID 反馈；数据获取模块只需要原样保存模型 `to_dict()`，无需修改。`feedback_available=False` 时不要展示反馈按钮（可提示服务/维护问题）。
   - 前端不要自行拼 `sample_id`；把模型回执里的字符串原样回传即可（训练 ID 在转正后也可用于 `fine_tune`）。
2. **建议的私有 `model_host` 端点**（前端网关→模型宿主，保留现有令牌/回环限制）：

   ```text
   POST /rpc/fine-tune
   {"signature": "...", "feedback_type": "false_positive" | "false_negative",
    "sample_id": "pred:..."}                         # 可选 features:[[...]]
   -> 200 {"result": FineTuneResult.to_dict()}

   POST /rpc/declare-training-error
   {"signature": "...", "sample_id": "train:..."}    # 可选 features:[[...]]
   -> 200 {"result": TrainingAnomalyResult.to_dict()}
   ```

   模型宿主应对 `ModelLayerError` 使用与现有宿主一致的 `_map_model_error` 映射，并把新增异常纳入：`InvalidFeedbackTypeError` / `FeedbackRequestError` / `InvalidFeatureError` → 400，`UnknownSampleError` → 404，`FeedbackStoreError`/`StorageError` → 500，`ModelNotActiveError` / `ModelNotTrainingError` → 409（模型宿主修改属于前端组）。
3. **建议的公开网关路由**（前端组定义鉴权/CSRF/审计）：例如 `POST /api/models/fine-tune`、`POST /api/models/training-errors`，请求体直接转发上面的字段，成功返回 `{result: ...}`。建议仅系统管理员/实验室管理员可调用，并对目标签名写审计；模型层不做角色鉴权。
4. **展示字段**：`GET /api/models` 的模型项将自动带 `auto_promote_at`、`auto_promote_remaining_seconds`、`dataset_has_anomalies`、`training_anomaly_count`、`feedback_count`、`promotion_mode`（来自 `ModelInfo.to_dict()`）；`GET /api/models/detail` 的 artifacts 带 `training_anomaly_count`/`feedback_count`/`promotion_mode`。预测事件的 `outcome.feedback_available`/`predictions[i].sample_id` 决定反馈按钮是否可用。前端可用 `auto_promote_at` 做倒计时，提示训练期模型将在到期后的下一次轮询自动转正。
5. **前端按钮语义**：预测记录上的“正常值报错” → `feedback_type="false_positive"`；“异常漏报” → `feedback_type="false_negative"`；训练样本上的“手动报错” → `declare_training_error`。反馈成功后会新增模型版本，前端应按 `FineTuneResult.version` 提示并刷新。

前端接入完成后应使用隔离临时 `storage_dir` 验证：新模型训练样本 ID、24h 自动转正、两类反馈、过期 `sample_id` 的 404、冲突反馈最新优先、旧版本 fallback。模型组不会改 `groups/frontend/**`。

## 7. 异常与建议映射

业务异常全部继承 `model_layer.ModelLayerError`，从包顶层导出：

```python
from model_layer import (
    ModelLayerError,
    InvalidSignatureError,
    InvalidFeatureError,
    InvalidConfigError,
    InvalidContaminationError,
    InvalidFeedbackTypeError,
    InvalidVersionError,
    FeedbackRequestError,
    FeedbackStoreError,
    ModelManagerAlreadyOpenError,
    ModelManagerClosedError,
    ModelNotFoundError,
    ModelNotActiveError,
    ModelNotTrainingError,
    ModelAlreadyActiveError,
    InsufficientTrainingDataError,
    ModelFitError,
    NoArtifactsError,
    ArtifactLoadError,
    RegistryError,
    StorageError,
    UnknownSampleError,
    IncompatibleDependencyError,
)
```

| 异常 | 场景 | 建议给上层的结果 |
|---|---|---|
| `InvalidSignatureError` | 签名空/非字符串/非 UTF-8 | 400 参数错误 |
| `InvalidFeatureError` | 维度、类型、空、NaN/inf、特征列数不匹配 | 422 数据格式错误，返回修复提示 |
| `InvalidConfigError`/`InvalidContaminationError` | 配置或污染率越界 | 422/配置错误；不要悄悄改值 |
| `InvalidFeedbackTypeError` | `fine_tune` 的反馈类型非法 | 400，回传允许的两种类型 |
| `FeedbackRequestError` | 反馈定位缺失/多处冲突/批量超过一条/ID 与 features 不匹配 | 400，提示正确使用 sample_id 或 features |
| `UnknownSampleError` | 反馈引用的 `sample_id` 不存在/过期/不属于当前模型 | 404/410，提示样本已超出反馈窗口或刷新页面 |
| `FeedbackStoreError` | 按**预测回执** `sample_id`（`pred:...`）调 `fine_tune` 时 `feedback/*.joblib` 损坏/不可读（训练样本 ID `train:...` 查成果 `history`，不走此表） | 500/503，交运维；已有成果与 `predict/process` 仍可用（预测降级 `feedback_available=False`、`sample_id=None`），可改用训练样本 ID 或受信任 `features=` |
| `ModelNotFoundError` | 用 `predict/get_model` 查从未登记签名 | 404，或改用 `process()` 进入训练 |
| `ModelNotActiveError` | 未到期 training 模型被预测/再适应/回退/`fine_tune` | 409，提示需等 24h 自动转正或管理员提前 `promote()` |
| `ModelNotTrainingError` | active 模型被再 `observe` 或 `declare_training_error` | 409，改走 `predict()`、`fine_tune()` 或 `readapt()` |
| `ModelAlreadyActiveError` | 重复 `promote` | 409/幂等响应，不要自动重试转正 |
| `InsufficientTrainingDataError` | 转正时没有样本 | 409，继续积累数据 |
| `ModelManagerAlreadyOpenError` | 同进程已有一个存活实例占用同一 `storage_dir` | 编程/生命周期错误；复用原实例，或先 `close()` 再重开；不要自动重试构造 |
| `ModelManagerClosedError` | 调用已 `close()` 实例的业务方法 | 生命周期错误；重新创建新实例并更新单例引用 |
| `NoArtifactsError` | 已注册的 active 模型一份可用成果都没有（正常 training 模型尚无成果不算异常） | 503/数据事故；交管理员处理，不要自动重建/删表 |
| `ArtifactLoadError` | 成果损坏/格式不匹配/被篡改 | 500/启动失败；不要静默跳过坏文件 |
| `RegistryError` | 设备-模型表损坏 | 500/启动失败；交管理员备份恢复 |
| `StorageError` | 读写失败/训练缓冲区缺失或短于已提交数 | 500/503；修磁盘/权限，不要忽略 |
| `IncompatibleDependencyError` | scikit-learn 非 1.9.1 | 启动即失败，修运行环境 |
| `ModelFitError` | 孤立森林拟合/算分失败 | 500，保留数据交模型组排查 |

日志至少记录：时间、设备签名、操作名、异常类型/消息、输入形状（不含敏感原值）、`storage_dir`。不要记录完整特征矩阵到普通日志。不要捕获异常后返回 `is_anomaly=False` 或假分数。

参数/编程错误的补充：`list_models(status=...)` 传未知状态会抛内置 `ValueError`，不是 `ModelLayerError`；参数校验可能先于状态校验（例如对 active 模型 `observe` 一个非数值输入，可能先得到 `InvalidFeatureError`，而不是 `ModelNotTrainingError`）。请按实际调用点记录/处理，不要无条件把所有错误映射成同一个“模型不存在”。

## 8. 版本、删除、回退与重启（最容易误解的地方）

### 8.1 版本与计数

- 每个模型独立持久化 `next_version`，从 1 开始。每次 `promote`、`readapt` 或 `fine_tune` 成功后：逻辑名称为 `<signature>_v<version>`（`artifact_id`），版本号递增；`fine_tune` 即使 `applied=False` 也新增版本（记录这次反馈事件）。
- 物理路径在 `storage_dir/artifacts/<sha256(signature)>/vN.joblib`，`ArtifactInfo.path` 是实际路径。**不要用签名直接拼物理路径**，也不要移动/重命名文件。
- `fallback` 不消费新版本号；之后 `readapt` 使用更大的版本；`fallback` 的 `ActivationResult.created_at` 是所选旧成果的创建时间，`requested_version` 是请求值、`version` 是实际采用值。
- 正常路径版本号不跳号；写注册表失败会回滚计数和采用提交白名单，未提交文件不参与选择。
- 当前成果为 `format_version=2`，含 `history_anomaly_mask`、`feedback_events`、`promotion_mode`；旧 `format_version=1` 成果仍可读（全正常、无反馈、`promotion_mode="legacy"`）。当前 registry `schema_version=2` 兼容读取 schema1；旧条目自动推导 24h 截止时间。`feedback/<sha256>.joblib` 是本轮新增的辅助查找表（内部 `format_version=1`），此前从未创建，不涉及旧表迁移。`__version__` 保持 `0.1.1`（见 10）。

### 8.2 管理员手动删除成果

模型层**不提供删除 API**，也不主动删除成果。若上层实现管理员删除，只应删除 `list_artifacts(signature)` 返回的 `.joblib` 文件（通常按 UI 所选 `artifact_id`），绝不要删除 `registry.json` 或 `committed_versions`：

- 删除中间旧版本：`list_artifacts()` 自动忽略；`fallback(target)` 按“就近现存”解析；
- 删除当前激活文件：`get_model()`/`list_models()`、`predict/process/readapt` 都会检测并就近切换到现存版本，再把新指针/实际阈值写回；预测返回值里的 `model_version` 才是实际使用的版本；
- 删除一个 active 模型的全部成果：`get_model()`/`list_models()` 仍可安全返回该 active 元数据，但 `available_versions=()`、`threshold=None`、`contamination=None`，`active_version` 仍是已删除的旧指针（不要把它当可用版本，应以 `available_versions=()` 判失效），**不会**抛出；之后预测/再适应/回退/重启加载才会抛 `NoArtifactsError`（来自注册表保留的“已激活”登记）。上层应捕获并告知管理员，不要自动把模型重置成新模型 v1。
- 物理文件被外部破坏（不是被删除）：在需要从磁盘加载它的路径（`list_artifacts`、重启、缺失指针解析等）会抛 `ArtifactLoadError`，不应静默回退。若 active 成果已经加载在内存，之后原地写坏该文件不会立即让当前进程的 `predict` 感知，直到发生重载；不要把成果当可变文件，也不要在运行时改它。
- `feedback/*.joblib` 不属于版本化成果：管理员无需清理它，模型层按容量滚动；删除它后重启产生新 generation，旧预测 `sample_id` 永久失效（`UnknownSampleError`），不会错误匹配新样本；损坏时按预测回执 ID 反馈抛 `FeedbackStoreError`（训练样本 ID 不受影响），但预测降级仍返回有效结果（`feedback_available=False`、`sample_id=None`），不影响成果/激活/回退。不要把反馈查找表当作模型成果来 backup/fallback。

### 8.3 重启

**真实进程重启**会释放进程级路径占用；新建 `ModelManager(storage_dir)` 即可：所有 active 模型从注册表读当前 `active_version` 对应成果；若该文件被删则就近解析并写回；training 模型的已提交样本从内部缓冲区恢复，并立即检查 24h 到期（到期自动转正）。不要在旧实例仍存活时直接创建第二个实例——先 `old.close()`，或让旧实例随进程退出。不要每次重启调 `promote`，不要清空 `storage_dir`。

## 9. 并发、部署与数据目录

- **同一进程**：每个 `storage_dir` 同时只能有一个存活的 `ModelManager` 实例（实行进程级路径占用，重复构造 `ModelManager(storage_dir)` 抛 `ModelManagerAlreadyOpenError`）。把该实例作为进程级单例注入所有线程，其内部 `RLock` 保证线程安全；不要每请求新建。关闭/重建时先 `close()`，确认关闭后再构造新实例；关闭与进行中的操作互斥，关闭后旧引用会抛 `ModelManagerClosedError`。
- **多进程/多 worker**：本模块**没有**跨进程文件锁。不要让多个进程同时写同一个 `storage_dir`。推荐把模型操作集中在单一 worker/服务进程，其他 API 进程通过进程内 RPC/队列调用；或由上层用独占文件锁/leader 选举保证只有一个写者。仅靠“多实例各写各的”会丢状态或产生版本冲突。
- **存储目录**：可写、持久化、独立于仓库源码和临时目录（如 `D:\lab_monitor_data\model_store`）；备份时整个目录一起备份。对 `storage_dir` 的删除/迁移/手工清理要停止写进程或由上层加锁。
- **安全**：成果为 joblib/pickle，加载只适用于本组生成且可信的本地目录；不要把不可信上传文件放进 `artifacts/`，不要执行外部提供的 registry。
- **同步方法**：`promote/readapt/fallback/fine_tune/declare_training_error` 以及会触发到期自动转正的查询/初始化，会进行特征计算、模型加载/序列化与磁盘写入，不要放在 UI 事件循环阻塞线程里；用线程池/后台任务，并用上层权限与业务锁串行化管理操作。写 `feedback/*.joblib` 的是 `predict()` 和 active 的 `process()`（有界、每模型512默认，失败时降级并把 `sample_id` 设为 None）；`fine_tune` 只读取它（传 `features=` 时甚至不读取）。

## 10. 版本兼容与变更管理

- 当前 `version == "0.1.1"`（2026-12-28 新增自动转正/反馈微调属于**同版本向后兼容功能增量**；为兼容其他组现有的 `0.1.1` 精确版本断言而保留版本号，下一条破坏性变更会正式升版）。适配代码应读取 `model_layer.__version__` 并在日志里记录；需要探测新能力时优先检查方法/常量是否存在（`hasattr(manager,"fine_tune")`、`AUTO_PROMOTE_AFTER_SECONDS`）或 `ASSET_MANIFEST` 的 `feature_revision`，不要仅凭 `__version__` 判定。
- 对外稳定表面见 `OWNERS.md`：顶层公开导出、`ModelManager` 公共方法、dataclass 字段/错误语义。以下划线开头的成员、内部 registry JSON 字段、joblib payload 结构属于本组内部，可随时调整。
- 契约变更必须由模型层小组更新 `CHANGELOG.md`、`ASSET_MANIFEST.json`、相关 docs/tests 并升版后通知集成方。其他小组不要在自己的分支改本组源码；在自身目录写适配/临时 workaround，并把变更请求反馈。
- 严格版本 `scikit-learn==1.9.1` 是契约的一部分。升级需模型层小组评估旧成果迁移/重存后发布，不要让各集成方各自升级。

## 11. 对接验收清单

在报“已接入”前，用隔离的临时 `storage_dir` 跑过下列场景：

- [ ] `import model_layer` 成功，`__version__ == "0.1.1"`、`REQUIRED_SKLEARN_VERSION == "1.9.1"`；
- [ ] 同一进程对同一 `storage_dir` 重复构造会得到 `ModelManagerAlreadyOpenError`；`close()` 后旧实例抛 `ModelManagerClosedError`，重新构造可成功；
- [ ] 新签名调用 `process(sig, X_new)` 得到 `TrainingAccepted`，没有调用预测，也没有把未激活模型当 active；
- [ ] 训练期 `predict` 被上层转换成明确响应（409/业务提示），不是 500 或假阴性；
- [ ] 管理员授权正确：未授权不能 `promote`/`readapt`/`fallback`；`list_training_models` 仅管理员可见；
- [ ] 积累足够样本后 `promote` 返回 `v1`；`predict` 返回 `PredictionBatch`，`sample_count` 与输入行数一致，`predictions[i]` 对应第 i 行；
- [ ] `readapt` 返回版本 +1，`model_version`/`artifact_id` 同步更新；`readapt` 不会偷偷重训或追加预测样本；
- [ ] `fallback` 用实际 `.version`；`close()` 旧实例或进程重启后重新构造 `ModelManager`，仍加载回退后的版本；
- [ ] 删除中间/当前成果后，`get_model()`/`list_models()` 返回实际就近版本和阈值；所有成果缺失时查询字段为空/`None`，预测类操作抛 `NoArtifactsError`，都有上层提示；
- [ ] 上层完成健康度/告警映射，不会把 `anomaly_score` 当概率或重算阈值；
- [ ] 多进程部署只有一个写者，`storage_dir` 在持久化数据卷，不提交运行时文件。
- [ ] 用可控时钟验证：新模型在 24h 前仍 training、恰好 24h 后的下一次 `process`/`list_models`/`get_model`/初始化自动转 `v1` 且 `promotion_mode="auto_24h"`；`auto_promote_at` 正确；
- [ ] 用可控时钟验证：训练期 `declare_training_error(sample_id=...)` 或 `features=` 后 `dataset_has_anomalies=true`、24h 到期仍自动转正、异常标签样本 `is_anomaly=true`；
- [ ] 验证 `TrainingAccepted.sample_ids` 与 `PredictionRecord.sample_id` 能经 `to_dict()` 到前端；`fine_tune` 对“正常值报错”使该样本翻为正常、对“异常漏报”使该样本翻为异常；每次产生新版本、旧版本仍在；冲突反馈最新约束生效；
- [ ] 验证 `fine_tune` 的 `sample_id` 在模型重启后仍在窗口内可用，超过 `feedback_capacity` 的旧 ID 抛 `UnknownSampleError`；`readapt` 保留反馈约束、fallback 恢复对应反馈快照。
- [ ] 删除 `feedback/*.joblib` 并重启后，新预测的 `sample_id` generation 改变，旧 ID 只能得到 `UnknownSampleError`；单批 > capacity 时该批所有回执 ID 仍可立即反馈。
- [ ] 损坏 `feedback/*.joblib` 并重启后，`predict/process` 仍返回完整预测、`feedback_available=False` 且 `sample_id=None` 并发 RuntimeWarning；按预测回执 ID（`pred:...`）的 `fine_tune` 抛 `FeedbackStoreError`；训练样本 ID（`train:...`）与 `fine_tune(features=...)` 仍可用。

## 12. 给模型层小组的变更请求模板

如果现有契约不满足需求，不要直接改本组文件；记录以下内容反馈：

```text
请求方小组：
场景（设备/窗口/调用频率）：
需要的接口或字段：
当前阻塞与已尝试的 workaround：
输入输出样例（不含敏感数据）：
兼容性影响（已有调用方/存储文件）：
希望日期：
```

## 13. 参考与验证命令

- 设计与数据口径：[../README.md](../README.md)（自动转正/异常标签/反馈见第 3.6–3.8 节，接口/示例见第 4 节）
- 自审计证据：[SELF_AUDIT.md](SELF_AUDIT.md)
- 资产归属：[../OWNERS.md](../OWNERS.md)
- 机器清单：[../ASSET_MANIFEST.json](../ASSET_MANIFEST.json)
- 共享仓库全局资产管理架构（给其他 LLM）：[ASSET_MANAGEMENT_FOR_LLM.md](../../../ASSET_MANAGEMENT_FOR_LLM.md)

```powershell
Set-Location 'E:\sub_101\groups\model_layer'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

测试文件中的 `test_model_layer.py` 可作为契约行为示例；不要复制内部私有实现到你的模块。
