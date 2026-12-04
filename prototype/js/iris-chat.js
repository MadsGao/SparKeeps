const irisSessions = new Map();
let activeIrisId = S.get("iris-chat", "");
let irisPendingSource = null;
function irisSession(id = activeIrisId) {
  if (!irisSessions.has(id)) irisSessions.set(id, { turns: [], pending: null, contexts: new Map(), draft: "", sending: false });
  return irisSessions.get(id);
}
function irisContext(chat = irisSession()) {
  const key = currentFid() || "";
  if (!chat.contexts.has(key)) chat.contexts.set(key, { id: key || null, quote: "", t: null });
  return chat.contexts.get(key);
}
function visibleChat() { return $(".drawer.on .chat-log"); }
function keepChatDraft() {
  const log = visibleChat();
  if (!log?.dataset.chat) return;
  const chat = irisSession(log.dataset.chat);
  chat.draft = $("#work-question").value;
  chat.galleries = new Map($$(".gallery", log).map(el => [el.closest("[data-turn]").dataset.turn, el.scrollLeft]));
  chat.scroll = log.scrollHeight - log.scrollTop - log.clientHeight < 30 ? null : log.scrollTop;
}
function irisFoldedFrame(drawer, launcher) {
  const bounds = drawer.getBoundingClientRect();
  const origin = Math.max(0, Math.min(bounds.height, launcher.top + launcher.height / 2 - bounds.top));
  const top = bounds.height ? 52 * origin / bounds.height : 52;
  return { opacity: 0, clipPath: `inset(${top}% 0 ${52 - top}% 18% round 20px)`,
    transform: "translateY(12px) scale(.96)", transformOrigin: "100% " + origin + "px" };
}
function cancelIrisExit(drawer) {
  const exit = drawer.irisExit;
  if (!exit) return;
  drawer.irisExit = null;
  exit.cancel();
  drawer.classList.remove("iris-closing");
  drawer.inert = false;
}
async function playIrisExit(drawer) {
  drawer.classList.add("iris-closing");
  drawer.inert = true;
  const folded = irisFoldedFrame(drawer, $("#iris-launch").getBoundingClientRect());
  const style = getComputedStyle(drawer);
  // Pick up the visible frame if Escape interrupts the entrance.
  const from = { opacity: style.opacity, transform: style.transform, transformOrigin: folded.transformOrigin,
    clipPath: style.clipPath === "none" ? "inset(0 round 18px)" : style.clipPath };
  drawer.irisEntrance?.cancel();
  const exit = drawer.animate([from, folded],
    { duration: 200, easing: "cubic-bezier(.4,0,.65,1)", fill: "forwards" });
  drawer.irisExit = exit;
  try {
    await exit.finished;
    return drawer.irisExit === exit && drawer.isConnected;
  } catch {
    return false;
  }
}
function showIris() {
  const launcher = $("#iris-launch").getBoundingClientRect();
  let drawer;
  if (currentFid()) {
    if (!D.details[currentFid()]) return;
    drawer = $("#drawer");
    openDrawer("ai");
  } else {
    drawer = $("#iris-global");
    if (drawer.classList.contains("on")) {
      if (drawer.irisExit) {
        cancelIrisExit(drawer);
        drawer.querySelector("textarea")?.focus({ preventScroll: true });
      }
      return;
    }
    drawer.hidden = false;
    drawer.classList.add("on");
    mountIris(drawer);
  }
  if (!reduced && launcher.width) {
    const folded = irisFoldedFrame(drawer, launcher);
    drawer.irisEntrance = drawer.animate([folded,
      { opacity: 1, clipPath: "inset(0 round 18px)", transform: "none", transformOrigin: folded.transformOrigin }
    ], { duration: 280, easing: "cubic-bezier(.22,.76,.24,1)" });
    drawer.querySelector(".np-body")?.animate([{ opacity: 0 }, { opacity: 1 }],
      { delay: 55, duration: 190, fill: "backwards", easing: "ease-out" });
  }
}
class IrisChatTools extends HTMLElement {
  connectedCallback() {
    const drawer = this.closest(".drawer");
    const menu = this.querySelector(".chat-menu");
    const picker = this.querySelector("#iris-picker");
    const slot = this.querySelector(".compact-engine-slot");
    const summary = menu.querySelector("summary");
    const layout = () => {
      const compact = drawer.offsetWidth < 320;
      if (this.compact === compact) return;
      this.compact = compact;
      menu.open = picker.open = false;
      picker.name = compact ? "" : "iris-tools";
      if (compact) slot.append(picker);
      else menu.before(picker);
      summary.title = compact ? "更多" : "对话与例行任务";
      summary.setAttribute("aria-label", summary.title);
      summary.innerHTML = ic(compact ? "more" : "list");
    };
    layout();
    this.sizeObserver = new ResizeObserver(layout);
    this.sizeObserver.observe(drawer);
  }
  disconnectedCallback() { this.sizeObserver.disconnect(); }
}
customElements.define("iris-chat-tools", IrisChatTools);

