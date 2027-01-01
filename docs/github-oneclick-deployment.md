# GitHub 发布与一键部署现状（2027-01-01，round6 更新）

> 初版为 2026-12-31 的可行性评估；2027-01-01 更新为**当前现实**：round5（首次真实 `hard`）、round6（hard 规则加固后首个真实回合）、部署准备分阶段编排 MVP 与 179 项离线测试已完成。仓库已公开于 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)（Public）；首个公开版本为 [v0.1.0](https://github.com/666laonainaiguoma/ctf-arena/releases/tag/v0.1.0)（仅源码与文档）。**统一的一键部署编排已从“尚未实现”变为“已实现分阶段编排 MVP 并完成本地验证”；但真实管理员/重启、真实冷下载、由 Deploy 真正建 VM 与干净机器全流程尚未验证，完全无人值守仍不现实。** 详细命令/退出码/资产策略以 `deploy/README.md` 为准；本文只记录现状、已验证边界、剩余缺口与运行入口。

## 结论

| 目标 | 当前状态 | 说明 |
|---|---|---|
| 把源码、文档、控制台与脚本放到 GitHub | 已完成（Public） | 已公开于 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)（`main`，Public）；MIT LICENSE、NOTICE、requirements、CI、`.gitignore`、脱敏证据与 `scripts/release_check.py` 已入库；CI 通过。**已发布 v0.1.0 Release（仅源码与文档）**。 |
| Windows 11 上“分阶段一键部署” | **MVP 已实现并本地验证** | `bootstrap/Deploy-CTFArena.ps1`（Plan/Preflight/Host/Assets/Vms/Console/All）+ `scripts/Get-CTFArenaAssets.ps1` + `deploy/deploy.config.json` + 27 项部署契约测试；Plan/Preflight/Assets/Host/Console 只读/幂等路径与资产校验已本地实测。 |
| 完全零交互、双击一次完成所有部署 | **不可行/不现实** | 启用 Hyper-V 必须管理员权限并重启；模型/API Key 必须由操作员填写；网关、控制面、Ollama 与回合流程仍人工。Deploy 只做准备，不自动提权/重启/杀进程/启动服务。 |
| 真实管理员/重启/冷下载/干净机全流程 | **未验证** | 未执行真实管理员/重启 Host、未真实冷下载约 580 MB、未用 Deploy 真正创建 VM、未在干净 Windows 11 走完部署；CI 已更新并随本轮提交推送通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）。 |
| macOS/Linux 一键部署同一套 Hyper-V 实验 | 不支持 | Hyper-V 仅 Windows 11 Pro（/Enterprise/Education）；需要另做 KVM/libvirt 后端。 |
| 在仓库中分发现成 VHDX、镜像和模型 | 不建议/当前未做 | 体积、许可证与 GitHub 限制都不合适；资产/镜像/模型不随仓库分发，仓库已公开并发布 v0.1.0 Release（仅源码与文档）。 |
| 把控制台作为默认管理入口 | 已实现，仍无鉴权 | 本地 Web 控制台默认 `127.0.0.1:8765`，Deploy 的 Console 阶段可在未运行时分离启动并写日志/PID；控制台无登录鉴权、Key 明文于 `artifacts/console/keys/`。 |

**当前路线**：发布“可复现的源码 + 分阶段部署准备 MVP + 控制台”，镜像/模型作为本地下载项；不把“完全无人值守的一键部署”作为卖点。

## 当前发布状态（2027-01-01）

**已完成：**

