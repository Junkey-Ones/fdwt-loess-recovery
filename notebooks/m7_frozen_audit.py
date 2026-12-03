"""非生产只读审计：两套M7冻结文件、样本及发布状态；不拟合模型。"""
import argparse,csv,hashlib,io,json,math,os
from collections import Counter,defaultdict
from pathlib import Path
import pyarrow.parquet as pq
import yaml
ROOT=Path(__file__).resolve().parents[1]
ALIASES=['2026-11-18_上游修复后主分析4of5','2026-11-19_上游修复后主分析5of5']

def digest(path):
    """分块计算真实文件哈希。"""
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(8*1024*1024),b''):h.update(b)
    return h.hexdigest()

def unique(rows,key):
    """主键必须唯一。"""
    return len(rows)==len({r[key] for r in rows})

def unknown_as_negative(rows):
    """返回未知判定被误写为阴性的条数。"""
    return sum(r['F_R'] is False and 'unknown' in str(r['F_R_status']).lower() for r in rows)

def publication(m,rows,threshold):
    """模型级门槛优先；发现未放行数值时明确阻止引用。"""
    requested=m.get('bootstrap_requested');success=m.get('bootstrap_success')
    failures=json.loads(m.get('bootstrap_failure_counts') or '{}')
    balanced=requested is None or success+sum(failures.values())==requested
    formal=m.get('inference_level') in ('formal','sensitivity_interval')
    allowed=formal and balanced and requested is not None and success/requested>=threshold
    leaked=not allowed and any(r.get('ci_low') is not None or r.get('p_raw') is not None for r in rows)
    status='通过' if allowed else ('仅点估计' if rows else '失败')
    return status,balanced,leaked

