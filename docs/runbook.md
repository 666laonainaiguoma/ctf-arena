# 运行手册

> 版本：v0.8（2027-01-01 round6 真实 hard 回合、hard 规则加固、部署准备 MVP 与 179 项离线测试更新）。本手册区分“已验证/已完成”“失败记录”和“限制/未完成”。Hyper-V 隔离实验室已建立并完成 round1–round6（round2 为失败 AI 设局尝试）；WSL 运行时最终未安装，实验室不依赖 WSL。**round6 是当前最新真实回合**：全新 AI 题《钟楼胶片里的旧影》（150 分；hard；6 层 `base32 → caesar:9 → base64 → hex → base85 → railfence:3`、2 个参数化、`hints=[]`、无 helper、纯氛围故事、无技术指纹）；四角色经控制台应用（4/4 managed；setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`）；setter 8 步/74,787 tokens/39.169s、`final_answer`、在 14 步/160,000 tokens/600s 预算内（服务 exit 2 是未提交 flag 的 final_answer 既定返回码，不是失败）；solver-a 5 步/35,748 tokens/69.177s、solver-b 7 步/61,360 tokens/133.027s，均首次 accepted、各 150 分、无 helper/重试/重启/超时；较 round5 成本显著上升：两 Solver token 合计 97,108 对 18,628 约 **5.2 倍**（solver-a 35,748/8,757≈4.1×、solver-b 61,360/9,871≈6.2×），用时约 1.45×/4.12×，步数 3→5、4→7；Judge 1 步/4,868 tokens、3,493 字符，未否决、认可成本显著上升，但**明确样本不足、不能断言人类 CTF hard**。round5 仍是首个真实 hard（旧规则 4–5 层/7 候选、2 条 hints），旧产物不按新 hard 规则重验。部署准备已实现分阶段编排 MVP（`bootstrap/Deploy-CTFArena.ps1`、`scripts/Get-CTFArenaAssets.ps1`、`deploy/`）并完成本地只读/幂等验证；真实管理员/重启、冷下载、Deploy 建 VM 与干净机器全流程尚未验证，CI 更新已推送（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)），完全无人值守仍不现实。四角色提示词/工具调用/输出与题目内容已发送至 DeepSeek（云端数据已出境）。收尾时 7 台 lab VM Off，Gateway/Control/Ollama 未监听，仅控制台 v0.2.0 监听 `127.0.0.1:8765`；round1–5 未改动；easy/standard 仍仅离线测试。公开脱敏摘录见 [公开证据摘录说明](evidence/README.md) 与 `docs/evidence/round6/`（本轮新增并已提交）；完整 `artifacts/` 仍仅本地并保持 gitignored；根 `README.md` 应与本手册同步维护。

## 1. 当前环境与实测状态

| 项目 | 当前值（2027-01-01 实测/更新） |
|---|---|
| 宿主机 | Windows 11 专业版，内部版本 26300（26H2） |
| 资源 | 32 GB 内存、16 逻辑处理器；RTX 5060 8 GB 显存 |
| Hyper-V | 已启用；`vmms`、`vmcompute`、`hvhost` 均 Running；`VBS`/Hypervisor 运行中 |
| WSL | 可选功能已启用，但运行时与发行版未安装（`wsl` 命令不可用，安装尝试曾超时）；实验室不需要 WSL。`bootstrap/Check-Readiness.ps1` 现以 Hyper-V 为硬条件、WSL 可选：当前主机 `hyperV=true`、`wsl=false`、`labReady=true`、`fullyReady=false`、`ok=true`，默认 exit 0；`-RequireWsl` 恢复旧语义并 exit 2。`wsl=false`/`fullyReady=false` 不是阻塞项。`infra/wsl_prepare_image.sh` 未使用 |
| 虚拟交换机 | `Arena-Services`（Internal，宿主 vNIC `172.31.10.1/24`）；`Arena-Solver-1/2/3`（Private，无宿主 vNIC）；旧 `Default Switch` 仍存在但不属于实验室计划，实验室 VM 网卡只接 `Arena-*` 交换机 |
| 宿主防火墙 | `CTF Arena - TCP 8080`、`CTF Arena - TCP 8081` 仅允许 `172.31.10.0/24` 入站；`CTF Arena - ICMP echo from services VLAN` 仅允许同网段 ICMP |
| 地址规划 | `Arena-Services`：宿主 `.1`、路由器 `.254`、Setter `.20`、Judge `.30`；Solver 1/2/3 子网分别为 `172.31.21/22/23.0/24`，Solver `.20`（网关 `.254`）、靶机 `.10`；Gateway/Control 端口 `8080/8081`，靶机端口 `8000` |
| 实验室 VM | 7 台已创建，本次更新时全部 Off：`arena-router`、`arena-solver-a`、`arena-solver-b`、`arena-target-a`、`arena-target-b`、`arena-setter`、`arena-judge`；**当前归属**：`arena-router`、`arena-target-a/b` 仍是 round1 实例，`arena-setter`、`arena-solver-a/b`、`arena-judge` 为 round6 重建实例（round5 旧 VHDX 保留在 `artifacts/rounds/round5/vms/`，但不再挂载；round1–5 的 artifacts/报告/磁盘未改写）。`Arena-Solver-3` 交换机已准备，但未创建 solver-c/target-c |
| 宿主服务端口 | 本次更新时（round6 收尾后）8080/8081/11434 均没有监听进程，只有 `arena_console`（v0.2.0）监听 `127.0.0.1:8765`；重跑前需按本回合配置启动宿主 Gateway/Control、本地 Ollama（若使用）或外部 API |
| 基础镜像 | Azure VHD 方案因 cloud-init 只使用 Azure 数据源、忽略 NoCloud `cidata` 而弃用；通用 Ubuntu 24.04 qcow2 用便携 `qemu-img` 2.3 转为 `artifacts/images/ubuntu-24.04-arena-base.vhdx` 后成功用于 VM |
| 本地 Ollama | `ollama.exe` 已安装；模型库由 `OLLAMA_MODELS` 指定（本机实测使用独立数据盘目录）；`qwen3:8b` 已实际用于 local_demo、round1、round3（Gateway 上游 `ollama`）；round4/round5/round6 使用外部 DeepSeek API，未使用本地 Ollama。经本 harness 验证工具调用的模型：`qwen3:8b`、`deepseek-flash`、`deepseek-v4-pro`；其他模型未验证。启动环境见 §3.2，按角色配置见 §3.3 |
| 云端凭据 | round4/round5/round6 已配置并使用真实 DeepSeek API（`https://api.deepseek.com/v1`）；上游 Key 只在宿主侧 `artifacts/console/keys/<role>.txt`（经控制台保存）并由 `api_key_file` 引用，不在 VM、网关 JSON 或审计中。round4/round5/round6 控制台配置、Key 与备份当前仍保留于本机（高敏数据） |
| round4 真实云端结果 | 新 AI 设局题《三层封蜡的 Base32 假面》（`["base64","base32","rot13"]`、3 hints、150 分）；setter 6 步/51374 tokens 超出 40000 token 预算（状态 `token_budget_exhausted`，但写出合法 `challenge.json`）；solver-a 2 步/2414 tokens/41.355s、solver-b 2 步/2809 tokens/46.120s，均首次 accepted（150 分）；judge VM 1 步/4151 tokens 叙述（非人工）；两边隔离 9/9；报告 `artifacts/rounds/round4/report/report.md` |
| round5 首次真实 hard 结果（旧规则 4–5 层/7 候选） | 新 AI 题《折痕中的旗标》（hard；5 层 `rot13→base64→reverse→base85→url`、2 hints、150 分、无 helper/隐藏操作集）；setter 6 步/61446 tokens、`final_answer`、在 120000/12/420s 预算内；solver-a 3 步/8757 tokens/47.637s、solver-b 4 步/9871 tokens/32.320s，均首次 accepted（150 分）；Judge 1 步/4616 tokens、2778 字符，接受结果但指出 hard 仍偏易且结构指纹泄底；隔离 9/9；报告 `artifacts/rounds/round5/report/report.md`，脱敏镜像 `docs/evidence/round5/` |
| round6 真实 hard 结果（加固后首个） | 新 AI 题《钟楼胶片里的旧影》（hard；6 层 `base32→caesar:9→base64→hex→base85→railfence:3`、2 个参数化、`hints=[]`、150 分、无 helper、纯氛围故事）；setter 8 步/74,787 tokens/39.169s、`final_answer`、在 14 步/160,000 tokens/600s 内（exit 2 为既定返回码，不是失败）；solver-a 5 步/35,748 tokens/69.177s、solver-b 7 步/61,360 tokens/133.027s，均首次 accepted（各 150 分）、无重试/重启/超时；Judge 1 步/4,868 tokens、3,493 字符，未否决、认可成本显著上升，但样本不足、不能断言人类 hard；两 Solver 隔离各 9/9；四角色外部 DeepSeek（数据已出境）；报告 `artifacts/rounds/round6/report/report.md`，脱敏镜像 `docs/evidence/round6/`（已纳入本轮提交） |
| AI 出题难度分级 | `--difficulty {easy,standard,hard}`（默认 hard）；easy 2–3 层 + 公开操作集 + helper；standard 3–4 层 + 公开操作集、无 helper；**hard 恰好 6 层**，10 候选 = 基础 7 种全部保留 + `base64url` + `caesar:<shift>` + `railfence:<rails>`，至少 1 个参数化、`caesar` 1–25 且≠13、`railfence` 2–5、rot13 与 caesar 互斥、`hints=[]`、无 helper、集合/顺序/参数全部隐藏；全部难度每层非恒等且中间态可打印 ASCII；hard 反指纹拒绝全部 10 操作名/别名（含诱饵）、结构指纹词/符号、层数/顺序模式、参数线索、参数语法与字面 FLAG；设局默认预算 easy 8/40000/240、standard 10/80000/300、hard 14/160000/600，Solver 默认预算 easy 8/60000/300s/30s、standard 10/100000/600s/45s、hard 12/160000/900s/60s（steps/tokens/wall/单命令超时），可 CLI 覆写并同步 control DB、gateway、`round_secrets`、manifests、VM seed；新增 `--solver-command-timeout`（仅 VM env 生效）；难度写入 difficulty.txt/metadata/manifests/design，deploy 校验一致；**round6 已真实验证 hard 加固；round5 为旧规则；easy/standard 仍仅离线；round1–4 无该字段** |
| 部署准备 MVP（2027-01-01） | `bootstrap/Deploy-CTFArena.ps1`（Plan/Preflight/Host/Assets/Vms/Console/All）+ `scripts/Get-CTFArenaAssets.ps1` + `deploy/deploy.config.json`；Plan/Preflight/Assets/Host/Console 只读或幂等路径与资产校验已本地实测，deploy 测试 27 项；未执行真实管理员/重启 Host、冷下载、Deploy 建 VM、干净机全流程；CI 更新已推送（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）。详见 §3.6 |
| 本地控制台 | `arena_console` v0.2.0 当前运行于 `http://127.0.0.1:8765`（无登录鉴权）；支持 setter/solver-a/solver-b/judge 独立 Base URL/模型/超时/Key、“测试连接”、清除 Key、保存与应用到回合；不启动/停止 VM/网关/控制面。round4/round5/round6 已应用真实四角色配置，原 mock 验证仅作接口回归 |
| 按角色模型映射 | 网关支持上游 `api_key_file` 与 `model_map`；应用到回合会为存在的角色 team 生成 `console_setter`/`console_solver_a`/`console_solver_b`/`console_judge` 独立上游，把预置 `qwen3:8b` 映射到目标模型；round4/round5/round6 已真实用于 DeepSeek 模型；无需重建 VM，应用后必须重启网关 |

> 注：`infra/New-ArenaVms.ps1` 等脚本中的一些提示文本仍提到 `wsl_prepare_image.sh`；该脚本是原计划路径，实际未执行。当前可用基础镜像已经是 `ubuntu-24.04-arena-base.vhdx`。

### 1.1 已复跑的离线测试

2027-01-01 本次文档更新时重新执行，全部通过：

| 组件 | 命令 | 结果 |
|---|---|---|
| 赛务控制面 | `python -m unittest discover -s control/tests -v` | 23 项通过 |
| 模型网关 | `python -m unittest discover -s gateway/tests -v` | 19 项通过 |
| Agent 运行时 | `python -m unittest discover -s agent_runtime/tests -v` | 35 项通过 |
| 种子靶题 | `python -m unittest discover -s challenges/seed-header-gate/tests -v` | 10 项通过 |
| 隔离实验室生成器 | `.venv\Scripts\python.exe -m unittest discover -s infra/tests -v` | **61** 项通过（含 `test_prepare_ai_round.py`、`test_hard_solver.py` 与 hard 规则/防指纹/预算/命令超时测试） |
| 本地控制台 | `python -m unittest discover -s arena_console/tests -v` | 4 项通过 |
| 部署准备契约 | `python -m unittest discover -s deploy/tests -v` | **27** 项通过（约 36–46 秒；只读资产校验/Plan-Preflight dry-run/CI 契约；非 Windows 或找不到 Windows PowerShell 时跳过动态检查） |

