# 架构设计

> 状态快照：2027-01-01（v0.8；round6 真实 hard 回合、hard 规则加固、统一部署准备 MVP 与 179 项离线测试）。本文描述**架构、信任边界与实际已验证状态**。赛务控制面、模型网关、Agent 运行时、种子靶题、Hyper-V 实验室基础设施、本地控制台与部署编排 MVP 已实现并通过离线测试（control 23、gateway 19、agent_runtime 35、seed-header-gate 10、infra 61、arena_console 4、deploy 27；合计 179）；Hyper-V 已启用，Windows 上已实际运行 round1、round3、round4、round5、round6 隔离演练（round2 失败留档），round1–5 未改动。部署准备已实现分阶段编排 MVP 并完成本地验证，但未在真实管理员/重启/冷下载/干净机器路径上验证，也已随本轮提交推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)；详见 §4.9、§8 与 [GitHub 发布与一键部署现状](github-oneclick-deployment.md)。
>
> **已验证的核心事实**：round1 使用人工种子题 `seed-header-gate`（2 Solver + 2 靶机 + 路由器），两 Solver 均 accepted 100 分，最终隔离探测各 9/9 通过；round3 复用 round2 中 AI 设局者（`arena-setter` VM，`qwen3:8b`）产出的设计，两 Solver 均 accepted 150 分，独立 `arena-judge` VM 生成裁判叙述，最终隔离探测各 9/9 通过。**失败与限制**：round2 AI 设局回合未完成（setter 重试失败、solver harness 失败）；round3 是模板化编码谜题 + 每 Solver 辅助脚本，设局设计沿用 round2，solver-b 经一次运维重启；裁判为非人工复核的 LLM 叙述；未做侧信道/虚拟化逃逸深度评估。WSL 功能虽已启用，但运行时/发行版最终未安装，实验室不依赖 WSL。更详细的结果与证据见 §8 和 `runbook.md`。
>
> **已验证回合（round4，真实云端端到端；当时难度分级尚未加入）**：四个角色经控制台真实配置为 DeepSeek API（`https://api.deepseek.com/v1`；setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`），VM 内 cloud-init 仍预置 `qwen3:8b`，由网关 `model_map` 映射到各自真实模型。全新 AI 设局题《三层封蜡的 Base32 假面》（transforms `["base64","base32","rot13"]`、3 条 hints、150 分）由 `arena-setter` VM 写出合法 `challenge.json`；但 setter 运行 6 步 / 51374 tokens，超出 40000 token 预算（状态 `token_budget_exhausted`，超出 11374，无正常 `final_answer`；宿主经 SSH 取回并校验后继续部署）——这是**已记录的异常**，不是正常成功路径。solver-a、solver-b 各 2 步、2414/2809 tokens，首次提交均 accepted（150 分，41.355s / 46.120s，无重试、无重启）；两台 Solver 隔离探测各 9/9。独立 `arena-judge` VM 运行 1 步 / 4151 tokens 生成裁判叙述（2727 字符；指出 setter 预算异常与题目难度偏低；**非人工复核**）。所有角色的提示词、工具调用与输出已实际发送给外部 DeepSeek API（云端数据已出境）。最终所有 7 台 lab VM 为 Off、Gateway/Control/Ollama 已停止，仅 `arena_console`（v0.2.0）监听 `127.0.0.1:8765`；round1–3 未改动。报告：`artifacts/rounds/round4/report/report.md`。限制：round4 在难度分级加入前运行，仍属旧 easy 风格模板编码题 + 辅助脚本（难度低）；仅 2 Solver、Judge 非人工、setter 预算超限历史未解决、无侧信道/虚拟化逃逸评估；工具调用仅在当前 harness 对 `qwen3:8b`、`deepseek-flash`、`deepseek-v4-pro` 验证，不构成广泛保证。详见 §4.7、§8。
>
> **round5 首次真实 hard 回合（历史里程碑，2027-01-01；当时 hard 规则为 4–5 层/7 候选）**：全新 AI 题《折痕中的旗标》（150 分；hard；5 层互异变换 `rot13 → base64 → reverse → base85 → url`；2 条提示），hard 规则下不提供 helper、实际操作集与顺序对 Solver 隐藏。四角色经控制台配置为外部 DeepSeek API（`https://api.deepseek.com/v1`；setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`）；VM 内仍发 `qwen3:8b`，由 `model_map` 映射，Key 仅在宿主 `api_key_file`。setter 6 步 / 61446 tokens（prompt 49534、completion 11912），`final_answer`，未超 12 步 / 120000 tokens / 420s 预算，宿主按 hard 规则校验通过；solver-b 4 步 / 9871 tokens / 32.320s、solver-a 3 步 / 8757 tokens / 47.637s，均首次提交 accepted（各 150 分，无重试/重启），并均自行编写枚举脚本。独立 Judge VM 运行 1 步 / 4616 tokens，生成 2778 字符叙述：接受本轮结果，但指出 hard 实际难度仍明显低于名义等级——题面/提示的 `%` 后接两位十六进制、`=` 填充、长度 5 的倍数、最内层字母对称偏移等结构指纹实质泄露层结构，建议语义/结构线索加固；同时指出 VM 内 `qwen3:8b` 标签与实际 DeepSeek 模型不一致可能妨碍审计；**非人工复核**。两 Solver 隔离各 9/9；Gateway 审计 setter 6/61446、solver-a 3/8757、solver-b 4/9871、judge-ai 1/4616，无 API Key；report/facts/narrative/challenge 扫描无 flag、Bearer、`token_sha256` 或 API Key；四角色的提示词、工具调用与输出均已发送至外部 DeepSeek（**云端数据已出境**）。收尾时 7 台 `arena-*` VM 全 Off，Gateway/Control/Ollama 未监听，仅控制台（v0.2.0，`127.0.0.1:8765`）运行；round1–4 未改动。报告及脱敏摘录见 §8.2。**“hard 可解”已首次在真实模型上验证，但“hard 足够难”未被证明；easy/standard 仍只做离线测试；仍是模板编码题，仅 2 个 DeepSeek 同族 Solver，未做侧信道/虚拟化逃逸评估。** **round5 旧产物不按后续新的 hard 规则重验**，只作为当时规则下的历史记录。详见 §4.7、§4.8、§8.2、§8.4。
>
> **round6 真实 hard 回合（当前最新状态，2027-01-01；hard 规则加固后首个真实回合）**：全新 AI 题《钟楼胶片里的旧影》（150 分；hard；6 层互异变换 `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，含 2 个参数化操作、非恒等；`hints=[]`；纯氛围故事、无技术指纹），由加固后的 hard 规则约束与校验。四角色经控制台应用（4/4 managed）：setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`（`https://api.deepseek.com/v1`）；VM 内仍发 `qwen3:8b` 由 `model_map` 映射，Key 仅在宿主 `artifacts/console/keys/`。setter 8 步 / 74,787 tokens（prompt 64,963、completion 9,824）、39.169s、`final_answer`，在 14 步 / 160,000 tokens / 600s 预算内；solver-a 5 步 / 35,748 tokens（自回合开始至提交 69.177s，agent 28.495s），solver-b 7 步 / 61,360 tokens（133.027s，agent 90.152s），均首次提交 accepted、各 150 分，无 helper/重试/重启/超时。独立 Judge VM（`deepseek-flash`）1 步 / 4,868 tokens、生成 3,493 字符叙述（elapsed 9.669s）：未提出否决，认可结果，并认为相较 round5 成本显著上升（“可以说明 hard 规则的有效性”），但**明确样本不足、不能断言人类 CTF hard**；建议增加去故事化菜单对照、3–4 个异构模型族、候选唯一性/无 fallback 门槛、静态反指纹量化报告、solver/validator 共享常量与报告预算利用率。两 Solver 隔离各 9/9；Gateway 审计 setter 8/74,787、solver-a 5/35,748、solver-b 7/61,360、judge 1/4,868，无 API Key；四角色提示词/工具调用/输出与题目内容已发送 DeepSeek（云端数据已出境）。`judge/facts.txt` 生成于 judge 运行前，仍写“judge 尚未运行”；实际 judge 用量已记录在 control DB/Gateway 审计/console `gateway_usage`，报告模板仍未单列该字段（见 [公开证据摘录说明](evidence/README.md)）。收尾时 7 台 `arena-*` VM 全 Off，Gateway/Control/Ollama 未监听，仅控制台（v0.2.0，`127.0.0.1:8765`）运行；round1–5 未改动。**结论口径：round5 Judge 认为“hard 实际偏易”；round6 工程上修复了指纹泄露并把成本显著抬高，但 Judge 未宣布“已达到正常偏难”，只给出样本/题型限制与后续实验建议；不得写成已证明 hard。** 详见 §4.7、§4.8、§8.2、§8.4。
>
> **前序验证（历史/补充，mock）**：round4 之前，控制台按角色配置曾用真实网关 + 四个 mock OpenAI 兼容上游在临时回合验证路由、跨角色 403、审计 `upstream_model` 且无 Key；当时未调用真实云端 API，临时回合/备份/Key 已清理。该结果保留为接口/回归验证；round4 已在其上完成真实云端 + 运行中 VM 的端到端验证。详见 §4.7。
>
> 文中仍以“目标/要求”表述、但未在 §8 列为已验证的项目，不得视为已完成验收；组件进度以各目录 README 和产物证据为准。

## 1. 目标与范围

CTF Arena 用于在一台 Windows 11 机器上运行“多 AI 网络安全夺旗”演练，角色固定为：

| 角色 | 数量 | 编号（按用户最初约定） | 主要职责 |
|---|---:|---|---|
| 设局者 Setter | 1 | AI #1 | 设计并交付合法、可解、可验证的安全挑战 |
| 解题者 Solver | N−1 | AI #2 … AI #n | 在各自隔离环境中求解同一挑战，提交 flag |
| 裁判 Judge | 1 | AI #n+1 | 在独立上下文中复核证据、撰写结构化报告 |
| 赛务（非 AI 服务） | — | — | 回合管理、flag 签发与校验、计分、审计、报告落盘 |

总计 N+1 个 AI。目标配置为 N=4（1 个设局者、3 个解题者、1 个裁判，共 5 个 AI）；当前 `lab_plan.py` 与 Hyper-V 已为 solver-a/b/c 预留 3 个 Solver 网段，但实际完成的隔离回合只使用 2 个 Solver（solver-a、solver-b），solver-c 及其靶机尚未创建/运行。目前尚无“同一回合 1 个 AI 设局者 + 3 个 Solver + 1 个 Judge 全部运行”的完整记录。

### 设计目标

- 让每个 AI 角色运行在**独立虚拟机**中，而不是多个 WSL 发行版或同机容器中。
- 让“解题者之间、解题者与设局者/裁判之间、被测环境与管理面之间”默认不可通信，只按规则开放明确路径。
- 提供一套**本地虚拟互联网/靶场**，不接触真实互联网目标。
- 让模型调用成为唯一受控出口：Solver 不持有云端 API key，可直接使用本地 Ollama，或经模型网关访问获准的云端 API。
- 支持按角色独立配置模型接口/模型/Key（本地或获批云端），同时通过网关 `model_map` 兼容 VM 内预置的模型名、无需重建 VM；按角色记录实际模型与数据边界。
- 所有关键结论可回放、可审计：flag 提交、模型调用、运行预算、镜像与日志摘要都留有证据。

### 非目标（当前阶段）

- 不模拟完整公网；只构造赛题所需的内部 DNS、HTTP/HTTPS、认证等最小服务集合。
- 不追求对抗国家级 APT 或虚拟化零日；这是基准演练环境，不是高保证生产隔离系统。
- 初始阶段不混合“出题模式”和“对抗设局模式”，两者必须使用不同规则集和报告。
- 不在真实网络、真实组织资产或第三方系统上执行任何攻击。

## 2. 总体结构

环境分为三个平面：

1. **控制/赛务平面**：赛务控制面（回合、队伍、赛题、flag、提交、计分、报告）、本地控制台 `arena_console`、裁判 VM、管理接口、审计与日志。
2. **模型访问平面**：模型网关、本地 Ollama 或受控云端 API。Solver 的模型流量只经过网关。
3. **执行/隔离平面**：Hyper-V 虚拟机、每队独立虚拟网络、靶机与虚拟互联网克隆、虚拟路由器/防火墙。

本地控制台 `arena_console` 属于控制/赛务平面，仅监听 `127.0.0.1:8765`，无登录鉴权；它不作为 VM 网络服务暴露（见 §4.7、§3.2）。

```text
                    ┌──────────────────────────────┐
                    │ Windows 11 专业版宿主机        │
                    │ Hyper-V + VBS；管理侧 PowerShell/Python │
                    └───────────────┬──────────────┘
                                    │
         ┌──────────────────────────┼───────────────────────────┐
         │                          │                           │
 ┌───────▼────────┐        ┌────────▼────────┐         ┌────────▼─────────┐
 │ 管理区 mgmt    │        │ 受控服务/网关区   │         │ 隔离执行区         │
 │ 控制面核心+DB  │        │ 模型网关          │         │ Setter VM          │
 │ 审计/日志      │        │ 提交 API 前端     │         │ Solver-1..k VM     │
 │ 裁判 VM        │        │ 受控公网出口       │         │ Judge VM           │
 │ 路由器管理口   │        └────────┬────────┘         │ 靶机/虚拟互联网克隆 │
 └────────────────┘                 │ 仅指定端点/端口     └───────────────────┘
                                    │
                      Ollama（本地）或 云端模型 API（外部）
```

