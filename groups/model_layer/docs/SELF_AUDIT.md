# 模型层小组资产自审计报告

| 项目 | 内容 |
|---|---|
| 审计日期 | 2026-12-25（Asia/Shanghai） |
| 资产 | `groups/model_layer/` |
| 资产/契约版本 | `0.1.1` |
| 审计执行 | 模型层小组（自审计） |
| 审计范围 | 需求符合性、状态与版本不变量、持久化/异常路径、测试有效性、同进程并发、打包元数据、资产边界、文档一致性 |
| 审计结论 | **通过（在本文声明的职责边界与验证环境内）**；`status = ready_for_integration` |

> 本报告证明的是模型底层实现与契约的正确性，不是对异常检测统计效果的保证。统计效果需要真实带标注数据另行评估。

## 1. 审计基准与边界

### 1.1 需求与共享输入

原始输入只读，未被本组改动：

| 共享输入 | SHA-256（审计前后一致） |
|---|---|
| `选题.docx` | `FE785E1F207DB21605E55F34A5D4B9844DB7F71185A18E97E92471CB9D796518` |
| `模型模块设计要求.txt` | `0016F92E631EDE1130EE3F7AE0148453438ECAF34F203C76EE05FCC19DEE9CBD` |
| `.gitattributes` | `1A1DBE176BC233B499D35A57DB7513F2941C99AB9759F177830C9149BE99005B` |

### 1.2 写入边界

- 本组源码/测试/文档/清单全部收拢在 `groups/model_layer/`，采用共享根下 `groups/<group_id>/` 的自治子树约定。按项目所有者明确要求，另在共享根目录新增项目级导航 `ASSET_MANAGEMENT_FOR_LLM.md`（任务 3 的共享说明，不属于本组代码资产）；除此之外未在 `groups/model_layer/**` 之外留下本组文件。
- 未在共享根目录保留本组的 `README.md`、`pyproject.toml`、`tests/`、`model_layer/` 或 `.gitignore`；其他小组不会再与本组争用这些通用路径。
- 运行时目录 `storage_dir` 不属于代码资产；本次验证全部使用系统临时目录（测试结束清理），未在仓库生成模型成果或训练数据。

### 1.3 验证环境

```text
Python       3.12.2 (conda base: C:\Users\ffbzl\miniconda3\python.exe)
scikit-learn 1.9.1
numpy        2.5.5
joblib       1.6.0
```

包装声明已按 scikit-learn 1.9.1 的实际元数据校正为 Python `>=3.11`、`numpy>=1.24.1`、`joblib>=1.4.0`、`scikit-learn==1.9.1`。

## 2. 需求追踪与不变量

