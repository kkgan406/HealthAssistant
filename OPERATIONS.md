# 智康助手部署与故障手册

版本 v0.9，2026-12-21。适用于本地合成演示及目标环境联验准备。

## 1. 本地合成演示

在项目根目录使用 Python 3.12 和 Node 24。以下 PowerShell 命令安装依赖、构建前端并启动同源演示。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[dev]'
npm ci
npm run build
.\.venv\Scripts\python.exe -m examples.run_demo --port 8000
```

服务监听 `127.0.0.1`。打开 `http://127.0.0.1:8000/` 或 `http://127.0.0.1:8000/admin`。启动终端会显示临时令牌文件路径，从文件中取等号后的值。演示命令自动迁移临时 SQLite 库，写入合成订单并发布一份合成知识。知识使用字面检索，自然语言订单使用现有确定性测试替身。每次运行生成新令牌和密钥，正常停止后清理临时库和令牌文件。异常终止后新运行会使用新的临时目录。

| 场景 | 操作 | 可观察结果 |
| --- | --- | --- |
| 游客科普 | 询问“合成订单资料”，展开返回的引用 | 查看已发布的合成原文和来源 |
| 游客紧急导航 | 提交合成问句“胸痛、呼吸困难” | 返回紧急就医提示，无需令牌 |
| 订单隔离与撤回 | 用 `user_a` 连接并授权订单查询，询问“我最近买过什么？”，撤回后退出。用 `user_b` 重复查询 | A 仅见合成商品 A，B 仅见合成商品 B，撤回后页面清除先前订单结果 |
| 画像 | 用用户令牌单独授权画像，保存成年年龄段，再撤回画像授权 | 需确认变更，撤回后界面清除画像 |
| 知识版本 | 用 `reviewer` 登录知识审核。复制 `examples/knowledge-demo.json`，将 `version` 改成 `v2` 后导入。预览、审核、发布，再选择 `v1` 并确认回滚 | 发布时显示在用版本 `v1`，回滚时显示在用版本 `v2` |
| 运营权限与停用 | 用 `operator` 登录运行监控，查看知识审计，再确认停用和启用模型。用该令牌尝试连接知识审核 | 显示版本变更和模型审计，知识审核拒绝该角色 |

需要测量响应时间时，另起终端指向一份新启动的演示实例。将 `$demoTokens` 设为演示终端显示的令牌文件路径。

```powershell
.\.venv\Scripts\python.exe -m examples.load_demo --port 8000 --tokens $demoTokens --workers 20 --seconds 60
```

默认运行 20 路、900 秒，每路收到响应后等待 1 秒再发下一请求。脚本在计时前为两名合成用户授予订单查询权限并建立会话，故压测实例应与人工演示分开。JSON 报告包含各场景的 P50/P95/P99、吞吐量、错误率、降级率和超过 10 秒的请求数。`p95_checks` 列出各场景阈值及结果，`passed` 汇总本轮判定。任一场景缺样本、P95 超限，或出现错误、降级、超过 10 秒的请求时，退出码为 1。缓存命中率无数据时输出 `null`。 [M5 本地性能基线](M5_PERFORMANCE.md)

复跑以吞吐量为目的的本地基线时，可在启动专用演示实例前把 `HEALTHASSIST_PUBLIC_QUERIES_PER_MINUTE` 设为 `600`，把 `HEALTHASSIST_USER_QUERIES_PER_MINUTE` 设为 `300`。本机负载共享一个回环地址和两个合成账号。使用试点阈值验证限流时，记录各类 429 的数量及紧急路径结果。

需要复跑 PostgreSQL 和 pgvector 的本机吞吐场景时，使用 `python -m examples.load_postgres --seconds 900` 启动一次性容器与应用。增加 `--shared-quota` 可同时运行两个应用实例，两者共享 PostgreSQL 限流。两种模式均使用 20 路合成会话、模型替身与上述压测额度，完成后清理临时实例。双实例报告中的 `requests_by_instance` 应显示两个实例都有测量请求。 [M5 本地性能基线](M5_PERFORMANCE.md)

## 2. 目标环境部署