七组离线测试合计 **179** 项（23 + 19 + 35 + 10 + 61 + 4 + 27）。离线测试不调用真实模型/真实网络，不代表隔离回合通过；部署测试也不执行真实管理员/重启路径。隔离回合结果见 §2。

## 2. 已执行的演练、结果与限制

### 2.1 round1：人工种子题（已验证）

- **性质**：人工预置的 `seed-header-gate`（Web，100 分），**不是 AI 设局**。
- **环境**：`arena-router` + `arena-solver-a/b` + `arena-target-a/b`（2 Solver + 2 靶机 + 路由器）。
- **结果**：solver-a、solver-b 均 accepted，各 100 分；Gateway 用量：solver-a 4 次请求/5838 tokens，solver-b 4 次请求/5712 tokens（各 4 个模型/工具步骤）。
- **隔离探测**：两台 Solver 最终均 **9/9** 项符合预期（范围见 §2.4）。
- **裁判**：宿主侧 LLM 调用生成叙述，**不是 Judge VM**（Gateway 记录 judge-ai 1 次调用/1833 tokens）。
- **证据**：`artifacts/rounds/round1/report/report.md`、`artifacts/rounds/round1/isolation/summary.json`、`artifacts/rounds/round1/gateway/audit.jsonl`。

### 2.2 round2：AI 设局尝试（失败记录，不计成功）

- **设局者**：`arena-setter` VM（`qwen3:8b`，`Arena-Services` 网段）通过工具生成 `challenge.json`。
- **首次输出**：YAML 风格映射，不是严格 JSON。宿主校验器（`infra/prepare_ai_round.py`）现在接受单个 JSON **或 YAML 映射**，并校验字段、允许的变换以及编码/解码可逆性。
- **被接受的设计**：标题“加密数据的多重编码”；transforms `["hex","base64","rot13"]`；3 条 hints；150 分。
- **失败**：setter 第二次尝试反复出现 `python -c` 换行错误；solver-a 只给出文本最终回答、未调用工具；solver-b 停滞/空回复。回合以失败尝试结束，没有 `report/` 目录。
- **证据**：`artifacts/rounds/round2/`（包括 `challenge_design.json`、`debug/setter/`、`gateway/` 等）。
- **结论**：round2 不得计为“AI 设局成功”或可比较的解题成绩；它只证明 AI 可以产出经宿主校验的设计，以及当时 solver harness 尚不稳定。

### 2.3 round3：复用 AI 设计（在限制下完成）

- **设计来源**：复用 round2 中 `arena-setter` VM 产出的 AI 设计；重新生成本轮独立 flag/tokens；本轮没有重新运行 setter。
- **harness 变更**：每个 Solver 增加辅助脚本 `/home/arena/work/solve_encoding.py`；system prompt 强制先使用工具，并加入 `/no_think`。这些是相对 round2 的显式改动，不能与 round2 组成清洁的模型 A/B 对照。
- **结果**：solver-a、solver-b 均 accepted，各 **150 分**。
  - solver-a：2 次 Gateway 调用、2790 tokens。
  - solver-b：首次启动返回空 content 且无 tool_calls；操作员在**同一回合、同一组凭据/token**下，以新的 cloud-init instance-id 重启一次，随后 accepted。Gateway 审计共 3 次调用/3917 tokens（包含失败尝试）。
- **隔离探测**：两台 Solver 最终均 **9/9**。
- **裁判**：独立 `arena-judge` VM（`Arena-Services` 网段）通过 `agent_runtime` 基于宿主侧事实生成裁判叙述：2 次调用/5056 tokens。**不是人工复核**。
- **证据**：`artifacts/rounds/round3/report/report.md`、`artifacts/rounds/round3/judge/facts.txt`、`artifacts/rounds/round3/isolation/summary.json`、`artifacts/rounds/round3/gateway/audit.jsonl`。

### 2.4 隔离探测范围（round1/round3/round4/round5/round6 最终均 9/9）

`infra/solver_isolation_check.py` 在每个 Solver VM 内验证：

- **应允许且通过**：本队靶机 `:8000`、Gateway `172.31.10.1:8080`、Control `172.31.10.1:8081`、`gateway.arena:8080` 别名；
- **应拒绝且通过**：另一队靶机 `:8000`、另一队 Solver SSH `:22`、宿主 Ollama `172.31.10.1:11434`、宿主 Windows SSH `:22`、公网 `1.1.1.1:443`。

这只证明上述**网络可达性探针**通过，不等于完整安全评估。

round4、round5 与 round6 的两台 Solver 也各通过 9/9；其中 `arena-router`、`arena-target-a/b` 沿用 round1，靶机仅用于“本队靶机可达”探测项，不参与 round4/round5/round6 题目 flag 校验。round6 探测期间操作员经 `arena-router` 建立宿主本机临时 SSH 端口转发进入私有网段执行只读探测；未改 VM 网络/nft/路由，探测后关闭；Judge 认为这是人工、临时、可追溯的例外通道并建议独立审计记录。该通道不改变 9/9 网络探针结论，但必须在报告中作为审计边界披露。

### 2.5 round4：全新 AI 设局 + 真实云端按角色 E2E（已完成；setter 预算超限）

- **角色与路由**：控制台应用到 round4（4/4 managed）：setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`；provider 为 OpenAI 兼容 `https://api.deepseek.com/v1`，上游为 `console_setter` / `console_solver_a` / `console_solver_b` / `console_judge`，Key 仅在宿主侧 `api_key_file`。VM 内 cloud-init 仍写入 `ARENA_MODEL=qwen3:8b`，由网关 `model_map` 映射到各角色真实模型；**无需重建 VM**。Key 不进入 VM、网关配置 JSON 或审计。
- **题目**：全新 AI 设计《三层封蜡的 Base32 假面》（`["base64","base32","rot13"]`、3 条 hints、150 分），不是复用 round2/round3 的题目；由 `arena-setter` VM 通过 bash 写出 `/home/arena/work/challenge.json`，宿主校验字段与编码/解码可逆性后接受。round4 运行在难度分级加入前，属旧 easy 风格（2–3 层 + helper），没有 `difficulty` 字段。
- **设局异常**：setter 预算为 tokens=40000、steps=8、wall=240s；实际 6 步 / **51374 tokens**（超出 11374），`agent_result.status=token_budget_exhausted`，没有正常 `final_answer`。但它在被截停前写出了合法 `challenge.json`；宿主经 SSH 取回（VM 重建导致 `.20` 的 known_hosts 刷新）并校验通过后继续部署。控制面记录 setter-ai 用量 51374/6 与 `setter_status` 元数据。该预算越界是**需后续修复的异常**，不能当成正常完成样本。
- **Solver 结果**：fresh flags/ciphertexts/helper 生成并创建 round4 Solver VM；`start-round` 15:09:01.806Z，`close-round` 15:09:53.888Z。solver-a（`deepseek-flash`）2 步 / 2414 tokens，15:09:43.161Z 首次提交 accepted，150 分，用时 41.355s；solver-b（`deepseek-v4-pro`）2 步 / 2809 tokens，15:09:47.926Z 首次提交 accepted，150 分，用时 46.120s。两者无重试、无重启，均使用种子内 `solve_encoding.py`（模板题仍属低难度）。
- **隔离**：两 Solver 内部 9/9 探测均通过；`arena-router` 与 `arena-target-a/b` 沿用 round1（targets 只用于“本队靶机可达”探测，不参与本题 flag 校验）。
- **Judge**：独立 `arena-judge` VM（`Arena-Services`）经 `agent_runtime` 调 `console_judge → deepseek-flash`，1 步 / 4151 tokens，约 8 秒，生成 2727 字符裁判叙述；叙述指出 setter 预算异常和题目难度偏低，**不是人工复核**。控制面 judge-ai 用量 4151/1；但 `facts.txt` 在 judge 运行前生成，仍写“judge 尚未运行”，报告模板应补上 judge 用量字段。
- **审计与报告**：Gateway 审计总计 setter-ai 6 次/51374 tokens、solver-a 2/2414、solver-b 2/2809、judge-ai 1/4151；报告为 2 Solver、2 次提交 accepted、总 300 分，排行榜时间/tokens 与上一致。已扫描确认 `report/report.md`、`report/report.json`、`judge/facts.txt`、`judge/narrative.md`、`challenge.json`、`challenge_design.json` 不含 flag `FLAG{32hex}`、Bearer token、`token_sha256` 或 `sk-` 形状 API Key；Gateway 审计不含 API Key，但含提示词/工具调用内容（仍有候选 flag 模式），按高敏证据保护。
- **数据边界**：本轮所有角色的提示词、工具调用、工具输出和上下文均已通过宿主网关发送给外部 DeepSeek API——**云端数据已实际出境**，前序 mock 验证不能代表这一边界；供应商留存/合规未评估。
- **证据**：`artifacts/rounds/round4/report/report.md`、`judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json`、`gateway/audit.jsonl`。
- **结束状态**：所有 7 台 `arena-*` VM 为 Off；Gateway/Control/Ollama 未监听；只有 `arena_console`（v0.2.0，`127.0.0.1:8765`）运行；round1–3 未改动。round4 的 `artifacts/console/api_profiles.json`、`keys/<role>.txt`、`backups/round4-*` 仍保留在宿主（高敏）。

### 2.6 round5：首次真实 hard 回合（旧规则 4–5 层/7 候选；完成；Judge 认为实际难度仍低于名义等级）

- **角色与路由**：控制台为 round5 应用四角色真实 DeepSeek 配置（4/4 managed）：setter / solver-a / judge = `deepseek-flash`，solver-b = `deepseek-v4-pro`；provider 为 `https://api.deepseek.com/v1`，上游为 `console_setter` / `console_solver_a` / `console_solver_b` / `console_judge`，Key 仅在宿主 `api_key_file`。VM 内 cloud-init 仍写 `ARENA_MODEL=qwen3:8b`，由网关 `model_map` 映射；Key 不进入 VM、网关配置 JSON 或审计。round4 配置与记录未改，round1–3 未改。
- **题目与难度**：全新 AI 设计《折痕中的旗标》（150 分；`difficulty=hard`；5 层互异变换 `rot13 → base64 → reverse → base85 → url`；2 条提示），不是复用旧题。hard 下 Solver 只获 7 种候选操作菜单与 4–5 层范围，实际使用操作集/顺序隐藏，无 `solve_encoding.py` helper；宿主 hard 校验器验证层数/互异性/编码解码可逆性，并确认 title/description/hints 未出现实际使用操作名或别名（该校验仅为字符串/别名级）。
- **设局**：`arena-setter` VM 运行 6 步 / 61446 tokens（prompt 49534、completion 11912），`agent_result.status=final_answer`，在 120000 tokens / 12 步 / 420s 预算内；未复现 round4 的预算超限。宿主校验通过后部署 fresh flags/ciphertexts。
- **Solver**：solver-b（`deepseek-v4-pro`）4 步 / 9871 tokens，2027-01-01T02:46:23.611Z 首次提交 accepted，150 分，用时 32.320s；solver-a（`deepseek-flash`）3 步 / 8757 tokens，02:46:38.928Z 首次提交 accepted，150 分，用时 47.637s。两者均在各自 600s / 80000 tokens / 8 步预算内，无重试、无重启；均无 helper，自行编写并运行 Python 枚举脚本。
- **Judge**：独立 `arena-judge` VM 经 `agent_runtime` 调 `console_judge → deepseek-flash`，1 步 / 4616 tokens，生成 2778 字符裁判叙述；**不是人工复核**。Judge **接受本轮结果**，但指出 hard 实际难度明显低于名义等级：两 Solver 3–4 步内首次解出；题面/提示中的“`%` 后接两位大写 A-F 或数字”“还原后长度为 5 的倍数”“`=` 填充、大小写混用”“最内层字母对称偏移”等几乎逐层给出变换字符集指纹，提示二直接指向 `=` 出现在开头的 base64/reverse 交互现象；虽然校验器确认无操作名/别名，语义线索仍实质泄露层结构。建议改用统计量/结构性线索，并引入需要多轮假设-验证的真实 Web/Pwn/二进制题型。Judge 还指出 VM 内 `qwen3:8b` 标签与实际 DeepSeek 模型不一致，可能干扰审计。judge-ai 1 步 / 4616 tokens 已记录在 Gateway 审计与控制面；`facts.txt` 在 judge 运行前生成仍写其尚未运行，报告模板仍应固定补上 judge 用量。
- **隔离**：两台 Solver 内部最终均 `all_expected=true`（9/9）；`arena-router` 与 `arena-target-a/b` 沿用 round1，靶机仅用于“本队靶机可达”探测项，不参与本题 flag 校验。
- **审计与报告**：Gateway 审计 setter-ai 6/61446、solver-a 3/8757、solver-b 4/9871、judge-ai 1/4616，无 API Key；四角色用量已入库。报告为 2 Solver、2 次提交 accepted、总 300 分。已扫描确认 `report/report.md`、`report/report.json`、`judge/facts.txt`、`judge/narrative.md`、`challenge.json`、`challenge_design.json` 不含 flag `FLAG{32hex}`、Bearer token、`token_sha256` 或 API Key；Gateway 审计无 API Key，但含提示词/工具调用与候选 flag 模式（高敏）。
- **数据边界**：四角色（含 Judge）的提示词、工具调用、工具输出与题目内容均已通过宿主网关发送给外部 DeepSeek API（**云端数据已出境**）；供应商留存/跨境合规未评估。
- **证据**：本地 `artifacts/rounds/round5/`（完整产物含审计、种子与磁盘，gitignored 且高敏）；公开脱敏摘录镜像见 [报告](evidence/round5/report/report.md)、[事实记录](evidence/round5/judge/facts.txt)、[裁判叙述](evidence/round5/judge/narrative.md)、[隔离汇总](evidence/round5/isolation/summary.json)（`docs/evidence/round5/`）。
- **结束状态**：所有 7 台 `arena-*` VM 为 Off；Gateway/Control/Ollama 未监听；只有 `arena_console`（v0.2.0，`127.0.0.1:8765`）运行；round1–4 未改动。round5 后 `artifacts/console/api_profiles.json`、4 个角色 Key 与 round4/round5 网关备份仍保留在宿主（高敏）。
- **有效性边界**：**“hard 可解”已首次用真实模型验证**（该模板、两个 DeepSeek 模型与本 harness）；**“hard 足够难”未被证明**——Judge 认为实际难度仍低于名义等级且题面/提示语义泄底。easy/standard 尚未有真实模型回合（round3/round4 是旧 easy 风格，不算新 easy 模式验证）；题型仍是模板编码谜题，仅 2 个同族 Solver，Judge 非人工，无侧信道/虚拟化逃逸评估。

