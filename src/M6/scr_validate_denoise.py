"""脚本名：scr_validate_denoise.py（M6 · 独立降噪比较）。
功能：固定分块、遮挡、年值及趋势评价；不读取结局，不自动选择显著方法。
作者：Codex。版本：2026-11-27。
输入：带原生槽位、候权重和活跃期的验证样本、统一参数。
输出：验证长表与门槛表；由统一入口冻结。运行：workflow.run_module M6。
"""
from collections import defaultdict
from hashlib import sha256
import json
import numpy as np
from src.M6.scr_denoise_lai import smooth_series
from src.M6.scr_prepare_vegetation import native_year
from src.M5.scr_derive_outcomes import sen_slope


def stable_seed(seed, *keys):
    """由登记种子和稳定标签派生子流，独立于遍历顺序。"""
    return int.from_bytes(sha256(json.dumps([seed,*keys],sort_keys=True).encode()).digest()[:8],"big")


def split_block(block, params):
    """同一空间块及所有年份保持同组；比例为哈希分配的目标概率。"""
    p=params["lai"]["denoise_validation"]["split_fractions"]
    value=stable_seed(params["random"]["seed"],"split",block)/2**64
    return "development" if value<p[0] else "validation" if value<sum(p[:2]) else "holdout"


def candidates(params):
    """从冻结候选集合枚举，关闭方法始终为基准。"""
    cfg=params["lai"]["denoise"]
    yield "none",{**cfg,"method":"none"}
    for value in cfg["whittaker_candidates"]:
        yield f"whittaker_{value}",{**cfg,"method":"whittaker","whittaker_lambda":value}
    for value in cfg["sg_candidates"]:
        yield f"local_sg_{value}",{**cfg,"method":"local_sg","sg_window":value}


def production_year_eligibility(annual, params, *, phenology_mode):
    """按M6暴露连接的原始格点年覆盖口径登记资格，不依赖候选是否成功。"""
    cfg=params["lai"];result={}
    for row in annual:
        if (row.get("vegetation_product")!="mcd15a3h" or row.get("phenology_mode")!=phenology_mode
                or row.get("mask_version")!=cfg["mask_version"] or row.get("qc_version")!=cfg["qc_version"]):continue
        key=(row["grid_id"],row["year"])
        if key in result:raise ValueError("原始LAI格点年资格重复。")
        covers=[(row.get("temporal_coverage"),cfg["annual_time_cover_min"]),
                (row.get("spatial_coverage"),cfg["annual_space_cover_min"])]
        result[key]=bool(row.get("annual_valid") and all(isinstance(value,(int,float,np.integer,np.floating))
            and not isinstance(value,(bool,np.bool_)) and np.isfinite(value) and minimum<=value<=1
            for value,minimum in covers))
    return result


def annual_value(values, weights, active, scale):
    """沿用生产候合成求单像元活跃季均值。"""
    totals,_,counts,_=native_year(np.asarray(values)[:,None],weights,active)
    return float(totals[0]/counts[0]*scale) if counts[0] else None


def mask_exact_gaps(valid, gap, fraction, rng):
    """在原有效观测中放置固定长度、不相接的缺口；无法达到目标则返回空值。"""
    valid=np.asarray(valid,dtype=bool)
    if valid.ndim!=1 or not isinstance(gap,int) or isinstance(gap,bool) or gap<1 or not 0<fraction<1:
        raise ValueError("连续遮挡长度或比例无效。")
    n=len(valid); target=int(np.ceil(int(valid.sum())*fraction))
    blocks=(target+gap-1)//gap
    starts=[i for i in range(n-gap+1) if valid[i:i+gap].all()
            and (i==0 or valid[i-1]) and (i+gap==n or valid[i+gap])]
    can=set(starts); capacity=[0]*(n+gap+2)
    for i in range(n-1,-1,-1):
        capacity[i]=max(capacity[i+1],1+capacity[i+gap+1] if i in can else 0)
    if not blocks or capacity[0]<blocks:
        return None,target
    hidden=np.zeros(n,dtype=bool);i=0;remaining=blocks
    while remaining:
        take=i in can and capacity[i+gap+1]>=remaining-1
        skip=capacity[i+1]>=remaining
        if take and (not skip or rng.integers(2)==0):
            hidden[i:i+gap]=True;i+=gap+1;remaining-=1
        else:
            i+=1
    return hidden,target


