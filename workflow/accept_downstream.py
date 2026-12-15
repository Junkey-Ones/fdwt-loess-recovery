"""按本次产物验收 M7–M9。结构错误中止发布，推断受限保留原始证据。"""
from collections import defaultdict
from math import isfinite, isclose


def interval(row, label, value="estimate"):
    low, high = row.get("ci_low"), row.get("ci_high")
    point = row.get(value)
    if point is not None and not isfinite(point):
        raise ValueError(f"{label} 估计值非有限")
    if low is None and high is None:
        return False
    if (point is None or low is None or high is None or not isfinite(low)
            or not isfinite(high) or low > high):
        raise ValueError(f"{label} 区间不完整或非法")
    return True


def check_curve(records, label, cause="release", full=False):
    """独立按当候风险人数、退出数和两类终点重建累计发生率。"""
    remaining = records[0]["n_event" if full else "n_used"]
    initial = remaining
    survival, probability = 1., 0.
    for j, r in enumerate(records):
        risk = r["n_at_risk"]
        d = r["n_released" if full else "n_release"]
        c = r["n_next_event" if full else "n_competing"]
        competing = not full or r["definition"] == "before_next"
        if full:
            exits = [r[k] for k in ("n_missing","n_series_end","n_window_end")]
            if (risk != remaining or min(exits)<0 or (not j and (d or (competing and c)))
                    or (j < len(records)-1 and exits[-1]) or
                    (r["definition"] not in ("before_next","net_censor_next") and c)):
                raise ValueError(f"{label} 退出计数与风险集不符")
            remaining -= sum(exits)+d+c
        elif risk > remaining or r["n_used"] != initial:
            raise ValueError(f"{label} 风险集增加或分母漂移")
        else:
            remaining = risk-d-c
        if min(risk,d,c,remaining)<0:
            raise ValueError(f"{label} 退出超过风险集")
        if not full or j:
            if risk:
                if probability is not None:
                    probability += survival*(c if cause=="competing" else d)/risk
                    survival *= (risk-d-(c if competing else 0))/risk
            elif survival > 0:
                probability = None
        actual = r["probability" if full else "estimate"]
        if ((actual is None) != (probability is None) or
                (actual is not None and not isclose(actual, probability, abs_tol=1e-10))):
            raise ValueError(f"{label} 累计概率与逐候风险人数不符")
    if full and remaining:
        raise ValueError(f"{label} 随访结束仍有去向不明事件")


