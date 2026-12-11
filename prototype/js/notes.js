// 作品详情的文字选区、批注和灵感抽屉。
let pending = { quote: null, t: null, fid: null };
let selectedText = null, activeMarkId = null, markTimer;
let highlightTarget = null, cardOpenTimer, cardCloseTimer, cardFadeTimer, cardKind = null;

$("#selBar .mine").insertAdjacentHTML("afterbegin", ic("pen"));
$("#selBar .ai").insertAdjacentHTML("afterbegin", ic("sparkle"));

function ideaLine(x) {
  return `<article class="iline" data-idea="${x.id}">
    ${x.text ? `<p class="serif">${esc(x.text)}</p>` : ""}
    ${x.quote ? `<button class="n-quote" onclick="locateIdea('${x.id}', true)">“${esc(x.quote)}”${x.t != null ? `<span class="num">${mmss(x.t)}</span>` : ""}</button>` : ""}
    <footer class="idea-footer"><span>${x.day} ${x.time}${x.adopted ? "，采纳自 AI 建议" : ""}</span>
      ${ideaBookmark(x)}
      <button class="btn sm ghost" aria-haspopup="dialog" onclick="openIdeaDetail('${x.id}', researchFrom() || 'today')">编辑</button><button class="btn sm ghost mark-delete" onclick="deleteIdea('${x.id}')">删除</button></footer>
  </article>`;
}

function currentFid() {
  if (route.name === "research") return route.arg;
  return null;
}

// —— 选中文字后的工具条（全局） ——
function positionNoteBar(bar, rect) {
  bar.hidden = false;
  const minTop = ($("#topbar")?.getBoundingClientRect().bottom || 0) + 4;
  const above = rect.top - bar.offsetHeight - 7;
  const reader = $("#reader")?.getBoundingClientRect();
  const leftEdge = Math.max(8, reader?.left ?? 8);
  const rightEdge = Math.min(innerWidth - 8, reader?.right ?? innerWidth - 8);
  const width = bar.offsetWidth;
  const centered = rect.left + rect.width / 2 - width / 2;
  const right = rect.right + 8;
  const left = rect.left - width - 8;
  const preferred = centered + width > rightEdge ? (left >= leftEdge ? left : right) : centered;
  const minLeft = width <= rightEdge - leftEdge ? leftEdge : 8;
  const maxLeft = width <= rightEdge - leftEdge ? rightEdge - width : innerWidth - width - 8;
  bar.style.left = Math.max(minLeft, Math.min(maxLeft, preferred)) + "px";
  bar.style.top = Math.max(minTop, Math.min(innerHeight - bar.offsetHeight - 8, above < minTop ? rect.bottom + 7 : above)) + "px";
}

function visibleSelectionRect(range) {
  const top = $("#topbar")?.getBoundingClientRect().bottom || 0;
  return Array.from(range.getClientRects()).find((rect) => rect.width && rect.bottom > top && rect.top < innerHeight);
}

function readSelection() {
  if (selectionDraft) return;
  const bar = $("#selBar");
  const selection = getSelection(), quote = selection.toString().trim();
  closeHighlightCard(true);
  bar.hidden = true;
  selectedText = null;
  if (!currentFid() || !quote || !selection.rangeCount) return;
  const range = selection.getRangeAt(0);
  const start = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
  const end = range.endContainer.nodeType === 1 ? range.endContainer : range.endContainer.parentElement;
  const box = start.closest("[data-read]");
  if (!box || !end.closest("[data-read]")) return;
  const source = start.closest("[data-annotation]");
  const target = end.closest("[data-annotation]");
  const fragments = [];
  if (source && target && quote.length <= 2000) {
    for (const node of $$("#reader [data-annotation]")) {
      if (!range.intersectsNode(node)) continue;
      const part = document.createRange();
      part.selectNodeContents(node);
      if (node === source) part.setStart(range.startContainer, range.startOffset);
      if (node === target) part.setEnd(range.endContainer, range.endOffset);
      const text = part.toString();
      if (!text.trim()) continue;
      part.setStart(node, 0);
      const offset = part.toString().length - text.length;
      fragments.push({ source: node.dataset.annotation, offset: offset + text.length - text.trimStart().length, text: text.trim() });
    }
  }
  const t = start.closest("[data-t]")?.dataset.t;
  selectedText = { quote: quote.slice(0, 2000), t: t == null ? null : Number(t), fragments,
    paragraph: start.closest("[data-i]")?.dataset.i, layer: box.dataset.layer || "author", fid: currentFid() };
  bar.querySelector(".mine").hidden = !fragments.length;
  hideMarkBar();
  const rect = visibleSelectionRect(range);
  if (rect) {
    positionNoteBar(bar, rect);
    if (start.matches(":hover") || start.closest(":hover")) queueHighlightCard(start.closest("[data-annotation]") || start, true);
  }
}

document.addEventListener("mouseup", (e) => {
  if (!e.target.closest(".sel-bar, #hcard")) readSelection();
});
document.addEventListener("keyup", (e) => {
  if (e.shiftKey && e.key.startsWith("Arrow")) readSelection();
});
document.addEventListener("selectionchange", () => {
  if (selectedText && !selectionDraft && !getSelection()?.toString().trim()) {
    selectedText = null;
    $("#selBar").hidden = true;
    if (!$("#hcard .highlight-inline-editor")) closeHighlightCard(true);
  }
});
for (const bar of $$(".sel-bar")) bar.addEventListener("mousedown", (e) => e.preventDefault());
$("#hcard").addEventListener("mousedown", (e) => {
  if (e.target.closest(".video-linked-note > button")) e.preventDefault();
});

function selAction(k) {
  const selection = selectedText;
  if (!selection || selection.fid !== currentFid()) return;
  if (k === "note") {
    openSelectionNote(selection);
    return;
  }
  $("#selBar").hidden = true;
  selectedText = null;
  getSelection().removeAllRanges();
  if (k === "ai") {
    openDrawer("ai", true, selection);
    return;
  }
  run(async () => {
    await request("/ideas", "POST", { content_id: selection.fid, kind: "highlight", quote: selection.quote, anchor: selectedAnchor(selection) });
    await refreshPage();
    toast("已保存到我的灵感");
  });
}

const selectionForm = $("#selection-note");
const selectionInput = selectionForm.querySelector("textarea");
const tagPicker = $("#selection-tags");
const tagDock = tagPicker.closest(".tag-dock");
const noteCapsule = selectionForm.querySelector(".note-capsule");
const tagQuery = tagPicker.querySelector("input");
const tagToggle = selectionForm.querySelector(".tag-toggle");
const noteSubmit = selectionForm.querySelector(".note-submit");
noteSubmit.innerHTML = ic("right");
const noteDismiss = selectionForm.querySelector(".note-dismiss");
noteDismiss.innerHTML = ic("x");
noteDismiss.onclick = dismissSelectionNote;
let selectionDraft = null;

