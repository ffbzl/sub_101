# 前端网关 HTTP API

> 仅面向本机回环调试/集成：`http://127.0.0.1:8770`（可用 `LAB_MONITOR_PORT` 或 `--port` 改端口）。  
> 版本：前端 `0.1.0`。请求/响应均为 UTF-8 JSON。除特别说明外，需要登录 Cookie 与 `X-CSRF-Token`。

## 1. 约定

### 1.1 请求

- `Content-Type: application/json; charset=utf-8`（所有 POST）。
- 登录/注册成功后服务端设置 `Set-Cookie: lab_session=...; Path=/; Max-Age=43200; HttpOnly; SameSite=Strict`。客户端保存 Cookie。
- 登录/注册响应包含会话 `csrf`；之后所有已认证 POST 都带 `X-CSRF-Token: <csrf>`。
- 浏览器同时校验 `Host` 为 `127.0.0.1:<port>` / `localhost:<port>`；带 `Origin` 的 POST 必须同源回环。不要用跨域前端直接调用。
- 请求体上限 256 KiB。JSON 顶层必须为对象。

### 1.2 响应

成功：

```json
{"ok": true, "...": "payload"}
```

失败：

```json
{"ok": false, "error": {"code": "forbidden", "message": "当前身份无权执行此操作"}}
```

状态码约定：`400` 参数/业务输入错误；`401` 未登录或会话失效；`403` CSRF/角色/来源/Host 不允许；`404` 资源或本机账号不存在；`409` 业务冲突（如工号重复、训练中模型不可预测）；`415` 非 JSON 请求；`503` 后台宿主不可用或模型成果缺失；`500/502` 其他宿主/内部错误。模型层业务错误保留原始消息，并映射为 `error.code`（如 `invalid_contamination_error`、`insufficient_training_data_error`、`no_artifacts`）。

## 2. 匿名入口

| 方法与路径 | 作用 | 请求/响应要点 |
|---|---|---|
| `GET /api/health` | 网关存活与版本 | `{ok, app:"lab-monitor-frontend", version, time, service:"frontend_gateway"}` |
| `GET /api/auth/options` | 身份入口数据 | `{roles:[{id,label,short,description,glyph}], accounts:[{id,name,employee_id,role,role_label,department,created_at}], password_enabled:false}`；不返回密码字段 |
| `GET /api/auth/session` | 探测当前浏览器会话 | 未登录 `{ok:true,authenticated:false}`；已登录 `{ok:true,authenticated:true,user,csrf,permissions}`（不触发 401） |
| `POST /api/auth/register` | 本机注册并自动登录 | 请求 `{name, employee_id, role, department?}`；`role` ∈ `system_admin`/`lab_admin`/`maintenance`。响应同登录，并设置 Cookie。工号重复 409 `employee_exists` |
| `POST /api/auth/login` | 以已注册本机账号登录 | 请求 `{user_id}`（来自 options 的账号 id）。响应 `{user,csrf,permissions}`，设置 Cookie |

无密码说明：`register`/`login` 不接收也不校验密码；这是当前阶段明确需求。不要把它用于真实生产身份。

## 3. 已认证会话

| 方法与路径 | 作用 | 请求/响应要点 |
|---|---|---|
| `GET /api/auth/me` | 当前用户与 CSRF | 未登录 401；成功 `{user,csrf,permissions}` |
| `POST /api/auth/logout` | 退出登录，可选关闭后台宿主 | 请求 `{close?: ["model","acquisition"]}`；`close` 省略或 `[]` 仅退出。先按需停止宿主，再撤销会话并清 Cookie。响应 `{closed:[...],processes:[进程快照]}`（`processes` 按角色裁剪日志字段） |

`permissions` 值：`models.read`、`models.training.read`、`models.promote`、`models.readapt`、`models.fallback`、`acquisition.read`、`acquisition.control`、`system.read`、`system.manage`、`audit.read`、`system.shutdown`。

