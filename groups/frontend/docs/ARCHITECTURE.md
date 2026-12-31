# 前端模块架构说明

## 1. 背景与设计约束

《前端模块设计要求.txt》限定本任务完成 GUI 前端：从模型模块获取信息，允许用户调用模型模块的某些接口；退出时询问是否同时关闭后台模型模块进程与数据获取模块进程；交付点击即可启动服务的 `.exe`。0.1.0 交付模型/数据控制与前端壳；0.2.0 按用户新增要求，在不修改其他小组源码的前提下，通过 `work_order 0.1.0` 的公开 API 整合设备健康、告警与维修工单，未在前端重写业务算法；0.3.0 按模型层 2026-12-28 功能增量接入自动转正、训练异常与反馈微调，并适配数据获取目录扩充；0.4.0 增加逐条告警的模型误判快捷反馈，并把异常注入改为带判异回执的有界重试；0.5.0 按模型层 0.2.0 改为模型级训练异常报告（不标记具体样本），展示拟合依据并调整再适应请求；随后同步模型层 0.3.0：再适应改为在最新滑动训练集上重新训练，界面展示训练集容量/样本/淘汰/待训练量；0.6.0 按用户要求把“立刻注入一条异常数据”改为单次注入：有标注数据集选取一条已标注异常窗，无标注数据集由数据获取层的随机生成脚本生成一份异常数据，网关不再重试到判异。

现有三个只读模块的真实约束直接决定了本架构：

1. **模型模块 `0.2.0` 只有进程内 `ModelManager`**，没有 HTTP/IPC，且同一进程同一 `storage_dir` 只允许一个存活实例，**没有跨进程写锁**。不能让独立服务与前端各自创建一个 `ModelManager` 写同一目录。
2. **数据获取模块 `0.1.0` 推荐嵌入模式**：`AcquisitionEngine` 接收任意实现公开 `process(signature, features)` 的 `model_port`，由宿主调度 `tick()`；独立的 `data_acquisition.debug_tool` 进程会自己创建一个 `ModelManager` 独占存储，只暴露 `dev/promote` 和数据接口，**不提供 `readapt/fallback/list_artifacts` 等模型管理 API**，且 `dev/promote` 无鉴权、文档明确要求不能暴露给普通前端。
3. **工单模块 `0.1.0` 是进程内业务库**：`WorkOrderSystem` 通过公开构造参数接收模型状态源，以进程内锁 + 原子 `store.json` 持久化，同一 `storage_dir` 只允许一个活写者；它不提供 HTTP、会话、CSRF 或全局审计，要求调用方负责这些横切能力。因此由前端网关持有唯一实例，而不是再起一个服务或让多个进程写同一目录。

因此采用“**前端网关 + 两个独立宿主进程**”的组合，而不是让前端网关直接持有模型、也不是调用独立调试服务：

```text
                    浏览器（本机）
                     │ Cookie / CSRF
                     ▼
             http://127.0.0.1:8770
              前端网关进程
               ├─ 静态网页（无构建步骤）
               ├─ 本机账号 / 会话 / 权限 / 审计
               ├─ WorkOrderSystem（唯一写者，work_order 0.1.0）
               │      ├─ RpcModelStateSource ──► model_host GET /models
               │      └─ RpcAcquisitionSource ─► acquisition_host GET /history
               │            （只读端口，不新建模型/数据写者）
               ├─ ServiceManager（进程生命周期）
              │      │ 私有回环 RPC + 随机令牌
              │      ├──────────────► model_host 进程
              │      │                  └─ ModelManager（唯一写者）
              │      └──────────────► acquisition_host 进程
              │                         ├─ DatasetCatalog + AcquisitionEngine
              │                         └─ RemoteModelPort
              │                                │ POST /rpc/process
              │                                └────────────► model_host
              └─ 只读写 %LOCALAPPDATA%\LabMonitorData\frontend
```

这样同时满足：

- 模型只有一个写者：只有 `model_host` 构造 `ModelManager`。
- 数据获取使用其推荐的嵌入式公开 API，由 `acquisition_host` 自己运行 ticker；数据的 `process` 最终仍然经模型公开接口进入 `ModelManager`。
- 模型管理控制（转正、再适应、回退、查询）与数据获取控制分享同一写者，不依赖无鉴权的 `/dev/promote`。
- 模型模块与数据获取模块在用户视角中是两个可独立启动/关闭的“后台进程”（侧栏“后台服务”与退出对话框逐项呈现）。
- 没有修改 `groups/model_layer/**` 或 `groups/data_acquisition/**` 的源码、测试、文档或内部存储结构。
- 没有修改 `groups/work_order/**` 的源码、测试、文档或内部存储结构；工单网关适配层只调用顶层公开 `WorkOrderSystem`、异常、标签与权限函数。

