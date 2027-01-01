# CTF Arena LLM Gateway

给隔离环境里的 AI 角色（设局者、Solver、裁判）提供**唯一模型出口**的 FastAPI 服务：

- 每个角色/团队独立 Bearer token，配置文件里只存 SHA-256 摘要；
- 按团队执行模型白名单、请求次数、总 token、墙钟时间预算；
- 只支持非流式 OpenAI Chat Completions，原样转发 `messages`、`tools`、`tool_calls`、`usage`；
- 两种上游：本机 Ollama（`http://127.0.0.1:11434/v1`，无需 key）和任意 OpenAI 兼容 API（如 DeepSeek，key 从环境变量或本地 key 文件读取，不写进配置 JSON）；
- 可按角色分别配置上游与模型：不同团队可以走不同 Base URL、不同 key、不同模型；上游级 `model_map` 可把客户端请求的模型名映射成真正发往上游的模型名；
- 在宿主机写 JSONL 审计日志，可选记录完整请求/响应作为裁判证据；
- 错误统一为结构化 JSON，不把上游响应正文、上游 key 或客户端 token 泄露给调用方/日志。

## 快速开始

在仓库根目录（`ctf-arena/`）执行：

```powershell
# 1) 为每个角色生成独立 token；把 token 交给 VM 内 runtime，把 token_sha256 写入配置
python -m gateway.tokens generate --label solver-a

# 2) 复制并编辑配置（不要提交 config.json / 真实 token）
Copy-Item .\gateway\config.example.json .\gateway\config.json

# 3) 如使用本地 Ollama：启动服务，并确认模型已存在
ollama list
ollama serve

# 4) 如使用 DeepSeek API：通过环境变量提供 key（可选；也可改用 api_key_file）
$env:DEEPSEEK_API_KEY = "sk-..."

# 5) 校验配置并启动
python -m gateway --config gateway\config.json --check-config
python -m gateway --config gateway\config.json
```

默认监听 `127.0.0.1:8080`。健康检查：

```powershell
curl.exe -s http://127.0.0.1:8080/healthz
```

发一次聊天请求（请求体示例见 [`examples/chat_request.json`](examples/chat_request.json)）：

```powershell
curl.exe -s -X POST http://127.0.0.1:8080/v1/chat/completions `
  -H "Authorization: Bearer <solver-a 的 token>" `
  -H "Content-Type: application/json" `
  --data-binary "@gateway/examples/chat_request.json"
