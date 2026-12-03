// 作品详情的文字选区、批注和灵感抽屉。
let pending = { quote: null, t: null, fid: null };
let selectedText = null, activeMarkId = null, markTimer;

$("#selBar .mine").insertAdjacentHTML("afterbegin", ic("pen"));
$("#selBar .ai").insertAdjacentHTML("afterbegin", ic("sparkle"));

function ideaLine(x) {
  return `<article class="iline" data-idea="${x.id}">
    ${x.text ? `<p class="serif">${esc(x.text)}</p>` : ""}
    ${x.quote ? `<button class="n-quote" onclick="locateIdea('${x.id}', true)">“${esc(x.quote)}”${x.t != null ? `<span class="num">${mmss(x.t)}</span>` : ""}</button>` : ""}
    <footer class="idea-footer"><span>${x.day} ${x.time}${x.adopted ? "，采纳自 AI 建议" : ""}</span>
      ${ideaBookmark(x)}
      <button class="btn sm ghost" onclick="editIdea('${x.id}')">编辑</button><button class="btn sm ghost mark-delete" onclick="deleteIdea('${x.id}')">删除</button></footer>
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
  bar.style.left = Math.max(8, Math.min(innerWidth - bar.offsetWidth - 8, rect.left + rect.width / 2 - bar.offsetWidth / 2)) + "px";
  bar.style.top = Math.min(innerHeight - bar.offsetHeight - 8, above < minTop ? rect.bottom + 7 : above) + "px";
}

function visibleSelectionRect(range) {
  const top = $("#topbar")?.getBoundingClientRect().bottom || 0;
  return Array.from(range.getClientRects()).find((rect) => rect.width && rect.bottom > top && rect.top < innerHeight);
}

function readSelection() {
  const bar = $("#selBar");
  const selection = getSelection(), quote = selection.toString().trim();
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
  if (rect) positionNoteBar(bar, rect);
}

document.addEventListener("mouseup", (e) => {
  if (!e.target.closest(".sel-bar")) readSelection();
});
document.addEventListener("keyup", (e) => {
  if (e.shiftKey && e.key.startsWith("Arrow")) readSelection();
});
for (const bar of $$(".sel-bar")) bar.addEventListener("mousedown", (e) => e.preventDefault());

function selAction(k) {
  const selection = selectedText;
  if (!selection || selection.fid !== currentFid()) return;
  $("#selBar").hidden = true;
  selectedText = null;
  getSelection().removeAllRanges();
  if (k === "note") {
    pending = selection;
    openDrawer("notes", true);
    return;
  }
  if (k === "ai") {
    openDrawer("ai", true, selection);
    return;
  }
  run(async () => {
    const { id } = await request("/ideas", "POST", { content_id: selection.fid, kind: "highlight", quote: selection.quote, anchor: selectedAnchor(selection) });
    await refreshPage();
    if (currentFid() === selection.fid) {
      if (await openDrawer("notes", false, "", false)) showIdeaCard(id);
    }
    toast("已保存到我的灵感");
  });
}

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
  activeMarkId = null;
}

function showMarkBar(mark, event) {
  if (!$("#selBar").hidden || getSelection()?.toString().trim()) return;
  clearTimeout(markTimer);
  const bar = $("#markBar");
  activeMarkId = mark.dataset.mark.split(" ")[0];
  bar.dataset.mark = activeMarkId;
  const rects = Array.from(mark.getClientRects());
  if (!rects.length) return;
  const hit = rects.find((r) => event.clientX >= r.left && event.clientX <= r.right && event.clientY >= r.top && event.clientY <= r.bottom);
  positionNoteBar(bar, hit || rects[0]);
}

document.addEventListener("pointerover", (e) => {
  if (e.target.closest("#markBar")) return clearTimeout(markTimer);
  const mark = e.target.closest("#reader [data-mark]");
  if (mark) showMarkBar(mark, e);
});
for (const event of ["pointerout", "focusout"]) document.addEventListener(event, (e) => {
  if (!e.target.closest("#markBar, #reader [data-mark]")) return;
  clearTimeout(markTimer);
  markTimer = setTimeout(() => {
    if (!$("#markBar").matches(":hover, :focus-within")) hideMarkBar();
  }, 260);
});
document.addEventListener("focusin", (e) => {
  const mark = e.target.closest("#reader [data-mark]");
  if (mark) showMarkBar(mark, e);
});
document.addEventListener("keydown", (e) => {
  const mark = e.target.closest("#reader [data-mark]");
  if (mark && ["Enter", " "].includes(e.key)) {
    e.preventDefault();
    e.stopImmediatePropagation();
    editIdea(mark.dataset.mark.split(" ")[0]);
  }
  if (e.key === "Escape" && (!$("#selBar").hidden || !$("#markBar").hidden)) {
    $("#selBar").hidden = true;
    hideMarkBar();
    e.stopImmediatePropagation();
  }
}, true);
for (const event of ["scroll", "resize"]) addEventListener(event, () => {
  const bar = $("#selBar");
  if (!bar.hidden) {
    const selection = getSelection();
    const rect = selection?.rangeCount && !selection.isCollapsed && visibleSelectionRect(selection.getRangeAt(0));
    if (rect) positionNoteBar(bar, rect);
    else bar.hidden = true;
  }
  hideMarkBar();
}, { passive: true });
addEventListener("hashchange", () => {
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