def evaluate_series(series, params, *, allowed_candidates=None, report=None):
    """对原生验证样本运行全部候选；失败保留，选择期和留出期分开。"""
    cfg=params["lai"]["denoise_validation"]
    if cfg.get("masking_rule")!="disjoint_exact_gap_v1":
        raise ValueError("连续遮挡规则未登记或版本不支持。")
    if cfg.get("reference_coverage_audit")!="retain_ineligible_v1":
        raise ValueError("验证参考覆盖审计规则未登记。")
    if cfg.get("masked_coverage_rule")!="original_observations_only_v1":
        raise ValueError("遮挡后覆盖资格规则未登记。")
    result=[]
    for index, row in enumerate(series):
        if report and index % 16 == 0:
            report("验证降噪候选", f"{row['year']} 年 · {row['sample_id']}", done=index, total=len(series), unit="像元年")
        values=np.asarray(json.loads(row["raw_values"]),dtype=float)
        weights,active=json.loads(row["pentad_weights"]),json.loads(row["active_pentads"])
        valid=np.isfinite(values)&(values<=100)&(values>=0)
        _,observed_days,_,_=native_year(values[:,None],weights,active)
        expected_days=sum(sum(days for _,days in weights[pentad]) for pentad in active)
        coverage=float(observed_days[0]/expected_days) if expected_days else None
        truth=annual_value(values,weights,active,params["lai"]["scale_factor"]) if expected_days else None
        if coverage is None or coverage < params["lai"]["annual_time_cover_min"] or truth is None:
            for gap in cfg["gap_lengths"]:
                for fraction in cfg["masking_fractions"]:
                    for name,_ in candidates(params):
                        if allowed_candidates is not None and name not in allowed_candidates:continue
                        result.append(dict(sample_id=row["sample_id"],grid_id=row["grid_id"],block_id=row["block_id"],
                            land_cover=row.get("land_cover"),year=row["year"],split=split_block(row["block_id"],params),
                            phase="selection" if cfg["selection_years"][0]<=row["year"]<=cfg["selection_years"][1] else "evaluation",
                            candidate=name,gap_slots=gap,mask_fraction=fraction,reference_annual=truth,
                            reference_temporal_coverage=coverage,masked_temporal_coverage=None,estimated_annual=None,annual_error=None,
                            status="reference_coverage_failed",reference_type="strict_qa_observation_reference",
                            n_failed_slots=None,n_failed_short=None,n_failed_rank=None,n_failed_numerical=None,
                            n_hidden_requested=None,n_hidden=0,n_hidden_predicted=0,hidden_mae=None,
                            hidden_squared_error_sum=None,hidden_signed_error_sum=None,hidden_residual_values="[]"))
            continue
        for gap in cfg["gap_lengths"]:
            for fraction in cfg["masking_fractions"]:
                rng=np.random.default_rng(stable_seed(params["random"]["seed"],row["sample_id"],row["year"],gap,fraction))
                hidden,target=mask_exact_gaps(valid,gap,fraction,rng)
                mask_failed=hidden is None
                if mask_failed:hidden=np.zeros(len(values),dtype=bool)
                masked=np.where(hidden,np.nan,values)
                _,masked_days,_,_=native_year(masked[:,None],weights,active)
                masked_coverage=float(masked_days[0]/expected_days) if not mask_failed else None
                coverage_failed=not mask_failed and masked_coverage<params["lai"]["annual_time_cover_min"]
                for name,method in candidates(params):
                    if allowed_candidates is not None and name not in allowed_candidates:
                        continue
                    estimate=None;scored=np.zeros(len(values),dtype=bool);residual=np.array([],dtype=float);audit=None
                    if not mask_failed and not coverage_failed:
                        predictions,audit=smooth_series(masked,method,predict_missing=True)
                        # 同次拟合同时用于预测遮挡值；年值仍仅使用未遮挡的原始有效观测。
                        fitted=np.where(valid & ~hidden,predictions,np.nan)
                        estimate=annual_value(fitted,weights,active,params["lai"]["scale_factor"])
                        if audit["n_failed"]:estimate=None
                        scored=hidden & np.isfinite(predictions)
                        residual=(predictions[scored]-values[scored])*params["lai"]["scale_factor"]
                    result.append(dict(sample_id=row["sample_id"],grid_id=row["grid_id"],block_id=row["block_id"],
                        land_cover=row.get("land_cover"),year=row["year"],split=split_block(row["block_id"],params),
                        phase="selection" if cfg["selection_years"][0]<=row["year"]<=cfg["selection_years"][1] else "evaluation",
                        candidate=name,gap_slots=gap,mask_fraction=fraction,reference_annual=truth,
                        reference_temporal_coverage=coverage,masked_temporal_coverage=masked_coverage,
                        estimated_annual=estimate,annual_error=estimate-truth if estimate is not None else None,
                        status="mask_unavailable" if mask_failed else "masked_coverage_failed" if coverage_failed else "passed" if estimate is not None else "failed",reference_type="strict_qa_observation_reference",
                        n_failed_slots=audit["n_failed"] if audit is not None else None,
                        n_failed_short=audit["n_failed_short"] if audit is not None else None,
                        n_failed_rank=audit["n_failed_rank"] if audit is not None else None,
                        n_failed_numerical=audit["n_failed_numerical"] if audit is not None else None,
                        n_hidden_requested=target,n_hidden=int(hidden.sum()), n_hidden_predicted=int(scored.sum()),
                        hidden_mae=float(np.mean(np.abs(residual))) if len(residual) else None,
                        hidden_squared_error_sum=float(residual @ residual) if len(residual) else None,
                        hidden_signed_error_sum=float(residual.sum()) if len(residual) else None,
                        hidden_residual_values=json.dumps(residual.tolist())))
    if report:
        report("验证降噪候选", "已完成本组遮挡，汇总配对误差", done=len(series), total=len(series), unit="像元年")
    return result


