"""计算深层亏缺转移、双起点解除曲线、同期水量及降水锚点桥接。"""
from bisect import bisect_right
from collections import defaultdict
from math import isfinite

import numpy as np

from src.M5.scr_derive_outcomes import event_window

from src.M7.scr_fit_route1_models import effective_count
from src.M7.scr_vertical_estimates import estimate_storage_difference


def finite(value):
    return value is not None and isfinite(value)


def complete_sum(values):
    values = list(values)
    return sum(values) if values and all(map(finite, values)) else None


def climate_zone(rows, params):
    """使用背景期完整格点降水与潜在蒸散之比；缺候保留未知。"""
    first, last = params["covariates"]["climate_years"]
    sample = [r for r in rows if first <= r["year"] <= last]
    expected = (last-first+1)*params["time"]["pentads_per_year"]
    if len({(r["year"], r["pentad"]) for r in sample}) != expected:
        return None, "unknown"
    rain = complete_sum(r["p_mm"] for r in sample)
    pet = complete_sum(r["pet_loss_mm"] for r in sample)
    if rain is None or pet is None or pet <= 0:
        return None, "unknown"
    ai = rain/pet
    edges = params["q3_vertical"]["ai_breaks"]
    index = bisect_right(edges, ai)
    lower = edges[index-1] if index else 0
    upper = edges[index] if index < len(edges) else "inf"
    return ai, f"[{lower},{upper})"


def trajectory(series, anchor, last, threshold, horizon, definition, next_start):
    """返回最后有效候、首次达到终点的候数及截断原因。"""
    previous_wet = False
    for step in range(1, horizon+1):
        t = anchor+step
        if definition == "net_censor_next" and next_start is not None and t >= next_start:
            return step-1, None, "next_event"
        value = series.get(t, {}).get("deep_smp")
        if not finite(value):
            return step-1, None, "series_end" if t > last else "missing"
        if definition == "before_next" and next_start is not None and t >= next_start:
            return step, None, "next_event"
        wet = value > threshold
        if wet and (definition != "two_wet" or previous_wet):
            return step, step, "released"
        previous_wet = wet
    return horizon, None, "window_end"


def support(rows):
    return dict(n_grid=len({r["grid_id"] for r in rows}), n_block=len({r["block_id"] for r in rows}),
                n_eff=effective_count([r["block_id"] for r in rows]) if rows else 0.)


def curve(rows, key, horizon, params):
    """按空间块汇总风险集和首次解除事件，缺测在最后有效候删失。"""
    blocks = sorted({r["block_id"] for r in rows})
    index = {b:i for i,b in enumerate(blocks)}
    competing = key[1] == "before_next"
    counts = np.zeros((len(blocks), 3 if competing else 2, horizon))
    reasons = defaultdict(int)
    for row in rows:
        observed, released, reason = row["tracks"][key]
        block = index[row["block_id"]]
        counts[block, 0, :observed] += 1
        if released is not None:
            counts[block, 1, released-1] += 1
        else:
            reasons[observed, reason] += 1
            if competing and reason == "next_event":
                counts[block, 2, observed-1] += 1

    def survival(totals):
        if competing:
            from src.M7.scr_supplement import cif
            return 1-cif(totals)
        risk, released = totals
        hazard = np.divide(released, risk, out=np.full_like(risk, np.nan), where=risk > 0)
        surv = np.cumprod(1-hazard)
        if np.any(surv == 0):
            surv[np.argmax(surv == 0):] = 0
        return surv

    totals = counts.sum(axis=0)
    surv = survival(totals)
    info = support(rows)
    boot = []
    gates = params["infer"]
    if len(rows) >= gates["min_n"] and len(blocks) >= gates["min_blocks"] and info["n_eff"] >= gates["min_n_eff"]:
        rng = np.random.default_rng(params["random"]["seed"])
        for weights in rng.multinomial(len(blocks), np.full(len(blocks), 1/len(blocks)), params["block"]["bootstrap_n"]):
            boot.append(1-survival(np.einsum("b,bij->ij", weights, counts)))
    for step in range(horizon+1):
        j = step-1
        samples = [v[j] for v in boot if step and finite(v[j])]
        low = high = None
        if len(set(samples)) > 1 and len(samples) >= params["block"]["bootstrap_n"]*params["block"]["bootstrap_min_success_fraction"]:
            alpha = params["multiple_testing"]["family_alpha"]
            low, high = np.quantile(samples, [alpha/2, 1-alpha/2])
        reached = np.flatnonzero(surv[:step] <= .5)
        mean = 1+sum(surv[:j]) if step else 0.
        yield dict(step=step, n_event=len(rows), **info, n_at_risk=int(totals[0,j]) if step else len(rows),
                   n_released=int(totals[1,j]) if step else 0,
                   **{"n_"+reason:reasons[step,reason] for reason in ("missing","series_end","next_event","window_end")},
                   probability=1-surv[j] if step and finite(surv[j]) else (None if step else 0.),
                   median_step=int(reached[0]+1) if len(reached) else None,
                   restricted_mean=mean if finite(mean) else None, ci_low=low, ci_high=high)


