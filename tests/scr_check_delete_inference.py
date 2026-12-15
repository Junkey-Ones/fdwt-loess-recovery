"""独立小样本重拟合、敏感性隔离、M0 及发布前门槛。"""
from pathlib import Path
import numpy as np
import pytest
import yaml
from scipy.special import expit
from src.M7.scr_delete_inference import Q3, fwl_delete, logit_delete, groups
from src.M7.scr_fit_route1_models import fit_binomial_logit, fit_route1_models
from src.M7.scr_vertical_estimates import estimate_vertical
from src.M9.scr_paired_vertical import paired_estimates
from workflow.accept_downstream import audit_revision
from workflow.run_downstream import arrow_table


@pytest.fixture
def params():
    p = yaml.safe_load(Path("config/params.yaml").read_text("utf8"))
    p["block"]["bootstrap_n"] = 30
    p["infer"]["year_score_bootstrap"]["repetitions"] = 29
    p["infer"]["q3_two_way_wild_diagnostic"]["repetitions"] = 29
    return p


def data():
    rng = np.random.default_rng(201)
    b,t = np.indices((24,12)).reshape(2,-1)
    x = rng.normal(size=(len(t),6))
    x[:,0] = x[:,0]>0
    y = rng.normal(size=len(t))+x[:,0]+t
    return x,y,b,t


def test_fwl_direct():
    x,y,b,t = data()
    def fit(mask):
        z = np.eye(12)[t[mask]]
        return np.linalg.lstsq(np.c_[x[mask],z[:,z.any(0)]],y[mask],rcond=None)[0][0]
    point = fit(b>=0)
    ev,_ = fwl_delete(x,y,b,t,t,point,.05)
    for g,label in zip(groups(b,t),("space","year","cell")):
        values = [fit(g!=i) for i in np.unique(g)]
        assert ev["delete_"+label] == pytest.approx(np.var(values)*(len(values)-1),abs=1e-10)
    with pytest.raises(ValueError,match="mismatch"):
        fwl_delete(x,y,b,t,t+1,point,.05)
    with pytest.raises(ValueError,match="empty_retained_year"):
        fwl_delete(x,y,t,t,t,point,.05)


def test_logit_direct(params):
    x,_,b,t = data()
    x = np.c_[np.ones(len(t)),x[:,1]]
    y = np.random.default_rng(15).binomial(1,expit(x[:,1]/4))
    def fit(mask):
        return fit_binomial_logit(x[mask],y[mask],np.ones(mask.sum()))[0]
    beta = fit(b>=0)
    se,_,_,ev = logit_delete(x,y,beta,b,t,params)
    for g,label in zip(groups(b,t),("space","year","cell")):
        v = [fit(g!=i) for i in np.unique(g)]
        np.testing.assert_allclose([e["delete_"+label] for e in ev],np.var(v,0)*(len(v)-1),rtol=1e-6)
    singular = np.c_[x,b==0]
    with pytest.raises(ValueError,match="rank_deficient"):
        logit_delete(singular,y,fit_binomial_logit(singular,y,np.ones(len(y)))[0],b,t,params)
    params["covariates"]["core"] = ["v"]
    events = [dict(episode_id=i,grid_id=int(b[i]),year=int(t[i]),v=x[i,1],F_R=bool(y[i]),
                   F_R_subtype="pre",route1_FR_eligible=True) for i in range(len(t))]
    fit = fit_route1_models(events,events,[],{i:i for i in range(24)},{},params,{},selection="fr_only")
    audit_revision("M7",fit,params,[])
    schema = yaml.safe_load(Path("config/schema_registry.yaml").read_bytes())["tables"]
    from workflow.run_era5land import csv_bytes
    archived = {}
    for key,rows in fit.items():
        csv_bytes(schema[key]["columns"],rows)
        archived[key] = arrow_table(key,rows,schema[key]).to_pylist()
    audit_revision("M7",archived,params,[])
    archived["route1_year_wild_sensitivity"].pop()
    with pytest.raises(ValueError):
        audit_revision("M7",archived,params,[])
    standardized = np.c_[x[:,0], (x[:,1]-x[:,1].mean())/x[:,1].std(ddof=1)]
    ref = fit_binomial_logit(standardized,y,np.ones(len(t)))[0]
    expected = logit_delete(standardized,y,ref,b,t,params)[0]
    np.testing.assert_allclose([v["std_error"] for v in fit["model_result"]],expected,rtol=1e-8)
    fit["model_result"][0]["delete_df"] = 0
    with pytest.raises(ValueError):
        audit_revision("M7",fit,params,[])


