// 时间线保留各博主已经翻过的页，详情返回时可直接还原原帖位置。
const subscriptions = new Map();
let subscriptionFilter = "";
let subscriptionPlatform = "";
const expandedPosts = new Set(), openPostNotes = new Set(), postDrafts = new Map();

function subscriptionState(key) {
  if (!subscriptions.has(key)) subscriptions.set(key, { rows: [], snapshot: null, more: false, pending: null, fresh: false });
  return subscriptions.get(key);
}
async function loadSubscriptionPage(key, append = false) {
  const state = subscriptionState(key);
  if (state.pending) return state.pending;
  if (state.snapshot !== null && (!append || !state.more)) return;
  const params = new URLSearchParams({ creator: key });
  const last = state.rows.at(-1);
  if (append && last) {
    params.set("before", last.sort_time);
    params.set("after_id", last.id);
    params.set("snapshot", state.snapshot);
  }
  state.pending = request("/subscriptions?" + params).then(result => {
    state.rows.push(...result.items.map(normalize));
    state.more = result.more;
    state.snapshot = result.snapshot;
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
  return `<form class="iris-composer" onsubmit="event.preventDefault();savePostComment('${id}',this)">
    <div class="iris-input">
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

function postCopy(f) {
  const body = (f.post_body || f.post_description || "").trim();
  const title = (f.title || "").trim();
  const hasHeading = title && body && !body.startsWith(title);
  const full = hasHeading ? title + "\n" + body : body || title;
  const chars = Array.from(postCharacters.segment(full), part => part.segment);
  const long = chars.length > 280 || full.split("\n").length > 6;
  const folded = long && !expandedPosts.has(f.id);
  const visible = folded ? chars.slice(0,280).join("").split("\n").slice(0,6).join("\n").trimEnd() : full;
  const html = hasHeading ? `<h3>${esc(visible.slice(0,title.length))}</h3><p>${esc(visible.slice(title.length).trimStart())}</p>` : `<p>${esc(visible)}</p>`;
  return {html, long, folded};
}

let activePostPlayer = null;
const postCoverSizes = new Map();

function postMedia(f, image) {
  const size = postCoverSizes.get(image);
  const frame = size ? `class="post-preview${size.width < size.height ? " portrait" : ""}" style="--ratio:${size.width}/${size.height}"` : 'class="post-preview"';
  const img = image ? `<img loading="lazy" src="${esc(image)}" alt="" onload="sizePostMedia(this,this.naturalWidth,this.naturalHeight)">` : "";
  if (f.kind !== "video") return img ? `<div ${frame}>${img}</div>` : "";
  return `<div ${frame} data-player-id="${f.id}">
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
  if (button.disabled || box.querySelector("video")) return;
  if (activePostPlayer && activePostPlayer !== box) {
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
  button.disabled = true;
  const badge = button.querySelector("span");
  const loading = setTimeout(() => {
    if (current()) badge.textContent = "正在加载…";
  }, 350);
  try {
    const work = await request("/contents/" + id);
    if (!current()) return;
    if (!work.media) {
      const {job_id} = await request("/contents/" + id + "/video", "POST");
      while (current()) {
        const job = await request("/jobs/" + job_id);
        if (job.state === "done") break;
        if (!["running","queued"].includes(job.state)) throw new Error(job.error || "视频暂时无法播放");
        await sleep(1000);
      }
    }
    if (!current()) return;
    const video = document.createElement("video");
    video.controls = true;
    video.playsInline = true;
    video.onloadedmetadata = () => {
      if (!current()) return;
      box.style.setProperty("--video-ratio", video.videoWidth + " / " + video.videoHeight);
      video.classList.toggle("portrait", video.videoHeight > video.videoWidth);
      box.classList.add("playback-transition");
      button.inert = true;
      video.classList.add("sized");
    };
    const reveal = async () => {
      // 先让原封面带着容器展开，首帧只在几何过渡结束后接手。
      await new Promise(requestAnimationFrame);
      await Promise.allSettled(box.getAnimations().map(animation => animation.finished));
      if (current() && video.isConnected) video.classList.add("ready");
    };
    if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(reveal);
    else video.onloadeddata = reveal;
    video.onerror = () => {
      video.remove();
      button.inert = false;
      toast("视频加载失败，请重试");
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
      badge.innerHTML = ic("play");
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

function xPostPublishedTime(post) {
  if (post.platform !== "x") return "";
  const id = post.url?.match(/^https:\/\/(?:www\.)?(?:x|twitter)\.com\/[^/?#]+\/status\/(\d{15,19})(?=[/?#]|$)/i)?.[1];
  if (!id) return "";
  // X Snowflake IDs store milliseconds since the service epoch in the upper bits.
  const timestamp = Number(BigInt(id) >> 22n) + 1288834974657;
  return timestamp <= Date.now() ? feedTime(timestamp / 1000) : "";
}

function postCard(f, from) {
  const author = cr(f.c), id = f.id, notes = postComments(id);
  const count = from === "creators" ? f.comment_count : notes.length;
  const copy = postCopy(f);
  const image = f.cover || f.preview_image;
  const published = postPublishedTime(f.published) || xPostPublishedTime(f);
  const discovery = from === "creators" ? feedTime(f.discovered) : "";
  const timeText = published || (discovery ? "发现于 " + discovery : "");
  const platformIcon = pfIcon(author.pf);
  const byline = `<b>${esc(author.name || author.pf)}</b>${platformIcon}`;
  const meta = [author.name && !platformIcon ? author.pf : "", timeText].filter(Boolean).join(" · ");
  return `<article class="stream-post" data-feed-id="${id}">
    ${avatar(author)}
    <div class="post-content"><header>${f.creator_id ? `<a href="#/creators/${encodeURIComponent(f.creator_id)}">${byline}</a>` : `<span>${byline}</span>`}${meta ? `<small>${esc(meta)}</small>` : ""}</header>
    ${from === "creators" ? `<button class="confirm-control post-remove" type="button" aria-label="删除" aria-expanded="false" onclick="confirmAction(event,this,'删除',()=>deleteSubscriptionPost('${id}',this))">${ic("trash")}<span class="confirm-word">确认删除</span></button>` : ""}
    <a class="post-link${copy.folded ? " folded" : ""}" href="${researchHref(id, from)}" onclick="postQueue('${from}')">${copy.html}</a>
    ${copy.long ? `<button class="post-expand" aria-expanded="${!copy.folded}" onclick="togglePostText('${id}',this)">${copy.folded ? "显示更多" : "收起"}</button>` : ""}
    ${postMedia(f,image)}
    <footer><button class="btn sm ghost" onclick="togglePostNotes('${id}',this)" aria-expanded="${openPostNotes.has(id)}">${ic("pen")}评论${count ? " · "+count : ""}</button>
    <button class="btn sm ghost" onclick="contentAction('${id}','favorite',this)" aria-pressed="${Boolean(f.favorite)}">${ic(f.favorite ? "bookmarkOn" : "bookmark")}${f.favorite ? "已收藏" : "收藏"}</button>
    <a class="btn sm ghost post-detail" href="${researchHref(id, from)}" onclick="postQueue('${from}')">${ic("external")}查看详情</a></footer>
    <section class="post-notes post-comments" aria-label="我的评论" ${openPostNotes.has(id) ? "" : "inert"}><div class="post-comments-clip"><div class="post-comments-body">${postCommentThread(id, notes)}</div></div></section></div>
  </article>`;
}
async function deleteSubscriptionPost(id, button) {
  await request("/subscriptions/posts/" + id, "DELETE");
  const row = button.closest(".stream-post");
  for (const state of subscriptions.values()) state.rows = state.rows.filter(post => post.id !== id);
  for (const key of ["feed", "history", "contents", "favoriteWorks", "recent"]) if (Array.isArray(D[key])) D[key] = D[key].filter(post => post.id !== id);
  delete D.details[id];
  const next = row.nextElementSibling?.querySelector(".post-remove") || row.previousElementSibling?.querySelector(".post-remove");
  row.style.maxHeight = `${row.getBoundingClientRect().height}px`;
  row.classList.add("post-removing");
  setTimeout(() => {
    row.remove(); next?.focus({ preventScroll: true });
    toast("已删除");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => $("#toast").classList.remove("on"), 3000);
  }, matchMedia("(prefers-reduced-motion: reduce)").matches ? 120 : 220);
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
  const data = route.name === "creators" ? subscriptionState(subscriptionFilter).rows : route.name === "favorites" ? favoriteWorks() : todayFeed();
  const f = data.find(post => post.id === id);
  const copy = postCopy(f);
  const link = row.querySelector(".post-link");
  link.innerHTML = copy.html;
  link.classList.toggle("folded",copy.folded);
  button.textContent = expanded ? "收起" : "显示更多";
  button.setAttribute("aria-expanded",expanded);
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
  input.readOnly = true;
  button.disabled = true;
  run(async () => {
    try {
      await request("/ideas","POST",{content_id:id,text});
      postDrafts.delete(id);
      input.value = "";
      await refreshPage();
    } finally {
      input.readOnly = false;
      if (form.classList.contains("iris-composer")) updateCommentInput(input);
      else button.disabled = false;
    }
  });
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
  [...track.children].forEach((tab, index) => {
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
  trigger.setAttribute("aria-expanded", "false");
  if (focusTrigger) trigger.focus({preventScroll:true});
}
document.addEventListener("pointerdown", event => {
  if (!event.target.closest(".subscription-panel")) closeSubscriptionMenu();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && event.target.closest(".subscription-panel")) closeSubscriptionMenu(true);
});

function subscriptionPanel() {
  const platforms = [...new Set(D.creators.map(c => c.platform))];
  if (!platforms.includes(subscriptionPlatform)) subscriptionPlatform = "";
  const rows = subscriptionState("").rows;
  return `<aside class="subscription-panel" aria-label="博主订阅">
    <button class="subscription-trigger btn sm" aria-expanded="false" aria-controls="subscription-controls"
      onclick="this.setAttribute('aria-expanded',this.getAttribute('aria-expanded')!=='true')">${ic("users")}订阅</button>
    <div id="subscription-controls">
      <div class="subscription-platforms" style="--slots:${platforms.length + 1};--selected:${platforms.indexOf(subscriptionPlatform) + 1}" role="group" aria-label="按平台筛选博主">
        ${["", ...platforms].map(key => `<button type="button" data-platform="${esc(key)}" onclick="filterSubscriptionNames(this)"
          aria-label="${esc(PLATFORM[key] || "全部平台")}" title="${esc(PLATFORM[key] || "全部平台")}" aria-pressed="${key === subscriptionPlatform}">${key ? pfIcon(PLATFORM[key]) : ic("layers")}</button>`).join("")}
      </div>
      <nav class="subscription-names" aria-label="订阅名单" onclick="if(event.target.closest('a'))closeSubscriptionMenu()">
        <a href="#/creators" ${!subscriptionFilter ? 'aria-current="page"' : ''}>${ic("layers")}全部动态</a>
        ${D.creators.map(c => {
          const work = rows.find(row => row.creator_id === c.id);
          const photo = c.avatar || (work && cr(work.c).avatar);
          return `<a href="#/creators/${encodeURIComponent(c.id)}" data-creator-platform="${esc(c.platform)}"
            ${subscriptionPlatform && c.platform !== subscriptionPlatform ? "hidden" : ""} ${subscriptionFilter === c.id ? 'aria-current="page"' : ''}>
            ${avatar({name:c.name, hue:210, avatar:photo})}<span>${esc(c.name)}</span></a>`;
        }).join("")}
      </nav>
      <details class="subscription-add" ontoggle="if(this.open)this.querySelector('input').focus({preventScroll:true})">
        <summary><span aria-hidden="true">＋</span>新增订阅</summary>
        <form class="add-creator" onsubmit="event.preventDefault();addCreator(this)">
          <label class="input"><input required name="url" aria-label="博主主页链接" placeholder="粘贴博主主页链接"></label>
          <button class="btn sm primary" type="submit">添加</button>
        </form>
      </details>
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
function creatorProfile(c, rows) {
  const platform = PLATFORM[c.platform] || c.platform;
  const covers = [...new Set(rows.map(post => post.cover || post.preview_image).filter(Boolean))].slice(0, 3);
  return `<header class="creator-profile">
    <div class="creator-cover" aria-hidden="true"><div class="creator-prints">
      ${covers.map(url => `<img src="${esc(url)}" alt="">`).join("")}
    </div></div>
    <div class="creator-identity">
      <div class="creator-portrait-row">${avatar({name:c.name, hue:210, avatar:c.avatar})}
        <div class="creator-actions">
          <a class="btn sm creator-origin" href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${pfIcon(platform)}${esc(platform)}主页</a>
          <div class="creator-membership">
            <button type="button" class="btn sm" aria-expanded="false" aria-controls="creator-unsubscribe" onclick="setMembershipOpen(this,this.getAttribute('aria-expanded')==='false')">已订阅<span class="membership-chevron" aria-hidden="true"></span></button>
            <button type="button" id="creator-unsubscribe" class="btn sm" inert onclick="unsubscribeCreator(this,'${esc(c.id)}')">取消订阅</button>
          </div>
        </div>
      </div>
      <h1>${esc(c.name)}</h1>
      ${c.bio?.trim() ? `<p>${esc(c.bio.trim())}</p>` : ""}
    </div></header>`;
}
function creatorErrorSignature(creator) {
  return JSON.stringify([creator.error, creator.last_success]);
}
function dismissCreatorError(button) {
  const notice = button.closest(".creator-error");
  localStorage.setItem("creator-error:" + notice.dataset.creator, notice.dataset.signature);
  notice.remove();
}
function pageSubscriptions() {
  subscriptionFilter = route.arg || "";
  const state = subscriptionState(subscriptionFilter);
  const creator = D.creators.find(c => c.id === subscriptionFilter);
  renderTop('<div class="crumb"><b>博主</b></div>');
  if (!D.creators.length && !state.rows.length) {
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
  const failures = (creator ? [creator] : D.creators).filter(c => c.error && localStorage.getItem("creator-error:" + c.id) !== creatorErrorSignature(c));
  return `<div class="subscriptions creator-feed"><section class="subscription-timeline" aria-label="${esc(creator?.name || "全部动态")}">
    <div class="subscription-edge" aria-hidden="true"></div>
    ${creator ? creatorProfile(creator, state.rows) : ""}
    ${failures.map(c=>`<div class="notice creator-error" data-creator="${esc(c.id)}" data-signature="${esc(creatorErrorSignature(c))}"><span>${esc(c.name)} · ${esc(c.error)} ${c.error.includes("账号登录") ? '<a href="#/settings?section=accounts">打开账号登录</a>' : ""} <button onclick="manageCreator('${c.id}','check')">重试</button></span><button type="button" class="dismiss-error" aria-label="关闭错误提示" title="关闭提示" onclick="dismissCreatorError(this)">${ic("x")}</button></div>`).join("")}
    <button class="btn sm new-posts" ${state.fresh ? "" : "hidden"} onclick="reloadSubscriptions()">有新动态</button>
    ${postStream(state.rows,"creators")}
    ${state.more ? '<button class="btn sm more-posts" onclick="morePosts()">加载更多</button>' : ""}
    ${!state.rows.length && !failures.length ? `<p class="creator-empty" role="status">${state.snapshot === null ? "正在读取博主动态…" : "暂无新作品，之后的动态会显示在这里。"}</p>` : ""}</section>${subscriptionPanel()}</div>`;
}
const postsObserver = new IntersectionObserver(entries => {
  if (entries.some(e=>e.isIntersecting && e.target.isConnected)) morePosts();
}, {rootMargin:"300px"});
function mountSubscriptions() {
  postsObserver.disconnect();
  if ($(".more-posts")) postsObserver.observe($(".more-posts"));
}
function morePosts() {
  const key = subscriptionFilter, state = subscriptionState(key);
  if (state.pending || !state.more || route.name !== "creators") return;
  const start = state.rows.length;
  run(async () => {
    await loadSubscriptionPage(key,true);
    if (route.name !== "creators" || subscriptionFilter !== key || subscriptions.get(key)!==state) return;
    $(".post-stream").insertAdjacentHTML("beforeend",state.rows.slice(start).map(f=>postCard(f,"creators")).join(""));
    if (!state.more) $(".more-posts")?.remove();
    mountSubscriptions();
  });
}
function reloadSubscriptions() {
  subscriptions.delete(subscriptionFilter);
  scrollTo(0,0);
  run(refreshPage);
}
let checkingSubscriptions = false;
setInterval(async () => {
  if (route.name !== "creators" || document.hidden || checkingSubscriptions) return;
  const key = subscriptionFilter, state = subscriptionState(key);
  if (state.snapshot === null || state.fresh) return;
  checkingSubscriptions = true;
  try {
    const result = await request("/subscriptions?" + new URLSearchParams({creator:key,limit:1}));
    if (result.latest > state.snapshot) {
      state.fresh = true;
      if (route.name === "creators" && subscriptionFilter === key) $(".new-posts").hidden = false;
    }
  } catch { /* A later poll retries while the cached feed stays readable. */ }
  finally { checkingSubscriptions = false; }
}, 15000);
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
