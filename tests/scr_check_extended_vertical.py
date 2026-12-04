"""小型逐候序列覆盖 M8 双起点、通量缺失、冻结表写入及 M9 配对。"""
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.M5.scr_vertical_state import derive_vertical_state
from src.M6.scr_vertical_cohort import build_vertical_cohort
from src.M7.scr_vertical_estimates import estimate_vertical, vertical_sample_flow
from src.M9.scr_paired_vertical import paired_estimates
from workflow.run_downstream import compute_module, write_table
from workflow.run_module import DEFAULT_CONFIG, load_config


def test_extended_vertical_handoff(tmp_path):
    params = load_config(DEFAULT_CONFIG)
    params["covariates"]["climate_years"] = [2003, 2003]
    schema = load_config(DEFAULT_CONFIG.with_name("schema_registry.yaml"))["tables"]
    combo = params["products"]["main"]
    events, states, rows = [], [], []
    for grid, minimum, last in (("a", 10, 73), ("b", 69, 76)):
        event = dict(episode_id=grid, product=combo, grid_id=grid, support_id="full",
                     t_s=minimum-1, t_min=minimum, t_e=minimum+2, t_min_year=2003,
                     t_min_pentad=minimum, t_s_year=2003, smp_min=10, land_cover="grass",
                     recovery_risk_eligible=True, route1_A_eligible=True, route1_FR_eligible=True,
                     F_R=True, F_R_subtype="sync")
        series = []
        for t in range(1, last+1):
            dry = (minimum < t <= minimum+4 if grid == "a" else t >= minimum)
            series.append(dict(product_combo=combo,grid_id=grid,support_id="full",t_abs=t,
                               year=2003+(t-1)//73,pentad=1+(t-1)%73,deep_smp=10 if dry else 30,
                               p_mm=1.,pet_loss_mm=2.,runoff_surface_mm=None if t==15 else .1,
                               sm_deep_mm=float(t),p95_mm=2.,p95_usable=True))
        states.extend(derive_vertical_state([event],series,params))
        events.append(event)
        rows.extend(series)
    cohort = build_vertical_cohort(events,states,{"a":"A","b":"B"},params)
    flow = vertical_sample_flow(cohort,params)
    assert sum(r["n_excluded"] for r in flow if "序列末端" in r["selection"]) == 1
    estimates = estimate_vertical(cohort,params)
    assert next(r for r in estimates if r["estimand"]=="dry_at_root_recovery")["estimate"] == 1
    tables = {}
    for name, data in (("event_master",events),("grid_pentad",rows),("event_vertical_cohort",cohort)):
        tables[name] = tmp_path / (name+".parquet")
        pq.write_table(pa.Table.from_pylist(data),tables[name])
    result, status, _ = compute_module("M8",tables,{},params,{}, {})
    assert status == "descriptive_only"
    for name, data in result.items():
        path = tmp_path / (name+".parquet")
        write_table(path,data,schema[name])
        assert pq.read_metadata(path).num_rows == len(data)
    a,b = sorted(result["q3_extended_event"],key=lambda r:r["grid_id"])
    assert (a["onset_step"],a["window_p_mm"],a["surface_runoff_mm"],a["ai"]) == (1,10.,None,.5)
    assert b["cross_year_recovery"] is True and b["storage_endpoint_status"] == "series_end"
    curves = [r for r in result["q3_extended_curve"] if r["stratum"]=="region"
              and r["anchor"]=="recovery" and r["definition"]=="first_wet"]
    assert next(r for r in curves if r["subgroup"]=="delayed" and r["step"]==3)["probability"] == 1
    assert next(r for r in curves if r["subgroup"]=="initially_dry" and r["step"]==5)["n_series_end"] == 1
    fits = {r["metric"]:r for r in result["q3_extended_summary"] if r["stratum"]=="region"
            and r["arm"]=="contrast" and r["exposure"]=="early"}
    assert fits["adjusted_storage_change_mm"]["n_used"] == 1
    assert fits["adjusted_surface_runoff_mm"]["n_used"] == 0
    pairs = list(paired_estimates(cohort,cohort,combo,"alt",params))
    assert len(pairs)==6 and all(r["n_used"]==1 for r in pairs)

def test_adjusted_water_contrasts():
    """有空间支撑和满秩调整集时检验正负储量、降水差及增量比。"""
    from src.M8.scr_extend_vertical import incremental_fraction
    from src.M7.scr_vertical_estimates import estimate_storage_difference

    params = load_config(DEFAULT_CONFIG)
    params["block"]["bootstrap_n"] = 32
    params["infer"].update(min_n=20, min_blocks=4, min_n_eff=4, min_event_per_arm=4)
    rng = np.random.default_rng(123)
    rows = []
    for i in range(160):
        exposed = bool(i % 2)
        x = rng.normal(size=5)
        rain = 40+8*exposed+x[0]+rng.normal(scale=.1)
        rows.append(dict(risk_eligible=True, early_extreme=exposed, year=2003+i%5,cluster_year=2003+i%5,
                         block_id=str(i//10),grid_id=str(i//5),season_sin=x[0],season_cos=x[1],smp_min=x[2],
                         deep_smp_min=x[3],prior_precip_mm=x[4],window_p_mm=rain,storage_change_mm=rain/4-11))
    ratio, interval = incremental_fraction(rows,"early_extreme",params)
    assert ratio == pytest.approx(.25)
    assert interval["ci_low"] == pytest.approx(.25)
    fit = estimate_storage_difference(rows,params)
    assert fit["estimate"] == pytest.approx(2.,abs=.03) and fit["space_ci_low"] > 0
