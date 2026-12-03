"""合成LAI年度值遵循生产候历和原始覆盖的测试。
作者：Codex。版本：2026-11-29。输入：合成原生槽位；输出：pytest结果。
运行：python -m pytest tests/scr_check_simulate_lai_observation.py。
"""
import numpy as np
import pytest
from workflow.run_module import load_config,DEFAULT_CONFIG
from src.M7.scr_simulate_lai_observation import simulated_native_year,simulated_native_grid_year,simulated_native_product_year,simulated_vegetation_rows


def test_product_quality_flags_and_field_validation():
    params=load_config(DEFAULT_CONFIG)
    truth=np.full((92,3),30.)
    raw=truth.astype(np.uint8);qc=np.zeros_like(raw);extra=np.zeros_like(raw)
    raw[0,0]=255;qc[1,0]=255;extra[2,0]=255
    extra[3,0]=8;qc[4,0]=32
    params["lai"]["qc_version"]="aerosol_allowed"
    allowed=simulated_native_product_year(truth,raw,qc,extra,[1.,1.,1.],2005,params)
    assert allowed["qa_rejected"]==3 and allowed["qa_total"]==276
    params["lai"]["qc_version"]="best_only"
    strict=simulated_native_product_year(truth,raw,qc,extra,[1.,1.,1.],2005,params)
    assert strict["qa_rejected"]==5
    with pytest.raises(ValueError,match="uint8"):
        simulated_native_product_year(truth,raw.astype(float),qc,extra,[1.,1.,1.],2005,params)
    with pytest.raises(ValueError,match="uint8"):
        simulated_native_product_year(truth,raw,qc[:,:2],extra,[1.,1.,1.],2005,params)
    params["lai"]["qc_version"]="unknown"
    with pytest.raises(ValueError,match="质量规则"):
        simulated_native_product_year(truth,raw,qc,extra,[1.,1.,1.],2005,params)


def test_product_flags_flow_to_m6_exposure_and_cannot_mix_inputs():
    from src.M6.scr_link_exposures import link_exposures
    from src.M7.scr_simulate_m6_water import simulated_water_series
    params=load_config(DEFAULT_CONFIG);params["covariates"]["core"]=[]
    params["lai"]["qc_version"]="aerosol_allowed"
    records=[]
    for year in range(2005,2010):
        truth=np.full((92,1),30.+year-2005)
        raw=truth.astype(np.uint8);qc=np.zeros_like(raw);extra=np.zeros_like(raw)
        if year==2007:qc[:]=255
        records.append(dict(grid_id="g",year=year,truth=truth,raw=raw,qc=qc,extra=extra,areas=[1.]))
    vegetation,_,audit=simulated_vegetation_rows(records,params)
    assert audit[2]["qa_rejected"]==92 and not vegetation[2]["annual_valid"]
    year=2010;slot=10;base=params["time"]["index_base_year"]
    event=dict(episode_id="e",grid_id="g",year=year,product="simulation",support_id="own",
        t_s=(year-base)*73+slot,t_s_pentad=slot,phenology_mode="dynamic",land_cover="grassland",active_window=50)
    series,_=simulated_water_series([event],params,"null_clean",0,[50.,250.])
    main,_=link_exposures([event],series,vegetation,{},params,variant="main")
    four,_=link_exposures([event],series,vegetation,{},params,variant="lai_four_of_five")
    assert main[0]["LAI_n_valid_years"]==4 and main[0]["LAI_trend"] is None
    assert four[0]["LAI_trend"]==pytest.approx(.1)
    records[0]["observed"]=records[0]["truth"]
    with pytest.raises(ValueError,match="混用"):
        simulated_vegetation_rows(records,params)


@pytest.mark.parametrize("year",[2003,2004])
@pytest.mark.parametrize("method",["none","whittaker","local_sg"])
def test_synthetic_native_year_uses_original_coverage(year,method):
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise"]["method"]=method
    truth=np.full(92,30.)
    observed=truth.copy();observed[30]=np.nan
    result=simulated_native_year(truth,observed,year,params)
    assert result["status"]=="passed"
    assert result["true_annual"]==pytest.approx(3.)
    assert result["observed_annual"]==pytest.approx(3.)
    assert 0.7<result["temporal_coverage"]<1.
    observed[:]=np.nan;observed[[20,21,22]]=30.
    failed=simulated_native_year(truth,observed,year,params)
    assert failed["status"]=="original_coverage_failed" and failed["observed_annual"] is None


