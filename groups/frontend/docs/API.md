# 前端网关 HTTP API

> 仅面向本机回环调试/集成：`http://127.0.0.1:8770`（可用 `LAB_MONITOR_PORT` 或 `--port` 改端口）。  
> 版本：前端 `0.5.0`；内嵌工单模块 `work_order 0.1.0`；模型层 `0.3.0`（功能修订 `2026-12-31`）；数据获取 `0.1.0`（目录修订 `2026-12-28`）。请求/响应均为 UTF-8 JSON。除特别说明外，需要登录 Cookie；已认证写请求还需 `X-CSRF-Token`。

## 1. 约定

### 1.1 请求

- `Content-Type: application/json; charset=utf-8`（所有 POST/PATCH 写请求；网关实现也接受 DELETE 的 JSON 守卫，当前业务写接口使用 POST/PATCH）。
- 登录/注册成功后服务端设置 `Set-Cookie: lab_session=...; Path=/; Max-Age=43200; HttpOnly; SameSite=Strict`。客户端保存 Cookie。
- 登录/注册响应包含会话 `csrf`；之后所有已认证 POST/PATCH（以及存在时的 DELETE）都带 `X-CSRF-Token: <csrf>`。
- 浏览器同时校验 `Host` 为 `127.0.0.1:<port>` / `localhost:<port>`；带 `Origin` 的写请求必须同源回环。不要用跨域前端直接调用。
- 请求体上限 256 KiB，JSON 顶层必须为对象（无请求体的写操作可发送 `{}`）。
- 工单路由中的 ID、工号与设备签名按 URL 路径段传递；含特殊字符时请使用 URL 百分号编码。

### 1.2 响应

成功：

```json
{"ok": true, "...": "payload"}
```

失败：

```json
{"ok": false, "error": {"code": "forbidden", "message": "当前身份无权执行此操作"}}
```

状态码约定：`400` 参数/业务输入错误；`401` 未登录或会话失效；`403` CSRF/角色/来源/Host 不允许或责任人不匹配；`404` 资源或本机账号不存在；`409` 业务冲突（如工号重复、训练中模型不可预测、工单状态不允许该动作）；`415` 非 JSON 请求；`503` 后台宿主不可用或模型成果缺失；`500/502` 其他宿主/内部错误。模型层业务错误保留原始消息，并映射为 `error.code`（如 `invalid_contamination_error`、`insufficient_training_data_error`、`no_artifacts`）。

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

`permissions` 值（前端模型/数据/系统权限）：`models.read`、`models.training.read`、`models.promote`、`models.readapt`、`models.fallback`、`models.training_anomaly`、`models.fine_tune`、`acquisition.read`、`acquisition.control`、`system.read`、`system.manage`、`audit.read`、`system.shutdown`。工单权限是另一套命名，见第 6 节，并在 `/api/work-orders/meta` 中返回。`models.training_anomaly` 与 `models.fine_tune` 仅授予系统管理员和实验室管理员；维修人员可读取相关字段与原始事件，但调用写接口返回 403。

角色对应关系：见 README 权限矩阵；网关每次请求都从用户角色重新计算，不信任客户端传入的角色。

## 4. 模型

模型字段来自模型层 `to_dict()`；前端不重命名字段。

| 方法与路径 | 权限 | 说明 |
|---|---|---|
| `GET /api/models?status=all\|active\|training` | `models.read`（+训练中需 `models.training.read`） | 返回 `{models:[ModelInfo...]}`。维修人员请求 `status=training` 得 403；请求 `all`/缺省时网关强制按 `active` 查询；请求 `active` 允许 |
| `GET /api/models/detail?signature=<原样签名>` | `models.read`（训练中详情需 `models.training.read`） | 返回 `{model:ModelInfo, artifacts:[ArtifactInfo...]}`；维修人员访问训练中模型 403；未知签名 404 |
| `POST /api/models/promote` | `models.promote` | 请求 `{signature}`；成功 `{activation:ActivationResult}`；仅 training 可转正；生成 v1 |
| `POST /api/models/readapt` | `models.readapt` | 请求 `{signature, contamination?}`；`contamination` 为有限数值，业务范围 `(0,0.5]`（由模型层最终校验）；仅 active；成功 `{activation}`，在最新滑动训练集（当前成果历史 + 激活后运行时输入，容量有界 FIFO）上重新拟合森林、重算阈值并保存新版本 |
| `POST /api/models/fallback` | `models.fallback` | 请求 `{signature, version}`，`version` 为正整数；成功 `{activation}`，其中 `version` 是实际采用的就近现存版本，`requested_version` 是请求值 |
| `POST /api/models/training-errors` | `models.training_anomaly`（仅管理员） | 训练期模型级异常报告。请求 `{signature}`；不选择、不标记具体异常样本，不追加或改写训练数据。仅 training 可用；成功 `{result: TrainingAnomalyResult}`，含 `reported`/`newly_reported`/`fit_mode="contains_anomalies"`/`dataset_has_anomalies=true`；重复报告幂等。旧客户端附带 `sample_id`/`features` 会被忽略 |
| `POST /api/models/fine-tune` | `models.fine_tune`（仅管理员） | 预测反馈阈值微调。请求 `{signature, feedback_type, sample_id? , features?}`；`feedback_type` 为 `false_positive`（正常值报错）或 `false_negative`（异常漏报）；`sample_id` 原样来自预测/训练回执，`features` 为单条特征向量。成功 `{result: FineTuneResult}`，每次调用都新增一个成果版本（即使 `applied=false`） |

