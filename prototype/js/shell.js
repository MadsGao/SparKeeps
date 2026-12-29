// 外壳：导航栏、顶栏、主题、沉浸氛围、自定义颜色
const NAV = [
  ["overview", "概览", "home"], ["today", "内容库", "layers"], ["creators", "博主", "users"], ["ideas", "灵感", "quote"],
  ["favorites", "收藏", "bookmark"],
  ["data", "数据中心", "chart"],
];
const S = { get: (k, d) => { try { return JSON.parse(localStorage.getItem("lgk3-" + k)) ?? d; } catch { return d; } }, set: (k, v) => localStorage.setItem("lgk3-" + k, JSON.stringify(v)) };

function selectRailLink(rail, active) {
  const marker = $(".rail-marker",rail);
  const previous = marker?.getBoundingClientRect();
  let next;
  for (const link of rail.querySelectorAll("a:not(.rail-logo)")) {
    const selected = link.hash === "#/" + active;
    link.classList.toggle("on",selected);
    if (selected) {
      link.setAttribute("aria-current","page");
      next = link;
    } else link.removeAttribute("aria-current");
  }
  if (!next) return marker?.remove();
  if (marker?.parentElement===next) return;
  const fill = marker || document.createElement("i");
  fill.className = "rail-marker";
  fill.setAttribute("aria-hidden","true");
  fill.getAnimations().forEach(a=>a.cancel());
  next.prepend(fill);
  if (!previous || reduced) return;
  const rect = fill.getBoundingClientRect();
  fill.animate([{transform:`translateY(${previous.top-rect.top}px) scaleX(${previous.width/rect.width})`},
    {transform:"none"}],{duration:230,easing:"cubic-bezier(.2,.8,.2,1)"});
}

function updateRailApprovals() {
  const link = $('#rail a[href="#/settings"]');
  if (!link) return;
  const dot = $(".dot", link);
  if (!D.approvals.length) return dot?.remove();
  const marker = dot || document.createElement("i");
  marker.className = "dot";
  marker.title = D.approvals.length + " 项待审批";
  if (!dot) link.append(marker);
}

function bindRailSearch(input) {
  let composing = false;
  function showResults() {
    if (composing || !input.value.trim() || document.activeElement !== input) return;
    const value = input.value;
    input.value = "";
    openSearch(value);
  }
  input.addEventListener("compositionstart", () => { composing = true; });
  input.addEventListener("compositionend", () => {
    composing = false;
    // Wait for the browser's final input event before moving focus.
    setTimeout(showResults, 0);
  });
  input.addEventListener("input", event => {
    if (!event.isComposing) showResults();
  });
  input.addEventListener("keydown", event => {
    if (composing || event.isComposing || event.keyCode === 229) {
      event.stopPropagation();
      return;
    }
    if (event.key === "Escape") {
      event.stopPropagation();
      input.value = "";
      input.blur();
    } else if (event.key === "Enter") {
      event.preventDefault();
      openSearch(input.value);
      input.value = "";
    }
  });
}

