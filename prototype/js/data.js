// 原型页面共用的数据接口与视图状态。
const D = { ideaTags: new Set(), feed: [], history: [], pendingSearch: null, recent: [], readingCounts: { collected: 0, pending: 0, monitor: 0, shared: 0 },
  contents: [], favoriteWorks: [], ideas: [], creators: [], authors: {}, details: {},
  shared: {}, agents: [], approvals: [], runs: [], accounts: {}, settings: {} };
const PLATFORM = { bilibili: "B站", douyin: "抖音", xhs: "小红书", x: "X", youtube: "YouTube" };
const cr = (id) => D.authors[id] || { pf: "", name: "", hue: 200 };
// The same stored X status can contain both author commentary and article
// blocks. Project only the active reader, keeping the cached article intact.
function readerDetail(id) {
  const work = D.details[id];
  if (!work?.article?.intro || route.name !== "research" || route.arg !== id ||
      new URLSearchParams(location.hash.split("?")[1]).get("part") !== "post") return work;
  return { ...work, kind: "xpost", commentary: true, title: "", body: work.article.intro, images: [], cover: null,
    description: "", article: null, is_article: false };
}
const item = (id) => readerDetail(id) || [...D.feed, ...D.history, ...(D.pendingSearch?.rows || []), ...D.contents, ...D.favoriteWorks, ...subscriptionState(subscriptionFilter).rows].find((entry) => entry.id === id);
const ideasOf = (fid) => D.ideas.filter((entry) => entry.from === fid);
const dateText = (seconds) => seconds ? new Date(seconds * 1000).toLocaleString("zh-CN") : "";
function feedTime(seconds) {
  if (!seconds) return "";
  const date = new Date(seconds * 1000);
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
}
async function loadSavedWorks(view = "assets") {
  const works = [];
  for (;;) {
    const rows = await request(`/contents?view=${view}&offset=${works.length}`);
    works.push(...rows);
    if (rows.length < 100) return works;
  }
}
const jobState = { queued: "排队中", running: "处理中", waiting: "等待处理", failed: "失败", done: "已完成" };
const jobTitle = { component: "安装组件", submit: "补全作品信息", process: "生成文稿", monitor: "检查博主", install: "启用本地转写",
  login: "账号登录", youtube_login: "YouTube 授权", analyze: "AI 整理与分析", cover: "缓存封面", gallery: "缓存小红书图集", image_text: "识别图中文字",
  local: "转写本地文件", brief: "生成简介", monitor_detail: "读取订阅作品", metrics: "更新创作数据", video: "加载视频", selection: "分析选中文字",
  work_document: "生成作品摘要或文稿", work_chat: "回答作品问题" };

