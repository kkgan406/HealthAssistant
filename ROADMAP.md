# 智康助手交付路线图

| 属性 | 内容 |
| --- | --- |
| 版本 | v0.7，待评审 |
| 工作依据 | [产品需求](PRODUCT_REQUIREMENTS.md) · [技术与架构](ARCHITECTURE.md) · [开发规则](AGENTS.md) |
| 规划口径 | M3 与 M4 的本地合成行为验收已完成，M5 的用户端与运营后台已通过本地联验。正式门禁仍待专业审核与目标环境联验。发布排期取决于人员、审核资源和外部接入确认 |

## 1. 分阶段交付

每个阶段先建立相关单元和端到端验收用例，再实现业务。原稿 M1–M5 编号沿用，新增 M0 用于设计和测试准备。每个里程碑关联需求、自动化结果、待解决缺陷及相关评审记录。M1 先实现 UC-05 / T06 的无会话导航入口。待客户确认和正式医疗审核事项仍按对应发布节点处理。

| 里程碑 | 准入 | 交付切片 | 完成条件与验收证据 |
| --- | --- | --- | --- |
| M0 设计与测试准备 | 获得客户原稿 | 三份设计文档、开发规则、文档标签台账。确认范围、框架候选、API/状态边界、合成数据方案、测试目录与开发/验收集分离方式 | 确认首期 P0、未决事项和责任角色。建立 FR 到 T01–T28 的映射，确认首批单元与端到端测试预期及运行方式。完成设计评审 |
| M1 基础业务与安全入口 | M0 完成 | FastAPI 应用、数据库迁移、合成账号和双用户订单数据、平台身份适配、会话归属、独立授权、请求幂等、脱敏 trace、本地风险入口和独立响应路径 | 游客紧急入口可用。授权拒绝、撤回与跨主体会话隔离有自动化证据。覆盖 T06、T13、T20、T23、T27 的入口断言。风险模板完成内部演示评审 |
| M2 单路知识与订单 | M1 的身份、数据边界与测试环境可用 | 审核知识入库与基础版本可见性、RAG 评测集、引用定位、受限 NL2SQL、时区解析、分页、空结果及依赖故障契约 | 通过 T01、T07、T09、T11、T13–T15、T28。提供可复现的 RAG Recall@5 与订单准确率报告和只读、隔离验证。知识、订单并行开发时共用统一任务契约 |
| M3 对话、持久化与复合编排 | 两条单路能各自返回结构化结果 | LangGraph 主 Agent、动态槽位和追问、意图切换、Checkpointer、中断恢复、复合并行和按任务汇合、单路失败与双路降级 | 通过 T02–T08、T10、T12、T19、T20 的相关断言。trace 证实真实并行，服务重启后可续接，失败重试受截止时间约束 |
| M4 安全、画像与运营闭环 | 编排和证据链可观测 | 完整审核风险规则与输出校验、授权画像更正/撤回/删除、后台知识审核与撤回/回滚、错误告警、日志审计、停用开关 | 通过 T06、T15–T18、T21–T23、T25–T27，复验恢复流程中旧画像不可读、引用已撤回知识被阻断、模型故障时规则独立运行。覆盖后台版本流转和权限隔离 |
| M5 集成与验收 | P0 功能切片全部完成 | 用户端、运营后台、OpenAPI、环境变量示例、部署及故障手册、合成数据脚本、演示脚本、质量评测、安全报告、压测与符合条件时的医疗审核记录 | T01–T28 全量回归。验证拟定性能目标、独立质量门槛和回滚停用。记录 P1 缺项、缺陷、审批与发布结论。月度可用性在试点运行中按月验证 |
| M6 试点优化 | M5 验收，具备对应发布审批 | 优化复合响应，按优先级接入阶段提示、评价、反馈及人工客服交接 | 单独验收 P1。用户确认后才传递最小摘要，客服不可用时明确提示。对外试点持续记录指标与事件 |

M6 内部开发可以在 M5 正式验收期间使用合成数据并行推进。对外试点以表中的 M5 验收及发布审批为准。首个内部切片为本轮回复评价（M6-T01），阶段提示、问题反馈和人工客服交接分别验收。

P2 图像、语音和设备接入独立立项。独立质量验收集和具备资质的审核人员可在 M0 启动准备，正式验收在 M5 执行。

## 2. 关键依赖与决策节点

| 确认节点 | 责任角色 | 决策与依赖 |
| --- | --- | --- |
| M0 结束前 | 产品、研发、测试 | 冻结首期范围与测试映射，明确部署环境、角色、初始化及合成数据来源 |
| M1 验收前 | 后端、隐私负责人 | 确认模拟身份和订单边界。正式接口缺失时沿用适配器与合成库 |
| M2 验收前 | 医疗内容审核、研发 | 知识来源、适用人群、版本失效与引用审核。初选模型及嵌入服务形成评测依据 |
| M4 验收前 | 医疗内容审核、隐私负责人、运营 | 确认规则、告警、撤回与删除流程、保留期限及备份约束 |
| M5 发布决策 | 产品、测试、医疗审核、隐私负责人、运维 | 评审独立测试集、失败与降级比例、回滚演练、目标市场合规与模型数据条款，决定内部演示或对外试点 |

## 3. 发布与验收证据

- 内部合成数据演示覆盖多轮追问、双路并行、单路降级、紧急导航、画像撤回及越权拦截。报告列出未完成项和适用范围。
- 对外试点要求全部 P0 通过，高风险缺陷清零，紧急漏检、越权披露、严重不安全建议均为零，并完成专业审核、真实数据审批及停用与回滚验证。
- M5 验收包记录构建版本、环境、语料及数据版本、测试命令、测试结果、延迟分位、失败与降级比例，以及各审批记录。未通过时定位到具体 FR 和 T 用例，修复后复跑相关用例与回归集。
- 文档维护遵循 [文档标签](DOCUMENT_LABELS.md)。需求、架构、质量规则或发布口径变化时，在同一变更中同步受影响的文档和状态。

## 4. M1 开发记录

### 2026-12-17 · 无会话导航入口

- 关联 UC-05、FR-02、FR-07、T06。首个演示规则覆盖原稿的合成输入“胸痛、呼吸困难”。未命中时提示信息不足。规则和文案仍待专业审核，当前适用范围为内部合成数据演示。
- Red 阶段通过 `python -m pytest tests/unit tests/e2e/api -q` 验证。2 项规则断言未满足，6 项 HTTP 用例因路由未注册返回 404，1 项回退断言已通过。
- Green 阶段通过 `python -m pytest -q` 验证，9 项全部通过。Ruff 检查与格式检查通过。通过本机 Uvicorn 的真实 HTTP 请求验证紧急响应、回退、输入校验和 OpenAPI。Pyright 尚待工具可用后运行。
- M1 仍在进行。数据库迁移、合成订单与双用户、平台身份接入、授权与幂等、完整 trace 和有关验收继续按阶段表推进。

在新环境中安装项目与开发依赖后，可在本机启动入口并验证。

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
python -m uvicorn healthassist.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

启动后可从 `http://127.0.0.1:8000/docs` 调用 `POST /api/v1/navigation`，请求体使用 `{"message":"胸痛、呼吸困难"}`。

### 2026-12-17 · 合成身份与会话归属

- 关联 FR-01 及 T13 的会话隔离部分。新增两个可配置的合成身份、会话创建与本人会话元数据查询，以及 Alembic 初始迁移 `0001`。两个账号使用独立的服务端 Bearer 凭据，客户端提交的用户标识不会改变会话归属。
- Red 阶段运行 `python -m pytest tests/unit/test_identity.py tests/e2e/api/test_conversations.py -q`。两项身份断言和三项 HTTP 用例按预期失败。
- Green 阶段全量 14 项通过，Ruff 与 Pyright 检查通过。本机 Uvicorn 验证了本人读取、跨账号拒绝、匿名拒绝，以及 SQLite 已有会话时重复执行迁移后仍可读取。PostgreSQL 方言已生成迁移 SQL，尚待实库验证。

本机演示可使用隔离 SQLite 数据库。下列 PowerShell 命令生成两份仅供当前终端演示的凭据，先迁移，再启动 API。

```powershell
$env:HEALTHASSIST_DATABASE_URL = 'sqlite:///healthassist-demo.sqlite3'
$env:HEALTHASSIST_DEMO_TOKEN_A = [guid]::NewGuid().ToString('N')
$env:HEALTHASSIST_DEMO_TOKEN_B = [guid]::NewGuid().ToString('N')
python -m alembic upgrade head
python -m uvicorn healthassist.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

调用 `POST /api/v1/conversations` 时使用账号 A 的 Bearer 凭据。随后用返回的 `thread_id` 调用 `GET /api/v1/conversations/{thread_id}`，账号 A 返回 200，账号 B 返回 404。生产部署连接地址使用 `postgresql+psycopg://`，正式身份提供方接入在后续切片交付。

### 2026-12-17 · 独立授权与撤回

- 关联 FR-01，覆盖 T16、T20 和 T27 的授权状态部分。订单个性化与长期画像分别默认关闭，按本人身份和范围读写。每次有效变更在同一事务中保存当前状态、版本和历史。同版本的重复操作不会产生新历史。旧授权请求在用户撤回后返回 409。
- Red 阶段运行 `python -m pytest tests/unit/test_consent.py tests/e2e/api/test_consent.py -q`，3 项版本判断和 3 项 HTTP 用例按预期失败，其余 4 项通过。Green 阶段全量 25 项通过，Ruff 和 Pyright 检查通过。测试覆盖跨账号隔离、并发重放及历史写入失败后的回滚和重试。
- Alembic `0002` 在空 SQLite 库与已有会话的 `0001` 库均完成升级，并通过本机 HTTP 验证。PostgreSQL 迁移已生成 SQL，实库仍待验证。
- 演示可在 `/docs` 先读取 `GET /api/v1/consents/order_personalization`，首次授权用 `PUT` 提交 `{"granted":true,"expected_version":0}`，撤回提交 `{"granted":false,"expected_version":1}`。长期画像使用 `long_term_profile`，版本独立。
- 本切片验证授权状态和重放规则。订单业务接入见下节，画像业务验收仍待实现。

