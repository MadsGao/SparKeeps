// The embedded platform owns playback. Never infer its clock from elapsed wall time.
const immersivePlayer = (() => {
  const busy = job => ["queued", "running", "waiting"].includes(job?.state);
  function downloadView(job = {}) {
    const { state, progress, bytes, total, error_code: code } = job;
    const size = n => (n / 1048576).toFixed(1) + " MB";
    if (state === "done") return { hidden: true };
    if (state === "unavailable" || ["UNSUPPORTED", "NOT_DOWNLOADABLE", "DOWNLOAD_UNAVAILABLE", "PLATFORM_DENIED", "NOT_VIDEO"].includes(code))
      return { icon: "blocked", label: job.error || "暂不支持下载此视频" };
    if (state === "failed") return { icon: "refresh", label: (job.error || "下载失败") + " · 点击重试" };
    if (!busy(job)) return { icon: "download", label: "下载视频" };
    const measured = Number.isFinite(progress) ? progress :
      Number.isFinite(bytes) && bytes >= 0 && Number.isFinite(total) && total > 0 ? bytes * 100 / total : null;
    const percent = measured !== null && measured >= 0 && measured <= 100 ? measured : null;
    const title = code === "DISK_FULL" ? "磁盘空间不足" : state === "waiting" ? "等待下载" :
      state === "queued" || (percent === null && !bytes) ? "准备下载" : "正在下载";
    const detail = [title, percent === null ? "" : Math.floor(percent) + "%",
      bytes > 0 ? size(bytes) + (total > 0 ? " / " + size(total) : "") : "", "点击取消"];
    return { icon: "stop", percent, label: detail.filter(Boolean).join(" · ") };
  }

  function snapshot(player) {
    if (!player?.capabilities?.progress) return null;
    let s;
    try { s = player.snapshot?.(); } catch { return null; }
    if (!s || !Number.isFinite(s.time) || s.time < 0 || typeof s.paused !== "boolean" ||
        !Number.isFinite(s.volume) || s.volume < 0 || s.volume > 1 ||
        typeof s.muted !== "boolean" || !Number.isFinite(s.playbackRate) || s.playbackRate <= 0) return null;
    return s;
  }

  function target(player, pending, saved) {
    const state = player ? snapshot(player) : saved || { time: 0, paused: true };
    if (!state) return null;
    return pending == null ? state : { ...state, time: pending, paused: false };
  }

  function floatingRect(left, top, width, viewportWidth, viewportHeight, download, ratio = 16 / 9) {
    // The video can touch every viewport edge. Flip the action to the free side.
    // In very short windows there must be room on at least one axis for 40px + 12px.
    const actionLimit = download ? Math.max(viewportWidth - 104, (viewportHeight - 104) * ratio) : Infinity;
    const limit = Math.min(viewportWidth, viewportHeight * ratio * .78, 720, Math.max(1, actionLimit));
    width = Math.min(limit, Math.max(Math.min(viewportWidth <= 600 ? 200 : 220, 230 * ratio), width));
    const height = width / ratio;
    const x = Math.max(0, Math.min(left, viewportWidth - width));
    const y = Math.max(0, Math.min(top, viewportHeight - height));
    const rect = { x, y, width, height };
    if (!download) return rect;
    let bx = x + width + 12, by = y + height - 40;
    if (bx + 40 > viewportWidth) {
      if (x >= 52) bx = x - 52;
      else {
        bx = x + width - 40;
        by = y >= 52 ? y - 52 : y + height + 12;
      }
    }
    rect.button = { x: bx, y: by };
    return rect;
  }

  function followOffset(rect, height) {
    if (rect.top >= 128 && rect.bottom <= height - 128) return 0;
    return rect.top - Math.max(128, (height - rect.height) / 2);
  }

  // Cover crops and the size of a platform's player are not video metadata.
  function mediaRatio(width, height) {
    if (![width, height].every(n => Number.isInteger(n) && n > 0 && n <= 65536)) return null;
    return width / height;
  }

  function embedRatio(item, src) {
    // Douyin paints a fixed 16:9 desktop canvas plus its own control strip.
    // A narrow frame switches to a different mobile player, even for 4:3.
    if (item.platform !== "bilibili") return null;
    const part = new URL(src).searchParams.get("p");
    if (part && part !== "1") return null;
    return mediaRatio(item.video_width, item.video_height);
  }

  function stageSize(available, viewport, base, ratio, embedded = false) {
    const limit = Math.max(1, Math.min(600, viewport - 132));
    const width = Math.max(1, Math.min(available - 104, 920, limit * base));
    const start = width / base;
    const height = Math.min(start + 48, limit, width / (ratio || base));
    // Preserve room for native controls in unusually narrow or short windows.
    if (!ratio || height * ratio < (embedded ? 320 : 150) || height < 135)
      return { width, height: start, ratio: base, reserve: 0 };
    return { width: height * ratio, height, ratio, reserve: Math.max(0, start - height - 48) };
  }

  function stageLayout(slot, signal) {
    const stage = slot.closest(".video-stage");
    const base = window.onlinePlayer.stageRatio;
    let ratio = null;
    function layout() {
      if (!stage.clientWidth || signal.aborted) return;
      const box = stageSize(stage.clientWidth, innerHeight, base, ratio, !!slot.querySelector("iframe"));
      slot.style.setProperty("--player-ratio", box.ratio);
      slot.style.width = box.width + "px";
      slot.style.height = box.height + "px";
      stage.style.paddingBottom = box.reserve + "px";
      slot.classList.toggle("compact-controls", box.width < 340);
      slot.classList.toggle("stack-controls", box.width < 250);
    }
    // Hidden WKWebViews can suspend CSS transitions until the next activation.
    const visibility = () => stage.classList.toggle("stage-hidden", document.hidden);
    visibility();
    document.addEventListener("visibilitychange", visibility, { signal });
    const watcher = new ResizeObserver(layout);
    watcher.observe(stage);
    signal.addEventListener("abort", () => watcher.disconnect(), { once: true });
    addEventListener("resize", layout, { signal });
    layout();
    return next => {
      if (signal.aborted || ratio === next) return;
      ratio = next;
      stage.classList.add("stage-resizing");
      layout();
    };
  }

  function lightStage(stage, cover, signal) {
    if (!cover || !stage.hasAttribute("data-ambient")) return;
    const image = new Image();
    image.onload = () => {
      if (signal.aborted || !stage.isConnected) return;
      try {
        // Average each half, avoiding single-pixel samples on low-quality decoders.
        const canvas = document.createElement("canvas");
        canvas.width = 32;
        canvas.height = 16;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(image, 0, 0, 32, 16);
        const pixels = ctx.getImageData(0, 0, 32, 16).data;
        const colours = [[0, 0, 0], [0, 0, 0]];
        for (let i = 0; i < pixels.length; i += 4) {
          const side = colours[(i % 128) < 64 ? 0 : 1];
          for (let c = 0; c < 3; c++) side[c] += pixels[i + c] / 256;
        }
        for (const [i, name] of ["left", "right"].entries()) {
          const channels = colours[i].map(n => Math.round(Math.min(245, 28 + n * .95)));
          stage.style.setProperty("--wash-" + name, channels.join(" "));
        }
        // Feather only the edges of a contained poster, never the video or its controls.
        const fraction = image.naturalWidth / image.naturalHeight / window.onlinePlayer.stageRatio;
        if (fraction < .99) stage.style.setProperty("--poster-edge", (1 - fraction) * 50 + "%");
        stage.classList.add("stage-lit");
      } catch { /* A redirected or unreadable cover keeps the neutral backdrop. */ }
    };
    try {
      const url = new URL(cover, location.href);
      if (url.origin === location.origin) image.src = url.href;
    } catch { /* Ignore malformed poster URLs. */ }
  }

  return { mediaRatio, embedRatio, stageSize, stageLayout, lightStage, busy, downloadView, snapshot, target, floatingRect, followOffset };
})();

