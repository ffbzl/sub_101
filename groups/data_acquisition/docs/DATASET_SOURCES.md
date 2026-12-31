# 数据集来源、许可与粗快照编辑记录

> 初始核对/获取日期：**2026-12-25**；ULT 冰箱扩充：**2026-12-28**（Asia/Shanghai）。
> 粗快照目录：[`src/data_acquisition/datasets/`](../src/data_acquisition/datasets/)  
> 机器清单：[`manifest.json`](../src/data_acquisition/datasets/manifest.json)  
> 第三方声明：[`THIRD_PARTY_NOTICES.md`](../src/data_acquisition/datasets/THIRD_PARTY_NOTICES.md)

## 1. 选择口径

数据获取模块需要从网络取得可用于训练示例的公开数据，并尽量贴近“实验室设备”，只允许**部分且仅部分**为“泛机械设备”充数。本资产初始固化 3 个 profile；2026-12-28 按“为数据读取小组增添至少两台设备的数据集示例”新增两台真实超低温冰箱，共 **5 个 profile（4 个实验室设备 + 1 个泛机械设备）**：

| 设备属性 | 数量 | profile | 来源数据 |
|---|---:|---|---|
| 实验室设备 | 1 | `lab_batch_distillation` | 实验室级间歇精馏装置（实验运行数据） |
| 实验室设备 | 1 | `lab_circulation_loop_skab` | SKAB 实验室循环泵试验台（实验室台架） |
| 实验室设备 | 1（实物 806016） | `lab_ult_freezer_806016` | Revco 实验室超低温冰箱 806016（长期运行历史提取） |
| 实验室设备 | 1（实物 806269） | `lab_ult_freezer_806269` | Revco 实验室超低温冰箱 806269（长期运行历史提取） |
| 泛机械设备 | 1 | `general_hydraulic_test_rig` | UCI 液压试验台（工业液压部件状态监测） |

选择原则：公开可下载、许可清晰、原始来源与版本可核验、带有传感器时序、能由原始粗数据加工为固定的数值特征。五份 profile 都只保留**固定子集快照**，不是完整基准复刻；没有使用任何私有、个人或未公开数据。两台 ULT 冰箱来自两份不同物理设备的公开提取，不是同一台设备的拆分或合成复制。

运行期只读这些预保存快照，不联网。只有重建快照的构建脚本会联网，且下载固定 URL/版本并按 SHA-256 核验。

## 2. 总览与生成快照校验值

| profile | 通道数 | 特征维数 | 窗口/步长 | 基线窗口 | 源异常窗口 | gzip 粗快照大小 | gzip SHA-256 |
|---|---:|---:|---:|---:|---:|---:|---|
| `lab_batch_distillation` | 18 | 72 | 60 / 30 | 453 | 30 | 429,888 B | `cb3fe8132bdfd9f0e0fc2669605a1357d9de512892b14590bfe83ac038d723b3` |
| `lab_circulation_loop_skab` | 8 | 32 | 60 / 30 | 334 | 11 | 279,843 B | `673eeb15f0629064fd54be70f4952e01a26e832350ff596bf7bdacf30a669ea7` |
| `general_hydraulic_test_rig` | 34 | 136 | 8 / 4 | 550 | 0 | 372,757 B | `2048b3a2a8f29ddafeaee2e0e7b4c8a48e04d116e93bc3100085ca864cc8e39d` |
| `lab_ult_freezer_806016` | 16 | 64 | 30 / 10 | 1454 | 25 | 362,810 B | `88bddfa1296df8e74efc91674b426e41ad156a0f979b93f51a06dd88b640d11e` |
| `lab_ult_freezer_806269` | 16 | 64 | 30 / 10 | 2637 | 72 | 726,445 B | `7df82b443113ced808abc484e11edcd0795e70f9b2c9d294ee5a6a1bf9fc7a05` |

表格中的窗口数由 `DatasetCatalog.prepare()` 按以下规则从粗快照计算；可用测试/自检重现：

- 窗口内粗快照标签全 `0` → 基线池；
- 全 `1` → 异常池（事件 `provenance=source_anomaly`，具体标签来源见各 profile）；
- 全空白且所在 run `role=reference` → 无标签参考基线；
- 其余窗口丢弃（含标签 1→未知/不可观测的混合窗口）。

