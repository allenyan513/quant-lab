"""Inline, dependency-free presentation assets for the offline backtest/paper report."""

CSS = """
:root{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;color:#172b40;background:#f3f6fa}
*{box-sizing:border-box}body{margin:0}main{max-width:1160px;margin:auto;padding:36px 24px 64px}
h1{font-size:30px;letter-spacing:-.035em;margin:9px 0 12px;overflow-wrap:anywhere}h2{font-size:20px;margin:0 0 9px}
p{line-height:1.6}.eyebrow{text-transform:uppercase;letter-spacing:.13em;font-size:11px;font-weight:700;color:#55718d}
.meta,.note{color:#5b7188;font-size:12px;overflow-wrap:anywhere}.failed h1{color:#b42318}
.error{background:#fff0ed;border:1px solid #f3b3a6;border-radius:8px;padding:12px;overflow-wrap:anywhere}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:15px 0 24px}
.tiles div,.card{background:white;border:1px solid #dce4ec;border-radius:12px}.tiles div{padding:18px}
.tiles b{display:block;font-size:28px;letter-spacing:-.035em}.tiles span{display:block;color:#4f6882;font-size:12px;margin-top:7px}
.tiles small{display:block;color:#63798d;font-size:11px;line-height:1.5;margin-top:7px}
.card{padding:24px;margin:18px 0}.card>p{font-size:13px;color:#536c83;margin:4px 0 15px}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;margin:18px 0}
button{font:inherit;font-size:12px;font-weight:650;border:1px solid #cbd8e6;border-radius:7px;background:white;color:#294f77;padding:10px 15px;cursor:pointer}
button[aria-pressed=true]{background:#204f87;color:white;border-color:#204f87}button:focus-visible{outline:3px solid #7da9df;outline-offset:3px}
.controls{display:flex;gap:6px;flex-wrap:wrap}[hidden]{display:none!important}
.legend{display:flex;gap:22px;flex-wrap:wrap;font-size:12px;margin:14px 0 8px;color:#435e79}
.legend span:before{content:"";display:inline-block;width:22px;height:3px;vertical-align:middle;background:var(--c);margin-right:8px}
.chart svg{display:block;width:100%;height:auto}.chart text{font-size:11px;fill:#5f768c}.chart .grid{stroke:#e2e9f1;stroke-width:1}
.chart .zero{stroke:#91a6bb;stroke-dasharray:4 4}.readout{background:#f4f7fb;color:#435e78;min-height:34px;padding:8px 11px;font-size:12px;line-height:1.5;border-radius:6px;font-variant-numeric:tabular-nums}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:11px 12px;text-align:right;border-bottom:1px solid #e4ebf3;white-space:nowrap}th:first-child,td:first-child{text-align:left}
th{background:#f4f7fb;color:#536c85;font-size:11px}td:first-child{white-space:normal;overflow-wrap:anywhere}
summary{cursor:pointer;font-size:14px;font-weight:650;padding:5px 0}.glossary{display:grid;grid-template-columns:1fr 1fr;gap:6px 30px}.glossary p{font-size:13px;line-height:1.6}
footer{color:#62788e;font-size:12px;line-height:1.7;margin-top:26px}noscript{color:#526b82;font-size:12px}
@media(max-width:650px){main{padding:24px 12px}h1{font-size:25px}.card{padding:16px}.tiles b{font-size:24px}.glossary{grid-template-columns:1fr}.legend{gap:12px}}
@media print{body{background:white}main{padding:0}.toolbar,.hint,.readout{display:none}.card,.tiles div{break-inside:avoid}.card{padding:16px}.chart svg{max-height:240px}details>*{display:block}.glossary{font-size:11px}}
"""

