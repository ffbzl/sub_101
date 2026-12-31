# 数据获取模块对接说明

> 读者：用户操作前端/上层后端、模型管理/训练系统、其他集成方。  
> 公开 API 版本：`0.1.0`（为兼容前端 0.2.0 / 工单 0.1.0 的精确版本断言保持不变）；数据集目录修订：`2026-12-28`；初次核对：2026-12-25。
> 本模块只提供**数据获取**接口；模型训练/转正权限、用户鉴权、告警等不属于本模块。

## 1. 可对接的公开表面

1. **Python 嵌入接口**：`DatasetCatalog`、`AcquisitionEngine`、`ModelLayerPort`、`PreparedProfile`、`SampleEvent` 等（从 `data_acquisition` 顶层导入）。
2. **回环控制客户端**：`data_acquisition.ControlClient`；启动/停止后台服务的 `launch_background` / `stop_background`。
3. **回环 JSON 控制面**：由 `python -m data_acquisition.service` / `debug_tool start` 提供；只绑定 `127.0.0.1`（或 `localhost`），**无生产鉴权**。
4. **调试 CLI**：`python -m data_acquisition.debug_tool`，详见 [DEBUG_TOOL.md](DEBUG_TOOL.md)。

只依赖这些公开入口；不要读写 `AcquisitionEngine`/`DatasetCatalog` 的下划线成员，也不要直接把第三方数据快照当原始波形使用。

## 2. 两种部署模式与模型层边界

### 2.1 嵌入宿主进程（推荐给模型管理/训练系统）

`model_layer 0.3.0` 只提供进程内 `ModelManager`，没有独立服务/跨进程传输接口。所以当上层已有一个唯一存活的 `ModelManager` 时，由该进程组合：

```python
from pathlib import Path
from model_layer import ModelManager, ModelConfig
from data_acquisition import AcquisitionEngine, DatasetCatalog, ModelLayerPort

manager = ModelManager(Path(r"D:\lab_monitor_data\model_store"), config=ModelConfig())
port = ModelLayerPort(manager)  # 仅转发公开 process；close() 会调用 manager.close()
engine = AcquisitionEngine(
    DatasetCatalog(),
    port,
    interval_seconds=2.0,
    seed=42,
    max_history=200,
)

event = engine.start_device("lab_batch_distillation")
# 宿主调度器周期性调用 engine.tick()；例如每 0.05s 检查一次。
events = engine.tick()
```

- 传入的 `ModelManager` 仍由宿主拥有：宿主可继续调用其公开的 `promote/readapt/fallback/list_models` 等。`ModelLayerPort.close()` 只是调用公开 `close()`；如果宿主还要继续使用该 manager，勿让数据获取层替宿主关闭它。
- 同一进程、同一 `storage_dir` 只允许一个存活的 `ModelManager`，数据获取模块不会偷偷新建第二个。
- **嵌入模式不会自动创建计时线程**：`AcquisitionEngine.tick()` 是纯调度步骤，由宿主线程/事件循环的线程池定期调用；`start_device` 和 `inject_anomaly` 是同步立即调用。
- 需要回环控制面可由宿主构造 `data_acquisition.service.create_control_server(engine, host="127.0.0.1", port=0, enable_dev_controls=False, stop_event=event)`，自行在后台线程 `serve_forever()`、结束后 `shutdown()/server_close()`。它**不**自动启动 `tick` 线程，也不接管 manager 生命周期；嵌入式默认应关闭 `dev/promote`（`enable_dev_controls=False`）。

### 2.2 独立后台调试服务

`debug_tool start` / `python -m data_acquisition.service` 启动一个脱离终端的独立进程：

- 它通过 `ModelLayerPort.open(storage_dir)` 惰性导入并实例化公开 `ModelManager`（找不到可导入的 `model_layer` 抛 `ModelLayerUnavailableError`）；这正是“模型模块没有独立进程时尝试唤起”的实现——模型层没有独立 IPC，唤起的是它公开的进程内 manager。
- 进程内有后台 ticker 线程，按 `interval_seconds` 对每条流送入正常样本；HTTP 控制面只处理控制命令。
- 它成为该 `storage_dir` 的唯一数据写入者。**不要再从其他进程直接写同一个 `model_store`**；模型层 0.3.0 无跨进程文件锁。需要模型管理视图/转正与数据获取共用 manager 时，采用 2.1 的嵌入方式。
- 独立服务提供 `POST /dev/promote`（默认 `enable_dev_controls=True`，可用 `--no-dev-controls` 关掉）仅用于开发验收：跳过权限、直接调用模型层公开 `promote()`。它不是生产转正 API；生产授权由模型管理/上层实现。