- 已公开于 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)（`main`，Public；提交历史见 `git log`，不在此内嵌易过期的哈希）；**v0.1.0 Release 已发布（仅源码与文档）**；
- MIT `LICENSE`（Copyright 2027 CTF Arena contributors）与第三方 `NOTICE`（Ubuntu cloud 镜像、qemu-img、Ollama 模型、DeepSeek API、Windows/Hyper-V 均不随仓库分发）；
- 根 `requirements.txt`、`requirements-dev.txt` 与 `infra/requirements.txt`；`.gitignore` 已加固（`artifacts/`、`.venv/`、缓存、`*.pyc/pyo`、`.env*`、日志、SQLite、VHDX/VHD/VMDK/ISO/qcow2、`keys/`、临时测试目录与 IDE/OS 杂物）；残留测试目录已清理；
- `docs/evidence/` 已镜像 round1、round3、round4、round5 与 round6 的脱敏文件（`report.md`、`judge/narrative.md`、`judge/facts.txt`、`isolation/summary.json`）；round6 的脱敏文件已创建并**纳入本轮提交**（入口见 [公开证据摘录说明](evidence/README.md)）；round2 没有可镜像的报告/裁判/隔离文件；完整 `artifacts/` 仍仅本地并保持 gitignored；
- `scripts/release_check.py` 扫描已跟踪内容（无 `artifacts/`/`.venv/`/密钥/数据库/镜像/ISO/log；无真实 flag、API Key、私钥、Bearer、`token_sha256`、本机绝对路径；Markdown 相对链接指向已跟踪内容）。**本轮文档同步后已运行，当前 tracked 树（含本轮提交的 deploy 文件与 round6 证据）通过；发布前推送/提交后仍应复跑**；
- **旧版 CI 首次远端运行已通过**（[run 53082205931](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53082205931)，Windows / Python 3.12 与 3.13 均 success）。该次运行对应更新前的六套测试与旧版工作流；**本轮更新后的 CI 已随 commit 01c7e9f 推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13；七套 179 项 + 部署烟雾）；首次 run ff47e2e 因烟雾脚本继承了 Preflight 的预期 exit 2 而失败，已在 01c7e9f 显式 exit 0 修复**。

**当前更新后 CI 的内容（已推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）：**

- 七套离线测试：control 23、gateway 19、agent_runtime 35、seed-header-gate 10、infra 61、arena_console 4、deploy 27（合计 **179**）；
- `compileall` 加入 `deploy`；PowerShell parser 目录扩展为 `bootstrap, infra, scripts, deploy`；`node --check arena_console/static/app.js`；`python scripts/release_check.py`；
- windows-latest 上的 `Plan -Json` 与 `Preflight -DryRun -Json` 烟雾：断言 JSON、退出码 0/2、`phase/status/dryRun/checks/blockers` 关系，并断言未写出 `artifacts/deploy` 文件；测试步骤标签不再写死总测试数。

**仍未完成 / 仍缺：**

1. **完全无人值守的部署**：管理员权限 + 重启、模型/API Key、网关/控制面/Ollama 启动、回合创建与 AI 流程仍人工；Deploy 是分阶段编排，不是一键安装器；
2. **真实部署路径验证**：真实管理员/重启 Host、真实冷下载约 580 MB、由 Deploy 真正创建 VM、干净机器完整部署、真实重启后的主机网络；
3. **回合级编排**：Deploy 不启动网关/控制面/Ollama，也不做回合级启停、冻结、证据采集、清理或 Judge 流程；`All` 只到 Console 阶段；
4. **控制台访问控制与密钥保护**：控制台无登录鉴权，round4/round5/round6 的 Key 明文可能保留在本机 `artifacts/console/keys/`；仅依赖本机用户目录权限与回环绑定，未实现 DPAPI/凭据管理器；
5. **第三方再分发审查**：当前仓库不包含任何第三方二进制、镜像或模型；若未来在 Release 分发，需复核 QEMU（GPL）、Ubuntu、Ollama/模型许可与数据出境要求；
6. **难度/样本限制（发布必须保留）**：round6 工程上修复了指纹泄露并把成本显著抬高（两 Solver token 合计约 **5.2 倍**，分角色 4.1×/6.2×；用时 1.45×/4.12×；步数 3→5、4→7），但 Judge 仅认可成本显著上升（“可以说明 hard 规则的有效性”），**未宣布“已达到正常偏难”，并明确样本不足、不能断言人类 CTF hard**；仍是模板编码题、2 个 DeepSeek 同族 Solver，Judge 非人工；round5 旧 hard 被 Judge 认为偏易/结构指纹泄底，其旧产物不按新 hard 规则重验；easy/standard 仍仅离线测试；
7. **人工例外通道**：round6 探测经 `arena-router` 建立宿主本机临时 SSH 端口转发做只读探测（未改 VM 网络/nft/路由，探测后关闭）；Judge 建议独立审计记录，需按 runbook/threat-model 披露。

