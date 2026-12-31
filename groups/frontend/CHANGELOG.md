# 版本记录

## 0.6.0 — 2026-12-31（异常注入改为单次来源分支）

按用户要求调整“立刻注入一次异常数据”的前端调用行为，并同步数据获取层 2026-12-31 的随机异常生成修订：

- `POST /api/acquisition/inject` 改为**每次只调用一次**数据获取宿主 `/inject-anomaly`，移除网关内 `ensure_anomaly`/`max_attempts` 的 20 次有界重试；旧客户端附带的这两个字段被忽略，响应保持 `{event, attempts:1, event_ids:[id], effective, reason}`，审计明细不再记录 `ensure_anomaly`。
- 数据来源遵循数据获取层分支：数据集有标注时由 `inject_anomaly` 选取一条已标注异常窗（`provenance="source_anomaly"`、`source_label=1`）；无标注时由 `scripts/generate_random_anomaly.py` 同一实现随机生成一份异常数据（`provenance="random_generated_anomaly"`、`source_label=null`）。网关不判断标注、不生成样本，只转发公开接口并展示真实回执。
- 网页“立刻注入一条异常数据”和每条流卡片“注入”按钮的请求体改为 `{}` / `{stream_id}`；文案、toast 与帮助条目改为“每次点击只注入一条，不自动重试”，模型判常时如实提示“未生成告警，可报告异常漏报”；`/api/profiles` 新增透传 `has_annotations`，数据集页显示“源标注异常窗”或“随机生成异常数据（无标注）”。
- Python 集成测试更新：注入接口单次语义、旧重试字段被忽略、审计 `attempts=1` 且无 `ensure_anomaly`；既有告警快捷反馈用例通过多次显式单次注入获得判异；主流程验证有标注 `source_anomaly` 与液压无标注 `random_generated_anomaly`（含旧重试字段仍只注入一条）。11 项 Python 测试通过；Node 6 项通过。
- 文档 `README.md`、`OWNERS.md`、`docs/API.md`、`docs/ARCHITECTURE.md`、`docs/USER_GUIDE.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json` 同步。

## 0.5.0 — 2026-12-30（2026-12-31 同步模型层 0.3.0 修订）

适配模型层 `0.2.0`：训练期异常报告改为模型级拟合假设，不再选择或标记具体异常样本。

### 变更

- `POST /api/models/training-errors` 与 `model_host /rpc/declare-training-error` 只转发 `{signature}`；旧客户端附带 `sample_id`/`features` 被忽略，不传入模型层。
- `model_feedback.js`：训练回执只显示一个“报告训练期异常”按钮（不再按 `sample_ids` 逐条生成“手动报错”），确认框说明模型级拟合假设；预测反馈按钮仍按预测 `sample_id` 工作。
- 模型管理页：训练中模型新增“报告训练期异常”操作；详情和成果表展示 `fit_mode`（训练例中有异常值 / 训练例为纯正常值）、`dataset_has_anomalies` 与反馈数，不再展示逐样本异常标签数；再适应仅在用户改变污染率时显式传 `contamination`，避免纯正常模型被无意切到含异常分位假设。
- 数据接入/监测分析/用户指南/API/架构/自审计文档同步新语义；版本 `0.5.0`，只读依赖模型层 `0.2.0`（feature revision `2026-12-30`）。
- 2026-12-31 同步模型层 `0.3.0`（feature revision `2026-12-31`）：模型管理页展示 `dataset_capacity`/`dataset_samples`/`dataset_evicted`/`pending_training_samples`，当前训练集指标改读 `dataset_samples`；再适应按钮、确认框、成功提示与文档改为“在最新滑动训练集上重新训练并保存新版本”（不再声称只重算阈值）；回退说明补充训练集快照恢复。前端版本保持 `0.5.0`，API 形状与权限不变。

### 测试与验证

- 更新 Python 集成测试：模型级报告幂等、旧选择器被忽略、`fit_mode` 字段、训练样本 ID 仍可用于预测反馈、告警注入/快捷反馈链路（需要判异的用例先报告训练期异常）。
- Chrome E2E 选择器与断言更新为“报告训练期异常”、`fit_mode` 与禁用词检查。

## 0.4.0 — 2026-12-29

在工单与维修页面增加逐条告警的模型误判快捷反馈，并让“立刻注入一条异常数据”按模型判异闭环重试。

### 新增