let desktopProfile = "";
async function request(path, method = "GET", body, options = {}) {
  const json = body !== undefined && !(body instanceof FormData);
  const response = await fetch("/api/v1" + path, {
    method, headers: { "X-SparKeeps-Profile": desktopProfile, ...(json ? { "Content-Type": "application/json" } : {}) },
    body: json ? JSON.stringify(body) : body, ...options,
  });
  if (response.ok) return response.json();
  const result = await response.json().catch(() => null);
  if (result?.code === "PROFILE_CHANGED") location.reload();
  const error = new Error(typeof result?.detail === "string" ? result.detail : "请检查输入内容。");
  error.status = response.status;
  throw error;
}
async function run(action) {
  try { return await action(); }
  catch (error) { toast(error.message); }
}
function noteCaption(value) {
  const topics = new Set();
  const text = (value || "").replace(/[#＃]([^#＃\n]+?)\[话题\][#＃]/g, (_, topic) => {
    topics.add(topic.trim());
    return "";
  }).trim();
  return { text, topics: [...topics] };
}
function normalize(entry) {
  entry=Light.work(entry);
  D.authors[entry.id] = { pf: PLATFORM[entry.platform], name: entry.author, hue: 210, avatar: entry.author_avatar };
  const analysis = entry.analyses?.find((row) => row.kind === "full");
  const ai = analysis ? JSON.parse(analysis.body) : {};
  if (entry.shared || entry.sources?.some((source) => source.kind === "share")) {
    D.shared[entry.id] = entry.sources?.some((source) => source.agent_id) ? "由外部 Agent 投递" : "主动分享";
  }
  const originalBrief = (entry.is_article && entry.description) || entry.brief?.body || entry.description || entry.summary || entry.body || "";
  const note = entry.platform === "xhs" && entry.kind === "image";
  const brief = note ? noteCaption(originalBrief).text : originalBrief;
  const noteTopics = note ? noteCaption(entry.body || entry.summary || originalBrief).topics : [];
  return { ...entry, kind: entry.is_article ? "article" : entry.platform === "x" && ["text", "image"].includes(entry.kind) ? "xpost" : entry.kind, c: entry.id, ago: feedTime(entry.discovered), tags: entry.light?.tags || [], noteTopics, brief,
    summary: typeof ai.summary === "string" ? ai.summary : brief, points: ai.points || [], topics: ai.topics || [],
    briefModel: entry.brief?.model || null, briefLevel: entry.brief?.level || entry.level || null,
    images: entry.images || [], imageCount: entry.image_count ?? entry.images?.length ?? 0, state: entry.jobs?.some((job) => job.state === "failed") ? "fail" : "",
    analysis, duration: entry.transcript?.segments?.at(-1)?.end || 0 };
}
async function loadDetail(id, signal) {
  if (!id) return;
  const entry = await request("/contents/" + id, "GET", undefined, { signal });
  if (signal?.aborted) return;
  const detail = normalize(entry);
  const previous = D.details[id]?.reading;
  if (previous?.version > detail.reading.version) detail.reading = previous;
  else if (previous?.version === detail.reading.version) {
    detail.reading.read_at ||= previous.read_at;
    detail.reading.percent = Math.max(detail.reading.percent, previous.percent);
  }
  D.details[id] = detail;
  return detail;
}
function feedRequestPath(view, query) {
  return "/contents?" + new URLSearchParams({
    view, q: query, offset: feedState.offset,
    source: "manual",
  });
}
function pendingSearchPath() {
  return feedState.pendingQuery || feedState.offset ? feedRequestPath("today", feedState.pendingQuery) : "";
}
function filteredFeedPath() {
  if (route.name === "today" && feedState.history) return feedRequestPath(feedState.historyView, feedState.query);
  return route.name === "today" || (route.name === "research" && researchFrom() === "today") ? pendingSearchPath() : "";
}
async function loadFilteredFeed() {
  const path = filteredFeedPath();
  if (!path) return;
  const entries = await request(path);
  if (path !== filteredFeedPath()) return;
  const rows = entries.map(normalize);
  if (route.name === "today" && feedState.history) D.history = rows;
  else D.pendingSearch = { path, rows };
}
let libraryRevision = 0;
let ideaRevision = 0;
const deletingHighlights = new Set();
let overviewStatus="loading";
async function loadLibrary() {
  const revision = ++libraryRevision;
  const selection = route.name === "today" && !feedState.history ? feedList()[feedState.idx]?.id : null;
  let snapshot = ideaRevision;
  const overview = route.name === "overview";
  const light = Light.refresh();
  const [feed, contents, initialIdeas, creators, counts, recent, favoriteWorks, tags] = await Promise.all([
    request("/contents?view=today&source=manual"), request("/contents"), request("/ideas"), request("/creators"),
    request("/reading/counts"), route.name === "overview" ? loadSavedWorks("saved") : null,
    route.name === "favorites" || (route.name === "research" && researchFrom() === "favorites") ? loadSavedWorks() : null,
    request("/idea-tags"), loadFilteredFeed(), overview ? null : light,
  ]).catch(error=>{
    if (revision===libraryRevision && route.name==="overview") {
      overviewStatus="error";
      render(false);
    }
    throw error;
  });
  // A highlight can change while other route requests are still loading.
  let ideas = initialIdeas;
  while (revision === libraryRevision && snapshot !== ideaRevision) {
    snapshot = ideaRevision;
    ideas = await request("/ideas");
  }
  if (revision !== libraryRevision) return;
  const apply = () => {
    for (const tag of tags) D.ideaTags.add(tag);
    D.readingCounts = counts;
    if (recent) overviewStatus="ready";
    if (recent) D.recent = [...new Map(recent.map(row => [row.id, normalize(row)])).values()];
    D.feed = feed.map(normalize);
    if (selection) {
      const index = feedList().findIndex((entry) => entry.id === selection);
      if (index >= 0) feedState.idx = index;
    }
    D.contents = contents.map(normalize);
    if (favoriteWorks) D.favoriteWorks = favoriteWorks.map(normalize);
    D.creators = creators;
    D.ideas = ideas.filter(row => !deletingHighlights.has(row.id)).map(normalizeIdea);
  };
  apply();
  if (overview) light.then(() => {
    if (revision !== libraryRevision || snapshot !== ideaRevision || route.name !== "overview") return;
    apply();
    render(false);
  });
}
function normalizeIdea(entry) {
  entry=Light.idea(entry);
  const date = new Date(entry.created * 1000);
  return { ...entry, from: entry.content_id, t: entry.anchor?.start, star: entry.starred, adopted: !!(entry.analysis_id || entry.work_turn_id),
    tags: entry.tags || [], day: date.toLocaleDateString("zh-CN"), time: date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }) };
}
async function loadAgent() {
  const [state, jobs] = await Promise.all([request("/agents"), request("/jobs")]);
  setConnectedAgents(state);
  D.calls = state.calls;
  D.approvals = state.approvals.filter((approval) => approval.state === "pending");
  D.runs = jobs;
}
function setConnectedAgents(state) {
  D.agents = state.agents.filter((agent) => !agent.revoked);
}
async function loadSettings() {
  const [accounts, asr, llm, video, agents, reading, xApi, components] = await Promise.all([
    request("/accounts"), request("/settings/asr"), request("/settings/llm"), request("/settings/video"),
    request("/agents"), request("/settings/reading"), request("/settings/x-api"), request("/settings/components"),
  ]);
  setConnectedAgents(agents);
  D.settings = { accounts, asr, llm, video, reading, xApi, components };
}
let researchRequest = null;
let researchLoadError = null;

