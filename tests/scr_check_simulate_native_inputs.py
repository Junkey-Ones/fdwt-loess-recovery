"""合成原生LAI、实际M4/M5和M6连接的部分链路验证。
作者：Codex。版本：2026-11-29。输入：冻结模板和合成范围；输出：pytest结果。
运行：python -m pytest tests/scr_check_simulate_native_inputs.py。
"""
from collections import defaultdict
import pytest
import numpy as np
from workflow.run_module import DEFAULT_CONFIG,load_config
from src.M7.scr_simulate_native_inputs import simulate_native_inputs,synthetic_quality_product
from src.M5.scr_derive_outcomes import sen_slope


def settings():
    params=load_config(DEFAULT_CONFIG);params["covariates"]["core"]=[]
    params.pop("q3_vertical", None)  # 本组测试针对历史 LAI 原生模拟。
    params["lai"]["calibration"].update(block_count=4,event_years=[2008,2010],events_per_cluster=2,
        synthetic_pixel_area_weights=[1.,2.,1.],synthetic_pixel_baseline_sd=1.,
        synthetic_active_start_pentad=5,synthetic_active_end_range=[60,73],
        synthetic_covariate_ranges={},synthetic_water_range_mm=[50.,250.])
    return params


def test_quality_product_repeat_shared_flags_and_invalid_parameters():
    params=settings();cfg=params["lai"]["calibration"]["synthetic_quality_v6"]
    observed=np.full((92,3),30.5);observed[0,0]=np.nan
    first=synthetic_quality_product(observed,params,"null_clean",1,"g",2005)
    second=synthetic_quality_product(observed,params,"null_clean",1,"g",2005)
    assert all(np.array_equal(a,b) for a,b in zip(first,second))
    assert first[0][0,0]==255 and first[0][0,1]==30
    cfg["shared_slot_probabilities"]={"aerosol":1.,"saturated":0.,"rejected":0.}
    _,qc,extra=synthetic_quality_product(observed,params,"null_clean",1,"g",2005)
    assert np.all(qc==0) and np.all(extra==8)
    cfg["pixel_probabilities"]["rejected"]=2.
    with pytest.raises(ValueError,match="概率"):
        synthetic_quality_product(observed,params,"null_clean",1,"g",2005)


def test_quality_v6_runs_chain_and_audits_product_denominators():
    from src.M7.scr_denoise_calibration import fit_replicate,validate_replicate_rows
    params=settings();params["lai"]["calibration"]["simulation_version"]="native_m6_quality_v6"
    params["block"]["bootstrap_n"]=2
    first=simulate_native_inputs("null_random_noise",2,params)
    assert first==simulate_native_inputs("null_random_noise",2,params)
    _,exposures,_,_,_,diagnostics=first
    assert all(row["qa_total"]==92*3 and row["qa_accepted"]+row["qa_rejected"]==row["qa_total"] for row in diagnostics)
    assert any(row["qa_rejected"]>0 for row in diagnostics)
    assert all(exposures[i]["LAI_trend"]==exposures[i+1]["LAI_trend"] for i in range(0,len(exposures),2))
    rows=fit_replicate("null_random_noise",2,params,{})
    assert validate_replicate_rows(rows,"null_random_noise",2,params)==rows
    assert all(row["qa_total"]==len(diagnostics)*92*3 and row["qa_rejected"]>0 for row in rows)
    rows[0]["qa_rejected"]+=1
    with pytest.raises(ValueError,match="分母不闭合"):
        validate_replicate_rows(rows,"null_random_noise",2,params)


@pytest.mark.parametrize("scenario",["null_clean","interaction_spatiotemporal"])
def test_partial_native_chain_preserves_truth_clusters_and_censoring(scenario):
    params=settings()
    first=simulate_native_inputs(scenario,3,params)
    assert first==simulate_native_inputs(scenario,3,params)
    events,exposures,risk,blocks,truth,diagnostics=first
    assert len(events)==4*3*2 and len(blocks)==4 and len(diagnostics)==4*7
    assert all(0<=row["deep_SM_pre4_percentile"]<=100 for row in exposures)
    grouped=defaultdict(list)
    for row in exposures:grouped[row["LAI_exposure_cluster"]].append(row)
    assert all(len(rows)==2 and rows[0]["LAI_trend"]==rows[1]["LAI_trend"] for rows in grouped.values())
    assert all(row["F_R"] is None and not row["route1_FR_eligible"] for row in events if row["right_censored"])
    assert len({row["active_window"] for row in events})>1
    assert all(row["active_window"]==row["simulation_active_end"]-row["simulation_active_start"]+1 for row in events)
    assert any(row["censor_missing"] for row in risk)
    if scenario=="null_clean":assert all(value==0 for value in truth.values())
    else:assert truth["q3_fr_L"] is None and truth["q3_fr_I"]>0


def test_clean_observations_match_annual_truth_and_production_covariates():
    params=settings()
    params["covariates"]["core"] = load_config(DEFAULT_CONFIG)["covariates"]["core"]
    params["lai"]["calibration"]["synthetic_covariate_ranges"] = {
        "annual_p_mean_mm": [200.,700.], "apr_sep_t2m_mean_c": [0.,25.],
        "sand_0_30": [15.,80.], "clay_0_30": [5.,45.],
        "elevation_m": [500.,2500.], "slope_deg": [0.,25.],
    }
    events,exposures,_,_,_,diagnostics=simulate_native_inputs("null_clean",4,params)
    annual={(row["grid_id"],row["year"]):row["true_annual"] for row in diagnostics}
    assert all(row["status"]=="passed" for row in diagnostics)
    for event,exposure in zip(events,exposures):
        years=range(event["year"]-5,event["year"])
        values=[(year,annual[event["grid_id"],year]) for year in years]
        assert exposure["LAI_base"]==pytest.approx(sum(value for _,value in values)/5)
        assert exposure["LAI_trend"]==pytest.approx(sen_slope(values))
        for name in params["covariates"]["core"]:
            assert exposure.get(name) is not None
        assert exposure["active_window_length_L"]==event["active_window"]


def test_registered_simulation_design_fits_with_production_covariates():
    from src.M7.scr_denoise_calibration import fit_replicate
    params=load_config(DEFAULT_CONFIG)
    params.pop("q3_vertical", None)
    params["block"]["bootstrap_n"]=2
    rows=fit_replicate("null_clean",0,params,{})
    assert len(rows)==4
    assert all(row["convergence_status"] not in {"not_attempted","rank_deficient"} for row in rows)
    assert all(row["annual_requested"]==1200 and row["annual_failure_details"]=="[]" for row in rows)
