# 共享仓库资产管理架构（给其他 LLM）

> - **适用范围**：在当前共享仓库根目录工作的所有小组与 LLM 代理。
> - **维护者**：项目协调方/各资产所有者；本文件是项目级共享说明，不是模型组代码资产。
> - **当前登记资产**：`groups/model_layer/`（模型层小组，版本 `0.3.0`，自审计通过，可对接）。
> - **最后核对日期**：2026-12-30（模型组训练期报错改为模型级拟合假设；其他小组以各自清单为准）。

## 0. 先读：给 LLM 的硬规则

1. **根目录是共享区，不是任何小组的私有工作目录。** 不要在这里新建 `src/`、`tests/`、`README.md`、`pyproject.toml` 等通用资产文件。
2. **一个小组只写自己的 `groups/<group_id>/` 子树。** 模型组的唯一资产目录是 `groups/model_layer/`；其他 LLM 只能读它，不能改它。
3. **先读机器清单，再读契约文档，再写代码。** 对模型组，顺序是：`ASSET_MANIFEST.json` → `docs/LLM_INTEGRATION.md` → `README.md` 相关章节 → `src/model_layer/__init__.py` 公开导出。
4. **只依赖公开入口。** 不导入下划线开头成员，不读写 `registry.json`/`artifacts/`/`training/` 内部布局（管理员手动删成果的运维动作除外，按模型组对接文档办理）。
5. **不要实现别的组的职责。** 模型层只做模型底层；特征工程、权限、健康度、告警工单等属于调用方或其他小组。
6. **不要把运行时数据提交进仓库。** `storage_dir`、`registry.json`、`*.joblib`、训练 `.npy` 等都必须位于部署数据目录，不在 `groups/`。
7. **需要改其他组接口或实现时停下来。** 提交带场景/样例/兼容影响的变更请求，由该资产所有者修改、测试、升版。
8. **改动本组资产必须带上验证。** 至少运行该组测试，同步清单/版本/`CHANGELOG.md`/自审计状态，再向用户报告改了哪些文件。

> 本文件的定位是“跨组导航与规则”；具体接口、异常和验收标准以各资产自己的 `ASSET_MANIFEST.json`、`docs/LLM_INTEGRATION.md`、测试为准。本文件不是模型 API 合同。

## 1. 架构结论：按小组划分的自治子树（Monorepo）

仓库采用 **“按小组负责的目录边界 + 自包含资产”** 的组织方式，而不是让所有小组共用根目录下的 `src/`、`tests/`、`README.md`：

```text
E:\sub_101\                           # 共享项目根
├─ ASSET_MANAGEMENT_FOR_LLM.md        # 本文件：项目级架构导航（共享）
├─ .gitattributes                     # 既有仓库配置（共享输入，只读）
├─ 选题.docx                          # 原始项目资料（共享输入，不改）
├─ 模型模块设计要求.txt                # 模型组需求（共享输入，不改）
└─ groups/                            # 各小组资产命名空间
   └─ model_layer/                    # 当前唯一已登记的小组资产
```

设计理由：

- **避免路径争用**：通用文件名留在根目录会被多个小组同时修改；按组隔离后，各组的包名/测试/文档/构建配置互不覆盖。
- **责任清晰**：目录即写入边界，资产清单声明负责人、版本、公开入口和验证状态。
- **可独立验证**：每个组可带自己的 `pyproject.toml`、`src/`、`tests/`，不依赖其他组的内部文件或工作区临时状态。
- **LLM 可发现**：根目录本文件给全局规则；扫描 `groups/*/ASSET_MANIFEST.json` 可定位每个资产的负责组、文档和写入边界。
- **共享资料不被污染**：原始需求文档留在根目录，小组产物不反向占用根目录通用名称。

当前仓库只有 `groups/model_layer/` 一个组资产；其他小组加入时不要拷贝、覆盖或改动它。

## 2. 一个标准小组资产的布局

以模型组为参考（其他组按自己的技术栈采用相应形式，但语义项应齐全）：