function renderRail(active) {
  const open = S.get("rail", false);
  $("#shell").classList.toggle("open", open);
  if (active === "research") {
    const from = researchFrom();
    active = from === "history" ? "today" : from === "favorite-ideas" ? "favorites" : from || researchOrigin;
  }
  const rail = $("#rail");
  if (active === "agent") active = "settings";
  const layoutKey = "desktop";
  if (rail.dataset.layout === layoutKey) {
    const toggle = rail.querySelector("[aria-expanded][onclick='toggleRail()']");
    if (toggle.getAttribute("aria-expanded") !== String(open)) {
      toggle.setAttribute("aria-expanded", String(open));
      toggle.title = open ? "收起导航" : "展开导航";
      toggle.setAttribute("aria-label",toggle.title);
    }
    updateRailApprovals();
    selectRailLink(rail,active);
    return;
  }
  rail.dataset.layout = layoutKey;
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘K" : "Ctrl+K";
  rail.innerHTML = `
    <div class="rail-pair">
      <a class="rail-logo" href="#/overview" title="灵感库 · 返回概览" aria-label="灵感库，返回概览"><img src="assets/lingganku-logo.png" alt=""><span class="brand-name">灵感库</span></a>
      <button class="item rail-action" onclick="toggleRail()" aria-expanded="${open}" aria-label="${open ? "收起" : "展开"}导航" title="${open ? "收起" : "展开"}导航">${ic("sidebar")}</button>
    </div>
    <label class="rail-search">${ic("search")}<input id="rail-query" aria-label="搜索灵感库" placeholder="搜索灵感库" autocomplete="off" spellcheck="false"><kbd aria-hidden="true">${shortcut}</kbd></label>
    <button class="item rail-find" onclick="openSearch()" title="搜索 ${shortcut}" aria-label="搜索灵感库">${ic("search")}</button>
    <button class="item rail-intake" onclick="openIntake()" title="投递链接" aria-label="投递链接">${ic("plus")}<span class="lbl">投递链接</span></button>
    ${NAV.map(([k, l, i]) => `<a href="#/${k}" title="${l}">${ic(i)}<span class="lbl">${l}</span></a>`).join("")}
    <div class="bottom">
      <button type="button" class="item support-entry" aria-haspopup="dialog" aria-controls="early-support" onclick="openSupportDialog()">
        <svg viewBox="-1 -1 26 26" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="M4 9h4l12-5v16L8 15H4a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2ZM8 9v6m-3 0 2 6h3l-2-6M22 10v4"/></svg>
        <span class="lbl">更新与新功能</span><i class="support-unread" hidden aria-hidden="true"></i>
      </button>
      <button class="item task-summary" id="task-summary" type="button" popovertarget="task-center" aria-controls="task-center" aria-haspopup="dialog"><span class="task-symbol"></span><span class="lbl">任务中心</span><b hidden></b></button>
      <div class="rail-pair">
        <a href="#/settings" title="设置">${ic("settings")}<span class="lbl">设置</span></a>
        <button type="button" class="item rail-action" id="rail-theme" onclick="toggleTheme()">
          <span class="theme-symbol" aria-hidden="true">${ic("sun","theme-sun")}${ic("moon","theme-moon")}</span>
        </button>
      </div>
      <button type="button" id="cloud-entry" class="item" aria-haspopup="dialog"></button>
    </div>`;
  bindRailSearch($("#rail-query", rail));
  CloudAccount.mount(); CloudUI.mount();
  updateRailApprovals();
  updateDataLink();
  selectRailLink(rail,active);
  updateRailTheme();
  refreshSupportBadge();
  paintActiveJobs();
}

function latestSupportUpdate() {
  const current = currentReleaseArticle();
  return Array.from($(".log-reader").children)
    .find(article => releaseTimestamp(article.querySelector("time").dateTime) !== null &&
      (!current || releaseAtLeastCurrent(article.dataset.version, current.dataset.version)))?.dataset.update ?? "";
}

function defaultSupportUpdate() {
  return currentReleaseArticle()?.dataset.update ?? latestSupportUpdate();
}

function refreshSupportBadge() {
  const button = $(".support-entry");
  if (!button) return;
  const latest = latestSupportUpdate();
  const unread = Boolean(latest && S.get("support-read", "") !== latest);
  button.querySelector(".support-unread").hidden = !unread;
  button.title = unread ? "更新与新功能，有未读更新" : "更新与新功能";
  button.setAttribute("aria-label", button.title);
}

function selectSupportTab(tab) {
  for (const item of tab.parentElement.querySelectorAll('[role="tab"]')) {
    const selected = item === tab;
    item.setAttribute("aria-selected", String(selected));
    item.tabIndex = selected ? 0 : -1;
    document.getElementById(item.getAttribute("aria-controls")).inert = !selected;
  }
  $("#early-support").scrollTop = 0;
}

function supportTabKey(event) {
  const tabs = Array.from(event.currentTarget.children);
  const keys = { Home: tabs[0], End: tabs[1], ArrowLeft: tabs[1 - tabs.indexOf(event.target)], ArrowRight: tabs[1 - tabs.indexOf(event.target)] };
  const next = keys[event.key];
  if (!next) return;
  event.preventDefault();
  selectSupportTab(next);
  next.focus();
}

function lightSupportPass(event) {
  if (!matchMedia("(hover: hover) and (prefers-reduced-motion: no-preference)").matches) return;
  const card = event.currentTarget;
  const rect = card.getBoundingClientRect();
  const x = (event.clientX - rect.left) / rect.width;
  const y = (event.clientY - rect.top) / rect.height;
  card.style.setProperty("--gx", x * 100 + "%");
  card.style.setProperty("--gy", y * 100 + "%");
  card.style.setProperty("--rx", (y - .5) * -10 + "deg");
  card.style.setProperty("--ry", (x - .5) * 10 + "deg");
}