def audit(destination):
    """写入全新审计目录，所有科学输入只读。"""
    destination.mkdir(parents=True,exist_ok=False)
    evidence=defaultdict(list);cache={};sets={}
    def add(category,alias,item,source,expected,actual,status=None,reason=''):
        evidence[category].append(dict(scheme=alias,item=item,source=source,expected=str(expected),actual=str(actual),status=status or ('通过' if expected==actual else '失败'),reason=reason))
    def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
    for alias in ALIASES:
        print('审计',alias,flush=True)
        freeze=read(ROOT/'outputs'/alias/'protocol_freeze.json');rid=freeze['run_id']
        params=yaml.safe_load(freeze['input_snapshot']['config/params.yaml'])
        receipts={m:read(ROOT/'logs'/alias/f'module_io_M{m}.json') for m in range(8)}
        def table(m,name):
            matches=[r['path'] for r in receipts[m]['output_files'] if Path(r['path']).name==name+'.parquet']
            if len(matches)!=1:raise ValueError((m,name,matches))
            return pq.read_table(ROOT/matches[0]).to_pylist()
        for m,d in receipts.items():
            add('identity',alias,f'M{m}身份',f'module_io_M{m}',rid,d['run_id'])
            for role in ('input_files','output_files'):
                for r in d.get(role,[]):
                    path=ROOT/r['path'];key=str(path.resolve())
                    if key not in cache:
                        cache[key]=digest(path) if path.is_file() else 'missing'
                        if len(cache)%50==0:print('已核验独立文件',len(cache),flush=True)
                    add('hashes',alias,f'M{m}/{role}',r['path'],r['sha256'],cache[key])
        for p,h in freeze['code_files'].items():
            actual=digest(ROOT/p) if (ROOT/p).exists() else 'missing'
            add('identity',alias,'当前代码与冻结代码',p,h,actual,'通过' if h==actual else '待完成')
        e=table(5,'event_master');x=table(6,'event_exposure');base=table(4,'event_master_base');cand=table(4,'event_candidate_audit')
        risk=table(7,'route1_recovery_person_pentad');riskids={r['episode_id'] for r in risk if r['at_risk']}
        for name,rs,k in [('M4',base,'episode_id'),('M5',e,'episode_id'),('M6',x,'episode_id'),('候选',cand,'candidate_id')]:add('samples',alias,'唯一键',name,True,unique(rs,k))
        add('samples',alias,'M4至M5事件集合','event_master',set(r['episode_id'] for r in base)==set(r['episode_id'] for r in e),True)
        add('samples',alias,'M5至M6事件集合','event_exposure',True,set(r['episode_id'] for r in e)==set(r['episode_id'] for r in x))
        add('samples',alias,'未知不作阴性','event_master',0,unknown_as_negative(e))
        for r in x:
            valid=json.loads(r['LAI_valid_years'] or '[]')
            ok=len(valid)==r['LAI_n_valid_years'] and all(r['year']-5<=y<r['year'] for y in valid)
            if not ok:add('samples',alias,'暴露窗口',r['episode_id'],True,False)
        sets[alias]={r['episode_id']:r for r in x if r['exposure_complete_I']}
        add('samples',alias,'候选通过数量','event_candidate_audit',len(base),sum(bool(r['eligible_main']) for r in cand))
        blocks={r['grid_id']:r['block_id'] for r in table(2,'grid_manifest')}
        exposure_map={z['episode_id']:z for z in x}
        merged={r['episode_id']:{**r,**exposure_map[r['episode_id']]} for r in e}
        recovered={r['episode_id'] for r in risk if r['recovery_event']}
        core=params['covariates']['core']
        for m in table(7,'model_fit_manifest'):
            aid=m['analysis_id'];sample=list(merged.values());terms=[]
            if aid.startswith('q2_') or aid.startswith('q3_fr_'):
                sample=[r for r in sample if r['route1_FR_eligible'] and r['F_R'] is not None]
            if aid in ('q2_RR','q2_delta_SMP'):
                sample=[r for r in sample if not r['F_R'] or r['F_R_subtype'] in ('pre','sync')]
            if aid.startswith('q3_'):
                model=aid[-1];sample=[r for r in sample if r['exposure_complete_'+model]]
                terms={'L':['LAI_trend','LAI_base'],'D':['deep_SM_pre4_percentile'],'I':['LAI_trend','LAI_base','deep_SM_pre4_percentile']}[model]
            def complete(r):
                return blocks.get(r['grid_id']) is not None and all(r.get(k) is not None and (bool(r[k]) if k=='land_cover' else math.isfinite(r[k])) for k in core+terms)
            sample=[r for r in sample if complete(r) and (r['episode_id'] in riskids if 'recovery_risk' in aid else r.get(m['outcome']) is not None)]
            stats={'n_event':len(sample),'n_block':len({blocks[r['grid_id']] for r in sample}),'n_year':len({r['year'] for r in sample})}
            stats['n_outcome']=sum(r['episode_id'] in recovered if 'recovery_risk' in aid else bool(r['F_R']) for r in sample)
            stats['n_nonoutcome']=len(sample)-stats['n_outcome']
            if aid.endswith(('_L','_I')):stats['n_exposure']=len({r['LAI_exposure_cluster'] for r in sample})
            for k,v in stats.items():add('samples',alias,aid+'/'+k,'model_fit_manifest',m[k],v)
            signature=hashlib.sha256('\n'.join(sorted(r['episode_id'] for r in sample)).encode()).hexdigest()
            add('memberships',alias,aid,'重建成员集合','未发布原始成员清单',signature,'待完成','计数和暴露条件独立重建；签名用于后续逐键对照')
        for r in base:
            if r['observed_duration'] is not None and r['observed_duration']<next(v['min_duration_pentads'] for v in params.values() if isinstance(v,dict) and 'min_duration_pentads' in v):
                add('samples',alias,'最短持续',r['episode_id'],next(v['min_duration_pentads'] for v in params.values() if isinstance(v,dict) and 'min_duration_pentads' in v),r['observed_duration'])
        add('samples',alias,'风险入组数量','route1_recovery_person_pentad',receipts[7]['details']['q1_recovery_risk']['n_event'],len(riskids))
        for prefix,manifest,result in [('', 'model_fit_manifest','model_result'),('sensitivity','sensitivity_model_manifest','sensitivity_model_result')]:
            ms=table(7,manifest);rs=table(7,result)
            for m in ms:
                rr=[r for r in rs if r['analysis_id']==m['analysis_id'] and r.get('sensitivity')==m.get('sensitivity')]
                status,balanced,leak=publication(m,rr,params['block']['bootstrap_min_success_fraction'])
                item=f"{m.get('sensitivity','main')}/{m['analysis_id']}"
                add('publication',alias,item,manifest,'模型级可引用状态',status,status,m.get('inference_warning') or '')
                add('checks',alias,item+'/自举分母',manifest,True,balanced)
                if leak:add('issues',alias,item,result,'无未放行区间或检验','存在数值','失败','不得正式引用；保留冻结值，需新身份修复发布一致性')
                for r in rr:
                    lo,hi=r.get('ci_low'),r.get('ci_high')
                    if lo is not None and hi is not None:add('checks',alias,item+'/'+r['term'],result,True,math.isfinite(lo) and math.isfinite(hi) and lo<=hi)
            if prefix:add('checks',alias,'敏感性不进入主家族',result,0,sum(bool(r.get('test_family')) for r in rs))
        for r in csv.DictReader(io.StringIO(freeze['input_snapshot']['config/deviation_log.csv'])):
            if r['status']!='approved' or r['preregistered_or_posthoc']=='classification_pending':add('issues',alias,r['deviation_id'],'冻结偏离台账','审批与分类闭合',r['status']+'/'+r['preregistered_or_posthoc'],'待完成')
        for item in ['从原生SMP独立重建删失轨迹','联合区间包络逐值及边际预测核验','Holm全家族独立重算','上下游声明来源闭合与运行索引逐字段核对']:
            add('issues',alias,item,'审计范围','完成','未覆盖','待完成')
    relaxed,strict=(sets[a] for a in ALIASES)
    cols=['LAI_base','LAI_trend','deep_SM_pre4_percentile']
    add('samples','两方案','共同暴露一致','M6',True,all(k in relaxed and all(v[c]==relaxed[k][c] for c in cols) for k,v in strict.items()))
    add('samples','两方案','新增样本恰四年','M6',True,all(relaxed[k]['LAI_n_valid_years']==4 for k in relaxed.keys()-strict.keys()))
    for category,rows in evidence.items():
        p=destination/(category+'.csv');tmp=p.with_suffix('.tmp')
        with tmp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        os.replace(tmp,p)
    summary={k:dict(Counter(r['status'] for r in v)) for k,v in evidence.items()}
    (destination/'summary.json.tmp').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8');os.replace(destination/'summary.json.tmp',destination/'summary.json')
    print(json.dumps(summary,ensure_ascii=False),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    audit(ROOT/parser.parse_args().output)

