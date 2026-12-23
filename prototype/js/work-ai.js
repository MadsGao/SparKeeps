const workRequests = new Set();
let workPollRunning = false;

function activeWorkJob(job) {
  return ["queued", "running", "waiting"].includes(job?.state);
}

function workDocumentJob(ai, task) {
  const job = ai.jobs?.[task];
  if (["queued", "running"].includes(job?.state)) return job;
  if (workRequests.has(`${currentFid()}:${task}`)) return { state: "submitting" };
  return job;
}

function busyWorkDocument(ai, task) {
  return ["submitting", "queued", "running"].includes(workDocumentJob(ai, task)?.state);
}

function workDocumentControl(ai, task, label, ready = Boolean(ai.documents?.[task])) {
  if (ai.restored && ready) return "";
  if (ai?.jobs?.[task]?.error_code === "MODEL_CONFIRM") return '<span role="status">AI 请求结果未知，请在任务中心确认是否重新请求。</span>';
  const job = workDocumentJob(ai, task);
  if (busyWorkDocument(ai, task)) {
    const status = job.state === "submitting" ? "正在提交" : job.state === "queued" ?
      (job.error ? `${job.error} 等待自动重试` : "等待 AI 处理") : (job.step || "正在连接 AI");
    return `<span class="work-ai-progress" role="status">${esc(status)}</span>`;
  }
  if (["failed", "waiting"].includes(job?.state)) return `<span class="muted" role="status">${esc(job.error || jobState[job.state])}</span>
    <button class="btn sm" onclick="generateWorkDocument('${task}', true)">重试</button>${job.error_code?.startsWith("CLI_") ? `<button class="btn sm" onclick="generateWorkDocument('${task}', true, false, true)">本次使用默认 API</button>` : ""}`;
  return `<button class="btn sm${ready ? " ghost" : ""}" onclick="generateWorkDocument('${task}', ${ready})">${ready ? "重新生成" : label}</button>`;
}

function workDocumentLoading(task) {
  const paragraphs = task === "overview" ? 1 : 3;
  return `<div class="work-ai-output" data-work-output="${task}" aria-busy="true">
    <div class="work-ai-preview" aria-hidden="true"></div>
    <div class="work-ai-skeleton" aria-hidden="true">${Array.from({ length: paragraphs }, () =>
      '<div><i></i><i></i><i></i></div>').join("")}</div></div>`;
}

function renderWorkPreview(task, preview) {
  const passage = $(`[data-doc-wait="${task}"] .doc-first-passage`);
  if (passage) {
    const paragraphs = preview?.paragraphs;
    if (!paragraphs?.length || (passage.hidden && R.waitingDocs?.get(task)?.deferred)) return;
    const markup = paragraphs.map(p => `<p>${esc(p.text)}</p>`).join("");
    if (passage.previewMarkup === markup) return;
    const anchor = transcriptAnchor();
    passage.previewMarkup = markup;
    passage.querySelector(".doc-excerpt").textContent = paragraphs[0].text;
    passage.querySelector(".doc-stream").innerHTML = markup;
    if (passage.hidden) {
      passage.hidden = false;
      if (!reduced) passage.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180 });
    }
    restoreTranscriptAnchor(anchor, $("#transcript"));
    return;
  }
  const output = $(`[data-work-output="${task}"]`);
  if (!output) return;
  const markup = task === "overview" ? (preview?.summary ? `<p>${esc(preview.summary)}</p>` : "") :
    (preview?.paragraphs || []).map(({ heading, text }) => `<section class="edited-paragraph">
      ${heading ? `<h3>${esc(heading)}</h3>` : ""}<p>${esc(text)}</p></section>`).join("");
  const target = output.querySelector(".work-ai-preview");
  if (target.previewMarkup !== markup) {
    target.innerHTML = markup;
    target.previewMarkup = markup;
    output.classList.toggle("has-preview", Boolean(markup));
  }
}