function irisHead() {
  return `<header class="companion-head"><iris-chat-tools class="companion-tools">
    ${currentFid() ? `<button class="ibtn" title="我的灵感" aria-label="我的灵感" onclick="openDrawer('notes')">${ic("pen")}</button>` : ""}
    <div class="tools-end"><details id="iris-picker" ontoggle="if(this.open) run(inspectModelTools)"><summary aria-label="选择 Iris 模型来源">${ic("agent")}</summary><div class="iris-options"></div></details>
    <details class="chat-menu" name="iris-tools" ontoggle="if(this.open) run(loadChatMenu)"><summary title="对话" aria-label="对话菜单">${ic("list")}</summary><div class="iris-options chat-popover"><div class="compact-engine-slot"></div><div class="chat-options"></div></div></details>
    <button class="ibtn" aria-label="关闭抽屉" onclick="closeDrawer()">${ic("x")}</button></div></iris-chat-tools>
    <button class="companion-portrait" title="助理形象" aria-label="助理形象" onclick="run(editIrisLook)">${ghostMarkup()}<strong data-iris-name>${esc(irisProfile.name)}</strong></button></header>`;
}
let irisList = "chats";
async function loadChatMenu(section = irisList) {
  irisList = section;
  const menu = $(".chat-options");
  if (!menu) return;
  const requestTag = Symbol();
  menu.requestTag = requestTag;
  const chats = section === "chats";
  menu.innerHTML = `<div class="iris-list-switch">
    <button aria-pressed="${chats}" onclick="run(() => loadChatMenu('chats'))">对话</button>
    <button aria-pressed="${!chats}" onclick="run(() => loadChatMenu('routines'))">例行任务</button></div>
    ${chats ? '<button class="iris-list-add" onclick="switchIrisChat()">＋ 新对话</button>' : ""}
    <div class="iris-list-items"></div>`;
  const entries = await request(chats ? "/iris/chats" : "/iris/routines");
  if (!menu.isConnected || menu.requestTag !== requestTag) return;
  const list = menu.querySelector(".iris-list-items");
  for (const entry of entries) {
    const b = document.createElement("button");
    if (chats) {
      b.textContent = entry.title;
      b.setAttribute("aria-current", String(entry.id === activeIrisId));
      b.onclick = () => switchIrisChat(entry.id);
    } else {
      b.className = "iris-alarm-row";
      b.innerHTML = `${ic("alarm")}<time>${esc(entry.clock)}</time><span>${esc(entry.name)}</span>`;
      b.setAttribute("aria-label", entry.clock + " " + entry.name);
      b.onclick = () => routineDetail(entry);
      b.oncontextmenu = event => {
        event.preventDefault();
        routineContext(b, entry, event.clientX, event.clientY);
      };
    }
    b.title = chats ? entry.title : entry.name;
    list.append(b);
  }
  if (!entries.length) list.innerHTML = `<p class="muted">${chats ? "暂无历史对话" : "在对话里告诉 Iris，什么时候做什么。"}</p>`;
  if (chats && currentFid()) list.insertAdjacentHTML("beforeend", '<button onclick="openDrawer(\'history\')">作品历史分析</button>');
}

const routineDays = ["一","二","三","四","五","六","日"];
function routineTime(task) {
  return (task.weekdays.length === 7 ? "每天" : "周" + task.weekdays.map(d => routineDays[d - 1]).join("、")) + " " + task.clock;
}
function routineState(task) {
  if (task.auth_gate) return "等待抖音授权";
  return ({queued:"待执行", running:"执行中", done:"已完成", failed:"未完成", waiting:"等待中"})[task.state] || "";
}
function routineDetail(task) {
  const sheet = openOverlay(`<div class="intake"><h3 class="serif">${esc(task.name)}</h3>
    <b>${esc(routineTime(task))}（北京时间）</b>
    <p>每周 ${task.weekdays.length} 次${task.enabled ? "" : " · 已暂停"}</p>
    <p>${esc(task.prompt)}</p>
    ${task.state ? `<details><summary>最近执行 · ${routineState(task)}</summary><p>${esc(task.answer || task.error || routineState(task))}</p></details>` : ""}
    ${task.auth_gate ? '<button class="btn primary" data-resume>在对话中继续授权</button>' : ""}
    <div class="ik-foot"><button class="btn" data-edit>编辑</button><button class="btn" onclick="closeOverlay()">关闭</button></div></div>`, "intake-sheet");
  const resume = sheet.querySelector("[data-resume]");
  if (resume) resume.onclick = () => { closeOverlay(); switchIrisChat("routine-" + task.id); };
  sheet.querySelector("[data-edit]").onclick = () => editIrisRoutine(task);
}

