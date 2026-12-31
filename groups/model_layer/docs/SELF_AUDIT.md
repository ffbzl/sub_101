# 模型层小组资产自审计报告

| 项目 | 内容 |
|---|---|
| 审计日期 | 2026-12-31（Asia/Shanghai）；上一版 2026-12-30 |
| 资产 | `groups/model_layer/` |
| 资产/契约版本 | `0.3.0`；`feature_revision = 2026-12-31` |
| 审计执行 | 模型层小组（自审计） |
| 审计范围 | 原模型需求 + 24h 自动转正/反馈微调 + 训练期模型级异常报告 + 2026-12-31 运行时输入入训练集、`readapt()` 重训与有界滑动数据集；状态/版本不变量、持久化/迁移、测试有效性、打包、资产边界、文档一致性、跨组回归 |
| 审计结论 | **通过（在本文声明的职责边界与验证环境内）**；`status = ready_for_integration` |

> 本报告证明模型底层实现与契约的正确性，不保证真实数据上的异常检测统计效果。阈值微调是基于前端标签的阈值校正，不是用有监督数据重新训练模型。

> **2026-12-31 修订生效说明**：本报告第 2–6 节保留此前审计记录，其中“`readapt` 只重算阈值/不重训”等描述已被 0.3.0 取代；当前语义以 `README.md`、`docs/LLM_INTEGRATION.md`、`CHANGELOG.md [0.3.0]` 与第 7 节为准：激活后的 `predict/process` 输入进入有界滑动训练集，`readapt()` 在该数据集上重新拟合森林并重评反馈；`ModelConfig.dataset_capacity` 默认 4096、FIFO 淘汰、样本序号不复用；成果 `format_version=4`、registry `schema_version=4`，兼容读取旧格式。

## 1. 审计基准与边界

### 1.1 需求与共享输入

共享输入只读；本组未修改它们。2026-12-28 项目所有者更新了 `模型模块设计要求.txt`（增加第 12 行协作提示，哈希较 2026-12-25 变化）；24h 自动转正/反馈微调的新功能需求来自 2026-12-28 的用户消息，不在该需求文本中。

| 共享输入 | SHA-256（2026-12-28 核对） |
|---|---|
| `选题.docx` | `FE785E1F207DB21605E55F34A5D4B9844DB7F71185A18E97E92471CB9D796518` |
| `模型模块设计要求.txt` | `0ED8A085BA9DF5A5B959E87F35E9C8AD342B53CE01DBE3E26F14640D49F39246` |
| `.gitattributes` | `1A1DBE176BC233B499D35A57DB7513F2941C99AB9759F177830C9149BE99005B` |

### 1.2 写入边界

- 本组源码、测试、文档、清单全部在 `groups/model_layer/`；本资产常规写入边界为 `groups/model_layer/**`。
- 共享根目录的 `ASSET_MANAGEMENT_FOR_LLM.md` 是项目级共享导航（非本组代码资产，先前经用户要求创建）；本次按“更新文档”同步了其中模型组当前状态行。未修改其他小组资产或项目原始资料。
- 运行时 `storage_dir` 不属于源码资产；测试全部用系统临时目录，不在仓库生成模型成果、训练数据或反馈查找表。

### 1.3 验证环境

```text
Python       3.12.2 (conda base: C:\Users\ffbzl\miniconda3\python.exe)
scikit-learn 1.9.1
numpy        2.5.5
joblib       1.6.0
```

包装声明：Python `>=3.11`，`scikit-learn==1.9.1`，`numpy>=1.24.1`，`joblib>=1.4.0`。

## 2. 需求追踪与不变量

### 2.1 原有模型底层需求（保持）

