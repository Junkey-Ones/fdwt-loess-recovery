"""脚本名：scr_simulate_lai_observation.py（M7 · 合成LAI年度处理）。

功能：将合成原生四日槽位按生产候历、现行覆盖口径及候选方法合成为单像元年度值。
作者：Codex。版本：2026-11-29。输入：单像元真值、已质控观测、年份及统一参数。
输出：真值年均、观测年均、原始覆盖及失败状态；由模拟校准调用，不写数据。
运行：通过 workflow.run_module 的M7模拟校准或对应合成测试。
"""
from datetime import date,timedelta
import numpy as np
from src.M2.scr_prepare_era5land import pentad_calendar
from src.M6.scr_denoise_lai import method_identity,smooth_stack
from src.M6.scr_prepare_vegetation import composite_weights,lai_qc,native_year


def simulated_native_product_year(truth, raw, qc, extra, areas, year, params, *, active_pentads=None):
    """以合成产品字节经过生产质量位解码，再执行原生像元年度合成。

    三个产品字段必须是相同形状的 uint8 数组；不合格观测按缺测处理，
    不将合成质量位解释为实际产品误差分布。
    """
    raw=np.asarray(raw);qc=np.asarray(qc);extra=np.asarray(extra)
    if (raw.ndim!=2 or raw.shape!=qc.shape or raw.shape!=extra.shape
            or any(field.dtype!=np.uint8 for field in (raw,qc,extra))):
        raise ValueError("合成LAI产品字段须为同形二维uint8数组。")
    version=params["lai"]["qc_version"]
    if version not in {"main","best_only","aerosol_allowed"}:
        raise ValueError("合成LAI质量规则未登记。")
    good=lai_qc(raw,qc,extra,strict=version=="best_only",allow_aerosol=version=="aerosol_allowed")
    observed=np.where(good,raw.astype(float),np.nan)
    result=simulated_native_grid_year(truth,observed,areas,year,params,active_pentads=active_pentads)
    result.update(qa_total=int(good.size),qa_accepted=int(good.sum()),qa_rejected=int((~good).sum()))
    return result


