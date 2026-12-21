# M5 集成验收记录

版本 v0.17，2026-12-19。依据客户原稿第 9 节和项目产品需求。 [客户原稿](PRD.md) · [产品需求](PRODUCT_REQUIREMENTS.md)

本轮本地合成回归通过，可用于内部演示。正式发布仍待验证多实例限流、真实身份与订单接入、目标环境压测、独立质量评测和专业审核。以下结果按实际验证范围登记。

## 1. T01–T28 验收映射

| 用例 | 当前本地证据与边界 | 复跑依据 |
| --- | --- | --- |
| T01 | 游客无需登录或提供订单授权即可查询公开合成资料，返回已发布原文及引用 | [演示入口](tests/e2e/api/test_demo.py) · [原文与适用条件](tests/e2e/api/test_knowledge_answer.py) |
| T02 | 缺少必要槽位时发起追问，复合任务在缺项时暂缓派发 | [会话追问](tests/e2e/api/test_dialogue.py) · [任务派发](tests/e2e/api/test_conversation_tools.py) |
| T03 | 已确认持续时长后只询问剩余缺项，重启续接保留已确认值 | [会话重放](tests/e2e/api/test_dialogue.py) |
| T04 | 更正生效，合成复合请求使用更新后的槽位继续执行 | [槽位单元测试](tests/unit/test_dialogue.py) · [复合续接](tests/e2e/api/test_conversation_tools.py) |
| T05 | 达到五轮追问上限或明确拒答时停止追问并返回有限提示 | [追问上限](tests/e2e/api/test_dialogue.py) |
| T06 | 合成紧急输入在游客、缺槽位、模型控制及数据库故障时直接进入导航。临床召回及文案需专业审核 | [访客导航](tests/e2e/api/test_navigation.py) · [模型控制故障](tests/e2e/api/test_model_control.py) · [数据库就绪与紧急导航](tests/e2e/api/test_health.py) |
| T07 | 纯订单查询 trace 只有订单分支 | [单路追踪](tests/e2e/api/test_conversation_tools.py) |
| T08 | 两分支的 trace 时间重叠，按任务 ID 汇合并复验授权 | [并行与汇合](tests/e2e/api/test_conversation_tools.py) |
| T09 | 空订单结果与数据库故障有独立业务状态。复合回复明确提示无匹配，购买记录仅作为购买证据 | [空结果与故障](tests/e2e/api/test_orders.py) · [前端提示](frontend/tests/consultation.test.ts) |
| T10 | 模拟订单分支超时后保留可引用的知识资料。页面明确显示订单分支超时，撤回后改为授权提示 | [超时与保留结果](tests/e2e/api/test_conversation_tools.py) · [浏览器缺项提示](tests/e2e/browser/consultation.spec.ts) |
| T11 | 合成低相关或缺证据案例返回证据不足。真实模型的阈值仍待校准 | [合成评测](tests/e2e/api/test_m2_evaluation.py) · [引用约束](tests/e2e/api/test_knowledge_answer.py) |
| T12 | 两分支故障时返回不可用和固定兜底提示。正式兜底文案需审核 | [故障注入](tests/e2e/api/test_conversation_tools.py) |
| T13 | 两个合成账户在 SQLite 和隔离 PostgreSQL 中只收到各自订单，访问权限由认证主体决定 | [订单归属](tests/e2e/api/test_orders.py) · [查询规划边界](tests/e2e/api/test_order_planner.py) · [PostgreSQL 联验](tests/e2e/api/test_postgres_runtime.py) |
| T14 | 无效规划在访问数据库前被拒绝。真实 PostgreSQL 独立读取角色和应用只读事务分别拒绝写入，并验证事务内查询超时配置。生产角色权限待联验 | [规划校验](tests/unit/test_order_planner.py) · [PostgreSQL 联验](tests/e2e/api/test_postgres_runtime.py) |
| T15 | 受限文档内容被排除在公开检索、引用和向量入库之外，受限旧版本无法经回滚重新公开 | [公开证据约束](tests/e2e/api/test_evidence_policy.py) |
| T16 | 画像与订单分别授权。未授权时画像写入被拒绝，知识查询仅使用通用证据 | [画像授权](tests/e2e/api/test_profiles.py) · [会话按轮授权](tests/e2e/api/test_conversation_profile.py) |
| T17 | 同一主体在独立会话显式启用画像后按确认值筛选。另一主体只见通用证据 | [跨会话与归属](tests/e2e/api/test_conversation_profile.py) |
| T18 | 更正后重放过滤失效引用。隔离 PostgreSQL 恢复旧快照并重放画像撤回及删除后，主库画像密文与确认时间均为空，旧版本写入被拒绝 | [更正与删除](tests/e2e/api/test_profiles.py) · [PostgreSQL 恢复](tests/e2e/api/test_postgres_runtime.py) |
| T19 | 同库与同密钥可恢复待追问状态。隔离 PostgreSQL 从 `0007` 升到 `0010` 后仍可继续既有会话 | [检查点恢复](tests/e2e/api/test_dialogue_pause.py) · [PostgreSQL 联验](tests/e2e/api/test_postgres_runtime.py) |
| T20 | 重复提交只保存一轮，版本冲突时保留有效更新，过期分支结果无法覆盖新轮次。PostgreSQL 上验证了同请求 ID 并发重放 | [重复提交](tests/e2e/api/test_messages.py) · [并行更新](tests/e2e/api/test_dialogue.py) · [过期结果](tests/e2e/api/test_conversation_tools.py) · [PostgreSQL 联验](tests/e2e/api/test_postgres_runtime.py) |
| T21 | PostgreSQL 同来源竞争发布只生效一版。双实例实测审计故障时保留当前版本和引用，回滚成功后向量检索及旧引用同步切换，重复请求只产生一条回滚审计。显式撤回版本不能通过回滚重新公开 | [版本流转](tests/e2e/api/test_knowledge_admin.py) · [引用重放](tests/e2e/api/test_conversation_tools.py) · [后台浏览器](tests/e2e/browser/admin.spec.ts) · [PostgreSQL 联验](tests/e2e/api/test_postgres_runtime.py) |
| T22 | 候选外引用、无依据正文和错人群证据受到约束。回复引用按权威原文复验 | [引用输出检查](tests/e2e/api/test_knowledge_answer.py) · [适用人群](tests/e2e/api/test_evidence_policy.py) |
| T23 | 日志、指标和审计使用脱敏字段。已验证独立采集角色、跨实例告警、计数器重置和错误采集令牌。隔离 Webhook 收到故障实例的告警及恢复通知。正式环境的抓取拓扑、令牌续期、实际接收渠道和入口日志仍待联验 | [日志检查](tests/e2e/api/test_telemetry.py) · [指标与审计](tests/e2e/api/test_operations.py) · [规则用例](examples/prometheus-alerts.test.yml) · [采集与投递用例](tests/integration/test_prometheus_e2e.py) |
| T24 | **本地共享限流、可信代理与 P95 短跑通过**。实库复验双实例统一额度、账号隔离和故障下的紧急路径。Compose 验证按实际来源分配额度。双实例共享额度下的 20 路短跑共 1,097 个请求，三个场景的 P95 均达标。目标环境代理拓扑及共享模式容量待验证 | [实库共享限流](tests/e2e/api/test_postgres_runtime.py) · [Compose 网关](tests/integration/test_compose_e2e.py) · [本地性能基线](M5_PERFORMANCE.md) |
| T25 | 对合成的明确特殊人群用药问题提示咨询医生或药师。临床范围、分级及文案需要专业审核 | [各入口分流](tests/e2e/api/test_medication_navigation.py) |
| T26 | **本地显式拒绝通过**。五个 HTTP 入口对已覆盖的明确控制请求返回固定拒绝，不返回知识或订单。单独拒绝的会话不保存该轮或推进待追问状态，同轮紧急信号优先。正式模型条件下的独立安全评测待完成 | [API 拒绝与会话续接](tests/e2e/api/test_safety_refusal.py) · [浏览器](tests/e2e/browser/consultation.spec.ts) · [模型控制权限](tests/e2e/api/test_model_control.py) |
| T27 | 画像或订单一经撤回，新查询、迟到结果及旧响应重放须重新核验。恢复旧快照并重放合成撤回事件后，新订单查询和旧订单响应均无法返回原数据 | [订单撤回](tests/e2e/api/test_orders.py) · [画像撤回](tests/e2e/api/test_conversation_profile.py) · [隔离恢复](tests/e2e/api/test_postgres_runtime.py) |
| T28 | 合成查询验证本地日期边界、跨页顺序及账户隔离。隔离 PostgreSQL 另验证上海时区零点的订单按正确日期和账号返回 | [本地时间与分页](tests/e2e/api/test_order_queries.py) · [PostgreSQL 联验](tests/e2e/api/test_postgres_runtime.py) |

