// @ts-nocheck
/* 打工魂形象与动作引擎。原样取自 prototypes/personal-agent-home-v10.html（来源 dagong-hun-lab.html），只改成模块导出。 */

let UID=0;
// ---------- color: user picks hue + saturation, lightness is derived ----------
const hsl=(h,s,l)=>`hsl(${Math.round(h)},${Math.round(s)}%,${Math.round(l)}%)`;
function hsl2hex(h,s,l){s/=100;l/=100;const k=n=>(n+h/30)%12,a=s*Math.min(l,1-l),f=n=>l-a*Math.max(-1,Math.min(k(n)-3,9-k(n),1));return '#'+[f(0),f(8),f(4)].map(x=>Math.round(x*255).toString(16).padStart(2,'0')).join('').toUpperCase();}
function pal(h,s,dark){
  return dark
    ? {hi:hsl(h,s*60,97),shade:hsl(h,s*80,55),top:hsl(h,s*60,94),bot:hsl(h,s*72,81),line:hsl(h,s*80+10,78),ink:hsl(h,s*30+12,12),glow:hsl(h,s*90,66),shadow:hsl(h,s*90,60)}
    : {hi:hsl(h,s*100,99),shade:hsl(h,s*90+10,72),top:hsl(h,Math.min(100,s*130),97),bot:hsl(h,Math.min(100,s*133),92),line:hsl(h,s*30+12,43),ink:hsl(h,s*30+12,12),glow:hsl(h,s*85,68),shadow:hsl(h,s*40+10,40)};
}
const swatch=(h,s)=>hsl(h,s*85,72);
const PRESET=[['薰衣草',252,.66],['樱粉',340,.7],['蜜桃',18,.82],['柠檬',46,.88],['薄荷',156,.58],['天空',205,.72],['雾灰',230,.08]];
// ---------- 4 base shapes (viewBox 0 0 120 120) ----------
function scal(x0,x1,n,B,a){const w=(x0-x1)/n;let d='';for(let i=0;i<n;i++){const p=x0-w*i,q=p-w;d+=`C${p-w*.08},${B+a} ${q+w*.08},${B+a} ${q},${B} `;}return d;}
const SH={
  std:{name:'标准型',sub:'',traced:1,L:24.7,R:95.2,BL:16.6,BR:104.0,T:38.0,eye:{"cy": 66.5, "gap": 11.9, "er": 6.5},blush:{"cy": 75.8, "dx": 19.9},seam:92.8,ay:82.4,d:'M61.6,38.1 C60.4,38.0 59.2,38.0 58.0,38.1 C56.8,38.2 55.6,38.3 54.4,38.5 C53.3,38.6 52.1,38.9 51.0,39.2 C49.9,39.5 48.8,39.9 47.7,40.3 C46.7,40.7 45.6,41.1 44.6,41.7 C43.6,42.2 42.6,42.8 41.6,43.4 C40.6,44.1 39.7,44.8 38.8,45.5 C37.8,46.2 36.9,47.0 36.0,47.8 C35.2,48.6 34.3,49.5 33.5,50.4 C32.8,51.3 32.0,52.2 31.4,53.2 C30.7,54.1 30.1,55.1 29.6,56.1 C29.0,57.1 28.6,58.2 28.1,59.2 C27.7,60.3 27.3,61.4 27.0,62.5 C26.6,63.6 26.3,64.7 26.0,65.8 C25.7,66.9 25.5,68.0 25.1,69.1 C24.7,70.2 24.3,71.2 23.8,72.2 C23.2,73.2 22.5,74.1 21.8,75.0 C21.2,75.9 20.4,76.8 19.8,77.8 C19.1,78.7 18.5,79.7 18.1,80.8 C17.7,81.8 17.4,82.9 17.3,84.0 C17.2,85.1 17.3,86.2 17.6,87.3 C17.8,88.3 18.3,89.4 18.9,90.3 C19.5,91.2 20.3,92.0 21.1,92.7 C21.9,93.4 22.9,94.0 23.7,94.6 C24.6,95.3 25.6,95.8 26.4,96.6 C27.2,97.3 28.0,98.1 28.7,98.9 C29.5,99.8 30.1,100.7 30.9,101.5 C31.6,102.4 32.4,103.2 33.3,103.9 C34.2,104.6 35.1,105.2 36.1,105.6 C37.1,106.1 38.2,106.3 39.2,106.5 C40.3,106.7 41.5,106.7 42.6,106.7 C43.7,106.8 44.8,106.7 45.8,106.9 C46.9,107.0 48.0,107.2 49.0,107.5 C50.0,107.8 51.0,108.2 52.1,108.6 C53.1,109.0 54.1,109.6 55.2,109.9 C56.3,110.2 57.4,110.6 58.5,110.7 C59.6,110.8 60.7,110.8 61.8,110.7 C62.9,110.5 64.0,110.2 65.1,109.8 C66.1,109.4 67.1,108.9 68.2,108.4 C69.2,108.0 70.2,107.4 71.3,107.1 C72.3,106.7 73.4,106.5 74.5,106.4 C75.6,106.3 76.7,106.4 77.9,106.3 C79.0,106.3 80.2,106.3 81.3,106.1 C82.3,105.9 83.4,105.6 84.4,105.2 C85.4,104.7 86.4,104.1 87.2,103.4 C88.1,102.7 88.8,101.8 89.5,101.0 C90.2,100.1 90.8,99.1 91.5,98.3 C92.3,97.4 93.0,96.6 93.8,95.9 C94.6,95.2 95.5,94.6 96.4,94.0 C97.3,93.3 98.3,92.7 99.1,92.0 C99.9,91.3 100.6,90.5 101.2,89.5 C101.8,88.6 102.2,87.6 102.4,86.5 C102.7,85.5 102.7,84.4 102.6,83.3 C102.4,82.2 102.1,81.1 101.6,80.1 C101.2,79.1 100.5,78.2 99.9,77.3 C99.3,76.3 98.5,75.5 97.9,74.6 C97.3,73.7 96.6,72.8 96.1,71.8 C95.6,70.8 95.2,69.8 94.9,68.7 C94.5,67.6 94.2,66.5 93.9,65.4 C93.6,64.3 93.2,63.2 92.9,62.1 C92.5,61.1 92.1,60.0 91.6,58.9 C91.2,57.9 90.7,56.9 90.1,55.8 C89.5,54.8 88.9,53.9 88.3,52.9 C87.6,51.9 86.9,51.0 86.1,50.1 C85.3,49.2 84.5,48.4 83.6,47.5 C82.8,46.7 81.9,46.0 80.9,45.2 C80.0,44.5 79.0,43.9 78.0,43.2 C77.1,42.6 76.1,42.1 75.0,41.6 C74.0,41.1 73.0,40.6 71.9,40.2 C70.8,39.8 69.7,39.4 68.6,39.1 C67.5,38.8 66.4,38.5 65.2,38.4 C64.0,38.2 62.8,38.1 61.6,38.1 Z'},
  tall:{name:'高个型',sub:'修长轻盈',L:31,R:89,T:18,eye:{cy:50,gap:12,er:6.6},ay:64,
    d:`M31,50 C31,31 44,18 60,18 C76,18 89,31 89,50 C89,68 86,80 77,90 C70,98 71,105 81,108 C67,113 56,106 56,98 C44,90 31,74 31,50Z`},
  box:{name:'方团型',sub:'',traced:1,L:20.7,R:99.4,BL:12.0,BR:108.6,T:36.2,eye:{"cy": 67.1, "gap": 13.7, "er": 6.5},blush:{"cy": 75.8, "dx": 21.4},seam:92.3,ay:81.7,d:'M58.3,36.4 C57.0,36.4 55.6,36.4 54.3,36.5 C53.0,36.6 51.7,36.7 50.4,36.9 C49.1,37.1 47.8,37.2 46.6,37.5 C45.3,37.7 44.1,38.0 42.9,38.3 C41.7,38.7 40.5,39.1 39.3,39.6 C38.2,40.2 37.1,40.8 36.0,41.4 C35.0,42.1 33.9,42.9 32.9,43.7 C32.0,44.5 31.0,45.4 30.2,46.4 C29.4,47.4 28.6,48.4 27.9,49.4 C27.2,50.5 26.5,51.6 26.0,52.7 C25.4,53.8 24.9,55.0 24.4,56.1 C24.0,57.3 23.6,58.5 23.3,59.7 C22.9,61.0 22.7,62.2 22.4,63.4 C22.1,64.7 21.9,66.0 21.6,67.2 C21.3,68.4 21.1,69.7 20.7,70.8 C20.2,72.0 19.7,73.1 19.1,74.2 C18.5,75.2 17.7,76.2 17.0,77.3 C16.3,78.3 15.5,79.3 14.9,80.4 C14.3,81.4 13.7,82.6 13.4,83.7 C13.1,84.8 13.0,86.0 13.1,87.2 C13.1,88.3 13.5,89.5 14.0,90.5 C14.5,91.6 15.2,92.5 16.0,93.4 C16.8,94.3 17.8,95.0 18.7,95.7 C19.6,96.5 20.6,97.1 21.4,98.0 C22.2,98.8 22.9,99.7 23.7,100.6 C24.4,101.6 25.1,102.6 25.9,103.6 C26.7,104.5 27.5,105.5 28.4,106.3 C29.4,107.2 30.4,107.9 31.5,108.5 C32.6,109.1 33.7,109.6 34.9,110.0 C36.1,110.3 37.3,110.6 38.5,110.7 C39.7,110.8 41.0,110.8 42.3,110.7 C43.6,110.7 44.9,110.6 46.2,110.6 C47.5,110.5 48.8,110.5 50.1,110.6 C51.4,110.6 52.7,110.8 54.0,110.8 C55.3,110.9 56.6,111.1 57.9,111.1 C59.2,111.2 60.5,111.2 61.8,111.2 C63.1,111.1 64.5,111.0 65.8,111.0 C67.1,110.9 68.4,110.8 69.7,110.8 C71.0,110.7 72.3,110.7 73.6,110.7 C74.9,110.7 76.2,110.8 77.4,110.8 C78.7,110.9 80.0,110.9 81.2,110.8 C82.5,110.7 83.7,110.6 84.9,110.3 C86.1,109.9 87.3,109.5 88.3,108.9 C89.4,108.3 90.5,107.6 91.4,106.8 C92.3,106.0 93.2,105.1 94.0,104.1 C94.7,103.2 95.4,102.1 96.2,101.1 C96.9,100.2 97.6,99.2 98.4,98.3 C99.3,97.5 100.2,96.7 101.1,95.9 C102.0,95.1 103.0,94.4 103.8,93.6 C104.6,92.7 105.4,91.8 105.9,90.8 C106.5,89.7 106.9,88.6 107.0,87.4 C107.1,86.3 107.1,85.1 106.8,83.9 C106.6,82.8 106.1,81.6 105.5,80.6 C105.0,79.5 104.2,78.5 103.5,77.5 C102.8,76.5 102.0,75.6 101.4,74.5 C100.8,73.5 100.3,72.4 99.8,71.2 C99.4,70.1 99.1,68.9 98.8,67.6 C98.6,66.4 98.4,65.1 98.1,63.9 C97.8,62.6 97.6,61.4 97.3,60.2 C96.9,58.9 96.5,57.7 96.1,56.6 C95.6,55.4 95.1,54.3 94.5,53.1 C94.0,52.0 93.3,50.9 92.6,49.9 C91.9,48.8 91.1,47.8 90.3,46.8 C89.4,45.9 88.5,45.0 87.5,44.2 C86.5,43.3 85.5,42.6 84.4,41.9 C83.4,41.2 82.2,40.6 81.1,40.1 C80.0,39.6 78.8,39.1 77.6,38.7 C76.4,38.3 75.2,38.0 74.0,37.7 C72.7,37.4 71.4,37.2 70.2,37.1 C68.9,36.9 67.6,36.8 66.3,36.7 C64.9,36.6 63.6,36.5 62.3,36.4 C61.0,36.4 59.6,36.3 58.3,36.4 Z'},
  wisp:{name:'飘逸型',sub:'',traced:1,L:25.7,R:95.4,BL:19.2,BR:101.3,T:16.0,eye:{"cy": 44.7, "gap": 12.4, "er": 6.5},blush:{"cy": 52.1, "dx": 19.0},seam:73.6,ay:64.0,d:'M58.2,16.2 C56.8,16.2 55.5,16.3 54.1,16.5 C52.8,16.7 51.5,17.0 50.3,17.4 C49.0,17.7 47.8,18.1 46.6,18.6 C45.4,19.1 44.3,19.7 43.2,20.4 C42.0,21.0 40.9,21.8 39.9,22.6 C38.8,23.4 37.8,24.3 36.9,25.2 C35.9,26.2 35.0,27.2 34.2,28.2 C33.3,29.3 32.6,30.4 31.9,31.5 C31.2,32.6 30.6,33.7 30.0,34.9 C29.5,36.1 29.1,37.3 28.6,38.5 C28.2,39.8 27.9,41.0 27.6,42.3 C27.2,43.5 26.9,44.8 26.5,46.0 C26.2,47.3 25.7,48.5 25.2,49.7 C24.7,50.9 24.0,52.0 23.4,53.1 C22.8,54.3 22.1,55.4 21.6,56.5 C21.2,57.7 20.8,58.9 20.6,60.0 C20.5,61.2 20.5,62.4 20.8,63.5 C21.1,64.6 21.7,65.7 22.3,66.6 C23.0,67.6 24.0,68.3 24.9,69.1 C25.8,69.9 26.9,70.5 27.9,71.3 C28.9,72.1 29.8,72.9 30.7,73.8 C31.7,74.6 32.6,75.6 33.5,76.5 C34.4,77.4 35.4,78.2 36.1,79.1 C36.9,80.0 37.6,80.8 38.0,81.7 C38.3,82.7 38.4,83.6 38.3,84.6 C38.1,85.6 37.5,86.7 37.1,87.8 C36.6,88.9 35.9,90.0 35.4,91.2 C35.0,92.4 34.5,93.6 34.3,94.8 C34.0,96.0 33.9,97.3 34.0,98.5 C34.1,99.8 34.3,101.0 34.8,102.1 C35.2,103.3 35.8,104.4 36.6,105.3 C37.3,106.3 38.3,107.2 39.2,107.9 C40.2,108.6 41.3,109.2 42.3,109.5 C43.3,109.8 44.4,109.9 45.2,109.7 C45.9,109.5 46.5,109.0 47.0,108.3 C47.5,107.6 47.7,106.6 48.0,105.6 C48.4,104.7 48.8,103.6 49.4,102.7 C50.0,101.8 50.9,100.9 51.8,100.2 C52.8,99.5 53.9,98.9 55.1,98.4 C56.2,97.8 57.5,97.4 58.7,96.9 C59.9,96.5 61.1,96.1 62.3,95.6 C63.5,95.2 64.7,94.7 65.9,94.2 C67.1,93.8 68.3,93.3 69.5,92.7 C70.7,92.2 71.9,91.7 73.0,91.1 C74.1,90.5 75.3,89.8 76.4,89.1 C77.5,88.4 78.6,87.6 79.6,86.8 C80.7,86.0 81.7,85.1 82.7,84.1 C83.6,83.2 84.6,82.2 85.5,81.2 C86.3,80.2 87.1,79.1 87.9,78.0 C88.6,77.0 89.3,75.8 89.9,74.8 C90.6,73.7 91.2,72.6 92.0,71.7 C92.7,70.7 93.5,69.8 94.3,68.9 C95.1,68.0 96.1,67.2 96.9,66.3 C97.6,65.3 98.4,64.3 98.9,63.3 C99.4,62.2 99.7,61.0 99.8,59.8 C99.9,58.6 99.7,57.4 99.4,56.2 C99.1,55.0 98.5,53.8 97.9,52.7 C97.4,51.6 96.6,50.5 96.0,49.4 C95.4,48.3 94.9,47.2 94.4,46.0 C93.9,44.8 93.5,43.6 93.1,42.4 C92.7,41.2 92.3,40.0 91.8,38.8 C91.3,37.6 90.8,36.4 90.3,35.2 C89.7,34.1 89.1,32.9 88.4,31.8 C87.7,30.7 87.0,29.6 86.1,28.6 C85.3,27.5 84.4,26.5 83.4,25.6 C82.5,24.6 81.5,23.7 80.4,22.9 C79.4,22.0 78.3,21.3 77.2,20.6 C76.1,19.9 74.9,19.4 73.7,18.8 C72.5,18.3 71.3,17.9 70.1,17.5 C68.8,17.1 67.5,16.9 66.2,16.7 C64.9,16.4 63.6,16.3 62.2,16.2 C60.9,16.1 59.5,16.1 58.2,16.2 Z'}
};
const KS=Object.keys(SH);
// ---------- face ----------
const EXP={
  def:{n:'默认',e:{}},
  happy:{n:'开心',e:{k:'arc'}},
  focus:{n:'专注',e:{lidO:.12,lidI:.48}},
  tired:{n:'疲惫 / 摸鱼',e:{lidO:.5,lidI:.5,dy:1.5},fx:'puff'},
  wow:{n:'惊讶',e:{s:.9},fx:'lines'},
  think:{n:'思考',e:{k:'gt'},fx:'bubble'},
  work:{n:'工作中',e:{dy:1.5},fx:'laptop',prop:'glasses'},
  done:{n:'完成 / 成就',e:{k:'star'},fx:'sparkle'},
};
const star5=(x,y,r)=>'M'+Array.from({length:10},(_,i)=>{const a=-Math.PI/2+i*Math.PI/5,rr=i%2?r*.46:r;return `${(x+Math.cos(a)*rr).toFixed(2)},${(y+Math.sin(a)*rr).toFixed(2)}`;}).join(' L')+'Z';
const star4=(x,y,r)=>`M${x},${y-r} Q${x+r*.18},${y-r*.18} ${x+r},${y} Q${x+r*.18},${y+r*.18} ${x},${y+r} Q${x-r*.18},${y+r*.18} ${x-r},${y} Q${x-r*.18},${y-r*.18} ${x},${y-r}Z`;
function eye(x,y,er,o,u,i,P){
  const ery=er*1.22,hl=(cx,cy,rx,ry)=>`<circle cx="${cx+rx*.32}" cy="${cy-ry*.36}" r="${rx*.4}" fill="#fff"/><circle cx="${cx-rx*.34}" cy="${cy+ry*.3}" r="${rx*.15}" fill="#fff" opacity=".85"/>`;
  if(o.k==='arc') return `<path d="M${x-er},${y+2} Q${x},${y-ery*1.3} ${x+er},${y+2}" stroke="${P.ink}" stroke-width="${er*.5}" fill="none" stroke-linecap="round"/>`;
  if(o.k==='gt'){const d=i?-1:1;return `<path d="M${x-d*er*.7},${y-er*.78} L${x+d*er*.6},${y} L${x-d*er*.7},${y+er*.78}" stroke="${P.ink}" stroke-width="${er*.46}" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;}
  if(o.k==='star') return `<ellipse cx="${x}" cy="${y}" rx="${er}" ry="${ery}" fill="${P.ink}"/><path d="${star5(x,y+.6,er*.8)}" fill="#FFC83D" stroke="#E3A21A" stroke-width=".6" stroke-linejoin="round"/><circle cx="${x+er*.45}" cy="${y-ery*.55}" r="${er*.18}" fill="#fff"/>`;
  const sc=o.s||1,rx=er*sc,ry=ery*sc,ex=x+(o.dx||0),ey=y+(o.dy||0);
  const top=y-ery*1.15,h=ery*2.3,Lx=x-er*1.6,Rx=x+er*1.6,lo=o.lidO||0,li=o.lidI||0;
  const yl=top+h*(i?li:lo),yr=top+h*(i?lo:li),id=`k${u}_${i}`;
  let s=`<clipPath id="${id}"><polygon points="${Lx},${yl} ${Rx},${yr} ${Rx},${y+ery*2} ${Lx},${y+ery*2}"/></clipPath><g clip-path="url(#${id})"><ellipse cx="${ex}" cy="${ey}" rx="${rx}" ry="${ry}" fill="${P.ink}"/>${hl(ex,ey,rx,ry)}</g>`;
  if(lo>.04||li>.04){const f=X=>yl+(yr-yl)*(X-Lx)/(Rx-Lx),a=x-er*1.15,b=x+er*1.15;s+=`<line x1="${a}" y1="${f(a)}" x2="${b}" y2="${f(b)}" stroke="${P.ink}" stroke-width="${er*.36}" stroke-linecap="round"/>`;}
  return s;
}
function face(g,E,u,P){
  const {cy,gap,er}=g.eye,xs=[60-gap,60+gap],o=E.e;
  return `<g class="ey" style="animation-delay:-${(u*.77)%4.8}s">${xs.map((x,i)=>eye(x,cy,er,o,u,i,P)).join('')}</g>`+
    xs.map((x,i)=>`<ellipse cx="${x+(i?1:-1)*er*.6}" cy="${cy+er*1.45}" rx="${er*.85}" ry="${er*.5}" fill="#FFA0B8" opacity=".72"/>`).join('');
}
// ---------- effects layer ----------
function cloud(cs,fill,P,sw){return cs.map(([x,y,r])=>`<circle cx="${x}" cy="${y}" r="${r}" fill="none" stroke="${P.line}" stroke-width="${sw*2}" vector-effect="non-scaling-stroke"/>`).join('')+cs.map(([x,y,r])=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}"/>`).join('');}
function FX(k,g,P,sw,OL){
  const R=g.R,T=g.T,cy=g.eye.cy;
  if(k==='lines') return `<g class="fk" stroke="#FFC23D" stroke-width="3.4" stroke-linecap="round"><path d="M${R-12},${T-3} l1,-9"/><path d="M${R-4},${T+2} l6,-7"/><path d="M${R+1},${T+10} l8,-3"/></g>`;
  if(k==='bubble') return `<g class="tw" style="animation-duration:2.4s"><circle cx="${R-3}" cy="${T+5}" r="2.2" fill="#fff" ${OL}/><circle cx="${R+3}" cy="${T-2}" r="3.2" fill="#fff" ${OL}/>${cloud([[R+10,T-11,6.5],[R+17,T-14,6],[R+13,T-20,6],[R+5,T-17,5]],'#fff',P,sw)}</g>`;
  if(k==='puff') return `<g class="tw" style="animation-duration:2.8s">${cloud([[R+1,cy+12,4.6],[R+7,cy+9,5.2],[R+7,cy+15,4.2]],'#EAF4FF',P,sw)}</g>`;
  if(k==='laptop'){const y0=cy+g.eye.er*1.9;return `<g transform="rotate(-5 60 ${y0+14})"><rect x="38" y="${y0}" width="44" height="27" rx="4" fill="#3E3A80" ${OL}/><rect x="33" y="${y0+26}" width="54" height="5.5" rx="2.7" fill="#2C2963" ${OL}/>${ZL(60,(y0+18.5)-4.68,12.35,P.glow)}</g>`;}
  if(k==='sparkle') return `<g class="tw"><path d="${star4(R+3,T+1,7.5)}" fill="#FFD45A" stroke="#E5A425" stroke-width="1" vector-effect="non-scaling-stroke"/></g><g class="tw" style="animation-delay:-.8s"><path d="${star4(R+13,T+13,4.4)}" fill="#FFD45A" stroke="#E5A425" stroke-width="1" vector-effect="non-scaling-stroke"/></g>`;
  return '';
}
// 早日退休俱乐部 Z 标志（Frakio Work 内所有 logo 统一用它）
const ZPATH='M7.5,0 L54.2,0 L41.5,16.2 L22.1,16.2 C14,16.2 7.5,8 7.5,0Z M61.8,0 L98.2,0 L37.3,77.7 L0,77.7Z M66.8,9.1 L78.7,9.1 L31.2,69.6 L18.8,69.6Z M56.4,62.4 L86.1,62.4 C93,62.4 100,69 100,77.7 L44.3,77.7Z';
const ZL=(x,y,w,fill)=>`<path d="${ZPATH}" fill="${fill}" fill-rule="evenodd" transform="translate(${x-w/2} ${y-w*.39}) scale(${w/100})"/>`;
// ---------- props layer ----------
const PROP_N={'':'无',glasses:'眼镜',hat:'安全帽',phones:'耳机',cap:'棒球帽'};
const PROP_S={glasses:'思考 / 阅读',hat:'执行 / 部署',phones:'专注 / 工作',cap:'日常 / 休闲'};
function PROP(k,g,P,sw,OL){
  const {L,R,T}=g,{cy,gap,er}=g.eye,w=R-L;
  if(k==='glasses'){const r=er*1.6;return [60-gap,60+gap].map(x=>`<circle cx="${x}" cy="${cy}" r="${r}" fill="#fff" fill-opacity=".2" stroke="#1E1B2E" stroke-width="${sw+.9}" vector-effect="non-scaling-stroke"/>`).join('')+`<path d="M${60-gap+r},${cy-1} Q60,${cy-4.5} ${60+gap-r},${cy-1} M${60-gap-r},${cy-2} L${L+1.5},${cy-4} M${60+gap+r},${cy-2} L${R-1.5},${cy-4}" stroke="#1E1B2E" stroke-width="${sw+.6}" vector-effect="non-scaling-stroke" fill="none" stroke-linecap="round"/>`;}
  if(k==='hat'){const hb=T+12;return `<path d="M${60-w*.4},${hb} C${60-w*.4},${T-12} ${60+w*.4},${T-12} ${60+w*.4},${hb}Z" fill="#FFC93C" ${OL}/><path d="M60,${T-5} V${hb-1} M${60-w*.2},${T-1} Q${60-w*.24},${T+5} ${60-w*.25},${hb-1} M${60+w*.2},${T-1} Q${60+w*.24},${T+5} ${60+w*.25},${hb-1}" stroke="#E59E12" stroke-width="2" fill="none" stroke-linecap="round"/><rect x="${60-w*.52}" y="${hb-2.5}" width="${w*1.04}" height="6.5" rx="3.2" fill="#FFB31F" ${OL}/>`;}
  if(k==='phones') return `<path d="M${L+4},${cy-5} C${L-1},${T-14} ${R+1},${T-14} ${R-4},${cy-5}" fill="none" stroke="${P.line}" stroke-width="7.5" stroke-linecap="round"/><path d="M${L+4},${cy-5} C${L-1},${T-14} ${R+1},${T-14} ${R-4},${cy-5}" fill="none" stroke="#4B43A6" stroke-width="4.2" stroke-linecap="round"/><rect x="${L-7}" y="${cy-15}" width="13" height="25" rx="6.5" fill="#3B3478" ${OL}/><rect x="${R-6}" y="${cy-15}" width="13" height="25" rx="6.5" fill="#3B3478" ${OL}/>${ZL(R+.5,(cy+1.5)-3.96,10.45,P.glow)}`;
  if(k==='cap') return `<path d="M${L+6},${T+16} Q${L-14},${T+12} ${L-13},${T+21} Q${L+8},${T+25} ${60},${T+18}Z" fill="#2E3366" ${OL}/><path d="M${L+5},${T+17} C${L+5},${T-9} ${R-5},${T-9} ${R-5},${T+17}Z" fill="#22264A" ${OL}/><circle cx="${60+w*.05}" cy="${T-2.5}" r="2.4" fill="#2E3366" ${OL}/>${ZL(60+w*.1,(T+12)-4.32,11.4,'#fff')}`;
  return '';
}
// ===================== 动作片段库（自己编排） =====================
// k: [offset, y, rotate, scaleX, scaleY, opacity, x, 'b'=这一段用回弹缓动]
// g: 视线轨道 [offset, gx(-1..1), gy(-1..1)]   a: 手臂动作   it: 重复次数
const CLIP={
  acknowledge:{n:'轻轻点头',d:360,k:[[0],[.38,2.2,2,.99,.97],[1]]},
  breathe:{n:'呼吸',d:2000,k:[[0],[.5,0,0,1.035,.965],[1]]},
  look:{n:'左右张望',d:2400,k:[[0],[.3,0,-4],[.7,0,4],[1]],g:[[0,0,0],[.25,-1,0],[.65,1,-.2],[1,0,0]]},
  hop:{n:'小跳',d:750,k:[[0],[.18,2,0,1.12,.86],[.45,-14,0,.92,1.1],[.7,0,0,1.14,.85,1,0,'b'],[1]]},
  dhop:{n:'连跳两下',d:1250,k:[[0],[.1,2,0,1.12,.86],[.26,-13,0,.92,1.1],[.4,0,0,1.12,.86],[.56,-20,0,.9,1.13],[.76,0,0,1.16,.84,1,0,'b'],[1]],a:'cheer'},
  spinhop:{n:'转圈跳',d:1150,o:'c',k:[[0],[.15,2,0,1.1,.88],[.5,-18,360,.92,1.1],[.78,0,360,1.14,.86,1,0,'b'],[1,0,360]],a:'cheer'},
  laugh:{n:'笑到发抖',d:1000,k:[[0],[.12,-5,0,.97,1.04],[.25,0,0,1.05,.95],[.37,-5,0,.97,1.04],[.5,0,0,1.05,.95],[.62,-4,0,.98,1.03],[.75,0,0,1.04,.96],[1]]},
  shake:{n:'较劲抖动',d:650,k:[[0],[.08,1,0,1.04,.96],[.16,1,0,1.04,.96,1,-1.8],[.26,1,0,1.04,.96,1,1.8],[.36,1,0,1.04,.96,1,-1.8],[.46,1,0,1.04,.96,1,1.8],[.56,1,0,1.04,.96,1,-1.2],[.66,1,0,1.04,.96,1,1.2],[.78,1,0,1.04,.96],[1]]},
  lean:{n:'凑近盯着',d:1600,k:[[0],[.3,2,0,1.07,.95],[.8,2,0,1.07,.95],[1]],g:[[0,0,0],[.3,0,.6],[.8,0,.6],[1,0,0]]},
  sink:{n:'瘫下去',d:2400,k:[[0],[.45,4,0,1.13,.84],[.8,4,0,1.13,.84],[1]]},
  nod:{n:'打瞌睡点头',d:2500,k:[[0],[.35,2,6,1.02,.95],[.55,3,10,1.03,.93],[.6,-2,0,.98,1.04,1,0,'b'],[.8,0,2],[1]]},
  yawn:{n:'伸懒腰',d:2100,k:[[0],[.35,-4,0,.9,1.14],[.6,-4,0,.9,1.14],[.8,3,0,1.1,.88,1,0,'b'],[1]],a:'cheer'},
  jump:{n:'吓一跳',d:950,k:[[0],[.12,-18,0,.86,1.18],[.3,-14,0,.95,1.05],[.6,0,0,1.1,.9,1,0,'b'],[1]],a:'flap'},
  freeze:{n:'愣住',d:1000,k:[[0],[.08,-2,0,1.06,.95],[.14,-2,0,1.06,.95,1,-1.5],[.2,-2,0,1.06,.95,1,1.5],[.26,-2,0,1.06,.95],[.85,-2,0,1.06,.95],[1]]},
  tilt:{n:'歪头想',d:2600,k:[[0],[.3,0,-9],[.65,0,7],[1]],g:[[0,.6,-.8],[.3,-.6,-.9],[.65,.7,-.9],[1,.6,-.8]]},
  ponder:{n:'琢磨',d:2000,k:[[0],[.4,-3,5,.98,1.02],[.75,-3,5,.98,1.02],[1]],g:[[0,0,0],[.4,.8,-1],[.75,.8,-1],[1,0,0]]},
  type:{n:'敲键盘',d:520,it:3,k:[[0],[.25,1.5,0,1.02,.97],[.5],[.75,1.5,0,1.02,.97],[1]]},
  glance:{n:'瞄你一眼',d:1800,k:[[0],[.3,0,-3],[.7,0,-3],[1]],g:[[0,0,.8],[.3,-.9,-.3],[.7,-.9,-.3],[1,0,.8]]},
  spin:{n:'得意转圈',d:1300,o:'c',k:[[0],[.15,3,0,1.12,.86],[.55,-22,360,.9,1.12],[.8,0,360,1.16,.84,1,0,'b'],[1,0,360]],a:'cheer'},
  puff:{n:'挺胸骄傲',d:1700,k:[[0],[.25,-6,0,1.14,1.14,1,0,'b'],[.75,-6,0,1.14,1.14],[1]]},
  reach:{n:'凑过来挥手',d:1900,k:[[0],[.3,-6,0,1.12,1.12,1,0,'b'],[.8,-6,0,1.12,1.12],[1]],a:'wave'},
  peek:{n:'探头',d:1600,k:[[0],[.3,-2,-10,1,1,1,-6],[.7,-2,-10,1,1,1,-6],[1]],g:[[0,0,0],[.3,-.8,0],[.7,-.8,0],[1,0,0]]},
  fade:{n:'吓到变淡',d:1900,k:[[0],[.1,-6,0,.82,.9,.35],[.15,-6,0,.82,.9,.35,-2],[.2,-6,0,.82,.9,.35,2],[.25,-6,0,.82,.9,.35,-2],[.3,-6,0,.82,.9,.35,2],[.35,-6,0,.82,.9,.35],[.75,-4,0,.85,.92,.4],[1]]},
  stomp:{n:'跺脚',d:950,k:[[0],[.2,-7,0,.95,1.06],[.35,2,0,1.16,.84],[.45,2,0,1.16,.84,1,-2],[.55,2,0,1.16,.84,1,2],[.65,1,0,1.1,.9],[1]]},
  turn:{n:'害羞扭开',d:1900,k:[[0],[.3,1,-8,.92,.96,1,-4],[.8,1,-8,.92,.96,1,-4],[1]],g:[[0,0,0],[.3,-.9,.7],[.8,-.9,.7],[1,0,0]]},
  slump:{n:'委屈下沉',d:2500,k:[[0],[.5,5,-3,1.06,.9],[.85,5,-3,1.06,.9],[1]]},
  sleepy:{n:'睡觉呼吸',d:3200,k:[[0],[.5,1,0,1.06,.94],[1]]},
};
// ===================== 状态：表情 + 动作池 + 魂专属通道 =====================
// f: 眼睛参数  p: 动作池  H: 漂浮高度(精力)  t: 尾巴 [摆幅°, 周期ms]  gap: 两段动作之间的随机间隔
const STATES={
  idle:{n:'待机',f:{},p:['breathe','look','hop'],H:4,t:[3,2600],gap:[900,2200]},
  happy:{n:'开心',f:{k:'arc'},p:['dhop','spinhop','laugh'],H:8,t:[9,480],gap:[300,900]},
  focus:{n:'专注',f:{lidO:.12,lidI:.48},p:['shake','lean'],H:2,t:[2,700],gap:[500,1200]},
  tired:{n:'疲惫 / 摸鱼',f:{lidO:.5,lidI:.5,dy:1.5},p:['sink','nod','yawn'],H:0,t:[1.5,4200],fx:'puff',gap:[600,1500]},
  wow:{n:'惊讶',f:{s:1.15},p:['jump','freeze'],H:6,t:[6,260],fx:'lines',gap:[500,1200]},
  think:{n:'思考',f:{dx:2,dy:-2.5},p:['tilt','ponder'],H:5,t:[4,1800],fx:'bubble',gap:[300,900]},
  work:{n:'工作中',f:{dy:1.5},p:['type','type','glance'],H:3,t:[3,900],fx:'laptop',prop:'glasses',gap:[150,500]},
  done:{n:'完成',f:{k:'star'},p:['spin','puff'],H:9,t:[8,450],fx:'sparkle',gap:[400,1000]},
  wait:{n:'等你',f:{s:1.08},p:['reach','peek'],H:6,t:[5,1200],gap:[500,1200]},
  scared:{n:'吓到（魂专属）',f:{s:.78},p:['fade'],H:3,t:[12,170],gap:[700,1400]},
  angry:{n:'小脾气',f:{lidO:.15,lidI:.55},p:['stomp','shake'],H:1,t:[4,250],fx:'anger',gap:[500,1100]},
  shy:{n:'害羞',f:{dy:2.5,dx:-2,s:.92},p:['turn'],H:3,t:[3,1400],gap:[600,1300]},
  sad:{n:'委屈',f:{lidO:.42,lidI:.1,dy:1.5},p:['slump'],H:0,t:[1,3200],fx:'tear',gap:[700,1400]},
  sleep:{n:'睡着',f:{k:'line'},p:['sleepy'],H:1,t:[1,5000],fx:'zzz',gap:[0,200]},
};
const SIDS=Object.keys(STATES);
// ===================== 引擎：分层的打工魂 =====================
const wait=ms=>new Promise(r=>setTimeout(r,ms)),pick=a=>a[Math.floor(Math.random()*a.length)];
const BOUNCE='cubic-bezier(.34,1.56,.64,1)',EASE='cubic-bezier(.4,0,.3,1)';
function eyeX(x,y,er,o,u,i,P){
  if(o.k==='line') return `<path d="M${x-er*.95},${y+1} Q${x},${y+er*.6} ${x+er*.95},${y+1}" stroke="${P.ink}" stroke-width="${er*.42}" fill="none" stroke-linecap="round"/>`;
  return eye(x,y,er,o,u,i,P);
}
function FX2(k,g,P,sw,OL){
  if(k==='zzz') return `<g class="fk" font-family="-apple-system,sans-serif" font-weight="800" fill="${P.line}"><text x="${g.R-4}" y="${g.T+6}" font-size="11">z</text><text x="${g.R+5}" y="${g.T-4}" font-size="8">z</text></g>`;
  if(k==='anger') return `<g stroke="#FF5A6A" stroke-width="2.4" stroke-linecap="round" fill="none" transform="translate(${g.R-8} ${g.T+4})"><path d="M-4,-1 q3,0 3,-3"/><path d="M1,-4 q0,3 3,3"/><path d="M4,1 q-3,0 -3,3"/><path d="M-1,4 q0,-3 -3,-3"/></g>`;
  if(k==='tear'){const x=60-g.eye.gap-g.eye.er*1.1,y=g.eye.cy+g.eye.er*.8;return `<path d="M${x},${y} q-2.4,4.4 0,6 q2.4,-1.6 0,-6z" fill="#8FD0FF" stroke="${P.line}" stroke-width="1" vector-effect="non-scaling-stroke"/>`;}
  return FX(k,g,P,sw,OL);
}
function makeBot(host,{px=120,small=false,shape='std',h=252,s=.66,prop='',dark=false,lag=true,noFx=false,staticPose=false}={}){
  const g=SH[shape],P=pal(h,s,dark),u=++UID,seam=g.seam||g.eye.cy+g.eye.er*2.3;
  const sw=g.traced?Math.max(1,Math.min(2.2,px*.016)):small?1.4:px>=96?2.6:px>=56?2.2:px>=36?1.8:px>=26?1.4:1.2;
  const OL=`stroke="${P.line}" stroke-width="${sw}" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"`;
  const er=g.eye.er*(small?1.3:1),xs=[60-g.eye.gap,60+g.eye.gap];
  const arm=(x,r)=>`<ellipse cx="${x}" cy="${g.ay}" rx="7" ry="5.2" transform="rotate(${r} ${x} ${g.ay})" fill="${P.bot}" ${OL}/>`;
  const hx=g.traced?60-(g.R-g.L)*.26:g.L+(g.R-g.L)*.27,hy=g.T+(g.eye.cy-g.T)*(g.traced?.32:.42),body=g.traced?`<path d="${g.d}" fill="url(#gf${u})"/><path d="${g.d}" fill="url(#gs${u})" ${OL}/>`:`<path d="${g.d}" fill="url(#gf${u})" ${OL}/>`;
  host.innerHTML=`<svg width="${px}" height="${px}" viewBox="0 0 120 120"><defs>${g.traced?`<radialGradient id="gf${u}" cx=".42" cy=".3" r=".8"><stop offset="0" stop-color="${P.hi}"/><stop offset=".55" stop-color="${P.top}"/><stop offset="1" stop-color="${P.bot}"/></radialGradient><linearGradient id="gs${u}" x1="0" y1="0" x2="0" y2="1"><stop offset=".5" stop-color="${P.shade}" stop-opacity="0"/><stop offset="1" stop-color="${P.shade}" stop-opacity="${dark?.18:.3}"/></linearGradient><radialGradient id="gb${u}"><stop offset="0" stop-color="#FCA9C8" stop-opacity=".95"/><stop offset="1" stop-color="#FCB9D4" stop-opacity="0"/></radialGradient>`:`<linearGradient id="gf${u}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${P.top}"/><stop offset="1" stop-color="${P.bot}"/></linearGradient>`}<filter id="gw${u}" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="6"/></filter><filter id="sb${u}" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.4"/></filter><clipPath id="cu${u}"><rect x="-30" y="-40" width="180" height="${seam+40.6}"/></clipPath><clipPath id="cd${u}"><rect x="-30" y="${seam}" width="180" height="${150-seam}"/></clipPath></defs>`+
    `<ellipse class="shd" cx="60" cy="116" rx="${(g.R-g.L)*.32}" ry="3.6" fill="${P.shadow}" opacity="${dark?.5:.16}" filter="url(#sb${u})"/>`+
    `<g class="bob" style="animation-delay:-${(u*.53)%3.2}s"><g class="lift"><g class="mv">${dark?`<path d="${g.d}" fill="${P.glow}" opacity=".6" filter="url(#gw${u})"/>`:''}`+
    (small||g.traced?'':`<g class="aL">${arm(g.L-2,-25)}</g><g class="aR">${arm(g.R+2,25)}</g>`)+
    `<g clip-path="url(#cu${u})">${body}</g><g class="tail"><g clip-path="url(#cd${u})">${body}</g></g>`+
    `<ellipse cx="${hx}" cy="${hy}" rx="7.5" ry="4" transform="rotate(-32 ${hx} ${hy})" fill="#fff" opacity=".85"/><g class="gz"><g class="blk"><g class="lids"></g></g></g>`+
    (small?'':g.traced?`<g class="blush">${[-1,1].map(d=>`<ellipse cx="${60+d*g.blush.dx}" cy="${g.blush.cy}" rx="${er*1.3}" ry="${er*.95}" fill="url(#gb${u})"/>`).join('')}</g>`:`<g class="blush">${xs.map((x,i)=>`<ellipse cx="${x+(i?1:-1)*er*.6}" cy="${g.eye.cy+er*1.45}" rx="${er*.85}" ry="${er*.5}" fill="#FFA0B8" opacity=".72"/>`).join('')}</g>`)+
    `<g class="fx"></g></g><g class="pv"></g></g></g></svg>`;
  const q=c=>host.querySelector('.'+c),R={};
  ['mv','pv','lift','tail','lids','blk','gz','fx','aL','aR','shd'].forEach(c=>R[c]=q(c));
  const org=(el,x,y)=>{if(el){el.style.transformBox='view-box';el.style.transformOrigin=`${x}px ${y}px`;}};
  org(R.mv,60,104);org(R.pv,60,104);org(R.tail,60,seam);org(R.aL,g.L+4,g.ay);org(R.aR,g.R-4,g.ay);
  R.blk.style.transformBox='fill-box';R.blk.style.transformOrigin='center';
  R.shd.style.transformBox='fill-box';R.shd.style.transformOrigin='center';
  R.lift.style.transition='transform .8s '+BOUNCE;R.shd.style.transition='transform .8s, opacity .8s';
  return engine(R,{g,P,u,er,xs,sw,OL,small,prop,dark,lag,noFx,staticPose});
}
function engine(R,{g,P,u,er,xs,sw,OL,small,prop,dark,lag,noFx,staticPose}){
  let kind='',cur={s:1,dx:0,dy:0,lidO:0,lidI:0},anims=[],tailA=null,stId='',alive=true,bT=0,faceTimer=0,faceFrame=0,blinkAnimation=null;
  const drawEyes=()=>{const o={...cur};if(kind)o.k=kind;R.lids.innerHTML=xs.map((x,i)=>eyeX(x,g.eye.cy,er,o,u,i,P)).join('');};
  const blink=()=>{blinkAnimation?.cancel();blinkAnimation=R.blk.animate([{transform:'scaleY(1)'},{transform:'scaleY(.08)',offset:.45},{transform:'scaleY(1)'}],{duration:250});};
  // 眼睛：同类表情参数平滑插值；换类（圆眼→弯眼）用一次快速眨眼盖住切换
  function setFace(f){
    clearTimeout(faceTimer);cancelAnimationFrame(faceFrame);
    const nk=f.k||'',tgt={s:f.s??1,dx:f.dx??0,dy:f.dy??0,lidO:f.lidO??0,lidI:f.lidI??0};
    if(staticPose){kind=nk;Object.assign(cur,tgt);drawEyes();return;}
    if(nk!==kind){blink();faceTimer=setTimeout(()=>{kind=nk;Object.assign(cur,tgt);drawEyes();},105);return;}
    const from={...cur},t0=performance.now();
    (function step(t){const k=Math.min(1,(t-t0)/170),e=1-Math.pow(1-k,3);for(const p in tgt)cur[p]=from[p]+(tgt[p]-from[p])*e;drawEyes();if(k<1)faceFrame=requestAnimationFrame(step);})(t0);
  }
  // 视线：只在目标变化时跑 rAF，追上就停
  let gx=0,gy=0,tx=0,ty=0,gR=0;
  function gstep(){gx+=(tx-gx)*.18;gy+=(ty-gy)*.18;R.gz.setAttribute('transform',`translate(${(gx*4.2).toFixed(2)} ${(gy*3).toFixed(2)})`);gR=(Math.abs(tx-gx)+Math.abs(ty-gy)>.01)?requestAnimationFrame(gstep):0;}
  const gaze=(x,y)=>{tx=Math.max(-1,Math.min(1,x));ty=Math.max(-1,Math.min(1,y));if(!gR)gR=requestAnimationFrame(gstep);};
  (function bl(){if(staticPose)return;bT=setTimeout(()=>{if(!alive)return;if(!kind||kind==='star')blink();bl();},2600+Math.random()*3600);})();
  const kf=(k,m=1)=>k.map(([o,y=0,r=0,sx=1,sy=1,op=1,x=0,e])=>({offset:o,transform:`translate(${x*m}px,${y*m}px) rotate(${r*(m>1?1.15:1)}deg) scale(${sx},${sy})`,opacity:op,easing:e==='b'?BOUNCE:EASE}));
  function arms(type,d){
    if(!R.aL)return;const A=(el,vals)=>anims.push(el.animate(vals.map(v=>({transform:`rotate(${v}deg)`})),{duration:d,easing:'ease-in-out'}));
    if(type==='cheer'){A(R.aL,[0,40,22,40,0]);A(R.aR,[0,-40,-22,-40,0]);}
    if(type==='wave')A(R.aR,[0,-42,-8,-42,-8,-42,0]);
    if(type==='flap'){A(R.aL,[0,30,0,30,0]);A(R.aR,[0,-30,0,-30,0]);}
  }
  // 播放一段动作片段：身体、配件(慢半拍)、视线、手臂同时走
  function stopClip(){anims.forEach(a=>a.cancel());anims=[];}
  function play(name){
    const C=CLIP[name];if(!C||!alive)return Promise.resolve();
    stopClip();
    const opt={duration:C.d,iterations:C.it||1,easing:'linear'};
    const og=C.o==='c'?'60px 64px':'60px 104px';R.mv.style.transformOrigin=og;R.pv.style.transformOrigin=og;
    const main=R.mv.animate(kf(C.k),opt);anims.push(main);
    if(R.pv.firstChild)anims.push(R.pv.animate(kf(C.k,lag?1.12:1),{...opt,delay:lag?70:0}));
    if(C.g)anims.push(R.gz.animate(C.g.map(([o,x,y])=>({offset:o,transform:`translate(${x*4.2}px,${y*3}px)`})),{...opt,easing:EASE}));
    if(C.a)arms(C.a,C.d);
    return main.finished.catch(()=>{});
  }
  const setTail=(amp,dur)=>{if(tailA)tailA.cancel();tailA=R.tail.animate([{transform:`skewX(${-amp}deg)`},{transform:`skewX(${amp}deg)`}],{duration:dur,iterations:Infinity,direction:'alternate',easing:'ease-in-out',delay:-Math.random()*dur});};
  const setLift=H=>{R.lift.style.transform=`translateY(${-H}px)`;R.shd.style.transform=`scale(${1-H*.035})`;R.shd.style.opacity=String(1-H*.05);};
  function setState(id){
    const S=STATES[id];stId=id;setFace(S.f);setLift(staticPose?4:S.H);if(!staticPose)setTail(...S.t);
    R.fx.innerHTML=(!small&&!noFx&&S.fx)?FX2(S.fx,g,P,sw,OL):'';
    const pr=S.prop||prop;R.pv.innerHTML=(!small&&pr)?PROPX(pr,g,P,sw,OL):'';
  }
  const destroy=()=>{alive=false;clearTimeout(bT);clearTimeout(faceTimer);cancelAnimationFrame(faceFrame);cancelAnimationFrame(gR);blinkAnimation?.cancel();stopClip();tailA&&tailA.cancel();};
  return {setState,play,stopClip,gaze,setFace,setTail,setLift,destroy,svg:R.mv.ownerSVGElement,get state(){return stId;}};
}
// 自动播放：从当前状态的动作池里随机抽，随机间隔，不连抽同一段
function autoRun(bots,id,onClip){
  let stop=false,last='';const S=STATES[id];bots.forEach(b=>b.setState(id));
  (async()=>{await wait(200+Math.random()*900);while(!stop){let c=pick(S.p);if(new Set(S.p).size>1)while(c===last)c=pick(S.p);last=c;onClip&&onClip(c);
    await Promise.all(bots.map(b=>b.play(c)));if(stop)break;await wait(S.gap[0]+Math.random()*(S.gap[1]-S.gap[0]));}})();
  return ()=>{stop=true;};
}
// ---- V8 追加：老 agent 的配件、hex 转色相、对话阶段专用状态 ----
function PROPX(k,g,P,sw,OL){
  const T=g.T;
  if(k==='crown') return `<g transform="rotate(-12 64 ${T})"><path d="M52,${T+3} L50,${T-10} L57,${T-4} L64,${T-13} L71,${T-4} L78,${T-10} L76,${T+3}Z" fill="#FFC93C" ${OL}/><circle cx="64" cy="${T-13}" r="2.2" fill="#FF6A55"/></g>`;
  if(k==='sprout') return `<path d="M60,${T+1} q-1,-7 1,-11" stroke="#3CB371" stroke-width="2.6" fill="none" stroke-linecap="round"/><path d="M61,${T-10} q-9,-6 -12,1 q7,3 12,-1z" fill="#53C27A" ${OL}/><path d="M61,${T-10} q8,-7 12,-1 q-6,4 -12,1z" fill="#6FD38F" ${OL}/>`;
  return PROP(k,g,P,sw,OL);
}
function hex2hs(hex){
  const [r,g,b]=[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)/255),mx=Math.max(r,g,b),mn=Math.min(r,g,b),l=(mx+mn)/2,d=mx-mn;
  let h=0;const s=d?d/(1-Math.abs(2*l-1)):0;
  if(d){h=mx===r?((g-b)/d)%6:mx===g?(b-r)/d+2:(r-g)/d+4;h*=60;if(h<0)h+=360;}
  return [h,Math.min(1,s*.85)];
}
Object.assign(CLIP,{talk:{n:'说话',d:420,it:3,k:[[0],[.5,-2,0,.98,1.03],[1]]}});
Object.assign(STATES,{
  listen:{n:'在听你说',f:{s:1.06,dy:2},p:['lean'],H:4,t:[3,1400],gap:[200,600]},
  talk:{n:'在回复',f:{},p:['talk'],H:4,t:[4,800],gap:[100,300]},
});
export {makeBot,autoRun,STATES,CLIP,hex2hs,hsl2hex,swatch,PRESET,SH};
