from pathlib import Path
import base64,json,re,csv
p=Path('figure_real_data');html=(p/'figure_1_original_layout_refined.html').read_text(encoding='utf-8'); data=base64.b64encode((p/'assets/nasadem_relief_smooth.png').read_bytes()).decode('ascii')
flow=list(csv.DictReader(open('outputs/2026-12-03_深层水主分析/tables/q3_vertical_sample_flow.csv',encoding='utf-8-sig')))
assert [int(x['n_after']) for x in flow[:3]]==[35883,35883,37306]
script=r'''<script>
(function refineReliefAndFlow(){
const NS='http://www.w3.org/2000/svg';
const make=(t,a,p,txt)=>{const e=document.createElementNS(NS,t);for(const [k,v] of Object.entries(a))e.setAttribute(k,v);if(txt!==undefined)e.textContent=txt;p.appendChild(e);return e};
const svg=document.getElementById('main-figure-svg'),defs=svg.querySelector('defs');
// Retain true geographic footprint; replace discrete patches with one smooth shaded relief.
const top=document.getElementById('lp-top-surface-group');
if(top){let patch=top.querySelector('g[clip-path="url(#realTerrainClip)"]');if(patch)patch.style.display='none';
 make('image',{x:95,y:-40,width:560,height:300,preserveAspectRatio:'none',href:'data:image/png;base64,__PNG__'},top);
 let surfaceTitle=make('title',{},top);surfaceTitle.textContent='NASADEM 0.1° samples, smoothed and vertically exaggerated; illuminated terrain rendering.';
}
// Graduated side lighting emphasizes model-layer geometry without depicting real stratigraphy.
for(const [id,stops] of [['rootLayerLight',['#243f2d','#76a46c','#31582f']],['deepLayerLight',['#3b291d','#b4875b','#543722']]]){
 let lg=make('linearGradient',{id,x1:'0%',y1:'0%',x2:'80%',y2:'100%'},defs);
 ['0%','48%','100%'].forEach((offset,i)=>make('stop',{offset,'stop-color':stops[i]},lg));
}
document.querySelectorAll('#lp-root-wall-group > polygon').forEach(e=>{e.setAttribute('fill','url(#rootLayerLight)');e.setAttribute('stroke','#385336');e.setAttribute('stroke-width','.25')});
document.querySelectorAll('#lp-deep-wall-group > polygon').forEach(e=>{e.setAttribute('fill','url(#deepLayerLight)');e.setAttribute('stroke','#64462e');e.setAttribute('stroke-width','.25')});
// The original A–E layout remains. The B default is the requested broad-gradient flow.
let b=document.getElementById('panel-b'),title=document.getElementById('panel-b-title');
let old=Array.from(b.children).filter(e=>e!==title);old.forEach(e=>e.style.display='none');
let group=make('g',{id:'observed-sankey',transform:'translate(0,42)'},b);
const label=(x,y,s,opts={})=>make('text',{x,y,'font-size':opts.size||10.5,'font-weight':opts.weight||600,fill:opts.fill||'#25302b','text-anchor':opts.anchor||'start',...opts.extra},group,s);
const node=(x,y,h,color)=>make('rect',{x,y,width:16,height:h,rx:1,fill:color,stroke:'#37413a','stroke-width':'.9'},group);
const ribbon=(x1,y1,a,x2,y2,c,gradient,opacity=.7)=>{let m=(x1+x2)/2;make('path',{d:`M ${x1},${y1} C ${m},${y1} ${m},${y2} ${x2},${y2} L ${x2},${y2+c} C ${m},${y2+c} ${m},${y1+a} ${x1},${y1+a} Z`,fill:`url(#${gradient})`,'fill-opacity':opacity,stroke:'none'},group)};
for(const [id,c1,c2] of [['flowRootRisk','#8d9390','#c55e42'],['flowRootRecovery','#89958d','#4f8e64'],['flowRiskDeep','#bf6349','#4b8c69'],['flowRiskRain','#bf6349','#5c92ae'],['flowRecoveryDry','#51946b','#c48a46'],['flowRecoveryWet','#51946b','#579986']]){
 let lg=make('linearGradient',{id,x1:'0%',x2:'100%',y1:'0%',y2:'0%'},defs);make('stop',{offset:'0%','stop-color':c1},lg);make('stop',{offset:'100%','stop-color':c2},lg);
}
// These cohorts overlap. Ribbon widths are graphical and not a partition of the event total.
ribbon(94,70,78,265,82,87,'flowRootRisk',.68);
ribbon(94,155,78,430,205,75,'flowRootRecovery',.57);
ribbon(281,90,40,642,66,36,'flowRiskDeep',.55);
ribbon(281,135,42,642,132,38,'flowRiskRain',.55);
ribbon(446,208,34,642,218,30,'flowRecoveryDry',.72);
ribbon(446,248,36,642,276,34,'flowRecoveryWet',.72);
node(78,65,177,'#737d7a');node(265,80,100,'#c15e42');node(430,203,78,'#4c895d');
node(642,64,39,'#408b67');node(642,130,40,'#538da8');node(642,216,33,'#ba843b');node(642,274,37,'#4a8c78');
label(70,145,'49,565',{anchor:'end',size:15,weight:800});label(70,160,'identified',{anchor:'end',size:9.8});label(70,173,'events',{anchor:'end',size:9.8});
label(257,124,'37,306',{anchor:'end',size:14,weight:800});label(257,140,'risk cohort',{anchor:'end',size:10});
label(422,239,'35,883',{anchor:'end',size:14,weight:800});label(422,254,'recovered A',{anchor:'end',size:10});
label(665,79,'9,749  Deep dry at nadir',{size:10.7,weight:800});label(665,94,'Risk cohort; 12-pentad relief 15.51%',{size:9,fill:'#4b6356'});
label(665,145,'37,304  Precipitation contrast',{size:10.7,weight:800});label(665,160,'11,595 early extreme vs 25,709 none',{size:9,fill:'#4b6356'});
label(665,229,'10,628  Deep still in deficit',{size:10.7,weight:800});label(665,244,'29.62% of recovered A',{size:9,fill:'#6c573b'});
label(665,288,'25,255  Deep not in deficit',{size:10.7,weight:800});label(665,303,'70.38% of recovered A',{size:9,fill:'#4b6356'});
label(22,335,'Risk and recovery cohorts overlap; wide gradients are illustrative, not proportional.',{size:9.3,fill:'#56635d'});
label(22,350,'CHIRPS / GLDAS M9 verification not yet run.',{size:9.3,fill:'#56635d'});
let switcher=make('g',{transform:'translate(655,4)',class:'interactive-node',role:'button',tabindex:'0'},b);
make('rect',{x:0,y:0,width:173,height:24,rx:5,fill:'#EEEADF',stroke:'#A69F8C'},switcher);
let st=make('text',{x:86,y:16,'text-anchor':'middle','font-size':'9.5','font-weight':'700',fill:'#234833'},switcher,'切换：历史 Q3');
let hist=document.getElementById('historical-q3-data');let showing=false;
function setTitle(){title.textContent=showing?'B. Historical Q3: Pre-event LAI × Deep Water (4/5)':'B. Sample & Event Flow Cascade';}
function switchView(){showing=!showing;group.style.display=showing?'none':'';hist.style.display=showing?'':'none';st.textContent=showing?'切换：样本流':'切换：历史 Q3';setTitle()}
switcher.addEventListener('click',switchView);switcher.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();switchView()}});setTitle();
document.getElementById('btn-lang').addEventListener('click',()=>setTimeout(setTitle,5));
let legend=document.getElementById('pa-leg-riv');if(legend)legend.textContent='Smoothed NASADEM relief; vertical exaggeration and lighting';
})();
</script>'''.replace('__PNG__',data)
html=html.replace('</body>',script+'\n</body>');(p/'figure_1_original_layout_smooth.html').write_text(html,encoding='utf-8')
print('html bytes',len(html),'terrain PNG bytes',len(data))