function openSelectionNote(selection) {
  const bar = $("#selBar");
  const rect = bar.getBoundingClientRect();
  const range = getSelection().rangeCount ? getSelection().getRangeAt(0).cloneRange() : null;
  selectionDraft = { selection, range, tags: new Set(), rect, saving: false };
  selectedText = null;
  if (range && window.Highlight && window.CSS?.highlights) CSS.highlights.set("note-selection", new Highlight(range));
  bar.hidden = true;
  getSelection().removeAllRanges();
  selectionForm.hidden = false;
  positionSelectionNote();
  if (!reduced) {
    const box = noteCapsule.getBoundingClientRect();
    const timing = { duration: 320, easing: "cubic-bezier(.18,.84,.24,1)" };
    noteCapsule.animate([
      { width: rect.width + "px", transform: `translate(${rect.left-box.left}px,${rect.top-box.top}px)` },
      { width: box.width + "px", transform: "none" }
    ], timing);
    for (const control of noteCapsule.children) control.animate([{ opacity: 0 }, { opacity: 1 }],
      { duration: 150, delay: 75, fill: "backwards" });
    tagDock.animate([{ opacity: 0, transform: "translateX(-18px) scale(.72)" }, { opacity: 1, transform: "none" }],
      { ...timing, delay: 65, fill: "backwards" });
  }
  selectionInput.focus({ preventScroll: true });
}

// Paint the same SVG geometry into the surface and the clip. WKWebView
// supports the SVG d attribute even on systems without the CSS d property.
const dockMotion = new WeakMap();
function paintDock(dock, near, far, top, bottom) {
  const open = dock.querySelector(".tag-toggle").getAttribute("aria-expanded") === "true";
  let motion = dockMotion.get(dock);
  if (!motion) {
    motion = { progress: open ? 1 : 0, frame: 0 };
    dockMotion.set(dock, motion);
  }
  cancelAnimationFrame(motion.frame);
  const from = motion.progress, to = Number(open);
  const started = performance.now();
  const duration = reduced ? 0 : 370 * Math.abs(to - from);
  const shapes = dock.querySelectorAll(".tag-shape");
  function draw(now) {
    const t = duration ? Math.min(1, Math.max(0, (now - started) / duration)) : 1;
    const p = motion.progress = from + (to - from) * t * t * (3 - 2 * t);
    const point = (x, y, cx = 22, cy = 0) => `${cx + (x - cx) * p} ${cy + (y - cy) * p}`;
    const d = `M15.56 -15.56 C${point(23,-8,20,-11)} ${point(near,-4,22,-6)} ${point(near,-16)}
      L${point(near,top+16)} Q${point(near,top)} ${point(near+16,top)}
      L${point(far-16,top)} Q${point(far,top)} ${point(far,top+16)}
      L${point(far,bottom-16)} Q${point(far,bottom)} ${point(far-16,bottom)}
      L${point(near+16,bottom)} Q${point(near,bottom)} ${point(near,bottom-16)}
      L${point(near,16)} C${point(near,4,22,6)} ${point(23,8,20,11)} 15.56 15.56 A22 22 0 1 1 15.56 -15.56 Z`;
    for (const shape of shapes) shape.setAttribute("d", d);
    if (t < 1 && dock.isConnected) motion.frame = requestAnimationFrame(draw);
  }
  draw(started);
}

function positionSelectionNote() {
  if (!selectionDraft) return;
  const { range, rect } = selectionDraft;
  const anchor = range && visibleSelectionRect(range);
  if (anchor) positionNoteBar(selectionForm, anchor);
  else {
    selectionForm.style.left = Math.max(8, Math.min(innerWidth - selectionForm.offsetWidth - 8, rect.left + (rect.width - selectionForm.offsetWidth) / 2)) + "px";
    selectionForm.style.top = Math.max(8, Math.min(innerHeight - selectionForm.offsetHeight - 8, rect.top)) + "px";
  }
  const box = tagDock.getBoundingClientRect();
  const side = innerWidth - box.right >= tagPicker.offsetWidth + 22 ? "right" :
    (box.top > innerHeight - box.bottom ? "above" : "below");
  tagDock.dataset.side = side;
  const centerY = box.top + box.height / 2;
  const halfHeight = tagPicker.offsetHeight / 2;
  const shift = Math.max(8 + halfHeight - centerY, Math.min(0, innerHeight - 8 - halfHeight - centerY));
  tagPicker.style.setProperty("--shift-y", shift + "px");
  const width = tagPicker.offsetWidth, height = tagPicker.offsetHeight;
  // Use layout dimensions so the dock's entrance transform cannot shrink the target.
  const near = tagDock.offsetWidth / 2 + 10;
  const bounds = side === "right" ? [near, near + width, shift - halfHeight, shift + halfHeight] :
    side === "below" ? [near, near + height, -22, width - 22] :
      [near, near + height, 22 - width, 22];
  for (const shape of tagDock.querySelectorAll(".tag-shape")) shape.setAttribute("transform", `translate(22 22) rotate(${side === "right" ? 0 : side === "below" ? 90 : -90})`);
  paintDock(tagDock, ...bounds);
}

new ResizeObserver(positionSelectionNote).observe(tagPicker);

function dismissSelectionNote() {
  const draft = selectionDraft;
  if (!draft || draft.saving || selectionForm.inert) return;
  if (reduced) return closeSelectionNote();

  const panelWasOpen = !tagPicker.inert;
  selectionForm.inert = true;
  tagPicker.inert = true;
  tagToggle.setAttribute("aria-expanded", "false");
  positionSelectionNote();
  const box = selectionForm.getBoundingClientRect();
  const width = Math.min(draft.rect.width, box.width);
  const left = (box.width - width) / 2;
  const timing = { duration: 260, delay: panelWasOpen ? 140 : 0, easing: "cubic-bezier(.3,0,.45,1)", fill: "forwards" };

  for (const control of noteCapsule.children) control.animate({ opacity: 0 }, { duration: 110, fill: "forwards" });
  tagDock.animate({ opacity: 0, transform: `translateX(-${left}px) scale(.74)` }, timing);
  const exit = noteCapsule.animate([
    {},
    { width: width + "px", height: draft.rect.height + "px", transform: `translateX(${left}px)`, opacity: .85, offset: .78 },
    { width: width + "px", height: draft.rect.height + "px", transform: `translateX(${left}px)`, opacity: 0 }
  ], timing);
  exit.finished.then(() => {
    if (selectionDraft === draft) closeSelectionNote();
  }, () => {});
}