五份快照的 `coarse_sha256` 同时写入 `manifest.json`，`read_coarse(..., verify_checksum=True)` 每次默认验证；测试也把校验值固定为合同值。

## 3. 来源一：Batch Distillation（实验室级间歇精馏装置）

**用途/设备属性：实验室设备。** 这是实验室规模的反应/精馏实验装置，不是工业大型装置或泛机械替代品。

### 3.1 来源与引用

- 标题：*Batch Distillation Data for Developing Machine Learning Anomaly Detection Methods*
- 版本：**1.1.4**（Zenodo API 元数据；发布日期 2026-12-16）
- 版本记录 URL：<https://zenodo.org/records/25055495>
- 版本 DOI：<https://doi.org/10.5281/zenodo.25055495>
- 概念 DOI：<https://doi.org/10.5281/zenodo.17395543>
- 作者（Zenodo 元数据顺序）：Arweiler, Justus；Jungjohann, Indra；Werner, Jennifer；Muraleedharan, Aparna；Schmid, Jochen；Leitte, Heike；Burger, Jakob；Münnemann, Kerstin；Bortz, Michael；Jirasek, Fabian；Hasse, Hans。
- 关联论文（据公开索引/配套分析仓库，供延伸阅读）：Arweiler et al. (2026), *Batch Distillation Data for Developing Machine Learning Anomaly Detection Methods*, Scientific Data 13, 513. DOI: <https://doi.org/10.1038/s41597-026-07124-3>。
- 许可：**CC-BY-4.0**（Zenodo 元数据 `license.id=cc-by-4.0`）<https://creativecommons.org/licenses/by/4.0/>。
- 标签语义核对：配套分析仓库 README 的 “Anomaly Labels” 节说明 `0`=Normal、`2`=Detectable anomaly、`3`=Detectable state/observable aftereffects、`1`=Unobservable fault：<https://github.com/FlorianHast/batch-distillation-anomaly-detection>。本模块只把 `2`/`3` 合并为可观测异常，`1` 不进入正常或异常样本池。

### 3.2 实际下载的归档（按 SHA-256 固定）

从 Zenodo 版本记录 API `https://zenodo.org/api/records/25055495` 解析文件链接并下载，随后核验：

| 归档 key | 字节数 | SHA-256 |
|---|---:|---|
| `01_Batch_Distillation_Plant_M-202210_Timeseries_Sensors.zip` | 36,470,058 | `1f53b67401458735f4e12c51e84415a52a04104e150e4cc9d560ab9d39545d01` |
| `00_Batch_Distillation_Plant_M-202210_Timeseries_Label_Anomaly_Metadata.zip` | 1,737,200 | `64005cf6209424183955591ba4b96a4ed4b8533ef480ba5a3376d5041b942540` |

### 3.3 选取的原始文件

只取 **Operation（运行）阶段**、三元体系 `batch_dist_ternary_butan-1-ol+propan-2-ol+water`（正丁醇/异丙醇/水）、`operating_point_014` 的三次实验。`Startup`、`Shutdown`、其他操作点、其他混合体系、NMR/GC/图像/音频/仿真/执行器/不确定度等模态均未纳入快照。源快照不包含原始 zip 的其它内容。

| 快照 `source_run` | 原始相对路径（Operation 下） | 源传感器行数 | 源标签 | 快照标签记录 |
|---|---|---:|---|---|
| `op014_train_normal_001` | `train_normal_experiment_001.csv` | 5,292 | 全部正常 | `0`: 5,292；`1`: 0；空: 0 |
| `op014_train_normal_002` | `train_normal_experiment_002.csv` | 6,408 | 全部正常 | `0`: 6,408；`1`: 0；空: 0 |
| `op014_test_anormal_001` | `test_anormal_experiment_001.csv` | 3,052 | 0=2,073；1=7；2=69；3=903 | `0`: 2,073；`1`: 972（2+3）；空: 7（源 1） |

原始传感器 CSV 与标签 CSV 逐行按 `Time` 对齐后写入同一快照。源标签 1（不可观测故障）映射为空，不参与二值池；因此含空标签的窗口不会进入基线/异常池。读取器不会用未来标签去挑选特征窗口：窗口的源标签只用于决定该窗口是否进入哪个诊断池，从不作为特征传给模型。

### 3.4 原始通道

