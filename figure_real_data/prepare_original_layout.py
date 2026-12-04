import csv,json,re,sqlite3
from pathlib import Path
from shapely import from_wkb
root=Path.cwd();out=root/'figure_real_data';base=root/'outputs/2026-12-03_深层水主分析'
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
h=Path('C:/Users/Junkeywork/Desktop/figure_1_loess_plateau_cascade.html').read_text(encoding='utf-8')
with sqlite3.connect(root/'data/frozen/study_area/2026-12-03_深层水主分析/study_area.gpkg') as c:b=c.execute('select geom from study_area').fetchone()[0]
g=from_wkb(bytes(b[8+{0:0,1:32,2:48,3:48,4:64}[(b[3]>>1)&7]:]));polys=sorted(g.geoms,key=lambda x:x.area,reverse=True)
ring=list(polys[0].simplify(.015,preserve_topology=True).exterior.coords)
# Original renderer assumes a clockwise perimeter for its visible side walls.
from shapely.geometry.polygon import orient
ring=list(orient(polys[0].simplify(.015,preserve_topology=True),sign=-1).exterior.coords)
coords=[[round(x,5),round(y,5)] for x,y in ring]
geo=json.loads((out/'assets/china_datav_100000_full.geojson').read_text(encoding='utf-8'))
from shapely.geometry import shape, mapping
for f in geo['features']:
 if f.get('geometry'): f['geometry']=mapping(shape(f['geometry']).simplify(.045,preserve_topology=True))
