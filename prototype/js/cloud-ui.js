// Desktop session data stays in CloudAccount. Checkout uses the website's own login.
window.CloudUI = (() => {
  const profile=document.querySelector('#sk-profile'), d=document.querySelector('#early-support'), panel=d.querySelector('#offer-panel');
  const q=s=>profile.querySelector(s);
  const mount=()=>{
    const entry=document.querySelector('#task-summary');
    if (!entry || document.querySelector('#ac-cloud')) return;
    entry.insertAdjacentHTML('afterend','<button id="ac-cloud" class="item" aria-label="云同步" aria-haspopup="dialog" title="云同步"><svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor"><path d="M6 19a5 5 0 0 1-1-9.9 7 7 0 0 1 13.5 1.4A4.3 4.3 0 0 1 18 19Z"/></svg><span class="lbl">云同步</span></button>');
    const cloud=document.querySelector('#ac-cloud');
    cloud.onclick=()=>CloudAccount.open('cloud');
    let tip;
    const hide=()=>tip?.remove();
    cloud.onfocus=cloud.onmouseenter=()=>{
      hide();tip=document.createElement('span');tip.className='acTip';tip.textContent='云同步';
      const rect=cloud.getBoundingClientRect();
      tip.style.cssText='top:'+(rect.top+3)+'px;left:'+(rect.right+10)+'px';
      document.body.append(tip);
    };
    cloud.onblur=cloud.onmouseleave=hide;
  };
  const art = '<span class="land"></span><b>在山野间散步</b>';
  const scene = '<div class="syncScene" role="img" aria-label="Mac 和手机上都已收藏《在山野间散步》"><div class="mac"><i>● ● ●　　灵感库</i>'+art+'</div><svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 14a11 11 0 0 1 20-5l2 4m0-7v7h-7M27 18a11 11 0 0 1-20 5l-2-4m0 7v-7h7"/></svg><div class="phone">'+art+'<i>✓ 已收藏</i></div></div>';
  const btn = (key,label,cls='') => '<button type="button" data-pro="'+key+'" class="'+cls+'">'+label+'</button>';
  const line = (label,value) => '<div class="proPair"><span>'+label+'</span><b>'+value+'</b></div>';
  const day = s => new Date(s).toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric'});

  const primary=(k,t)=>btn(k,t,'proPrimary');
  d.classList.add('acDialog');
  d.querySelector('.support-tabs').onkeydown=null;
  panel.className='syncOffer';
  let origin, revision=0, source;
  const member=p=>Date.parse(p.unlimitedUntil)>Date.now();
  const checkout='<a class="proPrimary" target="_blank" rel="noopener noreferrer" href="https://sparkeeps.com/account.html?membership=1#member-cn">';
  function resumePurchase(p){
    const trigger=q('.acCard button:last-child');
    if(profile.open&&trigger&&p.accountId)offer(member(p)?'manage':'choose',p,trigger);
  }
  function offer(page,p,trigger,history=[]){
    const id=++revision;
    const pro=member(p);
    const back=btn('back',profile.classList.contains('cloudOnly')?'返回云同步':'返回个人资料');
    const identity=line('账户',esc(p.email||p.nickname||''));
    const details=identity+line('灵感库 Pro','¥98 / 年')+line('续费方式','到期手动续费');
    const refresh=p.enabled?btn('refresh','刷新会员状态'):'';
    const quota=pro?'不限量':Number.isFinite(p.limit)?p.limit+' 条':'开启同步后可查看';
    const membership=pro?'灵感库 Pro · '+day(p.unlimitedUntil)+' 到期':
      !p.enabled||!Number.isFinite(p.limit)?'请在官网核对权益':'当前未开通 Pro';
    let html;
    if(page==='intro'){
      html=scene+'<h2>让灵感，在每台设备上延续</h2><p>电脑收藏，手机接着读。文稿、划线和观点跟着你走。</p>'+
          (pro?'<div class="benefits">'+line('灵感库 Pro','有效至 '+day(p.unlimitedUntil))+line('云端收藏与观点卡','不限量')+line('同步状态',p.enabled?'已开启':'未开启')+'</div>'+primary('manage','会员管理'):
          '<div class="benefits">'+line('桌面本地','永久免费 · 不限量')+line('免费云同步','共 200 条')+line('Pro 云同步','不限量')+'</div><p class="fine">收藏链接和观点卡各计 1 条，评论、划线不计。不上传音视频原文件。<br>到期后已同步内容永久保留，仍可编辑、评论和删除，满 200 条暂停新增。</p><div class="price"><strong>¥98</strong> / 年　约 ¥8.17 / 月 · 国内</div>'+primary('buy','开通 Pro'))+
          (p.accountId?btn('orders','我的订单'):'');
    } else if(page==='login'){
      html='<h2>登录灵感库</h2><p>登录后继续开通。购买前请核对账户，无需先开启同步。</p>'+primary('login','登录并继续');
    } else if(page==='choose'){
      html='<h2>确认订单</h2>'+details+'<p>选择国内支付方式</p>'+
        btn('ali','支付宝扫码　›','proOrder')+btn('waffo','Waffo　›','proOrder')+
        '<p class="fine">支付方式以官网为准，需在结算页再次确认。</p>'+btn('orders','我的订单');
    } else if(page==='ali'||page==='waffo'){
      const channel=page==='ali'?'支付宝':'Waffo';
      html='<h2>确认开通</h2>'+details+line('付款渠道',channel)+
        '<p>此处不会下单。请在官网核对邮箱和原单，选择'+channel+'，确认后才会下单。</p>'+
        checkout+'前往官网结算 · ¥98</a>'+btn('orders','我的订单')+refresh;
    } else if(page==='orders'){
      html='<h2>我的订单</h2>'+identity+line('会员状态',membership)+
        '<p>请在官网用同一邮箱登录，在个人资料的「我的订单」查看记录、付款进度或继续付款。</p>'+
        checkout+'前往官网核对订单</a>'+refresh;
    } else if(page==='manage'){
      html='<h2>管理同步</h2>'+identity+line('会员状态',membership)+line('云端额度',quota)+
        line('同步状态',!p.enabled?'未开启':p.offline?'离线':p.automatic===false?'仅手动同步':'已开启')+
        primary('settings',p.enabled?'调整同步设置':'开启同步')+btn('orders','我的订单')+refresh;
      if(!pro)html+=btn('intro','查看会员权益');
    }
    if(history.length)html+=btn('previous',page==='ali'||page==='waffo'?'更换支付方式':'返回上一步');
    panel.innerHTML='<div class="proPane '+page+'">'+html+back+'<p role="status" class="fine"></p></div>';
    panel.onclick=async e=>{
      const button=e.target.closest('[data-pro]');
      if(!button||button.disabled)return;
      const k=button.dataset.pro;
      if(k==='back')return d.close();
      if(k==='previous')return offer(history.at(-1),p,trigger,history.slice(0,-1));
      if(k==='login')return CloudAccount.loginForPurchase(source);
      if(k==='settings'){
        d.close();
        if(!p.enabled)return q('.acPrimary').click();
        const options=q('.acOptions');
        options.open=true;
        requestAnimationFrame(()=>options.querySelector('summary').focus());
        return;
      }
      if(k==='refresh'){
        button.disabled=true;
        const note=panel.querySelector('[role=status]');
        note.textContent='正在核对会员状态…';
        try{
          const next=await CloudAccount.refreshMembership(p.accountId);
          if(id!==revision||!d.open)return;
          offer('manage',next,trigger);
          panel.querySelector('[role=status]').textContent='已刷新会员状态，订单进度请在官网核对。';
        }catch{
          note.textContent='未能更新会员状态，请稍后重试。';
          button.disabled=false;
        }
        return;
      }
      const next=k==='buy'?(p.accountId?'choose':'login'):k;
      offer(next,p,trigger,[...history,page]);
    };
    origin=trigger;
    d.classList.add('acFlow');d.setAttribute('aria-label','云同步');
    selectSupportTab(d.querySelector('#offer-tab'));
    if(!d.open)d.showModal();
    else if(!matchMedia('(prefers-reduced-motion: reduce)').matches)panel.firstElementChild.animate([{opacity:0,transform:'translateX(12px)'},{opacity:1,transform:'none'}],{duration:200,easing:'ease-out'});
    panel.scrollTop=0;
    panel.focus();
  }
  d.addEventListener('keydown',event=>{
    if(origin&&event.key==='Escape'){event.preventDefault();d.close()}
  });
  d.addEventListener('close',()=>{
    if(!origin||d.open)return;
    revision++;
    d.classList.remove('acFlow');d.setAttribute('aria-label','更新与新功能');
    panel.replaceChildren();panel.onclick=null;
    if(!q('.acOptions')?.open||!q('.acOptions').contains(document.activeElement))
      (origin.isConnected?origin:q('.acPrimary'))?.focus({preventScroll:true});
    origin=null;
  });
  function layout(settings){
    profile.classList.add('ac');
    profile.classList.toggle('cloudOnly',settings==='cloud'||settings===true);
    profile.querySelector('#sk-profile-title').textContent=profile.classList.contains('cloudOnly')?'云同步':'个人资料';
    const stats=q('.stats');
    profile.querySelector('.member').parentElement.hidden=true;
    stats.after(Object.assign(document.createElement('section'),{className:'acCard'}));
    const card=profile.querySelector('.acCard');
    const options=document.createElement('details');
    options.className='acOptions';
    options.innerHTML='<summary>同步设置 <small class="acStatus"></small></summary>';
    while(card.nextSibling&&!card.nextSibling.matches('.help'))options.append(card.nextSibling);
    card.after(options);

    options.after(Object.assign(document.createElement('button'),{className:'cloudOrders',textContent:'我的订单'}));
    options.open=settings===true;
    return options;
  }
  function present(p,settings,show,status){
    source=settings===true?'settings':settings==='cloud'?'cloud':'profile';
    const options=q('.acOptions')||layout(settings);
    const off=!p.accountId,pro=Date.parse(p.unlimitedUntil)>Date.now();
    const used=Number.isFinite(p.used)?p.used:null,limit=Number.isFinite(p.limit)?p.limit:null;
    const full=limit!==null&&used!==null&&used>=limit;
    const summary=off?'电脑收藏，手机接着读。免费同步 200 条。':!p.enabled?'同步未开启':used===null?'暂无用量信息':pro?'已同步 '+used+' 条 · 不限量':'已用 '+used+(limit===null?'':' / '+limit)+' 条'+(full?' · 已满，本地仍可不限量收藏':limit&&used>=.8*limit?' · 还可新增 '+(limit-used)+' 条':'');
    const card=q('.acCard');
    const retry=p.syncFailure&&!p.offline&&!p.issues&&!p.reviews?.length;
    const label=off?'免费开启':!p.enabled?'开启同步':retry?'重试同步':'管理同步';
    const html='<h3>'+(pro?'✓ 灵感库 Pro':off?'让灵感，在每台设备上延续':'云同步')+'</h3><p>'+summary+'</p>'+
      (pro?'<small>有效至 '+day(p.unlimitedUntil)+'</small>':limit&&used!==null?'<meter min="0" max="'+limit+'" value="'+used+'" aria-label="同步用量"></meter>':'')+
      '<div><button class="acPrimary">'+label+'</button><button>'+(pro?'会员管理':full?'升级 Pro':'查看会员权益')+'</button></div>';
    if(card.dataset.content!==html){card.innerHTML=html;card.dataset.content=html}
    card.onclick=e=>{
      const b=e.target.closest('button');if(!b)return;
      if(!b.matches('.acPrimary'))return offer(pro?'manage':'intro',p,b);
      if(!p.enabled)return show(off?'login':'enable');
      if(!retry)return offer('manage',p,b);
      options.open=true;options.querySelector('summary').focus();
      q('[data-act=sync]').click();
    };
    q('.acStatus').textContent=p.syncFailure?'同步异常 · 请检查':status();
    q('.cloudOrders').hidden=off;
    q('.cloudOrders').onclick=e=>offer('orders',p,e.currentTarget);
    options.hidden=off;
    if(!off&&!p.enabled){
      q('.acStatus').textContent='同步未开启';
      options.insertAdjacentHTML('beforeend','<small>开启后可设置自动同步和每日同步时间。同步本机历史资料需要单独确认。</small><button type="button" class="link">管理同步</button>');
      options.querySelector('button').onclick=e=>offer('manage',p,e.currentTarget);
    }
    profile.classList.toggle('guest',off);
    q('.stats').hidden=!p.stats;
    if(!p.image)profile.style.removeProperty('--tint');
  }
  function local(p,settings,show,savePhoto){
    if(profile.open)return;
    const trigger=document.activeElement;
    profile.innerHTML='<header><h2 id="sk-profile-title"></h2><button aria-label="关闭">✕</button></header><div class="scroll"><div class="idrow"><span class="pic"></span><div class="who"><strong class="name"></strong><div class="email"></div></div></div><div hidden><span class="member"></span></div><div class="stats"></div><div class="help" hidden>登录后可选择开启云同步。本机历史资料需另行授权。</div></div><footer><button>帮助与反馈</button><button class="logout"></button></footer>';
    q('.name').textContent=p.accountId?SparkProfile.displayName(p):'未登录';
    q('.email').textContent=p.accountId?'同步未开启':'本地资料 · 永久免费';
    q('.pic').replaceChildren(...Array.from(document.querySelector('#cloud-entry i').childNodes,n=>n.cloneNode(true)));
    if(p.accountId){
      const pic=document.createElement('button'),file=document.createElement('input');
      pic.className='pic';pic.title='更换头像（仅本机）';pic.setAttribute('aria-label',pic.title);
      pic.append(...q('.pic').childNodes);q('.pic').replaceWith(pic);
      file.type='file';file.accept='image/jpeg,image/png,image/webp';file.hidden=true;pic.after(file);
      const action=document.createElement('button');
      action.className='change-photo';action.textContent='更换头像（仅本机）';
      q('.email').after(action);
      action.onclick=pic.onclick=()=>file.click();
      file.onchange=async()=>{
        if(!file.files.length)return;
        action.disabled=pic.disabled=true;
        try{
          const data=await SparkProfile.encodeAvatar(file.files[0]);
          if(!profile.open||!pic.isConnected)return;
          await savePhoto(p.accountId,data);
          const img=new Image();img.alt='';img.src='data:image/webp;base64,'+data;pic.replaceChildren(img);
          toast('同步未开启，头像仅保存在本机此账户');
        }catch(e){toast(e.message||'头像保存失败')}
        finally{action.disabled=pic.disabled=false;file.value=''}
      };
    }
    present(p,settings,show,()=> '');
    const close=()=>{profile.close();trigger?.focus({preventScroll:true})};
    q('header button').onclick=close;
    q('footer button').onclick=()=>q('.help').hidden=!q('.help').hidden;
    q('.logout').textContent=p.accountId?'账户设置':'登录';
    q('.logout').onclick=()=>show(p.accountId?'enable':'login');
    function cancel(e){
      if(e.type==='click'&&e.target!==profile)return;
      e.preventDefault();e.stopImmediatePropagation();close();
    }
    profile.addEventListener('cancel',cancel,true);
    profile.addEventListener('click',cancel,true);
    profile.addEventListener('close',()=>{
      profile.removeEventListener('cancel',cancel,true);
      profile.removeEventListener('click',cancel,true);
      if(!profile.open)profile.replaceChildren();
    },{once:true});
    profile.showModal();
  }
  profile.addEventListener('load',e=>{
    const pic=e.target;
    if(!pic.matches('.pic img'))return;
    const c=document.createElement('canvas').getContext('2d');
    c.drawImage(pic,0,0,1,1);
    profile.style.setProperty('--tint','rgb('+Array.from(c.getImageData(0,0,1,1).data.slice(0,3)).join(' ')+')');
  },true);
  document.addEventListener('keydown',e=>{if(e.key==='Tab')profile.classList.add('keyboard')},true);
  document.addEventListener('pointerdown',()=>profile.classList.remove('keyboard'),true);
  return {mount,present,local,resumePurchase};
})();
