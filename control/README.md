# CTF Arena 控制面 MVP

这是“设局者—解题者—裁判”演练的**赛务控制面**：管理回合状态、给每支 Solver 发放独立 flag、验证提交、幂等计分、记录用量并生成确定性报告。它只负责赛务状态与判定证据；**不负责**启动 VM、运行 LLM 或隔离网络，这些分别由 `infra/`、`agent_runtime/`、`gateway/` 承担。

设计边界：

- 管理区服务，运行在可信的裁判/管理侧；绝不把数据库或管理 API 暴露给 Solver。
- 一个回合 = `created` → `running` → `closed`。只有 `created` 阶段可以加队伍、加题、发放/轮换 flag；只有 `running` 阶段能计分。
- Solver 提交只通过 `POST /api/v1/submissions`；所有已认证的提交尝试都会进入审计账本（包括错误 flag、题目关闭后的提交）。
- **flag 明文只在发放时返回一次**；SQLite 只保存随机盐 + 加盐 SHA-256 哈希。提交表中不保存任何 flag 材料。
- **队伍 token 明文只在创建队伍时返回一次**；SQLite 只保存其 SHA-256 哈希。
- 控制面不执行任意代码、不解析上传文件；不记录请求体日志。管理令牌（admin token）不落库，由服务进程通过环境变量持有。

## 目录结构

```text
control/
  README.md
  __main__.py                         # python -m control
  ctfarena_control/
    __init__.py                       # 版本、schema_version
    errors.py                         # 类型化错误（code + HTTP status）
    models.py                         # Round / Team / Challenge / Submission dataclass
    store.py                          # SQLite 存储、flag/提交核心逻辑
    report.py                         # 确定性 JSON + Markdown 报告
    api.py                            # FastAPI 应用工厂与 HTTP 路由
    cli.py                            # CLI 与离线 demo
    __main__.py                       # python -m control.ctfarena_control
  tests/
    test_store.py                     # 存储、状态机、并发幂等、秘密不落库
    test_api.py                       # HTTP 合约、鉴权、错误路径、不回显 flag
    test_report.py                    # 排行榜、用时、预算、Markdown、确定性
    test_cli.py                       # CLI 生命周期、demo、serve 环境校验
```

## 运行要求

- Python 3.11+（本机验证使用 Python 3.14.8）。核心存储/报告/CLI 仅用标准库；HTTP 服务与测试需要已安装的 `fastapi`、`uvicorn`、`httpx`。
- 在工作区根目录 `ctf-arena/` 下执行命令（`control` 是顶层包）。
- 默认数据库路径：`artifacts/control/arena.sqlite3`，可用全局参数 `--db <path>` 或环境变量 `CTFARENA_DB` 覆盖。

## 最快验证：离线 demo

不需要 LLM、VM 或网络：

```powershell
cd <ctf-arena 所在目录>
python -m control demo --out artifacts/control-demo
```

输出目录必须是空目录或尚不存在。会生成：

- `arena.sqlite3`：演示用数据库（只含 hash，不含 flag/token 明文）
- `report.json` / `report.md`：2 支 Solver 的演示回合报告

演示脚本覆盖：两支 Solver、两道题、发放独立 flag、开始、错误提交、正确提交、重复提交（`already_solved`）、关闭回合后的正确提交（`round_not_running`）、用量同步和裁判叙述。stdout 只输出产物路径的 JSON，不打印 flag 或 token。

## 启动 HTTP 服务

先为管理 API 生成一个高熵管理令牌，只放进当前进程的环境变量：

```powershell
$env:CTFARENA_ADMIN_TOKEN = (python -c "import secrets; print(secrets.token_urlsafe(32))")
python -m control serve --host 127.0.0.1 --port 8800
```

或指定数据库：`python -m control --db artifacts/control/arena.sqlite3 serve --host 127.0.0.1 --port 8800`。

说明：

