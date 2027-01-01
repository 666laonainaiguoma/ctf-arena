# CTF Arena 本地控制台

一个只在本机访问的 FastAPI + 原生前端控制台，用来查看 CTF Arena 的回合回放、隔离证据与报告，并**为每个 AI 角色独立配置模型 API**。

## 启动

在 `ctf-arena` 目录下：

```powershell
python -m arena_console
# 打开 http://127.0.0.1:8765
```

可选参数：`--host 127.0.0.1`（默认）、`--port 8765`。依赖已经随项目环境安装：`fastapi`、`uvicorn`、`httpx`、`pydantic`。支持用 `?view=settings` 直接打开角色 AI 设置页（普通点击导航也会记住当前页）。

> 当前会话中控制台已启动在 <http://127.0.0.1:8765>。全部 Hyper-V VM 与网关/控制面/Ollama 测试服务处于停止状态；控制台本身只读展示状态，不负责启动这些服务。

## 功能

### 总览

- 汇总回合数、被 checker 接受的提交数、运行中的 Arena VM 数量、宿主 8080/8081/11434 监听状态；
- 回合卡片：状态、模式、题目、分值、Solver 数、解出数、报告/隔离证据是否存在、当前领先者；
- 点击“查看详情”打开回合回放。

### 回合详情

- 排行榜、队伍用量与预算、提交审计；
- 隔离验收：逐个 Solver 展示 9 项允许/拒绝探测结果；
- 网关用量（只汇总请求数/成功数/tokens，不展示审计中的提示词和工具输出）；
- AI 设局设计（难度、标题、题面、提示、变换；不展示每队密文）；新回合会在 `challenge_design.json` 中带 `difficulty`，控制台据此显示“简单/标准/困难”；
- 独立裁判叙述与完整 `report.md` 原文；
- 设局来源等元数据（折叠显示）。

### 角色 AI 设置

**四个角色各自独立**，每个角色可以填写不同的接口类型、Base URL、模型、超时和 API Key：

| 角色 | 控制面队伍 | 网关上游 | 说明 |
|---|---|---|---|
| AI 设局者 | `setter-ai` | `console_setter` | 读取任务并写出 `challenge.json` 的 `arena-setter` VM |
| 解题者 A | `solver-a` | `console_solver_a` | 隔离 VM `arena-solver-a` 中的解题 AI |
| 解题者 B | `solver-b` | `console_solver_b` | 隔离 VM `arena-solver-b` 中的解题 AI |
| 独立裁判 | `judge-ai` | `console_judge` | 读取确定性事实并写裁决的 `arena-judge` VM |

每个角色卡片提供：

- 接口类型：**本地 Ollama** 或 **OpenAI 兼容 API**；
- **API Base URL**（例如 `http://127.0.0.1:11434/v1` 或 `https://api.deepseek.com/v1`；只填域名会自动补 `/v1`，误填完整 `/chat/completions` 也会自动修正）；
- 模型名、超时时间（10–600 秒）；
- API Key（密码框，write-only；留空表示保留该角色已保存的 Key；已保存的 Key 可以勾选“清除已保存 Key”）；
- 每个角色单独的“测试连接”按钮：由控制台后端向该角色的模型接口发一次最小 `POST {base_url}/chat/completions`，结果显示延迟、返回模型、回复预览与 tokens；
- 可选：把全部角色配置应用到已有 round 的 `gateway/config.json`。每个被修改的网关配置都会先在 `artifacts/console/backups/` 留存备份。

**核心机制（不需要重建 VM）**：Solver、Setter、Judge 的 VM 在 cloud-init 时把模型名写进了 `/etc/ctfarena/agent.env`（例如 `qwen3:8b`）。控制台应用角色配置时，会为每个角色创建独立上游，并把该角色请求的旧模型名通过网关的 `model_map` 映射到你新填的目标模型。例如：

```json
{
  "console_solver_a": {
    "base_url": "https://api.example.com/v1",
    "models": ["qwen3:8b", "solver-a-model"],
    "model_map": {"qwen3:8b": "solver-a-model"},
    "api_key_file": "../../../console/keys/solver-a.txt",
    "timeout_seconds": 300
  }
}
```

对应队伍会被改为 `allowed_models: ["qwen3:8b", "solver-a-model"]`、`allowed_upstreams: ["console_solver_a"]`。于是：

- 即使 VM 里仍然发送 `qwen3:8b`，也会被路由到该角色配置的新模型；
- 不同角色即使都请求 `qwen3:8b`，也会分别路由到各自的上游与模型；
- 跨角色请求对方模型名会因团队 `allowed_models` 被拒绝（403）；
- 只有该回合实际存在对应队伍时才会写入该角色的上游。例如 round1 没有 `setter-ai`，就不会创建 `console_setter`；round1 的裁判是宿主侧调用，也没有 judge VM seed，其旧模型名仍可被映射。

**保存位置**：

- `artifacts/console/api_profiles.json`：四个角色的接口类型、Base URL、模型、超时；不含任何 Key；
- `artifacts/console/keys/<role>.txt`：每个角色独立的 API Key 明文（仅本机当前用户可读，已随 `artifacts/` 被 `.gitignore` 忽略）；
- 网关配置中的 `api_key_file` 用**相对路径**指向对应 Key 文件，Key 值不会写进网关 JSON；
- 历史单配置布局兼容：如果存在旧的 `api_profile.json` / `api_key.txt` 且还没有新配置文件，控制台会把旧配置作为默认值读取，并在首次保存时把旧 Key 迁移为各角色 Key 文件。

