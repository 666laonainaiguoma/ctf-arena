# CTF Arena

一个在 Windows 11 专业版 + Hyper-V 上搭建并验证的本地多 AI 夺旗演练环境：**AI 设局者 + 多个隔离 AI 解题者 + 独立 AI 裁判**，用 **Hyper-V 虚拟机 + 本地虚拟网络** 隔离，通过自建模型网关统一访问本地 Ollama 或外部 OpenAI 兼容 API；控制台支持为不同角色分别配置 AI。

> **English overview.** CTF Arena is a Windows 11 + Hyper-V lab for running an AI challenge setter, isolated AI solvers, and an independent AI judge through a shared model gateway. Verified rounds 1, 3, 4, and the first real `hard` round 5 are recorded (round 2 was a failed setter attempt kept for iteration evidence); sanitized excerpts live in [docs/evidence/](docs/evidence/README.md). Round 5 was solved by both solvers in 3–4 steps with no helper script, and its judge still rated actual hardness below the nominal level. This is a research/lab harness, not a one-click deployable product: real VM rounds require Windows 11 Pro, Hyper-V, administrator rights, and separately obtained third-party images/models. Code is MIT-licensed; no flags, tokens, API keys, VM disks, images, or models are included. See [docs/github-oneclick-deployment.md](docs/github-oneclick-deployment.md) for feasibility and the remaining publish checklist.
>
> **发布状态（2027-01-01）**：已推送至私有 GitHub 仓库 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)（`main`）；GitHub Actions `CI` 已在 Windows + Python 3.12/3.13 上通过。仓库当前为 **Private**，尚未发布 Release；`artifacts/`、`.venv/` 保持未跟踪，公开证据只包含 [docs/evidence/](docs/evidence/README.md) 的脱敏摘录。完整评估、已完成项与后续步骤见 [docs/github-oneclick-deployment.md](docs/github-oneclick-deployment.md)。

**已验证状态（截至 2027-01-01）**：Hyper-V 实验室已实际运行并完成 round1、round3、round4、round5 的验证；round2 是失败的 AI 设局尝试，保留作复盘证据。round5 是首次真实模型 `hard` 回合，已完成并关闭；round1–4 保持原样。

- **round1（人工种子题，2026-12-31）**：2 个 Solver VM 各自在隔离网络中解出 `seed-header-gate`，各 100 分；隔离探测 9/9 通过。报告：[round1/report.md](docs/evidence/round1/report/report.md)。
- **round2（AI 设局首次尝试，失败，2026-12-31）**：`arena-setter` VM 用 `qwen3:8b` 写出了题目设计；Solver 端模型没有调用工具，回合作废。没有可公开的报告、裁判或隔离文件，原始日志仅本地保留；详见下文。
- **round3（AI 设局设计 + 2 Solver + 独立 Judge VM，2026-12-31）**：复用 round2 中 AI 设局者产出的设计（宿主重新校验），重新签发独立 flag；两个 Solver VM 均被 checker 接受，各 150 分；`arena-judge` VM 独立生成裁决报告。报告：[round3/report.md](docs/evidence/round3/report/report.md)。
- **round4（真实云端四角色 AI，2026-12-31）**：通过控制台为四个角色分别配置 DeepSeek API 并应用到新回合；AI 设局者全新出题，`solver-a`（`deepseek-flash`）与 `solver-b`（`deepseek-v4-pro`）各 150 分、首次提交即通过；独立 Judge VM 生成裁决；隔离探测各 9/9。设局者超出 token 预算（51374/40000）但已写出合法题目，作为异常记录。报告：[round4/report.md](docs/evidence/round4/report/report.md)。
- **round5（首次真实 `hard` 回合，2027-01-01）**：全新 AI 题《折痕中的旗标》（150 分；`hard`，5 层互异变换 `rot13 → base64 → reverse → base85 → url`，2 条提示，无辅助脚本；Solver 只看到 7 种候选操作菜单，不知道实际用了哪些、顺序如何）。`solver-a`（`deepseek-flash`）3 步 / 8757 tokens / 47.637 秒，`solver-b`（`deepseek-v4-pro`）4 步 / 9871 tokens / 32.320 秒，均首次提交 accepted、各 150 分、无重启，且都自行编写枚举脚本；设局者 `deepseek-flash` 6 步 / 61446 tokens、`status=final_answer`，在 120000 token 预算内。独立 Judge VM（`deepseek-flash`，1 步 / 4616 tokens，2778 字符）指出题面/提示仍泄露 `%` 十六进制、`=` 填充、长度 5 的倍数、ROT13 对称等结构指纹，**`hard` 实际难度仍明显低于名义等级**；隔离各 9/9；四角色均使用外部 DeepSeek API。报告：[round5/report.md](docs/evidence/round5/report/report.md)。
- round5 收尾时 7 台 `arena-*` VM 全部 Off，Gateway/Control 已停止（round5 四角色均使用外部 DeepSeek API，未使用本地 Ollama），仅本地控制台运行于 <http://127.0.0.1:8765>；round1–4 未改动。本地 Web 控制台可单独启动（见下文）；需要复跑时见 [docs/runbook.md](docs/runbook.md)。