- 工单网关在同步公开数据获取历史时逐条调用 `WorkOrderSystem.ingest_acquisition_event`，从公开结果的告警 id 与原始事件的预测行索引捕获“告警 → 模型 `sample_id`”关联，保存到前端侧边文件 `<data_dir>/alert_feedback_links.json`（不写入工单模块的正式存储目录）。
- 告警列表、详情与设备状态中的告警 DTO 由网关附加 `model_feedback` 引用（`available`、`sample_id`、`signature`、`anomaly_score`、`model_version`、`event_id`、`occurred_at`）；不改变 `work_order` 模块的 DTO/存储契约。
- 工单与维修页每条告警卡及详情弹窗新增管理员“报告误判”按钮：直接使用该告警关联的模型样本提交 `false_positive`，复用现有模型反馈确认对话框、错误提示与 `models.fine_tune` 权限/审计；只调整阈值并生成模型版本，不改变告警状态。样本引用缺失/过期时显示“暂无可反馈样本”，不会借用其他样本。
- `POST /api/acquisition/inject` 新增可选 `ensure_anomaly`（布尔）与 `max_attempts`（1–50，默认 20）。启用时网关最多尝试指定条数的公开 `inject_anomaly`，直到模型返回 `is_anomaly=true`；响应增加 `attempts`、`event_ids`、`effective`、`reason`，训练期/模型失败/达到上限均如实返回，不伪造告警。注入后立即触发一次工单历史同步。
- UI“立刻注入一条异常数据”与每条流的“注入”按钮使用有界重试逻辑；toast 明确显示尝试次数、是否判异、训练期或未命中提示，并提示可对未命中事件报告“异常漏报”。

### 修复

- 原“立即注入异常候选”只发送一条源异常候选，是否进入告警取决于模型 `is_anomaly`。默认模型在该次运行中对两条候选均判常，因此页面只有事件、没有告警，表现为“点击无作用”。新逻辑保留候选语义与全部原始事件，只在模型确实判异时结束重试；达到上限或训练期会明确失败/未命中原因。
- 网关侧补充注入重试/有效标记的审计明细（`attempts`、`event_ids`、`ensure_anomaly`、`effective`、`reason`）；单条注入调用仍保持原有接口兼容。
- 工单同步改为逐条公开摄入以保留告警关联，仍通过 `WorkOrderSystem` 公开方法写入；所有既有去重、健康/告警计算和模型版本语义保持不变。

### 测试与验证

- Python `unittest` 共 **11 项通过**：新增 1 项 `test_alert_feedback_integration.py`，覆盖有界注入校验与判异成功、告警 ID → 模型样本引用、告警列表/详情/设备状态引用、网关重启后仅凭侧边关联仍可向模型提交 `false_positive`、反馈后告警仍保持打开、注入/反馈审计。
- 工单 Chrome E2E **8 项通过**：在现有真实告警流中新增“报告误判”界面确认、模型版本递增与反馈计数断言，并重新生成 `14-workorders-alerts.png`（显示每条告警的快捷按钮）。
- 主流程 Chrome E2E **15 项通过**：通过新的“立刻注入一条异常数据”按钮完成异常注入流程；`04-acquisition.png` 显示新按钮与说明。
- Node 单测 6 项、模型新功能 Chrome E2E 8 项继续通过；截图 01–18 保持最新。

### 文档

- `README.md`、`OWNERS.md`、`docs/API.md`、`docs/ARCHITECTURE.md`、`docs/USER_GUIDE.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json` 同步告警快捷反馈、注入选项、侧边文件与验证结果。

## 0.3.0 — 2026-12-28

按模型层 `0.1.1`（2026-12-28 功能增量）公开文档适配 24 小时自动转正、训练期手动异常声明与预测反馈微调，并同步数据获取目录扩充到 5 个预置配置。

### 新增