def sample():
    x,y,b,t = data()
    return [dict(episode_id=str(i),block_id=int(b[i]),cluster_year=int(t[i]),year=int(t[i]),
                 storage_change_mm=y[i],risk_eligible=True,early_p_mm=y[i]+3,window_p_mm=y[i]+5,
                 early_extreme=bool(r[0]),season_sin=r[1],season_cos=r[2],smp_min=r[3],
                 deep_smp_min=r[4],prior_precip_mm=r[5]) for i,r in enumerate(x)]


def test_paired_and_archive(params):
    rows = sample()
    results = list(paired_estimates(rows,rows,"a","b",params,three_source=True))
    for r in results:
        r["sample"]="three_source_common"
        assert (r["interval_method"]==Q3)==(r["estimand"]=="adjusted_storage_change_mm")
    key = "q3_product_pairs"
    schema = yaml.safe_load(Path("config/schema_registry.yaml").read_text("utf8"))["tables"][key]
    from workflow.run_era5land import csv_bytes
    assert csv_bytes(schema["columns"],results)
    saved = arrow_table(key,results,schema).to_pylist()
    assert saved[0]["delete_n_cell"]==288
    assert saved[0]["scalar_wild_status"] is not None
    audit_revision("M9",{key:saved},params,[])
    for patch in (dict(delete_n_cell=None), dict(delete_space=-1),
                  dict(cluster_covariance_status="non_psd",legacy_method="space_and_two_way_envelope",
                       legacy_low=1,legacy_high=2),
                  dict(scalar_wild_status="available",scalar_wild_success=0,scalar_wild_low=1,scalar_wild_high=2)):
        with pytest.raises(ValueError):
            audit_revision("M9",{key:[dict(saved[0],**patch)]},params,[])
    saved[0]["ci_low"]-=1
    with pytest.raises(ValueError):
        audit_revision("M9",{key:saved},params,[])
    params["infer"].pop("delete_inference")
    old = estimate_vertical(rows,params,storage_only=True,primary_storage=True)[0]
    assert old["interval_method"]==results[0]["legacy_method"]
    assert old["ci_low"]==results[0]["legacy_low"]


def test_no_fallback(params):
    rows = sample()
    rows[0]["cluster_year"]+=1
    row = estimate_vertical(rows,params,storage_only=True,primary_storage=True)[0]
    assert row["delete_status"]=="fixed_effect_cluster_mismatch"
    assert row["interval_method"]=="point_only" and row["ci_low"] is None
    row.update(ci_low=0.,ci_high=1.,interval_method="space_and_two_way_envelope")
    with pytest.raises(ValueError):
        audit_revision("M9",{"q3_cross_product":[row]},params,[])


def test_method_revision(params):
    from src.M0.scr_audit_protocol import audit_protocol
    docs = [p.as_posix() for p in Path("docs/论文方向与构想").glob("*v1.3.1*.md")]
    rule = params["infer"]["delete_inference"]
    schema, matrix, freeze = [yaml.safe_load(Path(p).read_bytes()) for p in
        ("config/schema_registry.yaml","config/specification_matrix.yaml","metadata/protocol_freeze.yaml")]
    files = ["config/deviation_log.csv","metadata/source_file_manifest.csv","metadata/source_variable_map.csv",
             "metadata/study_area_manifest.csv","metadata/study_area_rectangle.geojson",
             params["q3_vertical"]["amendment"],rule["amendment"],*docs]
    inputs = {key:Path(key).read_bytes() for key in files}
    def check():
        report = audit_protocol(params,schema,matrix,freeze,docs,inputs)
        return next(r["status"] for r in report["checks"] if r["check_id"]=="delete_inference_revision")
    assert check()=="passed"
    original=inputs.pop(rule["amendment"])
    assert check()=="failed"
    inputs[rule["amendment"]]=original
    inputs["config/deviation_log.csv"]=inputs["config/deviation_log.csv"].replace(
        rule["revision"].encode(),b"unlinked")
    assert check()=="failed"

def test_archived_legacy_diagnostics(params):
    rows = sample()
    out = list(paired_estimates(rows,rows,"a","b",params,three_source=True))
    key = "q3_product_pairs"
    schema = yaml.safe_load(Path("config/schema_registry.yaml").read_bytes())["tables"][key]
    archived = arrow_table(key,out,schema).to_pylist()
    row = dict(archived[0],sample="three_source_common")
    assert row["space_ci_low"] is not None and row["year_wild_status"]
    audit_revision("M9",{key:[row]},params,[])
    row["space_ci_low"]=None
    with pytest.raises(ValueError):
        audit_revision("M9",{key:[row]},params,[])
