# CTF Arena 部署准备（deploy/）

本目录和配套脚本把现有的 Hyper-V 主机构建、网络初始化、镜像准备、VM 创建和控制台启动串成一个**安全、分阶段、幂等、可测试**的部署入口。它不是“双击后无人值守”的安装器：启用 Hyper-V 需要管理员权限和重启，模型/API Key 必须由操作员输入，网关、控制面、Ollama 与回合启停仍按 [runbook](../docs/runbook.md) 人工执行。

> 状态（2027-01-01）：统一编排、资产下载校验、可选 WSL 的 readiness、部署契约测试与 CI 接入已完成**本地验证**；round6 真实回合也已完成。CI 工作流已更新，并已随本轮提交（`01c7e9f`）推送后通过 [CI run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13；七套 179 项 + 部署烟雾；首次 run `ff47e2e` 的烟雾退出码问题已修复）。本文档只描述已实测行为，未在真实管理员/重启路径上执行的部分在“人工边界”中列出。

## 文件

| 文件 | 作用 |
|---|---|
| [deploy.config.json](deploy.config.json) | 固定版本资产 URL/SHA-256、工具版本、路径、网络/VM/控制台/round 默认值、阶段与退出码说明。无密钥、无本机绝对路径。 |
| [Deploy-CTFArena.ps1](../bootstrap/Deploy-CTFArena.ps1) | 统一入口：`Plan / Preflight / Host / Assets / Vms / Console / All`。 |
| [Get-CTFArenaAssets.ps1](../scripts/Get-CTFArenaAssets.ps1) | 资产校验/下载/解压/转换；`-VerifyOnly`、`-Offline`、`-Force`、`-SkipHashUpdate`、`-ConfigPath`。 |
| [Check-Readiness.ps1](../bootstrap/Check-Readiness.ps1) | Hyper-V 为硬条件、WSL 可选；新增 `-RequireWsl` 与 `labReady` 字段。 |
| [test_deploy_contract.py](tests/test_deploy_contract.py) | 离线配置/哈希/脚本契约、Plan/Preflight dry-run、只读资产校验、Readiness、CI 契约测试。 |
| [ci.yml](../.github/workflows/ci.yml) | 六套既有离线测试（152 项）+ deploy 测试（27 项）+ parser（含 `scripts`、`deploy`）+ Plan/Preflight dry-run 烟雾检查。 |

## 快速命令

在仓库根目录，Windows PowerShell 5.1（`powershell.exe`）或 Windows 上的 PowerShell 7 均可：

```powershell
# 1) 只读计划（默认阶段就是 Plan）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Plan -Json

# 2) 只读预检（不写报告）；去掉 -DryRun 才会写 artifacts/deploy/preflight-*.json
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Preflight -DryRun -Json

# 3) 仅校验本机现有资产（不下载、不改文件）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline -Json

# 4) 查看 Host 将做什么（只读；已配置时直接报告 alreadyConfigured）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Host -DryRun -Json

# 5) 控制台幂等检测（当前控制台已健康时只报告 alreadyRunning，不杀进程）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Console -Json

# 6) 仅创建缺失 VM 的预览（当前 round 的已有 VM 会被跳过，不会删除/重建）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Vms -DryRun -Json -RoundId round5

# 7) readiness（当前主机默认应 exit 0；-RequireWsl 恢复旧语义，当前应 exit 2）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Check-Readiness.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Check-Readiness.ps1 -RequireWsl
```

真正的管理员/重启步骤（**不要在未确认当前状态时直接运行**）：

```powershell
# 以管理员打开 PowerShell；仅当 Hyper-V 或实验网络尚未配置时才会改动主机
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Host
# 按提示重启后，再运行（或使用 -AllowReboot 显式允许 Host 请求重启）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Host
# 下载/校验/转换资产（缺少时才下载；约 580 MB 镜像 + 2 GB VHDX）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Assets
# 准备 round 后，只创建缺失的 VM
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Vms -RoundId <round-id>
# 启动/确认控制台
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Console
# 或按依赖顺序执行 Preflight -> Host -> Assets -> Vms -> Console
powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase All -RoundId <round-id>
```

## 阶段、退出码与报告

| 阶段 | 行为 | 是否改主机/文件 | 需要管理员 |
|---|---|---|---|
| `Plan` | 输出有序阶段、前置条件、将执行的命令；不做主机探测 | 否 | 否 |
| `Preflight` | 检查 OS/版本、PowerShell、管理员、Hyper-V、CPU 虚拟化、重启挂起、内存、磁盘、Python/Node、端口、控制台健康、资产、SSH 公钥；分类阻塞/警告/人工动作 | 仅写 `artifacts/deploy/preflight-<UTC>.json`（`-DryRun` 不写） | 否 |
| `Host` | 已配置则跳过；否则复用 [Enable-Virtualization.ps1](../bootstrap/Enable-Virtualization.ps1)（`-SkipWsl -NoDistro`，WSL 保持可选）与 [Setup-LabHost.ps1](../infra/Setup-LabHost.ps1)；不自动重启（除非显式 `-AllowReboot`）；缺管理员时返回明确下一步 | 仅管理员路径；`-DryRun` 只展示 | 仅当需要改动时 |
| `Assets` | 调用资产脚本；`-DryRun` 只展示 | 缺文件/`-Force` 时写 `artifacts/`；`-DryRun` 否 | 否 |
| `Vms` | 只对选中 round 的 `manifest*.json` 中**缺失** VM 调用 [New-ArenaVms.ps1](../infra/New-ArenaVms.ps1)；已有同名 VM 由该脚本跳过，从不删除/重建；不启动 VM | 仅创建缺失 VM；`-DryRun` 否 | 否（需 Hyper-V 访问权限） |
| `Console` | 请求 `/api/health`；健康则跳过并保持进程不动；未运行则启动并等待健康，日志/PID 写 `artifacts/deploy/` | 仅未运行时启动；`-DryRun` 否 | 否 |
| `All` | 按 Preflight → Host → Assets → Vms → Console 执行；在管理员/重启边界停下并给下一步 | 同各阶段 | 视边界 |

退出码（`Deploy-CTFArena.ps1` 与资产脚本一致）：

| 退出码 | 含义 |
|---|---|
| `0` | 阶段完成 / 计划生成 / Preflight 无硬阻塞 |
| `1` | 配置错误、意外异常或子脚本意外失败 |
| `2` | 受阻或部分完成：Preflight 硬阻塞、管理员/重启边界、Vms 未选定 round、资产校验或准备失败 |

`Check-Readiness.ps1` 只返回 `0`（`ready.ok`）或 `2`。

报告：

- 非 `-DryRun` 且非 `Plan` 时，Deploy 写入 `artifacts/deploy/<phase>-<UTC>.json`（或 `-ReportPath`）；`Plan`、所有 `-DryRun` 不写任何文件（`-Json` 时 stdout 只有一份 JSON）。
- `All` 的报告顶层 `checks` 是 Preflight 快照，`blockers/warnings/manualActions` 是最终仍未解决的问题；Preflight 的完整结果保留在 `phases.Preflight`。
- 资产脚本的 JSON 输出由 Deploy 捕获后嵌入 `phases.Assets`；单独运行资产脚本时可显式传 `-ReportPath`。
- 当前主机实测报告：`artifacts/deploy/preflight-20270101-041250.json`、`artifacts/deploy/console-20270101-041252.json`（gitignored）。

## 资产固定与哈希策略

固定版本来自 2027-01-01 的官方来源查证，并与本机现有 `artifacts/` 实际 SHA-256 核对一致：

| 资产 | 固定 URL / 来源 | SHA-256 / 版本 | 本机核对 |
|---|---|---|---|
| Ubuntu 24.04 server cloud image (amd64, qcow2) | `https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img`（镜像回退 `https://mirrors.nju.edu.cn/ubuntu-cloud-images/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img`） | `ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2`，607870464 字节 | 实算一致 |
| Ubuntu `SHA256SUMS`（pinned release） | `https://cloud-images.ubuntu.com/releases/noble/release-20261213/SHA256SUMS`（NJU 对应路径） | 文件 SHA-256 `92a88f15c9b7356c5dc7bb4e5a6cbfcc8c0a990654cd68c671fb9804a7a7913d`，7843 字节；清单中 amd64 条目为 `ce8aacfc…` | 与本地 `artifacts/images/SHA256SUMS`、`NJU-SHA256SUMS-cloud` 字节一致 |
| `qemu-img` 2.3.0 for Windows x64 | `https://cloudbase.it/downloads/qemu-img-win-x64-2_3_0.zip`（来源页 `https://cloudbase.it/qemu-img-windows/`；当前 Microsoft Azure Local 文档也引用同一 URL） | 压缩包 `8dc1c69d9880919cdad8c09126a016262d4a9edf48b87a1ef587914fe4177909`，3613527 字节；`qemu-img.exe` `0021c726…` | 重新下载后实算一致；解压出的 7 个文件逐一核对 |
| 基础 VHDX | `artifacts/images/ubuntu-24.04-arena-base.vhdx` | 期望 8 GiB 虚拟盘（8589934592 字节）；已存在时校验存在/最小大小/`qemu-img info` 格式与虚拟大小；`sha256` 默认为空（可选 pin） | 现有文件 2155872256 字节、vhdx、8.0G 虚拟；SHA-256 `0b544849…` 等于 `knownBuilds` 记录，仅作来源记录，不作硬门槛 |

**为什么 VHDX 哈希是可选的**：VHDX 头包含非确定性内容，`-Force` 重建后哈希会变化；若把现有哈希写死为门槛，重建后 `VerifyOnly` 会误报。故默认校验语义属性（格式/虚拟大小/最小大小），需要逐字节 pin 时再填写 `baseVhdx.sha256`。现有本地构建哈希已记录在 `knownBuilds`。

**构造方式**：`qemu-img` 2.3 不支持 resize VHDX。资产脚本把已验证的 qcow2 复制到临时工作文件，用 `qemu-img resize` 把临时 qcow2 调到 `virtualSize`（默认 `8G`），再 `qemu-img convert -f qcow2 -O vhdx -o subformat=dynamic` 生成 `.part`，校验后原子移入目标位置；**不会修改源 qcow2**。临时文件在成功或失败后都会清理。

**哈希漂移 / 频道策略**：默认使用固定的 `release-20261213` URL（官方目录与该 release 的 `SHA256SUMS` 在 2027-01-01 一致），因此不会随 `current`/`release` 频道更新而漂移；配置中的 `drift.currentChannel*` 仅作迁移参考，**不会自动与 pinned 哈希混用**。若下载/校验时发现同源 `SHA256SUMS` 的镜像哈希与配置 pin 不同：

- 默认直接失败并说明两个哈希（硬失败，不覆盖已有文件）；
- 显式传 `-SkipHashUpdate` 时才接受同源清单的哈希，并在报告 `drift.detected=true`、`warnings` 中记录；下载新镜像时，只有在发生漂移且给了 `-SkipHashUpdate` 才会尝试 `currentChannelImageUrls`；
- 迁移到 `release/current` 时，应同时更新配置中的镜像 URL、`SHA256SUMS` URL 与 pin，复核后再使用 `-SkipHashUpdate`；不要只改 URL。

**下载与覆盖安全**：下载使用 `.part` 临时文件、连接/读写超时（默认 30s/180s，配置可调）、最多 3 次重试；只有哈希校验通过后才替换目标。已有好文件不会重下；已有损坏文件默认失败且**不覆盖**。`-Force` 才允许从已校验的新副本替换损坏的缓存、重建已存在的 VHDX；`-Force` 不会重新下载仍然有效的 qcow2/zip。`-VerifyOnly` 永不下载/解压/重建；`-Offline` 禁止一切网络操作（本地解压/转换仍允许）。未知/额外文件不会被删除；解压仅写入 `artifacts/tools/qemu-img/`，并拒绝归档内路径穿越式文件名。

## 边界与安全默认

- **不会自动提权、不会自动重启**：Host 需要管理员但当前非管理员时返回 exit 2 与提权命令；启用 Hyper-V 后需要重启时返回 exit 2 与重启说明。只有显式 `-AllowReboot` 才会在确实需要时调用 `Enable-Virtualization.ps1 -Restart`（15 秒后重启）。`All` 在此边界停下。
- **不会保存/询问密码或 API Key**：模型与密钥由操作员在控制台或供应商配置中填写；`Preflight` 只检查 SSH 公钥是否存在且格式合理，从不读取/打印私钥。
- **不删除、不重建 VM**：`Vms` 只对缺失名称调用 `New-ArenaVms.ps1`；脚本对已存在 VM 直接跳过。选择 round 有歧义（多个 round 都有 manifest）时要求 `-RoundId`，不会猜；单个 round 才自动选中。缺 seed ISO、基础 VHDX 或 Hyper-V 未就绪时先报阻塞，不进入创建。
- **不杀进程**：`Console` 在 `/api/health` 不是健康 CTF Arena console 但端口被占用时直接阻塞，仅提示人工处理；已健康则跳过。只有本次新启动且超时未健康时，才清理本端口上命令行明确匹配 `arena_console` 与本次端口的进程。启动用分离的 `cmd.exe` 包装器写日志/PID，避免长驻进程继承调用方 stdout 导致 CI/捕获调用挂起；PID 文件写实际监听 PID（如可发现）。
- **不启动网关/控制面/Ollama/回合**：`All` 完成后仍需按 runbook 启动这些服务；报告会给出下一步。
- **只写允许范围**：Deploy/资产脚本只写 `artifacts/deploy/`、`artifacts/images/`、`artifacts/tools/qemu-img/`（以及新建 VM 时的 `artifacts/rounds/<id>/vms/`，由既有 `New-ArenaVms.ps1` 负责）；不触碰 `docs/`、`infra/` 等。

## Check-Readiness.ps1 变更（供文档同步）

- 新增 `-RequireWsl` 开关；默认 **Hyper-V 为硬条件、WSL 可选**：`labReady = Hyper-V ready`，`ok = labReady && (!requireWsl || wslReady)`；退出码 0 当且仅当 `ok`，否则 2。
- 报告保留原有字段并新增：
  - 顶层：`labReady`、`requireWsl`；
  - `ready` 下：`labReady`、`requireWsl`、`ok`、`blockers`、`warnings`（保留 `hyperV`、`wsl`、`fullyReady`，其中 `fullyReady` 仍表示 Hyper-V 与 WSL **都**就绪）。
- 当前主机（Hyper-V 已就绪、WSL 未安装）：默认 exit **0**（`hyperV=true, wsl=false, labReady=true, fullyReady=false, ok=true`，WSL 不可用只是 warning）；`-RequireWsl` exit **2**（blocker 为 WSL 不可用）。报告仍写 `artifacts/readiness.json`（可用 `-OutputPath` 改写）。

## 测试与 CI

本地命令：

```powershell
python -m unittest discover -s deploy/tests -v
python scripts/release_check.py
```

CI（[ci.yml](../.github/workflows/ci.yml)）保持原有六套离线测试命令不变，新增：

- `deploy/tests`（契约、配置/现有资产哈希、Plan/Preflight dry-run JSON、只读资产校验、Readiness、CI 契约）；
- PowerShell parser 目录扩展为 `bootstrap, infra, scripts, deploy`（`powershell` 5.1）；
- `compileall` 加入 `deploy`；
- windows-latest 上的 `Plan -Json` 与 `Preflight -DryRun -Json` 烟雾步骤：断言 JSON、退出码、`phase/status/dryRun/checks/blockers` 关系，并断言没有写出 `artifacts/deploy` 文件。托管 runner 无 Hyper-V/非管理员时 Preflight 优雅返回 2，烟雾步骤接受 0 或 2；其 `blockers` 非空由断言覆盖。
- 测试步骤标签不再写死总测试数（原“117 tests”改为描述性名称）。

测试设计约束：非 Windows 或找不到 Windows PowerShell 时跳过动态检查；本地资产哈希仅在 `artifacts/` 存在时断言；不运行任何非 dry-run 的 `Host`/`Vms`/`All`，不启动/停止控制台，不下载资产；显式报告写到临时目录。`test_tampered_manifest...` 仅用 `VerifyOnly` 与临时配置验证漂移检测与 `-SkipHashUpdate`，不覆盖镜像。

### 本地实测记录（2027-01-01，当前 lab host；非管理员）

- `Plan -Json`：exit 0；5 个有序阶段（Preflight→Host→Assets→Vms→Console）、10 条命令、8 条前置条件、6 条备注；`reportPath=null`；无文件写入。
- `Preflight -DryRun -Json`：exit 0；19 项检查；0 硬阻塞；开始时 2 警告——`rebootPending`（仅 `PendingFileRenameOperations` 信号，可能与本实验无关）与 `admin`（当前非管理员，但 Hyper-V/实验网络已配置，Host 会跳过）；无报告文件写入。并行工作开展后（8080/8081 已被网关/控制面监听）再次实测为 4 警告（新增 `servicePort8080`、`servicePort8081`，仅警告不阻塞），仍 exit 0。
- `Preflight -Json`：exit 0，写出 `artifacts/deploy/preflight-20270101-041250.json`。
- `Host -DryRun -Json`：exit 0，`phases.Host.status=alreadyConfigured`（Arena-* 交换机类型、宿主 IP、防火墙规则均已存在），未调用任何 Host 子脚本。
- `Assets -VerifyOnly -Offline -Json`：exit 0；`ce8aacfc…` 镜像哈希匹配；`SHA256SUMS` pin 匹配；`qemu-img 2.3.0`；VHDX 2155872256 字节 / 8589934592 虚拟字节 / `vhdx`；未写文件。
- `Get-CTFArenaAssets.ps1`（无开关）：exit 0，幂等跳过解压与转换；资产树无变化。用临时小 qcow2 + `file://` URL 的沙箱配置跑通了下载→校验→解压→`resize`+`convert`→VHDX 64 MiB 虚拟；`-Force` 重建产生新哈希；坏 pin 时 `VerifyOnly` exit 2 且不覆盖镜像，`-SkipHashUpdate` 才接受同源清单并记录 drift；缺失资产 `VerifyOnly` exit 2 且不创建目录。
- `Console -Json`（非 dry-run）：exit 0；`action=alreadyRunning`，识别到当前控制台并跳过，原有控制台进程保持健康；写出 `artifacts/deploy/console-20270101-041252.json`。另以临时配置在 8766 端口实测了“未运行→启动→健康→再次运行 alreadyRunning”路径（报告记录监听 PID、日志与 `console.pid`），验证后仅停止本次启动的测试进程并确认 8765 原控制台未受影响；未在正式配置上启动第二个控制台。
- `Vms -DryRun -Json -RoundId round5`：exit 0，`phases.Vms.status=allVmsExist`；测试时 round5 的 3 个 manifest 共 4 台 VM（setter/solvers/judge）均已存在，未调用 `New-ArenaVms.ps1`。round6 随后按固定 VM 名重建了 setter / solver-a / solver-b / judge（旧 round5 VHDX 仍保留）；`arena-router` 与 `arena-target-a/b` 仍是 round1 VM。
- 无 `-RoundId` 的 `Vms -DryRun`：exit 0，明确 `needsRound`（检测到 round1–round5 都有 manifest，要求操作员指定），不会猜。
- 非管理员拒绝路径（临时配置把交换机/宿主 IP 改成不存在的名称，仅用于不改主机的测试）：Preflight exit 2（`admin` blocker，`remediableBy=Host`）；`Host -Json` exit 2、`actions=[]`、未调用子脚本；`All -Json` 在 Host 处停下（`Preflight=blocked, Host=blocked`），exit 2。
- `All -DryRun -Json`：exit 0，`status=planned`，各阶段均为只读计划（当前主机上 Host=alreadyConfigured、Vms=allVmsExist、Console=alreadyRunning）。
- `Check-Readiness.ps1`：默认 exit 0（`labReady=true`，`fullyReady=false`）；`-RequireWsl` exit 2。
- 验证期间 round6 正由 lead 运行（arena-router、solver-a/b、target-a/b 等运行，8080/8081 监听；随后全部收尾停止）；本工具的 dry-run/校验均为只读，未停止或修改这些 VM/服务/进程。当前收尾后 Plan/Preflight 的端口占用警告回到预期状态（本机无 8080/8081 监听）。
- `deploy/tests`：27 项全部通过（约 43–46 秒；包含只读的现有资产哈希校验与 PowerShell 行为检查）。
- 七套离线测试本地复跑通过：control 23、gateway 19、agent_runtime 35、seed-header-gate 10、infra 61、arena_console 4、deploy 27，合计 **179 项**（用项目 `.venv` 运行；全局 Python 缺 `pycdlib` 时 infra 会报 7 个导入错误）。
- `python -m compileall -q control gateway agent_runtime challenges infra arena_console scripts deploy` 与 `node --check arena_console/static/app.js` 通过；Windows PowerShell 5.1 Parser 覆盖 `bootstrap, infra, scripts, deploy` 共 6 个 `.ps1`，全部通过。
- `python scripts/release_check.py`：最初基线（109 文件）PASS；本轮改动全部暂存后（121 个跟踪文件、108 条相对链接）再次 PASS。CI 工作流已通过本地 YAML 解析（PyYAML），并已随 `01c7e9f` 推送后通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)。

