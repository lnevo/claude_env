/* Shared by the Projects page and the project pages: a project's timeline, its lanes table and small helpers.
   A project has the shape tools/status/work.py writes. */
(function () {
'use strict';
const {esc,short,hm,ms,when}=Portal;
/** A PR link; only a positive integer renders (event fields are data from anywhere), and it is escaped anyway. */
const prLink=n=>{const k=Number(n); if(!Number.isInteger(k)||k<=0) return ''; const R=Portal.REPO;
  return R?`<a href="${esc(R)}/pull/${esc(k)}"${Portal.out(R)}>#${esc(k)}</a>`:`#${esc(k)}`;};
const STATUS={running:'run',review:'run',ci:'run',remote:'run',merged:'good',done:'good',blocked:'warn',failed:'bad',queued:''};
const pill=s=>`<span class="pill ${STATUS[s]??''}">${esc(s)}</span>`;
const dur=m=>m<60?`${Math.round(m)} min`:m<48*60?`${(m/60).toFixed(1)} h`:`${Math.round(m/1440)} days`;
const exitCls=e=>e==null?'':(+e===0?'good':'bad');


// The chronology: one dot per lane on one time axis. A filled dot
// is done or merged, at the time it finished; a hollow dot is planned, at its ETA; the dashed line marks now.
// Labels stack on five levels above the axis, each on a leader line; one that finds no room keeps only its dot.
// A project can run for a day or more with idle hours between waves: any gap of more than GAP with no dot (and not
// spanning now) is cut out of the axis and drawn as a break that names its length, so a long run never squeezes
// its lanes into a few pixels.
const DONE=['done','merged'], GAP=90*60e3, BREAK=34;
/** An ETA as a time, for data without `eta_at` (a work.json older than the page), by
    work.py's eta_at rule: "HH:MM" is its first time no earlier than an hour before `from`, when the ETA was given
    (23:50 given at 00:05 is the day before, 15 minutes late); "Thu 14:00" the first such weekday and time by the same
    rule; "YYYY-MM-DD HH:MM" that time. This keeps the page right when the data lags. */
const DAYS=['sunday','monday','tuesday','wednesday','thursday','friday','saturday'];
function etaAt(eta, from){
  const s=String(eta||'').trim(), d=/^(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):?(\d{2})$/.exec(s);
  if(d) return new Date(+d[1],+d[2]-1,+d[3],+d[4],+d[5]).getTime();
  const m=/^(?:([A-Za-z]+)\s+)?(\d{1,2}):?(\d{2})$/.exec(s); if(!m||+m[2]>23||+m[3]>59||from==null||isNaN(from)) return null;
  const start=from-3600e3, t=new Date(start); t.setHours(+m[2],+m[3],0,0);
  if(m[1]){const w=m[1].toLowerCase(), day=DAYS.findIndex(n=>w===n||w===n.slice(0,3)); if(day<0) return null;
    t.setDate(t.getDate()+(day-t.getDay()+7)%7); if(t.getTime()<start) t.setDate(t.getDate()+7);}
  else if(t.getTime()<start) t.setDate(t.getDate()+1);
  return t.getTime();
}
/** When lane `l`'s ETA was given: its last note with an ETA, else its last change, else the run's start. */
function etaGiven(p, l, start){
  const n=p.timeline.filter(e=>e.kind==='note'&&e.lane===l.id&&e.eta).pop();
  return n?ms(n.at):(l.updated?ms(l.updated):start);
}
/** A dot's label: the lane's short name, else its id, at most 14 characters. */
const label=l=>{const s=String(l.short||l.id||l.name||'');return s.length>14?s.slice(0,13)+'…':s};
/** The axis for times `ts` (sorted) from x0 to x1 px: runs of time joined where no gap exceeds GAP, the rest cut out.
    Each run is padded 10 min before and 15 after; a break's a..b is the real gap, from the last time before it to the
    first after it. Breaks are BREAK px wide, narrower when there are many, so they take at most 30% of the axis.
    Returns {X, segs:[[a,b]...], breaks:[{a,b,x}], k, brk}; X maps a time inside a run to its pixel. */
function axis(ts, x0, x1){
  const raw=[];
  ts.forEach(t=>{const s=raw[raw.length-1]; if(s&&t-s[1]<=GAP) s[1]=Math.max(s[1],t); else raw.push([t,t]);});
  const segs=raw.map(([a,b])=>[a-10*60e3,b+15*60e3]);   // runs over GAP apart: padded, they never overlap
  const brk=Math.min(BREAK,(x1-x0)*0.3/Math.max(1,segs.length-1));
  const live=segs.reduce((n,[a,b])=>n+b-a,0), k=(x1-x0-brk*(segs.length-1))/live, starts=[];
  let x=x0; segs.forEach(([a,b])=>{starts.push(x); x+=(b-a)*k+brk;});
  const X=t=>{let i=segs.findIndex(([,b])=>t<=b); if(i<0) i=segs.length-1;
    return starts[i]+(Math.max(segs[i][0],Math.min(t,segs[i][1]))-segs[i][0])*k;};
  const breaks=raw.slice(1).map(([a],i)=>({a:raw[i][1],b:a,x:starts[i+1]-brk/2}));
  return {X,segs,breaks,k,brk};
}
function chronology(p, nowMs, want='all'){
  const live=p.status==='running', start=ms(p.timeline[0]?.at||p.started||new Date(nowMs).toISOString());
  const pts=p.lanes.map(l=>{
    const done=DONE.includes(l.status);
    const t=done?(l.updated?ms(l.updated):null):((l.eta_at?ms(l.eta_at):etaAt(l.eta, etaGiven(p,l,start)))??(l.updated?ms(l.updated):null));
    return t==null?null:{l,t,done,eta:!done&&!!l.eta};
  }).filter(Boolean).filter(q=>want==='all'||(want==='done'?q.done:!q.done)).sort((a,b)=>a.t-b.t);
  if(!pts.length) return `<p class="note">${p.lanes.length?'Nothing to show for this filter.':'No lanes yet.'}</p>`;
  const W=1000, levels=5, lh=17, top=8, axisY=top+(levels+1)*lh+10, H=axisY+28, cw=6.6;
  const ref=live?nowMs:null, ts=pts.map(q=>q.t).concat(ref==null?[]:[ref]).sort((a,b)=>a-b);
  const {X,segs,breaks,k,brk}=axis(ts,28,W-28), lo=segs[0][0], hi=segs[segs.length-1][1];
  const fmt=t=>{const d=new Date(t);return String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0')};
  const day=t=>esc(short(new Date(t-new Date(t).getTimezoneOffset()*60e3).toISOString().slice(0,10)));
  let g='';
  // Ticks at least 70 px apart, in each run; a run that starts on a later day than the one before names its day.
  const step=[15,30,60,120,180,360,720].map(m=>m*60e3).find(s=>s*k>=70)||864e5;
  segs.forEach(([a,b],i)=>{
    const newDay=i>0&&new Date(a).toDateString()!==new Date(segs[i-1][1]).toDateString();
    let first=true;
    for(let t=Math.ceil(a/step)*step;t<=b;t+=step){const d=new Date(t), mid=d.getHours()===0&&d.getMinutes()===0;
      if(breaks.some(r=>Math.abs(X(t)-r.x)<34)) continue;
      g+=`<line class="axtick" x1="${X(t)}" x2="${X(t)}" y1="${axisY}" y2="${axisY+5}"/><text class="ax" x="${X(t)}" y="${axisY+18}" text-anchor="middle">${mid||(first&&newDay)?day(t):fmt(t)}</text>`;
      first=false;}
    const t0=a+10*60e3;   // a short run with no tick names the time of its first dot, where a break label leaves room
    if(first&&!breaks.some(r=>Math.abs(X(t0)-r.x)<34)){const t=t0;
      g+=`<text class="ax" x="${X(t)}" y="${axisY+18}" text-anchor="middle">${newDay?day(t):fmt(t)}</text>`;}
    for(let d=new Date(a);d.getTime()<=b;d.setDate(d.getDate()+1)){d.setHours(0,0,0,0);const t=d.getTime();if(t<=a||t>b)continue;
      g+=`<line class="midnight" x1="${X(t)}" x2="${X(t)}" y1="${top}" y2="${axisY+4}"><title>midnight</title></line>`;}
    g+=`<line class="axline" x1="${X(a)}" x2="${X(b)}" y1="${axisY}" y2="${axisY}"/>`;
  });
  breaks.forEach(r=>{const h=(r.b-r.a)/3600e3, len=h<48?`${h<10?h.toFixed(1):Math.round(h)} h`:`${Math.round(h/24)} d`;
    g+=`<g class="brk"><title>${fmt(r.a)}–${fmt(r.b)}: ${len} with nothing on the timeline, cut out</title>
      <line x1="${r.x-brk/5}" x2="${r.x-brk/11}" y1="${axisY+5}" y2="${axisY-5}"/><line x1="${r.x+brk/11}" x2="${r.x+brk/5}" y1="${axisY+5}" y2="${axisY-5}"/>
      ${brk>=20?`<text class="ax" x="${r.x}" y="${axisY+18}" text-anchor="middle">${len}</text>`:''}</g>`;});
  const used=Array.from({length:levels+1},()=>[]), free=(lv,a,b)=>used[lv].every(([u,v])=>b<u||a>v);
  if(ref!=null){
    segs.forEach(([a,b])=>{if(a<ref) g+=`<rect class="past" x="${X(a)}" y="${axisY-3}" width="${Math.max(0,X(Math.min(b,ref))-X(a))}" height="3"/>`;});
    g+=`<line class="now" x1="${X(ref)}" x2="${X(ref)}" y1="${top}" y2="${axisY+4}"/>`;
    const txt='now '+fmt(ref), nw=txt.length*cw, nx=Math.min(X(ref)+4, W-nw-2);
    g+=`<text class="nowlbl" x="${nx}" y="${top+10}">${txt}</text>`; used[0].push([nx-2,nx+nw+2]);
  }
  pts.forEach(q=>{
    const px=X(q.t), name=label(q.l), w=name.length*cw;
    let lx=Math.min(px+4, W-w-2), lv=1;
    while(lv<levels&&!free(lv,lx-3,lx+w+3)) lv++;
    const fits=free(lv,lx-3,lx+w+3); if(fits) used[lv].push([lx-3,lx+w+3]);
    const y=top+10+lv*lh, bad=['blocked','failed'].includes(q.l.status);
    g+=`<g class="hit"><title>${esc(q.l.name||q.l.id)} · ${esc(q.l.status)}${q.l.prs.length?' · '+q.l.prs.map(n=>'#'+n).join(', '):''} · ${q.done?'done':q.eta?'ETA':'changed'} ${fmt(q.t)}${q.l.blocker?' · '+esc(q.l.blocker):''}</title>
      ${fits?`<line class="lead" x1="${px}" x2="${px}" y1="${y+3}" y2="${axisY}"/><text class="clbl" x="${lx}" y="${y}">${esc(name)}</text>`:''}
      <circle class="cdot${q.done?' done':''}${bad?' bad':''}" cx="${px}" cy="${axisY}" r="5"/></g>`;
  });
  const nd=pts.filter(q=>q.done).length;
  return `<svg class="chron" viewBox="0 0 ${W} ${H}" role="img" aria-label="Chronology from ${fmt(lo)} to ${fmt(hi)}${breaks.length?`, ${breaks.length} idle gaps cut out`:''}: ${nd} lanes done, ${pts.length-nd} planned">${g}</svg>`;
}
/** Chips (All, Done, Planned) and the chronology in `el`; the choice is kept per page while it reloads. */
let CHRON_WANT='all';
function chronologyBlock(el, p, nowMs){
  el.innerHTML=`<div class="chips" role="group" aria-label="Show on the chronology">${[['all','All'],['done','Done'],['planned','Planned']].map(([k,t])=>`<button type="button" class="chip" data-w="${k}" aria-pressed="${k===CHRON_WANT}">${t}</button>`).join('')}</div>
    <div class="tl">${chronology(p,nowMs,CHRON_WANT)}</div><p class="note">● done · ○ ETA · ┆ now · ⫽ idle hours cut out</p>`;
  el.querySelectorAll('.chip').forEach(b=>b.onclick=()=>{CHRON_WANT=b.dataset.w;chronologyBlock(el,p,nowMs)});
}

/** A project's lanes as a table: lane (with its name), state, what it is doing (with any blocker), PRs, ETA, last change. */
function lanesTable(p){
  if(!p.lanes.length) return '';
  return `<div class="tablewrap"><table><thead><tr><th>Lane</th><th>State</th><th>What</th><th>PRs</th><th>ETA</th><th>Updated</th></tr></thead><tbody>${
    p.lanes.map(l=>`<tr><td class="mono">${esc(l.id)}${l.name?`<br><span class="mute">${esc(l.name)}</span>`:''}</td><td>${pill(l.status)}</td><td>${esc(l.text)}${l.blocker?`<br><span class="mute">${esc(l.blocker)}</span>`:''}</td><td class="mono">${l.prs.map(prLink).join(' ')}</td><td class="mono">${esc(l.eta)}</td><td class="mono">${esc(hm(l.updated))}</td></tr>`).join('')}</tbody></table></div>`;
}

/** One project's numbers, built once for every place that shows them: start and end times, duration (min),
    lanes and lanes done, merges. `built` is the data's build time (a running project ends now). */
function runSummary(p, built){
  const a=p.timeline[0]?.at||p.started||built, z=p.status==='running'?built:(p.ended||p.timeline[p.timeline.length-1]?.at||a);
  return {a, z, min:(ms(z)-ms(a))/60000, lanes:p.lanes.length, done:p.lanes.filter(l=>DONE.includes(l.status)).length,
    merges:p.timeline.filter(e=>e.kind==='merge').length};
}

/** The link to a project's own page. */
const projectLink=p=>`project.html?id=${encodeURIComponent(p.id)}`;
window.Work={axis,etaAt,prLink,STATUS,pill,dur,exitCls,projectLink,chronology,chronologyBlock,runSummary,lanesTable};
})();
