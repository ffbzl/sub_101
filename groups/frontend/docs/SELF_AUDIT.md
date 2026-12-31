# 前端模块自审计记录

- **日期**：2026-12-31（0.6.0 异常注入单次化修订）
- **版本**：前端 `0.6.0`；内嵌 `work_order 0.1.0`
- **范围**：`groups/frontend/**` 与根目录 `LabMonitor.exe`（用户要求生成的启动器）
- **只读依赖**：模型层 `groups/model_layer` 0.3.0（功能修订 `2026-12-31`，运行时样本入有界滑动训练集、`readapt` 重新训练）；数据获取层 `groups/data_acquisition` 0.1.0（目录修订 `2026-12-28`，随机异常生成修订 `2026-12-31`，5 个预置配置）；工单与维修层 `groups/work_order` 0.1.0
- **环境**：Windows；Python 3.12.2；scikit-learn 1.9.1；numpy 2.5.5；joblib 1.6.0；Node.js v26.13.1；Chrome 158.0.8127.38；playwright-core 1.66.1（仅验收，非运行时依赖）
- **审计结论**：`passed_with_declared_limits`（见第 7 节限制）

## 1. 需求追踪

| 需求来源 | 实现与证据 |
|---|---|
| 任务仅限于 GUI 前端，不触碰其他模块；仅调用公开接口 | 本组源码写入仅发生在 `groups/frontend/**`；根目录 `LabMonitor.exe` 未改动，SHA-256 与 0.1.0 一致。模型/数据获取/工单目录未被本组修改；工单模块只使用顶层公开导出 |
| 从模型模块获取信息并允许调用模型公开接口 | 模型管理页/详情/成果表读取公开 `list_models/get_model/list_artifacts`；管理员可调用 `promote/readapt/fallback/declare_training_error/fine_tune`；数据获取宿主用公开 `process`；原始字段原样展示 |
| 本地身份选择/登录/注册，仅保存姓名与工号等信息，密码暂不实现 | 入口页三类身份卡片、本机账号选择、无密码注册；`users.json` 仅姓名/工号/角色/部门/时间；`password_enabled:false`；由 `test_auth_gateway.py` 验证 |
| 按文档自行设计主体页面初稿 | 六个工作区：监测总览、模型管理、数据接入、监测分析、工单与维修、数据集与来源；正式截图 01–18 |
| 退出时询问是否同时关闭模型进程与数据获取进程 | 退出模态框逐项复选，默认两项勾选；支持全关、全不关、只关一项；API 按 `acquisition → model` 停宿主后再撤销会话；主 E2E 与 Python E2E 验证 |
| 点击一个 `.exe` 开启服务，允许位于根目录 | 根目录 `LabMonitor.exe` 是 C# 启动器，隐藏启动网关、等待健康检查并打开默认浏览器；已有健康实例时复用。0.4.0 未变更启动器 |
| **用户新增要求一**：阅读 `groups/work_order/docs`，将工单与维修模块整合进前端 | 网关新增 `work_order_api.py`：唯一 `WorkOrderSystem`、模型状态/数据历史 RPC 适配、后台与读前同步、全部 `/api/work-orders/**` 路由、权限/CSRF/审计/错误映射。前端新增五标签页“工单与维修”、通知铃铛与徽标，并更新导航与样式。接口与边界见 `docs/API.md`、`docs/ARCHITECTURE.md` |
| **用户新增要求二**：训练已有数据的模型，使其输入数据时能预测 | 保留默认运行时数据，通过公开模型接口把已有 20 个训练样本的模型转正为 `active v1`；真实输入流返回 `prediction`，各版本/分数/告警语义由模型与工单模块给出。默认模型验证及独立隔离测试均有记录（3.10） |
| **用户新增要求三**：阅读模型层文档并适配新功能 | 模型层 0.1.1 功能增量（24h 自动转正、训练期手动异常声明、预测反馈微调）已按顶层公开 API 接入网关、审计和页面；新增 `/api/models/training-errors`、`/api/models/fine-tune` 与 `models.training_anomaly`/`models.fine_tune` 权限；数据获取 5 个预置配置同步适配；详见 3.4、3.8、3.10 |
| **用户新增要求四**：在“工单与维修”页面每条告警可快捷向模型层报告误判；修复“立刻注入一条异常数据”按钮无实际作用 | 网关在逐条公开摄入数据获取历史时保存“告警 → 模型样本”侧边关联（`alert_feedback_links.json`），在告警 DTO 附加 `model_feedback`；每条告警卡与详情提供管理员“报告误判”，直接调用现有 `fine-tune(false_positive)`。注入接口新增有界 `ensure_anomaly`/`max_attempts`，前端“立刻注入一条异常数据”最多尝试 20 条候选直到模型判异或如实返回训练期/上限；详见 3.12、5（0.4.0 发现）与 7 |
| **用户新增要求五（0.5.0）**：训练期报错不标记具体异常样本，改为拟合假设（有异常/纯正常） | 网关 `POST /api/models/training-errors` 与 `model_host` 只转发 `signature`，不携带样本选择器；训练回执与模型详情各提供一个“报告训练期异常”入口，不再按 `sample_ids` 生成逐样本按钮；训练模型/成果表展示 `fit_mode`（训练例中有异常值/纯正常值），未报告时展示“训练例为纯正常值”；不再显示训练异常标签计数（兼容字段恒 0）。见 `web/js/model_feedback.js`、`web/js/pages/models.js`、`src/frontend/app.py`、`src/frontend/adapters/model_host.py` |
| **用户新增要求六（0.6.0）**：“立刻注入一次异常数据”改为有标注取一条已标注异常、无标注由随机生成脚本生成一份异常数据 | 网关 `_acquisition_inject` 只调用一次公开 `inject_anomaly`，移除 `ensure_anomaly`/`max_attempts` 有界重试（旧字段忽略）；数据获取层引擎在有标注时从 `anomaly_samples` 选一条（`source_anomaly`），无标注时调用新增 `random_anomaly.py` / `scripts/generate_random_anomaly.py`（`random_generated_anomaly`）；页面请求体为 `{}`/`{stream_id}`，文案与数据集来源标签同步，`/api/profiles` 透传 `has_annotations`。见 `src/frontend/app.py`、`adapters/acquisition_host.py`、`web/js/pages/acquisition.js`、`web/js/pages/datasets.js`、`web/js/utils.js` 与 `CHANGELOG.md` 0.6.0 |
| 为后续其他模块开发留出可用接口方法 | 本组对外公开 HTTP API（`docs/API.md`）；模型/数据/工单适配与页面分离；`work_order 0.1.0` 通过适配层接入，未把业务计算混入前端 |