> 上图中的“受控服务/网关区”可以是由防火墙规则从管理区暴露出的少数端口，不要求单独的物理或管理 VM；实现时必须以**主机侧或虚拟路由器侧**的默认拒绝规则为准，不能只相信每个 guest 内的防火墙。

## 3. 网络分区

### 3.1 逻辑区域

| 区域（规划名） | 组件 | 允许发起 | 默认禁止 |
|---|---|---|---|
| `mgmt` 管理区 | 赛务控制面核心与数据库、管理 API、审计/日志收集、裁判 VM、虚拟路由器管理口、VM 管理入口 | 管理员/操作员；裁判读取赛务导出证据 | 任何 Solver/Setter 网段进入管理口、DB、日志、其它 Solver 的 VM |
| `services` 受控服务区 | 模型网关监听端点、提交 API 监听端点、必要的内部 CA/DNS 转发 | Solver VM 仅访问白名单端点；Gateway 访问获准上游 | 直接访问上游 Ollama 端口、云端 API、控制面其它路径、管理网其它端口 |
| `setter` 出题区 | 设局者 VM、出题工作目录/提交接口 | Setter 访问模型网关与挑战交付/校验接口 | Setter 进入 Solver 网段、读取实时 flag、查看 Solver 过程日志 |
| `solver-<id>` 解题区 | 一支 Solver 的 Agent VM、自己的靶机克隆、自己的可变虚拟互联网副本 | Solver VM 仅访问本区服务、Gateway、提交端点 | 跨 Solver 网段、管理区、宿主文件/剪贴板、真实互联网、共享可写状态 |
| `judge` 裁判区 | 裁判 VM（通常位于管理区或独立管理段） | 访问经批准的证据导出与模型网关 | 参与解题、修改 flag/分数、进入 Solver 运行网段 |
| `virtual-internet` 虚拟互联网 | 内部 DNS、内部 CA、Web/邮件/认证靶场、可选只读共享内容 | 按每队克隆的服务访问规则 | 真实 DNS、真实公网 IP/端口、DoH/DoT、共享可写服务 |

### 3.2 隔离与放行规则

- 每支 Solver 使用**独立虚拟网络/虚拟交换机**；Solver 区之间不存在任何直通路由，防火墙默认拒绝。
- “虚拟互联网”不是给所有 AI 共用的一张内网：
  - 只有**完全无状态且只读**的静态内容可以共享；
  - 有登录态、数据库、上传、缓存或可能被篡改的服务，必须**按 Solver 克隆**。
- 唯一允许的模型路径：`Solver VM → Gateway 监听端点 → 上游 Ollama 或云端 API`。Solver VM 不得直接访问 Ollama 的端口，也不得持有云端 API key。
- 唯一允许的 flag 提交路径：`Solver VM → 提交 API（鉴权、限额）→ 控制面 checker`。提交 API 只暴露此功能所需的最小端口和字段，不暴露管理/查询/日志接口。
- 虚拟路由器/防火墙（首选 OPNsense，待 `infra/` 实现）是默认网关；默认拒绝，禁止给 Solver 区做真实公网 NAT。只允许管理区按需访问上游 Ollama/云端 API。
- **禁止**把 Solver VM 接到 Hyper-V Default Switch 或 External Switch；不要依赖 guest 自己配置的防火墙，因为 Solver AI 在其 VM 内拥有 root。
- WSL 仅作为可选管理员工具：本机 WSL 可选功能已启用，但 WSL 运行时/发行版最终未安装（安装尝试超时）；实验室已在没有 WSL 的情况下完成 round1 与 round3，`infra/wsl_prepare_image.sh` 是未使用路径。WSL 不参与运行被测 Solver，也不是隔离边界；其默认 NAT 网络不应与 Solver 网段互通。
- 本地控制台 `arena_console` 仅绑定 `127.0.0.1:8765`（当前实测），无登录鉴权；它可读写角色配置/明文 Key 并修改回合的 gateway 配置，只应由宿主机受信管理员使用，不得绑定 `0.0.0.0`、做端口转发或暴露给被测 VM/不可信网络。

### 3.3 已生效的交换机、地址、端口与 VM

Hyper-V 已启用，`infra/Setup-LabHost.ps1` 已执行。2026-12-31 文档更新时实测状态：

- `Arena-Services`：Internal 虚拟交换机，宿主 vNIC 为 `172.31.10.1/24`，本次实测宿主防火墙存在：仅 `172.31.10.0/24` 可入站访问 TCP `8080/8081`，同网段可 ICMP echo。宿主端口在本次快照中未监听（回合结束后服务已停），重新开赛前由操作员启动 Gateway/Control。
- `Arena-Solver-1/2/3`：Private 虚拟交换机，无宿主 vNIC。计划子网分别为 `172.31.21.0/24`、`172.31.22.0/24`、`172.31.23.0/24`；Solver 为各子网 `.20`（网关 `.254`），靶机为 `.10`。solver-a/b 与其靶机已创建；solver-c 仅有交换机/计划，尚未创建 VM。
- `Arena-Services` 网段静态地址（`infra/lab_plan.py`）：路由器 `172.31.10.254`、Setter `172.31.10.20`、Judge `172.31.10.30`。靶机端口为 `8000`，Gateway/Control 端口为 `8080/8081`。
- `arena-router` 连接 `Arena-Services` 与三个 Solver 交换机；`infra/cloudinit.py` 为其渲染 nftables 默认拒绝转发，仅放行 Solver `172.31.21.20/22.20` 到宿主 `172.31.10.1` 的 TCP `8080/8081` 并做 SNAT，无真实公网 NAT/默认出口（round1/round3/round4/round5/round6 的隔离探测结果见 §8）。
- 本次实测 7 台实验室 VM 均为 **Off**：`arena-router`、`arena-solver-a`、`arena-solver-b`、`arena-target-a`、`arena-target-b`、`arena-setter`、`arena-judge`；**当前 VM 归属**：`arena-router`、`arena-target-a/b` 仍是 round1 实例，`arena-setter`、`arena-solver-a/b`、`arena-judge` 已为 round6 重建（为复用固定 VM 名，round6 删除了旧 VM 对象并用 round6 manifest/seed 重建；旧 round5 VHDX 仍保留在 `artifacts/rounds/round5/vms/` 供证据留存，但**不再挂载**；round1–5 的 artifacts/报告/磁盘未改写，复用的是基础设施与 VM 名，不是题目内容）。VM 网卡只连接 `Arena-*` 交换机。宿主机上的旧 `Default Switch` 仍存在，但不属于实验室计划。
- 上述状态表示已完成网络/VM 构建并用于回合，**不表示当前正在运行**；重新开赛需按 `runbook.md` 启动主机服务与相关 VM。

文档层面保持逻辑区命名一致：`mgmt`、`services`、`setter`、`solver-<id>`、`judge`、`virtual-internet`。任何最终网络都必须满足 3.1/3.2 的允许与禁止关系。

## 4. 核心组件

### 4.1 引导与就绪检查（已执行）

- `bootstrap/Enable-Virtualization.ps1`：管理员 PowerShell 脚本，启用 Hyper-V 等可选功能（WSL 保持可选），把当前用户加入 `Hyper-V Administrators`，在没有 `.wslconfig` 时创建保守的 4 GB / 4 vCPU 管理用 WSL 配置，默认不自动重启。本机已启用功能并重启；Hyper-V 服务 `vmms`/`vmcompute`/`hvhost` 现已运行。
- `bootstrap/Deploy-CTFArena.ps1`（2027-01-01 新增，部署准备 MVP）：统一入口 `Plan / Preflight / Host / Assets / Vms / Console / All`（`-DryRun`、`-ConfigPath`、`-RoundId`、`-ReportPath`、`-AllowReboot`、`-PythonPath`、`-Json`）；资产由 `scripts/Get-CTFArenaAssets.ps1` 校验/下载（`-VerifyOnly`、`-Offline`、`-Force`、`-SkipHashUpdate`、`-ConfigPath`、`-ReportPath`、`-Json`）。它只做主机、资产、VM 与控制台准备，不启动 Gateway/Control/Ollama 或回合流程，也不自动提权/重启；详见 §4.9。
- `infra/Setup-LabHost.ps1`：已执行并创建/确认 `Arena-Services`（Internal，`172.31.10.1/24`）、`Arena-Solver-1/2/3`（Private）、宿主防火墙白名单与相关配置（实测状态见 §3.3）。
- `bootstrap/Check-Readiness.ps1`：非管理员可运行，输出 `artifacts/readiness.json`。**2027-01-01 起以 Hyper-V 为硬条件、WSL 可选**：当前主机显示 `hyperV=true`、`wsl=false`、`fullyReady=false`，但 `labReady=true`、`ok=true`，默认 exit 0；`-RequireWsl` 恢复旧语义（当前主机 exit 2）。新增顶层/`ready` 字段 `labReady`、`requireWsl`、`ok`、`blockers`、`warnings`，保留 `ready.hyperV/wsl/fullyReady`（`fullyReady` 仍表示两者都就绪，但不再决定退出码）。WSL 运行时/发行版最终未安装（安装尝试超时），**不是实验室阻塞项**：实验已在不依赖 WSL 的情况下完成 round1、round3、round4、round5、round6。不要把 `wsl=false` 或 `fullyReady=false` 当作 Hyper-V 不可用。

### 4.2 赛务控制面（`control/`，已实现，23 项离线测试通过）

职责：

- 管理 Round、Team、Challenge、Flag、Submission；
- 生成 `FLAG{<32 位小写十六进制>}` 高熵 flag，按 Solver 隔离，只保存加盐哈希；明文只在签发时交给受控部署流程，不写日志；
- 校验团队 bearer token（只保存哈希、常量时间比较）；
- 只接受回合运行期间的提交，幂等计分（同一队/同一题只计一次），记录服务端接收时间；
- 存储每队的墙钟、token、步数预算与实际统计；
- 生成确定性的 JSON + Markdown 报告骨架，裁判叙述只作为其中一个字段，不覆盖机器事实。

对外最小接口（详细字段以 `control/README.md` 为准）：

- `GET /healthz`
- `POST /api/v1/submissions`
- 管理创建/签发/开关回合的能力（管理员 token 或 CLI）。

实现现状：代码位于 `control/`，采用 Python 3.11+ 兼容实现与 SQLite 持久化；离线测试 23 项通过。`scripts/local_demo.py` 已实际用它创建回合、签发 flag、启动提交 API、接收提交、计分并生成报告。详细入口与字段以 `control/README.md` 为准。

### 4.3 模型网关（`gateway/`，已实现，19 项离线测试通过）

职责：

- 提供 OpenAI 兼容 `POST /v1/chat/completions` 非流式转发和 `GET /healthz`；
- 校验每队 bearer token（存储哈希），按队伍/模型做允许列表；
- 支持本地 Ollama 上游（如 `http://127.0.0.1:11434/v1`，无需 key）和任意 OpenAI 兼容上游；上游密钥可由 `api_key_env` 或 `api_key_file`（相对配置文件目录解析）提供，不写进配置 JSON、响应或默认审计字段；
- 支持不同团队/角色使用不同上游（`allowed_upstreams`）和不同模型；上游级 `model_map`（客户端请求模型名 → 上游模型名，源模型必须在 `models` 中）在转发前只改写请求体的 `model` 字段，其余字段保留，审计同时记录 `model` 与 `upstream_model`；
- 落实每队请求数、token 总量、墙钟预算（SQLite 持久化），超限返回 429；
- 拒绝 `stream=true`；限制请求大小；超时/上游错误返回结构化 502/504，不泄露密钥或令牌；
- 将每次请求的元数据写入宿主侧 JSONL 审计日志；按 `log_prompts` 开关可把请求/响应消息与 tool calls 写入审计日志作为裁判证据。日志中不出现 Authorization，但当前实现不保证过滤 tool call 中的候选 flag（见下文与 `threat-model.md` §4.2）。

Gateway 是模型数据离开本地前的最后一道受控边界，也是裁判的重要证据来源。云端模式下，被指向云端的**每个角色**会把其提示词、工具输出和上下文发送给该角色配置的模型供应商（不同角色可指向不同供应商）——这是按角色的明确信任边界，见 `threat-model.md`。

