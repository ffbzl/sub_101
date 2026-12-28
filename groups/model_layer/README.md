# 实验室设备异常检测模型底层模块

> **资产归属**：模型层小组。本资产位于共享仓库的 `groups/model_layer/`，常规写入仅限该子树；共享根目录和 `groups/` 下的其他小组目录不属于本组写入范围。共享根目录的 `ASSET_MANAGEMENT_FOR_LLM.md` 是项目级架构导航，不是模型组代码资产。
>
> - 共享仓库全局资产管理架构（给其他 LLM）：[ASSET_MANAGEMENT_FOR_LLM.md](../../ASSET_MANAGEMENT_FOR_LLM.md)
> - 资产清单元数据：[ASSET_MANIFEST.json](ASSET_MANIFEST.json)
> - 给其他小组 LLM 的对接入口：[docs/LLM_INTEGRATION.md](docs/LLM_INTEGRATION.md)
> - 本组最近一次自审计：[docs/SELF_AUDIT.md](docs/SELF_AUDIT.md)
> - 归属、变更与协作规则：[OWNERS.md](OWNERS.md) · 版本记录：[CHANGELOG.md](CHANGELOG.md)

本目录只实现仓库根目录 `模型模块设计要求.txt` 中的**模型底层**，并以 `选题.docx` 作为业务背景。实现不包含用户与权限、设备台账、数据清洗与滑窗、告警工单、健康度换算、报表或其他上层模块。

模型算法固定使用 **scikit-learn 1.9.1** 的 `sklearn.ensemble.IsolationForest`。运行时若检测到其他 scikit-learn 版本，`ModelManager` 会直接抛出 `IncompatibleDependencyError`，避免训练成果反序列化后出现不易察觉的跨版本差异。

## 1. 已确认的设计口径

需求澄清后采用以下口径：

| 设计点 | 本模块采用的口径 |
|---|---|
| 上层传入的数据 | 一条样本是一维数值特征向量，一批样本是二维数值特征矩阵；本模块不做原始日志解析、时间对齐、缺失补全、归一化、滑窗或窗口特征计算 |
| 设备签名 | 原样作为设备-模型表主键的非空 UTF-8 字符串；不做大小写折叠或去空格 |
| 再适应 | **只重算并应用阈值，不重新拟合孤立森林**；所用历史样本由模型层随训练成果保存 |
| 预测输出 | 只返回原始模型结果：是否异常、异常分数、阈值、污染率、模型版本；健康度、告警级别由上层换算 |
| 回退与重启 | fallback 选中的版本会持久化，重启后加载这个当前激活版本，而不是无条件加载最大版本号 |
| 成果缺失 | 列表只展示现存成果；加载、回退或运行时发现当前成果缺失时选择“就近现存版本”；仅当该模型一份成果都不存在时才报错 |

下面说明这些口径在代码中的精确定义。

## 2. 数据契约

### 2.1 输入

`process()`、`observe()`、`predict()` 接受以下任一形式：

- 一维数组：一条样本，长度即特征维度；
- 二维数组：形状 `(n_samples, feature_dim)`，第 `i` 行对应输入顺序中的第 `i` 个样本；
- 数值列表等能被 `numpy.asarray` 转为数值矩阵的对象。

内部统一为有限的 `float64`、C 连续二维数组。必须同时满足：

- 只能是一维或二维，不能为空；
- 特征值必须是实数（整数或浮点数，不接受布尔、复数、字符串、对象）；
- 不能包含 `NaN` 或正负无穷；
- 同一设备签名的特征维度由第一次接收的数据确定，之后所有训练和预测数据都必须同维。

**职责边界**：上层负责把设备运行日志/传感器时序变为可供孤立森林使用的数值特征，包括时间对齐、缺失处理、量纲归一化和滑动窗口统计；本模块不接收时间戳、不维护窗口长度，也不做任何数据预处理。每个“样本”对应上层的一个窗口特征或单条特征向量均可，顺序保持不变。

