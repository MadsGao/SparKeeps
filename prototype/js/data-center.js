// 数据中心沿用原型的简报、账号卡片、粉丝趋势、发布日历和作品表。
const PFS = ["douyin", "bilibili", "xhs", "youtube", "x"];
let dcRange = "30";

function setDataRange(days) {
  dcRange = days;
  run(refreshPage);
}

function pageData() {
  const snapshots = PFS.map((key) => D.accounts[key]?.snapshot).filter(Boolean);
  const updated = Math.max(0, ...snapshots.map((snapshot) => snapshot.captured_at || 0));
  const yesterday = dataDay(-1);
  const gains = snapshots.flatMap((snapshot) => (snapshot.fans_daily || []).filter(([day]) => day === yesterday));
  const change = gains.reduce((sum, [, value]) => sum + value, 0);
  renderTop(`<div class="crumb"><b>数据中心</b>${updated ? `<span>上次更新 ${dateText(updated)}</span>` : ""}</div>`);
  $("#topbar .top-right").insertAdjacentHTML("afterbegin", `<div class="seg glass">${["7", "30", "90"].map((days) =>
    `<button class="${dcRange === days ? "on" : ""}" ${days === "90" ? 'disabled title="当前支持近 7 天和近 30 天"' : `onclick="setDataRange('${days}')"`}>近 ${days} 天</button>`).join("")}</div>`);
  return `<div class="page dc">
    <section class="brief"><h1 class="serif">${gains.length ? `昨天，${gains.length} 个平台净${change < 0 ? "减少" : "增"}了 ${dataNumber(Math.abs(change))} 个粉丝。` : "我的内容表现"}</h1>
      <p>${snapshots.length ? `已读取 ${snapshots.length} 个平台的创作数据，统计周期以各平台报表为准。` : "完成创作者中心登录后，创作数据会显示在这里。"}</p></section>
    <div class="accts">${PFS.map((platform) => accountCard(platform, yesterday)).join("")}</div>
    <div class="dc-grid">
      ${fansChart()}
      <section class="panel"><header class="ph"><h2>发布日历</h2><span class="muted">近 5 周，每格一天</span></header>${calendar(snapshots)}</section>
    </div>
    <section class="panel works"><header class="ph"><h2>作品表现</h2><span class="muted">近期作品 · 同名且同日发布合并成一行</span></header>
      <div class="wk-row wk-head"><span>作品</span>${PFS.map((platform) => `<span>${pfIcon(PLATFORM[platform])}${PLATFORM[platform]}</span>`).join("")}</div>
      ${dataWorks().map(workRow).join("") || '<p class="tools muted">作品数据会在创作者中心更新后显示。</p>'}
    </section>
  </div>`;
}

const dataNumber = (value) => Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";

function dataDay(offset = 0) {
  const day = new Date();
  day.setDate(day.getDate() + offset);
  return day.toLocaleDateString("sv-SE");
}

function metricLabel(snapshot, platform) {
  return ({ impressions: "曝光", cumulative_views: platform === "x" ? "作品累计浏览" : "作品累计播放" })[snapshot?.metric] ||
    (platform === "xhs" ? "观看" : "播放");
}

function accountCard(platform, yesterday) {
  const { account, snapshot } = D.accounts[platform] || {};
  const name = PLATFORM[platform];
  const fans = snapshot?.fans;
  const gain = snapshot?.fans_daily?.find(([day]) => day === yesterday)?.[1];
  const label = metricLabel(snapshot, platform);
  const details = snapshot ? [snapshot.period_start && `${snapshot.period_start} 至 ${snapshot.period_end}`,
    snapshot.coverage, `作品 ${dataNumber(snapshot.posts)}`].filter(Boolean).join(" · ") : "";
  return `<div class="acct panel${snapshot ? "" : " off"}">
    <div class="acct-top">${pfIcon(name)}${account ? `<button title="更新 ${name} 创作数据" aria-label="更新 ${name} 创作数据" onclick="refreshMetrics('${platform}')">${name} · 立即刷新</button>` : `<span>${name}</span>`}<small title="${esc(account?.name)}">${esc(account?.name)}</small></div>
    <b class="serif"${Number.isFinite(fans) ? ` data-count="${fans >= 10000 ? Math.round(fans / 100) / 100 : fans}" data-unit="${fans >= 10000 ? "万" : ""}"` : ""}>${dataNumber(fans)}</b>
    <span class="m-sub">${gain == null ? "粉丝" : `<span class="${gain > 0 ? "up" : gain < 0 ? "down" : ""}">${dataNumber(gain)}</span> 昨日净增粉丝`}</span>
    <span class="acct-foot" title="${esc(details)}">近 ${dcRange} 天${label} <b>${dataNumber(snapshot?.value)}</b>${snapshot ? `<br>作品 <b>${dataNumber(snapshot.posts)}</b>` : ""}</span>
    ${account?.error || !account ? `<a class="acct-warn" href="#/settings?section=accounts" title="${esc(account?.error)}">${account ? "检查创作者中心" : "连接创作者中心"}</a>` : ""}
  </div>`;
}

