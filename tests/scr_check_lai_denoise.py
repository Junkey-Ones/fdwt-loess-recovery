"""LAI降噪的观测资格、真实趋势、缺口和浮点合成验收。
作者：Codex。版本：2026-11-27。输入合成年度序列；输出pytest结果。
运行：python -m pytest tests/scr_check_lai_denoise.py。
"""
from copy import deepcopy
import numpy as np
import pytest
from workflow.run_module import load_config, DEFAULT_CONFIG
from src.M6.scr_denoise_lai import smooth_series, method_identity
from src.M6.scr_prepare_vegetation import native_year


@pytest.mark.parametrize("method",["none","whittaker","local_sg"])
def test_linear_signal_and_missing_support(method):
    cfg=load_config(DEFAULT_CONFIG)["lai"]["denoise"]
    cfg["method"]=method
    y=np.arange(25,dtype=float)+20
    y[10]=255
    result,audit=smooth_series(y,cfg)
    assert np.isnan(result[10])
    np.testing.assert_allclose(result[np.arange(25)!=10],(np.arange(25)+20)[np.arange(25)!=10],atol=1e-9)
    assert audit["n_failed"]==0


def test_gap_cuts_information_and_short_segment_fails():
    cfg=load_config(DEFAULT_CONFIG)["lai"]["denoise"]
    cfg["method"]="whittaker"
    a=np.r_[np.arange(10)+10,np.full(6,255),np.arange(10)+50]
    b=a.copy();b[16:]=90
    first,_=smooth_series(a,cfg);second,_=smooth_series(b,cfg)
    np.testing.assert_array_equal(first[:10],second[:10])
    short,audit=smooth_series(np.array([1.,2.,3.,255.]),cfg)
    assert np.isnan(short).all() and audit["n_failed"]==3
    assert audit["n_failed_short"]==3 and audit["n_failed_rank"]==0 and audit["n_failed_numerical"]==0


def test_missing_slot_prediction_is_not_counted_as_observation_clipping():
    cfg=load_config(DEFAULT_CONFIG)["lai"]["denoise"]
    cfg.update(method="local_sg",sg_window=9,min_segment_observations=3,max_gap_slots=2)
    values=np.array([10.,90.,np.nan,np.nan,10.])
    predicted,audit=smooth_series(values,cfg,predict_missing=True)
    assert predicted[2]==100.  # 缺测位置的多项式预测越界后被裁剪。
    assert audit["n_observed"]==3 and audit["n_clipped"]==0


def test_failure_reason_counts_preserve_all_observed_failures(monkeypatch):
    cfg=load_config(DEFAULT_CONFIG)["lai"]["denoise"]
    cfg["method"]="local_sg"
    values=np.full(17,255.);values[[0,4,8,12,16]]=25.
    _,audit=smooth_series(values,cfg)
    assert audit["n_failed"]==5 and audit["n_failed_rank"]==5 and audit["n_failed_short"]==0
    cfg["method"]="whittaker"
    def fail(*args,**kwargs):raise np.linalg.LinAlgError("synthetic failure")
    monkeypatch.setattr("src.M6.scr_denoise_lai.solveh_banded",fail)
    _,audit=smooth_series(np.arange(6,dtype=float)+20,cfg)
    assert audit["n_failed"]==6 and audit["n_failed_numerical"]==6
    assert audit["n_failed"]==audit["n_failed_short"]+audit["n_failed_rank"]+audit["n_failed_numerical"]


def test_local_rank_computation_failure_is_audited(monkeypatch):
    cfg=load_config(DEFAULT_CONFIG)["lai"]["denoise"]
    cfg["method"]="local_sg"
    def fail(*args,**kwargs):raise np.linalg.LinAlgError("synthetic SVD failure")
    monkeypatch.setattr(np.linalg,"matrix_rank",fail)
    result,audit=smooth_series(np.arange(6,dtype=float)+20,cfg)
    assert np.isnan(result).all()
    assert audit["n_failed"]==6 and audit["n_failed_numerical"]==6


def test_float_composite_not_truncated():
    stack=np.array([[10.5],[20.25]])
    values,days,counts,_=native_year(stack,[[(0,2),(1,3)]],[0])
    assert values[0]==pytest.approx((10.5*2+20.25*3)/5)
    assert days[0]==5 and counts[0]==1