def vertical(rows, horizon, issues, warnings, label, storage_only=False):
    storage = "early_extreme_storage_difference"
    expected = {(storage, horizon)}
    if not storage_only:
        expected.add(("restricted_mean_time_to_release", horizon))
        expected.update((key, 0) for key in ("dry_at_root_recovery", "dry_at_recovery_initially_dry",
                                             "dry_at_recovery_initially_wet"))
        expected.update((key, step) for key in ("deep_release_probability", "confirmed_deep_release_probability",
                                               "deep_release_before_next_drought", "next_drought_before_release",
                                               "release_first_tie_sensitivity", "net_release_censor_next") for step in range(1, horizon + 1))
    seen = set()
    for row in rows:
        key = row["estimand"], row["followup"]
        name = f"{label}/{key[0]}/{key[1]}"
        if key in seen or not 0 <= row["n_used"] <= row["n_eligible"]:
            raise ValueError(f"{name} 重复或分母错误")
        seen.add(key)
        method = row["interval_method"]
        released = interval(row, name)
        if method not in ("point_only", "not_estimable", "fixed_space_percentile", "space_and_two_way_envelope", "fwl_delete_max"):
            raise ValueError(f"{name} 未识别区间方法 {method}")
        if (method == "not_estimable") != (row["estimate"] is None):
            raise ValueError(f"{name} 估计值与状态不一致")
        if released != (method not in ("point_only", "not_estimable")):
            raise ValueError(f"{name} 区间与放行标记不一致")
        if released and key[0] == storage and method not in ("space_and_two_way_envelope","fwl_delete_max"):
            raise ValueError(f"{name} 不能用单方法区间替代联合区间")
        if released and (not row["n_used"] or (row.get("cluster_covariance_status") == "non_psd" and row["interval_method"] != "fwl_delete_max")):
            raise ValueError(f"{name} 无有效支撑却放行")
        if key == ("confirmed_deep_release_probability", 1) and row["n_used"] and row["estimate"] == 0 and method == "point_only":
            warnings.append(f"{name} 连续两候确认需至少两候，保留第1候结构零")
            continue
        if not released and key[0] in ("net_release_censor_next","release_first_tie_sensitivity",
                                       "next_drought_before_release"):
            warnings.append(f"{name} 补充曲线无区间")
            continue
        if not released:
            reason = row.get("delete_status") or row.get("cluster_covariance_status") or row.get("support_status") or method
            issues.append(f"{name} {method} ({reason})")
    if not storage_only:
        lookup = {(r["estimand"],r["followup"]):r for r in rows}
        curves = ("deep_release_before_next_drought","next_drought_before_release","release_first_tie_sensitivity")
        for name in curves:
            records = [lookup[name,j] for j in range(1,horizon+1) if (name,j) in lookup]
            if len(records) == horizon:
                check_curve(records, label+"/"+name, "competing" if name == curves[1] else "release")
        previous = [0.,0.]
        for step in range(1,horizon+1):
            pair = [lookup.get((name,step)) for name in
                    ("deep_release_before_next_drought","next_drought_before_release")]
            if not all(pair):
                continue
            if pair[0]["n_used"] != pair[1]["n_used"] or pair[0]["n_at_risk"] != pair[1]["n_at_risk"]:
                raise ValueError(f"{label} 竞争风险分母不一致")
            a,b = pair
            alt = lookup.get((curves[2],step))
            if (not alt or any(a[k]!=b[k] for k in ("n_release","n_competing","n_tied"))
                    or not 0 <= a["n_tied"] <= a["n_competing"]
                    or any(a[k]!=alt[k] for k in ("n_used","n_at_risk","n_tied"))
                    or alt["n_release"] != a["n_release"]+a["n_tied"]
                    or alt["n_competing"] != a["n_competing"]-a["n_tied"]):
                raise ValueError(f"{label} 同候优先规则不一致")
            values = [r["estimate"] for r in pair]
            if None not in values:
                if sum(values) > 1+1e-10 or any(v < p-1e-10 for v,p in zip(values,previous)):
                    raise ValueError(f"{label} 竞争风险累计概率不守恒")
                previous = values
    if seen != expected:
        raise ValueError(f"{label} 结局或随访候不符 {sorted(expected ^ seen)}")


def models(result, details, settings, issues, warnings):
    if details.get("model_publication_check") != "passed":
        raise ValueError("M7 未完成模型发布检查")
    levels = details["model_status"]
    if not {"q2_fr", "q2_RR", "q2_delta_SMP"} <= levels.keys():
        raise ValueError("M7 缺少主模型")
    if set(levels) != {r["analysis_id"] for r in result["model_fit_manifest"]}:
        raise ValueError("M7 模型清单与回执不一致")
    for row in result["model_fit_manifest"]:
        key = row["analysis_id"]
        if levels[key] != row["inference_level"]:
            raise ValueError(f"{key} 推断状态不一致")
        if levels[key] == "formal":
            terms = [r for r in result["model_result"] if r["analysis_id"] == key]
            if key in ("q2_RR", "q2_delta_SMP"):
                terms = [r for r in terms if r["term"] == "fr_pre_sync"]
            if row["convergence_status"] != "fitted" or not terms or not any(interval(r, key) for r in terms):
                raise ValueError(f"{key} 正式模型缺少拟合或区间证据")
        else:
            issues.append(f"{key} {levels[key]} {row.get('inference_warning') or ''}".strip())
    for key, level in details["sensitivity_model_status"].items():
        if level not in ("formal", "sensitivity_interval"):
            warnings.append(f"{key} {level}")
    if not {"RT", "delta_SMP", "RR"} <= details["q1_trend_status"].keys():
        raise ValueError("M7 缺少主趋势")
    for key, level in details["q1_trend_status"].items():
        if level != "passed":
            issues.append(f"{key} {level}")
    for key in ("branch_supplements", "e1a"):
        state = details[key]["status"]
        if state.startswith("missing"):
            issues.append(f"{key} {state}")
    if settings:
        vertical(result["q3_vertical_estimates"], settings["followup"], issues, warnings, "M7")
    else:
        warnings.append(f"PSM {details['psm']['status']}，固定匹配样本不提供总体 ATT 推断")