function showLogDate(id) {
  const reader = $(".log-reader");
  const changed = reader.querySelector("article:not([hidden])")?.dataset.update !== id;
  for (const article of document.querySelectorAll(".log-reader article")) {
    article.hidden = article.dataset.update !== id;
  }
  for (const button of document.querySelectorAll(".log-dates button")) {
    button.setAttribute("aria-current", String(button.value === id));
  }
  $(".log-picker").value = id;
  reader.scrollTop = 0;
  if (changed && $("#early-support").open && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const article = reader.querySelector("article:not([hidden])");
    article?.getAnimations().forEach(animation => animation.cancel());
    article?.animate([{opacity: 0, transform: "translateY(6px)"}, {opacity: 1, transform: "none"}],
      {duration: 220, easing: "cubic-bezier(.2,.75,.25,1)"});
  }
  if ($("#early-support").open && id === latestSupportUpdate()) {
    S.set("support-read", id);
    refreshSupportBadge();
  }
}

function prepareLogDates(selected = defaultSupportUpdate()) {
  const dates = $(".log-dates");
  if (!dates.childElementCount) {
    let month;
    const latestUpdate = latestSupportUpdate();
    for (const article of $(".log-reader").children) {
      const time = article.querySelector("time");
      const validDate = releaseTimestamp(time.dateTime) !== null;
      const [year, m, d] = time.dateTime.slice(0, 10).split("-").map(Number);
      const monthLabel = validDate ? `${year} 年 ${m} 月` : "日期未注明";
      const day = validDate ? `${m} 月 ${d} 日` : monthLabel;
      const dateLabel = validDate ? `${year} 年 ${day}` : day;
      const {version, update} = article.dataset;
      const title = version || article.querySelector("h3")?.textContent || day;
      const latest = update === latestUpdate;
      time.textContent = (version ? version + "  ·  " : "") + dateLabel;
      if (month?.getAttribute("aria-label") !== monthLabel) {
        month = document.createElement("div");
        month.className = "log-month";
        month.setAttribute("role", "group");
        month.setAttribute("aria-label", monthLabel);
        const heading = document.createElement("h3");
        heading.textContent = monthLabel;
        month.append(heading);
        dates.append(month);
      }
      const button = document.createElement("button");
      button.value = update;
      button.innerHTML = `<strong>${esc(title)}</strong>${latest ? "<small>最新</small>" : ""}<span>${day}</span>`;
      button.onclick = () => showLogDate(update);
      month.append(button);
      $(".log-picker").add(new Option(`${title} · ${dateLabel}${latest ? "（最新）" : ""}`, update));
    }
  }
  showLogDate(selected || $(".log-picker").options[0]?.value || "");
}

function openSupportDialog() {
  const dialog = $("#early-support");
  prepareLogDates();
  $(".log-dates").scrollTop = 0;
  selectSupportTab($("#log-tab"));
  dialog.showModal();
  showLogDate($(".log-picker").value);
  refreshReleaseNotes();
  desktopUpdateCommand("state");
  refreshSupportBadge();
}

window.addEventListener("storage", event => {
  if (!event.key || event.key === "lgk3-support-read") refreshSupportBadge();
});

