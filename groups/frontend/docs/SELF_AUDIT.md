# 前端模块自审计记录

- **日期**：2026-12-28
- **范围**：`groups/frontend/**` 与根目录 `LabMonitor.exe`（用户要求生成的启动器）
- **基线依赖**：模型层 `groups/model_layer` 0.1.1；数据获取层 `groups/data_acquisition` 0.1.0
- **环境**：Windows；Python 3.12.2；scikit-learn 1.9.1；numpy 2.5.5；joblib 1.6.0；Node.js v26.13.1；Chrome 158.0.8127.38；playwright-core 1.66.1（仅验收，非运行时依赖）
- **审计结论**：`passed_with_declared_limits`（见第 7 节限制）

## 1. 需求追踪

| 《前端模块设计要求.txt》/ 选题要求 | 实现与证据 |
|---|---|
| 任务仅限于 GUI 前端，不触碰其他模块；仅留接口方法、不越级实现其他模块 | 写入只发生在 `groups/frontend/**` 与根目录 `LabMonitor.exe`；模型/数据获取目录未改动。模型宿主只经公开 `ModelManager`，数据获取宿主只经公开 `DatasetCatalog/AcquisitionEngine`；不实现工单、健康度、告警等 |
| 从模型模块获取信息并允许调用某些模型接口 | 模型管理页/详情/成果表读取公开 `list_models/get_model/list_artifacts`；管理员可调用 `promote/readapt/fallback`；数据获取宿主用公开 `process`。原始字段原样展示 |
| 登录与注册：身份选择/登录/注册；仅本地保存姓名与工号等信息；密码暂不实现 | 入口页三类身份卡片 + 本机账号选择 + 注册；`users.json` 仅姓名/工号/角色/部门/时间；`password_enabled:false`；无任何密码输入或存储；见 `test_auth_gateway.py` |
| 按文档自行设计主体页面初稿 | 五个工作区：监测总览、模型管理、数据接入、监测分析、数据集与来源；截图 01–08 |
| 工单与维修交给其他小组；当前聚焦模型控制与数据可视化 | 无工单/维修/维保页面、无相应后端数据或伪造内容；分析页只做原始模型结果可视化与描述统计 |
| 退出模块，询问用户是否同时关闭后台的模型模块进程与数据获取模块进程 | 退出模态框逐项复选；默认两项勾选；支持只关模型/只关数据/全不关；API 按 `acquisition → model` 停宿主并先停后撤销会话；E2E 验证全关、全不关、重新启动；Python E2E 额外验证仅关模型时数据层明确记录失败并在恢复后恢复成功 |
| 成品需点击一个 `.exe` 开启服务，允许保存在文件夹根目录 | `LabMonitor.exe` 位于根目录，C# 启动器隐藏启动网关、等待健康检查、打开默认浏览器；实测首次健康就绪约 4.6 s、再次运行约 1.0 s 复用同一网关；`build_exe.ps1` 可重建 |
| 为后续其他模块开发留出可用接口方法 | 本组对外公开 HTTP API（`docs/API.md`）；内部模型/数据宿主适配与前端页面分离；工单等后续页面可加入 `ROUTES`，不预造数据 |

## 2. 架构边界审计

### 2.1 只读依赖调用面

- `model_host.py` 导入 `model_layer` 顶层导出；调用 `ModelManager` 的公开方法 `process`、`promote`、`readapt`、`fallback`、`list_models`、`get_model`、`list_artifacts`、`close`，读取公开 `ModelInfo`、`ArtifactInfo`、`ModelConfig` 等。无 `model_layer.manager._*` 或内部字典访问；无任何直接对 `registry.json`、`artifacts/`、`training/` 的读写。
- `acquisition_host.py` 使用 `DatasetCatalog`、`AcquisitionEngine`、公开异常与 `engine.status/history/start_device/stop_device/inject_anomaly/set_interval/pause/resume/tick`。`RemoteModelPort` 只实现公开端口协议 `process(signature, features)`；模型选择/转正仍由模型模块负责。
- 不调用数据获取模块的无鉴权 `/dev/promote`；不把独立调试服务作为后端。
- 读取了对方 `docs/INTEGRATION.md`、`docs/LLM_INTEGRATION.md`、`README.md`、`ASSET_MANIFEST.json` 与顶层公开源码来核对字段和异常；未修改它们。

### 2.2 单写者与孤儿进程

