// Dismissals belong to this device. They never delete a work or change queue state.
const taskPanel = $("#task-center");
const taskList = $("#active-job-list");
const taskBusy = new Set();
let completedTasks = [];
let taskHistoryVersion = 0;
let taskFinishedTimer;
let taskNoticeTimer;

// Desktop WebViews on older macOS versions may lack the Popover API.
// Keep the surface visible during exit even on WebViews without overlay transitions.
const nativeTaskPopover = typeof taskPanel.showPopover === "function" && CSS.supports("overlay", "auto");
function taskCenterOpen() {
  return nativeTaskPopover ? taskPanel.matches(":popover-open") : taskPanel.classList.contains("task-open");
}
function closeTaskCenter() {
  if (nativeTaskPopover) taskPanel.hidePopover();
  else {
    taskPanel.classList.remove("task-open");
    $("#task-summary")?.setAttribute("aria-expanded","false");
  }
}
if (!nativeTaskPopover) {
  taskPanel.removeAttribute("popover");
  taskPanel.classList.add("task-layer");
  document.addEventListener("click", event => {
    if (event.target.closest("#task-summary")) {
      if (taskCenterOpen()) return closeTaskCenter();
      taskPanel.classList.add("task-open");
      taskCenterChanged(true);
      $("header button",taskPanel).focus({preventScroll:true});
    } else if (!taskPanel.contains(event.target) || event.target.closest("#task-center header button")) {
      closeTaskCenter();
    }
  });
}

function openTaskList() {
  if (!taskCenterOpen()) $("#task-summary")?.click();
}

function taskNotice(text) {
  clearTimeout(taskNoticeTimer);
  $("#task-notice").textContent = text;
  taskNoticeTimer = setTimeout(() => { $("#task-notice").textContent = ""; }, 4000);
}

// Reserve room for later disclosures without moving the top edge.
let taskPanelTop;
function positionTaskCenter(reset = false) {
  const rect = $("#task-summary").getBoundingClientRect();
  taskPanel.style.left = Math.max(8, Math.min(rect.right + 12, innerWidth - taskPanel.offsetWidth - 8)) + "px";
  const limit = Math.min(660, innerHeight - 16);
  if (reset || taskPanelTop == null) {
    taskPanel.style.maxHeight = limit + "px";
    taskPanelTop = Math.max(8, Math.min(innerHeight - taskPanel.offsetHeight - 8, rect.bottom - taskPanel.offsetHeight));
  }
  const top = taskPanelTop;
  taskPanel.style.maxHeight = Math.min(limit, innerHeight - top - 8) + "px";
  taskPanel.style.top = top + "px";
  const anchor = Math.max(0, Math.min(taskPanel.offsetHeight, rect.top + rect.height / 2 - top));
  taskPanel.style.transformOrigin = `left ${anchor}px`;
}

async function loadTaskHistory() {
  const version = ++taskHistoryVersion;
  try {
    const rows = await request("/jobs/recent", "GET", undefined, {cache: "no-store"});
    if (version !== taskHistoryVersion) return;
    completedTasks = rows;
    paintActiveJobs();
  } catch {
    if (taskCenterOpen()) taskNotice("暂时无法读取最近完成的任务");
  }
}

taskPanel.addEventListener("keydown", event => event.stopPropagation());
taskPanel.addEventListener("toggle", event => {
  if (event.target === taskPanel) taskCenterChanged(event.newState === "open");
});
function taskCenterChanged(open) {
  $("#task-summary").setAttribute("aria-expanded", String(open));
  taskPages.clear();
  if (!open) { finishing.clear(); taskList.rendered = null; return; }
  taskSelected = null;
  taskList.replaceChildren();
  taskList.rendered = null;
  taskList.scrollTop = 0;
  paintActiveJobs();
  positionTaskCenter(true);
  loadTaskHistory();
  refreshActiveJobs();
}
const taskResize = new ResizeObserver(() => {
  if (taskCenterOpen()) positionTaskCenter();
});
taskResize.observe(taskPanel);
taskResize.observe($("#rail"));
window.addEventListener("resize", () => {
  if (taskCenterOpen()) positionTaskCenter(true);
});
window.addEventListener("hashchange", () => closeTaskCenter());
document.addEventListener("keydown", event => {
  if (!taskCenterOpen()) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeTaskCenter();
    $("#task-summary").focus({preventScroll: true});
  }
  if (event.key === "Escape") event.stopPropagation();
}, true);

