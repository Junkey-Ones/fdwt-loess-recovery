"""脚本名：scr_simulate_hourly_null.py（M7 · 独立零关联合成输入）。

功能：按登记种子和参数逐格点生成合成小时水文与原生LAI，供M2—M7模拟链使用。
输入：情景、重复编号和统一参数；输出：按格点迭代的小时、物候、LAI和协变量。
运行：由M7模拟校准调用；不读取或写入正式数据。
"""
from datetime import date, timedelta
from collections import defaultdict
import json
from statistics import mean
import numpy as np
from scipy.special import expit, logit, ndtr
from scipy.stats import gamma as gamma_distribution

from src.M7.scr_simulate_native_inputs import synthetic_quality_product
from src.M6.scr_validate_denoise import stable_seed
from src.M5.scr_derive_outcomes import sen_slope


def _hourly_cumulative(daily_mm, sign, scale):
    """构造次日零时保存前日累计终值的小时序列。"""
    daily=np.asarray(daily_mm,dtype=float)*sign/scale
    steps=np.arange(24,dtype=float)/24
    values=daily[:,None]*steps[None,:]
    values[1:,0]=daily[:-1]
    return values.ravel(),float(daily[-1])


def correlated_rain(noise, space_effect, year_effect, rs, ry, shape, scale):
    """在潜在正态尺度叠加块和年份，再转换为合成日降水。"""
    latent=np.sqrt(rs)*space_effect+np.sqrt(ry)*year_effect+np.sqrt(1-rs-ry)*np.asarray(noise)
    probability=np.clip(ndtr(latent),np.nextafter(0.,1.),np.nextafter(1.,0.))
    return gamma_distribution.ppf(probability,shape,scale=scale)


def prolonged_probability(lai_trend, deep_water, params, scenario):
    """潜在趋势与事件前深层水影响长过程概率；此参数不是Q3系数真值。"""
    cfg=params["lai"]["calibration"];design=cfg["hourly_null_v7"]
    base=design["prolonged_recovery_fraction"]
    if scenario not in {"latent_duration_main_exploratory","latent_duration_interaction_exploratory"}:
        return base
    if not 0<base<1 or cfg["raw_trend_sd"]<=0:
        raise ValueError("非零潜在过程要求概率处于(0,1)且趋势标准差为正。")
    low,high=design["deep_water_m3_m3"]
    x=lai_trend/cfg["raw_trend_sd"]
    z=(deep_water-(low+high)/2)/((high-low)/np.sqrt(12))
    interaction=cfg["true_interaction_beta"] if scenario=="latent_duration_interaction_exploratory" else 0.
    return float(expit(logit(base)+cfg["true_trend_beta"]*x+interaction*x*z))


def audit_planned_processes(plans, events, exposures=None, risk=None, annual_truth=None, *, include_details=False):
    """按起始候落入预设区间计数；不把区间重合当作已证明的事件真值。"""
    groups=defaultdict(list)
    for event in events:
        groups[event["grid_id"],event["year"]].append(event)
    exposure_map={row["episode_id"]:row for row in (exposures or [])}
    risk_map=defaultdict(list)
    for row in risk or []:
        risk_map[row["episode_id"]].append(row)
    seen=set();matched=0;ambiguous=0;matched_ids=set();details=[]
    for plan in plans:
        key=(plan["grid_id"],plan["year"],plan["start_pentad"])
        if key in seen or plan["start_pentad"]>plan["end_pentad"]:
            raise ValueError("合成计划过程重复或候区间无效。")
        seen.add(key)
        candidates=[event for event in groups[key[:2]] if plan["start_pentad"]<=event["t_s_pentad"]<=plan["end_pentad"]]
        if len(candidates)==1 and candidates[0]["episode_id"] not in matched_ids:
            matched+=1;event=candidates[0];matched_ids.add(event["episode_id"]);status="unique_interval"
        elif candidates:
            ambiguous+=1;event=None;status="ambiguous_interval"
        else:
            event=None;status="unmatched_interval"
        if include_details:
            exposure=exposure_map.get(event["episode_id"],{}) if event else {}
            years=json.loads(exposure.get("LAI_valid_years") or "[]")
            truth_values=[(year,annual_truth.get((event["grid_id"],year))) for year in years] if event and annual_truth is not None else []
            truth_available=(len(truth_values)>=2 and all(value is not None and np.isfinite(value) for _,value in truth_values))
            history=risk_map.get(event["episode_id"],[]) if event else []
            at_risk=[row for row in history if row.get("at_risk")]
            last=history[-1] if history else {}
            recovered=any(row.get("recovery_event") for row in at_risk)
            outcome=True if recovered else False if last.get("censor_administrative") else None
            details.append({**plan,"match_status":status,"n_candidates":len(candidates),
                "episode_id":event["episode_id"] if event else None,
                "observed_start_pentad":event.get("t_s_pentad") if event else None,
                "observed_right_censored":event.get("right_censored") if event else None,
                "observed_FR":event.get("F_R") if event else None,
                "risk_followup_pentads":len(at_risk) if history else None,
                "risk_recovered_in_window":outcome,
                "risk_censor_reason":last.get("censor_reason"),
                "observed_lai_trend":exposure.get("LAI_trend"),
                "true_lai_reference_base":mean(value for _,value in truth_values) if truth_available else None,
                "true_lai_reference_trend":sen_slope(truth_values) if truth_available else None,
                "observed_deep_percentile":exposure.get("deep_SM_pre4_percentile")})
    counts=dict(n_planned_process=len(plans),n_interval_matched=matched,n_interval_ambiguous=ambiguous,
                n_interval_unmatched=len(plans)-matched-ambiguous,n_unmatched_event=len(events)-len(matched_ids))
    return (counts,details) if include_details else counts