def simulated_native_grid_year(truth, observed, areas, year, params, *, active_pentads=None):
    """多个原生像元按实际交叠面积聚合，资格仅使用原始观测覆盖。"""
    cfg=params["lai"]["calibration"]
    truth=np.asarray(truth,dtype=float);observed=np.asarray(observed,dtype=float)
    areas=np.asarray(areas,dtype=float)
    start=date(year,1,1);end=date(year+1,1,1)
    slots=((end-start).days+3)//4
    if (truth.ndim!=2 or truth.shape[0]!=slots or observed.shape!=truth.shape
            or areas.shape!=(truth.shape[1],) or not len(areas)
            or not np.all(np.isfinite(areas)&(areas>0)) or cfg["slots_per_year"]!=slots):
        raise ValueError("合成LAI槽位与真实年份日历不一致。")
    low,high=params["lai"]["denoise"]["valid_raw_range"]
    if not np.all(np.isfinite(truth)&(truth>=low)&(truth<=high)):
        raise ValueError("合成LAI真值超出产品有效范围。")
    first,last=cfg["active_slots"]
    if not 0<=first<last<=slots:
        raise ValueError("合成LAI活跃窗口未登记或越界。")
    season_start=start+timedelta(days=4*first)
    season_end=min(end,start+timedelta(days=4*last))-timedelta(days=1)
    calendar=pentad_calendar(year,year,params["time"]["pentads_per_year"],params["time"]["index_base_year"])
    if active_pentads is None:
        active=[i for i,row in enumerate(calendar) if row["start_date"]<=season_end and row["end_date"]>=season_start]
    else:
        active=list(active_pentads)
        if (not active or any(not isinstance(i,int) or isinstance(i,bool) or i<0 or i>=len(calendar) for i in active)
                or len(active)!=len(set(active)) or active!=sorted(active)):
            raise ValueError("合成LAI活跃候序列无效。")
    weights=composite_weights(year,calendar)
    true_total,_,true_count,_=native_year(truth,weights,active)
    _,days,count,_=native_year(observed,weights,active)
    expected_days=sum(calendar[i]["n_days"] for i in active)
    valid=count>0;valid_area=float(areas[valid].sum());total_area=float(areas.sum())
    spatial=float(valid_area/total_area)
    temporal=float(np.dot(areas[valid],days[valid])/(valid_area*expected_days)) if valid_area and expected_days else 0.
    true_annual=float(np.dot(areas,true_total/true_count)/total_area*params["lai"]["scale_factor"])
    if (spatial<params["lai"]["annual_space_cover_min"] or temporal<params["lai"]["annual_time_cover_min"]):
        return dict(true_annual=true_annual,observed_annual=None,temporal_coverage=temporal,spatial_coverage=spatial,
                    status="original_coverage_failed",n_failed=0,n_failed_pixels=0)
    fitted,failed,_,audits=smooth_stack(observed,params,include_reasons=True)
    fitted_total,_,fitted_count,_=native_year(fitted,weights,active)
    n_failed=sum(audit["n_failed"] for audit in audits)
    if np.any(failed) or np.any(fitted_count[valid]!=count[valid]):
        return dict(true_annual=true_annual,observed_annual=None,temporal_coverage=temporal,spatial_coverage=spatial,
                    status="denoise_failed",n_failed=n_failed,n_failed_pixels=int(failed.sum()))
    value=float(np.dot(areas[valid],fitted_total[valid]/fitted_count[valid])/valid_area*params["lai"]["scale_factor"])
    return dict(true_annual=true_annual,observed_annual=value,temporal_coverage=temporal,spatial_coverage=spatial,
                status="passed",n_failed=0,n_failed_pixels=0)


def simulated_native_year(truth, observed, year, params):
    """单像元便捷接口，使用与多像元相同的生产合成规则。"""
    truth=np.asarray(truth,dtype=float);observed=np.asarray(observed,dtype=float)
    if truth.ndim!=1 or observed.ndim!=1:
        raise ValueError("合成LAI单像元槽位必须为一维。")
    return simulated_native_grid_year(truth[:,None],observed[:,None],[1.],year,params)


def simulated_vegetation_rows(records, params, *, phenology_mode="dynamic"):
    """将原生合成结果整理为真实M6暴露连接所需的年度记录与真值。"""
    method=method_identity(params);rows=[];truth={};diagnostics=[]
    for record in records:
        key=(record["grid_id"],record["year"])
        if key in truth:raise ValueError("合成LAI输入存在重复格点年。")
        product_keys={"raw","qc","extra"}
        present=product_keys.intersection(record)
        if present:
            if present!=product_keys or "observed" in record:
                raise ValueError("合成LAI产品字段不完整或与已质控观测混用。")
            result=simulated_native_product_year(record["truth"],record["raw"],record["qc"],record["extra"],
                record["areas"],record["year"],params,active_pentads=record.get("active_pentads"))
        else:
            result=simulated_native_grid_year(record["truth"],record["observed"],record["areas"],record["year"],params,
                                              active_pentads=record.get("active_pentads"))
        truth[key]=result["true_annual"]
        rows.append(dict(grid_id=key[0],year=key[1],vegetation_product="mcd15a3h",phenology_mode=phenology_mode,
            mask_version=params["lai"]["mask_version"],qc_version=params["lai"]["qc_version"],
            vegetation_annual_mean=result["observed_annual"],annual_valid=result["status"]!="original_coverage_failed",
            temporal_coverage=result["temporal_coverage"],spatial_coverage=result["spatial_coverage"],
            denoise_status="failed" if result["status"]=="denoise_failed" else "passed",**method))
        diagnostics.append(dict(grid_id=key[0],year=key[1],**result))
    return rows,truth,diagnostics
