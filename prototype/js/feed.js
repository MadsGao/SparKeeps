// 内容库的浏览队列与历史共用作品详情页。
let feedState = { mode: ["masonry", "posts"].includes(S.get("mode")) ? S.get("mode") : "list", idx: 0,
  history: false, historyView: "read", query: "", pendingQuery: "", offset: 0 };
let researchQueue = [];
let feedRequest = 0;
let feedChangingView = false;
let feedHandoff = null;
const feedList = () => feedState.pendingQuery || feedState.offset
  ? (D.pendingSearch?.path === pendingSearchPath() ? D.pendingSearch.rows : [])
  : D.feed;
const sharedNote = (f) => D.shared[f.id] ? `<span class="shared-tag" title="${esc(D.shared[f.id])}">${ic("link")}我分享的</span>` : "";
const researchHref = (id, from) => `#/research/${id}${from ? "?from=" + from : ""}`;

const FEED_LAYOUTS = [["immersive", "沉浸", "monitor"], ["list", "列表", "list"], ["masonry", "瀑布流", "grid"], ["posts", "帖子", "layers"]];
const todayFeed = () => feedState.history ? D.history : feedList();
const activeFeedQuery = () => feedState.history ? feedState.query : feedState.pendingQuery;

function layoutSummary(mode) {
  const [, label, icon] = FEED_LAYOUTS.find(([key]) => key === mode);
  return `<summary class="btn sm" aria-label="切换布局，当前${label}">${ic(icon)}<span>${label}</span>${ic("chevron")}</summary>`;
}
function layoutOptions(choose, posts = true) {
  return `<div class="feed-layout-options panel" role="group" aria-label="浏览布局">
    ${FEED_LAYOUTS.filter(([key]) => posts || key !== "posts").map(([mode, label, icon]) => `<button data-layout="${mode}" onclick="${choose}('${mode}')">${ic(icon)}<span>${label}</span>${ic("check")}</button>`).join("")}
  </div>`;
}

function feedControls() {
  const reading = `<div class="top-mid"><div class="seg glass feed-view-switch" role="group" aria-label="内容库视图" data-view="${feedState.history ? "history" : "pending"}">
        <button data-feed-view="pending" onclick="setFeed({history:false,idx:0,offset:0})">待阅</button>
        <button data-feed-view="history" onclick="setFeed({history:true,idx:0,offset:0})">历史</button>
      </div></div>`;
  const filters = `<div class="feed-filters">
      <div class="seg glass feed-history-status" role="group" aria-label="历史状态" hidden>
        <button data-history-view="read" onclick="setFeed({historyView:'read',offset:0,idx:0})">已读</button>
        <button data-history-view="ignored" onclick="setFeed({historyView:'ignored',offset:0,idx:0})">已忽略</button>
      </div>
      <form class="feed-search" role="search" onsubmit="event.preventDefault(); searchFeed(this.elements.query.value)">
        <button type="submit" title="搜索" aria-label="提交搜索">${ic("search")}</button>
        <input type="search" name="query" placeholder="搜索标题或作者" maxlength="120" autocomplete="off">
        <button type="button" class="feed-search-clear" title="清除搜索" aria-label="清除搜索" onclick="searchFeed(''); this.form.elements.query.focus()">${ic("x")}</button>
      </form></div>`;
  const layout = `<details id="feed-layout" class="feed-layout">
          ${layoutSummary(feedState.mode)}${layoutOptions("chooseFeedLayout")}
        </details>`;
  return {reading, filters, layout};
}

