# 数据获取模块自审计记录

> **初版审计**：2026-12-25；**数据集目录扩充复验**：2026-12-28；**随机异常生成脚本与注入分支修订**：2026-12-31（Asia/Shanghai）
> **资产**：`groups/data_acquisition/` · 公开 API 版本 `0.1.0` · 数据集目录修订 `2026-12-28`
> **审计范围**：数据获取模块的设计、实现、数据来源、调试工具与断言测试；不审计模型算法质量、不替代模型组自审计，也不审计其它小组。

## 1. 结论

**通过（`passed_with_declared_limits`）**：本资产在声明的开发阶段范围内满足需求，并在 2026-12-28 按项目变更核对后新增 **两台独立物理设备的实验室超低温冰箱 profile**（共 5 个 profile：4 个实验室设备 + 1 个泛机械设备）。2026-12-31 按用户要求新增随机异常生成模块/脚本并把“立刻注入一次异常数据”明确为“有标注选取一条已标注异常窗；无标注随机生成一份异常数据”。单元/集成/系统级测试 **53/53 passed**（2026-12-31，含真实 `model_layer 0.3.0`/scikit-learn 1.9.1 接线与后台服务/CLI 回归）；独立后台服务与 CLI 全流程、wheel 打包与隔离导入均实际跑通。本资产修订仅写 `groups/data_acquisition/**`；同一用户任务在前端资产中调整了单次注入调用（不属于本组写入）。

## 2. 项目变更读取与兼容性核对

1. 本轮读取了当前共享项目新增/修改的 `整体架构审计要求.txt`（标注未完成，仅了解）、更新后的 `模型模块设计要求.txt`、`前端模块设计要求.txt`、`groups/frontend` 的数据获取宿主/数据集页面/API 文档与测试、`groups/work_order` 的公开对接文档/测试，以及本资产的现有清单与契约。
2. 前端 `0.2.0` 的 `acquisition_host.py` 读取本包顶层公开 API，使用 `DatasetCatalog` 与 `AcquisitionEngine` 嵌入运行；`/api/profiles` 动态返回 `catalog.list_profiles()` 的结果，`datasets.js` 逐卡渲染，`acquisition.js` 将全部 profile 填入设备类型下拉。故新增两台冰箱无需修改前端代码或 API。
3. 工单/维修 `0.1.0` 通过公开事件/模型结果消费数据，按签名动态处理，无固定 profile 白名单；新增独立签名不要求新接口。
4. **版本锁定**：前端 0.2.0 `tests/test_end_to_end.py` 与工单 0.1.0 `tests/test_integration.py` 都精确断言 `data_acquisition.__version__ == "0.1.0"`。本次无公开 API/签名变化，因此保持公开包版本 `0.1.0` 不变，仅把数据清单 `catalog_revision` 提升为 `2026-12-28`；本组测试新增版本锁定断言，避免后续误升版破坏只读依赖。
5. **只读冲突/运行提示**：前端 `datasets.js` 的静态横幅仍写“三份预保存配置”，前端 README/USER_GUIDE 也写三份；属 `groups/frontend/**` 只读资产，本组未修改。新启动前端宿主后其数据列表/下拉动态显示 5 张/5 个选项；静态文案需前端组更新。若本机前端/数据获取宿主在变更前已经运行，其进程内 profiles 缓存/已加载清单仍是旧 3 项，需**重启对应前台/后台进程**（仅刷新网页不够）后才会读取 5 项。本轮未动本机 11:46 已在运行的前端进程（PID 21300/25100/30436）。

## 3. 需求追踪

