// 时间线保留各博主已经翻过的页，详情返回时可直接还原原帖位置。
const subscriptions = new Map();
let subscriptionProfile;
let subscriptionFilter = "";
let subscriptionPlatform = "";
const expandedPosts = new Set(), openPostNotes = new Set(), postDrafts = new Map();
const removingPosts = new Set();

function subscriptionState(key) {
  if (subscriptionProfile !== desktopProfile) {
    subscriptions.clear();
    subscriptionProfile = desktopProfile;
  }
  if (!subscriptions.has(key)) subscriptions.set(key, { rows: [], snapshot: null, more: false, pending: null, cursor: null, arrivals: [], boundary: null });
  return subscriptions.get(key);
}
async function loadSubscriptionPage(key, append = false) {
  const state = subscriptionState(key);
  if (state.pending) return state.pending;
  if (state.snapshot !== null && (!append || !state.more)) return;
  const params = new URLSearchParams({ creator: key });
  const last = state.tail;
  if (append && last) {
    params.set("before", last.sort_time);
    params.set("after_id", last.id);
    params.set("snapshot", state.snapshot);
  }
  state.pending = request("/subscriptions?" + params).then(result => {
    const seen = new Set(state.rows.map(row => row.id));
    const added = result.items.filter(row => !seen.has(row.id) && !removedSubscriptions.has(row.id)).map(normalize);
    state.rows.push(...added);
    state.tail = result.items.at(-1);
    state.cursor ??= result.snapshot;
    state.more = result.more;
    state.snapshot = result.snapshot;
    return added;
  }).finally(() => { state.pending = null; });
  return state.pending;
}
function postComments(id) {
  return ideasOf(id).filter(note => note.kind === "idea" && !note.quote && !note.analysis_id && !note.work_turn_id);
}
async function loadPostNotes(id) {
  const notes = await request("/ideas?content_id="+encodeURIComponent(id));
  D.ideas = [...D.ideas.filter(note=>note.from!==id), ...notes.map(normalizeIdea)];
  for (const state of subscriptions.values()) {
    const row = state.rows.find(post=>post.id===id);
    if (row) row.comment_count = postComments(id).length;
  }
}
function postCommentThread(id, notes) {
  const draft = postDrafts.get(id) || "";
  const rows = [...notes].sort((a, b) => b.created - a.created);
  return `<form class="note-composer" onsubmit="event.preventDefault();savePostComment('${id}',this)">
    <div class="note-input">
      <textarea rows="1" aria-label="我的评论" placeholder="写下你的想法…" name="text" required maxlength="30000" oninput="postDrafts.set('${id}',this.value);updateCommentInput(this)">${esc(draft)}</textarea>
      <button type="submit" title="发送评论" aria-label="发送评论" ${draft.trim() ? "" : "disabled"}>${ic("right")}</button>
    </div>
  </form>
  <div class="post-comment-list" aria-live="polite">${rows.map(note => `
    <div class="post-comment">
      <span class="post-comment-avatar" aria-hidden="true">我</span>
      <div>
        <div class="post-comment-meta"><strong>我</strong><time datetime="${new Date(note.created * 1000).toISOString()}">${esc(feedTime(note.created))}</time></div>
        <p>${esc(note.text)}</p>
        <div class="post-comment-actions"><button type="button" onclick="editIdea('${note.id}')">编辑</button><button type="button" onclick="deleteIdea('${note.id}')">删除</button></div>
      </div>
    </div>`).join("")}</div>`;
}
const postCharacters = new Intl.Segmenter("zh", {granularity: "grapheme"});

function postText(f) {
  const body = (f.post_body || f.body || "").trim() || (f.post_description || f.description || "").trim();
  const title = (f.title || "").trim();
  return { body, title: title !== "X 帖子" && !body.startsWith(title) ? title : "" };
}

function postCopy(f, disclosure = false, article = timelineArticle(f)) {
  const post = isReaderPost(f) && !article;
  if (article?.speech) f = { id: f.id, post_body: article.speech };
  const { body, title } = post ? postText(f) : {
    body: f.kind === "video" ? videoCaption(f, true) : (f.post_body || f.post_description || "").trim(),
    title: (f.title || "").trim(),
  };
  const hasHeading = title && body && !body.startsWith(title);
  const full = hasHeading ? title + "\n" + body : body || title;
  if (!full) return {html: "", long: false, folded: false};
  const chars = Array.from(postCharacters.segment(full), part => part.segment);
  const long = chars.length > 280 || full.split("\n").length > 6;
  const folded = long && !expandedPosts.has(f.id);
  const visible = long && (folded || disclosure) ? chars.slice(0,280).join("").split("\n").slice(0,6).join("\n").trimEnd() : full;
  if (disclosure && long) {
    // Keep the preview's text nodes in place, including when the cut falls inside the title.
    const split = (text, cut) => esc(text.slice(0, cut)) +
      (cut < text.length ? `<span class="post-rest">${esc(text.slice(cut))}</span>` : "");
    const html = hasHeading
      ? `<h3>${split(title, visible.length)}</h3><p>${split(body, Math.max(0, visible.length - title.length - 1))}</p>`
      : `<p>${split(full, visible.length)}</p>`;
    return {html, long, folded, animated: true};
  }
  const html = hasHeading ? `<h3>${esc(visible.slice(0,title.length))}</h3><p>${esc(visible.slice(title.length).trimStart())}</p>` : `<p>${esc(visible)}</p>`;
  return {html, long, folded};
}