def test_exposure_stability_uses_event_phenology_mode():
    import json
    from src.M6.scr_exposure_stability import exposure_stability
    params=load_config(DEFAULT_CONFIG); years=list(range(2003,2008))
    annual=[dict(grid_id="g",year=year,vegetation_product="mcd15a3h",annual_valid=True,
                 phenology_mode=mode,vegetation_annual_mean=slope*(year-2003),
                 mask_version=params["lai"]["mask_version"],qc_version=params["lai"]["qc_version"],
                 temporal_coverage=.9,spatial_coverage=.9,denoise_status="passed")
            for year in years for mode,slope in (("dynamic",1.),("fixed_season",-2.))]
    exposures=[dict(episode_id="a",grid_id="g",year=2008,LAI_trend=1.,LAI_valid_years=json.dumps(years))]
    events=[dict(episode_id="a",phenology_mode="dynamic")]
    result=exposure_stability(annual,exposures,events,params)
    assert len(result)==5 and all(r["phenology_mode"]=="dynamic" and r["leave_one_trend"]==1. for r in result)


def test_method_identity_and_unregistered_parameter():
    params=load_config(DEFAULT_CONFIG)
    old=method_identity(params)
    params["lai"]["denoise"]["method"]="whittaker"
    assert method_identity(params)["denoise_params_hash"]!=old["denoise_params_hash"]
    params["lai"]["denoise"]["whittaker_lambda"]=3
    with pytest.raises(ValueError):method_identity(params)


@pytest.mark.parametrize("field,value",[("whittaker_candidates",[1,-1]),("whittaker_candidates",[1,float("nan")]),
    ("sg_candidates",[5,6]),("sg_candidates",[5,5]),("max_gap_slots",-1)])
def test_validation_rejects_invalid_candidate_sets_even_with_none(field,value):
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["enabled"]=True
    params["lai"]["denoise"][field]=value
    with pytest.raises(ValueError):method_identity(params)


def test_phenology_future_support_is_reported_not_removed():
    import json
    from src.M6.scr_exposure_stability import phenology_support_audit
    params=load_config(DEFAULT_CONFIG)
    exposure=[dict(episode_id="e",grid_id="g",year=2008,LAI_window_eligible=True,
                   LAI_valid_years=json.dumps([2003,2004,2005,2006,2007]))]
    events=[dict(episode_id="e",phenology_mode="dynamic")]
    phenology=[dict(grid_id="g",year=year,phenology_mode="dynamic",phenology_qc_status="passed",
                    phenology_fallback=year in (2005,2006,2007)) for year in range(2003,2013)]
    result=phenology_support_audit(exposure,events,phenology,params)[0]
    assert result["n_fallback_years"]==3 and result["n_valid_phenology_event_or_later"]==5
    assert result["fallback_may_use_later_phenology"] and result["threshold_may_use_later_phenology"]
    assert result["landcover_mask_may_use_later_years"]
def test_exposure_loss_strata_count_events_and_unique_clusters():
    from src.M6.scr_exposure_stability import exposure_loss_by_stratum
    base=dict(grid_id="g",year=2008,land_cover="grass",LAI_in_exposure_period=True,
              LAI_window_eligible=True,exposure_complete_L=True,denoise_status="passed")
    baseline=[dict(base,episode_id="a"),dict(base,episode_id="b"),
              dict(base,episode_id="d",exposure_complete_L=False),
              dict(base,episode_id="c",year=2007,LAI_in_exposure_period=False)]
    candidate=[dict(row,exposure_complete_L=False,denoise_status="unavailable") if row["episode_id"]=="b" else dict(row) for row in baseline]
    rows=exposure_loss_by_stratum(baseline,candidate,{"g":"b"})
    row=next(item for item in rows if item["year"]==2008)
    assert (row["n_event"],row["n_window_clusters"],row["n_baseline_complete_L"],
            row["n_candidate_complete_L"],row["n_candidate_clusters"],row["n_lost_after_denoise"])==(3,1,2,1,1,1)
    assert (row["n_baseline_lai_computable"],row["n_candidate_lai_computable"],
            row["n_baseline_covariate_excluded"],row["n_candidate_covariate_excluded"])==(3,2,1,1)
    assert next(item for item in rows if item["year"]==2007)["n_in_period"]==0

