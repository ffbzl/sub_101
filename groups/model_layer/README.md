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
| 再适应 | **在最新滑动训练数据集上重新拟合孤立森林并重算阈值**；训练集由转正历史 + 激活后运行时输入组成，容量有界、先进先出 |
| 预测输出 | 只返回原始模型结果：是否异常、异常分数、阈值、污染率、模型版本；健康度、告警级别由上层换算 |
| 回退与重启 | fallback 选中的版本会持久化，重启后加载这个当前激活版本，而不是无条件加载最大版本号 |
| 成果缺失 | 列表只展示现存成果；加载、回退或运行时发现当前成果缺失时选择“就近现存版本”；仅当该模型一份成果都不存在时才报错 |
| 24 小时自动转正 | 新签名首次接收数据起 24 小时内未主动转正，到期后由下一次公开 API 调用懒触发自动拟合/转正 `v1`；期间未报告训练期异常则按“训练例为纯正常值”拟合 |
| 训练期手动报错 | `declare_training_error(signature)` 是模型级声明：不选择、不标记具体异常样本；`dataset_has_anomalies=true` 表示管理员报告过训练期设备异常，转正拟合按“训练例中有异常值”处理；未报告则按“训练例为纯正常值”处理；不暂停、不重置 24 小时自动转正 |
| 前端反馈微调 | `fine_tune()` 接收“正常值报错（假阳性）”或“异常漏报（假阴性）”；只校正阈值、不重训森林，每次生成新版本；冲突反馈按时间顺序以最新约束为准 |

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

孤立森林**始终在全部训练样本上拟合树结构**；管理员是否手动报告训练期异常只改变拟合假设与阈值基线，不标记任何具体异常样本。本模块**不使用 sklearn 内置的 `predict()` / `decision_function()` 判定异常**，而是自行维护阈值：

```text
anomaly_score(x) = -IsolationForest.score_samples(x)      # 越大越异常

if 管理员报告过训练期异常（dataset_has_anomalies == true）:
    # 训练例中有异常值：允许约 contamination 比例的训练样本判异
    fit(contamination=config.contamination)
    threshold_base = numpy.quantile(全部训练样本的 anomaly_score,
                                    1 - contamination, method="linear")
else:
    # 训练例为纯正常值：训练样本全部视为正常
    fit(contamination="auto")
    threshold_base = numpy.nextafter(max(全部训练样本的 anomaly_score), +inf)

is_anomaly(x) = anomaly_score(x) >= threshold
```

- `contamination` 必须在 `(0, 0.5]` 内，默认 `0.05`。它只在“训练例中有异常值”假设下参与分位阈值，含义是预期异常比例；纯正常假设下不使用它计算阈值。
- 无反馈事件时，阈值就等于 `threshold_base`；存在预测反馈时在其上叠加第 3.8 节的约束；判定包含等号边界。
- 转正时拟合一次孤立森林并计算初始阈值，保存为 `v1`；成果记录当时的 `fit_mode`（`pure_normal` / `contains_anomalies`）。
- `readapt()` 会在最新滑动训练数据集上**重新拟合孤立森林**并重算阈值。训练集由当前成果的 `history` 与激活后每次 `predict/process` 收到的运行时输入组成；超过 `dataset_capacity` 后按先进先出淘汰最旧样本。不传 `contamination` 时保持当前成果的 `fit_mode`；显式传入 `contamination` 时按“训练例中有异常值”的分位假设校准，新值随新成果保存。每次调用仍生成新版本，旧成果不改写。
- `readapt()` 会重新施加**该成果自身记录**的预测反馈约束，并用新森林重评反馈样本的异常分数；不会因为再适应而丢掉已记录的反馈。要回到较早无约束状态，用 `fallback()` 切回相应旧版本（同时恢复该版本的训练集快照）。
- `anomaly_score` 是原始连续值，上层可以据此计算异常程度、健康度评分、告警等级；本模块不内置这些业务公式。

为什么使用 `score_samples`：它只依赖森林结构，阈值调整不需要动模型；而 `decision_function()` 会依赖拟合时的 `offset_`。最终判定始终使用上面自行计算的阈值。

## 3. 状态机与生命周期

设备-模型表内每个签名只有两种状态。

```text
从未见过 --process/observe(合法数据)--> training --promote() 或 24h 到期自动--> active
                                              ^                    |
                                              |                    |-- process/predict --> 原始预测
                                               |                    |-- readapt() -------> 新版本（保持 active）
                                               |                    |-- fine_tune() -----> 阈值微调新版本
                                              |                    `-- fallback(n) -----> 选中的旧成果（保持 active）
                                              `-- 不提供主动降回训练态
```

### 3.1 训练期