function renderTodayBar() {
  // A restored expanded post may already end on screen without another scroll.
  if (feedState.mode === "posts" && expandedPosts.size) requestAnimationFrame(updatePostFolds);
  const panel = $(".library-controls");
  const host = panel || $("#topbar");
  if (!host.querySelector("#feed-layout")) {
    const {reading, filters, layout} = feedControls();
    if (panel) {
      panel.innerHTML = reading + filters + `<div class="library-actions">${layout}</div>`;
    } else {
      renderTop(`<div class="crumb"><b>内容库</b></div>${reading}${filters}`);
      $("#topbar .top-right").insertAdjacentHTML("afterbegin", `<div class="feed-actions">${layout}
        <div class="feed-creators"><button class="btn sm" onclick="if (Light.cloudMode) location.hash='#/creators'; else openCreators()">${ic("users")}博主 <span class="muted"></span></button></div></div>`);
    }
  }
  $(".feed-view-switch", host).dataset.view = feedState.history ? "history" : "pending";
  for (const button of $$("[data-feed-view]")) {
    const active = (button.dataset.feedView === "history") === feedState.history;
    button.classList.toggle("on", active);
    button.setAttribute("aria-pressed", active);
  }
  $(".feed-history-status").hidden = !feedState.history;
  for (const button of $$("[data-history-view]")) {
    const active = button.dataset.historyView === feedState.historyView;
    button.classList.toggle("on", active);
    button.setAttribute("aria-pressed", active);
  }
  const placeholder = $(".feed-placeholder:not(.feed-results-outgoing)");
  if (placeholder && !placeholder.dataset.scheduled) {
    placeholder.dataset.scheduled = "1";
    setTimeout(() => {
      if (!placeholder.isConnected || feedPhase !== "loading") return;
      if (document.hidden || reduced) placeholder.style.transition = "none";
      placeholder.classList.add("visible");
    }, 180);
  }
  const search = $(".feed-search input");
  const searchLabel = feedState.history ? "搜索历史" : "搜索待阅";
  const query = activeFeedQuery();
  if (search.getAttribute("aria-label") !== searchLabel || search.dataset.query !== query) {
    search.value = query;
    search.dataset.query = query;
    search.setAttribute("aria-label", searchLabel);
  }
  const summary = $("#feed-layout summary");
  const [, label] = FEED_LAYOUTS.find(([mode]) => mode === feedState.mode);
  if (summary.getAttribute("aria-label") !== "切换布局，当前" + label) summary.outerHTML = layoutSummary(feedState.mode);
  for (const button of $$("[data-layout]")) {
    const active = button.dataset.layout === feedState.mode;
    button.classList.toggle("on", active);
    if (button.dataset.layout !== "immersive") button.setAttribute("aria-pressed", active);
    else button.disabled = false;
  }
  const creators = $(".feed-creators");
  if (creators) {
    $("span", creators).textContent = Light.creatorCount;
    creators.style.setProperty("--creators-width", $("button", creators).offsetWidth + 8 + "px");
    creators.classList.toggle("collapsed", feedState.history);
    creators.inert = feedState.history;
  }
}

let feedPhase = "idle";

function showFeedPhase(phase) {
  feedPhase = phase;
  const stage = $(".feed-results-stage");
  if (!stage || route.name !== "today") return;
  const retryFocused = stage.contains(document.activeElement);
  stage.setAttribute("aria-busy", String(phase === "loading"));
  const previous = stage.firstElementChild;
  const fade = phase === "ready" && !reduced && !document.hidden &&
    previous?.matches(".feed-placeholder") && Number(getComputedStyle(previous).opacity) > 0;
  stage.innerHTML = feedResultMarkup();
  renderTodayBar();
  if (fade) handOffFeedResults(previous, stage.firstElementChild, true);
  if (retryFocused) {
    stage.tabIndex = -1;
    stage.setAttribute("aria-label", "内容库结果");
    ($("#feed-retry", stage) || stage).focus({preventScroll:true});
  }
}

function initialFeedMarkup() {
  if (feedPhase === "error") return `<section class="brief" data-feed-initial="error">
    <p role="alert">暂时无法读取内容库。</p>
    <button class="btn" id="feed-retry" onclick="this.focus({preventScroll:true});run(refreshPage)">重试</button></section>`;
  const row = '<div class="feed-placeholder-row"><i class="ov-cover"></i><div><i class="ov-bar"></i><i class="ov-bar"></i><i class="ov-bar"></i></div></div>';
  return `<section class="feed-placeholder ov-loading" data-feed-initial="${feedPhase}">
    <p class="ov-loading-status" role="status">正在读取内容库…</p>
    <div class="list" aria-hidden="true" inert>${row.repeat(4)}</div></section>`;
}