说明：

- 签名是设备-模型表主键，按原字符串传给模型层（不规范化大小写/空格）。前端数据接入允许自定义签名；模型管理只读已有签名。
- `ModelInfo.status` 是 `"training"` 或 `"active"`；`available_versions` 只含当前磁盘现存且已提交的成果版本；`active_version` 可能指向缺失版本，仅当 `available_versions` 非空才视为可用。
- `ArtifactInfo` 含版本、`artifact_id`、阈值、污染率、特征维度、训练样本数、创建时间与本地路径；前端不把 `path` 用于文件操作。
- `readapt` 和 `fallback` 的失败不会修改版本计数器；前端只是转发。
- **自动转正字段**：`ModelInfo.auto_promote_at` 为首次接收数据 + 24 小时的 UTC ISO 时间；`auto_promote_remaining_seconds` 仅 training 有值，active 为 `null`；`promotion_mode` 为 `manual` / `auto_24h` / `legacy`。没有后台定时线程：到期后由下一次模型初始化、查询或 `process` 懒触发自动转正。到期模型先被 `get/list` 自动转成 active；再调用 `POST /api/models/promote` 会得到 409 `model_already_active_error`。
- **拟合假设与反馈字段**：`ModelInfo`/`ArtifactInfo` 含 `fit_mode`（`pure_normal`：训练例为纯正常值，阈值严格高于全部训练样本分数；`contains_anomalies`：训练例中有异常值，按配置污染率取历史分位）；`ModelInfo.dataset_has_anomalies` 只表示管理员是否报告过训练期异常；`training_anomaly_count` 为恒 0 的兼容字段；`feedback_count` 为当前成果反馈数；`ArtifactInfo` 还含 `promotion_mode`。旧版 schema 1/2/format 1/2 成果兼容读取并折算为模型级含异常假设（旧逐样本标签不再保留）；format 1 显示为 `legacy`。
- **训练回执**：`TrainingAccepted` 含 `auto_promote_at`、`dataset_has_anomalies`、`sample_ids[]`；`sample_ids[i]` 对应本批第 i 行。只可从训练回执或公开事件中取得 ID，前端不得自行拼造。
- **预测回执**：`PredictionBatch` 含 `feedback_available`，每条 `predictions[i]` 含 `sample_id`。`feedback_available=false` 时 `sample_id` 均为 `null`（预测结果仍然有效，反馈查找表不可用）。近期预测样本查找表默认每模型 512 条，按先进先出淘汰；过期/未知 `sample_id` 返回 404 `unknown_sample_error`。
- **反馈语义**：`false_positive` 把阈值提到该样本分数之上使其改判正常；`false_negative` 把阈值降到该样本分数处使其改判异常。两者只调整阈值、不重新拟合森林；冲突时后提交者生效。`readapt` 不传 `contamination` 时沿用当前 `fit_mode`，重新训练森林并用新森林重评反馈事件后重放约束，显式传污染率时切到含异常分位假设；`fallback` 恢复所选成果的阈值、`fit_mode`、反馈快照与滑动训练集快照（`dataset_has_anomalies` 仍为模型级训练期报告标记，`false_negative` 不再改变它）。
- **滑动训练集字段**：`ModelInfo` 增加 `dataset_capacity`（容量，默认 4096）、`dataset_samples`（当前窗口行数）、`dataset_evicted`（累计淘汰行数）、`pending_training_samples`（已追加但尚未参与训练的运行时样本数）；`PredictionBatch.training_saved` 表示本次输入是否成功写入训练集。前端模型详情以“滑动训练集”展示当前窗口/容量/淘汰/待训练量。
- **常见错误**：`invalid_feedback_type_error` / `feedback_request_error` / `invalid_feature_error` → 400；`model_not_found_error` / `unknown_sample_error` → 404；`model_not_active_error` / `model_not_training_error` → 409；`feedback_store_error` / `storage_error` → 500。无法读取反馈查找表时预测不失败，仅 `feedback_available=false`。