- `process(signature, X)` 或 `observe(signature, X)` 遇到未登记签名时，自动在设备-模型表中新建 `training` 记录，并把这次的数据作为首批训练样本。
- 训练期可以持续追加数据；每次调用先追加训练缓冲区，再以 `registry.json` 中的 `training_samples` 作为已提交样例行数。系统重启后训练中的设备仍保留已提交样本；写表失败前可能留在缓冲区尾部的行没有提交标记，重启时会被忽略。若注册表记录的已提交样本对应缓冲区缺失或行数变少，初始化会抛 `StorageError`，不静默丢历史。训练缓冲区同样受 `dataset_capacity` 限制：超出后淘汰最旧样本，`training_base_index` 记录首行绝对序号并持久化；训练样本 ID 形如 `train:<签名指纹>:<绝对序号>`，淘汰后序号不复用。
- 训练期**不参与对外预测**：`predict()` 会抛 `ModelNotActiveError`；`process()` 对训练期模型只会返回 `TrainingAccepted`，不会返回预测。
- 训练数据与模型内部的特征维度必须一致，错误维度不会修改原状态。
- 权限与业务上的充分性判断仍由上层负责；模型层只拒绝没有任何样本的转正。另有一条**时间规则**：首次接收数据起满 24 小时自动转正（见 3.6），不需要管理员点击 `promote()`。
- `TrainingAccepted` 的 `sample_ids` 是本批训练样本的反馈引用；`auto_promote_at` 是自动转正截止时间；`dataset_has_anomalies` 表示管理员是否已报告训练期设备异常（模型级，不指向任何具体样本）。

### 3.2 转正 `promote(signature)`

1. 校验模型处于 `training` 且已有样本（若目标模型已满 24 小时，本方法会先触发自动转正，再因已 active 抛 `ModelAlreadyActiveError`）；
2. 使用该模型创建时保存的配置在**全部训练样本**上拟合一次 `IsolationForest`；`dataset_has_anomalies=true` 时使用配置的 `contamination`，否则使用 `"auto"`；
3. 按拟合假设计算初始阈值（见 2.2、3.7）；
4. 将模型、校准历史、`history_base_index`、拟合假设 `fit_mode`（兼容字段 `history_anomaly_mask` 恒为全 false）、反馈事件列表、阈值、污染率、签名、版本、时间戳、`promotion_mode` 和 sklearn 版本写入新成果，并同步写入 `datasets/<sha256>.npz` 作为激活模型的滑动训练集；
5. 设备状态改为 `active`，当前激活版本设为新版本，独立版本计数器加一；
6. 训练缓冲区清除，历史样本与首行绝对序号随成果及滑动训练集保存；之后激活期的 `predict/process` 会把运行时输入追加进滑动训练集。

上层应只允许系统管理员/实验室管理员调用转正接口；模型层自身不判断角色。

### 3.3 再适应 `readapt(signature, *, contamination=None)`

- 仅对 `active` 模型有效；
- 取该模型的滑动训练数据集（当前成果 `history` 快照 + 激活后 `predict/process` 追加的运行时样本，超出 `dataset_capacity` 时先进先出淘汰）；
- 不传 `contamination` 时沿用当前成果的 `fit_mode` 与污染率；显式传入时按“训练例中有异常值”的分位假设校准。**重新拟合一棵新的 `IsolationForest`**，重算阈值，并用新森林重评该成果中反馈样本的异常分数后重放约束；生成一个**版本号更大的新成果**并设为当前激活版本；
- 拟合假设仍决定阈值公式：`pure_normal` 下重训后阈值仍高于全部训练样本分数，`contains_anomalies` 下取 `(1 - contamination)` 分位；如果运行时输入可能含异常样本，调用方应显式传 `contamination` 或让模型以 `contains_anomalies` 假设运行；
- 运行时样本写入失败时 `PredictionBatch.training_saved=False` 并发 `RuntimeWarning`，预测仍返回，但该批样本不进入训练集；
- 旧成果不修改、不删除，可用于回退；
- 手动按钮、定时调用由上层决定，本模块只提供同步方法，不调度定时器。

#### 3.3.1 长期运行的有界滑动训练集

长期运行的监测流如果每次预测都追加样本，训练集会无限增长，导致内存、落盘和 `readapt()` 拟合成本持续上升。本模块用以下规则把训练集**严格限制在 `ModelConfig.dataset_capacity` 行以内**（默认 `DEFAULT_DATASET_CAPACITY=4096`）：

