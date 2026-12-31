# 开发阶段调试工具

入口：`python -m data_acquisition.debug_tool`（`python -m data_acquisition` 是同一入口）。它只调用本模块的 `AcquisitionEngine`/`ControlClient`，用于开发联调；**不是生产管理后台**，没有用户鉴权。

> 必须先设置 `PYTHONPATH`（或可编辑安装/构建安装）让 `data_acquisition` 可导入。例：
>
> ```powershell
> Set-Location 'E:\sub_101\groups\data_acquisition'
> $env:PYTHONPATH = 'E:\sub_101\groups\data_acquisition\src'
> $py = 'C:\Users\ffbzl\miniconda3\python.exe'
> $state = Join-Path $env:TEMP 'lab-monitor-da-demo'
> ```
>
> `--state-dir` / `--url` 是全局选项，必须在子命令**之前**。状态目录须在仓库外。

## 1. 启用后台服务

### 1.1 脱离终端启动（最常用）

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state start --port 8765 --interval 2.0
```

- 以 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 方式启动独立进程，父命令等到 `/health` 通过后返回状态 JSON（含实际 `pid`、`url`、`port`、`state_dir`、`storage_dir`）。
- 若该状态目录的服务已在运行且健康，返回 `already_running: true` 的已有状态，不会启动第二个写者。
- `--port 0` 可由系统分配空闲回环端口，实际端口只以状态文件和返回 JSON 为准；`--storage-dir` 可单独指定模型层存储目录（默认 `<state_dir>/model_store`）。
- `--interval` 必须在 `[0.05, 86400]` 秒；`--seed` 控制抽样可复现性（默认 0）。
- `--timeout` 是等待健康检查的秒数（默认 20）。
- 标准输出/错误重定向到 `<state_dir>/service_stdout.log`；应用日志在 `<state_dir>/acquisition.log`。

### 1.2 当前终端前台运行

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state serve --port 8765 --interval 2.0
```

`serve` 用同一套控制面，但在当前终端阻塞；Ctrl+C 优雅停止。`serve` 还支持 `--storage-dir`, `--seed`, `--max-history`, `--no-dev-controls`, `--model-src`, `--dataset-dir`。`python -m data_acquisition.service` 等价于前台服务入口。

### 1.3 停止

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state stop
```

`stop` 发 `POST /shutdown` 后等待状态文件清理和端口关闭；服务已停止/无状态文件时返回 `already_stopped: true`，幂等。服务不可达但状态文件仍在时清理陈旧状态文件。**不要用任务管理器强杀**，除非你在排查启动失败（文件锁随进程释放，模型层状态由模型组持久化设计保证）。

## 2. 调试动作

### 2.1 展示输入间隔（及所有关键状态）

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state status
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state status --json
```

人类可读摘要包含：

- 当前 `interval_seconds`、是否暂停、当前目标流 `target_stream_id`；
- 模型端口描述（`model_layer` 版本、manager 类型）；
- 事件/正常样本/异常注入/模型调用错误计数；
- 每条活动流的签名、profile、特征维数、基线/异常窗口数、异常注入来源、距下次自动输入秒数、已发送数、最近事件结果；
- 各预保存 profile 的分类、窗口池是否已载入以及窗口数；
- 历史缓存占用。

`status --json` 返回与 `ControlClient.status()` / `GET /status` 相同的机器可读对象。

### 2.2 调整输入间隔

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state interval 0.5
```

- 单位秒；允许范围 `[0.05, 86400]`。返回旧值/新值，并把每条活动流的下次到期时间设为“现在 + 新间隔”。
- 不会改变正在训练/激活的模型状态，不会丢弃流，不产生模型输入事件。
- 非法值（0、负数、NaN、Inf、布尔、字符串、越界）返回 `InvalidIntervalError`，原间隔保持不变。
- 显示的 `next_due_in_seconds` 仅供参考；真正的调度由服务线程按单调时钟检查，网络往返/日志耗时会有少量误差。服务较慢时每次最多补发一条，避免突发。

### 2.3 开始输入新设备数据

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state start-device --profile lab_batch_distillation
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state start-device --profile general_hydraulic_test_rig --signature '新设备-液压-01' --stream-id 'hyd-01'
```

- `--profile`：`lab_batch_distillation` / `lab_circulation_loop_skab` / `general_hydraulic_test_rig` / `lab_ult_freezer_806016` / `lab_ult_freezer_806269`（也可 `status` 或 `profiles` 查看；两台超低温冰箱为 2026-12-28 新增的独立物理设备，各 64 维）。
- `--signature`：省略则使用该 profile 的默认签名；自定义签名会作为新的模型键（若是新签名，模型层会新建 training 模型）。同一 engine 中签名/流 id 不能重复。
- `--stream-id`：省略自动分配 `stream-1`、`stream-2`...。
- 命令**立刻**送一条正常样本并打印事件结果（通常 `training: accepted=1 total=1 dim=...`）；成为当前目标流，之后每隔 `interval_seconds` 送一条正常样本。
- 多个流可同时存在；`inject-anomaly` 不带筛选时作用于最后启动/当前目标流；带 `--stream-id` 或 `--signature` 指定其他流。
- 停止单个流：`stop-device <stream_id>`。

