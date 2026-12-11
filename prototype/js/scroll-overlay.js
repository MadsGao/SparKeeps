// A single overlay follows the scroll region being used, including Iris.
(() => {
  const bar = document.createElement("i");
  bar.className = "scroll-overlay";
  bar.setAttribute("aria-hidden", "true");
  document.body.append(bar);
  let area = null, axis = "y", idle, drag = null;
  const root = document.scrollingElement;
  const positions = new WeakMap([[root, { x: root.scrollLeft, y: root.scrollTop }]]);
  const metrics = (node, dir) => {
    const doc = node === root;
    const rect = doc ? { left: 0, top: 0, width: innerWidth, height: innerHeight } : node.getBoundingClientRect();
    const size = dir === "y" ? rect.height : rect.width;
    const extent = dir === "y" ? node.scrollHeight : node.scrollWidth;
    const client = dir === "y" ? node.clientHeight : node.clientWidth;
    return { rect, size, extent, client, scroll: dir === "y" ? node.scrollTop : node.scrollLeft };
  };
  const scrollable = (node, dir) => {
    if (!node || node === bar || bar.contains(node)) return false;
    const m = metrics(node, dir);
    if (m.extent <= m.client + 1 || m.size < 40) return false;
    if (node === root) return true;
    const style = getComputedStyle(node);
    return /auto|scroll/.test(dir === "y" ? style.overflowY : style.overflowX);
  };
  function paint() {
    if (!area?.isConnected || !scrollable(area, axis)) { hide(); return; }
    const m = metrics(area, axis), travel = m.size - 8;
    const thumb = Math.min(travel, Math.max(36, travel * m.client / m.extent));
    const progress = Math.max(0, Math.min(1, m.scroll / (m.extent - m.client)));
    bar.classList.toggle("horizontal", axis === "x");
    bar.style.left = `${m.rect.left + (axis === "y" ? m.rect.width - 16 : 0)}px`;
    bar.style.top = `${m.rect.top + (axis === "x" ? m.rect.height - 16 : 0)}px`;
    bar.style.width = axis === "x" ? `${m.size}px` : "16px";
    bar.style.height = axis === "y" ? `${m.size}px` : "16px";
    bar.style.setProperty("--thumb-size", `${thumb}px`);
    bar.style.setProperty("--thumb-pos", `${4 + progress * (travel - thumb)}px`);
  }
  function hide() { clearTimeout(idle); if (!drag) bar.classList.remove("visible"); }
  function reveal(node, dir) {
    if (!scrollable(node, dir)) return;
    area = node; axis = dir; paint();
    bar.classList.add("visible");
    clearTimeout(idle);
    if (!drag) idle = setTimeout(hide, 800);
  }
  document.addEventListener("scroll", event => {
    const node = event.target === document ? root : event.target;
    if (!node || node === bar) return;
    const current = { x: node.scrollLeft, y: node.scrollTop };
    const previous = positions.get(node) || { x: 0, y: 0 };
    positions.set(node, current);
    const changedX = current.x !== previous.x, changedY = current.y !== previous.y;
    if (!changedX && !changedY) return;
    const dir = changedY && scrollable(node, "y") ? "y" : changedX && scrollable(node, "x") ? "x" : null;
    if (dir) reveal(node, dir);
  }, { capture: true, passive: true });
  bar.addEventListener("pointerdown", event => {
    if (event.button !== 0 || !area) return;
    const m = metrics(area, axis);
    drag = { start: axis === "y" ? event.clientY : event.clientX, offset: m.scroll,
      scale: (m.extent - m.client) / Math.max(1, m.size - 8 - parseFloat(bar.style.getPropertyValue("--thumb-size"))) };
    bar.classList.add("dragging");
    bar.setPointerCapture(event.pointerId);
    event.preventDefault();
  });
  bar.addEventListener("pointermove", event => {
    if (!drag || !area) return;
    const point = axis === "y" ? event.clientY : event.clientX;
    area[axis === "y" ? "scrollTop" : "scrollLeft"] = drag.offset + (point - drag.start) * drag.scale;
    paint();
  });
  bar.addEventListener("lostpointercapture", () => {
    drag = null; bar.classList.remove("dragging"); idle = setTimeout(hide, 800);
  });
  addEventListener("resize", paint, { passive: true });
})();
