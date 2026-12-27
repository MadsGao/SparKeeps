// 作品详情的文字选区、批注和灵感抽屉。
let pending = { quote: null, t: null, fid: null };
let selectedText = null, activeMarkId = null, markTimer;
let highlightTarget = null, highlightPoint, lastDeletePoint, cardOpenTimer, cardCloseTimer, cardFadeTimer, cardKind = null;
let pendingNoteWrites = 0;

$("#selBar .mine").insertAdjacentHTML("afterbegin", ic("pen"));
$("#selBar .ai").insertAdjacentHTML("afterbegin", ic("sparkle"));

// Selections saved with a thought have historically used both idea and highlight.
function workNotes(id) {
  return [...new Map(ideasOf(id).map(note => [note.id, note])).values()];
}

function syncNoteLauncher(f, mine = workNotes(f.id)) {
  const button = $("#notes-launch");
  if (!button || currentFid() !== f.id) return;
  button.querySelector("b").textContent = mine.length;
  button.setAttribute("aria-label", `查看笔记，${mine.length} 条`);
}

function filterNotes(filter) {
  drawerState.filter = filter;
  $(".note-list").scrollTop = 0;
  refreshDrawer(D.details[currentFid()]);
}

function visitNote(id, play = false) {
  const idea = ideasOf(currentFid()).find(note => note.id === id);
  if (!idea) return;
  if (splitBelow.matches) closeDrawer();
  if (play) seek(idea.t);
  else locateIdea(id, true);
}

