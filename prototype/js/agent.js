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
      <section class="panel">${agentCallHistory()}<header class="ph"><h2>执行记录</h2>${active ? '<span class="live">运行中</span>' : ""}</header>
        ${D.runs.length ? D.runs.map(agentJob).join("") : '<p class="tools muted">投递和转写任务会显示在这里。</p>'}
      </section>
      <section class="panel"><header class="ph"><h2>Agent 连接</h2><a class="btn sm" href="#/settings?section=agent">接入助手</a></header>
        ${connectedAgentRows()}
      </section>
    </div>
  </div>`;
}
const agentOperations = new Map(Object.entries({
  pair: "授权助手", ping: "检查连接", saved: "查询收藏", works: "查询作品", search: "搜索灵感库",
  content: "读取作品", transcript: "读取文稿", summary: "读取摘要", ideas: "查询灵感",
  notes: "查询笔记", highlights: "查询高亮", tags: "查询标签", creators: "查询博主",
  tasks: "查询任务", "stats followers": "查询粉丝数据", overview: "查询数据概览",
  favorite: "修改收藏", idea: "添加灵感", highlight: "添加高亮", comment: "添加评论",
  tag: "添加标签", "set-tags": "修改标签", refresh: "刷新粉丝数据", process: "提交处理任务",
  document: "提交文稿任务", submit: "投递链接", receipt: "查询回执", analysis: "写入分析",
  approval: "查询审批", lgk_ping: "检查连接", submit_content: "投递链接",
  get_job_status: "查询任务", search_inspirations: "搜索灵感库", get_content: "读取作品",
  get_own_overview: "查询数据概览", add_agent_analysis: "写入分析", get_approval_status: "查询审批"
}));
const agentResults = new Map(Object.entries({
  ok: "成功", denied: "已拒绝", failed: "失败", preview: "已预览，等待确认"
}));
function agentCallLabel(tool) {
  const cli = /^cli\.(.+)\.([a-z_]+)$/.exec(tool);
  if (!cli) return agentOperations.get(tool) || "其他工具调用";
  const [, action, state] = cli;
  return (agentOperations.get(action) || "其他操作") + " · " + (agentResults.get(state) || "结果未知");
}

function agentCallHistory() {
  const calls = D.calls || [];
  return `<details class="agent-calls"><summary>最近调用记录（${calls.length}）</summary>
    ${calls.length ? calls.map(call => `<div><b>${esc(call.name)}</b><span>${esc(agentCallLabel(call.tool))}</span><time>${dateText(call.created)}</time></div>`).join("") : "<p>暂无调用记录。</p>"}
  </details>`;
}

const agentScopeLabels = {
  read: "读取文稿、灵感和整体数据",
  submit: "投递链接与查询回执",
  cli_submit: "通过 CLI 投递链接并查看自己的回执",
  analysis: "写入 AI 分析",
  cli_write: "管理收藏、笔记、高亮、评论和标签",
  cli_refresh: "刷新粉丝数据",
  cli_process: "触发内容处理（可能产生费用）"
};
function connectedAgentRows() {
  if (!D.agents.length) return '<p class="tools muted">还没有连接助手。</p>';
  return D.agents.map(agent => {
    const scopes = Array.isArray(agent.scopes) ? agent.scopes : JSON.parse(agent.scopes || "[]");
    const waiting = D.calls?.some(c => c.agent_id === agent.id && c.tool === "cli.pair.ok") &&
      !D.calls.some(c => c.agent_id === agent.id && c.tool === "cli.ping.ok");
    const permissions = scopes.map(scope => Object.hasOwn(agentScopeLabels, scope) ? agentScopeLabels[scope] : esc(scope)).join(" · ") || "未授予权限";
    return `<div class="agent-row"><span class="ag-av" aria-hidden="true">${esc(agent.name.slice(0, 1))}</span>
      <div><b>${esc(agent.name)}</b><small class="muted">${permissions} · <time>${dateText(agent.created)} ${waiting ? "已授权，等待验证" : "接入"}</time></small></div>
      <button class="btn sm" data-disconnect="${esc(agent.id)}" aria-label="断开与${esc(agent.name)}的连接">断开</button></div>`;
  }).join("");
}
document.addEventListener("click", event => {
  const button = event.target.closest("[data-disconnect]");
  if (!button) return;
  const agent = D.agents.find(entry => entry.id === button.dataset.disconnect);
  if (agent) confirmAgentRemoval(agent);
});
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
  const sheet = openOverlay(`<div class="intake"><h3>断开与「${esc(agent.name)}」的连接？</h3>
    <p class="muted">${dateText(agent.created)} 接入。断开后助手将失去访问权限，已保存的资料会保留。</p>
    <div class="ik-foot"><button class="btn ghost" onclick="closeOverlay()">取消</button>
    <button class="btn primary" data-remove>断开连接</button></div></div>`, "intake-sheet");
  const button = sheet.querySelector("[data-remove]");
  button.onclick = () => run(async () => {
    button.disabled = true;
    try {
      await request("/agents/" + encodeURIComponent(agent.id), "DELETE");
      if (pendingPair?.id === agent.id) pendingPair = null;
      if (verifiedAgent === agent.id) verifiedAgent = null;
      if (!pendingPair && !verifiedAgent) pairMessage = "";
      if (sheet.isConnected) closeOverlay();
      await refreshPage();
      toast("已断开连接");
    } finally { button.disabled = false; }
  });
}

// Only the short-lived request identifier is needed after copying.
let pendingPair = null;
let verifiedAgent = null;
let pairMessage = "";
let pairBusy = false;
let pairTimer;
let pairRevision = 0;

function paintPairing() {
  const button = $("#pair-copy");
  if (!button) return;
  button.disabled = pairBusy;
  button.textContent = pairBusy ? "正在复制…" : "复制接入说明";
  const status = $("#pair-status");
  if (status.textContent !== pairMessage) status.textContent = pairMessage;
}

async function cancelPair(id) {
  const result = await request("/cli/pairing/" + encodeURIComponent(id), "DELETE");
  if (!result?.ok) throw new Error("取消失败");
}

async function copyPairingInstructions() {
  if (pairBusy) return;
  pairBusy = true;
  verifiedAgent = null;
  pairMessage = "";
  paintPairing();
  let id;
  try {
    // The server invalidates its previous ticket atomically on issuance.
    pendingPair = null;
    let expires;
    const instructions = request("/cli/pairing", "POST", {}).then(data => {
      id = data.pairing_id;
      expires = Number(data.expires_at) * 1000;
      if (!id || !Number.isFinite(expires) || expires <= Date.now() ||
          typeof data.instructions !== "string" || !data.instructions.trim() || /lgk_[A-Za-z0-9_-]{43}/.test(data.instructions)) {
        throw new Error("无效的接入说明");
      }
      return data.instructions;
    });
    // WebKit requires the clipboard write itself to begin in the click handler.
    try {
      if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
        const text = instructions.then(value => new Blob([value], {type:"text/plain"}));
        text.catch(() => {}); // Permission denial can precede the server response.
        await navigator.clipboard.write([new ClipboardItem({"text/plain": text})]);
      } else await navigator.clipboard.writeText(await instructions);
    } finally {
      await instructions; // Obtain the cancellation ID even if permission was denied immediately.
    }
    pendingPair = {id, expires};
    pairMessage = "已复制，请在 " + new Date(expires).toLocaleTimeString("zh-CN") + " 前粘贴给可信的本机助手。";
  } catch {
    if (!id) pairMessage = "未能生成接入说明，请稍后重试。";
    else {
      try {
        await cancelPair(id);
        pairMessage = "复制失败，本次授权已撤销。请检查剪贴板权限后重试。";
      } catch {
        pairMessage = "复制失败，未能确认撤销。请勿使用本次说明，等待授权过期。";
      }
    }
  } finally {
    pairBusy = false;
    paintPairing();
    watchAgentConnections();
  }
}

function checkPairing(state) {
  if (pairBusy) return;
  if (verifiedAgent && !state.agents.some(entry => entry.id === verifiedAgent && !entry.revoked)) {
    verifiedAgent = null;
    pairMessage = "已断开连接。";
  }
  if (!pendingPair) return;
  const {id, expires} = pendingPair;
  const agent = state.agents.find(entry => entry.id === id);
  if (agent?.revoked) {
    pairMessage = "已断开连接。";
    pendingPair = null;
  } else if (agent) {
    if (state.calls?.some(call => call.agent_id === id && call.tool === "cli.ping.ok")) {
      verifiedAgent = id;
      pairMessage = "已连接「" + agent.name + "」。";
      pendingPair = null;
    } else pairMessage = "已授权，等待助手验证连接。";
  } else if (Date.now() >= expires) {
    pendingPair = null;
    pairMessage = "接入说明已过期，请重新复制。";
  }
}

function watchAgentConnections() {
  clearTimeout(pairTimer);
  const panel = $("#pair-list");
  const revision = ++pairRevision;
  if (!panel) return;
  paintPairing();
  async function poll() {
    if (!panel.isConnected || revision !== pairRevision) return;
    try {
      const state = await request("/agents");
      if (!panel.isConnected || revision !== pairRevision) return;
      checkPairing(state);
      const before = JSON.stringify([D.agents,D.calls]);
      setConnectedAgents(state);
      if (before !== JSON.stringify([D.agents,D.calls])) {
        const open = panel.querySelector("details")?.open;
        const focus = panel.contains(document.activeElement) && document.activeElement;
        panel.innerHTML = connectedAgentRows() + agentCallHistory();
        panel.querySelector("details").open = open;
        if (focus) {
          const target = focus.dataset.disconnect;
          (target ? panel.querySelector('[data-disconnect="' + CSS.escape(target) + '"]') : panel.querySelector("summary"))?.focus({preventScroll:true});
        }
      }
    } catch {
      if (pendingPair && revision === pairRevision) pairMessage = "暂时无法确认连接，正在重新检测。";
    }
    if (!panel.isConnected || revision !== pairRevision) return;
    paintPairing();
    pairTimer = setTimeout(poll, pendingPair ? 1800 : 10000);
  }
  pairTimer = setTimeout(poll, pendingPair ? 900 : 10000);
}
