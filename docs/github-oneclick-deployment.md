# GitHub 发布与“一键部署”可行性评估

> 初版评估：2026-12-31。2027-01-01 更新：round5（首次真实 `hard` 回合）已完成；仓库已完成发布准备（LICENSE、NOTICE、依赖文件、CI、加固的 `.gitignore`、脱敏证据、发布检查），**已推送至私有 GitHub 仓库 `666laonainaiguoma/ctf-arena`，GitHub Actions CI 首次运行在 Windows / Python 3.12 与 3.13 上通过**。仓库当前为 Private，**尚未发布 Release**；统一的一键部署编排尚未实现。本文档记录发布状态、已完成项、剩余缺口与后续步骤。

## 结论

| 目标 | 可行性 | 结论 |
|---|---|---|
| 把源码、文档、控制台和脚本放到 GitHub 公开仓库 | 高 | 准备已完成并推送到**私有**仓库 `666laonainaiguoma/ctf-arena`：MIT LICENSE、NOTICE、requirements、CI、`.gitignore`、脱敏证据与 `scripts/release_check.py` 已入库；CI 首次运行通过。公开前仍需确认仓库设置、密钥扫描与 Release 资产策略。 |
| Windows 11 上“分阶段一键部署” | 中高 | 可行，但需新增统一编排：管理员脚本启用 Hyper-V → 重启 → 下载/转换镜像 → 创建网络/VM → 启动控制台。升级/开发/测试工作量约 2–5 人日。 |
| 完全零交互、双击一次完成所有部署 | 低 | **不可行/不现实**。启用 Hyper-V 必须管理员权限并重启；首次下载、固件虚拟化和模型/Ollama 安装无法保证静默成功。 |
| macOS/Linux 一键部署同一套 Hyper-V 实验 | 不支持 | Hyper-V 仅 Windows 11 Pro（/Enterprise/Education）；需要另做 KVM/libvirt 后端。 |
| 直接在仓库中分发现成 VHDX、镜像和模型 | 不建议 | 体积、许可证和 GitHub 限制都不合适；应放在本地生成，或作为受限 Release 资产（仍需核对许可证）。 |
| 把控制台作为默认管理入口 | 高 | 已实现本地 Web 控制台（默认 `127.0.0.1:8765`），可作为一键部署的最后一步自动启动；但一键编排尚未实现。 |

**推荐路线**：先发布“可复现的源码 + 两阶段 PowerShell 引导 + 控制台”，把镜像/模型作为下载项；不要承诺“双击即完成”。

## 当前发布状态（2027-01-01）

**已完成：**

- 已推送到私有仓库 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)（`main`；提交历史见 `git log`，不在此内嵌易过期的哈希）；**未发布 Release，尚未公开**；
- MIT `LICENSE`（Copyright 2027 CTF Arena contributors）与第三方 `NOTICE`（Ubuntu cloud 镜像、qemu-img、Ollama 模型、DeepSeek API、Windows/Hyper-V 均不随仓库分发）；
- 根 `requirements.txt`（运行时）、`requirements-dev.txt`（含 `pycdlib`）与既有 `infra/requirements.txt`；CI 工作流在 `windows-latest` 上的 Python 3.12 与 3.13 安装依赖并运行六套离线测试（合计 117 项）、`compileall`、`node --check arena_console/static/app.js`、PowerShell parser check 与 `scripts/release_check.py`；**首次远端运行已通过**（[run 53082205931](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53082205931)，两个 Python 版本均 success）；
- `.gitignore` 已加固：`artifacts/`、`.venv/`、缓存、`*.pyc/pyo`、`.env*`、日志、SQLite（含 `-shm`/`-wal`）、VHDX/VHD/VMDK/ISO/qcow2、`keys/`、临时测试目录与 IDE/OS 杂物；源码目录未被忽略；残留的 `arena-iso-test-e0e2wycm` 已删除；
- README、`agent_runtime/README.md`、`docs/runbook.md`、`docs/architecture.md` 等处的本机绝对路径已改为相对路径或占位符；两处用户可见的帮助文案也不再写死本机模型目录；
- `docs/evidence/` 已镜像 round1、round3、round4、round5 的脱敏文件（`report.md`、`judge/narrative.md`、`judge/facts.txt`、`isolation/summary.json`）；完整 `artifacts/` 仍仅本地并保持 gitignored；round2 没有可镜像的报告/裁判/隔离文件；
- `scripts/release_check.py` 已执行：`git ls-files` 中无 `artifacts/`、`.venv/`、密钥、数据库、镜像/ISO/log；无真实 flag、API Key、私钥、Bearer 令牌、`token_sha256` 摘要、本机绝对路径；Markdown 相对链接均指向已跟踪文件；本地 `artifacts/` 真实密钥值未出现在任何被跟踪文件中；
- 本地等价的离线测试、`compileall`、`node --check` 与 PowerShell 5.1 parser check 已通过（详见 README）。