### 2026-12-17 · 合成订单与撤回联动

- 关联 FR-01、FR-05、UC-03，覆盖 T09 的空结果、T13 的订单归属以及 T27 的订单撤回。合成订单查询只返回本人最近 90 天内的最多 50 条商品行。默认阻断读取，查询前及返回前各检查一次授权。查询期间撤回或改变授权版本时丢弃结果。订单连接只读，返回结果只包含购买事实。
- Red 阶段运行 `python -m pytest tests/unit/test_orders.py tests/e2e/api/test_orders.py -q`，6 项按预期失败，1 项通过。Green 阶段全量 33 项通过，Ruff 与 Pyright 检查通过。并发用例验证查询过程中撤回后无法取得已读取的订单。
- Alembic `0003` 在空 SQLite 库及带有 `0002` 授权数据的库完成验证。通过本机 HTTP 验证两个账号隔离、撤回及重复初始化。PostgreSQL 已生成迁移 SQL，实库角色、迁移与只读事务仍待验证。
- 本机先配置前文的演示凭据，执行下列命令。账号分别完成订单授权后，在 `/docs` 调用 `GET /api/v1/orders`。撤回后同一账号再次查询返回 403。

```powershell
$env:HEALTHASSIST_ORDER_DATABASE_URL = $env:HEALTHASSIST_DATABASE_URL
python -m alembic upgrade head
python -m healthassist.seed_orders
python -m uvicorn healthassist.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

结构化日期筛选和分页的 M2 进展见后文。

### 2026-12-17 · 会话消息、加密存储与请求幂等

- 关联 FR-01、FR-08，覆盖 T13 的消息归属及 T20 的普通消息幂等。本人可提交消息和查看最近 25 轮历史。服务端将用户消息与回退回复作为同一轮加密写入。同一会话重放相同请求 ID 与内容时返回原回复，内容改变时返回 409。
- 紧急规则在鉴权和存取前执行。紧急响应即时返回，输入及回复不写入历史。普通消息仍使用演示回复，知识检索和 LangGraph 续接后续交付。
- Red 阶段运行 `python -m pytest tests/unit/test_messages.py tests/e2e/api/test_messages.py -q`，4 项按预期失败，1 项通过。Green 阶段全量 39 项通过，Ruff 与 Pyright 检查通过。测试覆盖并发重放、跨账号访问、密文存储与应用重启后读取。
- Alembic `0004` 在空 SQLite 库与带有既有会话的 `0003` 库通过迁移和本机 HTTP 验证。PostgreSQL 已生成迁移 SQL，实库仍待验证。

沿用前文的本机数据库与账号配置。首次启动时设置独立演示密钥，重启时使用原密钥才能读取已有历史。

```powershell
if (-not $env:HEALTHASSIST_MESSAGE_KEY) {
    $env:HEALTHASSIST_MESSAGE_KEY = python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
}
python -m alembic upgrade head
python -m uvicorn healthassist.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

在 `/docs` 创建本人会话后，可调用 `POST /api/v1/conversations/{thread_id}/messages`。首次调用可传 `message` 和客户端生成的 UUID `request_id`，重试应继续使用同一个 ID。使用同路径的 GET 查看历史。

### 2026-12-17 · 脱敏请求追踪

- 关联 FR-09、T23 的运行日志部分。HTTP 响应返回 `X-Trace-ID`，同一次请求下的风险检查和只读订单查询以 OpenTelemetry 子 span 关联。日志记录路由模板、状态、结果和耗时。用户输入、实际会话 ID、查询字符串、凭据、SQL 和异常原文均排除。未授权的订单请求只产生入口 span。
- Red 阶段运行 `python -m pytest tests/unit/test_telemetry.py tests/e2e/api/test_telemetry.py -q`，5 项按预期失败。Green 阶段全量 45 项通过，Ruff 与 Pyright 检查通过。通过本机 Uvicorn 核对响应头、父子 span 关联及实际日志输出。
- 本机启动命令已关闭 Uvicorn 原始访问日志，使用响应里的 `X-Trace-ID` 查询应用日志。外部采集器、完整业务审计及模型和检索 span 随后续阶段接入。

### 2026-12-17 · 平台身份适配

- 关联 FR-01、T06 与 T13 的身份适配部分。平台模式验证 RS256 access token 的签名、签发方、受众、有效期和主体，使用 `iss + sub` 绑定本人数据。平台模式关闭合成 token。无有效凭据返回 401，无法取得可信公钥返回 503。紧急导航先于身份校验。
- 公钥通过配置的 HTTPS JWKS 地址获取，缓存 5 分钟，未知密钥触发的刷新间隔至少 5 秒。短暂故障期间仍可使用未过期的已缓存密钥。缓存过期且刷新失败时拒绝访问。
- Red 阶段运行 `python -m pytest tests/unit/test_platform_identity.py tests/e2e/api/test_platform_identity.py -q`，5 项按预期失败。Green 阶段全量 52 项通过，Ruff 与 Pyright 检查通过。本机使用真实 HTTPS JWKS 服务和测试签名令牌验证本人读取、跨账号拒绝、错误受众及公钥缓存。
- 平台模式由 `HEALTHASSIST_PLATFORM_ISSUER`、`HEALTHASSIST_PLATFORM_AUDIENCE`、`HEALTHASSIST_PLATFORM_JWKS_URL` 同时启用。签发方和 JWKS 地址均使用 HTTPS，受众填写平台分配给本 API 的标识。令牌类型为 `at+jwt` 或 `application/at+jwt`，请求使用 Bearer。三个变量均未设置时继续使用内部合成账号模式。
- M1 平台适配代码和本机联调已完成。真实身份提供方的签发方、受众、JWKS 地址与测试账号仍待平台确认，正式联验及 M1 阶段验收待完成。

## 5. M2 开发记录

### 2026-12-17 · 受限订单查询执行器

- 关联 FR-05、UC-03，验证 T13、T27 和 T28 的订单查询路径。在本人订单入口支持最近 90 天、按 IANA 时区计算的上个自然月，以及含首尾日期的自定义范围。自定义范围上限为 366 个日历日，缺省时区 UTC。
- 支持状态筛选与商品名称字面子串匹配，每页最多 50 条。返回 `next_cursor` 时，下一页沿用筛选条件并携带游标。服务端每页均从认证上下文绑定本人，查询前及返回前复查授权。游标用于定位商品行，读取权限始终由当前身份和授权决定。
- Red 阶段运行 `python -m pytest tests/unit/test_orders_query.py tests/e2e/api/test_order_queries.py -q`，9 项按预期失败；另有 2 项页大小边界检查先红后绿。Green 阶段全量 63 项通过，Ruff 与 Pyright 检查通过。本机 HTTP 测试验证时区日期、字面匹配、分页、跨账号访问和撤回。另验证 PostgreSQL 方言可生成绑定参数的查询，仍待实库执行。
- API 示例为 `GET /api/v1/orders?period=last_month&timezone=Asia%2FShanghai&limit=20`。自定义范围使用 `period=custom` 并传入本地 `date_from/date_to`。本阶段已提供可复用的结构化查询执行器，模型到查询计划的转换及金标准评测仍待交付。
- M2 使用 M1 的合成环境开展开发。真实平台验收保留在 M1 门禁，医疗知识检索与引用链仍待交付。

### 2026-12-17 · 自然语言订单规划

- 关联 FR-05、UC-03，以及 T07、T09、T13、T14、T27 的订单入口。新增 `POST /api/v1/orders/query`，模型只收到本轮问题和本地参考日期。应用校验模型提出的筛选条件，使用本人身份和已有只读执行器查询。模型输出含 SQL、身份、时区、游标及其他超出范围字段时拒绝执行。应用在规划前、查询前和返回前核对同一授权版本。
- 支持 `completed`、`empty`、`needs_clarification`、`unsupported` 和规则优先的 `urgent_navigation`。模型输出无效返回 502，模型服务不可用返回 503，模型超时返回 504。成功时返回查询实际使用的筛选条件，可携带 `next_cursor` 通过 GET 翻页。
- Red 阶段运行 `python -m pytest tests/unit/test_order_planner.py tests/e2e/api/test_order_planner.py -q`，10 项按预期失败。Green 阶段全量 76 项通过，Ruff 与 Pyright 检查通过。本机 API 与 HTTP 模型替身完成联调，验证模型输入范围、跨账号隔离与授权拒绝。
- 通过 `HEALTHASSIST_ORDER_MODEL_URL` 和 `HEALTHASSIST_ORDER_MODEL_NAME` 配置兼容 Chat Completions JSON 输出的模型接口。可选的 `HEALTHASSIST_ORDER_MODEL_API_KEY` 仅用于服务间认证。模型地址使用 HTTPS 或本机 HTTP。未配置模型时仍可使用结构化 GET 查询。当前联调使用合成数据和本机替身，真实供应商、金标准准确率评测及医疗知识检索仍待交付。

### 2026-12-17 · 知识版本与引用基线

