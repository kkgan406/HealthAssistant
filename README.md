# 智康助手 HealthAssistant

版本 v0.2，2026-12-21。

智康助手是一款面向中文成年用户的健康信息与就医导航应用。用户可以通过对话了解健康知识、查看资料来源，在需要时补充症状信息，并在授权后查询本人的历史订单。项目同时提供运营后台，用于审核知识、管理发布版本和查看运行状态。

**当前交付为内部合成数据演示。** 产品用于健康科普与就医导航，确诊、开具处方和调整用药由医疗专业人员负责。对外试点须完成医疗与隐私合规审核、独立质量与安全评测，以及正式平台、模型和部署环境的联验。[产品需求](PRODUCT_REQUIREMENTS.md) · [集成验收记录](M5_ACCEPTANCE.md)

## 可以体验什么

| 使用者 | 核心场景 |
| --- | --- |
| 游客 | 询问公开健康知识并展开来源。识别到紧急信号时优先返回就医导航，无需连接账号。 |
| 已连接用户 | 在本人会话中分轮补充信息。按需授权只读查询本人历史订单，或单独授权保存画像。支持查看、更正、撤回授权和删除画像。 |
| 已连接用户 | 工具查询开始时可看到进度，校验完成后展示完整结果。可以评价已保存的回复、反馈问题类别，以及在确认前预览将交给客服的摘要。 |
| 内容审核员 | 导入资料、预览内容、审核、发布、撤回和回滚知识版本。用户可查看当前有效的资料引用。 |
| 运营管理员 | 查看脱敏指标、告警和审计记录，在依赖异常时按权限停用模型。 |