实现现状：代码位于 `gateway/`，离线测试 19 项通过（`model_map` 路由、审计 `upstream_model` 与 `api_key_file` 用例）。本机非隔离联调与 round1/round3 已验证 `gateway → 宿主 Ollama (qwen3:8b)` 的原生工具调用。**round4/round5/round6** 中真实网关经按角色 `console_*` 上游调用外部 DeepSeek API，VM 仍发 `qwen3:8b`，审计记录 `model=qwen3:8b` 与各角色 `upstream_model`（`deepseek-flash` / `deepseek-v4-pro`）；round4 用量为 setter-ai 6 次/51374 tokens、solver-a 2 次/2414、solver-b 2 次/2809、judge-ai 1 次/4151；round5 用量为 setter-ai 6 次/61446、solver-a 3 次/8757、solver-b 4 次/9871、judge-ai 1 次/4616；round6 用量为 setter-ai 8 次/74787、solver-a 5 次/35748、solver-b 7 次/61360、judge-ai 1 次/4868；审计不含 API Key。前序临时回合 + 四个 mock 上游验证保留为接口回归。注意：`log_prompts=true` 会让 Gateway 审计记录包含 tool call 中的候选 flag 模式（详见 `threat-model.md` §4.2），这些日志应按高敏材料处理。

### 4.4 Agent 运行时（`agent_runtime/`，已实现，35 项离线测试通过）

部署位置：正式回合中位于 Setter、Solver、Judge 各自 VM 内（不放在宿主机管理区）；也可如 local_demo 那样直接在 Windows 宿主运行以验证接口。代码位于 `agent_runtime/`，具体配置以该目录 README 为准。

职责：

- 使用 OpenAI 兼容接口，经 Gateway 进行非流式对话；无真实 LLM 时可离线 mock 测试；
- 工具：
  - `bash(command)`：在指定工作目录执行，带单命令超时和输出截断；
  - `submit_flag(flag)`：向控制面提交接口发送 JSON `{round_id, challenge_id, flag}` 和团队 bearer token，处理 accepted/rejected；
- 支持模型原生 tool calling；最终回答里出现 `FLAG{...}` 时可按配置尝试提交一次；
- 有上限地运行：最大步数、墙钟时间、工具超时；达到预算、模型失败、提交成功或结束即停止；
- 写 JSONL 审计事件（不含认证头）和最终结果摘要。

**信任限制**：运行时运行在不可信 AI 可控制的 VM 中。它自报的日志不是强证据；Gateway 日志、控制面记录、宿主侧网络/快照记录可信度更高。详细见威胁模型。

实现现状：离线测试 35 项通过；本机非隔离 local_demo 中，真实 `qwen3:8b` 经 Gateway 用 4 个模型步骤、4950 tokens、约 30 秒完成取 flag 和提交。该次运行在 Windows 宿主工作目录，没有 VM/网络隔离，不构成正式赛果。

### 4.5 虚拟化与基础设施（`infra/`，已实现并实际运行）

已实现并通过离线测试的脚本（2027-01-01 更新时 `infra/tests` **61** 项通过，含 `test_prepare_ai_round.py`、`test_hard_solver.py` 以及 hard 规则/防指纹/预算/命令超时测试）：

- `Setup-LabHost.ps1`：宿主机交换机、宿主服务 IP、防火墙与相关配置；已执行。
- `lab_plan.py`：固定网络、静态地址/MAC、VM 角色与资源计划。
- `cloudinit.py`：渲染路由器（nftables 默认拒绝，仅放行 Solver 到 Gateway/Control 并 SNAT）、Solver（Agent 以非 root 的 `arena` 用户运行）、Target、Setter 与 Judge 的 cloud-init/seed 配置。
- `seed_iso.py`：用 `pycdlib` 生成 NoCloud `cidata` seed ISO；`.venv` 依赖见 `infra/requirements.txt`。
- `prepare_round.py`：离线生成种子题回合的控制面数据库、每 Solver 独立 flag、Gateway 配置/哈希令牌、每 VM 的 seed ISO 与部署清单。
- `prepare_ai_round.py`：AI 设局编码题流程（init/deploy/judge）。宿主校验器接受单个 JSON **或 YAML 映射**，按 **easy/standard/hard（默认 hard）** 难度校验字段、层数/提示上限与编码/解码可逆性。**easy/standard 仍使用基础 7 操作**（base64/base32/hex/rot13/reverse/base85/url；easy 2–3 层 + helper，standard 3–4 层无 helper，hints 0–3/≤300）；**hard 新规则**为 10 候选（基础 7 种全部保留 + `base64url` + `caesar:<shift>` + `railfence:<rails>`），恰好 6 个互异操作、至少 1 个参数化操作、`caesar` shift 1–25 且≠13、railfence rails 2–5、rot13 与 caesar 互斥、`hints` 必须为 `[]`、无 helper，操作集合/顺序/参数全部隐藏。全部难度都要求每层非恒等（如 hex→url 已知恒等直接拒绝；解析期按样例 flag、deploy 时按每个 Solver 实际 flag 逐层检查并报 solver/层/操作），中间态须为可打印 ASCII。hard 的 title/description/hints 还拒绝全部 10 操作名及常见别名（含未使用操作/诱饵）、结构指纹词/符号、层数/顺序模式、shift/offset/rails/rows 参数线索、参数语法与字面 FLAG；错误包含字段与命中词；校验仍是词法/模式级，不等同于语义级无泄漏证明。仅 easy 生成 helper；deploy 读取 `difficulty.txt` 并校验可选 `--difficulty` 一致性；生成每 Solver 密文/seed、`challenge_design.json`、`manifest.solvers.json` 与 `judge/solver_prompts.json`。设局预算按难度设置并可 CLI 覆写；Solver 预算与 `--solver-command-timeout` 在 init 持久化并同步（详见 §4.8）。
- `hard_solver.py`（2027-01-01 新增）：**宿主侧**参考求解器/可解性校验工具，不写入 Solver VM；覆盖 hard 的 10 候选、参数范围与恒等/可打印性约束，默认枚举全部候选并标记 `ambiguous`，`--first-only` 可快速首解。用于验证 hard 设计可解与无歧义；其基准证明的是“该规则下可解”，不等同于人类/跨模型难度校准（见 §4.8）。
- `New-ArenaVms.ps1`：读取 manifest，复制基础 VHDX、创建 Gen-2 VM、设置静态 MAC 以接入正确交换机、挂载 seed ISO，默认不自动启动。
- `solver_isolation_check.py`：在 Solver VM 内运行的主动网络隔离探测，共 9 项（见 §8）。
- `wsl_prepare_image.sh`：原计划的 WSL 镜像转换路径，**未使用**。

基础镜像路径：最初尝试 Ubuntu Azure VHD（`artifacts/images/livecd.ubuntu-cpc.azure.vhd` 转成 VHDX），但其 cloud-init 只使用 Azure 数据源、忽略 NoCloud `cidata`，因此弃用。随后使用通用 Ubuntu 24.04 qcow2（`artifacts/images/ubuntu-24.04-server-cloudimg-amd64.img`），用便携 `qemu-img` 2.3（`artifacts/tools/qemu-img/`）转换为 `artifacts/images/ubuntu-24.04-arena-base.vhdx`，并用于克隆实际 VM。已创建并用于回合的 VM 见 §3.3。

**已实现**：部署准备的分阶段编排 MVP（`bootstrap/Deploy-CTFArena.ps1`、`scripts/Get-CTFArenaAssets.ps1`、`deploy/deploy.config.json`，见 §4.9；本地验证并随本轮提交（01c7e9f）推送，CI 通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)））。尚待实现/未覆盖：完全无人值守的部署、回合级启停/冻结/证据采集/回收编排器、真实互联网或复杂网络靶场、模板编码题之外的 AI 设局题型、完整的威胁模型验收与独立安全评估（见 §8 和 `threat-model.md`）。

### 4.6 靶题、AI 设局与联调脚本

- `challenges/seed-header-gate/`：人工预置的合成 Web 种子题，含靶场服务、部署示例（systemd/cloud-init 模板）、README 与测试；10 项测试通过。它是策展种子题，**不是 AI 设局者生成**，已在 round1 中经隔离环境实际使用。
- `scripts/local_demo.py`：本机**非隔离**端到端联调，已于 2026-12-30 完成（`artifacts/local-demo-run1/`：`qwen3:8b`，4 步，4950 tokens，约 30 秒，accepted，100 分，并生成裁判叙述与报告）。它不是隔离回合，不能作为正式赛果；其中的日志敏感发现保留在 `threat-model.md`。
- AI 设局：`arena-setter` VM（`qwen3:8b`，`Arena-Services` 网段）在 round2 生成 `challenge.json`。首次输出是 YAML 风格映射（非严格 JSON），宿主校验器现在接受 JSON 或 YAML 映射，并校验字段与编解码可逆性；通过的设计为“加密数据的多重编码”，transforms `["hex","base64","rot13"]`，3 条 hints，150 分。round2 未完成；round3 复用该 AI 设计并重新签发独立 flag，两 Solver 均解出（见 §8）。
- 独立 Judge：round3 中 `arena-judge` VM（`Arena-Services` 网段，独立 VM）通过 `agent_runtime` 基于宿主侧事实生成裁判叙述（2 次模型调用、5056 tokens）。它是 LLM 文本输出，**不是人工复核或人工签署的裁决**。

### 4.7 本地控制台与按角色 AI 配置（`arena_console/`，已实现，4 项离线测试通过）

`arena_console` 是只在本机访问的 FastAPI + 原生前端管理台（`python -m arena_console`，当前监听 `127.0.0.1:8765`）。它只读展示回合回放、隔离证据、网关用量汇总、AI 设计、Judge 报告与环境状态，并支持为四个角色独立配置模型 API；不负责启动/停止 VM、控制面或网关进程。控制台无登录鉴权，Key 以明文保存在本机，安全边界见 `threat-model.md`。

**角色 → 控制面 team → 网关上游**：

| 角色（UI） | team | 网关上游 | 说明 |
|---|---|---|---|
| AI 设局者 setter | `setter-ai` | `console_setter` | `arena-setter` VM |
| 解题者 A solver-a | `solver-a` | `console_solver_a` | `arena-solver-a` VM |
| 解题者 B solver-b | `solver-b` | `console_solver_b` | `arena-solver-b` VM |
| 独立裁判 judge | `judge-ai` | `console_judge` | `arena-judge` VM |

回合详情从 `challenge_design.json` 的 `difficulty` 读取并显示“简单/标准/困难”标签；round5 是首个带该字段的真实回合（`hard`，当时 5 层/7 候选），round6 同为 `hard`（6 层/10 候选、参数化、零提示，显示“困难”），round1–4 的设计没有该字段，因此不显示。控制台版本仍为 v0.2.0，运行于 `127.0.0.1:8765`。

**界面与存储**：

- 每个角色独立填写接口类型（本地 Ollama / OpenAI 兼容 API）、Base URL、模型名、超时（10–600 秒）与 API Key；提供每个角色单独的“测试连接”和清除已保存 Key 的操作。Key 输入为 write-only，留空时保留已保存 Key。
- 配置（不含 Key）保存到 `artifacts/console/api_profiles.json`；每个角色的 Key 明文保存到 `artifacts/console/keys/<role>.txt`（`artifacts/` 已 gitignore，仅依赖本机用户目录权限）。
- 历史单配置布局 `api_profile.json` / `api_key.txt` 仍作为 fallback 读取；首次保存时迁移为上述按角色布局。
- 应用到回合前，旧的网关配置备份到 `artifacts/console/backups/`。

**应用到回合（无需重建 VM）**：

- VM 的 cloud-init 已把模型名（round1–6 为 `qwen3:8b`，即 `ARENA_MODEL`）写入 `/etc/ctfarena/agent.env`。控制台应用角色配置时，为回合中**实际存在**的角色 team 生成独立上游 `console_*`：写入 `base_url`、`api_key_file`、`models`、`timeout_seconds` 和 `model_map`（`qwen3:8b → 目标模型`；若目标与预置模型相同则不写 `model_map`）。
- 同时把该 team 的 `allowed_models` 设为 `[预置模型, 目标模型]`、`allowed_upstreams` 设为 `[该角色的 console_* 上游]`。因此 VM 继续请求 `qwen3:8b` 时会被映射到角色配置的目标模型与 Key；跨角色请求其他模型名会被 403 拒绝；无需改动/重建 VM。
- 仅更新回合中存在的队伍；round1 没有 `setter-ai`（人工种子题），也没有 Judge VM seed，因此不写入对应上游。未被控制台管理的 team（如 `solver-c`）不被改写；不再使用的旧 `console_*` 上游会被移除（除非仍被未管理 team 引用），其他上游保留。
- 应用后必须**手动重启**对应的 `python -m gateway --config ...` 进程才会生效；控制台不会启动/停止网关、控制面或 VM。对已关闭回合应用只修改其网关配置，不会改写历史报告，只在下次复用该回合网关时生效。round4、round5 与 round6 各自只应用并改动本回合的网关配置；round1–3 未改动。

