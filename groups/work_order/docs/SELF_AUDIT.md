# 工单与维修模块自审计记录

- **日期**：2026-12-28
- **范围**：`groups/work_order/**`（本组唯一资产）
- **基线只读依赖**：`groups/model_layer` 0.3.0（2026-12-31 复跑）；`groups/data_acquisition` 0.1.0；`groups/frontend` 0.5.0（文档阅读与契约对齐，未修改）
- **环境**：Windows；Python 3.12.2；scikit-learn 1.9.1；numpy 2.5.5；joblib 1.6.0
- **审计结论**：`passed_with_declared_limits`（见第 6 节）

## 1. 需求追踪

| 任务来源 | 实现与证据 |
|---|---|
| `维修与工单模块设计要求.txt`：仅完成工单/检修系统设计与编写，不触碰其他模块 | 仅新增 `groups/work_order/**`；`git status` 中本组未出现对其他组的修改；模型状态只经公开 `ModelManager.list_models()` 或 `ModelStateSource`；数据获取仅消费公开 `SampleEvent.to_dict()`/`history()`；未修改前端、根目录或共享文档。见第 2 节。 |
| 首先阅读目录中各处的文档 | 已读根级 `维修与工单模块设计要求.txt`、`选题.docx`（提取正文）、`前端模块设计要求.txt`、`模型模块设计要求.txt`、`数据获取模块设计要求.txt`、`整体架构审计要求.txt`（标注未完成，仅了解）、`ASSET_MANAGEMENT_FOR_LLM.md`；模型层 `ASSET_MANIFEST.json`、`docs/LLM_INTEGRATION.md`、`entities.py`、`README` 节选；数据获取 `ASSET_MANIFEST.json`、`docs/INTEGRATION.md`、`types.py`、`README` 节选、测试集成示例；前端 `README.md`、`ASSET_MANIFEST.json`、`docs/API.md`、`docs/ARCHITECTURE.md`、`docs/USER_GUIDE.md`、`docs/SELF_AUDIT.md`、`src/frontend/roles.py`、`auth.py`、`runtime.py`、`paths.py`、`adapters/model_host.py`、`adapters/acquisition_host.py`、`service_manager.py`、`OWNERS.md`。 |
| 主要任务：从模型模块获取当前状态并整理成可供前端读取的信息 | `WorkOrderSystem.get_current_state(actor)` / `get_device_state(actor, signature)`：实时合并模型状态、健康度、告警、工单摘要；`ModelLayerStateSource` 只读公开 `ModelManager.list_models()`；`ModelStateSource` 端口支持前端 RPC 适配；JSON 安全 DTO、排序、角色可见性、stale/缺失状态处理。见 README 第 2/4/6 节与 INTEGRATION 第 3/6/7 节。 |
| 健康度、告警分级信息也由该模块处理并提供 | `policy.py`：`excess_ratio`、`observation_severity`、`grade_observation`、`compute_health_score`、`health_band_for`；`WorkOrderSystem` 摄入预测自动计算并落库；`get_current_state` 返回健康度 0–100、band/label、观测数、异常数、最新观测、可用性/陈旧原因；告警 `grade/grade_label/grade_rank/max_grade`。测试 `test_policy.py` 7 项 + `test_service.py` 健康/告警相关 + 真实集成。 |
| “健康度、告警分级”不得只用模型原始分数冒充概率/健康度 | 不把 `anomaly_score` 当概率；每条观测记录 `threshold/contamination/model_version/artifact_id`；`is_anomaly` 原样采信；健康分是显式的滑动窗口加权 burden 公式，默认值公开在 `get_policy()`；模型层不提供健康度公式，本模块独立实现并文档化。 |
| 结合 `选题.docx` 与前端文档自行设计工单/维修人员内容 | 按选题功能（告警→一键转工单、跟踪处置进度、维修记录、备件更换、故障频次、平均修复时长）与前端角色/账户字段设计：三角色 `Actor`、维修人员名册（工号/技能/值班/容量/负载）、告警分派与站内通知、工单状态机、`add_repair_record`+`parts`、验收/退回/取消、`get_statistics`（故障频次、MTTR、响应时长、备件用量）。见 README 第 4/5 节、INTEGRATION 第 7 节。 |
| 仅留可用接口方法，不越级实现其他功能 | 交付可嵌入 Python 服务与 JSON DTO；**未实现**前端页面/HTTP 路由/登录会话/CSRF/密码、模型训练/管理、数据采集、设备台账、外部推送、完整维保排程、报表导出、库存采购。建议路由仅写入文档第 10 节并明确由前端后续实现。 |
| 与数据获取模块对接 | `ingest_acquisition_event()` 接收公开 `SampleEvent`（对象/字典）；`sync_from_acquisition(source, limit)` 兼容 `AcquisitionEngine.history()` list 与 `ControlClient.history()` `{"ok":true,"events":[...]}`；`record_prediction()` 支持自定义预测管线；`training`/`error` 事件明确忽略，重复事件幂等；真实数据获取集成测试通过。 |
| 与模型管理/训练系统对接 | 只读复用公开 `list_models()`；跟踪 `active_version`/`available_versions`；`readapt`/`fallback`/转正后旧健康分标记 stale、新版本新基准；真实模型层集成测试通过。不调用 `promote/readapt/fallback`（测试外）也不读写 registry/成果。 |
| 与用户操作前端模块对接 | `Actor` 与前端 `User.to_actor()` 四字段同形；三角色代码一致；权限矩阵 `permissions_for_role` 与前端可对齐；返回 JSON 安全 DTO（`get_current_state`、告警、工单详情/摘要、人员、通知、统计）；给出了建议 HTTP 路由、错误码映射与接入提示（文档）；前端尚未接入页面/路由/CSRF（本组未改前端）。 |
| 交付物需可验证、可定位边界 | `README.md`、`OWNERS.md`、`docs/INTEGRATION.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json`、`CHANGELOG.md`、`pyproject.toml`、`.gitignore`、`py.typed`；24 项 unittest 通过。 |

