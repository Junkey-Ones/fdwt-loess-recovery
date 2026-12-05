"""小时零关联生成器与M2—M7接口的合成检查。"""
import json
import numpy as np
import pytest

from src.M7.scr_simulate_hourly_null import hourly_null_inputs, correlated_rain, audit_planned_processes, prolonged_probability, summarize_process_mapping
from src.M7.scr_simulate_m2_m3 import simulate_hourly_native_q3_chain
from src.M7.scr_denoise_calibration import fit_replicate, validate_replicate_rows, run_calibration
from workflow.run_module import DEFAULT_CONFIG, load_config


def test_hourly_null_generator_is_reproducible_and_connects_to_chain():
    params=load_config(DEFAULT_CONFIG)
    params.pop("q3_vertical", None)  # 小时模拟评估历史 LAI Q3 模型。
    params["lai"]["calibration"]["block_count"]=1
    params["time"]["year_end"]=2004
    params["clim"]["base_window"]=[2003,2004]
    params["clim"]["min_n"]=1
    first=next(hourly_null_inputs(params,"null_random_noise",0))
    second=next(hourly_null_inputs(params,"null_random_noise",0))
    assert np.array_equal(first["hourly"]["hourly"]["swvl1"],second["hourly"]["hourly"]["swvl1"],equal_nan=True)
    assert np.array_equal(first["lai_records"][0]["raw"],second["lai_records"][0]["raw"])
    grid=first["grid_id"]
    result=simulate_hourly_native_q3_chain({grid:first["hourly"]},{grid:first["support"]},first["lai_records"],
        {grid:first["covariates"]},{grid:first["block_id"]},params,{},"era5land__era5land")
    assert len(result["daily"])==731 and len(result["vegetation"])==2
    assert len(result["q3"]["model_fit_manifest"])==4


def test_hourly_null_calibration_retains_models_and_quality_denominator():
    params=load_config(DEFAULT_CONFIG)
    params.pop("q3_vertical", None)
    params["lai"]["calibration"]["simulation_version"]="hourly_null_v7"
    params["lai"]["calibration"]["block_count"]=2
    params["lai"]["calibration"]["hourly_null_v7"]["m1_file_roundtrip"]=True
    params["time"]["year_end"]=2004
    params["clim"]["base_window"]=[2003,2004]
    params["clim"]["min_n"]=1
    rows=fit_replicate("null_clean",0,params,{})
    validate_replicate_rows(rows,"null_clean",0,params)
    assert len(rows)==4 and all(row["truth"]==0. and row["annual_requested"]==4 for row in rows)
    assert all("n_event" in row and "support_gate" in row and "conservative_epv" in row for row in rows)
    assert all(row["qa_total"]==row["qa_accepted"] and row["qa_rejected"]==0 for row in rows)
    assert all(row["m1_files_checked"]==146 for row in rows)
    assert all(row["n_planned_process"]==8 for row in rows)
    assert all(row["n_planned_process"]==row["n_interval_matched"]+row["n_interval_ambiguous"]+row["n_interval_unmatched"] for row in rows)


def test_hourly_null_formal_and_other_scenarios_are_blocked(tmp_path):
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["calibration"]["simulation_version"]="hourly_null_v7"
    with pytest.raises(ValueError,match="仅支持技术试验"):
        run_calibration(params,{},tmp_path,mode="formal")
    with pytest.raises(ValueError,match="仅支持已登记的零关联"):
        run_calibration(params,{},tmp_path,mode="pilot")


def test_hourly_null_rejects_invalid_input_parameters():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["calibration"]["hourly_null_v7"]["missing_censor_fraction"]=1.1
    with pytest.raises(ValueError,match="概率无效"):
        next(hourly_null_inputs(params,"null_clean",0))
    params["lai"]["calibration"]["hourly_null_v7"]["missing_censor_fraction"]=.25
    params["lai"]["calibration"]["hourly_null_v7"]["soil_drought_m3_m3"]=[-.1,.1]
    with pytest.raises(ValueError,match="土壤体积含水量范围无效"):
        next(hourly_null_inputs(params,"null_clean",0))