## 本地控制台

运行 `python -m arena_console` 后打开 <http://127.0.0.1:8765>（默认只监听本机）。控制台提供：

- **总览 / 回合详情**：排行榜、提交审计、隔离验收、网关用量、AI 题目设计、裁判叙述和报告全文；
- **角色 AI 设置**：设局者、解题者 A、解题者 B、独立裁判各自独立填写接口类型、Base URL、模型、超时与 API Key；每个角色可单独“测试连接”，并可一次把四个角色的配置应用到已有回合的 `gateway/config.json`（自动备份旧配置；运行中的网关需重启才能生效）；
- **环境状态**：Hyper-V VM、虚拟交换机、宿主服务端口与就绪检查。

每个角色的配置保存到 `artifacts/console/api_profiles.json`，Key 分别保存到 gitignored 的 `artifacts/console/keys/<role>.txt`；应用时网关为每个角色生成独立上游（`console_setter` / `console_solver_a` / `console_solver_b` / `console_judge`），通过 `api_key_file` 读取对应 Key，并用上游级 `model_map` 把 VM 中预置的模型名映射成新模型，因此**换角色 AI 不需要重建 VM**，不同 Solver 也可以使用不同模型。Key 不会进入页面响应、网关 JSON 或日志。启动、机制与安全说明见 [arena_console/README.md](arena_console/README.md)。控制台当前只做只读运维视图和角色 AI 配置，不负责启停 VM / 服务；对已关闭回合应用配置不会改写历史报告。

> **安全警告**：控制台**没有登录鉴权**，默认只绑定 `127.0.0.1`。不要绑定 `0.0.0.0`、做端口转发、暴露到公网或在共享主机上开放；角色 API Key 以明文保存在 `artifacts/console/keys/`（已 gitignore），只应留在受信本机并按需轮换。

账号与仓库发布方面的评估见 [docs/github-oneclick-deployment.md](docs/github-oneclick-deployment.md)：**源码 + 本地控制台 + 两阶段半自动一键脚本可行；完全零交互的一键部署不现实**（管理员权限和重启不可绕过），且应避免把模型、VHDX、下载的第三方工具和任何 `artifacts/` 密钥产物提交到仓库。本仓库尚未实现统一的部署编排脚本。

## 实际验证结果