def extend_vertical(cohort, groups, params):
    """从逐格点完整候序列构建事件扩展与分层结果。"""
    settings = params["q3_vertical"]
    early, end = settings["exposure_end"], settings["followup"]
    horizon = max(settings["extended_followup"])
    threshold = settings["dry_percentile"]
    by_id = {r["episode_id"]:r for r in cohort}
    if len(by_id) != len(cohort):
        raise ValueError("深层水队列含重复事件键")
    extended = []
    for _, events, rows in groups:
        by_support = defaultdict(dict)
        for r in rows:
            series = by_support[r["product_combo"], r["support_id"]]
            if r["t_abs"] in series:
                raise ValueError("深层水扩展遇到重复候")
            series[r["t_abs"]] = r
        climates = {key:climate_zone(series.values(), params) for key,series in by_support.items()}
        ends = {key:max(series) for key,series in by_support.items()}
        for e in events:
            key = e["product"], e["support_id"]
            series = by_support[key]
            ai, zone = climates[key]
            r = dict(by_id.pop(e["episode_id"]))
            start, terminal = e["t_min"], e["t_e"]
            initial = r["deep_smp_min"]
            dry = initial <= threshold if finite(initial) else None
            fr = None
            if e["route1_FR_eligible"] and e.get("F_R") is not None:
                fr = e["F_R_subtype"] in params["fr"]["h1_uses"]
            r.update(ai=ai, ai_zone=zone, initial_dry=dry, fr_pre_sync=fr, tracks={},
                     onset_step=None, onset_status="ineligible")
            r["storage_endpoint_status"] = r.get("storage_endpoint_status")
            r["followup_target_year"] = r["year"] + (e["t_min_pentad"]-1+end)//params["time"]["pentads_per_year"]
            r["overlap_pentads"] = None
            if terminal is not None:
                fr_window = event_window(params["fr"]["window"],start,terminal)
                r["overlap_pentads"] = len(set(fr_window).intersection(range(start+1,start+early+1)))
            for field, source, begin, stop in (("early_p_mm","p_mm",1,early),
                    ("window_p_mm","p_mm",early+1,end), ("surface_runoff_mm","runoff_surface_mm",early+1,end)):
                r[field] = complete_sum(series.get(start+t, {}).get(source) for t in range(begin,stop+1))
            if r["condition_a"] and dry is False:
                r["onset_status"] = "no_onset"
                for t in range(start+1,terminal+1):
                    value = series.get(t, {}).get("deep_smp")
                    if not finite(value):
                        r["onset_status"] = "unknown"
                        break
                    if value <= threshold:
                        r.update(onset_step=t-start, onset_status="observed")
                        break
            anchors = []
            if dry and r["risk_eligible"]:
                anchors.append(("minimum",start))
            if r["condition_a"] and r["dry_at_end"]:
                anchors.append(("recovery",terminal))
            next_start = None if r["next_start_offset"] is None else start+r["next_start_offset"]
            for anchor, time in anchors:
                for definition in ("first_wet","two_wet","before_next","net_censor_next"):
                    r["tracks"][anchor,definition] = trajectory(series,time,ends[key],threshold,horizon,definition,next_start)
            for anchor, time in anchors:
                # 需要观察至次年首候；首次解除早于该候时可明确未持续跨年。
                to_new_year = params["time"]["pentads_per_year"] - series[time]["pentad"] + 1
                observed, released, _ = r["tracks"][anchor,"first_wet"]
                cross = None
                if to_new_year <= horizon:
                    if released is not None and released <= to_new_year:
                        cross = False
                    elif observed >= to_new_year:
                        cross = True
                r["cross_year_"+anchor] = cross
            extended.append(r)
    if by_id:
        raise ValueError("深层水队列含无事件主表匹配的记录")
    curves, summaries = [], []
    strata = defaultdict(list)
    for r in extended:
        for key in (("region","all"),("land_cover",str(r["land_cover"])),("ai_zone",r["ai_zone"])):
            strata[key].append(r)
    for (stratum,level), rows in strata.items():
        tags = dict(stratum=stratum,level=level)
        tracks = defaultdict(list)
        for r in rows:
            for anchor,definition in r["tracks"]:
                tracks[anchor,definition,"all"].append(r)
                if anchor == "recovery":
                    label = {True:"initially_dry",False:"delayed",None:"unknown"}[r["initial_dry"]]
                    tracks[anchor,definition,label].append(r)
        for (anchor,definition,subgroup), sample in tracks.items():
            curves.extend(dict(row, **tags,anchor=anchor,definition=definition,subgroup=subgroup)
                          for row in curve(sample,(anchor,definition),horizon,params))
        summaries.extend(dict(row, **tags) for row in summarize(rows, params))
    return dict(q3_extended_event=extended,q3_extended_curve=curves,q3_extended_summary=summaries)