## 2. 进程与生命周期

### 2.1 前端网关（`python -m frontend`）

- 仅监听 `127.0.0.1`，默认端口 `8770`；Host 白名单限定回环地址。
- 启动时写入 `<data_dir>/gateway.json`（pid、url、启动时间）；关闭或正常退出时删除匹配自己 pid 的状态文件。
- 后台引导线程依次启动 `model`、`acquisition` 宿主；Web 服务可先响应健康检查与登录页，界面显示“启动中”。
- 构造网关时创建唯一 `WorkOrderSystem(<data_dir>/work_order, model_source=RpcModelStateSource)`；仅当启用后台服务时启动 `frontend-work-order-sync` 线程（约每 1 秒幂等同步数据获取历史）。`FrontendApp.close()` 置停止事件并最多等待线程 3 秒，`__main__` 在退出 `try/finally` 中调用。
- 子进程使用当前 Python 解释器（`sys.executable`），以 `-X utf8 -m frontend.adapters.model_host|acquisition_host` 隐藏启动；stdout/stderr 追加到 `<data_dir>/logs/<name>_host.log`。
- **孤儿防护**：每个宿主启动一个父进程监视线程，用 `os.read(sys.stdin.fileno(), 1)` 读取 stdin 管道。网关进程退出（正常或异常）时管道关闭，宿主自行退出。不能使用 `sys.stdin.buffer`（Python 解释器收尾时可能与 daemon 线程的缓冲区锁死锁，产生 finalization fatal error）。
- **优雅关闭**：`POST /shutdown` 给宿主发私有 RPC；宿主置停止事件、`serve_forever` 退出、关闭 `ModelManager` 并清理。网关关闭时先停 `acquisition` 再停 `model`，使数据层停止后再释放模型写者。

### 2.2 模型宿主（`frontend.adapters.model_host`）

- 构造 `model_layer.ModelManager(<data_dir>/model_store, config=ModelConfig())`，使用模型层默认配置。
- 内置私有回环 HTTP 服务器，所有路径都要求 `X-Internal-Token`；令牌为网关启动时生成并仅经环境变量传给子进程。
- 只暴露受控公开方法：
  - `GET /health`：服务名、`model_layer.__version__`、scikit-learn 版本、pid、storage_dir、公开方法列表与能力标记；
  - `GET /models?status=` → `ModelManager.list_models`；
  - `GET /model?signature=` → `get_model` + `list_artifacts`；
  - `POST /rpc/process`：供数据获取宿主转发 `process`（公开接口）；
  - `POST /promote`、`/readapt`、`/fallback`：业务参数校验后调用公开方法；
  - `POST /rpc/declare-training-error`：只转发 `signature` 给公开 `declare_training_error(signature)`；训练期报错是模型级声明，不转发任何样本选择器；
  - `POST /rpc/fine-tune`：只转发 `signature`、`feedback_type` 与 `sample_id`/`features` 给公开 `fine_tune`；
  - `POST /shutdown`。
- 公开业务异常映射为 HTTP 状态与 `error.type/error.message`：新增 `InvalidFeedbackTypeError`/`FeedbackRequestError`/`InvalidFeatureError` → 400、`UnknownSampleError` → 404、`ModelNotActiveError`/`ModelNotTrainingError` → 409、`FeedbackStoreError`/`StorageError` → 500；不吞异常、不把失败变成默认预测。`ModelManager.close()` 在 finally 中执行。
- 为避免仅凭版本号误判能力，`/health` 通过 `hasattr`/`callable` 探测 `AUTO_PROMOTE_AFTER_SECONDS` 与 `ModelManager.fine_tune/declare_training_error`，返回 `capabilities`（`auto_promote_24h`、`training_anomaly`、`feedback_fine_tune`）；`ServiceManager.describe_runtime()` 把它透出为 `runtime.model_capabilities`。当前部署的 `model_layer 0.3.0` 三项能力均具备，并新增 `DEFAULT_DATASET_CAPACITY`/数据集统计字段。

### 2.3 数据获取宿主（`frontend.adapters.acquisition_host`）

