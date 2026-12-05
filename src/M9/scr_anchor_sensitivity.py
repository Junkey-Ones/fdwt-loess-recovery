"""比较两套事件最低候锚点下的降水分组及固定结局关联。"""
from math import isfinite

from src.M7.scr_vertical_estimates import estimate_storage_difference


def anchor_sensitivity(matches, reference, classifications, params):
    """在四种分组均可判且主模型完整的共同事件中拟合；结局与协变量固定。"""
    reference_by_id = {row["episode_id"]: row for row in reference}
    variants = {key: {row["episode_id"]: row for row in rows}
                for key, rows in classifications.items()}
    fields = ("storage_change_mm", "prior_precip_mm", "deep_smp_min",
              "season_sin", "season_cos", "smp_min", "year")
    complete = []
    for match in matches:
        event_id = match["main_episode_id"]
        base = reference_by_id.get(event_id)
        if base is None or not base["risk_eligible"]:
            continue
        if not all(base.get(field) is not None and isfinite(base[field]) for field in fields):
            continue
        if not all(event_id in rows and rows[event_id]["early_extreme"] is not None
                   for rows in variants.values()):
            continue
        complete.append((match, base))
    same = sum(match["delta_tmin"] == 0 for match, _ in complete)
    for (anchor, product), rows in variants.items():
        sample = [dict(base, early_extreme=rows[base["episode_id"]]["early_extreme"])
                  for _, base in complete]
        other_product = "chirps20" if product == "era5land" else "era5land"
        other_anchor = "gldas21" if anchor == "era5land" else "era5land"
        product_disagreements = sum(
            rows[base["episode_id"]]["early_extreme"] !=
            variants[anchor, other_product][base["episode_id"]]["early_extreme"]
            for _, base in complete)
        anchor_disagreements = sum(
            rows[base["episode_id"]]["early_extreme"] !=
            variants[other_anchor, product][base["episode_id"]]["early_extreme"]
            for _, base in complete)
        result = estimate_storage_difference(sample, params)
        yield dict(anchor=anchor, precip_product=product, n_matched=len(matches),
                   n_common=len(complete), n_same_anchor=same,
                   n_shifted_anchor=len(complete) - same,
                   n_product_disagree=product_disagreements, n_anchor_disagree=anchor_disagreements,
                   **{key: result[key] for key in ("estimate", "n_used", "n_exposed",
                       "n_unexposed", "ci_low", "ci_high", "interval_method")})
