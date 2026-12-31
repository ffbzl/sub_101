# Changelog

本资产的对外接口与资产布局变更记录。版本号与 `pyproject.toml`、`model_layer.__version__`、`ASSET_MANIFEST.json` 保持一致。

## [0.3.0] - 2026-12-31（运行时样本入集、readapt 重训与有界滑动数据集）

### Changed（破坏性语义修订）

- **运行时输入进入训练集**：`active` 模型的 `predict()` / `process()` 在返回预测前把本次输入样本追加到该模型独立的持久化滑动训练数据集，并原子落盘。`PredictionBatch` 新增 `training_saved`：写盘失败时预测仍返回，但该标志为 `false` 并发出 `RuntimeWarning`。
- **`readapt()` 重新训练**：不再只重算阈值，而是基于“当前训练集 + 运行时追加样本”重新拟合 `IsolationForest`、重算阈值、重评反馈事件并生成新版本；不传 `contamination` 时沿用当前成果的 `fit_mode` 与污染率，显式传入时切到 `contains_anomalies`。反馈事件新增特征快照，重训时按新森林重新评分；旧事件可按 `sample_id` 回查数据集/反馈表补取特征。
- **有界数据集**：`ModelConfig` 新增 `dataset_capacity`（默认 `4096`，导出 `DEFAULT_DATASET_CAPACITY`）。训练期与激活后的滑动训练集都按先进先出淘汰最旧样本；样本 ID 使用单调递增的全局序号（`train:<fp>:<n>`），淘汰后不复用，旧 ID 越界返回 `UnknownSampleError`。训练期在注册表新增 `training_base_index`，激活后的数据集保存在 `datasets/<sha256>.npz`（含样本与 `base_index`）。
- **回退/删除自愈同步训练集**：`fallback()` 与“当前成果被删后就近切换”会把滑动训练集恢复为所选成果的 `history` 快照（含其 `history_base_index`）；之后 `readapt()` 从该快照继续。
- **格式升级**：registry `schema_version=4`、成果 `format_version=4`（新增 `history_base_index`，事件可带 `features`）；仍兼容读取 schema 1/2/3 与 format 1/2/3，旧成果 `history_base_index` 归一为 0。
- **公开字段**：`ModelInfo` 新增 `dataset_capacity`、`dataset_samples`、`dataset_evicted`、`pending_training_samples`；`ArtifactInfo` 新增 `history_base_index`。`ModelConfig.to_dict()` 新增 `dataset_capacity`，旧注册表缺失该字段时按默认 4096 读取。
- 资产版本升为 `0.3.0`，`feature_revision=2026-12-31`；模型层测试 57 项通过。

### Verified

- 模型层 57 项测试通过（新增：运行时样本重启持久化、readapt 实际调用 `fit` 并扩充历史、容量 FIFO 与 ID 不复用、训练期容量与 base 持久化、容量淘汰时注册表失败回滚、回退训练集快照、数据集损坏降级、预测写盘失败降级、旧反馈事件重评分）。

## [0.2.0] - 2026-12-30（训练期报错改为模型级拟合假设）

### Changed（破坏性语义修订）

