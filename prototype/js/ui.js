// 共用工具
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (m) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[m]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// A saved edit may have replaced the card that owned the focused control.
function focusControl(control) {
  const action = control.getAttribute("onclick");
  const target = control.isConnected ? control : (control.id ? document.getElementById(control.id) : null);
  const replacement = target || (action ? document.querySelector("[onclick=" + CSS.escape(action) + "]") : null);
  replacement?.focus({ preventScroll: true });
}
// Editable controls match :focus-visible even after a mouse click.
document.addEventListener("pointerdown", () => {
  document.documentElement.dataset.pointerFocus = "";
}, true);
document.addEventListener("keydown", event => {
  if (event.key === "Tab" || ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") ||
      !event.target.closest?.("input, textarea, [contenteditable]")) {
    delete document.documentElement.dataset.pointerFocus;
  }
}, true);
const motionPreference = matchMedia("(prefers-reduced-motion: reduce)");
let reduced = motionPreference.matches;
motionPreference.addEventListener("change", () => {
  reduced = motionPreference.matches;
  if (!reduced) return;
  // Finish finite UI transitions so their completion handlers still run.
  for (const animation of document.getAnimations()) {
    if (animation.playState !== "finished" && Number.isFinite(animation.effect?.getComputedTiming().endTime)) animation.finish();
  }
});
const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

const avatar = (c, fallbackOnError = false) => `<span class="avatar" aria-hidden="true" style="background:linear-gradient(135deg,hsl(${c.hue} 45% 62%),hsl(${c.hue + 40} 35% 34%))">
  ${esc(Array.from(c.name?.trim() || "")[0] || "")}${c.avatar ? `<img src="${esc(c.avatar)}" alt=""${fallbackOnError ? ' onerror="this.remove()"' : ""}>` : ""}</span>`;
const src = (c, ago) => `<span class="src">${pfIcon(c.pf)}<span>${esc(c.name)}</span>${ago ? `<span class="sep"></span><time>${ago}</time>` : ""}</span>`;
function pendingWithoutAuthor(f, c) {
  return Boolean(f.link_pending && !c.name?.trim());
}
function workSource(f, c) {
  if (!pendingWithoutAuthor(f, c)) return avatar(c) + src(c, f.ago);
  return `<span class="src">${pfIcon(c.pf)}${f.ago ? `<time>${esc(f.ago)}</time>` : ""}</span>`;
}
const tagList = (t) => t.map((x) => `<span class="tag">${esc(x)}</span>`).join("");
const KIND = { xpost: "X 帖子", article: "X 文章", video: "视频", text: "帖子", image: "图文" };

const compactText = (value) => (value || "").trim().replace(/\s+/g, " ");

function previewText(value, limit) {
  const characters = Array.from(compactText(value));
  return characters.length > limit ? characters.slice(0, limit).join("").trimEnd() + "…" : characters.join("");
}

function previewDisclosure(value, limit) {
  const preview = previewText(value, limit);
  if (preview === compactText(value)) return `<p>${esc(preview)}</p>`;
  return `<details class="preview-details"><summary><span class="preview-copy">${esc(preview)}</span>
    <span class="preview-more muted">展开全文</span><span class="preview-less muted">收起全文</span>
    </summary><p>${esc(value)}</p></details>`;
}

