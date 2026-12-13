// 概览：Agent 每日简报
function pageOverview() {
  const today = new Date().toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "short" });
  renderTop(`<div class="crumb"><b>概览</b><span>${today}</span></div>`);
  const picks = D.recent.slice(0, 3);
  const accounts = PFS.map((platform) => [platform, D.overviewAccounts[platform]?.snapshot]).filter(([, snapshot]) => snapshot);
  const performance = overviewPerformance(accounts);
  const fans = accounts.map(([, snapshot]) => snapshot.fans).filter(Number.isFinite);
  const yesterday = dataDay(-1);
  const gains = accounts.flatMap(([, snapshot]) => (snapshot.fans_daily || []).filter(([day]) => day === yesterday));
  const change = gains.reduce((sum, [, value]) => sum + value, 0);
  const latest = D.approvals[0];
  const topics = Number(picks.length > 0) + Number(!!latest);
  const w = 520, h = 120;
  const line = performance.daily.length > 1 ? linePath(performance.daily.map(([, count]) => count), w, h, 10, 0) : "";
  return `
  <div class="page ov">
    <section class="brief">
      <h1 class="serif">${topics ? `今天有 ${topics} 件事值得你关注。` : "今天有什么值得关注？"}</h1>
      <p>${[
        `今日收录 ${D.readingCounts.collected} 条 · 待阅 ${(D.readingCounts.manual_pending || 0)} 条。`,
        latest ? `Agent 有 ${D.approvals.length} 项建议等你确认。` : "",
      ].join("") || "关注的博主更新和你投递的作品会汇总在这里。"}</p>
    </section>

    <section class="metrics">
      <a class="metric panel" href="#/today"><span class="m-lbl">今日收录</span>${overviewNumber(D.readingCounts.collected)}<span class="m-sub">待阅 ${(D.readingCounts.manual_pending || 0)} 条</span></a>
      <a class="metric panel" href="#/data"><span class="m-lbl">近 7 日播放</span>${overviewNumber(performance.total)}<span class="m-sub">${performance.label}</span></a>
      <a class="metric panel" href="#/data"><span class="m-lbl">粉丝总数</span>${overviewNumber(fans.length ? fans.reduce((sum, value) => sum + value, 0) : null)}<span class="m-sub">${gains.length ? `<span class="${change < 0 ? "down" : "up"}">${change > 0 ? "+" : ""}${dataNumber(change)}</span> 昨日 · ${gains.length} 个平台` : `已读取 ${fans.length} 个平台`}</span></a>
      <a class="metric panel" href="#/agent"><span class="m-lbl">待你处理</span>${overviewNumber(D.approvals.length)}<span class="m-sub">Agent 需要你确认</span></a>
    </section>

    <div class="ov-cols">
      <section class="panel picks">
        <header class="ph"><h2>今日重点</h2>${picks.length ? '<span class="ai-badge agent">最近收录</span>' : ""}<a class="more" href="#/today">查看待阅 ${(D.readingCounts.manual_pending || 0)} 条</a></header>
        ${picks.map((f) => { const c = cr(f.c); return `
          <article class="pick${f.kind === "xpost" && !f.cover ? " post-no-cover" : ""}" data-feed-id="${f.id}">
            <a class="pick-media" href="${researchHref(f.id, "today")}">${media(f)}</a>
            <div class="pick-body">
              <div class="pick-meta"><span class="kind">${f.link_pending ? "链接已保存 · 待补全" : KIND[f.kind]}</span></div>
              <h3 class="serif"><a href="${researchHref(f.id, "today")}">${esc(previewText(f.title, 64))}</a></h3>
              ${["text","xpost"].includes(f.kind) ? "" : `<p>${esc(previewText(f.brief, 100))}</p>`}
              <div class="pick-foot">${workSource(f, c)}<a class="btn sm" href="${researchHref(f.id, "today")}">${ic(f.kind === "video" ? "read" : "pen")}${f.kind === "video" ? "深入研究" : "阅读笔记"}</a></div>
            </div>
          </article>`; }).join("") ||
          '<div class="tools empty-inline"><p class="muted">关注的更新会出现在这里。</p><button class="btn sm" onclick="openIntake()">投递链接</button></div>'}
      </section>

      <div class="ov-side">
        <section class="panel perf">
          <header class="ph"><h2>我的内容表现</h2><a class="more" href="#/data">最近 7 天</a></header>
          <div class="perf-top"><div>${overviewNumber(performance.total)}<span class="m-sub">${performance.label}</span></div>
            ${line ? `<svg class="spark-lg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="每日播放与观看趋势"><defs><linearGradient id="pg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity=".28"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
              <path d="${line}L${w},${h}L0,${h}Z" fill="url(#pg)"/><path class="draw" pathLength="1" d="${line}" fill="none" stroke="var(--accent)" stroke-width="2"/></svg>` : ""}</div>
          ${line ? `<div class="perf-days">${performance.daily.map(([day]) => `<span>${esc(day.slice(5).replace("-", "/"))}</span>`).join("")}</div>` : ""}
          ${accounts.length ? `<div class="perf-pfs">${accounts.map(([platform, snapshot]) => `<span title="${esc(metricLabel(snapshot, platform))}">${pfIcon(PLATFORM[platform])}${PLATFORM[platform]}<b>${overviewValue(snapshot.value)}</b></span>`).join("")}</div>` : ""}
        </section>
        ${agentFeed()}
      </div>
    </div>

    ${latest ? `<section class="suggest panel">
      <span class="ai-badge agent">建议</span>
      <div class="suggest-copy">${previewDisclosure(latest.body, 140)}</div>
      <a class="btn" href="#/research/${latest.content_id}">查看依据</a><a class="btn primary" href="#/agent">处理建议</a>
    </section>` : ""}
  </div>`;
}

