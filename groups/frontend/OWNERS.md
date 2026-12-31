# 归属、写入边界与协作规则

- **资产**：`frontend`（实验室设备异常监测平台用户前端模块）。
- **负责小组**：前端小组。
- **版本**：`0.6.0`。
- **本次任务来源**：仓库根目录 `前端模块设计要求.txt`（共享输入，只读）。

## 写入边界

常规写入仅限 `groups/frontend/**`。用户明确要求启动器 `.exe` 可以保存在项目文件夹根目录，因此本资产还包含根目录唯一构建产物 `LabMonitor.exe`；该文件由 `groups/frontend/launcher/LabMonitorLauncher.cs` 与 `groups/frontend/scripts/build_exe.ps1` 生成，不在根目录创建其他通用项目文件。

以下资产**只读、不得修改**：

- `groups/model_layer/**`（模型层小组，0.3.0，功能修订 `2026-12-31`）
- `groups/data_acquisition/**`（数据获取小组，0.1.0，目录修订 `2026-12-28`，随机异常生成修订 `2026-12-31`，5 个预置配置）
- `groups/work_order/**`（工单与维修小组，0.1.0；仅通过顶层公开 API 只读集成）
- 根目录原始资料、`ASSET_MANAGEMENT_FOR_LLM.md`、`.gitattributes`
- 其他小组的目录

## 公开表面

- 浏览器入口：`http://127.0.0.1:8770`（本机回环，默认端口）。
- 前端 HTTP API：见 [`docs/API.md`](docs/API.md)。
- 命令行入口：`python -m frontend --port 8770`（`PYTHONPATH=groups/frontend/src`）。
- 根目录启动器：`LabMonitor.exe`。
- 前端模块版本：`frontend.__version__ == "0.6.0"`。
- 工单业务能力：网关内嵌 `work_order 0.1.0` 的 `WorkOrderSystem`，暴露 `/api/work-orders/**` 与“工单与维修”工作区。
- 模型新功能：`POST /api/models/training-errors`（模型级训练期异常报告，不标记具体样本）与 `POST /api/models/fine-tune`（正常值报错/异常漏报反馈）；模型列表返回自动转正期限/剩余秒数、`fit_mode` 拟合依据与反馈计数。
- 告警快捷反馈：`/api/work-orders/alerts/**` 的告警 DTO 附带前端维护的 `model_feedback` 引用，供管理员从告警卡直接提交正常值误报 `false_positive`；`POST /api/acquisition/inject` 每次只注入一条异常数据（有标注选已标注异常窗、无标注随机生成），不做判异重试。

浏览器页面、HTTP API、启动脚本和样式可独立演进。内部宿主进程（`frontend.adapters.model_host` / `frontend.adapters.acquisition_host`）是前端模块的私有实现细节，不构成对其他小组的公开接口；集成方应使用前端公开 API 或直接使用各模块自身公开 API。

## 对外部模块的依赖方式

前端仅通过三个只读依赖的**顶层公开导出**对接：

- 模型模块 `model_layer`：`ModelManager`、`ModelConfig`、公开结果对象和公开异常。调用 `list_models`、`get_model`、`list_artifacts`、`process`（仅由数据获取宿主转发的公开端口调用）、`promote`、`readapt`、`fallback`、`declare_training_error`、`fine_tune`、`close`。不读取/改写 `registry.json`、`artifacts/`、`training/`、`feedback/`，不导入私有成员。
- 数据获取模块 `data_acquisition`：`DatasetCatalog`、`AcquisitionEngine`、`SampleEvent` 等公开对象。前端宿主自行运行其嵌入式 ticker，并通过公开的 `model_port` 协议调用模型 `process`；不使用存在双写风险的独立调试服务来托管生产控制面。
- 工单与维修模块 `work_order`：`WorkOrderSystem`、公开 DTO/异常、标签与权限函数。网关是唯一写者，存储目录为 `<data_dir>/work_order`；模型状态通过现有模型宿主只读 RPC 适配，数据获取历史通过现有数据获取宿主只读 RPC 适配，并通过公开 `ingest_acquisition_event` 逐条消费历史以捕获告警→模型样本引用；侧边关联保存在 `<data_dir>/alert_feedback_links.json`，不写入工单模块目录。不访问其内部文件、私有成员或测试。

## 变更与验收

1. 行为变更只在自己的 `groups/frontend/**` 内实现，并同步更新 `README.md`、`docs/API.md`、`docs/ARCHITECTURE.md`、`CHANGELOG.md`、`ASSET_MANIFEST.json`。
2. 至少运行：
   - `python -X utf8 -m unittest discover -s tests -v`
   - `node --test tests/utils.test.mjs`
   - 主流程 Chrome E2E、工单 Chrome E2E 与模型新功能 Chrome E2E（见 README 的“验证”）。
3. 重新构建根目录启动器使用 `groups/frontend/scripts/build_exe.ps1`，并确认只有 `LabMonitor.exe` 写入根目录。
4. 如发现模型或数据获取模块需要新增字段/接口，在前端组内记录变更请求反馈给对应小组，不直接修改对方资产。
5. 不将运行时 `users.json`、`audit.jsonl`、`model_store/`、`work_order/store.json`、`alert_feedback_links.json` 或日志写入 `groups/`；默认运行时目录为 `%LOCALAPPDATA%\LabMonitorData\frontend`。

## 职责边界

本组负责“用户操作前端”：身份选择/登录/注册（本机、无密码）、前端权限、模型信息展示、模型公开控制接口调用、数据接入控制与数据可视化、退出时的后台进程询问、启动器；适配模型层 24 小时自动转正、训练异常标签与反馈微调；在网关内嵌并展示 `work_order` 的公开业务能力，包括设备健康、告警、维修工单、检修记录/备件更换、维修人员名册、站内通知和统计；在告警上提供到模型反馈的快捷关联，并按数据获取层的标注分支展示单次异常注入的原始回执。

本组**不实现**设备台账、独立维保计划、备件库存/成本、报表审批等任何其他小组职责；健康度、告警分级与工单状态机不在此重算，页面不伪造这些数据。
