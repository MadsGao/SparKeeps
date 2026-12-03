// 外壳：导航栏、顶栏、主题、沉浸氛围、自定义颜色
const NAV = [
  ["overview", "概览", "home"], ["today", "内容库", "layers"], ["creators", "博主", "users"], ["ideas", "灵感", "quote"],
  ["favorites", "收藏", "bookmark"],
  ["data", "数据中心", "chart"], ["agent", "Agent", "agent"],
];
const S = { get: (k, d) => { try { return JSON.parse(localStorage.getItem("lgk3-" + k)) ?? d; } catch { return d; } }, set: (k, v) => localStorage.setItem("lgk3-" + k, JSON.stringify(v)) };

function renderRail(active) {
  const open = S.get("rail", false);
  $("#shell").classList.toggle("open", open);
  if (active === "research") {
    const from = researchFrom();
    active = from === "history" ? "today" : from === "favorite-ideas" ? "favorites" : from || researchOrigin;
  }
  const rail = $("#rail");
  const layoutKey = [open, D.approvals.length].join("/");
  if (rail.dataset.layout === layoutKey) {
    for (const link of rail.querySelectorAll("a[title]:not(.rail-logo)")) {
      link.classList.toggle("on", link.hash === "#/" + active);
    }
    return;
  }
  rail.dataset.layout = layoutKey;
  rail.innerHTML = `
    <a class="rail-logo" href="#/overview" title="灵感库 · 返回概览" aria-label="灵感库，返回概览"><img src="assets/lingganku-logo.png" alt=""><span class="brand-name">灵感库</span></a>
    ${NAV.map(([k, l, i]) => `<a href="#/${k}" class="${k === active ? "on" : ""}" title="${l}">${ic(i)}<span class="lbl">${l}</span>${k === "agent" && D.approvals.length ? `<i class="dot" title="${D.approvals.length} 项待审批"></i>` : ""}</a>`).join("")}
    <div class="sep"></div>
    <button class="item" onclick="openIntake()" title="投递链接 ⌘V">${ic("link")}<span class="lbl">投递链接</span></button>
    <button class="item" onclick="openSearch()" title="搜索 ⌘K">${ic("search")}<span class="lbl">搜索</span></button>
    <div class="bottom">
      <button class="item task-summary" id="task-summary" hidden onclick="openTaskList()"><b></b><span class="lbl"></span></button>
      <button type="button" class="item support-entry" aria-haspopup="dialog" aria-controls="early-support" onclick="openSupportDialog()">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="m14 2 1.4 3 3.3.4-2.4 2.3.6 3.3L14 9.4 11.1 11l.6-3.3-2.4-2.3 3.3-.4zM2 16l4-3h3l3 2h3a1.5 1.5 0 0 1 0 3h-5m7-2 3-2a1.4 1.4 0 0 1 1.6 2.3L15 21H7l-3 1"/></svg>
        <span class="lbl">支持与更新</span><i class="support-unread" hidden aria-hidden="true"></i>
      </button>
      <a href="#/settings" class="${active === "settings" ? "on" : ""}" title="设置">${ic("settings")}<span class="lbl">设置</span></a>
      <button class="item" onclick="toggleRail()" aria-expanded="${open}" title="${open ? "收起" : "展开"}导航">${ic("sidebar")}<span class="lbl">${open ? "收起" : "展开"}导航</span></button>
    </div>`;
  refreshSupportBadge();
  paintActiveJobs();
}

function latestSupportUpdate() {
  return $("#early-support [data-update]").dataset.update;
}

function refreshSupportBadge() {
  const button = $(".support-entry");
  if (!button) return;
  const unread = S.get("support-read", "") !== latestSupportUpdate();
  button.querySelector(".support-unread").hidden = !unread;
  button.title = unread ? "支持与更新，有未读更新" : "支持与更新";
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
  for (const article of document.querySelectorAll(".log-reader article")) {
    article.hidden = article.dataset.update !== id;
  }
  for (const button of document.querySelectorAll(".log-dates button")) {
    button.setAttribute("aria-current", String(button.value === id));
  }
  $(".log-picker").value = id;
  $(".log-reader").scrollTop = 0;
  if ($("#early-support").open && id === latestSupportUpdate()) {
    S.set("support-read", id);
    refreshSupportBadge();
  }
}

