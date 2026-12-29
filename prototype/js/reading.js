// Progress belongs to the work, regardless of where its detail page was opened.
const READING_SCALE = 10000;
let readingTracker = null;

function startReading(work) {
  if (readingTracker?.id === work.id && readingTracker.version === work.reading.version) return;
  stopReading();
  readingTracker = {
    id: work.id, version: work.reading.version, session: crypto.randomUUID(),
    elapsed: 0, sentElapsed: 0, last: performance.now(), video: null,
    visibleSince: new Map(), visited: new Set(), pending: new Map(), sending: new Set(),
  };
}

function stopReading() {
  if (!readingTracker) return;
  queueReadingTime(readingTracker);
  flushReading(readingTracker);
  readingTracker = null;
}

function recordCoverage(tracker, track, from, to) {
  if (from >= to) return;
  const ranges = tracker.pending.get(track) || [];
  const last = ranges.at(-1);
  if (last && last[0] <= from && last[1] >= from) last[1] = Math.max(last[1], to);
  else ranges.push([from, to]);
  tracker.pending.set(track, ranges);
}

async function flushReading(tracker) {
  for (const [track, ranges] of [...tracker.pending]) {
    if (tracker.sending.has(track)) continue;
    if (!ranges.length && tracker.sentElapsed >= tracker.elapsed) continue;
    tracker.pending.delete(track);
    tracker.sending.add(track);
    const elapsed = Math.floor(tracker.elapsed);
    let sent = false;
    try {
      const status = await request("/contents/" + tracker.id + "/reading", "POST", {
        version: tracker.version, session: tracker.session, elapsed, track, ranges,
      }, { keepalive: true });
      tracker.sentElapsed = Math.max(tracker.sentElapsed, elapsed);
      sent = true;
      if (status.version === tracker.version) applyReadingCheckpoint(tracker.id, status);
    } catch {
      tracker.pending.set(track, ranges.concat(tracker.pending.get(track) || []));
    } finally {
      tracker.sending.delete(track);
      if (sent && tracker !== readingTracker && tracker.pending.size) flushReading(tracker);
    }
  }
}

function applyReadingCheckpoint(id, status) {
  const f = D.details[id];
  if (!f || f.reading.version !== status.version) return;
  const completed = !f.reading.read_at && !f.reading.ignored && status.read_at;
  f.reading = { ...f.reading, read_at: status.read_at || f.reading.read_at, percent: Math.max(f.reading.percent, status.percent) };
  if (route.name === "research" && route.arg === id) updateReadStatus(f);
  if (completed) run(refreshReadingQueue);
}

function collectVideo(tracker, now, active, closing = false) {
  const video = $("#actualVideo");
  if (!active || !video || (video.paused && !closing) || video.seeking || !Number.isFinite(video.duration) || video.duration <= 0) {
    tracker.video = null;
    return;
  }
  const previous = tracker.video;
  const position = video.currentTime;
  tracker.video = { element: video, position, now };
  if (!previous || previous.element !== video) return;
  const wall = (now - previous.now) / 1000;
  const delta = position - previous.position;
  if (wall > .7 || delta <= 0 || delta > wall * video.playbackRate + .1) return;
  const scaled = (seconds) => Math.max(0, Math.min(READING_SCALE, Math.floor(seconds / video.duration * READING_SCALE)));
  recordCoverage(tracker, "video", scaled(previous.position), scaled(position));
}

function watchVideoReading(video) {
  if (!video) return;
  for (const event of ["playing", "seeking", "seeked", "ratechange", "pause", "ended"]) {
    video.addEventListener(event, () => {
      const tracker = readingTracker;
      const reading = tracker && D.details[tracker.id]?.reading;
      if (!reading || reading.read_at || reading.ignored || route.arg !== tracker.id || video !== $("#actualVideo")) return;
      const closing = event === "pause" || event === "ended";
      if (!closing) tracker.video = null;
      collectVideo(tracker, performance.now(), document.visibilityState === "visible" && document.hasFocus(), closing);
      if (closing) tracker.video = null;
    });
  }
}