function closeSelectionNote() {
  selectionDraft = null;
  selectionForm.hidden = true;
  selectionForm.inert = false;
  for (const animation of selectionForm.getAnimations({ subtree: true })) animation.cancel();
  selectionForm.reset();
  selectionInput.style.height = "";
  selectionInput.readOnly = false;
  noteDismiss.disabled = tagToggle.disabled = false;
  delete tagToggle.dataset.count;
  noteSubmit.disabled = true;
  tagPicker.inert = true;
  tagToggle.setAttribute("aria-expanded", "false");
  positionSelectionNote();
  window.CSS?.highlights?.delete("note-selection");
}

function renderTagChoices() {
  const query = tagQuery.value.trim();
  const tags = [...new Set([...libraryTags(), ...selectionDraft.tags])];
  const matches = tags.filter(tag => tag.toLowerCase().includes(query.toLowerCase()));
  const option = (tag, label) => `<button type="button" data-tag="${esc(tag)}" aria-pressed="${selectionDraft.tags.has(tag)}">${esc(label)}<span class="tag-light" aria-hidden="true"></span></button>`;
  tagPicker.querySelector(".tag-choices").innerHTML = matches.map(tag => option(tag, "# " + tag)).join("") +
    (query && !tags.includes(query) ? option(query, "新建「" + query + "」") : "");
}

function toggleSelectionTags(open) {
  tagPicker.inert = !open;
  tagToggle.setAttribute("aria-expanded", String(open));
  if (open) {
    tagQuery.value = "";
    renderTagChoices();
    positionSelectionNote();
    tagQuery.focus();
  } else selectionInput.focus({ preventScroll: true });
}

tagToggle.onclick = () => toggleSelectionTags(tagPicker.inert);
tagQuery.oninput = renderTagChoices;
selectionInput.onfocus = () => {
  tagPicker.inert = true;
  tagToggle.setAttribute("aria-expanded", "false");
  positionSelectionNote();
};
tagPicker.onclick = async event => {
  const button = event.target.closest("button[data-tag]");
  if (!button || !selectionDraft) return;
  const tags = selectionDraft.tags, tag = button.dataset.tag;
  const originalQuery = tagQuery.value;
  if (!D.ideaTags.has(tag)) {
    if (tags.size >= 32) return toast("最多选择 32 个标签");
    const draft = selectionDraft;
    if (button.disabled) return;
    button.disabled = true;
    try {
      const saved = await request("/idea-tags", "POST", { name: tag });
      D.ideaTags.add(saved.name);
    } catch (error) {
      button.disabled = false;
      toast(error.message);
      return;
    }
    if (selectionDraft !== draft || draft.saving) return;
  }
  if (tags.has(tag)) tags.delete(tag);
  else if (tags.size < 32) tags.add(tag);
  else return toast("最多选择 32 个标签");
  if (tags.size) tagToggle.dataset.count = tags.size;
  else delete tagToggle.dataset.count;
  if (tagQuery.value !== originalQuery || tagPicker.inert) return;
  let choice = button;
  if (tagQuery.value || !choice.isConnected || choice.disabled) {
    tagQuery.value = "";
    renderTagChoices();
    choice = tagPicker.querySelector(`button[data-tag="${CSS.escape(tag)}"]`);
  }
  if (choice) {
    choice.setAttribute("aria-pressed", String(tags.has(tag)));
    choice.classList.toggle("tag-just-lit", tags.has(tag));
  }
  tagQuery.focus();
};

selectionInput.oninput = () => {
  selectionInput.style.height = "auto";
  selectionInput.style.height = Math.min(100, selectionInput.scrollHeight) + "px";
  noteSubmit.disabled = !selectionInput.value.trim();
  positionSelectionNote();
};

selectionForm.onkeydown = event => {
  if (event.isComposing || event.keyCode === 229 || event.key !== "Enter" || event.shiftKey) return;
  if (event.target === tagQuery) {
    event.preventDefault();
    const exact = [...tagPicker.querySelectorAll("button")].find(button => button.dataset.tag === tagQuery.value.trim());
    (exact || tagPicker.querySelector("button"))?.click();
  } else if (event.target === selectionInput) {
    event.preventDefault();
    if (!noteSubmit.disabled) selectionForm.requestSubmit();
  }
};
selectionForm.onsubmit = event => {
  event.preventDefault();
  const draft = selectionDraft, text = selectionInput.value.trim();
  if (!text || !draft || draft.saving || draft.selection.fid !== currentFid()) return;
  draft.saving = true;
  const selection = draft.selection;
  toggleSelectionTags(false);
  selectionInput.readOnly = noteDismiss.disabled = tagToggle.disabled = noteSubmit.disabled = true;
  run(async () => {
    try {
      await request("/ideas", "POST", { content_id: selection.fid, text, quote: selection.quote,
        anchor: selectedAnchor(selection), tags: [...draft.tags] });
      if (draft === selectionDraft) closeSelectionNote();
      await refreshPage();
      toast("已保存到灵感库");
    } finally {
      if (draft === selectionDraft) {
        draft.saving = false;
        selectionInput.readOnly = false;
        noteDismiss.disabled = tagToggle.disabled = noteSubmit.disabled = false;
      }
    }
  });
};

document.addEventListener("pointerdown", event => {
  if (!selectionDraft || selectionForm.contains(event.target)) return;
  if (!tagPicker.inert) toggleSelectionTags(false);
  if (!selectionForm.inert && !selectionInput.value && !selectionDraft.tags.size && !selectionDraft.saving) closeSelectionNote();
});
// —— 作品详情抽屉 ——
const drawerState = { id: null, side: "notes", trigger: null, draft: "", signature: "" };
const splitBelow = matchMedia("(max-width: 600px)");

function syncSplitTop() {
  $("#research")?.style.setProperty("--split-top", ($("#topbar").offsetHeight + 12) + "px");
}
addEventListener("resize", syncSplitTop, { passive: true });

function setDrawerOpen(open) {
  const research = $("#research");
  const anchor = !splitBelow.matches && scrollY > 20 &&
    $$("#reader :is(.vslot, .r-head, .r-description, .transcript p, .focus, .prose p, .gal)").find((node) => {
      const rect = node.getBoundingClientRect();
      return rect.height && rect.bottom > $("#topbar").offsetHeight + 24;
    });
  const top = anchor ? anchor.getBoundingClientRect().top : 0;
  const change = Symbol();
  drawerState.change = change;
  research.classList.toggle("drawer-open", open);
  if (!anchor) return;
  const end = performance.now() + (reduced ? 0 : 350);
  const keepPosition = (now) => {
    if (drawerState.change !== change || !anchor.isConnected) return;
    const delta = anchor.getBoundingClientRect().top - top;
    if (Math.abs(delta) > 1) scrollBy(0, delta);
    if (!reduced && now < end) requestAnimationFrame(keepPosition);
  };
  requestAnimationFrame(keepPosition);
}

