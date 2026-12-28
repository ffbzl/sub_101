# 工单与维修模块对接契约（给前端 / 集成方）

> **读者**：后续实现“工单与维修”页面/网关路由的前端小组、项目协调方与审计方。  
> **资产**：`groups/work_order/`（工单与维修小组），版本 `0.1.0`，核对日期 2026-12-28。  
> **机器清单**：[ASSET_MANIFEST.json](../ASSET_MANIFEST.json)。  
> **共享规则（先读）**：[ASSET_MANAGEMENT_FOR_LLM.md](../../../ASSET_MANAGEMENT_FOR_LLM.md)。  
> **设计/公式说明**：[README.md](../README.md)。

## 1. 定位与硬规则

1. 本模块**只交付工单/维修业务能力**：从模型层公开状态整理当前设备信息、健康度与告警分级、告警生命周期、维修工单、检修记录/备件更换、维修人员名册、站内通知、工单统计。
2. **不修改**模型层、数据获取层、前端任何文件，不读取其内部存储/下划线成员/私有 RPC 实现。模型状态只通过 `ModelManager.list_models()` 的公开结果或调用方自行封装的 `ModelStateSource`；数据获取只消费公开 `SampleEvent.to_dict()` / `history()` 形状。
3. 本模块**不是 HTTP 服务**，不含页面、会话、Cookie、CSRF、密码、TCP 监听、定时线程。请在前端网关内嵌入 `WorkOrderSystem`（或由未来独立宿主持有后经网关 RPC 调用），由前端负责登录鉴权、CSRF、审计、HTTP 错误映射。
4. 模块以**进程内 `RLock` + 原子 JSON 文件**持久化；同一 `storage_dir` 只允许一个活的写者进程/实例。没有跨进程锁；不要让多个网关/多个实例指向同一个 `storage_dir`。
5. 所有公开方法接受的 `actor` 是**前端已认证用户的快照**（`id`、`name`、`employee_id`、`role`），不是 token；`role` 使用前端现有代码 `system_admin` / `lab_admin` / `maintenance`。本模块不负责认证。
6. 所有返回值均为新构造的 JSON 安全 `dict`/`list`（浮点数已校验为有限值；返回对象被调用方修改不会影响内部状态）。时间字符串均为 ISO-8601 UTC（毫秒精度，`+00:00`）。
7. 设备键是模型签名 `signature`（`device_signature`）；本模块没有设备台账，不声称存在单个物理设备编号或实验室归属。

## 2. 导入与实例化

```python
from work_order import WorkOrderSystem, ModelLayerStateSource

service = WorkOrderSystem(
    storage_dir,                       # 必传或默认 %LOCALAPPDATA%/LabMonitorData/work_order；仓库外
    model_source=...,                  # 仅状态读取需要；见第 3 节
    policy=MaintenancePolicy(),        # 可选；默认 DEFAULT_POLICY，见 README 第 4 节
    clock=None,                        # 可选；测试可注入确定性 UTC 时钟
)
```

- 包源位于 `groups/work_order/src`；`import work_order` 需要将其加入 `PYTHONPATH` 或可编辑安装（`pip install -e groups/work_order`）。**运行时只依赖 Python 标准库**（`>=3.11`，本机验证 3.12.2）。
- 构造时若 `storage_dir/store.json` 不存在会创建空库（立即原子落盘）；若已存在会加载。JSON 损坏、`schema_version` 不符或缺必需字段抛 `CorruptStoreError`，**不会**自动清库覆盖。
- 同一进程建议只构造一个 `WorkOrderSystem(storage_dir)` 作为单例；其方法线程安全。没有 `close()` 资源需要释放（每次写入已落盘）。
- 状态读取之外的业务方法（告警流转、工单、名册、通知、统计）**不需要** `model_source`。

## 3. 从模型模块获取当前状态（只读适配）

### 3.1 两种合法方式

**方式 A：同进程持有公开 `ModelManager`（例如测试或未来的合并宿主）**

```python
from model_layer import ModelManager
service = WorkOrderSystem(storage_dir, model_source=ModelLayerStateSource(manager))
```

`ModelLayerStateSource` 只调用一次公开的 `manager.list_models()`，对每个公开 `ModelInfo` 调 `.to_dict()`；不访问 `registry.json`/`artifacts/`/`training/`，不导入 `model_layer` 私有成员，也不触发自愈之外的写操作。它不依赖硬编码模型层包导入（可对接字段兼容的替身）。

**方式 B：前端网关当前的分进程架构（建议集成方式）**

前端 `frontend.service_manager.ServiceManager` 已提供私有宿主 RPC `call_host("model", "GET", "/models")`，返回 `{"models": [ModelInfo.to_dict(), ...]}`。在前端网关内实现一个只读端口即可（**这段适配器属于前端后续集成代码，本组并未修改或创建它**）：

```python
class RpcModelStateSource:
    def __init__(self, services):
        self._services = services

    def list_model_states(self):
        # 复用前端现有 ServiceManager.call_host；
        # 不向浏览器暴露私有端口/令牌，也不新建第二个 ModelManager。
        return self._services.call_host("model", "GET", "/models")
```

`WorkOrderSystem._read_model_states()` 兼容两种返回：`[...]` 或 `{"models": [...]}`。若模型宿主未启动/关闭/异常，`get_current_state`/`get_device_state` 抛 `ModelStateUnavailableError`（建议 HTTP 503），**不会**返回伪造的模型状态或健康分；告警/工单列表接口仍可独立使用。

### 3.2 归一化后的模型视图

`normalize_model_state()` 输出（每个 `devices[i]["model"]`）：