- **训练期**：`observe/process` 追加后若超过容量，丢弃最旧的行；`training_base_index` 记录当前首行的全局序号，并随注册表持久化。`base_index=0` 时缓冲区仍为 `training/<sha>.npy`；发生 FIFO 淘汰后改用 `training/<sha>.b<base>.npy` 的新文件提交，注册表成功后再清理旧文件，保证注册表写失败/进程崩溃时旧缓冲区仍完整可读。训练回执中的 `sample_ids` 使用全局序号（`train:<指纹>:<n>`），被淘汰的 ID 立即失效且序号永不复用。
- **激活期**：转正时把训练历史写入 `datasets/<sha256>.npz`（`format_version=1`、`samples`、`base_index`、`artifact_version`）；每次 `predict/process` 把输入行追加到内存与磁盘上的滑动集，超过容量后从头部淘汰并推进 `base_index`。`ModelInfo.dataset_samples` 是当前窗口行数，`dataset_evicted` 是累计淘汰行数，`pending_training_samples` 是尚未进入当前激活成果的运行时样本数。`artifact_version` 用于检测“文件对应错误成果版本”的崩溃窗口：与当前激活版本不一致时按当前成果 `history` 重建。
- **采样策略**：确定性 FIFO 滑动窗口（保留最近 `dataset_capacity` 条）。它让模型跟随设备近期工况变化，且行为可复现、无随机子采样；代价是很久以前的历史会被遗忘，容量越大保留越长、内存/写盘成本越高。
- **成果快照**：每份成果仍保存它当时的完整 `history` 与 `history_base_index`（最多 `dataset_capacity` 行）。`fallback()` 或“当前成果被删后就近切换”会把滑动集恢复为该成果的快照；`readapt()` 在滑动集上重训，新成果的 `history` 就是新的训练集快照。
- **恢复与降级**：重启时从 `datasets/<sha>.npz` 恢复滑动集；文件缺失按当前成果 `history` 重建，文件损坏发 `RuntimeWarning` 并回退为当前成果 `history`（运行期追加但尚未重训的样本不恢复，既有成果与预测不受影响）。数据集写盘失败时 `predict/process` 仍返回预测，`PredictionBatch.training_saved=False` 并发 `RuntimeWarning`，内存滑动集不变。
- **清理边界**：所有版本化成果仍按既有策略不自动删除（每份最多 `dataset_capacity` 行，单份大小有界，但版本数量随 `promote/readapt/fine_tune` 调用增长）；`feedback/` 是独立的有界预测样本查找表。数据集文件不含逐样本标签，使用 `np.load(..., allow_pickle=False)` 读取。

### 3.4 回退 `fallback(signature, version)`

- 仅对 `active` 模型有效；
- `version` 是请求的目标版本号；目标成果被删除时不要求精确命中，按第 5 节的“就近现存版本”规则解析；
- 加载选中成果到运行时并设为 `active_version`，立即持久化该指针；同时把滑动训练集恢复为该成果的 `history`/`history_base_index` 快照（之后 `readapt()` 从该快照继续）；
- 不修改任何成果文件，不消费或重置版本计数器；之后 `readapt()` 仍生成更大的新版本号；
- 返回结果同时带 `requested_version`（请求值）和 `version`（实际解析值）。

### 3.5 设备-模型表与权限边界

设备-模型表落在存储目录的 `registry.json`（当前 `schema_version=4`，兼容读取 schema 1/2/3），包含签名、状态、特征维度、独立版本计数器 `next_version`、当前激活版本、已提交版本列表 `committed_versions`、已提交训练样本数 `training_samples`、训练缓冲区首行绝对序号 `training_base_index`、模型级 `dataset_has_anomalies`、自动转正截止时间 `auto_promote_at`、创建配置（含 `dataset_capacity`）和时间戳。新表不再保存 `training_anomaly_indices` 等逐样本标签；旧 schema 的该字段只在载入时折算为 `dataset_has_anomalies=true`，缺失的 `training_base_index`/`dataset_capacity` 分别按 0/4096 迁移。`committed_versions` 同时是成果提交标记：只有位于该列表且文件实际存在的版本才会被列表、加载、回退或版本号分配选中。`list_training_models()` 返回全部训练中模型；上层必须自行按角色限制对该列表、`promote()`、`fallback()`、`fine_tune()`、`declare_training_error()` 等接口的访问。模型层没有用户、会话或权限对象，也没有鉴权旁路。

### 3.6 24 小时自动转正（懒触发）

- 新 `training` 记录首次创建时记 `created_at`，并持久化 `auto_promote_at = created_at + 86400 秒`（`AUTO_PROMOTE_AFTER_SECONDS`）。手动报错不暂停、不重置该截止时间。
- 模型层没有后台线程；“自动”指到期后**下一次公开 API 调用**触发：`ModelManager` 初始化、`process/predict/get_model/list_models/list_training_models/list_artifacts/promote/readapt/fallback/fine_tune/declare_training_error` 都会先检查相应到期项。
- 对单签名调用只检查该签名；`list_models`/`list_training_models` 及初始化检查全部模型。前端原本每约 5 秒轮询 `list_models/get_model`，因此实际使用中会在到期后的下一次轮询完成自动转正。
- 到期前显式 `promote()` → 生成 `v1`，成果 `promotion_mode="manual"`。到期时尚未转正 → 自动生成 `v1`，`promotion_mode="auto_24h"`。自动转正之后再次显式 `promote()` 抛 `ModelAlreadyActiveError`。
- `process()` 在到期后第一次被调用时先在既有样本上完成自动转正，再对本次传入数据做预测（返回 `PredictionBatch`，而不是 `TrainingAccepted`）。
- 到期时没有训练样本不会自动转正（正常流程不会出现无样本的 training 记录）；后续积累样本后在下一次调用再判定。
- 自动转正同样只是拟合一次 `IsolationForest` 并按 2.2/3.7 的拟合假设计算阈值，不需要手动提供新数据或按钮。

