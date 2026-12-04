"""逐事件提取第四层亏缺、连续随访与固定降水窗。由统一 M5 入口调用。"""
from math import isfinite
from bisect import bisect_right

from src.M5.scr_derive_outcomes import precip_qualifies


def derive_vertical_state(events, pentads, params):
    """在同一产品、格点与支撑内计算事件结局，首次缺测终止连续随访。"""
    series = {row["t_abs"]: row for row in pentads}
    if len(series) != len(pentads):
        raise ValueError("深层结局输入存在重复候。")
    settings = params["q3_vertical"]
    threshold = settings["dry_percentile"]
    horizon, early = settings["followup"], settings["exposure_end"]
    last_time = max(series, default=None)
    if not 0 < early < horizon:
        raise ValueError("降水暴露窗必须在随访终点之前结束。")

    def value(time, field):
        number = series.get(time, {}).get(field)
        return number if number is not None and isfinite(number) else None

    events = list(events)
    starts = sorted(e["t_s"] for e in events)
    for event in events:
        start, end = event["t_min"], event["t_e"]
        baseline, terminal = value(start, "deep_smp"), value(end, "deep_smp")
        continuous = None
        if end is not None:
            states = [value(t, "deep_smp") for t in range(start, end + 1)]
            if any(x is not None and x > threshold for x in states):
                continuous = False
            elif None not in states:
                continuous = True
        duration, release = 0, None
        sustained_release, sustained_duration = None, 0
        status = "baseline_unknown" if baseline is None else "baseline_not_dry"
        if baseline is not None and baseline <= threshold and event["recovery_risk_eligible"]:
            status = "administrative"
            previous_wet = False
            for step in range(1, horizon + 1):
                current = value(start + step, "deep_smp")
                if current is None:
                    break
                sustained_duration = step
                if current > threshold and previous_wet:
                    sustained_release = step
                    break
                previous_wet = current > threshold
            for step in range(1, horizon + 1):
                current = value(start + step, "deep_smp")
                if current is None:
                    status = "missing" if last_time is not None and start + step <= last_time else "series_end"
                    break
                duration = step
                if current > threshold:
                    status, release = "released", step
                    break
        elif baseline is not None and baseline <= threshold:
            status = "ineligible"
        flags = [precip_qualifies(series.get(start + step, {}), params["fr"]["min_p_mm"])
                 for step in range(1, early + 1)]
        initial, final = (value(start + step, "sm_deep_mm") for step in (early, horizon))
        endpoint_status = ("observed" if initial is not None and final is not None else
                           "series_end" if last_time is not None and start+horizon > last_time and initial is not None
                           else "missing")
        early_rain = [value(start+t, "p_mm") for t in range(1,early+1)]
        later_rain = [value(start+t, "p_mm") for t in range(early+1,horizon+1)]
        prior = [value(start - step, "p_mm") for step in range(early)]
        next_index = bisect_right(starts, event["t_s"])
        next_start = starts[next_index] if next_index < len(starts) else None
        yield dict(episode_id=event["episode_id"], deep_smp_min=baseline, deep_smp_end=terminal,
                   storage_endpoint_status=endpoint_status, early_p_mm=None if None in early_rain else sum(early_rain),
                   window_p_mm=None if None in later_rain else sum(later_rain), next_start_offset=None if next_start is None else next_start-start,
                   dry_at_end=None if terminal is None else terminal <= threshold,
                   continuously_dry_at_end=continuous, followup_observed=duration,
                   sustained_observed=sustained_duration, sustained_release=sustained_release,
                   release_time=release, followup_status=status,
                   early_extreme=None if None in flags else any(flags),
                   storage_change_mm=None if initial is None or final is None else final-initial,
                   prior_precip_mm=None if None in prior else sum(prior))