### 2.4 立刻输入一份异常数据

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state inject-anomaly
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state inject-anomaly --stream-id stream-1
```

- **立刻**调用一次模型，不等待 `interval`、不重置正常流的下次到期、即使服务暂停也生效。
- 对 `lab_batch_distillation` / `lab_circulation_loop_skab`：从预保存的**完整源异常标签窗**随机抽一条，`provenance=source_anomaly`、`source_label=1`。
- 对两台 `lab_ult_freezer_*`：从粗快照中**全部标签为 1 的派生温升/越界窗**随机抽一条（`rtd>-60°C` 规则见 [DATASET_SOURCES.md](DATASET_SOURCES.md) 第 6 节），同样是 `provenance=source_anomaly`、`source_label=1`；但它不是维修报告故障金标准，`alarm` 字段只是冷柜自身报警计数。`fit_ok` 不进入模型特征。
- 对 `general_hydraulic_test_rig`：源数据无二值异常池，由随机生成器从参考基线窗生成一份异常数据（每个特征施加随机符号的 ±6.8..9.2 稳健标准化单位偏移），`provenance=random_generated_anomaly`、`source_label=null`。独立脚本 `scripts/generate_random_anomaly.py` 复用同一实现（`--seed` 可复现），不把它声称为真实故障。
- 输出事件包含源窗口（`source_run/window_start/window_end`）和模型原始结果：
  - training 阶段：仍为 `training`（只增加训练样本，没有预测字段）；
  - active 阶段：`prediction`，含 `model_version/artifact_id/threshold/contamination/predictions[].is_anomaly/anomaly_score`；
  - 模型异常：事件 `ok=false`、`outcome_kind="error"`，不会伪造 `is_anomaly=false`。
- “立即输入一份异常数据”不保证模型一定判 `is_anomaly=true`，也不是统计验证。

### 2.5 暂停 / 恢复 / 查看事件

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state pause
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state resume
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state history --limit 20
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state history --limit 20 --after-event-id 10 --json
```

- `pause` 只暂停自动定时正常输入；显式 `start-device` 的首条和 `inject-anomaly` 仍立即生效。`resume` 将各流下次到期时间重设为“现在 + interval”。
- `history` 默认打印最近 20 条格式化事件；`--json` 返回 `{"ok":true,"events":[...]}`，可用 `--after-event-id` 增量轮询。软件历史是内存有界缓存（服务默认 200 条，`serve/--max-history` 可配；`history --limit` 最大 1000 但只能返回缓存内仍存在的事件）。长期留痕请上层订阅/转发模型层或持久化事件。
- `profiles` 命令打印预保存 profile 摘要；`profiles --json` 输出详细字段（含特征名/通道等）。

### 2.6 仅开发验收：让 training 模型进入 active 以观察预测

```powershell
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state dev-promote '实验室设备-间歇精馏装置-M202210'
```

- **仅开发/验收使用**：该命令跳过角色权限，通过内置 `ModelLayerPort.promote_for_debug` 直接调用模型层公开 `promote(signature)`；`stderr` 会提示。
- 模型层只要求处于 training 且已收到至少 1 条合法样本即可转正（是否“数据充分”是上层的业务判断，不是本工具的判断）。转正成功后生成 `v1` 模型；之后正常定时流/异常注入的 `process` 返回 `PredictionBatch`。
- 独立调试服务默认启用该路由（`--no-dev-controls` 可关）；`create_control_server` 默认关闭。生产环境不要公开该路由/命令。
- 不提供 `readapt/fallback` 等其他模型管理功能；它们属于模型管理/训练系统。

## 3. 一次完整联调示例

（Windows PowerShell；实际随机抽取的窗口/分数可能不同。）

```text
> debug_tool --state-dir $state status
数据获取服务 | 输入间隔: 2.0 秒 | 暂停自动输入: 否 | 当前目标流: None
...
活动设备输入流:
  （无。使用 start-device --profile <profile_id> 开始输入新设备数据）
...

> debug_tool --state-dir $state start-device --profile lab_batch_distillation
#1 ... trigger=start_device stream=stream-1 signature='实验室设备-间歇精馏装置-M202210' input=normal/normal_pool
    -> training: accepted=1 total=1 dim=72

> debug_tool --state-dir $state inject-anomaly
已立刻注入一份异常数据：
#2 ... trigger=immediate_anomaly ... input=anomaly/source_anomaly
    -> training: accepted=1 total=2 dim=72

> debug_tool --state-dir $state dev-promote '实验室设备-间歇精馏装置-M202210'
[仅开发验收] ...（stderr）
{ "ok": true, "debug_only": true, "activation": {... "version": 1, ...} }

> debug_tool --state-dir $state inject-anomaly
已立刻注入一份异常数据：
#n ... input=anomaly/source_anomaly
    -> prediction: v1 is_anomaly=True anomaly_score=... threshold=... rows=1
```

