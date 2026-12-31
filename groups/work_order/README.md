# 工单与维修模块（work_order）

> **资产归属**：工单与维修小组　|　**版本**：`0.1.0`　|　**验证日期**：2026-12-28  
> **唯一写入边界**：`groups/work_order/**`；模型层、数据获取层、前端与共享根目录资料全部只读。  
> **对接入口**：[接口契约 docs/INTEGRATION.md](docs/INTEGRATION.md) · [自审计 docs/SELF_AUDIT.md](docs/SELF_AUDIT.md) · [资产清单 ASSET_MANIFEST.json](ASSET_MANIFEST.json)

## 1. 定位

本资产实现《维修与工单模块设计要求.txt》中的**工单与维修模块**，并只做这一件事：

- 调用模型模块的公开查询，整理出**当前设备状态**（模型状态、版本、阈值、污染率）；
- 根据模型返回的原始 `is_anomaly` / `anomaly_score` / `threshold` 计算**健康度**与**告警分级**；
- 管理自动告警、告警确认/分派/忽略/解决，以及**告警一键转维修工单**；
- 管理维修工单的派工、受理、维修记录、备件更换、完成报工、验收关闭、退回重办与取消；
- 维护维修人员名册（技能、值班、容量）、站内通知与工单统计（故障频次、MTTR、响应时长、备件用量）；
- 为前端提供可直接嵌入的 Python 服务、JSON 安全 DTO、角色权限矩阵与建议路由映射。

**本模块不实现**：前端页面/HTTP 网关/登录与会话（前端小组职责）、模型训练/转正/再适应/回退（模型小组职责）、数据采集与特征加工（数据获取小组职责）、设备台账（尚无独立模块，见下）、外部短信/IM/邮件推送、完整维保计划/巡检排程、报表导出、备件库存与采购。

设备台账当前不是已有资产，因此本模块**以模型签名 `signature` 作为设备键**（`device_signature`）。一个签名对应一类共享模型的设备；不虚构具体物理设备的编号、所属实验室或责任人。后续若出现台账模块，可在其上层把签名细化为台账 ID 后再适配本模块；本模块所有记录都保留了 `device_signature` 作为追溯字段。

## 2. 设计边界与对接方式

```text
模型管理/训练系统（独立进程 model_host）
    公开 ModelManager.list_models() ── ModelLayerStateSource ─┐
                                                              ▼
数据获取模块（独立进程 acquisition_host）          ┌──────────────────────┐
  public history() / SampleEvent.to_dict() ──────► │  work_order          │
                                                  │  WorkOrderSystem     │
用户/前端（网关鉴权后传 Actor） ─────────────────► │  ├─ 健康度/告警分级  │
   HTTP 路由、Cookie、CSRF、页面由前端负责         │  ├─ 告警→工单生命周期│
                                                  │  ├─ 维修记录/备件     │
                                                  │  ├─ 维修人员名册      │
                                                   │  └─ 站内通知/统计     │
                                                   └──────────┬───────────┘
                                                              ▼
                                            原子 JSON：storage_dir/store.json（仓库外）
```

模块是**可嵌入的 Python 库**，不自带 HTTP 服务、不监听端口、不做鉴权。推荐由前端网关或未来的 `work_order_host` 作为**唯一写者**持有 `WorkOrderSystem` 实例：

1. 前端从自己的会话/身份存储得到 `Actor`（`id`、`name`、`employee_id`、`role`，与 `frontend.auth.User.to_actor()` 完全同形）；
2. 网关完成角色、会话、CSRF、请求体校验后，把参数传给 `WorkOrderSystem` 的公开方法；模块会再做一次角色权限和工单归属校验作为纵深防御；
3. 模型状态由 `ModelLayerStateSource(manager)` 或任意实现 `ModelStateSource.list_model_states()` 的 RPC 适配器提供（只读）；
4. 数据获取事件由宿主通过 `ingest_acquisition_event(event)` 或 `sync_from_acquisition(source)` 送入；模块不启动线程、不拉取定时器；
5. 返回的 dict 均为 JSON 可序列化（`NaN`/`Infinity` 会被拒绝），前端可直接转成 HTTP 响应。

更完整的契约、字段、错误码和建议 HTTP 路由见 [docs/INTEGRATION.md](docs/INTEGRATION.md)。

## 3. 快速开始

