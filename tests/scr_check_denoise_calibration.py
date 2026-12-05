"""Q3噪声及右删失模拟的真值、共享暴露和失败分母测试。
作者：Codex。版本：2026-11-28。输入：登记参数和合成场景；输出：pytest结果。
运行：python -m pytest tests/scr_check_denoise_calibration.py。
"""
from copy import deepcopy
import pytest
from workflow.run_module import load_config,DEFAULT_CONFIG
from src.M7.scr_denoise_calibration import simulate,fit_replicate,summarize,run_calibration,validate_replicate_rows


def parameters():
    p=load_config(DEFAULT_CONFIG)
    p.pop("q3_vertical", None)  # 本组测试针对转向前的 LAI 及交互模型。
    p["lai"]["calibration"].update(block_count=12,event_years=[2008,2013],events_per_cluster=2)
    p["covariates"]["core"] = []
    p["block"]["bootstrap_n"] = 2
    return p


def test_simulated_exposures_share_cluster_and_repeat():
    p=parameters()
    first=simulate("null_clean",0,p)
    assert first==simulate("null_clean",0,p)
    events,exposures,risk,blocks,truth=first
    assert len(events)==12*6*2 and len(blocks)==12
    assert all(0<=row["deep_SM_pre4_percentile"]<=100 for row in exposures)
    assert all(exposures[i]["LAI_trend"]==exposures[i+1]["LAI_trend"] for i in range(0,len(exposures),2))
    assert all(v==0 for v in truth.values())
    assert any(not r["recovery_event"] for r in risk)


def test_censored_events_do_not_receive_known_precipitation_outcomes():
    p=parameters()
    p["lai"]["calibration"]["censor_fraction"]=1.
    events,_,risk,_,_=simulate("null_clean",0,p)
    grouped={}
    for row in risk:grouped.setdefault(row["episode_id"],[]).append(row)
    censored=[event for event in events if event["right_censored"]]
    assert censored
    for event in censored:
        assert event["F_R"] is None and event["F_R_subtype"] is None
        assert not event["route1_A_eligible"] and not event["route1_FR_eligible"]
        assert not any(r["recovery_event"] for r in grouped[event["episode_id"]])
    for event in events:
        if not event["right_censored"]:
            assert isinstance(event["F_R"],bool) and event["route1_FR_eligible"]
            assert any(r["recovery_event"] for r in grouped[event["episode_id"]])
    p["lai"]["calibration"]["censor_fraction"]=0.
    events,_,risk,_,_=simulate("null_clean",0,p)
    assert all(not event["right_censored"] and isinstance(event["F_R"],bool) for event in events)
    # 未发生12候内恢复是风险行政截尾，不自动等同缺测右删失。
    assert any(not row["recovery_event"] and row["followup_pentad"]==p["route1"]["recovery_risk_h"] for row in risk)


def test_real_fitter_repetition_and_interaction_truth():
    p=parameters()
    rows=fit_replicate("interaction_spatiotemporal",0,p,{})
    assert len(rows)==4
    assert validate_replicate_rows(rows,"interaction_spatiotemporal",0,p)==rows
    assert all(r["truth"] is None for r in rows if r["analysis_id"].endswith("_L"))
    assert all(r["truth"]>0 for r in rows if r["analysis_id"].endswith("_I"))
    assert {r["bootstrap_requested"] for r in rows} <= {None,2}
    import json
    for row in rows:
        if row["analysis_id"].endswith("_I"):
            entries=json.loads(row["marginal_calibration"])
            assert len(entries)==3
            assert all(entry["truth"] is not None for entry in entries)


def test_failed_intervals_count_against_coverage():
    p=parameters()
    rows=[dict(scenario="null_clean",repetition=0,analysis_id="q3_fr_L",truth=0.,estimate=0.,ci_low=-1.,ci_high=1.),
          dict(scenario="null_clean",repetition=1,analysis_id="q3_fr_L",truth=0.,estimate=None,ci_low=None,ci_high=None)]
    summary=next(row for row in summarize(rows,p) if row["analysis_id"]=="q3_fr_L")
    assert summary["n_replicates"]==2 and summary["n_interval"]==1 and summary["coverage"]==pytest.approx(.5)
    assert summary["coverage_gate"]=="pilot_only"


def test_fit_rate_includes_unknown_truth_and_failed_fits():
    p=parameters()
    rows=[dict(scenario="interaction", analysis_id="q3_fr_L", repetition=i, truth=None,
               estimate=None, ci_low=None, ci_high=None, inference_level=level)
          for i,level in enumerate(("formal", "point_estimate", "descriptive_only", "descriptive_only"))]
    row=summarize(rows,p)[0]
    assert row["n_truth"]==0 and row["n_replicates"]==4 and row["n_fitted"]==2
    assert row["fit_rate"]==pytest.approx(.5) and row["fit_rate_mcse"]==pytest.approx(.25)
    assert row["bias"] is None and row["coverage"] is None


