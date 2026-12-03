"""脚本名：scr_denoise_calibration.py（M7 · LAI推断模拟校准）。

功能：生成含时空依赖、重复暴露与右删失的已知真值Q3合成数据并复用正式拟合器。
作者：Codex。版本：2026-11-28。
输入：统一配置、登记种子及情景；输出：逐次估计和模拟统计。
日志、检查点及持久化由统一入口负责。运行：workflow.run_module M7。
"""
from collections import defaultdict
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import re
import numpy as np
from scipy.stats import beta as beta_distribution
from src.M7.scr_fit_route1_models import fit_route1_models
from src.M7.scr_simulate_native_inputs import simulate_native_inputs,PARTIAL_SCENARIOS,conditional_marginal_truth


def simulate(scenario, repetition, params):
    """合成原生LAI与深层水并调用实际M4—M6；返回模型所需五项。"""
    if params["lai"]["calibration"].get("simulation_version")=="hourly_null_v7":
        from src.M7.scr_simulate_hourly_null import simulate_hourly_null
        return simulate_hourly_null(scenario,repetition,params)[:5]
    if params["lai"]["calibration"].get("simulation_version") not in {"native_m6_partial_v5","native_m6_quality_v6"}:
        raise ValueError("模拟校准版本未登记或不支持。")
    return simulate_native_inputs(scenario, repetition, params)[:5]


def support_failure_reasons(status, params):
    """解释现有Q3支撑门；只报告实际到达的检查，不改变模型放行。"""
    if status["support_gate"] == "passed":
        return []
    n=status["n_event"]
    if not n:
        return ["no_eligible_events"]
    settings=params["infer"]
    reasons=[]
    if n<settings["min_n"]: reasons.append("min_n")
    if status.get("n_eff") is not None and status["n_eff"]<settings["min_n_eff"]: reasons.append("min_n_eff")
    if status["n_resampling_block"]<settings["min_blocks"]: reasons.append("min_blocks")
    if status.get("n_outcome") is not None and min(status["n_outcome"],status["n_nonoutcome"])<settings["min_event_per_arm"]:
        reasons.append("min_event_per_arm")
    if reasons:
        return reasons
    if status.get("convergence_status")=="constant_exposure":
        return ["constant_exposure"]
    if status.get("conservative_epv") is not None and status["conservative_epv"]<settings["epv_min"]:
        return ["epv_min"]
    return ["unclassified"]