> 远端 CI 记录：本轮更新后的工作流已随 `01c7e9f` 推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13；七套 179 项 + 部署烟雾）。首次新 CI run（`ff47e2e`）因部署烟雾脚本继承了 Preflight 在非实验 runner 上的预期 exit 2 而失败；`01c7e9f` 显式 `exit 0` 后重跑通过。

## 已实现的部署准备 MVP

**文件（本轮已提交并推送，commit `01c7e9f`；`deploy/` 下文件与两个脚本为新增）：**

| 文件 | 作用 |
|---|---|
| [bootstrap/Deploy-CTFArena.ps1](../bootstrap/Deploy-CTFArena.ps1) | 统一入口：`Plan / Preflight / Host / Assets / Vms / Console / All`；参数 `-DryRun`、`-ConfigPath`、`-RoundId`、`-ReportPath`、`-AllowReboot`、`-PythonPath`、`-Json` |
| [scripts/Get-CTFArenaAssets.ps1](../scripts/Get-CTFArenaAssets.ps1) | 资产校验/下载/解压/转换；`-VerifyOnly`、`-Offline`、`-Force`、`-SkipHashUpdate`、`-ConfigPath`、`-ReportPath`、`-Json` |
| [bootstrap/Check-Readiness.ps1](../bootstrap/Check-Readiness.ps1)（已修改） | Hyper-V 为硬条件、WSL 可选；新增 `-RequireWsl` 与 `labReady`/`ok`/`blockers`/`warnings`；默认 exit 0 当前主机；`-RequireWsl` 恢复旧语义 exit 2；仍写 `artifacts/readiness.json` |
| [deploy/deploy.config.json](../deploy/deploy.config.json) | 固定版本资产 URL/SHA-256、工具版本、路径、网络/VM/控制台/round 默认值、阶段与退出码说明；无密钥、无本机绝对路径 |
| [deploy/README.md](../deploy/README.md) | 详细命令、阶段、退出码、资产策略、人工边界与本地实测记录 |
| [deploy/tests/test_deploy_contract.py](../deploy/tests/test_deploy_contract.py) | 27 项离线契约/配置/哈希/Plan-Preflight dry-run/只读资产校验/Readiness/CI 契约测试 |
| [.github/workflows/ci.yml](../.github/workflows/ci.yml)（已修改） | 七套测试 + deploy 烟雾 + parser 扩展到 `bootstrap, infra, scripts, deploy` + `compileall` 加入 `deploy` |

**阶段与退出码：**

- `Plan` 无副作用列计划；`Preflight` 检查 OS/管理员/Hyper-V/虚拟化/重启挂起/资源/Python/Node/端口/资产/SSH key，非 `-DryRun` 写 `artifacts/deploy/preflight-*.json`（`-DryRun` 不写）；`Host` 复用 [Enable-Virtualization.ps1](../bootstrap/Enable-Virtualization.ps1)（`-SkipWsl -NoDistro`）与 [Setup-LabHost.ps1](../infra/Setup-LabHost.ps1)，已配置则跳过，非管理员/需重启返回 exit 2 与下一步，不自动重启（除显式 `-AllowReboot`）；`Assets` 调用资产脚本；`Vms` 只对指定 round 缺失 VM 调用 [New-ArenaVms.ps1](../infra/New-ArenaVms.ps1)，不删除/重建，未指定 round 有歧义时阻塞；`Console` 健康则 `alreadyRunning` 不动现有进程，未运行则分离启动并写日志/PID；`All` 按 Preflight → Host → Assets → Vms → Console 执行，在管理员/重启边界停下，`status` 可为 `partial`；
- 退出码 0/1/2（0 完成/计划/预检无硬阻塞；1 配置错误或意外异常；2 受阻或部分完成）。`Check-Readiness.ps1` 只返回 0（`ready.ok`）或 2；
- 账户/秘密边界：不自动提权、不自动重启（除显式 `-AllowReboot`，15 秒后重启）、不保存/询问密码或 API Key、不删除/重建 VM、不杀现有健康控制台进程、不启动 Gateway/Control/Ollama/回合流程；Preflight 只检查 SSH 公钥存在与格式，不读取/打印私钥。

