from pathlib import Path
import json
p=Path('figure_real_data');h=(p/'figure_1_original_layout_smooth.html').read_text(encoding='utf-8');geo=json.loads((p/'assets/terrain_waterways.json').read_text(encoding='utf-8'))
old='const topPts = loessPlateauLonLat.map(([lon, lat]) => projectIso(lon, lat));'
new='const boundaryElevation = '+json.dumps(geo['edge'],separators=(',',':'))+';\n        const topPts = loessPlateauLonLat.map(([lon, lat], i) => { const p=projectIso(lon, lat); return [p[0], p[1]-boundaryElevation[i]*0.007]; });'
assert old in h
h=h.replace(old,new,1)
rivers=json.dumps(geo['rivers'],separators=(',',':'))
script=r'''<script>
(function attachTerrainAndHydrography(){
const NS='http://www.w3.org/2000/svg';
function make(t,a,p,s){let e=document.createElementNS(NS,t);Object.entries(a).forEach(([k,v])=>e.setAttribute(k,v));if(s!==undefined)e.textContent=s;p.appendChild(e);return e}
const top=document.getElementById('lp-top-surface-group');
const segments=__RIVERS__;
if(top && typeof d3!=='undefined'){
 const projection=d3.geoAlbers().center([0,37.4]).rotate([-107.6,0]).parallels([25,47]).scale(2650).translate([0,0]);
 const pt=([lon,lat,z])=>{let [x,y]=projection([lon,lat]);return [355+x*1.02-y*.24,132+y*.62+x*.05-z*.007]};
 let layer=make('g',{id:'natural-earth-waterways','stroke-linecap':'round','stroke-linejoin':'round'},top);
 segments.forEach(line=>{let d='M '+line.map(p=>pt(p).map(v=>v.toFixed(2)).join(',')).join(' L ');make('path',{d,fill:'none',stroke:'#d8edf0','stroke-opacity':'.65','stroke-width':'2.4'},layer);make('path',{d,fill:'none',stroke:'#1b7196','stroke-opacity':'.96','stroke-width':'1.15'},layer)});
 make('title',{},layer,'Natural Earth 1:10m rivers and lake centerlines, clipped to the frozen domain and draped over the smoothed elevation surface.');
}
let l=document.getElementById('pa-leg-riv');if(l)l.textContent='Natural Earth 1:10m rivers · NASADEM relief (vertical exaggeration)';
const g=document.getElementById('observed-sankey');
if(g){
 function text(x,y,s,style={}){return make('text',{x,y,'font-size':style.size||8.6,'font-weight':style.weight||600,fill:style.fill||'#475d52',...style},g,s)}
 // These are separately reported statistics, not additional splits.
 text(665,108,'95% CI 12.78–18.59%; n = 9,749',{size:8.5});
 text(665,174,'Adjusted Δ storage +3.91 mm [1.57, 6.24]',{size:8.5,fill:'#2B6580'});
 text(665,258,'95% CI 27.54–31.43%; 0 unknown',{size:8.5,fill:'#76532D'});
 text(665,317,'Deep percentile >20 at root recovery',{size:8.5});
 text(177,184,'75.27% of events',{size:9,fill:'#82412f','font-weight':800});
 text(304,298,'72.39% of events',{size:9,fill:'#315c3e','font-weight':800});
 let first=g.querySelector('text[x="22"][y="350"]');if(first)first.textContent='M9: CHIRPS and GLDAS comparisons pending; no verification result yet.';
 let a=make('g',{class:'interactive-node','data-panel':'COHORT INFORMATION','data-title':'Separate and overlapping samples','data-body':'49,565 total events; 37,306 risk events and 35,883 condition A events are separate, overlapping selections. Flow widths are illustrative; Q3 subcohorts use different anchors.'},g);
 make('rect',{x:12,y:9,width:455,height:23,rx:4,fill:'#F6F3EA','fill-opacity':'.9',stroke:'#c7beaa','stroke-width':'.7'},a);
 make('text',{x:20,y:24,'font-size':'9.5','font-weight':'700',fill:'#48535A'},a,'2003–2023 · ERA5-Land · separate, overlapping cohorts');
 make('title',{},a,'Cohorts have different eligibility rules and time anchors; ribbon widths are decorative, not quantitative.');
}
})();
</script>'''.replace('__RIVERS__',rivers)
h=h.replace('</body>',script+'\n</body>')
(p/'figure_1_original_layout_rivers.html').write_text(h,encoding='utf-8')
print('file length',len(h),'river segments',len(geo['rivers']))