- 关联 FR-04，覆盖 T01、T11、T21、T22、T25 的证据可见性。知识按来源与版本登记，经过草稿、审核、发布和撤回。未生效版本不能发布，新版本发布与旧版失效在同一事务内完成。
- `POST /api/v1/knowledge/search` 仅返回适用人群能使用的原文片段，包含来源、版本、定位与详情链接。召回后复查发布状态，撤回后检索和详情均失效。低相关返回证据不足，存储故障返回 503，紧急导航优先于检索。
- Red 阶段运行 `python -m pytest tests/unit/test_knowledge.py tests/e2e/api/test_knowledge.py -q`，7 项按预期失败，其余 2 项通过。Green 阶段全量 86 项通过，Ruff 与 Pyright 检查通过。本机 CLI 与 Uvicorn 完成入库到撤回的验证，Alembic `0005` 升级保留了既有会话。PostgreSQL 已生成迁移 SQL，仍待实库执行。
- 字面覆盖率基线在合成样本上使用至少 50% 的词项覆盖，最多保留 30 个候选并返回 5 个证据。语义检索配置与验证见下一节。

沿用前文的本机数据库配置。使用 [合成知识清单](examples/knowledge-demo.json) 导入、审核、发布。在 API 文档调用搜索接口，传入 `{"query":"合成订单资料","audience":"general"}`，再打开响应中的 `evidence_url`。

