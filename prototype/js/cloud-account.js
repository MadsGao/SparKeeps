// The desktop host owns the session credential.
window.CloudAccount = (() => {
  const dialog = document.createElement('dialog');
  dialog.id = 'cloud-account';
  dialog.setAttribute('aria-labelledby','cloud-title');
  document.body.append(dialog);
  const find = selector => dialog.querySelector(selector);
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const button = (id,label) => '<button type="button" data-go="'+id+'">'+label+'</button>';
  const titles = {enable:'开启云同步',login:'登录灵感库',register:'注册账户',reset:'找回密码',profile:'个人资料',renew:'年度会员',help:'帮助与反馈',compare:'核对同步冲突'};
  let entry, api, account = {}, email = '', mode, busy = false, revision = 0;
  const status = () => account.reviews?.length ? '有 '+account.reviews.length+' 条本机修改未上传' : account.incomplete?.length ? account.incomplete.length+' 篇文稿未完整同步' : !account.enabled ? '云同步未开启' : account.automatic===false ? '自动同步已关闭' : account.offline ? '离线 · '+(account.pending ?? '—')+' 条待同步' : account.legacyPending ? '旧版修改待核对' : account.history?.missing ? account.history.missing+' 张图片缓存缺失' : account.history?.review || account.history?.renew || account.history?.waiting ? '本机资料待处理' : account.issues ? account.issues+' 项需处理' :
    account.pending ? account.pending+' 条待同步' : '已同步 '+(account.used ?? '—')+' 条';
  const quota = () => status()+' · '+(account.used??'—')+' / '+(account.limit??'不限');
  let conflicts = [], index = 0, choice = '';
  const decisions = {local:'保留本机版本',remote:'采用云端版本',keep:'保留云端内容',delete:'确认删除'};
  const describe = body => {
    if (body == null) return '已删除';
    if (body.day && Array.isArray(body.order)) return body.day+' · 今日回顾 '+body.position+' / '+body.order.length;
    if (typeof body.paused === 'boolean') return (body.name || '订阅')+' · '+(body.paused?'已暂停':'接收更新');
    return [body.title,body.text,body.quote,body.tags?.join('、'),body.segments?.map(x=>x.text).join('\n')]
      .filter(Boolean).join('\n') || JSON.stringify(body);
  };
  async function readConflicts() {
    const [edits,deletes,metadata] = await Promise.all([api('/conflicts'),api('/deletions'),api('/light/conflicts')]);
    return [...edits,...deletes,...metadata.map(row=>({...row,light:true,rev:row.revision}))];
  }
  function renderConflict() {
    const row = conflicts[index], panel = find('#cloud-review');
    if(account.reviews?.length){
      panel.innerHTML='<p>'+status()+'</p>'+button('changes','查看修改');
    }
    if (!row) {
      if(account.reviews?.length)return;
      panel.textContent = '暂无版本冲突。若仍有待发内容，请检查网络和剩余额度。';
      return;
    }
    const deletion = 'body' in row;
    function line(title,value) {
      const label = document.createElement('strong'), text = document.createElement('p');
      label.textContent = title;
      text.textContent = value;
      panel.append(label,text);
    }
    line('第 '+(index+1)+' / '+conflicts.length+' 项 · 云端版本 '+row.rev,
      deletion ? '本机已删除，云端有变化。' : '两端内容不同，确认后才会采用所选版本。');
    if (!deletion) line('本机',describe(row.local));
    line('云端',describe(deletion ? row.body : row.remote));
    for (const child of row.children || []) line('关联内容 · '+child.state,child.excerpt || describe(child.body));
    if (row.count && !row.children) line('关联内容',row.count+' 项将受影响');
    const controls = document.createElement('div');
    if (choice) {
      line('请再次确认',decisions[choice]+'。此操作会替换另一版本。');
      controls.innerHTML = button('cancel-choice','重新选择')+button('confirm-choice','确认并同步');
    } else {
      const options = deletion ? ['keep','delete'] : row.remote == null ? ['remote'] : ['local','remote'];
      if (row.remote === null) line('云端已删除','请先复制需要保留的本机文字，再决定是否接受删除。');
      controls.innerHTML = options.map(key=>button('pick-'+key,decisions[key])).join('');
      if (conflicts.length>1) controls.innerHTML += button('next-conflict','下一项');
    }
    panel.append(controls);
  }
  async function review(action) {
    const selected = conflicts[index];
    if (action === 'review') {
      await refresh();
      conflicts = await readConflicts();
      index = 0;
    } else if (action === 'next-conflict') {
      index = (index+1)%conflicts.length;
    } else if (action === 'confirm-choice') {
      if (!choice || !selected) return;
      await api('/sync',{});
      const rows = await readConflicts();
      const current = rows.find(row=>row.key===selected.key && row.light===selected.light);
      if (JSON.stringify(current)!==JSON.stringify(selected)) {
        conflicts = rows;
        index = Math.max(0,rows.indexOf(current));
        throw Object.assign(new Error('版本已变化，请重新核对。'),{status:409});
      }
      const {epoch,rev,version,key,local} = selected;
      const deletion = 'body' in selected;
      if (selected.light) {
        await api('/light/resolve',{accountId:account.accountId,version,choice});
        await Light.refresh();
      } else await api('/objects/'+encodeURIComponent(key)+(deletion?'/decision':'/resolve'),
        deletion ? {epoch,rev,version,choice} : {epoch,rev,local,choice});
      await refresh();
      conflicts = await readConflicts();
      index = 0;
      await refresh();
    }
    choice = action.startsWith('pick-') ? action.slice(5) : '';
    busy = false;
    show('compare');
  }
  const summary = () => account.accountId ? status() : '未登录';
  function paint() {
    document.querySelectorAll('[data-cloud-status]').forEach(el=>el.textContent=summary());
    SparkProfile.rail(entry,account);
    updateSyncTasks(account);
  }
  const localKey=id=>'sk.local-avatar.'+id;
  let readVersion=0;
  async function refresh() {
    const version=++readVersion;
    const session = await api('/session');
    if(version!==readVersion)return;
    if (account.accountId !== undefined && session.accountId !== account.accountId) {
      if (desktop) Light.clearImages?.();
      account={};paint();document.querySelector('#sk-profile').close();
      return location.reload();
    }
    session.image='';
    if(session.accountId&&!session.enabled){
      try{session.image=localStorage.getItem(localKey(session.accountId))||''}catch{}
    }else if(session.accountId&&session.digest){
      const previous=session.accountId===account.accountId?account.image:'';
      if(previous&&account.digest===session.digest&&!account.photoUnavailable)session.image=previous;
      else try{
        // Retain decoded bytes for this session. A failed replacement must not
        // invalidate the previous avatar or send another request on each paint.
        const url='/api/v1/cloud/assets/'+session.digest+'?accountId='+encodeURIComponent(session.accountId);
        const response=await fetch(url,{headers:{'X-SparKeeps-Profile':desktopProfile}});
        if(!response.ok)throw Error();
        const blob=await response.blob();
        if(blob.type!=='image/webp'||blob.size>98304)throw Error();
        const image=await new Promise((resolve,reject)=>{
          const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=reject;
          reader.readAsDataURL(blob);
        });
        const img=new Image();img.src=image;await img.decode();session.image=image;
      }catch{
        session.photoUnavailable=true;
        session.image=previous;
      }
      if(version!==readVersion)return;
    }
    account = session;
    SparkProfile.paint(account);
    paint();
  }
  const desktop = true;
  const afterLogin='lgk-import-check';
  const purchaseReturn='lgk-pro-return';
  let purchaseSource=null;
  function loginForPurchase(source) {
    purchaseSource=source;
    show('login');
  }
  async function refreshMembership(id) {
    if(!id||account.accountId!==id||!account.enabled)throw new Error('请先核对同步账户。');
    const me=await api('/me');
    if(me.accountId!==id)throw new Error('账户已切换，请重新打开个人资料。');
    await refresh();
    if(account.accountId!==id||!account.enabled)throw new Error('账户已切换，请重新打开个人资料。');
    return account;
  }
  function close() {
    if (busy || !dialog.open) return;
    purchaseSource=null;
    const id = ++revision;
    dialog.classList.remove('visible');
    const finish = () => {
      if (id !== revision) return;
      dialog.close();
      dialog.replaceChildren();
      (document.querySelector('#early-support[open] [data-pro=login]')||document.querySelector('#sk-profile[open] .acPrimary')||entry).focus({preventScroll:true});
    };
    if (motion.matches) finish();
    else setTimeout(finish,190);
  }
  function concealPanel() {
    const panel = document.querySelector('#view');
    if (!panel) return () => {};
    const visibility = panel.style.visibility;
    const inert = panel.inert;
    panel.style.visibility = 'hidden';
    panel.inert = true;
    overviewLoad?.cancel();
    return () => {
      panel.style.visibility = visibility;
      panel.inert = inert;
      if (route.name === 'overview') refreshOverview(true);
    };
  }
  function openProfile(settings=false){
    const trigger=document.activeElement;
    const id=account.accountId;
    const send=(path,data={})=>api(path,{...data,accountId:id});
    return SparkProfile.open({
      boundary:'编辑会立即保存在本机。网页和其他设备会在同步后看到修改。',
      present: p=>CloudUI.present(p,settings,show,status),
      read:async()=>{await refresh();return account},
      edit:data=>send('/profile',data),toggle:(enabled,time)=>send('/automatic',time===undefined?{enabled}:{enabled,time}),
      retryImages:runId=>send('/assets/retry?runId='+encodeURIComponent(runId),{confirm:true}),
      progress:()=>api('/progress'),
      sync:runId=>send('/sync'+(runId?'?runId='+encodeURIComponent(runId):'')),
      decide:(version,choice)=>send('/history/resolve',{version,choice,confirm:true}),
      authorize:async()=>{if(confirm('确认将本机作品、观点、文稿、订阅、封面和头像持续同步至 '+account.email+'？不上传音视频文件。')){await send('/history',{confirm:true});await send('/sync')}},
      restore:async box=>{
        const plan=await api('/restore/preview');
        if(plan.scope[0]!==id)return;
        box.replaceChildren();
        if(account.reviews?.length)box.innerHTML='<button type="button" data-act="resolve">'+status()+' · 查看修改</button>';
        const skipped=plan.review.length+plan.protected.length;
        const summary=document.createElement('p');summary.textContent='旧版书签与阅读状态可恢复 '+plan.changes.length+' 条，跳过 '+skipped+' 条。其他设备未上传的修改无法核实。';box.append(summary);
        const list=document.createElement('details');list.innerHTML='<summary>查看差异和跳过项</summary>';
        const desc=v=>[v.favorite?'有书签':'无书签',v.readAt?'已读':'待阅',v.ignored?'已忽略':''].filter(Boolean).join('、');
        for(const x of plan.changes){const line=document.createElement('p');line.textContent=(x.title||x.originalId)+'　'+desc(x.local)+' → '+desc(x.proposed);list.append(line)}
        for(const key of [...plan.review,...plan.protected]){const line=document.createElement('p');line.textContent='跳过 · '+(plan.titles?.[key]||'来源或修改无法确认');list.append(line)}
        box.append(list);
        if(!plan.changes.length)return;
        const ok=document.createElement('button');ok.textContent='确认以本机为准';box.append(ok);
        ok.onclick=async()=>{ok.disabled=true;try{await send('/restore',{token:plan.token,source:'original-library',confirm:true});await send('/sync');await refresh();box.textContent='已按选择处理'}catch{box.textContent='版本已变化，请重新核对'}};
      },
      review:()=>{show('compare');act('review')},
      logout:async()=>{
        const restorePanel = concealPanel();
        let result;
        try {
          result = await api('/logout',{});
        } catch (error) {
          if (error.code !== "PROFILE_CHANGED") restorePanel();
          throw error;
        }
        if(!result.revoked||!result.cleared){
          try{sessionStorage.setItem('cloud-logout-warning','已退出本机，未上传的修改已保留。请稍后核对云端会话。')}catch{}
        }
        Light.clearImages?.();location.reload()
      }
    },trigger)
  }
  function show(next) {
    if (busy) return;
    email = find('[name=email]')?.value ?? email;
    mode = next==='profile' && !account.enabled ? 'enable' : next;
    if(mode==="profile"){if(dialog.open)dialog.close();return openProfile()}
    ++revision;
    const auth = ['login','register','reset'].includes(mode);
    const login = mode === 'login', reset = mode === 'reset';
    const until = account.unlimitedUntil;
    const membership = until ? new Date(until).toLocaleDateString('zh-CN')+' 到期' : '未开通';
    let content;
    if (auth) {
      content = '<label>邮箱<input required type="email" name="email" autocomplete="email" placeholder="name@example.com"></label>'+
        (!login ? '<label>邮箱验证码<span><input name="code" required inputmode="numeric" pattern="[0-9]{6}" autocomplete="one-time-code" placeholder="6 位数字">'+button('code','获取验证码')+'</span></label><small role="status"></small>' : '')+
        '<label>'+(reset?'新密码':'密码')+'<input type="password" name="password" required minlength="8" maxlength="128" autocomplete="'+(login?'current-password':'new-password')+'" placeholder="至少 8 位"></label>'+
        (reset ? '' : '<p>'+(desktop?'登录后可选择开启云同步，本机历史资料需明确授权。':'本机资料不会自动导入。')+'收录作品和观点卡共用 200 条免费额度，评论与划线不占额度。</p>')+
        '<button class="cloud-primary">'+(login?'登录':reset?'重置密码':'验证并注册')+'</button><footer>'+
        (login ? button('register','注册账户')+button('reset','忘记密码？') : button('login','返回登录'))+'</footer>';
    } else if (mode === 'enable') {
      content = '<strong id="cloud-email"></strong><p>开启后将切换到这个账户的独立资料库，首次立即同步，以后每天按本机时间同步其中的作品与观点。退出登录后回到本机资料库。</p>'+
        '<p>请核对邮箱。仅在勾选后，持续上传本机历史作品、笔记、文稿、订阅、封面与头像，不含音视频文件。</p><label><input type="checkbox" name="history">同步本机历史资料到此账户</label>'+
        '<button class="cloud-primary" type="button" data-go="activate">开启云同步</button>'+
        '<footer>'+button('logout','退出登录')+button('close','暂不开启')+'</footer>';
    } else if (mode === 'compare') {
      content = '<div id="cloud-review"></div>'+button('profile','返回个人资料');
    } else {
      content = (mode === 'renew' ? '<p>'+membership+'。按年手动续费，到期不自动扣款。暂未开放支付。</p>' :
        '<p>同步异常时，请先检查网络连接，再点「立即同步」。反馈时请附上操作步骤和错误提示，隐去私人资料。</p>'+button('support','打开更新与新功能'))+button('profile','返回个人资料');
    }
    dialog.innerHTML = '<form><header><h2 id="cloud-title">'+titles[mode]+'</h2><button type="button" aria-label="关闭" data-go="close">×</button></header>'+content+'<p role="alert"></p></form>';
    if (mode==='compare') renderConflict();
    if (auth) find('[name=email]').value = email;
    if (find('#cloud-email')) {
      find('#cloud-email').textContent = account.email;
    }
    if (!dialog.open) {
      const box = entry.getBoundingClientRect();
      dialog.style.transformOrigin = (box.x+box.width/2-innerWidth/2+200)+'px '+(box.y-innerHeight/2+220)+'px';
      dialog.showModal();
      void dialog.offsetWidth;
    } else if (!motion.matches) {
      find('form').animate([{opacity:.65,transform:'translateY(3px)'},{opacity:1,transform:'none'}],{duration:145});
    }
    dialog.classList.add('visible');
    find('input:not([type=checkbox]),#cloud-review button,button[data-go=profile],button[data-go=later],button[data-go=activate]')?.focus({preventScroll:true});
  }
  async function act(action) {
    if (busy) return;
    if (action === 'close') return close();
    if(action==='changes'){
      dialog.close();await openProfile();
      if(account.reviews?.length)document.querySelector('#sk-profile .alert [data-act=resolve]')?.click();return
    }
    if (Object.hasOwn(titles,action)) return show(action);
    if (action === 'support') { close(); return setTimeout(()=>{if(!dialog.open) window.openSupportDialog?.()},205); }
    const form = find('form'), data = Object.fromEntries(new FormData(form));
    const message = find('[role=alert]');
    busy = true;
    const restorePanel = desktop && (action === 'logout' || action === 'activate') ? concealPanel() : null;
    let reloading = false;
    message.textContent = '处理中…';
    try {
      if (action === 'review' || mode === 'compare') return await review(action);
      if (action === 'code') {
        find('[role=status]').textContent='';
        find('[name=code]').value='';
        if (!find('[name=email]').reportValidity()) { message.textContent=''; return; }
        await api(mode==='reset'?'/reset-code':'/code',{email:data.email});
        find('[role=status]').textContent = '请查收邮件，输入 6 位验证码。';
        message.textContent = '';
        find('[name=code]').focus();
      } else {
        const authResult = action==='activate'
          ? await api('/enable',{accountId:account.accountId,confirm:true,history:!!find('[name=history]')?.checked})
          : await api('/'+(action==='logout'?'logout':mode),action==='logout'?{}:data);
        if (mode==='reset') {
          busy = false;
          show('login');
          find('[role=alert]').textContent='密码已重置，请重新登录。';
        } else {
          if (action==='logout' && (!authResult.revoked || !authResult.cleared)) {
            sessionStorage.setItem('cloud-logout-warning', !authResult.revoked ?
              '本机已退出，未能确认云端会话已撤销。' : '云端已退出，登录信息未完全清除。');
          }
          if (desktop && authResult?.accountId && action!=='logout') {
            try {
              sessionStorage.setItem(afterLogin,authResult.accountId);
              if(purchaseSource && (mode==='login'||mode==='register')){
                sessionStorage.setItem(purchaseReturn,JSON.stringify({accountId:authResult.accountId,source:purchaseSource}));
              } else sessionStorage.removeItem(purchaseReturn);
            } catch { /* Profile also has a manual entry. */ }
          }
          reloading = true;
          if (desktop) Light.clearImages?.();
          location.replace(location.pathname+location.search+'#/overview');
          location.reload();
        }
      }
    } catch (err) {
      if (err.code === "PROFILE_CHANGED") reloading = true;
      if (mode === 'compare' && err.status === 409) {
        choice = '';
        conflicts = await readConflicts().catch(()=>[]);
        index = 0;
        busy = false;
        show('compare');
        find('[role=alert]').textContent = '版本已变化，未应用选择。请重新核对。';
      } else {
        message.textContent = err.message;
      }
    }
    finally {
      if (!reloading) restorePanel?.();
      busy = false;
    }
  }
  dialog.oncancel = event => { event.preventDefault(); close(); };
  dialog.onkeydown = event => {
    event.stopPropagation();
    if (event.key === 'Escape') { event.preventDefault(); close(); }
  };
  dialog.onclick = event => {
    const action = event.target.closest('[data-go]')?.dataset.go;
    if (action) act(action);
    else if (event.target === dialog) close();
  };
  dialog.onsubmit = event => { event.preventDefault(); act('submit'); };
  setInterval(() => {
    if (entry?.isConnected && account.accountId && !busy && !document.hidden) {
      refresh().catch(() => { account.offline = true; paint(); });
    }
  }, 5000);
  async function open(settings=false) {
    try {
      await refresh();
      if (account.enabled && account.accountId) return await openProfile(settings);
      CloudUI.local(account,settings,show,async (id,data)=>{
        const current=await api('/session');
        if(current.accountId!==id||account.accountId!==id||current.enabled)throw Error('账户已变化，请重新打开个人资料');
        const image='data:image/webp;base64,'+data;
        localStorage.setItem(localKey(id),image);
        account.image=image;paint();
      });
    } catch { toast('本机同步服务不可用，请稍后重试'); }
  }
  return {open,loginForPurchase,refreshMembership,status:summary,profileId: () => account.enabled ? account.accountId : null, mount() {
    api = ((path,body)=>request('/cloud'+path,body===undefined?'GET':'POST',body));
    entry = document.getElementById('cloud-entry');
    entry.onclick = () => account.accountId?open():show('login');
    entry.setAttribute('aria-controls','sk-profile');
    paint();
    const warning=sessionStorage.getItem('cloud-logout-warning');
    if (warning) { sessionStorage.removeItem('cloud-logout-warning'); toast(warning); }
    refresh().then(()=>{
      if (!desktop || !account.accountId || dialog.open) return;
      const expected=sessionStorage.getItem(afterLogin);
      sessionStorage.removeItem(afterLogin);
      const saved=sessionStorage.getItem(purchaseReturn);
      sessionStorage.removeItem(purchaseReturn);
      if(expected!==account.accountId)return;
      if(saved){
        let intent;
        try { intent=JSON.parse(saved); } catch { /* Invalid navigation state is ignored. */ }
        if(intent?.accountId===expected && ['profile','cloud','settings'].includes(intent.source)){
          return open(intent.source==='settings'?true:intent.source==='cloud'?'cloud':false).then(()=>{
            if(account.accountId===expected)CloudUI.resumePurchase(account);
          });
        }
      }
      if(!account.enabled)return show('enable');
    }).catch(()=>{entry.title='本机同步服务不可用'});
  }};
})();