### 2.2 异常分数与阈值

孤立森林使用 `IsolationForest(contamination="auto", ...)` 拟合，但本模块**不使用 sklearn 内置的 `predict()` / `decision_function()` 判定异常**，而是根据再适应要求自行维护阈值：

```text
anomaly_score(x) = -IsolationForest.score_samples(x)
                   （越大越异常）
threshold        = numpy.quantile(历史校准样本的 anomaly_score,
                                 1 - contamination,
                                 method="linear")
is_anomaly(x)    = anomaly_score(x) >= threshold
```

- `contamination` 必须在 `(0, 0.5]` 内，默认 `0.05`，含义是历史高分位对应的预期异常比例。
- 阈值计算使用当前激活成果中保存的**全部历史校准样本**的异常分数；阈值包含等号边界。
- 转正时拟合一次孤立森林并计算初始阈值，保存为 `v1`。
- `readapt()` 不重新拟合森林，也不改变历史校准样本，只重新计算阈值。相同历史与相同 `contamination` 会产生相同数值的阈值，但仍按“每次再适应保存一次成果”生成新版本。
- `readapt(contamination=...)` 可显式使用新的污染率；新值随新成果保存。不传时沿用当前激活成果的污染率。旧成果及其污染率不会被改写。
- `anomaly_score` 是原始连续值，上层可以据此计算异常程度、健康度评分、告警等级；本模块不内置这些业务公式。

为什么使用 `score_samples`：它只依赖森林结构，阈值调整不需要动模型；而 `decision_function()` 会依赖拟合时的 `offset_`。`contamination="auto"` 仅用于满足 sklearn 拟合参数，最终判定始终使用上面自行计算的阈值。

## 3. 状态机与生命周期

设备-模型表内每个签名只有两种状态。

```text
从未见过 --process/observe(合法数据)--> training --promote()--> active
                                              ^                    |
                                              |                    |-- process/predict --> 原始预测
                                              |                    |-- readapt() -------> 新版本（保持 active）
                                              |                    `-- fallback(n) -----> 选中的旧成果（保持 active）
                                              `-- 不提供主动降回训练态
```

### 3.1 训练期

- `process(signature, X)` 或 `observe(signature, X)` 遇到未登记签名时，自动在设备-模型表中新建 `training` 记录，并把这次的数据作为首批训练样本。
- 训练期可以持续追加数据；每次调用先追加训练缓冲区，再以 `registry.json` 中的 `training_samples` 作为已提交样例行数。系统重启后训练中的设备仍保留已提交样本；写表失败前可能留在缓冲区尾部的行没有提交标记，重启时会被忽略。若注册表记录的已提交样本对应缓冲区缺失或行数变少，初始化会抛 `StorageError`，不静默丢历史。
- 训练期**不参与对外预测**：`predict()` 会抛 `ModelNotActiveError`；`process()` 对训练期模型只会返回 `TrainingAccepted`，不会返回预测。
- 训练数据与模型内部的特征维度必须一致，错误维度不会修改原状态。
- 是否“已有足够异常期数据”由上层/管理员判断；模型层只拒绝**没有任何样本**的转正，并检查数据是否可拟合，不硬编码最小样本量。

### 3.2 转正 `promote(signature)`

1. 校验模型处于 `training` 且已有样本；
2. 使用该模型创建时保存的配置拟合一次 `IsolationForest`；
3. 用训练样本的 `-score_samples` 分位数计算初始阈值；
4. 将模型、校准历史、阈值、污染率、签名、版本、时间戳和 sklearn 版本写入新成果；
5. 设备状态改为 `active`，当前激活版本设为新版本，独立版本计数器加一；
6. 训练缓冲区清除，历史样本随成果永久保存。

上层应只允许系统管理员/实验室管理员调用转正接口；模型层自身不判断角色。

### 3.3 再适应 `readapt(signature, *, contamination=None)`