function visibleReading() {
  const top = $("#topbar").getBoundingClientRect().bottom;
  const bottom = innerHeight;
  const image = $("[data-reading-image]");
  const readings = [];
  if (image?.complete && image.naturalWidth) {
    const rect = image.getBoundingClientRect();
    if (Math.min(bottom, rect.bottom) - Math.max(top, rect.top) >= Math.min(rect.height, bottom - top) / 2) {
      const count = item(route.arg).images.length;
      const index = Number(image.dataset.readingImage);
      readings.push({ track: "gallery", from: Math.round(index / count * READING_SCALE),
        to: Math.round((index + 1) / count * READING_SCALE) });
    }
  }
  const text = $("[data-reading-track]");
  if (!text) return readings;
  const nodes = $$("[data-reading-text]", text);
  const lengths = nodes.map((node) => Number(node.dataset.originalLength) || node.textContent.replace(/\s/g, "").length);
  const total = lengths.reduce((sum, length) => sum + length, 0);
  let offset = 0;
  nodes.forEach((node, i) => {
    const length = lengths[i];
    const rect = node.getBoundingClientRect();
    if (length && rect.height && rect.top < bottom && rect.bottom > top) {
      const from = (offset + length * Math.max(0, top - rect.top) / rect.height) / total;
      const to = (offset + length * Math.min(rect.height, bottom - rect.top) / rect.height) / total;
      const start = Math.round(from * 1000);
      const end = Math.round(to * 1000);
      for (let bucket = start; bucket < end; bucket++) {
        readings.push({ track: text.dataset.readingTrack, from: bucket * 10, to: (bucket + 1) * 10 });
      }
    }
    offset += length;
  });
  return readings;
}

function sampleReading() {
  const tracker = readingTracker;
  const f = tracker && D.details[tracker.id];
  if (!f || route.name !== "research" || route.arg !== tracker.id || f.reading.ignored || f.reading.read_at) return;
  const now = performance.now();
  const foreground = document.visibilityState === "visible" && document.hasFocus();
  collectVideo(tracker, now, foreground);
  const visible = foreground && !$("#drawer.on, #overlay.on") ? visibleReading() : [];
  const since = new Map();
  for (const { track, from, to } of visible) {
    const key = track + ":" + from + ":" + to;
    if (tracker.visited.has(key)) continue;
    const first = now - tracker.last <= 700 ? (tracker.visibleSince.get(key) ?? now) : now;
    if (now - first >= 1000) {
      tracker.visited.add(key);
      recordCoverage(tracker, track, from, to);
    } else since.set(key, first);
  }
  if (visible.length && tracker.hadVisible) tracker.elapsed += Math.min(300, now - tracker.last);
  tracker.hadVisible = visible.length > 0;
  tracker.visibleSince = since;
  tracker.last = now;
  if (visible.length) tracker.lastTextTrack = visible[0].track;
  if (tracker.elapsed - tracker.sentElapsed >= 1000) queueReadingTime(tracker);
}

function queueReadingTime(tracker) {
  const track = tracker.lastTextTrack;
  if (track && tracker.elapsed > tracker.sentElapsed && !tracker.pending.has(track)) tracker.pending.set(track, []);
}
setInterval(sampleReading, 250);
setInterval(() => { if (readingTracker) flushReading(readingTracker); }, 800);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden || !readingTracker) return;
  readingTracker.video = null;
  readingTracker.visibleSince.clear();
  readingTracker.hadVisible = false;
  queueReadingTime(readingTracker);
  flushReading(readingTracker);
});
window.addEventListener("pagehide", stopReading);

async function refreshReadingQueue() {
  const revision = libraryRevision, profile = desktopProfile;
  const current = () => revision === libraryRevision && profile === desktopProfile;
  const [counts, rows] = await Promise.all([
    request("/reading/counts"), request("/contents?view=today&source=manual"), loadFilteredFeed(current),
  ]);
  if (!current()) return;
  D.readingCounts = counts;
  D.feed = rows.map(normalize);
  if (route.name === "research") updateResearchQueue();
  else if (route.name === "overview") await refreshPage();
  else if (route.name === "today") render(false);
}

