// 设置：外观、账号连接、模型、组件、视频缓存、接入 Agent
function swatches(key) {
  const cur = S.get("colors", {})[key];
  return `<div class="sws">${PRESETS[key].map((c, i) => `<button class="sw${(cur ? cur === c : i === 0) ? " on" : ""}" style="background:${c}" title="${c}" onclick="setColor('${key}', ${i ? `'${c}'` : "null"})"></button>`).join("")}
    <label class="sw custom" title="自定义"><input type="color" value="${cur || PRESETS[key][0]}" onchange="setColor('${key}', this.value)"></label></div>`;
}
function setColor(k, v) { const c = S.get("colors", {}); if (v) c[k] = v; else delete c[k]; S.set("colors", c); applyColors(); render(); }
const row = (label, desc, ctl) => `<div class="srow"><div><b>${label}</b>${desc ? `<span>${desc}</span>` : ""}</div><div class="sctl">${ctl}</div></div>`;
const toggle = (on, js) => `<button class="switch${on ? " on" : ""}" onclick="${js}" role="switch" aria-checked="${on}"><i></i></button>`;

function pageSettings() {
  $("#topbar").replaceChildren();
  const pref = S.get("theme-pref", null);
  const { accounts, asr, llm = {}, video } = D.settings;
  if (!accounts) return '<div class="page set muted">正在读取设置…</div>';
  const deepseek = !llm.base || /^https:\/\/api\.deepseek\.com(?:\/v1)?\/?$/.test(llm.base);
  return `<div class="page set">
    <div class="settings-group"><h2 class="serif">云同步</h2><div class="settings-surface"><section class="sgroup">${row("灵感库云同步", '<small data-cloud-status>'+esc(CloudAccount.status())+'</small>', '<button class="btn" onclick="CloudAccount.open(true)">同步设置</button>')}</section></div></div>
    <div class="settings-group"><h2 class="serif">外观与阅读</h2><div class="settings-surface">
    <section class="sgroup"><h3>外观</h3>
      ${row("跟随系统外观", "", `<button id="follow-system-theme" class="switch${pref ? "" : " on"}" role="switch" aria-label="跟随系统外观" aria-checked="${!pref}" onclick="setTheme(this.getAttribute('aria-checked') === 'true' ? theme() : null)"><i></i></button>`)}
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
    <div class="settings-group"><h2 class="serif">账号连接</h2><div class="settings-surface">
    <section class="sgroup" id="account-connections"><h3>平台账号</h3>
      <p class="sdesc">「博主订阅」用于查看订阅博主的新作品，建议使用小号登录。「创作者中心」用于读取自己的创作数据。两个入口独立保存登录状态。</p>
      <div class="acc panel" role="region" aria-label="账号连接表格" tabindex="0"><div class="acc-row acc-head"><span>平台</span><span>博主订阅</span><span></span><span>创作者中心</span><span></span></div>
        ${PFS.map((id) => id === "x" ? xAccountRow() : `<div class="acc-row"><span class="acc-pf">${pfIcon(PLATFORM[id])}${PLATFORM[id]}</span>
          ${["scout", "owner"].map((role) => accountCell(accounts, id, role)).join("")}</div>`).join("")}</div>
      ${!accounts.youtube_oauth ? '<p class="muted">YouTube 创作者中心需要先配置 Google 桌面 OAuth 应用。</p>' : ""}
      <div id="account-progress" aria-live="polite"></div>
      ${row("在侧边栏显示数据中心", "", `<button class="switch${S.get("show-data", true) ? " on" : ""}" role="switch" aria-label="在侧边栏显示数据中心" aria-checked="${S.get("show-data", true)}" onclick="toggleDataLink(this)"><i></i></button>`)}
    </section>
    </div>
    <div class="settings-surface douyin-favorites">
      <section class="sgroup" aria-labelledby="douyin-favorites-title">
        <div>
          <h3 id="douyin-favorites-title">同步抖音收藏</h3>
          <p class="sdesc">通过抖音官方 CLI 扫码授权并开启同步后，新增收藏的视频会自动收录到灵感库，不导入历史收藏。</p>
        </div>
        <button class="btn sm" id="douyin-cli" aria-label="管理同步抖音收藏" onclick="run(openDouyinAuth)">管理同步</button>
      </section>
    </div></div>
    <section class="settings-group component-settings" id="local-transcription" aria-labelledby="component-title">
      <header class="component-settings-head">
        <h2 class="serif" id="component-title">本机组件</h2>
        <button class="btn sm" id="component-detect" onclick="run(() => refreshComponentSettings(true))">重新检测</button>
      </header>
      <div class="settings-surface"><div class="sgroup">
        <p id="component-summary" class="sdesc" role="status"></p>
        <div id="component-inventory">
        <section class="component-feature" aria-labelledby="capture-title">
          <div class="component-feature-heading"><h4 id="capture-title">网页采集</h4><span id="capture-status"></span></div>
          <p>读取作品网页中的正文和配图。</p>
          <dl class="component-list" id="capture-details"></dl>
          <div class="component-controls">
            <button class="btn sm" id="capture-component-action" hidden onclick="run(() => manageComponent('capture'))"></button>
            <div id="capture-progress" class="component-progress" role="status"></div>
          </div>
          <p class="component-note">X 网页登录和部分登录后的读取会使用本机 Chrome，登录资料单独保存。</p>
        </section>
        <section class="component-feature" aria-labelledby="transcription-title">
          <div class="component-feature-heading"><h4 id="transcription-title">音视频转文字</h4><span id="transcription-status"></span></div>
          <p>没有可用字幕时，在这台 Mac 上把语音转成文字。</p>
          <dl class="component-list" id="speech-engine-details"></dl>
          <fieldset class="speech-models">
            <legend>转写模型 <span>必备 · 二选一</span></legend>
            <p id="speech-current"></p>
            <div class="speech-model-options">${Object.entries(speechModelLabels).map(([name, [label, description]]) => `
              <label class="speech-model-option">
                <input type="radio" name="speech-model" value="${name}" onchange="selectSpeechModel(this)"
                  aria-labelledby="speech-label-${name} speech-name-${name}" aria-describedby="speech-description-${name} speech-state-${name}">
                <span><b id="speech-label-${name}">${label}</b><small id="speech-name-${name}">Whisper ${name}</small>
                  <span id="speech-description-${name}">${description}</span>
                  <span id="speech-state-${name}"></span></span>
              </label>`).join("")}</div>
            <div class="component-controls speech-model-actions">
              <button class="btn primary" id="speech-model-action" onclick="run(() => manageComponent('model'))" disabled>切换使用</button>
              <div id="speech-model-progress" class="component-progress" role="status"></div>
            </div>
          </fieldset>
          <div class="component-file">
            <div class="component-controls">
              <button class="btn sm" id="speech-verify-action" onclick="run(() => manageComponent('verify'))" disabled>验证当前模型</button>
              <button class="btn sm" id="speech-file-action" onclick="document.getElementById('speech-file').click()">转写本地文件</button>
              <input hidden id="speech-file" type="file" accept="audio/*,video/*" onchange="transcribeFile(this)">
              <div id="speech-verify-progress" class="component-progress" role="status"></div>
            </div>
            <div id="asr-progress" role="status"></div>
          </div>
        </section>
        <details class="component-details">
          <summary>查看诊断信息</summary>
          <dl id="component-diagnostics"></dl>
        </details>
      </div></div></div>
    </section>

    <div class="settings-group"><h2 class="serif">视频与存储</h2><div class="settings-surface">
    ${videoSettingsSection(video, asr.auto_transcribe_monitored)}
    <section class="sgroup"><h3>内容导出</h3>
      ${row("导出", "选择要打包的内容", `<select class="btn" id="export-range" aria-label="导出范围">
        <option value="all">全部内容</option><option value="today">内容库</option><option value="assets">我的素材</option></select>
        <button class="btn" onclick="exportContent('markdown')">导出 Markdown</button><button class="btn" onclick="exportContent('json')">导出 JSON</button>`)}
    </section>

    </div></div>
    <div class="settings-group"><h2 class="serif">AI 内容处理</h2><div class="settings-surface">
    <section class="sgroup" id="model-settings"><h3>默认 AI 模型</h3>
      <p class="sdesc">写简介、整理文稿、翻译、生成摘要和提炼观点默认使用此模型。</p>

      <datalist id="llm-models"></datalist>
      ${llm.source === "desktop" ? row("来自桌面版设置", "在桌面版修改 API 连接，下次调用时生效。", esc(llm.model || "尚未配置")) : `
      <details class="api-connection" ${llm.base && llm.model ? "" : "open"}>
        <summary><span>API 连接</span><small>${esc(llm.model || "待配置")}</small></summary>
        ${row("服务", "", '<select class="btn" aria-label="API 服务" onchange="chooseApiPreset(this)"><option value="deepseek"' + (deepseek ? ' selected' : '') + '>DeepSeek</option><option value="custom"' + (!deepseek ? ' selected' : '') + '>其他兼容 API</option></select>')}
        ${row("接口地址", "兼容 OpenAI 接口。测试连接可能产生费用。", settingInput("llm-base", llm.base || "https://api.deepseek.com/v1", "https://…/v1"))}
        ${row("API 密钥", "密钥保存在本机钥匙串。", settingInput("llm-key", "", "输入密钥，留空沿用已存密钥", "password"))}
        ${row("默认模型", "处理任务所需的素材片段会发送到所选服务。", modelPicker(llm.model) + '<button class="btn" onclick="gateway(&quot;models&quot;)">获取模型</button><small id="llm-model-result" role="status" aria-live="polite"></small>')}
        <div class="model-actions"><button class="btn" onclick="gateway('test')">测试连接</button><button class="btn primary" onclick="gateway('save')">保存连接</button></div>
      </details>`}
      <details class="advanced-models" ontoggle="if(this.open) run(inspectModelTools)">
        <summary>按用途选择模型<small>API 或本机 CLI</small></summary>
        <p class="sdesc">可为每项用途指定 API 模型，或使用已安装并登录的 CLI。更改只影响之后的任务。测试连接可能产生费用。</p>
        <div id="advanced-model-rows"></div><div class="model-detection"><span id="model-detection" role="status">正在检测本机工具…</span><button class="btn sm" onclick="modelTools.models.clear();run(inspectModelTools)">重新检测</button></div>
        <details class="cli-help"><summary>如何使用本机工具</summary><p>安装并登录 Codex CLI、Claude Code 或 Grok Build 后，点击「重新检测」。只安装桌面应用时，命令行工具可能尚不可用。</p></details>
      </details>
    </section>
    <section class="sgroup"><h3>自动处理</h3>
      <p class="sdesc">仅处理开启后新增的内容。模型调用可能产生费用。</p>
      <div id="auto-documents" aria-live="polite">正在读取设置…</div>
    </section>

    </div></div>
    <div class="settings-group" id="cli-settings"><h2 class="serif">Agent 接入</h2><div class="settings-surface">
    <section class="sgroup">
      <div class="agent-pair">
        <div><h3>让本机助手查资料、整理笔记和更新粉丝数</h3>
          <p class="sdesc">复制即授权。请只粘贴给能在这台电脑上运行工具的可信助手。</p>
          <p class="sdesc">助手可读取资料，投递作品链接并查看自己的回执，管理收藏、笔记、高亮、评论和标签，查询和刷新粉丝数。</p>
        </div>
        <button id="pair-copy" class="btn primary" onclick="copyPairingInstructions()">复制接入说明</button>
      </div>
      <p class="sdesc" id="pair-status" role="status"></p>
    </section>
    <section class="sgroup" id="agent-connections">
      <h3>已连接助手</h3>
      ${row("待确认建议与执行记录", D.approvals.length ? D.approvals.length + " 项待确认" : "", '<a class="btn sm" href="#/agent">查看详情</a>')}
      <div class="panel" id="pair-list">${connectedAgentRows()}${agentCallHistory()}</div>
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
  const needsLogin = !account && platform !== "youtube";
  const status = { ok: "已成功获取数据", attention: "需要检查登录状态", signed_in: "已登录" }[account?.state];
  const lastSuccess = account?.last_success;
  const successTime = lastSuccess > 0 && Number.isFinite(new Date(lastSuccess * 1000).getTime())
    ? dateText(lastSuccess) : "";
  const tooltip = {
    ok: successTime ? `上次成功获取数据：${successTime}` : "",
    attention: account?.error || "登录可能已失效，请重新验证。",
    signed_in: "已登录该平台，尚未获取过数据。",
  }[account?.state] || (needsLogin ? "请点击「登录」连接该平台账号。" : "");
  return `<span class="account-cell-status" title="${esc(tooltip)}">
    ${account?.name ? `<b>${esc(account.name)}</b>` : ""}<span class="state ${account?.error ? "down" : ""}" data-account-state="${status ? account.state : needsLogin ? "signed_out" : "pending"}">${status || (needsLogin ? "未登录" : "待连接")}</span></span>
    <button class="btn sm${account && !account.error ? "" : " primary"}" onclick="startLogin('${platform}','${role}')" aria-label="${PLATFORM[platform]} ${role === "owner" ? "创作者中心" : "博主订阅"}">${platform === "youtube" ? "授权" : account ? "打开" : "登录"}</button>`;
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

const componentLabels = {browser: "采集浏览器", driver: "浏览器驱动", asr: "语音识别引擎", ffmpeg: "音视频处理工具"};
const speechModelLabels = {
  small: ["轻量模型", "体积较小，适合日常转写。"],
  "large-v3-turbo": ["高精度模型", "适合复杂语音，占用空间更大。"],
};
const componentStates = {
  ready: "已就绪", unavailable: "缺失", missing: "未下载", damaged: "需要修复",
  outdated: "已有旧版，需更新", incompatible: "设备或版本不兼容",
};
let detectingComponents = false;
let componentRefresh = 0;
let speechModelDraft;
const startingComponents = new Set();

function setComponentText(id, text) {
  const element = $(id);
  if (element.textContent !== text) element.textContent = text;
}

function paintComponentProgress(id, task, items = [], result = "") {
  const progress = $(id);
  const pending = pendingComponent(task);
  const downloads = items.filter(item => !item.installed);
  const bytes = downloads.reduce((total, item) => total + item.bytes, 0);
  const downloaded = downloads.reduce((total, item) => total + item.downloaded, 0);
  const message = pending ? task.state === "queued" ? task.error || "排队中" :
    task.step || "正在检查文件…" : task?.state === "failed" ? task.error || "处理失败，请重试。" : result;
  const html = (pending && bytes ? `<progress max="${bytes}" ${downloaded ? `value="${downloaded}"` : ""} aria-label="下载进度"></progress>` : "") +
    (message ? `<span>${esc(message)}</span>` : "");
  if (progress.componentMarkup !== html) {
    progress.innerHTML = html;
    progress.componentMarkup = html;
  }
}

function componentDetail(key, item) {
  const state = item?.state || "ready";
  const label = item?.bundled && state === "missing" ? "缺失" : componentStates[state];
  return `<div><dt>${componentLabels[key]} <small>${item?.bundled ? "随应用提供" : "必备"}</small></dt>
    <dd data-ready="${state === "ready"}">${esc(label || "待检测")}</dd></div>`;
}

function featureStatus(id, issue) {
  $(id).dataset.ready = String(!issue);
  setComponentText(id, issue || "已就绪");
}

function paintDiagnostics(runtimes, asr) {
  const rows = [
    ["采集浏览器", "Chrome for Testing", runtimes.browser],
    ["浏览器驱动", "Playwright", runtimes.driver],
    ["语音识别引擎", "MLX", runtimes.asr],
    ["音视频处理工具", "FFmpeg", {state: asr.ffmpeg ? "ready" : "unavailable"}],
    ...asr.models.map(model => [speechModelLabels[model.name][0], "Whisper " + model.name, model]),
  ];
  $("#component-diagnostics").innerHTML = rows.map(([label, name, item]) => {
    const info = [name, item?.version, item?.bundled && item.state === "missing" ? "缺失" : item ? componentStates[item.state] : "由当前环境提供",
      item?.bundled && "随应用提供", item?.reused && "已复用本机文件", item?.needs_verification && "待验证"].filter(Boolean);
    return `<div><dt>${label}</dt><dd>${esc(info.join(" · "))}</dd></div>`;
  }).join("");
}

function paintCaptureSettings(runtimes, task) {
  const installed = componentGroups.capture.map(key => runtimes[key]).filter(Boolean);
  const missing = componentGroups.capture.filter(key => runtimes[key] && !runtimes[key].installed);
  const incompatible = installed.some(item => item.state === "incompatible");
  const button = $("#capture-component-action");
  const bytes = componentDownloadSize(installed);
  button.hidden = !missing.length || incompatible;
  button.disabled = startingComponents.has("capture") || pendingComponent(task);
  const operation = installed.some(item => item.state === "damaged") ? "修复" :
    installed.some(item => item.state === "outdated") ? "更新" : "安装";
  const failed = task?.state === "failed";
  const verb = failed ? "重试" + operation : operation + "采集组件";
  button.textContent = button.disabled ? "正在处理…" : verb + (bytes ? " · " + componentSize(bytes) : "");
  const issue = incompatible ? "不兼容" : button.disabled ? "处理中" : failed ? operation + "失败" : "需" + operation;
  featureStatus("#capture-status", missing.length ? issue : "");
  $("#capture-details").innerHTML = ["browser", "driver"].map(key => componentDetail(key, runtimes[key])).join("");
  paintComponentProgress("#capture-progress", missing.length ? task : null, installed);
  if (!missing.length) return "";
  const names = missing.length === 2 ? "采集浏览器和驱动" : componentLabels[missing[0]];
  return incompatible || button.disabled || failed ? names + issue : "网页采集需" + operation + names;
}

function paintSpeechSettings(runtimes, tasks, asr) {
  const runtime = runtimes.asr;
  const canPrepare = asr.supported && asr.ffmpeg && (asr.engine || (runtime && !runtime.bundled && runtime.state !== "incompatible"));
  const modelTask = asr.models.map(model => tasks[model.name]).find(pendingComponent);
  const selected = asr.models.find(model => model.name === speechModelDraft) ||
    asr.models.find(model => model.name === asr.ready) ||
    asr.models.find(model => model.state === "ready") || asr.models[0];
  for (const model of asr.models) {
    const radio = $(`input[name="speech-model"][value="${model.name}"]`);
    radio.checked = model.name === selected.name;
    const bytes = componentDownloadSize([model]);
    const active = model.name === asr.ready;
    const optional = asr.ready && !active;
    const state = model.installed ? (model.needs_verification ? "已安装，待验证" : "已安装") : componentStates[model.state];
    setComponentText("#speech-state-" + model.name, [active ? "正在使用" : optional && "可选", state,
      model.state !== "incompatible" && !model.installed && (bytes ? componentSize(bytes) : "待校验已有文件"),
    ].filter(Boolean).join(" · "));
  }
  setComponentText("#speech-current", asr.ready ? "已满足转写要求，无需再下载其他模型。" :
    asr.models.some(model => model.installed) ? "已安装的模型可直接选择，无需重复下载。" : "选择一款即可，无需同时安装。");
  $("#speech-engine-details").innerHTML = componentDetail("asr", runtime || {state: asr.engine ? "ready" : "unavailable"}) +
    componentDetail("ffmpeg", {state: asr.ffmpeg ? "ready" : "unavailable"});
  $(".component-file").hidden = !asr.ready;
  const dependencies = [runtime?.bundled ? null : runtime, selected].filter(Boolean);
  const complete = dependencies.every(item => item.installed);
  const bytes = componentDownloadSize(dependencies);
  const action = $("#speech-model-action");
  const busy = startingComponents.has("model") || Boolean(modelTask);
  action.hidden = !busy && (selected.name === asr.ready || (runtime?.bundled && !asr.engine));
  action.disabled = !canPrepare || busy || selected.name === asr.ready || selected.state === "incompatible";
  const install = !asr.engine ? selected.installed ? "安装引擎并使用" : "安装引擎和模型" : "下载并使用";
  action.textContent = busy ? "正在处理…" : selected.name === asr.ready ? "正在使用" :
    complete ? "切换使用" : bytes ? install + " · " + componentSize(bytes) : "补全并使用";
  const currentTask = modelTask || tasks[selected.name];
  paintComponentProgress("#speech-model-progress", currentTask, dependencies);
  const verify = $("#speech-verify-action");
  const verification = tasks["verify:" + asr.ready];
  verify.disabled = !asr.ready || busy || startingComponents.has("verify") || pendingComponent(verification);
  paintComponentProgress("#speech-verify-progress", verification, [], verification?.state === "done" && verification.id === verify.dataset.job ? "样片验证通过" : "");
  const missing = [];
  if (!asr.supported) missing.push("Apple 芯片支持");
  if (!asr.ffmpeg) missing.push("音视频处理工具");
  if (!asr.engine) missing.push("语音识别引擎");
  if (!asr.models.some(model => model.installed && !model.needs_verification)) missing.push("一款转写模型");
  featureStatus("#transcription-status", asr.ready ? "" : busy ? "处理中" : canPrepare ? "需配置" : "暂不可用");
  if (asr.ready) return "";
  if (busy) return "正在配置音视频转文字";
  if (asr.supported && runtime?.bundled && !asr.engine) {
    return "随应用提供的语音识别引擎" + (runtime.state === "missing" ? "缺失" : "不可用") + "，请重新安装灵感库";
  }
  if (!missing.length) return "请为音视频转文字选择一款模型并确认使用";
  return "音视频转文字需要" + missing.join(missing.length === 2 ? "和" : "、");
}

function paintComponentSettings() {
  const {components, asr} = D.settings;
  if (!$("#component-inventory") || !components || !asr) return;
  const capture = paintCaptureSettings(components.runtimes, components.tasks.capture);
  const speech = paintSpeechSettings(components.runtimes, components.tasks, asr);
  paintDiagnostics(components.runtimes, asr);
  if (!detectingComponents) {
    const issues = [capture, speech].filter(Boolean);
    $("#component-summary").dataset.ready = String(!issues.length);
    setComponentText("#component-summary", issues.length ? issues.join("。") + "。" :
      "必备组件已就绪，网页采集和音视频转文字均可用，无需下载。");
  }
}

function selectSpeechModel(input) {
  speechModelDraft = input.value;
  paintComponentSettings();
}

async function refreshComponentSettings(detect = false) {
  const button = $("#component-detect");
  if (!button || detectingComponents) return;
  const version = ++componentRefresh;
  detectingComponents = detect;
  if (detect) {
    button.setAttribute("aria-disabled", "true");
    delete $("#component-summary").dataset.ready;
    $("#component-summary").textContent = "正在检测本机组件…";
  }
  let failure;
  try {
    const [inventory, speech] = detect ?
      [await request("/settings/components/detect", "POST")] :
      await Promise.all([request("/settings/components"), request("/settings/asr")]);
    if (version !== componentRefresh || route.name !== "settings") return;
    const {asr, ...components} = inventory;
    D.settings.components = components;
    D.settings.asr = asr || speech;
  } catch (error) {
    failure = error;
    if (!detect) throw error;
  } finally {
    if (detect) {
      detectingComponents = false;
      button.removeAttribute("aria-disabled");
    }
    if (version === componentRefresh && route.name === "settings") {
      paintComponentSettings();
      if (failure && detect) {
        delete $("#component-summary").dataset.ready;
        $("#component-summary").textContent = "检测失败，请重新检测";
      }
    }
  }
}

async function manageComponent(action) {
  if (startingComponents.has(action)) return;
  const trigger = document.activeElement;
  const verify = action === "verify";
  const model = verify ? D.settings.asr.ready : action === "model" ? $("input[name=speech-model]:checked").value : undefined;
  const group = action === "capture" ? "capture" : "asr";
  startingComponents.add(action);
  paintComponentSettings();
  try {
    const plan = verify ? {model, allowDownload: false} :
      await planComponent(group, group === "asr" ? model : undefined, group === "asr");
    if (!plan) return;
    const task = await startComponent(group, plan.model, {activate: !verify, allow_download: plan.allowDownload});
    if (verify && $("#speech-verify-action")) $("#speech-verify-action").dataset.job = task.job_id;
    await refreshComponentSettings();
    followJob(task.job_id, refreshComponentSettings.bind(null, false), undefined, {promptForComponents: false});
  } finally {
    startingComponents.delete(action);
    paintComponentSettings();
    if (trigger instanceof HTMLButtonElement && trigger.isConnected && !trigger.disabled &&
        document.activeElement === document.body) trigger.focus({preventScroll: true});
  }
}
function transcribeFile(input) {
  run(async () => {
    if (!input.files.length) return;
    const form = new FormData();
    form.append("file", input.files[0]);
    input.value = "";
    const result = await request("/settings/asr/transcribe", "POST", form);
    showAsrJob(result.job_id);
  });
}
function showAsrJob(id) {
  const update = (job) => {
    const view = $("#asr-progress");
    if (!view) return;
    view.innerHTML = agentJob(job) +
      (job.result?.segments || []).map((segment) => `<p class="muted">${mmss(segment.start)} ${esc(segment.text)}</p>`).join("");
  };
  followJob(id, update, update);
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
        paintAdvancedModels();
      }
      toast(action === "test" ? "连接可用" : "已保存");
    }
  });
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

async function openDouyinAuth(source = null) {
  const origin = location.hash;
  const state = await request("/douyin-cli/favorites");
  if (location.hash !== origin || (source && (!source.isConnected || $("#overlay").inert))) return;
  const action = (id, label, primary = false) =>
    `<button class="btn${primary ? " primary" : ""}" onclick="run(() => changeDouyinSync(this,'${id}','${id === "enable" ? state.binding : ""}'))">${label}</button>`;
  const retryStatus = state.installed && !state.connected && !state.needs_auth;
  const status = state.changed ? "抖音账号已变化，请换回原账号或先断开同步。" :
    !state.connected ? esc(state.auth_error || (state.bound ? "请安装官方 CLI 并重新授权。" : "尚未授权")) :
    state.enabled ? "同步已开启" : state.bound ? "同步已暂停" : "已授权，尚未开启同步";
  openOverlay(`<div class="intake douyin-sync"><h3 class="serif">同步抖音收藏</h3>
    <p>使用抖音官方 CLI 扫码授权。抖音可能同时请求其他权限，具体以抖音确认页为准。无需向灵感库提供密码。此授权与创作者中心登录相互独立。</p>
    <p>SparKeeps 会读取你的抖音收藏，把开启后新增的视频收录到当前资料库。首次开启不导入历史收藏，取消收藏也不会删除已收录的视频。</p>
    <div class="panel" role="status"><strong>${status}</strong>
      <div class="muted">启动时补查，运行期间每 30 分钟检查一次。</div>
      ${state.last ? `<div class="muted">上次同步 ${new Date(state.last * 1000).toLocaleString("zh-CN")} · 新增 ${state.added} 条</div>` : ""}
      ${state.error && state.connected && !state.changed ? `<div>${esc(state.error)}</div>` : ""}
    </div>
    ${state.bound ? '<div class="muted">断开后清除本库同步进度，保留本机 CLI 授权和已收录的视频。</div>' : ""}
    <div class="ik-foot"><button class="btn" onclick="closeOverlay()">关闭</button>
    ${state.bound ? action("disconnect","断开同步") : ""}
    ${state.enabled ? action("pause","暂停") : ""}
    ${state.changed ? "" : retryStatus ? '<button class="btn primary" onclick="run(() => openDouyinAuth(this))">重试检查</button>' :
      !state.connected ? `<button class="btn primary" onclick="run(() => beginDouyinAuth(this,${!state.installed}))">${!state.installed ? "安装官方 CLI 并扫码授权" : state.bound ? "重新扫码授权" : "扫码授权"}</button>` :
      state.enabled ? action("sync",state.error ? "重试同步" : "立即同步",true) : action("enable",state.bound ? "恢复同步" : "开启同步",true)}
    </div></div>`, "intake-sheet");
}

async function changeDouyinSync(button, action, binding) {
  button.disabled = true;
  try {
    await request("/douyin-cli/favorites/" + action + (binding ? "?binding=" + binding : ""), "POST");
  } finally {
    button.disabled = false;
    if (button.isConnected && !$("#overlay").inert) await openDouyinAuth(button);
  }
}

async function beginDouyinAuth(button, install) {
  button.disabled = true;
  try {
    if (install) await request("/douyin-cli/install", "POST");
    const data = await request("/douyin-cli/auth/begin?force=true", "POST");
    if (!button.isConnected) return;
    if (data.status === "success") { await openDouyinAuth(button); toast("抖音已授权"); return; }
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
    await openDouyinAuth(button); toast("抖音已授权");
  } finally { button.disabled = false; }
}

