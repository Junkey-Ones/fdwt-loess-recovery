"""只读核对正式发布修复：点估计、样本、放行状态不变且无残留推断。"""
import argparse,csv,json,os
from pathlib import Path
from src.M7.scr_accept_route1 import model_publication
from notebooks.m7_compare_schemes import table
from workflow.run_module import ROOT
PAIRS=[('2026-11-18_上游修复后主分析4of5','2026-11-20_区间发布修复4of5'),('2026-11-19_上游修复后主分析5of5','2026-11-20_区间发布修复5of5')]

def verify(output):
    """验证已完成的新运行，不修改输入；差异原子落盘后报错。"""
    output.mkdir(parents=True,exist_ok=False);checks=[]
    for old,new in PAIRS:
        receipt=json.loads((ROOT/'logs'/new/'module_io_M7.json').read_text(encoding='utf8'))
        assert receipt['details']['model_publication_check']=='passed'
        for mn,rn,gn in [('model_fit_manifest','model_result','model_marginal'),('sensitivity_model_manifest','sensitivity_model_result','sensitivity_model_marginal')]:
            ms,rs,gs=[table(new,'M7',n) for n in (mn,rn,gn)];model_publication(ms,rs,gs)
            for name,keys,fields in [(mn,['sensitivity','analysis_id'],['n_event','n_exposure','n_block','n_year','n_eff','bootstrap_success','bootstrap_requested','inference_level']), (rn,['sensitivity','analysis_id','term'],['estimate','test_family','test_id','standardization']), (gn,['sensitivity','analysis_id','deep_reference','LAI_reference'],['predicted_probability','predicted_response','probability_difference','risk_difference','response_difference','marginal_effect'])]:
                previous={tuple(r.get(k) for k in keys):r for r in table(old,'M7',name)}
                current={tuple(r.get(k) for k in keys):r for r in table(new,'M7',name)}
                checks.append(dict(run_alias=new,table=name,item='主键集合',passed=previous.keys()==current.keys()))
                for key in previous.keys() & current.keys():
                    for field in fields:
                        checks.append(dict(run_alias=new,table=name,item=str(key)+'/'+field,passed=previous[key].get(field)==current[key].get(field)))
    p=output/'comparison.csv';tmp=p.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(checks[0]));w.writeheader();w.writerows(checks)
    os.replace(tmp,p)
    summary=dict(checks=len(checks),failed=sum(not r['passed'] for r in checks),publication_check='passed')
    p=output/'summary.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8');os.replace(tmp,p)
    if summary['failed']:raise ValueError('修复前后科学结果发生变化，禁止宣称仅发布修复')
    print(summary)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);verify(ROOT/p.parse_args().output)