def test_null_stress_scenarios_include_missing_outliers_and_rare_forest():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["calibration"]["block_count"]=2
    params["time"]["year_end"]=2003
    params["clim"]["base_window"]=[2003,2003]
    missing=next(hourly_null_inputs(params,"null_seasonal_missing",0))
    assert np.any(missing["lai_records"][0]["raw"]==255)
    outlier=next(hourly_null_inputs(params,"null_isolated_low",0))
    assert np.any(outlier["lai_records"][0]["raw"].astype(float)<outlier["lai_records"][0]["truth"]-10)
    forest=list(hourly_null_inputs(params,"null_rare_forest",0))
    assert [row["support"]["land_cover"] for row in forest]==["forest","grassland"]
    params["lai"]["calibration"]["synthetic_quality_v6"]["shared_slot_probabilities"]={"aerosol":0.,"saturated":0.,"rejected":1.}
    noise=next(hourly_null_inputs(params,"null_random_noise",0))["lai_records"][0]
    quality=next(hourly_null_inputs(params,"null_quality_flags",0))["lai_records"][0]
    assert np.all(noise["qc"]==0) and np.all(noise["extra"]==0)
    assert np.all(quality["qc"]==1)


def test_correlated_rain_preserves_registered_latent_components():
    from scipy.stats import gamma, norm
    noise=np.array([-.5,0.,.5])
    rain=correlated_rain(noise,1.,-1.,.16,.09,1.5,2.)
    latent=norm.ppf(gamma.cdf(rain,1.5,scale=2.))
    assert latent==pytest.approx(np.sqrt(.16)-np.sqrt(.09)+np.sqrt(.75)*noise)


def test_planned_interval_audit_reports_ambiguous_and_unmatched():
    plans=[dict(grid_id="g",year=2003,start_pentad=10,end_pentad=13),
           dict(grid_id="g",year=2003,start_pentad=30,end_pentad=33),
           dict(grid_id="g",year=2003,start_pentad=50,end_pentad=53)]
    events=[dict(episode_id="a",grid_id="g",year=2003,t_s_pentad=10),
            dict(episode_id="b",grid_id="g",year=2003,t_s_pentad=30),
            dict(episode_id="c",grid_id="g",year=2003,t_s_pentad=31),
            dict(episode_id="d",grid_id="g",year=2003,t_s_pentad=60)]
    assert audit_planned_processes(plans,events)==dict(n_planned_process=3,n_interval_matched=1,
        n_interval_ambiguous=1,n_interval_unmatched=1,n_unmatched_event=3)


def test_mapping_keeps_missing_censor_unknown_and_administrative_nonrecovery():
    plans=[dict(grid_id="g",year=2003,start_pentad=start,end_pentad=start+2) for start in (10,30,50)]
    events=[dict(episode_id=ident,grid_id="g",year=2003,t_s_pentad=start) for ident,start in zip("abc",(10,30,50))]
    risk=[dict(episode_id="a",at_risk=True,recovery_event=True,censor_administrative=False,censor_reason=None),
          dict(episode_id="b",at_risk=True,recovery_event=False,censor_administrative=True,censor_reason="administrative"),
          dict(episode_id="c",at_risk=False,recovery_event=False,censor_administrative=False,censor_reason="missing")]
    _,details=audit_planned_processes(plans,events,risk=risk,include_details=True)
    assert [row["risk_recovered_in_window"] for row in details]==[True,False,None]
    assert [row["risk_followup_pentads"] for row in details]==[1,1,0]
    assert details[2]["risk_censor_reason"]=="missing"