- 仅对 `active` 模型有效；
- 取当前激活成果里的孤立森林与校准历史；
- 重新计算阈值，生成一个**版本号更大的新成果**，并将其设为当前激活版本；
- 不训练新森林，不把 `predict()` 新收到的样本加入校准历史；
- 旧成果不修改、不删除，可用于回退；
- 手动按钮、定时调用由上层决定，本模块只提供同步方法，不调度定时器。

### 3.4 回退 `fallback(signature, version)`

- 仅对 `active` 模型有效；
- `version` 是请求的目标版本号；目标成果被删除时不要求精确命中，按第 5 节的“就近现存版本”规则解析；
- 加载选中成果到运行时并设为 `active_version`，立即持久化该指针；
- 不修改任何成果文件，不消费或重置版本计数器；之后 `readapt()` 仍生成更大的新版本号；
- 返回结果同时带 `requested_version`（请求值）和 `version`（实际解析值）。

### 3.5 设备-模型表与权限边界

设备-模型表落在存储目录的 `registry.json`，包含签名、状态、特征维度、独立版本计数器 `next_version`、当前激活版本、已提交版本列表 `committed_versions`、已提交训练样本数 `training_samples`、创建配置和时间戳。`committed_versions` 同时是成果提交标记：只有位于该列表且文件实际存在的版本才会被列表、加载、回退或版本号分配选中。`list_training_models()` 返回全部训练中模型；上层必须自行按角色限制对该列表、`promote()`、`fallback()` 等接口的访问。模型层没有用户、会话或权限对象，也没有鉴权旁路。

## 4. 公共接口

入口均为 `model_layer.ModelManager`（实现位于 `src/model_layer/manager.py`）。

| 方法 | 适用状态 | 作用 |
|---|---|---|
| `process(signature, features)` | 任意 | 运行统一入口：未知或训练中 -> 接收训练数据，返回 `TrainingAccepted`；已激活 -> 返回 `PredictionBatch` |
| `observe(signature, features)` | 未知/训练中 | 显式追加训练数据；已激活模型调用会抛 `ModelNotTrainingError` |
| `predict(signature, features)` | 仅 active | 纯预测，不登记未知签名、不追加校准历史、不生成新版本；若当前成果文件已被删，会按就近规则改写激活指针 |
| `promote(signature)` | training | 转正并生成第一份成果，返回 `ActivationResult` |
| `readapt(signature, *, contamination=None)` | active | 只重算阈值并生成下一版本，返回 `ActivationResult` |
| `fallback(signature, version)` | active | 回退/切换至最近的现存成果，返回 `ActivationResult` |
| `list_training_models()` | 任意 | 列出全部训练中模型（权限由上层限制） |
| `list_models(status=None)` | 任意 | 查看全部设备-模型；可按 `training` / `active` 过滤 |
| `get_model(signature)` | 任意 | 查看单个模型的状态、样本数、版本和当前阈值等 |
| `list_artifacts(signature)` | 任意（通常先转正） | 只列出磁盘上实际存在的成果元数据，缺失版本自动被忽略 |
| `close()` | 任意 | 释放本进程对该 `storage_dir` 的独占；幂等。关闭后旧实例不可再用 |

返回数据结构：

- `TrainingAccepted`：`signature`、`accepted_count`、`total_samples`、`feature_dim`；
- `PredictionBatch`：`signature`、`model_version`、`artifact_id`、`threshold`、`contamination`、`predictions`；
- 每个 `PredictionRecord`：`is_anomaly`（bool）、`anomaly_score`（float）；
- `ActivationResult`：`signature`、`version`、`previous_version`、`requested_version`、`threshold`、`contamination`、`artifact_id`、`created_at`；
- `ModelInfo` / `ArtifactInfo`：设备表项与成果元数据，均有 `to_dict()` 可转为普通 Python 字典供上层 JSON 返回。