## 2. 架构边界审计

### 2.1 只读依赖调用面

- `model_host.py` 只调用 `model_layer` 顶层公开的 `ModelManager`（`process/promote/readapt/fallback/fine_tune/declare_training_error/list_models/get_model/list_artifacts/close`）与公开结果/配置/异常；不读取/写入 `registry.json`、`artifacts/`、`training/`、`feedback/`，不访问私有成员。新端点仅转发公开方法，错误由公开异常映射；`/health` 用 `hasattr`/`callable` 探测能力，不依赖仅版本号判断。
- `acquisition_host.py` 使用 `DatasetCatalog`、`AcquisitionEngine` 及公开异常；`RemoteModelPort` 只实现公开 `process(signature, features)`。不调用无鉴权 `/dev/promote`，不使用独立调试服务作控制面。目录修订后 `DatasetCatalog` 公开返回 5 个配置，前端未硬编码数据/标签。
- `work_order_api.py` 导入 `work_order` 顶层公开的 `WorkOrderSystem`、DTO 标签、`permissions_for_role`/`role_has_permission`、异常与 `AcquisitionSourceError`。网关只调用公开方法并把公开 DTO 追加 `ok:true` 返回；不读取 `work_order/store.json`，不修改工单模块源码/测试/文档。0.4.0 的告警快捷关联只通过公开 `ingest_acquisition_event` 返回值与原始事件的 `predictions[].sample_id` 捕获，保存在前端自己的侧边文件；`model_feedback` 只追加在 HTTP 响应上，不写入工单存储、不改动模块 DTO 定义。
- 异常注入仍调用公开 `AcquisitionEngine.inject_anomaly`（经数据获取宿主），网关每次请求只调用一次并原样转发事件；不读取内部文件、不伪造 `is_anomaly` 或告警。0.6.0 的随机生成实现位于数据获取组资产，前端只消费其公开 `SampleEvent` 字段。
- 已阅读三个依赖模块的公开集成文档与公开源码接口以核对字段；未写入对方资产。

### 2.2 单写者与孤儿进程

- 仅 `model_host` 构造 `ModelManager`；仅 `acquisition_host` 构造 `AcquisitionEngine`；仅前端网关构造并写入 `WorkOrderSystem`。没有第二个模型/数据/工单写者。
- 工单状态由 `WorkOrderSystem` 的进程内锁与原子落盘保护；`FrontendApp` 不直接写 `store.json`。同一 `storage_dir` 不得被两个网关同时使用，启动器对已运行实例复用。
- 子进程带启动级随机内部令牌，仅绑定 `127.0.0.1`；网关异常退出时 stdin 管道关闭触发宿主退出。0.1.0 已修复父进程监视线程读取 `sys.stdin.buffer` 导致的解释器收尾错误，改用原始 fd `os.read`。
- 工单同步线程 `frontend-work-order-sync` 仅在启用后台服务时启动；`FrontendApp.close()` 置停止事件并 join，`__main__` 在 finally 中调用；`--no-services` 不启动线程。

### 2.3 安全攻击面

