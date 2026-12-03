"""脚本名：scr_simulate_native_inputs.py（M7 · 合成原生输入至M6）。

功能：生成已知真值的多像元LAI与深层水，调用M4/M5和M6暴露接口。
作者：Codex。版本：2026-11-29。输入：已登记模拟范围、情景、重复和统一配置。
输出：模拟事件、暴露、风险集、空间块、条件真值及质量统计；不写正式数据。
运行：由统一入口M7模拟校准调用或对应合成测试。
"""
from math import sqrt
import numpy as np
from scipy.special import ndtr, expit
from src.M5.scr_derive_outcomes import sen_slope
from src.M6.scr_link_exposures import link_exposures
from src.M6.scr_validate_denoise import stable_seed
from src.M7.scr_simulate_deep_reference import synthetic_grid_water
from src.M7.scr_simulate_event_chain import rebuild_event_chain
from src.M7.scr_simulate_lai_observation import simulated_vegetation_rows
from src.M7.scr_simulate_m6_water import simulated_water_series

PARTIAL_SCENARIOS=frozenset({"null_clean","null_random_noise","null_isolated_low","null_seasonal_missing",
    "null_rare_forest","additive_random_noise","isolated_low_noise","interaction_spatiotemporal",
    "seasonal_missing","abrupt_change","rare_forest"})


def synthetic_quality_product(observed, params, scenario, repetition, grid, year):
    """按预登记概率生成共同槽位及独立像元质量位，不拟合真实误差分布。"""
    cfg=params["lai"]["calibration"]["synthetic_quality_v6"]
    if cfg.get("quantization")!="nearest_even_v1":
        raise ValueError("合成产品量化规则未登记。")
    values=np.asarray(observed,dtype=float)
    if values.ndim!=2 or np.any(np.isinf(values)) or np.any(np.isfinite(values)&((values<0)|(values>100))):
        raise ValueError("合成产品观测超出合法范围。")
    categories=("aerosol","saturated","rejected")
    probabilities=[]
    for name in ("shared_slot_probabilities","pixel_probabilities"):
        weights=cfg.get(name)
        if not isinstance(weights,dict) or set(weights)!=set(categories):
            raise ValueError("合成质量位类别未完整登记。")
        values_p=np.asarray([weights[k] for k in categories],dtype=float)
        if np.any(~np.isfinite(values_p)) or np.any(values_p<0) or values_p.sum()>1:
            raise ValueError("合成质量位概率无效。")
        probabilities.append(np.r_[1-values_p.sum(),values_p])
    rng=np.random.default_rng(stable_seed(params["random"]["seed"],"simulation_quality_v6",scenario,repetition,grid,year))
    shared=rng.choice(4,size=(values.shape[0],1),p=probabilities[0])
    individual=rng.choice(4,size=values.shape,p=probabilities[1])
    category=np.where(shared!=0,shared,individual)
    raw=np.where(np.isfinite(values),np.rint(values),255).astype(np.uint8)
    qc=np.zeros(values.shape,dtype=np.uint8);extra=np.zeros_like(qc)
    extra[category==1]=8
    qc[category==2]=32
    qc[category==3]=1
    return raw,qc,extra