所有结果对象都是冻结 dataclass；`TrainingAccepted`、`PredictionBatch`、`ActivationResult`、`ModelInfo`、`ArtifactInfo` 提供 `to_dict()`，输出可被 `json.dumps` 序列化的普通类型。`PredictionRecord` 本身没有 `to_dict()`，由 `PredictionBatch.to_dict()` 统一展开。

### 4.1 最小使用示例

```python
import os
from pathlib import Path

import numpy as np

from model_layer import ModelManager, ModelConfig, PredictionBatch

store_dir = Path(os.environ.get("LAB_MODEL_STORE", Path.home() / ".lab_monitor" / "model_store"))
manager = ModelManager(
    store_dir,  # 持久化数据目录，不放在本组源码目录里
    config=ModelConfig(n_estimators=100, contamination=0.05, random_state=42),
)
signature = "离心机-达康D80"

# 下面的矩阵只是示意：真实项目中由上层完成对齐、缺失处理、归一化和窗口特征计算。
rng = np.random.default_rng(42)
X_train = rng.normal(size=(160, 4))  # (样本数, 特征数) 的数值矩阵，本示例为 160×4

outcome = manager.process(signature, X_train)
if not isinstance(outcome, PredictionBatch):
    # 新设备第一次不会预测，而是进入训练期并累积 160 条样本。
    assert outcome.total_samples == 160

# 转正后立即可用 v1 预测；promote 内已经完成一次初始阈值计算。
v1 = manager.promote(signature)
batch = manager.process(signature, X_train[:2])
for record in batch.predictions:
    print(batch.artifact_id, record.is_anomaly, record.anomaly_score)

# 明显偏离训练分布的样本应得到更高的异常分数。
outlier = manager.predict(signature, [[8.0, 8.0, 8.0, 8.0]])
print(outlier.predictions[0].is_anomaly, outlier.predictions[0].anomaly_score)

# 只重算阈值并保存 v2（不重训森林）。
v2 = manager.readapt(signature)

# 调整污染率再适应并保存 v3。
v3 = manager.readapt(signature, contamination=0.10)

# 回退到 v1：指针持久化，重启后仍是 v1。
manager.fallback(signature, 1)

# 同一进程内要模拟重启/重新打开，必须先释放旧实例；正常进程重启会自动释放。
manager.close()
restarted = ModelManager(store_dir)
print(restarted.list_training_models())
print(restarted.list_artifacts(signature))
restarted.close()
```

注意：`predict()` 仅用于已激活模型；如果希望“从未见过就自动训练”，应调用 `process()` 或 `observe()`，而不是 `predict()`。

## 5. 成果、版本与持久化

### 5.1 逻辑签名与物理位置

每个模型有**独立**的持久化计数器 `next_version`，从 1 开始。每次 `promote()` 或 `readapt()` 生成一份成果时取得当前计数器值，成功后计数器变为 `version + 1`；正常路径不跳号、不复用。逻辑成果名为：

```text
artifact_id = "<设备签名>_v<版本号>"
例：离心机-达康D80_v1、离心机-达康D80_v2
```

磁盘布局：

```text
<storage_dir>/
├─ registry.json                              # 设备-模型表、每模型独立计数器、当前激活版本
├─ artifacts/
│  └─ <sha256(签名的 UTF-8 字节)>/
│     ├─ v1.joblib
│     ├─ v2.joblib
│     └─ ...
└─ training/
   └─ <sha256(签名)>.npy                     # 仅训练中模型的内部样本缓冲区
```

物理目录/文件使用 SHA-256 摘要和纯版本文件名，不把任意设备签名字符直接拼接进路径，因此中文、空格、斜杠、Windows 保留名等都不会造成路径冲突或穿越。对上层和人工查看始终使用可读的 `artifact_id`、`ArtifactInfo.path` 与 `registry.json`。

每份 `.joblib` 成果是一个不可变快照，包含：

- 格式版本、签名、版本号、`artifact_id`、创建时间；
- scikit-learn 版本（固定校验 1.9.1）；
- 拟合好的 `IsolationForest`；
- 校准历史样本 `history` 及其形状；
- 阈值、污染率。