```python
from datetime import datetime, timezone
from pathlib import Path

from model_layer import ModelConfig, ModelManager
from work_order import ModelLayerStateSource, WorkOrderSystem

# 仅当本进程同时是模型层唯一写者时才直接持有 ModelManager；
# 前端现有的分进程架构应改用 RPC 版 ModelStateSource（见对接文档）。
manager = ModelManager(Path(r"D:\lab_data\model_store"), config=ModelConfig())
service = WorkOrderSystem(
    Path(r"D:\lab_data\work_order"),          # 运行时数据目录，仓库外
    model_source=ModelLayerStateSource(manager),
)

admin = {"id": "u1", "name": "实验室管理员甲", "employee_id": "ADM-001", "role": "lab_admin"}
tech = {"id": "u2", "name": "维修员乙", "employee_id": "MNT-001", "role": "maintenance"}

service.register_technician(admin, employee_id="MNT-001", name="维修员乙", skills=["离心机"])

# 1) 宿主把数据获取的 SampleEvent（dict 或公开对象）送入
service.ingest_acquisition_event(event)
# 或对公开 history 源做幂等轮询：
service.sync_from_acquisition(acquisition_engine, limit=200)

# 2) 前端读取整理后的当前状态（模型 + 健康度 + 告警 + 工单摘要）
state = service.get_current_state(admin)

# 3) 告警一键转工单；后续派工/受理/记录/完成/验收按权限调用
work_order = service.create_work_order_from_alert(admin, alert_id)
service.accept_work_order(tech, work_order["id"])
service.add_repair_record(
    tech,
    work_order["id"],
    content="更换主轴轴承并补充润滑脂。",
    kind="part_replacement",
    parts=[{"name": "轴承 6205", "quantity": 2, "unit": "件"}],
)
service.complete_work_order(tech, work_order["id"], resolution_summary="试运行正常")
service.verify_work_order(admin, work_order["id"], note="验收通过")
```

本包只依赖 Python 标准库（`>=3.11`）；`model_layer` 与 `data_acquisition` 是**可选对接依赖**，核心导入不要求它们存在。

```powershell
$env:PYTHONPATH = 'E:\sub_101\groups\work_order\src'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -c "import work_order; print(work_order.__version__)"
```

## 4. 健康度与告警分级

所有计算只使用模型原始输出，不把 `anomaly_score` 当概率、**不重算 `is_anomaly`**。`is_anomaly=True` 表示模型判异，即使分数低于阈值也按模型标签处理；`is_anomaly=False` 永不产生告警、健康负担为 0。

### 4.1 相对超额比

```text
scale = max(|threshold|, health.scale_floor)        # 默认 scale_floor = 0.05
ratio = max(0, (anomaly_score - threshold)) / scale
```

### 4.2 告警分级（`AlertPolicy` 默认值）

仅 `is_anomaly=True` 参与分级；分界为左闭右开（`<` 上界）：

| `ratio` | 等级 `grade` | 中文标签 |
|---|---|---|
| `[0, 0.05)` | `low` | 提示 |
| `[0.05, 0.15)` | `medium` | 一般 |
| `[0.15, 0.30)` | `high` | 严重 |
| `[0.30, +∞)` | `critical` | 紧急 |

风险提示：`anomaly_score` 是连续原始分数，跨模型不可直接横向比较；等级只表示**相对当前阈值**超出的比例。默认阈值可在构造 `MaintenancePolicy(alerts=AlertPolicy(...))` 时覆盖。

### 4.3 单条观测严重度

```text
severity = is_anomaly ? severity_floor + (1 - severity_floor) * ratio / (ratio + severity_half_point)
                       : 0
```

默认 `severity_floor=0.2`、`severity_half_point=0.25`，结果落在 `[0, 1]`；异常至少产生 `severity_floor` 的负担，随相对超额比饱和趋近 1。

### 4.4 健康度（`HealthPolicy` 默认值）

每台设备（签名）保留最近 `window_size=20` 条**预测**观测（训练接收、失败调用、重复事件不计入）。新观测权重 1，向前每条乘以 `decay=0.6`：

```text
burden = Σ(weight_i × severity_i) / Σ(weight_i)     # 越新权重越大
health_score = round(100 × (1 - burden), 1)         # 0.0 … 100.0
```