保留源传感器 CSV 的 18 个列名与顺序：

`LS701, LS702, T701, T702, T703, T704, T706, T708, T709, T711, T712, T705, FT703, FT704, PDI701, PDI702, PY23, FYI702`

依据官方 `plant_description_bd+v1_mapping.yaml` 映射，`LS701/LS702` 为 Level sensor，`T*` 为 Temperature sensor，`FT703/FT704` 为 Mass flux sensor，`PDI701/PDI702` 为 Differential pressure sensor，`PY23` 为 Pressure sensor，`FYI702` 为 Flux sensor。**原始映射没有给出可核验的物理单位**，所以清单将 `unit` 记为 `null`，不凭数值猜单位。源时间列只有 `HH:MM:SS`、无日期，快照保留该字符串和行序，不伪造日期。

### 3.5 实际编辑/粗化

- 选择上述 3 个实验并合并为一个 gzip CSV；只改框架而不是传感器数值本身：新增 `source_run` / `seq`，`Time` 重命名为 `timestamp`，`Label (anomaly)` 映射为 `label`（0→0；2/3→1；1→空）。
- 不使用原始 `Startup` 阶段做拼接，不跨实验切窗，不重新采样，不修改数值单位，不填补没有出现的缺失（选中的 Operation 文件无缺失）。
- 粗格式：`source_run,seq,timestamp,<18 channels>,label`。
- 精加工：每 60 行（约 60 s）步长 30 行，18 通道 × {mean,std,min,max}=72 维，再以正常标签窗拟合 median/MAD 缩放。基线窗口 453，源异常窗口 30。

## 4. 来源二：SKAB（实验室循环泵试验台）

**用途/设备属性：实验室设备（实验室台架）。** SKAB 是 Skoltech 为异常检测建立的循环泵台架数据：水泵、循环回路、阀、电机及多路传感器。它不是商用实验室分析仪器；在分类中明确写成“实验室循环泵试验台”，不夸大装备属性。

### 4.1 来源与引用

- 标题：*Skoltech Anomaly Benchmark (SKAB)*，仓库 README 标注数据版本 **v0.9**。
- 项目/DOI：Katser, Iurii D.; Kozitsin, Vyacheslav O. *Skoltech Anomaly Benchmark (SKAB)*, Kaggle, 2020, DOI **10.34740/KAGGLE/DSV/1693952**。
- 固定源码快照：<https://github.com/waico/SKAB/commit/b2c0d46c2971dcbfe71e26087b6d231998bb91c2>（2026-12-25 读取；用 commit 固定，不用可变分支）。
- 下载归档：`https://codeload.github.com/waico/SKAB/zip/b2c0d46c2971dcbfe71e26087b6d231998bb91c2` → 本地 key `SKAB-b2c0d46c2971dcbfe71e26087b6d231998bb91c2.zip`，5,419,930 B，SHA-256 `45ac11b460e495ba2c1301c3f8e871b688b5ecfa6cd0770b4225594fe45efc80`。
- 许可：仓库 README 以 GPL v3.0 标注；本资产按仓库副本的 **GPL-3.0** 处理并保留完整 `LICENSE` 为 [`SKAB-GPL-3.0.txt`](../src/data_acquisition/datasets/licenses/SKAB-GPL-3.0.txt)。再分发时请遵守 GPL-3.0（源代码/数据副本、许可与修改声明等）；若需闭源分发，先由项目方评估许可兼容性。
- 官方列说明：README 的 Datasets 节说明 `Accelerometer1RMS/2RMS`（g）、`Current`（电机电流）、`Pressure`（泵后回路压力）、`Temperature`（电机机体温度）、`Thermocouple`（回路流体温度）、`Voltage`、`Volume Flow RateRMS`（L/min，README 文字中称 RateRMS）等。CSV 实际列名以数据文件为准。

### 4.2 选取文件与标签

| 快照 `source_run` | 原始路径 | 行数 | 快照 `label` 计数 | 角色 |
|---|---|---:|---|---|
| `anomaly_free` | `data/anomaly-free/anomaly-free.csv` | 9,405 | `0`: 9,405；`1`: 0 | 源文件声明为正常模式；CSV 无 anomaly 列，构建器把其标签记为 0 |
| `valve1_0` | `data/valve1/0.csv` | 1,147 | `0`: 746；`1`: 401 | 含正常段与阀门关闭引起的异常段；原 `anomaly` 列 0/1 直接映射 |