function fansChart() {
  const colors = ["var(--accent)", "var(--ai)"];
  const tracks = PFS.map((platform) => ({ name: PLATFORM[platform], daily: D.accounts[platform]?.snapshot?.fans_daily || [] }))
    .filter(({ daily }) => daily.length > 1);
  const labels = tracks.map(({ name }, i) => `<i style="background:${colors[i % colors.length]}"></i>${name}`).join("");
  const dates = [...new Set(tracks.flatMap(({ daily }) => daily.map(([day]) => day)))].sort();
  const lines = tracks.map(({ daily }) => {
    let total = 0;
    return daily.map(([day, count]) => [day, total += count]);
  });
  const values = lines.flatMap((line) => line.map(([, total]) => total));
  const lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  const w = 600, h = 200;
  return `<section class="panel"><header class="ph"><h2>粉丝趋势</h2><span class="legend">${labels}</span></header>
    <div class="chart-wrap"><svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="粉丝净增趋势">
      ${[0, .25, .5, .75, 1].map((r) => `<line x1="0" x2="${w}" y1="${16 + r * (h - 32)}" y2="${16 + r * (h - 32)}"/>`).join("")}
      ${lines.map((line, i) => {
        const path = line.map(([day, total], point) => `${point ? "L" : "M"}${dates.indexOf(day) / (dates.length - 1) * w},${hi === lo ? h / 2 : h - 16 - (total - lo) / (hi - lo) * (h - 32)}`).join("");
        return `<path class="draw" pathLength="1" d="${path}" stroke="${colors[i % colors.length]}"/>`;
      }).join("")}</svg>
      ${dates.length ? `<div class="chart-x"><span>${shortDataDay(dates[0])}</span><span>${shortDataDay(dates[Math.floor(dates.length / 2)])}</span><span>${shortDataDay(dates.at(-1))}</span></div>` : ""}
      <p class="muted chart-note">${dates.length ? "显示平台报表中的累计净增粉丝" : "等待平台返回粉丝趋势。"}</p>
    </div></section>`;
}

function shortDataDay(iso) {
  return new Date(iso + "T00:00:00").toLocaleDateString("zh-CN", { month: "long", day: "numeric" });
}

function calendar(snapshots) {
  const days = ["一", "二", "三", "四", "五", "六", "日"];
  const offset = (new Date().getDay() + 6) % 7;
  const published = new Set(snapshots.flatMap((snapshot) => [...(snapshot.published_days || []), ...(snapshot.works || []).map((work) => work.day)]));
  const window = Array.from({ length: 35 }, (_, i) => dataDay(i - 28 - offset));
  return `<div class="cal"><div class="cal-days">${days.map((day) => `<span>${day}</span>`).join("")}</div>
    <div class="cal-grid">${window.map((day, i) => `<i class="${published.has(day) ? "on" : ""}${i === 28 + offset ? " today" : ""}" title="${day} ${published.has(day) ? "有发布" : "暂无发布记录"}"></i>`).join("")}</div>
    <p class="muted chart-note">根据创作者中心已读取的发布记录标记。</p></div>`;
}

function dataWorks() {
  const rows = new Map();
  for (const platform of PFS) {
    const snapshot = D.accounts[platform]?.snapshot;
    for (const work of snapshot?.works || []) {
      if (work.day < snapshot.period_start || work.day > snapshot.period_end) continue;
      const key = JSON.stringify([work.day, work.title.trim()]);
      const matched = rows.get(key);
      if (matched?.cells[platform]) {
        rows.set(Symbol(), { ...work, cells: { [platform]: work } });
        continue;
      }
      if (matched) matched.cells[platform] = work;
      else rows.set(key, { ...work, cells: { [platform]: work } });
    }
  }
  return [...rows.values()].sort((a, b) => b.day.localeCompare(a.day)).slice(0, 3);
}

function workRow(work) {
  return `<div class="wk-row"><span class="wk-title"><b class="serif">${esc(work.title)}</b><small>${shortDataDay(work.day)} 发布</small></span>
    ${PFS.map((platform) => work.cells[platform]
      ? `<span class="wk-cell"><b class="num">${dataNumber(work.cells[platform].views)}</b></span>`
      : '<span class="muted">—</span>').join("")}</div>`;
}

function refreshMetrics(platform) {
  run(async () => {
    const job = await request(`/own/${platform}/refresh?days=${dcRange}`, "POST");
    toast("已安排取数");
    followJob(job.job_id, async (result) => {
      if (result.error) toast(result.error);
      await refreshPage();
    });
  });
}
