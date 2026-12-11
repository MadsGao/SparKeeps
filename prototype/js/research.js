// 共用作品详情：视频与文稿、纯文字、图文及右侧抽屉。
const R = { deep: false, floated: false, floatDismissed: false, mode: "original", chinese: false, seek: null };

let researchDetailId = null;
let researchOrigin = null;

function researchFrom() {
  const from = new URLSearchParams(location.hash.split("?")[1]).get("from");
  return from === "overview" ? "today" : from;
}

function backFromResearch() {
  if (researchExitPending) return;
  const view = $("#view");
  if (view && route.name === "research" && !researchExitPending) {
    researchExitPending = true;
    if (researchUnderlay && !researchUnderlay.isConnected) view.parentElement.insertBefore(researchUnderlay, view);
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const motion = view.animate(reducedMotion
      ? [{ opacity: 1 }, { opacity: 0 }]
      : [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(72px)" }],
      { duration: reducedMotion ? 160 : 240, easing: reducedMotion ? "linear" : "cubic-bezier(.2,.8,.2,1)", fill: "forwards" });
    motion.finished.catch(() => {}).then(() => {
      motion.cancel();
      researchExitPending = false;
      finishBackFromResearch();
    });
    return;
  }
  finishBackFromResearch();
}
let researchExitPending = false;
function finishBackFromResearch() {
  const from = researchFrom();
  if (researchOrigin) history.back();
  else location.hash = ({ creators: "#/creators", overview: "#/overview", ideas: "#/ideas", favorites: "#/favorites", "favorite-ideas": "#/favorites/ideas" })[from] || "#/today";
}

function pageResearch(id) {
  const f = D.details[id];
  researchDetailId = f ? id : null;
  if (!f) {
    renderTop('<div class="crumb"><b>研究</b></div>');
    const entry = item(id) || D.recent.find(work => work.id === id);
    if (entry && workFlight && ["video", "image"].includes(entry.kind) && entry.cover) {
      const poster = entry.kind === "video"
        ? `<div class="vslot" style="background: center / contain no-repeat #000 ${esc(coverStyle(entry.cover))}; border-radius: var(--r-float)"></div>`
        : `<div class="article img-article"><div class="gal-frame"><div class="gal-main"><img src="${esc(entry.cover)}" alt=""></div></div></div>`;
      return `<div class="reader reader-preview">${poster}<p class="muted" role="status">正在读取作品…</p></div>`;
    }
    return '<div class="research-loading muted" role="status">正在读取作品…</div>';
  }
  const from = researchFrom();
  if (R.work !== id) Object.assign(R, { work: id, mode: "original", chinese: false, pointsOpen: false, waitingDocs: new Map() });
  const origin = ({ creators: "博主", overview: "概览", history: "内容库历史", ideas: "灵感", favorites: "收藏", "favorite-ideas": "收藏 · 灵感" })[from] || "内容库";
  R.deep = false; R.floated = false;
  const compactDock = ["article", "video"].includes(f.kind);
  renderTop(`${compactDock ? "" : `<button class="ibtn" onclick="backFromResearch()" title="返回 Esc" aria-label="返回">${ic("back")}</button>`}
    <div class="crumb"><span>${origin}</span><span>/</span><b class="r-crumb">${esc(previewText(workTitle(f.title), 18))}</b>${f.kind === "video" ? '<small id="doc-position" hidden></small>' : ""}</div>`);
  $("#topbar .top-right").insertAdjacentHTML("afterbegin", `
    <button class="btn sm" onclick="openDrawer()">${ic("pen")}记一笔</button>
    ${compactDock ? "" : `<button id="research-bookmark" class="btn sm" aria-pressed="false" onclick="contentAction('${f.id}','favorite',this)"></button>`}
    <button id="research-disposition" class="btn sm ghost"></button>
    `);
  const body = { xpost: researchXPost, article: researchXArticle, video: researchVideo, text: researchText, image: researchImage }[f.kind](f, cr(f.c));
  return `<div class="research${$("#drawer.on") && drawerState.id === id ? " drawer-open" : ""}" id="research">
    <div class="research-main">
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
            ${compactDock ? `<i class="dock-separator" aria-hidden="true"></i><button class="dock-back" aria-label="返回" title="返回" onclick="backFromResearch()">${ic("left")}</button><button id="research-bookmark" class="dock-bookmark" aria-label="收藏" title="收藏" aria-pressed="false" onclick="contentAction('${f.id}','favorite',this)"></button><button class="confirm-control dock-delete" type="button" aria-label="删除" aria-expanded="false" onclick="confirmAction(event,this,'删除',()=>deleteCurrentArticle('${f.id}'))">${ic("trash")}<span class="confirm-word">确认删除</span></button><i class="dock-separator" aria-hidden="true"></i>` : ""}
            <button class="dock-next" aria-label="下一条" title="下一条" onclick="stepResearch(1)">${ic("back")}</button>
          </div>
        </div></nav>` : ""}
    </div>
    <div class="research-side"><aside class="drawer glass" id="drawer" aria-label="作品详情侧栏" inert></aside></div>
  </div>`;
}

async function deleteCurrentArticle(id) {
  const current = D.details[id];
  await request((current?.creator_id && current?.subscription_verified ? "/subscriptions/posts/" : "/contents/") + id, "DELETE");
  const queue = researchFeed();
  const index = queue.findIndex(row => row.id === id);
  deletedArticleFocus = queue[index + 1]?.id || queue[index - 1]?.id || "heading";
  const oldCard = researchUnderlay?.querySelector(`[data-feed-id="${CSS.escape(id)}"]`);
  if (oldCard) setTimeout(() => oldCard.classList.add("underlay-deleting"), matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 160);
  for (const key of ["feed", "history", "contents", "favoriteWorks", "recent"]) D[key] = D[key].filter(row => row.id !== id);
  for (const state of subscriptions.values()) state.rows = state.rows.filter(row => row.id !== id);
  delete D.details[id];
  backFromResearch();
}

function head(f, c) {
  const original = `<a class="muted r-orig" href="${esc(f.url)}" target="_blank" rel="noreferrer">${ic("external")}原链接</a>`;
  const video = f.kind === "video";
  return `<header class="r-head">
    <div class="r-meta">${avatar(c)}${src(c, f.ago)}<span class="kind">${KIND[f.kind]}</span><span id="research-reading"></span>${f.pick ? `<span class="ai-badge">${f.pick}</span>` : ""}${video ? original : ""}</div>
    <h1 class="serif" data-annotation="title">${esc(workTitle(f.title))}</h1>
    ${f.tags.length || !video ? `<div class="r-tags">${tagList(f.tags)}${video ? "" : original}</div>` : ""}
  </header>`;
}

function researchVideo(f, c) {
  R.document = researchDocument(f);
  $("#topbar").insertAdjacentHTML("beforeend", '<div class="doc-progress-line" hidden><i></i></div>');
  const wash = S.get("ambient", true) && f.cover ? coverStyle(f.cover) : "none";
  return `<div class="video-stage" style="--cover-wash:${esc(wash)}"><div class="vslot" id="vslot">${researchPlayer(f)}</div></div>
  <button class="back-video glass" id="backVideo" onclick="backToVideo()" hidden>${ic("play")}返回视频</button>
  <div class="article video-paper">${head(f, c)}
    ${workDescription(f)}
    ${workOverview(f)}
    <div id="research-document">${R.document.heading}${R.document.tools}<div class="doc-status">${R.document.status}</div>${R.document.body}${R.document.footer}</div>
  </div>`;
}

function researchPlayer(f) {
  return `<div class="rplayer" id="rplayer">
    ${f.media ? `<video id="actualVideo" preload="metadata" playsinline src="${esc(f.media)}" poster="${esc(f.cover)}"></video>
      <button class="rp-play" aria-label="播放">${ic("play")}</button>` :
      `<div class="media${f.cover ? "" : " media-empty"}" style="background-image:${esc(coverStyle(f.cover))}"></div>${videoLoadControl(f, "rp-play")}`}
    <div class="rp-float-bar"><span class="grip" id="grip" title="拖动小窗">${ic("moreV")}</span><button onclick="closeFloat()" aria-label="关闭小窗">${ic("x")}</button></div>
    ${f.media ? videoBar(f.duration) : ""}
    <span class="rp-resize" id="rpResize" title="拖动缩放小窗"></span>
  </div>`;
}

function workDescription(f) {
  const description = (f.description || f.body || f.title).trim();
  const title = workTitle(f.title);
  const caption = description.startsWith(title) ? description.slice(title.length).replace(/^[\s|｜]+/, "") : description;
  if (!caption) return "";
  return `<details class="r-description"><summary>作品简介 <span class="r-desc-preview">${esc(caption)}</span></summary>
    <p data-annotation="description">${esc(caption)}</p></details>`;
}

function researchDocument(f) {
  const segments = f.transcript?.segments || [];
  const ai = f.work_ai || {};
  const docs = ai.documents || {};
  const timeline = R.mode === "timeline" || (R.mode === "edited" && !docs.edited && R.fallbackView === "timeline");
  const chinese = R.chinese && ai.translatable;
  const task = R.mode === "edited" ? (chinese ? "edited_zh" : "edited") : "translation";
  const needs = R.mode === "edited" && !docs.edited ? "edited" : (R.mode === "edited" || chinese) ? task : null;
  const busy = needs && busyWorkDocument(ai, needs);

  const translated = chinese && docs.translation;
  const cues = translated ? segments.map((cue, i) => ({ ...cue, text: translated[i]?.text ?? cue.text })) : segments;
  const edited = R.mode === "edited" && (docs[task] || docs.edited);
  const cueVersion = translated ? "translation" : "original";
  const editedVersion = docs[task] === edited && task === "edited_zh" ? "edited_zh" : "edited";
  const paras = edited ? edited.map((p) => `<section class="edited-paragraph" data-layer="ai" data-read>
      ${p.heading ? `<h3 data-t="${p.start}" data-annotation="${editedVersion}:${p.index}:heading" data-reading-text>${esc(p.heading)}</h3><button class="transcript-cue-key" type="button" data-cue-key data-t="${p.start}" aria-label="跳到 ${mmss(p.start)}：${esc(p.heading)}"></button>` : ""}<p data-i="${p.index}" data-end-i="${p.end_index}" data-t="${p.start}" data-annotation="${editedVersion}:${p.index}" data-reading-text>${esc(p.text)}</p><button class="transcript-cue-key" type="button" data-cue-key data-t="${p.start}" aria-label="跳到 ${mmss(p.start)}：${esc(p.text)}"></button></section>`).join("") : timeline
    ? cues.map((cue, i) => `<p class="tp" data-cue data-t="${cue.start}" data-i="${i}">
        <button class="tts num" aria-label="跳到 ${mmss(cue.start)}">${mmss(cue.start)}</button><span data-annotation="${cueVersion}:${i}" data-reading-text>${esc(cue.text)}</span></p>`).join("")
    : transcriptParagraphs(cues, cueVersion);
  const taskStatus = needs ? workDocumentControl(ai, needs, { edited: "生成 AI 整理稿", translation: "生成中文译文", edited_zh: "翻译整理稿" }[needs]) : "";
  const fallback = edited ? "原语言整理稿" : translated ? "中文译文" : "原稿";
  const hasAction = needs && !busy && !["failed", "waiting"].includes(workDocumentJob(ai, needs)?.state);
  const status = busy ? `<div class="doc-wait" data-doc-wait="${needs}">
    <div class="doc-wait-caption">${taskStatus}<span>可继续阅读${fallback}</span></div>
    <div class="doc-wait-track" aria-hidden="true"></div>
    <details class="doc-first-passage" hidden><summary>生成中预览<span class="doc-excerpt"></span></summary><div class="doc-stream"></div></details></div>` :
    taskStatus && !hasAction ? `<div class="work-ai-status">${taskStatus}</div>` : "";
  const source = f.transcript?.engine === "platform" ? "平台字幕" : ["本地转写", f.transcript?.model].filter(Boolean).join(" · ");
  const heading = `<div class="doc-bar"><div class="doc-heading"><h2>完整文稿</h2>
    <span class="doc-action">${hasAction ? taskStatus : ""}</span>
    ${f.transcript ? `<details class="doc-source"><summary>来源</summary><small>${esc(source)}</small></details>` : transcriptStatus(f)}</div></div>`;
  const tools = `<div class="doc-tools">
    ${segments.length ? `<div class="seg glass transcript-modes" role="group" aria-label="文稿显示方式">
      ${[["original", "原始文稿"], ["edited", "AI 整理稿"], ["timeline", "时间轴"]].map(([mode, label]) =>
        `<button data-mode="${mode}" class="${R.mode === mode ? "on" : ""}" aria-pressed="${R.mode === mode}" onclick="setTranscriptView('${mode}')">${label}</button>`).join("")}</div>` : ""}
    ${ai.translatable ? `<button class="btn sm" data-translation aria-pressed="${R.chinese}" onclick="toggleTranscriptLanguage()">${R.chinese ? "查看原文" : "译为中文"}</button>` : ""}</div>`;
  const body = `<div class="transcript${timeline ? "" : " continuous"}" id="transcript" data-view="${edited ? "edited" : timeline ? "timeline" : "original"}" data-chinese="${Boolean(edited ? editedVersion === "edited_zh" : translated)}" data-reading-track="transcript">${paras}</div>`;
  const footer = segments.length ? '<div class="transcript-footer"><button class="btn sm" onclick="openDrawer(\'ai\')">就这篇文稿问助理</button></div>' : '<div class="transcript-footer" hidden></div>';
  return { heading, tools, status, body, footer, hasModes: Boolean(segments.length), canTranslate: Boolean(ai.translatable) };

}

function transcriptParagraphs(segments, version, interactive = true) {
  const paragraphs = [];
  let parts = [], length = 0, previous = null;
  segments.forEach((cue, index) => {
    const size = Array.from(cue.text).length;
    const pause = previous ? cue.start - (previous.end ?? previous.start) : 0;
    if (parts.length && ((length >= 52 && pause >= .75) ||
        (length >= 95 && /[。！？.!?]\s*$/u.test(previous.text)) || length + size > 155)) {
      paragraphs.push(parts.join(""));
      parts = [];
      length = 0;
    }
    if (parts.length && /[A-Za-z0-9,.!?;:]$/.test(previous.text) && /^[A-Za-z0-9]/.test(cue.text)) parts.push(" ");
    parts.push(interactive ? `<span class="transcript-cue" title="跳到 ${mmss(cue.start)}" data-cue data-t="${cue.start}" data-i="${index}" data-annotation="${version}:${index}">${esc(cue.text)}</span><button class="transcript-cue-key" type="button" data-cue-key data-t="${cue.start}" aria-label="跳到 ${mmss(cue.start)}：${esc(cue.text)}"></button>` :
      `<span data-annotation="${version}:${index}">${esc(cue.text)}</span>`);
    length += size;
    previous = cue;
  });
  if (parts.length) paragraphs.push(parts.join(""));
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

function showTranscriptPosition() {
  const label = $("#doc-position");
  if (!label) return;
  const line = $(".doc-progress-line");
  const anchor = transcriptAnchor();
  label.hidden = line.hidden = !anchor;
  if (!anchor) return;
  const count = item(route.arg)?.transcript?.segments?.length || 1;
  const atEnd = $("#transcript").getBoundingClientRect().bottom <= innerHeight + 1;
  const percent = atEnd ? 100 : Math.min(99, Math.floor(100 * anchor.source / count));
  const text = `文稿 ${percent}%`;
  if (label.textContent !== text) label.textContent = text;
  line.firstElementChild.style.transform = `scaleX(${percent / 100})`;
}

const transcriptRest = { opacity: 1, transform: "none", "--timecode-opacity": 1 };

function updateResearchDocument(f, immediate = false) {
  const container = $("#research-document");
  if (!container || f.kind !== "video") return;
  const next = researchDocument(f), prev = R.document;
  const old = $("#transcript");
  const anchor = transcriptAnchor();
  const status = $(".doc-status", container);
  const shownBody = old.shownBody ?? prev.body;
  // Keep the space occupied by the waiting message until the outgoing text has faded.
  const collapseOnSwap = !next.status && status.hasChildNodes() && next.body !== shownBody;
  if (prev.heading !== next.heading) {
    const sourceOpen = $(".doc-source", container)?.open;
    $(".doc-bar", container).outerHTML = next.heading;
    if (sourceOpen && $(".doc-source", container)) $(".doc-source", container).open = true;
  }
  if (prev.tools !== next.tools) {
    const tools = $(".doc-tools", container);
    if (prev.hasModes !== next.hasModes || prev.canTranslate !== next.canTranslate) {
      tools.outerHTML = next.tools;
    } else {
      for (const button of tools.querySelectorAll("[data-mode]")) {
        const active = button.dataset.mode === R.mode;
        button.classList.toggle("on", active);
        button.setAttribute("aria-pressed", String(active));
      }
      const translation = tools.querySelector("[data-translation]");
      if (translation) {
        translation.setAttribute("aria-pressed", String(R.chinese));
        translation.textContent = R.chinese ? "查看原文" : "译为中文";
      }
    }
  }
  if (!collapseOnSwap && (prev.status !== next.status || (!next.status && status.hasChildNodes()))) {
    status.innerHTML = next.status;
  }
  if (prev.footer !== next.footer) $(".transcript-footer", container).outerHTML = next.footer;
  R.document = next;
  if (next.body === old.targetBody && !immediate) {
    if (prev.status !== next.status || prev.tools !== next.tools) restoreTranscriptAnchor(anchor, old);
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
    showTranscriptPosition();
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
    renderAnnotations(f);
    setT($("#actualVideo")?.currentTime ?? -1);
    restoreTranscriptAnchor(position, body);
    showTranscriptPosition();
    if (animate && !reduced) {
      const timeline = body.dataset.view === "timeline";
      const frames = [{ opacity: .06, transform: timeline ? "none" : "translateY(4px)", "--timecode-opacity": 0 }];
      if (timeline) frames.push({ offset: .32, "--timecode-opacity": 0 });
      frames.push(transcriptRest);
      body.viewMotion = body.animate(frames, { duration: 180, easing: "cubic-bezier(.28,.64,.28,1)" });
    }
  };
  restoreTranscriptAnchor(anchor, old);
  if (!animate) return swap();
  const frames = [from];
  if (old.dataset.view === "timeline") frames.push({ offset: .50, "--timecode-opacity": 0 });
  frames.push({ opacity: .06, transform: "none", "--timecode-opacity": 0 });
  const exit = old.animate(frames, { delay: 24, duration: 100, easing: "ease-in", fill: "both" });
  old.viewMotion = exit;
  exit.finished.then(() => { if (old.viewMotion === exit) swap(); }, () => {});
}

function setTranscriptView(mode) {
  if (R.mode === mode) return;
  for (const wait of R.waitingDocs.values()) wait.deferred = true;
  R.fallbackView = $("#transcript")?.dataset.view;
  R.mode = mode;
  const f = item(route.arg);
  updateResearchDocument(f);
  const docs = f.work_ai?.documents || {};
  const requested = mode === "edited" ? (R.chinese && docs.edited ? "edited_zh" : "edited") : R.chinese ? "translation" : null;
  const wait = R.waitingDocs.get(requested);
  if (wait) Object.assign(wait, { deferred: false, y: scrollY, mode, chinese: R.chinese });
  if (mode === "edited" && !docs.edited) generateWorkDocument("edited", false, true);
  else if (R.chinese) generateWorkDocument(mode === "edited" ? "edited_zh" : "translation", false, true);
}

function toggleTranscriptLanguage() {
  for (const wait of R.waitingDocs.values()) wait.deferred = true;
  R.chinese = !R.chinese;
  const f = item(route.arg);
  updateResearchDocument(f);
  if (R.chinese) generateWorkDocument(R.mode === "edited" ? (f.work_ai?.documents.edited ? "edited_zh" : "edited") : "translation", false, true);
}

function settleDocumentWaits(f) {
  for (const [task, wait] of R.waitingDocs || []) {
    const ai = f.work_ai;
    if (!ai || ai.version !== wait.version || ["failed", "waiting"].includes(ai.jobs?.[task]?.state)) {
      R.waitingDocs.delete(task);
      continue;
    }
    if (!ai.documents?.[task]) continue;
    R.waitingDocs.delete(task);
    if (!wait.deferred) continue;
    // The reader moved on while the result was coming in. Leave the visible source in place.
    if (R.mode === wait.mode && R.chinese === wait.chinese) {
      const body = $("#transcript");
      R.mode = body?.dataset.view || "original";
      R.chinese = body?.dataset.chinese === "true";
    }
    toast(task === "edited" ? "整理稿已就绪" : "译文已就绪", {
      label: "查看", run: () => {
        if (currentFid() !== f.id) return;
        R.chinese = wait.chinese;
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
  settleDocumentWaits(f);
  updateReadStatus(f);
  updateResearchDocument(f);
  const overview = $("#work-overview");
  const markup = workOverviewContent(f);
  if (overview && R.overview !== markup) {
    const expanded = new Set([...overview.querySelectorAll("[data-point][open]")].map((point) => point.dataset.point));
    overview.innerHTML = markup;
    overview.querySelectorAll("[data-point]").forEach((point) => { point.open = expanded.has(point.dataset.point); });
    R.overview = markup;
  }
  const slot = $("#vslot");
  const video = $("#actualVideo");
  if (slot && (!video || (!f.media && video.error))) {
    const markup = researchPlayer(f);
    if (R.player !== markup) {
      R.player = markup;
      slot.innerHTML = markup;
      wireResearchVideo();
    }
  }
  const imageText = $("#image-text");
  const textMarkup = imageText && imageTextContent(f);
  if (imageText && R.imageText !== textMarkup) {
    imageText.innerHTML = textMarkup;
    R.imageText = textMarkup;
  }
  refreshDrawer(f);
  renderAnnotations(f);
  if (R.mode === "edited" && R.chinese && f.work_ai?.translatable && f.work_ai.documents.edited) {
    generateWorkDocument("edited_zh", false, true);
  }
}

async function refreshResearchDocument() {
  const id = route.arg;
  const previous = D.details[id];
  if (!previous || researchDetailId !== id) return;
  const current = await loadDetail(id);
  if (route.name !== "research" || route.arg !== id) return;
  updateResearchView(current);
  if (previous.author_avatar !== current.author_avatar) {
    const currentAvatar = $(".r-meta .avatar");
    if (currentAvatar) currentAvatar.outerHTML = avatar(cr(current.c));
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

function researchXArticle(f,c) {
  let paragraph = 0;
  const article = f.article;
  if (!article) return researchText(f,c);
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
  const description = (article.intro || f.description || "").trim();
  return `<article class="article video-paper x-article">${f.cover ? `<img class="x-cover" src="${esc(f.cover)}" alt="">` : ""}<div class="manuscript">${head(f,c)}
    ${description ? `<p class="r-description x-article-description" data-annotation="description">${esc(description)}</p>` : ""}
    ${workOverview(f)}<div class="doc-bar"><div class="doc-heading"><h2>正文</h2></div></div>
    <div class="prose x-body" data-reading-track="article">${body || `<p>正文待补全</p><button class="btn sm" onclick="openIntake(item(route.arg).url)">重新投递</button>`}</div>
    <div class="transcript-footer"><button class="btn sm" onclick="openDrawer('ai')">就这篇文章问助理</button></div></div></article>`;
}

function researchXPost(f, c) {
  const handle = new URL(f.url).pathname.match(/^\/([a-z0-9_]+)\/status\//i)?.[1];
  const published = /^\d{10}$/.test(f.published || "") ? new Date(Number(f.published) * 1000).toLocaleDateString("zh-CN", {year:"numeric",month:"long",day:"numeric",timeZone:"Asia/Shanghai"}) : "";
  return `<article class="article video-paper x-post">
    <header class="r-meta">${avatar(c)}<strong>${esc(c.name)}</strong>${handle && handle !== "i" ? `<span>@${esc(handle)}</span>` : ""}
      ${published ? `<time>${published}</time>` : ""}<span id="research-reading"></span><a class="r-orig" href="${esc(f.url)}" target="_blank" rel="noreferrer">${ic("external")}原帖</a></header>
    ${workArticle(f)}
    <div class="post-images">${f.images.map((url,i) => `<button aria-label="放大第 ${i+1} 张配图" onclick="zoomImage(${i})"><img src="${esc(url)}" alt="帖子配图 ${i+1}"></button>`).join("")}</div>
    <details class="post-summary"><summary>AI 摘要</summary>${workOverview(f)}</details>
    <div class="transcript-footer"><button class="btn sm" onclick="openDrawer('ai')">就这条帖子问助理</button></div>
  </article>`;
}

function researchText(f, c) {
  return `<div class="article text-article">${head(f, c)}
    ${workDescription(f)}${workOverview(f)}${workArticle(f, true)}
  </div>`;
}

function workArticle(f, featureFirst = false) {
  const paragraphs = (f.body || "").trim().split(/\n+/).map((p) => p.trim()).filter(Boolean);
  return `<div class="prose" data-reading-track="article">${paragraphs.map((p, i) => {
    const tag = featureFirst && i === 0 ? "blockquote" : "p";
    return `<${tag}${tag === "blockquote" ? ' class="focus serif"' : ""} data-i="${i}" data-annotation="article:${i}" data-reading-text>${esc(p)}</${tag}>`;
  }).join("")}</div>`;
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
  const image = item(route.arg)?.images[index];
  if (image) openOverlay(`<img alt="作品原图" src="${esc(image)}" class="gallery-original">`, "gallery-reader");
}
let imageDocSelection = {};
function setImageDocMode(mode) {
  imageDocSelection = {id: route.arg, mode};
  updateResearchView(item(route.arg));
  if (mode === "edited") generateWorkDocument("edited", false, true);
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
    <details class="doc-source"><summary>来源</summary><small>本机图片文字识别 · ${f.images.length} 张图</small></details></div></div>
    ${status ? `<p role="status" class="muted">${esc(status)}</p>` : ""}
    ${!active && (!hasText || job?.error) ? `<button class="btn sm" onclick="recognizeImageText(this)">${job?.error ? "重试识图" : "识别图中文字"}</button>` : ""}
    ${hasText ? `<div class="doc-tools"><div class="seg glass transcript-modes" role="group" aria-label="文稿显示方式">${modes.map(([key,label]) =>
      `<button data-mode="${key}" aria-pressed="${key === mode}" class="${key === mode ? "on" : ""}" onclick="setImageDocMode('${key}')">${label}</button>`).join("")}</div></div>
    ${mode === "edited" && !edited ? workDocumentControl(f.work_ai, "edited", "生成整理稿") : ""}
    <div class="transcript continuous">${edited ? edited.map(p => `<section data-read data-layer="ai">${p.heading ? `<h3>${esc(p.heading)}</h3>` : ""}<p data-annotation="image-edited:${p.index}">${esc(p.text)}</p></section>`).join("") :
      pages.map((paragraphs, index) => paragraphs.length ? `<section>${byPage ? `<h3>第 ${index + 1} 张图</h3>` : ""}
      ${paragraphs.map((lines, paragraph) => `<p data-annotation="image-text:${index}:${paragraph}">${esc(lines.join("\n"))}</p>`).join("")}</section>` : "").join("")}</div>
    <div class="transcript-footer"><button class="btn sm" onclick="openDrawer('ai')">就这篇文稿问助理</button></div>` : ""}`;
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
  const cues = $$("#transcript [data-cue]");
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
  if (!video) return contentAction(route.arg, "video");
  toggleVideo(video);
}
function stopPlay() { $("#actualVideo")?.pause(); }
function seek(t) {
  if (!Number.isFinite(t) || t < 0 || item(route.arg)?.kind !== "video") return;
  if (R.deep) {
    toggleDeep(false);
    setT(t)?.scrollIntoView({ block: "center" });
  }
  R.seek = { id: route.arg, time: t };
  R.floatDismissed = false;
  const video = $("#actualVideo");
  if (!video) return loadResearchVideo(route.arg, true);
  resumeResearchVideo();
}

