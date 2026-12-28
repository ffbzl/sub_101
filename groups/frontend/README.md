# 衡析 · 实验室设备异常监测平台（前端模块）

> **资产归属**：前端小组　|　**版本**：`0.1.0`　|　**验证日期**：2026-12-28  
> **唯一源码边界**：`groups/frontend/**`；按用户要求生成的启动器位于项目根目录 [`LabMonitor.exe`](../../LabMonitor.exe)。  
> **只读依赖**：`groups/model_layer`（`0.1.1`）、`groups/data_acquisition`（`0.1.0`）；本组未修改它们。

![监测总览](docs/screenshots/06-overview.png)

## 1. 定位与边界

本模块是“**用户操作前端**”：从模型模块获取信息，并让有权限的用户调用模型公开接口；同时把数据获取模块的公开采样控制面呈现在浏览器里。

实现**只**覆盖：

- 身份选择 / 登录 / 注册（本机保存，暂不实现密码）、操作留痕；
- 系统管理员、实验室管理员、维修人员三类身份及权限边界；
- 监测总览、模型管理、数据接入、监测分析、数据集与来源五个工作区；
- 退出登录时询问是否同时关闭后台“模型模块进程”和“数据获取进程”，以及后台服务管理；
- 根目录 `LabMonitor.exe` 一键启动服务并打开默认浏览器。

**不实现**设备台账、健康度评分、告警分级推送、工单/维修/维保或报表审批；不伪造这些数据。异常判定、阈值、污染率、模型版本均为模型模块原始输出；“异常候选”只是数据获取层的输入来源，不等同于模型判异。

## 2. 一键启动

双击项目文件夹根目录的 **[LabMonitor.exe](../../LabMonitor.exe)**。

启动器会：

1. 检查 `http://127.0.0.1:8770` 是否已有本平台网关；若已运行则直接打开浏览器并退出（复用同一实例，不重复启动写者）。
2. 否则自动寻找兼容 Python：`LAB_MONITOR_PYTHON` → 项目内 `runtime/` → `CONDA_PREFIX` → 常见 conda 路径 → `PATH`；并验证 Python ≥ 3.11 且 `scikit-learn == 1.9.1` 可导入。
3. 隐藏启动网关（`python -m frontend --port 8770`），等待 `/api/health` 通过后打开默认浏览器。
4. 网关在后台依次唤起两个独立宿主进程：`model_host` 与 `acquisition_host`；网页会显示“启动中”，就绪后自动变为“运行中”。

**当前环境不需要额外打包**：`LabMonitor.exe` 是轻量 C# 网页启动器，实际服务使用本机已装好的 conda Python 3.12.2 + scikit-learn 1.9.1（numpy 2.5.5、joblib 1.6.0）。若换一台机器，请保证该环境满足要求，或把 Python 运行时放在 `runtime/` 并用 `LAB_MONITOR_PYTHON` 指向其 `python.exe`。

可选环境变量：

| 变量 | 作用 |
|---|---|
| `LAB_MONITOR_PYTHON` | 指定要探测/使用的 `python.exe` |
| `LAB_MONITOR_HOME` | 覆盖运行时数据目录（测试或多实例验收时有用） |
| `LAB_MONITOR_PORT` | 覆盖默认网关端口 `8770`（启动器与网关同时读取） |
| `LAB_MONITOR_NO_BROWSER=1` | 自动化验收时不打开浏览器 |

默认运行时数据目录在仓库外：`%LOCALAPPDATA%\LabMonitorData\frontend`。包含 `users.json`、`audit.jsonl`、`gateway.json`、`logs/` 与 `model_store/`（模型层公开存储目录），不会写入 `groups/`。

## 3. 身份与权限

入口页提供三类身份卡片、登录与注册；**不设置密码**。注册只在本机 `users.json` 保存姓名、工号、角色、可选部门和创建时间。登录时选择对应身份下的本机账号即可进入。

| 能力 | 系统管理员 | 实验室管理员 | 维修人员 |
|---|:---:|:---:|:---:|
| 查看运行中模型、现存成果与原始监测事件 | ✓ | ✓ | ✓ |
| 查看训练中模型列表 | ✓ | ✓ | — |
| 转正模型 | ✓ | ✓ | — |
| 再适应阈值（只重算，不重拟合） | ✓ | ✓ | — |
| 回退 / 切换现存模型版本 | ✓ | ✓ | — |
| 启动/停止数据流、调整间隔、暂停/恢复、注入异常候选 | ✓ | ✓ | — |
| 启动/停止后台进程 | ✓ | ✓ | — |
| 查看操作留痕、停止整个平台 | ✓ | — | — |