async function pollWorkDocuments() {
  if (workPollRunning || route.name !== "research" || $("#overlay.on") || getSelection()?.toString()) return;
  const id = route.arg;
  const ai = item(id)?.work_ai;
  const pending = Object.entries(ai?.jobs || {}).filter(([, job]) => ["queued", "running"].includes(job.state));
  if (!pending.length) return;
  workPollRunning = true;
  try {
    const results = await Promise.allSettled(pending.map(async ([task, job]) =>
      [task, await request(`/jobs/${job.id}`, "GET", undefined, { cache: "no-store" })]));
    const f = item(id);
    if (currentFid() !== id || f?.work_ai?.version !== ai.version) return;
    let changed = false;
    let finished = false;
    const previews = [];
    for (const result of results) {
      if (result.status !== "fulfilled") continue;
      const [task, { preview, ...job }] = result.value;
      const old = f.work_ai.jobs[task];
      if (old?.id !== job.id || !["queued", "running"].includes(old.state)) continue;
      if (job.state === "done") finished = true;
      else if (job.state !== old.state || job.step !== old.step || job.error !== old.error) {
        f.work_ai.jobs[task] = job;
        changed = true;
      }
      previews.push([task, preview]);
    }
    if (finished) await run(refreshResearchDocument);
    else if (changed) updateResearchView(f);
    if (currentFid() === id) previews.forEach(([task, preview]) => renderWorkPreview(task, preview));
  } finally {
    workPollRunning = false;
  }
}
setInterval(pollWorkDocuments, 400);

async function generateWorkDocument(task, refresh = false, automatic = false, defaultApi = false) {
  const id = currentFid();
  const f = item(id);
  const ai = f?.work_ai;
  const key = `${id}:${task}`;
  const job = ai?.jobs?.[task];
  if (!ai?.available) return;
  if (task !== "overview" && !ai.documents?.[task] && R.waitingDocs && !R.waitingDocs.has(task)) {
    R.waitingDocs.set(task, { mode: R.mode, chinese: R.chinese, version: ai.version, y: scrollY, deferred: false });
  }
  if (workRequests.has(key) || (activeWorkJob(job) && job.state !== "waiting")) return;
  if (automatic && (ai.documents?.[task] || ["failed", "waiting"].includes(job?.state))) return;
  workRequests.add(key);
  updateResearchView(f);
  try {
    await run(async () => {
      const result = job?.state === "waiting" ? await request(`/jobs/${job.id}/retry`, "POST") :
        await request(`/contents/${id}/work-ai`, "POST", { task, refresh, default_api: defaultApi });
      const latest = item(id)?.work_ai;
      if (latest?.version === ai.version) {
        latest.jobs[task] = { id: result.job_id, state: "queued" };
      }
    });
  } finally {
    workRequests.delete(key);
    if (currentFid() === id) updateResearchView(item(id));
  }
}

function currentOverview(f) {
  const analysis = f.analyses?.find((row) => row.kind === "full" && !row.agent_id);
  const overview = analysis && JSON.parse(analysis.body);
  return overview?.version && overview.version === f.work_ai?.version ? overview : null;
}

function workOverview(f) {
  R.overview = workOverviewContent(f);
  const { intro, points, count } = R.overview;
  return `<section id="work-overview" class="work-overview" data-read data-layer="ai">${intro}${count ? workPoints(points, count) : ""}</section>`;
}

function workPoints(points, count) {
  return `<div class="work-points">
    <button class="work-points-toggle" type="button" aria-controls="work-points-body" aria-expanded="${R.pointsOpen}" onclick="toggleWorkPoints(this)">
      核心观点 <span class="muted work-points-count">${count}</span>${ic("chevron")}
    </button>
    <div id="work-points-body" class="work-points-body"${R.pointsOpen ? "" : " inert"}><div class="work-points-clip"><ol>${points}</ol></div></div>
  </div>`;
}