| 字段 | 说明 |
|---|---|
| `signature` | 原样字符串，模型层主键 |
| `status` | `training` / `active`（模型层原状态） |
| `state` | 本模块整理后的可用状态：`active`（active 且有现存成果）/ `training` / `artifacts_missing`（active 但成果/阈值缺失）/ `not_registered`（仅见于观测/工单、不在模型清单中） |
| `state_label` | 运行中 / 训练中 / 成果缺失 / 未登记模型 |
| `available` | 仅 `state=="active"` 为 true（即可用于预测与健康判定） |
| `active_version` / `next_version` / `available_versions` | 原样模型层字段（可用成果版本列表为空表示失效） |
| `threshold` / `contamination` | 当前可用成果值；失效/训练中为 null |
| `feature_dim` / `training_samples` | 原样（可为 null/0） |
| `created_at` / `updated_at` | 模型层原字符串（若有） |

> 不向维修人员返回**纯训练中**模型：`get_current_state` 对 `maintenance` 角色过滤掉 `model.state=="training"` 的签名（与前端模型管理页的既有权限口径一致）；`lab_admin`/`system_admin` 可见训练中模型，但其 `health.available=false`、`score=null`。如果训练中签名已有异常/手工工单（正常流程不应发生），该设备条目仍会被过滤，但工单详情与列表仍可读。

### 3.3 模型版本变化的健康度语义

- 每次摄入预测都保留 `model_version`、`artifact_id`、`threshold`、`contamination`。
- 当窗口内出现新的 `model_version`，健康窗口**重置为该版本第一条**，避免混合不同版本的严重度；因此再适应/回退后收到第一条新版本预测时 `health.observation_count` 会变为 1。
- 在收到新版本预测之前，`get_device_state`/`get_current_state` 对照实时模型 `active_version`：若最新观测版本不一致，返回 `health.available=false`、`health.stale=true`、`stale_reasons=["model_version_changed"]`、`score=null`、`band="unknown"`、`last_known_score=<旧分>`。前端应据此显示“待新版本数据确认”，不要把旧分当作当前值展示。
- 旧观测不会删除（仍在持久化窗口/journal 的历史记录内），只是不再计入当前新鲜健康分；告警的 `occurrences` 与历史保留跨版本累计。

## 4. 角色权限与 Actor 约定

### 4.1 Actor

```json
{"id": "用户内部 id", "name": "姓名", "employee_id": "工号", "role": "lab_admin"}
```

- 与前端 `Auth.User.to_actor()` 的四个字段完全一致；额外字段会被忽略。
- 校验：`id` 非空 ≤128 字符；`name` 2–64 字符（折叠空白）；`employee_id` 为前端同款格式（2–24 位字母/数字/下划线/短横线，首字符字母或数字）；`role ∈ {system_admin, lab_admin, maintenance}`。格式错抛 `InvalidActorError`（`code=invalid_actor`）。
- 本模块不保存/不验证密码、会话或登录态。调用者必须先用前端会话/CSRF 校验得到真实用户，再把其 `to_actor()` 传入。

### 4.2 权限矩阵（模块内 `permissions_for_role()`）

所有角色都拥有：`state.read`、`alerts.read`、`work_orders.read`、`technicians.read`、`statistics.read`、`notifications.read`。

| 权限 | system_admin | lab_admin | maintenance |
|---|---:|---:|---:|
| `alerts.acknowledge` / `alerts.assign` / `alerts.resolve` / `alerts.dismiss` | ✓ | ✓ | — |
| `work_orders.create` / `work_orders.assign` / `work_orders.verify` / `work_orders.reopen` / `work_orders.cancel` | ✓ | ✓ | — |
| `technicians.manage` | ✓ | ✓ | — |
| `work_orders.claim` / `work_orders.accept` / `work_orders.complete` | — | — | ✓ |
| `work_orders.record` | ✓（非终态/待验收） | ✓（非终态/待验收） | ✓（仅本人且 `in_progress`） |

方法级补充：

- `claim_work_order` 仅当 `actor.role=="maintenance"` 且该工号在名册中启用；工单必须 `open` 且无责任人。
- `accept_work_order` / `complete_work_order` 仅工单责任人（`assignee_employee_id == actor.employee_id`）可做。
- `add_repair_record`：维修人员仅本人负责且 `in_progress`；管理员可对非终态和 `completed` 工单追加任意合法记录类型（含备件）；`closed`/`cancelled` 均不可。
- `update_technician(..., active=False)` 若该人员仍有未关闭工单或待处理/已确认责任告警，抛 `TechnicianUnavailableError`（409），需先改派/关闭/忽略。
- 前端现有 `roles.py` 的模型/数据权限与工单权限是两套体系：后续接入时需在前端角色表中补充/映射本模块的权限（或直接按角色做路由门控并透传 Actor），不要改变本模块的归属判断。
- `get_current_state` 对维修人员过滤纯训练中模型，其余读接口按上表开放。

## 5. 数据获取接入

### 5.1 三种入口

| 方法 | 使用场景 | 返回 |
|---|---|---|
| `ingest_acquisition_event(event)` | 宿主已有单条公开数据获取 `SampleEvent`（对象或 `to_dict()` 字典） | 摄入结果（见 5.3） |
| `sync_from_acquisition(source, limit=200)` | 宿主持有 `AcquisitionEngine`（`history()` 返回 list）或 `ControlClient`/适配器（返回 `{"ok":true,"events":[...]}`） | 汇总计数 |
| `record_prediction(...)` | 非 SampleEvent 来源的自定义预测管线；参数：`signature`, `is_anomaly`, `anomaly_score`, `threshold`, `model_version`, `artifact_id`, `contamination`，可选 `occurred_at`, `event_key`, `stream_id`, `input_kind`, `provenance`, `source_label` | 摄入结果 |

`limit` 必须是 1..1000 的整数；`sync_from_acquisition` 对没有 `.history` 的对象抛 `InvalidRequestError`，对底层宿主/历史读取失败包装为 `AcquisitionSourceError`（`code=acquisition_source_unavailable`，建议 503）。

**建议前端接线（尚未实现）**：网关内封装