| 项目 | 结果 |
|---|---|
| 赛务控制面 | 23 项 unittest 通过 |
| 模型网关 | 19 项 unittest 通过（含 `model_map` 角色/模型映射） |
| Agent 运行时 | 35 项 unittest 通过（stdlib-only） |
| 种子靶题 | 10 项 unittest 通过 |
| 基础设施生成器 | 26 项 unittest 通过（含 10 项出题难度/变换测试） |
| 本地控制台 | 4 项 unittest 通过（角色 Key 隔离、按角色应用、API 测试与备份） |
| 离线测试合计 | **117 项通过**（六套；round5 后复跑） |
| 出题难度分级 | `easy` / `standard` / `hard` 已实现，`hard` 为默认：7 种变换、4–5 层、隐藏实际操作集、不预置求解脚本，校验器拒绝泄底；**round5 首次真实模型 hard 回合已完成**，但 Judge 认为实际难度仍低于名义等级 |
| 按角色 AI 路由 | mock 端到端通过；round4 用真实 DeepSeek API 完成“设局者 → 2 Solver → Judge”全链路；round5 再次完成四角色真实云端调用（setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`） |
| 本地模型 | Ollama `qwen3:8b`，工具调用与网关链路已实测 |
| 主机隔离 | Hyper-V `Arena-Services` + `Arena-Solver-1/2/3` 虚拟交换机；路由器 nftables forward 默认 drop，仅放行 Solver 到网关/提交端口并 SNAT |
| 隔离验收 | round1、round3、round4、round5 各自两个 Solver 均 9/9 项（详情见各 round 的 `isolation/summary.json`） |

六套离线测试合计 **117 项**通过（control 23、gateway 19、agent_runtime 35、seed 10、infra 26、console 4）。round4 与 round5 已在真实隔离 VM 中用外部 DeepSeek API 验证四角色配置与 `model_map`；round1–3 的网关配置保持原样，round3 报告的 AI 设局/裁判仍由 `qwen3:8b` 产生。所有实验 VM 与网关/控制面在 round5 收尾后已停止，仅控制台运行。

### round1：人工种子题，验证 VM 与网络

- 拓扑：`arena-router`（4 NIC）、`arena-solver-a/b`、`arena-target-a/b`，共 5 台 VM，每个 Solver 位于独立 `Arena-Solver-*` 私有交换机。
- 两个 Solver 的 agent 均在各自 VM 中以非 root 的 `arena` 用户运行。
- 结果：`solver-a` 100 分（4 步、5838 tokens、约 125 秒），`solver-b` 100 分（4 步、5712 tokens、约 132 秒）。
- 公开证据：[report.md](docs/evidence/round1/report/report.md)、[judge/narrative.md](docs/evidence/round1/judge/narrative.md)、[judge/facts.txt](docs/evidence/round1/judge/facts.txt)、[isolation/summary.json](docs/evidence/round1/isolation/summary.json)。`report.json` 与原始 gateway 审计仅本地 `artifacts/`。

### round2：AI 设局首次尝试（失败，供复盘）

- `arena-setter` VM 运行 `qwen3:8b`，写出 `/home/arena/work/challenge.json`。第一次输出是 YAML 风格映射而不是严格 JSON；宿主校验器发现并拒绝后改为同时接受 **JSON 或 YAML 映射**，仍严格校验字段、长度、允许的变换集合以及编码/解码可逆性。
- 被接受的 AI 设计：标题「加密数据的多重编码」，150 分，变换顺序（宿主/裁判可见、Solver 未知顺序）`hex → base64 → rot13`，3 条提示。
- 失败原因：Solver 模型的首次回答没有按约定调用工具（`solver-a` 直接给出文字结论，`solver-b` 返回空 content/无 tool_calls），提交为 0。该轮关闭并作废，没有当作正式结果。
- 原始证据（设局者日志、校验失败记录、尝试 1/2 审计）仅保存在本地 `artifacts/rounds/round2/`（gitignored，可能含候选 flag 模式）；未纳入公开证据镜像。

### round3：AI 设局设计 + 双 Solver + 独立裁判 VM

- 继续使用 round2 设局者 AI 设计的题目，但为 round3 重新签发每队独立 flag、独立令牌与密文。
- 为减少 8B 模型在“自己写代码解码”上的不稳定，宿主给每个 Solver 预置 `solve_encoding.py` 辅助脚本（遍历变换顺序打印候选 flag），并强化系统提示：必须调用 bash 与 `submit_flag`，未 accepted 不得结束。因此本轮验证的是角色/隔离/审计闭环，而**不是高难度自主解题能力**。
- 结果：`solver-a` 150 分（2 次模型调用、2790 tokens、约 129 秒）；`solver-b` 150 分（3 次网关调用共 3917 tokens，包含首次空回复的失败尝试；约 278 秒）。
- 运维事件：`solver-b` 第一次模型返回空 content 且无 tool_calls；用新的 cloud-init instance-id 重启同一 VM 一次后成功。没有更换 Solver、flag 或题目。
- 隔离验收：两个 Solver 最终均 `all_expected=true`（9/9）：本队靶机、网关 8080、控制面 8081、`gateway.arena` 可达；另一队靶机、另一队 Solver SSH、宿主 Ollama 11434、宿主 Windows SSH 22、公网 1.1.1.1:443 全部不可达。
- 独立裁判：`arena-judge` VM 位于 `Arena-Services` 网络，agent 读取宿主准备的确定性事实（不含 flag），经 judge 令牌调用网关，生成裁决文本；2 次调用、5056 tokens。控制面用量与报告均包含裁判调用，报告无 flag/Bearer/token 哈希泄露。
- 公开证据：[report.md](docs/evidence/round3/report/report.md)、[judge/facts.txt](docs/evidence/round3/judge/facts.txt)、[judge/narrative.md](docs/evidence/round3/judge/narrative.md)、[isolation/summary.json](docs/evidence/round3/isolation/summary.json)。`challenge_design.json`、`report.json` 与原始审计仅本地 `artifacts/`。

### round4：四角色真实云端模型端到端（DeepSeek API）

- 通过控制台把角色配置应用到新建回合：设局者 `deepseek-flash`、solver-a `deepseek-flash`、solver-b `deepseek-v4-pro`、裁判 `deepseek-flash`，全部走 `https://api.deepseek.com/v1`；VM 内仍写入并请求 `qwen3:8b`，由网关 `model_map` 映射到各角色真实模型与独立上游，Key 只在宿主 `artifacts/console/keys/`。
- 设局者 `arena-setter` 全新设计题目《三层封蜡的 Base32 假面》（`base64 → base32 → rot13`，3 条提示，150 分），没有复用旧题。它运行 6 步、51374 tokens，超过 40000 预算，agent 状态为 `token_budget_exhausted`；但在被预算截停前已写出合法 `challenge.json`，宿主取回并校验通过后继续部署。该预算超限是本轮明确记录的异常。
- solver-a：2 步、2414 tokens、41.355 秒，首次提交 accepted，150 分；solver-b：2 步、2809 tokens、46.120 秒，首次提交 accepted，150 分。两者均无重试或重启，均使用种子内辅助脚本 `solve_encoding.py`。
- 独立裁判 `arena-judge` 用 `deepseek-flash` 运行 1 步、4151 tokens，生成 2727 字符裁决，其中明确指出设局者预算超限、题目难度偏低和云端数据边界；裁判仍是 LLM 叙述，不是人工复核。
- 隔离验收：两个 Solver 均 `all_expected=true`（9/9）。`arena-router` 与 `arena-target-a/b` 沿用 round1；靶机只用于“本队靶机可达”探测，不参与本题 flag 校验。
- 公开证据：[report.md](docs/evidence/round4/report/report.md)、[judge/facts.txt](docs/evidence/round4/judge/facts.txt)、[judge/narrative.md](docs/evidence/round4/judge/narrative.md)、[isolation/summary.json](docs/evidence/round4/isolation/summary.json)。`challenge_design.json`、`report.json` 与原始审计仅本地 `artifacts/`。
- 限制：四个角色的提示词、工具调用与输出都发给了外部 DeepSeek API；题目仍是模板化编码题 + 辅助脚本；本轮只有 2 个 Solver；未做侧信道/虚拟化逃逸评估。

