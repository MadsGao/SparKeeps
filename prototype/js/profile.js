window.SparkProfile=(()=>{
 const dialog=document.createElement('dialog');
 dialog.id='sk-profile';dialog.setAttribute('aria-labelledby','sk-profile-title');document.body.append(dialog);
 const $=s=>dialog.querySelector(s), fmt=n=>Number(n||0).toLocaleString('zh-CN');
 const btn=(id,t,c='')=>'<button type="button" class="'+c+'" data-act="'+id+'">'+t+'</button>';
 const icon=(path,color)=>'<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="'+color+'" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>';
 const symbols=[icon('M4 5h16v15H4z M4 10h5l1 3h4l1-3h5','#428be1'),icon('M8 17c0-4-4-4-4-9a8 7 0 0 1 16 0c0 5-4 5-4 9z M9 21h6','#9970db'),icon('M16 21v-2a6 5 0 0 0-12 0v2 M14 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M18 4q5 3 0 7 M19 15q3 1 3 6','#c4912f')];
 let syncState, pollTimer;
 let owner,adapter,returnTo,current,busy,editBase,index=0,run=0;
 const displayName=p=>p.nickname?.trim()||p.email?.split('@')[0]||'我的账户';
 function rail(entry,p){
   const signed=!!p.accountId,label=signed?displayName(p):'登录';
   entry.title=signed?'个人资料 · '+label:label;
   entry.setAttribute('aria-label',entry.title);
   entry.setAttribute('aria-controls',signed?'sk-profile':'cloud-account');
   entry.innerHTML='<i aria-hidden="true"></i><span class="lbl"><strong></strong></span>';
   entry.querySelector('strong').textContent=label;
   const icon=entry.querySelector('i');
   if(!signed)icon.innerHTML='<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="8" r="4"/><path d="M4.5 21a7.5 7.5 0 0 1 15 0"/></svg>';
   else {
     icon.textContent=Array.from(label)[0];
     if(p.image){const img=new Image();img.alt='';img.onerror=()=>img.remove();img.src=p.image;icon.append(img)}
   }
 }
 async function encodeAvatar(file){
    if(!['image/jpeg','image/png','image/webp'].includes(file.type)||file.size>8388608)throw Error('请选择 8 MB 内的 JPG、PNG 或 WebP 图片');
    const header=new Uint8Array(await file.slice(0,12).arrayBuffer());
    const signature=String.fromCharCode(...header);
    const mime=signature.startsWith('\x89PNG\r\n\x1a\n')?'image/png':
      signature.startsWith('\xff\xd8\xff')?'image/jpeg':
      /^RIFF[\s\S]{4}WEBP$/.test(signature)?'image/webp':'';
    if(mime!==file.type)throw Error('图片格式与内容不符');
    const img=await createImageBitmap(file).catch(()=>{throw Error('无法读取图片，请换一张试试')});
    const side=Math.min(img.width,img.height);
    const canvas=document.createElement('canvas');canvas.width=canvas.height=192;
    canvas.getContext('2d',{alpha:false}).drawImage(img,(img.width-side)/2,(img.height-side)/2,side,side,0,0,192,192);img.close();
    const url=canvas.toDataURL('image/webp',.84);
    if(!url.startsWith('data:image/webp;'))throw Error('当前浏览器无法处理头像');
    // Chromium can inject an ICC profile even into a newly painted canvas.
    // Emit only the single opaque WebP frame, without any ancillary chunks.
    const bytes=Uint8Array.from(atob(url.split(',')[1]),c=>c.charCodeAt(0));
    if(String.fromCharCode(...bytes.slice(0,4))!=='RIFF'||String.fromCharCode(...bytes.slice(8,12))!=='WEBP')throw Error('无法生成 WebP 头像');
    const dv=new DataView(bytes.buffer);let frame;
    for(let pos=12;pos+8<=bytes.length;){
      const n=dv.getUint32(pos+4,true),end=pos+8+n+(n%2);
      if(end>bytes.length)throw Error('无法读取头像');
      if(['VP8 ','VP8L'].includes(String.fromCharCode(...bytes.slice(pos,pos+4))))frame=bytes.slice(pos,end);
      pos=end;
    }
    if(!frame||frame.length+12>98304)throw Error('请换一张较小的图片');
    const out=new Uint8Array(12+frame.length);out.set(bytes.slice(0,12));out.set(frame,12);
    new DataView(out.buffer).setUint32(4,out.length-8,true);
    return btoa(Array.from(out,c=>String.fromCharCode(c)).join(''));
 }
 const errors=p=>p.reviews?.length?'有 '+p.reviews.length+' 条本机修改未上传':p.incomplete?.length?'有 '+p.incomplete.length+' 篇文稿未完整同步':p.offline?'连接中断，本机修改已保留':p.images?.failed?'有 '+p.images.failed+' 张图片未上传':p.issues?'有 '+p.issues+' 项需要核对':p.pending?'还有 '+p.pending+' 条待同步':p.history?.review?'有 '+p.history.review+' 项资料需要核对':p.history?.missing?'缺少 '+p.history.missing+' 张图片，缓存补齐后请重试':p.history?.waiting?'本机资料等待同步':p.history?.renew?'资料范围已变更，请重新确认':'';
 function message(t){
   const msg=$('.msg');
   if(!msg)return;
   msg.textContent=t;
 }
 function close(){if(busy)return;run++;clearTimeout(pollTimer);dialog.close();dialog.replaceChildren();returnTo?.focus({preventScroll:true})}
 function syncProgress(){
  if(!dialog.open)return;
  const state=syncState?.accountId===owner?syncState:null;
  const running=state?.status==='running';
  $('[data-act=sync]').disabled=!!running;
  $('[data-act=images]').disabled=!!running;
  $('[data-act=sync]').textContent=running?'同步中…':'立即同步';
  const indicator=$('.sync-progress');
  indicator.hidden=!running;
  if(!state||state.status==='idle'){$('.sync-status').textContent='';return}
  const labels={running:'同步在后台继续，可关闭此窗口。',completed:'同步完成',partial:'同步未完成',failed:state.offline?'连接中断，本机修改已保留':'同步遇到错误'};
  const counts=[];
  if(state.uploaded!=null)counts.push('已上传 '+fmt(state.uploaded));
  if(state.downloaded!=null)counts.push('已下载 '+fmt(state.downloaded));
  if(state.pending!=null)counts.push((running?'开始时待处理 ':'仍待处理 ')+fmt(state.pending));
  if(!running&&state.conflicts)counts.push('冲突 '+fmt(state.conflicts));
  if(!running&&state.failed)counts.push('拒绝 '+fmt(state.failed));
  if(!running&&state.history?.missing)counts.push('图片缓存缺失 '+fmt(state.history.missing));
  if(!running&&state.history?.review)counts.push('资料待核对 '+fmt(state.history.review));
  const note=(state.error||labels[state.status])+(counts.length?' · '+counts.join(' · '):'');
  if($('.sync-status').textContent!==note)$('.sync-status').textContent=note;
 }
 async function pollProgress(){
  const a=adapter, id=owner, turn=run;
  if(!dialog.open||!a.progress)return;
  const before=syncState;
  try{
   const state=await a.progress();
   if(run!==turn||!dialog.open||owner!==id)return;
   if(syncState===before&&state.accountId===id&&state.status!=='idle'&&
      (!before?.submitting||state.runId===before.runId||state.status==='running')){
    syncState=state;
    syncProgress();
   }
  }catch{}
  if(run===turn&&dialog.open)pollTimer=setTimeout(pollProgress,1000);
 }
 async function startSync(images=false){
  if(syncState?.accountId===owner&&syncState.status==='running')return;
  const id=crypto.randomUUID(), a=adapter, accountId=owner;
  syncState={accountId,runId:id,status:'running',submitting:true};
  syncProgress();
  try{
   const result=await (images?a.retryImages(id):a.sync(id));
   if(syncState?.runId===id)syncState=result.progress;
  }catch(error){
   const state=await a.progress?.().catch(()=>null);
   if(syncState?.runId===id){
    syncState=state?.accountId===accountId&&(state.runId===id||state.status==='running')
      ? {...state,error:state.status==='failed'?error.message:undefined}
      : {accountId,runId:id,status:'failed',error:error.message};
   }
  }
  if(owner===accountId&&dialog.open){
   syncProgress();
   a.read().catch(()=>{});
  }
 }
 function editing(on){
  $('.editrow').hidden=!on;$('.display').hidden=on;
  if(on){editBase=current.profileRev;$('#sk-name').value=current.nickname||'';$('#sk-name').focus();$('#sk-name').select()}
  else $('[data-act=edit]').focus();
 }
 function paint(p){
  if(!dialog.open||p.accountId!==owner)return;
  current=p;
  adapter.present?.(p);
  $('.name').textContent=displayName(p);
  const change=$('[data-act=changePhoto]');
  if(!change){
    const action=document.createElement('button');
    action.dataset.act='changePhoto';action.className='change-photo';action.textContent='更换头像';
    $('.email').after(action);
  }
  $('.email').textContent=p.email;
  const pic=$('.pic');
  if(pic.dataset.url!==(p.image||'')||!pic.childNodes.length){
   pic.dataset.url=p.image||'';pic.textContent=Array.from($('.name').textContent)[0];
   if(p.image){const img=new Image;img.alt='';img.onerror=()=>{if(pic.contains(img))pic.textContent=Array.from(displayName(p))[0]};img.src=p.image;pic.replaceChildren(img)}
  }else if(!p.image)pic.textContent=Array.from($('.name').textContent)[0];
  $('.member').textContent=p.unlimitedUntil&&Date.parse(p.unlimitedUntil)>Date.now()?'年度会员 · '+new Date(p.unlimitedUntil).toLocaleDateString('zh-CN')+' 到期':'免费账户';
  (p.stats||[]).forEach((n,i)=>$('#stat'+i).textContent=fmt(n));
  $('.switch').setAttribute('aria-checked',String(p.automatic));
  $('.boundary').textContent=adapter.boundary;
  const timing=$('.timing'), input=$('#sk-sync-time');
  timing.hidden=!p.automatic||!p.syncTime;
  if(!timing.hidden && !timing.dataset.editing)input.value=p.syncTime;
  const formatTime=stamp=>new Date(stamp).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  $('.schedule-next').textContent=!p.automatic?'仅手动同步':[
   p.catchup?(p.offline?'离线 · 恢复连接后补一次':p.syncRetry?'待补同步 · '+formatTime(p.syncRetry)+' 重试':'有一次同步待补'):'',
   p.nextSync&&!p.catchup?'下次 '+formatTime(p.nextSync):p.nextSync&&p.nextSync>Date.now()?'每日计划 '+formatTime(p.nextSync):''
  ].filter(Boolean).join(' · ');
  $('.schedule-result').textContent=({offline:'上次同步失败 · 连接中断，本机修改已保留',unavailable:'上次同步失败 · 服务暂不可用',failed:'上次同步失败 · 请重试或核对资料',partial:'上次同步未完成 · 请核对待同步资料',interrupted:'上次同步已暂停 · 本机修改已保留'})[p.syncFailure]||'';
  $('.last').textContent=p.reviews?.length?'本机修改待处理':p.lastSuccess?'上次成功 '+new Date(p.lastSuccess).toLocaleString('zh-CN',{hour12:false}):'暂无完整同步记录';
  $('.quota').textContent=fmt(p.used)+' / '+(p.limit==null?'不限':fmt(p.limit))+' 条';
  $('.sub progress').max=Number(p.limit)||1;$('.sub progress').value=Number(p.used);$('.sub progress').hidden=p.limit==null;
  const list=$('.documents');list.hidden=!p.incomplete?.length;
  list.textContent=(p.incomplete||[]).map(x=>x.title+' · '+x.reason).join('\n');
  const retry=$('[data-act=images]');
  if($('.msg').closest('.acOptions'))$('.idrow').after($('.msg'));
  retry.hidden=!adapter.retryImages||!p.images?.failed;
  retry.textContent='重试上传图片（'+(p.images?.failed||0)+'）';
  const err=errors(p);$('.alert').hidden=!err;$('.desc').textContent=err;
  $('.resolve').hidden=!!(p.images?.failed||p.history?.renew)&&!p.reviews?.length&&!(p.issues>(p.images?.failed||0));
  $('.resolve').textContent=p.reviews?.length?'查看修改':p.issues>(p.images?.failed||0)&&adapter.review?'核对版本':p.history?.renew?'确认范围':'重试';
  $('[data-act=restore]').hidden=!p.legacy;
  const authorize=$('[data-act=authorize]');
  authorize.hidden=!adapter.authorize||!!p.history&&!p.history.renew;
  authorize.textContent=p.history?.renew?'重新确认同步范围':'同步本机历史资料';
  $('[data-act=compare]').hidden=!(p.issues>(p.images?.failed||0)&&adapter.review&&p.reviews?.length);
  const bridge=$('.recovery [data-act=resolve]');
  if(bridge){bridge.hidden=!p.reviews?.length;bridge.textContent=errors(p)+' · 查看修改'}
  if(!$('.detail').hidden&&$('.detail').dataset.version!==p.reviews?.[index]?.version){
   if(busy)details();
   else{$('.detail').hidden=true;message('修改已变化，请重新查看。')}
  }
 }
 function details(){
  const rows=current.reviews||[],box=$('.detail');box.replaceChildren();
  if(!rows.length){box.hidden=true;return}
  index=Math.min(index,rows.length-1);const r=rows[index];box.hidden=false;box.dataset.version=r.version;
  const line=(tag,t)=>{const el=document.createElement(tag);el.textContent=t;box.append(el)};
  line('b',(index+1)+' / '+rows.length+' · '+({item:'作品已取消收录',card:'观点已删除',comment:'评论或划线已删除'}[r.kind]||'已删除'));
  line('small','云端已删除，以下修改只保存在本机。');
  const text=b=>[b?.title,b?.text].filter(Boolean).join(' · ')||'无法确认原文';
  line('p','原文　'+text(r.before));line('p','本机　'+text(r.after));
  if(r.unavailable){
   line('small','本机原记录已移除或暂时无法同步，原修改仍保留。恢复后请重新同步并核对。');
   if(rows.length>1)box.insertAdjacentHTML('beforeend',btn('next','下一条'));
   return
  }
  box.insertAdjacentHTML('beforeend',btn('keep','仅保留在本机','action')+btn('copy','另存为新记录','link')+(rows.length>1?btn('next','下一条'):''));
  line('small',r.kind==='comment'?'另存需要原关联内容仍在。':'仅保留不占额度，另存会新增 1 条额度。');
 }
 async function reload(){const p=await adapter.read();if(p.accountId!==owner){busy=false;close();return}paint(p);return p}
 async function act(key){
  if(busy)return;
  if(key==='close')return close();
  if(key==='sync'||key==='images')return startSync(key==='images');
  if(syncState?.accountId===owner&&syncState.status==='running'&&key!=='help')return;
  if(key==='edit'||key==='cancel')return editing(key==='edit');
  if(key==='avatar'||key==='changePhoto')return $('#sk-file').click();
  if(key==='next'){index=(index+1)%current.reviews.length;details();return}
  if(key==='resolve'&&current.reviews?.length){index=0;details();$('.detail').scrollIntoView({block:'nearest'});($('[data-act=keep]')||$('[data-act=next]')||$('.resolve')).focus();return}
  if((key==='compare'||key==='resolve')&&current.issues&&adapter.review){close();return adapter.review()}
  if(key==='help'){$('.help').hidden=!$('.help').hidden;$('.help').scrollIntoView({block:'nearest'});return}
  if(key==='logout'){
   if(!confirm(current.pending?'有修改尚未上传。退出后会保留在这台设备，重新登录同一账户可继续同步。确定退出？':'退出当前账户？本机仍会保留此账户的资料。'))return;
   busy=true;message('正在退出，等待当前写入完成…');
   try{await adapter.logout();busy=false;close()}
   catch{message('退出未完成，请稍后重试。')}
   finally{busy=false}
   return
  }
  busy=true;message('');const op=crypto.randomUUID();
  try{
   if(key==='save'){
    const nickname=$('#sk-name').value.trim();
    if(!nickname||Array.from(nickname).length>24)throw Error('昵称需为 1 至 24 个字符');
    await adapter.edit({kind:'profile',nickname,base:editBase||'0',op,accountId:owner});editing(false)
   }else if(key==='photo'){
    const file=$('#sk-file').files[0];if(!file)return;
    const base=current.photoRev||'0',id=owner,turn=run;
    message('正在保存头像…');
    const data=await encodeAvatar(file);
    if(turn!==run||owner!==id||!dialog.open)return;
    await adapter.edit({kind:'accountAvatar',data,op,base,accountId:id})
   }else if(key==='toggle')await adapter.toggle(!current.automatic);
   else if(key==='schedule'){
    const input=$('#sk-sync-time');
    if(!input.reportValidity())return;
    await adapter.toggle(true,input.value);
    delete $('.timing').dataset.editing;
    message('同步时间已保存');
   }
   else if(key==='restore')await adapter.restore($('.recovery'));
   else if(key==='authorize'||(key==='resolve'&&current.history?.renew))await adapter.authorize();
   else if(key==='keep'||key==='copy'){
    const target=current.reviews[index];
    await adapter.decide(target.version,key);await adapter.sync();
   }else if(key==='resolve'){busy=false;return startSync()}
   const p=await reload();if(!p)return;
   if(key==='sync'||key==='resolve'||key==='keep'||key==='copy')message(errors(p)?'':'同步完成');
   else if(key==='photo'&&p.photoUnavailable)message('暂时无法读取新头像，已保留原图，请稍后核对');
   else if(key==='save'||key==='photo')message('已保存');
  }catch(e){
   if(key==='keep'||key==='copy'){
    try{await reload()}catch{}
    if(dialog.open)message('本次结果需重新核对，请检查剩余修改后再决定。');
    return
   }
   message(e.message?.length<65?e.message:'未能完成，请同步后核对');}
  finally{busy=false;if($('#sk-file'))$('#sk-file').value=''}
 }
 async function open(a,trigger){
  if(dialog.open)return;
  const turn=++run;const p=await a.read();if(turn!==run||!p.accountId)return;
  adapter=a;owner=p.accountId;
  if(syncState?.accountId!==owner)syncState=null;
  if(a.progress){
   const state=await a.progress().catch(()=>null);
   if(turn!==run)return;
   if(state?.accountId===owner&&state.status!=='idle'&&(!syncState?.submitting||state.runId===syncState.runId))syncState=state;
  }returnTo=trigger||document.activeElement;
  dialog.innerHTML='<header><h2 id="sk-profile-title">个人资料</h2><button data-act="close" aria-label="关闭">✕</button></header><div class="scroll"><div class="idrow"><button class="pic" data-act="avatar" aria-label="更换头像" title="更换头像"></button><input hidden type="file" id="sk-file" accept="image/png,image/jpeg,image/webp"><div class="who"><div class="display"><strong class="name"></strong><button data-act="edit" aria-label="编辑昵称">'+icon('M4 16L16 4l4 4L8 20H4z M14 6l4 4','currentColor')+'</button></div><div hidden class="editrow"><input id="sk-name" aria-label="昵称" maxlength="24">'+btn('save','保存','link')+btn('cancel','取消')+'</div><span class="email" tabindex="0"></span></div></div><div class="line">会员状态<span class="member"></span></div><div class="stats">'+['累计收录','累计观点','订阅博主'].map((label,i)=>'<div><small>'+symbols[i]+label+'</small><strong id="stat'+i+'"></strong></div>').join('')+'</div><div class="line">自动同步<button role="switch" class="switch" aria-label="自动同步" data-act="toggle"></button></div><div class="timing" hidden><label for="sk-sync-time">每日同步时间</label><input id="sk-sync-time" type="time" step="60" required>'+btn('schedule','保存','link')+'</div><small class="schedule-next"></small><small class="boundary"></small><div class="line"><small class="last"></small>'+btn('sync','立即同步','action')+'</div><small class="schedule-result" role="status"></small><progress class="sync-progress" aria-label="同步进度" hidden></progress><p class="sync-status" role="status"></p><div class="alert" hidden><span class="desc"></span><button class="resolve" data-act="resolve"></button></div>'+btn('images','重试上传图片','link')+btn('compare','核对版本','link')+'<div class="documents" style="white-space:pre-line;overflow-wrap:anywhere" hidden></div><div class="detail" hidden></div><div class="msg" role="status"></div><div class="sub"><div class="line">云端额度<span class="quota"></span></div><progress aria-label="已用额度"></progress><small>收录作品和观点各计 1 条，书签、划线和评论不计。</small></div>'+btn('authorize','同步本机历史资料','link')+btn('restore','核对旧版书签和阅读状态','link')+'<div class="recovery"></div><div class="help" hidden>遇到问题请先检查网络并重试。反馈时请附上操作步骤和提示，隐去私人内容。头像将居中裁成 192 像素方图，仅上传处理后的图片。</div></div><footer>'+btn('help','帮助与反馈')+btn('logout','退出登录','logout')+'</footer>';
  dialog.showModal();paint(p);syncProgress();pollProgress();$('[data-act=close]').focus()
 }
 dialog.onclick=e=>{const b=e.target.closest('[data-act]');if(b)act(b.dataset.act);else if(e.target===dialog)close()};
 dialog.oninput=e=>{if(e.target.id==='sk-sync-time')$('.timing').dataset.editing='true'};
 dialog.onchange=e=>{if(e.target.id==='sk-file')act('photo')};
 dialog.oncancel=e=>{e.preventDefault();if(!$('.editrow').hidden)editing(false);else close()};
 dialog.onkeydown=e=>{
  e.stopPropagation();
  if(e.key==='Enter'&&e.target.id==='sk-name'){e.preventDefault();act('save')}
  if(e.key==='Enter'&&e.target.id==='sk-sync-time'){e.preventDefault();act('schedule')}
  if(e.key==='Tab'){const list=[...dialog.querySelectorAll('button,input,[tabindex="0"]')].filter(x=>x.getClientRects().length&&!x.disabled);
   const first=list[0],last=list.at(-1);if(e.shiftKey&&document.activeElement===first||!e.shiftKey&&document.activeElement===last){e.preventDefault();(e.shiftKey?last:first).focus()}}
 };
 return {open,displayName,rail,encodeAvatar,paint:p=>{if(!busy&&dialog.open&&p.accountId===owner)paint(p)},errors};
})();
