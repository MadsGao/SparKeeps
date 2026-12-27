const modelTools = { engines: [], models: new Map(), pending: null, routes: {}, defaultModel: "" };
const routeLabels = { summary: "写简介", polish: "整理文稿与翻译", analysis: "摘要与观点" };
function applyModelRoutes(state) {
  modelTools.routes = Object.fromEntries(Object.keys(routeLabels).map(key => [key, state.routes[key] || { source: "default" }]));
  modelTools.defaultModel = state.default_model;
}

async function loadModelRoutes() {
  const state = await request("/settings/model-routes");
  applyModelRoutes(state);
}

async function detectModelTools() {
  if (modelTools.pending) return modelTools.pending;
  modelTools.pending = (async () => {
    await Promise.all([loadModelRoutes(), request("/settings/engines").then(rows => { modelTools.engines = rows; })]);

    paintAdvancedModels();
  })().finally(() => { modelTools.pending = null; });
  return modelTools.pending;
}

function sourceOptions(purpose) {
  const current = modelTools.routes[purpose]?.source || "default";
  const options = [["default", "跟随默认" + (modelTools.defaultModel ? " · " + modelTools.defaultModel : " · 待配置")], ["api", "指定 API 模型"]];
  for (const e of modelTools.engines) {
    if (e.found || e.id === current) options.push([e.id, e.name + (!e.found ? " · 未找到" : " · 已检测")]);
  }
  return options.map(([id, label]) => '<option value="' + id + '"' + (current === id ? " selected" : "") + '>' + esc(label) + '</option>').join("");
}

function routeControls(purpose) {
  const choice = modelTools.routes[purpose] || {source:"default"};
  const label = routeLabels[purpose];
  let cells = '<select class="btn" aria-label="' + label + '模型来源" onchange="run(() => changeModelSource(this))">' + sourceOptions(purpose) + '</select>';
  if (choice.source === "api") {
    cells += '<input class="btn route-model" aria-label="' + label + '指定模型" list="llm-models" placeholder="API 模型名" value="' + esc(choice.model || "") + '"><button class="btn" onclick="run(() => saveNamedModel(this))">保存模型</button>';
  } else if (choice.source !== "default") {
    const models = modelTools.models.get(choice.source) || [];
    const names = new Set([choice.model, ...models].filter(Boolean));
    cells += '<select class="btn" aria-label="' + label + '本机模型" onchange="run(() => saveNamedModel(this))"><option value="">跟随 CLI 默认</option>' +
      [...names].map(m => '<option value="' + esc(m) + '"' + (m === choice.model ? " selected" : "") + '>' + esc(m) + '</option>').join("") + '</select>';
  }
  if (modelTools.engines.some(e => e.id === choice.source && e.found)) {
    cells += '<button class="btn" onclick="run(() => testEngine(this))">测试连接</button>';
  }
  return '<div class="route-controls" data-purpose="' + purpose + '">' + cells + '</div>';
}

async function storeModelRoute(purpose, source, model) {
  applyModelRoutes(await request("/settings/model-routes/" + purpose, "PUT", {source, model}));

  paintAdvancedModels();
}

async function changeModelSource(select) {
  const purpose = select.closest("[data-purpose]").dataset.purpose;
  const source = select.value;
  if (source === "api" && !modelTools.defaultModel) {
    toast("请先配置默认 API 连接，再指定模型。");
    select.value = modelTools.routes[purpose]?.source || "default";
    return;
  }
  select.disabled = true;
  try {
    await storeModelRoute(purpose, source, source === "api" ? modelTools.defaultModel : "");
    $('[data-purpose="' + purpose + '"] select')?.focus({ preventScroll: true });
    await loadRouteModels(source);
  } finally {
    select.disabled = false;
    select.value = modelTools.routes[purpose]?.source || "default";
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
  if (!modelTools.engines.some(e => e.id === source && e.found) || modelTools.models.has(source)) return;
  const data = await request("/settings/engines/" + source + "/models");
  modelTools.models.set(source, data.models);

  paintAdvancedModels();
}

async function inspectModelTools() {
  try {
    await detectModelTools();
  } catch (error) {
    const message = $("#model-detection");
    if (message) message.textContent = "检测失败，请重新检测。";
    throw error;
  }
  await Promise.all([...new Set(Object.values(modelTools.routes).map(choice => choice.source))].map(loadRouteModels));
}

function paintAdvancedModels() {
  const box = $("#advanced-model-rows");
  if (!box) return;
  const focus = box.contains(document.activeElement) && document.activeElement.getAttribute("aria-label");
  box.innerHTML = Object.keys(routeLabels).map(k => row(routeLabels[k], "", routeControls(k))).join("");
  if (focus) box.querySelector('[aria-label="' + CSS.escape(focus) + '"]')?.focus({ preventScroll: true });
  const tools = modelTools.engines.filter(e => e.found);
  $("#model-detection").textContent = tools.length ? "本机已找到 " + tools.map(e=>e.name).join("、") : "未检测到本机 CLI，仍可使用已配置的 API。";
}

async function testEngine(button) {
  const box = button.closest("[data-purpose]");
  const [engine, model] = box.querySelectorAll("select");
  button.disabled = true;
  button.textContent = "测试中…";
  try {
    const result = await request("/settings/engines/" + engine.value + "/test", "POST", { model: model.value });
    if (!result.ok) throw new Error("连接测试未通过");
    toast("测试成功 · " + (result.model || engine.value));
  } finally {
    button.disabled = false;
    button.textContent = "测试连接";
  }
}

const documentActions = { edited: "整理文稿", overview: "生成摘要与核心观点", translation: "翻译文稿" };
async function loadProcessingSettings() {
  const box = $("#auto-documents");
  if (!box) return;
  try {
    const state = await request("/settings/auto-documents");
    if (!box.isConnected) return;
    box.innerHTML = Object.entries(documentActions).map(([key, title]) =>
      row(title, "", `<button class="switch" role="switch" aria-label="${title}" data-key="${key}"><i></i></button>`)).join("");
    const buttons = box.querySelectorAll("button");
    function paint(flags) {
      for (const button of buttons) {
        const enabled = flags[button.dataset.key];
        if (typeof enabled !== "boolean") throw new Error("无法读取自动处理设置");
        button.classList.toggle("on", enabled);
        button.setAttribute("aria-checked", String(enabled));
      }
    }
    paint(state);
    for (const button of buttons) button.onclick = () => run(async () => {
      const key = button.dataset.key;
      buttons.forEach(el => el.disabled = true);
      try {
        const saved = await request("/settings/auto-documents", "PUT", {...state, [key]: !state[key]});
        paint(saved);
        Object.assign(state, saved);
      } finally { buttons.forEach(el => el.disabled = false); }
    });
  } catch {
    box.innerHTML = '无法读取自动处理设置。<button class="btn sm" onclick="loadProcessingSettings()">重试</button>';
  }
}
