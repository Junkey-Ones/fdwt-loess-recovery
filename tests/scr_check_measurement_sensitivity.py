"""LAI扰动保持有效年、暴露簇和事件级深层水的测试。
作者：Codex。版本：2026-11-28。输入：合成事件及年值；输出：pytest结果。
运行：python -m pytest tests/scr_check_measurement_sensitivity.py。
"""
import json
import numpy as np
import pytest
import pyarrow as pa
import pyarrow.parquet as pq
from workflow.run_module import DEFAULT_CONFIG,load_config
import src.M7.scr_measurement_sensitivity as module
from src.M7.scr_measurement_sensitivity import relink,run_sensitivity


def fake_model_rows(annual, mode, scale, repetition):
    failures=[{key:row[key] for key in ("grid_id","year","status","n_observed","n_clipped")}
              for row in annual if row["status"]!="passed"]
    return [dict(mode=mode,scale=scale,repetition=repetition,analysis_id=analysis,
        term="LAI_trend_x_deep" if analysis.endswith("_I") else "LAI_trend",
        estimate=1.,estimate_original=1.,standardization=None,n_event=1,n_exposure=1,n_block=1,
        convergence_status="fitted",inference_level="point_estimate",bootstrap_success=None,
        bootstrap_requested=None,bootstrap_failure_counts=None,annual_requested=len(annual),
        annual_failure_details=json.dumps(failures,ensure_ascii=False,sort_keys=True),
        analysis_role="posthoc_assumed_measurement_perturbation") for analysis in
        ("q3_recovery_risk_L","q3_recovery_risk_I","q3_fr_L","q3_fr_I")]


def test_summary_keeps_failure_denominator_and_types():
    params=load_config(DEFAULT_CONFIG)
    rows=[dict(mode="independent",scale=1,analysis_id="q3_fr_L",estimate_original=1.,convergence_status="fitted"),
          dict(mode="independent",scale=1,analysis_id="q3_fr_L",estimate_original=None,convergence_status="rank_deficient")]
    result=module.summarize(rows,params)[0]
    assert (result["n_requested"],result["n_success"],result["n_failed"])==(2,1,1)
    assert json.loads(result["failure_types"])=={"rank_deficient":1}


def test_relink_preserves_shared_lai_and_individual_deep_water():
    base=dict(grid_id="g",year=2010,LAI_valid_years=json.dumps([2005,2006,2007,2008,2009]),
              LAI_window_eligible=True,exposure_complete_L=True,exposure_complete_I=True,
              LAI_exposure_cluster="g:2010")
    events=[dict(base,episode_id="one",deep_SM_pre4_percentile=20),
            dict(base,episode_id="two",deep_SM_pre4_percentile=80)]
    annual=[dict(grid_id="g",year=y,vegetation_annual_mean=float(y-2000),status="passed") for y in range(2005,2010)]
    output=relink(events,annual)
    assert output[0]["LAI_trend"]==output[1]["LAI_trend"]==1
    assert [r["deep_SM_pre4_percentile"] for r in output]==[20,80]
    annual[-1]["status"]="failed"
    output=relink(events,annual)
    assert all(not r["exposure_complete_L"] and r["LAI_trend"] is None for r in output)
    assert all(r["LAI_window_eligible"] for r in output)


@pytest.mark.parametrize("years",[[2006,2007,2008,2009,2010],[2005,2006,2007,2007,2009],[]])
def test_relink_rejects_future_duplicate_and_empty_eligible_years(years):
    exposure=[dict(grid_id="g",year=2010,LAI_valid_years=json.dumps(years),LAI_window_eligible=True,
                   exposure_complete_L=True,exposure_complete_I=True)]
    with pytest.raises(ValueError,match="有效年份"):
        relink(exposure,[])