`registry.json` 的 `committed_versions` 是成果的提交白名单。成果先写入临时文件并替换到最终路径，随后注册表把它加入 `committed_versions`。若写注册表失败且连清理失败（例如文件被锁），残留的 `.joblib` 不在白名单中，`list_artifacts()`、加载、回退、重启恢复和版本号分配都不会选中它；失败调用会抛 `StorageError`，清理失败还会发 `RuntimeWarning`。重试保存时会复用被回滚的版本号并覆盖这个未提交文件。

### 5.2 重启恢复

`ModelManager(storage_dir)` 初始化时：

1. 读取 `registry.json` 并校验格式；
2. 为训练中模型恢复训练缓冲区；
3. 为**每一个** `active` 模型从磁盘加载当前激活成果；
4. 若当前激活版本已被管理员删除，就先按“就近现存版本”解析，再加载并把解析后的 `active_version` 写回注册表。

后续创建新的 `ModelManager`（重启）不会重新训练模型，也不会改变计数器；当前激活成果仍存在时不会改变激活版本，若其文件已被删除则按第 5.3 节解析并把解析后的版本写回 `active_version`。

### 5.3 手动删除与“就近现存版本”

模型层不会自行删除任何版本化成果。若管理员从磁盘删除了部分 `.joblib`：

- `list_artifacts()` 只返回在 `committed_versions` 中且仍然存在的版本，不因中间版本缺失报错；
- `get_model()` / `list_models()` 在返回前也检测当前激活成果：若当前文件已被删但还有可用版本，会按下面的规则解析、持久化激活指针，并返回实际版本的 `active_version` / `threshold` / `contamination`；若一份都不存在，查询仍返回 active 元数据但 `available_versions=()`、`threshold=None`、`contamination=None`（`active_version` 仍是注册表旧指针，应视为失效状态），预测类操作才抛 `NoArtifactsError`；
- 所有需要定位成果的操作先在现存版本中查找：
  - 存在不高于目标版本号的现存版本时，取其中**版本号最大**的一个；
  - 若不存在任何不高于目标的现存版本，则取现存版本中**最小**的一个（最近的更高版本）；
- 目标版本可以来自 `fallback(signature, version)` 的请求值，也可以是注册表中的 `active_version`；
- 解析得到实际版本后，对于激活指针的变更会持久化；重启时同理；
- `predict()` / `process()` / `readapt()` 在 active 模型上会检测当前激活文件是否还在：若被删则按上述规则自动切换到现存邻近成果（并更新激活指针）；若一份都不存在，抛 `NoArtifactsError`；
- `readapt()` / `fallback()` 遇到一份都不存在时同样抛 `NoArtifactsError`；
- 已注册的 active 模型一份成果都没有时，新 `ModelManager` 初始化会抛 `NoArtifactsError`；
- 训练中模型尚无版本化成果属于正常状态，不触发该异常。

删除旧成果不会降低或重置计数器，也不会影响当前 active 文件仍存在时的预测。即使成果被全部删除，`registry.json` 中的计数器仍保留；因此“成果全没”不会被当成新模型重新从 v1 开始。

### 5.4 原子性与并发说明

