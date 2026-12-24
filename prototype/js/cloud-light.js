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
  async function refresh() {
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
      await loadImages(data,active);
      if (!active() || (CloudAccount.profileId() && CloudAccount.profileId()!==data.accountId)) return;
      if (queued || generation!==writes) data.review = state?.review;
      state=data;
    }).catch(e=>{
      if (!active()) return;
      if (e instanceof TypeError && owner && state?.accountId===owner) return;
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
      tags:m.tags??row.tags, cover:local(row.cover)||image(m.cover), author_avatar:local(row.author_avatar)||image(m.authorAvatar),
      platform:m.platform??row.platform, author:m.author??row.author,
      url:link(m.url)?m.url:"", discovered:m.createdAt??row.discovered, published:m.publishedAt??row.published, saved_at:m.savedAt??row.saved_at,
      light:m, summary:m.summary??row.summary};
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
  function link(raw) {
    try {
      const u=new URL(raw);
      if (u.protocol==='https:' && !u.username && !u.password && !u.search && !u.hash && u.hostname.includes('.') &&
          !u.port && !/(^|\.)(localhost|local|internal|lan|home|invalid|test|onion)$|^[\d.]+$/i.test(u.hostname))
        return '<a target="_blank" rel="noreferrer noopener" href="'+esc(u.href)+'">查看原文 ↗</a>';
    } catch {}
    return '';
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
    return '<section class="light-read">'+esc((m.tags||[]).map(t=>'#'+t).join(' '))+
      (summary?'<p>'+esc(summary)+'</p>':'')+section('AI 整理',esc(m.polished||''))+
      section('原文转写',esc(m.transcript||''))+section('时间轴',lines)+'</section>';
  }
  // The bridge exposes scoped digests, never file paths or public image URLs.
  const images = new Map(), missing = new Map(), changing = new Set();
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
  async function loadImages(data,active) {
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
      for (const row of Object.values(data.meta)) {
        add(row.cover,!subscriptions); add(row.authorAvatar,!subscriptions);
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
  async function checkSubscriptions() {
    const view=document.querySelector('.light-sub');
    if (!view || changing.size || document.hidden || document.querySelector('dialog[open],#overlay.on')) return;
    const owner=CloudAccount.profileId(), id=subscriptionFilter;
    if (!owner || owner!==state?.accountId) return;

    await refresh();
    if (!view.isConnected || changing.size || owner!==state?.accountId || owner!==CloudAccount.profileId() ||
        document.querySelector('dialog[open],#overlay.on') || getSelection()?.toString()) return;
    const next=subscriptions(id);
    const template=document.createElement('template');
    template.innerHTML=next;
    const replacement=template.content.firstElementChild;
    if (view.isEqualNode(replacement)) return;
    const focus=document.activeElement;
    const focused=view.contains(focus);
    const top=view.querySelector('nav').scrollTop;
    view.replaceWith(replacement);
    replacement.querySelector('nav').scrollTop=top;
    if(focused) {
      const match=[...replacement.querySelectorAll('a,button')].find(el=>
        focus.href ? el.href===focus.href : el.dataset.id===focus.dataset.id && !!el.closest('nav')===!!focus.closest('nav'));
      match?.focus({preventScroll:true});
    }
  }
  function pauseButton(c,local=false) {
    if (!local && (state.creatorPauseSupported!==true || typeof c.paused!=='boolean' || !c.revision)) return '';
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
    const next=!c.paused;
    changing.add(id);
    const controls=()=>Array.from(document.querySelectorAll('.pause-update')).filter(b=>b.dataset.id===id && b.dataset.local===local);
    controls().forEach(b=>b.setAttribute('aria-disabled','true'));
    try {
      if (native) {
        await request('/creators/'+encodeURIComponent(id),'PATCH',{paused:next});
        c.paused=next;
      } else {
        const result=await request('/cloud/light/creators/'+encodeURIComponent(id)+'/pause','POST',
          {accountId:owner,paused:next,revision:c.revision});
        if (!result.ok || owner!==CloudAccount.profileId()) throw Error();
        if (reading) await reading;
        await refresh();
      }
      if (owner!==CloudAccount.profileId()) return;
      const updated=native?c:state?.creators.find(row=>row.id===id);
      if (!updated || !!updated.paused!==next) throw Error();
      controls().forEach(b=>{
        b.dataset.paused=String(next);
        b.textContent=next?'恢复更新':'暂停更新';
        b.setAttribute('aria-label',updated.name+'，'+b.textContent);
      });
      const note=document.querySelector('.light-sub [role=status]');
      if(note?.dataset.id===id) note.textContent=notice(updated);
      toast(next?'已暂停更新，历史动态已保留':'已恢复更新，全局抓取设置不变');
    } catch { toast('未能确认更新状态，请重新核对博主资料。'); }
    finally { changing.delete(id); controls().forEach(b=>b.removeAttribute('aria-disabled')); }
  }
  const notice=c=>typeof c.paused!=='boolean'?'已订阅':c.paused?'已暂停更新，历史动态仍可查看':'已订阅，更新遵循全局抓取设置';
  async function feedAction(button,action){
    const owner=CloudAccount.profileId(),row=state?.feeds.find(f=>f.id===button.dataset.id);
    if(!owner||owner!==state.accountId||!row||button.disabled)return;
    button.disabled=true;
    try{
      await request('/cloud/light/feeds/'+encodeURIComponent(row.id)+'/action','POST',
        {accountId:owner,revision:row.revision,action,favorite:!row.favorite});
      if(owner!==CloudAccount.profileId())return;
      if(action==='bookmark'){
        row.favorite=!row.favorite;
        button.textContent=row.favorite?'取消书签':'添加书签';
        button.setAttribute('aria-pressed',String(row.favorite));
      }else{row.member=true;button.remove();toast('已收录')}
    }catch(e){toast(e.message||'请刷新后再试')}
    finally{button.disabled=false}
  }
  function subscriptions(id) {
    const current=roster();
    if (!current?.length) return '<div class="subscriptions light-sub"><section role="status">'+
      (current ? '还没有订阅博主。' : '暂时无法读取订阅名单，请稍后刷新。')+
      '</section><nav aria-label="订阅名单"></nav></div>';
    const creators=current, list=state.feeds.filter(x=>!id||x.creatorId===id)
      .sort((a,b)=>(b.publishedAt||b.createdAt||0)-(a.publishedAt||a.createdAt||0));
    const byId=new Map(creators.map(c=>[c.id,c])), selected=byId.get(id);
    const face=(c,source)=>avatar({name:c.name,hue:210,avatar:image(source)||image(c.avatar)||c.publicAvatar},true);
    const heading=selected?'<header class="light-person">'+face(selected)+'<div><h2>'+esc(selected.name)+
      '</h2><small role="status" data-id="'+esc(id)+'">'+notice(selected)+'</small>'+(selected.publicDescription?'<p>'+esc(selected.publicDescription)+'</p>':'')+'</div>'+pauseButton(selected)+'</header>':'';
    const nav=creators.map(c=>'<div class="light-person"><a aria-current="'+(c.id===id)+'" href="#/creators/'+encodeURIComponent(c.id)+'">'+face(c)+
      '<span>'+esc(c.name)+'<small>'+esc(PLATFORM[c.platform]||c.platform)+'</small></span></a>'+pauseButton(c)+'</div>').join('');
    const rows=list.map(row=>{
      const c=byId.get(row.creatorId)||{name:row.author||''}, cover=image(row.cover);
      return '<article>'+(cover?'<img class="light-thumb" src="'+cover+'" alt="" loading="lazy" onerror="this.remove()">':'')+
        '<small>'+face(c,row.authorAvatar)+esc(row.author||c.name)+' · '+esc(dateText(row.publishedAt||row.createdAt))+'</small><h3>'+
        esc(row.title)+'</h3><p>'+esc(row.summary||'')+'</p>'+link(row.url)+
        `<button type="button" class="btn sm" data-id="${esc(row.id)}" aria-pressed="${!!row.favorite}" onclick="Light.feedAction(this,'bookmark')">${row.favorite?'取消书签':'添加书签'}</button>`+
        (row.member?'':`<button type="button" class="btn sm" data-id="${esc(row.id)}" onclick="Light.feedAction(this,'add')">收录</button>`)+'</article>';
    }).join('');
    return '<div class="subscriptions light-sub"><section>'+heading+(rows||'暂无订阅内容')+
      '</section><nav aria-label="订阅名单"><a aria-current="'+(!id)+'" href="#/creators">全部动态</a>'+nav+'</nav></div>';
  }
  return {get cloudMode(){return cloudMode()},get creatorCount(){return roster()?.length ?? "—"},feedAction,retryImages,get missingImages(){return missing.size},checkSubscriptions,pauseButton,toggle,clearImages,accountImage:()=>image(state?.accountAvatar),refresh,work,idea,previous,key,save,restore,detail,subscriptions,get data(){return state}};
})();
