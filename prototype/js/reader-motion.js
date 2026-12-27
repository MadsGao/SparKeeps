// Keep the outgoing column in its own scrollport. Sticky headers, wrapped
// toolbars and timelines with no header all retain their actual coordinates.
let readerMotion = null;
function retainColumn(opening, href, progress, y = scrollY) {
  const column = $("#view").parentElement;
  const top = $("#topbar");
  const rect = column.getBoundingClientRect();
  const height = top.offsetHeight;
  const next = column.cloneNode(false);
  next.append(top.cloneNode(false), $("#view").cloneNode(false));
  column.before(next);
  column.inert = true;
  column.classList.add("reader-outgoing");
  // Don't let global player/reader lookups see a stale video after going back.
  for (const node of $$("[id]", column)) {
    if (!["library-controls", "subscription-controls", "notes-launch", "research-document", "work-directions"].includes(node.id)) node.removeAttribute("id");
  }
  if (!height) top.hidden = true;
  Object.assign(column.style, {left: rect.left + "px", width: rect.width + "px"});
  column.scrollTop = y;
  column.querySelectorAll("video").forEach(video => video.pause());
  next.classList.add(opening ? "reader-front" : "reader-behind");
  readerMotion = { column, next, opening, href, progress, y, animations: [] };
}

function endReaderMotion() {
  const flight = readerMotion;
  if (!flight) return;
  readerMotion = null;
  flight.column.remove();
  flight.sheet?.classList.remove("reader-sheet");
  flight.background?.remove();
  flight.next.classList.remove("reader-front", "reader-behind");
  flight.animations.forEach(animation => animation.cancel());
  flight.resolve?.();
}

// A second navigation starts at the visible fraction, even when the history
// entry changes direction before the previous animation's first paint.
function interruptReaderMotion(href, opening) {
  const flight = readerMotion;
  let progress = opening ? 0 : 1;
  if (flight && flight.href === href && flight.opening !== opening) {
    const t = flight.animations[0]?.effect.getComputedTiming().progress ?? 0;
    progress = flight.progress + (Number(flight.opening) - flight.progress) * t;
  }
  endReaderMotion();
  return progress;
}

function visibleBox(element) {
  const box = element?.getBoundingClientRect();
  return box?.width && box.height && box.bottom > 0 && box.top < innerHeight ? box : null;
}

