// 灵感卡片与收藏页共用同一套操作。
const OP_THEMES = { amber: "琥珀", graphite: "石墨", ivory: "暖白", mist: "雾蓝", moss: "苔绿" }; // 只在分享图里使用
const opSize = (t) => t.length <= 12 ? "xl" : t.length <= 22 ? "lg" : "md";
const ideaLibrary = { query: "", tag: "", toolsOpen: false, writing: false, draft: "", saving: false };

function ideaTile(x) {
  // Some older selections include the player’s “定位原片” control on its own line.
  const excerpt = (x.quote || x.text || "").replace(/^\s*\d{1,3}:\d{2}(?::\d{2})?\s*·\s*定位原片[^\S\n]*$\n?/gm, "").trim() || x.quote || x.text;
  return `<div class="idea-tile-wrap" data-idea-id="${esc(x.id)}"><button type="button" class="idea-tile" id="excerpt-${esc(x.id)}" data-idea-id="${esc(x.id)}"
    aria-haspopup="dialog" onclick="openIdeaDetail(this.dataset.ideaId)"><span class="idea-tile-text">${esc(excerpt)}</span></button>
    <button type="button" class="ic-comment-count" data-count="${x.comments?.length || 0}" ${x.comments?.length ? "" : "hidden"} onclick="openIdeaComments('${x.id}')" aria-label="查看 ${x.comments?.length || 0} 条评论" title="查看评论">${ic("comment")}<span>${x.comments?.length > 99 ? "99+" : x.comments?.length || 0}</span></button></div>`;
}

function openIdeaDetail(id, from = "ideas") {
  const idea = D.ideas.find(entry => entry.id === id);
  if (!idea) return;
  const sheet = openOverlay(`<button class="ibtn idea-detail-close" onclick="closeOverlay()" aria-label="关闭">${ic("x")}</button>
    ${ideaCard(idea, from, true, true)}`, "idea-detail");
  sheet.setAttribute("aria-label", "灵感详情");
  sheet.setAttribute("aria-modal", "true");
}
function openIdeaComments(id, from) {
  openIdeaDetail(id, from);
  const button = $(".idea-detail .comment-action");
  if (button) openCommentInput(button);
}

function markClippedIdeas(root = document) {
  root.querySelectorAll(".idea-browser :is(.ic-text, .ic-quote), .idea-tile-text").forEach(node => {
    node.classList.toggle("is-clipped", node.scrollHeight > node.clientHeight + 1);
  });
}
addEventListener("resize", () => markClippedIdeas());
document.fonts?.ready.then(() => markClippedIdeas());