- 浏览器访问仅回环；Host 白名单；写请求 Origin 校验；`application/json` 强制；JSON 体上限 256 KiB；HttpOnly + SameSite=Strict Cookie；已认证 `POST/PATCH/DELETE` 需 CSRF；静态路径逃逸被拒；CSP 禁止外部脚本/连接/对象。
- `PATCH` 与 `POST` 共用入口守卫与 CSRF 校验；工单人员更新对未知字段显式 400。工单路由先经网关认证/CSRF，再做模块角色权限和对象归属校验；不信任客户端提交的 actor/角色。
- `POST /api/models/training-errors`、`POST /api/models/fine-tune` 先经网关认证、CSRF、Origin、JSON 守卫，再由 `roles.py` 的新权限门控（仅管理员）；网关校验 `signature`、`feedback_type` 与定位字段至少一个，`features` 的数值/维度合法性仍由模型层判定。失败与成功写审计均记录目标签名及结果摘要，不把特征矩阵写入审计日志。
- 告警“报告误判”复用模型反馈接口：`sample_id`/`signature` 来自网关自己的告警 `model_feedback` 引用，浏览器不能借此绕过模型权限；仍由网关 `models.fine_tune` 权限、CSRF 与模型层样本归属/状态校验决定是否接受。`POST /api/acquisition/inject` 只接受可选的 `stream_id`/`signature`（非空字符串），每次固定调用一次数据获取宿主；旧字段 `ensure_anomaly`/`max_attempts` 被忽略，因此不存在由客户端控制的重试循环。
- 内部 RPC 不由浏览器可达：端口/令牌仅存于网关/宿主环境；`/api/system/processes` 不返回令牌或内部端口。
- 用户输入与模块返回字符串经后端校验、前端 `escapeHtml`/`textContent` 输出转义（含事件中的 `sample_id`、签名、模型标签）；工单通知与对象只按当前用户可见范围返回。E2E 无未捕获页面异常。
- 响应写入捕获浏览器中途关闭连接产生的 `ConnectionError/OSError`，避免日志噪声；网关与内部宿主增加监听排队容量。
- 限制：本机演示身份模型无密码、无 MFA、无速率限制、无传输加密（回环 HTTP），不构成生产安全边界。

## 3. 自动化验证记录

### 3.1 Python 网关/权限/静态测试（`test_auth_gateway.py`，6 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 -m unittest discover -s tests -v`

1. `test_health_options_and_unknown_session`：健康、role/public accounts 结构、无密码标记、未登录 `/api/auth/me` 401；
2. `test_registration_validation_duplicate_and_plain_local_storage`：姓名/工号/角色校验、工号大小写不敏感重复、落盘不含 password/password_hash、自动登录与只读权限集合；
3. `test_login_logout_csrf_and_session_invalidation`：不存在账号 404、无 CSRF 403、合法 CSRF 到宿主 503、非法 close 400、退出后旧 Cookie/CSRF 失效；
4. `test_role_permissions_are_checked_before_service_access`：维修人员被 403 拦在模型写/训练列表/数据控制/系统控制/审计及新增训练异常/反馈接口之前，允许的只读被路由到宿主；管理员可过角色门（含新接口的宿主 503）但受限；系统管理员审计含动作；
5. `test_static_security_headers_and_request_guards`：404/415/Host 403/跨源 POST 403、HTML CSP 与中文标题、带查询串 JS 正常、路径逃逸 404；
6. `test_accounts_persist_while_sessions_are_in_memory`（独立类）：重启后账号保留、内存会话自然失效。

### 3.2 Python 真实模型/数据获取端到端（`test_end_to_end.py`，1 项通过）

测试在临时目录以 `python -m frontend --port 0` 启动隔离网关，真实加载 `model_layer 0.1.1`、`data_acquisition 0.1.0`、scikit-learn 1.9.1；网关版本断言读取 `frontend.__version__`（0.4.0），并断言 `runtime.model_capabilities` 与 5 个 profile、训练模型新字段。

覆盖：数据接入从 `training` 累计样本 → 转正 v1 → 真实预测与异常候选注入；再适应 v2、非法污染率、回退 v1、就近现存版本、再适应 v3 的版本语义；维修人员仅见 active 模型且数据控制被拒；实验室管理员权限；审计；退出关闭/重启宿主；模型宿主单独停止时失败事件与恢复；整平台停止后重启持久化。

### 3.3 Python 工单全链路集成（`test_work_order_integration.py`，1 项通过）

测试以隔离临时目录启动真实网关与宿主，使用真实模型和数据获取事件（非伪造预测）：

- `/api/work-orders/meta` 模块版本 `0.1.0` 与角色权限集；本机维修人员未入名册时的状态；名册登记/重复 409/部分 PATCH（显式 `False` 保留）/未知字段 400；
- 0.4.0 起网关把后台同步与读前同步都改为“读取公开历史 → 逐条公开 `ingest_acquisition_event` → 记录告警样本引用”；原 `WorkOrderSystem.sync_from_acquisition` 的聚合计数口径一致，去重、健康与告警结果不变，本测试验证既有全链路仍通过；
- 数据获取产生训练事件：管理员状态可见训练中设备且 `health.available=false`、`stale_reasons=["model_training"]`，维修人员状态不含该签名；
- 转正后真实预测使健康分可用且落在 0–100；注入异常候选触发真实告警，自动分派给名册人员；维修人员被 403 拦在确认/建单/派工等管理动作外；
- 告警确认 → 转单（重复转单幂等返回同单）→ 告警 `converted`；手工建单 → 自领 → 受理 → 管理员取消；告警工单受理 → 诊断记录 → 备件更换（缺备件 400）→ 完成报工 → 管理员退回重办 → 再次完成 → 验收关闭，告警随工单变为 `resolved/work_order_closed`；
- 通知受众隔离、单条/全部已读、越权读取不可见通知 404；统计包含 MTTR、平均响应、备件用量、设备故障、状态计数；
- 再适应 v2 后健康为 stale（`model_version_changed`、`score=null`、保留 `last_known_score`），收到 v2 预测后恢复；
- 仅停模型宿主：状态接口 503 `model_state_unavailable`，告警/工单/统计仍 200；重启模型后恢复；工单详情已关闭状态保留；
- 审计含全部关键写动作，且非法备件记录失败也以 `outcome=error` 入审计。