```text
groups/model_layer/
├─ ASSET_MANIFEST.json           # 机器可读清单：负责人/版本/边界/入口/文档/验证
├─ OWNERS.md                     # 归属、写入边界、公开表面、变更协议
├─ README.md                     # 设计与使用总说明
├─ CHANGELOG.md                  # 版本记录
├─ pyproject.toml                # 本组可独立构建/安装的配置
├─ .gitignore                    # 仅本组子树生效的忽略规则
├─ src/model_layer/              # 唯一可导入源码（src 布局）
│  ├─ __init__.py                # 顶层公共导出
│  ├─ config.py / entities.py
│  ├─ errors.py
│  ├─ manager.py
│  └─ py.typed
├─ tests/                        # 本组测试（运行命令由清单/README 提供）
└─ docs/
   ├─ LLM_INTEGRATION.md         # 给其他小组 LLM 的契约与验收清单
   └─ SELF_AUDIT.md              # 自审计范围、证据、发现、残余风险
```

### 2.1 `ASSET_MANIFEST.json` 的定位

这是**机器优先**的入口。模型组清单目前声明：

- `owner_group`（负责小组）、`version`、`status`、`root`、`write_boundary`；
- `python.import_roots`、`public_entrypoints`、`public_methods`、`public_types`、`public_exceptions`、`public_constants`；
- `distribution`（可安装项目名、Python/依赖范围）；
- `docs`（设计、LLM 对接、自审计、归属、变更记录的真实路径）；
- `verification`（最近审计日期、测试工作目录/命令、通过数、构建与审计结论）。

其他 LLM 不要只凭目录名猜职责：**以 `ASSET_MANIFEST.json` + `OWNERS.md` 为准**。找不到清单时，先把该目录当只读待确认资产，不要写入。

### 2.2 资产归属与写入矩阵

| 位置 | 所有者/维护者 | 其他小组/其他 LLM |
|---|---|---|
| `ASSET_MANAGEMENT_FOR_LLM.md`（本文件） | 项目协调方/共享架构 | 只读；不要直接改规则或表格，反馈协调方 |
| 根目录 `.gitattributes`、`选题.docx`、`模型模块设计要求.txt` | 项目/原始输入 | 只读，不改不删不移 |
| `groups/model_layer/**` | 模型层小组 | 只读；不得改源码、测试、文档或运行时目录 |
| `groups/<其他 group_id>/**` | 该 group_id 的小组 | 仅该组可写；模型组和其他 LLM 不写 |
| 部署时 `storage_dir`（如用户数据目录） | 运行部署环境 | 不属于源码资产，不提交、不放 `groups/` |

**边界例外说明**：本文件是应用户要求放在共享根目录的项目级说明，不属于模型组代码资产，也不改变“模型组常规写入边界为 `groups/model_layer/**`”这一事实；除本文件与项目原始资料外，根目录不为模型组保留文件。

## 3. 其他 LLM 如何读取和使用模型组资产

### 3.1 最小阅读路径

1. 读本文件，确认“共享根不写、组目录只读、接口走公开入口”。
2. 读 [`groups/model_layer/ASSET_MANIFEST.json`](groups/model_layer/ASSET_MANIFEST.json) 获取当前版本、入口、文档链接、验证状态和边界。
3. 读 [`groups/model_layer/docs/LLM_INTEGRATION.md`](groups/model_layer/docs/LLM_INTEGRATION.md) 获取接口/数据/异常/验收清单——**接入代码只按这份契约写**。
4. 需要设计解释时读 [`groups/model_layer/README.md`](groups/model_layer/README.md)：数据契约、阈值公式、版本/回退/删除/重启语义。
5. 需要源码事实时看 [`groups/model_layer/src/model_layer/__init__.py`](groups/model_layer/src/model_layer/__init__.py) 的 `__all__` 及公开类/异常；不要从 `manager.py` 复制内部实现。
6. 需要证据/已知限制时读 [`groups/model_layer/docs/SELF_AUDIT.md`](groups/model_layer/docs/SELF_AUDIT.md)。

### 3.2 导入与验证（模型组示例）

包在 `groups/model_layer/src/model_layer/`，**不在仓库根直接 `import model_layer`**。任选其一：

```powershell
# 方式 A：加入 PYTHONPATH（不安装）
$env:PYTHONPATH = 'E:\sub_101\groups\model_layer\src'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -c "import model_layer; print(model_layer.__version__)"

# 方式 B：可编辑安装到已有 conda 环境（不联网装新依赖）
& 'C:\Users\ffbzl\miniconda3\python.exe' -m pip install -e 'E:\sub_101\groups\model_layer' --no-deps --no-build-isolation

# 验证本组测试（在本组目录运行；tests 会自己加入 src）
Set-Location 'E:\sub_101\groups\model_layer'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v
```

