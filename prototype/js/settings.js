// 设置：外观、账号连接、模型、视频缓存、接入 Agent
function swatches(key) {
  const cur = S.get("colors", {})[key];
  return `<div class="sws">${PRESETS[key].map((c, i) => `<button class="sw${(cur ? cur === c : i === 0) ? " on" : ""}" style="background:${c}" title="${c}" onclick="setColor('${key}', ${i ? `'${c}'` : "null"})"></button>`).join("")}
    <label class="sw custom" title="自定义"><input type="color" value="${cur || PRESETS[key][0]}" onchange="setColor('${key}', this.value)"></label></div>`;
}
function setColor(k, v) { const c = S.get("colors", {}); if (v) c[k] = v; else delete c[k]; S.set("colors", c); applyColors(); render(); }
const row = (label, desc, ctl) => `<div class="srow"><div><b>${label}</b>${desc ? `<span>${desc}</span>` : ""}</div><div class="sctl">${ctl}</div></div>`;
const toggle = (on, js) => `<button class="switch${on ? " on" : ""}" onclick="${js}" role="switch" aria-checked="${on}"><i></i></button>`;

function pageSettings() {
  renderTop('<div class="crumb"><b>设置</b></div>');
  const pref = S.get("theme-pref", null);
  const { accounts, asr, llm = {}, cache } = D.settings;
  if (!accounts) return '<div class="page set muted">正在读取设置…</div>';
  const deepseek = !llm.base || /^https:\/\/api\.deepseek\.com(?:\/v1)?\/?$/.test(llm.base);
  return `<div class="page set">
    <div class="settings-group"><h2 class="serif">AI 与助理</h2><div class="settings-surface">
    <section class="sgroup" id="model-settings"><h3>默认 AI 模型</h3>
      <p class="sdesc">写简介、整理文稿、翻译、生成摘要和提炼观点默认使用此模型。Iris 对话也会跟随设置，可在对话框中单独切换。</p>

      <datalist id="llm-models"></datalist>
      ${llm.source === "desktop" ? row("来自桌面版设置", "在桌面版修改 API 连接，下次调用时生效。", esc(llm.model || "尚未配置")) : `
      <details class="api-connection" ${llm.base && llm.model ? "" : "open"}>
        <summary><span>API 连接</span><small>${esc(llm.model || "待配置")}</small></summary>
        ${row("服务", "", '<select class="btn" aria-label="API 服务" onchange="chooseApiPreset(this)"><option value="deepseek"' + (deepseek ? ' selected' : '') + '>DeepSeek</option><option value="custom"' + (!deepseek ? ' selected' : '') + '>其他兼容 API</option></select>')}
        ${row("接口地址", "支持兼容 OpenAI 的接口。", settingInput("llm-base", llm.base || "https://api.deepseek.com/v1", "https://…/v1"))}
        ${row("API 密钥", "密钥保存在本机钥匙串。", settingInput("llm-key", "", "输入密钥，留空沿用已存密钥", "password"))}
        ${row("默认模型", "提问和处理任务所需的素材片段会发送到所选服务。", modelPicker(llm.model) + '<button class="btn" onclick="gateway(&quot;models&quot;)">获取模型</button><small id="llm-model-result" role="status" aria-live="polite"></small>')}
        <div class="model-actions"><button class="btn" onclick="gateway('test')">测试连接</button><button class="btn primary" onclick="gateway('save')">保存连接</button></div>
      </details>`}
      <details class="advanced-models" ontoggle="if(this.open) run(inspectModelTools)">
        <summary>高阶设置<small>按用途选择模型</small></summary>
        <p class="sdesc">可为每项用途指定 API 模型，或使用已安装并登录的 CLI。更改只影响之后的任务。</p>
        <div id="advanced-model-rows"></div><div class="model-detection"><span id="model-detection" role="status">正在检测本机工具…</span><button class="btn sm" onclick="irisTools.models.clear();run(inspectModelTools)">重新检测</button></div>
        <details class="cli-help"><summary>如何使用本机工具</summary><p>安装并登录 Codex CLI、Claude Code 或 Grok Build 后，点击「重新检测」。只安装桌面应用时，命令行工具可能尚不可用。</p></details>
      </details>
    </section>
    <section class="sgroup"><h3>助理形象</h3>
      ${row('<span data-iris-name>' + esc(irisProfile.name) + '</span>', "名字、形象与动作实验室", '<button class="btn" onclick="run(editIrisLook)">编辑形象</button>')}</section>

    </div></div>
    <div class="settings-group"><h2 class="serif">外观与阅读</h2><div class="settings-surface">
    <section class="sgroup"><h3>外观</h3>
      ${row("主题", "默认跟随系统", `<div class="seg glass">${[[null, "跟随系统"], ["light", "浅色"], ["dark", "深色"]].map(([k, l]) => `<button data-theme-choice="${k || ""}" aria-pressed="${pref === k}" class="${pref === k ? "on" : ""}" onclick='setTheme(${JSON.stringify(k)})'>${l}</button>`).join("")}</div>`)}
      ${row("沉浸氛围", "在沉浸模式和研究页顶部，用模糊后的封面色调做背景", toggle(S.get("ambient", true), "S.set('ambient', !S.get('ambient', true)); render()"))}
      ${row("我的观点", "批注、高亮、观点卡片和收藏，也是灵感库的品牌色", swatches("accent"))}
      ${row("AI 推论", "摘要、AI 归纳的观点和 Agent 建议", swatches("ai"))}
      <div class="preview-box"><p>先说结论：<span class="mine-hl">AI 能替代的是“平均水平的内容”</span>。</p><div class="ai-sec"><header><span class="ai-badge">核心观点</span></header><p>AI 替代的是平均水平的内容，独特经历难以被替代。</p></div><div class="note linked"><header><span>关联笔记</span></header><p>这句可以直接做下一期的开头。</p></div></div>
    </section>

    <section class="sgroup" id="reading-settings"><h3>阅读</h3>
      ${row("自动标为已读", "文稿、图集或视频达到所选进度时，自动从待阅中移除。", `
        <div class="seg glass">${[50, 70, 90].map((percent) => `
          <button class="${D.settings.reading.percent === percent ? "on" : ""}"
            aria-pressed="${D.settings.reading.percent === percent}" onclick="saveReadingSetting(${percent})">${percent}%</button>`).join("")}</div>`)}
    </section>

    </div></div>
    <div class="settings-group"><h2 class="serif">账号与接入</h2><div class="settings-surface">
    <section class="sgroup" id="account-connections"><h3>账号连接</h3>
      <p class="sdesc">「账号登录」用于监测作品，建议使用小号登录。「创作者中心」用于读取自己的创作数据。两个入口独立保存登录状态。</p>
      <div class="acc panel" role="region" aria-label="账号连接表格" tabindex="0"><div class="acc-row acc-head"><span>平台</span><span>账号登录</span><span></span><span>创作者中心</span><span></span></div>
        ${PFS.map((id) => id === "x" ? xAccountRow() : `<div class="acc-row"><span class="acc-pf">${pfIcon(PLATFORM[id])}${PLATFORM[id]}</span>
          ${["scout", "owner"].map((role) => accountCell(accounts, id, role)).join("")}</div>`).join("")}</div>
      ${!accounts.youtube_oauth ? '<p class="muted">YouTube 创作者中心需要先配置 Google 桌面 OAuth 应用。</p>' : ""}
      <div id="account-progress" aria-live="polite"></div>
    </section>

    <section class="sgroup" id="douyin-cli"><header class="agent-section-head"><h3>抖音 CLI 授权</h3>
      <button class="btn sm" onclick="run(openDouyinAuth)">管理授权</button></header>
      <p class="sdesc">让 Iris 把你今天在抖音点赞或收藏的视频收进灵感库。自动收录可在 Iris 的「例行任务」中开启。</p></section>
    <section class="sgroup" id="agent-connections">
      <header class="agent-section-head"><h3>外部 Agent 接入</h3><button class="btn sm" onclick="openAgentSetup()">＋ 接入</button></header>
      <div class="panel">${connectedAgentRows()}</div>
    </section>
    </div></div>
    <div class="settings-group" id="subscription-settings"><h2 class="serif">订阅设置</h2><div class="settings-surface">
      <section class="sgroup"><h3>订阅来源</h3><p class="sdesc">在博主时间线查看已订阅的创作者与新帖子。</p><a class="btn sm" href="#/creators">去时间线</a></section>
    </div></div>
    <div class="settings-group"><h2 class="serif">本地处理与存储</h2><div class="settings-surface">
    <section class="sgroup" id="local-transcription"><h3>本地转写</h3>
      ${row("自动为监测博主的新视频生成完整文稿", "仅对之后收录的新视频生效", `
        <button class="switch${asr.auto_transcribe_monitored ? " on" : ""}" role="switch"
          aria-label="自动为监测博主的新视频生成完整文稿" aria-checked="${Boolean(asr.auto_transcribe_monitored)}"
          onclick="saveMonitorTranscription(this)"><i></i></button>`)}
      ${row(asr.ready ? "这台 Mac 可以转写" : "启用本地转写", `芯片 ${asr.chip} · FFmpeg ${asr.ffmpeg ? "可用" : "待安装"} · MLX ${asr.engine ? "可用" : "待安装"}`,
        `<select class="btn" id="asr-model" aria-label="本地模型">${asr.models.map((model) => `<option value="${model.name}" ${asr.ready === model.name ? "selected" : ""}>Whisper ${model.name} · ${model.installed ? "已下载" : (model.bytes / 1e9).toFixed(2) + " GB"}</option>`).join("")}</select>
        <button class="btn primary" onclick="installAsr()" ${asr.ffmpeg ? "" : "disabled"}>${asr.ready ? "验证转写能力" : "启用本地转写"}</button>`)}
      ${row("转写本地音视频", "选择本机文件", '<input aria-label="转写本地音视频" type="file" accept="audio/*,video/*" onchange="transcribeFile(this)">')}
      <div id="asr-progress"></div>
    </section>

    <section class="sgroup"><h3>存储</h3>
      ${row("视频缓存", "到期后保留文稿、链接和笔记", `<div class="seg glass">${[[7, "7 天"], [30, "30 天"], [0, "永久"]].map(([days, title]) =>
        `<button class="${cache.days === days ? "on" : ""}" onclick="saveCache(${days})">${title}</button>`).join("")}</div>`)}
      ${row("导出", "选择要打包的内容", `<select class="btn" id="export-range" aria-label="导出范围">
        <option value="all">全部内容</option><option value="today">内容库</option><option value="assets">我的素材</option></select>
        <button class="btn" onclick="exportContent('markdown')">导出 Markdown</button><button class="btn" onclick="exportContent('json')">导出 JSON</button>`)}
    </section>

    </div></div>

  </div>`;
}
function xAccountRow() {
  const {configured, username, fans} = D.settings.xApi;
  const status = username ? `@${esc(username)} · ${dataNumber(fans)} 位粉丝` : configured ? "已配置 API" : "待授权";
  return `<div class="acc-row" id="x-account"><span class="acc-pf">${pfIcon(PLATFORM.x)}${PLATFORM.x}</span>
    <span class="x-account-status">${status}</span>
    <button class="btn sm${configured ? "" : " primary"}" onclick="openXAuthorization()" aria-label="X ${configured ? "管理授权" : "授权"}">${configured ? "管理授权" : "授权"}</button></div>`;
}