**资产 pin（详见 `deploy/README.md`）：**

| 资产 | 固定版本 / 校验 |
|---|---|
| Ubuntu 24.04 server cloud image (amd64, qcow2) | `release-20261213`；官方 URL + NJU 镜像回退；SHA-256 `ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2`，607,870,464 B |
| Ubuntu `SHA256SUMS` | 文件 SHA-256 `92a88f15c9b7356c5dc7bb4e5a6cbfcc8c0a990654cd68c671fb9804a7a7913d`，7843 B；清单中 amd64 条目为 `ce8aacfc…` |
| `qemu-img` 2.3.0 for Windows x64 | `cloudbase.it` zip SHA-256 `8dc1c69d9880919cdad8c09126a016262d4a9edf48b87a1ef587914fe4177909`；`qemu-img.exe` 前缀 `0021c726…` |
| 基础 VHDX | 8 GiB 虚拟盘（8,589,934,592 B）；现有文件 2,155,872,256 B；逐字节哈希默认不 pin（VHDX 头非确定性），`knownBuilds` 记录现有 sha 前缀 `0b544849…` |

**校验/覆盖策略：** 默认 pin 漂移硬失败；只有 `-SkipHashUpdate` 才接受同源 `SHA256SUMS` 哈希迁移并在报告 `drift.detected=true`/`warnings` 记录；下载用 `.part` + 超时/重试 + 校验后原子移动；已有好文件不重下、不覆盖；损坏文件默认失败，`-Force` 才从校验通过的新副本替换/重建；`-VerifyOnly` 不写、`-Offline` 禁止网络；解压仅写 `artifacts/tools/qemu-img/` 并拒绝归档内路径穿越；不删除未知/额外文件；VHDX 由临时 qcow2 `resize` 后 `qemu-img convert` 生成，不修改源 qcow2。

**本地已验证（2027-01-01，当前主机非管理员但 Hyper-V/实验网络已配置）：**

- `Plan -Json` exit 0：5 个有序阶段、10 条命令、8 条前置条件、6 条备注；`reportPath=null`；无文件写入；
- `Preflight -DryRun -Json` exit 0：19 项检查、0 硬阻塞；开始时 2 warning（`rebootPending`、非管理员但已配置），round6 服务占用 8080/8081 后为 4 warning（新增 `servicePort8080`、`servicePort8081`），均仅警告；`-DryRun` 不写报告；
- `Host -DryRun -Json` exit 0：`alreadyConfigured`，未调用 Host 子脚本；
- `Assets -VerifyOnly -Offline -Json` exit 0：镜像/SHA256SUMS pin/`qemu-img`/VHDX 属性核对一致，未写文件；小 qcow2 沙箱验证过下载→校验→解压→resize→convert→VHDX、`-Force` 重建产生新哈希、坏 pin 时 `-VerifyOnly` exit 2 且不覆盖镜像、`-SkipHashUpdate` 接受同源清单并记录 drift；
- `Console -Json`（非 dry-run）exit 0：`alreadyRunning`，现有控制台 PID 18000 未被改；以临时配置在 8766 端口验证“未运行→启动→健康→再次 alreadyRunning”，验证后仅停止本次启动的测试进程；未在正式配置上启动第二个控制台；
- `Vms -DryRun -Json -RoundId round5` exit 0：`allVmsExist`；无 `-RoundId` 时明确 `needsRound`，不猜；非管理员拒绝路径下 `Host`/`All` exit 2 并在边界停下；
- `All -DryRun -Json` exit 0，`status=planned`；`Check-Readiness.ps1` 默认 exit 0、`-RequireWsl` exit 2；
- `deploy/tests` 27 项通过（约 36–46 秒）；现有七套离线测试合计 **179** 项通过（本次 2027-01-01 复跑）；`python scripts/release_check.py` 对当前 tracked 树（含本轮提交的新文件）通过（发布前仍应复跑）；
- **未验证/仍需人工**见下节；**此 MVP 不改变**控制台无鉴权、Key 明文、资产/镜像/模型不分发等边界。

