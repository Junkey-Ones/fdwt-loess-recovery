"""脚本名：scr_audit_protocol.py（M0 · 协议冻结前审计）

功能简介：核对协议、参数、表结构和验收登记，给出冻结阻断项。
作者：Codex
版本：v0.1.0
读取数据：运行入口提供的配置、协议原文及登记。
生成数据：返回检查明细和输入 SHA-256，由入口封存审计日志。
其他文件：不读取科学结局。
运行示例：python -m workflow.run_module，选择 M0。
退出码：由统一入口根据审计状态确定。
"""

import csv
import hashlib
from io import StringIO
import json
from math import isclose, radians, sin
import re


def verify_rectangle(row, inputs):
    """复核登记矩形的文件哈希、经纬度环及球面面积。"""
    content = inputs.get(row["file_name"])
    if content is None or hashlib.sha256(content).hexdigest() != row["file_sha256"]:
        return False
    try:
        feature = json.loads(content)
        west, south, east, north = json.loads(row["bbox"])
        ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
        # 球面面积换算采用登记所列的平均地球半径。
        area = 6371.0088 ** 2 * radians(east - west) * (sin(radians(north)) - sin(radians(south)))
        return (
            -180 <= west < east <= 180 and -90 <= south < north <= 90
            and feature["type"] == "Feature" and feature["id"] == row["boundary_id"]
            and feature["geometry"] == {"type": "Polygon", "coordinates": [ring]}
            and row["source_crs"] == "OGC:CRS84" and row["geometry_type"] == "Polygon"
            and row["feature_count"] == "1" and row["validity_status"] == "valid"
            and isclose(area, float(row["area_km2_equal_area"]), abs_tol=0.001)
        )
    except (KeyError, ValueError, TypeError):
        return False


def verify_specifications(matrix, params):
    """校验逐项枚举、族内设置、计数以及科学参数引用。"""
    reference = matrix["reference"]
    families = matrix["families"]
    settings = matrix["variant_settings"]
    variants = [item for family in families.values() for item in family if item != reference]
    if (matrix["combination_policy"] != "one_family_at_a_time" or not families
            or any(family.count(reference) != 1 for family in families.values())
            or len(variants) != len(set(variants)) or set(variants) != set(settings)):
        return False
    for entry in matrix["estimands"].values():
        expected = [reference, *(item for name in entry["families"]
                                 for item in families[name] if item != reference)]
        excluded = entry.get("excluded_variants", [])
        if reference in excluded or not set(excluded).issubset(expected):
            return False
        expected = [item for item in expected if item not in excluded]
        if (entry["specifications"] != expected or entry["n_specifications"] != len(expected)
                or len(expected) != len(set(expected))):
            return False
    for variant in settings.values():
        for key, value in variant.items():
            if key.endswith("_ref"):
                node = params
                for part in value.split("."):
                    node = node[part]
            if key == "product_combo" and value not in params["products"]["combinations"]:
                return False
    return bool(matrix["estimands"] and matrix["applicability"])