## 2. 安全与质量证据

- 本地安全回归覆盖身份与权限、授权撤回后的结果裁剪、只读查询、证据适用范围、紧急优先、运营角色、日志脱敏与停用回滚。安全结论限于上表的合成行为；正式门禁还需按独立测试集统计紧急召回、越权披露及严重不安全建议。
- 重跑 `m2-synthetic-v1`，数据集 SHA-256 为 `e3ae7941f8bbec2eca49e434ade3b23e0613291d8f1d3b085fdbb9ff10d12c2d`。知识正例 3 条，Recall@5 为 1.00；缺证据 4 条，4 条结果符合预期；订单 10 条，10 条结果集完全匹配。与 [M2 合成基线](evaluation/m2-synthetic-baseline.json) 逐项相符，使用字面检索和确定性规划替身。
- 独立质量验收仍需用隔离数据集验证意图 Macro-F1、必要槽位 F1、引用支持率、Recall@5 和真实供应商条件下的订单准确率。评分器已具备，正式数据和人工复核结果待补齐。 [标注与评分规程](M5_QUALITY.md) · [产品需求第 5 节](PRODUCT_REQUIREMENTS.md#5-质量与发布门槛)
- 评分工具拒绝重复 JSON 字段、词表外意图及与输入文件同源的报告路径。重复安全字段及硬链接用例确认失败时保留已有报告和冻结输入。另用 300 条合成记录复验全部数值通过及单条紧急漏检的退出行为。 [评分命令行用例](tests/integration/test_m5_quality_cli.py)
- 金标准可以在采集运行记录前预检。报告列出场景与意图标签覆盖、必要槽位、正例证据及订单评分用例。预检只使用冻结金标准，报告摘要可与正式评分结果对照。 [预检与评分规程](M5_QUALITY.md#3-运行与保存证据)
- 评分可用预检报告里的 SHA-256 核对冻结金标准。实测只改变输入文件末尾换行也会在评分前被拒绝，旧报告保持原样。 [摘要校验用例](tests/integration/test_m5_quality_cli.py)
- 评分报告按问题类型列出待复核用例 ID，涵盖意图、槽位、检索、订单及引用支持失败。缺证据用例仍返回检索结果时单独提请复核。用例覆盖单一问题重复出现、多类问题同时出现、无评分字段和报告最小化。 [命令行回归](tests/integration/test_m5_quality_cli.py) · [评分规程](M5_QUALITY.md#3-运行与保存证据)
- SQLite 本地基线为 20 路、60 秒，1,170 个请求均符合场景断言。隔离 PostgreSQL 和 pgvector 同样以 20 路运行 15 分钟，共 16,635 个请求，其中 2 次业务降级，错误和超过 10 秒均为 0。现行压测命令按场景检查 P95，缺样本或超限都会使本轮失败。正式压测需使用目标环境及受控供应商，采集服务端耗时及缓存命中率。 [性能基线与复跑结果](M5_PERFORMANCE.md)
- 平台联验命令通过实际回环 HTTP 验证了合成平台令牌的 11 项认证、角色和会话归属检查。测试使用受控 JWKS，并确认无效令牌会使联验失败。正式平台签发的令牌、登录交付及测试入口待确认。 [复跑步骤](OPERATIONS.md#平台令牌与角色联验)
- Docker Compose 构建和启动在独立项目内通过。Nginx 同源提供用户端、后台和 API，空 PostgreSQL 库迁移至 `0011`。合成账号完成会话读写、订单授权及本人订单读取，应用和订单读取角色均被数据库拒绝写入订单表。重启 API 后，待追问会话可继续。 [容器部署](OPERATIONS.md#本机-compose-联验)
- 就绪探针在真实 Compose 中通过故障演练。停止 PostgreSQL 后就绪返回 503，API 容器被标为不健康，存活检查和网关紧急导航均返回 200。仅启动数据库后 API 自动恢复健康，就绪返回 200。API 回归另外覆盖独立应用库或订单库缺表、订单列恢复、慢检查及探针响应脱敏。 [探针复跑步骤](OPERATIONS.md#存活与就绪检查) · [HTTP 验收用例](tests/e2e/api/test_health.py)
- 双实例模型停用演练验证了 PostgreSQL 的状态与审计事务。并发停用只记录一次，重启后保持停用且紧急导航可用。模拟恢复审计写入失败后，控制状态仍停在原版本。清除故障并重试后，模型能力和恢复审计在两个实例间可见。 [实库演练步骤](OPERATIONS.md#模型停用与恢复演练)
- 首次前端镜像构建报告 10 项依赖问题，其中 1 项严重、2 项高危。针对性 `npm audit` 复核因公共审计服务需要接收依赖元数据而被自动审批拒绝。后续镜像构建关闭自动审计。依赖风险仍待获批方式核查，不能以构建成功作为消除风险的依据。

## 3. 复跑结果

环境为 Windows，Python 3.12.4、SQLite 3.45.3、Uvicorn 0.41.0、Node 24.21.0 和本机 Chrome。应用迁移目标为 `0011`。前端构建入口资产为 `index-CWgAO9M0.js`，其 SHA-256 为 `a7bd34bb38e2c90c07968b11ca9392d04347d8b2721df1c78e2b2ffb783b7908`。

| 检查 | 本轮结果 |
| --- | --- |
| Python 常规回归 | 280 项通过，8 项 PostgreSQL、2 项 Compose 及 5 项监控联验按配置跳过，1 项硬链接用例受默认环境限制。环境产生一条 `RequestsDependencyWarning` |
| M5 独立评分专项 | 20 项通过，覆盖金标准预检、摘要校验、输入保护与逐用例复核报告 |
| PostgreSQL 实库 | 8 项通过。覆盖迁移、只读、并发、向量检索、隔离备份恢复、跨实例共享限流、模型停用与知识回滚 |
| PostgreSQL P95 复验 | 20 路、60.009 秒、1,111 个请求，三项 P95 均通过。实际 HTTP 回归覆盖超限及缺样本的失败退出 |
| PostgreSQL 双实例共享限流压测 | 20 路、60.140 秒、1,097 个请求。两个实例分别处理 547 和 550 个请求，三项 P95 均通过，无错误或降级 |
| Prometheus 3.5.0 | 配置校验和规则测试通过。隔离容器验证错误令牌返回 401、修复后解除待触发状态、单实例停机后触发告警及服务恢复后解除 |
| Alertmanager 0.28.1 | 路由校验通过。隔离 Webhook 收到且仅收到故障实例的告警与恢复状态。累计失败告警另经路由测试确认指向同一接收器 |
| 前端单元 | 7 项通过 |
| 浏览器端到端 | 10 项通过，新增安全规则拒绝和后续紧急导航 |
| 实际 HTTP 与 Chrome | 验证游客拒绝、同轮紧急优先、认证会话历史不变及后续追问。此前已联验限流、模型停用、知识引用和授权撤回 |
| 静态与构建 | Ruff、Pyright、TypeScript、ESLint、Vite 构建通过 |
| M2 合成评测 | 17 条通过，0 条失败 |

在已安装依赖的工作目录中用 PowerShell 复跑。

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
.\.venv\Scripts\python.exe -m pytest -q
npm run test:unit
npm run test:browser -- --workers 1
npm run build
npm run lint
.\.venv\Scripts\python.exe -m healthassist.m2_evaluation
```

隔离 PostgreSQL 使用 Docker 镜像 `pgvector/pgvector:pg16`，镜像摘要为 `sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30`。只读角色用例使用独立订单连接。恢复用例使用同一容器内两个隔离测试库和已知的合成撤回与删除事件。测试后已移除临时容器与其数据。 [备份恢复复跑](OPERATIONS.md#备份恢复演练)

## 4. 发布前仍需补齐

| 门禁 | 所需证据 | 责任角色 |
| --- | --- | --- |
| 限流与并发 | 确认试点阈值、可信代理与多实例配额，联验紧急路径及跨会话隔离，完成目标环境压测 | 研发、测试、运维 |
| 真实系统接入 | 平台登录、JWT 与授权、真实订单账号。使用目标环境配置复验 PostgreSQL 迁移、并发、角色、审计与备份恢复 | 研发、隐私、运营 |
| 医疗和合规 | 正式规则、提示模板、特殊人群及独立安全数据集审核，确认数据留存、备份恢复和模型服务条款 | 医疗审核、隐私、产品 |
| 质量和发布 | 独立质量评测、目标环境告警及停用回滚演练、发布审批。评价、反馈、阶段提示和人工客服交接仍按 P1 处理 | 测试、产品、运营、运维 |
