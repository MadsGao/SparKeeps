// 灵感卡片与收藏页共用同一套操作。
const OP_THEMES = { amber: "琥珀", graphite: "石墨", ivory: "暖白", mist: "雾蓝", moss: "苔绿" }; // 只在分享图里使用
const opSize = (t) => t.length <= 12 ? "xl" : t.length <= 22 ? "lg" : "md";
const ideaLibrary = { query: "", tag: "", toolsOpen: false, writing: false, draft: "", saving: false };

function ideaTile(x) {
  // Some older selections include the player’s “定位原片” control on its own line.
  const excerpt = (x.quote || x.text || "").replace(/^\s*\d{1,3}:\d{2}(?::\d{2})?\s*·\s*定位原片[^\S\n]*$\n?/gm, "").trim() || x.quote || x.text;
  return `<div class="idea-tile-wrap" data-idea-id="${esc(x.id)}"><button type="button" class="idea-tile" id="excerpt-${esc(x.id)}" data-idea-id="${esc(x.id)}"
    aria-haspopup="dialog" onclick="openIdeaDetail(this.dataset.ideaId)"><span class="idea-tile-text">${esc(excerpt)}</span></button>
    ${ideaCommentButton(x, "ideas")}</div>`;
}

function openIdeaDetail(id, from = "ideas") {
  const idea = D.ideas.find(entry => entry.id === id);
  if (!idea) return;
  const sheet = openOverlay(`<button class="ibtn idea-detail-close" onclick="closeOverlay()" aria-label="关闭">${ic("x")}</button>
    ${ideaCard(idea, from, true, true)}`, "idea-detail");
  sheet.setAttribute("aria-label", "灵感详情");
  sheet.setAttribute("aria-modal", "true");
  watchIdeaThread(sheet, id);
}
function openIdeaComments(trigger) {
  openIdeaDetail(trigger.dataset.commentIdea, trigger.dataset.from);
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
  return `<div class="idea-comment" data-comment-id="${esc(comment.id || "legacy")}"><p>${esc(comment.text)}</p><time datetime="${date.toISOString()}">${esc(stamp)}</time></div>`;
}

function ideaComments(idea) {
  const comments = [...(idea.comments || [])];
  const legacy = !idea.lightCard && idea.quote && idea.text?.trim();
  if (legacy && !comments.some(comment => compactText(comment.text) === compactText(legacy))) {
    comments.push({ text: legacy, created: idea.created });
  }
  return comments;
}

const ideaCommentLabel = count => `查看 ${count} 条留言`;
const ideaCommentBadge = count => count > 99 ? "99+" : String(count);

function ideaCommentButton(idea, from) {
  const count = ideaComments(idea).length;
  return `<button type="button" class="ic-comment-count" id="idea-comments-${esc(from)}-${esc(idea.id)}"
    data-comment-idea="${esc(idea.id)}" data-from="${esc(from)}"
    ${count ? "" : "hidden"} aria-haspopup="dialog" onclick="openIdeaComments(this)" aria-label="${ideaCommentLabel(count)}"
    title="查看留言">${ic("comment")}<span>${ideaCommentBadge(count)}</span></button>`;
}

function ideaCommentThread(idea) {
  return `<section class="idea-thread" aria-label="我的留言">
    <div class="comment-reveal" inert><div class="comment-clip"><form class="iris-composer" onsubmit="event.preventDefault(); sendIdeaComment(this)">
      <div class="iris-input"><textarea rows="1" maxlength="30000" placeholder="写下你的想法…" aria-label="写留言" oninput="updateCommentInput(this)"></textarea>
      <button type="submit" disabled title="发送留言" aria-label="发送留言">${ic("right")}</button></div>
    </form></div></div><div class="idea-comments" aria-live="polite">${ideaComments(idea).map(ideaCommentRow).join("")}</div></section>`;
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
  input.form.querySelector("button").disabled = !input.value.trim() || input.readOnly || !!input.closest("[data-unavailable]");
}