只用了 `valve1/0.csv` 的 `anomaly` 列；原 `changepoint` 列未用。正常段包括异常开始前与恢复后的标签 0 行。异常窗口必须是 60 行全为 `anomaly=1` 的完整窗口，不与正常窗口混用。最终基线 334 窗、源异常 11 窗。

### 4.3 通道（8 个）与编辑

- 通道：`Accelerometer1RMS`、`Accelerometer2RMS`（g）、`Current`（A）、`Pressure`（bar）、`Temperature`（degC）、`Thermocouple`（degC）、`Voltage`（V）、`Volume Flow RateRMS`（L/min）。单位来自仓库 README。
- 把源 CSV 的分号分隔、`datetime`（`YYYY-MM-DD HH:MM:SS`）统一为粗格式：分号→逗号、`datetime`→`timestamp`、新增 `source_run` / `seq`，删除未用列 `anomaly`/`changepoint` 的业务语义（标签只写回 `label`），两文件合并到一个 gzip CSV。
- 源采样约 1 Hz，但原始时间戳有缺秒；**不重采样/不补时间**，窗口按源行序切分（单窗可能覆盖略多于 60 s）。不修改传感器数值。
- 精加工：60 行窗/步长 30，8 通道 × 4 统计量=32 维；正常基线拟合 robust median/MAD。

## 5. 来源三：UCI Condition monitoring of hydraulic systems（泛机械设备）

**用途/设备属性：泛机械设备。** 这是 UCI 的液压试验台公开数据（主工作回路 + 二次冷却/过滤回路），用于补足“泛机械设备”样本；它**不是**实验室台式仪器。这是五份中唯一的泛机械设备 profile。

### 5.1 来源与引用

- 标题：*Condition monitoring of hydraulic systems*，UCI Machine Learning Repository，数据集 id **447**。
- 页面：<https://archive.ics.uci.edu/dataset/447/condition+monitoring+of+hydraulic+systems>
- 引用：Helwig, N., Pignanelli, E., & Schütze, A. (2015). *Condition monitoring of hydraulic systems* [Dataset]. UCI Machine Learning Repository. DOI **10.24432/C5CW21** → <https://doi.org/10.24432/C5CW21>。
- 许可：**CC-BY-4.0**（UCI 页面明示）<https://creativecommons.org/licenses/by/4.0/>。
- 下载归档：`https://archive.ics.uci.edu/static/public/447/condition+monitoring+of+hydraulic+systems.zip` → 本地 key `hydraulic+system+condition+monitoring.zip`，76,601,704 B，SHA-256 `24128aad2ee45eea7e6b63ebbd9992cdf25d0483a2cebefbfc13bc69079af1f2`。

### 5.2 选取与粗化（实际编辑）

UCI 原始数据是 17 个制表符分隔的传感器矩阵文件，每个有 **2205** 个负载循环（每循环 60 s）；100 Hz、10 Hz、1 Hz 的通道长度不同。UCI 还提供各循环的部件条件 `profile.txt`；**本模块没有用 `profile.txt` 构造二值标签**，因为其字段是多部件叠加的渐进退化等级（cooler/valve/pump/accumulator/stable），不是可直接声称的“正常 vs 异常”二分类，且并非全是健康循环。

实际选用的 17 个原始传感器文件：`PS1, PS2, PS3, PS4, PS5, PS6`（压力，bar，100 Hz），`EPS1`（电机功率，W，100 Hz），`FS1, FS2`（体积流量，L/min，10 Hz），`TS1, TS2, TS3, TS4`（温度，degC，1 Hz），`VS1`（振动速度，mm/s，1 Hz），`CE`（冷却效率，%，虚拟量，1 Hz），`CP`（冷却功率，kW，虚拟量，1 Hz），`SE`（效率因子，%，虚拟量，1 Hz）。

构建器对每个文件、每个循环的全部原始采样点计算：

- 算术均值 → `<sensor>_mean`；
- 总体标准差（`ddof=0`）→ `<sensor>_std`。

因此粗快照一行对应一个 60 s 循环，含 **34 个派生通道**、`seq=0..2204`、`timestamp` 为空（源循环无逐行时间戳，不伪造）、`label` 为空（无标签参考）。`source_run=hydraulic_cycles_0001_2205`，`role=reference`。

