// 路由与全局快捷键
const ROUTES = {
  overview: () => pageOverview(),
  today: () => pageToday(),
  creators: () => pageSubscriptions(),
  ideas: () => pageIdeas(),
  favorites: (tab) => pageFavorites(tab),
  research: (id) => pageResearch(id),
  data: () => pageData(),
  agent: () => pageAgent(),
  settings: () => pageSettings(),
};
const ALIAS = { lib: "today", opinions: "ideas" }; // 旧链接兼容
let route = { name: "", arg: "" };
let returnPosition = null;
const defaultRestoration = history.scrollRestoration;

// Capture the actual link, including a linked article inside a different post.
let workTrigger;
document.addEventListener("click", event => {
  workTrigger = event.target.closest('[data-feed-id] a[href^="#/research/"]');
}, true);

function restoreWorkPosition(final = true) {
  const position = returnPosition;
  if (position?.name !== route.name || position.arg !== route.arg) return;
  const card = $(position.selector, $("#view"));
  if (!final && position.player && card?.querySelector(".post-preview")) {
    activePostPlayer = position.player;
    card.querySelector(".post-preview").replaceWith(activePostPlayer);
  }
  if (!final || scrollY === position.restoredY) {
    if (card) scrollBy(0, card.getBoundingClientRect().top - position.top);
    else scrollTo(0, position.y);
    position.restoredY = scrollY;
    positionSubscriptionViewport();
  }
  if (document.activeElement === document.body || !final) {
    const link = card?.querySelector(position.link) || card?.querySelector('a[href^="#/research/"]');
    link?.focus({preventScroll:true});
  }
  if (final) returnPosition = null;
}

