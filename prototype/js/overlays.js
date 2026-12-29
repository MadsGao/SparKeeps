// 浮层：投递、搜索、分享图，以及"记为我的观点"的飞入动画
let overlayTrigger = null;
let overlayExit = null;
let focusDestination = false;
// Capture the actual control even in WebKit, where clicking a button need not focus it.
let overviewClick;
document.addEventListener("click",event=>{
  overviewClick = event.target.closest(".ov button, .ov a, #overlay.ov-dialog button");
  setTimeout(()=>{ overviewClick=null; },0);
},true);

function overviewBounds(trigger) {
  return trigger?.isConnected && !trigger.closest("[inert]") ? trigger.getBoundingClientRect() : null;
}

function overviewOrigin(r,sheet) {
  if (!r) return null;
  const box=sheet.getBoundingClientRect();
  if (!r.width || !r.height || r.bottom<=0 || r.top>=innerHeight || r.right<=0 || r.left>=innerWidth) return null;
  const x=r.left+r.width/2-box.left-box.width/2;
  const y=r.top+r.height/2-box.top-box.height/2;
  const scale=Math.min(.92,Math.max(.14,r.width/box.width,r.height/box.height));
  return `translate(${x}px,${y}px) scale(${scale})`;
}

function overviewFrame(o) {
  const sheet=$(".sheet",o);
  if (!sheet || !o.classList.contains("ov-dialog")) return null;
  const style=getComputedStyle(sheet);
  return {transform:style.transform,opacity:style.opacity,shade:getComputedStyle($(".scrim",o)).opacity};
}

function animateOverviewDialog(o,source,frame,closing=false,shadeStart=0) {
  const sheet=$(".sheet",o), shade=$(".scrim",o);
  for (const node of [sheet,shade]) node.getAnimations().forEach(a=>a.cancel());
  const origin = overviewOrigin(source,sheet);
  const rest={opacity:1,transform:"none"};
  const current=frame && {opacity:frame.opacity,transform:frame.transform};
  const folded={opacity:0,transform:origin || current?.transform || "none"};
  const timing={duration:closing ? 190 : 275,easing:closing ? "cubic-bezier(.35,0,.6,1)" : "cubic-bezier(.18,.76,.23,1)",fill:"both"};
  shade.animate([{opacity:frame?.shade ?? shadeStart},{opacity:closing ? 0 : 1}],timing);
  return sheet.animate([current || folded,closing ? folded : rest],timing);
}

document.addEventListener("keydown",event=>{
  if (event.key!=="Tab") return;
  const dialog=$("#overlay.ov-dialog.on:not([inert])");
  if (!dialog) return;
  const stops=$$("button:enabled,a[href],textarea,input,select",dialog).filter(el=>!el.closest("[inert]") && el.getClientRects().length);
  const first=stops[0],last=stops.at(-1);
  if (!first) return;
  if (!stops.includes(document.activeElement) || document.activeElement===(event.shiftKey ? first : last)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }
});
window.addEventListener("hashchange",()=>{
  if ($("#overlay.ov-dialog.on")) closeOverlay();
});

function openOverlay(html, cls = "") {
  const o = $("#overlay");
  const active = overviewClick || document.activeElement;
  overviewClick=null;
  const nested = o.classList.contains("ov-dialog") && o.contains(active);
  const overview = nested || (route.name==="overview" && !!active?.closest(".page.ov"));
  const frame = overview && overlayExit ? overviewFrame(o) : null;
  const shade = nested ? getComputedStyle($(".scrim",o)).opacity : null;
  const source = overview && overviewBounds(active);
  o.classList.toggle("ov-dialog",overview);
  o.classList.toggle("ov-instant",overview && reduced);
  if (!o.classList.contains("on") || (!o.contains(active) && active !== document.body)) {
    overlayTrigger = active === document.body && cls === "search-sheet" ? ($(".shell.open #rail-query") || $(".rail-find")) : active;
  }
  overlayExit?.cancel();
  overlayExit = null;
  o.inert = false;
  o.innerHTML = `<div class="scrim" onclick="closeOverlay()"></div><div class="sheet glass ${cls}" role="dialog">${html}</div>`;
  o.classList.add("on");
  const sheet = $(".sheet", o);
  sheet.tabIndex = -1;
  if (overview) {
    sheet.setAttribute("aria-modal","true");
    if (!reduced) animateOverviewDialog(o,source,frame,false,shade || 0);
  }
  sheet.focus({ preventScroll: true });
  return sheet;
}
function closeOverlay() {
  const o = $("#overlay");
  if (!o.classList.contains("on") || overlayExit) return;
  const origin = location.hash;
  const trigger = overlayTrigger;
  const overview = o.classList.contains("ov-dialog");
  const finish = () => {
    o.replaceChildren();
    o.classList.remove("on","ov-dialog","ov-instant");
    o.inert = false;
    overlayTrigger = null;
    overlayExit = null;
    if (origin !== location.hash || focusDestination || !trigger) return;
    if (!overview || trigger.isConnected) focusControl(trigger);
    else if (route.name==="overview") {
      const view=$("#view");
      view.tabIndex=-1;
      view.focus({preventScroll:true});
    }
  };
  if (reduced) return finish();
  const frame = overview && overviewFrame(o);
  o.inert = true;
  const exit = overview ? animateOverviewDialog(o,overviewBounds(trigger),frame,true) : o.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 120, easing: "ease-out" });
  overlayExit = exit;
  exit.finished.then(() => { if (overlayExit === exit) finish(); }, () => {});
}
document.addEventListener("click", event => {
  const link = event.target.closest("#overlay a[href]");
  if (link && link.hash && link.hash !== location.hash && !event.metaKey && !event.ctrlKey) focusDestination = true;
}, true);