| 分数区间（默认） | `band` | 中文标签 |
|---|---|---|
| `>= 85` | `healthy` | 健康 |
| `[70, 85)` | `watch` | 需关注 |
| `[40, 70)` | `degraded` | 较差 |
| `< 40` | `critical` | 危急 |
| 无可用数据 | `unknown` | 未知 |

恢复与冷启动：正常预测的 severity 为 0，因此健康分会随新正常观测回升；只有少量历史时，单条异常对分数影响较大（窗口内历史越少，权重占比越高）。没有观测时分数为 `None`，**不会伪造 100 分**。

**版本隔离**：同一设备的观测若出现与窗口最新观察不同的 `model_version`（转正、再适应、回退或管理员删成果后的就近切换），窗口从该新版本的第一条观测重新开始，不把旧版本阈值下的严重度混入新版本健康分。窗口内每条观测独立记录了 `model_version`、`artifact_id`、`threshold`、`contamination` 便于追溯。

**当前可用性**：`get_current_state` 计算健康分后，还会对照实时模型状态：

- 模型为 `training`、`artifacts_missing` 或签名未登记 → `available=false`、`score=null`、`band=unknown`，`stale_reasons` 给出原因；
- 模型 active 但最新观测的 `model_version` 不等于当前 `active_version` → 同上，并在 `last_known_score` 保留旧分数供诊断；
- 只有最新观测版本与当前可用 active 版本一致时，`available=true` 才返回 `score`。

默认策略值、健康/告警/升级公式均在 `work_order.policy` 中集中定义并通过 `get_policy()` 返回给前端展示，前端不重复实现公式。

## 5. 告警与工单生命周期

### 5.1 告警

- 每台设备**最多一个活跃告警**（`open` / `acknowledged` / `converted`）。重复异常更新同一告警的 `occurrences`、`last_seen_at`、`latest_score`、`model_version` 等；等级取历史最高（`grade` 只升不降，`max_grade` 记录峰值）。升级时追加历史并通知责任人员；不会对每条异常重复推送。
- 新异常到来时：若有活跃告警则更新；若没有则新建 `AL-000001` 形式编号的告警。人工 `resolved`/`dismissed` 或工单验收导致的 `resolved` 之后，再来异常会生成**新告警**。
- 状态：`open`（待处理）→ `acknowledged`（已确认）→ `converted`（已转工单）→ `resolved`（已解决）；`open`/`acknowledged` 也可 `resolved` 或 `dismissed`（已忽略）。`converted` 只能由**关闭工单**解决，或在**取消/撤回工单**时回到 `open`。
- **自动分派责任人员**：默认 `auto_assign_alerts=true` 时，在“已启用且当班（on_duty）”的维修人员中选当前负载（未关闭工单 + 待处理/已确认告警）最低者，并列按工号升序；达到 `max_open_work_orders` 的不参与。无人可用则告警无责任人并通知管理员受众。管理员可 `assign_alert` 手动分派（允许指派已启用但非当班的人）。
- 站内通知写入 `notifications`，提供 `list_notifications` / `mark_notification_read` / `mark_all_notifications_read`。这是可轮询的站内发件箱，不代表外部短信/IM/邮件已发送。

### 5.2 维修工单

状态机：

```text
open ──claim (维修人员自领)──► assigned ──accept (责任人)──► in_progress
  │                              ▲                                │
  └──── assign (管理员) ─────────┘                                ├─ add_repair_record (责任人，仅 in_progress)
                                                                 ├─ complete (责任人) ──► completed
                                                                 │                          │
                                                                 │            verify (管理员) ▼
                                                                 │                          closed
                                                                 │            reopen (管理员) ──► in_progress（仅 completed 可退回）
                                                                 │
                                                                 └─ cancel (管理员，open/assigned/in_progress/completed)
```

