# 模型层小组资产归属与协作规则

## 归属

- **资产**：实验室设备异常检测模型底层（设备-模型表、训练/转正、再适应、成果版本、回退、预测）。
- **负责小组**：模型层小组。
- **仓库内位置**：`groups/model_layer/`。
- **唯一写入边界**：`groups/model_layer/**`。
- **只读共享输入**：仓库根目录的 `选题.docx`、`模型模块设计要求.txt`、`.gitattributes` 等非本组资产。

> **项目级共享文档例外**：按项目所有者要求，共享根目录的 `ASSET_MANAGEMENT_FOR_LLM.md` 是项目级资产管理导航，供其他 LLM 阅读，不属于模型组代码资产。模型组资产的常规写入、版本管理和验证仍限定在 `groups/model_layer/**`；不要把它列入本组写入边界。

任何其他小组（含其 LLM 代理）可以把本组目录作为只读依赖阅读，但不应直接改动其源码、测试、文档或注册表文件。发现缺陷或需要新增接口时，向模型层小组提交带复现步骤/输入输出样例/兼容性影响的变更请求，由模型层小组评估并发布。

## 资产布局

| 路径 | 用途 |
|---|---|
| `ASSET_MANIFEST.json` | 机器可读清单：版本、归属、公开入口、边界、文档和验证状态 |
| `src/model_layer/` | 可安装的 Python 包源码，唯一公共入口是 `model_layer` 顶层导出 |
| `tests/` | 行为、边界、故障注入测试 |
| `README.md` | 设计口径、API、阈值、版本与持久化说明 |
| `docs/LLM_INTEGRATION.md` | 面向其他小组 LLM 的对接/开发契约 |
| `docs/SELF_AUDIT.md` | 最近一次自审计的范围、证据、发现与残余风险 |
| `CHANGELOG.md` | 版本与资产布局变更记录 |
| `pyproject.toml` | 本组独立构建/安装配置（`src` 布局） |

## 公开表面与私有细节

- **公开**：`src/model_layer/__init__.py` 导出的 `ModelManager`、`ModelConfig`、状态/结果 dataclass、异常类型、`REQUIRED_SKLEARN_VERSION`；以及 `docs/LLM_INTEGRATION.md` 中列出的方法、状态、版本和错误语义。
- **内部**：以下划线开头的属性/方法（如 `_entries`、`_runtime`、`_write_registry`、`_atomic_write_npy` 等）、`registry.json` 的内部字段布局、`artifacts/`/`datasets/`/`training/` 的物理文件名。外部代码不应依赖它们；它们可能随版本改变。

## 变更协议

1. 修改前确认没有越过 `groups/model_layer/**`，不碰其他小组目录和共享根文件。
2. 行为变更必须同时更新：实现、相关测试、`README.md`/`docs/LLM_INTEGRATION.md`（如涉及契约）。
3. 每次对外发布：更新 `pyproject.toml` 与包内 `__version__`、`ASSET_MANIFEST.json` 的版本和验证信息、`CHANGELOG.md`，并在 `docs/SELF_AUDIT.md` 追加自审计结论。
4. 兼容性：当前为 `0.x` 初期资产，对外契约仍按版本号管理。破坏性接口变更必须显式记入 `CHANGELOG.md` 并通知集成方，不允许静默修改字段语义。
5. 运行时 `storage_dir` 属于部署环境，不属于本组源码资产；不要提交或提交中携带 `registry.json`、`.joblib`、`.npy`。

## 验证责任

模型层小组对本组资产的正确性负责。每次提交至少运行 `docs/SELF_AUDIT.md` 第 3 节的测试与静态检查；对接小组负责验证自己的输入预处理、权限控制、持久化目录挂载和业务输出映射。