### 3.4 Python 模型新功能集成（`test_model_features_integration.py`，2 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 -m unittest tests.test_model_features_integration -v`

1. `test_expired_training_model_is_promoted_on_model_host_start`：用 `ModelManager` 公开接口和注入时钟在隔离目录预置两个 training 模型（一个 24h 已过期、一个未到期）；启动真实网关/模型宿主后，过期模型被懒触发为 active v1、`promotion_mode="auto_24h"`，未到期模型保持 training 且带剩余秒数；再次手动转正过期模型返回 409 `model_already_active_error`。
2. `test_training_anomaly_and_feedback_flow`：真实数据流产生训练回执样本 ID → 手动声明异常（计数 1，重复声明 `newly_labeled=false`、无选择字段 400）→ 转正后 ModelInfo/ArtifactInfo 带标签字段且 `promotion_mode="manual"`；训练样本 ID 转正后仍可反馈，`false_positive` 使阈值升高并生成 v2；收集正常/异常预测回执后分别用预测 `sample_id` 提交 `false_negative`/`false_positive`，阈值双向变化并生成 v3/v4；回退 v2 恢复阈值与 `feedback_count=1`，同时保留模型级异常标记；未知样本 404、非法反馈类型 400、对 active 声明训练异常 409、维修人员两接口 403、失败反馈写入审计。

### 3.5 JavaScript 纯函数/图表单元测试（`tests/utils.test.mjs`，6 项通过）

命令：`node --test tests/utils.test.mjs`

1. 事件汇总严格区分 training、prediction normal/anomaly、error；
2. `predictionPoints` 忽略训练/失败事件、按 event_id 排序并保留逐事件阈值与版本；
3. CSV 引号/逗号/换行转义；
4. 原始分数格式化、百分比与 HTML 转义；
5. SVG 折线/直方图/环图包含逐点阈值虚线、判异标记、空数据安全，不出现 NaN。
6. 新增自动转正倒计时（天/小时/分/秒、`null`/负数安全）与 `manual`/`auto_24h`/`legacy` 来源标签。

### 3.6 主流程 Chrome E2E（`tests/e2e.mjs`，15 项通过）

在独立全新运行目录启动真实网关与宿主，使用 Chrome 158 headless、`playwright-core 1.66.1`、1440×1000、`locale=zh-CN`。覆盖身份入口/无密码注册、数据流训练、转正 v1、新的“立刻注入一条异常数据”注入流程、再适应/回退、总览、分析筛选与 CSV、5 个数据配置卡片、退出全关/全不关/重启、维修人员只读（无 `[data-model-feedback]` 按钮）、管理员停止平台及无意外浏览器错误。正式截图 `01-auth.png` … `12-stopped.png` 由该流程生成；代码切到 0.4.0 后已重跑并重新生成截图。

### 3.7 工单 Chrome E2E（`tests/workorders_e2e.mjs` + `run_workorders_e2e.py`，8 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 tests/run_workorders_e2e.py`

脚本自行创建 `lab-monitor-workorders-e2e-*` 临时目录并通过 `GatewayProcess` 启动网关，不接触默认数据目录；Chrome 1440×1000 headless：

1. 全新入口通过界面注册系统管理员；
2. 管理员在“维修团队”登记维修人员；
3. 启动真实数据流 → 训练 → 转正 → 注入候选得到真实判异（断言告警 DTO 带可用 `model_feedback`）→ 页面健康卡与告警卡；在告警卡点击“报告误判”并确认，断言模型 `active_version` 递增、v2 的 `feedback_count=1`、告警仍活跃；再确认、分派、转单并生成关联工单；
4. 管理员退出但不关闭宿主；维修人员注册并登录；
5. 维修人员受理告警工单、填写备件更换记录、完成报工；
6. 维修人员自领/受理手工工单并标记通知已读；
7. 管理员验收关闭关联工单、告警随单解决、取消手工工单、编辑名册、查看策略口径与统计并处理通知；
8. 无 `pageerror`、无预期外 console error。

正式截图 `13-workorders-health.png`、`14-workorders-alerts.png`、`15-workorders-order.png`、`16-workorders-stats.png` 由该流程生成。

0.4.0 更新了第 3 步与 `workorders_e2e.mjs`，在 0.4.0 源码下重跑 8 项通过并重新生成截图；`14-workorders-alerts.png` 可见每条告警的“报告误判”按钮。

### 3.8 模型新功能 Chrome E2E（`tests/model_features_e2e.mjs` + `run_model_features_e2e.py`，8 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 tests/run_model_features_e2e.py`

脚本自行创建全新隔离运行目录与真实网关/宿主，Chrome 1440×1000 headless：

1. 全新入口通过界面注册系统管理员；
2. 启动真实数据流，在“数据接入”最近事件点击训练回执“手动报错”并确认，验证模型标签计数落库；
3. 模型管理显示 24 小时自动转正期限、约剩余时间与“含手动异常标签”；
4. 界面手动转正为 active v1，`promotion_mode="manual"`；
5. 在真实预测事件点击“正常值报错”并确认，断言产生 v2 且 `feedback_count=1`；
6. 再点击“异常漏报”并确认，断言产生 v3、`feedback_count=2`；
7. 模型详情展示异常标签、反馈计数以及 v1/v2/v3 各版本反馈快照；
8. 无 `pageerror`、无预期外 console error。