| 要求 | 实现与测试证据 |
|---|---|
| 使用 scikit-learn 1.9.1 孤立森林 | 启动硬校验 `_check_sklearn_version`；成果记录/校验 sklearn 版本；`test_promote_fits_sklearn_isolation_forest_and_saves_v1` |
| 设备-模型表、加载现有成果 | `registry.json`（schema2，兼容 schema1）+ 初始化加载；`test_restart_does_not_retrain_active_model`、`test_legacy_v1_registry_and_artifact_still_load_and_can_readapt` |
| 新签名进入 training、持续收数据、不预测 | `process/observe` 自动登记；training `predict` 抛 `ModelNotActiveError`；`test_new_signature_enters_runtime_training_and_cannot_predict`、`test_training_buffer_survives_restart_and_can_be_promoted_later` |
| 列出训练中模型、权限上层管理 | `list_training_models`/`list_models(status="training")`；模型层无角色逻辑；文档明确上层鉴权 |
| 转正接口、初始阈值、再适应只重算阈值 | `promote/_promote_locked`、`readapt`；`test_readapt_recomputes_threshold_only_and_increments_versions` 用 `IsolationForest.fit` spy + 树结构断言验证不重训 |
| 原始预测信息 | `PredictionBatch/PredictionRecord`；`test_prediction_scores_and_threshold_have_documented_orientation` |
| 独立递增版本、每次再适应保存成果 | `next_version`、`artifact_id = f"{signature}_v{version}"`、`committed_versions`；`test_counters_are_independent_per_model`、失败回滚测试 |
| 重启加载当前 active、fallback 持久化 | `_load_active_models`、`fallback`；`test_fallback_switches_artifact_and_restart_keeps_that_version` 等 |
| 管理员删部分成果不报错、全删才报错 | `_select_existing_version`、`_resolve_active_payload_locked`、`NoArtifactsError`；删除/查询/重启相关测试 |
| 写失败不污染状态 | `training_samples` 提交计数 + `committed_versions` 白名单 + 回滚 + warning；故障注入测试 |
| 同进程路径独占、关闭 | `_PATH_OWNERS` + `close()`；`test_one_live_manager_per_storage_dir_per_process_and_close` |

### 2.2 2026-12-28 新增口径与实现

已向用户确认：24h 到期即使有手动报错仍自动转正并按异常标签校准；反馈可用回执 `sample_id` 和可选原始 `features`；微调只做阈值校正并生成新版本，冲突反馈以最新约束为准。

