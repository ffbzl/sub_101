# 衡析 · 实验室设备异常监测平台（前端模块）

> **资产归属**：前端小组　|　**版本**：`0.6.0`　|　**验证日期**：2026-12-31  
> **唯一源码边界**：`groups/frontend/**`；按用户要求生成的启动器位于项目根目录 [`LabMonitor.exe`](../../LabMonitor.exe)。  
> **只读依赖**：`groups/model_layer`（`0.3.0`，功能修订 `2026-12-31`）、`groups/data_acquisition`（`0.1.0`，随机异常生成修订 `2026-12-31`）、`groups/work_order`（`0.1.0`）；本组未修改它们。

![监测总览](docs/screenshots/06-overview.png)

## 1. 定位与边界

本模块是“**用户操作前端**”：从模型模块获取信息，并让有权限的用户调用模型公开接口；把数据获取模块的公开采样控制面呈现在浏览器里；并在网关内嵌入 `work_order` 模块，统一承载设备健康、告警、维修工单、维修团队、统计与站内通知。

实现**只**覆盖：

- 身份选择 / 登录 / 注册（本机保存，暂不实现密码）、操作留痕；
- 系统管理员、实验室管理员、维修人员三类身份及权限边界；
- 监测总览、模型管理、数据接入、监测分析、工单与维修、数据集与来源六个工作区，以及全局站内通知入口；
- 通过只读依赖 `work_order 0.1.0` 整合设备健康度、告警分级与流转、维修工单、检修记录/备件更换、维修人员名册、通知和统计；计算与状态机均由工单模块负责，前端不重算业务规则；
- 适配模型层 `0.3.0` 的 24 小时自动转正（懒触发）、**模型级训练期异常报告**、**运行时样本入有界滑动训练集**、**再适应重新训练**和预测反馈微调；训练期报错不再选择或标记具体异常样本（报告后按“训练例中有异常值”拟合，未报告按“训练例为纯正常值”拟合）；展示转正期限/来源、拟合依据、反馈次数以及 `dataset_samples`/`dataset_capacity`/`dataset_evicted`/`pending_training_samples`，并在训练回执/模型详情提供“报告训练期异常”，在预测事件提供“正常值报错 / 异常漏报”按钮；
- 在“工单与维修”每条告警卡上提供管理员快捷入口“报告误判”：前端网关保存“告警 → 触发它的模型样本”关联（侧边文件 `alert_feedback_links.json`），直接调用模型层 `false_positive` 反馈；模型层判定样本不可反馈时按钮显示“暂无可反馈样本”，不会借用其他样本；
- “立刻注入一条异常数据”按钮每次只注入**一条**异常数据：数据集有标注时由数据获取模块选取一条已标注异常窗（`source_anomaly`）；无标注时由数据获取模块的随机生成脚本/函数生成一条异常数据（`random_generated_anomaly`）。网关不再围绕模型判异结果自动重试，如实展示模型原始判定与训练期/模型失败结果；未判异不伪造告警；
- 数据集与来源页面动态展示数据获取模块当前的 **5 个**预置配置（新增两台 Revco 超低温冰箱；4 个实验室设备 + 1 个泛机械设备）；
- 退出登录时询问是否同时关闭后台“模型模块进程”和“数据获取进程”，以及后台服务管理；
- 根目录 `LabMonitor.exe` 一键启动服务并打开默认浏览器。

**不实现**设备台账、独立维保计划、备件库存/成本、报表审批或生产鉴权；这些仍属于其他小组或后续范围。工单中的“备件更换”只是维修记录登记，不扣库存。异常判定、阈值、污染率、模型版本均为模型模块原始输出；“异常候选”只是数据获取层的输入来源，不等同于模型判异。健康度、告警等级、SLA 与工单状态全部来自 `work_order` 公开 DTO，不由前端改写。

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

默认运行时数据目录在仓库外：`%LOCALAPPDATA%\LabMonitorData\frontend`。包含 `users.json`、`audit.jsonl`、`gateway.json`、`logs/`、`model_store/`（模型层公开存储目录）、`work_order/store.json`（工单模块公开存储目录）与 `alert_feedback_links.json`（前端维护的告警→模型样本侧边关联），不会写入 `groups/`。

## 3. 身份与权限

入口页提供三类身份卡片、登录与注册；**不设置密码**。注册只在本机 `users.json` 保存姓名、工号、角色、可选部门和创建时间。登录时选择对应身份下的本机账号即可进入。

