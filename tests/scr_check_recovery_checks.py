"""仅用合成记录验证补充分析，不调用运行入口。"""
import numpy as np
import pytest
from workflow.run_module import load_config
from workflow.run_downstream import arrow_table
from workflow.run_era5land import csv_bytes
from workflow.accept_downstream import check_supplements
from src.M7.scr_supplement import (cif, competing_counts, controls, landmark, regress, COV)
from src.M7.scr_vertical_estimates import estimate_vertical
from src.M8.scr_extend_vertical import trajectory, curve
from src.M9.scr_recovery_checks import agreement, same_anchor


@pytest.fixture
def params():
    p = load_config("config/params.yaml")
    p["block"]["bootstrap_n"] = 40
    return p


def test_cif():
    steps = np.arange(1,4)
    tie = dict(followup_observed=1, release_time=1, next_start_offset=1)
    release = dict(followup_observed=2, release_time=2, next_start_offset=None)
    censor = dict(followup_observed=1, release_time=None, next_start_offset=None)
    totals = sum(competing_counts(r, steps).astype(int) for r in [tie, release, censor])
    assert cif(totals) == pytest.approx([0,2/3,2/3])
    assert cif(competing_counts(tie, steps, True).astype(int)) == pytest.approx([1,1,1])
    assert np.isnan(cif(competing_counts(censor,steps).astype(int))[1])


def test_m7_m8(params):
    sample, tracks = [], []
    key = ("minimum","before_next")
    for i, (values, nxt) in enumerate([([21,20],1),([20,21],None),([20,None],None)]):
        series = {j:dict(deep_smp=v) for j,v in enumerate(values,1)}
        obs,release,_ = trajectory(series,0,2,20,2,"first_wet",nxt)
        tracks.append(dict(grid_id=i,block_id=i,tracks={key:trajectory(series,0,2,20,2,key[1],nxt)}))
        sample.append(dict(condition_a=False, risk_eligible=True, block_id=i, deep_smp_min=10,
                           early_extreme=None, followup_observed=obs, release_time=release,
                           sustained_observed=1,sustained_release=None,next_start_offset=nxt))
    estimates = estimate_vertical(sample,params)
    got = {r["estimand"]:r["estimate"] for r in estimates if r["followup"]==2}
    assert got["deep_release_before_next_drought"] == pytest.approx(2/3)
    assert got["net_release_censor_next"] == 1
    rows = list(curve(tracks,key,2,params))
    assert rows[1]["n_next_event"] == 1
    assert rows[2]["probability"] == pytest.approx(2/3)


def test_matching(params):
    p = params["time"]["pentads_per_year"]
    events = [dict(t_min=220,t_s=219,t_e=222,episode_id=0),
              dict(t_min=221+p,t_s=221+p,t_e=221+p,episode_id=1)]
    cohort = [dict(episode_id=i,grid_id=1,block_id=1,year=2003,condition_a=i==0,
                   deep_smp_min=20,dry_at_end=True) for i in range(2)]
    values = [(20,10),(19,11),(21,12),(15,30),(14,13)]
    series = [dict(t_abs=220+i*p+j*2,deep_smp=x) for i,v in enumerate(values) for j,x in enumerate(v)]
    out = controls([(1,events,series)],cohort,params)
    tables = {r["analysis"]:r for r in out if r["subgroup"]=="all"}
    assert tables["season"]["n_windows"] == 3
    assert tables["caliper_5"]["estimate"] == 1
    assert tables["caliper_2"]["status"]=="not_estimable"
    assert tables["caliper_10"]["estimate"] == .5


def test_landmark(params):
    cohort = [dict(episode_id=i,block_id=i,risk_eligible=True,early_extreme=True,year=2010,
                   **dict.fromkeys(COV,1)) for i in range(4)]
    risk = [dict(episode_id=i,followup_pentad=t,recovery_event=i<2) for i,t in enumerate([2,3,4,12])]
    rows = list(landmark(cohort,risk,params))
    assert rows[0]["estimate"] == .5
    assert rows[0]["n_early"] == rows[0]["n_censored"] == 1
    assert rows[-1]["status"] == "not_estimable"