// —— 投递：五步流水线 ——
function intakeLink(value) {
  return value.match(/https?:\/\/[^\s，。；、）\]<>]+/)?.[0];
}
function openIntake(url = "") {
  const s = openOverlay(`<form class="intake" onsubmit="event.preventDefault(); runIntake()">
    <h3 class="serif">投递一条内容</h3><p class="muted">保存后会补全作品信息。开启自动转写后，还会生成视频文稿。</p>
    <label class="input big">${ic("link")}<input id="intakeUrl" aria-label="作品链接" autocomplete="off" placeholder="粘贴抖音、B站、小红书、X 或 YouTube 链接" value="${esc(url)}"></label>
    <div class="ik-foot"><span class="ik-pfs">${["抖音", "B站", "小红书", "X", "YouTube"].map(pfIcon).join("")}</span><button type="button" class="btn ghost" onclick="closeOverlay()">取消</button><button class="btn primary lg">存进灵感库</button></div></form>`, "intake-sheet");
  $("#intakeUrl", s)?.focus({ preventScroll: true });
}
function intakeStep(label, state, detail = "") {
  return `<div class="step ${state}"><i></i><b>${label}</b><span>${esc(detail)}</span></div>`;
}
function intakeState(job) {
  return ({ running: "run", done: "done", waiting: "wait", failed: "fail" })[job?.state] || "";
}
async function runIntake() {
  const sheet = $(".sheet");
  const url = intakeLink($("#intakeUrl", sheet).value);
  if (!url) return toast("请粘贴作品链接");
  const submit = $(".ik-foot button[type='submit'], .ik-foot button:not([type])", sheet);
  if (submit?.disabled) return;
  if (submit) submit.disabled = true;
  await run(async () => {
    const result = await request("/contents", "POST", { url });
    refreshActiveJobs();
    await loadLibrary();
    if (!["research", "settings"].includes(route.name)) render(false);
    if (!sheet.isConnected) return;
    sheet.innerHTML = `<div class="pipe"><div class="pipe-card"><h4 class="serif">链接已保存，正在补全</h4></div>
      <div class="steps" id="intake-steps"></div><p class="pipe-status muted" role="status">关闭后，任务会继续在后台运行。</p>
      <div class="pipe-actions"><button class="btn" onclick="closeOverlay()">在后台继续</button></div></div>`;
    const steps = $("#intake-steps", sheet);
    const display = (job) => {
      steps.innerHTML = intakeStep("链接", "done", "已保存") +
        intakeStep("信息", intakeState(job), jobState[job.state]) +
        intakeStep("封面", "", "待获取") + intakeStep("文稿", "", result.capture?.transcript?.state === "off" ? "自动转写已关" : "等待作品信息") + intakeStep("原片", "", "按需加载");
    };
    display({ state: "queued" });
    followJob(result.job_id, async (job) => {
      await loadLibrary();
      if (!["research", "settings"].includes(route.name)) render(false);
      if (!sheet.isConnected) return;
      if (job.state !== "done") {
        display(job);
        $(".pipe-status", sheet).textContent = "链接已保存。" + (job.error || "暂未完成处理。");
        $(".pipe-actions", sheet).innerHTML = '<button class="btn" onclick="closeOverlay()">关闭</button><button class="btn primary" id="intake-back">重新投递</button>';
        const retry = $("#intake-back", sheet);
        retry.hidden = job.state === "waiting";
        retry.textContent = "重试处理";
        retry.onclick = () => { closeOverlay(); retryJob(job.id); };
        return;
      }
      const content = await loadDetail(job.result.content_id);
      $(".pipe-card", sheet).innerHTML = `<div class="pc-media">${media(content)}</div><div>${src(cr(content.c))}<h4 class="serif">${esc(content.title)}</h4></div>`;
      $(".pipe-actions", sheet).innerHTML = `<button class="btn" onclick="finishIntake()">后台处理</button>
        <a class="btn primary" href="#/research/${content.id}" onclick="closeOverlay()">打开研究页</a>`;
      await watchIntake(sheet, content);
    }, (job) => { if (sheet.isConnected) display(job); });
  });
  if (submit?.isConnected) submit.disabled = false;
}

