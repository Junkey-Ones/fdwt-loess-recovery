"""编排 M3–M9，检查冻结交接并原子发布模块目录。
作者：Codex。版本：v0.1.0。运行：python -m workflow.run_module route1。
输入：冻结身份、上游回执和补充输入登记。输出：模块表、回执和状态。
"""
from collections import defaultdict
from datetime import datetime, timezone
from itertools import groupby
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .freeze_m0 import atomic_write, index_lock, json_bytes
from .progress import emit
from .run_era5land import csv_bytes, frozen_context, run_era5land, update_status


def candidate_gate_passed(gate, name, required_years):
    """仅接受指定有效年方案的独立留出放行，不借用其他方案的结果。"""
    return any(row.get("candidate")==name and row.get("release_status")=="passed"
               and row.get("split")=="holdout" and row.get("phase")=="evaluation"
               and row.get("valid_years_required")==required_years for row in gate)


def candidate_sensitivity_permitted(study_area,gate,name,required_years,lock):
    """黄土高原检查本地留出；矩形仅接受M0核验并持续复核的主评价方法锁。"""
    if study_area=="rectangle":
        local=[row for row in gate if row.get("candidate")==name and row.get("valid_years_required")==required_years
               and row.get("split")=="holdout" and row.get("phase")=="evaluation"
               and row.get("release_status")=="rectangle_sensitivity_only"]
        return bool(lock and lock.get("primary_run_id") and lock.get("candidate")==name
                    and lock.get("valid_years_required")==required_years and len(local)==1)
    if study_area=="loess_plateau":return candidate_gate_passed(gate,name,required_years)
    raise ValueError("降噪对照研究区未登记。")