function startReaderMotion() {
  const flight = readerMotion;
  if (!flight || flight.done) return;
  const { column, next, opening, progress } = flight;
  const list = opening ? column : next;
  const detail = opening ? next : column;
  column.scrollTop = flight.y;
  const reader = $(".reader", detail);
  const owner = returnPosition?.selector && $(returnPosition.selector, list);
  const card = returnPosition?.article ? owner?.querySelector(".timeline-article") : owner;
  const target = Number(opening);
  if (!reader || progress === target || (document.hidden && $(".video-stage", reader))) return endReaderMotion();
  const travel = !reduced && card?.matches("[data-feed-id], .timeline-article") && visibleBox(card) && !deletedArticleFocus &&
    returnPosition.href === flight.href && !$(".floating", reader);
  const duration = travel ? (opening ? 390 : 320) : 140;
  const timing = { duration: duration * Math.abs(target - progress), fill: "both",
    easing: travel ? "cubic-bezier(.22,.72,.24,1)" : "linear" };
  // A throttled webview's last frame timestamp may predate this click by
  // more than the entire transition. Start every track on the same fresh clock.
  const start = performance.now();
  const animate = (node, frame, steps = 1, pseudoElement = null) => {
    if (!node) return;
    const frames = Array.from({length: steps + 1}, (_, i) => frame(progress + (target - progress) * i / steps));
    const animation = node.animate(frames, pseudoElement ? {...timing, pseudoElement} : timing);
    animation.startTime = start;
    flight.animations.push(animation);
  };
  animate(list, t => ({opacity: travel ? (1 - t) ** 2 : 1 - t}), 8);
  if (!travel) {
    animate(detail, t => ({opacity:t}));
  } else {
    const sheet = $(".video-paper", reader);
    if (sheet && !$(".video-stage", reader)) {
      const background = document.createElement("div");
      background.className = "reader-paper-bg";
      sheet.classList.add("reader-sheet");
      sheet.prepend(background);
      Object.assign(flight, {sheet, background});
      animate(background, t => ({opacity:1 - (1 - t) ** 2}), 8);
    }
    const paper = $(".manuscript", reader) || $(".video-paper", reader);
    const stage = $(".video-stage", reader);
    if (stage && !opening) {
      const wash = Number(getComputedStyle(stage, "::before").opacity);
      animate(stage, t => ({opacity: wash * t}), 1, "::before");
    }
    const cover = $(".vslot, .x-cover, .gal-main", reader);
    const thumb = $(".article-art, .post-preview, .media", card);
    const from = visibleBox(thumb), to = visibleBox(cover);
    const shared = from && to;
    // A single live player (including its paused frame), never a JPEG copy.
    // Scale uniformly and crop to the thumbnail instead of stretching the image.
    if (shared) {
      const scale = Math.max(from.width / to.width, from.height / to.height);
      const x = from.left + from.width / 2 - to.left - to.width * scale / 2;
      const y = from.top + from.height / 2 - to.top - to.height * scale / 2;
      const insetX = (to.width - from.width / scale) / 2;
      const insetY = (to.height - from.height / scale) / 2;
      animate(thumb, () => ({opacity:0}));
      animate(cover, t => ({
        transformOrigin: "0 0",
        transform: `translate(${x*(1-t)}px,${y*(1-t)}px) scale(${scale+(1-scale)*t})`,
        clipPath: `inset(${insetY*(1-t)}px ${insetX*(1-t)}px round ${8*(1-t)}px)`,
      }));
    } else animate(cover, t => ({opacity:t}));
    const text = $(".post-link h3, .post-link p, h3, .m-quote", card);
    const heading = $("h1, .prose p", reader);
    const source = visibleBox(text);
    const dest = visibleBox(heading);
    const bounds = visibleBox(paper);
    const video = cover?.matches(".vslot");
    if (bounds && (shared || (!video && source && dest))) {
      const alignText = !video && source && dest;
      const scale = alignText ? Math.min(1, parseFloat(getComputedStyle(text).fontSize) / parseFloat(getComputedStyle(heading).fontSize)) : 1;
      const x = alignText ? source.x - bounds.x - (dest.x - bounds.x)*scale : from.x + from.width/2 - bounds.x - bounds.width/2;
      const y = alignText ? source.y - bounds.y - (dest.y - bounds.y)*scale : from.bottom - bounds.y;
      const height = Math.min(bounds.height, innerHeight + Math.max(0,-bounds.top));
      const foldedHeight = alignText ? (dest.bottom - bounds.y) : 0;
      if (alignText) {
        // The reader title can wrap earlier than its single-line preview.
        // Clear the whole caption beneath it, including the excerpt.
        const caption = text.closest(".article-caption, .post-link, .lbody") || text;
        animate(caption, t => ({opacity: Math.max(0, 1 - 16*t)}), 16);
        const ink = getComputedStyle(text).color;
        const finalInk = getComputedStyle(heading).color;
        animate(heading, t => ({color: `color-mix(in srgb, ${ink}, ${finalInk} ${t*100}%)`}));
      }
      animate(paper, t => ({
        opacity: alignText ? Math.min(1, 16*t) : t,
        transformOrigin: "0 0",
        transform: `translate(${x*(1-t)}px,${y*(1-t)}px) scale(${scale+(1-scale)*t})`,
        clipPath: `inset(0 0 max(0px, calc(100% - ${foldedHeight+(height-foldedHeight)*t}px)))`,
      }), alignText ? 16 : 1);
    } else animate(paper, t => ({opacity:t}));
    for (const node of $$(".reader-nav, .work-dock, #notes-launch, .x-article > .reader-author, .x-post .reader-author, .rplayer:not(.playing) .rp-play, .vbar, .research-side, .topbar", detail)) {
      animate(node, t => ({opacity:t}));
    }
  }
  flight.done = new Promise(resolve => { flight.resolve = resolve; });
  flight.animations[0].onfinish = () => { if (readerMotion === flight) endReaderMotion(); };
}

motionPreference.addEventListener("change", () => {
  if (reduced && readerMotion?.done) endReaderMotion();
});