- 模型管理展示 `auto_promote_at`、`auto_promote_remaining_seconds` 倒计时与 `promotion_mode` 来源（管理员手动转正 / 24 小时自动转正 / 旧版成果）；明确说明到期后的下一次查询或输入才触发懒自动转正。
- 展示 `dataset_has_anomalies`、`training_anomaly_count`、`feedback_count`；成果版本表新增标签/反馈列，当前激活成果与旧成果保留各自快照。
- “数据接入”的最近事件与“监测分析”的事件明细新增模型反馈操作：训练回执显示“手动报错”，预测记录在反馈可用时显示“正常值报错”“异常漏报”；预测查找表不可用时显示“反馈暂不可用”而不显示按钮。
- 反馈按钮使用模型回执中的真实 `sample_id`（训练样本 ID 转正后仍可用；预测 ID 来自 `predictions[].sample_id`），按回执原样提交；模型层返回的样本过期/未知、存储不可用、状态不符等错误有中文提示。
- 模型宿主新增 `/rpc/declare-training-error`、`/rpc/fine-tune` 白名单端点，补齐 `InvalidFeedbackTypeError`、`FeedbackRequestError`、`UnknownSampleError`、`FeedbackStoreError` 的错误映射；私有 `/health` 通过能力探测返回 `auto_promote_24h`、`training_anomaly`、`feedback_fine_tune`，网关 `runtime.model_capabilities` 可观测。
- 网关新增管理员权限 `models.training_anomaly`、`models.fine_tune` 与 `POST /api/models/training-errors`、`POST /api/models/fine-tune`；写操作与失败尝试写入 `audit.jsonl`（`models.training_anomaly`、`models.fine_tune`），维修人员调用返回 403。
- 适配数据获取目录扩充：数据集与来源页动态显示 5 个预置配置（新增 Revco 超低温冰箱 `806016` / `806269`，四个实验室设备 + 一个泛机械设备），不再硬编码“三份”。
- 新增 `web/js/model_feedback.js` 统一模型反馈按钮渲染、确认对话框与提交逻辑；`ui.js` 事件表支持可选的反馈列。

### 测试与验证

- Python `unittest` 共 **10 项通过**：6 项身份/权限/静态安全 + 1 项真实模型/数据主链路 + 2 项模型新功能集成 + 1 项工单全链路。新测试覆盖训练样本 ID、训练异常声明幂等、自动转正到期模型在模型宿主启动时恢复为 `auto_24h`、两类反馈导致阈值双向变化、回退恢复反馈快照、旧运行数据升级预测、各错误码与权限/审计。
- Node 纯函数/图表单测 **6 项通过**（新增自动转正倒计时与转正来源标签）。
- 主流程 Chrome E2E **15 项通过**（更新为 5 个数据配置并检查维修人员无反馈按钮）；工单 Chrome E2E **8 项通过**；新增模型新功能 Chrome E2E **8 项通过**，生成 `17-model-training-feedback.png`、`18-model-feedback-applied.png`。
- 旧默认运行目录的隔离副本以新版代码启动：原 active v1 模型按 `legacy` 兼容读取、成果字段补齐、工单健康快照仍为 100/健康，5 个配置可见，旧模型仍可直接返回 `prediction v1`。
- 默认运行目录最终平滑重启到 `frontend 0.3.0`，保留原管理员、模型 active v1 与服务状态；未重置用户数据。

### 文档

- `README.md`、`OWNERS.md`、`docs/API.md`、`docs/ARCHITECTURE.md`、`docs/USER_GUIDE.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json` 同步；新增模型管理截图 17–18。

## 0.2.0 — 2026-12-28

按用户要求把工单与维修模块整合进前端，并验证已有训练样本的模型转正后可对后续输入产生预测、健康度与告警同步生成。

### 新增

- 网关内嵌唯一的 `work_order 0.1.0` `WorkOrderSystem`（持久化 `<data_dir>/work_order/store.json`），不改动工单模块源码。
- 模型状态通过 `RpcModelStateSource` 只读复用模型宿主 `/models`；数据获取历史通过 `RpcAcquisitionSource` 只读复用数据获取宿主 `/history`，不创建第二个模型或数据引擎写者。
- 后台约每秒幂等同步数据获取历史；`state`、`statistics`、告警、工单、通知等主要读接口前做即时同步。同步失败不伪造健康或告警，模型宿主离线时状态接口明确返回 503。
- 完整工单与维修 HTTP API：设备状态/健康、策略、告警列表与详情、确认/分派/解决/忽略/转工单、工单列表/详情/创建/派工/自领/受理/检修记录/完成/退回/验收/取消、维修人员名册、站内通知已读/全部已读、统计。
- “工单与维修”工作区（六个主导航工作区之一）：设备健康、告警中心、维修工单、维修团队、维修统计五个标签页；支持筛选、详情时间线、动态备件行、按角色与状态显示操作。
- 顶栏站内通知铃铛与未读徽标；单条/全部标为已读，通知按管理员/维修人员受众隔离。
- 权限：所有登录角色只读查看工单域；系统管理员/实验室管理员可告警处置、建单派工、验收退回取消与名册管理；维修人员可自领/受理/本人处理中工单的检修记录/完成报工。维修人员账号须由管理员按工号登记入名册。
- 工单写操作及失败尝试写入现有 `audit.jsonl`，覆盖建单、告警处置、派工、受理、记录、完成、重开、验收、取消、人员管理、通知已读等。
- `PATCH` 请求支持（人员档案更新），沿用 Host/Origin/CSRF/JSON 安全校验；网关与内部宿主增加连接排队容量，并处理浏览器中途关闭连接导致的写入异常。
- 新工作区说明同步更新数据接入/监测分析的“边界”文案，版本号统一为 `frontend 0.2.0`。