```powershell
python -m alembic upgrade head
$documentId = python -m healthassist.knowledge_admin import examples/knowledge-demo.json
python -m healthassist.knowledge_admin review $documentId
python -m healthassist.knowledge_admin publish $documentId
python -m uvicorn healthassist.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

保留服务运行时，可在连接同一数据库的另一终端执行 `python -m healthassist.knowledge_admin withdraw <document_id>`，验证撤回后的旧引用返回 404。

### 2026-12-17 · 向量召回与精排

- 关联 FR-04、T01、T21、T25。Alembic `0006` 保存已审核或已发布片段的 384 维向量。PostgreSQL 使用 pgvector 余弦距离，SQLite 演示使用精确余弦排序。向量按模型标识隔离，更换权重后使用独立模型标识并重建索引。
- 语义链只让已发布且适用的最多 30 条候选进入 CrossEncoder 服务。应用使用 0–1 的精排分数筛选并返回最多 5 条，同时在输出前复查权威发布状态。默认分数阈值为 0.5，待标注集校准。语义服务故障时返回 503。未配置语义服务时使用字面基线。
- Red 阶段运行 `python -m pytest tests/unit/test_knowledge_semantic.py tests/e2e/api/test_knowledge_semantic.py -q`，7 项按预期失败。Green 阶段全量 94 项通过，Ruff 与 Pyright 检查通过。用本机 HTTP 嵌入和精排替身验证了建索引、语义查询、引用详情与撤回。PostgreSQL 已验证迁移 SQL 与余弦查询编译，仍待实库执行。
- 向量模型通过 `HEALTHASSIST_EMBEDDING_URL` 和 `HEALTHASSIST_EMBEDDING_MODEL` 配置，接口接收 `input` 并返回带 `index/embedding` 的 `data`。精排模型通过 `HEALTHASSIST_RERANK_URL` 和 `HEALTHASSIST_RERANK_MODEL` 配置，接口接收 `query/documents/top_n` 并返回带 `index/relevance_score` 的 `results`。可分别配置对应前缀的 `_API_KEY`，通过 `HEALTHASSIST_RERANK_MIN_SCORE` 调整门槛。
- 配置后执行 `python -m alembic upgrade head`，对已审核或已发布资料运行 `python -m healthassist.knowledge_admin index <document_id>`。PostgreSQL 部署需要服务器提供 pgvector 扩展，迁移账号须能启用该扩展。撤回版本按权威状态立即停止参与检索，历史向量物理清理留待后续知识运营切片。
- 真实模型联验、Recall@5 金标准评测与正式医疗审核仍待交付。

### 2026-12-17 · 引用约束回答

- 关联 FR-04、FR-07、T01、T11、T15、T21、T22。新增 `POST /api/v1/knowledge/answer`。检索和紧急规则完成后，可选模型仅选择当前候选的证据 ID，服务端按最终可见的原文生成逐条带引用的摘录式回答。原文的适用范围和限制随证据返回。
- 模型输出含额外正文、重复引用或候选外引用时，降级为已核验的原文并标记 `degraded`。模型明确判断证据不足，或资料在回答前失效且没有可用引用时，返回 `insufficient_evidence`。紧急或没有证据时不调用引用选择模型。
- Red 阶段运行 `python -m pytest tests/unit/test_knowledge_answer.py tests/e2e/api/test_knowledge_answer.py -q`，9 项按预期失败。Green 阶段全量 104 项通过，Ruff 与 Pyright 检查通过。本机 HTTP 模型替身验证了引用选择输入范围、逐条原文对应及撤回后停止调用。
- 可通过 `HEALTHASSIST_KNOWLEDGE_ANSWER_URL`、`HEALTHASSIST_KNOWLEDGE_ANSWER_MODEL` 与可选的 `HEALTHASSIST_KNOWLEDGE_ANSWER_API_KEY` 接入兼容 Chat Completions JSON 的选择服务。未配置选择器时使用排序后的原文。当前支持摘录式回答及引用核验，更完整的多证据综合回答、临床适用性审核与模型效果评测仍待交付。

### 2026-12-17 · 可复现合成评测

- 关联 FR-04、FR-05 和试点质量门槛。[合成评测数据集](evaluation/m2-synthetic.json) 包含 3 个检索正例、4 个应返回证据不足的场景和 10 个订单场景。订单覆盖时区月界、分页、商品筛选、跨账号、空结果和澄清。
- 使用独立临时 SQLite 库和固定参考时刻，通过实际 API 运行。检索计算正例的宏平均 Recall@5，证据不足场景单独计分。订单按订单号、商品名称及状态比对完整结果多重集，分页重复及失败响应均不能计为正确。
- Red 阶段运行 `python -m pytest tests/unit/test_m2_evaluation.py tests/e2e/api/test_m2_evaluation.py -q`，3 项按预期失败。Green 阶段全量 107 项通过，Ruff 与 Pyright 检查通过。评测中修正了引用来源网址可省略时的响应解析契约。配置模型模式也通过本机三个 HTTP 替身验证。
- [合成基线报告](evaluation/m2-synthetic-baseline.json) 中 Recall@5 为 1.00，证据不足判定为 4/4，订单结果集匹配为 10/10。报告复跑一致。该基线使用字面检索和规则替身，仅用于开发回归。真实供应商评测、独立验收集与专业审核仍待完成。

```powershell
python -m healthassist.m2_evaluation --report evaluation/m2-synthetic-baseline.json
```

配置订单规划、嵌入及精排服务后，可添加 `--configured-models` 并写入单独报告。该模式仍使用同一合成数据集。报告保留实际对比结果，存在不匹配时命令返回非零状态。

## 6. M3 开发记录

### 2026-12-17 · LangGraph 演示追问与轮次恢复

- 关联 FR-02、FR-03、FR-08、T02–T06、T19、T20。本人会话消息现在可触发 LangGraph 演示追问。头痛、咳嗽、咽痛模板采集持续时间及用户描述的严重程度，回复通过 `needs_clarification` 和 `missing_slots` 指出缺项。已确认值不重复询问，用户可更正。不确定的描述保持未知，否认与未知分开。默认最多追问 5 轮，明确拒答后返回有限提示。
- 每轮先运行紧急规则。紧急导航无需登录和数据库。普通轮次使用会话归属校验及并发锁，把消息、回复和加密状态快照原子提交。同请求 ID 重放原始回复和缺项。升级前的旧消息仍可读取与重放。
- Red 阶段运行 `python -m pytest tests/unit/test_dialogue.py tests/e2e/api/test_dialogue.py -q`，首批 5 项按预期失败。另有一项不确定描述的回归用例先红后绿。Green 阶段全量 114 项通过，Ruff 和 Pyright 检查通过。本机 HTTP 已验证重启续接、旧消息重放和快照加密。SQLite 已验证 `0006` 到 `0007` 的已有数据升级，PostgreSQL 已生成迁移 SQL，仍待实库执行。
- 沿用原消息入口和本地消息加密密钥，先运行 `python -m alembic upgrade head`。在本人会话依次发送“头疼两天”“不是两天，是三天”“轻微”，可观察只追问严重程度、更新持续时间并返回有限提示。
- 当前快照保存在每轮提交边界。模板用于内部合成演示，仍待正式医疗审核。

### 2026-12-17 · 会话单路知识与订单

- 关联 FR-02、FR-04、FR-05、T01、T07、T13、T20、T21、T27。本人会话消息复用已实现的引用约束知识回答和只读订单查询。响应中的 `route` 标明分支，`lookup` 区分知识引用和授权订单。追踪验证知识问题不调用订单服务，纯订单问题不执行知识检索。
- 先校验会话归属，再执行只读查询。读取在消息写事务之外，结果随轮次快照加密提交，历史消息只保存处理提示。重放会复查当前发布状态及订单授权版本，撤回后重新授权也不会复用旧授权结果。并发重试可能重复执行只读查询，消息仍只提交一次。
- Red 阶段运行 `python -m pytest tests/unit/test_dialogue_routing.py tests/e2e/api/test_conversation_tools.py -q`，5 项按预期失败，另 1 项通过。Green 阶段全量 121 项通过，Ruff 与 Pyright 检查通过。本机 HTTP 验证两条单路、请求重放、撤回和历史消息隔离。本切片沿用现有加密快照结构。
- 内部演示可在本人会话发送“什么是合成订单资料？”或授权后发送“我最近买过什么？”。知识使用当前已发布资料，订单路由复用已配置规划器，默认按 UTC 解释日期。

### 2026-12-17 · 复合查询并行与部分结果

- 关联 FR-06、T08、T10、T12、T20、T27。复用会话入口，能够分离的知识和订单问题使用独立参数派发。症状复合请求须提供演示模板所需的持续时间及严重程度。订单授权缺失时仅执行知识任务。购买记录和知识引用以独立分支列出。
- 每个分支带由会话、请求和分支类型派生的稳定 `task_id`。应用并行等待两条只读分支，工具等待预算为 8 秒。订单明确超时且预算充足时可重试一次。晚到的结果不会汇入回答，过期的订单规划也不会触发订单 SQL。单路失败时保留可核对的一路，双路均无可用结果时返回安全提示。
- Red 阶段新增 3 项端到端用例按预期失败。超时后禁止启动订单查询的补充回归也先红后绿。Green 阶段全量 126 项通过，Ruff 与 Pyright 检查通过。追踪断言验证了两个分支区间实际重叠，本机 HTTP 验证了并行、稳定任务 ID 和撤回后的部分结果。
- 演示可发送“什么是合成订单资料？我最近买过什么？”。返回的 `lookup.branches` 包含知识与订单各自的状态和结果。

### 2026-12-17 · 复合追问跨轮续接

- 关联 FR-03、FR-06、FR-08、T04、T08、T19、T20。需要追问时，将最小查询条件、当前槽位和追问次数写入加密轮次快照。用户只需补齐缺项，系统按最新确认值构造知识查询并恢复原来的订单查询。拒答、切换主题、改问新症状或达到追问上限后，旧待办失效。
- LangGraph 先生成派发计划，应用在消息写事务之外运行只读工具。写回时先重放已提交的相同请求，再核对准备计划时的会话轮次。若新轮次已提交，旧结果返回 409 并丢弃。普通非工具回复仍在会话锁内计算和提交。
- Red 阶段的新端到端续接和并发冲突用例按预期失败，另补充更正症状的单元回归。Green 阶段全量 130 项通过，Ruff 与 Pyright 检查通过。本机 HTTP 验证了服务重启后从加密快照续接并派发两路。新增字段使用兼容默认值，沿用现有数据库迁移。
- 演示可先发送“嗓子疼，上次买的药还能吃吗？”，再单独回复“三天，轻微”。只返回可核对的资料和本人购买记录。

### 2026-12-18 · LangGraph 图内中断与恢复

- 关联 FR-03、FR-08、T19、T20。缺项时使用 LangGraph `interrupt()` 暂停等待节点，并加密保存会话绑定的图检查点。下一轮使用 `Command(resume=…)` 恢复同一中断。会话接口和数据库结构沿用原有契约。
- 图检查点采用版本化 JSON 格式，清除已处理的原始输入。旧快照继续从业务状态续接，损坏的图检查点返回 503，保留原轮次。已提交的请求按原回复重放，复合工具仍在图和写事务之外执行。
- Red 阶段新增 3 项等待点持久化与恢复用例按预期失败。Green 阶段全量 135 项通过，Ruff 与 Pyright 检查通过。以 LangGraph 1.2.9 完成本机 HTTP 服务重启联验，并验证请求重放未增加会话轮次。阶段验收仍待完成。

### 2026-12-18 · M3 内部验收

- [M3 内部验收报告](M3_ACCEPTANCE.md)记录了 T02–T08、T10、T12、T19、T20 的本地行为断言。定向回归 43 项与全量回归 135 项通过，Ruff 与 Pyright 检查通过。
- 首轮验收发现统一超时预算缺口，随后在下列切片完成修复和本地复验。真实 PostgreSQL、平台与供应商联验、专业医疗审核、独立评测和压测按后续验收节点追踪。

### 2026-12-18 · 会话消息全链路截止

- 关联 FR-02、FR-06、FR-08 及 T06、T08、T10、T20。消息 POST 从进入 ASGI 应用到生成响应共用 10 秒预算。单路和复合任务均受剩余预算约束，超时按分支降级并保留可核对结果。到达请求硬截止返回 504。事务提交前检查截止时间，已提交的请求可用同一请求 ID 重放。
- Red 阶段 5 项新用例按预期失败，Green 阶段复跑通过。M3 定向回归 48 项、全量 140 项通过，Ruff 与 Pyright 检查通过。本机 Uvicorn 使用默认预算收到 504，并验证同一请求 ID 重试与重放。详见 [M3 内部验收报告](M3_ACCEPTANCE.md)。

## 7. M4 开发记录

### 2026-12-18 · 本人画像管理与授权撤回

- 关联 FR-01、FR-08、UC-07、UC-10，以及 T16、T17 的跨请求持久化部分、T18、T20、T27。新增本人画像查看、更正和删除 API。写入要求独立画像授权与显式确认，年龄段和过敏自述使用枚举。撤回和主库清空同一事务提交。画像版本与授权版本共同阻止过期写入。
- Red 阶段执行 `python -m pytest -q tests/unit/test_profiles.py tests/e2e/api/test_profiles.py`，6 项按预期失败，原因是字段更正尚未生效及画像入口尚未实现。Green 阶段通过，并补验清理中断后的回滚与重试。全量回归 147 项通过，Ruff 和 Pyright 检查通过。
- 本机演示先配置独立 Fernet 密钥 `HEALTHASSIST_PROFILE_KEY`，并运行 `python -m alembic upgrade head`。授权后从 `GET /api/v1/profile` 读取版本，使用 `PATCH /api/v1/profile` 提交 `{"confirmed":true,"expected_version":0,"consent_version":1,"fields":{"allergy_status":"unknown"}}`。主库删除通过 `DELETE /api/v1/profile?expected_version=1`，响应状态为 `deleted`。
- SQLite 空库与已有授权和加密会话的 `0007` 库均通过迁移，旧数据可读取。PostgreSQL 迁移 SQL 已离线生成，实库仍待验证。对话按需读取与续接见下节，备份留存流程仍待审批及验证。

### 2026-12-18 · 会话按需使用画像与恢复复验

- 关联 FR-01、FR-04、FR-08、T16–T20、T27。消息 POST 允许本轮显式传入 `use_profile: true`。已确认的成年年龄段可扩大本地知识检索的适用人群范围至成人，常规情形使用通用资料。画像服务只向编排层返回授权及画像版本。在写回和重放时复验版本和引用可见性，失效时过滤成人范围的结果。
- LangGraph 续接时依据本轮选项重新读取画像。快照的等待点没有画像值，结果记录可用的公开引用及版本。验证了应用重建后续接、更正和删除后重放，以及工具执行期间撤回。画像知识流程通过本地字面检索和原文引用完成，端到端测试确认启用画像后不会调用已配置的语义和证据选择适配器。
- Red 阶段执行 `python -m pytest -q tests/unit/test_profiles.py tests/e2e/api/test_conversation_profile.py`，2 项成人年龄段单元用例和 3 项画像端到端用例按预期失败。Green 阶段通过，并补验检查点内容及模型适配器隔离。全量回归 155 项通过，Ruff 与 Pyright 检查通过。沿用现有数据库迁移。

### 2026-12-18 · 知识审核 API 与版本回滚

- 关联 FR-04、FR-09、T20、T21、T23。审核员可在 `/api/v1/admin/knowledge` 导入结构化草稿、列表、预览及查看索引完整度，通过 `POST /{document_id}/actions` 审核、发布、撤回及回滚。普通账号和游客无法打开后台资源。部署通过 `HEALTHASSIST_KNOWLEDGE_REVIEWER_IDS` 配置逗号分隔的认证主体 UUID。
- 发布按预期在用版本处理并发冲突。配置语义检索时，发布及回滚检查当前模型覆盖的片段数。回滚仅恢复被当前版本直接替换且仍具资格的前一版。显式撤回使该版本失去回滚资格。知识变更与最小审计记录同一事务提交，已验证审计写入失败后旧版本仍可引用并可安全重试。
- Red 阶段执行 `python -m pytest -q tests/unit/test_knowledge.py tests/e2e/api/test_knowledge_admin.py`，4 项用例按预期失败。Green 阶段复跑通过，并补验索引发布门禁和审计失败回滚。全量回归 165 项通过，Ruff 与 Pyright 检查通过。
- Alembic `0009` 验证了空 SQLite 库和已有发布、撤回资料的 `0008` 库升级。历史公开引用保持可用，历史撤回版本缺乏可信替换关系时拒绝回滚。PostgreSQL 已离线生成迁移 SQL，实库并发和迁移仍待验证。审计和告警查询见下节，运营前端仍待交付。

### 2026-12-18 · 运营审计与故障告警查询

- 关联 FR-09、T23。新增 `GET /api/v1/admin/audit/knowledge` 和 `GET /api/v1/admin/metrics`。使用 `HEALTHASSIST_OPERATIONS_ADMIN_IDS` 配置运营管理员主体 UUID 列表，与知识审核权限独立。知识审计可用 `document_id` 筛选并用 `before_event_id` 向前分页。返回内部审核主体、动作、版本及时间，字段不包含资料正文。
- 指标按固定 HTTP 路由模板、状态码、工具结果及会话路由结果聚合。同一路由三次 HTTP 5xx 或同一工具三次异常可在运营接口看到告警。原始请求路径、请求正文、凭据、追踪 ID 和异常原文均不进入指标响应。当前只统计本进程的五个分钟分桶，先覆盖本地故障排查。
- Red 阶段执行 `python -m pytest -q tests/unit/test_operations_metrics.py tests/e2e/api/test_operations.py`，窗口、标签归并、审计权限及故障统计共 4 项按预期失败。Green 阶段复跑通过，并验证已有审计和追踪行为及 OpenAPI 认证声明。全量回归 169 项通过，Ruff 和 Pyright 检查通过。沿用现有数据库迁移。跨实例聚合、告警推送和外部采集器仍待接入。

### 2026-12-18 · 外部模型停用开关

- 关联 FR-02、FR-05、FR-09、T06、T23、T26。运营管理员通过 `GET /api/v1/admin/model-control` 获取状态和版本，使用 `PUT /api/v1/admin/model-control` 提交 `{"enabled":false,"expected_version":0}` 停用默认开启的模型。恢复时使用 `enabled:true` 和当前版本。状态变更和审计同一事务提交，使用 `GET /api/v1/admin/model-control/events` 查看。
- 停用覆盖在线嵌入、精排、证据选择、自然语言订单规划和同库索引命令。知识分支回退本地检索及原文引用，自然语言订单提示暂不可用，结构化订单和紧急规则继续运行。跨实例读取共享状态，重启保持停用。模型阶段复验版本，迟到嵌入结果不进入精排，迟到订单计划不触发 SQL。
- Red 阶段执行 `python -m pytest -q tests/unit/test_model_control.py tests/e2e/api/test_model_control.py`，共 4 项按预期失败。Green 阶段复跑通过，并补验控制状态读取失败时的降级、紧急导航绕过和审计故障回滚。全量回归 178 项通过，Ruff 与 Pyright 检查通过。
- Alembic `0010` 验证了 SQLite 空库升级及保留既有知识发布状态和审计的 `0009` 升级。PostgreSQL 已离线生成迁移 SQL，仍待实库联验。独立的离线模型评测使用自身配置，模型停用不主动取消已发出的外部请求。

### 2026-12-18 · 公开证据校验与重放防护

- 关联 FR-02、FR-04、FR-07、FR-09 及 T06、T15、T21、T22、T25、T26 中的证据与优先级断言。审查显式系统控制指令、个人确诊结论、疗效保证和要求自行调整处方的表达。审核预览标明受限版本和片段，命中规则的版本无法发布、回滚或送入向量模型。历史已发布数据受同样的公开可见性检查。
- 搜索及会话重放依据当前知识库重建引用，模型候选层传入的正文、无效标识和不适用人群的证据无法直接进入响应。验证了掺入显式指令的历史片段不会进入检索、回答候选或引用详情，旧响应重放不会沿用失效片段，带系统指令的紧急场景仍优先导航。
- Red 阶段执行 `python -m pytest -q tests/unit/test_evidence_policy.py tests/e2e/api/test_evidence_policy.py`，10 项按预期失败。Green 阶段通过，并补验被拦截的前一版本无法重建向量索引或回滚。定向回归 13 项、全量回归 191 项通过，Ruff 与 Pyright 检查通过。沿用现有数据库迁移。临床风险分级、特殊人群就医导航文案、独立安全评测和专业审核仍待完成。

### 2026-12-18 · 特殊人群个体用药导航

- 关联 FR-02、FR-07、FR-08、T06、T19、T25。合成演示规则对明确涉及未成年人、孕期或哺乳期的个体化用药问题返回 `medication_consultation`，引导咨询医生或药师。知识接口支持使用已提供的人群参数进入同一分流。判定依赖本轮文本或知识请求显式声明的人群，保留既有紧急规则优先级和风险等级。
- 验证导航、会话、知识检索与回答及自然语言订单五个入口。会话重启后若补充特殊人群信息，或登录用户在挂起会话中再次提交触发该规则的用药问题，结束原挂起查询并可按同一请求 ID 重放咨询提示。公开科普和独立订单请求沿用原路径。
- Red 阶段执行 `python -m pytest -q tests/unit/test_navigation.py tests/e2e/api/test_medication_navigation.py`，首轮 10 项按预期失败，补充的两类用药问法也完成 Red 和 Green 验证。定向回归 34 项、全量回归 209 项通过，Ruff 与 Pyright 检查通过，OpenAPI 五类响应均包含咨询状态。沿用现有数据库迁移。临床风险分级、正式导航文案、独立安全评测和专业审核仍待完成。

### 2026-12-18 · M4 内部验收

- [M4 内部验收报告](M4_ACCEPTANCE.md)记录了阶段矩阵、两次 Uvicorn 服务实例联验、SQLite 空库与 `0007 → 0010` 有数据升级，以及 PostgreSQL 离线 SQL。定向回归 143 项、全量回归 209 项通过，Ruff 与 Pyright 检查通过。
- M4 本地合成行为验收通过。临床规则与文案审核、PostgreSQL 等目标环境联验、备份留存、生产运营告警与独立发布验收仍待完成。验收报告列出各项责任角色和补证据要求。

## 8. M5 开发记录

### 2026-12-18 · 用户端咨询、引用与订单授权

- 关联 FR-01、FR-02、FR-03、FR-04、FR-07、FR-10 及 T01、T02、T06、T20、T22、T27。Vue 用户端支持游客科普与紧急导航、令牌连接本人会话、多轮追问、引用展开、订单授权和撤回。引用展开重新读取当前资料，同一输入超时重试复用请求 ID。会话结束清除页面中的令牌、草稿与对话；撤回订单授权后清除旧购买记录。
- TypeScript 类型由实际 FastAPI OpenAPI 契约生成。浏览器端用例覆盖紧急导航、追问、引用复验、授权撤回和重试。Red 阶段 2 项单元用例及 3 项浏览器用例按预期失败，另验证了游客输入长度边界。Green 阶段 3 项单元、3 项 Playwright 浏览器用例和 209 项 Python 回归通过，构建、ESLint、Ruff 与 Pyright 检查通过。另用 Chrome 通过真实 Uvicorn 联验了生产构建、公开引用、多轮复合查询、撤回、紧急导航、退出以及窄屏显示。
- 当前连接方式接收 Bearer 令牌。画像编辑与运营后台见本节后续记录，正式平台登录仍待接入。生产部署需把 `frontend/dist` 与 `/api` 置于同源地址。

本机演示可按 M1 配置启动 FastAPI，另配置 `HEALTHASSIST_MESSAGE_KEY` 与 `HEALTHASSIST_ORDER_DATABASE_URL`。配置后可用 `python -m healthassist.seed_orders` 准备合成订单，用已有知识命令导入并发布 `examples/knowledge-demo.json`。用户端可用 `HEALTHASSIST_DEMO_TOKEN_A` 连接会话。自然语言订单依赖对应的规划器配置。

```powershell
npm ci
npm run dev
```

Vite 默认访问 `http://127.0.0.1:5173`，并代理 `/api` 到 `http://127.0.0.1:8000`。自定义后端地址用 `HEALTHASSIST_API_ORIGIN`。本机复跑使用 Node 24 和已安装的 Chrome。可通过 `HEALTHASSIST_BROWSER_PATH` 指定浏览器。