| 需求 | 实现/证据 | 自审计判断 |
|---|---|---|
| 仅完成数据获取模块，不越界 | 本轮写入仅 `groups/data_acquisition/**`；未修改模型/前端/工单/根资料；模型管理推广仍是标注 `[仅开发验收]` 的公开 API 转发 | 通过 |
| 从网络取得可用于训练示例的数据集，可初步编辑为一致粗格式 | 5 个 profile 来自 4 组公开来源（Zenodo 精馏、SKAB、UCI 液压、GitHub ULT 冰箱派生提取）；固定 URL/commit/文件 SHA-256；`scripts/fetch_and_build.py` 已实际核验并重建；gzip CSV 同框架 | 通过 |
| 尽量满足“实验室设备”，只允许部分且仅部分为泛机械设备 | 4 个实验室设备 profile（精馏装置、SKAB 实验台架、**两台独立 Revco 超低温冰箱 806016/806269**）+ 恰好 1 个泛机械设备（UCI 液压试验台）；测试断言 4/1 类别计数 | 通过（SKAB 是实验台架、ULT 为真实实验室/生物样本库装备，均如实披露） |
| **2026-12-28 追加：增添至少两台设备的数据集示例** | 两个新 profile 来自两份不同物理设备的公开提取；各有不同设备号、签名、粗快照、窗口池；16 通道→64 维，基线/异常窗分别 1454/25、2637/72；来源/许可/派生标签与切片写入 `docs/DATASET_SOURCES.md` 与 `manifest.json` | 通过（源提取无维修故障标签；使用明确派生的可观测温升标签） |
| 自行设计读入模块，将粗数据加工为模型要求的精数据 | `coarse.py` 严格表头/运行边界/哈希/标签/缺失处理；`features.py` 按 run 行序窗口、`mean/std/min/max`、通道优先固定维数、仅基线窗拟合 median/MAD、输出有限 float64；原测试回归 + 新 profile 合同测试 | 通过 |
| 当前阶段只从预保存数据集随机抽样并传送对应模型 | 运行时只读包内粗快照；`DatasetCatalog.prepare` 建基线/异常池；`AcquisitionEngine` 以 seed 均匀有放回抽样；`ModelLayerPort.process` 每批 `(1,d)`；无网络 | 通过 |
| 传给模型模块公开接口 | `ModelLayerPort.open` 仅用公开 `ModelManager.process`/`promote`(dev)/`close`；`TrainingAccepted`/`PredictionBatch` 原样进入事件；真实模型层测试新增两台冰箱的 64 维训练→转正→异常预测 | 通过 |
| 撰写所引用数据集来源 | `docs/DATASET_SOURCES.md`、`manifest.json.source`、`THIRD_PARTY_NOTICES.md`、`licenses/SKAB-GPL-3.0.txt`；署名、版本/commit、DOI/链接、CC-BY/CC0/GPL 修改说明 | 通过 |
| 模块进程保持后台运行 | `debug_tool start` 独立进程；`service.py` 回环控制面+ticker；文件锁；真实后台/CLI 回归 | 通过（开发调试服务，不声称系统服务注册/自启动） |
| 找不到模型模块进程时尝试唤起 | `ModelLayerPort.open` 惰性导入并实例化模型层公开 `ModelManager`；独立/嵌入模式见对接文档 | 通过（按模型层实际公开接口） |
| 开发调试工具：调整/展示间隔、开始新设备数据、立即异常注入 | CLI/`ControlClient`/HTTP 与旧回归测试保持通过；新 profile 可通过同一 `start-device --profile ...`/`inject-anomaly` 使用 | 通过 |
| 为其他模块留接口（前端、模型管理/训练系统） | 公开 API 不变；前端 0.2.0 动态 profile 列表兼容；`ControlClient`/嵌入式 `create_control_server`/JSON 路由不变 | 通过（前端静态文案待其所有者更新） |

## 4. 数据/来源核验

### 4.1 实际来源与快照