- `serve` 要求环境变量 `CTFARENA_ADMIN_TOKEN` 非空，否则立即退出并报 `missing_admin_token`；它不会把管理令牌写到磁盘或日志。
- 默认只绑定 `127.0.0.1`。如果要让隔离 VM 访问，必须在管理网卡/虚拟网段上显式绑定，并用防火墙只放行 Solver 到 `POST /api/v1/submissions` 的必要路径；不要放行管理 API。
- 也可以作为 Uvicorn factory 使用：`uvicorn control.ctfarena_control.api:app_from_env --factory`（读取 `CTFARENA_DB`、`CTFARENA_ADMIN_TOKEN`）。
- FastAPI 自带 `/docs`；管理路由均要求 admin bearer token，Solver 网段不应能访问这些路由。
- 服务不会自动启用 TLS；跨主机/跨 VM 使用时应放在受控反向代理（TLS）后面，且代理不得记录请求体。

## HTTP API 合约

管理请求头：`Authorization: Bearer <CTFARENA_ADMIN_TOKEN>`。  
队伍请求头：`Authorization: Bearer <team token>`。

### 公共

`GET /healthz`（无需鉴权）

```json
{"status":"ok","service":"ctfarena-control","version":"0.1.0","schema_version":"ctfarena.control.v1"}
```

### 队伍提交（Solver 网段唯一需要放行的控制面接口）

`POST /api/v1/submissions`

```http
Authorization: Bearer <team token>
Content-Type: application/json

{"round_id":"round-1","challenge_id":"web-1","flag":"FLAG{...}"}
```

请求体上限默认 16 KiB（可通过 `create_app(..., max_submission_bytes=...)` 调整）。鉴权在读取、解析请求体之前完成。请求体只按 `round_id`、`challenge_id`、`flag` 读取；多余字段忽略。响应均带 `Cache-Control: no-store`。

| 情况 | HTTP | 响应体（`accepted` 永远为布尔值） |
|---|---|---|
| 首次正确 | 200 | `accepted=true, reason="accepted", points=<题目分值>, solve_id=<int>, submitted_at=<UTC>` |
| 已解出后再次提交正确 flag | 200 | `accepted=true, reason="already_solved", points=0, solve_id=<首次 solve_id>, submitted_at=<UTC>` |
| 错误 flag | 200 | `accepted=false, reason="wrong_flag", points=0, submitted_at=<UTC>` |
| 回合未开始或已关闭 | 200 | `accepted=false, reason="round_not_running", points=0, submitted_at=<UTC>` |
| token 缺失/错误 | 401 | `error="invalid_token"`，并附 `accepted=false, reason="invalid_token"` |
| 非 Solver 队伍 token | 403 | `error="not_a_solver"`，并附 `accepted=false, reason="not_a_solver"` |
| token 与 `round_id` 不匹配 | 403 | `error="team_not_in_round"`，并附 `accepted=false, reason="team_not_in_round"` |
| 题目不存在 | 404 | `error="challenge_not_found"`，并附 `accepted=false, reason="challenge_not_found"` |
| 请求体过大 | 413 | `error="payload_too_large"`，并附 `accepted=false, reason="payload_too_large"` |
| 非法 JSON | 400 | `error="invalid_json"`，并附 `accepted=false, reason="invalid_json"` |
| 字段缺失/类型错误 | 422 | `error="invalid_submission_fields"`，并附 `accepted=false, reason="invalid_submission_fields"` |

- 只有 200 且 `accepted=true` 表示“这个 flag 是正确的”；`already_solved` 也是 `accepted=true`，但得分为 0，Solver 可以据此结束。
- 首次正确时，同一 `(round_id, team_id, challenge_id)` 的积分只发放一次；SQLite 部分唯一索引 `WHERE reason='accepted'` + `BEGIN IMMEDIATE` 事务保证并发下也只发一次。
- 已认证的提交会在 `running` 或 `closed` 状态下写入审计（未开始/已关闭记 `round_not_running`）。鉴权失败、非 Solver、跨回合、题目不存在、字段非法、请求过大都不写账本。
- 每个已认证提交的 `submitted_at` 取自请求进入处理函数时的服务端时钟（UTC，毫秒精度），不是客户端时间。
- 提交账本只保存 `id`、回合、队伍、题目、时间、是否接受、原因、得分；**不保存提交的 flag 字符串或其哈希**。

