// Show the link immediately when mobile sharing includes surrounding copy.
document.addEventListener("paste", event => {
  if (!event.target.matches(".add-creator input[name='url'], .subscription-first-form input[name='url']")) return;
  const links = event.clipboardData.getData("text/plain").match(/https?:\/\/[^\s<>"'`，。；、！？：）】》」』]+/gi);
  if (links?.length !== 1) return;
  event.preventDefault();
  event.target.value = links[0].replace(/[.,;!?\)\]]+$/, "");
});

// 博主监测由内容库顶部打开
async function openCreators() {
  await run(async () => {
    D.creators = await request("/creators");
    openOverlay(`<header class="cs-head"><div><h3 class="serif">博主监测</h3><p class="muted">首次添加回溯最近 20 条作品，后续更新出现在博主页。</p></div>
      <button class="ibtn" onclick="closeOverlay()">${ic("x")}</button></header>
    <form class="add-creator" onsubmit="event.preventDefault(); addCreator(this)">
      <label class="input">${ic("link")}<input name="url" required placeholder="粘贴博主主页链接"></label><button class="btn primary">添加</button></form>
    ${D.creators.some((c) => c.error) ? '<div class="notice">部分博主暂未更新。<a href="#/creators" onclick="closeOverlay()">查看订阅状态</a></div>' : ""}
    <div class="cs-list">${D.creators.map((c) => `<div class="cs-row"><span class="ct-who">${avatar({ hue: 210 })}<span><b>${esc(c.name)}</b><small>${Object.hasOwn(PLATFORM,c.platform) ? pfIcon(PLATFORM[c.platform])+esc(PLATFORM[c.platform]) : ""}</small></span></span>
      <span><span class="weeks" title="近 7 周，检查到新作品的周亮起">${(c.weeks || []).map((week) => `<i class="${week ? "on" : ""}"></i>`).join("")}</span>
      <select class="btn sm" aria-label="${esc(c.name)}检查间隔" onchange="manageCreator('${c.id}', 'interval', this.value)">${[6, 12, 24, 48, 72, 168].map((hours) => `<option value="${hours}" ${hours === c.interval_hours ? "selected" : ""}>${hours} 小时</option>`).join("")}</select></span>
      <span class="state ${c.paused ? "" : c.error ? "down" : "up"}">${c.paused ? "已暂停" : c.error ? "读取失败" : "监测中"}</span>
      <span class="muted" title="${esc(c.error)}">${c.last_success ? dateText(c.last_success) : "等待检查"}</span>
      <span class="cs-actions"><button class="ibtn" title="立即检查" onclick="manageCreator('${c.id}', 'check')">${ic("refresh")}</button><button class="btn sm" onclick="manageCreator('${c.id}', 'pause', ${!c.paused})">${c.paused ? "恢复" : "暂停"}</button></span>
    </div>`).join("") || '<p class="muted">添加一个博主开始监测。</p>'}</div>`, "creators-sheet");
  });
}
function addCreator(form) {
  const button = form.querySelector('button[type="submit"], button:not([type])');
  if (button.disabled) return;
  button.disabled = true;
  run(async () => {
    try {
      const result = await request("/creators", "POST", { url: new FormData(form).get("url") });
      toast("已添加，正在检查");
      followJob(result.job_id, () => refreshSubscriptionsAfterCheck(true));
      if (form.closest(".subscription-panel, .subscription-empty")) {
        if (route.name === "creators") await refreshPage();
      } else if (form.isConnected) {
        await openCreators();
      }
    } finally {
      button.disabled = false;
    }
  });
}
function manageCreator(id, action, value) {
  run(async () => {
    const path = "/creators/" + id;
    if (action === "check") {
      const result = await request(path + "/check", "POST");
      toast("已安排检查"); followJob(result.job_id, () => refreshSubscriptionsAfterCheck());
    } else {
      await request(path, "PATCH", action === "pause" ? { paused: value } : { interval_hours: Number(value) });
      await openCreators();
    }
  });
}

async function refreshSubscriptionsAfterCheck(added = false) {
  if (route.name === "creators") {
    const state = subscriptionState(subscriptionFilter);
    if (added && !state.rows.length && !state.arrivals.length) {
      subscriptions.delete(subscriptionFilter);
      await refreshPage();
    } else await refreshSubscriptionData(subscriptionFilter);
  }
  if ($(".creators-sheet")) await openCreators();
}