## 人工边界与未验证项

- **未在真实管理员/重启路径执行 Host**：本机 Hyper-V 与实验网络已配置，`Host` 只验证了 `alreadyConfigured` 幂等路径与 `-DryRun`；`Enable-Virtualization.ps1 -Restart`、`Setup-LabHost.ps1` 的真实启用/重启/建网未在本次验证中触发。首次在干净 Windows 11 上部署仍需管理员按提示执行并重启，再复跑 `-Phase Host`/`-Phase All`。
- **未真实冷下载约 580 MB 镜像**：固定 URL 做了 HTTP HEAD 与官方 `SHA256SUMS` 查证；本机现有镜像/zip 已实算校验；完整下载→转换用临时小 qcow2 沙箱验证；真实冷下载耗时/网络中断行为未在本次触发。
- **未由 Deploy 真正创建 VM**：`Vms` 只做 dry-run/只读探测，避免影响现有 7 台 VM；代码复用已验证的 `New-ArenaVms.ps1`；`Vms` 真实“创建缺失 VM”路径未在本次执行。
- **未在干净机器走完整部署**：未验证干净 Windows 11 冷启动、非管理员组的 Hyper-V 访问、真实重启后的主机网络、模型/API Key 配置、网关/控制面/Ollama 启动与回合流程。
- **新 CI 已验证、真实部署未验证**：新 CI 已随 `01c7e9f` 推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（含部署烟雾与双 Python 矩阵）；但真实管理员/重启 Host、580 MB 冷下载、由 Deploy 建 VM 与干净机完整部署仍未验证。
- **Preflight 判定边界**：`rebootPending` 以常见注册表信号为准，当前仅 `PendingFileRenameOperations` 有内容，报告为 warning；`VirtualizationFirmwareEnabled=False` 在 Hyper-V/VBS 运行时会误报，当前按“hypervisor 已存在”处理为通过，不作为阻塞。`All` 的 Vms 缺省（无 `-RoundId` 且多个 round 有 manifest）会阻塞并继续到 Console，最终 exit 2 且 `status=partial`，这是有意“不假装完成”。
- **未验证的真实环境**：Linux/macOS（不支持）、非管理员组的 Hyper-V 访问、真实重启后的网络、模型/API Key、Gateway/Control/Ollama 与回合流程；这些仍按 [runbook.md](runbook.md) 人工执行。

## 一键部署“应该拆成什么”与现状对照

初版评估曾把路线拆为“管理员前导 → 重启后主机/镜像 → 回合生成与 VM → 启动与收尾 → 控制台”。当前实现情况：

1. **前导/主机**：`Deploy` 的 `Host` 已复用 `Enable-Virtualization.ps1`（`-SkipWsl -NoDistro`）与 `Setup-LabHost.ps1`，已配置跳过，非管理员/需重启返回 exit 2 与下一步；**不自动提权/重启**（除显式 `-AllowReboot`）。WSL 保持可选（`Check-Readiness.ps1` 默认 labReady exit 0）。
2. **镜像/资产**：`Assets` + `Get-CTFArenaAssets.ps1` 已实现固定版本 URL、SHA-256 pin、`SHA256SUMS` pin、NJU 回退、`.part` 重试原子移动、不覆盖好文件、`-VerifyOnly`/`-Offline`/`-Force`/`-SkipHashUpdate`；**未真实验证冷下载**，且 qemu-img 2.3.0 为较旧第三方 Windows 构建（仅离线转换，仍需信任来源与哈希）。
3. **回合生成与 VM**：`prepare_ai_round.py` / `prepare_round.py` 与 `New-ArenaVms.ps1` 仍由操作员按 runbook 调用；`Deploy` 的 `Vms` 只对指定 round 缺失 VM 创建，不删除/重建，未指定 round 有歧义则阻塞；**同名 VM 会被下一轮替换**（需先删除旧 VM 对象再用新 manifest/seed 重建；round6 即如此处理；历史 VHDX 保留在旧 round 的 `vms/` 目录但不再挂载；当前 router/target-a/b 仍为 round1，setter/solver-a/b/judge 为 round6 实例）。
4. **启动与收尾**：**尚未编排**。Deploy 不启动 Gateway/Control/Ollama/回合流程；`start-round`、隔离验收、关闭回合、Judge VM、报告与证据采集仍按 runbook 人工执行。`All` 只到 Console，不是完整回合编排器。
5. **控制台**：`Console` 已可幂等检测/分离启动；控制台仍无登录鉴权，Key 明文；浏览器不是自动化依赖。