// Scoped to one reader. Background downloads belong to the queue, not the DOM.
const playerPositions = new Map();
class ReaderPlayback {
  constructor(item) {
    this.item = item;
    this.slot = $("#vslot");
    this.button = $(".video-download", this.slot);
    this.cloudOnly = item.cloudFeedId && !item.cloudMember;
    this.api = this.cloudOnly ? null : window.videoDownloads;
    this.life = new AbortController();
    this.fit = immersivePlayer.stageLayout(this.slot, this.life.signal);
    immersivePlayer.lightStage(this.slot.closest(".video-stage"), item.cover, this.life.signal);
    this.key = "reader-video:" + item.id;
    this.saved = playerPositions.get(item.id);
    if (!this.saved) {
      try { this.saved = JSON.parse(sessionStorage.getItem(this.key)); } catch { /* Private browsing */ }
      this.saved ||= {};
    }
    playerPositions.set(item.id, this.saved);
    this.pending = this.saved.pending;
    this.following = !this.saved.scroll;
    this.local = null;
    this.job = { state: "idle" };
    this.button.onclick = () => this.stayOnline ? this.switchLocal() : this.action(this.mode === "local");
    this.observe();
    this.paint();
  }

  get live() { return this.slot.isConnected && !this.life.signal.aborted; }