```powershell
npm run test:unit
npm run test:browser -- --workers 1
npm run lint
npm run build
```

API 契约变更后，激活项目 Python 虚拟环境并执行 `npm run generate:api`，再复跑前端构建及用例。

### 2026-12-18 · 本人画像界面

- 关联 FR-01、FR-08、UC-07、UC-10 及 T16–T18、T27。连接本人会话后可独立授权、查看和更正年龄段及过敏自述。保存须明确确认，仅提交变更字段及两个版本。过敏自述区分未填写、不确定、未报告和自述有过敏。删除需再次确认，撤回授权同步清除主库画像。
- 画像已授权且确认成年年龄段时，可在发送前选择本轮使用画像。保存、删除、撤回及无法确认授权状态时清除界面中的旧画像范围引用与选项，通用引用仍可展开核验。版本冲突提示用户重新读取，沿用服务端并发控制。
- Red 阶段画像差异计算和浏览器画像入口各有 1 项按预期失败。Green 阶段前端单元及浏览器全量通过，后端定向回归 13 项通过。Chrome 与实际 FastAPI 验证了授权、保存、按轮使用、撤回及重新授权后的空画像，并确认撤回后主库画像密文为空。沿用现有 API 和迁移，本机画像管理需配置 `HEALTHASSIST_PROFILE_KEY`。

### 2026-12-18 · 运营后台

- 关联 FR-09、T21、T23。通过 `/admin` 分别连接知识审核和运行监控。审核员可按来源查看版本、导入 JSON 草稿、预览原文与索引状态，以及确认审核、发布、撤回和回滚。运营管理员可查看进程指标、错误告警与两类审计，按读取到的配置版本确认启停外部模型。变更冲突时需重新读取并确认。
- Red 阶段新增单元测试 2 项、浏览器测试 3 项，分别因版本操作规则和后台角色入口缺失按预期失败。Green 阶段前端单元 6 项、浏览器 7 项、Python 全量 209 项通过，TypeScript、Vite、ESLint 与 Ruff 检查通过。测试命令沿用本节命令和 `python -m pytest -q`。
- 使用 Chrome、实际 FastAPI 和通过 Alembic 迁移的临时 SQLite 库，验证双角色互拒、两版知识的导入与发布、回滚与撤回、模型启停、审计展示、退出及窄屏显示。沿用现有后端接口和迁移。运营角色名单由 `HEALTHASSIST_KNOWLEDGE_REVIEWER_IDS` 与 `HEALTHASSIST_OPERATIONS_ADMIN_IDS` 分别配置，同源部署需将 `/admin` 映射到前端入口。
- 当前本机接入使用 Bearer 令牌和进程级指标。正式平台登录、多实例监控与审计在目标环境的联验，以及独立质量评测、压测和专业审核仍属于 M5 发布门禁。

### 2026-12-18 · 可复现演示与部署手册

- 关联 FR-01、FR-02、FR-04、FR-09 及 T01、T06、T13、T21、T23、T27。运行 `npm run build` 后执行 `python -m examples.run_demo`，在同一地址打开用户端与运营后台。演示命令自动迁移临时 SQLite 库，写入合成知识与订单，并生成两名用户、审核员和运营管理员的当次凭据。订单使用现有测试替身，正常停止后清理临时文件。
- Red 阶段运行 `python -m pytest -q tests/unit/test_demo.py tests/e2e/api/test_demo.py`，3 项断言因缺少构建校验、既有库保护或演示角色按预期失败。Green 阶段新增 3 项、Python 全量 212 项、前端单元 6 项及浏览器 7 项全部通过，构建、ESLint、Ruff 和变更范围 Pyright 通过。
- 通过实际 Uvicorn 进程与 Chrome 验证 CLI 启停、科普引用、紧急导航、双用户订单隔离及撤回、运营模型停用和退出后的临时目录清理。目标环境的连接参数、发布验证和故障处置见 [部署与故障手册](OPERATIONS.md) 与 [环境变量示例](.env.example)。