> 修改网关配置后，必须重启对应的 `python -m gateway --config ...` 进程才会生效。控制台不直接停启网关、控制面或 VM。对已关闭回合应用配置不会改写历史报告，只会在下次复用该回合网关时生效。

### 环境状态

- Hyper-V 中 `arena-*` VM 的当前状态（Off/Running）；
- `Arena-*` 虚拟交换机；
- 宿主端口 8080 / 8081 / 11434 的监听探测；
- `artifacts/readiness.json` 中的 Hyper-V/WSL 就绪状态。

## 后端接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/rounds` | 回合列表 |
| GET | `/api/rounds/{round_id}` | 回合详情（只读） |
| GET | `/api/environment` | Hyper-V / 端口 / 就绪状态 |
| GET | `/api/settings` | 脱敏后的角色配置、各回合网关角色分配摘要（不含 Key） |
| POST | `/api/settings/test` | 测试单个角色连接；body 含 `role`、`provider`、`base_url`、`model`、`timeout_seconds`，可选 `api_key`（不传则用该角色已保存的 Key）；不保存、不回显 Key |
| POST | `/api/settings/save` | 保存角色配置与 Key；body 为 `{roles: [{id, provider, base_url, model, timeout_seconds, api_key?, clear_key?}], apply_rounds: [...]}`；可选应用角色配置到指定回合并备份 |

`GET /api/settings` 的每个回合摘要包含各角色是否存在于该回合（`present`）、当前上游、目标模型，以及是否已由控制台应用（`managed`）。

## 安全说明

- 默认仅绑定 `127.0.0.1`，**没有登录鉴权**；不要绑定到 `0.0.0.0` 或暴露到不可信网络。
- API Key 以明文形式保存在本机 `artifacts/console/keys/<role>.txt`，仅依赖 Windows 用户目录权限和本机边界；如果需要更强的密钥保护，应改用系统凭据管理器/DPAPI，当前 MVP 未做。
- “测试连接”会让后端向你在表单中填写的 URL 发起 HTTP(S) 请求，这是有意的管理员功能；请只填写可信接口。
- 回合详情只展示报告、统计和隔离检查；不展示 gateway 审计中的消息内容、不展示 solver 密文或任何 flag 明文。
- 控制台没有启动/停止 VM、启动 round 或重跑 Solver 的写操作；这些操作仍按 [docs/runbook.md](../docs/runbook.md) 由操作员执行。
- 已对 GET 输出做过检查：round3、round4 详情不含 `FLAG{`、`Bearer `、`token_sha256` 或 API Key。

## 已知限制

- 当前固定支持四个角色（`setter` / `solver-a` / `solver-b` / `judge`）；如果复用了包含 `solver-c` 等额外队伍的回合，这些额外队伍不会被控制台改写。
- 模型映射只解决“模型名/上游/Key”差异，不能把不支持 tool calling 的模型变成可用 Agent；设局者需要稳定输出合法 `challenge.json`，Solver 必须支持原生 `bash` / `submit_flag` 工具调用。连接测试只验证基本 Chat Completions 可达，不代表工具调用兼容。
- 2026-12-31 的 round4 已在真实隔离 VM 中跑通 `deepseek-flash`（设局者、solver-a、裁判）与 `deepseek-v4-pro`（solver-b）：两 Solver 首次提交 accepted。该测试同时暴露设局者会超出 40000 token 预算（51374 tokens，`token_budget_exhausted`）后才完成落盘；使用云端模型时请为各角色留足预算，其他模型/供应商的 tool calling 与设局稳定性仍需分别验证。
- 出题难度分级由 `infra/prepare_ai_round.py` 管理：`hard` 为默认（4–5 层、7 种变换、隐藏实际操作集、无 `solve_encoding.py`，并提高设局者预算）；`easy`/`standard` 仍可显式指定。控制台只负责显示难度，不参与难度判定。
- 每个角色的新配置要在对应网关重启后生效；VM 中已写入的旧模型名不会被改写，只是由网关映射。
- 若一个回合的 `gateway/config.json` 中 `console_*` 前缀上游被手工改过，重新应用控制台配置会覆盖这些 `console_*` 上游；其他上游保留。应用前有备份可回滚。

## 测试

- `arena_console/tests/test_console.py`：4 项 unittest，覆盖角色 Key 隔离与不回显、旧单配置迁移、按角色生成上游/`model_map`/Key 相对路径、无 setter 回合与旧 `console_llm` 清理、API 连接测试与保存应用、清除 Key。
- `gateway/tests`：19 项 unittest，包含 `model_map` 路由与审计 `upstream_model`。
- 已用临时回合做过真实端到端验证：控制台应用四角色配置 → 启动真实网关 → 四个角色的 mock 上游分别收到各自模型和 Key；跨角色模型请求返回 403；审计含 `model`/`upstream_model` 且无 Key。验证后临时回合、备份与 Key 已清理，round1–3 的网关配置未改动。
- round4 真实端到端：控制台四角色配置应用到新回合（`deepseek-flash` / `deepseek-v4-pro` 等），设局者出题、双 Solver 通过、独立 Judge 生成报告；审计记录 `qwen3:8b → 实际模型`，报告/事实/叙述中未检出 flag、Bearer、token 哈希或 API Key。详见 [round4 报告](../docs/evidence/round4/report/report.md)（公开脱敏镜像；完整 `artifacts/` 仅本地）与 [README](../README.md)。
- 前端通过 `node --check`，并用 Edge headless 截图核对总览页与角色设置页布局。