- Zenodo **v1.1.4** 精馏数据：2 个归档 SHA-256 匹配；三元体系 OP014 的 2 个正常训练实验 + 1 个含可观测异常实验；源标签 0/1/2/3→0/空/1/1；18 通道→72 维，基线 453、异常 30；SHA-256 `cb3fe8…723b3`（未变）。
- SKAB v0.9（固定提交 `b2c0d46…`）：`anomaly-free` 9,405 行 + `valve1/0` 1,147 行（0:746、1:401）；保留 GPL-3.0 全文；8 通道→32 维，基线 334、异常 11；SHA-256 `673eeb…9ea7`（未变）。
- UCI 液压 id=447：17 路传感器所有 2205 循环→均值/总体标准差 34 通道→136 维；无标签参考，基线 550、异常 0；SHA-256 `2048b3…e39d`（未变）。
- **新增 ULT 冰箱 806016 / 806269**：来自 `online-engineer/ult-freezer-fault-detection` 固定提交 `6dbfd3c3004a1669774fa7ddcc459a9342ed1795` 的 `results/day1/dev_806016.parquet`（8,936,690 B，SHA-256 `491b9393…81ea5`）与 `dev_806269.parquet`（9,000,817 B，SHA-256 `e4e154c2…61d29`）。结果文件按仓库 README 为 CC-BY-4.0，上游 Huang et al. 2023 Figshare 数据为 CC0。
  - 806016：切片 `[2012-06-15, 2012-11-15)`；5 分钟块 16,539（标签 0/1/空 =14,632/369/1,538），按 >30 分钟间隔拆 6 段；16 通道→64 维；W30/S10；基线 **1454**、异常 **25**；gzip `362,810 B`，SHA-256 `88bddfa1…dd11e`。
  - 806269：切片 `[2015-02-01, 2015-07-31)`；5 分钟块 30,609（0/1/空 =26,599/883/3,127），拆 10 段；64 维；W30/S10；基线 **2637**、异常 **72**；gzip `726,445 B`，SHA-256 `7df82b44…c7a05`。
  - 每块取最后一条原始分钟的 16 个通道值；标签聚合块内全部原始分钟：任一 `rtd>-60°C`→1，否则全部 `fit_ok=True`→0，其余空。`fit_ok` 仅用于标签、**不是模型特征**；`alarm` 是冷柜自身报警计数，不是维修故障标签。源提取不含维修报告故障表；不把派生温升标签声称为维修故障金标准。

### 4.2 泄漏/一致性检查

- 基线池（标签全 0）拟合 robust 中心/尺度；异常池不参与拟合，测试确认标准化后基线各列中位数≈0。
- 窗口不跨 `source_run`；只接受标签全 0（基线）、全 1（异常）或全空且 role=reference（无标签参考）；混合/未知窗丢弃。测试逐 sample 验证运行边界和标签一致。
- **新 profile 的 `fit_ok` 不在通道清单**；源标签/派生标签不进入模型 `features`。`alarm` 等事件列是输入通道但非标签。
- 所有 **5,566** 个已准备样本（原 1,378 + 新 4,188；即 453+30+334+11+550+1454+25+2637+72）特征均为有限值、维数一致；窗口特征 channel-major，std ddof=0。

## 5. 实际验证记录

### 5.1 测试运行

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

结果：`Ran 48 tests ... OK`，2026-12-31 复跑通过。环境：Windows，Conda Python 3.12.2，numpy 2.5.5，scikit-learn 1.9.1，model_layer 0.3.0。公开版本保持 `0.1.0`，数据目录 `catalog_revision=2026-12-28`。

| 文件 | 主要断言 | 数量 |
|---|---|---:|
| `tests/test_datasets.py` | 5 profile/4 实验室+1 泛机械类别、原/新 hash/头/行数/窗口数、有限性/标签/顺序/确定性/来源/许可；两台冰箱设备号/commit/派生标签防泄漏；版本锁定 | 16 |
| `tests/test_features.py` | 窗口统计顺序/std、缺口内插/边界/拒绝、MAD/回退/形状校验 | 9 |
| `tests/test_engine.py` | 立即首条、间隔重置/边界、正常/异常/合成、目标/重复、暂停、模型失败事件、历史有界、seed 复现、状态 | 14 |
| `tests/test_model_integration.py` | 真实 model_layer：原 3 项回归 + **两台新冰箱** 64 维训练→promote→派生源异常窗预测 | 4 |
| `tests/test_service.py` | 真实脱离后台进程+真实模型/CLI 全流程（初始 profile 列表现为 5）；客户端回环校验；嵌入控制面 | 5 |

合计 16 + 9 + 14 + 4 + 5 = **48**。

### 5.2 真实模型层接线自检（非泛化评估）