| 能力 | 系统管理员 | 实验室管理员 | 维修人员 |
|---|:---:|:---:|:---:|
| 查看运行中模型、现存成果与原始监测事件 | ✓ | ✓ | ✓ |
| 查看训练中模型列表 | ✓ | ✓ | — |
| 转正模型 | ✓ | ✓ | — |
| 再适应（在最新滑动训练集上重新训练并保存新版本） | ✓ | ✓ | — |
| 回退 / 切换现存模型版本 | ✓ | ✓ | — |
| 报告训练期设备异常（模型级，不标记具体样本）、对预测或告警提交“正常值报错 / 异常漏报”反馈 | ✓ | ✓ | — |
| 启动/停止数据流、调整间隔、暂停/恢复、立刻注入一条异常数据（不自动重试） | ✓ | ✓ | — |
| 启动/停止后台进程 | ✓ | ✓ | — |
| 查看操作留痕、停止整个平台 | ✓ | — | — |
| 查看设备健康、告警、工单、维修团队、统计与通知 | ✓ | ✓ | ✓ |
| 确认/分派/解决/忽略告警、手工建单/派工/退回/取消/验收、维护人员名册 | ✓ | ✓ | — |
| 自领工单、受理、完成报工 | — | — | ✓ |
| 添加检修记录/备件更换 | ✓（非终态及待验收） | ✓（非终态及待验收） | ✓（仅本人负责且处理中的工单） |

说明：当前是本地演示阶段的身份模型，不提供密码、密码找回、密码强度或真实多用户安全保证；它用于把前端权限边界落到网关层，而不是替代生产身份系统。权限判定始终在后端 API 完成，前端的只读隐藏只是体验层。

工单相关权限由 `work_order.permissions_for_role` 统一给出，经 `/api/work-orders/meta` 提供给页面；网关在进入每条路由前再次校验。维修人员账号由前端身份注册后，管理员需在“工单与维修 → 维修团队”中按同一工号登记入名册，才能自领/受理/完成工单；仅注册本机身份不会自动进入名册。

模型生命周期之外的反馈权限为 `models.training_anomaly` 与 `models.fine_tune`，仅系统管理员和实验室管理员拥有；维修人员可查看元数据和原始事件，但不会看到反馈按钮，对应 API 返回 403。

## 4. 工作区页面

| 页面 | 内容 |
|---|---|
| **监测总览** `#/overview` | 模型/数据管道状态、运行中模型、活动流、事件计数、异常分数 × 当时阈值折线、结果构成环图、最近事件与数据流快照 |
| **模型管理** `#/models` | 设备-模型清单与搜索/状态筛选；当前阈值、污染率、滑动训练集样本/容量/累计淘汰/待再训练量、激活版本、拟合依据；成果版本表；转正、报告训练期异常、再适应（重新训练）、切换版本；训练中模型的 24 小时自动转正期限/倒计时、转正来源、训练期异常报告状态与反馈次数；训练中/成果缺失状态提示 |
| **数据接入** `#/acquisition` | 正常样本间隔、暂停/恢复、“立刻注入一条异常数据”（每次只送一条：有标注选已标注异常窗，无标注随机生成）；选择预保存数据配置并启动/停止设备输入流；每条流的事件与错误计数；最近事件与管理员可用的“报告训练期异常 / 正常值报错 / 异常漏报”按钮；可追溯来源图例 |
| **监测分析** `#/analytics` | 设备、输入来源、判定结果、时间线范围筛选；异常分数与逐事件阈值、分数直方图、结果环图、输入候选 × 原始判定矩阵、完整事件明细与模型反馈列、CSV 导出 |
| **工单与维修** `#/workorders` | 五个标签页：设备健康（健康分/等级/模型状态/过期原因/告警与工单预览）、告警中心（每条告警可“报告误判”；筛选、确认、分派、解决、忽略、转工单与历史时间线）、维修工单（建单、派工、自领、受理、检修记录/备件、完成报工、退回、验收、取消）、维修团队（名册与负载）、维修统计（MTTR、响应、分布、备件用量、设备故障）。通知铃铛在顶栏显示未读数，可单条或全部标为已读 |
| **数据集与来源** `#/datasets` | 当前 5 份预保存数据配置（4 个实验室设备 + 1 个泛机械设备，含两台超低温冰箱）、通道与特征口径、源标注异常窗/随机生成异常数据标识、来源 URL、许可与展开通道清单 |
| **后台服务**（侧栏入口） | 两个宿主的状态/PID/版本/错误摘要与运行数据目录；启动缺失服务、停止全部宿主、系统管理员查看最近操作留痕、停止整个平台 |