  observe() {
    const options = { signal: this.life.signal, passive: true };
    const interrupt = event => {
      if (!this.live || event.target.closest?.(".drawer,#overlay,.vbar")) return;
      if (event.type === "keydown" && !["ArrowUp","ArrowDown","PageUp","PageDown","Home","End"].includes(event.key)) return;
      if (event.type === "pointerdown" && event.clientX < document.documentElement.clientWidth && !event.target.closest?.(".scroll-overlay")) return;
      this.following = false;
    };
    for (const type of ["wheel", "touchmove", "keydown", "pointerdown"]) addEventListener(type, interrupt, options);
    addEventListener("scroll", () => {
      if (this.live) this.saved.scroll = scrollY;
    }, options);
    addEventListener("pagehide", () => this.save(), options);
    const observer = new MutationObserver(() => {
      if (!this.live) {
        observer.disconnect();
        this.dispose();
      }
    });
    observer.observe($("#view"), { childList: true, subtree: true });
  }

  save() {
    try { sessionStorage.setItem(this.key, JSON.stringify(this.saved)); } catch { /* In-memory fallback */ }
  }

  dispose() {
    if (this.life.signal.aborted) return;
    this.save();
    this.life.abort();
    this.unsubscribe?.();
    this.online?.destroy();
    clearInterval(this.timer);
    this.preload?.removeAttribute("src");
    if (R.playback === this) R.playback = null;
  }

  async mount() {
    const { id } = this.item;
    if (!R.seek && !new URLSearchParams(location.hash.split("?")[1]).has("idea")) {
      if (this.saved.scroll) scrollTo(0, this.saved.scroll);
    }
    const settings = D.settings?.video || await request("/settings/video").catch(() => null);
    if (!this.live) return;
    this.mode = !this.cloudOnly && settings?.playback_mode === "local" ? "local" : "online";
    if (this.mode === "online") this.startOnline();
    if (this.item.media) return this.ready(this.item.media);
    this.paint();
    if (this.api) {
      try {
        const job = await this.api.status(id);
        if (!this.live) return;
        if (job && !this.sending && this.job.state === "idle") this.update(job);
      } catch { /* Manual retry remains available. */ }
    }
    this.watchDownloads();
  }

  watchDownloads() {
    if (!this.api || !this.live || this.unsubscribe || this.local || this.stayOnline) return;
    const id = this.item.id;
    this.unsubscribe = this.api.subscribe(rows => {
      if (!this.live || this.sending || this.preload) return;
      const row = rows.find(entry => entry.content_id === id);
      if (row) this.update(row);
    });
  }

  syncMedia(media) {
    // A detail refresh may lag behind a cancellation or retry. Only the download
    // stream owns completion. Confirm missing cache entries before tearing down.
    if (!this.live) return;
    if (this.local || this.stayOnline) {
      if (!media && !this.checkingCache && this.api) return this.checkCache();
    } else if (!this.api && media) this.ready(media);
  }