JS = r"""
(()=>{
'use strict';
const payload=document.getElementById('report-data');if(!payload)return;
const data=JSON.parse(payload.textContent),ns='http://www.w3.org/2000/svg';let latest=false;
const money=v=>'$'+Math.round(v).toLocaleString('en-US'),pct=v=>(v*100).toFixed(1)+'%';
function svgEl(tag,attrs={},text){const n=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;return n}
function selected(chart){
 if(!latest)return chart.series;
 const out={};for(const[name,points]of Object.entries(chart.series)){
  const inside=points.filter(p=>p[0].slice(0,4)===data.year),prior=points.filter(p=>p[0].slice(0,4)<data.year);
  if(!inside.length)continue;
  const base=prior.length?prior[prior.length-1]:null;
  const picked=base?[base,...inside]:inside;
  // Growth is rebased from the preceding close. Drawdown retains its full-run peak reference.
  out[name]=chart.kind==='growth'?picked.map(p=>[p[0],p[1]/(base&&base[1]>0?base[1]:1)]):picked;
 }return out;
}
function render(chart){
 const series=selected(chart),holder=document.getElementById(chart.id);if(!holder)return;
 const entries=Object.entries(series).filter(([,p])=>p.length),dates=[...new Set(entries.flatMap(([,p])=>p.map(x=>x[0])))].sort();
 if(!dates.length)return;
 const W=1040,H=310,L=82,R=28,T=24,B=45;
 const values=entries.flatMap(([,p])=>p.map(x=>x[1]*(chart.kind==='growth'?10000:1)));
 let lo=Math.min(...values),hi=Math.max(...values);const pad=Math.max((hi-lo)*.08,chart.kind==='growth'?50:.01);
 lo-=pad;hi+=pad;if(chart.kind==='exposure'){lo=Math.min(0,...values);hi=Math.max(1,...values)+.02}if(chart.kind==='drawdown'){hi=Math.max(0,hi);lo=Math.min(-.05,lo)}
 const x=i=>L+(W-L-R)*i/Math.max(1,dates.length-1),y=v=>H-B-(H-T-B)*(v-lo)/(hi-lo),xi=new Map(dates.map((d,i)=>[d,i]));
 const format=chart.kind==='growth'?money:pct;
 const svg=svgEl('svg',{viewBox:`0 0 ${W} ${H}`,role:'img','aria-label':chart.title});svg.append(svgEl('title',{},chart.title));
 for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;svg.append(svgEl('line',{x1:L,x2:W-R,y1:y(v),y2:y(v),class:'grid'}));svg.append(svgEl('text',{x:L-12,y:y(v)+4,'text-anchor':'end'},format(v)))}
 if(lo<0&&hi>=0)svg.append(svgEl('line',{x1:L,x2:W-R,y1:y(0),y2:y(0),class:'zero'}));
 for(let i=0;i<=4;i++){const j=Math.round((dates.length-1)*i/4);svg.append(svgEl('text',{x:x(j),y:H-15,'text-anchor':i===0?'start':i===4?'end':'middle'},dates[j]))}
 entries.forEach(([name,points],i)=>{const line=points.map(p=>`${x(xi.get(p[0])).toFixed(2)},${y(p[1]*(chart.kind==='growth'?10000:1)).toFixed(2)}`).join(' ');svg.append(svgEl('polyline',{points:line,fill:'none',stroke:data.colors[i%data.colors.length],'stroke-width':2.3,'stroke-linejoin':'round','stroke-dasharray':i?'7 4':'none'}))});
 const cursor=svgEl('line',{x1:L,x2:L,y1:T,y2:H-B,stroke:'#718ba4','stroke-dasharray':'3 3'});svg.append(cursor);
 const lookups=entries.map(([name,p])=>[name,new Map(p)]),readout=document.getElementById(chart.id+'-readout');
 function show(j){cursor.setAttribute('x1',x(j));cursor.setAttribute('x2',x(j));readout.textContent=dates[j]+' · '+lookups.map(([n,m])=>n+': '+(m.has(dates[j])?format(m.get(dates[j])*(chart.kind==='growth'?10000:1)):'no value')).join(' | ')}
 let j=dates.length-1;const overlay=svgEl('rect',{x:L,y:T,width:W-L-R,height:H-T-B,fill:'transparent',tabindex:0,role:'slider','aria-label':chart.title+'; arrow keys inspect dates','aria-valuemin':0,'aria-valuemax':dates.length-1,'aria-valuenow':j});
 function inspect(){overlay.setAttribute('aria-valuenow',j);overlay.setAttribute('aria-valuetext',dates[j]);show(j)}
 overlay.addEventListener('pointermove',ev=>{const pt=svg.createSVGPoint();pt.x=ev.clientX;pt.y=ev.clientY;const q=pt.matrixTransform(svg.getScreenCTM().inverse());j=Math.max(0,Math.min(dates.length-1,Math.round((q.x-L)/(W-L-R)*(dates.length-1))));inspect()});
 overlay.addEventListener('keydown',ev=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(ev.key))return;ev.preventDefault();j=ev.key==='Home'?0:ev.key==='End'?dates.length-1:Math.max(0,Math.min(dates.length-1,j+(ev.key==='ArrowLeft'?-1:1)));inspect()});
 svg.append(overlay);holder.replaceChildren(svg);inspect();
}
function refresh(){
 data.charts.forEach(render);
 document.querySelectorAll('[data-period]').forEach(b=>b.setAttribute('aria-pressed',String((b.dataset.period==='latest')===latest)));
 const note=document.getElementById('chart-window');if(note)note.textContent=latest?data.year+' chart view · growth rebased from the previous year-end when available. Drawdown still uses the peak since the run began.':'Full-run chart view · saved strategy and benchmark normalization.';
}
document.querySelectorAll('[data-period]').forEach(b=>b.addEventListener('click',()=>{latest=b.dataset.period==='latest';refresh()}));
const print=document.getElementById('print-report');if(print)print.addEventListener('click',()=>window.print());
refresh();document.querySelectorAll('.interactive').forEach(n=>n.hidden=false);
})();
"""
