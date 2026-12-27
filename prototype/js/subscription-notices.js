// Pagination stays pinned to the first snapshot. Re-read the complete unaccepted
// interval so a deletion, repeated poll or failed intermediate page is harmless.
const removedSubscriptions = new Set();
const lastSeenLabel = '<div class="last-seen" role="separator">上次看到这里</div>';
let subscriptionRequest = 0;
let revealingSubscription = null;

async function revealSubscriptions(button) {
  if (revealingSubscription === button) return;
  revealingSubscription = button;
  try {
    await refreshSubscriptionData(subscriptionFilter, true);
  } finally {
    if (revealingSubscription === button) revealingSubscription = null;
  }
}

async function subscriptionDelta(key, cursor) {
  const params = new URLSearchParams({creator:key, since:cursor, limit:100});
  const rows = new Map();
  for (;;) {
    const page = await request("/subscriptions?" + params);
    for (const item of page.items) rows.set(item.id, item);
    if (!page.more) return {rows:[...rows.values()], snapshot:page.snapshot};
    const tail = page.items.at(-1);
    params.set("snapshot", page.snapshot);
    params.set("before", tail.sort_time);
    params.set("after_id", tail.id);
  }
}

async function refreshSubscriptionData(key, reveal = false) {
  if (!reveal && revealingSubscription?.isConnected) return;
  const state = subscriptionState(key), version = ++subscriptionRequest;
  const initial = state.snapshot === null;
  const [creators, delta] = await Promise.all([
    request("/creators"), initial ? loadSubscriptionPage(key) : subscriptionDelta(key, state.cursor)
  ]);
  if (version !== subscriptionRequest || route.name !== "creators" || subscriptionFilter !== key ||
      subscriptions.get(key) !== state) return;
  D.creators = creators;
  if (initial) return;
  const seen = new Set(state.rows.map(row => row.id));
  state.arrivals = delta.rows.filter(row => !seen.has(row.id) && !removedSubscriptions.has(row.id));
  if (reveal && state.arrivals.length) {
    const stream = $("#view .subscription-timeline .post-stream");
    if (!stream) return;
    const added = state.arrivals.map(normalize);
    state.boundary = state.rows[0]?.id;
    state.quiet = new Set(creators.filter(c => c.error).map(c => c.id + subscriptionIssue(c).signature));
    state.rows.unshift(...added);
    state.arrivals = [];
    $("#view .last-seen")?.remove();
    $("#view .creator-empty")?.remove();
    const first = stream.firstElementChild, top = first?.getBoundingClientRect().top;
    state.reserved = false;
    $("#view .subscription-notices").classList.remove("reserved");
    stream.insertAdjacentHTML("afterbegin", added.map(row => postCard(row,"creators")).join("") +
      (state.boundary ? lastSeenLabel : ""));
    if (first) scrollBy(0, first.getBoundingClientRect().top - top);
    $(".post-link, .timeline-article", stream)?.focus({preventScroll:true});
    scrollTo({top:0, behavior:motionPreference.matches ? "instant" : "smooth"});
  }
  if (!state.arrivals.length) state.cursor = Math.max(state.cursor, delta.snapshot);
  syncSubscriptionNotices();
}

function checkSubscriptionUpdates() {
  if (route.name !== "creators" || document.hidden || subscriptionState(subscriptionFilter).snapshot === null) return;
  refreshSubscriptionData(subscriptionFilter).catch(() => {}); // Keep reading on transient local API failures.
}
setInterval(checkSubscriptionUpdates, 15000);
document.addEventListener("visibilitychange", checkSubscriptionUpdates);