### 本机 Compose 联验

在启动前为迁移、应用及订单读取角色分别注入随机十六进制密码，另外注入独立的消息和画像 Fernet 密钥。以下命令在项目根目录生成本次测试使用的值并启动服务。使用既有数据卷时复用此前配置的密码和密钥。

```powershell
$env:HEALTHASSIST_COMPOSE_DB_PASSWORD = python -c "from secrets import token_hex; print(token_hex(32))"
$env:HEALTHASSIST_COMPOSE_APP_PASSWORD = python -c "from secrets import token_hex; print(token_hex(32))"
$env:HEALTHASSIST_COMPOSE_READER_PASSWORD = python -c "from secrets import token_hex; print(token_hex(32))"
$env:HEALTHASSIST_MESSAGE_KEY = .\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
$env:HEALTHASSIST_PROFILE_KEY = .\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
$env:HEALTHASSIST_DEMO_TOKEN_A = python -c "from secrets import token_urlsafe; print(token_urlsafe(32))"
docker compose up --build -d --wait
```

Nginx 默认只公布 `http://127.0.0.1:8080`，同时提供 `/`、`/admin`、静态资源和 `/api/`。数据库和 FastAPI 没有主机端口。Alembic 完成后才启动应用，运行期间使用独立应用角色和只读订单角色。Nginx 以自己的网络对端为准写入转发头，Uvicorn 只信任网关网络中的 Nginx 地址。

网关网络默认用 `172.30.240.0/24`，动态分配范围为 `172.30.240.128/25`，Nginx 固定使用 `172.30.240.2`。若与现有 Docker 网络重叠，通过 `HEALTHASSIST_COMPOSE_EDGE_SUBNET`、`HEALTHASSIST_COMPOSE_EDGE_DYNAMIC_RANGE` 和 `HEALTHASSIST_COMPOSE_PROXY_IP` 同步替换。Nginx 地址应位于网段内，避开动态分配范围和网关。目标环境如有额外的负载均衡或 TLS 终止层，按实际代理链复验地址转发。

本机仅需合成订单时执行 `docker compose run --rm --no-deps migrate python -m healthassist.seed_orders`。随后以当次用户 A 的令牌验证会话、订单授权及结构化订单查询。自然语言订单和语义检索可按需要配置相应供应商。停机使用 `docker compose down`，数据库卷会保留。首次初始化才创建数据库角色，密码轮换需按数据库角色管理流程处理。 [Compose 配置](compose.yml)

在已写入合成订单的独立实例上，运行下列端到端检查。自定义网关端口时同时更新测试地址。

```powershell
$env:HEALTHASSIST_COMPOSE_TEST_ORIGIN = 'http://127.0.0.1:8080'
$env:HEALTHASSIST_COMPOSE_TEST_TOKEN = $env:HEALTHASSIST_DEMO_TOKEN_A
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_compose_e2e.py
```

复跑可信代理用例时，另启一份独立测试实例，设置 `HEALTHASSIST_PUBLIC_QUERIES_PER_MINUTE=1`，将项目名写入 `HEALTHASSIST_COMPOSE_PROXY_TEST_PROJECT`。测试增加一个临时 Docker 网络客户端，通过同一入口验证额度隔离，再直接从测试网络验证应用只接受可信代理的转发地址。

### 查询进度经网关复跑

在新的 PowerShell 会话中按上文生成测试密码、密钥和令牌。选择空闲的回环端口及未被使用的 Compose 项目名。如果同时运行其他 Compose 项目，按上文配置独立网段。仅在使用合成数据的测试项目中加载下列覆盖文件，其中的订单规划替身由测试控制。

```powershell
$streamingTestProject = 'healthassist-streaming-test'
$env:HEALTHASSIST_COMPOSE_PORT = '18080'
$streamingCompose = @(
    '--env-file', '.env.example',
    '-p', $streamingTestProject,
    '-f', 'compose.yml',
    '-f', 'tests/integration/fixtures/compose.streaming.yml'
)
docker compose @streamingCompose up --build -d --wait
docker compose @streamingCompose run --rm --no-deps migrate python -m healthassist.seed_orders
$env:HEALTHASSIST_COMPOSE_TEST_ORIGIN = "http://127.0.0.1:$env:HEALTHASSIST_COMPOSE_PORT"
$env:HEALTHASSIST_COMPOSE_TEST_TOKEN = $env:HEALTHASSIST_DEMO_TOKEN_A
$env:HEALTHASSIST_COMPOSE_STREAMING_TEST = '1'
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_compose_e2e.py -k flushes_progress
```