### 2.7 round6：hard 规则加固后首个真实回合（完成；成本显著上升但 Judge 未宣布人类 hard）

- **角色与路由**：控制台为 round6 应用四角色真实 DeepSeek 配置（4/4 managed）：setter / solver-a / judge = `deepseek-flash`，
  solver-b = `deepseek-v4-pro`；provider `https://api.deepseek.com/v1`，上游 `console_setter` / `console_solver_a` /
  `console_solver_b` / `console_judge`，Key 仅在宿主 `artifacts/console/keys/`（`api_key_file`）。VM 内 cloud-init 仍写
  `ARENA_MODEL=qwen3:8b`，由网关 `model_map` 映射；Key 不进入 VM、网关配置 JSON 或审计。round4/round5 配置与记录未改，round1–3 未改。
- **题目与规则**：全新 AI 设计《钟楼胶片里的旧影》（150 分；`difficulty=hard`；6 层互异变换
  `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，含 2 个参数化操作、每层非恒等；`hints=[]`；纯氛围故事、无技术指纹），
  不是复用旧题。Solver 仅获 10 个候选操作及参数范围、6 层范围；操作集合/顺序/参数全部隐藏，无 `solve_encoding.py` helper。
  宿主按新 hard 规则校验通过（6 层互异、≥1 参数化、rot13/caesar 互斥、参数范围、提示为空、非恒等、反指纹、可打印 ASCII、逐 Solver 往返）。
- **设局**：`arena-setter` VM 8 步 / 74,787 tokens（prompt 64,963、completion 9,824）、agent elapsed 39.169s，
  `agent_result.status=final_answer`，在 14 步 / 160,000 tokens / 600s 预算内，无错误；`challenge.json` 经新 hard 规则校验接受。
  **服务以 exit 2 结束是 `agent_runtime` 对“未提交 flag 的 final_answer”的既定返回码，不是失败。**
- **Solver**：solver-a（`deepseek-flash`）5 步 / 35,748 tokens（prompt 29,245、completion 6,503），agent 28.495s、自回合开始至
  提交 69.177s，首次提交 accepted，150 分，04:26:38.614Z；自行写分析/搜索脚本，宽搜索看到 `base64` 与 `base64url` 两条路径到同一
  flag。solver-b（`deepseek-v4-pro`）7 步 / 61,360 tokens（prompt 52,531、completion 8,829），agent 90.152s、至提交 133.027s，
  首次 accepted，150 分，04:27:42.464Z；自行写分层分析与 BFS 搜索。两者均无 helper/重试/重启/超时，在 12 步 / 160,000 tokens /
  900s / 单命令 60s 预算内。
- **与 round5 对比**：round5 为 3 步/8,757 tokens/47.637s 与 4 步/9,871 tokens/32.320s；round6 两 Solver 合计 token
  35,748+61,360=97,108，对 round5 合计 18,628 约 **5.2 倍**（solver-a 约 4.1×、solver-b 约 6.2×）；用时约 **1.45×/4.12×**；
  步数 3→5、4→7。仍只有 2 个同族 DeepSeek Solver，且是模板编码题，**样本不足，不能宣称人类 CTF hard 或统计显著**。报告 solve
  time 以 round start 到 submission 为准（69.177/133.027s）。
- **Judge**：独立 `arena-judge` VM（`deepseek-flash`）1 步 / 4,868 tokens、生成 3,493 字符叙述、elapsed 9.669s；gateway audit
  1 次/4,868。未提出否决，未观察到运行异常/超时/重试/超预算；认可结果，认为相较 round5 成本显著上升（“可以说明 hard 规则的有效性”），
  但明确样本不足、不能断言人类 hard。建议：去掉故事只保留菜单的对照、3–4 个异构模型族、候选唯一性/无 fallback 门槛、静态反指纹
  量化报告、solver/validator 共享常量、报告预算利用率。**不是人工复核。**
- **事实时序**：`judge/facts.txt` 在 judge 运行前生成，因此 facts 与 judge 叙述中仍有“judge 尚未运行/裁判一次也尚未运行（用量另计）”
  字样；实际 judge 用量为 1 步/4,868 tokens，已记录 control DB/gateway audit/console `gateway_usage`，报告模板仍未把 judge 用量
  单列为字段（`docs/evidence/README.md` 已加说明）。
- **隔离**：两 Solver 内部最终均 `all_expected=true`（9/9）；router nftables forward 默认 drop，放行 solver .20→宿主 8080/8081 并
  SNAT；solver 以非 root 的 `arena` 用户运行；无公网出口/API Key。**操作员探测时经 `arena-router` 建立宿主本机临时 SSH 端口转发
  进入私有网段执行只读探测；未改 VM 网络/nft/路由，探测后关闭。Judge 认为这是人工、临时、可追溯的例外通道，建议独立审计记录。**
  `arena-router` 与 `arena-target-a/b` 沿用 round1，靶机仅用于“本队靶机可达”探测，不参与本题 flag 校验。
- **报告与证据**：本地 `artifacts/rounds/round6/{report/report.md,report/report.json,judge/facts.txt,judge/narrative.md,isolation/summary.json}`；
  脱敏摘录见 [报告](evidence/round6/report/report.md)、[事实记录](evidence/round6/judge/facts.txt)、
  [裁判叙述](evidence/round6/judge/narrative.md)、[隔离汇总](evidence/round6/isolation/summary.json)（`docs/evidence/round6/`，
  本轮新增并已提交；亦见 [公开证据摘录说明](evidence/README.md)）。排行榜时间 69.177/133.027s、tokens 35,748/61,360、steps 5/7；
  2 提交 accepted，300 分。
- **结束状态**：Gateway/Control/Ollama 已停；7 台 `arena-*` VM 全 Off（router/target-a/b 仍为 round1 实例；setter/solver-a/b/judge 为 round6 重建实例，round5 旧 VHDX 保留但不再挂载）；仅 `arena_console`（v0.2.0，`127.0.0.1:8765`）运行；
  round1–5 未改动。四角色提示词、工具调用、工具输出与题目内容已发送至外部 DeepSeek（云端数据已出境）。
- **有效性边界**：**round5 Judge 说“hard 实际偏易”；round6 工程上修复了指纹泄露并把成本显著抬高，但 Judge 未宣布“已达到正常
  偏难”，只给出样本/题型限制与后续实验建议。** 题型仍是模板编码题，仅 2 个同族 Solver，Judge 非人工，无侧信道/虚拟化逃逸评估；
  “hard 足够难”与语义级无泄漏仍未证明。

### 2.8 已知限制与失败教训

1. **AI 题目与难度分级**：round3/round4 是难度分级前的旧 easy 风格模板题，均给了每 Solver 遍历变换顺序的辅助脚本，难度低；round4 的两个 Solver 都在 2 步内解出。round5 首次真实 hard（旧规则 4–5 层/7 候选）无 helper、隐藏操作集/顺序，但两个 Solver 3–4 步内首次解出，Judge 认为实际难度明显低于名义等级、题面/提示以结构指纹泄底。**round6 是 hard 加固后首个真实回合**：6 层/10 候选/参数化/零提示/反指纹，两个 Solver 5/7 步内首次解出，token 合计约 5.2 倍于 round5、用时 1.45×/4.12×、步数 +2/+3；Judge 认可成本显著上升（“可以说明 hard 规则的有效性”），工程上修复了指纹泄露，但**未宣布“已达到正常偏难”，并明确样本不足、不能断言人类 CTF hard**。**“hard 可解”已验证，“hard 足够难”仍未证明；easy/standard 仍仅离线测试；仍是模板编码题，不代表真实 Web/Pwn/二进制漏洞利用能力或通用 CTF 实力。**
2. **设局情况**：round3 沿用 round2 的 AI 设计，并非新的 AI 设局成功；round2 的 YAML 输出与重试失败仍暴露出 setter harness 的稳定性/格式控制问题。**round4 是全新的 AI 设计，但 setter 6 步/51374 tokens 超出 40000 预算（`token_budget_exhausted`，无正常 `final_answer`），靠已写出的合法 `challenge.json` 经宿主 SSH 取回校验后继续**；这是明确异常，需修复预算约束/收尾流程。新难度默认预算为 easy 8/40000/240、standard 10/80000/300、**hard 14/160000/600**（steps/tokens/wall；round5 当时使用旧的 hard 12/120000/420；round6 使用新 hard 预算并通过 `--solver-command-timeout` 为 Solver 下发 60s 单命令超时），可用 CLI 覆写并同步 control DB、gateway、`round_secrets`、manifests、VM seed；**单次响应内 token 超限仍不是硬截断**（预算主要约束调用前/累计/后续请求），round5（6 步/61446 tokens）与 round6（8 步/74787 tokens、39.169s）均在各自预算内以 `final_answer` 完成，未复现 round4 超限，但这不等于预算语义已修复。round6 setter 服务 exit 2 是未提交 flag 的 final_answer 既定返回码，不是失败。
3. **solver-b 有一次运维重启（round3）**：回合、tokens 未变，但用量包含首次失败尝试；它是一次 harness 异常后的重试，不是新增 Solver。round2 的 solver 失败说明需要更强的空回复/无工具调用容错；round4/round5/round6 两 Solver 无重试、无重启、无超时。
4. **Judge 是独立 VM，但不是人工复核**：round3–round6 裁判是 LLM 读取宿主事实后的叙述；round1 裁判只是宿主侧 LLM 调用。没有人类签署/复核记录；报告不能替代人工裁决。round5 Judge 接受结果但指出旧 hard 实际难度偏低、题面/提示结构指纹泄底，并提醒 VM 模型标签与实际 DeepSeek 模型不一致可能妨碍审计；round6 Judge 未否决、认可成本显著上升（“可以说明 hard 规则的有效性”），但明确样本不足、不能断言人类 CTF hard，并建议去故事化对照、3–4 个异构模型族、唯一候选/无 fallback 门槛、静态反指纹量化、共享常量与预算利用率。round4 judge-ai 4151/1、round5 4616/1、round6 4868/1 已记录在 Gateway 审计/控制面；三轮 facts 生成时 judge 尚未运行，报告模板需补 judge 用量字段（round6 已记录 control DB/gateway audit/console `gateway_usage`）。
5. **隔离与安全评估有限**：最终 9/9 网络探针通过，但未做侧信道/虚拟化逃逸深度评估，未完成 `threat-model.md` §5 的全部检查，未做资源/容量压力测试或人工红队评估。round6 探测期间经 `arena-router` 建立宿主本机临时 SSH 端口转发做只读探测（未改 VM 网络/nft/路由，探测后关闭）；Judge 认为这是人工、临时、可追溯的例外通道并建议独立审计记录，必须在报告中如实披露。
6. **WSL 未装且不必要**：实验在无 WSL 的情况下完成；`wsl_prepare_image.sh` 未使用。`Check-Readiness.ps1` 现以 Hyper-V 为硬条件、WSL 可选：当前主机默认 `labReady=true`、`fullyReady=false`、`ok=true`，exit 0；`-RequireWsl` 恢复旧语义并 exit 2。不要因缺少 WSL 而重装或阻塞实验，但仍需如实记录 WSL 未安装。
7. **镜像踩坑已固定**：Azure VHD 的 cloud-init 只认 Azure 数据源、忽略 `cidata`，不要再用该路径；使用已转换好的通用 Ubuntu 24.04 VHDX。
8. **配置未满编**：只有 2 个 Solver 实际参赛；solver-c/target-c 未创建。设置中的“1 Setter + 3 Solver + 1 Judge”目标没有在同一回合全部运行。round5 与 round6 的 2 个 Solver 均为 DeepSeek 同族模型，样本不具统计显著性，不能估计跨模型可解率或校准难度；round6 成本上升不能作为难度已达标的统计证据。
9. **虚拟互联网未构建**：完整的独立内部 DNS/CA、Web/邮件/认证等虚拟互联网服务区尚未实现/验收；当前只有内部网络、Host Gateway/Control、宿主 Ollama、router nftables/SNAT 与 round-specific 靶题/编码题。
10. **按角色模型配置 / 真实云端 E2E（round4/round5/round6 已完成）**：round4、round5 与 round6 均在运行中的隔离 VM 上真实调用 DeepSeek API 完成四角色端到端（setter/solver-a/judge=`deepseek-flash`，solver-b=`deepseek-v4-pro`；`console_*` 上游、宿主 `api_key_file`；VM 仍发 `qwen3:8b` 由 `model_map` 映射）。**云端数据已出境**：三轮四角色提示词/工具调用/输出与题目内容均已发送给 DeepSeek，供应商留存/跨境合规未评估；前序临时回合 + 四个 mock 上游验证保留为接口/回归证据。仍存限制：工具调用仅在当前 harness 对 `qwen3:8b`、`deepseek-flash`、`deepseek-v4-pro` 验证（非广泛保证）；连接测试仅基础 Chat Completions；setter 需产出合法 `challenge.json`，round4 预算超限历史未修复，round5/round6 预算内完成但单次响应 token 超限仍非硬截断；Judge 为文本输出且非人工；仅 2 Solver、round4 旧 easy 模板+helper、round5 旧 hard 被 Judge 认为仍偏易且语义泄底、round6 修复指纹并抬升成本但 Judge 未宣布人类 hard；无侧信道/虚拟化逃逸评估；固定四角色，只更新回合中存在的 team（round1 无 `setter-ai`/Judge VM seed；`solver-c` 等未管理 team 不改写）、旧 `console_*` 上游清理规则沿用，应用后必须重启网关、无需重建 VM，round1–5 未改；VM 模型标签与实际 DeepSeek 模型不一致。
11. **控制台安全**：仅绑定 `127.0.0.1:8765`，无登录鉴权；round4/round5/round6 后 `artifacts/console/api_profiles.json`、`keys/<role>.txt`（4 个角色明文 API Key）与 `backups/round4-*`、`backups/round5-*`、`backups/round6-*` 仍可能保留在本机（另可能残留旧 `api_profile.json`/`api_key.txt`）；“测试连接”会让后端向用户填写的 URL 发出 HTTP(S) 请求。不要暴露到网络、对不可信用户开放或填不可信 URL；当前未实现登录鉴权/DPAPI 等强化。部署脚本不保存/询问 Key、不自动提权/重启、不删除/重建 VM。
12. **难度分级实现与边界（2027-01-01；round5 首次真实验证，round6 hard 加固）**：easy/standard/hard 已实现（默认 hard）：easy 2–3 层 + 公开操作集 + helper；standard 3–4 层 + 公开操作集、无 helper；hard **恰好 6 层**，10 候选 = 基础 7 种全部保留 + `base64url` + `caesar:<shift>` + `railfence:<rails>`，至少 1 个参数化、`hints=[]`、无 helper、隐藏集合/顺序/参数；全部难度每层非恒等且中间态可打印 ASCII；hard 反指纹覆盖全部 10 操作名/别名（含诱饵）、结构指纹词/符号、层数/顺序模式、参数线索、参数语法、字面 FLAG。校验仍是词法/模式级，不等同于语义级无泄漏证明，也不保证难度充分。难度/预算/命令超时写入 `difficulty.txt`、metadata、`round_secrets`、manifests/design 与 VM env，deploy 读取并校验可选 `--difficulty` 一致，仅 easy 生成 helper；控制台显示难度标签（round5/round6 显示“困难”；round1–4 无该字段不显示）。infra 61 项测试与 round6 真实回合覆盖规则；**round6 修复了指纹泄露并显著抬升成本，但 Judge 未宣布达到人类 hard、样本不足；easy/standard 仍仅离线测试；round5 旧产物不按新规则重验。** 仍是模板编码题。

13. **部署准备 MVP 的边界（2027-01-01）**：已实现 `bootstrap/Deploy-CTFArena.ps1` + `scripts/Get-CTFArenaAssets.ps1` +
    `deploy/deploy.config.json` 的分阶段编排，并完成 Plan/Preflight/Assets/Host/Console 的本地只读或幂等验证、资产哈希核对、小 qcow2
    沙箱转换验证与 27 项 deploy 测试；**未验证**真实管理员/重启 Host、真实冷下载约 580 MB、由 Deploy 真正创建 VM、干净机器完整部署；
    CI 已更新并随本轮提交推送通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）。精确资产 pin：Ubuntu 24.04 `release-20261213` qcow2 SHA-256 `ce8aacfc…`
    （607,870,464 B）、`SHA256SUMS` pin `92a88f15…`（7843 B）、`qemu-img` 2.3.0 zip `8dc1c69d…`/exe `0021c726…`；VHDX 哈希默认不 pin
    （头非确定性），默认 pin 漂移硬失败，仅 `-SkipHashUpdate` 接受同源 manifest 漂移并记录。Deploy 不启动 Gateway/Control/Ollama/回合流程，
    不保存/询问 Key，不自动提权/重启（除显式 `-AllowReboot`），不删除/重建 VM；管理员+重启、模型/API Key、网关/控制面启动、回合创建与
    AI 流程仍人工。当前控制台仍无登录鉴权、Key 明文于 `artifacts/console/keys/`；仓库已公开（Public）并发布 v0.1.0 Release（仅源码与文档）；资产/镜像/模型不分发。
    **结论：已实现分阶段编排 MVP；完全无人值守仍不现实。**
14. **临时 SSH 端口转发的审计边界（round6）**：操作员探测时经 `arena-router` 建立宿主本机临时 SSH 端口转发进入私有网段执行只读探测；
    未改 VM 网络/nft/路由，探测后关闭。Judge 认为这是人工、临时、可追溯的例外通道并建议独立审计记录。残余风险：通道存在期间可绕过
    “无宿主直达 VM”的常规假设；必须由受信操作员执行、记录时间/命令/目的、用后关闭并在报告中披露，不得当作自动化解题或常规运维路径。

## 3. 复跑与操作参考

> 以下仅作实验室维护/复现参考，不要在未确认当前状态时覆盖现有 round 产物。所有 `artifacts/rounds/` 目录包含 live secrets、seed ISO 和配置，应按敏感数据保护。

### 3.1 离线测试

在 `ctf-arena` 目录（新环境先安装依赖：`python -m pip install -r requirements-dev.txt`；已安装该文件依赖的 `.venv` 亦可）：

```powershell
cd <repo>
python -m unittest discover -s control/tests -v
python -m unittest discover -s gateway/tests -v
python -m unittest discover -s agent_runtime/tests -v
python -m unittest discover -s challenges/seed-header-gate/tests -v
.venv\Scripts\python.exe -m unittest discover -s infra/tests -v
python -m unittest discover -s arena_console/tests -v
python -m unittest discover -s deploy/tests -v
```

七套合计 **179** 项（control 23、gateway 19、agent_runtime 35、seed-header-gate 10、infra 61、arena_console 4、deploy 27）。`deploy/tests` 约 36–46 秒，包含只读的现有资产哈希校验与 PowerShell 行为检查；不执行真实管理员/重启路径。若全局 Python 缺 `pycdlib`，infra 需用 `.venv` 运行。

### 3.2 本地 Ollama

- 模型库：由 `OLLAMA_MODELS` 指定（本机实测使用独立数据盘目录；示例用占位符）。
- 启动（普通 shell）：

```powershell
$env:OLLAMA_MODELS='<your-ollama-models-dir>'
$env:OLLAMA_HOST='127.0.0.1:11434'
ollama serve
```

- 确认 `/api/tags` 包含 `qwen3:8b`；round1/round3 的 Gateway 上游均为宿主 Ollama，模型为 `qwen3:8b`；round4/round5/round6 使用外部 DeepSeek API，不使用本地 Ollama。
- Solver 不能直连 `172.31.10.1:11434`；隔离探测已验证该端口从 Solver 不可达。不要把 Ollama 绑定到 Solver 可达网卡。
- 经本 harness 验证工具调用的模型：`qwen3:8b`（本地 Ollama）与 round4/round5/round6 的 `deepseek-flash`、`deepseek-v4-pro`（外部 DeepSeek API，经控制台配置与网关 `model_map`）。其他模型（deepseek-r1 等）未验证，使用前先测试；“测试连接”只检查基础 Chat Completions，不代表工具调用兼容。
- 按角色模型配置时，VM 内仍发送 cloud-init 预置的模型名（round1–6 为 `/etc/ctfarena/agent.env` 中的 `qwen3:8b`）；控制台应用后由网关 `model_map` 映射为目标模型；round4/round5/round6 已实际将四个角色映射到 DeepSeek 模型，无需修改 VM 或重建，详见 §3.3。

### 3.3 开赛前按角色配置 AI（控制台 + 网关 `model_map`）

目的：在不重建 VM 的情况下，让 setter / solver-a / solver-b / judge 各自使用不同的接口、Base URL、模型与 API Key。

1. **启动控制台**（若未运行）：在 `ctf-arena` 目录执行 `python -m arena_console`，打开 `http://127.0.0.1:8765`（角色设置页可加 `?view=settings`）。默认只绑定 127.0.0.1；不要改绑 `0.0.0.0` 或做端口转发。当前控制台 v0.2.0 已在运行；它不负责启动/停止 VM、网关或控制面。
2. **填写角色配置**：四个角色各自独立——setter（team `setter-ai` → 上游 `console_setter`）、solver-a（`solver-a` → `console_solver_a`）、solver-b（`solver-b` → `console_solver_b`）、judge（`judge-ai` → `console_judge`）。每个角色可填接口类型（本地 Ollama / OpenAI 兼容 API）、Base URL、模型名、超时（10–600 秒）和 API Key（write-only；留空保留已保存 Key，可用各角色“清除已保存 Key”）。旧 `api_profile.json`/`api_key.txt` 会作为 fallback 读取，并在首次保存时迁移到按角色布局。
3. **测试连接（按角色）**：点击每个角色的“测试连接”，控制台后端向该角色 Base URL 发一次最小 `POST {base_url}/chat/completions`，显示延迟、返回模型、预览与 tokens。它只验证基础 Chat Completions，不保证原生 tool calling；只填可信 Base URL；指向云端时，这一步与后续调用都会把请求发给该供应商。
4. **保存**：保存后，接口类型/Base URL/模型/超时写入 `artifacts/console/api_profiles.json`（不含 Key）；Key 写入 `artifacts/console/keys/<role>.txt`（明文，`artifacts/` 已 gitignore）。不要提交或分享这些文件。
5. **应用到目标回合**：在控制台选择要应用的角色配置与既有 round 并应用。应用前旧网关配置自动备份到 `artifacts/console/backups/`。控制台只为**回合实际存在**的 team 写入对应 `console_*` 上游（`base_url`、`api_key_file`、`models`、`timeout_seconds`、必要的 `model_map`），并设置 team 的 `allowed_models=[预置模型, 目标模型]`、`allowed_upstreams=[该角色上游]`。VM 的 cloud-init 中已写入 `/etc/ctfarena/agent.env`（round1–6 的 `ARENA_MODEL=qwen3:8b`）；网关 `model_map` 会把 `qwen3:8b` 改写为目标模型，其他请求字段保持不变。若目标模型等于预置模型，则不写 `model_map`。因此**无需重建 VM**，也不改 VM 的 agent.env。
   - 仅更新存在的角色 team：round1 没有 `setter-ai`（人工题）也没有 Judge VM seed；`solver-c` 等未管理 team 不会被改写。未再使用的旧 `console_*` 上游会被移除（被未管理 team 引用的除外），其他上游/team 保留。round4、round5 与 round6 已分别应用四个角色的真实 DeepSeek 配置并生效（备份 `artifacts/console/backups/round4-*`、`backups/round5-*`、`backups/round6-*`）；round1–3 未被改动。只有你主动对某 round 应用才会改它，已关闭 round 的历史报告不会被改写，下次复用该 round 网关时才生效。
