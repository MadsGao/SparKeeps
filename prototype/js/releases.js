let refreshingReleases = false;
let bundledReleaseNotes;
const releaseCacheKey = "release-notes-v2";

function releaseVersionKey(version) {
  return version?.trim().toLowerCase().replace(/^v(?=\d)/, "");
}

function currentReleaseArticle() {
  return $(".log-reader [data-current-release]");
}

function releaseAtLeastCurrent(version, current) {
  const candidate = releaseVersionKey(version);
  if (!/^\d+\.\d+\.\d+$/.test(candidate ?? "")) return false;
  const floor = releaseVersionKey(current).split(".").map(Number);
  const parts = candidate.split(".").map(Number);
  const difference = parts.findIndex((part, i) => part !== floor[i]);
  return difference === -1 || parts[difference] > floor[difference];
}

function releaseTimestamp(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)?$/.test(value)) return null;
  const day = Date.parse(value.slice(0, 10));
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp) || !Number.isFinite(day) ||
      new Date(day).toISOString().slice(0, 10) !== value.slice(0, 10)) return null;
  return timestamp;
}

function orderReleaseNotes(entries) {
  const sorted = entries.map(entry => ({...entry, timestamp: releaseTimestamp(entry.date)}))
    .sort((a, b) => (b.timestamp ?? -Infinity) - (a.timestamp ?? -Infinity) ||
      (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const ids = new Set(), versions = new Set();
  return sorted.filter(({id, version}) => {
    const key = releaseVersionKey(version);
    if (ids.has(id) || (key && versions.has(key))) return false;
    ids.add(id);
    if (key) versions.add(key);
    return true;
  });
}

function releaseBody(release) {
  const body = document.createElement("div");
  // The local service renders Markdown with raw HTML and unsafe URLs disabled.
  body.innerHTML = release.html;
  const version = release.version.replace(/^v/i, "");
  const first = body.firstElementChild;
  if (first?.matches("h1,h2,h3") && !first.querySelector("a") &&
      first.textContent.trim().replace(/^灵感库\s*/, "").replace(/^v/i, "") === version) {
    first.remove();
  }
  // Some older releases use a fully bold paragraph for each section heading.
  for (const line of body.querySelectorAll(":scope > p")) {
    const bold = line.querySelector(":scope > strong:only-child");
    if (!bold || bold.textContent !== line.textContent || bold.textContent.length > 36) continue;
    const title = document.createElement("h2");
    title.append(...bold.childNodes);
    line.replaceWith(title);
  }
  if (!body.textContent.trim()) body.textContent = "此版本没有附带更新说明。";
  return body;
}

function validRemoteReleaseNotes(releases) {
  return Array.isArray(releases) ? releases.filter(release =>
    typeof release?.id === "string" && release.id &&
    typeof release.version === "string" && release.version.trim() &&
    typeof release.html === "string").map(release => ({
    ...release,
    date: releaseTimestamp(release.published_at) === null ? release.date : release.published_at,
  })) : [];
}

function mergeRemoteReleaseNotes(fresh, cached) {
  const versions = new Set(fresh.map(entry => releaseVersionKey(entry.version)));
  const ids = new Set(fresh.map(entry => entry.id));
  return orderReleaseNotes([...fresh, ...cached.filter(entry =>
    !versions.has(releaseVersionKey(entry.version)) && !ids.has(entry.id))]);
}

function displayReleaseNotes(releases) {
  const reader = $(".log-reader");
  const selected = $(".log-picker").value;
  const scroll = reader.scrollTop;
  const timeline = $(".log-dates");
  const offset = timeline.scrollTop;
  const focused = timeline.contains(document.activeElement);
  bundledReleaseNotes ??= Array.from(reader.children, article => ({
    id: article.dataset.update,
    version: article.dataset.version,
    date: article.querySelector("time").dateTime,
    article,
  }));
  const current = bundledReleaseNotes.find(entry => entry.article.hasAttribute("data-bundled-release"));
  const currentKey = releaseVersionKey(current?.version);
  const correction = current && releases.find(entry => releaseVersionKey(entry.version) === currentKey &&
    releaseTimestamp(entry.date) !== null && releaseBody(entry).textContent !== "此版本没有附带更新说明。");
  const local = correction ? bundledReleaseNotes.filter(entry => entry !== current) : bundledReleaseNotes;
  const remote = releases.filter(entry => releaseVersionKey(entry.version) !== currentKey);
  if (correction) remote.push({...correction, id: current.id, version: current.version});
  if (current) current.article.dataset.currentRelease = "";
  const articles = orderReleaseNotes([...local, ...remote]).map(entry => {
    if (entry.article) return entry.article;
    const article = document.createElement("article");
    article.className = "github-release";
    article.dataset.update = entry.id;
    article.dataset.version = entry.version.trim();
    if (entry.id === current?.id) article.dataset.currentRelease = "";
    const date = document.createElement("time");
    if (entry.timestamp !== null) date.dateTime = entry.date;
    article.append(date, releaseBody(entry));
    return article;
  });
  reader.replaceChildren(...articles);
  $(".log-dates").replaceChildren();
  $(".log-picker").replaceChildren();
  prepareLogDates(Array.from(reader.children).some(article => article.dataset.update === selected)
    ? selected : defaultSupportUpdate());
  if (selected && $(".log-picker").value === selected) {
    reader.scrollTop = scroll;
    timeline.scrollTop = offset;
    if (focused) timeline.querySelector('[aria-current="true"]')?.focus({preventScroll:true});
  }
  refreshSupportBadge();
}

async function refreshReleaseNotes() {
  const version = currentReleaseArticle()?.dataset.version ?? "";
  const cache = S.get(releaseCacheKey, null);
  if (refreshingReleases || (cache?.version === version && Date.now() - cache.time < 30 * 60 * 1000)) return;
  refreshingReleases = true;
  try {
    const response = await fetch("/release-notes");
    if (!response.ok) return;
    const fresh = await response.json();
    if (!Array.isArray(fresh)) return;
    const current = releaseVersionKey(version);
    const eligible = validRemoteReleaseNotes(fresh).filter(entry =>
      releaseVersionKey(entry.version) !== current ||
      (releaseTimestamp(entry.date) !== null && entry.html.trim()));
    const releases = mergeRemoteReleaseNotes(eligible, cachedReleaseNotes(version));
    displayReleaseNotes(releases);
    S.set(releaseCacheKey, { time: Date.now(), version, releases });
  } catch {
    // Keep the cached or bundled release notes available offline.
  } finally {
    refreshingReleases = false;
  }
}

function cachedReleaseNotes(version) {
  const cache = S.get(releaseCacheKey, null);
  const entries = validRemoteReleaseNotes((cache ?? S.get("release-notes", null))?.releases);
  if (cache?.version === version) return orderReleaseNotes(entries);
  return orderReleaseNotes(entries.filter(entry => releaseVersionKey(entry.version) !== releaseVersionKey(version)));
}

function desktopUpdateCommand(action) {
  window.webkit?.messageHandlers?.desktopUpdates?.postMessage(action);
}

let desktopUpdateState;
let desktopUpdatePending = false;

function sendDesktopUpdate(action) {
  if (!desktopUpdateState || desktopUpdatePending) return;
  if (action !== "auto-on" && action !== "auto-off" && desktopUpdateState?.busy) return;
  desktopUpdatePending = true;
  syncDesktopUpdateControls();
  desktopUpdateCommand(action);
}

function syncDesktopUpdateControls() {
  const { busy, action } = desktopUpdateState;
  $("#update-check").disabled = desktopUpdatePending || busy;
  $("#update-auto").disabled = desktopUpdatePending;
  $("#update-action").disabled = desktopUpdatePending || busy || !action;
}

function renderDesktopUpdate(update) {
  desktopUpdateState = update;
  desktopUpdatePending = false;
  $("#desktop-update").hidden = false;
  $("#update-version").textContent = "当前版本 " + update.version;
  $("#update-status").textContent = update.status;
  $("#update-auto").checked = update.auto === true;
  const action = $("#update-action");
  action.hidden = !["download", "install"].includes(update.action);
  action.textContent = update.action === "install" ? "重启并更新" : update.action === "download" ? "下载更新" : "";
  action.onclick = () => { if (!action.hidden) sendDesktopUpdate(update.action); };
  syncDesktopUpdateControls();
}

window.addEventListener("DOMContentLoaded", () => {
  const version = $(".log-reader [data-bundled-release]")?.dataset.version ?? "";
  displayReleaseNotes(cachedReleaseNotes(version));
  refreshReleaseNotes();
  $("#update-check").onclick = () => sendDesktopUpdate("check");
  $("#update-auto").onchange = event => sendDesktopUpdate(event.target.checked ? "auto-on" : "auto-off");
  desktopUpdateCommand("state");
});

const desktopUpdateNoteWarning = "还有未保存的笔记。请先保存，再点「重启并更新」。";

function hasUnsavedDesktopUpdateNotes() {
  const panelText = $("#panelText");
  const edit = $("#overlay:not([inert]) .idea-edit textarea");
  return Boolean(
    ideaLibrary.saving || ideaLibrary.draft.trim() || pendingNoteWrites ||
    panelText?.value.trim() || noteSaving.size ||
    [...irisScroll].some(([id, entry]) => (id !== drawerState.id || !panelText) && entry.draft?.trim()) ||
    [...postDrafts.values()].some(text => text.trim()) ||
    $("#overlay:not([inert]) .idea-thread textarea")?.value.trim() ||
    (edit && edit.value !== edit.defaultValue) ||
    hasUnsavedAnchoredNotes()
  );
}

const desktopRestartTickets = new Map();
async function cancelDesktopUpdate(attempt) {
  const ticket = desktopRestartTickets.get(attempt);
  desktopRestartTickets.delete(attempt);
  if (ticket) await request("/desktop/cancel-restart?ticket=" + encodeURIComponent(ticket), "POST").catch(() => {});
}

async function prepareDesktopUpdate(attempt) {
  const started = Date.now();
  if (hasUnsavedDesktopUpdateNotes()) return desktopUpdateNoteWarning;
  try {
    const { ready, ticket, reason } = await request("/desktop/prepare-restart", "POST");
    if (ready && ticket) desktopRestartTickets.set(attempt, ticket);
    if (Date.now() - started >= 15000) {
      await cancelDesktopUpdate(attempt);
      return "后台任务检查已过期，请重新点击更新。";
    }
    if (hasUnsavedDesktopUpdateNotes()) {
      await cancelDesktopUpdate(attempt);
      return desktopUpdateNoteWarning;
    }
    if (ready && !ticket) return "无法确认后台任务状态，请重试。";
    if (!ready) return reason || "后台任务正在执行。完成后请再次点击「重启并更新」。";
    return null;
  } catch (error) {
    if (error.status === 401) return "请先登录灵感库，再重启并更新。";
    return "无法确认后台任务状态，请稍后重试。";
  }
}
