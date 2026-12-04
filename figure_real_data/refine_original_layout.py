import csv,json,re
import pyarrow.parquet as pq
from collections import Counter
from pathlib import Path
root=Path.cwd();out=root/'figure_real_data'; h=(out/'figure_1_original_layout.html').read_text(encoding='utf-8')
b=root/'outputs/2026-11-20_区间发布修复4of5/tables'
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
rows=read(b/'model_result.csv'); keys=[('q3_recovery_risk_L','LAI_trend'),('q3_recovery_risk_I','LAI_trend_x_deep'),('q3_fr_L','LAI_trend'),('q3_fr_I','LAI_trend_x_deep')]
coeff=[next(r for r in rows if (r['analysis_id'],r['term'])==k) for k in keys]
marg=[r for r in read(b/'model_marginal.csv') if r['analysis_id'] in ('q3_recovery_risk_I','q3_fr_I') and r['LAI_reference']=='plus_1sd']
terrain=json.loads((out/'assets/nasadem_relief_sample.json').read_text(encoding='utf-8'))
events=pq.read_table(root/'data/frozen/downstream/2026-12-03_深层水主分析/M5/event_master.parquet',columns=['P_term','Lag_P']).to_pylist()
lagp=Counter(int(r['Lag_P']) for r in events if r['P_term'] is True and r['Lag_P'] is not None)
assert sum(lagp.values()) == 25033
# Do not use D3 spherical polygon winding: it selected the complement of the study domain.
h=h.replace("lpInset.setAttribute('d', pathGen(toGeoPoly(loessPlateauLonLat)));","lpInset.setAttribute('d', 'M '+loessPlateauLonLat.map(projection).map(p=>p[0].toFixed(2)+','+p[1].toFixed(2)).join(' L ')+' Z');")
h=h.replace("p.setAttribute('fill','#DBD6C8'); p.setAttribute('stroke','#696459');p.setAttribute('stroke-width','0.35');", "p.setAttribute('fill','#E3E2D7'); p.setAttribute('stroke','#4F5D55');p.setAttribute('stroke-width','0.62');")
payload=json.dumps({'coeff':coeff,'marg':marg,'terrain':terrain,'lagp':dict(lagp)},ensure_ascii=False,separators=(',',':'))
script=r'''<script>
(function refineFigure(){
const D=__DATA__, NS='http://www.w3.org/2000/svg';
const make=(tag,a,p,text)=>{let n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(a))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;p.appendChild(n);return n};
// Geographic relief samples are NASADEM observations. Heights are vertically exaggerated.
const top=document.getElementById('lp-top-surface-group');
if(top && typeof d3!=='undefined'){
 let proj=d3.geoAlbers().center([0,37.4]).rotate([-107.6,0]).parallels([25,47]).scale(2650).translate([0,0]);
 let clip=make('clipPath',{id:'realTerrainClip'},document.querySelector('#main-figure-svg defs'));
 let base=top.querySelector('path');if(base){let copy=base.cloneNode(false);copy.removeAttribute('stroke');clip.appendChild(copy)}
 let layer=make('g',{'clip-path':'url(#realTerrainClip)',opacity:'.88'},top);
 const iso=(lon,lat)=>{let p=proj([lon,lat]);return [355+p[0]*1.02-p[1]*.24,132+p[1]*.62+p[0]*.05]};
 D.terrain.forEach(([lon,lat,z])=>{let a=iso(lon-.05,lat-.05),b=iso(lon+.05,lat-.05),c=iso(lon+.05,lat+.05),d=iso(lon-.05,lat+.05);let k=Math.max(0,Math.min(1,(z-400)/2500));let red=Math.round(105+110*k),green=Math.round(143+48*k),blue=Math.round(93+38*k);let uplift=(z-400)*.0025;
 make('path',{d:`M ${a[0]},${a[1]-uplift} L ${b[0]},${b[1]-uplift} L ${c[0]},${c[1]-uplift} L ${d[0]},${d[1]-uplift} Z`,fill:`rgb(${red},${green},${blue})`,stroke:'none'},layer)});
 let border=base.cloneNode(false);border.setAttribute('fill','none');border.setAttribute('stroke','#263c2a');border.setAttribute('stroke-width','1.5');top.appendChild(border);
}
// Overlapping ridges are discrete empirical frequencies, not fitted kernel densities.
let rid=document.querySelector('[data-panel="Q2a · NADIR-TO-PRECIP LAG"]');
let hiddenIds=['d3-xl','leg-lag-fr','leg-lag-p'];while(rid.firstChild)rid.removeChild(rid.firstChild);
let bins=[0,1,2,3,4,5,6,7,8], rx=i=>34+i*25, ry=v=>128-v*180;
let fr=verified.freq.filter(x=>x.metric==='Lag_FR');
let fvals=bins.map(k=>fr.filter(r=>k===8?Number(r.pentad)>=8:Number(r.pentad)===k).reduce((a,r)=>a+Number(r.proportion),0));
let pvals=bins.map(k=>Object.entries(D.lagp).filter(([n])=>k===8?Number(n)>=8:Number(n)===k).reduce((a,[n,v])=>a+v,0)/25033);
make('path',{d:'M 29 25 V 128 H 245',fill:'none',stroke:'#161D21','stroke-width':'1.1'},rid);
[[pvals,'url(#kdeGreenGrad)','#23542C'],[fvals,'url(#kdeBlueGrad)','#1C4B63']].forEach(([values,fill,color])=>{
 let d='M '+rx(0)+',128 '+values.map((v,i)=>'L '+rx(i)+','+ry(v).toFixed(2)).join(' ')+' L '+rx(8)+',128 Z';
 make('path',{d,fill,'fill-opacity':'.65',stroke:color,'stroke-width':'1.4'},rid);
 values.forEach((v,i)=>make('circle',{cx:rx(i),cy:ry(v),r:'1.6',fill:color},rid));
});
[0,2,4,6,8].forEach(i=>make('text',{x:rx(i),y:141,'text-anchor':'middle','font-size':'8.8',fill:'#48535A'},rid,i===8?'≥8':String(i)));
make('text',{x:34,y:15,'font-size':'10','font-weight':'800',fill:'#161D21'},rid,'Observed lag frequency (separate cohorts)');
make('text',{x:34,y:155,'font-size':'8.7',fill:'#48535A'},rid,'Lag (pentads); points connected for display');
make('text',{x:32,y:25,'font-size':'8.6',fill:'#48535A'},rid,'Share; 0–50%');
make('text',{x:125,y:35,'font-size':'8.3',fill:'#1C4B63'},rid,'Lag_FR · n=15,842');
make('text',{x:125,y:46,'font-size':'8.3',fill:'#23542C'},rid,'Lag_P · n=25,033');
hiddenIds.forEach(id=>make('text',{id,display:'none'},rid));
rid.setAttribute('data-body','Empirical event frequencies, not kernel density estimates. Lag_FR n=15,842 and Lag_P n=25,033 use distinct cohorts; all lags ≥8 are combined.');
// Keep all original nodes and IDs for the language and export controls; hide old B artwork.
let panel=document.getElementById('panel-b');Array.from(panel.children).forEach(n=>{if(n.id!=='panel-b-title')n.style.display='none'});
let title=document.getElementById('panel-b-title');const setTitle=()=>{title.textContent=isBilingual?'B. 历史 Q3：事件前 LAI 与深层水交互（4/5）':'B. Historical Q3: Pre-event LAI × Deep Water (4/5)'};setTitle();document.getElementById('btn-lang').addEventListener('click',()=>setTimeout(setTitle,0));
// A compact switch preserves the original sample-flow panel alongside historical Q3.
let oldNodes=Array.from(panel.children).filter(n=>n!==title);
let flowDefs=document.querySelector('#main-figure-svg defs');
let grad=make('linearGradient',{id:'cohortConnectorGradient',x1:'0%',x2:'100%',y1:'0%',y2:'0%'},flowDefs);
make('stop',{offset:'0%','stop-color':'#B45F43'},grad);make('stop',{offset:'100%','stop-color':'#3F8264'},grad);
document.querySelectorAll('#alluvial-flows > path:not(.sankey-link)').forEach(p=>{p.setAttribute('stroke','url(#cohortConnectorGradient)');p.setAttribute('stroke-width','4')});
let switcher=make('g',{transform:'translate(655,7)',class:'interactive-node',role:'button',tabindex:'0'},panel);
make('rect',{x:0,y:0,width:174,height:22,rx:5,fill:'#E6E7D7',stroke:'#92A292'},switcher);
let switchLabel=make('text',{x:87,y:15,'text-anchor':'middle','font-size':'9.5','font-weight':'700',fill:'#234833'},switcher,'切换：样本流 / 历史 Q3');
let showFlow=false;
const setView=()=>{showFlow=!showFlow;oldNodes.forEach(n=>n.style.display=showFlow?'':'none');document.getElementById('historical-q3-data').style.display=showFlow?'none':'';title.textContent=showFlow?'B. Sample Flow · Overlapping Cohorts':'B. Historical Q3: Pre-event LAI × Deep Water (4/5)';switchLabel.textContent=showFlow?'切换：历史 Q3':'切换：样本流';};
switcher.addEventListener('click',setView);switcher.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setView()}});
panel.appendChild(switcher);
let g=make('g',{transform:'translate(0,44)',id:'historical-q3-data'},panel);
make('text',{x:0,y:8,'font-size':'10.2','font-weight':'600',fill:'#48535A'},g,'Historical rectangle, 2008–2023 · 18,195 complete-exposure candidates · post-hoc 4/5');
make('text',{x:0,y:31,'font-size':'11.8','font-weight':'800',fill:'#161D21'},g,'Link-scale coefficients β [95% CI]');
make('text',{x:481,y:31,'font-size':'11.8','font-weight':'800',fill:'#161D21'},g,'Marginal probability differences (percentage points)');
let cols=['LAI trend','LAI × deep water'], rowNames=['Recovery risk','Extreme-PPT Fᵣ'];
cols.forEach((t,i)=>make('text',{x:155+i*165,y:54,'font-size':'10','font-weight':'700','text-anchor':'middle',fill:'#48535A'},g,t));
rowNames.forEach((t,j)=>make('text',{x:65,y:101+j*69,'font-size':'10.5','font-weight':'700','text-anchor':'end',fill:'#161D21'},g,t));
D.coeff.forEach((r,i)=>{let col=i%2,row=Math.floor(i/2),x=76+col*165,y=64+row*69,v=Number(r.estimate),lo=Number(r.ci_low),hi=Number(r.ci_high),opacity=.25+Math.min(.45,Math.abs(v)*2);
 let cell=make('g',{class:'interactive-node','data-panel':'HISTORICAL Q3','data-title':`${rowNames[row]} — ${cols[col]}`,'data-body':`β ${v.toFixed(3)}; 95% CI ${lo.toFixed(3)} to ${hi.toFixed(3)}; Holm p ${Number(r.p_holm).toFixed(3)}. Historical 4/5; CI includes zero.`},g);
 make('rect',{x,y,width:156,height:57,rx:4,fill:'#B75F48','fill-opacity':opacity,stroke:'#925847','stroke-dasharray':'4,3','stroke-width':'1'},cell);
 make('text',{x:x+78,y:y+23,'font-size':'15','font-weight':'800','text-anchor':'middle',fill:'#5E2E25'},cell,v.toFixed(3));
 make('text',{x:x+78,y:y+41,'font-size':'10','font-weight':'600','text-anchor':'middle',fill:'#3D4746'},cell,`[${lo.toFixed(3)}, ${hi.toFixed(3)}]`);
 let t=make('title',{},cell);t.textContent=`β ${v.toFixed(3)}; 95% CI ${lo.toFixed(3)} to ${hi.toFixed(3)}`;
});
make('text',{x:76,y:219,'font-size':'9.5',fill:'#48535A'},g,'Recovery n = 16,201 · Fᵣ n = 15,489');
make('text',{x:76,y:235,'font-size':'9.2',fill:'#48535A'},g,'Cloglog vs. logit scales; do not compare β magnitudes.');
make('text',{x:76,y:250,'font-size':'9.2',fill:'#48535A'},g,'Dashed cells: 95% interval crosses zero; Holm p ≥ 0.05.');
let x=[520,650,780],yy=v=>190-v*8.3; // 0 at y190, axis covers -12..3 percentage points.
[-12,-9,-6,-3,0,3].forEach(v=>{let y=yy(v);make('line',{x1:500,y1:y,x2:800,y2:y,stroke:v===0?'#58625c':'#c9c4b7','stroke-width':v===0?1.1:.5,'stroke-dasharray':v===0?'4,3':'2,3'},g);make('text',{x:491,y:y+3,'font-size':'9','text-anchor':'end',fill:'#48535A'},g,String(v))});
x.forEach((v,i)=>make('text',{x:v,y:305,'text-anchor':'middle','font-size':'10','font-weight':'700',fill:'#48535A'},g,['P25','P50','P75'][i]));
[['q3_recovery_risk_I','#3A7C69','12-pentad recovery'],['q3_fr_I','#A75D48','Fᵣ coupling']].forEach(([id,color,name],idx)=>{
 let a=D.marg.filter(r=>r.analysis_id===id).sort((a,b)=>a.deep_reference.localeCompare(b.deep_reference));let val=a.map(r=>100*Number(r.marginal_effect)),lo=a.map(r=>100*Number(r.difference_ci_low)),hi=a.map(r=>100*Number(r.difference_ci_high));
 let band=x.map((v,i)=>`${v},${yy(hi[i])}`).concat(x.slice().reverse().map((v,j)=>`${v},${yy(lo[2-j])}`)).join(' ');
 make('polygon',{points:band,fill:color,'fill-opacity':'.12',stroke:'none'},g);
 make('polyline',{points:x.map((v,i)=>`${v},${yy(val[i])}`).join(' '),fill:'none',stroke:color,'stroke-width':'1.8','stroke-dasharray':'4,3'},g);
 x.forEach((v,i)=>{make('line',{x1:v,y1:yy(lo[i]),x2:v,y2:yy(hi[i]),stroke:color,'stroke-opacity':'.6','stroke-width':'1'},g);let p=make('circle',{cx:v,cy:yy(val[i]),r:3.3,fill:color,stroke:'#fff','stroke-width':'1'},g);make('title',{},p,`${name} ${a[i].deep_reference}: ${val[i].toFixed(2)} pp [${lo[i].toFixed(2)}, ${hi[i].toFixed(2)}]`)});
 make('line',{x1:520+idx*140,y1:323,x2:538+idx*140,y2:323,stroke:color,'stroke-width':'2','stroke-dasharray':'4,3'},g);make('text',{x:542+idx*140,y:326,'font-size':'9',fill:'#3D4746'},g,name);
});
make('text',{x:650,y:343,'text-anchor':'middle','font-size':'9.2',fill:'#48535A'},g,'LAI mean → +1 SD; P25/P50/P75 are model-specific.');
make('text',{x:650,y:358,'text-anchor':'middle','font-size':'9.2',fill:'#48535A'},g,'Bands connect only the three reported reference levels.');
// A correct legend and tooltip explain what the new top surface actually encodes.
let legend=document.getElementById('pa-leg-riv');legend.textContent='NASADEM elevation shading; vertical relief exaggerated';
let loc=document.getElementById('china-locator-inset');loc.setAttribute('data-body','DataV province geometry and frozen research-area intersection. Coordinate reference and publication review not verified.');
let at=document.getElementById('pa-dots-label');at.textContent='NASADEM elevation relief';at.setAttribute('font-size','12');
let eventCount=document.getElementById('pa-events-count');eventCount.setAttribute('font-size','12.5');
['mech-1-title','mech-1-sub','mech-2-title','mech-2-sub','mech-3-title','mech-3-sub'].forEach(id=>{let t=document.getElementById(id);t.setAttribute('font-size','11.3');t.setAttribute('paint-order','stroke');t.setAttribute('stroke','#F6F3EA');t.setAttribute('stroke-width','2.4');t.setAttribute('stroke-linejoin','round')});
let model=document.getElementById('lp-top-surface-group');model.setAttribute('data-panel','PANEL A · NASADEM');model.setAttribute('data-title','NASADEM elevation on frozen study-area geometry');model.setAttribute('data-body','Sampled nearest-neighbour elevation at 0.1° spacing. Surface height is vertically exaggerated; the two subsurface layers are a schematic ERA5-Land model-depth cutout.');
})();
</script>'''.replace('__DATA__',payload)
h=h.replace('</body>',script+'\n</body>')
(out/'figure_1_original_layout_refined.html').write_text(h,encoding='utf-8')
print('output size',len(h),'coeff',len(coeff),'marginal',len(marg),'terrain',len(terrain))