function updateReadStatus(f) {
  const { ignored, read_at, percent } = f.reading;
  const status = $("#research-reading");
  const bookmark = $("#research-bookmark");
  const disposition = $("#research-disposition");
  const cloudOnly = f.cloudFeedId && !f.cloudMember;
  if (!status || !bookmark) return;
  if (cloudOnly) status.replaceChildren();
  else if (ignored || read_at) {
    status.innerHTML = `<span class="reading-state">${ignored ? "已忽略" : "✓ 已读"}</span>`;
  } else if (isReaderPost(f)) {
    status.replaceChildren();
  } else {
    status.innerHTML = `<span class="reading-state"><span class="reading-ring" style="--progress:${percent}%"></span>已浏览 ${percent}%</span>`;
  }
  bookmark.setAttribute("aria-pressed", Boolean(f.favorite));
  bookmark.classList.toggle("saved", Boolean(f.favorite));
  bookmark.setAttribute("aria-label", f.cloudFeedId ? (f.favorite ? "已加书签" : "书签") : (f.favorite ? "已收藏" : "收藏"));
  bookmark.title = f.cloudFeedId ? (f.favorite ? "已加书签" : "书签") : (f.favorite ? "已收藏" : "收藏");
  bookmark.innerHTML = ic(f.favorite ? "bookmarkOn" : "bookmark") + (bookmark.classList.contains("dock-bookmark") ? "" : f.cloudFeedId ? (f.favorite ? "已加书签" : "书签") : (f.favorite ? "已收藏" : "收藏"));
  if (!disposition || cloudOnly) return;
  disposition.textContent = ignored ? "恢复待阅" : "忽略";
  disposition.onclick = () => changeDisposition(f.id, ignored ? "restore" : "ignore");
}

function setWorkDock(nav, open) {
  if (!nav) return;
  clearTimeout(nav.closeTimer);
  const pinned = nav.classList.contains("dock-pinned");
  if (pinned && !open && nav.querySelector(".confirm-armed, [aria-haspopup][aria-expanded=true]")) return;
  const grip = nav.querySelector(".dock-grip");
  const directions = nav.querySelector("#work-directions");
  if (pinned && nav.classList.contains("open") === open) return;
  nav.classList.toggle("open", open);
  grip.setAttribute("aria-expanded", String(open));
  directions.inert = !open;
  if (!pinned) return;
  grip.tabIndex = open ? -1 : 0;
  // Keep the shell as the pointer target until all five controls have settled.
  nav.opening = null;
  nav.classList.remove("ready");
  if (open) {
    const motion = nav.getAnimations({ subtree: true }).filter(a =>
      a.transitionProperty === "width" || a.transitionProperty === "translate");
    if (!motion.length) nav.classList.add("ready");
    else {
      const opening = nav.opening = Promise.allSettled(motion.map(a => a.finished));
      opening.then(() => {
        if (nav.opening === opening && nav.isConnected) nav.classList.add("ready");
      });
    }
  }
}
function delayWorkDockClose(nav, delay = nav.classList.contains("dock-pinned") ? 600 : 120) {
  clearTimeout(nav.closeTimer);
  nav.closeTimer = setTimeout(() => {
    if (!nav.isConnected || nav.matches(":hover, :has(:focus-visible)")) return;
    setWorkDock(nav, false);
  }, delay);
}
function revealWorkDock(nav) {
  setWorkDock(nav, true);
  delayWorkDockClose(nav, 2000);
}

// A small proximity band without an invisible overlay on selectable text.
document.addEventListener("pointermove", event => {
  if (event.pointerType !== "mouse" || event.buttons || event.clientY < innerHeight - 90) return;
  const nav = $(".dock-pinned:not(.open)");
  if (!nav || event.target.closest(".drawer, #overlay, .sel-bar, .rplayer")) return;
  const rect = nav.getBoundingClientRect();
  if (Math.abs(event.clientX - rect.left - rect.width / 2) <= 60 &&
      Math.abs(event.clientY - rect.top - rect.height / 2) <= 26) {
    setWorkDock(nav, true);
    delayWorkDockClose(nav);
  }
}, { passive: true });