**仍未完成 / 仍缺：**

1. **统一的部署编排脚本**：没有单一 `deploy.ps1` 串起管理员前导、重启、镜像转换、创建 VM、启动网关/控制面、`start-round`、Judge seed、收尾与控制台启动；当前仍按 runbook 分步执行。
2. **Release 与仓库可见性**：已推送至私有仓库且 CI 首跑通过；尚未发布 Release、尚未公开。公开前需确认仓库设置没有误传的 artifacts、截图、Release 资产或密钥，并按需启用 secret scanning / private vulnerability reporting。
3. **控制台部署接入**：控制台仍需手动 `python -m arena_console`；一键脚本可将它作为最后一步启动并输出 URL。
4. **真正高难度的题型**：round5 是首次真实 `hard` 回合，但 Judge 明确指出题面/提示仍泄露结构指纹、实际难度明显低于名义等级；还没有真实 Web/Pwn/二进制题型，也没有语义级防泄底校验。
5. **模型/样本覆盖**：仅 2 个 Solver，且 round5 仍为 DeepSeek 同族模型；无法估计跨模型可解率或校准难度。
6. **镜像/工具下载自动化**：当前由 runbook 手工下载并按官方来源校验 Ubuntu 镜像与 `qemu-img`；没有自动下载/校验脚本，也没有把哈希写进仓库的下载清单。
7. **控制台访问控制与密钥保护**：控制台无登录鉴权，round4/round5 的角色 Key 明文保存在本机 `artifacts/console/keys/`；仅依赖本机用户目录权限与回环绑定，未实现 DPAPI/凭据管理器等强化。
8. **第三方再分发审查**：当前仓库不包含任何第三方二进制、镜像或模型；若未来要在 Release 中分发，必须先复核 QEMU（GPL）、Ubuntu、Ollama/模型许可与数据出境要求。

## 现在仓库成熟度盘点

已经具备：

- 核心组件全部在没有 VM 的情况下可测：控制面、网关、Agent 运行时、种子靶题、基础设施生成器、本地控制台；六组离线测试合计 **117** 项（control 23、gateway 19、agent_runtime 35、seed 10、infra 26、console 4）；
- 真实 Hyper-V 回合记录：round1（人工种子题）、round3（AI 设局设计 + 独立 Judge VM）、round4（全新 AI 设局 + 真实 DeepSeek API 按角色端到端）、round5（首次真实 `hard` 回合、无 helper、预算内设局）；round2 为失败尝试，保留复盘价值；公开脱敏摘录见 `docs/evidence/`；
- `Setup-LabHost.ps1`、`Enable-Virtualization.ps1`、`New-ArenaVms.ps1`、`prepare_round.py`、`prepare_ai_round.py` 等自动化片段；
- 本地 Web 控制台和按角色 LLM API 配置（设局者、Solver A/B、裁判各自独立 Base URL/模型/Key，支持连接测试、`model_map` 路由、Key 文件与网关配置应用/备份）；round4 与 round5 均通过真实 DeepSeek API 完成四角色 E2E；一键部署脚本仍需把这些配置步骤串起来；
- AI 出题难度分级：`prepare_ai_round.py --difficulty easy/standard/hard`（默认 hard）；7 种变换（新增 `base85`、`url`）；helper 仅 easy，standard/hard 无 helper；hard 隐藏实际使用操作集/顺序并拒绝题面/提示泄露实际操作名/别名；设局默认预算按难度 8/40000/240、10/80000/300、12/120000/420（steps/tokens/wall，CLI 可覆写并同步 control/gateway/VM）；新增 infra 10 项测试（infra 26、总计 117）；round5 已首次用真实模型验证 hard 可解，但实际难度仍低于名义等级。

