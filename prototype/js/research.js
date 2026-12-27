// 共用作品详情：视频与文稿、纯文字、图文及右侧抽屉。
const R = { deep: false, floated: false, floatDismissed: false, mode: "original", chinese: false, seek: null };

let researchDetailId = null;
let researchOrigin = null;

function researchFrom() {
  return new URLSearchParams(location.hash.split("?")[1]).get("from");
}

let researchExitPending = false;
function backFromResearch() {
  if (researchExitPending) return;
  researchExitPending = true;
  const from = new URLSearchParams(location.hash.split("?")[1]).get("from");
  if (researchOrigin) history.back();
  else if (from === "history") {
    feedState.history = true;
    location.hash = "#/today";
  } else location.hash = ({ creators: "#/creators", overview: "#/overview", ideas: "#/ideas", favorites: "#/favorites", "favorite-ideas": "#/favorites/ideas" })[from] || "#/today";
}

function retryResearch(button) {
  if (button.disabled) return;
  button.disabled = true;
  button.textContent = "正在重试…";
  run(refreshPage);
}

// Preferences belong to the library. Permission to spend lasts only for this navigation.
const languageWrites = new Map();
function languageKey(f) { return JSON.stringify([desktopProfile, f.id]); }
function preferredLanguage(f) {
  const docs = f.work_ai?.documents;
  return languageWrites.get(languageKey(f))?.value ?? f.reader_bilingual ?? Boolean(docs?.translation?.length || docs?.edited_zh?.length);
}
function rememberLanguage(f, value) {
  R.chinese = f.reader_bilingual = value;
  if (!value) R.editionIntent = null;
  const key = languageKey(f), previous = languageWrites.get(key);
  const write = { value };
  const profile = desktopProfile;
  const save = () => request("/contents/" + f.id + "/reading", "PUT", { bilingual:value },
    { keepalive:true, headers:{"Content-Type":"application/json","X-SparKeeps-Profile":profile} });
  languageWrites.set(key, write);
  write.done = (previous ? previous.done.then(save) : save()).catch(() => {
    if (languageWrites.get(key) === write) toast("阅读语言未保存，请重试");
  }).finally(() => {
    if (languageWrites.get(key) === write) languageWrites.delete(key);
  });
}
function armEdition(f) {
  const ai = f.work_ai;
  R.editionIntent = R.chinese && ai?.translatable && !ai.documents.edited_zh ?
    { key:languageKey(f), route, version:ai.version, job:workDocumentJob(ai,"edited")?.state === "running" ? ai.jobs.edited.id : null } : null;
}
function continueEdition(f) {
  const intent = R.editionIntent, ai = f.work_ai;
  if (!intent) return;
  const job = ai && workDocumentJob(ai, "edited");
  if (intent.route !== route || intent.key !== languageKey(f) || currentFid() !== f.id ||
      !R.chinese || intent.version !== ai?.version || (intent.job && intent.job !== job?.id) ||
      (!ai.documents.edited && ["failed","waiting"].includes(job?.state))) {
    R.editionIntent = null;
    return;
  }
  if (!ai.documents.edited) {
    if (job?.id && busyWorkDocument(ai,"edited")) intent.job = job.id;
    else if (!busyWorkDocument(ai,"edited")) R.editionIntent = null;
    return;
  }
  R.editionIntent = null;
  if (!ai.documents.edited_zh && !busyWorkDocument(ai,"edited_zh"))
    generateWorkDocument("edited_zh", false, true, false, true);
}
window.addEventListener("pagehide", () => { R.editionIntent = null; });

function pageResearch(id) {
  const f = researchLoadError ? null : readerDetail(id);
  researchDetailId = f ? id : null;
  if (!f) {
    renderTop('<button class="reader-back ibtn" onclick="backFromResearch()" aria-label="返回">' + ic("back") + "</button>");
    if (researchLoadError) {
      const missing = researchLoadError.missing;
      return `<section class="research-unavailable" aria-labelledby="research-error-title">
        <div><h1 id="research-error-title" class="serif" tabindex="-1">${missing ? "作品不存在或已移除" : "暂时无法读取作品"}</h1>
          ${missing ? "" : '<p class="muted">请检查网络连接，或稍后重试。</p>'}
          <div class="research-unavailable-actions">
            ${missing ? "" : '<button id="research-retry" type="button" class="btn primary" onclick="retryResearch(this)">重试</button>'}
            <a class="btn${missing ? " primary" : ""}" href="#/today">返回内容库</a>
          </div>
        </div></section>`;
    }
    return '<div class="research-loading muted" role="status">正在读取作品…</div>';
  }
  const from = researchFrom();
  if (R.work !== id || R.readerRoute !== route) Object.assign(R, { work:id, readerRoute:route,
    editionIntent:null, mode:"original", chinese:preferredLanguage(f), pointsOpen: false, waitingDocs: new Map() });
  const origin = ({ creators: "博主", overview: "概览", history: "内容库历史", ideas: "灵感", favorites: "收藏", "favorite-ideas": "收藏 · 灵感" })[from] || "内容库";
  R.deep = false; R.floated = false;
  const post = isReaderPost(f);
  const compactDock = post || ["article", "video"].includes(f.kind);
  const cloudOnly = f.cloudFeedId && !f.cloudMember;
  const collect = `<button id="research-disposition" class="btn sm ghost" onclick="Light.feedAction(item(route.arg),'add',this)">收录</button>`;
  const back = `<button class="ibtn" onclick="backFromResearch()" title="返回 Esc" aria-label="返回">${ic("back")}</button>`;
  if (compactDock) {
    $("#topbar").replaceChildren();
  } else {
    renderTop(`${back}<div class="crumb"><span>${origin}</span><span>/</span><b class="r-crumb">${esc(previewText(workTitle(f.title, f.kind === "video"), 18))}</b></div>`);
    $("#topbar .top-right").insertAdjacentHTML("afterbegin", `
      ${workRound ? '<span id="round-status" role="status"></span>' : ""}
      ${cloudOnly ? "" : `<button class="btn sm" onclick="openDrawer()">${ic("pen")}记一笔</button>`}
      <button id="research-bookmark" class="btn sm" aria-pressed="false" onclick="contentAction('${f.id}','favorite',this)"></button>
      ${cloudOnly ? collect : '<button id="research-disposition" class="btn sm ghost"></button>'}`);
  }
  const body = { xpost: researchPost, article: researchXArticle, video: researchVideo, text: researchPost, image: researchImage }[f.kind](f, cr(f.c));
  return `<div class="research${$("#drawer.on") && drawerState.id === id ? " drawer-open" : ""}" id="research">
    <div class="research-main">
      ${compactDock ? `<div class="reader-nav">${back}${workRound ? '<span id="round-status" class="btn sm" role="status"></span>' : ""}</div>
      ${cloudOnly ? "" : `<button id="notes-launch" aria-controls="drawer" onclick="openDrawer()">
        ${ic("notebook")}<span>查看笔记</span><b class="num"></b></button>`}` : ""}
      <div class="reader" id="reader" data-read data-fid="${f.id}">${body}</div>
      ${hasResearchQueue() || compactDock ? `<nav ${compactDock ? "" : "hidden"} class="work-dock${compactDock ? " dock-pinned" : ""}" aria-label="${compactDock ? "作品操作与切换" : "切换作品"}"
          onpointerenter="if(event.pointerType === 'mouse') setWorkDock(this,true)"
          onpointerleave="if(event.pointerType === 'mouse') delayWorkDockClose(this)"
          onfocusin="setWorkDock(this,true)"
          onfocusout="if(!this.contains(event.relatedTarget)) delayWorkDockClose(this)">
        <div class="work-dock-bar">
          ${compactDock ? `<button class="dock-grip" aria-label="显示作品操作" aria-expanded="false" aria-controls="work-directions" onclick="setWorkDock(this.closest('nav'),true)"></button>` : `<button class="dock-grip" aria-label="切换作品" aria-expanded="false" aria-controls="work-directions"
            onclick="setWorkDock(this.closest('nav'),this.getAttribute('aria-expanded') !== 'true')"></button>`}
          <div id="work-directions" role="group" aria-label="详情操作" inert>
            <button class="dock-prev" aria-label="上一条" title="上一条" onclick="stepResearch(-1)">${ic("back")}</button>
            ${compactDock ? `<i class="dock-separator" aria-hidden="true"></i><button class="dock-back" aria-label="返回" title="返回" onclick="backFromResearch()">${ic("left")}</button><button id="research-bookmark" class="dock-bookmark" aria-label="收藏" title="收藏" aria-pressed="false" onclick="contentAction('${f.id}','favorite',this)"></button>
              ${cloudOnly ? collect : post ? '<button id="research-disposition" type="button"></button>' : `<button class="confirm-control dock-delete" type="button" aria-label="删除" aria-expanded="false" onclick="confirmAction(event,this,'删除',()=>deleteCurrentArticle('${f.id}'))">${ic("trash")}<span class="confirm-word">确认删除</span></button>`}
              <i class="dock-separator" aria-hidden="true"></i>` : ""}
            <button class="dock-next" aria-label="下一条" title="下一条" onclick="stepResearch(1)">${ic("back")}</button>
          </div>
        </div></nav>` : ""}
    </div>
    <div class="research-side"><aside class="drawer glass" id="drawer" aria-label="作品详情侧栏" inert></aside></div>
  </div>`;
}