## 5. 数据接入

| 方法与路径 | 权限 | 说明 |
|---|---|---|
| `GET /api/profiles` | `acquisition.read` | 返回 `{profiles:[...]}`；包含 `profile_id`、默认 `signature`、`display_name`、`equipment_class/label`、`description`、`channels`、`source`、`runs`、`feature_config`、`provenance_summary`，以及准备后的 `feature_dim`、`window_size`、`stride`、`baseline_windows`、`anomaly_windows`、`has_annotations`、`anomaly_injection_source` 等。`anomaly_injection_source` 为 `source_anomaly`（有标注，选取已标注异常窗）、`random_generated_anomaly`（无标注，随机生成一份异常数据）或 `source_anomaly_unavailable`（有标注但无完整异常窗）。当前数据获取目录含 5 项：4 个实验室设备 + 1 个泛机械设备（两台的 Revco 超低温冰箱为 `lab_ult_freezer_806016` / `lab_ult_freezer_806269`） |
| `GET /api/acquisition/status` | `acquisition.read` | 返回 `{status: AcquisitionEngine.status()}`：`paused`、`interval_seconds`、`interval_range_seconds`、`target_stream_id`、`streams`、`counters`、`history_size/capacity`、`model_port`、`profiles` |
| `GET /api/acquisition/history?limit=1..200` | `acquisition.read` | 返回 `{events:[SampleEvent...], size}`；最新事件在末尾；不含原始特征矩阵 |
| `POST /api/acquisition/start` | `acquisition.control` | 请求 `{profile_id, signature?}`；传给 `start_device`；立即返回 `{event}`。新签名首个事件为 `outcome_kind:"training"`，已激活签名返回 `prediction` |
| `POST /api/acquisition/stop` | `acquisition.control` | 请求 `{stream_id}`；返回 `{stopped_stream_id,target_stream_id}` |
| `POST /api/acquisition/inject` | `acquisition.control` | 请求 `{}`（当前目标流）或 `{stream_id?}`/`{signature?}`；**每次只注入一条异常数据**，不提供判异重试；旧客户端附带的 `ensure_anomaly`/`max_attempts` 被忽略。返回 `{event, attempts:1, event_ids:[id], effective, reason}`。有标注的数据集选取一条已标注异常窗（`source_anomaly`、`source_label=1`），无标注的数据集由数据获取层随机生成脚本/函数生成一份异常数据（`random_generated_anomaly`、`source_label=null`）。`input_kind:"anomaly"` 只是输入候选，模型可能判异也可能判常 |
| `POST /api/acquisition/interval` | `acquisition.control` | 请求 `{seconds}`；范围 0.05–86400（由数据获取层校验）；返回 `{previous_interval_seconds, interval_seconds}` |
| `POST /api/acquisition/pause` | `acquisition.control` | 暂停自动定时输入；返回 `{paused:true}`。显式启动/注入仍立即执行 |
| `POST /api/acquisition/resume` | `acquisition.control` | 恢复自动定时输入；返回 `{paused:false, interval_seconds}` |

`SampleEvent` 关键字段：`event_id`、`occurred_at`、`trigger`、`stream_id`、`signature`、`profile_id`、`source_run`、`input_kind`、`provenance`、`source_label`、`outcome_kind`、`outcome`、`ok`、`error`、`feature_dim`。当模型调用失败时 `ok:false`、`outcome_kind:"error"`、`outcome:null`、`error` 为 `类型: 信息`。训练期只返回训练接收，不产生预测；事件历史内存上限 200（前端宿主配置）。

注入响应说明：`attempts` 恒为 `1`，`event_ids` 只含本次产生的事件 id。`effective=true` 且 `reason="anomaly_detected"` 表示该条事件被模型判为异常（`outcome.predictions[].is_anomaly=true`）；`reason` 还可能为 `model_judged_normal`（模型判常）、`training`（模型训练期，只返回训练接收）、`model_error`（事件为失败回执）或 `unclassified`。未判异不会生成告警或健康异常，也不会自动重试；返回成功后网关立即触发一次工单历史同步。旧请求体中的 `ensure_anomaly`/`max_attempts` 不再校验也不再生效，网关始终只调用一次数据获取宿主。