- 工单可由告警一键转换（`create_work_order_from_alert`）或管理员手工创建（`create_work_order`，`source="manual"`）。
- 告警转工单是**幂等**的：活跃关联工单存在时重复调用返回同一张工单。告警默认继承为工单优先级（`low/medium/high/critical` 对应低/中/高/紧急），也可覆盖；`due_at` 按 `SlaPolicy` 从创建时刻计算（默认：低 4320 分钟、中 1440、高 480、紧急 120），也可显式传入。
- 默认责任人取告警责任人（若仍启用）；否则为 `open` 待派工。管理员 `assign_work_order` 可派工/改派（`open`/`assigned`/`in_progress`）；改派进行中工单会回到 `assigned` 并清空 `accepted_at`，等待新责任人受理。
- 只有被派工且已注册启用的维修人员可 `claim_work_order`（仅无责任人的 `open`）、`accept_work_order`（`assigned → in_progress`）、`complete_work_order`（`in_progress → completed`，必填处理摘要）。`add_repair_record` 对维修人员仅限本人且工单处于 `in_progress`；管理员可在非终态/待验收工单上追加记录。
- `verify_work_order` 仅管理员；`completed → closed`，同时把来源告警（若仍为 `converted` 且指向本单）标为 `resolved`。`reopen_work_order` 仅管理员且仅对 `completed` 退回 `in_progress`（清空 `completed_at`、`reopen_count += 1`）；`closed` 为终态，不可再改，需新建工单。`cancel_work_order` 对非终态有效，取消后来源告警回到 `open`，可再次转工单。
- 每次状态变化写入工单 `history`（时间、操作者快照、动作、新状态、备注）；维修记录写入 `repair_records`，记录类型 `note`（备注）/`diagnosis`（故障诊断）/`repair`（维修处理）/`part_replacement`（备件更换），可附 `parts`（`name`、`quantity`、`unit`）。`part_replacement` 至少一个备件；记录追加后不可修改/删除。
- 工单优先级在创建时确定；告警后续升级只更新告警本身（含关联告警展示），不会自动改工单优先级。

### 5.3 维修人员名册

维修人员**身份认证仍归前端**；本模块只维护维修业务档案，主键为工号 `employee_id`（与前端账号工号一致）：

- 字段：`employee_id`、`name`、`department`、`skills`、`on_duty`、`active`、`max_open_work_orders`、`created_at`、`updated_at`；DTO 额外返回实时 `active_work_order_count`、`active_alert_count`、`load`、`available_for_assignment`。
- 管理员可 `register_technician` / `update_technician`。有未关闭工单或待处理/已确认责任告警的维修人员不能停用（先改派/解决）；`active=False` 后不再自动分派、不可被派工/受理/完成，历史保留。前端注册的 `maintenance` 账号需要由管理员在前端流程中同步/登记到本名册（本模块不读取前端 `users.json`）。
- 维修人员使用模块动作前，`actor.role` 必须为 `maintenance`，且其 `employee_id` 必须已在名册中启用。

## 6. 角色与权限

