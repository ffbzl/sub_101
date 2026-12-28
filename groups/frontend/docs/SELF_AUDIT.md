# 前端模块自审计记录

- **日期**：2026-12-28
- **版本**：前端 `0.2.0`；内嵌 `work_order 0.1.0`
- **范围**：`groups/frontend/**` 与根目录 `LabMonitor.exe`（用户要求生成的启动器）
- **只读依赖**：模型层 `groups/model_layer` 0.1.1；数据获取层 `groups/data_acquisition` 0.1.0；工单与维修层 `groups/work_order` 0.1.0
- **环境**：Windows；Python 3.12.2；scikit-learn 1.9.1；numpy 2.5.5；joblib 1.6.0；Node.js v26.13.1；Chrome 158.0.8127.38；playwright-core 1.66.1（仅验收，非运行时依赖）
- **审计结论**：`passed_with_declared_limits`（见第 7 节限制）

## 1. 需求追踪

| 需求来源 | 实现与证据 |
|---|---|
| 任务仅限于 GUI 前端，不触碰其他模块；仅调用公开接口 | 本组源码写入仅发生在 `groups/frontend/**`；根目录 `LabMonitor.exe` 未改动，SHA-256 与 0.1.0 一致。模型/数据获取/工单目录未被本组修改；工单模块只使用顶层公开导出 |
| 从模型模块获取信息并允许调用模型公开接口 | 模型管理页/详情/成果表读取公开 `list_models/get_model/list_artifacts`；管理员可调用 `promote/readapt/fallback`；数据获取宿主用公开 `process`；原始字段原样展示 |
| 本地身份选择/登录/注册，仅保存姓名与工号等信息，密码暂不实现 | 入口页三类身份卡片、本机账号选择、无密码注册；`users.json` 仅姓名/工号/角色/部门/时间；`password_enabled:false`；由 `test_auth_gateway.py` 验证 |
| 按文档自行设计主体页面初稿 | 六个工作区：监测总览、模型管理、数据接入、监测分析、工单与维修、数据集与来源；正式截图 01–16 |
| 退出时询问是否同时关闭模型进程与数据获取进程 | 退出模态框逐项复选，默认两项勾选；支持全关、全不关、只关一项；API 按 `acquisition → model` 停宿主后再撤销会话；主 E2E 与 Python E2E 验证 |
| 点击一个 `.exe` 开启服务，允许位于根目录 | 根目录 `LabMonitor.exe` 是 C# 启动器，隐藏启动网关、等待健康检查并打开默认浏览器；已有健康实例时复用。0.2.0 未变更启动器 |
| **用户新增要求一**：阅读 `groups/work_order/docs`，将工单与维修模块整合进前端 | 网关新增 `work_order_api.py`：唯一 `WorkOrderSystem`、模型状态/数据历史 RPC 适配、后台与读前同步、全部 `/api/work-orders/**` 路由、权限/CSRF/审计/错误映射。前端新增五标签页“工单与维修”、通知铃铛与徽标，并更新导航与样式。接口与边界见 `docs/API.md`、`docs/ARCHITECTURE.md` |
| **用户新增要求二**：训练已有数据的模型，使其输入数据时能预测 | 保留默认运行时数据，通过公开模型接口把已有 20 个训练样本的模型转正为 `active v1`；真实输入流返回 `prediction`，各版本/分数/告警语义由模型与工单模块给出。默认模型验证及独立隔离测试均有记录（3.8） |
| 为后续其他模块开发留出可用接口方法 | 本组对外公开 HTTP API（`docs/API.md`）；模型/数据/工单适配与页面分离；`work_order 0.1.0` 通过适配层接入，未把业务计算混入前端 |

## 2. 架构边界审计

### 2.1 只读依赖调用面

