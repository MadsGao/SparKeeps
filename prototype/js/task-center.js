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

// Keep the disclosure under the pointer. Only shift up if the lower edge would leave the window.
let taskPanelTop;
function positionTaskCenter(reset = false) {
  const rect = $("#task-summary").getBoundingClientRect();
  taskPanel.style.left = Math.max(8, Math.min(rect.right + 18, innerWidth - taskPanel.offsetWidth - 8)) + "px";
  if (reset || taskPanelTop == null) taskPanelTop = rect.bottom - taskPanel.offsetHeight;
  const top = Math.max(8, Math.min(taskPanelTop, innerHeight - taskPanel.offsetHeight - 8));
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
  if (!open) return;
  paintActiveJobs();
  positionTaskCenter(true);
  loadTaskHistory();
  refreshActiveJobs();
}
new ResizeObserver(() => {
  if (taskCenterOpen()) positionTaskCenter();
}).observe(taskPanel);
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
  loadTaskHistory().then(() => {
    if (!ended.some(job => completedTasks.some(done => done.id === job.id))) return;
    clearTimeout(taskFinishedTimer);
    taskFinishedTimer = setTimeout(() => { taskFinishedTimer = null; paintActiveJobs(); }, 2600);
    paintActiveJobs();
  });
}

function taskFailure(job) {
  if (job.error_code === "DOCUMENT_PROTECTED") return ["已有标注或配套译文，已保留现有文稿。", null];
  if (job.error_code === "PROFILE_INTERRUPTED") return ["账户已切换，任务已停止。请先核对处理结果。", "retry", "重新尝试"];
  if (job.error_code === "MODEL_CONFIRM") return ["上次 AI 请求结果未知，可能已计费。请先核对模型用量。", "retry", "确认重新请求（可能再次计费）"];
  if (job.error_code === "COMPONENT_MISSING") return ["缺少采集浏览器或驱动，请补齐组件后重试。", "components", "检查组件"];
  if (job.error_code === "COMPONENT_SIGNATURE") return ["组件未通过安全校验，已停止使用。请检查应用和组件。", "components", "检查组件"];
  if (job.error_code === "COMPONENT_CAPTURE_DAMAGED") return ["采集组件未通过完整性校验，重新安装后会自动继续。", "capture", "查看组件"];
  if (captureWaits(job)) return ["需要采集浏览器和驱动，安装后会自动继续。", "capture", "查看组件"];
  const code = job.error_code || "";
  if (job.wait_account || ["LOGIN_REQUIRED","CHALLENGE","CREDENTIAL_MISSING"].includes(code))
    return ["请登录对应平台或完成验证。", "accounts", "前往账号连接"];
  if (["PLATFORM_DENIED","YTDLP_DENIED","PLATFORM_VERIFICATION","ACCESS_UNCONFIRMED"].includes(code))
    return [code.endsWith("DENIED") ? "平台限制了访问，可稍后手动重试或到原站查看。" : "暂时无法读取作品，请到原站确认。", "original", "打开原链接"];
  if (code === "DISK_FULL") return ["本机空间不足，请清理视频缓存。", "video", "管理存储"];
  if (code === "ASR_NOT_CONFIGURED" || ["install","component","local"].includes(job.kind) || code.startsWith("COMPONENT_"))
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
  const title = job.title || (job.kind === "install" && job.model ? "Whisper " + job.model : "") ||
    jobTitle[job.kind] || (job.kind === "sync" ? "同步作品" : "后台处理");
  const action = job.paired ? "AI 整理与摘要" : job.kind === "video" ? "下载视频" : jobTitle[job.kind];
  const auto = ["cover","monitor_detail","analyze"].includes(job.kind) || job.paired || (job.kind === "monitor" && !job.manual) || job.manual === 0;
  const meta = [PLATFORM[job.platform], action !== title && action, auto ? "自动" : job.manual ? "手动" : "",
    feedTime(job.created), job.content_id && group === "attention" && (job.favorite ? "已收藏" : "已收录")].filter(Boolean);
  const cid = job.content_id && encodeURIComponent(job.content_id);
  const cover = cid ? `<img loading="lazy" alt="" src="/api/v1/contents/${cid}/cover" onerror="this.remove()">` : "";
  const heading = `<span class="task-art">${ic(group === "done" ? "checkCircle" : "layers")}${cover}</span>
    <span class="task-name"><strong>${esc(title)}</strong><small>${esc(meta.join(" · "))}</small></span>`;
  const link = cid ? `<a class="task-work" href="#/research/${cid}">${heading}</a>` : `<div class="task-work">${heading}</div>`;
  let info = "", controls = "";
  if (["attention","ignored","automatic"].includes(group)) {
    const [reason, target, label] = taskFailure(job);
    info = `<p>${esc(reason)}</p>`;
    if (target === "original") {
      const retryProcess = job.kind === "process" && job.error_code === "PLATFORM_DENIED";
      const retrying = retryProcess && taskBusy.has(job.id);
      if (retryProcess) controls = taskControl("retry", retrying ? "正在重试…" : "重试", retrying);
      if (/^https?:\/\//i.test(job.url))
        controls += `<a class="btn sm" href="${esc(job.url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    } else if (["retry","capture"].includes(target)) controls = taskControl(target, label);
    else if (target) controls = `<a class="btn sm" href="#/settings?section=${target}">${label}</a>`;
    controls += group === "ignored" ? taskControl("restore","恢复提醒") : taskControl("ignore","忽略");
  } else if (group === "running" || group === "queued") {
    const progress = job.total > 0 ? `<progress value="${Number(job.downloaded) || 0}" max="${Number(job.total)}" aria-label="下载进度"></progress>` : "";
    info = `<p>${esc(group === "running" ? job.step || "正在处理…" : job.error_code ? "等待自动重试" : "等待开始")}</p>${progress}`;
    if (job.can_cancel) controls = taskControl("cancel","取消排队");
    if (group === "running" && job.kind === "video" && cid) controls = taskControl("stop","取消下载");
  } else if (job.kind === "local") controls = taskControl("result","查看文稿");
  else if (["component","install"].includes(job.kind)) controls = '<a class="btn sm" href="#/settings?section=components">查看组件</a>';
  else if (job.kind === "metrics") controls = '<a class="btn sm" href="#/data">查看数据</a>';
  else if (job.kind === "monitor") controls = '<a class="btn sm" href="#/creators">查看博主</a>';
  else if (cid) controls = `<a class="btn sm" href="#/research/${cid}">查看作品</a>`;
  const more = `<details class="task-more"><summary aria-label="查看任务详情">${ic("more")}</summary>
    <div class="task-fold"><div>发起时间　${esc(dateText(job.created))}${job.step ? "<br>" + esc(job.step) : ""}
      ${job.error ? "<br>" + esc(job.error) : ""} ${esc(job.error_code)}
      ${["done","ignored","attention","automatic"].includes(group) ? taskControl("remove","移除记录") : ""}</div></div></details>`;
  return `<article data-job="${esc(job.id)}">${link}<div class="task-body">${info}<div class="task-actions"><div class="task-buttons">${controls}</div>${more}</div></div></article>`;
}

function taskSection(key, label, jobs, fold = false) {
  if (!jobs.length) return "";
  const heading = `${label} <span>${jobs.length}</span>`;
  const rows = jobs.map(job => taskRow(job,key)).join("");
  const clear = key === "done" ? taskControl("clear","清除已完成") : "";
  return fold ? `<details data-group="${key}"><summary>${ic("chevron")}${heading}</summary><div class="task-fold">${clear}${rows}</div></details>` :
    `<section data-group="${key}"><h3>${heading}</h3>${rows}</section>`;
}

function taskGroups() {
  const prefs = S.get("task-visibility", {});
  const groups = {attention:[],running:[],queued:[],ignored:[],done:[],automatic:[]};
  const ai = new Map();
  for (const job of activeJobs) {
    if (job.state === "running" || job.state === "queued") groups[job.state].push(job);
    else if (prefs[job.id] !== "remove") {
      const ignored = prefs[job.id] === "ignore";
      if (job.kind === "cover" && !ignored) {
        groups.automatic.push(job);
        continue;
      }
      if (job.content_id && ["analyze","work_document"].includes(job.kind) && job.error_code?.startsWith("LLM_")) {
        const key = [job.content_id, job.error_code, ignored].join("/");
        const existing = ai.get(key);
        if (existing) {
          existing.ids.push(job.id);
          existing.paired = true;
        } else {
          ai.set(key, {...job, ids:[job.id], ignored});
        }
      } else (ignored ? groups.ignored : groups.attention).push(job);
    }
  }
  for (const job of ai.values()) {
    if (job.ignored) groups.ignored.push(job);
    else if (job.paired || job.kind === "analyze") groups.automatic.push(job);
    else groups.attention.push(job);
  }
  groups.done = completedTasks.filter(job => prefs[job.id] !== "remove");
  return groups;
}

function paintActiveJobs() {
  const groups = taskGroups();
  const count = groups.attention.length;
  const pending = groups.running.length + groups.queued.length;
  const trigger = $("#task-summary");
  if (trigger) {
    const state = count ? "attention" : pending ? "busy" : taskFinishedTimer ? "finished" : "idle";
    if (trigger.dataset.state !== state || trigger.hasAttribute("data-busy") !== Boolean(pending)) {
      trigger.dataset.state = state;
      trigger.toggleAttribute("data-busy", Boolean(pending));
      $(".task-symbol",trigger).innerHTML = ic(state === "finished" ? "checkCircle" : pending ? "circle" : "list");
    }
    const badge = $("b",trigger);
    badge.hidden = !count;
    badge.textContent = count > 99 ? "99+" : String(count);
    trigger.title = "任务中心" + (count ? `，${count} 项需要处理` : "") + (pending ? `，${pending} 项处理中` : "");
    trigger.setAttribute("aria-label",trigger.title);
  }
  if (!taskCenterOpen()) return;
  const empty = !count && !pending && !groups.automatic.length ? `<p class="task-empty">${groups.ignored.length ? "当前没有需要处理的任务" : groups.done.length ? "所有任务已完成" : "暂无任务"}</p>` : "";
  const html = empty + taskSection("attention","需要处理",groups.attention) +
    taskSection("running","正在处理",groups.running) + taskSection("queued","等待处理",groups.queued) +
    taskSection("automatic","封面与自动整理未完成",groups.automatic,true) +
    taskSection("done","最近完成",groups.done,true) + taskSection("ignored","已忽略",groups.ignored,true);
  if (taskList.rendered === html) return;
  // Keep the moving rows mounted until the current disclosure settles.
  if (taskList.querySelector("[data-folding]")) return;
  const scroll = taskList.scrollTop;
  const focus = document.activeElement;
  const insideList = taskList.contains(focus);
  const jobId = insideList && focus.closest("[data-job]")?.dataset.job;
  const transcripts = [...taskList.querySelectorAll(".task-transcript")];
  const open = [...taskList.querySelectorAll("details[open]")].map(el => el.dataset.group || el.closest("article").dataset.job);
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
  for (const el of taskList.querySelectorAll("details")) el.open = open.includes(el.dataset.group || el.closest("article").dataset.job);
  if (jobId) {
    const row = taskList.querySelector(`[data-job="${CSS.escape(jobId)}"]`);
    const target = row?.querySelector(focus.dataset.action ? `[data-action="${focus.dataset.action}"]` : focus.tagName);
    (target?.getClientRects().length ? target : $("header button",taskPanel)).focus({preventScroll:true});
  }
  if (insideList && !jobId) $("header button",taskPanel).focus({preventScroll:true});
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
  if (action === "capture") { closeTaskCenter(); run(() => paintCapture(true)); return; }
  if (["clear","ignore","restore","remove"].includes(action)) {
    const prefs = S.get("task-visibility",{});
    const selected = Object.values(taskGroups()).flat().find(job => job.id === id);
    const ids = action === "clear" ? completedTasks.map(job => job.id) : selected?.ids || [id];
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
  taskBusy.add(id);
  button.disabled = true;
  run(async () => {
    try {
      if (action === "retry") {
        const consent = job.error_code === "MODEL_CONFIRM" ? "?confirm_model=true" : "";
        const result = await request("/jobs/" + id + "/retry" + consent,"POST");
        followJob(result.job_id, refreshPage);
      } else if (action === "stop") await request("/contents/" + job.content_id + "/video","DELETE");
      else if (action === "cancel") await request("/jobs/" + id + "/cancel-queued","POST");
    } catch (error) {
      taskNotice(error.message);
    } finally {
      await refreshActiveJobs();
      taskBusy.delete(id);
      button.disabled = false;
    }
  });
});