截图与操作路径见 [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)。

### 可视化口径

- `anomaly_score` 是原始连续值，可能为负，**不是概率**；判异以模型返回的 `is_anomaly` 与当时版本的 `threshold` 为准。
- 阈值线按每条事件当时的阈值连接，因此再适应或回退后会随版本变化；不会画一条固定水平线。
- 结果分为“模型判常 / 模型判异 / 训练接收 / 调用失败”，四者互斥；训练接收和失败不计入模型正常判定。
- 总览与分析页仍只展示原始模型结果；健康度、告警等级与工单状态在“工单与维修”中由 `work_order` 计算和流转。分析页的“判异率”仅是按原始预测事件做的描述性统计，不是检出率或误报率评估。

### 模型转正与反馈口径

- **24 小时自动转正**：训练模型首次接收数据后 `auto_promote_at = created_at + 86400s`。模型层没有后台线程，到期后由下一次模型初始化、查询或输入触发自动拟合转正（`promotion_mode="auto_24h"`）；此前管理员手动转正记为 `manual`。前端只展示后端时间与剩余秒数，不自行判定或提前改写状态。
- **训练期模型级报错**：管理员可在“数据接入”或“监测分析”的训练回执上点击“报告训练期异常”，或在“模型管理”的训练模型详情中报告。请求只传 `signature`，不选择/不标记具体异常样本；报告只设置模型级 `dataset_has_anomalies=true` 并保存 `fit_mode="contains_anomalies"`，不暂停/不重置 24 小时期限，重复报告幂等。转正时按“训练例中有异常值”使用全部样本拟合森林并以配置污染率取历史分数高分位阈值；未报告时按“训练例为纯正常值”拟合，阈值严格高于全部训练样本分数（训练样本全部判常）。`fit_mode` 随成果保存，供版本表显示。
- **预测反馈微调**：“正常值报错”对应 `false_positive`，抬高阈值到该样本分数之上；“异常漏报”对应 `false_negative`，降低阈值到该样本分数。二者只调整阈值、不重新拟合森林；每次调用都会保存一个新版本（`applied=false` 也会生成版本），旧版本可回退。
- **样本引用窗口**：反馈以模型回执中的 `sample_id` 原样定位，训练样本 ID 转正后仍可用；近期预测样本由模型层有界持久查找表保存（默认每模型 512 条，FIFO）。过期/未知 ID 返回 404 `unknown_sample_error`，不会误套到其他样本。
- **不可用降级**：若模型层预测反馈查找表损坏或不可写，预测仍正常返回，`feedback_available=false`、`sample_id=null`；页面提示“反馈暂不可用”并隐藏反馈按钮。
- **告警快捷反馈**：网关同步公开数据获取事件时，若工单模块返回的观察结果关联了告警，就记录该观察 `index` 对应的模型 `sample_id` 到 `alert_feedback_links.json`（按告警 id）。告警列表、详情和设备状态中的告警 DTO 由前端附加 `model_feedback` 引用；管理员点击“报告误判”等同提交该样本的 `false_positive`，不会借用别的样本，也不会改写工单模块存储。告警原有状态不受反馈影响，仍需按正常流程确认/解决/转单。
- **单次异常注入**：`POST /api/acquisition/inject` 每次请求只调用一次公开 `inject_anomaly` 并保存一条事件，不再提供/执行 `ensure_anomaly` 式重试（旧客户端附带的该字段被忽略）。数据集有标注时事件 `provenance="source_anomaly"`、`source_label=1`；无标注时 `provenance="random_generated_anomaly"`、`source_label=null`（由数据获取层的随机生成脚本/函数生成一份异常数据）。响应仍返回 `{event, attempts:1, event_ids:[id], effective, reason}`：只有模型返回 `is_anomaly=true` 才设置 `effective=true,reason="anomaly_detected"`；训练期、模型调用失败或模型判常会如实返回 `reason`，不会伪造告警。注入后网关立即尝试一次工单历史同步，使告警及快捷反馈引用立即可见。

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
  ├─ WorkOrderSystem（唯一写者，work_order 0.1.0，持久化 <data_dir>/work_order/store.json）
  │    ├─ RpcModelStateSource ──► model_host  GET /models（只读）
  │    ├─ RpcAcquisitionSource ─► acquisition_host GET /history（只读）
  │    └─ alert_feedback_links.json（告警→模型 sample_id 侧边关联）
  ├─ 私有回环 RPC + 启动级随机令牌 ──► 模型模块进程 model_host
  │                                      ├─ model_layer.ModelManager（唯一写者）
  │                                      └─ /rpc/fine-tune、/rpc/declare-training-error 等公开方法白名单
  └─ 私有回环 RPC + 启动级随机令牌 ──► 数据获取进程 acquisition_host
                                         ├─ DatasetCatalog + AcquisitionEngine（嵌入式 ticker）
                                         └─ RemoteModelPort.process() ──► model_host /rpc/process
