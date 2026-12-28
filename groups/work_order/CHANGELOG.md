# 版本记录

## 0.1.0 — 2026-12-28

首个可交付版本：按《维修与工单模块设计要求.txt》完成工单与维修模块的设计、实现、测试与对接文档；本组仅写入 `groups/work_order/**`。

### 新增

- `WorkOrderSystem` 可嵌入服务：模型状态整理（`ModelStateSource` / `ModelLayerStateSource` 只读公开 `ModelManager.list_models()`）、预测事件摄入、健康度、告警分级、告警→工单、维修记录/备件、维修人员名册、站内通知、统计与持久化。
- 健康度算法（`HealthPolicy`，版本 `health-v1` 语义）：最近 20 条预测观测、`decay=0.6` 指数衰减、`severity_floor=0.2`、`severity_half_point=0.25`、`scale_floor=0.05`；输出 0–100 分与 `healthy/watch/degraded/critical` 分档；模型版本变化时重置健康窗口并在当前状态中标记旧分 `stale`、`last_known_score`。
- 告警分级（`AlertPolicy`）：相对阈值超额比的半开区间 `low [0,0.05)` / `medium [0.05,0.15)` / `high [0.15,0.30)` / `critical [0.30,∞)`；仅模型判异（`is_anomaly=True`）参与，不把 `anomaly_score` 当概率、不重算模型判定。
- 告警生命周期：每设备至多一个活跃告警；重复异常累计 `occurrences`、保留最高等级与历史、升级通知；`open → acknowledged → converted → resolved` 及 `resolved/dismissed` 人工关闭；取消关联工单自动回到 `open`，验收关闭自动 `resolved`。
- 工单生命周期：`open → assigned → in_progress → completed → closed`（含 `cancelled`）；维修人员 claim/accept/record/complete，管理员 create/assign/verify/reopen/cancel；告警一键转工单幂等；历史、权限、归属（仅责任人）与非法流转保护；按 `SlaPolicy` 计算截止时间与逾期。
- 检修记录：`note` / `diagnosis` / `repair` / `part_replacement` 四类，支持备件 `name/quantity/unit` 明细；`part_replacement` 必须有备件；追加后不可改删。
- 维修人员名册：`employee_id/name/department/skills/on_duty/active/max_open_work_orders`，按负载/值班/容量自动分派告警（并列按工号）；有活跃负载时禁止停用；`available_for_assignment`、负载统计。
- 站内通知：告警创建/升级/分派、工单创建/分派/待验收/退回/关闭/取消等；按维修人员工号或管理员受众过滤，独立已读标记与批量已读；受限于本机轮询，不含外部推送。
- 输入适配：`ingest_acquisition_event` 接受公开 `SampleEvent` 对象/字典；`sync_from_acquisition` 兼容 `AcquisitionEngine.history()`（list）与 `ControlClient.history()`（`{"ok":true,"events":[...]}`）；`record_prediction` 支持自定义预测管线；训练/失败事件忽略且无副作用；按事件键与持久化去重历史幂等。
- 持久化：`<storage_dir>/store.json`（`schema_version=1`），进程内 `RLock`、深拷贝候选状态 + 原子临时文件 `fsync` + `os.replace`；失败不污染内存；损坏/不支持版本明确抛 `CorruptStoreError`；重启恢复全部业务数据与去重键。
- 权限：三种前端角色代码与模块权限矩阵（`permissions_for_role`），方法级再校验；`Actor` 四字段与前端 `to_actor()` 对齐；维修人员状态视图过滤纯训练中模型。
- 统计：告警/工单按等级/状态/优先级计数、设备故障频次、MTTR（completed/closed 的 `completed_at - created_at` 均值）、平均响应时长（`accepted_at - created_at`）、维修记录类型分布、备件用量。
- 文档与资产：`README.md`、`OWNERS.md`、`CHANGELOG.md`、`docs/INTEGRATION.md`（含 DTO、错误码、建议 HTTP 路由、验收清单）、`docs/SELF_AUDIT.md`、`ASSET_MANIFEST.json`、`pyproject.toml`、`.gitignore`、`py.typed`。

### 修复/设计调整（开发期间）

- 摄入结果补充 `event_key` 基键参数，修正多预测/单预测批次在 `_ingest_into` 中的键回传。
- `update_technician(active=False)` 迁移到按负载字典结构判断，避免错误的整数比较。
- 明确并实现“健康度不跨模型版本混合”：新 `model_version` 的首条预测重置该设备健康窗口；旧版本分数仅在 `last_known_score` 中供诊断。
- 修正测试预期：非责任人完成工单应先得到权限拒绝（而非状态冲突）；直接 `record_prediction` 未提供的来源元数据为 `null`；全量告警统计/筛选包含已忽略与已解决告警；已取消工单完成应得到状态冲突。

### 验证

- 24 个 unittest 全部通过（约 5.7 s）：`tests/test_policy.py` 7 项、`tests/test_service.py` 16 项、`tests/test_integration.py` 1 项真实 `model_layer 0.1.1` + `data_acquisition 0.1.0` 联动（Python 3.12.2、scikit-learn 1.9.1、numpy 2.5.5）。
- 未修改 `groups/model_layer/**`、`groups/data_acquisition/**`、`groups/frontend/**`、根目录任何文件；运行时数据仅在临时目录产生；详见 `docs/SELF_AUDIT.md`。