开发中用公开 API 对每个 profile 的全部基线窗喂入新模型一次，`promote` 后对同源异常窗打分。纯同源接线 sanity check，没有独立训练/验证/测试划分，不能当检出率/误报率承诺：

| profile | 喂入基线窗 / 特征 | 公开 promote 阈值（一次运行） | 基线判异常比例 | 源/派生异常窗判异常比例 |
|---|---:|---:|---:|---:|
| `lab_batch_distillation` | 453 × 72 | 0.51968 | 5.08% | 76.7% (23/30) |
| `lab_circulation_loop_skab` | 334 × 32 | 0.61221 | 5.09% | 100% (11/11) |
| `general_hydraulic_test_rig` | 550 × 136 | 0.55398 | 5.09% | 无源异常；未评 |
| `lab_ult_freezer_806016` | 1454 × 64 | 0.55050 | 5.02% (73/1454) | 100% (25/25) |
| `lab_ult_freezer_806269` | 2637 × 64 | 0.54285 | 5.01% (132/2637) | 100% (72/72) |

基线约 5% 判异常与模型层默认 `contamination=0.05` 的阈值语义一致，不是“误报率结论”。冰箱高判异常比例也只是派生温升标签的同源探针，**不能**当作维修故障检测能力。

### 5.3 脱离后台进程/CLI 实测

`tests/test_service.py` 用 `launch_background(port=0)` 启动真实独立进程，经 `ControlClient` 与 `debug_tool.main([...])`：初始 `status` 为 10.0 s、无流、**5 个 profile**；非法 `set_interval(0)`→400 `InvalidIntervalError`；重复启动发现 `already_running=True`；CLI `interval 0.25`/`status` 生效；`start-device lab_batch_distillation` 立即 training（dim72）；后台 ticker 自动继续；CLI `inject-anomaly` 立即 `source_anomaly`；`dev-promote` → 后续 scheduled/立即注入返回 PredictionBatch；pause/resume/stop 与状态清理正常。嵌入的 `create_control_server` 默认无 dev 控件且不自动 tick。

### 5.4 构建与打包

- 2026-12-25 初版 `scripts/fetch_and_build.py` 曾用全新缓存实际走通下载→SHA-256→解析→3 份快照。2026-12-28 扩展后，先用 `%TEMP%\da_catalog_v2_cache`（仓库外）中经 SHA-256 验证的 5 个源文件重建：3 份旧快照哈希不变，新增 2 份哈希与上表一致。**构建时主环境无 pyarrow**：将官方 PyArrow 27.0.0 wheel 仅解到仓库外 `%TEMP%\da_pyarrow\lib` 作为 `PYTHONPATH` 运行脚本；未改项目依赖环境。
- 本轮 Python `urllib` 下载源文件间歇遇到 `SSL: UNEXPECTED_EOF_WHILE_READING`；脚本已加 3 次重试与自动 `curl` 回退（同一 SHA-256 校验仍适用）。随后用全新空缓存 `%TEMP%\da_catalog_v2_fresh` 完整走通 **5 个源文件的网络下载/校验→5 份快照写出**，5 个粗快照 SHA-256 全部复现（见构建日志；部分旧来源自动走 curl 回退，冰箱 Parquet 直接经 urllib 下载成功）。
- 最终 wheel：`python -m pip wheel groups/data_acquisition --no-deps --no-build-isolation --wheel-dir %TEMP%\da_wheel_check` 成功构建 `lab_equipment_data_acquisition-0.1.0-py3-none-any.whl`；解包到仓库外并以该目录为 `PYTHONPATH` 导入成功。wheel 包含 `datasets/manifest.json`、5 份 coarse gz、第三方声明与许可证；最终大小见 `ASSET_MANIFEST.json.verification`。
- 构建缓存、研究临时文件、wheel 产物全部在仓库外并已清理；仓库内不提交 pyarrow、原始 Parquet、原始源压缩包或运行时数据。

### 5.5 边界核验

