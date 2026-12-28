# 前端模块架构说明

## 1. 背景与设计约束

《前端模块设计要求.txt》限定本任务只完成 GUI 前端：从模型模块获取信息，允许用户调用模型模块的某些接口；工单与维修留给其他小组；退出时询问是否同时关闭后台模型模块进程与数据获取模块进程；交付点击即可启动服务的 `.exe`。

现有两个只读模块的真实约束直接决定了本架构：

1. **模型模块 `0.1.1` 只有进程内 `ModelManager`**，没有 HTTP/IPC，且同一进程同一 `storage_dir` 只允许一个存活实例，**没有跨进程写锁**。不能让独立服务与前端各自创建一个 `ModelManager` 写同一目录。
2. **数据获取模块 `0.1.0` 推荐嵌入模式**：`AcquisitionEngine` 接收任意实现公开 `process(signature, features)` 的 `model_port`，由宿主调度 `tick()`；独立的 `data_acquisition.debug_tool` 进程会自己创建一个 `ModelManager` 独占存储，只暴露 `dev/promote` 和数据接口，**不提供 `readapt/fallback/list_artifacts` 等模型管理 API**，且 `dev/promote` 无鉴权、文档明确要求不能暴露给普通前端。

因此采用“**前端网关 + 两个独立宿主进程**”的组合，而不是让前端网关直接持有模型、也不是调用独立调试服务：

```text
                    浏览器（本机）
                     │ Cookie / CSRF
                     ▼
             http://127.0.0.1:8770
              前端网关进程
              ├─ 静态网页（无构建步骤）
              ├─ 本机账号 / 会话 / 权限 / 审计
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

## 2. 进程与生命周期

### 2.1 前端网关（`python -m frontend`）

- 仅监听 `127.0.0.1`，默认端口 `8770`；Host 白名单限定回环地址。
- 启动时写入 `<data_dir>/gateway.json`（pid、url、启动时间）；关闭或正常退出时删除匹配自己 pid 的状态文件。
- 后台引导线程依次启动 `model`、`acquisition` 宿主；Web 服务可先响应健康检查与登录页，界面显示“启动中”。
- 子进程使用当前 Python 解释器（`sys.executable`），以 `-X utf8 -m frontend.adapters.model_host|acquisition_host` 隐藏启动；stdout/stderr 追加到 `<data_dir>/logs/<name>_host.log`。
- **孤儿防护**：每个宿主启动一个父进程监视线程，用 `os.read(sys.stdin.fileno(), 1)` 读取 stdin 管道。网关进程退出（正常或异常）时管道关闭，宿主自行退出。不能使用 `sys.stdin.buffer`（Python 解释器收尾时可能与 daemon 线程的缓冲区锁死锁，产生 finalization fatal error）。
- **优雅关闭**：`POST /shutdown` 给宿主发私有 RPC；宿主置停止事件、`serve_forever` 退出、关闭 `ModelManager` 并清理。网关关闭时先停 `acquisition` 再停 `model`，使数据层停止后再释放模型写者。

### 2.2 模型宿主（`frontend.adapters.model_host`）

- 构造 `model_layer.ModelManager(<data_dir>/model_store, config=ModelConfig())`，使用模型层默认配置。
- 内置私有回环 HTTP 服务器，所有路径都要求 `X-Internal-Token`；令牌为网关启动时生成并仅经环境变量传给子进程。
- 只暴露受控公开方法：
  - `GET /health`：服务名、`model_layer.__version__`、scikit-learn 版本、pid、storage_dir；
  - `GET /models?status=` → `ModelManager.list_models`；
  - `GET /model?signature=` → `get_model` + `list_artifacts`；
  - `POST /rpc/process`：供数据获取宿主转发 `process`（公开接口）；
  - `POST /promote`、`/readapt`、`/fallback`：业务参数校验后调用公开方法；
  - `POST /shutdown`。
- 公开业务异常映射为 HTTP 状态与 `error.type/error.message`；不吞异常、不把失败变成默认预测。`ModelManager.close()` 在 finally 中执行。

### 2.3 数据获取宿主（`frontend.adapters.acquisition_host`）

- 启动前确认模型宿主健康；若模型宿主不可用则启动失败并退出，错误会显示在“后台服务”摘要中。
- 构造公开的 `DatasetCatalog()` 与 `AcquisitionEngine(catalog, port, interval_seconds=2.0, seed=0, max_history=200)`。
- 自定义 `RemoteModelPort` 只实现 `process(signature, features)`：把 `numpy` 特征转列表，调用模型宿主私有 `/rpc/process`，返回模型层原始 `to_dict()` 字典。异常包装为 `RemoteModelCallError`，由引擎按既有语义记录为 `ok=false / outcome_kind=error` 的失败事件；不会伪造 `is_anomaly=False`。
- 宿主自带 ticker 线程，按引擎最小轮询间隔不断调用公开 `engine.tick()`；控制端通过公开的 `start_device`、`stop_device`、`inject_anomaly`、`set_interval`、`pause`、`resume`、`status`、`history` 操作。
- `/profiles` 调用 `DatasetCatalog.prepare()` 后组合公开 profile 字段与已准备计数；不在前端复制数据加工逻辑。
- 模型宿主重启时端口与令牌在当前网关生命周期内保持不变（`ServiceManager` 预分配并复用），所以只重启模型宿主后，仍在运行的数据获取宿主会在下一次采样自动恢复；反之只停模型时，数据获取宿主继续运行并将每次采样记为失败，恢复后重新成功。这一行为在 Python 端到端测试中验证。

### 2.4 端口、令牌与单写者

- 网关启动时为两个宿主各自调用系统回环临时端口并保存；每次重启同一宿主沿用同端口和同启动级令牌，避免数据宿主失联。
- 令牌只存在网关与子进程环境中，不出现在 API 响应或网页里；子进程环境不继承浏览器 Cookie。
- 测试/生产数据目录均必须由单一网关管理。`ModelManager` 无跨进程锁，因此不能用两份网关写同一目录；已运行网关端口冲突时，启动器会复用健康实例而不启动第二个。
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
- 每个会话有独立随机 `csrf`；所有已认证 POST（含退出登录）要求请求头 `X-CSRF-Token` 与 Cookie 会话中的令牌一致，使用常量时间比较。登录/注册为匿名端点，不需要 CSRF。
- 对浏览器 POST 另外检查 `Origin`（若存在必须为同源回环）；要求 `Content-Type: application/json`（415 否则）；JSON 请求体上限 256 KiB。静态与 API 响应发送 `X-Content-Type-Options`、`X-Frame-Options: DENY`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Resource-Policy`，HTML 加 CSP。

