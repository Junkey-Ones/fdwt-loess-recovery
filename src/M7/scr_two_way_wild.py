"""双向聚类学生化年份 wild bootstrap 的独立校准计算。"""
from collections import Counter

import numpy as np

def _cluster_index(labels):
    """把任意可比较簇标签转换为连续编号。"""
    _, inverse = np.unique(np.asarray(labels), return_inverse=True)
    return inverse, int(inverse.max()) + 1 if len(inverse) else 0


def _variance(contrast_score, groups):
    """与生产模型一致的空间＋年份−交叉项标量方差。"""
    terms = []
    for labels, count in groups:
        if count < 2:
            return np.nan
        sums = np.bincount(labels, weights=contrast_score, minlength=count)
        terms.append(float(sums @ sums) * count / (count - 1))
    return terms[0] + terms[1] - terms[2]


def year_wild_two_way(design, outcome, space, years, *, term, repetitions, seed, alpha, min_success_fraction, scalar_only=False):
    """年份 Rademacher 乘子、未受限残差及三项双向协方差学生化区间。"""
    x = np.asarray(design, dtype=float)
    y = np.asarray(outcome, dtype=float)
    n, p = x.shape
    if (y.shape != (n,) or len(space) != n or len(years) != n or not 0 <= term < p
            or repetitions < 1 or not 0 < alpha < 1 or not 0 < min_success_fraction <= 1
            or not np.isfinite(x).all() or not np.isfinite(y).all()):
        raise ValueError("双向自举输入或参数无效。")
    if n <= p or np.linalg.matrix_rank(x) < p:
        return dict(status="singular_design", requested=repetitions, success=0)
    space_id, n_space = _cluster_index(space)
    year_id, n_year = _cluster_index(years)
    intersections = space_id * n_year + year_id
    unique_cells, cell_id = np.unique(intersections, return_inverse=True)
    n_cell = len(unique_cells)
    groups = [(space_id, n_space), (year_id, n_year), (cell_id, n_cell)]
    inverse = np.linalg.inv(x.T @ x)
    projection = inverse @ x.T
    beta = projection @ y
    residual = y - x @ beta
    influence = x @ inverse[:, term]
    from src.M7.scr_cluster_scores import multiway_covariance
    _, covariance_audit = multiway_covariance(x.T @ x, x * residual[:, None],
                                               list(space), list(years))
    if covariance_audit["status"] != "available" and not (scalar_only and covariance_audit["status"] == "non_psd"):
        return dict(status="non_psd_covariance" if covariance_audit["status"] == "non_psd"
                    else covariance_audit["status"], requested=repetitions, success=0,
                    n_space=n_space, n_year=n_year,
                    minimum_eigenvalue=covariance_audit.get("minimum_eigenvalue"))
    variance = _variance(influence * residual, groups)
    if not np.isfinite(variance) or variance <= 0:
        return dict(status="invalid_original_variance", requested=repetitions, success=0,
                    n_space=n_space, n_year=n_year)
    rng = np.random.default_rng(seed)
    statistics = []
    # 用簇×年份充分统计量精确复原每次重拟合后的目标得分，避免逐次扫描全事件。
    year_scores = np.zeros((n_year, p))
    np.add.at(year_scores, year_id, x * residual[:, None])
    cell_scores = np.bincount(cell_id, weights=influence * residual, minlength=n_cell)
    cell_design = np.zeros((n_cell, p))
    np.add.at(cell_design, cell_id, influence[:, None] * x)
    cell_space = unique_cells // n_year
    cell_year = unique_cells % n_year
    cell_groups = [(cell_space, n_space), (cell_year, n_year), (np.arange(n_cell), n_cell)]
    for _ in range(repetitions):
        weights = rng.choice((-1., 1.), size=n_year)
        change = inverse @ (weights @ year_scores)
        trial_scores = weights[cell_year] * cell_scores - cell_design @ change
        trial_variance = _variance(trial_scores, cell_groups)
        if np.isfinite(trial_variance) and trial_variance > 0:
            statistics.append(change[term] / np.sqrt(trial_variance))
    result = dict(status="insufficient_bootstrap", requested=repetitions, success=len(statistics),
                  n_space=n_space, n_year=n_year, n_intersection=n_cell,
                  estimate=float(beta[term]), standard_error=float(np.sqrt(variance)),
                  minimum_eigenvalue=covariance_audit["minimum_eigenvalue"])
    if len(statistics) < repetitions * min_success_fraction:
        return result
    lower, upper = np.quantile(statistics, [alpha / 2, 1 - alpha / 2])
    result.update(status="available", ci_low=float(beta[term] - upper * np.sqrt(variance)),
                  ci_high=float(beta[term] - lower * np.sqrt(variance)))
    return result


