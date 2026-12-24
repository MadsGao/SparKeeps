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

  return { busy, downloadView, snapshot, target, floatingRect, followOffset };
})();

// Scoped to one reader. Background downloads belong to the queue, not the DOM.
const playerPositions = new Map();
class ReaderPlayback {
  constructor(item) {
    this.item = item;
    this.slot = $("#vslot");
    this.button = $(".video-download", this.slot);
    this.api = window.videoDownloads;
    this.life = new AbortController();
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
    this.mode = settings?.playback_mode === "local" ? "local" : "online";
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

  setRatio(ratio) {
    if (this.slot.style.getPropertyValue("--player-ratio") === String(ratio)) return;
    this.slot.style.setProperty("--player-ratio", ratio);
    restoreFloatingPosition();
  }

  syncMedia(media, item) {
    if (this.live && !this.local && item?.video_width && item.video_height) {
      this.item.video_width = item.video_width;
      this.item.video_height = item.video_height;
      this.online?.resize?.(item);
      this.setRatio(window.onlinePlayer.dimensions(item, Boolean(this.online)).ratio);
    }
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
      if ((this.mode ?? D.settings?.video?.playback_mode) === "online") this.startOnline();
    }
    this.stayOnline = false;
    this.update(status);
    this.watchDownloads();
  }

  showOnlineButton(label) {
    const load = $(".rp-load", this.slot);
    if (!load) return;
    load.dataset.reopen = "";
    load.textContent = label;
    load.disabled = false;
    load.onclick = () => this.startOnline(true);
  }

  startOnline(explicit = false) {
    if (!this.live || this.local || this.online || this.mode === "local") return;
    const douyin = this.item.platform === "douyin";
    if (!explicit && (location.pathname === "/__preview" || (douyin && !this.item.media))) {
      if (window.onlinePlayer?.describe(this.item)) {
        this.showOnlineButton(douyin ? "在抖音播放器中播放" : "加载在线播放");
      }
      return;
    }
    const source = $(".rp-source", this.slot);
    const focusPlayback = source.contains(document.activeElement);
    const host = document.createElement("div");
    host.className = "rp-embed";
    source.append(host);
    const start = R.seek?.time ?? this.saved.watch?.time ?? 0;
    this.online = window.onlinePlayer?.mount(host, this.item, { start });
    if (!this.online) {
      host.remove();
      this.showOnlineButton("在线播放不可用 · 重试");
      return;
    }
    this.setRatio(window.onlinePlayer.dimensions(this.item, true).ratio);
    for (const child of [...source.children]) if (child !== host) child.remove();
    if (douyin) {
      // The official frame exposes no playback status. Keep recovery available
      // for every mount, including blank frames that dispatch a load event.
      const vid = new URL(window.onlinePlayer.describe(this.item).src).searchParams.get("vid");
      source.insertAdjacentHTML("beforeend", `<div class="rp-online-actions">
        <button type="button">重试播放</button>
        <a href="https://www.douyin.com/video/${vid}" target="_blank" rel="noreferrer">打开抖音原帖 ↗</a>
      </div>`);
      const retry = $(".rp-online-actions button", source);
      retry.onclick = () => {
        const focusRetry = document.activeElement === retry;
        this.resetOnline();
        if (focusRetry) $(".rp-load", source)?.focus({ preventScroll: true });
        this.startOnline(true);
      };
      if (focusPlayback) retry.focus({ preventScroll: true });
    }
    if (this.online.capabilities.start && R.seek) R.seek = null;
    if (this.online.capabilities.progress) {
      this.timer = setInterval(() => {
        const state = immersivePlayer.snapshot(this.online);
        if (state && this.live) this.tick(state.time, !state.paused);
      }, 300);
    }
  }

  resetOnline() {
    this.online.destroy();
    this.online = null;
    clearInterval(this.timer);
    const source = $(".rp-source", this.slot);
    if (this.item.platform === "douyin") {
      source.innerHTML = researchPlaceholder(this.item);
      this.setRatio(window.onlinePlayer.dimensions(this.item, false).ratio);
    } else {
      source.innerHTML = '<button class="rp-load" type="button"></button>';
    }
    this.showOnlineButton("重新打开在线播放");
  }

  paint() {
    const blocked = !this.api;
    const state = blocked && !this.local && this.job.state !== "done"
      ? { state: "unavailable", error: "未连接下载服务" } : this.job;
    const view = this.stayOnline
      ? { icon: "local", label: "本地已就绪 · 切换到本地（从头暂停）" }
      : immersivePlayer.downloadView(state);
    const button = this.button;
    const hidden = Boolean(view.hidden);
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
      source.replaceChildren(video);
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
    const measure = () => {
      if (video.videoWidth && video.videoHeight) this.setRatio(video.videoWidth / video.videoHeight);
    };
    measure();
    for (const event of ["loadedmetadata", "resize"]) {
      video.addEventListener(event, measure, { signal: this.life.signal });
    }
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