function routineContext(trigger, task, x, y) {
  document.querySelector(".iris-routine-context")?.remove();
  const menu = document.createElement("div"), del = document.createElement("button");
  menu.className = "iris-routine-context";
  menu.setAttribute("role","menu");
  del.setAttribute("role","menuitem");
  del.textContent = "删除例行任务";
  menu.append(del);
  document.body.append(menu);
  const rect = trigger.getBoundingClientRect();
  menu.style.left = Math.max(4, Math.min(x || rect.left, innerWidth-menu.offsetWidth-4)) + "px";
  menu.style.top = Math.max(4, Math.min(y || rect.bottom, innerHeight-menu.offsetHeight-4)) + "px";
  del.focus();
  del.onblur = () => queueMicrotask(() => menu.remove());
  del.onkeydown = event => { if (event.key === "Escape") { menu.remove(); trigger.focus(); } };
  del.onclick = () => run(async () => {
    await request("/iris/routines/" + encodeURIComponent(task.id), "DELETE");
    menu.remove();
    for (const chat of irisSessions.values()) {
      const turn = chat.turns.find(t => t.id === task.id);
      if (turn?.routine_proposal) turn.routine_proposal.state = "deleted";
    }
    if (visibleChat()) renderIrisChat(true);
    await loadChatMenu("routines");
    toast("已删除例行任务");
  });
}

const irisAuthCards = new Map();
function authCard(turn) {
  if (!turn.douyin_gate) return "";
  const view = irisAuthCards.get(turn.id) || {};
  const install = turn.douyin_gate === "install";
  const detail = view.error || view.note || (install ? "本机尚未安装抖音 CLI。" :
    ["revoked","expired"].includes(turn.douyin_gate) ? "抖音授权已过期，请重新扫码。" : "需要抖音授权才能读取你的点赞或收藏。");
  const action = view.qr ? "complete" : install ? "install" : "begin";
  const label = view.busy ? "请稍候…" : view.qr ? "已扫码，继续" : install ? "安装并获取二维码" : "获取二维码";
  return `<section class="iris-proposal iris-auth-card"><header>${pfIcon("抖音")}<b>抖音授权</b></header>
    <p role="status">${esc(detail)}</p>
    ${view.qr ? `<img class="iris-auth-qr" src="${esc(view.qr)}" alt="用抖音扫一扫，授权本次读取">
      <small>请用抖音扫一扫，在手机上确认。<a href="https://lf3-cdn-tos.draftstatic.com/obj/ies-hotsoon-draft/microapp/86028a46-aa98-44d8-96eb-7b6add11cbe9.html" target="_blank" rel="noopener">CLI 使用说明</a></small>` : ""}
    <div><button class="btn primary" data-auth="${action}" ${view.busy?"disabled":""}>${label}</button>
    <button class="btn" data-auth="cancel" ${view.busy?"disabled":""}>取消</button></div></section>`;
}
async function irisAuthorize(chat, turn, action) {
  const current = () => chat.turns.find(t => t.id === turn.id) || turn;
  const view = irisAuthCards.get(turn.id) || {};
  if (view.busy || !current().douyin_gate) return;
  view.busy = true;
  view.error = "";
  irisAuthCards.set(turn.id, view);
  const draw = () => { if (chat === irisSession()) renderIrisChat(true); };
  draw();
  try {
    if (action === "install") {
      await request("/douyin-cli/install", "POST");
      current().douyin_gate = "authorize";
      action = "begin";
    }
    const data = await request("/iris/routines/authorization/" + encodeURIComponent(turn.id) + "/" + action, "POST");
    if (data.turn) {
      const item = current();
      delete item.douyin_gate;
      Object.assign(item, data.turn);
      irisAuthCards.delete(turn.id);
    } else if (data.gate) {
      current().douyin_gate = data.gate;
    } else {
      if (data.qr) view.qr = data.qr;
      view.note = action === "complete" ? "还在等待手机确认。请确认后再点「已扫码，继续」。" : "请用抖音扫描下方二维码。";
    }
  } catch (error) {
    view.error = error.message;
    view.qr = null;
  } finally { view.busy = false; draw(); }
}

function douyinCommandCard(turn) {
  const cmd = turn.douyin_command;
  if (!cmd || cmd.state !== "pending") return "";
  return `<section class="iris-proposal"><header><b>抖音操作</b></header><pre style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(cmd.args.join("\n"))}</pre>
    <div><button class="btn primary" data-cli="confirm">确认执行</button><button class="btn" data-cli="dismiss">取消</button></div></section>`;
}

function proposalCard(turn) {
  const task = turn.routine_proposal;
  if (!task || turn.douyin_gate) return "";
  const state = {confirmed:"已创建", dismissed:"已取消", deleted:"已删除"}[task.state];
  return `<section class="iris-proposal"><header>${ic("alarm")}<b>例行任务</b></header>
    <strong>${esc(routineTime(task))}</strong><small>北京时间 · 每周 ${task.weekdays.length} 次</small>
    <p>${esc(task.prompt)}</p>${state ? `<footer>${state}</footer>` :
    '<div><button class="btn primary" data-decision="confirm">确认创建</button> <button class="btn" data-decision="dismiss">取消</button></div>'}</section>`;
}
async function decideProposal(button, chat, turn) {
  button.disabled = true;
  try {
    const updated = await request("/iris/routines/proposals/" + encodeURIComponent(turn.id) + "/" + button.dataset.decision, "POST");
    if (updated.gate) {
      const item = chat.turns.find(t => t.id === turn.id) || turn;
      item.douyin_gate = updated.gate;
      if (chat === irisSession()) renderIrisChat(true);
      if (updated.gate !== "install") await irisAuthorize(chat, item, "begin");
      return;
    }
    turn.routine_proposal = updated;
    const current = chat.turns.find(item => item.id === turn.id);
    if (current) current.routine_proposal = updated;
    if (chat === irisSession()) renderIrisChat(true);
    if ($(".chat-menu[open]") && irisList === "routines") await loadChatMenu("routines");
  } finally { button.disabled = false; }
}