- 仅有 `model_host` 构造 `ModelManager`。数据获取宿主通过回环 RPC 调模型 `process`，无第二个模型管理器。
- 子进程带启动级随机内部令牌，仅绑定 `127.0.0.1`；网关异常退出时 stdin 管道关闭触发宿主 `os._exit(0)` 自保，避免残留重复写者。
- 审计期间发现并修复：父进程监控线程原先读取 `sys.stdin.buffer` 导致解释器退出时 `Fatal Python error: _enter_buffered_busy`，且优雅停止会拖到 10 s 超时；改成 `os.read(fd, 1)` 后宿主日志干净，两个宿主关闭约 0.6 s 完成。证据见 `docs/ARCHITECTURE.md` 2.1 与 Python 端到端测试。

### 2.3 安全攻击面

- 浏览器访问仅回环；Host 白名单；POST Origin 校验；`application/json` 强制；JSON 体上限；HttpOnly + SameSite=Strict Cookie；登录后所有 POST 需 CSRF；静态路径逃逸被拒；CSP 禁止外部脚本/连接/对象。
- 静态与数据 API 分开：`/api` 仅 JSON；未知 API 404，未知静态 404，错误 405/415 有结构化响应。测试覆盖 Host 伪造、Origin 伪造 POST、缺 CSRF、无会话访问、角色越权与静态 `..` 逃逸。
- 内部 RPC 不由浏览器可达：端口与令牌仅存于网关/宿主环境；`/api/system/processes` 不返回令牌或内部端口。
- 用户输入全部经后端规则校验与前端 `escapeHtml`/`textContent` 输出转义；E2E 没有未捕获页面异常。
- 限制：这是本机演示身份模型，无密码、无 MFA、无速率限制、无传输加密（回环 HTTP），不构成生产安全边界。

## 3. 自动化验证记录

### 3.1 Python 网关/权限/静态测试（`test_auth_gateway.py`，6 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 -m unittest tests.test_auth_gateway -v`

1. `test_health_options_and_unknown_session`：健康、role/public accounts 结构、无密码标记、未登录 `/api/auth/me` 401；
2. `test_registration_validation_duplicate_and_plain_local_storage`：姓名/工号/角色校验、工号大小写不敏感重复、落盘不含 password/password_hash、自动登录与只读权限集合；
3. `test_login_logout_csrf_and_session_invalidation`：不存在账号 404、无 CSRF 403、合法 CSRF 到宿主 503、非法 close 400、退出后旧 Cookie/CSRF 失效；
4. `test_role_permissions_are_checked_before_service_access`：维修人员被 403 拦在模型写/训练列表/数据控制/系统控制/审计之前，允许的只读被路由到宿主（503）；实验室管理员可过角色门但不可审计/关闭平台；系统管理员审计含动作、非法 targets/version 400；
5. `test_static_security_headers_and_request_guards`：404/415/Host 403/跨源 POST 403、HTML CSP 与中文标题、带查询串 JS 正常、路径逃逸 404；
6. `test_accounts_persist_while_sessions_are_in_memory`（独立类）：重启后账号保留、内存会话自然失效。

### 3.2 Python 真实模块端到端（`test_end_to_end.py`，1 项通过）

命令：`C:\Users\ffbzl\miniconda3\python.exe -X utf8 -m unittest discover -s tests -v`  
测试自己以 `python -m frontend --port 0` 启动隔离网关，真实加载 `model_layer 0.1.1`、`data_acquisition 0.1.0`、scikit-learn 1.9.1；所有运行数据在 `TemporaryDirectory`。

覆盖：

- 数据接入实际运行：`interval=0.05`、`lab_circulation_loop_skab`、自定义签名；首事件 `training`，连续累计训练样本；模型出现在管理员训练列表、详情无成果；
- 转正生成 v1；随后出现真实预测；异常候选注入返回 `PredictionBatch`，`is_anomaly`/`anomaly_score` 保持模型原始值，阈值与激活版本一致；
- 再适应 0.1 → v2；非法污染率 0.6 返回 400 且当前版本仍 v2；回退 v1；请求 v99 按“就近现存”解析到 v2；再次再适应 → v3（证明回退不消费计数器）；成果列表 [1,2,3]；
- 维修人员仅见运行中模型、不见训练中签名；训练中详情 403；全部模型/数据控制 403；允许的只读 200；进程快照不暴露日志字段；
- 实验室管理员可见训练中模型，暂停/恢复采样、再适应到 v4；不可审计、不可关闭平台；
- 系统管理员审计包含成功与被拒绝的宿主操作；
- 退出并关闭两个宿主 → 重新登录看到两者 stopped → `/api/system/start` 恢复 → 模型成果 v1..v4 保留、数据流清空（宿主重启语义）；
- 单独停止模型宿主，数据获取宿主保持运行并记录 `RemoteModelCallError` 失败事件（不伪装正常）；再次启动模型宿主后同一数据流注入恢复为 `training` 成功（证明固定内部地址/令牌与恢复链路）；
- 通过 API 停止整个平台，网关返回码 0；同一数据目录重启后以原账号登录，saved active model 的四个版本与两个训练中模型的已提交训练状态均恢复；随后退出清理。