- `model_host.py` 只调用 `model_layer` 顶层公开的 `ModelManager`（`process/promote/readapt/fallback/list_models/get_model/list_artifacts/close`）与公开结果/配置/异常；不读取/写入 `registry.json`、`artifacts/`、`training/`，不访问私有成员。
- `acquisition_host.py` 使用 `DatasetCatalog`、`AcquisitionEngine` 及公开异常；`RemoteModelPort` 只实现公开 `process(signature, features)`。不调用无鉴权 `/dev/promote`，不使用独立调试服务作控制面。
- `work_order_api.py` 导入 `work_order` 顶层公开的 `WorkOrderSystem`、DTO 标签、`permissions_for_role`/`role_has_permission`、异常与 `AcquisitionSourceError`。网关只调用公开方法并把公开 DTO 追加 `ok:true` 返回；不读取 `work_order/store.json`，不修改工单模块源码/测试/文档。
- 已阅读三个依赖模块的公开集成文档与公开源码接口以核对字段；未写入对方资产。

### 2.2 单写者与孤儿进程

- 仅 `model_host` 构造 `ModelManager`；仅 `acquisition_host` 构造 `AcquisitionEngine`；仅前端网关构造并写入 `WorkOrderSystem`。没有第二个模型/数据/工单写者。
- 工单状态由 `WorkOrderSystem` 的进程内锁与原子落盘保护；`FrontendApp` 不直接写 `store.json`。同一 `storage_dir` 不得被两个网关同时使用，启动器对已运行实例复用。
- 子进程带启动级随机内部令牌，仅绑定 `127.0.0.1`；网关异常退出时 stdin 管道关闭触发宿主退出。0.1.0 已修复父进程监视线程读取 `sys.stdin.buffer` 导致的解释器收尾错误，改用原始 fd `os.read`。
- 工单同步线程 `frontend-work-order-sync` 仅在启用后台服务时启动；`FrontendApp.close()` 置停止事件并 join，`__main__` 在 finally 中调用；`--no-services` 不启动线程。

### 2.3 安全攻击面

- 浏览器访问仅回环；Host 白名单；写请求 Origin 校验；`application/json` 强制；JSON 体上限 256 KiB；HttpOnly + SameSite=Strict Cookie；已认证 `POST/PATCH/DELETE` 需 CSRF；静态路径逃逸被拒；CSP 禁止外部脚本/连接/对象。
- `PATCH` 与 `POST` 共用入口守卫与 CSRF 校验；工单人员更新对未知字段显式 400。工单路由先经网关认证/CSRF，再做模块角色权限和对象归属校验；不信任客户端提交的 actor/角色。
- 内部 RPC 不由浏览器可达：端口/令牌仅存于网关/宿主环境；`/api/system/processes` 不返回令牌或内部端口。
- 用户输入与模块返回字符串经后端校验、前端 `escapeHtml`/`textContent` 输出转义；工单通知与对象只按当前用户可见范围返回。E2E 无未捕获页面异常。
- 响应写入捕获浏览器中途关闭连接产生的 `ConnectionError/OSError`，避免日志噪声；网关与内部宿主增加监听排队容量。
- 限制：本机演示身份模型无密码、无 MFA、无速率限制、无传输加密（回环 HTTP），不构成生产安全边界。

## 3. 自动化验证记录

### 3.1 Python 网关/权限/静态测试（`test_auth_gateway.py`，6 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 -m unittest discover -s tests -v`

1. `test_health_options_and_unknown_session`：健康、role/public accounts 结构、无密码标记、未登录 `/api/auth/me` 401；
2. `test_registration_validation_duplicate_and_plain_local_storage`：姓名/工号/角色校验、工号大小写不敏感重复、落盘不含 password/password_hash、自动登录与只读权限集合；
3. `test_login_logout_csrf_and_session_invalidation`：不存在账号 404、无 CSRF 403、合法 CSRF 到宿主 503、非法 close 400、退出后旧 Cookie/CSRF 失效；
4. `test_role_permissions_are_checked_before_service_access`：维修人员被 403 拦在模型写/训练列表/数据控制/系统控制/审计之前，允许的只读被路由到宿主；管理员可过角色门但受限；系统管理员审计含动作；
5. `test_static_security_headers_and_request_guards`：404/415/Host 403/跨源 POST 403、HTML CSP 与中文标题、带查询串 JS 正常、路径逃逸 404；
6. `test_accounts_persist_while_sessions_are_in_memory`（独立类）：重启后账号保留、内存会话自然失效。