def block_ratio(sample, numerator, denominator, params):
    """按同一事件分母作比值，重抽空间块时同步累加分子分母。"""
    bins = defaultdict(lambda: np.zeros(2))
    for r in sample:
        bins[r["block_id"]] += (r[numerator], r[denominator] if denominator else 1.)
    if not bins:
        return None, {}
    totals = np.stack(list(bins.values()))
    num, den = totals.sum(axis=0)
    if den <= 0:
        return None, {}
    info = support(sample)
    gate = params["infer"]
    if len(sample)<gate["min_n"] or len(bins)<gate["min_blocks"] or info["n_eff"]<gate["min_n_eff"]:
        return num/den, {}
    repetitions = params["block"]["bootstrap_n"]
    rng = np.random.default_rng(params["random"]["seed"])
    weights = rng.multinomial(len(bins), np.full(len(bins),1/len(bins)),repetitions)
    nums, dens = (weights @ totals).T
    draws = nums[dens>0]/dens[dens>0]
    if len(draws)<repetitions*params["block"]["bootstrap_min_success_fraction"] or np.unique(draws).size<2:
        return num/den, {}
    alpha = params["multiple_testing"]["family_alpha"]
    lo,hi = np.quantile(draws,[alpha/2,1-alpha/2])
    return num/den, dict(ci_low=lo,ci_high=hi)


def incremental_fraction(sample, exposure, params):
    """同一设计矩阵同时拟合水量差，以成对空间块重抽检查降水差分母。"""
    if not sample or min(sum(bool(r[exposure]) for r in sample),
                         sum(not r[exposure] for r in sample)) < params["infer"]["min_event_per_arm"]:
        return None, {}
    years = sorted({r["year"] for r in sample})[1:]
    blocks = defaultdict(list)
    for row in sample:
        blocks[row["block_id"]].append(row)
    info = support(sample)
    if (len(blocks) < params["infer"]["min_blocks"] or info["n_eff"] < params["infer"]["min_n_eff"]
            or len(sample) < params["infer"]["min_n"]):
        return None, {}
    xy = []
    for group in blocks.values():
        x = np.asarray([[1.,r[exposure],r["season_sin"],r["season_cos"],r["smp_min"],r["deep_smp_min"],
                         r["prior_precip_mm"],*(r["year"]==y for y in years)] for r in group])
        y = np.asarray([[r["storage_change_mm"],r["window_p_mm"]] for r in group])
        xy.append(x.T @ np.column_stack((x,y)))
    stats = np.stack(xy)
    def differences(total):
        gram = total[:,:-2]
        if np.linalg.matrix_rank(gram) == len(gram):
            return np.linalg.solve(gram,total[:,-2:])[1]
        return None
    point = differences(stats.sum(axis=0))
    if point is None or point[1] == 0:
        return None, {}
    rng = np.random.default_rng(params["random"]["seed"])
    n = len(blocks)
    weights = rng.multinomial(n,np.full(n,1/n),params["block"]["bootstrap_n"])
    draws = [differences(total) for total in np.einsum("rb,bij->rij",weights,stats)]
    draws = np.asarray([d for d in draws if d is not None and np.all(np.isfinite(d)) and d[1] != 0])
    if len(draws) < len(weights)*params["block"]["bootstrap_min_success_fraction"]:
        return None, {}
    alpha = params["multiple_testing"]["family_alpha"]
    tails = [alpha/2,1-alpha/2]
    low,high = np.quantile(draws[:,1],tails)
    if low <= 0 <= high:
        return None, {}
    lo,hi = np.quantile(draws[:,0]/draws[:,1],tails)
    return point[0]/point[1],dict(ci_low=lo,ci_high=hi)