| 原始要求 / 已确认口径 | 实现与证据 | 测试证据（`tests/test_model_layer.py`） |
|---|---|---|
| 使用 scikit-learn 1.9.1 孤立森林 | `ModelManager.__init__` 调用 `_check_sklearn_version`；成果记录 `sklearn_version` 并校验 | `test_promote_fits_sklearn_isolation_forest_and_saves_v1`；环境检查 |
| 设备-模型表、已训练类型加载已有成果 | `registry.json` 持久化；初始化 `_load_registry`/`_load_active_models` 加载所有 active 成果 | `test_restart_does_not_retrain_active_model` 等 |
| 未见过/训练中持续收数据，暂不预测 | `process`/`observe` 自动登记并追加；training 的 `predict` 抛 `ModelNotActiveError`；重启恢复已提交训练样本 | `test_new_signature_enters_runtime_training_and_cannot_predict`、`test_training_buffer_survives_restart_and_can_be_promoted_later` |
| 可列训练中模型、转正权限在上层 | `list_training_models`/`list_models(status="training")`；模型层无鉴权；文档明确上层授权 | `test_new_signature_enters_runtime_training_and_cannot_predict`、`test_list_models_rejects_unknown_status_filter` |
| 转正接口，并调用一次初始阈值应用 | `promote` 拟合一次森林、按训练历史计算阈值、保存 `v1`、状态切 active | `test_promote_fits_sklearn_isolation_forest_and_saves_v1` |
| 再适应只按历史数据重算并应用阈值 | `readapt` 复用成果中的 `model` 与 `history`；以 `anomaly_score=-score_samples` 的 `(1-contamination)` 分位数重算阈值，不调用 `fit`；旧成果保留 | `test_readapt_recomputes_threshold_only_and_increments_versions` 用 `fit` spy + 所有树结构断言验证不重训；`test_prediction_scores_and_threshold_have_documented_orientation` 验证阈值公式/方向 |
| 返回原始预测信息 | `PredictionBatch` / `PredictionRecord`：异常标记、分数、阈值、污染率、版本、`artifact_id`；不含健康度/告警业务公式 | `test_prediction_scores_and_threshold_have_documented_orientation`、`test_process_routes_active_model_to_prediction_without_changing_history` |
| 每次再适应保存一次成果，每模型独立递增版本 `签名_vN` | `next_version` 持久化于各表项；`promote`/`readapt` 成功保存前分配，失败回滚；`artifact_id = f"{signature}_v{version}"` | `test_counters_are_independent_per_model`、`test_readapt_recomputes_threshold_only_and_increments_versions`、`test_failed_readapt_registry_write_cleans_new_artifact_and_keeps_counter` |
| 重启为所有 active 模型加载当前成果 | 初始化按持久化 `active_version` 加载；fallback 指针持久化 | `test_fallback_switches_artifact_and_restart_keeps_that_version`、`test_restart_relocates_missing_active_and_persists_resolved_pointer` |
| fallback 到更早成果，不主动删除 | `fallback` 选择就近现存成果、更新并持久化指针、不消费新版本号；旧成果只读 | `test_fallback_switches_artifact_and_restart_keeps_that_version`、`test_fallback_to_missing_version_prefers_nearest_lower_existing`、`test_fallback_uses_nearest_higher_only_when_no_lower_survives` |
| 手动删除部分成果不报错，全部删完才报错 | `committed_versions` 白名单 + 文件存在性；`_select_existing_version` 就近选择；`_resolve_active_payload_locked` 供查询/运行时检测；无成果时操作抛 `NoArtifactsError`，查询返回空阈值/空可用版本 | `test_all_artifacts_deleted_raises_NoArtifactsError`、`test_runtime_detects_deleted_active_and_switches_to_nearest_existing`、`test_queries_reconcile_deleted_active_before_returning_info` |
| 训练/成果写盘失败不能留下“假成功”数据 | `training_samples` 提交计数、`committed_versions` 提交白名单；写表失败回滚内存状态；清理失败发 `RuntimeWarning` 且未提交文件永不参与选择 | `test_failed_registry_write_rolls_back_new_and_existing_training_batch`、`test_uncommitted_artifact_is_invisible_when_cleanup_fails_and_version_is_reused`、`test_failed_readapt_registry_write_cleans_new_artifact_and_keeps_counter` |
| 损坏的注册表/成果显式报错，不静默丢失 | 注册表解码/JSON 错误包装为 `RegistryError`；成果格式/版本/树结构不对包装为 `ArtifactLoadError` | `test_corrupt_registry_encoding_is_wrapped_as_RegistryError`、`test_corrupt_artifact_raises_ArtifactLoadError_not_silent_skip` |
| 同进程多实例互写会覆盖注册表/版本 | `_PATH_OWNERS` 进程级路径占用（弱引用），重复构造抛 `ModelManagerAlreadyOpenError`；`close()` 幂等释放，关闭后调用抛 `ModelManagerClosedError`；同实例 `RLock` 保护线程 | `test_one_live_manager_per_storage_dir_per_process_and_close` |

### 2.1 核心不变量

1. `training` 表项的 `committed_versions` 必为空；`active` 表项的 `active_version` 必须在 `committed_versions` 中；`next_version > max(committed_versions)`（初始化反序列化时校验）。
2. 训练中表项的 `training_samples` 等于已提交训练缓冲行数；`_model_info_locked`、训练追加与重启恢复均以该计数为准。
3. `readapt` 只读当前 active 成果的模型/历史，不访问或追加预测期样本；`next_version` 只有成功保存新成果后才自增并持久化。
4. 训练期模型不能被当作 active 服务：`predict` 抛 `ModelNotActiveError`；`process` 只返回 `TrainingAccepted`。
5. 所有对外结果中的普通数值/布尔均为 Python 标量或可 JSON 序列化的 `to_dict()`；模型对象不会暴露给上层。
6. 模型层不 import/调用用户、台账、告警、工单、报表等业务模块代码。
7. 同一进程同一 `storage_dir` 同时最多一个存活的 `ModelManager`；显式 `close()` 后才可重新打开。不同进程仍须外部单写者约束。
8. active 当前成果被删且存在其他现存版本时，`get_model`/`list_models` 在返回前也做同一就近解析并写回；全部不存在时返回 `available_versions=()`、`threshold=None`、`contamination=None`，而 `active_version` 仍为旧指针，需以 `available_versions=()` 判定失效；预测类操作才抛 `NoArtifactsError`。

## 3. 已执行的验证

### 3.1 全量单元测试

在 `E:\sub_101\groups\model_layer` 下运行：

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

