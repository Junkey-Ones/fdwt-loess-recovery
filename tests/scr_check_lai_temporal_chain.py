"""合成原生槽位经年度合成和事件前暴露的时间边界验证。
作者：Codex。版本：2026-11-29。输入：合成年度序列；输出：pytest结果。
运行：python -m pytest tests/scr_check_lai_temporal_chain.py。
"""
import numpy as np
import pytest
from src.M2.scr_prepare_era5land import pentad_calendar
from src.M6.scr_denoise_lai import method_identity,smooth_series
from src.M6.scr_link_exposures import link_exposures
from src.M6.scr_prepare_vegetation import composite_weights,native_year
from workflow.run_module import DEFAULT_CONFIG,load_config


@pytest.mark.parametrize("method",["none","whittaker","local_sg"])
@pytest.mark.parametrize("variant",["main","lai_four_of_five"])
def test_raw_future_perturbation_cannot_enter_event_history(method,variant):
    """按年处理原生槽位后修改事件年与未来年，不改变已定义的历史暴露。"""
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise"]["method"]=method
    cfg=params["lai"]["denoise"]
    identity=method_identity(params)
    def make_annual(perturb_future):
        annual=[]
        for year in range(2003,2010):
            calendar=pentad_calendar(year,year,73,params["time"]["index_base_year"])
            length=((calendar[-1]["end_date"]-calendar[0]["start_date"]).days+4)//4
            raw=25.+(year-2003)+5*np.sin(np.arange(length)*2*np.pi/length)
            if perturb_future and year>=2008:
                raw[:]=99.
            raw[25]=255
            fitted,audit=smooth_series(raw,cfg)
            assert audit["n_failed"]==0 and np.isnan(fitted[25])
            total,_,count,_=native_year(fitted[:,None],composite_weights(year,calendar),list(range(73)))
            value=float(total[0]/count[0]*params["lai"]["scale_factor"])
            annual.append(dict(grid_id="g",year=year,vegetation_product="mcd15a3h",phenology_mode="dynamic",
                vegetation_annual_mean=value,annual_valid=True,temporal_coverage=.95,spatial_coverage=1.,
                mask_version=params["lai"]["mask_version"],qc_version=params["lai"]["qc_version"],
                denoise_status="passed",**identity))
        return annual
    event=dict(episode_id="e",grid_id="g",year=2008,product="p",support_id="own",t_s=10,
               t_s_pentad=10,phenology_mode="dynamic",land_cover="grass",active_window=40)
    rows=[dict(product_combo="p",grid_id="g",support_id="own",t_abs=i,year=2008,pentad=i,
               sm_0_100_mm=100.,sm_deep_mm=200.) for i in range(1,20)]
    covariates={"g":dict.fromkeys(params["covariates"]["core"],1.)}
    first,_=link_exposures([event],rows,make_annual(False),covariates,params,variant=variant)
    second,_=link_exposures([event],rows,make_annual(True),covariates,params,variant=variant)
    assert first[0]["LAI_n_valid_years"]==5
    assert (first[0]["LAI_base"],first[0]["LAI_trend"],first[0]["LAI_valid_years"])==(
        second[0]["LAI_base"],second[0]["LAI_trend"],second[0]["LAI_valid_years"])