精加工：每 8 个连续循环（8×60 s）× 步长 4 → 550 个窗口（`(2205-8)//4+1 = 550`），34 通道 × mean/std/min/max=**136 维**。全部 550 个窗口是**无标签参考基线**，不称为 550 个经证明的健康循环。该 profile 无标注，异常注入由 `scripts/generate_random_anomaly.py`（与引擎共用 `generate_random_anomaly`）随机生成一份合成异常数据（`provenance=random_generated_anomaly`），不冒充源故障标签。

> 注意：这是本模块编辑程度最大的一份数据；若需要原始 100 Hz 波形，请直接下载上述归档，不要反向把循环汇总当作原始波形。

## 6. 来源四：Ultra-Low Temperature Freezers（两台真实实验室超低温冰箱）

**用途/设备属性：实验室设备（4 个实验室 profile 中的最后两个）。** 这里新增的是两台**独立物理设备**：Revco 实验室超低温冰箱 **806016** 与 **806269**。数据记录来自丹麦国家生物样本库长期运行的 −80°C 级冰箱，属于真实的实验室/生物样本库装备，不是泛机械设备，也不是仿真合成记录。每个物理设备做成独立 profile，避免将两台设备的温度动态混入同一个模型签名。

### 6.1 来源与引用

- 我们直接使用的是公开分析仓库的**已提取逐分钟设备文件**（结果文件），而不是 9.8 GB 原始 Figshare 归档整包：
  - 仓库：`online-engineer/ult-freezer-fault-detection` — *Code and results for “Forecast Error and Operating Signals for Fault Detection in Ultra-Low-Temperature Freezers”*，v2.3。
  - 固定提交：`6dbfd3c3004a1669774fa7ddcc459a9342ed1795`（2026-12-03；2026-12-28 读取）。
  - 仓库固定版本 URL：<https://github.com/online-engineer/ult-freezer-fault-detection/tree/6dbfd3c3004a1669774fa7ddcc459a9342ed1795>
  - 使用的两个文件：`results/day1/dev_806016.parquet`、`results/day1/dev_806269.parquet`。
  - 仓库作者：Chukwu, Victor Chimaobi；Okonkwo, Boniface U.；Chilaka, Rosemary Chinomso。
  - 许可：仓库 README 明确 “The code is released under the MIT Licence. The result files are derived from the CC0 dataset above and are shared under CC BY 4.0.”；本模块使用其结果文件按 **CC-BY-4.0** 再分发（<https://creativecommons.org/licenses/by/4.0/>）。
- 仓库 README 同时要求引用原始数据集（其派生提取的源头）：
  - Huang, T.; Nøstvik, S.; Bacher, P.; Jensen, J.K.; Markussen, W.B.; Møller, J.K. *Labelled dataset for Ultra-Low Temperature Freezer to aid dynamic modelling & fault detection and diagnostics.* **Scientific Data 10, 888 (2023)**. DOI: <https://doi.org/10.1038/s41597-023-02808-6>。
  - 原始归档：Figshare DOI <https://doi.org/10.6084/m9.figshare.24033324.v1>，`ult-freezer-data-ssi-main.zip`（约 9.8 GB，**CC0**）；本模块没有整包下载/重分发它，仅使用上述仓库提交里已公开的两份提取。

### 6.2 使用的提交文件（按 SHA-256 固定）

下载 URL 模式：`https://raw.githubusercontent.com/online-engineer/ult-freezer-fault-detection/<commit>/<path>`；文件同时进入构建缓存（仓库外）。

| 原始提取文件 | 物理设备 | 字节数 | SHA-256 |
|---|---:|---:|---|
| `results/day1/dev_806016.parquet` | 806016 | 8,936,690 | `491b9393aab41e2d579fb85a39401f99a59f6cdae0152fa5ae50893d83e81ea5` |
| `results/day1/dev_806269.parquet` | 806269 | 9,000,817 | `e4e154c2266b8766b15021c7102010c346f456db06d8e426d5b5409cca761d29` |

### 6.3 原始提取的列与单位/语义