function editIrisRoutine(task) {
  const value = task;
  const sheet = openOverlay(`<form class="intake iris-routine-form">
    <h3 class="serif">编辑例行任务</h3>
    <label>任务名称<input class="btn" name="name" required maxlength="100" value="${esc(value.name)}"></label>
    <label>让 Iris 做什么<textarea name="prompt" required maxlength="2000" rows="3" placeholder="输入执行指令">${esc(value.prompt)}</textarea></label>
    <label>执行时间（北京时间）<input class="btn" type="time" name="clock" required value="${esc(value.clock)}"></label>
    <fieldset><legend>重复日期</legend>${routineDays.map((d,i)=>`<label><input type="checkbox" name="day" value="${i+1}" ${value.weekdays.includes(i+1)?"checked":""}>周${d}</label>`).join("")}</fieldset>
    <label><input name="enabled" type="checkbox" ${value.enabled?"checked":""}> 启用任务</label>
    <small class="muted">灵感库工作台打开且后台运行时，到点执行。</small>
    ${value.state ? `<details><summary>最近执行 · ${esc(dateText(value.ran))} · ${routineState(value)}</summary><p class="routine-result">${esc(value.answer || value.error || routineState(value))}</p></details>` : ""}
    <div class="ik-foot">
    <button class="btn" type="button" onclick="closeOverlay()">取消</button><button class="btn primary">保存</button></div>
    </form>`, "intake-sheet");
  const form = sheet.querySelector("form");
  form.elements.name.focus();
  const endpoint = "/iris/routines" + "/" + encodeURIComponent(task.id);
  async function commit(method, body) {
    const buttons = [...form.querySelectorAll("button")];
    buttons.forEach(b => b.disabled = true);
    try {
      await request(endpoint, method, body);
      if (form.isConnected) closeOverlay();
      await loadChatMenu("routines");
    } finally { buttons.forEach(b => b.disabled = false); }
  }
  form.onsubmit = event => {
    event.preventDefault();
    const data = new FormData(form), weekdays = data.getAll("day").map(Number);
    if (!weekdays.length) return toast("请选择至少一个重复日期");
    run(() => commit("PUT", {name:data.get("name"), prompt:data.get("prompt"), clock:data.get("clock"), weekdays, enabled:data.has("enabled")}));
  };
}
function switchIrisChat(id = crypto.randomUUID()) {
  const drawer = $(".drawer.on");
  keepChatDraft();
  activeIrisId = id;
  S.set("iris-chat", id);
  mountIris(drawer);
}
function attachGalleryDrag(log, armHint) {
  const selector = ".iris-results.gallery";
  let suppressClick = null;
  log.addEventListener("dragstart", e => {
    if (e.target.closest(selector)) e.preventDefault();
  });
  log.addEventListener("click", e => {
    if (e.detail && suppressClick?.contains(e.target)) {
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);
  log.addEventListener("pointerdown", e => {
    suppressClick = null;
    const gallery = e.target.closest(selector);
    if (e.pointerType !== "mouse" || e.button !== 0 || !gallery || gallery.scrollWidth <= gallery.clientWidth) return;
    const startX = e.clientX, startLeft = gallery.scrollLeft;
    const listeners = new AbortController();
    const options = { signal:listeners.signal };
    let dragging = false;
    function finish(event) {
      if (event.pointerId != null && event.pointerId !== e.pointerId) return;
      if (event.type === "pointerup") updatePosition(event);
      listeners.abort();
      gallery.classList.remove("is-dragging");
      if (dragging && event.type === "pointerup") suppressClick = gallery;
      if (gallery.hasPointerCapture(e.pointerId)) gallery.releasePointerCapture(e.pointerId);
    }
    function updatePosition(move) {
      const dx = move.clientX - startX;
      if (!dragging) {
        if (Math.abs(dx) < 5 || Math.abs(dx) <= Math.abs(move.clientY - e.clientY)) return;
        dragging = true;
        gallery.classList.add("is-dragging");
        if (move.type === "pointermove") gallery.setPointerCapture(e.pointerId);
      }
      armHint();
      gallery.scrollLeft = startLeft - dx;
    }
    window.addEventListener("pointermove", move => {
      if (move.pointerId !== e.pointerId) return;
      if (!(move.buttons & 1) || !gallery.isConnected) return finish(move);
      updatePosition(move);
    }, options);
    window.addEventListener("pointerup", finish, options);
    window.addEventListener("pointercancel", finish, options);
    window.addEventListener("blur", finish, options);
    gallery.addEventListener("lostpointercapture", finish, options);
  });
}
function attachChatScrollHint(log) {
  const viewport = log.parentElement;
  const hint = viewport.querySelector(".iris-scroll-hint");
  let armed = false, timer, owner, drag;
  function fadeLater() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!drag) {
        hint.classList.remove("visible");
        armed = false;
      }
    }, 550);
  }
  // Opening a conversation also restores scroll offsets. Show feedback only for reader gestures.
  function arm() { armed = true; fadeLater(); }
  attachGalleryDrag(log, arm);
  viewport.addEventListener("wheel", arm, { passive:true });
  viewport.addEventListener("touchmove", arm, { passive:true });
  viewport.addEventListener("keydown", e => {
    if (["Tab","ArrowLeft","ArrowRight","ArrowUp","ArrowDown","PageUp","PageDown","Home","End"," "].includes(e.key)) arm();
  });
  viewport.addEventListener("scroll", e => {
    const area = e.target;
    if ((!armed && !drag) || (area !== log && !area.matches?.(".iris-results.gallery"))) return;
    if (drag && area !== owner) return;
    const horizontal = area !== log;
    const visible = horizontal ? area.clientWidth : area.clientHeight;
    const extent = horizontal ? area.scrollWidth : area.scrollHeight;
    if (extent <= visible + 1) return;
    owner = area;
    const bounds = area.getBoundingClientRect(), frame = viewport.getBoundingClientRect();
    const track = Math.max(0, visible - 8);
    const size = Math.min(track, Math.max(20, track * visible / extent));
    const scroll = horizontal ? area.scrollLeft : area.scrollTop;
    const progress = Math.max(0, Math.min(1, scroll / (extent - visible)));
    const offset = 4 + progress * (track - size);
    hint.dataset.axis = horizontal ? "x" : "y";
    hint.style.width = horizontal ? size + "px" : "10px";
    hint.style.height = horizontal ? "10px" : size + "px";
    const x = bounds.left - frame.left + (horizontal ? offset : visible - 10);
    const y = bounds.top - frame.top + (horizontal ? area.clientHeight - 10 : offset);
    hint.style.transform = `translate(${x}px, ${y}px)`;
    hint.classList.add("visible");
    fadeLater();
  }, { capture:true, passive:true });
  hint.onpointerdown = e => {
    if (e.button !== 0 || !owner) return;
    e.preventDefault();
    const horizontal = hint.dataset.axis === "x";
    const visible = horizontal ? owner.clientWidth : owner.clientHeight;
    const extent = horizontal ? owner.scrollWidth : owner.scrollHeight;
    const travel = visible - 8 - (horizontal ? hint.offsetWidth : hint.offsetHeight);
    if (travel <= 0) return;
    drag = { horizontal, start:horizontal ? e.clientX : e.clientY, offset:horizontal ? owner.scrollLeft : owner.scrollTop,
      scale:(extent - visible) / travel };
    hint.setPointerCapture(e.pointerId);
  };
  hint.onpointermove = e => {
    if (!drag) return;
    const delta = (drag.horizontal ? e.clientX : e.clientY) - drag.start;
    owner[drag.horizontal ? "scrollLeft" : "scrollTop"] = drag.offset + delta * drag.scale;
  };
  hint.onlostpointercapture = () => { drag = null; fadeLater(); };
}
function mountIris(drawer, selection = null) {
  const opening = !drawer.querySelector(".companion-portrait");
  drawer.innerHTML = irisHead() + '<div class="np-body" data-side="ai"><div class="iris-scroll-viewport"><div class="chat-log"></div><i class="iris-scroll-hint" aria-hidden="true"></i></div>' + drawerComposer(true) + '</div>';
  const log = drawer.querySelector(".chat-log");
  attachChatScrollHint(log);
  const input = drawer.querySelector("#work-question");
  const portrait = drawer.querySelector(".companion-portrait iris-ghost");
  if (opening) customElements.whenDefined("iris-ghost").then(() => {
    if (portrait.isConnected && portrait?.pose === "idle") portrait.acknowledge();
  });
  input.readOnly = true;
  log.textContent = "正在读取对话…";
  updateEnginePicker();
  run(detectIrisTools);
  async function load() {
    const chats = await request("/iris/chats");
    if (!log.isConnected || !drawer.classList.contains("on")) return;
    activeIrisId ||= chats[0]?.id || crypto.randomUUID();
    S.set("iris-chat", activeIrisId);
    const id = activeIrisId, chat = irisSession(id);
    $("#work-question").value = chat.draft;
    if (selection) Object.assign(irisContext(chat), { id: currentFid(), quote: selection.quote, t: selection.t });
    syncChatContext();
    syncComposer();
    if (chats.some(c => c.id === id)) {
      const data = await request("/iris/chats/" + encodeURIComponent(id));
      if (!log.isConnected || activeIrisId !== id) return;
      Object.assign(chat, data);
    }
    input.readOnly = false;
    log.dataset.chat = id;
    renderIrisChat(true);
    $("#work-question").focus({ preventScroll: true });
  }
  load().catch(error => {
    if (!log.isConnected) return;
    log.textContent = error.message;
    const retry = document.createElement("button");
    retry.className = "btn sm";
    retry.textContent = "重新读取对话";
    retry.onclick = () => mountIris(drawer, selection);
    log.append(retry);
  });
}
function chatWelcome() {
  const f = item(irisContext().id);
  const overview = f && currentOverview(f);
  const topic = overview?.topics?.find(q => typeof q === "string" && q.length <= 24);
  const titleQuestion = f?.title?.match(/^[^？?]{2,22}[？?]/u)?.[0];
  const count = overview?.points?.length;
  const questions = f ? [topic || titleQuestion || (count ? `这 ${count} 个观点是什么？` : "这篇作品讲了什么？"),
    "哪个观点最值得推敲？", "找找我在这篇作品里记过的灵感"] :
    ["找找最近记过的灵感", "看看我收藏的视频", "我的灵感库里有哪些作品？"];
  return `<div class="iris-reply opening">${f ? "读到这里，你想从哪儿聊起？" : "今天想从灵感库里找点什么？"}</div>
    <div class="iris-choices">${questions.map((q,i) => `<button data-q="${esc(q)}" onclick="sendWorkQuestion(this.dataset.q)"><span>${i+1}</span>${esc(q)}</button>`).join("")}</div>`;
}
async function presentIrisReply(log, turn, follow) {
  const reply = turn.querySelector(".iris-reply");
  const groups = [[reply], [...turn.querySelectorAll(".iris-results")], [...turn.querySelectorAll(".work-citation")]]
    .filter(group => group.length);
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Keep the first line readable even when later cards fill the viewport.
  function followReply() {
    if (!follow || turn !== log.lastElementChild) return;
    const firstLine = reply.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop - 12;
    log.scrollTo({top: Math.min(firstLine, log.scrollHeight - log.clientHeight), behavior: reducedMotion ? "instant" : "smooth"});
  }
  if (reducedMotion) {
    followReply();
    return;
  }
  const listeners = new AbortController();
  function stopFollowing() {
    if (follow) log.scrollTo({top: log.scrollTop, behavior: "instant"});
    follow = false;
  }
  for (const event of ["wheel", "pointerdown", "touchstart", "keydown"]) {
    log.addEventListener(event, stopFollowing, {passive: true, signal: listeners.signal});
  }
  try {
    for (const group of groups.slice(1)) group.forEach(el => { el.hidden = true; });
    for (const group of groups) {
      if (!turn.isConnected) break;
      for (const el of group) {
        el.hidden = false;
        el.classList.add("iris-reply-arrived");
      }
      followReply();
      await new Promise(resolve => setTimeout(resolve, 460));
    }
  } finally {
    listeners.abort();
  }
}