def test_anchor(params):
    event = dict(grid_id=1,support_id=1,grid_version="v",t_min=50,episode_id=1,block_id=1)
    def reader(table,events,cols):
        for j in range(13):
            yield dict(grid_id=1,t_abs=50+j,deep_smp=21 if table=="alt" and j==12 else 20)
    result = same_anchor([dict(main_episode_id=1,alt_episode_id=1,delta_tmin=0)],
                         [event],[event],[event],reader,"alt",params)
    assert result["estimate"] == 1
    assert result["n_used"] == 1


def test_alignment(params):
    rng = np.random.default_rng(3)
    data = [dict(episode_id=i,grid_id=i,year=2003+i%3,block_id=i%40,
                 storage_change_mm=float(i%8),**dict(zip(COV,rng.normal(size=5)))) for i in range(320)]
    subsets = [[dict(r,early_extreme=bool(r["episode_id"] & bit)) for r in data] for bit in (1,2,4)]
    subsets[1].reverse()
    rows = list(agreement(subsets,params))
    assert rows[7]["estimate"] == pytest.approx(7)
    assert all(r["n_group"]==40 for r in rows)
    schema = load_config("config/schema_registry.yaml")["tables"]["product_checks"]
    assert arrow_table("product_checks",rows,schema).num_rows == 8
    assert len(csv_bytes(schema["columns"],rows).splitlines()) == 9
    problems = []
    check_supplements("M9",rows,params,problems,[])
    assert any("same_anchor" in s for s in problems)
    rows[0]["n_group"] += 1
    with pytest.raises(ValueError):
        check_supplements("M9",rows,params,[],[])
    subsets[1].pop()
    with pytest.raises(ValueError):
        list(agreement(subsets,params))
    sample = [dict(r,dose=r["storage_change_mm"]/2) for r in data]
    assert next(regress("dose",sample,"dose","storage_change_mm",False,params))["estimate"] == pytest.approx(2)

def test_landmark_support(params):
    rng = np.random.default_rng(4)
    sample = [dict(early_extreme=i==0,year=2010,block_id=i,recovered=i%2,
                   **dict(zip(COV,rng.normal(size=5)))) for i in range(60)]
    row = next(regress("landmark_adjusted",sample,"early_extreme","recovered",False,params))
    assert row["status"] == "low_support" and row["estimate"] is not None

def test_published_curves(params):
    from workflow.accept_downstream import vertical
    data = []
    for i, (release,offset) in enumerate([(1,1),(2,None),(None,3),(None,None)]):
        data.append(dict(episode_id=i,block_id=i,condition_a=False,deep_smp_min=5,risk_eligible=True,
                         early_extreme=None,followup_observed=release or 12,release_time=release,
                         next_start_offset=offset,sustained_observed=12,sustained_release=None))
    rows = estimate_vertical(data,params)
    tables = load_config("config/schema_registry.yaml")["tables"]
    for name in ("q3_vertical_estimates","q3_cross_product","q3_native_grid"):
        frame = [dict(r,**{k:"demo" for k in tables[name]["primary_key"] if k not in r}) for r in rows]
        csv_bytes(tables[name]["columns"],frame)
        saved = arrow_table(name,frame,tables[name]).to_pylist()
        vertical(saved,12,[],[],name)
        main = [r for r in saved if r["estimand"]=="deep_release_before_next_drought"]
        assert main[0]["n_tied"] == 1 and main[-1]["estimate"] == pytest.approx(.25)
        main[1]["estimate"] = .22
        with pytest.raises(ValueError):
            vertical(saved,12,[],[],name)


