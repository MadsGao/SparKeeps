// The desktop host owns the session credential.
window.CloudAccount = (() => {
  const dialog = document.createElement('dialog');
  dialog.id = 'cloud-account';
  dialog.setAttribute('aria-labelledby','cloud-title');
  document.body.append(dialog);
  const find = selector => dialog.querySelector(selector);
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const button = (id,label) => '<button type="button" data-go="'+id+'">'+label+'</button>';
  const titles = {enable:'开启云同步',login:'登录灵感库',register:'注册账户',reset:'找回密码',profile:'个人资料',renew:'年度会员',help:'帮助与反馈',compare:'核对同步冲突',merge:'导入本机资料',assets:'同步缩略图与暂停状态',light:'补同步本机资料'};
  let entry, api, account = {}, email = '', mode, busy = false, revision = 0;
  const name = () => localStorage.getItem('cloud-name-'+account.accountId) || account.email?.split('@')[0] || '账户';
  const status = () => !account.enabled ? '云同步未开启' : account.offline ? '离线 · '+(account.pending ?? '—')+' 条待同步' : account.issues ? account.issues+' 项需处理' :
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
    if (!row) {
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
      conflicts = await readConflicts();
      index = 0;
      await refresh();
    }
    choice = action.startsWith('pick-') ? action.slice(5) : '';
    busy = false;
    show('compare');
  }
  function imageStatus() {
    const row=find('#asset-retry');
    if (!row || !desktop || typeof Light==='undefined') return;
    const data=Light.data;
    const failed=data?.assetFailed||0, limited=data?.assetLimited||0, missing=Light.missingImages||0;
    row.hidden=!data?.assetsSupported || data.accountId!==account.accountId || !(missing || failed);
    if (row.hidden) return;
    const counts=[];
    if (limited) counts.push(limited+' 张容量不足');
    if (failed>limited) counts.push((failed-limited)+' 张上传失败');
    if (missing) counts.push(missing+' 张未能加载');
    row.querySelector('span').textContent=counts.join(' · ');
    const retry=row.querySelector('button');
    retry.textContent=failed?'重试上传':'重新加载';
    retry.disabled=!!flight || busy;
  }
  function paint() {
    imageStatus();
    const signed = !!account.accountId;
    entry.innerHTML = '<i aria-hidden="true"></i><span class="lbl"><strong></strong><small></small></span>';
    entry.querySelector('i').textContent = signed ? Array.from(name())[0] : '＋';
    if (!signed) entry.querySelector('i').innerHTML = '<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="8" r="4"/><path d="M4.5 21a7.5 7.5 0 0 1 15 0"/></svg>';
    const photo=signed && desktop && typeof Light!=='undefined' && Light.accountImage?.();
    if (photo) {
      const img=document.createElement('img');
      img.alt=''; img.onerror=()=>img.remove(); img.src=photo;
      entry.querySelector('i').append(img);
    }
    entry.querySelector('strong').textContent = signed ? name() : '登录或注册';
    entry.querySelector('small').textContent = signed ? status() : '本机资料';
    entry.title = signed ? name()+' · '+status() : '登录或注册';
    entry.setAttribute('aria-label',entry.title);
  }
  // The session combines the main queue and light records, including review writes.
  function followQueue(info) {
    if (account.issues || account.deleteConflicts) {
      info.textContent=(account.offline?'离线 · ':'')+(account.issues || account.deleteConflicts)+' 项需处理';
    } else if (account.pending) {
      info.textContent=(account.offline?'离线 · ':'')+account.pending+' 项待同步。可点「立即同步」续传。';
    } else if (account.offline) {
      info.textContent='离线，等待连接后核对同步状态';
    } else if (account.pending===0) {
      info.textContent=info.dataset.followQueue;
      delete info.dataset.followQueue;
    }
  }
  async function refresh() {
    const session = await api('/session');
    if (account.accountId !== undefined && session.accountId !== account.accountId) {
      if (desktop) Light.clearImages?.();
      if (dialog.open) throw new Error('账户已切换，请先保留草稿。');
      return location.reload();
    }
    account = session;
    if (find('#cloud-count')) {
      const info=find('#cloud-progress span');
      if (info?.dataset.followQueue && !flight) followQueue(info);
      find('#cloud-count').textContent = quota();
      find('#cloud-issues').hidden = !account.issues && !account.deleteConflicts;
    }
    paint();
  }
  const desktop = true;
  let flight, profileDraft;
  function showSync(label, progress, running) {
    const panel = find('#cloud-progress');
    if (!panel || !dialog.open || mode !== 'profile') return;
    delete panel.querySelector('span').dataset.followQueue;
    const stamp = JSON.stringify([label,running,progress?.uploaded,progress?.downloaded,progress?.uploadTotal,progress?.downloadTotal]);
    if (panel.dataset.stamp === stamp) return;
    panel.dataset.stamp = stamp;
    const button = find('[data-go=sync]');
    button.setAttribute('aria-disabled',String(running));
    button.textContent = running ? (flight?.importing ? '导入中' : '同步中') : '立即同步';
    const importButton = find('[data-go=preview-import]');
    if (importButton) importButton.disabled = running;
    if (find('#asset-retry button')) find('#asset-retry button').disabled=running;
    if (find('[data-go=preview-assets]')) find('[data-go=preview-assets]').disabled=running;
    if (find('[data-go=preview-light]')) find('[data-go=preview-light]').disabled=running;
    panel.querySelector('span').textContent = label;
    const counts = panel.querySelector('small');
    const bar = panel.querySelector('progress');
    bar.hidden = !running;
    bar.removeAttribute('value');
    counts.textContent = '';
    if (!progress) return;
    const {uploaded,downloaded,uploadTotal,downloadTotal} = progress;
    const valid = n => Number.isSafeInteger(n) && n >= 0;
    if (!valid(uploaded) || !valid(downloaded)) return;
    const known = valid(uploadTotal) && valid(downloadTotal) &&
      uploadTotal >= uploaded && downloadTotal >= downloaded && uploadTotal+downloadTotal>0;
    counts.textContent = '已上传 '+uploaded+' 条 · 已下载 '+downloaded+' 条';
    if (known) {
      bar.max = uploadTotal+downloadTotal;
      bar.value = uploaded+downloaded;
      counts.textContent += ' · '+bar.value+'/'+bar.max;
    }
  }

  function syncOutcome(p, failed) {
    const pending = p?.pending ?? account.pending;
    const conflicts = p?.conflicts ?? account.deleteConflicts;
    const problems = [];
    if (p?.offline || account.offline) problems.push('离线');
    if (conflicts) problems.push(conflicts+' 项冲突');
    if (p?.failed) problems.push(p.failed+' 项失败');
    if (!p && account.issues && !conflicts) problems.push(account.issues+' 项需处理');
    if (pending) problems.push('待同步 '+pending+' 条');
    if ((failed || p?.status==='failed') && !account.offline && !p?.offline && !p?.failed)
      problems.unshift('同步失败，请重试');
    if (problems.length) return problems.join(' · ');
    if (p?.status==='completed' && p.uploaded===0 && p.downloaded===0) return '已是最新';
    return '同步完成';
  }

  const afterLogin = 'lgk-import-check';
  let proposal;
  async function previewLight(assets=false) {
    if (!desktop || !account.accountId || flight) return;
    proposal=null;
    show(assets?'assets':'light');
    const owner=account.accountId, version=revision;
    const summary=find('#cloud-merge');
    try {
      const p=await api(assets?'/assets/preview':'/light/preview');
      if (version!==revision || owner!==account.accountId) return;
      if (p.accountId!==owner || p.supported!==true || !p.snapshot) throw Error();
      summary.replaceChildren();
      let total=0;
      for (const [k,label] of Object.entries(assets?{covers:'封面',authorAvatars:'作者头像',creatorAvatars:'博主头像',pauses:'暂停更新',missing:'缺少缓存，已跳过'}:{meta:'日期与内容信息',creators:'订阅博主',feeds:'订阅动态',comments:'遗漏留言',skipped:'跳过'})) {
        if (!Number.isSafeInteger(p[k]) || p[k]<0) throw Error();
        if (k!=='skipped' && k!=='missing') total+=p[k];
        const line=document.createElement('div'), number=document.createElement('b');
        number.textContent=p[k]+' 项';
        line.append(label,number); summary.append(line);
      }
      find('#merge-range').textContent=assets?'只同步本机缓存生成的小尺寸 WebP 和暂停状态。保留原件及历史动态，不上传原图、音视频或路径。':'包含原始日期、公开链接、平台、作者、标签、文字转写、AI 整理、摘要及引用位置。订阅仅含列表和摘要，不上传音视频、凭据或本机路径。';
      find('#merge-notice').textContent=total?assets?'不占额度，不改变今日回顾或全局抓取设置。':'保留已有收藏和观点，不新增额度。若账户暂无今日回顾，将接续本机可匹配的顺序与位置。':'没有待补资料。';
      if (total) {
        proposal={accountId:owner,snapshot:p.snapshot,confirm:true};
        find('[data-go=confirm-import]').hidden=false;
      }
    } catch {
      if (version!==revision) return;
      summary.textContent='暂时无法核对补同步范围，请确认服务支持并检查连接。';
    }
  }
  async function previewImport() {
    if (!desktop || !account.accountId || flight) return;
    proposal = null;
    show('merge');
    const owner = account.accountId, generation = revision;
    const current = () => generation===revision && mode==='merge' && owner===account.accountId;
    const summary = find('#cloud-merge');
    const line = (label,value) => {
      const row = document.createElement('div');
      const number = document.createElement('b');
      number.textContent = value;
      row.append(label,number);
      summary.append(row);
    };
    try {
      const info = await api('/import/preview');
      if (!current()) return;
      if (info.accountId !== owner || !info.snapshot) throw Error('请核对当前账户后重试。');
      const {items,cards,highlights,comments,links,already,excluded,sources=0} = info;
      if (![items,cards,highlights,comments,links,already,excluded,sources].every(v=>Number.isSafeInteger(v)&&v>=0) ||
          sources>items) throw Error('暂时无法核对本机数量。');
      const added = items+cards+highlights+comments+links;
      const needed = items-sources+cards;
      if (info.billable !== needed || (sources && info.sourceOnlySupported!==true)) {
        summary.textContent = '当前服务尚未确认收藏与额外来源的范围，暂不能导入。请稍后重新核对。';
        find('[data-go=retry-import]').hidden = false;
        return;
      }
      const over = info.available != null && needed>Number(info.available);
      summary.replaceChildren();
      line('本机候选资料', (added+already+excluded)+' 项');
      line('账户已有 · 跳过',already+' 项');
      line('不符合条件 · 跳过',excluded+' 项');
      line('本次新增', added+' 项');
      const scope = find('#merge-scope');
      if (added) {
        line('新增收藏（含分享保存）', (items-sources)+' 条');
        line('额外来源（未收藏）', sources+' 条');
        scope.textContent = '另有观点 '+cards+' 条、划线 '+highlights+' 条、留言 '+comments+' 条、引用关系 '+links+' 条。收藏和观点共占 '+needed+' 条额度，额外来源不占额度。';
        find('#merge-range').textContent = '收藏含标题和正文或简介，额外来源只含标题和相关摘录。不导入原链接、媒体、原始转写、订阅、登录信息或设置。';
      }
      find('#merge-quota').textContent = '账户已用 '+info.used+' / '+(info.limit??'不限')+
        (info.available==null ? '' : '，还可同步 '+info.available+' 条');
      const note = find('#merge-notice');
      note.textContent = over ? '额度不足。超出部分留在此账户的本机副本，释放额度后点「立即同步」续传。' :
        added ? '合并到上方账户，保留本机原件。' :
        account.pending ? '没有新资料。仍有待发内容，请回个人资料点「立即同步」。' : '没有需要导入的新资料。';
      if (added) {
        proposal = {accountId:owner,snapshot:info.snapshot,confirm:true};
        find('[data-go=confirm-import]').hidden = false;
      } else find('[data-go=later]').textContent = '返回个人资料';
    } catch (error) {
      if (!current()) return;
      summary.textContent = error.status===404 ? '当前预览服务尚未支持导入。' : '暂时无法核对资料，请检查连接或账户后重试。';
      find('[data-go=retry-import]').hidden = false;
    }
  }
  async function manualSync(plan = null, light = false, assets = false) {
    if (flight || !account.accountId) return;
    const id = crypto.randomUUID();
    const owner = account.accountId;
    if (plan && (!desktop || plan.accountId!==owner)) return;
    let imported, failureStatus;
    const job = flight = {id, owner, importing:!!plan};
    let timer, done = false, progress, failed = false, polling = false;
    const current = () => flight===job && account.accountId===owner;
    const visible = () => current() && dialog.open && dialog.classList.contains('visible') && mode==='profile';
    function accept(p) {
      if (!current() || !p || p.accountId!==owner || p.runId!==id || p.status==='idle') return;
      progress = p;
      job.progress = p;
      if (visible()) showSync(plan?'正在导入':'正在同步',p,true);
    }
    async function poll() {
      if (!visible() || done || polling) return;
      polling = true;
      try {
        const snapshot = await api('/progress?runId='+id);
        if (!done && visible()) accept(snapshot);
      } catch (err) { if (err.status===404 || err.status===401 || err.status===409) return; }
      finally { polling = false; }
      if (!done && visible()) job.resume();
    }
    job.stop = () => clearTimeout(timer);
    job.resume = () => {
      job.stop();
      if (desktop && !done && !polling) timer = setTimeout(poll,350);
    };
    find('[role=alert]').textContent = '';
    showSync(plan?'正在合并本机资料':'正在检查',null,true);
    job.resume();
    try {
      const result = plan ? await api((assets==='retry'?'/assets/retry':assets?'/assets/backfill':light?'/light/backfill':'/import')+'?runId='+id,plan) :
        await api(desktop ? '/sync?runId='+id : '/sync',{});
      if (plan) imported = result.imported;
      if (light && !assets && current()) await Light.restore(owner);
      done = true;
      if (result?.progress) {
        accept(result.progress);
        if (progress!==result.progress) failed = true;
      }
    } catch (err) {
      failureStatus = err.status;
      done = true;
      failed = true;
      if (desktop && visible()) {
        try { accept(await api('/progress?runId='+id)); } catch { /* Old hosts have no progress endpoint. */ }
      }
    } finally {
      job.stop();
      if (current()) {
        let outcome, trackQueue = false;
        try {
          await refresh();
          outcome = syncOutcome(progress,failed);
          trackQueue = light && !failed && !progress?.failed && !progress?.conflicts &&
            progress?.status==='completed' && Number.isSafeInteger(imported);
          if (plan) {
            if (failureStatus===409) outcome = '资料或账户有变化，请重新核对后确认。';
            else if (failed && !account.pending) outcome = (account.offline?'离线，':'')+'未确认导入结果，请重新核对本机资料。';
            else if (account.pending && !light) outcome = (imported!=null ? '本机新增 '+imported+' 项 · ' : '')+outcome+'。可点「立即同步」续传。';
            else if (light && account.pending && !trackQueue) outcome = syncOutcome({...progress,pending:account.pending},failed);
            else if (Number.isSafeInteger(imported)) outcome = (light?'已补同步 ':'已合并 ')+imported+' 项 · '+outcome;
          }
          // The web adapter already dispatches stage5-change. Desktop must reload
          // its projected rows even when the background pump consumed the changes.
          if (desktop && current() && typeof refreshPage==='function' &&
              ['overview','favorites','today','ideas','research','creators'].includes(route.name)) {
            const page = location.hash, y = scrollY, x = scrollX;
            try {
              await refreshPage(true,()=>current() && page===location.hash);
              if (page===location.hash && current()) scrollTo(x,y);
            } catch { trackQueue = false; outcome += ' · 内容更新失败，请重试'; }
          }
        } catch { outcome = '同步状态暂时不可用，请重试'; }
        if (desktop && current() && typeof Light!=='undefined') {
          await Light.refresh();
          const detail=Light.data;
          if (trackQueue && current() && (account.pending || progress.pending || detail?.pending)) {
            // A separate review write may have drained while the view was refreshing.
            try { await refresh(); }
            catch { trackQueue=false; outcome='同步状态暂时不可用，请重试'; }
          }
          if (detail?.accountId===owner && detail.assetFailed && assets) {
            trackQueue=false;
            outcome=detail.assetFailed+' 张上传未完成，请查看下方重试提示。';
          }
          if (detail?.accountId===owner && detail.conflicts && (!trackQueue || account.issues)) {
            outcome='有 '+detail.conflicts+' 项补同步冲突，已保留两个版本。';
            trackQueue=false;
          } else if (!light && detail?.accountId===owner && detail.pending) {
            outcome='还有 '+detail.pending+' 项资料待同步。';
          }
        }
        if (visible()) {
          showSync(outcome,progress,false);
          if (trackQueue) {
            const info=find('#cloud-progress span');
            info.dataset.followQueue='已补同步 '+imported+' 项 · 同步完成';
            followQueue(info);
          }
        }
      }
      if (flight===job) flight = null;
      imageStatus();
    }
  }

  function rememberNickname() {
    const field = find('[name=nickname]');
    if (field) profileDraft = {id:account.accountId, value:field.value,
      start:field.selectionStart, end:field.selectionEnd, direction:field.selectionDirection,
      scroll:dialog.scrollTop};
  }
  function close() {
    if (busy || !dialog.open) return;
    rememberNickname();
    flight?.stop();
    const id = ++revision;
    dialog.classList.remove('visible');
    const finish = () => {
      if (id !== revision) return;
      dialog.close();
      dialog.replaceChildren();
      entry.focus({preventScroll:true});
    };
    if (motion.matches) finish();
    else setTimeout(finish,190);
  }
  function show(next) {
    if (busy) return;
    rememberNickname();
    email = find('[name=email]')?.value ?? email;
    mode = next==='profile' && !account.enabled ? 'enable' : next;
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
        (reset ? '' : '<p>'+(desktop?'登录后可选择开启云同步，本机资料需另行确认导入。':'本机资料不会自动导入。')+'收藏链接和观点卡共用 200 条免费额度，评论与划线不占额度。</p>')+
        '<button class="cloud-primary">'+(login?'登录':reset?'重置密码':'验证并注册')+'</button><footer>'+
        (login ? button('register','注册账户')+button('reset','忘记密码？') : button('login','返回登录'))+'</footer>';
    } else if (mode === 'enable') {
      content = '<strong id="cloud-email"></strong><p>开启后将切换到这个账户的独立资料库，自动同步其中的收藏与观点。退出登录后回到本机资料库。</p>'+
        '<p>本机资料不会自动上传。换号后请核对邮箱，再决定是否导入本机资料。</p>'+
        '<button class="cloud-primary" type="button" data-go="activate">开启云同步</button>'+
        '<footer>'+button('logout','退出登录')+button('close','暂不开启')+'</footer>';
    } else if (mode === 'merge' || (mode==='light' || mode==='assets')) {
      content = '<div class="merge-target">目标账户<strong id="merge-target"></strong></div>'+
        '<div id="cloud-merge" role="status">正在核对本机和账户资料…</div>'+
        '<p id="merge-scope"></p><strong id="merge-quota"></strong><p id="merge-range"></p><p id="merge-notice"></p>'+
        '<footer>'+button('later',(mode==='light' || mode==='assets')?'取消':'暂不导入')+'<button type="button" data-go="retry-import" hidden>重新核对</button>'+
        '<button type="button" class="cloud-primary" data-go="confirm-import" hidden>'+((mode==='light' || mode==='assets')?'确认补同步':'确认导入')+'</button></footer>';
    } else if (mode === 'compare') {
      content = '<div id="cloud-review"></div>'+button('profile','返回个人资料');
    } else if (mode === 'profile') {
      content = '<p id="cloud-email"></p><label>昵称（仅当前账户在本机可见）<span><input name="nickname" required maxlength="24">'+button('save','保存')+'</span></label>'+
        '<section>年度会员 · '+membership+button('renew',until?'手动续费':'查看')+'</section>'+
        '<section><span id="cloud-count"></span>'+button('sync','立即同步')+'</section>'+
        '<div id="cloud-progress" role="status"><span></span><small></small><progress aria-label="同步进度" hidden></progress></div>'+
        '<section id="cloud-issues">同步冲突'+button('review','核对版本')+'</section>'+
        (desktop ? '<section class="merge-entry"><span>本机资料<small>先核对，再合并到账户</small></span>'+button('preview-import','导入本机资料')+'</section><section><span>已导入的资料<small>补齐日期、订阅与文字</small></span>'+button('preview-light','补同步')+'</section>' : '')+
        (desktop && typeof Light!=='undefined' && Light.data?.assetsSupported===true && Light.data.accountId===account.accountId ? '<section>缩略图与暂停状态'+button('preview-assets','核对资料')+'</section>' : '')+
        (desktop?'<section id="asset-retry" hidden><span></span>'+button('retry-assets','重试')+'</section>':'')+
        '<footer>'+button('help','帮助与反馈')+button('logout','退出登录')+'</footer>';
    } else {
      content = (mode === 'renew' ? '<p>'+membership+'。按年手动续费，到期不自动扣款。暂未开放支付。</p>' :
        '<p>同步异常时，请先检查网络连接，再点「立即同步」。反馈时请附上操作步骤和错误提示，隐去私人资料。</p>'+button('support','打开支持与更新'))+button('profile','返回个人资料');
    }
    dialog.innerHTML = '<form><header><h2 id="cloud-title">'+titles[mode]+'</h2><button type="button" aria-label="关闭" data-go="close">×</button></header>'+content+'<p role="alert"></p></form>';
    if (mode==='compare') renderConflict();
    if (mode==='merge' || (mode==='light' || mode==='assets')) { dialog.scrollTop=0; find('#merge-target').textContent = account.email; }
    if (auth) find('[name=email]').value = email;
    if (find('#cloud-email')) {
      find('#cloud-email').textContent = account.email;
      if (!account.remembered) {
        const notice=document.createElement('p');
        notice.textContent='钥匙串不可用，本次登录仅在当前运行期间有效。';
        find('#cloud-email').after(notice);
      }
    }
    if (mode === 'profile') {
      find('#cloud-issues').hidden = !account.issues && !account.deleteConflicts;
      imageStatus();
      find('#cloud-email').textContent = account.email;
      find('[name=nickname]').value = profileDraft?.id===account.accountId ? profileDraft.value : name();
      find('[data-go=sync]').onmousedown = e => {
        if (document.activeElement===find('[name=nickname]')) e.preventDefault();
      };
      find('#cloud-count').textContent = quota();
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
    if (mode==='profile' && flight) {
      showSync(flight.importing?'正在导入':'正在同步',flight.progress,true);
      flight.resume();
    }
    find('input,#cloud-review button,button[data-go=profile],button[data-go=later]')?.focus({preventScroll:true});
    if (mode==='profile' && profileDraft?.id===account.accountId) {
      const {start,end,direction,scroll} = profileDraft;
      find('[name=nickname]').setSelectionRange(start,end,direction);
      dialog.scrollTop = scroll;
    }
  }
  async function act(action) {
    if (busy) return;
    if (action === 'close') return close();
    if (action === 'sync' && mode==='profile') return manualSync();
    if (action === 'preview-import' || action === 'retry-import') return previewImport();
    if (action==='retry-assets' && mode==='profile' && desktop && !flight) {
      const owner=account.accountId;
      if (!owner || owner!==Light.data?.accountId || !Light.data.assetsSupported) return;
      if (Light.data.assetFailed) return manualSync({accountId:owner,confirm:true},true,'retry');
      busy=true;
      imageStatus();
      try {
        await Light.retryImages();
        if (owner===account.accountId && Light.data?.accountId===owner) {
          if (['overview','favorites','today','research','creators'].includes(route.name))
            await refreshPage(true,()=>owner===account.accountId);
          paint();
        }
      } catch { find('[role=alert]').textContent='缩略图暂时不可用，请稍后重试。'; }
      finally { busy=false; imageStatus(); }
      return;
    }
    if (action==='preview-assets') return previewLight(true);
    if (action==='preview-light') return previewLight();
    if (mode==='merge' || (mode==='light' || mode==='assets')) {
      if (action==='later') { proposal=null; return show('profile'); }
      if (action!=='confirm-import' || !proposal || proposal.accountId!==account.accountId || flight) return;
      const plan=proposal, assets=mode==='assets', light=(mode==='light' || mode==='assets');
      proposal=null;
      show('profile');
      return manualSync(plan,light,assets);
    }
    if (flight && ['logout','review'].includes(action)) return;
    if (flight && action !== 'save') flight.stop();
    if (Object.hasOwn(titles,action)) return show(action);
    if (action === 'support') { close(); return setTimeout(()=>{if(!dialog.open) window.openSupportDialog?.()},205); }
    const form = find('form'), data = Object.fromEntries(new FormData(form));
    const message = find('[role=alert]');
    if (action === 'save') {
      if (!data.nickname.trim()) return find('input').focus();
      localStorage.setItem('cloud-name-'+account.accountId,data.nickname.trim());
      paint(); message.textContent = '昵称已保存在本机。'; return;
    }
    busy = true;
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
          ? await api('/enable',{accountId:account.accountId,confirm:true})
          : await api('/'+(action==='logout'?'logout':mode),action==='logout'?{}:data);
        if (mode==='reset') {
          busy = false;
          show('login');
          find('[role=alert]').textContent='密码已重置，请重新登录。';
        } else {
          if (action==='logout' && (!authResult.revoked || !authResult.cleared)) {
            sessionStorage.setItem('cloud-logout-warning', !authResult.revoked ?
              '本机已退出，未能确认云端会话已撤销。' : '云端已退出，钥匙串清理失败。');
          }
          if (desktop && authResult?.accountId && action!=='logout') {
            try { sessionStorage.setItem(afterLogin,authResult.accountId); } catch { /* Profile also has a manual entry. */ }
          }
          if (desktop) Light.clearImages?.();
          location.replace(location.pathname+location.search+'#/overview');
          location.reload();
        }
      }
    } catch (err) {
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
    finally { busy = false; }
  }
  dialog.oncancel = event => { event.preventDefault(); close(); };
  dialog.onkeydown = event => event.stopPropagation();
  dialog.onclick = event => {
    const action = event.target.closest('[data-go]')?.dataset.go;
    if (action) act(action);
    else if (event.target === dialog) close();
  };
  dialog.onsubmit = event => { event.preventDefault(); act(mode==='profile'?'save':'submit'); };
  setInterval(() => {
    if (entry?.isConnected && account.accountId && !busy && !flight && !document.hidden) {
      refresh().catch(() => { account.offline = true; paint(); });
    }
  }, 5000);
  return {profileId: () => account.enabled ? account.accountId : null, mount() {
    api = ((path,body)=>request('/cloud'+path,body===undefined?'GET':'POST',body));
    entry = document.getElementById('cloud-entry');
    entry.onclick = () => show(account.accountId?'profile':'login');
    entry.setAttribute('aria-controls',dialog.id);
    paint();
    const warning=sessionStorage.getItem('cloud-logout-warning');
    if (warning) { sessionStorage.removeItem('cloud-logout-warning'); toast(warning); }
    refresh().then(()=>{
      if (!desktop || !account.accountId || dialog.open) return;
      const expected=sessionStorage.getItem(afterLogin);
      sessionStorage.removeItem(afterLogin);
      if (expected===account.accountId) return account.enabled ? previewImport() : show('enable');
    }).catch(()=>{entry.title='本机同步服务不可用'});
  }};
})();
