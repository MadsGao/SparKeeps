// 数据中心沿用原型的简报、账号卡片、粉丝趋势、发布日历和作品表。
const PFS = ["douyin", "bilibili", "xhs", "youtube", "x"];
let dcRange = "30";
let workPlatform = S.get("work-platform", "douyin");
if (!PFS.includes(workPlatform)) workPlatform = "douyin";
let workSort = "recent";
let workView = "published";
let workPage = 0;

function setDataRange(days) {
  dcRange = days;
  workPage = 0;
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
    ${workPanel()}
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
    <span class="acct-foot" title="${esc(details)}">${platform === "x" ? "X API 公开数据" : `近 ${dcRange} 天${label} <b>${dataNumber(snapshot?.value)}</b>`}${snapshot ? `<br>作品 <b>${dataNumber(snapshot.posts)}</b>` : ""}</span>
    ${account?.error || !account ? `<a class="acct-warn" href="#/settings?section=${platform === "x" ? "xapi" : "accounts"}" title="${esc(account?.error)}">${platform === "x" ? "配置 X API" : account ? "检查创作者中心" : "连接创作者中心"}</a>` : ""}
  </div>`;
}

function fansChart() {
  const days = Number(dcRange);
  const dates = Array.from({length: days}, (_, i) => dataDay(i - days));
  const end = dates.at(-1);
  const colors = ["var(--accent)", "#629d9c", "var(--ai)", "#bc7579", "#9081aa"];
  const tracks = PFS.map((platform, i) => {
    const entry = D.accounts[platform];
    const daily = new Map((entry?.snapshot?.fans_daily || []).filter(([, value]) => Number.isFinite(value)));
    const last = [...daily.keys()].sort().at(-1);
    const values = dates.map(day => daily.get(day));
    let status;
    if (!entry) status = "读取中";
    else if (last && last < end) status = "截至 " + shortDataDay(last);
    else if (last) status = values.every(Number.isFinite) ? "日报完整" : "部分日期有数据";
    else if (Number.isFinite(entry.snapshot?.fans)) status = "仅有总粉丝数";
    else status = entry.account ? "暂无日报" : "未连接";
    if (entry?.account?.error && last) status += /登录已过期/.test(entry.account.error) ? " · 登录已过期" : " · 更新失败";
    return { name: PLATFORM[platform], color: colors[i], values, status, visible: values.some(Number.isFinite) };
  });
  const plotted = tracks.filter(t => t.visible);
  const numbers = plotted.flatMap(t => t.values.filter(Number.isFinite));
  const min = Math.min(0, ...numbers), max = Math.max(0, ...numbers);
  const unit = 10 ** Math.floor(Math.log10(Math.max(1, (max - min) / 3)));
  const step = ([1, 2, 5, 10].find(n => n * unit >= (max - min) / 3) || 10) * unit;
  const hi = (min === 0 && max === 0) ? step : Math.ceil(max / step) * step;
  const lo = Math.floor(min / step) * step;
  const y = v => 6 + 140 * (hi - v) / (hi - lo);
  const x = i => 6 + i * 588 / (days - 1);
  const ticks = [];
  for (let n = lo; n <= hi; n += step) ticks.push(n);
  const marks = plotted.map(t => {
    let path = "";
    const dots = [];
    t.values.forEach((v,i) => {
      if (!Number.isFinite(v)) return;
      path += (Number.isFinite(t.values[i-1]) ? "L" : "M") + x(i) + " " + y(v);
      dots.push(`<circle cx="${x(i)}" cy="${y(v)}" r="2.1"/>`);
    });
    return `<g style="color:${t.color}"><path d="${path}"/>${dots.join("")}</g>`;
  }).join("");
  const readout = dates.map((day,i) => shortDataDay(day) + "　" + plotted.map(t =>
    t.name + " " + (Number.isFinite(t.values[i]) ? deltaText(t.values[i]) : "无数据")).join("　"));
  return `<section class="panel fans-panel" aria-label="每日净增粉丝"><header class="ph"><h2>每日净增粉丝</h2>
    <span class="muted">${shortDataDay(dates[0])} – ${shortDataDay(end)}</span></header>
    ${plotted.length ? `<div class="fans-inspect" aria-live="polite">${readout.at(-1)}</div>
    <div class="fans-plot"><div class="fans-axis">${ticks.map(n => `<span style="top:${y(n)/152*100}%">${dataNumber(n)}</span>`).join("")}</div>
    <div class="fans-lines"><svg viewBox="0 0 600 152" preserveAspectRatio="none" role="img" aria-label="各平台每日净增人数">
      ${ticks.map(n => `<line class="${n === 0 ? "zero" : ""}" x1="0" x2="600" y1="${y(n)}" y2="${y(n)}"/>`).join("")}${marks}</svg>
      <div class="fans-days">${readout.map(s => `<button aria-label="${esc(s)}" onfocus="inspectFanDay(this)" onpointerenter="inspectFanDay(this)" onclick="inspectFanDay(this)"></button>`).join("")}</div></div>
    <div class="chart-x">${[0,Math.floor((days-1)/2),days-1].map(i => `<span>${shortDataDay(dates[i])}</span>`).join("")}</div></div>`
    : '<p class="fans-empty">所选日期内暂无粉丝日报</p>'}
    <ul class="fans-sources">${tracks.map(t => `<li><b><i style="background:${t.visible ? t.color : "var(--hairline-strong)"}"></i>${t.name}</b><small>${t.status}</small></li>`).join("")}</ul></section>`;
}

function inspectFanDay(button) {
  const panel = button.closest(".fans-panel");
  panel.querySelector(".fans-inspect").textContent = button.getAttribute("aria-label");
  panel.querySelector(".fans-days .selected")?.classList.remove("selected");
  button.classList.add("selected");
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

const workPageSize = 6;
const workMetric = () => ({ x: "浏览", xhs: "观看" })[workPlatform] || "播放";
const workKind = (work) => work.kind || ({ xhs: "笔记", bilibili: "视频", youtube: "视频", x: "帖子" })[workPlatform] || "作品";
const sampleTime = (seconds) => new Date(seconds * 1000).toLocaleString("zh-CN", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false
});

function workDelta(work) {
  const history = work.history || [];
  if (history.length < 2 || !Number.isFinite(work.views)) return null;
  return history.at(-1)[1] - history.at(-2)[1];
}

function deltaText(value) {
  return Number.isFinite(value) ? (value > 0 ? "+" : "") + dataNumber(value) : "—";
}

function orderedWorks() {
  const entry = D.accounts[workPlatform];
  const growing = workView === "growth";
  const rows = [...((growing ? entry?.growth?.works : entry?.works) || [])];
  const rank = growing || workSort === "growth" ? workDelta : (row) => row.views;
  return rows.sort((a, b) => {
    if (growing || workSort !== "recent") {
      const difference = (rank(b) ?? -Infinity) - (rank(a) ?? -Infinity);
      if (difference) return difference;
    }
    return b.day.localeCompare(a.day) || (b.published || 0) - (a.published || 0);
  });
}

function updateWorkPanel(focusSelector) {
  const panel = $("#work-performance");
  if (!panel) return;
  panel.outerHTML = workPanel();
  if (focusSelector) $("#work-performance " + focusSelector)?.focus({ preventScroll: true });
}

function selectWorkPlatform(platform) {
  workPlatform = platform;
  S.set("work-platform", platform);
  workPage = 0;
  updateWorkPanel('.work-platforms [aria-pressed="true"]');
}

function setWorkView(view) {
  workView = view;
  workPage = 0;
  updateWorkPanel('.work-views [aria-pressed="true"]');
}

function sortWorks(order) {
  workSort = order;
  workPage = 0;
  updateWorkPanel("select");
}

function turnWorkPage(step) {
  workPage += step;
  updateWorkPanel(".work-item");
}

function workPanel() {
  const entry = D.accounts[workPlatform];
  const growing = workView === "growth";
  const growth = entry?.growth || {};
  const rows = orderedWorks();
  const label = workMetric();
  const lastPage = Math.max(0, Math.ceil(rows.length / workPageSize) - 1);
  workPage = Math.max(0, Math.min(lastPage, workPage));
  const start = workPage * workPageSize;
  const values = rows.map(row => row.views).filter(Number.isFinite).sort((a, b) => a - b);
  const middle = Math.floor(values.length / 2);
  const median = !values.length ? null : values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
  const stats = growing ? [["已监测作品", growth.tracked || 0], ["有两次读数", growth.comparable || 0], [label + "有增长", rows.length]]
    : [["已收录作品", rows.length], ["累计" + label, values.length ? values.reduce((a, b) => a + b, 0) : null], ["单条" + label + "中位数", median]];
  const last = Math.max(0, ...rows.map(row => row.captured || 0));
  const notice = entry?.snapshot?.works_notice || entry?.account?.error;
  const empty = !entry ? "正在读取作品…" : !entry.account
    ? (workPlatform === "x" ? "配置 X API 和自己的 @用户名后，在这里查看帖子表现。" : "连接" + PLATFORM[workPlatform] + "创作者中心后，在这里查看作品表现。")
    : growing ? (growth.comparable ? "最近两次读取之间，暂未发现" + label + "增长的作品。" : "积累两次读数后，这里会按增量排列作品。早期发布的作品也会参与。")
    : "近 " + dcRange + " 天发布的作品暂无记录。";
  const action = !entry ? "" : !entry.account || entry.account.error
    ? `<a class="btn ghost" href="#/settings?section=${workPlatform === "x" ? "xapi" : "accounts"}">${workPlatform === "x" ? "配置 X API" : "查看账号连接"}</a>`
    : `<button class="btn ghost" onclick="refreshMetrics('${workPlatform}')">刷新作品</button>`;
  const inventory = entry?.inventory;
  const coverage = inventory ? `上次读取 ${inventory.count} 条${Number.isInteger(inventory.total) ? " / 平台共 " + inventory.total + " 条" : ""}` : "上次已读取的作品";
  return `<section class="panel works" id="work-performance" aria-label="作品表现">
    <header class="ph"><h2>作品表现</h2><div class="work-views" role="group" aria-label="作品范围">
      <button onclick="setWorkView('published')" aria-pressed="${!growing}">近期发布</button><button onclick="setWorkView('growth')" aria-pressed="${growing}">最近增长</button></div></header>
    <div class="work-platforms" role="group" aria-label="按平台查看作品">${PFS.map(key =>
      `<button aria-label="${PLATFORM[key]}" aria-pressed="${key === workPlatform}" onclick="selectWorkPlatform('${key}')">${pfIcon(PLATFORM[key])}${PLATFORM[key]}</button>`).join("")}</div>
    ${rows.length || (growing && growth.tracked) ? `<div class="work-summary">${stats.map(([name, value]) =>
      `<div><small>${name}</small><strong class="num">${dataNumber(value)}</strong></div>`).join("")}</div>` : ""}
    ${rows.length ? `<div class="work-tools"><h3>${growing ? "最近增长的作品" : workPlatform === "x" ? "帖子明细" : "作品明细"}</h3>
      ${growing ? `<small>近 ${dcRange} 天读取 · 按两次读数差排序</small>` : `<label><small>近 ${dcRange} 天发布</small><select aria-label="作品排序" onchange="sortWorks(this.value)">${[["recent", "最新发布"], ["views", "累计" + label + "最高"], ["growth", "最近增量最高"]].map(([key, name]) =>
        `<option value="${key}" ${key === workSort ? "selected" : ""}>${name}</option>`).join("")}</select></label>`}</div>
    <div class="work-columns work-labels" aria-hidden="true"><span>作品 / 发布日期</span><span>累计${label}</span><span>较上次读取</span><span></span></div>
    ${rows.slice(start, start + workPageSize).map((work, index) => workItem(work, start + index)).join("")}
    <footer class="work-foot"><small>${coverage}${(inventory?.captured || last) ? " · " + sampleTime(inventory?.captured || last) : ""}${values.length < rows.length ? " · 其中 " + values.length + " 条返回" + label + "数" : ""}</small>
      ${lastPage ? `<div class="work-paging"><button aria-label="上一页作品" ${workPage ? "" : "disabled"} onclick="turnWorkPage(-1)">‹</button>
        <span>${workPage + 1} / ${lastPage + 1}</span><button aria-label="下一页作品" ${workPage < lastPage ? "" : "disabled"} onclick="turnWorkPage(1)">›</button></div>` : ""}</footer>`
    : `<div class="work-empty">${pfIcon(PLATFORM[workPlatform])}<p>${esc(empty)}</p>${action}</div>`}
    ${notice ? `<p class="work-notice">${esc(notice)}</p>` : ""}</section>`;
}

function workItem(work, index) {
  const delta = workDelta(work);
  const hint = delta == null ? "等待可比较的两次记录" : sampleTime(work.history.at(-2)[0]) + " 至 " + sampleTime(work.history.at(-1)[0]);
  return `<button class="work-columns work-item" onclick="openWorkMetrics(${index})">
    <span class="wk-title"><b>${esc(work.title)}</b><small>${shortDataDay(work.day)} · ${esc(workKind(work))}</small></span>
    <b class="num" aria-label="累计${workMetric()} ${dataNumber(work.views)}">${dataNumber(work.views)}</b>
    <span class="work-change num ${delta > 0 ? "up" : delta < 0 ? "down" : ""}" title="${esc(hint)}">${deltaText(delta)}</span>
    ${ic("chevron", "work-open")}</button>`;
}

function workCurve(history, label) {
  if (history.length < 2) {
    return `<div class="work-chart-pending">${ic("chart")}<p>${history.length ? "首次记录 " + sampleTime(history[0][0]) + " · " + dataNumber(history[0][1]) + " 次" + label : "平台暂未返回" + label + "数"}</p>
      ${history.length ? "<small>下次同步作品列表后，可以比较两次读数。</small>" : ""}</div>`;
  }
  const width = 480, height = 120;
  const counts = history.map(point => point[1]);
  const low = Math.min(...counts), high = Math.max(...counts);
  const first = history[0][0], last = history.at(-1)[0];
  const points = history.map(([time, value]) => [4 + (time - first) / (last - first) * (width - 8),
    high === low ? height / 2 : 5 + (high - value) / (high - low) * (height - 10)]);
  const labels = [high, low].filter((v, i, all) => all.indexOf(v) === i);
  return `<div class="work-plot"><div class="work-axis ${high === low ? "flat" : ""}">${labels.map(n => `<span>${dataNumber(n)}</span>`).join("")}</div>
    <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="累计${label}从 ${counts[0]} 到 ${counts.at(-1)}">
    ${[5, 60, 115].map(y => `<line x1="0" y1="${y}" x2="${width}" y2="${y}"/>`).join("")}
    <polyline points="${points.map(point => point.join(",")).join(" ")}"/>
    ${points.map(([x, y], i) => `<circle cx="${x}" cy="${y}" r="2.5"><title>${sampleTime(history[i][0])} · ${dataNumber(counts[i])}</title></circle>`).join("")}</svg>
    <div class="chart-x"><span>${sampleTime(first)}</span><span>${sampleTime(last)}</span></div></div>`;
}

function openWorkMetrics(index) {
  const row = orderedWorks()[index];
  if (!row) return;
  const label = workMetric();
  const history = row.history || [];
  const delta = workDelta(row);
  const name = PLATFORM[workPlatform];
  const metrics = [["likes", "点赞"], ["comments", workPlatform === "x" ? "回复" : "评论"], ["saves", "收藏"],
    ["shares", workPlatform === "x" ? "转帖" : "分享"], ["coins", "投币"]].filter(([key]) => Number.isFinite(row[key]));
  const sheet = openOverlay(`<div class="work-dialog-top"><span>${pfIcon(name)} ${esc(name)} · ${esc(workKind(row))}</span>
    <button class="ibtn" onclick="closeOverlay()" aria-label="关闭作品详情">${ic("x")}</button></div>
    <h3 class="serif">${esc(row.title)}</h3><p class="muted">${esc(row.day)} 发布</p>
    <div class="work-summary"><div><small>累计${label}</small><strong class="num">${dataNumber(row.views)}</strong></div>
    <div><small>较上次读取</small><strong class="num ${delta > 0 ? "up" : delta < 0 ? "down" : ""}">${deltaText(delta)}</strong></div></div>
    ${delta != null ? `<p class="work-interval">两次列表读取间 ${deltaText(delta)}　${sampleTime(history.at(-2)[0])} 至 ${sampleTime(history.at(-1)[0])}</p>` : ""}
    <section class="work-native-report" aria-live="polite"></section>
    ${metrics.length ? `<div class="work-interactions">${metrics.map(([key, title]) => `<span>${title} <b>${dataNumber(row[key])}</b></span>`).join("")}</div>` : ""}`, "work-dialog");
  sheet.setAttribute("aria-label", "作品详情");
  loadWorkReport(sheet.querySelector(".work-native-report"), row, workPlatform, label);
}

function reportChart(report, platform, label, days) {
  const series = report?.series || [];
  const zone = platform === "youtube" ? "America/Los_Angeles" : platform === "x" ? "UTC" : "Asia/Shanghai";
  const today = new Date().toLocaleDateString("sv-SE", { timeZone: zone });
  const start = Date.parse(today + "T00:00:00Z") - (days - 1) * 86400000;
  const points = series.filter(([day]) => Date.parse(day + "T00:00:00Z") >= start && day <= today);
  if (!points.length) return '<p class="work-report-status">所选日期内暂无平台日数据。</p>';
  const high = Math.max(1, ...points.map(([, n]) => n));
  const first = Date.parse(points[0][0] + "T00:00:00Z");
  const last = Date.parse(points.at(-1)[0] + "T00:00:00Z");
  const byDate = new Map(points);
  const bars = [];
  for (let ms = first; ms <= last; ms += 86400000) {
    const day = new Date(ms).toISOString().slice(0, 10);
    const v = byDate.get(day);
    const title = shortDataDay(day) + (v == null ? " · 平台未返回" : " · 新增" + label + " " + dataNumber(v));
    bars.push(`<span tabindex="0" aria-label="${esc(title)}" title="${esc(title)}" data-point="${esc(title)}"
      style="--daily-height:${(v || 0) / high * 100}%">${v == null ? "" : '<i></i>'}</span>`);
  }
  const peak = points.reduce((a,b) => a[1] >= b[1] ? a : b);
  return `<div class="daily-report"><div class="daily-legend"><span>单日最高 <b>${dataNumber(peak[1])}</b></span>
    <span class="daily-readout">${shortDataDay(peak[0])}</span></div>
    <div class="daily-bars" aria-label="每日新增${label}">${bars.join("")}</div>
    <div class="chart-x"><span>${shortDataDay(points[0][0])}</span><span>${shortDataDay(points.at(-1)[0])}</span></div></div>
    <div class="daily-source">${esc(PLATFORM[platform])} · 平台日报截至 ${shortDataDay(points.at(-1)[0])} · 最近读取 ${sampleTime(report.captured)}</div>`;
}

async function loadWorkReport(node, row, platform, label) {
  const days = Number(dcRange);
  const heading = `<h4>每日新增${label}</h4>`;
  const fallback = (note) => `<h4>本地累计${label}记录</h4><p class="work-report-status">${esc(note)}</p>${workCurve(row.history || [], label)}`;
  const source = platform === "x" ? "X Analytics" : PLATFORM[platform] + "创作者后台";
  if (!row.id || platform === "xhs") {
    node.innerHTML = fallback(!row.id ? "这条旧记录缺少平台作品 ID，当前展示已有读数。" : "当前笔记使用列表同步读数。");
    return;
  }
  const url = "/own/" + platform + "/works/" + encodeURIComponent(row.id) + "/report";
  node.innerHTML = heading + `<p class="work-report-status">正在读取${esc(source)}的历史报表…</p>`;
  let saved;
  function show(report, note = "") {
    node.innerHTML = heading + reportChart(report, platform, label, days) +
      (note ? `<p class="work-report-status">${esc(note)}</p>` : "");
    const readout = node.querySelector(".daily-readout");
    const latest = report.series?.at(-1);
    const dailyMetric = node.closest(".work-dialog")?.querySelector(".work-summary > div:last-child");
    if (latest && dailyMetric) {
      dailyMetric.innerHTML = `<small>${esc(shortDataDay(latest[0]))} 新增${label}</small><strong class="num">${dataNumber(latest[1])}</strong>`;
    }
    const describe = e => { if (readout && e.target.dataset.point) readout.textContent = e.target.dataset.point; };
    node.onfocusin = describe;
    node.onpointerover = describe;
  }
  try {
    saved = await request(url);
    if (!node.isConnected) return;
    if (!saved.supported) { node.innerHTML = fallback("当前平台使用列表同步读数。"); return; }
    if (saved.captured) show(saved, saved.fresh ? "" : "正在更新平台报表…");
    if (!saved.fresh) {
      const result = await request(url, "POST");
      if (node.isConnected) show(result);
    }
  } catch (error) {
    if (!node.isConnected) return;
    const note = error.message || "平台报表暂不可读。";
    if (saved?.captured) show(saved, note);
    else node.innerHTML = fallback(note);
  }
}