- 启动前确认模型宿主健康；若模型宿主不可用则启动失败并退出，错误会显示在“后台服务”摘要中。
- 构造公开的 `DatasetCatalog()` 与 `AcquisitionEngine(catalog, port, interval_seconds=2.0, seed=0, max_history=200)`。
- 自定义 `RemoteModelPort` 只实现 `process(signature, features)`：把 `numpy` 特征转列表，调用模型宿主私有 `/rpc/process`，返回模型层原始 `to_dict()` 字典。异常包装为 `RemoteModelCallError`，由引擎按既有语义记录为 `ok=false / outcome_kind=error` 的失败事件；不会伪造 `is_anomaly=False`。
- 宿主自带 ticker 线程，按引擎最小轮询间隔不断调用公开 `engine.tick()`；控制端通过公开的 `start_device`、`stop_device`、`inject_anomaly`、`set_interval`、`pause`、`resume`、`status`、`history` 操作。
- `/profiles` 调用 `DatasetCatalog.prepare()` 后组合公开 profile 字段与已准备计数；不在前端复制数据加工逻辑。当前目录修订返回 5 项（4 个实验室设备 + 1 个泛机械设备，含两台 `lab_ult_freezer_*`）；前端组件动态渲染数量和卡片，不硬编码旧的三项。
- 模型宿主重启时端口与令牌在当前网关生命周期内保持不变（`ServiceManager` 预分配并复用），所以只重启模型宿主后，仍在运行的数据获取宿主会在下一次采样自动恢复；反之只停模型时，数据获取宿主继续运行并将每次采样记为失败，恢复后重新成功。这一行为在 Python 端到端测试中验证。

### 2.4 端口、令牌与单写者

- 网关启动时为两个宿主各自调用系统回环临时端口并保存；每次重启同一宿主沿用同端口和同启动级令牌，避免数据宿主失联。
- 令牌只存在网关与子进程环境中，不出现在 API 响应或网页里；子进程环境不继承浏览器 Cookie。
- 测试/生产数据目录均必须由单一网关管理。`ModelManager` 与 `WorkOrderSystem` 均无跨进程锁，因此不能用两份网关写同一目录；已运行网关端口冲突时，启动器会复用健康实例而不启动第二个。
- 宿主的私有 HTTP 实现不是公开集成接口；公开接口只有 `docs/API.md` 的前端 API 与 `LabMonitor.exe`。

## 3. 身份、会话与权限

### 3.1 本机身份

- `auth.UserStore`：读/写 `<data_dir>/users.json`（原子临时文件 + `fsync` + `os.replace`）。字段：`id`、`name`、`employee_id`、`role`、`department`、`created_at`。
- 校验：姓名 2–32 字符（折叠空白、拒绝控制字符）；工号 2–24 位字母/数字/下划线/短横线，以字母或数字开头，**大小写不敏感唯一**；角色必须是 `system_admin` / `lab_admin` / `maintenance`；部门可选，最多 48 字符。
- 无密码字段、无哈希、无找回。页面也不收集密码。
- 注册成功自动建立会话并登录；也可从登录页选择已有本机账号。账号公开视图不包含密码等凭据。

### 3.2 会话与 CSRF