def fit_replicate(scenario, repetition, params, identity):
    """运行真实Q3拟合与原门槛；未放行的检验保留失败状态。"""
    version=params["lai"]["calibration"].get("simulation_version")
    if version not in {"native_m6_partial_v5","native_m6_quality_v6","hourly_null_v7"}:
        raise ValueError("模拟校准版本未登记或不支持。")
    if version=="hourly_null_v7":
        from src.M7.scr_simulate_hourly_null import simulate_hourly_null
        events,exposures,risk,blocks,truth,diagnostics=simulate_hourly_null(scenario,repetition,params)
    else:
        events,exposures,risk,blocks,truth,diagnostics=simulate_native_inputs(scenario,repetition,params)
    failures=[{key: row[key] for key in ("grid_id","year","status","n_failed","n_failed_pixels")}
              for row in diagnostics if row["status"] != "passed"]
    event_flow=dict(n_total_event=len(events),n_right_censored=sum(bool(event.get("right_censored")) for event in events),
                    n_missing_censored=sum(event.get("censor_type")=="missing" for event in events),
                    n_fr_unknown=sum(event.get("F_R") is None for event in events))
    quality={key:sum(row[key] for row in diagnostics) if all(key in row for row in diagnostics) else None
             for key in ("qa_total","qa_accepted","qa_rejected")}
    m1_count=(sum(row["m1_files_checked"] for row in diagnostics)
              if diagnostics and all(row.get("m1_files_checked") is not None for row in diagnostics) else None)
    process_fields=("n_planned_process","n_interval_matched","n_interval_ambiguous","n_interval_unmatched","n_unmatched_event")
    process_counts={key:sum(row[key] for row in diagnostics) if diagnostics and all(key in row for row in diagnostics)
                    else None for key in process_fields}
    detailed=scenario in {"latent_duration_main_exploratory","latent_duration_interaction_exploratory"}
    mapping=[item for row in diagnostics for item in row.get("process_mapping_details",[])] if version=="hourly_null_v7" and detailed else None
    process_mapping=json.dumps(mapping,ensure_ascii=False,sort_keys=True) if mapping is not None else None
    process_summary_fields=("n_long_planned","n_long_matched","n_short_planned","n_short_matched",
                            "n_paired_lai_trend","paired_lai_trend_bias","paired_lai_trend_rmse","process_outcome_summary",
                            "generation_logit_all_status","generation_logit_all_lai","generation_logit_all_interaction",
                            "generation_logit_matched_status","generation_logit_matched_lai","generation_logit_matched_interaction")
    if mapping is not None:
        from src.M7.scr_simulate_hourly_null import summarize_process_mapping
        process_summary=summarize_process_mapping(mapping,params)
    else:
        process_summary=dict.fromkeys(process_summary_fields)
    fit=fit_route1_models(events,exposures,risk,blocks,{},params,identity,selection="q3_lai",
                          capture_calibration_reference=True)
    generator=diagnostics[0].get("generative_model") if diagnostics else None
    margins={(r["analysis_id"],r["deep_reference"]):r for r in fit["model_marginal"]
             if r.get("LAI_reference")=="plus_1sd"}
    manifests={r["analysis_id"]:r for r in fit["model_fit_manifest"]}
    coeff={(r["analysis_id"],r["term"]):r for r in fit["model_result"]}
    result=[]
    for analysis,target in truth.items():
        term="LAI_trend_x_deep" if analysis.endswith("_I") else "LAI_trend"
        row=coeff.get((analysis,term),{})
        def sd(name):
            text=coeff.get((analysis,name),{}).get("standardization") or ""
            try:return float(dict(part.split("=",1) for part in text.split(";"))["sd"])
            except (ValueError,KeyError):return None
        scale=sd("LAI_trend")
        if analysis.endswith("_I"):
            deep=sd("deep_SM_pre4_percentile")
            scale=scale*deep if scale and deep else None
        def original(key):
            value=row.get(key)
            return value/scale if value is not None and scale else None
        status=manifests[analysis]
        calibration = None
        if analysis.endswith("_I"):
            ref=status.get("calibration_reference")
            calibration=[]
            for q in params["route1"]["deep_marginal_quantiles"]:
                label=f"P{q*100:g}"
                observed=margins.get((analysis,label),{})
                start=ref["lai_start"] if ref else None
                end=ref["lai_end"] if ref else None
                deep=ref["deep"][label] if ref else None
                actual=(conditional_marginal_truth(generator,analysis,start,end,deep)
                        if generator is not None and ref is not None else None)
                calibration.append(dict(reference=label,lai_start=start,lai_end=end,deep=deep,truth=actual,
                    estimate=observed.get("probability_difference" if analysis=="q3_fr_I" else "risk_difference"),
                    ci_low=observed.get("difference_ci_low"),ci_high=observed.get("difference_ci_high")))
        result.append(dict(scenario=scenario,repetition=repetition,simulation_version=params["lai"]["calibration"]["simulation_version"],analysis_id=analysis,truth=target,
            estimate=original("estimate"),ci_low=original("ci_low"),ci_high=original("ci_high"),
            p_holm=row.get("p_holm"),inference_level=status.get("inference_level"),
            convergence_status=status.get("convergence_status"),
            **{field:status.get(field) for field in ("n_event","n_exposure","n_block","n_resampling_block","n_year","n_outcome",
                "n_nonoutcome","n_eff","conservative_epv","support_gate")},
            support_failure_reasons=json.dumps(support_failure_reasons(status,params)),
            bootstrap_success=status.get("bootstrap_success"),bootstrap_requested=status.get("bootstrap_requested"),
            bootstrap_failure_counts=status.get("bootstrap_failure_counts"),
            annual_requested=len(diagnostics),annual_failure_details=json.dumps(failures,ensure_ascii=False,sort_keys=True),
            m1_files_checked=m1_count,
            process_mapping_details=process_mapping if analysis=="q3_recovery_risk_L" else None,
            marginal_calibration=json.dumps(calibration,ensure_ascii=False,sort_keys=True) if calibration is not None else None,
            generative_model=json.dumps(generator,sort_keys=True) if analysis=="q3_recovery_risk_I" and generator else None,
            **event_flow,**quality,**process_counts,**process_summary))
    return result


