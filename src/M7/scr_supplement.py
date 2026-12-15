"""事后补充分析，按冻结事件键和候序列计算。"""
from collections import defaultdict
from math import isfinite
import numpy as np
from src.M7.scr_fit_route1_models import effective_count

COV = ("season_sin", "season_cos", "smp_min", "deep_smp_min", "prior_precip_mm")


def valid(x):
    return x is not None and isfinite(x)


def cif(total):
    """离散 Aalen–Johansen。风险集耗尽时仅在无存活质量时延续平台。"""
    risk, release, competing = total
    if np.any(release + competing > risk):
        raise ValueError("竞争事件超过风险集")
    h = np.divide([release, competing], risk, out=np.zeros((2, len(risk))), where=risk > 0)
    survival = np.cumprod(1 - h.sum(axis=0))
    before = np.r_[1., survival[:-1]]
    result = np.cumsum(np.where((risk == 0) & (before > 0), np.nan, before*h[0]))
    return np.minimum(result, 1.)  # 累计浮点误差


def competing_counts(r, steps, release_first=False):
    offset = r["next_start_offset"]
    end = r["followup_observed"]
    release = r["release_time"]
    if offset is not None and offset <= 0:
        raise ValueError("下一场干旱未晚于最低候")
    compete = offset is not None and offset <= end and not (release_first and release == offset)
    if compete:
        end, release = offset, None
    return np.array([steps <= end, steps == (release or -1), (steps == end) & compete])


def support(sample):
    blocks = [r["block_id"] for r in sample]
    return dict(n_used=len(sample), n_block=len(set(blocks)),
                n_eff=effective_count(blocks) if blocks else 0.)


def supported(info, params):
    g = params["infer"]
    return (info["n_used"] >= g["min_n"] and info["n_block"] >= g["min_blocks"]
            and info["n_eff"] >= g["min_n_eff"])


def contrast(name, group, eligible, data, params):
    # 每条记录为事件、观察值、对照均值、对照数、初始百分位差。
    out = dict(analysis=name, subgroup=group, n_eligible=eligible,
               **support([d[0] for d in data]), status="not_estimable")
    if not data:
        return out
    blocks = np.unique([d[0]["block_id"] for d in data], return_inverse=True)[1]
    a,b,k,gap = np.array([d[1:] for d in data], float).T
    out.update(observed=a.mean(), reference=b.mean(), estimate=(a-b).mean(),
               n_windows=int(k.sum()), baseline_gap=gap.mean(), status="point_only")
    if supported(out, params):
        counts = np.bincount(blocks)
        sums = np.bincount(blocks, weights=a-b)
        rng = np.random.default_rng(params["random"]["seed"])
        w = rng.multinomial(len(counts), np.full(len(counts), 1/len(counts)), params["block"]["bootstrap_n"])
        draws = (w@sums)/(w@counts)
        if np.ptp(draws) > 0:
            alpha = params["multiple_testing"]["family_alpha"]/2
            lo, hi = np.quantile(draws, [alpha, 1-alpha])
            out.update(ci_low=lo, ci_high=hi, status="fixed_space_percentile")
    return out


def controls(groups, cohort, params):
    time = params["time"]
    width = time["pentads_per_year"]
    years = range(time["year_start"], time["year_end"]+1)
    end = (time["year_end"]+1-time["index_base_year"])*width
    threshold = params["q3_vertical"]["dry_percentile"]
    widths = [None, *params["recovery_checks"]["calipers"]]
    index = {r["episode_id"]:r for r in cohort}
    if len(index) != len(cohort):
        raise ValueError("匹配队列事件键重复")
    matches = defaultdict(list)
    eligible = defaultdict(int)
    for grid, events, series in groups:
        values = {x["t_abs"]:x["deep_smp"] for x in series}
        if len(values) != len(series):
            raise ValueError("同格点重复候")
        blocked = set()
        for e in events:
            blocked.update(range(e["t_s"], (e["t_e"] or end)+1))
        for e in events:
            r = index.pop(e["episode_id"])
            if r["grid_id"] != grid:
                raise ValueError("事件格点错配")
            if not r["condition_a"]:
                continue
            t, u = e["t_min"], e["t_e"]
            if u is None or u <= t or (t-1)//width + time["index_base_year"] != r["year"]:
                raise ValueError("匹配事件的最低候年份或终点不一致")
            a, b = values.get(t), values.get(u)
            eligible["all"] += 1
            if not valid(a):
                continue
            label = "dry" if a <= threshold else "wet"
            eligible[label] += 1
            if not valid(b):
                continue
            if a != r["deep_smp_min"] or (b <= threshold) != r["dry_at_end"]:
                raise ValueError("深层队列与候序列不一致")
            pool = []
            for year in years:
                shift = (year-r["year"])*width
                i, j = t+shift, u+shift
                if not shift or j > end or not blocked.isdisjoint(range(i,j+1)):
                    continue
                x,y = values.get(i), values.get(j)
                if valid(x) and valid(y):
                    pool.append((x,y))
            for cal in widths:
                pairs = [(x,y) for x,y in pool if cal is None or
                         (abs(a-x) <= cal and (a <= threshold) == (x <= threshold))]
                if pairs:
                    n = len(pairs)
                    item = (r, b <= threshold, sum(y <= threshold for x,y in pairs)/n,
                            n, a-sum(x for x,y in pairs)/n)
                    for key in ("all",label):
                        matches[cal,key].append(item)
    if index:
        raise ValueError("对照缺少事件主表记录")
    return [contrast("season" if cal is None else f"caliper_{cal}", key, eligible[key],
                     matches[cal,key], params) for cal in widths for key in ("all","dry","wet")]