function renderIrisChat(restore = false, arrivedId = null) {
  const log = visibleChat(), chat = irisSession();
  if (!log || log.dataset.chat !== activeIrisId) return;
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 45, y = log.scrollTop;
  if (!chat.pending && !chat.turns.length) {
    log.innerHTML = chatWelcome();
  } else {
    for (const node of [...log.childNodes]) {
      if (!node.matches?.("[data-turn]")) node.remove();
    }
  }
  const existing = new Map($$("[data-turn]", log).map(node => [node.dataset.turn, node]));
  let arrival;
  let cursor = log.firstElementChild;
  chat.turns.forEach((t,i) => {
    const key = String(t.id ?? i);
    const refs = (t.citations || []).map((ref,j) => `<button class="work-citation" onclick="run(() => visitTurn(${i},${j}))"><q>${esc(ref.quote)}</q>
      <small>${ref.ref ? esc(ref.title + " · " + ref.label) : ref.source === "transcript" ? mmss(ref.start) : ref.source === "article" ? "正文第 " + (ref.index + 1) + " 段" : "作品简介"} ↗</small></button>`).join("");
    const html = `${questionBubble(t)}
      <div class="iris-reply"><p class="chat-answer">${esc(t.answer)}</p></div>${authCard(t)}${douyinCommandCard(t)}${proposalCard(t)}${resultCards(t.cards, i)}${refs}`;
    const node = existing.get(key) || document.createElement("article");
    existing.delete(key);
    if (node.rendered !== html) {
      const left = $(".gallery", node)?.scrollLeft ?? chat.galleries?.get(key) ?? 0;
      node.className = "work-chat-turn";
      node.dataset.turn = key;
      node.innerHTML = html;
      for (const button of node.querySelectorAll("[data-cli]")) {
        button.onclick = () => run(async () => {
          button.disabled = true;
          try {
            const updated = await request("/iris/routines/command/" + encodeURIComponent(t.id) + "/" + button.dataset.cli, "POST");
            Object.assign(t, updated);
            if (chat === irisSession()) renderIrisChat(true);
          } finally { button.disabled = false; }
        });
      }
      for (const button of node.querySelectorAll("[data-auth]")) {
        button.onclick = () => run(() => irisAuthorize(chat, t, button.dataset.auth));
      }
      for (const button of node.querySelectorAll("[data-decision]")) {
        button.onclick = () => run(() => decideProposal(button, chat, t));
      }
      node.rendered = html;
      if (node !== cursor) log.insertBefore(node, cursor);
      const gallery = $(".gallery", node);
      if (gallery) gallery.scrollLeft = left;
      if (key === arrivedId) arrival = node;
      if (t.douyin_gate && t.douyin_gate !== "install" && i === chat.turns.length - 1 && !irisAuthCards.has(t.id)) {
        queueMicrotask(() => { if (node.isConnected && chat === irisSession()) run(() => irisAuthorize(chat,t,"begin")); });
      }
    } else if (node !== cursor) log.insertBefore(node, cursor);
    cursor = node.nextElementSibling;
  });
  for (const node of existing.values()) node.remove();
  const p = chat.pending;
  if (p) {
    // Frakio Work: apps/web/src/personal-app/chat.tsx
    const feedback = activeWorkJob(p)
      ? '<div class="f-bub f-typing" role="status" aria-label="等待回复"><i></i><i></i><i></i></div>'
      : `<div class="iris-reply"><small role="status">${esc(p.error || "回复已结束")}</small></div>`;
    log.insertAdjacentHTML("beforeend", `<article class="work-chat-turn" data-job="${esc(p.id)}">${questionBubble(p)}${feedback}</article>`);
  }
  if (arrival) {
    log.scrollTop = y;
    void presentIrisReply(log, arrival, atEnd);
  } else log.scrollTop = restore ? chat.scroll ?? log.scrollHeight : atEnd ? log.scrollHeight : y;
  syncComposer();
}
function questionBubble(t) {
  const source = t.content_id ? `<button class="turn-source" data-content="${esc(t.content_id)}" onclick="run(() => openIrisResult(this))">${esc(t.title || item(t.content_id)?.title || "来源作品")} ↗</button>` :
    t.title ? `<small class="turn-source">${esc(t.title)} · 来源已移除</small>` : "";
  return `<p class="chat-question">${esc(t.question)}</p>${source}
    ${t.selection ? `<blockquote>${t.selection_time != null ? mmss(t.selection_time) + " · " : ""}${esc(t.selection)}</blockquote>` : ""}`;
}
function setChatPose(pose) {
  const host = $(".companion-portrait iris-ghost");
  if (host && host.getAttribute("pose") !== pose) host.setAttribute("pose", pose);
}
function retryIrisReply() {
  const p = irisSession().pending;
  if (p) sendWorkQuestion(p.question, { id:p.content_id, quote:p.selection, t:p.selection_time });
}
function sendWorkQuestion(question, context = irisContext()) {
  const id = activeIrisId, chat = irisSession(id), field = $("#work-question");
  question = (question ?? field?.value ?? "").trim();
  if (!question) return field?.focus();
  if (chat.sending || activeWorkJob(chat.pending) || visibleChat()?.dataset.chat !== id) return;
  const data = { question, use_settings:true, content_id:context.id, selection:context.quote || null, selection_time:context.t ?? null };
  const key = JSON.stringify(data);
  if (chat.attempt?.key !== key) chat.attempt = { key, id:crypto.randomUUID() };
  chat.sending = true;
  syncComposer();
  run(async () => {
    try {
      const {job_id} = await request(`/iris/chats/${id}/messages`, "POST", {...data, request_id:chat.attempt.id});
      chat.attempt = null;
      chat.pending = {...data, id:job_id, state:"queued"};
      if (chat.draft.trim() === question) chat.draft = "";
      if (field?.value.trim() === question) field.value = "";
      if (context.quote === data.selection) { context.quote = ""; context.t = null; }
      if (id === activeIrisId && visibleChat()) {
        syncChatContext();
        renderIrisChat();
      }
    } finally { chat.sending = false; syncComposer(); }
  });
}
async function stopIrisReply() {
  const id = activeIrisId, chat = irisSession(id);
  const job = chat.pending;
  if (chat.stopping || !activeWorkJob(job)) return;
  chat.stopping = true;
  syncComposer();
  try {
    await request(`/iris/chats/${id}/jobs/${job.id}/cancel`, "POST");
    const data = await request("/iris/chats/" + id);
    if (chat.pending?.id !== job.id) return;
    Object.assign(chat, data);
    if (id === activeIrisId) renderIrisChat();
  } finally {
    chat.stopping = false;
    syncComposer();
  }
}
let pollingIris = false;
async function pollIrisReply() {
  const log = visibleChat(), id = activeIrisId, chat = irisSession(id), job = chat.pending;
  if (pollingIris || !log || log.dataset.chat !== id || !activeWorkJob(job)) return;
  pollingIris = true;
  try {
    const result = await request("/jobs/" + job.id);
    if (!log.isConnected || activeIrisId !== id || chat.pending?.id !== job.id) return;
    if (!activeWorkJob(result)) {
      const data = await request("/iris/chats/" + id);
      if (chat.pending?.id !== job.id) return;
      Object.assign(chat, data);
      if (activeIrisId === id && log === visibleChat()) {
        renderIrisChat(false, result.state === "done" ? String(job.id) : null);
        const portrait = log.closest(".drawer").querySelector(".companion-portrait iris-ghost");
        if (result.state === "done" && portrait?.pose === "idle") portrait.acknowledge();
      }
      await detectIrisTools();
      return;
    }
  } catch {
    // Retry on the next visible poll.
  } finally { pollingIris = false; }
}
setInterval(pollIrisReply, 450);