function ideaLine(x) {
  const thought = x.text?.trim();
  const stamp = new Date(x.created * 1000);
  const date = stamp.toDateString() === new Date().toDateString() ? "今天" : x.day;
  return `<article class="iline" data-idea="${esc(x.id)}">
    ${thought ? `<p>${esc(x.text)}</p>` : ""}
    ${x.quote ? `<button class="n-quote" onclick="visitNote('${x.id}')">${esc(x.quote)}</button>` : ""}
    <footer class="idea-footer">
      ${Number.isFinite(x.t) && item(currentFid())?.kind === "video" ? `<button class="note-time num" aria-label="跳播到 ${mmss(x.t)}" onclick="visitNote('${x.id}',true)">${ic("play")}${mmss(x.t)}</button>` : ""}
      <time title="${x.day} ${x.time}">${date} ${x.time}${x.adopted ? "，采纳自 AI 建议" : ""}</time>
      ${ideaCommentButton(x, researchFrom() || "today")}
      ${ideaBookmark(x)}
      <button class="ibtn sm" title="编辑笔记" aria-label="编辑笔记" aria-haspopup="dialog" onclick="editIdea('${x.id}')">${ic("pen")}</button>
      <button class="confirm-control mark-delete" aria-label="删除笔记" aria-expanded="false" onclick="confirmAction(event,this,'删除笔记',()=>deleteIdea('${x.id}',this))">${ic("trash")}<span class="confirm-word">确认删除笔记</span></button>
    </footer>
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
  if (selectionDraft || highlightEdit) return;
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
    if (!highlightEdit) closeHighlightCard(true);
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
    await writeNote("/ideas", "POST", { content_id: selection.fid, kind: "highlight", quote: selection.quote, anchor: selectedAnchor(selection) });
    await refreshPage();
    toast("已保存到我的灵感");
  });
}

const selectionForm = $("#selection-note");
const anchoredNoteTemplate = selectionForm.cloneNode(true);
let selectionDraft = null;
let highlightEdit = null;
let viewpointMotion = [];

async function writeNote(path, method, body) {
  pendingNoteWrites++;
  try {
    return await request(path, method, body);
  } finally {
    pendingNoteWrites--;
  }
}

function hasUnsavedAnchoredNotes() {
  if (selectionDraft && !selectionForm.inert &&
      (selectionDraft.saving || selectionInput.value.trim() || selectionDraft.tags.size)) return true;
  if (!highlightEdit) return false;
  const { saving, composer, tags, originalText, originalTags } = highlightEdit;
  return saving || composer.input.value.trim() !== originalText || tags.size !== originalTags.size ||
    [...tags].some(tag => !originalTags.has(tag));
}

const selectionComposer = bindAnchoredNote(selectionForm, () => selectionDraft,
  positionSelectionNote, dismissSelectionNote, saveSelectionNote, { catalogOnSelect: true });
const { input: selectionInput, picker: tagPicker, dock: tagDock, capsule: noteCapsule,
  toggle: tagToggle, submit: noteSubmit, dismiss: noteDismiss } = selectionComposer;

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
  positionNoteTags(selectionComposer);
}

function positionNoteTags({ dock, picker }, bounds) {
  const box = dock.getBoundingClientRect();
  // The edit surface may be moving. Place its tag picker against the settled surface.
  const x = bounds ? bounds.left + bounds.width - dock.offsetWidth : box.left;
  const y = bounds ? bounds.top + (dock.closest("form").offsetHeight - dock.offsetHeight) / 2 : box.top;
  const centerY = y + dock.offsetHeight / 2;
  const rightRoom = innerWidth - x - dock.offsetWidth;
  const topRoom = y - 8, bottomRoom = innerHeight - y - dock.offsetHeight - 8;
  const side = rightRoom >= picker.offsetWidth + 18 ? "right" : topRoom > bottomRoom ? "above" : "below";
  dock.dataset.side = side;
  const choices = $(".tag-choices", picker);
  if (bounds) choices.style.maxHeight = side === "right" ? "" : `min(150px, 26vh, ${Math.max(30, Math.max(topRoom, bottomRoom) - 68)}px)`;
  const width = picker.offsetWidth, height = picker.offsetHeight;
  const halfHeight = height / 2;
  const shiftY = Math.max(8 + halfHeight - centerY, Math.min(0, innerHeight - 8 - halfHeight - centerY));
  const inset = Math.min(0, x + dock.offsetWidth - width - 8);
  picker.style.setProperty("--shift-y", shiftY + "px");
  picker.style.setProperty("--tag-inset", inset + "px");
  const near = dock.offsetWidth / 2 + 10;
  const extents = side === "right" ? [near, near + width, shiftY - halfHeight, shiftY + halfHeight] :
    side === "below" ? [near, near + height, inset - 22, inset + width - 22] :
      [near, near + height, 22 - width - inset, 22 - inset];
  for (const shape of dock.querySelectorAll(".tag-shape")) shape.setAttribute("transform", `translate(22 22) rotate(${side === "right" ? 0 : side === "below" ? 90 : -90})`);
  paintDock(dock, ...extents);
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
  selectionComposer.syncTags();
  noteSubmit.disabled = true;
  tagPicker.inert = true;
  tagToggle.setAttribute("aria-expanded", "false");
  positionSelectionNote();
  window.CSS?.highlights?.delete("note-selection");
}

function noteImeKey(event) {
  return event.isComposing || event.keyCode === 229;
}

function bindAnchoredNote(form, getDraft, place, cancel, save, { catalogOnSelect = false } = {}) {
  const input = $("textarea", form), picker = $(".anchored-note-tags", form);
  const dock = $(".tag-dock", form), toggle = $(".tag-toggle", form), query = $("input", picker);
  const capsule = $(".note-capsule", form), dismiss = $(".note-dismiss", form), submit = $(".note-submit", form);
  const choices = $(".tag-choices", picker);
  dismiss.innerHTML = ic("x");
  submit.innerHTML = ic("right");
  dismiss.onclick = cancel;

  function renderTags() {
    const draft = getDraft();
    if (!draft) return;
    const text = query.value.trim();
    const tags = [...new Set([...libraryTags(), ...draft.tags])];
    const option = (tag, label) => `<button type="button" data-tag="${esc(tag)}" aria-pressed="${draft.tags.has(tag)}">${esc(label)}<span class="tag-light" aria-hidden="true"></span></button>`;
    choices.innerHTML = tags.filter(tag => tag.toLowerCase().includes(text.toLowerCase())).map(tag => option(tag, "# " + tag)).join("") +
      (text && !tags.includes(text) ? option(text, "新建「" + text + "」") : "");
    place();
  }

  function showTags(open, focus = true) {
    picker.inert = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) {
      query.value = "";
      renderTags();
      query.focus({ preventScroll: true });
    } else {
      place();
      if (focus) input.focus({ preventScroll: true });
    }
  }

  function syncTags() {
    const count = getDraft()?.tags.size;
    if (count) toggle.dataset.count = count;
    else delete toggle.dataset.count;
    toggle.setAttribute("aria-label", count ? `选择标签，已选 ${count} 个` : "选择标签");
  }

  toggle.onclick = () => showTags(picker.inert);
  input.onfocus = () => { if (!picker.inert) showTags(false, false); };
  query.oninput = renderTags;
  picker.onclick = async event => {
    const button = event.target.closest("button[data-tag]"), draft = getDraft();
    if (!button || !draft || draft.saving) return;
    const { tags } = draft, tag = button.dataset.tag;
    const originalQuery = query.value;
    if (!tags.has(tag) && tags.size >= 32) return toast("最多选择 32 个标签");
    if (catalogOnSelect && !D.ideaTags.has(tag) && !tags.has(tag)) {
      if (button.disabled) return;
      button.disabled = true;
      try {
        const saved = await writeNote("/idea-tags", "POST", { name: tag });
        D.ideaTags.add(saved.name);
      } catch (error) {
        button.disabled = false;
        toast(error.message);
        return;
      }
      if (getDraft() !== draft || draft.saving) return;
      if (!tags.has(tag) && tags.size >= 32) {
        button.disabled = false;
        return toast("最多选择 32 个标签");
      }
    }
    if (tags.has(tag)) tags.delete(tag);
    else tags.add(tag);
    syncTags();
    if (query.value !== originalQuery || picker.inert) return;
    let choice = button;
    if (query.value || !choice.isConnected || choice.disabled) {
      query.value = "";
      renderTags();
      choice = picker.querySelector(`button[data-tag="${CSS.escape(tag)}"]`);
    }
    if (choice) {
      choice.setAttribute("aria-pressed", String(tags.has(tag)));
      choice.classList.toggle("tag-just-lit", tags.has(tag));
    }
    query.focus({ preventScroll: true });
  };

  input.oninput = () => {
    input.style.height = "auto";
    input.style.height = Math.min(100, input.scrollHeight) + "px";
    submit.disabled = !input.value.trim();
    place();
  };

  form.onkeydown = event => {
    if (noteImeKey(event) || event.key !== "Enter" || event.shiftKey) return;
    if (event.target === query) {
      event.preventDefault();
      const exact = [...choices.children].find(button => button.dataset.tag === query.value.trim());
      (exact || choices.firstElementChild)?.click();
    } else if (event.target === input) {
      event.preventDefault();
      if (!submit.disabled) form.requestSubmit();
    }
  };
  form.onsubmit = event => { event.preventDefault(); save(); };
  return { input, picker, dock, toggle, capsule, dismiss, submit, showTags, syncTags };
}

function saveSelectionNote() {
  const draft = selectionDraft, text = selectionInput.value.trim();
  if (!text || !draft || draft.saving || draft.selection.fid !== currentFid()) return;
  draft.saving = true;
  const selection = draft.selection;
  selectionComposer.showTags(false);
  selectionInput.readOnly = noteDismiss.disabled = tagToggle.disabled = noteSubmit.disabled = true;
  run(async () => {
    try {
      await writeNote("/ideas", "POST", { content_id: selection.fid, text, quote: selection.quote,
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
}

document.addEventListener("pointerdown", event => {
  if (!selectionDraft || event.target.closest("#selection-note, #hcard")) return;
  if (!tagPicker.inert) selectionComposer.showTags(false);
  if (!selectionForm.inert && !selectionInput.value && !selectionDraft.tags.size && !selectionDraft.saving) closeSelectionNote();
});
// —— 作品详情抽屉 ——
const drawerState = { id: null, side: "notes", trigger: null, draft: "", signature: "" };
const splitBelow = matchMedia("(max-width: 600px)");

function syncSplitTop() {
  $("#research")?.style.setProperty("--split-top", ($("#topbar").offsetHeight + 12) + "px");
}
addEventListener("resize", syncSplitTop, { passive: true });

function syncReaderInert() {
  const main = $(".research-main:has(#notes-launch)");
  if (main) main.inert = splitBelow.matches && !!$("#drawer.on");
}
splitBelow.addEventListener("change", syncReaderInert);

function setDrawerOpen(open) {
  const research = $("#research");
  const anchor = !splitBelow.matches && scrollY > 20 &&
    $$("#reader :is(.vslot, .r-head, .r-description, .video-description, .work-overview, .reader-author, .transcript p, .focus, .prose p, .gal)").find((node) => {
      const rect = node.getBoundingClientRect();
      return rect.height && rect.bottom > $("#topbar").offsetHeight + 24;
    });
  const top = anchor ? anchor.getBoundingClientRect().top : 0;
  const change = Symbol();
  drawerState.change = change;
  research.classList.toggle("drawer-open", open);
  syncReaderInert();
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
  if (currentFid()?.startsWith("cloud-feed-")) return;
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
  // Swap the target synchronously so even a second press during entry reverses it.
  if (drawer.classList.contains("on") && ["notes", "ai"].includes(body?.dataset.side) && side !== "history") {
    mountDrawer(side, withAnchor, chatQuote, focus);
    if (!reduced && body.animate) {
      for (const node of drawer.querySelectorAll("header, .note-list, .iris-scroll-viewport, .note-filters")) {
        node.animate([{ opacity: .35 }, { opacity: 1 }], { duration: 150, easing: "ease-out" });
      }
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
    drawerState.filter = "all";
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
  clearTimeout(drawer.clearTimer);
  drawer.inert = false;
  if (side !== "ai") {
    drawer.innerHTML = `<header class="drawer-head"><b>${side === "notes" ? '我的笔记 <small class="note-count num" aria-live="polite"></small>' : "作品历史分析"}</b>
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
  Object.assign(state, { draft: text.value, draftHeight: text.style.height, anchor: pending.fid === drawerState.id ? pending : state.anchor });
  irisScroll.set(drawerState.id, state);
}