```

> 配置示例中的 `token_sha256` 是无效占位摘要（全 0、全 1 等），必须替换。示例里的云端模型 ID（`deepseek-chat`、`deepseek-reasoner`）也需要按你账号实际可用的 API 模型名修改；本地 Ollama 模型 ID 以 `ollama list` 输出为准。

## 配置结构

`config.example.json` 是完整示例。所有相对路径都相对于**配置文件所在目录**解析。

| 键 | 说明 |
|---|---|
| `upstreams.<name>.base_url` | OpenAI 兼容上游根地址，必须包含到 `/v1` 这一层；网关会请求 `{base_url}/chat/completions` |
| `upstreams.<name>.api_key_env` | 可选。保存上游 key 的**环境变量名**，不要写 key 本身。Ollama 可设为 `null` |
| `upstreams.<name>.api_key_file` | 可选。指向本机 key 文件的路径（相对路径按配置文件目录解析）；与 `api_key_env` 二选一。控制台使用它保存用户填写的 API key，避免把 key 写入配置 JSON 或环境变量 |
| `upstreams.<name>.models` | 该上游支持的模型列表；`null` 或省略表示任意模型 |
| `upstreams.<name>.model_map` | 可选。客户端模型名 → 上游模型名的映射（如 `{"qwen3:8b": "deepseek-chat"}`）。用于“VM 里仍请求旧模型名、网关把它转到新模型”的场景；映射的源模型必须同时列在 `models` 中。未命中的模型原样转发 |
| `upstreams.<name>.timeout_seconds` | 单次上游请求超时，默认 120 秒 |
| `default_upstream` | 默认上游名，必须是 `upstreams` 的键 |
| `teams.<team-id>.token_sha256` | 团队 token 的 SHA-256（64 位十六进制小写/大写均可，存储时归一化为小写） |
| `teams.<team-id>.allowed_models` | 可选模型白名单；不写表示不额外限制。模型是否真的可路由还取决于上游的 `models` |
| `teams.<team-id>.allowed_upstreams` | 可选上游白名单 |
| `teams.<team-id>.budgets` | 必填（或配置顶层 `default_budgets`）：`max_requests`、`max_total_tokens`、`max_wall_seconds` |
| `default_budgets` | 可选；团队缺少 `budgets` 时的默认预算，字段同上 |
| `limits.max_request_bytes` | 入站 JSON 请求体上限，默认 1048576 |
| `limits.max_response_bytes` | 上游响应体上限，默认 8388608 |
| `audit.path` | 审计 JSONL 路径，宿主机私有 |
| `audit.log_prompts` | 是否在审计里记录完整请求/响应；默认 `false`，示例配置为 `true` |
| `audit.max_payload_chars` | 单条 `request`/`response` 审计序列化字符上限，超出则存截断前缀 |
| `budgets_db` | 预算 SQLite 文件路径 |
| `server.host` / `server.port` | 默认 `127.0.0.1:8080`；可用 `python -m gateway --host ... --port ...` 覆盖 |

模型路由规则：先检查团队 `allowed_models`，然后按 `default_upstream` 优先、其余上游按配置顺序尝试；命中的上游必须在其 `models` 中包含该模型（或 `models` 为 `null`）。`allowed_upstreams` 会进一步过滤。命中上游后，若 `model_map` 中有该请求模型名，网关会把转发请求体里的 `model` 替换为映射目标（其余字段保持不变）；审计同时记录客户端请求的 `model` 与实际转发的 `upstream_model`。

## API 与错误

`POST /v1/chat/completions`：

- `Authorization: Bearer <team-token>`（缺失/格式错误/摘要不匹配 → `401`，并带 `WWW-Authenticate: Bearer`）
- JSON 对象，必须有非空字符串 `model`；`stream` 不允许为真（`400 stream_not_supported`）
- 成功：返回上游的 JSON 响应，HTTP 200，并附 `X-Request-ID` 与 `Cache-Control: no-store`

错误统一形如：

```json
{
  "error": {
    "type": "model_not_allowed",
    "message": "...",
    "code": "...",
    "details": {},
    "upstream_status": 500
  }
}
```

可能状态码：`400` 非法 JSON/字段/流式、`401` 鉴权失败、`403` 模型不在团队白名单或没有匹配上游、`413` 请求体过大、`429` 预算超限（`error.type = budget_exceeded`，`error.code` 为 `max_requests` / `max_total_tokens` / `max_wall_seconds`）、`502` 上游网络/HTTP/格式错误、`503` 上游所需 API key 环境变量未设置、`504` 上游超时、`500` 本地记账异常。

### 预算语义

- 只有真正要转发给上游的请求才会消耗一次 `request_count`；格式错误、鉴权失败、模型被拒、缺少上游 key 都不消耗。
- `max_requests` 用尽后，请求在进入上游前返回 `429`。
- `total_tokens` 取上游响应 `usage.total_tokens`；如果缺失则用 `prompt_tokens + completion_tokens`。用量在响应返回后累加；**一次响应把累计 token 推过上限时仍会返回该响应，但之后的请求会被拒绝**。
- `max_wall_seconds` 从该团队第一次真正转发上游的请求开始计时；超时后的下一次请求返回 `429`。
- `max_total_tokens` 在转发前检查：累计用量已达到上限就拒绝，因此不会再有新的上游调用。
- 并发请求通过 SQLite 的 `BEGIN IMMEDIATE` 事务预留额度；预算数据持久化在 `budgets_db`。
- 上游失败（网络/HTTP/超时）仍会消耗一次 request 配额，因为已经发起了上游请求；耗时继续计入墙钟预算。token 仅按成功解析的上游响应累加。

## 审计日志

每次调用（包括被拒绝的调用）追加一行 JSON 到 `audit.path`，字段包括：

`timestamp`（UTC）、`request_id`、`team_id`（未鉴权为 `null`）、`model`、`upstream`、`status`、`latency_ms`、`usage`、可选的 `upstream_model`（仅当 `model_map` 改写了模型时）/ `error` / `upstream_status`。

当 `audit.log_prompts` 为 `true` 时，还记录脱敏后的 `request` 与 `response`（包含 `tools`、`messages`、`tool_calls` 等），用于裁判审计与报告；若超过 `audit.max_payload_chars` 则保存截断前缀。写入时递归脱敏 `authorization`、`api_key`、`access_token`、`password` 等键；**不记录请求头、上游 key 或客户端 token**。日志文件属于宿主机敏感证据，不要挂载给 Solver，也不要提交到仓库。

## 测试

离线测试不依赖真实模型或网络（仅监听本机回环端口的假上游）：

```powershell
cd ctf-arena
python -m unittest discover -s gateway/tests -v
```

覆盖：健康检查、鉴权失败与审计脱敏、成功透传（含 `tool_calls` 和上游 key）、审计开关、模型白名单、流式拒绝、请求校验/大小上限、请求次数/token/墙钟预算、缺少上游 key 不消耗预算、上游错误脱敏、示例配置加载与非法配置拒绝、`model_map` 角色/模型映射与审计 `upstream_model`。

## 与其它组件的集成约定

- **Agent runtime（VM 内）**：网关根地址是 `http://<gateway-host>:8080`，Chat Completions 完整端点是 `http://<gateway-host>:8080/v1/chat/completions`；runtime 的 base URL 按它自己的约定配置（通常填 `http://<gateway-host>:8080/v1`，由 runtime 追加 `/chat/completions`）。请求必须带团队 token；不要流式（`stream: false`）。runtime 通过 `Authorization` 头访问网关；它不应持有 DeepSeek API key。
- **控制面**：flag 提交走 `POST /api/v1/submissions`，不要复用网关协议；网关 token 与控制面 token 建议分别生成、分别配置（即使同一团队也使用不同密钥）。
- **隔离/网络**：网关应只监听在管理网或专用服务网卡，仅允许 Solver/Setter/Judge 所在网段访问其端口；Solver 不得访问审计日志文件、预算数据库或上游地址；默认拒绝其他出站，靠 VM/虚拟防火墙实现，不能只靠网关。
- **裁判**：裁判需要模型日志时由控制面/宿主机管理员读取 `audit.jsonl` 后作为材料提供给裁判；不要让 Solver 网段可下载日志。
- **上游 Ollama**：Ollama 默认只监听 `127.0.0.1:11434`；若网关不在同一主机，需要显式绑定到受控服务地址并用防火墙只允许网关访问，**不要**把 Ollama 暴露给 Solver。

## 安全边界与已知限制（MVP）

- 这是 egress/预算/审计网关，不是内容安全审查器：它不判断 prompt 是否恶意、不限制 bash 工具能做的事、不防止模型输出泄密；这些由 VM 隔离、赛题规则和裁判负责。
- 无流式响应、无 OpenAI `/v1/models` 等额外端点、无按用户/按会话的细粒度预算；预算粒度是团队。
- 审计写入失败只记录日志，不会阻断已完成的模型响应；裁判证据缺失时应在报告中标注。
- 上游 `api_key_env` / `api_key_file` 在请求时读取；未配置 key 的云端上游不会失败启动，但使用时会返回 `503`。`ollama` 本地模型如未启动或不存在，会由上游错误映射成 `502`。
- HTTP 明文只适用于回环或隔离管理网；不要暴露到公网。日志与配置需限制文件权限。
- 本地模型是否支持原生 tool calling 取决于模型/版本；网关只透传，不支持时由 runtime 处理（参见 `agent_runtime`）。