- `SessionStore` 仅存于网关内存；默认有效期 12 小时；网关重启后需重新选择身份（账号仍在）。
- Cookie 名 `lab_session`，`HttpOnly; SameSite=Strict; Path=/; Max-Age=43200`；网关只在 HTTP 回环上使用，因此不设 `Secure`。
- 每个会话有独立随机 `csrf`；所有已认证写请求（`POST`/`PATCH`，以及网关入口支持的 `DELETE`；含退出登录）要求请求头 `X-CSRF-Token` 与 Cookie 会话中的令牌一致，使用常量时间比较。登录/注册为匿名端点，不需要 CSRF。
- 对浏览器 `POST`/`PATCH`/`DELETE` 另外检查 `Origin`（若存在必须为同源回环）；要求 `Content-Type: application/json`（415 否则）；JSON 请求体上限 256 KiB。静态与 API 响应发送 `X-Content-Type-Options`、`X-Frame-Options: DENY`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Resource-Policy`，HTML 加 CSP。

### 3.3 角色权限

`roles.py` 是原有模型/数据/系统权限的唯一来源；`FrontendApp.dispatch` 在调用这些路由处理函数前完成认证和权限检查：

- 维修人员：只有 `models.read`、`acquisition.read`、`system.read`。请求 `/api/models` 时网关强制传 `status=active` 给模型宿主，再返回；训练中模型详情在网关取回后也会被 403 拒绝，不向维修人员返回任何训练模型字段；不具备训练异常声明与反馈微调权限，页面不展示对应按钮。
- 实验室管理员：在维修人员基础上增加训练中模型查看、`models.promote/readapt/fallback`、`models.training_anomaly`、`models.fine_tune`、`acquisition.control`、`system.manage`；不能读 `audit`，不能调用 `system.shutdown`。
- 系统管理员：全部权限，包括审计读取与停止整个平台。

工单权限是独立的第二套命名（`state.read`、`alerts.acknowledge`、`work_orders.claim` 等），不加入 `roles.py` 的模型/数据/系统权限集合，而是由 `work_order.permissions_for_role` 维护，经 `/api/work-orders/meta` 下发给页面；`WorkOrderAPI` 在每条路由内用 `role_has_permission` 检查，并继续把已认证用户的 `to_actor()` 传给模块做对象级校验。三类角色均可只读查看工单域；系统管理员/实验室管理员可处置告警、建单派工、验收退回取消与维护名册；维修人员可自领、受理、完成报工，但须是名册中启用的维修人员且通常为当前责任人。

退出时选择关闭后台进程是身份会话终结动作，允许任何已登录角色在退出对话框里选择；启动/停止宿主的常规接口仍只对 `system.manage` 开放。所有控制动作（模型、数据、系统）与失败的控制动作尝试均写入 `audit.jsonl`（登录/注册/退出也记录）；工单域的写入审计见 5.4。

## 4. 数据流与前端渲染

### 4.1 模型信息读取

- 模型列表：`GET /api/models`（管理员全量/按状态；维修人员强制 active）。
- 模型详情：`GET /api/models/detail?signature=` 取模型信息与现存成果；返回的 `ModelInfo`、`ArtifactInfo` 是模型层 `to_dict()` 原样。
- 模型写操作：前端网关只做参数类型/缺失校验、角色和 CSRF 检查、审计；业务合法性（例如污染率范围）仍由模型模块判定并返回原始错误消息。
- 训练异常声明与反馈微调：`POST /api/models/training-errors`、`POST /api/models/fine-tune` 分别经模型宿主私有白名单端点转发到公开 `declare_training_error`、`fine_tune`；请求只允许传 `sample_id` 或 `features` 定位（至少一个）。每次调用同步落盘；成功/失败的写入审计分别记录 `models.training_anomaly`、`models.fine_tune`。模型返回的 `sample_id` 原样使用，前端不拼造；`model_host` 不访问 `feedback/` 文件本身。
- 不使用 `train` 或直接调 sklearn；`process` 只由数据获取宿主转发。

### 4.2 数据流控制

- 数据配置摘要来自 `/api/profiles`（数据获取宿主公开目录已准备后的值；当前 5 个配置，页面按数量动态渲染）。
- 启动流时前端提交 `profile_id` 与可选 `signature`；数据引擎立即送首条基线正常样本，新签名会得到 `TrainingAccepted`。页面明确展示“训练接收”而不是正常判定。
- 注入异常数据通过 `/api/acquisition/inject`：数据集有标注时由数据获取层从已标注异常窗中选取一条（事件 `provenance=source_anomaly`、`source_label=1`）；无标注的液压配置由数据获取层新增的 `random_anomaly.py` / `scripts/generate_random_anomaly.py` 随机生成一份异常数据（`provenance=random_generated_anomaly`、`source_label=null`），页面显示来源标签。
- **单次异常注入（0.6.0）**：`/api/acquisition/inject` 每次只调用一次公开 `inject_anomaly` 并保存一条事件；旧客户端传入的 `ensure_anomaly`、`max_attempts` 被忽略，网关不再围绕判异循环。响应仍为 `{event, attempts:1, event_ids:[id], effective, reason}`；模型返回 `is_anomaly=true` 才设 `effective=true/reason="anomaly_detected"`，训练期、模型调用失败或模型判常均如实返回 `reason`，不伪造告警、不修改模型阈值。注入响应后网关立即尝试一次工单历史同步；未判异事件可在事件上进一步提交“异常漏报”，需要再试时由用户再次点击。
- 更改输入间隔/暂停/恢复/停止流仅调用数据获取公开方法；前端不自行重采样或修改特征。

### 4.3 轮询与实时性

- 所有数据获取服务都在本机回环，无外网请求（来源链接仅在用户主动点击后由浏览器打开）。
- 总览/数据接入/监测分析页面以 1.5–4 秒间隔轮询本机 API；页面隐藏（`document.hidden`）或模态层打开时跳过，避免干扰输入。模型管理约 5 秒轮询。
- 工单页面以约 4.5 秒轮询当前标签页；标签页隐藏、存在模态层、或筛选输入框聚焦时跳过，写操作成功后立即刷新当前页。顶栏通知则独立约每 6 秒读取 `notifications?limit=1` 以更新未读数；点击铃铛打开通知列表，单条/全部已读会立即刷新徽标与列表。
- 页面间通过 `lab:services-changed`（服务管理模态执行动作后）和 `lab:services-updated`（侧栏全局轮询后）同步服务状态；总览收到更新即可刷新状态条，无需等待下一轮数据轮询。
- 退出登录与平台关闭时，前端会取消页面轮询、关闭所有模态层并释放对象引用/事件监听，避免旧页面继续写已切换的视图。

### 4.4 无构建前端

- 纯静态 `index.html` + `styles.css` + ES Modules，无 npm 运行时依赖、无 CDN、无外部字体/图表库；适合本机离线。
- `app.js`：会话、路由、侧栏、全局服务轮询、站内通知轮询与铃铛、退出对话框、停止页；`pages/*.js` 六个工作区（含 `workorders.js` 的五个标签页与通知弹窗）与后台服务模态；`charts.js` 用内联 SVG 生成折线图、直方图、环图；`ui.js` 负责安全的文本转义、模态与 toast、事件表和后端状态；`utils.js` 为纯函数（有 Node 单测）。
- `workorders.js` 的文案优先使用 `/api/work-orders/meta` 的标签，加载失败时使用本地兜底标签；状态机按钮按服务返回状态、当前用户角色、模块权限与责任人显示，后端仍会再次校验。动态备件行由 `actionDialog` 的 `onReady` 钩子创建；所有服务返回字符串经 `escapeHtml`/DOM `textContent` 渲染。
- 工单页每条告警卡及详情弹窗的“报告误判”按钮使用 `model_feedback` 引用并复用 `model_feedback.js` 的确认/提交逻辑；无引用时按钮禁用并明确标注“暂无可反馈样本”。按钮是否显示取决于当前用户是否有 `models.fine_tune`，告警操作权限与模型反馈权限相互独立。
- `model_feedback.js` 统一生成训练回执的“报告训练期异常”（每个训练事件一个入口，不引用 `sample_ids`）与预测记录的“正常值报错 / 异常漏报”按钮、确认对话框和错误提示；仅当 `models.training_anomaly`/`models.fine_tune` 权限存在时渲染。预测反馈只读使用 `predictions[].sample_id`；`feedback_available=false` 或缺 ID 时不展示可用反馈并提示暂不可用。
- 图表用 SVG `<title>` 提供原生悬停提示；阈值画成逐点折线以反映不同版本的阈值变化，不会用单一水平线掩盖版本差异。
- 所有用户输入（姓名、签名、错误消息等）在放入 `innerHTML` 前经 `escapeHtml`，操作按钮用 `textContent`；事件通过委托绑定，无内联事件处理器。
- CSP：`default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`。`unsafe-inline` 仅用于样式属性/动态布局与骨架，不用于脚本。

### 4.5 模型新功能适配（0.3.0）

- **自动转正可视化**：模型列表/详情原样读取 `auto_promote_at`、`auto_promote_remaining_seconds`、`promotion_mode` 与 `dataset_has_anomalies`/`fit_mode`/`feedback_count`。训练模型显示期限、剩余时间、“可按管理员操作提前转正”和当前/预计拟合依据的说明；到期后的下一次页面轮询会补取模型层自动转换后的 active 状态与 `auto_24h` 来源，不在前端抢跑或改写状态。模型页的 5 秒轮询足以在到期后下一轮触发懒转正。
- **训练期模型级报错（0.5.0）**：“数据接入”的最近事件、“监测分析”事件表和“模型管理”训练模型详情向管理员提供“报告训练期异常”；确认后调用 `POST /api/models/training-errors`，请求仅 `{signature}`，不选择/不标记具体异常样本，也不追加训练数据；展示是否新报告、当前拟合依据，不重置/暂停 24 小时期限。模型详情在训练期与成果表显示 `fit_mode`：`pure_normal`（训练例为纯正常值）/`contains_anomalies`（训练例中有异常值）。
- **预测反馈微调**：每条预测记录的 `sample_id` 与 `feedback_available` 随事件保存；管理员可提交“正常值报错”或“异常漏报”（分别对应 `false_positive`/`false_negative`）。界面对当前判异样本突出“正常值报错”、对当前判常样本突出“异常漏报”，同时保留另一种反馈入口；对话框说明会改阈值、不重训森林、无论 `applied` 与否都产生新版本且可回退。反馈成功后立即刷新事件与模型详情。
- **样本有效期与降级**：预测 `sample_id` 依赖模型层滚动反馈表（默认 512 条/模型，FIFO）；超期/未知 ID 由模型层抛 `UnknownSampleError`，网关映射 404 `unknown_sample_error`，前端给出重新对新预测反馈的提示。反馈表损坏/不可写时模型仍返回有效预测但 `feedback_available=false`，页面显示“反馈暂不可用”而不发请求无关 ID。
- **版本与健康联动**：模型层每次反馈、转正、再适应都生成新成果版本，`work_order` 依赖的 active version 随之变化；工单设备健康会按版本变化等待新版本预测，不会把旧版本分数继续当成当前健康。`readapt` 在最新滑动训练集（当前成果历史 + 激活后运行时输入，容量 `dataset_capacity` 默认 4096、FIFO 淘汰）上重新拟合森林；不传污染率时沿用当前成果的 `fit_mode`（前端仅在用户改变污染率时显式传值，避免纯正常模型被无意切到含异常分位假设），`fallback` 恢复所选成果自己的阈值、`fit_mode`、反馈与训练集快照；`dataset_has_anomalies` 为模型级训练期报告标记。模型详情展示 `dataset_samples`/`dataset_capacity`/`dataset_evicted`/`pending_training_samples`，预测事件原样保存 `training_saved`。
- **兼容旧运行数据**：模型层内部 registry schema 1/2 → 3、artifacts format 1/2 → 3 迁移完全在模型层公开实现内完成；前端不解析这些文件。旧逐样本标签只折算为模型级含异常假设，旧成果经模型层归一为 `legacy`，现有 active v1 的阈值、版本与工单健康可继续使用。

## 5. 工单与维修模块接入

### 5.1 单写者与公开调用面

- `FrontendApp.__init__` 构造唯一 `WorkOrderSystem(self.data_dir / "work_order", model_source=RpcModelStateSource(self.services))`，网关是 `store.json` 的唯一写者；模块的方法自带进程内锁与原子落盘，网关不再加第二份工单业务状态。`WorkOrderSystem` 没有需要释放的连接，`FrontendApp.close()` 只需停止同步线程。
- 网关另维护前端自己的告警→模型样本侧边关联 `<data_dir>/alert_feedback_links.json`（原子写、加载时容忍损坏并记录日志）。它位于工单模块目录之外，不改变 `WorkOrderSystem` 的 schema 或单写者边界。
- `work_order_api.py` 是适配层：在 `ensure_backend_paths()` 后导入 `work_order` 顶层公开导出，使用 `WorkOrderSystem`、公开 DTO 与 `WorkOrderError` 子类、标签、`permissions_for_role`/`role_has_permission`、`AcquisitionSourceError`。不读取 `store.json`，不访问模块私有成员，不修改 `groups/work_order/**`。
- 不使用独立工单 HTTP 服务，也不新增任何 TCP 监听；浏览器只能通过已鉴权的 `/api/work-orders/**` 访问。

### 5.2 模型状态只读适配

- `RpcModelStateSource` 只实现 `list_model_states()`：调用现有 `ServiceManager.call_host("model", "GET", "/models")`。`WorkOrderSystem` 从公开响应 `{"models":[...]}` 归一化模型状态；不创建第二个 `ModelManager`，也不直接解析模型文件。
- 模型 `training` 设备在工单状态中 `health.available=false`；维修人员看不到纯训练中签名。模型版本变化（含自动/手动转正、`readapt`、`fallback`、`fine_tune` 新成果）后，旧健康分标为 stale（`model_version_changed`），收到新版本预测后才恢复当前健康分。
- 模型宿主离线时，`/api/work-orders/state` 与 `/devices/{signature}` 返回 503 `model_state_unavailable`，不伪造旧分；告警、工单、团队、通知与统计使用本地数据，仍可读取和操作。

### 5.3 数据获取历史同步

- `RpcAcquisitionSource.history(limit=200)` 调用现有 `ServiceManager.call_host("acquisition", "GET", "/history", params={"limit": limit})`，返回公开事件列表。网关是同步的调用方，不构造第二个 `AcquisitionEngine`。
- `start_services=True` 时，`frontend-work-order-sync` 后台线程约每 1 秒调用 `WorkOrderAPI.sync_from_acquisition()`。该适配方法在串行锁内读取数据获取历史，逐条调用公开 `WorkOrderSystem.ingest_acquisition_event`；同一历史重复读取仍由模块去重键判定，不重复累计健康/告警。之所以逐条而不是仅调用聚合型 `sync_from_acquisition`，是为了在公开摄入结果的 `observations[].alert.id` 与原始事件的 `predictions[].sample_id` 之间建立关联；所有写入仍由 `WorkOrderSystem` 自己完成。
- `AcquisitionSourceError`（数据获取宿主暂不可用）在后台和读前即时同步中被静默跳过；其他同步异常最多每约 10 秒记一次日志，线程继续运行。模型宿主不可用不会阻止同步数据历史；`state` 类读取随后按 5.2 明确失败。
- 后台线程停止事件由 `FrontendApp.close()` 设置，最多等待 3 秒。`--no-services` 验收模式不启动后台线程，但 API 在读取前仍会尝试即时同步。
- 只摄入 `ok=true` 的真正 `prediction`；训练接收与模型调用失败被忽略。数据获取宿主历史上限 200，若事件在两次同步之间滚出窗口则无法追回（已知限制）；工单持久化状态不受宿主重启影响。
- 对每次被接受且有告警的观察，适配器按其 `index` 取同一事件 `predictions[index].sample_id`。仅当模型返回非空 `sample_id` 时才更新该告警的关联；事件没有 sample_id（预测反馈查找表不可用）不覆盖之前可用的关联。关联按告警 id 保存 `signature`、`sample_id`、`anomaly_score`、`model_version`、`event_id`、`occurred_at` 等。
- 告警 DTO 在网关返回前递归附加 `model_feedback`（列表、详情、设备状态、告警流转响应均适用；工单摘要/详情不附带）。模块返回副本由网关装饰，数据库里的 `work_order/store.json` 不写入此字段。

### 5.4 路由、权限、审计与错误

- `FrontendApp.dispatch` 对精确路由未命中的 `/api/work-orders` 或 `/api/work-orders/...` 使用统一的已认证入口；Host、Origin、JSON、CSRF（POST/PATCH/DELETE）检查先于工单处理。`WorkOrderAPI.handle` 再按上表做角色/模块权限检查，并将当前用户 `to_actor()` 传给模块，绝不接受客户端提交的角色或 actor。
- `/meta` 与 `/policy` 只需登录；其余路由按 `alerts.*`、`work_orders.*`、`technicians.manage`、`state.read`、`statistics.read`、`notifications.read` 等模块权限检查。对象归属、责任人、状态机由 `WorkOrderSystem` 再校验；例如维修人员只能受理/完成本人负责的工单。
- 业务异常以 `error.code` 映射 HTTP 400/403/404/409/503/500，保留模块原始 `message`。写操作无论成功或 `WorkOrderError`/`GatewayError` 失败都追加到 `audit.jsonl`，并记录 `target`/`code` 或字段摘要；读操作不写全局审计。
- 站内通知由模块按管理员/维修人员受众生成；网关只做当前用户过滤和已读标记，不可见通知按 404 处理。

### 5.5 告警快捷误判反馈

- 管理员在“工单与维修”的每条告警卡（以及详情弹窗页脚）可点击“报告误判”。按钮不新增工单模块写接口，而是复用现有 `POST /api/models/fine-tune`：`feedback_type="false_positive"`、`signature` 和 `sample_id` 均取该告警的 `model_feedback` 引用。权限为 `models.fine_tune`，审计动作为 `models.fine_tune`。
- 该操作只调整模型阈值并生成一个新的模型版本；告警本身的状态、责任人、工单关联不变。用户仍需按正常流程确认/解决告警或完成工单。反馈导致版本变化后，设备健康按既有版本规则等待新版本预测再恢复。
- 没有可用 `model_feedback` 引用时（本版本上线前遗留告警、反馈样本超出滚动窗口、侧边关联文件丢失/损坏、预测回执无 sample_id），页面显示“暂无可反馈样本”并禁用按钮，绝不借用其他样本或伪造 sample_id。后续该签名新的判异观测会更新关联。
- 侧边文件损坏/无法读取只影响快捷反馈，不影响告警、工单读写；下一次同步可为新告警重新建立关联。该文件与模型层 `sample_id` 有效性窗口共同构成功能限制，见 `SELF_AUDIT.md`。

### 5.6 页面与交互

- `web/js/pages/workorders.js` 提供“设备健康”“告警中心”“维修工单”“维修团队”“维修统计”五个标签页；`app.js` 将其挂到 `#/workorders`，并在顶栏维护通知铃铛与未读徽标。
- 页面主要无状态地呈现 DTO：筛选条件触发对应列表查询；操作对话框只收集业务输入，提交后重新拉取；按钮可用性结合状态、模块权限与当前责任人。动态备件行、名册联动等通过 `ui.js` 的 `actionDialog.onReady` 扩展点挂载。
- 当前标签页约每 4.5 秒刷新（隐藏、模态打开、输入聚焦时跳过）；通知与可见未读数约每 6 秒轮询，写操作后立即触发刷新。退出/切换身份会释放页面定时器与事件监听。

## 6. 退出登录顺序（防竞态）

退出登录请求在网关内的顺序：

1. 校验 CSRF 与 `close` 数组合法性；
2. 如需关闭宿主，按 `acquisition → model` 顺序等待优雅停止（通常亚秒级）；
3. 撤销当前会话并从响应头清除 Cookie；
4. 写审计并返回；前端关闭对话框并切换到身份入口。

此顺序使退出期间仍在进行的页面轮询在会话撤销前都得到正常响应，不会提前触发 401 并抢先重绘认证页导致对话框残留。前端另设 `loggingOut` 守卫忽略该窗口内的并发 401，并在所有身份切换/平台停止路径调用 `closeAllModals()` 作为兜底。

## 7. 运行时持久化

默认数据目录 `%LOCALAPPDATA%\LabMonitorData\frontend`（非 Windows 为 `$XDG_STATE_HOME` 或 `~/.local/state/LabMonitorData/frontend`）：

```text
frontend/
├─ users.json                 # 本机身份（无密码）
├─ audit.jsonl                # 操作留痕，追加写
├─ gateway.json               # 运行中网关 pid/url，退出清理
├─ gateway_boot.log           # 启动器重定向的网关控制台输出
├─ logs/
│  ├─ frontend.log            # 网关滚动日志
│  ├─ model_host.log
│  └─ acquisition_host.log
├─ model_store/               # 模型层公开 storage_dir，由模型层自行管理
│  ├─ registry.json
│  ├─ artifacts/
│  ├─ training/
│  └─ feedback/               # 模型层近期预测反馈查找表（前端不直接读取）
├─ alert_feedback_links.json  # 前端维护的告警→模型 sample_id 侧边关联
└─ work_order/                # 工单模块公开 storage_dir
   └─ store.json              # 由网关内 WorkOrderSystem 唯一写入
```

前端不解析 `registry.json` / 成果 / 反馈文件；`model_store` 的读写只发生在模型宿主内的 `ModelManager`。前端网关也不解析 `store.json`；其结构、schema 和原子写入由 `WorkOrderSystem` 管理，损坏时模块报 `CorruptStoreError` 而不是覆盖。`alert_feedback_links.json` 由 `WorkOrderAPI` 独占维护、原子写入；损坏或缺失时仅使快捷反馈降级，不影响工单存储。数据获取事件历史只在宿主内存（最多 200 条），重启后清空；模型训练缓冲、激活成果、近期预测反馈查找表、身份、审计、工单状态与告警样本侧边关联在磁盘保留。

## 8. 启动器

- 根目录 `LabMonitor.exe` 由 `launcher/LabMonitorLauncher.cs` 编译（.NET Framework `csc.exe`，11264 字节，`winexe`，无控制台窗口）。
- 不是 Electron 或 PyInstaller 全量打包：本机已经具备正确模型依赖，轻量启动器能找到它并在服务已存在时快速复用，更适合该项目“开发联调 + 演示”的阶段。
- 探测顺序覆盖环境变量、内置 `runtime/`、激活的 conda 前缀、常见 conda 路径、PATH；探测命令会真正导入 `sklearn` 并校验 `1.9.1`，避免启动后才发现不兼容。
- 通过 `cmd.exe /d /s /c` 隐藏启动 Python 并将 stdout/stderr 重定向到 `gateway_boot.log`；等待 `127.0.0.1:<port>/api/health` 返回本平台标识后，用系统默认关联打开 URL。
- 失败时弹出 Windows 错误对话框并附启动日志尾部；不会在没有服务时打开空白页。根目录 exe 的 SHA-256 可由 `Get-FileHash` 复算。

## 9. 扩展点

- 工单与维修已通过 `work_order 0.1.0` 公开契约接入；设备台账、独立维保计划、备件库存/成本与报表审批等仍不在本组范围，不伪造数据。未来其他小组若提供独立 DTO/API，可按同样方式在网关新增只读适配与工作区，避免重复捕获其他模块内部状态。
- 模型层 0.3.0 的 2026-12-31 修订（运行时样本入有界滑动训练集、`readapt` 重新训练）已按顶层公开接口接入，前端只读取 `ModelInfo`/`PredictionBatch` 公开字段；若模型层后续新增公开方法，继续在 `model_host` 加白名单私有端点、在网关加细粒度权限和审计，并用能力探测而不是仅凭版本号判断。不得直接读取 `registry.json`、`artifacts/`、`datasets/`、`training/` 或 `feedback/` 内部布局。
- 若其他小组需要读取本平台状态，应以 `docs/API.md` 为起点协商；模型/数据获取小组若提供跨进程原生服务，可替换 `service_manager.py` 的内部宿主适配，而保持网关 API 与页面不变。
- 模型层若未来提供新的公开查询（例如训练指标），在模型宿主对应私有 RPC 前端控制器中加白名单端点，再在 `FrontendApp` 做角色映射；不得从 `registry.json`/`.joblib` 内部布局读取。
