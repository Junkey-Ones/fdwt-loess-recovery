"""合成深层水参考与真实M6百分位连接的测试。
作者：Codex。版本：2026-11-29。输入：合成候序列；输出：pytest结果。
运行：python -m pytest tests/scr_check_simulate_deep_reference.py。
"""
import pytest
from workflow.run_module import DEFAULT_CONFIG,load_config
from src.M6.scr_link_exposures import link_exposures
from src.M7.scr_simulate_deep_reference import synthetic_deep_reference,synthetic_grid_water
from src.M7.scr_simulate_m6_water import simulated_water_series


def test_synthetic_deep_percentile_matches_actual_m6_link():
    params=load_config(DEFAULT_CONFIG);params["covariates"]["core"]=[]
    first,last=params["clim"]["base_window"];settings=params["clim"]
    reference={}
    for slot in (10,40):
        values=synthetic_deep_reference("g",slot,"null_clean",0,params["random"]["seed"],first,last,
            50.,250.,settings["gringorten_a"],settings["gringorten_b"],settings["normal_p_eps"])
        reference[slot]={year:(water,percentile) for year,water,percentile in values}
        assert all(0<=percentile<=100 for _,_,percentile in values)
    full=synthetic_grid_water(["g"],[40,10],"null_clean",0,params,[50.,250.])
    assert full==synthetic_grid_water(["g","g"],[10,40],"null_clean",0,params,[50.,250.])
    assert all(full["g",year,slot]==reference[slot][year] for slot in (10,40) for year in range(first,last+1))
    vegetation=[dict(grid_id="g",year=year,vegetation_product="mcd15a3h",phenology_mode="dynamic",
        vegetation_annual_mean=float(year-2000),annual_valid=True,temporal_coverage=.8,spatial_coverage=.8,
        mask_version=params["lai"]["mask_version"],qc_version=params["lai"]["qc_version"]) for year in range(2005,2010)]
    events=[dict(episode_id=str(slot),product="simulation",grid_id="g",year=2010,support_id="own",
        t_s=(2010-params["time"]["index_base_year"])*73+slot,t_s_pentad=slot,phenology_mode="dynamic",
        land_cover="grassland",active_window=50) for slot in (10,40)]
    rows,produced=simulated_water_series(events,params,"null_clean",0,[50.,250.])
    assert produced==full and len(rows)==(last-first+1)*73
    exposures,_=link_exposures(events,rows,vegetation,{},params)
    for event,exposure in zip(events,exposures):
        water,percentile=reference[event["t_s_pentad"]][2010]
        assert exposure["deep_SM_pre4"]==pytest.approx(water)
        assert exposure["deep_SM_pre4_percentile"]==pytest.approx(percentile)
    assert exposures[0]["LAI_exposure_cluster"]==exposures[1]["LAI_exposure_cluster"]
    assert exposures[0]["LAI_trend"]==exposures[1]["LAI_trend"]


def test_synthetic_water_rejects_overlapping_event_windows():
    params=load_config(DEFAULT_CONFIG);year=2010;base=params["time"]["index_base_year"]
    events=[dict(grid_id="g",year=year,product="simulation",support_id="own",t_s_pentad=slot,
                 t_s=(year-base)*73+slot) for slot in (10,12)]
    with pytest.raises(ValueError,match="窗口重叠"):
        simulated_water_series(events,params,"null_clean",0,[50.,250.])