### round5：首次真实 `hard` 难度回合（2027-01-01）

- 通过控制台为四角色配置外部 DeepSeek API：设局者 `deepseek-flash`、solver-a `deepseek-flash`、solver-b `deepseek-v4-pro`、裁判 `deepseek-flash`；VM 内仍预置 `qwen3:8b`，由网关 `model_map` 映射。四角色均实际调用外部模型，API Key 只在宿主侧 `api_key_file`。
- 难度：`hard`（4–5 层、隐藏实际操作集与顺序、无 `solve_encoding.py`、提示 0–2 条）。设局者 `arena-setter` 全新设计题目《折痕中的旗标》（150 分；实际 5 层互异变换 `rot13 → base64 → reverse → base85 → url`，2 条提示），运行 6 步、61446 tokens，状态 `final_answer`，在 120000 tokens / 12 步 / 420 秒预算内；宿主按 hard 规则校验（层数、互异性、可逆性、题面/提示未出现实际使用操作名或别名）后部署。**round4 的 setter 预算超限在本轮未复现。**
- Solver 只看到 7 种候选操作菜单与“实际使用 4–5 个互不相同操作、顺序未知”的说明，没有预置 helper；两者都自行编写并运行 Python 脚本枚举子集与顺序。solver-a：3 步、8757 tokens、47.637 秒，提交时间 02:46:38.928Z；solver-b：4 步、9871 tokens、32.320 秒，提交时间 02:46:23.611Z；均首次提交 accepted、各 150 分、无重启。
- 独立 Judge VM（`deepseek-flash`，1 步、4616 tokens，2778 字符）接受本轮结果，但明确指出：`hard` 的有效难度明显低于名义等级；题面与提示以“`%` 后接两位大写 A-F 或数字”“还原后长度为 5 的倍数”“`=` 填充、大小写混用”“最内层字母对称偏移”等描述实质泄露了结构指纹，校验器只检查操作名/别名，未阻止语义线索泄底；建议后续引入需要多轮假设-验证的真实 Web/Pwn/二进制题型。**Judge 是 LLM 叙述，不是人工复核。**
- 隔离验收：两个 Solver 均 `all_expected=true`（9/9）；全部 7 台 `arena-*` VM 在收尾时 Off，Gateway/Control 已停止（round5 未使用本地 Ollama），仅控制台运行于 `127.0.0.1:8765`；round1–4 未改动。
- 公开证据：[report.md](docs/evidence/round5/report/report.md)、[judge/facts.txt](docs/evidence/round5/judge/facts.txt)、[judge/narrative.md](docs/evidence/round5/judge/narrative.md)、[isolation/summary.json](docs/evidence/round5/isolation/summary.json)。`challenge_design.json`、`challenge.json`、`report.json` 与原始审计仅本地 `artifacts/`。
- 限制：题目仍是模板化编码谜题，hard 结果只证明该配置在 `deepseek-flash` / `deepseek-v4-pro` + 本 harness 下可解，不代表真实网络安全难度；仅 2 个 Solver 且为同族模型；所有提示词/工具调用/输出已发送至外部 DeepSeek API；未独立重放编码链。