def audit_protocol(params, schema, matrix, freeze, documents, inputs):
    """检查已登记输入并返回逐项判定。inputs 为相对路径到原始字节的映射。"""
    checks = []

    def record(check_id, condition, detail, otherwise="failed"):
        checks.append({"check_id": check_id, "status": "passed" if condition else otherwise,
                       "detail": detail})

    version = params["protocol"]["version"]
    record("lai_qc_version", params["lai"]["qc_version"] in {"main", "best_only", "aerosol_allowed"},
           "LAI质量版本须由原生M6识别；气溶胶修订使用独立版本名以隔离旧年表")
    from src.M6.scr_denoise_lai import method_identity
    try:
        method = method_identity(params)["denoise_method"]
        validation = params["lai"].get("denoise_validation", {})
        evaluation = params["lai"].get("denoise_evaluation", {})
        configured = (method == "none" or validation.get("enabled", False))
        configured &= (not evaluation.get("measurement_perturbation", False)
                       or (method != "none" and validation.get("enabled", False)))
        configured &= evaluation.get("calibration", "disabled") in {"disabled", "pilot", "formal"}
        if validation:
            proportions=validation["split_fractions"]
            configured &= (len(proportions)==3 and all(0 < v < 1 for v in proportions)
                           and isclose(sum(proportions),1.,abs_tol=1e-12)
                           and validation["selection_years"][1] < validation["evaluation_years"][0]
                           and validation["perturb_repetitions"] > 0
                           and (not validation.get("enabled",False) or
                                (validation.get("selection_protocol")=="development_lock_validation_holdout_v2"
                                 and validation.get("masking_rule")=="disjoint_exact_gap_v1"
                                 and validation.get("reference_coverage_audit")=="retain_ineligible_v1"
                                 and validation.get("masked_coverage_rule")=="original_observations_only_v1"
                                 and validation.get("trend_eligibility_rule")=="production_original_years_v2"
                                 and 0 < validation["synthetic_jump_tail_quantile"] < 1)))
            specifications=matrix.get("lai_denoise_calibration", {})
            if validation.get("enabled",False):
                protocol=matrix.get("lai_denoise_validation_protocol",{})
                method_fields=("whittaker_candidates","sg_candidates","difference_order","polynomial_order",
                               "max_gap_slots","min_segment_observations")
                validation_fields=("selection_years","evaluation_years","split_fractions","gap_lengths",
                    "masking_fractions","improvement_min","stratum_degradation_max","min_stratum_blocks",
                    "computable_min","bootstrap_n","alpha","synthetic_max_jump_error_fraction",
                    "synthetic_jump_tail_quantile")
                configured &= all(key in protocol and params["lai"]["denoise"].get(key)==protocol[key] for key in method_fields)
                configured &= all(key in protocol and validation.get(key)==protocol[key] for key in validation_fields)
            if evaluation.get("calibration", "disabled") != "disabled":
                configured &= all(validation.get(key)==specifications.get(key) for key in
                                  ("pilot_repetitions", "formal_repetitions", "bootstrap_n"))
                configured &= params["block"]["bootstrap_n"]==specifications.get("bootstrap_n")
                simulation=params["lai"].get("calibration",{})
                sim_version=simulation.get("simulation_version")
                if sim_version=="hourly_null_v7":
                    allowed=set(specifications.get("hourly_null_v7_pilot_scenarios",[]))
                    scenarios=simulation.get("scenarios",[])
                    configured &= (evaluation.get("calibration")=="pilot" and bool(scenarios)
                                   and len(scenarios)==len(set(scenarios)) and set(scenarios)<=allowed
                                   and isinstance(simulation.get("hourly_null_v7",{}).get("m1_file_roundtrip"),bool))
                else:
                    from src.M7.scr_simulate_native_inputs import PARTIAL_SCENARIOS
                    scenarios=simulation.get("scenarios",[])
                    permitted=set(specifications.get("partial_simulation_scenarios",PARTIAL_SCENARIOS))
                    configured &= (sim_version in {"native_m6_partial_v5","native_m6_quality_v6"}
                                   and sim_version in specifications.get("partial_simulation_versions",["native_m6_partial_v5"])
                                   and bool(scenarios) and len(scenarios)==len(set(scenarios))
                                   and set(scenarios)<=permitted and set(scenarios)<=PARTIAL_SCENARIOS)
            if evaluation.get("measurement_perturbation", False):
                configured &= all(validation.get(key)==specifications.get(key) for key in
                                  ("perturb_repetitions", "perturb_scales"))
                configured &= validation.get("perturb_block_assignment")=="native_pixel_center_configured_block_v1"
                configured &= validation.get("zero_reference_check")=="candidate_annual_exposure_v2"
    except (KeyError, ValueError, TypeError):
        configured = False
    record("lai_denoise_configuration", configured,
           "LAI候选、验证阶段、时序划分及扰动开关须相互匹配；候选不得绕过验证")
    if configured and method != "none":
        deviations = csv.DictReader(StringIO(inputs["config/deviation_log.csv"].decode("utf-8-sig")))
        deviation_id = params["lai"]["denoise"].get("deviation_id")
        recorded = any(row["deviation_id"] == deviation_id and row["status"] == "approved"
                       and row["outcome_seen"] == "yes" and row["preregistered_or_posthoc"].startswith("posthoc")
                       for row in deviations)
    else:
        recorded = method == "none" if configured else False
    record("lai_denoise_deviation", recorded, "LAI降噪候选须登记为已见结局后的探索性修订")
    record("spatial_resampling",
           params["block"].get("resampling_unit", "superblock") in {"fixed_space", "superblock"}
           and params["block"]["two_way_cluster"] == ["space", "year"],
           "空间抽样单元须显式可识别，并保留固定空间块与事件起始年份双向修正")
    record("protocol_version",
           version == schema["schema_version"] == matrix["protocol_version"] == freeze["protocol_version"]
           and all(version in inputs[path].decode("utf-8-sig").partition("\n")[0]
                   for path in documents),
           "协议原文、参数、Schema、规范矩阵和冻结登记的版本一致性")
    if rule := params["infer"].get("delete_inference"):
        from src.M7.scr_delete_inference import FIELDS, EXTRA, REVISION, Q2, Q3
        entries = [r for r in csv.DictReader(StringIO(inputs["config/deviation_log.csv"].decode("utf-8-sig")))
                   if r["deviation_id"] == REVISION]
        record("delete_inference_revision",
               (rule.get("revision"), rule.get("q2"), rule.get("q3")) == (REVISION, Q2, Q3)
               and len(entries) == 1 and entries[0]["status"] == "approved"
               and entries[0]["outcome_seen"] == "yes"
               and entries[0]["preregistered_or_posthoc"] == "posthoc_method_revision"
               and REVISION.encode() in inputs.get(rule["amendment"], b"")
               and params["multiple_testing"]["family_alpha"] == .05
               and set(FIELDS) <= set(schema["tables"]["model_result"]["columns"])
               and all(set(EXTRA) <= set(schema["tables"][name]["columns"]) for name in
                       ("q3_vertical_estimates", "q3_product_pairs", "q3_cross_product", "q3_native_grid")),
               "单系数逐簇删除须冻结修订、偏离审批和诊断字段")
    if vertical := params.get("q3_vertical"):
        check = params.get("recovery_checks", {})
        revision = "posthoc_recovery_checks_20261215"
        entries = [r for r in csv.DictReader(StringIO(inputs["config/deviation_log.csv"].decode("utf-8-sig")))
                   if r["deviation_id"] == revision]
        record("recovery_checks_revision",
               check.get("revision") == revision and check.get("calipers") == [5,2,10]
               and len(entries) == 1 and entries[0]["status"] == "approved"
               and entries[0]["outcome_seen"] == "yes"
               and entries[0]["preregistered_or_posthoc"] == "posthoc_method_revision"
               and revision.encode() in inputs.get(params["infer"].get("delete_inference",{}).get("amendment"), b"")
               and vertical["dry_percentile"] == 20
               and params["products"]["main"] == "era5land__era5land"
               and set(params["products"]["combinations"]) <= {"era5land__era5land","era5land__chirps20",
                   "era5land__cmfd2","gldas21__gldas21","gldas21__chirps20"}
               and {"n_at_landmark","n_censored_before","n_censored_after"} <= set(
                   schema["tables"].get("recovery_checks",{}).get("columns",[]))
               and all({"n_release","n_competing","n_tied"} <= set(schema["tables"][k]["columns"])
                       for k in ("q3_vertical_estimates","q3_cross_product","q3_native_grid"))
               and {"space_ci_low","space_ci_high","cluster_ci_low","cluster_ci_high","year_wild_status",
                    "year_wild_ci_low","year_wild_ci_high","year_wild_bootstrap_success"} <= set(
                        schema["tables"]["q3_product_pairs"]["columns"])
               and vertical["exposure_end"] == 2 and vertical["followup"] == params["route1"]["recovery_risk_h"] == 12
               and all(schema["tables"].get(name,{}).get("primary_key") == ["analysis","subgroup"]
                       for name in ("recovery_checks","product_checks")),
               "五项事后分析须同步冻结修订、登记、时间窗和输出主键")
        record("q3_vertical_revision",
               bool(inputs.get(vertical["amendment"])) and bool(vertical["revision"])
               and 0 < vertical["dry_percentile"] < 100
               and 0 < vertical["exposure_end"] < vertical["followup"],
               "冻结后验转向附件、深层亏缺阈值与固定降水随访窗口")

    overall = [params["time"]["year_start"], params["time"]["year_end"]]
    complete = params["lai"]["complete_years"]
    exposure = params["lai"]["exposure_years"]
    common = params["ndvi"]["common_sample_years"]
    window = params["lai"]["window_years"]
    record("year_windows", overall[0] <= complete[0] < exposure[0] <= exposure[1] == overall[1]
           and complete[1] == overall[1] and exposure[0] == complete[0] + window
           and params["lai"]["main_requires_full"] == window and common == exposure,
           "四层时期、事件前完整年窗与共同样本的内部一致性")
    first, last = params["clim"]["base_window"]
    cov_first, cov_last = params["covariates"]["climate_years"]
    record("calendar_coverage",
           params["time"]["index_base_year"] == 2000
           and params["time"]["pentads_per_year"] == 73
           and 2000 <= first <= last <= overall[1]
           and 2000 <= cov_first <= cov_last <= overall[1],
           "候索引遵守 SOP，气候态和背景气候期必须可由 M1/M2 覆盖")
    record("time_origins",
           (params["route1"]["recovery_risk_t0"], params["route2"]["t0"]) == ("t_min", "t_s"),
           "路线一恢复风险从 t_min 起算，路线二从 t_s 起算")
    record("precip_windows",
           params["fr"]["window"] == params["fz"]["window"]
           and params["fr"]["percentile"] == params["pterm"]["percentile"]
           and params["fr"]["min_p_mm"] == params["pterm"]["min_p_mm"],
           "接续判定窗以及 F_R 与 P-term 使用的降水阈值内部一致性")
    tests = params["multiple_testing"]
    families = tests["families"]
    members = [member for family in families.values() for member in family]
    record("test_families", set(families) == {"q1", "q2", "q3"}
           and all(families.values()) and len(members) == len(set(members))
           and tests["family_adjustment"] == "holm",
           "Q1、Q2、Q3 独立登记，检验成员互斥，按家族执行 Holm")
    for name, table in schema["tables"].items():
        columns = table["columns"]
        key = table.get("primary_key", [])
        missing = sorted(set(key) - set(columns))
        record(f"schema_{name}", bool(columns) and len(columns) == len(set(columns))
               and len(key) == len(set(key)) and not missing,
               f"{name} 主键缺列 {', '.join(missing)}" if missing else f"{name} 列和主键声明")

    for directory, name in (("config", "deviation_log"), ("metadata", "source_file_manifest"),
                            ("metadata", "source_variable_map"), ("metadata", "study_area_manifest")):
        path = f"{directory}/{name}.csv"
        rows = list(csv.reader(StringIO(inputs[path].decode("utf-8-sig"), newline="")))
        record(f"header_{name}", bool(rows) and rows[0] == schema["tables"][name]["columns"],
               f"{path} 表头与 Schema 一致性")
        if name in {"source_file_manifest", "source_variable_map"}:
            record(f"registration_{name}", False,
                   f"{name} 当前有 {max(0, len(rows) - 1)} 条登记，产品与实文件放行由 M1 验收",
                   "not_run")

    seed = params["random"]
    record("random_seed",
           freeze["random_seed_status"] == "frozen" and type(seed["seed"]) is int
           and seed["seed"] >= 0 and isinstance(seed["seed_id"], str)
           and seed["seed_id"] == freeze.get("random_seed_id")
           and bool(re.fullmatch(r"[A-Za-z0-9_-]+", seed["seed_id"])),
           "随机种子与 seed_id 须在看结局前由负责人登记", "conditional_skipped")
    boundary_id = freeze.get("research_boundary_id")
    boundaries = csv.DictReader(StringIO(inputs["metadata/study_area_manifest.csv"].decode("utf-8-sig")))
    deviations = csv.DictReader(StringIO(inputs["config/deviation_log.csv"].decode("utf-8-sig")))
    approved = any(row["deviation_id"] == freeze.get("research_boundary_deviation_id")
                   and row["status"] == "approved" for row in deviations)
    selected = [row for row in boundaries if row["boundary_id"] == boundary_id]
    record("research_boundary", freeze["research_boundary_status"] == "frozen"
           and approved and len(selected) == 1 and selected[0]["acceptance_status"] == "accepted"
           and verify_rectangle(selected[0], inputs),
           "研究区矩形的登记、偏离审批、SHA-256、几何及球面面积复核",
           "failed" if freeze["research_boundary_status"] == "frozen" else "conditional_skipped")
    for asset, label in (("station", "独立站点"), ("circulation", "可选环流")):
        record(asset, False, f"{label}放行待对应模块核对正式登记与实文件证据", "not_run")
    record("specification_enumeration", matrix["freeze_status"] == "frozen"
           and verify_specifications(matrix, params),
           "按估计对象逐项枚举规范并登记适用规则")
    return {
        "protocol_version": version,
        "registration": "internal_preregistration_freeze" if not freeze["external_registration_id"]
        else "external_registration_recorded",
        "status": "failed" if any(row["status"] == "failed" for row in checks) else "descriptive_only",
        "formal_freeze_written": False,
        "regional_release": False,
        "checks": checks,
        "input_sha256": {path: hashlib.sha256(content).hexdigest() for path, content in inputs.items()},
    }