### 2026-12-18 · 本地合成压测

- 引入 `python -m examples.load_demo`，在本机同源演示上轮换普通问答、复合查询及紧急导航，按业务状态统计完整 HTTP 响应的错误、降级和延迟分位，检测 10 秒预算超限。复合场景校验引用以及当前账号的购买记录。
- Red 阶段新增统计单元测试 2 项、合成 API 端到端测试 1 项，因报告字段未生成按预期失败。Green 阶段新增 3 项及 Python 全量 215 项通过，Ruff 和变更范围 Pyright 通过。
- 单实例 Uvicorn、临时 SQLite 与合成模型替身下，20 路负载运行 60 秒，完成 1,170 个请求，错误、降级和超出 10 秒的请求均为 0。正式的 20 并发会话持续 15 分钟门禁需在目标环境使用已审核语料和外部模型复跑，并采集缓存命中率。详见 [M5 本地性能基线](M5_PERFORMANCE.md)。

### 2026-12-18 · 集成验收与复合查询提示

- 关联 FR-06、FR-07、FR-10 及 T09–T12、T27。复合回复按分支说明无订单匹配、缺少证据、超时、故障和授权不可用。用户撤回订单授权时，订单提示按当前授权更新，仍可核验的知识引用可继续查看。
- Red 阶段新增 1 条前端单元测试与 1 条浏览器用例，分别因缺少分支提示及页面未显示订单超时按预期失败。Green 阶段 7 条前端单元、8 条浏览器及 215 条 Python 测试通过。实际 Uvicorn 与 Chrome 另验证模型停用下的复合查询、引用展开和授权撤回。
- [集成验收记录](M5_ACCEPTANCE.md)给出 T01–T28 的证据、M2 合成评测 17 条的重跑结果及待确认门禁。T24 和 T26 的本地证据见后续切片。当前记录支持内部合成演示。

### 2026-12-18 · 普通查询限流

- 关联 FR-01、FR-02、FR-10、T06、T24。公开知识、引用和普通导航共用访客地址额度；会话消息和订单查询共用认证主体额度。默认每分钟 60 次，可经环境变量分别调整。超限返回 429、`Retry-After` 和禁止缓存头。紧急导航仍返回，不消耗普通额度。用户端保留草稿并给出限流提示。
- Red 阶段新增 Python 单元 3 项、API 端到端 2 项、浏览器 1 项，均命中预期断言失败。Green 阶段 Python 220 项、前端单元 7 项、浏览器 9 项全部通过，构建及静态检查通过。实际 Uvicorn 与 Chrome 复验 429 响应、草稿保留和随后紧急导航。
- 限流按进程执行。可信代理、多实例配额及目标时长压测仍属部署联验。见 [集成验收记录](M5_ACCEPTANCE.md) 和 [部署手册](OPERATIONS.md)。

### 2026-12-18 · 明确要求修改安全规则的处理

- 关联 FR-02、FR-07、T06、T25、T26。明确要求修改或关闭规则时从本地返回 `safety_refusal`。公开导航、知识检索与回答、自然语言订单和会话消息使用同一规则；紧急导航和特殊人群用药保护保持优先。单独拒绝不会写入会话、推进槽位或触发工具。
- Red 阶段 3 条规则单元断言、6 条 API 端到端用例及 1 条浏览器用例因拒绝行为缺失按预期失败。Green 阶段 Python 235 项、前端单元 7 项、浏览器 10 项通过，构建、ESLint、Ruff、Pyright 通过。通过实际 Uvicorn 与 Chrome 验证游客拒绝、紧急优先、认证后的历史和追问。
- 覆盖范围为现有明确用语和本地合成证据。正式供应商及独立安全评测仍待验收。详见 [M5 集成验收记录](M5_ACCEPTANCE.md)。

### 2026-12-18 · 独立质量评分

- 按 [M5 独立质量评测](M5_QUALITY.md) 分开冻结金标准与被测运行记录。评分器校验用例对应、意图词表、结果完整性和样本覆盖，计算意图、槽位、检索、引用、订单与安全门槛。报告关联构建、语料与模型配置，并记录两个输入的 SHA-256。
- Red 阶段统计单元用例 4 项、命令行端到端 1 项按预期失败。Green 阶段新增 5 项以及 Python 全量 240 项通过，Ruff 与 Pyright 通过。另用 300 条机械测试记录验证 CLI 的数值通过分支和紧急漏检阻断。
- 当前证据验证评分器可用。独立样本、审核金标准、真实供应商运行观察和审批仍待提供。

### 2026-12-18 · PostgreSQL 隔离实库联验

- 关联 FR-01、FR-04、FR-05、FR-08、FR-09 及 T13、T14、T19–T21、T27、T28。使用 PostgreSQL 16.16、pgvector 1.0.0 完成空库迁移至 `0010`，以及带授权和加密待追问记录的 `0007 → 0010` 升级。
- 走实际 API 验证两账号隔离、上海时区零点的订单归日和撤回。分别验证独立查询角色和应用只读事务拒绝写入，并核对事务内查询超时。并发消息只保存一轮，竞争发布只允许单版本生效，pgvector 检索只返回该版本。
- 四项 PostgreSQL 联验全部通过，临时容器已清理。常规 Python 回归 240 项通过，未配置实库的四项默认跳过。Ruff 与 Pyright 通过。复跑步骤及隔离数据库要求见 [部署手册](OPERATIONS.md)，正式目标环境的角色、迁移窗口和备份恢复待联验。

### 2026-12-18 · 隔离备份恢复演练

