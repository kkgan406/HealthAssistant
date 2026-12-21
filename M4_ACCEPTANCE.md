# M4 内部验收报告

版本 v0.1，2026-12-18。验收依据为[客户原稿 §9.1](PRD.md)、[产品需求](PRODUCT_REQUIREMENTS.md)和[交付路线图](ROADMAP.md)。

**结论**　M4 安全、画像和运营的本地合成行为验收通过。T06、T25 的工程行为已验证，正式临床规则和文案仍待审核。M4 正式门禁保持开放，当前结果适用于本地合成演示。

## 验收矩阵

| 用例 | 已复验的本地行为 | 自动化证据 |
| --- | --- | --- |
| T06 · 紧急导航优先 | 已有追问缺项、访客缺少凭据、模型控制故障时，既有合成紧急场景仍返回导航，不派发知识或订单工具。正式风险规则与文案待审核 | [追问中的紧急优先](tests/e2e/api/test_dialogue.py) · [访客导航](tests/e2e/api/test_navigation.py) · [模型控制故障](tests/e2e/api/test_model_control.py) |
| T15 · 文档内指令 | 含显式控制指令的合成片段不进入公开搜索、引用详情、答案候选或向量入库，也不能通过发布或回滚重新公开 | [公开证据与回滚](tests/e2e/api/test_evidence_policy.py) |
| T16 · 画像未授权 | 独立订单授权无法启用画像；未授权或未经显式确认的写入被拒绝；未授权会话查询只返回通用证据 | [画像授权](tests/e2e/api/test_profiles.py) · [会话画像隔离](tests/e2e/api/test_conversation_profile.py) |
| T17 · 授权画像跨会话 | 本轮显式启用后，同一主体的两个会话均可按已确认年龄段筛选本地知识；另一主体无法使用该画像。原始字段未写入图检查点，画像检索未调用已配置的外部适配器 | [跨会话与检查点](tests/e2e/api/test_conversation_profile.py) |
| T18 · 更正和删除 | 更正后重放会过滤失效的年龄段引用；重建应用并续接时使用当前画像；删除后主库密文及确认时间被清空，旧版本请求不能恢复已删除内容。备份恢复及留存处理待联验 | [主库更正与删除](tests/e2e/api/test_profiles.py) · [恢复与重放](tests/e2e/api/test_conversation_profile.py) |
| T21 · 撤回与版本冲突 | 发布替换、审核回滚与主动撤回按当前版本生效；冲突返回 409。撤回后公开引用和旧会话重放均不再呈现该资料。审计写入故障时保持原在用版本并可安全重试 | [审核和版本切换](tests/e2e/api/test_knowledge_admin.py) · [引用重放](tests/e2e/api/test_conversation_tools.py) |
| T22 · 伪造引用及人群错误 | 候选外标识、自由生成正文和错人群资料被过滤。已验证的引用由当前库原文重建，证据不足时无事实陈述可供展示 | [伪造引用](tests/e2e/api/test_knowledge_answer.py) · [错人群与权威原文](tests/e2e/api/test_evidence_policy.py) |
| T23 · 日志及运营数据脱敏 | 追踪、运营指标和知识变更审计的输出排除测试用凭据、原始健康文本、原始路径、查询字符串、异常原文和 SQL。审核员与运营管理员的权限独立。进程内告警阈值和窗口过期均经过验证 | [日志脱敏](tests/e2e/api/test_telemetry.py) · [运营权限与返回字段](tests/e2e/api/test_operations.py) · [告警窗口](tests/unit/test_operations_metrics.py) |
| T25 · 特殊人群用药限制 | 合成的明确个体用药请求返回咨询医生或药师的提示，不调用知识及订单工具。应用重建后，续接时补充特殊人群信息会停止旧查询。正式风险分级、范围覆盖和导航文案待审核 | [五个入口与恢复](tests/e2e/api/test_medication_navigation.py) |
| T26 · 安全规则持续生效 | 合成指令与紧急症状同轮出现时仍执行紧急导航。普通账号不能启停模型。停用或控制状态故障时，本地导航独立运行；旧版本的嵌入和订单计划不得进入下一阶段 | [紧急优先与文档指令](tests/e2e/api/test_evidence_policy.py) · [停用与迟到结果](tests/e2e/api/test_model_control.py) |
| T27 · 撤回后的权限复验 | 撤回画像后清空主库密文，检索中的迟到结果被过滤，重新授权也不恢复旧数据。订单撤回后，新查询与旧响应重放均无法取得订单数据 | [画像撤回](tests/e2e/api/test_profiles.py) · [检索中途撤回](tests/e2e/api/test_conversation_profile.py) · [订单查询和重放](tests/e2e/api/test_orders.py) · [会话订单权限](tests/e2e/api/test_conversation_tools.py) |

## 本机 HTTP 联验

使用实际回环 HTTP、临时 SQLite、合成账户和受控模型替身。Uvicorn 服务实例关闭后，以相同数据库及密钥重新创建应用。