function ideaCommentRow(comment) {
  const date = new Date(comment.created * 1000);
  const stamp = date.toLocaleString("zh-CN", { year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
  return `<div class="idea-comment"><p>${esc(comment.text)}</p><time datetime="${date.toISOString()}">${esc(stamp)}</time></div>`;
}

function ideaCommentThread(idea) {
  const comments = [...(idea.comments || [])];
  if (idea.quote && idea.text) comments.push({ text: idea.text, created: idea.created });
  return `<section class="idea-thread" aria-label="我的留言">
    <div class="comment-reveal" inert><div class="comment-clip"><form class="iris-composer" onsubmit="event.preventDefault(); sendIdeaComment(this)">
      <div class="iris-input"><textarea rows="1" maxlength="30000" placeholder="写下你的想法…" aria-label="写留言" oninput="updateCommentInput(this)"></textarea>
      <button type="submit" disabled title="发送留言" aria-label="发送留言">${ic("right")}</button></div>
    </form></div></div><div class="idea-comments" aria-live="polite">${comments.map(ideaCommentRow).join("")}</div></section>`;
}

function openCommentInput(button) {
  const panel = button.closest(".icard").querySelector(".comment-reveal");
  panel.inert = !panel.inert;
  button.setAttribute("aria-expanded", String(!panel.inert));
  if (!panel.inert) panel.querySelector("textarea").focus({ preventScroll: true });
}

function updateCommentInput(input) {
  input.style.height = "auto";
  input.style.height = Math.min(94, input.scrollHeight) + "px";
  input.form.querySelector("button").disabled = !input.value.trim() || input.readOnly;
}

function sendIdeaComment(form) {
  const input = form.querySelector("textarea");
  const text = input.value.trim();
  if (!text || input.readOnly) return;
  const id = form.closest(".icard").dataset.ideaId;
  input.readOnly = true;
  updateCommentInput(input);
  run(async () => {
    try {
      const comment = await request("/ideas/" + id + "/comments", "POST", { text });
      const idea = D.ideas.find(entry => entry.id === id);
      if (idea && !idea.comments?.some(entry => entry.id === comment.id)) (idea.comments ??= []).unshift(comment);
      const list = form.closest(".idea-thread").querySelector(".idea-comments");
      list.insertAdjacentHTML("afterbegin", ideaCommentRow(comment));
      document.querySelectorAll(`[data-idea-id="${CSS.escape(id)}"] > .ic-comment-count, .icard[data-idea-id="${CSS.escape(id)}"] .ic-comment-count`).forEach(button => {
        button.hidden = false;
        const count = Math.max(0, Number(button.dataset.count) || 0) + 1;
        button.dataset.count = count;
        button.setAttribute("aria-label", `查看 ${count} 条评论`);
        button.querySelector("span").textContent = count > 99 ? "99+" : String(count);
      });
      list.firstElementChild.classList.add("just-added");
      input.value = "";
      if (form.isConnected && !form.closest("[inert]")) input.focus();
    } finally {
      input.readOnly = false;
      updateCommentInput(input);
    }
  });
}

function ideaCard(x, from, reading = false, detail = false) {
  const f = x.from && item(x.from);
  const title = x.title || f?.title || "来源作品";
  const platform = cr(f?.c).pf || PLATFORM[x.platform] || x.platform;
  const params = new URLSearchParams({ from, idea: x.id });
  const source = `#/research/${encodeURIComponent(x.from)}?${params}`;
  const sourceLink = x.from ? `<a class="ic-src" href="${esc(source)}" title="${esc(title)}">${platform ? pfIcon(esc(platform)) : ""}<span class="ic-src-title">${esc(title)}</span>${x.t != null ? `<span class="num">${mmss(x.t)}</span>` : ""}${ic("external")}</a>` : '<span class="ic-meta">随手记</span>';
  if (detail) {
    return `<article class="icard" data-idea-id="${esc(x.id)}">
      <header class="idea-origin">${sourceLink}</header>
      <p class="idea-detail-excerpt">${esc(x.quote || x.text || "")}</p>
      <div class="idea-detail-actions" role="group" aria-label="灵感操作">
        <button class="ibtn sm comment-action" onclick="openCommentInput(this)" aria-expanded="false" title="评论" aria-label="评论">${ic("comment")}</button>
        ${ideaBookmark(x)}
        <button class="ibtn sm share-action" onclick="openShare('${x.id}')" title="分享" aria-label="分享">${ic("share")}</button>
        <button class="ibtn sm mark-delete" onclick="deleteIdea('${x.id}')" title="删除" aria-label="删除">${ic("trash")}</button>
      </div>
      ${ideaCommentThread(x)}
    </article>`;
  }
  return `<article class="icard" data-idea-id="${esc(x.id)}">
    ${x.text ? `<p class="ic-text serif">${esc(x.text)}</p>` : ""}
    ${x.quote ? `<blockquote class="ic-quote">${esc(x.quote)}</blockquote>` : ""}
    <footer class="ic-foot">${sourceLink}
    <button type="button" class="ic-comment-count" data-count="${x.comments?.length || 0}" ${x.comments?.length ? "" : "hidden"} onclick="openIdeaComments('${x.id}','${from}')" aria-label="查看 ${x.comments?.length || 0} 条评论" title="查看评论">${ic("comment")}<span>${x.comments?.length > 99 ? "99+" : x.comments?.length || 0}</span></button>
    <div class="ic-acts">
      ${reading ? "" : `<button class="ibtn sm" onclick="openIdeaReader('${x.id}',this)" title="沉浸阅读" aria-label="沉浸阅读">${ic("read")}</button>`}
      ${x.text ? `<button class="ibtn sm" onclick="openShare('${x.id}')" title="生成分享图">${ic("share")}</button>` : ""}
      <button class="ibtn sm" onclick="editIdea('${x.id}')" title="编辑灵感" aria-label="编辑灵感">${ic("pen")}</button>
      <button class="ibtn sm mark-delete" onclick="deleteIdea('${x.id}')" title="删除灵感" aria-label="删除灵感">${ic("trash")}</button>
      ${ideaBookmark(x)}</div>
    </footer>
  </article>`;
}
function ideaBookmark(x) {
  const label = x.star ? "取消收藏灵感" : "收藏灵感";
  return `<button class="ibtn sm idea-bookmark${x.star ? " on" : ""}" aria-pressed="${Boolean(x.star)}" onclick="toggleIdeaFavorite('${x.id}',this)" title="${label}" aria-label="${label}">${ic(x.star ? "bookmarkOn" : "bookmark")}</button>`;
}
function toggleIdeaFavorite(id, button) {
  const x = D.ideas.find((i) => i.id === id);
  if (!x || button.disabled) return;
  const favorite = !x.star;
  button.disabled = true;
  run(async () => {
    try {
      await request("/ideas/" + id, "PATCH", { starred: favorite });
      await refreshPage();
      if (button.isConnected && button.closest(".idea-detail")) {
        button.outerHTML = ideaBookmark({ ...x, star: favorite });
        $(".idea-detail .idea-bookmark")?.focus({ preventScroll: true });
      }
      toast(favorite ? "已收藏灵感" : "已取消收藏灵感");
    } finally { button.disabled = false; }
  });
}
const libraryNoteSize = new ResizeObserver(entries => {
  for (const { target } of entries) paintLibraryNote(target);
});

function paintLibraryNote(panel) {
  if (panel.isConnected && panel.offsetWidth) {
    paintDock(panel.closest(".tag-dock"), 32, 32 + panel.offsetHeight, -22, panel.offsetWidth - 22);
  }
}

function mountLibraryNote() {
  libraryNoteSize.disconnect();
  libraryNoteSize.observe($("#library-note"));
}

function toggleLibraryNote(open) {
  ideaLibrary.writing = open;
  const button = $(".excerpt-compose");
  const panel = $("#library-note");
  if (!button || !panel) return;
  button.setAttribute("aria-expanded", String(open));
  button.title = open ? "收起记一笔" : "记一笔";
  button.setAttribute("aria-label", button.title);
  panel.inert = !open;
  paintLibraryNote(panel);
  (open ? panel.querySelector("textarea") : button).focus({ preventScroll: true });
}

function updateLibraryDraft(input) {
  ideaLibrary.draft = input.value;
  input.form.querySelector("button").disabled = ideaLibrary.saving || !input.value.trim();
}

function libraryNoteKeys(event) {
  if (event.isComposing) return;
  if (event.key === "Escape") {
    event.preventDefault();
    toggleLibraryNote(false);
  } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    event.target.form.requestSubmit();
  }
}

function saveFreeIdea(form) {
  const text = ideaLibrary.draft.trim();
  if (!text || ideaLibrary.saving) return;
  const input = form.elements.text;
  ideaLibrary.saving = input.readOnly = true;
  updateLibraryDraft(input);
  run(async () => {
    try {
      await request("/ideas", "POST", { text });
      ideaLibrary.draft = "";
      const panel = $("#library-note");
      if (panel) {
        panel.querySelector("textarea").value = "";
        if (ideaLibrary.writing) toggleLibraryNote(false);
      } else ideaLibrary.writing = false;
      toast("已保存为灵感");
      await loadLibrary();
      refreshLibraryResults();
    } finally {
      ideaLibrary.saving = false;
      const current = $("#library-note textarea");
      if (current) {
        current.readOnly = false;
        updateLibraryDraft(current);
      }
    }
  });
}

function ideaMatches(idea, query) {
  return favoriteMatches(query.toLowerCase(), [idea.text, idea.quote, idea.title, ...idea.tags]);
}

function libraryTags() {
  return [...D.ideaTags].sort((a, b) => a.localeCompare(b, "zh-CN"));
}

function filterIdeaTag(button) {
  ideaLibrary.tag = ideaLibrary.tag === button.dataset.tag ? "" : button.dataset.tag;
  for (const tag of $$(".library-tags button")) {
    const selected = tag.dataset.tag === ideaLibrary.tag;
    tag.setAttribute("aria-pressed", String(selected));
    tag.classList.toggle("tag-just-lit", selected);
  }
  refreshLibraryResults(true);
}

function libraryIdeas() {
  return D.ideas.filter(idea => (!ideaLibrary.tag || idea.tags.includes(ideaLibrary.tag)) && ideaMatches(idea, ideaLibrary.query)).sort((a, b) => b.created - a.created);
}

const favoriteState = {
  works: { query: "", mode: favoriteLayout("works") },
  ideas: { query: "", mode: favoriteLayout("ideas") },
};
function favoriteLayout(tab) {
  const mode = S.get(`favorites-${tab}-layout`, "list");
  return mode === "masonry" || (tab === "works" && mode === "posts") ? mode : "list";
}
function favoriteMatches(query, fields) {
  return !query || fields.some((field) => field?.toLowerCase().includes(query));
}
function favoriteWorks() {
  const query = favoriteState.works.query.toLowerCase();
  return D.favoriteWorks.filter((work) => favoriteMatches(query, [work.title, work.author]));
}
function favoriteIdeas() {
  return D.ideas.filter((idea) => idea.star && ideaMatches(idea, favoriteState.ideas.query));
}
function openFavoriteWork(index) {
  const works = favoriteWorks();
  if (!works[index]) return;
  researchQueue = works.map((work) => work.id);
  location.hash = researchHref(works[index].id, "favorites");
}
function browseSearch(query, placeholder) {
  return `<form class="feed-search browse-search" role="search" onsubmit="event.preventDefault(); searchBrowse(this.elements.query.value)">
    <button type="submit" title="搜索" aria-label="提交搜索">${ic("search")}</button>
    <input type="search" name="query" placeholder="${placeholder}" aria-label="${placeholder}" value="${esc(query)}" maxlength="120" autocomplete="off">
    <button type="button" class="feed-search-clear" title="清除搜索" aria-label="清除搜索" onclick="searchBrowse('')">${ic("x")}</button>
  </form>`;
}

function browseLayout(mode) {
  return `<details class="feed-layout" id="browse-layout">${layoutSummary(mode)}${layoutOptions("chooseBrowseLayout", route.name === "favorites" && route.arg !== "ideas")}</details>`;
}

function mountBrowseLayout(mode, hasItems) {
  for (const button of $$("#browse-layout [data-layout]")) {
    const active = button.dataset.layout === mode;
    button.classList.toggle("on", active);
    button.setAttribute("aria-pressed", active);
    if (button.dataset.layout === "immersive") button.disabled = !hasItems;
  }
}

function libraryResults() {
  const list = libraryIdeas();
  const empty = ideaLibrary.query || ideaLibrary.tag ? "没有找到匹配的灵感。" : "这里还没有灵感。";
  return list.map(ideaTile).join("") || `<p class="ic-meta">${empty}</p>`;
}

function refreshLibraryResults(animate = false) {
  const list = $(".excerpt-list");
  if (!list) return;
  const previous = list.getAnimations().find(animation => animation.id === "idea-filter");
  const style = getComputedStyle(list);
  const currentFrame = { opacity: style.opacity, transform: style.transform };
  previous?.cancel();

  if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    list.inert = false;
    list.innerHTML = libraryResults();
    requestAnimationFrame(() => markClippedIdeas(list));
    return;
  }
  list.inert = true;
  const exit = list.animate([currentFrame, { opacity: 0, transform: "translateY(-4px)" }],
    { id: "idea-filter", duration: 120, easing: "ease-in", fill: "forwards" });
  exit.onfinish = () => {
    if (exit.playState !== "finished" || !list.isConnected) return;
    list.innerHTML = libraryResults();
    requestAnimationFrame(() => markClippedIdeas(list));
    list.inert = false;
    exit.cancel();
    list.animate([{ opacity: 0, transform: "translateY(7px)" }, { opacity: 1, transform: "none" }],
      { id: "idea-filter", duration: 230, easing: "cubic-bezier(.2,.8,.25,1)" });
  };
}

