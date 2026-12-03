"""本次任务的后台收尾：等待正式M7回执，再只读核验，不创建定时任务。"""
import json,time,traceback
from pathlib import Path
from notebooks.m7_check_publication_fix import verify,PAIRS
from workflow.run_module import ROOT

def main():
    """仅监控本次两个别名；失败或完成写入独立状态文件。"""
    status=ROOT/'metadata/local/m7_publication_fix_20261120/final_status.json'
    def save(value):
        temporary=status.with_suffix('.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8');temporary.replace(status)
    save(dict(status='running',aliases=[new for _,new in PAIRS]))
    deadline=time.monotonic()+24*60*60
    while time.monotonic()<deadline:
        receipts=[ROOT/'logs'/new/'module_io_M7.json' for _,new in PAIRS]
        for receipt in receipts:
            if receipt.exists():
                data=json.loads(receipt.read_text(encoding='utf8'))
                if data['status']=='failed':save(dict(status='failed',reason=str(receipt)));return
        if all(p.exists() for p in receipts):
            try:
                destination=ROOT/'metadata/local/m7_publication_fix_formal_20261120'
                verify(destination)
                save(dict(status='passed',evidence=str(destination.relative_to(ROOT)),aliases=[new for _,new in PAIRS]))
            except Exception:
                save(dict(status='failed',reason=traceback.format_exc()))
            return
        time.sleep(30)
    save(dict(status='incomplete',reason='24小时技术等待上限；未宣称正式验收通过'))

if __name__=='__main__':main()