## 3. 数据输入契约

### 3.1 设备签名 `signature`

- 必须是非空字符串（UTF-8）。`start_device(profile_id, signature=None)` 省略时使用 profile 的默认签名；自定义签名原样传给模型层，不折叠大小写或空格。
- 同一 engine 内，一个签名只允许一个活动流；一个 `stream_id` 只对应一条流。要开始另一台类型/型号设备，给新的 `signature`（及相应 `profile_id`）；同一设备类型的多台物理设备应遵守设备台账口径共享同一模型签名，由上层决定是否只保留一条输入流。
- 新签名第一次 `process` 会让模型层创建 `training` 模型；数据获取模块不会调用 `promote`（除了明确标注仅开发的端点/方法）。

### 3.2 每次发送的形状

```python
X = np.asarray([sample.features], dtype=np.float64)  # shape (1, d), 全部有限
model_layer.ModelManager.process(signature, X)
```

- `d` 由 profile 固定（精馏 72 / SKAB 32 / 液压 136 / 两台超低温冰箱各 64），同一签名始终同维；不会传 ragged、NaN、inf、bool、字符串或标签。
- 模型层返回的 `TrainingAccepted` / `PredictionBatch`（`to_dict()` 结果）原样写入 `SampleEvent.outcome`；不会在数据获取层改写 `is_anomaly`、重算阈值或输出健康度/告警。训练期 `outcome_kind="training"`，激活后 `outcome_kind="prediction"`。
- 窗口、归一化与标签池的精确口径见 [README 第 3 节](../README.md#3-数据流与粗--精加工)。模型层不接收时间戳、run id、label 或原始日志。

### 3.3 模型层异常

`ModelManager.process` 抛出的任何 `Exception` 都被记成一个失败事件，不让定时线程死掉，也不伪装成功：

```json
{
  "event_id": 12,
  "ok": false,
  "outcome_kind": "error",
  "outcome": null,
  "error": "InvalidFeatureError: ..."
}
```

`status.counters.model_errors` 与流上的 `model_errors` 增加；下一次定时 tick 仍会继续尝试。调用方应检查事件的 `ok`/`error` 并告警/排查；不要把它当作“正常/阴性”。模型层 `ModelManagerClosedError` 等生命周期错误需要上层修复环境；数据获取层不会绕过模型层状态校验。

### 3.4 正常流与异常注入语义

| 操作 | 选样/时序 | 事件 `input_kind` / `provenance` |
|---|---|---|
| `start_device(profile_id)` | 立即送入 1 条基线池正常样本，置为当前目标流；下一次自动输入在 `interval` 后 | `normal` / `normal_pool` |
| 自动 `tick()` | 每个到期的流最多送 1 条；间隔按单调时钟；lag 后不会补发一串爆发 | `normal` / `normal_pool` |
| `inject_anomaly(...)` | **立即**送 1 条，不等定时器、不重置 `next_due`；数据集有标注时从源标注异常窗中选 1 条 | `anomaly` / `source_anomaly`、`source_label=1` |
| 同上，数据集无标注（无源异常窗） | 由 `generate_random_anomaly`（独立脚本 `scripts/generate_random_anomaly.py` 同一实现）随机生成 1 份异常数据 | `anomaly` / `random_generated_anomaly`、`source_label=null` |
| `set_interval(seconds)` | 修改所有流的下次到期时间为“现在 + 新间隔”，保留现有流和模型状态 | 不产生事件 |
| `pause()` / `resume()` | 暂停/恢复自动 tick；显式 `start_device` 仍会立刻送首条、`inject_anomaly` 仍立即送；`resume` 将各流下次到期设为“现在 + 间隔” | 不产生事件 |

`inject_anomaly` 每次只送**一条**“异常输入候选”：模型仍可能判 `is_anomaly=False`，training 阶段仍只返回 `TrainingAccepted`；网关/前端不围绕判异结果自动重试。事件 `provenance` 和 `source_label` 让上层区分源异常标签（`source_label=1`、`provenance=source_anomaly`）和随机生成的异常数据（`source_label=null`、`provenance=random_generated_anomaly`）。若 profile 有标注但不存在完整异常窗，`inject_anomaly` 抛 `SamplingPoolEmptyError`，不会伪造异常。`PreparedProfile.has_annotations` 表示数据集是否带已知 `0/1` 标注；无标注 profile 可另用脚本 `scripts/generate_random_anomaly.py` 单独生成 JSON 样本（支持 `--seed`、`--sigma`、`--output`）。

## 4. Python API 速查

### 4.1 `AcquisitionEngine`

```python
AcquisitionEngine(
    catalog: DatasetCatalog,
    model_port,                      # 任意实现 process(signature, features) 的对象
    *,
    interval_seconds: float = 2.0,   # [0.05, 86400]
    seed: int | None = 0,
    max_history: int = 200,
    synthetic_sigma: float = 8.0,
    clock=time.monotonic,
    wall_clock=utc_now,
)
```

| 方法 | 返回 | 说明 |
|---|---|---|
| `start_device(profile_id, *, signature=None, stream_id=None)` | `SampleEvent` | 立刻发送首条正常样本；重复 `stream_id`/`signature` 抛 `DuplicateStreamError`；未知 profile 抛 `UnknownProfileError` |
| `stop_device(stream_id)` | `dict` | 停止并移除流；若它是目标流，目标转为最后剩余流或 `None` |
| `tick(now=None)` | `list[SampleEvent]` | 发送所有到期流的至多各 1 条；暂停时返回空；可由宿主按任意小周期调用，内置服务用后台线程 |
| `inject_anomaly(*, stream_id=None, signature=None)` | `SampleEvent` | 立即送 1 条异常数据：有标注选 1 条已标注异常窗，无标注由随机生成器生成 1 条；都不传时用当前目标流；无流抛 `NoActiveStreamError` |
| `set_interval(seconds)` | `{"previous_interval_seconds", "interval_seconds"}` | 调整并重排下次到期；非法抛 `InvalidIntervalError` |
| `pause()` / `resume()` | `dict` | 自动输入暂停/恢复 |
| `status()` | `dict`（JSON 可序列化） | `interval_seconds`、`paused`、`target_stream_id`、`streams`、`counters`、`profiles`、`model_port`、历史用量 |
| `history(*, limit=20, after_event_id=None)` | `list[dict]` | 有界事件历史，按事件 id 递增；只含元数据/模型结果，不含原始特征矩阵 |
| `model_port` | 注入对象 | 属性，宿主可持有；不是复制品 |

`set_interval` 的合法范围常量：`MIN_INTERVAL_SECONDS=0.05`、`MAX_INTERVAL_SECONDS=86400.0`。`interval` 是**每条流两次正常输入之间的时间**；有 N 条活动流时每轮最多 N 次模型调用。`next_due_in_seconds` 仅用于展示，不是精确定时器契约。

### 4.2 `DatasetCatalog` / `DatasetCatalog.prepare`

```python
catalog = DatasetCatalog()              # 默认读取包内 datasets/manifest.json；可 DatasetCatalog(root=...)
profiles = catalog.list_profiles()      # tuple[DatasetProfile, ...]
profile = catalog.get("lab_batch_distillation")   # 未知 -> UnknownProfileError
prepared = catalog.prepare("lab_batch_distillation")
prepared.schema.feature_names             # 例: ('LS701.mean', 'LS701.std', ...)
prepared.schema.feature_dim               # 72
prepared.normal_samples[0].features       # tuple[float, ...]，定长
prepared.anomaly_samples                 # 可能为空元组（液压参考 profile）
prepared.has_annotations                 # 液压=False；有 0/1 标注的 profile=True
```

`DatasetProfile` 字段：`profile_id/signature/display_name/equipment_class/equipment_class_label/description/channels/sampling/source/runs/feature_config/provenance_summary`。`PreparedProfile.schema` 含 `center` / `scale`（只在基线窗口拟合）、`baseline_windows`、`anomaly_windows`、特征名等。`DatasetCatalog` 的 prepared 缓存是只读的；重复准备同 profile 应得到确定性相同结果。

> 2026-12-28 目录修订：`list_profiles()` 现在返回 5 项（4 个实验室设备 + 1 个泛机械设备），末尾新增 `lab_ult_freezer_806016` 与 `lab_ult_freezer_806269`（两台独立物理冰箱，签名 `实验室超低温冰箱-Revco-806016/806269`，16 通道→64 维，W30/S10）。新启动/重启的上层进程无需改代码即可遍历/选择；`profile.to_dict()` 的 `source.device_id` 可识别物理设备。前端网关 0.2.0 的 `_profiles_cache` 是进程内首次成功读取后常驻；已运行进程会保留变更前的旧 3 项，需重启前端进程（仅刷新页面不够）才读到 5 项；独立数据获取服务也要重启才重新加载清单。两台冰箱的异常池是**派生温升/越界**标签（非维修故障报告），其事件仍标 `provenance=source_anomaly`、`source_label=1`；语义与限制见 [DATASET_SOURCES.md](DATASET_SOURCES.md) 第 6 节。`data_acquisition.__version__` 保持 `0.1.0`，目录修订见 `manifest.json.catalog_revision`。

**前端只读提示**：前端 0.2.0 的 `/api/profiles` 返回全部 5 项并由卡片/下拉动态渲染；其 `datasets.js` 静态横幅与文档仍写“三份预保存配置”，属前端资产，需前端组更新（本组未改）。

### 4.3 `ModelLayerPort`

| 方法/属性 | 说明 |
|---|---|
| `ModelLayerPort(manager)` | 包装宿主提供的 `ModelManager`；只要求公开 `process` |
| `ModelLayerPort.open(storage_dir, *, config=None, model_src=None)` | 惰性导入/实例化 `model_layer.ModelManager`；默认定位同仓 `groups/model_layer/src`，也支持 `MODEL_LAYER_SRC`/`model_src`；导入失败抛 `ModelLayerUnavailableError` |
| `.manager` | 原始公开 `ModelManager`（供宿主的授权转正/管理调用；数据获取模块不封装/替代这些管理 API） |
| `process(signature, features)` | 仅调用 `ModelManager.process`，返回模型层原始结果 |
| `close()` | 调用公开 `ModelManager.close()` |
| `describe()` | 返回 `model_layer_version` 等描述 |
| `promote_for_debug(signature)` | **仅开发验收**：调用公开 `promote`，不做鉴权；不是生产接口 |

`ModelLayerPort.open` 不读取/修改模型层内部 registry 或 artifacts，不替换模型层的异常类型。

### 4.4 `ControlClient`

```python
from data_acquisition import ControlClient, client_from_state
client, state = client_from_state(state_dir)  # 读 service.json；不存在抛 ServiceUnavailableError
# 或 ControlClient("http://127.0.0.1:8765")——仅接受回环前缀
```

| 方法 | HTTP | 成功结果（均为 `dict`） |
|---|---|---|
| `health()` | `GET /health` | `ok/service/version/pid` |
| `status()` | `GET /status` | 同 `engine.status()` |
| `history(limit=20, after_event_id=None)` | `GET /history?limit=&after_event_id=` | `{"ok":true,"events":[...]}` |
| `set_interval(seconds)` | `POST /interval`，`{"seconds": ...}` | `{"ok":true,"previous_interval_seconds":..., "interval_seconds":...}` |
| `start_device(profile_id, signature=None, stream_id=None)` | `POST /devices` | `{"ok":true,"event": SampleEvent}` |
| `stop_device(stream_id)` | `POST /devices/stop` | `{"ok":true,"stopped_stream_id":..., "target_stream_id":...}` |
| `inject_anomaly(stream_id=None, signature=None)` | `POST /inject-anomaly` | `{"ok":true,"event": SampleEvent}` |
| `pause()` / `resume()` | `POST /pause` / `POST /resume` | `{"ok":true,"paused":...}` |
| `promote_for_debug(signature)` | `POST /dev/promote` | `{"ok":true,"debug_only":true,"activation":{...}}`，或 `RemoteCommandError` |
| `shutdown()` | `POST /shutdown` | `{"ok":true,"stopping":true,"pid":...}` |

`ControlClient` 仅允许 `http://127.0.0.1:<port>` / `http://localhost:<port>`；使用无代理 opener，超时/连接失败抛 `ServiceUnavailableError`；非 2xx 或 `ok != true` 抛 `RemoteCommandError(status_code=..., error_type=..., message=...)`，可用 `e.error_type` 做业务映射。

### 4.5 事件对象 `SampleEvent`

```json
{
  "event_id": 14,
  "occurred_at": "2026-12-25T03:47:27.338+00:00",
  "trigger": "immediate_anomaly",
  "stream_id": "stream-1",
  "signature": "实验室设备-间歇精馏装置-M202210",
  "profile_id": "lab_batch_distillation",
  "source_run": "op014_test_anormal_001",
  "window_start": 900,
  "window_end": 959,
  "window_timestamp": "12:30:42",
  "input_kind": "anomaly",
  "provenance": "source_anomaly",
  "source_label": 1,
  "outcome_kind": "prediction",
  "outcome": {
    "kind": "prediction",
    "signature": "实验室设备-间歇精馏装置-M202210",
    "model_version": 1,
    "artifact_id": "实验室设备-间歇精馏装置-M202210_v1",
    "threshold": 0.5817476385639471,
    "contamination": 0.05,
    "predictions": [{"is_anomaly": true, "anomaly_score": 0.615746}]
  },
  "ok": true,
  "error": null,
  "feature_dim": 72
}
```

（示例数值来自一次开发验收，随机种子/已喂样本不同会变化。）`trigger`：`start_device` / `scheduled` / `immediate_anomaly`。事件列表不包含原始特征向量，只含维数和来源窗口元数据。

## 5. JSON 控制面（回环调试）参考

成功响应总有 `"ok": true`；错误响应为：

```json
{"ok": false, "error": {"type": "InvalidIntervalError", "message": "..."}}
```

| HTTP 路由 | 请求 JSON | 备注 |
|---|---|---|
| `GET /health` | — | 进程存活探测 |
| `GET /status` | — | `interval_seconds`、`paused`、`streams`、`counters`、`profiles`、`model_port` 等 |
| `GET /history?limit=20&after_event_id=123` | — | `limit` 1..1000；`after_event_id` 可省略 |
| `GET /profiles` | — | `status.profiles` 的数组 |
| `POST /interval` | `{"seconds": 1.0}` | 0.05..86400；非法为 400 `InvalidIntervalError` |
| `POST /devices` | `{"profile_id":"...","signature":"可选","stream_id":"可选"}` | 立刻送首条；返回 `event` |
| `POST /devices/stop` | `{"stream_id":"..."}` | 未知流 400 `UnknownStreamError` |
| `POST /inject-anomaly` | `{}` 或 `{"stream_id":"..."}` 或 `{"signature":"..."}` | 立即送一份异常候选；返回 `event` |
| `POST /pause` / `POST /resume` | `{}` | 自动输入暂停/恢复 |
| `POST /dev/promote` | `{"signature":"..."}` | 仅 `enable_dev_controls=true`；400/404/409 等见响应 |
| `POST /shutdown` | `{}` | 停止服务；独立服务会清理状态/关闭模型端口 |

- 控制服务仅绑定回环；`create_control_server` 默认 `enable_dev_controls=False`，独立调试服务默认 `True`（`--no-dev-controls` 可关）。
- 400 用于参数/业务可预期错误（`DataAcquisitionError`、`ValueError`）；404 未知路由；409 是 `dev/promote` 的模型层业务错误；500 是未预期内部错误（日志含栈）。  
- 无生产鉴权、无限流和 CSRF 防护：只是开发工具。生产后端必须自己鉴权、审计并限制谁可调用控制操作。
- 不要把 HTTP 控制面当模型层管理 API；它不暴露 `readapt/fallback/list_training_models` 等。

## 6. 上层使用场景示例

### 6.1 用户前端/后端要“调整/展示 interval、开始新设备、立即异常”

后端启动/连接 `ControlClient` 后，把以下接口映射到自己的 HTTP/GraphQL API，并加角色权限/操作审计：

| 前端动作 | 后端调用 | 返回给前端的关键数据 |
|---|---|---|
| 展示输入间隔/是否暂停 | `client.status()` | `interval_seconds`, `paused`, `next_due_in_seconds` |
| 调整输入间隔 | `client.set_interval(seconds)` | `previous_interval_seconds`, `interval_seconds` |
| 选择设备类型并开始新设备数据 | 先查询可用 `profiles`，再 `client.start_device(profile_id, signature=...)` | `event.ok`, `event.outcome_kind`, `event.outcome`（training 累计数或 prediction 原始结果） |
| 立刻输入一份异常数据 | `client.inject_anomaly(stream_id=...)` | 同样的事件；`provenance/source_label` 标明来源 |
| 查看最近输入/结果 | `client.history(limit=..., after_event_id=...)` | 事件列表；判断 `ok`，训练中不要展示成正常预测 |
| 暂停/恢复/停止某流 | `pause()`/`resume()`/`stop_device(stream_id)` | 状态/停止结果 |

示例见 README 第 2 节 CLI 与第 4.3 节 `ControlClient`。**不要**把 `/dev/promote` 暴露给普通前端；转正由模型管理/管理员在上层授权后直接调用其拥有的模型层公开接口。

### 6.2 模型管理/训练系统

- 在自身进程持有唯一 `ModelManager`（或由进程编排保证只有一个写者），把同一个对象传给 `ModelLayerPort(manager)` 与 `AcquisitionEngine`。
- 数据获取层只会调用 `process`（除明确的开发用 `promote_for_debug`，宿主可选择不暴露）；模型管理的 `promote/readapt/fallback/list_models/list_artifacts` 等由该系统自身按权限/按钮/定时调用。
- 数据获取层不认定“训练充分”、不做异常期判断、不自动转正；事件中的 `TrainingAccepted.total_samples` 只是透传的累计样本数，供上层管理员参考。
- 如果模型管理选择让独立调试服务持有 manager，就必须承认该 manager 只在该服务进程内；要查看/管理它，使用嵌入模式或在模型组未来提供跨进程接口后做集成。**不要**在另一个进程直接对同一 `storage_dir` 再建 `ModelManager`。

### 6.3 宿主嵌入 + 回环控制面（可选）

```python
import threading
from data_acquisition import AcquisitionEngine, DatasetCatalog, ModelLayerPort
from data_acquisition.service import create_control_server

port = ModelLayerPort(manager)  # 宿主自己的 manager
engine = AcquisitionEngine(DatasetCatalog(), port, interval_seconds=2.0)
stop_watch = threading.Event()
server = create_control_server(
    engine, host="127.0.0.1", port=0, enable_dev_controls=False, stop_event=stop_watch
)
http_thread = threading.Thread(target=server.serve_forever, daemon=True)
http_thread.start()
# 宿主的 ticker 仍需自行调用 engine.tick()，例如在线程池中每 0.05s 一次。
# 结束时：server.shutdown(); server.server_close(); http_thread.join()
```

`create_control_server` 不会自动调用 `tick`，也不拥有/关闭传入的 manager；`stop_watch` 可用于宿主监听到 `/shutdown` 后停止自己的 ticker。

## 7. 并发、生命周期与运行目录

- **线程**：`AcquisitionEngine` 全部公开方法由可重入锁保护；HTTP 线程、ticker 线程、宿主线程共享同一 engine 时安全。模型层的单个 `ModelManager` 亦支持同进程多线程。不要在 UI 事件循环线程里做长阻塞模型调用；用后台线程/任务。
- **进程**：独立调试服务用状态目录下 `service.lock` 的文件锁保证一个状态目录只有一个写者。模型层无跨进程锁；不要重复开第二个数据获取服务或另一模型写者指向同一 `storage_dir`。
- **状态目录**（默认仓库外；`--state-dir` 可指定）包含：`service.json`（pid/url/port/启动时间/存储路径等）、`service.lock`、`acquisition.log`、`service_stdout.log`（后台启动日志）、`model_store/`（模型层公开创建；可用 `--storage-dir` 定向）。
- **正常停止**：独立服务用 `debug_tool stop` 或 `POST /shutdown`；嵌入宿主应由宿主协调 ticker 停止后再关闭 manager。`launch_background` 在新服务启动后即返回；测试/脚本用完必须调用 `stop_background`，否则后台进程会继续。
- **状态文件损坏/陈旧**：`read_service_state` 抛 `ServiceStateError`；`start` 发现无响应/不匹配的旧状态会尝试清理并启动。若端口已被其他进程占用，启动会失败并在 `service_stdout.log` 给出原因。
- **随机种子**：`seed` 只控制抽样/合成异常的随机序列，不是安全随机；仅用于可复现调试。

## 8. 错误类型与建议映射

| 异常（`data_acquisition.errors`） | 触发示例 | 建议上层处理 |
|---|---|---|
| `UnknownProfileError` | 无效 `profile_id` | 400；刷新可用 profiles |
| `InvalidIntervalError` | 非数值/越界/NaN/布尔 | 400；提示 0.05–86400 秒 |
| `InvalidDeviceSignatureError` | 空/空白/非字符串签名 | 400；签名原样使用 |
| `DuplicateStreamError` | 重复 `stream_id` 或签名已有流 | 409；先停止旧流或换签名 |
| `UnknownStreamError` / `NoActiveStreamError` | 未启动的设备/目标流已停止 | 409/400；提示先 start-device |
| `SamplingPoolEmptyError` | 数据集配置没有基线/所需池（打包数据不应出现） | 500/启动配置错误 |
| `DatasetFormatError` / `DatasetIntegrityError` | 粗表格式/哈希/值不符 | 启动/数据事故，不可静默忽略 |
| `ModelLayerUnavailableError` | 找不到或导入不了 model_layer | 503/环境修复；不要返回假预测 |
| `ServiceUnavailableError` | 控制服务不可达 | 503/提示先启动后台服务 |
| `RemoteCommandError` | 控制面返回非 2xx/错误体 | 查看 `.error_type`, `.status_code`，按上表映射 |
| 模型层 `ModelLayerError` 子类（如 `InvalidFeatureError`、`ModelManagerClosedError`） | 经 `engine.inject_anomaly` 捕获后落在事件 `error` 字段 | 检查事件 `ok=false`；模型层生命周期/输入问题交对应负责人 |

`RemoteCommandError` 继承 `DataAcquisitionError`；其他模型层异常不包装成数据获取异常（除了 engine 在事件中记录字符串）。日志记录事件 id、签名、profile、触发方式、结果种类、形状等元数据，不记录完整特征矩阵。

## 9. 对接验收清单

- [ ] 用隔离的临时/部署 `model_store` 和 `state_dir`（非仓库内）跑通。
- [ ] `start` 后 `health` 通过；`status` 的 `interval_seconds` 与启动参数一致；无流时不发模型调用。
- [ ] `interval` 调整成功后 `status` 反映新值；非法值返回结构化错误且不改变原间隔。
- [ ] `start-device --profile lab_batch_distillation` 立刻返回 `training`，累计数在后续定时 tick 增长；训练期没有预测字段。
- [ ] `inject-anomaly` 不受定时器约束且每次只送 1 条；有标签 profile 返回 `source_anomaly`（`source_label=1`），液压 profile 返回 `random_generated_anomaly` 且 `source_label=null`；运行 `scripts/generate_random_anomaly.py --seed N` 输出同口径 JSON，并对有标注 profile 默认拒绝生成。
- [ ] 经管理员流程（生产）或 `dev-promote`（仅开发验收）转正后，定时正常样本与立即异常都返回 `PredictionBatch` 字段（`model_version/artifact_id/threshold/contamination/predictions`），不修改 `is_anomaly`/阈值。
- [ ] 模型调用失败时事件 `ok=false`/`outcome_kind="error"`、`model_errors` 增长，后续仍可继续；不把它当正常。
- [ ] 前端/API 不暴露无鉴权的调试控制面或 `/dev/promote`；生产调用经后端鉴权/审计。
- [ ] 服务停止后 `service.json` 清理、端口不可达、模型 `storage_dir` 不被仓库污染；Windows 重开/重启后模型层恢复由模型组验证。
- [ ] 再分发粗快照时保留 `THIRD_PARTY_NOTICES.md` 与 `licenses/SKAB-GPL-3.0.txt`。