async function openDrawer(side = "notes", withAnchor = false, chatQuote = "", focus = true) {
  const drawer = $("#drawer");
  if (!drawer || !D.details[currentFid()]) return false;
  cancelIrisExit(drawer);
  const body = drawer.querySelector(".np-body");
  if (drawer.pendingSwitch?.side === side && !withAnchor) return false;
  drawer.pendingSwitch?.forEach(animation => animation.cancel());
  drawer.pendingSwitch = null;
  if (drawer.classList.contains("on") && body?.dataset.side === side) {
    if (side === "ai" && chatQuote && !visibleChat()?.dataset.chat) {
      mountIris(drawer, chatQuote);
    } else {
      if (side === "ai" && chatQuote) Object.assign(irisContext(), { id: currentFid(), quote: chatQuote.quote, t: chatQuote.t });
      syncChatContext();
      if (focus) body.querySelector("textarea")?.focus({ preventScroll: true });
    }
    return true;
  }
  if (!body || !drawer.classList.contains("on") || reduced || !body.animate) {
    mountDrawer(side, withAnchor, chatQuote, focus);
    return true;
  }

  const direction = side === "notes" ? 1 : -1;
  // Keep the outer panel anchored. A reverse click picks up the current visual position.
  const exits = Array.from(drawer.children, node => {
    const style = getComputedStyle(node);
    return node.animate([
      { opacity: style.opacity, transform: style.transform },
      { opacity: 0, transform: `translateY(${-4 * direction}px)` }
    ], { duration: 95, easing: "ease-in", fill: "forwards" });
  });
  exits.side = side;
  drawer.pendingSwitch = exits;
  try {
    await Promise.allSettled(exits.map(animation => animation.finished));
    if (drawer.pendingSwitch !== exits || !body.isConnected || !drawer.classList.contains("on")) return false;
    mountDrawer(side, withAnchor, chatQuote, focus);
    if (reduced) return true;
    for (const node of drawer.children) {
      node.animate([
        { opacity: 0, transform: `translateY(${6 * direction}px)` },
        { opacity: 1, transform: "none" }
      ], { duration: 180, easing: "cubic-bezier(.2,.75,.25,1)" });
    }
    return true;
  } finally {
    if (drawer.pendingSwitch === exits) drawer.pendingSwitch = null;
    exits.forEach(animation => animation.cancel());
  }
}

function mountDrawer(side, withAnchor, chatQuote, focus) {
  const id = currentFid(), f = D.details[id];
  if (!f) return;
  const drawer = $("#drawer");
  if (drawerState.id !== id) {
    drawerState.id = id;
    const stored = irisScroll.get(id) || {};
    drawerState.draft = stored.draft || "";
    if (pending.fid !== id) pending = stored.anchor || { fid: id, quote: null, t: null };
  } else rememberDraft();
  if (!withAnchor && pending.fid !== id) pending = { fid: id, quote: null, t: null };
  const opening = !drawer.classList.contains("on");
  if (opening) {
    drawerState.trigger = document.activeElement;
    drawerState.scroll = scrollY;
  }
  drawerState.side = side;
  drawerState.signature = "";
  drawer.inert = false;
  if (side !== "ai") {
    drawer.innerHTML = `<header class="drawer-head"><b>${side === "notes" ? '我的灵感 <small class="note-count"></small>' : "作品历史分析"}</b>
      ${side === "history" ? `<button class="ibtn notes-iris" onclick="openDrawer('ai')" title="与助理对话" aria-label="与助理对话">${ghostMarkup(30)}</button>` : ""}
      <button class="ibtn" onclick="closeDrawer()" aria-label="关闭抽屉">${ic("x")}</button></header><div class="np-body"></div>`;
  }
  drawer.classList.add("on");
  if (opening) {
    syncSplitTop();
    setDrawerOpen(true);
  }
  if (side === "ai") { mountIris(drawer, withAnchor ? chatQuote : null); return; }
  refreshDrawer(f);
  if (focus) requestAnimationFrame(() => {
    if (drawer.classList.contains("on") && drawerState.id === id) {
      (side === "notes" ? $("#panelText") : side === "ai" ? $("#work-question") : $(".np-tabs .on"))?.focus({ preventScroll: true });
    }
  });
}

function rememberDraft() {
  keepChatDraft();
  const text = $("#panelText");
  if (!text || !drawerState.id) return;
  drawerState.draft = text.value;
  const state = irisScroll.get(drawerState.id) || {};
  if ($(".note-list")) state.notes = $(".note-list").scrollTop;
  Object.assign(state, { draft: text.value, anchor: pending.fid === drawerState.id ? pending : state.anchor });
  irisScroll.set(drawerState.id, state);
}

function refreshDrawer(f) {
  if (!$("#drawer.on") || drawerState.side === "ai" || drawerState.id !== f.id) return;
  const mine = ideasOf(f.id), side = drawerState.side;
  const signature = JSON.stringify([side, mine.length, side === "history" ? f.analyses : mine]);
  if (signature === drawerState.signature) return;
  drawerState.signature = signature;
  const body = $(".np-body"), mounted = body.dataset.side === side;
  if (!mounted) {
    body.dataset.side = side;
    if (side === "notes") {
      const askLabel = esc("问 " + irisProfile.name);
      body.innerHTML = `<div class="note-list"></div>
        <button type="button" class="note-assistant" onclick="openDrawer('ai')" aria-label="${askLabel}" title="${askLabel}">${ghostMarkup(44)}</button>` + drawerComposer(false);
      $("#panelText").value = drawerState.draft || "";
    }
    syncChatContext();
  }
  if ($(".note-count")) $(".note-count").textContent = mine.length || "";
  if (side === "history") {
    body.innerHTML = `<button class="btn sm ghost" onclick="openDrawer('ai')">返回对话</button>${aiPanel(f)}`;
    return;
  }
  const list = $(".note-list");
  const stored = irisScroll.get(f.id)?.[side];
  const y = mounted ? list.scrollTop : stored;
  const anchor = mounted && side === "notes" && y > 45 ? [...list.children].find(c => c.getBoundingClientRect().bottom > list.getBoundingClientRect().top) : null;
  const anchorY = anchor?.getBoundingClientRect().top;
  const positions = new Map();
  if (mounted && side === "notes" && y <= 45 && noteSaving.has(f.id) && !reduced) {
    for (const card of list.querySelectorAll(".iline")) {
      if (card.offsetTop > list.scrollTop + list.clientHeight) break;
      positions.set(card.dataset.idea, card.getBoundingClientRect().top);
    }
  }
  list.innerHTML = mine.map(ideaLine).join("") ||
    '<div class="iris-empty">' + ic("pen") + '<p>这里会收好你关于这件作品的想法。</p></div>';
  list.scrollTop = y || 0;
  for (const card of list.querySelectorAll(".iline")) {
    const before = positions.get(card.dataset.idea);
    if (before != null) {
      const offset = before - card.getBoundingClientRect().top;
      if (offset) card.animate([{ transform: `translateY(${offset}px)` }, { transform: "none" }],
        { duration: 260, easing: "cubic-bezier(.2,.8,.25,1)" });
    }
  }
  if (anchor?.dataset.idea) {
    const replacement = list.querySelector('[data-idea="' + CSS.escape(anchor.dataset.idea) + '"]');
    if (replacement) list.scrollTop += replacement.getBoundingClientRect().top - anchorY;
  }
  syncComposer();
}

