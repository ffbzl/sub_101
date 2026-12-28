# 数据获取模块自审计记录

> **审计日期**：2026-12-25（Asia/Shanghai）  
> **资产**：`groups/data_acquisition/` · 版本 `0.1.0`  
> **审计范围**：数据获取模块研发的设计、实现、数据来源、调试工具与断言测试；不审计模型算法质量、不替代模型组自审计，也不审计其它小组。

## 1. 结论

**通过（`passed_with_declared_limits`）**：本资产在声明的开发阶段范围内满足需求；单元/集成/系统级测试 **45/45 passed**；真实 `model_layer 0.1.1`（scikit-learn 1.9.1）接入、独立后台服务与 CLI 全流程、wheel 打包与隔离导入均实际跑通。没有修改 `groups/model_layer/**` 或共享根目录输入。

## 2. 需求追踪

| 需求（`数据获取模块设计要求.txt`） | 实现/证据 | 自审计判断 |
|---|---|---|
| 仅完成数据获取模块，不越界 | 只写 `groups/data_acquisition/**`；未实现模型底层/前端/告警/权限；模型管理推广仅标注 `[仅开发验收]` 并直接转发公开 API；`OWNERS.md` 与测试/文档边界 | 通过（`dev-promote` 是开发便利，见限制） |
| 从网络取得可用于训练示例的数据集，可初步编辑为一致粗格式 | 3 个公开来源固定版本/URL/SHA-256；`scripts/fetch_and_build.py` 已实际下载、核验、构建；`manifest.json` 粗格式、`docs/DATASET_SOURCES.md`；gzip CSV 同框架 | 通过 |
| 尽量满足“实验室设备”，只允许部分且仅部分为泛机械设备 | 2 个实验室属性 profile（精馏装置、SKAB 实验室循环泵台架）+ 恰好 1 个泛机械设备（UCI 液压试验台）；manifest/README 不把液压冒称实验室仪器；测试断言类别计数 | 通过（SKAB 为实验室台架而非商用仪器，已在文档披露） |
| 自行设计读入模块，将粗数据加工为模型要求的精数据 | `coarse.py` 严格表头/运行边界/哈希/标签/缺失处理；`features.py` 按 run 行序窗口（不跨 run）、`mean/std/min/max`、通道优先固定维数、仅基线窗拟合 median/MAD、输出有限 float64；测试数值/归一/缺口 | 通过 |
| 当前阶段只从预保存训练数据集随机抽样并发送给对应模型 | 运行时只读包内粗快照；`DatasetCatalog.prepare` 建正常/源异常池；`AcquisitionEngine` 按 seed 均匀有放回抽样；`ModelLayerPort.process` 每批 `(1,d)`；测试无网络、无伪造预测 | 通过 |
| 传给模型模块接口 | `ModelLayerPort.open` 只通过公开 `model_layer.ModelManager.process`；`TrainingAccepted`/`PredictionBatch` 原样进入事件；真实模型层训练→转正→预测测试。未发现需要中断的接口缺口 | 通过；集成模式/限制见对接文档 |
| 撰写所引用数据集来源 | `docs/DATASET_SOURCES.md`、`manifest.json.source`、`THIRD_PARTY_NOTICES.md`、`licenses/SKAB-GPL-3.0.txt`；CC-BY/GPL 署名、版本、DOI、链接、修改说明 | 通过 |
| 模块进程保持后台运行 | `debug_tool start` 用独立进程；`service.py` 回环控制面+ticker；单状态目录文件锁；优雅 stop 清理；真实脱离进程测试（start→训练→预测→暂停/恢复→stop） | 通过（开发调试服务，不声称 Windows 服务注册/自启动） |
| 找不到模型模块进程时尝试唤起 | 模型层 0.1.1 无独立进程/传输，故 `ModelLayerPort.open` 惰性导入并实例化公开 `ModelManager`；无法导入抛 `ModelLayerUnavailableError`；文档说明独立/嵌入模式 | 通过（按模型层实际公开接口解释） |
| 开发阶段调试工具：调整/展示输入间隔、开始输入新设备数据、立刻输入一份异常数据 | CLI `interval`/`status`、`start-device`、`inject-anomaly`；`ControlClient`/HTTP POST 等价；真实子进程+CLI 测试调整 10→0.25s、状态展示、新设备首条立即 training、立即注入 source anomaly；`pause/resume/history` 附加 | 通过 |
| 为其他模块留可用接口方法（前端、模型管理/训练系统） | `AcquisitionEngine` 公共方法、`DatasetCatalog`、`ModelLayerPort`、`ControlClient`、`create_control_server`、回环 JSON 端点表与对接文档；宿主可复用其唯一 `ModelManager` | 通过 |

## 3. 数据/来源核验

### 3.1 实际来源与快照