| 新要求/已确认口径 | 实现与精确语义 | 测试证据 |
|---|---|---|
| 新模型 24h 无手动报错自动视为已训练 | 首次接收数据记 `created_at`，持久化 `auto_promote_at=created_at+86400s`。到期后首次公开 API 调用/初始化懒触发 `_auto_promote_due_locked` → `_promote_locked(promotion_mode="auto_24h")`。无报错时标签掩码全 false，数据集全正常。 | `test_auto_promotes_after_24_hours_as_clean_dataset_without_manual_promote`、`test_auto_promotion_is_lazy_triggered_by_queries_and_startup` |
| 24h 内/边界行为正确 | 23:59:59 仍 training，`predict` 抛 `ModelNotActiveError`；恰好到期下一次 `process` 自动转 `v1` 并返回本批预测；到期后 `get_model.promotion_mode=="auto_24h"`；手动提前 `promote` 为 `manual`。 | 同上（fake clock 精确到秒） |
| 训练期手动报告设备异常时不标记具体异常样本；报告后拟合基于训练例含异常值，未报告基于训练例纯正常值 | **0.2.0**：`declare_training_error(signature)` 仅设置模型级 `dataset_has_anomalies=true`（幂等），不读写具体样本或标签；旧 `sample_id`/`features` 参数被忽略。转正时 `contains_anomalies` 分支 `fit(contamination=c)` + 全历史 `(1-c)` 分位；`pure_normal` 分支 `fit(contamination="auto")` + `nextafter(max(scores),+inf)`；`fit_mode` 存入成果，不保存逐样本掩码。不暂停/重置 24h，到期仍自动转正。 | `test_clean_training_fit_assumes_pure_normal_values`、`test_training_error_report_switches_fit_to_contains_anomalies_without_labels`、`test_auto_promotes_after_24_hours_as_clean_dataset_without_manual_promote` |
| 为前端提供“正常值报错/异常漏报”微调接口 | `fine_tune(signature, feedback_type, *, sample_id=None, features=None) -> FineTuneResult`；假阳性（`false_positive`/“正常值报错”）将阈值抬到 `nextafter(score,+inf)` 之上，假阴性（`false_negative`/“异常漏报”）将阈值降到该 sample 分数；不重训森林；每次生成新版本。 | `test_false_positive_raises_threshold_above_sample_score_and_persists`、`test_false_negative_lowers_threshold_to_score_and_marks_dataset_anomalous`、`test_raw_feature_feedback_and_training_sample_ids_after_promotion` |
| 冲突反馈最近优先 | 在成果 `feedback_events` 中按调用顺序存约束；`_calculate_threshold` 对事件顺序重放：FP=max(...)，FN=min(...)，后提交者可覆盖先前冲突。 | `test_conflicting_feedback_latest_wins_and_readapt_and_fallback_keep_snapshots` |
| 反馈可定位到具体样本 | 训练回执 `TrainingAccepted.sample_ids`；预测记录 `PredictionRecord.sample_id`；`to_dict` 原样传给数据获取事件、前端可读。近期预测特征保存在 `feedback/<sha256>.joblib`（随机 generation + next_seq + records），有界 FIFO，默认512可配 `feedback_capacity`。删除表→重启→新 generation 使旧 ID 永久失效；单批超容量同批全保留；表损坏/不可写时 predict/process 降级 `feedback_available=False`/`sample_id=None` 仍返回有效分数并 warning。 | 预测字段断言；`test_feedback_sample_table_keeps_current_batch_then_applies_capacity`、`test_deleting_feedback_store_never_reuses_old_sample_ids`、`test_corrupt_feedback_store_degrades_prediction_without_blocking_core_result` |
| 反馈与版本兼容 | 每次 `fine_tune` 保存 format3 成果（含 `fit_mode`、`feedback_events`、`promotion_mode`）；`readapt` 沿用 `fit_mode` 重算基线后重放反馈（显式 contamination 切到含异常分位）；`fallback` 恢复该版本自己的阈值/`fit_mode`/反馈；旧 format1/2 与 schema1/2 可读并折算为模型级含异常假设。 | 冲突/回退/再适应测试；`test_legacy_v1_registry_and_artifact_still_load_and_can_readapt` |

### 2.3 核心不变量

1. `training` 表项的 `committed_versions` 为空；`active` 的 `active_version` 在 `committed_versions` 中；`next_version > max(committed_versions)`。
2. `training` 的 `training_samples` 是已提交训练缓冲行数；`dataset_has_anomalies` 仅为训练期管理员报告的模型级标记（`declare_training_error` 置 true；`false_negative` 与 fallback 不改变），不保存逐样本标签。
3. 每次成功的 `promote/readapt/fine_tune` 恰好生成一份新版本；旧成果不可变；失败回滚计数器/指针/标签标志并清理未提交文件（清理失败发 warning 且该文件不在白名单）。
4. 基线阈值由 `fit_mode` 决定：`pure_normal` = `nextafter(max(scores), +inf)`，`contains_anomalies` = 全部历史 `(1-c)` 分位；随后按提交序重放反馈事件。`fine_tune` 不改森林/历史/`fit_mode`/contamination，不改 `anomaly_score`。
5. 同一进程/`storage_dir` 同时只能有一个活 `ModelManager`；关闭后旧实例拒绝调用；无跨进程锁（部署约束不变）。
6. 运行时不依赖其他小组代码；模型层只暴露公开 API，不直接改前端/数据获取代码。

## 3. 已执行的验证（2026-12-28）

### 3.1 模型层单元测试

