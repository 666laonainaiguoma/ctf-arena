# Changelog

本项目遵循语义化版本；首个公开版本为 `v0.1.0`。

## v0.1.0 — 2027-01-01

**初始公开版本（仅源码、脚本与文档；不分发 VHDX、ISO、模型或密钥）。**

### 主要内容

- **本地多 AI CTF 演练闭环**：AI 设局者（setter VM）→ 两个隔离 Solver VM → 独立 Judge VM；Hyper-V + 私有虚拟交换机 + router nftables 隔离；模型网关负责鉴权、预算、审计与 OpenAI 兼容上游；本地控制台支持按角色配置模型/Key。
- **6 个真实回合的经验/证据**（round1、3、4、5、6；round2 失败留档）：
  - round4 首次四角色真实 DeepSeek API 端到端；setter 6 步/51,374 tokens 超出 40k 预算的历史异常已保留；
  - round5 首次真实 `hard`（5 层/7 候选，2 条提示），由两个 Solver 在 3–4 步内解出；Judge 认为实际难度低于名义等级，题面泄露结构指纹；
  - round6 hard 加固后首个真实回合：全新题《钟楼胶片里的旧影》，6 层 `base32 → caesar:9 → base64 → hex → base85 → railfence:3`，零提示、无 helper、隐藏集合/顺序/参数；solver-a 5 步/35,748 tokens/69.177s，solver-b 7 步/61,360 tokens/133.027s，均首交 accepted；两 Solver 隔离各 9/9；Judge 1 步/4,868 tokens，认可成本显著上升但明确样本不足、不能断言人类 CTF hard。
- **hard 难度与防泄底**：10 候选（基础 7 种 + `base64url` + `caesar` + `railfence`），恰好 6 层、至少 1 个隐藏参数、`rot13`/`caesar` 互斥、`hints=[]`、无 helper；全量操作名/别名与结构指纹禁令；恒等层拒绝（解析期 + deploy 按实际 flag 逐层校验）；参考求解器与基准（1010 个有效设计可解，中位 16.9ms、最坏 65.5ms）。
- **部署准备 MVP**：`bootstrap/Deploy-CTFArena.ps1`（Plan/Preflight/Host/Assets/Vms/Console/All，支持 dry-run/JSON/报告）、`scripts/Get-CTFArenaAssets.ps1`（固定 release 与 SHA-256、下载/校验/转换、`-VerifyOnly`/`-Offline`/`-Force`/`-SkipHashUpdate`）、`deploy/deploy.config.json`、27 项部署测试；`Check-Readiness.ps1` 以 Hyper-V 为硬条件、WSL 可选。
- **质量**：七套离线测试共 **179 项**（control 23、gateway 19、agent_runtime 35、seed 10、infra 61、console 4、deploy 27）；Windows GitHub Actions（Python 3.12/3.13）包含 `compileall`、JS 语法检查、PowerShell parser、部署烟雾与 `release_check`。
- **文档与证据**：架构、赛制、威胁模型、运行手册、发布/部署现状；`docs/evidence/round1,3,4,5,6` 的脱敏报告、裁判叙述、事实与隔离汇总；[SECURITY.md](SECURITY.md) 与安全边界说明。
- **公开发布收尾**：MIT `LICENSE`、第三方 `NOTICE`、CI/Release/License 徽章、GitHub 安全设置（私有漏洞报告、secret scanning/push protection、Dependabot alerts/security updates）。

### 已知限制

- 仍是模板化编码谜题；没有真实 Web/Pwn/二进制漏洞题型。
- round6 的成本上升不等于“已达到人类 CTF hard”；仅 2 个 DeepSeek 同族 Solver，Judge 为 LLM 叙述而非人工复核；easy/standard 仅离线测试。
- 部署仍需管理员 + 重启、模型/API Key、Gateway/Control/Ollama 启动与回合流程人工操作；真实管理员/重启、冷下载、由 Deploy 真正建 VM、干净机器全流程尚未验证；控制台无登录鉴权。
- 所有云端角色会把提示词、工具调用与输出发送给所选供应商；供应商留存/跨境合规未评估。
- 9/9 仅覆盖网络可达性探针；未做虚拟化逃逸、侧信道、资源滥用或 nftables 形式化验证。

完整限制、证据与复跑步骤见 [README.md](README.md)、[docs/runbook.md](docs/runbook.md)、[docs/threat-model.md](docs/threat-model.md) 与 [docs/evidence/README.md](docs/evidence/README.md)。