function updateTaskSnapshot(previous) {
  // Warm the first disclosure before measuring the anchored panel.
  if (!taskHistoryVersion) loadTaskHistory();
  const ended = previous.filter(job => ["running","queued"].includes(job.state) &&
    !activeJobs.some(next => next.id === job.id));
  if (!ended.length) return;
  for (const job of ended) finishing.set(job.id, {job, index:previous.indexOf(job)});
  loadTaskHistory().then(() => {
    for (const job of ended) {
      const entry = finishing.get(job.id);
      if (!entry) continue;
      if (!completedTasks.some(done => done.id === job.id) || !taskCenterOpen() || taskMotionPreference.matches) {
        finishing.delete(job.id);
        continue;
      }
      entry.checked = true;
      setTimeout(function regroup() {
        if (finishing.get(job.id) !== entry) return;
        entry.ready = true;
        // Background WebViews can change activeElement without firing focusout.
        if (taskCenterOpen() && !taskMotionPreference.matches && heldTask(job.id))
          return setTimeout(regroup, 150);
        paintActiveJobs();
      }, 1000);
    }
    paintActiveJobs();
    if (!ended.some(job => completedTasks.some(done => done.id === job.id))) return;
    clearTimeout(taskFinishedTimer);
    taskFinishedTimer = setTimeout(() => { taskFinishedTimer = null; paintActiveJobs(); }, 2600);
    paintActiveJobs();
  });
}

function taskFailure(job) {
  if (job.kind === "cover" && job.error_code === "CONTENT_UNAVAILABLE")
    return ["未能读取封面，作品已保留。请稍后重试。", "retry", "重试封面"];
  if (job.error_code === "DOCUMENT_PROTECTED") return ["已有标注或配套译文，已保留现有文稿。", null];
  if (job.error_code === "PROFILE_INTERRUPTED") return ["账户已切换，任务已停止。请先核对处理结果。", "retry", "重新尝试"];
  if (job.error_code === "MODEL_CONFIRM") return ["上次 AI 请求结果未知，可能已计费。请先核对模型用量。", "retry", "确认重新请求（可能再次计费）"];
  if (job.error_code === "COMPONENT_MISSING") return ["缺少采集浏览器或驱动，请补齐组件后重试。", "components", "检查组件"];
  if (job.error_code === "COMPONENT_SIGNATURE") return ["组件未通过安全校验，已停止使用。请检查应用和组件。", "components", "检查组件"];
  if (job.error_code === "COMPONENT_CAPTURE_DAMAGED") return ["采集组件未通过完整性校验，重新安装后会自动继续。", "capture", "查看组件"];
  if (captureWaits(job)) return ["需要采集浏览器和驱动，安装后会自动继续。", "capture", "查看组件"];
  const code = job.error_code || "";
  if (code === "NO_SPEECH") return ["已取得音频，未识别到可用人声。", null];
  if (job.wait_account || ["LOGIN_REQUIRED","CHALLENGE","CREDENTIAL_MISSING"].includes(code))
    return ["请登录对应平台或完成验证。", "accounts", "前往账号连接"];
  if (job.kind === "process") {
    const audioStep = ["读取缓存音轨", "获取音轨", "获取独立音轨", "获取视频以提取音轨", "从视频提取音轨"].includes(job.step);
    if (["PLATFORM_DENIED","YTDLP_DENIED","PLATFORM_VERIFICATION","DOWNLOAD_RESTRICTED"].includes(code))
      return [audioStep ? "已收录作品，但未能从平台取得音频。" : "未能从平台读取文稿所需的素材。", "original", "打开原链接"];
    if (["ASR_FAILED","ASR_TIMING","ASR_TIMEOUT","INVALID_TRANSCRIPT"].includes(code) ||
        (job.step === "本地转写" && ["AUDIO_DECODE","TASK_FAILED"].includes(code)))
      return ["已取得音频，但本地转写失败。", "retry", "重试转写"];
    if (["AUDIO_DECODE","AUDIO_EXTRACT_FAILED","VIDEO_DOWNLOAD_FAILED","MEDIA_UNAVAILABLE","MEDIA_LIMIT"].includes(code))
      return ["已收录作品，但未能取得可用于转写的音频。", "retry", "重试转写"];
  }
  if (["PLATFORM_DENIED","YTDLP_DENIED","PLATFORM_VERIFICATION","ACCESS_UNCONFIRMED"].includes(code))
    return [code.endsWith("DENIED") ? "平台限制了访问，可稍后手动重试或到原站查看。" : "暂时无法读取作品，请到原站确认。", "original", "打开原链接"];
  if (code === "DISK_FULL") return ["本机空间不足，请清理视频缓存。", "video", "管理存储"];
  if (["ASR_NOT_CONFIGURED","ASR_REQUIREMENTS"].includes(code) || ["install","component","local"].includes(job.kind) || code.startsWith("COMPONENT_"))
    return [code === "ASR_NOT_CONFIGURED" ? "需要配置语音识别引擎和转写模型。" : "请在本机组件中检查配置并重试。", "components", "检查组件"];
  if (code.startsWith("LLM_")) return ["AI 暂时无法完成整理，请检查模型连接。", "models", "检查 AI 设置"];
  let reason = "这次处理未完成，请稍后再试。";
  if (code === "CONTENT_UNAVAILABLE" || code === "MEDIA_UNAVAILABLE")
    reason = job.kind === "process" ? "暂时无法获取视频，文稿未生成。" : "暂时无法获取作品内容。";
  if (/TIMEOUT|NETWORK/.test(code)) reason = "网络连接超时，请稍后重试。";
  if (code.includes("RATE_LIMIT")) reason = "访问过于频繁，请稍后重试。";
  return [reason, "retry", "重新尝试"];
}