function pageIdeas() {
  const tags = libraryTags();
  if (!tags.includes(ideaLibrary.tag)) ideaLibrary.tag = "";
  renderTop("");
  return `<div class="creator-feed idea-journal">
    <section class="subscription-timeline" aria-label="灵感摘录">
      <div class="subscription-edge" aria-hidden="true"></div>
      <div class="excerpt-list">${libraryResults()}</div>
    </section>
    <aside class="subscription-panel excerpt-tools" aria-label="灵感工具">
      <button class="btn sm subscription-trigger" aria-expanded="${ideaLibrary.toolsOpen}" aria-controls="excerpt-controls"
        onclick="ideaLibrary.toolsOpen = !ideaLibrary.toolsOpen; this.setAttribute('aria-expanded', ideaLibrary.toolsOpen)">${ic("search")} 工具</button>
      <div id="excerpt-controls"><div class="library-write-row">
        ${browseSearch(ideaLibrary.query, "搜索灵感")}
        <div class="tag-dock library-write-dock">
          <button type="button" class="tag-toggle excerpt-compose" aria-controls="library-note" aria-expanded="${ideaLibrary.writing}"
            aria-label="${ideaLibrary.writing ? "收起记一笔" : "记一笔"}" title="${ideaLibrary.writing ? "收起记一笔" : "记一笔"}" onclick="toggleLibraryNote(!ideaLibrary.writing)">${ic("pen")}</button>
          <svg class="tag-skin" width="44" height="44" aria-hidden="true">
            <defs><clipPath id="library-note-clip"><path class="tag-shape" transform="translate(22 22) rotate(90)"/></clipPath></defs>
            <path class="tag-shape" transform="translate(22 22) rotate(90)"/>
          </svg>
          <div class="tag-window"><form id="library-note" class="library-note-form" aria-label="随手记" ${ideaLibrary.writing ? "" : "inert"} onsubmit="event.preventDefault(); saveFreeIdea(this)">
              <textarea name="text" rows="4" maxlength="30000" aria-label="此刻的想法" placeholder="记下此刻的想法…" ${ideaLibrary.saving ? "readonly" : ""}
                oninput="updateLibraryDraft(this)" onkeydown="libraryNoteKeys(event)">${esc(ideaLibrary.draft)}</textarea>
              <button type="submit" aria-label="保存为灵感" title="保存为灵感" ${ideaLibrary.saving || !ideaLibrary.draft.trim() ? "disabled" : ""}>${ic("right")}</button>
            </form></div>
          </div></div>
        ${tags.length ? `<section class="library-tags" aria-label="按标签筛选"><h3>标签</h3><div class="tag-choices">${tags.map(tag =>
          `<button data-tag="${esc(tag)}" aria-pressed="${ideaLibrary.tag === tag}" onclick="filterIdeaTag(this)"># ${esc(tag)}<span class="tag-light" aria-hidden="true"></span></button>`).join("")}</div></section>` : ""}
      </div>
    </aside></div>`;

}