async function closeDrawer(restoreFocus = true) {
  const drawer = $(".drawer.on");
  if (!drawer) return;
  if (restoreFocus && !reduced && drawer.querySelector(".chat-log")) {
    if (drawer.irisExit) return;
    drawer.pendingSwitch?.forEach(animation => animation.cancel());
    drawer.pendingSwitch = null;
    if (!await playIrisExit(drawer)) return;
  }
  cancelIrisExit(drawer);
  if (drawer.id === "iris-global") {
    keepChatDraft();
    drawer.classList.remove("on");
    drawer.hidden = true;
    drawer.replaceChildren();
    if (restoreFocus) $("#iris-launch").focus({ preventScroll: true });
    return;
  }
  rememberDraft();
  drawer.classList.remove("on");
  drawer.inert = true;
  drawer.replaceChildren();
  if (restoreFocus) {
    setDrawerOpen(false);
    if (splitBelow.matches) scrollTo(0, drawerState.scroll);
  } else $("#research")?.classList.remove("drawer-open");
  if (restoreFocus) drawerState.trigger?.focus({ preventScroll: true });
}

function selectedAnchor(value) {
  return { start: value.t ?? null, paragraph: value.paragraph ?? null, image: value.image ?? null,
    layer: value.layer || "author", ...(value.fragments?.length ? { fragments: value.fragments } : {}) };
}

function renderAnnotations(f) {
  const units = $$("#reader [data-annotation]");
  const bySource = new Map(units.map((node) => [node.dataset.annotation, { node, ranges: [] }]));
  for (const idea of ideasOf(f.id)) {
    if (!idea.quote || !idea.anchor) continue;
    const anchor = idea.anchor;
    const source = f.kind !== "video" ? "article" : anchor.layer === "ai" ? "edited" : "original";
    let fragments = anchor.fragments || [{ source: `${source}:${anchor.paragraph}`, text: idea.quote }];
    if (!anchor.fragments && anchor.paragraph == null) {
      const matches = units.filter((node) => node.dataset.annotation.startsWith(`${source}:`) &&
        (idea.t == null || Number(node.closest("[data-t]")?.dataset.t) === idea.t) && node.textContent.includes(idea.quote));
      fragments = matches.length === 1 ? [{ source: matches[0].dataset.annotation, text: idea.quote }] : [];
    }
    for (const fragment of fragments) {
      const unit = bySource.get(fragment.source);
      if (!unit || !fragment.text) continue;
      const text = unit.node.textContent;
      let start = fragment.offset;
      if (start == null || text.slice(start, start + fragment.text.length) !== fragment.text) {
        start = text.indexOf(fragment.text);
        if (start < 0 || text.indexOf(fragment.text, start + 1) >= 0) continue;
      }
      unit.ranges.push({ start, end: start + fragment.text.length, idea });
    }
  }
  for (const { node, ranges } of bySource.values()) {
    const signature = JSON.stringify(ranges.map(({ start, end, idea }) => [start, end, idea.id, Boolean(idea.text)]));
    if (node.dataset.marks === signature) continue;
    node.dataset.marks = signature;
    for (const old of node.querySelectorAll("span.mine-hl[data-mark]")) old.replaceWith(...old.childNodes);
    if (!ranges.length) continue;
    node.normalize();
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    const leaves = [];
    while (walker.nextNode()) leaves.push(walker.currentNode);
    let offset = 0;
    for (const leaf of leaves) {
      const start = offset;
      offset += leaf.length;
      const hits = ranges.filter(range => range.start < offset && range.end > start);
      if (!hits.length) continue;
      const bounds = [...new Set([start, offset, ...hits.flatMap(range =>
        [Math.max(start, range.start), Math.min(offset, range.end)])])].sort((a,b) => a-b);
      const pieces = bounds.slice(1).map((end,i) => {
        const from = bounds[i];
        const marks = hits.filter(range => range.start <= from && range.end >= end);
        const text = leaf.data.slice(from - start, end - start);
        if (!marks.length) return document.createTextNode(text);
        const mark = document.createElement("span");
        mark.className = marks.some(({ idea }) => idea.text) ? "mine-hl has-note" : "mine-hl";
        mark.dataset.mark = marks.map(({ idea }) => idea.id).join(" ");
        mark.tabIndex = 0;
        mark.setAttribute("aria-label", `高亮，${marks.filter(({ idea }) => idea.text).length} 条笔记`);
        mark.setAttribute("aria-describedby", "hcard");
        mark.textContent = text;
        return mark;
      });
      leaf.replaceWith(...pieces);
    }
  }
}

function hideMarkBar() {
  clearTimeout(markTimer);
  $("#markBar").hidden = true;
  closeHighlightCard(true);
}

