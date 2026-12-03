"""主评价方法证据的内容检查；不代替真实回执哈希验收。
作者：Codex。版本：2026-11-30。输入：隔离合成记录；输出：pytest结果。
运行：python -m pytest tests/scr_check_method_lock.py。
"""
from copy import deepcopy
from hashlib import sha256
import json
import pytest
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from src.M6.scr_method_lock import check_primary_method_evidence,load_primary_method_evidence
from workflow.run_module import DEFAULT_CONFIG,load_config


def fixture():
    params=load_config(DEFAULT_CONFIG);params["lai"]["denoise"]["method"]="whittaker"
    params["lai"]["denoise_validation"]["enabled"]=True
    record=dict(run_id="primary",study_area="loess_plateau",study_area_audit={"formal_release":True},
                product_combo="era5land__era5land",code_hash="code")
    receipt=dict(module_id="M6",run_id="primary",status="passed")
    gate=[]
    for years in (4,5):
        for split,phase,status in (("development","selection","selected_awaiting_validation"),
                                   ("validation","selection","validated_awaiting_holdout"),
                                   ("holdout","evaluation","passed")):
            gate.append(dict(candidate="whittaker_10",valid_years_required=years,split=split,phase=phase,
                             release_status=status,preliminary_pass=True,synthetic_pass=True))
    return params,record,receipt,gate


def check(record,receipt,gate,source,target,years=4):
    return check_primary_method_evidence(record,receipt,gate,source,target,
        product="era5land__era5land",code_hash="code",required_years=years)


def test_primary_evidence_requires_each_scheme_and_identity():
    p,record,receipt,gate=fixture()
    assert check(record,receipt,gate,p,deepcopy(p))["candidate"]=="whittaker_10"
    incomplete=[r for r in gate if not (r["valid_years_required"]==4 and r["split"]=="holdout")]
    with pytest.raises(ValueError,match="完整开发"):
        check(record,receipt,incomplete,p,deepcopy(p))
    assert check(record,receipt,incomplete,p,deepcopy(p),years=5)["valid_years_required"]==5
    with pytest.raises(ValueError,match="完整开发"):
        check(record,receipt,gate+[gate[0]],p,deepcopy(p))
    other=dict(next(r for r in gate if r["valid_years_required"]==5 and r["split"]=="development"),candidate="whittaker_100")
    with pytest.raises(ValueError,match="唯一"):
        check(record,receipt,gate+[other],p,deepcopy(p))


def test_primary_evidence_rejects_unaccepted_boundary_and_changed_inputs():
    p,record,receipt,gate=fixture()
    with pytest.raises(ValueError,match="边界"):
        check({**record,"study_area_audit":{"formal_release":False}},receipt,gate,p,deepcopy(p))
    with pytest.raises(ValueError,match="回执"):
        check(record,{**receipt,"run_id":"other"},gate,p,deepcopy(p))
    changed=deepcopy(p);changed["lai"]["denoise"]["whittaker_lambda"]=100
    with pytest.raises(ValueError,match="设置不一致"):
        check(record,receipt,gate,p,changed)
    changed=deepcopy(p);changed["study_area"]["rectangle_bbox"][0]=103
    with pytest.raises(ValueError,match="设置不一致"):
        check(record,receipt,gate,p,changed)


def test_none_validation_run_can_lock_selected_candidate_without_reusing_holdout():
    target,record,receipt,gate=fixture()
    source=deepcopy(target);source["lai"]["denoise"].update(method="none",whittaker_lambda=1)
    assert check(record,receipt,gate,source,target)["candidate"]=="whittaker_10"
    altered=deepcopy(target);altered["lai"]["denoise"]["max_gap_slots"]=3
    with pytest.raises(ValueError,match="设置不一致"):
        check(record,receipt,gate,source,altered)
    source["lai"]["denoise_validation"]["enabled"]=False
    with pytest.raises(ValueError,match="未启用候选验证"):
        check(record,receipt,gate,source,target)


def test_same_area_explicit_lock_is_resolved(monkeypatch):
    import src.M6.scr_method_lock as module
    params,_,_,_=fixture()
    params["lai"]["method_lock"]={"source_alias":"source"}
    plan=dict(study_area="loess_plateau",run_alias="target",variant="main",product_combo="era5land__era5land")
    monkeypatch.setattr(module,"load_primary_method_evidence",lambda *a,**k:{"candidate":"whittaker_10"})
    assert module.resolve_rectangle_method_lock(".",plan,params,"code")=={"candidate":"whittaker_10"}
    params["lai"]["method_lock"]=None
    assert module.resolve_rectangle_method_lock(".",plan,params,"code") is None