```python
class RpcAcquisitionSource:
    def __init__(self, services):
        self._services = services

    def history(self, *, limit=200):
        return self._services.call_host(
            "acquisition", "GET", "/history", params={"limit": limit}
        )
```

并在网关后台线程每 1–2 秒（或复用现有轮询回调）调用
`work_order_service.sync_from_acquisition(source, limit=200)`。
不要新建第二个 `AcquisitionEngine`；这里只消费现有宿主公开历史。前端数据获取宿主当前历史容量为 200；一次 `limit=200` 可覆盖全量，重复轮询是幂等的。如果后端轮询间隔过长导致数据获取宿主历史已滚出 200 条，本模块无法找回那些事件（已知限制）。

### 5.2 哪些事件会被摄入/忽略

| 输入特征 | 结果 |
|---|---|
| `ok=false` 或 `outcome_kind=="error"` | **忽略** `ignored_reason="model_call_failed"`，`ignored_detail` 保留错误字符串；不产生健康/告警，绝不当作正常 |
| `outcome_kind=="training"` | **忽略** `ignored_reason="training_no_prediction"`；训练接收不是预测 |
| `ok=true` 且 `outcome_kind=="prediction"`，`outcome.kind=="prediction"` | 校验并处理 `outcome.predictions` 中每一行 |
| 其他/结构缺失/数值非法/签名不匹配等 | 抛 `InvalidRequestError`（400），状态不被修改 |

预测事件必需字段：`signature`、`ok`（bool）、`outcome_kind=="prediction"`、`outcome` 对象；`outcome` 内 `kind=="prediction"`、`signature`（若给出必须与事件一致）、`model_version` 正整数、`artifact_id` 非空字符串、`threshold` 有限数、`contamination ∈ (0,0.5]`、`predictions` 非空数组；每个预测含严格 bool `is_anomaly` 与有限数 `anomaly_score`。`is_anomaly` 原样采信（不通过阈值重算）；即使分数高于阈值但模型标 `False`，也不会产生告警/负担。

### 5.3 摄入结果与幂等

```json
{
  "accepted": true,
  "duplicate": false,
  "ignored_reason": null,
  "ignored_detail": null,
  "signature": "设备签名",
  "event_key": "acquisition:...",
  "predictions_processed": 1,
  "observations": [
    {
      "index": 0,
      "is_anomaly": true,
      "anomaly_score": 0.56,
      "threshold": 0.5,
      "severity": 0.45945945945945965,
      "grade": "medium",
      "alert": {
        "id": "AL-000001",
        "grade": "medium",
        "created": true,
        "updated": false,
        "escalated": false
      }
    }
  ],
  "health": {"score": 71.3, "band": "watch", "label": "需关注"},
  "alerts_created": 1,
  "alerts_updated": 0
}
```

- 数据获取事件的自动去重键为 `acquisition:<signature>:<event_id 或 ?>:<occurred_at>:<stream_id>`（多预测批次按 `#index` 细分）；`record_prediction(event_key=...)` 使用调用方提供的键。最近 `policy.dedupe_history_size`（默认 1000 ≥ 数据获取历史容量）个已处理键持久化，重复轮询返回 `accepted=false, duplicate=true, ignored_reason="duplicate"`，不会重复累计健康/告警。
- 训练/失败事件的忽略是**无副作用**的：不会写入去重键/观测，也不会新增通知；重复轮询仍返回忽略原因。
- 对于多预测批次（`record_prediction` 以外），部分预测重复时只处理未见过行，`observations` 仅列已处理行；`event_key` 为批次基键。
- `predictions_processed` 为本次实际计入健康/告警的预测行数；`health` 是处理后该设备的当前健康分摘要（仅 `accepted=true` 时有值）。

## 6. 主读取接口：`get_current_state(actor)` / `get_device_state(actor, signature)`

`get_current_state` 每次调用读取实时模型状态并与本地健康/告警/工单合并，返回前端可直接渲染的读模型。设备集合 = 模型清单签名 ∪ 本地有观测的签名 ∪ 有告警/工单的签名（再按角色过滤训练中模型，见 3.2）。排序：`critical`、`degraded`、`watch`、`healthy`、`unknown`，同级按签名升序。

```json
{
  "as_of": "2026-12-28T08:01:00.000+00:00",
  "summary": {
    "device_count": 1,
    "model_states": {"active": 1, "training": 0, "artifacts_missing": 0, "not_registered": 0},
    "health_counts": {"healthy": 0, "watch": 1, "degraded": 0, "critical": 0, "unknown": 0},
    "active_alert_count": 1,
    "active_work_order_count": 0
  },
  "devices": [
    {
      "signature": "设备签名",
      "model": {
        "signature": "设备签名", "status": "active", "state": "active", "state_label": "运行中",
        "available": true, "active_version": 1, "next_version": 2, "available_versions": [1],
        "threshold": 0.5, "contamination": 0.05, "feature_dim": 72, "training_samples": 54,
        "created_at": "...", "updated_at": "..."
      },
      "health": {
        "available": true, "score": 71.3, "band": "watch", "label": "需关注",
        "stale": false, "stale_reasons": [], "last_known_score": null,
        "observation_count": 2, "anomaly_count": 1, "window_size": 20,
        "latest_observation": {
          "occurred_at": "...", "is_anomaly": true, "anomaly_score": 0.56, "threshold": 0.5,
          "contamination": 0.05, "model_version": 1, "artifact_id": "设备签名_v1",
          "severity": 0.45945945945945965, "grade": "medium", "alert_id": "AL-000001",
          "stream_id": "stream-1", "input_kind": "anomaly", "provenance": "source_anomaly",
          "source_label": 1
        }
      },
      "alerts": {
        "active": ["<Alert DTO，见 7.1>"],
        "active_count": 1, "total_count": 1, "latest": "<最新 Alert DTO>"
      },
      "work_orders": {
        "active": ["<WorkOrder 摘要 DTO，见 7.2>"],
        "active_count": 0, "total_count": 0, "latest": null
      },
      "status": "watch",
      "status_label": "需关注"
    }
  ]
}
```