async function loadResearchRoute(id) {
  researchRequest?.abort();
  const controller = new AbortController();
  researchRequest = controller;
  const path = location.hash.split("?")[0];
  const isCurrent = () => !controller.signal.aborted && location.hash.split("?")[0] === path;
  // Notes and the article can load together. Library errors must not keep the reader in its loading state.
  const detail = loadDetail(id, controller.signal);
  const library = loadLibrary().catch(error => error);
  try {
    await detail;
  } catch (error) {
    if (!isCurrent()) return false;
    const missing = error.status === 404;
    if (!missing && researchDetailId === id) throw error;
    delete D.details[id];
    if (missing && workRound) {
      leaveRemovedWork(id);
      return false;
    }
    researchLoadError = { missing };
    const focused = document.activeElement;
    stopReading();
    endReaderMotion();
    render(false);
    if (focused.id === "research-retry" && !missing) $("#research-retry")?.focus();
    else if (focused === document.body || !focused.isConnected) $("#research-error-title")?.focus();
    return false;
  }
  const libraryError = await library;
  if (!isCurrent()) return false;
  if (libraryError) toast(libraryError.message);
  if (D.details[route.arg]) D.details[route.arg]=normalize(D.details[route.arg]);
  researchLoadError = null;
  return true;
}

async function changeRouteData() {
  if (route.name === "creators") {
    const key = route.arg || "";
    await Light.refresh();
    if (Light.cloudMode) return;
    await refreshSubscriptionData(key);
    if (route.name !== "creators" || key !== subscriptionFilter) return;
    await Promise.all(subscriptionState(key).rows.filter(row => openPostNotes.has(row.id)).map(row => loadPostNotes(row.id)));
  }
  if (["overview", "today", "ideas", "favorites"].includes(route.name)) await loadLibrary();
  if (["overview", "agent"].includes(route.name)) await loadAgent();
  if (route.name === "settings") await loadSettings();
  if (route.name === "data") {
    const range = dcRange;
    const accounts = await request("/own/overview?days=" + range + "&performance=true");
    if (route.name === "data" && dcRange === range) D.accounts = accounts;
  }
}
function liveView() {
  if (route.name === "overview") return JSON.stringify([overviewStatus,D.recent.map(({id,saved_at,title,cover}) => [id,saved_at,title,cover]), D.ideas, D.creators.length, D.approvals.length, Light.creatorCount, Light.data?.review, Light.data?.reviewIds]);
  if (route.name === "agent") return JSON.stringify([D.agents, D.approvals, D.runs]);
  if (route.name === "today") return JSON.stringify([todayFeed(), D.readingCounts, D.creators, Light.creatorCount]);
  return "";
}
async function refreshPage(force = true, beforeRender) {
  const previous = route.name + route.arg;
  const before = force ? "" : liveView();
  const retryFocused = document.activeElement.id === "research-retry";
  if (route.name === "research") {
    if (!await loadResearchRoute(route.arg)) return;
  } else await changeRouteData();
  if (readerMotion?.done) await readerMotion.done;
  if (previous !== route.name + route.arg || (!force && before === liveView() && !(route.name === "overview" && home.today !== homeDate(new Date())))) return;
  if (route.name === "today" && feedChangingView && !beforeRender) return;
  if (beforeRender && !(await beforeRender())) return;
  if (previous !== route.name + route.arg) return;
  const focused = document.activeElement;
  if (route.name === "research" && researchDetailId === route.arg) {
    updateResearchView(item(route.arg));
    if (researchFrom() === "favorites") updateResearchQueue();
    if (!focused.isConnected && document.activeElement === document.body) focusControl(focused);
    return;
  }
  const search = $(".browse-search");
  const focusedSearchControl = search?.contains(document.activeElement) ? document.activeElement : null;
  render(false);
  if (route.name === "research") {
    const reader = $("#reader");
    if (reader && retryFocused && document.activeElement === document.body) {
      reader.tabIndex = -1;
      reader.focus({ preventScroll: true });
    }
  }
  if (search) $(".browse-search")?.replaceWith(search);
  focusedSearchControl?.focus({ preventScroll: true });
  restoreWorkPosition();
  if (!focused.isConnected && document.activeElement === document.body) focusControl(focused);
  return true;
}
async function retryJob(id) {
  await run(async () => { const result = await request("/jobs/" + id + "/retry", "POST"); followJob(result.job_id, refreshPage); await refreshPage(); toast("已排队"); });
}
const loadingResearchVideos = new Set();