结果：整套 `unittest discover` **7 tests passed**（约 25–27 s）。

### 3.3 JavaScript 纯函数/图表单元测试（`tests/utils.test.mjs`，5 项通过）

命令：`node --test tests/utils.test.mjs`

1. 事件汇总严格区分 training、prediction normal/anomaly、error；
2. `predictionPoints` 忽略训练/失败事件、按 event_id 排序并保留逐事件阈值与版本；
3. CSV 引号/逗号/换行转义；
4. 原始分数格式化、百分比与 HTML 转义；
5. SVG 折线/直方图/环图包含逐点阈值虚线、判异标记、空数据安全，不出现 NaN。

结果：**5 tests passed**（约 80 ms）。

### 3.4 Chrome 端到端验收（`tests/e2e.mjs`，15 项通过）

真实运行方式：清空临时 `LAB_MONITOR_HOME` 后运行根目录 `LabMonitor.exe`（`LAB_MONITOR_NO_BROWSER=1`）→ 健康检查与宿主就绪 → `playwright-core 1.66.1` 驱动系统 Chrome 158，headless，1440×1000，`locale=zh-CN`。截图存于 `docs/screenshots/01-auth.png` … `12-stopped.png`。

15 项通过：

1. 全新身份入口：三角色卡片、无密码输入框、无预置账号；
2. 注册系统管理员并进入总览；两宿主运行中；
3. 数据接入：改间隔 0.2s、启动精馏配置、收到训练回执并显示流卡片；
4. 模型管理：训练中 → 转正并生成 v1，成果表出现 v1；
5. 注入两个异常候选，事件 feed 出现真实模型判常/判异（toast 与事件一致）；
6. 再适应 0.1 生成 v2；回退到 v1；指标“校准样本”显示当前成果样本数；
7. 总览：KPI、折线图、结果环图、阈值图例与最近事件；
8. 分析：分数折线、直方图、输入候选 × 判定矩阵、按输入来源筛选收窄明细；CSV 下载文件名与内容大小有效；
9. 数据集：三张 profile 卡、实验室/泛机械标识与“运行时不联网”横幅；
10. 退出登录框含两组复选（默认勾选）；全选后关闭双宿主并回到身份页，无残留模态层；
11. 重新登录看到两宿主 stopped；在“后台服务”启动后均 running；操作留痕显示在模态内；
12. 退出登录但不勾选任何后台关闭项 → 两宿主保持运行；
13. 注册维修人员：模型页只读 pill/无管理动作/仅一个运行中筛选；数据接入页无表单/无注入/无暂停按钮与只读横幅；
14. 系统管理员重新登录并在“后台服务”确认关闭整个平台 → 显示“平台服务已停止”页；
15. 无 `pageerror`、无预期外 console error（仅允许登录到已停止宿主期间的 503 资源失败提示）。

补充人工/脚本化浏览器验收：

- Chrome 390×844 移动视口：身份入口、总览、模型管理、数据接入、数据集与来源的 `documentElement.scrollWidth == innerWidth == 390`；菜单按钮可见；打开抽屉后侧栏 `x=0`；总览服务状态条能随全局服务轮询从旧状态同步到“模型与数据管道已就绪”；无 pageerror。移动端截图为临时检查文件，已清理，不列入资产。

### 3.5 启动器验证

- `scripts/build_exe.ps1` 用系统 `csc.exe` 成功构建根目录 `LabMonitor.exe`（11264 bytes，SHA-256 `7d7354e48cf29ffe5c4dc4f677b97549d871f25d10cc3bfac48e60dedb356613`）。
- 清空 `LAB_MONITOR_HOME` 临时目录后以 `LAB_MONITOR_NO_BROWSER=1` 实际运行 `LabMonitor.exe`：进程自动发现 conda Python、隐藏启动网关、4.6 s 内 `/api/health` 通过；7 s 内两宿主日志 ready；子进程为 `python -m frontend`（父）+ `model_host`、`acquisition_host`（子），无额外 `LabMonitor.exe` 残留。
- 运行中再次启动 `LabMonitor.exe`：约 1.0 s 正常退出 0，健康检查仍是同一网关 PID/URL，无第二个网关实例。
- E2E 最后一步经网页“停止整个平台”使网关与两个宿主停止；随后端口健康检查失败、无相关 Python 进程残留，宿主日志无 fatal error。

## 4. 人工代码审查要点