function applyResearchSeek(video) {
  const jump = R.seek;
  if (!jump || jump.id !== route.arg || video !== $("#actualVideo") ||
      video.readyState < HTMLMediaElement.HAVE_METADATA) return;
  const t = Number.isFinite(video.duration) ? Math.min(jump.time, video.duration) : jump.time;
  video.currentTime = t;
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
  const threshold = slotRect.height * (R.floated ? .5 : .32);

  if (R.floated && visibleHeight > threshold) dock(true);
  else if (!R.floated && visibleHeight <= threshold && !R.floatDismissed) floatNow();
}

let playerFlight;
function movePlayer(player, changeLayout, travel) {
  const from = player.getBoundingClientRect();
  playerFlight?.cancel();
  changeLayout();
  if (!travel || reduced) return;
  const to = player.getBoundingClientRect();
  if (!from.width || !to.width) return;
  const visible = from.bottom > 0 && from.top < innerHeight;
  // A seek can skip the entire stage. In that case arrive locally at the destination.
  const transform = visible
    ? `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width})`
    : "translateY(-12px) scale(.98)";
  playerFlight = player.animate([{ transform }, { transform: "none" }], {
    duration: visible ? 560 : 220, easing: "cubic-bezier(.45,0,.1,1)",
  });
}
function floatNow() {
  const player = $("#rplayer");
  if (!player) return;
  R.floated = true;
  R.floatPosition = S.get("float", { right: 28, bottom: 28, w: 380 });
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
  requestAnimationFrame(showTranscriptPosition);
  if (on) $("#transcript").scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
}
function backToVideo() { toggleDeep(false); scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" }); }

// 小窗随阅读区调整，侧栏展开后也能拖动和缩放。
function floatingBounds() {
  const reader = $(".research-main").getBoundingClientRect();
  return { left: Math.max(8, reader.left + 12), right: Math.min(innerWidth, reader.right) - 12,
    top: $("#topbar").getBoundingClientRect().bottom + 10, bottom: innerHeight - (innerWidth <= 600 ? 8 : 12) };
}

function placeFloating(player, left, top, width, bounds = floatingBounds()) {
  const limit = Math.max(1, Math.min(bounds.right - bounds.left, (bounds.bottom - bounds.top) * 16 / 9));
  width = Math.min(limit, Math.max(innerWidth <= 600 ? 200 : 220, width));
  const height = width * 9 / 16;
  const x = Math.max(bounds.left, Math.min(left, bounds.right - width));
  const y = Math.max(bounds.top, Math.min(top, bounds.bottom - height));
  Object.assign(player.style, { left: x + "px", top: y + "px", width: width + "px" });
  const nearLauncher = x + width > innerWidth - 85 && y + height > innerHeight - 85;
  document.documentElement.style.setProperty("--iris-float-bottom", nearLauncher ? (innerHeight - y + 8) + "px" : "18px");
}

function restoreFloatingPosition() {
  const player = $("#rplayer.floating");
  if (!player || R.draggingFloat) return;
  const pos = R.floatPosition;
  const bounds = floatingBounds();
  // Keep the reading column clickable on narrow desktop windows.
  const width = innerWidth <= 600 ? Math.min(pos.w, 200) : innerWidth <= 900 ? Math.min(pos.w, 220) : pos.w;
  const bottom = innerWidth <= 600 ? 0 : pos.bottom;
  placeFloating(player, bounds.right - pos.right - width, bounds.bottom - bottom - width * 9 / 16, width, bounds);
}

const floatingResize = new ResizeObserver(restoreFloatingPosition);
addEventListener("resize", restoreFloatingPosition, { passive: true });

function dragger(handle, onStart, onMove, onEnd) {
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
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
    initial = player.getBoundingClientRect();
    playerFlight?.cancel();
    placeFloating(player, initial.left, initial.top, initial.width);
  };
  const save = () => {
    R.draggingFloat = false;
    if (!player.isConnected || !R.floated) return;
    const rect = player.getBoundingClientRect();
    const bounds = floatingBounds();
    R.floatPosition = { right: bounds.right - rect.right, bottom: bounds.bottom - rect.bottom, w: rect.width };
    S.set("float", R.floatPosition);
  };
  dragger($("#grip"), start, (dx, dy) => {
    if (R.floated) placeFloating(player, initial.left + dx, initial.top + dy, initial.width);
  }, save);
  dragger($("#rpResize"), start, (dx, dy) => {
    if (!R.floated) return;
    const bounds = floatingBounds();
    const heightDelta = dy * 16 / 9;
    const delta = Math.abs(dx) >= Math.abs(heightDelta) ? dx : heightDelta;
    const limit = Math.min(bounds.right - initial.left, (bounds.bottom - initial.top) * 16 / 9, 720);
    placeFloating(player, initial.left, initial.top, Math.min(initial.width + delta, limit), bounds);
  }, save);
}
function wireResearchVideo() {
  const video = $("#actualVideo");
  const player = $("#rplayer");
  if (!player) return;
  R.floated = false;
  if (video) wireVideo(player, { float: () => {
    R.floatDismissed = false;
    if (video.paused) toggleVideo(video);
    $("#research-document").scrollIntoView({ block: "start" });
    onScroll();
  }, onTime: setT });
  video?.addEventListener("loadedmetadata", () => applyResearchSeek(video));
  video?.addEventListener("play", () => { R.floatDismissed = false; onScroll(); });
  for (const event of ["pause", "ended"]) video?.addEventListener(event, () => {
    if ($("#actualVideo") === video) R.seek = null;
  });
  watchVideoReading(video);
  wireFloat();
  onScroll();
}