document.addEventListener("pointerdown", event => {
  const dock = $(".work-dock.open");
  if (dock && !dock.contains(event.target)) delayWorkDockClose(dock);
});

// Round membership lives only in this tab and never writes reading progress.
function newRound(rows) {
  return { remaining: new Set(rows.map(row => row.id)), seen: 0 };
}
function drawRound(round) {
  const ids = [...round.remaining];
  return ids[Math.floor(Math.random() * ids.length)];
}
function visitRound(round, id) {
  if (!round.remaining.delete(id)) return;
  round.id = id;
  round.seen++;
}
function roundStatus(round) {
  return round.remaining.size ? "沉浸 · " + round.seen + " / " + (round.seen + round.remaining.size)
    : round.seen === 1 ? "仅此一条 · 本轮已看完" : "本轮已看完";
}

let workRound = null;
let roundOpening = null;
async function loadRoundWork(round, current) {
  while (current() && round.remaining.size) {
    const id = drawRound(round);
    try {
      const work = await loadDetail(id);
      if (!current()) return;
      // Coverage alone cannot declare completion. Short posts also require dwell time.
      if (round.from === "favorites" ? work.favorite : !work.reading.read_at && !work.reading.ignored) return id;
    } catch (error) {
      if (!current()) return;
      if (error.status !== 404) throw error;
    }
    round.remaining.delete(id);
  }
}

function openWorkRound(from) {
  const origin = location.hash;
  const query = from === "favorites" ? favoriteState.works.query : activeFeedQuery();
  const token = roundOpening = {};
  const current = () => roundOpening === token && location.hash === origin;
  return run(async () => {
    try {
      const rows = [];
      const params = new URLSearchParams({ view: from === "favorites" ? "assets" : "today", q: query });
      if (from !== "favorites") params.set("source", "manual");
      while (current()) {
        params.set("offset", rows.length);
        const page = await request("/contents?" + params);
        if (!current()) return;
        rows.push(...page);
        if (page.length < 100) break;
      }
      const round = { ...newRound(rows), from };
      const id = await loadRoundWork(round, current);
      if (!current()) return;
      if (!id) return toast(from === "favorites" ? "没有符合条件的收藏作品" : "没有符合条件的待阅作品");
      round.href = researchHref(id, from);
      workRound = round;
      roundOpening = null;
      location.hash = round.href;
    } finally {
      if (current()) roundOpening = null;
    }
  });
}

// The displayed item was removed. Never leave a stale, actionable reader on failure.
function leaveRemovedWork(id) {
  if (route.name !== "research" || route.arg !== id || !workRound) return;
  workRound.removed = id;
  if (!stepResearch(1)) backFromResearch();
}

