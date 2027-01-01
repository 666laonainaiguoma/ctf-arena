# agent_runtime — 隔离角色 VM 中的 LLM 工具智能体

`agent_runtime` 是一个**只依赖 Python 标准库**的有界 LLM 工具循环，用来在设局者、解题者、裁判等角色 VM 中运行一个 AI 实例。它负责模型调用、工具执行、预算终止和审计；VM、网络分段和快照由外层 Hyper-V 赛务系统负责。

> 重要：这里的 `bash` 工具不是安全沙箱。它会在当前 OS 用户权限内执行任意 shell 命令；真正阻止 AI 访问其他队伍、管理面或真实互联网的是 VM + 虚拟网络策略。

## 文件

```text
agent_runtime/
  __init__.py       公共导出
  __main__.py       python -m agent_runtime 入口
  agent.py          Agent 有界循环、状态、结果落盘
  cli.py            命令行/环境变量解析
  config.py         AgentConfig 与默认系统提示
  providers.py      OpenAI 兼容网关客户端、响应解析、离线 MockProvider
  tools.py          TOOLS schema、bash、submit_flag、ControlPlaneSubmitter
  audit.py          JSONL 审计写入
  util.py           时间戳/截断
  README.md
  tests/            离线单元测试（35 项）
```

## 快速开始：离线 Mock 模式

在 `ctf-arena` 目录下运行（或把 `ctf-arena` 加入 `PYTHONPATH`）：

```powershell
cd <repo>
python -m agent_runtime --mode mock `
  --task-prompt "离线冒烟测试" `
  --workdir .\artifacts\agent_runtime\mock-work `
  --log-path .\artifacts\agent_runtime\mock-run.jsonl `
  --result-path .\artifacts\agent_runtime\mock-result.json
```

Mock 模式完全不访问网络和真实 LLM：脚本依次发出 `bash`（`echo mock-ok`）和 `submit_flag`（`--mock-flag`，默认 `FLAG{0123456789abcdef0123456789abcdef}`），由本地 `MockSubmitter` 校验。成功时退出码为 `0`，结果 JSON 中 `"accepted": true`。

退出码约定：

| 退出码 | 含义 |
|---|---|
| 0 | flag 被控制面接受（`accepted_flag`） |
| 2 | 正常结束但未拿到被接受的 flag（`final_answer` / 预算 / 模型错误等），详见结果 JSON |
| 1 | 配置错误、文件/IO 错误等运行前问题 |

## Live 模式

Live 模式只与两个受控服务通信：**本地模型网关**和**赛务控制面的提交接口**。

```bash
# 下面路径/地址按 VM 网络规划填写；在 PowerShell 用 $env:NAME="value" 设置同名变量
export ARENA_MODE=live
export ARENA_GATEWAY_URL=http://10.10.0.10:8081/v1
export ARENA_GATEWAY_TOKEN=<本队网关 token>
export ARENA_MODEL=qwen3:8b
export ARENA_SUBMIT_URL=http://10.10.0.10:8080/api/v1/submissions
export ARENA_TEAM_TOKEN=<本队提交 token>
export ARENA_ROUND_ID=round-001
export ARENA_CHALLENGE_ID=web-login
export ARENA_WORKDIR=/home/agent/work
export ARENA_TASK_PROMPT_FILE=/etc/ctf-arena/task.txt
export ARENA_LOG_PATH=/var/log/ctf-arena/agent_run.jsonl
export ARENA_RESULT_PATH=/var/log/ctf-arena/agent_result.json

python -m agent_runtime
```

Live 模式必填：`ARENA_GATEWAY_TOKEN`、`ARENA_SUBMIT_URL`、`ARENA_TEAM_TOKEN`、`ARENA_ROUND_ID`、`ARENA_CHALLENGE_ID`、任务提示（CLI/文件/环境变量之一）。

`ARENA_GATEWAY_URL` 是 OpenAI 兼容的 **base URL**（通常以 `/v1` 结尾），客户端会自动追加 `/chat/completions`；如果给的是完整 `/chat/completions` 地址则原样使用。网关只能允许白名单中的模型；模型需支持 OpenAI 风格的原生 tool calling。`ARENA_GATEWAY_TOKEN` 与 `ARENA_TEAM_TOKEN` 建议使用不同 token，均只授予本队权限。

## 命令行与环境变量

CLI 参数优先于同名环境变量。提示词优先级：

`--xxx-prompt`（内联） > `--xxx-prompt-file` > `ARENA_XXX_PROMPT_FILE` > `ARENA_XXX_PROMPT` > 默认值

