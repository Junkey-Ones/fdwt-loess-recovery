"""非生产：合并已完成审计证据，补核验来源链与Q1 Holm，不重算科学模型。"""
import argparse,csv,json,math,os
from collections import Counter,defaultdict
from pathlib import Path
from notebooks.m7_frozen_audit import ROOT,ALIASES
from notebooks.m7_compare_schemes import table

def consolidate(output,base):
    """保留原审计目录，发布最终可引用状态及剩余问题。"""
    output.mkdir(parents=True,exist_ok=False);items=[]
    def add(a,item,source,status,reason=''):
        items.append(dict(scheme=a,item=item,source=source,status=status,reason=reason))
    def readcsv(path):
        with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
    producers=defaultdict(list)
    for a in ALIASES:
        for i in range(8):
            receipt=ROOT/'logs'/a/f'module_io_M{i}.json';d=json.loads(receipt.read_text(encoding='utf8'))
            for r in d.get('output_files',[]):producers[r['path']].append((a,i,r['sha256'],d['run_id']))
    for a in ALIASES:
        for i in range(1,8):
            receipt=ROOT/'logs'/a/f'module_io_M{i}.json';d=json.loads(receipt.read_text(encoding='utf8'))
            for r in d['input_files']:
                path=r['path'];parents=producers.get(path,[])
                if parents:
                    ok=any(h==r['sha256'] and (pa!=a or pi<i) for pa,pi,h,_ in parents)
                    add(a,f'M{i}上游来源',path,'通过' if ok else '失败',json.dumps(parents,ensure_ascii=False))
                elif path.endswith('/module_io.json') and path.startswith('data/frozen/downstream/'):
                    stored=json.loads((ROOT/path).read_text(encoding='utf8'))
                    module=stored['module_id'];reference=ROOT/'logs'/a/f'module_io_{module}.json'
                    expected=json.loads(reference.read_text(encoding='utf8'))
                    add(a,f'M{i}冻结回执来源',path,'通过' if stored==expected else '失败','与同运行日志回执逐字段对照')
                elif path.startswith(('data/interim/','data/frozen/')):
                    add(a,f'M{i}外部交接来源',path,'待完成','已核验字节哈希；不在两套M0–M7生产回执产物中，需原生成登记闭合')
        trends=table(a,'M7','trend_estimate');floor=0
        for i,r in enumerate(sorted(trends,key=lambda r:r['primary_p'])):
            floor=max(floor,min(1,(len(trends)-i)*r['primary_p']))
            add(a,'Q1 Holm/'+r['metric'],'trend_estimate','通过' if math.isclose(floor,r['primary_p_holm'],abs_tol=1e-12) else '失败')
    for name in ['identity','hashes','samples','checks','publication','memberships']:
        for r in readcsv(base/(name+'.csv')):
            add(r['scheme'],r['item'],str(base/(name+'.csv')),r['status'],r['reason'])
    for r in readcsv(base/'issues.csv'):
        if r['source']=='审计范围':continue
        add(r['scheme'],r['item'],str(base/'issues.csv'),r['status'],r['reason'])
    for directory,file in [('m7_frozen_supplement_20261120','supplement.csv'),('m7_frozen_risk_20261120','risk_check.csv'),('m7_frozen_exposure_20261120','exposure.csv'),('m7_publication_copies_20261120','copies.csv')]:
        path=ROOT/'metadata/local'/directory/file
        for r in readcsv(path):add(r['scheme'],r.get('item',r.get('published','副本检查')),str(path),r['status'],r.get('reason',''))
    for a in ALIASES:
        add(a,'边际预测独立数值复算','model_marginal','待完成','已核对归属和发布状态；未重新加载模型对象复算预测与协方差')
        add(a,'有限样本覆盖率','本轮边界','待完成','本轮不包含完整模型覆盖率模拟')
    for name,rs in [('acceptance',items),('remaining',[r for r in items if r['status'] in ('失败','待完成')])]:
        p=output/(name+'.csv');tmp=p.with_suffix('.tmp')
        with tmp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rs[0]));w.writeheader();w.writerows(rs)
        os.replace(tmp,p)
    summary=dict(Counter(r['status'] for r in items));p=output/'summary.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8');os.replace(tmp,p)
    print(summary)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);p.add_argument('--base',required=True);a=p.parse_args();consolidate(ROOT/a.output,ROOT/a.base)