def extension(result, settings, issues, warnings):
    events = result["q3_extended_event"]
    if len({r["episode_id"] for r in events}) != len(events):
        raise ValueError("M8 扩展事件重复")
    curves = defaultdict(dict)
    for row in result["q3_extended_curve"]:
        key = tuple(row[k] for k in ("stratum", "level", "anchor", "subgroup", "definition"))
        step = row["step"]
        group = curves[key]
        if step in group or not 0 <= row["n_released"] <= row["n_at_risk"] <= row["n_event"] <= len(events):
            raise ValueError(f"M8 {key} 重复或风险集错误")
        group[step] = row
        if row["probability"] is not None and not 0 <= row["probability"] <= 1:
            raise ValueError(f"M8 {key} 概率越界")
        has_ci = interval(row, key, "probability")
        if key[-1] == "before_next" and row["n_released"] + row["n_next_event"] > row["n_at_risk"]:
            raise ValueError("M8 竞争事件超过风险集")
        if step in settings["extended_followup"] and not has_ci:
            target = issues if key[:2] == ("region", "all") and key[3] == "all" and key[4] != "net_censor_next" else warnings
            target.append(f"{key}/{step} 无区间")
    steps = set(range(max(settings["extended_followup"]) + 1))
    for key, group in curves.items():
        if group.keys() != steps or len({r["n_event"] for r in group.values()}) != 1:
            raise ValueError(f"M8 {key} 随访缺候或分母不一致")
        check_curve([group[j] for j in sorted(group)],key,full=True)
    for anchor in ("minimum", "recovery"):
        for definition in ("first_wet", "two_wet", "before_next", "net_censor_next"):
            if ("region", "all", anchor, "all", definition) not in curves:
                issues.append(f"{anchor}/{definition} 缺少全区曲线")
    metrics = set()
    for row in result["q3_extended_summary"]:
        has_ci = interval(row, row["metric"])
        if row["stratum"] == "region" and row["level"] == "all":
            metrics.add(row["metric"])
            if row["metric"] in ("dry_at_recovery", "delayed_at_recovery") and not has_ci:
                issues.append(f"{row['metric']} 全区汇总无区间")
            if row["metric"].startswith("adjusted_") and not has_ci:
                warnings.append(f"{row['exposure']}/{row['metric']} 仅描述，未放行区间")
    if not {"dry_at_recovery", "delayed_at_recovery"} <= metrics:
        raise ValueError("M8 缺少全区亏缺汇总")