- **状态与竞态**：页面轮询在 `document.hidden` 或模态打开时跳过；退出登录时后端先停宿主再撤销会话，前端 `loggingOut` 守卫并发 401；路由切换以 epoch 丢弃旧页面异步结果并清理轮询；切换身份/平台停止调用 `closeAllModals()` 避免模态残留。
- **职责边界**：模型层原始结果字段原样透传；数据获取实体不在前端重算；不读取 `registry.json`/成果文件；不将 `/dev/promote` 暴露给浏览器；不实现其他组页面。
- **安全**：后端优先做角色/CSRF 检查再调用宿主；维修人员 API 强制过滤 active；前端隐藏只是 UX；错误消息来自后端且作为纯文本/toast 显示，不执行脚本；不记录完整特征矩阵；日志/审计不写特征原值。
- **可用性**：无外部字体/图表库/网络请求；空状态、加载骨架、错误提示、skeletons、离线重试/后台服务入口、键盘焦点陷阱、Escape 关闭、ARIA 标签、移动侧栏、prefers-reduced-motion 均有实现。
- **数据呈现伦理**：没有把异常分数写成概率/健康度；没有把异常候选写成模型判异；没有用源标签声称检测率/误报率；说明训练接收不等于正常。

## 5. 审计发现与处置

| 发现 | 处置状态 |
|---|---|
| 宿主父进程监视线程造成 Python 退出 fatal error 与约 10 s 停止超时 | 已修复（原始 fd `os.read`）；Python E2E 与宿主日志验证 |
| 退出登录停宿主期间并发轮询触发 401，认证页提前出现并残留对话框 | 已修复（后端先停后撤销、前端 loggingOut 守卫、closeAllModals 兜底）；Chrome E2E 全选/全不选退出验证 |
| 运行中模型的“训练样本”误用 `ModelInfo.training_samples`（激活后训练缓冲清零为 0） | 已修复为显示当前激活成果的“校准样本”；Chrome E2E 验证非零样本数 |
| E2E 中 `page.locator("#profile-select option").waitForSelector` 默认 visible 对 option 不适用 | 仅测试脚本问题；改为 `state: "attached"`，非产品缺陷 |
| 审计过程中发现 `tests/test_auth_gateway.py` 缺少 `Request` 导入 | 已修复后复跑 6 项通过 |

## 6. 写入边界与未改动声明

- `git status --short` 中本组新增为 `groups/frontend/**` 与根目录 `LabMonitor.exe`；其余为本会话开始前已存在的根级文档改动，不是本组对共享文件的修改。
- 未修改 `groups/model_layer/**`、`groups/data_acquisition/**`、根级原始文档、`ASSET_MANAGEMENT_FOR_LLM.md`、`.gitattributes`。
- 运行时目录 `%LOCALAPPDATA%\LabMonitorData\frontend` 与验收临时目录位于仓库外；本次验收后已清理临时目录；仓库内只保留源码、测试、文档与 12 张正式验收截图。
- 未把 `tests/node_modules` 或 `__pycache__` 纳入交付；`.gitignore` 已忽略它们。

## 7. 残余风险与明确限制

1. **无密码的本机身份不是生产鉴权**：按当前需求只做本地身份选择/注册；本地文件可被本机用户直接编辑，网关 API 可被本机任意进程尝试访问（无速率限制）。生产前必须接入真正身份认证、TLS/代理与安全审计。
2. **启动器不是自带运行时的独立安装包**：依赖机器上已安装的 Python 3.11+、scikit-learn 1.9.1 等；如机器没有符合环境，启动器会弹出明确错误而不是静默失败。可把 runtime 放 `runtime/` 或指定 `LAB_MONITOR_PYTHON`。
3. **数据获取层固定快照与内存历史**：三份预保存配置、事件历史最多 200 条，宿主重启后活动流与事件历史丢失；模型成果与本机身份/审计持久化。真实在线数据接入不属于本阶段。
4. **无定时再适应调度**：只提供管理员手动按钮/接口调用，符合模型层“上层决定定时/按钮”的边界；若需要定时任务，后续可由集成方调用 `readapt`。
5. **无多显示器/多用户并发 UI 状态隔离**：本机账号/会话可多标签页共用，模型写操作由网关线程与模型层锁串行；GUI 未提供生产级并发冲突提示以外的锁管理。
6. **`data_acquisition` 0.1.0 模型端口默认超时**：数据获取宿主对模型 `process` 的内部调用为 45 s 超时；极端慢模型会表现为失败事件（符合不伪装成功原则），不自动无限重试。
7. **主页无权限管理/账号删除 UI**：当前阶段只要求身份选择/登录/注册；系统管理员不能在 UI 中修改角色或删除账号，避免越级实现用户管理。
8. **测试需干净运行目录**：Chrome E2E 预期无预置账号与无模型；脚本会明确断言此条件。自动化浏览器依赖仅用于开发验收，不随网页运行时加载。

以上限制均已在 README 与用户指南中向使用者说明，属于当前阶段边界或明确取舍，不影响前端模块在上述范围内的验收结论。
