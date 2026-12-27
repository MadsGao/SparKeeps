const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = name => fs.readFileSync(require.resolve('../js/'+name+'.js'),'utf8');
const data = script('data'), feed = script('feed');
function pick(s,start,end) {
  const i=s.indexOf(start), j=s.indexOf(end,i);
  assert.ok(i>=0 && j>i);
  return s.slice(i,j);
}
function setup() {
  const calls=[];
  const ctx=vm.createContext({
    route:{name:'today'}, desktopProfile:'account', feedState:{idx:0,mode:'list',offset:0},
    D:{ideaTags:new Set(),feed:[]}, Light:{refresh(){}}, normalize:x=>x,
    normalizeIdea:x=>x, $:()=>null, activeFeedQuery:()=>'', todayFeed:()=>ctx.D.feed,
    feedList:()=>ctx.D.feed, listMode:rows=>rows.map(x=>x.id).join(''), filteredFeedPath:()=>'',
    request:path=>path.includes('view=today')?new Promise((resolve,reject)=>calls.push({resolve,reject})):Promise.resolve([]),
  });
  vm.runInContext(pick(feed,'let feedPhase','function pageToday')+
    pick(data,'async function loadFilteredFeed','let overviewStatus')+
    pick(data,'async function loadLibrary','function normalizeIdea'),ctx);
  return {ctx,calls,state:()=>vm.runInContext('feedPhase',ctx)};
}

test('only a successful first response can produce an empty result',async()=>{
  const {ctx,calls,state}=setup();
  assert.equal(state(),'idle');
  assert.doesNotMatch(ctx.feedResultMarkup(),/还没有灵感/);
  const first=ctx.loadLibrary();
  assert.equal(state(),'loading');
  assert.match(ctx.feedResultMarkup(),/role="status"/);
  calls[0].reject(Error('fixture'));
  await first;
  assert.match(ctx.feedResultMarkup(),/feed-retry/);
  const retry=ctx.loadLibrary();
  calls[1].resolve([]);
  await retry;
  assert.match(ctx.feedResultMarkup(),/还没有灵感/);
});

test('late success and failure cannot replace newer data, refresh errors preserve rows',async()=>{
  const {ctx,calls,state}=setup();
  const old=ctx.loadLibrary(), stale=ctx.loadLibrary(), current=ctx.loadLibrary();
  calls[2].resolve([{id:'new'}]);await current;
  calls[1].reject(Error('stale'));calls[0].resolve([{id:'old'}]);await Promise.all([old,stale]);
  assert.equal(state(),'ready');
  const refresh=ctx.loadLibrary();calls[3].reject(Error('background'));
  await assert.rejects(refresh,/background/);
  assert.equal(ctx.D.feed[0].id,'new');
  assert.match(ctx.feedResultMarkup(),/new/);
});

test('an account change invalidates pending and filtered responses',async()=>{
  const {ctx,calls}=setup();
  ctx.filteredFeedPath=()=>'/contents?view=today&q=old';
  const old=ctx.loadLibrary();
  ctx.desktopProfile='local';
  calls.forEach(c=>c.resolve([{id:'old'}]));
  await old;
  assert.equal(ctx.D.feed.length,0);
  assert.equal(ctx.D.pendingSearch,undefined);
  ctx.filteredFeedPath=()=>'';
  const local=ctx.loadLibrary();calls.at(-1).resolve([{id:'local'}]);await local;
  assert.equal(ctx.D.feed[0].id,'local');
});

test('a previously authenticated local session with an empty profile reloads on account change',async()=>{
  const app=script('app');
  let reloads=0, clears=0;
  const ctx=vm.createContext({desktopProfile:'',libraryRevision:3,
    request:async()=>({authenticated:true,profile:'sync-new'}),
    $:()=>({replaceChildren(){clears++}}),location:{reload(){reloads++}}});
  vm.runInContext(pick(app,'let panelAuthenticated','async function signIn(')+'\npanelAuthenticated=true;',ctx);
  await ctx.startPanel();
  assert.equal(reloads,1);
  assert.equal(clears,1);
  assert.equal(ctx.libraryRevision,4);
});