function closeHighlightCard(immediate = false) {
  clearTimeout(cardOpenTimer); clearTimeout(cardCloseTimer); clearTimeout(cardFadeTimer);
  const card = $("#hcard");
  if (activeConfirm?.button?.closest("#hcard")) cancelConfirm();
  if (immediate || reduced || card.hidden) {
    viewpointMotion?.cancel();
    if (card.classList.contains("editing")) {
      card.classList.remove("editing");
      card.querySelector(".highlight-notes").replaceChildren();
    }
    card.hidden = true; card.classList.remove("on");
    cardKind = null; highlightTarget = null; activeMarkId = null;
    return;
  }
  card.classList.remove("on");
  cardFadeTimer = setTimeout(() => { card.hidden = true; cardKind = null; highlightTarget = null; activeMarkId = null; }, 120);
}
function delayCloseHighlightCard() {
  clearTimeout(cardCloseTimer);
  if ($("#hcard").querySelector(".highlight-inline-editor")) return;
  if (activeConfirm?.button?.closest("#hcard")) return;
  cardCloseTimer = setTimeout(() => {
    if (!highlightTarget?.matches(":hover, :focus-visible") && !$("#hcard").matches(":hover, :focus-within")) closeHighlightCard();
  }, 200);
}
function highlightNotes(ids) {
  const related = ideasOf(currentFid());
  return ids.map(id => related.find(idea => idea.id === id)).filter(idea => idea?.text?.trim());
}
function viewpointHighlightCard() { return ["article", "video"].includes(D.details[currentFid()]?.kind); }
function selectionPointContains(event) {
  const selection = getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return false;
  return [...selection.getRangeAt(0).getClientRects()].some(rect => event.clientX >= rect.left && event.clientX <= rect.right && event.clientY >= rect.top && event.clientY <= rect.bottom);
}
function paintHighlightCard(quote, ids, selection = false) {
  const card = $("#hcard"), notes = highlightNotes(ids);
  card.classList.toggle("video-note-card", viewpointHighlightCard());
  card.setAttribute("aria-label", viewpointHighlightCard() ? "我的观点" : "文字卡片");
  card.querySelector(".highlight-quote").hidden = viewpointHighlightCard();
  if (viewpointHighlightCard()) {
    card.querySelector(".highlight-notes").innerHTML = notes.slice(0, 2).map(idea =>
      `<div class="highlight-note video-linked-note" data-idea-id="${esc(idea.id)}"><span>${esc(idea.text)}</span><button type="button" aria-label="编辑观点" title="编辑观点" onclick="editHighlightViewpoint('${idea.id}')">${ic("pen")}</button></div>`).join("");
    card.querySelector(".highlight-actions").hidden = true;
    return;
  }
  card.querySelector(".highlight-quote").textContent = quote;
  card.querySelector(".highlight-notes").innerHTML = notes.length ? notes.slice(0, 2).map(idea =>
    `<div class="highlight-note"><span>${esc(idea.text)}</span><time>${esc([idea.day, idea.time].filter(Boolean).join(" "))}</time></div>`).join("") +
    (notes.length > 2 ? `<div class="highlight-more">还有 ${notes.length - 2} 条</div>` : "") :
    `<div class="highlight-empty">还没有笔记</div>`;
  card.querySelector(".highlight-actions").hidden = selection;
}
function positionHighlightCard(rect, selection = false) {
  const card = $("#hcard"), paper = (highlightTarget?.closest(".manuscript, .video-paper, .transcript") || $("#reader")).getBoundingClientRect();
  card.hidden = false;
  card.style.removeProperty("--viewpoint-room");
  card.style.width = `${Math.min(320, Math.max(120, paper.width - 16))}px`;
  const width = card.offsetWidth, height = card.offsetHeight;
  const left = Math.max(paper.left + 8, Math.min(rect.left, paper.right - width - 8));
  const bar = $("#selBar").getBoundingClientRect();
  const viewpoint = viewpointHighlightCard();
  const minimum = Math.max(height, 80);
  const bottomRoom = innerHeight - rect.bottom - 16;
  const below = viewpoint ? bottomRoom >= minimum || rect.top < minimum + 16 :
    (selection ? (!$("#selBar").hidden && bar.top < rect.top) : rect.top - height - 8 < paper.top);
  card.dataset.side = below ? "below" : "above";
  card.style.left = `${Math.max(8, Math.min(innerWidth - width - 8, left))}px`;
  const top = below ? rect.bottom + 8 : rect.top - height - 8;
  const y = viewpoint ? Math.max(8, Math.min(top, innerHeight - minimum - 8)) :
    below ? rect.bottom + 8 : rect.top - height - 8;
  card.style.top = `${y}px`;
  if (viewpoint) card.style.setProperty("--viewpoint-room", `${innerHeight - y - 8}px`);
}
function openHighlightCard(mark, selection = false) {
  if (!mark?.isConnected) return;
  const card = $("#hcard");
  const ids = selection ? [...new Set($$("#reader [data-mark]").filter(node => {
    const range = getSelection()?.rangeCount && getSelection().getRangeAt(0);
    return range && range.intersectsNode(node);
  }).flatMap(node => node.dataset.mark.split(" ")))] : mark.dataset.mark.split(" ");
  if (viewpointHighlightCard() && !highlightNotes(ids).length) return;
  cardKind = selection ? "selection" : "mark";
  highlightTarget = mark;
  activeMarkId = ids[0] || null;
  paintHighlightCard(selection ? selectedText?.quote || "" : mark.textContent, ids, selection);
  const rect = selection ? visibleSelectionRect(getSelection().getRangeAt(0)) : mark.getBoundingClientRect();
  if (!rect) return;
  positionHighlightCard(rect, selection);
  void card.offsetHeight;
  card.classList.add("on");
}
function editHighlightViewpoint(id) {
  const card = $("#hcard");
  const row = card.querySelector(`[data-idea-id="${CSS.escape(id)}"]`);
  const idea = D.ideas.find(entry => entry.id === id);
  if (!row || !idea || card.classList.contains("editing")) return;
  const fromHeight = card.getBoundingClientRect().height;
  card.classList.add("editing");
  row.innerHTML = `<form class="highlight-inline-editor iris-composer" onsubmit="event.preventDefault();saveHighlightViewpoint('${id}',this.querySelector('.video-note-save'))"><div class="iris-input"><textarea rows="1" aria-label="编辑观点，Enter 保存，Shift+Enter 换行，Esc 取消" maxlength="30000">${esc(idea.text)}</textarea><button class="video-note-cancel" type="button" onclick="cancelHighlightViewpoint('${id}')">取消</button><button class="video-note-save" type="submit" aria-label="保存">${ic("check")}</button></div><div class="video-note-error" role="alert" hidden>保存失败，内容还在，可以再试一次。<button type="button" onclick="this.closest('form').requestSubmit()">重试</button></div></form>`;
  const input = row.querySelector("textarea");
  input.addEventListener("input", () => { input.style.height = "32px"; input.style.height = `${Math.min(142, input.scrollHeight)}px`; row.querySelector(".video-note-save").disabled = !input.value.trim(); });
  input.addEventListener("keydown", event => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); row.querySelector("form").requestSubmit(); } });
  input.dispatchEvent(new Event("input"));
  input.focus({ preventScroll: true });
  resizeViewpointCard(card, fromHeight);
}
function cancelHighlightViewpoint(id) {
  const card = $("#hcard"), row = card.querySelector(`[data-idea-id="${CSS.escape(id)}"]`);
  const idea = D.ideas.find(entry => entry.id === id);
  if (!row || !idea) return;
  const fromHeight = card.getBoundingClientRect().height;
  card.classList.remove("editing");
  row.innerHTML = `<span>${esc(idea.text)}</span><button type="button" aria-label="编辑观点" title="编辑观点" onclick="editHighlightViewpoint('${id}')">${ic("pen")}</button>`;
  row.querySelector("button").focus({ preventScroll: true });
  resizeViewpointCard(card, fromHeight);
}
function resizeViewpointCard(card, fromHeight) {
  viewpointMotion?.cancel();
  if (reduced) return;
  const height = card.getBoundingClientRect().height;
  if (Math.abs(fromHeight - height) < 1) return;
  viewpointMotion = card.animate([{ height: `${fromHeight}px` }, { height: `${height}px` }],
    { duration: 160, easing: "cubic-bezier(.2,.8,.2,1)" });
}
let viewpointMotion;
async function saveHighlightViewpoint(id, button) {
  const row = button.closest(".video-linked-note"), input = row.querySelector("textarea"), text = input.value.trim();
  if (!text || button.disabled) { input.focus(); return; }
  button.disabled = true;
  input.readOnly = true;
  try {
    await request(`/ideas/${id}`, "PATCH", { text });
    const idea = D.ideas.find(entry => entry.id === id);
    if (idea) idea.text = text;
    if (row.isConnected && row.contains(button)) cancelHighlightViewpoint(id);
    toast("观点已保存");
  } catch (error) { button.disabled = false; input.readOnly = false; if (row.isConnected) { row.querySelector(".video-note-error").hidden = false; input.focus(); } }
}
function queueHighlightCard(mark, selection = false, immediate = false) {
  if ($("#hcard .highlight-inline-editor")) return;
  clearTimeout(cardOpenTimer); clearTimeout(cardCloseTimer); clearTimeout(cardFadeTimer);
  if (cardKind && (highlightTarget !== mark || cardKind !== (selection ? "selection" : "mark"))) closeHighlightCard(true);
  highlightTarget = mark;
  cardOpenTimer = setTimeout(() => { cardOpenTimer = null; openHighlightCard(mark, selection); }, immediate ? 0 : 250);
}
function noteFromHighlight() {
  const mark = highlightTarget;
  if (!mark || !currentFid()) return;
  const idea = D.ideas.find(entry => entry.id === activeMarkId);
  pending = { quote: mark.textContent, t: idea?.t ?? null, fid: currentFid(),
    paragraph: idea?.anchor?.paragraph, layer: idea?.anchor?.layer || "author", fragments: idea?.anchor?.fragments || [] };
  closeHighlightCard(true);
  openDrawer("notes", true);
}
function confirmHighlightDelete(event, button) {
  const id = activeMarkId;
  confirmAction(event, button, "删除", async () => {
    const marks = $$("#reader [data-mark]");
    const index = marks.indexOf(highlightTarget);
    await request(`/ideas/${id}`, "DELETE");
    closeHighlightCard(true);
    await refreshPage();
    const target = $$("#reader [data-mark]")[index] || $$("#reader [data-mark]")[index - 1] || $("#reader");
    if (target?.id === "reader") target.tabIndex = -1;
    target?.focus?.({ preventScroll: true });
    toast("已删除灵感");
  });
}
document.addEventListener("pointerover", e => {
  if (e.target.closest("#hcard")) { clearTimeout(cardCloseTimer); return; }
  const mark = e.target.closest("#reader [data-mark]");
  if (mark && !getSelection()?.toString().trim()) queueHighlightCard(mark);
  else if (selectedText && selectionPointContains(e) && e.target.closest("#reader [data-annotation]")) queueHighlightCard(e.target.closest("#reader [data-annotation]"), true);
});
document.addEventListener("pointerout", e => {
  if (e.target.closest("#hcard, #reader [data-mark], #reader [data-annotation]")) {
    if (e.target.closest("#reader [data-mark]") && e.relatedTarget?.closest?.("#reader [data-mark]") === e.target.closest("#reader [data-mark]")) return;
    if (e.relatedTarget?.closest?.("#hcard, #reader [data-mark]")) return;
    clearTimeout(cardOpenTimer);
    delayCloseHighlightCard();
  }
});
document.addEventListener("focusin", e => {
  const mark = e.target.closest("#reader [data-mark]");
  if (mark && e.target.matches(":focus-visible")) queueHighlightCard(mark, false, true);
  else if (e.target.closest("#hcard")) clearTimeout(cardCloseTimer);
});
document.addEventListener("focusout", e => {
  if (e.target.closest("#hcard, #reader [data-mark]")) delayCloseHighlightCard();
});
document.addEventListener("mousemove", e => {
  if (!selectedText || $("#selBar").hidden) return;
  if (!selectionPointContains(e)) {
    if (cardKind === "selection" && !e.target.closest("#hcard")) delayCloseHighlightCard();
    return;
  }
  if (cardKind === "selection" || cardOpenTimer) return;
  const node = e.target.closest("#reader [data-annotation]");
  if (node && getSelection()?.rangeCount && getSelection().getRangeAt(0).intersectsNode(node)) queueHighlightCard(node, true);
});
document.addEventListener("click", (e) => {
  const mark = e.target.closest("#reader [data-mark]");
  if (!mark) return;
  if (getSelection()?.toString().trim()) return;
  hideMarkBar();
}, true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && e.target.closest("#hcard .highlight-inline-editor")) {
    e.preventDefault(); e.stopImmediatePropagation(); cancelHighlightViewpoint(e.target.closest("[data-idea-id]").dataset.ideaId); return;
  }
  const mark = e.target.closest("#reader [data-mark]");
  if (mark && ["Enter", " "].includes(e.key)) {
    hideMarkBar();
  }
  if (e.key === "Escape" && selectionDraft && !e.isComposing) {
    if (!tagPicker.inert) toggleSelectionTags(false);
    else if (!selectionDraft.saving) dismissSelectionNote();
    e.stopImmediatePropagation();
    return;
  }
  if (e.key === "Escape" && (!$("#selBar").hidden || !$("#markBar").hidden)) {
    $("#selBar").hidden = true;
    getSelection()?.removeAllRanges(); selectedText = null;
    hideMarkBar();
    e.stopImmediatePropagation();
  }
  if (e.key === "Escape" && !$("#hcard").hidden) { closeHighlightCard(true); e.stopImmediatePropagation(); }
  if (e.key === "Tab" && !$("#hcard").hidden && cardKind === "mark" && !viewpointHighlightCard()) {
    const actions = [...$("#hcard .highlight-actions").querySelectorAll("button")];
    if (e.target === highlightTarget && !e.shiftKey) { e.preventDefault(); actions[0].focus(); }
    else if (e.target === actions[0] && e.shiftKey) { e.preventDefault(); highlightTarget.focus(); }
    else if (e.target === actions.at(-1) && !e.shiftKey) {
      e.preventDefault();
      const marks = $$("#reader [data-mark]");
      const next = marks[marks.indexOf(highlightTarget) + 1] || $("#reader");
      closeHighlightCard(true);
      if (next?.id === "reader") next.tabIndex = -1;
      next?.focus?.();
    }
  }
  if (e.key === "Tab" && !$("#hcard").hidden && cardKind === "mark" && viewpointHighlightCard() && !$("#hcard .highlight-inline-editor")) {
    const actions = [...$("#hcard .highlight-notes").querySelectorAll(".video-linked-note > button")];
    if (e.target === highlightTarget && !e.shiftKey && actions.length) { e.preventDefault(); actions[0].focus(); }
    else if (e.target === actions[0] && e.shiftKey) { e.preventDefault(); highlightTarget.focus(); }
    else if (e.target === actions.at(-1) && !e.shiftKey) {
      e.preventDefault();
      const marks = $$("#reader [data-mark]");
      const next = marks[marks.indexOf(highlightTarget) + 1] || $("#reader");
      closeHighlightCard(true);
      if (next?.id === "reader") next.tabIndex = -1;
      next?.focus?.();
    }
  }
}, true);
for (const event of ["scroll", "resize"]) addEventListener(event, () => {
  const bar = $("#selBar");
  positionSelectionNote();
  if (!bar.hidden) {
    const selection = getSelection();
    const rect = selection?.rangeCount && !selection.isCollapsed && visibleSelectionRect(selection.getRangeAt(0));
    if (rect) positionNoteBar(bar, rect);
    else bar.hidden = true;
  }
  hideMarkBar();
}, { passive: true });
addEventListener("hashchange", () => {
  closeSelectionNote();
  $("#selBar").hidden = true;
  hideMarkBar();
});