**验证成熟度（截至 round5，2027-01-01）**：已具备真实的 Windows 11 + Hyper-V 多 VM 隔离回合记录（round1/round3/round4/round5），并完成两次**真实云端按角色端到端**（round4、round5）。round5：全新 AI 题《折痕中的旗标》（150 分；hard；5 层互异变换 `rot13 → base64 → reverse → base85 → url`，2 条提示，无 `solve_encoding.py`）；setter `deepseek-flash` 6 步 / 61446 tokens、`final_answer`、在 120000 tokens / 12 步 / 420 秒预算内（round4 的 setter 预算超限未复现）；solver-a（`deepseek-flash`）3 步 / 8757 tokens / 47.637 秒、solver-b（`deepseek-v4-pro`）4 步 / 9871 tokens / 32.320 秒，均首次提交 accepted、各 150 分、无重启；独立 Judge VM（`deepseek-flash`，1 步 / 4616 tokens，2778 字符）接受结果但指出题面/提示以 `%` 十六进制片段、`=` 填充、长度 5 的倍数、ROT13 对称等描述泄露层结构，**hard 的实际难度明显低于名义等级**；两机隔离各 9/9；四角色均实际调用外部 DeepSeek API，VM 内仍发 `qwen3:8b` 由 `model_map` 映射。round5 收尾时 7 台 `arena-*` VM 全部 Off，Gateway/Control 已停止（round5 未使用本地 Ollama），仅本地控制台运行于 `127.0.0.1:8765`；round1–4 未改动。

**局限（发布时必须保留）**：仅 2 个 Solver 且为 DeepSeek 同族模型，round5 不具统计显著性；题目仍是模板化编码谜题，hard 被 3–4 步解出，Judge 认为语义线索泄底且建议更强题型；Judge 是 LLM 叙述而非人工复核，未独立重放编码链；round4 的 setter 超预算（6 步 / 51374 tokens vs 40000，`token_budget_exhausted`）是已记录的历史异常，round5 未复现但单次响应内 token 超限仍非硬截断；所有角色提示词、工具调用与输出已发送至外部 DeepSeek API（云端数据已出境，供应商留存/合规未评估）；未做侧信道/虚拟化逃逸深度评估；控制台无登录鉴权、Key 明文仅本机。上述验证仍不等于“一键部署”已经实现或经过端到端验证。

## 一键部署应该拆成什么

推荐把“一个脚本”实现为幂等、可恢复的多阶段脚本，而不是一个巨大的不可中断脚本：

1. **前导阶段（管理员）** `Enable-Virtualization.ps1`
   - 检查 Windows 版本和 CPU 虚拟化；
   - 启用 Hyper-V 及需要的 Windows 功能（已验证可行）；
   - 把当前用户加入 `Hyper-V Administrators`（已验证可行，重启后生效）；
   - 写入 `.wslconfig`（即使最终不装 WSL，避免其他安装流程占用内存）；
   - 提示/安排重启。**必须人工确认重启**，这是无法一键绕过的硬步骤。
2. **重启后阶段（管理员或已有权限）** `Setup-LabHost.ps1` + 镜像准备
   - 创建 `Arena-Services` 与 `Arena-Solver-1/2/3` 交换机、宿主 `172.31.10.1/24`、防火墙规则（已验证）；
   - 下载通用 Ubuntu 24.04 cloud qcow2（约 570 MB）并校验 SHA-256；下载/调用 `qemu-img` 转换为 VHDX；用 Hyper-V 管理命令扩到 8 GiB（本次用便携 `qemu-img 2.3` 已验证成功）；
   - 安装 `requirements-dev.txt`（含 `pycdlib` / `PyYAML`，或复用全局依赖）；
   - **不要使用** Ubuntu Azure VHD：其 cloud-init 只启用 Azure 数据源，会忽略 NoCloud `cidata` seed（本次已实测失败）；
   - WSL 不是核心依赖；本次 Windows 功能已启用但 WSL 运行时安装超时，实验照常完成。一键脚本应把 WSL 保持可选，而不是前置阻塞。