```

- **不使用**数据获取模块的独立调试服务来承载生产控制面：那会独占 `ModelManager`，导致前端无法在同一写者上做模型管理。
- 数据获取宿主只在自身进程内使用数据获取模块的**公开** `AcquisitionEngine`、`DatasetCatalog`；其 `model_port` 只实现 `process(signature, features)` 并转发到模型宿主，不绕过模型层。
- 模型宿主只调用 `model_layer` 顶层公开的 `ModelManager` 方法（查询、转正、再适应、回退、`fine_tune`、`declare_training_error`、`process`、`close`）；不读取/写入 `registry.json`、`artifacts/`、`training/` 或 `feedback/`。`/health` 通过 `hasattr`/能力探测返回 `auto_promote_24h`、`training_anomaly`、`feedback_fine_tune` 能力标记，供 `/api/system/processes` 的 `runtime.model_capabilities` 使用。
- 两个宿主仅在 `127.0.0.1` 的网关生命周期内有效端口监听，必须携带网关生成的随机令牌；对浏览器不暴露内部令牌或端口。网关异常退出时宿主子进程会因父进程 stdin 管道关闭而自行退出，避免留下重复模型写者。
- 网关是 `WorkOrderSystem` 的唯一写者；模型状态通过现有模型宿主 `/models` RPC 只读获取，数据获取历史通过现有数据获取宿主 `/history` RPC 只读获取，不新建第二个 `ModelManager` / `AcquisitionEngine`。后台线程约每 1 秒幂等同步一次历史，主要读接口前也会即时同步；同步逐条调用 `work_order` 公开 `ingest_acquisition_event` 以捕获告警→模型样本引用，工单存储仍只由 `WorkOrderSystem` 写入；模型宿主离线时状态接口返回 503，告警/工单等其他接口仍可用。
- 工单模块的写操作和失败的写尝试都写入网关既有 `audit.jsonl`；业务历史另由 `work_order` 保存在 DTO 的 `history` 中。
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
│  ├─ work_order_api.py           # work_order 适配、HTTP 路由、权限/审计/错误映射
│  ├─ http_utils.py / paths.py / runtime.py
│  └─ adapters/
│     ├─ base.py                  # 令牌保护的私有回环 JSON 服务器
│     ├─ model_host.py            # 模型公开接口宿主
│     └─ acquisition_host.py      # 数据获取嵌入式引擎宿主
├─ web/                           # index.html, styles.css, js/...（无构建步骤）
│  ├─ js/pages/workorders.js      # 工单与维修五标签页 + 站内通知弹窗
│  └─ js/model_feedback.js        # 训练异常/预测反馈按钮与确认流程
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

`--data-dir` 可覆盖数据目录；`--no-services` 仅用于快速验证身份与静态界面（不推荐日常使用）。不要直接向同一数据目录同时运行第二个模型写者或工单写者（第二个网关）。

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

# 工单与维修浏览器验收（脚本自行创建全新临时运行目录）
cd ..
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 tests/run_workorders_e2e.py

# 模型新功能浏览器验收（脚本自行创建全新临时运行目录）
& 'C:\Users\ffbzl\miniconda3\python.exe' -X utf8 tests/run_model_features_e2e.py
```

2026-12-29 最近一次完整验收结果：

