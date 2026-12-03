"""非生产核验M4候选和M6有效年、完整性及双方案差集。"""
import argparse,csv,json,os
from pathlib import Path
import pyarrow.parquet as pq
import yaml
from notebooks.m7_frozen_audit import ROOT,ALIASES

def audit(output):
    """从冻结年值和参数重建有效年集合，不拟合结局。"""
    output.mkdir(parents=True,exist_ok=False);checks=[]
    for a in ALIASES:
        f=json.loads((ROOT/'outputs'/a/'protocol_freeze.json').read_text(encoding='utf8'));p=yaml.safe_load(f['input_snapshot']['config/params.yaml'])
        def table(m,n):
            d=json.loads((ROOT/'logs'/a/f'module_io_M{m}.json').read_text(encoding='utf8'));path=next(r['path'] for r in d['output_files'] if Path(r['path']).name==n+'.parquet');return pq.read_table(ROOT/path).to_pylist()
        def check(item,ok,detail=''):
            checks.append(dict(scheme=a,item=item,status='通过' if ok else '失败',reason=detail))
        candidates=table(4,'event_candidate_audit');base=table(4,'event_master_base');x=table(6,'event_exposure');annual=table(6,'vegetation_grid_year')
        expected={(r['grid_id'],r['t_s_candidate'],r['t_min_candidate']) for r in candidates if r['eligible_main']}
        actual={(r['grid_id'],r['t_s'],r['t_min']) for r in base}
        check('M4候选到事件逐键',expected==actual,f'候选{len(expected)}；事件{len(actual)}')
        check('被排除候选原因非空',all(r['exclusion_reason'] for r in candidates if not r['eligible_main']))
        years={}
        for r in annual:
            if r['annual_valid']:years.setdefault(r['grid_id'],set()).add(r['year'])
        required=p['sensitivity']['lai']['relaxed_valid_years'] if f['variant']=='lai_four_of_five' else p['lai']['main_requires_full']
        failures=[]
        for r in x:
            valid=years.get(r['grid_id'],set()) & set(range(r['year']-p['lai']['window_years'],r['year']))
            recorded=set(json.loads(r['LAI_valid_years'] or '[]'))
            in_period=p['lai']['exposure_years'][0]<=r['year']<=p['lai']['exposure_years'][1]
            accepted=in_period and len(valid)>=required
            missing=any(r.get(k) is None for k in p['covariates']['core'])
            deep=r['deep_SM_pre4_z'] is not None
            ok=valid==recorded and len(valid)==r['LAI_n_valid_years'] and in_period==r['LAI_in_exposure_period'] and accepted==r['LAI_window_eligible'] and r['LAI_required_valid_years']==required
            ok=ok and r['exposure_complete_L']==(accepted and not missing) and r['exposure_complete_D']==(deep and not missing) and r['exposure_complete_I']==(accepted and deep and not missing)
            if not ok:failures.append(r['episode_id'])
        check('M6年值到暴露逐键',not failures,json.dumps(failures,ensure_ascii=False))
    p=output/'exposure.csv';tmp=p.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(checks[0]));w.writeheader();w.writerows(checks)
    os.replace(tmp,p);print([(r['scheme'],r['item'],r['status'],len(r['reason'])) for r in checks])
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);audit(ROOT/p.parse_args().output)