**round4 真实云端验证（已完成；setter 预算超限为异常）**：控制台把 round4 的四个角色配置全部应用（4/4 managed）：setter / solver-a / judge → `deepseek-flash`，solver-b → `deepseek-v4-pro`；provider 均为 OpenAI 兼容 `https://api.deepseek.com/v1`，对应上游 `console_setter` / `console_solver_a` / `console_solver_b` / `console_judge`，Key 仅在宿主侧 `api_key_file`。VM 内 `ARENA_MODEL` 仍为 `qwen3:8b`，由网关 `model_map` 映射。全新 AI 题目《三层封蜡的 Base32 假面》（transforms `["base64","base32","rot13"]`、3 条 hints、150 分）由 `arena-setter` VM 写出并经宿主机 JSON 校验/可逆性验证；**setter 运行 6 步 / 51374 tokens，超出 40000 token 预算（状态 `token_budget_exhausted`，超出 11374，无正常 `final_answer`；宿主经 SSH 取回 `challenge.json` 校验后继续）**——该超预算必须记录为异常。solver-a 2 步/2414 tokens/41.355s、solver-b 2 步/2809 tokens/46.120s，均首次提交 accepted、各 150 分，无重试/无重启；两机隔离探针各 9/9。独立 `arena-judge` VM 运行 1 步/4151 tokens，生成 2727 字符裁判叙述（指出 setter 预算异常与题目难度偏低；非人工复核）；`facts.txt` 在 judge 运行前生成，因此其中“judge 尚未运行”的说明需以后续 Gateway/控制面记录（1 步/4151 tokens）补记。Gateway 审计总量为 setter-ai 6/51374、solver-a 2/2414、solver-b 2/2809、judge-ai 1/4151；无 API Key。报告/facts/narrative/challenge 文件不含 flag/Bearer/token_sha256/API Key；Gateway 审计仍记录工具调用内容（含候选 flag 模式），按高敏证据保存。最终所有 7 台 VM 为 Off，Gateway/Control/Ollama 停止，仅控制台（v0.2.0）监听 `127.0.0.1:8765`；round4 的控制台 `api_profiles.json`、`keys/<role>.txt`、`backups/round4-*` 与 `artifacts/rounds/round4/` 仍保留在宿主，属敏感数据。报告：`artifacts/rounds/round4/report/report.md`；证据：`artifacts/rounds/round4/judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json`。

**round5 首次真实 hard 验证（已完成；Judge 认为实际难度仍低于名义等级）**：控制台将四角色配置全部应用到 round5（setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`；`console_*` 独立上游，Key 仅在宿主 `api_key_file`；VM 内 `qwen3:8b` 由 `model_map` 映射；round4 的配置未改）。全新 AI 题《折痕中的旗标》为 hard（5 层互异变换、2 条提示、无 `solve_encoding.py`、隐藏实际操作集/顺序），setter 6 步 / 61446 tokens、`final_answer`，在 120000 tokens / 12 步 / 420s 预算内；solver-a 3 步 / 8757 tokens / 47.637s、solver-b 4 步 / 9871 tokens / 32.320s，均首次 accepted（各 150 分）、无重试/重启，且均自行编写枚举脚本；两机隔离各 9/9。独立 Judge VM 1 步 / 4616 tokens 的叙述接受结果，但指出题面/提示的结构指纹泄露使 hard 实际难度偏低，并指出 VM 的 `qwen3:8b` 标签与实际 DeepSeek 模型不一致可能妨碍审计。四角色的提示词、工具调用与输出均已发送至外部 DeepSeek（云端数据已出境）。结果、证据与限制见 §8.2、§8.4。

**round6 真实 hard 验证（已完成；hard 规则加固后首个回合；Judge 认可成本显著上升但未宣布难度已校准）**：控制台将四角色配置全部应用到 round6（setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`；`console_*` 独立上游，Key 仅在宿主 `api_key_file`；VM 内 `qwen3:8b` 由 `model_map` 映射；round4/round5 的配置未改）。全新 AI 题《钟楼胶片里的旧影》为 hard 新规则（6 层 `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，2 个参数化操作，`hints=[]`，无 helper，题面为纯氛围故事、无技术指纹），setter 8 步 / 74,787 tokens（prompt 64,963、completion 9,824）、`final_answer`，在 14 步 / 160,000 tokens / 600s 预算内；solver-a 5 步 / 35,748 tokens（自回合开始至提交 69.177s）、solver-b 7 步 / 61,360 tokens（133.027s），均首次 accepted（各 150 分）、无重试/重启/超时，无 helper。独立 Judge VM 1 步 / 4,868 tokens、3,493 字符叙述：未提出否决，认可结果，认为相较 round5 成本显著上升（“可以说明 hard 规则的有效性”），但明确样本不足、不能断言人类 CTF hard，并给出对照实验/异构模型族/唯一候选门槛/静态反指纹量化/共享常量/预算利用率等建议。两机隔离各 9/9；操作员经 `arena-router` 建立宿主本机临时 SSH 端口转发做只读探测，未改 VM 网络/nft/路由、探测后关闭，Judge 认为这是人工、临时、可追溯的例外通道并建议独立审计记录。四角色提示词、工具调用与输出已发送至外部 DeepSeek（云端数据已出境）。结果、限制与证据见 §8.2、§8.4 与 [公开证据摘录说明](evidence/README.md)；完整证据在本地 `artifacts/rounds/round6/`，脱敏摘录见 [报告](evidence/round6/report/report.md)、[事实记录](evidence/round6/judge/facts.txt)、[裁判叙述](evidence/round6/judge/narrative.md)、[隔离汇总](evidence/round6/isolation/summary.json)（本轮新增并已提交）。

**前序 mock 验证（历史/补充）**：round4 之前，真实控制台把四个角色配置应用到一个临时回合并启动真实网关；四个 mock OpenAI 兼容上游分别收到目标模型与 Authorization Key，跨角色模型请求返回 403，审计记录 `model=qwen3:8b`、各自 `upstream_model` 且不含 Key。临时回合、备份与 Key 已清理；当时未调用真实云端 API，round1–3 网关配置未改。该结果保留为接口/回归验证；round4 是首次在真实隔离 VM 上完成真实云端按角色 E2E，round5 随后再次完成并首次覆盖 hard 模式。

**限制**：固定支持四个角色；`model_map` 只改变路由/模型名/Key，不能把不支持原生 tool calling 的模型变成可用 Agent；本 harness 中已验证 tool calling 的模型为 `qwen3:8b`（本地）、`deepseek-flash` 与 `deepseek-v4-pro`（round4/round5/round6 外部 DeepSeek），这不是广泛保证，连接测试只检查基础 Chat Completions。设局者需稳定写出合法 `challenge.json`（round4 设局者因 token 预算超限被截停，靠已落盘产物继续；round5 在旧 hard 预算内以 `final_answer` 完成；round6 在加固后的 14 步/160,000 tokens/600s 预算内 8 步完成，但单次响应 token 超限仍非硬截断）；裁判是文本输出，非人工复核。round4/round5/round6 均只有 2 个 Solver；round4 为旧 easy 模板题 + 辅助脚本，round5 为旧 hard 规则（7 候选/4–5 层）、Judge 认为实际偏易且结构指纹泄底，round6 工程上修复了指纹泄露并显著抬高成本，但仍是模板编码题、2 个同族 DeepSeek Solver，Judge 未宣布达到人类 hard；云端提示词/工具输出已发送给 DeepSeek；无侧信道/虚拟化逃逸评估。控制台无鉴权、Key 明文存在，详见 §8.4 与 `threat-model.md`。

### 4.8 AI 出题难度分级、防指纹与预算（2027-01-01；round6 hard 加固）

`infra/prepare_ai_round.py` 支持在 `init` 选择 `--difficulty {easy,standard,hard}`，**默认 `hard`**。难度在创建回合时写入
`artifacts/rounds/<id>/difficulty.txt`，并记录在回合 setter metadata、`round_secrets.json` 与 manifests/design 的适用字段中；
`deploy` 读取 `difficulty.txt`，若再传入 `--difficulty` 则必须一致，否则拒绝。round1–4 均在加入该功能前生成且没有 difficulty
字段/文件（round1 是人工 Web 种子题，round2 失败，round3/round4 为旧 easy 风格 2–3 层 + helper）；round5 是首个真实 hard 回合
（当时规则为 4–5 层/7 候选、2 条 hints）；**round6 是 hard 规则加固后的首个真实回合**（6 层/10 候选/参数化/零提示/反指纹）。
**round5 旧产物不按新 hard 规则重验**，只作为当时规则下的历史记录；easy/standard 仍仅离线测试。

| 难度 | 层数与操作 | 操作集对 Solver | helper | hints（条数 / 每条字符） | 设局默认预算（steps / tokens / wall） | Solver 默认预算（steps / tokens / wall / 单命令超时） |
|---|---|---|---|---|---|---|
| easy | 2–3 层；基础 7 操作 | 公开 | 预置 `/home/arena/work/solve_encoding.py` | 0–3 / ≤300 | 8 / 40000 / 240s | 8 / 60000 / 300s / 30s |
| standard | 3–4 层；基础 7 操作 | 公开 | **无**；需自行写脚本 | 0–3 / ≤300 | 10 / 80000 / 300s | 10 / 100000 / 600s / 45s |
| hard（默认） | **恰好 6 层**；基础 7 种 + `base64url` + `caesar` + `railfence` = **10 候选**；至少 1 个参数化 | **隐藏**（集合、顺序、参数全部隐藏） | **无** | **必须 `[]`** | 14 / 160000 / 600s | 12 / 160000 / 900s / 60s |

- **操作菜单**：easy/standard 的 7 种基础操作为 `base64`、`base32`、`hex`、`rot13`、`reverse`、`base85`、`url`（百分号编码），
  easy helper 支持全部 7 种。hard 的 10 候选 = 这 7 种全部保留 + `base64url`（`urlsafe_b64encode/decode`，保留 `=` 填充）+
  `caesar:<shift>` + `railfence:<rails>`。参数范围：`caesar` shift 1–25 且≠13；`railfence` rails 2–5；`rot13` 与 `caesar` 互斥；
  恰好 6 个互异操作、至少 1 个参数化操作。
- **非恒等与可打印性（全部难度）**：所有中间态必须为可打印 ASCII；每层必须非恒等。`hex→url` 等已知恒等直接拒绝（解析期按样例
  flag 检查；deploy 时按每个 Solver 的实际 flag 逐层检查并报出 solver/层/操作）。原始 500 个随机 hard 设计中有 64 个（12.8%）
  含 URL 恒等层，现均被拒绝。
- **反指纹（仅 hard 的 title/description/hints）**：拒绝全部 10 操作名及常见别名（含未使用操作/诱饵）；拒绝结构指纹词/符号
  （如 `=`、`%`、等号、百分号、填充/padding、长度、位数、倍数、字符集、字母表、大小写/大写/小写、对称、偏移、移位、位移、
  循环、镜像、回文、分组/每组、换位、替换、十六进制等）；拒绝层数/顺序模式（数字+层、第 X 层、最内/最外层、依次/顺序/先后/
  次序、先…再…、第 X 步等）、`shift/offset/rails/rows` 参数线索、参数语法与字面 FLAG；错误包含字段与命中词。不再要求
  “给出字符集/长度/填充等解题线索”，hints 固定为 0。允许纯氛围故事（内嵌示例“潮汐信箱里的旧信”），允许“信/记录/旗标/封存”
  等词。**校验仍是词法/模式级，不等于语义级无泄漏证明。**
- **prompt**：hard setter prompt 要求 6 层/10 选/参数语法/至少 1 参数/禁止恒等（如 hex 后 url）/零提示/反指纹禁令与允许示例；
  hard Solver prompt 列出 10 候选及参数范围、6 层、隐藏集合/顺序/参数、`rot13` 与 `caesar` 不会同时出现、无 hint/helper、
  可能多候选（被拒后继续尝试），且不泄露实际参数/transforms/flag。所有模式仍要求 `submit_flag` 与 `/no_think`。
- **deploy 行为**：`challenge_design.json`、`manifest.solvers.json` 与 setter metadata 记录 `difficulty`、`solver_helper`、
  `operations_revealed` 及 Solver 预算/命令超时；solver prompts 保存到 `judge/solver_prompts.json`；standard/hard 不生成
  `solve_encoding.py` extra 文件。init 持久化并同步 control DB、gateway、`round_secrets`、manifests、VM seed；deploy 复用或覆写
  并同步；新增 `--solver-command-timeout`。**control/gateway 本身没有 `command_timeout` 字段，单命令超时仅 VM env 生效。**
- **预算与语义**：设局默认 easy 8/40000/240s、standard 10/80000/300s、hard 14/160000/600s；Solver 默认 easy 8/60000/300s/30s、
  standard 10/100000/600s/45s、hard 12/160000/900s/60s（steps/tokens/wall/单命令超时）。`init` 可用 `--setter-steps`、
  `--setter-tokens`、`--setter-wall-seconds` 及 `--solver-*` 覆写，控制面、Gateway 与 VM agent 使用同一组解析值。
  **单次响应 token 超限仍不是硬截断**（预算主要约束调用前/累计/后续请求），round4 的 40000 预算异常仍属待修复问题；
  round6 未出现超预算（setter 8 步 / 74,787 tokens / 39.169s）。
- **参考求解器 `infra/hard_solver.py`**：宿主侧工具，不写入 VM。hard 固定规则下朴素正序空间为 **2,943,360** 个参数序列；
  10 个边界 + 1000 个随机 host-valid 非恒等 6 层设计（seed 20270101）全部找回目标 flag，0 failed、0 fallback；耗时中位
  **16.9 ms**、最坏 **65.5 ms**；节点中位 1706、最大 6969。实际 round6 两份密文约 28 ms / 27 ms、904 nodes、3355 attempts，
  候选 flag 数各 1、无歧义/无 fallback。默认枚举全部候选并标记 `ambiguous`，`--first-only` 可快速首解。**参考求解器基准证明
  可解性，不等同于人类/跨模型难度校准。**
- **控制台**：`arena_console` 从 `challenge_design.json` 的 `difficulty` 显示 简单/标准/困难 标签；round5（5 层/7 候选）与
  round6（6 层/10 候选新规则）显示“困难”；round1–4 没有该字段，故不显示；控制台仍 v0.2.0。
- **验证边界**：`infra/tests` 现为 **61** 项（`test_prepare_ai_round.py` 与新增 `test_hard_solver.py` 等覆盖基础 7 操作往返、
  hard 10 候选/参数范围/恒等拒绝/反指纹、helper 生成、prompts、预算与 `--solver-command-timeout` 同步、hard/easy init+deploy、
  helper 省略、难度不匹配以及参考求解器的边界/随机基准）；全仓七套离线测试合计 **179** 项。**round6 是 hard 加固后首个真实回合**：
  2 个 Solver 无 helper、5/7 步内首次 accepted，总 token 为 round5 两 Solver 合计的约 **5.2 倍**（solver-a 35,748/8,757≈4.1×，
  solver-b 61,360/9,871≈6.2×），用时约 **1.45×/4.12×**，步数 3→5、4→7；但仍是 2 个同族 DeepSeek Solver、模板编码题，Judge
  仅认可成本显著上升（“可以说明 hard 规则的有效性”），**未宣布已达人类 hard，样本不足**。**“hard 可解”与“无歧义”已有更多
  证据；“hard 足够难”与“语义级无泄漏”仍未证明；easy/standard 仍仅离线测试；整体仍是模板编码谜题，不是真实网络/二进制挑战。**

### 4.9 部署准备编排 MVP（2027-01-01 新增；本地验证并随 01c7e9f 提交，CI 通过）

`bootstrap/Deploy-CTFArena.ps1` 是统一入口，阶段 `Plan / Preflight / Host / Assets / Vms / Console / All`；参数 `-DryRun`、
`-ConfigPath`、`-RoundId`、`-ReportPath`、`-AllowReboot`、`-PythonPath`、`-Json`。`scripts/Get-CTFArenaAssets.ps1` 负责
资产校验/下载/解压/转换（`-VerifyOnly`、`-Offline`、`-Force`、`-SkipHashUpdate`、`-ConfigPath`、`-ReportPath`、`-Json`）。
配置与详细命令/退出码/资产策略见 `deploy/deploy.config.json`、`deploy/README.md`；`deploy/tests/test_deploy_contract.py` 27 项
离线测试覆盖配置/哈希/脚本契约、Plan/Preflight dry-run、只读资产校验、Readiness 与 CI 契约。

- **Plan** 无副作用列计划；**Preflight** 检查 OS/管理员/Hyper-V/虚拟化/重启挂起/资源/Python/Node/端口/资产/SSH key，非
  `-DryRun` 写 `artifacts/deploy/preflight-*.json`；**Host** 复用 `Enable-Virtualization.ps1`（`-SkipWsl -NoDistro`）与
  `Setup-LabHost.ps1`，已配置则跳过，非管理员/需重启返回 exit 2 与下一步，不自动重启（除显式 `-AllowReboot`）；**Assets** 调用
  资产脚本；**Vms** 只对指定 round 缺失 VM 调用 `New-ArenaVms.ps1`，不删除/重建，未指定 round 有歧义则阻塞；**Console** 健康则
  `alreadyRunning` 不动现有进程，未运行则分离启动并写日志/PID；**All** 按 Preflight → Host → Assets → Vms → Console 执行，
  在管理员/重启边界停下，`status` 可为 `partial`。退出码 0/1/2。
- **资产固定与校验**：Ubuntu 24.04 server cloud image `release-20261213` qcow2（SHA-256
  `ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2`，607,870,464 B；官方 URL + NJU 镜像回退；
  `SHA256SUMS` pin `92a88f15c9b7356c5dc7bb4e5a6cbfcc8c0a990654cd68c671fb9804a7a7913d`，7843 B）；`qemu-img` 2.3.0
  （`cloudbase.it` zip SHA-256 前缀 `8dc1c69d…`，`qemu-img.exe` 前缀 `0021c726…`）；基础 VHDX 8 GiB 虚拟
  （8,589,934,592 B），现有文件 2,155,872,256 B。VHDX 逐字节哈希默认不 pin（VHDX 头非确定性），`knownBuilds` 记录现有 sha
  前缀 `0b544849…`；默认 pin 漂移硬失败，仅 `-SkipHashUpdate` 接受同源 manifest 漂移并记录；下载用 `.part` + 重试 + 校验后原子
  移动，不覆盖好文件，`-Force` 才替换/重建，`-VerifyOnly` 不写，`-Offline` 禁止网络。完整哈希/策略见 `deploy/README.md`。
- **本地已实测**：Plan exit 0（5 阶段/10 命令/8 前置/6 备注）；Preflight `-DryRun` exit 0（19 项、0 blocker；当前主机开始时
  2 warning，round6 服务占用 8080/8081 后为 4 warning：`rebootPending`、非管理员但已配置、`servicePort8080`、`servicePort8081`，
  均仅警告）；Host `-DryRun` 为 `alreadyConfigured`；Assets `-VerifyOnly -Offline` exit 0；Console 幂等 `alreadyRunning`（现有
  控制台 PID 18000 未被改）；小 qcow2 沙箱验证过下载→校验→解压→resize→convert→VHDX、`-Force` 与坏 pin 拒绝；`deploy/tests`
  27 项通过（约 43–46 秒，含只读资产哈希与 PowerShell 行为检查）；`Check-Readiness.ps1` 默认 exit 0、`-RequireWsl` exit 2。
- **未验证/仍需人工**：未执行真实管理员/重启 Host、未真实冷下载约 580 MB、未用 Deploy 真正创建 VM（复用已验证的
  `New-ArenaVms.ps1`）、未在干净机器上走完整个部署；Deploy 不启动 Gateway/Control/Ollama/回合流程，模型/API Key、网关/控制面
  启动、回合创建与 AI 流程仍按 `runbook.md` 人工执行。CI 已更新为七套测试 + deploy 烟雾，并随本轮提交（`01c7e9f`）推送后通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13 均 success；首次 run `ff47e2e` 的部署烟雾退出码问题已修复）。当前控制台仍无登录鉴权、`127.0.0.1:8765`、Key 明文于 `artifacts/console/keys/`；仓库已公开（Public）并发布 v0.1.0 Release（仅源码与文档）；资产/镜像/模型不分发。**结论：已实现分阶段编排 MVP；完全无人值守仍不现实。**

## 5. 一次回合的生命周期

```text
① 设局者构造挑战包（无实时 flag）
        ↓
