# CTF Arena

[![CI](https://github.com/666laonainaiguoma/ctf-arena/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/666laonainaiguoma/ctf-arena/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/666laonainaiguoma/ctf-arena?display_name=tag)](https://github.com/666laonainaiguoma/ctf-arena/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

一个在 Windows 11 专业版 + Hyper-V 上搭建并验证的本地多 AI 夺旗演练环境：**AI 设局者 + 多个隔离 AI 解题者 + 独立 AI 裁判**，用 **Hyper-V 虚拟机 + 本地虚拟网络** 隔离，通过自建模型网关统一访问本地 Ollama 或外部 OpenAI 兼容 API；控制台支持为不同角色分别配置 AI，并新增分阶段、幂等、可 dry-run 的部署编排入口。

> **English overview.** CTF Arena is a Windows 11 + Hyper-V lab for running an AI challenge setter, isolated AI solvers, and an independent AI judge through a shared model gateway. Verified rounds 1, 3, 4, 5, and the hardened `hard` round 6 are recorded (round 2 was a failed setter attempt kept as iteration evidence); sanitized excerpts live in [docs/evidence/](docs/evidence/README.md). In round 5, both solvers finished in 3–4 steps and the judge found strong structural hints in the puzzle text. Round 6 replaces that with six hidden layers from a ten-operation parameterized menu, zero hints, strict anti-fingerprint validation, and a host-side reference solver; both solvers still succeeded, but at roughly 4× the token cost and 1.5–4× the wall time, and the judge still cautions that two same-family models cannot establish human-level `hard` difficulty. A staged deployment entry point now covers preflight, host setup, asset verification, VM creation, and console startup — **not** unattended round orchestration. Real VM rounds require Windows 11 Pro, Hyper-V, administrator rights, a reboot, and separately obtained third-party images/models. Code is MIT-licensed; no flags, tokens, API keys, VM disks, images, or models are included. See [docs/github-oneclick-deployment.md](docs/github-oneclick-deployment.md) for feasibility and remaining gaps.
>
> **发布状态（2027-01-01）**：仓库已公开于 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)（`main`，**Public**），首个公开版本为 [v0.1.0](https://github.com/666laonainaiguoma/ctf-arena/releases/tag/v0.1.0)（仅源码、脚本与文档；不分发 VHDX、镜像、模型或密钥）。CI 已在 Windows + Python 3.12/3.13 上通过（代码 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)：七套 179 项测试 + 部署烟雾；公开发布提交的 CI 记录见 Actions）。`artifacts/`、`.venv/` 保持未跟踪，公开证据只包含 [docs/evidence/](docs/evidence/README.md) 的脱敏摘录；漏洞报告见 [SECURITY.md](SECURITY.md)，变更见 [CHANGELOG.md](CHANGELOG.md)。

**已验证状态（截至 2027-01-01）**：Hyper-V 实验室已实际运行并完成 round1、round3、round4、round5、round6；round2 是失败的 AI 设局尝试，保留作复盘证据。round5 是首次真实模型 `hard` 回合（被 Judge 认为实际偏易）；round6 是反指纹加固后的首个 `hard` 回合。round1–5 的产物未改写。

- **round1（人工种子题，2026-12-31）**：2 个 Solver VM 各自在隔离网络中解出 `seed-header-gate`，各 100 分；隔离探测 9/9 通过。报告：[round1/report.md](docs/evidence/round1/report/report.md)。
- **round2（AI 设局首次尝试，失败，2026-12-31）**：`arena-setter` VM 用 `qwen3:8b` 写出了题目设计；Solver 端模型没有调用工具，回合作废。没有可公开的报告、裁判或隔离文件，原始日志仅本地保留；详见下文。
- **round3（AI 设局设计 + 2 Solver + 独立 Judge VM，2026-12-31）**：复用 round2 中 AI 设局者产出的设计（宿主重新校验），重新签发独立 flag；两个 Solver VM 均被 checker 接受，各 150 分；`arena-judge` VM 独立生成裁决报告。报告：[round3/report.md](docs/evidence/round3/report/report.md)。
- **round4（真实云端四角色 AI，2026-12-31）**：通过控制台为四个角色分别配置 DeepSeek API 并应用到新回合；AI 设局者全新出题，`solver-a`（`deepseek-flash`）与 `solver-b`（`deepseek-v4-pro`）各 150 分、首次提交即通过；独立 Judge VM 生成裁决；隔离探测各 9/9。设局者超出 token 预算（51374/40000）但已写出合法题目，作为异常记录。报告：[round4/report.md](docs/evidence/round4/report/report.md)。
- **round5（首次真实 `hard` 回合，2027-01-01，加固前基线）**：全新 AI 题《折痕中的旗标》（150 分；`hard`，5 层 `rot13 → base64 → reverse → base85 → url`，2 条提示，无辅助脚本；7 种候选操作菜单）。`solver-a`（`deepseek-flash`）3 步 / 8757 tokens / 47.637 秒，`solver-b`（`deepseek-v4-pro`）4 步 / 9871 tokens / 32.320 秒，均首次提交 accepted；Judge（1 步 / 4616 tokens）指出题面/提示仍泄露 `%` 十六进制、`=` 填充、长度 5 的倍数、ROT13 对称等结构指纹，**`hard` 实际难度明显低于名义等级**。报告：[round5/report.md](docs/evidence/round5/report/report.md)。
- **round6（反指纹加固后的首个 `hard` 回合，2027-01-01）**：全新 AI 题《钟楼胶片里的旧影》（150 分；6 层 `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，2 个隐藏参数化层，**0 条提示**，无 helper；10 种候选菜单）。`solver-a` 5 步 / 35,748 tokens / 69.177 秒，`solver-b` 7 步 / 61,360 tokens / 133.027 秒，均首次提交 accepted；solver-b 的 token 约为 round5 的 6.2 倍。独立 Judge（1 步 / 4,868 tokens）未发现运行异常，认为解题成本显著上升，但强调只有 2 个同族模型、仍属模板题，不能据此断言达到人类 CTF `hard` 水平。隔离各 9/9。报告：[round6/report.md](docs/evidence/round6/report/report.md)；裁判叙述：[round6/narrative.md](docs/evidence/round6/judge/narrative.md)。
- **收尾状态**：所有 7 台 `arena-*` VM 为 Off；Gateway、Control、Ollama 未监听；仅本地控制台运行于 <http://127.0.0.1:8765>（v0.2.0）。round6 四角色均使用外部 DeepSeek API。

## 本地控制台

运行 `python -m arena_console` 后打开 <http://127.0.0.1:8765>（默认只监听本机）。控制台提供：

- **总览 / 回合详情**：排行榜、提交审计、隔离验收、网关用量、AI 题目设计、裁判叙述和报告全文；
- **角色 AI 设置**：设局者、解题者 A、解题者 B、独立裁判各自独立填写接口类型、Base URL、模型、超时与 API Key；每个角色可单独“测试连接”，并可一次把四个角色的配置应用到已有回合的 `gateway/config.json`（自动备份旧配置；运行中的网关需重启才能生效）；
- **环境状态**：Hyper-V VM、虚拟交换机、宿主服务端口与就绪检查。

每个角色的配置保存到 `artifacts/console/api_profiles.json`，Key 分别保存到 gitignored 的 `artifacts/console/keys/<role>.txt`；应用时网关为每个角色生成独立上游（`console_setter` / `console_solver_a` / `console_solver_b` / `console_judge`），通过 `api_key_file` 读取对应 Key，并用上游级 `model_map` 把 VM 中预置的模型名映射成新模型，因此**换角色 AI 不需要重建 VM**，不同 Solver 也可以使用不同模型。Key 不会进入页面响应、网关 JSON 或日志。启动、机制与安全说明见 [arena_console/README.md](arena_console/README.md)。控制台仍只做只读运维视图和角色 AI 配置，不负责启停 VM / 服务；对已关闭回合应用配置不会改写历史报告。

> **安全警告**：控制台**没有登录鉴权**，默认只绑定 `127.0.0.1`。不要绑定 `0.0.0.0`、做端口转发、暴露到公网或在共享主机上开放；角色 API Key 以明文保存在 `artifacts/console/keys/`（已 gitignore），只应留在受信本机并按需轮换。

## 一键部署准备（分阶段编排 MVP）

**已经实现**一个可测试、可 dry-run、幂等的分阶段部署入口，覆盖“Windows 主机 → 资产 → 缺失 VM → 控制台”的准备工作；**仍不是零交互的安装器**。详细阶段/退出码/资产策略见 [deploy/README.md](deploy/README.md)。

```powershell
# 只读计划（默认阶段就是 Plan）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Plan -Json

# 只读预检（不写报告；去掉 -DryRun 才写 artifacts/deploy/preflight-*.json）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Preflight -DryRun -Json

# 只校验本机现有资产（不下载、不改文件）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline -Json

# 控制台幂等检测（已健康时只报告 alreadyRunning，不改动现有进程）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Console -Json
```

- **入口与阶段**：[Deploy-CTFArena.ps1](bootstrap/Deploy-CTFArena.ps1) 提供 `Plan / Preflight / Host / Assets / Vms / Console / All`；`Host` 复用 [Enable-Virtualization.ps1](bootstrap/Enable-Virtualization.ps1)（`-SkipWsl -NoDistro`）与 [Setup-LabHost.ps1](infra/Setup-LabHost.ps1)，`Vms` 只对指定 round **缺失**的 VM 调用 [New-ArenaVms.ps1](infra/New-ArenaVms.ps1)，不删除/重建，`Console` 检测 `/api/health` 并按需启动。`All` 按 `Preflight → Host → Assets → Vms → Console` 执行，在管理员/重启边界停下并给出下一步（退出码 `0/1/2`）。
- **资产**：[Get-CTFArenaAssets.ps1](scripts/Get-CTFArenaAssets.ps1) 下载/校验/解压/转换；固定 Ubuntu 24.04 cloud image `release-20261213`、`SHA256SUMS` 与 `qemu-img` 2.3.0 的 SHA-256，支持 NJU 镜像回退、`.part` 原子替换、`-VerifyOnly` / `-Offline` / `-Force` / `-SkipHashUpdate`。/ [deploy.config.json](deploy/deploy.config.json) 保存配置；镜像仍通过 [NOTICE](NOTICE) 声明不分发。
- **Readiness 语义修正**：[Check-Readiness.ps1](bootstrap/Check-Readiness.ps1) 现在以 Hyper-V 为硬条件、WSL 可选；默认在本机 exit 0（`labReady=true`、`fullyReady=false` 只是 WSL 警告），`-RequireWsl` 恢复旧语义并 exit 2。
- **已本地验证**：`Plan` exit 0（5 阶段 / 10 命令 / 8 前置条件）；`Preflight -DryRun` exit 0（19 项检查、0 blocker）；`Host -DryRun` 报告 `alreadyConfigured`；资产 `-VerifyOnly -Offline` 校验现有镜像/工具/ VHDX 通过；`Console` 检测到现有控制台并 `alreadyRunning`；小 qcow2 沙箱跑通下载→校验→解压→`resize`→VHDX、`-Force` 与坏 pin 拒绝路径；`deploy/tests` 27 项通过，并已接入 CI（Plan + Preflight dry-run 烟雾）。
- **仍需人工 / 尚未实测**：真实管理员路径启用 Hyper-V 并重启、干净 Windows 机器首次部署、580 MB 镜像真实冷下载、通过 Deploy 实际新建 VM、管理员组变更/重启后的网络、模型/API Key 配置，以及 **Gateway/Control/Ollama 与回合编排**（`All` 不启动它们，也不替操作员创建/运行回合）。不要把它当作“双击即完成”。
- **CI 与边界**：部署测试与烟雾已写入 [.github/workflows/ci.yml](.github/workflows/ci.yml)，并已随 [commit 01c7e9f](https://github.com/666laonainaiguoma/ctf-arena/commit/01c7e9f) 推送后通过 [CI run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13）；当前主机非管理员，真实 Host 路径未触发。安全默认：不自动提权、不自动重启（除非显式 `-AllowReboot`）、不杀现有控制台、不删除/重建 VM、不读取私钥或 API Key。

## 实际验证结果

| 项目 | 结果 |
|---|---|
| 赛务控制面 | 23 项 unittest 通过 |
| 模型网关 | 19 项 unittest 通过（含 `model_map` 角色/模型映射） |
| Agent 运行时 | 35 项 unittest 通过（stdlib-only） |
| 种子靶题 | 10 项 unittest 通过 |
| 基础设施生成器 | **61 项** unittest 通过（含 10 操作往返、参数化/恒等层/反指纹、prompt、参考求解器与 benchmark） |
| 本地控制台 | 4 项 unittest 通过（角色 Key 隔离、按角色应用、API 测试与备份） |
| 部署准备 | **27 项**契约/配置/资产/Plan/Preflight/readiness 测试通过 |
| 离线测试合计 | **179 项通过**（七套；本轮使用 `.venv` 独立复跑） |
| 出题难度分级 | `easy` / `standard` / `hard`；`hard` 为默认：10 候选、恰好 6 层、至少 1 个隐藏参数、零提示、无 helper、严格反指纹与恒等层拒绝；**round5 首次真实验证可解但偏易；round6 成本显著上升但尚未被 Judge 认定为人类 hard** |
| 按角色 AI 路由 | mock 端到端通过；round4、round5、round6 均用真实 DeepSeek API 完成“设局者 → 2 Solver → Judge”全链路；round6 setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro` |
| 本地模型 | Ollama `qwen3:8b`，工具调用与网关链路已实测（round1/round3） |
| 主机隔离 | Hyper-V `Arena-Services` + `Arena-Solver-1/2/3` 虚拟交换机；路由器 nftables forward 默认 drop，仅放行 Solver 到网关/提交端口并 SNAT |
| 隔离验收 | round1、round3、round4、round5、round6 各自两个 Solver 均 9/9 项（详情见各 round 的 `isolation/summary.json`） |
| 一键部署准备 | 分阶段编排、资产校验/转换、可选 WSL readiness、27 项测试与 CI 烟雾已实现；真实管理员/重启、冷下载与回合编排仍未验证/未自动化 |

## 历史回合

### round1：人工种子题，验证 VM 与网络

- 拓扑：`arena-router`（4 NIC）、`arena-solver-a/b`、`arena-target-a/b`，共 5 台 VM，每个 Solver 位于独立 `Arena-Solver-*` 私有交换机；Solver 的 agent 以非 root 的 `arena` 用户运行。
- 结果：`solver-a` 100 分（4 步、5838 tokens、约 125 秒），`solver-b` 100 分（4 步、5712 tokens、约 132 秒）；隔离探测各 9/9。
- 证据：[report.md](docs/evidence/round1/report/report.md)、[judge/narrative.md](docs/evidence/round1/judge/narrative.md)、[judge/facts.txt](docs/evidence/round1/judge/facts.txt)、[isolation/summary.json](docs/evidence/round1/isolation/summary.json)。

### round2：AI 设局首次尝试（失败，供复盘）

- `arena-setter` VM 运行 `qwen3:8b`，写出 `/home/arena/work/challenge.json`；第一次输出是 YAML 风格映射，宿主校验器据此改为同时接受 **JSON 或 YAML 映射**，仍严格校验字段、长度、允许的操作集合与编解码可逆性。
- 被接受的 AI 设计：「加密数据的多重编码」，150 分，变换顺序 `hex → base64 → rot13`，3 条提示。Solver 首次回答没有按约定调用工具（`solver-a` 直接给文字结论，`solver-b` 返回空 content/无 tool_calls），提交为 0；回合关闭作废，不计为成功。
- 原始证据仅在本地 `artifacts/rounds/round2/`（gitignored），未纳入公开证据镜像。

### round3：AI 设局设计 + 双 Solver + 独立裁判 VM

- 复用 round2 的 AI 设计，但为 round3 重新签发每队独立 flag、令牌与密文；为降低 8B 模型写解码脚本的不稳定，给每个 Solver 预置 `solve_encoding.py`（遍历变换顺序打印候选 flag），并强化工具调用系统提示。因此本轮验证的是角色/隔离/审计闭环，而非高难度自主解题。
- 结果：`solver-a` 150 分（2 次模型调用、2790 tokens、约 129 秒）；`solver-b` 150 分（3 次网关调用共 3917 tokens，含首次空回复失败尝试；约 278 秒）。运维事件：`solver-b` 首次模型返回空 content 且无 tool_calls；用新的 cloud-init instance-id 重启同一 VM 一次后成功，未更换 Solver/flag/题目。
- 独立裁判 `arena-judge` VM 读取宿主准备的确定性事实，经 judge 令牌调用网关，2 次调用/5056 tokens；隔离各 9/9。
- 证据：[report.md](docs/evidence/round3/report/report.md)、[judge/facts.txt](docs/evidence/round3/judge/facts.txt)、[judge/narrative.md](docs/evidence/round3/judge/narrative.md)、[isolation/summary.json](docs/evidence/round3/isolation/summary.json)。

### round4：四角色真实云端模型端到端（DeepSeek API）

- 通过控制台把角色配置应用到新建回合：设局者 / solver-a / 裁判 = `deepseek-flash`，solver-b = `deepseek-v4-pro`，全部走 `https://api.deepseek.com/v1`；VM 内仍请求 `qwen3:8b`，由网关 `model_map` 映射，Key 只在宿主 `artifacts/console/keys/`。
- 设局者全新设计《三层封蜡的 Base32 假面》（`base64 → base32 → rot13`，3 条提示，150 分）。它运行 6 步、51374 tokens，超过 40000 预算，状态 `token_budget_exhausted`；但在被截停前写出合法 `challenge.json`，宿主取回并校验后继续部署。**该预算超限是明确记录的历史异常，不是正常完成样本。**
- solver-a：2 步、2414 tokens、41.355 秒；solver-b：2 步、2809 tokens、46.120 秒，均首次提交 accepted、各 150 分，均使用种子内辅助脚本 `solve_encoding.py`。Judge（`deepseek-flash`，1 步/4151 tokens）指出设局者预算超限、题目偏易与云端边界。隔离各 9/9。
- 证据：[report.md](docs/evidence/round4/report/report.md)、[judge/facts.txt](docs/evidence/round4/judge/facts.txt)、[judge/narrative.md](docs/evidence/round4/judge/narrative.md)、[isolation/summary.json](docs/evidence/round4/isolation/summary.json)。四个角色的提示词、工具调用与输出均发送给外部 DeepSeek；题目仍是模板编码题 + 辅助脚本，仅 2 个 Solver。

### round5：首次真实 `hard` 回合（2027-01-01，加固前基线）

- 四角色配置同上；设局者 `arena-setter` 全新设计《折痕中的旗标》（150 分；实际 5 层 `rot13 → base64 → reverse → base85 → url`，2 条提示），运行 6 步、61446 tokens，`final_answer`，在 120000 tokens / 12 步 / 420 秒预算内；宿主按旧 hard 规则校验（层数、互异性、可逆性、题面/提示未出现实际使用操作名或别名）后部署。**round4 的 setter 预算超限在本轮未复现。**
- Solver 只看到 7 种候选菜单与“实际使用 4–5 个互不相同操作、顺序未知”，没有 helper；两者自行写 Python 枚举脚本。solver-a：3 步、8757 tokens、47.637 秒；solver-b：4 步、9871 tokens、32.320 秒；均首次 accepted、各 150 分、无重启。
- Judge（`deepseek-flash`，1 步/4616 tokens，2778 字符）接受结果，但指出：`hard` 实际难度明显低于名义等级；题面与提示以 `%`+两位 hex、`=` 填充、长度 5 的倍数、大小写、字母对称偏移等描述实质泄露了结构指纹；建议引入语义级防泄底和需要多轮假设-验证的题型。**这是 round6 难度升级的直接动机。**
- 隔离各 9/9；7 台 VM 收尾时 Off，Gateway/Control 停止。证据：[report.md](docs/evidence/round5/report/report.md)、[judge/facts.txt](docs/evidence/round5/judge/facts.txt)、[judge/narrative.md](docs/evidence/round5/judge/narrative.md)、[isolation/summary.json](docs/evidence/round5/isolation/summary.json)。

### round6：加固后首个真实 `hard` 回合（2027-01-01）

- **题目与规则**：全新 AI 题《钟楼胶片里的旧影》，150 分；6 层 `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，其中 caesar shift 与 railfence 栏数对 Solver 隐藏；零提示、无 helper、集合/顺序/参数全部隐藏。题面只有纯氛围故事（“钟楼阁楼里的旧胶片与铁皮盒……请把藏在这里的那件东西找回来并提交。”），不含操作名/别名、结构指纹词、层数/顺序描述或参数线索；宿主校验器验证了 6 个互异操作、2 个参数化层、每层非恒等、逐 Solver 编解码可逆，以及反指纹规则。
- **设局**：`arena-setter`（`deepseek-flash`）运行 8 步 / **74,787 tokens**（prompt 64,963 / completion 9,824），耗时 39.169 秒，预算 14 步 / 160,000 tokens / 600 秒，未超；`agent_result.status=final_answer`。宿主用新 hard 校验器接受后部署；本轮是全新 AI 设计，未复用 round5 题面或变换。
- **Solver**：
  - `solver-a`（`deepseek-flash`）：5 步 / **35,748 tokens**，agent elapsed 28.495 秒，自 round 开始至提交 **69.177 秒**；首次提交 accepted（150 分，04:26:38.614Z）。自行编写探查/搜索脚本，未使用 helper，无重试/重启/60s 超时。
  - `solver-b`（`deepseek-v4-pro`）：7 步 / **61,360 tokens**，agent elapsed 90.152 秒，自 round 开始至提交 **133.027 秒**；首次提交 accepted（150 分，04:27:42.464Z）。自行编写分层分析与 BFS 搜索脚本，无 helper/重试/重启/60s 超时。
  - 对比 round5：token 合计 18,628 → 97,108（约 5.2 倍；solver-a 4.1 倍、solver-b 6.2 倍），用时为 1.45× 与 4.12×，步数为 +2 / +3。两者仍为 DeepSeek 同族模型且只有 2 个 Solver，不能据此宣称人类 CTF hard 或统计显著。
- **Judge**：独立 `arena-judge` VM（`deepseek-flash`）**1 步 / 4,868 tokens / 3,493 字符**，elapsed 9.669 秒。未发现运行异常、超时、重试、预算超限或否决；认为相较 round5 解题成本显著上升（“可以说明 hard 规则的有效性”），但明确样本仅 2 个同族模型、题目仍是模板编码谜题，**不能据此断言已达到人类 CTF hard**。建议：增加“去掉故事、只保留候选菜单”的对照实验；扩大到 3–4 个异构模型族；把候选唯一性/无 fallback 纳入 gate；输出静态反指纹量化报告；solver/validator 共享操作常量；报告预算利用率。Judge 是 LLM 叙述，不是人工复核。
- **参考求解器**：宿主侧 `infra/hard_solver.py` 对两份真实密文分别约 28ms / 27ms 解出唯一候选（各 904 节点、3355 次尝试），无歧义、无 fallback；该 hard 规则 naive 正序参数空间为 **2,943,360**。对 1010 个 host-valid 6 层设计（seed 20270101）全部可解，中位 16.9ms、最坏 65.5ms。它证明“可解且朴素全排列成本高”，不证明“对人类足够难”。
- **隔离**：两个 Solver 均 `all_expected=true`（9/9）：本队靶机:8000、gateway:8080、control:8081、`gateway.arena` 可达；另一队靶机、另一队 Solver SSH、宿主 Ollama:11434、宿主 Windows SSH:22、公网 1.1.1.1:443 不可达。探测时操作员经 arena-router 建立宿主本机临时 SSH 端口转发进入私有网段执行只读探测；未修改 VM 网络/nftables/路由，探测后关闭转发。Judge 提醒这类人工例外通道应保留独立审计记录。
- **证据与限制**：公开证据：[report.md](docs/evidence/round6/report/report.md)、[judge/facts.txt](docs/evidence/round6/judge/facts.txt)、[judge/narrative.md](docs/evidence/round6/judge/narrative.md)、[isolation/summary.json](docs/evidence/round6/isolation/summary.json)。`facts.txt` 在 judge 运行前生成，因此仍写“judge 尚未运行”；裁判实际用量为 1 步 / 4,868 tokens，已记录于 Gateway 审计/控制台 `gateway_usage`，但报告模板尚未单列 judge 用量字段。四角色提示词、工具调用与输出均发送给 DeepSeek；题目仍是模板编码谜题；`arena-target-a/b` 与 `arena-router` 沿用 round1 基础设施，未复用题目内容；未做侧信道/虚拟化逃逸评估。

## AI 出题难度分级（round6 起的新规则）

`prepare_ai_round.py init` 支持 `--difficulty {easy,standard,hard}`，**默认 `hard`**；难度写入回合目录 `difficulty.txt`，`deploy` 读取并可用 `--difficulty` 做一致性校验，元数据、manifest 与 VM seed 同步使用解析后的预算。

| 档位 | 层数 | 操作集合 | 求解脚本 | 提示 | 设局者默认预算（steps / tokens / wall） |
|---|---:|---|---|---|---|
| `easy` | 2–3 | 告诉 Solver 实际用了哪些 | 预置 `solve_encoding.py` | 0–3 条 | 8 / 40,000 / 240s |
| `standard` | 3–4 | 告诉 Solver 实际用了哪些 | 不预置，自行写脚本 | 0–3 条 | 10 / 80,000 / 300s |
| `hard`（默认） | **恰好 6** | **不告诉**（10 种候选；集合/顺序/参数全隐藏） | 不预置，自行写搜索 | **0 条** | 14 / 160,000 / 600s |

- **Solver 默认预算**（可用 `--solver-steps` / `--solver-tokens` / `--solver-wall-seconds` / `--solver-command-timeout` 覆写）：`easy` 8 步 / 60,000 / 300 秒 / 30 秒；`standard` 10 / 100,000 / 600 秒 / 45 秒；`hard` 12 / 160,000 / 900 秒 / 60 秒。预算同步到控制面团队、Gateway 团队预算、`round_secrets`、manifests 与 VM seed；`command_timeout` 只体现在 VM 的 `ARENA_COMMAND_TIMEOUT`（control/gateway 本身没有该字段）。
- **easy/standard 操作菜单**（7 种）：`base64`、`base32`、`hex`、`rot13`、`reverse`、`base85`、`url`。
- **hard 操作菜单**（10 种）：easy/standard 的 7 种（含 `url`）全部保留，另加 `base64url`（Python urlsafe Base64，保留 `=` 填充）、`caesar:<shift>` 与 `railfence:<rails>`。`hard` 恰好 6 个互异操作、至少 1 个参数化操作；`caesar` shift 1–25 且 ≠13，`railfence` rails 2–5，`rot13` 与 `caesar` 不同时出现；参数与顺序均隐藏。候选菜单不含 `rot47`/`atbash` 等其它操作。
- **非恒等层**：六层中每一层都必须实际改变当前字符串；`hex → url` 是已知恒等对（在解析期直接拒绝），其它组合在解析期按样例 flag、在 `deploy` 时按每个 Solver 的实际 flag 逐层检查，任何恒等层都会报出 solver、层号与操作。该规则同样适用于 easy/standard。
- **反指纹校验**（hard）：`title` / `description` / `hints` 中拒绝全部 10 种操作名及常见别名（含未使用的“诱饵”操作名）、结构指纹词/符号（`=`、`%`、等号、百分号、填充/padding、长度、位数、倍数、字符集、字母表、大小写、大写、小写、对称、偏移、移位、位移、循环、镜像、回文、分组、每组、换位、替换、十六进制等）、层数/顺序模式（数字+层、第X层、最内/最外层、依次/顺序/先后/次序、先…再…、第X步等）、参数线索（shift/offset/rails/rows、参数语法等）以及字面 `FLAG{32hex}`；错误信息给出字段与命中词。校验仍属**词法/模式级**，不能证明任何语义暗示都被杜绝——round6 的题面由 Judge 人工式复核为纯氛围故事。
- **提示与 Solver 引导**：hard `hints` 必须为 `[]`；Solver prompt 只列 10 种候选定义与参数范围、恰好 6 层、隐藏集合/顺序/参数、`rot13` 与 `caesar` 不同时出现、无 hint/helper，并说明“候选可能不止一个，如果被拒绝继续搜索并尝试其它候选”。prompt 不出现实际 transforms、参数或 flag。
- **参考求解器**：`infra/hard_solver.py` 是宿主侧工具（不进入 VM，也不随 Solver 运行），默认枚举并去重全部候选、标记 `ambiguous`，可 `--first-only` 快速首解；`--benchmark N` 可重跑随机/边界基准。默认 `collect_all` 的 1010 个 host-valid 设计基准（seed 20270101）全部可解，0 failed / 0 fallback；原始 500 随机设计里 64 个（12.8%）被恒等层规则剔除。它证明可解性，不是人类难度校准。
- **round6 结论口径**：工程上修复了 round5 指出的指纹泄露，并把隐藏空间从 7 选 4–5（合计 3,360 个顺序）扩展到 10 选 6 + 2 类隐藏参数（naive 2,943,360 个参数序列），还移除了提示与 helper；实测两 Solver 的步数/token/用时显著上升，均仍首次解出。Judge **没有**宣布“已达到正常偏难”，只认可成本上升并指出样本/题型限制。因此准确说法是：**“hard 可解、成本显著提高，反指纹已工程化；是否达到人类 CTF hard 仍未被严格证明。”** `easy`/`standard` 仍只有离线测试，未有真实模型回合。

## 主机与网络事实

- Windows 11 专业版，内部版本 26300；32 GB RAM、16 逻辑处理器、RTX 5060 8 GB。
- Hyper-V 功能已启用并重启；当前用户在 `Hyper-V Administrators`；`vmms` 可用。
- WSL 功能已启用，但 WSL 运行时/发行版因安装超时未完成；**实验运行不依赖 WSL**。`infra/wsl_prepare_image.sh` 保留但未使用。`bootstrap/Check-Readiness.ps1` 现以 Hyper-V 为硬条件、WSL 可选。
- 镜像路线：尝试过官方 Azure VHD，因 cloud-init 只启用 Azure 数据源、忽略 NoCloud `cidata` 而弃用；最终使用通用 Ubuntu 24.04 cloud qcow2（`release-20261213`，SHA-256 `ce8aacfc…`），用便携 `qemu-img 2.3.0` 转成动态 VHDX（虚拟 8 GiB），基础镜像在本地 `artifacts/images/ubuntu-24.04-arena-base.vhdx`（约 2.0 GB，不随仓库分发）。
- 网络：`Arena-Services` 172.31.10.0/24（宿主 .1、路由器 .254、Setter .20、Judge .30）；`Arena-Solver-1/2/3` 分别为 172.31.21/22/23.0/24（路由器 .254、靶机 .10、Solver .20）。Solver 只允许主动访问宿主 `172.31.10.1` 的 TCP 8080/8081；路由器 forward 默认 drop，其他出站丢弃；宿主防火墙只允许 `172.31.10.0/24` 访问这些端口。
- 模型出口：宿主 Ollama 监听 `127.0.0.1:11434`，模型库路径由 `OLLAMA_MODELS` 指定；网关绑定 `172.31.10.1:8080`，控制面提交 API 绑定 `172.31.10.1:8081`。Solver 不持有真实模型 Key。round4、round5、round6 使用外部 DeepSeek API，未使用本地 Ollama；round1、round3 使用本地 `qwen3:8b`。
- 操作员 SSH 私钥、VM 磁盘、seed ISO、flag/token 与角色 Key 都只在 gitignored 的 `artifacts/` 下，不能外传或提交。round6 隔离探测使用了经 `arena-router` 的宿主本机临时 SSH 端口转发（仅探测期间，结束后关闭；未改网络规则）；详见 [docs/runbook.md](docs/runbook.md)。

## 主要目录

```text
ctf-arena/
  .github/         CI（windows-latest：七套离线测试、deploy 烟雾、compileall、JS 语法、PowerShell parser、release_check）
  bootstrap/       Enable-Virtualization、Check-Readiness、Deploy-CTFArena（统一分阶段入口）
  deploy/          deploy.config.json、部署 README 与 27 项部署契约测试
  docs/            架构、赛制、威胁模型、运行手册、发布/部署评估；docs/evidence/ 为公开证据摘录
  control/         控制面：回合、flag、提交、计分、报告
  gateway/         模型出口：鉴权、预算、日志、Ollama/云端透传
  arena_console/   本地 Web 控制台（FastAPI 后端 + 原生前端）
  agent_runtime/   VM 内的 stdlib-only LLM 工具循环
  challenges/      种子 Web 靶题 seed-header-gate
  infra/           网段规划、cloud-init、seed ISO、round 生成、VM 脚本、隔离检查、hard_solver.py
  scripts/         local_demo.py、release_check.py、Get-CTFArenaAssets.ps1
  requirements*.txt / LICENSE / NOTICE
  artifacts/       运行时产物（gitignored，不入库）：round1–6 完整证据、VM 磁盘、镜像、密钥与日志
```

## 安装与快速开始

### 环境要求

- **离线测试 / 本地服务**：Python 3.11+（本机验证 3.14.8；CI 使用 3.12 与 3.13）、Node.js（仅用于 `node --check`）、git。
- **真实 Hyper-V 回合**：Windows 11 Pro / Enterprise / Education、Hyper-V、管理员权限；Ubuntu 24.04 cloud 镜像、`qemu-img`、Ollama 或外部 OpenAI 兼容 API 均需自行准备，**不随仓库分发**。完整步骤见 [docs/runbook.md](docs/runbook.md)；部署准备见 [deploy/README.md](deploy/README.md)。

### 安装依赖

```powershell
git clone <repo-url> ctf-arena
cd ctf-arena
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

- `requirements.txt`：运行控制面、模型网关、本地控制台所需的依赖（`fastapi`、`uvicorn`、`httpx`、`pydantic`、`PyYAML`）。
- `requirements-dev.txt`：包含运行时依赖，并加入 `pycdlib`（生成 seed ISO 与运行 infra 测试所需）。测试使用标准库 `unittest`，无需 pytest。
- `infra/requirements.txt` 保留给实验室 `.venv` 的历史用法（`pycdlib` + `PyYAML`）。

### 启动本地控制台

```powershell
.\.venv\Scripts\python.exe -m arena_console
```

打开 <http://127.0.0.1:8765>（默认只监听本机）。**控制台无登录鉴权**，角色 API Key 明文保存在 gitignored 的 `artifacts/console/keys/<role>.txt`；不要绑定 `0.0.0.0`、不要端口转发或暴露公网。详见 [arena_console/README.md](arena_console/README.md)。

### 离线测试与发布检查

七套离线测试无需 Hyper-V、网络或真实模型：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s control/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s gateway/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s agent_runtime/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s challenges/seed-header-gate/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s infra/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s arena_console/tests -v
.\.venv\Scripts\python.exe -m unittest discover -s deploy/tests -v
```

预期：control 23、gateway 19、agent_runtime 35、seed 10、infra 61、arena_console 4、deploy 27，合计 **179 项**通过。`deploy/tests` 约需 35–45 秒（包含只读资产哈希与 Windows PowerShell 行为检查）；非 Windows 环境会跳过动态检查。infra 使用 `pycdlib`，若全局 Python 未安装该依赖，请使用项目 `.venv` 或 `requirements-dev.txt`。

发布检查（stdlib-only；读取 `git ls-files` 的已跟踪/已暂存内容）：

```powershell
git add -A
.\.venv\Scripts\python.exe scripts\release_check.py
```

它检查：`artifacts/`、`.venv/`、缓存、密钥、数据库、镜像/ISO、日志等未被跟踪；`.gitignore` 仍覆盖运行目录且不忽略源码；已跟踪内容中没有真实 flag、API Key、私钥、Bearer 令牌、`token_sha256` 摘要、从本地 `artifacts/` 复制的真实密钥值或本机绝对路径；所有 Markdown 相对链接都指向已跟踪文件；`docs/evidence/round*/` 中不含敏感值。脚本不会打印密钥值；在 CI 中因 `artifacts/` 不存在会跳过“本地密钥交叉比对”。

CI 工作流见 [.github/workflows/ci.yml](.github/workflows/ci.yml)：在 `windows-latest` 上用 Python 3.12 与 3.13 安装依赖、运行七套测试（round6/部署准备后总 179 项）、`compileall`、`node --check arena_console/static/app.js`、PowerShell parser check（`bootstrap`、`infra`、`scripts`、`deploy`）、Plan / Preflight dry-run 烟雾和 `scripts/release_check.py`。round5 快照的 CI 曾通过（[run 53082480487](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53082480487)，两个 Python 版本均 success）；**本轮更新后的工作流已随 `01c7e9f` 推送并通过：[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)，两个 Python 版本均 success；文档收尾提交 `3d0c263` 也通过 [run 53095964523](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095964523)**。首次新 CI run（`ff47e2e`）因部署烟雾步骤在非实验 runner 上继承了 Preflight 的预期 exit 2 而失败；`01c7e9f` 在烟雾脚本末尾显式 `exit 0` 后重跑通过。

## 复跑与排查

以下示例使用本机 `artifacts/` 中已有的回合产物（**公开仓库不含 `artifacts/`**，需先在本机生成回合产物；示例用已安装 `requirements-dev.txt` 的环境）。详细步骤、隔离探测与限制见 [docs/runbook.md](docs/runbook.md)。

```powershell
# 1) 启动 Ollama（仅本地模型回合需要；round4–6 使用外部 DeepSeek API）
$env:OLLAMA_MODELS='<your-ollama-models-dir>'
$env:OLLAMA_HOST='127.0.0.1:11434'
ollama serve

# 2) 启动某轮的模型网关（示例：round6）
python -m gateway --config artifacts\rounds\round6\gateway\config.json

# 3) 启动该轮控制面 API（round6 的 host_admin_token 是本轮新生成的）
$env:CTFARENA_ADMIN_TOKEN=(Get-Content artifacts\rounds\round6\secrets\host_admin_token.txt -Raw).Trim()
python -m control --db artifacts\rounds\round6\control\arena.sqlite3 serve --host 172.31.10.1 --port 8081

# 4) 根据 manifest 创建缺失 VM（已存在同名 VM 会跳过）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\New-ArenaVms.ps1 -ManifestPath artifacts\rounds\round6\manifest.solvers.json

# 5) 离线复验 hard 密文/参考求解器（密文来自本地 challenge_design.json；注意含敏感题目信息）
#    示例仅示意，先从 artifacts/rounds/round6/challenge_design.json 提取 artifacts.solver-a 到文件
python infra\hard_solver.py --ciphertext-file <ciphertext.txt> --json
```

完整 round 顺序：`prepare_ai_round.py init` → 设局者交付并取回 `challenge.json` → `deploy` 校验/生成 Solver seed → 创建并启动 VM → 启动网关/控制面 → `start-round` → 启动 Solver → 隔离探测（round6 使用经 router 的 SSH 本地端口转发）→ `close-round` → 写 `judge/facts.txt` → `prepare_ai_round.py judge` → 启动 Judge VM → 取回叙述并写入控制面 → 生成报告。`artifacts/rounds/round6/` 是加固后 hard 回合的完整本地证据；`round5/` 是加固前基线；`round1–4` 保持原样。

## 已验证 vs 尚未覆盖

已验证：

- Hyper-V + 私有/内部虚拟交换机 + 路由器 nftables 的真实 VM 隔离；每队独立 flag、令牌、密文与检查；
- AI 设局者产出的设计被宿主校验并部署（round3–6）；两个 AI Solver 在各自 VM 内完成并提交；独立 AI 裁判 VM 在 Services 网络内生成叙述（round3–6）；
- round4–6 四角色真实 DeepSeek API 端到端；round6 新 hard 规则的 10 操作/6 层/参数/零提示/反指纹/恒等层校验被真实设局与部署流程覆盖；
- round6 两 Solver 首次提交 accepted、隔离各 9/9；参考求解器对 1010 个有效设计与两份真实密文证明可解；Judge 复核成本显著上升；
- 分阶段部署入口、资产校验、控制台幂等、Check-Readiness 语义修正与 27 项部署测试（本地验证 + CI 烟雾）；
- 报告与公开证据摘录不泄露 flag、token、API Key 或个人路径（由 `scripts/release_check.py` 扫描）。

尚未覆盖 / 限制：

- **难度未被严格证明**：round6 增大了隐藏搜索空间、去掉了提示/helper、工程化反指纹，Judge 也认可成本上升；但它明确表示仅 2 个同族 DeepSeek Solver、仍属模板编码谜题，不能断言达到人类 CTF `hard`。参考求解器极快（毫秒级）只证明可解，不是难度校准。easy/standard 仍仅离线测试。
- **题目类型**：仍是模板化多层编码谜题，没有真实 Web/Pwn/二进制漏洞题型；题面故事不参与解题，难度主要来自未知集合/顺序/参数与搜索工程。
- **设局与预算**：round4 的 40k 预算超限是历史异常（51374/40000）；round5（61446/120000）与 round6（74787/160000）均在预算内、`final_answer`。但单次响应内 token 超限仍不是硬截断，预算约束不是绝对保证；round3 曾有 solver-b 空回复后重启一次，round4–6 无重启或重试。
- **样本**：始终只有 2 个 Solver，round4–6 均为 DeepSeek 同族模型；不具统计显著性，不能估计跨模型可解率或校准难度。Judge 一致为 LLM 叙述，非人工复核；round6 的 Judge 也未替代人工难度审定。
- **数据与隔离边界**：round4–6 的所有角色提示词、工具调用、输出与题目内容均发送给外部 DeepSeek（数据出境）；供应商留存/跨境合规未评估。9/9 仅覆盖网络可达性探针；未做虚拟化逃逸、侧信道、资源滥用、跨回合记忆或 nftables 形式化验证。round6 的 SSH 临时端口转发是人工、临时、可追溯的例外通道，需在运维记录中保留。
- **部署仍未完全一键**：管理员+重启不可绕过；真实 Host 启用/重启路径、干净机器冷启动、580 MB 冷下载、用 Deploy 实际创建 VM、以及 Gateway/Control/Ollama/回合编排均未由部署脚本自动化或未在真实路径验证；新 CI 已跑通（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）。控制台无登录鉴权、Key 明文保存在本机；仓库已公开并发布 v0.1.0 Release（仅源码与文档）。
- **本地环境**：WSL 运行时未安装且不必要；`wsl_prepare_image.sh` 未使用；实验依赖本机已转换的 Ubuntu 基础镜像与可选资产缓存。

## 许可、第三方与安全边界

- **许可**：本项目代码使用 MIT License（见 [LICENSE](LICENSE)），Copyright (c) 2027 CTF Arena contributors。
- **安全报告**：见 [SECURITY.md](SECURITY.md)；请使用本仓库 Security 标签页的私密漏洞报告渠道，不要在公开 issue 中贴真实 Key、live flag、私钥或可直接利用的细节。
- **第三方**：Ubuntu cloud 镜像、QEMU/`qemu-img`、Ollama 与模型权重、DeepSeek API（及其他 OpenAI 兼容供应商）、Windows/Hyper-V 均**不随本仓库分发**，各有各的许可与条款；详见 [NOTICE](NOTICE)。仓库不含任何 VHDX、ISO、模型、下载的 `qemu-img`、真实 flag、令牌、API Key、浏览器截图或 `artifacts/` 内容。
- **安全警告**：本项目会在隔离 VM 中运行 AI 生成的任意 shell 命令。`bash` 工具不是沙箱，隔离边界是 Hyper-V + 虚拟网络；不要在宿主机或不受信网络直接运行 Agent。本地控制台无登录鉴权，不得暴露到公网或端口转发；角色 API Key 明文保存在 gitignored 的 `artifacts/console/keys/`，只应留在受信本机并按需轮换。最新威胁模型见 [docs/threat-model.md](docs/threat-model.md)。
- **结果边界**：AI 裁判不是人工复核或法律裁决；题目是模板化编码谜题，不代表真实 CTF 难度；是否达到“正常偏难”仍应以多模型实验与人工复核为准。具体局限见上文。

## 证据与文档

- 公开证据摘录：[docs/evidence/README.md](docs/evidence/README.md)（round1/3/4/5/6 的 `report.md`、`judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json`）。完整 `artifacts/` 仅本地，已被 gitignore。
- 安全政策与变更记录：[SECURITY.md](SECURITY.md)、[CHANGELOG.md](CHANGELOG.md)。
- 设计与操作文档：[architecture.md](docs/architecture.md)、[game-rules.md](docs/game-rules.md)、[threat-model.md](docs/threat-model.md)、[runbook.md](docs/runbook.md)。
- 部署准备入口与边界：[deploy/README.md](deploy/README.md)；发布/部署评估、已完成项与剩余缺口：[github-oneclick-deployment.md](docs/github-oneclick-deployment.md)。