正式截图 `17-model-training-feedback.png`、`18-model-feedback-applied.png` 由该流程生成。

### 3.9 移动端 Chrome 390×844

- 工单与维修五个标签页分别检查 `document.documentElement.scrollWidth == innerWidth == 390`，均无横向溢出；侧栏抽屉可打开。
- 0.3.0 补测：模型管理训练期新字段、数据接入“手动报错/正常值报错/异常漏报”按钮、监测分析反馈列与 5 个 profile 卡片在 390×844 下均为 `scrollWidth==innerWidth==390`；既有身份入口、总览检查保持通过。移动端检查截图为临时文件，不列入资产。
- 0.4.0 补测：真实告警产生后，390×844 下“工单与维修·设备健康”、告警中心的每条告警“报告误判”按钮（可用且可点击）与数据接入新按钮文案所在页面均为 `scrollWidth==innerWidth==390`，无横向溢出；浏览器无 pageerror/console error。移动端检查截图为临时文件，不列入资产。

### 3.10 默认运行数据、模型转正与升级兼容

- 默认运行时目录为 `%LOCALAPPDATA%\LabMonitorData\frontend`，未重置；保留原管理员账号（工号 `111`）。
- 原模型 `实验室设备-间歇精馏装置-M202210` 为 `training`、训练样本 **20**；通过公开 `POST /api/models/promote` 转正为 **active v1**，阈值 `0.5844553046496846`、污染率 `0.05`，成果版本 `[1]`，成果数 1。
- 以 `interval=0.5s` 启动现有签名的 `lab_batch_distillation` 输入流：首条及后续事件均为 `prediction`、`model_version=1`、`ok=true`；观测到的 3 条分数为 `0.4546`、`0.4156`、`0.5839`，`is_anomaly` 均为 `false`（模型原始结果）。
- 工单系统同步后 `health.available=true`、`score=100.0`、`band=healthy`、`observation_count=3`。该验证样本未判异，因此默认数据未产生新告警；告警→工单→维修闭环由隔离集成测试和 Chrome E2E 验证。
- 验证后停止测试流、输入间隔恢复 `2.0s`；最终模型 active v1、模型与数据获取宿主均 running、无活动流。
- **旧数据升级兼容验证**：复制默认数据目录（仅 `users.json`/`audit.jsonl`/`model_store`/`work_order`，不带旧 `gateway.json`）到隔离临时目录，用 `model_layer 0.1.1` 功能增量代码启动网关。原 active v1 模型以 `legacy` 模式加载，新字段补齐（标签 0、反馈 0、`auto_promote_at` 保留），工单健康快照仍为 100/健康，配置数 5；对旧模型启动真实输入流返回 `prediction v1`，证明历史成果与新代码兼容。
- **最终默认网关**：平滑重启默认数据目录的网关到 `frontend 0.3.0` 后保持原管理员与模型 active v1，两个宿主 running、无活动流；不重置默认运行数据。
- **0.4.0 最终状态**：以公开 `/api/system/shutdown` 平滑关闭旧 `0.3.0` 网关（pid 28996）后，用根目录 `LabMonitor.exe` 启动 `frontend 0.4.0`（pid 30708）；保持原管理员（工号 `111`）、原模型 `实验室设备-间歇精馏装置-M202210` active v1（`legacy`、阈值 `0.5844553046496846`、污染率 `0.05`、反馈 0）与 5 个 profile，两个宿主 running、无活动流。工单保留 20 条观测：健康 `available=true`、分数 `99.9`、`band=healthy`、最新观测 `model_version=1`；唯一告警 `AL-000001` 仍 `open`（累计 9 次、`latest_score=0.6237505191784847`），0 张工单。该告警产生于 0.4.0 之前、没有侧边样本关联（此时 `alert_feedback_links.json` 尚未建立），页面如实显示 `model_feedback.available=false`/“暂无可反馈样本”，不伪造样本引用；新的判异观测会建立/刷新关联。默认数据中另有 2026-12-28 已存在、仍在训练期的 `实验室循环泵试验台-SKAB`（1263 个训练样本、自动转正期限未到），不是本次测试创建，未重置或转正。默认数据未重置。

### 3.11 启动器验证（沿用 0.1.0 验收，0.4.0 未改动 exe）

- `scripts/build_exe.ps1` 使用系统 `csc.exe` 构建根目录 `LabMonitor.exe`。本次核对大小 11264 bytes，SHA-256 `7d7354e48cf29ffe5c4dc4f677b97549d871f25d10cc3bfac48e60dedb356613` 未变。
- 全新临时目录以 `LAB_MONITOR_NO_BROWSER=1` 启动：自动发现 conda Python，约 4.6s 健康；再次启动约 1.0s 复用同一网关；网关闭环回环与 Host 限制、内部令牌、孤儿防护均已验证。
- 0.2.0 / 0.3.0 / 0.4.0 默认数据验证中均实际使用 `LabMonitor.exe` 平滑重启现有网关（先公开 API 停止旧网关），原数据保留且健康。

### 3.12 Python 告警快捷反馈与异常注入集成（`test_alert_feedback_integration.py`，1 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -B -X utf8 -m unittest tests.test_alert_feedback_integration -v`