async function deleteCurrentArticle(id) {
  const current = D.details[id];
  const path = contentDeletePath(current);
  if (!path) return;
  await request(path, "DELETE");
  if (route.name !== "research" || route.arg !== id) return forgetDeletedContent(id);
  if (workRound) {
    forgetDeletedContent(id);
    leaveRemovedWork(id);
    return;
  }
  const queue = researchFeed();
  const index = queue.findIndex(row => row.id === id);
  deletedArticleFocus = queue[index + 1]?.id || queue[index - 1]?.id || "heading";
  forgetDeletedContent(id);
  backFromResearch();
}

function head(f, c, showTags = true) {
  const original = f.url ? `<a class="muted r-orig" href="${esc(f.url)}" target="_blank" rel="noreferrer">${ic("external")}原链接</a>` : "";
  return `<header class="r-head">
    ${c ? `<div class="r-meta">${workSource(f, c)}<span class="kind">${f.link_pending ? "链接已保存 · 待补全" : KIND[f.kind]}</span><span id="research-reading"></span>${f.pick ? `<span class="ai-badge">${f.pick}</span>` : ""}</div>` : ""}
    <h1 class="serif" data-annotation="title">${esc(workTitle(f.title, f.kind === "video"))}</h1>
    ${showTags && (f.tags.length || c) ? `<div class="r-tags">${tagList(f.tags)}${c ? original : ""}</div>` : ""}
  </header>`;
}

function readerDate(published, discovered) {
  const value = String(published ?? "");
  const input = /^\d{8}$/.test(value) ? `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6)}`
    : /^\d{10}$/.test(value) ? Number(value) * 1000 : /^\d{13}$/.test(value) ? Number(value) : value;
  const date = new Date(input);
  const publishedDate = Number.isFinite(date.getTime());
  const valid = publishedDate ? date : new Date(Number(discovered ?? NaN) * 1000);
  if (!Number.isFinite(valid.getTime())) return "";
  const label = valid.toLocaleDateString("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric" });
  return `<time datetime="${valid.toISOString()}">${publishedDate ? "" : "收录于 "}${label}</time>`;
}

function readerAuthor(f, creator, published = f.published) {
  const c = { ...creator, name: creator.name?.trim() || "未知作者" };
  const date = readerDate(published, f.discovered);
  const source = c.pf ? `<span class="reader-platform"><span aria-hidden="true">${pfIcon(c.pf)}</span>${esc(c.pf)}</span>` : "";
  const original = f.url ? `<a class="r-orig" href="${esc(f.url)}" target="_blank" rel="noreferrer">${ic("external")}原链接</a>` : "";
  return `<div class="reader-author">
    <div class="reader-identity">${avatar(c, true)}<div class="reader-identity-text">
      <strong>${esc(c.name)}</strong><div class="reader-source">${[source, date, original].filter(Boolean).join("")}</div>
    </div></div>
    <span id="research-reading"></span>
  </div>`;
}

function researchVideo(f, c) {
  R.document = researchDocument(f);
  const ambientCover = S.get("ambient", true) && f.cover;
  return `<div class="video-stage"${ambientCover ? " data-ambient" : ""}><div class="vslot" id="vslot" style="--player-ratio:${window.onlinePlayer.stageRatio}">${researchPlayer(f)}${researchDownloadButton(f)}</div></div>
  <button class="back-video glass" id="backVideo" onclick="backToVideo()" hidden>${ic("play")}返回视频</button>
  <article class="article video-paper video-reader"><div class="manuscript">${head(f, null, false)}
    ${videoDescription(videoCaption(f))}
    ${workOverview(f)}
    <div id="research-document">${R.document.heading}${readerAuthor(f, c)}${R.document.tools}<div class="doc-status">${R.document.status}</div>${R.document.body}</div>
    <details class="rp-online-actions" inert>
      <summary>播放遇到问题？</summary>
      <button type="button">重试播放</button>
      <a target="_blank" rel="noreferrer">打开平台原帖 ↗</a>
    </details>
  </div></article>`;
}

function researchDownloadButton(f) {
  return `<button type="button" class="video-download" ${f.media ? "hidden disabled" : ""} aria-label="下载视频">
    <svg viewBox="0 0 40 40" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path class="download-local" d="M10 11h20v15H10zM15 30h10M18 15l6 3.5-6 3.5z"/>
      <path class="download-arrow" d="M20 10v14m-6-6 6 6 6-6M12 25v4h16v-4"/>
      <g class="download-stop"><circle cx="20" cy="20" r="15" opacity=".25"/>
        <circle class="download-ring" cx="20" cy="20" r="15" pathLength="100" stroke-dasharray="100"/>
        <rect x="15" y="15" width="10" height="10" rx="2" fill="currentColor" stroke="none"/></g>
      <g class="download-blocked"><circle cx="20" cy="20" r="10"/><path d="m13 13 14 14"/></g>
    </svg>${ic("refresh", "download-refresh")}
    <span class="download-detail" aria-hidden="true"></span></button>`;
}

function researchLocalControls(f) {
  return `<button class="rp-play" aria-label="播放">${ic("play")}</button>${videoBar(f.duration)}`;
}

function researchPlaceholder(f) {
  const poster = f.cover ? ` style="background-image:${esc(coverStyle(f.cover))}"` : "";
  return `<div class="media${f.cover ? "" : " media-empty"}"${poster}></div>
      <button class="rp-load" type="button" disabled>正在读取播放设置</button>`;
}

function researchPlayer(f) {
  return `<div class="rplayer" id="rplayer">
    <div class="rp-source">${researchPlaceholder(f)}</div>
    <div class="rp-float-bar"><span class="grip" id="grip" title="拖动小窗">${ic("moreV")}</span><button onclick="closeFloat()" aria-label="关闭小窗">${ic("x")}</button></div>
    <span class="rp-resize" id="rpResize" title="拖动缩放小窗"></span>
  </div>`;
}

function workDescription(f) {
  const description = (f.description || f.body || f.title).trim();
  const title = workTitle(f.title, f.kind === "video");
  const caption = description.startsWith(title) ? description.slice(title.length).replace(/^[\s|｜]+/, "") : description;
  if (!caption) return "";
  return `<details class="r-description"><summary>作品简介 <span class="r-desc-preview">${esc(caption)}</span></summary>
    <p data-annotation="description">${esc(caption)}</p></details>`;
}

