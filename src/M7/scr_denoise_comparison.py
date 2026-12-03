"""脚本名：scr_denoise_comparison.py（M7 · 共同样本降噪对照）。

功能：复用现行拟合器，在同一事件和依赖结构上比较原暴露与候选暴露。
作者：Codex。版本：2026-11-28。
输入：M5事件、M6两套暴露、风险集与空间块；输出：探索性对照表。
日志和文件由统一入口管理。运行：python -m workflow.run_module M7。
"""
from collections import Counter
import json
import numpy as np
from src.M7.scr_fit_route1_models import fit_route1_models


def _sd(row):
    """从拟合器实际标准化记录提取SD；非标准化项返回空值。"""
    text = row.get("standardization") or ""
    try:
        return float(dict(part.split("=", 1) for part in text.split(";"))["sd"])
    except (KeyError, ValueError):
        return None


def _same_value(left, right):
    """比较共同样本中应保持不变的字段，同时识别两侧相同的缺失值。"""
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, (float, np.floating)) and np.isnan(left):
        return isinstance(right, (float, np.floating)) and np.isnan(right)
    return left == right


def audit_lai_isolation(events, baseline, candidate, risk, params):
    """审计全事件输入，确认Q1、Q2和仅深层水模型不受LAI处理影响。"""
    event_map={row["episode_id"]:row for row in events}
    left={row["episode_id"]:row for row in baseline}
    right={row["episode_id"]:row for row in candidate}
    if (len(event_map)!=len(events) or len(left)!=len(baseline) or len(right)!=len(candidate)
            or left.keys()!=event_map.keys() or right.keys()!=event_map.keys()):
        raise ValueError("降噪隔离检查要求事件和两套暴露一一对应。")
    allowed={"LAI_base","LAI_trend","LAI_missing_reason","exposure_complete_L","exposure_complete_I",
             "denoise_method","denoise_version","denoise_params_hash","denoise_status"}
    for key in event_map:
        a,b=left[key],right[key]
        if a.keys()!=b.keys():raise ValueError(f"降噪隔离检查的暴露字段不一致：{key}")
        for field in a.keys()-allowed:
            if not _same_value(a[field],b[field]):
                raise ValueError(f"降噪隔离检查的非LAI字段不一致：{key} {field}")
        for source in (a,b):
            for field in event_map[key].keys() & source.keys():
                if not _same_value(event_map[key][field],source[field]):
                    raise ValueError(f"降噪隔离检查的事件字段被暴露覆盖：{key} {field}")
    if any(row.get("episode_id") not in event_map for row in risk):
        raise ValueError("降噪隔离检查的风险集包含未知事件。")
    q2=sum(bool(row.get("route1_FR_eligible")) and row.get("F_R") is not None for row in events)
    d=sum(bool(left[key].get("exposure_complete_D")) for key in event_map)
    d_fr=sum(bool(left[key].get("exposure_complete_D")) and bool(event_map[key].get("route1_FR_eligible"))
             and event_map[key].get("F_R") is not None for key in event_map)
    return [dict(check_id="q1_shared_event_risk",n_event=len(events),n_risk_row=len(risk),status="passed",
                 analysis_role="posthoc_shared_input_audit"),
            dict(check_id="q2_shared_event_outcome",n_event=q2,n_risk_row=None,status="passed",
                 analysis_role="posthoc_shared_input_audit"),
            dict(check_id="q3_deep_complete",n_event=d,n_risk_row=None,status="passed",
                 analysis_role="posthoc_shared_input_audit"),
            dict(check_id="q3_deep_fr_complete",n_event=d_fr,n_risk_row=None,status="passed",
                 analysis_role="posthoc_shared_input_audit")]