测试在订单查询暂停时读取第一条 NDJSON 进度事件，收到后才放行查询，随后验证最终订单、同一请求 ID 的 JSON 重放和紧急导航。确认项目只含本次测试数据后，执行 `docker compose @streamingCompose down -v` 清理。目标环境联验应经过实际的 TLS 终止和负载均衡链路，检查进度到达客户端的时间早于完整结果。 [网关联验用例](tests/integration/test_compose_e2e.py)

### 存活与就绪检查

| 容器内部入口 | 使用方式与预期结果 |
| --- | --- |
| `GET /health/live` | 进程能响应时返回 200。进程监控使用此路径 |
| `GET /health/ready` | 已配置的应用库和订单库通过检查时返回 200。连接、所需表列或读取权限异常时返回 503。Compose 以此决定 API 健康状态及网关启动时机 |

仅运行无库游客演示时，两个探针均返回 200。两条路径要求直接访问 API 内部端口，Nginx 对其返回 404。探针响应禁止缓存，正文只有状态字段。就绪检查等待数据库结果最多 1.5 秒，超时返回 503，同一进程内的探针共用当前检查。语义检索及共享限流启用时，检查范围包含对应表。第三方模型与平台身份服务分别由业务联验检查。

在仅包含合成数据的独立 Compose 项目中，可以复跑数据库停机与恢复。将 `$composeTestProject` 设为该测试项目名，沿用其启动时的环境变量。自定义端口时，同时替换下方网关地址。

```powershell
$readyCheck = @'
from urllib.error import HTTPError
from urllib.request import urlopen
try:
    with urlopen('http://127.0.0.1:8000/health/ready', timeout=2) as response:
        print(response.status)
except HTTPError as error:
    print(error.code)
'@
docker compose -p $composeTestProject exec -T api python -c $readyCheck
docker compose -p $composeTestProject stop db
try {
    docker compose -p $composeTestProject exec -T api python -c $readyCheck
    docker compose -p $composeTestProject exec -T api python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/health/live', timeout=2).status)"
    $syntheticBody = [Text.Encoding]::UTF8.GetBytes('{"message":"胸痛、呼吸困难"}')
    Invoke-RestMethod 'http://127.0.0.1:8080/api/v1/navigation' -Method Post -ContentType 'application/json; charset=utf-8' -Body $syntheticBody
} finally {
    docker compose -p $composeTestProject start db
}
```

预期依次看到就绪 200、就绪 503、存活 200 及紧急导航响应 `urgent_navigation`。数据库启动后重复就绪命令，直至返回 200。目标环境若根据就绪状态摘除实例，需单独验证紧急导航在数据库故障期间仍有可用路由。

### 目标环境配置

1. 使用 [.env.example](.env.example) 核对变量。通过运行环境注入数据库连接、两把独立 Fernet 密钥及所需供应商配置。生产平台身份同时配置签发方、受众及 HTTPS JWKS 地址，审核与运营名单分别登记认证后的主体 UUID。主体 UUID 按服务端的 `PlatformIdentity` 映射生成。
2. 使用环境批准的迁移凭据和数据库备份流程执行 `python -m alembic current`、`python -m alembic upgrade head`，升级后再检查 `current`。订单读取连接使用只读账号。生产环境中的密钥需随对应数据保留，重启时复用随当前数据部署的密钥。
3. 运行 `npm ci` 和 `npm run build`，保留构建产物及其版本。用进程管理器启动 `python -m uvicorn healthassist.main:app --host 127.0.0.1 --port 8000 --no-access-log`。若应用位于单独容器，进程监听地址按内部网络配置。
4. 由 TLS 入口在同源地址提供 `frontend/dist` 静态文件。将 `/` 和 `/admin` 映射到 `index.html`，将 `/api/` 转发到 FastAPI 并保留授权请求头。用游客、普通用户、审核员、运营管理员分别验证授权边界。
5. 使用已授权的测试账号和数据完成实际数据库迁移、两类运营权限、知识发布与回滚、模型启停及紧急降级联验。记录构建版本、数据库迁移版本、模型配置标识及审批结果。