- `git status` 应仅显示 `groups/data_acquisition/**` 变更（另含用户原有未跟踪的根目录文件，未动它们）；`groups/model_layer/**`、`groups/frontend/**`、`groups/work_order/**` 未编辑。
- 未在仓库写入 `storage_dir`、`registry.json`、`*.joblib`、训练 `.npy`、日志或构建缓存。
- 运行期数据只从包内 5 份粗快照读取；无网络调用路径（构建脚本除外）。
- 下游版本契约：公开 `__version__` 保持 `0.1.0`，本组新增断言；`work_order/tests/test_integration.py` 与前端 E2E 对版本的断言不需改动。
- **只读相邻回归**：`groups/work_order` 全量 24 tests passed（3.1 s）；`groups/frontend` Python 测试全量重跑 8 tests passed（32.2 s，含真实嵌入数据获取宿主的前端全流程，初始 `profiles` 为 5）。前端首轮 8 个测试体均 ok，但 Windows teardown 遇到一次临时日志文件仍被占用的 `PermissionError`，随即全量重跑通过；未修改这两个模块。未在本轮重跑浏览器/Node 测试（无前端源码改动）。

## 6. 已知限制与残余风险

1. **样本量与分布**：只选固定切片/子集（精馏 OP014 3 次运行、SKAB 2 文件、液压全循环汇总、两台 ULT 冰箱各约 5 个月/6 个月片段的 5 分钟块）；不代表所有设备/工况，两台冰箱的更长历史和原始逐分钟全量没有打包。
2. **新增冰箱的标签是派生的**：`rtd > -60°C`（源协议称 warm/out-of-regime）或全 `fit_ok` 是观测范围规则，不是服务报告确认的故障；`alarm` 是冷柜自身报警计数，不是维修故障标签。`fit_ok` 不作为模型特征。本数据不能用来宣称维修故障检测率。
3. **泛机械参考无标签**：UCI 液压参考 550 窗仍是无标签分布，注入由随机生成脚本产生合成异常数据（`random_generated_anomaly`）；不能作为健康金标准。
4. **同源自检非统计验证**：见 5.2；阈值/污染率由模型管理层负责，本模块未做独立验证/调参。
5. **`dev-promote` 无鉴权**：仅开发回环环境；生产不得暴露；`create_control_server` 默认关闭。
6. **模型层进程限制**：`model_layer 0.3.0` 进程内单写者；独立服务与外部模型管理共用同一 `storage_dir` 仍受限，嵌入模式由宿主持有唯一 manager。
7. **时间语义**：窗口按源行序；精馏仅时分秒、液压无时间戳、SKAB 有缺秒；冰箱来自 5 分钟块（块内取最后读数、标签聚合所有分钟）、时间戳为块左端，不补点/不重采样，超过 30 分钟的块间隔被拆段。冰箱块聚合不能替代原始逐分钟精密时序分析。
8. **许可**：SKAB 为 GPL-3.0；Batch/UCI/ULT 冰箱派生提取为 CC-BY-4.0（ULT 上游 CC0）。再分发须保留 `THIRD_PARTY_NOTICES.md`、署名/来源/修改说明及 `licenses/SKAB-GPL-3.0.txt`。
9. **运行环境**：后台文件锁在 Windows 3.12.2 实测，另有 POSIX fcntl 分支未在本轮实测；服务是开发调试进程，不是系统注册服务。
10. **内存历史/构建依赖**：事件历史默认 200 条需上层持久化审计；重建冰箱快照需可选 `pyarrow>=19`，运行包不需要；默认单元测试不重复下载源数据，只固定检查入库快照哈希/元信息。完整自动下载仍受网络/TLS 可用性影响，脚本已带 urllib 重试 + 自动系统 curl 回退；若网络同时阻断两者，可手工下载到仓库外缓存后重跑（脚本仍校验 SHA-256）。
11. **只读前端文案**：前端静态横幅“三份预保存配置”和其文档的三份描述仍待前端组修改；动态接口/页面列表已为 5，本组越界修改会违反资产归属。

## 7. 自审计复现命令

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
# 数据来源/哈希/标签：docs/DATASET_SOURCES.md、src/data_acquisition/datasets/manifest.json
# 开发期调试：README 第 2 节 / docs/DEBUG_TOOL.md
# 相邻集成回归（只读运行）：groups/work_order 与 groups/frontend 各自测试入口
```
*** End Patch