def compare(events, baseline, candidate, risk, blocks, superblocks, params, identity, report=None, *, point_only=False):
    """共同完整案例拟合；所有结果均是后验探索性结果。"""
    left = {row["episode_id"]: row for row in baseline}
    right = {row["episode_id"]: row for row in candidate}
    if len(left) != len(baseline) or len(right) != len(candidate):
        raise ValueError("共同样本暴露中存在重复事件。")
    common_l = {key for key in left.keys() & right.keys()
                if left[key].get("exposure_complete_L") and right[key].get("exposure_complete_L")}
    common_i = {key for key in left.keys() & right.keys()
                if left[key].get("exposure_complete_I") and right[key].get("exposure_complete_I")}
    if not common_i <= common_l:
        raise ValueError("交互模型可计算事件必须属于LAI模型的共同样本。")
    by_id = {row["episode_id"]: row for row in events}
    if len(by_id) != len(events):
        raise ValueError("共同样本事件表中存在重复事件。")
    common = common_l & by_id.keys()
    common_i &= by_id.keys()
    invariant_fields = {"grid_id", "year", "exposure_version", "LAI_exposure_cluster", "LAI_valid_years",
                        "LAI_n_valid_years", "LAI_required_valid_years", "LAI_window_eligible",
                        "shallow_SM_pre4", "shallow_SM_pre4_percentile", "deep_SM_pre4", "deep_SM_pre4_z",
                        "deep_SM_pre4_percentile", "deep_window_start_tabs", "deep_window_end_tabs",
                        "deep_missing_reason", "exposure_complete_D",
                        *params["covariates"]["core"]}
    for key in sorted(common):
        expected_cluster=f'{left[key].get("grid_id")}:{left[key].get("year")}'
        if left[key].get("grid_id") is None or left[key].get("year") is None or left[key].get("LAI_exposure_cluster") != expected_cluster:
            raise ValueError(f"共同样本缺少匹配的格点×年份暴露簇：{key}")
        for field in sorted(invariant_fields):
            if not _same_value(left[key].get(field), right[key].get(field)):
                raise ValueError(f"共同样本的非LAI变量不一致：{key} {field}")
        for source in (left[key],right[key]):
            for field in ("LAI_base","LAI_trend"):
                value=source.get(field)
                if (not isinstance(value,(int,float,np.integer,np.floating)) or isinstance(value,(bool,np.bool_))
                        or not np.isfinite(value)):
                    raise ValueError(f"共同样本可计算标志与LAI暴露不一致：{key} {field}")
            if key in common_i:
                value=source.get("deep_SM_pre4_percentile")
                if (not isinstance(value,(int,float,np.integer,np.floating)) or isinstance(value,(bool,np.bool_))
                        or not np.isfinite(value)):
                    raise ValueError(f"交互模型共同样本缺少有效深层水暴露：{key}")
        # 拟合器会用暴露字段覆盖同名事件字段，禁止覆盖结局、删失或事件身份。
        for source in (left[key], right[key]):
            for field in by_id[key].keys() & source.keys():
                if not _same_value(by_id[key][field], source[field]):
                    raise ValueError(f"共同样本暴露与事件字段不一致：{key} {field}")
    selected_events = [row for row in events if row["episode_id"] in common]
    selected_risk = [row for row in risk if row["episode_id"] in common]
    covers = dict(sorted(Counter(str(row.get("land_cover")) for row in selected_events).items()))
    result = []
    fits = {}
    fixed_reference = {}
    for label, source in (("baseline", left), ("candidate", right)):
        # 逐模型取两种处理均可计算的交集；L模型不要求深层水完整。
        exposures = [{**source[row["episode_id"]], "exposure_complete_L":True,
                      "exposure_complete_I":row["episode_id"] in common_i}
                     for row in selected_events]
        options={"fixed_lai_reference":fixed_reference} if label=="candidate" and fixed_reference else {}
        fit = fit_route1_models(selected_events, exposures, selected_risk, blocks, superblocks,
                                params, identity, report=report, selection="q3_lai", exploratory=True,
                                point_only=point_only,point_marginals=point_only,**options)
        fits[label] = fit
        manifests = {row["analysis_id"]: row for row in fit["model_fit_manifest"]}
        for manifest in fit["model_fit_manifest"]:
            result.append(dict(comparison=label, analysis_id=manifest["analysis_id"], quantity="model_status",
                term="", reference_level="", estimate=None, ci_low=None, ci_high=None, scale=None,
                standardization=None, n_event=manifest.get("n_event"), n_exposure=manifest.get("n_exposure"),
                n_block=manifest.get("n_block"), n_year=manifest.get("n_year"),
                bootstrap_success=manifest.get("bootstrap_success"), bootstrap_requested=manifest.get("bootstrap_requested"),
                bootstrap_failure_counts=manifest.get("bootstrap_failure_counts"),
                convergence_status=manifest.get("convergence_status"), inference_level=manifest.get("inference_level"),
                land_cover_counts=manifest.get("land_cover_counts"), analysis_role="posthoc_exploratory_common_sample"))
        for row in fit["model_result"]:
            manifest = manifests[row["analysis_id"]]
            result.append(dict(comparison=label, analysis_id=row["analysis_id"], quantity="coefficient",
                term=row["term"], reference_level="", estimate=row.get("estimate"),
                ci_low=row.get("ci_low"), ci_high=row.get("ci_high"), scale=row.get("scale"),
                standardization=row.get("standardization"), n_event=manifest.get("n_event"),
                n_exposure=manifest.get("n_exposure"), n_block=manifest.get("n_block"),
                n_year=manifest.get("n_year"), bootstrap_success=manifest.get("bootstrap_success"),
                bootstrap_requested=manifest.get("bootstrap_requested"),
                bootstrap_failure_counts=manifest.get("bootstrap_failure_counts"),
                inference_level=manifest.get("inference_level"), land_cover_counts=manifest.get("land_cover_counts"),
                analysis_role="posthoc_exploratory_common_sample"))
        marginal_means={(row["analysis_id"],row.get("deep_reference")):row.get("LAI_reference_value")
                        for row in fit["model_marginal"] if row.get("LAI_reference")=="mean"}
        for row in fit["model_marginal"]:
            if row.get("LAI_reference") != "plus_1sd":
                continue
            manifest = manifests[row["analysis_id"]]
            if label=="baseline":
                start=marginal_means.get((row["analysis_id"],row.get("deep_reference")))
                end=row.get("LAI_reference_value")
                if start is not None and end is not None:
                    previous=fixed_reference.setdefault(row["analysis_id"],(start,end))
                    if previous!=(start,end):raise ValueError("同一模型的LAI边际参考值不一致。")
            result.append(dict(comparison=label, analysis_id=row["analysis_id"], quantity="marginal",
                term="LAI_trend", reference_level=row.get("deep_reference"),
                lai_reference_start=marginal_means.get((row["analysis_id"],row.get("deep_reference"))),
                lai_reference_end=row.get("LAI_reference_value"),deep_reference_value=row.get("deep_reference_value"),
                estimate=row.get("probability_difference") if row.get("probability_difference") is not None else row.get("risk_difference"), ci_low=row.get("difference_ci_low"),
                ci_high=row.get("difference_ci_high"),
                scale=("cumulative_recovery_difference" if row.get("scale")=="cumulative_recovery"
                       or row.get("risk_difference") is not None else "probability_difference"),
                standardization=None, n_event=manifest.get("n_event"), n_exposure=manifest.get("n_exposure"),
                n_block=manifest.get("n_block"), n_year=manifest.get("n_year"),
                bootstrap_success=manifest.get("bootstrap_success"), bootstrap_requested=manifest.get("bootstrap_requested"),
                bootstrap_failure_counts=manifest.get("bootstrap_failure_counts"),
                inference_level=manifest.get("inference_level"), land_cover_counts=manifest.get("land_cover_counts"),
                analysis_role="posthoc_exploratory_common_sample"))
        for row in fit.get("fixed_lai_marginal",[]):
            manifest=manifests[row["analysis_id"]]
            baseline_row=next((item for item in result if item["comparison"]=="baseline" and
                item["analysis_id"]==row["analysis_id"] and item["quantity"]=="marginal" and
                item["reference_level"]==row["deep_reference"]),None)
            if (baseline_row is None or baseline_row.get("deep_reference_value") is None or
                    not np.isclose(baseline_row["deep_reference_value"],row["deep_reference_value"],rtol=1e-12,atol=1e-12)):
                raise ValueError("固定LAI边际对照的深层水参考值不一致。")
            fixed_row=dict(comparison=label,analysis_id=row["analysis_id"],quantity="fixed_lai_marginal",
                term="LAI_trend",reference_level=row["deep_reference"],lai_reference_start=row["lai_reference_start"],
                lai_reference_end=row["lai_reference_end"],deep_reference_value=row["deep_reference_value"],
                estimate=row["estimate"],ci_low=None,ci_high=None,
                scale="cumulative_recovery_difference" if "recovery_risk" in row["analysis_id"] else "probability_difference",
                n_event=manifest.get("n_event"),n_exposure=manifest.get("n_exposure"),
                n_block=manifest.get("n_block"),n_year=manifest.get("n_year"),land_cover_counts=manifest.get("land_cover_counts"),
                inference_level="point_estimate",analysis_role="posthoc_fixed_lai_point_only")
            result.append(fixed_row)
            if baseline_row["estimate"] is not None:
                result.append({**fixed_row,"quantity":"fixed_lai_difference",
                               "estimate":row["estimate"]-baseline_row["estimate"]})
    first={r["analysis_id"]:r for r in fits["baseline"]["model_fit_manifest"]}
    second={r["analysis_id"]:r for r in fits["candidate"]["model_fit_manifest"]}
    if first.keys()!=second.keys():
        raise ValueError("共同样本拟合返回的模型集合不一致。")
    for analysis in first:
        for field in ("n_event", "n_exposure", "n_block", "n_year", "land_cover_counts"):
            if first[analysis].get(field)!=second[analysis].get(field):
                raise ValueError(f"共同样本的模型支撑不一致：{analysis} {field}")
    # 原单位系数及基线固定尺度只作数值转换，不重新使用或发布新的显著性检验。
    for label, fit in fits.items():
        rows = fit["model_result"]
        scales = {(r["analysis_id"], r["term"]): _sd(r) for r in rows}
        base_scales = {(r["analysis_id"], r["term"]): _sd(r) for r in fits["baseline"]["model_result"]}
        for item in list(result):
            if item["comparison"] != label or item["quantity"] != "coefficient" or item["term"] not in ("LAI_trend", "LAI_trend_x_deep"):
                continue
            a = item["analysis_id"]
            sd_lai = scales.get((a, "LAI_trend"))
            sd_deep = scales.get((a, "deep_SM_pre4_percentile")) if item["term"] == "LAI_trend_x_deep" else 1.
            if not sd_lai or not sd_deep or item["estimate"] is None:
                continue
            factor = 1/(sd_lai*sd_deep)
            original = {**item, "quantity": "original_unit", "scale": "link_per_original_unit"}
            for key in ("estimate", "ci_low", "ci_high"):
                original[key] = item[key]*factor if item[key] is not None else None
            result.append(original)
            base_sd = base_scales.get((a, "LAI_trend"))
            base_deep = base_scales.get((a, "deep_SM_pre4_percentile")) if item["term"] == "LAI_trend_x_deep" else 1.
            if base_sd and base_deep:
                fixed = {**original, "quantity": "fixed_baseline_scale", "scale": "link_per_baseline_sd"}
                for key in ("estimate", "ci_low", "ci_high"):
                    fixed[key] = original[key]*base_sd*base_deep if original[key] is not None else None
                result.append(fixed)
    common=sorted(common)
    summary = dict(n_event=len(common), n_exposure=len({right[k].get("LAI_exposure_cluster") for k in common}),
        n_block=len({blocks.get(right[k]["grid_id"]) for k in common if blocks.get(right[k]["grid_id"]) is not None}),
        n_year=len({right[k]["year"] for k in common}), land_cover_counts=covers,
        n_event_common_L=len(common),n_event_common_I=len(common_i),
        baseline_lai_mean=float(np.mean([left[k]["LAI_base"] for k in common])) if common else None,
        candidate_lai_mean=float(np.mean([right[k]["LAI_base"] for k in common])) if common else None,
        baseline_lai_sd=float(np.std([left[k]["LAI_base"] for k in common],ddof=1)) if len(common)>1 else None,
        candidate_lai_sd=float(np.std([right[k]["LAI_base"] for k in common],ddof=1)) if len(common)>1 else None,
        baseline_trend_mean=float(np.mean([left[k]["LAI_trend"] for k in common])) if common else None,
        candidate_trend_mean=float(np.mean([right[k]["LAI_trend"] for k in common])) if common else None,
        baseline_trend_sd=float(np.std([left[k]["LAI_trend"] for k in common],ddof=1)) if len(common)>1 else None,
        candidate_trend_sd=float(np.std([right[k]["LAI_trend"] for k in common],ddof=1)) if len(common)>1 else None,
        model_manifest={label: fit["model_fit_manifest"] for label,fit in fits.items()})
    return result, summary