function taskControl(action, label, disabled = false) {
  return `<button class="btn sm" type="button" data-action="${action}"${disabled ? " disabled" : ""}>${label}</button>`;
}

function taskRow(job, group) {
  const title = /[\p{L}\p{N}]/u.test(job.title || "") ? job.title :
    [PLATFORM[job.platform], job.kind === "install" && job.model ? "Whisper " + job.model :
      jobTitle[job.kind] || (job.kind === "sync" ? "同步作品" : "后台处理")].filter(Boolean).join(" · ");
  const action = job.kind === "video" ? "下载视频" : jobTitle[job.kind];
  const auto = ["cover","monitor_detail","analyze"].includes(job.kind) || (job.kind === "monitor" && !job.manual) || job.manual === 0;
  const meta = [PLATFORM[job.platform], action !== title && action, auto ? "自动" : job.manual ? "手动" : "",
    feedTime(job.created), job.content_id && group === "attention" && (job.favorite ? "已收藏" : "已收录")].filter(Boolean);
  const cid = job.content_id && encodeURIComponent(job.content_id);
  const cover = cid ? `<img loading="lazy" alt="" src="/api/v1/contents/${cid}/cover" onerror="this.remove()">` : "";
  const tone = job.checked || group === "done" ? "done" : job.state === "failed" ? "failed" : group;
  const phase = job.error_code === "NO_SPEECH" ? "未识别到人声" : job.checked ? "✓ 已完成" : group === "running" ? job.step || "正在处理" :
    group === "queued" ? job.error_code ? "等待自动重试" : "排队中" :
    tone === "failed" ? "失败" : group === "done" ? "✓ 已完成" : "需处理";
  const percent = taskPercent(job);
  const subtitle = meta.filter(m => m !== phase && !title.includes(m)).slice(0,2);
  if (job.related?.length) subtitle.unshift((job.related.length + 1) + " 个步骤");
  const heading = `<span class="task-art">${ic(group === "done" ? "checkCircle" : "layers")}${cover}</span>
    <span class="task-name"><strong>${esc(title)}</strong><small><em>${esc(phase)}${percent == null ? "" : " " + percent + "%"}</em>${subtitle.length ? " · " + esc(subtitle.join(" · ")) : ""}</small></span>`;
  const link = cid ? `<a class="task-work" href="#/research/${cid}">${heading}</a>` : `<div class="task-work">${heading}</div>`;
  const outcome = job.outcome && transcriptOutcome(job.outcome);
  let info = group === "done" && outcome ? `<p>${esc(outcome)}</p>` : "", controls = "";
  if (["attention","ignored"].includes(group)) {
    const [reason, target, label] = taskFailure(job);
    info = `<p>${esc(reason)}</p>`;
    const retrying = taskBusy.has(job.id);
    if (target === "original") {
      if (job.kind === "process") controls = taskControl("retry", retrying ? "正在提交…" : "重试转写", retrying);
      if (/^https?:\/\//i.test(job.url))
        controls += `<a class="btn sm" href="${esc(job.url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    } else if (target === "retry") controls = taskControl(target, retrying ? "正在提交…" : label, retrying);
    else if (target === "capture") controls = taskControl(target, label);
    else if (target) controls = `<a class="btn sm" href="#/settings?section=${target}">${label}</a>`;
    controls += group === "ignored" ? taskControl("restore","恢复提醒") : taskControl("ignore","忽略");
  } else if (group === "running" || group === "queued") {
    info = percent == null ? "" : `<div class="task-track"><i style="width:${percent}%"></i></div>`;
    if (job.checked) controls = "";
    else if (job.can_cancel) controls = taskControl("cancel","取消排队");
    if (!job.checked && group === "running" && job.kind === "video" && cid) controls = taskControl("stop","取消下载");
  } else if (job.kind === "local") controls = taskControl("result","查看文稿");
  else if (["component","install"].includes(job.kind)) controls = '<a class="btn sm" href="#/settings?section=components">查看组件</a>';
  else if (job.kind === "metrics") controls = '<a class="btn sm" href="#/data">查看数据</a>';
  else if (job.kind === "monitor") controls = '<a class="btn sm" href="#/creators">查看博主</a>';
  const steps = job.related || [];
  const more = `<details class="task-more"><summary aria-label="查看任务详情">${ic("more")}</summary>
    <div class="task-fold"><div>${esc(action || "后台任务")} · ${esc(dateText(job.created))}${job.step ? "<br>" + esc(job.step) : ""}
      ${job.error ? "<br>" + esc(job.error) : ""} ${esc([job.first_error, job.error_code].filter(Boolean).join(" → "))}
      ${["done","ignored","attention"].includes(group) ? taskControl("remove","移除记录") : ""}</div>${steps.map(step => taskRow(step,step.group)).join("")}</div></details>`;
  return `<article data-tone="${tone}" data-job="${esc(job.id)}">${link}<div class="task-body">${info}<div class="task-actions"><div class="task-buttons">${controls}</div>${more}</div></div></article>`;
}

const finishing = new Map();
const taskCounts = document.createElement("div");
taskCounts.id = "task-counts";
taskPanel.querySelector("header").after(taskCounts);
function heldTask(id) {
  return taskList.querySelector(`[data-job="${CSS.escape(id)}"]`)?.matches(":hover,:focus-within");
}

function taskPercent(job) {
  if (job.state !== "running" || job.checked || !(job.total > 0) ||
      !Number.isFinite(job.downloaded) || job.downloaded < 0) return null;
  return Math.min(100, Math.floor(job.downloaded * 100 / job.total));
}

const taskTabs = {attention:"需处理", running:"进行中", done:"已完成"};
const taskPages = new Map();
let taskSelected, taskFade;
taskCounts.setAttribute("role","tablist");
taskCounts.setAttribute("aria-label","任务状态");
taskList.setAttribute("role","tabpanel");
taskList.tabIndex = 0;
taskCounts.innerHTML = Object.entries(taskTabs).map(([key,label]) =>
  `<button type="button" role="tab" id="task-tab-${key}" data-tone="${key}" aria-controls="active-job-list">${label} <span>0</span></button>`
).join("");

function selectTaskTab(key) {
  if (key === taskSelected) return;
  // Keep each page's controls, disclosures and scroll offset for this opening.
  const page = {scroll:taskList.scrollTop, html:taskList.rendered, nodes:[...taskList.childNodes]};
  taskPages.set(taskSelected,page);
  const next = taskPages.get(key);
  taskPages.delete(key);
  taskSelected = key;
  taskList.replaceChildren(...(next?.nodes || []));
  taskList.rendered = next?.html;
  taskList.scrollTop = next?.scroll || 0;
  paintActiveJobs();
  taskFade?.cancel();
  if (!taskMotionPreference.matches && taskList.animate)
    taskFade = taskList.animate([{opacity:.6},{opacity:1}],{duration:140,easing:"ease-out"});
}
taskCounts.addEventListener("click", event => {
  const tab = event.target.closest("button");
  if (!tab) return;
  tab.focus({preventScroll:true});
  selectTaskTab(tab.dataset.tone);
});
taskCounts.addEventListener("keydown", event => {
  const tabs = [...taskCounts.children];
  const index = tabs.indexOf(event.target);
  const target = {ArrowLeft:(index+2)%3, ArrowRight:(index+1)%3, Home:0, End:2}[event.key];
  if (target == null) return;
  event.preventDefault();
  selectTaskTab(tabs[target].dataset.tone);
  tabs[target].focus({preventScroll:true});
});

// The session counters overlap. Keep each recovery path once, outside job history.
let syncRows=[];
function updateSyncTasks(p) {
  if(syncRows.length&&syncRows[0].owner!==p.accountId)taskPages.clear();
  syncRows=[];
  if (p.accountId && p.enabled) {
    const h=p.history || {}, images=p.images || {};
    const add=(id,title,reason,label,target="sync",waiting=false)=>{
      syncRows.push({id:"cloud-"+id,title,reason,label,target,related:[],syncNotice:true,owner:p.accountId,
        group:waiting?"running":"attention",state:waiting?"queued":"failed"});
    };
    const reviews=p.reviews?.length || 0;
    const issues=Math.max(0,(p.issues||0)-(images.failed||0));
    const pending=Math.max(0,(p.pending||0)-(images.pending||0)-Math.max(issues,p.legacyPending||0));
    const pause=p.offline || p.syncFailure==="offline"?"连接中断，联网后可重试":
      ({interrupted:"上次同步中断",unavailable:"同步服务暂不可用",failed:"上次同步失败"})[p.syncFailure];
    if(reviews)add("reviews","本机修改未上传",reviews+" 条修改对应的云端内容已删除，请选择如何保留。","查看修改","resolve");
    if(p.incomplete?.length)add("docs","文稿未完整同步",p.incomplete.length+" 篇 · "+p.incomplete[0].reason,"查看文稿原因","documents");
    if(h.renew)add("scope","同步范围已变化","需重新确认允许上传的本机资料。","核对范围","authorize");
    if(h.review>reviews)add("history","资料待核对",(h.review-reviews)+" 项本机资料暂未合并，请核对同步范围。","查看同步设置");
    if(h.missing)add("missing","图片缓存缺失",h.missing+" 张图片在本机不可用，补齐缓存后再同步。","查看同步设置");
    if(images.failed){
      const reasons=[];
      if(images.limited)reasons.push(images.limited+" 张因图片额度限制暂缓");
      if(images.failed>images.limited)reasons.push((images.failed-images.limited)+" 张上传被拒绝");
      add("images","图片未上传",reasons.join("，")+"。请检查后重试。","查看重试选项","images");
    }
    if(issues||p.legacyPending)add("issues","同步修改待核对",
      [issues&&issues+" 项异常",p.legacyPending&&p.legacyPending+" 项旧版修改需核对"].filter(Boolean).join(" · "),"核对同步设置",issues?"compare":"sync");
    const queue=[pending&&pending+" 条修改",images.pending>(images.failed||0)&&(images.pending-(images.failed||0))+" 张图片",h.waiting&&"本机历史资料",p.catchup&&"计划补同步"].filter(Boolean);
    if(pause||queue.length||(!syncRows.length&&p.syncFailure)){
      const full=p.limit!=null&&p.used>=p.limit&&pending>0;
      const waiting=!pause&&!full&&p.automatic&&queue.length>0;
      const reason=pause||(full?"云端额度已满，新增作品和观点暂缓":!queue.length?"上次同步未完成":waiting?"等待自动同步":"自动同步已关闭，需手动同步");
      add("pending",waiting?"待同步":pause||full?"同步暂缓":"同步待处理",[reason,...queue].join(" · "),"查看同步设置","sync",waiting);
    }
  }
  paintActiveJobs();
}

function syncTaskRow(row){
  return `<article data-tone="${row.group}" data-job="${row.id}"><div class="task-work">
    <span class="task-art">${ic("refresh")}</span><span class="task-name"><strong>${esc(row.title)}</strong>
    <small><em>云同步</em></small></span></div><div class="task-body"><p>${esc(row.reason)}</p>
    <div class="task-actions"><div class="task-buttons">${taskControl("cloud",row.label)}</div></div></div></article>`;
}

async function inspectSyncTask(id){
  const row=syncRows.find(r=>r.id===id);
  if(!row)return;
  closeTaskCenter();
  await CloudAccount.open(true);
  if(!syncRows.some(r=>r.owner===row.owner&&r.id===id))return;
  const dialog=document.querySelector("#sk-profile[open]");
  if(!dialog)return;
  const options=dialog.querySelector(".acOptions");
  if(options)options.open=true;
  const target=row.target==="documents"?dialog.querySelector(".documents"):dialog.querySelector('[data-act="'+row.target+'"]');
  if(row.target==="resolve"&&target&&!target.hidden)return target.click();
  const el=target&&!target.hidden?target:dialog.querySelector(".alert:not([hidden]) .resolve:not([hidden])")||dialog.querySelector("[data-act=sync]");
  el?.focus({preventScroll:true});
  el?.scrollIntoView({block:"center"});
}

function taskPageHTML(groups) {
  const items = groups[taskSelected];
  const empty = {attention:"暂无需处理的任务",running:"暂无进行中的任务",done:"暂无已完成的任务"};
  let html = items.map(job => job.syncNotice ? syncTaskRow(job) : taskRow(job,job.group)).join("") ||
    `<p class="task-empty">${Object.keys(taskTabs).some(key => groups[key].length) ? empty[taskSelected] : "暂无任务"}</p>`;
  if (taskSelected === "done" && items.length)
    html += `<details data-extra="clear"><summary>更多</summary><div class="task-fold">${taskControl("clear","清除已完成")}</div></details>`;
  if (taskSelected === "attention" && groups.ignored.length)
    html += `<details data-extra="ignored"><summary>管理已忽略的任务（${groups.ignored.length}）</summary><div class="task-fold">${groups.ignored.map(job => taskRow(job,"ignored")).join("")}</div></details>`;
  return html;
}

function taskGroups() {
  const prefs = S.get("task-visibility", {});
  const groups = {attention:[],running:[],ignored:[],done:[]};
  const live = [...activeJobs];
  for (const [id,item] of finishing) {
    if (!taskCenterOpen() || taskMotionPreference.matches || live.some(j => j.id === id) ||
        (item.ready && !heldTask(id))) finishing.delete(id);
    else live.splice(item.index,0,{...item.job, checked:item.checked});
  }
  // Only combine complementary automatic steps. Each step retains its own controls.
  const chains = new Map();
  for (const job of [...live,...completedTasks.filter(j => !finishing.has(j.id))]) {
    const state = job.state;
    const pending = ["running","queued"].includes(state);
    if (!pending && prefs[job.id] === "remove") continue;
    const group = pending ? state : prefs[job.id] === "ignore" ? "ignored" :
      state === "done" || job.error_code === "NO_SPEECH" ? "done" : "attention";
    const bucket = group === "queued" ? "running" : group;
    const row = {...job,group,related:[]};
    const family = ["analyze","work_document"].includes(job.kind) ? "ai" :
      ["submit","process","cover","gallery"].includes(job.kind) ? "capture" : null;
    if (family && job.content_id && !job.manual && bucket !== "ignored") {
      const key = [bucket,job.content_id,family,bucket === "attention" ? job.error_code : ""].join("/");
      const parent = chains.get(key);
      if (parent && parent.kind !== job.kind && !parent.related.some(step => step.kind === job.kind)) {
        parent.related.push(row);
        continue;
      }
      chains.set(key,row);
    }
    groups[bucket].push(row);
  }
  for(const row of syncRows)groups[row.group].push(row);
  return groups;
}

function paintActiveJobs() {
  const groups = taskGroups();
  const count = groups.attention.length;
  const pending = groups.running.length;
  const trigger = $("#task-summary");
  if (trigger) {
    const processing=groups.running.some(row=>!row.syncNotice);
    const state = count ? "attention" : processing ? "busy" : taskFinishedTimer ? "finished" : "idle";
    if (trigger.dataset.state !== state || trigger.hasAttribute("data-busy") !== processing) {
      trigger.dataset.state = state;
      trigger.toggleAttribute("data-busy", processing);
      $(".task-symbol",trigger).innerHTML = ic(state === "finished" ? "checkCircle" : processing ? "refresh" : "list");
    }
    const badge = $("b",trigger);
    badge.hidden = !count;
    badge.textContent = count > 99 ? "99+" : String(count);
    // A grouped row may still represent several independent progress values.
    const single = pending === 1 && !groups.running[0].related.length;
    const percent = single ? taskPercent(groups.running[0]) : null;
    const display = percent == null ? "" : percent + "%";
    $(".lbl",trigger).textContent = pending ? "任务中心 " + (display || pending) : "任务中心";
    trigger.title = "任务中心" + (count ? `，${count} 项需要处理` : "") +
      (pending ? `，${pending} 项进行中或排队中` : "") + (display ? "，进度 " + display : "");
    trigger.setAttribute("aria-label",trigger.title);
  }
  if (!taskCenterOpen()) return;
  if (!taskSelected) taskSelected = count ? "attention" : pending ? "running" : "done";
  for (const tab of taskCounts.children) {
    const key = tab.dataset.tone;
    const selected = key === taskSelected;
    tab.tabIndex = selected ? 0 : -1;
    tab.setAttribute("aria-selected",String(selected));
    const value = String(groups[key].length);
    if (tab.lastElementChild.textContent !== value) tab.lastElementChild.textContent = value;
  }
  taskCounts.style.setProperty("--tab-index",Object.keys(taskTabs).indexOf(taskSelected));
  taskList.setAttribute("aria-labelledby","task-tab-" + taskSelected);
  const html = taskPageHTML(groups);
  if (taskList.rendered === html) return;
  // Keep the moving rows mounted until the current disclosure settles.
  if (taskList.querySelector("[data-folding]")) return;
  const scroll = taskList.scrollTop;
  const focus = document.activeElement;
  const insideList = taskList.contains(focus);
  const jobId = insideList && focus.closest("[data-job]")?.dataset.job;
  const transcripts = [...taskList.querySelectorAll(".task-transcript")];
  const keyOf = el => el.dataset.extra || el.closest("article")?.dataset.job;
  const states = new Map([...taskList.querySelectorAll("details")].map(el => [keyOf(el), el.open]));
  const old = new Map([...taskList.querySelectorAll("article")].map(el => [el.dataset.job,el]));
  const focusKey = insideList && focus.closest("details") && keyOf(focus.closest("details"));
  const firstRender = taskList.rendered == null;
  taskList.innerHTML = html;
  taskList.rendered = html;
  for (const transcript of transcripts) {
    const id = transcript.closest("article").dataset.job;
    const row = taskList.querySelector(`[data-job="${CSS.escape(id)}"]`);
    if (!row) continue;
    $(".task-body",row).append(transcript);
    const button = $('[data-action="result"]',row);
    button.textContent = transcript.hidden ? "查看文稿" : "收起文稿";
    button.setAttribute("aria-expanded", String(!transcript.hidden));
  }
  for (const el of taskList.querySelectorAll("details")) {
    if (states.has(keyOf(el))) el.open = states.get(keyOf(el));
  }
  if (!firstRender && !taskMotionPreference.matches) for (const row of taskList.querySelectorAll("article")) {
    const prev = old.get(row.dataset.job);
    if (!prev) row.animate([{opacity:0,transform:"translateY(4px)"},{opacity:1,transform:"none"}],{duration:180});
    else {
      const phase = $("em",row);
      if ($("em",prev).textContent !== phase.textContent) phase.animate([{opacity:.45},{opacity:1}],{duration:160});
      const bar = $(".task-track i",row), prior = $(".task-track i",prev);
      if (bar && prior) bar.animate([{width:prior.style.width},{width:bar.style.width}],{duration:180});
    }
  }
  if (jobId) {
    const row = taskList.querySelector(`[data-job="${CSS.escape(jobId)}"]`);
    const target = row?.querySelector(focus.dataset.action ? `[data-action="${focus.dataset.action}"]` : focus.tagName) || row?.querySelector("summary");
    (target?.getClientRects().length ? target : $("header button",taskPanel)).focus({preventScroll:true});
  }
  if (insideList && !jobId) ([...taskList.querySelectorAll("summary")].find(el => keyOf(el.parentElement) === focusKey) || $("header button",taskPanel)).focus({preventScroll:true});
  taskList.scrollTop = scroll;
  positionTaskCenter();
}

// Stageshow Collapse: reveal the space and its contents together, without scaling text.
const taskMotionPreference = matchMedia("(prefers-reduced-motion: reduce)");
const taskFolds = new Map();

function toggleTaskFold(control, body) {
  const details = control.closest("details");
  const native = control.tagName === "SUMMARY";
  const current = taskFolds.get(body);
  const expanded = current ? current.expanded : native ? details.open : !body.hidden;
  const opening = !expanded;
  if (native) {
    details.open = true;
    details.classList.toggle("closing", !opening);
  } else {
    body.hidden = false;
    control.textContent = opening ? "收起文稿" : "查看文稿";
    control.setAttribute("aria-expanded", String(opening));
  }
  body.inert = !opening;
  if (current) {
    current.expanded = opening;
    current.animation.reverse();
    return;
  }
  const fold = {expanded: opening};
  function settle() {
    if (fold.animation) {
      fold.animation.oncancel = null;
      fold.animation.cancel();
    }
    if (native) {
      details.open = fold.expanded;
      details.classList.remove("closing");
    } else body.hidden = !fold.expanded;
    body.inert = false;
    delete body.dataset.folding;
    taskFolds.delete(body);
    paintActiveJobs();
  }
  if (taskMotionPreference.matches || !body.animate) return settle();
  body.dataset.folding = "";
  // Rows beyond the viewport do not need to travel through the visible area.
  const height = Math.min(body.scrollHeight, parseFloat(getComputedStyle(taskPanel).maxHeight) || innerHeight);
  const frames = [{height:"0px", opacity:0}, {height:height + "px", opacity:1}];
  fold.animation = body.animate(opening ? frames : frames.reverse(), {
    duration: height > 180 ? 290 : 220, fill: "both", easing: "cubic-bezier(.4,0,.2,1)"
  });
  taskFolds.set(body, fold);
  fold.animation.onfinish = settle;
  fold.animation.oncancel = settle;
}

taskMotionPreference.addEventListener("change", () => {
  if (taskMotionPreference.matches) { taskFade?.cancel(); paintActiveJobs(); }
  if (taskMotionPreference.matches) for (const {animation} of taskFolds.values()) animation.finish();
});

taskList.addEventListener("click", event => {
  const summary = event.target.closest("summary");
  if (summary) {
    event.preventDefault();
    toggleTaskFold(summary, summary.nextElementSibling);
    return;
  }
  if (event.target.closest("a")) { closeTaskCenter(); return; }
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const id = button.closest("article")?.dataset.job;
  const action = button.dataset.action;
  if (action === "cloud") return inspectSyncTask(id);
  if (action === "capture") { closeTaskCenter(); run(() => paintCapture(true)); return; }
  if (["clear","ignore","restore","remove"].includes(action)) {
    const prefs = S.get("task-visibility",{});
    const ids = action === "clear" ? completedTasks.map(job => job.id) : [id];
    for (const key of ids) {
      if (action === "restore") delete prefs[key];
      else prefs[key] = action === "ignore" ? "ignore" : "remove";
    }
    S.set("task-visibility",prefs);
    paintActiveJobs();
    taskNotice(action === "ignore" ? "已移至「已忽略」，可随时恢复提醒" : action === "restore" ? "已恢复提醒" : "已清除任务记录，作品仍保留");
    return;
  }
  if (action === "result") {
    const row = button.closest("article");
    const result = $(".task-transcript", row);
    if (result) {
      toggleTaskFold(button, result);
      return;
    }
    button.disabled = true;
    request("/jobs/" + id).then(job => {
      const text = document.createElement("div");
      text.className = "task-transcript task-fold";
      text.hidden = true;
      text.textContent = job.result?.segments?.map(segment => segment.text).join(" ") || "没有识别到语音。";
      $(".task-body", row).append(text);
      toggleTaskFold(button, text);
    }).catch(error => taskNotice(error.message)).finally(() => { button.disabled = false; });
    return;
  }
  const job = activeJobs.find(row => row.id === id);
  if (!job || taskBusy.has(id)) return;
  const originalLabel = button.textContent;
  taskBusy.add(id);
  button.disabled = true;
  if (action === "retry") button.textContent = "正在提交…";
  run(async () => {
    try {
      if (action === "retry") {
        const consent = job.error_code === "MODEL_CONFIRM" ? "?confirm_model=true" : "";
        const result = await request("/jobs/" + id + "/retry" + consent,"POST");
        if (job.kind === "process") {
          taskNotice(result.reused ? "该作品已有转写任务，请查看任务状态。" : "已提交重试，等待转写。");
          followJob(result.job_id, async done => {
            await refreshActiveJobs();
            taskNotice(done.state === "done" ? transcriptOutcome(done.result?.transcript_outcome) || "重试已完成。" :
              `重试结果：${taskFailure(done)[0]}`);
            await refreshPage();
          }, undefined, {promptForComponents: false});
        } else followJob(result.job_id, refreshPage);
      } else if (action === "stop") await request("/contents/" + job.content_id + "/video","DELETE");
      else if (action === "cancel") await request("/jobs/" + id + "/cancel-queued","POST");
    } catch (error) {
      taskNotice(error.message);
    } finally {
      taskBusy.delete(id);
      button.disabled = false;
      button.textContent = originalLabel;
      paintActiveJobs();
      await refreshActiveJobs();
    }
  });
});