def test_relink_rejects_conflicting_support_for_same_cluster():
    base=dict(grid_id="g",year=2010,LAI_valid_years=json.dumps([2005,2006,2007,2008,2009]),
              LAI_window_eligible=True,exposure_complete_L=True,exposure_complete_I=True)
    rows=[dict(base,episode_id="a"),dict(base,episode_id="b",LAI_valid_years=json.dumps([2005,2006,2008,2009]))]
    with pytest.raises(ValueError,match="有效年集合不一致"):
        relink(rows,[])


def test_real_q3_fitter_retains_annual_failure_audit():
    p=load_config(DEFAULT_CONFIG);p["covariates"]["core"]=[]
    p.pop("q3_vertical", None)  # 测试历史 LAI 测量扰动模型。
    years=list(range(2005,2010))
    event=dict(episode_id="a",grid_id="g",year=2010,route1_FR_eligible=True,F_R=False,
               F_R_subtype=None,route1_A_eligible=True)
    exposure=dict(episode_id="a",grid_id="g",year=2010,LAI_valid_years=json.dumps(years),
                  LAI_window_eligible=True,exposure_complete_L=True,exposure_complete_I=True,exposure_complete_D=True,
                  deep_SM_pre4_percentile=50.)
    annual=[dict(grid_id="g",year=y,status="failed" if y==2007 else "passed",
                 vegetation_annual_mean=None if y==2007 else 3.,n_observed=80,n_clipped=0) for y in years]
    risk=[dict(episode_id="a",at_risk=True,followup_pentad=1,recovery_event=False)]
    rows=module.fit_realization([event],[exposure],annual,risk,{"g":"b"},{},p,{},
                                mode="independent",scale=1,repetition=0)
    assert module.validate_realization_rows(rows,"independent",1,0,p)==rows
    assert len(rows)==4 and all(r["annual_requested"]==5 for r in rows)
    assert all(json.loads(r["annual_failure_details"])[0]["year"]==2007 for r in rows)


def test_realization_audit_rejects_bootstrap_or_annual_denominator_changes():
    p=load_config(DEFAULT_CONFIG)
    rows=fake_model_rows([],"independent",1,0)
    rows[0].update(bootstrap_requested=500,bootstrap_success=499,bootstrap_failure_counts="{}")
    with pytest.raises(ValueError,match="自举成功与失败分母不闭合"):
        module.validate_realization_rows(rows,"independent",1,0,p)
    rows[0].update(bootstrap_success=None,bootstrap_requested=None,bootstrap_failure_counts=None,annual_requested=1)
    with pytest.raises(ValueError,match="年度失败分母不一致"):
        module.validate_realization_rows(rows,"independent",1,0,p)