3. **回合生成与 VM 创建**
   - 用 `prepare_round.py` / `prepare_ai_round.py` 生成控制面 DB、Gateway 配置、seed ISO、manifest（已验证）；
   - `New-ArenaVms.ps1` 创建 VM（已验证；已存在同名 VM 会跳过，需要为“重跑/升级”补 `-Recreate` 或版本化命名）；
   - 增加状态/清理策略：停止、快照、删除旧 VM/磁盘、清理上一轮 secrets。
4. **启动与收尾**
   - 启动 Ollama（需要用户已安装并拉取模型；或用控制台填写外部 API）；
   - 启动网关与控制面、`start-round`、VM 顺序启动、等待提交、隔离验收、关闭回合、Judge VM、报告；
   - 目前这步半自动（操作员按 runbook 分步执行）；要真正一键需要新增一个受控编排器（Python/PowerShell 均可），并给每个阶段做健康检查、超时与回滚。
5. **启动控制台** `python -m arena_console`
   - 输出 URL；操作员在页面中填写 API Base URL/Key/模型并测试连接。浏览器不是自动化依赖，不会阻断命令行部署。

## 主要风险与对策

| 风险 | 影响 | 建议 |
|---|---|---|
| 没有管理员权限或不能重启 | 部署无法继续 | 脚本显式停止并告知；不做提权绕过；文档写明前置条件 |
| BIOS 虚拟化关闭、Hyper-V 不可用 | VM 无法启动 | 前导阶段检测并明确报错；不要静默忽略 |
| 国内网络下载 580 MB 云镜像/`qemu-img` 慢 | 超时、体验差 | 支持镜像源列表、断点续传、SHA-256 校验；下载失败可重试并保留状态 |
| Ubuntu Azure 镜像误用 | cloud-init 完全忽略 NoCloud seed（实测） | 固定使用通用 cloud 镜像并校验；文档明确禁 Azure 版 |
| WSL/Store 安装不稳定 | 安装流程卡住 | WSL 设为可选；不把 WSL 作为隔离边界或必要依赖 |
| 本机无 Ollama/模型，或 8GB 显存不足 | Agent 无法调用或很慢 | 控制台支持外部 OpenAI 兼容 API；文档说明本机 `qwen3:8b` 的启动方式与耗时 |
| hard 难度被高估、题面语义泄底 | “hard” 结果被误读为强难度或 benchmark | README/报告中固定保留 Judge 结论（round5 仍低于名义等级）；后续加语义级校验与真实题型，再重新校准 |
| 第三方软件/镜像/模型许可 | GitHub 发布被投诉或不合规 | 仓库不放二进制大文件；下载脚本链接官方来源并校验哈希；项目用 MIT + NOTICE；分发任何 Release 资产前复核 QEMU/Ubuntu/Ollama 许可 |
| 本机路径、日志、密钥、截图混入仓库 | 隐私/凭据泄露 | `artifacts/`、`.venv/` 在 `.gitignore` 中；`scripts/release_check.py` 扫描已跟踪内容并交叉比对本地真实密钥；推送前再次人工审查；文档路径使用占位符 |
| 无鉴权的本地控制台被误暴露到公网 | API Key 与回合信息泄露 | 默认只绑 `127.0.0.1`；文档强烈警告；后续可加本地登录/一次性 token |
| 脚本不可重复或失败后污染环境 | 重跑困难 | 幂等检查、阶段状态文件、`-WhatIf`、失败保留日志、清理/重建命令 |
| 真实 Hyper-V 无法在 GitHub 托管 runner 验证 | CI 覆盖不足 | CI（windows-latest）只跑离线测试与语法/发布检查；真实 VM 测试用自托管 Windows runner 或人工验收清单 |

## 发布到 GitHub 前的清单