### 3.3 角色权限

`roles.py` 是唯一权限矩阵来源；`FrontendApp.dispatch` 在调用任何路由处理函数前完成认证和权限检查：

- 维修人员：只有 `models.read`、`acquisition.read`、`system.read`。请求 `/api/models` 时网关强制传 `status=active` 给模型宿主，再返回；训练中模型详情在网关取回后也会被 403 拒绝，不向维修人员返回任何训练模型字段。
- 实验室管理员：在维修人员基础上增加训练中模型查看、`models.promote/readapt/fallback`、`acquisition.control`、`system.manage`；不能读 `audit`，不能调用 `system.shutdown`。
- 系统管理员：全部权限，包括审计读取与停止整个平台。

退出时选择关闭后台进程是身份会话终结动作，允许任何已登录角色在退出对话框里选择；启动/停止宿主的常规接口仍只对 `system.manage` 开放。所有控制动作（模型、数据、系统）与失败的控制动作尝试均写入 `audit.jsonl`（登录/注册/退出也记录）。

## 4. 数据流与前端渲染

### 4.1 模型信息读取

- 模型列表：`GET /api/models`（管理员全量/按状态；维修人员强制 active）。
- 模型详情：`GET /api/models/detail?signature=` 取模型信息与现存成果；返回的 `ModelInfo`、`ArtifactInfo` 是模型层 `to_dict()` 原样。
- 模型写操作：前端网关只做参数类型/缺失校验、角色和 CSRF 检查、审计；业务合法性（例如污染率范围）仍由模型模块判定并返回原始错误消息。
- 不使用 `train` 或直接调 sklearn；`process` 只由数据获取宿主转发。

### 4.2 数据流控制

- 数据配置摘要来自 `/api/profiles`（数据获取宿主公开目录已准备后的值）。
- 启动流时前端提交 `profile_id` 与可选 `signature`；数据引擎立即送首条基线正常样本，新签名会得到 `TrainingAccepted`。页面明确展示“训练接收”而不是正常判定。
- 注入异常候选通过 `/api/acquisition/inject`；有源异常窗的数据配置用源标注异常窗；液压无源异常窗配置回退到数据获取层既有合成特征扰动，页面显示来源标签。
- 更改输入间隔/暂停/恢复/停止流仅调用数据获取公开方法；前端不自行重采样或修改特征。

### 4.3 轮询与实时性