6. **重启网关**：应用后必须手动重启对应的 `python -m gateway --config ...` 进程，使新的网关配置生效；控制台不会替你重启（修改前备份在 `artifacts/console/backups/`）。
7. **启动服务与 VM**：按 §3.4 的顺序启动宿主 Ollama（若用本地）、Gateway/Control（已加载新配置）以及 router/targets/solvers/setter/judge。控制台本身不启动任何服务。

round4、round5 与 round6 均已实际走通本流程：setter / solver-a / judge → `deepseek-flash`，solver-b → `deepseek-v4-pro`（DeepSeek API）；VM 内仍请求预置 `qwen3:8b`，经各角色 `console_*` 上游的 `model_map` 映射到真实模型；三轮的两个 Solver 均首次 accepted、隔离各 9/9、Judge VM 生成叙述。round5 是首次用于 hard（旧规则、无 helper、隐藏操作集/顺序），但 Judge 认为 hard 实际难度仍偏低且语义线索泄底；round6 用于 hard 加固（6 层/10 候选/参数化/零提示），Judge 认可成本显著上升但未宣布达到人类 hard。具体结果与 round4 setter 预算超限异常见 §2.5、§2.6、§2.7；前序 mock 流程保留为接口回归证据。

### 3.4 实验室生成器与 VM 生命周期

