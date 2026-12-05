"""共同样本降噪对照仅复用原事件与后验拟合器。
作者：Codex。版本：2026-11-28。输入：合成事件；输出：pytest结果。
运行：python -m pytest tests/scr_check_denoise_comparison.py。
"""
from copy import deepcopy
import json
import pytest
import numpy as np
import src.M7.scr_denoise_comparison as module
from workflow.run_module import DEFAULT_CONFIG,load_config
from workflow.run_downstream import arrow_table


def test_isolation_audits_all_events_including_non_lai_common_samples():
    p=load_config(DEFAULT_CONFIG)
    events=[dict(episode_id="a",grid_id="g",year=2008,route1_FR_eligible=True,F_R=True),
            dict(episode_id="b",grid_id="h",year=2008,route1_FR_eligible=False,F_R=None)]
    baseline=[dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,deep_SM_pre4_percentile=30.,
                   exposure_complete_L=True,exposure_complete_D=True,exposure_complete_I=True,denoise_method="none"),
              dict(episode_id="b",grid_id="h",year=2008,LAI_base=None,LAI_trend=None,deep_SM_pre4_percentile=50.,
                   exposure_complete_L=False,exposure_complete_D=True,exposure_complete_I=False,denoise_method="none")]
    candidate=[dict(row,denoise_method="whittaker") for row in baseline]
    candidate[0].update(LAI_base=1.1,LAI_trend=.2)
    risk=[dict(episode_id="a"),dict(episode_id="b")]
    audit=module.audit_lai_isolation(events,baseline,candidate,risk,p)
    assert {r["check_id"]:r["n_event"] for r in audit}=={
        "q1_shared_event_risk":2,"q2_shared_event_outcome":1,"q3_deep_complete":2,"q3_deep_fr_complete":1}
    candidate[1]["deep_SM_pre4_percentile"]=51.
    with pytest.raises(ValueError,match="非LAI字段不一致"):
        module.audit_lai_isolation(events,baseline,candidate,risk,p)
    candidate[1]["deep_SM_pre4_percentile"]=50.
    with pytest.raises(ValueError,match="一一对应"):
        module.audit_lai_isolation(events,baseline,candidate[:1],risk,p)
    with pytest.raises(ValueError,match="未知事件"):
        module.audit_lai_isolation(events,baseline,candidate,[{"episode_id":"unknown"}],p)
    schema=load_config(DEFAULT_CONFIG.parent/'schema_registry.yaml')["tables"]["route1_denoise_isolation"]
    assert arrow_table("isolation",audit,schema).num_rows==4