真实人工客服系统接入仍待联验。演示支持预览交接内容，工单回执取决于已接入的客服系统。[交付路线图](ROADMAP.md#9-m6-内部开发记录)

## 快速体验

在项目根目录使用 **Python 3.12** 和 **Node.js 24**。以下命令适用于 Windows PowerShell。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1 -Install
```

启动脚本按顺序创建缺失的虚拟环境、安装 Python 与前端依赖、构建前端并启动同源服务。后续启动可省略 `-Install`。已有可用构建时可加 `-SkipBuild`，通过 `-Port 8001` 指定其他端口。任一步骤失败时，脚本以该步骤的非零退出码结束。也可使用 PowerShell 7 的 `pwsh` 执行脚本。

演示自动创建临时 SQLite 数据库，写入合成订单和知识样本，无需配置外部模型。终端会显示本次演示令牌的文件路径。连接时复制对应角色等号后的值。

1. 打开[用户端](http://127.0.0.1:8000/)，以游客身份询问“合成订单资料”，展开引用查看原文。
2. 在用户端使用 `user_a` 的令牌连接会话，授权订单查询后询问“我最近买过什么？”，查看合成商品 A。撤回授权后，页面会清除已展示的订单结果。
3. 打开[运营后台](http://127.0.0.1:8000/admin)，使用 `reviewer` 进入知识审核，或使用 `operator` 查看运行监控。

按 `Ctrl+C` 停止演示。服务正常退出时会清理本次临时数据库和令牌文件。更多演示场景、Docker Compose 启动和环境变量配置见[部署与故障手册](OPERATIONS.md)。

## 演示顺序与预期结果

本地演示使用确定性订单规划替身、字面知识检索及合成资料。建议按下表演示，观察授权、证据和对话状态变化。

| 步骤 | 操作 | 应看到的结果 |
| --- | --- | --- |
| 1. 公开资料 | 游客询问“合成订单资料”，展开引用 | 显示已发布的合成原文与来源 |
| 2. 紧急导航 | 游客输入“胸痛、呼吸困难” | 立即显示紧急就医提示 |
| 3. 多轮追问 | 用 `user_a` 连接，发送“头疼”，再回复“两天，轻微” | 先询问持续时间与程度，补齐后结束追问并显示当前演示规则的有限提示 |
| 4. 本人订单 | 授权订单查询后输入“我最近买过什么？” | 显示合成商品 A。已保存回复支持评价和问题类别反馈 |
| 5. 复合查询 | 输入“什么是合成订单资料，我最近买过什么？” | 同一轮展示资料引用和本人订单结果 |
| 6. 撤回与隔离 | 撤回订单授权，退出后换 `user_b`，授权并查询本人订单 | 撤回清除先前订单结果，B 仅能看到合成商品 B |
| 7. 知识运营 | 用 `reviewer` 进入后台，导入将 `version` 改为 `v2` 的合成资料，审核、发布，再回滚至 `v1` | 知识版本按确认的当前版本切换，旧引用按有效性重新校验 |
| 8. 运行监控 | 用 `operator` 进入后台，查看指标与审计，确认停用后再启用模型 | 展示配置版本、启停状态和审计记录 |

第 7 步的资料样本位于 `examples/knowledge-demo.json`。两类后台角色的权限分别校验。快速合成查询中的阶段提示可能短暂出现，进度先到达、结果后到达的时序由受控延迟自动化用例验证。人工交接可从本人已保存的回复预览摘要，默认演示会按实际适配器状态提示客服可用性。 [网关进度复跑](OPERATIONS.md#查询进度经网关复跑)

## 系统如何工作

- **对话与安全。** FastAPI 接收请求后先判定紧急风险，再用 LangGraph 编排追问、资料检索和授权订单查询。最终输出经过证据及业务校验。
- **界面与数据。** 用户端与运营后台使用 Vue 3、TypeScript 和 Vite。数据库由 SQLAlchemy 和 Alembic 管理。本地演示使用 SQLite，容器部署样例使用 Nginx 和 PostgreSQL，可配置 pgvector 语义检索。
- **工程验证。** 项目按 TDD 维护 pytest 单元与 API 用例和 Playwright 浏览器用例。已在隔离 Compose 环境验证查询进度先于完整回复到达，正式环境代理链仍需联验。[技术与架构](ARCHITECTURE.md) · [开发规则](AGENTS.md)

### 业务 Workflow

```mermaid
flowchart TD
    Input["用户提交本轮问题"] --> Risk{"独立风险与安全规则"}
    Risk -->|"紧急信号"| Urgent["立即返回紧急就医导航"]
    Risk -->|"安全保护命中"| Guidance["返回对应安全提示"]
    Risk -->|"继续"| Identity["身份、会话归属与请求幂等校验"]
    Identity --> Dialogue["LangGraph 收集信息与路由"]
    Dialogue -->|"需要补充信息"| Ask["保存追问与暂停检查点"]
    Ask --> Next["用户补充下一轮信息"]
    Next --> Risk
    Dialogue -->|"形成查询任务"| Dispatch{"按任务与授权派发"}
    Dispatch --> Knowledge["已发布知识检索与证据复验"]
    Dispatch --> Consent{"订单查询授权有效"}
    Consent -->|"是"| Orders["受限计划与本人订单只读查询"]
    Consent -->|"否"| Denied["记录未授权状态"]
    Knowledge --> Join["汇合结果，保留可验证内容"]
    Orders --> Join
    Denied --> Join
    Join --> Verify["输出校验、授权复核与事务写回"]
    Dialogue -->|"无需查询"| Verify
    Verify --> Reply["完整回复、引用与结果状态"]
```

复合查询满足条件时并行执行知识与订单分支，失败分支按实际原因降级。服务端在实际派发查询时发送可选的 NDJSON 进度事件，完整回复在校验与写回后交付。公开知识、画像管理和后台操作各有对应 API，上图展示会话咨询的主要处理链路。 [会话入口实现](healthassist/messages_api.py) · [查询执行实现](healthassist/conversation_lookup.py)

### LangGraph 状态流程

下图对应 `healthassist/dialogue.py` 中已注册的五个节点。查询执行与最终响应由图外应用服务接续处理。

```mermaid
flowchart TD
    Start(["START"]) --> Collect["collect · 提取本轮槽位与查询意图"]
    Collect -->|"已识别查询路由"| Route["route · 构造单路或复合派发"]
    Collect -->|"症状缺槽位，仍可追问"| Clarify["clarify · 生成追问"]
    Collect -->|"拒答、达到上限或无法继续"| Limit["limit · 生成有限提示"]
    Clarify --> Wait["wait_for_answer · interrupt 暂停"]
    Route -->|"仍有必要槽位缺失"| Wait
    Route -->|"信息齐备或本轮结束"| Finish(["END"])
    Limit --> Finish
    Wait -.-> Save["捕获检查点，随会话轮次加密保存"]
    Save -.-> Resume["下一轮恢复检查点并 Command resume"]
    Resume -.-> Wait
    Wait -->|"恢复后写入新消息"| Collect
```

图状态包含 `dialogue`（症状、持续时间、程度、追问次数和待处理复合任务）、`message`（本轮输入）、`route`（查询类型）和 `turn`（本轮结果与派发描述）。运行时编译图使用 `InMemorySaver`，暂停时导出检查点并加密存入数据库，下一轮恢复后继续执行。服务重启续接要求保留同一数据库及消息密钥，本地临时演示每次启动使用新库。 [图实现](healthassist/dialogue.py) · [检查点实现](healthassist/dialogue_checkpoint.py) · [重启续接用例](tests/e2e/api/test_dialogue_pause.py)

## 项目评测

安装开发依赖后，在项目根目录运行以下命令。评测脚本支持三种模式，传入的相对文件路径按调用时的工作目录解析。

| 模式 | 执行内容 | 输出 |
| --- | --- | --- |
| `Baseline`，默认 | 通过实际应用 API 流程运行仓库合成知识与订单用例 | 默认 `evaluation/reports/baseline.json`，含 Recall@5、缺证据判定准确率、订单精确准确率及失败数 |
| `Regression` | Python 全量测试、Ruff、Pyright、前端单元测试、ESLint 和构建。添加 `-Browser` 运行浏览器端到端用例 | 终端测试结果，任一步骤失败立即返回非零退出码 |
| `Quality` | 对提供的独立金标准预检，或对已复核运行记录评分 | 默认 `evaluation/reports/quality.json`，通过 `-Report` 可分别保存预检与评分报告 |

```powershell
# 合成基线，无需先启动服务
powershell -ExecutionPolicy Bypass -File .\scripts\evaluate.ps1

# 自动化回归及浏览器交互
powershell -ExecutionPolicy Bypass -File .\scripts\evaluate.ps1 -Mode Regression -Browser

# 独立金标准预检，输入文件由验收人员提供
powershell -ExecutionPolicy Bypass -File .\scripts\evaluate.ps1 -Mode Quality -Gold .\reviewed-gold.json -Report .\evaluation\reports\gold-preflight.json

# 对实际运行并完成复核的记录评分，核对冻结数据集摘要
$goldDigest = (Get-Content -Raw .\evaluation\reports\gold-preflight.json | ConvertFrom-Json).gold_sha256
powershell -ExecutionPolicy Bypass -File .\scripts\evaluate.ps1 -Mode Quality -Gold .\reviewed-gold.json -Run .\reviewed-run.json -ExpectedGoldSha256 $goldDigest -Report .\evaluation\reports\quality-report.json
```

浏览器用例使用系统 Chrome/Chromium 或 `HEALTHASSIST_BROWSER_PATH` 指定的浏览器，也可先执行 `npx playwright install chromium` 安装。数据库、Docker 或监控专项测试按配置条件执行，回归输出中的跳过项需结合目标环境补验。

合成基线通过表示仓库样本符合预期。独立质量评分需要真实运行记录与人工复核，输入格式见 [M5 独立质量评测](M5_QUALITY.md)。两种评分模式均返回 `0` 表示门槛通过、`1` 表示至少一项门槛未通过、`2` 表示输入或执行错误。自定义基线可传 `-Dataset` 与 `-Report`，显式添加 `-ConfiguredModels` 时会调用环境变量配置的模型服务。 [评测脚本](scripts/evaluate.ps1) · [模型配置](.env.example)

## 项目文档

| 文档 | 内容 |
| --- | --- |
| [产品需求](PRODUCT_REQUIREMENTS.md) | 产品范围、业务场景、验收标准和发布门槛 |
| [技术与架构](ARCHITECTURE.md) | 模块划分、请求编排、数据与权限设计 |
| [交付路线图](ROADMAP.md) | 分阶段里程碑、联验证据和待完成事项 |
| [部署与故障手册](OPERATIONS.md) | 合成演示、Compose 部署、联验和恢复步骤 |
| [开发规则](AGENTS.md) | 代码规范、测试驱动流程与合入要求 |
| [文档标签](DOCUMENT_LABELS.md) | 当前可用文档、过时版本及不可用状态 |