let activePostPlayer = null;
const postCoverSizes = new Map();

function postMedia(f, image) {
  const size = postCoverSizes.get(image);
  const frame = size ? `class="post-preview${size.width < size.height ? " portrait" : ""}" style="--ratio:${size.width}/${size.height}"` : 'class="post-preview"';
  const img = image ? `<img loading="lazy" src="${esc(image)}" alt="" ${f.kind !== "video" ? 'onload="sizePostMedia(this,this.naturalWidth,this.naturalHeight)"' : ""}>` : "";
  if (f.kind !== "video") return img ? `<div ${frame}>${img}</div>` : "";
  return `<div class="post-preview" style="--desktop-player-ratio:${window.onlinePlayer.stageRatio}" data-player-id="${esc(f.id)}">
    <button class="post-play" onclick="playPost(this)" aria-label="播放视频">${img}<span>${ic("play")}</span></button></div>`;
}
function sizePostMedia(element, width, height) {
  const box = element.closest(".post-preview");
  if (!box || !width || !height) return;
  postCoverSizes.set(element.getAttribute("src"), {width, height});
  box.style.setProperty("--ratio", width + " / " + height);
  box.classList.toggle("portrait",height > width);
}
async function playPost(button) {
  const box = button.parentElement, id = box.dataset.playerId;
  if (button.disabled || box.stopEmbed || box.querySelector("video")) return;
  if (activePostPlayer && activePostPlayer !== box) {
    activePostPlayer.stopEmbed?.();
    activePostPlayer.querySelector("video")?.pause();
    const oldButton = activePostPlayer.querySelector("button");
    oldButton.disabled = false;
    oldButton.inert = false;
    oldButton.querySelector("span").innerHTML = ic("play");
    activePostPlayer.querySelector("video")?.remove();
  }
  activePostPlayer = box;
  const current = () => box.isConnected && activePostPlayer === box && box.requestToken === token;
  const token = box.requestToken = Symbol();
  const hadFocus = document.activeElement === button;
  button.disabled = true;
  const loading = setTimeout(() => {
    if (current()) button.setAttribute("aria-busy", "true");
  }, 350);
  try {
    const projected = box.closest(".creator-feed") ? subscriptionState(subscriptionFilter).rows.find(row => row.id === id) : null;
    const stored = Light.feedEntry(id) || await request("/contents/" + id);
    const work = stored.platform === "cloud" && projected?.cloudMember
      ? {...stored, platform: projected.platform, url: stored.url || projected.url, external_id: null}
      : stored;
    if (!current()) return;
    const settings = D.settings?.video || await request("/settings/video").catch(() => null);
    if (!current()) return;
    if ((work.cloudFeedId && !work.cloudMember) || settings?.playback_mode !== "local") {
      const host = document.createElement("div");
      host.style.cssText = "position:absolute;inset:0;background:black";
      box.append(host);
      const focusPlayback = hadFocus && [button, document.body].includes(document.activeElement);
      const embed = window.onlinePlayer.mount(host, work, { autoplay: true });
      if (!embed) {
        host.remove();
        return toast("暂不支持在线播放，可重试或到详情下载", {
          label: "打开详情", run: () => { if (current()) location.hash = "#/research/" + encodeURIComponent(id); }
        });
      }
      button.hidden = button.inert = true;
      button.style.display = "none";
      if (focusPlayback) embed.focus();
      const recovery = box.closest(".stream-post")?.querySelector(".post-play-recovery");
      if (recovery) {
        recovery.hidden = false;
        recovery.querySelector("a").href = window.onlinePlayer.describe(work).original;
        recovery.querySelector("button").onclick = () => {
          box.stopEmbed();
          button.focus({preventScroll: true});
          playPost(button);
        };
      }
      const observer = new MutationObserver(() => { if (!current()) box.stopEmbed?.(); });
      observer.observe(document.body, {childList:true, subtree:true});
      box.stopEmbed = () => {
        observer.disconnect();
        embed.destroy();
        host.remove();
        button.style.display = "";
        button.hidden = button.inert = false;
        if (recovery) recovery.hidden = true;
        box.stopEmbed = null;
      };
      return;
    }
    if (!work.media) {
      toast("尚未下载，请在详情右侧下载后播放");
      location.hash = "#/research/" + encodeURIComponent(id);
      return;
    }
    const video = document.createElement("video");
    video.controls = true;
    video.playsInline = true;
    const reveal = () => {
      if (!current() || !video.isConnected || video.classList.contains("ready")) return;
      const focusPlayback = hadFocus && [button, document.body].includes(document.activeElement);
      button.inert = true;
      video.classList.add("ready");
      if (focusPlayback) video.focus({preventScroll: true});
    };
    if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(reveal);
    video.onloadeddata = reveal;
    video.onerror = () => {
      video.remove();
      button.inert = false;
      if (current()) toast("视频加载失败，请重试");
    };
    box.append(video);
    video.src = "/api/v1/contents/" + id + "/media";
    await video.play().catch(() => {
      if (video.readyState >= 2) reveal();
      else video.addEventListener("loadeddata", reveal, {once: true});
    });
  } catch (error) {
    if (current()) toast(error.message);
  } finally {
    clearTimeout(loading);
    if (box.requestToken === token) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }
}
function postPublishedTime(value) {
  const published = String(value ?? "").trim();
  if (!published) return "";
  if (/^\d{10}$/.test(published)) return feedTime(Number(published));
  if (/^\d{13}$/.test(published)) return feedTime(Number(published) / 1000);
  const day = /^\d{8}$/.test(published) ? published.replace(/^(\d{4})(\d{2})(\d{2})$/, "$1-$2-$3") : published;
  if (/^\d{4}-\d{2}-\d{2}$/.test(day)) {
    const date = new Date(day + "T00:00:00");
    return Number.isFinite(date.getTime()) ? date.toLocaleDateString("zh-CN", {month: "numeric", day: "numeric"}) : "";
  }
  const time = Date.parse(published);
  return Number.isFinite(time) ? feedTime(time / 1000) : "";
}