function researchMounted(id) {
  const f = D.details[id];
  if (!f || researchDetailId !== id) return;
  if (researchEnterId === id) {
    researchEnterId = null;
    const view = $("#view");
    pageMotion?.cancel();
    pageMotion = view.animate(reduced
      ? [{ opacity: 0 }, { opacity: 1 }]
      : [{ opacity: 0, transform: "translateX(72px)" }, { opacity: 1, transform: "none" }],
      { duration: reduced ? 160 : 240, easing: reduced ? "linear" : "cubic-bezier(.2,.8,.2,1)" });
    pageMotion.finished.catch(() => {}).then(() => researchUnderlay?.remove());
  }
  if (f.card_only) loadPostOriginal(id);
  syncSplitTop();
  floatingResize.disconnect();
  floatingResize.observe($(".research-main"));
  requestAnimationFrame(showTranscriptPosition);
  ambient(f.kind !== "video" && f.cover ? coverStyle(f.cover) : null);
  startReading(f);
  R.player = f.kind === "video" ? researchPlayer(f) : "";
  wireResearchVideo();
  const documentPanel = $("#research-document");
  documentPanel?.addEventListener("pointerdown", trackTranscriptPointer);
  documentPanel?.addEventListener("pointermove", trackTranscriptPointer);
  documentPanel?.addEventListener("click", followTranscriptClick);
  documentPanel?.addEventListener("keydown", followTranscriptClick);
  updateReadStatus(f);
  renderAnnotations(f);
  if (hasResearchQueue() && !researchQueue.includes(id)) researchQueue = researchFeed().map((entry) => entry.id);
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
}
function researchKeys(e) {
  if (e.shiftKey) return;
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
    showTranscriptPosition();
  });
}
addEventListener("scroll", refreshScrollPosition, { passive: true });
addEventListener("resize", refreshScrollPosition, { passive: true });