def trend_errors(rows, width):
    """连续完整年度窗口比较Sen斜率；不能把跨缺年的序列当作完整窗。"""
    groups=defaultdict(dict)
    for r in rows:
        groups[(r["sample_id"],r["gap_slots"],r["mask_fraction"])][r["year"]]=r
    errors=[]
    for group in groups.values():
        for end in sorted(group):
            years=list(range(end-width+1,end+1))
            if not all(y in group for y in years):continue
            window=[group[y] for y in years]
            if any(r["estimated_annual"] is None for r in window):continue
            truth=sen_slope([(r["year"],r["reference_annual"]) for r in window])
            estimate=sen_slope([(r["year"],r["estimated_annual"]) for r in window])
            errors.append((window[-1]["block_id"],estimate-truth))
    return errors


def paired_window_trend_errors(reference_rows, candidate_rows, *, width, required_years, year_bounds, original_eligibility,
                               include_audit=False):
    """按原参考资格共同计算真实年份间隔的Sen趋势；候选失败不能冒充原始缺年。"""
    first,last=year_bounds
    if not (isinstance(width,int) and isinstance(required_years,int) and 2<=required_years<=width
            and isinstance(first,int) and isinstance(last,int) and first<=last):
        raise ValueError("趋势验证窗口或有效年要求无效。")
    def index(rows):
        groups=defaultdict(dict)
        for row in rows:
            key=(row["sample_id"],row["gap_slots"],row["mask_fraction"])
            year=row["year"]
            if year in groups[key]:raise ValueError("趋势验证存在重复像元年。")
            groups[key][year]=row
        return groups
    reference=index(reference_rows);candidate=index(candidate_rows);output=[];requested=0
    for key,group in sorted(reference.items()):
        alternative=candidate.get(key,{})
        grids={row.get("grid_id") for row in group.values()}
        if len(grids)!=1 or None in grids:raise ValueError("趋势验证像元对应多个或缺少格点。")
        grid=next(iter(grids))
        for end in range(first+width-1,last+1):
            window=list(range(end-width+1,end+1))
            if any((grid,year) not in original_eligibility for year in window):continue
            years=[year for year in window if original_eligibility[grid,year] is True]
            if len(years)<required_years:continue
            # 严格QA参考缺失不等于生产原始年无效；其对应窗口不可评价。
            if any(year not in group or group[year].get("status")=="reference_coverage_failed"
                   or group[year].get("reference_annual") is None for year in years):continue
            requested+=1
            pairs=[]
            for year in years:
                base=group[year];other=alternative.get(year)
                if other is None or base.get("estimated_annual") is None or other.get("estimated_annual") is None:
                    break
                if (base["block_id"]!=other["block_id"] or base.get("grid_id")!=other.get("grid_id")
                        or base.get("reference_annual")!=other.get("reference_annual")):
                    raise ValueError("趋势验证的配对参考、格点或空间块不一致。")
                if not all(np.isfinite(value) for value in (base["reference_annual"],base["estimated_annual"],other["estimated_annual"])):
                    raise ValueError("趋势验证的参考或估计不是有限数。")
                pairs.append((year,base,other))
            if len(pairs)!=len(years):continue
            blocks={base["block_id"] for _,base,_ in pairs}
            if len(blocks)!=1:raise ValueError("同一像元趋势窗跨越不同空间块。")
            truth=sen_slope([(year,base["reference_annual"]) for year,base,_ in pairs])
            base_trend=sen_slope([(year,base["estimated_annual"]) for year,base,_ in pairs])
            candidate_trend=sen_slope([(year,other["estimated_annual"]) for year,_,other in pairs])
            covers={base.get("land_cover") for _,base,_ in pairs}
            output.append(dict(sample_id=key[0],gap_slots=key[1],mask_fraction=key[2],
                block_id=blocks.pop(),window_end_year=end,valid_years=years,required_years=required_years,
                land_cover=next(iter(covers)) if len(covers)==1 else None,
                baseline_error=base_trend-truth,candidate_error=candidate_trend-truth))
    return (output,requested) if include_audit else output