说明：当前是本地演示阶段的身份模型，不提供密码、密码找回、密码强度或真实多用户安全保证；它用于把前端权限边界落到网关层，而不是替代生产身份系统。权限判定始终在后端 API 完成，前端的只读隐藏只是体验层。

## 4. 工作区页面

| 页面 | 内容 |
|---|---|
| **监测总览** `#/overview` | 模型/数据管道状态、运行中模型、活动流、事件计数、异常分数 × 当时阈值折线、结果构成环图、最近事件与数据流快照 |
| **模型管理** `#/models` | 设备-模型清单与搜索/状态筛选；当前阈值、污染率、校准样本、激活版本；成果版本表；转正、再适应阈值、切换版本；训练中/成果缺失状态提示 |
| **数据接入** `#/acquisition` | 正常样本间隔、暂停/恢复、立即注入异常候选；选择预保存数据配置并启动/停止设备输入流；每条流的事件与错误计数；最近事件；可追溯来源图例 |
| **监测分析** `#/analytics` | 设备、输入来源、判定结果、时间线范围筛选；异常分数与逐事件阈值、分数直方图、结果环图、输入候选 × 原始判定矩阵、完整事件明细、CSV 导出 |
| **数据集与来源** `#/datasets` | 三份预保存数据配置、通道与特征口径、源异常/合成扰动标识、来源 URL、许可与展开通道清单 |
| **后台服务**（侧栏入口） | 两个宿主的状态/PID/版本/错误摘要与运行数据目录；启动缺失服务、停止全部宿主、系统管理员查看最近操作留痕、停止整个平台 |

截图与操作路径见 [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)。

### 可视化口径

- `anomaly_score` 是原始连续值，可能为负，**不是概率**；判异以模型返回的 `is_anomaly` 与当时版本的 `threshold` 为准。
- 阈值线按每条事件当时的阈值连接，因此再适应或回退后会随版本变化；不会画一条固定水平线。
- 结果分为“模型判常 / 模型判异 / 训练接收 / 调用失败”，四者互斥；训练接收和失败不计入模型正常判定。
- 界面不计算健康度、告警等级或工单；分析页的“判异率”仅是按原始预测事件做的描述性统计，不是检出率或误报率评估。

## 5. 退出与后台进程

点击侧栏用户区退出按钮会弹出确认框，**逐项询问**：

- 同时关闭模型模块进程；
- 同时关闭数据获取模块进程。

默认两项勾选；不勾任何一项仅退出登录，两个宿主继续运行，下次登录可接着使用已有模型和数据流。若只关闭模型进程而保留数据获取进程，后者下一次采样会如实记录失败事件（不会伪装成正常）。退出成功后会清除本页 Cookie，但服务端会话在撤销后即失效，旧会话不能继续调用 API。

重新登录后，管理员可在侧栏“后台服务”里重新启动缺失宿主；系统管理员还可“停止整个平台”，同时关闭前端网关与两个宿主。`LabMonitor.exe` 再次运行即可重新启动。

## 6. 对接架构

```text
浏览器（原生 ES Modules + SVG 图表，无外部 CDN）
        │ 仅 http://127.0.0.1:8770，Cookie + CSRF
        ▼
前端网关 frontend/__main__.py + app.py
  ├─ 本机用户 / 内存会话 / 角色权限 / 审计 / 静态文件与 API
  ├─ 私有回环 RPC + 启动级随机令牌 ──► 模型模块进程 model_host
  │                                      └─ model_layer.ModelManager（唯一写者）
  └─ 私有回环 RPC + 启动级随机令牌 ──► 数据获取进程 acquisition_host
                                         ├─ DatasetCatalog + AcquisitionEngine（嵌入式 ticker）
                                         └─ RemoteModelPort.process() ──► model_host /rpc/process
```

- **不使用**数据获取模块的独立调试服务来承载生产控制面：那会独占 `ModelManager`，导致前端无法在同一写者上做模型管理。
- 数据获取宿主只在自身进程内使用数据获取模块的**公开** `AcquisitionEngine`、`DatasetCatalog`；其 `model_port` 只实现 `process(signature, features)` 并转发到模型宿主，不绕过模型层。
- 模型宿主只调用 `model_layer` 顶层公开的 `ModelManager` 方法（查询、转正、再适应、回退、`process`、`close`）；不读取/写入 `registry.json`、`artifacts/` 或 `training/`。
- 两个宿主仅在 `127.0.0.1` 的网关生命周期内有效端口监听，必须携带网关生成的随机令牌；对浏览器不暴露内部令牌或端口。网关异常退出时宿主子进程会因父进程 stdin 管道关闭而自行退出，避免留下重复模型写者。
- 更详细的设计与边界见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)，接口见 [`docs/API.md`](docs/API.md)。

## 7. 目录结构