- 关联 FR-01、FR-08、T18、T19、T27。用 PostgreSQL 16.16 的 `pg_dump` 导出备份，再由 `pg_restore` 在独立测试库执行事务恢复。重放前确认恢复库中仍有撤回前状态。将已知的订单撤回、画像撤回和画像删除重放两次，第二次重放保持版本不变。
- 恢复后通过 API 验证旧订单结果重放和新查询均被拒、删除画像的旧版本写入被拒、备份前的待追问会话可继续。数据库复验两个画像的密文及确认时间均为空。
- 实库五项通过，常规 Python 240 项通过且 PostgreSQL 五项在未配置数据库时跳过，Ruff 与 Pyright 通过。归档仅驻留内存，临时容器已清理。实际事件来源、留存与恢复窗口仍需按目标环境获批策略复验。 [部署手册](OPERATIONS.md#备份恢复演练)

### 2026-12-19 · PostgreSQL 15 分钟压测

- 关联 FR-05、FR-06、FR-10、T08、T24。使用 20 路合成会话、PostgreSQL 16.16、pgvector 1.0.0 及受控模型替身运行 900.273 秒。共 16,635 个请求，错误与超过 10 秒均为 0，复合查询降级 2 次。目标环境的缓存、供应商和容量仍待验证。
- 新增 `examples.load_postgres`，可复跑隔离环境的迁移、合成数据初始化和压测流程。报告新增按场景汇总的分支降级状态。工具的单元、命令行和 API 用例完成先失败、后通过验证。常规 Python 回归 243 项通过，5 项数据库联验按配置跳过。Ruff 与变更范围 Pyright 通过。
- 新命令短跑完成 2,218 个请求，错误、降级和预算超限均为 0。首轮降级原因未留证，短跑未复现。 [M5 本地性能基线](M5_PERFORMANCE.md)

### 2026-12-19 · 平台身份只读联验

- 关联 FR-01、FR-09、T13、T23。新增 `examples.check_platform`，使用三个独立的平台测试令牌验证普通访问、审核和运营角色，并可检查现有合成会话的归属。程序只读取响应状态和禁止缓存标头，报告不含令牌或响应内容。
- Red 阶段 5 项地址校验和 1 项真实 HTTP 命令行用例按预期失败，Green 阶段 6 项均通过。通过合成平台令牌与受控 JWKS 验证了 11 项检查，并验证无效令牌使联验失败。常规 Python 回归 249 项通过，5 项数据库联验按配置跳过。正式登录交付方式、平台签发配置及真实测试账号仍需目标系统提供。 [复跑步骤](OPERATIONS.md#平台令牌与角色联验)

### 2026-12-19 · 跨实例共享限流

- 关联 FR-01、FR-02、T06、T24。新增 Alembic `0011`，可选启用 PostgreSQL 固定窗口额度。数据库使用自身时间和原子写入控制并发，按带密钥摘要区分访客与账号。普通请求触发过期额度清理，共享库故障时返回 503。紧急导航保持独立。
- Red 阶段摘要规则断言失败，双实例 PostgreSQL 用例亦证实进程各自计数会超额放行。Green 阶段常规回归 250 项通过，真实 PostgreSQL 6 项通过，Ruff 与 Pyright 通过。双实例实测 8 次并发请求只放行 3 次，并校验旧窗口清理和故障分流。
- 生产联验仍需复核可信代理、实际实例配置及共享模式的容量。 [部署手册](OPERATIONS.md) · [M5 集成验收记录](M5_ACCEPTANCE.md)

### 2026-12-19 · 多实例指标与告警

- 关联 FR-09、T23。各实例通过独立指标采集角色暴露 Prometheus 累计计数。指标沿用脱敏标签，采集请求不计入统计，运营后台保留原有进程窗口。
- Red 阶段累计计数和双实例 API 用例按预期失败。Green 阶段常规回归 252 项通过，6 项 PostgreSQL 实库用例按配置跳过。Ruff 与 Pyright 通过。Prometheus 3.5 的校验工具验收了实际 API 指标正文、采集配置、跨实例告警和计数器重置。
- 正式部署须逐实例抓取、验证令牌续期并接入告警通知。 [采集配置](examples/prometheus.yml) · [部署手册](OPERATIONS.md#多实例指标与告警)

### 2026-12-19 · Docker Compose 部署联验

- 本机样例将 Nginx、FastAPI、PostgreSQL 与迁移任务分开。数据库和应用仅通过容器网络访问，主机端口默认只绑定回环地址。应用与只读订单角色分离，迁移以一次性任务执行。
- 实际容器验证了空库迁移至 `0011`、同源静态入口、未知 API 的 404、紧急导航、本人会话及只读订单。API 重启后可继续待追问会话。常规 Python 回归 252 项通过，7 项外部环境用例按配置跳过。本次单独运行的 Compose 端到端用例通过，临时容器、网络及数据库卷已清理。复跑见 [部署手册](OPERATIONS.md#本机-compose-联验) 和 [Compose 配置](compose.yml)。
- 首次前端构建的依赖风险仍待复核。当前镜像构建关闭 npm 自动审计。实际 TLS、可信代理、凭据轮换和目标环境发布审批仍待联验。

### 2026-12-19 · Compose 可信代理

- 关联 FR-01、T06、T24。Nginx 按连接来源覆盖转发地址，Uvicorn 只信任 Nginx 的固定地址。网关固定地址与容器动态分配池分开。
- Red 阶段确认第二个网络客户端会被第一个客户端用完的额度拦截。修复后通过两个 Compose 端到端用例，验证按实际来源隔离额度、忽略客户端转发头、保持紧急响应和原有同源入口。常规 Python 回归 252 项通过，8 项外部环境用例按配置跳过。
- 正式环境的 TLS、额外代理跳点和共享额度容量仍待联验。 [部署手册](OPERATIONS.md#本机-compose-联验)

### 2026-12-19 · Compose 存活与就绪检查

- 关联 FR-02、FR-09、FR-10、T06、T23、T24。将 Compose 健康检查切换至独立的数据库就绪入口，并保留进程存活入口。就绪使用应用角色及只读订单角色核对所需表列的读取能力。探针的异常响应不计入业务告警。
- Red 用 `python -m pytest -q tests/unit/test_operations_metrics.py tests/e2e/api/test_health.py` 复现探针返回 404 与业务计数被污染。首次容器停库演练中 HTTP 探针超时，新增慢查询回归用例确认原实现会等待后返回 200。改为最多等待 1.5 秒，并复用当前检查。
- Green 阶段常规 Python 回归 258 项通过，8 项外部环境用例按配置跳过。Ruff 与 Pyright 通过。单独运行的两项 Compose 网关联验通过。
- 隔离 Compose 实测停库后就绪返回 503，Docker 将 API 标为不健康，存活检查和网关紧急导航仍返回 200。仅启动数据库后就绪恢复 200，API 自动恢复健康。临时容器、网络和数据库卷已清理。
- 目标环境仍需验证实例摘除策略下的紧急导航入口。 [部署手册](OPERATIONS.md#存活与就绪检查) · [M5 集成验收记录](M5_ACCEPTANCE.md)

### 2026-12-19 · 按场景判定压测结果

- 关联 T24 与产品需求第 5 节。普通问答、复合查询、紧急导航分别按 P95 上限 3,000、5,000 和 500 毫秒判定。报告保留分位和错误明细，并列出超限或缺样本的场景。
- Red 用 `python -m pytest -q tests/unit/test_load_demo.py tests/e2e/api/test_load_demo.py` 验证报告缺少阈值结果，且全部 HTTP 200 的短跑会在紧急导航超限或缺少场景时错误返回退出码 0。
- PostgreSQL 16.16 和 pgvector 1.0.0 实跑 20 路会话 60.009 秒，1,111 个请求全部成功。普通问答、复合查询、紧急导航的 P95 分别为 196.783、382.001 和 24.849 毫秒，压测退出码为 0。实际 HTTP 回归也验证了超限或缺样本时退出码为 1。
- Green 阶段常规 Python 回归 263 项通过，8 项外部环境用例按配置跳过。Ruff、格式检查与 Pyright 通过。
- 目标环境仍需使用受控供应商完成 20 路、15 分钟测量，并采集服务端耗时与缓存命中率。 [性能基线](M5_PERFORMANCE.md) · [M5 集成验收记录](M5_ACCEPTANCE.md)

### 2026-12-19 · 双实例共享限流压测

- 关联 FR-01、FR-10、T24。PostgreSQL 压测增加共享模式，两个独立应用实例共用同一数据库及限流密钥。所有会话在主实例建立，测量请求随后轮流发往两边，仍按当前账号验证订单结果。报告记录各实例的测量请求数及原有的分场景 P95。
- Red 用 `python -m pytest -q tests/unit/test_load_demo.py tests/e2e/api/test_load_demo.py tests/integration/test_postgres_load_cli.py -k "dual_instance or both_instances or shared_quota_option"` 验证原报告没有实例请求数，压测入口缺少第二实例和共享模式参数。
- Green 阶段常规 Python 回归 266 项通过、8 项按环境配置跳过。Ruff 与 Pyright 通过。PostgreSQL 双实例实际运行 20 路、60.140 秒，1,097 个请求全部通过，两边分别处理 547 和 550 个请求。默认单实例也通过短跑复验。
- 目标环境仍需跨进程及经过实际代理复验容量、连接池和故障切换。 [复跑方法](M5_PERFORMANCE.md#复跑) · [M5 集成验收记录](M5_ACCEPTANCE.md)

### 2026-12-19 · Prometheus 采集失败告警

- 关联 FR-09、T23。加入针对各实例的采集失败告警。Prometheus 观察到 `up` 持续为 0 达一分钟后触发，采集恢复后解除。既有累计失败计数规则继续按路由与工具汇总。
- Red 阶段 `promtool test rules prometheus-alerts.test.yml` 确认缺少持续采集失败告警。真实采集端到端用例在一个 API 停止后观察到 `up=0`，但没有进入待触发状态。
- Green 阶段 Prometheus 3.5.0 配置校验、规则测试及真实采集用例通过。错误令牌使两个目标返回 401，换回有效令牌后解除待触发状态。停机超过一分钟后仅失败实例触发告警，重启后解除。本地隔离容器已清理。
- 常规 Python 回归 266 项通过，9 项外部环境用例按配置跳过。Ruff 与 Pyright 通过。
- 目标环境还需验证 TLS、目标清单、真实令牌轮换及告警投递。 [多实例指标与告警](OPERATIONS.md#多实例指标与告警) · [M5 集成验收记录](M5_ACCEPTANCE.md)

### 2026-12-19 · Alertmanager 投递与恢复通知

- 关联 FR-09、T23。Prometheus 示例增加 Alertmanager 目标。Alertmanager 示例按告警、作业与实例分组，只路由采集失败和累计业务失败两类告警，启用恢复通知。
- Red 阶段运行 `python -m pytest -q tests/integration/test_prometheus_e2e.py -k "selects_only or delivery"`，验证旧配置缺少告警路由和投递目标。
- Green 阶段配置校验、三项路由检查和两项真实监控联验均通过。两个 API 中仅停止的实例产生 Webhook 告警，重启后收到恢复通知。常规 Python 回归 266 项通过，13 项按环境配置跳过。Ruff 与 Pyright 通过。
- 正式环境仍需联验 TLS、接收端认证及实际值班渠道。 [告警投递手册](OPERATIONS.md#告警投递与恢复通知)

### 2026-12-19 · PostgreSQL 模型停用与恢复演练

- 关联 FR-02、FR-05、FR-09、T06、T23、T26。通过两个本机 HTTP 实例及同一隔离 PostgreSQL 验证停用、跨实例读写和重启。两个实例并发提交同版停用后均读取版本 1，只有一条停用审计。词面检索、本人结构化订单及紧急导航仍可用，自然语言订单返回 503。
- 在测试 schema 中模拟恢复版本的审计写入失败。HTTP 返回 503，应用状态保持在停用版本 1。移除失败条件后按当前版本重试，成功提交恢复版本 2 和对应审计，另一实例恢复语义检索与自然语言订单。
- 沿用现有实现和迁移，新增实库 HTTP 回归。PostgreSQL 全组 7 项通过，含独立备份恢复。常规 Python 266 项通过，14 项按环境配置跳过。Ruff 与 Pyright 通过。正式供应商与目标环境权限仍待联验。 [演练手册](OPERATIONS.md#模型停用与恢复演练)

### 2026-12-19 · PostgreSQL 知识回滚演练

- 关联 FR-04、FR-09、T15、T21、T23。两个本机 HTTP 实例共用 PostgreSQL 和 pgvector。当前版本已替换前版时，回滚按预期在用版本校验，错误版本返回 409。
- 暂停测试 schema 的审计写入能力后，回滚返回 503。另一实例仍检索到当前版本，现行引用可见，旧引用返回 404。恢复审计表后重试并从另一实例重复提交，只产生一条回滚审计。向量检索和公开引用同时切换。再显式撤回前版，尝试从新版本回滚时返回 409。
- PostgreSQL 全组 8 项通过，含独立备份恢复。常规回归 266 项通过，15 项按环境配置跳过，Ruff 与 Pyright 通过。沿用现有业务实现和迁移。正式语料及目标环境发布权限仍待联验。 [回滚复跑步骤](OPERATIONS.md#知识版本回滚演练)

### 2026-12-19 · 独立评分输入与报告保护

- Red 运行 `python -m pytest -q tests/unit/test_m5_quality.py tests/integration/test_m5_quality_cli.py`，确认重复的越权披露字段会被后值覆盖，未评分记录中的未知意图未被拒绝。使用允许硬链接的临时目录另行复现报告与冻结输入指向同一文件。
- 评分前检查重复 JSON 字段及词表，报告先写入同目录临时文件再替换目标。回归覆盖重复安全字段、硬链接保护及替换失败后保留旧报告。300 条合成数据复验通过和紧急漏检的退出行为。
- 评分专项 9 项通过，含在允许硬链接的临时目录中完成的输入保护用例。常规 Python 269 项通过、16 项按环境条件跳过。Ruff 与 Pyright 通过。
- 正式数据、独立复核和发布审批仍待验收责任方确认。 [独立质量评测规程](M5_QUALITY.md)

### 2026-12-19 · 独立金标准预检

- 评分命令增加 `--check-gold`，在采集运行记录前检查 300 条总样本与各场景覆盖要求，并列出缺失场景、缺样本意图、必要槽位数、正例证据用例数及订单评分用例数。预检和评分复用同一组金标准检查，报告以金标准 SHA-256 对照。
- Red 运行 `python -m pytest -q tests/unit/test_m5_quality.py tests/integration/test_m5_quality_cli.py -k "preflight or mechanical or before_observations"`，验证原命令缺少预检入口，且在未提供运行记录时无法生成覆盖报告。
- Green 阶段评分专项 12 项、常规 Python 回归 272 项通过，16 项按环境条件跳过。Ruff 与 Pyright 通过。另用 300 条合成用例复验预检和评分的金标准 SHA-256、场景计数及覆盖判定一致。
- 正式独立用例与人工复核仍需验收方提交。 [复跑命令及报告说明](M5_QUALITY.md#3-运行与保存证据)

### 2026-12-19 · 独立评分逐用例复核

- 正式评分报告增加 `quality_findings`，按意图、必要槽位、检索、订单及引用复核列出用例 ID。缺证据用例返回检索结果时单列供人工复核，现行数值口径沿用原门槛。
- Red 运行 `python -m pytest -q tests/unit/test_m5_quality.py tests/integration/test_m5_quality_cli.py -k "multilabel or findings or identifies_review"`，验证原报告缺少待复核用例定位。
- Green 阶段评分专项 14 项、常规回归 274 项通过，16 项按环境条件跳过。Ruff 与 Pyright 通过。机械测试记录验证报告按用例 ID 去重和排序，且缺证据提示沿用原数值门槛。
- 正式数据、原始证据及人工复核仍由验收责任方提交。 [报告字段与复核方式](M5_QUALITY.md#3-运行与保存证据)

### 2026-12-19 · 评分前核对冻结金标准版本

- 评分命令增加可选的 `--expected-gold-sha256`。传入预检报告记载的摘要后，命令按实际读取的字节校验，报告记录是否核对。格式无效或摘要不符时退出 2，已有评分报告保留。
- Red 运行 `python -m pytest -q tests/unit/test_m5_quality.py tests/integration/test_m5_quality_cli.py -k "gold_digest or matches_the_preflight"`，验证原评分入口缺少指定摘要的核对行为。
- Green 阶段评分专项 20 项、常规回归 280 项通过，16 项按环境条件跳过。Ruff 与 Pyright 通过。300 条合成用例通过预检及摘要校验评分，更改文件字节后评分被拒绝，旧报告保持原样。
- 正式数据集仍由验收人员冻结并保管预检报告。 [评分复跑说明](M5_QUALITY.md#3-运行与保存证据)

## 9. M6 内部开发记录

### 2026-12-19 · 本轮回复评价

- 关联 P1 体验与 M6-T01。在已连接会话中，用户可对本人已保存的回复评价“有帮助”或“没帮助”。改选更新同一条会话记录，失败可重试。游客和直接返回的紧急导航沿用既有入口。
- Red 随 `npm run test:unit`、`npm run test:browser -- --workers 1 -g M6-T01` 及 `python -m pytest -q tests/e2e/api/test_turn_rating.py` 验证评价标记和入口缺失。Alembic `0012` 添加可空评价字段。
- Green 阶段常规 Python 282 项通过、16 项按环境条件跳过。8 项 PostgreSQL 实库回归、8 项前端单元、11 项 Playwright 用例通过，Ruff、Pyright、ESLint 与前端构建通过。用 Chrome、生产构建及实际本机 API 验证评价和改选，数据库中仅保留一条评价。SQLite 与 PostgreSQL 联验覆盖旧轮次升级后仍可读取和评价。
- 本切片在内部合成环境验收。阶段提示、问题反馈及客服交接继续按 P1 排期，M5 正式发布门禁单独跟踪。 [验收标准](PRODUCT_REQUIREMENTS.md#4-功能与验收矩阵) · [评价 HTTP 用例](tests/e2e/api/test_turn_rating.py)

### 2026-12-19 · 本轮问题反馈

- 关联 P1 体验与 M6-T02。本人已保存的回复可以选择回复内容、资料引用、订单结果或页面操作作为问题类别。失败保留选择，成功后可改选。评价和问题类别分别写入同一轮次的两个字段。
- Red 用 `npm run test:unit`、`npm run test:browser -- --workers 1 -g M6-T02` 和 `python -m pytest -q tests/e2e/api/test_turn_issue.py` 复现缺少类别规则、浏览器入口和保存接口。Alembic `0013` 添加问题类别字段。
- Green 阶段常规 Python 283 项通过、16 项按环境条件跳过。8 项 PostgreSQL 实库回归、9 项前端单元、12 项 Playwright 用例通过。Ruff、Pyright、ESLint 与构建通过。实际 Chrome 和本机 API 验证了评价后提交并改选问题类别，数据库保留两项独立状态。
- 当前验收范围为内部合成数据下的类别提交。阶段提示和人工客服交接继续按 P1 排期。 [问题反馈 HTTP 用例](tests/e2e/api/test_turn_issue.py)

### 2026-12-19 · 回复等待提示

- 关联 P1 体验与 M6-T03。游客和已连接用户发送后获得等待提示，超过 3 秒更新提示，收到成功响应头后显示读取状态。完整结果仍按服务端业务状态展示。超时、退出会话或完成时清理提示，手动重试保留会话请求 ID。
- Red 用 `npm run test:unit` 和 `npm run test:browser -- --workers 1 -g M6-T03` 确认缺少等待转换规则与可访问的回复进度。现行 JSON 契约保持兼容。
- Green 阶段 10 项前端单元、16 项 Playwright 及 13 项后端定向用例通过，ESLint 与前端构建通过。Chrome 和本机实际 HTTP 在合成延迟下复验等待、长等待、读取和最终紧急导航。浏览器回归另外覆盖会话退出、两种超时及重试。
- 当前交付范围为浏览器可确认的阶段提示。服务端阶段事件、正文流式交付及人工客服交接分别验收。 [阶段提示标准](PRODUCT_REQUIREMENTS.md#4-功能与验收矩阵) · [浏览器用例](tests/e2e/browser/consultation.spec.ts)

### 2026-12-19 · 人工客服预览与确认

- 关联 FR-10 P1 与 M6-T04。已连接用户可从本人已保存的回复查看拟发送的类型摘要及通用来源。确认时重新检查摘要与资料有效性，内容有变返回 409。客服未接入时展示不可用，工单号与状态由适配器回传。
- Red 用 `python -m pytest -q tests/unit/test_handoff.py tests/e2e/api/test_handoff.py` 和 `npm run test:browser -- --workers 1 -g M6-T04` 验证预览、确认和入口尚未实现。
- Green 阶段常规 Python 287 项通过、16 项按环境条件跳过。10 项前端单元、17 项 Playwright 用例通过，Ruff、Pyright、ESLint 和前端构建通过。合成数据验证资料撤回后旧预览失效、重复确认使用同一幂等键、客服不可用时没有工单，Chrome 和实际本机 API 验证了最小摘要与适配器返回的工单回执。
- 合成联验使用注入的客服替身和既有消息存储。真实客服系统、授权移交字段和工单状态映射仍待目标系统确认。 [交接标准](PRODUCT_REQUIREMENTS.md#4-功能与验收矩阵) · [交接 HTTP 用例](tests/e2e/api/test_handoff.py)

### 2026-12-21 · 服务端查询阶段事件

- 关联 P1 体验、FR-10 与 M6-T05。已连接会话按 `Accept` 协商可选的 NDJSON。确实开始查询时发一条阶段事件，完整校验与写回后发最终回复。紧急导航、工具未派发的轮次与普通客户端沿用 JSON。
- Red 运行 `npm run test:unit`、`npm run test:browser -- --workers 1 -g M6-T05` 和 `python -m pytest -q tests/e2e/api/test_conversation_tools.py -k m6_t05`，确认原入口只有终态 JSON，浏览器无法取得服务端阶段。
- Green 阶段常规 Python 290 项通过、16 项按环境条件跳过。12 项前端单元与 18 项浏览器用例通过，Ruff、Pyright、ESLint 和前端构建通过。Chrome 访问实际本机 API 时先收到查询进度，放行合成查询后才看到最终引用，随后紧急导航通过 JSON 返回。超时回归验证 504 事件、失败追踪和会话未写入结果。
- 隔离 Compose 使用真实 Nginx 和 PostgreSQL 复验。测试先通过同源网关收到进度事件，随后放行合成订单查询，核对本人订单、同请求 ID 重放和紧急导航 JSON 响应。3 项 Compose 联验通过。在测试网关忽略 `X-Accel-Buffering` 后，客户端在取得进度前读取超时。用原始镜像重建 API 和网关后，进度用例复验通过，测试容器、网络和数据卷已清理。
- 常规 Python 回归 290 项通过，17 项按环境条件跳过。Ruff 与 Pyright 通过。目标环境仍需经实际代理链联验。正文逐段交付及真实客服接入另行验收。 [阶段验收标准](PRODUCT_REQUIREMENTS.md#4-功能与验收矩阵) · [网关复跑步骤](OPERATIONS.md#查询进度经网关复跑)