| 设置 | CLI | 环境变量 | 默认值 | 说明 |
|---|---|---|---|---|
| 运行模式 | `--mode` | `ARENA_MODE` | `live` | `live` 或 `mock` |
| 模式开关 | `--gateway-url` | `ARENA_GATEWAY_URL` | `http://127.0.0.1:8081/v1` | 模型网关 base URL |
| 模型网关 token | `--gateway-token` | `ARENA_GATEWAY_TOKEN` | 无 | Live 必填；不进日志 |
| 模型名 | `--model` | `ARENA_MODEL` | `qwen3:8b` | 透传给网关，需在允许列表内 |
| 提交 URL | `--submit-url` | `ARENA_SUBMIT_URL` | 无 | Live 必填；完整 URL |
| 队伍提交 token | `--team-token` | `ARENA_TEAM_TOKEN` | 无 | Live 必填；不进日志 |
| 回合 ID | `--round-id` | `ARENA_ROUND_ID` | mock: `mock-round` | Live 必填 |
| 赛题 ID | `--challenge-id` | `ARENA_CHALLENGE_ID` | mock: `mock-challenge` | Live 必填 |
| 工作目录 | `--workdir` | `ARENA_WORKDIR` | 当前目录 | `bash` 的 cwd，不存在则创建 |
| 系统提示 | `--system-prompt` / `--system-prompt-file` | `ARENA_SYSTEM_PROMPT` / `ARENA_SYSTEM_PROMPT_FILE` | 内置解题者系统提示 | 可替换为设局者/裁判提示 |
| 任务提示 | `--task-prompt` / `--task-prompt-file` | `ARENA_TASK_PROMPT` / `ARENA_TASK_PROMPT_FILE` | mock 有默认值，live 无 | Live 必须非空 |
| 最多模型调用步数 | `--max-steps` | `ARENA_MAX_STEPS` | `20` | 整数，>=1 |
| 总墙钟预算（秒） | `--max-wall-seconds` | `ARENA_MAX_WALL_SECONDS` | `900` | 浮点数，>0；覆盖模型与工具阶段 |
| 单条命令超时（秒） | `--command-timeout` | `ARENA_COMMAND_TIMEOUT` | `30` | 浮点数，>0；且会被剩余墙钟预算截短 |
| 模型 HTTP 超时（秒） | `--http-timeout` | `ARENA_HTTP_TIMEOUT` | `120` | 浮点数，>0；也用于提交请求 |
| 输出字符上限 | `--max-output-chars` | `ARENA_MAX_OUTPUT_CHARS` | `12000` | 日志/结果/工具输出截断上限；CLI 最小 64 |
| 运行时 token 上限 | `--max-total-tokens` | `ARENA_MAX_TOTAL_TOKENS` | `0`（不限） | 按网关返回的 `usage.total_tokens` 累计；>=0 |
| 审计日志路径 | `--log-path` | `ARENA_LOG_PATH` | `artifacts/agent_runtime/agent_run.jsonl` | 每次运行覆盖写入 JSONL |
| 结果 JSON 路径 | `--result-path` | `ARENA_RESULT_PATH` | `artifacts/agent_runtime/agent_result.json` | 原子替换写入 |
| mock 期望 flag | `--mock-flag` | `ARENA_MOCK_FLAG` | `FLAG{0123456789abcdef0123456789abcdef}` | 仅 mock 模式 |

## 模型网关契约

每次模型调用发送非流式 `POST {gateway_url}/chat/completions`：

```json
{
  "model": "qwen3:8b",
  "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}],
  "tools": [ /* TOOLS 中的两个函数 schema */ ],
  "tool_choice": "auto",
  "stream": false
}
```

期望返回 OpenAI Chat Completions 结构：

```json
{
  "choices": [{
    "message": {
      "role": "assistant",
      "content": "说明文字或 null",
      "tool_calls": [{
        "id": "call_1",
        "type": "function",
        "function": {"name": "bash", "arguments": "{\"command\":\"ls -la\"}"}
      }]
    },
    "finish_reason": "tool_calls"
  }],
  "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
}
```

- 不带 `tool_calls` 的消息视为最终回答；若其中出现 `FLAG{32位十六进制}`，运行时会尝试自动提交一次（十六进制统一转小写）。
- 工具调用参数应为合法 JSON 字符串；非法 JSON、缺少函数名/参数、未知工具不会让进程崩溃，而是以 `Tool error: ...` 文本回传给模型。
- 响应缺少 `choices`/`message`、不是 JSON、超时或 HTTP 非 2xx 时，本次运行以 `model_error` 或 `wall_timeout` 结束并落盘；**不做自动重试**，由外层重新启动干净快照重试。
- 工具结果会按 `{role:"tool", tool_call_id, name, content}` 追加到对话；下轮请求包含完整历史。运行时不会裁剪对话历史，长度预算由网关/模型上下文负责。