角色代码与前端一致：`system_admin`（系统管理员）、`lab_admin`（实验室管理员）、`maintenance`（维修人员）。前端负责真正的认证/会话；本模块依据传入的 `Actor.role` 再做权限判定，完整矩阵见 [对接文档第 4 节](docs/INTEGRATION.md#4-角色权限与-actor-约定) 或代码 `permissions_for_role()`。摘要：

| 能力 | 系统管理员 | 实验室管理员 | 维修人员 |
|---|---:|---:|---:|
| 查看当前状态、告警、工单、名册、统计、通知 | ✓ | ✓ | ✓（状态不返回纯训练中模型） |
| 确认/分派/解决/忽略告警；告警转工单 | ✓ | ✓ | — |
| 手工建单、派工/改派、验收关闭、退回、取消 | ✓ | ✓ | — |
| 管理维修人员名册 | ✓ | ✓ | — |
| 自领未派工工单、受理、填写维修记录、完成报工 | — | —（可对非终态/待验收工单追加记录） | ✓（仅本人负责的工单） |
| 标记自己的站内通知已读 | ✓ | ✓ | ✓ |

\* 管理员可对非终态/待验收工单追加备注记录；不能代替维修人员受理或完成。

## 7. 运行时数据

- 默认目录：`%LOCALAPPDATA%\LabMonitorData\work_order`（Windows）；其他平台使用 `$XDG_STATE_HOME/LabMonitorData/work_order` 或 `~/.local/state/LabMonitorData/work_order`；可用环境变量 `LAB_MONITOR_WORK_ORDER_HOME` 覆盖。**推荐构造时显式传入 `storage_dir`**，由前端/宿主决定数据目录（例如 `data_dir / "work_order"`）。
- 唯一数据文件：`<storage_dir>/store.json`（`schema_version=1`），包含：计数器、维修人员、每设备最近预测窗口、已处理事件去重键（默认最近 1000 个）、告警、工单（含维修记录与历史）、站内通知。
- 原子写：同目录临时文件 + `fsync` + `os.replace`；写失败抛 `StorageError` 且不改内存状态。损坏/版本不符抛 `CorruptStoreError`，**不静默覆盖**。线程安全由进程内 `RLock` 保证；**没有跨进程文件锁**——同一 `storage_dir` 只允许一个写者进程，其他进程通过宿主 RPC 访问。
- 运行目录不提交到仓库；`store.json` 内不保存密码、会话、完整原始特征矩阵或 `SampleEvent` 全量字段（仅保存健康计算所需分数/阈值/版本和有限来源元数据）。

## 8. 目录结构

```text
groups/work_order/
├─ ASSET_MANIFEST.json
├─ OWNERS.md / README.md / CHANGELOG.md / .gitignore / pyproject.toml
├─ src/work_order/
│  ├─ __init__.py        # 顶层公开导出与版本
│  ├─ entities.py        # Actor、枚举、标签、活跃集合
│  ├─ errors.py          # 稳定错误码异常
│  ├─ validation.py      # 输入/时间戳校验
│  ├─ permissions.py     # 角色权限矩阵
│  ├─ policy.py          # 健康度/告警分级/SLA 公式与默认值
│  ├─ model_state.py     # 模型层公开状态只读适配
│  └─ service.py         # WorkOrderSystem：摄入、告警、工单、人员、通知、统计、状态
├─ tests/
│  ├─ test_policy.py     # 公式、边界、配置校验、权限矩阵（7）
│  ├─ test_service.py    # 摄入/告警/工单/人员/通知/持久化/并发/统计（16）
│  └─ test_integration.py# 真实 model_layer 0.3.0 + data_acquisition 0.1.0（1）
└─ docs/
   ├─ INTEGRATION.md     # 给前端/其他小组的契约、错误码、建议路由、验收清单
   └─ SELF_AUDIT.md      # 需求追踪、边界、验证证据、残留风险
```

## 9. 验证

工作目录 `E:\sub_101\groups\work_order`：

```powershell
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

2026-12-31 最近一次结果：**24 tests passed**（约 6.3 s；模型层升级 0.3.0 后复跑），其中真实模型层 + 数据获取层联动用例验证了训练事件忽略、转正后健康度可用、告警生成、一键转单、再适应重训后健康度失效与 v2 新基准恢复。环境：Python 3.12.2、scikit-learn 1.9.1、numpy 2.5.5、`model_layer` 0.3.0、`data_acquisition` 0.1.0。

## 10. 已知限制

- 本模块**没有**自己的 HTTP 服务、页面、登录鉴权或 CSRF；这些由前端小组在后续集成中实现（建议路由见对接文档）。未修改 `groups/frontend/**`、`groups/model_layer/**`、`groups/data_acquisition/**` 或根目录任何文件。
- “设备”以模型签名标识，未实现设备台账（单独编号、实验室、责任人等）。告警责任人员来自维修人员名册而不是设备责任人。
- “推送”仅为持久化站内通知（按工号/管理员受众可见、可标记已读）；未接入短信、邮件、企业 IM。前端可轮询 `list_notifications` 并在后续接入外部通道。
- 不实现巡检计划/周期性维保排程、备件库存/采购/成本核算、报表导出、值班排班；仅提供工单/检修记录、备件更换明细、故障频次、MTTR/响应时长与备件用量统计。
- 同一 `storage_dir` 无跨进程写锁；必须由单一写者进程持有服务。通知和告警历史不做自动归档/清理，长期运行需要运维备份/归档策略。
- 模型状态与数据获取事件需由宿主调用本模块的读取/同步方法；本模块不主动连接模型或数据获取进程、不调度定时任务。
- 健康/告警默认阈值是可解释的工程默认值，未基于真实故障标注做统计校准；它们不是概率，也不等同于检出率/误报率评估。

## 11. 变更与协调

发现模型层/数据获取层/前端需要新增公开接口时，不直接修改对方资产；在 [`docs/INTEGRATION.md`](docs/INTEGRATION.md) 的变更请求模板记录场景、期望接口、样例与兼容性影响，交由对应小组处理。共享导航 `ASSET_MANAGEMENT_FOR_LLM.md` 的资产登记表由项目协调方维护，本组不自改。