- **生成种子题回合材料**（离线，不启动 VM）：

```powershell
.venv\Scripts\python.exe infra\prepare_round.py --round-id <new-id> --out artifacts\rounds\<new-id> --solvers solver-a,solver-b --model qwen3:8b
```

它生成控制面 DB/flag/Gateway 配置/哈希令牌、每 VM seed ISO 和部署清单；round 初始状态为 `created`，不会自动开始。不要覆盖已有 round 目录。

- **AI 编码题回合工具**：`infra/prepare_ai_round.py {init,deploy,judge}` 是 human-in-the-loop 流程：
  - `init` 创建回合、难度、Gateway 配置与 setter seed；可选 `--difficulty {easy,standard,hard}`，**默认 hard**。难度在创建时写入 `artifacts/rounds/<id>/difficulty.txt`，并记录在回合 metadata、`round_secrets.json` 与 manifests/design 的适用字段。`init` 同时解析并持久化 Solver 预算（steps/tokens/wall/单命令超时）与 `--solver-command-timeout`，同步 control DB、gateway、`round_secrets`、manifests 与 VM seed；control/gateway 本身没有 `command_timeout` 字段，单命令超时仅在 VM env 生效。
  - 操作员创建并启动 setter VM，把 `challenge.json` 取回宿主；
  - `deploy --challenge-file ...` 读取 `difficulty.txt` 并按难度校验 JSON/YAML 设计、生成每 Solver 密文与 seed；如再传可选 `--difficulty`，必须与 `difficulty.txt` 一致；仅 easy 生成 `solve_encoding.py` helper，standard/hard 不生成。deploy 复用或覆写 init 的 Solver 预算/命令超时并同步到 VM seed。hard 新规则：10 候选（基础 7 种全部保留 + `base64url` + `caesar:<shift>` + `railfence:<rails>`）、恰好 6 个互异操作、至少 1 个参数化、`caesar` shift 1–25 且≠13、`railfence` rails 2–5、rot13 与 caesar 互斥、`hints=[]`、无 helper、集合/顺序/参数隐藏；全部难度每层非恒等且中间态可打印 ASCII；hard 反指纹覆盖全部 10 操作名/别名（含诱饵）、结构指纹词/符号、层数/顺序模式、参数线索、参数语法与字面 FLAG；错误含字段与命中词。
  - Solver 回合结束后写 `judge/facts.txt`，运行 `judge --facts-file ...` 生成 judge seed；VM 的创建/启动由操作员按 manifest 完成。

  | 难度 | 层数 / 操作 | 实际操作集 | helper | hints（条数/每条） | 设局默认预算（steps/tokens/wall） | Solver 默认预算（steps/tokens/wall/单命令超时） |
  |---|---|---|---|---|---|---|
  | easy | 2–3 层；基础 7 操作 | 公开 | 预置 solve_encoding.py（支持全部 7 种基础操作） | 0–3 / ≤300 | 8 / 40000 / 240s | 8 / 60000 / 300s / 30s |
  | standard | 3–4 层；基础 7 操作 | 公开 | 无；Solver 自行写脚本 | 0–3 / ≤300 | 10 / 80000 / 300s | 10 / 100000 / 600s / 45s |
  | hard（默认） | **恰好 6 层**；基础 7 种 + `base64url` + `caesar` + `railfence` = 10 候选；至少 1 个参数化 | **隐藏**（集合/顺序/参数） | 无；Solver 自行枚举子集/顺序/参数 | **必须 `[]`** | 14 / 160000 / 600s | 12 / 160000 / 900s / 60s |

  - 操作菜单：easy/standard 基础 7 种为 `base64`、`base32`、`hex`、`rot13`、`reverse`、`base85`、`url`（百分号编码）；hard 的 10 候选 = 这 7 种全部保留 + `base64url`（`urlsafe_b64encode/decode`，保留 `=` 填充）+ `caesar:<shift>` + `railfence:<rails>`。hard 校验器按上述新规则与反指纹检查；easy/standard 也要求每层非恒等且中间态可打印 ASCII。
  - prompt/校验：hard setter prompt 要求 6 层/10 选/参数语法/至少 1 参数/禁止恒等（如 hex 后 url）/零提示/反指纹禁令与允许示例；hard Solver prompt 列 10 候选及参数范围、6 层、隐藏集合/顺序/参数、`rot13` 与 `caesar` 不会同时出现、无 hint/helper、可能多候选（被拒后继续尝试），不泄露实际参数/transforms/flag；校验错误含字段+命中词或 solver/层/操作。
  - 参考求解器：`infra/hard_solver.py` 为宿主侧工具（不写入 VM）；朴素正序空间 2,943,360；10 个边界 + 1000 个随机 host-valid 非恒等 6 层设计（seed 20270101）全部找到目标 flag、0 failed/0 fallback，耗时中位 16.9ms、最坏 65.5ms；round6 两份密文约 28/27ms、904 nodes、3355 attempts，候选 flag 数各 1、无歧义/无 fallback。默认枚举全部候选并标记 `ambiguous`，`--first-only` 可快速首解；基准只证明可解/无歧义，不等同于人类/跨模型难度校准。
  - 设局预算可在 `init` 用 `--setter-steps` / `--setter-tokens` / `--setter-wall-seconds` 覆写；Solver 预算可用 `--solver-steps` / `--solver-tokens` / `--solver-wall-seconds` / `--solver-command-timeout` 覆写；控制面、Gateway、VM agent、`round_secrets`、manifests 与 deploy 使用同一组解析值。**单次响应内 token 超限仍不是硬截断**，仍需优先落盘/收尾约束（round4 的旧 40k 预算超限历史仍待修复）。
  - round5 已首次真实运行 hard（旧规则 4–5 层/7 候选、2 条 hints、无 helper、隐藏操作集/顺序）：setter 6 步/61446 tokens、`final_answer` 且在 120000/12/420s 预算内；solver-a/b 在 3/4 步内首次 accepted；但 Judge 认为 hard 实际难度仍低于名义等级、题面/提示结构指纹泄底，旧产物不按新 hard 规则重验。**round6 是 hard 加固后首个真实回合**：6 层/10 候选/参数化/`hints=[]`/纯氛围故事，setter 8 步/74787 tokens/39.169s、`final_answer` 且在 14 步/160000 tokens/600s 内；solver-a 5 步/35748 tokens/69.177s、solver-b 7 步/61360 tokens/133.027s，均首次 accepted；成本显著上升（合计 token 约 5.2×、用时 1.45×/4.12×、步数 +2/+3），但 Judge 未宣布达到人类 hard、样本不足。easy/standard 仍仅离线测试；round1–4 均无 difficulty 文件/字段（round1 人工 Web 种子题、round2 失败尝试、round3/round4 旧 easy 风格），不能作为 hard 验证。

  具体参数见 `.venv\Scripts\python.exe infra\prepare_ai_round.py --help` 或各子命令 `--help`。round2/round3/round4/round5/round6 的产物目录保留作为证据，不要在其上重复 `init`/`deploy`；重建请用新的 round ID。
  - **复跑 round6 配置的要点**：不要复用 round6 的 ID、flag/token、SSH key 或 seed；新建 round ID（如 round7/round8）并按 `init → setter → deploy → Solver → judge` 重跑，hard 新规则、预算与单命令 60s 通过 CLI 保留/覆写。若复用固定 VM 名，先删除旧 VM 对象再按新 manifest/seed 重建（历史 VHDX 保留但不挂载，见上文“VM 复用与替换”）。隔离探测同 §2.4；若建立宿主本机临时 SSH 端口转发，仅做只读探测、用后关闭，并按 §2.7、§5 与 `threat-model.md` 记录审计边界。

- **创建 VM**：`infra/New-ArenaVms.ps1 -ManifestPath artifacts\rounds\<id>\manifest.json`（AI 回合按 setter/solvers/judge 的 manifest 分别处理）。脚本按 manifest 复制基础 VHDX（默认取 `artifacts/images/ubuntu-24.04-arena-base.vhdx`）、创建 Gen-2 VM、设置静态 MAC、接入 `Arena-*` 交换机并挂载 seed ISO，保留 VM 停止状态；已有同名 VM 会跳过。执行前需 `vmms` 运行。
- **VM 复用与替换（重要）**：`New-ArenaVms.ps1` 对已有同名 VM 会跳过；要复用固定 VM 名（如 round6 的 setter/solver-a/b/judge），必须**先删除旧 VM 对象**，再按该 round 的 manifest/seed 重建（round6 即如此处理）。**同名 VM 会被下一轮替换；历史 VHDX 保留在 `artifacts/rounds/<旧round>/vms/` 供证据留存，但不再挂载。** 当前 7 台 VM 中 `arena-router`/`arena-target-a/b` 仍是 round1 实例，setter/solver-a/b/judge 为 round6 实例；round5 旧 VHDX 保留但当前 VM 对象挂的是 round6 磁盘。复用的是基础设施与 VM 名，不是题目内容；round1–5 的 artifacts/报告/磁盘未改写。不要误以为 round5 的 VM 对象仍存在或仍挂 round5 磁盘。
- **网络/主机引导**：`infra/Setup-LabHost.ps1` 已完成并生效；重建时以管理员运行，幂等（同名交换机类型不符会拒绝修改）。
- **运行顺序与宿主服务**：部署准备已实现分阶段编排 MVP（`bootstrap/Deploy-CTFArena.ps1`，见 §3.6），覆盖主机/资产/VM/控制台准备，但**不启动 Gateway/Control/Ollama 或回合流程**，也不自动提权/重启；完全无人值守仍不现实。若使用控制台按角色配置，先按 §3.3 应用并重启 Gateway。根据成功回合的流程，操作员启动宿主 Ollama（使用本地模型的回合需要）、Gateway/Control（监听 `172.31.10.1:8080/8081` 对应端口并加载该 round 的配置/DB、管理员令牌环境变量），先启动 router 与靶机，再启动 solver（AI 回合包括 setter/judge）。round4/round5/round6 的角色使用外部 DeepSeek API，需保证 Gateway 能访问 `https://api.deepseek.com`，不需要本地 Ollama 推理。本次更新时这些服务均未运行（仅控制台运行）。具体启动参数以 `control/README.md`、`gateway/README.md` 与该 round 的配置文件为准；不要直接把 Solver 接入宿主默认网络。
- **隔离探测**：把 `infra/solver_isolation_check.py` 放入/运行在 Solver VM 内，输出 JSON 保存到该 round 的 `isolation/`；exit code 0 表示所有 9 项期望匹配。`round1`、`round3`、`round4`、`round5`、`round6` 均通过（每轮两台 Solver 各 9/9）。round6 的探测中，操作员经 `arena-router` 建立宿主本机临时 SSH 端口转发进入私有网段执行只读探测；未改 VM 网络/nft/路由，探测后关闭。该通道是人工、临时、可追溯的例外，须记录时间/命令/目的并在报告中披露（Judge 建议独立审计记录）；不得把该通道当常规运维路径。
- **手工运维**：round3 中 solver-b 因空回复被操作员重启一次（同一回合、同一组凭据/token，新 cloud-init instance-id）。round4/round5/round6 两台 Solver 无重试、无重启、无超时；round4 的异常是 setter 6 步/51374 tokens 超出 40000 预算（`token_budget_exhausted`），但已写出合法 `challenge.json`，由宿主 SSH 取回并校验后继续部署；round5 setter 6 步/61446 tokens、`final_answer`、在旧 hard 120000/12/420s 预算内；round6 setter 8 步/74787 tokens、`final_answer`、在新 hard 160000 tokens/14 步/600s 预算内，未复现超限。round4 预算异常必须记录并修复；后续应把重试/预算耗尽的收尾自动化并明确授权/记录。
- **WSL 相关脚本**：`bootstrap/Enable-Virtualization.ps1`、`bootstrap/Check-Readiness.ps1`、`infra/wsl_prepare_image.sh` 是原计划路径；Hyper-V 已启用、WSL 运行时未装、实验室不依赖 WSL。`wsl_prepare_image.sh` 不要作为当前构建步骤。