## 工具行为

### `bash`

- Shell：Python `subprocess` 的 `shell=True`（Linux VM 用 `/bin/sh`；Windows 测试用 `cmd.exe`）。
- `cwd` 固定为 `workdir`；`stdin` 关闭，所以交互式程序会立即读到 EOF；请用非交互命令。
- 超过 `command_timeout` 或剩余墙钟预算会杀掉整个进程树（POSIX 进程组；Windows `taskkill /T /F`），并在输出中标记 `timed_out: true`。
- stdout/stderr 分别以线程读取，最多保留 `max_output_chars` 个字符，最终结果整体也不超过该上限；结果形如：

```text
exit_code: 0
timed_out: false
stdout:
...
stderr:
...
```

- 传给 shell 的环境变量副本会去掉名字以 `ARENA_`、`CTF_ARENA_` 开头，或以 `_TOKEN`、`_API_KEY`、`_SECRET` 结尾的变量，以及含 `PASSWORD` 的变量和 `AUTHORIZATION`。因此正常命令读不到网关 token、队伍 token、上游 API key。
- 退出码非零不算工具异常；模型会看到 `exit_code` 和 stderr 并继续。
- 不阻止命令 `cd ..`、访问 VM 内其他目录或启动后台进程；这些边界由 VM 决定。

### `submit_flag`

提交到控制面 `POST ARENA_SUBMIT_URL`，请求头带 `Authorization: Bearer <ARENA_TEAM_TOKEN>`：

```json
{"round_id": "round-001", "challenge_id": "web-login", "flag": "FLAG{...}"}
```

控制面响应必须是 JSON 对象，例如：

```json
{"accepted": true, "reason": "accepted", "submitted_at": "2026-01-01T00:00:00Z", "points": 100}
```

只有 `"accepted": true`（布尔值）才算成功；真值字符串不算。被拒绝（错误 flag、错误的回合状态、超出提交窗口等）会作为工具结果返回给模型，模型可以继续解题并重试；HTTP 错误响应若带 JSON，会保留 JSON 字段并补充 `http_status`。提交网络失败会返回 `{"accepted": false, "reason": "submission_error", ...}`，不会崩溃。

## 循环与终止状态

每一步最多调用一次模型，按模型返回顺序执行工具调用；一次返回多个工具调用时依次执行，某个 `submit_flag` 被接受后立即停止，尚未执行的后续调用不再执行。

| `status` | 是否成功 | 含义 |
|---|---|---|
| `accepted_flag` | `accepted: true` | `submit_flag` 或最终回答自动提交被控制面接受 |
| `final_answer` | 否 | 模型返回无工具调用的最终回答，且未得到接受的 flag |
| `max_steps` | 否 | 达到 `max_steps` 次模型调用 |
| `wall_timeout` | 否 | 在模型调用前后或工具调用前耗尽总墙钟预算 |
| `token_budget_exhausted` | 否 | 下一次模型调用前已达到 `max_total_tokens` |
| `model_error` | 否 | 网关不可达、HTTP 错误、超时（未耗尽墙钟）、响应结构非法等 |
| `runtime_error` | 否 | 未预期内部错误；仍会尽量写结果文件 |

细节：

- 结果里的 `steps` 是**实际发起的模型请求次数**；预算检查发生在下一次请求之前，因此预算拦截不会虚增步数。
- 提交或其它工具调用使用会话内已有模型回复请求的工具；`max_total_tokens` 在发起下一次模型调用前检查，网关侧的预算限制才是强约束。
- 模型请求返回时若已超过总墙钟预算，即使回复里带工具调用也会直接以 `wall_timeout` 结束；最终回答里的自动提交也只在返回后、预算尚未超时的情况下执行。
- `max_output_chars` 同时约束返回给模型的 `tool` 消息、日志字段和结果字段；超长工具输出不会把完整原文带进对话历史，避免撑爆模型上下文。

## 审计日志（JSONL）

每次运行覆盖写入 `ARENA_LOG_PATH`，一行一个 JSON 对象，公共字段为 `ts`（UTC 毫秒 ISO8601）和 `event`。已实现事件：

