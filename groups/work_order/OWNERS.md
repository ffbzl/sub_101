# 归属、写入边界与协作规则

- **资产**：`work_order`（工单与维修模块）。
- **负责小组**：工单与维修小组。
- **版本**：`0.1.0`（见 [ASSET_MANIFEST.json](ASSET_MANIFEST.json) 与 [CHANGELOG.md](CHANGELOG.md)）。
- **本次任务来源**：仓库根目录 `维修与工单模块设计要求.txt`（共享输入，只读）。
- **状态**：`ready_for_integration`（开发阶段接口与自审计已完成；前端页面/网关接线由前端小组后续集成）。

## 写入边界

常规写入仅限 `groups/work_order/**`。本组**不**在共享根目录创建任何通用项目文件，也**不**修改：

- `groups/model_layer/**`（模型层小组，0.3.0）
- `groups/data_acquisition/**`（数据获取小组，0.1.0）
- `groups/frontend/**`、根目录 `LabMonitor.exe`（前端小组）
- 根目录 `选题.docx`、各 `*设计要求.txt`、`.gitattributes`、`ASSET_MANAGEMENT_FOR_LLM.md`

运行时数据（`store.json` 等）一律位于仓库外或由测试/宿主提供的临时/部署目录，不提交、不放 `groups/`。

## 允许负责

- 从模型模块公开查询（`ModelManager.list_models()` / `ModelStateSource`）整理当前设备状态；
- 健康度评分、告警分级与健康度分档；
- 告警生命周期（确认、分派、转工单、解决、忽略）与自动分派；
- 维修工单生命周期、维修记录、备件更换登记、验收/退回/取消；
- 维修人员业务名册、站内通知发件箱、故障频次/MTTR/响应时长/备件用量统计；
- 为前端/模型管理/数据获取提供清晰接口、权限矩阵与文档。

## 不允许 / 只读

- 不实现用户登录/注册、密码、会话、CSRF、HTTP 页面；不拥有或直接读写前端 `users.json`；Actor 由前端传入；
- 不实现模型训练、转正、再适应、回退、成果读写；不导入 `model_layer` 私有成员、不读写 `registry.json` / `artifacts/` / `training/`；
- 不实现数据采集、特征加工、后台 ticker；仅消费公开 `SampleEvent.to_dict()` / `history()`；
- 不实现设备台账、完整维保计划/巡检排程、外部短信/IM/邮件推送、备件库存/采购/成本、报表导出；
- 不伪造模型预测、不把训练接收/失败当正常、不把 `anomaly_score` 当概率、不重算 `is_anomaly`；
- 不修改其他小组目录或共享输入；不擅自提交/推送。

## 公开表面

顶层 `work_order.__all__` 导出的类型/函数/异常、`WorkOrderSystem` 的公开方法（见 [docs/INTEGRATION.md](docs/INTEGRATION.md) 第 8 节）、`ModelLayerStateSource`、`ModelStateSource`、`normalize_model_state`、策略函数与 `permissions_for_role`。下划线前缀成员、`store.json` 内部布局、`service.py` 私有辅助函数不是稳定契约。

本模块是嵌入式 Python 库，**没有自己的网络端口或可执行文件**；“前端如何暴露 HTTP 路由”属于前端小组职责，建议映射见对接文档第 10 节。

## 依赖方式（只读）

- 模型层 `0.3.0`：状态读取只用公开 `ModelManager.list_models()` 的结果字段（`ModelInfo.to_dict()` 形状）；可直接同进程包装，或由前端/宿主通过自定义 `ModelStateSource` 转发；不修改模型层。
- 数据获取 `0.1.0`：只解析公开 `SampleEvent.to_dict()` 与 `history()` 结果；可由宿主推送事件、`sync_from_acquisition(AcquisitionEngine|ControlClient 形状)` 拉取；不调用 `/dev/promote`，不新建引擎。
- 前端 `0.1.0`：对齐既有角色代码、`Actor` 四字段（与 `User.to_actor()` 同形）和“维修人员不见训练中模型”的可见性；不修改前端任何源码/页面/API；后续由前端接入本模块的公开方法与建议路由。

若发现依赖方缺少所需公开接口，按 [docs/INTEGRATION.md](docs/INTEGRATION.md) 第 12 节模板记录变更请求，交由对应小组修改、测试、升版。

## 变更与验收

1. 行为变更只写 `groups/work_order/**`，并同步更新代码、测试、`README.md`、`docs/INTEGRATION.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json`、`CHANGELOG.md`。
2. 必须运行（工作目录 `groups/work_order`）：

   ```powershell
   & 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
   ```

3. 修改共享工作区前检查 `git status`，不覆盖/回滚其他组未提交内容；清理 `__pycache__` 等生成物。
4. 不将运行时 `store.json`、日志、临时文件写入仓库；不把 `groups/model_layer`、`groups/data_acquisition` 的源码拷进本资产。
5. 共享导航 `ASSET_MANAGEMENT_FOR_LLM.md` 的“当前登记资产”表由项目协调方维护；本组仅在本目录的资产清单中声明自己，不擅自编辑根级共享文档。

## 已知限制

详见 [README.md](README.md) 第 10 节与 [docs/SELF_AUDIT.md](docs/SELF_AUDIT.md) 第 6 节。