## 2. 边界与代码审计

### 2.1 只读依赖调用面

- **模型层**：`model_state.py` 的 `ModelLayerStateSource` 只接受任意具有公开 `list_models()` 的对象，并对返回的 `ModelInfo` 调公开 `.to_dict()`（或映射）。`service.py` 的 `_read_model_states` 只接收 `ModelStateSource.list_model_states()` 返回值并做字段归一化；未调用模型层私有方法，未读写 `registry.json`、`artifacts/`、`training/`，未调用 `process/promote/readapt/fallback`。`normalize_model_state` 对 `ModelInfo` 公开字段做只读整理：`signature/status/feature_dim/training_samples/active_version/next_version/available_versions/threshold/contamination/created_at/updated_at`。`available=false` 使用 `available_versions` 为空或阈值/污染率缺失判断（对齐模型层“成果失效”契约）。
- **数据获取**：`ingest_acquisition_event` 只读取公开事件字段 `signature/ok/outcome_kind/outcome/occurred_at/event_id/stream_id/profile_id/input_kind/provenance/source_label/error`；`sync_from_acquisition` 只调用 `source.history(limit=...)`（与 `AcquisitionEngine`/`ControlClient` 公开签名一致）并接受两种返回形状；没有创建 `AcquisitionEngine`、没有读取其私有成员或数据集，不调用 `/dev/promote`。
- **前端**：只读取前端公开文档/公开代码形状作为契约（角色代码、`to_actor()`、`ServiceManager.call_host` 建议用法）；不导入 `frontend` 包，不读写 `users.json`/`audit.jsonl`，未修改前端文件。`Actor` 由调用方传入，本模块不信任客户端自报角色用于认证（认证仍在前端，模块只做第二道角色/归属校验）。
- **共享输入**：根级 `选题.docx`、要求文档、`ASSET_MANAGEMENT_FOR_LLM.md`、`.gitattributes` 未改。

### 2.2 数据与状态

