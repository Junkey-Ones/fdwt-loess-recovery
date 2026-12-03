"""构建深层水研究全事件队列。由统一 M6 入口调用。"""
from math import cos, isfinite, pi, sin


def baseline_covariates(events, static, params):
    """按既有 Q1/Q2 口径连接地类、地形、背景气候及事件起始季节。"""
    for e in events:
        phase = 2*pi*(e["t_s_pentad"]-1)/params["time"]["pentads_per_year"]
        values = dict(static.get(e["grid_id"], {}), land_cover=e.get("land_cover"),
                      active_window_length_L=e.get("active_window"), pentad_sin=sin(phase),
                      pentad_cos=cos(phase), year_centered_2000=e["year"]-params["time"]["index_base_year"])
        missing = [name for name in params["covariates"]["core"] if values.get(name) is None
                   or (name != "land_cover" and not isfinite(values[name]))]
        yield dict(values, episode_id=e["episode_id"], grid_id=e["grid_id"], year=e["year"],
                   exposure_version="vertical", core_covariate_missing_reason="；".join(missing))


def build_vertical_cohort(events, states, blocks, params):
    """按事件主键一对一连接，保留降水未知及未恢复事件。"""
    by_id = {row["episode_id"]: row for row in states}
    if len(by_id) != len(states):
        raise ValueError("深层状态表事件键重复。")
    joined = []
    for event in events:
        key = event["episode_id"]
        if key not in by_id:
            raise ValueError(f"事件缺少唯一的深层状态：{key}")
        phase = 2 * pi * (event["t_min_pentad"] - 1) / params["time"]["pentads_per_year"]
        joined.append(dict(by_id.pop(key), grid_id=event["grid_id"], block_id=blocks[event["grid_id"]],
                           year=event["t_min_year"], cluster_year=event["t_s_year"],
                           season_sin=sin(phase), season_cos=cos(phase), smp_min=event["smp_min"],
                           land_cover=event.get("land_cover"), condition_a=event["route1_A_eligible"],
                           risk_eligible=event["recovery_risk_eligible"]))
    if by_id:
        raise ValueError("深层状态表含有事件库之外的记录。")
    return joined
