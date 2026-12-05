"""在共同覆盖和匹配事件中比较两产品固定窗深层储量效应。"""
from math import isfinite

from src.M7.scr_vertical_estimates import estimate_storage_difference


def paired_estimates(reference, alternatives, main_combo, combo, params, pairs=None):
    """将两侧限制为同一批完整配对，再分别按自身暴露、结局和空间块拟合。"""
    right = {r["episode_id"]:r for r in alternatives}
    fields = ("early_extreme","storage_change_mm","prior_precip_mm","deep_smp_min",
              "season_sin","season_cos","smp_min","year")
    left_sample, right_sample = [], []
    for left in reference:
        key = left["episode_id"]
        alt = right.get(key if pairs is None else pairs.get(key))
        if alt is None:
            continue
        if all(row["risk_eligible"] and all(row[k] is not None and isfinite(row[k]) for k in fields)
               for row in (left,alt)):
            left_sample.append(left)
            right_sample.append(alt)
    for field in ("storage_change_mm","early_p_mm","window_p_mm"):
        complete = [(left,right) for left,right in zip(left_sample,right_sample)
                    if all(r.get(field) is not None and isfinite(r[field]) for r in (left,right))]
        for side,product in enumerate((main_combo,combo)):
            sample = [dict(pair[side],storage_change_mm=pair[side][field]) for pair in complete]
            fit = estimate_storage_difference(sample,params, two_way_wild=field == "storage_change_mm")
            yield dict(comparison=combo,sample="fixed_events" if pairs is None else "matched_events",
                       product_combo=product, estimand="adjusted_"+field,
                       **{k:fit[k] for k in ("followup","estimate","n_used",
                          "n_exposed","n_unexposed","ci_low","ci_high","interval_method")},
                       **{k:fit.get(k) for k in ("two_way_wild_ci_low", "two_way_wild_ci_high",
                          "two_way_wild_status", "two_way_wild_requested", "two_way_wild_success",
                          "two_way_wild_min_eigenvalue", "cluster_covariance_status", "cluster_min_eigenvalue",
                          "fwl_wild_ci_low", "fwl_wild_ci_high", "fwl_wild_status",
                          "fwl_wild_requested", "fwl_wild_success", "fwl_wild_min_eigenvalue")})