- **用户输入校验**：标题/姓名/工号/签名/技能/描述/备注/原因/备件名/数量/单位/时间/枚举/limit 等均有类型、范围、长度、控制字符校验；`is_anomaly`、`ok`、`on_duty`、`active` 等严格 bool；`anomaly_score/threshold/contamination` 等要求有限数值且非 bool；错误统一为 `WorkOrderError` 子类。测试覆盖非法输入不改变持久化文件（存储快照字节对比）。
- **事务与持久化**：所有写入在 `RLock` 内基于 `copy.deepcopy(self._data)` 候选态变更，全部校验/状态检查通过后原子写 `store.json`（同目录临时文件 + `fsync` + `os.replace`），成功后才替换内存 `_data`；异常时不落盘，已测试（非法输入/缺失对象后文件字节不变）。构造时读库：损坏 JSON/schema 不符/缺结构抛 `CorruptStoreError` 不覆盖；损坏测试验证原文件保留。
- **并发**：同进程 `RLock` 保护读写与事务；80 条并发预测由 8 线程摄入，断言仅 1 个告警创建、79 次更新、`occurrences=80`、窗口最多 20 条、重载后一致。**无跨进程文件锁**，文档明确单写者；不声称支持多网关/多进程同目录写入。
- **去重**：数据获取事件键包含签名/event_id/occurred_at/stream_id；多预测批次追加 `#index`；已处理键持久化按 `dedupe_history_size`（默认 1000）裁剪。重复时无健康/告警副作用，返回 `duplicate=true` 且不重写库（`_ingest_event` 仅在 `changed` 时持久化）。训练/失败事件不写入键/观测/通知，重复轮询仍按忽略返回。
- **幂等**：重复 `acknowledge_alert`、`assign_alert`（同责任人）、`assign_work_order`（同责任人）、`accept_work_order`（同责任人已受理）幂等；`create_work_order_from_alert` 在活跃关联工单存在时返回同一单；重复 `sync_from_acquisition` 不重复计分/告警。
- **唯一性**：告警、工单、维修记录、通知独立计数器 `AL-/WO-/RR-/NT-` 六位补零；`repair_record` 与 `notification` 计数分离；重启后计数器从持久化恢复（测试新单 `WO-000002`、新通知 `NT-000004`）。
- **信息安全**：`store.json` 不含密码/会话/token/完整特征矩阵/原始日志；仅保存健康计算所需数值、阈值、版本、来源元数据与业务记录。文档要求前端对标题/描述/记录文本按现有 `escapeHtml`/`textContent` 转义（本模块返回原文、不输出 HTML）。本模块不监听端口，不会对外暴露数据。

### 2.3 已知设计取舍

1. **设备键 = 模型签名**：仓库尚无设备台账资产；不虚构每台物理设备记录。签名共享模型时健康指标按签名汇总。已在 README/INTEGRATION 多处声明。
2. **健康度默认公式**：是显式、可解释、可配置的工程公式（衰减窗口异常负担），不是概率，未做故障标签统计校准；`get_policy()` 公开默认值，前端不复制公式。
3. **健康窗口按版本隔离**：在同一签名出现新 `model_version` 时重置窗口，避免旧阈值严重度混入新版本；在此之前旧分只作为 `last_known_score` + stale 暴露，不冒充当前。告警累计次数跨版本保留。
4. **告警去重/升级**：每设备仅一个活跃告警，避免告警风暴；异常等级取历史最高；只有等级上升才触发升级通知；工单优先级不自动随告警升级变化（创建时确定）。
5. **自动分派**：按启用/当班/容量/当前负载（未关闭工单 + 待处理/已确认告警）最低、工号升序；不按技能自动匹配（技能字段保留给后续人工调度），无人可用时通知管理员受众。管理员手动分派允许非当班但必须启用。
6. **通知为站内发件箱**：持久化、按角色/工号可见、独立已读；未实现外部短信/IM/邮件，已在范围限制中声明。
7. **工单终态**：`closed` 不提供重开（需新建），`completed` 可退回重办；取消活跃来源告警恢复 `open`；验收关闭自动解决来源告警。保证状态机简单、可审计、无脏闭单。
8. **统计范围**：工单/告警全量累计统计，不做时间窗筛选/报表导出；MTTR 以 `completed_at - created_at` 均值（completed/closed），响应以 `accepted_at - created_at` 均值（非取消已受理），在 DTO `definitions` 中明确返回。

## 3. 自动化验证证据

### 3.1 命令与结果

工作目录：`E:\sub_101\groups\work_order`