def test_mapping_compares_true_and_observed_lai_using_same_years():
    plan=[dict(grid_id="g",year=2008,start_pentad=10,end_pentad=13)]
    event=[dict(episode_id="a",grid_id="g",year=2008,t_s_pentad=10)]
    exposure=[dict(episode_id="a",LAI_valid_years="[2003, 2005, 2007]",LAI_trend=.4)]
    truth={("g",2003):1.,("g",2005):2.,("g",2007):3.}
    _,details=audit_planned_processes(plan,event,exposure,annual_truth=truth,include_details=True)
    assert details[0]["true_lai_reference_base"]==pytest.approx(2.)
    assert details[0]["true_lai_reference_trend"]==pytest.approx(.5)
    assert details[0]["observed_lai_trend"]==pytest.approx(.4)


def test_nonzero_duration_generator_keeps_q3_truth_unknown(monkeypatch):
    from src.M7.scr_denoise_calibration import summarize
    params=load_config(DEFAULT_CONFIG)
    params.pop("q3_vertical", None)
    params["lai"]["calibration"].update(simulation_version="hourly_null_v7",block_count=1)
    params["time"]["year_end"]=2003
    params["clim"]["base_window"]=[2003,2003]
    params["clim"]["min_n"]=1
    scenario="latent_duration_main_exploratory"
    assert prolonged_probability(1.,.2,params,scenario)>prolonged_probability(-1.,.2,params,scenario)
    rows=fit_replicate(scenario,0,params,{})
    import src.M7.scr_fit_route1_models as fitting
    def forbidden(*args,**kwargs):
        raise AssertionError("续读检查不应重复拟合生成机制")
    monkeypatch.setattr(fitting,"fit_coefficients",forbidden)
    validate_replicate_rows(rows,scenario,0,params)
    assert all(row["truth"] is None for row in rows)
    mapping=json.loads(rows[0]["process_mapping_details"])
    assert sum(row["process_mapping_details"] is not None for row in rows)==1
    assert next(row for row in rows if row["process_mapping_details"] is not None)["analysis_id"]=="q3_recovery_risk_L"
    assert len(mapping)==2 and all("prolonged_probability" in row and "observed_lai_trend" in row for row in mapping)
    assert rows[0]["n_long_planned"]+rows[0]["n_short_planned"]==2
    assert all(row["coverage_gate"]=="not_applicable" and row["bias"] is None for row in summarize(rows,params))


def test_process_mapping_summary_retains_unmatched_and_paired_denominators():
    details=[dict(long_generated=True,match_status="unique_interval",observed_lai_trend=.4,true_lai_reference_trend=.5,latent_lai_trend=.1,pre_deep_m3_m3=.2,risk_recovered_in_window=None,risk_followup_pentads=3,observed_FR=None),
             dict(long_generated=True,match_status="unmatched_interval",observed_lai_trend=None,true_lai_reference_trend=None,latent_lai_trend=.1,pre_deep_m3_m3=.2),
             dict(long_generated=False,match_status="unique_interval",observed_lai_trend=.7,true_lai_reference_trend=.5,latent_lai_trend=.1,pre_deep_m3_m3=.2,risk_recovered_in_window=True,risk_followup_pentads=2,observed_FR=False)]
    row=summarize_process_mapping(details,load_config(DEFAULT_CONFIG))
    assert (row["n_long_planned"],row["n_long_matched"],row["n_short_planned"],row["n_short_matched"])==(2,1,1,1)
    assert row["n_paired_lai_trend"]==2 and row["paired_lai_trend_bias"]==pytest.approx(.05)
    assert row["paired_lai_trend_rmse"]==pytest.approx((.025)**.5)
    outcome=json.loads(row["process_outcome_summary"])
    assert outcome["long"]["risk"]["censored"]==1 and outcome["long"]["fr"]["unknown"]==1
    assert outcome["short"]["risk"]["recovered"]==1 and outcome["short"]["fr"]["negative"]==1
    assert row["generation_logit_all_status"]=="rank_deficient" and row["generation_logit_all_lai"] is None