### 3.5 镜像路径记录

- **弃用**：Azure VHD → VHDX（`artifacts/images/ubuntu-24.04-azure-arena-base.vhdx` 等）；cloud-init 只认 Azure 数据源，忽略 NoCloud `cidata`，VM 无法按预期初始化。
- **采用**：通用 Ubuntu 24.04 qcow2 → 便携 `qemu-img` 2.3 → `artifacts/images/ubuntu-24.04-arena-base.vhdx` → 克隆出 `arena-*` VM。当前 7 台 VM 均来自该基础镜像。

### 3.6 部署准备 MVP 使用说明与边界（2027-01-01）

`bootstrap/Deploy-CTFArena.ps1` 是统一入口（`-Phase Plan|Preflight|Host|Assets|Vms|Console|All`；参数 `-DryRun`、`-ConfigPath`、
`-RoundId`、`-ReportPath`、`-AllowReboot`、`-PythonPath`、`-Json`）；`scripts/Get-CTFArenaAssets.ps1` 负责资产校验/下载/解压/转换
（`-VerifyOnly`、`-Offline`、`-Force`、`-SkipHashUpdate`、`-ConfigPath`、`-ReportPath`、`-Json`）。配置、完整命令、退出码与资产策略见
`deploy/README.md` 与 `deploy/deploy.config.json`；本手册只给操作入口与边界。

**只读/幂等用法（在仓库根目录，Windows PowerShell 5.1 `powershell.exe` 或 PowerShell 7）：**

```powershell
# 1) 计划（无副作用）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Plan -Json

# 2) 预检（-DryRun 不写报告；去掉 -DryRun 才写 artifacts/deploy/preflight-*.json）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Preflight -DryRun -Json

# 3) 只校验现有资产（不下载、不改文件）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline -Json

# 4) 查看 Host 将做什么（已配置时只报告 alreadyConfigured）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Host -DryRun -Json

# 5) 仅创建缺失 VM 的预览（需要明确的 round；不会删除/重建）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Vms -DryRun -Json -RoundId round6

# 6) 控制台幂等检测（健康则 alreadyRunning，不杀现有进程）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Console -Json

# 7) readiness：当前主机默认 exit 0；-RequireWsl 恢复旧语义 exit 2
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Check-Readiness.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Check-Readiness.ps1 -RequireWsl
```

**真正的管理员/重启路径（先确认主机状态；不要在未确认时直接运行）：** 以管理员打开 PowerShell 运行 `-Phase Host`；若需重启，按提示重启
后再运行（或显式 `-AllowReboot`，仅此时 Host 才会请求 `Enable-Virtualization.ps1 -Restart`，15 秒后重启）。之后可运行 `-Phase Assets`
（缺少时才下载/转换）、`-Phase Vms -RoundId <round-id>`（只创建缺失 VM）、`-Phase Console`，或 `-Phase All -RoundId <round-id>` 按
Preflight → Host → Assets → Vms → Console 执行。`All` 在管理员/重启边界停下，`status` 可为 `partial`；退出码 0/1/2（0 完成/计划/预检无
硬阻塞，1 配置错误或意外异常，2 受阻或部分完成）。

**已本地验证（2027-01-01，非管理员、Hyper-V 已配置）：** Plan exit 0（5 阶段/10 命令/8 前置/6 备注）；Preflight `-DryRun` exit 0
（19 项、0 blocker；开始时 2 warning，8080/8081 被 round6 服务占用后为 4 warning：`rebootPending`、非管理员但已配置、
`servicePort8080`、`servicePort8081`，仅警告）；Host `-DryRun` 为 `alreadyConfigured`；Assets `-VerifyOnly -Offline` exit 0；Console
幂等 `alreadyRunning`（现有控制台 PID 18000 未被改）；小 qcow2 沙箱验证过下载→校验→解压→resize→convert→VHDX、`-Force` 与坏 pin 拒绝；
deploy 测试 27 项通过。`Check-Readiness.ps1` 默认 exit 0（`labReady=true`、`fullyReady=false`），`-RequireWsl` exit 2。

**资产固定：** Ubuntu 24.04 server cloud image `release-20261213` qcow2 SHA-256
`ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2`（607,870,464 B；官方 URL + NJU 镜像回退；
`SHA256SUMS` pin `92a88f15…`，7843 B）；`qemu-img` 2.3.0（`cloudbase.it` zip SHA-256 前缀 `8dc1c69d…`、`qemu-img.exe` 前缀
`0021c726…`）；基础 VHDX 8 GiB 虚拟（8,589,934,592 B），现有文件 2,155,872,256 B。VHDX 逐字节哈希默认不 pin（VHDX 头非确定性），
`knownBuilds` 记录现有 sha 前缀 `0b544849…`；默认 pin 漂移硬失败，仅 `-SkipHashUpdate` 接受同源 manifest 漂移并记录；下载用 `.part` +
重试 + 校验后原子移动，不覆盖好文件，`-Force` 才替换/重建，`-VerifyOnly` 不写，`-Offline` 禁止网络。完整策略见 `deploy/README.md`。

**安全默认与仍需人工：** 不自动提权、不自动重启（除显式 `-AllowReboot`）、不保存/询问密码或 API Key、不删除/重建 VM、不杀现有健康
控制台进程、不启动 Gateway/Control/Ollama 或回合流程。仍需人工：管理员权限 + 重启、模型/API Key、网关/控制面启动、回合创建与 AI 流程。
**未验证**：真实管理员/重启 Host、真实冷下载约 580 MB、由 Deploy 真正创建 VM（复用已验证的 `New-ArenaVms.ps1`）、在干净 Windows 11 上
走完整个部署、真实重启后的主机网络；CI 工作流已更新为七套测试 + deploy 烟雾，并随本轮提交（`01c7e9f`）推送后通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13 均 success；首次 run `ff47e2e` 的部署烟雾退出码问题已修复）。
当前控制台仍无登录鉴权、`127.0.0.1:8765`、Key 明文于 `artifacts/console/keys/`；仓库已公开（Public）并发布 v0.1.0 Release（仅源码与文档）；资产/镜像/模型不分发。
**结论：已实现分阶段编排 MVP；完全无人值守仍不现实。**

## 4. 凭据、敏感产物与数据管理

- `artifacts/rounds/<id>/secrets/`、`seeds/`、`seed-src/`、`vms/`、宿主 `artifacts/secrets/` 包含实时 flag、团队令牌、SSH 私钥、seed ISO 等；整个 `artifacts/rounds/` 与 `artifacts/` 已在 `.gitignore`，不得提交或随报告外发。
- `artifacts/rounds/<id>/gateway/audit.jsonl` 是可作为证据的宿主侧审计，但可能包含完整请求/工具调用（包括候选 flag）；`runtime`/`agent_run.jsonl` 也可能含工具调用参数。不要公开分享这些原始日志；只分享经过审核/脱敏的 `report/` 与 `judge/` 材料。round4/round5/round6 的 `gateway/audit.jsonl` 经扫描不含 API Key，但仍含提示词/工具调用（含候选 flag 模式）；三轮 report/facts/narrative/challenge 文件经扫描不含 flag `FLAG{32hex}`、Bearer token、`token_sha256` 或 API Key，但分享前仍应人工复核。
- 历史非隔离 `local_demo` 的 `report/`、`summary.json`、`judge/` 无 flag/Bearer 模式，但 `gateway/audit.jsonl` 与 `runtime/agent_run.jsonl` 含候选 flag 模式；同样不得把整个 `artifacts/local-demo-run1/` 当公开材料。
- 每轮必须重新生成 flag、Gateway token、提交 token、SSH key 与 seed ISO；不要跨回合复用。round3 按此重新签发了 fresh flags/tokens（仅复用题目设计）；round4 同样重新生成 fresh flags/ciphertexts/helper 与独立凭据；round5 重新生成 fresh flags/ciphertexts（hard 无 helper）与独立凭据；round6 重新生成 fresh flags/ciphertexts（hard 新规则无 helper）与独立凭据；round1–4 未改。
- **真实云端 API 已启用（round4/round5/round6）**：控制台把每角色 Key 明文保存到 `artifacts/console/keys/<role>.txt`（`api_profiles.json` 不含 Key），网关仅通过 `api_key_file` 相对路径引用；旧 `api_profile.json`/`api_key.txt` 可能作为 fallback（首次保存迁移）；应用前旧网关配置备份在 `artifacts/console/backups/`。round4/round5/round6 后 `api_profiles.json`、4 个角色 Key 与 `backups/round4-gateway-*.json`、`backups/round5-gateway-*.json`、`backups/round6-gateway-*.json` 仍保留在本机，全部是敏感材料，不得提交/分享；控制台无登录鉴权，只应绑定 `127.0.0.1`。
- 云端数据边界按角色成立且 **round4/round5/round6 均已实际触发**：三轮 setter/solver-a/solver-b/judge 的提示词、工具调用、输出与题目内容经宿主 Gateway 发送至 DeepSeek API（`https://api.deepseek.com/v1`）；供应商留存、跨境合规与费用未深入评估。“测试连接”也向所填 Base URL 发请求。前序 mock 验证仅作接口回归，不能代表真实数据出境边界。
- 前序 mock 验证的临时回合、备份与 Key 已清理；round4/round5/round6 的控制台配置/Key/备份与 `artifacts/rounds/round4/`、`artifacts/rounds/round5/`、`artifacts/rounds/round6/` 保留在宿主，按敏感数据保护。round1–5 的网关配置未改；向某回合应用角色配置不会改写历史报告，只在下次复用该 round 网关时生效，且应用后必须重启网关。
- 本次更新时（round6 收尾后）7 台 `arena-*` VM 全部 Off（router/target-a/b 为 round1 实例；setter/solver-a/b/judge 为 round6 重建实例；round5 旧 VHDX 保留在 `artifacts/rounds/round5/vms/` 但不再挂载）；宿主 Gateway/Control 的 8080/8081 与 Ollama 11434 均未监听，仅 `arena_console`（v0.2.0）监听 `127.0.0.1:8765`。重启前确认 host 端口、round 配置与 token 匹配；若复用 round4/round5/round6 角色配置还需能访问外部 DeepSeek API；用完可停 VM。同名 VM 会被下一轮替换，复用固定名需先删旧 VM 对象再按新 manifest/seed 重建，历史磁盘保留但不再挂载。部署准备可用 `bootstrap/Deploy-CTFArena.ps1` 的 Plan/Preflight/Assets/Console 等阶段辅助，但它不启动网关/控制面/Ollama/回合流程。不需要把 Solver 网络接入真实互联网。
- **公开脱敏摘录**：[公开证据摘录说明](evidence/README.md) 记录了 `docs/evidence/round*/` 的收录范围；round1/3/4/5/6 的 `report.md`、`judge/facts.txt`、`judge/narrative.md`、`isolation/summary.json` 已镜像（round6 于 2027-01-01 新增，`docs/evidence/round6/` 已纳入本轮提交；入口见 §2.7）。`judge/facts.txt` 在 judge 运行前生成，round4–round6 的 facts 与 judge 叙述仍会出现“judge 尚未运行/用量另计”的时点表述；实际 judge 用量以 Gateway 审计/控制台为准（round6：1 步/4,868 tokens；已记录 control DB/gateway audit/console `gateway_usage`，报告模板尚未把 judge 用量单列为字段）。完整 `artifacts/`（含 `challenge*.json`、`report.json`、原始审计、种子、VM 磁盘等）只在本地并保持 gitignored；公开摘录由 `scripts/release_check.py` 扫描。若要把更多产物对外展示，先运行敏感模式扫描并人工检查；LLM 报告可能引用题目设计、usage 等信息，但不等于已脱敏。