角色对应关系：见 README 权限矩阵；网关每次请求都从用户角色重新计算，不信任客户端传入的角色。

## 4. 模型

模型字段来自模型层 `to_dict()`；前端不重命名字段。

| 方法与路径 | 权限 | 说明 |
|---|---|---|
| `GET /api/models?status=all\|active\|training` | `models.read`（+训练中需 `models.training.read`） | 返回 `{models:[ModelInfo...]}`。维修人员请求 `status=training` 得 403；请求 `all`/缺省时网关强制按 `active` 查询；请求 `active` 允许 |
| `GET /api/models/detail?signature=<原样签名>` | `models.read`（训练中详情需 `models.training.read`） | 返回 `{model:ModelInfo, artifacts:[ArtifactInfo...]}`；维修人员访问训练中模型 403；未知签名 404 |
| `POST /api/models/promote` | `models.promote` | 请求 `{signature}`；成功 `{activation:ActivationResult}`；仅 training 可转正；生成 v1 |
| `POST /api/models/readapt` | `models.readapt` | 请求 `{signature, contamination?}`；`contamination` 为有限数值，业务范围 `(0,0.5]`（由模型层最终校验）；仅 active；成功 `{activation}`，只重算阈值并保存新版本 |
| `POST /api/models/fallback` | `models.fallback` | 请求 `{signature, version}`，`version` 为正整数；成功 `{activation}`，其中 `version` 是实际采用的就近现存版本，`requested_version` 是请求值 |

说明：

- 签名是设备-模型表主键，按原字符串传给模型层（不规范化大小写/空格）。前端数据接入允许自定义签名；模型管理只读已有签名。
- `ModelInfo.status` 是 `"training"` 或 `"active"`；`available_versions` 只含当前磁盘现存且已提交的成果版本；`active_version` 可能指向缺失版本，仅当 `available_versions` 非空才视为可用。
- `ArtifactInfo` 含版本、`artifact_id`、阈值、污染率、特征维度、训练样本数、创建时间与本地路径；前端不把 `path` 用于文件操作。
- `readapt` 和 `fallback` 的失败不会修改版本计数器；前端只是转发。

## 5. 数据接入

| 方法与路径 | 权限 | 说明 |
|---|---|---|
| `GET /api/profiles` | `acquisition.read` | 返回 `{profiles:[...]}`；包含 `profile_id`、默认 `signature`、`display_name`、`equipment_class/label`、`description`、`channels`、`source`、`runs`、`feature_config`、`provenance_summary`，以及准备后的 `feature_dim`、`window_size`、`stride`、`baseline_windows`、`anomaly_windows`、`anomaly_injection_source` 等 |
| `GET /api/acquisition/status` | `acquisition.read` | 返回 `{status: AcquisitionEngine.status()}`：`paused`、`interval_seconds`、`interval_range_seconds`、`target_stream_id`、`streams`、`counters`、`history_size/capacity`、`model_port`、`profiles` |
| `GET /api/acquisition/history?limit=1..200` | `acquisition.read` | 返回 `{events:[SampleEvent...], size}`；最新事件在末尾；不含原始特征矩阵 |
| `POST /api/acquisition/start` | `acquisition.control` | 请求 `{profile_id, signature?}`；传给 `start_device`；立即返回 `{event}`。新签名首个事件为 `outcome_kind:"training"`，已激活签名返回 `prediction` |
| `POST /api/acquisition/stop` | `acquisition.control` | 请求 `{stream_id}`；返回 `{stopped_stream_id,target_stream_id}` |
| `POST /api/acquisition/inject` | `acquisition.control` | 请求 `{}`（当前目标流）或 `{stream_id?}`/`{signature?}`；返回 `{event}`。`input_kind:"anomaly"` 只是候选输入，模型可能判异也可能判常 |
| `POST /api/acquisition/interval` | `acquisition.control` | 请求 `{seconds}`；范围 0.05–86400（由数据获取层校验）；返回 `{previous_interval_seconds, interval_seconds}` |
| `POST /api/acquisition/pause` | `acquisition.control` | 暂停自动定时输入；返回 `{paused:true}`。显式启动/注入仍立即执行 |
| `POST /api/acquisition/resume` | `acquisition.control` | 恢复自动定时输入；返回 `{paused:false, interval_seconds}` |