### 管理接口（管理网 / 裁判侧）

响应中的 `token`、`flag` 只在该次发放响应中出现一次，并带 `Cache-Control: no-store`，调用方必须立即安全保存/下发；丢失后无法从控制面恢复，只能重建队伍或（回合开始前）轮换 flag。

| 方法 | 路径 | 请求体 / 参数 | 成功响应 |
|---|---|---|---|
| POST | `/api/v1/admin/rounds` | `{id, name, mode?, setter_metadata?}`，`mode` 为 `challenge_authoring`（默认）或 `adversarial_trap` | 201，Round |
| POST | `/api/v1/admin/rounds/{round_id}/teams` | `{id, name?, role?, max_wall_seconds?, max_tokens?, max_steps?}`；`role` 为 `solver`（默认）/`setter`/`judge`；预算默认 3600 / 200000 / 100 | 201，`{"team": Team, "token": "<team token>"}` |
| POST | `/api/v1/admin/rounds/{round_id}/challenges` | `{id, title, points?, category?, description?}`，`points` 默认 100 且必须 > 0 | 201，Challenge |
| POST | `/api/v1/admin/rounds/{round_id}/flags` | `{team_id, challenge_id}`；仅 `created` 状态、仅 Solver 队伍、每对只发一次 | 201，`{"team_id","challenge_id","flag"}` |
| POST | `/api/v1/admin/rounds/{round_id}/start` | 无 | 200，Round（`running`，写入 `started_at`） |
| POST | `/api/v1/admin/rounds/{round_id}/close` | 无 | 200，Round（`closed`，写入 `closed_at`） |
| POST | `/api/v1/admin/rounds/{round_id}/teams/{team_id}/usage` | `{tokens?, steps?, cost_usd?}`，均为非负增量，默认 0 | 200，Team（含累计 usage） |
| PUT | `/api/v1/admin/rounds/{round_id}/judge-narrative` | `{narrative}`，最长 100000 字符 | 200，Round |

补充规则与错误：

- 开始前必须满足：至少 1 支 Solver、至少 1 道题、**每支 Solver × 每道题都已发放 flag**。否则 `start` 返回 409，错误码 `no_solver_teams` / `no_challenges` / `missing_flags`。
- 回合状态非法转换返回 409 `invalid_state` / `invalid_transition`；`running`/`closed` 后修改队伍、题目或 flag 返回 409 `round_not_editable`。
- 重复发放 flag 返回 409 `flag_already_issued`；给非 Solver 发 flag 返回 422 `team_not_solver`。轮换 flag 仅通过 Python `Store.rotate_flag()` / CLI `rotate-flag` 提供（仅 `created` 状态），HTTP 不暴露；轮换后旧 flag 立即失效。
- 冲突/未找到/校验失败返回 `{"error": "<code>", "message": "..."}`：409（`round_exists`、`team_exists`、`challenge_exists`、`flag_already_issued`、状态冲突等）、404（`round_not_found`、`team_not_found`、`challenge_not_found`）、422（输入校验，或 `Api` 的 Pydantic 校验错误 `detail` 列表）。
- 管理接口的请求体在鉴权通过后由 Pydantic 解析；这些请求不包含 flag 明文（flag 是由服务端生成的响应）。管理 API 不开放读取端点，报告用 CLI 或 `Store.build_report()` 生成。
- 请求体上限只对提交接口做了硬限制（16 KiB 默认）；管理接口应只在管理网可达。

### 数据对象（JSON）

`Round`：

```json
{
  "id": "round-1",
  "name": "CTF Round",
  "mode": "challenge_authoring",
  "status": "created",
  "created_at": "2026-01-02T03:04:05.000Z",
  "started_at": null,
  "closed_at": null,
  "setter_metadata": {"setter": "setter-ai", "difficulty": "medium"},
  "judge_narrative": null
}
```

`Team`：

```json
{
  "round_id": "round-1",
  "id": "solver-a",
  "name": "Solver A",
  "role": "solver",
  "budget": {"max_wall_seconds": 900, "max_tokens": 50000, "max_steps": 40},
  "usage": {"tokens": 0, "steps": 0, "cost_usd": 0.0},
  "created_at": "2026-01-02T03:04:05.000Z"
}
```