function refreshDrawer(f) {
  const mine = workNotes(f.id);
  syncNoteLauncher(f, mine);
  if (!$("#drawer.on") || drawerState.side === "ai" || drawerState.id !== f.id) return;
  const { side, filter } = drawerState;
  const signature = JSON.stringify([side, filter, mine.length, side === "history" ? f.analyses : mine]);
  if (signature === drawerState.signature) return;
  drawerState.signature = signature;
  const body = $(".np-body"), mounted = body.dataset.side === side;
  if (!mounted) {
    body.dataset.side = side;
    if (side === "notes") {
      body.innerHTML = `<div class="note-filters" role="group" aria-label="筛选笔记">
          <button data-filter="all" onclick="filterNotes('all')">全部</button>
          <button data-filter="notes" onclick="filterNotes('notes')">笔记</button>
          <button data-filter="marks" onclick="filterNotes('marks')">高亮</button>
        </div><div class="note-list" tabindex="0" role="region" aria-label="笔记列表"></div>` + drawerComposer(false);
      $("#panelText").value = drawerState.draft || "";
    }
    syncChatContext();
  }
  if ($(".note-count")) $(".note-count").textContent = mine.length;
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
  for (const button of $$(".note-filters button")) {
    button.setAttribute("aria-pressed", String(button.dataset.filter === filter));
  }
  const visible = mine.filter(note => filter === "marks" ? note.quote || note.kind === "highlight"
    : filter === "notes" ? note.text?.trim() : true);
  const empty = filter === "marks" ? "选中原文即可高亮" : "在下方写下你的想法";
  const refocus = list.contains(document.activeElement) && list !== document.activeElement && document.activeElement;
  list.innerHTML = visible.map(ideaLine).join("") ||
    `<div class="iris-empty">${ic("pen")}<p>${empty}</p></div>`;
  if (refocus) {
    focusControl(refocus);
    if (document.activeElement === document.body) list.focus({ preventScroll: true });
  }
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
  drawer.pendingSwitch?.forEach(animation => animation.cancel());
  drawer.pendingSwitch = null;
  if (restoreFocus && !reduced && drawer.querySelector(".chat-log")) {
    if (drawer.irisExit) return;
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
  // Keep the outgoing surface painted while its track contracts.
  if (restoreFocus && !reduced && drawerState.side === "notes") {
    drawer.clearTimer = setTimeout(() => drawer.replaceChildren(), 350);
  } else drawer.replaceChildren();
  if (restoreFocus) {
    setDrawerOpen(false);
    if (splitBelow.matches) scrollTo(0, drawerState.scroll);
  } else {
    $("#research")?.classList.remove("drawer-open");
    syncReaderInert();
  }
  if (restoreFocus) {
    const trigger = drawerState.trigger;
    (trigger?.isConnected && trigger !== document.body && !trigger.closest("[inert]") ? trigger : $("#notes-launch") || $("#iris-launch"))?.focus({ preventScroll: true });
  }
}

function selectedAnchor(value) {
  return { start: value.t ?? null, paragraph: value.paragraph ?? null, image: value.image ?? null,
    layer: value.layer || "author", ...(value.fragments?.length ? { fragments: value.fragments } : {}) };
}

function renderAnnotations(f) {
  if (highlightTarget && !highlightTarget.isConnected) closeHighlightCard(true);
  const units = $$("#reader [data-annotation]");
  const bySource = new Map(units.map((node) => [node.dataset.annotation, { node, ranges: [] }]));
  for (const idea of ideasOf(f.id)) {
    if (!idea.quote) continue;
    const anchor = idea.anchor || {};
    const source = f.kind !== "video" ? "article" : anchor.layer === "ai" ? "edited" : "original";
    let fragments = anchor.fragments || [{ source: `${source}:${anchor.paragraph}`, text: idea.quote }];
    if (!anchor.fragments && anchor.paragraph == null) {
      const matches = units.filter((node) => node.dataset.annotation.startsWith(`${source}:`) &&
        (idea.t == null || Number(node.closest("[data-t]")?.dataset.t) === idea.t) && node.textContent.includes(idea.quote));
      fragments = matches.length === 1 ? [{ source: matches[0].dataset.annotation, text: idea.quote }] : [];
    }
    for (const fragment of fragments) {
      if (!fragment.text) continue;
      let unit = bySource.get(fragment.source);
      if (f.kind === "article" && fragment.source === "description" && !unit?.node.textContent.includes(fragment.text)) {
        // A former preview can now be represented by the same text in the original article.
        const matches = units.filter(node => node.dataset.annotation.startsWith("article:") && node.textContent.includes(fragment.text));
        if (matches.length === 1) unit = bySource.get(matches[0].dataset.annotation);
      }
      if (!unit) continue;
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
    const previous = highlightTarget && node.contains(highlightTarget) ? highlightTarget : null;
    const sameMarks = () => [...node.querySelectorAll("[data-mark]")].filter(m => m.dataset.mark === previous.dataset.mark);
    const occurrence = previous ? sameMarks().indexOf(previous) : -1;
    for (const old of node.querySelectorAll("span.mine-hl[data-mark]")) old.replaceWith(...old.childNodes);
    if (!ranges.length) {
      if (previous) closeHighlightCard(true);
      continue;
    }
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
    // Rebuilding a paragraph can replace the anchor of an open editor.
    if (previous) {
      const replacement = sameMarks()[occurrence] || (highlightEdit &&
        node.querySelector(`[data-mark~="${CSS.escape(highlightEdit.id)}"]`));
      if (replacement) highlightTarget = replacement;
      else closeHighlightCard(true);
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
    highlightPoint = null;
    clearViewpointMotion();
    removeHighlightEditor();
    card.hidden = true; card.classList.remove("on");
    cardKind = null; highlightTarget = null; activeMarkId = null;
    return;
  }
  card.classList.remove("on");
  cardFadeTimer = setTimeout(() => { card.hidden = true; cardKind = null; highlightTarget = null; activeMarkId = null; }, 120);
}
function delayCloseHighlightCard() {
  clearTimeout(cardCloseTimer);
  if (highlightEdit) return;
  if (activeConfirm?.button?.closest("#hcard")) return;
  cardCloseTimer = setTimeout(() => {
    if (!highlightTarget?.matches(":hover, :focus-visible") && !$("#hcard").matches(":hover, :focus-within")) closeHighlightCard();
  }, 200);
}
function highlightNotes(ids, includeEmpty = false) {
  const related = ideasOf(currentFid());
  return ids.map(id => related.find(idea => idea.id === id)).filter(idea => idea && (includeEmpty || idea.text?.trim()));
}
function viewpointHighlightCard() { return ["article", "video"].includes(D.details[currentFid()]?.kind); }
function selectionPointContains(event) {
  const selection = getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return false;
  return [...selection.getRangeAt(0).getClientRects()].some(rect => event.clientX >= rect.left && event.clientX <= rect.right && event.clientY >= rect.top && event.clientY <= rect.bottom);
}
function paintHighlightCard(quote, ids, selection = false) {
  const card = $("#hcard"), notes = highlightNotes(ids, viewpointHighlightCard() && !selection);
  const compact = viewpointHighlightCard() && notes.length === 1 && !notes[0].text.trim();
  card.classList.toggle("compact-mark", compact);
  card.classList.toggle("video-note-card", viewpointHighlightCard());
  card.setAttribute("aria-label", compact ? "高亮操作" : viewpointHighlightCard() ? "我的观点" : "文字卡片");
  card.querySelector(".highlight-quote").hidden = viewpointHighlightCard();
  if (viewpointHighlightCard()) {
    card.querySelector(".highlight-notes").innerHTML = notes.map(idea => {
      const edit = idea.text.trim() ? "编辑观点" : "添加观点";
      const remove = idea.text.trim() ? "删除高亮及观点" : "删除高亮";
      return `<div class="highlight-note video-linked-note" data-idea-id="${esc(idea.id)}">
        ${compact ? "" : `<span>${esc(idea.text.trim() || idea.quote)}</span>`}
        <button type="button" aria-label="${edit}" title="${edit}" onclick="editHighlightViewpoint(this.parentElement.dataset.ideaId)">${ic("pen")}</button>
        <button type="button" aria-label="${remove}" title="${remove}" onclick="deleteHighlight(this.parentElement.dataset.ideaId, event)">${ic("trash")}</button></div>`;
    }).join("");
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
function highlightLine() {
  const lines = [...highlightTarget.getClientRects()];
  const { x, y } = highlightPoint || {};
  const line = lines.find(r => r.top <= y && r.bottom >= y && r.left <= x && r.right >= x)
    || lines.find(r => r.bottom > 0 && r.top < innerHeight) || highlightTarget.getBoundingClientRect();
  return { top: line.top, bottom: line.bottom, left: Math.min(line.right, Math.max(line.left, x ?? line.left)) };
}
function positionHighlightCard(rect, selection = false) {
  const card = $("#hcard"), paper = (highlightTarget?.closest(".manuscript, .video-paper, .transcript") || $("#reader")).getBoundingClientRect();
  card.hidden = false;
  const compact = card.classList.contains("compact-mark");
  card.style.width = compact ? "max-content" : `${Math.min(320, Math.max(120, paper.width - 16))}px`;
  const width = card.offsetWidth, height = card.offsetHeight;
  const left = Math.max(paper.left + 8, Math.min(rect.left - (compact ? width / 2 : 0), paper.right - width - 8));
  const bar = $("#selBar").getBoundingClientRect();
  const viewpoint = viewpointHighlightCard();
  const minimum = compact ? height : Math.max(height, 80);
  const ceiling = Math.max(8, ($("#topbar")?.getBoundingClientRect().bottom || 0) + 4);
  const bottomRoom = innerHeight - rect.bottom - 16;
  const below = compact ? rect.top - height - 8 < ceiling : viewpoint ? bottomRoom >= minimum || rect.top < minimum + 16 :
    (selection ? (!$("#selBar").hidden && bar.top < rect.top) : rect.top - height - 8 < paper.top);
  card.dataset.side = below ? "below" : "above";
  card.style.left = `${Math.max(8, Math.min(innerWidth - width - 8, left))}px`;
  const top = below ? rect.bottom + 8 : rect.top - height - 8;
  const y = viewpoint ? Math.max(8, Math.min(top, innerHeight - minimum - 8)) :
    below ? rect.bottom + 8 : rect.top - height - 8;
  card.style.top = `${y}px`;
}
function openHighlightCard(mark, selection = false) {
  if (!mark?.isConnected) return;
  const card = $("#hcard");
  const ids = selection ? [...new Set($$("#reader [data-mark]").filter(node => {
    const range = getSelection()?.rangeCount && getSelection().getRangeAt(0);
    return range && range.intersectsNode(node);
  }).flatMap(node => node.dataset.mark.split(" ")))] : mark.dataset.mark.split(" ");
  if (viewpointHighlightCard() && !highlightNotes(ids, !selection).length) return;
  cardKind = selection ? "selection" : "mark";
  highlightTarget = mark;
  activeMarkId = ids[0] || null;
  paintHighlightCard(selection ? selectedText?.quote || "" : mark.textContent, ids, selection);
  const rect = selection ? visibleSelectionRect(getSelection().getRangeAt(0)) :
    viewpointHighlightCard() ? highlightLine() : mark.getBoundingClientRect();
  if (!rect) return;
  positionHighlightCard(rect, selection);
  void card.offsetHeight;
  card.classList.add("on");
}
function editHighlightViewpoint(id) {
  const card = $("#hcard");
  const row = card.querySelector(`[data-idea-id="${CSS.escape(id)}"]`);
  const idea = ideasOf(currentFid()).find(entry => entry.id === id);
  if (!row || !idea || highlightEdit || !highlightTarget?.isConnected) return;
  clearTimeout(cardOpenTimer); clearTimeout(cardCloseTimer); clearTimeout(cardFadeTimer);

  const before = viewpointFrame(card);
  clearViewpointMotion();
  removeHighlightEditor();
  const editor = document.createElement("div");
  editor.className = "highlight-inline-editor";
  const form = anchoredNoteTemplate.cloneNode(true);
  form.removeAttribute("id");
  form.hidden = form.inert = false;
  form.setAttribute("aria-label", "编辑观点");
  $("textarea", form).setAttribute("aria-label", "编辑观点");
  $(".note-dismiss", form).setAttribute("aria-label", "取消编辑");
  $(".note-dismiss", form).title = "取消编辑";
  $(".anchored-note-tags", form).id = "edit-note-tags";
  $(".tag-toggle", form).setAttribute("aria-controls", "edit-note-tags");
  $("clipPath", form).id = "edit-tag-outline-clip";
  const error = document.createElement("div");
  error.className = "highlight-edit-error";
  error.setAttribute("role", "alert");
  error.hidden = true;
  error.innerHTML = '保存失败，草稿已保留。<button type="button">重试</button>';
  $("button", error).onclick = () => form.requestSubmit();
  editor.append(form, error);
  card.append(editor);

  const draft = { id, fid: idea.from, tags: new Set(idea.tags), editor, error, saving: false,
    originalText: idea.text.trim(), originalTags: new Set(idea.tags) };
  const composer = bindAnchoredNote(form, () => highlightEdit === draft ? draft : null,
    () => positionHighlightEditor(), cancelHighlightViewpoint, saveHighlightViewpoint);
  highlightEdit = draft;
  draft.composer = composer;
  composer.input.value = idea.text;
  composer.showTags(false, false);
  composer.syncTags();
  card.style.setProperty("--note-read-width", `${$(".highlight-notes", card).offsetWidth}px`);
  card.classList.add("editing");
  $(".highlight-notes", card).inert = true;
  positionHighlightEditor();
  composer.input.oninput();
  animateViewpoint(card, before, true);
  composer.input.focus({ preventScroll: true });
  composer.input.setSelectionRange(idea.text.length, idea.text.length);
}

function removeHighlightEditor() {
  const card = $("#hcard");
  card.classList.remove("editing");
  const notes = $(".highlight-notes", card);
  notes.inert = false;
  notes.style.opacity = "";
  $(".highlight-inline-editor", card)?.remove();
  highlightEdit = null;
}

function positionHighlightEditor(event) {
  if (!highlightEdit || !$("#hcard").classList.contains("editing")) return;
  const card = $("#hcard");
  if (!highlightTarget?.isConnected) return closeHighlightCard(true);
  if (event) clearViewpointMotion();
  const anchor = highlightLine();
  const width = Math.min(460, innerWidth - 16);
  card.style.width = `${width}px`;
  const height = highlightEdit.editor.offsetHeight;
  const left = Math.max(8, Math.min(innerWidth - width - 8, anchor.left - (card.classList.contains("compact-mark") ? 36 : 0)));
  const minTop = Math.min(($("#topbar")?.getBoundingClientRect().bottom || 0) + 4, innerHeight - height - 8);
  const preferred = card.dataset.side === "above" ? anchor.top - height - 8 : anchor.bottom + 8;
  const top = Math.max(8, minTop, Math.min(innerHeight - height - 8, preferred));
  card.style.left = `${left}px`;
  card.style.top = `${top}px`;
  positionNoteTags(highlightEdit.composer, { left, width, top });
}

function viewpointFrame(card) {
  const { left, top, width, height } = card.getBoundingClientRect();
  const { backgroundColor, borderColor, boxShadow, backdropFilter } = getComputedStyle(card);
  const editor = $(".highlight-inline-editor", card);
  return { box: { left: `${left}px`, top: `${top}px`, width: `${width}px`, height: `${height}px` },
    skin: { backgroundColor, borderColor, boxShadow, backdropFilter: backdropFilter === "none" ? "blur(0px) saturate(1)" : backdropFilter },
    notes: getComputedStyle($(".highlight-notes", card)).opacity,
    editor: editor ? getComputedStyle(editor).opacity : 0 };
}

function clearViewpointMotion() {
  for (const animation of viewpointMotion) animation.cancel();
  viewpointMotion = [];
}

function animateViewpoint(card, before, editing) {
  clearViewpointMotion();
  const notes = $(".highlight-notes", card), editor = $(".highlight-inline-editor", card);
  notes.style.opacity = editing ? "0" : "";
  editor.style.opacity = editing ? "" : "0";
  if (reduced) { if (!editing) editor.remove(); return; }
  const after = viewpointFrame(card);
  const timing = { duration: 220, easing: "cubic-bezier(.2,.78,.25,1)" };
  // Animate the real box dimensions and fade the two layers without scaling text.
  const surface = card.animate([before.box, after.box], timing);
  // Keep the card painted until the composer can cover the document beneath it.
  const skin = card.animate([before.skin, { ...(editing ? before.skin : after.skin), offset: editing ? .52 : .42 },
    after.skin], timing.duration);
  const leave = { duration: 78, easing: "ease-out" };
  const arrive = { duration: 144, delay: 56, easing: "ease-out", fill: "backwards" };
  viewpointMotion = [surface, skin,
    notes.animate([{ opacity: before.notes }, { opacity: after.notes }], editing ? leave : arrive),
    editor.animate([{ opacity: before.editor }, { opacity: after.editor }], editing ? arrive : leave)];
  surface.finished.then(() => { if (!editing) editor.remove(); }, () => {});
}

function cancelHighlightViewpoint() {
  const draft = highlightEdit;
  if (!draft || draft.saving) return;
  const card = $("#hcard"), before = viewpointFrame(card);
  clearViewpointMotion();
  draft.composer.showTags(false, false);
  draft.editor.inert = true;
  card.classList.remove("editing");
  highlightEdit = null;
  const notes = $(".highlight-notes", card);
  notes.inert = false;
  if (highlightTarget?.isConnected) {
    positionHighlightCard(highlightLine(), cardKind === "selection");
    animateViewpoint(card, before, false);
    notes.querySelector(`[data-idea-id="${CSS.escape(draft.id)}"] > button`)?.focus({ preventScroll: true });
  } else closeHighlightCard(true);
}

async function saveHighlightViewpoint() {
  const draft = highlightEdit;
  if (!draft || draft.saving || draft.fid !== currentFid()) return;
  const { input, dismiss, toggle, submit } = draft.composer;
  const text = input.value.trim(), tags = [...draft.tags];
  if (!text || submit.disabled) return;
  draft.saving = true;
  draft.error.hidden = true;
  draft.composer.showTags(false, false);
  input.readOnly = dismiss.disabled = toggle.disabled = submit.disabled = true;
  try {
    await writeNote(`/ideas/${draft.id}`, "PATCH", { text, tags });
  } catch {
    if (highlightEdit === draft) {
      draft.saving = false;
      input.readOnly = dismiss.disabled = toggle.disabled = submit.disabled = false;
      draft.error.hidden = false;
      positionHighlightEditor();
      input.focus({ preventScroll: true });
    }
    return;
  }
  for (const tag of tags) D.ideaTags.add(tag);
  ideaRevision++;
  const idea = D.ideas.find(entry => entry.id === draft.id);
  if (idea) Object.assign(idea, { text, tags });
  if (highlightEdit === draft) {
    const ids = $$("#hcard [data-idea-id]").map(row => row.dataset.ideaId);
    paintHighlightCard("", ids, cardKind === "selection");
    draft.saving = false;
    cancelHighlightViewpoint();
  }
  syncHighlightView(draft.fid);
  toast("观点已保存");
}
function queueHighlightCard(mark, selection = false, immediate = false, point = null) {
  if (highlightEdit) return;
  clearTimeout(cardOpenTimer); clearTimeout(cardCloseTimer); clearTimeout(cardFadeTimer);
  if (cardKind && (highlightTarget !== mark || cardKind !== (selection ? "selection" : "mark"))) closeHighlightCard(true);
  highlightPoint = point && { x: point.clientX, y: point.clientY };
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
function syncHighlightView(fid) {
  if (route.name === "ideas") return refreshLibraryResults();
  if (route.name === "favorites" && route.arg === "ideas") return render(false);
  const f = D.details[fid];
  if (!f || currentFid() !== fid || !$("#reader")) return;
  renderAnnotations(f);
  refreshDrawer(f);
}

// Keep each undo independent of other toasts, even when requests finish out of order.
function offerHighlightUndo(idea) {
  const notice = document.createElement("div");
  notice.className = "toast glass";
  notice.textContent = idea.text.trim() ? "已删除高亮及观点" : "已删除高亮";
  const undo = document.createElement("button");
  undo.className = "btn sm";
  undo.textContent = "撤销";
  undo.setAttribute("aria-label", "撤销删除：" + idea.quote.slice(0, 36));
  const excerpt = document.createElement("span");
  excerpt.textContent = idea.quote;
  notice.append(excerpt, undo);
  $("#highlight-undo").prepend(notice);
  notice.classList.add("on");
  let timer;
  const expire = () => {
    clearTimeout(timer);
    timer = setTimeout(() => notice.remove(), 8000);
  };
  notice.onmouseenter = undo.onfocus = () => clearTimeout(timer);
  notice.onmouseleave = undo.onblur = () => {
    if (!undo.disabled && !notice.matches(":hover, :focus-within")) expire();
  };
  expire();
  undo.onclick = async () => {
    if (undo.disabled) return;
    undo.disabled = true;
    clearTimeout(timer);
    try {
      await request(`/ideas/${idea.id}/restore`, "POST", undefined, { keepalive: true });
      notice.remove();
      restoreHighlightView(idea);
      toast("已恢复高亮");
    } catch {
      notice.firstChild.textContent = "撤销失败";
      undo.textContent = "重试";
      undo.disabled = false;
      expire();
    }
  };
}

function restoreHighlightView(idea) {
  ideaRevision++;
  if (!D.ideas.some(entry => entry.id === idea.id)) {
    D.ideas.push(idea);
    D.ideas.sort((a, b) => b.created - a.created);
  }
  syncHighlightView(idea.from);
}

async function deleteHighlight(id, event) {
  const idea = ideasOf(currentFid()).find(entry => entry.id === id);
  if (!idea || highlightEdit || !highlightTarget?.isConnected || deletingHighlights.has(id)) return;
  const keyboard = event.detail === 0;
  // Removing the card may expose another mark under the stationary pointer.
  if (!keyboard) lastDeletePoint = { x: event.clientX, y: event.clientY };
  const unit = highlightTarget.closest("[data-annotation]");
  if (cardKind === "selection") {
    selectedText = null;
    $("#selBar").hidden = true;
    getSelection()?.removeAllRanges();
  }
  hideMarkBar();
  deletingHighlights.add(id);
  D.ideas = D.ideas.filter(entry => entry.id !== id);
  syncHighlightView(idea.from);
  if (keyboard && unit) {
    unit.tabIndex = -1;
    unit.focus({ preventScroll: true });
  }
  try {
    await request(`/ideas/${id}`, "DELETE", undefined, { keepalive: true });
  } catch {
    deletingHighlights.delete(id);
    restoreHighlightView(idea);
    toast("删除失败，已恢复高亮");
    return;
  }
  deletingHighlights.delete(id);
  ideaRevision++;
  offerHighlightUndo(idea);
}

function confirmHighlightDelete(event, button) {
  const id = activeMarkId;
  confirmAction(event, button, "删除", async () => {
    try { await deleteHighlight(id, event); }
    finally { button.disabled = false; }
  });
}
document.addEventListener("pointerdown", e => {
  lastDeletePoint = null;
  if (!highlightEdit && highlightTarget && e.target.closest("#reader")) closeHighlightCard(true);
});
document.addEventListener("pointerover", e => {
  if (e.target.closest("#hcard")) { clearTimeout(cardCloseTimer); return; }
  const mark = e.target.closest("#reader [data-mark]");
  if (e.buttons || lastDeletePoint) return;
  if (mark && !getSelection()?.toString().trim()) queueHighlightCard(mark, false, false, e);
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
  if (e.buttons || highlightEdit) return;
  if (lastDeletePoint) {
    if (lastDeletePoint.x === e.clientX && lastDeletePoint.y === e.clientY) return;
    lastDeletePoint = null;
    const mark = e.target.closest("#reader [data-mark]");
    if (mark && !getSelection()?.toString().trim()) queueHighlightCard(mark, false, false, e);
  }
  if (highlightTarget?.contains(e.target) && !selectedText && viewpointHighlightCard() && !$("#hcard").matches(":focus-within")) {
    const old = highlightLine();
    const previous = highlightPoint;
    highlightPoint = { x: e.clientX, y: e.clientY };
    const line = highlightLine();
    if (cardKind === "mark") {
      const moved = $("#hcard").classList.contains("compact-mark") && Math.abs(old.left - line.left) > 36;
      if (old.top !== line.top || moved) positionHighlightCard(line);
      else highlightPoint = previous;
    }
  }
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
  if (getSelection()?.toString().trim() || highlightEdit) return;
  hideMarkBar();
  if (viewpointHighlightCard()) queueHighlightCard(mark, false, true, e);
}, true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && highlightEdit) {
    e.stopImmediatePropagation();
    if (noteImeKey(e)) return;
    e.preventDefault();
    const composer = highlightEdit.composer;
    if (!composer.picker.inert) composer.showTags(false);
    else cancelHighlightViewpoint();
    return;
  }
  const mark = e.target.closest("#reader [data-mark]");
  if (mark && ["Enter", " "].includes(e.key)) {
    hideMarkBar();
    if (viewpointHighlightCard()) {
      e.preventDefault();
      e.stopImmediatePropagation();
      openHighlightCard(mark);
      $("#hcard .video-linked-note > button")?.focus({ preventScroll: true });
      return;
    }
  }
  if (e.key === "Escape" && selectionDraft) {
    e.stopImmediatePropagation();
    if (noteImeKey(e)) return;
    e.preventDefault();
    if (!tagPicker.inert) selectionComposer.showTags(false);
    else if (!selectionDraft.saving) dismissSelectionNote();
    return;
  }
  if (e.key === "Escape" && (!$("#selBar").hidden || !$("#markBar").hidden)) {
    $("#selBar").hidden = true;
    getSelection()?.removeAllRanges(); selectedText = null;
    hideMarkBar();
    e.stopImmediatePropagation();
  }
  if (e.key === "Escape" && !$("#hcard").hidden) {
    if ($("#hcard").contains(e.target)) highlightTarget?.focus({ preventScroll: true });
    closeHighlightCard(true);
    e.stopImmediatePropagation();
  }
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
  if (e.key === "Tab" && !$("#hcard").hidden && cardKind === "mark" && viewpointHighlightCard() && !highlightEdit) {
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
for (const event of ["scroll", "resize"]) addEventListener(event, (event) => {
  const bar = $("#selBar");
  positionSelectionNote();
  if (!bar.hidden) {
    const selection = getSelection();
    const rect = selection?.rangeCount && !selection.isCollapsed && visibleSelectionRect(selection.getRangeAt(0));
    if (rect) positionNoteBar(bar, rect);
    else bar.hidden = true;
  }
  if (highlightEdit) positionHighlightEditor(event);
  else hideMarkBar();
}, { passive: true });
addEventListener("scroll", event => {
  if (!(event.target instanceof Element) || !event.target.closest("#reader")) return;
  if (highlightEdit) positionHighlightEditor(event);
  else if (highlightTarget) closeHighlightCard(true);
}, { passive: true, capture: true });
addEventListener("hashchange", event => {
  // Drawers and the library already keep their drafts across routes. The
  // anchored editors would lose their source selection when the route renders.
  if (hasUnsavedAnchoredNotes()) {
    event.stopImmediatePropagation();
    history.replaceState(history.state, "", event.oldURL);
    toast("请先保存或取消正在编辑的笔记，再切换页面。");
    return;
  }
  closeSelectionNote();
  $("#selBar").hidden = true;
  hideMarkBar();
});

function showIdeaCard(id) {
  if ($(".note-filters") && drawerState.filter !== "all") filterNotes("all");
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
    const version = idea.anchor?.fragments?.[0]?.source?.split(":")[0] || "original";
    if (["original", "translation", "edited", "edited_zh"].includes(version)) {
      if (version === "translation" || version === "edited_zh") R.chinese = true;
      R.mode = version.startsWith("edited") ? "edited" : "original";
      updateResearchDocument(item(currentFid()), true);
      mark = $(selector);
    }
  }
  if (mark) {
    if (mark.closest("details")) mark.closest("details").open = true;
    revealVideoDescription(mark);
    mark.scrollIntoView({ block: "center" });
    mark.animate([{ backgroundColor: "color-mix(in srgb, var(--accent) 55%, transparent)" },
      { backgroundColor: "var(--accent-wash)" }], { duration: reduced ? 0 : 1100 });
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
    ${idea.quote ? `<blockquote class="dq">${esc(idea.quote)}</blockquote>` : ""}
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
        await writeNote(`/ideas/${id}`, "PATCH", { text: form.elements.text.value });
        closeOverlay();
        await refreshPage();
        toast("已保存灵感");
      } finally { button.disabled = false; }
    });
  });
}

function deleteIdea(id, button) {
  if (!id) return;
  hideMarkBar();
  return run(async () => {
    try { await request(`/ideas/${id}`, "DELETE"); }
    finally { if (button) button.disabled = false; }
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
  if (!id || id !== drawerState.id || !text || noteSaving.has(id)) return;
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
      if (currentFid() !== id) return;
      if (!card) {
        if (list) toast("已保存笔记", { label: "查看", run: () => showIdeaCard(saved) });
        return;
      }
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