def validation_gate(rows, params, *, split="validation", phase="selection", required_years=None, allowed_candidates=None,
                    original_eligibility=None):
    """评估同案例误差及分层退化；未具备五年或突变证据时不放行。"""
    cfg=params["lai"]["denoise_validation"]
    if cfg.get("trend_eligibility_rule")!="production_original_years_v2":
        raise ValueError("趋势有效年验证规则未登记。")
    width=params["lai"]["window_years"]
    required_years=width if required_years is None else required_years
    if required_years not in {params["lai"]["main_requires_full"],params["sensitivity"]["lai"]["relaxed_valid_years"]}:
        raise ValueError("趋势验证有效年方案未登记。")
    year_bounds=cfg["selection_years"] if phase=="selection" else cfg["evaluation_years"]
    all_sample=[r for r in rows if r["split"]==split and r["phase"]==phase]
    key=lambda r:(r["sample_id"],r["year"],r["gap_slots"],r["mask_fraction"])
    by_method=defaultdict(dict)
    for row in all_sample:
        case=key(row);method=row["candidate"]
        if case in by_method[method]:
            raise ValueError("降噪验证存在重复候选案例。")
        by_method[method][case]=row
    reference_cases=by_method.get("none",{})
    for name,items in by_method.items():
        if name=="none":continue
        if items.keys()!=reference_cases.keys():
            raise ValueError("降噪验证候选与基线案例集合不一致，不能缩减失败分母。")
        for case,row in items.items():
            reference=reference_cases[case]
            if any(row.get(field)!=reference.get(field) for field in ("grid_id","block_id","land_cover","reference_annual")):
                raise ValueError("降噪验证候选与基线的参考身份不一致。")
            if (row.get("status")=="reference_coverage_failed") != (reference.get("status")=="reference_coverage_failed"):
                raise ValueError("降噪验证候选与基线的参考资格不一致。")
    if original_eligibility is None:
        # 未提供生产资格时不得把缺年当作原始无效；仅供已有合成调用，缺失映射使趋势窗不可计算。
        original_eligibility={(r["grid_id"],r["year"]):True for r in all_sample}
    sample=[r for r in all_sample if r.get("status")!="reference_coverage_failed"
            and original_eligibility.get((r["grid_id"],r["year"])) is True]
    baseline={key(r):r for r in sample if r["candidate"]=="none"}
    output=[]
    rmse=lambda x:float(np.sqrt(np.mean(np.square(x)))) if len(x) else None
    for name,_ in candidates(params):
        if name=="none" or (allowed_candidates is not None and name not in allowed_candidates):continue
        selected=[r for r in sample if r["candidate"]==name]
        ineligible=sum(r["candidate"]==name and r.get("status")=="reference_coverage_failed" for r in all_sample)
        original_invalid=sum(r["candidate"]==name and original_eligibility.get((r["grid_id"],r["year"])) is False for r in all_sample)
        original_unknown=sum(r["candidate"]==name and (r["grid_id"],r["year"]) not in original_eligibility for r in all_sample)
        paired=[r for r in selected if r["annual_error"] is not None and key(r) in baseline and baseline[key(r)]["annual_error"] is not None]
        reference=[baseline[key(r)] for r in paired]
        a,b=rmse([r["annual_error"] for r in paired]),rmse([r["annual_error"] for r in reference])
        paired_trends,trend_requested=paired_window_trend_errors(
            [r for r in all_sample if r["candidate"]=="none"],selected,width=width,
            required_years=required_years,year_bounds=year_bounds,original_eligibility=original_eligibility,include_audit=True)
        ta=[(r["block_id"],r["candidate_error"]) for r in paired_trends]
        tb=[(r["block_id"],r["baseline_error"]) for r in paired_trends]
        trend,base_trend=rmse([v for _,v in ta]),rmse([v for _,v in tb])
        fraction=len(paired)/len(selected) if selected else 0.
        trend_fraction=len(paired_trends)/trend_requested if trend_requested else 0.
        strata=[]
        strata_diagnostics=[]
        # 地类资格由请求样本确定，防止全失败的地类被排除在检查外。
        for land in sorted({r.get("land_cover") for r in selected if r.get("land_cover") is not None}):
            requested=[r for r in selected if r.get("land_cover")==land]
            requested_blocks=len({r["block_id"] for r in requested})
            subset=[r for r in paired if r.get("land_cover")==land]
            paired_blocks=len({r["block_id"] for r in subset})
            original=[baseline[key(r)] for r in subset]
            sr,br=rmse([r["annual_error"] for r in subset]),rmse([r["annual_error"] for r in original])
            stratum_paired=[row for row in paired_trends if row["land_cover"]==land]
            stratum_trends=[(r["block_id"],r["candidate_error"]) for r in stratum_paired]
            baseline_trends=[(r["block_id"],r["baseline_error"]) for r in stratum_paired]
            trend_blocks=len({block for block,_ in stratum_trends})
            st,bt=rmse([v for _,v in stratum_trends]),rmse([v for _,v in baseline_trends])
            required=requested_blocks>=cfg["min_stratum_blocks"]
            reasons=[]
            if paired_blocks<cfg["min_stratum_blocks"]: reasons.append("insufficient_paired_blocks")
            if trend_blocks<cfg["min_stratum_blocks"]: reasons.append("insufficient_trend_blocks")
            if sr is None or br is None: reasons.append("annual_rmse_unavailable")
            elif sr>br*(1+cfg["stratum_degradation_max"]): reasons.append("annual_rmse_degraded")
            if st is None or bt is None: reasons.append("trend_rmse_unavailable")
            elif st>bt*(1+cfg["stratum_degradation_max"]): reasons.append("trend_rmse_degraded")
            passed=not reasons
            if required:
                strata.append(passed)
            strata_diagnostics.append(dict(land_cover=land, n_requested=len(requested),n_paired=len(subset),
                n_requested_blocks=requested_blocks,n_paired_blocks=paired_blocks,n_trend_blocks=trend_blocks,
                annual_rmse=sr,baseline_annual_rmse=br,trend_rmse=st,baseline_trend_rmse=bt,
                status=("passed" if passed else "not_passed") if required else "below_block_threshold",
                failure_reasons=reasons if required else []))
        block_ids=sorted({r["block_id"] for r in paired})
        improvements=[]
        rng=np.random.default_rng(stable_seed(params["random"]["seed"],name,split,phase))
        if len(block_ids)>=cfg["min_stratum_blocks"]:
            sums=defaultdict(lambda: [0.,0.,0])
            for row in paired:
                accum=sums[row["block_id"]]
                accum[0]+=row["annual_error"]**2
                accum[1]+=baseline[key(row)]["annual_error"]**2
                accum[2]+=1
            for _ in range(cfg["bootstrap_n"]):
                aa,bb,nn=np.sum([sums[block_ids[i]] for i in rng.integers(len(block_ids),size=len(block_ids))],axis=0)
                improvements.append(float(np.sqrt(bb/nn)-np.sqrt(aa/nn)))
        lower=float(np.quantile(improvements,cfg["alpha"]/2)) if improvements else None
        trend_improvements=[]
        if len(ta)==len(tb) and all(a[0]==b[0] for a,b in zip(ta,tb)):
            trend_blocks=sorted({block for block,_ in ta})
            if len(trend_blocks)>=cfg["min_stratum_blocks"]:
                sums=defaultdict(lambda: [0.,0.,0])
                for (block,candidate_error),(_,baseline_error) in zip(ta,tb):
                    accum=sums[block]
                    accum[0]+=candidate_error*candidate_error
                    accum[1]+=baseline_error*baseline_error
                    accum[2]+=1
                for _ in range(cfg["bootstrap_n"]):
                    aa,bb,nn=np.sum([sums[trend_blocks[i]] for i in rng.integers(len(trend_blocks),size=len(trend_blocks))],axis=0)
                    trend_improvements.append(float(np.sqrt(bb/nn)-np.sqrt(aa/nn)))
        trend_lower=float(np.quantile(trend_improvements,cfg["alpha"]/2)) if trend_improvements else None
        preliminary=(a is not None and b is not None and trend is not None and base_trend is not None
            and a<=b and trend<=base_trend and ((b>0 and a<=b*(1-cfg["improvement_min"]))
                or (base_trend>0 and trend<=base_trend*(1-cfg["improvement_min"])))
            and fraction>=cfg["computable_min"] and trend_fraction>=cfg["computable_min"]
            and original_unknown==0 and bool(strata) and all(strata)
            and ((lower is not None and lower>0) or (trend_lower is not None and trend_lower>0)))
        reasons=[]
        if a is None or b is None or not np.isfinite(a) or not np.isfinite(b):reasons.append("annual_rmse_unavailable")
        elif a>b:reasons.append("annual_rmse_worse")
        if trend is None or base_trend is None or not np.isfinite(trend) or not np.isfinite(base_trend):reasons.append("trend_rmse_unavailable")
        elif trend>base_trend:reasons.append("trend_rmse_worse")
        if (all(value is not None and np.isfinite(value) for value in (a,b,trend,base_trend))
                and not ((b>0 and a<=b*(1-cfg["improvement_min"]))
                         or (base_trend>0 and trend<=base_trend*(1-cfg["improvement_min"])) )):
            reasons.append("relative_improvement_below_min")
        if fraction<cfg["computable_min"]:reasons.append("annual_computable_below_min")
        if trend_fraction<cfg["computable_min"]:reasons.append("trend_computable_below_min")
        if original_unknown:reasons.append("original_eligibility_unknown")
        if not strata:reasons.append("no_supported_stratum")
        elif not all(strata):reasons.append("stratum_failed")
        if not ((lower is not None and lower>0) or (trend_lower is not None and trend_lower>0)):
            reasons.append("bootstrap_improvement_not_supported")
        output.append(dict(candidate=name,split=split,phase=phase,valid_years_required=required_years,n_requested=len(selected),n_reference_ineligible=ineligible,n_original_ineligible=original_invalid,n_original_unknown=original_unknown,n_paired=len(paired),
            computable_fraction=fraction,n_trend_requested=trend_requested,n_trend_paired=len(paired_trends),
            trend_computable_fraction=trend_fraction,annual_rmse=a,baseline_annual_rmse=b,trend_rmse=trend,
            baseline_trend_rmse=base_trend,annual_improvement_ci_low=lower,preliminary_pass=bool(preliminary),
            trend_improvement_ci_low=trend_lower,strata_diagnostics=json.dumps(strata_diagnostics,ensure_ascii=False,sort_keys=True),
            preliminary_failure_reasons=json.dumps(reasons,ensure_ascii=False),
            release_status="awaiting_synthetic_abrupt_validation" if preliminary else "not_released"))
    return output