async function loadResearchVideo(id, fromTranscript = false) {
  if (loadingResearchVideos.has(id)) return;
  loadingResearchVideos.add(id);
  R.floatDismissed = false;
  await run(async () => {
    const { job_id } = await request("/contents/" + id + "/video", "POST");
    toast("正在获取视频");
    await refreshPage();
    await followJob(job_id, async (job) => {
      if (route.name !== "research" || route.arg !== id) return;
      await refreshPage();
      if (route.name !== "research" || route.arg !== id) return;
      if (job.error) {
        R.seek = null;
        toast(job.error);
      } else if (!R.floatDismissed) resumeResearchVideo();
    }, null, { promptForComponents: !fromTranscript });
  });
  loadingResearchVideos.delete(id);
}

async function contentAction(id, action, button) {
  if (action === "video") return loadResearchVideo(id);
  await run(async () => {
    const f = item(id);
    if (action === "favorite") {
      if (button?.disabled) return;
      if (button) button.disabled = true;
      try {
        const result = await request("/contents/" + id, "PATCH", { favorite: !f.favorite });
        f.favorite = result.favorite;
        if (!result.favorite && workRound?.from === "favorites") leaveRemovedWork(id);
        for (const state of subscriptions.values()) {
          const cached = state.rows.find(row => row.id === id);
          if (cached) cached.favorite = result.favorite;
        }
        const post = button?.closest(".stream-post");
        if (post?.querySelector(".post-comments") && button.isConnected) {
          button.setAttribute("aria-pressed", result.favorite);
          button.innerHTML = ic(result.favorite ? "bookmarkOn" : "bookmark") + (result.favorite ? "已收藏" : "收藏");
          // Reload list data, keeping the active post mounted while it still belongs here.
          await refreshPage(true, () => !button.isConnected || route.name === "favorites" && !result.favorite);
        } else {
          await refreshPage();
        }
        toast(result.favorite ? "已收藏作品" : "已取消收藏作品");
      } finally { if (button) button.disabled = false; }
      return;
    } else {
      const result = await request("/contents/" + id + "/" + action, "POST");
      if (result.job_id) followJob(result.job_id, () => refreshPage());
      toast(({ transcribe: "转写已排队" })[action]);
    }
    await refreshPage();
  });
}