def simulate_native_inputs(scenario, repetition, params):
    """合成多像元LAI、M4/M5事件与M6连接；真值在原单位条件链接尺度。"""
    cfg=params["lai"]["calibration"]
    if scenario not in cfg["scenarios"] or scenario not in PARTIAL_SCENARIOS:
        raise ValueError("模拟场景未登记或未实现。")
    first,last=cfg["event_years"];width=params["lai"]["window_years"]
    climate_first,climate_last=params["clim"]["base_window"]
    if not climate_first<=first<=last<=climate_last or cfg["events_per_cluster"]!=2:
        raise ValueError("合成事件年份或每格点年事件数不受支持。")
    areas=np.asarray(cfg["synthetic_pixel_area_weights"],dtype=float)
    if not len(areas) or not np.all(np.isfinite(areas)&(areas>0)):
        raise ValueError("合成原生像元面积权重无效。")
    active_start=cfg["synthetic_active_start_pentad"]
    active_low,active_high=cfg["synthetic_active_end_range"]
    starts=cfg["synthetic_event_start_candidates"]
    horizon=params["route1"]["recovery_risk_h"]
    possible_starts=sorted({slot for choices in starts for slot in choices})
    if (len(starts)!=2 or any(not choices or choices!=sorted(set(choices)) for choices in starts)
            or any(not isinstance(slot,int) or isinstance(slot,bool) for slot in possible_starts)
            or any(right-left<params["deep"]["pre_pentads"] for left,right in zip(possible_starts,possible_starts[1:]))
            or min(starts[1])-max(starts[0])<=3+horizon+1
            or not (1<=active_start<=min(starts[0]) and
                    max(starts[1])+3+horizon+1<=active_low<=active_high<=params["time"]["pentads_per_year"])):
        raise ValueError("合成活跃期无法覆盖预设事件窗口。")
    rs,ry=cfg["spatial_correlation"],cfg["year_correlation"]
    if min(rs,ry)<0 or rs+ry>=1:raise ValueError("模拟空间与年份相关参数无效。")
    slots=cfg["slots_per_year"];start,stop=cfg["active_slots"]
    if not 0<=start<stop<=slots:raise ValueError("合成LAI缺测窗口无效。")
    rng=np.random.default_rng(stable_seed(params["random"]["seed"],"calibration_native_m6_v5",scenario,repetition))
    grids=[f"sim_g{b:04d}" for b in range(cfg["block_count"])]
    blocks={grid:f"sim_b{b:04d}" for b,grid in enumerate(grids)}
    dynamic={"land_cover","pentad_sin","pentad_cos","year_centered_2000","active_window_length_L","year_factor"}
    ranges=cfg["synthetic_covariate_ranges"]
    fixed_fields=[field for field in params["covariates"]["core"] if field not in dynamic]
    if any(field not in ranges or len(ranges[field])!=2 or ranges[field][0]>=ranges[field][1] for field in fixed_fields):
        raise ValueError("合成固定协变量范围未登记或无效。")
    records=[];covariates={};covers={};active_windows={}
    for b,grid in enumerate(grids):
        rare=scenario in {"rare_forest","null_rare_forest"}
        covers[grid]=("forest" if rare and b<cfg["forest_blocks"] else
                      "grassland" if rare or b%2==0 else "cropland")
        covariates[grid]={field:float(rng.uniform(*ranges[field])) for field in fixed_fields}
        intercept=rng.normal(cfg["raw_baseline"],cfg["raw_baseline_sd"])
        trend=rng.normal(0,cfg["raw_trend_sd"])
        pixel_offsets=rng.normal(0,cfg["synthetic_pixel_baseline_sd"],len(areas))
        seasonal=cfg["raw_season_amplitude"]*np.sin(2*np.pi*np.arange(slots)/slots)
        for year in range(first-width,last+1):
            active_end=int(rng.integers(active_low,active_high+1))
            active_windows[grid,year]=(active_start,active_end)
            if year==last:continue
            truth=intercept+trend*(year-first)+seasonal[:,None]+pixel_offsets[None,:]
            if scenario=="abrupt_change" and year>=first:
                truth=truth.copy();truth[slots//2:]-=cfg["abrupt_change_raw"]
            truth=np.clip(truth,*params["lai"]["denoise"]["valid_raw_range"])
            noisy=truth.copy()
            if scenario!="null_clean":noisy+=rng.normal(0,cfg["raw_noise_sd"],noisy.shape)
            if scenario in {"isolated_low_noise","null_isolated_low"}:
                n=int(round(cfg["low_outlier_fraction"]*slots))
                for pixel in range(len(areas)):
                    positions=rng.choice(slots,size=min(n,slots),replace=False)
                    noisy[positions,pixel]-=cfg["low_outlier_raw"]
            noisy=np.clip(noisy,*params["lai"]["denoise"]["valid_raw_range"])
            if scenario in {"seasonal_missing","rare_forest","null_seasonal_missing","null_rare_forest"}:
                n=int(round(cfg["missing_fraction"]*slots));gap=cfg["missing_gap_slots"];center=(start+stop)//2
                for pixel in range(len(areas)):
                    positions=rng.choice(slots,size=min(n,slots),replace=False);noisy[positions,pixel]=np.nan
                    noisy[max(start,center-gap//2):min(stop,center+(gap+1)//2),pixel]=np.nan
            record=dict(grid_id=grid,year=year,truth=truth,areas=areas,
                        active_pentads=list(range(active_start-1,active_end)))
            if cfg.get("simulation_version")=="native_m6_quality_v6":
                raw,qc,extra=synthetic_quality_product(noisy,params,scenario,repetition,grid,year)
                record.update(raw=raw,qc=qc,extra=extra)
            elif cfg.get("simulation_version")=="native_m6_partial_v5":
                record["observed"]=noisy
            else:
                raise ValueError("模拟校准版本未登记或不支持。")
            records.append(record)
    vegetation,annual_truth,diagnostics=simulated_vegetation_rows(records,params)
    reference=synthetic_grid_water(grids,possible_starts,scenario,repetition,params,cfg["synthetic_water_range_mm"])
    events=[];placeholder=[];latent=[]
    for grid in grids:
        for year in range(first,last+1):
            years=range(year-width,year)
            true_trend=sen_slope([(y,annual_truth[grid,y]) for y in years])
            for number,choices in enumerate(starts):
                slot=int(rng.choice(choices))
                episode=f"{grid}:{year}:{number}"
                deep=reference[grid,year,slot][1]
                latent.append((true_trend,deep))
                a,b=active_windows[grid,year]
                events.append(dict(episode_id=episode,grid_id=grid,year=year,land_cover=covers[grid],
                    product="simulation",support_id="own",simulation_active_start=a,simulation_active_end=b,
                    simulation_start_pentad=slot))
                placeholder.append(dict(episode_id=episode,grid_id=grid,year=year))
    latent=np.asarray(latent);center=latent.mean(axis=0);spread=latent.std(axis=0,ddof=1)
    if np.any(spread==0):raise ValueError("模拟真值暴露为常数。")
    beta=0. if scenario.startswith("null_") else cfg["true_trend_beta"]
    interaction=cfg["true_interaction_beta"] if scenario=="interaction_spatiotemporal" else 0.
    horizon=params["route1"]["recovery_risk_h"]
    if diagnostics:
        diagnostics[0]["generative_model"] = dict(lai_center=float(center[0]), lai_scale=float(spread[0]),
            deep_center=float(center[1]), deep_scale=float(spread[1]), beta=float(beta), interaction=float(interaction),
            fr_intercept=float(cfg["fr_intercept"]), recovery_intercept=float(cfg["recovery_intercept"]), horizon=horizon)
    space={block:rng.normal() for block in blocks.values()};years={year:rng.normal() for year in range(first,last+1)}
    recovery_space={(block,step):rng.normal() for block in blocks.values() for step in range(1,horizon+1)}
    recovery_year={(year,step):rng.normal() for year in range(first,last+1) for step in range(1,horizon+1)}
    risk=[]
    for i,event in enumerate(events):
        lai,deep=(latent[i]-center)/spread;eta=beta*lai+interaction*lai*deep;block=blocks[event["grid_id"]]
        shared=sqrt(rs)*space[block]+sqrt(ry)*years[event["year"]]
        simulated_fr=bool(ndtr(shared+sqrt(1-rs-ry)*rng.normal())<1/(1+np.exp(-(cfg["fr_intercept"]+eta))))
        missing=rng.random()<cfg["censor_fraction"];censor=int(rng.integers(1,horizon+1)) if missing else horizon
        probability=1-np.exp(-np.exp(cfg["recovery_intercept"]+eta));recovered=False
        for step in range(1,censor+1):
            shared=sqrt(rs)*recovery_space[block,step]+sqrt(ry)*recovery_year[event["year"],step]
            recovered=bool(ndtr(shared+sqrt(1-rs-ry)*rng.normal())<probability)
            risk.append(dict(episode_id=event["episode_id"],at_risk=True,followup_pentad=step,recovery_event=recovered))
            if recovered:break
        event["right_censored"]=bool(missing and not recovered)
        event["post_horizon_recovery_assumed"]=bool(not missing and not recovered)
        event["route1_FR_eligible"]=not event["right_censored"]
        event["F_R"]=None if event["right_censored"] else simulated_fr
    events,_,risk=rebuild_event_chain(events,placeholder,risk,params)
    for event in events:
        a,b=active_windows[event["grid_id"],event["year"]]
        if event["active_window"]!=b-a+1:
            raise ValueError("合成事件活跃候与原生LAI支持不一致。")
    water_series,water_reference=simulated_water_series(events,params,scenario,repetition,cfg["synthetic_water_range_mm"])
    variant=cfg.get("variant","main")
    exposures,_=link_exposures(events,water_series,vegetation,covariates,params,include_audit=False,variant=variant)
    for event,exposure in zip(events,exposures):
        expected=water_reference[event["grid_id"],event["year"],event["t_s_pentad"]][1]
        if not np.isclose(exposure["deep_SM_pre4_percentile"],expected,rtol=1e-12,atol=1e-10):
            raise ValueError("真实M6深层水百分位与合成参考不一致。")
    truth={"q3_recovery_risk_L":beta/spread[0] if not interaction else None,
           "q3_fr_L":beta/spread[0] if not interaction else None,
           "q3_recovery_risk_I":interaction/(spread[0]*spread[1]),
           "q3_fr_I":interaction/(spread[0]*spread[1])}
    return events,exposures,risk,blocks,truth,diagnostics


def conditional_marginal_truth(model, analysis, lai_start, lai_end, deep):
    """部分链生成机制在给定原单位参考点下的条件概率差。"""
    z = (deep-model["deep_center"])/model["deep_scale"]
    def probability(lai):
        x = (lai-model["lai_center"])/model["lai_scale"]
        eta = model["beta"]*x + model["interaction"]*x*z
        if analysis == "q3_fr_I":
            return float(expit(model["fr_intercept"]+eta))
        if analysis == "q3_recovery_risk_I":
            return float(-np.expm1(-model["horizon"]*np.exp(model["recovery_intercept"]+eta)))
        raise ValueError("未登记的边际效应分析。")
    return probability(lai_end)-probability(lai_start)
