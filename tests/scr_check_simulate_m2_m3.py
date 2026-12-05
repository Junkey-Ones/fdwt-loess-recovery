"""合成逐日输入经生产M2/M3的交接检查。运行：python -m pytest tests/scr_check_simulate_m2_m3.py。"""
from datetime import date, timedelta

import pytest
import numpy as np

from src.M2.scr_prepare_era5land import FLUX, STATE
from src.M7.scr_simulate_m2_m3 import (aggregate_synthetic_daily, simulate_daily_q3_chain,
                                      synthetic_daily_water_balance, synthetic_hourly_to_daily,
                                      simulate_hourly_q3_chain, simulate_hourly_native_q3_chain)
from workflow.run_module import DEFAULT_CONFIG, load_config


def test_daily_inputs_flow_through_production_aggregation_and_climatology():
    params=load_config(DEFAULT_CONFIG)
    params["clim"]["base_window"]=[2005,2005]
    params["clim"]["min_n"]=1
    params["clim"]["p95_min_nonzero_n"]=1
    start=date(2005,1,1)
    rows=[]
    for i in range(365):
        row=dict(grid_id="g",date=start+timedelta(days=i))
        row.update({name:1. for name in (*STATE,*FLUX)})
        row["runoff_mm"]=2.;row["balance_mm"]=-2.
        row["sm_0_100_mm"]=float(i+1)
        rows.append(row)
    support={"g":dict(mask_include=True,windows={2005:([(date(2005,1,1),date(2005,12,31))],False)},
                      phenology_mode="dynamic",land_cover="grassland")}
    climate,pentads,active=aggregate_synthetic_daily(rows,support,params,"era5land__era5land")
    assert len(climate)==len(pentads)==len(active)==73
    assert pentads[0]["sm_0_100_mm"]==pytest.approx(3.)
    assert pentads[0]["p_mm"]==pytest.approx(5.)
    assert pentads[0]["smp"] is not None and all(row["active_flag"] for row in active)
    with pytest.raises(ValueError,match="缺少日历记录"):
        aggregate_synthetic_daily(rows[:-1],support,params,"era5land__era5land")


def test_daily_chain_detects_drought_from_computed_percentiles():
    params=load_config(DEFAULT_CONFIG)
    params.pop("q3_vertical", None)  # 检查转向前 LAI 暴露模拟链。
    rows=[];windows={}
    for year in range(2003,2024):
        start=date(year,1,1); end=date(year+1,1,1)
        windows[year]=([(start,end-timedelta(days=1))],False)
        for i in range((end-start).days):
            row=dict(grid_id="g",date=start+timedelta(days=i))
            row.update({name:1. for name in (*STATE,*FLUX)})
            row["runoff_mm"]=2.;row["balance_mm"]=-2.
            row["sm_0_100_mm"] = 1. if year==2015 and 45<=i<65 else float(100+year-2003)
            rows.append(row)
    support={"g":dict(mask_include=True,windows=windows,phenology_mode="dynamic",land_cover="grassland")}
    params["covariates"]["core"]=[]
    vegetation=[dict(grid_id="g",year=year,vegetation_product="mcd15a3h",phenology_mode="dynamic",
                     mask_version=params["lai"]["mask_version"],qc_version=params["lai"]["qc_version"],
                     annual_valid=True,temporal_coverage=1.,spatial_coverage=1.,
                     vegetation_annual_mean=1.+.1*(year-2003),denoise_method="none",denoise_status="passed")
                for year in range(2003,2024)]
    chain=simulate_daily_q3_chain(rows,support,vegetation,{"g":{}},{"g":"b"},params,{},"era5land__era5land")
    assert any(event["year"]==2015 and event["t_s_pentad"]==10 for event in chain["events"])
    assert any(row["recovery_event"] for row in chain["risk"])
    exposure=next(row for row in chain["exposures"] if row["year"]==2015)
    assert exposure["LAI_trend"]==pytest.approx(.1) and exposure["exposure_complete_L"]
    assert len(chain["q3"]["model_fit_manifest"])==4
    assert all(row["inference_level"]=="descriptive_only" for row in chain["q3"]["model_fit_manifest"])