- **训练期手动报错不再标记具体异常样本**：`declare_training_error(signature)` 只设置模型级 `dataset_has_anomalies=true`（管理员报告训练期设备出现过异常），不修改/追加训练样本，不保存 `training_anomaly_indices`、逐样本标签或有效掩码。
- **拟合假设分支**：未报告时 `fit(contamination="auto")` 并按“训练例为纯正常值”取 `threshold = nextafter(max(scores), +inf)`（全部训练样本判常）；已报告时 `fit(contamination=config.contamination)` 并按“训练例中有异常值”取 `quantile(scores, 1 - contamination)`。成果记录 `fit_mode`（`pure_normal` / `contains_anomalies`）。
- `readapt()` 不传 `contamination` 时保持当前成果的 `fit_mode`；显式传入污染率时切换到 `contains_anomalies` 分位校准。`fine_tune` 从当前 `fit_mode` 的基线重放反馈约束；`false_negative` 预测反馈不再置 `dataset_has_anomalies`。
- registry `schema_version=3`、成果 `format_version=3`：仍兼容读取 schema 1/2、format 1/2。旧 `training_anomaly_indices` / `history_anomaly_mask` 只折算为模型级含异常假设，新格式不再保存逐样本标签（兼容字段 `history_anomaly_mask` 恒为全 false）。
- `ModelInfo` / `ArtifactInfo` 新增 `fit_mode`；`TrainingAnomalyResult` 新增 `reported` / `newly_reported` / `fit_mode`，旧字段 `sample_id=None` / `newly_labeled=False` / `training_anomaly_count=0` 仅为兼容保留。`declare_training_error` 的旧 `sample_id` / `features` 参数被接受但完全忽略。
- 资产版本升为 `0.2.0`，`feature_revision=2026-12-30`；下游前端/数据获取/工单的版本断言与文档同步更新。

### Verified

- 模型层 49 项测试通过（新增：纯正常值拟合全训练样本判常、模型级报告不产生标签、旧选择器参数被忽略、旧 schema/format 迁移）。

## [0.1.1] - 2026-12-28（功能增量，版本号沿用 0.1.1）

> 这是**向后兼容的新增功能**。下游 `data_acquisition`/`frontend`/`work_order` 的现有测试精确断言 `model_layer.__version__ == "0.1.1"`，因此本轮不改变资产版本号；新增能力通过新增方法/字段、`AUTO_PROMOTE_AFTER_SECONDS`、`ASSET_MANIFEST.feature_revision="2026-12-28"` 与 CHANGELOG 识别。下一次破坏性变更再升版。

### Added

- **24 小时自动转正（懒触发）**：新 training 记录持久化 `auto_promote_at = 首次接收数据 + 86400s`；到期后下一次公开 API 调用/初始化自动拟合、校准阈值并转正为 `v1`（`promotion_mode="auto_24h"`）。无手动报错时数据集按全正常处理。手动报错不暂停、不重置 24h。
- **训练期手动异常声明**：`declare_training_error(signature, *, sample_id=None, features=None)`；训练回执新增 `sample_ids`，管理 `training_anomaly_indices`/`dataset_has_anomalies`；转正时在全部样本上拟合森林，阈值以未标异常历史的分位为基线，并保证所有标签异常 `score >= threshold`；成果保存 `history_anomaly_mask`。
- **前端反馈微调**：`FeedbackType`（`false_positive`/“正常值报错”、`false_negative`/“异常漏报”）、`fine_tune(signature, feedback_type, *, sample_id=None, features=None)`、`FineTuneResult`。预测记录新增 `sample_id`（含随机 generation token），模型层以有界持久查找表 `feedback/<sha256>.joblib`（默认每模型 512 条，`feedback_capacity` 可配）定位近期预测样本；也允许单条原始 `features`。假阳性抬高阈值到样本分数之上、假阴性降低阈值到样本分数；冲突反馈及显式反馈相对旧训练标签均以最新显式约束优先；每次调用新增成果版本、不重训森林。
- **反馈持久化**：成果新增 `feedback_events`，`readapt` 重放当前成果的标签/反馈约束，`fallback` 恢复版本自己的反馈快照；`dataset_has_anomalies` 为模型级累计标记。
- 新公共常量/错误/字段：`AUTO_PROMOTE_AFTER_SECONDS=86400`、`DEFAULT_FEEDBACK_CAPACITY=512`、`InvalidFeedbackTypeError`、`FeedbackRequestError`、`UnknownSampleError`、`FeedbackStoreError`；`ModelInfo` 新增自动转正/异常标签/反馈/转正方式字段，`TrainingAccepted`/`PredictionRecord`/`ArtifactInfo` 增加对应字段。
- 可控时钟 `ModelManager(..., clock=callable)`（返回带时区 `datetime`，测试/嵌入用）与 `feedback_capacity` 构造参数。

### Changed