function videoCaptionText(caption) {
  return caption.split(/(https?:\/\/[^\s<>"'，。！？；、]+)/giu).map((part, i) => {
    if (i % 2 === 0) return esc(part);
    const url = part.replace(/[.,!?;:]+$/, "");
    return `<a href="${esc(url)}" target="_blank" rel="noreferrer">${esc(url)}</a>${esc(part.slice(url.length))}`;
  }).join("");
}

function videoDescription(caption) {
  if (!caption) return "";
  return `<div class="r-description video-description">
    <div id="video-description-copy"><p data-annotation="description">${videoCaptionText(caption)}</p></div>
    <button type="button" aria-expanded="false" aria-controls="video-description-copy"
      onclick="setVideoDescription(this.closest('.video-description'), this.getAttribute('aria-expanded') !== 'true', true)" hidden>展开简介</button>
  </div>`;
}

const videoDescriptionResize = new ResizeObserver(([{ target }]) => {
  if (target.isConnected) setVideoDescription(target.closest(".video-description"));
});

function setVideoDescription(section, expanded, animate = false) {
  const [copy, toggle] = section.children;
  const text = copy.firstElementChild;
  // Measure the natural paragraph, independently of its clipping container.
  const full = parseFloat(getComputedStyle(text).height);
  const limit = parseFloat(getComputedStyle(text).lineHeight) * 2;
  const long = full > limit + .5;
  const wasExpanded = toggle.getAttribute("aria-expanded") === "true";
  const open = long && (expanded ?? wasExpanded);
  const clipped = long && !open;
  if (copy.full !== full || copy.limit !== limit || open !== wasExpanded) {
    // Sample the displayed height before interrupting an in-flight disclosure.
    const previousHeight = parseFloat(getComputedStyle(copy).height);
    const nextHeight = clipped ? limit : full;
    copy.full = full;
    copy.limit = limit;
    copy.motion?.cancel();
    copy.motion = null;
    copy.style.height = clipped ? `${limit}px` : "";
    copy.removeAttribute("data-clipped");
    if (animate && !reduced && Math.abs(previousHeight - nextHeight) > .5) {
      copy.setAttribute("data-clipped", "");
      const motion = copy.animate([
        { height: `${previousHeight}px` },
        { height: `${nextHeight}px` },
      ], { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" });
      copy.motion = motion;
      motion.onfinish = () => {
        if (copy.motion !== motion) return;
        copy.motion = null;
        copy.removeAttribute("data-clipped");
      };
    }
  }
  if (!long && toggle === document.activeElement) text.focus({ preventScroll: true });
  toggle.hidden = !long;
  if (open !== wasExpanded) {
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "收起简介" : "展开简介";
  }
  const cutoff = text.getBoundingClientRect().top + limit;
  for (const link of $$("a", text)) {
    const hidden = clipped && Array.from(link.getClientRects()).some(rect => rect.bottom > cutoff);
    if (hidden && link === document.activeElement) toggle.focus({ preventScroll: true });
    link.inert = hidden;
  }
}

function mountVideoDescription(section) {
  videoDescriptionResize.disconnect();
  if (!section) return;
  const text = $("[data-annotation]", section);
  text.tabIndex = -1;
  section.caption = text.textContent;
  setVideoDescription(section);
  videoDescriptionResize.observe(text);
}

function revealVideoDescription(node) {
  const section = node.closest(".video-description");
  if (section) setVideoDescription(section, true);
}

function updateVideoDescription(f) {
  const paper = $(".video-paper .manuscript");
  if (!paper) return;
  const section = $(".video-description", paper);
  const caption = videoCaption(f);
  if (!caption) {
    if (section) {
      if (section.contains(document.activeElement)) {
        const title = $(".r-head h1", paper);
        title.tabIndex = -1;
        title.focus({ preventScroll: true });
      }
      section.remove();
      videoDescriptionResize.disconnect();
    }
  } else if (!section) {
    $(".r-head", paper).insertAdjacentHTML("afterend", videoDescription(caption));
    mountVideoDescription($(".video-description", paper));
  } else if (section.caption !== caption) {
    section.caption = caption;
    const text = $("[data-annotation]", section);
    text.innerHTML = videoCaptionText(caption);
    delete text.dataset.marks;
    setVideoDescription(section);
  }
}

function researchDocument(f) {
  const segments = f.transcript?.segments || [];
  const ai = f.work_ai || {};
  const docs = ai.documents || {};
  const timeline = R.mode === "timeline";
  const preparing = R.mode === "edited" && !docs.edited;
  const background = R.mode === "edited" ? (busyWorkDocument(ai,"translation") ? "original" : "") :
    (busyWorkDocument(ai,"edited") || busyWorkDocument(ai,"edited_zh") ? "edited" : "");
  const chinese = R.chinese && ai.translatable;
  const task = R.mode === "edited" ? (chinese ? "edited_zh" : "edited") : "translation";
  const needs = R.mode === "edited" && !docs.edited ? "edited" : (R.mode === "edited" || chinese) ? task : null;
  const busy = needs && busyWorkDocument(ai, needs);

  const cues = segments;
  const edited = R.mode === "edited" && docs.edited;
  const cueVersion = "original", editedVersion = "edited";
  const paras = preparing ? (busy ? `<div class="edition-placeholder" aria-hidden="true">${"<i></i><i></i><i></i>".repeat(3)}</div>` :
    '<p class="muted">整理稿尚未生成</p>') : edited ? edited.map((p) => `<section class="edited-paragraph" data-layer="ai" data-read>
      ${p.heading ? `<h3 data-t="${p.start}" data-annotation="${editedVersion}:${p.index}:heading" data-reading-text>${esc(p.heading)}</h3><button class="transcript-cue-key" type="button" data-cue-key data-t="${p.start}" aria-label="跳到 ${mmss(p.start)}：${esc(p.heading)}"></button>` : ""}<p data-i="${p.index}" data-end-i="${p.end_index}" data-t="${p.start}" data-annotation="${editedVersion}:${p.index}" data-reading-text>${esc(p.text)}</p><button class="transcript-cue-key" type="button" data-cue-key data-t="${p.start}" aria-label="跳到 ${mmss(p.start)}：${esc(p.text)}"></button></section>`).join("") : timeline
    ? cues.map((cue, i) => `<p class="tp" data-cue data-t="${cue.start}" data-i="${i}">
        <button class="tts num" aria-label="跳到 ${mmss(cue.start)}">${mmss(cue.start)}</button><span data-annotation="${cueVersion}:${i}" data-reading-text>${esc(cue.text)}</span></p>`).join("")
    : transcriptParagraphs(cues, cueVersion);
  const status = busy && needs === "edited" ? `<div data-doc-wait="${needs}">
    <details class="doc-first-passage" hidden><summary>生成中预览<span class="doc-excerpt"></span></summary><div class="doc-stream"></div></details></div>` : "";
  const heading = `<div class="doc-bar"><div class="doc-heading"><h2>完整文稿</h2>
    ${f.transcript || (f.cloudFeedId && !f.cloudMember) ? "" : transcriptStatus(f)}</div></div>`;
  const action = preparing ? (ai.available && ai.source === "transcript" ?
    documentAction(ai, "edited", "生成 AI 整理稿") : '<span role="status">请先准备匹配的本机原稿</span>') +
    (chinese ? languageAction(true,"toggleTranscriptLanguage") : "") :
    ai.translatable && segments.length ? readingAction(ai, edited ? "edited_zh" : "translation", chinese, "toggleTranscriptLanguage") : "";
  const tools = `<div class="doc-tools">
    ${segments.length ? `<div class="transcript-modes" role="group" aria-label="文稿显示方式">
      ${[["original", "原始文稿"], ["edited", "AI 整理稿"], ["timeline", "时间轴"]].map(([mode, label]) =>
        `<button data-mode="${mode}" class="${R.mode === mode ? "on" : ""}" aria-pressed="${R.mode === mode}" onclick="setTranscriptView('${mode}', event)">${label}${background === mode ? '<i class="doc-busy" aria-label="后台处理中" role="img"></i>' : ""}</button>`).join("")}</div>` : ""}
    ${action || segments.length ? `<div class="doc-action">${action}</div>` : ""}</div>`;
  const body = `<div class="transcript reader-prose${timeline ? "" : " continuous"}" id="transcript" data-view="${R.mode === "edited" ? "edited" : timeline ? "timeline" : "original"}" data-reading-track="transcript">${paras}</div>`;
  return { heading, tools, status, body, hasModes: Boolean(segments.length), canTranslate: Boolean(ai.translatable) };

}

function transcriptGroups(segments) {
  const paragraphs = [];
  let parts = [], length = 0, previous = null;
  segments.forEach((cue, index) => {
    const size = Array.from(cue.text).length;
    const pause = previous ? cue.start - (previous.end ?? previous.start) : 0;
    if (parts.length && ((length >= 52 && pause >= .75) ||
        (length >= 95 && /[。！？.!?]\s*$/u.test(previous.text)) || length + size > 155)) {
      paragraphs.push(parts);
      parts = [];
      length = 0;
    }
    parts.push(index);
    length += size;
    previous = cue;
  });
  if (parts.length) paragraphs.push(parts);
  return paragraphs;
}

function transcriptParagraphs(segments, version, interactive = true) {
  const paragraphs = transcriptGroups(segments).map(indices => {
    const parts = [];
    let previous;
    for (const index of indices) {
      const cue = segments[index];
      if (parts.length && /[A-Za-z0-9,.!?;:]$/.test(previous.text) && /^[A-Za-z0-9]/.test(cue.text)) parts.push(" ");
      parts.push(interactive ? `<span class="transcript-cue" title="跳到 ${mmss(cue.start)}" data-cue data-t="${cue.start}" data-i="${index}" data-annotation="${version}:${index}">${esc(cue.text)}</span><button class="transcript-cue-key" type="button" data-cue-key data-t="${cue.start}" aria-label="跳到 ${mmss(cue.start)}：${esc(cue.text)}"></button>` :
        `<span data-annotation="${version}:${index}">${esc(cue.text)}</span>`);
      previous = cue;
    }
    return parts.join("");
  });
  return paragraphs.map((part) => `<p${interactive ? " data-reading-text" : ""}>${part}</p>`).join("");
}

// The same source-cue coordinate also locates a passage in a grouped AI draft.
const cueLists = new WeakMap();
function transcriptCues(body) {
  if (!cueLists.has(body)) cueLists.set(body, $$("[data-i]", body));
  return cueLists.get(body);
}

function transcriptAnchor() {
  const body = $("#transcript");
  if (!body) return null;
  const nodes = transcriptCues(body);
  if (!nodes.length) return null;
  const bar = $("#topbar").getBoundingClientRect();
  const line = Math.max(bar.bottom, $(".doc-tools").getBoundingClientRect().bottom) + 12;
  if (line >= innerHeight || body.getBoundingClientRect().top > line) return null;
  let lo = 0, hi = nodes.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (nodes[mid].getBoundingClientRect().bottom <= line) lo = mid + 1;
    else hi = mid;
  }
  const node = nodes[lo], rect = node.getBoundingClientRect();
  const start = Number(node.dataset.i), end = Number(node.dataset.endI ?? start) + 1;
  const fraction = Math.max(0, Math.min(.999, (line - rect.top) / Math.max(1, rect.height)));
  return { source: start + fraction * (end - start), line: Math.max(line, rect.top) };
}

function restoreTranscriptAnchor(anchor, body) {
  if (!anchor) return;
  const node = transcriptCues(body).find(n => Number(n.dataset.endI ?? n.dataset.i) + 1 > anchor.source);
  if (!node) return;
  const rect = node.getBoundingClientRect(), start = Number(node.dataset.i);
  const fraction = (anchor.source - start) / (Number(node.dataset.endI ?? start) + 1 - start);
  const before = scrollY;
  scrollBy(0, rect.top + Math.max(0, fraction) * rect.height - anchor.line);
  for (const wait of R.waitingDocs?.values() || []) wait.y += scrollY - before;
}

const transcriptRest = { opacity: 1, transform: "none", "--timecode-opacity": 1 };

function updateResearchDocument(f, immediate = false) {
  const container = $("#research-document");
  if (!container || f.kind !== "video") return;
  const next = researchDocument(f), prev = R.document;
  const old = $("#transcript");
  const anchor = transcriptAnchor();
  const positionBeforeTools = pairAnchor(old);
  const status = $(".doc-status", container);
  const shownBody = old.shownBody ?? prev.body;
  // Keep the space occupied by the waiting message until the outgoing text has faded.
  const collapseOnSwap = !next.status && status.hasChildNodes() && next.body !== shownBody;
  if (prev.heading !== next.heading) {
    $(".doc-bar", container).outerHTML = next.heading;
  }
  if (prev.tools !== next.tools) {
    const tools = $(".doc-tools", container);
    if (!prev.hasModes || prev.hasModes !== next.hasModes || prev.canTranslate !== next.canTranslate) {
      tools.outerHTML = next.tools;
    } else {
      for (const button of tools.querySelectorAll("[data-mode]")) {
        const active = button.dataset.mode === R.mode;
        button.classList.toggle("on", active);
        button.setAttribute("aria-pressed", String(active));
      }
      const slot = $(".doc-action", tools);
      const focused = slot.contains(document.activeElement);
      const template = document.createElement("template");
      template.innerHTML = next.tools;
      for (const button of tools.querySelectorAll("[data-mode]")) {
        const dot = template.content.querySelector(`[data-mode="${button.dataset.mode}"] .doc-busy`);
        const oldDot = button.querySelector(".doc-busy");
        if (!dot) oldDot?.remove();
        else if (!oldDot) button.append(dot);
      }
      slot.replaceChildren(...$(".doc-action", template.content).childNodes);
      if (focused) focusDocumentAction(tools);
    }
  }
  if (!collapseOnSwap && (prev.status !== next.status || (!next.status && status.hasChildNodes()))) {
    status.innerHTML = next.status;
  }
  R.document = next;
  if (next.body === shownBody) {
    pairReading(f, old, R.chinese, false, positionBeforeTools);
    if (immediate || R.chinese) renderAnnotations(f);
  }
  if (next.body === old.targetBody && !immediate) {
    if (prev.status !== next.status) restoreTranscriptAnchor(anchor, old);
    return;
  }
  const animate = !immediate && !reduced;
  const interrupted = old.viewMotion?.playState === "running" || old.viewMotion?.pending;
  const style = getComputedStyle(old);
  const from = { opacity: style.opacity, transform: style.transform,
    "--timecode-opacity": style.getPropertyValue("--timecode-opacity").trim() || "1" };
  old.viewMotion?.cancel();
  old.viewMotion = null;
  old.targetBody = next.body;
  if (next.body === shownBody) {
    if (interrupted && animate) old.viewMotion = old.animate([from, transcriptRest], { duration: 130, easing: "ease-out" });
    if (prev.status !== next.status) restoreTranscriptAnchor(anchor, old);
    return;
  }
  old.shownBody ??= prev.body;
  const swap = () => {
    if (!old.isConnected || old.targetBody !== next.body) return;
    const position = transcriptAnchor();
    if (collapseOnSwap && !R.document.status) status.replaceChildren();
    old.outerHTML = next.body;
    const body = $("#transcript");
    body.targetBody = body.shownBody = next.body;
    pairReading(item(f.id), body, R.chinese);
    renderAnnotations(f);
    R.playback.active = setT($("#actualVideo")?.currentTime ?? R.playback.saved.watch?.time ?? -1);
    restoreTranscriptAnchor(position, body);
    if (animate && !reduced) {
      const timeline = body.dataset.view === "timeline";
      const frames = [{ opacity: .06, transform: timeline ? "none" : "translateY(4px)", "--timecode-opacity": 0 }];
      if (timeline) frames.push({ offset: .32, "--timecode-opacity": 0 });
      frames.push(transcriptRest);
      const enter = body.viewMotion = body.animate(frames, { duration: 180, easing: "cubic-bezier(.28,.64,.28,1)" });
      setTimeout(() => { if (body.viewMotion === enter && enter.playState === "running") enter.finish(); }, 450);
    }
  };
  restoreTranscriptAnchor(anchor, old);
  if (!animate) return swap();
  const frames = [from];
  if (old.dataset.view === "timeline") frames.push({ offset: .50, "--timecode-opacity": 0 });
  frames.push({ opacity: .06, transform: "none", "--timecode-opacity": 0 });
  const exit = old.animate(frames, { delay: 24, duration: 100, easing: "ease-in", fill: "both" });
  old.viewMotion = exit;
  // A background WKWebView can suspend animation frames while timers and
  // translation callbacks continue. Never leave a different manuscript mounted.
  const commit = () => {
    if (old.viewMotion !== exit || !old.isConnected) return;
    old.viewMotion = null;
    swap();
  };
  const fallback = setTimeout(commit, 400);
  exit.finished.then(commit, () => {}).finally(() => clearTimeout(fallback));
}

function setTranscriptView(mode, event) {
  if (R.mode === mode && mode !== "edited") return;
  for (const wait of R.waitingDocs.values()) wait.deferred = true;
  R.mode = mode;
  const waiting = R.waitingDocs.get("edited");
  if (mode === "edited" && waiting) Object.assign(waiting,{deferred:false,y:scrollY});
  const f = item(route.arg), ai = f.work_ai;
  const trusted = event?.isTrusted === true;
  if (trusted && mode === "edited") armEdition(f);
  updateResearchDocument(f);
  if (mode === "edited" && !ai?.documents?.edited) {
    if (!ai?.available || ai.source !== "transcript") {
      R.editionIntent = null;
      return toast("请先准备匹配的本机原稿");
    }
    generateWorkDocument("edited", false, true, false, trusted);
    if (!busyWorkDocument(ai,"edited")) R.editionIntent = null;
  } else if (mode === "edited") continueEdition(f);
}

function restoreSourceView(f, task, reason) {
  if (f.kind === "article") updateArticleLanguage(f, false);
  else if ((R.mode === "edited" && f.work_ai.documents.edited ? "edited_zh" : "translation") === task) {
    if (task !== "edited_zh") R.chinese = false;
    updateResearchDocument(f);
  }
  renderAnnotations(f);
  toast(reason);
}

function toggleTranscriptLanguage(event) {
  const f = item(route.arg);
  rememberLanguage(f, !R.chinese);
  updateResearchDocument(f);
  if (R.chinese && (R.mode !== "edited" || f.work_ai?.documents.edited)) generateWorkDocument(R.mode === "edited" ? "edited_zh" : "translation", false, true, false, event?.isTrusted === true);
}

function settleDocumentWaits(f) {
  for (const [task, wait] of R.waitingDocs || []) {
    const ai = f.work_ai;
    const job = f.kind === "article" && ai ? workDocumentJob(ai, task) : ai?.jobs?.[task];
    if (!ai || ai.version !== wait.version || ["failed", "waiting"].includes(job?.state)) {
      R.waitingDocs.delete(task);
      continue;
    }
    if (!ai.documents?.[task]) continue;
    R.waitingDocs.delete(task);
    if (!wait.deferred) continue;
    // The reader moved on while the result was coming in. Leave the visible source in place.
    toast(task === "edited" ? "整理稿已就绪" : "译文已就绪", {
      label: "查看", run: () => {
        if (currentFid() !== f.id) return;
        if (f.kind === "article") {
          const bar = $("[data-article-version]");
          if (bar?.dataset.articleVersion === wait.version && !bar.translated) toggleArticleLanguage();
          return;
        }

        R.mode = wait.mode;
        updateResearchView(item(f.id));
      }
    });
  }
}

function updateResearchView(f) {
  for (const node of $$("[data-clip-text]")) {
    const index = Number(node.dataset.clipText);
    const block = f.article?.blocks[index];
    if (block && node.clipState !== JSON.stringify(block.transcription)) {
      node.clipState = JSON.stringify(block.transcription);
      node.innerHTML = clipTranscript(block,index);
    }
  }
  if (f.kind === "article") {
    updateArticleLanguage(f, Boolean($("[data-article-version]")?.translated));
  }
  settleDocumentWaits(f);
  updateReadStatus(f);
  if (f.kind === "video") updateVideoDescription(f);
  updateResearchDocument(f);
  updateWorkOverview(f);
  if (R.playback?.item.id === f.id && (!f.cloudFeedId || f.cloudMember)) R.playback.syncMedia(f.media);
  const imageText = $("#image-text");
  const textMarkup = imageText && imageTextContent(f);
  if (imageText && R.imageText !== textMarkup) {
    const focused = imageText.contains(document.activeElement);
    const mode = document.activeElement?.dataset.mode;
    imageText.innerHTML = textMarkup;
    if (focused && mode) $(`[data-mode="${mode}"]`, imageText)?.focus({preventScroll:true});
    else if (focused) focusDocumentAction(imageText);
    R.imageText = textMarkup;
  }
  refreshDrawer(f);
  if (!f.cloudFeedId || f.cloudMember) renderAnnotations(f);
  continueEdition(f);
}

async function refreshResearchDocument() {
  const id = route.arg;
  const previous = D.details[id];
  if (!previous || researchDetailId !== id) return;
  const current = await loadDetail(id);
  if (route.name !== "research" || route.arg !== id) return;
  updateResearchView(current);
  if (previous.author_avatar !== current.author_avatar) {
    const readerAvatar = $(".reader-author .avatar");
    const currentAvatar = readerAvatar || $(".r-meta .avatar");
    if (currentAvatar) currentAvatar.outerHTML = avatar(cr(current.c), Boolean(readerAvatar));
  }
}

function articleInline(block) {
  const chars = Array.from(block.text);
  const ranges = [...block.styles, ...block.links];
  const edges = [...new Set([0, chars.length, ...ranges.flatMap(r => [r.offset, r.offset + r.length])])].filter(n => n >= 0 && n <= chars.length).sort((a,b) => a-b);
  return edges.slice(1).map((end,i) => {
    const start = edges[i];
    const spans = ranges.filter(r => r.offset <= start && r.offset + r.length >= end);
    let text = esc(chars.slice(start,end).join(""));
    if (spans.some(r => r.style?.toLowerCase() === "bold")) text = `<strong>${text}</strong>`;
    if (spans.some(r => r.style?.toLowerCase() === "italic")) text = `<em>${text}</em>`;
    const link = spans.find(r => r.url);
    return link ? `<a href="${esc(link.url)}" target="_blank" rel="noreferrer">${text}</a>` : text;
  }).join("");
}

function clipTranscript(block, index) {
  const job = block.transcription;
  if (job?.state === "done") {
    return transcriptParagraphs(job.result.segments, `clip:${index}`, false) || "这段视频未识别到语音。";
  }
  if (job && ["queued","running","waiting"].includes(job.state)) return esc(job.error || job.step || jobState[job.state]);
  return `${job?.error ? esc(job.error) : ""} <button class="btn sm" onclick="requestClipText(this,${index})">${job ? "重试转写" : "生成视频文稿"}</button>`;
}
async function requestClipText(button, index) {
  const id = currentFid();
  button.disabled = true;
  await run(async () => {
    await request(`/contents/${id}/clips/${index}/transcribe`, "POST");
    if (id === currentFid()) await refreshResearchDocument();
  });
  button.disabled = false;
}

function xArticleDescription(article, description) {
  const normalize = text => compactText(text).replace(/[‘’]/g, "'").replace(/[“”]/g, '"');
  const opening = normalize(article.blocks.map(block => block.text || "").filter(Boolean).join(" "));
  return [article.intro, description].map(text => text?.trim()).find(text => {
    if (!text) return false;
    const intro = normalize(text).replace(/\s*(?:…+|\.{3,})$/, "");
    return !intro || !opening.startsWith(intro);
  }) || "";
}

function articleBar(f) {
  return `<div class="doc-bar" data-article-version="${esc(f.work_ai?.version || "")}">
    <div class="doc-heading"><h2>正文</h2>${articleControl(f, false)}</div></div>`;
}

function articleTextBlocks(f) {
  return f.article?.blocks.filter(b => !["image", "video"].includes(b.type));
}

function articleControl(f, translated) {
  const ai = f.work_ai;
  if (!ai?.available || ai.source !== "article" || !ai.translatable) return "";
  if (f.article && !f.article.blocks.some(b => b.text?.trim())) return "";
  return readingAction(ai, "translation", translated, "toggleArticleLanguage");
}

function languageAction(showing, handler) {
  return `<button class="doc-language" data-translation aria-pressed="${showing}" onclick="${handler}(event)">${showing ? "仅看原文" : "译为中文"}</button>`;
}

function documentAction(ai, task, label) {
  const control = workDocumentControl(ai, task, label, false, true);
  return control ? `<span class="doc-task" data-task="${task}">${control}</span>` : "";
}

function focusDocumentAction(root) {
  const target = $(".doc-task button, [data-translation], .doc-task [role=status]", root) || $(".on", root);
  if (target?.matches("[role=status]")) target.tabIndex = -1;
  target?.focus({preventScroll:true});
}

function translationRows(ai, task) {
  if (ai.documents?.[task]) return ai.documents[task];
  const job = ai.jobs?.[task];
  if (["STALE_SOURCE", "STALE_EDITED"].includes(job?.error_code)) return [];
  const preview = job?.preview;
  if (task === "edited_zh" && JSON.stringify(preview?.editedSource) !== JSON.stringify(ai.documents?.edited)) return [];
  return preview?.pairs || [];
}

function readingAction(ai, task, enabled, handler) {
  const job = workDocumentJob(ai, task);
  const state = enabled && !ai.documents?.[task] && (busyWorkDocument(ai,task) || ["failed","waiting"].includes(job?.state)) ? documentAction(ai, task, "") : "";
  if (enabled && !state && !ai.documents?.[task]) {
    const reason = ai.restored && !ai.manual_translation?.[task] ? ai.translation_error || "没有匹配的本机原稿" : "";
    return (reason ? `<span role="status">${esc(reason)}</span>` : documentAction(ai,task,"生成中文译文")) + languageAction(true,handler);
  }
  return state + languageAction(enabled, handler);
}

// Only patch adjacent siblings. Original rich text, marks, media and cue nodes stay mounted.
function pairAnchor(body) {
  const line = Math.max(90, ($("#topbar")?.getBoundingClientRect().bottom || 0) + 12);
  const anchor = $$("[data-reading-text]", body).find(node => node.getBoundingClientRect().bottom > line);
  return {anchor,top:anchor?.getBoundingClientRect().top};
}

// Long documents keep static placeholders outside the viewport.
function watchTranslationSlot(body, slot) {
  body.translationVisibility ??= new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      target.classList.toggle("in-view", isIntersecting && target.classList.contains("waiting"));
    }
  });
  body.translationVisibility.observe(slot);
}