  async checkCache() {
    this.checkingCache = true;
    let status;
    try { status = await this.api.status(this.item.id); }
    catch { return; } // A failed request is not evidence of eviction.
    finally { this.checkingCache = false; }
    if (!this.live || !status || status.state === "done" || status.media) return;
    if (this.local) {
      $("#actualVideo", this.slot)?.pause();
      $(".rp-source", this.slot).innerHTML = researchPlaceholder(this.item);
      this.local = this.item.media = null;
      this.slot.classList.remove("has-playback");
      this.fit(null);
      if ((this.mode ?? D.settings?.video?.playback_mode) === "online") this.startOnline();
    }
    this.stayOnline = false;
    this.update(status);
    this.watchDownloads();
  }

  showOnlineButton() {
    const load = $(".rp-load", this.slot);
    if (!load) return;
    load.dataset.reopen = "";
    load.setAttribute("aria-label", "播放视频");
    load.innerHTML = ic("play");
    load.disabled = false;
    load.onclick = () => this.startOnline(true);
  }

  startOnline(explicit = false) {
    if (!this.live || this.local || this.online || this.mode === "local") return;
    const embed = window.onlinePlayer.describe(this.item);
    if (!embed) return;
    if (!explicit) return this.showOnlineButton();

    const source = $(".rp-source", this.slot);
    const focusPlayback = source.contains(document.activeElement);
    const host = document.createElement("div");
    host.className = "rp-embed";
    source.append(host);
    const start = R.seek?.time ?? this.saved.watch?.time ?? 0;
    this.online = window.onlinePlayer.mount(host, this.item, { start, autoplay: true });
    this.slot.classList.add("has-playback");
    this.fit(immersivePlayer.embedRatio(this.item, embed.src));
    for (const child of [...source.children]) if (child !== host) child.remove();

    // Cross-origin embeds do not reliably signal failure. Recovery is available
    // in the reading area without covering the platform's own controls.
    const recovery = $(".rp-online-actions", this.slot.closest(".research"));
    recovery.inert = false;
    $("a", recovery).href = embed.original;
    $("button", recovery).onclick = () => {
      this.online.destroy();
      this.online = null;
      clearInterval(this.timer);
      this.startOnline(true);
      this.online.focus();
    };
    if (focusPlayback) this.online.focus();
    if (this.online.capabilities.start && R.seek) R.seek = null;
    if (this.online.capabilities.progress) {
      this.timer = setInterval(() => {
        const state = immersivePlayer.snapshot(this.online);
        if (state && this.live) this.tick(state.time, !state.paused);
      }, 300);
    }
  }

  resetOnline() {
    if (!this.online || !this.live) return;
    clearInterval(this.timer);
    this.online.destroy();
    this.online = null;
    this.slot.classList.remove("has-playback");
    this.fit(null);
    $(".rp-source", this.slot).innerHTML = researchPlaceholder(this.item);
    $(".rp-online-actions", this.slot.closest(".research")).inert = true;
    this.showOnlineButton();
  }

  paint() {
    const blocked = !this.api;
    const state = blocked && !this.local && this.job.state !== "done"
      ? { state: "unavailable", error: "未连接下载服务" } : this.job;
    const view = this.stayOnline
      ? { icon: "local", label: "本地已就绪 · 切换到本地（从头暂停）" }
      : immersivePlayer.downloadView(state);
    const button = this.button;
    const hidden = this.cloudOnly || Boolean(view.hidden);
    const changed = button.hidden !== hidden;
    button.hidden = hidden;
    button.disabled = hidden || !this.mode;
    if (changed) restoreFloatingPosition();
    if (hidden) {
      button.removeAttribute("aria-label");
      $(".download-detail", button).textContent = "";
    } else {
      button.setAttribute("aria-label", view.label);
      button.setAttribute("aria-disabled", String(view.icon === "blocked"));
      button.dataset.icon = view.icon;
      button.classList.toggle("indeterminate", view.percent === null);
      $(".download-ring", button).style.strokeDashoffset = 100 - (view.percent ?? 24);
      $(".download-detail", button).textContent = view.label;
    }
    const load = $(".rp-load", this.slot);
    if (load && !load.hasAttribute("data-reopen")) {
      load.disabled = true;
      load.textContent = !this.mode ? "正在读取播放设置" : hidden ? "正在打开视频" :
        immersivePlayer.busy(state) || view.icon === "blocked" ? view.label.split(" · ")[0] : "请点击右侧下载后播放";
    }
  }