## 人工边界与未验证项

- **未在真实管理员/重启路径上执行 Host**：本机 Hyper-V 与实验网络已配置，因此 `Host` 只能做 `alreadyConfigured` 幂等路径和 `-DryRun`；`Enable-Virtualization.ps1 -Restart`、`Setup-LabHost.ps1` 的真实启用/重启/建网未在本次验证中触发。首次在干净 Windows 11 上部署仍需管理员按提示执行并重启，再复跑 `-Phase Host`/`-Phase All`。
- **未实际下载 580 MB 镜像**：固定 URL 只做了 HTTP HEAD 与官方 `SHA256SUMS` 查证；现有本机镜像/zip 已实算校验；完整下载→转换用临时小 qcow2 沙箱验证。真实冷启动下载耗时/网络中断行为未在本机触发（但下载函数有超时/重试/`.part` 原子替换逻辑）。
- **真实管理员/重启等路径未验证**：新 CI 已随 `01c7e9f` 推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（含部署烟雾），`release_check` 与七套测试在本地/CI 均通过；但真实管理员/重启 Host、580 MB 冷下载与干净机器完整部署仍未验证。
- **未真实启动/停止 VM，未改 `artifacts/rounds`**：当前 round5 的 VMs 由其他工作流维护；`Vms` 仅做 dry-run/只读探测。`Vms` 真实“创建缺失 VM”路径未在本机执行（避免影响现有 7 台 VM）——代码复用已存在且已验证的 `New-ArenaVms.ps1`。
- **未验证的真实环境**：干净机器冷启动、非管理员组的 Hyper-V 访问、Linux/macOS（不支持，Hyper-V 仅 Windows）、真实重启后的主机网络、模型/API Key 配置、网关/控制面/Ollama 启动与回合流程（仍按 runbook 人工执行）。
- **`Preflight` 的 `rebootPending` 判定**以常见注册表信号为准；当前仅 `PendingFileRenameOperations` 有内容，报告为 warning 而非阻塞。`VirtualizationFirmwareEnabled=False` 在 Hyper-V/VBS 运行时会误报，当前按“hypervisor 已存在”处理为通过，不作为阻塞。
- **`All` 的 Vms 缺省**：无 `-RoundId` 且存在多个 round 时，Vms 会阻塞并继续到 Console，最终 exit 2 且 `status=partial`；这是有意的“不假装完成”。