function pairReading(f, body, enabled, article = false, position = null) {
  if (!body || !f.work_ai) return;
  const edited = body.dataset.view === "edited";
  const task = edited ? "edited_zh" : "translation";
  const ai = f.work_ai;
  const rows = translationRows(ai, task);
  const pending = busyWorkDocument(ai, task);
  const sources = $$("[data-reading-text]", body);
  const {anchor, top} = position || pairAnchor(body);
  const animate = !ai.documents?.[task] || body.wasPending;
  body.wasPending = pending;
  if (!pending || !enabled) {
    body.translationVisibility?.disconnect();
    delete body.translationVisibility;
  }
  function place(node, parts, join = "") {
    let slot = node.nextElementSibling;
    if (!slot?.matches(".parallel-text")) slot = null;
    const ready = parts.length && parts.every(p => p.text?.trim());
    if (!enabled || (!ready && !pending)) {
      slot?.remove();
      return;
    }
    if (!slot) {
      slot = document.createElement(node.matches("li") ? "li" : "div");
      slot.className = "parallel-text";
      slot.lang = "zh-Hans";
      if (edited) {
        slot.dataset.layer = "ai";
        slot.dataset.read = "";
      }
      node.after(slot);
    }
    if (!ready) {
      if (!slot.classList.contains("waiting")) {
        slot.classList.add("waiting");
        slot.setAttribute("aria-hidden", "true");
        watchTranslationSlot(body, slot);
      }
      return;
    }
    if (slot.classList.contains("waiting")) {
      body.translationVisibility?.unobserve(slot);
      slot.classList.remove("waiting", "in-view");
      slot.removeAttribute("aria-hidden");
    }
    const markup = parts.map(p => {
      const time = edited ? $("p[data-t]", node)?.dataset.t : p.start;
      const cue = time == null ? "" : ' data-t="' + Number(time) + '" data-cue';
      return '<span data-annotation="' + p.key + '"' + cue + '>' + esc(p.text) + '</span>';
    }).join(join);
    if (slot.contentKey === markup) return;
    slot.contentKey = markup;
    slot.innerHTML = markup;
    if (animate && !reduced && !matchMedia("(prefers-reduced-motion: reduce)").matches)
      slot.animate([{opacity:0},{opacity:1}], {duration:170,easing:"ease-out"});
  }
  if (!enabled) {
    for (const slot of $$(".parallel-text", body)) slot.remove();
  } else if (article) {
    const texts = articleTextBlocks(f)?.map(b => b.text) || articleParagraphs(f.body);
    let offset = 0;
    const grouped = texts.map(text => {
      const n = articleParagraphs(text).length;
      const lines = rows.slice(offset, offset + n);
      offset += n;
      return lines.length === n ? lines.map(l => l.text).join("\n") : "";
    });
    for (const node of sources) {
      const i = Number(node.dataset.i);
      place(node, [{key:"translation:" + i, text:grouped[i]}]);
    }
  } else if (edited) {
    $$(".edited-paragraph", body).forEach((section, i) => {
      const p = $("p[data-i]", section), row = rows[i], key = "edited_zh:" + p.dataset.i;
      const aligned = row && String(row.index) === p.dataset.i && String(row.end_index) === p.dataset.endI;
      place(section, [...(row?.heading ? [{key:key + ":heading",text:row.heading}] : []),
        {key,text:aligned ? row.text : ""}], "\n");
    });
  } else {
    const timeline = body.dataset.view === "timeline";
    const groups = timeline ? f.transcript.segments.map((_, i) => [i]) : transcriptGroups(f.transcript.segments);
    groups.forEach((indices, i) => {
      const node = timeline ? sources[indices.at(-1)]?.closest(".tp") : sources[i];
      if (node) place(node, indices.map(index => ({key:"translation:" + index,start:f.transcript.segments[index].start,text:rows[index]?.text})));
    });
  }
  if (top < innerHeight) {
    const delta = anchor.getBoundingClientRect().top - top;
    if (delta) scrollBy({top:delta,behavior:"instant"});
  }
}