`health` 状态规则：

| 情况 | `available` | `score` | `band` | `stale` | `stale_reasons` | `last_known_score` |
|---|---:|---|---|---:|---|---|
| active 可用且最新观测版本匹配 | true | 0–100 | 对应 band | false | `[]` | null |
| 无任何预测观测（active） | false | null | unknown | false | `[]` | null |
| 有观测，但模型最新版本 ≠ 当前 active_version | false | null | unknown | true | `["model_version_changed"]` | 旧分（若有） |
| 模型 training / artifacts_missing / not_registered | false | null | unknown | 有旧观测时 true | `["model_training"]` / `["model_artifacts_missing"]` / `["model_not_registered"]` | 旧分（若有） |

`get_device_state(actor, signature)` 返回上述 `devices[]` 中的单个元素（找不到/无权可见时抛 `DeviceNotFoundError`）。当前状态读接口不缓存模型列表：每次调用访问 `model_source`，所以模型宿主故障会即时反映为 `ModelStateUnavailableError`。建议前端另行展示本模块的告警/工单列表（不依赖模型宿主）避免模型离线时整个页面不可用。

## 7. DTO 字段参考

### 7.1 告警 Alert

```json
{
  "id": "AL-000001",
  "device_signature": "设备签名",
  "grade": "medium", "grade_label": "一般", "grade_rank": 2,
  "status": "open", "status_label": "待处理", "is_active": true,
  "first_seen_at": "...", "last_seen_at": "...", "created_at": "...", "updated_at": "...",
  "occurrences": 1, "max_grade": "medium", "max_grade_label": "一般",
  "latest_score": 0.56, "max_score": 0.56, "threshold": 0.5, "contamination": 0.05,
  "model_version": 1, "artifact_id": "设备签名_v1",
  "responsible_employee_id": "MNT-001", "responsible_name": "维修员乙",
  "work_order_id": null,
  "acknowledged_by": null, "acknowledged_at": null,
  "closed_by": null, "closed_at": null, "resolution": null,
  "source": {"stream_id": "stream-1", "profile_id": "...", "input_kind": "anomaly", "provenance": "source_anomaly", "source_label": 1},
  "history": [
    {"at": "...", "by": null, "action": "created", "status": "open", "note": "auto-created from anomalous prediction"},
    {"at": "...", "by": null, "action": "auto_assigned", "status": "open", "note": "MNT-001"}
  ]
}
```

- 状态：`open` 待处理 / `acknowledged` 已确认 / `converted` 已转工单 / `resolved` 已解决 / `dismissed` 已忽略。`is_active` 等价于 `status ∈ {open, acknowledged, converted}`。
- `by=null` 表示系统自动动作；否则为当时 actor 快照。`history[].action` 取 `created`、`auto_assigned`、`escalated`、`acknowledged`、`assigned`、`converted`、`resolved`、`dismissed`、`resolved_by_work_order`、`work_order_cancelled`。
- `resolution`：`null` 或 `{"kind":"manual_resolved","note":...|null}` / `{"kind":"dismissed","note":"必填原因"}` / `{"kind":"work_order_closed","work_order_id":"WO-...","note":...|null}`。
- `work_order_id` 仅指向当前活跃的关联工单（转单后、验收后保留最近关联；取消后清空）。`source` 仅记录创建该告警第一份异常观测的来源元数据。

### 7.2 工单摘要与详情

列表 `list_work_orders()` 返回**摘要**（无 `description`/`repair_records`/`history` 等重字段），`get_work_order()` 与创建/流转方法返回**详情**（在摘要基础上增加以下字段）：

```json
{
  "id": "WO-000001", "title": "设备签名 · 一般告警", "description": "来源告警 AL-000001：...",
  "device_signature": "设备签名",
  "priority": "medium", "priority_label": "中",
  "status": "assigned", "status_label": "已派工", "is_active": true,
  "source": "alert", "source_alert_id": "AL-000001",
  "assignee_employee_id": "MNT-001", "assignee_name": "维修员乙",
  "created_at": "...", "updated_at": "...", "due_at": "...", "overdue": false,
  "record_count": 0, "reopen_count": 0,

  "created_by": {"id": "...", "name": "...", "employee_id": "ADM-001", "role": "lab_admin"},
  "accepted_at": null, "completed_at": null, "closed_at": null, "cancelled_at": null,
  "resolution_summary": null, "cancel_reason": null,
  "alert_context": {
    "alert_id": "AL-000001", "grade": "medium", "grade_label": "一般", "occurrences": 1,
    "latest_score": 0.56, "max_score": 0.56, "threshold": 0.5, "contamination": 0.05,
    "model_version": 1, "artifact_id": "设备签名_v1", "first_seen_at": "...", "last_seen_at": "..."
  },
  "repair_records": [
    {
      "id": "RR-000001", "work_order_id": "WO-000001",
      "kind": "part_replacement", "kind_label": "备件更换",
      "content": "更换主轴轴承并补充润滑脂。",
      "parts": [{"name": "轴承 6205", "quantity": 2, "unit": "件"}],
      "author": {"id": "...", "name": "维修员乙", "employee_id": "MNT-001", "role": "maintenance"},
      "created_at": "..."
    }
  ],
  "history": [
    {"at": "...", "by": {"...": "actor 快照"}, "action": "created", "status": "open", "note": "from alert AL-000001"},
    {"at": "...", "by": {"...": "actor 快照"}, "action": "assigned", "status": "assigned", "note": "MNT-001 (维修员乙)"}
  ]
}
```