`Challenge`：

```json
{
  "round_id": "round-1",
  "id": "web-1",
  "title": "Web One",
  "category": "web",
  "description": "……",
  "points": 100,
  "created_at": "2026-01-02T03:04:05.000Z"
}
```

## CLI

```powershell
python -m control --db artifacts/control/arena.sqlite3 <command> ...
```

`--db` 是全局参数，必须放在子命令之前（或用 `CTFARENA_DB`）。子命令：

| 命令 | 主要参数 | 输出 / 说明 |
|---|---|---|
| `create-round` | `--round-id --name [--mode] [--setter-metadata JSON]` | Round |
| `add-team` | `--round-id --team-id [--name] [--role] [--max-wall-seconds N] [--max-tokens N] [--max-steps N]` | `{team, token}`；token 只显示这一次 |
| `add-challenge` | `--round-id --challenge-id --title [--points] [--category] [--description]` | Challenge |
| `issue-flag` | `--round-id --team-id --challenge-id` | 含 `flag` 明文，只显示这一次 |
| `rotate-flag` | 同上 | 仅回合 `created` 时；旧 flag 失效 |
| `start-round` / `close-round` | `--round-id` | Round |
| `usage` | `--round-id --team-id [--tokens N] [--steps N] [--cost-usd X]` | Team |
| `set-judge-narrative` | `--round-id --file UTF8.md` | Round |
| `submit` | `--round-id --challenge-id`，token/flag 从 `CTFARENA_TEAM_TOKEN` / `CTFARENA_FLAG` 或 `--token` / `--flag` 读取 | 提交结果（本地调试用；不经过 HTTP） |
| `report` | `--round-id --out DIR [--basename report] [--judge-narrative-file FILE] [--generated-at STR]` | 写 `<basename>.json` 与 `<basename>.md`，输出路径 |
| `demo` | `--out DIR`（必须为空） | 离线完整演示 |
| `serve` | 环境变量 `CTFARENA_ADMIN_TOKEN` 必填；`--host --port` | 启动 FastAPI/Uvicorn |

注意：

- `issue-flag`/`rotate-flag`、`add-team` 会把敏感明文打印到 stdout，只在受控终端操作，并注意 shell 历史/日志采集；真实编排应通过管理 API 在内存里传递，不落盘明文，或自行保存后立即送入目标 VM。
- CLI `submit` 的 `--flag`/`--token` 会出现在进程命令行，建议改用环境变量 `CTFARENA_FLAG`、`CTFARENA_TEAM_TOKEN`；自动化应直接调用 HTTP API。
- `set-judge-narrative` 允许在回合结束后写；`judge-narrative-file` 在生成报告时优先于数据库已存叙述，但不会回写数据库。
- 所有 JSON 输出为 ASCII 转义（`ensure_ascii=true`），避免 Windows 旧控制台编码问题；生成的 Markdown 文件为 UTF-8。

## 报告

```python
from control.ctfarena_control.store import Store
from control.ctfarena_control.report import build_report, write_report

store = Store("artifacts/control/arena.sqlite3")
data, markdown = build_report(store, "round-1")   # 或 store.build_report(round_id, judge_narrative=..., generated_at=...)
paths = write_report(store, "round-1", "artifacts/reports/round-1", basename="report")
```

`build_report(store, round_id, judge_narrative=None, generated_at=None)` 返回 `(dict, markdown_str)`。`judge_narrative=None` 使用数据库中已存叙述；显式传入会覆盖但不会写库。`generated_at` 不传时不会出现该字段，因此同一数据库状态生成的结果**逐字节确定**，便于回归比对；`write_report` 生成 `report.json` 与 `report.md`，`basename` 只允许 `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`，输出目录自动创建。

JSON 顶层字段：