function workTitle(value, video = false) {
  const line = value.trim().split(/\r?\n|(?<=\s)[#＃]/u, 1)[0].trim() || value.trim();
  if (Array.from(line).length <= 52) return line;
  const episode = line.match(/^(第\s*[\d一二三四五六七八九十]+\s*[集期][^|｜]*[|｜][^|｜]{2,42})[|｜]/u)?.[1];
  const firstSentence = line.match(/^.{8,51}?[。！？!?]/u)?.[0];
  // Long video titles often include a second sentence after a Chinese heading.
  const lead = video && line.match(/^(.{8,51}?[\u3400-\u9fff”])\s+(?=[\u3400-\u9fff])/u)?.[1];
  return episode?.trim() || firstSentence || lead || previewText(line, 52);
}

function transcriptOutcome(code) {
  return ({
    NO_AUDIO_TRACK: "视频没有音轨。",
    NO_SPEECH: "未检测到有效语音。",
    UNCLEAR_SPEECH: "有音频，但未识别到清晰语音。"
  })[code] || "";
}

function transcriptStatus(f) {
  const status = text => `<span role="status" class="muted transcript-state">${esc(text)}</span>`;
  const tasks = '<button class="btn sm" onclick="openTaskList()">查看任务</button>';
  if (f.link_pending || f.card_only) {
    return status(f.capture?.info?.error || "链接已保存，等待补全作品信息。") + tasks;
  }
  // The recent-job list is capped. The capture stage tracks this work independently.
  const task = f.capture?.transcript || f.jobs?.find(job => job.kind === "process");
  const outcome = transcriptOutcome(task?.outcome || task?.result?.transcript_outcome ||
    (task?.error_code === "NO_SPEECH" ? "UNCLEAR_SPEECH" : ""));
  if (outcome) {
    return `<div class="transcript-outcome">${status(outcome)}
      <button class="btn sm" onclick="contentAction('${f.id}','transcribe',this)">重新转写</button></div>`;
  }
  if (task?.state === "queued") return status("文稿排队中");
  if (task?.state === "running") return status(task.step || "正在准备完整文稿");
  if (task?.state === "off") {
    return `<button class="btn sm" onclick="contentAction('${f.id}','transcribe',this)">生成完整文稿</button>`;
  }
  if (task?.state !== "failed" && task?.state !== "waiting") return status("尚未安排转写");
  const reason = status(task.error || "暂时无法生成文稿");
  if (task.error_code === "ASR_NOT_CONFIGURED") {
    return reason + '<a class="btn sm" href="#/settings?section=asr">启用本地转写</a>';
  }
  if (task.error_code === "DOWNLOAD_RESTRICTED" && task.id) {
    return status("上次未获取音轨") + `<button class="btn sm" onclick="retryJob('${task.id}')">重试转写</button>`;
  }
  if (task.kind === "process" && task.error_code === "PLATFORM_DENIED") {
    return status("平台暂时拒绝读取，可在任务中心手动重试。") + '<button class="btn sm" onclick="openTaskList()">前往任务中心</button>';
  }
  if (!task.id || ["LOGIN_REQUIRED", "CHALLENGE", "PLATFORM_DENIED"].includes(task.error_code)
      || task.error_code?.startsWith("COMPONENT_")) return reason + tasks;
  return reason + `<button class="btn sm" onclick="retryJob('${task.id}')">重试转写</button>`;
}

// 媒体：视频封面、图文首图、纯文字帖的正文。纯文字帖不用占位图
function media(f, opts = {}) {
  if (f.kind === "text") return `<div class="textcard${opts.big ? " big" : ""}"><p class="serif">${esc(opts.big ? f.title : f.body || f.title)}</p></div>`;
  const bg = coverStyle(f.cover || f.images?.[0]);
  const play = f.kind === "video" && !opts.noPlay ? `<span class="play-dot">${ic("play")}</span>` : "";
  const dur = f.dur && !opts.noDur ? `<span class="dur">${f.dur}</span>` : "";
  const count = f.kind === "image" && f.imageCount && !opts.noDur ? `<span class="dur">${f.imageCount} 张</span>` : "";
  return `<div class="media${bg === "none" ? " media-empty" : ""}" style="background-image:${esc(bg)}">${play}${dur}${count}</div>`;
}

function coverStyle(value) {
  if (!value) return "none";
  try {
    const url = new URL(value, location.origin);
    return url.protocol === "https:" || url.origin === location.origin ? `url(${JSON.stringify(url.href)})` : "none";
  } catch { return "none"; }
}

// 原型的播放栏由本机视频元素提供播放状态。
function videoLoadControl(f, className) {
  const job = f.jobs?.find((entry) => entry.kind === "video");
  const loading = job?.state === "queued" || job?.state === "running";
  return `<button class="${className}" aria-label="${loading ? "正在加载视频" : "加载视频"}"
    ${loading ? "disabled" : `onclick="contentAction('${f.id}','video')"`}>${ic("play")}</button>
    ${loading ? '<span class="video-load-status" role="status">正在加载视频…</span>' :
      job?.state === "failed" ? `<a class="video-load-status" href="${esc(f.url)}" target="_blank" rel="noreferrer">在原站打开</a>` : ""}`;
}

function videoBar(duration) {
  return `<div class="vbar"><div class="vtrack"><i></i><input type="range" min="0" max="1000" value="0" aria-label="播放进度"></div>
    <div class="vctl"><button class="v-toggle" aria-label="播放">${ic("play")}</button><span class="num v-time">00:00 / ${duration ? mmss(duration) : "—"}</span>
      <span class="sp"></span><button class="v-mute" aria-label="静音">${ic("volume")}</button><button class="v-rate" aria-label="播放速度">1.0x</button>
      <button class="v-float" aria-label="悬浮播放">${ic("pip")}</button><button class="v-full" aria-label="全屏">${ic("full")}</button></div></div>`;
}

function toggleVideo(video) {
  if (video.paused) video.play().catch((error) => {
    if (error.name !== "AbortError") toast("视频暂不可播放，可打开原链接。");
  });
  else video.pause();
}

function wireVideo(player, { float, onTime } = {}) {
  const video = $("video", player);
  if (!video) return;
  const playButtons = $$(".v-toggle, .rp-play, .play-dot", player);
  const track = $(".vtrack input", player);
  const mute = $(".v-mute", player);
  const rate = $(".v-rate", player);
  const refresh = () => {
    const duration = Number.isFinite(video.duration) ? video.duration : 0;
    const progress = duration ? video.currentTime / duration : 0;
    track.value = progress * 1000;
    $(".vtrack i", player).style.width = progress * 100 + "%";
    $(".v-time", player).textContent = `${mmss(video.currentTime)} / ${duration ? mmss(duration) : "—"}`;
    onTime?.(video.currentTime);
  };
  const syncPlay = () => {
    player.classList.toggle("playing", !video.paused);
    for (const button of playButtons) {
      button.innerHTML = ic(video.paused ? "play" : "pause");
      button.setAttribute("aria-label", video.paused ? "播放" : "暂停");
    }
  };
  for (const button of playButtons) button.onclick = () => toggleVideo(video);
  for (const event of ["play", "pause", "ended"]) video.addEventListener(event, syncPlay);
  for (const event of ["loadedmetadata", "timeupdate"]) video.addEventListener(event, refresh);
  track.oninput = () => { if (Number.isFinite(video.duration)) video.currentTime = video.duration * track.value / 1000; };
  mute.onclick = () => {
    video.muted = !video.muted;
    mute.setAttribute("aria-label", video.muted ? "取消静音" : "静音");
    mute.classList.toggle("is-muted", video.muted);
  };
  const speeds = [1, 1.25, 1.5, 2];
  rate.onclick = () => {
    video.playbackRate = speeds[(speeds.indexOf(video.playbackRate) + 1) % speeds.length];
    rate.textContent = video.playbackRate + "x";
  };
  $(".v-full", player).onclick = () => run(async () => {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await player.requestFullscreen();
  });
  $(".v-float", player).onclick = float || (() => run(async () => {
    if (document.pictureInPictureElement) await document.exitPictureInPicture();
    else if (video.requestPictureInPicture) await video.requestPictureInPicture();
    else toast("当前浏览器不支持悬浮播放。");
  }));
  refresh();
}

let toastTimer;
function toast(msg, action) {
  const t = $("#toast");
  t.textContent = msg; t.classList.add("on");
  if (action) {
    const button = document.createElement("button");
    button.className = "btn sm";
    button.textContent = action.label;
    button.onclick = () => { button.disabled = true; action.run(); };
    t.append(button);
  }
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    t.classList.remove("on");
    t.querySelector("button")?.remove();
  }, action ? 8000 : 2400);
}

function countUp(root = document) {
  $$("[data-count]", root).forEach((el) => {
    const to = parseFloat(el.dataset.count), unit = el.dataset.unit || "";
    const dec = (el.dataset.count.split(".")[1] || "").length;
    const f = (v) => v.toLocaleString("zh-CN", { minimumFractionDigits: dec, maximumFractionDigits: dec }) + unit;
    if (reduced) { el.textContent = f(to); return; }
    const t0 = performance.now();
    const tick = (t) => { const p = reduced ? 1 : Math.min(1, (t - t0) / 900); el.textContent = f(to * (1 - Math.pow(1 - p, 3))); if (p < 1) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  });
}

// 曲线：返回 SVG path
function linePath(pts, w, h, pad = 4, min) {
  const lo = min ?? Math.min(...pts), hi = Math.max(...pts), span = hi - lo || 1;
  return pts.map((v, i) => `${i ? "L" : "M"}${(i / Math.max(1, pts.length - 1) * w).toFixed(1)},${(h - pad - (v - lo) / span * (h - pad * 2)).toFixed(1)}`).join("");
}
