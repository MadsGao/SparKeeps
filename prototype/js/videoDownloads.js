// Subscribers share a single poll across routes. The server owns job state.
window.videoDownloads = (() => {
  const listeners = new Set();
  const path = id => "/contents/" + encodeURIComponent(id) + "/video";
  const list = () => request("/video-downloads");
  // Buffered playback can outlive the last HTTP range response.
  const active = new WeakMap();
  function heartbeat({ target }) {
    if (target.tagName !== "VIDEO" || target.paused || !target.currentSrc) return;
    const url = new URL(target.currentSrc, location.href);
    const id = url.pathname.match(/^\/api\/v1\/contents\/([\w-]+)\/media$/)?.[1];
    if (!id || url.origin !== location.origin || active.get(target) > Date.now()) return;
    active.set(target, Date.now() + 30000);
    request(path(id) + "/watched?active=true", "POST").catch(() => active.delete(target));
  }
  document.addEventListener("playing", heartbeat, true);
  document.addEventListener("timeupdate", heartbeat, true);
  let timer, revision = 0;
  async function refresh() {
    clearTimeout(timer);
    const token = ++revision;
    if (!listeners.size) return;
    let delay = 3000;
    try {
      const items = await list();
      if (token !== revision) return;
      if (items.some(item => ["queued", "running"].includes(item.state))) delay = 800;
      for (const fn of listeners) fn(items);
    } catch (error) {
      if (error.status !== 401) console.warn("读取下载进度失败", error);
    } finally {
      if (token === revision && listeners.size) timer = setTimeout(refresh, delay);
    }
  }
  async function change(id, method) {
    const result = await request(path(id), method);
    refresh();
    return result;
  }
  return {
    list, status: id => request(path(id)),
    start: id => change(id, "POST"),
    cancel: id => change(id, "DELETE"),
    watched: (id, finished = false) => request(path(id) + "/watched?finished=" + Boolean(finished), "POST"),
    subscribe(fn) {
      listeners.add(fn);
      refresh();
      return () => {
        listeners.delete(fn);
        if (!listeners.size) { ++revision; clearTimeout(timer); }
      };
    }
  };
})();