- `schema_version`: `"ctfarena.control.v1"`
- `generated_at`（可选，仅显式传入）
- `round`: id、name、mode、status、created_at、started_at、closed_at、setter_metadata
- `summary`: 解题队伍数、题目数、提交总数、按 reason 的分布（按 reason 排序）、已发放总分
- `challenges`: 按 id 排序的 `{id,title,category,points}`（不包含 `description`）
- `leaderboard`: 仅 Solver，按 `(-total_points, total_solve_seconds, team_id)` 排序并编号；含总积分、解题数、总解题用时、tokens、steps、cost_usd
- `solvers`: 仅 Solver，按 id 排序；含队伍预算、用量、`over_budget`（tokens/steps 是否超过预算）、总积分、解题数、逐题结果（是否解出、首解提交 id、提交时间、自回合开始计的用时、得分）
- `submissions`: 审计账本（不含 flag）；按 id 升序
- `judge`: `{narrative, narrative_provided}`

规则：

- 积分来自权威账本中 `reason='accepted'` 的行；重复正确提交记 `already_solved` 且 0 分。
- `elapsed_seconds` = 首次正确提交时间 − 回合 `started_at`（UTC，毫秒精度转秒，保留 3 位小数；不为负）。
- `total_solve_seconds` 为该队所有已解出题目用时之和，未解出不计。
- `over_budget.tokens` / `over_budget.steps` 是事后检测；**控制面不负责拒绝超预算调用**，预算执行在 `gateway/`（模型 token/请求预算）与 `agent_runtime/`（步数/墙钟）；`max_wall_seconds` 不由控制面计量，报告只展示预算值和各题用时。
- Markdown 包含概要、题目、排行榜、逐队明细、提交审计和裁判叙述；表格单元格会转义 `|` 与换行。`judge_narrative` 按原样嵌入 Markdown（裁判输出应按不可信输入处理，展示前需复核；不要把 flag 或敏感信息放进去）。
- 报告/账本不含任何 flag 明文或 token。

## 安全与运维假设

- **信任边界**：管理员和持有 admin token 的服务可信；Solver VM、提交请求体和裁判叙述是不可信输入。控制面应在管理 VM / 宿主机管理侧运行，Solver 网段只允许访问 `/api/v1/submissions` 这一条控制面路径。
- **秘密**：admin token 仅经环境变量进入进程；team token 只在创建队伍响应中出现一次，数据库存 `sha256("ctfarena-team-token-v1|" + token)`；flag 只在发放响应中出现一次，数据库存 32 位 hex 随机盐 + `sha256("ctfarena-flag-v1|" + salt + "|" + flag)`；比较使用 `hmac.compare_digest`。
- **注意泄露渠道**：`setter_metadata` 和裁判叙述会被原样写入报告（叙述还进入 Markdown）；**不要把 flag、token、密钥放进这些字段**。`issue-flag` / `add-team` 输出、`issue_flag` 返回值和运维备份是必须保护的秘密面。管理员 API 请求体没有 flag，因此 Pydantic 422 不会回显 flag；提交接口是手写解析，错误响应不含输入内容。
- **HTTP 层**：仅提交接口限制请求体大小（默认 16384 字节）；管理接口由内网隔离和 admin token 保护。没有 CORS 中间件，没有内置 TLS，没有内建速率限制、WAF 或管理审计日志；生产化时请加反向代理/TLS、访问日志（仅元数据）、速率限制和网段 ACL。
- **持久化**：SQLite（WAL 模式，单连接、线程安全、`BEGIN IMMEDIATE` 写事务）。适合单机管理 VM；备份数据库和报告到受控位置。不要让两个独立进程同时对同一数据库做管理写入。
- **时钟**：所有时间为服务端 UTC；Solver 上报的计时不参与判定。部署时应保证管理 VM 时间同步。
- **隔离相关**：数据库文件、管理 API 和裁判叙述不进入 Solver 网段；Solver 即使完全控制自己的 VM，也只能通过提交接口获得“对/错/已解出”三类信息，不能读取其他队伍 flag、提交账本或预算统计。
- **MVP 已知限制**：无用户/角色数据库、无 token 轮换/吊销（可通过重建回合/换库处理）、无管理 GET/报告 HTTP 接口、无题目动态分值或首杀加分、无多回合汇总、无 flag 过期策略（关闭后 flag 只由回合状态拒收）；未实现 VM/LLM 编排（属于其他子系统）。