// The desktop opens / without a hash. Compare the same route that render uses.
function routeParts(hash) {
  const [name, arg] = hash.split("?")[0].replace(/^#\//, "").split("/");
  return [ALIAS[name] || name || "overview", arg];
}

function render(load = true, retainedDock = null) {
  const [name, arg] = routeParts(location.hash);
  const n = ROUTES[name] ? name : "overview";
  const changed = n !== route.name || arg !== route.arg;
  if (changed || n !== "overview") return renderRoute(n, arg, changed, load, retainedDock);

  // WebKit clamps scrollY when the empty overview shell is measured before
  // its grid, review and notes mount. Keep the live height for this redraw
  // only, so even a scroll during the return animation survives refresh.
  const view = $("#view");
  const previous = view.style.minHeight;
  view.style.minHeight = view.offsetHeight + "px";
  try {
    renderRoute(n, arg, changed, load, retainedDock);
  } finally {
    view.style.minHeight = previous;
  }
}

function renderRoute(n, arg, changed, load, retainedDock) {
  if (changed) {
    if (route.name === "today") {
      ++feedRequest;
      ++libraryRevision;
      feedChangingView = false;
      if (feedPhase !== "ready") feedPhase = "idle";
    }
    if (route.name === "overview") {
      overviewLoad?.cancel();
      overviewLoad = null;
      unmountOverview();
    }
    if (route.name === "favorites" && route.arg === "ideas") favoriteState.ideas.reader = null;
    // Set this on the list entry *before* leaving it. Chrome otherwise
    // scrolls the still-live player into floating mode before hashchange.
    history.scrollRestoration = ["creators", "today", "favorites", "research"].includes(n)
      ? "manual" : defaultRestoration;
    postsObserver.disconnect();
    researchRequest?.abort();
    researchLoadError = null;
  }
  const drawer = n === "research" && !changed ? $("#drawer.on") : null;
  const returning = returnPosition?.name === n && returnPosition.arg === arg;
  if (changed && !returning && (n === "ideas" || (n === "favorites" && arg === "ideas"))) {
    (n === "ideas" ? ideaLibrary : favoriteState.ideas).motionHistory = null;
  }
  route = { name: n, arg };
  renderRail(n);
  ambient(null); $("#ambient").classList.remove("top-only");
  const player = !changed && activePostPlayer?.isConnected ? activePostPlayer : null;
  const wasPlaying = player?.querySelector("video")?.paused === false;
  const libraryPanel = !changed && n === "today" && feedState.mode === "posts" && $(".library-posts .subscription-panel");
  if (n === "overview" && !changed) unmountOverview();
  const markup = ROUTES[n](arg);
  videoDescriptionResize.disconnect();
  if (retainedDock?.isConnected && retainedDock.classList.contains("dock-pinned") && n === "research") {
    const template = document.createElement("template");
    template.innerHTML = markup;
    const nextDock = template.content.querySelector(".dock-pinned");
    if (nextDock) {
      const main = retainedDock.parentElement;
      [...main.children].filter(child => child !== retainedDock).forEach(child => child.remove());
      retainedDock.before(...[...nextDock.parentElement.children].filter(child => child !== nextDock));
      const bookmark = ".dock-bookmark";
      retainedDock.querySelector(bookmark).setAttribute("onclick", nextDock.querySelector(bookmark).getAttribute("onclick"));
      // Posts keep Ignore/Restore in the slot used for Delete on articles and videos.
      const action = ".dock-delete, #research-disposition";
      retainedDock.querySelector(action).replaceWith(nextDock.querySelector(action));
      $("#research").className = template.content.querySelector("#research").className;
      $(".research-side").replaceWith(template.content.querySelector(".research-side"));
    } else $("#view").replaceChildren(template.content);
  } else $("#view").innerHTML = markup;
  if (libraryPanel) $(".library-posts .subscription-panel").replaceWith(libraryPanel);
  const slot = player && document.querySelector(`[data-player-id="${CSS.escape(player.dataset.playerId)}"]`);
  if (slot) {
    slot.replaceWith(player);
    if (wasPlaying) player.querySelector("video")?.play().catch(() => {});
  } else activePostPlayer = null;
  if (drawer) $("#drawer")?.replaceWith(drawer);
  if (changed && !returning) scrollTo(0, 0);
  AFTER[n]?.(arg);
  if (expandedPosts.size && $("#view .text-post .post-fold")) requestAnimationFrame(updatePostFolds);
  if (changed || n === "ideas") mountIdeaEdges();
  requestAnimationFrame(() => markClippedIdeas());
  if (focusDestination) {
    focusDestination = false;
    const view = $("#view");
    view.tabIndex = -1;
    view.focus({ preventScroll: true });
  }
  if (n !== "research" && irisOrigin?.hash === location.hash) { irisOrigin = null; showIris(); }
  if (load && changed) run(refreshPage).then(focusAfterArticleDelete);
}
const AFTER = {
  ideas: mountLibraryNote,
  today: renderTodayBar,
  creators: mountSubscriptions,
  overview: () => mountOverview(),
  favorites: tab => { if (tab === "ideas") ideasMounted(favoriteState.ideas); },
  research: (id) => researchMounted(id),
  data: () => { countUp(); drawLines(); },
  settings: () => {
    refreshVideoCache();
    paintComponentSettings();
    scrollToSettingsSection();
  },
};

function scrollToSettingsSection() {
  const section = new URLSearchParams(location.hash.split("?")[1]).get("section");
  const target = { video: "#video-settings", accounts: "#account-connections", xapi: "#x-account", asr: "#local-transcription", components: "#local-transcription", models: "#model-settings" }[section];
  if (!target) return;
  const sectionElement = $(target);
  if (!sectionElement) return;
  requestAnimationFrame(() => {
    if (!sectionElement.isConnected) return;
    const margin = parseFloat(getComputedStyle(sectionElement).scrollMarginTop) || 0;
    sectionElement.style.scrollMarginTop = `${Math.max(margin, $("#topbar").offsetHeight + 16)}px`;
    sectionElement.scrollIntoView({ block: "start", behavior: "instant" });
  });
}

// 曲线依次描绘
function drawLines() {
  $$("path.draw").forEach((p, i) => p.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }],
    { duration: reduced ? 1 : 1000, delay: reduced ? 0 : i * 70, easing: "cubic-bezier(.4,0,.2,1)", fill: "backwards" }));
}

document.addEventListener("keydown", (e) => {
  const typing = e.target.matches("input, textarea, select, [contenteditable]");
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSearch(); return; }
  if (e.key === "Escape") {
    if (roundOpening) roundOpening = null;
    else if ($("#overlay.on")) closeOverlay();
    else if ($(".feed-layout[open]")) closeFeedLayout(true);
    else if ($(".drawer.on")) closeDrawer();
    else if ($(".dock-pinned.open")) {
      const dock = $(".dock-pinned.open");
      dock.querySelector(".dock-grip")?.focus({ preventScroll: true });
      setWorkDock(dock, false);
      e.preventDefault();
    }
    else if (route.name === "research") backFromResearch();
    else if ($("#view .idea-reader")) closeIdeaReader();
    return;
  }
  if (typing || $("#overlay.on")) return;
  if (route.name === "research" && e.key.toLowerCase() === "n" && !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey) {
    e.preventDefault();
    openDrawer();
    return;
  }
  if (e.target.closest(".drawer, #iris-launch")) return;
  if (route.name === "today") feedKeys(e);
  if ($("#view .idea-reader") && (e.key === "ArrowLeft" || e.key === "ArrowRight") && !e.target.closest("a, summary")) {
    if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
    e.preventDefault();
    stepIdeaReader(e.key === "ArrowRight" ? 1 : -1);
  }
  if (route.name === "research") researchKeys(e);
});
// 在任意页面粘贴链接即投递
document.addEventListener("paste", (e) => {
  if (e.target.matches("input, textarea")) return;
  const t = e.clipboardData.getData("text");
  const url = t.match(/https?:\/\/[^\s，。；、）\]<>]+/)?.[0];
  if (url) { e.preventDefault(); openIntake(url); }
});