- 状态：`open` 待派工 / `assigned` 已派工 / `in_progress` 处理中 / `completed` 待验收 / `closed` 已关闭 / `cancelled` 已取消。`is_active` 等价于未到终态（含 `completed`）。
- `source`：`alert`（自动带 `alert_context` 与 `source_alert_id`）或 `manual`（`alert_context=null`）。
- `overdue`：`due_at < now` 且状态非 `closed`/`cancelled`（使用注入时钟计算，列表与详情在查询时现算）。
- 记录 `kind`：`note` 备注 / `diagnosis` 故障诊断 / `repair` 维修处理 / `part_replacement` 备件更换（必须至少一个 part）。`parts[].name` 1–80 字符，`quantity` 正有限数，`unit` 可空 ≤16 字符。备件只是更换登记，不扣库存。
- `history[].action`：`created`、`assigned`、`reassigned`、`claimed`、`accepted`、`completed`、`reopened`、`verified_closed`、`cancelled`（告警历史动作见 7.1）；`by` 为操作者快照。
- 流转方法返回详情；列表返回 `{"work_orders":[摘要...], "total":匹配总数, "returned":实际返回数, "limit":...}`，最新创建在前。

### 7.3 告警列表

`list_alerts(...)` 返回 `{"alerts":[Alert DTO...], "total":匹配总数, "returned":..., "limit":...}`，最新创建在前，过滤条件先于分页；`alert` 含完整 `history`。

### 7.4 维修人员 Technician

```json
{
  "employee_id": "MNT-001", "name": "维修员乙", "role": "maintenance", "role_label": "维修人员",
  "department": "设备处", "skills": ["离心机", "液压"], "on_duty": true, "active": true,
  "max_open_work_orders": 5,
  "active_work_order_count": 1, "active_alert_count": 1, "load": 2,
  "available_for_assignment": true,
  "created_at": "...", "updated_at": "..."
}
```

- `active_work_order_count` 统计未关闭（含待验收）且指派给该人员的工单；`active_alert_count` 统计 `open`/`acknowledged` 且责任人为该人员的告警（`converted` 由对应工单计入，避免重复）；`load=两者之和`。
- `list_technicians()` 按工号升序返回 `{"technicians":[...], "total":...}`。`skills` 仅作展示/人工筛选，自动分派当前按负载/值班/容量，不做技能匹配。
- 时间/容量限制：`max_open_work_orders` 1..100，默认 5；`skills` 最多 20 项、每项 ≤32 字符，自动去重。

### 7.5 站内通知 Notification

```json
{
  "id": "NT-000001", "kind": "alert_created", "title": "新告警：一般",
  "message": "...", "level": "warning",
  "audience": "technician", "recipient_employee_id": "MNT-001", "recipient_name": "维修员乙",
  "alert_id": "AL-000001", "work_order_id": null, "device_signature": "设备签名",
  "created_at": "...", "read_by": [], "read": false
}
```

- `audience`：`technician`（仅 `recipient_employee_id` 对应人员可见）或 `admins`（`system_admin`/`lab_admin` 均可见；两位管理员各自独立已读）。
- `kind`：`alert_created`、`alert_escalated`、`alert_assigned`、`work_order_created`、`work_order_assigned`、`work_order_completed`、`work_order_reopened`、`work_order_closed`、`work_order_cancelled`。`level`：`info`/`warning`/`critical`（仅展示分级，不参与业务判定）。
- `list_notifications(actor, unread_only=False, limit=50)` 返回 `{"notifications":[...], "total":过滤后总数, "unread_count":当前 actor 未读数, "returned":..., "limit":...}`，最新在前。`mark_notification_read(actor, id)` 返回单条 DTO；`mark_all_notifications_read(actor)` 返回 `{"marked": n, "unread_count": 0}`。对不可见通知执行已读操作抛 `NotificationNotFoundError`（不泄露存在性）。

### 7.6 统计 `get_statistics(actor)`

```json
{
  "as_of": "...",
  "totals": {
    "alerts": 3, "active_alerts": 1, "work_orders": 3, "active_work_orders": 1,
    "closed_work_orders": 1, "repair_records": 1, "technicians": 2, "active_technicians": 2
  },
  "alerts_by_grade": {"low": 1, "medium": 1, "high": 0, "critical": 1},
  "alerts_by_status": {"open": 0, "acknowledged": 0, "converted": 1, "resolved": 1, "dismissed": 1},
  "work_orders_by_status": {"open": 0, "assigned": 0, "in_progress": 0, "completed": 1, "closed": 1, "cancelled": 1},
  "work_orders_by_priority": {"low": 0, "medium": 2, "high": 1, "critical": 0},
  "device_faults": [
    {"signature": "设备签名", "alert_count": 3, "unresolved_alert_count": 1, "work_order_count": 3}
  ],
  "mttr_minutes": 27.5, "mttr_sample_size": 2,
  "mean_response_minutes": 7.5, "mean_response_sample_size": 2,
  "repair_records_by_kind": {"note": 0, "diagnosis": 0, "repair": 0, "part_replacement": 1},
  "parts_usage": [{"name": "轴承 6205", "unit": "件", "quantity": 2, "occurrences": 1}],
  "definitions": {"mttr_minutes": "...", "mean_response_minutes": "..."}
}
```

- `mttr_minutes`：`completed_at - created_at` 的均值（分钟，1 位小数），样板为 `completed` 或 `closed` 的工单（内部用 `completed_at`；`cancelled` 排除；退回重办后重新完成用新的 `completed_at`）。`mttr_sample_size` 为样本数；无样本为 `null`/0。
- `mean_response_minutes`：`accepted_at - created_at` 的均值，样板为非取消且已受理的工单。
- `device_faults` 聚合告警/工单数（含已解决/忽略/取消），按 `work_order_count`、`alert_count` 降序、签名升序返回。
- `parts_usage` 按 `(name, unit)` 聚合登记用量与出现次数，不涉及库存/成本。全部为全量累计统计，不支持时间窗过滤（留给更高层报表）。