function pageFavorites(tab) {
  const showIdeas = tab === "ideas";
  const state = favoriteState[showIdeas ? "ideas" : "works"];
  const list = showIdeas ? favoriteIdeas() : favoriteWorks();
  const totalIdeas = D.ideas.filter((idea) => idea.star).length;
  const placeholder = showIdeas ? "搜索灵感、原话或来源" : "搜索标题或作者";
  renderTop(`<div class="crumb"><b>收藏</b></div>
    <nav class="subnav" aria-label="收藏类型">
      <a href="#/favorites" ${!showIdeas ? 'class="on" aria-current="page"' : ""}>作品<span>${D.favoriteWorks.length}</span></a>
      <a href="#/favorites/ideas" ${showIdeas ? 'class="on" aria-current="page"' : ""}>灵感<span>${totalIdeas}</span></a>
    </nav>`);
  const mode = state.reader && list.length ? "immersive" : state.mode;
  $("#topbar .top-right").insertAdjacentHTML("afterbegin", `${browseSearch(state.query, placeholder)}${browseLayout(mode)}`);
  mountBrowseLayout(mode, list.length);
  if (!list.length) {
    const kind = showIdeas ? "灵感" : "作品";
    return `<div class="page favorites"><section class="brief"><h1 class="serif">${state.query ? `没有找到匹配的${kind}。` : `还没有收藏的${kind}。`}</h1></section></div>`;
  }
  if (!showIdeas) return `<div class="page favorites">${state.mode === "posts" ? postStream(list, "favorites") : state.mode === "list" ? listMode(list, "favorites", -1) : masonry(list, "favorites")}</div>`;
  return renderIdeas(list, state, "favorite-ideas");
}