function subscriptionIssue(c) {
  // Older monitor runs stored only text. Match known diagnostics, never infer
  // a revoked credential from an empty list, timeout or login redirect.
  let code = c.error_code;
  if (c.error.startsWith("抖音没有返回该博主的作品。请在「账号登录」") ||
      c.error.startsWith("X 主页未能加载，请先在设置完成")) code = "CREDENTIAL_MISSING";
  // Older X_API_ERROR responses retain the HTTP status only in the message.
  if (c.platform === "x") {
    if (c.error.startsWith("X API 令牌无效")) code = "X_API_INVALID";
    else if (c.error.startsWith("请在设置中配置 X API")) code = "X_API_REQUIRED";
    else if (/^X API (已达到频率限制|读取失败（429）)/.test(c.error)) code = "X_API_LIMIT";
    else if (/^X API 读取失败（5\d\d）/.test(c.error)) code = "X_API_UNAVAILABLE";
    else if (c.error.startsWith("暂时无法读取 X API")) code = "X_API_TEMPORARY";
  }
  if (!code && /暂未返回|未取得可核对/.test(c.error)) code = "MONITOR_EMPTY";
  const account = c.account_key || (code?.startsWith("X_API_") ? "xapi" : "scout:");
  const message = {
    CREDENTIAL_MISSING:"未检测到登录凭据", LOGIN_REQUIRED:"需要登录", CHALLENGE:"需要完成验证",
    X_API_LIMIT:"请求过多，请稍后重试", X_API_UNAVAILABLE:"服务暂不可用，请稍后重试",
    X_API_TEMPORARY:"暂时无法同步，请稍后重试",
    X_API_REQUIRED:"尚未配置 API 令牌", X_API_INVALID:"API 令牌已失效", MONITOR_EMPTY:"暂未取得可核对的作品"
  }[code] || c.error;
  const settings = ["X_API_REQUIRED","X_API_INVALID"].includes(code) ? "xapi" :
    ["CREDENTIAL_MISSING","LOGIN_REQUIRED","CHALLENGE"].includes(code) ? "accounts" : "";
  const key = JSON.stringify([c.platform, account, code, message]);
  return {key, message, settings, signature:JSON.stringify([key,c.last_success])};
}

// Keep window scrolling for pagination and detail restoration. Clip both paint
// and hit testing at the reading edge, even before the first update arrives.
function positionSubscriptionViewport() {
  if (route.name !== "creators") return;
  const reading = $("#view .subscription-reading");
  if (!reading) return;
  const edge = parseFloat(getComputedStyle(reading).getPropertyValue("--notice-row"));
  // Layout offsets ignore the temporary translation during detail return.
  let start = 0;
  for (let node = reading; node; node = node.offsetParent) start += node.offsetTop;
  const crop = Math.max(0, edge + scrollY - start);
  reading.style.clipPath = `inset(${crop}px -24px -24px)`;
}
window.addEventListener("scroll", positionSubscriptionViewport, {passive:true});
window.addEventListener("resize", positionSubscriptionViewport);
// Tab can land on a partly clipped control without triggering native scroll.
// Programmatic focus during a reveal or a return must keep preventScroll.
document.addEventListener("keydown", event => {
  if (event.key !== "Tab" || route.name !== "creators") return;
  requestAnimationFrame(() => {
    const target = document.activeElement;
    if (!target.closest("#view .subscription-reading")) return;
    const top = target.getBoundingClientRect().top;
    const margin = parseFloat(getComputedStyle(target).scrollMarginTop);
    if (top < margin) scrollBy(0, top - margin);
  });
});

function subscriptionNoticeMarkup() {
  // Restore the existing gap before layout. Adding it after measuring scrollY
  // would animate the margin while the returning card is being positioned.
  const reserved = !Light.cloudMode && subscriptionState(subscriptionFilter).reserved;
  return `<div class="subscription-notices${reserved ? " reserved" : ""}">
    <button type="button" class="new-posts" inert aria-live="polite" aria-atomic="true"
      onclick="run(()=>revealSubscriptions(this))"><span aria-hidden="true">↑</span><strong><b></b></strong>条新帖</button>
    <section class="subscription-alert" id="subscription-alert" aria-label="订阅状态" inert>
      <div class="alert-summary">
        <span class="alert-symbol" aria-hidden="true">!</span>
        <span role="status"></span>
        <button type="button" aria-expanded="false" aria-controls="subscription-issues" onclick="toggleSubscriptionIssues(this)">展开</button>
        <button class="dismiss-error" type="button" aria-label="关闭订阅提示" onclick="dismissSubscriptionIssues()">${ic("x")}</button>
      </div>
      <div id="subscription-issues" class="issue-list" inert><div></div></div>
    </section>
  </div>`;
}

function issueDetails(groups) {
  return groups.map(({message,settings,rows}) => `<section>
    <header><strong>${esc(PLATFORM[rows[0].platform])} · ${esc(message)}</strong>
      ${settings ? `<a href="#/settings?section=${settings}">${settings==="accounts" ? "打开账号登录" : "配置 X API"}</a>` : ""}
    </header>
    ${rows.map(c=>`<div><span>${esc(c.name)}</span>
      <button type="button" data-retry="${esc(c.id)}" onclick="manageCreator(this.dataset.retry,'check')" aria-label="重试检查${esc(c.name)}">重试</button></div>`).join("")}
    </section>`).join("");
}

function setIssueExpansion(alert, open) {
  const button = $("[aria-controls=subscription-issues]", alert);
  button.setAttribute("aria-expanded",open);
  button.textContent = open ? "收起" : "展开";
  $("#subscription-issues",alert).inert = !open;
}