## 8. 方法速查

未特别标注的参数均为 keyword-only 的调用方式以代码签名为准；所有 `actor` 均按第 4 节校验。

| 方法 | 所需权限 | 说明/关键参数 |
|---|---|---|
| `get_policy()` | 无（只读配置） | 返回 `MaintenancePolicy.to_dict()`（健康/告警/SLA 默认值与开关） |
| `get_current_state(actor)` | `state.read` | 主读模型：模型 + 健康 + 活跃告警/工单（见第 6 节） |
| `get_device_state(actor, signature)` | `state.read` | 单设备条目；找不到/维修人员请求纯训练中模型 → `DeviceNotFoundError` |
| `ingest_acquisition_event(event)` | 系统内部 | 摄入公开 `SampleEvent`；见第 5 节 |
| `record_prediction(*, signature, is_anomaly, anomaly_score, threshold, model_version, artifact_id, contamination, occurred_at=None, event_key=None, stream_id=None, input_kind=None, provenance=None, source_label=None)` | 系统内部 | 直接摄入一条模型原始预测；可直接用于自定义采集管线 |
| `sync_from_acquisition(source, *, limit=200)` | 系统内部 | 从公开 history 源幂等同步；`limit` 1..1000 |
| `register_technician(actor, *, employee_id, name, department=None, skills=(), on_duty=True, max_open_work_orders=5)` | `technicians.manage` | 新工号重复 → `TechnicianExistsError` |
| `update_technician(actor, employee_id, *, name=…, department=…, skills=…, on_duty=…, active=…, max_open_work_orders=…)` | `technicians.manage` | 只更新显式传入的字段；`department=None` 清空部门；停用受限见 4.2 |
| `list_technicians(actor)` | `technicians.read` | `{technicians,total}` |
| `list_alerts(actor, *, status=None, grade=None, signature=None, responsible=None, active_only=False, limit=100)` | `alerts.read` | `limit` 1..500；非法枚举/limit → `InvalidRequestError` |
| `get_alert(actor, alert_id)` | `alerts.read` | 未知 → `AlertNotFoundError` |
| `acknowledge_alert(actor, alert_id, *, note=None)` | `alerts.acknowledge` | `open→acknowledged`；已确认重复调用幂等；其余状态 `InvalidStateTransitionError` |
| `assign_alert(actor, alert_id, employee_id)` | `alerts.assign` | 仅 `open/acknowledged`；目标须启用维修人员（允许非当班）；同人幂等 |
| `resolve_alert(actor, alert_id, *, note=None)` | `alerts.resolve` | 仅 `open/acknowledged`；`converted` 必须走工单关闭 |
| `dismiss_alert(actor, alert_id, *, reason)` | `alerts.dismiss` | 仅 `open/acknowledged`；`reason` 必填；之后新异常新建告警 |
| `create_work_order_from_alert(actor, alert_id, *, title=None, description=None, priority=None, assignee_employee_id=None, due_at=None)` | `work_orders.create` | 活跃关联工单存在 → 幂等返回同一详情；`priority` 默认继承告警等级；`due_at` 默认按 SLA |
| `create_work_order(actor, *, signature, title, description=None, priority="medium", assignee_employee_id=None, due_at=None)` | `work_orders.create` | 手工建单（`source=manual`）；`signature` 不要求在模型清单中；有责任人则直接 `assigned`，否则 `open` |
| `list_work_orders(actor, *, status=None, signature=None, assignee=None, priority=None, active_only=False, limit=100)` | `work_orders.read` | 返回摘要列表；`active_only` 为未到终态（含 `completed`） |
| `get_work_order(actor, work_order_id)` | `work_orders.read` | 返回详情（含维修记录与历史） |
| `assign_work_order(actor, work_order_id, employee_id)` | `work_orders.assign` | `open/assigned/in_progress` 可派工/改派；目标启用；`in_progress` 改派后回 `assigned` 并清 `accepted_at` |
| `claim_work_order(actor, work_order_id)` | `work_orders.claim` | 仅维修人员且为启用名册成员；仅无责任人 `open → assigned` |
| `accept_work_order(actor, work_order_id)` | `work_orders.accept` | 仅责任人；`assigned → in_progress`；同人重复幂等 |
| `add_repair_record(actor, work_order_id, *, content, kind="note", parts=None)` | `work_orders.record` | 内容 1–2000 字符；`parts` 最多 50 项；`part_replacement` 至少一个备件；仅登记，不改状态 |
| `complete_work_order(actor, work_order_id, *, resolution_summary)` | `work_orders.complete` | 仅责任人；`in_progress → completed`；摘要 1–2000 字符 |
| `reopen_work_order(actor, work_order_id, *, reason)` | `work_orders.reopen` | 仅 `completed → in_progress`（退回重办）；`reopen_count+1`、清 `completed_at`；`reason` 必填 |
| `verify_work_order(actor, work_order_id, *, note=None)` | `work_orders.verify` | 仅 `completed → closed`；来源告警若为 `converted` 且指向本单 → `resolved` |
| `cancel_work_order(actor, work_order_id, *, reason)` | `work_orders.cancel` | 非终态可取消；来源告警若为 `converted` 且指向本单 → 回到 `open` 并清空 `work_order_id` |
| `list_notifications(actor, *, unread_only=False, limit=50)` | `notifications.read` | 按受众过滤；见 7.5 |
| `mark_notification_read(actor, notification_id)` | `notifications.read` | 只能标记自己可见通知；不可见按不存在处理 |
| `mark_all_notifications_read(actor)` | `notifications.read` | 标记当前 actor 可见的全部未读 |
| `get_statistics(actor)` | `statistics.read` | 见 7.6 |

`actor`、`signature` 等传空/null/类型错误时抛 `InvalidRequestError`/`InvalidActorError`；在 `_mutate` 事务内失败（如找不到对象、非法状态、归属不符）不会落盘任何部分变更，内存/文件保持一致。