1. 真实数据流训练→暂停→转正后循环发起单次注入请求（首个请求附带旧字段 `ensure_anomaly=true,max_attempts=20` 以验证其被忽略），每次响应均 `attempts=1`、`event_ids` 长度 1；直到某次得到 `effective=true`、`reason="anomaly_detected"`，最终事件的 `predictions[].is_anomaly=true` 且带 `sample_id`；
2. 告警列表、告警详情与 `/api/work-orders/state` 中的同一告警都带 `model_feedback.available=true`，其 `sample_id` 与最终注入事件一致；`alert_feedback_links.json` 已写入且位于 `<data_dir>` 下；
3. 关闭网关后删除/重启（数据获取历史清空，仅保留临时目录内的持久状态），仅凭侧边关联仍能对告警样本提交 `fine-tune(false_positive)`：模型生成 v2、`feedback_count=1`、告警状态保持 `open`；
4. 审计含 `acquisition.inject_anomaly`（明细含 `event_id`、`effective`、`attempts=1`，不再含 `ensure_anomaly`）与 `models.fine_tune`。

## 4. 人工代码审查要点

- **状态与竞态**：工单页面轮询在当前标签页隐藏、模态打开或筛选输入聚焦时跳过；写操作后刷新当前页；退出/切换身份释放定时器与监听。工单同步失败不会杀掉线程；`AcquisitionSourceError` 静默，其他异常限频记日志。
- **职责边界**：工单计算、状态机、通知与统计来自 `work_order`；前端不改写/不重算。模型宿主离线时健康状态接口明确失败，不用旧分替代当前值；训练/失败事件不生成健康或告警。
- **安全**：所有写入口先认证/CSRF/Origin/JSON，再角色与对象归属检查；维修人员状态不返回纯训练模型；通知按受众隔离；错误消息以纯文本/toast 渲染。
- **可用性**：无外部字体/图表库/网络请求；空状态、加载骨架、错误提示、键盘焦点陷阱、Escape 关闭、ARIA 标签、移动侧栏、prefers-reduced-motion 均有实现。
- **数据呈现伦理**：异常分数没有被写成概率；健康分是工单模块基于模型原始预测的滚动指标，页面注明“待新版本数据确认”；异常候选不被写成模型判异；训练接收不等于正常；统计口径（MTTR/响应/全量累计/备件仅登记）在页面和文档中说明。
- **模型新功能语义（0.5.0 更新）**：自动转正由模型层在到期后的下一次查询/输入触发，前端只读取期限/剩余秒数并展示，不本地判断或创建版本。训练期报错是**模型级声明**：请求仅 `signature`，不选择/不标记具体样本、不追加数据，界面显示 `fit_mode` 而非训练标签数；预测反馈仍通过模型回执 `sample_id` 原样回传，两类按钮同时存在、仅对建议方向加重；符合模型层“每次反馈都保存新版本、`applied=false` 仍版本化”的契约。`feedback_available=false` 时只显示“反馈暂不可用”，不显示可提交按钮。新增接口先做权限门控与审计，再转发给模型层。
- **告警快捷反馈**：每条告警的按钮只使用网关为该告警保存的 `model_feedback` 引用，不按签名猜样本、不取“最新样本”；无引用时禁用并提示。快捷反馈复用 `model_feedback.js` 的确认对话框、错误提示与请求，不新建反馈通道；成功后只刷新工单视图，不修改告警状态、不代替确认/解决/转单。按钮是否显示取决于 `models.fine_tune`，由后端再次门控。
- **注入重试与事实一致**：重试只重复调用公开的候选注入方法，保留每次事件回执；只有真实 `outcome_kind="prediction"` 且 `predictions[].is_anomaly is True` 才报告有效，训练期/模型失败/达到上限/未分类都如实停止并返回原因。前端 toast 显示尝试次数；未判异候选不会产生告警，也不修改模型阈值。达到上限的提示引导到“异常漏报”，不把候选说成真实异常或已生成告警。
- **兼容与能力探测**：模型层当前 `0.3.0`；宿主仍通过 `hasattr`/`callable` 探测三项能力并在 `/api/system/processes.runtime.model_capabilities` 暴露，不单凭 `__version__` 推断。前端只读取公开 `ModelInfo`/`ArtifactInfo` 字段：模型详情展示 `dataset_capacity`/`dataset_samples`/`dataset_evicted`/`pending_training_samples`，再适应文案改为重新训练，预测事件原样保存 `training_saved`；不读写模型内部 `datasets/` 等文件。历史 schema 1/2/3、format 1/2/3 成果由模型层迁移折算（旧逐样本标签只折算为模型级含异常假设，format 1 归一为 `legacy`），前端只显示“旧版成果”/拟合依据。数据获取 `DatasetCatalog` 5 项目录由 API 动态传入，数据集页不硬编码三份。

## 5. 审计发现与处置