def summarize(rows, params, *, mode="formal"):
    """失败计入覆盖失败及保守错误率；报告点估计偏差、MC误差及二项单侧界。"""
    cfg=params["lai"]["denoise_validation"]
    groups=defaultdict(list)
    for row in rows:groups[row["scenario"],row["analysis_id"]].append(row)
    output=[]
    for (scenario,analysis),group in sorted(groups.items()):
        n_fitted=sum(r.get("inference_level") in {"point_estimate", "formal", "sensitivity_interval"} for r in group)
        fit_rate=n_fitted/len(group)
        valid=[r for r in group if r["truth"] is not None]
        estimates=[r["estimate"]-r["truth"] for r in valid if r["estimate"] is not None]
        squared=np.square(estimates)
        rmse=float(np.sqrt(np.mean(squared))) if estimates else None
        # 对均方误差应用delta法；所有误差均为零时经验标准误为零。
        rmse_mcse=(float(np.std(squared,ddof=1)/(2*rmse*sqrt(len(estimates)))) if rmse else 0.) if len(estimates)>1 else None
        covers=[r["ci_low"] is not None and r["ci_high"] is not None and r["ci_low"]<=r["truth"]<=r["ci_high"] for r in valid]
        n=len(valid);success=sum(covers)
        coverage=success/n if n else None
        lower=float(beta_distribution.ppf(cfg["alpha"],success,n-success+1)) if success and n else 0. if n else None
        output.append(dict(scenario=scenario,simulation_version=params["lai"]["calibration"]["simulation_version"],analysis_id=analysis,n_replicates=len(group),n_truth=n,
            n_fitted=n_fitted,fit_rate=fit_rate,fit_rate_mcse=sqrt(fit_rate*(1-fit_rate)/len(group)),
            n_point=len(estimates),n_interval=sum(r["ci_low"] is not None and r["ci_high"] is not None for r in valid),
            bias=float(np.mean(estimates)) if estimates else None,
            rmse=rmse,rmse_mcse=rmse_mcse,
            coverage=coverage,coverage_lower_one_sided=lower,
            coverage_mcse=sqrt(coverage*(1-coverage)/n) if n else None,
            bias_mcse=float(np.std(estimates,ddof=1)/sqrt(len(estimates))) if len(estimates)>1 else None,
            coverage_gate=("not_applicable" if not n else "pilot_only" if mode!="formal" or n<cfg["formal_repetitions"] else
                           "conditional_passed" if lower is not None and lower>=cfg["coverage_lower_min"] else "not_passed"),
            end_to_end_gate="not_evaluated",
            analysis_role="synthetic_conditional_original_units"))
    # 逐参考点汇总；旧检查点或参考点不可定义的重复仍留在总分母中。
    for (scenario,analysis),group in sorted(groups.items()):
        if not analysis.endswith("_I"):
            continue
        for q in params["route1"]["deep_marginal_quantiles"]:
            label=f"P{q*100:g}"
            items=[]
            for row in group:
                payload=json.loads(row["marginal_calibration"]) if row.get("marginal_calibration") else []
                items.append(next((item for item in payload if item["reference"]==label), {}))
            valid=[item for item in items if item.get("truth") is not None]
            errors=[item["estimate"]-item["truth"] for item in valid if item.get("estimate") is not None]
            n=len(valid)
            squared=np.square(errors)
            rmse=float(np.sqrt(np.mean(squared))) if errors else None
            rmse_mcse=((float(np.std(squared,ddof=1)/(2*rmse*sqrt(len(errors)))) if rmse else 0.)
                       if len(errors)>1 else None)
            success=sum(item.get("ci_low") is not None and item.get("ci_high") is not None and
                        item["ci_low"]<=item["truth"]<=item["ci_high"] for item in valid)
            coverage=success/n if n else None
            lower=float(beta_distribution.ppf(cfg["alpha"],success,n-success+1)) if success else 0. if n else None
            output.append(dict(scenario=scenario,simulation_version=params["lai"]["calibration"]["simulation_version"],
                analysis_id=f"{analysis}__marginal_{label}",n_replicates=len(group),n_truth=n,
                n_truth_unavailable=len(group)-n,n_point=len(errors),
                n_interval=sum(item.get("ci_low") is not None and item.get("ci_high") is not None for item in valid),
                bias=float(np.mean(errors)) if errors else None,
                bias_mcse=float(np.std(errors,ddof=1)/sqrt(len(errors))) if len(errors)>1 else None,
                rmse=rmse,rmse_mcse=rmse_mcse,
                coverage=coverage,coverage_conservative=success/len(group) if n else None,coverage_lower_one_sided=lower,
                coverage_mcse=sqrt(coverage*(1-coverage)/n) if n else None,
                coverage_gate=("not_applicable" if not n and params["lai"]["calibration"]["simulation_version"]=="hourly_null_v7" else
                    "not_evaluated" if n<len(group) else
                    "pilot_only" if mode!="formal" or n<cfg["formal_repetitions"] else
                    "conditional_passed" if lower>=cfg["coverage_lower_min"] else "not_passed"),
                end_to_end_gate="not_evaluated",analysis_role="synthetic_latent_intervention_marginal_sample_reference"))
    by_rep=defaultdict(list)
    for row in rows:
        if row["scenario"].startswith("null_"):
            by_rep[row["scenario"],row["repetition"]].append(row)
    for scenario in sorted({key[0] for key in by_rep}):
        repetitions=[group for (name,_),group in by_rep.items() if name==scenario]
        bad=0;failed=0
        for group in repetitions:
            p=[r.get("p_holm") for r in group]
            missing=len(group)!=4 or any(v is None or not np.isfinite(v) for v in p)
            failed+=missing
            # 未取得完整家族检验时按拒绝计，给出保守的错误率上界。
            bad+=missing or any(v<params["multiple_testing"]["family_alpha"] for v in p if v is not None)
        n=len(repetitions);fwer=bad/n
        upper=float(beta_distribution.ppf(1-cfg["alpha"],bad+1,n-bad)) if bad<n else 1.
        output.append(dict(scenario=scenario,simulation_version=params["lai"]["calibration"]["simulation_version"],analysis_id="q3_family",n_replicates=n,n_truth=n,
            n_inference_failed=failed,fwer_conservative=fwer,fwer_upper_one_sided=upper,
            fwer_mcse=sqrt(fwer*(1-fwer)/n),
            fwer_gate=("pilot_only" if mode!="formal" or n<cfg["formal_repetitions"] else
                       "conditional_passed" if upper<=cfg["fwer_upper_max"] else "not_passed"),
            end_to_end_gate="not_evaluated",
            analysis_role="synthetic_holm_family_failures_as_rejections"))
    return output