function openXAuthorization() {
  const {configured, username} = D.settings.xApi;
  const sheet = openOverlay(`<form class="intake" onsubmit="event.preventDefault();updateXApi(this,false)">
    <h3 class="serif">X 授权</h3>
    <p class="muted">用 Bearer Token 同步博主动态。填写自己的用户名后，还可以查看粉丝数。</p>
    <label>Bearer Token<span class="input"><input name="token" type="password" autocomplete="off"
      placeholder="${configured ? "留空沿用已保存令牌" : "输入 Bearer Token"}" ${configured ? "" : "required"}></span></label>
    <label>我的 X 用户名（选填）<span class="input"><input name="username" placeholder="@用户名"
      value="${esc(username || "")}" autocomplete="off" spellcheck="false"></span></label>
    <div class="ik-foot">${configured ? '<button type="button" class="btn" onclick="updateXApi(this.form,true)">移除授权</button>' : ""}
      <button type="button" class="btn ghost" onclick="closeOverlay()">取消</button>
      <button class="btn primary">验证并保存</button></div></form>`, "intake-sheet");
  sheet.querySelector("input").focus();
}
function updateXApi(form, remove) {
  run(async () => {
    const result = await request("/settings/x-api", remove ? "DELETE" : "PUT",
      remove ? undefined : {token: form.elements.token.value, username: form.elements.username.value.trim()});
    if (form.isConnected) closeOverlay();
    D.settings.xApi = result;
    render();
    toast(remove ? "已移除 X API 令牌" : "X API 已验证并保存");
  });
}
function settingInput(id, value, placeholder = "", type = "text", list = "") {
  return `<label class="input"><input id="${id}" aria-label="${esc(({'llm-base':'接口地址','llm-key':'API 密钥','llm-model':'默认模型'})[id] || placeholder || id)}" type="${type}" value="${esc(value)}" placeholder="${esc(placeholder)}" ${list ? `list="${list}"` : ""}></label>`;
}
function accountCell(settings, platform, role) {
  if (platform === "youtube" && role === "scout") return '<span class="muted">无需登录</span><span></span>';
  const account = settings.accounts.find((row) => row.platform === platform && row.role === role);
  const status = { ok: "可读取", attention: "需要检查", signed_in: "已登录，待取数" }[account?.state];
  return `<span class="account-cell-status" title="${esc(account?.error || dateText(account?.last_success))}">
    ${account?.name ? `<b>${esc(account.name)}</b>` : ""}<span class="state ${account?.error ? "down" : ""}">${status || "待连接"}</span></span>
    <button class="btn sm${account && !account.error ? "" : " primary"}" onclick="startLogin('${platform}','${role}')" aria-label="${PLATFORM[platform]} ${role === "owner" ? "创作者中心" : "账号登录"}">${platform === "youtube" ? "授权" : account ? "打开" : "登录"}</button>`;
}
function startLogin(platform, role) {
  run(async () => {
    const result = await request(`/accounts/${platform}/${role}/login`, "POST");
    const display = (job) => {
      if ($("#account-progress")) $("#account-progress").innerHTML = agentJob(job);
    };
    followJob(result.job_id, async (job) => { await refreshPage(); display(job); }, display);
  });
}
async function saveMonitorTranscription(button) {
  button.disabled = true;
  await run(async () => {
    const result = await request("/settings/asr", "PUT", { auto_transcribe_monitored: !D.settings.asr.auto_transcribe_monitored });
    const enabled = result.auto_transcribe_monitored;
    D.settings.asr.auto_transcribe_monitored = enabled;
    button.setAttribute("aria-checked", enabled);
    button.classList.toggle("on", enabled);
  });
  button.disabled = false;
}

