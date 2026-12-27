// All dates are local calendar days. Editing an idea never moves its creation date.
const home = { year: null, mode: "saved", days: new Map(), labels: { saved: "收录", ideas: "观点" } };
function homeDate(date) {
  return [date.getFullYear(), date.getMonth()+1, date.getDate()].map(n => String(n).padStart(2,"0")).join("-");
}
function homeWorkTitle(row) {
  const title = row.title?.split(/\n|[#＃]/u)[0].trim() || row.title || row.brief || "未命名收录";
  // Some platforms put the entire post in title. Keep a complete opening sentence.
  return title.length > 80 ? title.match(/^.{6,}?[。！？!?]/u)?.[0] || title : title;
}
function homeTitle(row) {
  return row.saved_at != null ? row.title || row.brief || "未命名收录" : row.text || row.quote || "未命名观点";
}
function pageOverview() {
  $("#topbar").replaceChildren();
  if (overviewStatus !== "ready") return overviewLoading();
  const now = new Date();
  home.today = homeDate(now);
  home.saved = [...overviewSaved].sort((a,b)=>b.saved_at-a.saved_at);
  home.ideas = D.ideas.filter(x => x.kind === "idea").sort((a,b)=>b.created-a.created);
  home.days.clear();
  const years = new Set([now.getFullYear(), now.getFullYear()-1]);
  for (const type of ["saved","ideas"]) {
    for (const row of home[type]) {
      const date = new Date((row.saved_at ?? row.created)*1000);
      const day = homeDate(date);
      if (day<=home.today) years.add(date.getFullYear());
      if (!home.days.has(day)) home.days.set(day,{ saved:[], ideas:[] });
      home.days.get(day)[type].push(row);
    }
  }
  if (!years.has(home.year)) home.year = now.getFullYear();
  if (!$(".ov-daily")?.contains(document.activeElement)) prepareReview();
  return `<div class="page ov">
    <p id="ov-status" class="ov-refresh-status" role="status"></p>
    <section class="ov-history">
      <div class="ov-totals">
        <button onclick="homeList('saved')">${ic("bookmark")}<span>累计收录</span><strong>${home.saved.length}</strong></button>
        <button onclick="homeList('ideas')">${ic("quote")}<span>累计观点</span><strong>${home.ideas.length}</strong></button>
        <a href="#/creators">${ic("users")}<span>已订阅博主</span><strong>${Light.cloudMode ? Light.creatorCount : overviewCreators}</strong></a>
      </div>
      <div class="ov-tools">
        <div class="ov-switch" role="group" aria-label="热力图类型">${Object.entries(home.labels).map(([key,label]) => `<button data-mode="${key}" aria-pressed="${home.mode===key}">${label}</button>`).join("")}</div>
        <span id="ov-summary" aria-live="polite"></span>
        <select aria-label="选择年份">${[...years].sort((a,b)=>b-a).map(y=>`<option value="${y}" ${y===home.year?"selected":""}>${y} 年</option>`).join("")}</select>
      </div>
      <div class="ov-scroll"><div class="ov-grid" role="group" aria-label="每日新增，方向键切换日期，回车查看"></div></div>
      <div class="ov-scale">少${[0,1,2,3,4].map(i=>`<i data-level="${i}"></i>`).join("")}多</div>
      <div id="ov-tip" role="tooltip" popover="manual"></div>
    </section>
    <section class="ov-daily"><header class="ov-head"><h2>今日回顾</h2><div id="ov-controls"></div></header>
      <div class="panel ov-review"></div></section>
    ${recentSections()}
    <div id="ov-source-tip" popover="manual" aria-hidden="true"></div>
  </div>`;
}

function overviewLoading() {
  if (overviewStatus === "error") return `<div class="page ov"><section class="ov-history">
    <p role="status">暂时无法读取概览。</p><button type="button" class="btn" onclick="retryOverview()">重试</button>
  </section></div>`;
  return `<div class="page ov ov-loading"><p class="ov-loading-status" role="status"></p></div>`;
}

function showOverviewSkeleton() {
  const page = $("#view > .ov-loading");
  if (!page || page.classList.contains("visible")) return;
  const year = new Date().getFullYear();
  const offset = (new Date(year,0,1).getDay()+6)%7;
  const days = new Date(year,1,29).getMonth() === 1 ? 366 : 365;
  const weeks = Math.ceil((days+offset)/7);
  const card = `<article class="ov-work"><a><div class="ov-cover"></div>
    <h3><i class="ov-bar"></i></h3><div class="ov-byline"><i class="ov-bar"></i></div></a></article>`;
  page.insertAdjacentHTML("beforeend", `
    <section class="ov-history">
      <div class="ov-totals" aria-hidden="true" inert>
        <div>${ic("bookmark")}<span>累计收录</span><strong></strong></div>
        <div>${ic("quote")}<span>累计观点</span><strong></strong></div>
        <div>${ic("users")}<span>已订阅博主</span><strong></strong></div>
      </div>
      <div class="ov-tools"><div class="ov-switch" aria-hidden="true" inert><button aria-pressed="true">收录</button><button>观点</button></div>
        <select aria-hidden="true" inert><option>${year} 年</option></select></div>
      <div class="ov-scroll" aria-hidden="true" inert><div class="ov-grid" style="--weeks:${weeks}">
        <i class="ov-months"></i><i class="ov-cells"></i>
      </div></div>
      <div class="ov-scale" aria-hidden="true">少${'<i data-level="0"></i>'.repeat(5)}多</div>
    </section>
    <section class="ov-daily" aria-hidden="true" inert>
      <header class="ov-head"><h2>今日回顾</h2><i class="ov-bar"></i></header>
      <div class="panel ov-review"><div class="ov-card">
        <div class="ov-meta"><i class="ov-bar"></i></div>
        <div class="serif"><i class="ov-bar"></i></div>
        <footer><i class="ov-bar"></i><i class="ov-bar"></i></footer>
      </div></div>
    </section>
    <section class="ov-saved" aria-hidden="true" inert>
      <header class="ov-head"><h2>最近收录</h2><i class="ov-bar"></i></header>
      <div class="ov-track cut-right">${card.repeat(4)}</div>
    </section>
    <section class="ov-ideas" aria-hidden="true" inert>
      <header class="ov-head"><h2>最近观点</h2><i class="ov-bar"></i></header>
    </section>`);
  const status = $(".ov-loading-status",page);
  $(".ov-tools select",page).before(status);
  status.textContent = "正在读取本机资料…";
  page.classList.add("visible");
}

function resolveOverview(previous, opacity) {
  const page = $(".page.ov");
  previous.style.opacity = opacity;
  const sections = [...page.querySelectorAll(":scope > section")];
  previous.classList.add("ov-leaving");
  previous.setAttribute("aria-hidden", "true");
  previous.inert = true;
  page.append(previous);
  const outgoing = [...previous.querySelectorAll(":scope > section")];
  const timing = {duration:160, easing:"ease-out", fill:"backwards"};
  // Swap the status and count in separate phases so two strings never overlap.
  const animations = [
    $(".ov-loading-status",previous).animate([{opacity:1},{opacity:0}], {duration:50,fill:"forwards"}),
    $("#ov-summary",page).animate([{opacity:0},{opacity:1}], {duration:100,delay:50,fill:"backwards"}),
  ];
  // Use the same timeline origin even if the web view defers its next paint.
  const start = document.timeline.currentTime;
  outgoing.forEach((section,index) => {
    const delay = index * 40 * opacity;
    const incoming = sections[index];
    if (incoming) {
      const placeholders = section.querySelectorAll(".ov-bar,.ov-months");
      for (const bar of placeholders) {
        animations.push(bar.animate([{opacity:1},{opacity:0}], {duration:75, delay, fill:"forwards"}));
      }
      const offset = section.getBoundingClientRect().top - incoming.getBoundingClientRect().top;
      animations.push(incoming.animate([{opacity:1-opacity,transform:`translateY(${offset * opacity}px)`},
        {opacity:1,transform:"none"}], {...timing, delay}));
    }
    animations.push(section.animate([{opacity:1},{opacity:0}], {...timing, delay, fill:"forwards"}));
  });
  if (start != null) for (const animation of animations) animation.startTime = start;
  Promise.allSettled(animations.map(animation => animation.finished)).then(() => previous.remove());
}

const overviewObservers = new Map();
function disconnectOverview(key) {
  for (const observer of overviewObservers.get(key) || []) observer.disconnect();
  overviewObservers.delete(key);
}
function unmountOverview() {
  for (const key of overviewObservers.keys()) disconnectOverview(key);
  clearTimeout(home.modeTimer);
}

function overviewSections() {
  return {
    ".ov-history": JSON.stringify([home.today, home.saved.map(row => [row.id,row.saved_at]),
      home.ideas.map(row => [row.id,row.created]), Light.cloudMode ? Light.creatorCount : overviewCreators]),
    ".ov-daily": JSON.stringify([home.review, home.pool.get(home.review.order[home.review.index])]),
    ".ov-saved": [...D.recent].sort((a,b)=>b.saved_at-a.saved_at).map(recentWork).join(""),
    ".ov-ideas": home.ideas.slice(0,6).map(recentIdea).join(""),
  };
}

function paintOverview() {
  if (route.name !== "overview") return;
  const previous = $("#view > .page.ov");
  if (previous?.matches(".ov-loading.visible") && overviewStatus !== "ready") {
    const status = $(".ov-loading-status",previous);
    if (overviewStatus === "error") {
      if (!status.querySelector("button")) {
        status.innerHTML = '暂时无法读取概览。<button type="button" onclick="retryOverview()">重试</button>';
      }
    } else {
      if (status.contains(document.activeElement)) {
        status.tabIndex = -1;
        status.focus({preventScroll:true});
      }
      status.textContent = "正在读取本机资料…";
    }
    return;
  }
  if (!previous || previous.dataset.state !== "ready" || overviewStatus !== "ready") {
    const opacity = previous?.matches(".ov-loading.visible") && !reduced
      ? Number(getComputedStyle(previous).opacity) : 0;
    const focused = previous?.contains(document.activeElement);
    unmountOverview();
    $("#view").innerHTML = pageOverview();
    mountOverview();
    if (focused) {
      $("#view").tabIndex = -1;
      $("#view").focus({preventScroll: true});
    }
    if (opacity && overviewStatus === "ready") resolveOverview(previous,opacity);
    return;
  }

  if ($("#overlay.on, dialog[open]")) {
    home.pendingSections = true;
    return;
  }
  const template = document.createElement("template");
  template.innerHTML = pageOverview();
  const signatures = overviewSections();
  home.pendingSections = false;
  for (const [selector,signature] of Object.entries(signatures)) {
    const section = $(selector,previous);
    if (selector === ".ov-daily" && section.contains(document.activeElement)) {
      home.pendingSections = true;
      continue;
    }
    if (home.sectionSignatures[selector] === signature) continue;
    // A later poll applies this section once keyboard focus or text selection
    // leaves it. Other changed sections can still update immediately.
    if (section.contains(document.activeElement) || (!getSelection()?.isCollapsed && section.contains(getSelection()?.anchorNode))) {
      home.pendingSections = true;
      continue;
    }
    if (selector === ".ov-history") {
      const oldTotals = $$(".ov-totals strong",section);
      $$(".ov-totals strong",template.content).forEach((value,index) => {
        if (oldTotals[index].textContent !== value.textContent) oldTotals[index].textContent = value.textContent;
      });
      const select = $(".ov-tools select",section);
      const options = $(".ov-tools select",template.content);
      if (select.innerHTML !== options.innerHTML) select.replaceChildren(...options.children);
      const scroller = $(".ov-scroll",section);
      const left = scroller.scrollLeft;
      drawHomeGrid();
      scroller.scrollLeft = left;
    } else if (selector === ".ov-daily") {
      drawReview();
    } else {
      disconnectOverview(selector);
      section.replaceWith($(selector,template.content));
      if (selector === ".ov-saved") mountRecent();
      else mountOverviewNotes();
    }
    home.sectionSignatures[selector] = signature;
  }
  const status = $("#ov-status");
  if (status?.textContent) status.textContent = "";
}

function recentDate(seconds) {
  return new Date(seconds*1000).toLocaleDateString("zh-CN",{month:"long",day:"numeric"});
}

function recentWork(row) {
  const author = cr(row.c);
  // Preview caches are inline only for the local library. Never try the
  // original remote thumbnail as a fallback in the isolated preview.
  const preview = location.pathname === "/__preview";
  const cached = preview && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/]+=*$/.test(row.previewCover);
  const image = cached ? row.previewCover : row.cover || row.images?.[0];
  const showImage = cached || (coverStyle(image) !== "none" &&
    (!preview || new URL(image, location.origin).origin === location.origin));
  const title = homeWorkTitle(row);
  return `<article class="ov-work" data-feed-id="${esc(row.id)}">
    <a href="${researchHref(row.id,"overview")}" title="${esc(title)}">
      <div class="ov-cover" aria-hidden="true">
        <div class="ov-art">${pfIcon(author.pf) || ic("bookmark")}
          ${author.avatar ? `<img src="${esc(author.avatar)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</div>
        ${!showImage ? "" : `<img src="${esc(image)}" alt="" loading="lazy" onerror="this.remove()">`}
      </div>
      <h3>${esc(title)}</h3>
      <div class="ov-byline">${avatar(author,true)}${pfIcon(author.pf)}<span>${esc(author.name || "未知作者")}</span>
        <time>${recentDate(row.saved_at)}</time></div>
    </a>
  </article>`;
}

function homeSource(row, idea) {
  const id = idea ? row.from : row.id;
  if (!id) return "<span>随手记</span>";
  const work = idea ? home.saved.find(entry=>entry.id===id) || item(id) : row;
  const author = work?.author || row.author || PLATFORM[row.platform];
  const original = row.title || work?.title || "来源作品";
  // Strip trailing hashtag runs only. Keep embedded # characters and the original record.
  const clean = original.replace(/(?:[#＃][^#＃\s]+\s*)+$/u,"").trim() || original;
  const firstLine = clean.split("\n")[0];
  const sentence = firstLine.match(/^.{6,}?[。！？!?]/u)?.[0] || firstLine;
  const title = sentence.replace(/^第\s*\d+\s*集\s*[|｜:：]\s*/u,"");
  const short = title.length>22 ? title.replace(/^.{2,12}[：:｜|]\s*(?=.{8})/u,"") : title;
  const cue = idea && row.t!=null ? mmss(row.t) : "";
  const full = [author,clean,cue].filter(Boolean).join(" · ");
  const href = researchHref(id,"overview") + (idea ? "&idea="+row.id : "");
  return `<a class="ov-source" href="${esc(href)}" aria-label="查看来源，${esc(full)}">
    ${author ? `<b>${esc(author)}</b>` : ""}<span>${esc(short)}</span>
    ${cue ? `<small>${cue}</small>` : ""}${ic("external")}</a>`;
}

function mountHomeSources() {
  const page = $(".page.ov"), tip = $("#ov-source-tip",page);
  function show(event) {
    const link = event.target.closest(".ov-source");
    if (!link || link.contains(event.relatedTarget)) return;
    tip.textContent = link.getAttribute("aria-label").slice("查看来源，".length);
    if (!tip.matches(":popover-open")) tip.showPopover();
    const rect = link.getBoundingClientRect();
    tip.style.left = Math.max(8,Math.min(rect.left,innerWidth-tip.offsetWidth-8))+"px";
    const above = rect.top-tip.offsetHeight-8;
    tip.style.top = Math.max(8,above>=8 ? above : Math.min(rect.bottom+8,innerHeight-tip.offsetHeight-8))+"px";
  }
  function leave(event) {
    const link = event.target.closest(".ov-source");
    if (link && !link.contains(event.relatedTarget)) hideHomeSource();
  }
  page.addEventListener("pointerover",show);
  page.addEventListener("focusin",show);
  page.addEventListener("pointerout",leave);
  page.addEventListener("focusout",leave);
  page.addEventListener("keydown",event=>{ if (event.key==="Escape") hideHomeSource(); });
  page.addEventListener("click",hideHomeSource);
}
function hideHomeSource() {
  $("#ov-source-tip:popover-open")?.hidePopover();
}
window.addEventListener("scroll",hideHomeSource,{passive:true});
window.addEventListener("resize",hideHomeSource);

function recentIdea(row) {
  const id = esc(row.id);
  const source = homeSource(row,true);
  return `<article class="ov-note" data-idea-id="${id}">
    <button class="ov-excerpt" data-id="${id}" onclick="openIdeaDetail(this.dataset.id,'overview')" aria-haspopup="dialog">
      <span>${esc(row.quote || row.text)}</span>
    </button>
    <footer><time>${recentDate(row.created)}</time>${source}${ideaCommentButton(row,"overview")}</footer>
  </article>`;
}

function recentSections() {
  return `<section class="ov-saved" aria-labelledby="ov-saved-label">
    <header class="ov-head"><h2 id="ov-saved-label">最近收录</h2>
      <div class="ov-browse"><button onclick="homeList('saved')" aria-label="查看全部收录">查看全部</button>
        <button aria-label="上一张收录" aria-controls="ov-track">${ic("left")}</button>
        <button aria-label="下一张收录" aria-controls="ov-track">${ic("right")}</button></div>
    </header>
    ${home.saved.length ? `<div class="ov-track" id="ov-track">${[...D.recent].sort((a,b)=>b.saved_at-a.saved_at).map(recentWork).join("")}</div>` : '<p class="muted">暂无收录</p>'}
  </section>
  <section class="ov-ideas" aria-labelledby="ov-ideas-label">
    <header class="ov-head"><h2 id="ov-ideas-label">最近观点</h2>
      <button onclick="homeList('ideas')" aria-label="查看全部观点">查看全部</button></header>
    ${home.ideas.length ? `<div class="ov-notes">${home.ideas.slice(0,6).map(recentIdea).join("")}</div>` : '<p class="muted">暂无观点</p>'}
  </section>`;
}

function mountOverviewNotes() {
  // One-pixel rows let cards keep their natural height and DOM reading order.
  const notes = $$(".ov-note");
  function sizeNotes() {
    const heights = notes.map(note=>Math.ceil(note.getBoundingClientRect().height+16));
    notes.forEach((note,i)=>note.style.gridRowEnd="span "+heights[i]);
  }
  // The reader restores scroll position synchronously, before ResizeObserver fires.
  sizeNotes();
  const masonry = new ResizeObserver(sizeNotes);
  for (const note of notes) masonry.observe(note);
  overviewObservers.set(".ov-ideas", [masonry]);
}
function mountRecent() {
  const track = $("#ov-track");
  const [prev,next] = $$(".ov-browse [aria-controls]");
  if (!track) { prev.hidden=next.hidden=true; return; }
  const cards = $$(".ov-work",track);
  const max = ()=>track.scrollWidth-track.clientWidth;
  const stops = ()=>[...new Set(cards.map(card=>Math.min(max(),card.offsetLeft-cards[0].offsetLeft)))];
  let destination = null;
  function sync() {
    if (!track.isConnected || track.closest("[inert]")) return;
    const x = destination ?? track.scrollLeft;
    prev.hidden=next.hidden=max()<2;
    prev.setAttribute("aria-disabled",x<1);
    next.setAttribute("aria-disabled",x>=max()-1);
    home.trackLeft=track.scrollLeft;
    // At snap points the previous card can be entirely outside the viewport.
    // Fade only where an actual card straddles the edge, including during a swipe.
    const edge = track.getBoundingClientRect();
    const bounds = cards.map(card=>card.getBoundingClientRect());
    for (const side of ["left","right"]) {
      const cut = bounds.some(r=>r.left<edge[side]-.5 && r.right>edge[side]+.5);
      track.classList.toggle("cut-"+side,cut);
    }
  }
  function move(x) {
    destination=x;
    track.scrollTo({left:x,behavior:reduced ? "instant" : "smooth"});
    sync();
  }
  prev.onclick=()=>move(stops().reverse().find(x=>x<(destination ?? track.scrollLeft)-1) ?? 0);
  next.onclick=()=>move(stops().find(x=>x>(destination ?? track.scrollLeft)+1) ?? max());
  track.onkeydown=e=>{
    const current = cards.indexOf(e.target.closest(".ov-work"));
    const index = {ArrowLeft:current-1,ArrowRight:current+1,Home:0,End:cards.length-1}[e.key];
    if (index==null || e.altKey || e.metaKey || e.ctrlKey) return;
    e.preventDefault();
    if (!cards[index]) return;
    $("a",cards[index]).focus({preventScroll:true});
    move(Math.min(max(),cards[index].offsetLeft-cards[0].offsetLeft));
  };
  track.addEventListener("scroll",sync,{passive:true});
  const release=()=>{destination=null;sync();};
  for (const event of ["scrollend","wheel","pointerdown","touchstart"]) track.addEventListener(event,release,{passive:true});
  const sizeObserver = new ResizeObserver(release);
  overviewObservers.set(".ov-saved", [sizeObserver]);
  sizeObserver.observe(track);
  cards.forEach(card=>sizeObserver.observe(card));
  track.scrollLeft=home.trackLeft || 0;
  sync();
}

function homeRows(day,type) {
  return day ? home.days.get(day)?.[type] || [] : home[type];
}
function homeTypes() {
  return home.mode === "saved" ? ["saved","ideas"] : ["ideas","saved"];
}
function homeList(type, day) {
  hideHomeTip();
  const title = day || (type==="saved" ? "收录内容" : "观点卡片");
  const rows = (type ? [type] : homeTypes()).map(key=>{
    const list = homeRows(day,key);
    return `<h3>${home.labels[key]} · ${list.length}</h3>${list.map(row=>{
      const text = esc(homeTitle(row));
      return key==="ideas" ? `<button data-id="${esc(row.id)}" onclick="openIdeaDetail(this.dataset.id,'overview')">${text}</button>`
        : `<a href="${researchHref(row.id,"overview")}">${text}</a>`;
    }).join("")}`;
  }).join("");
  const sheet = openOverlay(`<header class="ov-head"><h2>${title}</h2><button class="ibtn" aria-label="关闭" onclick="closeOverlay()">${ic("x")}</button></header>
    ${day && !home.days.has(day) ? "<p>这天没有新增收录或观点。</p>" : rows}`, "ov-list");
  sheet.setAttribute("aria-label",title);
}

function drawHomeGrid() {
  hideHomeTip();
  const year = home.year, grid = $(".ov-grid");
  const date = new Date(year,0,1,12);
  const offset = (date.getDay()+6)%7;
  const cells = [];
  let total = 0, peak = 1;
  while (date.getFullYear()===year) {
    const day = homeDate(date);
    const count = day>home.today ? 0 : homeRows(day,home.mode).length;
    total += count;
    peak = Math.max(count,peak);
    cells.push({day,count,month:date.getDate()===1 ? date.getMonth()+1 : null});
    date.setDate(date.getDate()+1);
  }
  const currentYear = year===Number(home.today.slice(0,4));
  const summary = $("#ov-summary");
  const populated = !!summary.textContent;
  const previous = summary.textContent;
  summary.textContent = `${currentYear ? "今年" : year+" 年"}新增 ${total} 条`;
  if (populated && previous!==summary.textContent && !reduced) {
    summary.getAnimations().forEach(animation=>animation.cancel());
    summary.animate([{opacity:.45},{opacity:1}],{duration:190,easing:"ease-out"});
  }
  const levelOf = count=>count ? Math.ceil(4*Math.sqrt(count/peak)) : 0;
  const labelOf = day=>homeTypes().map(t=>home.labels[t]+homeRows(day,t).length+" 条").join("，");
  // Filtering keeps the grid, tab stop and horizontal viewport intact.
  if (grid.dataset.year===String(year) && grid.dataset.today===home.today) {
    for (const button of $$("button",grid)) {
      const day = button.dataset.day;
      button.dataset.level = levelOf(homeRows(day,home.mode).length);
      button.setAttribute("aria-label",`${day===home.today ? "今天，" : ""}${day}，${labelOf(day)}`);
    }
    return;
  }
  grid.dataset.year = year;
  grid.dataset.today = home.today;
  const weeks = Math.ceil((cells.length+offset)/7);
  grid.style.setProperty("--weeks",weeks);
  grid.innerHTML = cells.map(({day,count,month},i)=>{
    const col = Math.floor((i+offset)/7)+1;
    const heading = month ? `<span style="grid-area:1/${col}">${month}月</span>` : "";
    const area = `grid-area:${2+(i+offset)%7}/${col}`;
    if (day>home.today) return heading+`<i style="${area}" aria-hidden="true"></i>`;
    const today = day===home.today;
    const label = labelOf(day);
    const level = levelOf(count);
    return heading+`<button style="${area}" data-day="${day}" data-level="${level}" ${today ? 'aria-current="date"' : ""}
      aria-label="${today ? "今天，" : ""}${day}，${label}" tabindex="${today || (!currentYear && !i) ? 0 : -1}"></button>`;
  }).join("");
  if (populated && !reduced) {
    grid.getAnimations().forEach(animation=>animation.cancel());
    grid.animate([{opacity:.55},{opacity:1}],{duration:200,easing:"ease-out"});
  }
  const scroll = grid.parentElement;
  scroll.scrollLeft = currentYear ? $('[tabindex="0"]',grid).offsetLeft - scroll.clientWidth*.78 : 0;
}
function hideHomeTip() {
  const tip = $("#ov-tip");
  $('.ov-grid [aria-describedby="ov-tip"]')?.removeAttribute("aria-describedby");
  if (tip?.matches(":popover-open")) {
    tip.hidePopover();
    delete tip.dataset.side;
  }
}
function showHomeTip(target) {
  const day = target.dataset.day;
  if (!day) return hideHomeTip();
  const tip = $("#ov-tip");
  const previous = $('.ov-grid [aria-describedby="ov-tip"]');
  previous?.removeAttribute("aria-describedby");
  target.setAttribute("aria-describedby","ov-tip");
  tip.innerHTML = `<b>${day===home.today ? "今天 · " : ""}${day}</b>` + homeTypes().map(type=>{
    const rows = homeRows(day,type);
    return `<strong>${home.labels[type]} · ${rows.length}</strong>` +
      rows.slice(0,3).map(r=>`<span>${esc(homeTitle(r))}</span>`).join("") +
      (rows.length>3 ? `<span>另有 ${rows.length-3} 条</span>` : "");
  }).join("") + (home.days.has(day) ? "" : "<span>这天没有新增记录</span>");
  if (!tip.matches(":popover-open")) tip.showPopover();
  positionHomeTip();
}
function positionHomeTip() {
  const tip = $("#ov-tip:popover-open");
  if (!tip) return;
  const target = $('.ov-grid [aria-describedby="ov-tip"]');
  if (!target) return hideHomeTip();
  // Measure the stationary hit area, not the raised square or pointer position.
  const cell = target.getBoundingClientRect();
  const rail = target.closest(".ov-scroll").getBoundingClientRect();
  const view = window.visualViewport;
  const left = view.offsetLeft+8, top = view.offsetTop+8;
  const right = left+view.width-16, bottom = top+view.height-16;
  if (cell.right<=Math.max(rail.left,left-8) || cell.left>=Math.min(rail.right,right+8) ||
      cell.bottom<=top-8 || cell.top>=bottom+8) return hideHomeTip();

  const gap = 9;
  const room = {below:bottom-cell.bottom-gap, above:cell.top-top-gap,
    right:right-cell.right-gap, left:cell.left-left-gap};
  tip.style.maxWidth = (right-left)+"px";
  const width = tip.getBoundingClientRect().width;
  // scrollHeight includes any content beyond a previous small viewport's cap.
  const height = tip.scrollHeight + tip.offsetHeight - tip.clientHeight;
  const vertical = side=>side==="below" || side==="above";
  const fits = side=>vertical(side) ? room[side]>=height : room[side]>=width && height<=bottom-top;
  const sides = ["below","above","right","left"];
  // Keep the current side while it fits, including when crossing long/short days.
  const current = tip.dataset.side;
  let side = current && fits(current) ? current : sides.find(fits);
  if (!side) {
    // A short window may only have room beside the date. Narrow the single-line titles.
    const lateral = room.left>room.right ? "left" : "right";
    if (room[lateral]>=180) {
      side = lateral;
      tip.style.maxWidth = room[side]+"px";
    } else side = room.below>=room.above ? "below" : "above";
  }
  tip.dataset.side = side;
  tip.style.maxHeight = Math.max(0,vertical(side) ? room[side] : bottom-top)+"px";
  const box = tip.getBoundingClientRect();
  const x = side==="left" ? cell.left-gap-box.width : side==="right" ? cell.right+gap :
    (cell.left+cell.right-box.width)/2;
  const y = side==="above" ? cell.top-gap-box.height : side==="below" ? cell.bottom+gap :
    (cell.top+cell.bottom-box.height)/2;
  tip.style.left = Math.max(left,Math.min(x,right-box.width))+"px";
  tip.style.top = Math.max(top,Math.min(y,bottom-box.height))+"px";
}
function mountOverview() {
  if (overviewStatus!=="ready") return;
  $(".page.ov").dataset.state = "ready";
  home.sectionSignatures = overviewSections();
  drawHomeGrid();
  drawReview();
  mountRecent();
  mountOverviewNotes();
  mountHomeSources();
  const grid = $(".ov-grid");
  $(".page.ov").classList.toggle("ov-reduced",reduced);
  // The rail can expand after the initial paint and make the calendar scrollable.
  const calendarObserver = new ResizeObserver(()=>{
    const today = $('button[aria-current="date"]',grid);
    if (!today || !grid.isConnected || grid.contains(document.activeElement)) return;
    const viewport = grid.parentElement;
    if (today.offsetLeft+today.offsetWidth>viewport.scrollLeft+viewport.clientWidth)
      viewport.scrollLeft = today.offsetLeft-viewport.clientWidth*.78;
  });
  calendarObserver.observe(grid.parentElement);
  $(".ov-tools select").onchange = e=>{ home.year = +e.target.value; drawHomeGrid(); };
  for (const button of $$(".ov-tools button")) button.onclick = ()=>{
    if (home.mode===button.dataset.mode) return;
    if (!reduced) {
      grid.classList.add("changing-mode");
      clearTimeout(home.modeTimer);
      home.modeTimer=setTimeout(()=>grid.classList.remove("changing-mode"),310);
    }
    home.mode = button.dataset.mode;
    for (const b of $$(".ov-tools button")) b.setAttribute("aria-pressed",b===button);
    drawHomeGrid();
  };
  grid.onpointerover = e=>{ if (e.pointerType==="mouse") showHomeTip(e.target); };
  grid.addEventListener("focusin",e=>{
    const active = $('[tabindex="0"]',grid);
    if (active) active.tabIndex=-1;
    e.target.tabIndex=0;
    if (e.target.matches(":focus-visible") && !document.documentElement.hasAttribute("data-pointer-focus")) showHomeTip(e.target);
  });
  const tipObserver = new ResizeObserver(positionHomeTip);
  tipObserver.observe($("#ov-tip"));
  tipObserver.observe(grid);
  overviewObservers.set(".ov-history", [calendarObserver, tipObserver]);
  grid.parentElement.onscroll = positionHomeTip;
  grid.onpointerleave = ()=>{
    const focused = $(':root:not([data-pointer-focus]) button:focus-visible',grid);
    if (focused && $("#ov-tip").matches(":popover-open")) showHomeTip(focused);
    else hideHomeTip();
  };
  grid.addEventListener("focusout",hideHomeTip);
  grid.onclick = e=>{ if (e.target.dataset.day) homeList(null,e.target.dataset.day); };
  grid.onkeydown = e=>{
    const delta = {ArrowDown:1,ArrowUp:-1,ArrowRight:7,ArrowLeft:-7}[e.key];
    if (!delta) return;
    e.preventDefault();
    const days = $$("button",grid), next = days[days.indexOf(e.target)+delta];
    if (next) { e.target.tabIndex=-1; next.tabIndex=0; next.focus(); }
  };
}
window.addEventListener("keydown",e=>{ if (e.key==="Escape" && $("#ov-tip:popover-open")) hideHomeTip(); });
window.addEventListener("scroll",positionHomeTip,{passive:true});
window.addEventListener("resize",positionHomeTip);
window.visualViewport.addEventListener("resize",positionHomeTip);
window.visualViewport.addEventListener("scroll",positionHomeTip);

// Keep only IDs and review dates locally. Reuse today's order when the library refreshes.
function prepareReview() {
  const previous = Light.previous();
  const pool = new Map();
  for (const type of ["ideas","saved"]) {
    for (const row of home[type]) {
      const key = type + ":" + row.id;
      pool.set(key,{ key,type,row,seen:previous.seen?.[key] || "",created:row.created ?? row.saved_at });
    }
  }
  // First render must not depend on device-local IDs, insertion order or seen dates.
  const ids=Light.data?.reviewIds;
  const shared=Boolean(ids && typeof ids==="object");
  // Unmapped rows have no shared identity yet. Include them only after sync.
  if (shared) for (const key of pool.keys()) {
    if (typeof ids[key]!=="string" || !ids[key]) pool.delete(key);
  }
  const recorded=Light.data?.review?.day===home.today;
  const sameDay = previous.day===home.today && Array.isArray(previous.order) &&
    (!shared || recorded || previous.interacted || previous.index>0);
  const order = sameDay ? previous.order.filter(key=>pool.has(key)) : [];
  // A synced daily list is authoritative, even when it covers only a subset.
  // Local-only lists still grow as new entries arrive.
  const synced = sameDay && (recorded || shared);
  const remaining = new Set(synced ? [] : pool.keys());
  for (const key of order) remaining.delete(key);
  const sorted = [...remaining].map(key=>pool.get(key));
  if (shared) {
    // Daily FNV-1a rank, then canonical UUID as a deterministic tie-break.
    for (const item of sorted) {
      item.identity=ids[item.key].toLowerCase();
      let hash=2166136261;
      for (const c of home.today+":"+item.identity) hash=Math.imul(hash^c.charCodeAt(0),16777619);
      item.rank=hash>>>0;
    }
    sorted.sort((a,b)=>a.rank-b.rank || (a.identity<b.identity?-1:a.identity>b.identity?1:0));
  } else {
    sorted.sort((a,b)=>a.seen.localeCompare(b.seen) ||
      Number(!!a.row.adopted)-Number(!!b.row.adopted) || a.created-b.created);
  }
  const ideas = sorted.filter(x=>x.type==="ideas").reverse();
  const saved = sorted.filter(x=>x.type==="saved").reverse();
  while (ideas.length || saved.length) {
    const preferred = order.length%5<3 ? ideas : saved;
    order.push((preferred.pop() || ideas.pop() || saved.pop()).key);
  }
  const seen = Object.fromEntries([...pool.values()].filter(x=>x.seen).map(x=>[x.key,x.seen]));
  home.pool = pool;
  home.review = {day:home.today,order,seen,interacted:sameDay && !!previous.interacted,index:sameDay
    ? previous.order.slice(0,previous.index||0).filter(key=>pool.has(key)).length : 0};
}
function drawReview(direction=0) {
  const { order,index,seen } = home.review;
  const box = $(".ov-review"), controls = $("#ov-controls");
  const entry = home.pool.get(order[index]);
  const persist = () => {
    try { S.set(Light.key(),home.review); } catch { /* Private browsing. */ }
  };
  if (!entry) {
    if (order.length && index===order.length) {
      persist();
      box.getAnimations().forEach(animation=>animation.cancel());
      box.innerHTML='<p class="muted" role="status">今日回顾已完成</p>';
      controls.innerHTML='<button class="ov-shuffle">重新回顾</button>';
      controls.firstChild.onclick=event=>{
        if (!event.currentTarget.isConnected || event.detail>1 || home.review.index!==order.length) return;
        home.review.interacted=true;
        home.review.index=0;
        controls.replaceChildren();
        Light.save(home.review);
        drawReview();
        $("button:not(:disabled)",controls)?.focus({preventScroll:true});
      };
      if (direction) controls.firstChild.focus({preventScroll:true});
      return;
    }
    box.innerHTML = '<p class="muted">收录一篇内容，或写下一个观点，就可以在这里回顾。</p>';
    return;
  }
  const {row,type,key,created} = entry;
  const idea = type==="ideas";
  const start = index-index%5, size = Math.min(order.length-start,5);
  seen[key] = home.today;
  persist();
  if (!controls.childElementCount) {
    controls.innerHTML = `<span></span><button aria-label="上一条">${ic("left")}</button><button aria-label="下一条">${ic("right")}</button>
      <button class="ov-shuffle">${ic("refresh")}换一组</button>`;
    $$("button",controls).forEach((button,i)=>button.onclick=event=>{
      if (!button.isConnected || button.disabled || home.review.order!==order) return;
      const current = home.review.index;
      if (i===1 && current===order.length-1) {
        if (event.detail>1) return;
        button.disabled=true;
        home.review.interacted=true;
        home.review.index=order.length;
        Light.save(home.review);
        drawReview(1);
        return;
      }
      const nextGroup = current-current%5+5;
      if (i===2 && nextGroup>=order.length) return;
      home.review.interacted=true;
      home.review.index = i===2 ? nextGroup : current+(i ? 1 : -1);
      Light.save(home.review);
      drawReview(i ? 1 : -1);
    });
  }
  $("span",controls).textContent = `${index-start+1} / ${size}`;
  const last=index===order.length-1;
  const next=$$("button",controls)[1];
  next.classList.toggle("ov-shuffle",last);
  next.setAttribute("aria-label",last?"完成回顾":"下一条");
  next.innerHTML=last?"完成回顾":ic("right");
  $$("button",controls).forEach((button,i)=>button.disabled=[index===start,!last && index===start+size-1,start+size>=order.length][i]);
  const old = box.firstElementChild;
  if (direction) { hideHomeSource(); hideHomeTip(); }
  const oldStyle = direction && old ? getComputedStyle(old) : null;
  const startFrame = oldStyle && {opacity:oldStyle.opacity, transform:oldStyle.transform};
  const oldHeight = direction ? box.getBoundingClientRect().height : 0;
  const text = esc(idea ? homeTitle(row) : homeWorkTitle(row));
  const stamp = new Date(created*1000).toLocaleDateString("zh-CN",{year:"numeric",month:"long",day:"numeric"});
  box.innerHTML = `<div class="ov-card" aria-live="polite">
    <div class="ov-meta"><strong>${idea ? "我的观点" : "我的收录"}</strong><time>${stamp}</time></div>
    ${idea ? `<button class="serif" onclick="openIdeaDetail('${row.id}','overview')">${text}</button>` :
      `<a class="serif" href="${researchHref(row.id,"overview")}">${text}</a>`}
    <footer>${homeSource(row,idea)}
    ${idea ? `<button aria-haspopup="dialog" data-review-id="${esc(row.id)}" onclick="openIdeaDetail(this.dataset.reviewId,'overview')">${ic("pen")}补充想法</button>` :
      `<button onclick="homeConvert('${row.id}')">${ic("pen")}转为观点</button>`}</footer>
  </div>`;
  if (direction && old && !reduced) {
    // Keep the outgoing text visible until the incoming card takes its place.
    // A reversal starts at the current height and the live card's visual state.
    const current = box.firstElementChild;
    box.getAnimations().forEach(animation=>animation.cancel());
    const height = box.getBoundingClientRect().height;
    const timing = {duration:210,easing:"cubic-bezier(.2,.72,.25,1)"};
    box.animate([{height:oldHeight+"px"},{height:height+"px"}],timing);
    old.getAnimations().forEach(animation=>animation.cancel());
    old.inert=true;
    old.removeAttribute("aria-live");
    old.classList.add("ov-departing");
    box.append(old);
    const exit=old.animate([startFrame, {opacity:0,transform:`translateX(${-direction*9}px)`}],{duration:85,easing:"ease-out",fill:"forwards"});
    exit.finished.then(()=>old.remove(),()=>old.remove());
    current.animate([{transform:`translateX(${direction*10}px)`,opacity:0},{transform:"none",opacity:1}],
      {...timing, duration:150,delay:85,fill:"backwards"});
  }
}
function homeConvert(id) {
  const sheet = openOverlay(`<form class="intake idea-edit"><h3>转为观点</h3>
    <blockquote class="dq">${esc(homeTitle(home.saved.find(x=>x.id===id)))}</blockquote>
    <label>我的想法<textarea name="text" maxlength="30000" required></textarea></label>
    <div class="idea-edit-actions"><button type="button" class="btn ghost" onclick="closeOverlay()">取消</button><button class="btn primary">保存观点</button></div></form>`, "intake-sheet");
  const form = $("form",sheet);
  form.elements.text.focus();
  form.onsubmit = event=>{
    event.preventDefault();
    const text = form.elements.text.value.trim();
    if (!text || event.submitter?.disabled) return;
    run(async()=>{
      const save = $(".primary",form);
      save.disabled = true;
      try {
        await writeNote("/ideas","POST",{content_id:id,text});
        if (form.isConnected) closeOverlay();
        await refreshPage();
      } finally { save.disabled=false; }
    });
  };
}