### 3.7 训练期模型级异常报告与拟合假设

`declare_training_error(signature, *, sample_id=None, features=None) -> TrainingAnomalyResult`

- 仅**已登记的 `training` 模型**可报告（未知签名抛 `ModelNotFoundError`，不会借手动报错自动新建模型；已转正抛 `ModelNotTrainingError`）。设计语义只有模型级 `reportedError` 布尔量：

```text
if (reportedError)  Train_HasError()   # 训练例中有异常值
else                Train_NoError()    # 训练例为纯正常值
```

- **不标记具体异常样本**：不接收必需的 `sample_id`/`features`，不修改、不追加训练样本，不保存逐样本标签或掩码。旧参数 `sample_id`/`features` 仅为兼容旧调用方保留并被完全忽略（结果中的旧字段 `sample_id=None`、`newly_labeled=False`、`training_anomaly_count=0`）。
- 报告只把 `dataset_has_anomalies` 置为 `true` 并持久化，重复报告幂等（`newly_reported=False`）。该标记不会因回退或预测反馈变化。
- 转正时按下表选择拟合假设：

| 训练期管理员报告 | `fit_mode` | 森林拟合参数 | 初始阈值（在反馈约束之前） |
|---|---|---|---|
| 未报告 | `pure_normal` | `contamination="auto"` | `nextafter(max(all_scores), +inf)`：全部训练样本判常 |
| 已报告 | `contains_anomalies` | `contamination=config.contamination` | `quantile(all_scores, 1 - contamination)`：允许约 c 比例训练样本判异 |

  两种假设都在**全部样本**上拟合森林，区别只在“训练例中有异常值 / 纯正常值”的先验；`contamination` 只在含异常假设下用于分位阈值。`ModelInfo` / `ArtifactInfo` 提供 `fit_mode`；`ModelInfo` 仍提供兼容字段 `dataset_has_anomalies`、`training_anomaly_count`（恒 0）、`feedback_count`。
- 手动报告不暂停、不重置 24 小时自动转正期限。转正后不能再 `declare_training_error`；后续发现漏报用 `fine_tune(..., feedback_type="false_negative")`，训练样本 ID 在转正后仍可用于反馈查找。`fine_tune(false_negative)` 不改变 `dataset_has_anomalies`（训练期是否报告过异常）。

### 3.8 前端反馈微调 `fine_tune(...)`

`fine_tune(signature, feedback_type, *, sample_id=None, features=None) -> FineTuneResult`

- 仅 `active` 模型可用（如果恰在 24h 到期后调用，会先自动转正，再按 active 微调）。
- `feedback_type`：`FeedbackType.FALSE_POSITIVE` / `"false_positive"` / `"正常值报错"` 表示“该样本真实为正常但模型判成异常”；`FeedbackType.FALSE_NEGATIVE` / `"false_negative"` / `"异常漏报"` 表示“该样本真实为异常但模型判成正常”。
- 样本定位：优先使用预测回执 `PredictionRecord.sample_id`（或训练回执/历史索引的 `training sample_id`）；也允许直接传单条 `features`。两者都传时必须一致。未知/已从滚动窗口淘汰的 `sample_id` 抛 `UnknownSampleError`。
- **只做阈值校正，不重新拟合森林**：`fine_tune` 在当前激活成果上追加一条按提交顺序排列的反馈事件，并从当前 `fit_mode` 的基线阈值重新顺序应用全部约束：

```text
若 false_positive（正常值报错）: threshold = max(threshold, nextafter(score, +inf))
若 false_negative（异常漏报）: threshold = min(threshold, score)
```

  前者把阈值抬到该样本分数之上使其翻为正常；后者把阈值降到该样本分数处使其翻为异常。两类反馈冲突时**后提交的约束覆盖先前提到的冲突约束**（最新优先）。`FineTuneResult` 返回 `old_threshold/new_threshold/anomaly_score/applied/version/feedback_count/...`。