function xPostPublishedAt(post) {
  if (post.platform !== "x") return "";
  const id = post.url?.match(/^https:\/\/(?:www\.)?(?:x|twitter)\.com\/[^/?#]+\/status\/(\d{15,19})(?=[/?#]|$)/i)?.[1];
  if (!id) return "";
  // X Snowflake IDs store milliseconds since the service epoch in the upper bits.
  const timestamp = Number(BigInt(id) >> 22n) + 1288834974657;
  return timestamp <= Date.now() ? timestamp / 1000 : "";
}

function postSpeech(f, from, article, detail) {
  if (article && !article.speech && !article.unavailable) return "";
  const id = f.id;
  const post = isReaderPost(f) && !article;
  const copy = postCopy(f, post || from === "today" || from === "history", article);
  if (!copy.html) return "";
  const copyId = copy.animated ? `post-copy-${from}-${id}` : "";
  return `${copy.animated ? '<div class="post-reading">' : ""}
    <a class="post-link${copy.animated ? " post-disclosure" : ""}${copy.folded ? " folded" : ""}" ${copyId ? `id="${copyId}"` : ""} href="${esc(detail)}" onclick="postQueue('${from}')">${copy.html}</a>
    ${copy.long ? `<button type="button" class="post-expand" ${copyId ? `aria-controls="${copyId}" onmousedown="event.preventDefault()"` : ""} aria-expanded="${!copy.folded}" onclick="togglePostText('${id}',this)">${copy.animated || copy.folded ? "显示更多" : "收起"}</button>` : ""}
    ${copy.animated ? `<div class="post-fold-track">
      <button type="button" class="post-fold" title="收起正文" aria-label="收起正文" aria-controls="${copyId}" inert
        onmousedown="event.preventDefault()" onclick="togglePostText('${id}',this)">${ic("chevron")}<span aria-hidden="true">收起</span></button>
    </div></div>` : ""}
    `;
}

function postCard(f, from) {
  const author = cr(f.c), id = f.id, notes = postComments(id);
  const count = from === "creators" ? f.comment_count : notes.length;
  const article = timelineArticle(f);
  const post = isReaderPost(f) && !article;
  const detail = article?.speech ? researchHref(id, from) + "&part=post"
    : article?.id ? articleHref(article.id, from, id) : researchHref(id, from);
  const image = f.cover || f.preview_image;
  const published = postPublishedTime(f.published) || feedTime(xPostPublishedAt(f));
  const discovery = from === "creators" ? feedTime(f.discovered) : "";
  const pending = pendingWithoutAuthor(f, author);
  const timeText = published || (discovery ? "发现于 " + discovery : post && f.ago ? "收录于 " + f.ago : pending ? f.ago : "");
  const platformIcon = pfIcon(author.pf);
  const byline = `<b>${esc(pending ? author.pf : author.name?.trim() || (post ? "未知作者" : author.pf))}</b>${platformIcon}`;
  const meta = [author.name && !platformIcon ? author.pf : "", timeText].filter(Boolean).join(" · ");
  const removable = ["today", "history", "creators"].includes(from) && contentDeletePath(f);
  return `<article class="stream-post${post ? " text-post" : ""}" data-feed-id="${id}">
    ${pending ? "" : avatar(author, post)}
    <div class="post-content"><header>${f.creator_id ? `<a href="#/creators/${encodeURIComponent(f.creator_id)}">${byline}</a>` : `<span>${byline}</span>`}${meta ? `<small>${esc(meta)}</small>` : ""}</header>
    ${removable ? `<button class="confirm-control post-remove" type="button" aria-label="删除原素材" title="删除原素材"
      aria-haspopup="dialog" onclick="confirmPostRemoval(this)">${ic("trash")}</button>` : ""}
    ${postSpeech(f, from, article, detail)}
    ${!article ? postMedia(f,image) : article.unavailable ? "" : articleCard(article, from, id)}
    <footer>${f.cloudFeedId && !f.cloudMember ? "" : `<button class="btn sm ghost" onclick="togglePostNotes('${id}',this)" aria-expanded="${openPostNotes.has(id)}">${ic("pen")}评论${count ? " · "+count : ""}</button>`}
    <button class="btn sm ghost" onclick="contentAction('${id}','favorite',this)" aria-pressed="${Boolean(f.favorite)}">${ic(f.favorite ? "bookmarkOn" : "bookmark")}${f.cloudFeedId ? (f.favorite ? "已加书签" : "书签") : (f.favorite ? "已收藏" : "收藏")}</button>
    <a class="btn sm ghost post-detail" href="${esc(detail)}" onclick="postQueue('${from}')">${ic("external")}查看详情</a></footer>
    ${f.kind === "video" ? `<details class="rp-online-actions post-play-recovery" hidden>
      <summary>播放遇到问题？</summary>
      <button type="button">重试播放</button>
      <a target="_blank" rel="noreferrer">打开平台原帖 ↗</a>
    </details>` : ""}
    ${f.cloudFeedId && !f.cloudMember ? "" : `<section class="post-notes post-comments" aria-label="我的评论" ${openPostNotes.has(id) ? "" : "inert"}><div class="post-comments-clip"><div class="post-comments-body">${postCommentThread(id, notes)}</div></div></section>`}</div>
  </article>`;
}
function contentDeletePath(work) {
  if (work?.creator_id && work.subscription_verified) return "/subscriptions/posts/" + work.id;
  if (work?.kind === "video" || work?.is_article) return "/contents/" + work.id;
  return null;
}

function forgetDeletedContent(id) {
  removedSubscriptions.add(id);
  for (const state of subscriptions.values()) {
    if (state.boundary === id) state.boundary = state.rows[state.rows.findIndex(row => row.id === id)+1]?.id;
    state.rows = state.rows.filter(post => post.id !== id);
    state.arrivals = state.arrivals.filter(post => post.id !== id);
    if (state.rows[0]?.id === state.boundary) state.boundary = null;
  }
  for (const key of ["feed", "history", "contents", "favoriteWorks", "recent"]) D[key] = D[key].filter(post => post.id !== id);
  if (D.pendingSearch) D.pendingSearch.rows = D.pendingSearch.rows.filter(post => post.id !== id);
  delete D.details[id];
  postDrafts.delete(id);
  expandedPosts.delete(id);
  openPostNotes.delete(id);
  researchQueue = researchQueue.filter(entry => entry !== id);
}

function confirmPostRemoval(trigger) {
  const row = trigger.closest(".stream-post");
  const id = row.dataset.feedId;
  const work = item(id);
  const path = contentDeletePath(work);
  if (!path || removingPosts.has(id) || $(".post-delete-dialog[open]")) return;

  const dialog = document.createElement("dialog");
  dialog.className = "post-delete-dialog";
  dialog.setAttribute("aria-labelledby", "post-delete-title");
  dialog.setAttribute("aria-describedby", "post-delete-description");
  dialog.innerHTML = `<form>
    <h2 id="post-delete-title">删除原素材？</h2>
    <p id="post-delete-description">将从灵感库删除「${esc(workTitle(work.title))}」。内容库、历史、收藏和博主时间线中的这条素材也会移除。</p>
    <p class="post-delete-error" role="alert" hidden></p>
    <footer><button type="button" class="btn" autofocus>取消</button><button type="submit" class="btn post-delete-submit">删除原素材</button></footer>
  </form>`;
  document.body.append(dialog);
  const cancel = $('button[type="button"]', dialog);
  const submit = $('button[type="submit"]', dialog);
  dialog.addEventListener("keydown", event => event.stopPropagation());
  dialog.addEventListener("cancel", event => {
    if (removingPosts.has(id)) event.preventDefault();
  });
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    dialog.remove();
    if (!removingPosts.has(id)) focusControl(trigger);
  }, { once: true });
  $("form", dialog).addEventListener("submit", async event => {
    event.preventDefault();
    if (removingPosts.has(id)) return;
    removingPosts.add(id);
    cancel.disabled = submit.disabled = trigger.disabled = true;
    const error = $(".post-delete-error", dialog);
    error.hidden = true;
    try {
      const receipt=await request(path.startsWith("/contents/") ? path+"?undo=true" : path, "DELETE");
      dialog.undo=receipt?.undo;
    } catch (failure) {
      error.textContent = `删除失败。${failure instanceof SyntaxError ? "请稍后重试。" : failure.message}`;
      error.hidden = false;
      removingPosts.delete(id);
      cancel.disabled = submit.disabled = trigger.disabled = false;
      submit.focus();
      return;
    }
    forgetDeletedContent(id);
    dialog.close();
    try {
      await finishPostRemoval(id, row, dialog.undo);
    } finally {
      removingPosts.delete(id);
    }
  });
  dialog.showModal();
}