def validate_replicate_rows(rows, scenario, repetition, params):
    """核验单次重复四个模型及其身份；失败模型必须保留而不是丢行。"""
    analyses={"q3_recovery_risk_L","q3_recovery_risk_I","q3_fr_L","q3_fr_I"}
    if not isinstance(rows,list) or len(rows)!=len(analyses) or any(not isinstance(row,dict) for row in rows):
        raise ValueError("模拟检查点必须包含四条模型记录。")
    if {row.get("analysis_id") for row in rows}!=analyses:
        raise ValueError("模拟检查点模型集合缺失或重复。")
    version=params["lai"]["calibration"]["simulation_version"]
    fields={"scenario","repetition","simulation_version","analysis_id","truth","estimate","ci_low","ci_high",
            "p_holm","inference_level","convergence_status","bootstrap_success","bootstrap_requested",
            "bootstrap_failure_counts","annual_requested","annual_failure_details","n_event","n_exposure",
            "n_block","n_resampling_block","n_year","n_outcome","n_nonoutcome","n_eff","conservative_epv","support_gate","support_failure_reasons","m1_files_checked",
            "n_total_event","n_right_censored","n_missing_censored","n_fr_unknown","n_planned_process",
            "n_interval_matched","n_interval_ambiguous","n_interval_unmatched","n_unmatched_event","process_mapping_details",
            "n_long_planned","n_long_matched","n_short_planned","n_short_matched","n_paired_lai_trend",
            "paired_lai_trend_bias","paired_lai_trend_rmse","process_outcome_summary","generation_logit_all_status","generation_logit_all_lai",
            "generation_logit_all_interaction","generation_logit_matched_status","generation_logit_matched_lai",
            "generation_logit_matched_interaction"}
    owner=next(row for row in rows if row["analysis_id"]=="q3_recovery_risk_I")
    encoded=owner.get("generative_model")
    if any(row.get("generative_model") is not None for row in rows if row is not owner):
        raise ValueError("生成机制只能保存在恢复风险I模型行。")
    generator=None
    if encoded is not None:
        try:
            generator=json.loads(encoded)
            keys={"lai_center","lai_scale","deep_center","deep_scale","beta","interaction","fr_intercept","recovery_intercept","horizon"}
            if set(generator)!=keys or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not np.isfinite(v) for v in generator.values()):
                raise ValueError("生成机制字段无效")
            cfg=params["lai"]["calibration"]
            expected_beta=0. if scenario.startswith("null_") else cfg["true_trend_beta"]
            expected_interaction=cfg["true_interaction_beta"] if scenario=="interaction_spatiotemporal" else 0.
            if (version=="hourly_null_v7" or generator["lai_scale"]<=0 or generator["deep_scale"]<=0
                or generator["beta"]!=expected_beta or generator["interaction"]!=expected_interaction
                or generator["fr_intercept"]!=cfg["fr_intercept"] or generator["recovery_intercept"]!=cfg["recovery_intercept"]
                or generator["horizon"]!=params["route1"]["recovery_risk_h"]):
                raise ValueError("生成机制与登记不一致")
        except (TypeError,ValueError,KeyError) as error:
            raise ValueError("模拟生成机制不可读取或无效。") from error
    for row in rows:
        if not fields.issubset(row):raise ValueError("模拟模型记录缺少失败审计或估计字段。")
        if (row.get("scenario")!=scenario or row.get("repetition")!=repetition
                or row.get("simulation_version")!=version):
            raise ValueError("模拟模型记录的情景、重复或版本身份不一致。")
        if row.get("marginal_calibration") is not None:
            try:
                entries=json.loads(row["marginal_calibration"])
                labels={f"P{q*100:g}" for q in params["route1"]["deep_marginal_quantiles"]}
                if (not row["analysis_id"].endswith("_I") or not isinstance(entries,list)
                    or len(entries)!=len(labels) or {item["reference"] for item in entries}!=labels):
                    raise ValueError("参考点集合不一致")
                for item in entries:
                    for key in ("lai_start","lai_end","deep","truth","estimate","ci_low","ci_high"):
                        value=item[key]
                        if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not np.isfinite(value)):
                            raise ValueError("参考点或结果不是有限数")
                    if (item["ci_low"] is None)!=(item["ci_high"] is None) or (
                        item["ci_low"] is not None and item["ci_low"]>item["ci_high"]):
                        raise ValueError("边际区间无效")
                    refs=[item[k] for k in ("lai_start","lai_end","deep")]
                    if any(v is None for v in refs) and not all(v is None for v in refs):
                        raise ValueError("参考点部分缺失")
                    expected=(conditional_marginal_truth(generator,row["analysis_id"],*refs)
                              if generator is not None and refs[0] is not None else None)
                    if (expected is None)!=(item["truth"] is None) or (expected is not None and
                            not np.isclose(expected,item["truth"],rtol=1e-12,atol=1e-12)):
                        raise ValueError("边际生成真值与参考点不一致")
            except (TypeError,ValueError,KeyError) as error:
                raise ValueError("模拟边际校准记录无效。") from error
        n_event=row["n_event"]
        if not isinstance(n_event,int) or isinstance(n_event,bool) or n_event<0:
            raise ValueError("模拟模型事件分母无效。")
        for field in ("n_exposure","n_block","n_resampling_block","n_year","n_outcome","n_nonoutcome"):
            value=row[field]
            if value is not None and (not isinstance(value,int) or isinstance(value,bool) or not 0<=value<=n_event):
                raise ValueError(f"模拟模型支撑计数无效：{field}")
        if (row["n_outcome"] is None)!=(row["n_nonoutcome"] is None) or (
                row["n_outcome"] is not None and row["n_outcome"]+row["n_nonoutcome"]!=n_event):
            raise ValueError("模拟模型结局两侧计数与事件分母不闭合。")
        for field in ("n_eff","conservative_epv"):
            value=row[field]
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float))
                                      or not np.isfinite(value) or value<0):
                raise ValueError(f"模拟模型支撑指标无效：{field}")
        if row["support_gate"] not in {"passed","insufficient_support"}:
            raise ValueError("模拟模型支撑门状态无效。")
        try: reasons=json.loads(row["support_failure_reasons"])
        except (TypeError,ValueError) as error: raise ValueError("模拟模型支撑失败原因不可读取。") from error
        if reasons!=support_failure_reasons(row,params):
            raise ValueError("模拟模型支撑失败原因与模型清单不一致。")
        total=row["n_total_event"]
        counts=[row[field] for field in ("n_total_event","n_right_censored","n_missing_censored","n_fr_unknown")]
        if (any(not isinstance(value,int) or isinstance(value,bool) or value<0 for value in counts)
                or n_event>total or row["n_missing_censored"]>row["n_right_censored"]
                or row["n_right_censored"]>total or row["n_fr_unknown"]>total):
            raise ValueError("模拟事件、删失或未知结局计数无效。")
        unknown_truth=(scenario=="interaction_spatiotemporal" and row["analysis_id"].endswith("_L")) or (
            version=="hourly_null_v7" and scenario in {"latent_duration_main_exploratory","latent_duration_interaction_exploratory"})
        if row["truth"] is None and not unknown_truth:
            raise ValueError("模拟模型缺少应已知的生成真值。")
        for field in ("truth","estimate","ci_low","ci_high","p_holm"):
            value=row.get(field)
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not np.isfinite(value)):
                raise ValueError(f"模拟模型记录的{field}不是有限数或空值。")
        p=row.get("p_holm")
        if p is not None and not 0<=p<=1:raise ValueError("模拟模型调整p值超出范围。")
        if (row.get("ci_low") is None)!=(row.get("ci_high") is None):
            raise ValueError("模拟模型区间上下限必须同时存在或同时为空。")
        if row.get("ci_low") is not None and row["ci_low"]>row["ci_high"]:
            raise ValueError("模拟模型区间上下限顺序无效。")
        requested=row.get("bootstrap_requested")
        if requested is not None and requested!=params["block"]["bootstrap_n"]:
            raise ValueError("模拟模型自举请求数与登记不符。")
        success=row["bootstrap_success"];failure_counts=row["bootstrap_failure_counts"]
        if requested is None:
            if success is not None or failure_counts is not None:raise ValueError("未执行自举却存在自举计数。")
        else:
            try:failures=json.loads(failure_counts)
            except (TypeError,ValueError) as error:raise ValueError("模拟自举失败分类不可读取。") from error
            if (not isinstance(success,int) or isinstance(success,bool) or not 0<=success<=requested
                    or not isinstance(failures,dict) or any(not isinstance(v,int) or isinstance(v,bool) or v<0 for v in failures.values())
                    or success+sum(failures.values())!=requested):
                raise ValueError("模拟自举成功与失败分母不闭合。")
        try:annual_failures=json.loads(row["annual_failure_details"])
        except (TypeError,ValueError) as error:raise ValueError("模拟年度失败明细不可读取。") from error
        count=row["annual_requested"]
        if (not isinstance(count,int) or isinstance(count,bool) or count<=0 or not isinstance(annual_failures,list)
                or len(annual_failures)>count or any(not isinstance(v,dict) or not {"grid_id","year","status","n_failed","n_failed_pixels"}.issubset(v) for v in annual_failures)):
            raise ValueError("模拟年度失败明细或请求分母无效。")
    if len({(row["annual_requested"],row["annual_failure_details"]) for row in rows})!=1:
        raise ValueError("同一次模拟四模型的年度失败分母不一致。")
    if len({tuple(row[field] for field in ("n_total_event","n_right_censored","n_missing_censored","n_fr_unknown")) for row in rows})!=1:
        raise ValueError("同一次模拟四模型的事件样本流不一致。")
    process_fields=("n_planned_process","n_interval_matched","n_interval_ambiguous","n_interval_unmatched","n_unmatched_event")
    if len({tuple(row[field] for field in process_fields) for row in rows})!=1:
        raise ValueError("同一次模拟四模型的预设过程审计不一致。")
    process=[rows[0][field] for field in process_fields]
    if version=="hourly_null_v7":
        first,last=params["clim"]["base_window"]
        expected_process=params["lai"]["calibration"]["block_count"]*(last-first+1)*params["lai"]["calibration"]["events_per_cluster"]
        if (any(not isinstance(value,int) or isinstance(value,bool) or value<0 for value in process)
                or process[0]!=expected_process or process[0]!=sum(process[1:4])
                or process[1]+process[4]!=rows[0]["n_total_event"]):
            raise ValueError("合成预设过程的区间匹配分母不闭合。")
    elif any(value is not None for value in process):
        raise ValueError("当前模拟版本不应包含小时预设过程审计。")
    detailed=version=="hourly_null_v7" and scenario in {"latent_duration_main_exploratory","latent_duration_interaction_exploratory"}
    owner=next(row for row in rows if row["analysis_id"]=="q3_recovery_risk_L")
    mapping_value=owner["process_mapping_details"]
    if any(row["process_mapping_details"] is not None for row in rows if row is not owner):
        raise ValueError("过程映射明细只能保存在每次重复的恢复风险L模型行。")
    if detailed:
        try: mapping=json.loads(mapping_value)
        except (TypeError,ValueError) as error: raise ValueError("模拟过程映射明细不可读取。") from error
        if (not isinstance(mapping,list) or len(mapping)!=process[0]
                or any(not isinstance(item,dict) or item.get("match_status") not in
                       {"unique_interval","ambiguous_interval","unmatched_interval"} for item in mapping)
                or sum(item["match_status"]=="unique_interval" for item in mapping)!=process[1]
                or sum(item["match_status"]=="ambiguous_interval" for item in mapping)!=process[2]
                or sum(item["match_status"]=="unmatched_interval" for item in mapping)!=process[3]):
            raise ValueError("模拟过程映射明细与匹配计数不一致。")
        from src.M7.scr_simulate_hourly_null import summarize_process_mapping
        expected_summary=summarize_process_mapping(mapping,params,fit_generation=False)
        if any(row.get(field)!=value for row in rows for field,value in expected_summary.items()):
            raise ValueError("模拟过程汇总与映射明细不一致。")
        for label in ("all","matched"):
            status=f"generation_logit_{label}_status"
            fields=(f"generation_logit_{label}_lai",f"generation_logit_{label}_interaction")
            values={(row[status],row[fields[0]],row[fields[1]]) for row in rows}
            if len(values)!=1:
                raise ValueError("同一次模拟四模型的生成机制诊断不一致。")
            state,first,interaction=next(iter(values))
            allowed={"fitted","rank_deficient","no_outcome_variation","singular_information_possible_separation",
                     "nonconverged","possible_separation","no_processes"}
            if (state not in allowed or (state=="fitted" and any(
                    isinstance(value,bool) or not isinstance(value,(int,float)) or not np.isfinite(value)
                    for value in (first,interaction))) or (state!="fitted" and (first is not None or interaction is not None))):
                raise ValueError("模拟生成机制诊断状态或估计无效。")
    elif mapping_value is not None:
        raise ValueError("当前模拟情景不应包含潜在过程映射明细。")
    elif any(row[field] is not None for row in rows for field in ("n_long_planned","n_long_matched","n_short_planned",
             "n_short_matched","n_paired_lai_trend","paired_lai_trend_bias","paired_lai_trend_rmse","process_outcome_summary",
             "generation_logit_all_status","generation_logit_all_lai","generation_logit_all_interaction",
             "generation_logit_matched_status","generation_logit_matched_lai","generation_logit_matched_interaction")):
        raise ValueError("当前模拟情景不应包含潜在过程汇总。")
    m1_counts={row["m1_files_checked"] for row in rows}
    if len(m1_counts)!=1:
        raise ValueError("同一次模拟四模型的M1文件检查计数不一致。")
    m1_count=next(iter(m1_counts))
    m1_enabled=(version=="hourly_null_v7" and params["lai"]["calibration"]["hourly_null_v7"].get("m1_file_roundtrip",False))
    if m1_enabled:
        first,last=params["clim"]["base_window"]
        expected=params["lai"]["calibration"]["block_count"]*((last-first+1)*12*3+1)
        if isinstance(m1_count,bool) or not isinstance(m1_count,int) or m1_count!=expected:
            raise ValueError("模拟M1检查文件数与登记格点及月份不一致。")
    elif m1_count is not None:
        raise ValueError("未启用模拟M1文件读取却有检查文件计数。")
    if version in {"native_m6_quality_v6","hourly_null_v7"}:
        qa_fields=("qa_total","qa_accepted","qa_rejected")
        for row in rows:
            counts=[row.get(key) for key in qa_fields]
            if any(not isinstance(v,int) or isinstance(v,bool) or v<0 for v in counts) or counts[0]<=0 or counts[1]+counts[2]!=counts[0]:
                raise ValueError("模拟质量位审计分母不闭合。")
        if len({tuple(row[key] for key in qa_fields) for row in rows})!=1:
            raise ValueError("同一次模拟四模型的质量位分母不一致。")
    return rows