function installAsr() {
  run(async () => {
    const model = $("#asr-model").value;
    if (!await chooseComponent("asr", model)) return;
    const result = await request("/settings/asr/install", "POST", { model });
    showAsrJob(result.job_id, model);
  });
}
function transcribeFile(input) {
  run(async () => {
    if (!input.files.length) return;
    const form = new FormData();
    form.append("file", input.files[0]);
    const result = await request("/settings/asr/transcribe", "POST", form);
    showAsrJob(result.job_id);
  });
}
function showAsrJob(id, model) {
  const update = async (job) => {
    const view = $("#asr-progress");
    if (!view) return;
    const status = model ? (await request("/settings/asr")).models.find((entry) => entry.name === model) : null;
    view.innerHTML = agentJob(job) + (status && !status.installed ? `<progress value="${status.downloaded}" max="${status.bytes}"></progress>` : "") +
      (job.result?.segments || []).map((segment) => `<p class="muted">${mmss(segment.start)} ${esc(segment.text)}</p>`).join("");
  };
  followJob(id, async (job) => { if (model && job.state === "done") await refreshPage(); await update(job); }, update);
}
function chooseApiPreset(select) {
  const base = $("#llm-base");
  base.value = select.value === "deepseek" ? "https://api.deepseek.com/v1" : "";
  $("#llm-model").value = "";
  $("#llm-key").value = "";
  setModelChoices([]);
  if (!base.value) base.focus();
}