def summarize_process_mapping(details, params, *, fit_generation=True):
    """描述长／短过程的识别及同年配对暴露误差，不推断Q3模型真值。"""
    planned_long=[row for row in details if row["long_generated"]]
    planned_short=[row for row in details if not row["long_generated"]]
    matched=[row for row in details if row["match_status"]=="unique_interval"]
    errors=[row["observed_lai_trend"]-row["true_lai_reference_trend"] for row in matched
            if row.get("observed_lai_trend") is not None and row.get("true_lai_reference_trend") is not None
            and np.isfinite(row["observed_lai_trend"]) and np.isfinite(row["true_lai_reference_trend"])]
    result=dict(n_long_planned=len(planned_long),n_long_matched=sum(row["match_status"]=="unique_interval" for row in planned_long),
                n_short_planned=len(planned_short),n_short_matched=sum(row["match_status"]=="unique_interval" for row in planned_short),
                n_paired_lai_trend=len(errors),paired_lai_trend_bias=float(np.mean(errors)) if errors else None,
                paired_lai_trend_rmse=float(np.sqrt(np.mean(np.square(errors)))) if errors else None)
    outcomes={}
    for label,subset in (("long",planned_long),("short",planned_short)):
        selected=[row for row in subset if row["match_status"]=="unique_interval"]
        risk_counts=dict.fromkeys(("recovered","administrative","censored","no_risk"),0)
        fr_counts=dict.fromkeys(("positive","negative","unknown"),0)
        for row in selected:
            recovered=row.get("risk_recovered_in_window")
            risk_key=("recovered" if recovered is True else "administrative" if recovered is False else
                      "no_risk" if row.get("risk_followup_pentads") is None else "censored")
            risk_counts[risk_key]+=1
            fr=row.get("observed_FR")
            fr_counts["unknown" if fr is None else "positive" if fr else "negative"]+=1
        outcomes[label]=dict(n_matched=len(selected),risk=risk_counts,fr=fr_counts)
    result["process_outcome_summary"]=json.dumps(outcomes,ensure_ascii=False,sort_keys=True)
    if not fit_generation:
        return result
    from src.M7.scr_fit_route1_models import fit_coefficients
    cfg=params["lai"]["calibration"];low,high=cfg["hourly_null_v7"]["deep_water_m3_m3"]
    for label,subset in (("all",details),("matched",matched)):
        if subset:
            x=np.asarray([row["latent_lai_trend"]/cfg["raw_trend_sd"] for row in subset],dtype=float)
            z=np.asarray([(row["pre_deep_m3_m3"]-(low+high)/2)/((high-low)/np.sqrt(12)) for row in subset],dtype=float)
            design=np.column_stack((np.ones(len(subset)),x,z,x*z))
            response=np.asarray([row["long_generated"] for row in subset],dtype=float)
            coefficients,status=fit_coefficients(design,response,np.ones(len(subset)),"logit")
        else:
            coefficients,status=None,"no_processes"
        result[f"generation_logit_{label}_status"]=status
        result[f"generation_logit_{label}_lai"]=float(coefficients[1]) if coefficients is not None else None
        result[f"generation_logit_{label}_interaction"]=float(coefficients[3]) if coefficients is not None else None
    return result