def year_wild_two_way_fwl(design, outcome, space, years, fixed_effect_year, *,
                          term, repetitions, seed, alpha, min_success_fraction, scalar_only=False):
    """先投影年份固定效应；仅当固定效应年与乘子簇年一致时使用年份乘子。"""
    x = np.asarray(design, dtype=float)
    y = np.asarray(outcome, dtype=float)
    fixed = np.asarray(fixed_effect_year)
    clusters = np.asarray(years)
    if x.ndim != 2 or y.shape != (len(x),) or fixed.shape != (len(x),) or clusters.shape != (len(x),):
        raise ValueError("固定效应投影的输入维度不一致。")
    if not np.array_equal(fixed, clusters):
        return dict(status="fixed_effect_cluster_mismatch", requested=repetitions, success=0)
    labels, count = _cluster_index(fixed)
    sizes = np.bincount(labels, minlength=count)
    sums = np.zeros((count, x.shape[1]))
    np.add.at(sums, labels, x)
    y_sums = np.bincount(labels, weights=y, minlength=count)
    centered_x = x - (sums / sizes[:, None])[labels]
    centered_y = y - (y_sums / sizes)[labels]
    return year_wild_two_way(centered_x, centered_y, space, years, term=term, repetitions=repetitions,
                             seed=seed, alpha=alpha, min_success_fraction=min_success_fraction, scalar_only=scalar_only)


def simulate_coverage(settings, seed):
    """合成双向随机效应下检查区间覆盖与失败；结果仅为模拟诊断。"""
    rng = np.random.default_rng(seed)
    n_space = settings["n_space"]
    n_year = settings["n_year"]
    per_cell = settings["observations_per_cell"]
    outcomes = []
    bootstrap_requested = 0
    bootstrap_failed = 0
    bootstrap_skipped = 0
    status_counts = Counter()
    empty_cells = []
    cluster_sizes = []
    for _ in range(settings["simulation_repetitions"]):
        counts = (rng.poisson(per_cell, size=n_space * n_year)
                  if settings.get("unequal_counts", False)
                  else np.full(n_space * n_year, per_cell, dtype=int))
        space = np.repeat(np.repeat(np.arange(n_space), n_year), counts)
        year = np.repeat(np.tile(np.arange(n_year), n_space), counts)
        empty_cells.append(int(np.sum(counts == 0)))
        cluster_sizes.extend(np.bincount(space, minlength=n_space).tolist())
        space_sd = settings.get("exposure_space_sd", 0.)
        year_sd = settings.get("exposure_year_sd", 0.)
        if space_sd or year_sd:
            logits = (rng.normal(scale=space_sd, size=n_space)[space]
                      + rng.normal(scale=year_sd, size=n_year)[year])
            probability = np.exp(-np.logaddexp(0., -logits))
            exposure = rng.binomial(1, probability)
        else:
            exposure = rng.integers(0, 2, size=len(space))
        covariate = rng.normal(size=len(space))
        design = np.column_stack([np.ones(len(space)), exposure, covariate,
                                  *[year == value for value in range(1, n_year)]])
        noise = (rng.normal(scale=settings["space_sd"], size=n_space)[space]
                 + rng.normal(scale=settings["year_sd"], size=n_year)[year]
                 + rng.normal(scale=settings["error_sd"], size=len(space)))
        if settings.get("space_slope_sd", 0.):
            noise += exposure * rng.normal(scale=settings["space_slope_sd"], size=n_space)[space]
        if settings.get("year_slope_sd", 0.):
            noise += exposure * rng.normal(scale=settings["year_slope_sd"], size=n_year)[year]
        outcome = settings["true_effect"] * exposure + covariate + noise
        bootstrap_seed = int(rng.integers(0, 2**32))
        options = dict(repetitions=settings["bootstrap_repetitions"], seed=bootstrap_seed,
                       alpha=settings["alpha"], min_success_fraction=settings["min_success_fraction"])
        if settings.get("use_fwl", False):
            result = year_wild_two_way_fwl(design[:, 1:3], outcome, space, year, year, term=0, **options)
        else:
            result = year_wild_two_way(design, outcome, space, year, term=1, **options)
        available = result["status"] == "available"
        status_counts[result["status"]] += 1
        outcomes.append((available, available and result["ci_low"] <= settings["true_effect"] <= result["ci_high"]))
        if result["status"] in ("available", "insufficient_bootstrap"):
            bootstrap_requested += result["requested"]
            bootstrap_failed += result["requested"] - result["success"]
        else:
            bootstrap_skipped += 1
    total = len(outcomes)
    valid = sum(available for available, _ in outcomes)
    covered = sum(covered for _, covered in outcomes)
    rate = covered / total if total else None
    return dict(status="pilot_only", n_requested=total, n_interval=valid, n_covered=covered,
                status_counts=dict(sorted(status_counts.items())),
                n_bootstrap_requested=bootstrap_requested, n_bootstrap_failed=bootstrap_failed,
                n_bootstrap_skipped=bootstrap_skipped,
                mean_empty_cells=float(np.mean(empty_cells)) if total else None,
                min_space_cluster_size=min(cluster_sizes) if cluster_sizes else None,
                max_space_cluster_size=max(cluster_sizes) if cluster_sizes else None,
                coverage_including_failures=rate,
                coverage_among_valid=covered / valid if valid else None,
                coverage_mcse=float(np.sqrt(rate * (1 - rate) / total)) if total and valid else None)


