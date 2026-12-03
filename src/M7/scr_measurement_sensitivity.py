"""脚本名：scr_measurement_sensitivity.py（M7 · LAI测量扰动敏感性）。

功能：以完整原生像元重算年值为输入，重连原有效年暴露并拟合Q3探索模型。
作者：Codex。版本：2026-11-28。
输入：M5事件、M6暴露、逐次扰动年值、风险集、空间块及配置。
输出：逐次模型及失败状态；由工作流写出。运行：统一入口的M7敏感性流程。
"""
import json
from copy import deepcopy
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean
import numpy as np
from src.M5.scr_derive_outcomes import sen_slope
from src.M7.scr_fit_route1_models import fit_route1_models


def relink(exposures, annual):
    """原有效年集合不变；任何年度重算失败都使相应LAI模型不可计算。"""
    lookup={(r["grid_id"],r["year"]):r for r in annual}
    if len(lookup)!=len(annual):
        raise ValueError("扰动年值含重复格点年。")
    output=[]; clusters={}
    for row in exposures:
        years=json.loads(row["LAI_valid_years"])
        if (not isinstance(years,list) or any(not isinstance(y,int) or isinstance(y,bool) for y in years)
                or len(years)!=len(set(years)) or any(y>=row["year"] for y in years)
                or (row.get("window_start_year") is not None and any(y<row["window_start_year"] for y in years))
                or (row.get("window_end_year") is not None and any(y>row["window_end_year"] for y in years))
                or (row.get("LAI_window_eligible") and not years)
                or (row.get("LAI_window_eligible") and row.get("LAI_required_valid_years") is not None
                    and len(years)<row["LAI_required_valid_years"])):
            raise ValueError("扰动暴露包含重复、事件当年或越界的有效年份。")
        cluster=(row["grid_id"],row["year"])
        support=(tuple(years),bool(row["LAI_window_eligible"]))
        if cluster in clusters and clusters[cluster]!=support:
            raise ValueError("同一格点×年份事件的LAI有效年集合不一致。")
        clusters[cluster]=support
        values=[(y,lookup.get((row["grid_id"],y))) for y in years]
        computable=(bool(row["LAI_window_eligible"]) and all(v is not None and v.get("status")=="passed"
                    and v.get("vegetation_annual_mean") is not None for _,v in values))
        records=[(y,v["vegetation_annual_mean"]) for y,v in values] if computable else []
        output.append({**row,"LAI_base":mean(v for _,v in records) if computable else None,
            "LAI_trend":sen_slope(records) if computable else None,
            "exposure_complete_L":bool(row["exposure_complete_L"]) and computable,
            "exposure_complete_I":bool(row["exposure_complete_I"]) and computable,
            "denoise_status":"passed" if computable else "unavailable"})
    return output


def verify_zero_exposures(exposures, annual, params):
    """零扰动须复现冻结候选暴露及其模型完整性，不能只核对原始年值。"""
    cfg=params["lai"]["denoise_validation"]
    for original, recomputed in zip(exposures,relink(exposures,annual)):
        for field in ("LAI_base","LAI_trend"):
            expected,actual=original.get(field),recomputed.get(field)
            if expected is None or actual is None:
                if expected is not None or actual is not None:
                    raise ValueError(f"零扰动重算的候选暴露与冻结值不一致：{original['episode_id']} {field}")
            elif (not np.isfinite(expected) or not np.isfinite(actual) or
                  not np.isclose(actual,expected,rtol=cfg["baseline_rtol"],atol=cfg["baseline_atol"])):
                raise ValueError(f"零扰动重算的候选暴露与冻结值不一致：{original['episode_id']} {field}")
        for field in ("exposure_complete_L","exposure_complete_I"):
            if bool(original.get(field)) != bool(recomputed.get(field)):
                raise ValueError(f"零扰动重算的候选模型资格与冻结值不一致：{original['episode_id']} {field}")


