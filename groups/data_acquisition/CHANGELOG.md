# 变更记录

## 数据集目录修订 — 2026-12-28（API/包版本保持 0.1.0）

按项目变更核对后，为数据读取/数据获取示例扩充 **两台真实物理设备**（均为实验室设备）：

- **新增 `lab_ult_freezer_806016` 与 `lab_ult_freezer_806269`**：两台独立的 Revco 超低温冰箱；来源为 `online-engineer/ult-freezer-fault-detection` 固定提交 `6dbfd3c…` 的公开逐分钟提取（CC-BY-4.0，上游 Huang et al. 2023 为 CC0）。各取固定时间片并粗化为 5 分钟块：16 通道 → 64 维；窗口 30 / 步长 10；基线/异常窗分别 **1454 / 25** 与 **2637 / 72**。来源、切片、派生标签与修改说明写入 `docs/DATASET_SOURCES.md`、`manifest.json`、`THIRD_PARTY_NOTICES.md`。
- 派生标签：块内任一分钟 `rtd > -60°C` → 1；全部分钟 `fit_ok=True` → 0；其余为空。`fit_ok` 仅用于标签、不是模型通道；`alarm` 是冷柜自身报警计数，不是维修故障报告。异常池由窗口全为 1 的“可观测温升/越界”窗构成。
- 构建脚本扩展：新增两台冰箱的 Parquet 读取、5 分钟块/分段、逐文件来源 SHA-256；Parquet 读取需要**可选构建依赖** `pyarrow`（运行包依赖不变，仍只有 numpy；本轮用仓库外 pyarrow 27.0.0 重建验证）。目录 `catalog_revision` 更新为 `2026-12-28`。
- 兼容性变更核对（不修改其它本地模块）：前端 `0.2.0` 的动态 `/api/profiles` 会自动展示/可选新 profile（其静态横幅仍写“三份”，留给前端组更新；本组无权写 `groups/frontend/**`）；工单 `0.1.0` 按事件签名消费，不受影响。
- **版本保持 `0.1.0`**：前端 0.2.0 与工单 0.1.0 的集成测试精确断言只读依赖 `data_acquisition.__version__ == "0.1.0"`；本次无公开 API/签名变化，只做数据目录扩充。本组测试显式锁定兼容版本。
- 测试：数据集合同/派生防泄漏/版本锁定新增断言 + 两台冰箱真实 `model_layer 0.1.1` 接线回归；全量 **48 tests passed**（最终运行 13.1 秒）。

## 0.1.0 — 2026-12-25

首次交付，覆盖数据获取模块的完整开发阶段范围：

- **预保存数据与来源**：下载并固化 3 个公开数据 profile（2 个实验室设备 + 1 个泛机械设备）；统一 gzip CSV 粗格式；`scripts/fetch_and_build.py` 固定 URL/commit、SHA-256 核验、可重建；`manifest.json`、来源文档、许可与第三方声明齐全。
- **读入与精加工**：`coarse.py` 格式/标签/行数/哈希校验与有限缺口处理；`features.py` 按 run 内行序切窗、`mean/std/min/max` 通道优先特征、仅基线池拟合 median/MAD 稳健缩放、正常/源异常池隔离；不向模型传标签。
- **模型层公开适配**：`ModelLayerPort` 只调用 `ModelManager.process` 等公开 API；惰性定位/唤起同仓 `model_layer 0.1.1`；模型异常保留为事件错误。
- **后台获取引擎**：`AcquisitionEngine` 支持 `start_device`（立即首条正常样本）、可调 `set_interval`、`tick`、`inject_anomaly`（源异常窗优先/合成扰动兜底）、`pause/resume`、`stop_device`、有界 `history` 与 `status`。
- **独立后台服务与调试工具**：`service.py` 回环 JSON 控制面、单写者文件锁、脱离终端启动/停止、优雅关闭与日志；`ControlClient`；`debug_tool` CLI（`start/serve/stop/status/interval/start-device/inject-anomaly/history/pause/resume/stop-device/profiles/dev-promote`）。
- **文档与验证**：README、数据集来源、对接说明、调试工具手册、自审计、资产清单；45 个 unittest（含真实模型层集成与真实后台进程/CLI 验收）通过。

### 边界

- 未修改 `groups/model_layer/**` 或共享根目录资料。
- 不包含模型管理/训练策略、权限、健康度/告警/工单或前端；`dev-promote` 仅开发验收且无鉴权。