## 9. 错误码与 HTTP 映射

`WorkOrderError.to_dict()` → `{"code": 稳定字符串, "message": 人类可读信息}`（可选 `details`）。业务异常都继承 `WorkOrderError`；编程错误（如非法 `MaintenancePolicy` 配置）在构造期也以 `InvalidRequestError` 暴露。

| 错误类 | `code` | 建议 HTTP | 触发场景 |
|---|---|---:|---|
| `InvalidRequestError` | `invalid_request` | 400 | 参数、数值、枚举、时间、字符串、工单状态筛选非法 |
| `InvalidActorError` | `invalid_actor` | 400（或 401，如果网关尚未认证） | actor 缺字段/格式/未知角色 |
| `PermissionDeniedError` | `permission_denied` | 403 | 角色缺权限；非责任人受理/完成/写记录 |
| `AlertNotFoundError` | `alert_not_found` | 404 | 告警不存在 |
| `WorkOrderNotFoundError` | `work_order_not_found` | 404 | 工单不存在 |
| `TechnicianNotFoundError` | `technician_not_found` | 404 | 名册中无该工号 |
| `NotificationNotFoundError` | `notification_not_found` | 404 | 通知不存在或当前 actor 不可见 |
| `DeviceNotFoundError` | `device_not_found` | 404 | 状态中无该签名（或维修人员无权见该训练中设备） |
| `InvalidStateTransitionError` | `invalid_state_transition` | 409 | 状态机不允许的动作（如对 converted 告警确认、对 closed 工单验收） |
| `TechnicianExistsError` | `technician_exists` | 409 | 重复登记工号 |
| `TechnicianUnavailableError` | `technician_unavailable` | 409 | 目标人员已停用或仍有活跃负载时尝试停用 |
| `ConflictError` 基类 | `conflict` | 409 | 其他状态冲突（当前仅上述子类使用） |
| `ModelStateUnavailableError` | `model_state_unavailable` | 503 | 未配置 `model_source`；模型宿主不可达/关闭；快照重复/字段不合法 |
| `AcquisitionSourceError` | `acquisition_source_unavailable` | 503 | 数据获取 history 传输/宿主失败或返回非事件列表/`ok=false` |
| `StorageError` | `storage_error` | 500 | 磁盘读写/原子落盘失败 |
| `CorruptStoreError` | `corrupt_store` | 500 | `store.json` 非 JSON / schema 不支持 / 结构损坏 |
| `WorkOrderError` 基类 | `work_order_error` | 500 | 未细分错误 |

`error.to_dict()` 可直接映射为前端既有 `{"ok":false,"error":{"code":...,"message":...}}` 形式；模型层/数据获取层/前端的错误不在此表内的按各自契约处理。模块不吞异常、不把失败事件当作正常预测；调用方应保留原始 `message` 供 UI 展示与排障（不要 `eval`/作为 HTML 注入）。

## 10. 建议的前端 HTTP 路由（后续由前端实现，本模块未创建）

以下仅作约定，鉴权/CSRF/审计/请求体上限/错误包装由前端网关完成；所有路径都应以当前会话的 `to_actor()` 作为 `actor`，不能信任客户端传入的角色。

| 建议方法与路径 | 调用 | 模块权限 |
|---|---|---|
| `GET /api/work-orders/state` | `get_current_state(actor)` | `state.read` |
| `GET /api/work-orders/devices/{signature}` | `get_device_state(actor, signature)` | `state.read` |
| `GET /api/work-orders/policy` | `get_policy()` | 只读配置（可所有登录角色） |
| `GET /api/work-orders/technicians` | `list_technicians(actor)` | `technicians.read` |
| `POST /api/work-orders/technicians` | `register_technician` | `technicians.manage` |
| `PATCH /api/work-orders/technicians/{employee_id}` | `update_technician` | `technicians.manage` |
| `GET /api/work-orders/alerts?...` | `list_alerts(actor, **query)` | `alerts.read` |
| `POST /api/work-orders/alerts/{id}/ack` | `acknowledge_alert(actor, id, note=body.note)` | `alerts.acknowledge` |
| `POST /api/work-orders/alerts/{id}/assign` | `assign_alert(actor, id, body.employee_id)` | `alerts.assign` |
| `POST /api/work-orders/alerts/{id}/resolve` | `resolve_alert(actor, id, note=body.note)` | `alerts.resolve` |
| `POST /api/work-orders/alerts/{id}/dismiss` | `dismiss_alert(actor, id, reason=body.reason)` | `alerts.dismiss` |
| `POST /api/work-orders/alerts/{id}/convert` | `create_work_order_from_alert(actor, id, **body)` | `work_orders.create` |
| `GET /api/work-orders?status=&signature=&assignee=&priority=&active_only=&limit=` | `list_work_orders(actor, **query)` | `work_orders.read` |
| `POST /api/work-orders` | `create_work_order(actor, **body)` | `work_orders.create` |
| `GET /api/work-orders/{id}` | `get_work_order(actor, id)` | `work_orders.read` |
| `POST /api/work-orders/{id}/assign` | `assign_work_order(actor, id, body.employee_id)` | `work_orders.assign` |
| `POST /api/work-orders/{id}/claim` | `claim_work_order(actor, id)` | `work_orders.claim` |
| `POST /api/work-orders/{id}/accept` | `accept_work_order(actor, id)` | `work_orders.accept` |
| `POST /api/work-orders/{id}/records` | `add_repair_record(actor, id, **body)` | `work_orders.record` |
| `POST /api/work-orders/{id}/complete` | `complete_work_order(actor, id, resolution_summary=body.resolution_summary)` | `work_orders.complete` |
| `POST /api/work-orders/{id}/reopen` | `reopen_work_order(actor, id, reason=body.reason)` | `work_orders.reopen` |
| `POST /api/work-orders/{id}/verify` | `verify_work_order(actor, id, note=body.note)` | `work_orders.verify` |
| `POST /api/work-orders/{id}/cancel` | `cancel_work_order(actor, id, reason=body.reason)` | `work_orders.cancel` |
| `GET /api/work-orders/notifications?unread_only=&limit=` | `list_notifications(actor, **query)` | `notifications.read` |
| `POST /api/work-orders/notifications/{id}/read` | `mark_notification_read(actor, id)` | `notifications.read` |
| `POST /api/work-orders/notifications/read-all` | `mark_all_notifications_read(actor)` | `notifications.read` |
| `GET /api/work-orders/statistics` | `get_statistics(actor)` | `statistics.read` |