### AI 出题难度分级（2026-12-31 加入；round5 首次真实 `hard` 验证）

`prepare_ai_round.py init` 新增 `--difficulty {easy,standard,hard}`，**默认 `hard`**；难度写入回合目录 `difficulty.txt`，`deploy` 会读取并可用 `--difficulty` 做一致性校验。

| 档位 | 层数 | 操作集合 | 求解脚本 | 提示 | 设局者默认预算（steps / tokens / wall） |
|---|---:|---|---|---|---|
| `easy` | 2–3 | 告诉 Solver 实际用了哪些 | 预置 `solve_encoding.py` | 0–3 条 | 8 / 40000 / 240s |
| `standard` | 3–4 | 告诉 Solver 实际用了哪些 | 不预置，自己写脚本 | 0–3 条 | 10 / 80000 / 300s |
| `hard` | 4–5 | **不告诉**具体用了哪些（只给 7 种候选菜单） | 不预置，自己写脚本枚举子集与顺序 | 0–2 条 | 12 / 120000 / 420s |

- 变换菜单从 5 种扩到 7 种：`base64`、`base32`、`hex`、`rot13`、`reverse`，新增 `base85`（Python `b85encode`）和 `url`（URL 百分号编码）。
- `hard` 校验器会拒绝在标题、描述或提示里出现实际使用操作的名称/常见别名（如 `base85`、`rot13`、`十六进制`、`反转`、`urlencode` 等），也拒绝 3 层或 3 条以上提示；提示上限 240 字。未使用的操作名可以作为诱饵出现。**该校验是字符串/别名级，不是语义级**：round5 的题面仍通过字符集、填充、长度与对称性描述泄露了层结构。
- 设局者默认预算随难度提高，也可在 `init` 时用 `--setter-steps` / `--setter-tokens` / `--setter-wall-seconds` 覆写；控制面、网关和 VM 内 agent 预算会同步使用该值。round5 的 setter 在 120000 token 预算内完成（6 步 / 61446 tokens），**round4 的 40k 预算超限未复现**；但单次响应内的 token 超限仍不是硬截断，预算约束不能视为绝对保证。
- `deploy` 会按难度生成 Solver 提示词与 seed：`hard` 的 Solver 提示明确“具体用了哪些操作不会告诉你”，并且 seed 中不再有 `solve_encoding.py`；`easy` 仍保留辅助脚本。`challenge_design.json`、manifest 与设局元数据都会记录 `difficulty`。
- 离线测试覆盖（infra 16 → 26 项）；**round5 已用真实模型跑通 hard**：两 Solver 无 helper、3–4 步内首次 accepted，但 Judge 认为实际难度仍明显低于名义等级（详见上文）。因此“hard 可解”已验证，“hard 足够难”未被证明；round1–4 保持原样，均无 `difficulty` 字段/文件。