def test_common_sample_and_baseline_fixed_scale(monkeypatch):
    calls=[]
    def fit(events, exposures, risk, blocks, superblocks, params, identity, **kwargs):
        calls.append((deepcopy(events),deepcopy(exposures),deepcopy(risk),kwargs))
        scale=2 if exposures[0]["LAI_trend"]==1 else 4
        manifest=[dict(analysis_id="q3_fr_L",n_event=len(events),n_exposure=1,n_block=1,n_year=1,
                       bootstrap_success=2,bootstrap_requested=2,inference_level="sensitivity_interval"),
                  dict(analysis_id="q3_recovery_risk_I",n_event=len(events),n_exposure=1,n_block=1,n_year=1,
                       bootstrap_success=2,bootstrap_requested=2,inference_level="sensitivity_interval")]
        coef=[dict(analysis_id="q3_fr_L",term="LAI_trend",estimate=scale,ci_low=0,ci_high=2*scale,
                   scale="link",standardization=f"mean=0;sd={scale}")]
        marginal=[dict(analysis_id="q3_fr_L",LAI_reference="mean",deep_reference="P50",LAI_reference_value=1.),
                  dict(analysis_id="q3_fr_L",LAI_reference="plus_1sd",deep_reference="P50",probability_difference=.1,
                       LAI_reference_value=1.+scale,deep_reference_value=50.),
                  dict(analysis_id="q3_recovery_risk_I",LAI_reference="plus_1sd",deep_reference="P50",
                       risk_difference=.2,scale="cumulative_recovery")]
        fixed=[]
        if kwargs.get("fixed_lai_reference"):
            start,end=kwargs["fixed_lai_reference"]["q3_fr_L"]
            fixed=[dict(analysis_id="q3_fr_L",deep_reference="P50",deep_reference_value=50.,
                        lai_reference_start=start,lai_reference_end=end,estimate=.08)]
        return dict(model_fit_manifest=manifest,model_result=coef,model_marginal=marginal,fixed_lai_marginal=fixed)
    monkeypatch.setattr(module,"fit_route1_models",fit)
    common=dict(grid_id="g",year=2008,LAI_base=1.,LAI_exposure_cluster="g:2008",deep_SM_pre4_percentile=50.,
                exposure_complete_L=True,exposure_complete_I=True)
    baseline=[dict(common,episode_id="a",LAI_trend=1),dict(common,episode_id="b",LAI_trend=1)]
    candidate=[dict(common,episode_id="a",LAI_trend=2),dict(common,episode_id="b",LAI_trend=2,exposure_complete_I=False)]
    events=[dict(episode_id="a",land_cover="grass"),dict(episode_id="b",land_cover="forest")]
    risk=[dict(episode_id="a"),dict(episode_id="b")]
    result,summary=module.compare(events,baseline,candidate,risk,{"g":"b"},{},load_config(DEFAULT_CONFIG),{})
    assert summary["n_event"]==2 and all(len(c[0])==2 and len(c[2])==2 for c in calls)
    assert summary["n_event_common_L"]==2 and summary["n_event_common_I"]==1
    assert all([r["exposure_complete_I"] for r in c[1]]==[True,False] for c in calls)
    assert all(c[3]["exploratory"] and c[3]["selection"]=="q3_lai" for c in calls)
    assert [r["estimate"] for r in result if r["quantity"]=="original_unit"]==[1,1]
    assert [r["estimate"] for r in result if r["quantity"]=="fixed_baseline_scale"]==[2,2]
    assert {r["comparison"] for r in result if r["quantity"]=="marginal"}=={"baseline","candidate"}
    assert {r["scale"] for r in result if r["quantity"]=="marginal" and r["analysis_id"]=="q3_recovery_risk_I"}=={"cumulative_recovery_difference"}
    assert {r["scale"] for r in result if r["quantity"]=="marginal" and r["analysis_id"]=="q3_fr_L"}=={"probability_difference"}
    references={r["comparison"]:(r["lai_reference_start"],r["lai_reference_end"],r["deep_reference_value"])
                for r in result if r["quantity"]=="marginal" and r["analysis_id"]=="q3_fr_L"}
    assert references=={"baseline":(1.,3.,50.),"candidate":(1.,5.,50.)}
    fixed=[r for r in result if r["quantity"]=="fixed_lai_marginal"]
    assert len(fixed)==1 and fixed[0]["comparison"]=="candidate"
    assert (fixed[0]["lai_reference_start"],fixed[0]["lai_reference_end"],fixed[0]["estimate"])==(1.,3.,.08)
    assert fixed[0]["ci_low"] is None and fixed[0]["ci_high"] is None
    difference=next(r for r in result if r["quantity"]=="fixed_lai_difference")
    assert difference["estimate"]==pytest.approx(.08-.1) and difference["ci_low"] is None
    assert fixed[0]["inference_level"]==difference["inference_level"]=="point_estimate"
    schema=load_config(DEFAULT_CONFIG.parent/'schema_registry.yaml')["tables"]["route1_denoise_comparison"]
    assert arrow_table("comparison",result,schema).num_rows==len(result)


def test_interaction_joint_sample_requires_lai_joint_sample():
    row=dict(episode_id="a",grid_id="g",year=2008,exposure_complete_L=False,exposure_complete_I=True)
    with pytest.raises(ValueError,match="必须属于LAI模型"):
        module.compare([dict(episode_id="a")],[row],[row],[],{"g":"b"},{},load_config(DEFAULT_CONFIG),{})


def test_fixed_marginal_uses_supplied_standardized_lai_levels():
    from src.M7.scr_fit_route1_models import margins
    names=["intercept","LAI_trend","deep_SM_pre4_percentile","LAI_trend_x_deep"]
    x=np.array([[1.,0.,0.,0.]])
    beta=np.array([0.,1.,0.,.5])
    result=margins(names,x,beta,"logit",None,[1.],exposure_levels=(-1.,2.))
    expected=lambda value:1/(1+np.exp(-1.5*value))
    assert result[0,2]==pytest.approx(expected(2.)-expected(-1.))


def test_leave_block_out_requests_point_only(monkeypatch):
    calls=[]
    def fake(events,baseline,candidate,risk,blocks,superblocks,params,identity,report=None,*,point_only=False):
        calls.append((point_only,{event["episode_id"] for event in events}))
        manifest=dict(analysis_id="q3_fr_L",n_event=len(events),n_block=1,convergence_status="fitted",
                      inference_level="point_estimate",bootstrap_requested=None)
        row=dict(comparison="baseline",analysis_id="q3_fr_L",quantity="coefficient",term="LAI_trend",estimate=.2)
        return [row,{**row,"quantity":"original_unit","estimate":.1},
                {**row,"quantity":"fixed_baseline_scale","estimate":.3}],{"model_manifest":{"baseline":[manifest]}}
    monkeypatch.setattr(module,"compare",fake)
    events=[dict(episode_id="a",grid_id="g1"),dict(episode_id="b",grid_id="g2")]
    exposures=[dict(episode_id="a"),dict(episode_id="b")]
    result=module.leave_block_out(events,exposures,exposures,[],{"g1":"b1","g2":"b2"},{},{},{})
    assert calls==[(True,{"b"}),(True,{"a"})]
    assert len(result)==2 and all(row["estimate"]==.2 and row["bootstrap_requested"] is None for row in result)
    assert all(row["estimate_original"]==.1 and row["estimate_leave_baseline_scale"]==.3 for row in result)