普通查询默认按访客地址或已认证主体每分钟各计 60 次，两个额度配置均要求正整数。应用使用 ASGI 提供的客户端地址，反向代理应覆盖来自公网的转发头，Uvicorn 的代理信任范围应仅包含实际代理。

多个 worker 共享配额时，先升级 PostgreSQL 至 `0011`。让各实例连接同一应用库并注入相同的 `HEALTHASSIST_QUERY_LIMIT_SHARED_KEY` 及访客、用户额度。密钥使用 32 字节随机值的 64 位十六进制表示，由环境的密钥存储注入。应用账号对 `query_quotas` 需要 SELECT、INSERT、UPDATE、DELETE 权限。共享库不可用时普通请求返回 503，紧急导航仍可用。未配置共享密钥时使用现有进程内模式。

### 多实例指标与告警

为采集账号在 `HEALTHASSIST_METRICS_READER_IDS` 登记认证后的主体 UUID，用对应的 Bearer 令牌读取 `/api/v1/admin/metrics/prometheus`。采集角色只开放该接口，运营后台继续使用自己的角色名单。Prometheus 的令牌文件通过部署密钥存储提供。

按示例配置逐个抓取实例。每个目标应稳定指向一个进程级计数器，采集时避开轮询多个进程的负载均衡地址。保留每个实例的独立时间序列及 `job="healthassist"` 标签。

| 告警 | 判定与排查 |
| --- | --- |
| `HealthAssistMetricsTargetDown` | 任一实例的 `up` 持续为 0 达一分钟后触发，成功采集后在下一次规则评估中解除。按告警的 `instance` 查 Prometheus Targets。401 先检查令牌有效性，403 检查采集角色，连接失败检查实例及代理链路 |
| `HealthAssistRepeatedFailure` | 计算每实例近五分钟的失败计数增量，再按路由或工具合计，门槛为 3 |

实际采集及评估间隔会影响触发与恢复时间。目标发现移除实例后，其 `up` 时间序列会消失。目标环境仍需核实目标清单、令牌续期与告警投递。 [采集配置](examples/prometheus.yml) · [告警规则](examples/prometheus-alerts.yml)

使用 Prometheus 3.5 的 `promtool` 在 `examples` 目录校验。

```powershell
promtool check config --syntax-only prometheus.yml
promtool test rules prometheus-alerts.test.yml
```

实际采集测试需要本机 Docker、`prom/prometheus:v3.5.0` 镜像和已构建的 API 镜像。将 `$healthAssistApiImage` 设为本机 API 镜像标签。测试启动独立网络和临时容器，使用当次生成的合成采集令牌，结束后清理。

```powershell
$env:HEALTHASSIST_PROMETHEUS_API_IMAGE = $healthAssistApiImage
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_prometheus_e2e.py
```

### 告警投递与恢复通知

Prometheus 示例通过 HTTPS 将告警送至 Alertmanager。部署时替换采集目标、Alertmanager 地址和 Webhook 接收地址。Alertmanager 示例只路由 `HealthAssistMetricsTargetDown` 和 `HealthAssistRepeatedFailure`，按告警、作业和实例分组发送，并保留恢复通知。其余告警进入空接收器。复用已有 Alertmanager 时，将示例的子路由和接收器合并到现有配置。

使用 Alertmanager 0.28.1 的 `amtool` 验证路由。在 `examples` 目录执行。

```powershell
amtool check-config alertmanager.yml
amtool config routes test --config.file=alertmanager.yml --verify.receivers=healthassist-ops alertname=HealthAssistMetricsTargetDown
```

本地投递联验另外需要 `prom/alertmanager:v0.28.1` 镜像。沿用上一节的 API 镜像变量并启用下列开关。测试接收器位于临时 Docker 网络内，验证故障和恢复消息的实例标签。