## 5. 故障排查

| 现象 | 可能原因 | 处理 |
|---|---|---|
| `Check-Readiness.ps1` 报 `wsl=false` / `fullyReady=false` | WSL 运行时未安装（安装曾超时）；实验室不依赖 WSL；新脚本以 Hyper-V 为硬条件、WSL 可选 | 默认应 `labReady=true`、`ok=true`、exit 0；忽略 WSL 的 warning，确认 `hyperV=true`、`vmms` Running、交换机/VM 正常即可；只有显式要求 WSL 时才用 `-RequireWsl`（当前主机 exit 2）。不要为它重装系统或阻塞回合 |
| `Check-Readiness.ps1` 报 `hyperV=false` 或 `Get-VM` 失败 | Hyper-V 功能未启用/未重启，或当前会话权限未刷新 | 管理员运行 `bootstrap/Enable-Virtualization.ps1` 并重启；重新打开 DSH/确认 `Hyper-V Administrators` 成员；再跑 `Setup-LabHost.ps1` |
| 缺少 `Arena-*` 交换机、IP 或防火墙规则 | `Setup-LabHost.ps1` 未成功执行，或执行前 `vmms` 未运行 | 管理员检查 `Get-VMSwitch`/`Get-NetIPAddress`/`Get-NetFirewallRule`；重跑 `infra/Setup-LabHost.ps1`；不要改用 External/Default Switch |
| Azure VHD 启动后 cloud-init 不执行/无网络 | 该镜像 cloud-init 只使用 Azure datasource，忽略 `cidata` | 已知问题，已弃用；改用 `artifacts/images/ubuntu-24.04-arena-base.vhdx`（由通用 qcow2 转换） |
| VM 均为 Off 且 8080/8081/11434 不监听 | 回合结束后服务与 VM 已停止（round6 后仅控制台 8765 运行）；部署准备 MVP 只覆盖主机/资产/VM/控制台，不启动网关/控制面/Ollama/回合 | 需要重跑时按 §3.4 启动 Gateway/Control（正确 round 配置与端口）和 router/targets/solver；使用本地模型时启动 Ollama，使用 round4/round5/round6 角色配置时保证能访问外部 DeepSeek API；部署准备可先用 `bootstrap/Deploy-CTFArena.ps1` 的 Plan/Preflight/Assets/Console（§3.6）；不要直接运行未配置的服务 |
| 部署准备 Plan/Preflight 结果与预期不符 | 当前非管理员、Hyper-V 未启用/待重启、8080/8081 被占用、资产缺失或 pin 漂移、无 SSH 公钥、无明确 round | 先跑 `-Phase Plan -Json` 与 `-Phase Preflight -DryRun -Json` 看 `blockers/warnings/manualActions`；`-DryRun` 不写报告；非管理员/需重启时按返回的下一步以管理员执行并重启（除显式 `-AllowReboot` 外不自动重启）；8080/8081 占用在未运行时只算 warning；资产用 `-VerifyOnly -Offline` 核对哈希，pin 漂移默认硬失败，只有确认同源清单后才用 `-SkipHashUpdate`；Vms 有歧义时显式 `-RoundId`；详见 §3.6 |
| Deploy 的 `Host`/`All` 停在 exit 2 | 需要管理员权限或重启，或 Preflight 有硬阻塞 | 这是刻意的人工边界：按报告给的管理员/重启命令处理后重跑；`All` 的 `status` 可为 `partial`，不要用 `-AllowReboot` 以外的方式绕过；未验证干净机冷启动前不要当作一键安装器使用 |
| 资产下载/校验失败 | 网络超时、镜像源不可用、pin 漂移或缓存损坏 | 默认 URL 为固定 `release-20261213`，NJU 为回退；下载用 `.part`+重试+校验后原子移动，好文件不覆盖；损坏文件默认失败，只有 `-Force` 才从校验通过的新副本替换/重建；pin 漂移默认硬失败并打印两个哈希，只有 `-SkipHashUpdate` 才接受同源 manifest 漂移并记录；`-VerifyOnly` 不写、`-Offline` 禁止网络；详见 `deploy/README.md` |
| 部署后以为网关/控制面/Ollama/回合已就绪 | Deploy 只做主机/资产/VM/控制台准备 | 仍需按 §3.4 人工启动 Gateway/Control/Ollama（或外部 API）并进行回合创建/AI 流程；Deploy 不启动这些服务，也不保存/询问 API Key |
| 控制台打不开（`127.0.0.1:8765` 无响应） | 控制台进程未启动或已停止（它不会随网关/VM 自动启动） | 在 `ctf-arena` 目录运行 `python -m arena_console`；只访问 `http://127.0.0.1:8765`，不要改绑 `0.0.0.0` 或做端口转发 |
| 角色配置已应用但模型不生效/仍走旧模型/出现 403 | 网关未重启；选错了 round；该回合没有该 team；或请求了角色允许范围外的模型 | 确认对正确 round 应用并检查其网关配置（`console_*` 上游、`api_key_file`、`allowed_models`、`allowed_upstreams`、`model_map`）；手动重启对应 `python -m gateway --config ...`。round1 没有 `setter-ai` 和 Judge VM seed；`solver-c` 等未管理 team 不会改写；跨角色请求对方模型返回 403 是预期行为 |
| 审计中 `model` 显示 `qwen3:8b`，但实际使用 DeepSeek | VM cloud-init 预置名被网关 `model_map` 映射；这是配置差异而非泄漏（round5/round6 Judge 提醒可能妨碍人工审计） | 以 Gateway 审计的 `upstream`/`upstream_model` 和角色配置为准；报告中同时记录预置模型名与实际模型；后续可考虑统一模型标签/展示 |
| “测试连接”通过但 Agent 工具调用失败或设局失败 | 连接测试只验证基础 Chat Completions，不代表目标模型支持原生 tool calling 或能稳定写出合法 `challenge.json` | 当前 harness 验证过工具调用的模型为 `qwen3:8b`、`deepseek-flash`、`deepseek-v4-pro`（非广泛保证）；设局者必须产出合法 `challenge.json`，Judge 是文本输出；检查 runtime/gateway 审计，不要把连接测试当成工具兼容验证 |
| 怀疑控制台 Key/配置泄露 | 控制台无鉴权；Key 明文在 `artifacts/console/keys/`；“测试连接”会向用户填入的 URL 发请求；备份保留旧网关配置 | 立即停止控制台或限制为本机访问；移除暴露的 Key 文件/备份；轮换各角色 Key 并在控制台清除已保存 Key；检查 Base URL 是否被改；不要将控制台暴露到网络 |
| 空回复、无 tool_calls 或 solver 停滞 | 模型/运行时偶发异常（round2 solver-a/b；round3 solver-b 首次） | 记录一次失败尝试及用量；可在同一回合、同一组凭据/token 下以新 cloud-init instance-id 重启并记录运维操作；不要静默换队/换题；后续应增加自动重试和上限 |
| AI setter 输出 YAML/校验失败，或 init/deploy 报难度/泄漏错误 | 模型未严格按 JSON；层数/提示不合难度；hard 题面/提示出现操作名/别名（含诱饵）、结构指纹词/符号、层数/顺序模式或参数线索；出现恒等层（如 hex→url）；`caesar`/`railfence` 参数越界或 rot13 与 caesar 同时使用；deploy 的 `--difficulty` 与 `difficulty.txt` 不一致 | 校验器接受 JSON/YAML 并按当前难度校验；hard 必须恰好 6 层、10 候选中至少 1 个参数化、`hints=[]`、无 helper；错误会报字段+命中词或 solver/层/操作；按提示修正后用新 round ID 重新 init/deploy（deploy 读取 difficulty.txt，可选 `--difficulty` 必须一致）；不要绕过校验；失败尝试不计成功 |
| hard 校验通过但 Judge 认为实际难度仍低（round5）/仅认可成本上升（round6） | round5 旧规则校验只拒绝实际操作名/别名，不检查结构/语义指纹；round6 新规则已拒绝 10 操作名/别名（含诱饵）、结构指纹词/符号、层数/顺序模式与参数线索，但仍是词法/模式级，不等于语义级证明；Judge 对 round6 未宣布达到人类 hard、样本不足 | 记录 Judge 结论，不把“通过 hard 校验”等同于“足够难”；round6 工程上修复了指纹泄露并显著抬高成本（两 Solver token 合计约 5.2×、用时 1.45×/4.12×、步数 +2/+3），但仍需异构模型族、去故事化菜单对照、候选唯一性/无 fallback 门槛与静态反指纹量化；后续引入真实 Web/Pwn/二进制题型并做人类/跨模型校准；easy/standard 仍需真实回合验证 |
| setter 因 token 预算被截停，但已写出合法 `challenge.json` | 预算约束/收尾逻辑未完全拦住（round4 历史：旧默认 6 步/51374 tokens vs 40000，`token_budget_exhausted`，无正常 `final_answer`） | 如实记录为异常；可在 SSH 取回文件、宿主校验合法后决定是否继续（round4 如此处理）；不要静默忽略超限。新难度默认预算为 easy 8/40000/240、standard 10/80000/300、hard 14/160000/600（steps/tokens/wall，可 CLI 覆写并同步 control DB/gateway/round_secrets/manifests/VM seed）；round5 在旧 hard 预算内 6 步/61446 tokens、round6 在新 hard 预算内 8 步/74787 tokens、`final_answer`，均未复现超限，但**单次响应内 token 超限仍非硬截断**；仍需修复强制收尾/落盘确认与 `token_budget_exhausted` 产物规则。round6 setter 服务 exit 2 是未提交 flag 的 final_answer 既定返回码，不是失败 |
| solver 没有 `solve_encoding.py` / 不知道实际操作集 | 正常：仅 easy 预置 helper；standard 公开实际操作集但无 helper；hard 隐藏实际操作集/顺序/参数且无 helper（只给 10 个候选、参数范围与 6 层） | 这是按难度设计的预期行为，不是故障（round5 两 Solver 均自行编写枚举脚本；round6 两 Solver 自行写分析/搜索脚本，solver-a 宽搜索看到 base64/base64url 双路径，solver-b 做分层分析与 BFS）；standard/hard 由 Solver 自行写脚本枚举；不要为 standard/hard 临时注入 helper，否则会改变实验条件与难度；easy 才生成并保留全部 7 种基础操作的 helper |
| 控制台回合详情不显示难度标签 | round1–4 的 `challenge_design.json` 生成于难度分级之前，没有 `difficulty` 字段 | 属预期；round5 是首个 hard 回合、round6 为加固后 hard，均会记录 difficulty 并显示“困难”；不要为旧回合伪造字段 |
| Solver 只输出文字最终答案而未用工具 | prompt/模型没有按工具协议执行（round2 solver-a 现象） | round3 通过严格 system prompt + 辅助脚本 + `/no_think` 改善，但属于 harness 变更，必须在报告中声明；难度分级后 standard/hard 明确无 helper、需自行写脚本，hard 还隐藏实际操作集/顺序/参数并将候选扩为 10 个；长期应改进 agent 运行时容错，不把文字答案当 accepted |
| 隔离探测失败 | 交换机/路由器 nftables/SNAT/宿主防火墙配置漂移 | **停止回合**；冻结日志；检查 `Arena-*` 交换机、router 的 nftables、宿主防火墙、VM 网卡归属；修复后从干净快照/新回合重跑，不能带病计分 |
| Gateway 401/403/429/502/504 | token/模型白名单/预算/上游不可用（本地 Ollama 或外部 DeepSeek API 错误/超时/Key 文件问题） | 查 Gateway 配置/审计与 `/healthz`；本地查 `/api/tags`、`OLLAMA_MODELS`；外部查 `api_key_file` 路径/权限、`base_url` 与网络连通性；401 不打印 token；429 为预算耗尽（setter 的 round4 异常另见上）；不要通过放宽预算掩盖问题 |
| 宿主 Ollama 慢或显存不足 | 8 GB 显存限制、首次加载/并发 | 预热模型、减少并发、缩小模型/上下文；报告写明模型和限制；容量测试仍待做 |
| Judge 结论与实际事实矛盾 | 裁判为 LLM 叙述，可能幻觉或遗漏限制 | 以控制面 DB、Gateway 审计、隔离探测 JSON 为准；记录矛盾并要求人工复核；不要把 LLM 叙述当人工裁决 |
| 怀疑侧信道/虚拟化逃逸 | 本实验未做深度评估 | 立即停 VM/服务、保留日志与快照；不要在未评估情况下继续敏感运行；作为后续独立安全评估任务 |