async function finishPostRemoval(id, row, undo) {
  const origin = location.hash;
  if (!row.isConnected) row = $(`.stream-post[data-feed-id="${CSS.escape(id)}"]`);
  const nextId = (row?.nextElementSibling || row?.previousElementSibling)?.dataset.feedId;
  if (row) {
    row.inert = true;
    $("video", row)?.pause();
    row.style.maxHeight = `${row.getBoundingClientRect().height}px`;
    row.classList.add("post-removing");
    await Promise.allSettled(row.getAnimations().map(animation => animation.finished));
    row.remove();
  }
  if (origin === location.hash) {
    const active = document.activeElement;
    await run(refreshPage);
    if (origin === location.hash && (active === document.body || !active.isConnected)) {
      const next = nextId && $(`.stream-post[data-feed-id="${CSS.escape(nextId)}"]`);
      const target = next?.querySelector(".post-remove, .post-link, .timeline-article") || $(".feed-view-switch .on, .subscription-trigger, #view");
      if (target?.id === "view") target.tabIndex = -1;
      target?.focus({ preventScroll: true });
    }
  }
  toast("已删除原素材", undo ? {label:"恢复作品",run:()=>run(async()=>{
    await request("/library/recover/"+encodeURIComponent(undo),"POST");
    await refreshPage();
  })} : undefined);
}
function postQueue(from) {
  const rows = from === "creators" ? subscriptionState(subscriptionFilter).rows : from === "favorites" ? favoriteWorks() : todayFeed();
  researchQueue = rows.map(f => f.id);
}
function postStream(rows, from) {
  return `<div class="post-stream">${rows.map(f => postCard(f, from)).join("")}</div>`;
}
function togglePostText(id, button) {
  const expanded = !expandedPosts.has(id);
  if (expanded) expandedPosts.add(id); else expandedPosts.delete(id);
  const row = button.closest("article");
  const side = row.querySelector(".post-fold");
  if (side) return animatePostText(row, side, expanded);
  const data = route.name === "creators" ? subscriptionState(subscriptionFilter).rows : route.name === "favorites" ? favoriteWorks() : todayFeed();
  const f = data.find(post => post.id === id);
  const copy = postCopy(f);
  const link = row.querySelector(".post-link");
  link.innerHTML = copy.html;
  link.classList.toggle("folded",copy.folded);
  button.textContent = expanded ? "收起" : "显示更多";
  button.setAttribute("aria-expanded",expanded);
}
const postMotions = new WeakMap();