  async action(play = false) {
    if (!this.live || this.sending || this.button.hidden) return;
    if (this.button.getAttribute("aria-disabled") === "true") return toast(this.button.getAttribute("aria-label"));
    const cancelling = immersivePlayer.busy(this.job);
    this.manual = !cancelling;
    this.sending = true;
    this.playOnReady = !cancelling && play;
    const previous = this.job;
    if (!cancelling) this.update({ state: "queued" });
    try {
      const id = this.item.id;
      const job = await (cancelling ? this.api.cancel(id) : this.api.start(id));
      const status = job?.state ? job : await this.api.status(id);
      if (this.live && status && !this.local) this.update(status);
    } catch (error) {
      if (!this.live) return;
      if (cancelling) toast(error.message || "取消失败，请重试");
      this.update(cancelling ? previous : { state: "failed", error: error.message, error_code: error.code });
    } finally { this.sending = false; }
  }

  update(job) {
    if (!this.live || this.local || this.stayOnline || this.preload) return;
    if (["cancelled","idle","failed"].includes(job.state) || job.manual === false) {
      this.manual = false;
      this.playOnReady = false;
    }
    this.job = job;
    if (job.state === "cancelled" || job.state === "idle") {
      if (this.saved) delete this.saved.pending;
      this.pending = null;
      this.playOnReady = false;
    }
    this.paint();
    if (job.media && job.state === "done") this.ready(job.media);
  }

  switchLocal(time) {
    if (!this.live || !this.stayOnline) return;
    this.stayOnline = false;
    this.ready(this.job.media, true, time);
  }

  ready(media, explicit = false, time) {
    if (this.local || this.preload || this.stayOnline || !this.live) return;
    this.job = { state: "done", media };
    this.paint();
    const defer = () => {
      this.unsubscribe?.();
      this.unsubscribe = null;
      this.stayOnline = true;
      this.paint();
      if (this.manual || explicit) toast(explicit ? "本地打开失败，请重试" : "已下载，无法同步平台进度，可继续在线或切换本地", {
        label: "本地从头暂停", run: () => this.switchLocal()
      });
    };
    if (this.mode === "online" && !explicit && (!this.manual || !immersivePlayer.snapshot(this.online))) return defer();
    const original = this.online;
    // Keep the live player intact until the local decoder has a playable frame.
    const video = this.preload = document.createElement("video");
    video.playsInline = true;
    video.preload = "auto";
    video.onerror = () => {
      if (!this.live) return;
      video.oncanplay = video.onerror = null;
      this.preload = null;
      if (this.mode === "online") return defer();
      this.update({ state: "failed", error: "本地视频无法播放" });
    };
    video.oncanplay = () => {
      if (!this.live) return;
      video.oncanplay = video.onerror = null;
      this.preload = null;
      const target = explicit ? { time: time ?? 0, paused: time == null } : this.online
        ? immersivePlayer.snapshot(this.online)
        : this.mode === "online" ? null : immersivePlayer.target(null, this.pending, this.saved.watch);

      if (!target || this.online !== original || (this.online && !explicit && target.time > video.duration)) return defer();
      this.online?.destroy();
      this.online = null;
      clearInterval(this.timer);
      this.local = media;
      this.unsubscribe?.();
      this.unsubscribe = null;
      const source = $(".rp-source", this.slot);
      video.id = "actualVideo";
      this.slot.classList.add("has-playback");
      $(".rp-online-actions", this.slot.closest(".research")).inert = true;
      const cover = !target.time && target.paused !== false &&
        $(".media:not(.media-empty)", source);
      source.replaceChildren(video);
      if (cover) {
        cover.classList.add("rp-local-cover");
        source.append(cover);
        const reveal = () => cover.classList.add("is-leaving");
        for (const event of ["playing", "seeking"]) {
          video.addEventListener(event, reveal, {once: true, signal: this.life.signal});
        }
      }
      const fitVideo = () => {
        if (this.live && source.contains(video))
          this.fit(immersivePlayer.mediaRatio(video.videoWidth, video.videoHeight));
      };
      video.addEventListener("playing", () => {
        fitVideo();
        video.addEventListener("resize", fitVideo, { signal: this.life.signal });
      }, { once: true, signal: this.life.signal });
      source.insertAdjacentHTML("beforeend", researchLocalControls(this.item));
      const requested = this.mode === "local" && R.seek?.id === this.item.id ? R.seek : null;
      R.seek = requested || {
        id: this.item.id, time: target.time ?? 0,
        playing: target.paused === false || (this.mode === "local" && this.playOnReady)
      };
      wireResearchVideo(true);
      this.bindLocal(video, target);
    };
    video.src = media;
  }