def products(result, details, params, issues, warnings):
    for field in ("missing", "vertical_missing_inputs", "matching_support_differs"):
        issues.extend(f"{field}/{item}" for item in details.get(field, []))
    expected = set(params["products"]["combinations"])
    main = params["products"]["main"]
    if not params.get("q3_vertical"):
        if not result["cross_product_match_summary"]:
            issues.append("无跨产品匹配汇总")
        return
    horizon = params["q3_vertical"]["followup"]
    groups = defaultdict(list)
    for row in result["q3_cross_product"]:
        groups[row["product_combo"]].append(row)
    for combo in sorted(expected):
        if combo not in groups:
            issues.append(f"{combo} 无结果")
            continue
        replacement = combo != main and combo.split("__")[0] == main.split("__")[0]
        vertical(groups[combo], horizon, issues, warnings, combo, replacement)
    if details["gldas_native_grid"] == "computed":
        vertical(result["q3_native_grid"], horizon, issues, warnings, "native")
    elif any(c.startswith("gldas21__") for c in expected):
        issues.append("GLDAS 原生网格缺输入")
    chirps = "era5land__chirps20"
    if chirps in expected:
        checks = ["chirps_spatial_sensitivity"]
        if params["robustness"].get("chirps_day_offsets"):
            checks.append("chirps_day_sensitivity")
        if "gldas21__gldas21" in expected:
            checks.append("anchor_sensitivity")
        for key in checks:
            if details[key] != "computed":
                issues.append(f"{key} {details[key]}")
            elif not result["q3_" + key]:
                raise ValueError(f"M9 {key} 标记完成但无结果")
    trio = {main, chirps, "era5land__cmfd2"}
    if trio <= expected:
        common = details["three_rain_products"]
        if common["status"] != "computed" or not common.get("n_common"):
            issues.append("三源共同样本不足或缺输入")
        else:
            paired = [r for r in result["q3_product_pairs"] if r["sample"] == "three_source_common"
                      and r["estimand"] == "adjusted_storage_change_mm"]
            if len(paired) != 3 or {r["product_combo"] for r in paired} != trio:
                raise ValueError("M9 三源共同样本结果不完整")
            if any(r["n_used"] != common["n_common"] for r in result.get("product_checks",[])
                   if r["analysis"] == "agreement"):
                raise ValueError("三源分类和储量模型共同样本不一致")
            if any(r["n_used"] != common["n_common"] for r in paired):
                raise ValueError("M9 三源共同样本分母不一致")
            for row in paired:
                if not interval(row, "three_source_common"):
                    issues.append(f"三源共同样本/{row['product_combo']} {row['interval_method']}")
    for key in ("product_pairs", "anchor_sensitivity", "chirps_spatial_sensitivity", "chirps_day_sensitivity"):
        rows = result["q3_" + key]
        count = 0
        for row in rows:
            released = interval(row, key)
            if released and (row["interval_method"] in ("point_only", "not_estimable")
                             or (row.get("cluster_covariance_status") == "non_psd" and row["interval_method"] != "fwl_delete_max")):
                raise ValueError(f"M9 {key} 受限估计残留正式区间")
            if not released:
                count += 1
        if count:
            warnings.append(f"{key} {count}/{len(rows)} 未放行区间")


def verify_delete(row, params, method, label):
    """以三项删除方差重建已发布区间；旧矩阵状态仅约束旧区间。"""
    from math import isclose, sqrt
    from scipy.stats import t
    rule = params["infer"]["delete_inference"]
    if method not in (rule["q2"], rule["q3"]) or row.get("delete_status") != "available":
        raise ValueError(f"{label} 删除簇方法或状态不符")
    s, y, c = [row.get("delete_n_"+k) for k in ("space","year","cell")]
    if (not all(isinstance(x, int) and x>=2 for x in (s,y,c)) or not max(s,y)<=c<=s*y
            or s<params["infer"]["min_blocks"] or y<params["infer"]["year_score_bootstrap"]["min_clusters"]
            or row.get("delete_df") != min(s,y)-1):
        raise ValueError(f"{label} 删除簇数或自由度不符")
    a,b,h = [row.get("delete_"+k) for k in ("space","year","cell")]
    if not all(v is not None and isfinite(v) and v>=0 for v in (a,b,h)):
        raise ValueError(f"{label} 删除方差非法")
    se = sqrt(max(a,b,a+b-h))
    half = se*t.ppf(1-params["multiple_testing"]["family_alpha"]/2,min(s,y)-1)
    expected = dict(delete_se=se,ci_low=row["estimate"]-half,ci_high=row["estimate"]+half)
    if method == rule["q2"]:
        expected["std_error"] = se
    if se<=0 or any(row.get(k) is None or not isclose(row[k],v,abs_tol=1e-10,rel_tol=1e-8)
                    for k,v in expected.items()):
        raise ValueError(f"{label} 标准误或区间无法由删除方差复现")


def check_envelope(space,cluster,legacy):
    for key,op in (("ci_low",min),("ci_high",max)):
        x,y,z = space.get(key),cluster.get(key),legacy.get(key)
        if (x is None or y is None):
            if z is not None:
                raise ValueError("缺少分项区间却发布旧包络")
        elif z is None or not isclose(op(x,y),z,abs_tol=1e-10):
            raise ValueError("旧包络与分项区间不符")


