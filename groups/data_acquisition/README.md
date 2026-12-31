# 数据获取模块（data_acquisition）

> **资产归属**：数据获取小组；**版本** `0.1.0`；**最近验证**：2026-12-28（数据集目录修订）。
> **唯一写入边界**：`groups/data_acquisition/**`。`groups/model_layer/**` 只读，只通过其公开 API 调用。  
> **相关文档**：[数据集来源核验](docs/DATASET_SOURCES.md) · [对接说明](docs/INTEGRATION.md) · [开发调试工具](docs/DEBUG_TOOL.md) · [自审计](docs/SELF_AUDIT.md) · [资产清单](ASSET_MANIFEST.json)

## 1. 定位与边界

本资产只实现`数据获取模块设计要求.txt`中的**数据获取模块**：把网络上取得的公开数据集做成预保存的粗数据快照，读入并加工成模型模块要求的数值特征，再在后台按可调间隔从预保存数据集中随机抽样，调用模型层的公开接口。另提供开发阶段调试工具，可展示/调整输入间隔、开始输入新设备数据、立刻注入一份异常数据。

**本模块不做、也不修改其他模块：**

- 不修改 `groups/model_layer/**`，不导入 `model_layer.manager` 的私有成员，不手改 `registry.json` / `artifacts/` / `training/`；模型入口只走公开的 `ModelManager.process(signature, features)`。
- 不实现模型训练策略、转正权限、阈值再适应、模型版本/回退、设备台账、用户登录/权限、健康度/告警/工单或前端页面。
- 不把训练示例的 `label` 当作模型输入或监督标签；模型层收到的只有有限 `float64` 数值矩阵。
- 模拟数据只用于开发/联调；运行期不联网，也不声称是真实在线传感器流。

标记为 **`[仅开发验收]`** 的 `dev-promote` 只是调试时把模型层公开的 `promote()` 转发一下，方便观察“转正后的预测”；它不做权限检查。生产环境是否允许转正完全由模型管理/上层决定。

## 2. 快速开始

下面是 Windows PowerShell 示例。状态目录放在仓库外，避免把运行时数据写进源码。

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
$env:PYTHONPATH = 'E:\sub_101\groups\data_acquisition\src'
$py = 'C:\Users\ffbzl\miniconda3\python.exe'
$state = Join-Path $env:TEMP 'lab-monitor-da-demo'   # 状态/日志/模型成果，不提交

# 1) 启动脱离终端的后台服务；默认只绑定 127.0.0.1
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state start --port 8765 --interval 2.0

# 2) 查看当前输入间隔、设备流、数据配置与计数
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state status

# 3) 开始输入一台新设备（使用该 profile 的默认设备签名；也可 --signature 自定义）
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state start-device --profile lab_batch_distillation

# 4) 不等定时器，立刻输入一份异常数据
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state inject-anomaly

# 5) 调整正常样本输入间隔（秒）
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state interval 1.0