`SampleEvent` 关键字段：`event_id`、`occurred_at`、`trigger`、`stream_id`、`signature`、`profile_id`、`source_run`、`input_kind`、`provenance`、`source_label`、`outcome_kind`、`outcome`、`ok`、`error`、`feature_dim`。当模型调用失败时 `ok:false`、`outcome_kind:"error"`、`outcome:null`、`error` 为 `类型: 信息`。训练期只返回训练接收，不产生预测；事件历史内存上限 200（前端宿主配置）。

## 6. 系统与审计

| 方法与路径 | 权限 | 说明 |
|---|---|---|
| `GET /api/system/processes` | `system.read` | 返回 `{processes, runtime, gateway}`。`processes` 含 `name`（model/acquisition）、`label`、`module`、`state`（running/starting/stopped/error/unreachable/stopping）、`pid`、`version`、`started_at`、`error`、`launch_count`，有 `system.manage` 时还有 `log_file`；`runtime` 含 data_dir、各模块版本；`gateway` 含网关 pid/version/url |
| `POST /api/system/start` | `system.manage` | 请求 `{targets?: ["model","acquisition"]}`；缺省启动两者。启动 acquisition 前会确保 model 就绪；返回与 processes 相同的字段 |
| `POST /api/system/stop` | `system.manage` | 请求 `{targets?: ["model","acquisition"]}`；缺省停止两者。单独停 model 时 acquisition 继续运行并按失败事件语义上报；返回进程快照 |
| `POST /api/system/shutdown` | `system.shutdown`（仅系统管理员） | 请求 `{}`；网关返回 `{stopping:true,pid}` 后停止网关与全部宿主；之后的 HTTP 不可用，需再次运行 `LabMonitor.exe` |
| `GET /api/audit?limit=1..200` | `audit.read`（仅系统管理员） | 返回 `{entries:[...]}`，最新在前。每条含 `at`、`actor{id,name,employee_id,role}`、`action`、`target`、`outcome`（ok/error）、`detail` |

进程状态字段反映最近健康检查：网关启动后为 `starting`，宿主健康后变 `running`；意外退出为 `error`，健康检查暂失败但仍存活为 `unreachable`。`log_file` 只在网关返回给有 `system.manage` 权限的响应中，不包含内部令牌。

## 7. 静态资源

`GET /` 返回 `web/index.html`；`GET /styles.css`、`/js/*.js`、`/favicon.svg` 等只从 `groups/frontend/web/` 读取，拒绝路径逃逸。HTML 响应带 CSP。前端使用 hash 路由（`#/overview`、`#/models`、`#/acquisition`、`#/analytics`、`#/datasets`），无需服务器 SPA 回退。

## 8. 最小调用示例（PowerShell）

```powershell
$base = 'http://127.0.0.1:8770'
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$options = Invoke-RestMethod "$base/api/auth/options"
$login = Invoke-RestMethod -Method Post -Uri "$base/api/auth/login" `
  -ContentType 'application/json' -Body (@{ user_id = $options.accounts[0].id } | ConvertTo-Json -Compress) `
  -WebSession $session
$csrf = @{ 'X-CSRF-Token' = $login.csrf }
Invoke-RestMethod -Method Post -Uri "$base/api/models/readapt" `
  -ContentType 'application/json' -Body (@{ signature = '设备签名'; contamination = 0.1 } | ConvertTo-Json -Compress) `
  -Headers $csrf -WebSession $session
```

直接以 `urllib`/`curl` 调用时需自行保存 Cookie 与 CSRF；浏览器端 API 封装见 `web/js/api.js`。