结果：**Ran 34 tests — OK，退出码 0**。覆盖训练/转正、原始预测、阈值公式、不重训森林、独立版本计数、回退、重启恢复、缺失/全部删除、写表失败、清理失败、缓冲区缺失或短于提交数、坏注册表编码、损坏成果、同进程路径独占/`close`、查询对删除成果的自愈等路径。

### 3.2 静态/结构检查

- 全部 `src/**/*.py` 与 `tests/**/*.py` 经 `ast.parse`/`compileall` 通过（Python 3.12.2）。
- `ASSET_MANIFEST.json` 可解析；清单、`pyproject.toml` 与 `model_layer.__version__` 均为 `0.1.1`；清单声明的 11 个公共方法（含 `close`）都存在于 `ModelManager`；文档路径全部存在。
- Markdown 本地相对链接逐项检查（含共享根 `ASSET_MANAGEMENT_FOR_LLM.md`、README、OWNERS、CHANGELOG、LLM_INTEGRATION、SELF_AUDIT）无失效目标。
- 对外的导入/测试指引均指向 `groups/model_layer/src/...` 与组内 `tests/`；除本报告和 CHANGELOG 的历史说明外，不留旧根目录路径的残留指引。
- 无尾随空白/冲突标记；`git status --short` 显示本组相关新增内容在 `groups/`，以及项目所有者授权新增的共享根 `ASSET_MANAGEMENT_FOR_LLM.md`；共享原始资料内容哈希与审计基准一致（见 1.1）。当前工作区尚未提交到 git，本审计以当前文件系统快照和哈希/命令结果为依据，不以 git 历史作为迁移证明。

### 3.3 可安装性（隔离目录）

- 从 `groups/model_layer/pyproject.toml` 构建 wheel `lab_equipment_model_layer-0.1.1-py3-none-any.whl` 成功；
- 安装到隔离 `--target` 目录、使用该目录导入 `model_layer` 成功，`__version__ == 0.1.1`、`ModelManager` 可用；
- 安装元数据校验：`Requires-Python >=3.11`；`Requires-Dist` 包含 `scikit-learn==1.9.1`、`numpy>=1.24.1`、`joblib>=1.4.0`。
- 构建产物（`build/`、`*.egg-info/`、`__pycache__/`）验证后已清理，不纳入资产。

### 3.4 导入/生命周期烟雾测试

- 从仓库根通过 `PYTHONPATH=groups/model_layer/src` 导入成功，`model_layer.__file__` 指向组内的 `src/model_layer/__init__.py`；
- 在自己的临时 `storage_dir` 走通：`process`（unknown -> training）→ `promote`（v1）→ `predict`（原始结果）→ `readapt`（v2）→ `fallback`（v1）→ `close()` → 新建 `ModelManager`（仍为 v1）；同时验证重复构造抛 `ModelManagerAlreadyOpenError`，`close()` 后旧实例抛 `ModelManagerClosedError`；运行后临时目录已清理。
- 可在 `README.md` 第 4.1 节查看到同一路径的示例，本报告不重复贴出。

## 4. 自审计发现与处理