### 测试与验证

- Python `unittest` 共 **8 项通过**：既有 6 项身份/权限/静态安全 + 1 项模型/数据主链路端到端 + 1 项真实工单全链路集成（真实预测触发健康与告警、权限与名册、告警转单及幂等、受理/备件/完成/退回/验收闭环、通知、统计、版本变化后健康过期、模型宿主离线降级、审计）。
- Node 纯函数与 SVG 图表单测 **5 项通过**。
- 主流程 Chrome E2E **15 项通过**；新增工单 Chrome E2E **8 项通过**，使用全新运行目录并驱动真实模型预测、两级角色登录和完整维修页面操作。
- Chrome 390×844：工单与维修五个标签页无横向溢出。
- 默认运行数据：保留原有管理员与训练样本，通过模型公开接口把已有 20 个训练样本的模型转正为 v1；随后用真实输入流验证首条及后续事件均为 `prediction` v1，工单状态读取到健康分 100.0/健康（该模型验证样本均判常，未产生告警）。验证后停止测试流，模型保持 active v1、两个宿主保持 running。真实异常预测触发告警、转单与维修闭环由工单集成测试和 Chrome E2E 单独验证。

### 文档

- `README.md`、`OWNERS.md`、`docs/API.md`、`docs/ARCHITECTURE.md`、`docs/USER_GUIDE.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json` 同步更新；新增正式截图 `13`–`16`。

## 0.1.0 — 2026-12-28

首个可交付版本：按《前端模块设计要求.txt》完成本地 Web 前端及其启动器。

### 新增

- 本机身份入口：系统管理员 / 实验室管理员 / 维修人员三类身份选择、选择本机账号登录、无密码注册；`users.json` 仅保存姓名、工号、角色、部门与创建时间。
- 本机会话（内存）、`HttpOnly` + `SameSite=Strict` Cookie、CSRF 校验与操作留痕 `audit.jsonl`。
- 三角色权限矩阵：管理员可查看训练中模型并调用转正/再适应/版本回退与数据接入控制；维修人员只读运行中模型与监测事件。
- 监测总览、模型管理、数据接入、监测分析、数据集与来源五个工作区页面；完全本地的 CSS 与 SVG 图表，不依赖外部 CDN。
- 模型原始结果可视化：异常分数、逐事件当时阈值、版本与污染率，输入候选 × 原始判定矩阵，事件结果环形图与直方图，CSV 导出。
- 模型生命周期操作：训练中转正、仅重算阈值的再适应（可指定污染率）、现存版本回退；错误与边界值由前端网关校验后透传模型模块信息。
- 数据接入控制：选择预保存数据配置、自定义设备签名、启动/停止输入流、调整输入间隔、暂停/恢复自动输入、立即注入异常候选与事件流。
- 独立后台宿主：`model_host` 独占模型管理器；`acquisition_host` 承载数据获取嵌入式引擎并只调用模型 `process` 公开端口；默认仅在回环地址监听并需启动级随机令牌。
- 退出登录对话框：逐项询问是否关闭模型模块进程与数据获取模块进程；也支持在“后台服务”中启动、停止、查看日志摘要与关闭整个平台。
- 启动器 `LabMonitor.exe`（根目录）：定位兼容 Python、隐藏启动本机网关、等待健康检查并打开默认浏览器；服务已存在时直接复用并打开页面。
- 资产文档：`README.md`、`OWNERS.md`、`docs/ARCHITECTURE.md`、`docs/API.md`、`docs/USER_GUIDE.md`、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json`。
- 验证：Python 网关/权限测试 6 项、Python 真实模块端到端测试 1 项、JavaScript 纯函数与图表单元测试 5 项、Chrome 端到端验收 15 项、390px 移动端布局检查与实际 `.exe` 启动/复用验证。

### 验证期间修复

- 修复后台宿主父进程监视线程在解释器退出时读取 `sys.stdin.buffer` 引起的 Python finalization fatal error；改用原始文件描述符 `os.read`，退出恢复为亚秒级。
- 修复退出登录过程中并发页面轮询先收到 401、提前切换登录页而留下对话框的问题：后台先停进程再撤销会话，前端退出期间忽略并发未授权事件，并在切换身份或平台停止时关闭所有模态层。
- 修正运行中模型的指标口径：当前激活版本的“校准样本”读取对应成果的 `training_samples`，不把已清空的训练缓冲区误显示为 0。