def summarize(rows, params):
    """对齐调整样本与分母，比较两个降水锚点并保留未知桥接格。"""
    def record(metric, sample, value, exposure="none", arm="all", **extra):
        return dict(metric=metric, n_used=len(sample), estimate=value, exposure=exposure,
                    arm=arm, **support(sample), **extra)
    recovered = [r for r in rows if r["condition_a"]]
    for name, sample in (("dry_at_recovery", recovered),
                         ("delayed_at_recovery",[r for r in recovered if r["initial_dry"] is False])):
        known = [r for r in sample if r["dry_at_end"] is not None]
        point, interval = block_ratio(known,"dry_at_end",None,params)
        yield record(name,known,point,**interval)
    for anchor in ("minimum","recovery"):
        field = "cross_year_"+anchor
        known = [r for r in rows if r.get(field) is not None]
        point, interval = block_ratio(known,field,None,params)
        yield record(field,known,point,**interval)
    for early in (True,False,None):
        for fr in (True,False,None):
            cell = [r for r in recovered if r["early_extreme"] is early and r["fr_pre_sync"] is fr]
            yield record("bridge_count",cell,len(cell),str(early),str(fr))
    predictors = ("season_sin","season_cos","smp_min","deep_smp_min","prior_precip_mm","year")
    base = [r for r in rows if r["risk_eligible"] and r["early_extreme"] is not None
            and finite(r["storage_change_mm"]) and all(finite(r[k]) for k in predictors)]
    common = [r for r in base if r["condition_a"] and r["fr_pre_sync"] is not None]
    for label, flag, pool in (("early","early_extreme",base),("early_common","early_extreme",common),
                              ("fr_common","fr_pre_sync",common)):
        for arm in (True,False):
            group = [r for r in pool if bool(r[flag]) == arm]
            for metric in ("early_p_mm","window_p_mm","surface_runoff_mm","storage_change_mm"):
                sample = [r for r in group if finite(r[metric])]
                point, interval = block_ratio(sample,metric,None,params)
                yield record(metric,sample,point,label,str(arm),**interval)
            for name,field in (("net_storage_fraction","storage_change_mm"),("surface_runoff_fraction","surface_runoff_mm")):
                sample = [r for r in group if finite(r[field]) and finite(r["window_p_mm"])]
                point, interval = block_ratio(sample,field,"window_p_mm",params)
                yield record(name,sample,point,label,str(arm),**interval)
                wet = [r for r in sample if r["window_p_mm"] > 0]
                ratios = [r[field]/r["window_p_mm"] for r in wet]
                for quantile in (.25,.5,.75):
                    yield record(f"{name}_q{quantile:g}",wet,np.quantile(ratios,quantile) if ratios else None,label,str(arm))
                yield record(name+"_zero_rain_count",sample,sum(r["window_p_mm"] == 0 for r in sample),label,str(arm))
        complete = [r for r in pool if finite(r["window_p_mm"])]
        point, interval = incremental_fraction(complete,flag,params)
        yield record("incremental_net_storage_fraction",complete,point,label,"contrast",**interval)
        for field in ("early_p_mm","window_p_mm","storage_change_mm","surface_runoff_mm"):
            sample = [dict(r,early_extreme=r[flag],storage_change_mm=r[field]) for r in pool if finite(r[field])]
            fit = estimate_storage_difference(sample,params)
            yield record("adjusted_"+field,sample,fit["estimate"],label,"contrast",
                         ci_low=fit["ci_low"],ci_high=fit["ci_high"],n_exposed=fit["n_exposed"],n_unexposed=fit["n_unexposed"])
