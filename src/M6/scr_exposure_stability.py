"""脚本名：scr_exposure_stability.py（M6 · 暴露稳定性）。
功能：按原有效年报告逐年留一，不改变5/5或4/5资格。
作者：Codex。版本：2026-11-27。
输入：年度植被表、事件暴露、参数；输出：逐暴露簇诊断表。
日志与文件由统一入口负责；运行：workflow.run_module M6。
"""
import json
from collections import defaultdict
from math import isfinite
from src.M5.scr_derive_outcomes import sen_slope


def exposure_loss_by_stratum(baseline, candidate, blocks):
    """按事件年、地类和空间块统计LAI资格与处理损失，不将簇数当事件数。"""
    left={r["episode_id"]: r for r in baseline}
    right={r["episode_id"]: r for r in candidate}
    if len(left)!=len(baseline) or len(right)!=len(candidate) or left.keys()!=right.keys():
        raise ValueError("LAI分层损失审计要求两套暴露事件一一对应。")
    groups=defaultdict(list)
    for key,a in left.items():
        b=right[key]
        if any(a.get(field)!=b.get(field) for field in ("grid_id", "year", "land_cover", "LAI_in_exposure_period", "LAI_window_eligible")):
            raise ValueError("LAI分层损失审计的事件身份或原始资格不一致。")
        block=blocks.get(a["grid_id"])
        if block is None:
            raise ValueError("LAI分层损失审计缺少空间块。")
        groups[(a["year"],str(a.get("land_cover") or "unknown"),str(block))].append((a,b))
    output=[]
    for (year,land_cover,block),pairs in sorted(groups.items()):
        eligible=[(a,b) for a,b in pairs if a.get("LAI_in_exposure_period")]
        def count(field, side):
            selected=[pair[side] for pair in eligible if pair[side].get(field)]
            return len(selected),len({(r["grid_id"],r["year"]) for r in selected})
        n_window,n_window_clusters=count("LAI_window_eligible",0)
        n_baseline,n_baseline_clusters=count("exposure_complete_L",0)
        n_candidate,n_candidate_clusters=count("exposure_complete_L",1)
        baseline_lai=[a for a,_ in eligible if a.get("denoise_status")=="passed"]
        candidate_lai=[b for _,b in eligible if b.get("denoise_status")=="passed"]
        output.append(dict(year=year,land_cover=land_cover,block_id=block,n_event=len(pairs),
            n_in_period=len(eligible),n_window=n_window,n_window_clusters=n_window_clusters,
            n_baseline_lai_computable=len(baseline_lai),n_candidate_lai_computable=len(candidate_lai),
            n_baseline_covariate_excluded=sum(not r.get("exposure_complete_L") for r in baseline_lai),
            n_candidate_covariate_excluded=sum(not r.get("exposure_complete_L") for r in candidate_lai),
            n_baseline_complete_L=n_baseline,n_baseline_clusters=n_baseline_clusters,
            n_candidate_complete_L=n_candidate,n_candidate_clusters=n_candidate_clusters,
            n_lost_after_denoise=sum(bool(a.get("exposure_complete_L")) and not b.get("exposure_complete_L") for a,b in eligible),
            n_gained_after_denoise=sum(not a.get("exposure_complete_L") and bool(b.get("exposure_complete_L")) for a,b in eligible),
            analysis_role="posthoc_exposure_support_audit"))
    return output


def exposure_stability(annual, exposures, events, params):
    """返回原斜率和每个删去年份的斜率；不自动排除影响大的事件。"""
    settings=params["lai"];lookup={}
    for r in annual:
        if (r["vegetation_product"]!="mcd15a3h" or not r["annual_valid"]
                or r["mask_version"]!=settings["mask_version"] or r["qc_version"]!=settings["qc_version"]
                or r.get("denoise_status")=="failed" or r["vegetation_annual_mean"] is None
                or not isfinite(r["vegetation_annual_mean"])
                or any(r.get(field) is None or not isfinite(r[field]) or not settings[minimum]<=r[field]<=1
                       for field,minimum in (("temporal_coverage","annual_time_cover_min"),
                                             ("spatial_coverage","annual_space_cover_min")))):
            continue
        key=(r["grid_id"],r["year"],r["phenology_mode"])
        if key in lookup:raise ValueError("LAI留一诊断存在重复格点年及物候模式。")
        lookup[key]=r["vegetation_annual_mean"]
    modes={event["episode_id"]:event["phenology_mode"] for event in events}
    if len(modes)!=len(events):raise ValueError("LAI留一诊断事件身份重复。")
    seen, result = set(), []
    for row in exposures:
        if row["episode_id"] not in modes:raise ValueError("LAI留一诊断缺少事件物候模式。")
        key = row["grid_id"], row["year"], modes[row["episode_id"]]
        if key in seen or row["LAI_trend"] is None:
            continue
        seen.add(key)
        years = json.loads(row["LAI_valid_years"])
        for omitted in years:
            values = [(year, lookup[row["grid_id"], year, key[2]]) for year in years if year != omitted]
            value = sen_slope(values) if len(values) >= 2 else None
            result.append(dict(grid_id=key[0], year=key[1], phenology_mode=key[2], omitted_year=omitted,
                full_trend=row["LAI_trend"], leave_one_trend=value,
                sign_changed=value is not None and value*row["LAI_trend"] < 0,
                analysis_role="diagnostic_only"))
    return result


def phenology_support_audit(exposures, events, phenology, params):
    """标记LAI窗口可能依赖事件年或更晚物候支撑，不改写既有主分析。"""
    from collections import defaultdict
    event_mode={r["episode_id"]:r.get("phenology_mode") for r in events}
    by_grid=defaultdict(list)
    for row in phenology:
        by_grid[row["grid_id"],row["phenology_mode"]].append(row)
    seen=set();output=[]
    for row in exposures:
        mode=event_mode.get(row["episode_id"])
        key=(row["grid_id"],row["year"],mode)
        if key in seen or not row["LAI_window_eligible"]:continue
        seen.add(key)
        years=json.loads(row["LAI_valid_years"])
        records=by_grid.get((row["grid_id"],mode),[])
        valid=[r for r in records if r.get("phenology_qc_status")=="passed" and not r.get("phenology_fallback")]
        future=sum(r["year"]>=row["year"] for r in valid)
        earlier=sum(r["year"]<row["year"] for r in valid)
        window=[r for r in records if r["year"] in years]
        fallback=sum(bool(r.get("phenology_fallback")) for r in window)
        dynamic=mode!="fixed_season"
        output.append(dict(grid_id=row["grid_id"],year=row["year"],phenology_mode=mode,
            n_lai_years=len(years),n_phenology_rows=len(window),n_fallback_years=fallback,
            n_valid_phenology_before_event=earlier,n_valid_phenology_event_or_later=future,
            fallback_may_use_later_phenology=dynamic and fallback>0 and future>0,
            threshold_may_use_later_phenology=dynamic and future>0 and earlier<params["phenology"]["valid_years_min"],
            landcover_mask_may_use_later_years=row["year"]<=params["mask"]["valid_year_end"],
            analysis_role="support_audit_not_sample_exclusion"))
    return output