- 每次调用都保存一份新的版本化成果（即使 `applied=False`），旧成果不改；`fallback()` 可回退。`feedback_events` 保存在成果里，所以后续 `readapt()` 会重放该成果记录的反馈约束；`fallback()` 切回较早成果时，使用的也是该成果自己的反馈列表与 `fit_mode`。`dataset_has_anomalies` 是模型级累计报告标记，不会因回退或反馈变为 false。
- **优先级**：`fine_tune` 是比训练期拟合假设更新的显式样本反馈。连续反馈冲突时最新优先；`false_positive` 可把阈值抬到样本分数之上，`false_negative` 可降到样本分数处。要恢复较早约束，`fallback()` 到引入冲突反馈之前的版本。
- 预测回执新增可定位信息：`PredictionRecord.sample_id`（`to_dict()` 中每个 prediction 带 `sample_id`），训练回执 `TrainingAccepted.sample_ids`。模型层用独立滚动查找表 `feedback/<sha256>.joblib` 保存近期预测特征：文件内持久化随机 `generation`、`next_seq`、`records`，`sample_id` 形如 `pred:<signature fingerprint>:<generation>:<seq>`。
- **删除/重建查找表不会复用旧 ID**：表文件被删后重启会生成全新 `generation`，旧回执 `sample_id` 只能得到 `UnknownSampleError`，不会指向新样本；同一 generation 内 `next_seq` 单调且持久化。默认每模型容量 `DEFAULT_FEEDBACK_CAPACITY=512`，可传 `ModelManager(..., feedback_capacity=N)`。为保障“回执可反馈”，**当前一次预测批次超过容量时整批 ID 都保留**（可暂时大于配置）；下一次小批量预测/重启加载会按配置容量裁剪，先进先出淘汰。超窗口旧 ID 抛 `UnknownSampleError`。
- `predict()` / active 的 `process()` 会尽力写这张辅助查找表。若表损坏或写入失败，**核心预测仍正常返回**：本次 `PredictionBatch.feedback_available=False`、每行 `sample_id=None`，并发 `RuntimeWarning`；此时按**预测回执** `sample_id`（`pred:...`）调 `fine_tune` 会抛 `FeedbackStoreError`。训练样本 ID（`train:...`）查的是成果 `history`，不读这张表；`fine_tune(features=...)` 也不依赖它，二者仍可调整阈值。

## 4. 公共接口

入口均为 `model_layer.ModelManager`（实现位于 `src/model_layer/manager.py`）。

| 方法 | 适用状态 | 作用 |
|---|---|---|
| `process(signature, features)` | 任意 | 运行统一入口：到期先自动转正；未知或训练中 -> 接收训练数据，返回 `TrainingAccepted`；已激活 -> 返回 `PredictionBatch`（把输入追加进滑动训练集，并尽力写反馈查找表） |
| `observe(signature, features)` | 未知/训练中 | 显式追加训练数据；已激活模型调用会抛 `ModelNotTrainingError` |
| `predict(signature, features)` | 仅 active | 仅预测，不登记未知签名、不生成新版本；把输入追加进滑动训练集（写盘失败时 `training_saved=False` 并 warning）；会写近期反馈样本查找表（失败时 `sample_id=None`/`feedback_available=False` 并 warning）；当前成果被删时按就近规则切换并恢复训练集快照 |
| `promote(signature)` | training | 转正并生成第一份成果，返回 `ActivationResult` |
| `readapt(signature, *, contamination=None)` | active | 在最新滑动训练集上重新拟合孤立森林、重算阈值并生成下一版本，返回 `ActivationResult` |
| `fallback(signature, version)` | active | 回退/切换至最近的现存成果，返回 `ActivationResult` |
| `declare_training_error(signature, *, sample_id=None, features=None)` | training | 训练期模型级报错：只设置“训练例含异常值”假设，不标记具体样本；返回 `TrainingAnomalyResult`；不暂停 24h 自动转正。旧选择器参数兼容保留但被忽略 |
| `fine_tune(signature, feedback_type, *, sample_id=None, features=None)` | active | 前端反馈“正常值报错/异常漏报”：只校正阈值，保存新版本，返回 `FineTuneResult` |
| `list_training_models()` | 任意 | 列出全部训练中模型（权限由上层限制） |
| `list_models(status=None)` | 任意 | 查看全部设备-模型；可按 `training` / `active` 过滤 |
| `get_model(signature)` | 任意 | 查看单个模型的状态、样本数、版本、自动转正截止/剩余时间、数据异常标记、当前阈值等 |
| `list_artifacts(signature)` | 任意（通常先转正） | 只列出磁盘上实际存在的成果元数据，缺失版本自动被忽略 |
| `close()` | 任意 | 释放本进程对该 `storage_dir` 的独占；幂等。关闭后旧实例不可再用 |

返回数据结构：

- `TrainingAccepted`：`signature`、`accepted_count`、`total_samples`、`feature_dim`、`auto_promote_at`、`dataset_has_anomalies`、`sample_ids`；
- `PredictionBatch`：`signature`、`model_version`、`artifact_id`、`threshold`、`contamination`、`predictions`、`feedback_available`（false 时 `sample_id` 全为 None）、`training_saved`（本次输入是否成功写入滑动训练集）；
- 每个 `PredictionRecord`：`is_anomaly`（bool）、`anomaly_score`（float）、`sample_id`（可用于 `fine_tune`；反馈查找表不可用时为 None）；
- `ActivationResult`：`signature`、`version`、`previous_version`、`requested_version`、`threshold`、`contamination`、`artifact_id`、`created_at`；
- `FineTuneResult`：`feedback_type`、`sample_id`、`old_threshold`、`new_threshold`、`anomaly_score`、`applied`、`version`、`previous_version`、`feedback_count`、`dataset_has_anomalies`、`artifact_id`、`created_at`；
- `TrainingAnomalyResult`：`reported`、`newly_reported`、`total_samples`、`dataset_has_anomalies`、`fit_mode`、`auto_promote_at`；兼容旧字段 `sample_id=None`、`newly_labeled=False`、`training_anomaly_count=0`；
- `ModelInfo` / `ArtifactInfo`：设备表项与成果元数据，均有 `to_dict()` 可转为普通 Python 字典供上层 JSON 返回；`ModelInfo` 还带 `dataset_capacity`/`dataset_samples`/`dataset_evicted`/`pending_training_samples`，`ArtifactInfo` 带 `history_base_index`。