// A reader owns a single, serial poll of the local projection. The bridge
// handles transport independently; never force a push or resolve a conflict here.
function watchIdeaThread(sheet, id) {
  const card = $(".icard", sheet);
  const input = $("textarea", card);
  const origin = location.hash;
  const controller = new AbortController();
  let timer, account;
  function stop() {
    clearTimeout(timer);
    controller.abort();
    observer.disconnect();
  }
  const observer = new MutationObserver(() => { if (!active()) stop(); });
  observer.observe($("#overlay"), {childList:true, attributes:true, attributeFilter:["inert","class"]});
  function active() {
    return !controller.signal.aborted && sheet.isConnected && location.hash === origin &&
      !sheet.closest("[inert]") && card === $("#overlay.on .idea-detail .icard") && card.dataset.ideaId === id;
  }
  function unavailable(reason) {
    stop();
    card.dataset.unavailable = "true";
    const note = document.createElement("p");
    note.setAttribute("role","status");
    note.textContent = reason + "，已保留当前内容，请先复制草稿。";
    $(".idea-thread",card).prepend(note);
    updateCommentInput(input);
  }
  async function check() {
    if (!active()) return stop();
    const revision = ideaRevision;
    const paused = () => document.hidden || input.readOnly || $("dialog[open],.confirm-armed");
    try {
      if (paused()) return;
      const profile = window.CloudAccount?.profileId?.();
      if (!profile) return;
      account ??= profile;
      if (account !== profile) return unavailable("账户已切换");
      const options = {cache:"no-store",signal:controller.signal};
      // The running preview scopes this endpoint by its page's profile header.
      const idea = D.ideas.find(row => row.id === id);
      const path = idea?.from ? "/ideas?content_id="+encodeURIComponent(idea.from) : "/ideas";
      const rows = await request(path,"GET",undefined,options);
      if (!active() || paused() || revision !== ideaRevision || profile !== window.CloudAccount?.profileId?.()) return;
      const current = rows.find(row => row.id === id);
      if (!current) return unavailable("这条观点已删除");
      const target = D.ideas.find(row => row.id === id);
      if (!target || target !== idea || !Array.isArray(current.comments)) return;
      const unique = new Map(Light.idea(current).comments.filter(c => c.idea_id === id && c.id).map(c=>[c.id,c]));
      const comments = [...unique.values()];
      if (JSON.stringify(target.comments) !== JSON.stringify(comments)) {
        target.comments = comments;
        ideaRevision++;
      }
      paintIdeaComments(target, sheet);
    } catch (error) {
      if (active() && [401,403,409].includes(error.status)) unavailable("账户已失效或切换");
    } finally {
      if (active()) timer = setTimeout(check, 2000);
    }
  }
  check();
}

function paintIdeaComments(idea, sheet, added) {
  const comments = ideaComments(idea), count = comments.length;
  for (const button of $$('[data-comment-idea="'+CSS.escape(idea.id)+'"]')) {
    button.hidden = !count;
    button.setAttribute("aria-label",ideaCommentLabel(count));
    $("span",button).textContent = ideaCommentBadge(count);
  }
  if (!sheet?.isConnected || sheet.closest("[inert]")) return;
  const list = $(".idea-comments",sheet);
  if (!list || $(".icard",sheet)?.dataset.ideaId !== idea.id) return;
  const top = sheet.scrollTop;
  const existing = new Map([...list.children].map(node=>[node.dataset.commentId,node]));
  let cursor = list.firstElementChild;
  for (const comment of comments) {
    const key = comment.id || "legacy";
    let node = existing.get(key);
    if (!node) {
      const template = document.createElement("template");
      template.innerHTML = ideaCommentRow(comment);
      node = template.content.firstElementChild;
      if (comment.id === added) node.classList.add("just-added");
    } else if ($("p",node).textContent !== comment.text) $("p",node).textContent = comment.text;
    existing.delete(key);
    if (node !== cursor) list.insertBefore(node,cursor);
    cursor = node.nextElementSibling;
  }
  for (const node of existing.values()) node.remove();
  if (sheet.scrollTop !== top) sheet.scrollTop = top;
}