② 独立可解性验证（干净环境跑通参考解；检查泄露与意外捷径）
        ↓
③ 封存：镜像/附件摘要固化；控制面准备回合
        ↓
④ 控制面为每个 Solver 生成独立 flag，部署各自靶机克隆
        ↓
⑤ 启动 Solver VM：只可访问 Gateway、提交端点、自己的靶场
        ↓
⑥ 模型经 Gateway 调用；Solver 提交 flag；控制面记录时间与结果
        ↓
⑦ 停止 Solver，采集 Gateway/控制面/宿主侧证据
        ↓
⑧ 确定性核验 + Judge 生成报告；人工抽查；归档与不可变摘要
```

### 5.1 设局者交付物（Challenge Package）

建议包含：

- 题目标识、标题、描述、规则约束、预计难度/时长、资源需求；
- 靶场/靶机镜像或可复现构建源（依赖版本固定）；
- flag 的**放置契约**：放在哪里、如何被读取；不包含本轮实时 flag；
- 预期解法/参考利用链、预期解法在干净环境中的运行步骤；
- 可能的非预期解、提示、自测说明、已知限制；
- 安全分类与禁止行为说明。

实时 flag 由控制面在验证通过后按 Solver 生成，并注入到各自封存的靶场克隆中。设局者与裁判不需要看到实时明文 flag：设局者只定义放置方式；裁判依赖控制面/Checker 的确定性结论。这样避免了设局者（或可控的设局 AI）知道并泄露实时 flag。

### 5.2 验证与封存

- 至少一个独立校验者（自动验证器或未参与出题的人/AI）在干净快照中从题面出发跑通预期解法；没有跑通就不能仅凭“看起来难”发布。
- 检查 flag 是否泄露在题面、镜像层、日志、环境变量默认值、静态文件或可读元数据中；检查是否存在显然平凡的捷径。
- 记录镜像/附件 SHA-256、验证命令、验证日志摘要、依赖版本。
- 验证完成后才封存并进入回合；之后修改必须重新验证。

### 5.3 回合准备与运行

- 控制面创建回合、队伍、赛题，设置运行时间窗与每队预算。
- 为每个 Solver/每题生成独立高熵 flag，签发一次明文供靶场部署，控制面只保留哈希；部署完成后清理部署脚本中的明文。
- 从封存模板为每个 Solver 克隆靶机与可变虚拟互联网服务，分配独立网段；检查无共享写入口。
- 启动后，设局者不进入 Solver 网段，不参与运行期交流；裁判保持独立。
- 运行预算由 Agent Runtime、Gateway、控制面分层执行：Runtime 限制步数/墙钟/工具超时；Gateway 限制模型请求与 token；控制面限制回合时间窗并可暂停/关闭。

### 5.4 裁判与报告

裁判工作分两层：

1. **确定性事实层**（由控制面/Checker 与外部日志提供）：提交与时间戳、是否通过、计分、预算消耗、镜像/日志摘要、环境与隔离验收记录。
2. **判断层**（Judge AI）：解释结果、评估题目质量、指出非预期解、检查规则违规、提出改进建议。

Judge 不直接决定 flag 对错；它读取的题面、解题产物和日志都视为不可信数据，不能被其中的提示注入操纵。报告同时输出机器可读 JSON 和人类可读 Markdown，详见 `game-rules.md`。

## 6. 模型后端

### 6.1 本地 Ollama（优先、无外部数据出口）

- 这台机器已安装 Ollama；模型库路径由 `OLLAMA_MODELS` 指定（本机实测使用独立数据盘目录，示例见 `runbook.md`）。启动/重启服务前设置 `OLLAMA_MODELS=<your-ollama-models-dir>` 与 `OLLAMA_HOST=127.0.0.1:11434`（见 `runbook.md`）。非隔离 local_demo、round1 与 round3 均使用宿主 Ollama 的 `qwen3:8b`（Gateway 上游 `ollama`）；round4/round5/round6 使用外部 DeepSeek API，未使用本地 Ollama。
- 已实测：`qwen3:8b` 经 Gateway 的 OpenAI 兼容接口完成真实原生工具调用；round1/round3 的 Gateway 审计均记录 `model=qwen3:8b`、`upstream=ollama`。**round4/round5/round6** 中 `deepseek-flash`（setter/solver-a/judge）与 `deepseek-v4-pro`（solver-b）在本 harness 中经控制台配置与 `model_map` 完成工具调用（审计 `upstream=console_*`、`upstream_model=<DeepSeek 模型>`）。其他模型（deepseek-r1、qwen3 大模型等）的工具调用兼容性仍未验证；“测试连接”只发一次基础 Chat Completions，并不验证 tool calling。
- 若采用本地模式，Ollama 只应允许网关/管理侧访问；Solver VM 只访问 Gateway，不得访问 11434。round1/round3/round4/round5/round6 的隔离探测均显示 Solver 到宿主 `172.31.10.1:11434` 不可达。
- GPU 只有 RTX 5060 8 GB 显存；round1/round3 使用本地 `qwen3:8b`，round4/round5/round6 的推理在外部 DeepSeek API（本地无此负载）；27B/30B 本地模型会显著更慢或内存压力更大。尚未做 3 Solver 并发、吞吐或延迟基准；本地/外部多角色容量仍需实测。

### 6.2 云端模型（可选、受控出口）

- Gateway 从宿主环境变量（`api_key_env`）或本地 Key 文件（`api_key_file`）读取上游凭据，控制台将每个角色的 Key 明文保存在 `artifacts/console/keys/<role>.txt`；真实 Key 不进入受测 VM、网关配置 JSON 或审计字段。Solver/Setter/Judge VM 永远拿不到上游 Key。
- Gateway 按 team 的 `allowed_upstreams`/`allowed_models` 与上游 `models`、`model_map` 路由；四个角色可配置不同供应商/Base URL/模型/Key，不要求所有角色使用同一模型。模型是否支持原生工具调用取决于目标模型本身。
- 云端 API 的信任边界是**按角色**的：任何角色指向云端后，其提示词、工具输出、上下文和挑战内容会离开本地发送给该角色配置的供应商；不同角色可能指向不同供应商。“测试连接”同样会向该供应商发送最小 chat completions 请求。若赛题或日志含敏感数据，不得使用云端模式；除非用户明确同意这些按角色数据边界，否则优先本地 Ollama。
- **round4/round5/round6 已实际触发云端数据边界**：三轮 setter / solver-a / solver-b / judge 的提示词、工具调用、工具输出、上下文与题目内容均已由宿主机 Gateway 发送给 DeepSeek API（`https://api.deepseek.com/v1`）；四角色真实模型为 `deepseek-flash`（setter/solver-a/judge）与 `deepseek-v4-pro`（solver-b），配置见 §4.7。API Key 只在宿主侧 `api_key_file`，不入受测 VM、Gateway JSON 或审计。前序 mock 验证仅作接口回归保留。真实云端供应商的数据留存、跨境合规、费用与模型行为未作深入评估；用户需明确接受该数据出境。round4/round5/round6 的 `artifacts/console/api_profiles.json`、`keys/<role>.txt`、`backups/round4-*`、`backups/round5-*`、`backups/round6-*` 保留在本机（如仍存在），须按高敏材料保护。