def test_registered_full_stacks_stream_resume_and_reject_mismatch(tmp_path,monkeypatch):
    p=load_config(DEFAULT_CONFIG)
    p["lai"]["denoise_validation"].update(perturb_scales=[1,0],perturb_repetitions=2)
    years=list(range(2005,2010))
    raw=[dict(grid_id="g",year=y,block_id="b",phenology_mode="main",pixel_ids=json.dumps(["h26v05:3000000","h26v05:3000001"]),
        areas=json.dumps([1.,3.]),stack=json.dumps([[20.,40.],[30.,50.]]),
        weights=json.dumps([[[0,4]],[[1,4]]]),active=json.dumps([0,1]),annual_valid=True) for y in years]
    path=tmp_path/'stacks.parquet';pq.write_table(pa.Table.from_pylist(raw),path)
    reference=[dict(grid_id="g",year=y,vegetation_product="mcd15a3h",phenology_mode="main",annual_valid=True,
                    baseline_annual_mean=4.,vegetation_annual_mean=4.,denoise_status="passed") for y in years]
    exposure=[dict(grid_id="g",year=2010,episode_id="a",LAI_valid_years=json.dumps(years),
                   LAI_window_eligible=True,LAI_base=4.,LAI_trend=0.,exposure_complete_L=True,exposure_complete_I=True)]
    calls=[]; order=[]
    def fake(events,exposures,annual,risk,blocks,superblocks,params,identity,**kwargs):
        calls.append(annual)
        order.append((kwargs["mode"],kwargs["scale"]))
        return fake_model_rows(annual,kwargs["mode"],kwargs["scale"],kwargs["repetition"])
    monkeypatch.setattr(module,"fit_realization",fake)
    args=([],exposure,[],{"g":"b"},{},p,{"run_id":"test"})
    opts=dict(stack_path=path,expected_areas={"g":4},annual_reference=reference,
              residuals=[-.1,.1],checkpoint_dir=tmp_path/'checkpoints')
    rows,summary=run_sensitivity(*args,**opts)
    assert len(rows)==32 and len(calls)==6 and len(summary)==16
    assert order==[("independent",0),("independent",1),("independent",1),
                   ("block_year",0),("block_year",1),("block_year",1)]
    run_sensitivity(*args,**opts)
    assert len(calls)==6
    # 相同检查点目录必须绑定事件、风险、暴露、空间块、年度参考和面积内容。
    for changed_args,changed_opts in [
        (([dict(episode_id="new")],*args[1:]),opts),
        ((args[0],[dict(exposure[0],year=2011)],*args[2:]),opts),
        ((args[0],args[1],[dict(episode_id="a",at_risk=True)],*args[3:]),opts),
        ((args[0],args[1],args[2],{"g":"other"},*args[4:]),opts),
        (args,{**opts,"annual_reference":[dict(r,baseline_annual_mean=99.) for r in reference]}),
        (args,{**opts,"expected_areas":{"g":5}}),
    ]:
        with pytest.raises(ValueError,match="检查点身份变化"):
            run_sensitivity(*changed_args,**changed_opts)
    checkpoint=tmp_path/'checkpoints'/'independent'/'0'/'00000.json'
    from hashlib import sha256
    from workflow.freeze_m0 import json_bytes
    original=checkpoint.read_bytes();saved=json.loads(original)
    saved["rows"].pop();saved["rows_sha256"]=sha256(json_bytes(saved["rows"])).hexdigest()
    checkpoint.write_bytes(json_bytes(saved))
    with pytest.raises(ValueError,match="四条不同模型"):
        run_sensitivity(*args,**opts)
    checkpoint.write_bytes(original)
    saved=json.loads(checkpoint.read_bytes());saved["rows"][0]["estimate_original"]=42
    checkpoint.write_text(json.dumps(saved),encoding="utf-8")
    with pytest.raises(ValueError,match="检查点身份变化"):
        run_sensitivity(*args,**opts)
    wrong=[dict(r,baseline_annual_mean=99.) for r in reference]
    with pytest.raises(ValueError,match="基线年值"):
        run_sensitivity(*args,**{**opts,"annual_reference":wrong,"checkpoint_dir":tmp_path/'wrong'})
    wrong=[dict(r,vegetation_annual_mean=4.2) for r in reference]
    with pytest.raises(ValueError,match="候选年值"):
        run_sensitivity(*args,**{**opts,"annual_reference":wrong,"checkpoint_dir":tmp_path/'wrong_candidate'})
    wrong=[dict(r,vegetation_annual_mean=None,denoise_status="failed") for r in reference]
    with pytest.raises(ValueError,match="年度失败状态"):
        run_sensitivity(*args,**{**opts,"annual_reference":wrong,"checkpoint_dir":tmp_path/'wrong_status'})
    changed=[dict(exposure[0],LAI_trend=0.1)]
    with pytest.raises(ValueError,match="候选暴露"):
        run_sensitivity(args[0],changed,*args[2:],**{**opts,"checkpoint_dir":tmp_path/'wrong_exposure'})