## 6. 工单与维修（work_order 0.1.0）

所有接口均需已登录会话；下列“模块权限”由网关先按角色检查，再由 `work_order` 校验对象归属/状态。`POST`/`PATCH` 还要求 CSRF 与同源校验。

### 6.1 同步、状态与降级

- 网关持有唯一 `WorkOrderSystem`，存储于 `<data_dir>/work_order/store.json`。写操作串行落盘；状态机与健康分计算完全属于工单模块。
- 启动后后台线程约每 1 秒从数据获取宿主读取 `history(limit=200)`，逐条调用公开 `WorkOrderSystem.ingest_acquisition_event` 并幂等摄入；`state`、`statistics`、`devices/{signature}`、告警/工单/通知列表前也会尝试即时同步（模型宿主不可用不影响这些本地接口）。网关同时把“告警 id → 触发它的模型样本”记录到前端侧边文件 `<data_dir>/alert_feedback_links.json`，用于告警快捷反馈。
- 只消费 `ok=true && outcome_kind=="prediction"` 的模型原始判定，不重算 `is_anomaly`；训练接收和调用失败被忽略，不会生成健康分或告警。
- 模型宿主离线：`GET /api/work-orders/state`、`GET /api/work-orders/devices/{signature}` 返回 `503 model_state_unavailable`；告警、工单、人员、通知、统计仍可读。数据获取宿主离线时同步失败被静默跳过，本地工单状态仍可读。
- 模型 `readapt`/`fallback`/`fine_tune` 生成或切换版本后，在收到新版本预测前，设备健康为 `available:false`、`band:"unknown"`、`stale:true`、`stale_reasons:["model_version_changed"]`、`score:null`，旧分保留在 `last_known_score`；新版本首条预测重置健康窗口。自动/manual 转正同样会使健康等待新版本预测。
- 设备集合 = 模型签名 ∪ 本地观测/告警/工单签名；维修人员看不到纯训练中模型。重复同步由事件键去重，不重复累计健康或告警。

### 6.2 模块权限

所有角色都有：`state.read`、`alerts.read`、`work_orders.read`、`technicians.read`、`statistics.read`、`notifications.read`。

| 权限 | system_admin | lab_admin | maintenance | 含义 |
|---|:---:|:---:|:---:|---|
| `alerts.acknowledge` / `alerts.assign` / `alerts.resolve` / `alerts.dismiss` | ✓ | ✓ | — | 告警确认、分派、解决、忽略 |
| `work_orders.create` / `work_orders.assign` / `work_orders.verify` / `work_orders.reopen` / `work_orders.cancel` | ✓ | ✓ | — | 转单/建单、派工/改派、验收关闭、退回重办、取消 |
| `technicians.manage` | ✓ | ✓ | — | 登记/编辑维修人员档案 |
| `work_orders.claim` / `work_orders.accept` / `work_orders.complete` | — | — | ✓ | 自领、受理、完成报工 |
| `work_orders.record` | ✓ | ✓ | ✓ | 添加检修记录/备件更换 |

方法级限制：`claim` 仅维修人员且必须是启用的名册成员；`accept`/`complete` 只能由当前责任人执行；维修人员只能为本人负责且 `in_progress` 的工单添加记录，管理员可对非终态及 `completed` 工单添加记录；`closed`/`cancelled` 不可再加记录。`active` 令人员停用时，若仍有活跃工单或责任告警则返回 409。

### 6.3 元数据、策略、状态与统计

| 方法与路径 | 模块权限 | 说明 |
|---|---|---|
| `GET /api/work-orders/meta` | 登录即可 | 返回 `{module:"work_order", version:"0.1.0", permissions, labels, orders}`；`labels` 与 `orders` 给出等级/状态/优先级/健康档/记录类型及各角色的权限集合。注意这里的 `version` 是工单模块版本，不是前端版本 |
| `GET /api/work-orders/policy` | 登录即可 | 返回 `work_order` 的 `MaintenancePolicy.to_dict()`：`health`（窗口 20、衰减 0.6、健康阈值等）、`alerts`（等级超额比例阈值）、`sla`（各级响应分钟数）、`auto_assign_alerts`、`dedupe_history_size` |
| `GET /api/work-orders/state` | `state.read` | 返回 `{as_of, summary, devices}`。`summary` 含设备数、模型状态计数、健康档计数、活跃告警/工单数；`devices[]` 含 `signature`、`model`、`health`、`alerts{active,active_count,total_count,latest}`、`work_orders{active,active_count,total_count,latest}`、`status/status_label` |
| `GET /api/work-orders/devices/{signature}` | `state.read` | 返回 `devices[]` 中单个设备条目；无此签名或维修人员请求纯训练中设备为 404 `device_not_found`；模型宿主故障为 503 `model_state_unavailable` |
| `GET /api/work-orders/statistics` | `statistics.read` | 返回全量累计统计：`totals`、`alerts_by_grade/status`、`work_orders_by_status/priority`、`device_faults`、`mttr_minutes`/`mttr_sample_size`、`mean_response_minutes`/`mean_response_sample_size`、`repair_records_by_kind`、`parts_usage`、`definitions`。不提供时间窗过滤 |