def regress(name, sample, exposure, outcome, labels, params):
    rows = [r for r in sample if all(valid(r[k]) for k in (*COV,"year",outcome,exposure))]
    info = support(rows)
    groups = {r[exposure] for r in rows}
    codes = sorted(groups-{0}) if labels else [None]
    estimates = {}
    if rows and (not labels or 0 in groups) and codes:
        years = sorted({r["year"] for r in rows})[1:]
        x = np.array([[1., *([r[exposure]==k for k in codes] if labels else [r[exposure]]),
                       *(r[k] for k in COV), *(r["year"]==y for y in years)] for r in rows])
        beta, _, rank, _ = np.linalg.lstsq(x, [r[outcome] for r in rows], rcond=None)
        if rank == x.shape[1] and len(rows) > rank:
            estimates = dict(zip(codes,beta[1:]))
    arms = {}
    if labels or exposure == "early_extreme":
        arms = {g:supported(support([r for r in rows if r[exposure]==g]),params) for g in groups}
    for k in (range(8) if labels else [None]):
        value = estimates.get(k)
        status = "not_estimable" if value is None else ("exploratory" if supported(info,params) else "low_support")
        if status == "exploratory" and arms and not (arms.get(0) and arms.get(k if labels else 1)):
            status = "low_support"
        if k == 0 and 0 in groups:
            status = "reference"
        yield dict(analysis=name, subgroup=str(k) if labels else "all", n_eligible=len(sample),
                   **info, n_group=sum(r[exposure]==k for r in rows) if labels else len(rows),
                   estimate=value,status=status)


def landmark(cohort, risk, params):
    last = {}
    for row in risk:
        k = row["episode_id"]
        if k not in last or row["followup_pentad"] > last[k]["followup_pentad"]:
            last[k] = row
    cut = params["q3_vertical"]["exposure_end"]
    horizon = params["q3_vertical"]["followup"]
    sample = []
    eligible = [r for r in cohort if r["risk_eligible"]]
    eligible_ids = {r["episode_id"] for r in eligible}
    if len(eligible_ids) != len(eligible) or last.keys() != eligible_ids:
        raise ValueError("根区逐候风险表与固定窗入组事件不一致")
    for flag, group in ((True,"extreme"),(False,"ordinary"),(None,"unknown")):
        arm = [r for r in eligible if r["early_extreme"] == flag]
        early = before = after = late = 0
        known = []
        for r in arm:
            z = last[r["episode_id"]]
            t = z["followup_pentad"]
            if z["recovery_event"] and t <= cut:
                early += 1
            elif t < horizon and not z["recovery_event"]:
                if t < cut:
                    before += 1
                else:
                    after += 1
            else:
                y = int(z["recovery_event"] and t <= horizon)
                late += y
                known.append(dict(r, recovered=y))
        if flag is not None:
            sample.extend(known)
        yield dict(analysis="landmark_flow",subgroup=group,n_eligible=len(arm), **support(known),
                   n_early=early,n_censored=before+after,n_late=late,
                   n_at_landmark=len(known)+after,n_censored_before=before,n_censored_after=after,
                   estimate=late/len(known) if known else None,status="flow")
    yield from regress("landmark_adjusted",sample,"early_extreme","recovered",False,params)