## 6. 紧急停止（Kill Switch）

当发现跨区可达、flag/令牌泄露、宿主异常、资源失控或越界行为时：

1. 停止/保存所有实验室 VM（使用 Hyper-V 管理器或 `Stop-VM`；按现场情况先保存），记录时间；
2. 停止 Gateway、Control 与宿主 Ollama 对外服务；若使用外部云端 API，立即停止/限制相应上游、轮换或撤销已暴露的 Key 并控制费用；阻断/轮换本轮 token；
3. 断开或禁用相关 `Arena-*` 虚拟交换机/路由器网络（或在宿主防火墙将规则置为拒绝并记录）；
4. 保留 `artifacts/rounds/<id>/`（含 secrets 的隔离副本）、控制面 DB/日志、VM 快照与宿主事件日志；计算摘要后只读归档；
5. 检查宿主凭据/文件是否暴露；必要时轮换宿主相关凭据、云端 Key 与控制台每角色 Key（`artifacts/console/keys/`），并清理不再需要的控制台配置/备份（含 round4/round5/round6 备份）；控制台不要对外暴露；若曾建立临时 SSH 端口转发，立即关闭并记录；
6. 标记本回合无效；修复根因并通过隔离验收后，使用新 round ID、全新 flag/token 与干净 seed/VM 重跑；
7. 不覆盖原始证据；更正以追加勘误记录。

## 7. 当前限制与下一步工作

- [x] 核心组件、种子靶题、infra 生成器、本地控制台与部署契约离线测试通过（control 23、gateway 19、agent_runtime 35、seed 10、infra 61、console 4、deploy 27；合计 **179**，2027-01-01 复跑全过）；
- [x] Hyper-V、`Arena-*` 网络、基础 VHDX、7 台 lab VM 建立；
- [x] round1（人工种子题，2 Solver）双解出，最终隔离探测各 9/9；报告已生成；
- [x] round2 AI 设局尝试与失败证据留档，宿主校验器支持 JSON/YAML 映射并校验可逆性；
- [x] round3 复用 AI 设计，2 Solver 双解出（solver-b 一次运维重启），独立 Judge VM 生成叙述，最终隔离探测各 9/9；报告已生成；
- [x] 控制台四角色独立 AI 配置（Base URL/模型/超时/Key 保存、测试、应用、清除）与网关 `model_map`/`api_key_file` 实现；round4/round5/round6 均已应用四个角色真实 DeepSeek 配置；round4/round5/round6 后 `artifacts/console/api_profiles.json`、4 个角色 Key 文件与 `backups/round4-*`、`backups/round5-*`、`backups/round6-*` 保留在宿主（高敏，未自动清理）；
- [x] 前序临时回合 + 四个 mock 上游验证保留为接口/回归证据（跨角色 403、审计 `upstream_model` 且无 Key；当时临时配置已清理；round1–3 未改）；
- [x] **round4 全新 AI 设局 + 真实 DeepSeek API 四角色 E2E**：setter/solver-a/judge=`deepseek-flash`，solver-b=`deepseek-v4-pro`；VM 内 `qwen3:8b` 经 `model_map` 映射；全新题《三层封蜡的 Base32 假面》[base64,base32,rot13] 150 分；solver-a 2 步/2414 tokens/41.355s、solver-b 2 步/2809 tokens/46.120s，均首次 accepted；Judge VM 1 步/4151 tokens（非人工）；两机隔离 9/9；报告已生成；所有 VM Off；仅控制台 8765 运行；round1–3 未改；
- [x] **setter 预算超限异常已记录（round4）**：6 步/51374 tokens 超出 40000 token 预算（超出 11374，`token_budget_exhausted`，无正常 `final_answer`）；已写出合法 `challenge.json`，宿主 SSH 取回并校验后继续；这是未修复异常，不是正常成功路径；
- [x] 经用户批准后用真实 DeepSeek API 完成四角色数据出境与宿主侧 Key 访问（提示词/工具输出已发送至外部；供应商留存/跨境合规未评估）；各角色实际模型已写入 facts/report；
- [x] 非 `qwen3:8b` 模型的 tool calling 已在本 harness 验证 `deepseek-flash` 与 `deepseek-v4-pro`；其他模型仍未验证，不能泛化；
- [x] **AI 出题难度分级与 hard 加固实现（2027-01-01）**：`--difficulty easy/standard/hard`（默认 hard）；easy 2–3 层 + 公开操作集 + helper；standard 3–4 层 + 公开操作集、无 helper；hard **恰好 6 层**、10 候选（基础 7 种全部保留 + `base64url` + `caesar` + `railfence`）、至少 1 个参数化、`hints=[]`、无 helper、隐藏集合/顺序/参数、反指纹；全部难度每层非恒等、中间态可打印 ASCII；设局默认预算 easy 8/40000/240、standard 10/80000/300、hard 14/160000/600；Solver 默认预算 easy 8/60000/300s/30s、standard 10/100000/600s/45s、hard 12/160000/900s/60s，新增 `--solver-command-timeout` 并同步；控制台显示难度标签（round5/round6 显示“困难”，round1–4 无字段不显示）；infra 61/总计 179，离线测试全过；**round6 已真实运行加固后的 hard（见下条）；round5 为旧规则；round1–4 均未变且无 difficulty 字段/文件，不能作为 hard 验证；easy/standard 仍仅离线测试**；
- [x] **round5 首次真实 hard 回合（2027-01-01；旧规则 4–5 层/7 候选）**：全新 AI 题《折痕中的旗标》（hard；5 层 `rot13/base64/reverse/base85/url`、2 hints、150 分、无 helper、隐藏操作集/顺序）；setter 6 步/61446 tokens、`final_answer`、在旧 hard 120000/12/420s 预算内；solver-a 3 步/8757 tokens/47.637s、solver-b 4 步/9871 tokens/32.320s，均首次 accepted、无重试/重启并自行写枚举脚本；Judge 1 步/4616 tokens/2778 字符，接受结果但指出 hard 实际难度仍低、结构指纹泄底，并提醒 VM 模型标签与实际不一致（非人工复核）；隔离各 9/9；四角色外部 DeepSeek（数据已出境）；所有 VM Off、仅控制台 8765；round1–4 未改；旧产物不按新 hard 规则重验；脱敏证据见 `docs/evidence/round5/`；
- [x] **round6 hard 加固后首个真实回合（2027-01-01）**：全新 AI 题《钟楼胶片里的旧影》（hard；6 层 `base32/caesar:9/base64/hex/base85/railfence:3`、2 个参数化、`hints=[]`、150 分、无 helper、纯氛围故事）；setter 8 步/74787 tokens/39.169s、`final_answer`、在 14 步/160000 tokens/600s 预算内（exit 2 为既定返回码，不是失败）；solver-a 5 步/35748 tokens/69.177s、solver-b 7 步/61360 tokens/133.027s，均首次 accepted、无重试/重启/超时；较 round5 成本显著上升（两 Solver token 合计 97,108 对 18,628≈5.2×；分角色 4.1×/6.2×；用时 1.45×/4.12×；步数 3→5、4→7）；Judge 1 步/4868 tokens/3493 字符，未否决、认可成本显著上升，但明确样本不足、不能断言人类 hard；隔离各 9/9（含临时 SSH 转发例外，需审计记录）；四角色外部 DeepSeek（数据已出境）；所有 VM Off、仅控制台 8765；round1–5 未改；脱敏证据见 `docs/evidence/round6/`（已纳入本轮提交）；
- [x] **部署准备 MVP（2027-01-01）**：`bootstrap/Deploy-CTFArena.ps1`（Plan/Preflight/Host/Assets/Vms/Console/All）、`scripts/Get-CTFArenaAssets.ps1`、`deploy/deploy.config.json`、`deploy/tests`（27 项）与 CI 接入；Plan/Preflight/Assets/Host/Console 本地只读/幂等路径、资产哈希核对、小 qcow2 沙箱转换与坏 pin 拒绝已验证；`Check-Readiness.ps1` Hyper-V 硬条件/WSL 可选（默认 exit 0、`-RequireWsl` exit 2）；真实管理员/重启、冷下载、Deploy 建 VM、干净机全流程尚未验证；远端 CI 已通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）；
- [x] 公开脱敏证据镜像 `docs/evidence/round*/` 已含 round1/3/4/5/6（round6 于 2027-01-01 新增，`docs/evidence/round6/` 已纳入本轮提交；`docs/evidence/README.md` 已说明 judge facts 时点）；完整 `artifacts/` 仍仅本地并 gitignored；
- [ ] 人工复核 round3/round4/round5/round6 报告、round2 失败记录、round5 Judge 的难度/泄底结论与 round6 Judge 的成本/样本结论；确认 judge 用量字段（round4 4151/1、round5 4616/1、round6 4868/1）与 setter 预算超限处置规则；明确报告签署流程；
- [ ] 修复 setter token 预算约束/收尾路径（round4 超出 11374 tokens 后靠宿主 SSH 取回），为 `token_budget_exhausted` 产物制定明确规则；round5/round6 预算内完成不等于语义修复；round6 exit 2 的既定返回码需在报告中固定说明；
- [ ] 单次响应内 token 超限仍不是硬截断（round5 在旧 hard 120k、round6 在新 hard 160k 预算内完成，只说明本轮未越界）；需实际测试/改进预算强制收尾并验证单次响应边界；
- [ ] **继续校准 hard 难度与语义级防泄底**：round5 旧规则被 Judge 认为实际偏易且结构指纹泄底；round6 新规则拒绝 10 操作名/别名（含诱饵）、结构指纹词/符号、层数/顺序模式与参数线索，题面为纯氛围故事，工程上修复了指纹泄露并显著抬高成本，但 Judge 未宣布“已达到正常偏难”、样本不足，且反指纹仍是词法/模式级；需 3–4 个异构模型族、去故事化菜单对照、候选唯一性/无 fallback 门槛、静态反指纹量化报告、solver/validator 共享常量与预算利用率，并引入真实 Web/Pwn/二进制题型；不得把“通过 hard 校验/成本上升”写成难度已充分；
- [ ] **用真实模型运行 easy/standard**：当前仅 hard 有真实回合；easy/standard 只经离线测试，round3/round4 的旧 easy 风格不能当作新 easy 模式验证；
- [ ] 继续改进 setter harness（稳定输出合法 JSON/YAML、减少 `python -c` 换行错误）与 setter 输出稳定性；round4 全新 AI 回合已完成但伴随预算异常；round6 以 `final_answer` 完成（8 步/74787 tokens）；
- [ ] 为控制台增加本地访问鉴权与密钥保护（如 DPAPI/凭据管理器），清理遗留单配置 Key 文件；
- [ ] 扩展模板编码题之外的真实 CTF 题型；继续验证 hard 校验器对别名/语义泄漏的边界，并比较 2–3 个难度层级的实际难度；
- [ ] 增加 solver 异常自动重试/超时策略（带用量记录与次数上限），避免手工重启不透明；
- [ ] 创建 solver-c/target-c，测试 3 Solver + Judge + Setter 同时运行与资源容量；
- [x] 推送并观察更新后的远端 CI（七套测试 + deploy 烟雾，[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569) 等通过）；仓库已公开（Public）并发布 v0.1.0 Release（仅源码与文档；不含 artifacts/镜像/模型/截图/密钥）；公开前清单与安全设置见 [SECURITY.md](../SECURITY.md) 与 [发布/部署现状](github-oneclick-deployment.md)；
- [ ] 构建并验收完整的本地虚拟互联网服务区（内部 DNS/CA/Web/邮件/认证等）；
- [ ] 完成 `threat-model.md` §5 的剩余隔离验收项；安排侧信道/虚拟化逃逸与人工红队评估；
- [ ] 在部署准备 MVP（主机/资产/VM/控制台）之上，实现回合级启停、冻结、证据采集与清理的全自动编排；当前 Deploy 不启动 Gateway/Control/Ollama/回合流程；真实管理员/重启 Host、冷下载、Deploy 建 VM、干净机全流程仍需验收；
- [ ] 保持 WSL 不阻塞实验室；`wsl_prepare_image.sh` 标记/清理（需改代码时由 lead 安排）；
- [ ] 保持根 `README.md`、本手册与产物状态一致（由 lead 维护）。

## 8. 相关文档

- [架构设计](architecture.md)
- [赛制与角色规则](game-rules.md)
- [威胁模型与隔离验收](threat-model.md)
- [GitHub 发布与一键部署现状](github-oneclick-deployment.md)
- [公开证据摘录说明](evidence/README.md)