工单与告警列表的 `active_only` 为真时分别保留 `open/acknowledged/converted` 告警与未到终态（含 `completed`）工单；`overdue` 按查询时刻计算。

### 6.4 维修人员名册

| 方法与路径 | 模块权限 | 请求/响应 |
|---|---|---|
| `GET /api/work-orders/technicians` | `technicians.read` | 返回 `{technicians, total}`；人员 DTO 含 `employee_id`、`name`、`role/role_label`、`department`、`skills`、`on_duty`、`active`、`max_open_work_orders`、`active_work_order_count`、`active_alert_count`、`load`、`available_for_assignment`、`created_at/updated_at` |
| `POST /api/work-orders/technicians` | `technicians.manage` | 请求 `{employee_id, name, department?, skills?, on_duty?, max_open_work_orders?}`；`skills` 为字符串数组（最多 20 项，每项 ≤32 字符，去重）；容量 1–100，默认 5；成功返回人员 DTO。重复工号 409 `technician_exists` |
| `PATCH /api/work-orders/technicians/{employee_id}` | `technicians.manage` | 请求为上述可更新字段的子集：`name`、`department`、`skills`、`on_duty`、`active`、`max_open_work_orders`；未知字段 400。`department:null` 清空部门；停用仍有负载人员 409 `technician_unavailable`；成功返回人员 DTO |

维修人员必须先由管理员按与账号相同的工号登记入名册；仅注册本机身份不会自动入册。名册技能只用于展示与人工筛选，自动分派当前按负载/值班/容量匹配。`on_duty` 只是可选性标记，不阻止管理员手动指派已启用人员。

### 6.5 告警

| 方法与路径 | 模块权限 | 说明 |
|---|---|---|
| `GET /api/work-orders/alerts?status=&grade=&signature=&responsible=&active_only=&limit=` | `alerts.read` | 返回 `{alerts,total,returned,limit}`，最新在前；每个告警含完整 `history`。`status` ∈ `open/acknowledged/converted/resolved/dismissed`；`grade` ∈ `low/medium/high/critical`；`active_only` 仅活跃告警；`limit` 1–500，默认 100；非法枚举/数值 400 |
| `GET /api/work-orders/alerts/{alert_id}` | `alerts.read` | 返回单个告警 DTO；未知 404 `alert_not_found` |
| `POST /api/work-orders/alerts/{alert_id}/ack` | `alerts.acknowledge` | 请求 `{note?}`；`open → acknowledged`，已确认重复调用幂等；其他状态 409 |
| `POST /api/work-orders/alerts/{alert_id}/assign` | `alerts.assign` | 请求 `{employee_id}`；仅 `open/acknowledged` 告警可指派给启用的维修人员（可以非当班）；同人幂等；无人/未知人员 404，冲突状态 409 |
| `POST /api/work-orders/alerts/{alert_id}/resolve` | `alerts.resolve` | 请求 `{note?}`；仅 `open/acknowledged`；转为工单后的 `converted` 必须随工单验收关闭，不能直接解决 |
| `POST /api/work-orders/alerts/{alert_id}/dismiss` | `alerts.dismiss` | 请求 `{reason}`（必填）；仅 `open/acknowledged`；之后同一设备的新异常会新建告警 |
| `POST /api/work-orders/alerts/{alert_id}/convert` | `work_orders.create` | 请求 `{title?, description?, priority?, assignee_employee_id?, due_at?}`；`priority` 默认继承告警等级，`due_at` 默认按 SLA。已有活跃关联工单时幂等返回同一详情；成功返回新建工单详情。告警变 `converted` 并记录 `work_order_id` |