```powershell
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

- 结果：**Ran 24 tests in ~5.7s — OK**（2026-12-28）。
- `tests/test_policy.py`：7 项（告警半开边界、scale floor、严重度边界/单调饱和、健康衰减窗口/恢复/截断/冷启动、分档边界、非法输入/策略校验、权限矩阵）。
- `tests/test_service.py`：16 项（摄入→健康/告警/累计/升级/去重、训练/失败/畸形事件忽略、sync 两种形状与错误、手工工单全生命周期+权限+历史+记录+备件+DTO 拷贝隔离、claim/cancel/overdue、告警确认/分派/忽略/解决及转单-取消-重转-验收-告警解决循环、名册自动分派/负载/停用约束、自定义策略与 3 条窗口、模型可见性/stale/未登记/缺失/映射源/错误源、重启持久化/损坏不覆盖、落盘失败候选回滚与进行中改派清空受理时间、通知独立已读/受众隔离、统计计数/MTTR/响应/备件、80 并发摄入、非法输入不落盘）。
- `tests/test_integration.py`：1 项真实联动，使用 `TemporaryDirectory`、真实 `ModelManager`/`AcquisitionEngine`/`DatasetCatalog`/`ModelLayerPort`；断言 `model_layer.__version__ == "0.3.0"`、`data_acquisition.__version__ == "0.1.0"`；流程见 3.2。

另以独立脚本做真实链路烟雾验证：

- 真实模型 + 数据获取：训练 61、转正 v1、30 正常预测、8 次注入（7 次被判异）→ 健康 `available=true`、告警 high、occurrences 7；`sync_from_acquisition(engine, limit=200)` 重放 99 条历史（61 训练忽略 + 38 预测重复），无重复计分；`readapt` 后 `active_version=2` 且健康 `stale_reasons=["model_version_changed"]`、`last_known_score` 保留；v2 首条预测后 `available=true`、新窗口 1 条。该脚本与正式集成测试互证。

### 3.2 真实联动测试覆盖（`tests/test_integration.py`）

1. 以 `ModelManager(root/model_store, ModelConfig(random_state=42))` 与 `AcquisitionEngine(..., seed=42, max_history=2000)` 在临时目录运行；
2. 首个训练事件被 `ingest_acquisition_event` 忽略；后续 59 个训练 tick 同样忽略；`get_device_state(admin)` 为 `training`、健康不可用、`stale_reasons=["model_training"]`；维修人员状态不含该训练模型；
3. `manager.promote(signature)` 生成 v1；转正后尚无观测时模型 active/available 而健康仍 `available=false`、score `None`；
4. 20 个真实定时预测 + 10 次 `inject_anomaly()`（含模型可能判常者）全部摄入；断言至少 1 个真实被模型判异；健康可用、`observation_count`/`anomaly_count` 与进入观测一致、活跃告警 `occurrences==判异数`、告警阈值与模型状态一致、责任人为名册维修人员；
5. 再次 `sync_from_acquisition(engine, limit=1000)` 全量重放：`accepted_events=0`、重复数=历史中预测事件数、忽略数=训练事件数、告警 occurrences 不变；
6. 一键转单→默认责任人 → 维修人员受理 → 写入记录 → 完成；
7. `manager.readapt(signature)` → v2：健康 `available=false`、`stale=true`、`score=null`、`band=unknown`、`stale_reasons=["model_version_changed"]`、`last_known_score` 等于旧分、`active_versions=[1,2]`；
8. 注入 v2 预测：`health.available=true`、`observation_count=1`（窗口按新版本重置）、`artifact_id=<sig>_v2`、阈值等于 `readapted.threshold`、告警延续同一 id；
9. 管理员验收关闭工单 → 告警 `resolved`；统计 `work_orders=1`、`closed_work_orders=1`、`mttr_sample_size=1`；所有运行时数据只在临时目录（`root/work_order/store.json`、`root/model_store`），`manager.close()` 在 finally 中调用。

### 3.3 额外验证

- JSON 字符串可序列化：测试/烟雾中对状态、告警、工单、统计输出 `json.dumps` 成功；模块对非有限浮点全部拒绝，避免 `NaN` 进入 JSON。
- `ASSET_MANIFEST.json` 通过 `json.loads` 解析；顶层 `work_order.__all__` 68 个导出全部 `hasattr` 检查通过；`__version__ == "0.1.0"`。
- 运行时数据不落在本组源码内：测试使用 `tempfile.TemporaryDirectory`；未在仓库内运行生产状态。

## 4. 开发中审计发现与处置

| 发现 | 处置 |
|---|---|
| `_ingest_into` 的结果回传在单/多预测分支缺少 `event_key`，导致 `record_prediction` 抛 `NameError` | 将事件基键显式作为参数传入 `_ingest_into`，统一返回；全量测试通过 |
| `update_technician(active=False)` 将负载字典与整数比较导致 `TypeError` | 改为 `self._technician_load(...)["total"] > 0`；名册停用测试通过 |
| 健康分在新模型版本首条预测后仍混入旧版本观测严重度 | 增加“新 `model_version` 重置窗口”规则；真实 readapt 测试断言新窗口 1 条与旧分仅 `last_known_score` |
| 非责任人维修人员尝试 `complete_work_order`：期望/实际错误类型需明确 | 代码按“先校验归属再校验状态”返回 `PermissionDeniedError`；调整测试预期指向权限拒绝（符合安全优先原则） |
| 测试中“已忽略告警按 grade=critical 过滤为 0”预期错误 | 统计/过滤包含已忽略告警；修正为 1，验证过滤基于全部告警 |
| 直接 `record_prediction` 未提供 `input_kind` 时测试误期望 `"normal"` | 明确直接入口未提供来源元数据即为 `null`；测试改为显式传 `input_kind/provenance/source_label` 并断言告警 `source` 留存 |
| 已取消工单重复完成测试误期望 `InvalidRequestError` | 实际状态机返回 `InvalidStateTransitionError`；修正测试预期 |
| `sync_from_acquisition` 的 `limit` 上限 1000 而测试使用 2000 | 按接口契约（与数据获取宿主 `/history` 与 `ControlClient.history` 上限一致）取 1000；修正测试 |

审计中未发现跨组写入；所有修正仅发生在本组目录。

## 5. 写入边界与未改动声明

- 本次新增仅在 `groups/work_order/**`（源码、测试、文档、清单、配置、`.gitignore`）。
- 未修改 `groups/model_layer/**`、`groups/data_acquisition/**`、`groups/frontend/**`、根目录 `LabMonitor.exe`、`选题.docx`、各 `*设计要求.txt`、`ASSET_MANAGEMENT_FOR_LLM.md`、`.gitattributes`。
- 审计开始时 `git status --short` 已存在根级未跟踪文件 `维修与工单模块设计要求.txt`（共享输入，非本组创建/修改）；本组未动它。
- 未提交或推送；未更新共享根 `ASSET_MANAGEMENT_FOR_LLM.md` 的资产登记表（由项目协调方维护）；建议协调方后续登记本资产 `groups/work_order/`（`0.1.0`，`ready_for_integration`）。
- 审计/测试结束后清理本组 `__pycache__` 等生成物（交付时无缓存目录）。

## 6. 残余风险与明确限制

1. **无 HTTP/鉴权/页面**：本模块是 Python 库；前端后续接入时必须自行实现路由、CSRF、会话、角色门控、审计与页面，并保持 Actor 来自真实会话。未经接入前端时不能通过浏览器使用。
2. **前端尚未接线**：本组未修改前端，`docs/INTEGRATION.md` 第 10 节只是建议路由/接线；`ServiceManager.call_host` 适配器与数据获取 history 轮询适配器需前端实现与验收。因此当前系统可运行/测试的是库与真实模块联动，不是浏览器端到端工单页面。
3. **设备粒度**：以签名而非物理设备编号；无设备台账、设备责任人、实验室归属；维修人员名册需另行由管理员登记（不从 `users.json` 直接同步）。
4. **推送**：仅站内通知轮询；无外部渠道、无推送重试/送达确认；通知长期累积不自动清理。
5. **持久化**：单文件 JSON、进程内锁、无跨进程锁/无加密/无自动备份/归档；单写者约束必须由部署保证。多进程同目录写入会丢更新。极大历史量（数十万告警/工单）会放大每次全量深拷贝与原子落盘成本，长期运行需归档。
6. **时钟/时区**：返回 UTC ISO 字符串；逾期/截止/SLA 基于注入时钟（默认系统 UTC）；前端展示本地化由前端负责。事件重复键含发生时间与 event_id；上游若重置且发生时间完全碰撞的极端情况可能误判重复（数据获取时间到毫秒，风险低）。
7. **模型/数据事件边界**：健康/告警只在宿主把预测事件送入模块并配置可用模型状态后生效；模型宿主不可用时状态接口报 `ModelStateUnavailableError`，而告警/工单列表仍可用；数据获取历史容量有限，轮询过慢可能漏事件且本模块无法恢复。
8. **公式校准**：健康分/告警等级默认阈值是可解释的工程配置，未基于真实故障标注验证检出率/误报率/误报成本；健康分不是概率、不是临床/安全认证指标；阈值调整应作为策略版本管理并同步审计。
9. **流程范围**：不包含巡检计划/周期维保排程、排班、备件库存/采购/成本、财务审批、报表导出；`closed` 工单不可重开，需新建；工单优先级不随告警升级自动调整。
10. **API 版本**：当前 `0.1.0`，未承诺跨主/次版本兼容；后续若改接口/存储 schema，需要升版、迁移与通知集成方（变更请求模板见 INTEGRATION 第 12 节）。