- `registry.json`、训练缓冲区和成果文件均先写入同目录临时文件并 `fsync`，再 `os.replace` 做进程级原子替换；成果文件写入成功后才把它加入注册表 `committed_versions`。注册表写入失败会回滚本次内存状态并清理未提交的成果；若清理本身失败，该文件仍不在提交白名单中，不会参与任何选择（见 5.1）。
- 训练缓冲区的提交标记是 `training_samples`：启动时若缓冲区比已提交行数多，只取前 `training_samples` 行，多余尾部丢弃；若比已提交行数少或缺失，则抛 `StorageError`，避免把未提交样本当成成功数据。
- 同一 `storage_dir` 在**同一进程**同时只允许一个存活的 `ModelManager` 实例：`ModelManager.__init__` 会检查进程级路径占用，重复创建抛 `ModelManagerAlreadyOpenError`；需要模拟重启/重新打开时先对旧实例调用 `close()`。关闭后的旧实例在参数合法时读写/查询抛 `ModelManagerClosedError`（非法参数仍可能先触参数校验错误），`close()` 本身幂等。
- 同一 `ModelManager` 实例内部用可重入锁保护，可被同一进程的多个线程复用；`close()` 与正在进行的操作互斥，返回后不会再留下本实例的进行中写入。
- 本模块**不提供跨进程写锁**。部署时应保证一个存储目录只有一个写进程（或由上层串行化）；不要让多个进程同时写同一个目录。
- 加载 `.joblib` 使用 joblib/pickle 机制，只应加载本模块生成且受信任的本地文件；管理员不应把来源不明的文件放入 `artifacts/`。

## 6. 错误类型

业务异常均继承 `ModelLayerError`，定义在 `src/model_layer/errors.py` 并从包顶层导出：

| 异常 | 触发场景 |
|---|---|
| `InvalidSignatureError` | 签名不是非空 UTF-8 字符串 |
| `InvalidFeatureError` | 输入维度、类型、形状、有限值或特征维度不匹配 |
| `InvalidConfigError` / `InvalidContaminationError` | 超参数非法；污染率不在 `(0, 0.5]` |
| `InvalidVersionError` | `fallback` 的版本号不是正整数 |
| `ModelNotFoundError` | 用 `predict/get_model/...` 访问从未登记的签名（`process/observe` 会自动登记） |
| `ModelNotActiveError` | 训练中模型被预测、再适应或回退 |
| `ModelNotTrainingError` | 已激活模型被再次喂训练数据 |
| `ModelAlreadyActiveError` | 已激活模型再次 `promote()` |
| `InsufficientTrainingDataError` | 没有训练样本时 `promote()` |
| `ModelFitError` | 孤立森林拟合或算分失败 |
| `NoArtifactsError` | 已注册的 active 模型一份现存成果都没有，无法预测/再适应/回退/重启加载（正常训练期尚无成果不算） |
| `ArtifactLoadError` | 成果损坏、格式不对、sklearn 版本不匹配或文件内容与名称不符 |
| `RegistryError` | 设备-模型表损坏或字段非法 |
| `StorageError` | 持久化读写失败，或训练缓冲区缺失/短于注册表记录的已提交样本数 |
| `ModelManagerAlreadyOpenError` | 同一进程已有实例占用该 `storage_dir`（`StorageError` 子类） |
| `ModelManagerClosedError` | 使用已 `close()` 的实例（`StorageError` 子类） |
| `IncompatibleDependencyError` | 当前 scikit-learn 不是 1.9.1 |

损坏的成果不会被静默跳过（这与“文件被手动删除”不同）：加载时抛 `ArtifactLoadError`，以免把损坏文件误当作“版本不存在”而回退。

## 7. 文件清单与测试

```text
groups/model_layer/
├─ ASSET_MANIFEST.json           # 资产清单、版本、边界、入口、验证状态
├─ README.md                     # 设计与使用总说明（本文件）
├─ OWNERS.md                     # 本组资产归属和变更规则
├─ CHANGELOG.md                  # 版本记录
├─ pyproject.toml                # 本组独立可安装包配置（src 布局）
├─ .gitignore                    # 仅作用于本组子树
├─ src/model_layer/
│  ├─ __init__.py                # 公共导出
│  ├─ config.py                  # ModelConfig 与污染率校验
│  ├─ entities.py                # 公共结果/信息数据结构
│  ├─ errors.py                  # 异常层次
│  ├─ manager.py                 # 状态机、阈值、持久化实现
│  └─ py.typed
├─ tests/
│  ├─ __init__.py
│  └─ test_model_layer.py        # 核心行为与故障注入测试
└─ docs/
   ├─ LLM_INTEGRATION.md         # 其他小组 LLM 的对接/开发文档
   └─ SELF_AUDIT.md              # 自审计范围、证据、结论与残余风险
```