- registry `schema_version=2`、成果 `format_version=2`；仍向后兼容读取 schema 1 / format 1 旧注册表与旧成果（旧成果归一化为全正常掩码、空反馈、`promotion_mode="legacy"`）。
- `promote` / `readapt` 的阈值计算纳入训练异常标签与反馈约束；`get_model`/`list_models` 在返回前触发 24h 到期自动转正并继续保留缺失成果自愈语义。
- README、LLM 对接文档、自审计、清单与 `.gitignore`（新增 `feedback/`）更新；新增前端接入说明（前端组仍需在自己的 `model_host` 与网关加白名单路由，本组未修改前端文件）。

### Fixed

- 反馈查找表加入随机 `generation` 标识：删除查找表并重启后不会从 1 复用旧 `sample_id`，旧回执 ID 只会 `UnknownSampleError`，不会误套到新样本。
- 单批预测超过 `feedback_capacity` 时保留该批全部记录的 ID，保证本次回执全部可反馈；下一次预测/重启后按容量裁剪并立即回写缩小容量的结果。
- `feedback/*.joblib` 损坏或写入失败不再阻断 `predict/process`：返回有效预测，`PredictionBatch.feedback_available=False`、`sample_id=None` 并发 `RuntimeWarning`；仅按**预测回执** `sample_id`（`pred:...`）调 `fine_tune` 抛 `FeedbackStoreError`（训练样本 ID `train:...` 查成果 `history`，`fine_tune(features=...)` 也不依赖该表，两者仍可用）。
- 畸形/超长训练 `sample_id` 统一抛 `UnknownSampleError`（不泄漏原生 `ValueError`）；`declare_training_error(features=...)` 对未登记签名抛 `ModelNotFoundError`，不自动登记，保持“仅 training”边界。

### Verified

- **47 个单元测试全部通过**（conda Python 3.12.2 / scikit-learn 1.9.1 / numpy 2.5.5 / joblib 1.6.0）。
- 跨组回归：`data_acquisition/tests/test_model_integration.py` 4/4、`work_order/tests/test_integration.py` 1/1 通过。
- wheel 构建、隔离目录安装/导入、`compileall`、Markdown 链接/清单检查与工作区烟测通过（见 `docs/SELF_AUDIT.md`）。

## [0.1.1] - 2026-12-25（初次集成安全补丁）

### Added

- 进程内存储目录独占：同一进程、同一 `storage_dir` 同时只允许一个存活的 `ModelManager`；重复创建抛 `ModelManagerAlreadyOpenError`，`close()` 幂等释放路径占用，关闭后调用抛 `ModelManagerClosedError`。
- `get_model()` / `list_models()` 对缺失的当前 active 成果先做“就近现存版本”解析并写回；全部缺失时返回空 `available_versions`、`threshold=None` / `contamination=None`。

### Changed

- 资产从共享根目录迁入 `groups/model_layer/`，源码改为 `src/model_layer/` 标准 src 布局；测试、文档、清单全部收拢到本组子树。
- `pyproject.toml` 的 Python 与依赖下限按 scikit-learn 1.9.1 的元数据校正为 `requires-python >=3.11`、`numpy>=1.24.1`、`joblib>=1.4.0`。
- 新增共享根目录的全局说明 `ASSET_MANAGEMENT_FOR_LLM.md`（项目级导航，不属于模型组代码资产）；完善清单/归属/对接/自审计文档。

### Verified

- 34 个单元测试通过；wheel 构建与隔离导入通过。

## [0.1.0] - 2026-12-25（初版）

### Added

- 基于 scikit-learn 1.9.1 `IsolationForest` 的独立模型底层：设备-模型表、运行时训练、转正、只重算阈值的再适应、原始预测结果、独立版本计数器、成果回退、重启恢复、手动删除“就近现存版本”解析。
- 持久化提交标记：`committed_versions` 成果提交白名单与 `training_samples` 训练样本提交计数；写失败时未提交成果/样本不会参与后续加载和选择。
- 32 项单元测试（生命周期、阈值、版本、回退、重启、删除、故障注入、异常包装）。
