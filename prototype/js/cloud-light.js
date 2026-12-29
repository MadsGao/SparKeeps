// Read-only projections. Cloud metadata never replaces the source library.
const Light = (() => {
  let state, reading, readScope, writes=0, write = Promise.resolve(), queued = 0;
  const scope = () => state?.accountId || CloudAccount.profileId();
  const key = () => scope() ? 'review:'+scope() : 'review';
  const meta = id => state?.meta?.[id] || {};
  const cloudMode = () => desktopProfile.startsWith('sync-');
  function roster() {
    if (!cloudMode()) return D.creators;
    const owner=CloudAccount.profileId();
    return state && (!owner || owner===state.accountId) ? state.creators : null;
  }
  async function refresh({overview = false, onImages} = {}) {
    const owner = CloudAccount.profileId();
    const profile = desktopProfile;
    const token = profile + ":" + (owner || "");
    if (!cloudMode() || readScope !== token) {
      reading=null;
      // The session may finish loading just after the first roster.
      if (!cloudMode() || !owner || state?.accountId!==owner || readScope!==profile+":") {
        state=null;
        clearImages();
      }
      readScope=token;
    }
    if (!cloudMode()) return;
    if (reading) return reading;
    const active=()=>reading===pending && desktopProfile===profile &&
      (!owner || owner===CloudAccount.profileId());
    const generation=writes;
    const pending = request('/cloud/light').then(async data=>{
      if (!active()) return;
      const current = CloudAccount.profileId();
      // A foreign response cannot invalidate a current account's cached roster.
      if (data.accountId && current && current!==data.accountId) return;
      if (!Array.isArray(data.creators) || !data.accountId) throw Error("账户或名单不可用");
      if (!overview) await loadImages(data,active);
      if (!active() || (CloudAccount.profileId() && CloudAccount.profileId()!==data.accountId)) return;
      if (queued || generation!==writes) data.review = state?.review;
      state=data;
      if (overview) {
        // The overview uses the local cover cache and can paint with placeholders.
        // Cloud assets are optional and never gate the local snapshot.
        loadImages(data, () => state === data && desktopProfile === profile, true)
          .then(() => { if (state === data && route.name === "overview") onImages?.(); })
          .catch(() => {});
      }
    }).catch(e=>{
      if (!active()) return;
      if ((e instanceof TypeError || e.status >= 500) && owner && state?.accountId===owner) return;
      if (e.status===401 || e.status===409 || (CloudAccount.profileId() && CloudAccount.profileId()!==state?.accountId)) clearImages();
      state=null;
    }).finally(()=>{
      if (reading===pending) reading=null;
    });
    reading=pending;
    return reading;
  }
  function work(row) {
    const m = meta('saved:'+row.id);
    if (!Object.keys(m).length) return row;
    const local=value=>typeof value==='string' && /^\/(?![\/\\])/.test(value) ? value : null;
    return {...row,kind:m.contentKind??row.kind,is_article:m.contentKind==='article'||row.is_article,
      cover:local(row.cover)||image(m.cover), author_avatar:local(row.author_avatar)||image(m.authorAvatar),
      platform:m.platform??row.platform, author:m.author??row.author,
      url:publicLink(m.url) || row.url, discovered:m.createdAt??row.discovered, published:m.publishedAt??row.published, saved_at:m.savedAt??row.saved_at,
      light:m, summary:m.summary??row.summary};
  }
  function overviewWork(row) {
    const m = meta("saved:" + row.id);
    return {...row, saved_at: m.savedAt ?? row.saved_at, author: m.author ?? row.author, platform: m.platform ?? row.platform};
  }
  function idea(row) {
    const m = {...meta('ideas:'+row.id),...meta('link:'+row.id)};
    const anchor = {...row.anchor};
    if (m.layer) anchor.layer=m.layer;
    if (m.offset!=null) anchor.offset=m.offset;
    if (m.startMs!=null) anchor.start=m.startMs/1000;
    if (m.endMs!=null) anchor.end=m.endMs/1000;
    const comments = row.comments?.map(c=>({...c,created:meta('comment:'+c.id).createdAt??c.created}));
    return {...row,comments,lightCard:row.kind==='idea' && Boolean(state?.meta?.['ideas:'+row.id]),created:meta('ideas:'+row.id).createdAt??m.createdAt??row.created,
      anchor:Object.keys(anchor).length?anchor:row.anchor};
  }
  function previous() {
    const local=S.get(key(),{}), remote=state?.review;
    if (remote?.day!==home.today) return local;
    if (remote.position===remote.order.length && remote.order.length) return {...remote,index:remote.position,complete:true,seen:local.seen};
    return {...remote,index:remote.position,seen:local.seen};
  }
  function save(review) {
    const owner=state?.accountId;
    if (!owner || !state.supported || !review.order.length) return;
    const body={day:review.day,order:[...review.order],position:review.index};
    state.review=body;
    writes++; queued++;
    write=write.then(async()=>{
      if(CloudAccount.profileId()===owner && state?.accountId===owner && state.review===body) await request('/cloud/light/review','POST',body);
    }).catch(()=>toast('回顾位置仅保存在本机，请检查同步连接。')).finally(()=>queued--);
    return write;
  }
  async function restore(owner) {
    // Never reuse a pre-backfill read or a different profile's local progress.
    if (!owner || CloudAccount.profileId()!==owner || queued) return;
    if (reading) await reading;
    const before=state;
    await refresh();
    const day=homeDate(new Date());
    if (!state || state===before || queued || owner!==state.accountId ||
        CloudAccount.profileId()!==owner || state.review?.day===day || state.conflicts) return;
    const local=S.get('review:'+owner,{});
    const valid=r=>r?.day===day && Array.isArray(r.order) && Number.isInteger(r.index) &&
      r.index>=0 && r.index<=r.order.length;
    const active=valid(local) && (local.interacted===true || local.index>0);
    const source=active ? local : S.get('review',{});
    if (!valid(source)) return;
    const order=[], seen=new Set();
    let index=0;
    for (const [i,key] of source.order.entries()) {
      const id=active ? key : state.aliases?.[key];
      if (!id || !Object.hasOwn(state.reviewIds||{},id) || seen.has(id)) continue;
      seen.add(id);
      order.push(id);
      if (i<source.index) index++;
    }
    if (order.length) await save({day,order,index});
  }
  function publicLink(raw) {
    try {
      const u = new URL(raw);
      if (u.protocol === "https:" && !u.username && !u.password && !u.search && !u.hash &&
          !u.port && u.hostname.includes(".") &&
          !/(^|\.)(localhost|local|internal|lan|home|invalid|test|onion)$|^[\d.]+$/i.test(u.hostname)) return u.href;
    } catch {}
    return "";
  }
  function detail(f) {
    const m=meta('saved:'+f.id);
    const lines=(m.cues||[]).map(c=>'<p><time>'+mmss(c.startMs/1000)+' – '+mmss(c.endMs/1000)+'</time> '+esc(c.text)+'</p>').join('');
    let summary=m.summary;
    if (summary?.trim().startsWith('{')) {
      try { const parsed=JSON.parse(summary); summary=typeof parsed.summary==='string'?parsed.summary:''; }
      catch { summary=''; }
    }
    const section=(name,body)=>body?'<details><summary>'+name+'</summary>'+body+'</details>':'';
    return '<section class="light-read">'+
      (summary?'<p>'+esc(summary)+'</p>':'')+section('AI 整理',esc(m.polished||''))+
      section('原文转写',esc(m.transcript||''))+section('时间轴',lines)+'</section>';
  }
  // The bridge exposes scoped digests, never file paths or public image URLs.
  const images = new Map(), missing = new Map(), changing = new Map();
  let imageOwner;
  function clearImages() {
    for (const url of images.values()) URL.revokeObjectURL(url);
    images.clear();
    missing.clear();
    imageOwner=null;
  }
  function image(digest) {
    return imageOwner && imageOwner===CloudAccount.profileId() ? images.get(digest) : undefined;
  }
  async function loadImages(data,active,overview = false) {
    const owner=data.accountId;
    if (owner!==imageOwner) clearImages();
    imageOwner=owner;
    const wanted=new Set(), visible=new Set();
    const add=(d,needed=true)=>{
      if(typeof d!=='string' || !/^[a-f0-9]{64}$/.test(d)) return;
      wanted.add(d);
      if(needed) visible.add(d);
    };
    if (data.assetsSupported===true) {
      add(data.accountAvatar);
      const subscriptions=location.hash.startsWith('#/creators');
      for (const c of data.creators) add(c.avatar,subscriptions);
      for (const row of data.feeds) {
        add(row.cover,subscriptions); add(row.authorAvatar,subscriptions);
      }
      const recent = overview ? new Set(D.recent.map(row => "saved:" + row.id)) : null;
      for (const [key,row] of Object.entries(data.meta)) {
        const needed = !subscriptions && (!recent || recent.has(key));
        add(row.cover,needed); add(row.authorAvatar,needed);
      }
    }
    for (const [d,url] of images) if(!wanted.has(d)) {
      URL.revokeObjectURL(url); images.delete(d);
    }
    for (const d of missing.keys()) if(!wanted.has(d)) missing.delete(d);
    const tasks=[...visible].filter(d=>!images.has(d) && !(missing.get(d)>Date.now()));
    const deadline=Date.now()+4000;
    const valid=()=>active() && imageOwner===owner && (!CloudAccount.profileId() || CloudAccount.profileId()===owner);
    async function worker() {
      while (tasks.length && valid() && Date.now()<deadline) {
        const d=tasks.shift();
        try {
          const response=await fetch('/api/v1/cloud/assets/'+d+'?accountId='+encodeURIComponent(owner),
            {headers:{'X-SparKeeps-Profile':desktopProfile},cache:'no-store',redirect:'error',mode:'same-origin',signal:AbortSignal.timeout(5000)});
          if (!response.ok || response.headers.get('content-type')!=='image/webp') throw Error();
          const blob=await response.blob();
          if (!blob.size || blob.size>1024*1024) throw Error();
          if (valid()) images.set(d,URL.createObjectURL(blob));
        } catch { if(valid()) missing.set(d,Infinity); }
      }
    }
    await Promise.all(Array.from({length:Math.min(tasks.length,6)},worker));
  }
  // Refresh only the subscription section. Never remount the shell, dialogs or review.
  async function retryImages() {
    if (reading) await reading;
    if (!state?.accountId || state.accountId!==CloudAccount.profileId()) return;
    missing.clear();
    await refresh();
  }
  // Active monitor tasks expose display fields only. Never guess between namesakes.
  let signalTimer;
  function syncSignals() {
    signalTimer = null;
    const buttons = document.querySelectorAll('.creator-signal[data-local="true"]');
    if (!buttons.length) return;
    const running = new Set();
    if (!cloudMode()) {
      for (const job of activeJobs) {
        if (job.kind !== 'monitor' || job.state !== 'running') continue;
        const matches = D.creators.filter(c => c.platform === job.platform && c.name === job.title);
        if (matches.length === 1) running.add(matches[0].id);
      }
    }
    for (const b of buttons) {
      b.classList.toggle('checking',b.dataset.paused === 'false' && running.has(b.dataset.id));
    }
    // Read the existing task snapshot only while the list is mounted.
    signalTimer = setTimeout(syncSignals,1000);
  }
  function signalLabel(name,paused) {
    return name + (paused ? '，已暂停，恢复更新' : '，更新中，暂停更新');
  }
  function signalButton(c,local) {
    if (local && !signalTimer) signalTimer = setTimeout(syncSignals,0);
    const paused = changing.get(c.id) ?? !!c.paused;
    return `<button type="button" class="pause-update creator-signal" data-id="${esc(c.id)}" data-local="${local}"
      onclick="event.stopPropagation();Light.toggle(this)" ${changing.has(c.id)?'aria-disabled="true"':''}
      data-paused="${paused}" data-action="${paused?'恢复更新':'暂停更新'}" aria-label="${esc(signalLabel(c.name,paused))}">
      <svg viewBox="0 0 18 18" aria-hidden="true" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" fill="none">
        <circle cx="9" cy="9" r="1.75" fill="currentColor" stroke="none"/>
        <g class="inner"><path d="M5.65 5.8a4.65 4.65 0 0 0 0 6.4 M12.35 5.8a4.65 4.65 0 0 1 0 6.4"/></g>
        <g class="outer"><path d="M3.35 3.55a7.85 7.85 0 0 0 0 10.9 M14.65 3.55a7.85 7.85 0 0 1 0 10.9"/></g>
        <path class="slash" d="M2.5 2.5l13 13" stroke-width="1.8"/>
      </svg></button>`;
  }
  function pauseButton(c,local=false,list=false) {
    if (!local && (state?.creatorPauseSupported!==true || typeof c.paused!=='boolean' || !c.revision)) return '';
    if (list) return signalButton(c,local);
    const action=c.paused?'恢复更新':'暂停更新';
    return '<button type="button" class="btn sm pause-update" data-local="'+local+'" data-id="'+esc(c.id)+
      '" data-paused="'+!!c.paused+'" aria-label="'+esc(c.name)+'，'+action+'" onclick="Light.toggle(this)">'+action+'</button>';
  }
  async function toggle(button) {
    const {id,local,paused}=button.dataset;
    const native=local==='true', owner=CloudAccount.profileId();
    const c=(native?D.creators:state?.creators)?.find(row=>row.id===id);
    if (!c || changing.has(id) || String(!!c.paused)!==paused) return;
    if (!native && (!owner || owner!==state.accountId || !state.creatorPauseSupported || !c.revision)) return;
    const profile=desktopProfile;
    const current=()=>profile===desktopProfile && owner===CloudAccount.profileId();
    const next=!c.paused;
    changing.set(id,next);
    const controls=()=>Array.from(document.querySelectorAll('.pause-update')).filter(b=>b.dataset.id===id && b.dataset.local===local);
    function paint(row,value) {
      const action=value?'恢复更新':'暂停更新';
      controls().forEach(b=>{
        b.dataset.paused=String(value);
        if (b.classList.contains('creator-signal')) {
          if (value) b.classList.remove('checking');
          b.dataset.action=action;
          b.setAttribute('aria-label',signalLabel(row.name,value));
        } else {
          b.textContent=action;
          b.setAttribute('aria-label',row.name+'，'+action);
        }
      });
    }
    controls().forEach(b=>b.setAttribute('aria-disabled','true'));
    paint(c,next);
    try {
      if (native) {
        const result=await request('/creators/'+encodeURIComponent(id),'PATCH',{paused:next});
        if (!result?.ok) throw Error();
        if (!current()) return;
        const row=D.creators.find(row=>row.id===id);
        if (row) row.paused=next;
      } else {
        const result=await request('/cloud/light/creators/'+encodeURIComponent(id)+'/pause','POST',
          {accountId:owner,paused:next,revision:c.revision});
        if (!result.ok || !current()) throw Error();
        if (reading) await reading;
        await refresh();
      }
      if (!current()) return;
      const updated=(native?D.creators:state?.creators)?.find(row=>row.id===id);
      if (!updated || !!updated.paused!==next) throw Error();
      paint(updated,next);
      toast(next?'已暂停更新，历史动态已保留':'已恢复更新，全局抓取设置不变');
    } catch {
      if (!current()) return;
      paint(c,paused==='true');
      toast('未能确认更新状态，请重新核对博主资料。');
    }
    finally { changing.delete(id); controls().forEach(b=>b.removeAttribute('aria-disabled')); }
  }
  function creators() {
    if (!cloudMode()) return [];
    return (roster() || []).map(c => ({
      ...c, platform: c.platform === "xiaohongshu" ? "xhs" : c.platform,
      url: publicLink(c.url), bio: c.publicDescription, avatar: image(c.avatar) || publicLink(c.publicAvatar),
    }));
  }

  function feedEntry(id, creator) {
    if (!id.startsWith("cloud-feed-") || !cloudMode() || !roster()) return null;
    const row = state.feeds.find(entry => "cloud-feed-" + encodeURIComponent(state.accountId) + "-" + entry.id === id);
    return row ? normalizeFeed(row, creator || creators().find(c => c.id === row.creatorId)) : null;
  }

  function normalizeFeed(row, creator) {
    const id = "cloud-feed-" + encodeURIComponent(state.accountId) + "-" + row.id;
    const url = publicLink(row.url);
    const platform = creator?.platform || "";
    const playable = window.onlinePlayer.describe({platform, url});
    const cover = image(row.cover);
    const kind = row.contentKind === "video" || playable ? "video" :
      row.contentKind === "image" && cover ? "image" : "text";
    const copy = row.summary || "";
    return normalize({
      id, cloudFeedId: row.id, creator_id: row.creatorId, platform, url, kind, cover,
      title: row.title || "未命名动态", author: row.author || creator?.name || "",
      author_avatar: image(row.authorAvatar) || creator?.avatar,
      body: copy, description: copy, post_body: copy, post_description: copy,
      published: row.publishedAt, discovered: row.createdAt, favorite: Boolean(row.favorite),
      images: kind === "image" ? [cover] : [],
      reading: {version: 0, percent: 0},
    });
  }

  function subscriptionRows(id) {
    const snapshot = state;
    if (!snapshot || !roster()) return [];
    const creatorById = new Map(creators().map(c => [c.id, c]));
    const rows = snapshot.feeds.filter(row => !id || row.creatorId === id)
      .sort((a,b) => (b.publishedAt || b.createdAt || 0) - (a.publishedAt || a.createdAt || 0));
    const selected = rows.map(row => {
      const creator = creatorById.get(row.creatorId);
      const projected = normalizeFeed(row, creator);
      if (!row.contentId) return projected;
      const stored = D.contents.find(work => work.id === row.contentId);
      // The bridge supplies the actual content ID. Cards can use light fields while
      // the shared reader and player load the full record through /contents.
      return normalize({...projected, ...stored, id: row.contentId,
        cloudFeedId: row.id, creator_id: row.creatorId, favorite: Boolean(row.favorite),
        cloudMember: true, platform: stored?.platform && stored.platform !== "cloud" ? stored.platform : projected.platform,
        kind: !stored || stored.platform === "cloud" ? projected.kind : stored.kind,
        cover: stored?.cover || projected.cover, url: stored?.url || projected.url});
    });
    return [...new Map(selected.map(row => [row.id, row])).values()];
  }

  const writingFeeds = new Set();
  async function feedAction(work, action, button) {
    const owner = CloudAccount.profileId();
    const row = state?.feeds.find(f => f.id === work.cloudFeedId);
    if (!cloudMode() || !owner || owner !== state?.accountId || !row ||
        writingFeeds.has(row.id) || (action === "add" && row.member)) return;
    const profile = desktopProfile;
    const current = () => cloudMode() && desktopProfile === profile && CloudAccount.profileId() === owner;
    writingFeeds.add(row.id);
    if (button) button.disabled = true;
    try {
      await request("/cloud/light/feeds/" + encodeURIComponent(row.id) + "/action", "POST",
        {accountId: owner, revision: row.revision, action, favorite: !row.favorite});
      if (!current()) return;
      if (reading) await reading;
      await refresh();
      if (!current()) return;
      if (action === "add" && route.name === "research" && route.arg === work.id) {
        const saved = state?.feeds.find(f => f.id === row.id)?.contentId;
        if (saved) {
          const next = researchHref(encodeURIComponent(saved), "creators");
          researchQueue = researchQueue.map(id => id === work.id ? saved : id);
          if (returnPosition?.id === work.id) Object.assign(returnPosition, {
            id: saved, href: next, selector: '[data-feed-id="' + CSS.escape(saved) + '"]',
          });
          location.replace(next);
        }
      } else if (route.name === "creators") {
        await refreshPage();
      } else {
        await refreshResearchDocument();
      }
      toast(action === "add" ? "已收录" : row.favorite ? "已取消书签" : "已添加书签");
    } catch (e) {
      toast(e.message || "请刷新后再试");
    } finally {
      writingFeeds.delete(row.id);
      if (button) button.disabled = false;
    }
  }

  return {overviewWork, get cloudMode(){return cloudMode()},get creatorCount(){return roster()?.length ?? "—"},
    creators, feedEntry, subscriptionRows, feedAction, retryImages, get missingImages(){return missing.size},
    pauseButton,toggle,clearImages,accountImage:()=>image(state?.accountAvatar),
    refresh,work,idea,previous,key,save,restore,detail,get data(){return state}};
})();