所有结果对象都是冻结 dataclass；`TrainingAccepted`、`PredictionBatch`、`PredictionRecord`、`ActivationResult`、`FineTuneResult`、`TrainingAnomalyResult`、`ModelInfo`、`ArtifactInfo` 均提供 `to_dict()`，输出可被 `json.dumps` 序列化的普通类型。`ModelInfo` 提供 `auto_promote_at`、`auto_promote_remaining_seconds`、`dataset_has_anomalies`、`training_anomaly_count`（恒 0 的兼容字段）、`feedback_count`、`promotion_mode`、`fit_mode`；`ArtifactInfo` 提供 `training_anomaly_count`（恒 0 的兼容字段）、`feedback_count`、`promotion_mode`、`fit_mode`。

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

# 把激活后收到的输入加入滑动训练集后，重新训练并保存 v2。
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

### 4.2 自动转正、训练报错与前端反馈示例

```python
from datetime import datetime, timezone
from model_layer import FeedbackType, ModelManager, TrainingAccepted

# 测试/嵌入可用可注入时钟确定性地验证 24h；生产不传 clock，使用真实 UTC 时间。
manager = ModelManager(store_dir)
accepted = manager.process(signature, X_train)          # 新签名 -> TrainingAccepted
assert isinstance(accepted, TrainingAccepted)
print(accepted.auto_promote_at, accepted.sample_ids[:2])

# 训练期手动报错：模型级报告训练期出现过设备异常，不标记任何具体样本。
# 报告后转正拟合按“训练例中有异常值”；不报告则按“训练例为纯正常值”。
declared = manager.declare_training_error(signature)
print(declared.reported, declared.newly_reported, declared.fit_mode)
print(declared.dataset_has_anomalies, manager.get_model(signature).fit_mode)

# 实际产品里前端约每 5 秒轮询 list_models/get_model；到期第一次调用会自动转 v1。
# 无需管理员点击 promote；到期后 get_model 返回 active、promotion_mode="auto_24h"。
info = manager.get_model(signature)
print(info.status, info.auto_promote_at, info.auto_promote_remaining_seconds)

# 模型 active 后，对一次预测回执逐条反馈：
batch = manager.predict(signature, X_train[:20])
for record in batch.predictions:
    if record.is_anomaly:
        # 前端点“正常值报错”：这个样本被误判为异常，抬高阈值使该样本翻回正常。
        result = manager.fine_tune(
            signature, FeedbackType.FALSE_POSITIVE, sample_id=record.sample_id
        )
        print(result.version, result.old_threshold, result.new_threshold)
    elif record.sample_id:
        # 前端点“异常漏报”：这个样本其实异常但被漏掉，降低阈值使该样本翻为异常。
        result = manager.fine_tune(
            signature, "异常漏报", sample_id=record.sample_id
        )
```

前端拿不到原始特征时只需回传 `sample_id`；训练回执的 `TrainingAccepted.sample_ids` 与预测记录
`PredictionRecord.sample_id` 都会进入各自的 `to_dict()`。只受信任的离线调用方可以改用 `features=`。
更完整的前端接线见 [docs/LLM_INTEGRATION.md](docs/LLM_INTEGRATION.md) 第 5–6 节。

## 5. 成果、版本与持久化

### 5.1 逻辑签名与物理位置

每个模型有**独立**的持久化计数器 `next_version`，从 1 开始。每次 `promote()`、`readapt()` 或 `fine_tune()` 生成一份成果时取得当前计数器值，成功后计数器变为 `version + 1`；正常路径不跳号、不复用。逻辑成果名为：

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
├─ datasets/
│  └─ <sha256(签名)>.npz                     # 激活模型的滑动训练集（samples + base_index）
├─ training/
│  └─ <sha256(签名)>.npy                     # 仅训练中模型的内部样本缓冲区（同样按容量裁剪）
└─ feedback/
   └─ <sha256(签名)>.joblib                  # 近期预测样本的 sample_id → 特征查找表（有界滚动）