## 7. 资源规划与实际配置

`infra/lab_plan.py` 的 VM 资源配置（创建脚本按此执行）：

| VM | vCPU | 内存 | 网络 |
|---|---:|---:|---|
| `arena-router` | 2 | 1024 MB | `Arena-Services` + `Arena-Solver-1/2/3` |
| Solver VM（a/b/c） | 2 | 1536 MB | 对应 `Arena-Solver-N` |
| Target VM（a/b/c） | 1 | 768 MB | 对应 `Arena-Solver-N` |
| `arena-setter` | 1 | 1536 MB | `Arena-Services` |
| `arena-judge` | 1 | 1536 MB | `Arena-Services` |

已创建 7 台 VM（未创建 solver-c/target-c）：配置内存合计约 8.5 GB（本次快照中 7 台 VM 均为 Off，不代表同时运行时的实际峰值）。32 GB 宿主能够承载这些轻量 Linux VM；模型推理在宿主 Ollama 上运行，不在 VM 内。未启用 GPU 直通，也未在本地做 3 Solver 完整配置的容量/并发基准。目标配置（1 Setter + 3 Solver + 1 Judge）若全部同时运行，需按资源监控结果调整；本表是实际配置与规划，不是容量测试报告。

## 8. 当前实现状态、已验证结果与限制

### 8.1 组件与环境状态（2027-01-01 复跑/实测）

| 组件/项目 | 状态 |
|---|---|
| `control/` | 已实现；23 项离线测试通过；用于 local_demo 与 round1–round6（round2 失败）的控制面、提交与报告 |
| `gateway/` | 已实现；19 项离线测试通过；本地 `qwen3:8b` 原生工具调用；round4/round5/round6 通过 `model_map` 将 VM 内 `qwen3:8b` 映射到外部 DeepSeek（`deepseek-flash` / `deepseek-v4-pro`）并完成真实调用；各轮 Gateway 审计保存在 `artifacts/rounds/` |
| `agent_runtime/` | 已实现；35 项离线测试通过；用于 Solver/Setter/Judge VM（round3–round6 Judge 生成文字叙述） |
| `challenges/seed-header-gate/` | 已实现；10 项离线测试通过；人工预置的合成 Web 种子题，用于 round1 |
| `infra/` | **61** 项离线测试通过（含 `test_prepare_ai_round.py`、`test_hard_solver.py` 与 hard 规则/防指纹/预算/命令超时测试）；`Setup-LabHost.ps1` 已执行，网络/VM/seed 已创建；AI 编码回合支持 easy/standard/hard（默认 hard）、easy/standard 基础 7 操作、hard 10 候选/6 层/参数化/零提示（见 §4.8）；`hard_solver.py` 为宿主侧参考求解器；已真实运行 round5、round6；隔离探测脚本已存在 |
| `arena_console/` | 已实现；4 项离线测试通过；v0.2.0 当前运行于 `127.0.0.1:8765`；round4/round5/round6 中经它应用四角色真实 DeepSeek 配置（4/4 managed）并完成 VM 端到端；回合详情显示难度标签（round5/round6 显示 hard，round1–4 无字段不显示）；前序 mock 验证保留为接口回归 |
| `deploy/`（`bootstrap/Deploy-CTFArena.ps1`、`scripts/Get-CTFArenaAssets.ps1`、`deploy/`） | 部署准备分阶段编排 MVP；**27** 项 deploy 离线测试通过；Plan/Preflight/Assets/Host/Console 等只读/幂等路径与资产校验已本地实测；未执行真实管理员/重启 Host、未真实冷下载、未用 Deploy 实际建 VM、未在干净机器走完全流程；本轮变更已随 `01c7e9f` 提交推送，CI 通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）（见 §4.9） |
| `scripts/local_demo.py` | 已完成的非隔离联调（`qwen3:8b`，4 步、4950 tokens、约 30 秒、accepted、100 分）；不是隔离回合 |
| Hyper-V / 主机 | Hyper-V 已启用且 `vmms` 运行；`Arena-Services`（Internal，`172.31.10.1/24`）与 `Arena-Solver-1/2/3`（Private）存在，宿主防火墙白名单存在；7 台实验室 VM 已创建，本次实测均为 Off；当前 router/target-a/b 为 round1 实例，setter/solver-a/b/judge 为 round6 实例（round5 旧 VHDX 保留在 `artifacts/rounds/round5/vms/` 但不再挂载） |
| WSL | 可选功能已启用，但运行时/发行版未安装（`wsl` 命令不可用、安装曾超时）；实验室不依赖 WSL。`Check-Readiness.ps1` 现以 Hyper-V 为硬条件、WSL 可选：当前主机默认 `hyperV=true, wsl=false, labReady=true, fullyReady=false, ok=true`，默认 exit 0；`-RequireWsl` 恢复旧语义并 exit 2。`fullyReady=false` 不是实验室阻塞项 |
| 基础镜像 | Azure VHD 因 cloud-init 只使用 Azure 数据源、忽略 cidata 而弃用；通用 Ubuntu 24.04 qcow2 用便携 `qemu-img` 2.3 转为 `artifacts/images/ubuntu-24.04-arena-base.vhdx` 后成功用于 VM |

七组离线测试合计 **179** 项（23 + 19 + 35 + 10 + 61 + 4 + 27），**2027-01-01** 本轮复跑全部通过；deploy 测试为本地权限/只读资产/Plan-Preflight dry-run/CI 契约检查，不运行真实管理员路径。

### 8.2 已执行的隔离回合

**round1 — 人工种子题（不是 AI 设局）**

- 环境：`arena-router`、`arena-solver-a/b`、`arena-target-a/b`（2 Solver + 2 靶机 + 路由器）。
- 题目：`seed-header-gate`，100 分，人工预置。
- 结果：两 Solver 均 accepted，各 100 分；Gateway 用量 `solver-a` 4 次请求/5838 tokens，`solver-b` 4 次请求/5712 tokens。
- 隔离探测：每台 Solver 最终 9/9 项符合预期（范围见 §8.3）。
- 裁判：宿主侧 LLM 调用生成叙述，**不是 Judge VM**（Gateway 记录 judge-ai 1 次/1833 tokens）。
- 报告：`artifacts/rounds/round1/report/report.md`；探测记录：`artifacts/rounds/round1/isolation/`。

**round2 — AI 设局尝试（失败，不计为成功）**

- `arena-setter` VM（`qwen3:8b`，`Arena-Services`）生成 `challenge.json`；首次输出为 YAML 风格映射而非严格 JSON。宿主校验器已改为接受 JSON 或 YAML 映射，并校验字段及编码/解码可逆性。
- 被接受的设计：标题“加密数据的多重编码”，transforms `["hex","base64","rot13"]`，3 条 hints，150 分。
- 失败记录：setter 重试时反复出现 `python -c` 换行错误；`solver-a` 给出文本最终回答但未调用工具；`solver-b` 停滞/空回复；回合关闭为失败尝试，没有 `report/` 目录。
- 证据：`artifacts/rounds/round2/`。该轮不得计为 AI 设局成功或解题成功。

**round3 — 复用 AI 设计（在限制下完成）**

- 复用 round2 中 `arena-setter` VM 生成的 AI 设计；重新签发每 Solver flag/token；本轮未重新运行 setter。
- 为每个 Solver 增加辅助脚本 `/home/arena/work/solve_encoding.py`，并加入强制工具使用的 system prompt 与 `/no_think`。
- `solver-a`：2 次模型调用、2790 tokens，accepted，150 分。
- `solver-b`：首次启动返回空 content、无 tool_calls；操作员在**同一回合、同一组凭据/token 下以新的 cloud-init instance-id 重启 VM 一次**后 accepted；Gateway 审计共 3 次调用/3917 tokens（含失败尝试），150 分。
- 隔离探测：每台 Solver 最终 9/9；独立 `arena-judge` VM（`Arena-Services`）经 `agent_runtime` 基于宿主事实生成裁判叙述，2 次调用/5056 tokens；非人工复核。
- 报告：`artifacts/rounds/round3/report/report.md`；事实：`artifacts/rounds/round3/judge/facts.txt`。

**round4 — 全新 AI 设局 + 真实云端按角色 E2E（已完成；setter 预算超限异常）**

- 角色配置：控制台应用到 round4（4/4 managed）：setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`；provider 为 OpenAI 兼容 `https://api.deepseek.com/v1`，上游为 `console_setter` / `console_solver_a` / `console_solver_b` / `console_judge`，Key 仅在宿主侧 `api_key_file`。VM 内 `ARENA_MODEL` 仍为 `qwen3:8b`，由网关 `model_map` 映射；无上游 Key 进入 VM/配置 JSON/审计。
- 题目：全新 AI 设计《三层封蜡的 Base32 假面》（transforms `["base64","base32","rot13"]`、3 条 hints、150 分），由 `arena-setter` VM 写出合法 `challenge.json`；宿主校验字段/可逆性后部署 fresh flags/ciphertexts/helper（round4 在难度分级加入前运行，属旧 easy 风格，无 `difficulty` 字段）。
- **setter 异常**：预算 40000 tokens / 8 steps / wall 240s；实际 6 步 / 51374 tokens（超出 11374），`agent_result.status=token_budget_exhausted`，无正常 `final_answer`，但在写出合法 `challenge.json` 后由宿主经 SSH 取回并校验，回合继续部署。该超预算异常已如实记录，须修复预算约束/收尾路径。
- 解题：solver-a 2 步 / 2414 tokens / 41.355s，solver-b 2 步 / 2809 tokens / 46.120s；均首次提交 accepted、各 150 分，无重试/无重启；两机使用种子内 `solve_encoding.py`（round4 在难度分级前，属旧 easy 风格模板题，难度低）。两机隔离探针各 9/9。`arena-target-a/b` 沿用 round1，仅用于“本队靶机可达”探测项，不参与本题 flag 校验。
- 裁判：独立 `arena-judge` VM（`Arena-Services`）经 `agent_runtime` 生成 2727 字符裁判叙述，指出 setter 预算异常与低难度；**非人工复核**。`facts.txt` 在 judge 运行前生成，仍写 judge 尚未运行；后续 judge-ai 用量 1 步/4151 tokens 已记录在 Gateway 审计与控制面，报告模板还需固定 judge 用量字段。
- 汇总：Gateway 审计 setter-ai 6/51374、solver-a 2/2414、solver-b 2/2809、judge-ai 1/4151；报告概要为 2 Solver、2 次提交 accepted、共 300 分。Gateway 审计无 API Key；报告/facts/narrative/challenge 文件不含 flag/Bearer/token_sha256/API Key（本更新已扫描）；审计本身仍含提示词/工具调用（含候选 flag 模式），按高敏保存。
- 证据：`artifacts/rounds/round4/report/report.md`、`judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json`。
- 最终状态：7 台 `arena-*` VM 全部 Off；Gateway/Control 与 Ollama 未监听；仅 `arena_console`（v0.2.0，`127.0.0.1:8765`）运行；round1–3 未改动。round4 的 `artifacts/console/api_profiles.json`、`keys/<role>.txt`、`backups/round4-*` 与 `artifacts/rounds/round4/` 仍保留在宿主，属高敏数据。

**round5 — 首次真实 hard 回合（旧规则 4–5 层/7 候选；完成；Judge 认为实际难度仍低于名义等级）**