- Zenodo **v1.1.4** 精馏数据：2 个固定归档 SHA-256 匹配；选择了三元体系 OP014 的 2 个正常训练实验 + 1 个含可观测异常实验；源标签 0/1/2/3 映射为 0/空/1/1（源 1=不可观测，不混入正常/异常池）。粗快照 `cb3fe8…723b3`，18 通道→72 维，基线 453、源异常 30 窗。
- SKAB v0.9（`waico/SKAB` 固定提交 `b2c0d46…`）：归档 SHA-256 匹配；`anomaly-free` 9,405 行 + `valve1/0` 1,147 行（标签 0:746、1:401）；保留 GPL-3.0 全文；粗快照 `673eeb…9ea7`，8 通道→32 维，基线 334、源异常 11 窗。数据文件实际列 `Volume Flow RateRMS`，与 README 文字略有差异，以数据列为准并在文档注明。
- UCI 液压 id=447（CC-BY-4.0）：归档 SHA-256 匹配；17 个原始传感器所有 2205 循环；逐循环均值/总体标准差→34 通道；无标签参考，粗快照 `2048b3…e39d`，8 循环窗→136 维，基线 550、源异常 0；注入仅合成偏移。`profile.txt` 的叠加渐进退化等级没有被伪装为二值健康标签。

### 3.2 泄漏/一致性检查

- 源异常池不参与 robust 中心/尺度拟合（`prepare_profile` 中只对 `raw_normal` 拟合；测试确认标准化后基线各列中位数≈0）。
- 窗口不跨 `source_run`；只接受标签全 0（基线）、全 1（异常）或全空且 role=reference（无标签参考基线）；混合/未知窗丢弃。测试按每个 sample 的 run/window_end 验证。
- 特征只来自数值传感器窗口统计；`label` 不进入 `features`；模型只收 `X` 与 `signature`。
- 所有 1,378 个已准备样本（453+30+334+11+550）的特征均为有限值、维数一致；窗口特征顺序 channel-major；`std` 为 ddof=0；生成器已核验。

## 4. 实际验证记录

### 4.1 测试运行

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

结果：`Ran 45 tests ... OK`，约 16.97 秒，退出码 0。环境：Windows，Conda Python 3.12.2，numpy 2.5.5，scikit-learn 1.9.1，model_layer 0.1.1。

测试模块：

| 文件 | 主要断言 | 数量概述 |
|---|---|---:|
| `tests/test_datasets.py` | 三 profile/类别计数、固定 hash/头/行数、窗口数、有限性/标签/顺序/确定性/来源/许可文件 | 14 |
| `tests/test_features.py` | 窗口统计顺序/std、缺口内插/边界/拒绝、MAD/回退/形状校验 | 9 |
| `tests/test_engine.py` | 立即首条、间隔重置/边界、正常/异常/合成比例、目标/重复、暂停、模型失败事件、历史有界、seed 复现、状态 | 14 |
| `tests/test_model_integration.py` | 真实 model_layer：training→公开 promote→normal prediction→source anomaly prediction；合成注入；training 前不返回预测 | 3 |
| `tests/test_service.py` | 真实脱离后台进程+真实模型：健康/状态/400 错误/重复 start 发现/CLI interval/start-device/inject-anomaly/dev-promote/history/pause-resume/stop；客户端回环校验；嵌入控制面默认无 dev 控件且不自动 tick | 5 |

合计 14 + 9 + 14 + 3 + 5 = **45**。

### 4.2 真实模型层接线自检（非泛化评估）

为确认特征维数/数值范围确实被模型层接受，开发中用公开 API 对每个 profile 的**全部基线窗**喂入新模型一次，`promote` 后对同源源异常窗打分。这是一次同源接线 sanity check，没有独立训练/验证/测试划分，不能当作检出率/误报率承诺：

| profile | 喂入基线窗 / 特征 | 公开 promote 阈值（一次运行） | 基线判异常比例 | 源异常窗判异常比例 |
|---|---:|---:|---:|---:|
| `lab_batch_distillation` | 453 × 72 | 0.51968 | 5.08% | 76.7% (23/30) |
| `lab_circulation_loop_skab` | 334 × 32 | 0.61221 | 5.09% | 100% (11/11) |
| `general_hydraulic_test_rig` | 550 × 136 | 0.55398 | 5.09% | 无源异常；未评 |

基线约 5% 判异常与模型层默认 `contamination=0.05` 的阈值语义一致；不是本数据模块的“误报率结论”。实际运行分数会随随机 seed/训练数据变化。

### 4.3 脱离后台进程/CLI 实测

`tests/test_service.py` 用 `launch_background(port=0)` 启动实际独立进程；通过真实 `ControlClient` 与 `debug_tool.main([...])`：