def leave_block_out(events, baseline, candidate, risk, blocks, superblocks, params, identity, report=None):
    """逐块删除并重新拟合共同样本；无估计的模型仍输出失败状态。"""
    output = []
    labels = sorted({blocks.get(row["grid_id"]) for row in events if blocks.get(row["grid_id"]) is not None})
    for i, block in enumerate(labels):
        if report:
            report("逐空间块留一", f"排除 {block}", done=i, total=len(labels), unit="空间块")
        retained = [row for row in events if blocks.get(row["grid_id"]) != block]
        ids = {row["episode_id"] for row in retained}
        rows, summary = compare(retained, [r for r in baseline if r["episode_id"] in ids],
            [r for r in candidate if r["episode_id"] in ids], [r for r in risk if r["episode_id"] in ids],
            blocks, superblocks, params, identity, report=report,point_only=True)
        for label, manifests in summary["model_manifest"].items():
            for manifest in manifests:
                analysis = manifest["analysis_id"]
                estimate = next((r["estimate"] for r in rows if r["comparison"] == label
                    and r["analysis_id"] == analysis and r["quantity"] == "coefficient"
                    and r["term"] in ("LAI_trend_x_deep" if analysis.endswith("_I") else "LAI_trend",)), None)
                term="LAI_trend_x_deep" if analysis.endswith("_I") else "LAI_trend"
                def estimate_at_scale(quantity):
                    return next((r["estimate"] for r in rows if r["comparison"]==label
                        and r["analysis_id"]==analysis and r["quantity"]==quantity and r["term"]==term),None)
                output.append(dict(removed_block=str(block), comparison=label, analysis_id=analysis,
                    estimate=estimate,estimate_original=estimate_at_scale("original_unit"),
                    estimate_leave_baseline_scale=estimate_at_scale("fixed_baseline_scale"),
                    n_event=manifest.get("n_event"), n_block=manifest.get("n_block"),
                    marginal_effects=json.dumps({r["reference_level"]:r["estimate"] for r in rows
                        if r["comparison"]==label and r["analysis_id"]==analysis and r["quantity"]=="marginal"},sort_keys=True),
                    convergence_status=manifest.get("convergence_status"),
                    inference_level=manifest.get("inference_level"),
                    bootstrap_success=manifest.get("bootstrap_success"),
                    bootstrap_requested=manifest.get("bootstrap_requested"),
                    bootstrap_failure_counts=manifest.get("bootstrap_failure_counts"),
                    analysis_role="posthoc_block_influence_not_primary"))
    return output