def audit_revision(module,result,params,warnings):
    from src.M7.scr_delete_inference import Q2, Q3, enabled
    if not params.get("infer",{}).get("delete_inference") or not enabled(params):
        return
    if module == "M7":
        for manifest in result["model_fit_manifest"]:
            if manifest["analysis_id"] != "q2_fr" or manifest["inference_level"] != "formal":
                continue
            rows = [r for r in result["model_result"] if r["analysis_id"]=="q2_fr"]
            if (set(r["term"] for r in rows)!=set(manifest["formula"].split(" ~ ")[1].split(" + "))
                    or manifest["bootstrap_success"] < manifest["bootstrap_requested"]*params["block"]["bootstrap_min_success_fraction"]):
                raise ValueError("接续模型系数不完整或自举支撑不足")
            gates = params["infer"]
            if (len(rows)!=len({r["term"] for r in rows}) or manifest["support_gate"]!="passed"
                    or manifest["n_event"] != manifest["n_outcome"]+manifest["n_nonoutcome"]
                    or min(manifest["n_outcome"],manifest["n_nonoutcome"]) < gates["min_event_per_arm"]
                    or manifest["n_event"]<gates["min_n"] or manifest["n_eff"]<gates["min_n_eff"]
                    or manifest["bootstrap_requested"] != params["block"]["bootstrap_n"]
                    or manifest["bootstrap_success"] > manifest["bootstrap_requested"]):
                raise ValueError("接续模型分母或自举次数错误")
            if min(manifest["n_outcome"],manifest["n_nonoutcome"])/len(rows) < gates["epv_min"]:
                raise ValueError("接续模型每参数事件数不足")
            year_rows = [r for r in result["route1_year_wild_sensitivity"] if r["analysis_id"]=="q2_fr"]
            if len(year_rows)!=len(rows) or {r["term"] for r in year_rows}!={r["term"] for r in rows}:
                raise ValueError("接续模型年份敏感性系数不全")
            for year in year_rows:
                has = interval(year,"接续年份敏感性")
                if (has != (year["status"]=="available") or year["n_year"]!=manifest["n_year"]
                        or (has and year["bootstrap_success"] < year["bootstrap_requested"]*
                            params["block"]["bootstrap_min_success_fraction"])):
                    raise ValueError("接续模型年份敏感性区间状态错误")
            from src.M7.scr_spatial_inference import bootstrap_method
            for r in rows:
                if r.get("p_raw") is not None or r.get("p_holm") is not None or r["delete_n_cell"]>manifest["n_event"]:
                    raise ValueError("接续模型未登记检验或交叉单元数错误")
                if r.get("ci_method")!=Q2 or (r["delete_n_space"],r["delete_n_year"])!=(manifest["n_block"],manifest["n_year"]):
                    raise ValueError("接续模型主方法或簇数不符")
                verify_delete(r,params,Q2,r["term"])
                diagnostics = {v["ci_method"]:v for v in result["route1_model_uncertainty"]
                               if v["analysis_id"]=="q2_fr" and v["term"]==r["term"] and v["quantity"]=="coefficient"}
                boot = bootstrap_method(params)
                if not {"legacy_union","block_year","reweighted_linear_delete_max",boot} <= diagnostics.keys():
                    raise ValueError("缺少接续模型敏感性分析")
                supplied = {k:interval(dict(v,estimate=r["estimate"]),k) for k,v in diagnostics.items()}
                if not supplied[boot] or not supplied["reweighted_linear_delete_max"]:
                    raise ValueError("接续模型诊断区间缺失")
                check_envelope(diagnostics[boot],diagnostics["block_year"],diagnostics["legacy_union"])
    if not params.get("q3_vertical"):
        return
    for table in ("q3_vertical_estimates","q3_cross_product","q3_native_grid","q3_product_pairs"):
        for row in result.get(table,[]):
            primary = (row["estimand"]=="early_extreme_storage_difference" or
                       (row.get("sample")=="three_source_common" and row["estimand"]=="adjusted_storage_change_mm"))
            if not primary:
                if row["interval_method"]==Q3:
                    raise ValueError("未校准结局不能采用主删除区间")
                continue
            if not row.get("delete_status"):
                raise ValueError("缺少储水差删除诊断")
            if (row["n_used"] != row["n_exposed"]+row["n_unexposed"] or
                    min(row["n_exposed"],row["n_unexposed"]) < 0):
                raise ValueError("储量差分组分母不符")
            def bounds(prefix):
                return dict(estimate=row["estimate"],ci_low=row.get(prefix+"_low"),ci_high=row.get(prefix+"_high"))
            for prefix in ("space_ci","cluster_ci","legacy","year_wild_ci"):
                interval(bounds(prefix), prefix)
            check_envelope(bounds("space_ci"),bounds("cluster_ci"),bounds("legacy"))
            if (row.get("year_wild_ci_low") is not None) != (row.get("year_wild_status")=="available"):
                raise ValueError("储量差年份敏感性状态不符")
            if (row.get("legacy_low") is not None) != (row.get("legacy_method")=="space_and_two_way_envelope"):
                raise ValueError("储量差旧包络状态不符")
            if row.get("cluster_covariance_status") != "available" and row.get("cluster_ci_low") is not None:
                raise ValueError("旧矩阵未通过却发布区间")
            if not interval(row,table):
                if row["interval_method"] not in ("point_only","not_estimable") or row.get("delete_status")=="available":
                    raise ValueError("储水差放行状态与区间不符")
                continue
            if row.get("space_ci_low") is None or row.get("bootstrap_success",0)>params["block"]["bootstrap_n"]:
                raise ValueError("储量差自举证据错误")
            if row["interval_method"]!=Q3:
                raise ValueError("旧储水区间不能替代主区间")
            verify_delete(row,params,Q3,table)
            if (row["n_used"]!=row["n_exposed"]+row["n_unexposed"]
                    or min(row["n_exposed"],row["n_unexposed"])<params["infer"]["min_event_per_arm"]
                    or row["n_used"]<params["infer"]["min_n"] or row["n_eff"]<params["infer"]["min_n_eff"]
                    or row["delete_n_space"]!=row["n_block"] or row["delete_n_year"]!=row["n_year"]
                    or row["delete_n_cell"]>row["n_used"]
                    or row["bootstrap_success"]<params["block"]["bootstrap_n"]*params["block"]["bootstrap_min_success_fraction"]):
                raise ValueError("储水差样本支撑或分母不符")
            if row.get("legacy_method") not in ("point_only", "space_and_two_way_envelope"):
                raise ValueError("缺少旧储水方法记录")
            for prefix in ("legacy","additive","scalar_wild"):
                lo,hi=row.get(prefix+"_low"),row.get(prefix+"_high")
                has=interval(dict(estimate=row["estimate"],ci_low=lo,ci_high=hi),prefix)
                if prefix=="legacy" and (has!=(row.get("legacy_method")=="space_and_two_way_envelope")
                                           or (has and row.get("cluster_covariance_status")!="available")):
                    raise ValueError("旧储水联合区间越权")
                if prefix=="scalar_wild" and has and (row.get("scalar_wild_success") or 0) < (
                        params["infer"]["q3_two_way_wild_diagnostic"]["repetitions"]*
                        params["block"]["bootstrap_min_success_fraction"]):
                    raise ValueError("目标 Wild 成功数不足")
                if prefix=="scalar_wild" and has!=(row.get("scalar_wild_status")=="available"):
                    raise ValueError("目标 Wild 状态与区间不符")
                if not has:
                    warnings.append(f"{table}/{row.get('product_combo','main')}/{prefix} 仅诊断，无区间")