function followJob(id, finish, update, { promptForComponents = true } = {}) {
  return run(async () => {
    let job;
    for (;;) {
      job = await request("/jobs/" + id);
      if (job.state === "waiting" && (job.error_code?.startsWith("COMPONENT_") || job.error_code === "ASR_NOT_CONFIGURED")) {
        if (captureWaits(job)) {
          await refreshActiveJobs();
          if (promptForComponents && !S.get("browser-later",false)) await paintCapture(true);
          break;
        }
        if (!promptForComponents) {
          job = { ...job, error: "播放原片需要浏览器组件。可点击视频播放按钮安装后继续。" };
          break;
        }
        if (await resumeComponentJob(job, update)) continue;
      }
      if (!["queued", "running"].includes(job.state)) break;
      await update?.(job);
      await sleep(1500);
    }
    await finish?.(job);
  });
}

const componentGroups = {capture: ["driver", "browser"], asr: ["asr"]};
const componentPrompts = new Map();
const pendingComponent = task => ["queued", "running"].includes(task?.state);
const componentDownloadSize = items => items.reduce((sum, item) =>
  sum + (item.installed ? 0 : Math.max(0, item.bytes - item.downloaded)), 0);
const componentSize = bytes => bytes >= 1e9 ? (bytes / 1e9).toFixed(2) + " GB" : (bytes / 1048576).toFixed(1) + " MiB";
const captureGroup = group => group === "driver" ? "capture" : group;
const startComponent = (group, model, options = {}) => model ?
  request("/settings/asr/install", "POST", {model, ...options}) :
  request("/components/" + captureGroup(group) + "/install", "POST");

function planComponent(group, preferred, withModel = group === "asr") {
  group = captureGroup(group);
  const key = [group, preferred, withModel].join(":");
  if (!componentPrompts.has(key)) {
    componentPrompts.set(key, prepareComponent(group, preferred, withModel)
      .finally(() => componentPrompts.delete(key)));
  }
  return componentPrompts.get(key);
}

