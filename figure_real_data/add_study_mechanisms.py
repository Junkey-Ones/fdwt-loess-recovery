from pathlib import Path
import csv,json
p=Path('figure_real_data'); html=(p/'figure_1_original_layout_rivers.html').read_text(encoding='utf8')
with open('outputs/2026-12-03_深层水主分析/tables/q3_vertical_estimates.csv',encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
def row(name,followup):return next(r for r in rows if r['estimand']==name and int(r['followup'])==followup)
a=row('dry_at_root_recovery',0);b=row('deep_release_probability',12);c=row('early_extreme_storage_difference',12)
payload={'dry':a,'release':b,'storage':c}
js=r'''<script>
(function addStudyMechanisms(){
const D=__DATA__,NS='http://www.w3.org/2000/svg';
const make=(tag,attrs,parent,text)=>{let e=document.createElementNS(NS,tag);Object.entries(attrs).forEach(([k,v])=>e.setAttribute(k,v));if(text!==undefined)e.textContent=text;parent.appendChild(e);return e};
const cut=document.getElementById('lp-boundary-extrusion');if(!cut)return;
// Preserve the original IDs for the language control while replacing the old conceptual symbols.
['MECHANISM ① · ROOT-ZONE DYNAMICS','MECHANISM ② · VERTICAL DECOUPLING','MECHANISM ③ · DEEP RECHARGE'].forEach(key=>{let el=cut.querySelector(`[data-panel="${key}"]`);if(el)el.style.display='none'});
const defs=document.querySelector('#main-figure-svg defs');
let shadow=make('filter',{id:'mechanismCardShadow',x:'-20%',y:'-30%',width:'150%',height:'170%'},defs);
make('feDropShadow',{dx:'0',dy:'1.5',stdDeviation:'2','flood-color':'#28382d','flood-opacity':'.18'},shadow);
let marker=make('marker',{id:'conceptualArrow',viewBox:'0 0 8 8',refX:'6.5',refY:'4',markerWidth:'5',markerHeight:'5',orient:'auto'},defs);
make('path',{d:'M 0 0 L 8 4 L 0 8 Z',fill:'#8b7657'},marker);
const all=make('g',{id:'study-mechanism-overlay'},cut);
function card(x,y,w,h,color,num,title,sub,detail){let g=make('g',{class:'interactive-node',transform:`translate(${x},${y})`},all);
 make('rect',{x:0,y:0,width:w,height:h,rx:5,fill:'#FCFAF2','fill-opacity':'.94',stroke:'#BEB8A8','stroke-width':'.8',filter:'url(#mechanismCardShadow)'},g);
 make('rect',{x:7,y:7,width:18,height:18,rx:3,fill:color},g);make('text',{x:16,y:20,'text-anchor':'middle','font-size':'10','font-weight':'800',fill:'#fff'},g,num);
 let t=make('text',{x:31,y:19,'font-size':'10.8','font-weight':'800',fill:color},g,title);let s=make('text',{x:31,y:33,'font-size':'9.3','font-weight':'600',fill:'#3b4944'},g,sub);
 make('title',{},g,detail);return {g,t,s};}
let vegetation=card(165,40,185,41,'#3E7748','1','Pre-event vegetation','LAI 5-year trend · historical Q3','The event-preceding LAI trend was evaluated in the historical 4/5 Q3 analysis. It is not evidence of a causal vegetation effect.');
// Compact leaf symbol and a dashed conceptual link to the drought layer.
let leaf=make('g',{transform:'translate(181 99)'},all);
make('path',{d:'M 0 20 C 1 8 2 3 2 -5 M 2 6 C -9 8 -12 0 -10 -4 C -3 -4 1 0 2 6 M 2 0 C 4 -8 12 -10 15 -8 C 14 -1 8 2 2 3',fill:'#6D9A61',stroke:'#365D38','stroke-width':'1.2'},leaf);
make('path',{d:'M 194 108 C 207 125 221 135 239 142',fill:'none',stroke:'#8B7657','stroke-width':'1.3','stroke-dasharray':'3,3','marker-end':'url(#conceptualArrow)'},all);
let rain=card(388,42,207,42,'#306F8A','2','Early extreme rainfall','root nadir + 1–2 pentads','The exposure is extreme precipitation in the first two pentads after root-zone nadir. The storage comparison is adjusted and observational.');
let cloud=make('g',{transform:'translate(420 105)'},all);
make('path',{d:'M 3 12 C -2 11 -2 4 3 3 C 4 -4 14 -6 18 0 C 24 -1 28 4 26 9 C 25 11 23 12 20 12 Z',fill:'#DCE8E6',stroke:'#547887','stroke-width':'1.1'},cloud);
[5,12,19].forEach(x=>make('path',{d:`M ${x} 16 l -3 6`,stroke:'#3B83A1','stroke-width':'1.7','stroke-linecap':'round'},cloud));
make('path',{d:'M 440 126 C 449 138 455 151 457 166',fill:'none',stroke:'#6D8C91','stroke-width':'1.2','stroke-dasharray':'3,3','marker-end':'url(#conceptualArrow)'},all);
let root=card(200,216,194,46,'#497A46','3','Root-zone recovery','0–100 cm · first recovery','Root-zone recovery is defined by the registered event and recovery criteria. The layer is the ERA5-Land root-zone composite.');
let deep=card(420,218,223,61,'#96682F','4','Deep layer at recovery',`${(Number(D.dry.estimate)*100).toFixed(2)}% still in deficit`,'10,628 of 35,883 condition A events have deep soil water at or below the local seasonal 20th percentile at root recovery.');
let ds=make('text',{x:31,y:48,'font-size':'8.7','font-weight':'600',fill:'#5E5240'},deep.g,`100–289 cm · n=${Number(D.dry.n_used).toLocaleString('en-US')}`);
let response=card(377,288,256,52,'#346E83','5','Early rainfall association',`Adjusted deep Δ storage ${Number(D.storage.estimate)>=0?'+':''}${Number(D.storage.estimate).toFixed(2)} mm`,'This is the adjusted group difference in deep net storage change between pentads 2 and 12, comparing early extreme precipitation with none. It does not measure infiltration or prove causation.');
let ci=make('text',{x:31,y:46,'font-size':'8.5','font-weight':'600',fill:'#536265'},response.g,`95% CI ${Number(D.storage.ci_low).toFixed(2)}–${Number(D.storage.ci_high).toFixed(2)} mm · association`);
let note=make('text',{x:387,y:353,'font-size':'8.4','font-weight':'600',fill:'#505d56'},all,'Conceptual links · not measured water flux');
function lang(){
 const zh=typeof isBilingual!=='undefined'&&isBilingual;
 vegetation.t.textContent=zh?'事件前植被变化':'Pre-event vegetation';vegetation.s.textContent=zh?'LAI 五年趋势 · 历史 Q3':'LAI 5-year trend · historical Q3';
 rain.t.textContent=zh?'早期极端降水':'Early extreme rainfall';rain.s.textContent=zh?'根区最低候后第 1–2 候':'root nadir + 1–2 pentads';
 root.t.textContent=zh?'根区首次恢复':'Root-zone recovery';root.s.textContent=zh?'0–100 cm · 首次恢复':'0–100 cm · first recovery';
 deep.t.textContent=zh?'恢复当候深层状态':'Deep layer at recovery';deep.s.textContent=zh?`${(Number(D.dry.estimate)*100).toFixed(2)}% 仍处亏缺`:`${(Number(D.dry.estimate)*100).toFixed(2)}% still in deficit`;
 response.t.textContent=zh?'早期降水条件关联':'Early rainfall association';response.s.textContent=zh?`调整后深层净储量差 +${Number(D.storage.estimate).toFixed(2)} mm`:`Adjusted deep Δ storage +${Number(D.storage.estimate).toFixed(2)} mm`;
 note.textContent=zh?'虚线为概念联系，不代表实测水通量':'Conceptual links · not measured water flux';
}
lang();document.getElementById('btn-lang').addEventListener('click',()=>setTimeout(lang,10));
})();
</script>'''.replace('__DATA__',json.dumps(payload,ensure_ascii=False,separators=(',',':')))
html=html.replace('</body>',js+'\n</body>');(p/'figure_1_original_layout_mechanisms.html').write_text(html,encoding='utf8')
print('HTML saved; 5 mechanism cards derived from frozen results')