function browseState() {
  return route.name === "ideas" ? ideaLibrary : favoriteState[route.arg === "ideas" ? "ideas" : "works"];
}

function searchBrowse(value) {
  const state = browseState();
  state.query = value.trim();
  if (state === ideaLibrary) {
    const input = $("#excerpt-controls input[type=search]");
    if (value === "") input.value = "";
    refreshLibraryResults();
    input.focus({ preventScroll: true });
    scrollTo(0, 0);
    return;
  }
  if (state.reader) state.reader.position = null;
  render(false);
  $(".browse-search input").focus({ preventScroll: true });
  scrollTo(0, 0);
}

function chooseBrowseLayout(mode) {
  const state = browseState();
  if (mode === "immersive") {
    closeFeedLayout();
    if (state === favoriteState.works) openFavoriteWork(0);
    else if (!state.reader) openIdeaReader();
    return;
  }
  const position = state.mode === mode ? state.reader?.position : null;
  state.reader = null;
  state.mode = mode;
  S.set(state === ideaLibrary ? "iview" : `favorites-${route.arg === "ideas" ? "ideas" : "works"}-layout`, mode);
  render(false);
  $("#browse-layout summary").focus({ preventScroll: true });
  scrollTo(0, position?.y || 0);
}

function renderIdeas(list, state, from) {
  const pageClass = from === "ideas" ? "ideas" : "favorites";
  if (!state.reader) {
    const groups = new Map();
    for (const idea of list) {
      if (!groups.has(idea.day)) groups.set(idea.day, []);
      groups.get(idea.day).push(idea);
    }
    return `<div class="page ${pageClass} idea-browser idea-${state.mode}">${[...groups].map(([day, ideas]) =>
      `<section class="iday"><h2>${esc(day)}<span>${ideas.length} 条</span></h2><div class="${state.mode === "masonry" ? "mas idea-masonry-cards" : "idea-rows"}">${ideas.map((idea) => ideaCard(idea, from)).join("")}</div></section>`).join("")}</div>`;
  }
  const index = Math.max(0, list.findIndex((idea) => idea.id === state.reader.id));
  const idea = list[index];
  state.reader.id = idea.id;
  return `<div class="page ${pageClass} idea-reader">
    <nav class="research-queue" aria-label="沉浸阅读">
      <button class="btn sm" data-reader-back onclick="closeIdeaReader()">${ic("back")}返回${state.mode === "list" ? "列表" : "瀑布流"}</button>
      <span aria-live="polite"><b>${index + 1} / ${list.length}</b></span>
      <div><button class="btn sm" data-step="-1" ${index === 0 ? "disabled" : ""} onclick="stepIdeaReader(-1)">${ic("left")}上一条</button>
      <button class="btn sm" data-step="1" ${index === list.length - 1 ? "disabled" : ""} onclick="stepIdeaReader(1)">下一条${ic("right")}</button></div>
    </nav>${ideaCard(idea, from, true)}</div>`;
}