### 3.2 Python 真实模型/数据获取端到端（`test_end_to_end.py`，1 项通过）

测试在临时目录以 `python -m frontend --port 0` 启动隔离网关，真实加载 `model_layer 0.1.1`、`data_acquisition 0.1.0`、scikit-learn 1.9.1；网关版本断言读取 `frontend.__version__`（0.2.0）。

覆盖：数据接入从 `training` 累计样本 → 转正 v1 → 真实预测与异常候选注入；再适应 v2、非法污染率、回退 v1、就近现存版本、再适应 v3 的版本语义；维修人员仅见 active 模型且数据控制被拒；实验室管理员权限；审计；退出关闭/重启宿主；模型宿主单独停止时失败事件与恢复；整平台停止后重启持久化。

### 3.3 Python 工单全链路集成（`test_work_order_integration.py`，1 项通过）

测试以隔离临时目录启动真实网关与宿主，使用真实模型和数据获取事件（非伪造预测）：

- `/api/work-orders/meta` 模块版本 `0.1.0` 与角色权限集；本机维修人员未入名册时的状态；名册登记/重复 409/部分 PATCH（显式 `False` 保留）/未知字段 400；
- 数据获取产生训练事件：管理员状态可见训练中设备且 `health.available=false`、`stale_reasons=["model_training"]`，维修人员状态不含该签名；
- 转正后真实预测使健康分可用且落在 0–100；注入异常候选触发真实告警，自动分派给名册人员；维修人员被 403 拦在确认/建单/派工等管理动作外；
- 告警确认 → 转单（重复转单幂等返回同单）→ 告警 `converted`；手工建单 → 自领 → 受理 → 管理员取消；告警工单受理 → 诊断记录 → 备件更换（缺备件 400）→ 完成报工 → 管理员退回重办 → 再次完成 → 验收关闭，告警随工单变为 `resolved/work_order_closed`；
- 通知受众隔离、单条/全部已读、越权读取不可见通知 404；统计包含 MTTR、平均响应、备件用量、设备故障、状态计数；
- 再适应 v2 后健康为 stale（`model_version_changed`、`score=null`、保留 `last_known_score`），收到 v2 预测后恢复；
- 仅停模型宿主：状态接口 503 `model_state_unavailable`，告警/工单/统计仍 200；重启模型后恢复；工单详情已关闭状态保留；
- 审计含全部关键写动作，且非法备件记录失败也以 `outcome=error` 入审计。

### 3.4 JavaScript 纯函数/图表单元测试（`tests/utils.test.mjs`，5 项通过）

命令：`node --test tests/utils.test.mjs`

1. 事件汇总严格区分 training、prediction normal/anomaly、error；
2. `predictionPoints` 忽略训练/失败事件、按 event_id 排序并保留逐事件阈值与版本；
3. CSV 引号/逗号/换行转义；
4. 原始分数格式化、百分比与 HTML 转义；
5. SVG 折线/直方图/环图包含逐点阈值虚线、判异标记、空数据安全，不出现 NaN。

### 3.5 主流程 Chrome E2E（`tests/e2e.mjs`，15 项通过）

在独立全新运行目录启动真实网关与宿主，使用 Chrome 158 headless、`playwright-core 1.66.1`、1440×1000、`locale=zh-CN`。覆盖身份入口/无密码注册、数据流训练、转正 v1、异常注入、再适应/回退、总览、分析筛选与 CSV、数据集、退出全关/全不关/重启、维修人员只读、管理员停止平台及无意外浏览器错误。正式截图 `01-auth.png` … `12-stopped.png` 由该流程生成；版本切到 0.2.0 后已重跑并重新生成截图。