仓库的 `P3_Day1_cleaning_v2.ipynb` 说明了每列来源：温度列映射自原始 `RTD`/`1st Suc.`/`Cond. Air In`/`Evap. In`/`Evap. Out`/`2nd Suc.`/`Chil. water In`/`2nd Sump`/`H.E.`，另有 `Mains Voltage`、`SetPoint`、原始 `State`、`Event` 派生的事件/报警计数与清洗标志。两份提取共 18 列：`Datetime`、`rtd`、`suc1`、`cond_air`、`evap_in`、`evap_out`、`suc2`、`chil_water`、`sump`、`he`、`voltage`、`setpoint`、`comp`、`state_raw`、`fit_ok`、`door_open`、`door_s`、`alarm`。

- **纳入粗快照通道的 16 列**：9 个温度列（`rtd`, `suc1`, `cond_air`, `evap_in`, `evap_out`, `suc2`, `chil_water`, `sump`, `he`，°C）、`voltage`（V）、`setpoint`（°C）、`comp`（代码：0=停，1=仅一级，3=两级均开）、`state_raw`（原始 State 位码）、`door_open`（该分钟上报开门事件计数）、`door_s`（该分钟门关闭持续时间，s）、`alarm`（该分钟冷柜自身报警文本触发计数）。`DegC` 在机器清单中写作 `degC`。
- **`fit_ok` 不作为模型通道**：它是来源清洗规则计算的“可拟合”标志（不在升温/断电及 24 h 后续尾、设定值变更后 48 h、超过 10 分钟的间隔之后，压缩机码有效等）。本模块只把它用于圈定干净正常态标签，避免标签派生规则泄漏成输入特征。
- **`alarm` 不是维修故障标签**：它只统计冷柜自身报警文本（如 Warm Alarm RTD、Warm Interstage、Unable To Reach SP）在该分钟的触发条数；仓库的维修报告故障标签在另一张表，**不在这两份 dev 提取中，本模块未编造或使用维修故障标签**。`door_open`/`door_s` 是运行事件，不是异常标签。
- 时间戳为源设备时钟的 naive datetime；原始约 60 秒一条（存在 59/60/61 秒抖动以及缺测时间），未重采样为统一时区时间轴。

### 6.4 快照选择、5 分钟块与派生标签（实际编辑）

为避免把 110 万行逐分钟原始提取全部提交，本模块为各设备选一个固定时间片并按 **5 分钟块** 粗化：

| profile | 设备 | 固定切片（左闭右开，源 naive 时钟） | 5 分钟块数 | 标签 0 / 1 / 空 | 连续分段数 |
|---|---:|---|---:|---|---:|
| `lab_ult_freezer_806016` | 806016 | `[2012-06-15 00:00, 2012-11-15 00:00)` | 16,539 | 14,632 / 369 / 1,538 | 6 |
| `lab_ult_freezer_806269` | 806269 | `[2015-02-01 00:00, 2015-07-31 00:00)` | 30,609 | 26,599 / 883 / 3,127 | 10 |

具体规则（均在 `scripts/fetch_and_build.py::_freezer_blocks` / `build_ult_freezer` 中实现）：

1. 原行按源时间排序；筛切片内的行，以 `floor_to_5min(Datetime)` 分块。
2. 每块生成一条粗行：`timestamp` 取块左端分钟；**16 个通道值取该块最后一条原始分钟读数**；原列 `Datetime` 不再重复作为通道。浮点值按 9 位有效数字写出，整数字段保持整数。
3. 标签聚合**块内所有原始分钟**：
   - 任一原始分钟 `rtd > -60.0` °C → `label=1`（来源协议/notebook 把超过 −60°C 称为 warm / out-of-regime；这是本模块派生的**可观测温升/越界**标签）；
   - 否则，全部原始分钟的源 `fit_ok=True` → `label=0`（干净正常态）；
   - 其余（过渡尾段、设定值变更后、短缺口、近升温/断电恢复期等不干净分钟）→ `label` 为空，不进任何池。
4. 相邻块起始时间差 **超过 30 分钟** 则切新 `source_run`（`freezer_<id>_segNN`，`seq` 从 0 重置）；窗口不跨段。切片内共 16,539 / 30,609 个块。
5. 精加工：`window_size=30` 个 5 分钟块（约 2.5 小时名义跨度）、`stride=10` 块；16 通道 × {mean,std,min,max} = **64 维**。只有窗口内全部标签 0 才进基线；全部为 1 才进异常池；混合/空窗丢弃。最终基线/异常窗为 **1454 / 25**（806016）与 **2637 / 72**（806269）。两 profile 的异常池是对应温度越界窗，`inject-anomaly` 会以 `provenance=source_anomaly` 选取，但请不要把它叫作维修故障金标准。