def fit_realization(events, exposures, annual, risk, blocks, superblocks, params, identity, *, mode, scale, repetition, report=None):
    """逐次保留四模型点估计、门槛、失败；不发布为正式误差修正区间。"""
    updated=relink(exposures,annual)
    fit=fit_route1_models(events,updated,risk,blocks,superblocks,params,identity,
                          selection="q3_lai",exploratory=True,point_only=True,report=report)
    coefficients={(r["analysis_id"],r["term"]):r for r in fit["model_result"]}
    failures=[{key:row[key] for key in ("grid_id","year","status","n_observed","n_clipped")}
              for row in annual if row["status"]!="passed"]
    failure_details=json.dumps(failures,ensure_ascii=False,sort_keys=True)
    result=[]
    for manifest in fit["model_fit_manifest"]:
        analysis=manifest["analysis_id"]
        term="LAI_trend_x_deep" if analysis.endswith("_I") else "LAI_trend"
        coef=coefficients.get((analysis,term),{})
        def sd(name):
            value=coefficients.get((analysis,name),{}).get("standardization") or ""
            try:return float(dict(part.split("=",1) for part in value.split(";"))["sd"])
            except (ValueError,KeyError):return None
        factor=sd("LAI_trend")
        if analysis.endswith("_I"):
            deep=sd("deep_SM_pre4_percentile")
            factor=factor*deep if factor and deep else None
        original=coef.get("estimate")/factor if factor and coef.get("estimate") is not None else None
        result.append(dict(mode=mode,scale=scale,repetition=repetition,analysis_id=analysis,term=term,
            estimate=coef.get("estimate"),estimate_original=original,standardization=coef.get("standardization"),
            n_event=manifest.get("n_event"),n_exposure=manifest.get("n_exposure"),
            n_block=manifest.get("n_block"),convergence_status=manifest.get("convergence_status"),
            inference_level=manifest.get("inference_level"),bootstrap_success=manifest.get("bootstrap_success"),
            bootstrap_requested=manifest.get("bootstrap_requested"),
            bootstrap_failure_counts=manifest.get("bootstrap_failure_counts"),
            annual_requested=len(annual),annual_failure_details=failure_details,
            analysis_role="posthoc_assumed_measurement_perturbation"))
    return result