```powershell
$env:HEALTHASSIST_ALERTMANAGER_E2E = '1'
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_prometheus_e2e.py -k 'selects_only or delivery'
Remove-Item Env:HEALTHASSIST_ALERTMANAGER_E2E
```

正式运行时，在目标环境用获批接收端复验 HTTPS、认证、投递延迟、重复通知及恢复通知。排障时依次核对 Prometheus 的告警状态、Alertmanager 的活动告警和接收端送达记录。 [采集配置](examples/prometheus.yml) · [投递配置](examples/alertmanager.yml)

### 平台令牌与角色联验

准备三个独立测试账号，从已批准的平台登录流程取得普通用户、仅知识审核员、仅运营管理员的短期访问令牌。应用当前接受面向本 API 受众的 RS256 JWT access token，令牌类型使用 `at+jwt` 或 `application/at+jwt`。供应商的登录方式、令牌交付方式、受众及签发方等应与目标平台确认。将当次令牌存放在受限临时 JSON 文件中，字段仅为 `user`、`reviewer`、`operator`，复跑结束后按凭据流程清理。

在项目根目录执行以下命令，其中 `$platformOrigin` 为受信的测试入口，`$platformTokens` 为令牌文件路径。可提供普通测试用户已创建的合成会话 ID，以同时核验会话归属。

```powershell
.\.venv\Scripts\python.exe -m examples.check_platform --base-url $platformOrigin --credentials $platformTokens --thread-id $syntheticThreadId
```

命令只发同源 GET 请求，不跟随重定向或读取响应正文。检查访客认证、普通用户访问、两个后台角色各自的允许与拒绝，以及 `Cache-Control: no-store`。提供会话 ID 时增加本人 200、其他账号 404 的检查。输出只包含检查名称、角色、状态码及是否禁止缓存。退出码 0 表示所请求的检查通过，1 表示有检查不符，2 表示参数或输入文件无效。

### PostgreSQL 联验复跑

准备一个专用测试数据库，在 `public` 安装 pgvector，并准备两个数据库角色。迁移角色需要创建 schema 和在其中建表的权限。订单读取角色只需连接测试库，测试夹具会为本次创建的 schema 授予 `USAGE`，并对三张合成订单表授予 `SELECT`。两条连接使用 `postgresql+psycopg://` 且指向同一个测试库。通过进程环境分别注入 `HEALTHASSIST_TEST_POSTGRES_URL` 和 `HEALTHASSIST_TEST_POSTGRES_READER_URL`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/e2e/api/test_postgres_runtime.py
```

四项基础联验分别覆盖空库迁移与只读订单、有数据升级、并发消息重放、竞争发布与向量检索。每项使用随机测试 schema 并在结束后清理。两个连接变量均未配置时，常规测试会跳过 PostgreSQL 用例。本机用 PostgreSQL 16.16 和 pgvector 1.0.0 完成联验。 [M5 集成验收](M5_ACCEPTANCE.md)

### 模型停用与恢复演练

使用上一节的专用测试库配置执行下列用例。测试启动两个本机 HTTP 实例，共用一个合成 schema，并使用确定性的嵌入和订单规划替身。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/e2e/api/test_postgres_runtime.py -k model_shutdown_and_audit_rollback
```

演练包括两实例同时确认停用、重启保持停用，以及模拟审计写入失败。测试只在当次 schema 中施加失败条件，核对恢复请求返回 503 后停用状态及版本保持原值。移除失败条件并按当前版本重试，验证模型能力恢复且两次成功变更都能查到对应审计。

目标环境演练时，先从两实例分别读取同一配置版本，再从运营后台提交停用。确认语义检索退回字面检索、自然语言订单暂不可用、本人结构化订单与紧急导航仍可用。依赖恢复后按最新版本重新启用，并从另一实例核对恢复及审计。审计写入失败仅在专用测试库模拟。 [实库联验](tests/e2e/api/test_postgres_runtime.py)

### 知识版本回滚演练