function overviewPerformance(accounts) {
  const reports = accounts.filter(([, { metric, value }]) => metric === "views" && Number.isFinite(value));
  const [, first] = reports[0] || [];
  const comparable = reports.filter(([, snapshot]) => snapshot.period_start === first.period_start && snapshot.period_end === first.period_end);
  const total = comparable.length ? comparable.reduce((sum, [, { value }]) => sum + value, 0) : null;
  const dates = (first?.trend || []).map(([day]) => day);
  const aligned = dates.length === 7 && comparable.every(([, { trend }]) =>
    trend?.length === dates.length && trend.every(([day, count], i) => day === dates[i] && Number.isFinite(count)));
  return {
    total,
    label: comparable.length ? `播放与观看 · ${comparable.length} 个平台` : "等待创作者数据",
    daily: aligned ? dates.map((day, i) => [day, comparable.reduce((sum, [, { trend }]) => sum + trend[i][1], 0)]) : [],
  };
}

function overviewValue(value) {
  return Number.isFinite(value) && value >= 10000 ? `${dataNumber(Math.round(value / 1000) / 10)} 万` : dataNumber(value);
}

function overviewNumber(value) {
  if (!Number.isFinite(value)) return '<b class="serif">—</b>';
  if (value >= 10000) return `<b class="serif"><span data-count="${Math.round(value / 1000) / 10}">0</span><small>万</small></b>`;
  return `<b class="serif" data-count="${value}">0</b>`;
}

function agentFeed() {
  const active = D.runs.some((job) => job.state === "running");
  return `<section class="panel agentfeed">
    <header class="ph"><h2>Agent 工作动态</h2>${active ? '<span class="live">运行中</span>' : ""}</header>
    ${D.runs.slice(0, 3).map((job) => `<div class="run ${job.state === "failed" ? "fail" : job.state}">${ic(job.state === "done" ? "checkCircle" : "circle")}<span>${esc(job.kind === "submit" && job.state === "done" ? "作品信息已获取" : job.step || jobTitle[job.kind])}</span><time title="${jobState[job.state]}">${feedTime(job.created)}</time></div>`).join("") ||
      '<p class="tools muted">执行记录会出现在这里。</p>'}
    ${D.approvals.length ? `<div class="run wait">${ic("circle")}<span>待确认：${D.approvals.length} 项 Agent 建议</span><a class="btn sm" href="#/agent">查看</a></div>` : ""}
  </section>`;
}