告警 DTO 关键字段：`id`、`device_signature`、`grade/grade_label/grade_rank`、`status/status_label/is_active`、`first_seen_at`、`last_seen_at`、`occurrences`、`max_grade`、`latest_score`、`max_score`、`threshold`、`contamination`、`model_version`、`artifact_id`、`responsible_employee_id/name`、`work_order_id`、`acknowledged_by/at`、`closed_by/at`、`resolution`、`source`、`history[]`。`resolution` 可为 `manual_resolved`、`dismissed` 或 `work_order_closed`（含 `work_order_id`）。`history[].action` 包括 `created`、`auto_assigned`、`escalated`、`acknowledged`、`assigned`、`converted`、`resolved`、`dismissed`、`resolved_by_work_order`、`work_order_cancelled`。

前端附加字段：告警列表、告警详情、设备状态中的告警 DTO 还会带 `model_feedback`：`{available:true, reason:null, signature, sample_id, anomaly_score, model_version, event_id, occurred_at}`，描述触发该告警最近一次可反馈异常观测的模型样本；无可用关联时为 `{available:false, reason:"sample_reference_unavailable"}`。这是前端网关为快捷反馈附加的引用，不改变工单模块本身的 DTO 或存储；`sample_id` 必须原样传给 `POST /api/models/fine-tune`（`feedback_type:"false_positive"`）。快捷反馈只调整模型阈值并生成版本，不改变告警状态。告警由本版本上线前产生、侧边关联缺失、关联文件损坏或模型层样本窗口已过期时不会猜测或借用样本。

### 6.6 维修工单

| 方法与路径 | 模块权限 | 说明 |
|---|---|---|
| `GET /api/work-orders?status=&signature=&assignee=&priority=&active_only=&limit=` | `work_orders.read` | 返回 `{work_orders,total,returned,limit}`，摘要列表、最新在前。`status` ∈ `open/assigned/in_progress/completed/closed/cancelled`；`priority` ∈ `low/medium/high/critical`；`active_only` 排除 `closed/cancelled`；`limit` 1–500，默认 100 |
| `POST /api/work-orders` | `work_orders.create` | 手工建单请求 `{signature, title, description?, priority?="medium", assignee_employee_id?, due_at?}`；签名不要求在模型清单中；有责任人则直接 `assigned`，否则 `open`；成功返回工单详情 |
| `GET /api/work-orders/{work_order_id}` | `work_orders.read` | 返回工单详情（含 `description`、`created_by`、`alert_context`、`repair_records`、`history` 等）；未知 404 |
| `POST /api/work-orders/{work_order_id}/assign` | `work_orders.assign` | 请求 `{employee_id}`；`open/assigned/in_progress` 可派工/改派；目标须为启用人员；`in_progress` 改派后回 `assigned` 并清空 `accepted_at` |
| `POST /api/work-orders/{work_order_id}/claim` | `work_orders.claim` | 请求 `{}`；仅维修人员且名册启用，仅无责任人的 `open` 工单可自领为 `assigned` |
| `POST /api/work-orders/{work_order_id}/accept` | `work_orders.accept` | 请求 `{}`；仅责任人；`assigned → in_progress`，同人重复幂等 |
| `POST /api/work-orders/{work_order_id}/records` | `work_orders.record` | 请求 `{content, kind?="note", parts?}`；`kind` ∈ `note/diagnosis/repair/part_replacement`；`content` 1–2000 字；`parts` 为 `[{name, quantity, unit?}]`，最多 50 项，`name` 1–80 字，`quantity` 正有限数，`unit` ≤16 字；`part_replacement` 至少一项备件；仅登记，不扣库存、不改工单状态 |
| `POST /api/work-orders/{work_order_id}/complete` | `work_orders.complete` | 请求 `{resolution_summary}`（1–2000 字）；仅责任人；`in_progress → completed` |
| `POST /api/work-orders/{work_order_id}/reopen` | `work_orders.reopen` | 请求 `{reason}`（必填）；仅 `completed → in_progress`，`reopen_count` 加一、清空 `completed_at` |
| `POST /api/work-orders/{work_order_id}/verify` | `work_orders.verify` | 请求 `{note?}`；仅 `completed → closed`；若来源告警为 `converted` 且指向本单，则告警改为 `resolved`（`resolution.kind="work_order_closed"`） |
| `POST /api/work-orders/{work_order_id}/cancel` | `work_orders.cancel` | 请求 `{reason}`（必填）；非终态可取消；若来源告警为 `converted` 且指向本单，则告警回到 `open` 并清空 `work_order_id`，可再次转单 |

工单摘要字段：`id`、`title`、`device_signature`、`priority/priority_label`、`status/status_label`、`is_active`、`source`（`alert`/`manual`）、`source_alert_id`、`assignee_employee_id/name`、`created_at`、`updated_at`、`due_at`、`overdue`、`record_count`、`reopen_count`。详情另含：`description`、`created_by`、`accepted_at`、`completed_at`、`closed_at`、`cancelled_at`、`resolution_summary`、`cancel_reason`、`alert_context`、`repair_records[]`、`history[]`。

