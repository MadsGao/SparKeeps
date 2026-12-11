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

function restoreWorkPosition() {
  if (returnPosition?.name !== route.name || returnPosition.arg !== route.arg) return;
  if (returnPosition.article) { scrollTo(0, returnPosition.y); returnPosition = null; return; }
  const node = returnPosition.selector && $(returnPosition.selector);
  if (node) scrollBy(0, node.getBoundingClientRect().top - returnPosition.top);
  else scrollTo(0, returnPosition.y);
  returnPosition = null;
}

function render(load = true, retainedDock = null) {
  let [name, arg] = location.hash.split("?")[0].replace(/^#\//, "").split("/");
  name = ALIAS[name] || name;
  const n = ROUTES[name] ? name : "overview";
  const changed = n !== route.name || arg !== route.arg;
  if (changed) postsObserver.disconnect();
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
  const markup = ROUTES[n](arg);
  if (retainedDock?.isConnected && retainedDock.classList.contains("dock-pinned") && n === "research") {
    const template = document.createElement("template");
    template.innerHTML = markup;
    const nextDock = template.content.querySelector(".dock-pinned");
    if (nextDock) {
      const main = retainedDock.parentElement;
      [...main.children].filter(child => child !== retainedDock).forEach(child => child.remove());
      retainedDock.before(...[...nextDock.parentElement.children].filter(child => child !== nextDock));
      for (const action of [".dock-bookmark", ".dock-delete"]) {
        retainedDock.querySelector(action).setAttribute("onclick", nextDock.querySelector(action).getAttribute("onclick"));
      }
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
  if (changed) scrollTo(0, 0);
  AFTER[n]?.(arg);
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
  overview: () => { countUp(); drawLines(); },
  favorites: tab => { if (tab === "ideas") ideasMounted(favoriteState.ideas); },
  research: (id) => researchMounted(id),
  data: () => { countUp(); drawLines(); },
  settings: () => {
    const section = new URLSearchParams(location.hash.split("?")[1]).get("section");
    const target = { accounts: "#account-connections", xapi: "#x-account", asr: "#local-transcription", models: "#model-settings", subscriptions: "#subscription-settings" }[section];
    if (target) $(target)?.scrollIntoView({ block: "start" });
  },
};

// 曲线依次描绘
function drawLines() {
  $$("path.draw").forEach((p, i) => p.animate([{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }],
    { duration: reduced ? 1 : 1000, delay: reduced ? 0 : i * 70, easing: "cubic-bezier(.4,0,.2,1)", fill: "backwards" }));
}

document.addEventListener("keydown", (e) => {
  const typing = e.target.matches("input, textarea, select, [contenteditable]");
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSearch(); return; }
  if (e.key === "Escape") {
    if ($("#overlay.on")) closeOverlay();
    else if ($(".feed-layout[open]")) closeFeedLayout(true);
    else if ($(".drawer.on")) closeDrawer();
    else if ($(".dock-pinned.open")) {
      const dock = $(".dock-pinned.open");
      dock.querySelector(".dock-grip")?.focus({ preventScroll: true });
      setWorkDock(dock, false);
      e.preventDefault();
    }
    else if (route.name === "research") backFromResearch();
    else if ($(".idea-reader")) closeIdeaReader();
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
  if ($(".idea-reader") && (e.key === "ArrowLeft" || e.key === "ArrowRight") && !e.target.closest("a, summary")) {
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

// 只过渡作品本身。浮层脱离文档流，阅读区始终按最终尺寸排版。
let workFlight;
function endWorkFlight() {
  if (!workFlight) return;
  clearTimeout(workFlight.timer);
  $("#view").classList.remove("awaiting-cover");
  workFlight.mask?.remove();
  workFlight.paperMotion?.cancel();
  workFlight.paper?.classList.remove("unfolding-paper");
  workFlight.returnPaper?.remove();
  workFlight.layer.remove();
  workFlight.reveal?.cancel();
  workFlight = null;
}

function visibleWorkAnchor(node) {
  const rect = node?.getBoundingClientRect();
  return rect?.width && rect.bottom > 64 && rect.top < innerHeight;
}

function workAnchor(root, kind, detail, textOnly = false) {
  if (!root) return null;
  if (root.matches(".stream-post")) {
    const media = root.querySelector(".post-preview");
    if (!textOnly && visibleWorkAnchor(media)) return media;
    return [...root.querySelectorAll(".post-link h3, .post-link p")].find(visibleWorkAnchor);
  }
  if (detail && textOnly) return [...root.querySelectorAll(".r-head h1, .prose p, .transcript p, h1")].find(visibleWorkAnchor);
  const selector = detail
    ? { video: ".vslot", image: ".gal-main img", article: ".x-cover" }[kind]
    : ["video", "image", "article"].includes(kind) && ".media:not(.media-empty)";
  return (selector && root.querySelector(selector)) ||
    root.querySelector(detail ? ".r-head h1, .x-post .prose p" : "h3, .m-quote");
}

function captureWork(node, work) {
  if (reduced || !node || !work) return;
  const box = node.getBoundingClientRect();
  if (!box.width || !box.height || box.bottom < 64 || box.top >= innerHeight) return;
  const layer = document.createElement("div");
  const style = getComputedStyle(node);
  const isText = node.matches("h1,h3,p");
  Object.assign(layer.style, {
    position: "fixed", pointerEvents: "none", zIndex: 19, overflow: "hidden",
    left: box.x + "px", top: box.y + "px", width: box.width + "px", height: box.height + "px",
    borderRadius: isText ? "0" : "8px",
  });
  let image;
  if (isText) {
    layer.textContent = node.textContent;
    Object.assign(layer.style, { font: style.font, color: style.color, lineHeight: style.lineHeight });
  } else {
    const video = node.querySelector("video");
    image = node.querySelector("img")?.currentSrc || work.cover || work.preview_image || work.images?.[0];
    if (video?.readyState >= 2 && video.videoWidth) {
      const frame = document.createElement("canvas");
      frame.width = Math.min(1000, video.videoWidth);
      frame.height = Math.round(frame.width * video.videoHeight / video.videoWidth);
      try {
        frame.getContext("2d").drawImage(video, 0, 0, frame.width, frame.height);
        image = frame.toDataURL("image/jpeg");
      } catch {
        // 跨域视频无法读取帧时沿用作品封面。
      }
    }
    layer.style.backgroundImage = image?.startsWith("data:image/jpeg;") ? `url("${image}")` : coverStyle(image);
    if (layer.style.backgroundImage === "none") return;
    layer.style.backgroundSize = "cover";
    layer.style.backgroundPosition = "center";
  }
  layer.setAttribute("aria-hidden", "true");
  document.body.append(layer);
  const openingCover = !isText && !!node.closest("[data-feed-id]");
  const bitmap = isText ? null : new Image();
  if (bitmap) {
    bitmap.src = image;
    if (openingCover) $("#view").classList.add("awaiting-cover");
  }
  workFlight = { layer, box, isText, openingCover, bitmap, contain: node.matches(".post-preview") || !!node.querySelector(".rplayer video"), cardBox: node.closest("[data-feed-id]")?.getBoundingClientRect(), timer: setTimeout(endWorkFlight, 650) };
}

const manuscriptSelector = "#reader .manuscript, #reader .video-paper:not(.x-article)";

// 返回时列表会替换阅读页，把正在收起的纸面保留到封面归位。
function retainReturnPaper(flight) {
  const paper = $(manuscriptSelector);
  if (!paper) return;
  const rect = paper.getBoundingClientRect();
  const holder = document.createElement("div");
  Object.assign(holder.style, {
    position: "fixed", top: rect.top + "px", left: rect.left + "px",
    width: rect.width + "px", pointerEvents: "none", zIndex: 18,
  });
  holder.inert = true;
  holder.setAttribute("aria-hidden", "true");
  document.body.append(holder);
  holder.append(paper);
  paper.style.margin = "0";
  flight.returnPaper = holder;
  flight.paper = paper;
}

function unfoldWithCover(flight, thumbnail, timing) {
  const paper = flight.paper || $(manuscriptSelector);
  if (!paper) return;
  const rect = paper.getBoundingClientRect();
  const inset = Math.max(0, (rect.width - thumbnail.width) / 2);
  const x = thumbnail.left + thumbnail.width / 2 - rect.left - rect.width / 2;
  const y = thumbnail.bottom - rect.top;
  // 裁切推进一个视口即可。文字按最终字号排版，避免长文高度决定动画速度。
  const visible = Math.min(rect.height, Math.max(innerHeight, innerHeight - rect.top));
  const folded = {
    transform: `translate(${x}px,${y}px)`,
    clipPath: `inset(0 ${inset}px 100% round 5px)`,
  };
  const spread = {
    transform: "translate(0,0)",
    clipPath: `inset(0 0 max(0px, calc(100% - ${visible}px)) round 5px)`,
  };
  flight.paper = paper;
  paper.classList.add("unfolding-paper");
  flight.paperMotion = paper.animate(flight.openingCover ? [folded, spread] : [spread, folded], timing);
}

function landWork(node) {
  const flight = workFlight;
  if (!flight || flight.started || !node) return;
  const dest = node.getBoundingClientRect();
  if (!dest.width || dest.height < 2) return;
  if (dest.top >= innerHeight || dest.bottom <= 0) return endWorkFlight();
  clearTimeout(flight.timer);
  flight.started = true;
  const dx = dest.x - flight.box.x, dy = dest.y - flight.box.y;
  const end = { transform: `translate(${dx}px,${dy}px)` };
  if (!flight.isText) Object.assign(end, { width: dest.width + "px", height: dest.height + "px" });
  if (!flight.isText) {
    const start = { transform: "translate(0,0)", width: flight.box.width + "px", height: flight.box.height + "px" };
    const image = flight.bitmap;
    if (image.naturalWidth && image.naturalHeight) {
      const size = (rect, fit) => {
        const ratio = fit(rect.width / image.naturalWidth, rect.height / image.naturalHeight);
        return `${image.naturalWidth * ratio}px ${image.naturalHeight * ratio}px`;
      };
      start.backgroundSize = size(flight.box, flight.contain ? Math.min : Math.max);
      const video = node.querySelector("video");
      end.backgroundSize = size(dest, video && getComputedStyle(video).objectFit === "contain" ? Math.min : Math.max);
    }
    flight.layer.style.backgroundRepeat = "no-repeat";
    flight.layer.style.backgroundColor = node.matches(".vslot") ? "#000" : "var(--surface-1)";
    end.borderRadius = getComputedStyle(node.querySelector(".rplayer") || node).borderRadius;
    if (!flight.openingCover) {
      const card = node.closest("[data-feed-id]");
      if (card) {
        flight.mask = document.createElement("style");
        flight.mask.textContent = `[data-feed-id="${CSS.escape(card.dataset.feedId)}"] :is(.media,.post-preview) { visibility: hidden; }`;
        document.head.append(flight.mask);
      }
    }
    const timing = { duration: !flight.openingCover && node.closest(".stream-post") ? 300 : 440, easing: "cubic-bezier(.35,.08,.2,1)", fill: "both" };
    const move = flight.layer.animate([start, end], timing);
    unfoldWithCover(flight, flight.openingCover ? flight.box : dest, timing);
    move.onfinish = () => {
      if (workFlight !== flight) return;
      endWorkFlight();
      if (!flight.openingCover || reduced) return;
      for (const control of document.querySelectorAll("#reader .rp-play, #reader .gal-arrow")) {
        control.animate([{opacity: 0}, {opacity: 1}], {duration: 160});
      }
    };
    return;
  }
  const opening = !!flight.cardBox;
  const timing = { duration: opening ? 460 : 290, easing: "cubic-bezier(.33,0,.2,1)" };
  flight.reveal = node.animate([{ opacity: 0 }, { opacity: 0, offset: .4 }, { opacity: 1 }], timing);
  const move = flight.layer.animate([
    { opacity: 1, transform: "translate(0,0)" },
    ...(opening ? [{ opacity: 1, transform: "translate(0,0)", offset: .16 }] : []),
    { ...end, opacity: 0 },
  ], timing);
  move.onfinish = () => { if (workFlight === flight) endWorkFlight(); };
}

// 导航立即提交。仅在目标内容就位后淡入，不对整页尺寸做插值。
let pageMotion;
let researchUnderlay = null;
let researchEnterId = null;
let deletedArticleFocus = null;
function focusAfterArticleDelete() {
  if (!deletedArticleFocus) return;
  const target = deletedArticleFocus === "heading" ? $("#view h1") : $(`[data-feed-id="${CSS.escape(deletedArticleFocus)}"]`);
  if (target) { target.tabIndex = -1; target.focus({ preventScroll: true }); }
  deletedArticleFocus = null;
}
function retainResearchUnderlay() {
  researchUnderlay?.remove();
  const view = $("#view");
  if (!view) return;
  const clone = view.cloneNode(true);
  clone.id = "research-underlay";
  clone.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
  clone.inert = true;
  clone.setAttribute("aria-hidden", "true");
  clone.style.setProperty("--underlay-scroll", `${scrollY}px`);
  view.parentElement.insertBefore(clone, view);
  researchUnderlay = clone;
}
motionPreference.addEventListener("change", () => {
  if (reduced) { pageMotion?.cancel(); endWorkFlight(); }
});
function fadeInPage() {
  if (reduced) return;
  if (route.name === "research" && (researchEnterId || researchUnderlay)) return;
  const view = $("#view");
  const flight = workFlight;
  if (flight && !flight.isText) return;
  pageMotion?.cancel();
  const reading = route.name === "research";
  const frames = reading
    ? [{ opacity: .78 }, { opacity: 1 }]
    : [{ opacity: .38, transform: "translateY(5px)" }, { opacity: 1, transform: "none" }];
  pageMotion = $("#view").animate(frames, {
    duration: reading ? 140 : 240,
    easing: "cubic-bezier(.22,.72,.24,1)",
  });
}
function navigate() {
  const [next, id] = location.hash.split("?")[0].replace(/^#\//, "").split("/");
  const turn = readerTurn?.href === location.hash && route.name === "research" ? readerTurn : null;
  readerTurn = null;
  const dock = turn && $(".work-dock");
  const focused = dock?.contains(document.activeElement) ? document.activeElement : null;
  endWorkFlight();
  let returningCard;
  let playback;
  if (route.name === "research" && next === returnPosition?.name && returnPosition.selector) {
    returningCard = returnPosition.selector;
    const work = item(route.arg);
    if (returningCard === `[data-feed-id="${CSS.escape(route.arg)}"]`) {
      let anchor = workAnchor($("#reader"), work?.kind, true, returnPosition.textOnly);
      if (returnPosition.post && !visibleWorkAnchor(anchor)) anchor = workAnchor($("#reader"), work?.kind, true, true);
      const detailVideo = $("#actualVideo");
      if (returnPosition.player?.querySelector("video") && detailVideo?.readyState >= 2) {
        returnPosition.player.querySelector("video").currentTime = detailVideo.currentTime;
      }
      captureWork(anchor, work);
      if (workFlight && !workFlight.isText) retainReturnPaper(workFlight);
    }
  }
  if (next === "research" && route.name !== "research") {
    retainResearchUnderlay();
    researchEnterId = id;
    researchOrigin = route.name;
    if (route.name === "overview" && researchFrom() === "today") {
      const pendingIds = feedList().map(entry => entry.id);
      researchQueue = pendingIds.includes(id) ? pendingIds : [id, ...pendingIds];
    }
    const idea = new URLSearchParams(location.hash.split("?")[1]).get("idea");
    const selector = idea ? `[data-idea-id="${CSS.escape(idea)}"]` : `[data-feed-id="${CSS.escape(id)}"]`;
    const work = item(id) || D.recent.find(entry => entry.id === id);
    const card = $(selector);
    const anchor = workAnchor(card, work?.kind, false);
    if (!idea) captureWork(anchor, work);
    const player = card?.querySelector(".post-preview video.ready")?.parentElement;
    const video = player?.querySelector("video");
    if (video) playback = { id, time: video.currentTime, playing: !video.paused };
    returnPosition = { ...route, selector, y: scrollY, top: card?.getBoundingClientRect().top ?? 0,
      post: card?.matches(".stream-post"), article: work?.kind === "article", textOnly: anchor?.matches("h3,p"), player };
  } else if (route.name === "research" && next !== "research") researchOrigin = null;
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
  render(true, dock);
  if (next !== "research" && researchUnderlay) {
    requestAnimationFrame(() => { researchUnderlay?.remove(); researchUnderlay = null; });
  }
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
    if (!reduced) pageMotion = $("#reader")?.animate([
      { opacity: .12, transform: `translateX(${turn.direction * 30}px)` },
      { opacity: 1, transform: "none" },
    ], { duration: 245, easing: "cubic-bezier(.2,.72,.25,1)" });
    return;
  }
  if (returningCard) {
    const card = $(returningCard);
    if (card) {
      if (returnPosition.player && card.querySelector(".post-preview")) {
        activePostPlayer = returnPosition.player;
        card.querySelector(".post-preview").replaceWith(activePostPlayer);
      }
      if (returnPosition.article) scrollTo(0, returnPosition.y);
      else scrollBy(0, card.getBoundingClientRect().top - returnPosition.top);
      landWork(workAnchor(card, item(card.dataset.feedId)?.kind, false, workFlight?.isText));
    } else endWorkFlight();
  }
  if (next === "research" && workFlight) {
    const reader = $("#reader");
    landWork(workAnchor(reader, item(id)?.kind, true, workFlight?.isText));
  }
  if ((next !== "research" || researchDetailId || workFlight?.cardBox) && !(next === "research" && researchUnderlay && researchDetailId)) fadeInPage();
}
window.addEventListener("hashchange", navigate);
let routinePresence;
function connectRoutinePanel() {
  if (!routinePresence) routinePresence = new EventSource("/api/v1/iris/routines/presence");
}
window.addEventListener("pagehide", () => { routinePresence?.close(); routinePresence = null; });
window.addEventListener("pageshow", event => { if (event.persisted) run(startPanel); });
async function startPanel() {
  const session = await request("/session");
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
    closeOverlay(); applyColors(); render(); connectRoutinePanel(); startTaskMonitor(); await startIris();
  });
}
run(startPanel);
setInterval(() => {
  if (route.name === "agent" && !$("#overlay.on")) run(() => refreshPage(false));
  if (route.name === "overview" && !$("#overlay.on, .preview-details[open]")) run(() => refreshPage(false));
  if (route.name === "today" && !feedChangingView && !$("#overlay.on") && !document.activeElement?.matches("input, textarea") &&
      !getSelection()?.toString()) run(() => refreshPage(false));
  if (route.name === "research" && !$("#overlay.on") && !getSelection()?.toString()) run(refreshResearchDocument);
}, 5000);