def test_short_observed_segment_is_not_silently_reconstructed():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise"]["method"]="whittaker"
    truth=np.full(92,30.)
    observed=truth.copy();observed[4:12]=np.nan
    result=simulated_native_year(truth,observed,2004,params)
    assert result["temporal_coverage"]>=params["lai"]["annual_time_cover_min"]
    assert result["status"]=="denoise_failed" and result["n_failed"]==4


def test_real_year_slot_count_is_required():
    params=load_config(DEFAULT_CONFIG)
    with pytest.raises(ValueError,match="槽位"):
        simulated_native_year(np.full(91,30.),np.full(91,30.),2004,params)


def test_synthetic_grid_accepts_explicit_m3_active_pentads():
    params=load_config(DEFAULT_CONFIG)
    truth=np.full((92,1),20.);truth[40:]=60.
    early=simulated_native_grid_year(truth,truth,[1.],2005,params,active_pentads=list(range(10)))
    late=simulated_native_grid_year(truth,truth,[1.],2005,params,active_pentads=list(range(50,60)))
    assert early["observed_annual"]==pytest.approx(2.) and late["observed_annual"]==pytest.approx(6.)
    with pytest.raises(ValueError,match="活跃候"):
        simulated_native_grid_year(truth,truth,[1.],2005,params,active_pentads=[3,3])


def test_synthetic_grid_uses_native_area_denominator_and_no_gap_credit():
    params=load_config(DEFAULT_CONFIG)
    truth=np.column_stack((np.full(92,20.),np.full(92,60.)))
    observed=truth.copy();observed[:,1]=np.nan
    result=simulated_native_grid_year(truth,observed,[3.,1.],2005,params)
    assert result["true_annual"]==pytest.approx(3.)
    assert result["observed_annual"]==pytest.approx(2.)
    assert result["spatial_coverage"]==pytest.approx(.75) and result["temporal_coverage"]==pytest.approx(1.)
    rejected=simulated_native_grid_year(truth,observed,[1.,3.],2005,params)
    assert rejected["spatial_coverage"]==pytest.approx(.25)
    assert rejected["status"]=="original_coverage_failed" and rejected["observed_annual"] is None


def test_synthetic_grid_keeps_production_pixel_failure_rule():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise"]["method"]="whittaker"
    truth=np.full((92,2),30.);observed=truth.copy()
    observed[:,1]=np.nan;observed[[1,2],1]=30.
    result=simulated_native_grid_year(truth,observed,[3.,1.],2005,params)
    assert result["spatial_coverage"]==pytest.approx(.75)
    assert result["status"]=="denoise_failed" and result["n_failed_pixels"]==1


def test_synthetic_native_years_feed_real_m6_without_failure_fallback():
    from src.M6.scr_link_exposures import link_exposures
    from src.M7.scr_simulate_m6_water import simulated_water_series
    params=load_config(DEFAULT_CONFIG);params["covariates"]["core"]=[]
    params["lai"]["denoise"]["method"]="whittaker"
    records=[]
    for year in range(2005,2010):
        truth=np.full((92,1),30.+year-2005);observed=truth.copy()
        if year==2005:observed[4:12,0]=np.nan
        records.append(dict(grid_id="g",year=year,truth=truth,observed=observed,areas=[1.]))
    vegetation,truth,diagnostics=simulated_vegetation_rows(records,params)
    assert len(truth)==5 and diagnostics[0]["status"]=="denoise_failed"
    assert vegetation[0]["annual_valid"] and vegetation[0]["denoise_status"]=="failed"
    year=2010;slot=10;base=params["time"]["index_base_year"]
    event=dict(episode_id="e",grid_id="g",year=year,product="simulation",support_id="own",
        t_s=(year-base)*73+slot,t_s_pentad=slot,phenology_mode="dynamic",land_cover="grassland",active_window=50)
    series,_=simulated_water_series([event],params,"null_clean",0,[50.,250.])
    exposures,_=link_exposures([event],series,vegetation,{},params,variant="lai_four_of_five")
    assert exposures[0]["LAI_n_valid_years"]==5 and exposures[0]["LAI_window_eligible"]
    assert exposures[0]["LAI_base"] is None and exposures[0]["LAI_trend"] is None
    assert exposures[0]["LAI_missing_reason"]=="有效年内降噪失败"