def test_m8_workflow(params,tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from workflow.run_downstream import compute_module
    from workflow.accept_downstream import extension
    p = params
    grid = dict(product_combo="demo",grid_id=1,support_id="area",year=2003)
    event = dict(product="demo",grid_id=1,support_id="area",t_min=220,t_min_pentad=1,t_e=222,
                 episode_id="event",route1_FR_eligible=False)
    cohort = dict(episode_id="event",grid_id=1,year=2003,block_id=1,condition_a=True,deep_smp_min=10.,
                  risk_eligible=True,land_cover="test",dry_at_end=True,next_start_offset=4,
                  early_extreme=None,storage_change_mm=None)
    pentads = [dict(grid,t_abs=220+j,pentad=1+j,deep_smp=10 if j<4 else 30,p_mm=1.,
                    runoff_surface_mm=0.,pet_loss_mm=2.) for j in range(39)]
    paths = {}
    for name,rows in (("event_master",[event]),("event_vertical_cohort",[cohort]),("grid_pentad",pentads)):
        paths[name] = tmp_path/(name+".parquet")
        pq.write_table(pa.Table.from_pylist(rows),paths[name])
    out,status,_ = compute_module("M8",paths,{},p,{}, {})
    assert status == "descriptive_only"
    tables = load_config("config/schema_registry.yaml")["tables"]
    archived = {k:arrow_table(k,v,tables[k]).to_pylist() for k,v in out.items()}
    extension(archived,p["q3_vertical"],[],[])
    rec = next(r for r in archived["q3_extended_curve"] if r["definition"]=="before_next"
               and r["anchor"]=="recovery" and r["step"]==2)
    assert rec["n_next_event"]==1 and rec["probability"]==0
    rec["n_next_event"]=0
    with pytest.raises(ValueError):
        extension(archived,p["q3_vertical"],[],[])


def test_censor_timing(params):
    arm = [dict(episode_id=i,block_id=i,risk_eligible=True,early_extreme=False,year=2010,
                **dict.fromkeys(COV,1)) for i in range(3)]
    risk = [dict(episode_id=i,followup_pentad=t,recovery_event=False) for i,t in enumerate([1,2,12])]
    row = list(landmark(arm,risk,params))[1]
    assert (row["n_censored_before"],row["n_at_landmark"],row["n_censored_after"],row["n_used"])==(1,2,1,1)
    with pytest.raises(ValueError):
        list(landmark(arm,risk[:-1],params))

def test_m9_workflow(params,tmp_path):
    import pyarrow.parquet as pq
    import pyarrow as pa
    from workflow.run_downstream import compute_module
    p = params
    tables = load_config("config/schema_registry.yaml")["tables"]
    main = p["products"]["main"]
    grid = dict(grid_version="v",grid_id=1,support_id="area")
    event = dict(grid,product=main,t_min=220,t_s=218,t_e=222,t_s_year=2003,t_min_year=2003,
                 t_min_pentad=1,episode_id="main",route1_A_eligible=True,recovery_risk_eligible=True,smp_min=5.)
    cohort = dict(episode_id="main",grid_id=1,year=2003,cluster_year=2003,block_id=1,condition_a=True,
                  deep_smp_min=10.,risk_eligible=True,dry_at_end=True,next_start_offset=None,
                  early_extreme=False,storage_change_mm=0.,early_p_mm=1.,window_p_mm=5.,
                  season_sin=0.,season_cos=1.,smp_min=5.,prior_precip_mm=1.,
                  followup_observed=4,release_time=4,sustained_observed=5,sustained_release=5)
    def series(combo):
        return [dict(grid,product_combo=combo,t_abs=220+j,pentad=1+j,deep_smp=10 if j<4 else 30,
                     sm_deep_mm=10.,p_mm=1.,p95_mm=3.,p95_usable=True,year=2003) for j in range(15)]
    def file(name,rows):
        path = tmp_path/(name+".parquet")
        pq.write_table(arrow_table(name,rows,tables[name]) if name=="q3_vertical_estimates"
                       else pa.Table.from_pylist(rows),path)
        return path
    paths = {k:file(k,v) for k,v in dict(event_master=[event],grid_pentad=series(main),
             event_vertical_cohort=[cohort],q3_vertical_estimates=estimate_vertical([cohort],p)).items()}
    supp = {}
    for combo in p["products"]["combinations"]:
        if combo==main:
            continue
        if combo.startswith("era5land"):
            supp["precip_pentad_"+combo]=file(combo,series(combo))
        else:
            for k,v in (("event_master",[dict(event,product=combo,episode_id=combo)]),
                        ("grid_pentad",series(combo)),("grid_manifest",[dict(grid,block_id=1)])):
                supp[k+"_"+combo] = file(k+"_"+combo,v)
    out,status,details = compute_module("M9",paths,supp,p,dict(product_combo=main),dict(estimands={}))
    assert status=="descriptive_only" and details["pending"]
    assert len(out["product_checks"])==9
    for name,rows in out.items():
        arrow_table(name,rows,tables[name])
        csv_bytes(tables[name]["columns"],rows)