| 发现 | 处置状态 |
|---|---|
| 0.1.0：宿主父进程监视线程造成 Python 退出 fatal error 与约 10 s 停止超时 | 已修复（原始 fd `os.read`）；Python E2E 与宿主日志验证 |
| 0.1.0：退出登录停宿主期间并发轮询触发 401，认证页提前出现并残留对话框 | 已修复（后端先停后撤销、前端 loggingOut 守卫、closeAllModals 兜底）；主 Chrome E2E 验证 |
| 0.1.0：运行中模型的“训练样本”误用 `ModelInfo.training_samples`（激活后缓冲清零为 0） | 已修复为显示当前激活成果的“校准样本”；主 Chrome E2E 验证 |
| 0.2.0：通知弹窗在页面模块闭包中直接引用局部 `badge` 造成运行时错误 | 抽为模块级 `badgeMarkup` 后通知列表/徽标正常；工单 Chrome E2E 覆盖通知操作 |
| 0.2.0：告警/工单筛选变更时旧事件处理会重复加载或丢失未提交的输入值 | 改为从可见筛选控件读值并按 `commit` 区分即时/手动筛选；探针与 E2E 验证 |
| 0.2.0：打开工单详情时非派工动作也先拉维修人员列表，放大点击延迟 | 仅派工动作获取/刷新人员列表；操作按钮响应正常 |
| 0.2.0：浏览器关闭标签或连接中断时响应写入产生 `ConnectionAbortedError` 噪声；高并发验收偶发连接拒绝 | 捕获连接断开异常并关闭连接；网关监听排队容量提升至 128、内部宿主 64 |
| 0.2.0：`run_workorders_e2e.py` 直接运行缺少项目 `tests` 包路径 | 补充 `sys.path` 后正式命令可独立运行，8 项通过 |
| 0.2.0：主 E2E 临时运行目录清理时 Windows 短暂占用宿主日志文件（WinError 32） | 仅测试 harness 清理问题，不影响被测功能；重试/忽略临时目录清理并保持产品进程正常停止，非产品缺陷 |
| 0.3.0：数据获取预置配置由 3 扩至 5，旧的“三份”文案与 E2E 计数已失效 | 数据集页改为按 `/api/profiles` 数量动态渲染；E2E、README、API、自审计与清单同步为 5（4 实验室设备 + 1 泛机械设备）；新增两台超低温冰箱回归检查 |
| 0.3.0：模型层功能增量沿用版本号 `0.1.1`，无法只凭 `__version__` 判断是否有反馈/自动转正接口 | 模型宿主用 `hasattr`/`callable` 做能力探测并在 `/api/system/processes.runtime.model_capabilities` 暴露；前端对应按钮与接口按新权限启用，Python 集成测试断言三项能力 |
| 0.3.0：预测反馈的 `false_negative` 在目标判定已满足时返回 `applied=false`，容易误解为失败 | 仍属于成功调用（模型层每次反馈保存新版本）；界面提示“已保存反馈并生成新版本；目标判定已满足，阈值保持…”，测试覆盖 `applied=false` 语义 |
| 0.3.0：Chrome 新功能用例的测试探针在强制关闭网关后，Windows 仍短暂占用宿主日志（WinError 32） | 属测试 harness 临时目录清理问题；新增/既有集成类使用 `ignore_cleanup_errors=True`，E2E runner 自行清理临时目录，断言与产品行为不受影响 |
| 0.4.0：用户点击“立即注入异常候选”后页面没有告警，表现为按钮无作用 | 复核默认数据与数据获取日志：两次 `acquisition.inject_anomaly` 均成功到达模型并产生预测，但模型判为正常（其中一条 `input_kind=anomaly` 分数约 0.5028、阈值 0.5845、`is_anomaly=false`），因此没有告警；见第 5 节。修复为有界重试到模型判异，并明确返回未命中/训练期原因；不会伪造告警 |
| 0.4.0：告警 DTO 没有模型样本引用，无法从告警直接反馈 | 前端网关逐条调用公开 `ingest_acquisition_event`，将告警 id 与同一事件预测行的 `sample_id` 关联并持久化到侧边文件；告警响应追加 `model_feedback`，不修改工单模块 schema；测试与 Chrome E2E 验证 |
| 0.4.0：升级前的旧告警没有侧边样本关联 | 属于信息缺失而非可伪造项：显示“暂无可反馈样本”，等待新判异观测刷新；新关联保存在前端侧边文件，删除/损坏时可自愈但不猜测样本 |
| 0.4.0：默认预置配置对异常候选的判异命中率不同 | 临时网关实测：`lab_batch_distillation` 26/40、`lab_circulation_loop_skab` 40/40、`general_hydraulic_test_rig` 5/40（40 次候选中的判异次数；首中分别为第 2、1、6 次）。因此 20 次上限不保证每种配置都命中；界面会如实提示并保留每次事件。属于模型阈值/特征与输入分布问题，不在前端篡改 |
| 0.4.0：默认网关仍运行旧 0.3.0 进程，页面后端接口与源码不一致 | 最终通过公开接口退出旧会话/停止旧网关后用根目录 `LabMonitor.exe` 平滑重启到 0.4.0；保留默认数据，两个宿主恢复 running，无活动流（3.10） |
| 0.5.0：模型层训练期报错改为模型级拟合假设，不再标记具体样本；纯正常假设下全部训练样本判常，旧“有界注入必定命中”先验不再成立 | 前端请求与 UI 移除样本选择器并改为一个“报告训练期异常”入口，展示 `fit_mode`；仅需要判异演示/告警的用例先报告训练期异常再转正。测试同步更新，不伪造告警；操作说明见 `USER_GUIDE.md` 2.4 |
| 0.6.0：注入按钮原先最多重试 20 条直到模型判异，且无标注液压配置的合成逻辑内嵌在引擎中 | 按用户要求改为单次注入：有标注数据集直接选取一条已标注异常窗；无标注数据集由数据获取层独立随机生成模块/脚本生成一份异常数据（`provenance=random_generated_anomaly`）；网关移除重试、页面与文档同步，测试验证旧重试字段被忽略且每次仅 1 条事件 |