function updateResearchQueue() {
  if (workRound) {
    const status = $("#round-status");
    if (status) status.textContent = roundStatus(workRound);
    if (!workRound.remaining.size && !workRound.announced) {
      workRound.announced = true;
      toast(roundStatus(workRound));
    }
  }
  const nav = $(".work-dock");
  if (!nav) return;
  if (nav.classList.contains("dock-pinned") && !nav.dataset.initialized) {
    nav.dataset.initialized = "true";
    new MutationObserver(records => {
      if (records.some(({ target }) => target.hasAttribute("aria-haspopup") && target.getAttribute("aria-expanded") === "false")) delayWorkDockClose(nav);
    }).observe(nav, { subtree: true, attributes: true, attributeFilter: ["aria-expanded"] });
    delayWorkDockClose(nav, 2000);
  }
  const prev = nav.querySelector(".dock-prev"), next = nav.querySelector(".dock-next");
  prev.disabled = workRound ? !workRound.remaining.size : !adjacentWork(-1);
  next.disabled = workRound ? prev.disabled : !adjacentWork(1);
  nav.hidden = !nav.classList.contains("dock-pinned") && prev.disabled && next.disabled;
  const remove = nav.querySelector(".dock-delete");
  if (remove && !remove.dataset.confirmObserved) {
    remove.dataset.confirmObserved = "true";
    const nextButton = nav.querySelector(".dock-next");
    new MutationObserver(() => {
      if (!nav.isConnected) return;
      const armed = !!nav.querySelector(".dock-delete.confirm-armed");
      nextButton.tabIndex = armed ? -1 : 0;
      if (armed) nextButton.setAttribute("aria-hidden", "true");
      else nextButton.removeAttribute("aria-hidden");
      if (!armed) delayWorkDockClose(nav);
    }).observe(remove, { attributes: true, attributeFilter: ["class", "aria-expanded"] });
  }
}
function researchFeed() {
  const from = researchFrom();
  if (from === "overview") return D.recent;
  if (from === "creators") return subscriptionState(subscriptionFilter).rows;
  if (from === "favorites") return favoriteWorks();
  return from === "history" ? D.history : feedList();
}

function hasResearchQueue() {
  return ["overview", "today", "history", "favorites", "creators"].includes(researchFrom());
}

function adjacentWork(direction) {
  if (!hasResearchQueue()) return null;
  const entries = new Set(researchFeed().map((f) => f.id));
  const current = researchQueue.indexOf(route.arg);
  if (current < 0) return null;
  for (let index = current + direction; index >= 0 && index < researchQueue.length; index += direction) {
    if (entries.has(researchQueue[index])) return researchQueue[index];
  }
  return null;
}

let readerTurn = null;
function stepResearch(direction) {
  if (readerTurn) return true;
  const round = workRound;
  const target = round ? round.remaining.size : adjacentWork(direction);
  if (!target || researchExitPending) return false;
  const turn = { direction, origin: location.hash };
  const current = () => readerTurn === turn && location.hash === turn.origin && !researchExitPending;
  readerTurn = turn;
  run(async () => {
    try {
      const id = round ? await loadRoundWork(round, current) : target;
      if (!current()) return;
      if (!id) return updateResearchQueue();
      turn.id = id;
      turn.href = researchHref(id, researchFrom());
      if (!round && !D.details[id]) await loadDetail(id);
      if (!current()) return;
      const reader = $("#reader");
      if (reader && !reduced && !document.hidden) {
        pageMotion?.cancel();
        pageMotion = reader.animate([
          { opacity: 1, transform: "none" },
          { opacity: .08, transform: `translateX(${-direction * 22}px)` },
        ], { duration: 125, easing: "ease-in", fill: "forwards" });
        await pageMotion.finished.catch(() => {});
      }
      if (!current()) return;
      if (round) round.href = turn.href;
      location.replace(turn.href);
    } finally {
      if (readerTurn === turn && location.hash !== turn.href) {
        readerTurn = null;
        if (round && round.removed === route.arg && location.hash === turn.origin) backFromResearch();
      }
    }
  });
  return true;
}

async function changeDisposition(id, action) {
  await run(async () => {
    const result = await request("/contents/" + id, "PATCH",
      action === "restore" ? { restore: true } : { ignored: action === "ignore" });
    const f = D.details[id];
    if (f) f.reading = result.reading;
    if (action === "restore" || (action === "ignore" && feedState.historyView === "read")) {
      D.history = D.history.filter((entry) => entry.id !== id);
    }
    const current = route.name === "research" && route.arg === id;
    if (current) {
      if (action === "restore") startReading(f);
      updateReadStatus(f);
    }
    await refreshReadingQueue();
    if (action === "ignore") {
      if (current && route.name === "research" && route.arg === id && !result.reading.read_at && !stepResearch(1)) backFromResearch();
      toast("已忽略", { label: "撤销", run: () => changeDisposition(id, "undo") });
    } else toast(action === "restore" ? "已恢复待阅" : "已撤销忽略");
  });
}
