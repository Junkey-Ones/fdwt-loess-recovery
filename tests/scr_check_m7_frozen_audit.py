"""只读冻结验收工具的正常及失败反例。"""
from notebooks.m7_frozen_audit import digest,unique,publication

def test_hash_and_duplicates(tmp_path):
    p=tmp_path/'sample';p.write_bytes(b'a');first=digest(p);p.write_bytes(b'b')
    assert digest(p)!=first
    assert unique([{'id':1}], 'id')
    assert not unique([{'id':1},{'id':1}], 'id')

def test_publication_gate():
    m=dict(bootstrap_requested=500,bootstrap_success=500,bootstrap_failure_counts='{}',inference_level='formal')
    assert publication(m,[dict(ci_low=0)],.8)==('通过',True,False)
    m['bootstrap_success']=300
    assert publication(m,[dict(ci_low=0)],.8)==('仅点估计',False,True)
    m['bootstrap_failure_counts']='{"missing_land_cover":200}'
    assert publication(m,[dict(ci_low=0)],.8)==('仅点估计',True,True)
    m['inference_level']='point_estimate'
    assert publication(m,[dict(ci_low=None,p_raw=None)],.8)==('仅点估计',True,False)

def test_unknown_not_negative():
    from notebooks.m7_frozen_audit import unknown_as_negative
    assert unknown_as_negative([dict(F_R=None,F_R_status='unknown')])==0
    assert unknown_as_negative([dict(F_R=False,F_R_status='unknown')])==1