function showIdeaCard(id) {
  const card = $(`#drawer [data-idea="${CSS.escape(id)}"]`);
  const list = $("#drawer .note-list");
  if (!card || !list) return;
  if (card.getBoundingClientRect().top < list.getBoundingClientRect().top || card.getBoundingClientRect().bottom > list.getBoundingClientRect().bottom) {
    list.scrollTop += card.getBoundingClientRect().top - list.getBoundingClientRect().top;
  }
  card.animate([{ backgroundColor: "var(--accent-wash)" }, { backgroundColor: "transparent" }], { duration: reduced ? 0 : 1100 });
}

function locateIdea(id, switchView = false) {
  const idea = D.ideas.find((entry) => entry.id === id);
  if (!idea) return false;
  const selector = `#reader [data-mark~="${CSS.escape(id)}"]`;
  let mark = $(selector);
  if (!mark && switchView && item(currentFid())?.kind === "video") {
    const version = idea.anchor?.fragments?.[0]?.source.split(":")[0] || "original";
    if (["original", "translation", "edited", "edited_zh"].includes(version)) {
      R.chinese = version === "translation" || version === "edited_zh";
      R.mode = version.startsWith("edited") ? "edited" : "original";
      updateResearchDocument(item(currentFid()), true);
      mark = $(selector);
    }
  }
  if (mark) {
    if (mark.closest("details")) mark.closest("details").open = true;
    mark.scrollIntoView({ block: "center" });
    mark.animate([{ backgroundColor: "var(--accent-wash)" }, { backgroundColor: "transparent" }], { duration: reduced ? 0 : 1100 });
    return true;
  }
  if (switchView) {
    if (idea.t != null) seek(idea.t);
    else toast("当前文稿里找不到这段引文");
  }
  return false;
}