let activeJobs = [], fetchingJobs = false;
let waitingCount = null, savedWaiting = null, captureOpen = false, captureError = "";
function captureWaits(job) {
  return job.state === "waiting" && ["COMPONENT_CAPTURE", "COMPONENT_DRIVER", "COMPONENT_CAPTURE_DAMAGED"].includes(job.error_code);
}
function hideCapture() {
  S.set("browser-later", true);
  captureOpen = false;
  $("#browser-download")?.remove();
  $("#task-summary")?.focus({preventScroll:true});
}
async function downloadCapture(button) {
  button.disabled = true;
  captureError = "";
  try {
    const task = await startComponent("capture");
    await refreshActiveJobs();
    followJob(task.job_id, async job => {
      captureError = job.error || "";
      if (job.state === "done") {
        S.set("browser-later", false);
        toast("浏览器组件已就绪");
      }
      await refreshActiveJobs();
    });
  } catch (error) {
    captureError = error.message;
    await refreshActiveJobs();
  }
}
function captureSummary(waits) {
  const labels = new Map([
    ["monitor", "博主监测"], ["login", "账号登录"], ["metrics", "创作数据更新"],
    ["video", "视频加载"], ["process", "文稿处理"], ["monitor_detail", "订阅作品补全"],
    ["cover", "封面获取"], ["brief", "简介生成"], ["article_video", "文章视频转写"],
  ]);
  let saved = 0;
  const counts = new Map();
  for (const job of waits) {
    if (job.kind === "submit") { saved++; continue; }
    const label = labels.get(job.kind) ?? "其他";
    counts.set(label, (counts.get(label) || 0) + 1);
  }
  const pending = Array.from(counts, ([label, n]) => `${n} 个${label}任务`).join("、");
  const links = saved ? `${saved} 条链接已保存` : "";
  const text = pending ? `${links ? links + "，另有 " : ""}${pending}等待处理` : links;
  return { saved, text: text ? text + "。" : "" };
}
async function paintCapture(explicit = false) {
  const waits = activeJobs.filter(captureWaits);
  const count = waits.length;
  const { saved, text } = captureSummary(waits);
  if (explicit || (savedWaiting !== null && saved > savedWaiting && !S.get("browser-later", false))) captureOpen = true;
  savedWaiting = saved;
  waitingCount = count;
  if (!count || !captureOpen) {
    if (!count) captureOpen = false;
    $("#browser-download")?.remove();
    return;
  }
  const parts = await request("/components");
  if (!captureOpen || !waitingCount) return;
  const items = componentGroups.capture.map(key => parts[key]).filter(Boolean);
  const bytes = componentDownloadSize(items);
  const compatible = items.every(item => item.state !== "incompatible");
  let panel = $("#browser-download");
  if (!panel) {
    panel = document.createElement("aside");
    panel.id = "browser-download";
    panel.setAttribute("aria-label","任务中心");
    panel.innerHTML = '<strong></strong><p class="muted" role="status"></p><details hidden><summary>其他任务</summary><div></div></details><footer><button class="btn sm" onclick="hideCapture()">稍后</button><button class="btn primary sm" onclick="downloadCapture(this)"></button></footer>';
    document.body.append(panel);
  }
  const installing = activeJobs.find(j => j.kind === "component" && j.capture);
  $("strong",panel).textContent = `有 ${count} 个任务需要浏览器组件`;
  const status = text + (captureError || installing?.step || (compatible ?
    "组件就绪后自动继续，其他任务照常进行。" : "浏览器组件与当前应用或系统不兼容，请前往设置查看。"));
  const message = $("p",panel);
  if (message.textContent !== status) message.textContent = status;
  const others = activeJobs.filter(j => !captureWaits(j) && j !== installing);
  $("details",panel).hidden = !others.length;
  $("details div",panel).textContent = others.map(j => taskLabel(j) + " · " + jobState[j.state]).join("、");
  const action = $(".primary",panel);
  action.disabled = !!installing || !compatible;
  action.textContent = installing ? "正在安装…" : !compatible ? "不兼容" :
    bytes ? `${captureError ? "重试" : "下载"} · ${componentSize(bytes)}` : "继续任务";
}
function taskLabel(job) {
  if (job.error_code === "COMPONENT_MISSING") return "缺少采集浏览器或驱动";
  if (job.error_code === "COMPONENT_CAPTURE_DAMAGED") return "采集组件需要重新安装";
  if (captureWaits(job)) return "等待浏览器组件";
  if (job.error_code === "ASR_NOT_CONFIGURED") return "等待启用本地转写";
  if (job.error_code === "PLATFORM_DENIED") return "平台拒绝读取";
  if (job.error_code === "PLATFORM_RATE_LIMIT") return "访问过于频繁";
  if (["PLATFORM_VERIFICATION", "ACCESS_UNCONFIRMED"].includes(job.error_code)) return "访问状态待确认";
  if (job.error_code === "COMPONENT_SIGNATURE") return "组件未通过安全校验";
  if (job.wait_account) return (PLATFORM[job.wait_account.split(":")[0]] || "") +
    (job.error_code === "CHALLENGE" ? " 等待验证" : " 等待登录");
  return (job.state === "running" && job.step) || jobTitle[job.kind] || "后台任务";
}
async function refreshActiveJobs() {
  if (fetchingJobs || document.hidden) return;
  fetchingJobs = true;
  try {
    const previous = activeJobs;
    activeJobs = await request("/jobs/active", "GET", undefined, {cache: "no-store"});
    updateTaskSnapshot(previous);
    paintActiveJobs();
    await paintCapture();
    if (route.name === "settings" &&
        (activeJobs.some(job => ["install", "component"].includes(job.kind)) ||
         Object.values(D.settings.components?.tasks || {}).some(pendingComponent))) {
      await refreshComponentSettings();
    }
    const savedChanged = previous.filter(j => j.kind === "submit").map(j => j.id).sort().join() !==
      activeJobs.filter(j => j.kind === "submit").map(j => j.id).sort().join();
    if (savedChanged && ["today","overview"].includes(route.name) && !$("#overlay.on") &&
        !document.activeElement?.matches("input, textarea, [contenteditable]")) {
      const page = route.name;
      await loadLibrary();
      if (route.name === page) render(false);
    }
  } catch {
    // Keep the previous snapshot until the local service responds again.
  } finally { fetchingJobs = false; }
}
function startTaskMonitor() {
  refreshActiveJobs();
  setInterval(refreshActiveJobs, 3000);
  document.addEventListener("visibilitychange", refreshActiveJobs);
}
function updateDataLink() {
  const link = $('#rail a[href="#/data"]');
  if (link) link.style.display = S.get("show-data", true) ? "" : "none";
}
function toggleDataLink(button) {
  const visible = !S.get("show-data", true);
  S.set("show-data", visible);
  button.classList.toggle("on", visible);
  button.setAttribute("aria-checked", String(visible));
  updateDataLink();
}
function toggleRail() { S.set("rail", !S.get("rail", false)); renderRail(route.name); $('#rail [onclick="toggleRail()"]').focus({preventScroll: true}); }