维修记录字段：`id`、`work_order_id`、`kind/kind_label`、`content`、`parts[{name,quantity,unit}]`、`author`（actor 快照）、`created_at`。工单历史动作包括 `created`、`assigned`、`reassigned`、`claimed`、`accepted`、`completed`、`reopened`、`verified_closed`、`cancelled`。

### 6.7 站内通知

| 方法与路径 | 模块权限 | 说明 |
|---|---|---|
| `GET /api/work-orders/notifications?unread_only=&limit=` | `notifications.read` | 返回 `{notifications,total,unread_count,returned,limit}`，最新在前；`limit` 1–500，默认 50；`unread_count` 为当前用户未读数，按受众隔离 |
| `POST /api/work-orders/notifications/{notification_id}/read` | `notifications.read` | 仅能标记当前用户可见通知；不可见按 404 `notification_not_found` 处理，不泄露存在性；返回单条通知 |
| `POST /api/work-orders/notifications/read-all` | `notifications.read` | 标记当前用户可见的全部未读；返回 `{marked, unread_count:0}` |

通知字段：`id`、`kind`、`title`、`message`、`level`（`info/warning/critical`）、`audience`（`technician`/`admins`）、`recipient_employee_id/name`、`alert_id`、`work_order_id`、`device_signature`、`created_at`、`read_by[]`、`read`。`technician` 仅对应工号可见，`admins` 对系统管理员/实验室管理员可见且各自独立已读。`kind` 包括 `alert_created`、`alert_escalated`、`alert_assigned`、`work_order_created`、`work_order_assigned`、`work_order_completed`、`work_order_reopened`、`work_order_closed`、`work_order_cancelled`。

### 6.8 错误、审计与 DTO 约定

工单错误沿用现有 `{ok:false,error:{code,message}}` 包装，错误码到 HTTP 状态的映射：

| `error.code` | HTTP | 场景 |
|---|---:|---|
| `invalid_request` / `invalid_actor` | 400 | 参数、枚举、数值、时间、actor 格式非法 |
| `permission_denied` / `forbidden` | 403 | 角色缺权限、非责任人执行操作 |
| `alert_not_found` / `work_order_not_found` / `technician_not_found` / `notification_not_found` / `device_not_found` / `not_found` | 404 | 对象不存在或不可见 |
| `invalid_state_transition` / `technician_exists` / `technician_unavailable` / `conflict` | 409 | 状态机或资源冲突 |
| `model_state_unavailable` / `acquisition_source_unavailable` | 503 | 模型/数据获取来源不可用；`state` 类接口会显式失败 |
| `storage_error` / `corrupt_store` / `work_order_error` | 500 | 持久化/存储损坏等内部错误 |

工单写操作及失败尝试都追加到 `audit.jsonl`，动作名包括 `work_orders.acknowledge_alert`、`work_orders.assign_alert`、`work_orders.resolve_alert`、`work_orders.dismiss_alert`、`work_orders.create_from_alert`、`work_orders.create`、`work_orders.assign`、`work_orders.claim`、`work_orders.accept`、`work_orders.add_record`、`work_orders.complete`、`work_orders.reopen`、`work_orders.verify`、`work_orders.cancel`、`work_orders.register_technician`、`work_orders.update_technician`、`work_orders.notification.read`、`work_orders.notifications.read_all`。响应 DTO 与 `WorkOrderSystem` 公开方法一致，另由前端附加上述 `model_feedback`；完整字段参考 `groups/work_order/docs/INTEGRATION.md`。告警快捷反馈调用的是模型接口，审计动作为 `models.fine_tune`，不会产生 `work_orders.*` 动作。

## 7. 系统与审计

