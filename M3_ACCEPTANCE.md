# M3 内部验收报告

版本 v0.2，2026-12-18。验收依据为[客户原稿 §9.1](PRD.md)、[产品需求](PRODUCT_REQUIREMENTS.md)和[交付路线图](ROADMAP.md)。

**结论**　M3 交互、故障降级和会话消息全链路超时通过本地合成验收。T06 和 T12 涉及的正式医疗审核、目标环境联验和对外发布验收仍待完成。

## 需求与证据

| 用例 | M3 验收结果 | 自动化证据 |
| --- | --- | --- |
| T02 · 信息缺失 | 头痛缺持续时间和严重程度时明确列出这两项；复合症状请求在缺项时不派发工具 | [追问](tests/e2e/api/test_dialogue.py) · [复合派发](tests/e2e/api/test_conversation_tools.py) |
| T03 · 已确认时长 | 报告“两天”后只问严重程度；应用重建后仍保留已确认值 | [跨轮追问](tests/e2e/api/test_dialogue.py) |
| T04 · 更正生效 | “两天”更正为“三天”后采用新值；复合续接使用最新槽位派发 | [槽位规则](tests/unit/test_dialogue.py) · [跨轮追问](tests/e2e/api/test_dialogue.py) · [复合续接](tests/e2e/api/test_conversation_tools.py) |
| T05 · 追问上限 | 达到五轮上限或明确拒答时停止追问，返回有限提示 | [上限与拒答](tests/e2e/api/test_dialogue.py) |
| T06 · 紧急优先 | 已有追问缺项时仍立即返回紧急导航；无有效凭据且无存储配置时也可返回该响应。正式规则和文案待专业审核 | [会话追问](tests/e2e/api/test_dialogue.py) · [无凭据入口](tests/e2e/api/test_messages.py) · [访客导航](tests/e2e/api/test_navigation.py) |
| T07 · 单独订单 | 同一请求 trace 包含订单规划与读取，未出现知识检索 span | [单路 trace](tests/e2e/api/test_conversation_tools.py) |
| T08 · 复合并行 | 两分支通过同步屏障相互等待，同一 trace 中两个 span 的时间区间重叠，汇合后同时返回知识引用和本人合成订单 | [并行与汇合](tests/e2e/api/test_conversation_tools.py) |
| T10 · 订单超时 | 注入订单超时后至多重试一次，返回知识结果和订单超时状态；截断等待后，迟到的订单计划未触发 SQL 读取 | [故障注入与工具等待预算](tests/e2e/api/test_conversation_tools.py) |
| T12 · 双路失败 | 双路故障注入返回整体及两分支不可用状态。应用使用固定提示，正式兜底文案待专业审核 | [双路故障注入](tests/e2e/api/test_conversation_tools.py) · [固定提示实现](healthassist/messages_api.py) |
| T19 · 检查点恢复 | 应用实例重建后从同一 SQLite 文件恢复加密等待点；旧快照可续接，损坏快照返回 503 并保留原轮次。上一切片另记录了独立 Uvicorn 进程重启验证 | [等待点恢复](tests/e2e/api/test_dialogue_pause.py) · [历史重启验证](ROADMAP.md#2026-12-18--langgraph-图内中断与恢复) |
| T20 · 重放与并行更新 | 并发提交相同请求仅保存一轮；并发补齐两个槽位未丢失值；过期的复合结果不能覆盖新轮次。复合重放保持任务 ID 并复验授权，知识单路重放过滤已撤回的引用 | [请求幂等](tests/e2e/api/test_messages.py) · [并行更新](tests/e2e/api/test_dialogue.py) · [重放与过期写回](tests/e2e/api/test_conversation_tools.py) |
| 全链路超时 · FR-06、FR-08 | 鉴权阻塞时返回带请求 ID 的 504；单路订单和复合工具均受剩余预算约束；提交前发现过期时回滚，同一请求 ID 可重试并幂等重放 | [已耗尽预算单元测试](tests/unit/test_conversation_deadline.py) · [请求超时、部分结果和回滚](tests/e2e/api/test_conversation_tools.py) |

## 全链路超时验证

- 会话消息 POST 从 ASGI 应用收到请求起计时，预留 1 秒供结果复验、写回和响应生成。工具截止时返回可核对的部分结果与超时状态。硬截止时生成 504，客户端可用同一请求 ID 重试。已开始提交的数据库事务如果最终成功，重试按现有幂等规则读取结果。正在运行的同步依赖可能晚于 HTTP 结束，工作线程数量有限，写事务在提交前检查截止时间。
- Red 阶段 5 项新增测试均因预期行为缺失而失败。过期预算仍触发知识检索，阻塞鉴权与未提交写入仍返回 200，单路和复合请求均等待慢订单规划完成。Green 阶段 5 项通过。
- 本机 Uvicorn 使用默认 10 秒预算，注入阻塞鉴权后在客户端计时 10.000 秒收到 504。响应带相同的请求 ID、追踪 ID 和禁止缓存标头。释放鉴权阻塞后，历史为空。同一请求 ID 重试成功并重放，历史只新增一轮。该联验用于确认实际 HTTP 响应及幂等行为。

## 未完成的验收项

- **目标环境联验**　当前用例使用本机 SQLite 与受控外部依赖。真实 PostgreSQL 的事务与并发语义、平台身份和订单服务、模型与检索供应商，以及真实部署环境的负载和延迟分位仍需联验。
- **正式质量与医疗验收**　独立质量评测、风险规则与导航文案审核、双路失败兜底审核仍待完成。对外试点按 M5 发布门禁决策。

## 复跑记录

环境为本机 Windows，Python 3.12.4、SQLite 3.45.3、LangGraph 1.2.9、FastAPI 0.135.1、pytest 7.4.4。API 端到端通过 FastAPI TestClient 和迁移后的临时 SQLite 文件运行。两次 pytest 均产生一条当前环境的 `RequestsDependencyWarning`，测试退出码均为 0。

| 检查 | 结果 |
| --- | --- |
| M3 定向回归 | 48 项通过 |
| 全量回归 | 140 项通过 |
| Ruff | 检查通过，72 个文件格式符合要求 |
| Pyright | 0 错误，0 警告 |

从仓库目录用 PowerShell 运行。Ruff 使用当前机器已安装的可执行文件。

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
.\.venv\Scripts\python.exe -m pytest -q --tb=short tests/unit/test_conversation_deadline.py tests/e2e/api/test_conversation_tools.py -k 'deadline_includes or deadline_bounds or timed_out_write or expired_lookup'
$m3Tests = @(
    'tests/unit/test_conversation_deadline.py',
    'tests/unit/test_dialogue.py', 'tests/unit/test_dialogue_pause.py',
    'tests/unit/test_dialogue_routing.py', 'tests/unit/test_messages.py', 'tests/unit/test_navigation.py',
    'tests/e2e/api/test_dialogue.py', 'tests/e2e/api/test_dialogue_pause.py',
    'tests/e2e/api/test_conversation_tools.py', 'tests/e2e/api/test_messages.py',
    'tests/e2e/api/test_navigation.py'
)
.\.venv\Scripts\python.exe -m pytest -q --tb=short @m3Tests
.\.venv\Scripts\python.exe -m pytest -q --tb=short
& 'F:\anaconda3\envs\zotero-pdf2zh-next-venv\Scripts\ruff.exe' check .
& 'F:\anaconda3\envs\zotero-pdf2zh-next-venv\Scripts\ruff.exe' format --check .
.\.venv\Scripts\python.exe -m pyright --pythonpath .\.venv\Scripts\python.exe
```