def abrupt_validation(params):
    """以冻结种子生成有噪声阶跃，同时检查平均及尾部跳变误差。"""
    cfg = params["lai"]["denoise_validation"]
    length = cfg["synthetic_length"]
    low, high = cfg["synthetic_low"], cfg["synthetic_high"]
    window = cfg["synthetic_jump_window_slots"]
    quantile=cfg["synthetic_jump_tail_quantile"]
    if (length < 10 or length % 2 or high <= low or not 1 <= window <= length//2
            or not 0 < quantile < 1 or cfg["synthetic_repetitions"] <= 0):
        raise ValueError("合成突变参数异常。")
    result = {}
    for name, method in candidates(params):
        errors, failures = [], 0
        for rep in range(cfg["synthetic_repetitions"]):
            rng = np.random.default_rng(stable_seed(params["random"]["seed"], "abrupt", rep))
            clean = np.r_[np.full(length//2,low),np.full(length//2,high)]
            noisy = clean + rng.normal(0,cfg["synthetic_noise_sd"],length)
            fitted, audit = smooth_series(noisy,method)
            left=float(np.mean(fitted[length//2-window:length//2]))
            right=float(np.mean(fitted[length//2:length//2+window]))
            if audit["n_failed"] or not np.isfinite(left) or not np.isfinite(right):
                failures += 1
            else:
                errors.append(abs((right-left)-(high-low)))
        error = float(np.mean(errors)) if errors else None
        tail = float(np.quantile(errors,quantile)) if errors else None
        result[name] = dict(synthetic_jump_mae=error, synthetic_jump_error_tail=tail, synthetic_failures=failures,
            synthetic_pass=(error is not None and failures == 0 and
                            error <= (high-low)*cfg["synthetic_max_jump_error_fraction"] and
                            tail <= (high-low)*cfg["synthetic_max_jump_error_fraction"]))
    return result


def audit_source_years(series, original_eligibility, year_bounds, manifest=None):
    """核对已抽取像元在生产有效格点年的源序列；不读取LAI数值。"""
    first,last=year_bounds
    samples={}
    if manifest is not None:
        for row in manifest:
            sample=row["sample_id"]
            if sample in samples:raise ValueError("验证源清单存在重复像元。")
            samples[sample]=((row["grid_id"],row["block_id"],row.get("land_cover")),set())
    for row in series:
        sample=row["sample_id"];grid=row["grid_id"];block=row["block_id"];year=row["year"]
        if not first<=year<=last:
            raise ValueError("验证源样本年份超出当前阶段。")
        identity=(grid,block,row.get("land_cover"))
        if sample not in samples:
            if manifest is not None:raise ValueError("验证源像元不在独立清单中。")
            samples[sample]=(identity,set())
        previous,years=samples[sample]
        if identity!=previous:raise ValueError("验证源像元身份跨年不一致。")
        if year in years:raise ValueError("验证源像元年重复。")
        years.add(year)
    for sample,((grid,_,_),years) in samples.items():
        for year in range(first,last+1):
            if (grid,year) not in original_eligibility:
                raise ValueError(f"验证源像元的生产年资格未知：{sample} {year}")
            if original_eligibility[grid,year] is True and year not in years:
                raise ValueError(f"生产有效格点年缺少验证源像元：{sample} {year}")


def run_blind_validation(series, params, *, study_area, original_eligibility, sample_manifest, method_lock_evidence=None, report=None):
    """开发组锁定唯一候选；验证失败不重选，验证通过后才读取留出期。"""
    cfg = params["lai"]["denoise_validation"]
    if study_area not in {"rectangle","loess_plateau"}:
        raise ValueError("降噪验证研究区未登记。")
    if cfg.get("selection_protocol") != "development_lock_validation_holdout_v2":
        raise ValueError("降噪候选选择流程未登记或版本不支持。")
    if not isinstance(original_eligibility,dict):raise ValueError("降噪验证必须提供生产格点年原始资格。")
    import re
    if not isinstance(sample_manifest,list):raise ValueError("降噪验证必须提供独立源像元清单。")
    seen=set()
    for row in sample_manifest:
        sample=row.get("sample_id");grid=row.get("grid_id");block=row.get("block_id")
        tile=row.get("tile");pixel=row.get("pixel_id");area=row.get("area_m2")
        if (not isinstance(grid,str) or not grid or not isinstance(block,str) or not block
                or not isinstance(tile,str) or not re.fullmatch(r"h\d{2}v\d{2}",tile)
                or not isinstance(pixel,int) or isinstance(pixel,bool) or not 0<=pixel<2400**2
                or not isinstance(area,(int,float)) or isinstance(area,bool) or not np.isfinite(area) or area<=0
                or sample!=f"{grid}:{tile}:{pixel}" or sample in seen):
            raise ValueError("降噪验证源像元清单的身份或面积无效。")
        seen.add(sample)
    def stage_manifest(split):
        return [row for row in sample_manifest if split_block(row["block_id"],params)==split]
    first, last = cfg["selection_years"]
    select = [row for row in series if first <= row["year"] <= last
              and split_block(row["block_id"], params) == "development"]
    if study_area=="rectangle" and method_lock_evidence is not None:
        from src.M6.scr_method_lock import method_name
        name=method_name(params)
        if method_lock_evidence.get("candidate")!=name:
            raise ValueError("矩形对照候选与已核验主评价方法不一致。")
        required=method_lock_evidence["valid_years_required"]
        rows=[];gate=[]
        for split,phase,bounds in (("development","selection",cfg["selection_years"]),
                                   ("validation","selection",cfg["selection_years"]),
                                   ("holdout","evaluation",cfg["evaluation_years"])):
            subset=[row for row in series if bounds[0]<=row["year"]<=bounds[1]
                    and split_block(row["block_id"],params)==split]
            audit_source_years(subset,original_eligibility,bounds,stage_manifest(split))
            evaluated=evaluate_series(subset,params,allowed_candidates={"none",name},report=report)
            rows.extend(evaluated)
            checks=validation_gate(evaluated,params,split=split,phase=phase,required_years=required,
                                   allowed_candidates={name},original_eligibility=original_eligibility)
            for check in checks:check["release_status"]="rectangle_sensitivity_only"
            gate.extend(checks)
        return rows,gate
    audit_source_years(select,original_eligibility,cfg["selection_years"],stage_manifest("development"))
    rows = evaluate_series(select,params,report=report)
    gate = validation_gate(rows,params,split="development",phase="selection",original_eligibility=original_eligibility)
    if study_area != "loess_plateau":
        # 矩形仅用于兼容及敏感性对照，不能根据其数据独立选择或放行候选。
        for row in gate:row["release_status"]="primary_area_lock_required"
        return rows,gate
    synthetic = abrupt_validation(params)
    for row in gate:
        row.update(synthetic[row["candidate"]])
    eligible = [row for row in gate if row["preliminary_pass"] and row["synthetic_pass"]]
    if not eligible:
        return rows, gate
    # 在开发空间块和2003—2007年固定唯一方法，不使用模型结局。
    winner = min(eligible,key=lambda row:(row["trend_rmse"],row["annual_rmse"],row["candidate"]))
    name = winner["candidate"]
    winner["release_status"] = "selected_awaiting_validation"
    relaxed=params["sensitivity"]["lai"]["relaxed_valid_years"]
    full=params["lai"]["main_requires_full"]
    relaxed_development=[]
    if relaxed!=full:
        relaxed_development=[r for r in validation_gate(rows,params,split="development",phase="selection",
                                                        required_years=relaxed,allowed_candidates={name},original_eligibility=original_eligibility) if r["candidate"]==name]
        for check in relaxed_development:
            check.update(synthetic[name])
            check["release_status"]=("selected_awaiting_validation" if check["preliminary_pass"] and check["synthetic_pass"]
                                     else "development_failed")
        gate.extend(relaxed_development)
    validation = [row for row in series if first <= row["year"] <= last
                  and split_block(row["block_id"],params) == "validation"]
    audit_source_years(validation,original_eligibility,cfg["selection_years"],stage_manifest("validation"))
    validation_rows = evaluate_series(validation,params,allowed_candidates={"none",name},report=report)
    rows.extend(validation_rows)
    checks = [r for r in validation_gate(validation_rows,params,split="validation",phase="selection",original_eligibility=original_eligibility)
              if r["candidate"] == name]
    for check in checks:
        check.update(synthetic[name])
        check["release_status"] = ("validated_awaiting_holdout" if check["preliminary_pass"]
                                   and check["synthetic_pass"] else "validation_failed")
    gate.extend(checks)
    if len(checks) != 1 or checks[0]["release_status"] != "validated_awaiting_holdout":
        return rows, gate
    relaxed_validation=[]
    if len(relaxed_development)==1 and relaxed_development[0]["release_status"]=="selected_awaiting_validation":
        relaxed_validation=[r for r in validation_gate(validation_rows,params,split="validation",phase="selection",
                                                        required_years=relaxed,original_eligibility=original_eligibility) if r["candidate"]==name]
        for check in relaxed_validation:
            check.update(synthetic[name])
            check["release_status"]=("validated_awaiting_holdout" if check["preliminary_pass"] and check["synthetic_pass"]
                                     else "validation_failed")
        gate.extend(relaxed_validation)
    # 用户配置的候选须等于锁定结果；不得为适配结果静默切换生产方法。
    start, stop = cfg["evaluation_years"]
    holdout = [row for row in series if start <= row["year"] <= stop
               and split_block(row["block_id"],params) == "holdout"]
    audit_source_years(holdout,original_eligibility,cfg["evaluation_years"],stage_manifest("holdout"))
    holdout_rows = evaluate_series(holdout,params,allowed_candidates={"none",name},report=report)
    rows.extend(holdout_rows)
    checks = [r for r in validation_gate(holdout_rows,params,split="holdout",phase="evaluation",original_eligibility=original_eligibility)
              if r["candidate"] == name]
    for check in checks:
        check.update(synthetic[name])
        check["release_status"] = "passed" if check["preliminary_pass"] and check["synthetic_pass"] else "holdout_failed"
    gate.extend(checks)
    if len(relaxed_validation)==1 and relaxed_validation[0]["release_status"]=="validated_awaiting_holdout":
        relaxed_holdout=[r for r in validation_gate(holdout_rows,params,split="holdout",phase="evaluation",
                                                     required_years=relaxed,original_eligibility=original_eligibility) if r["candidate"]==name]
        for check in relaxed_holdout:
            check.update(synthetic[name])
            check["release_status"]="passed" if check["preliminary_pass"] and check["synthetic_pass"] else "holdout_failed"
        gate.extend(relaxed_holdout)
    return rows, gate