function positionIssueSource(alert) {
  const source = alert.source;
  if (!source?.getClientRects().length) return;
  const rect = source.getBoundingClientRect(), rail = alert.parentElement.getBoundingClientRect();
  const hidden = getComputedStyle(alert).visibility === "hidden";
  if (hidden) alert.style.transition = "none";
  alert.style.setProperty("--source-scale", ".4");
  alert.style.setProperty("--source-x", rect.left + rect.width/2 - rail.left - rail.width/2 + "px");
  alert.style.setProperty("--source-y", rect.top + rect.height/2 - rail.top - alert.offsetTop + "px");
  if (hidden) {
    alert.getBoundingClientRect();
    alert.style.removeProperty("transition");
  }
}

function toggleSubscriptionIssues(trigger) {
  const alert = $("#view .subscription-alert");
  if (alert.source === trigger && !alert.inert) return dismissSubscriptionIssues();
  const platformTrigger = trigger.matches("[data-platform],.issue-dot");
  const open = platformTrigger || $("#subscription-issues").inert;
  if (platformTrigger) {
    alert.source = trigger;
    alert.tabIntoIssues = true;
    alert.parentElement.classList.add("floating");
    alert.classList.add("anchored");
    positionIssueSource(alert);
    $("#subscription-issues > div",alert).scrollTop = 0;
  }
  setIssueExpansion(alert,open);
  syncSubscriptionNotices();
  if (platformTrigger) trigger.focus({preventScroll:true});
}

function dismissSubscriptionIssues(restore = true) {
  const alert = $("#view .subscription-alert");
  for (const c of alert.issues) localStorage.setItem("creator-error:" + c.id, subscriptionIssue(c).signature);
  const source = alert.source || $("#view .issue-dot");
  positionIssueSource(alert);
  if (restore && alert.source && !source.getClientRects().length) {
    $("#view .subscription-trigger").setAttribute("aria-expanded","true");
  }
  alert.source = null;
  syncSubscriptionNotices(true);
  if (!restore) {
    // A click on empty space clears focus after pointerdown. Let a newly
    // clicked control take focus, but keep a visible origin for blank clicks.
    requestAnimationFrame(() => {
      if (alert.inert && document.activeElement === document.body && source?.getClientRects().length)
        source.focus({preventScroll:true});
    });
    return;
  }
  (source?.getClientRects().length ? source : $("#view .subscription-trigger"))?.focus({preventScroll:true});
}

function updatePostCount(pill, count) {
  const number = $("b", pill);
  if (!count || number.textContent === String(count)) return;
  const previous = number.textContent;
  number.textContent = count;
  if (pill.inert || !previous || motionPreference.matches) return;
  const old = document.createElement("i");
  old.setAttribute("aria-hidden","true");
  old.textContent = previous;
  $("i", pill)?.remove();
  number.before(old);
  const timing = {duration:220, easing:"cubic-bezier(.2,.8,.25,1)"};
  old.animate([{opacity:1},{opacity:0,transform:"translateY(-7px)"}],timing)
    .finished.finally(() => old.remove()).catch(() => {});
  number.getAnimations().forEach(a => a.cancel());
  number.animate([{opacity:0,transform:"translateY(7px)"},{opacity:1,transform:"none"}],timing);
}