function renderTop(html) { $("#topbar").innerHTML = html + '<div class="top-right"></div>'; }
function updateRailTheme() {
  const button = $("#rail-theme");
  if (!button) return;
  const dark = theme() === "dark";
  const label = dark ? "切换到浅色" : "切换到深色";
  button.title = label;
  button.setAttribute("aria-label",label);
}

const theme = () => document.documentElement.dataset.theme;
function setTheme(t) {
  if (t) S.set("theme-pref", t); else localStorage.removeItem("lgk3-theme-pref");
  const v = t || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  document.documentElement.dataset.theme = v;
  if (t) localStorage.setItem("lgk3-theme", v); else localStorage.removeItem("lgk3-theme");
  applyColors();
  updateRailTheme();
  const follow = $("#follow-system-theme");
  if (follow) {
    follow.classList.toggle("on", !t);
    follow.setAttribute("aria-checked", String(!t));
  }
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if (!S.get("theme-pref", null)) setTheme(null);
});
function toggleTheme() { setTheme(theme() === "dark" ? "light" : "dark"); }

// 自定义意义色：深色模式下自动提亮
const PRESETS = { accent: ["#e9a23b", "#e8735a", "#d9b25a", "#c58adf", "#5cc28a"], ai: ["#8fa8c8", "#9aa3ad", "#7fb2b0", "#a99bd6", "#b0b8c8"] };
function applyColors() {
  const s = document.documentElement.style, c = S.get("colors", {}), dark = theme() === "dark";
  ["accent", "ai"].forEach((k) => {
    if (!c[k]) return s.removeProperty("--" + k);
    s.setProperty("--" + k, dark ? c[k] : `color-mix(in srgb, ${c[k]} 70%, black)`);
  });
}

// 沉浸氛围：两层交叉淡入，避免闪烁
let ambFlip = 0;
function ambient(bg) {
  const el = $("#ambient"), on = S.get("ambient", true) && bg;
  el.hidden = !on;
  if (!on) return;
  const layers = $$("div", el), next = layers[ambFlip ^ 1], cur = layers[ambFlip];
  if (cur.dataset.bg === bg) return;
  next.style.backgroundImage = bg; next.dataset.bg = bg;
  next.style.opacity = 1; cur.style.opacity = 0; ambFlip ^= 1;
}