  bindLocal(video, state) {
    delete this.saved.pending;
    if (state?.volume != null) {
      video.volume = state.volume;
      video.muted = state.muted;
      video.playbackRate = state.playbackRate;
      $(".v-rate", this.slot).textContent = state.playbackRate + "x";
      const mute = $(".v-mute", this.slot);
      mute.classList.toggle("is-muted", video.muted);
      mute.setAttribute("aria-label", video.muted ? "取消静音" : "静音");
    }
    applyResearchSeek(video);
    for (const event of ["ratechange", "volumechange", "pause", "seeked"]) {
      video.addEventListener(event, () => this.tick(video.currentTime, !video.paused), { signal: this.life.signal });
    }
    const watched = finished => {
      if (this.api) Promise.resolve(this.api.watched(this.item.id, finished)).catch(() => {});
    };
    video.addEventListener("playing", () => watched(false), { once: true });
    video.addEventListener("ended", () => watched(true));
  }

  jump(time) {
    this.following = true;
    const action = this.online && window.onlinePlayer?.locate?.(this.online, time);
    if (action) {
      this.pending = null;
      if (action === "restart") toast("已请求从 " + mmss(time) + " 起播，未播放请点画面");
      return;
    }
    if (immersivePlayer.busy(this.job) || this.preload) {
      this.pending = time;
      this.saved.pending = time;
      return toast("已记住 " + mmss(time) + " 的位置");
    }
    if (this.stayOnline) {
      return toast("本地视频已就绪，可切换到 " + mmss(time), {
        label: "本地播放", run: () => this.switchLocal(time)
      });
    }
    if (this.button.getAttribute("aria-disabled") === "true") return toast(this.button.getAttribute("aria-label"));
    this.pending = time;
    const capabilities = this.online?.capabilities;
    toast(capabilities && !capabilities.seek && !capabilities.start &&
      !this.local && !this.item.media && !this.job.media && this.job.state !== "done"
      ? "请在官方播放器定位至 " + mmss(time) + "，或点击右侧下载视频后再点文稿定位。"
      : "点击右侧下载后可定位到 " + mmss(time));
  }

  tick(time, playing) {
    if (!this.live) return;
    const video = $("#actualVideo", this.slot);
    if (video?.readyState >= 1 && !R.seek) {
      this.saved.watch = { time, volume: video.volume, muted: video.muted, playbackRate: video.playbackRate, paused: true };
    } else if (!video) this.saved.watch = { time, paused: true };
    const active = setT(time);
    const changed = active !== this.active;
    this.active = active;
    if (!active || R.deep || !this.following || !playing || !changed || !R.floated) return;
    const delta = immersivePlayer.followOffset(active.getBoundingClientRect(), innerHeight);
    if (Math.abs(delta) > 1) scrollBy({ top: delta, behavior: reduced ? "instant" : "smooth" });
  }
}

if (typeof module !== "undefined") module.exports = { ...immersivePlayer, ReaderPlayback };