> 这是比“复制原始逐分钟数据”更粗的派生快照：5 分钟块的值不是平均，而是块内最后一行；只保留切片内块；跨 >30 分钟缺口的块被拆段。它不能替代原始逐分钟数据用于精密时序分析。原提取所含的更长历史（806016 自 2012-03 至 2013-10、806269 自 2014-07 至 2015-09）未全部打包。

## 7. 复现构建与获取过程

构建脚本：[`scripts/fetch_and_build.py`](../scripts/fetch_and_build.py)

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 scripts/fetch_and_build.py --cache-dir (Join-Path $env:TEMP 'lab-monitor-dataset-cache')
```

- 默认缓存目录：`%LOCALAPPDATA%\LabMonitorData\dataset_cache`（可用 `--cache-dir` 改到仓库外）。缓存只存原始归档/提取，不提交仓库。
- 缓存已存在时先验证 SHA-256；不匹配会报错（用 `--refresh` 重下）。Zenodo 文件链接从固定版本 API `25055495` 解析；其余 URL/commit 固定。
- 脚本在内存中解压/解析，写 `src/data_acquisition/datasets/coarse/*.csv.gz` 与 `manifest.json`；gzip 的 `mtime=0`、固定行列序使相同来源可复现并列出的粗快照 SHA-256。
- 2026-12-25 在 Windows Python 3.12.2 / numpy 2.5.5 下实际运行构建脚本成功，产出最初 3 份快照。2026-12-28 追加两个 ULT 冰箱来源，使用仓库外的 `pyarrow 27.0.0` 读取 Parquet 后重新运行成功，产出上表 **5 份**快照；三次旧快照 SHA-256 未变；随后用全新空缓存完整走通 5 个来源的下载/校验（间歇 TLS EOF 由 urllib 重试/自动 curl 回退处理）并复现同一组哈希。**运行包不需要 pyarrow**，仅重建脚本的 Parquet 读取需要可选依赖 `pyarrow>=19`（主环境未安装/升级任何包；仅将 wheel 解到仓库外目录用于构建）。
- 单元测试会校验 `manifest.json` 中的粗快照 SHA-256/表头/行数/窗口计数/来源元信息；完整下载路径属于开发构建步骤（默认测试不重复下载约 130 MB 的旧源 + 18 MB 的两份冰箱提取）。

### 生成物校验值复核

```powershell
Get-FileHash 'src\data_acquisition\datasets\coarse\*.csv.gz' -Algorithm SHA256
```

## 8. 修改记录摘要与许可合规

- 五份数据均只保留上述子集/汇总；**修改了格式、列名、子集、采样/汇总和标签映射/派生；没有修改原始下载归档**。
- Zenodo 数据按 CC-BY-4.0 再分发：保留作者/标题/来源链接/许可链接/版本/修改说明（本文件与 `manifest.json` 的 `source` 字段）。
- UCI 液压数据按 CC-BY-4.0 再分发：保留 Helwig, Pignanelli & Schütze 引用、DOI、许可链接、修改说明（循环均值/标准差派生及窗口汇总）。
- SKAB 数据按 GPL-3.0 再分发：保留 Kaggle DOI、作者、固定 commit、许可证全文和修改说明；本模块的粗快照是 SKAB 的改写/派生数据，使用/分发时不要移除 `licenses/SKAB-GPL-3.0.txt` 及第三方声明。
- 两台 ULT 冰箱的粗快照改写/派生自 `online-engineer/ult-freezer-fault-detection` 的 `dev_806016.parquet` / `dev_806269.parquet`（结果文件 CC-BY-4.0），其上游是 Huang et al. (2023) 的 CC0 Figshare 数据。已保留仓库作者、标题、固定 commit、文件路径与 SHA-256、CC-BY-4.0 链接、原始数据 DOI/论文 DOI 及修改说明（本文件与 `manifest.json`）；不是原作者的背书。
- 第三方数据不代表本组或原数据作者对项目的背书；任何模型效果声明仅限开发接线自检，不是原数据集论文效果。