**接入提示**：

1. 前端网关在现有鉴权/CSRF 检查通过后构造 `actor`，再调用本模块；保持现有先权限检查再访问后端的做法。工单模块操作（尤其建单、派工、验收、忽略/解决告警、停用人员）应写入前端现有 `audit.jsonl`（本模块自身在对象 `history` 保留业务审计，但没有全局审计文件）。
2. 前端 `app.js` 导航与工单页面由前端后续添加；本组不预造页面、不伪造数据。
3. 建议在前端网关启动时实例化模块（`storage_dir = data_dir / "work_order"`），在后台轮询器里 `sync_from_acquisition`；模型状态端口与 acquisition history 端口均复用现有 `ServiceManager.call_host` 的私有宿主 RPC，不引入第二个模型/数据写者。
4. 维修人员账号由前端 `maintenance` 身份注册后，管理员需把对应工号登记到本模块名册（`register_technician`），否则该账号只能读取告警/工单，不能 claim/accept/complete。可用前端已有账号公开字段（`employee_id`,`name`,`department`）作为登记入参，但**不要直接读前端 `users.json`**。
5. 展示安全：所有字符串（标题、描述、维修记录、工号、设备签名等）返回时未做 HTML 转义；前端必须按现有 `escapeHtml`/`textContent` 规范渲染。
6. 不要从浏览器直接访问任何未鉴权端口；本模块无网络监听，接入后由前端网关统一暴露回环 HTTP。

## 11. 对接验收清单

在报“已接入”前，优先使用隔离临时目录（不要指向仓库内或生产目录）验证：

- [ ] `import work_order` 成功、`__version__ == "0.1.0"`，无第三方运行时依赖；
- [ ] 用 `ModelLayerStateSource(real_manager)` 与真实 `model_layer 0.1.1` 验证：训练中模型健康 `available=false`、`state=training`；转正后 `state=active` 且 `available=true`（尚无观测时 score null）；
- [ ] 训练事件/失败事件被忽略（`ignored_reason`），无告警/健康变化；`is_anomaly=false` 即使分数高于阈值也不产生告警；
- [ ] 正常预测与异常预测送入后：健康分出现且范围 0–100、告警按级别生成、重复异常累计 `occurrences` 且只升级不降级、重复事件键幂等；
- [ ] `create_work_order_from_alert` 一键转单且重复调用返回同一单；告警→工单→受理→记录(含备件)→完成→验收关闭→告警 resolved；取消工单后告警回 `open` 可再次转单；
- [ ] 维修人员与管理员权限按第 4 节被检查（前端先检查、模块再检查），非责任人/非授权角色请求被 403 类错误拒绝；
- [ ] 模型 `readapt`/`fallback` 后状态健康变 stale 且 `score=null`、`last_known_score` 保留旧分；收到新版本预测后窗口从 1 条开始且 `available=true`；
- [ ] 模型宿主关闭时 `get_current_state` 抛 `ModelStateUnavailableError`（503 类），告警/工单列表服务仍可用；
- [ ] 重启（重新构造 `WorkOrderSystem` 同目录）后告警、工单、维修记录、通知已读、名册、去重键与当前健康状态保留；损坏 JSON 抛 `CorruptStoreError` 不被覆盖；
- [ ] 维修人员状态视图中不返回纯训练中模型；管理员可见；
- [ ] 运行时 `storage_dir` 在仓库外、单写者；未修改其他小组资产；测试 `24 tests passed`（或前端接入后的新增集成测试另行统计）。

## 12. 变更请求模板

如果现有契约不满足后续前端/模型/数据需求，请在自己的组目录记录并反馈，不要直接改本组资产：

```text
请求方小组：
场景（角色/设备/页面/调用频率）：
需要的接口、字段或行为调整：
当前阻塞与已尝试的 workaround：
输入/输出样例（不含敏感数据）：
对已有调用方/存储文件/版本的影响：
希望日期：
```

## 13. 公开符号与验证

顶层 `work_order.__all__` 导出服务、枚举、策略、适配器、权限函数、异常与标签；`__version__ == "0.1.0"`。最常用的稳定入口：

- 服务：`work_order.WorkOrderSystem`、`work_order.default_storage_dir`
- 模型状态：`work_order.ModelStateSource`、`work_order.ModelLayerStateSource`、`work_order.normalize_model_state`
- 策略：`work_order.MaintenancePolicy`、`HealthPolicy`、`AlertPolicy`、`SlaPolicy`、`DEFAULT_POLICY`、`excess_ratio`、`observation_severity`、`grade_observation`、`compute_health_score`、`health_band_for`
- 权限：`permissions_for_role`、`role_has_permission`、`ROLE_PERMISSIONS`
- 值对象/枚举：`Actor`、`AlertGrade`、`AlertStatus`、`WorkOrderPriority`、`WorkOrderStatus`、`HealthBand`、`RepairRecordKind` 及标签映射
- 异常：`WorkOrderError` 及 [errors.py](../src/work_order/errors.py) 中所有子类

验证命令（工作目录 `E:\sub_101\groups\work_order`）：

```powershell
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

2026-12-28：24 tests passed（策略 7、服务 16、真实模型/数据获取集成 1）。