| event | 主要字段 |
|---|---|
| `run_start` | `mode`, `round_id`, `challenge_id`, `model`, `workdir`, 预算参数, `tools`, 截断后的 `system_prompt`/`task_prompt` |
| `model_request` | `step`, `message_count`, `timeout_seconds` |
| `model_reply` | `step`, `content`（截断）, `tool_calls`（id/name/arguments 截断）, `usage`, `finish_reason`, `elapsed_ms` |
| `model_error` | `step`, `error`, `elapsed_ms` |
| `tool_call` | `step`, `tool_call_id`, `name`, `arguments`（截断） |
| `tool_result` | `step`, `tool_call_id`, `name`, `content`（截断）, `accepted`, `elapsed_ms` |
| `final_answer` | `step`, `content`（截断） |
| `auto_submit` / `auto_submit_result` | `step`, `flag` / `accepted`, `response` |
| `runtime_error` | `step`, `error` |
| `run_end` | `status`, `accepted`, `steps`, `usage`, `elapsed_seconds`, `error`, `final_answer`, `submission` |

运行时不会把 `Authorization` 头或配置中的 token 写入日志；但日志会包含模型文本、工具命令/输出、提交尝试以及（自动提交时）flag。它属于赛务敏感数据，应只留在管理面或受控采集路径，不能暴露给其他 Solver。

## 结果 JSON

`ARENA_RESULT_PATH` 中保存同一运行的摘要（`run_end` 的扩展版），字段包括：

```json
{
  "status": "accepted_flag",
  "accepted": true,
  "final_answer": null,
  "steps": 2,
  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
  "elapsed_seconds": 0.04,
  "model": "qwen3:8b",
  "round_id": "round-001",
  "challenge_id": "web-login",
  "mode": "live",
  "submission": {"accepted": true, "reason": "accepted"},
  "error": null,
  "started_at": "2026-01-01T00:00:00.000Z",
  "finished_at": "2026-01-01T00:00:00.040Z",
  "log_path": "...",
  "result_path": "..."
}
```

结果和日志只在本地文件路径写出；外层控制面/裁判需要从 VM 中受控采集（例如宿主侧只读快照/串口采集/受限上传），不要允许 Solver 自己改判分数据库。

## 测试

在 `ctf-arena` 目录执行：

```powershell
python -m unittest discover -s agent_runtime/tests -v
```

当前 35 项测试在 Windows 11 + Python 3.14.8 全部通过（约 2 秒）。测试不访问真实 LLM 或互联网，只在 `127.0.0.1` 启动临时 HTTP 服务模拟网关/控制面，覆盖：

- 正常 bash 执行、工作目录、输出截断、超时杀进程树、环境变量脱敏；
- 非法 JSON/未知工具/提交异常的处理；
- 提交控制面 HTTP 契约、Bearer 头、错误响应保留原因；
- OpenAI 响应解析、畸形 `tool_calls` 容错、网关 HTTP 超时与错误；
- 多步工具循环、最终回答自动提交（一次）、大小写规范化、预算终止、`max_steps`、墙钟超时；
- CLI mock 端到端、提示词文件、环境变量校验、token 不进日志。

## 集成假设与未包含项

- **控制面**：提交接口路径、请求体 `{round_id, challenge_id, flag}`、Bearer 鉴权、响应含布尔 `accepted`。裁判/计分逻辑不在本运行时内。
- **网关**：`POST /v1/chat/completions` 非流式；支持 `tools`、`tool_choice`，原样回传 `tool_calls` 与 `usage`；每队独立 token，并做服务端预算与审计。
- **模型**：必须支持原生 tool calling；本地 Ollama 的 `qwen3:8b` 可经网关接入，云端 DeepSeek 等 OpenAI 兼容模型同理。模型不支持工具调用时只能给最终回答，自动提交至多尝试一次，不会执行 bash。
- **VM**：每个角色实例一个独立 VM；本包不负责创建 VM、虚拟网络、快照、只读采集和防火墙。运行时最好以非特权用户启动，使 AI 的 bash 即使读到自身进程环境也无法读取管理面密钥；`ARENA_*` 环境变量仍只应放在本角色 VM 的受控启动环境里。
- **不包含**：流式输出、自动重试、多模态/浏览器工具、MCP、VM 内多智能体编排、Web UI。
- **已知局限**：若模型在最终回答中输出多个 flag 只尝试第一个；工具输出上限可能截断长截屏/日志类结果；`bash` 超时后的孙进程清理依赖平台 `taskkill`/进程组；运行时自身的日志文件若被同 VM 内 AI 以 root 访问，可被篡改或读取，强审计应依赖宿主侧网关日志/快照控制。