function syncSubscriptionNotices(hideCurrent = false) {
  const alert = $("#view .subscription-alert");
  if (!alert) return;
  const issues = D.creators.filter(c => c.error && (!subscriptionFilter || subscriptionFilter === c.id));
  const platforms = new Set(issues.map(c => c.platform));
  const key = alert.source?.dataset.issue || alert.source?.dataset.platform;
  if (alert.source && (!alert.source.isConnected || !platforms.has(key))) {
    alert.source = null;
    hideCurrent = true;
  }
  const scoped = alert.source ? issues.filter(c => c.platform === key) : issues;
  const groups = new Map();
  const state = subscriptionState(subscriptionFilter);
  // Keep other existing warnings from replacing a panel the reader just closed.
  // Only the displayed rows are dismissed persistently.
  if (hideCurrent) alert.quiet = new Set(issues.map(c => c.id + subscriptionIssue(c).signature));
  let unseen = false;
  for (const c of scoped) {
    const issue = subscriptionIssue(c);
    const dismissed = localStorage.getItem("creator-error:" + c.id);
    if (dismissed !== issue.signature && dismissed !== JSON.stringify([c.error,c.last_success]) &&
        !alert.quiet?.has(c.id + issue.signature) && !state.quiet?.has(c.id + issue.signature)) unseen = true;
    if (!groups.has(issue.key)) groups.set(issue.key,{...issue,rows:[]});
    groups.get(issue.key).rows.push(c);
  }
  for (const c of D.creators) if (!c.error) localStorage.removeItem("creator-error:" + c.id);
  alert.issues = scoped;
  const track = $("#view .subscription-platforms");
  $$("[data-platform]",track).forEach((button,index) => {
    const key = button.dataset.platform;
    let dot = $(`[data-issue="${CSS.escape(key)}"]`,track);
    if (!platforms.has(key)) {
      button.removeAttribute("aria-expanded");
      button.removeAttribute("aria-controls");
      button.removeAttribute("aria-description");
      if (dot === document.activeElement) button.focus({preventScroll:true});
      dot?.remove();
      return;
    }
    button.setAttribute("aria-controls","subscription-alert");
    button.setAttribute("aria-expanded",alert.source === button);
    button.setAttribute("aria-description","筛选博主并查看订阅异常");
    if (!dot) {
      dot = document.createElement("button");
      dot.className = "issue-dot";
      dot.dataset.issue = key;
      dot.style.setProperty("--slot",index+1);
      dot.setAttribute("aria-label",`查看${PLATFORM[key]}订阅异常`);
      dot.setAttribute("aria-controls","subscription-alert");
      dot.onclick = () => toggleSubscriptionIssues(dot);
      track.append(dot);
    }
    dot.setAttribute("aria-expanded", alert.source === dot);
  });
  $("#view .subscription-trigger").classList.toggle("has-issues",!!issues.length);
  const pill = $("#view .new-posts"), count = state.arrivals.length;
  if (!issues.length) state.quiet = null;
  updatePostCount(pill, count);
  const show = !!alert.source || (unseen && !count);
  const rail = alert.parentElement;
  // Give an initial warning its own space. Scroll it away with the feed.
  // Keep that space stable while a new-post button replaces it.
  if (!scrollY && !count && !alert.source) state.reserved = show;
  rail.classList.toggle("reserved", !!state.reserved);
  if (alert.source || count) rail.classList.add("floating");
  if (!alert.source && rail.classList.contains("floating")) {
    requestAnimationFrame(() => {
      Promise.allSettled(rail.getAnimations({subtree:true}).map(a => a.finished)).then(() => {
        if (alert.source) return;
        if (!state.arrivals.length) rail.classList.remove("floating");
        alert.classList.remove("anchored");
        alert.style.removeProperty("--source-x");
        alert.style.removeProperty("--source-y");
        alert.style.removeProperty("--source-scale");
      });
    });
  }
  const focused = alert.contains(document.activeElement);
  const pillFocused = document.activeElement === pill;
  pill.inert = !count || show;
  alert.inert = !show;
  if (!show) setIssueExpansion(alert,false);
  if (pillFocused && show) $("[aria-expanded]",alert).focus({preventScroll:true});
  if ((focused && !show) || (pillFocused && !show && !count)) {
    const target = count ? pill : $("#view .subscription-timeline");
    if (!count) target.tabIndex = -1;
    target.focus({preventScroll:true});
  }
  if (!show) return;
  const list = [...groups.values()];
  const title = list.length === 1 && list[0].message.length <= 16
    ? `${PLATFORM[scoped[0].platform]} · ${list[0].message}`
    : alert.source ? `${PLATFORM[key]} · 部分订阅暂未更新` : "部分订阅暂未更新";
  const summary = $(".alert-summary [role=status]",alert);
  const label = `${title}（${scoped.length} 位博主）`;
  if (summary.textContent !== label) summary.textContent = label;
  const details = $("#subscription-issues > div",alert);
  const content = issueDetails(list);
  if (details.markup !== content) {
    const retry = document.activeElement.dataset.retry;
    details.innerHTML = details.markup = content;
    if (retry && show) ($(`[data-retry="${CSS.escape(retry)}"]`,details) || $("[aria-expanded]",alert)).focus({preventScroll:true});
  }
}

document.addEventListener("keydown",event => {
  if (event.key !== "Escape" || $("#overlay.on") || event.target.closest?.(".subscription-panel")) return;
  const alert = $("#view .subscription-alert:not([inert])");
  if (!alert) return;
  if (alert.source || $("#subscription-issues").inert) dismissSubscriptionIssues();
  else {
    setIssueExpansion(alert,false);
    $("[aria-expanded]",alert).focus({preventScroll:true});
  }
});
document.addEventListener("pointerdown",event => {
  const alert = $("#view .subscription-alert:not([inert])");
  if (!alert || event.target.closest(".subscription-alert,.subscription-platforms button")) return;
  if (alert.source) dismissSubscriptionIssues(false);
  else setIssueExpansion(alert,false);
});
