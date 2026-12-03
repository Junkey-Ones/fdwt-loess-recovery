"""脚本名：scr_simulate_m6_water.py（M7 · 合成M6深层水候序列）。

功能：将可复现深层水参考编码为格点连续候序列，供真实M6暴露连接使用。
作者：Codex。版本：2026-11-29。输入：已重建事件、参数、情景、重复与合成水量范围。
输出：合成格点候表和预期百分位；由模拟校准调用，不写正式数据。
运行：通过 workflow.run_module 的M7模拟校准或对应合成测试。
"""
from src.M7.scr_simulate_deep_reference import synthetic_grid_water


def simulated_water_series(events, params, scenario, repetition, water_range_mm):
    """按格点和起始候生成完整基准期，用真实M6同候规则可重建百分位。"""
    if not events:
        return [],{}
    first,last=params["clim"]["base_window"]
    count=params["time"]["pentads_per_year"]
    base=params["time"]["index_base_year"]
    width=params["deep"]["pre_pentads"]
    grids={}
    slots=set()
    for event in events:
        grid=event["grid_id"];slot=event["t_s_pentad"];year=event["year"]
        product_support=(event["product"],event["support_id"])
        if (grid in grids and grids[grid]!=product_support) or not first<=year<=last:
            raise ValueError("合成深层水事件的产品支撑或年份不一致。")
        if not width<slot<=count or event["t_s"]!=(year-base)*count+slot:
            raise ValueError("合成深层水事件起始候与连续索引不一致。")
        grids[grid]=product_support;slots.add(slot)
    slots=sorted(slots)
    if any(b-a<width for a,b in zip(slots,slots[1:])):
        raise ValueError("合成深层水事件前窗口重叠，无法指定独立水量。")
    reference=synthetic_grid_water(grids,slots,scenario,repetition,params,water_range_mm)
    midpoint=sum(water_range_mm)/2
    rows=[]
    for grid,(product,support) in sorted(grids.items()):
        for year in range(first,last+1):
            for pentad in range(1,count+1):
                water=midpoint
                for slot in slots:
                    if slot-width<=pentad<slot:
                        water=reference[grid,year,slot][0]
                        break
                rows.append(dict(product_combo=product,grid_id=grid,support_id=support,
                    year=year,pentad=pentad,t_abs=(year-base)*count+pentad,
                    sm_deep_mm=water,sm_0_100_mm=midpoint/2))
    return rows,reference
