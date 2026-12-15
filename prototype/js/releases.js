let refreshingReleases = false;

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

function displayReleaseNotes(releases) {
  const reader = $(".log-reader");
  const selected = $(".log-picker").value;
  const scroll = reader.scrollTop;
  const timeline = $(".log-dates");
  const offset = timeline.scrollTop;
  const focused = timeline.contains(document.activeElement);
  for (const old of reader.querySelectorAll(".github-release")) old.remove();
  const entries = document.createDocumentFragment();
  for (const release of releases) {
    const article = document.createElement("article");
    article.className = "github-release";
    article.dataset.update = release.id;
    article.hidden = true;
    const date = document.createElement("time");
    date.dateTime = release.date;
    article.dataset.version = release.version;
    article.append(date, releaseBody(release));
    entries.append(article);
  }
  reader.prepend(entries);
  $(".log-dates").replaceChildren();
  $(".log-picker").replaceChildren();
  prepareLogDates(Array.from(reader.children).some(article => article.dataset.update === selected)
    ? selected : latestSupportUpdate());
  if (selected && $(".log-picker").value === selected) {
    reader.scrollTop = scroll;
    timeline.scrollTop = offset;
    if (focused) timeline.querySelector('[aria-current="true"]')?.focus({preventScroll:true});
  }
  refreshSupportBadge();
}

async function refreshReleaseNotes() {
  const cache = S.get("release-notes", null);
  if (refreshingReleases || (cache && Date.now() - cache.time < 30 * 60 * 1000)) return;
  refreshingReleases = true;
  try {
    const response = await fetch("/release-notes");
    if (!response.ok) return;
    const releases = await response.json();
    S.set("release-notes", { time: Date.now(), releases });
    displayReleaseNotes(releases);
  } catch {
    // Keep the cached or bundled release notes available offline.
  } finally {
    refreshingReleases = false;
  }
}

function desktopUpdateCommand(action) {
  window.webkit?.messageHandlers?.desktopUpdates?.postMessage(action);
}

function renderDesktopUpdate(update) {
  $("#desktop-update").hidden = false;
  $("#update-version").textContent = "当前版本 " + update.version;
  $("#update-status").textContent = update.status;
  $("#update-auto").checked = update.auto;
  $("#update-check").disabled = update.busy;
  const action = $("#update-action");
  action.hidden = !update.action;
  action.textContent = update.action === "install" ? "重启并更新" : "下载更新";
  action.onclick = () => desktopUpdateCommand(update.action);
}

window.addEventListener("DOMContentLoaded", () => {
  const cache = S.get("release-notes", null);
  if (cache) displayReleaseNotes(cache.releases);
  refreshReleaseNotes();
  $("#update-check").onclick = () => desktopUpdateCommand("check");
  $("#update-auto").onchange = event => desktopUpdateCommand(event.target.checked ? "auto-on" : "auto-off");
  desktopUpdateCommand("state");
});

async function prepareDesktopUpdate() {
  if ($("#panelText")?.value.trim() || noteSaving.size ||
      [...irisScroll.values()].some(entry => entry.draft?.trim()) ||
      $("textarea[name=text]")) {
    return "还有未保存的笔记。请先保存，再点「重启并更新」。";
  }
  try {
    const { ready } = await request("/desktop/prepare-restart", "POST");
    if (!ready) return "后台任务正在执行。完成后请再次点击「重启并更新」。";
    return null;
  } catch {
    return "无法确认后台任务状态，请稍后重试。";
  }
}