function toggleArticleLanguage(event) {
  const f = item(currentFid()), bar = $("[data-article-version]");
  if (!bar) return;
  const show = !bar.translated;
  rememberLanguage(f, show);
  updateArticleLanguage(f, show);
  renderAnnotations(f);
  if (show) generateWorkDocument("translation", false, true, false, event?.isTrusted === true);
}

function updateArticleLanguage(f, show) {
  const bar = $("[data-article-version]");
  const ai = f.work_ai;
  if (!bar || !ai || bar.dataset.articleVersion !== ai.version) return;
  const position = pairAnchor(bar.nextElementSibling);
  const heading = $(".doc-heading", bar);
  const control = articleControl(f, show);
  if (bar.control !== control) {
    const focused = heading.contains(document.activeElement);
    heading.innerHTML = "<h2>正文</h2>" + control;
    bar.control = control;
    if (focused) focusDocumentAction(heading);
  }
  bar.translated = show;
  pairReading(f, bar.nextElementSibling, show, true, position);
}

function researchXArticle(f,c) {
  let paragraph = 0;
  const article = f.article;
  if (!article) return researchTextArticle(f, c);
  let clipNumber = 0;
  const body = article.blocks.map((block,index) => {
    if (block.type === "video") return `<figure class="article-clip"><figcaption>视频 ${++clipNumber}</figcaption>
      <video controls playsinline preload="metadata" poster="${esc(block.poster || "")}" src="${esc(block.url)}"></video>
      <details><summary>视频文稿</summary><div data-clip-text="${index}">${clipTranscript(block,index)}</div></details></figure>`;
    if (block.type === "image") return `<img loading="lazy" src="${esc(block.url)}" alt="文章配图">`;
    const list = {"unordered-list-item":"ul", "ordered-list-item":"ol"}[block.type];
    const tag = list ? "li" : ({"header-one":"h2","header-two":"h2","header-three":"h3","blockquote":"blockquote"}[block.type] || "p");
    const content = `<${tag} data-i="${paragraph}" data-annotation="article:${paragraph++}" data-reading-text>${articleInline(block)}</${tag}>`;
    if (list) {
      const first = article.blocks[index - 1]?.type !== block.type;
      const last = article.blocks[index + 1]?.type !== block.type;
      return (first ? `<${list}>` : "") + content + (last ? `</${list}>` : "");
    }
    return /^─{3,}$/.test(block.text.trim()) ? "<hr>" : content;
  }).join("");
  const description = xArticleDescription(article, f.description);
  return `<article class="article video-paper x-article">${readerAuthor(f, c)}${f.cover ? `<img class="x-cover" src="${esc(f.cover)}" alt="">` : ""}<div class="manuscript">${head(f)}
    ${description ? `<p class="r-description x-article-description" data-annotation="description">${esc(description)}</p>` : ""}
    ${workOverview(f)}${articleBar(f)}
    <div class="prose x-body reader-prose" data-reading-track="article">${body || `<p>正文待补全</p><button class="btn sm" onclick="openIntake(item(route.arg).url)">重新投递</button>`}</div>
    </div></article>`;
}