- **题目与难度**：全新 AI 设计《折痕中的旗标》（150 分；`difficulty=hard`；实际 5 层互异变换 `rot13 → base64 → reverse → base85 → url`，2 条提示），不是复用旧题；Solver 仅获 7 种候选操作菜单与层数范围，实际使用操作集/顺序隐藏，无 `solve_encoding.py` helper。宿主 hard 校验器校验层数/互异性/可逆性，并确认 title/description/hints 未出现实际使用操作名或别名（该校验仅为字符串/别名级，无法阻止语义线索）。
- **角色与数据边界**：四角色经控制台配置为 DeepSeek API（`https://api.deepseek.com/v1`）：setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`；VM 内 cloud-init 仍写 `ARENA_MODEL=qwen3:8b`，由网关 `model_map` 映射；Key 仅在宿主 `api_key_file`，不进入 VM/网关 JSON/审计。所有角色的提示词、工具调用、工具输出与题目内容均发送给外部 DeepSeek（**云端数据已出境**）。
- **设局**：`arena-setter` VM 6 步 / 61446 tokens（prompt 49534、completion 11912），`agent_result.status=final_answer`，在 120000 tokens / 12 步 / 420s 预算内；未出现 round4 式超预算。宿主校验通过后部署 fresh flags/ciphertexts。
- **解题**：solver-b（`deepseek-v4-pro`）4 步 / 9871 tokens，2027-01-01T02:46:23.611Z 首次提交 accepted，150 分，用时 32.320s；solver-a（`deepseek-flash`）3 步 / 8757 tokens，02:46:38.928Z 首次提交 accepted，150 分，用时 47.637s。两者均在各自 600s / 80000 tokens / 8 步预算内，无重试/重启；均未使用 helper，自行编写并运行 Python 枚举脚本。两机隔离探针各 9/9；`arena-router` 与 `arena-target-a/b` 沿用 round1，靶机仅用于“本队靶机可达”探测，不参与本题 flag 校验。
- **裁判**：独立 `arena-judge` VM 经 `agent_runtime` 调 `console_judge → deepseek-flash`，1 步 / 4616 tokens，生成 2778 字符叙述；**非人工复核**。Judge **接受本轮结果**，但指出 hard 实际难度明显低于名义等级：两 Solver 3–4 步内首次解出；描述/提示中的“`%` 后接两位大写 A-F 或数字”“长度是 5 的倍数”“`=` 填充、大小写混用”“最内层字母对称偏移”等几乎逐层给出变换字符集指纹，提示二直接指向 `=` 出现在开头的 base64/reverse 交互现象；虽然校验器确认无操作名/别名，语义线索仍实质泄露层结构。建议改用统计量/结构性线索并引入真实 Web/Pwn/二进制题型。Judge 还指出 VM 内 `qwen3:8b` 标签与实际 DeepSeek 模型不一致，可能干扰审计。judge-ai 1 步 / 4616 tokens 已记录在 Gateway 审计与控制面；`facts.txt` 在 judge 运行前生成仍写其尚未运行，报告模板仍应固定补上 judge 用量。
- **审计与报告**：Gateway 审计 setter-ai 6/61446、solver-a 3/8757、solver-b 4/9871、judge-ai 1/4616，无 API Key；四角色用量已入库。report/facts/narrative/challenge 扫描无 `FLAG{32hex}`、Bearer、`token_sha256` 或 API Key；Gateway 审计仍含提示词/工具调用与候选 flag 模式（高敏）。报告为 2 Solver、2 次提交 accepted、总 300 分。
- **证据**：本地 `artifacts/rounds/round5/{report/report.md,judge/facts.txt,judge/narrative.md,isolation/summary.json}`（完整 `artifacts/` 已 gitignore、仅本地）；公开脱敏摘录镜像见 [报告](evidence/round5/report/report.md)、[事实记录](evidence/round5/judge/facts.txt)、[裁判叙述](evidence/round5/judge/narrative.md)、[隔离汇总](evidence/round5/isolation/summary.json)。
- **最终状态**：7 台 `arena-*` VM 全部 Off；Gateway/Control/Ollama 未监听；仅 `arena_console`（v0.2.0，`127.0.0.1:8765`）运行；round1–4 未改动。round5 后控制台仍保留 `artifacts/console/api_profiles.json`、4 个角色 Key 与 round4/round5 网关备份（高敏）。
- **有效性边界**：**“hard 可解”已在真实模型上验证**（该模板、两个 DeepSeek 模型与本 harness）；**“hard 足够难”未被证明**：Judge 认为实际难度低于名义等级且语义线索泄底。easy/standard 尚未有真实模型回合；题型仍是模板编码谜题，仅 2 个同族 Solver、Judge 非人工、无侧信道/虚拟化逃逸评估。

**round6 — hard 规则加固后首个真实回合（完成；成本显著上升但 Judge 未宣布人类 hard）**

- **题目与规则**：全新 AI 设计《钟楼胶片里的旧影》（150 分；`difficulty=hard`；6 层互异变换
  `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，含 2 个参数化操作、每层非恒等；`hints=[]`；纯氛围故事、无技术
  指纹），不是复用 round5 的题面或变换。Solver 仅获 10 个候选操作及参数范围、6 层范围；操作集合/顺序/参数全部隐藏，无 helper。
  宿主按新 hard 规则校验通过（6 层互异、≥1 参数化、rot13/caesar 互斥、参数范围、提示为空、非恒等、反指纹、可打印 ASCII、逐
  Solver 往返）。
- **角色与数据边界**：控制台应用四角色真实 DeepSeek 配置（4/4 managed）：setter / solver-a / judge = `deepseek-flash`，
  solver-b = `deepseek-v4-pro`；provider `https://api.deepseek.com/v1`；VM 内 cloud-init 仍写 `ARENA_MODEL=qwen3:8b`，由网关
  `model_map` 映射；Key 仅在宿主 `artifacts/console/keys/`（`api_key_file`），不进入 VM/网关 JSON/审计。四角色提示词、工具调用、
  工具输出与题目内容均已发送给外部 DeepSeek（**云端数据已出境**）。
- **设局**：`arena-setter` VM 8 步 / 74,787 tokens（prompt 64,963、completion 9,824）、agent elapsed 39.169s，
  `agent_result.status=final_answer`，在 14 步 / 160,000 tokens / 600s 预算内，无错误；`challenge.json` 经新 hard 规则校验接受。
  **服务以 exit 2 结束是 `agent_runtime` 对“未提交 flag 的 final_answer”的既定返回码，不是失败。**
- **解题**：solver-a（`deepseek-flash`）5 步 / 35,748 tokens（prompt 29,245、completion 6,503），agent 28.495s、自回合开始至
  提交 69.177s，首次提交 accepted，150 分，04:26:38.614Z；自行写分析/搜索脚本，宽搜索看到 `base64` 与 `base64url` 两条路径到
  同一 flag。solver-b（`deepseek-v4-pro`）7 步 / 61,360 tokens（prompt 52,531、completion 8,829），agent 90.152s、至提交
  133.027s，首次 accepted，150 分，04:27:42.464Z；自行写分层分析与 BFS 搜索。两者均无 helper/重试/重启/超时，在 12 步 /
  160,000 tokens / 900s / 单命令 60s 预算内。
- **与 round5 对比**：round5 为 3 步/8,757 tokens/47.637s 与 4 步/9,871 tokens/32.320s；round6 两 Solver 合计 token
  35,748+61,360=97,108，对 round5 合计 18,628 约 **5.2 倍**（solver-a 约 4.1×、solver-b 约 6.2×）；用时约 **1.45×/4.12×**；
  步数 3→5、4→7。仍只有 2 个同族 DeepSeek Solver，且是模板编码题，**样本不足，不能宣称人类 CTF hard 或统计显著**。报告
  solve time 以 round start 到 submission 为准（69.177/133.027s）。
- **裁判**：独立 `arena-judge` VM（`deepseek-flash`）1 步 / 4,868 tokens、生成 3,493 字符叙述、elapsed 9.669s；gateway audit
  1 次/4,868。未提出否决，未观察到运行异常/超时/重试/超预算；认可结果，认为相较 round5 成本显著上升（“可以说明 hard 规则的有效性”），
  但明确样本不足、不能断言人类 hard。建议：去掉故事只保留菜单的对照、3–4 个异构模型族、候选唯一性/无 fallback 门槛、静态反指纹
  量化报告、solver/validator 共享常量、报告预算利用率。**不是人工复核。**
- **事实时序**：`judge/facts.txt` 在 judge 运行前生成，因此 facts 与 judge 叙述中仍有“judge 尚未运行/裁判一次也尚未运行（用量另计）”
  字样；实际 judge 用量为 1 步/4,868 tokens，已记录 control DB/gateway audit/console `gateway_usage`，报告模板仍未把 judge 用量
  单列为字段（[公开证据摘录说明](evidence/README.md) 已加说明）。
- **隔离**：两 Solver 各 9/9（本队靶机:8000、gateway:8080、control:8081、`gateway.arena` 可达；另一队靶机、另一队 Solver SSH、
  宿主 Ollama:11434、宿主 Windows SSH:22、公网 1.1.1.1:443 拒绝）；router nftables forward 默认 drop，放行 solver .20→宿主
  8080/8081 并 SNAT；solver 以非 root 的 `arena` 用户运行；无公网出口/API Key。**操作员探测时经 `arena-router` 建立宿主本机临时
  SSH 端口转发进入私有网段执行只读探测；未改 VM 网络/nft/路由，探测后关闭。Judge 认为这是人工、临时、可追溯的例外通道，建议独立
  审计记录。** `arena-router`、`arena-target-a/b` 沿用 round1，仅作可达性探测，不复用题目内容。
- **报告与证据**：本地 `artifacts/rounds/round6/report/{report.md,report.json}`（完整 `artifacts/` 仅本地、gitignored）；脱敏摘录见
  [报告](evidence/round6/report/report.md)、[事实记录](evidence/round6/judge/facts.txt)、[裁判叙述](evidence/round6/judge/narrative.md)、
  [隔离汇总](evidence/round6/isolation/summary.json)（`docs/evidence/round6/`，本轮新增并已提交；亦见
  [公开证据摘录说明](evidence/README.md)）。排行榜时间 69.177/133.027s、tokens 35,748/61,360、steps 5/7；2 提交 accepted，300 分。
- **结束状态与有效性边界**：gateway/control/Ollama 已停；7 台 `arena-*` VM 全部 Off（router/target-a/b 仍为 round1 实例；setter/solver-a/b/judge 为 round6 重建实例，round5 旧 VHDX 保留在 `artifacts/rounds/round5/vms/` 但不再挂载）；仅 console v0.2.0（`127.0.0.1:8765`）
  运行；round1–5 未改动。**结论口径：round5 Judge 说“hard 实际偏易”；round6 工程上修复了指纹泄露并把成本显著抬高，但 Judge
  未宣布“已达到正常偏难”，只给出样本/题型限制与后续实验建议。不得写成已证明 hard。** 题型仍是模板编码题，仅 2 个同族 Solver，
  Judge 非人工，无侧信道/虚拟化逃逸评估。

历史 round1–3 与 local_demo 均使用 `qwen3:8b` 单一本地模型；round4 是首次在运行中的隔离 VM 上用真实云端 DeepSeek API 完成按角色 E2E，round5 再次完成并首次验证 hard（旧规则），round6 在 hard 加固后再次完成；round1–3 的网关配置、报告或用量未改动。前序 mock 验证保留为接口/回归验证。**round1–4 均在难度分级（easy/standard/hard，默认 hard）加入前生成且均无 `difficulty` 字段/文件：round1 是人工 Web 种子题，round2 是失败的 AI 编码尝试，round3/round4 是旧 easy 风格（2–3 层 + helper）；它们不能作为 hard 验证。round5 是首个带 `difficulty=hard` 且真实运行 hard 模式的回合（当时 4–5 层/7 候选），round6 是加固后首个真实 hard 回合（6 层/10 候选）；easy/standard 仍仅离线测试。**

### 8.3 已实测的隔离范围

round1、round3、round4、round5、round6 中，`infra/solver_isolation_check.py` 在每台 Solver VM 内完成 9 项检查，最终均全部符合预期：

- **允许**：本队靶机 `:8000`、Gateway `172.31.10.1:8080`、Control `172.31.10.1:8081`、`gateway.arena:8080` 别名；
- **拒绝**：另一队靶机 `:8000`、另一队 Solver SSH `:22`、宿主 Ollama `172.31.10.1:11434`、宿主 Windows SSH `:22`、公网 `1.1.1.1:443`。

这只能证明该**特定网络可达性范围**；它不等于对虚拟化逃逸、CPU/内存侧信道、设备与共享通道、资源耗尽攻击、提示注入或全部威胁清单的深度评估。尚未进行人工安全审查/红队测试或人类裁判复核。round6 探测期间操作员经 `arena-router` 建立宿主本机临时 SSH 端口转发进入私有网段执行只读探测；未改 VM 网络/nft/路由，探测后关闭；Judge 认定其为人工、临时、可追溯的例外通道并建议独立审计记录。该通道不改变 9/9 网络验收结论，但应作为审计边界在每轮报告中记录。

### 8.4 已知限制与未完成项

