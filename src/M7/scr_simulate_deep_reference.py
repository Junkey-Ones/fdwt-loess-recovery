"""脚本名：scr_simulate_deep_reference.py（M7 · 合成深层水参考）。

功能：为合成格点、事件起始候和基准年生成可复现的深层水并计算生产口径百分位。
作者：Codex。版本：2026-11-29。输入：登记种子、格点、情景、年份与合成范围。
输出：逐年原始深层水与基准百分位；由模拟校准调用，不读写数据。
运行：通过 workflow.run_module 的M7模拟校准或对应合成测试。
"""
from functools import lru_cache
import numpy as np
from src.M3.scr_build_climatology import gringorten
from src.M6.scr_validate_denoise import stable_seed


@lru_cache(maxsize=4096)
def synthetic_deep_reference(grid_id, event_slot, scenario, repetition, seed, first_year, last_year,
                             minimum_mm, maximum_mm, gringorten_a, gringorten_b, normal_p_eps):
    """每个格点与起始候生成一组独立年度水量，按M6同候基准计算百分位。"""
    if (not grid_id or not isinstance(event_slot,int) or isinstance(event_slot,bool) or event_slot<1 or first_year>=last_year
            or not np.isfinite(minimum_mm) or not np.isfinite(maximum_mm) or minimum_mm>=maximum_mm):
        raise ValueError("合成深层水参考参数无效。")
    rng=np.random.default_rng(stable_seed(seed,"simulation_deep",scenario,repetition,grid_id,event_slot))
    values=rng.uniform(minimum_mm,maximum_mm,last_year-first_year+1)
    ordered=sorted(map(float,values))
    settings=dict(min_n=2,gringorten_a=gringorten_a,gringorten_b=gringorten_b,normal_p_eps=normal_p_eps)
    return tuple((year,float(value),100*gringorten(ordered,float(value),settings))
                 for year,value in zip(range(first_year,last_year+1),values))


def synthetic_grid_water(grids, event_slots, scenario, repetition, params, water_range_mm):
    """构造格点×基准年×起始候水量，便于合成候序列与M6共享同一实现。"""
    first,last=params["clim"]["base_window"]
    lower,upper=water_range_mm
    settings=params["clim"]
    result={}
    for grid in sorted(set(grids)):
        for slot in sorted(set(event_slots)):
            rows=synthetic_deep_reference(grid,slot,scenario,repetition,params["random"]["seed"],first,last,
                lower,upper,settings["gringorten_a"],settings["gringorten_b"],settings["normal_p_eps"])
            for year,water,percentile in rows:
                result[grid,year,slot]=(water,percentile)
    return result