**必须使用 scikit-learn `1.9.1`**（模块启动硬校验，其他版本抛 `IncompatibleDependencyError`）；Python `>=3.11`。不要在各组自己的环境里升级 sklearn 来绕开校验。

### 3.3 模型组对外职责的一句话版本

- 模型组负责：设备签名到模型的表、训练/转正、运行时样本入集与有界滑动数据集、`readapt()` 重训、版本/回退/重启、**原始模型结果**。
- 其他组负责：特征工程/滑窗、设备台账与权限、健康度/告警等级/工单、定时调度、部署存储与跨进程互斥。

具体方法签名、返回字段、`close()`/异常/并发约束不要在这里猜——查看上面的 `LLM_INTEGRATION.md`。

## 4. 新小组加入时的做法（LLM 操作协议）

如果你属于一个新小组，并且用户明确授权你在这个共享仓库添加新资产：

1. 先确认现有 `groups/` 下没有同名目录；使用小写 snake_case 的 group_id，例如 `groups/data_ingest/`。
2. 在**自己的** `groups/<group_id>/` 内建立完整资产：至少包含 `ASSET_MANIFEST.json`、`OWNERS.md`、`README.md`、`CHANGELOG.md`、源码、测试和面向集成方的文档。
3. 清单中声明 `owner_group`、`write_boundary`（应仅覆盖自己的子树）、公开入口、依赖、验证命令和验证状态。
4. 运行时数据/模型成果/日志放在独立部署目录，不放进 `groups/`；不要修改其他小组的 `.gitignore` 或根目录配置来适配自己。
5. 若需要登记到本文件的“当前登记资产”表，请让项目协调方/该文件维护者更新，不要覆盖整份根文档。
6. 完成后运行自己组的测试并报告：负责组、目录、公开入口、测试结果、已知限制。

不要在根目录新建小组的 `pyproject.toml`/`README.md`/`tests/`，也不要把其他组的 `src` 复制到自己的包里冒充自己的实现。

**发现资产**：后续直接搜索（PowerShell）：

```powershell
Get-ChildItem 'E:\sub_101\groups' -Directory | ForEach-Object {
    $manifest = Join-Path $_.FullName 'ASSET_MANIFEST.json'
    if (Test-Path -LiteralPath $manifest) { $manifest }
}
```

清单里的 `owner_group` / `write_boundary` / `docs` 优先于本文件的概览表；若概览表与清单不一致，以清单为准并通知协调方更新本文件。

## 5. 变更管理与 LLM 行为规范

### 5.1 对其他组资产（尤其模型组）

- **禁止**：直接编辑 `groups/model_layer/**`、绕过 `ModelManager` 调内部方法、手改 `registry.json`、移动成果或改 `.joblib`。
- 需要新字段/新方法/行为调整时，按 [`groups/model_layer/docs/LLM_INTEGRATION.md`](groups/model_layer/docs/LLM_INTEGRATION.md) 的“变更请求模板”记录：场景、接口/字段、阻塞、输入输出样例、兼容性影响、时间。
- 可以**在自己的组目录**写适配器/防腐层，用模型组公开 API 调用；不要把适配代码提交到模型组目录。

### 5.2 在自己负责的组内修改时

1. 先读本组 `ASSET_MANIFEST.json`、`OWNERS.md`、`README.md`、相关测试。
2. 将改动限制在 `write_boundary` 内；不顺手改别人的目录和共享输入。
3. 行为变更同步更新：实现、测试、接口文档；不兼容变更要明确说明并升版。
4. 更新 `CHANGELOG.md`、清单里的版本/验证状态/测试数，必要时更新 `docs/SELF_AUDIT.md`。
5. 运行该组测试/构建并报告退出码；清理 `__pycache__`、`build/`、`*.egg-info/`、运行时暂存文件，不把生成物留在仓库。
6. 如果工作区是多人共用，注意先 `git status` 查看已有未提交文件；不要覆盖/回滚他人的未提交改动，不要擅自提交或推送其他组的文件。

## 6. 当前已登记资产

