# 变更记录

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
