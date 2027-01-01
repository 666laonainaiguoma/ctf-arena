# 公开证据摘录（docs/evidence）

完整运行产物保存在本地 `artifacts/`（已 gitignore），**不在本仓库中**：其中包括每轮 flag、团队令牌、SSH 私钥、seed ISO、VM 磁盘、基础镜像、下载的工具、原始 gateway 审计日志和浏览器截图。本目录只收录经过扫描的脱敏摘录，便于在 GitHub 上查看验证结果。

## 收录内容

每个已完成回合按 `artifacts/rounds/<round>/` 的相同相对路径收录以下 4 个文件（存在时）：

| 文件 | 说明 |
|---|---|
| `<round>/report/report.md` | 控制面生成的赛务报告（排行榜、提交、裁判叙述） |
| `<round>/judge/facts.txt` | 交给裁判 VM 的宿主侧确定性事实记录（不含 flag/令牌） |
| `<round>/judge/narrative.md` | 独立裁判 VM 生成的裁决/叙述 |
| `<round>/isolation/summary.json` | 两个 Solver 的隔离探测结果（9 项检查） |

已镜像的回合：

- round1（人工种子题，2026-12-31）
- round3（AI 设局 + 独立裁判 VM，2026-12-31）
- round4（四角色真实 DeepSeek API 端到端，2026-12-31）
- round5（首次真实 `hard` 回合，2027-01-01）
- round6（hard 加固后首个真实回合：6 层 / 10 候选 / 隐藏参数 / 零提示，2027-01-01）

round2 是失败的 AI 设局尝试，没有生成赛务报告、裁判叙述或隔离汇总，因此没有可镜像的脱敏文件；其原始日志只保留在本地 `artifacts/rounds/round2/`。其他本地运行产物也不在镜像范围内。

## 未收录 / 仅本地

- `challenge.json`、`challenge_design.json`、`report/report.json` 等完整产物未纳入公开镜像（其中 challenge/design 含密文与完整题目设计，report.json 保留更多运行时字段）；完整文件留在本地 `artifacts/`。
- `seeds/`、`seed-src/`、`vms/`、`gateway/audit.jsonl`、`gateway/config.json`、`control/`、`console/`：包含 flag、令牌哈希、原始提示词/工具调用、种子 ISO、VM 磁盘或 API Key 相关配置，仅本地保留。
- `artifacts/console/keys/`、`artifacts/secrets/`、浏览器截图：真实凭据/私钥/图像，永不提交。

## 扫描与维护

- 这些文件由 `scripts/release_check.py` 扫描：不得出现真实 `FLAG{32hex}`、`Bearer` 令牌、`token_sha256` 哈希、API Key、私钥块或本机绝对路径；所有 Markdown 相对链接必须指向已跟踪文件。
- `judge/facts.txt` 会有意包含已结束回合的题面、提示与变换顺序等题目信息（用于解释裁判依据），但**不含**密文、flag、令牌或 API Key。
- `judge/facts.txt` 在裁判 VM 运行前生成，因此 round4–round6 的事实记录里仍会出现“裁判尚未运行”的时点表述；裁判的实际用量以 Gateway 审计/控制台为准。round6 的裁判为 1 步 / 4,868 tokens，其叙述已写入报告，但报告模板尚未把 judge 用量单独列为字段。
- 添加新回合摘录后，运行：

```powershell
python scripts/release_check.py
```

- 完整证据（如需要）应在本地 `artifacts/` 中查看，不要复制到本目录或任何被跟踪文件。