- [x] `LICENSE`（MIT）与 `NOTICE`：项目代码 MIT；Ubuntu cloud 镜像、QEMU/qemu-img、Ollama 模型、DeepSeek API、Windows/Hyper-V 等第三方组件/镜像/模型不随仓库分发，在 NOTICE/README 中单独说明；
- [x] `git init -b main` 后检查 `git status`/`git ls-files`：`artifacts/`、`.venv/`、`api_profiles.json`、`api_key*.txt`、`console/keys/`、SSH 私钥、VM 磁盘、ISO、日志均未跟踪；残留临时目录 `arena-iso-test-e0e2wycm` 已删除；
- [x] README/runbook/agent_runtime README/architecture 等中的本机绝对路径改为占位符或相对命令；`arena_console/README.md` 的 round4 链接改为公开证据镜像；用户可见帮助文案中的本机模型目录改为占位符（未改动业务逻辑）；
- [x] 对全部 Python 跑离线测试（117 项通过）；对 PowerShell 跑 Parser；对 JS 跑 `node --check`；对全部源码跑 `compileall`；
- [x] 添加 GitHub Actions 离线测试工作流 `.github/workflows/ci.yml`（windows-latest，Python 3.12/3.13，含六套测试、compileall、node --check、PowerShell parser、release_check）；
- [x] 发布前 secret scan：仓库为全新历史，运行 `scripts/release_check.py` 检查已跟踪内容（flag、API Key、私钥、Bearer、`token_sha256`、本地真实密钥交叉比对），并扫描 `docs/evidence/` 的复制文件；无密钥入库；
- [x] 保留 round 报告时先确认没有私有路径、token 或 flag：已镜像 round1/3/4/5 的脱敏 `report.md`、`judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json`；原始 `artifacts/`、截图、`challenge.json`、`challenge_design.json`、`report.json` 未入库；round2 无可镜像的脱敏报告；
- [ ] 下载脚本中的镜像/工具 URL 与 SHA-256 校验：当前仍由 runbook 手工下载/校验，尚无自动下载脚本或集中式校验清单；
- [ ] 给控制台增加可选的本地访问控制，或者确认只在本机使用：当前无登录鉴权，仅绑定 `127.0.0.1`；
- [x] 配置 GitHub 远程并推送：已推送到私有仓库 `666laonainaiguoma/ctf-arena`，GitHub Actions 首跑（Python 3.12/3.13）通过；
- [x] 推送后更新 README 与本文档中的发布状态并补充实际仓库 URL 与 CI 结果；
- [ ] 待统一一键部署脚本实现后，先在内部/私有仓库试运行，再考虑公开；**当前不声称已实现或已验证一键部署**。

## 推送记录与后续步骤

仓库已配置 `origin = https://github.com/666laonainaiguoma/ctf-arena.git` 并推送 `main`；首次 Actions 运行通过（上链接）。推送通过 GitHub 账号授权完成，凭据没有写入仓库 URL、配置文件或提交；本地 `artifacts/`、`.venv/`、真实 Key 与 VM 镜像均未入库。

后续更新与维护：

```powershell
# 在仓库根目录；确认 release_check 通过后提交并推送
python scripts/release_check.py
git add -A
git commit -m "Describe the change"
git push
```

1. 如需公开仓库：先检查 Repository settings 的可见性、分支保护、Actions 权限与 secret scanning / private vulnerability reporting，确认历史与当前 tree 无密钥、私有路径或不当证据。
2. Release 尚未创建；如要发布，先确认不得包含 `artifacts/`、截图、密钥、镜像或第三方二进制，并核对 NOTICE 与许可证。
3. 若发现任何密钥曾进入提交：立即轮换 DeepSeek Key、控制台角色 Key、round tokens/SSH key，并视情况重写历史；不要只做一次删除提交。
4. 推送后观察 Actions；若 `release_check` 或测试失败，修复后重新提交，不要用强推掩盖问题。

## 后续建议

1. 先做**二阶段一键脚本 MVP**（仅针对已验证的 Windows 11 Pro 单机、需管理员+重启）：安装 `requirements-dev.txt`、下载/校验/转换镜像、主机网络、启动控制台；
2. 再把回合生成、VM 生命周期、启动/收尾和 Judge 串进一个显式状态机；
3. 推送至私有仓库跑通 CI 后，优先补 hard 的语义级防泄底校验、真实 Web/Pwn/二进制题型与多模型/多 Solver 对照；之后再评估公开、Release 与更强的一键体验。

按目前完成的验证（round5 首次真实 hard 回合、但 hard 实际难度仍低、模板编码题、2 个同族 Solver、Judge 非人工、云端数据边界），**发布源码与控制台、提供半自动的一键部署脚本是现实的；把“完全无人值守的一键部署”作为卖点则不现实。** 本仓库已推送到私有 GitHub 并跑通 CI，但尚未公开、尚未发布 Release，也尚未实现统一的一键部署编排。