function toggleWorkPoints(button) {
  R.pointsOpen = button.getAttribute("aria-expanded") !== "true";
  button.setAttribute("aria-expanded", R.pointsOpen);
  $("#work-points-body").inert = !R.pointsOpen;
}

function workOverviewContent(f) {
  const ai = f.work_ai || {};
  if (!ai.available) return { intro: "", points: "", count: 0 };
  const overview = currentOverview(f);
  const intro = `<header><h2>AI 摘要</h2>${workDocumentControl(ai, "overview", "生成 AI 摘要", Boolean(overview))}</header>
    ${ai.source === "description" ? '<small class="muted">基于作品简介</small>' : ""}
    ${overview ? `<p>${esc(overview.summary)}</p>` : busyWorkDocument(ai, "overview") ? workDocumentLoading("overview") : ""}`;
  const points = overview?.points || [];
  return { intro, count: points.length, points: points.map((point, i) => `<li><p>${esc(point.text)}</p>
        <details data-point="${i}"><summary>查看依据</summary>${point.explanation ? `<p>${esc(point.explanation)}</p>` : ""}${workCitation(point)}
          <button class="btn sm ghost" onclick="saveWorkPoint(${i})">存为灵感</button></details></li>`).join("") };
}

function updateWorkOverview(f) {
  const overview = $("#work-overview");
  if (!overview) return;
  const next = workOverviewContent(f);
  const disclosure = $(".work-points", overview);
  if (R.overview.intro !== next.intro) {
    for (const child of [...overview.childNodes]) {
      if (child !== disclosure) child.remove();
    }
    overview.insertAdjacentHTML("afterbegin", next.intro);
  }
  if (!next.count) disclosure?.remove();
  else if (!disclosure) overview.insertAdjacentHTML("beforeend", workPoints(next.points, next.count));
  else if (R.overview.points !== next.points) {
    const list = $("ol", disclosure);
    const expanded = new Set($$("details[open]", list).map(point => point.dataset.point));
    $(".work-points-count", disclosure).textContent = next.count;
    list.innerHTML = next.points;
    $$("details", list).forEach(point => { point.open = expanded.has(point.dataset.point); });
  }
  R.overview = next;
}

function workCitation(ref, current = true) {
  const text = `<q>${esc(ref.quote)}</q>`;
  if (!current) return `<blockquote class="work-citation">${text}<small>引用来自旧版原文</small></blockquote>`;
  if (ref.source === "description") return `<blockquote class="work-citation">${text}<small>作品简介</small></blockquote>`;
  const label = ref.source === "transcript" ? mmss(ref.start) : `正文第 ${ref.index + 1} 段`;
  const action = ref.source === "transcript" ? `seek(${Number(ref.start)})` : `jumpToWorkParagraph(${Number(ref.index)})`;
  return `<button class="work-citation" onclick="${action}">${text}<small>${label} ↗</small></button>`;
}

function jumpToWorkParagraph(index) {
  const paragraph = $(`[data-reading-track="article"] [data-i="${index}"]`);
  if (!paragraph) return;
  if (splitBelow.matches && $("#drawer.on")) closeDrawer(false);
  paragraph.scrollIntoView({ block: "center" });
  if (!reduced) paragraph.animate([{ backgroundColor: "var(--accent-soft)" }, { backgroundColor: "transparent" }], 1400);
}

async function saveWorkPoint(index) {
  const f = item(currentFid());
  const point = currentOverview(f)?.points[index];
  if (!point) return;
  pending = { fid: f.id, quote: point.quote, t: point.start, layer: "author",
    paragraph: point.source === "article" || point.source === "transcript" ? point.index : null,
    analysis_id: f.analyses.find(row => row.kind === "full" && !row.agent_id)?.id };
  if (!await openDrawer("notes", true)) return;
  $("#panelText").value = [point.text, point.explanation].filter(Boolean).join("\n\n");
  syncComposer();
  rememberDraft();
}
