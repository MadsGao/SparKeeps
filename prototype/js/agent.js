// Agent：待审批、连接、执行记录
function pageAgent() {
  renderTop(`<div class="crumb"><b>Agent</b><span>${D.agents.length} 个 Agent 已连接</span></div>`);
  const pending = D.approvals.length;
  const active = D.runs.some((job) => job.state === "running");
  return `<div class="page ag">
    <section class="brief"><h1 class="serif">${pending ? `${pending} 件事在等你确认。` : "没有待确认的事项。"}</h1><p>Agent 提交的灵感建议会在这里等你确认。</p></section>
    ${pending ? `<section class="approvals">${D.approvals.map((approval) => `
      <article class="appr panel">
        <span class="ai-badge agent">${esc(approval.name)}</span>
        <div><h3>${esc(approval.title)}</h3><p>${esc(approval.body)}</p></div>
        <time class="muted">${dateText(approval.created)}</time>
        <div class="appr-acts"><button class="btn" onclick="decide('${approval.id}', false)">拒绝</button><button class="btn primary" onclick="decide('${approval.id}', true)">批准</button></div>
      </article>`).join("")}</section>` : ""}
    <div class="ag-grid">
      <section class="panel"><header class="ph"><h2>执行记录</h2>${active ? '<span class="live">运行中</span>' : ""}</header>
        ${D.runs.length ? D.runs.map(agentJob).join("") : '<p class="tools muted">投递和转写任务会显示在这里。</p>'}
      </section>
      <section class="panel"><header class="ph"><h2>Agent 连接</h2><button class="btn sm" onclick="openAgentSetup()">＋ 接入</button></header>
        ${connectedAgentRows()}
        <div class="tools"><h4>开放给 Agent 的工具</h4><p>${["提交内容", "查询任务", "搜索灵感库", "读取文稿", "写入 AI 分析", "查询整体数据"].map((tool) => `<span class="tag">${tool}</span>`).join("")}</p>
          <p class="muted">登录状态只保存在本机。Agent 可以建议一条灵感，由你决定是否采纳。</p></div>
      </section>
    </div>
  </div>`;
}
function connectedAgentRows() {
  const labels = { submit: "投递内容", read: "读取资料", analysis: "写入分析" };
  if (!D.agents.length) return '<p class="tools muted">还没有接入 Agent。</p>';
  return D.agents.map(agent => {
    const scopes = Array.isArray(agent.scopes) ? agent.scopes : JSON.parse(agent.scopes || "[]");
    const permissions = scopes.map(scope => labels[scope]).filter(Boolean).join("、");
    return `<div class="agent-row"><span class="ag-av" aria-hidden="true">${esc(agent.name.slice(0, 1))}</span>
      <div><b>${esc(agent.name)}</b><small class="muted">${permissions} · <time>${dateText(agent.created)} 接入</time></small></div>
      <details class="agent-menu" name="agent-actions" data-id="${esc(agent.id)}"><summary class="ibtn" aria-label="${esc(agent.name)} 的连接操作">${ic("more")}</summary>
        <div class="agent-menu-items">${agent.token_saved ? '<button data-action="view">查看令牌</button>' : ""}
          <button data-action="rotate">重新生成令牌</button><button class="down" data-action="remove">移除连接</button></div>
      </details></div>`;
  }).join("");
}
document.addEventListener("click", event => {
  const menu = document.querySelector(".agent-menu[open]");
  if (!menu) return;
  const action = event.target.closest("[data-action]");
  if (menu.contains(event.target) && !action) return;
  menu.open = false;
  if (!action || !menu.contains(action)) return;
  menu.querySelector("summary").focus({ preventScroll:true });
  const agent = D.agents.find(entry => entry.id === menu.dataset.id);
  if (!agent) return;
  if (action.dataset.action === "remove") confirmAgentRemoval(agent);
  if (action.dataset.action === "rotate") confirmAgentToken(agent);
  if (action.dataset.action === "view") openAgentToken(agent.id);
});
document.addEventListener("keydown", event => {
  const menu = event.target.closest(".agent-menu[open]");
  if (menu && event.key === "Escape") {
    menu.open = false;
    menu.querySelector("summary").focus();
    event.stopPropagation();
  }
}, true);
function agentJob(job) {
  if (job.kind === "submit" && job.state === "done") job = { ...job, step: "链接已保存", error: "作品信息已获取" };
  const style = { done: "done", running: "run", failed: "fail" }[job.state] || "";
  const icon = { done: "checkCircle", failed: "x" }[job.state] || "circle";
  return `<div class="log ${style}"><span class="log-ic">${ic(icon)}</span><div><b>${esc(job.step || jobTitle[job.kind] || job.kind)}</b><span>${esc(job.error || jobState[job.state])}</span></div>
    <time>${dateText(job.created)}</time>${["failed", "waiting"].includes(job.state) ? `<button class="btn sm" onclick="retryJob('${job.id}')">重试</button>` : '<span></span>'}</div>`;
}
function decide(id, approve) {
  run(async () => { await request("/approvals/" + id, "POST", { approve }); await refreshPage(); });
}
function confirmAgentRemoval(agent) {
  const sheet = openOverlay(`<div class="intake"><h3>移除「${esc(agent.name)}」的连接？</h3>
    <p class="muted">${dateText(agent.created)} 接入。移除后令牌立即失效，已投递的内容会保留。</p>
    <div class="ik-foot"><button class="btn ghost" onclick="closeOverlay()">取消</button>
    <button class="btn primary" data-remove>移除连接</button></div></div>`, "intake-sheet");
  const button = sheet.querySelector("[data-remove]");
  button.onclick = () => run(async () => {
    button.disabled = true;
    try {
      await request("/agents/" + encodeURIComponent(agent.id), "DELETE");
      if (sheet.isConnected) closeOverlay();
      await refreshPage();
      toast("已移除连接");
    } finally { button.disabled = false; }
  });
}
function openAgentSetup() {
  openOverlay(`<form class="intake" onsubmit="event.preventDefault(); createAgent(this)">
    <h3 class="serif">接入新的 Agent</h3>
    <label class="input"><input name="name" required maxlength="80" placeholder="Agent 名称" aria-label="Agent 名称"></label>
    <label class="ik-local"><input type="checkbox" name="read"> 允许读取文稿、灵感和整体数据</label>
    <label class="ik-local"><input type="checkbox" name="analysis"> 允许写入 AI 分析</label>
    <p class="muted">Agent 只需投递链接，视频会按自动转写设置处理。</p>
    <div class="ik-foot"><button type="button" class="btn ghost" onclick="closeOverlay()">取消</button><button class="btn primary">生成投递令牌</button></div>
  </form>`, "intake-sheet");
  $(".sheet input[name='name']")?.focus();
}
function createAgent(form) {
  run(async () => {
    const data = new FormData(form);
    const scopes = ["read", "analysis"].filter((scope) => data.has(scope));
    const result = await request("/agents", "POST", { name: data.get("name"), scopes });
    showAgentToken(data.get("name"), result.token, true);
    await refreshPage();
  });
}