def test_rmse_monte_carlo_error_uses_available_estimates():
    p=parameters()
    rows=[dict(scenario="additive_random_noise",analysis_id="q3_fr_L",truth=0.,estimate=value,
               ci_low=None,ci_high=None) for value in (1.,3.,None)]
    result=summarize(rows,p)[0]
    assert result["n_point"]==2 and result["rmse"]==pytest.approx(5**.5)
    assert result["rmse_mcse"]==pytest.approx((32**.5)/(2*(5**.5)*(2**.5)))


def test_family_failure_counts_as_conservative_rejection():
    p=parameters()
    rows=[]
    for rep in (0,1):
        for i in range(4):
            rows.append(dict(scenario="null_clean",analysis_id=f"m{i}",repetition=rep,truth=0.,
                estimate=0.,ci_low=-1.,ci_high=1.,p_holm=None if rep==1 and i==0 else .8))
    family=next(r for r in summarize(rows,p) if r["analysis_id"]=="q3_family")
    assert family["fwer_conservative"]==pytest.approx(.5) and family["n_inference_failed"]==1


def test_formal_conditional_metrics_cannot_claim_end_to_end_acceptance():
    p=parameters()
    n=p["lai"]["denoise_validation"]["formal_repetitions"]
    rows=[dict(scenario="null_clean",analysis_id=f"m{i}",repetition=rep,truth=0.,
               estimate=0.,ci_low=-1.,ci_high=1.,p_holm=.8)
          for rep in range(n) for i in range(4)]
    summary=summarize(rows,p,mode="formal")
    assert all(r["end_to_end_gate"]=="not_evaluated" for r in summary)
    assert all(r.get("coverage_gate")!="passed" and r.get("fwer_gate")!="passed" for r in summary)
    assert any(r.get("coverage_gate")=="conditional_passed" for r in summary)
    assert any(r.get("fwer_gate")=="conditional_passed" for r in summary)


def test_support_reasons_follow_reached_gate():
    from src.M7.scr_denoise_calibration import support_failure_reasons
    p=parameters()
    status=dict(support_gate="insufficient_support",n_event=20,n_eff=5,n_resampling_block=3,
                n_outcome=2,n_nonoutcome=18,convergence_status="not_attempted",conservative_epv=None)
    assert support_failure_reasons(status,p)==["min_n","min_n_eff","min_blocks","min_event_per_arm"]
    status.update(n_event=100,n_eff=50,n_resampling_block=20,n_outcome=50,n_nonoutcome=50,conservative_epv=1)
    assert support_failure_reasons(status,p)==["epv_min"]
    status.update(convergence_status="constant_exposure",conservative_epv=None)
    assert support_failure_reasons(status,p)==["constant_exposure"]
    status.update(support_gate="passed")
    assert support_failure_reasons(status,p)==[]