在 `E:\sub_101\groups\model_layer` 下、使用 conda Python 3.12.2：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
& 'C:\Users\ffbzl\miniconda3\python.exe' -B -X utf8 -m unittest discover -s tests -v
```

**Ran 49 tests — OK，退出码 0**（2026-12-30 复跑）。覆盖原有生命周期/阈值/反馈/查找表/旧格式兼容，以及纯正常值拟合与模型级训练异常报告的新增断言。

### 3.2 跨组回归（只读运行，不改其他组资产）

- `groups/data_acquisition/tests/test_model_integration.py`：**4 tests OK**（含真实 ModelManager 的 training/promote/predict）。
- `groups/work_order/tests/test_integration.py`：**1 test OK**（真实模型/数据获取/工单状态链路）。
- 其他组当前版本断言已同步为 `0.2.0`；数据获取/工单只使用 `ModelInfo` 既有字段，新增的 `fit_mode` 为附加字段。

### 3.3 静态/结构检查

- `ast.parse`/`compileall` 通过全部 `src/**/*.py` 与 `tests/**/*.py`（Python 3.12.2）。
- `ASSET_MANIFEST.json`、`pyproject.toml`、`model_layer.__version__` 版本均为 `0.2.0`；清单 `feature_revision=2026-12-30`、`tests_passed=49`，公开符号枚举与实际 `__all__` 一致；全部文档路径存在。
- 本地 Markdown 相对链接（含根 `ASSET_MANAGEMENT_FOR_LLM.md`）无断链；主要组内文档无尾随空白/冲突标记。
- 旧 `schema_version=1` 注册表/`format_version=1` 成果用测试夹具实际迁移加载验证。

### 3.4 可安装性与烟雾

- 打包配置版本为 `0.2.0`（`lab_equipment_model_layer-0.2.0-py3-none-any.whl`）；元数据 `Requires-Python >=3.11`、依赖与清单一致。
- 同一进程重复构造同 `storage_dir` 抛 `ModelManagerAlreadyOpenError`、`close()` 后重新构造成功；自动转正/反馈 sample_id/反馈窗口/旧格式兼容均在测试中执行。

## 4. 自审计发现与处理

| 编号 | 严重度 | 发现 | 处理 | 状态 |
|---|---|---|---|---|
| A-01（历史） | 中 | 打包 Python/依赖下限低于 sklearn 1.9.1 实际要求 | 校正为 `>=3.11`、`numpy>=1.24.1`、`joblib>=1.4.0`，重验元数据 | 已关闭 |
| A-02（历史） | 中 | 根目录通用文件名与其他小组冲突 | 全组迁入 `groups/model_layer/` + src 布局，根目录只留项目共享资料/导航 | 已关闭 |
| A-03（历史） | 高 | 写表/清理失败可让未提交训练批次或成果在重启后复活 | `training_samples` 提交计数、`committed_versions` 白名单、回滚/隔离/告警；故障注入回归通过 | 已关闭 |
| A-04（历史） | 中 | 坏 UTF-8 注册表抛原生 `UnicodeDecodeError` 而非 `RegistryError` | 读取/解码错误统一包装；回归测试通过 | 已关闭 |
| A-05（历史） | 中 | 同 seed 重训可同分，旧测试不能证明 `readapt` 不重训 | 用 `IsolationForest.fit` spy + 树结构断言；保留 | 已关闭 |
| A-06（历史） | 高 | 同进程双 `ModelManager` 互写覆盖注册表 | 进程级路径占用 + `close()` + 两类错误；回归通过 | 已关闭 |
| A-07（历史） | 中 | 删除当前 active 后查询显示旧版本/旧阈值 | 查询前 `_resolve_active_payload_locked`；全缺失返回空值；回归通过 | 已关闭 |
| A-08（历史） | 低 | 文档字段/异常说明不完整 | 文档已补全；本轮同步新契约 | 已关闭 |
| A-09 | 中（新增） | 自检发现：`sample_id` 同时传不同维度 `features` 时 `np.allclose` 抛原生 `ValueError`，不是约定 `FeedbackRequestError` | 先比较 shape 再 `allclose`；新增训练/激活两条错误路径回归断言 | 已关闭 |
| A-10 | 中（新增） | 自检发现：旧成果规范化后的 `promotion_mode="legacy"` 被 `readapt` 带入新 format2 成果，但 format2 校验只允许 manual/auto_24h，会导致后续加载失败 | `readapt`/`fine_tune` 从 legacy 成果派生新版本时映射 `promotion_mode="manual"`；旧格式 reload + readapt 测试通过 | 已关闭 |
| A-11 | 设计决策（兼容性） | 其他组现有测试精确断言 `model_layer.__version__=="0.1.1"`；若按常规升 minor 会使其测试误失败 | 0.1.1 时代保留版本号；0.2.0 为破坏性语义修订，已正式升版并同步下游版本断言/文档 | 已关闭（0.2.0 升版） |
| A-12 | 高（新增，独立复核发现） | 反馈查找表被删除后 `next_seq` 从1重启；重启后新预测复用旧 `sample_id`，旧回执反馈会把新样本分数错误用于阈值调整 | 查找表增加随机 `generation`（uuid），`sample_id=pred:<fp>:<generation>:<seq>`；删表/缺失时生成新 generation，旧 ID 永远 `UnknownSampleError`。新增“删表→重启→预测→旧 ID 失败”测试 | 已关闭 |
| A-13 | 中（新增，独立复核发现） | 单批预测行数 > `feedback_capacity` 时，只保留尾部；回执里前段 `sample_id` 出生即失效 | 当前批次保留数取 `max(feedback_capacity, 本批行数)`，保证本次回执全部 ID 即刻可反馈；后续预测/重启按配置容量裁剪。新增边界测试 | 已关闭 |
| A-14 | 中（新增，独立复核发现） | `predict/process` 无条件写辅助查找表，表损坏会阻断核心预测；文档误称“fine_tune 写表”“可改用当前预测兜底” | 预测写表失败降级：`PredictionBatch.feedback_available=False`、`sample_id=None`、发 RuntimeWarning，仍返回有效分数；仅按**预测回执** ID（`pred:...`）的 fine_tune 抛 `FeedbackStoreError`，训练样本 ID（查成果 `history`）与 `features=` 仍可用。文档/错误表/测试纠正 | 已关闭 |
| A-15 | 低（新增，独立复核发现） | 训练 sample_id 中的 Unicode 上标数字/超长数字使 `int()` 抛原生 `ValueError` | 限定 ASCII 数字、去前导零后长度≤18；畸形 ID 统一 `UnknownSampleError`。新增回归断言 | 已关闭 |
| A-16 | 低（新增，独立复核发现） | 文档：`declare_training_error(features=)` 对未知签名自动建模型，与“仅 training”表述不符；`ModelInfo/ArtifactInfo` 字段描述混用；未明确显式反馈可覆盖旧训练标签 | 未知签名声明改为 `ModelNotFoundError`；文档明确字段分工与“最新显式反馈优先”，补充 `applied=False`/新 contamination 重放测试 | 已关闭 |

结论：截至 2026-12-30 未遗留未关闭的必须修复项。A-09–A-16 是 2026-12-28 自审计/独立复核过程中发现并已修复/回归的代码或文档缺陷；0.2.0 的模型级拟合假设修订已通过 49 项模型层测试及跨组回归。

## 5. 残余风险与不在保证范围内的事项

1. **统计效果与标签质量**：阈值校正只保证被反馈样本在新阈值下翻转（在无后续冲突覆盖时），不保证整体检出率/误报率提升。反馈本身可能有误；`contamination`/标签/反馈都需实际数据评估。更多反馈可能把阈值推得过高/过低。
2. **冲突反馈按最新优先**：这是用户确认的策略；较早的冲突约束可能被覆盖。需要审计的调用方应保存 `feedback_events`/`FineTuneResult` 或上层操作日志。
3. **懒触发自动转正**：没有后台计时线程；24h 到期后由下一次任何公开 API 调用/初始化完成，若上层长期不访问模型，自动转正会晚于截止时刻（使用当时已有的训练样本）。系统时钟大幅跳变（手动改时间/NTP 回拨）会影响时间窗口判断；部署应使用可信 UTC 时钟或由嵌入 host 保证。
4. **拟合假设由管理员报告决定**：未报告训练期异常时按纯正常值拟合（训练样本全部判常）；若训练期中实际已有未发现异常，会抬高阈值并影响后续检出。管理员应确认设备训练期是否出现过异常，并及时调用模型级 `declare_training_error`；预测期的个别误判/漏报用 `fine_tune` 校正。
5. **反馈窗口有限且为辅助表**：每个模型通常保留最近 `feedback_capacity`（默认512）条预测的 `sample_id→features`；为让整批回执可反馈，单批超容量时临时保留整批，之后/重启按容量裁剪。淘汰后按预测回执 ID 反馈抛 `UnknownSampleError`。查找表被删除/重建产生新 generation，旧预测 ID 不会命中新样本。表损坏时核心预测降级仍返回但 `sample_id=None`/`feedback_available=False`；按预测回执 ID 反馈需修复表或运维，训练样本 ID（查成果 `history`）与受信任调用方可传的 `features=` 不受影响。
6. **无跨进程写锁**：仅同进程路径独占；多进程/多 worker 同时写同一 `storage_dir` 仍会丢状态，必须单写者。
7. **信任边界**：成果与反馈查找表为 joblib/pickle，仅可加载本组生成的可信本地文件；未对恶意 pickle 做沙箱，也不校验前端用户身份/权限。
8. **版本标识**：当前版本 `0.3.0`（见第 7 节；0.2.0 为历史审计版本）；`readapt` 重训与训练集入集语义与 0.2.0 不兼容，集成方需通过方法/字段存在性、`DEFAULT_DATASET_CAPACITY` 或 `ASSET_MANIFEST.feature_revision=2026-12-31` 辅助探测。
9. **旧成果语义**：format1/schema1 成果没有历史标签/反馈/自动转正来源，只能按全正常、反馈为空、`promotion_mode="legacy"` 解释；无法恢复未知标签。旧 training 记录到期会在升级启动时自动转正。
10. **平台验证范围**：本机仅验证 Windows + conda Python3.12.2；Linux/macOS 未跑 CI。

## 6. 签署

- 审计结论：**模型底层在 2026-12-31 声明的职责边界、版本（0.3.0 / feature revision 2026-12-31）和验证环境下，需求满足、回归通过、可移交对接。**
- `ASSET_MANIFEST.json`: `"status": "ready_for_integration"`, `"tests_passed": 57`, `"last_audited_on": "2026-12-31"`.
- 下次修改代码/契约/资产布局后，需重跑第 3 节并更新本报告、`CHANGELOG.md` 与清单。

## 7. 0.3.0 修订自审计（当前，2026-12-31）

### 7.1 需求与实现

| 需求 | 实现与证据 |
|---|---|
| 运行时输入样本保存进训练集 | `predict/process` 在 active 模型上调用 `_record_runtime_samples_locked`，把输入矩阵追加到 `datasets/<sha256>.npz`（`_atomic_write_npz`）；`PredictionBatch.training_saved` 表示是否写盘成功；`ModelInfo.dataset_samples`/`pending_training_samples` 反映当前窗口与待再训练量。测试：`test_runtime_samples_persist_and_readapt_retrains_after_restart`、`test_prediction_survives_dataset_write_failure_with_flag` |
| `readapt()` 基于最新训练集重新训练 | `readapt` 读取 `_dataset_state_locked` 的 `samples`，调用 `_fit_isolation_forest` 重新 `fit`，重算阈值并用新森林重评反馈事件；新成果 `history` 为该数据集快照。测试：`test_readapt_retrains_on_latest_dataset_and_increments_versions`（spy 断言 `IsolationForest.fit` 被调用且输入形状为扩充后的数据集） |
| 长期运行训练集不无限扩张 | `ModelConfig.dataset_capacity`（默认 4096）同时限制训练期缓冲与激活期滑动集；超出后确定性 FIFO 淘汰最旧样本；训练期 `training_base_index` 持久化，激活期 `base_index` 存于 npz，成果保存 `history_base_index`；训练样本 ID 使用全局单调序号、淘汰后不复用。测试：`test_dataset_capacity_bounds_runtime_dataset_and_preserves_sample_indices`、`test_training_phase_capacity_persists_base_index_across_restart`、`test_config_validation` |
| 回退/重启/损坏语义 | `fallback` 与“当前成果被删就近切换”恢复所选成果的 `history` 快照；重启从 npz 恢复，缺失按当前成果重建、损坏发 warning 后回退；旧 format/schema 归一 `history_base_index=0` 与 `training_base_index=0`。测试：`test_fallback_restores_training_dataset_snapshot_before_readapt`、`test_corrupt_dataset_file_falls_back_to_active_artifact_history`、`test_legacy_v1_registry_and_artifact_still_load_and_can_readapt`、`test_schema2_sample_indices_and_format2_mask_migrate_to_model_level_flag` |
| 反馈语义保持 | `fine_tune` 仍只调阈值不重训；新反馈事件保存 `features` 快照，`readapt` 重训后对可用样本重新评分（旧事件无快照时按 `sample_id` 从滑动集/反馈表回查），再重放约束。测试：`test_conflicting_feedback_latest_wins_and_readapt_and_fallback_keep_snapshots`、`test_readapt_rescores_legacy_feedback_events_without_features`、`test_redundant_feedback_still_versions_and_readapt_replays_constraints` |

### 7.2 验证结果

- 在 `groups/model_layer` 下执行 `python -X utf8 -m unittest discover -s tests`：**57 tests OK**（2026-12-31，Python 3.12.2 / scikit-learn 1.9.1 / numpy 2.5.5 / joblib 1.6.0）。
- 打包版本 `0.3.0`；`ASSET_MANIFEST.json` 的 `version`/`feature_revision`/`tests_passed`/`last_audited_on` 与 `pyproject.toml`、`__version__` 一致；`DEFAULT_DATASET_CAPACITY` 已从顶层导出。
- 跨组回归（2026-12-31 复跑）：`data_acquisition` 48/48、`work_order` 24/24、`frontend` Python 11/11、`frontend` 纯函数 `node --test tests/utils.test.mjs` 6/6 通过；下游只读依赖版本断言已同步为 `model_layer 0.3.0`。未运行依赖本机 Chrome 的浏览器 E2E 脚本。

### 7.3 残余风险与设计取舍

1. **FIFO 会遗忘旧分布**：滑动集只保留最近 `dataset_capacity` 条，容量满后最早的训练样本与运行时样本被淘汰；若设备长期处于新工况，模型会适应新工况，但无法再以很久以前的基线作为参照。需要更长记忆时调大 `dataset_capacity`（内存与单份成果大小线性增长，上限仍固定）。
2. **运行时样本可能含异常值**：所有运行时输入按需求原样进入训练集，没有按预测结论过滤。若 `fit_mode="pure_normal"`，重训时这些样本会被视为正常并把阈值抬到其分数之上；若运行期可能含异常，调用方应显式 `readapt(contamination=...)` 切到 `contains_anomalies` 或让模型以含异常假设运行。
3. **每份成果仍保留完整 `history` 快照**：单份大小受 `dataset_capacity` 限制，但版本数量随 `promote/readapt/fine_tune` 增长；本模块仍不自动删除成果。
4. **每次预测都会写滑动集文件**：落盘是原子整文件替换，容量大时写入成本随窗口线性增长；上层应按既有采样间隔/吞吐评估磁盘压力。写盘失败不影响当次预测返回，但该批样本不进入训练集（`training_saved=False`）。
5. **数据集文件是工作状态而非版本成果**：删除/损坏会回退到当前激活成果的 `history`（运行期追加但尚未重训的样本丢失），不会影响既有成果、版本计数器与回退；不会像成果损坏那样阻断启动。
6. **无跨进程写锁、懒自动转正、统计效果不保证**等前文残余风险继续适用。