// The same control travels beside the copy and widens in the space below it.
function positionPostFold(track) {
  const side = track.querySelector(".post-fold");
  const link = track.parentElement.querySelector(".post-disclosure");
  const box = track.getBoundingClientRect();
  if (side.inert && (box.top >= innerHeight || box.bottom <= 100)) return;
  const limit = innerHeight - parseFloat(getComputedStyle(side).bottom);
  const distance = box.bottom - limit;
  const docked = distance <= (side.classList.contains("docked") ? 6 : 0);
  let show = docked;
  if (!show && box.top < 0) {
    const preview = document.createRange();
    preview.selectNodeContents(link);
    preview.setEndBefore(link.querySelector(".post-rest"));
    show = preview.getBoundingClientRect().bottom <= (side.inert ? 0 : 40);
  }
  // Reverse a little before the last line reaches the button. If a fast
  // fling skips the transition, never let the label expand over the text.
  side.classList.toggle("docked", docked);
  const clearance = Math.max(0, Math.min(1, (16 - distance) / 6));
  if (side.style.getPropertyValue("--post-clearance") !== String(clearance)) {
    side.style.setProperty("--post-clearance", clearance);
  }
  show = show && box.bottom > (side.inert ? 120 : 100) && box.top < limit;
  if (show === !side.inert) return;
  if (!show && document.activeElement === side) link.focus({preventScroll:true});
  side.inert = !show;
}
function updatePostFolds() {
  const expanded = '#view .post-expand[aria-expanded="true"] + .post-fold-track';
  for (const track of document.querySelectorAll(expanded)) {
    if (!track.closest("[inert]") && !postMotions.has(track.closest(".stream-post"))) positionPostFold(track);
  }
}
window.addEventListener("scroll", updatePostFolds, {passive:true});
window.addEventListener("resize", updatePostFolds);

document.addEventListener("keydown", event => {
  if (event.key !== "Tab" || event.shiftKey || !event.target.matches(".text-post .post-disclosure")) return;
  const row = event.target.closest(".text-post");
  const expand = row.querySelector(".post-expand");
  const side = row.querySelector(".post-fold");
  if (expand.getAttribute("aria-expanded") !== "true" || !side.inert || postMotions.has(row)) return;
  // Tab advances past the expanded copy just as it would past a long link.
  const track = side.parentElement;
  const bottom = innerHeight - parseFloat(getComputedStyle(side).bottom);
  scrollBy({top: Math.max(0, track.getBoundingClientRect().bottom - bottom + 8), behavior: "instant"});
  positionPostFold(track);
  if (!side.inert) {
    event.preventDefault();
    side.focus({preventScroll: true});
  }
});