def test_frozen_primary_files_and_hashes_are_checked(tmp_path):
    p,record,receipt,gate=fixture();alias="2026-11-30_主评价"
    record["run_alias"]=alias
    config_text=yaml.safe_dump(p,allow_unicode=True)
    record["input_snapshot"]={"config/params.yaml":config_text}
    record["input_sha256"]={"config/params.yaml":sha256(config_text.encode()).hexdigest()}
    boundary=tmp_path/'data/raw/test_boundary';boundary.parent.mkdir(parents=True);boundary.write_bytes(b"boundary")
    record["study_area_audit"]["external_input_sha256"]={boundary.relative_to(tmp_path).as_posix():sha256(boundary.read_bytes()).hexdigest()}
    stage=tmp_path/'data/frozen/downstream'/alias/'M6';stage.mkdir(parents=True)
    gate_path=stage/'lai_denoise_gate.parquet';pq.write_table(pa.Table.from_pylist(gate),gate_path)
    series=[dict(sample_id="s",year=2005,raw_values="[1,2]")]
    manifest=[dict(sample_id="s",area_m2=1.)]
    annual=[dict(grid_id="g",year=2005,vegetation_product="mcd15a3h",phenology_mode="dynamic",
        mask_version=p["lai"]["mask_version"],qc_version=p["lai"]["qc_version"],annual_valid=True,
        temporal_coverage=.9,spatial_coverage=.9)]
    evidence_rows={"lai_validation_series":series,"lai_validation_manifest":manifest,
                   "vegetation_grid_year":annual,"lai_denoise_validation":[dict(candidate="whittaker_10")]}
    for name,rows in evidence_rows.items():pq.write_table(pa.Table.from_pylist(rows),stage/f"{name}.parquet")
    digest=lambda path:sha256(path.read_bytes()).hexdigest()
    receipt["output_files"]=[dict(path=path.relative_to(tmp_path).as_posix(),sha256=digest(path))
                             for path in [gate_path,*[stage/f"{name}.parquet" for name in evidence_rows]]]
    upstream=tmp_path/'data/frozen/downstream'/alias/'M5'/'module_io.json'
    upstream.parent.mkdir(parents=True);upstream.write_bytes(b'upstream')
    receipt["input_files"]=[dict(path=upstream.relative_to(tmp_path).as_posix(),sha256=digest(upstream)),
                            dict(path=boundary.relative_to(tmp_path).as_posix(),sha256=digest(boundary))]
    content=json.dumps(receipt,ensure_ascii=False).encode()
    (stage/'module_io.json').write_bytes(content)
    log=tmp_path/'logs'/alias/'module_io_M6.json';log.parent.mkdir(parents=True);log.write_bytes(content)
    protocol=tmp_path/'outputs'/alias/'protocol_freeze.json';protocol.parent.mkdir(parents=True)
    protocol.write_text(json.dumps(record,ensure_ascii=False),encoding='utf-8')
    m0=tmp_path/'logs'/alias/'module_io_M0.json'
    m0.write_text(json.dumps(dict(module_id="M0",run_id="primary",status="passed",output_files=[
        dict(path=protocol.relative_to(tmp_path).as_posix(),sha256=digest(protocol))])),encoding='utf-8')
    index=tmp_path/'metadata'/'run_index.csv';index.parent.mkdir(parents=True)
    index.write_text(f'run_alias,run_id\n{alias},primary\n',encoding='utf-8')
    lock=dict(source_alias=alias,source_run_id="primary",source_config_path="config/params.yaml",
              protocol_sha256=digest(protocol),m0_receipt_sha256=digest(m0),
              m6_receipt_sha256=digest(log),gate_sha256=digest(gate_path))
    def load():return load_primary_method_evidence(tmp_path,lock,p,product="era5land__era5land",code_hash="code",required_years=4)
    assert load()["primary_run_id"]=="primary"
    from src.M6.scr_method_lock import load_reusable_validation,verify_reuse_provenance
    def reuse(current=series,eligibility=None):
        return load_reusable_validation(tmp_path,lock,p,current,manifest,
            {("g",2005):True} if eligibility is None else eligibility,phenology_mode="dynamic")
    validation,reused_gate,proof=reuse()
    assert validation==evidence_rows["lai_denoise_validation"] and reused_gate==gate and proof["gate_sha256"]==digest(gate_path)
    assert len(proof["input_files"])==6 and all((tmp_path/item["path"]).is_file() for item in proof["input_files"])
    raw_inputs=[dict(path=boundary.relative_to(tmp_path).as_posix(),sha256=digest(boundary))]
    assert verify_reuse_provenance(tmp_path,lock,p,proof,raw_inputs)==proof["input_files"]
    with pytest.raises(ValueError,match="原始文件身份"):
        verify_reuse_provenance(tmp_path,lock,p,proof,[dict(raw_inputs[0],sha256="changed")])
    with pytest.raises(ValueError,match="原始文件身份"):
        verify_reuse_provenance(tmp_path,lock,p,proof,[])
    with pytest.raises(ValueError,match="年度序列"):
        reuse([dict(series[0],raw_values="[1,3]")])
    with pytest.raises(ValueError,match="原始格点年资格"):
        reuse(eligibility={("g",2005):False})
    upstream.write_bytes(b'changed')
    with pytest.raises(ValueError,match="哈希不符"):
        load()
    upstream.write_bytes(b'upstream')
    gate_path.write_bytes(b"changed")
    with pytest.raises(ValueError,match="哈希不符"):
        load()


def test_m7_rectangle_uses_matching_frozen_primary_lock_only():
    from workflow.run_downstream import candidate_sensitivity_permitted
    lock=dict(primary_run_id="primary",candidate="whittaker_10",valid_years_required=4)
    gate=[dict(candidate="whittaker_10",valid_years_required=4,split="holdout",phase="evaluation",
               release_status="rectangle_sensitivity_only")]
    assert candidate_sensitivity_permitted("rectangle",gate,"whittaker_10",4,lock)
    assert not candidate_sensitivity_permitted("rectangle",[],"whittaker_10",4,lock)
    assert not candidate_sensitivity_permitted("rectangle",gate,"whittaker_10",5,lock)
    assert not candidate_sensitivity_permitted("rectangle",gate,"whittaker_10",4,None)
    assert not candidate_sensitivity_permitted("loess_plateau",gate,"whittaker_10",4,lock)