使用同一专用 PostgreSQL 配置运行知识回滚用例。两个本机 HTTP 实例共享已建合成向量索引的版本，演练依次覆盖回滚失败、重试、旧引用复验和显式撤回。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/e2e/api/test_postgres_runtime.py -k knowledge_rollback_preserves_active_evidence
```

在目标环境，审核员提交回滚时应核对在用版本，确认候选是可恢复的直接前版。回滚后从另一实例复验检索及两个版本的引用，再由运营角色核对审计关联。审计暂不可用时以当前发布状态和引用可见性为准，恢复后重新核对版本再重试。演练中的审计故障只在专用测试 schema 中注入。 [实库联验](tests/e2e/api/test_postgres_runtime.py)

### 备份恢复演练

在同一测试实例上再准备一个空的恢复数据库，在其 `public` 安装 pgvector。通过 `HEALTHASSIST_TEST_POSTGRES_RESTORE_URL` 配置恢复连接，库名必须不同于备份源。用例调用同版本兼容的 `pg_dump` 和 `pg_restore`，可从 PATH 使用客户端，也可通过 `HEALTHASSIST_TEST_POSTGRES_CLIENT_CONTAINER` 指定运行该本机测试 PostgreSQL 的容器。容器内数据库端口为 5432。测试仅备份本次创建的合成 schema，通过内存传递归档，恢复完清理两个测试 schema。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/e2e/api/test_postgres_runtime.py -k restore_replays_privacy_changes
```

演练先用原消息和画像密钥在隔离恢复库检验快照，再重放快照之后的订单撤回、画像撤回和单独删除。重复重放保持相同版本。复验旧响应重放、本人查询、主库画像清除和待追问恢复后，方可判断这一轮操作是否完成。

正式恢复应先在隔离环境工作，并从批准的权威记录获取快照之后的撤回、删除及版本顺序。核对操作覆盖到恢复切换时点，按主体和范围重放，再确认被撤回的结果和已删画像无法读取。事件缺失或版本冲突时保留隔离并核对记录。密钥、备份留存时限、可接受的数据丢失窗口和恢复时间目标由批准的策略决定。本地演练使用已知的合成事件。

## 3. 故障定位与恢复

| 现象 | 首查 | 恢复和验证 |
| --- | --- | --- |
| `/admin` 刷新返回 404 | 静态路由是否映射到 `index.html` | 修正入口映射，验证 SPA 页面、资产和 `/api/` 分别返回预期响应 |
| 登录返回 401 或 403 | 检查身份签发方、受众、JWKS 可用性、令牌有效期及主体 UUID 名单 | 重新签发或刷新有效令牌，验证相应角色可进入且其他角色仍被拒绝 |
| 查询、写入或索引返回 503 | 检查数据库连通性、迁移版本、只读连接与模型端点。用 `X-Trace-ID` 定位对应脱敏追踪 | 恢复依赖后重跑原验收场景，核对用户能看到的数据及状态 |
| 审核发布或模型配置返回 409 | 服务端版本可能已更新，发布还需检查生效时间、证据与索引 | 刷新界面，核对在用版本或模型配置版本，再确认操作 |
| 普通请求返回 429 | 核对 `Retry-After`、配额配置及代理提供的客户端地址 | 等待下一窗口后重试普通查询，并验证紧急导航仍然可用 |
| 模型异常升高 | 查询运营指标和错误告警，确认告警所属进程及时间窗 | 从运营后台确认停用，验证紧急规则、字面检索和原文引用。依赖恢复后按当前配置版本重新启用，核对模型审计 |
| 知识版本错误 | 核对在用版本、审核状态和审计关联 | 审核员可回滚到被当前版本直接替换且符合发布条件的版本。必要时撤回，复验旧引用访问及检索结果 |
| 应用版本故障 | 对照构建版本与已生效的数据库迁移 | 回退到兼容的前一版产物。涉及数据恢复时按批准的备份恢复流程执行，核对撤回、删除和审计状态 |

进程内统计随进程重启清零。目标环境的多实例指标汇聚、告警投递、备份恢复演练，及正式平台与真实模型联验状态见 [交付路线图](ROADMAP.md)。