## 文档集成需要同步的事实

- 新入口与参数：`bootstrap/Deploy-CTFArena.ps1`（`-Phase Plan|Preflight|Host|Assets|Vms|Console|All`，`-DryRun`、`-ConfigPath`、`-RoundId`、`-ReportPath`、`-AllowReboot`、`-PythonPath`、`-Json`）；`scripts/Get-CTFArenaAssets.ps1`（`-VerifyOnly`、`-Offline`、`-Force`、`-SkipHashUpdate`、`-ConfigPath`、`-ReportPath`、`-Json`）。
- 新配置/测试/CI：`deploy/deploy.config.json`、`deploy/README.md`、`deploy/tests/`、`.github/workflows/ci.yml`。
- `Check-Readiness.ps1` 字段/语义变化（见上节）：默认 exit 0 for Hyper-V-ready/WSL-absent；`-RequireWsl` 回到旧语义；`ready.fullyReady` 保留但不再决定退出码；新增 `labReady`、`requireWsl`、`ready.ok`、`ready.blockers`、`ready.warnings`。
- 资产事实：固定 `release-20261213` URL 与哈希、NJU 镜像回退、`qemu-img 2.3.0` 的 Cloudbase URL 与哈希、基础 VHDX 8 GiB 虚拟盘与可选哈希策略；`artifacts/` 仍不入库、不分发。
- 边界：未实现完全无人值守；管理员 + 重启 + 模型/密钥仍是人工步骤；`All` 不启动网关/控制面/Ollama/回合。