function prepareLogDates(selected = latestSupportUpdate()) {
  const dates = $(".log-dates");
  if (!dates.childElementCount) {
    for (const article of document.querySelectorAll(".log-reader article")) {
      const label = article.querySelector("time").textContent;
      const button = document.createElement("button");
      button.value = article.dataset.update;
      button.textContent = label;
      button.onclick = () => showLogDate(button.value);
      dates.append(button);
      $(".log-picker").add(new Option(label, button.value));
    }
  }
  showLogDate(selected);
}

function openSupportDialog() {
  const dialog = $("#early-support");
  prepareLogDates();
  selectSupportTab($("#log-tab"));
  dialog.showModal();
  refreshReleaseNotes();
  desktopUpdateCommand("state");
  S.set("support-read", latestSupportUpdate());
  refreshSupportBadge();
}

window.addEventListener("storage", event => {
  if (!event.key || event.key === "lgk3-support-read") refreshSupportBadge();
});

let activeJobs = [], fetchingJobs = false;
function taskLabel(job) {
  return (job.state === "running" && job.step) || jobTitle[job.kind] || "后台任务";
}
function paintActiveJobs() {
  const button = $("#task-summary");
  if (button) {
    button.hidden = !activeJobs.length;
    if (activeJobs.length) {
      const job = activeJobs[0];
      const label = taskLabel(job);
      button.title = `${activeJobs.length} 个后台任务 · ${jobState[job.state]} · ${label}${job.title ? " · " + job.title : ""}`;
      button.setAttribute("aria-label", button.title);
      $("b", button).textContent = activeJobs.length;
      $(".lbl", button).textContent = label;
    }
  }
  const list = $("#active-job-list");
  if (list) list.innerHTML = activeJobs.map(job =>
    `<p><strong>${esc(taskLabel(job))}</strong> · ${esc(jobState[job.state])}${job.title ? "<br>" + esc(job.title) : ""}</p>`
  ).join("") || "<p>当前没有进行中的任务</p>";
}
function openTaskList() {
  openOverlay('<h3 class="serif">后台任务</h3><div id="active-job-list"></div><button class="btn" onclick="closeOverlay()">关闭</button>', "intake-sheet");
  paintActiveJobs();
}
async function refreshActiveJobs() {
  if (fetchingJobs || document.hidden) return;
  fetchingJobs = true;
  try {
    activeJobs = await request("/jobs/active", "GET", undefined, {cache: "no-store"});
    paintActiveJobs();
  } catch {
    // Keep the previous snapshot until the local service responds again.
  } finally { fetchingJobs = false; }
}
function startTaskMonitor() {
  refreshActiveJobs();
  setInterval(refreshActiveJobs, 3000);
  document.addEventListener("visibilitychange", refreshActiveJobs);
}
function toggleRail() { S.set("rail", !S.get("rail", false)); renderRail(route.name); $('#rail [onclick="toggleRail()"]').focus({preventScroll: true}); }

function renderTop(html) { $("#topbar").innerHTML = html + `<div class="top-right">${topRight()}</div>`; }
function topRight(extra = "") {
  return `${extra}<button class="ibtn" onclick="toggleTheme()" title="切换深浅色">${ic(theme() === "dark" ? "sun" : "moon")}</button>`;
}

const theme = () => document.documentElement.dataset.theme;
function setTheme(t) {
  if (t) S.set("theme-pref", t); else localStorage.removeItem("lgk3-theme-pref");
  const v = t || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  document.documentElement.dataset.theme = v;
  if (t) localStorage.setItem("lgk3-theme", v); else localStorage.removeItem("lgk3-theme");
  applyColors();
  for (const button of $$('[onclick="toggleTheme()"]')) button.innerHTML = ic(v === "dark" ? "sun" : "moon");
  for (const button of $$("[data-theme-choice]")) {
    const active = button.dataset.themeChoice === (t || "");
    button.classList.toggle("on", active);
    button.setAttribute("aria-pressed", String(active));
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