function modelPicker(value) {
  return `<div class="model-picker"><label class="input"><input id="llm-model" aria-label="默认模型" role="combobox" aria-controls="llm-model-options" aria-expanded="false" aria-autocomplete="none" autocomplete="off" value="${esc(value || "")}" placeholder="填写或选择模型" onkeydown="modelPickerKey(event)"></label><button type="button" class="btn model-picker-toggle" aria-label="展开模型列表" aria-controls="llm-model-options" aria-expanded="false" onclick="toggleModelPicker()">▾</button><div id="llm-model-options" class="model-picker-options" role="listbox" hidden></div></div>`;
}
function setModelChoices(choices) {
  const list = $("#llm-model-options");
  if (!list) return;
  const nativeList = $("#llm-models");
  if (nativeList) nativeList.replaceChildren(...choices.map((name) => { const option = document.createElement("option"); option.value = name; return option; }));
  list.replaceChildren(...choices.map((name, index) => {
    const button = document.createElement("button");
    button.type = "button"; button.className = "model-picker-option";
    button.setAttribute("role", "option"); button.id = `llm-choice-${index}`;
    button.textContent = name;
    button.onkeydown = (event) => {
      if (event.key === "Escape") { event.preventDefault(); toggleModelPicker(false); $("#llm-model").focus(); }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); const options = [...list.querySelectorAll("button")]; options[(index + (event.key === "ArrowDown" ? 1 : -1) + options.length) % options.length]?.focus(); }
    };
    button.onclick = () => { $("#llm-model").value = name; toggleModelPicker(false); $("#llm-model").focus(); };
    return button;
  }));
  toggleModelPicker(false);
}
function toggleModelPicker(force) {
  const list = $("#llm-model-options");
  if (!list) return;
  const open = force ?? list.hidden;
  if (open) {
    const picker = list.closest(".model-picker");
    const desired = Math.min(list.querySelectorAll("button").length * 40 + 8, 400);
    const bounds = picker.getBoundingClientRect();
    list.classList.toggle("above", innerHeight - bounds.bottom < desired && bounds.top > innerHeight - bounds.bottom);
  }
  list.hidden = !open;
  $("#llm-model").setAttribute("aria-expanded", String(open));
  $(".model-picker-toggle").setAttribute("aria-expanded", String(open));
  if (open) list.querySelector("button")?.focus();
}
function modelPickerKey(event) {
  if (event.key === "ArrowDown") { event.preventDefault(); toggleModelPicker(true); }
  if (event.key === "Escape") toggleModelPicker(false);
}
function gateway(action) {
  run(async () => {
    const body = Object.fromEntries(["base", "key", "model"].map((key) => [key, $("#llm-" + key).value]));
    for (const key of ["summary","polish","analysis"]) body[key] = D.settings.llm[key] || "";
    if (action !== "models" && !body.model.trim()) return toast("请选择或填写默认模型。");
    if (action === "models") {
      const message = $("#llm-model-result");
      message.textContent = "正在读取模型目录…";
      let result;
      try { result = await request("/settings/llm/models", "POST", body); }
      catch (error) { message.textContent = `读取失败：${error.message}`; return; }
      const choices = result.models;
      setModelChoices(choices);
      if (!body.model) $("#llm-model").value = choices[0] || "";
      const pages = result.has_more === true ? "响应提示还有后续页" : result.has_more === false ? "响应声明无后续页" : "未提供分页状态";
      message.textContent = `GET ${result.path} · HTTP ${result.upstream_status} · 原始 data ${result.raw_count} 条 · 可选模型 ${result.parsed_count} 条 · ${pages}，本次仅请求 /models 一次${result.parsed_count <= 1 ? "。可手填模型名，保存后测试连接。" : ""}`;
    } else {
      await request(action === "test" ? "/settings/llm/test" : "/settings/llm", action === "test" ? "POST" : "PUT", body);
      if (action === "save") {
        $("#llm-key").value = "";
        D.settings.llm = {...D.settings.llm, base:body.base, model:body.model};
        $(".api-connection summary small").textContent = body.model;
        await loadModelRoutes();
        updateEnginePicker();
        paintAdvancedModels();
      }
      toast(action === "test" ? "连接可用" : "已保存");
    }
  });
}
function saveCache(days) {
  run(async () => { await request("/settings/cache", "PUT", { days }); await refreshPage(); });
}