function feedResultMarkup() {
  if (feedPhase !== "ready") return initialFeedMarkup();
  const history = feedState.history;
  const list = todayFeed();
  if (feedState.idx >= list.length) feedState.idx = 0;
  const posts = feedState.mode === "posts";
  const query = activeFeedQuery();
  return `<div class="feed-results" data-view="${history ? "history" : "pending"}" data-offset="${feedState.offset}">
    ${list.length ? (feedState.mode === "posts" ? postStream(list, history ? "history" : "today") : feedState.mode === "list" ? listMode(list) : masonry(list)) : `
      <section class="brief"><h1 class="serif">${query ? "没有找到匹配的内容。" : history ? "没有符合条件的历史内容。" : "这里还没有灵感。"}</h1>
        ${history || query ? "" : `<p>${posts ? "" : '<button class="btn" onclick="openCreators()">添加博主</button>'} <button class="btn primary" onclick="openIntake()">投递链接</button></p>`}</section>`}
    ${(feedState.offset || list.length === 100) ? `<div class="feed-pagination">
      <button class="btn sm" ${feedState.offset ? "" : "disabled"} onclick="setFeed({offset:feedState.offset-100,idx:0})">上一页</button>
      <button class="btn sm" ${list.length === 100 ? "" : "disabled"} onclick="setFeed({offset:feedState.offset+100,idx:0})">下一页</button></div>` : ""}</div>
  `;
}
function pageToday() {
  const posts = feedState.mode === "posts";
  if (posts) $("#topbar").replaceChildren();
  const contents = `<div class="feed-results-stage" aria-busy="${feedPhase === "loading"}">${feedResultMarkup()}</div>`;
  if (!posts) return `<div class="page">${contents}</div>`;
  return `<div class="subscriptions creator-feed library-posts"><section class="subscription-timeline" aria-label="内容库">
    <div class="subscription-edge" aria-hidden="true"></div>${contents}</section>
    <aside class="subscription-panel" aria-label="内容库筛选">
      <button class="subscription-trigger btn sm" aria-controls="library-controls" aria-expanded="false"
        onclick="this.setAttribute('aria-expanded',this.getAttribute('aria-expanded')!=='true')">${ic("search")}筛选</button>
      <div class="library-controls" id="library-controls"></div>
    </aside></div>`;
}
function searchFeed(value) {
  const query = value.trim();
  $(".feed-search input").value = query;
  setFeed({ [feedState.history ? "query" : "pendingQuery"]: query, idx: 0, offset: 0 });
}

function handOffFeedResults(outgoing, incoming, overlap) {
  const stage = incoming.parentElement;
  const animations = [];
  // Give the old text a head start out so two readable lists never stack.
  const arrival = incoming.animate([
    { opacity: overlap ? 0 : .72, transform: "translateY(8px)" },
    ...(overlap ? [{ opacity: .76, transform: "translateY(5px)", offset: .21 }] : []),
    { opacity: 1, transform: "translateY(0)" },
  ], { duration: 210, delay: overlap ? 50 : 0, easing: "cubic-bezier(.25,.8,.25,1)", fill: "backwards" });
  animations.push(arrival);
  if (overlap) {
    // Only the incoming list owns layout, clicks and keyboard focus.
    outgoing.classList.add("feed-results-outgoing");
    outgoing.inert = true;
    outgoing.setAttribute("aria-hidden", "true");
    for (const video of $$("video", outgoing)) video.pause();
    stage.append(outgoing);
    const exit = outgoing.animate([
      { opacity: 1, transform: "translateY(0)" },
      { opacity: 0, transform: "translateY(-4px)" },
    ], { duration: 112, easing: "cubic-bezier(.45,0,.1,1)", fill: "forwards" });
    animations.push(exit);
    exit.finished.then(() => { outgoing.remove(); exit.cancel(); }, () => {});
  }
  function clear() {
    outgoing.remove();
    for (const animation of animations) animation.cancel();
    if (feedHandoff === clear) feedHandoff = null;
  }
  feedHandoff = clear;
  arrival.finished.then(clear, clear);
}