## 集成说明（给 runtime / gateway / infra）

### agent_runtime

- 提交 URL：`http://<control-host>:<port>/api/v1/submissions`；请求头 `Authorization: Bearer <team token>`；请求体只含 `round_id`、`challenge_id`、`flag` 三个字段；不要带额外内容。
- 只有 HTTP 200 且 `accepted=true` 才表示完成解题（`reason` 可能是 `accepted` 或 `already_solved`）；`accepted=false` 的 `reason` 用于重试/换思路：`wrong_flag`、`round_not_running` 等。
- 401/403/404/413/422 表示调用或环境错误，不应原样解释为“flag 错误”；`already_solved` 后不需要再次提交。
- 请求体默认上限 16 KiB；提交超时/网络错误可重试，正确提交的重复请求是幂等的（不重复计分）。

### gateway

- 控制面 **不** 验证模型网关 token，也不处理 LLM 预算；gateway 应使用自己独立的每队 token，并在回合结束后或过程中把真实用量通过管理 API `POST .../teams/{team_id}/usage` 或 `Store.add_usage()` 增量同步到控制面。
- team_id 命名需要一致（例如 `solver-a`），gateway 审计日志的 `team_id` 应与控制面一致，裁判报告才能对齐；不要把控制面的 team bearer token 当作 gateway token 复用。
- 控制面的 `max_tokens`/`max_steps` 只是预算记录；真正拦截超预算的组件应记录被拒绝的请求，并在报告中由裁判/赛务汇总说明。

### infra（Hyper-V / VM 编排）

- 控制面部署在管理 VM 或宿主机管理侧；数据库文件不要挂进 Solver VM。
- 网络规则：只允许 Solver 网段访问控制面监听地址的提交端口/路径；管理 API、报告、SQLite 文件仅管理网可达。提交接口仍应走独立的管理面监听或反向代理路径，不要默认把 8800 端口整段开放。
- 回合开始前：通过管理 API/CLI 创建回合、队伍、题目，发放 flag（明文只进目标靶机/题目服务和受控部署脚本，不进 Solver 可读文件），然后 `start`。回合结束：`close`，同步各队 usage，收齐裁判叙述后生成/归档报告，再销毁/回滚 VM 快照。
- 预部署校验：确保每支 Solver 的 flag 与目标靶机实例匹配；`start` 只检查“已发放”，不检查靶机是否真的部署成功。

## 测试

在 `ctf-arena/` 下运行：

```powershell
python -m unittest discover -s control/tests -v
```

当前测试集共 **23** 个测试：

- `test_store.py`（11）：flag 格式/唯一性/仅存哈希、只发一次与轮换、token 哈希/鉴权、重复队伍、回合状态机与启动前校验、错误/正确/重复提交与时间戳、提交前置条件与审计、并发正确提交只计分一次、用量累计与非法值、裁判叙述、输入校验与重复检测、`":memory:"`。
- `test_api.py`（5）：healthz 与管理鉴权/禁用、完整 HTTP 回合流程与不回显 flag/token、提交接口鉴权/错误路径（401/403/404/413/422/400）、启动冲突与 flag 语义、服务端提交时间戳。
- `test_report.py`（4）：结构/排行榜/用时/预算/确定性/不回显 flag 与 token、裁判叙述覆盖与 `write_report` 文件写入/路径校验、空回合与 Markdown 转义、无队伍/无题目回合。
- `test_cli.py`（3）：离线 demo 产物与秘密不落盘/不打印、CLI 全生命周期 + 环境变量提交 + 报告输出、`serve` 缺少 admin token 时报错。

已知环境提示：本机 FastAPI 的 `TestClient` 会输出一条关于 `httpx` 即将弃用的 `StarletteDeprecationWarning`，不影响测试结果；无需为此修改依赖。

离线 demo 冒烟：

```powershell
python -m control demo --out artifacts/control-demo-smoke
```

然后检查 `artifacts/control-demo-smoke/report.json` 中 `summary.points_awarded == 550`，并确认 `report.json`、`report.md` 和 SQLite 文件均不含 `FLAG{` 明文。