function openAgentToken(id) {
  const agent = D.agents.find((entry) => entry.id === id);
  if (!agent) return;
  if (!agent.token_saved) return confirmAgentToken(agent);
  const page = route.name;
  run(async () => {
    const { token } = await request("/agents/" + id + "/token");
    if (route.name !== page) return;
    if (token) showAgentToken(agent.name, token);
    else confirmAgentToken(agent);
  });
}

function confirmAgentToken(agent) {
  const sheet = openOverlay(`<div class="intake"><h3 class="serif">重新生成 ${esc(agent.name)} 的令牌？</h3>
    <p>旧令牌会立即失效，请把新令牌更新到 Agent 里。</p>
    <div class="ik-foot"><button class="btn ghost" onclick="closeOverlay()">取消</button>
      <button class="btn primary" data-rotate>重新生成</button></div></div>`, "intake-sheet");
  $("[data-rotate]", sheet).onclick = (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    run(async () => {
      try {
        const { token } = await request("/agents/" + agent.id + "/token", "POST");
        if (sheet.isConnected) showAgentToken(agent.name, token);
        await refreshPage();
      } finally {
        button.disabled = false;
      }
    });
  };
}

function showAgentToken(name, token, includeSetup = false) {
  const sheet = openOverlay(`<div class="intake">
    <h3 class="serif">${esc(name)}的投递令牌</h3>
    <label class="input"><input id="agent-token" aria-label="投递令牌" type="text" readonly spellcheck="false" autocomplete="off"></label>
    <div class="ik-foot">
      ${includeSetup ? '<button class="btn" data-copy-setup>复制接入说明</button>' : ""}
      <button class="btn primary" data-copy-token>复制令牌</button>
    </div></div>`, "intake-sheet");
  const field = $("#agent-token", sheet);
  field.value = token;
  const copy = (text) => run(async () => { await navigator.clipboard.writeText(text); toast("已复制"); });
  $("[data-copy-token]", sheet).onclick = () => copy(field.value);
  const setup = $("[data-copy-setup]", sheet);
  if (setup) setup.onclick = () => copy(`请阅读 ${location.origin}/agent/setup.md 并接入灵感库。专属令牌是 ${field.value}，请调用 lgk_ping 验证连接。`);
}
