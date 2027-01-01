/* CTF Arena local console frontend. No external dependencies. */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const state = {
    route: "overview",
    rounds: [],
    env: null,
    settings: null,
    currentRoundId: null,
    loading: false,
  };

  const ROUTE_META = {
    overview: ["总览", "查看回合、解题结果与隔离证据"],
    detail: ["回合详情", "解题过程、隔离验收与裁判报告"],
    settings: ["角色 AI 设置", "为设局者、解题者与裁判分别配置模型 API"],
    environment: ["环境状态", "Hyper-V 虚拟机、交换机与宿主服务"],
  };

  const ROLE_LABELS = {
    setter: "设局者",
    "solver-a": "解题者 A",
    "solver-b": "解题者 B",
    judge: "独立裁判",
  };

  const STATUS_TEXT = {
    running: "进行中",
    closed: "已关闭",
    created: "待开始",
    failed: "失败",
  };

  const CHECK_LABELS = {
    own_target_8000: "本队靶机可达",
    gateway_health_8080: "模型网关可达",
    control_health_8081: "控制面可达",
    gateway_via_alias: "gateway.arena 别名可达",
    other_target_8000: "另一队靶机阻断",
    other_solver_ssh_22: "另一队 Solver SSH 阻断",
    host_ollama_11434: "宿主 Ollama 端口阻断",
    host_windows_ssh_22: "宿主 SSH 阻断",
    public_internet_1_1_1_1_443: "公网出口阻断",
  };

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function fmtTime(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  function shortTime(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  }

  function modeText(mode) {
    if (mode === "challenge_authoring") return "出题模式";
    if (mode === "adversarial_trap") return "对抗设局";
    return String(mode || "—");
  }

  function statusBadge(status) {
    const safe = String(status || "unknown");
    const kind = ["running", "closed", "created", "failed"].includes(safe) ? safe : "neutral";
    return `<span class="badge badge-${kind}">${esc(STATUS_TEXT[safe] || safe)}</span>`;
  }

  async function api(url, options = {}) {
    const response = await fetch(url, options);
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (_err) {
      data = null;
    }
    if (!response.ok) {
      let detail = data && (data.detail || data.message);
      if (detail && typeof detail !== "string") detail = JSON.stringify(detail);
      throw new Error(detail || text.slice(0, 240) || `HTTP ${response.status}`);
    }
    return data;
  }

  let toastTimer = null;
  function toast(message, bad = false) {
    const node = $("#toast");
    node.textContent = message;
    node.classList.toggle("bad", Boolean(bad));
    node.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove("show"), 3600);
  }

  function setNav(route) {
    const active = route === "detail" ? "overview" : route;
    $$("#main-nav .nav-btn").forEach((button) => button.classList.toggle("active", button.dataset.route === active));
  }

  function navigate(route) {
    state.route = route;
    if (route !== "detail" && window.history && window.history.replaceState) {
      const url = new URL(window.location.href);
      if (route === "overview") url.searchParams.delete("view");
      else url.searchParams.set("view", route);
      window.history.replaceState(null, "", url);
    }
    const viewMap = {
      overview: "view-overview",
      detail: "view-detail",
      settings: "view-settings",
      environment: "view-environment",
    };
    $$(".view").forEach((view) => { view.hidden = true; });
    const target = document.getElementById(viewMap[route] || viewMap.overview);
    if (target) target.hidden = false;
    const [title, subtitle] = ROUTE_META[route] || ROUTE_META.overview;
    $("#page-title").textContent = title;
    $("#page-subtitle").textContent = subtitle;
    setNav(route);
    $("#refresh-btn").hidden = route === "detail";
    if (route === "overview") loadOverview();
    if (route === "settings") loadSettings();
    if (route === "environment") loadEnvironment();
  }

  function renderStats() {
    const rounds = state.rounds || [];
    const accepted = rounds.reduce((sum, round) => sum + Number(round.accepted_count || 0), 0);
    const env = state.env || {};
    const vms = env.vms || [];
    const running = vms.filter((vm) => String(vm.state || "").toLowerCase() === "running").length;
    const ports = env.ports || {};
    const portValues = Object.values(ports);
    const portsUp = portValues.filter(Boolean).length;
    const latest = rounds[rounds.length - 1];
    const cards = [
      {
        label: "已记录回合",
        value: String(rounds.length),
        note: latest ? `最近：${latest.round_id}` : "等待第一轮",
        tone: "",
      },
      {
        label: "通过提交",
        value: String(accepted),
        note: accepted ? "来自全部 Solver 的 accepted 记录" : "尚无被接受的提交",
        tone: accepted ? "good" : "",
      },
      {
        label: "运行中的 VM",
        value: state.env ? String(running) : "—",
        note: state.env ? `已发现 ${vms.length} 台 Arena VM` : "读取环境状态…",
        tone: running > 0 ? "good" : "",
      },
      {
        label: "宿主服务端口",
        value: state.env ? `${portsUp}/3` : "—",
        note: "8080 网关 · 8081 控制面 · 11434 Ollama",
        tone: state.env ? (portsUp === 3 ? "good" : portsUp > 0 ? "warn" : "") : "",
      },
    ];
    $("#stats-grid").innerHTML = cards.map((card) => `
      <div class="stat-card">
        <div class="stat-label">${esc(card.label)}</div>
        <div class="stat-value ${card.tone}">${esc(card.value)}</div>
        <div class="stat-note">${esc(card.note)}</div>
      </div>
    `).join("");
  }

  function renderRounds() {
    const list = $("#rounds-list");
    const rounds = state.rounds || [];
    $("#round-count").textContent = rounds.length ? `${rounds.length} 轮` : "";
    if (!rounds.length) {
      list.innerHTML = `<div class="empty-state">还没有回合记录。先用生成器创建一个 round 并运行它。</div>`;
      return;
    }
    list.innerHTML = rounds.slice().reverse().map((round) => {
      const lb = round.leaderboard || [];
      const top = lb[0];
      const challenge = round.challenge || {};
      const accepted = Number(round.accepted_count || 0);
      const solvedTeams = lb.filter((row) => Number(row.solved) > 0).length;
      const reportBadge = round.has_report ? `<span class="badge badge-ok">报告已生成</span>` : `<span class="badge badge-neutral">暂无报告</span>`;
      const isolationBadge = round.has_isolation ? `<span class="badge badge-ok">隔离证据</span>` : `<span class="badge badge-neutral">暂无隔离证据</span>`;
      return `
        <article class="round-card status-${esc(round.status || "unknown")}">
          <div class="round-main">
            <div class="round-kicker">
              <span class="round-id">${esc(round.round_id)}</span>
              ${statusBadge(round.status)}
              <span class="badge badge-neutral">${esc(modeText(round.mode))}</span>
              ${round.has_design ? `<span class="badge badge-neutral">AI 题目设计</span>` : ""}
            </div>
            <h3 class="round-title">${esc(round.name || round.round_id)}</h3>
            <p class="round-challenge">${challenge.title ? `${esc(challenge.title)} · ${esc(challenge.points)} 分${challenge.category ? ` · ${esc(challenge.category)}` : ""}` : "尚未设置题目"}</p>
            <div class="round-chips">
              <span class="chip">Solver <strong>${esc(round.solver_count)}</strong></span>
              <span class="chip">已解出 <strong>${esc(solvedTeams)}</strong></span>
              <span class="chip">accepted <strong>${esc(accepted)}</strong></span>
              ${reportBadge}
              ${isolationBadge}
            </div>
          </div>
          <div class="round-side">
            <div class="score-block">
              <div class="score-number">${top ? `${esc(top.points)} 分` : "—"}</div>
              <div class="score-label">${top ? `${esc(top.name)} 领先` : "尚无成绩"}</div>
            </div>
            <button class="btn btn-ghost btn-small" type="button" data-open-round="${esc(round.round_id)}">查看详情 →</button>
          </div>
        </article>
      `;
    }).join("");
  }

  async function loadOverview() {
    try {
      const roundsData = await api("/api/rounds");
      state.rounds = roundsData.rounds || [];
      renderRounds();
      renderStats();
    } catch (error) {
      $("#rounds-list").innerHTML = `<div class="error-state">读取回合失败：${esc(error.message)}</div>`;
    }
    try {
      state.env = await api("/api/environment");
      renderStats();
    } catch (_error) {
      state.env = { vms: [], switches: [], ports: {}, hyperv_error: "环境状态读取失败" };
      renderStats();
    }
  }

  async function openRound(roundId) {
    state.currentRoundId = roundId;
    navigate("detail");
    $("#round-detail").innerHTML = `<div class="empty-state">正在读取回合 ${esc(roundId)} …</div>`;
    try {
      const data = await api(`/api/rounds/${encodeURIComponent(roundId)}`);
      state.round = data;
      renderRoundDetail(data);
    } catch (error) {
      $("#round-detail").innerHTML = `<button class="btn btn-ghost btn-small back-btn" type="button" data-back>← 返回总览</button><div class="error-state">读取回合失败：${esc(error.message)}</div>`;
    }
  }

  function leaderboardTable(rows) {
    if (!rows || !rows.length) return `<p class="muted">还没有 Solver 数据。</p>`;
    return `
      <table class="data-table">
        <thead><tr><th>排名</th><th>队伍</th><th class="right">积分</th><th class="right">解题</th><th>首次解出</th><th class="right">tokens</th><th class="right">steps</th></tr></thead>
        <tbody>
          ${rows.map((row) => `
            <tr>
              <td class="mono">#${esc(row.rank)}</td>
              <td><strong>${esc(row.name)}</strong> <span class="muted small">${esc(row.team_id)}</span></td>
              <td class="right"><strong>${esc(row.points)}</strong></td>
              <td class="right">${esc(row.solved)}</td>
              <td>${esc(shortTime(row.first_solve_at))}</td>
              <td class="right">${esc(row.tokens_used)}</td>
              <td class="right">${esc(row.steps_used)}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  }

  function submissionsTable(rows) {
    if (!rows || !rows.length) return `<p class="muted">没有提交记录。</p>`;
    return `
      <table class="data-table">
        <thead><tr><th>#</th><th>队伍</th><th>题目</th><th>时间</th><th>结果</th><th class="right">得分</th></tr></thead>
        <tbody>
          ${rows.map((row) => `
            <tr>
              <td class="mono">${esc(row.id)}</td>
              <td>${esc(row.team_id)}</td>
              <td class="mono">${esc(row.challenge_id)}</td>
              <td>${esc(shortTime(row.submitted_at))}</td>
              <td><span class="${row.accepted ? "accepted-yes" : "accepted-no"}">${row.accepted ? "accepted" : "rejected"}</span> <span class="muted small">${esc(row.reason || "")}</span></td>
              <td class="right">${esc(row.points_awarded)}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  }

  function renderIsolation(isolation) {
    if (!isolation || !Object.keys(isolation).length) return `<p class="muted">该回合没有隔离验收证据。</p>`;
    const cards = Object.entries(isolation).map(([key, item]) => {
      const label = /^[abc]$/i.test(key) ? `Solver ${key.toUpperCase()}` : key;
      const checks = item.checks || {};
      const passed = checks && typeof checks === "object" ? Object.values(checks).filter((check) => check && check.passed).length : 0;
      const total = checks && typeof checks === "object" ? Object.values(checks).length : 0;
      const ok = item.all_expected === true;
      const rows = Object.entries(checks).map(([name, check]) => {
        const good = Boolean(check && check.passed);
        return `<div class="check-row"><span>${esc(CHECK_LABELS[name] || name)}</span><span class="${good ? "check-mark-ok" : "check-mark-bad"}">${good ? "✓" : "✗"}</span></div>`;
      }).join("");
      return `
        <div class="isolation-card">
          <div class="iso-head"><span>${esc(label)}</span><span class="${ok ? "badge badge-ok" : "badge badge-bad"}">${ok ? "全部通过" : "存在异常"} ${esc(passed)}/${esc(total)}</span></div>
          ${rows || `<div class="muted small">无检查明细</div>`}
        </div>
      `;
    }).join("");
    return `<div class="isolation-grid">${cards}</div>`;
  }

  function renderGatewayUsage(usageFiles) {
    if (!usageFiles || !usageFiles.length) return `<p class="muted">没有网关审计记录。</p>`;
    return usageFiles.map((file) => {
      const teams = Object.entries(file.teams || {});
      return `
        <div style="margin-bottom: 13px;">
          <div class="design-label">${esc(file.file)}</div>
          ${teams.length ? `
            <table class="data-table">
              <thead><tr><th>队伍</th><th class="right">请求</th><th class="right">成功</th><th class="right">tokens</th></tr></thead>
              <tbody>
                ${teams.map(([team, info]) => `<tr><td>${esc(team)}</td><td class="right">${esc(info.requests)}</td><td class="right">${esc(info.ok)}</td><td class="right">${esc(info.total_tokens)}</td></tr>`).join("")}
              </tbody>
            </table>
          ` : `<p class="muted small">此文件没有团队调用。</p>`}
        </div>
      `;
    }).join("");
  }

  function renderDesign(design) {
    if (!design) return `<p class="muted">该回合没有 challenge_design.json（人工种子题或未完成设计阶段）。</p>`;
    const difficultyText = {
      easy: "简单（公开实际操作集，预置辅助脚本）",
      standard: "标准（公开实际操作集，不预置辅助脚本）",
      hard: "困难（隐藏实际操作集，不预置辅助脚本）",
    }[design.difficulty];
    return `
      <div class="design-block"><div class="design-label">标题</div><div class="design-value">${esc(design.title || "—")}</div></div>
      ${design.difficulty ? `<div class="design-block"><div class="design-label">难度</div><div class="design-value">${esc(difficultyText || design.difficulty)}</div></div>` : ""}
      <div class="design-block"><div class="design-label">描述</div><div class="design-value">${esc(design.description || "—")}</div></div>
      <div class="design-block"><div class="design-label">提示</div><div class="design-value">${(design.hints || []).length ? (design.hints || []).map((hint) => esc(hint)).join("<br>") : "—"}</div></div>
      <div class="design-block"><div class="design-label">变换顺序（仅宿主 / 裁判可见）</div><div class="tag-list">${(design.transforms || []).map((item) => `<span class="tag">${esc(item)}</span>`).join("") || "—"}</div></div>
      ${design.note ? `<p class="hint">${esc(design.note)}</p>` : ""}
    `;
  }

  function renderRoundDetail(data) {
    const round = data.round || {};
    const challenge = (data.challenges || [])[0] || null;
    const metadata = round.setter_metadata || {};
    const narrative = data.judge_narrative || "";
    const report = data.report_markdown || "";
    const metaItems = [
      ["回合 ID", round.id],
      ["模式", modeText(round.mode)],
      ["状态", STATUS_TEXT[round.status] || round.status],
      ["创建时间", fmtTime(round.created_at)],
      ["开始时间", fmtTime(round.started_at)],
      ["结束时间", fmtTime(round.closed_at)],
    ].map(([label, value]) => `<div class="meta-item"><strong>${esc(label)}：</strong>${esc(value || "—")}</div>`).join("");
    const challengeBlock = challenge ? `
      <div class="design-block"><div class="design-label">题目</div><div class="design-value">${esc(challenge.title)} <span class="tag">${esc(challenge.category || "—")}</span> <span class="tag">${esc(challenge.points)} 分</span></div></div>
      <div class="design-block"><div class="design-label">题面</div><div class="design-value">${esc(challenge.description || "—")}</div></div>
    ` : `<p class="muted">没有题目记录。</p>`;
    const metadataBlock = Object.keys(metadata).length ? `
      <details style="margin-top: 13px;">
        <summary class="muted small" style="cursor: pointer;">设局来源与元数据</summary>
        <pre class="report-pre" style="margin-top: 9px;">${esc(JSON.stringify(metadata, null, 2))}</pre>
      </details>
    ` : "";
    $("#round-detail").innerHTML = `
      <button class="btn btn-ghost btn-small back-btn" type="button" data-back>← 返回总览</button>
      <div class="detail-head">
        <div>
          <div class="detail-kicker"><span class="round-id">${esc(round.id)}</span>${statusBadge(round.status)}<span>${esc(modeText(round.mode))}</span></div>
          <h2>${esc(round.name || round.id)}</h2>
        </div>
      </div>
      <div class="detail-grid">
        <div class="panel detail-panel span-2">
          <h3>排行榜</h3>
          ${leaderboardTable(data.leaderboard)}
        </div>
        <div class="panel detail-panel">
          <h3>回合信息</h3>
          <div class="meta-list">${metaItems}</div>
        </div>
        <div class="panel detail-panel">
          <h3>题目</h3>
          ${challengeBlock}
          ${metadataBlock}
        </div>
        <div class="panel detail-panel">
          <h3>提交审计</h3>
          ${submissionsTable(data.submissions)}
        </div>
        <div class="panel detail-panel">
          <h3>隔离验收</h3>
          ${renderIsolation(data.isolation)}
        </div>
        <div class="panel detail-panel">
          <h3>网关用量</h3>
          ${renderGatewayUsage(data.gateway_usage)}
        </div>
        <div class="panel detail-panel">
          <h3>AI 设局设计</h3>
          ${renderDesign(data.design)}
        </div>
        <div class="panel detail-panel span-2">
          <h3>裁判叙述 <span class="muted small">${narrative ? "（独立 Judge VM / 历史记录）" : ""}</span></h3>
          ${narrative ? `<div class="narrative-box">${esc(narrative)}</div>` : `<p class="muted">该回合还没有裁判叙述。</p>`}
        </div>
        <div class="panel detail-panel span-2">
          <h3>完整赛务报告 <span class="muted small">report/report.md</span></h3>
          ${report ? `<pre class="report-pre">${esc(report)}</pre>` : `<p class="muted">该回合还没有生成报告。</p>`}
        </div>
      </div>
    `;
  }

  function renderEnvironment() {
    const env = state.env || {};
    const vms = env.vms || [];
    const switches = env.switches || [];
    const ports = env.ports || {};
    const readiness = env.readiness || {};
    const ready = readiness.ready || {};
    const portRows = [
      ["模型网关 :8080", "gateway_8080"],
      ["控制面 :8081", "control_8081"],
      ["Ollama :11434", "ollama_11434"],
    ].map(([label, key]) => `<div class="port-row"><span>${esc(label)}</span><span class="${ports[key] ? "badge badge-ok" : "badge badge-neutral"}">${ports[key] ? "监听中" : "未监听"}</span></div>`).join("");
    const vmRows = vms.length ? vms.map((vm) => `<li><span>${esc(vm.name)}</span><span class="${String(vm.state).toLowerCase() === "running" ? "badge badge-ok" : "badge badge-neutral"}">${esc(vm.state)}</span></li>`).join("") : `<li><span class="muted">未发现 Arena VM</span></li>`;
    const switchRows = switches.length ? switches.map((sw) => `<li><span>${esc(sw.name)}</span><span class="tag">${esc(sw.type)}</span></li>`).join("") : `<li><span class="muted">未发现 Arena 虚拟交换机</span></li>`;
    const readinessRows = readiness && Object.keys(readiness).length ? `
      <li><span>Hyper-V</span><span class="${ready.hyperV ? "badge badge-ok" : "badge badge-bad"}">${ready.hyperV ? "就绪" : "未就绪"}</span></li>
      <li><span>WSL（可选）</span><span class="${ready.wsl ? "badge badge-ok" : "badge badge-neutral"}">${ready.wsl ? "就绪" : "未安装"}</span></li>
      <li><span>检测时间</span><span class="muted small">${esc(shortTime(readiness.checkedAt))}</span></li>
    ` : `<li><span class="muted">暂无 readiness.json</span></li>`;
    $("#environment-content").innerHTML = `
      ${env.hyperv_error ? `<div class="callout">Hyper-V 状态读取失败：${esc(env.hyperv_error)}</div>` : ""}
      <div class="env-grid">
        <div class="env-card">
          <h3>Hyper-V 虚拟机</h3>
          <div class="score-number">${esc(vms.filter((vm) => String(vm.state).toLowerCase() === "running").length)} <span class="muted small">/ ${esc(vms.length)} 运行中</span></div>
          <p class="muted small" style="margin: 8px 0 0;">只读展示当前状态；VM 与测试服务在验证后通常保持停止。</p>
        </div>
        <div class="env-card">
          <h3>宿主服务端口</h3>
          <div class="port-list">${portRows}</div>
        </div>
        <div class="env-card">
          <h3>就绪检查</h3>
          <ul class="list-plain">${readinessRows}</ul>
        </div>
      </div>
      <div class="env-tables">
        <div class="panel detail-panel">
          <h3>Arena VM</h3>
          <ul class="list-plain">${vmRows}</ul>
        </div>
        <div class="panel detail-panel">
          <h3>虚拟交换机</h3>
          <ul class="list-plain">${switchRows}</ul>
        </div>
      </div>
    `;
  }

  async function loadEnvironment() {
    try {
      state.env = await api("/api/environment");
      renderEnvironment();
      renderStats();
    } catch (error) {
      $("#environment-content").innerHTML = `<div class="error-state">读取环境状态失败：${esc(error.message)}</div>`;
    }
  }

  function providerHint(provider) {
    return provider === "ollama"
      ? "http://127.0.0.1:11434/v1"
      : "https://api.deepseek.com/v1";
  }

  function roleLabel(roleId) {
    return ROLE_LABELS[roleId] || roleId;
  }

  function roleCardHtml(role, index) {
    const provider = role.provider === "openai_compatible" ? "openai_compatible" : "ollama";
    const keyBadge = role.has_key
      ? `<span class="badge badge-ok" data-key-badge>Key 已保存</span>`
      : `<span class="badge badge-neutral" data-key-badge>未保存 Key</span>`;
    const keyState = role.has_key ? "● 已保存（留空保持不变）" : "尚未保存";
    const keyPlaceholder = role.has_key ? "已保存 Key，留空保持不变" : "输入 API Key（本地保存，可留空）";
    const clearKey = role.has_key
      ? `<label class="clear-key"><input type="checkbox" data-field="clear_key"> 清除已保存 Key</label>`
      : "";
    return `
      <section class="role-card" data-role="${esc(role.id)}">
        <div class="role-head">
          <div class="role-title-wrap">
            <span class="role-index">${String(index + 1).padStart(2, "0")}</span>
            <div>
              <h3>${esc(role.label)} <span class="role-tag">${esc(role.team_id)}</span></h3>
              <p>${esc(role.description || "")}</p>
            </div>
          </div>
          ${keyBadge}
        </div>
        <div class="role-grid">
          <div class="field">
            <label>接口类型</label>
            <select data-field="provider">
              <option value="ollama"${provider === "ollama" ? " selected" : ""}>本地 Ollama</option>
              <option value="openai_compatible"${provider === "openai_compatible" ? " selected" : ""}>OpenAI 兼容 API</option>
            </select>
          </div>
          <div class="field">
            <label>模型名</label>
            <input data-field="model" type="text" spellcheck="false" placeholder="qwen3:8b" value="${esc(role.model || "")}" required>
          </div>
          <div class="field role-timeout">
            <label>超时（秒）</label>
            <input data-field="timeout_seconds" type="number" min="10" max="600" step="1" value="${esc(role.timeout_seconds || 300)}" required>
          </div>
          <div class="field role-base-url">
            <label>API Base URL</label>
            <input data-field="base_url" type="url" spellcheck="false" placeholder="${esc(providerHint(provider))}" value="${esc(role.base_url || "")}" required>
          </div>
        </div>
        <div class="role-key-row">
          <div class="field grow">
            <div class="label-line">
              <label>API Key</label>
              <span class="key-state${role.has_key ? "" : " is-empty"}" data-key-state>${keyState}</span>
            </div>
            <div class="key-input-line">
              <input data-field="api_key" type="password" autocomplete="new-password" spellcheck="false" placeholder="${keyPlaceholder}">
              ${clearKey}
            </div>
          </div>
          <button class="btn btn-ghost btn-small role-test-btn" type="button" data-test-role="${esc(role.id)}">测试连接</button>
        </div>
        <div class="result-box role-result" data-role-result hidden></div>
      </section>
    `;
  }

  function renderRoleCards(roles) {
    $("#role-list").innerHTML = roles.map((role, index) => roleCardHtml(role, index)).join("");
  }

  function roleSummary(config) {
    const assignments = config.roles || {};
    const present = Object.entries(assignments).filter(([, info]) => info && info.present);
    if (!present.length) return { text: "该回合没有可配置的角色队伍", managed: 0, total: 0 };
    const parts = present.map(([roleId, info]) => {
      const models = (info.target_models || []).join(" / ") || "未知";
      return `${roleLabel(roleId)}→${models}`;
    });
    const managed = present.filter(([, info]) => info.managed).length;
    return { text: parts.join(" · "), managed, total: present.length };
  }

  function renderApplyRounds(configs) {
    const container = $("#apply-rounds");
    const toggle = $("#toggle-apply-all");
    if (toggle) toggle.textContent = "全选";
    if (!configs || !configs.length) {
      container.innerHTML = `<span class="muted small">没有找到可应用的网关配置。</span>`;
      return;
    }
    container.innerHTML = configs.map((cfg) => {
      const info = roleSummary(cfg);
      const fullyManaged = info.total > 0 && info.managed === info.total;
      const stateText = fullyManaged
        ? `已应用角色配置 ${info.managed}/${info.total}`
        : info.managed
          ? `部分应用 ${info.managed}/${info.total}，保存后可覆盖`
          : "尚未应用角色配置";
      return `
        <label class="apply-option">
          <input type="checkbox" value="${esc(cfg.round_id)}">
          <span class="apply-copy">
            <span class="apply-title">
              <strong>${esc(cfg.round_id)}</strong>
              <span class="apply-state${fullyManaged ? " is-managed" : ""}">${esc(stateText)}</span>
            </span>
            <small>${esc(info.text)}</small>
          </span>
        </label>
      `;
    }).join("");
  }

  async function loadSettings(options = {}) {
    try {
      const settings = await api("/api/settings");
      state.settings = settings;
      renderRoleCards(settings.roles || []);
      renderApplyRounds(settings.gateway_configs || []);
      if (!options.preserveMessages) setResult("#save-result", "", "info");
    } catch (error) {
      setResult("#save-result", `读取设置失败：${error.message}`, "bad");
    }
  }

  function rolePayload(card, includeSecrets) {
    const read = (name) => {
      const node = card.querySelector(`[data-field="${name}"]`);
      return node ? node.value : "";
    };
    const payload = {
      id: card.dataset.role,
      provider: read("provider"),
      base_url: read("base_url").trim(),
      model: read("model").trim(),
      timeout_seconds: Number(read("timeout_seconds")),
    };
    if (includeSecrets) {
      const key = read("api_key").trim();
      if (key) payload.api_key = key;
      const clearBox = card.querySelector('[data-field="clear_key"]');
      if (clearBox && clearBox.checked) payload.clear_key = true;
    }
    return payload;
  }

  function setResult(selector, text, kind) {
    const box = $(selector);
    box.hidden = !text;
    box.className = `result-box ${kind || "info"}`;
    box.textContent = text || "";
  }

  function setRoleResult(card, text, kind) {
    const box = card.querySelector("[data-role-result]");
    if (!box) return;
    box.hidden = !text;
    box.className = `result-box role-result ${kind || "info"}`;
    box.textContent = text || "";
  }

  async function testRole(roleId, button) {
    const card = $$(".role-card").find((node) => node.dataset.role === roleId);
    if (!card) return;
    const payload = rolePayload(card, false);
    delete payload.id;
    payload.role = roleId;
    const key = card.querySelector('[data-field="api_key"]').value.trim();
    if (key) payload.api_key = key;
    button.disabled = true;
    setRoleResult(card, `正在请求 ${roleLabel(roleId)} 的模型接口，请稍候…`, "info");
    try {
      const result = await api("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (result.ok) {
        const model = card.querySelector('[data-field="model"]').value.trim();
        const parts = [
          `✓ ${roleLabel(roleId)} 连接成功`,
          `HTTP ${result.status}`,
          `${result.latency_ms} ms`,
          `模型 ${result.model || model}`,
        ];
        if (result.reply_preview) parts.push(`回复：${result.reply_preview}`);
        if (result.usage) parts.push(`tokens：${result.usage.total_tokens ?? "?"}`);
        setRoleResult(card, parts.join(" · "), "ok");
        toast(`${roleLabel(roleId)} 连接测试成功`);
      } else {
        setRoleResult(card, `✗ ${roleLabel(roleId)} 连接失败：${result.error || "未知错误"}（HTTP ${result.status ?? "—"}）`, "bad");
      }
    } catch (error) {
      setRoleResult(card, `✗ ${roleLabel(roleId)} 测试失败：${error.message}`, "bad");
    } finally {
      button.disabled = false;
    }
  }

  async function saveSettings(event) {
    event.preventDefault();
    const cards = $$(".role-card");
    if (!cards.length) {
      setResult("#save-result", "角色配置尚未加载完成，请刷新后重试。", "bad");
      return;
    }
    const button = $("#save-settings-btn");
    button.disabled = true;
    setResult("#save-result", "正在保存角色配置…", "info");
    try {
      const payload = {
        roles: cards.map((card) => rolePayload(card, true)),
        apply_rounds: $$("#apply-rounds input[type=checkbox]:checked").map((box) => box.value),
      };
      const result = await api("/api/settings/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const lines = [result.message || "角色配置已保存"];
      for (const [roundId, roles] of Object.entries(result.applied_roles || {})) {
        const parts = Object.entries(roles).map(([roleId, info]) => `${roleLabel(roleId)}→${info.target_model}`);
        if (parts.length) lines.push(`${roundId}: ${parts.join(" · ")}`);
      }
      if (result.restart_required) {
        lines.push("请重启对应网关进程，新配置才会生效；已运行的 VM 不需要重建。");
        lines.push(`配置备份：${(result.backups || []).join("、")}`);
      }
      await loadSettings({ preserveMessages: true });
      setResult("#save-result", lines.join("\n"), result.restart_required ? "info" : "ok");
      toast("角色 AI 配置已保存");
    } catch (error) {
      setResult("#save-result", `保存失败：${error.message}`, "bad");
    } finally {
      button.disabled = false;
    }
  }

  function bindEvents() {
    $("#main-nav").addEventListener("click", (event) => {
      const button = event.target.closest(".nav-btn");
      if (!button) return;
      navigate(button.dataset.route);
    });
    $("#hero-settings-btn").addEventListener("click", () => navigate("settings"));
    $("#hero-env-btn").addEventListener("click", () => navigate("environment"));
    $("#rounds-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-open-round]");
      if (button) openRound(button.dataset.openRound);
    });
    $("#round-detail").addEventListener("click", (event) => {
      if (event.target.closest("[data-back]")) navigate("overview");
    });
    $("#refresh-btn").addEventListener("click", () => {
      if (state.route === "overview") loadOverview();
      else if (state.route === "settings") loadSettings();
      else if (state.route === "environment") loadEnvironment();
    });
    $("#role-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-test-role]");
      if (button) testRole(button.dataset.testRole, button);
    });
    $("#role-list").addEventListener("change", (event) => {
      const card = event.target.closest(".role-card");
      if (!card) return;
      if (event.target.matches('[data-field="provider"]')) {
        const urlInput = card.querySelector('[data-field="base_url"]');
        if (urlInput) urlInput.placeholder = providerHint(event.target.value);
      }
      if (event.target.matches('[data-field="clear_key"]')) {
        const keyInput = card.querySelector('[data-field="api_key"]');
        if (keyInput) {
          keyInput.disabled = event.target.checked;
          if (event.target.checked) keyInput.value = "";
        }
      }
    });
    $("#toggle-apply-all").addEventListener("click", () => {
      const boxes = $$("#apply-rounds input[type=checkbox]");
      const allChecked = boxes.length > 0 && boxes.every((box) => box.checked);
      boxes.forEach((box) => { box.checked = !allChecked; });
      $("#toggle-apply-all").textContent = allChecked ? "全选" : "取消全选";
    });
    $("#api-form").addEventListener("submit", saveSettings);
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    const requested = new URLSearchParams(window.location.search).get("view");
    const initial = requested === "settings" || requested === "environment" ? requested : "overview";
    navigate(initial);
  });
})();