def verify_file(root, item, digest):
    """核对项目内文件及登记哈希，返回路径。"""
    path = (root / item["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file() or digest(path) != item["sha256"]:
        raise ValueError(f"交接文件不存在或哈希不符：{item['path']}")
    return path


def publish_registered_report(root, stage_dir, output_dir, filename, receipt, digest):
    """只发布回执登记且哈希一致的报告；历史回执未登记时跳过。"""
    source=(stage_dir / filename).resolve()
    if not source.is_relative_to(root):
        raise ValueError("报告路径超出项目范围。")
    relative=source.relative_to(root).as_posix()
    entries=[entry for entry in receipt["output_files"] if entry.get("path")==relative]
    if len(entries)>1:
        raise ValueError(f"报告回执存在重复登记：{relative}")
    if not entries:
        return False
    verified=verify_file(root,entries[0],digest)
    atomic_write(output_dir / filename,verified.read_bytes())
    return True


def supplement_processing_identity(params, study_area, variant, code_hash):
    """对冻结配置、研究区和规范变体计算附加输入处理身份。"""
    if not code_hash:
        raise ValueError("附加输入处理身份缺少冻结代码哈希。")
    return sha256(json_bytes({"params": params, "study_area": study_area, "variant": variant,
                              "code_hash": code_hash})).hexdigest()


def registered_inputs(root, path, digest, *, study_area="rectangle", denoise_method="none", boundary_sha256=None,
                      lai_qc_version=None, lai_mask_version=None, processing_identity=None, validation_enabled=False,
                      vertical=False):
    """读取附加交接登记，验证标准表和对应原始文件哈希。"""
    if not path.is_file():
        return {}, []
    content = path.read_bytes()
    evidence = json.loads(content)
    files = [{"path": path.relative_to(root).as_posix(), "sha256": sha256(content).hexdigest()}]
    datasets = {}
    for name, entry in sorted(evidence.items()):
        if vertical and (name.startswith("lai_") or name == "vegetation_grid_year"):
            continue
        if entry.get("status") != "accepted" or not entry.get("sources"):
            continue
        if entry.get("study_area", "rectangle") != study_area:
            # 其他研究区的登记不得复用；忽略后由本区域的原生输入构建。
            continue
        if study_area != "rectangle" and (not boundary_sha256 or entry.get("boundary_sha256") != boundary_sha256):
            raise ValueError(f"附加交接缺少匹配的研究区原始边界哈希：{name}")
        recorded_identity = entry.get("processing_identity_sha256")
        strict_identity = (study_area != "rectangle" or denoise_method != "none" or
                           (validation_enabled and name in {"vegetation_grid_year","lai_validation_series","lai_validation_manifest"}))
        if (strict_identity or recorded_identity is not None) and (
                not processing_identity or recorded_identity != processing_identity):
            raise ValueError(f"附加交接处理身份不匹配或缺失，禁止复用：{name}")
        if name == "vegetation_grid_year" and entry.get("denoise_method", "none") != denoise_method:
            raise ValueError("附加LAI年表的处理方法与当前冻结不匹配。")
        if name == "lai_native_stacks" and (entry.get("qc_version") != lai_qc_version
                                             or entry.get("mask_version") != lai_mask_version):
            raise ValueError("完整原生LAI栈缺少匹配的QA与掩膜版本。")
        source_paths = [verify_file(root, item, digest) for item in entry["sources"]]
        if any(not source.is_relative_to(root / "data/raw") for source in source_paths):
            raise ValueError(f"原生证据路径超出原始数据目录：{name}")
        target = verify_file(root, entry, digest)
        if not target.is_relative_to(root / "data/interim"):
            raise ValueError(f"附加交接路径超出中间数据目录：{name}")
        datasets[name] = target
        files.extend([entry, *entry["sources"]])
    return datasets, [{"path": item["path"], "sha256": item["sha256"]} for item in files]


def verify_supplement_support(registration, supplements, tables, digest, module, *, strict):
    """按实际 M2/M3 交接哈希核对新研究区或降噪外部输入。"""
    if not strict or not registration.is_file():
        return
    evidence=json.loads(registration.read_bytes())
    names={"M3": ("grid_support",),
           "M6": ("vegetation_grid_year", "grid_static_covariates", "lai_native_stacks", "lai_denoise_failure", "lai_quality_audit", "lai_validation_series", "lai_validation_manifest"),
           "M7": ("lai_native_stacks",)}.get(module, ())
    for name in names:
        if name not in supplements:
            continue
        required=["grid_manifest"]
        if name in {"vegetation_grid_year", "lai_native_stacks", "lai_denoise_failure", "lai_quality_audit", "lai_validation_series", "lai_validation_manifest"}:
            required += ["grid_mask", "grid_active_pentad"]
        for table in required:
            if table not in tables or evidence[name].get(f"{table}_sha256") != digest(tables[table]):
                raise ValueError(f"附加交接缺少匹配的 {table} 支撑哈希：{name}")


def validate_external_lai_failures(path, params, schema, grid_path, *, annual_path=None, quality_path=None):
    """分批核验外部逐像元失败表的结构、范围、原因和候选身份。"""
    import math
    import re
    import sqlite3
    import pyarrow.parquet as pq
    from src.M6.scr_denoise_lai import method_identity
    source=pq.ParquetFile(path)
    if source.schema_arrow.names != schema["columns"]:
        raise ValueError("外部LAI失败审计字段与登记Schema不一致。")
    grids=set(pq.read_table(grid_path,columns=["grid_id"]).column("grid_id").to_pylist())
    method=method_identity(params)
    first,last=params["lai"]["complete_years"]
    failure_area=defaultdict(float)
    # 使用临时磁盘索引校验主键，避免全域逐像元键进入内存。
    with TemporaryDirectory(prefix="lai_failure_keys_") as scratch:
        db=sqlite3.connect(str(Path(scratch)/"keys.sqlite"))
        try:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("CREATE TABLE seen (grid_id TEXT, year INTEGER, tile TEXT, pixel_id INTEGER, "
                       "PRIMARY KEY(grid_id,year,tile,pixel_id)) WITHOUT ROWID")
            for batch in source.iter_batches(batch_size=2048):
                keys=[]
                for row in batch.to_pylist():
                    counts=[row.get(k) for k in ("n_failed_short","n_failed_rank","n_failed_numerical")]
                    if (row.get("grid_id") not in grids or not isinstance(row.get("year"),int)
                            or not first<=row["year"]<=last or not isinstance(row.get("tile"),str)
                            or not re.fullmatch(r"h\d{2}v\d{2}",row["tile"])
                            or not isinstance(row.get("pixel_id"),int) or not 0<=row["pixel_id"]<2400**2
                            or not isinstance(row.get("area_m2"),(int,float)) or not math.isfinite(row["area_m2"]) or row["area_m2"]<=0
                            or not isinstance(row.get("n_observed"),int) or not isinstance(row.get("n_failed"),int)
                            or not 1<=row["n_failed"]<=row["n_observed"]<=92
                            or any(not isinstance(n,int) or n<0 for n in counts) or sum(counts)!=row["n_failed"]
                            or any(row.get(k)!=v for k,v in method.items())):
                        raise ValueError("外部LAI失败审计包含无效记录或不匹配的方法身份。")
                    keys.append((row["grid_id"],row["year"],row["tile"],row["pixel_id"]))
                    failure_area[row["grid_id"],row["year"]]+=row["area_m2"]
                try:
                    db.executemany("INSERT INTO seen VALUES (?,?,?,?)",keys)
                except sqlite3.IntegrityError as error:
                    raise ValueError("外部LAI失败审计存在重复像元主键。") from error
        finally:
            db.close()
    if annual_path is None or quality_path is None:
        return
    annual={}
    for batch in pq.ParquetFile(annual_path).iter_batches(columns=["grid_id","year","vegetation_product","total_native_area"]):
        for row in batch.to_pylist():
            if row["vegetation_product"]!="mcd15a3h":continue
            key=(row["grid_id"],row["year"])
            if key in annual or row["total_native_area"] is None or not math.isfinite(row["total_native_area"]) or row["total_native_area"]<=0:
                raise ValueError("外部LAI年表的格点年重复或总面积无效。")
            annual[key]=row["total_native_area"]
    covered=set()
    fields=["grid_id","year","failed_area_fraction",*method.keys()]
    for batch in pq.ParquetFile(quality_path).iter_batches(columns=fields):
        for row in batch.to_pylist():
            key=(row["grid_id"],row["year"]);fraction=row["failed_area_fraction"]
            if (key in covered or key not in annual or fraction is None or not math.isfinite(fraction)
                    or not 0<=fraction<=1+1e-6 or any(row.get(k)!=v for k,v in method.items())
                    or not math.isclose(failure_area.get(key,0.),fraction*annual[key],rel_tol=1e-6,abs_tol=1e-6)):
                raise ValueError("外部LAI失败明细与格点年度质量审计不闭合。")
            covered.add(key)
    if covered!=set(annual) or not set(failure_area).issubset(covered):
        raise ValueError("外部LAI失败审计缺少格点年或存在多余格点年。")


def compute_module(module, tables, supplements, params, plan, matrix, stage=None, schema=None, progress=None,
                   identity=None, study_bbox=None, calibration_dir=None, project_root=None):
    """从已核验的输入计算模块表及状态。"""
    import pyarrow.parquet as pq
    from src.M3.scr_build_climatology import build_climatology
    from src.M3.scr_prepare_support import prepare_support
    from src.M4.scr_connect_regions import connect_regions
    from src.M4.scr_detect_events import detect_events
    from src.M5.scr_derive_outcomes import derive_outcomes
    from src.M5.scr_group_wet_processes import assign_wet_processes, build_superblocks
    from src.M6.scr_background_climate import background_climate
    from src.M6.scr_link_exposures import audit_clusters, link_exposures
    from src.M7.scr_route1_summary import (
        audit_model_samples, recovery_risk, restore_fr_eligibility, summarize, summarize_lags, trend_estimates,
    )
    from src.M7.scr_fit_recovery_risk import recovery_time_baseline
    from src.M7.scr_fit_route1_models import fit_route1_models, lag_intervals, summarize_fr_support
    from src.M7.scr_model_sensitivity import TABLES as SENSITIVITY_TABLES, fit_sensitivity
    from src.M9.scr_match_events import match_grid_events
    def read(name, columns=None, *, events=None):
        if events is not None and not events:
            return []
        filters = None if events is None else [("grid_id", "in", sorted({row["grid_id"] for row in events}))]
        emit(progress, module, "读取交接表", operation="读取", path=tables[name])
        return pq.read_table(tables[name], columns=columns, filters=filters).to_pylist()

    series_keys = ["product_combo", "grid_id", "support_id", "t_abs"]

    def ordered_pentads(columns):
        emit(progress, module, "读取候序列", operation="读取", path=tables["grid_pentad"])
        series = pq.read_table(tables["grid_pentad"], columns=columns)
        series = series.sort_by([(key, "ascending") for key in series_keys])
        done = 0
        stage_name = "识别闪旱与审计候选" if module == "M4" else "派生格点结局"
        for batch in series.to_batches(max_chunksize=8192):
            yield from batch.to_pylist()
            done += batch.num_rows
            emit(progress, module, stage_name, done=done, total=series.num_rows, unit="候记录")

    def event_pentads(events, columns):
        by_grid = defaultdict(list)
        for event in events:
            by_grid[event["grid_id"]].append(event)
        if not by_grid:
            return
        emit(progress, module, "读取事件候序列", operation="读取", path=tables["grid_pentad"])
        series = pq.read_table(tables["grid_pentad"], columns=[*series_keys, *columns],
                               filters=[("grid_id", "in", sorted(by_grid))])
        series = series.sort_by([("grid_id", "ascending"), ("t_abs", "ascending")])
        rows = (row for batch in series.to_batches(max_chunksize=8192) for row in batch.to_pylist())
        total = len(by_grid)
        for index, (grid_id, group) in enumerate(groupby(rows, key=lambda row: row["grid_id"]), 1):
            yield grid_id, by_grid.pop(grid_id), list(group)
            if module == "M7":
                emit(progress, module, "构建模型风险集", done=index, total=total, unit="格点")
        if by_grid:
            raise ValueError("部分事件找不到对应的格点候序列。")

    def extra(name):
        if name not in supplements:
            return []
        emit(progress, module, "读取补充输入", operation="读取", path=supplements[name])
        return pq.read_table(supplements[name]).to_pylist()

    status, details = "passed", {}
    result = {}
    if module == "M3":
        required = "grid_support"
        if required not in supplements:
            return {}, "conditional_skipped", {"missing": ["MCD12Q1.061", "MCD12Q2.061"], "required_handoff": required}
        emit(progress, module, "读取格点支持", operation="读取", path=supplements[required])
        emit(progress, "M3", "格点支撑与物候")
        support, mask, phenology = prepare_support(json.loads(supplements[required].read_bytes()),
                                                  read("grid_manifest"), params, plan["variant"])
        result.update(grid_mask=mask, grid_phenology_year=phenology)
        emit(progress, "M3", "构建气候态与活跃候")
        if stage is None:
            climate, pentads, active = build_climatology(read("grid_pentad_base_era5land"), support,
                                                         params, plan["product_combo"])
            result.update(grid_climatology=climate, grid_pentad=pentads, grid_active_pentad=active)
        else:
            write_climatology(stage, tables["grid_pentad_base_era5land"], support, params,
                              plan["product_combo"], schema, progress)
    elif module == "M4":
        columns = [*series_keys, "smp", "year", "pentad", "active_flag", "grid_version",
                   "soil_product", "precip_product", "phenology_mode", "phenology_fallback",
                   "active_window_length_L", "land_cover"]
        emit(progress, "M4", "识别闪旱与审计候选")
        result["event_master_base"], result["event_candidate_audit"] = detect_events(
            ordered_pentads(columns), params, ordered=True)
        emit(progress, "M4", "连接区域事件")
        result["event_regional"], result["event_regional_member"] = connect_regions(
            result["event_master_base"], read("grid_manifest"), params)
    elif module == "M5":
        columns = [*series_keys, "year", "pentad", "smp", "active_flag", "qc_status",
                   "p_mm", "p95_mm", "p95_usable", "w", "sm_deep_mm", "deep_smp"]
        event_groups = defaultdict(list)
        for event in read("event_master_base"):
            event_groups[event["product"], event["grid_id"], event["support_id"]].append(event)
        names = ("event_master", "event_precip", "event_branch", "event_recovery_trajectory")
        result.update((name, []) for name in (*names, "wet_process_membership"))
        from src.M5.scr_vertical_state import derive_vertical_state
        result["event_vertical_state"] = []
        groups = groupby(ordered_pentads(columns), key=lambda row: tuple(row[k] for k in series_keys[:3]))
        for key, group in groups:
            pentads = list(group)
            values = derive_outcomes(event_groups.pop(key, ()), pentads, params)
            result["event_vertical_state"].extend(derive_vertical_state(values[0], pentads, params))
            for name, rows in zip(names, values):
                result[name].extend(rows)
            result["wet_process_membership"].extend(assign_wet_processes(values[0], values[2], pentads, params))

        if event_groups:
            raise ValueError("部分事件找不到对应的完整格点候序列。")
        emit(progress, "M5", "建立空间超块")
        result["superblock_membership"] = build_superblocks(result["event_master"], read("grid_manifest"))
    elif module == "M6":
        evaluation=params["lai"].get("denoise_evaluation",{})
        if evaluation.get("measurement_perturbation",False):
            if not params["lai"].get("denoise_validation",{}).get("enabled",False):
                raise ValueError("测量扰动须同时启用LAI候选验证。")
            if params["lai"].get("denoise",{}).get("method","none")=="none":
                raise ValueError("测量扰动须选用一个经过验证的降噪候选。")
            if "lai_native_stacks" not in supplements and (stage is None or not (stage/"lai_native_stacks.parquet").is_file()):
                raise ValueError("测量扰动需要原生LAI生成的完整格点栈或已登记等价栈。")
        emit(progress, "M6", "汇总背景气候", "打开 ERA5-Land 日表", operation="读取", path=tables["grid_day_era5land"])
        daily = pq.ParquetFile(tables["grid_day_era5land"])
        def climate_batches():
            done = 0
            total = daily.metadata.num_rows
            emit(progress, "M6", "汇总背景气候", "逐批读取并汇总日表", total=total, unit="记录")
            for batch in daily.iter_batches(columns=["grid_id", "date", "p_mm", "t2m_c"]):
                yield batch
                done += batch.num_rows
                emit(progress, "M6", "汇总背景气候", done=done, total=total, unit="记录")

        climate = background_climate(climate_batches(), params)
        emit(progress, "M6", "读取暴露连接输入", "读取静态协变量、LAI 年值及事件主表")
        static = {row["grid_id"]: row for row in extra("grid_static_covariates")}
        for grid_id, values in climate.items():
            static.setdefault(grid_id, {}).update(values)
        annual = [] if params.get("q3_vertical") else extra("vegetation_grid_year")
        events = read("event_master")
        if params.get("q3_vertical"):
            from src.M6.scr_vertical_cohort import baseline_covariates, build_vertical_cohort
            blocks = {row["grid_id"]: row["block_id"] for row in read("grid_manifest")}
            result["event_vertical_cohort"] = build_vertical_cohort(
                events, read("event_vertical_state"), blocks, params)
            result["event_exposure"] = list(baseline_covariates(events, static, params))
            details.update(q3_design="vertical", n_vertical_event=len(result["event_vertical_cohort"]))
            return result, status, details
        vegetation_by_grid = defaultdict(list)
        for row in annual:
            vegetation_by_grid[row["grid_id"]].append(row)
        exposures, baseline_exposures, clusters = [], [], defaultdict(list)
        from copy import deepcopy
        from src.M6.scr_denoise_lai import method_identity
        baseline_params = deepcopy(params)
        baseline_params["lai"].setdefault("denoise", {})["method"] = "none"
        baseline_method = method_identity(baseline_params)
        total = len({row["grid_id"] for row in events})
        emit(progress, "M6", "连接事件前暴露", "筛选并排序事件格点的候序列", total=total, unit="格点")
        done = 0
        for grid_id, group, rows in event_pentads(events, ["year", "pentad", "sm_0_100_mm", "sm_deep_mm"]):
            if done % 16 == 0:
                emit(progress, "M6", "连接事件前暴露", f"连接格点 {grid_id} 的植被与深层土壤水",
                     done=done, total=total, unit="格点")
            linked, _ = link_exposures(group, rows, vegetation_by_grid[grid_id], static, params,
                                       include_audit=False, variant=plan["variant"])
            exposures.extend(linked)
            baseline_annual = [dict(row, vegetation_annual_mean=(row["vegetation_annual_mean"]
                if (row.get("denoise_method") or "none") == "none" else row.get("baseline_annual_mean")),
                denoise_status="passed", **baseline_method) for row in vegetation_by_grid[grid_id]]
            baseline, _ = link_exposures(group, rows, baseline_annual, static, baseline_params,
                                         include_audit=False, variant=plan["variant"])
            baseline_exposures.extend(baseline)
            for row in linked:
                if row["LAI_window_eligible"]:
                    clusters[grid_id, row["year"]].append(row["episode_id"])
            done += 1
        emit(progress, "M6", "审计暴露簇", f"核对 {len(clusters)} 个格点×年份暴露簇")
        result["event_exposure"] = exposures
        result["event_exposure_baseline"] = baseline_exposures
        from src.M6.scr_exposure_stability import exposure_stability,phenology_support_audit,exposure_loss_by_stratum
        result["lai_exposure_stability"] = exposure_stability(annual, exposures, events, params)
        result["lai_exposure_loss_stratum"] = exposure_loss_by_stratum(
            baseline_exposures, exposures, {row["grid_id"]:row["block_id"] for row in read("grid_manifest", events=events)})
        result["lai_exposure_support_audit"] = (phenology_support_audit(exposures,events,read("grid_phenology_year"),params)
                                                 if "grid_phenology_year" in tables else [])
        if "grid_phenology_year" not in tables:
            details["lai_phenology_support_audit"]="物候年度表缺失，未执行支持审计"
        result["lai_quality_audit"] = extra("lai_quality_audit")
        quality_fields=("stddev_area_slot_histogram","stddev_special_area_slot_histogram",
                        "stddev_missing_field_area_slots","annual_observed_area_slot_fraction",
                        "active_observed_area_day_fraction")
        quality_path=supplements.get("lai_quality_audit")
        source_columns=set(pq.ParquetFile(quality_path).schema_arrow.names) if quality_path is not None else set()
        details["lai_quality_diagnostic_availability"] = {
            "source_supplied":quality_path is not None,
            "source_row_count":len(result["lai_quality_audit"]),
            "missing_source_fields":[name for name in quality_fields if name not in source_columns],
            "non_null_rows":{name:sum(row.get(name) is not None for row in result["lai_quality_audit"])
                             if name in source_columns else None for name in quality_fields},
        }
        result["lai_validation_series"] = extra("lai_validation_series")
        result["lai_validation_manifest"] = extra("lai_validation_manifest")
        result["lai_denoise_validation"], result["lai_denoise_gate"] = [], []
        if params["lai"].get("denoise_validation", {}).get("enabled"):
            if not {"lai_validation_series","lai_validation_manifest"} <= supplements.keys():
                raise ValueError("降噪验证缺少独立源像元清单或年度序列。")
            emit(progress, "M6", "验证降噪候选")
            from src.M6.scr_validate_denoise import run_blind_validation,production_year_eligibility
            mode="fixed_season" if plan.get("variant")=="fixed_season" else "dynamic"
            original_eligibility=production_year_eligibility(annual,params,phenology_mode=mode)
            lock_audit=plan.get("method_lock_audit")
            if plan.get("study_area")=="loess_plateau" and lock_audit is not None:
                from src.M6.scr_method_lock import load_reusable_validation
                lock=params["lai"].get("method_lock")
                if (project_root is None or not isinstance(lock,dict)
                        or lock_audit.get("source_alias")!=lock.get("source_alias")
                        or lock_audit.get("primary_run_id")!=lock.get("source_run_id")
                        or lock_audit.get("gate_sha256")!=lock.get("gate_sha256")):
                    raise ValueError("同区域验证复用缺少匹配的冻结方法锁。")
                result["lai_denoise_validation"],result["lai_denoise_gate"],details["lai_validation_reuse"] = load_reusable_validation(
                    project_root,lock,params,result["lai_validation_series"],result["lai_validation_manifest"],
                    original_eligibility,phenology_mode=mode)
            else:
                result["lai_denoise_validation"], result["lai_denoise_gate"] = run_blind_validation(
                    result["lai_validation_series"], params,study_area=plan.get("study_area","rectangle"),
                    method_lock_evidence=lock_audit,original_eligibility=original_eligibility,
                    sample_manifest=result["lai_validation_manifest"],
                    report=lambda stage, detail, **counts: emit(progress, module, stage, detail, **counts))
        result["exposure_cluster_audit"] = audit_clusters(clusters, params, variant=plan["variant"])
        result["vegetation_grid_year"] = annual
        details["complete_cases"] = {
            model: sum(row[f"exposure_complete_{model}"] for row in exposures) for model in ("L", "D", "I")}
        if not all(details["complete_cases"].values()):
            status = "descriptive_only"
            details["missing"] = [name for name in ("vegetation_grid_year", "grid_static_covariates")
                                  if name not in supplements]
    elif module == "M7":
        evaluation = params["lai"].get("denoise_evaluation", {})
        if evaluation.get("calibration", "disabled") not in {"disabled", "pilot", "formal"}:
            raise ValueError("Q3模拟校准只支持 disabled、pilot 或 formal。")
        emit(progress, "M7", "构建模型风险集")
        from src.M7.scr_q1_diagnostics import censor_audit, followup_subset, annual_companions
        events = read("event_master")
        blocks = {row["grid_id"]: row["block_id"] for row in read("grid_manifest")}
        settings = params["route1"]
        horizons = params["sensitivity"]["followup"]
        exposure_version = "lai_four_of_five" if plan.get("variant") == "lai_four_of_five" else "main"
        from collections import Counter
        from src.M7.scr_accept_route1 import source_counts
        verify_h = {"main": settings["recovery_risk_h"], **horizons,
                    **{v: settings["recovery_risk_h"] for v in settings["q1_censor_sensitivities"]}}
        expected = {v: Counter() for v in verify_h}
        risk, sensitivity_risk = [], {version: [] for version in horizons}
        for _, group, rows in event_pentads(events, ["smp", "active_flag"]):
            for v, h in verify_h.items():
                expected[v].update(source_counts(group, rows, h, v))
            restore_fr_eligibility(group, rows)
            risk.extend(recovery_risk(group, rows, params, exposure_version=exposure_version))
            for version, horizon in horizons.items():
                sensitivity_risk[version].extend(recovery_risk(group, rows, params, horizon=horizon,
                                                              exposure_version=exposure_version))
        result["route1_recovery_person_pentad"] = risk
        exposures = read("event_exposure")
        if params.get("q3_vertical"):
            from src.M7.scr_vertical_estimates import estimate_vertical, vertical_sample_flow
            cohort = read("event_vertical_cohort")
            from src.M7.scr_supplement import controls, landmark, regress
            emit(progress, module, "匹配非闪旱时段并核查固定暴露窗口")
            checks = controls(event_pentads(events, ["deep_smp"]), cohort, params)
            checks.extend(landmark(cohort, risk, params))
            dose = [dict(r, rain10=r["early_p_mm"]/10 if r["early_p_mm"] is not None else None)
                    for r in cohort if r["risk_eligible"]]
            checks.extend(regress("dose_per_10mm", dose, "rain10", "storage_change_mm", False, params))
            result["recovery_checks"] = checks
            result["q3_vertical_estimates"] = estimate_vertical(cohort, params, two_way_wild=True)
            details["q3_model_status"] = [dict(estimand=r["estimand"], followup=r["followup"],
                status="interval_released" if r["ci_low"] is not None and r["ci_high"] is not None else r["interval_method"],
                interval_method=r["interval_method"], n_used=r["n_used"], n_block=r["n_block"], n_eff=r["n_eff"],
                bootstrap_success=r["bootstrap_success"]) for r in result["q3_vertical_estimates"]]
            result["q3_vertical_sample_flow"] = vertical_sample_flow(cohort, params)
        result["route1_denoise_comparison"] = []
        result["route1_denoise_sample_summary"] = []
        result["route1_denoise_isolation"] = []
        result["route1_denoise_block_influence"] = []
        result["route1_measurement_sensitivity"] = []
        result["route1_measurement_summary"] = []
        method = params["lai"].get("denoise", {}).get("method", "none")
        if method != "none":
            if "lai_denoise_gate" not in tables or "event_exposure_baseline" not in tables:
                raise ValueError("降噪候选缺少M6验证门和原始暴露，不能进入M7。")
            emit(progress, "M7", "降噪共同样本对照")
            gate = read("lai_denoise_gate")
            cfg = params["lai"]["denoise"]
            name = (f"whittaker_{cfg['whittaker_lambda']}" if method == "whittaker"
                    else f"local_sg_{cfg['sg_window']}")
            required_years=(params["sensitivity"]["lai"]["relaxed_valid_years"] if plan.get("variant")=="lai_four_of_five"
                            else params["lai"]["main_requires_full"])
            lock=plan.get("method_lock_audit") if plan.get("study_area","rectangle")=="rectangle" else None
            permitted=candidate_sensitivity_permitted(plan.get("study_area","rectangle"),gate,name,required_years,lock)
            if not permitted:
                raise ValueError("降噪候选尚未通过独立留出和突变验收，不能进入M7推断。")
            from src.M7.scr_denoise_comparison import audit_lai_isolation,compare
            base_exposures = read("event_exposure_baseline")
            result["route1_denoise_isolation"] = audit_lai_isolation(events,base_exposures,exposures,risk,params)
            superblocks = {row["block_id"]: row["superblock_id"] for row in read("superblock_membership")}
            result["route1_denoise_comparison"], details["denoise_common_sample"] = compare(
                events, base_exposures, exposures, risk, blocks, superblocks, params, identity or {},
                report=lambda stage, detail, **counts: emit(progress,"M7",stage,detail,**counts))
            summary = details["denoise_common_sample"]
            result["route1_denoise_sample_summary"] = [{**{key:value for key,value in summary.items()
                if key != "model_manifest"}, "land_cover_counts":json.dumps(summary.get("land_cover_counts",{}),
                ensure_ascii=False,sort_keys=True), "analysis_role":"posthoc_exploratory_common_sample"}]
            if params["lai"].get("denoise_evaluation", {}).get("leave_block_out", False):
                from src.M7.scr_denoise_comparison import leave_block_out
                result["route1_denoise_block_influence"] = leave_block_out(
                    events,base_exposures,exposures,risk,blocks,superblocks,params,identity or {},
                    report=lambda stage, detail, **counts: emit(progress,"M7",stage,detail,**counts))
            if evaluation.get("measurement_perturbation",False):
                stack_path=tables.get("lai_native_stacks") or supplements.get("lai_native_stacks")
                if stack_path is None or calibration_dir is None:
                    raise ValueError("测量扰动要求已登记、覆盖完整格点的原生LAI栈及检查点目录。")
                from src.M6.scr_perturb_lai import empirical_residuals
                from src.M7.scr_measurement_sensitivity import run_sensitivity
                residuals=empirical_residuals(read("lai_denoise_validation"),name)
                radius=params["lai"]["denoise_validation"]["modis_sphere_radius_m"]
                earth=params["native_era5land"]["earth_radius_km"]*1000
                expected_areas={r["grid_id"]:r["area_km2"]*1e6*(radius/earth)**2 for r in read("grid_manifest")}
                result["route1_measurement_sensitivity"],result["route1_measurement_summary"] = run_sensitivity(
                    events,exposures,risk,blocks,superblocks,params,identity or {},
                    stack_path=stack_path,expected_areas=expected_areas,
                    annual_reference=read("vegetation_grid_year"),residuals=residuals,
                    checkpoint_dir=calibration_dir.parent / "measurement_sensitivity",
                    report=lambda stage, detail, **counts: emit(progress,"M7",stage,detail,**counts))
            # 后验候选只能进入探索对照，主表继续使用原始暴露。
            exposures = base_exposures
        elif evaluation.get("measurement_perturbation",False):
            raise ValueError("测量扰动需先选择通过验证的LAI候选方法。")
        emit(progress, "M7", "拟合主模型与空间自举")
        from src.M7.scr_recovery_distribution import recovery_distribution
        details["model_candidate_samples"] = audit_model_samples(events, exposures, risk, include_lai=not params.get("q3_vertical"))
        for row in result.get("q3_vertical_sample_flow", []):
            details["model_candidate_samples"][row["estimand"]] = {
                key: row[key] for key in ("n_after", "n_grid", "n_block", "n_year")}
        superblocks = {row["block_id"]: row["superblock_id"] for row in read("superblock_membership")}
        result["q1_recovery_distribution"] = recovery_distribution(events, exposures, blocks, superblocks, params)
        result["q2_fr_grid_year"], result["q2_fr_spatial"] = summarize_fr_support(events, blocks, superblocks, params)
        result.update(fit_route1_models(events, exposures, risk, blocks, superblocks, params, identity or {},
            report=lambda stage, detail, **counts: emit(progress, "M7", stage, detail, **counts)))
        result["denoise_calibration_replicate"], result["denoise_calibration_summary"] = [], []
        if evaluation.get("calibration", "disabled") != "disabled":
            if calibration_dir is None:
                raise ValueError("模拟校准缺少运行身份对应的检查点目录。")
            from copy import deepcopy
            emit(progress, "M7", "模拟校准")
            from src.M7.scr_denoise_calibration import run_calibration
            simulation_params=deepcopy(params)
            simulation_params["lai"]["calibration"]["variant"]=plan.get("variant", "main")
            result["denoise_calibration_replicate"], result["denoise_calibration_summary"] = run_calibration(
                simulation_params,identity or {},calibration_dir,mode=evaluation["calibration"],
                report=lambda stage, detail, **counts: emit(progress,"M7",stage,detail,**counts))
            details["denoise_calibration_mode"]=evaluation["calibration"]
        from src.M7.scr_accept_route1 import audit_annual, audit_curve, four_year_support
        if not params.get("q3_vertical"):
            details["four_year_support"] = four_year_support(exposures, blocks, events, risk)
        details["analysis_scheme"] = matrix.get("variant_labels", {}).get(plan.get("variant"), {}).get("label", exposure_version)
        if params.get("q3_vertical"):
            details["analysis_scheme"] = "Q3 根区恢复与深层土壤水响应"
        details["model_status"] = {row["analysis_id"]: row["inference_level"] for row in result["model_fit_manifest"]}
        emit(progress, "M7", "模型诊断与匹配")
        from src.M7.scr_model_diagnostics import model_diagnostics
        result["model_diagnostics"] = model_diagnostics(result["model_fit_manifest"], result["model_result"], params)
        from src.M7.scr_psm_contrasts import psm_analysis
        if params.get("q3_vertical"):
            psm_tables = {name: [] for name in ("psm_pairs", "psm_balance", "psm_contrast")}
            details["psm"] = {"status": "not_applicable_to_vertical_q3"}
        else:
            psm_tables, details["psm"] = psm_analysis(events, exposures, blocks, params)
        result.update(psm_tables)
        for name in SENSITIVITY_TABLES.values():
            result[name] = []
        registered = matrix.get("m7_model_sensitivities", [])
        if any(v not in registered for v in settings["model_sensitivities"]):
            raise ValueError("M7模型敏感性缺少规范矩阵登记。")

        def fit_model_sensitivity(version, followup, horizon=None):
            alternate_blocks, diagnostic_blocks = blocks, superblocks
            if version in params["sensitivity"]["block_km"]:
                from src.M7.scr_block_sensitivity import fixed_blocks
                grid = read("grid_manifest")
                if fixed_blocks(grid, study_bbox, params["block"]["km"], params) != blocks:
                    raise ValueError("M7空间投影与M2冻结块标签不一致。")
                alternate_blocks = fixed_blocks(grid, study_bbox, params["sensitivity"]["block_km"][version], params)
                diagnostic_blocks = {}
            outputs = fit_sensitivity(version, events, exposures, followup, alternate_blocks, diagnostic_blocks,
                params, identity or {}, horizon=horizon,
                report=lambda stage, detail, **counts: emit(progress, "M7", stage, f"{version} · {detail}", **counts))
            for name, rows in outputs.items():
                result[name].extend(rows)

        emit(progress, "M7", "敏感性与分支补充")
        for version in settings["model_sensitivities"]:
            if version not in horizons and version not in settings["q1_censor_sensitivities"]:
                fit_model_sensitivity(version, risk)
        result["fz_grid_year"],result["fz_spatial"],result["dfai_distribution"]=[],[],[]
        details["branch_supplements"]={"status":"missing_branch_inputs"}
        if any(v not in matrix.get("m7_supplements",[]) for v in settings["supplements"]):
            raise ValueError("M7补充分析缺少规范矩阵登记。")
        if {"event_branch","event_recovery_trajectory"} <= tables.keys():
            from src.M7.scr_branch_supplements import branch_supplements
            supplement,branch_audit=branch_supplements(events,exposures,read("event_branch"),
                read("event_recovery_trajectory",["episode_id","t_abs","active_flag"]),blocks,superblocks,params,identity or {},
                report=lambda stage,detail,**counts: emit(progress,"M7",stage,f"FZ补充 · {detail}",**counts))
            for name,rows in supplement.items():result[name].extend(rows)
            details["branch_supplements"]={"status":"computed",**branch_audit}
        emit(progress, "M7", "恢复风险及随访窗")
        result["q1_recovery_risk"], details["q1_recovery_risk"] = recovery_time_baseline(
            risk, events, blocks, settings["recovery_risk_h"], settings["recovery_time_df"], params["infer"],
            params=params, superblocks=superblocks,
            report=lambda stage, detail, **counts: emit(progress, "M7", stage, detail, **counts))
        result["q1_recovery_risk_sensitivity"] = []
        result["q1_curve_uncertainty"] = [dict(row,version="main",H=settings["recovery_risk_h"])
            for row in details["q1_recovery_risk"].pop("uncertainty_rows",[])]
        details["q1_recovery_risk_sensitivity"] = {}
        result["q1_censor_audit"] = censor_audit(risk, events, "main", settings["recovery_risk_h"], params)
        details["q1_risk_check"] = {"main": audit_curve(risk, result["q1_recovery_risk"], expected["main"])}
        curve_horizons = dict(horizons)
        for version in settings["q1_censor_sensitivities"]:
            sensitivity_risk[version] = followup_subset(risk, version)
            curve_horizons[version] = settings["recovery_risk_h"]
        for version, horizon in curve_horizons.items():
            followup = sensitivity_risk.pop(version)
            if version in settings["model_sensitivities"]:
                fit_model_sensitivity(version, followup, horizon)
            result["q1_censor_audit"].extend(censor_audit(followup, events, version, horizon, params))
            curve, support = recovery_time_baseline(
                followup, events, blocks,
                horizon, settings["recovery_time_df"], params["infer"], params=params, superblocks=superblocks,
                report=lambda stage, detail, **counts: emit(progress, "M7", stage, detail, **counts))
            details["q1_risk_check"][version] = audit_curve(followup, curve, expected[version])
            result["q1_recovery_risk_sensitivity"].extend(
                dict(row, version=version, H=horizon) for row in curve)
            details["q1_recovery_risk_sensitivity"][version] = support
            result["q1_curve_uncertainty"].extend(dict(row,version=version,H=horizon)
                for row in support.pop("uncertainty_rows",[]))
        emit(progress, "M7", "年度汇总与趋势")
        result["q1_annual"], result["q2_annual"] = summarize(events, params)
        result["e1a_grid_year"],result["e1a_frequency_model"] = [],[]
        details["e1a"] = {"status":"missing_grid_mask"}
        if "grid_mask" in tables:
            from src.M7.scr_e1a_frequency import count_grid_years, fit_frequency
            emit(progress,"M7","构建E1a分母","保留零事件年，核对完整活跃窗及降水阈值")
            batches=pq.ParquetFile(tables["grid_pentad"]).iter_batches(columns=["grid_id","year","active_flag",
                "active_window_length_L","smp","p_mm","p95_usable"])
            result["e1a_grid_year"]=count_grid_years(batches,read("grid_mask"),events,blocks,params,
                report=lambda stage,detail,**counts: emit(progress,"M7",stage,detail,**counts))
            result["e1a_frequency_model"],details["e1a"]=fit_frequency(result["e1a_grid_year"],superblocks,params,
                report=lambda stage,detail,**counts: emit(progress,"M7",stage,detail,**counts))
        result["q1_annual_companions"], result["q1_companion_trend"] = [], []
        details["q1_companions"] = "missing_grid_mask"
        if "grid_mask" in tables:
            batches = pq.ParquetFile(tables["grid_pentad"]).iter_batches(columns=["grid_id", "year", "active_flag",
                "active_window_length_L", "phenology_fallback", "smp", "p_mm"])
            result["q1_annual_companions"] = annual_companions(batches, read("grid_mask"), events, params)
            result["q1_companion_trend"] = trend_estimates(result["q1_annual_companions"], params,
                metrics=("mean_active_pentads", "n_a", "phenology_fallback_rate", "smp_completeness", "precip_completeness"))
            details["q1_companions"] = "passed"
        result["q2_lag_result"] = summarize_lags(events)
        lag_intervals(events, result["q2_lag_result"], blocks, superblocks, params)
        result["trend_estimate"] = trend_estimates(result["q1_annual"], params)
        audit_annual(events, result["q1_annual"], result["trend_estimate"], params)
        result["trend_estimate_sensitivity"] = [
            dict(row, min_valid_years=minimum)
            for minimum in params["trend"]["sensitivity_min_valid_years"]
            for row in trend_estimates(result["q1_annual"], params, minimum_years=minimum)
        ]
        from src.M7.scr_accept_route1 import model_publication
        model_publication(result["model_fit_manifest"], result["model_result"], result["model_marginal"])
        model_publication(result["sensitivity_model_manifest"], result["sensitivity_model_result"],
                          result["sensitivity_model_marginal"])
        details["model_publication_check"] = "passed"
        details["q1_trend_status"] = {row["metric"]: row["status"] for row in result["trend_estimate"]}
        details["sensitivity_model_status"] = {
            f"{row['sensitivity']}:{row['analysis_id']}": row["inference_level"]
            for row in result["sensitivity_model_manifest"]}
        details["ipcw_applicability"] = [dict(version=row["version"], H=row["H"], status=row["ipcw_status"],
                                              n_missing=row["n_missing"])
                                          for row in result["q1_censor_audit"] if row["domain"] == "all"]
        details["firth_applicability"] = {
            row["analysis_id"]: ("requires_conditional_implementation" if row.get("separation_flag")
                else "not_required_for_fitted_model" if row.get("convergence_status") == "fitted"
                else "requires_failure_diagnosis_before_firth")
            for row in result["model_fit_manifest"] if row["model_family"] == "logit"}
    elif module == "M8":
        from src.M8.scr_extend_vertical import extend_vertical
        events = read("event_master")
        columns = ["deep_smp", "p_mm", "pet_loss_mm", "runoff_surface_mm", "year", "pentad"]
        emit(progress, module, "计算双起点随访、降水水量与分层结果")
        result = extend_vertical(read("event_vertical_cohort"), event_pentads(events, columns), params)
        details["analysis_role"] = "观察性扩展"
    elif module == "M9":
        main = read("event_master")
        vertical = bool(params.get("q3_vertical"))
        if vertical:
            from src.M7.scr_vertical_estimates import estimate_vertical
            from src.M9.scr_recovery_checks import same_anchor, agreement
            result["product_checks"] = []
            result["q3_product_pairs"] = []
            result["q3_native_grid"] = []
            result["q3_anchor_sensitivity"] = []
            result["q3_chirps_day_sensitivity"] = []
            result["q3_chirps_spatial_sensitivity"] = []
            details["anchor_sensitivity"] = "missing_inputs"
            details["chirps_day_sensitivity"] = "missing_inputs"
            details["chirps_spatial_sensitivity"] = "missing_inputs"
            reference_cohort = read("event_vertical_cohort")
            rain_cohorts = {}
            from src.M9.scr_paired_vertical import paired_estimates
            result["q3_cross_product"] = [dict(row, product_combo=plan["product_combo"])
                                          for row in read("q3_vertical_estimates")]
            details["vertical_missing_inputs"] = []
        result["cross_product_event_match"] = []
        result["cross_product_match_summary"] = []
        result["cross_product_match_sensitivity"] = []
        emit(progress, "M9", "登记待评估规格")
        result["spec_manifest"] = [dict(estimand=estimand, specification=variant, status="pending")
                                   for estimand, definition in matrix["estimands"].items()
                                   if not vertical or not estimand.startswith("lai_")
                                   for variant in definition["specifications"]]
        missing = []
        native_by_grid = defaultdict(set)
        if "gldas_native_overlap" in tables:
            for overlap in read("gldas_native_overlap", columns=["grid_id", "native_gldas_grid_id"]):
                native_by_grid[overlap["grid_id"]].add(overlap["native_gldas_grid_id"])
        emit(progress, "M9", "跨产品事件匹配")

        def product_pentads(name, events, columns):
            """仅排序有事件的格点，迭代完成后释放该产品的候表。"""
            grid_ids = sorted({event["grid_id"] for event in events})
            if not grid_ids:
                return
            order = ["grid_version", "grid_id", "support_id", "t_abs"]
            source = pq.read_table(supplements[name] if name in supplements else tables[name], columns=[*order, *columns],
                                   filters=[("grid_id", "in", grid_ids)])
            source = source.sort_by([(field, "ascending") for field in order])
            for batch in source.to_batches(max_chunksize=8192):
                yield from batch.to_pylist()

        for combo in params["products"]["combinations"]:
            if combo == params["products"]["main"]:
                continue
            name = f"event_master_{combo}"
            replaced_rain = False
            if vertical and combo.split("__")[0] == plan["product_combo"].split("__")[0]:
                rain_table = f"precip_pentad_{combo}"
                if rain_table in supplements:
                    from src.M9.scr_replace_precipitation import replace_precipitation
                    rows = product_pentads(rain_table, main, ["year", "pentad", "p_mm"])
                    cohort = replace_precipitation(main, reference_cohort, rows, params)
                    rain_cohorts[combo] = cohort
                    offsets = params["robustness"].get("chirps_day_offsets", [])
                    offset_names = {offset: f"precip_pentad_chirps_day_{'minus' if offset < 0 else 'plus'}_{abs(offset)}"
                                    for offset in offsets}
                    if combo.endswith("__chirps20") and offsets and all(name in tables for name in offset_names.values()):
                        from src.M9.scr_chirps_day_sensitivity import chirps_day_sensitivity
                        cohorts = {0: cohort}
                        for offset, source in offset_names.items():
                            shifted = product_pentads(source, main, ["year", "pentad", "p_mm"])
                            cohorts[offset] = replace_precipitation(main, reference_cohort, shifted, params)
                        result["q3_chirps_day_sensitivity"].extend(chirps_day_sensitivity(cohorts, params))
                        details["chirps_day_sensitivity"] = "computed"
                    max_source = "precip_pentad_chirps_max_pixel"
                    if combo.endswith("__chirps20") and max_source in tables:
                        from src.M9.scr_chirps_day_sensitivity import chirps_day_sensitivity
                        max_rows = product_pentads(max_source, main, ["year", "pentad", "p_mm"])
                        maximum = replace_precipitation(main, reference_cohort, max_rows, params)
                        for row in chirps_day_sensitivity({0: cohort, 1: maximum}, params):
                            offset = row.pop("day_offset")
                            result["q3_chirps_spatial_sensitivity"].append(
                                dict(row, spatial_method="area_mean" if offset == 0 else "max_pixel"))
                        details["chirps_spatial_sensitivity"] = "computed"
                    result["q3_cross_product"].extend(dict(row, product_combo=combo) for row in
                        estimate_vertical(cohort, params, two_way_wild=True) if row["estimand"] == "early_extreme_storage_difference")
                    result["q3_product_pairs"].extend(paired_estimates(reference_cohort, cohort, plan["product_combo"], combo, params))
                    matched = [r for r in cohort if r["risk_eligible"] and r["rain_support_matched"]]
                    estimate = result["q3_cross_product"][-1]
                    estimate.update(n_matched_grid=len({r["grid_id"] for r in matched}),
                                    n_matched_event=len(matched),
                                    n_known_exposure=sum(r["early_extreme"] is not None for r in matched))
                    estimate["support_status"] = (
                        "no_matching_grid" if not matched else
                        "no_known_exposure" if not estimate["n_known_exposure"] else
                        "no_complete_contrast" if not estimate["n_exposed"] or not estimate["n_unexposed"] else
                        estimate["interval_method"])
                    details.setdefault("vertical_rain_support", {})[combo] = dict(
                        n_matched_grid=len({r["grid_id"] for r in matched}), n_matched_event=len(matched),
                        n_known=sum(r["early_extreme"] is not None for r in matched),
                        n_exposed=estimate["n_exposed"], n_unexposed=estimate["n_unexposed"],
                        status=estimate["support_status"])
                    replaced_rain = True
                else:
                    details["vertical_missing_inputs"].append(rain_table)
            if name not in supplements:
                if not replaced_rain:
                    missing.append(combo)
                continue
            alternatives = extra(name)
            if any(row["product"] != combo for row in alternatives):
                raise ValueError(f"替代事件表的产品标识不符：{combo}")
            if vertical and combo.split("__")[0] != plan["product_combo"].split("__")[0]:
                cohort_name = f"event_vertical_cohort_{combo}"
                pentad_name, grid_name = f"grid_pentad_{combo}", f"grid_manifest_{combo}"
                cohort = None
                if pentad_name in supplements and grid_name in supplements:
                    from src.M9.scr_product_cohort import product_cohort
                    rows = product_pentads(pentad_name, alternatives, ["product_combo", "deep_smp",
                                          "sm_deep_mm", "p_mm", "p95_mm", "p95_usable"])
                    cohort = product_cohort(alternatives, rows, extra(grid_name), params, combo)
                elif cohort_name in supplements:
                    cohort = extra(cohort_name)
                if cohort is not None:
                    keys = {row["episode_id"] for row in cohort}
                    if len(keys) != len(cohort) or keys != {row["episode_id"] for row in alternatives}:
                        raise ValueError(f"替代产品的深层队列与事件库不一致：{combo}")
                    source_grids = set().union(*(native_by_grid.get(row["grid_id"], set()) for row in cohort))
                    result["q3_cross_product"].extend(dict(row, product_combo=combo,
                                                          n_native_grid=len(source_grids) if native_by_grid else None)
                                                      for row in estimate_vertical(cohort, params, two_way_wild=True))
                else:
                    details["vertical_missing_inputs"].append(cohort_name)
            common_keys = {(row["grid_version"], row["support_id"]) for row in main}
            alt_keys = {(row["grid_version"], row["support_id"]) for row in alternatives}
            if len(common_keys | alt_keys) > 1:
                if vertical:
                    details.setdefault("matching_support_differs", []).append(combo)
                    continue
                raise ValueError(f"事件匹配需要相同网格与空间支撑：{combo}")
            matches = match_grid_events(main, alternatives, params["robustness"]["match_tolerance"])
            if vertical and combo == "gldas21__gldas21" and pentad_name in supplements:
                emit(progress, module, "核查同网格同最低候深层解除")
                result["product_checks"].append(same_anchor(matches, main, alternatives, reference_cohort,
                                                           product_pentads, pentad_name, params))
            if (vertical and combo == "gldas21__gldas21"
                    and "precip_pentad_era5land__chirps20" in supplements):
                from src.M9.scr_anchor_sensitivity import anchor_sensitivity
                from src.M9.scr_replace_precipitation import replace_precipitation
                alt_by_id = {row["episode_id"]: row for row in alternatives}
                main_by_id = {row["episode_id"]: row for row in main}
                anchor_events = {
                    "era5land": [main_by_id[row["main_episode_id"]] for row in matches],
                    "gldas21": [dict(main_by_id[row["main_episode_id"]],
                                     t_min=alt_by_id[row["alt_episode_id"]]["t_min"]) for row in matches],
                }
                classifications = {}
                for anchor, events in anchor_events.items():
                    for product, source in (("era5land", "grid_pentad"),
                                            ("chirps20", "precip_pentad_era5land__chirps20")):
                        rows = product_pentads(source, events, ["year", "pentad", "p_mm"])
                        classifications[anchor, product] = replace_precipitation(
                            events, reference_cohort, rows, params)
                result["q3_anchor_sensitivity"].extend(
                    anchor_sensitivity(matches, reference_cohort, classifications, params))
                details["anchor_sensitivity"] = "computed" if matches else "no_matched_events"
            if vertical and combo.split("__")[0] != plan["product_combo"].split("__")[0] and cohort is not None:
                pairs = {r["main_episode_id"]:r["alt_episode_id"] for r in matches}
                result["q3_product_pairs"].extend(paired_estimates(reference_cohort, cohort, plan["product_combo"],
                                                                   combo, params, pairs))
            n, a, b = len(matches), len(main), len(alternatives)
            result["cross_product_match_summary"].append(dict(
                product_combo=combo, n_main=a, n_alt=b, n_match=n,
                main_hit=n/a if a else None, alt_hit=n/b if b else None,
                jaccard=n/(a+b-n) if a+b-n else None))
            result["cross_product_event_match"].extend(dict(row, product_combo=combo) for row in matches)
            base_pairs = {(r["main_episode_id"], r["alt_episode_id"]) for r in matches}
            for tolerance in params["robustness"].get("match_tolerance_sensitivity", []):
                sensitivity = match_grid_events(main, alternatives, tolerance)
                sensitivity_pairs = {(r["main_episode_id"], r["alt_episode_id"]) for r in sensitivity}
                count = len(sensitivity)
                result["cross_product_match_sensitivity"].append(dict(
                    product_combo=combo, tolerance=tolerance, n_main=a, n_alt=b, n_match=count,
                    n_retained=len(base_pairs & sensitivity_pairs), n_new=len(sensitivity_pairs - base_pairs),
                    n_removed=len(base_pairs - sensitivity_pairs), main_hit=count/a if a else None,
                    alt_hit=count/b if b else None, jaccard=count/(a+b-count) if a+b-count else None))
                if vertical and combo.split("__")[0] != plan["product_combo"].split("__")[0] and cohort is not None:
                    pair_map = {r["main_episode_id"]: r["alt_episode_id"] for r in sensitivity}
                    result["q3_product_pairs"].extend(
                        dict(row, sample=f"matched_events_tolerance_{tolerance}")
                        for row in paired_estimates(reference_cohort, cohort, plan["product_combo"], combo,
                                                    params, pair_map))
        if vertical and {"era5land__chirps20", "era5land__cmfd2"} <= rain_cohorts.keys():
            from math import isfinite
            fields = ("early_extreme", "storage_change_mm", "early_p_mm", "window_p_mm",
                      "prior_precip_mm", "deep_smp_min", "season_sin", "season_cos", "smp_min", "year")
            cohorts = [reference_cohort, rain_cohorts["era5land__chirps20"], rain_cohorts["era5land__cmfd2"]]
            eligible = [{r["episode_id"] for r in cohort if r["risk_eligible"]
                         and all(r.get(k) is not None and isfinite(r[k]) for k in fields)} for cohort in cohorts]
            common = set.intersection(*eligible)
            subset = [[r for r in cohort if r["episode_id"] in common] for cohort in cohorts]
            result["product_checks"].extend(agreement(subset, params))
            for index, combo in enumerate(("era5land__chirps20", "era5land__cmfd2"), start=1):
                sides = (0, 1) if index == 1 else (1,)
                for row in paired_estimates(subset[0], subset[index], plan["product_combo"], combo, params,
                                            sides=sides, three_source=True):
                    result["q3_product_pairs"].append(dict(row, comparison="three_rain_products",
                                                           sample="three_source_common"))
            details["three_rain_products"] = {"status": "computed", "n_common": len(common)}
        elif vertical:
            details["three_rain_products"] = {"status": "missing_inputs"}
        details["missing"] = missing
        if vertical:
            native_names = ("event_master_gldas_native_025", "grid_pentad_gldas_native_025",
                            "grid_manifest_gldas_native_025")
            if all(name in supplements for name in native_names):
                from src.M9.scr_product_cohort import product_cohort
                native_events = extra(native_names[0])
                native_rows = product_pentads(native_names[1], native_events, ["product_combo",
                    "deep_smp", "sm_deep_mm", "p_mm", "p95_mm", "p95_usable"])
                native_cohort = product_cohort(native_events, native_rows, extra(native_names[2]), params,
                                                "gldas21__gldas21")
                for row in estimate_vertical(native_cohort, params, two_way_wild=True):
                    result["q3_native_grid"].append(dict(row, grid_version=params["products"]["native_grid"],
                        product_combo="gldas21__gldas21", soil_product="gldas21", precip_product="gldas21",
                        depth_top_cm=params["deep"]["gldas_depth_cm"][0],
                        depth_bottom_cm=params["deep"]["gldas_depth_cm"][1],
                        n_native_grid=len({r["grid_id"] for r in native_cohort})))
                details["gldas_native_grid"] = "computed"
            else:
                details["gldas_native_grid"] = "missing_inputs"
                details["vertical_missing_inputs"].extend(name for name in native_names if name not in supplements)
            for row in result["q3_cross_product"]:
                soil, rain = row["product_combo"].split("__")
                bottom = params["deep"]["era5_depth_cm" if soil == "era5land" else "gldas_depth_cm"]
                row.update(soil_product=soil, precip_product=rain, depth_top_cm=bottom[0], depth_bottom_cm=bottom[1])
    if module in ("M7", "M8", "M9"):
        from .accept_downstream import assess
        status = assess(module, result, details, params)
    return result, status, details


def arrow_table(name, rows, definition, schema=None):
    """依登记字段顺序转换并检查当前批次的主键。"""
    import pyarrow as pa

    columns = definition["columns"]
    primary = definition.get("primary_key", [])
    if primary:
        keys = [tuple(row.get(name) for name in primary) for row in rows]
        if any(None in key for key in keys) or len(set(keys)) != len(keys):
            raise ValueError(f"主键缺失或重复：{name}")
    return pa.table({column: [row.get(column) for row in rows] for column in columns}, schema=schema)


def write_table(path, rows, definition):
    """依登记字段顺序写表，校验主键，空表保留字段。"""
    import pyarrow.parquet as pq

    pq.write_table(arrow_table(path.stem, rows, definition), path)


def write_climatology(stage, path, support, params, combo, definitions, progress=None):
    """按完整格点时间序列计算 M3，逐批写入三张大表。"""
    from contextlib import ExitStack
    from itertools import groupby, islice

    import pyarrow as pa
    import pyarrow.parquet as pq
    from src.M3.scr_build_climatology import build_climatology

    names = ("grid_climatology", "grid_pentad", "grid_active_pentad")
    passthrough = set(definitions["grid_pentad"]["columns"])
    source_fields = pq.ParquetFile(path).schema_arrow
    columns = [field.name for field in source_fields if field.name in passthrough]
    emit(progress, "M3", "读取气候态输入", operation="读取", path=path)
    source = pq.read_table(path, columns=columns).sort_by([("grid_id", "ascending"), ("t_abs", "ascending")])
    types = {field.name: field.type for field in source.schema}
    for data_type, fields in (
        (pa.string(), "product_code product_combo soil_product precip_product clim_version phenology_mode "
                      "land_cover climatology_qc_status"),
        (pa.int64(), "clim_start_year clim_end_year sm_n balance_n p_n p_nonzero_n sm_rank_n p95_n "
                     "balance_rank_n deep_rank_n active_window_length_L"),
        (pa.float64(), "p_zero_fraction p95_mm smp deep_smp sm_l1_smp sm_l2_smp sm_l3_smp balance_p w"),
        (pa.bool_(), "p95_usable active_flag phenology_fallback"),
    ):
        types.update(dict.fromkeys(fields.split(), data_type))
    schemas = [pa.schema([(column, types.get(column, pa.null()))
                          for column in definitions[name]["columns"]]) for name in names]
    rows = (row for batch in source.to_batches(max_chunksize=8192) for row in batch.to_pylist())
    groups = (list(group) for key, group in groupby(rows, key=lambda row: row["grid_id"])
              if key in support and support[key]["mask_include"])
    with ExitStack() as stack:
        writers = [stack.enter_context(pq.ParquetWriter(stage / f"{name}.parquet", schema))
                   for name, schema in zip(names, schemas)]
        done = 0
        total = sum(1 for key in source["grid_id"].unique().to_pylist()
                    if key in support and support[key]["mask_include"])
        emit(progress, "M3", "气候态归并", total=total, unit="格点")
        while batch := list(islice(groups, 16)):
            outputs = build_climatology((row for group in batch for row in group), support, params, combo)
            for name, result, schema, writer in zip(names, outputs, schemas, writers):
                writer.write_table(arrow_table(name, result, definitions[name], schema))
            done += len(batch)
            emit(progress, "M3", "气候态归并", done=done, total=total, unit="格点")


def run_downstream(root, plan, config_path, params, load_config, progress):
    """串联既有 M1/M2 和下游模块，支持冻结交接复用。"""
    from src.M1.scr_audit_era5land import digest

    if plan["product_combo"] != params["products"]["main"] or plan["variant"] not in {"main", "fixed_season", "lai_four_of_five"}:
        raise ValueError("当前下游编排仅接受 ERA5-Land 与主规范、LAI四年有效或固定季节方案。")
    from .inherit_upstream import load_inheritance
    inheritance = load_inheritance(root, plan, config_path, params, digest)
    revision = None
    if not inheritance and plan["resume"] and "M5" in plan["modules"]:
        from .resume_m5 import load_m5_revision

        revision = load_m5_revision(root, plan, config_path, params, load_config, digest)
    if inheritance:
        record, identity, output, logs, study_bbox = inheritance["context"]
        upstream = {"run_id": record["run_id"],
                    "module_status": {key: value["status"] for key, value in inheritance["receipts"].items()},
                    "m1_reports": str(root / params["output"]["outputs"] / inheritance["manifest"]["source_alias"] / "reports")}
        for module in ("M0", *inheritance["receipts"]):
            emit(progress, module, "已校验只读继承", state="reused")
    elif revision:
        record, identity, output, logs, study_bbox = revision["context"]
        upstream = {"run_id": record["run_id"], "module_status": {"M1": "passed", "M2": "passed"},
                    "m1_reports": str(output / "reports")}
        for module in ("M0", "M1", "M2"):
            emit(progress, module, "已核验冻结交接", state="reused")
    else:
        upstream = run_era5land(root, {**plan, "modules": ["M0", "M1", "M2"]},
                                config_path, params, load_config, progress)
    statuses = upstream["module_status"]
    if statuses.get("M2") != "passed":
        return {**upstream, **plan, "run_id": upstream["run_id"], "module_status": statuses}
    if not revision and not inheritance:
        record, identity, output, logs, study_bbox = frozen_context(root, plan, config_path, params, digest)
    plan={**plan,"method_lock_audit":record.get("method_lock_audit")}
    schema = load_config(root / "config/schema_registry.yaml")["tables"]
    matrix = load_config(root / "config/specification_matrix.yaml")
    frozen = (root / params["output"]["frozen"]).resolve()
    if frozen != root / "data/frozen":
        raise ValueError("冻结路径超出登记范围。")
    destination = frozen / "downstream" / plan["run_alias"]
    registration = root / params["downstream"]["supplement_manifest"]
    tables = {}

    def item(path):
        return {"path": path.relative_to(root).as_posix(), "sha256": digest(path)}

    def index_outputs(receipt):
        for entry in receipt["output_files"]:
            path = verify_file(root, entry, digest)
            if path.suffix == ".parquet":
                tables[path.stem] = path

    dag = load_config(root / "workflow/dag.yaml")["modules"]
    route1_reports = {"q1_recovery_risk": "q1_recovery_risk.csv",
                      "route1_year_wild_sensitivity": "route1_year_wild_sensitivity.csv",
                      "model_diagnostics": "model_diagnostics.csv",
                      **{name: f"{name}.csv" for name in ("route1_denoise_comparison", "route1_denoise_sample_summary", "route1_denoise_isolation", "route1_denoise_block_influence",
                          "route1_measurement_sensitivity", "route1_measurement_summary",
                          "denoise_calibration_replicate", "denoise_calibration_summary")},
                      "psm_pairs": "psm_pairs.csv",
                      "psm_balance": "psm_balance.csv",
                      "psm_contrast": "psm_contrast.csv",
                      "sensitivity_model_manifest": "sensitivity_model_manifest.csv",
                      "sensitivity_model_result": "sensitivity_model_result.csv",
                      "sensitivity_model_marginal": "sensitivity_model_marginal.csv",
                      "sensitivity_model_uncertainty": "sensitivity_model_uncertainty.csv",
                      "sensitivity_year_wild": "sensitivity_year_wild.csv",
                      "q1_curve_uncertainty": "q1_curve_uncertainty.csv",
                      "q1_recovery_distribution": "q1_recovery_distribution.csv",
                      "e1a_grid_year": "e1a_grid_year.csv",
                      "e1a_frequency_model": "e1a_frequency_model.csv",
                      "fz_grid_year": "fz_grid_year.csv",
                      "fz_spatial": "fz_spatial.csv",
                      "dfai_distribution": "dfai_distribution.csv",
                      "q1_censor_audit": "q1_censor_audit.csv", "q1_annual_companions": "q1_annual_companions.csv",
                      "q1_companion_trend": "q1_companion_trend.csv",
                      "q1_recovery_risk_sensitivity": "q1_recovery_risk_sensitivity.csv",
                      "trend_estimate": "q1_trend_result.csv", "q2_lag_result": "q2_lag_result.csv",
                      **{name: f"{name}.csv" for name in ("model_fit_manifest", "model_result", "model_marginal",
                                                        "route1_model_uncertainty", "q2_fr_spatial")}}
    if params.get("q3_vertical"):
        route1_reports["recovery_checks"] = "recovery_checks.csv"
        route1_reports["q3_vertical_estimates"] = "q3_vertical_estimates.csv"
        route1_reports["q3_vertical_sample_flow"] = "q3_vertical_sample_flow.csv"
        route1_reports = {name: target for name, target in route1_reports.items()
                          if not name.startswith(("route1_denoise", "route1_measurement", "denoise_calibration", "psm_"))}
    with index_lock(logs / ".downstream.lock"):
        area_evidence = record.get("study_area_audit", {}).get("external_input_sha256", {})
        supplements, evidence = registered_inputs(root, registration, digest,
            vertical=bool(params.get("q3_vertical")),
            study_area=plan.get("study_area", "rectangle"),
            denoise_method=params["lai"].get("denoise", {}).get("method", "none"),
            boundary_sha256=next(iter(area_evidence.values()), None),
            lai_qc_version=params["lai"]["qc_version"], lai_mask_version=params["lai"]["mask_version"],
            validation_enabled=params["lai"].get("denoise_validation", {}).get("enabled",False),
            processing_identity=supplement_processing_identity(params,plan.get("study_area", "rectangle"),
                                                              plan.get("variant", "main"),record["code_hash"]))
        m2_path = logs / "module_io_M2.json"
        index_outputs(json.loads(m2_path.read_bytes()))
        for rain_product in ("chirps20", "cmfd2"):
            rain_name = f"precip_pentad_era5land__{rain_product}"
            if rain_name in tables:
                if rain_name in supplements and supplements[rain_name] != tables[rain_name]:
                    raise ValueError(f"{rain_product} 同时存在本次 M2 和外部交接，禁止不加区分地选择。")
                supplements[rain_name] = tables[rain_name]
        base_inputs = [item(m2_path), *evidence]
        if inheritance:
            base_inputs.append(inheritance["reference"])
            for module, receipt in inheritance["receipts"].items():
                if module not in ("M1", "M2"):
                    index_outputs(receipt)
        if revision:
            revision_start = int(revision["manifest"]["starts_at"][1:])
            revision_path = logs / f"m{revision_start}_code_revision.json"
            revision_content = json_bytes(revision["manifest"])
            if (revision_start == 6 and revision_path.exists()
                    and revision_path.read_bytes() != revision_content):
                checksum = sha256(revision_content).hexdigest()
                revision_path = logs / f"m6_code_revision_{checksum}.json"
            atomic_write(revision_path, revision_content)
            identity = {**identity, "code_revision_sha256": digest(revision_path)}
        downstream = [module for module in plan["modules"][3:]
                      if not inheritance or module not in inheritance["receipts"]]
        for module in downstream:
            started = monotonic()
            emit(progress, module, "核对交接")
            stage_dir = destination / module
            receipt_path = stage_dir / "module_io.json"
            blocked = [key for key in dag[module]["requires"]
                       if statuses.get(key) not in ("passed", "descriptive_only", "exited")]
            if blocked:
                statuses[module] = "conditional_skipped"
                update_status(logs, module, statuses[module])
                atomic_write(logs / f"module_io_{module}.json", json_bytes(dict(
                    run_id=record["run_id"], module_id=module, status="conditional_skipped",
                    details={"blocked_by": blocked}, input_files=[], output_files=[])))
                emit(progress, module, "上游未放行", "、".join(blocked), state="conditional_skipped")
                continue
            inputs = [*base_inputs, *(item(logs / f"module_io_{key}.json" if inheritance and key in inheritance["receipts"]
                                          else destination / key / "module_io.json")
                                      for key in dag[module]["requires"] if key not in ("M0", "M1", "M2"))]
            if revision:
                if int(module[1:]) >= revision_start:
                    inputs.append(item(revision_path))
                elif module == "M5" and revision.get("previous"):
                    inputs.append(revision["previous"])
            reused = receipt_path.exists()
            if revision and int(module[1:]) < revision_start and not reused:
                raise ValueError(f"缺少 {module} 冻结回执，无法接续。")
            receipt = json.loads(receipt_path.read_bytes()) if reused else None
            saved_inputs = {entry["path"]: entry for entry in receipt["input_files"]} if reused else {}

            def native_input(path):
                # 已冻结模块使用原始输入的登记哈希；重算时仍完整核验。
                key = path.relative_to(root).as_posix()
                if reused:
                    if key not in saved_inputs:
                        raise ValueError(f"{module} 原始输入清单已变化，请使用新别名。")
                    return saved_inputs[key]
                return item(path)

            native = {}
            gldas_support = None
            gldas_sources = []
            native_supplements = supplements
            verify_supplement_support(registration, supplements, tables, digest, module,
                strict=(plan.get("study_area", "rectangle") != "rectangle" or
                        params["lai"].get("denoise", {}).get("method", "none") != "none" or
                        params["lai"].get("denoise_validation", {}).get("enabled",False)))
            if module == "M3" and "grid_support" not in supplements:
                from src.M3.scr_prepare_native_support import native_support_sources

                emit(progress, module, "盘点原生输入", "查找地类MCD12Q1和物候MCD12Q2年度瓦片")
                files = native_support_sources(root, params)
                if files:
                    native = {"grid_support": files}
                for done, path in enumerate(files):
                    if not reused:
                        emit(progress, module, "核验前置原始数据", f"计算 {path.name} 的 SHA-256",
                             done=done, total=len(files), unit="文件", operation="校验", path=path)
                    inputs.append(native_input(path))
            if module == "M6":
                from src.M6.scr_prepare_native import native_sources

                if (params["lai"].get("denoise", {}).get("method", "none") != "none" and
                        "vegetation_grid_year" in supplements and
                        not {"lai_denoise_failure", "lai_quality_audit"} <= supplements.keys()):
                    raise ValueError("外部降噪LAI年表缺少逐像元失败审计或格点质量审计，禁止进入M6。")
                missing = {"vegetation_grid_year", "grid_static_covariates"} - supplements.keys()
                if params.get("q3_vertical"):
                    missing.discard("vegetation_grid_year")
                emit(progress, "M6", "盘点原生输入", "查找未由冻结交接提供的原始产品")
                native = native_sources(root, params, missing)
                files = [path for paths in native.values() for path in paths]
                for done, path in enumerate(files):
                    if not reused:
                        emit(progress, "M6", "核验前置原始数据", f"计算 {path.name} 的 SHA-256",
                             done=done, total=len(files), unit="文件", operation="校验", path=path)
                    inputs.append(native_input(path))
                if files and not reused:
                    emit(progress, "M6", "核验前置原始数据", "原始文件哈希已计算",
                         done=len(files), total=len(files), unit="文件")
            if module == "M9" and "grid_pentad_base_gldas21__gldas21" in tables:
                from src.M3.scr_prepare_native_support import native_support_sources
                if any(name in supplements for name in ("event_master_gldas21__gldas21",
                        "event_master_gldas21__chirps20", "event_master_gldas_native_025")):
                    raise ValueError("本次 GLDAS 原生输入与外部 GLDAS 事件交接同时存在，禁止混用。")
                gldas_support = supplements.get("grid_support")
                if gldas_support is None:
                    m3_receipt = json.loads((logs / "module_io_M3.json").read_bytes())
                    candidates = [entry for entry in m3_receipt["output_files"]
                                  if entry["path"].endswith("/grid_support.json")]
                    if len(candidates) != 1:
                        raise ValueError("GLDAS 复算缺少本次主网格冻结支撑记录。")
                    gldas_support = verify_file(root, candidates[0], digest)
                if not any(entry["path"] == gldas_support.relative_to(root).as_posix() for entry in inputs):
                    inputs.append(native_input(gldas_support))
                gldas_sources = native_support_sources(root, params)
                if not gldas_sources:
                    raise ValueError("GLDAS 原生网格复算缺少 MCD12Q1/Q2 支撑文件。")
                for source_index, path in enumerate(gldas_sources):
                    emit(progress, "M9", "准备 GLDAS 原生空间支撑", f"核验 {path.name}",
                         done=source_index, total=len(gldas_sources), unit="文件", operation="校验", path=path)
                    inputs.append(native_input(path))
            if reused:
                if module=="M6" and plan.get("study_area")=="loess_plateau" and plan.get("method_lock_audit"):
                    from src.M6.scr_method_lock import verify_reuse_provenance
                    inputs.extend(verify_reuse_provenance(root,params["lai"]["method_lock"],params,
                        receipt.get("details",{}).get("lai_validation_reuse"),inputs))
                if receipt["run_id"] != record["run_id"] or receipt["input_files"] != inputs:
                    raise ValueError(f"{module} 输入已变化，请使用新别名。")
                index_outputs(receipt)
            else:
                if stage_dir.exists():
                    raise ValueError(f"{module} 目录已存在且缺少冻结回执。")
                destination.mkdir(parents=True, exist_ok=True)
                try:
                    with TemporaryDirectory(dir=destination, prefix=".stage-") as tmp:
                        stage = Path(tmp) / module
                        stage.mkdir()
                        if (module == "M6" and "vegetation_grid_year" in supplements and
                                params["lai"].get("denoise", {}).get("method", "none") != "none"):
                            from shutil import copyfile
                            validate_external_lai_failures(supplements["lai_denoise_failure"],params,
                                schema["lai_denoise_failure"],tables["grid_manifest"],
                                annual_path=supplements["vegetation_grid_year"],quality_path=supplements["lai_quality_audit"])
                            copyfile(supplements["lai_denoise_failure"], stage / "lai_denoise_failure.parquet")
                        if native and module == "M3":
                            from csv import DictReader
                            import pyarrow.parquet as pq
                            from src.M3.scr_prepare_native_support import prepare_native_support

                            bbox = study_bbox
                            rows, audit = prepare_native_support(native["grid_support"],
                                pq.read_table(tables["grid_manifest"]).to_pylist(), params, bbox,
                                lambda stage, detail, **counts: emit(progress, module, stage, detail, **counts))
                            target = stage / "grid_support.json"
                            atomic_write(target, json_bytes(rows))
                            atomic_write(stage / "grid_support_audit.json", json_bytes(audit))
                            native_supplements = {**supplements, "grid_support": target}
                        if native and module == "M6":
                            emit(progress, module, "准备原生输入")
                            from src.M6.scr_prepare_native import prepare_native_inputs

                            bbox = study_bbox
                            native_supplements = dict(supplements)
                            capture = params["lai"].get("denoise_evaluation", {}).get("measurement_perturbation",False)
                            if capture and ("vegetation_grid_year" not in native or
                                            not params["lai"].get("denoise_validation", {}).get("enabled",False)):
                                raise ValueError("测量扰动须由原生LAI生成完整栈，并启用降噪验证。")
                            from .runtime import terrain_thread_limit
                            terrain_threads = terrain_thread_limit(plan["runtime"])
                            emit(progress, "M6", "准备原生输入", f"地形计算使用 {terrain_threads} 个线程")
                            prepared = prepare_native_inputs(native, tables, params, bbox,
                                lambda stage, detail, **counts: emit(progress, "M6", stage, detail, **counts),
                                workers=terrain_threads,
                                native_stack_path=stage / "lai_native_stacks.parquet" if capture else None,
                                native_failure_path=(stage / "lai_denoise_failure.parquet" if
                                    "vegetation_grid_year" in native else None))
                            for done, (name, rows) in enumerate(prepared.items()):
                                emit(progress, "M6", "写入原生输入表", f"{name}.parquet · {len(rows)} 行",
                                     done=done, total=len(prepared), unit="表", operation="写入", path=stage / f"{name}.parquet")
                                target = stage / f"{name}.parquet"
                                write_table(target, rows, schema[name])
                                native_supplements[name] = target
                        if module == "M9" and gldas_sources:
                            from .run_gldas_downstream import prepare_gldas_handoffs
                            native_supplements = {**native_supplements, **prepare_gldas_handoffs(
                                stage, tables, gldas_support, gldas_sources, params, plan, matrix, schema,
                                study_bbox, progress)}
                        emit(progress, module, "执行计算")
                        result, status, details = compute_module(module, tables, native_supplements, params, plan, matrix,
                                                                 stage=stage, schema=schema, progress=progress,
                                                                 identity=identity, study_bbox=study_bbox,
                                                                 calibration_dir=logs / "M7" / "denoise_calibration",project_root=root)
                        if module=="M6" and details.get("lai_validation_reuse"):
                            from src.M6.scr_method_lock import verify_reuse_provenance
                            inputs.extend(verify_reuse_provenance(root,params["lai"]["method_lock"],params,
                                details["lai_validation_reuse"],inputs))
                        emit(progress, module, "写入产物", operation="写入", path=stage)
                        for name, rows in result.items():
                            if name in native:
                                continue
                            emit(progress, module, "写入产物", operation="写入", path=stage / f"{name}.parquet")
                            definition = schema["event_master" if name == "event_master_base" else name]
                            if name == "event_master_base":
                                definition = {**definition, "columns": [column for column in definition["columns"]
                                                                       if column != "route1_FR_eligible"]}
                            write_table(stage / f"{name}.parquet", rows, definition)
                        if module == "M6":
                            for name in ("lai_exposure_loss_stratum","lai_denoise_gate"):
                                if name in result:
                                    atomic_write(stage / f"{name}.csv",csv_bytes(schema[name]["columns"],result[name]))
                        if module == "M7":
                            from src.M7.scr_accept_route1 import model_report
                            atomic_write(stage / "m7_acceptance.md", model_report(result, details).encode("utf-8"))
                            for name, filename in route1_reports.items():
                                atomic_write(stage / filename, csv_bytes(schema[name]["columns"], result[name]))
                        if module == "M8":
                            for name, rows in result.items():
                                atomic_write(stage / f"{name}.csv", csv_bytes(schema[name]["columns"], ({k:r.get(k) for k in schema[name]["columns"]} for r in rows)))
                        if module == "M9" and "q3_cross_product" in result:
                            atomic_write(stage / "q3_chirps_spatial_sensitivity.csv", csv_bytes(
                                schema["q3_chirps_spatial_sensitivity"]["columns"], result["q3_chirps_spatial_sensitivity"]))
                            atomic_write(stage / "q3_chirps_day_sensitivity.csv", csv_bytes(
                                schema["q3_chirps_day_sensitivity"]["columns"], result["q3_chirps_day_sensitivity"]))
                            atomic_write(stage / "q3_anchor_sensitivity.csv", csv_bytes(
                                schema["q3_anchor_sensitivity"]["columns"], result["q3_anchor_sensitivity"]))
                            atomic_write(stage / "cross_product_match_sensitivity.csv", csv_bytes(
                                schema["cross_product_match_sensitivity"]["columns"], result["cross_product_match_sensitivity"]))
                            atomic_write(stage / "product_checks.csv", csv_bytes(
                                schema["product_checks"]["columns"], result["product_checks"]))
                            atomic_write(stage / "q3_product_pairs.csv", csv_bytes(schema["q3_product_pairs"]["columns"], result["q3_product_pairs"]))
                            atomic_write(stage / "q3_cross_product.csv",
                                         csv_bytes(schema["q3_cross_product"]["columns"], result["q3_cross_product"]))
                            atomic_write(stage / "q3_native_grid.csv",
                                         csv_bytes(schema["q3_native_grid"]["columns"], result["q3_native_grid"]))
                        if "sample_flow" in result:
                            atomic_write(stage / "sample_flow.csv",
                                         csv_bytes(schema["sample_flow"]["columns"], result["sample_flow"]))
                        atomic_write(stage / "run.json", json_bytes({**identity, "module": module, "status": status}))
                        emit(progress, module, "核验输入输出哈希")
                        outputs = [{"path": (stage_dir / path.relative_to(stage)).relative_to(root).as_posix(),
                                    "sha256": digest(path)}
                                   for path in sorted(stage.rglob("*")) if path.is_file()]
                        for entry in inputs:
                            verify_file(root, entry, digest)
                        if module in {"M6","M7"}:
                            from src.M6.scr_method_lock import resolve_rectangle_method_lock
                            if resolve_rectangle_method_lock(root,plan,params,record["code_hash"])!=record.get("method_lock_audit"):
                                raise ValueError("发布前主评价方法证据发生变化。")
                        receipt = dict(run_id=record["run_id"], module_id=module, status=status, details=details,
                                       input_files=inputs, output_files=outputs)
                        atomic_write(stage / receipt_path.name, json_bytes(receipt))
                        emit(progress, module, "发布冻结交接", operation="发布", path=stage_dir)
                        stage.rename(stage_dir)
                    index_outputs(receipt)
                except Exception:
                    update_status(logs, module, "failed")
                    raise
            statuses[module] = receipt["status"]
            emit(progress, module, "发布交接与报告")
            atomic_write(logs / f"module_io_{module}.json", json_bytes(receipt))
            update_status(logs, module, receipt["status"], receipt["details"].get("q3_model_status"))
            stamp = datetime.now(timezone.utc).isoformat()
            event = dict(time=stamp, level="INFO", message=f"{module} 交接状态已登记",
                         status=receipt["status"], runtime=plan.get("runtime"),
                         elapsed_seconds=monotonic() - started)
            atomic_write(logs / module / f"{stamp.replace(':', '-')}.jsonl", json_bytes(event))
            if module == "M6":
                for filename in ("lai_exposure_loss_stratum.csv","lai_denoise_gate.csv"):
                    publish_registered_report(root,stage_dir,output / "tables",filename,receipt,digest)
            if module == "M7":
                publish_registered_report(root,stage_dir,output / "reports","m7_acceptance.md",receipt,digest)
                for filename in route1_reports.values():
                    publish_registered_report(root,stage_dir,output / "tables",filename,receipt,digest)
            if module == "M8":
                for name in ("q3_extended_event", "q3_extended_curve", "q3_extended_summary"):
                    publish_registered_report(root, stage_dir, output / "tables", f"{name}.csv", receipt, digest)
            state = receipt["status"]
            if module == "M9":
                if "q3_chirps_spatial_sensitivity.csv" in {Path(item["path"]).name for item in receipt["output_files"]}:
                    publish_registered_report(root, stage_dir, output / "tables", "q3_chirps_spatial_sensitivity.csv", receipt, digest)
                if "q3_chirps_day_sensitivity.csv" in {Path(item["path"]).name for item in receipt["output_files"]}:
                    publish_registered_report(root, stage_dir, output / "tables", "q3_chirps_day_sensitivity.csv", receipt, digest)
                if "q3_anchor_sensitivity.csv" in {Path(item["path"]).name for item in receipt["output_files"]}:
                    publish_registered_report(root, stage_dir, output / "tables", "q3_anchor_sensitivity.csv", receipt, digest)
                if "cross_product_match_sensitivity.csv" in {Path(item["path"]).name for item in receipt["output_files"]}:
                    publish_registered_report(root, stage_dir, output / "tables", "cross_product_match_sensitivity.csv", receipt, digest)
                publish_registered_report(root, stage_dir, output / "tables", "product_checks.csv", receipt, digest)
                publish_registered_report(root, stage_dir, output / "tables", "q3_product_pairs.csv", receipt, digest)
                publish_registered_report(root, stage_dir, output / "tables", "q3_cross_product.csv", receipt, digest)
                publish_registered_report(root, stage_dir, output / "tables", "q3_native_grid.csv", receipt, digest)
            emit(progress, module, "模块结束",
                 state="reused" if reused and state in {"passed", "descriptive_only"} else state)
    return {**plan, "run_id": record["run_id"], "module_status": statuses, "downstream": str(destination), "m1_reports": upstream["m1_reports"]}