## 6. 写入边界与未改动声明

- 本组写入/修改仅在 `groups/frontend/**`；根目录 `LabMonitor.exe` 未改动（本组交付的既有构建产物）。
- 前端模块修订（0.6.0）未修改 `groups/model_layer/**`、`groups/work_order/**` 的源码、测试、文档或存储格式。同一用户任务另行在 `groups/data_acquisition/**` 实现了随机异常生成模块/脚本、`has_annotations` 与单次注入分支，并按其资产清单更新了文档；前端只读取其公开字段。共享规则文件、根级文档未改动。
- 默认运行时目录位于仓库外，验收临时目录位于系统临时目录；未把运行时 `users.json`、`audit.jsonl`、`model_store/`、`work_order/store.json`、`alert_feedback_links.json` 或日志写入 `groups/`。0.3.0 → 0.4.0 的默认运行数据升级只在最终受控重启时由模型层按其公开逻辑迁移，未重置或删除用户/模型数据；工单存储与旧告警保留。
- 最终清理后，正式资产只保留源码、测试、文档、`ASSET_MANIFEST.json` 与 18 张正式截图（01–18）；`tests/node_modules`、`__pycache__`、临时探针脚本与 `_wo-*`/`_model-*` 检查截图均移除。`tests/package-lock.json` 保留用于复现依赖安装。

## 7. 残余风险与明确限制

1. **无密码的本机身份不是生产鉴权**：按当前需求只做本地身份选择/注册；本地文件可被本机用户直接编辑，网关 API 可被本机任意进程尝试访问（无速率限制）。生产前必须接入真正身份认证、TLS/代理与安全审计。
2. **启动器不是自带运行时的独立安装包**：依赖机器上已安装的 Python 3.11+、scikit-learn 1.9.1 等；环境不满足时明确报错。
3. **数据获取层固定快照与内存历史**：当前 5 份预保存配置（4 个实验室设备 + 1 个泛机械设备，含两台超低温冰箱），事件历史最多 200 条，宿主重启后活动流与事件历史丢失；后台同步约每秒一次，极端情况下两次同步之间滚出 200 条窗口的事件将无法找回，不会伪造。模型成果、本机身份、审计与工单状态持久化。
4. **工单策略不可在线编辑**：健康窗口/SLA/告警分级采用 `work_order 0.1.0` 默认策略，仅可在界面查看口径；不提供定时再适应调度。备件更换只登记，不含库存/成本；不提供独立维保计划、设备台账、报表审批。
5. **单机单写者**：工单模块无跨进程写锁，同一 `storage_dir` 只能由一个网关写入；启动器复用健康网关。多标签页共用同一后台、无多租户隔离。
6. **统计无时间窗**：MTTR、响应、分布、备件与设备故障均为累计值，不支持任选时间段过滤，属于工单模块 0.1.0 的公开能力范围。
7. **权限与管理 UI 有限**：本机账号无密码；系统管理员不能在 UI 中修改本机身份角色或删除账号。工单名册人员由管理员单独登记，未入册维修人员只能只读；这是工单模块业务规则，不是本机身份自动映射。
8. **浏览器自动化依赖仅用于验收**：`playwright-core` 不随网页运行时加载；E2E 要求全新运行目录与可用 Chrome/Edge。正式交付不含 `tests/node_modules`。
9. **模型层新能力的时间与窗口约束**：24 小时自动转正没有后台定时线程，仅在到期后的下一次模型初始化/查询/输入触发（前端约 5 秒轮询），若长时间无访问则延后；近期预测反馈查找表默认每模型 512 条 FIFO，旧 `sample_id` 会返回 404；页面只通过事件回执收样，训练/失败事件不产生反馈入口，训练样本若早于当前 200 条事件历史则无法从页面定位。每次反馈都会新增版本，包括目标阈值已满足时，频繁反馈会积累成果文件（可回退，不会自动清理）。
10. **告警快捷反馈的关联窗口**：告警 → 模型样本关联保存在前端侧边文件，随逐条历史同步建立；本版本上线前已存在且没有关联的告警（默认数据中的 `AL-000001`）只能显示“暂无可反馈样本”，直到该签名产生新的判异观测。关联文件的样本也可能随后超出模型层每模型 512 条的预测反馈滚动窗口（或模型被重新训练/替换）而返回 404；此时不会误用其他样本。删除/损坏侧边文件只影响快捷反馈，不影响告警与工单功能。
11. **异常注入不是“保证一次即告警”**：按钮保留数据获取层“异常输入候选”语义，每次只注入一条（有标注选一条已标注异常窗，无标注由随机生成脚本生成一份异常数据），不再自动重试；模型可能判常，界面会提示未生成告警，仍可对事件提交“异常漏报”或由用户再次点击。训练期只送入训练样本；模型或数据获取宿主停止时无法注入；未判异不伪造告警/健康异常。

以上限制均已在 README 与用户指南中说明，属于当前阶段边界或明确取舍，不影响前端模块在上述范围内的验收结论。