## 主要风险与对策

| 风险 | 影响 | 现状/对策 |
|---|---|---|
| 没有管理员权限或不能重启 | 部署无法继续 | Host 显式返回 exit 2 与下一步；不自动提权；文档写明前置条件；`All` 在此停下 |
| BIOS 虚拟化关闭、Hyper-V 不可用 | VM 无法启动 | Preflight 检测并报阻塞；`Check-Readiness.ps1` Hyper-V 硬条件；不要静默忽略 |
| 下载 580 MB 云镜像/`qemu-img` 慢或镜像源不可用 | 超时、体验差 | 固定 `release-20261213` + NJU 回退；`.part` + 超时/重试 + 校验后原子移动；默认 pin 漂移硬失败；只有 `-SkipHashUpdate` 接受同源漂移并记录 |
| 资产被篡改 / VHDX 哈希误判 | 供应链污染或误报 | SHA-256 pin + `SHA256SUMS` pin；VHDX 头非确定性，默认只校验格式/虚拟大小/最小大小，`knownBuilds` 记录现有哈希；`-Force` 重建后才可能变化 |
| Ubuntu Azure 镜像误用 | cloud-init 忽略 NoCloud seed（实测） | 固定通用 cloud 镜像并校验；文档明确禁 Azure 版 |
| WSL/Store 安装不稳定 | 安装流程卡住 | WSL 可选；`Check-Readiness.ps1` 默认 labReady exit 0；不把 WSL 作为隔离边界或必要依赖 |
| 脚本误改主机/删除 VM/杀进程/覆盖证据 | 环境与证据受损 | 不自动提权/重启（除显式 `-AllowReboot`）；Vms 只建缺失、不删除/重建；Console 健康则不动；`-DryRun`/`-VerifyOnly` 不写；未知/额外文件不删除；只写允许的 artifacts 范围 |
| 完全无人值守被误解 | 期望落空 | 明确 MVP 边界：管理员+重启、Key、Gateway/Control/Ollama、回合流程仍人工；不把“双击完成”作为卖点 |
| hard 难度被高估、题面语义泄底 | “hard”被误读为强难度/benchmark | 固定保留 round5 Judge 的偏易/指纹泄底结论与 round6 Judge 的“成本上升但样本不足、未宣布人类 hard”结论；round6 新反指纹是词法/模式级；后续加异构模型族/去故事化对照/真实题型再校准 |
| 临时 SSH 端口转发成为例外通道 | 绕过“无宿主直达 VM”的假设 | 仅受信操作员临时只读探测，未改 VM 网络/nft/路由，探测后关闭；Judge 建议独立审计；在报告与 threat-model §4.6/T23 披露；不得常态化 |
| 第三方软件/镜像/模型许可 | GitHub 发布被投诉或不合规 | 仓库不放二进制大文件；下载脚本链接官方来源并校验哈希；项目用 MIT + NOTICE；分发任何 Release 资产前复核 QEMU/Ubuntu/Ollama 许可 |
| 本机路径、日志、密钥、截图混入仓库 | 隐私/凭据泄露 | `artifacts/`、`.venv/` 在 `.gitignore`；`scripts/release_check.py` 扫描已跟踪内容并交叉比对本地真实密钥；推送前人工审查；文档路径用占位符或相对路径；新增文件先 `git add` 再跑检查 |
| 无鉴权的本地控制台被误暴露 | API Key 与回合信息泄露 | 默认只绑 `127.0.0.1`；文档强烈警告；后续加本地登录/一次性 token；Deploy 不改变控制台鉴权现状 |
| 真实 Hyper-V 无法在 GitHub 托管 runner 验证 | CI 覆盖不足 | CI 只跑离线测试、deploy smoke 与语法/发布检查；真实 VM/管理员/重启验收需人工或自托管 runner |