function setFeed(changes) {
  roundOpening = null;
  const request = ++feedRequest;
  const results = $(".feed-results");
  const current = () => route.name === "today" && request === feedRequest;
  feedHandoff?.();
  Object.assign(feedState, changes);
  if (feedPhase !== "ready") {
    closeFeedLayout();
    run(refreshPage);
    return;
  }
  const view = feedState.history ? "history" : "pending";
  feedChangingView = Boolean(results && results.dataset.view !== view);
  const switching = feedChangingView;
  const stage = results?.parentElement;
  if (stage) {
    if (switching) stage.setAttribute("aria-busy", "true");
    else stage.removeAttribute("aria-busy");
    results.inert = switching;
  }
  closeFeedLayout();
  renderTodayBar();
  run(async () => {
    try {
      if (!switching) {
        if (await refreshPage(true, current) && current()) scrollTo({ top: 0, behavior: "instant" });
        return;
      }
      if (!await loadLibrary() || !current()) return;
      // Keep the controls (including focus and the mobile filter popover)
      // mounted. Only replace the list, once its data has arrived.
      if (!results.isConnected) {
        render(false);
        scrollTo({ top: 0, behavior: "instant" });
        return;
      }
      const overlap = results.getBoundingClientRect().top >= 0;
      if (activePostPlayer && results.contains(activePostPlayer)) {
        $("video", activePostPlayer)?.pause();
        activePostPlayer = null;
      }
      stage.innerHTML = feedResultMarkup();
      renderTodayBar();
      scrollTo({ top: 0, behavior: "instant" });
      if (!reduced) handOffFeedResults(results, stage.firstElementChild, overlap);
    } catch (error) {
      if (!current()) return;
      if (switching && results.isConnected) {
        feedState.history = results.dataset.view === "history";
        feedState.offset = Number(results.dataset.offset);
        renderTodayBar();
      }
      throw error;
    } finally {
      if (request === feedRequest) {
        feedChangingView = false;
        stage?.removeAttribute("aria-busy");
        if (results?.isConnected && !results.classList.contains("feed-results-outgoing")) results.inert = false;
      }
    }
  });
}
function closeFeedLayout(focus = false) {
  const layout = $(".feed-layout[open]");
  if (!layout) return;
  layout.open = false;
  if (focus) $("summary", layout).focus({ preventScroll: true });
}
function chooseFeedLayout(mode) {
  roundOpening = null;
  closeFeedLayout(mode !== "immersive");
  if (mode === "immersive") return openWorkRound("today");
  feedState.mode = mode;
  S.set("mode", mode);
  render(false);
}
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".feed-layout")) closeFeedLayout();
});

function openTodayDetail(i) {
  const list = todayFeed();
  if (!list[i]) return;
  feedState.idx = i;
  researchQueue = list.map((entry) => entry.id);
  location.hash = researchHref(list[i].id, feedState.history ? "history" : "today");
}