function animatePostText(row, side, expanded) {
  const link = row.querySelector(".post-link");
  const end = row.querySelector(".post-expand");
  const previous = postMotions.get(row);
  if (previous) cancelAnimationFrame(previous.frame);
  const start = link.getBoundingClientRect().height;
  const fade = previous?.fade ?? (expanded ? .22 : 1);
  const top = row.getBoundingClientRect().top;
  const motion = {fade};
  postMotions.set(row, motion);

  end.setAttribute("aria-expanded", expanded);
  side.inert = true;
  link.classList.add("animating");
  (expanded ? link : end).focus({preventScroll: true});

  // Measure at the current line width. Only hide the suffix once the clip reaches it.
  function measure() {
    link.style.height = "";
    link.classList.toggle("folded", !expanded);
    const height = link.getBoundingClientRect().height;
    link.classList.remove("folded");
    return height;
  }
  let width = link.clientWidth;
  let target = measure();
  const started = performance.now();
  const duration = expanded ? 260 : 220;
  function draw(now) {
    if (!row.isConnected) return;
    if (width !== link.clientWidth) {
      width = link.clientWidth;
      target = measure();
    }
    const time = reduced ? 1 : Math.min(1, Math.max(0, now - started) / duration);
    const progress = 1 - (1 - time) ** 3;
    motion.fade = fade + ((expanded ? 1 : .22) - fade) * progress;
    if (time < 1) {
      link.style.height = start + (target - start) * progress + "px";
      link.style.setProperty("--post-edge", motion.fade);
      motion.frame = requestAnimationFrame(draw);
    } else {
      link.classList.toggle("folded", !expanded);
      link.style.height = "";
      link.style.removeProperty("--post-edge");
      link.classList.remove("animating");
      postMotions.delete(row);
      if (expanded) positionPostFold(side.parentElement);
    }

    // Follow this post back into view, even when the document itself is shrinking.
    if (!expanded && !row.closest("[inert]")) {
      const rect = row.getBoundingClientRect();
      const previewBottom = link.getBoundingClientRect().top - rect.top + target + end.offsetHeight + 24;
      const readingEdge = parseFloat(getComputedStyle(end).scrollMarginTop) || 16;
      const destination = row.matches(".text-post")
        ? Math.max(readingEdge, Math.min(top, innerHeight - previewBottom))
        : Math.min(top < 0 ? 16 : top, innerHeight - previewBottom);
      const delta = rect.top - (top + (destination - top) * progress);
      if (Math.abs(delta) >= .5) scrollBy({top: delta, behavior: "instant"});
    }
  }
  draw(started);
}

function togglePostNotes(id, button) {
  const notes = button.closest("article").querySelector(".post-notes");
  const opening = notes.inert;
  if (opening) openPostNotes.add(id);
  else {
    openPostNotes.delete(id);
    if (notes.contains(document.activeElement)) button.focus({preventScroll:true});
  }
  notes.inert = !opening;
  button.setAttribute("aria-expanded", opening);
  if (opening) {
    const input = notes.querySelector("textarea");
    updateCommentInput(input);
    input.focus({preventScroll:true});
    if (route.name === "creators") run(async () => {
      await loadPostNotes(id);
      if (!notes.isConnected || notes.inert) return;
      const list = notes.querySelector(".post-comment-list");
      const fresh = document.createElement("template");
      fresh.innerHTML = postCommentThread(id, postComments(id));
      list.replaceWith(fresh.content.querySelector(".post-comment-list"));
    });
  }
}
function savePostComment(id, form) {
  const input = form.elements.text;
  const text = input.value.trim(), button = form.querySelector("button");
  if (!text || button.disabled) return;
  const post = form.closest(".text-post");
  const restoreFocus = post && form.contains(document.activeElement);
  const origin = location.hash;
  input.readOnly = true;
  button.disabled = true;
  run(async () => {
    try {
      await request("/ideas","POST",{content_id:id,text});
      postDrafts.delete(id);
      input.value = "";
      await refreshPage();
      if (post) {
        if (restoreFocus && origin === location.hash && document.activeElement === document.body) {
          $(`#view .text-post[data-feed-id="${CSS.escape(id)}"] .note-composer textarea`)?.focus({preventScroll:true});
        }
        toast("已发送评论");
      }
    } finally {
      input.readOnly = false;
      if (form.classList.contains("note-composer")) updateCommentInput(input);
      else button.disabled = false;
    }
  });
}
function selectSubscriptionPlatform(button) {
  filterSubscriptionNames(button);
  if (button.hasAttribute("aria-controls")) return toggleSubscriptionIssues(button);
  const alert = $("#view .subscription-alert");
  if (!alert.inert) {
    positionIssueSource(alert);
    alert.source = null;
    syncSubscriptionNotices(true);
  }
}

function filterSubscriptionNames(button) {
  if (subscriptionPlatform === button.dataset.platform) return;
  subscriptionPlatform = button.dataset.platform;
  const track = button.parentElement;
  const names = track.nextElementSibling;
  const rows = [...names.querySelectorAll("[data-creator-platform]")];
  const height = names.getBoundingClientRect().height;
  const positions = new Map(rows.filter(row => !row.hidden).map(row => [row, row.getBoundingClientRect().top]));
  names.getAnimations({subtree: true}).forEach(animation => animation.cancel());
  $$("[data-platform]",track).forEach((tab, index) => {
    tab.setAttribute("aria-pressed", tab === button);
    if (tab === button) track.style.setProperty("--selected", index);
  });
  for (const row of rows) {
    row.hidden = Boolean(subscriptionPlatform && row.dataset.creatorPlatform !== subscriptionPlatform);
  }
  names.scrollTop = 0;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const timing = {duration: 220, easing: "cubic-bezier(.2,.8,.25,1)"};
  const targetHeight = names.getBoundingClientRect().height;
  if (height !== targetHeight) names.animate([{height: height + "px"}, {height: targetHeight + "px"}], timing);
  for (const row of rows.filter(row => !row.hidden)) {
    const offset = positions.has(row) ? positions.get(row) - row.getBoundingClientRect().top : 4;
    row.animate([{transform: `translateY(${offset}px)`, opacity: positions.has(row) ? 1 : 0},
      {transform: "none", opacity: 1}], timing);
  }
}