function captureSteps(capture, platform) {
  const stage = (label, part, ready, missing) => intakeStep(label, intakeState(part),
    part.state === "done" ? ready : part.state === "not_applicable" ? "无需处理" :
      part.state === "off" ? "自动转写已关" : part.state === "missing" ? missing : jobState[part.state]);
  const text = capture.transcript;
  const source = text.engine === "platform" ? ["平台字幕", text.language].filter(Boolean).join(" · ") : "本地转写";
  return intakeStep("链接", "done", "已保存") +
    stage("信息", capture.info, "已获取", "待获取") +
    stage("封面", capture.cover, "已缓存", "待补全") +
    stage("文稿", text, text.outcome ? transcriptOutcome(text.outcome) || source : source, "尚未安排转写") +
    stage("原片", capture.video, "已缓存", platform === "douyin" ? "未保存" : "按需加载");
}

async function watchIntake(sheet, content) {
  while (sheet.isConnected) {
    const capture = content.capture;
    $("#intake-steps", sheet).innerHTML = captureSteps(capture, content.platform);
    const parts = [capture.info, capture.cover, capture.transcript];
    const active = parts.some(part => ["queued", "running"].includes(part.state));
    const errors = parts.filter(part => ["failed", "waiting"].includes(part.state));
    const state = $(".pipe-status", sheet);
    const message = errors.map(part => part.error || jobState[part.state]).join(" ") ||
      (capture.state === "done" ? "作品已收录。" :
       active ? "链接已保存，关闭后会在后台继续处理。" : "链接已保存，仍有内容待补全。");
    if (state.textContent !== message) state.textContent = message;
    if (!active) {
      if (errors.length) {
        const button = document.createElement("button");
        button.className = "btn sm";
        button.textContent = "查看任务";
        button.onclick = () => { closeOverlay(); openTaskList(); };
        $(".pipe-actions", sheet).prepend(button);
      }
      return;
    }
    await sleep(1500);
    if (sheet.isConnected) content = await loadDetail(content.id);
  }
}

function finishIntake() {
  fly($(".pipe-card"), 'a[href="#/today"]', "已存进内容库");
}

// 把一个元素的副本沿弧线飞向导航栏的某一项
function fly(from, target, msg, keepOverlay) {
  const t = $("#rail " + target); if (!from || !t) return toast(msg);
  const a = from.getBoundingClientRect(), b = t.getBoundingClientRect();
  const g = from.cloneNode(true); g.classList.add("flying");
  Object.assign(g.style, { left: a.left + "px", top: a.top + "px", width: a.width + "px", height: a.height + "px" });
  document.body.appendChild(g);
  if (!keepOverlay) closeOverlay();
  const dx = b.left + b.width / 2 - (a.left + a.width / 2), dy = b.top + b.height / 2 - (a.top + a.height / 2);
  g.animate([{ transform: "none", opacity: 1 }, { transform: `translate(${dx * .55}px, ${dy * .55 - 60}px) scale(.4)`, opacity: 1, offset: .6 }, { transform: `translate(${dx}px, ${dy}px) scale(.06)`, opacity: 0 }],
    { duration: reduced ? 1 : 720, easing: "cubic-bezier(.5,0,.2,1)" }).onfinish = () => {
    g.remove(); t.classList.add("bump"); setTimeout(() => t.classList.remove("bump"), 500); toast(msg);
  };
}
// —— 全局搜索：同时搜内容、文稿、AI 分析和观点 ——
function openSearch(initialQuery = "") {
  const sheet = openOverlay(`<label class="input big">${ic("search")}<input id="q" placeholder="搜索内容、文稿、AI 分析和灵感"><span class="kbd">esc</span></label>
    <div class="results"></div>`, "search-sheet");
  const query = $("#q", sheet);
  let timer;
  query.addEventListener("input", () => {
    clearTimeout(timer);
    const value = query.value.trim();
    timer = setTimeout(() => run(async () => {
      const rows = value ? await request("/search?q=" + encodeURIComponent(value)) : [];
      if (!sheet.isConnected || query.value.trim() !== value) return;
      const groups = [
        ["内容和文稿", "", rows.filter((row) => row.layer === "author")],
        ["AI 分析", "ai", rows.filter((row) => row.layer === "ai")],
        ["灵感", "mine", rows.filter((row) => ["user", "idea"].includes(row.layer))],
      ];
      $(".results", sheet).innerHTML = groups.filter(([, , matches]) => matches.length).map(([group, tone, matches]) =>
        `<div class="rg"><h5 class="${tone}">${group}</h5>${matches.map((row) => `<a href="#/${row.layer === "idea" ? "ideas" : "research/" + row.id}" onclick="closeOverlay()">
          <b>${row.title.split(value).map(esc).join(`<mark>${esc(value)}</mark>`)}</b><span>${PLATFORM[row.platform] || ""}</span></a>`).join("")}</div>`
      ).join("") || (value ? '<p class="muted">没有找到匹配的内容。</p>' : "");
    }), 200);
  });
  if (initialQuery.trim()) {
    query.value = initialQuery;
    query.dispatchEvent(new Event("input"));
  }
  query.focus();
}

