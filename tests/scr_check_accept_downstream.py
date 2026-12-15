"""下游验收状态回归，合成输入不依赖冻结运行。"""
import pytest
from workflow.accept_downstream import assess, vertical


def example():
    rows = [dict(stratum="region", level="all", anchor=anchor, subgroup="all", definition=definition,
                 step=step, n_event=1, n_at_risk=1, n_missing=0, n_series_end=0, n_window_end=int(step==2), n_next_event=0, n_released=0, probability=0., ci_low=0., ci_high=.1)
            for anchor in ("minimum", "recovery") for definition in ("first_wet", "two_wet", "net_censor_next", "before_next")
            for step in range(3)]
    return dict(q3_extended_event=[{"episode_id": "a"}], q3_extended_curve=rows,
                q3_extended_summary=[dict(stratum="region", level="all", metric=m, estimate=.5,
                                          ci_low=.1, ci_high=.9)
                                     for m in ("dry_at_recovery", "delayed_at_recovery")])


def test_extension():
    result = example()
    details = {"analysis_role": "观察性扩展"}
    params = {"q3_vertical": {"extended_followup": [2]}}
    assert assess("M8", result, details, params) == "passed"
    result["q3_extended_curve"][-1].update(ci_low=None, ci_high=None)
    assert assess("M8", result, details, params) == "descriptive_only"
    assert details["pending"]


@pytest.mark.parametrize("fault", ["duplicate", "empty", "gap", "risk", "interval"])
def test_corrupt_extension(fault):
    result = example()
    rows = result["q3_extended_curve"]
    if fault == "duplicate":
        rows.append(rows[0])
    if fault == "empty":
        result["q3_extended_event"] = []
    if fault == "gap":
        rows.pop()
    if fault == "risk":
        rows[0]["n_at_risk"] = 2
    if fault == "interval":
        rows[0]["ci_low"] = float("nan")
    with pytest.raises(ValueError):
        assess("M8", result, {}, {"q3_vertical": {"extended_followup": [2]}})


def test_storage():
    row = dict(estimand="early_extreme_storage_difference", followup=12, n_used=100, n_eligible=101,
               interval_method="point_only", estimate=4., cluster_covariance_status="non_psd")
    issues = []
    vertical([row], 12, issues, [], "M9", True)
    assert "non_psd" in issues[0]
    row.update(ci_low=1., ci_high=5., interval_method="space_and_two_way_envelope")
    with pytest.raises(ValueError):
        vertical([row], 12, [], [], "M9", True)
    row.update(cluster_covariance_status="available")
    issues = []
    vertical([row], 12, issues, [], "M9", True)
    assert not issues


def test_missing_product():
    details = {"missing": ["alternative"]}
    result = {"cross_product_match_summary": [{}]}
    params = {"products": {"main": "base", "combinations": ["base", "alternative"]}}
    assert assess("M9", result, details, params) == "descriptive_only"
    assert "missing/alternative" in details["pending"]


def test_main():
    levels = dict(q2_RR="formal", q2_delta_SMP="formal", q2_fr="formal")
    details = dict(model_publication_check="passed", model_status=levels, sensitivity_model_status={},
                   q1_trend_status=dict.fromkeys(["RT", "delta_SMP", "RR"], "passed"),
                   branch_supplements={"status": "computed"}, e1a={"status": "fitted"},
                   psm={"status": "balanced"}, ipcw_applicability=[], firth_applicability={},
                   q1_companions="passed", q1_recovery_risk={"interval_status": "available"},
                   q1_recovery_risk_sensitivity={})
    manifests = [dict(analysis_id=k, inference_level=v, convergence_status="fitted") for k,v in levels.items()]
    result = dict(model_fit_manifest=manifests, trend_estimate=[{}],
                  q1_recovery_risk=[dict(union_status="available")],
                  model_result=[dict(analysis_id=k, term="fr_pre_sync", estimate=0., ci_low=-1., ci_high=1.)
                                for k in levels])
    assert assess("M7", result, details, {}) == "passed"
    levels["q2_fr"] = manifests[-1]["inference_level"] = "point_estimate"
    result["model_result"][-1].update(ci_low=None, ci_high=None)
    assert assess("M7", result, details, {}) == "descriptive_only"
    assert "q2_fr" in details["pending"][0]
    details["ipcw_applicability"] = [{"status": "requires_ipcw_model"}]
    assess("M7", result, details, {})
    assert any("IPCW" in item for item in details["pending"])


def test_structural_zero_does_not_hide_missing_support():
    rows = []
    for name, step in (("dry_at_root_recovery", 0), ("dry_at_recovery_initially_dry", 0),
                       ("dry_at_recovery_initially_wet", 0), ("restricted_mean_time_to_release", 1),
                       ("deep_release_probability", 1), ("deep_release_before_next_drought", 1),
                       ("net_release_censor_next",1), ("release_first_tie_sensitivity",1),
                       ("next_drought_before_release",1),
                       ("early_extreme_storage_difference", 1)):
        method = "space_and_two_way_envelope" if name.startswith("early") else "fixed_space_percentile"
        rows.append(dict(estimand=name, followup=step, n_used=20, n_eligible=20, estimate=.5,
                         ci_low=.3, ci_high=.7, interval_method=method))
    rows.append(dict(estimand="confirmed_deep_release_probability", followup=1, n_used=20,
                     n_eligible=20, estimate=0., interval_method="point_only"))
    issues, warnings = [], []
    for row in rows:
        row.update(n_at_risk=20,n_release=10,n_competing=10,n_tied=0)
    vertical(rows, 1, issues, warnings, "M7")
    assert not issues and len(warnings) == 1
    rows[-1].update(estimate=None, n_used=0, interval_method="not_estimable")
    vertical(rows, 1, issues, warnings, "M7")
    assert len(issues) == 1