function saveReadingSetting(percent) {
  run(async () => { await request("/settings/reading", "PUT", { percent }); await refreshPage(); });
}

function exportContent(format) {
  const link = document.createElement("a");
  const query = new URLSearchParams({ format, view: $("#export-range").value });
  link.href = "/api/v1/export?" + query;
  link.click();
}

async function openDouyinAuth() {
  const state = await request("/douyin-cli/status");
  openOverlay(`<div class="intake"><h3 class="serif">抖音 CLI 授权</h3>
    <p>${state.connected ? "抖音已连接。可以回到 Iris，发送「把我今天在抖音点赞和收藏的视频收进灵感库」。" : "连接后，Iris 可以按你的要求收录抖音点赞和收藏。抖音会请求此版本的默认权限。"}</p>
    <div class="ik-foot"><button class="btn" onclick="closeOverlay()">关闭</button>
    <button class="btn primary" onclick="run(() => beginDouyinAuth(this,${!state.installed}))">${state.installed ? "扫码授权" : "安装官方 CLI 并授权"}</button></div></div>`, "intake-sheet");
}

async function beginDouyinAuth(button, install) {
  button.disabled = true;
  try {
    if (install) await request("/douyin-cli/install", "POST");
    const data = await request("/douyin-cli/auth/begin", "POST");
    if (!button.isConnected) return;
    if (data.status === "success") { closeOverlay(); toast("抖音已授权"); return; }
    openOverlay(`<div class="intake"><h3 class="serif">用抖音扫一扫</h3>
      <img style="width:220px;max-width:100%;margin:auto" src="${esc(data.qr)}" alt="本次抖音授权二维码">
      <p>请在抖音内确认授权。<a href="https://lf3-cdn-tos.draftstatic.com/obj/ies-hotsoon-draft/microapp/86028a46-aa98-44d8-96eb-7b6add11cbe9.html" target="_blank" rel="noopener">CLI 使用说明</a></p>
      <div class="ik-foot"><button class="btn" onclick="closeOverlay()">取消</button>
      <button class="btn primary" onclick="run(() => completeDouyinAuth(this))">已确认</button></div></div>`, "intake-sheet");
  } finally { button.disabled = false; }
}

async function completeDouyinAuth(button) {
  button.disabled = true;
  try {
    const data = await request("/douyin-cli/auth/complete", "POST");
    if (!button.isConnected) return;
    if (data.status === "pending") { toast("仍在等待手机确认"); return; }
    closeOverlay(); toast("抖音已授权");
  } finally { button.disabled = false; }
}