inline='const actualChina = '+json.dumps(geo,ensure_ascii=False,separators=(',',':'))+';\n'
h=re.sub(r'const loessPlateauLonLat = \[.*?\n      \];','const loessPlateauLonLat = '+json.dumps(coords,separators=(',',':'))+';',h,count=1,flags=re.S)
h=h.replace("      // A.1: D3 geoAlbers Equal-Area China Locator Map",'      '+inline+'\n      // A.1: D3 geoAlbers Equal-Area China Locator Map')
a=h.index('        // Draw China Mainland, Taiwan, Hainan');b=h.index('        // Draw Loess Plateau Intersection inside Locator',a)
h=h[:a]+'''        // DataV provincial polygons, projected as explicit rings.
        actualChina.features.forEach(feature => {
          const geom = feature.geometry; if (!geom) return;
          const polys = geom.type === 'Polygon' ? [geom.coordinates] : geom.type === 'MultiPolygon' ? geom.coordinates : [];
          polys.forEach(poly => { if (!poly.length) return;
            const ring = poly[0].map(projection).filter(Boolean);
            const p = document.createElementNS(svgNS,'path');
            p.setAttribute('d','M '+ring.map(pt=>pt.map(v=>v.toFixed(2)).join(',')).join(' L ')+' Z');
            p.setAttribute('fill','#DBD6C8'); p.setAttribute('stroke','#696459');p.setAttribute('stroke-width','0.35'); container.appendChild(p);
          });
        });

'''+h[b:]
# Avoid invented deficit texture and artificial outlines tied to the previous 33-point polygon.
h=h.replace("topPoly.setAttribute('fill', 'url(#lpSurfaceGrad)');","topPoly.setAttribute('fill', '#B7C49B');")
h=h.replace('topSurfaceGroup.appendChild(smoothOverlay);','// No fabricated spatial deficit field.')
h=h.replace('const frontSlice = midInterfacePts.slice(15, 33);','const frontSlice = midInterfacePts;').replace('const bottomSlice = bottomDeepPts.slice(15, 33);','const bottomSlice = bottomDeepPts;').replace('const cornerIndices = [15, 32];','const cornerIndices = [];')
h=h.replace('64.08×10⁴ km²','60.73×10⁴ km²').replace('64.08 万 km²','60.73 万 km²')
risk=read(base/'tables/q1_recovery_risk.csv');q=read(base/'tables/q3_vertical_estimates.csv');freq=read(base/'figure_02/figure_02a_source.csv');models=read(base/'tables/model_result.csv')
payload={'risk':risk,'release':[x for x in q if x['estimand']=='deep_release_probability'],'freq':freq,'models':[x for x in models if x['analysis_id'] in ['q2_RR','q2_delta_SMP'] and x['term']=='fr_pre_sync']}
js=r'''<script>
const verified = __DATA__;
(function correctDataAndGeometry(){
const NS='http://www.w3.org/2000/svg';
const node=(tag,attrs,parent)=>{let e=document.createElementNS(NS,tag);for(let [k,v] of Object.entries(attrs))e.setAttribute(k,v);parent.appendChild(e);return e};
const by=id=>document.getElementById(id);
const txt=(id,en,zh)=>{let el=by(id);if(el)el.textContent=isBilingual&&zh?zh:en};
const step=(rows,x0,dx,y0,scale,key)=>{let d=`M ${x0},${y0}`;rows.forEach((r,i)=>{let x=x0+(i+1)*dx,y=y0-Number(r[key])*scale;d+=` H ${x.toFixed(2)} V ${y.toFixed(2)}`});return d};
// Plot true pointwise estimates and confidence limits at their actual time coordinates.
let c=document.querySelector('[data-panel="Q3 · METRIC 2"]');let cp=c.querySelectorAll(':scope > path');
let upper=step(verified.release,38,130/12,178,440,'ci_high');let lower=verified.release.map((r,i)=>[38+(i+1)*130/12,178-Number(r.ci_low)*440]).reverse();
cp[0].setAttribute('d',upper+lower.map(p=>` L ${p[0].toFixed(2)},${p[1].toFixed(2)}`).join('')+' L 38,178 Z');
cp[1].setAttribute('d',step(verified.release,38,130/12,178,440,'estimate'));
let d=document.querySelector('[data-panel="Q1b · CUMULATIVE RECOVERY"]'),dp=d.querySelectorAll(':scope > path');
let curve=step(verified.risk,44,460/12,112,102,'cumulative_recovery');dp[0].setAttribute('d',curve+' L 504,112 Z');dp[1].setAttribute('d',curve);d.querySelector(':scope > circle').setAttribute('cy',(112-Number(verified.risk[11].cumulative_recovery)*102).toFixed(2));
let last=verified.risk[11];d.setAttribute('data-body',`Risk cohort 37,306; 12-pentad recovery ${(100*last.cumulative_recovery).toFixed(2)}% (95% pointwise CI ${(100*last.cumulative_ci_low).toFixed(2)}–${(100*last.cumulative_ci_high).toFixed(2)}%).`);
// Correct the unsupported alluvial subdivisions; all retained connecting lines express membership only.
let flow=by('alluvial-flows');flow.querySelectorAll(':scope > path.sankey-link').forEach(e=>e.style.display='none');
flow.querySelectorAll(':scope > g[transform^="translate(182"], :scope > g[transform^="translate(372"]').forEach(e=>e.style.display='none');
by('s2-cens-lbl').parentNode.style.display='none';by('attr-1').style.display='none';by('attr-2').style.display='none';
[[96,120,268,140],[96,220,456,220],[288,130,636,160],[288,220,636,208],[476,135,636,58],[476,165,636,108]].forEach(([x1,y1,x2,y2])=>node('path',{d:`M ${x1} ${y1} C ${(x1+x2)/2} ${y1} ${(x1+x2)/2} ${y2} ${x2} ${y2}`,fill:'none',stroke:'#84948a','stroke-width':'2','stroke-opacity':'.8','pointer-events':'none'},flow));
let badge=node('text',{x:190,y:350,'font-size':'9',fill:'#48535A'},flow);badge.textContent='Separate cohorts; connectors do not encode counts';
// Replace hand-drawn density shapes with observed discrete frequency bars.
function bars(panel,metric){let g=document.querySelector(`[data-panel="${panel}"]`);let h=by(metric==='Offset_FR'?'d2-hdr':'d3-hdr');let oldIds=metric==='Offset_FR'?['d2-yl','d2-xl']:['d3-xl','leg-lag-fr','leg-lag-p'];
let keep={};oldIds.forEach(id=>{let t=by(id);keep[id]=t?t.textContent:''});
while(g.firstChild)g.removeChild(g.firstChild);
let x0=metric==='Offset_FR'?48:32,w=metric==='Offset_FR'?210:210,y0=128, vals=verified.freq.filter(r=>r.metric===metric);
let bins=metric==='Offset_FR'?[-1,0,1]:[0,1,2,3,4,5,6,7,8];
let values=bins.map(n=>vals.filter(v=>n===8&&metric==='Lag_FR'?Number(v.pentad)>=8:Number(v.pentad)===n).reduce((s,v)=>s+Number(v.proportion),0));
node('path',{d:`M ${x0} 30 V ${y0} H ${x0+w}`,fill:'none',stroke:'#161D21','stroke-width':'1.15'},g);
node('text',{x:x0,y:18,'font-size':'10.5','font-weight':'800',fill:'#161D21'},g).textContent=metric==='Offset_FR'?'Offset_FR · n = 15,842':'Lag_FR · n = 15,842';
let bw=Math.min(32,w/bins.length*.72);values.forEach((v,i)=>{let x=x0+(i+.5)*w/bins.length;node('rect',{x:x-bw/2,y:y0-v*140,width:bw,height:v*140,fill:metric==='Offset_FR'?'#B58B46':'#4A87A5',stroke:'#58645C','stroke-width':'.5'},g);node('text',{x,y:141,'text-anchor':'middle','font-size':'9',fill:'#48535A'},g).textContent=metric==='Lag_FR'&&bins[i]===8?'≥8':bins[i];});
node('text',{x:x0+w/2,y:157,'text-anchor':'middle','font-size':'9.5','font-weight':'700'},g).textContent=metric==='Offset_FR'?'Offset from recovery (pentads)':'Lag from nadir (pentads)';
node('text',{x:x0+2,y:30,'font-size':'8.5',fill:'#48535A'},g).textContent='Share; bar heights use common 0–70% scale';
// Retain original IDs for the language-switch handler without adding visible legends.
oldIds.forEach(id=>{let t=node('text',{id,display:'none'},g);t.textContent=keep[id]});
g.setAttribute('data-body','Observed frequency distribution among 15,842 recovery-associated extreme-precipitation events; ≥8 combines later candidates where shown.');}
bars('Q2a · TERMINATION OFFSET','Offset_FR');bars('Q2a · NADIR-TO-PRECIP LAG','Lag_FR');
// Current-run Q2 model estimates on original axis (12 SVG units per unit effect).
verified.models.forEach(m=>{let panel=m.analysis_id==='q2_delta_SMP'?'Q2b · RECOVERY MAGNITUDE':'Q2b · RECOVERY RATE';let g=document.querySelector(`[data-panel="${panel}"]`);let y=panel.includes('MAGNITUDE')?108:208;let low=148+12*Number(m.ci_low),high=148+12*Number(m.ci_high),mid=148+12*Number(m.estimate);let lines=g.querySelectorAll(':scope > line');lines[0].setAttribute('x1',low);lines[0].setAttribute('x2',high);lines[1].setAttribute('x1',low);lines[1].setAttribute('x2',low);lines[2].setAttribute('x1',high);lines[2].setAttribute('x2',high);g.querySelector(':scope > circle').setAttribute('cx',mid);g.querySelector(':scope > path').setAttribute('d',`M ${low},${y-17} Q ${mid},${y-5} ${high},${y-19} L ${high},${y+19} Q ${mid},${y+5} ${low},${y+17} Z`);let texts=g.querySelectorAll(':scope > text');texts[texts.length-2].textContent='+'+Number(m.estimate).toFixed(2)+(panel.includes('MAGNITUDE')?' pp':' pp/pentad');texts[texts.length-1].textContent=`95% CI: ${Number(m.ci_low).toFixed(2)}–${Number(m.ci_high).toFixed(2)}`;g.setAttribute('data-body',`Current-run adjusted association; n=33,598; estimate ${Number(m.estimate).toFixed(2)}, 95% CI ${Number(m.ci_low).toFixed(2)}–${Number(m.ci_high).toFixed(2)}.`)});
function labels(){
 txt('locator-lp-label','Study domain (60.73 × 10⁴ km²)','研究区（60.73 万 km²）');
 txt('pa-dots-label','Study-area boundary','冻结研究区边界');txt('pa-events-count','49,565 identified events','49,565 个识别事件');
 txt('pa-legend-title','Layers are schematic','土层为示意');txt('pa-leg-def','Root layer 0–100 cm','根区 0–100 cm');txt('pa-leg-norm','Deep layer 100–289 cm','深层 100–289 cm');txt('pa-leg-riv','Boundary: RESDC ∩ study rectangle; terrain and pathways schematic','边界：RESDC ∩ 研究矩形；地形及过程为示意');
 txt('mech-1-title','Root-zone recovery','根区恢复');txt('mech-2-title','Deep deficit at recovery','恢复时深层亏缺');txt('mech-3-title','Early precipitation association','早期降水的条件关联');txt('mech-3-sub','Adjusted difference: +3.91 mm','调整后组间差：+3.91 mm');
 txt('col-hdr-3','Independent condition A cohort','独立的条件 A 队列');txt('col-hdr-4','Q3 analysis cohorts / M9','Q3 分析队列 / M9');
 txt('b5-s','Not run: input required','尚未运行：需要输入');txt('b6-s','Not run: input required','尚未运行：需要输入');
 txt('d1-callout',`${(100*last.cumulative_recovery).toFixed(2)}% recovery (${(100*last.cumulative_ci_low).toFixed(2)}–${(100*last.cumulative_ci_high).toFixed(2)}%)`);
 txt('e-xl','Adjusted median difference (n = 33,598)','调整后中位差（n = 33,598）');
 txt('provenance-text','Frozen run 2026-12-03_深层水主分析 · M7 descriptive_only · M9 not run · China locator: DataV, verification pending; southern extent clipped.');
}
labels();by('btn-lang').addEventListener('click',()=>setTimeout(labels,0));
// Avoid tooltips implying causal infiltration or fabricated geographic layers.
document.querySelector('[data-panel="STAGE 2"]').setAttribute('data-body','37,306 events in the recovery risk cohort; 75.27% of identified events.');
document.querySelector('[data-panel="STAGE 3"]').setAttribute('data-body','35,883 condition A events; selected independently from the full event pool, not a sequential subset of the risk cohort.');
for(const el of document.querySelectorAll('[data-panel^="M9"]'))el.setAttribute('data-body','M9 has not been run; cross-product inputs and verification remain pending.');
document.querySelector('[data-panel="Q3 · METRIC 3"]').setAttribute('data-body','Adjusted association: +3.91 mm (95% interval 1.57–6.24 mm) in deep net storage change, comparing early extreme precipitation with none. This is not an infiltration measurement or causal effect.');
by('china-locator-inset').setAttribute('data-body','DataV administrative boundaries; southern extent is clipped. Coordinate system, licensing and map approval are not yet verified. The orange polygon is the frozen research domain.');
for(let e of document.querySelectorAll('#panel-a [data-panel]')){if(e.id!=='china-locator-inset')e.setAttribute('data-body','Frozen study-area geometry and schematic soil layers. Arrows are conceptual; the precipitation estimate is an adjusted association, not measured infiltration.');}
})();
</script>'''.replace('__DATA__',json.dumps(payload,ensure_ascii=False,separators=(',',':')))
h=h.replace('</body>',js+'\n</body>')
# Strip unsupported wording outside SVG, without changing controls or layout.
h=h.replace('11 条流域水系 · 完整 4 阶级联流','研究区边界与独立分析队列').replace('11 Real Tributaries','illustrative pathways')
(out/'figure_1_original_layout.html').write_text(h,encoding='utf-8')
print('written',len(h),'boundary points',len(coords))