运行环境：本机 conda base 的 Python 3.12.2、scikit-learn 1.9.1、numpy 2.5.5、joblib 1.6.0。测试覆盖生命周期、特征校验、阈值公式、用 `fit` spy 验证再适应不重训森林、独立版本计数、回退持久化、重启加载、删除中间/当前/全部成果、训练缓冲区提交与恢复、写注册表/清理失败后的未提交成果隔离、损坏成果等场景。

在**本组目录**下运行（`tests` 会自动把 `src` 加入导入路径，无需先安装）：

```powershell
Set-Location 'E:\sub_101\groups\model_layer'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

**其他小组如何导入**：在本组目录执行 `python -m pip install -e . --no-deps --no-build-isolation` 做可编辑安装；或者由启动代码给 `sys.path` / `PYTHONPATH` 加入仓库的 `groups/model_layer/src`（相对于仓库根路径）。不要靠修改共享根目录来做导入。完整接入步骤见 [docs/LLM_INTEGRATION.md](docs/LLM_INTEGRATION.md)。

模型层不引入额外业务依赖，仅依赖标准库、numpy、joblib 与 scikit-learn。

## 8. 需求追踪

| `模型模块设计要求.txt` 要求 | 实现位置 |
|---|---|
| 使用 scikit-learn 1.9.1 的孤立森林 | `manager.py` 的 `_check_sklearn_version`、`IsolationForest(...)`、成果版本校验 |
| 维护设备-模型表，已训练过直接尝试加载成果 | `registry.json`、`ModelManager._load_active_models`、初始化流程 |
| 未见签名新建并进入运行时训练期，持续接收数据但不预测 | `process`、`observe`、`_observe_locked`；训练期 `predict` 抛 `ModelNotActiveError` |
| 可查看所有训练中模型，转正权限由上层管理 | `list_training_models`、`promote`；鉴权不在模型层 |
| 转正时调用一次再适应；支持手动/定时再适应 | `promote` 计算初始阈值并产出 v1；`readapt` 可供上层按钮/定时器随时调用 |
| 再适应只按历史数据计算并应用阈值 | `readapt`、`_calculate_threshold`、成果内 `history` |
| 向上层传递预测信息 | `PredictionBatch` / `PredictionRecord` 原始模型结果 |
| 每次再适应保存成果，版本实例 `设备签名_vN`，独立递增 | `_allocate_version`、`next_version`、`artifact_id`、`ActivationResult` |
| 重启为所有已激活模型加载当前成果 | `_load_active_models`；读取持久化的 `active_version`（包括 fallback 选择） |
| 允许 fallback 到较早成果，不主动删除 | `fallback`、旧成果不被修改；`list_artifacts` 只读 |
| 手动删除部分成果不报错，全部删完才报错 | `_available_versions`、`_select_existing_version`、`_resolve_active_payload_locked`、`NoArtifactsError` |

## 9. 明确留给上层的契约

- **特征工程**：完成时间对齐、缺失补全、量纲归一化、滑窗/窗口特征计算，并以固定列顺序传送数值特征矩阵；
- **权限**：只允许系统管理员/实验室管理员查看训练中模型和调用转正；其他接口的授权同样由上层完成；
- **充分性判断**：由管理员确认已有足够数据后调用 `promote()`；模型层不判断“异常期数据是否充分”；
- **业务输出**：根据 `anomaly_score` / `is_anomaly` 计算健康度评分、异常程度、告警级别、告警和工单；
- **调度**：在按钮或定时任务中调用 `readapt()`，并在模型回调/定时刷新时处理 `NoArtifactsError`；
- **持久化运维**：备份 `storage_dir`；建议在服务停止或上层加锁时手动清理成果文件；不要手改 `registry.json`。