// An article may arrive without structured blocks. Keep its article controls.
function researchTextArticle(f, c) {
  return `<article class="article video-paper x-article">${readerAuthor(f, c)}
    <div class="manuscript">${head(f)}${workDescription(f)}${workOverview(f)}
      ${articleBar(f)}${workArticle(f, "reader-prose x-body")}
    </div></article>`;
}

function isReaderPost(f) {
  return f.kind === "xpost" || f.kind === "text";
}

function readerPostImages(f) {
  return f.images.length ? f.images : f.cover ? [f.cover] : [];
}

function researchPost(f, c) {
  const { body, title } = postText(f);
  const heading = title ? `<header class="r-head"><h1 class="serif" data-annotation="title">${esc(title)}</h1></header>` : "";
  const inferred = xPostPublishedAt(f);
  const published = postPublishedTime(f.published) ? f.published : inferred ? Math.trunc(inferred) : "";
  const images = readerPostImages(f).map((url, i) => `<button aria-label="放大第 ${i + 1} 张配图" onclick="zoomImage(${i})"><img src="${esc(url)}" alt="帖子配图 ${i + 1}"></button>`).join("");
  return `<article class="article video-paper x-post"><div class="manuscript">
    ${readerAuthor(f, c, published)}${heading}
    ${body ? workArticle({ ...f, body }, "reader-prose") : ""}
    ${f.light ? Light.detail(f) : ""}
    ${images ? `<div class="post-images">${images}</div>` : ""}
  </div></article>`;
}

function articleParagraphs(body) {
  return (body || "").trim().split(/\n+/).map((p) => p.trim()).filter(Boolean);
}

function workArticle(f, classes = "") {
  const paragraphs = articleParagraphs(f.body);
  return `<div class="prose ${classes}" data-reading-track="article">${paragraphs.map((p, i) =>
    `<p data-i="${i}" data-annotation="article:${i}" data-reading-text>${esc(p)}</p>`).join("")}</div>`;
}

let gi = 0;
function researchImage(f, c) {
  const n = f.images.length, cur = n ? ((gi % n) + n) % n : 0;
  R.imageText = n ? imageTextContent(f) : null;
  return `<div class="article img-article">
    ${n ? `<div class="gal">
      <div class="gal-frame">
        <button class="gal-main" aria-label="放大第 ${cur + 1} 张图" onclick="zoomImage(${cur})">
          <img data-reading-image="${cur}" src="${esc(f.images[cur])}" alt="作品图片 ${cur + 1}">
        </button>
        ${n > 1 ? `<button class="gal-arrow gal-prev" aria-label="上一张" onclick="gi--; render()">${ic("back")}</button>
          <button class="gal-arrow gal-next" aria-label="下一张" onclick="gi++; render()">${ic("back")}</button>` : ""}
      </div>
      ${n > 1 ? `<div class="gal-count">${cur + 1} / ${n}</div>` : ""}
      ${n > 1 ? `<div class="gal-strip">${f.images.map((url, i) => `<button aria-label="第 ${i + 1} 张图" aria-pressed="${i === cur}" class="${i === cur ? "on" : ""}" onclick="gi=${i}; render()" style="background-image:${esc(coverStyle(url))}"></button>`).join("")}</div>` : ""}</div>` : ""}
    <div class="article video-paper">${head(f, c)}
      ${f.platform === "xhs" ? (f.noteTopics?.length ? `<details class="r-description"><summary>话题 · ${f.noteTopics.length}</summary><div class="r-tags">${tagList(f.noteTopics)}</div></details>` : "") : workDescription(f)}
      ${workOverview(f)}
      ${n ? `<section id="image-text">${R.imageText}</section>` : ""}
      ${workArticle(f.platform === "xhs" ? {...f, body: noteCaption(f.body).text} : f)}
    </div></div>`;
}
function zoomImage(index) {
  const work = item(route.arg);
  const image = work && (isReaderPost(work) ? readerPostImages(work) : work.images)[index];
  if (image) openOverlay(`<img alt="作品原图" src="${esc(image)}" class="gallery-original">`, "gallery-reader");
}
let imageDocSelection = {};
function setImageDocMode(mode, event) {
  imageDocSelection = {id: route.arg, mode};
  updateResearchView(item(route.arg));
  if (mode === "edited") generateWorkDocument("edited", false, true, false, event?.isTrusted === true);
}

function imageTextContent(f) {
  const job = f.image_text_job;
  const active = ["queued", "running"].includes(job?.state);
  const pages = f.image_text || [];
  const hasText = pages.some(paragraphs => paragraphs.length);
  const status = active ? job.step || jobState[job.state] : job?.error || (f.image_text && !hasText ? "这些图片里没有识别到文字。" : "");
  const mode = imageDocSelection.id === f.id ? imageDocSelection.mode : "original";
  const edited = mode === "edited" && f.work_ai?.documents?.edited;
  const byPage = mode === "pages";
  const modes = [["original", "原始文稿"], ["edited", "AI 整理稿"], ["pages", "按图阅读"]];
  return `<div class="doc-bar"><div class="doc-heading"><h2>完整文稿</h2>
    </div></div>
    ${status ? `<p role="status" class="muted">${esc(status)}</p>` : ""}
    ${!active && (!hasText || job?.error) ? `<button class="btn sm" onclick="recognizeImageText(this)">${job?.error ? "重试识图" : "识别图中文字"}</button>` : ""}
    ${hasText ? `<div class="doc-tools"><div class="transcript-modes" role="group" aria-label="文稿显示方式">${modes.map(([key,label]) =>
      `<button data-mode="${key}" aria-pressed="${key === mode}" class="${key === mode ? "on" : ""}" onclick="setImageDocMode('${key}', event)">${label}</button>`).join("")}</div>
      <div class="doc-action">${mode === "edited" && !edited && f.work_ai ? documentAction(f.work_ai, "edited", "生成 AI 整理稿") : ""}</div></div>
    <div class="transcript continuous">${edited ? edited.map(p => `<section data-read data-layer="ai">${p.heading ? `<h3>${esc(p.heading)}</h3>` : ""}<p data-annotation="image-edited:${p.index}">${esc(p.text)}</p></section>`).join("") :
      pages.map((paragraphs, index) => paragraphs.length ? `<section>${byPage ? `<h3>第 ${index + 1} 张图</h3>` : ""}
      ${paragraphs.map((lines, paragraph) => `<p data-annotation="image-text:${index}:${paragraph}">${esc(lines.join("\n"))}</p>`).join("")}</section>` : "").join("")}</div>` : ""}`;
}