- 所有数据获取服务都在本机回环，无外网请求（来源链接仅在用户主动点击后由浏览器打开）。
- 总览/数据接入/监测分析页面以 1.5–4 秒间隔轮询本机 API；页面隐藏（`document.hidden`）或模态层打开时跳过，避免干扰输入。模型管理约 5 秒轮询。
- 页面间通过 `lab:services-changed`（服务管理模态执行动作后）和 `lab:services-updated`（侧栏全局轮询后）同步服务状态；总览收到更新即可刷新状态条，无需等待下一轮数据轮询。
- 退出登录与平台关闭时，前端会取消页面轮询、关闭所有模态层并释放对象引用/事件监听，避免旧页面继续写已切换的视图。

### 4.4 无构建前端

- 纯静态 `index.html` + `styles.css` + ES Modules，无 npm 运行时依赖、无 CDN、无外部字体/图表库；适合本机离线。
- `app.js`：会话、路由、侧栏、全局服务轮询、退出对话框、停止页；`pages/*.js` 五个工作区与后台服务模态；`charts.js` 用内联 SVG 生成折线图、直方图、环图；`ui.js` 负责安全的文本转义、模态与 toast、事件表和后端状态；`utils.js` 为纯函数（有 Node 单测）。
- 图表用 SVG `<title>` 提供原生悬停提示；阈值画成逐点折线以反映不同版本的阈值变化，不会用单一水平线掩盖版本差异。
- 所有用户输入（姓名、签名、错误消息等）在放入 `innerHTML` 前经 `escapeHtml`，操作按钮用 `textContent`；事件通过委托绑定，无内联事件处理器。
- CSP：`default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`。`unsafe-inline` 仅用于样式属性/动态布局与骨架，不用于脚本。

## 5. 退出登录顺序（防竞态）

退出登录请求在网关内的顺序：

1. 校验 CSRF 与 `close` 数组合法性；
2. 如需关闭宿主，按 `acquisition → model` 顺序等待优雅停止（通常亚秒级）；
3. 撤销当前会话并从响应头清除 Cookie；
4. 写审计并返回；前端关闭对话框并切换到身份入口。

此顺序使退出期间仍在进行的页面轮询在会话撤销前都得到正常响应，不会提前触发 401 并抢先重绘认证页导致对话框残留。前端另设 `loggingOut` 守卫忽略该窗口内的并发 401，并在所有身份切换/平台停止路径调用 `closeAllModals()` 作为兜底。

## 6. 运行时持久化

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
└─ model_store/               # 模型层公开 storage_dir，由模型层自行管理
   ├─ registry.json
   ├─ artifacts/
   └─ training/
```

前端不解析 `registry.json` / 成果文件；`model_store` 的读写只发生在模型宿主内的 `ModelManager`。数据获取事件历史只在宿主内存（最多 200 条），重启后清空；模型训练缓冲/激活成果、身份、审计在磁盘保留。

## 7. 启动器

- 根目录 `LabMonitor.exe` 由 `launcher/LabMonitorLauncher.cs` 编译（.NET Framework `csc.exe`，11264 字节，`winexe`，无控制台窗口）。
- 不是 Electron 或 PyInstaller 全量打包：本机已经具备正确模型依赖，轻量启动器能找到它并在服务已存在时快速复用，更适合该项目“开发联调 + 演示”的阶段。
- 探测顺序覆盖环境变量、内置 `runtime/`、激活的 conda 前缀、常见 conda 路径、PATH；探测命令会真正导入 `sklearn` 并校验 `1.9.1`，避免启动后才发现不兼容。
- 通过 `cmd.exe /d /s /c` 隐藏启动 Python 并将 stdout/stderr 重定向到 `gateway_boot.log`；等待 `127.0.0.1:<port>/api/health` 返回本平台标识后，用系统默认关联打开 URL。
- 失败时弹出 Windows 错误对话框并附启动日志尾部；不会在没有服务时打开空白页。根目录 exe 的 SHA-256 可由 `Get-FileHash` 复算。

## 8. 扩展点

- 后续“工单与维修”等小组成品可作为独立页面加入 `web/js/pages/` 与 `app.js` 的 `ROUTES` 导航；本组不预先创建工单页、告警数据模型或伪造接口。
- 若其他小组需要读取本平台状态，应以 `docs/API.md` 为起点协商；模型/数据获取小组若提供跨进程原生服务，可替换 `service_manager.py` 的内部宿主适配，而保持网关 API 与页面不变。
- 模型层若未来提供新的公开查询（例如训练指标），在模型宿主对应私有 RPC 前端控制器中加白名单端点，再在 `FrontendApp` 做角色映射；不得从 `registry.json`/`.joblib` 内部布局读取。