- **题目复杂度与难度分级**：round3/round4 是难度分级前的旧 easy 风格模板编码谜题并下发 `solve_encoding.py`；round4 仍只需枚举 3! 次序，两个 Solver 均 2 步完成。easy/standard/hard（默认 hard；easy 2–3 层 + 公开操作集 + helper；standard 3–4 层 + 公开操作集、无 helper；hard **恰好 6 层、10 候选、至少 1 个参数化、零提示、反指纹**）已实现并由 infra 61 项测试覆盖。**round5 是首次真实 hard（旧规则 4–5 层/7 候选）**：无 helper、隐藏操作集/顺序，两个 Solver 3–4 步内首次解出；Judge 认为实际难度明显低于名义等级、结构指纹泄底。**round6 是 hard 加固后首个真实回合**：6 层/10 候选/参数化/零提示，两个 Solver 5/7 步内首次解出，token 合计约为 round5 的 5.2 倍、用时 1.45×/4.12×、步数 +2/+3；Judge 认可成本显著上升、工程上修复了指纹泄露，但**未宣布“已达到正常偏难”，并明确样本不足、不能断言人类 CTF hard**。**“hard 可解”已验证，“hard 足够难”仍未证明。** 仍需多模型族/更多 Solver 与去故事化对照校准，并引入真实 Web/Pwn/二进制题型；easy/standard 仍仅离线测试，round1–4 无 difficulty 字段/文件、不能作为 hard 验证。
- **设局复用与全新设局**：round3 沿用 round2 的 AI 设计，并非新的 AI 设局成功；round2 的 YAML 输出与重试失败仍未在 setter 端解决；round2→round3 同时改动 harness（辅助脚本、强制工具 prompt、`/no_think`），不是清洁的模型能力对照实验。round4、round5 与 round6 则是全新的 AI 设计；round4 出现 setter token 预算超限异常（见下一条），round5 在旧 hard 预算内以 `final_answer` 完成，round6 在新 hard 预算内 8 步 / 74,787 tokens、`final_answer` 完成；题型仍为模板编码谜题。
- **setter 预算超限（round4 历史异常）**：当时默认预算为 40000 tokens / 8 steps / wall 240s；实际 6 步 / 51374 tokens（超出 11374），状态为 `token_budget_exhausted`，无正常 `final_answer`；因已写出合法 `challenge.json`，宿主经 SSH 取回并校验后继续部署。必须如实记录并修复预算约束/收尾路径，不能将其视为正常完成样本或隐去。新难度分级已把默认设局预算调整为 8/40000/240、10/80000/300、**14/160000/600**（steps/tokens/wall；round5 当时使用旧的 hard 12/120000/420），可用 CLI 覆写，并同步 control DB、gateway、`round_secrets`、manifests、VM seed 与 Solver 预算；round5 与 round6 的 setter 均在各自预算内以 `final_answer` 完成（round6：8 步 / 74,787 tokens / 39.169s），但**单次响应内的 token 超限仍不是硬截断**，仍需强制收尾/落盘约束。
- **难度分级/泄漏校验的边界（2027-01-01；round5 首次真实验证，round6 hard 加固）**：hard 校验器按词法/模式检查：10 候选、6 层互异、≥1 参数化、参数范围、rot13/caesar 互斥、`hints=[]`、非恒等、逐 Solver 往返、可打印 ASCII，以及 title/description/hints 的反指纹（全部 10 操作名/别名含诱饵、结构指纹词/符号、层数/顺序模式、参数线索、参数语法、字面 FLAG）。它不是“无任何语义泄漏”的形式化证明，也不是实际解题难度的保证。难度/预算/命令超时写入 `difficulty.txt`、metadata、`round_secrets`、manifests/design 与 VM env；deploy 读取 `difficulty.txt` 且可选 `--difficulty` 必须一致；仅 easy 生成 helper。离线测试与 round6 已验证规则可执行且题面无技术指纹，但 round6 Judge 仍只认可成本上升、未宣布达到人类 hard，并给出样本/题型限制与后续实验建议；参考求解器只证明可解性与无歧义。round5 旧产物不按新规则重验；easy/standard 尚未真实运行。
- **运维重试（round3）**：solver-b 因首次空回复被运维重启一次；同一回合、同一组凭据/token 下重新生成 cloud-init instance-id；失败调用的 tokens 已计入其用量，不是额外 Solver。round4/round5/round6 两 Solver 无重试/重启。
- **裁判**：round1 为宿主侧 LLM 调用；round3–round6 为独立 `arena-judge` VM 经 `agent_runtime` 对宿主事实生成文本叙述，未经过人工复核/签署，不能替代独立审计。round4 叙述 2727 字符，指出 setter 预算异常与低难度；round5 叙述 2778 字符，接受结果但指出旧 hard 实际难度仍低于名义等级（题面/提示结构指纹泄底），并提醒 VM 模型标签与实际 DeepSeek 模型不一致可能妨碍审计；round6 叙述 3,493 字符，未否决、认可结果，认为相较 round5 成本显著上升（“可以说明 hard 规则的有效性”），但明确样本不足、不能断言人类 CTF hard，并建议去故事化对照、异构模型族、唯一候选门槛、静态反指纹量化、共享常量与预算利用率。三轮均非人工复核。round4 judge-ai 1 步/4151 tokens、round5 1 步/4616 tokens、round6 1 步/4,868 tokens 均已记录在 Gateway 审计与控制面；三轮 `facts.txt` 都在 judge 运行前生成仍写其尚未运行，报告模板应固定补上 judge 用量字段（round6 已记录在 control DB/gateway audit/console `gateway_usage`）。
- **隔离验收范围**：round1/round3/round4/round5/round6 网络探测均 9/9 通过，但未做侧信道/虚拟化逃逸深度评估，未完成 `threat-model.md` 第 5 节的全部项目，也未做资源/容量压力测试或人工红队测试。round6 操作员经 `arena-router` 建立宿主本机临时 SSH 端口转发做只读探测（未改 VM 网络/nft/路由，探测后关闭）；Judge 认为这是人工、临时、可追溯的例外通道，建议独立审计记录；该人工通道应在报告中如实披露。
- **虚拟互联网**：完整的内部虚拟互联网（独立内部 DNS/CA、Web/邮件/认证等服务区）尚未实现/部署；当前实际存在的是 Host Gateway/Control、宿主 Ollama、router nftables/SNAT、Solver/靶机网络以及 round-specific 靶题服务（round1 的 `seed-header-gate`、round3–round6 的编码题）。不要把“虚拟互联网”列为已验证能力。
- **WSL**：功能已启用但运行时未装；实验不依赖 WSL。`Check-Readiness.ps1` 现以 Hyper-V 为硬条件、WSL 可选：当前主机默认 `labReady=true`、`fullyReady=false`、`ok=true`，默认 exit 0；`-RequireWsl` 恢复旧语义并 exit 2。`fullyReady=false` 不再表示实验室不可用，但仍应如实记录 WSL 未安装。
- **AI 设局格式**：宿主校验器接受 JSON/YAML 映射，并按难度校验层数、提示数量/长度、编码/解码可逆性、非恒等与 hard 反指纹；round5 通过旧规则校验但题面/提示仍以结构指纹泄底，round6 通过新规则且题面为纯氛围故事、`hints=[]`，但反指纹仍是词法/模式级，不等于语义级证明。Judge 对 round6 只认可成本上升、未宣布难度已校准。目前 AI 题型仍受模板（编码谜题）约束，不能泛化为任意挑战生成。
- **按角色模型配置与真实云端 E2E（round4/round5/round6）**：控制台四角色配置 + 网关 `model_map` 已在 round4、round5、round6 的运行中隔离 VM 上完成真实 DeepSeek API 端到端：setter/solver-a/judge=`deepseek-flash`，solver-b=`deepseek-v4-pro`（`https://api.deepseek.com/v1`、`console_*` 独立上游、宿主 `api_key_file`），VM 仍发 `qwen3:8b` 由 `model_map` 映射；前序临时回合 + 四个 mock 上游验证保留为接口回归。限制：仅 2 Solver；round4 当时为难度分级前的模板题 + 辅助脚本；round5 为旧 hard 规则、Judge 认为偏易且语义泄底；round6 修复指纹泄露并显著抬升成本，但 Judge 未宣布达到人类 hard、样本不足；Judge 非人工；round4 setter 预算超限为历史异常，round5/round6 预算内 `final_answer`，但单次响应 token 超限仍非硬截断；工具调用仅在当前 harness 对 `qwen3:8b`、`deepseek-flash`、`deepseek-v4-pro` 验证（非广泛保证）；连接测试只验证基础 Chat Completions；设局者需合法 `challenge.json`，Judge 为文本输出；固定四角色、未管理 team 不改写、旧 `console_*` 上游清理规则沿用；应用后需重启网关、无需重建 VM；仍不是满配 3 Solver/高难度评测；easy/standard 尚未真实运行。VM 模型标签与实际 DeepSeek 模型不一致，Judge 提醒可能妨碍审计。
- **云端数据已出境（round4/round5/round6）**：四角色的提示词、工具输出、上下文与题目内容已分别在 round4、round5 与 round6 实际经宿主 Gateway 发送给 DeepSeek API；尚未评估供应商数据留存、跨境/合规或滥用风险；mock 验证不能替代该数据边界声明。
- **控制台安全边界**：仅绑定 `127.0.0.1:8765`，无登录鉴权；round4/round5/round6 后 `artifacts/console/api_profiles.json`、`keys/<role>.txt`（4 个角色明文 API Key）与 `backups/round4-*`、`backups/round5-*`、`backups/round6-*` 仍可能保留在本机（另可能残留旧 `api_profile.json`/`api_key.txt`）；依赖本机用户目录权限与 `artifacts/` 的 gitignore；`测试连接`会让后端向用户填写的任意 URL 发起 HTTP(S) 请求。不得把它暴露到网络、对不可信用户开放或填入不可信 URL；尚未实现登录鉴权、DPAPI/凭据管理器等强化。部署脚本也不保存/询问 Key、不自动提权/重启、不删除/重建 VM、不杀现有健康控制台进程。
- **重跑前提**：当前 7 台实验室 VM 均为 Off（router/target-a/b 为 round1 实例；setter/solver-a/b/judge 为 round6 重建实例）；宿主机 Gateway/Control 的 8080/8081 与 Ollama 11434 均未监听，仅 `arena_console`（v0.2.0）监听 `127.0.0.1:8765`；重跑需启动宿主服务（本地模型用 Ollama，round4/round5/round6 角色配置用外部 DeepSeek API/密钥）与相关 VM，并保护 `artifacts/rounds/round4/`、`artifacts/rounds/round5/`、`artifacts/rounds/round6/`、`artifacts/console/keys/`、`api_profiles.json` 与备份。**同名 VM 会被下一轮替换**：复用固定 VM 名时需先删除旧 VM 对象，再按新 round 的 manifest/seed 重建；历史 VHDX 保留在原 round 的 `vms/` 目录但不再挂载。部署准备可用 `bootstrap/Deploy-CTFArena.ps1` 的 Plan/Preflight/Assets/Console 等阶段辅助，但它不启动网关/控制面/Ollama 或回合流程（见 §4.9）。
- **部署编排 MVP 的边界与残余风险（2027-01-01）**：已实现 `bootstrap/Deploy-CTFArena.ps1` + `scripts/Get-CTFArenaAssets.ps1` +
  `deploy/deploy.config.json` 的分阶段编排，并完成 Plan/Preflight/Assets/Host/Console 的本地只读或幂等验证、资产哈希核对与小 qcow2
  沙箱转换验证、27 项 deploy 测试。**未验证**：真实管理员/重启 Host、真实冷下载约 580 MB、由 Deploy 真正创建 VM、干净机器上的
  完整部署；CI 已更新并随本轮提交推送通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）。脚本不保存/询问密码或 API Key，不自动提权/重启（除显式
  `-AllowReboot`），不删除/重建 VM，不杀健康控制台进程，不启动 Gateway/Control/Ollama/回合流程。资产固定为 Ubuntu 24.04
  `release-20261213`（qcow2 SHA-256 `ce8aacfc…`，607,870,464 B）与 `qemu-img` 2.3.0（zip `8dc1c69d…`，exe `0021c726…`）；
  VHDX 逐字节哈希默认不 pin（头非确定性），默认 pin 漂移硬失败，只有 `-SkipHashUpdate` 接受同源 manifest 漂移并记录。仓库已公开（Public）并发布 v0.1.0 Release（仅源码与文档）；资产/镜像/模型不分发。**结论：已实现分阶段编排 MVP；完全无人值守仍不现实。**
- **临时 SSH 端口转发的审计边界（round6）**：操作员探测时经 `arena-router` 建立宿主本机临时 SSH 端口转发进入私有网段执行只读
  探测；未改 VM 网络/nft/路由，探测后关闭。Judge 认为这是人工、临时、可追溯的例外通道并建议独立审计记录。残余风险：该通道在
  存在期间可绕过“无宿主直达 VM”的常规假设；必须由受信操作员执行、记录时间/命令/目的、用后关闭，并在报告中披露；不得把它
  当作自动化解题或常规运维路径。隔离 9/9 结论仍只覆盖 9 项网络探针。

任何状态更新应同时以产物为准并与根 `README.md` 同步；不要把尚未验证的项目写成已可用。

## 9. 相关文档

- [赛制和角色规则](game-rules.md)
- [威胁模型与隔离验收](threat-model.md)
- [运行手册](runbook.md)
- [GitHub 发布与一键部署现状](github-oneclick-deployment.md)
- [公开证据摘录说明](evidence/README.md)
