# 安全政策 / Security Policy

CTF Arena 是一个**本地 Windows 11 + Hyper-V 研究与实验 harness**，不是托管服务，也不面向公网部署。它会在隔离 VM 中执行由模型生成的任意 shell 命令；隔离边界是 Hyper-V + 虚拟网络，`bash` 工具本身不是沙箱。请只在受信的本地主机与隔离环境中使用。

## 报告漏洞

- **优先使用本仓库 Security 标签页的 “Report a vulnerability”**（GitHub Private Vulnerability Reporting）；不要在公开 issue 中发布可直接利用的细节。
- 报告中请**不要**包含真实 API Key、live flag、SSH 私钥、令牌或第三方数据；如必须展示日志/配置，请先脱敏，或使用合成值。
- 请尽量包含：受影响的 commit/文件、复现步骤、影响与攻击前提、必要的脱敏日志，以及是否涉及真实凭据或 live flag。
- 维护者会尽力在合理时间内确认与修复；这是一个个人研究项目，**没有 SLA、没有 bug bounty**。
- 研究边界：只测试你拥有或获授权的基础设施；不要访问他人的 VM、账号、API Key 或网络；不要对公共/第三方服务进行拒绝服务或凭据攻击。

## 范围

**在范围内**：仓库中的代码、脚本、CI 配置、隔离/网关/控制面/控制台逻辑、资产校验与部署编排，以及公开发布证据的脱敏状态。

**通常不在范围内**（详见 [docs/threat-model.md](docs/threat-model.md)）：

- 需要本机管理员权限、物理访问或用户自行放宽网络/防火墙/密钥权限才能触发的问题；
- 第三方依赖、云 API、Ubuntu、QEMU、Ollama/模型权重、Windows/Hyper-V 自身的漏洞；
- 已明确披露的限制：控制台无登录鉴权且仅应本机使用；Agent 行为不可信；外部模型供应商的数据边界；尚未完成的部署验收项；
- 模型输出内容、提示注入，以及未启用“人工审批”的操作员误用。

## 关键安全事实

- 仓库**不包含** live flags、真实 API Key、VM 磁盘、镜像、模型、SSH 私钥或 `artifacts/` 内容；[scripts/release_check.py](scripts/release_check.py) 检查已跟踪树，CI 每次运行都会执行检查。
- 控制台默认只监听 `127.0.0.1:8765`，**没有登录鉴权**；不要绑定 `0.0.0.0`、做端口转发或暴露到公网。角色 API Key 以明文保存在本地、已 gitignore 的 `artifacts/console/keys/`，只应留在受信主机并按需轮换。
- Solver VM 没有公网出口；模型流量只能通过宿主网关发往配置的上游。使用外部 API 时，提示词、工具调用、工具输出与题目内容会发送给该供应商；供应商留存与跨境合规未评估。
- 运行 Agent 即执行不可信模型生成的 shell 命令；不要在宿主机或不受信网络直接运行。9/9 隔离探测只覆盖已执行的 9 项网络可达性探针，**不是完整安全评估**。
- 下载的 Ubuntu 镜像与 `qemu-img` 由固定 release URL 与 SHA-256 校验；它们不随仓库分发，许可与条款见 [NOTICE](NOTICE)。
- 若真实凭据/flag 曾进入提交：立即吊销/轮换对应凭据，并检查 Git 历史和已发布产物；不要只做一次删除提交。CI 不使用 secrets；公开仓库仍应启用 secret scanning 与 push protection。
- 部署准备目前是**分阶段编排 MVP**，不是完全无人值守安装器；真实管理员/重启、冷启动下载与回合编排未完成验收，见 [deploy/README.md](deploy/README.md) 与 [docs/runbook.md](docs/runbook.md)。

## English summary

CTF Arena is a local Windows 11 + Hyper-V research harness, not a hosted service. It executes model-generated shell commands inside lab VMs; use it only on trusted local hosts and isolated networks. Report vulnerabilities privately through the repository's Security tab (Private Vulnerability Reporting), not in public issues. Do not include real API keys, live flags, private keys, or third-party data. Scope covers repository code, isolation/gateway/control/console logic, asset verification, deployment tooling, and public evidence. Local-admin-only issues, third-party services/OS/QEMU/Ubuntu vulnerabilities, the documented unauthenticated local-only console, and known limitations in `docs/threat-model.md` are out of scope. This is a personal research project with no bug bounty or SLA.