```text
groups/frontend/
├─ ASSET_MANIFEST.json            # 机器可读资产清单
├─ OWNERS.md / README.md / CHANGELOG.md / .gitignore
├─ src/frontend/
│  ├─ __main__.py                 # 网关 HTTP 服务器与静态资源
│  ├─ app.py                      # 路由、角色权限、CSRF、错误映射
│  ├─ auth.py / roles.py / audit.py
│  ├─ service_manager.py          # 两个宿主的生命周期与私有 RPC 调用
│  ├─ http_utils.py / paths.py / runtime.py
│  └─ adapters/
│     ├─ base.py                  # 令牌保护的私有回环 JSON 服务器
│     ├─ model_host.py            # 模型公开接口宿主
│     └─ acquisition_host.py      # 数据获取嵌入式引擎宿主
├─ web/                           # index.html, styles.css, js/...（无构建步骤）
├─ launcher/LabMonitorLauncher.cs # C# 启动器源码
├─ scripts/build_exe.ps1          # 用 .NET Framework csc 编译根目录 exe
├─ tests/                         # Python 集成测试、Node 单测、Chrome E2E
└─ docs/                          # 架构、API、用户指南、自审计、截图
```

项目根目录另有：`LabMonitor.exe`（本组按用户要求放置的唯一根目录构建产物）。

## 8. 开发方式

不需要安装前端第三方运行时依赖或构建工具，直接启动网关即可：

```powershell
$env:PYTHONPATH = 'E:\sub_101\groups\frontend\src'
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m frontend --port 8770 --open
```

`--data-dir` 可覆盖数据目录；`--no-services` 仅用于快速验证身份与静态界面（不推荐日常使用）。不要直接向 `storage_dir` 同时运行第二个模型写者。

重新编译启动器：

```powershell
& 'E:\sub_101\groups\frontend\scripts\build_exe.ps1'
```

## 9. 验证

测试工作目录为 `E:\sub_101\groups\frontend`。

```powershell
# Python 网关/权限 + 真实模块端到端（会实际启动子进程，全部在临时目录）
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 -m unittest discover -s tests -v

# 前端纯函数与 SVG 图表单测（无需浏览器）
node --test tests/utils.test.mjs

# 浏览器端到端（需要全新运行目录、已启动的本机网关与 Chrome）
cd tests
npm install
cd ..
# 另开一个干净网关，例如：
# $env:LAB_MONITOR_HOME = "$env:TEMP\lab-monitor-e2e-fresh"; $env:LAB_MONITOR_NO_BROWSER='1'; Start-Process 'E:\sub_101\LabMonitor.exe'
cd tests
npm run test:e2e
```

2026-12-28 最近一次完整验收结果：

- Python `unittest`：**7 项通过**（6 项身份/权限/静态安全检查 + 1 项真实模型/数据获取端到端）；
- Node 单测：**5 项通过**；
- Chrome E2E（1440×1000）：**15 项通过**，并生成 `docs/screenshots/01-auth.png` … `12-stopped.png`；
- 移动端 Chrome 390×844：身份入口、总览、模型管理、数据接入、数据集与来源无页面横向溢出；侧栏抽屉可正常展开（0px 起点）；
- `LabMonitor.exe` 实际启动：健康检查通过；首次启动约 **4.6 s** 到达网关健康检查就绪，第二次运行约 **1.0 s** 且不重复启动网关；
- 完整流程截图与细节见 [`docs/SELF_AUDIT.md`](docs/SELF_AUDIT.md)。

## 10. 已知限制

- 本机身份无密码，只适用于开发/演示；任何能访问本机文件或进程的人都能修改本机身份，不应当作生产鉴权。
- 网关只监听回环地址；不要把端口暴露到外网，也不要在不可信多用户主机上运行。
- `LabMonitor.exe` 依赖本机 Python 与 scikit-learn 1.9.1；不是自带 Python 的独立安装包。
- 数据获取模块的配置固定为三份预保存数据；事件历史保存在数据获取宿主内存中（最多 200 条），宿主重启后清空事件与活动输入流；模型成果、训练缓冲、本机身份与操作留痕在磁盘保留。
- 模型创建配置使用模型模块默认 `ModelConfig()`；界面不提供孤立森林超参数调优（模型层只读，属于其他模块）。
- 不实现健康度、告警推送、工单/维修/维保；不提供定时再适应调度（可按需要作为后续集成工作）。
- 浏览器关闭或标签页关闭不会自动停止后台；停止平台请用系统管理员的“停止整个平台”或退出时勾选关闭宿主，或结束本机网关进程。
- 本机多浏览器/多标签页共享同一组后台宿主；同一时刻对模型写操作由网关闭环请求线程与模型层内部锁串行化，但没有多租户隔离。
