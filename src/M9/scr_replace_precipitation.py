"""在冻结根区事件上使用替代产品的降水候序列重算 Q3 暴露。"""
from collections import defaultdict
from itertools import groupby
from math import isfinite

import numpy as np

from src.M5.scr_derive_outcomes import precip_qualifies


def replace_precipitation(events, cohort, batches, params):
    """输入按网格与支撑排序的候记录；保留原事件、深层状态、终点及空间块。"""
    settings = params["clim"]
    first, last = settings["base_window"]
    count = params["time"]["pentads_per_year"]
    width = params["q3_vertical"]["exposure_end"]
    by_event = {r["episode_id"]: r for r in cohort}
    groups = defaultdict(list)
    for event in events:
        groups[event["grid_version"], event["grid_id"], event["support_id"]].append(event)
    replaced = []
    for key, records in groupby(batches, key=lambda r: (r["grid_version"], r["grid_id"], r["support_id"])):
        group = groups.pop(key, [])
        if not group:
            continue
        series, pools = {}, defaultdict(list)
        for row in records:
            t = row["t_abs"]
            if t in series:
                raise ValueError(f"替代降水候重复：{key} {t}")
            rain = row["p_mm"]
            rain = rain if rain is not None and isfinite(rain) and rain >= 0 else None
            series[t] = (row["pentad"], rain)
            if rain is not None and first <= row["year"] <= last:
                position = (row["year"]-first)*count + row["pentad"]-1
                for offset in settings["pentad_pool"]:
                    center = position-offset
                    if 0 <= center < (last-first+1)*count:
                        pools[1+center%count].append(rain)
        thresholds = {}
        by_length = defaultdict(list)
        for pentad, values in pools.items():
            if len(values) >= settings["min_n"] and sum(v > 0 for v in values) >= settings["p95_min_nonzero_n"]:
                by_length[len(values)].append((pentad, values))
        for group_values in by_length.values():
            quantiles = np.percentile(np.asarray([values for _, values in group_values]),
                                      params["fr"]["percentile"], axis=1)
            for (pentad, _), value in zip(group_values, quantiles):
                if value > 0:
                    thresholds[pentad] = float(value)
        for event in group:
            start = event["t_min"]
            flags = []
            for t in range(start+1, start+width+1):
                p, rain = series.get(t, (None, None))
                flags.append(precip_qualifies(dict(p_mm=rain, p95_mm=thresholds.get(p),
                                                  p95_usable=p in thresholds), params["fr"]["min_p_mm"]))
            prior = [series.get(t, (None, None))[1] for t in range(start-width+1, start+1)]
            def rain_sum(begin, stop):
                values = [series.get(start+t, (None,None))[1] for t in range(begin,stop+1)]
                return None if None in values else sum(values)
            replaced.append(dict(by_event[event["episode_id"]], rain_support_matched=True,
                                 early_p_mm=rain_sum(1,width), window_p_mm=rain_sum(width+1,params["q3_vertical"]["followup"]),
                                 early_extreme=None if None in flags else any(flags),
                                 prior_precip_mm=None if None in prior else sum(prior)))
    for group in groups.values():
        replaced.extend(dict(by_event[e["episode_id"]], rain_support_matched=False, early_p_mm=None, window_p_mm=None, early_extreme=None, prior_precip_mm=None) for e in group)
    return replaced
