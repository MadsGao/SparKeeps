// 设置页和 Iris 快切读取同一份按用途保存的配置。
const irisTools = { engines: [], models: new Map(), pending: null, routes: {}, defaultModel: "" };
const routeLabels = { iris: "Iris 对话", summary: "写简介", polish: "整理文稿与翻译", analysis: "摘要与观点" };
const irisScroll = new Map();
const noteSaving = new Set();
let irisOrigin = null;

function applyModelRoutes(state) {
  irisTools.routes = state.routes;
  irisTools.defaultModel = state.default_model;
}

async function loadModelRoutes() {
  let state = await request("/settings/model-routes");
  const old = S.get("iris-engine", "");
  if (!state.iris_saved && ["codex", "claude", "grok"].includes(old)) {
    state = await request("/settings/model-routes/iris", "PUT", {
      source: old, model: S.get("iris-model-" + old, ""), migrate: true
    });
  }
  applyModelRoutes(state);
}

async function detectIrisTools() {
  if (irisTools.pending) return irisTools.pending;
  irisTools.pending = (async () => {
    await Promise.all([loadModelRoutes(), request("/iris/engines").then(rows => { irisTools.engines = rows; })]);
    updateEnginePicker();
    paintAdvancedModels();
  })().finally(() => { irisTools.pending = null; });
  return irisTools.pending;
}

function sourceOptions(purpose) {
  const current = irisTools.routes[purpose]?.source || "default";
  const options = [["default", "跟随默认" + (irisTools.defaultModel ? " · " + irisTools.defaultModel : " · 待配置")], ["api", "指定 API 模型"]];
  for (const e of irisTools.engines) {
    if (e.found || e.id === current) options.push([e.id, e.name + (!e.found ? " · 未找到" : e.ready ? " · 已成功调用" : " · 已找到")]);
  }
  return options.map(([id, label]) => '<option value="' + id + '"' + (current === id ? " selected" : "") + '>' + esc(label) + '</option>').join("");
}

function routeControls(purpose) {
  const choice = irisTools.routes[purpose] || {source:"default"};
  const label = routeLabels[purpose];
  let cells = '<select class="btn" aria-label="' + label + '模型来源" onchange="run(() => changeModelSource(this))">' + sourceOptions(purpose) + '</select>';
  if (choice.source === "api") {
    cells += '<input class="btn route-model" aria-label="' + label + '指定模型" list="llm-models" placeholder="API 模型名" value="' + esc(choice.model || "") + '"><button class="btn" onclick="run(() => saveNamedModel(this))">保存模型</button>';
  } else if (choice.source !== "default") {
    const models = irisTools.models.get(choice.source) || [];
    const names = new Set([choice.model, ...models].filter(Boolean));
    cells += '<select class="btn" aria-label="' + label + '本机模型" onchange="run(() => saveNamedModel(this))"><option value="">跟随 CLI 默认</option>' +
      [...names].map(m => '<option value="' + esc(m) + '"' + (m === choice.model ? " selected" : "") + '>' + esc(m) + '</option>').join("") + '</select>';
  }
  return '<div class="route-controls" data-purpose="' + purpose + '">' + cells + '</div>';
}

async function storeModelRoute(purpose, source, model) {
  applyModelRoutes(await request("/settings/model-routes/" + purpose, "PUT", {source, model}));
  updateEnginePicker();
  paintAdvancedModels();
}

async function changeModelSource(select) {
  const purpose = select.closest("[data-purpose]").dataset.purpose;
  const source = select.value;
  if (source === "api" && !irisTools.defaultModel) {
    toast("请先配置默认 API 连接，再指定模型。");
    select.value = irisTools.routes[purpose]?.source || "default";
    return;
  }
  select.disabled = true;
  try {
    await storeModelRoute(purpose, source, source === "api" ? irisTools.defaultModel : "");
    await loadRouteModels(source);
  } finally {
    select.disabled = false;
    select.value = irisTools.routes[purpose]?.source || "default";
  }
}

async function saveNamedModel(control) {
  const box = control.closest("[data-purpose]");
  const source = box.querySelector("select").value;
  const model = control.matches("button") ? box.querySelector("input").value.trim() : control.value;
  if (source === "api" && !model) return toast("请输入 API 模型名。");
  await storeModelRoute(box.dataset.purpose, source, model);
}

async function loadRouteModels(source) {
  if (!irisTools.engines.some(e => e.id === source && e.found) || irisTools.models.has(source)) return;
  const data = await request("/iris/engines/" + source + "/models");
  irisTools.models.set(source, data.models);
  updateEnginePicker();
  paintAdvancedModels();
}