function closeSubscriptionMenu(focusTrigger = false) {
  const trigger = document.querySelector(".subscription-trigger[aria-expanded=true]");
  if (!trigger) return;
  if (trigger.closest(".excerpt-tools")) ideaLibrary.toolsOpen = false;
  trigger.setAttribute("aria-expanded", "false");
  if (focusTrigger) trigger.focus({preventScroll:true});
}
document.addEventListener("pointerdown", event => {
  if (!event.target.closest(".subscription-panel,.subscription-alert")) closeSubscriptionMenu();
});
document.addEventListener("keydown", event => {
  if (!event.target.closest(".subscription-panel")) return;
  const alert = $("#view .subscription-alert");
  if (event.key === "Escape") {
    if (alert?.source) dismissSubscriptionIssues();
    else closeSubscriptionMenu(true);
  } else if (event.key === "Tab" && !event.shiftKey && alert?.source === event.target && alert.tabIntoIssues) {
    // The panel precedes the filters in document order. Route only the first
    // Tab after opening so returning to this filter never traps keyboard users.
    alert.tabIntoIssues = false;
    event.preventDefault();
    $("[aria-controls=subscription-issues]",alert).focus({preventScroll:true});
  }
});

function subscriptionPanel(creators = D.creators, cloud = false) {
  const platforms = [...new Set(creators.map(c => c.platform))];
  if (!platforms.includes(subscriptionPlatform)) subscriptionPlatform = "";
  const rows = subscriptionState("").rows;
  return `<aside class="subscription-panel" aria-label="博主订阅">
    <button class="subscription-trigger btn sm" aria-expanded="false" aria-controls="subscription-controls"
      onclick="this.setAttribute('aria-expanded',this.getAttribute('aria-expanded')!=='true')">${ic("users")}订阅</button>
    <div id="subscription-controls">
      <div class="subscription-platforms" style="--slots:${platforms.length + 1};--selected:${platforms.indexOf(subscriptionPlatform) + 1}" role="group" aria-label="按平台筛选博主">
        ${["", ...platforms].map(key => `<button type="button" data-platform="${esc(key)}" onclick="selectSubscriptionPlatform(this)"
          aria-label="${esc(PLATFORM[key] || "全部平台")}" title="${esc(PLATFORM[key] || "全部平台")}" aria-pressed="${key === subscriptionPlatform}">${key ? pfIcon(PLATFORM[key]) : ic("layers")}</button>`).join("")}
      </div>
      <nav class="subscription-names" aria-label="订阅名单" onclick="if(event.target.closest('a'))closeSubscriptionMenu()">
        <a href="#/creators" ${!subscriptionFilter ? 'aria-current="page"' : ''}>${ic("layers")}全部动态</a>
        ${creators.map(c => {
          const work = rows.find(row => row.creator_id === c.id);
          const photo = c.avatar || (work && cr(work.c).avatar);
          return `<div class="local-person" data-creator-platform="${esc(c.platform)}" ${subscriptionPlatform && c.platform!==subscriptionPlatform?"hidden":""}><a href="#/creators/${encodeURIComponent(c.id)}"
            ${subscriptionFilter === c.id ? 'aria-current="page"' : ''}>
            ${avatar({name:c.name, hue:210, avatar:photo})}<span>${esc(c.name)}</span></a>${Light.pauseButton(c,!cloud,true)}</div>`;
        }).join("")}
      </nav>
      ${cloud ? "" : `<details class="subscription-add" ontoggle="if(this.open)this.querySelector('input').focus({preventScroll:true})">
        <summary><span aria-hidden="true">＋</span>新增订阅</summary>
        <form class="add-creator" onsubmit="event.preventDefault();addCreator(this)">
          <label class="input"><input required name="url" aria-label="博主主页链接" placeholder="粘贴博主主页链接"></label>
          <button class="btn sm primary" type="submit">添加</button>
        </form>
      </details>`}
    </div></aside>`;
}
function setMembershipOpen(trigger, open) {
  trigger.setAttribute("aria-expanded", String(open));
  trigger.nextElementSibling.inert = !open;
}
document.addEventListener("click", event => {
  const trigger = document.querySelector(".creator-membership [aria-expanded=true]");
  if (trigger && !trigger.parentElement.contains(event.target)) setMembershipOpen(trigger, false);
});
document.addEventListener("keydown", event => {
  const trigger = document.querySelector(".creator-membership [aria-expanded=true]");
  if (event.key === "Escape" && trigger) {
    setMembershipOpen(trigger, false);
    trigger.focus();
  }
});
function unsubscribeCreator(button, id) {
  button.disabled = true;
  const trigger = button.previousElementSibling;
  button.textContent = "正在取消…";
  run(async () => {
    try {
      await request("/creators/" + encodeURIComponent(id), "DELETE");
      subscriptions.clear();
      D.creators = D.creators.filter(c => c.id !== id);
      setMembershipOpen(trigger, false);
      trigger.disabled = true;
      trigger.textContent = "已取消订阅";
      const profile = button.closest(".creator-profile");
      if (profile.isConnected && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
        await profile.animate([{opacity: 1}, {opacity: 0, transform: "translateY(-5px)"}],
          {duration: 180, easing: "ease-in", fill: "forwards"}).finished;
      }
      if (route.name === "creators" && route.arg === id) location.hash = "#/creators";
      toast("已取消订阅");
    } finally { button.disabled = false; button.textContent = "取消订阅"; }
  });
}
function creatorProfile(c, rows, cloud) {
  const platform = PLATFORM[c.platform] || c.platform;
  const covers = [...new Set(rows.map(post => post.cover || post.preview_image).filter(Boolean))].slice(0, 3);
  return `<header class="creator-profile">
    <div class="creator-cover" aria-hidden="true"><div class="creator-prints">
      ${covers.map(url => `<img src="${esc(url)}" alt="">`).join("")}
    </div></div>
    <div class="creator-identity">
      <div class="creator-portrait-row">${avatar({name:c.name, hue:210, avatar:c.avatar})}
        <div class="creator-actions">${Light.pauseButton(c,!cloud)}
          ${c.url ? `<a class="btn sm creator-origin" href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${pfIcon(platform)}${esc(platform)}主页</a>` : ""}
          ${cloud ? "" : `<div class="creator-membership">
            <button type="button" class="btn sm" aria-expanded="false" aria-controls="creator-unsubscribe" onclick="setMembershipOpen(this,this.getAttribute('aria-expanded')==='false')">已订阅<span class="membership-chevron" aria-hidden="true"></span></button>
            <button type="button" id="creator-unsubscribe" class="btn sm" inert onclick="unsubscribeCreator(this,'${esc(c.id)}')">取消订阅</button>
          </div>`}
        </div>
      </div>
      <h1>${esc(c.name)}</h1>
      ${c.bio?.trim() ? `<p>${esc(c.bio.trim())}</p>` : ""}
    </div></header>`;
}
function pageSubscriptions() {
  subscriptionFilter = route.arg || "";
  const state = subscriptionState(subscriptionFilter);
  const cloud = Light.cloudMode;
  const creators = cloud ? Light.creators() : D.creators;
  const creator = creators.find(c => c.id === subscriptionFilter);
  renderTop('<div class="crumb"><b>博主</b></div>');
  if (!cloud && !creators.length && !state.rows.length) {
    return `<section class="subscription-empty" aria-labelledby="subscription-empty-title">
      ${state.snapshot === null ? '<p class="muted" role="status">正在读取订阅…</p>' : `
        <div class="subscription-empty-intro">
          <h1 class="serif" id="subscription-empty-title">添加第一个博主</h1>
          <p>粘贴博主主页链接，之后的新作品会出现在这里。</p>
        </div>
        <form class="subscription-first-form" onsubmit="event.preventDefault();addCreator(this)">
          <label class="input">${ic("link")}<input name="url" required aria-label="博主主页链接" placeholder="粘贴博主主页链接"></label>
          <button class="btn primary">添加博主</button>
        </form>`}
    </section>`;
  }
  return `<div class="subscriptions creator-feed"><section class="subscription-timeline" aria-label="${esc(creator?.name || "全部动态")}">
    ${subscriptionNoticeMarkup()}
    <div class="subscription-reading">
    ${creator ? creatorProfile(creator, state.rows, cloud) : ""}
    ${postStream(state.rows,"creators")}
    ${state.more ? '<button class="btn sm more-posts" onclick="morePosts()">加载更多</button>' : ""}
    ${!state.rows.length ? `<p class="creator-empty" role="status">${state.snapshot === null ? "正在读取博主动态…" : "暂无新作品，之后的动态会显示在这里。"}</p>` : ""}</div></section>${subscriptionPanel(creators, cloud)}</div>`;
}
const postsObserver = new IntersectionObserver(entries => {
  if (entries.some(e=>e.isIntersecting && e.target.isConnected)) morePosts();
}, {rootMargin:"300px"});
function mountSubscriptions() {
  if (!Light.cloudMode) syncSubscriptionNotices();
  positionSubscriptionViewport();
  const boundary = subscriptionState(subscriptionFilter).boundary;
  if (boundary && !$("#view .last-seen")) {
    $(`#view .stream-post[data-feed-id="${CSS.escape(boundary)}"]`)?.insertAdjacentHTML("beforebegin", lastSeenLabel);
  }
  postsObserver.disconnect();
  if ($("#view .more-posts")) postsObserver.observe($("#view .more-posts"));
}
function morePosts() {
  const key = subscriptionFilter, state = subscriptionState(key);
  if (state.pending || !state.more || route.name !== "creators") return;
  const stream = $("#view .post-stream");
  run(async () => {
    const added = await loadSubscriptionPage(key,true);
    if (route.name !== "creators" || subscriptionFilter !== key || subscriptions.get(key)!==state) return;
    if (!stream?.isConnected || !added) return;
    stream.insertAdjacentHTML("beforeend",added.map(f=>postCard(f,"creators")).join(""));
    if (!state.more) $("#view .more-posts")?.remove();
    mountSubscriptions();
  });
}
const originalRequests = new Set();
function loadPostOriginal(id) {
  if (originalRequests.has(id)) return;
  originalRequests.add(id);
  run(async () => {
    try {
      const detail = normalize(await request("/contents/"+id+"/original","POST"));
      D.details[id] = detail;
      if (route.name === "research" && route.arg === id) render(false);
    } finally { originalRequests.delete(id); }
  });
}