# 6) 关闭后台服务、释放模型端口占用并清理状态文件
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state stop
```

> 全局选项 `--state-dir` / `--url` 必须写在子命令**之前**。  
> 不传 `--state-dir` 时默认使用 `%LOCALAPPDATA%\LabMonitorData\data_acquisition`（非 Windows 为 `$XDG_STATE_HOME/LabMonitorData/data_acquisition` 或 `~/.local/state/...`）。  
> 后台服务由 `start` 以独立进程运行；`serve` 可在当前终端前台运行。  
> `data_acquisition.service` 通过并列的 `groups/model_layer/src` 自动定位模型层；也可设 `MODEL_LAYER_SRC` 或传 `model_src`。

想让调试流从“训练中”变成“可预测”以观察异常是否被模型检出，可在**仅开发验收**时执行（生产走模型管理/上层授权）：

```powershell
# 签名可从容器的 start-device 输出或 status 中取得
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state dev-promote '实验室设备-间歇精馏装置-M202210'
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state inject-anomaly
& $py -X utf8 -m data_acquisition.debug_tool --state-dir $state history --limit 5
```

`start-device` 会**立即**送入该设备的第一条正常样本，之后按间隔送入后续样本；`inject-anomaly` 总是立刻调用模型，不等待定时器。训练期返回 `TrainingAccepted`，模型转正/激活后同一入口返回 `PredictionBatch`。

## 3. 数据流与“粗 → 精”加工

```text
公开数据源（构建阶段联网）
    └─ scripts/fetch_and_build.py（固定版本/校验 SHA-256）
         └─ src/data_acquisition/datasets/coarse/*.csv.gz     预保存的“粗数据”
              └─ DatasetCatalog.prepare() / prepare_profile()
                   ├─ 格式/行序/标签/完整性检查
                   ├─ 有限缺口填补（超过上限则报错）
                   ├─ 同一 run 内按行序滑动窗口
                   ├─ 每通道 mean/std/min/max（总体标准差）→ 固定列序向量
                   └─ 仅在基线窗口上拟合 median/MAD 稳健缩放 → “精数据”
                        └─ AcquisitionEngine（正常池随机抽样 / 异常注入）
                             └─ ModelManager.process(signature, X[1, d])
```

### 3.1 粗格式

每个 profile 一份 UTF-8、gzip 压缩的 CSV，列顺序固定为：

```text
source_run, seq, timestamp, <manifest 中的通道 1..n>, label
```

- `source_run` 变化即实验/运行边界；窗口**不跨 run**。`seq` 在每个 run 内从 0 连续递增，表示源文件行序。
- `timestamp` 仅用于追溯展示；原始数据无时间戳时为空串，不伪造时间。
- `label`：`0`=粗快照正常标签（源正常，或按 profile 明示规则派生的正常态），`1`=粗快照异常标签（源异常，或按 profile 明示规则派生的可观测异常态），空白=未标注/不可观测/不作二值判定。各 profile 的具体标签来源见其 `provenance_summary` 与来源文档；标签不发送给模型。
- 通道含义、单位、选择/编辑说明在 [`datasets/manifest.json`](src/data_acquisition/datasets/manifest.json) 与 [`docs/DATASET_SOURCES.md`](docs/DATASET_SOURCES.md)。

### 3.2 窗口与特征

- 对每个 run，起点按 `stride` 步进，取长度 `window_size` 的连续行；窗口特征为**每通道按 `stats` 顺序**的 `mean`, `std`（`ddof=0`）, `min`, `max`。展平是通道优先，例如 `T701.mean, T701.std, T701.min, T701.max, T702.mean, ...`。
- 只保留语义完整的窗口：窗口内标签全 `0` → 基线池；全 `1` → 源异常池；全空白且该 run 的 `role=reference` → 无标签参考基线；其余（混合/不可观测/未知）窗口丢弃，避免把异常过渡窗当作正常训练样本。
- 仅用**基线池原始窗口特征**拟合每列稳健缩放：中心为中位数，尺度为 `1.4826 × MAD`；MAD 为 0 时退回总体标准差，仍为 0 则尺度取 1。所有正常/异常池用同一组中心和尺度变换。因此基线池是防泄漏的拟合范围，源异常池不参与中心和尺度计算。
- 发送给模型层的是 `float64` 有限矩阵 `(1, d)`：每次一条样本。`d = 通道数 × 4`。**不传 label、时间戳、run id**，这些只在事件元数据里用于追溯。
- 缺失处理：读取粗表时按 run/通道处理短缺失（线性内插；边界取最近有效值；长度超过 `max_missing_gap` 则显式报错）。成品快照无缺失。

### 3.3 已打包的五个预保存数据配置

| `profile_id` | 设备性质 | 设备签名 | 粗通道 → 特征维数 | 窗口/步长 | 基线窗口 | 源异常窗口 | 立刻异常注入来源 |
|---|---|---|---:|---:|---:|---:|---|
| `lab_batch_distillation` | 实验室设备：实验室级间歇精馏装置 | `实验室设备-间歇精馏装置-M202210` | 18 → 72 | 60 / 30 | 453 | 30 | `source_anomaly`（源标注的完整异常窗） |
| `lab_circulation_loop_skab` | 实验室设备：SKAB 实验室循环泵试验台（泵、回路、阀） | `实验室循环泵试验台-SKAB` | 8 → 32 | 60 / 30 | 334 | 11 | `source_anomaly`（`anomaly=1` 的完整异常窗） |
| `general_hydraulic_test_rig` | **泛机械设备**：UCI 液压试验台（仅此一份为泛机械设备） | `通用液压试验台-UCI` | 34 → 136 | 8 / 4 | 550 | 0 | `random_generated_anomaly`（随机生成脚本生成，无标注） |
| `lab_ult_freezer_806016` | 实验室设备：Revco 超低温冰箱（独立物理设备 806016，历史运行数据） | `实验室超低温冰箱-Revco-806016` | 16 → 64 | 30 / 10 | 1454 | 25 | `source_anomaly`（派生温升标签的完整异常窗） |
| `lab_ult_freezer_806269` | 实验室设备：Revco 超低温冰箱（独立物理设备 806269，历史运行数据） | `实验室超低温冰箱-Revco-806269` | 16 → 64 | 30 / 10 | 2637 | 72 | `source_anomaly`（派生温升标签的完整异常窗） |

说明：

- 前四份是实验室设备属性（其中最后两份来自同型号的**两台独立物理冰箱** 806016 / 806269，各有独立历史记录与独立签名）；第三份液压试验台是明确标注为泛机械设备的无标签参考分布，不冒充实验室台式仪器。五份中仅一份泛机械设备。
- 液压数据的全部 2205 个循环在源数据中包含叠加的渐进部件退化，本模块**不把它二值化为正常/异常**，窗口只作无标签参考分布，因此该 profile 的“基线窗口 550”不等于 550 个已证明健康窗口。
- 两台冰箱的数据来自公开仓库的两份实物提取文件（每台约 1 分钟一条）；本模块取固定时间片并按 5 分钟块降采样。**派生标签**：块内任一分钟 `rtd > -60°C`（源分析将腔体温度高于 −60°C 视为 out-of-regime / warm）→ `1`；块内所有分钟源清洗标志 `fit_ok=True` → `0`；其余 → 空。`fit_ok` 只用于该标签判定，**不是模型通道**；通道里的 `alarm` 是冷柜自身报警文本计数，并非维修报告故障标签。两台冰箱的源提取不含维修故障表，因此这里的异常标签是可观测温升/越界候选，不是官方故障金标准。
- **异常注入分支**：数据集**有标注**时，`inject-anomaly` 从该 profile 的源标注异常窗口中随机选取**一条**（`provenance=source_anomaly`、`source_label=1`）；若标注存在但没有任何完整异常窗则显式报错，不会伪造。数据集**无标注**时（当前为液压参考 profile），由独立随机生成模块与脚本 `scripts/generate_random_anomaly.py` 生成**一份**异常数据：取一个基线窗口，在标准化特征空间对每个特征施加随机符号的偏移，幅值为 `synthetic_sigma × [0.85, 1.15]`（默认 `synthetic_sigma=8.0`，即 6.8–9.2），事件 `provenance=random_generated_anomaly`、`source_label=null`、`pool=anomaly`。这是调试通路的压力向量，**不是真实故障标注**，也不参与缩放器拟合。
- 正常样本按有放回均匀随机抽样，随机源为 `random.Random(seed)`；同一 `seed` 可复现。相同样本可在不同时刻再次被抽到。

数据来源、原始文件、版本/许可/修改说明见 [`docs/DATASET_SOURCES.md`](docs/DATASET_SOURCES.md)。运行时不访问网络；仅在重构粗快照时需要构建脚本联网下载。

## 4. 供其他模块调用的接口

### 4.1 Python：嵌入宿主进程（推荐给模型管理/训练系统）

模型层 `0.3.0` 只提供进程内 `ModelManager`，没有独立进程/传输协议。若上层已经持有一个唯一存活的 `ModelManager`，可在同一进程内组合本模块：

```python
from pathlib import Path
from model_layer import ModelManager, ModelConfig
from data_acquisition import AcquisitionEngine, DatasetCatalog, ModelLayerPort

manager = ModelManager(Path(r"D:\lab_monitor_data\model_store"), config=ModelConfig())
port = ModelLayerPort(manager)            # 公开 Python 对象适配器，不复制/不替换 manager
engine = AcquisitionEngine(DatasetCatalog(), port, interval_seconds=2.0, seed=42)

event = engine.start_device("lab_batch_distillation")  # 新签名第一次 -> 模型层训练中
print(event.to_dict())

# 宿主自己的调度循环调用 engine.tick()；或在独立调试服务中由后台线程调用。
engine.set_interval(1.0)                  # 调整并展示输入间隔
engine.inject_anomaly()                   # 立刻输入一条异常数据，不等待定时器
status = engine.status()                  # interval、流、窗口池、计数、模型端口描述
engine.pause(); engine.resume()
```

`AcquisitionEngine` 线程安全，内部用同一把可重入锁串行化输入与模型调用；宿主可把同一实例注入各线程。需要 HTTP 回环控制面但由宿主掌握 `ModelManager` 时，可用 `data_acquisition.service.create_control_server(engine, ...)` 在宿主线程中启动（详见对接文档）。

### 4.2 Python：独立后台服务（开发阶段默认）

`python -m data_acquisition.debug_tool start` 启动独立后台进程。该进程在自己的进程内通过 `ModelLayerPort.open(storage_dir)` **惰性导入并唤起**模型层公开的 `ModelManager`，成为这个部署 `storage_dir` 的唯一数据写入者；每生成一条正常样本调用一次 `process(signature, X[1,d])`，并原样保存/返回模型层的 `TrainingAccepted` / `PredictionBatch`。找不到可导入的模型层时抛 `ModelLayerUnavailableError`，不会伪造预测。

> 独立调试服务拥有 `ModelManager` 后，其他进程不能同时直接写同一 `storage_dir`；跨进程互斥和模型管理 API 仍属部署/模型管理层。需要共用管理员视图/转正时，用 4.1 的嵌入模式由该层持有 manager。

### 4.3 `ControlClient`（供前端/调试工具的后端使用）

```python
from data_acquisition import ControlClient, client_from_state

client, state = client_from_state(r"D:\lab_monitor_data\da_state_dir")
client.status()                                   # 展示 interval 等
client.set_interval(0.5)                          # 调整 interval
client.start_device("lab_batch_distillation", signature="新设备-精馏-01")
client.inject_anomaly()                           # → {"ok": True, "event": {...}}
client.set_interval(2.0)
client.history(limit=20)                          # 最近事件（不含原始特征矩阵）
client.pause(); client.resume()
client.shutdown()
```

完整方法、请求字段和 HTTP 路由见 [`docs/INTEGRATION.md`](docs/INTEGRATION.md)；CLI 命令细节见 [`docs/DEBUG_TOOL.md`](docs/DEBUG_TOOL.md)。

### 4.2.1 无标注数据集的随机生成脚本

有标注的 profile 由引擎直接选取已标注异常窗；无标注 profile 的异常数据由同一套公开生成函数与独立脚本产生：

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
# 省略 --profile 时自动选择第一个无标注 profile（当前为 general_hydraulic_test_rig）
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 scripts/generate_random_anomaly.py --seed 7
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 scripts/generate_random_anomaly.py --profile general_hydraulic_test_rig --seed 7 --output anomaly.json
```

- 输出 JSON 含 `profile_id/signature/feature_dim/features/source_run/window_start/window_end/source_label=null/pool=anomaly/provenance=random_generated_anomaly/seed/sigma`；固定 `--seed` 可复现。
- 脚本拒绝为有标注 profile 生成随机异常（应走“选取一条已标注异常窗”）；`--allow-labeled` 仅供调试。
- 生成实现为公开函数 `data_acquisition.generate_random_anomaly(prepared, base=None, *, rng, sigma=8.0)`；`AcquisitionEngine.inject_anomaly` 在无标注 profile 上直接复用该函数，因此脚本与前端“立刻注入一条异常数据”的口径一致。
- `PreparedProfile.has_annotations` 区分“有标注/无标注”；`profile.has_annotations` 也会随 streams/`/api/profiles` 暴露，供上层展示。

### 4.4 关键对象

| 名称 | 作用 |
|---|---|
| `DatasetCatalog` | 读取 `datasets/manifest.json`；`list_profiles()`、`get()`、`prepare(profile_id)`、`profile_summaries()` |
| `PreparedProfile` | `schema`（特征名、中心/尺度、窗口数）、`normal_samples`（基线池）、`anomaly_samples`（源异常池） |
| `AcquisitionEngine` | `start_device`、`set_interval`、`tick`、`inject_anomaly`、`pause`、`resume`、`stop_device`、`status`、`history` |
| `ModelLayerPort` | `open(storage_dir)`、`process`、`close`、`describe`；公开 `.manager` 供宿主做管理员操作；`promote_for_debug` 仅调试 |
| `ControlClient` | 访问回环 JSON 控制面的标准库客户端；`launch_background` / `stop_background` 管后台进程 |
| `SampleEvent` | 每次尝试输入的 JSON 事件：触发方式、来源窗口、输入类型、provenance、模型原始结果或明确错误 |

### 4.5 与当前项目模块的兼容性（2026-12-28 变更核对）

- 前端 `0.2.0` 的数据获取宿主只通过公开 `DatasetCatalog` / `AcquisitionEngine` 嵌入使用本模块，`GET /api/profiles` 会动态返回清单全部 profile；`web/js/pages/datasets.js` 把返回结果渲染为卡片，`acquisition.js` 把全部 profile 填入设备类型下拉框。因此**新启动/重启前端宿主后**，新增的两台超低温冰箱会随 `start-device` / 前端页面自动可用，无需前端改代码或新增接口。注意前端网关把首次成功读取的 profiles 放在进程内 `_profiles_cache`；本机在本次变更前已运行的前端进程只缓存旧 3 项，需重启该前端进程（不是仅刷新页面）才会读取 5 项，后台已运行的独立数据获取服务同理需重启以重新加载目录。
- 工单与维修模块 `0.1.0` 按事件里的设备签名/模型结果消费数据；新增独立设备签名不需要新接口。工作流中 `training`/`error` 事件仍会被忽略，不会伪造告警。
- 前端 0.2.0 与工单 0.1.0 的集成测试都精确断言 `data_acquisition.__version__ == "0.1.0"`。本次为兼容这些只读依赖，**公开 API 版本保持 `0.1.0` 不变**，只提升数据目录修订号（见 `manifest.json` 的 `catalog_revision`）；本组测试显式锁定该约定。
- **需前端组跟进的只读冲突**：前端 `datasets.js` 的静态横幅仍写“三份预保存配置”，其 README/USER_GUIDE 也写三份；这是前端资产（本组不修改）。`/api/profiles` 的卡片数为动态 5，前端重新构建/刷新页面即可显示新增设备，但静态横幅文字需前端组更新。

## 5. 后台运行与安全边界

- 控制面只绑定回环地址（默认 `127.0.0.1:8765`；`--port 0` 由系统分配并在 `service.json` 中记录实际端口）。**没有生产鉴权**，不得将端口暴露到外网；权限/角色由用户前端及上层后端负责。
- 同一状态目录用跨进程文件锁保证只有一个数据获取服务（`ServiceAlreadyRunningError`）；模型层在同一进程同一 `storage_dir` 也只有唯一存活 `ModelManager`。不要让其他进程同时写该模型存储。
- `start` 用 `subprocess.Popen` 启动脱离终端的服务并等待 `/health`；若已在运行，返回 `already_running=true` 的原状态，不启动第二个写者。异常退出留下的无响应 `service.json` 会被识别并清理。
- 运行时状态、`model_store/`、日志都在状态目录（默认仓库外）。`stop` 会优雅关闭 HTTP 控制面、采样线程和模型端口，并删除当前 PID 的状态文件。
- 模型调用异常（模型层业务异常、存储异常等）不会变成 `is_anomaly=False` 或假成功：该事件 `ok=false`、`outcome_kind="error"`，计入 `model_errors`，定时循环继续，便于排查/重试；`inject-anomaly` 也会如实返回失败事件。
- 事件历史默认最多 200 条（服务启动可配 `--max-history`）；只保存元数据、特征维数和模型层 `to_dict()` 结果，不记完整特征矩阵/原始全量数据。日志写 `acquisition.log` 和后台启动时的 `service_stdout.log`。

## 6. 开发、测试与重建数据

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

2026-12-28 复验：**48 tests passed**（最终运行 13.1 秒），新增两台超低温冰箱的格式/总量/标签防泄漏断言和真实模型层接线；原有精馏/SKAB/液压及后台进程/CLI 回归仍通过。详见 [`docs/SELF_AUDIT.md`](docs/SELF_AUDIT.md)。

2026-12-31 复验：**53 tests passed**（最终运行约 22.6 秒），新增 `tests/test_random_anomaly.py` 5 项（有标注/无标注判定、生成器确定性/有限性/边界、随机生成脚本 CLI 与拒绝有标注 profile），其余 48 项回归通过。

重建粗数据（仅开发时联网；缓存目录放在仓库外；脚本会校验来源 SHA-256）：

```powershell
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 scripts/fetch_and_build.py --cache-dir (Join-Path $env:TEMP 'lab-monitor-dataset-cache')
```

构建机需额外安装可选依赖 `pyarrow` 才能读取两台冰箱的 Parquet 公开提取（运行包不需要 pyarrow；本次在仓库外使用 pyarrow 27.0.0 验证）。`manifest.json` 固定来源 commit 与逐文件 SHA-256。

## 7. 已知限制

- 只打包了五份**固定子集**用于开发联调：精馏运行阶段操作点 014、SKAB 的 `anomaly-free` + `valve1/0`、UCI 液压全部循环的汇总，以及两台 ULT 冰箱各一段 5 分钟块时序；不是完整基准评测，也不代表最终生产设备分布。
- 有标签 profile 的检测效果只是同源数据上的接线自检，不是独立验证；`contamination=0.05` 会使基线中约 5% 样本被标为异常，这是模型层阈值语义，不是本模块评测指标。
- `inject-anomaly` 不保证模型一定判为 `is_anomaly=True`；尤其模型仍处于 training 时只返回 `TrainingAccepted`。开发验收可先 `dev-promote` 后观察 `PredictionBatch`。
- 液压参考 profile 的“异常注入”由 `scripts/generate_random_anomaly.py` / `generate_random_anomaly` 随机生成合成异常数据，源数据无二值异常标签；其参考窗口也不是纯健康样本。
- 两台冰箱的异常标签是按温度/`fit_ok` 派生的可观测温升/干净态标签，不是服务报告确认的故障；它们的分段快照经过 5 分钟块聚合，不等同于原始每分钟全量；原始提取还有更长历史未打包。
- 窗口按源行序，不做在线时间对齐/重采样；时间戳仅追溯。真实在线流接入属于后续数据采集/预处理工作。
- 独立调试服务的 `dev-promote` 无权限校验，仅开发验收；生产授权/转正、健康度/告警等必须由上层实现。
- `model_layer 0.3.0` 无跨进程接口；独立服务与外部模型管理系统同时写同一 `model_store` 不受支持。

第三方数据并非本组原创：Zenodo 精馏数据、UCI 液压数据、两台 ULT 冰箱的 GitHub 派生提取为 CC-BY-4.0（其原始 Figshare 数据为 CC0），SKAB 为 GPL-3.0；再分发/使用请保留 [`THIRD_PARTY_NOTICES.md`](src/data_acquisition/datasets/THIRD_PARTY_NOTICES.md) 的署名、链接、修改说明及许可证文件。