// —— 观点卡片分享图 ——
const SH = { i: 0, size: "xhs", theme: null };
const SIZES = { xhs: ["小红书", "3/4"], sq: ["朋友圈", "1/1"], wide: ["X / YouTube", "16/9"] };
function openShare(id) { SH.i = id; SH.theme = D.ideas.find((x) => x.id === id).theme || "graphite"; openOverlay(`<div class="share"><div class="sh-stage" id="shStage"></div><div class="sh-ctl" id="shCtl"></div></div>`, "share-sheet"); drawShare(); }
function drawShare() {
  const o = D.ideas.find((x) => x.id === SH.i), f = item(o.from), c = cr(f?.c);
  $("#shStage").innerHTML = `<div class="sh-card op t-${SH.theme} s-${opSize(o.text || o.quote || "")}" style="aspect-ratio:${SIZES[SH.size][1]}">
    <p class="op-text serif">${esc(o.text || o.quote)}</p>
    ${o.text && o.quote ? `<blockquote class="op-quote">“${esc(o.quote)}”` : `<blockquote class="op-quote">`}<cite>${pfIcon(c.pf)}${esc(c.name)}</cite></blockquote>
    <footer><span class="sh-brand"><img src="assets/lingganku-logo.png" alt="">灵感库</span><time>${o.day}</time></footer></div>`;
  $("#shCtl").innerHTML = `<h3 class="serif">生成分享图</h3>
    <div class="sh-g"><span>尺寸</span><div class="chips">${Object.entries(SIZES).map(([k, [l]]) => `<button class="chip${SH.size === k ? " on" : ""}" onclick="SH.size='${k}'; drawShare()">${l}</button>`).join("")}</div></div>
    <div class="sh-g"><span>配色</span><div class="sws">${Object.entries(OP_THEMES).map(([k, l]) => `<button class="sw op-sw t-${k}${SH.theme === k ? " on" : ""}" title="${l}" onclick="SH.theme='${k}'; drawShare()"></button>`).join("")}</div></div>
    <p class="muted">卡片上的原话会注明作者和平台。</p>
    <div class="sh-acts"><button class="btn" onclick="exportShare(true)">复制图片</button><button class="btn primary" onclick="exportShare(false)">下载图片</button></div>`;
}

function exportShare(copy) {
  run(async () => {
    const idea = D.ideas.find((entry) => entry.id === SH.i);
    const preview = $(".sh-card");
    await document.fonts.ready;
    const colors = getComputedStyle(preview);
    const canvas = document.createElement("canvas");
    const [width, height] = SIZES[SH.size][1].split("/").map(Number);
    canvas.width = 1080; canvas.height = 1080 * height / width;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = colors.backgroundColor; ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = colors.color;
    let y = 100;
    function print(text, size, limit) {
      ctx.font = `${size}px ${getComputedStyle($(".op-text")).fontFamily}`;
      let line = "";
      for (const char of text) {
        if (char === "\n" || ctx.measureText(line + char).width > 900) {
          ctx.fillText(line, 70, y); y += size * 1.4; line = "";
          if (y > limit) { ctx.fillText("…", 70, y); return; }
        }
        if (char !== "\n") line += char;
      }
      ctx.fillText(line, 70, y); y += size * 1.6;
    }
    print(idea.text || idea.quote || "", 45, canvas.height * .53);
    if (idea.text && idea.quote) print("“" + idea.quote + "”", 26, canvas.height * .78);
    y = canvas.height - 45;
    const f = item(idea.from);
    print(`灵感库 · ${cr(f?.c).name || idea.day}`, 24, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    if (copy) {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]); toast("已复制图片");
    } else {
      const link = document.createElement("a"); link.href = URL.createObjectURL(blob); link.download = "灵感.png"; link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    }
  });
}