### 3.6 工单 Chrome E2E（`tests/workorders_e2e.mjs` + `run_workorders_e2e.py`，8 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 tests/run_workorders_e2e.py`

脚本自行创建 `lab-monitor-workorders-e2e-*` 临时目录并通过 `GatewayProcess` 启动网关，不接触默认数据目录；Chrome 1440×1000 headless：

1. 全新入口通过界面注册系统管理员；
2. 管理员在“维修团队”登记维修人员；
3. 启动真实数据流 → 训练 → 转正 → 注入候选得到真实判异 → 页面健康卡与告警卡；确认、分派、转单并生成关联工单；
4. 管理员退出但不关闭宿主；维修人员注册并登录；
5. 维修人员受理告警工单、填写备件更换记录、完成报工；
6. 维修人员自领/受理手工工单并标记通知已读；
7. 管理员验收关闭关联工单、告警随单解决、取消手工工单、编辑名册、查看策略口径与统计并处理通知；
8. 无 `pageerror`、无预期外 console error。

正式截图 `13-workorders-health.png`、`14-workorders-alerts.png`、`15-workorders-order.png`、`16-workorders-stats.png` 由该流程生成。

### 3.7 移动端 Chrome 390×844

- 工单与维修五个标签页分别检查 `document.documentElement.scrollWidth == innerWidth == 390`，均无横向溢出；侧栏抽屉可打开。
- 既有身份入口、总览、模型管理、数据接入、数据集与来源的 390px 检查保持通过。移动端检查截图为临时文件，不列入资产。

### 3.8 已有运行数据与模型转正验证（默认目录，非临时目录）

- 默认运行时目录为 `%LOCALAPPDATA%\LabMonitorData\frontend`，未重置；保留原管理员账号（工号 `111`）。
- 原模型 `实验室设备-间歇精馏装置-M202210` 为 `training`、训练样本 **20**；通过公开 `POST /api/models/promote` 转正为 **active v1**，阈值 `0.5844553046496846`、污染率 `0.05`，成果版本 `[1]`，成果数 1。
- 以 `interval=0.5s` 启动现有签名的 `lab_batch_distillation` 输入流：首条及后续事件均为 `prediction`、`model_version=1`、`ok=true`；观测到的 3 条分数为 `0.4546`、`0.4156`、`0.5839`，`is_anomaly` 均为 `false`（模型原始结果）。
- 工单系统同步后 `health.available=true`、`score=100.0`、`band=healthy`、`observation_count=3`。该验证样本未判异，因此默认数据未产生新告警；告警→工单→维修闭环由隔离集成测试和 Chrome E2E 验证。
- 验证后停止测试流、输入间隔恢复 `2.0s`；最终模型 active v1、模型与数据获取宿主均 running、无活动流。默认网关最终以 0.2.0 代码重启并再次核对上述状态。

### 3.9 启动器验证（沿用 0.1.0 验收，0.2.0 未改动 exe）

- `scripts/build_exe.ps1` 使用系统 `csc.exe` 构建根目录 `LabMonitor.exe`。本次核对大小 11264 bytes，SHA-256 `7d7354e48cf29ffe5c4dc4f677b97549d871f25d10cc3bfac48e60dedb356613` 未变。
- 全新临时目录以 `LAB_MONITOR_NO_BROWSER=1` 启动：自动发现 conda Python，约 4.6s 健康；再次启动约 1.0s 复用同一网关；网关闭环回环与 Host 限制、内部令牌、孤儿防护均已验证。
- 0.2.0 默认数据验证中再次实际使用 `LabMonitor.exe` 平滑重启现有网关（先公开 API 停止旧网关），原数据保留且健康。

## 4. 人工代码审查要点