| 方法与路径 | 权限 | 说明 |
|---|---|---|
| `GET /api/system/processes` | `system.read` | 返回 `{processes, runtime, gateway}`。`processes` 含 `name`（model/acquisition）、`label`、`module`、`state`（running/starting/stopped/error/unreachable/stopping）、`pid`、`version`、`started_at`、`error`、`launch_count`，有 `system.manage` 时还有 `log_file`；`runtime` 含 data_dir、各模块版本、`sklearn_version` 与 `model_capabilities`（如 `auto_promote_24h`、`training_anomaly`、`feedback_fine_tune`）；`gateway` 含网关 pid/version/url |
| `POST /api/system/start` | `system.manage` | 请求 `{targets?: ["model","acquisition"]}`；缺省启动两者。启动 acquisition 前会确保 model 就绪；返回与 processes 相同的字段 |
| `POST /api/system/stop` | `system.manage` | 请求 `{targets?: ["model","acquisition"]}`；缺省停止两者。单独停 model 时 acquisition 继续运行并按失败事件语义上报；返回进程快照 |
| `POST /api/system/shutdown` | `system.shutdown`（仅系统管理员） | 请求 `{}`；网关返回 `{stopping:true,pid}` 后停止网关与全部宿主；之后的 HTTP 不可用，需再次运行 `LabMonitor.exe` |
| `GET /api/audit?limit=1..200` | `audit.read`（仅系统管理员） | 返回 `{entries:[...]}`，最新在前。每条含 `at`、`actor{id,name,employee_id,role}`、`action`、`target`、`outcome`（ok/error）、`detail` |

进程状态字段反映最近健康检查：网关启动后为 `starting`，宿主健康后变 `running`；意外退出为 `error`，健康检查暂失败但仍存活为 `unreachable`。`log_file` 只在网关返回给有 `system.manage` 权限的响应中，不包含内部令牌。

## 8. 静态资源

`GET /` 返回 `web/index.html`；`GET /styles.css`、`/js/*.js`、`/favicon.svg` 等只从 `groups/frontend/web/` 读取，拒绝路径逃逸。HTML 响应带 CSP。前端使用 hash 路由（`#/overview`、`#/models`、`#/acquisition`、`#/analytics`、`#/workorders`、`#/datasets`），无需服务器 SPA 回退。

## 9. 最小调用示例（PowerShell）

```powershell
$base = 'http://127.0.0.1:8770'
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$options = Invoke-RestMethod "$base/api/auth/options"
$login = Invoke-RestMethod -Method Post -Uri "$base/api/auth/login" `
  -ContentType 'application/json' -Body (@{ user_id = $options.accounts[0].id } | ConvertTo-Json -Compress) `
  -WebSession $session
$csrf = @{ 'X-CSRF-Token' = $login.csrf }
# 查询当前设备健康与告警/工单
Invoke-RestMethod -Uri "$base/api/work-orders/state" -WebSession $session
Invoke-RestMethod -Uri "$base/api/work-orders/alerts?active_only=1" -WebSession $session
# 管理员手工建单
Invoke-RestMethod -Method Post -Uri "$base/api/work-orders" `
  -ContentType 'application/json' -Body (@{ signature = '设备签名'; title = '巡检发现异响'; priority = 'high' } | ConvertTo-Json -Compress) `
  -Headers $csrf -WebSession $session
# 训练模型：模型级报告训练期出现设备异常（仅管理员；不提交具体样本）
Invoke-RestMethod -Method Post -Uri "$base/api/models/training-errors" `
  -ContentType 'application/json' -Body (@{ signature = '设备签名' } | ConvertTo-Json -Compress) `
  -Headers $csrf -WebSession $session
# 运行中模型：提交异常漏报反馈（sample_id 来自 PredictionRecord.sample_id；每次调用保存新版本）
Invoke-RestMethod -Method Post -Uri "$base/api/models/fine-tune" `
  -ContentType 'application/json' -Body (@{ signature = '设备签名'; feedback_type = 'false_negative'; sample_id = 'pred:...' } | ConvertTo-Json -Compress) `
  -Headers $csrf -WebSession $session
# 立刻注入一条异常数据（有标注取已标注异常窗，无标注随机生成；不自动重试）
Invoke-RestMethod -Method Post -Uri "$base/api/acquisition/inject" `
  -ContentType 'application/json' -Body (@{ stream_id = 'stream-1' } | ConvertTo-Json -Compress) `
  -Headers $csrf -WebSession $session
# 告警快捷反馈：使用告警 DTO 的 model_feedback 引用提交正常值误报
$alerts = Invoke-RestMethod -Uri "$base/api/work-orders/alerts?active_only=1" -WebSession $session
$targetAlert = $alerts.alerts | Where-Object { $_.model_feedback.available } | Select-Object -First 1
Invoke-RestMethod -Method Post -Uri "$base/api/models/fine-tune" `
  -ContentType 'application/json' -Body (@{ signature = $targetAlert.model_feedback.signature; feedback_type = 'false_positive'; sample_id = $targetAlert.model_feedback.sample_id } | ConvertTo-Json -Compress) `
  -Headers $csrf -WebSession $session
```

直接以 `urllib`/`curl` 调用时需自行保存 Cookie 与 CSRF；浏览器端 API 封装见 `web/js/api.js`。