async function recognizeImageText(button) {
  const id = route.arg;
  button.disabled = true;
  await run(async () => {
    await request(`/contents/${id}/image-text`, "POST");
    if (route.name === "research" && route.arg === id) await refreshResearchDocument();
  });
  if (button.isConnected) button.disabled = false;
}

function aiPanel(f) {
  const analyses = (f.analyses || []).filter((analysis) => analysis.kind !== "full" || analysis.agent_id || !currentOverview(f));
  if (!analyses.length) return '<p class="muted">暂无历史分析。</p>';
  return analyses.map((analysis) => {
    if (!["full", "historical_full"].includes(analysis.kind)) return `<section class="ai-sec${analysis.agent_id ? " agent" : ""}" data-read data-layer="ai">
      <header><span class="ai-badge${analysis.agent_id ? " agent" : ""}">${esc(analysis.author)}</span></header><p>${esc(analysis.body)}</p>
      <small>${dateText(analysis.created)}</small><button class="adopt" onclick="adoptAnalysis('${analysis.id}', null)">采纳为灵感</button></section>`;
    const body = JSON.parse(analysis.body);
    return `<section class="ai-sec" data-read data-layer="ai"><header><span class="ai-badge">摘要</span></header>
      <p>${esc(body.summary)}</p><small>${esc(analysis.model || analysis.author)} · ${dateText(analysis.created)}</small></section>
    ${body.points?.length ? `<section class="ai-sec" data-read data-layer="ai"><header><span class="ai-badge">核心观点，附原话</span></header>
      <ol>${body.points.map((point, i) => `<li><p>${esc(point.text)}</p>${point.quote ? workCitation(point, Boolean(body.version && body.version === f.work_ai?.version)) : ""}
      <button class="adopt" onclick="adoptAnalysis('${analysis.id}', ${i})">采纳为灵感</button></li>`).join("")}</ol></section>` : ""}
    ${Array.isArray(body.topics) && body.topics.length ? `<section class="ai-sec" data-read data-layer="ai"><header><span class="ai-badge">可延伸的选题</span></header><ul>${body.topics.map((topic) => `<li>${esc(topic)}</li>`).join("")}</ul></section>` : ""}`;
  }).join("");
}
async function adoptAnalysis(id, index) {
  const f = item(route.arg);
  const analysis = f.analyses.find((entry) => entry.id === id);
  const body = index != null ? JSON.parse(analysis.body) : null;
  const point = body?.points[index];
  pending = { fid: f.id, quote: point?.quote, t: body?.version === f.work_ai?.version ? point?.start : null, analysis_id: id };
  if (!await openDrawer("notes", true)) return;
  $("#panelText").value = point?.text || analysis.body;
  syncComposer();
}
// —— 播放与文稿同步 ——
function setT(t) {
  const body = $("#transcript");
  const cues = body ? transcriptCues(body) : [];
  const active = cues.findLast((node) => +node.dataset.t <= t);
  const previous = $("#transcript .now");
  if (previous !== active) {
    previous?.classList.remove("now");
    active?.classList.add("now");
  }
  return active;
}
function togglePlay() {
  const video = $("#actualVideo");
  if (!video) return $(".rp-load")?.click();
  toggleVideo(video);
}
function stopPlay() {
  $("#actualVideo")?.pause();
  const playback = R.playback;
  if (!playback?.online) return;
  if (playback.online.pause) return playback.online.pause();
  // Official embeds without a pause API must be removed to stop hidden audio.
  playback.resetOnline();
}
function seek(t) {
  if (!Number.isFinite(t) || t < 0 || item(route.arg)?.kind !== "video") return;
  if (R.deep) {
    toggleDeep(false);
    setT(t)?.scrollIntoView({ block: "center" });
  }
  R.playback.following = true;
  R.floatDismissed = false;
  const video = $("#actualVideo");
  if (!video) { R.playback.active = setT(t); return R.playback.jump(t); }
  R.seek = { id: route.arg, time: t };
  resumeResearchVideo();
}

function applyResearchSeek(video) {
  const jump = R.seek;
  if (!jump || jump.id !== route.arg || video !== $("#actualVideo") ||
      video.readyState < HTMLMediaElement.HAVE_METADATA) return;
  const t = Number.isFinite(video.duration) ? Math.min(jump.time, video.duration) : jump.time;
  if (video.currentTime !== t) video.currentTime = t;
  if (jump.playing) video.play().catch(() => {});
  R.seek = null;
  setT(t);
  onScroll();
}

function resumeResearchVideo() {
  const video = $("#actualVideo");
  if (!video) return;
  applyResearchSeek(video);
  if (video.paused) video.play().catch((error) => {
    if (!["NotAllowedError", "AbortError"].includes(error.name)) toast("视频暂不可播放，可打开原链接。");
  });
}

let transcriptPointerStart = null;
function trackTranscriptPointer(event) {
  if (event.type === "pointerdown") {
    transcriptPointerStart = event.target.closest("[data-cue], .edited-paragraph [data-t]")
      ? { x: event.clientX, y: event.clientY, dragged: false } : null;
  } else if (transcriptPointerStart && event.buttons & 1 &&
             Math.hypot(event.clientX - transcriptPointerStart.x, event.clientY - transcriptPointerStart.y) > 4) {
    transcriptPointerStart.dragged = true;
  }
}
function followTranscriptClick(event) {
  if (event.target.closest("[data-mark]")) return;
  const cue = event.target.closest("[data-cue], [data-cue-key]");
  const passage = event.target.closest(".edited-paragraph [data-t]");
  if (!cue && !passage) return;
  if (event.type === "keydown") {
    if (event.target !== (cue || passage) || !["Enter", " "].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
  } else {
    const dragged = transcriptPointerStart?.dragged;
    transcriptPointerStart = null;
    if (dragged || getSelection()?.isCollapsed === false && !event.target.closest(".tts")) return;
  }
  seek(Number((cue || passage).dataset.t));
}

// —— 视频三态 ——
function onScroll() {
  const slot = $("#vslot"); if (!slot || R.deep) return;
  if (document.fullscreenElement) return;
  const slotRect = slot.getBoundingClientRect();
  const visibleHeight = slotRect.bottom - $("#topbar").getBoundingClientRect().bottom;
  // Leave enough of the picture visible to see where the small player comes from.
  const atEnd = scrollY > 0 && scrollY + innerHeight >= document.scrollingElement.scrollHeight - 1;
  const threshold = slotRect.height * (R.floated || atEnd ? .5 : .32);

  if (R.floated && visibleHeight > threshold) dock(true);
  else if (!R.floated && visibleHeight <= threshold && !R.floatDismissed) floatNow();
}

let playerFlight, downloadFlight;
function movePlayer(player, changeLayout, travel) {
  const from = player.getBoundingClientRect();
  const button = $(".video-download");
  const buttonFrom = button.getBoundingClientRect();
  playerFlight?.cancel();
  downloadFlight?.cancel();
  changeLayout();
  if (!travel || reduced) return;
  const to = player.getBoundingClientRect();
  if (!from.width || !to.width) return;
  const visible = from.bottom > 0 && from.top < innerHeight;
  // A seek can skip the entire stage. In that case arrive locally at the destination.
  const transform = visible
    ? `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width})`
    : "translateY(-12px)";
  const timing = { duration: visible ? 560 : 220, easing: "cubic-bezier(.45,0,.1,1)" };
  playerFlight = player.animate([{ transform }, { transform: "none" }], timing);
  if (button.hidden) return;
  const dest = button.getBoundingClientRect();
  const travelButton = visible
    ? `translate(${buttonFrom.left - dest.left}px, ${buttonFrom.top - dest.top}px)`
    : "translateY(-12px)";
  downloadFlight = button.animate([{ transform: travelButton }, { transform: "none" }], timing);
}
function floatNow() {
  const player = $("#rplayer");
  if (!player) return;
  R.floated = true;
  R.floatPosition = S.get("float", null);
  movePlayer(player, () => {
    player.classList.add("floating", "glass");
    restoreFloatingPosition();
  }, true);
}
function dock(travel = false) {
  const player = $("#rplayer");
  if (!player || !R.floated) return;
  R.floated = false;
  movePlayer(player, () => {
    document.documentElement.style.removeProperty("--iris-float-bottom");
    player.classList.remove("floating", "glass");
    player.removeAttribute("style");
  }, travel);
}
function closeFloat() { R.floatDismissed = true; R.seek = null; stopPlay(); dock(); }
function toggleDeep(on = !R.deep) {
  R.deep = on;
  if (on) { R.seek = null; stopPlay(); dock(); }
  $("#research").classList.toggle("deep", on);
  $("#backVideo").hidden = !on;
  if (on) $("#transcript").scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
}
function backToVideo() { toggleDeep(false); scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" }); }

// The same media element stays mounted. Only the floating layer moves.
function playerRatio() {
  return Number($("#vslot").style.getPropertyValue("--player-ratio")) || 16 / 9;
}

function placeFloating(player, left, top, width) {
  const button = $(".video-download");
  const rect = immersivePlayer.floatingRect(left, top, width, innerWidth, innerHeight, !button.hidden, playerRatio());
  const { x, y, height } = rect;
  Object.assign(player.style, { left: x + "px", top: y + "px", width: rect.width + "px", height: height + "px" });
  if (rect.button) Object.assign(button.style, { left: rect.button.x + "px", top: rect.button.y + "px" });
  const nearLauncher = x + rect.width > innerWidth - 176 && y + height > innerHeight - 145;
  document.documentElement.style.setProperty("--iris-float-bottom", nearLauncher ? (innerHeight - y + 8) + "px" : "18px");
}

function restoreFloatingPosition() {
  const player = $("#rplayer.floating");
  if (!player || R.draggingFloat) return;
  const saved = R.floatPosition;
  // Older builds persisted a negative bottom from the full-height fixed layer.
  const pos = saved && Number.isFinite(saved.w) && saved.w > 0 &&
    [saved.right, saved.bottom].every(n => Number.isFinite(n) && n >= -0.1) ? saved : null;
  // Keep the preferred height across videos, including a change of orientation.
  const preferred = Number.isFinite(pos?.h) && pos.h > 0 ? pos.h * playerRatio() : pos?.w;
  const width = innerWidth <= 600 && pos?.viewport !== innerWidth ? 200 : preferred ?? Math.min(540, 230 * playerRatio());
  // Legacy offsets were measured from an inset reading area.
  const right = pos?.viewport ? pos.right : (pos?.right ?? 28) + 64;
  const bottom = pos?.viewport ? pos.bottom : (pos?.bottom ?? 28) + 76;
  const box = immersivePlayer.floatingRect(0, 0, width, innerWidth, innerHeight, !$(".video-download").hidden, playerRatio());
  placeFloating(player, innerWidth - right - box.width, innerHeight - bottom - box.height, box.width);
}

addEventListener("resize", restoreFloatingPosition, { passive: true });

function dragger(handle, onStart, onMove, onEnd) {
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !e.isPrimary || R.draggingFloat) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    onStart();
    const move = (event) => {
      if (event.pointerId === e.pointerId) onMove(event.clientX - e.clientX, event.clientY - e.clientY);
    };
    const end = (event) => {
      if (event.pointerId !== e.pointerId) return;
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", move);
      handle.removeEventListener("lostpointercapture", end);
      onEnd();
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", move);
    handle.addEventListener("lostpointercapture", end);
  });
}