def hourly_null_inputs(params, scenario, repetition):
    """按登记生成零关联或潜在效应压力情景；逐格点交付以限制内存。"""
    if scenario not in {"null_clean", "null_random_noise", "null_isolated_low", "null_seasonal_missing", "null_rare_forest", "null_quality_flags",
                        "latent_duration_main_exploratory", "latent_duration_interaction_exploratory"}:
        raise ValueError("小时零关联生成器不支持该情景。")
    cfg=params["lai"]["calibration"]
    design=cfg["hourly_null_v7"]
    for name in ("prolonged_recovery_fraction", "missing_censor_fraction"):
        value=design[name]
        if not isinstance(value,(int,float)) or isinstance(value,bool) or not np.isfinite(value) or not 0<=value<=1:
            raise ValueError(f"小时零关联生成器概率无效：{name}")
    for name in ("soil_background_m3_m3", "soil_drought_m3_m3", "deep_water_m3_m3"):
        bounds=design[name]
        if (not isinstance(bounds,list) or len(bounds)!=2 or any(not isinstance(v,(int,float)) or isinstance(v,bool)
                or not np.isfinite(v) for v in bounds) or not 0<=bounds[0]<bounds[1]<=1):
            raise ValueError(f"小时零关联生成器土壤体积含水量范围无效：{name}")
    duration=design["drought_duration_pentads"]
    if (not isinstance(duration,list) or len(duration)!=2 or any(not isinstance(v,int) or isinstance(v,bool) for v in duration)
            or duration[0]<params["drought"]["min_duration_pentads"] or duration[0]>duration[1]):
        raise ValueError("小时零关联生成器干旱持续范围无效。")
    if (any(not np.isfinite(design[name]) or design[name]<=0 for name in ("rain_gamma_shape","rain_gamma_scale_mm"))
            or any(not np.isfinite(design[name]) or design[name]<0 for name in
                   ("daily_evap_mm","daily_pet_mm","runoff_surface_fraction","runoff_subsurface_fraction"))
            or design["runoff_surface_fraction"]+design["runoff_subsurface_fraction"]>1):
        raise ValueError("小时零关联生成器降水、蒸散或径流参数无效。")
    temperatures=design["temperature_k"]
    if (not isinstance(temperatures,list) or len(temperatures)!=2 or
            not params["native_era5land"]["temperature_range_k"][0]<=temperatures[0]<temperatures[1]
            <=params["native_era5land"]["temperature_range_k"][1]):
        raise ValueError("小时零关联生成器温度范围无效。")
    rs,ry=cfg["spatial_correlation"],cfg["year_correlation"]
    if not np.isfinite(rs) or not np.isfinite(ry) or min(rs,ry)<0 or rs+ry>=1:
        raise ValueError("小时零关联生成器时空相关参数无效。")
    first,last=params["clim"]["base_window"]
    if [first,last] != [params["time"]["year_start"],params["time"]["year_end"]]:
        raise ValueError("小时零关联生成器要求气候态与模拟日期范围一致。")
    shared_rng=np.random.default_rng(stable_seed(params["random"]["seed"],"hourly_null_rain_year_v7",scenario,repetition))
    year_effect={year:shared_rng.normal() for year in range(first,last+1)}
    for index in range(cfg["block_count"]):
        grid=f"sim_g{index:04d}";block=f"sim_b{index:04d}"
        weather=np.random.default_rng(stable_seed(params["random"]["seed"],"hourly_null_weather_v7",scenario,repetition,grid))
        rain_rng=np.random.default_rng(stable_seed(params["random"]["seed"],"hourly_null_rain_v7",scenario,repetition,grid))
        space_effect=rain_rng.normal()
        canopy=np.random.default_rng(stable_seed(params["random"]["seed"],"hourly_null_lai_v7",scenario,repetition,grid))
        lai_intercept=canopy.normal(cfg["raw_baseline"],cfg["raw_baseline_sd"])
        lai_trend=canopy.normal(0,cfg["raw_trend_sd"])
        areas=np.asarray(cfg["synthetic_pixel_area_weights"],dtype=float)
        temperature=float(weather.uniform(*design["temperature_k"]))
        offsets=canopy.normal(0,cfg["synthetic_pixel_baseline_sd"],len(areas))
        water=[];deep=[];rain=[];records=[];windows={};plans=[]
        land_cover=("forest" if index<cfg["forest_blocks"] else "grassland") if scenario=="null_rare_forest" else (
            "grassland" if index%2==0 else "cropland")
        for year in range(first,last+1):
            start=date(year,1,1);end=date(year+1,1,1);days=(end-start).days
            windows[year]=([(start,end-timedelta(days=1))],False)
            daily_soil=weather.uniform(*design["soil_background_m3_m3"],size=days)
            daily_deep=weather.uniform(*design["deep_water_m3_m3"],size=days)
            starts=cfg["synthetic_event_start_candidates"]
            if len(starts)!=cfg["events_per_cluster"]:
                raise ValueError("小时零关联生成器的候选时段数与登记事件数不一致。")
            previous_end=0
            for choices in starts:
                drought_start=int(weather.choice(choices));duration=int(weather.integers(
                    design["drought_duration_pentads"][0],design["drought_duration_pentads"][1]+1))
                a=(drought_start-1)*5
                preceding=daily_deep[max(0,a-params["deep"]["pre_pentads"]*5):a]
                if len(preceding)!=params["deep"]["pre_pentads"]*5:
                    raise ValueError("合成过程缺少事件前深层水窗口。")
                probability=prolonged_probability(lai_trend,float(np.mean(preceding)),params,scenario)
                long_generated=weather.random()<probability
                if long_generated:
                    duration=params["route1"]["recovery_risk_h"]+params["drought"]["min_duration_pentads"]
                low=weather.uniform(*design["soil_drought_m3_m3"])
                b=min(days,a+duration*5)
                if a<=previous_end or b>=days:
                    raise ValueError("小时零关联生成器的干旱过程相交或越出年份。")
                previous_end=b
                daily_soil[a:b]=low
                missing=weather.random()<design["missing_censor_fraction"]
                if missing:
                    # 在至少满足最短持续时间之后制造连续缺日；M2/M4决定实际删失。
                    missing_start=a+params["drought"]["min_duration_pentads"]*5
                    daily_soil[missing_start:min(days,missing_start+5)]=np.nan
                plans.append(dict(grid_id=grid,year=year,start_pentad=drought_start,
                                  end_pentad=drought_start+duration-1,missing_injected=missing,
                                  latent_lai_trend=float(lai_trend),pre_deep_m3_m3=float(np.mean(preceding)),
                                  prolonged_probability=probability,long_generated=bool(long_generated)))
            water.extend(daily_soil)
            deep.extend(daily_deep)
            rain.extend(correlated_rain(rain_rng.normal(size=days),space_effect,year_effect[year],rs,ry,
                                        design["rain_gamma_shape"],design["rain_gamma_scale_mm"]))
            slots=(days+3)//4
            seasonal=cfg["raw_season_amplitude"]*np.sin(2*np.pi*np.arange(slots)/slots)
            truth=np.clip(lai_intercept+lai_trend*(year-first)+seasonal[:,None]+offsets[None,:],
                          *params["lai"]["denoise"]["valid_raw_range"])
            observed=truth.copy()
            if scenario in {"null_random_noise", "null_quality_flags", "latent_duration_main_exploratory", "latent_duration_interaction_exploratory"}:
                observed=np.clip(observed+canopy.normal(0,cfg["raw_noise_sd"],observed.shape),
                                 *params["lai"]["denoise"]["valid_raw_range"])
            if scenario in {"null_isolated_low", "null_seasonal_missing", "null_rare_forest"}:
                observed=np.clip(observed+canopy.normal(0,cfg["raw_noise_sd"],observed.shape),
                                 *params["lai"]["denoise"]["valid_raw_range"])
            if scenario=="null_isolated_low":
                n=int(round(cfg["low_outlier_fraction"]*slots))
                for pixel in range(len(areas)):
                    positions=canopy.choice(slots,size=min(n,slots),replace=False)
                    observed[positions,pixel]=np.maximum(params["lai"]["denoise"]["valid_raw_range"][0],
                                                         observed[positions,pixel]-cfg["low_outlier_raw"])
            if scenario in {"null_seasonal_missing", "null_rare_forest"}:
                n=int(round(cfg["missing_fraction"]*slots));gap=cfg["missing_gap_slots"]
                start,stop=cfg["active_slots"];center=(start+stop)//2
                for pixel in range(len(areas)):
                    observed[canopy.choice(slots,size=min(n,slots),replace=False),pixel]=np.nan
                    observed[max(start,center-gap//2):min(stop,center+(gap+1)//2),pixel]=np.nan
            if scenario=="null_quality_flags":
                raw,qc,extra=synthetic_quality_product(observed,params,scenario,repetition,grid,year)
            else:
                raw=np.where(np.isfinite(observed),np.rint(observed),255).astype(np.uint8)
                qc=np.zeros_like(raw);extra=np.zeros_like(raw)
            records.append(dict(grid_id=grid,year=year,truth=truth,raw=raw,qc=qc,extra=extra,areas=areas))
        water=np.asarray(water);deep=np.asarray(deep);rain=np.asarray(rain);n=len(water)
        hourly={name:np.repeat(water,24) for name in ("swvl1","swvl2","swvl3")}
        hourly["swvl4"]=np.repeat(deep,24)
        hourly["t2m"]=np.full(n*24,temperature)
        fluxes={"tp":rain,"e":np.full(n,design["daily_evap_mm"]),"pev":np.full(n,design["daily_pet_mm"]),
                "sro":rain*design["runoff_surface_fraction"],"ssro":rain*design["runoff_subsurface_fraction"]}
        midnight={}
        for name,values in fluxes.items():
            hourly[name],midnight[name]=_hourly_cumulative(values,-1 if name in ("e","pev") else 1,
                                                            params["native_era5land"]["mm_per_m"])
        covariates={field:float(weather.uniform(*bounds)) for field,bounds in cfg["synthetic_covariate_ranges"].items()}
        covariates["annual_p_mean_mm"]=float(rain.sum()/(last-first+1))
        covariates["apr_sep_t2m_mean_c"]=temperature-params["native_era5land"]["kelvin_offset"]
        yield dict(grid_id=grid,block_id=block,hourly=dict(first_date=date(first,1,1),hourly=hourly,next_midnight=midnight),
                   support=dict(mask_include=True,windows=windows,phenology_mode="dynamic",land_cover=land_cover),
                   lai_records=records,covariates=covariates,planned_processes=plans)


def simulate_hourly_null(scenario, repetition, params):
    """逐格点经过小时—M6链再汇合；非零潜在过程情景的Q3真值保留未知。"""
    from src.M6.scr_link_exposures import link_exposures
    from src.M7.scr_simulate_m2_m3 import prepare_hourly_native_chain

    events=[];exposures=[];risk=[];blocks={};diagnostics=[]
    for source in hourly_null_inputs(params,scenario,repetition):
        grid=source["grid_id"]
        file_count=None
        if params["lai"]["calibration"]["hourly_null_v7"].get("m1_file_roundtrip",False):
            from src.M7.scr_simulate_m1_files import replay_synthetic_hourly
            decoded,terminal,file_count=replay_synthetic_hourly(source["hourly"]["first_date"],
                source["hourly"]["hourly"],source["hourly"]["next_midnight"],params)
            source["hourly"]["hourly"]=decoded
            source["hourly"]["next_midnight"]=terminal
        chain=prepare_hourly_native_chain({grid:source["hourly"]},{grid:source["support"]},
                                         source["lai_records"],params,"era5land__era5land")
        linked,_=link_exposures(chain["events"],chain["pentads"],chain["vegetation"],
                                {grid:source["covariates"]},params,include_audit=False,
                                variant=params["lai"]["calibration"].get("variant","main"))
        events.extend(chain["events"]);exposures.extend(linked);risk.extend(chain["risk"])
        detailed=scenario in {"latent_duration_main_exploratory","latent_duration_interaction_exploratory"}
        process_audit,process_details=audit_planned_processes(source["planned_processes"],chain["events"],linked,chain["risk"],chain["lai_annual_truth"],
                                                             include_details=True)
        for index,row in enumerate(chain["lai_diagnostics"]):
            # 每格点仅一行携带文件数，避免跨年度重复计数。
            diagnostics.append({**row,"m1_files_checked":file_count if index==0 else 0 if file_count is not None else None,
                                "process_mapping_details":process_details if detailed and index==0 else [],
                                **{key:value if index==0 else 0 for key,value in process_audit.items()}})
        blocks[grid]=source["block_id"]
    truth={name:(0. if scenario.startswith("null_") else None) for name in
           ("q3_recovery_risk_L","q3_recovery_risk_I","q3_fr_L","q3_fr_I")}
    return events,exposures,risk,blocks,truth,diagnostics