async function prepareComponent(group, preferred, withModel) {
  const [inventory, speech] = await Promise.all([
    request("/settings/components"), group === "asr" ? request("/settings/asr") : null,
  ]);
  const parts = componentGroups[group].map(key => inventory.runtimes[key]).filter(Boolean);
  const models = withModel ? speech.models : [];
  const selected = preferred || speech?.ready || models.find(model => model.installed)?.name || "small";
  const model = models.find(item => item.name === selected);
  if (parts.some(item => item.state === "incompatible") ||
      (speech && (!speech.supported || !speech.ffmpeg || (!parts.length && !speech.engine)))) {
    throw new Error(group === "asr" ? "这台设备缺少本地转写所需的芯片或运行环境。" : "浏览器组件与当前应用或系统不兼容。");
  }
  if (pendingComponent(inventory.tasks[model?.name || group]) ||
      (parts.every(item => item.installed) && (!model || model.installed))) {
    return {model: model?.name, allowDownload: false};
  }
  const dialog = document.createElement("dialog");
  dialog.className = group === "asr" ? "component-prompt" : "component-prompt capture-prompt";
  dialog.setAttribute("aria-labelledby", "component-prompt-title");
  dialog.innerHTML = `<form method="dialog"><h3 id="component-prompt-title">${preferred ? "下载并使用 Whisper " + esc(preferred) : group === "asr" ? "启用本地转写" : "下载浏览器组件"}</h3>
    <p>${group === "asr" ? "语音识别引擎和模型保存在这台 Mac，可离线转写音视频。" : "浏览器和驱动供各平台共用，登录状态各自保留。"}</p>
    ${models.length && !preferred ? '<label>转写模型 <select></select></label>' : ""}
    <p class="muted" role="status"></p><button class="btn" value="later">暂不</button>
    <button class="btn primary" value="install">下载并继续</button></form>`;
  const select = dialog.querySelector("select");
  if (select) {
    for (const item of models) select.add(new Option(`Whisper ${item.name} · ${item.installed ? "已就绪" : componentSize(item.bytes)}`, item.name));
    select.value = selected;
  }
  const selectedModel = () => models.find(item => item.name === (select?.value || preferred));
  function size() {
    const choice = selectedModel();
    const items = choice ? [...parts, choice] : parts;
    const ready = items.every(item => item.installed);
    const bytes = componentDownloadSize(items);
    dialog.querySelector("[role=status]").textContent = ready ? "可使用已有组件" : bytes ? "预计还需下载 " + componentSize(bytes) : "补全或校验已有文件";
    dialog.querySelector('[value="install"]').textContent = bytes ? (withModel ? "下载并使用" : "下载并继续") : "继续";
  }
  size();
  if (select) select.onchange = size;
  document.body.append(dialog);
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener("close", () => {
    const chosen = selectedModel();
    const approval = dialog.returnValue === "install" && {
      model: chosen?.name,
      allowDownload: parts.some(item => !item.installed) || Boolean(chosen && !chosen.installed),
    };
    dialog.remove();
    resolve(approval);
  }, {once:true}));
}

async function resumeComponentJob(job, update) {
  const needsModel = job.error_code === "ASR_NOT_CONFIGURED";
  const group = needsModel ? "asr" : job.error_code.slice(10).toLowerCase();
  const plan = await planComponent(group, undefined, needsModel);
  if (!plan) return false;
  const parts = await request("/components");
  if (!needsModel && Object.keys(parts).length) {
    const download = await startComponent(group);
    for (;;) {
      const task = await request("/jobs/" + download.job_id);
      if (task.state === "done") break;
      if (task.state === "failed") { toast(task.error); return false; }
      if (update) await update(task);
      await sleep(700);
    }
  }
  if (needsModel) {
    const model = await startComponent("asr", plan.model, {allow_download:plan.allowDownload});
    for (;;) {
      const task = await request("/jobs/" + model.job_id);
      if (task.state === "done") break;
      if (task.state === "failed") { toast(task.error); return false; }
      await update?.(task);
      await sleep(1000);
    }
  }
  const original = await request("/jobs/" + job.id);
  if (original.state === "waiting" && original.error_code === job.error_code) {
    await request("/jobs/" + job.id + "/retry", "POST");
  }
  return true;
}