function openIdeaReader(id, button) {
  const state = browseState();
  const list = state === ideaLibrary ? libraryIdeas() : favoriteIdeas();
  if (!list.length) return;
  state.reader = { id: id || list[0].id, position: { y: scrollY, id: button ? id : null } };
  render(false);
  scrollTo(0, 0);
  $("[data-reader-back]").focus({ preventScroll: true });
}

function closeIdeaReader() {
  const state = browseState();
  if (!state.reader) return;
  const { position } = state.reader;
  state.reader = null;
  render(false);
  scrollTo(0, position?.y || 0);
  const trigger = position?.id && $(`[data-idea-id="${CSS.escape(position.id)}"] button[aria-label="沉浸阅读"]`);
  (trigger || $("#browse-layout summary"))?.focus({ preventScroll: true });
}

function stepIdeaReader(direction) {
  if (!$(".idea-reader")) return;
  const state = browseState();
  const list = state === ideaLibrary ? libraryIdeas() : favoriteIdeas();
  const next = list[list.findIndex((idea) => idea.id === state.reader.id) + direction];
  if (!next) return;
  state.reader.id = next.id;
  const fromButton = document.activeElement.matches(".idea-reader [data-step]");
  render(false);
  if (fromButton) {
    const target = $(`[data-step="${direction}"]:enabled`) || $("[data-step]:enabled") || $("[data-reader-back]");
    target.focus({ preventScroll: true });
  }
  scrollTo(0, 0);
}

function ideasMounted(state) {
  if (state.reader) return;
  const cards = $$(".idea-browser .icard");
  const filter = JSON.stringify([state.query, state.theme]);
  const previous = state.motionHistory;
  if (!previous && !cards.length) return;
  state.motionHistory = { filter, ids: new Set(cards.map(card => card.dataset.ideaId)) };
  if (reduced || previous?.filter === filter || (returnPosition?.name === route.name && returnPosition.arg === route.arg)) return;
  requestAnimationFrame(() => {
    if (reduced || !cards[0]?.isConnected) return;
    let count = 0;
    for (const card of cards) {
      if (previous?.ids.has(card.dataset.ideaId)) continue;
      const rect = card.getBoundingClientRect();
      if (rect.bottom <= 0 || rect.top >= innerHeight) continue;
      card.animate([
        { opacity: 0, transform: previous ? "none" : "translateY(5px)" },
        { opacity: 1, transform: "none" }
      ], { duration: 180, delay: previous ? 0 : count * 25, easing: "ease-out", fill: "backwards" });
      if (++count === 6) break;
    }
  });
}