function listMode(list, from = feedState.history ? "history" : "today", selected = feedState.idx) {
  return `<div class="list">${list.map((f, i) => { const c = cr(f.c), n = ideasOf(f.id).length;
    const brief = f.kind === "video" ? videoCaption(f) : f.brief;
    return `
    <article class="lrow${f.kind === "xpost" && !f.cover ? " post-no-cover" : ""}${i === selected ? " sel" : ""}" data-feed-id="${f.id}">
      <a class="lmedia" href="${researchHref(f.id, from)}" onclick="return openFeedLink(event,${i},'${from}')" aria-label="${esc(from === "overview" ? homeWorkTitle(f) : workTitle(f.title, f.kind === "video"))}">
        ${f.kind === "text" ? `<div class="ltext serif">${esc(previewText(f.summary || f.title, 90))}</div>` : media(f)}</a>
      <div class="lbody"><span class="lkind"><span class="kind">${f.link_pending ? "链接已保存 · 待补全" : KIND[f.kind]}</span>${["today","history"].includes(from) ? "" : sharedNote(f)}</span>
        <h3 class="serif"><a href="${researchHref(f.id, from)}" onclick="return openFeedLink(event,${i},'${from}')">${esc(from === "overview" ? homeWorkTitle(f) : workTitle(f.title, f.kind === "video"))}</a></h3>
        ${brief && f.kind !== "xpost" ? `<p>${esc(previewText(brief, 110))}</p>` : f.noteTopics?.length ? `<p>${tagList(f.noteTopics.slice(0, 2))}</p>` : ""}
        <div class="lfoot">${workSource(f, c)}${n ? `<span class="mine-count">${ic("pen")}${n} 条灵感</span>` : ""}</div></div>
      <div class="lacts">${feedItemActions(f, from)}</div>
    </article>`; }).join("")}</div>`;
}
function feedItemActions(f, from) {
  const label = f.favorite ? "取消收藏作品" : "收藏作品";
  return `${from === "history" ? `<button class="btn sm" onclick="changeDisposition('${f.id}','restore')">恢复待阅</button>` : ""}
        <button class="ibtn${from === "favorites" ? " on" : ""}" onclick="contentAction('${f.id}','favorite',this)" aria-pressed="${Boolean(f.favorite)}" title="${label}" aria-label="${label}">${ic(f.favorite ? "bookmarkOn" : "bookmark")}</button>`;
}
function openFeedLink(event, index, from) {
  if (from === "overview") return true;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return true;
  if (from === "creators") {
    postQueue(from);
    location.hash = researchHref(researchQueue[index],from);
  } else if (from === "favorites") openFavoriteWork(index);
  else openTodayDetail(index);
  return false;
}
// Keep failed covers collapsed during detail returns, but retry on each render.
const failedMasonryCovers = new Set();
function masonryMedia(f) {
  if (f.kind === "text") return f.summary && compactText(f.summary) !== compactText(f.title)
    ? `<p class="m-quote serif">${esc(previewText(f.summary, 120))}</p>` : "";
  const cover = f.cover || f.images?.[0];
  const url = coverStyle(cover) !== "none" ? new URL(cover, location.origin).href : "";
  const image = url ? `<img src="${esc(url)}" alt=""
    ${failedMasonryCovers.has(url) ? 'hidden onload="failedMasonryCovers.delete(this.src);this.hidden=false"' : ""}
    onerror="failedMasonryCovers.add(this.src);this.remove()">` : "";
  const video = f.kind === "video";
  if (!image && !video) return "";
  const label = video ? f.dur : f.kind === "image" && f.imageCount ? f.imageCount + " 张" : "";
  return `<div class="media">${image}${video ? `<span class="play-dot">${ic("play")}</span>` : ""}
    ${label ? `<span class="dur">${esc(label)}</span>` : ""}</div>`;
}

function masonry(list, from = feedState.history ? "history" : "today") {
  return `<div class="mas">${list.map((f, i) => { const c = cr(f.c); return `
    <article class="mcard m-${f.kind}" data-feed-id="${f.id}">
      <a class="mcard-link" href="${researchHref(f.id, from)}" onclick="return openFeedLink(event,${i},'${from}')">
        <div class="m-body">${masonryMedia(f)}<h3 class="serif">${esc(workTitle(f.title, f.kind === "video"))}</h3></div>
        <div class="m-meta">
          <div class="m-author">${pendingWithoutAuthor(f, c) ? pfIcon(c.pf) :
            `${avatar(c, true)}${pfIcon(c.pf)}<span title="${esc(c.name)}">${esc(c.name)}</span>`}</div>
          <div class="m-source">${f.ago ? `<time>${esc(f.ago)}</time>` : ""}${["today","history"].includes(from) ? "" : sharedNote(f)}</div>
        </div>
      </a>
      <div class="mcard-actions">${feedItemActions(f, from)}</div>
    </article>`; }).join("")}</div>`;
}
function feedKeys(e) {
  if (feedChangingView) return;
  const list = todayFeed();
  const move = e.key.toLowerCase() === "j" ? 1 : e.key.toLowerCase() === "k" ? -1 : 0;
  if (move && list.length) {
    feedState.idx = Math.max(0, Math.min(list.length - 1, feedState.idx + move));
    const results = $(".feed-results:not(.feed-results-outgoing)");
    if (!results) return;
    $$(".lrow", results).forEach((row, index) => row.classList.toggle("sel", index === feedState.idx));
    $("[data-feed-id='" + list[feedState.idx].id + "']", results)?.scrollIntoView({block:"nearest"});
  }
  if (e.key === "Enter" && !e.target.closest("a, button, summary, video") && feedState.mode !== "posts") openTodayDetail(feedState.idx);
}