function editIdea(id) {
  const idea = D.ideas.find((entry) => entry.id === id);
  if (!idea) return;
  hideMarkBar();
  openOverlay(`<form class="intake idea-edit">
    <h3 class="serif">编辑灵感</h3>
    ${idea.quote ? `<blockquote class="dq">“${esc(idea.quote)}”</blockquote>` : ""}
    <label>我的想法<textarea name="text" maxlength="30000" ${idea.quote ? "" : "required"} placeholder="添加你的想法">${esc(idea.text)}</textarea></label>
    <div class="idea-edit-actions"><button type="button" class="btn ghost" onclick="closeOverlay()">取消</button><button class="btn primary">保存</button></div>
  </form>`, "intake-sheet");
  const form = $(".idea-edit");
  form.elements.text.focus();
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const button = form.querySelector("button.primary");
    button.disabled = true;
    run(async () => {
      try {
        await request(`/ideas/${id}`, "PATCH", { text: form.elements.text.value });
        closeOverlay();
        await refreshPage();
        toast("已保存灵感");
      } finally { button.disabled = false; }
    });
  });
}

function deleteIdea(id) {
  if (!id) return;
  hideMarkBar();
  run(async () => {
    await request(`/ideas/${id}`, "DELETE");
    if ($(".idea-detail")) closeOverlay();
    await refreshPage();
    toast("已删除灵感", { label: "撤销", run: () => run(async () => {
      await request(`/ideas/${id}/restore`, "POST");
      await refreshPage();
      toast("已恢复灵感");
    }) });
  });
}
function saveIdea() {
  const field = $("#panelText"), id = currentFid(), text = field?.value.trim();
  if (!id || !text || noteSaving.has(id)) return;
  const entry = pending, first = !D.ideas.length;
  noteSaving.add(id);
  syncComposer();
  run(async () => {
    try {
      const { id: saved } = await request("/ideas", "POST", { content_id: id, text, quote: entry.quote,
        anchor: selectedAnchor(entry), analysis_id: entry.analysis_id, work_turn_id: entry.work_turn_id });
      const state = irisScroll.get(id);
      if (state?.draft?.trim() === text) state.draft = "";
      if (state?.anchor === entry) state.anchor = null;
      if (drawerState.id === id) {
        const input = $("#panelText");
        if (input?.value.trim() === text) input.value = "";
        if (drawerState.draft?.trim() === text) drawerState.draft = "";
        if (pending === entry) pending = { fid: id, quote: null, t: null };
        syncChatContext();
      }
      await refreshPage();
      const list = $("#drawer.on .note-list"), card = list?.querySelector('[data-idea="' + CSS.escape(saved) + '"]');
      if (!card || currentFid() !== id) return;
      if (list.scrollTop > 45) {
        toast("灵感已收好", { label: "查看", run: () => showIdeaCard(saved) });
        return;
      }
      const offset = $(".iris-input").getBoundingClientRect().top - card.getBoundingClientRect().top;
      if (!reduced) card.animate([
        { transform: `translateY(${Math.max(0, offset)}px) scale(.96)`, opacity: .25 },
        { opacity: 1, offset: .45 }, { transform: "translateY(0) scale(1)", opacity: 1 }
      ], { duration: 420, easing: "cubic-bezier(.2,.8,.25,1)" });
      card.animate([{ borderColor: "var(--accent)", offset: .4 }, { borderColor: "var(--hairline)" }], { duration: reduced ? 0 : 950 });
      if (first) toast("第一条灵感，收好了");
    } finally {
      noteSaving.delete(id);
      syncComposer();
    }
  });
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.shiftKey || e.altKey || e.isComposing || e.keyCode === 229) return;
  if (!e.target.matches(".iris-composer textarea")) return;
  e.preventDefault();
  const submit = e.target.form.querySelector('button[type="submit"]:not(:disabled)');
  if (submit && !e.repeat) e.target.form.requestSubmit(submit);
});