def test_duplicate_event_is_rejected():
    with pytest.raises(ValueError,match="重复事件"):
        module.compare([], [{"episode_id":"a"},{"episode_id":"a"}], [], [], {}, {}, {}, {})


@pytest.mark.parametrize("field,value",[("deep_SM_pre4_percentile",41.),("grid_id","other"),
                                        ("LAI_valid_years","[2004, 2005]"),("pentad_sin",.8)])
def test_common_sample_rejects_unrelated_changes(field,value):
    p=load_config(DEFAULT_CONFIG)
    row=dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,
             LAI_exposure_cluster="g:2008",LAI_valid_years="[2003, 2004]",deep_SM_pre4_percentile=40.,
             pentad_sin=.2,exposure_complete_L=True,exposure_complete_I=True)
    with pytest.raises(ValueError,match="非LAI变量不一致"):
        module.compare([dict(episode_id="a")],[row],[dict(row,**{field:value})],[],{"g":"b"},{},p,{})


def test_common_sample_rejects_different_actual_model_support(monkeypatch):
    p=load_config(DEFAULT_CONFIG)
    row=dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,
             LAI_exposure_cluster="g:2008",deep_SM_pre4_percentile=50.,exposure_complete_L=True,exposure_complete_I=True)
    calls=[]
    def fit(*args,**kwargs):
        calls.append(1)
        return dict(model_fit_manifest=[dict(analysis_id="q3_fr_L",n_event=len(calls))],model_result=[],model_marginal=[])
    monkeypatch.setattr(module,"fit_route1_models",fit)
    with pytest.raises(ValueError,match="模型支撑不一致"):
        module.compare([dict(episode_id="a")],[row],[dict(row,LAI_trend=.2)],[],{"g":"b"},{},p,{})


def test_common_sample_reports_failed_model_without_coefficients(monkeypatch):
    p=load_config(DEFAULT_CONFIG)
    row=dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,
             LAI_exposure_cluster="g:2008",exposure_complete_L=True,exposure_complete_I=False)
    def fit(*args,**kwargs):
        return dict(model_fit_manifest=[dict(analysis_id="q3_fr_L",n_event=1,
                    convergence_status="not_attempted",inference_level="descriptive_only")],
                    model_result=[],model_marginal=[])
    monkeypatch.setattr(module,"fit_route1_models",fit)
    result,_=module.compare([dict(episode_id="a")],[row],[row],[],{"g":"b"},{},p,{})
    assert len(result)==2 and {r["comparison"] for r in result}=={"baseline","candidate"}
    assert all(r["quantity"]=="model_status" and r["convergence_status"]=="not_attempted" for r in result)


def test_common_sample_rejects_outcome_shadowed_by_both_exposures():
    p=load_config(DEFAULT_CONFIG)
    row=dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,F_R=False,deep_SM_pre4_percentile=50.,
             LAI_exposure_cluster="g:2008",exposure_complete_L=True,exposure_complete_I=True)
    with pytest.raises(ValueError,match="事件字段不一致"):
        module.compare([dict(episode_id="a",F_R=True)],[row],[row],[],{"g":"b"},{},p,{})


def test_common_sample_requires_actual_grid_year_cluster():
    p=load_config(DEFAULT_CONFIG)
    row=dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,
             LAI_exposure_cluster=None,exposure_complete_L=True,exposure_complete_I=True)
    with pytest.raises(ValueError,match="格点×年份暴露簇"):
        module.compare([dict(episode_id="a")],[row],[row],[],{"g":"b"},{},p,{})


@pytest.mark.parametrize("field,value",[("LAI_base",float("nan")),("LAI_trend",None),
                                        ("deep_SM_pre4_percentile",float("nan"))])
def test_complete_flags_cannot_hide_invalid_model_exposures(field,value):
    p=load_config(DEFAULT_CONFIG)
    row=dict(episode_id="a",grid_id="g",year=2008,LAI_base=1.,LAI_trend=.1,
             LAI_exposure_cluster="g:2008",deep_SM_pre4_percentile=50.,
             exposure_complete_L=True,exposure_complete_I=True)
    broken=dict(row,**{field:value})
    # 深层水属于不变字段，两边同时异常时仍须拒绝。
    with pytest.raises(ValueError,match="暴露不一致|缺少有效深层水"):
        module.compare([dict(episode_id="a")],[broken],[broken],[],{"g":"b"},{},p,{})