def check_supplements(module, rows, params, issues, warnings):
    keys = {(r["analysis"], r["subgroup"]) for r in rows}
    if module == "M7":
        names = ["season", *[f"caliper_{x}" for x in params["recovery_checks"]["calipers"]]]
        expected = {(a,g) for a in names for g in ("all","dry","wet")}
        expected.update(("landmark_flow",g) for g in ("extreme","ordinary","unknown"))
        expected.update({("landmark_adjusted","all"),("dose_per_10mm","all")})
    else:
        expected = {("agreement",str(i)) for i in range(8)} | {("same_anchor","all")}
    if len(keys) != len(rows) or keys-expected:
        raise ValueError("补充分析重复或未知分组")
    if expected-keys:
        issues.append(f"补充分析缺失 {sorted(expected-keys)}")
    groups = []
    for r in rows:
        key = r["analysis"],r["subgroup"]
        n = r["n_used"]
        if not 0 <= r["n_block"] <= n <= r["n_eligible"]:
            raise ValueError(f"{key} 样本量错误")
        ci = interval(r,key)
        status = r["status"]
        if ci != (status == "fixed_space_percentile"):
            raise ValueError(f"{key} 区间状态错误")
        paired = key[0] in ("season","same_anchor") or key[0].startswith("caliper_")
        if paired and status not in ("fixed_space_percentile","point_only","not_estimable"):
            raise ValueError("配对结果状态错误")
        if not paired and (ci or status == "point_only"):
            raise ValueError("补充回归或流程表不能发布配对区间")
        if ci or status == "exploratory":
            from src.M7.scr_supplement import supported
            if not supported(r,params) or not isfinite(r["n_eff"]) or not 0 < r["n_eff"] <= r["n_block"]+1e-9:
                raise ValueError("补充分析支撑不足却放行")
        if key[0] == "landmark_flow":
            if status != "flow" or min(r["n_early"],r["n_censored"]) < 0:
                raise ValueError("固定窗状态或计数非法")
            if (min(r["n_censored_before"],r["n_censored_after"])<0
                    or r["n_censored_before"]+r["n_censored_after"] != r["n_censored"]
                    or r["n_at_landmark"] != n+r["n_censored_after"]):
                raise ValueError("固定窗前后删失人数不闭合")
            if (n+r["n_early"]+r["n_censored"] != r["n_eligible"] or not 0 <= r["n_late"] <= n
                    or r["estimate"] != (r["n_late"]/n if n else None)):
                raise ValueError("固定窗分母错误")
            if r["n_censored"]:
                warnings.append(f"{key} 随访不全，限已知结局")
            continue
        if key[0] == "agreement":
            if not 0 <= r["n_group"] <= n:
                raise ValueError("分类样本数越界")
            groups.append(r)
        if status in ("not_estimable","low_support","point_only"):
            target = warnings if key[0] in ("caliper_2","caliper_10") or key[1] in ("dry","wet") else issues
            target.append(f"{key} {status}")
        if status == "reference":
            if key != ("agreement","0") or not r["n_group"] or r["estimate"] is not None:
                raise ValueError("三源参照组错误")
        elif status == "not_estimable":
            if r["estimate"] is not None:
                raise ValueError("不可估计却给出点值")
        elif status not in ("low_support","exploratory","fixed_space_percentile","point_only") or not n or r["estimate"] is None:
            raise ValueError(f"{key} 放行状态错误")
        if ci or status == "point_only":
            if (not isfinite(r["baseline_gap"]) or
                    (key[0].startswith("caliper_") and abs(r["baseline_gap"]) > float(key[0].split("_")[1])+1e-9)
                    or (key[0]=="same_anchor" and r["n_windows"]!=n)
                    or (ci and not -1 <= r["ci_low"] <= r["ci_high"] <= 1)):
                raise ValueError("配对窗口、初值差或区间越界")
            if (not 0 <= r["observed"] <= 1 or not 0 <= r["reference"] <= 1 or r["n_windows"] < n
                    or abs(r["observed"]-r["reference"]-r["estimate"]) > 1e-10):
                raise ValueError("配对差值或分母不符")
    if module == "M7" and keys == expected:
        index = {(r["analysis"],r["subgroup"]):r for r in rows}
        for name in names:
            if index[name,"all"]["n_used"] != sum(index[name,g]["n_used"] for g in ("dry","wet")):
                raise ValueError("初始状态分层未闭合")
        for g in ("all","dry","wet"):
            nested = [index[k,g] for k in ("caliper_2","caliper_5","caliper_10","season")]
            if len({r["n_eligible"] for r in nested}) != 1 or any(
                    a["n_used"]>b["n_used"] or (a.get("n_windows") or 0)>(b.get("n_windows") or 0)
                    for a,b in zip(nested,nested[1:])):
                raise ValueError("对照匹配宽度与样本嵌套不一致")
        if index["landmark_adjusted","all"]["n_eligible"] != sum(
                index["landmark_flow",g]["n_used"] for g in ("extreme","ordinary")):
            raise ValueError("固定窗调整样本与分组不一致")
    if groups and any(sum(g["n_group"] for g in groups) != r["n_used"] for r in groups):
        raise ValueError("三源分类未覆盖共同样本")


