"""非生产补充审计：区间包络、Holm、边际发布与来源声明。"""
import csv,json,math,os
from pathlib import Path
import pyarrow.parquet as pq
import yaml
from notebooks.m7_frozen_audit import ROOT,ALIASES

def audit(output):
    """只读核验冻结表，原子发布补充证据。"""
    output.mkdir(parents=True,exist_ok=False); rows=[]
    def check(a,item,source,ok,reason=''):
        rows.append(dict(scheme=a,item=item,source=source,status='通过' if ok else '失败',reason=reason))
    index=list(csv.DictReader((ROOT/'metadata/run_index.csv').open(encoding='utf-8-sig')))
    for a in ALIASES:
        freeze=json.loads((ROOT/'outputs'/a/'protocol_freeze.json').read_text(encoding='utf8'));params=yaml.safe_load(freeze['input_snapshot']['config/params.yaml'])
        receipts=[json.loads((ROOT/'logs'/a/f'module_io_M{i}.json').read_text(encoding='utf8')) for i in range(8)]
        matches=[r for r in index if r['run_alias']==a]
        check(a,'运行索引身份','metadata/run_index.csv',len(matches)==1 and matches[0]['run_id']==freeze['run_id'])
        declarations={}
        for m,d in enumerate(receipts):
            for r in d.get('input_files',[])+d.get('output_files',[]):
                declarations.setdefault(r['path'],set()).add(r['sha256'])
        for path,hashes in declarations.items():check(a,'同路径声明一致',path,len(hashes)==1)
        def table(name):
            p=next(r['path'] for r in receipts[7]['output_files'] if Path(r['path']).name==name+'.parquet')
            return pq.read_table(ROOT/p).to_pylist()
        for pre,mn,rn,un,gn in [('', 'model_fit_manifest','model_result','route1_model_uncertainty','model_marginal'),('敏感性','sensitivity_model_manifest','sensitivity_model_result','sensitivity_model_uncertainty','sensitivity_model_marginal')]:
            manifests=table(mn);results=table(rn);uncertainty=table(un);margins=table(gn)
            def key(r):return r.get('sensitivity'),r['analysis_id']
            mapping={key(m):m for m in manifests}
            for r in results+margins:
                check(a,pre+'模型关联',r['analysis_id'],key(r) in mapping)
            for r in results:
                if r.get('ci_low') is None:continue
                m=mapping[key(r)]
                if m['inference_level'] not in ('formal','sensitivity_interval'):continue
                parts=[v for v in uncertainty if key(v)==key(r) and v['term']==r['term'] and v['quantity']=='coefficient' and v['ci_low'] is not None and v['ci_high'] is not None]
                if len(parts)>=2:
                    ok=math.isclose(r['ci_low'],min(v['ci_low'] for v in parts),abs_tol=1e-10) and math.isclose(r['ci_high'],max(v['ci_high'] for v in parts),abs_tol=1e-10)
                    check(a,pre+'联合区间包络',r['analysis_id']+'/'+r['term'],ok)
            for r in margins:
                m=mapping[key(r)];released=m['inference_level'] in ('formal','sensitivity_interval')
                check(a,pre+'边际区间发布',r['analysis_id'],released or all(r.get(k) is None for k in ('ci_low','ci_high','difference_ci_low','difference_ci_high')),'未放行模型不得正式引用残留边际区间')
            if not pre:
                for family,tests in params['multiple_testing']['families'].items():
                    rr={r['test_id']:r for r in results if r.get('test_family')==family}
                    check(a,'检验族成员',family,set(rr)<=set(tests))
                    ordered=sorted((rr[t]['p_raw'],t) for t in tests if t in rr and rr[t].get('p_raw') is not None);floor=0
                    for i,(p,t) in enumerate(ordered):
                        floor=max(floor,min(1,p*(len(tests)-i)));actual=rr[t].get('p_holm')
                        check(a,'Holm',t,actual is not None and math.isclose(actual,floor,abs_tol=1e-12))
    p=output/'supplement.csv';tmp=p.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    os.replace(tmp,p)
    print('补充检查',len(rows),'失败',sum(r['status']=='失败' for r in rows))
if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',required=True)
    audit(ROOT/parser.parse_args().output)