@pytest.mark.parametrize("method",["whittaker","local_sg"])
def test_zero_perturbation_reproduces_smoothed_candidate(tmp_path,monkeypatch,method):
    """零扰动同时复现实际候选年值和事件前暴露。"""
    from src.M6.scr_denoise_lai import smooth_series
    p=load_config(DEFAULT_CONFIG)
    p["lai"]["denoise"]["method"]=method
    p["lai"]["denoise_validation"].update(perturb_scales=[0],perturb_repetitions=1)
    years=list(range(2005,2010)); slots=np.arange(30)
    stack=np.column_stack((30.+np.sin(slots/3)*5,40.+np.cos(slots/4)*3))
    fitted=np.column_stack([smooth_series(stack[:,i],p["lai"]["denoise"])[0] for i in range(2)])
    base=float(np.average(stack.mean(axis=0),weights=[1,3])*.1)
    candidate=float(np.average(fitted.mean(axis=0),weights=[1,3])*.1)
    raw=[dict(grid_id="g",year=y,block_id="b",phenology_mode="main",
              pixel_ids=json.dumps(["h26v05:3000000","h26v05:3000001"]),areas=json.dumps([1.,3.]),
              stack=json.dumps(stack.tolist()),weights=json.dumps([[[i,4]] for i in slots.tolist()]),
              active=json.dumps(slots.tolist()),annual_valid=True) for y in years]
    path=tmp_path/'stacks.parquet';pq.write_table(pa.Table.from_pylist(raw),path)
    reference=[dict(grid_id="g",year=y,vegetation_product="mcd15a3h",phenology_mode="main",annual_valid=True,
                    baseline_annual_mean=base,vegetation_annual_mean=candidate,denoise_status="passed") for y in years]
    exposures=[dict(grid_id="g",year=2010,episode_id="a",LAI_valid_years=json.dumps(years),
                    LAI_window_eligible=True,LAI_base=candidate,LAI_trend=0.,
                    exposure_complete_L=True,exposure_complete_I=True)]
    calls=[]
    def fake(*args,**kwargs):
        calls.append(args[2])
        return fake_model_rows(args[2],kwargs["mode"],kwargs["scale"],kwargs["repetition"])
    monkeypatch.setattr(module,"fit_realization",fake)
    run_sensitivity([],exposures,[],{"g":"b"},{},p,{"run_id":"test"},stack_path=path,
                    expected_areas={"g":4},annual_reference=reference,residuals=[-.1,.1],
                    checkpoint_dir=tmp_path/'checkpoints')
    assert len(calls)==2
    assert all(row["vegetation_annual_mean"]==pytest.approx(candidate) for call in calls for row in call)


def test_m6_streams_native_stack_into_parquet(tmp_path,monkeypatch):
    """真实M6前置写入器可按格点年保存完整栈，随后按登记字段读取。"""
    import src.M6.scr_prepare_vegetation as vegetation
    from src.M6.scr_prepare_native import prepare_native_inputs
    paths={}
    fixtures={"grid_manifest":[dict(grid_id="g",block_id="b")],
              "time_pentad_calendar":[dict(year=2005,pentad=1)],
              "grid_active_pentad":[dict(grid_id="g",year=2005,pentad=1,phenology_mode="main",active_flag=True)]}
    for name,rows in fixtures.items():
        paths[name]=tmp_path/(name+'.parquet');pq.write_table(pa.Table.from_pylist(rows),paths[name])
    def fake(paths,grid,bbox,calendar,active,params,report,**kwargs):
        kwargs["native_stack_sink"](dict(grid_id="g",year=2005,block_id="b",phenology_mode="main",pixel_ids='["h:1"]',
            areas='[1.0]',stack='[[20]]',weights='[[[0, 4]]]',active='[0]',annual_valid=True))
        return [dict(grid_id="g",year=2005)]
    monkeypatch.setattr(vegetation,"vegetation_years",fake)
    target=tmp_path/'stacks.parquet'
    result=prepare_native_inputs({"vegetation_grid_year":[tmp_path/'raw.hdf']},paths,load_config(DEFAULT_CONFIG),
        [102,34,115,41],lambda *args,**kwargs:None,native_stack_path=target)
    assert result["vegetation_grid_year"]==[dict(grid_id="g",year=2005)]
    saved=pq.read_table(target).to_pylist()
    assert len(saved)==1 and saved[0]["annual_valid"] and json.loads(saved[0]["stack"])==[[20]]