def assess(module, result, details, params):
    """缺损产物抛错。主项受限保留描述性结果，附加诊断单列，禁止替代正式区间。"""
    issues = []
    warnings = []
    settings = params.get("q3_vertical")
    if module == "M7":
        required = ["model_fit_manifest", "model_result", "trend_estimate", "q1_recovery_risk"]
        if settings:
            required.extend(["q3_vertical_estimates", "q3_vertical_sample_flow"])
    elif module == "M8":
        required = ["q3_extended_event", "q3_extended_curve", "q3_extended_summary"]
    elif module == "M9":
        required = ["q3_cross_product"] if settings else []
    else:
        raise ValueError(module)
    for table in required:
        if not result.get(table):
            raise ValueError(f"{module} 缺失或空表 {table}")
    if settings and params.get("recovery_checks") and not params.get("infer",{}).get("delete_inference"):
        raise ValueError("补充分析缺少配套的推断修订")
    if rule := params.get("infer",{}).get("delete_inference"):
        details["inference_revision"] = rule["revision"]
    audit_revision(module, result, params, warnings)
    if module == "M7":
        if any(row["status"] == "requires_ipcw_model" for row in details["ipcw_applicability"]):
            issues.append("当前样本触发IPCW条件，删失模型尚未实现")
        if "requires_conditional_implementation" in details["firth_applicability"].values():
            issues.append("当前模型触发Firth条件，惩罚似然敏感性尚未实现")
        if any(row.get("union_status") != "available" for row in result["q1_recovery_risk"]):
            issues.append("Q1部分候的空间×年份联合区间未放行")
        if details["q1_companions"] != "passed":
            issues.append("Q1年度伴随诊断缺少输入")
        if any(s["interval_status"] != "available" for s in
               [details["q1_recovery_risk"], *details["q1_recovery_risk_sensitivity"].values()]):
            issues.append("Q1部分候或随访期的空间自举区间未通过支撑门槛")
        models(result, details, settings, issues, warnings)
    elif module == "M8":
        extension(result, settings, issues, warnings)
    else:
        products(result, details, params, issues, warnings)
    if settings:
        warnings.append("下一次干旱为竞争事件，同候优先。删失净概率仅作敏感性。")
        if params.get("recovery_checks"):
            details["recovery_revision"] = params["recovery_checks"]["revision"]
            if module != "M8":
                table = "recovery_checks" if module == "M7" else "product_checks"
                required.append(table)
                check_supplements(module, result[table], params, issues, warnings)
                if module == "M7":
                    risk = result["route1_recovery_person_pentad"]
                    flow = [r for r in result[table] if r["analysis"]=="landmark_flow"]
                    if len(flow)==3 and sum(r["n_eligible"] for r in flow)!=len({r["episode_id"] for r in risk}):
                        raise ValueError("固定窗分母与根区风险集不符")
                    final = {r["estimand"]:r["n_after"] for r in sorted(result["q3_vertical_sample_flow"],
                                                                        key=lambda x:x["step"])}
                    for row in result["q3_vertical_estimates"]:
                        if row["estimand"] in ("deep_release_before_next_drought","deep_release_probability",
                                                "early_extreme_storage_difference","dry_at_root_recovery"):
                            if final.get(row["estimand"]) != row["n_used"]:
                                raise ValueError("深层结局与样本流不一致")
                warnings.append("补充回归仅报告探索性点值，配对区间仅反映固定匹配的空间抽样。")
    details["pending"] = issues
    details["acceptance"] = dict(checked_rows={key: len(result[key]) for key in required},
                                 limitations=warnings, role=details.get("analysis_role", module))
    return "descriptive_only" if issues else "passed"