- **状态与竞态**：工单页面轮询在当前标签页隐藏、模态打开或筛选输入聚焦时跳过；写操作后刷新当前页；退出/切换身份释放定时器与监听。工单同步失败不会杀掉线程；`AcquisitionSourceError` 静默，其他异常限频记日志。
- **职责边界**：工单计算、状态机、通知与统计来自 `work_order`；前端不改写/不重算。模型宿主离线时健康状态接口明确失败，不用旧分替代当前值；训练/失败事件不生成健康或告警。
- **安全**：所有写入口先认证/CSRF/Origin/JSON，再角色与对象归属检查；维修人员状态不返回纯训练模型；通知按受众隔离；错误消息以纯文本/toast 渲染。
- **可用性**：无外部字体/图表库/网络请求；空状态、加载骨架、错误提示、键盘焦点陷阱、Escape 关闭、ARIA 标签、移动侧栏、prefers-reduced-motion 均有实现。
- **数据呈现伦理**：异常分数没有被写成概率；健康分是工单模块基于模型原始预测的滚动指标，页面注明“待新版本数据确认”；异常候选不被写成模型判异；训练接收不等于正常；统计口径（MTTR/响应/全量累计/备件仅登记）在页面和文档中说明。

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

## 6. 写入边界与未改动声明

- 本组写入/修改仅在 `groups/frontend/**`；根目录 `LabMonitor.exe` 未改动（本组交付的既有构建产物）。
- 未修改 `groups/model_layer/**`、`groups/data_acquisition/**`、`groups/work_order/**` 的源码、测试、文档或存储格式。`groups/work_order/` 与根目录若干资料在本次会话开始时为仓库未跟踪/原有文件，不是本组写入。共享规则文件、根级文档也未由本组修改。
- 默认运行时目录位于仓库外，验收临时目录位于系统临时目录；未把运行时 `users.json`、`audit.jsonl`、`model_store/`、`work_order/store.json` 或日志写入 `groups/`。
- 最终清理后，正式资产只保留源码、测试、文档、`ASSET_MANIFEST.json` 与 16 张正式截图（01–16）；`tests/node_modules`、`__pycache__`、临时探针脚本与 `_wo-*` 检查截图均移除。`tests/package-lock.json` 保留用于复现依赖安装。

## 7. 残余风险与明确限制

1. **无密码的本机身份不是生产鉴权**：按当前需求只做本地身份选择/注册；本地文件可被本机用户直接编辑，网关 API 可被本机任意进程尝试访问（无速率限制）。生产前必须接入真正身份认证、TLS/代理与安全审计。
2. **启动器不是自带运行时的独立安装包**：依赖机器上已安装的 Python 3.11+、scikit-learn 1.9.1 等；环境不满足时明确报错。
3. **数据获取层固定快照与内存历史**：三份预保存配置，事件历史最多 200 条，宿主重启后活动流与事件历史丢失；后台同步约每秒一次，极端情况下两次同步之间滚出 200 条窗口的事件将无法找回，不会伪造。模型成果、本机身份、审计与工单状态持久化。
4. **工单策略不可在线编辑**：健康窗口/SLA/告警分级采用 `work_order 0.1.0` 默认策略，仅可在界面查看口径；不提供定时再适应调度。备件更换只登记，不含库存/成本；不提供独立维保计划、设备台账、报表审批。
5. **单机单写者**：工单模块无跨进程写锁，同一 `storage_dir` 只能由一个网关写入；启动器复用健康网关。多标签页共用同一后台、无多租户隔离。
6. **统计无时间窗**：MTTR、响应、分布、备件与设备故障均为累计值，不支持任选时间段过滤，属于工单模块 0.1.0 的公开能力范围。
7. **权限与管理 UI 有限**：本机账号无密码；系统管理员不能在 UI 中修改本机身份角色或删除账号。工单名册人员由管理员单独登记，未入册维修人员只能只读；这是工单模块业务规则，不是本机身份自动映射。
8. **浏览器自动化依赖仅用于验收**：`playwright-core` 不随网页运行时加载；E2E 要求全新运行目录与可用 Chrome/Edge。正式交付不含 `tests/node_modules`。

以上限制均已在 README 与用户指南中说明，属于当前阶段边界或明确取舍，不影响前端模块在上述范围内的验收结论。