def test_pilot_checkpoint_resume_and_identity_guard(tmp_path,monkeypatch):
    import json
    import src.M7.scr_denoise_calibration as module
    bad=parameters();bad["lai"]["calibration"]["scenarios"]=["null_typo"]
    bad["block"]["bootstrap_n"]=bad["lai"]["denoise_validation"]["bootstrap_n"]
    with pytest.raises(ValueError,match="未实现"):
        run_calibration(bad,{"run_id":"bad"},tmp_path/"bad",mode="pilot")
    p=parameters();p["block"]["bootstrap_n"]=500
    p["lai"]["calibration"]["scenarios"]=["null_clean"]
    calls=[]
    def fake(scenario,repetition,params,identity):
        calls.append(repetition)
        return [dict(scenario=scenario,repetition=repetition,analysis_id=analysis,truth=0.,estimate=0.,
                     simulation_version=params["lai"]["calibration"]["simulation_version"],
                     ci_low=-1.,ci_high=1.,p_holm=.8,inference_level="formal",convergence_status="fitted",
                     n_event=100,n_exposure=100,n_block=20,n_resampling_block=20,n_year=10,n_outcome=50,n_nonoutcome=50,
                     n_total_event=100,n_right_censored=0,n_missing_censored=0,n_fr_unknown=0,
                     n_planned_process=None,n_interval_matched=None,n_interval_ambiguous=None,
                     n_interval_unmatched=None,n_unmatched_event=None,process_mapping_details=None,
                     n_long_planned=None,n_long_matched=None,n_short_planned=None,n_short_matched=None,
                     n_paired_lai_trend=None,paired_lai_trend_bias=None,paired_lai_trend_rmse=None,process_outcome_summary=None,
                     generation_logit_all_status=None,generation_logit_all_lai=None,generation_logit_all_interaction=None,
                     generation_logit_matched_status=None,generation_logit_matched_lai=None,generation_logit_matched_interaction=None,
                     n_eff=20.,conservative_epv=10.,support_gate="passed",support_failure_reasons="[]",
                     bootstrap_success=500,bootstrap_requested=500,bootstrap_failure_counts="{}",
                     annual_requested=1,annual_failure_details="[]",m1_files_checked=None) for analysis in
                ("q3_recovery_risk_L","q3_recovery_risk_I","q3_fr_L","q3_fr_I")]
    monkeypatch.setattr(module,"fit_replicate",fake)
    first,summary=run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")
    assert len(first)==400 and len(calls)==100
    assert all(r["n_timed_repetitions"]==100 and r["compute_elapsed_seconds"]>=0 for r in summary)
    assert all(r.get("coverage_gate")!="passed" and r.get("fwer_gate")!="passed" for r in summary)
    second,resumed_summary=run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")
    assert first==second and len(calls)==100
    assert [(r["n_timed_repetitions"],r["compute_elapsed_seconds"]) for r in summary]==[(r["n_timed_repetitions"],r["compute_elapsed_seconds"]) for r in resumed_summary]
    with pytest.raises(ValueError,match="检查点身份不符"):
        run_calibration(p,{"run_id":"two"},tmp_path,mode="pilot")
    p["lai"]["calibration"]["simulation_version"]="native_m6_quality_v6"
    with pytest.raises(ValueError,match="检查点身份不符"):
        run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")
    p["lai"]["calibration"]["simulation_version"]="native_m6_partial_v5"
    path=tmp_path/'pilot'/'null_clean'/'00000.json'
    # 即使错误检查点具有自洽哈希，缺少模型也不能丢失失败分母。
    from hashlib import sha256
    from workflow.freeze_m0 import json_bytes
    original=path.read_bytes();saved=json.loads(original)
    saved["rows"].pop();saved["rows_sha256"]=sha256(json_bytes(saved["rows"])).hexdigest()
    path.write_bytes(json_bytes(saved))
    with pytest.raises(ValueError,match="四条模型记录"):
        run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")
    saved=json.loads(original);saved["rows"][0]["bootstrap_success"]=499
    saved["rows_sha256"]=sha256(json_bytes(saved["rows"])).hexdigest();path.write_bytes(json_bytes(saved))
    with pytest.raises(ValueError,match="分母不闭合"):
        run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")
    saved=json.loads(original);saved["rows"][0]["annual_requested"]=2
    saved["rows_sha256"]=sha256(json_bytes(saved["rows"])).hexdigest();path.write_bytes(json_bytes(saved))
    with pytest.raises(ValueError,match="年度失败分母不一致"):
        run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")
    path.write_bytes(original)
    saved=json.loads(path.read_bytes());saved["rows"][0]["estimate"]=42.
    path.write_text(json.dumps(saved),encoding="utf-8")
    with pytest.raises(ValueError,match="结果哈希不符"):
        run_calibration(p,{"run_id":"one"},tmp_path,mode="pilot")


def test_conditional_marginal_and_unavailable_reference_denominator():
    import json
    from math import exp
    from src.M7.scr_simulate_native_inputs import conditional_marginal_truth
    model=dict(lai_center=0.,lai_scale=2.,deep_center=0.,deep_scale=10.,beta=.4,interaction=.2,
               fr_intercept=-1.,recovery_intercept=-2.,horizon=3)
    eta=.4+.2
    fr=1/(1+exp(-(-1+eta)))-1/(1+exp(1))
    risk=(1-exp(-3*exp(-2+eta)))-(1-exp(-3*exp(-2)))
    assert conditional_marginal_truth(model,"q3_fr_I",0.,2.,10.)==pytest.approx(fr)
    assert conditional_marginal_truth(model,"q3_recovery_risk_I",0.,2.,10.)==pytest.approx(risk)
    p=parameters()
    entry=dict(reference="P25",truth=fr,estimate=fr,ci_low=fr-.1,ci_high=fr+.1)
    rows=[dict(scenario="additive_random_noise",repetition=i,analysis_id="q3_fr_I",truth=0.,
               estimate=0.,ci_low=-1.,ci_high=1.,marginal_calibration=json.dumps([entry]) if i==0 else None)
          for i in range(2)]
    result=next(r for r in summarize(rows,p) if r["analysis_id"]=="q3_fr_I__marginal_P25")
    assert (result["n_replicates"],result["n_truth"],result["n_truth_unavailable"])==(2,1,1)
    assert result["coverage"]==1 and result["coverage_conservative"]==.5
    assert result["coverage_gate"]=="not_evaluated"
    unavailable=next(r for r in summarize(rows,p) if r["analysis_id"]=="q3_fr_I__marginal_P50")
    assert unavailable["n_truth"]==0 and unavailable["coverage_conservative"] is None
    assert unavailable["coverage_gate"]=="not_evaluated"