async function inspectModelTools() {
  await detectIrisTools();
  await Promise.all([...new Set(Object.values(irisTools.routes).map(choice => choice.source))].map(loadRouteModels));
}

function updateEnginePicker() {
  const box = $("#iris-picker");
  if (!box) return;
  const route = irisTools.routes.iris || {source:"default"};
  const engine = irisTools.engines.find(e => e.id === route.source);
  const summary = box.querySelector("summary");
  const current = engine?.name || route.model || irisTools.defaultModel || "跟随默认";
  summary.title = "切换 Iris 模型 · " + current;
  summary.setAttribute("aria-label", summary.title);
  summary.innerHTML = engine ? '<img alt="" src="assets/cli-' + esc(engine.id) + '.svg">' : '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 7h5m5 0h8M3 17h10m5 0h3"/><circle cx="10.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/></svg>';
  box.querySelector(".iris-options").innerHTML = '<strong>模型来源</strong>' + routeControls("iris") +
    '<footer><small>从下一条提问起生效</small><a href="#/settings?section=models" onclick="closeDrawer(false)">管理模型</a></footer>';
  syncComposer();
}

function paintAdvancedModels() {
  const box = $("#advanced-model-rows");
  if (!box) return;
  box.innerHTML = Object.keys(routeLabels).map(k => row(routeLabels[k], "", routeControls(k))).join("");
  const tools = irisTools.engines.filter(e => e.found);
  $("#model-detection").textContent = tools.length ? "本机已找到 " + tools.map(e=>e.name).join("、") : "未检测到本机 CLI，仍可使用已配置的 API。";
}
function drawerComposer(ai) {
  const label = ai ? "发给 " + irisProfile.name : "保存灵感";
  const switchLabel = ai ? "我的笔记" : esc("问 " + irisProfile.name);
  const tools = currentFid() ? `<div class="composer-tools">
    <div class="iris-context" hidden></div>
    <button type="button" class="composer-switch ${ai ? "note-return" : "note-assistant"}"
      onclick="openDrawer('${ai ? "notes" : "ai"}')" aria-label="${switchLabel}" title="${switchLabel}">
      ${ai ? ic("notebook") : ghostMarkup(44)}
    </button></div>` : '<div class="iris-context" hidden></div>';
  return tools + '<form class="iris-composer" onsubmit="event.preventDefault(); ' + (ai ? "submitIrisDraft()" : "saveIdea()") + '">' +
    '<div class="iris-input"><textarea rows="1" id="' + (ai ? "work-question" : "panelText") +
    '" maxlength="' + (ai ? 2000 : 30000) + '" placeholder="' + (ai ? "跟 " + esc(irisProfile.name) + " 说点什么…" : "记下此刻的想法…") + '" aria-label="' + esc(label) +
    '" oninput="syncComposer()"></textarea><button type="submit" id="' + (ai ? "iris-send" : "panelSave") + '" disabled aria-label="' + esc(label) +
    '" title="' + esc(label) + '（Enter 提交，Shift + Enter 换行）">' + ic("right") + '</button></div></form>';
}
function submitIrisDraft() {
  const chat = irisSession();
  if (chat.sending || chat.stopping || activeWorkJob(chat.pending)) return;
  if (!$("#work-question")?.value.trim() && chat.pending?.state === "failed" && chat.pending.error_code !== "CANCELLED") {
    retryIrisReply();
  } else {
    sendWorkQuestion();
  }
}
function syncComposer() {
  const input = $(".drawer.on .iris-input textarea");
  if (!input) return;
  const ai = input.id === "work-question";
  // Measure each draft independently. Reserve the taller field on both sides so
  // a short reply opposite a long note never moves the switch under the pointer.
  input.style.removeProperty("min-height");
  input.style.height = "auto";
  input.style.height = Math.min(94, input.scrollHeight) + "px";
  const work = currentFid();
  if (work) {
    const other = ai ? irisScroll.get(work) : irisSessions.get(activeIrisId)?.contexts.get(work);
    if (other?.draft && other.draftHeight) input.style.minHeight = other.draftHeight;
  }
  const button = input.form.querySelector(".iris-input button");
  if (!ai) {
    button.disabled = !input.value.trim() || noteSaving.has(currentFid());
    return;
  }
  const chat = irisSession();
  const busy = chat.sending || chat.stopping || activeWorkJob(chat.pending);
  const retry = !input.value.trim() && chat.pending?.state === "failed" && chat.pending.error_code !== "CANCELLED";
  const label = busy ? "停止回复" : retry ? "重新提问" : "发给 " + irisProfile.name;
  button.type = busy ? "button" : "submit";
  button.onclick = busy ? () => run(stopIrisReply) : null;
  button.title = busy ? label : label + "（Enter 提交，Shift + Enter 换行）";
  button.setAttribute("aria-label", label);
  const mode = busy ? "stop" : "send";
  if (button.dataset.mode !== mode) {
    button.dataset.mode = mode;
    button.innerHTML = busy ? '<span class="iris-stop-icon" aria-hidden="true"></span>' : ic("right");
  }
  button.disabled = visibleChat()?.dataset.chat !== activeIrisId || (busy ?
    chat.sending || chat.stopping : !input.value.trim() && !retry);
  setChatPose(busy ? "think" : input.value ? "listen" : "idle");
}
function syncChatContext() {
  const el = $(".iris-context");
  if (!el) return;
  const ai = !!$("#work-question"), context = ai ? irisContext() : pending;
  const chip = ai && context.id ? `<div class="work-chip"><span>${ic("read")} ${esc(item(context.id)?.title || "当前作品")}</span><button type="button" aria-label="移除作品" onclick="removeIrisWork()">${ic("x")}</button></div>` : "";
  const quote = context.quote ? `<div class="quoted-chip"><blockquote>${context.t != null ? mmss(context.t) + " · " : ""}${esc(context.quote)}</blockquote>
    <button type="button" class="ibtn" aria-label="移除选段" onclick="clearDrawerQuote()">${ic("x")}</button></div>` : "";
  el.hidden = !(chip || quote);
  el.innerHTML = chip + quote;
}
function clearDrawerQuote() {
  if ($("#work-question")) Object.assign(irisContext(), {quote:"", t:null});
  else pending = { fid: currentFid(), quote: null, t: null, work_turn_id: pending.work_turn_id, analysis_id: pending.analysis_id };
  syncChatContext();
}
function removeIrisWork() {
  Object.assign(irisContext(), { id:null, quote:"", t:null });
  syncChatContext();
  if (!irisSession().turns.length && !irisSession().pending) renderIrisChat();
}
function resultCards(cards, turnIndex) {
  if (!cards?.length) return "";
  const gallery = cards[0].kind !== "idea";
  return '<div class="iris-results' + (gallery ? ' gallery' : '') + '" aria-label="找到的记录">' + cards.map((c, j) =>
    '<button class="iris-result" data-content="' + esc(c.content_id || "") + '" data-note="' + esc(c.kind === "idea" ? c.id : "") +
    '" onclick="' + (c.ref ? 'run(() => openIrisPassage(' + turnIndex + ',' + j + ',false))' : 'run(() => openIrisResult(this))') + '">' + (gallery && c.cover ? '<img loading="lazy" alt="" src="' + esc(c.cover) + '">' : '') +
    '<small>' + esc(c.label || (c.kind === "idea" ? "灵感" : c.kind === "video" ? "视频" : c.kind === "text" ? "文章" : "图文")) +
    (c.created ? ' · ' + new Date(c.created * 1000).toLocaleDateString('zh-CN') : '') +
    (c.start != null || c.anchor?.start != null ? ' · ' + mmss(c.start ?? c.anchor.start) : '') + '</small><strong>' + esc(c.title || "独立灵感") +
    '</strong><span>' + esc(c.excerpt || "") + '</span></button>').join("") + '</div>';
}
async function openIrisResult(button) {
  const { content, note } = button.dataset;
  if (!content) {
    const idea = (await request("/ideas")).find(x => x.id === note);
    if (!idea) return toast("这条灵感已移除");
    openOverlay('<section class="intake"><h3>灵感</h3><p class="chat-answer">' + esc(idea.text || idea.quote) +
      '</p><button class="btn" onclick="closeOverlay()">返回对话</button></section>', 'intake-sheet');
    return;
  }
  if (currentFid() === content && note) {
    const record = D.ideas.find(x => x.id === note);
    if (!record) return toast("这条灵感已移除");
    if (record.quote && locateIdea(note, true)) { if (splitBelow.matches) closeDrawer(false); }
    else if (await openDrawer("notes", false, "", false)) showIdeaCard(note);
    return;
  }
  if (currentFid() === content) { closeDrawer(); scrollTo(0, 0); return; }
  irisOrigin = { from: currentFid(), hash: location.hash, to: content };
  location.hash = "#/research/" + encodeURIComponent(content) + (note ? "?idea=" + encodeURIComponent(note) : "");
}
