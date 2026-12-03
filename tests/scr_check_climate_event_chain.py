"""合成日值经 M2、M3、M4 和 M5 的联合链路测试。
作者：Codex。版本：2026-11-29。输入：人工设定的日水量和降水；输出：pytest 结果。
运行：python -m pytest tests/scr_check_climate_event_chain.py。
"""
from datetime import date

import numpy as np
import pytest

from src.M2.scr_prepare_era5land import FLUX, STATE, aggregate_pentad, pentad_calendar
from src.M3.scr_build_climatology import build_climatology
from src.M4.scr_detect_events import detect_events
from src.M5.scr_derive_outcomes import derive_outcomes
from src.M6.scr_denoise_lai import method_identity
from src.M6.scr_link_exposures import link_exposures
from src.M7.scr_route1_summary import recovery_risk
from workflow.run_module import DEFAULT_CONFIG, load_config


def test_daily_water_to_climate_event_and_precipitation_outcome():
    """真实 M2 候归并和 M3 排位应生成已知骤旱轨迹及降水结局。"""
    params = load_config(DEFAULT_CONFIG)
    first, last = params["clim"]["base_window"]
    calendar = pentad_calendar(first, last, params["time"]["pentads_per_year"],
                               params["time"]["index_base_year"])
    rows = []
    for period in calendar:
        year, pentad = period["year"], period["pentad"]
        water = 200. + 2 * (year - first)
        if year == 2015:
            water = {10: 213., 11: 209., 12: 205., 13: 201., 14: 220.}.get(pentad, water)
        rain = 50. if year == 2015 and pentad == 13 else 2.
        days = {name: np.full(period["n_days"], water if name == "sm_0_100_mm" else 100.)
                for name in STATE}
        days.update({name: np.full(period["n_days"], rain / period["n_days"] if name == "p_mm" else 0.)
                     for name in FLUX})
        values = aggregate_pentad(days, params["time"])
        rows.append({**period, **{name: value.item() for name, value in values.items()},
                     "grid_id": "g", "grid_version": "synthetic", "support_id": "own"})
    windows = {year: ([(date(year, 1, 1), date(year, 12, 31))], False)
               for year in range(first, last + 1)}
    support = {"g": {"mask_include": True, "windows": windows,
                     "phenology_mode": "dynamic", "land_cover": "grassland"}}
    climate, pentads, active = build_climatology(rows, support, params, "era5land__era5land")
    target = {row["pentad"]: row for row in pentads if row["year"] == 2015}
    assert len(climate) == 73 and len(active) == len(rows)
    assert target[10]["smp"] < 40 and target[12]["smp"] < 20
    assert target[10]["smp"] > target[11]["smp"] > target[12]["smp"] > target[13]["smp"]
    assert target[14]["smp"] > 20
    events, _ = detect_events(pentads, params)
    expected = [event for event in events if event["year"] == 2015 and event["t_s_pentad"] == 10]
    assert len(expected) == 1
    outcomes, _, _, _ = derive_outcomes(expected, pentads, params)
    assert outcomes[0]["right_censored"] is False
    assert outcomes[0]["F_R"] is True
    assert target[13]["p_mm"] == pytest.approx(50.)
    assert target[13]["p95_usable"] and target[13]["p95_mm"] < target[13]["p_mm"]
    identity = method_identity(params)
    annual = [dict(grid_id="g", year=year, vegetation_product="mcd15a3h", phenology_mode="dynamic",
                   vegetation_annual_mean=2. + .1 * (year - 2010), annual_valid=True,
                   temporal_coverage=1., spatial_coverage=1., mask_version=params["lai"]["mask_version"],
                   qc_version=params["lai"]["qc_version"], denoise_status="passed", **identity)
              for year in range(2010, 2015)]
    covariates = {"g": dict.fromkeys(params["covariates"]["core"], 1.)}
    exposures, _ = link_exposures(outcomes, pentads, annual, covariates, params, variant="main")
    assert exposures[0]["LAI_base"] == pytest.approx(2.2)
    assert exposures[0]["LAI_trend"] == pytest.approx(.1)
    assert exposures[0]["LAI_n_valid_years"] == 5
    assert 0 <= exposures[0]["deep_SM_pre4_percentile"] <= 100
    risk = recovery_risk(outcomes, pentads, params)
    assert [row["recovery_event"] for row in risk if row["at_risk"]] == [True]