1. `health` 正常，`status` 初始 10.0 s、无流、3 个 profile；非法 `set_interval(0)`→结构化 400 `InvalidIntervalError`。
2. 第二次 `launch_background` 返回 `already_running=True`（同 pid/url），不重复启动。
3. 经 CLI `interval 0.25`、`status` 显示新间隔；`start-device lab_batch_distillation` 立即得到 training 事件（dim 72）。
4. 后台 ticker 自动继续增加事件；CLI `inject-anomaly` 立即得到 `provenance=source_anomaly`，不被 interval 阻塞。
5. 仅开发 `dev-promote` 转发公开 promote 成功生成 v1；后台下一次 normal tick 返回 PredictionBatch；再立即注入也返回 PredictionBatch。
6. `pause` 后 0.4 s 内计数冻结；`resume` 后继续增加；`stop_background` 后 `service.json` 清理、端口不可达；无 on-disk runtime 在仓库内。

### 4.4 构建与打包

- `scripts/fetch_and_build.py` 2026-12-25 实际运行成功：先用已有缓存重建，又用全新空缓存目录完整走通网络下载→SHA-256 校验→解析→写出（两个缓存都在 `%TEMP%`，仓库外）；两次产出 3 份 gzip CSV 的 SHA-256 都与上表一致，manifest 由脚本重建。
- `python -m pip wheel groups/data_acquisition --no-deps --no-build-isolation --wheel-dir %TEMP%\da_wheel_check` 成功构建 `lab_equipment_data_acquisition-0.1.0-py3-none-any.whl`（最终重建 1,150,760 B）；wheel 中包含 `data_acquisition/datasets/manifest.json`、3 份 coarse gz、许可证和第三方声明。
- 将 wheel 解包到临时目录、在仓库外以该目录为 `PYTHONPATH` 导入 `data_acquisition` 成功；`DatasetCatalog().prepare("lab_circulation_loop_skab")` 得到 feature_dim 32、baseline 334、anomaly 11。

### 4.5 边界核验

- 本次写入仅位于 `groups/data_acquisition/**`；`groups/model_layer/**` 没有编辑（只读过其公开文档/公开源码契约）。共享根目录输入与 `ASSET_MANAGEMENT_FOR_LLM.md` 未改。
- 没有在仓库写入 `storage_dir`、`registry.json`、`*.joblib`、训练 `.npy` 或后台日志；测试全部用系统临时目录。
- 运行期数据只从包内粗快照读取；无网络调用路径（构建脚本除外）。

## 5. 已知限制与残余风险

1. **样本量与分布**：只选固定小切片（精馏 OP014 的 3 次运行、SKAB 2 个文件、液压全循环汇总）；不代表所有设备/所有工况。真实部署需要扩展数据源与标签治理。
2. **泛机械参考数据无标签**：UCI 液压的基线 550 窗是无标签参考（源本身含渐进退化），不是健康金标准；异常注入是合成特征偏移。用户不应将其作为真实“故障注入”准确率证明。
3. **同源检测自检不是统计验证**：见 4.2；阈值/污染率由模型管理层负责，本模块未做独立验证/调参。
4. **`dev-promote` 无鉴权**：独立调试服务默认开启该路由，只允许在开发回环环境使用；生产前端/后端不得暴露。`create_control_server` 默认关闭。
5. **模型层进程限制**：`model_layer 0.1.1` 只提供进程内 `ModelManager`，无跨进程锁/传输；独立服务持有 manager 时，外部模型管理系统/其它进程不能同时写同一 `storage_dir`。多进程统一模型管理需由模型管理/部署层决定；本组未越界改动模型层。
6. **时间语义**：窗口按源行序，未做在线时间对齐/重采样；精馏时间只有时分秒、液压循环无时间戳、SKAB 源时间戳有缺秒。这些只影响时间展示/真实时间对齐，窗口统计基于行序并已在文档/ manifest 声明。
7. **许可**：SKAB 为 GPL-3.0，相关派生快照再分发受 GPL 约束；闭源/商用分发前由项目方评估。CC-BY-4.0 两源的署名/修改说明已保留。
8. **运行环境**：后台文件锁按 Windows `msvcrt` 实现并有 POSIX `fcntl` 分支；本次仅在 Windows 3.12.2 实际验证。服务是开发调试进程，不是注册的 Windows 服务/自动开机项。
9. **内存历史**：默认 200 条事件；长期审计留痕需上层持久化/转发。完整特征矩阵不入普通日志（按模型层日志建议只记录元数据）。
10. **构建脚本**：依赖网络和来源站点可用性；固定了 SHA-256/版本/commit，来源若撤回/改版会校验失败或被拒。完整下载路径已用全新缓存实际走通，但默认单元测试不重复下载约 130 MB 原始数据；单元测试固定检查已入库快照的哈希/来源元信息。

## 6. 自审计复现命令

```powershell
Set-Location 'E:\sub_101\groups\data_acquisition'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
# 查看数据来源/哈希说明：docs/DATASET_SOURCES.md、src/data_acquisition/datasets/manifest.json
# 开发期调试：见 README 第 2 节 / docs/DEBUG_TOOL.md
```
