"""已知真值经实际M4、M5与风险集重建的合成检查。
作者：Codex。版本：2026-11-29。输入：登记模拟参数；输出：pytest结果。
运行：python -m pytest tests/scr_check_simulate_event_chain.py。
"""
from collections import Counter
from workflow.run_module import DEFAULT_CONFIG,load_config
from src.M7.scr_denoise_calibration import simulate
from src.M7.scr_simulate_event_chain import rebuild_event_chain


def test_actual_event_chain_reconstructs_censor_risk_and_rain_truth():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["calibration"].update(block_count=6,event_years=[2008,2010],events_per_cluster=2,censor_fraction=.7)
    params["covariates"]["core"]=[]
    generated,exposures,risk,blocks,_=simulate("null_clean",3,params)
    events,new_exposures,new_risk=rebuild_event_chain(generated,exposures,risk,params)
    assert len(events)==len(generated)==len(new_exposures)
    assert sum(event["right_censored"] for event in events)==sum(event["right_censored"] for event in generated)
    assert Counter(event["F_R"] for event in events)==Counter(event["F_R"] for event in generated)
    assert Counter(row["recovery_event"] for row in new_risk)==Counter(row["recovery_event"] for row in risk)
    assert any(row["censor_missing"] for row in new_risk)
    # 行政截尾用独立的确定性场景检查，不能依赖小样本随机碰到。
    params["lai"]["calibration"].update(censor_fraction=0., recovery_intercept=-100.)
    _,_,administrative,_,_=simulate("null_clean",3,params)
    assert any(row["censor_administrative"] for row in administrative)
    assert {e["episode_id"] for e in events}=={e["episode_id"] for e in new_exposures}
    assert set(blocks)=={e["grid_id"] for e in events}


def test_actual_m5_keeps_missing_precipitation_window_unknown():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["calibration"].update(block_count=2,event_years=[2008,2009],events_per_cluster=2,censor_fraction=0.)
    params["covariates"]["core"]=[]
    generated,exposures,risk,_,_=simulate("null_clean",5,params)
    expected=generated[0]["episode_id"]
    generated[0]["F_R"]=None
    generated[0]["F_R_subtype"]=None
    actual,_,_=rebuild_event_chain(generated,exposures,risk,params)
    event=next(row for row in actual if row["episode_id"]==expected)
    assert event["F_R"] is None and event["F_R_status"]=="unknown"
    assert event["route1_FR_eligible"]
