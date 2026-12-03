"""非生产独立核验：从M3逐候SMP重建M7随访轨迹，不调用生产风险函数。"""
import argparse,csv,json,math,os
from collections import defaultdict
from pathlib import Path
import pyarrow.parquet as pq
import yaml
from notebooks.m7_frozen_audit import ROOT,ALIASES

def audit(output):
    """按所需候位读取冻结M3，独立构造风险成员及退出原因。"""
    output.mkdir(parents=True,exist_ok=False);checks=[]
    for a in ALIASES:
        receipts={m:json.loads((ROOT/'logs'/a/f'module_io_M{m}.json').read_text(encoding='utf8')) for m in (3,5,7)}
        def path(m,name):return ROOT/next(r['path'] for r in receipts[m]['output_files'] if Path(r['path']).name==name+'.parquet')
        freeze=json.loads((ROOT/'outputs'/a/'protocol_freeze.json').read_text(encoding='utf8'));params=yaml.safe_load(freeze['input_snapshot']['config/params.yaml']);h=params['route1']['recovery_risk_h']
        events=pq.read_table(path(5,'event_master')).to_pylist();risk=pq.read_table(path(7,'route1_recovery_person_pentad')).to_pylist()
        wanted=defaultdict(set)
        for e in events:
            if e['recovery_risk_eligible']:wanted[e['grid_id']].update(range(e['t_min']+1,e['t_min']+h+1))
        values={};ends={}
        for batch in pq.ParquetFile(path(3,'grid_pentad')).iter_batches(columns=['grid_id','t_abs','smp']):
            for r in batch.to_pylist():
                g,t=r['grid_id'],r['t_abs'];ends[g]=max(ends.get(g,t),t)
                if t in wanted.get(g,()):values[g,t]=r['smp']
        actual=defaultdict(list)
        for r in risk:actual[r['episode_id']].append((r['followup_pentad'],r['at_risk'],r['recovery_event'],r['censor_reason']))
        failed=0
        for e in events:
            expected=[]
            if e['recovery_risk_eligible']:
                for k in range(1,h+1):
                    t=e['t_min']+k;v=values.get((e['grid_id'],t));reason=None
                    if v is None or not math.isfinite(v):
                        reason='data_end' if t>ends[e['grid_id']] else 'missing'
                        if expected:
                            prev=expected[-1];expected[-1]=(*prev[:3],reason)
                        else:expected=[(0,False,False,reason)]
                        break
                    recovered=t==e['t_e'];expected.append((k,True,recovered,'administrative' if k==h and not recovered else None))
                    if recovered:break
            observed=sorted(actual.get(e['episode_id'],[]));ok=expected==observed;failed+=not ok
            if not ok:checks.append(dict(scheme=a,item=e['episode_id'],expected=str(expected),actual=str(observed),status='失败'))
        checks.append(dict(scheme=a,item='全部事件风险轨迹',expected=0,actual=failed,status='通过' if failed==0 else '失败'))
        print(a,'独立风险轨迹差异',failed,flush=True)
    p=output/'risk_check.csv';tmp=p.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(checks[0]));w.writeheader();w.writerows(checks)
    os.replace(tmp,p)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);audit(ROOT/p.parse_args().output)