function wireFloat() {
  const player = $("#rplayer");
  let initial;
  const start = () => {
    R.draggingFloat = true;
    playerFlight?.cancel();
    initial = player.getBoundingClientRect();
    downloadFlight?.cancel();
    placeFloating(player, initial.left, initial.top, initial.width);
  };
  const save = () => {
    R.draggingFloat = false;
    if (!player.isConnected || !R.floated) return;
    const rect = player.getBoundingClientRect();
    R.floatPosition = { right: Math.max(0, innerWidth - rect.right), bottom: Math.max(0, innerHeight - rect.bottom), w: rect.width, h: rect.height, viewport: innerWidth };
    S.set("float", R.floatPosition);
    restoreFloatingPosition();
  };
  dragger($("#grip"), start, (dx, dy) => {
    if (R.floated) placeFloating(player, initial.left + dx, initial.top + dy, initial.width);
  }, save);
  dragger($("#rpResize"), start, (dx, dy) => {
    if (!R.floated) return;
    const heightDelta = dy * playerRatio();
    const delta = Math.abs(dx) >= Math.abs(heightDelta) ? dx : heightDelta;
    const limit = Math.min(innerWidth - initial.left, (innerHeight - initial.top) * playerRatio(), 720);
    placeFloating(player, initial.left, initial.top, Math.min(initial.width + delta, limit));
  }, save);
}
function wireResearchVideo(swapping = false) {
  const video = $("#actualVideo");
  const player = $("#rplayer");
  if (!player) return;
  if (!swapping) R.floated = false;
  const playback = R.playback;
  if (video) wireVideo(player, { float: () => {
    R.floatDismissed = false;
    if (video.paused) toggleVideo(video);
    if (!R.floated) floatNow();
    $("#research-document").scrollIntoView({ block: "start" });
    onScroll();
  }, onTime: time => playback.tick(time, !video.paused) });
  video?.addEventListener("loadedmetadata", () => applyResearchSeek(video));
  video?.addEventListener("play", () => { R.floatDismissed = false; onScroll(); });
  for (const event of ["pause", "ended"]) video?.addEventListener(event, () => {
    if ($("#actualVideo") === video) R.seek = null;
  });
  watchVideoReading(video);
  if (!swapping) wireFloat();
  onScroll();
}

function researchMounted(id) {
  const f = readerDetail(id);
  if (!f || researchDetailId !== id) return;
  if (f.card_only && !f.cloudFeedId) loadPostOriginal(id);
  syncNoteLauncher(f);
  syncSplitTop();
  ambient(f.kind !== "video" && f.cover ? coverStyle(f.cover) : null);
  mountVideoDescription($(".video-description"));
  if (!f.commentary && (!f.cloudFeedId || f.cloudMember)) startReading(f);
  R.playback?.dispose();
  R.playback = f.kind === "video" ? new ReaderPlayback(f) : null;
  wireResearchVideo();
  R.playback?.mount();
  if (f.kind === "article") updateArticleLanguage(f, R.chinese);
  else if (R.chinese) pairReading(f, $("#transcript"), true);
  const documentPanel = $("#research-document");
  documentPanel?.addEventListener("pointerdown", trackTranscriptPointer);
  documentPanel?.addEventListener("pointermove", trackTranscriptPointer);
  documentPanel?.addEventListener("click", followTranscriptClick);
  documentPanel?.addEventListener("keydown", followTranscriptClick);
  updateReadStatus(f);
  if (!f.commentary && (!f.cloudFeedId || f.cloudMember)) renderAnnotations(f);
  if (!workRound && hasResearchQueue() && !researchQueue.includes(id)) researchQueue = researchFeed().map((entry) => entry.id);
  updateResearchQueue();
  const video = $("#actualVideo");
  const anchor = new URLSearchParams(location.hash.split("?")[1]).get("idea");
  const note = D.ideas.find((entry) => entry.id === anchor);
  if (note?.anchor && (!note.quote || !locateIdea(note.id, true))) {
    if (note.anchor.image != null) gi = note.anchor.image;
    if (note.t != null) {
      if (video) seek(note.t);
      else requestAnimationFrame(() => setT(note.t));
    } else if (note.anchor.paragraph != null) {
      $("[data-i='" + Number(note.anchor.paragraph) + "']")?.scrollIntoView({ block: "center" });
    }
  }
  if (irisOrigin?.from === id) {
    irisOrigin = null;
    openDrawer("ai", false, "", false);
  } else if (irisOrigin?.to === id && !$("#iris-return")) {
    const back = document.createElement("button");
    back.id = "iris-return";
    back.className = "btn sm";
    back.textContent = "返回 " + irisProfile.name + " 对话";
    back.onclick = () => history.back();
    $(".research-main")?.prepend(back);
    if (note && !note.quote) openDrawer("notes", false, "", false).then(open => { if (open) showIdeaCard(note.id); });
  }
  if (irisPendingSource?.content_id === id) followIrisCitation();
  $("#ambient").classList.add("top-only");
  if (readerMotion?.opening) {
    const cover = $("#reader .x-cover");
    const image = readerMotion.column.querySelector(returnPosition.selector + " .article-art img");
    if (cover && image?.naturalWidth && image.src === cover.src) {
      cover.style.aspectRatio = "auto " + image.naturalWidth + "/" + image.naturalHeight;
    }
    startReaderMotion();
    if (!document.documentElement.hasAttribute("data-pointer-focus")) {
      $(".reader-nav button, #topbar .reader-back")?.focus({preventScroll:true});
    }
  }
}
function researchKeys(e) {
  if (e.shiftKey) return;
  if (workRound && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    e.preventDefault();
    if (!activeConfirm) stepResearch(e.key === "ArrowRight" ? 1 : -1);
    return;
  }
  if (e.target.closest(".work-dock") && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
    e.preventDefault();
    if (!activeConfirm) stepResearch(e.key === "ArrowRight" ? 1 : -1);
    return;
  }
  if (e.target.closest("button")) return;
  if (e.key === " " && $("#rplayer")) { e.preventDefault(); togglePlay(); }
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") stepResearch(e.key === "ArrowRight" ? 1 : -1);
}
// Layout corrections and streaming text can also fire scroll. Only a reader's gesture defers a result.
function readingScrollInput(event) {
  if (route.name !== "research" || !R.waitingDocs?.size || event.target.closest?.(".drawer, .doc-stream, #overlay")) return;
  if (event.type === "keydown" && !["PageDown", "PageUp", "ArrowDown", "ArrowUp", "Home", "End", " "].includes(event.key)) return;
  if (event.type === "pointerdown" && event.clientX < document.documentElement.clientWidth) return;
  for (const wait of R.waitingDocs.values()) {
    if (!(performance.now() - wait.inputAt < 1800)) wait.y = scrollY;
    wait.inputAt = performance.now();
  }
}
for (const type of ["wheel", "touchmove", "keydown", "pointerdown"]) {
  addEventListener(type, readingScrollInput, { passive: true, capture: true });
}
let positionFrame = 0;
function refreshScrollPosition() {
  if (route.name !== "research" || positionFrame) return;
  positionFrame = requestAnimationFrame(() => {
    positionFrame = 0;
    if (route.name !== "research") return;
    for (const wait of R.waitingDocs?.values() || []) {
      if (performance.now() - wait.inputAt < 1800 && Math.abs(scrollY - wait.y) > 3) wait.deferred = true;
    }
    onScroll();
  });
}
addEventListener("scroll", refreshScrollPosition, { passive: true });
addEventListener("resize", refreshScrollPosition, { passive: true });