## 公开发布清单（2027-01-01 已执行）

- [x] `LICENSE`（MIT）与 `NOTICE`；第三方组件/镜像/模型不随仓库分发；
- [x] `git init -b main` 后检查 `git status`/`git ls-files`：`artifacts/`、`.venv/`、profiles、Key、SSH 私钥、VM 磁盘、ISO、日志均未跟踪；残留临时目录已删除；
- [x] README/runbook/architecture 等中的本机绝对路径改为占位符或相对命令；用户可见帮助文案不再写死本机模型目录；
- [x] 对全部 Python 跑七套离线测试（**179** 项通过，2027-01-01）；PowerShell Parser 覆盖 `bootstrap, infra, scripts, deploy`；JS `node --check`；`compileall`；
- [x] GitHub Actions 工作流已更新（windows-latest，Python 3.12/3.13，七套测试 + deploy 烟雾 + compileall + node --check + parser + release_check）；**已随 `01c7e9f` 推送并通过 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)（Windows + Python 3.12/3.13 均 success）**；
- [x] `scripts/release_check.py` 发布前扫描：无密钥/本机路径入库；Markdown 相对链接均指向已跟踪文件；**本轮新增 deploy 文件与 round6 证据已纳入本轮提交并通过检查**（推送/提交后仍应复跑）；
- [x] round1/3/4/5/6 脱敏摘录已镜像（round6 已纳入本轮提交）；原始 `artifacts/`、截图、`challenge.json`、`challenge_design.json`、`report.json` 未入库；round2 无可镜像的脱敏报告；
- [x] 下载脚本中的镜像/工具 URL 与 SHA-256 校验：已由 `scripts/Get-CTFArenaAssets.ps1` + `deploy/deploy.config.json` 实现并在本地校验现有资产/沙箱转换；**真实冷下载未验证**；
- [x] Check-Readiness 的 WSL 可选语义与部署准备 MVP 已实现；**但真实管理员/重启、Deploy 建 VM、干净机全流程未验证**；
- [x] 控制台明确仅在本机使用并保留强警告；未添加登录鉴权（不作为多用户/公网安全边界）；
- [x] 配置 GitHub 远程并推送：已推送到 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)，公开前收尾与 v0.1.0 Release 已完成；账号认证完成，凭据未写入仓库 URL/配置/提交；
- [x] 更新后的 CI 已通过（代码 [run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)、文档与公开收尾的 run 见 Actions；Windows + Python 3.12/3.13；七套 179 项 + 部署烟雾）；本文档与根 README 已更新；
- [x] 公开前全历史与全树扫描：全部历史提交（含公开前收尾）与当前树，`release_check` 通过；无真实 API Key/Bearer/私钥/本机路径（仅测试占位 `FLAG` 与字段名）；
- [x] 公开安全材料：`SECURITY.md`、`CHANGELOG.md`、CI/Release/License badges；Dependabot 采用 Alert/security-update 设置，不启用固定版本升级 PR 配置；
- [x] GitHub 安全设置：Private vulnerability reporting、secret scanning/push protection、Dependabot alerts/security updates（以仓库 Security 页面为准）；
- [x] v0.1.0 Release 已创建：仅源码与文档，无 VHDX/ISO/模型/截图/密钥；
- [x] 可见性切为 Public；匿名访问、CI 与 Release 可读；之后继续保持 release_check 与 Actions 绿色；
- [ ] 待真实管理员/重启/冷下载/干净机路径验收后，再评估是否把部署准备 MVP 描述为“可靠的一键部署”；**当前不声称已实现或验证完全无人值守的一键部署**。

## 推送记录与后续步骤