def test_daily_water_balance_rejects_inconsistency_and_propagates_missing():
    row=dict(p_mm=5.,et_loss_mm=1.,runoff_surface_mm=2.,runoff_subsurface_mm=1.)
    actual=synthetic_daily_water_balance(row)
    assert actual["runoff_mm"]==3. and actual["balance_mm"]==1.
    assert synthetic_daily_water_balance(dict(row,runoff_surface_mm=None))["balance_mm"] is None
    with pytest.raises(ValueError,match="不一致"):
        synthetic_daily_water_balance(dict(row,balance_mm=9.))


def test_hourly_conversion_uses_next_midnight_and_configured_layers():
    params=load_config(DEFAULT_CONFIG)
    hours=[0.,*[i/1000 for i in range(1,24)],.024,*[i/1000 for i in range(1,24)]]
    hourly={key:[.2]*48 for key in ("swvl1","swvl2","swvl3","swvl4")}
    hourly["t2m"]=[283.15]*48
    hourly.update({key:([-v for v in hours] if key in ("e","pev") else hours[:])
                   for key in ("tp","e","pev","sro","ssro")})
    midnight={key:(-.024 if key in ("e","pev") else .024) for key in ("tp","e","pev","sro","ssro")}
    rows=synthetic_hourly_to_daily("g",date(2005,1,1),hourly,midnight,params)
    assert [row["p_mm"] for row in rows]==pytest.approx([24.,24.])
    assert rows[0]["sm_0_100_mm"]==pytest.approx(200.)
    assert rows[0]["sm_deep_mm"]==pytest.approx(378.)
    assert rows[0]["t2m_c"]==pytest.approx(10.)
    assert rows[0]["balance_mm"]==pytest.approx(-48.)


def test_hourly_inputs_reach_q3_with_empty_event_sample():
    params=load_config(DEFAULT_CONFIG)
    params.pop("q3_vertical", None)
    params["clim"]["base_window"]=[2005,2005]
    params["clim"]["min_n"]=1
    n=365*24
    hourly={key:[.2]*n for key in ("swvl1","swvl2","swvl3","swvl4")}
    hourly["t2m"]=[283.15]*n
    hourly.update({key:[0.]*n for key in ("tp","e","pev","sro","ssro")})
    inputs={"g":dict(first_date=date(2005,1,1),hourly=hourly,
                     next_midnight={key:0. for key in ("tp","e","pev","sro","ssro")})}
    support={"g":dict(mask_include=True,windows={2005:([(date(2005,1,1),date(2005,12,31))],False)},
                      phenology_mode="dynamic",land_cover="grassland")}
    result=simulate_hourly_q3_chain(inputs,support,[],{"g":{}},{"g":"b"},params,{},"era5land__era5land")
    assert len(result["daily"])==365 and len(result["pentads"])==73 and result["events"]==[]
    assert len(result["q3"]["model_fit_manifest"])==4
    assert all(row["inference_level"]=="descriptive_only" for row in result["q3"]["model_fit_manifest"])
    product=np.full((92,1),30,dtype=np.uint8)
    lai=[dict(grid_id="g",year=2005,truth=product.astype(float),raw=product,
              qc=np.zeros_like(product),extra=np.zeros_like(product),areas=[1.])]
    native=simulate_hourly_native_q3_chain(inputs,support,lai,{"g":{}},{"g":"b"},params,{},"era5land__era5land")
    assert native["lai_annual_truth"]["g",2005]==pytest.approx(3.)
    assert native["vegetation"][0]["vegetation_annual_mean"]==pytest.approx(3.)
    assert native["lai_diagnostics"][0]["qa_accepted"]==92
    with pytest.raises(ValueError,match="活跃候与同一M3输出不一致"):
        simulate_hourly_native_q3_chain(inputs,support,[dict(lai[0],active_pentads=[1])],
                                        {"g":{}},{"g":"b"},params,{},"era5land__era5land")