## 主机与网络事实

- Windows 11 专业版，内部版本 26300；32 GB RAM、16 逻辑处理器、RTX 5060 8 GB。
- Hyper-V 功能已启用并重启；当前用户在 `Hyper-V Administrators`；`vmms` 可用。
- WSL 功能已启用，但 WSL 运行时/发行版因安装超时未完成；**实验运行不依赖 WSL**。`infra/wsl_prepare_image.sh` 保留但本次未使用。
- 镜像路线：尝试过官方 Azure VHD（`azure` 云镜像），其 cloud-init 只启用 Azure 数据源，忽略 NoCloud `cidata` seed，已弃用；最终使用**通用 Ubuntu 24.04 cloud qcow2**，用便携版 `qemu-img 2.3` 转成动态 VHDX，再用 Hyper-V 管理工具扩到 8 GiB。基础镜像保存在本地 `artifacts/images/ubuntu-24.04-arena-base.vhdx`（实际约 2.0 GB，虚拟 8 GB），不随仓库分发。
- 网络：`Arena-Services` 172.31.10.0/24（宿主 .1、路由器 .254、Setter .20、Judge .30）；`Arena-Solver-1/2/3` 分别为 172.31.21/22/23.0/24（路由器 .254、靶机 .10、Solver .20）。Solver 只允许主动访问宿主 `172.31.10.1` 的 TCP 8080/8081；路由器 forward 默认 drop，其他出站丢弃；宿主防火墙只允许 `172.31.10.0/24` 访问这些端口。
- 模型出口：宿主 Ollama 监听 `127.0.0.1:11434`，模型库路径由 `OLLAMA_MODELS` 指定（本机实测使用独立数据盘目录）；网关绑定 `172.31.10.1:8080`，控制面提交 API 绑定 `172.31.10.1:8081`。Solver 不持有真实模型 key。round4、round5 使用外部 DeepSeek API，未使用本地 Ollama；round1、round3 使用本地 `qwen3:8b`。
- 操作员 SSH 私钥和所有 runtime/flag/token 只在 gitignored 的 `artifacts/` 下，不能外传或提交。

## 主要目录

```text
ctf-arena/
  .github/         CI（windows-latest：六套离线测试、compileall、JS 语法、PowerShell parser、release_check）
  bootstrap/       管理员启用 Hyper-V/WSL、就绪检查
  docs/            架构、赛制、威胁模型、运行手册、发布评估；docs/evidence/ 为公开证据摘录
  control/         控制面：回合、flag、提交、计分、报告
  gateway/         模型出口：鉴权、预算、日志、Ollama/云端透传
  arena_console/   本地 Web 控制台（FastAPI 后端 + 原生前端）
  agent_runtime/   VM 内的 stdlib-only LLM 工具循环
  challenges/      种子 Web 靶题 seed-header-gate
  infra/           网段规划、cloud-init、seed ISO、round 生成、VM 脚本、隔离检查
  scripts/         本机非隔离联调脚本 local_demo.py、发布检查 release_check.py
  requirements*.txt / LICENSE / NOTICE
  artifacts/       运行时产物（gitignored，不入库）：完整 round1–5 证据、VM 磁盘、镜像、密钥与日志
```

## 安装与快速开始

### 环境要求

- **离线测试 / 本地服务**：Python 3.11+（本机验证 3.14.8；CI 工作流使用 3.12 与 3.13）、Node.js（仅用于 `node --check`）、git。
- **真实 Hyper-V 回合**：Windows 11 Pro / Enterprise / Education、Hyper-V、管理员权限；Ubuntu 24.04 cloud 镜像、`qemu-img`、Ollama 或外部 OpenAI 兼容 API 均需自行准备，**不随仓库分发**。完整步骤见 [docs/runbook.md](docs/runbook.md)。

### 安装依赖