```

物理目录/文件使用 SHA-256 摘要和纯版本文件名，不把任意设备签名字符直接拼接进路径，因此中文、空格、斜杠、Windows 保留名等都不会造成路径冲突或穿越。对上层和人工查看始终使用可读的 `artifact_id`、`ArtifactInfo.path` 与 `registry.json`。

每份 `.joblib` 成果是一个不可变快照，包含：

- 格式版本、签名、版本号、`artifact_id`、创建时间；
- scikit-learn 版本（固定校验 1.9.1）；
- 拟合好的 `IsolationForest`；
- 校准历史样本 `history` 及其形状、首行全局序号 `history_base_index`；
- 阈值、污染率；
- 拟合假设 `fit_mode`（`pure_normal` / `contains_anomalies`）；兼容字段 `history_anomaly_mask`（bool，长度=训练样本数，新格式恒为全 false）；
- 按提交顺序排列的 `feedback_events`（反馈类型、样本分数、sample_id、提交时间，以及新格式附带的特征快照 `features`）；
- `promotion_mode`（`manual` / `auto_24h`；从 v0.1.1 旧格式读取的为 `legacy`）。

当前成果格式为 `format_version=4`，仍兼容读取 `format_version=1/2/3` 的旧成果：旧成果按“含异常值”分位假设、无反馈、`promotion_mode="legacy"`（format 1）载入；旧 format 2 中的逐样本标签只折算为模型级含异常假设，不再保留下标；旧格式缺失 `history_base_index` 按 0 处理。对旧成果执行 `readapt()` 会生成 format 4 的新成果。`registry.json` 当前 `schema_version=4`，仍兼容读取 schema 1/2/3；旧条目会从 `created_at` 推导 24 小时截止时间，旧 `training_anomaly_indices` 只折算为 `dataset_has_anomalies`，缺失的 `training_base_index` 按 0 处理。`datasets/<sha256>.npz` 是滑动训练集；`feedback/<sha256>.joblib` 是辅助查找表（内部 `format_version=1`）；删掉后可从后续预测重建，但旧 `sample_id` 不会恢复。

`registry.json` 的 `committed_versions` 是成果的提交白名单。成果先写入临时文件并替换到最终路径，随后注册表把它加入 `committed_versions`。若写注册表失败且连清理失败（例如文件被锁），残留的 `.joblib` 不在白名单中，`list_artifacts()`、加载、回退、重启恢复和版本号分配都不会选中它；失败调用会抛 `StorageError`，清理失败还会发 `RuntimeWarning`。重试保存时会复用被回滚的版本号并覆盖这个未提交文件。

### 5.2 重启恢复

`ModelManager(storage_dir)` 初始化时：

1. 读取 `registry.json`（当前 schema 4，兼容 schema 1/2/3）并校验格式；
2. 为训练中模型恢复训练缓冲区；
3. 为**每一个** `active` 模型从磁盘加载当前激活成果，并恢复其滑动训练集（`datasets/<sha>.npz`；缺失按当前成果 `history` 重建，损坏发 warning 后回退为当前成果 `history`）；
4. 若当前激活版本已被管理员删除，就先按“就近现存版本”解析，再加载并把解析后的 `active_version` 写回注册表。
5. 检查所有 training 模型是否已满 24 小时：到期的立即按第 3.6/3.7 节自动转正（因此旧版本留下的 training 模型也可能在首次升级启动时自动 active）。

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

- `registry.json`、训练缓冲区、预测反馈查找表和成果文件均先写入同目录临时文件并 `fsync`，再 `os.replace` 做进程级原子替换；成果文件写入成功后才把它加入注册表 `committed_versions`。注册表写入失败会回滚本次内存状态并清理未提交的成果；若清理本身失败，该文件仍不在提交白名单中，不会参与任何选择（见 5.1）。
- 训练缓冲区的提交标记是 `training_samples`：启动时若缓冲区比已提交行数多，只取前 `training_samples` 行，多余尾部丢弃；若比已提交行数少或缺失，则抛 `StorageError`，避免把未提交样本当成成功数据。
- 同一 `storage_dir` 在**同一进程**同时只允许一个存活的 `ModelManager` 实例：`ModelManager.__init__` 会检查进程级路径占用，重复创建抛 `ModelManagerAlreadyOpenError`；需要模拟重启/重新打开时先对旧实例调用 `close()`。关闭后的旧实例在参数合法时读写/查询抛 `ModelManagerClosedError`（非法参数仍可能先触参数校验错误），`close()` 本身幂等。
- 同一 `ModelManager` 实例内部用可重入锁保护，可被同一进程的多个线程复用；`close()` 与正在进行的操作互斥，返回后不会再留下本实例的进行中写入。
- 本模块**不提供跨进程写锁**。部署时应保证一个存储目录只有一个写进程（或由上层串行化）；不要让多个进程同时写同一个目录。
- 加载 `.joblib` 使用 joblib/pickle 机制，只应加载本模块生成且受信任的本地文件；管理员不应把来源不明的文件放入 `artifacts/`。
- 每个 `ModelManager` 的 `feedback_capacity`（默认 512）只限制**反馈定位窗口**；训练样本上限由 `ModelConfig.dataset_capacity`（默认 4096）限制，**不限制**成果版本数量。`feedback/*.joblib` 是可重建的辅助查找表（含随机 generation、序号、近期记录）；被删除/重建后旧 `sample_id` 永久失效（`UnknownSampleError`），损坏时按**预测回执** `sample_id` 反馈得 `FeedbackStoreError`（训练样本 ID 查滑动训练集，不受辅助表影响），但 `predict/process` 会降级返回有效分数并设 `feedback_available=False`，不影响已保存成果与历史标签。

## 6. 错误类型

业务异常均继承 `ModelLayerError`，定义在 `src/model_layer/errors.py` 并从包顶层导出：

| 异常 | 触发场景 |
|---|---|
| `InvalidSignatureError` | 签名不是非空 UTF-8 字符串 |
| `InvalidFeatureError` | 输入维度、类型、形状、有限值或特征维度不匹配 |
| `InvalidConfigError` / `InvalidContaminationError` | 超参数非法；污染率不在 `(0, 0.5]` |
| `InvalidFeedbackTypeError` | `fine_tune` 反馈类型不是 `false_positive`/`false_negative`（或中文别名） |
| `FeedbackRequestError` | 反馈定位参数缺失/多余/不匹配、批量超过一条等 |
| `UnknownSampleError` | `sample_id` 不存在、已过反馈窗口或不属于该模型 |
| `FeedbackStoreError` | 预测反馈查找表损坏/不可读导致按**预测回执** `sample_id`（`pred:...`）反馈失败（`StorageError` 子类）；训练样本 ID 路径不读此表；`predict/process` 会降级而不抛它 |
| `InvalidVersionError` | `fallback` 的版本号不是正整数 |
| `ModelNotFoundError` | 用 `predict/get_model/...` 访问从未登记的签名（`process/observe` 会自动登记） |
| `ModelNotActiveError` | 训练中（未到期）模型被预测、再适应、回退或 `fine_tune` |
| `ModelNotTrainingError` | 已激活模型被再次喂训练数据或 `declare_training_error` |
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

运行环境：本机 conda base 的 Python 3.12.2、scikit-learn 1.9.1、numpy 2.5.5、joblib 1.6.0。**57 项测试**覆盖：生命周期/特征校验/阈值公式/版本/回退/重启/删除/故障注入/旧格式兼容、24h 精确到期自动转正、查询/启动懒触发、训练例纯正常值拟合、模型级训练异常报告、假阳性/假阴性阈值校正、反馈冲突最新优先、反馈 sample_id generation/窗口/整批保留/删除不复用/损坏降级，以及 **运行时样本入训练集、readapt 重新拟合、`dataset_capacity` FIFO 有界滑动集与序号不复用、训练期容量持久化与失败回滚、回退恢复训练集快照、数据集损坏/写盘失败降级、旧反馈事件重评分**。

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
| 新模型 24 小时无手动报错自动视为已训练，期间未报错数据视为正常 | `_auto_promote_due_locked`、`_promote_locked`、`auto_promote_at`；未报告 → `fit_mode="pure_normal"`，阈值高于全部训练样本分数 |
| 手动报告训练期设备异常时不标记具体异常样本，拟合基于“训练例中有异常值”；未报告基于“训练例为纯正常值” | `declare_training_error` 只设置 `dataset_has_anomalies`；`_promote_locked` 在 `contains_anomalies` / `pure_normal` 两种拟合假设间分支；成果记录 `fit_mode`，不再保存逐样本异常标签 |
| 前端可反馈“正常值报错/异常漏报”，模型层对应调整 | `FineTuneResult`、`FeedbackType`、`fine_tune`、`feedback_events`、阈值约束顺序重放；只改阈值、不重训、每次新版本 |
| 运行时输入样本保存进训练集，`readapt()` 基于最新训练集重新训练 | `predict/process` -> `_record_runtime_samples_locked`、`datasets/*.npz`、`readapt()` -> `_fit_isolation_forest`、反馈重评分 |
| 长期运行训练集不无限扩张 | `ModelConfig.dataset_capacity`、训练期/激活期 FIFO 淘汰、`training_base_index`/`history_base_index`、样本 ID 全局序号不复用 |

## 9. 明确留给上层的契约

- **特征工程**：完成时间对齐、缺失补全、量纲归一化、滑窗/窗口特征计算，并以固定列顺序传送数值特征矩阵；
- **权限**：只允许系统管理员/实验室管理员查看训练中模型和调用转正；其他接口的授权同样由上层完成；
- **充分性判断**：由管理员确认已有足够数据后调用 `promote()`；模型层不判断“异常期数据是否充分”；
- **业务输出**：根据 `anomaly_score` / `is_anomaly` 计算健康度评分、异常程度、告警级别、告警和工单；
- **训练/反馈权限与入口**：是否允许 `declare_training_error` / `fine_tune` 由上层鉴权；前端需要把自己的反馈按钮接到模型层新增方法（模型层不直接改前端代码）。
- **反馈样本引用**：前端/数据获取从 `TrainingAccepted.sample_ids` 与 `PredictionRecord.sample_id` 取 ID 并原样回传；上层不得把 `sample_id` 当敏感数据外泄或另造同形 ID。
- **调度**：在按钮或定时任务中调用 `readapt()`，并在模型回调/定时刷新时处理 `NoArtifactsError`；
- **持久化运维**：备份 `storage_dir`；建议在服务停止或上层加锁时手动清理成果文件；不要手改 `registry.json`。
