# Changelog

本资产的对外接口与资产布局变更记录。版本号与 `pyproject.toml`、`model_layer.__version__`、`ASSET_MANIFEST.json` 保持一致。

## [0.1.1] - 2026-12-25

### Added

- 进程内存储目录独占：同一进程、同一 `storage_dir` 同时只允许一个存活的 `ModelManager`；重复创建抛 `ModelManagerAlreadyOpenError`，`close()` 幂等释放路径占用，关闭后调用抛 `ModelManagerClosedError`。`close()` 与进行中的线程操作互斥，避免两个实例用各自旧快照相互覆盖注册表。
- `get_model()` / `list_models()` 在返回前也会对缺失的当前 active 成果做“就近现存版本”解析并写回；仅在仍有可解析版本时避免展示已删除的版本号与旧阈值。全部成果缺失时返回空 `available_versions`、`threshold=None` / `contamination=None`；`active_version` 仍保留注册表旧指针，调用方必须结合 `available_versions=()` 判为失效状态。

### Changed

- 资产从共享根目录迁入 `groups/model_layer/`，源码改为 `src/model_layer/` 标准 src 布局；测试、文档、清单全部收拢到本组子树，共享根目录不再保留本组通用文件。
- `pyproject.toml` 的 Python 与依赖下限按 scikit-learn 1.9.1 的元数据校正为 `requires-python >=3.11`、`numpy>=1.24.1`、`joblib>=1.4.0`。
- 澄清 `PredictionRecord` 无独立 `to_dict()`、`ActivationResult.created_at` / `requested_version` 语义及异常映射；错误表补充 `ModelFitError`、`InvalidVersionError` 等。
- 完善 `ASSET_MANIFEST.json`、`OWNERS.md`、`docs/LLM_INTEGRATION.md`、`docs/SELF_AUDIT.md`：清单枚举公开类型/异常，文档补全关闭、查询自愈、并发与字段语义说明，`.gitignore` 忽略误放到组内的运行时目录。
- 按项目所有者要求新增共享根目录的全局说明 `ASSET_MANAGEMENT_FOR_LLM.md`（项目级导航，不属于模型组代码资产）；README、OWNERS、LLM_INTEGRATION 与清单均已链接并说明该共享文档例外。

### Verified

- 34 个单元测试全部通过（conda Python 3.12.2 / scikit-learn 1.9.1 / numpy 2.5.5 / joblib 1.6.0）。
- wheel 构建、隔离目录安装/导入、元数据检查、Markdown 本地链接检查均通过。
- 详见 `docs/SELF_AUDIT.md`。

## [0.1.0] - 2026-12-25

### Added

- 基于 scikit-learn 1.9.1 `IsolationForest` 的独立模型底层：设备-模型表、运行时训练、转正、只重算阈值的再适应、原始预测结果、独立版本计数器、成果回退、重启恢复、手动删除“就近现存版本”解析。
- 持久化提交标记：`committed_versions` 成果提交白名单与 `training_samples` 训练样本提交计数；写失败时未提交成果/样本不会参与后续加载和选择。
- 32 项单元测试（生命周期、阈值、版本、回退、重启、删除、故障注入、异常包装）。