def validate_realization_rows(rows, mode, scale, repetition, params, *, expected_annual=None):
    """核验每次扰动的四模型、身份及完整失败分母。"""
    analyses={"q3_recovery_risk_L","q3_recovery_risk_I","q3_fr_L","q3_fr_I"}
    if (not isinstance(rows,list) or len(rows)!=4 or any(not isinstance(row,dict) for row in rows)
            or {row.get("analysis_id") for row in rows}!=analyses):
        raise ValueError("测量扰动检查点必须包含四条不同模型记录。")
    fields={"mode","scale","repetition","analysis_id","term","estimate","estimate_original","standardization",
            "n_event","n_exposure","n_block","convergence_status","inference_level","bootstrap_success",
            "bootstrap_requested","bootstrap_failure_counts","annual_requested","annual_failure_details","analysis_role"}
    for row in rows:
        if not fields.issubset(row):raise ValueError("测量扰动模型记录缺少审计字段。")
        expected_term="LAI_trend_x_deep" if row["analysis_id"].endswith("_I") else "LAI_trend"
        if (row["mode"]!=mode or row["scale"]!=scale or row["repetition"]!=repetition or row["term"]!=expected_term
                or row["analysis_role"]!="posthoc_assumed_measurement_perturbation"):
            raise ValueError("测量扰动模型记录身份不一致。")
        for name in ("estimate","estimate_original"):
            value=row[name]
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not np.isfinite(value)):
                raise ValueError("测量扰动模型估计不是有限数或空值。")
        requested=row["bootstrap_requested"];success=row["bootstrap_success"];failure_counts=row["bootstrap_failure_counts"]
        if requested is None:
            if success is not None or failure_counts is not None:raise ValueError("未请求自举却存在自举计数。")
        else:
            try:failures=json.loads(failure_counts)
            except (TypeError,ValueError) as error:raise ValueError("测量扰动自举失败分类不可读取。") from error
            if (requested!=params["block"]["bootstrap_n"] or not isinstance(success,int) or isinstance(success,bool)
                    or not 0<=success<=requested or not isinstance(failures,dict)
                    or any(not isinstance(v,int) or isinstance(v,bool) or v<0 for v in failures.values())
                    or success+sum(failures.values())!=requested):
                raise ValueError("测量扰动自举成功与失败分母不闭合。")
        try:annual_failures=json.loads(row["annual_failure_details"])
        except (TypeError,ValueError) as error:raise ValueError("测量扰动年度失败明细不可读取。") from error
        count=row["annual_requested"]
        if (not isinstance(count,int) or isinstance(count,bool) or count<0 or not isinstance(annual_failures,list)
                or len(annual_failures)>count or any(not isinstance(item,dict) or
                    not {"grid_id","year","status","n_observed","n_clipped"}.issubset(item) for item in annual_failures)):
            raise ValueError("测量扰动年度失败明细或请求分母无效。")
        if expected_annual is not None and count!=expected_annual:
            raise ValueError("测量扰动年度请求数与事件有效年支持不一致。")
        keys=[]
        for item in annual_failures:
            observed=item["n_observed"];clipped=item["n_clipped"]
            if (not isinstance(item["grid_id"],str) or not item["grid_id"] or not isinstance(item["year"],int)
                    or isinstance(item["year"],bool) or not isinstance(item["status"],str)
                    or not item["status"] or item["status"]=="passed"
                    or not isinstance(observed,int) or isinstance(observed,bool) or observed<0
                    or not isinstance(clipped,int) or isinstance(clipped,bool) or not 0<=clipped<=observed):
                raise ValueError("测量扰动年度失败明细包含无效状态或计数。")
            keys.append((item["grid_id"],item["year"]))
        if len(keys)!=len(set(keys)):raise ValueError("测量扰动年度失败明细存在重复格点年。")
    if len({(row["annual_requested"],row["annual_failure_details"]) for row in rows})!=1:
        raise ValueError("同一次测量扰动四模型的年度失败分母不一致。")
    return rows


def summarize(rows, params):
    """输出原单位经验分布及失败分母；它不是正式测量误差校正区间。"""
    groups=defaultdict(list)
    alpha=params["multiple_testing"]["family_alpha"]
    for row in rows:groups[row["mode"],row["scale"],row["analysis_id"]].append(row)
    result=[]
    for (mode,scale,analysis),group in sorted(groups.items()):
        values=[r["estimate_original"] for r in group if r["estimate_original"] is not None
                and np.isfinite(r["estimate_original"])]
        failures=Counter(str(r.get("convergence_status") or "unknown") for r in group
                         if r["estimate_original"] is None or not np.isfinite(r["estimate_original"]))
        result.append(dict(mode=mode,scale=scale,analysis_id=analysis,n_requested=len(group),n_success=len(values),
            n_failed=len(group)-len(values),failure_types=json.dumps(dict(sorted(failures.items())),ensure_ascii=False),
            median=float(np.median(values)) if values else None,
            low=float(np.quantile(values,alpha/2)) if values else None,
            high=float(np.quantile(values,1-alpha/2)) if values else None,
            analysis_role="assumed_error_sensitivity_not_formal_interval"))
    return result