| 编号 | 严重度 | 发现 | 处理 | 状态 |
|---|---|---|---|---|
| A-01 | 中（打包兼容性） | `pyproject.toml` 原先声明 `requires-python>=3.10`、`numpy>=1.23`、`joblib>=1.2`，但本模块强制使用的 scikit-learn 1.9.1 元数据要求 Python `>=3.11`、numpy `>=1.24.1`、joblib `>=1.4.0`；旧下限在解析依赖时可能给出误导或失败 | 将声明校正为 `>=3.11`、`numpy>=1.24.1`、`joblib>=1.4.0`；重新构建/隔离安装并检查元数据 | 已关闭 |
| A-02 | 中（资产边界） | 初版把 `README.md`、`pyproject.toml`、`tests/`、`model_layer/`、`.gitignore` 放在共享根；多人协作时与其他小组通用路径冲突 | 迁入 `groups/model_layer/`，包改为 `src/model_layer/`；根目录不再保留本组通用文件；README/测试命令/导入文档同步更新 | 已关闭 |
| A-03 | 高（跨文件事务） | 训练缓冲区写表失败后，若“恢复旧缓冲区写”再失败，重启会看到失败批次；promote/readapt 清理失败会留下可被列举/回退的未提交成果 | 引入 `training_samples` 提交计数和 `committed_versions` 白名单；重启只取已提交前缀；写失败回滚列表；未提交残留发 warning 且不可见/不参与分配；新增故障注入测试 | 已关闭 |
| A-04 | 中（异常契约） | 注册表文件不是合法 UTF-8 时 `read_text` 抛原生 `UnicodeDecodeError`，上层按 `ModelLayerError` 捕获会漏掉 | 读取阶段把 `OSError, UnicodeError` 统一包装为 `RegistryError`；新增坏字节测试 | 已关闭 |
| A-05 | 中（测试有效性） | 只用同 seed 重新 fit 后比较分数不足以证明 `readapt` 没重训（同 seed 树和分数可完全一样） | 用 `IsolationForest.fit` spy + 每个 estimator 的 `tree_` 阈值/左右子节点结构断言；same-seed 误导风险消除 | 已关闭 |
| A-06 | 高（同进程数据一致性） | 同进程创建两个指向同一 `storage_dir` 的 `ModelManager` 时，各自持有旧快照，第二个写注册表会覆盖第一个的新模型/版本（实测两个模型只剩一个；双 readapt 同版本号相互覆盖），原文档只约束跨进程 | 增加进程级路径占用 + `ModelManagerAlreadyOpenError`；提供幂等 `close()` 释放，关闭后旧实例抛 `ModelManagerClosedError`；`close()` 与进行中操作互斥；新增独占/关闭/重开测试；文档升级为“同进程每 storage_dir 仅一个活跃实例” | 已关闭 |
| A-07 | 中（查询一致性） | 管理员删除当前激活成果后，`get_model`/`list_models` 在下次预测/重启前仍返回已删除的 `active_version` 与旧阈值 | 增加 `_resolve_active_payload_locked`：两个查询在返回前对 active 现状做就近解析并持久化；全部不存在时返回空 `available_versions` 和 `threshold=None/contamination=None`，预测类操作才抛 `NoArtifactsError`；新增删除后查询测试；文档同步 | 已关闭 |
| A-08 | 低（文档契约精度） | 文档曾说明所有结果都有 `to_dict()`、未列 `ModelFitError/InvalidVersionError`、README 示例使用 `./model_store` 可能把运行时数据写进组目录、未说明 fallback 的 `created_at` 语义等 | 文档全部修正：清楚列出 `to_dict()` 例外、异常表补全、示例改为环境变量/用户数据目录并在示例中 `close()`、补充字段语义与错误边界；LLM 对接文档同步升到 0.1.1 | 已关闭 |

结论：未遗留未关闭的必须修复项；没有发现模型底层正常路径上的需求遗漏或逻辑违背。A-06/A-07 是本次自审计新发现并已修复/回归的边界问题。

## 5. 残余风险与不在本次保证范围内的事项

1. **没有真实标注数据**：本审计验证机制与契约，不评估检出率、误报率或阈值在真实设备分布上的统计优劣；`contamination` 的取值和异常检测效果需要上层/算法负责人用真实数据评估。
2. **仅防同进程多实例，无跨进程写锁**：进程级 `_PATH_OWNERS` 阻断同进程重复存活的 `ModelManager`，`threading.RLock` 保护同实例线程。多进程/多 worker 同时写同一 `storage_dir` 仍不受保护；部署必须保证唯一写者（见 `docs/LLM_INTEGRATION.md` 第 9 节）。
3. **人工删成果的运维语义**：模型层不提供删除 API；管理员/上层直接删除 `.joblib` 后按已确认的“就近现存版本”语义工作。全部删除后查询返回空阈值/空版本，操作进入 `NoArtifactsError`（有意不自动重建）；这是需要上层呈现给管理员的状态，不是可静默忽略的错误。
4. **数据来源可信性**：成果以 joblib/pickle 保存与加载，只应加载本组生成的可信文件；未提供对恶意 pickle 的沙箱。
5. **训练充分性**：模型层只拒绝零样本转正；1 条数值样本在数学上可拟合并转正，是否“足够/异常期数据充分”由管理员和上层业务策略判断。
6. **存储 schema 演化**：当前 `registry.json` schema 1 / 成果 format 1 是本版格式；未来跨大版本升级若改字段，需要模型层小组提供迁移或兼容处理，当前未承诺跨版本自动迁移。
7. **平台验证范围**：验证环境为 Windows + conda Python 3.12.2；源码使用跨平台标准库/路径 API，但未在本机验证 Linux/macOS CI。
8. **运行中原地改写成果**：已加载到内存的 active 成果若被外部覆盖，当前进程的 `predict` 会继续使用本进程内存快照直到发生重载（重启/`list_artifacts`/缺失解析等）；不要把 `.joblib` 当可变文件，管理员应只删除、不原地写。

## 6. 签署

- 审计结论：**模型底层资产在声明的职责边界、版本和验证环境下，需求满足、测试通过、可移交其他小组对接。**
- 资产状态写入 `ASSET_MANIFEST.json`: `"status": "ready_for_integration"`.
- 下次修改代码/契约/资产布局后，需重新运行第 3 节并更新本报告与 `CHANGELOG.md`/清单版本。
