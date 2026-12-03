// 灵感卡片与收藏页共用同一套操作。
const OP_THEMES = { amber: "琥珀", graphite: "石墨", ivory: "暖白", mist: "雾蓝", moss: "苔绿" }; // 只在分享图里使用
const opSize = (t) => t.length <= 12 ? "xl" : t.length <= 22 ? "lg" : "md";
const ideaLibrary = { query: "", theme: "", mode: S.get("iview", "masonry") === "masonry" ? "masonry" : "list" };

function ideaCard(x, from, reading = false) {
  const f = x.from && item(x.from);
  const title = x.title || f?.title || "来源作品";
  const platform = cr(f?.c).pf || PLATFORM[x.platform] || x.platform;
  const params = new URLSearchParams({ from, idea: x.id });
  const source = `#/research/${encodeURIComponent(x.from)}?${params}`;
  return `<article class="icard" data-idea-id="${esc(x.id)}">
    ${x.text ? `<p class="ic-text serif">${esc(x.text)}</p>` : ""}
    ${x.quote ? `<blockquote class="ic-quote">${esc(x.quote)}</blockquote>` : ""}
    <footer class="ic-foot">
    ${x.from ? `<a class="ic-src" href="${esc(source)}" title="${esc(title)}">${platform ? pfIcon(esc(platform)) : ""}<span class="ic-src-title">${esc(title)}</span>${x.t != null ? `<span class="num">${mmss(x.t)}</span>` : ""}${ic("external")}</a>` : '<span class="ic-meta">随手记</span>'}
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
      toast(favorite ? "已收藏灵感" : "已取消收藏灵感");
    } finally { button.disabled = false; }
  });
}
function freeIdea() {
  openOverlay(`<form class="intake" onsubmit="event.preventDefault(); saveFreeIdea(this)">
    <h3 class="serif">随手记一笔</h3><label class="input"><input name="text" required placeholder="写下此刻的想法"></label>
    <button class="btn primary">保存为灵感</button></form>`, "intake-sheet");
  $(".sheet input")?.focus();
}
function saveFreeIdea(form) {
  run(async () => {
    await request("/ideas", "POST", { text: new FormData(form).get("text") });
    closeOverlay(); await refreshPage(); toast("已保存为灵感");
  });
}

function ideaMatches(idea, query) {
  return favoriteMatches(query.toLowerCase(), [idea.text, idea.quote, idea.title, ...idea.tags]);
}

function libraryIdeas() {
  return D.ideas.filter((idea) => (!ideaLibrary.theme || idea.tags.includes(ideaLibrary.theme)) && ideaMatches(idea, ideaLibrary.query));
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

function pageIdeas() {
  const list = libraryIdeas();
  const mode = ideaLibrary.reader && list.length ? "immersive" : ideaLibrary.mode;
  const themes = [...new Set(D.ideas.flatMap((idea) => idea.tags))];
  renderTop('<div class="crumb"><b>灵感</b></div>');
  $("#topbar .top-right").insertAdjacentHTML("afterbegin", `${browseSearch(ideaLibrary.query, "搜索灵感、原话或来源")}
    ${themes.length ? `<select class="btn sm browse-theme" aria-label="筛选主题" onchange="filterIdeaTheme(this.value)">
      <option value="">全部主题</option>${themes.map((theme) => `<option${theme === ideaLibrary.theme ? " selected" : ""}>${esc(theme)}</option>`).join("")}</select>` : ""}
    ${browseLayout(mode)}<button class="btn sm" onclick="freeIdea()">${ic("pen")}记一笔</button>`);
  mountBrowseLayout(mode, list.length);
  if (!list.length) return `<div class="page ideas"><section class="brief"><h1 class="serif">${ideaLibrary.query || ideaLibrary.theme ? "没有找到匹配的灵感。" : "这里还没有灵感。"}</h1></section></div>`;
  return renderIdeas(list, ideaLibrary, "ideas");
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
  if (state.reader) state.reader.position = null;
  render(false);
  $(".browse-search input").focus({ preventScroll: true });
  scrollTo(0, 0);
}

function filterIdeaTheme(theme) {
  ideaLibrary.theme = theme;
  if (ideaLibrary.reader) ideaLibrary.reader.position = null;
  render(false);
  $(".browse-theme")?.focus({ preventScroll: true });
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