def run_sensitivity(events, exposures, risk, blocks, superblocks, params, identity, *,
                    stack_path, expected_areas, annual_reference, residuals, checkpoint_dir, report=None):
    """流式读取已登记完整原生栈，按情景写原子检查点并复用模型。"""
    import pyarrow.parquet as pq
    from src.M1.scr_audit_era5land import digest
    from src.M6.scr_perturb_lai import annual_realization,aggregate_perturbed
    from workflow.freeze_m0 import atomic_write,json_bytes
    cfg=params["lai"]["denoise_validation"]
    if cfg.get("zero_reference_check")!="candidate_annual_exposure_v2" or 0 not in cfg["perturb_scales"]:
        raise ValueError("测量扰动零幅度的候选参考校验未登记。")
    stack_hash=digest(Path(stack_path))
    def input_hashes():
        """逐行散列有序输入，避免为大表额外构造完整JSON副本。"""
        def rows_hash(rows):
            h=sha256()
            for row in rows:
                encoded=json_bytes(row)
                h.update(len(encoded).to_bytes(8,"big"));h.update(encoded)
            return h.hexdigest()
        return dict(events=rows_hash(events),exposures=rows_hash(exposures),risk=rows_hash(risk),
                    annual_reference=rows_hash(annual_reference),blocks=sha256(json_bytes(blocks)).hexdigest(),
                    superblocks=sha256(json_bytes(superblocks)).hexdigest(),
                    expected_areas=sha256(json_bytes(expected_areas)).hexdigest(),
                    residuals=sha256(np.asarray(residuals,dtype=float).tobytes()).hexdigest())
    inputs=input_hashes()
    fingerprint=sha256(json_bytes(dict(implementation="point_only_zero_first_v1",identity=identity,params=params,
        stack_sha256=stack_hash,inputs=inputs))).hexdigest()
    required={(r["grid_id"],year) for r in exposures if r.get("LAI_window_eligible")
              for year in json.loads(r["LAI_valid_years"])}
    reference={}
    for row in annual_reference:
        if row["vegetation_product"]!="mcd15a3h":continue
        key=(row["grid_id"],row["year"])
        if key in reference:raise ValueError("扰动年度参考表存在重复格点年。")
        reference[key]=row
    baseline_params=deepcopy(params)
    baseline_params["lai"]["denoise"]["method"]="none"
    rows=[]
    for mode in ("independent","block_year"):
        # 零幅度基线先完成并冻结；后续非零幅度复用其同一输入身份的核验。
        for scale in (0, *(value for value in cfg["perturb_scales"] if value != 0)):
            for rep in range(cfg["perturb_repetitions"]):
                path=Path(checkpoint_dir)/mode/str(scale)/f"{rep:05d}.json"
                if path.exists():
                    saved=json.loads(path.read_bytes())
                    if (saved.get("fingerprint")!=fingerprint or saved.get("mode")!=mode
                            or saved.get("scale")!=scale or saved.get("repetition")!=rep
                            or saved.get("rows_sha256")!=sha256(json_bytes(saved.get("rows"))).hexdigest()):
                        raise ValueError("测量扰动检查点身份变化，禁止覆盖。")
                    result=saved["rows"]
                    validate_realization_rows(result,mode,scale,rep,params,expected_annual=len(required))
                elif scale == 0 and rep > 0:
                    # 零扰动的输入和固定自举均相同，复用首个已核验计算并保留重复编号。
                    first=path.with_name("00000.json")
                    saved=json.loads(first.read_bytes())
                    if (saved.get("fingerprint")!=fingerprint or saved.get("mode")!=mode
                            or saved.get("scale")!=scale or saved.get("repetition")!=0
                            or saved.get("rows_sha256")!=sha256(json_bytes(saved.get("rows"))).hexdigest()):
                        raise ValueError("零扰动检查点身份变化，禁止覆盖。")
                    result=[{**row,"repetition":rep} for row in saved["rows"]]
                    validate_realization_rows(result,mode,scale,rep,params,expected_annual=len(required))
                    path.parent.mkdir(parents=True,exist_ok=True)
                    atomic_write(path,json_bytes(dict(fingerprint=fingerprint,mode=mode,scale=scale,repetition=rep,
                                                      rows_sha256=sha256(json_bytes(result)).hexdigest(),rows=result)))
                else:
                    annual=[];seen=set()
                    parquet=pq.ParquetFile(stack_path)
                    for batch in parquet.iter_batches(batch_size=1):
                        for raw in batch.to_pylist():
                            key=(raw["grid_id"],raw["year"])
                            if key not in required:continue
                            if key in seen:raise ValueError("完整原生栈存在重复格点年。")
                            seen.add(key)
                            ref=reference.get(key)
                            if (ref is None or bool(raw["annual_valid"])!=bool(ref["annual_valid"])
                                    or raw.get("phenology_mode") != ref.get("phenology_mode")):
                                raise ValueError("原生栈与冻结年表资格不一致。")
                            if raw["block_id"] != blocks.get(raw["grid_id"]):
                                raise ValueError("原生栈空间块与冻结格点清单不一致。")
                            record=dict(raw,stack=json.loads(raw["stack"]),pixel_ids=json.loads(raw["pixel_ids"]),
                                areas=json.loads(raw["areas"]),weights=json.loads(raw["weights"]),active=json.loads(raw["active"]))
                            if scale==0:
                                unmodified,status=aggregate_perturbed(np.asarray(record["stack"],dtype=float),
                                    record["areas"],record["weights"],record["active"],baseline_params)
                                expected=ref.get("baseline_annual_mean")
                                if (expected is None or status!="passed" or not np.isclose(unmodified,expected,
                                        rtol=cfg["baseline_rtol"],atol=cfg["baseline_atol"])):
                                    raise ValueError("完整原生栈重算的基线年值与冻结年表不一致。")
                            realization=annual_realization([record],expected_areas,residuals,mode=mode,scale=scale,
                                                          repetition=rep,params=params)[0]
                            if scale==0:
                                expected_status=ref.get("denoise_status")
                                if expected_status is None and params["lai"]["denoise"]["method"]=="none":
                                    expected_status="passed"
                                expected_value=ref.get("vegetation_annual_mean")
                                if expected_status=="passed":
                                    if (expected_value is None or realization["status"]!="passed"
                                            or not np.isfinite(expected_value)
                                            or not np.isclose(realization["vegetation_annual_mean"],expected_value,
                                                rtol=cfg["baseline_rtol"],atol=cfg["baseline_atol"])):
                                        raise ValueError("零扰动重算的候选年值与冻结年表不一致。")
                                elif (expected_status!="failed" or expected_value is not None
                                      or realization["status"]=="passed"):
                                    raise ValueError("零扰动重算的候选年度失败状态与冻结年表不一致。")
                            annual.append(realization)
                    if seen!=required:
                        raise ValueError(f"完整原生栈缺失 {len(required-seen)} 个所需格点年。")
                    if scale==0:
                        verify_zero_exposures(exposures,annual,params)
                    result=fit_realization(events,exposures,annual,risk,blocks,superblocks,params,identity,
                        mode=mode,scale=scale,repetition=rep,report=report)
                    validate_realization_rows(result,mode,scale,rep,params,expected_annual=len(required))
                    path.parent.mkdir(parents=True,exist_ok=True)
                    atomic_write(path,json_bytes(dict(fingerprint=fingerprint,mode=mode,scale=scale,repetition=rep,
                                                      rows_sha256=sha256(json_bytes(result)).hexdigest(),rows=result)))
                rows.extend(result)
                if report:report("LAI测量扰动",f"{mode} · {scale}",done=rep+1,total=cfg["perturb_repetitions"],unit="重复")
    if digest(Path(stack_path))!=stack_hash:
        raise ValueError("测量扰动计算期间完整原生栈发生变化，拒绝发布。")
    if input_hashes()!=inputs:
        raise ValueError("测量扰动计算期间事件、暴露或参考输入发生变化，拒绝发布。")
    return rows,summarize(rows,params)
