"""脚本名：scr_simulate_event_chain.py（M7 · 合成事件链）。

功能：把已知恢复与降水情景编码为合成候序列，调用 M4/M5 和路线一风险集重建。
作者：Codex。版本：2026-11-29。输入：已生成事件与风险真值、统一参数。
输出：经实际事件识别和结局派生的事件、暴露与风险表；由模拟校准调用。
运行：通过 workflow.run_module 的 M7 模拟校准；不读写正式产物。
"""
from collections import defaultdict
from src.M4.scr_detect_events import detect_events
from src.M5.scr_derive_outcomes import derive_outcomes
from src.M7.scr_route1_summary import recovery_risk


def rebuild_event_chain(events, exposures, risk, params):
    """编码并重建M4—M5事件；逐事件核对降水、删失及候级风险真值。"""
    by_id={event["episode_id"]:event for event in events}
    exp={row["episode_id"]:row for row in exposures}
    if len(by_id)!=len(events) or len(exp)!=len(exposures) or set(by_id)!=set(exp):
        raise ValueError("合成事件及暴露必须逐一对应。")
    histories=defaultdict(list)
    for row in risk:
        if row["episode_id"] not in by_id or not row.get("at_risk"):
            raise ValueError("合成风险记录不属于已生成事件或不是风险候。")
        histories[row["episode_id"]].append(row)
    clusters=defaultdict(list)
    for event in events:
        clusters[event["grid_id"],event["year"]].append(event)
    placements=(10,40)
    count=params["time"]["pentads_per_year"]
    if count!=73 or params["route1"]["recovery_risk_h"]>12:
        raise ValueError("当前合成事件模板要求73候且风险窗口不超过12候。")
    series=[];old_for_position={}
    for (grid,year),group in sorted(clusters.items()):
        if len(group)>len(placements):
            raise ValueError("合成格点年事件数超过模板容量。")
        group=sorted(group,key=lambda row:row["episode_id"])
        active_start=group[0].get("simulation_active_start",1)
        active_end=group[0].get("simulation_active_end",count)
        event_starts=[event.get("simulation_start_pentad",placements[i]) for i,event in enumerate(group)]
        if (any(not isinstance(value,int) or isinstance(value,bool) for value in event_starts)
                or any(right-left<=3+params["route1"]["recovery_risk_h"]+1 for left,right in zip(event_starts,event_starts[1:]))
                or not isinstance(active_start,int) or not isinstance(active_end,int)
                or not 1<=active_start<=event_starts[0] or not event_starts[-1]+3+params["route1"]["recovery_risk_h"]+1<=active_end<=count
                or any(event.get("simulation_active_start",1)!=active_start or
                       event.get("simulation_active_end",count)!=active_end for event in group)):
            raise ValueError("合成格点年的活跃窗口不一致或不能覆盖事件模板。")
        origin=(year-params["time"]["index_base_year"])*count
        rows={pentad:dict(product_combo="simulation",grid_id=grid,support_id="own",
            grid_version="simulation",soil_product="simulation",precip_product="simulation",
            year=year,pentad=pentad,t_abs=origin+pentad,phenology_mode="dynamic",
            phenology_fallback=False,active_flag=active_start<=pentad<=active_end,
            active_window_length_L=active_end-active_start+1,
            land_cover=group[0].get("land_cover"),smp=50.,p_mm=0.,p95_mm=8.,
            p95_usable=True,w=0.,qc_status="passed") for pentad in range(1,count+1)}
        for event,start in zip(group,event_starts):
            episode=event["episode_id"]
            history=histories.get(episode,[])
            if not history or [r["followup_pentad"] for r in history]!=list(range(1,len(history)+1)):
                raise ValueError("合成事件风险候缺失或不连续。")
            recovered=[r["followup_pentad"] for r in history if r["recovery_event"]]
            if len(recovered)>1 or (recovered and recovered[0]!=len(history)):
                raise ValueError("合成事件恢复风险记录不符合首次恢复规则。")
            minimum=start+3
            rows[start]["smp"]=39.;rows[start+1]["smp"]=29.;rows[start+2]["smp"]=19.;rows[minimum]["smp"]=10.
            if recovered:
                end=minimum+recovered[0]
            elif event.get("right_censored"):
                end=None
            elif event.get("post_horizon_recovery_assumed") and len(history)==params["route1"]["recovery_risk_h"]:
                end=minimum+len(history)+1
            else:
                raise ValueError("合成事件终止与风险状态不一致。")
            last=minimum+len(history) if end is None else end-1
            for t in range(minimum+1,last+1):rows[t]["smp"]=15.
            if end is None:
                rows[last+1]["smp"]=None
                if event.get("F_R") is not None:raise ValueError("缺测右删失事件不能有已知F_R。")
            else:
                rows[end]["smp"]=21.
                if event.get("F_R") is True:rows[end-1]["p_mm"]=10.
                elif event.get("F_R") is None:rows[end]["p_mm"]=None
                elif event.get("F_R") is not False:raise ValueError("已恢复合成事件的F_R真值无效。")
            old_for_position[grid,origin+start]=episode
        series.extend(rows.values())
    detected,_=detect_events(series,params)
    derived,_,_,_=derive_outcomes(detected,series,params)
    if len(derived)!=len(events):raise ValueError("实际M4/M5重建的事件数与合成真值不一致。")
    actual=[];new_exposures=[];old_for_new={};matched=set()
    for event in derived:
        # M5在右删失分支直接返回，结构化输出将缺失子类补为空。
        event.setdefault("F_R_subtype",None)
        old=old_for_position.get((event["grid_id"],event["t_s"]))
        if old is None or old in matched:raise ValueError("实际M4事件与合成真值无法一一对应。")
        expected=by_id[old]
        if (event["right_censored"]!=expected["right_censored"] or event["F_R"]!=expected["F_R"]
                or event["route1_FR_eligible"]!=expected["route1_FR_eligible"]):
            raise ValueError("实际M5的删失或降水结局与合成真值不一致。")
        event["post_horizon_recovery_assumed"]=bool(expected.get("post_horizon_recovery_assumed"))
        event["simulation_active_start"]=expected.get("simulation_active_start",1)
        event["simulation_active_end"]=expected.get("simulation_active_end",count)
        event["simulation_start_pentad"]=event["t_s_pentad"]
        for field in params["covariates"]["core"]:
            if field in expected and field not in event:event[field]=expected[field]
        old_for_new[event["episode_id"]]=old
        matched.add(old)
        actual.append(event)
        new_exposures.append({**exp[old],"episode_id":event["episode_id"]})
    actual_risk=recovery_risk(actual,series,params)
    reconstructed=defaultdict(list)
    for row in actual_risk:
        if row["at_risk"]:reconstructed[old_for_new[row["episode_id"]]].append((row["followup_pentad"],row["recovery_event"]))
    for old,history in histories.items():
        if reconstructed[old]!=[(r["followup_pentad"],r["recovery_event"]) for r in history]:
            raise ValueError("实际M7风险集与合成恢复真值不一致。")
    return actual,new_exposures,actual_risk