仓库已配置 `origin = https://github.com/666laonainaiguoma/ctf-arena.git`，已公开并发布 `v0.1.0`；CI/Release 见上节与仓库页面。推送通过 GitHub 账号授权完成，凭据没有写入仓库 URL、配置文件或提交；本地 `artifacts/`、`.venv/`、真实 Key 与 VM 镜像均未入库。

后续更新与维护：

```powershell
# 在仓库根目录；先确认 release_check 通过（新文件先 git add），再提交并推送
python scripts/release_check.py
git add -A
git commit -m "Describe the change"
git push
```

1. 公开前检查已完成（历史/树扫描、SECURITY.md、仓库安全设置、v0.1.0 Release、零交互边界说明）；后续继续保持 `release_check` 与 CI 绿色；
2. 后续 Release 继续只包含源码/文档，不得包含 `artifacts/`、截图、密钥、镜像或第三方二进制，并核对 NOTICE 与许可证；
3. 若发现任何密钥曾进入提交：立即轮换 DeepSeek Key、控制台角色 Key、round tokens/SSH key，并视情况重写历史；不要只做一次删除提交；
4. 推送后观察 Actions；若 `release_check` 或测试失败，修复后重新提交，不要用强推掩盖问题。

## 与 silicon-couch 的一条经验

同一账号下的 `silicon-couch` 是公开项目，已有 CI badge、Release 与 Windows 安装包；这说明“公开仓库 + Release + 安装包”的发布路径在该账号下可行。ctf-arena 已公开并发布 v0.1.0 Release（仅源码与文档）；其部署准备 MVP 尚未完成真实管理员/重启/冷下载/干净机验收。**ctf-arena 可借鉴的是发布流程（CI badge、Release 说明、安装包/校验清单），而不是把 silicon-couch 的成熟度直接套用过来**：新 CI 已跑通、仓库已公开并发布 v0.1.0；接下来先补齐部署未验证项，并继续保留 hard 难度/样本限制的说明，再考虑后续版本与安装包。

## 后续建议

1. 代码提交 `01c7e9f` 已通过 CI（七套测试 + deploy 烟雾，[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569)）；随后完成公开前收尾、v0.1.0 Release 与 Public 切换；后续改动继续保证 `release_check` 通过并观察 Actions；
2. 在干净 Windows 11 上由管理员按 `Host`/`All` 提示验证真实管理员/重启路径、冷下载与 Deploy 建 VM；未通过前不要把 MVP 称为无人值守一键安装；
3. 把回合级生命周期（`start-round`、隔离验收、关闭回合、Judge VM、报告与证据采集/清理）接入显式状态机；Deploy 目前只到 Console；
4. 补控制台本地鉴权/Key 保护，清理遗留单配置 Key 文件与不再需要的备份；
5. hard 继续做异构模型族、去故事化菜单对照、候选唯一性/无 fallback 门槛、静态反指纹量化、solver/validator 共享常量与预算利用率，并引入真实 Web/Pwn/二进制题型；在获得足够样本前**不要宣称已达到人类 CTF hard**；
6. 后续版本/Release 继续复核第三方许可、NOTICE 与资产策略；

**结论：源码、文档、控制台与分阶段部署准备 MVP 已就绪并可本地复现；把“完全无人值守的一键部署”作为卖点仍不现实。** 仓库已公开于 [666laonainaiguoma/ctf-arena](https://github.com/666laonainaiguoma/ctf-arena)，已发布 [v0.1.0](https://github.com/666laonainaiguoma/ctf-arena/releases/tag/v0.1.0)，CI 通过（[run 53095535569](https://github.com/666laonainaiguoma/ctf-arena/actions/runs/53095535569) 等；七套 179 项 + 部署烟雾）；真实部署路径尚未完成验收，hard 难度/样本限制继续保留。

## 相关文档

- [架构设计](architecture.md)
- [运行手册](runbook.md)
- [威胁模型与隔离验收](threat-model.md)
- [赛制与角色规则](game-rules.md)
- [公开证据摘录说明](evidence/README.md)
- 部署细节：[部署准备说明](../deploy/README.md)；调度入口：[Deploy-CTFArena.ps1](../bootstrap/Deploy-CTFArena.ps1)