| group_id | 资产 | 负责小组 | 位置 | 版本 | 状态 | 对接入口 |
|---|---|---|---|---|---|---|
| `model_layer` | 实验室设备异常检测模型底层（scikit-learn 1.9.1 孤立森林；24h 自动转正、模型级训练期异常报告/拟合假设、反馈微调、运行时样本入有界滑动集、`readapt` 重训） | 模型层小组 | `groups/model_layer/` | `0.3.0`（feature revision 2026-12-31） | `ready_for_integration`（自审计通过；57 tests） | [`docs/LLM_INTEGRATION.md`](groups/model_layer/docs/LLM_INTEGRATION.md) |

截至 2026-12-25，`groups/` 下只有 `model_layer/`。版本/测试数等实时事实请以 `ASSET_MANIFEST.json` 和 `CHANGELOG.md` 为准，不要只依赖本表。

## 7. 文档层次与冲突处理

对模型组，优先级从高到低：

1. **源码的顶层公开导出 + 可执行测试**：实际行为的事实基础；
2. **`ASSET_MANIFEST.json`**：资产版本、边界、公开符号和文档路径的机器清单；
3. **`OWNERS.md`**：谁可以写、公开/私有边界、变更协议；
4. **`docs/LLM_INTEGRATION.md`**：外部集成契约与验收步骤；
5. **`README.md`**：设计解释和背景；
6. **`CHANGELOG.md` / `docs/SELF_AUDIT.md`**：历史与审计证据。

如果两份文档对同一接口的约束不一致：**停止据此写集成代码**，以公开源码/测试核实，并把不一致报告给该资产所有者。自审计报告只证明其声明范围内的正确性；不表示真实数据的异常检测统计效果已经验证。

## 8. 常见反模式（LLM 尤其容易犯）

- 在根目录写 `model_layer/`、`src/`、`tests/`、`README.md`，把共享根当自己的项目目录。
- 以为根目录天然可 import `model_layer`：必须安装包或加入 `groups/model_layer/src` 到导入路径。
- 抄 `manager.py` 内部实现/私有字段到自己的模块，而不是调用公开的 `ModelManager`。
- 把模型组文档里的示例当作可改写的共享文件：示例目录归读取方自己，模型组源码只读。
- 修改模型组的测试/README 来“修复”集成失败；应改自己的适配器或提交变更请求。
- 将 `storage_dir` 指向 `groups/model_layer/` 或仓库任意受版本控制目录；运行时数据不应在源码资产里。
- 多进程/多 worker 各自 `ModelManager(storage_dir)` 写同一目录（跨进程无锁；同进程重复构造也会抛 `ModelManagerAlreadyOpenError`）。
- 把 `anomaly_score` 当概率、用 sklearn `predict()` 重算异常判定，或在模型层之外实现健康度公式后声称是模型组输出。
- 把本组源码/README 中引用其他组的文件当作可随意修改的公共资产。

## 9. LLM 开工前检查清单

- [ ] 我已确认仓库根是共享区，不在此创建本组通用文件。
- [ ] 我已找到目标资产清单 `groups/<id>/ASSET_MANIFEST.json`，读清 `owner_group` 与 `write_boundary`。
- [ ] 我读的是该资产自己的接入文档；对模型组，已读 `docs/LLM_INTEGRATION.md` 与必要的 `README.md`。
- [ ] 我的写入只在被授权的小组目录内；对其他组只读，不直接改其源码/测试/内部存储。
- [ ] 我使用公开导出与公开方法，不依赖下划线成员或内部 registry 布局。
- [ ] 我使用正确的环境/依赖（模型组要求 Python >=3.11 且 scikit-learn==1.9.1）。
- [ ] 我用隔离的部署数据目录跑过接入样例/测试，不在仓库内生成运行时数据。
- [ ] 涉及行为变更时，我更新了清单/CHANGELOG/文档并报告了验证结果；需要别人改的，提交了变更请求。

## 10. 快速链接

- [模型层小组资产清单](groups/model_layer/ASSET_MANIFEST.json)
- [模型层归属与变更规则](groups/model_layer/OWNERS.md)
- [模型层设计/使用说明](groups/model_layer/README.md)
- [其他小组 LLM 对接/开发文档](groups/model_layer/docs/LLM_INTEGRATION.md)
- [模型层自审计报告](groups/model_layer/docs/SELF_AUDIT.md)
- [模型层版本记录](groups/model_layer/CHANGELOG.md)

> 本文件是项目级共享导航；小组具体实现与运行约束以对应清单/接口文档为准。修改本文件前先得到项目协调方授权，不要因“顺手改文档”越界。
