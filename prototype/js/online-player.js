// Official public embeds only. A loaded frame does not prove playback or login.
window.onlinePlayer = (() => {
  function describe(item, { start = 0, autoplay = false } = {}) {
    const bili = item?.platform === "bilibili";
    if (!bili && item?.platform !== "douyin") return null;
    let url;
    try { url = new URL(item.url); } catch { /* ID alone is enough */ }
    const domain = bili ? "bilibili.com" : "douyin.com";
    if (url && (url.protocol !== "https:" || url.username || url.password ||
        !(url.hostname === domain || url.hostname.endsWith("." + domain)))) url = null;
    const validId = id => typeof id === "string" &&
      (bili ? /^(?:BV[a-zA-Z0-9]{10}|av[1-9]\d*)$/ : /^\d{18,20}$/).test(id);
    // Synced entries may use an internal UUID as their external_id.
    const urlId = url?.pathname.match(/^\/(?:share\/)?video\/([\w]+)\/?$/)?.[1];
    const id = validId(item.external_id) ? item.external_id : urlId;
    if (!validId(id)) return null;
    const src = new URL(bili ? "https://player.bilibili.com/player.html" : "https://open.douyin.com/player/video");
    const params = src.searchParams;
    if (bili) {
      if (/^BV[a-zA-Z0-9]{10}$/.test(id)) params.set("bvid", id);
      else if (/^av[1-9]\d*$/.test(id)) params.set("aid", id.slice(2));
      else return null;
      const part = url?.searchParams.get("p");
      if (/^[1-9]\d*$/.test(part)) params.set("p", part);
      if (Number.isFinite(start) && start >= 1) params.set("t", Math.floor(start));
    } else {
      if (!/^\d{18,20}$/.test(id)) return null;
      params.set("vid", id);
    }
    params.set("autoplay", autoplay ? "1" : "0");
    return { src: src.href, original: (bili ? "https://www.bilibili.com/video/" : "https://www.douyin.com/video/") + id +
      (bili && params.has("p") ? "?p=" + params.get("p") : ""), capabilities: { start: bili, seek: false, progress: false } };
  }

  // Poster crops are independent of the encoded video. Douyin desktop computes
  // its canvas at first load and draws a separate 35px control strip below it.
  const desktopWidth = 896;
  function dimensions(item, embedded = !item.media) {
    const douyin = item.platform === "douyin";
    const {video_width: w, video_height: h} = item;
    const videoRatio = [w,h].every(n => Number.isInteger(n) && n > 0 && n <= 65536)
      ? w / h : (douyin ? 9 / 16 : 16 / 9);
    // The desktop embed owns a 16:9 canvas plus a separate 35px control strip.
    // Its frame dimensions stay fixed when the encoded video is portrait or 4:3.
    const height = Math.ceil(desktopWidth / (douyin && embedded ? 16 / 9 : videoRatio)) + 35;
    return { ratio: douyin && embedded ? desktopWidth / height : videoRatio, height };
  }

  const stageRatio = dimensions({platform: "douyin"}, true).ratio;

  function mount(container, item, options) {
    const embed = describe(item, options);
    if (!embed) return null;
    let frame = document.createElement("iframe");
    frame.title = item.platform === "bilibili" ? "哔哩哔哩播放器" : "抖音播放器";

    // The desktop bridge identifies the native panel. Official embeds may
    // receive its origin, but never the page path or query across origins.
    frame.referrerPolicy = window.webkit?.messageHandlers?.desktopUpdates
      ? "strict-origin-when-cross-origin" : "no-referrer";
    frame.allowFullscreen = true;
    frame.style.cssText = "display:block;width:100%;height:100%;border:0";
    let observer;
    function resize(data) {
      if (data.platform !== "douyin") return;
      frame.style.height = dimensions(data, true).height + "px";
    }
    if (item.platform === "douyin") {
      frame.scrolling = "no";
      frame.style.width = desktopWidth + "px";
      frame.style.transformOrigin = "top left";
      resize(item);
      const scale = width => { frame.style.transform = "scale(" + width / desktopWidth + ")"; };
      scale(container.clientWidth);
      observer = new ResizeObserver(([entry]) => scale(entry.contentRect.width));
      observer.observe(container);
    }
    if (options?.autoplay) frame.allow = "autoplay; fullscreen";
    frame.src = embed.src;
    container.replaceChildren(frame);
    // A new browsing context avoids adding an iframe navigation to Back.
    let timer, destroyed = false;
    function restart(time) {
      if (destroyed || !embed.capabilities.start || !Number.isFinite(time) || time < 0) return false;
      if (timer != null) clearTimeout(timer);
      timer = setTimeout(() => {
        if (destroyed || frame.parentNode !== container) return;
        const next = frame.cloneNode(false);
        const url = new URL(embed.src);
        url.searchParams.set("t", Math.floor(time));
        url.searchParams.set("autoplay", "1");
        next.allow = "autoplay; fullscreen";
        next.src = url.href;
        frame.replaceWith(next);
        frame = next;
      }, 160);
      return true;
    }
    return { capabilities: embed.capabilities, seek: () => false, restart, resize, focus: () => frame.focus({preventScroll: true}), destroy() {
      destroyed = true;
      if (timer != null) clearTimeout(timer);
      observer?.disconnect();
      frame.remove();
    } };
  }

  function locate(handle, time) {
    if (!Number.isFinite(time) || time < 0) return false;
    if (handle?.capabilities.seek && handle.seek(time) !== false) return "seek";
    return handle?.restart?.(time) ? "restart" : false;
  }

  return Object.freeze({ describe, mount, dimensions, stageRatio, locate });
})();