async function openIrisPassage(turnIndex, index, citation) {
  const turn = irisSession().turns[turnIndex];
  const ref = (citation ? turn.citations : turn.cards)[index];
  const chatId = activeIrisId, origin = location.hash;
  const hit = await request("/iris/passages/" + encodeURIComponent(ref.ref) + "?offset=" + (ref.offset || 0));
  if (chatId !== activeIrisId || origin !== location.hash) return;
  if (!hit.content_id || !["article","transcript","description","author","title","note","adopted","highlight"].includes(hit.source)) {
    showIrisPassage(hit);
    return;
  }
  irisPendingSource = { content_id:hit.content_id, hit };
  if (currentFid() === hit.content_id) {
    if (splitBelow.matches) closeDrawer(false);
    followIrisCitation();
  } else {
    irisOrigin = { from:currentFid(), hash:location.hash, to:hit.content_id };
    location.hash = "#/research/" + encodeURIComponent(hit.content_id);
  }
}
function showIrisPassage(hit) {
  const sheet = openOverlay(`<section class="intake"><small>${esc(hit.label)}</small><h3>${esc(hit.title)}</h3>
    <p class="chat-answer">${esc(hit.excerpt)}</p><footer></footer></section>`, "intake-sheet");
  const add = (label, action) => {
    const button = document.createElement("button");
    button.className = "btn sm"; button.textContent = label; button.onclick = () => run(action);
    sheet.querySelector("footer").append(button);
  };
  const page = async offset => showIrisPassage(await request("/iris/passages/" + encodeURIComponent(hit.ref) + "?offset=" + offset));
  if (hit.offset > 0) add("上一段", () => page(Math.max(0, hit.offset - 2400)));
  const end = hit.offset + hit.excerpt.length;
  if (end < hit.length) add("下一段", () => page(end));
  if (hit.content_id) add("打开作品", () => {
    closeOverlay();
    return openIrisResult({dataset:{content:hit.content_id}});
  });
  add("关闭", closeOverlay);
}
function visitTurn(index, citation) {
  const turn = irisSession().turns[index];
  if (turn.citations[citation].ref) return openIrisPassage(index, citation, true);
  if (!turn.content_id) return toast("这件作品已移除");
  irisPendingSource = { content_id:turn.content_id, turn, ref:turn.citations[citation] };
  if (currentFid() === turn.content_id) {
    if (splitBelow.matches) closeDrawer(false);
    followIrisCitation();
  } else {
    irisOrigin = { from:currentFid(), hash:location.hash, to:turn.content_id };
    location.hash = "#/research/" + encodeURIComponent(turn.content_id);
  }
}
function followIrisCitation() {
  const {turn, ref, hit} = irisPendingSource;
  irisPendingSource = null;
  if (hit) {
    if (hit.kind === "idea") {
      run(async () => { if (await openDrawer("notes", false, "", false)) showIdeaCard(hit.id); });
    } else if (hit.source === "article") {
      jumpToWorkParagraph(hit.index);
    } else if (hit.source === "transcript") {
      R.mode = "timeline";
      R.chinese = false;
      updateResearchDocument(item(hit.content_id), true);
      $(`#transcript [data-i="${hit.index}"]`)?.scrollIntoView({block:"center"});
      if ($("#actualVideo") && hit.start != null) seek(hit.start);
    } else {
      const el = hit.source === "description" ? $(".r-description") : $(".r-head");
      if (!el) return showIrisPassage(hit);
      if (el.tagName === "DETAILS") el.open = true;
      el.scrollIntoView({block:"center"});
    }
    return;
  }
  if (item(turn.content_id)?.work_ai?.version !== turn.version) return toast("引用来自旧版原文");
  if (ref.source === "transcript") {
    if ($("#actualVideo")) seek(ref.start);
    else {
      R.mode = "timeline"; R.chinese = false;
      updateResearchDocument(item(turn.content_id), true);
      $(`#transcript [data-i="${ref.index}"]`)?.scrollIntoView({block:"center"});
    }
  }
  else if (ref.source === "article") jumpToWorkParagraph(ref.index);
  else $(".r-description")?.scrollIntoView({block:"center"});
}