def run_calibration(params, identity, checkpoint_dir, *, mode, report=None):
    """按情景和重复原子检查点续跑；正式验收不降低500次空间自举。"""
    from workflow.freeze_m0 import atomic_write, json_bytes
    from time import monotonic
    cfg=params["lai"]["denoise_validation"]
    if mode not in {"pilot","formal"}:
        raise ValueError("模拟校准模式须为 pilot 或 formal。")
    if params["lai"]["calibration"]["simulation_version"]=="hourly_null_v7" and mode!="pilot":
        raise ValueError("hourly_null_v7仅支持技术试验，尚不支持正式验收。")
    if params["block"]["bootstrap_n"] != cfg["bootstrap_n"]:
        raise ValueError("校准必须使用登记的500次空间块自举。")
    repetitions=cfg["pilot_repetitions"] if mode=="pilot" else cfg["formal_repetitions"]
    if repetitions <= 0:
        raise ValueError("模拟重复次数必须为登记的正整数。")
    scenarios=params["lai"]["calibration"]["scenarios"]
    if (params["lai"]["calibration"]["simulation_version"] in {"native_m6_partial_v5","native_m6_quality_v6"}
            and (not scenarios or not set(scenarios)<=PARTIAL_SCENARIOS)):
        raise ValueError("部分链模拟包含未实现或空的情景集合。")
    if (params["lai"]["calibration"]["simulation_version"]=="hourly_null_v7"
            and (not scenarios or not set(scenarios) <= {"null_clean", "null_random_noise", "null_isolated_low",
                    "null_seasonal_missing", "null_rare_forest", "null_quality_flags",
                    "latent_duration_main_exploratory", "latent_duration_interaction_exploratory"})):
        raise ValueError("hourly_null_v7仅支持已登记的零关联及潜在过程探索情景；请单独登记情景。")
    if len(scenarios)!=len(set(scenarios)) or any(not re.fullmatch(r"[a-z0-9_]+",s) for s in scenarios):
        raise ValueError("模拟情景名不合法或重复。")
    fingerprint=sha256(json_bytes({"params":params,"identity":identity,"mode":mode})).hexdigest()
    root=Path(checkpoint_dir)
    rows=[];durations=defaultdict(list)
    for scenario in scenarios:
        folder=root/mode/scenario
        folder.mkdir(parents=True,exist_ok=True)
        for repetition in range(repetitions):
            path=folder/f"{repetition:05d}.json"
            if path.exists():
                saved=json.loads(path.read_bytes())
                if saved.get("fingerprint")!=fingerprint or saved.get("scenario")!=scenario or saved.get("repetition")!=repetition:
                    raise ValueError("模拟检查点身份不符，请使用新别名；禁止覆盖。")
                result=saved["rows"]
                if saved.get("rows_sha256") != sha256(json_bytes(result)).hexdigest():
                    raise ValueError("模拟检查点结果哈希不符，禁止静默复用。")
                validate_replicate_rows(result,scenario,repetition,params)
                elapsed=saved.get("compute_elapsed_seconds")
                if elapsed is not None and (isinstance(elapsed,bool) or not isinstance(elapsed,(int,float))
                                            or not np.isfinite(elapsed) or elapsed<0):
                    raise ValueError("模拟检查点计算耗时无效。")
            else:
                started=monotonic()
                result=fit_replicate(scenario,repetition,params,identity)
                validate_replicate_rows(result,scenario,repetition,params)
                elapsed=monotonic()-started
                atomic_write(path,json_bytes(dict(fingerprint=fingerprint,scenario=scenario,repetition=repetition,
                    compute_elapsed_seconds=elapsed,rows_sha256=sha256(json_bytes(result)).hexdigest(),rows=result)))
            if elapsed is not None:durations[scenario].append(elapsed)
            rows.extend(result)
            if report:
                report("Q3模拟校准",f"{scenario} · {mode}",done=repetition+1,total=repetitions,unit="重复")
    summary=summarize(rows,params,mode=mode)
    for row in summary:
        times=durations[row["scenario"]]
        row.update(n_timed_repetitions=len(times),compute_elapsed_seconds=sum(times) if times else None)
    return rows,summary