def test_actual_q3_fitter_runs_on_shared_synthetic_events():
    """复用实际logit/cloglog及发布门，核对两组结果来源和样本一致。"""
    p=load_config(DEFAULT_CONFIG)
    p.pop("q3_vertical", None)  # 测试历史 LAI 共同样本模型。
    p["covariates"]["core"] = []
    p["block"]["bootstrap_n"] = 3
    rng=np.random.default_rng(729)
    events=[]; baseline=[]; candidate=[]; risk=[]; blocks={}
    for block in range(24):
        grid=f"g{block}";blocks[grid]=f"b{block}"
        for year in range(2008,2020):
            key=f"{grid}:{year}"
            trend=float(rng.normal());deep=float(rng.normal());base=float(rng.normal())
            fr=bool(rng.random()<.5)
            events.append(dict(episode_id=key,grid_id=grid,year=year,land_cover="grass",
                product="test",definition_id="main",support_id="own",route1_FR_eligible=True,
                F_R=fr,F_R_subtype="pre",route1_A_eligible=True))
            exposed=dict(episode_id=key,grid_id=grid,year=year,LAI_trend=trend,LAI_base=base,
                deep_SM_pre4_percentile=deep,LAI_exposure_cluster=key,
                exposure_complete_L=True,exposure_complete_D=True,exposure_complete_I=True)
            baseline.append(exposed)
            candidate.append(dict(exposed,LAI_trend=trend+.02*np.sin(block+year)))
            t=int(rng.integers(1,13)); recovered=bool(rng.random()<.7)
            for step in range(1,t+1):
                risk.append(dict(episode_id=key,at_risk=True,followup_pentad=step,
                                 recovery_event=recovered and step==t))
    # 深层水缺失只影响 I 模型，不能删掉 L 模型仍可计算的事件。
    for table in (baseline,candidate):
        for row in table[:3]:
            row.update(deep_SM_pre4_percentile=None,exposure_complete_D=False,exposure_complete_I=False)
    for event in events[:3]:
        event["land_cover"]="forest"
    result,summary=module.compare(events,baseline,candidate,risk,blocks,{},p,{})
    assert summary["n_event"]==len(events)
    assert summary["n_event_common_I"]==len(events)-3
    assert {r["comparison"] for r in result}=={"baseline","candidate"}
    assert all(r["analysis_role"] in {"posthoc_exploratory_common_sample","posthoc_fixed_lai_point_only"} for r in result)
    assert any(r["quantity"]=="fixed_lai_marginal" and r["estimate"] is not None for r in result)
    from src.M7.scr_fit_route1_models import fit_route1_models
    point=fit_route1_models(events,baseline,risk,blocks,{},p,{},selection="q3_lai",exploratory=True,point_only=True,point_marginals=True)
    expected={(r["analysis_id"],r["term"]):r["estimate"] for r in result
              if r["comparison"]=="baseline" and r["quantity"]=="coefficient" and r["estimate"] is not None}
    actual={(r["analysis_id"],r["term"]):r["estimate"] for r in point["model_result"] if r.get("estimate") is not None}
    assert actual.keys()==expected.keys()
    assert all(actual[key]==pytest.approx(expected[key]) for key in actual)
    assert all(row.get("bootstrap_requested") is None for row in point["model_fit_manifest"])
    expected_margins={(r["analysis_id"],r["reference_level"]):r["estimate"] for r in result
                      if r["comparison"]=="baseline" and r["quantity"]=="marginal"}
    actual_margins={(r["analysis_id"],r["deep_reference"]):(r["probability_difference"]
                    if r["probability_difference"] is not None else r["risk_difference"]) for r in point["model_marginal"]}
    assert actual_margins.keys()==expected_margins.keys() and actual_margins
    assert all(actual_margins[key]==pytest.approx(expected_margins[key]) for key in actual_margins)
    for label in ("baseline","candidate"):
        manifests=summary["model_manifest"][label]
        assert len(manifests)==4
        assert all(r["n_event"]==len(events)-(3 if r["analysis_id"].endswith("_I") else 0) for r in manifests)
        for manifest in manifests:
            covers=json.loads(manifest["land_cover_counts"])
            assert sum(covers.values())==manifest["n_event"]
            assert covers.get("forest",0)==(0 if manifest["analysis_id"].endswith("_I") else 3)
        assert any(r["convergence_status"]=="fitted" for r in manifests)
    for row in result:
        if row["land_cover_counts"] is not None:
            assert sum(json.loads(row["land_cover_counts"]).values())==row["n_event"]