let pageMotion;
let deletedArticleFocus = null;
function focusAfterArticleDelete() {
  if (!deletedArticleFocus) return;
  const target = deletedArticleFocus === "heading" ? $("#view h1") : $(`[data-feed-id="${CSS.escape(deletedArticleFocus)}"]`);
  if (target) { target.tabIndex = -1; target.focus({ preventScroll: true }); }
  deletedArticleFocus = null;
}
function fadeInPage() {
  if (reduced) return;
  pageMotion?.cancel();
  pageMotion = $("#view").animate([{ opacity: .38 }, { opacity: 1 }],
    { duration: 220, easing: "cubic-bezier(.22,.72,.24,1)" });
}
// History traversal can restore the list scroll between popstate and hashchange.
let departingY;
window.addEventListener("popstate", () => { departingY = scrollY; });
function navigate(event) {
  const [next, id] = routeParts(location.hash);
  const turn = readerTurn?.href === location.hash && route.name === "research" ? readerTurn : null;
  readerTurn = null;
  roundOpening = null;
  if (workRound?.href === location.hash) visitRound(workRound, id);
  else workRound = null;
  const dock = turn && $(".work-dock");
  const focused = dock?.contains(document.activeElement) ? document.activeElement : null;
  const opening = next === "research" && route.name !== "research";
  const returning = route.name === "research" && next === returnPosition?.name && id === returnPosition.arg;
  const href = opening ? location.hash : new URL(event.oldURL).hash;
  const originY = departingY ?? scrollY;
  if (opening || returning) scrollTo({top: originY, behavior: "instant"});
  departingY = null;
  const progress = interruptReaderMotion(href, opening);
  researchExitPending = false;
  let playback;
  if (returning) {
    const video = $("#actualVideo");
    if (returnPosition.player && video?.readyState >= 2 && route.arg === returnPosition.id) {
      returnPosition.player.querySelector("video").currentTime = video.currentTime;
    }
  }
  if (opening) {
    researchOrigin = route.name;
    if (route.name === "overview" && researchFrom() === "overview") {
      const savedIds = D.recent.map(entry => entry.id);
      researchQueue = savedIds.includes(id) ? savedIds : [id, ...savedIds];
    }
    const params = new URLSearchParams(location.hash.split("?")[1]);
    const idea = params.get("idea");
    // A menu launch has no originating card, even if the draw happens to be visible.
    const owner = workRound ? "__round_menu__" : params.get("owner") || id;
    const selector = idea ? `[data-idea-id="${CSS.escape(idea)}"]` : `[data-feed-id="${CSS.escape(owner)}"]`;
    const card = $(selector, $("#view"));
    const article = card?.querySelector(".timeline-article")?.hash === href;
    const trigger = card?.contains(workTrigger) && workTrigger?.hash === href ? workTrigger : null;
    const link = [".post-detail", ".lmedia", ".mcard-link"].find(key => trigger?.matches(key)) ||
      (article ? ".timeline-article" : card?.matches(".lrow") ? "h3 a" : ".post-link");
    const player = card?.querySelector(".post-preview video.ready")?.parentElement;
    const video = player?.querySelector("video");
    if (video) playback = { id, time: video.currentTime, playing: !video.paused };
    returnPosition = { ...route, id, href, selector, article, link, player, y: scrollY,
      top: card?.getBoundingClientRect().top ?? 0 };
    retainColumn(true, href, progress);
  } else if (route.name === "research" && next !== "research") {
    researchOrigin = null;
    if (!returning) returnPosition = null;
  }
  workTrigger = null;
  if (id !== route.arg || next !== route.name) {
    R.timeline = false;
    R.seek = playback || null;
    R.floatDismissed = false;
    R.draggingFloat = false;
    stopReading();
    document.documentElement.style.removeProperty("--iris-float-bottom");
    closeDrawer(false);
    drawerState.id = null;
    pending = { fid: null, quote: null, t: null };
    $("#selBar").hidden = true;
    gi = 0;
  }
  pageMotion?.cancel();
  if (returning && $("#reader")) retainColumn(false, href, progress, originY);
  render(!returning, dock);
  if (returning) {
    restoreWorkPosition(false);
    startReaderMotion();
    const position = returnPosition;
    run(async () => {
      await readerMotion?.done;
      if (returnPosition !== position || route.name !== next || route.arg !== id) return;
      await refreshPage();
      focusAfterArticleDelete();
    });
    return;
  }
  if (opening) return;
  if (turn) {
    if (dock?.isConnected && focused?.disabled) {
      (dock.querySelector("#work-directions button:enabled") || dock.querySelector(".dock-grip")).focus({ preventScroll: true });
    }
    if (dock && $(".work-dock") && !dock.classList.contains("dock-pinned") && !$(".work-dock").classList.contains("dock-pinned")) {
      $(".work-dock").replaceWith(dock);
      updateResearchQueue();
      if (focused) {
        setWorkDock(dock, true);
        (focused.disabled ? dock.querySelector("#work-directions button:enabled") || dock.querySelector(".dock-grip") : focused).focus({ preventScroll: true });
      }
    }
    if (!reduced && !document.hidden) pageMotion = $("#reader")?.animate([
      { opacity: .12, transform: `translateX(${turn.direction * 30}px)` },
      { opacity: 1, transform: "none" },
    ], { duration: 245, easing: "cubic-bezier(.2,.72,.25,1)" });
    return;
  }
  fadeInPage();
}
window.addEventListener("hashchange", navigate);
let routinePresence;
function connectRoutinePanel() {
  if (!routinePresence) routinePresence = new EventSource("/api/v1/iris/routines/presence");
}
window.addEventListener("pagehide", () => {
  routinePresence?.close();
  routinePresence = null;
  if (route.name === "today") ++libraryRevision;
  if (route.name === "overview" || route.name === "today") {
    const panel = $("#view");
    panel.style.visibility = "hidden";
    panel.inert = true;
    overviewLoad?.cancel();
  }
});
window.addEventListener("pageshow", event => {
  if (!event.persisted) return;
  if (route.name === "overview" || route.name === "today") location.reload();
  else run(startPanel);
});
let panelAuthenticated = false;
async function startPanel() {
  const session = await request("/session");
  if (panelAuthenticated && (!session.authenticated || desktopProfile !== (session.profile || ""))) {
    ++libraryRevision;
    $("#view").replaceChildren();
    location.reload();
    return;
  }
  panelAuthenticated = session.authenticated;
  desktopProfile = session.profile || "";
  if (session.authenticated) {
    applyColors(); render(); connectRoutinePanel(); startTaskMonitor(); await startIris();
    return;
  }
  renderTop('<div class="crumb"><b>灵感库</b></div>');
  openOverlay(`<form class="intake" onsubmit="event.preventDefault(); signIn(this)">
    <h3 class="serif">${session.configured ? "打开灵感库" : "设置本机口令"}</h3>
    <label class="input big"><input name="password" aria-label="本机口令" type="password" minlength="8" required placeholder="至少 8 个字符"></label>
    <div class="ik-foot"><button class="btn primary">${session.configured ? "打开工作台" : "设置并进入"}</button></div>
  </form>`, "intake-sheet");
  $("#overlay .scrim").removeAttribute("onclick");
  $(".sheet input")?.focus();
}
async function signIn(form) {
  await run(async () => {
    await request("/session", "POST", { password: new FormData(form).get("password") });
    closeOverlay(); await startPanel();
  });
}
run(startPanel);
setInterval(() => {
  if (route.name === "creators" && Light.cloudMode && !readerMotion && !$("#overlay.on,dialog[open],.subscription-panel details[open]") &&
      document.activeElement === document.body && !getSelection()?.toString() && !activePostPlayer?.isConnected) {
    const key = subscriptionFilter;
    const signature = () => JSON.stringify([Light.creators(), subscriptionState(key).rows]);
    const before = signature();
    run(async () => {
      await changeRouteData();
      if (route.name === "creators" && key === subscriptionFilter && !readerMotion &&
          document.activeElement === document.body && !activePostPlayer?.isConnected && before !== signature()) render(false);
    });
  }
  if (route.name === "agent" && !$("#overlay.on")) run(() => refreshPage(false));
  if (route.name === "overview" && !$("#view").inert && !$("#overlay.on, .preview-details[open]")) run(() => refreshPage(false));
  if (route.name === "today" && feedPhase === "ready" && !feedChangingView && !$("#overlay.on") && !document.activeElement?.matches("input, textarea") &&
      !getSelection()?.toString()) run(() => refreshPage(false));
  if (route.name === "research" && !$("#overlay.on") && !getSelection()?.toString()) run(refreshResearchDocument);
}, 5000);