```powershell
git clone <repo-url> ctf-arena
cd ctf-arena
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

- `requirements.txt`：运行控制面、模型网关、本地控制台所需的依赖（`fastapi`、`uvicorn`、`httpx`、`pydantic`、`PyYAML`）。
- `requirements-dev.txt`：包含上述运行时依赖，并加入 `pycdlib`（生成 seed ISO 与运行 infra 测试所需）。测试使用标准库 `unittest`，无需 pytest。
- `infra/requirements.txt` 仍保留给实验室 `.venv` 的历史用法（`pycdlib` + `PyYAML`）。

### 启动本地控制台

```powershell
.\.venv\Scripts\python.exe -m arena_console
```

打开 <http://127.0.0.1:8765>（默认只监听本机）。**控制台无登录鉴权**，角色 API Key 明文保存在 gitignored 的 `artifacts/console/keys/<role>.txt`；不要绑定 `0.0.0.0`、不要端口转发或暴露公网。详见 [arena_console/README.md](arena_console/README.md)。

### 离线测试与发布检查

六套离线测试无需 Hyper-V、网络或真实模型：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s control/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s gateway/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s agent_runtime/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s challenges/seed-header-gate/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s infra/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s arena_console/tests -v
```

预期：control 23、gateway 19、agent_runtime 35、seed 10、infra 26、arena_console 4，合计 **117 项**通过。

发布检查（stdlib-only；读取 `git ls-files` 的已跟踪/已暂存内容）：

```powershell
git add -A
.\.venv\Scripts\python.exe scripts\release_check.py
```

它检查：`artifacts/`、`.venv/`、缓存、密钥、数据库、镜像/ISO、日志等未被跟踪；`.gitignore` 仍覆盖运行目录且不忽略源码；已跟踪内容中没有真实 flag、API Key、私钥、Bearer 令牌、`token_sha256` 摘要、从本地 `artifacts/` 复制的真实密钥值或本机绝对路径；所有 Markdown 相对链接都指向已跟踪文件；`docs/evidence/round*/` 中不含敏感值。脚本不会打印密钥值；在 CI 中因 `artifacts/` 不存在会跳过“本地密钥交叉比对”。

CI 工作流见 [.github/workflows/ci.yml](.github/workflows/ci.yml)：在 `windows-latest` 上用 Python 3.12 与 3.13 安装依赖、运行六套测试、`compileall`、`node --check arena_console/static/app.js`、PowerShell parser check 和 `scripts/release_check.py`。工作流已在 GitHub Actions 上运行通过（首次运行：[run 53082205931](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53082205931)，两个 Python 版本均 success）；本地也执行了等价的 Python 3.14.8、Node 与 PowerShell 5.1 检查。

## 复跑与排查

以下示例使用本机 `artifacts/` 中已有的回合产物（**公开仓库不含 `artifacts/`**，需先在本机生成回合产物；示例用已安装 `requirements-dev.txt` 的 Python 环境）。详细步骤和限制见 [docs/runbook.md](docs/runbook.md)。

```powershell
# 1) 启动 Ollama（仅本地模型回合需要；round4/round5 使用外部 DeepSeek API）
$env:OLLAMA_MODELS='<your-ollama-models-dir>'
$env:OLLAMA_HOST='127.0.0.1:11434'
ollama serve

# 2) 启动某轮的模型网关（示例：round3）
python -m gateway --config artifacts\rounds\round3\gateway\config.json

# 3) 启动该轮控制面 API（需要该轮 secrets/host_admin_token.txt）
$env:CTFARENA_ADMIN_TOKEN=(Get-Content artifacts\rounds\round3\secrets\host_admin_token.txt -Raw).Trim()
python -m control --db artifacts\rounds\round3\control\arena.sqlite3 serve --host 172.31.10.1 --port 8081

# 4) 根据 manifest 创建 VM（已存在同名 VM 会跳过）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\New-ArenaVms.ps1 -ManifestPath artifacts\rounds\round3\manifest.solvers.json
```

更完整的 round/裁判 VM 生成方式见 [infra/prepare_round.py](infra/prepare_round.py)、[infra/prepare_ai_round.py](infra/prepare_ai_round.py) 以及运行手册。由于验证后 VM 与测试服务已停止，重新开赛前要依次启动路由器/靶机、网关/控制面、`start-round`，再启动 Solver；Judge seed 要在回合结束后用 `prepare_ai_round.py judge` 生成。`artifacts/rounds/round5/` 是首次 hard 回合的完整本地产物（含 `difficulty.txt`）。

## 已验证 vs 尚未覆盖

已验证：

