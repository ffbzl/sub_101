# 归属、边界与变更规则

- **owner_group**：数据获取小组
- **资产根**：`groups/data_acquisition/`（唯一可写边界 `groups/data_acquisition/**`）
- **版本**：`0.1.0`（公开 API；见 [ASSET_MANIFEST.json](ASSET_MANIFEST.json) 与 [CHANGELOG.md](CHANGELOG.md)）；**数据集目录修订**：`2026-12-28`（新增两台 ULT 冰箱）
- **状态**：`ready_for_integration`（开发阶段接口已自审计；真实在线采集/生产权限不在此资产范围）

**下游只读消费方（不在本组写入范围）**：前端 `0.2.0`（嵌入 `DatasetCatalog`/`AcquisitionEngine`，动态读取 `/api/profiles`）与工单 `0.1.0`（按事件签名消费）；两者集成测试把本包版本锁定为 `0.1.0`。数据 profile 扩充不改 API 版本；如需改公开签名先按变更协议协调。

## 允许负责

- 从公开网络来源获取数据、记录版本/许可/哈希、做统一粗格式快照；
- 将粗数据读入/清洗/窗口特征化/基线归一化，形成模型层可接受的有限浮点数值样本；
- 按输入间隔后台随机抽样并调用模型层公开 `ModelManager.process`；
- 开发用调试工具：查看/调整间隔、开始新设备数据、立即异常注入、状态/历史/启停；
- 为前端/后端和模型管理系统提供清晰的调用接口、对接与许可文档。

## 不允许 / 只读

- `groups/model_layer/**` 只读，**不得修改**；只通过公开 `model_layer` 顶层导出（尤其 `ModelManager.process` 等）交互；不导入 `model_layer.manager` 私有对象，不读写 `registry.json`、`artifacts/`、`training/` 内部布局；
- 不把训练/转正策略、权限、健康度、告警、工单、维保、前端等其它模块职责写进本资产；
- 不把运行时状态、模型成果、日志、原始归档缓存写入仓库；不提交临时/缓存/`__pycache__`/构建产物；
- 不修改共享根目录的输入资料与 `ASSET_MANAGEMENT_FOR_LLM.md`。

## 公开表面

顶层 `data_acquisition.__all__` 导出的类型/函数/异常、`AcquisitionEngine` 公共方法、`DatasetCatalog` 公共方法、`ControlClient` 公共方法、`ModelLayerPort` 公共方法、`service.create_control_server`，以及回环 HTTP 路由（见 [docs/INTEGRATION.md](docs/INTEGRATION.md)）。下划线前缀成员和非公开内部布局不是稳定契约。

`dev-promote` / `promote_for_debug` / `POST /dev/promote` 仅为**开发验收**便利，不是生产模型管理接口；生产是否允许转正由上层授权。

## 变更协议

1. 本组改动只写 `groups/data_acquisition/**`；修改数据/接口要同步更新测试、README/对接文档、`ASSET_MANIFEST.json`、`CHANGELOG.md` 和自审计记录。
2. 需要改变 `model_layer` 接口时，不改对方目录；在自身文档记录变更请求（场景、输入输出样例、兼容性影响），由模型层小组决定。
3. 更换数据源/版本/许可或再次粗化时，必须同步更新 `docs/DATASET_SOURCES.md`、`THIRD_PARTY_NOTICES.md`、`manifest.json` 与测试中的校验值；CC-BY-4.0 / GPL-3.0 的署名和许可必须保留。
4. 在共享工作区修改前检查 `git status`，不覆盖/回滚其他组未提交内容；不擅自提交或推送。
5. 完成后运行本组测试（工作目录 `groups/data_acquisition`）：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 -m unittest discover -s tests -v`，并清理生成物。

## 第三方数据

数据快照不是本组原创。来源与许可见 [docs/DATASET_SOURCES.md](docs/DATASET_SOURCES.md)、[THIRD_PARTY_NOTICES.md](src/data_acquisition/datasets/THIRD_PARTY_NOTICES.md)。其中 SKAB 为 GPL-3.0，完整许可证在 `src/data_acquisition/datasets/licenses/SKAB-GPL-3.0.txt`。