def simulate_fixed_design(design, space, years, settings, seed, *, fixed_effect_year=None):
    """固定实测设计及簇分布，模拟随机簇截距和暴露斜率；仅作条件性诊断。"""
    x = np.asarray(design, dtype=float)
    space_id, n_space = _cluster_index(space)
    year_id, n_year = _cluster_index(years)
    rng = np.random.default_rng(seed)
    exposed = x[:, settings["term"]]
    covered = valid = skipped = failed = requested = 0
    status_counts = Counter()
    for _ in range(settings["simulation_repetitions"]):
        noise = (rng.normal(scale=settings["space_sd"], size=n_space)[space_id]
                 + rng.normal(scale=settings["year_sd"], size=n_year)[year_id]
                 + exposed * rng.normal(scale=settings["space_slope_sd"], size=n_space)[space_id]
                 + exposed * rng.normal(scale=settings["year_slope_sd"], size=n_year)[year_id]
                 + rng.normal(scale=settings["error_sd"], size=len(x)))
        outcome = settings["true_effect"] * exposed + noise
        bootstrap_seed = int(rng.integers(0, 2**32))
        options = dict(repetitions=settings["bootstrap_repetitions"], seed=bootstrap_seed,
                       alpha=settings["alpha"], min_success_fraction=settings["min_success_fraction"])
        if settings.get("use_fwl", False):
            if fixed_effect_year is None:
                raise ValueError("固定设计投影校准必须提供固定效应年份。")
            result = year_wild_two_way_fwl(x[:, 1:1 + settings["n_model_covariates"]], outcome, space,
                years, fixed_effect_year, term=settings["term"] - 1, **options)
        else:
            result = year_wild_two_way(x, outcome, space, years, term=settings["term"], **options)
        status_counts[result["status"]] += 1
        if result["status"] == "available":
            valid += 1
            covered += result["ci_low"] <= settings["true_effect"] <= result["ci_high"]
        if result["status"] in ("available", "insufficient_bootstrap"):
            requested += result["requested"]
            failed += result["requested"] - result["success"]
        else:
            skipped += 1
    total = settings["simulation_repetitions"]
    rate = covered / total if total else None
    return dict(status="pilot_only", n_requested=total, n_interval=valid, n_covered=covered,
                status_counts=dict(sorted(status_counts.items())),
                n_bootstrap_requested=requested, n_bootstrap_failed=failed, n_bootstrap_skipped=skipped,
                coverage_including_failures=rate,
                coverage_among_valid=covered / valid if valid else None,
                coverage_mcse=float(np.sqrt(rate * (1 - rate) / total)) if total and valid else None,
                n_event=len(x), n_space=n_space, n_year=n_year)