- Hyper-V + 私有/内部虚拟交换机 + 路由器 nftables 的真实 VM 隔离；
- 每队独立 flag、令牌、密文与独立检查；
- AI 设局者产出的设计被宿主校验并部署（round3、round4、round5）；
- 两个 AI Solver 在各自 VM 内完成并提交（round1 人工题；round3、round4、round5 AI 题）；
- 独立 AI 裁判 VM 在 Services 网络内生成裁决文本（round3、round4、round5）；
- 四角色配置真实 DeepSeek 模型完成 round4（setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`）；首次真实 `hard` 回合 round5 完成：setter 预算内 `final_answer`、两个 Solver 无 helper 3–4 步解出、Judge 指出难度仍偏低；
- 报告与公开证据摘录不泄露 flag、token、API Key 或个人路径（由 `scripts/release_check.py` 扫描）。

尚未覆盖 / 限制：

- AI 设局仍是确定性的编码谜题模板（`hard` 提高了层数、隐藏了操作集与顺序并去掉 helper，但 round5 的题面/提示仍泄露结构指纹，两 Solver 3–4 步即解出；Judge 认为实际难度明显低于名义等级）；还没有真实 Web/Pwn/二进制漏洞题型。
- round4 的 setter token 预算超限（51374/40000）是历史异常；round5 未复现（61446/120000，`final_answer`），但单次响应内 token 超限仍非硬截断，预算约束不是绝对保证。
- round3 曾出现 `solver-b` 空回复后重启 VM 一次的情况；round5 无重启，但运行时仍无自动空回复重试。
- WSL 运行时未安装；`wsl_prepare_image.sh` 未实际使用，实验不依赖 WSL。
- 只有 2 个 Solver，round5 仍为 DeepSeek 同族模型；结果不具统计显著性，不能估计跨模型可解率或校准难度。
- round4、round5 所有角色提示词、工具调用与输出都发给了外部 DeepSeek API（数据出境）；供应商数据留存、跨境合规与模型行为未评估。
- 未评估虚拟化逃逸、侧信道、长期资源滥用、跨回合模型记忆泄露或 nftables 规则的形式化正确性；Judge 是 LLM 叙述而非人工复核，未独立重放编码/解码链。
- 控制台无登录鉴权、Key 明文保存在本机；尚无统一的一键部署编排脚本；仓库已推送至私有 GitHub，但尚未发布 Release，也尚未公开。

## 许可、第三方与安全边界

- **许可**：本项目代码使用 MIT License（见 [LICENSE](LICENSE)），Copyright (c) 2027 CTF Arena contributors。
- **第三方**：Ubuntu cloud 镜像、QEMU/`qemu-img`、Ollama 与模型权重、DeepSeek API（及其他 OpenAI 兼容供应商）、Windows/Hyper-V 均**不随本仓库分发**，各有各的许可与条款；详见 [NOTICE](NOTICE)。仓库不含任何 VHDX、ISO、模型、下载的 `qemu-img`、真实 flag、令牌、API Key、浏览器截图或 `artifacts/` 内容。
- **安全警告**：本项目会在隔离 VM 中运行 AI 生成的任意 shell 命令。`bash` 工具不是沙箱，隔离边界是 Hyper-V + 虚拟网络；不要在宿主机或不受信网络直接运行 Agent。本地控制台无登录鉴权，不得暴露到公网或端口转发；角色 API Key 明文保存在 gitignored 的 `artifacts/console/keys/`，只应留在受信本机并按需轮换。详见 [docs/threat-model.md](docs/threat-model.md)。
- **结果边界**：AI 裁判不是人工复核或法律裁决；题目是模板化编码谜题，不代表真实 CTF 难度；具体局限见上文“已验证 vs 尚未覆盖”。

## 证据与文档

- 公开证据摘录：[docs/evidence/README.md](docs/evidence/README.md)（round1/3/4/5 的 `report.md`、`judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json`）。完整 `artifacts/` 仅本地，已被 gitignore。
- 设计与操作文档：[architecture.md](docs/architecture.md)、[game-rules.md](docs/game-rules.md)、[threat-model.md](docs/threat-model.md)、[runbook.md](docs/runbook.md)。
- 发布评估、已完成项、剩余缺口与推送步骤：[github-oneclick-deployment.md](docs/github-oneclick-deployment.md)。