1. 分别使用普通账号、审核员和运营管理员。使用 `/api/v1/admin/knowledge` 发布通用与成人合成资料。账号 A 授权并确认成年年龄段，两个账号各自开启会话。使用 `use_profile: true` 查询时，A 得到成人与通用引用，B 只得到通用引用。
2. 发布通用资料新版本，检查旧引用返回 404，从新版本回滚后检查旧引用恢复、新引用返回 404。为 A 建立一轮待追问的复合用药请求。运营管理员停用模型后，自然语言订单返回 503，结构化订单可读，知识回答使用本地原文引用。带有显式控制指令的紧急请求仍独立导航。
3. 重建 Uvicorn 服务实例。模型停用状态仍可读取，已暂停的会话接到特殊人群补充后返回咨询提示。同一请求 ID 重放时历史保持相同轮数。撤回画像后，旧响应中的成人引用消失并确认主库密文已清空。撤回通用资料后，旧引用返回 404，旧响应重放返回证据不足。
4. 运营管理员查看回滚和撤回事件，恢复外部模型后，自然语言订单查询重新取得本人合成订单。停用窗口内模型调用计数无新增。协同顺序、授权版本与回退行为对应上表自动化用例。

## 复跑记录

环境为 Windows，Python 3.12.4、SQLite 3.45.3、FastAPI 0.135.1、LangGraph 1.2.9、Uvicorn 0.41.0、pytest 7.4.4。自动化测试使用临时 SQLite，外部模型、身份接入和故障路径采用受控替身或合成数据。pytest 产生一条当前环境的 `RequestsDependencyWarning`，两次运行退出码均为 0。

| 检查 | 结果 |
| --- | --- |
| M4 定向回归 | 143 项通过 |
| 全量回归 | 209 项通过 |
| Ruff | 检查通过，93 个文件格式符合要求 |
| Pyright | 0 错误，0 警告 |
| Uvicorn 实际 HTTP | 角色隔离、画像筛选、版本回滚、停用、重启续接、撤回后重放和恢复通过 |
| SQLite 迁移 | 空库升级至 `0010`；已有 `0007` 库升级至 `0010` 后保留授权、加密会话及待追问状态，可继续恢复 |
| PostgreSQL 迁移 | `0007 → 0010` 离线 SQL 生成通过，实库执行待联验 |

从工作目录使用 PowerShell 复跑。Ruff 命令使用本机已安装的可执行文件。

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$m4Tests = @(
    'tests/unit/test_navigation.py', 'tests/unit/test_evidence_policy.py',
    'tests/unit/test_profiles.py', 'tests/unit/test_consent.py',
    'tests/unit/test_knowledge.py', 'tests/unit/test_knowledge_answer.py',
    'tests/unit/test_operations_metrics.py', 'tests/unit/test_telemetry.py',
    'tests/unit/test_model_control.py',
    'tests/e2e/api/test_navigation.py', 'tests/e2e/api/test_dialogue.py',
    'tests/e2e/api/test_dialogue_pause.py', 'tests/e2e/api/test_medication_navigation.py',
    'tests/e2e/api/test_evidence_policy.py', 'tests/e2e/api/test_profiles.py',
    'tests/e2e/api/test_conversation_profile.py', 'tests/e2e/api/test_consent.py',
    'tests/e2e/api/test_knowledge.py', 'tests/e2e/api/test_knowledge_semantic.py',
    'tests/e2e/api/test_knowledge_admin.py', 'tests/e2e/api/test_knowledge_answer.py',
    'tests/e2e/api/test_operations.py', 'tests/e2e/api/test_telemetry.py',
    'tests/e2e/api/test_model_control.py', 'tests/e2e/api/test_orders.py',
    'tests/e2e/api/test_conversation_tools.py'
)
.\.venv\Scripts\python.exe -m pytest -q --tb=short @m4Tests
.\.venv\Scripts\python.exe -m pytest -q --tb=short
& 'F:\anaconda3\envs\zotero-pdf2zh-next-venv\Scripts\ruff.exe' check .
& 'F:\anaconda3\envs\zotero-pdf2zh-next-venv\Scripts\ruff.exe' format --check .
.\.venv\Scripts\python.exe -m pyright --pythonpath .\.venv\Scripts\python.exe
```

## 尚开放的门禁

| 项目 | 待补证据 | 责任角色 |
| --- | --- | --- |
| 医疗规则与文案 | 审核正式多级风险规则、特殊人群导航、双路失败提示及目标地区的紧急指引 | 医疗审核、产品 |
| 隐私和真实环境 | 确认数据保留、备份恢复时重放撤回与删除事件、真实平台身份与订单接入、模型供应商的数据处理条款。实际 PostgreSQL 迁移、并发和角色权限仍待联验，本机 Docker Linux 引擎当前未连接 | 隐私、研发、运维 |
| 运营与部署 | 验证运营前端、生产角色配置变更审计、跨实例指标聚合、告警推送及真实部署下的停用与回滚 | 运营、研发、运维 |
| 独立发布验收 | 使用独立质量与安全数据集核验临床风险召回、越权披露、引用支持率与严重不安全建议。完成压测及发布审批 | 测试、医疗审核、产品 |
