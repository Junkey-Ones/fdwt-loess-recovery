"""对比 CHIRPS 不同日期归属或空间汇总下的固定事件储量关联。"""
from math import isfinite

from src.M7.scr_vertical_estimates import estimate_storage_difference


def chirps_day_sensitivity(cohorts, params):
    """在各版本均完整的共同事件中分别拟合，各版本使用自身前期降水。"""
    indexed = {offset: {row["episode_id"]: row for row in rows}
               for offset, rows in cohorts.items()}
    keys = set.intersection(*(set(rows) for rows in indexed.values())) if indexed else set()
    fields = ("early_extreme", "prior_precip_mm", "storage_change_mm",
              "deep_smp_min", "season_sin", "season_cos", "smp_min", "year")
    common = [key for key in sorted(keys) if all(
        rows[key]["risk_eligible"] and all(rows[key].get(field) is not None
                                           and isfinite(rows[key][field]) for field in fields)
        for rows in indexed.values())]
    baseline = indexed[0]
    for offset, rows in indexed.items():
        sample = [rows[key] for key in common]
        fit = estimate_storage_difference(sample, params)
        yield dict(day_offset=offset, n_common=len(common),
                   n_disagree=sum(rows[key]["early_extreme"] != baseline[key]["early_extreme"] for key in common),
                   **{key: fit[key] for key in ("estimate", "n_used", "n_exposed",
                       "n_unexposed", "ci_low", "ci_high", "interval_method")})
