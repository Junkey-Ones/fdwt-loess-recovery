"""估计深层亏缺比例、逐候解除概率及固定窗口降水关联。由统一 M7 入口调用。"""
import numpy as np


def vertical_sample_flow(cohort, params):
    """按结局记录逐步分母、格点数、空间块数及起始年份簇数。"""
    threshold = params["q3_vertical"]["dry_percentile"]
    def flow(estimand, rules):
        sample = cohort
        for index, (label, include) in enumerate(rules, 1):
            before = len(sample)
            sample = [r for r in sample if include(r)]
            yield dict(estimand=estimand, step=index, selection=label, n_excluded=before-len(sample), n_before=before, n_after=len(sample),
                       n_grid=len({r["grid_id"] for r in sample}), n_block=len({r["block_id"] for r in sample}),
                       n_year=len({r["cluster_year"] for r in sample}))
    risk = ("起始与最低候均通过活跃窗条件", lambda r: r["risk_eligible"])
    return [*flow("dry_at_root_recovery", [("条件A", lambda r: r["condition_a"]),
                                          ("终止候深层有效", lambda r: r["dry_at_end"] is not None)]),
            *flow("deep_release_before_next_drought", [risk, ("最低候深层亏缺", lambda r:
                  r["deep_smp_min"] is not None and r["deep_smp_min"] <= threshold)]),
            *flow("deep_release_probability", [risk, ("最低候深层有效", lambda r: r["deep_smp_min"] is not None),
                                                  ("最低候深层亏缺", lambda r: r["deep_smp_min"] <= threshold)]),
            *flow("early_extreme_storage_difference", [risk, ("早期降水可判", lambda r: r["early_extreme"] is not None),
                  ("剔除随访终点超过序列末端且起点有效的事件", lambda r: r.get("storage_endpoint_status") != "series_end"),
                  ("储量端点有效", lambda r: r["storage_change_mm"] is not None),
                  ("调整变量完整", lambda r: all(r[k] is not None and np.isfinite(r[k]) for k in
                                              ("season_sin", "season_cos", "smp_min", "deep_smp_min", "prior_precip_mm", "year")))])]