## 4. 运行目录、日志与恢复

默认状态目录（若未传 `--state-dir`）：Windows `%LOCALAPPDATA%\LabMonitorData\data_acquisition`；其他平台 `$XDG_STATE_HOME/LabMonitorData/data_acquisition` 或 `~/.local/state/LabMonitorData/data_acquisition`。可用环境变量 `DATA_ACQUISITION_STATE_DIR` 覆盖默认。

```text
<state_dir>/
├─ service.json          # 当前 pid/url/port/启动时间/storage_dir；服务健康时存在
├─ service.lock          # 跨进程单写者锁（文件锁；进程退出释放）
├─ acquisition.log       # 应用日志（事件元数据、模型错误等；不含完整特征矩阵）
├─ service_stdout.log    # 通过 start 启动时的 stdout/stderr
└─ model_store/          # 默认模型层 storage_dir（由公开 ModelManager 创建）
```

- 状态目录不得指向源码资产内部（默认已避开仓库）。运行数据不提交。
- 状态文件是诊断依据；不要手工编辑它来改端口/pid。若服务异常退出留下陈旧状态而端口不可达，再次 `start` 会清理并重启；`stop` 也会在不可达时清理陈旧状态。
- 日志问题排查：启动即退出/端口占用看 `service_stdout.log`；采样/模型错误看 `acquisition.log`（也含模型层异常的栈）。
- `launch_background` 返回值包含 `stdout_log` 路径；控制服务的 `/status` 不含日志内容（避免把大量信息塞进状态响应）。

## 5. 直接通过 Python 调试

不启动子进程时可使用 `AcquisitionEngine` 的 `tick(now=...)` 做确定性测试：

```python
from data_acquisition import AcquisitionEngine, DatasetCatalog

current_time = [1032.0]  # 仅测试时注入可控单调时钟
engine = AcquisitionEngine(
    DatasetCatalog(),
    some_model_port,
    interval_seconds=2.0,
    seed=0,
    clock=lambda: current_time[0],
)
engine.start_device("lab_batch_distillation")  # 立即 1 条
current_time[0] = 1034.0
engine.tick()                                  # 到期则每条流至多 1 条
engine.inject_anomaly()                       # 立即 1 条异常候选
```

`tests/test_engine.py` 展示了 fake model port 的确定性测试；`tests/test_model_integration.py` 展示真实 `ModelLayerPort` 的训练→转正→预测；`tests/test_service.py` 展示独立后台进程、控制客户端与 CLI 的完整流程。

## 6. 常见问题

| 现象 | 排查 |
|---|---|
| `ServiceUnavailableError`，提示无 `service.json` | 未 `start`，或 `--state-dir` 不一致。`status`/`start-device` 等要用同一个状态目录。 |
| `start` 失败、后台进程启动即退出，日志出现 `ServiceAlreadyRunningError` | 同一状态目录可能还有存活但不健康/正在退出的进程或另一个启动占用文件锁；看 `service_stdout.log`，确认旧 PID 状态后再重试，不要同时开两个写者。`launch_background` 对健康已有服务直接返回 `already_running`，不报这个。 |
| 新设备命令返回 `DuplicateStreamError` | 签名已有一条活动流，或 `--stream-id` 重复；换签名/先 `stop-device`。 |
| 注入异常后仍显示 `training` | 模型签名尚未转正；生产走模型管理，开发验收可用 `dev-promote`。 |
| 注入异常 `is_anomaly=False` | 模型认为分数未过阈值；异常注入是候选输入，不是保证报警。可继续训练、查看 `anomaly_score/threshold`，不要在本模块重算/覆盖模型结果。 |
| 模型调用 `ok=false` | 查看事件 `error`、`status.counters.model_errors` 与 `acquisition.log`；模型生命周期/输入错误按模型层契约修复，不当作正常。 |
| `Port ... already in use`/启动即退出 | 换 `--port`，或看 `service_stdout.log`；不要同时启动两个服务指同一 state_dir/model_store。 |
| 想重新开始干净调试 | 先 `stop`，再确认旧进程已退出，删除/更换**临时**状态目录（不要删生产/别人目录）。对于开发状态目录，`model_store/` 也属于该状态；生产成果删除按模型层/管理员流程。 |