function sendIdeaComment(form) {
  const input = form.querySelector("textarea");
  const text = input.value.trim();
  if (!text || input.readOnly || form.closest("[data-unavailable]")) return;
  const sheet = form.closest(".idea-detail");
  const profile = window.CloudAccount?.profileId?.();
  const id = form.closest(".icard").dataset.ideaId;
  input.readOnly = true;
  updateCommentInput(input);
  run(async () => {
    try {
      const comment = await request("/ideas/" + id + "/comments", "POST", { text });
      if (profile !== window.CloudAccount?.profileId?.() || comment.idea_id !== id) return;
      ideaRevision++;
      const idea = D.ideas.find(entry => entry.id === id);
      if (idea) {
        if (!idea.comments?.some(entry => entry.id === comment.id)) (idea.comments ??= []).unshift(comment);
        paintIdeaComments(idea, sheet, comment.id);
      }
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
      <header class="idea-origin">${sourceLink}
        <button class="confirm-control post-remove" type="button" onclick="deleteIdea('${x.id}')" title="删除灵感" aria-label="删除灵感">${ic("trash")}</button>
      </header>
      <small class="muted">${esc(dateText(x.created))}${x.anchor?.start!=null?' · '+mmss(x.anchor.start)+(x.anchor.end!=null?' – '+mmss(x.anchor.end):''):''}</small>
      ${x.lightCard && x.quote && x.text ? '<p>'+esc(x.text)+'</p>':''}
      <p class="idea-detail-excerpt">${esc(x.quote || x.text || "")}</p>
      <div class="idea-detail-actions" role="group" aria-label="灵感操作">
        <button class="ibtn sm comment-action" onclick="openCommentInput(this)" aria-expanded="false" title="评论" aria-label="评论">${ic("comment")}</button>
        <button class="ibtn sm" onclick="editIdea('${x.id}')" title="编辑灵感" aria-label="编辑灵感">${ic("pen")}</button>
        ${ideaBookmark(x)}
        <button class="ibtn sm share-action" onclick="openShare('${x.id}')" title="分享" aria-label="分享">${ic("share")}</button>
      </div>
      ${ideaCommentThread(x)}
    </article>`;
  }
  return `<article class="icard" data-idea-id="${esc(x.id)}">
    ${x.text ? `<p class="ic-text serif">${esc(x.text)}</p>` : ""}
    ${x.quote ? `<blockquote class="ic-quote">${esc(x.quote)}</blockquote>` : ""}
    <footer class="ic-foot">${sourceLink}
    ${ideaCommentButton(x, from)}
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

function mountBrowseLayout(mode) {
  for (const button of $$("#browse-layout [data-layout]")) {
    const active = button.dataset.layout === mode;
    button.classList.toggle("on", active);
    button.setAttribute("aria-pressed", active);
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

function updateIdeaEdges() {
  const list = $(".idea-journal .excerpt-list");
  if (!list) return;
  const { top, bottom, height } = list.getBoundingClientRect();
  const viewport = document.documentElement.clientHeight;
  const fade = distance => height > viewport && distance > 1 ? Math.min(distance / 24, 1) : 0;
  list.parentElement.style.setProperty("--edge-before", fade(-top));
  list.parentElement.style.setProperty("--edge-after", fade(bottom - viewport));
}

const ideaEdgeSize = new ResizeObserver(updateIdeaEdges);
function mountIdeaEdges() {
  ideaEdgeSize.disconnect();
  const list = $(".idea-journal .excerpt-list");
  if (!list) return;
  ideaEdgeSize.observe(list);
  updateIdeaEdges();
}
addEventListener("scroll", updateIdeaEdges, { passive: true });
addEventListener("resize", updateIdeaEdges);

function pageIdeas() {
  const tags = libraryTags();
  if (!tags.includes(ideaLibrary.tag)) ideaLibrary.tag = "";
  renderTop("");
  return `<div class="creator-feed idea-journal">
    <section class="subscription-timeline" aria-label="灵感摘录">
      <div class="idea-edge idea-edge-before" aria-hidden="true"></div>
      <div class="excerpt-list">${libraryResults()}</div>
      <div class="idea-edge idea-edge-after" aria-hidden="true"></div>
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
  reconcileIdeaRound(state, list);
  const mode = state.reader && list.length ? "immersive" : state.mode;
  $("#topbar .top-right").insertAdjacentHTML("afterbegin", `${browseSearch(state.query, placeholder)}${browseLayout(mode)}`);
  mountBrowseLayout(mode);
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
  roundOpening = null;
  state.reader = null;
  render(false);
  $(".browse-search input").focus({ preventScroll: true });
  scrollTo(0, 0);
}

function chooseBrowseLayout(mode) {
  roundOpening = null;
  const state = browseState();
  if (mode === "immersive") {
    closeFeedLayout();
    if (state === favoriteState.works) openWorkRound("favorites");
    else if (!state.reader) openIdeaReader();
    return;
  }
  if (state.reader && state.mode === mode) return closeIdeaReader();
  state.reader = null;
  state.mode = mode;
  S.set(state === ideaLibrary ? "iview" : `favorites-${route.arg === "ideas" ? "ideas" : "works"}-layout`, mode);
  render(false);
  $("#browse-layout summary").focus({ preventScroll: true });
  scrollTo(0, 0);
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
  return renderIdeaRound(state, list, from);
}

function reconcileIdeaRound(state, list) {
  const round = state.reader;
  if (!round) return;
  const available = new Set(list.map(x => x.id));
  for (const id of round.remaining) if (!available.has(id)) round.remaining.delete(id);
  if (available.has(round.id)) return;
  if (round.remaining.size) visitRound(round, drawRound(round));
  else {
    state.reader = null;
    toast("本轮已看完");
  }
}

function renderIdeaRound(state, list, from) {
  const round = state.reader;
  const idea = list.find(x => x.id === round.id);
  const disabled = round.remaining.size ? "" : "disabled";
  const label = state.mode === "list" ? "列表" : "瀑布流";
  return `<div class="page ${from === "ideas" ? "ideas" : "favorites"} idea-reader">
    <nav class="research-queue" aria-label="沉浸阅读">
      <button class="btn sm" data-reader-back onclick="closeIdeaReader()">${ic("back")}返回${label}</button>
      <span role="status">${roundStatus(round)}</span>
      <div><button class="btn sm" data-step="-1" ${disabled} onclick="stepIdeaReader(-1)">${ic("left")}上一条</button>
      <button class="btn sm" data-step="1" ${disabled} onclick="stepIdeaReader(1)">下一条${ic("right")}</button></div>
    </nav>${ideaCard(idea, from, true)}</div>`;
}

// Keep the toolbar still while the two cards crossfade. Detached cards are inert.
let ideaExit;
function showIdeaRound(direction, y = 0) {
  ideaExit?.remove();
  const old = $("#view .idea-reader .icard");
  if (old && !reduced) {
    const box = old.getBoundingClientRect();
    const ghost = ideaExit = document.createElement("div");
    ghost.inert = true;
    ghost.className = "idea-reader";
    Object.assign(ghost.style, {position:"fixed", top:box.top+"px", left:box.left+"px", width:box.width+"px", pointerEvents:"none"});
    const style = getComputedStyle(old);
    const frame = { opacity:style.opacity, transform:style.transform };
    old.getAnimations().forEach(animation => animation.cancel());
    old.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
    old.removeAttribute("data-idea-id");
    ghost.append(old);
    document.body.append(ghost);
    ghost.animate([frame, {opacity:0, transform:"translateX(" + (-direction*14) + "px)"}],
      {duration:120, easing:"ease-out", fill:"forwards"}).finished.then(() => ghost.remove());
  }
  render(false);
  scrollTo(0, y);
  const target = $("#view .idea-reader .icard") || $("#view");
  if (!reduced) target.animate([{opacity:0, transform:"translateX(" + (direction*14) + "px)"}, {opacity:1, transform:"none"}],
    {duration:190, easing:"ease-out"});
}

function openIdeaReader(id) {
  if (route.name !== "favorites" || route.arg !== "ideas") return;
  const state = favoriteState.ideas;
  const list = favoriteIdeas();
  const round = newRound(list);
  if (!round.remaining.size || (id && !round.remaining.has(id))) return toast("没有符合条件的灵感");
  round.position = { y: scrollY, id };
  visitRound(round, id || drawRound(round));
  state.reader = round;
  showIdeaRound(1);
  $("[data-reader-back]").focus({ preventScroll: true });
}

function closeIdeaReader() {
  const state = browseState();
  if (!state.reader) return;
  const { position } = state.reader;
  state.reader = null;
  showIdeaRound(-1, position.y);
  const trigger = position.id && $(`[data-idea-id="${CSS.escape(position.id)}"] button[aria-label="沉浸阅读"]`);
  (trigger || $("#browse-layout summary"))?.focus({ preventScroll: true });
}

function stepIdeaReader(direction) {
  const state = browseState();
  const round = state.reader;
  if (!round?.remaining.size) return;
  visitRound(round, drawRound(round));
  showIdeaRound(direction);
  ($(`[data-step="${direction}"]:enabled`) || $("[data-reader-back]")).focus({ preventScroll: true });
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