- Python `unittest`：**11 项通过**（6 项身份/权限/静态安全检查 + 1 项真实模型/数据获取端到端 + 2 项模型新功能集成 + 1 项工单/告警/维修/健康度全链路集成 + 1 项告警快捷反馈/注入重试/重启持久化）；
- Node 单测：**6 项通过**；
- 主流程 Chrome E2E（1440×1000）：**15 项通过**，并生成 `docs/screenshots/01-auth.png` … `12-stopped.png`；
- 工单 Chrome E2E（1440×1000）：**8 项通过**，覆盖管理员/维修人员两种身份、真实模型预测触发的告警和工单，以及告警卡“报告误判”的界面提交，生成 `docs/screenshots/13-workorders-health.png` … `16-workorders-stats.png`；
- 模型新功能 Chrome E2E（1440×1000）：**8 项通过**，覆盖训练异常声明、24 小时期限展示、两类反馈与版本化成果，生成 `docs/screenshots/17-model-training-feedback.png`、`18-model-feedback-applied.png`；
- 移动端 Chrome 390×844：工单与维修五个标签页、模型管理的新字段、数据接入的模型反馈按钮、监测分析的反馈列与 5 个数据集卡片均无页面横向溢出（`scrollWidth == innerWidth == 390`）；身份入口与总览既有检查保持通过；
- `LabMonitor.exe` 实际启动：健康检查通过；首次启动约 **4.6 s** 到达网关健康检查就绪，第二次运行约 **1.0 s** 且不重复启动网关；
- 完整流程截图与细节见 [`docs/SELF_AUDIT.md`](docs/SELF_AUDIT.md)。

## 10. 已知限制

- 本机身份无密码，只适用于开发/演示；任何能访问本机文件或进程的人都能修改本机身份，不应当作生产鉴权。
- 网关只监听回环地址；不要把端口暴露到外网，也不要在不可信多用户主机上运行。
- `LabMonitor.exe` 依赖本机 Python 与 scikit-learn 1.9.1；不是自带 Python 的独立安装包。
- 数据获取模块当前提供 5 份预保存数据（4 个实验室设备 + 1 个泛机械设备，含两台超低温冰箱；以模块清单为准）；事件历史保存在数据获取宿主内存中（最多 200 条），宿主重启后清空事件与活动输入流；模型成果、训练缓冲、反馈查找表、本机身份与操作留痕在磁盘保留。
- 模型创建配置使用模型模块默认 `ModelConfig()`；界面不提供孤立森林超参数调优（模型层只读，属于其他模块）。
- 24 小时自动转正是懒触发：模型层没有定时线程，到期后需下一次查询/输入（当前页面约每 5 秒轮询）才真正转正；前端只展示模型层返回的期限/倒计时。近期预测反馈样本查找表默认每模型 512 条；超出窗口的 `sample_id` 不能再反馈。每次反馈都会生成一个新版本，旧版本可回退。
- 告警快捷反馈依赖前端侧边文件保存的“告警→模型样本”关联；对本版本上线前已存在、且没有侧边关联的告警会显示“暂无可反馈样本”。新判异观测会刷新关联；侧边文件损坏/删除或样本已超出模型反馈窗口时也不会猜测样本，需等待新的判异预测。
- 异常注入每次只送一条数据，**不保证模型判异**：模型可能判为正常，训练期只返回训练接收；页面会如实提示，未判异事件可提交“异常漏报”，需要再试时由用户再次点击。它不会修改模型阈值或伪造判定。重新打开 `LabMonitor.exe` 时若网关仍运行但两个宿主已通过退出登录关闭，需先在“后台服务”启动它们并启动输入流。
- 健康度、告警和工单采用 `work_order 0.1.0` 默认策略（20 条指数衰减窗口、按超额比例分级、SLA 时限等）；界面只读展示当前策略，不提供在线修改。备件更换仅登记，不管理库存/成本；不提供独立维保计划与报表审批，也不提供定时再适应调度。
- 数据获取事件历史仅在宿主内存（最多 200 条）；后台同步间隔约 1 秒。若数据获取宿主在两次同步之间产生的历史超过 200 条并滚出窗口，工单模块无法找回这些事件。工单持久化状态不受宿主重启影响。
- 浏览器关闭或标签页关闭不会自动停止后台；停止平台请用系统管理员的“停止整个平台”或退出时勾选关闭宿主，或结束本机网关进程。
- 本机多浏览器/多标签页共享同一组后台宿主；同一时刻对模型写操作由网关闭环请求线程与模型层内部锁串行化，但没有多租户隔离。