def estimate_vertical(cohort, params, *, storage_only=False, two_way_wild=False, primary_storage=None):
    """以事件为分析单位，按固定空间块重抽样，缺测随访在最后有效候删失。"""
    settings = params["q3_vertical"]
    horizon = settings["followup"]
    rng = np.random.default_rng(params["random"]["seed"])
    repetitions = params["block"]["bootstrap_n"]
    output = []

    def summarize(name, sample, statistics, estimate, unit, times, eligible):
        # 按块预聚合充分统计量，避免每次重抽数万条事件。
        blocks = sorted({r["block_id"] for r in sample})
        by_block = {block: index for index, block in enumerate(blocks)}
        totals = None
        for row in sample:
            value = statistics(row)
            if totals is None:
                totals = np.zeros((len(blocks), *value.shape))
            totals[by_block[row["block_id"]]] += value
        point = estimate(totals.sum(axis=0)) if sample else np.full(len(times), np.nan)
        from src.M7.scr_fit_route1_models import effective_count
        n_eff = effective_count([r["block_id"] for r in sample]) if sample else 0.0
        replicates = []
        if len(blocks) >= params["infer"]["min_blocks"] and len(sample) >= params["infer"]["min_n"] and n_eff >= params["infer"]["min_n_eff"]:
            for _ in range(repetitions):
                weights = rng.multinomial(len(blocks), [1 / len(blocks)] * len(blocks))
                replicates.append(estimate(np.tensordot(weights, totals, axes=1)))
        alpha = params["multiple_testing"]["family_alpha"]
        for i, step in enumerate(times):
            boot = [rep[i] for rep in replicates if np.isfinite(rep[i])]
            interval = (len(boot) >= repetitions * params["block"]["bootstrap_min_success_fraction"]
                        and np.isfinite(point[i]) and len(set(boot)) > 1)
            lo, hi = np.quantile(boot, [alpha/2, 1-alpha/2]) if interval else (None, None)
            output.append(dict(estimand=name, followup=step, estimate=float(point[i]) if np.isfinite(point[i]) else None,
                               unit=unit, n_eligible=eligible, n_used=len(sample), n_block=len(blocks), n_eff=n_eff,
                               ci_low=lo, ci_high=hi, bootstrap_success=len(boot),
                               interval_method="fixed_space_percentile" if interval else
                               ("point_only" if np.isfinite(point[i]) else "not_estimable")))

    if not storage_only:
        condition = [r for r in cohort if r["condition_a"]]
        known = [r for r in condition if r["dry_at_end"] is not None]
        summarize("dry_at_root_recovery", known, lambda r: np.array([int(r["dry_at_end"]), 1]),
                  lambda x: np.array([x[0]/x[1]]), "fraction", [0], len(condition))
        primary = output[-1]
        n_dry = sum(r["dry_at_end"] for r in known)
        primary.update(n_dry=n_dry, n_unknown=len(condition)-len(known),
                       unknown_bound_low=n_dry/len(condition) if condition else None,
                       unknown_bound_high=(n_dry+len(condition)-len(known))/len(condition) if condition else None)
        for label, baseline_dry in (("initially_dry", True), ("initially_wet", False)):
            subset = [r for r in condition if r["deep_smp_min"] is not None
                      and (r["deep_smp_min"] <= settings["dry_percentile"]) == baseline_dry]
            observed = [r for r in subset if r["dry_at_end"] is not None]
            summarize(f"dry_at_recovery_{label}", observed, lambda r: np.array([int(r["dry_at_end"]), 1]),
                      lambda x: np.array([x[0]/x[1]]), "fraction", [0], len(subset))
        risk = [r for r in cohort if r["risk_eligible"] and r["deep_smp_min"] is not None
                and r["deep_smp_min"] <= settings["dry_percentile"]]
        steps = np.arange(1, horizon+1)

        def recovery(total):
            at_risk, released = total
            hazard = np.divide(released, at_risk, out=np.full(horizon, np.nan), where=at_risk > 0)
            probability = 1 - np.cumprod(1 - hazard)
            if np.any(probability == 1):
                probability[np.argmax(probability == 1):] = 1
            return probability

        summarize("deep_release_probability", risk,
                  lambda r: np.array([steps <= r["followup_observed"], steps == (r["release_time"] or -1)]),
                  recovery, "fraction", steps.tolist(), len(risk))
        summarize("confirmed_deep_release_probability", risk,
                  lambda r: np.array([steps <= r["sustained_observed"], steps == (r["sustained_release"] or -1)]),
                  recovery, "fraction", steps.tolist(), len(risk))
        def before_next(row):
            offset = row["next_start_offset"]
            return min(row["followup_observed"], max(0, offset-1)) if offset is not None else row["followup_observed"]

        from src.M7.scr_supplement import cif, competing_counts
        # 三条曲线配对重抽，原净概率和后续结局沿用原来的随机序列。
        counts = np.zeros((3, horizon), dtype=int)
        ties = np.zeros(horizon, dtype=int)
        for r in risk:
            counts += competing_counts(r, steps)
            if r["release_time"] is not None and r["release_time"] == r["next_start_offset"]:
                ties[r["release_time"]-1] += 1
        saved_state = rng.bit_generator.state
        for name, tie, swap in (("deep_release_before_next_drought", False, False),
                                ("next_drought_before_release", False, True),
                                ("release_first_tie_sensitivity", True, False)):
            rng.bit_generator.state = saved_state
            summarize(name, risk, lambda r: competing_counts(r, steps, tie),
                      lambda x: cif(x[[0,2,1]] if swap else x), "fraction", steps.tolist(), len(risk))
        rng.bit_generator.state = saved_state
        summarize("net_release_censor_next", risk,
                  lambda r: np.array([steps <= before_next(r),
                                      (steps <= before_next(r)) & (steps == (r["release_time"] or -1))]),
                  recovery, "fraction", steps.tolist(), len(risk))
        def restricted_mean(total):
            survival = 1 - recovery(total)
            return np.array([1 + np.sum(survival[:-1])])

        summarize("restricted_mean_time_to_release", risk,
                  lambda r: np.array([steps <= r["followup_observed"], steps == (r["release_time"] or -1)]),
                  restricted_mean, "pentad", [horizon], len(risk))
        for row in output:
            if row["estimand"] == "deep_release_probability":
                row["n_at_risk"] = sum(r["followup_observed"] >= row["followup"] for r in risk)
            elif row["estimand"] == "confirmed_deep_release_probability":
                row["n_at_risk"] = sum(r["sustained_observed"] >= row["followup"] for r in risk)
            elif row["estimand"] in ("deep_release_before_next_drought", "next_drought_before_release",
                                     "release_first_tie_sensitivity"):
                j = row["followup"]-1
                moved = int(ties[j]) if row["estimand"] == "release_first_tie_sensitivity" else 0
                row.update(n_at_risk=int(counts[0,j]), n_release=int(counts[1,j])+moved,
                           n_competing=int(counts[2,j])-moved, n_tied=int(ties[j]))
            elif row["estimand"] == "net_release_censor_next":
                row["n_at_risk"] = sum(before_next(r) >= row["followup"] for r in risk)
    adjustment = ["early_extreme", "season_sin", "season_cos", "smp_min", "deep_smp_min", "prior_precip_mm"]
    eligible = [r for r in cohort if r["risk_eligible"]]
    complete = [r for r in eligible if all(r[k] is not None and np.isfinite(r[k])
                                           for k in [*adjustment, "year", "storage_change_mm"])]
    years = sorted({r["year"] for r in complete})[1:]

    def design_row(row):
        return np.array([1., *(float(row[k]) for k in adjustment), *(row["year"] == y for y in years)])

    def cross_products(row):
        design = design_row(row)
        return np.outer(design, np.append(design, row["storage_change_mm"]))

    def rain_difference(stats):
        gram = stats[:, :-1]
        if np.linalg.matrix_rank(gram) != len(gram):
            return np.array([np.nan])
        return np.array([np.linalg.solve(gram, stats[:, -1])[1]])

    summarize("early_extreme_storage_difference", complete, cross_products, rain_difference, "mm",
              [horizon], len(eligible))
    output[-1].update(n_exposed=sum(r["early_extreme"] for r in complete),
                      n_unexposed=sum(not r["early_extreme"] for r in complete))
    row = output[-1]
    row.update(space_ci_low=row["ci_low"], space_ci_high=row["ci_high"],
               ci_low=None, ci_high=None, interval_method="point_only" if row["estimate"] is not None else "not_estimable",
               year_wild_status="insufficient_support", two_way_wild_status="not_requested",
               fwl_wild_status="not_requested",
               cluster_covariance_status="insufficient_support")
    wild_settings = params["infer"].get("q3_two_way_wild_diagnostic", {})
    if two_way_wild and wild_settings.get("enabled", False):
        row["two_way_wild_status"] = "insufficient_support"
        if wild_settings.get("fwl_enabled", False):
            row["fwl_wild_status"] = "insufficient_support"
    year_count = len({r["cluster_year"] for r in complete})
    row["n_year"] = year_count
    supported = (row["space_ci_low"] is not None
                 and min(row["n_exposed"], row["n_unexposed"]) >= params["infer"]["min_event_per_arm"]
                 and year_count >= params["infer"]["year_score_bootstrap"]["min_clusters"])
    if supported:
        from scipy.stats import t
        from src.M7.scr_cluster_scores import multiway_covariance
        x = np.stack([design_row(r) for r in complete])
        y = np.array([r["storage_change_mm"] for r in complete])
        beta = np.linalg.lstsq(x, y, rcond=None)[0]
        from src.M7.scr_year_sensitivity import coefficient_year_sensitivity
        names = ["intercept", *adjustment, *(f"year_{year}" for year in years)]
        diagnostic = coefficient_year_sensitivity(
            "q3_early_extreme_storage_difference", names, x, y, beta, "mean",
            [r["cluster_year"] for r in complete], params)[1]
        row.update(year_wild_ci_low=diagnostic.get("ci_low"), year_wild_ci_high=diagnostic.get("ci_high"),
                   year_wild_status=diagnostic["status"],
                   year_wild_bootstrap_success=diagnostic.get("bootstrap_success"))
        if two_way_wild and wild_settings.get("enabled", False):
            from src.M7.scr_two_way_wild import year_wild_two_way
            wild = year_wild_two_way(x, y, [r["block_id"] for r in complete],
                [r["cluster_year"] for r in complete], term=1,
                repetitions=wild_settings["repetitions"], seed=params["random"]["seed"],
                alpha=params["multiple_testing"]["family_alpha"],
                min_success_fraction=params["block"]["bootstrap_min_success_fraction"])
            row.update(two_way_wild_ci_low=wild.get("ci_low"), two_way_wild_ci_high=wild.get("ci_high"),
                       two_way_wild_status="exploratory_" + wild["status"],
                       two_way_wild_requested=wild["requested"], two_way_wild_success=wild["success"],
                       two_way_wild_min_eigenvalue=wild.get("minimum_eigenvalue"))
            if wild_settings.get("fwl_enabled", False):
                from src.M7.scr_two_way_wild import year_wild_two_way_fwl
                fwl = year_wild_two_way_fwl(x[:, 1:1 + len(adjustment)], y,
                    [r["block_id"] for r in complete], [r["cluster_year"] for r in complete],
                    [r["year"] for r in complete], term=0, repetitions=wild_settings["repetitions"],
                    seed=params["random"]["seed"], alpha=params["multiple_testing"]["family_alpha"],
                    min_success_fraction=params["block"]["bootstrap_min_success_fraction"])
                if fwl.get("estimate") is not None and not np.isclose(fwl["estimate"], beta[1], rtol=1e-8, atol=1e-8):
                    raise ValueError("年份固定效应投影前后降水系数不一致。")
                row.update(fwl_wild_ci_low=fwl.get("ci_low"), fwl_wild_ci_high=fwl.get("ci_high"),
                           fwl_wild_status="exploratory_" + fwl["status"],
                           fwl_wild_requested=fwl["requested"], fwl_wild_success=fwl["success"],
                           fwl_wild_min_eigenvalue=fwl.get("minimum_eigenvalue"))
        covariance, covariance_audit = multiway_covariance(
            x.T @ x, x * (y - x @ beta)[:, None],
            [r["block_id"] for r in complete], [r["cluster_year"] for r in complete])
        row.update(cluster_covariance_status=covariance_audit["status"],
                   cluster_min_eigenvalue=covariance_audit.get("minimum_eigenvalue"))
        if covariance is not None and np.isfinite(covariance[1, 1]) and covariance[1, 1] > 0:
            half = t.ppf(1-params["multiple_testing"]["family_alpha"]/2,
                         min(year_count, row["n_block"])-1) * np.sqrt(covariance[1, 1])
            low, high = row["estimate"] - half, row["estimate"] + half
            row.update(cluster_ci_low=low, cluster_ci_high=high, ci_low=min(low, row["space_ci_low"]),
                       ci_high=max(high, row["space_ci_high"]), interval_method="space_and_two_way_envelope")
    from src.M7.scr_delete_inference import Q3, enabled, fwl_delete
    if primary_storage is None:
        primary_storage = not storage_only
    if primary_storage and enabled(params):
        # 保留原先完整矩阵放行及区间外包络，绝不作为删除失败的替代区间。
        row.update(legacy_method=row["interval_method"], legacy_low=row["ci_low"], legacy_high=row["ci_high"],
                   ci_low=None, ci_high=None, delete_status="insufficient_support",
                   interval_method="point_only" if row["estimate"] is not None else "not_estimable")
        if supported and row["estimate"] is not None:
            blocks = [r["block_id"] for r in complete]
            clusters = [r["cluster_year"] for r in complete]
            fixed = [r["year"] for r in complete]
            core = x[:, 1:1+len(adjustment)]
            alpha = params["multiple_testing"]["family_alpha"]
            try:
                evidence, half = fwl_delete(core, y, blocks, clusters, fixed, row["estimate"], alpha)
            except (ValueError, np.linalg.LinAlgError) as exc:
                row["delete_status"] = str(exc)
            else:
                row.update(evidence, ci_low=row["estimate"]-half, ci_high=row["estimate"]+half,
                           interval_method=Q3)
                if two_way_wild and wild_settings.get("enabled") and wild_settings.get("fwl_enabled"):
                    scalar = year_wild_two_way_fwl(core, y, blocks, clusters, fixed, term=0,
                        repetitions=wild_settings["repetitions"], seed=params["random"]["seed"], alpha=alpha,
                        min_success_fraction=params["block"]["bootstrap_min_success_fraction"], scalar_only=True)
                    row.update(scalar_wild_status=scalar["status"], scalar_wild_low=scalar.get("ci_low"),
                               scalar_wild_high=scalar.get("ci_high"), scalar_wild_success=scalar["success"])
                from src.M7.scr_delete_inference import additive_half
                added = additive_half(core, y, blocks, fixed, alpha)
                row.update(additive_low=row["estimate"]-added, additive_high=row["estimate"]+added)
    return output


def estimate_storage_difference(cohort, params, *, two_way_wild=False, primary_storage=False):
    """使用主模型调整集和空间×年份区间估计固定窗水量差。"""
    return estimate_vertical(cohort, params, storage_only=True, two_way_wild=two_way_wild, primary_storage=primary_storage)[0]
