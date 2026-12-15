"""脚本名：run_era5land.py（编排层 · M1/M2 交接）
功能简介：核验冻结身份，调度 ERA5-Land 验收及预处理。
作者：Codex
版本：v0.1.0
读取数据：M0 冻结回执、运行索引、统一配置和本地来源登记。
生成数据：M1 报告、M2 中间表和哈希回执。
其他文件：运行日志和模块状态。
运行示例：python -m workflow.run_module M2 --run-alias 2026-11-10_主分析
退出码：由统一入口定义。
"""
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from .freeze_m0 import atomic_write, index_lock, json_bytes
from .progress import emit


def csv_bytes(columns, rows):
    """按登记列序编码 CSV，保留空表表头。"""
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def frozen_context(root, plan, config_path, params, digest, *, historical=False):
    """核验同别名 M0 回执、冻结输入、工作树和运行身份。"""
    alias = plan["run_alias"]
    output, logs = ((root / params["output"][key] / alias).resolve() for key in ("outputs", "logs"))
    if not output.is_relative_to(root / "outputs") or not logs.is_relative_to(root / "logs"):
        raise ValueError("运行目录超出登记范围。")
    with (root / "metadata/run_index.csv").open(encoding="utf-8-sig", newline="") as source:
        rows = [row for row in csv.DictReader(source) if row["run_alias"] == alias]
    if len(rows) != 1 or not (logs / "module_io_M0.json").is_file():
        raise ValueError("请先使用同一别名正式冻结 M0。")
    record_path = output / "protocol_freeze.json"
    record = json.loads(record_path.read_bytes())
    if plan.get("study_area", "rectangle") != record.get("study_area", "rectangle"):
        raise ValueError("研究区与M0冻结不匹配，禁止跨研究区续跑或继承。")
    if "lai_selection" in record:
        from .panel_steps import lai_selection
        if lai_selection(params) != record["lai_selection"]:
            raise ValueError("LAI 方案与 M0 冻结不匹配。")
    area_record = record.get("study_area_audit", {})
    if record.get("study_area", "rectangle") != "rectangle":
        if not area_record.get("formal_release") or not area_record.get("geometry"):
            raise ValueError("黄土高原边界尚未正式验收。")
        if not historical:
            for path, expected in area_record["external_input_sha256"].items():
                if digest(root / path) != expected:
                    raise ValueError("研究区原始边界已变化，请使用新别名重新冻结。")
    receipt = json.loads((logs / "module_io_M0.json").read_bytes())
    identity = json.loads((output / "run.json").read_bytes())
    keys = ("run_id", "params_hash", "code_hash")
    expected_outputs = [{"path": record_path.relative_to(root).as_posix(), "sha256": digest(record_path)}]
    if record.get("study_area_file"):
        area_dir = root / params["output"]["frozen"] / "study_area" / alias
        if record["study_area_file"] != (area_dir / "study_area.gpkg").relative_to(root).as_posix():
            raise ValueError("研究区冻结文件路径不匹配。")
        expected_outputs.extend({"path":path.relative_to(root).as_posix(),"sha256":digest(path)}
                                for path in (area_dir / "study_area.gpkg",area_dir / "run.json"))
    if (receipt["status"] != "passed" or rows[0]["run_id"] != record["run_id"]
            or any(receipt[key] != record[key] or identity[key] != record[key] for key in keys)
            or plan["run_id"] not in (None, record["run_id"])
            or any(plan[key] != record[key] for key in ("product_combo", "variant"))
            or receipt["output_files"] != expected_outputs):
        raise ValueError("M0 冻结身份与请求不匹配。")
    config_key = Path(config_path).resolve().relative_to(root).as_posix()
    if config_key not in record["input_sha256"]:
        raise ValueError("所选配置没有登记于 M0 冻结。")
    for path, expected in record["input_sha256"].items():
        actual = sha256(record["input_snapshot"][path].encode("utf-8")).hexdigest() if historical else digest(root / path)
        if actual != expected:
            raise ValueError(f"冻结输入已变化，请使用新别名：{path}")
    from .code_identity_compat import significant_changes
    saved_files = {path: sha256(source.encode("utf-8")).hexdigest()
                   for path, source in record["code_snapshot"].items()}
    code_identity_payload = {"files": saved_files}
    if record.get("code_identity_version", 1) == 1:
        code_identity_payload["git_commit"] = record["git_commit"]
    if (saved_files != record["code_files"]
            or sha256(json_bytes(code_identity_payload)).hexdigest() != record["code_hash"]):
        raise ValueError("代码身份已变化，请使用新别名重新冻结。")
    if not historical:
        current = {path.relative_to(root).as_posix(): digest(path) for directory in ("src", "workflow")
                   for path in (root / directory).rglob("*.py")}
        changed = significant_changes(saved_files, current)
        if changed:
            raise ValueError(f"科学或调度代码身份已变化，请使用新别名重新冻结：{', '.join(sorted(changed))}")
    from src.M6.scr_method_lock import resolve_rectangle_method_lock
    if resolve_rectangle_method_lock(root,plan,params,record["code_hash"])!=record.get("method_lock_audit"):
        raise ValueError("主评价方法证据与M0冻结不一致。")
    if area_record:
        return record, identity, output, logs, area_record["bbox"]
    manifest = record["input_snapshot"]["metadata/study_area_manifest.csv"]
    accepted = [row for row in csv.DictReader(StringIO(manifest))
                if row["acceptance_status"] == "accepted" and row["boundary_id"] == "loess_rectangle_v2"]
    if len(accepted) != 1:
        raise ValueError("当前实现需要唯一放行的矩形研究区。")
    boundary = accepted[0]
    geometry = json.loads(record["input_snapshot"][boundary["file_name"]])
    bbox = json.loads(boundary["bbox"])
    west, south, east, north = bbox
    expected = {(west, south), (west, north), (east, south), (east, north)}
    ring = geometry["geometry"]["coordinates"][0]
    if len(ring) != 5 or set(map(tuple, ring)) != expected:
        raise ValueError("研究区几何与登记矩形不符。")
    return record, identity, output, logs, bbox


def update_status(logs, module, status, models=None):
    """更新当前模块状态。"""
    path = logs / "module_status.csv"
    rows = list(csv.DictReader(StringIO(path.read_text(encoding="utf-8-sig"))))
    for row in rows:
        if row["module_id"] == module:
            row["status"] = status
    if models is not None:
        rows = [row for row in rows if not row["module_id"].startswith(module + "/")]
        rows.extend(dict(module_id=f"{module}/{r['estimand']}/{r['followup']}", status=r["status"]) for r in models)
    atomic_write(path, csv_bytes(("module_id", "status"), rows), replace=True)


def run_era5land(root, plan, config_path, params, load_config, progress):
    """执行 M1，放行后可在同一冻结身份下执行 M2。"""
    from src.M1.scr_audit_era5land import audit_era5land, digest, era5land_years
    from src.M2.scr_prepare_era5land import prepare_era5land

    if plan["product_combo"] != "era5land__era5land" or plan["variant"] not in {"main", "fixed_season", "lai_four_of_five"}:
        raise ValueError("当前 M1/M2 只接入 ERA5-Land 及主规范、LAI四年有效和固定季节方案。")
    if not plan["resume"]:
        raise ValueError("M1/M2 需要续接正式冻结的 M0。请先单独执行 M0 正式冻结，再用同一别名运行。")
    emit(progress, "M0", "核验冻结身份")
    record, identity, output, logs, bbox = frozen_context(root, plan, config_path, params, digest)
    emit(progress, "M0", "冻结身份已核验", state="reused")
    try:
        import netCDF4
        import numpy
        if plan["modules"][-1] == "M2":
            import pyarrow
    except ImportError as error:
        raise ValueError("请先安装 environment.yml 中登记的科学依赖。") from error
    schema = load_config(root / "config/schema_registry.yaml")["tables"]
    evidence_path = root / params["native_era5land"]["evidence"]
    evidence_bytes = evidence_path.read_bytes() if evidence_path.is_file() else None
    evidence = load_config(evidence_path, content=evidence_bytes) if evidence_bytes is not None else {}
    evidence_hash = sha256(evidence_bytes).hexdigest() if evidence_bytes is not None else None
    chirps_config = params.get("native_chirps", {})
    chirps_evidence_path = root / chirps_config.get("evidence", "metadata/local/chirps_sources.yaml")
    chirps_evidence_bytes = chirps_evidence_path.read_bytes() if chirps_evidence_path.is_file() else None
    chirps_evidence_hash = sha256(chirps_evidence_bytes).hexdigest() if chirps_evidence_bytes else None
    cmfd_config = params.get("native_cmfd", {})
    cmfd_evidence_path = root / cmfd_config.get("evidence", "metadata/local/cmfd2_sources.yaml")
    cmfd_evidence_bytes = cmfd_evidence_path.read_bytes() if cmfd_evidence_path.is_file() else None
    cmfd_evidence_hash = sha256(cmfd_evidence_bytes).hexdigest() if cmfd_evidence_bytes else None
    gldas_config = params.get("native_gldas", {})
    gldas_evidence_path = root / gldas_config.get("evidence", "metadata/local/gldas_sources.yaml")
    gldas_evidence_bytes = gldas_evidence_path.read_bytes() if gldas_evidence_path.is_file() else None
    gldas_evidence_hash = sha256(gldas_evidence_bytes).hexdigest() if gldas_evidence_bytes else None
    base = {key: record[key] for key in ("run_id", "params_hash", "code_hash")}
    base["random_seed_id"] = params["random"]["seed_id"]

    def file_record(path):
        return {"path": path.relative_to(root).as_posix(), "sha256": digest(path)}

    def publish(module, receipt, started):
        now = datetime.now(timezone.utc)
        event = {"time": now.isoformat(), "level": "INFO", "message": f"{module} 已生成审计回执",
                 "stdout": receipt, "stderr": [], "runtime": plan.get("runtime"),
                 "elapsed_seconds": monotonic() - started}
        stamp = now.strftime("%Y-%m-%dT%H-%M-%S")
        atomic_write(logs / module / f"{module}_{stamp}_{uuid4().hex}.jsonl",
                     (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
        atomic_write(logs / f"module_io_{module}.json", json_bytes(receipt))
        update_status(logs, module, receipt["status"])

    def read_receipt(module):
        path = logs / f"module_io_{module}.json"
        if not path.is_file():
            return None
        emit(progress, module, "读取模块回执", operation="读取", path=path)
        receipt = json.loads(path.read_bytes())
        if any(receipt[key] != value for key, value in base.items()):
            raise ValueError(f"{module} 回执身份不符。")
        for item in receipt["output_files"]:
            if digest(root / item["path"]) != item["sha256"]:
                raise ValueError(f"{module} 产物哈希不符：{item['path']}")
        update_status(logs, module, receipt["status"])
        return receipt

    with index_lock(logs / ".m1_m2.lock"):
        emit(progress, "M1", "核对验收回执")
        m1 = read_receipt("M1")
        reused_m1 = m1 is not None
        if m1 is not None and m1["evidence_sha256"] != evidence_hash:
            raise ValueError("来源登记已变化，请使用新别名重新验收。")
        if m1 is not None and m1.get("chirps_evidence_sha256") != chirps_evidence_hash:
            raise ValueError("CHIRPS 来源登记已变化，请使用新别名重新验收。")
        if m1 is not None and m1.get("cmfd_evidence_sha256") != cmfd_evidence_hash:
            raise ValueError("CMFD 来源登记已变化，请使用新别名重新验收。")
        if m1 is not None and m1.get("gldas_evidence_sha256") != gldas_evidence_hash:
            raise ValueError("GLDAS 来源登记已变化，请使用新别名重新验收。")
        if m1 is None:
            started = monotonic()
            emit(progress, "M1", "原始数据验收")
            files, checks, mappings, missing = audit_era5land(root, params, bbox, evidence, progress,
                                                            plan.get("runtime"))
            status = "passed" if not missing else (
                "failed" if any(row["audit_status"] == "failed" for row in files) else "exited")
            chirps = None
            chirps_lineage = []
            chirps_failure = None
            if chirps_evidence_bytes:
                try:
                    from src.M1.scr_audit_alternative import audit_chirps_netcdf
                    entry = load_config(chirps_evidence_path, content=chirps_evidence_bytes)
                    source = (root / chirps_config["source_path"]).resolve()
                    if (not source.is_relative_to(root / "data/raw") or not source.is_file()
                            or entry.get("status") != "verified" or entry.get("product") != "chirps20"
                            or entry.get("path") != chirps_config["source_path"]
                            or not all(entry.get(k) for k in ("source_url", "download_date", "license", "sha256"))):
                        raise ValueError("CHIRPS 来源登记不完整或路径无效。")
                    if digest(source) != entry["sha256"]:
                        raise ValueError("CHIRPS 来源哈希不符。")
                    for item in entry.get("lineage", []):
                        path = (root / item["path"]).resolve()
                        if not path.is_relative_to(root / "metadata/local") or not path.is_file() or digest(path) != item["sha256"]:
                            raise ValueError("CHIRPS 上游清单或一致性记录的哈希不符。")
                        chirps_lineage.append(file_record(path))
                    emit(progress, "M1", "验收 CHIRPS 原生数据")
                    start = min(params["time"]["year_start"], params["clim"]["base_window"][0])
                    stop = max(params["time"]["year_end"], params["clim"]["base_window"][1])
                    chirps = audit_chirps_netcdf(source, date(start, 1, 1), date(stop, 12, 31),
                                                  chirps_config["resolution_deg"], bbox=bbox)
                    if chirps["status"] != "native_checks_passed" or digest(source) != entry["sha256"]:
                        raise ValueError("CHIRPS 原生数据未通过验收或验收期间文件已变化。")
                    source_id = "chirps20:daily_subset"
                    files.append({"file_id": source_id, "product_code": "chirps20", "collection_version": "2.0",
                        "native_variable_names": "precip", "time_start": chirps["first"], "time_end": chirps["last"],
                        "download_date": str(entry["download_date"]), "source_url": entry["source_url"],
                        "file_path": chirps_config["source_path"], "file_size_bytes": source.stat().st_size,
                        "sha256": entry["sha256"], "native_resolution": chirps_config["resolution_deg"],
                        "crs": "OGC:CRS84", "lat_direction": "descending", "lon_direction": "ascending",
                        "timestamp_meaning": "日开始", "accumulation_type": "daily_rate", "unit_source": "mm/day",
                    "fill_value": chirps["fill_value"], "scale_factor": chirps["scale_factor"],
                    "add_offset": chirps["add_offset"],
                        "license": entry["license"], "access_status": "allowed", "audit_status": "accepted",
                        "audit_note": "用户裁剪并打包的子集；源清单与逐日一致性记录绑定至 M1 回执。"})
                    checks.append({"source_id": source_id, "file_sha256": entry["sha256"], "product_code": "chirps20",
                        "collection": "2.0", **dict.fromkeys(("variable_check", "dimension_check", "coordinate_check",
                        "time_check", "unit_check", "fill_check", "physical_range_check"), "passed"),
                        "qc_decode_check": "not_applicable", "acceptance_status": "accepted",
                        "reviewer": "M1自动元数据与数值审计", "accepted_at_utc": str(entry.get("verification_date", ""))})
                    mappings.append({"mapping_id": "chirps20:2.0:precip:mm/day", "product_code": "chirps20",
                        "collection_version": "2.0", "native_variable_name": "precip", "canonical_field": "p_mm_day",
                        "native_unit": "mm/day", "canonical_unit": "mm/day", "scale_factor": 1, "add_offset": 0,
                        "sign_rule": "identity", "accumulation_type": "daily_rate", "metadata_source": entry["source_url"],
                        "verified_by": "M1自动元数据与数值审计", "verification_date": str(entry.get("verification_date", "")),
                        "mapping_status": "accepted", "note": "日时间步为一天；缺测依据变量元数据。"})
                except (OSError, ValueError, KeyError, RuntimeError, TypeError) as error:
                    chirps_failure = str(error) or type(error).__name__
                    chirps = None
                    status = "failed"
                    missing.append({"product_code": "chirps20", "file_path": chirps_config.get("source_path", ""), "reason": chirps_failure})
            cmfd, cmfd_lineage = None, []
            if cmfd_evidence_bytes:
                entry_c = load_config(cmfd_evidence_path, content=cmfd_evidence_bytes)
                if entry_c.get("status") == "verified":
                    try:
                        from src.M1.scr_audit_cmfd import audit_cmfd
                        inventory = (root / entry_c["inventory_path"]).resolve()
                        source_dir = (root / cmfd_config["source_dir"]).resolve()
                        if (entry_c.get("product") != "cmfd2" or entry_c.get("source_dir") != cmfd_config["source_dir"]
                                or not all(entry_c.get(k) for k in ("source_url", "download_date", "license", "inventory_sha256", "time_assignment_evidence"))
                                or entry_c.get("time_assignment") != "decoded_calendar_day"
                                or not source_dir.is_relative_to(root / "data/raw")
                                or not inventory.is_relative_to(root / "metadata/local") or not inventory.is_file()
                                or digest(inventory) != entry_c["inventory_sha256"]):
                            raise ValueError("CMFD 来源、清单或日时段归属登记不完整。")
                        with inventory.open(encoding="utf-8-sig", newline="") as handle:
                            inventory_rows = [row for row in csv.DictReader(handle) if row["product_code"] == "cmfd2"]
                        paths = []
                        hashes = {}
                        start = min(params["time"]["year_start"], params["clim"]["base_window"][0])
                        stop = max(params["time"]["year_end"], params["clim"]["base_window"][1])
                        for year in range(start, stop + 1):
                            name = f"prec_CMFD_V0200_B-01_01dy_010deg_{year}01-{year}12.nc"
                            path = source_dir / name
                            rel = path.relative_to(root).as_posix()
                            rows = [r for r in inventory_rows if r["file_path"] == rel]
                            if len(rows) != 1:
                                raise ValueError(f"CMFD 清单缺失或重复：{name}")
                            paths.append(path)
                            hashes[path.as_posix()] = rows[0]["sha256"]
                        emit(progress, "M1", "验收 CMFD 原生数据")
                        cmfd = audit_cmfd(paths, start, stop, cmfd_config["resolution_deg"], bbox, digest, hashes,
                            progress=lambda done, total, name: emit(progress, "M1", "验收 CMFD 原生数据", name,
                                                                   done=done, total=total, unit="文件"))
                        cmfd_lineage = [file_record(inventory)] + [file_record(path) for path in paths]
                        cmfd["time_assignment_evidence"] = entry_c["time_assignment_evidence"]
                        cmfd["records"] = [dict(row, path=Path(row["path"]).relative_to(root).as_posix()) for row in cmfd["records"]]
                        for item in cmfd["records"]:
                            source_id = f"cmfd2:{item['year']}"
                            files.append({"file_id": source_id, "product_code": "cmfd2", "collection_version": "2.0",
                                "native_variable_names": "prec", "time_start": f"{item['year']}-01-01",
                                "time_end": f"{item['year']}-12-31", "download_date": str(entry_c["download_date"]),
                                "source_url": entry_c["source_url"], "file_path": item["path"],
                                "file_size_bytes": (root / item["path"]).stat().st_size, "sha256": item["sha256"],
                                "native_resolution": cmfd_config["resolution_deg"], "time_zone": "物理日界待核实",
                                "timestamp_meaning": entry_c["time_assignment_evidence"], "license": entry_c["license"],
                                "unit_source": "kg m-2 s-1", "access_status": "allowed", "audit_status": "accepted",
                                "audit_note": f"缺测像元数={item['missing_pixels']}；时间标签={item['time_of_day']}"})
                            checks.append({"source_id": source_id, "file_sha256": item["sha256"], "product_code": "cmfd2",
                                "collection": "2.0", **dict.fromkeys(("variable_check", "dimension_check", "coordinate_check",
                                "time_check", "unit_check", "fill_check", "physical_range_check"), "passed"),
                                "qc_decode_check": "not_applicable", "acceptance_status": "accepted",
                                "time_check": "calendar_checked_physical_day_unverified",
                                "reviewer": "M1自动元数据与数值审计", "accepted_at_utc": str(entry_c.get("verification_date", ""))})
                        mappings.append({"mapping_id": "cmfd2:2.0:prec", "product_code": "cmfd2",
                            "collection_version": "2.0", "native_variable_name": "prec", "canonical_field": "p_mm",
                            "native_unit": "kg m-2 s-1", "canonical_unit": "mm/day",
                            "scale_factor": cmfd_config["seconds_per_day"], "add_offset": 0,
                            "sign_rule": "identity", "accumulation_type": "daily_mean_rate",
                            "metadata_source": entry_c["source_url"], "mapping_status": "accepted",
                            "verified_by": "M1自动元数据与数值审计", "verification_date": str(entry_c.get("verification_date", "")),
                            "note": "日归属以独立登记的证据为准；缺测不当作零。"})
                    except (OSError, ValueError, KeyError, RuntimeError, TypeError) as error:
                        cmfd = {"status": "failed", "reason": str(error)}
                        missing.append({"product_code": "cmfd2", "reason": str(error)})
                        status = "failed"
                else:
                    cmfd = {"status": "conditional_skipped", "reason": "来源或日时段归属尚未正式核验。"}
                    missing.append({"product_code": "cmfd2", "reason": cmfd["reason"]})
            gldas, gldas_records, gldas_lineage = None, [], []
            if gldas_evidence_bytes:
                from src.M1.scr_audit_alternative import audit_gldas_sequence
                try:
                    entry_g = load_config(gldas_evidence_path, content=gldas_evidence_bytes)
                    inventory = (root / entry_g["inventory_path"]).resolve()
                    if (entry_g.get("status") != "verified" or entry_g.get("product") != "gldas21"
                            or entry_g.get("source_dir") != gldas_config["source_dir"]
                            or not all(entry_g.get(k) for k in ("source_url", "download_date", "license", "inventory_sha256"))
                            or not inventory.is_relative_to(root / "metadata/local") or not inventory.is_file()
                            or digest(inventory) != entry_g["inventory_sha256"]):
                        raise ValueError("GLDAS 来源登记不完整或清单哈希不符。")
                    with inventory.open(encoding="utf-8-sig", newline="") as handle:
                        hashes = {row["file_path"]: row["sha256"] for row in csv.DictReader(handle)
                                  if row["product_code"] == "gldas21"}
                    gldas_lineage = [file_record(inventory)]
                    start = min(params["time"]["year_start"], params["clim"]["base_window"][0])
                    stop = max(params["time"]["year_end"], params["clim"]["base_window"][1])
                    emit(progress, "M1", "验收 GLDAS 原生数据")
                    gldas, gldas_records = audit_gldas_sequence(root, gldas_config["source_dir"], hashes,
                        datetime(start, 1, 1), datetime(stop + 1, 1, 1),
                        step_hours=gldas_config["step_hours"], resolution=gldas_config["resolution_deg"],
                        bbox=bbox, digest=digest,
                        progress=lambda done, total, name: emit(progress, "M1", "验收 GLDAS 原生数据", name,
                                                               done=done, total=total, unit="文件"))
                    for row in gldas_records:
                        source_id = "gldas21:" + row["time"]
                        files.append({"file_id": source_id, "product_code": "gldas21", "collection_version": "2.1",
                            "native_variable_names": "SoilMoi0_10cm_inst;SoilMoi10_40cm_inst;SoilMoi40_100cm_inst;SoilMoi100_200cm_inst;Rainf_f_tavg;Evap_tavg;Qs_acc;Qsb_acc",
                            "time_start": row["time"], "time_end": row["time"], "download_date": str(entry_g["download_date"]),
                            "source_url": entry_g["source_url"], "file_path": row["path"], "file_size_bytes": row["size"],
                            "sha256": row["sha256"], "native_resolution": gldas_config["resolution_deg"],
                            "time_zone": "UTC", "timestamp_meaning": "有效时间；通量向后3小时", "license": entry_g["license"],
                            "unit_source": "土壤水与径流 kg m-2；降水与蒸散 kg m-2 s-1",
                            "fill_value": row.get("fill_value", ""), "scale_factor": row.get("scale_factor", ""),
                            "add_offset": row.get("add_offset", ""),
                            "access_status": "allowed", "audit_status": "accepted",
                            "audit_note": f"time_bnds存在={row['time_bounds_present']}；蒸散负值数={row['negative_evap_count']}"})
                        checks.append({"source_id": source_id, "file_sha256": row["sha256"], "product_code": "gldas21",
                            "collection": "2.1", **dict.fromkeys(("variable_check", "dimension_check", "coordinate_check",
                            "time_check", "unit_check", "fill_check", "physical_range_check"), "passed"),
                            "qc_decode_check": "not_applicable", "acceptance_status": "accepted",
                            "reviewer": "M1自动元数据与数值审计", "accepted_at_utc": str(entry_g.get("verification_date", "")),
                            "physical_range_check": "flagged_negative_evap" if row["negative_evap_count"] else "passed",
                            "time_check": "passed_metadata_bounds_absent" if not row["time_bounds_present"] else "passed"})
                    gl_fields = {
                        "SoilMoi0_10cm_inst": ("sm_l1_mm", "kg m-2", "mm", 1, "instant"),
                        "SoilMoi10_40cm_inst": ("sm_l2_mm", "kg m-2", "mm", 1, "instant"),
                        "SoilMoi40_100cm_inst": ("sm_l3_mm", "kg m-2", "mm", 1, "instant"),
                        "SoilMoi100_200cm_inst": ("sm_deep_mm", "kg m-2", "mm", 1, "instant"),
                        "Rainf_f_tavg": ("p_mm", "kg m-2 s-1", "mm/3h", gldas_config["step_hours"] * 3600, "backward_mean_rate"),
                        "Evap_tavg": ("et_loss_mm", "kg m-2 s-1", "mm/3h", gldas_config["step_hours"] * 3600, "backward_mean_rate"),
                        "Qs_acc": ("runoff_surface_mm", "kg m-2", "mm/3h", 1, "backward_accumulation"),
                        "Qsb_acc": ("runoff_subsurface_mm", "kg m-2", "mm/3h", 1, "backward_accumulation")}
                    for field, (canonical, unit, target_unit, scale, accumulation) in gl_fields.items():
                        mappings.append({"mapping_id": f"gldas21:2.1:{field}", "product_code": "gldas21",
                            "collection_version": "2.1", "native_variable_name": field, "canonical_field": canonical,
                            "native_unit": unit, "canonical_unit": target_unit, "scale_factor": scale,
                            "add_offset": 0, "sign_rule": "identity", "accumulation_type": accumulation,
                            "metadata_source": entry_g["source_url"], "mapping_status": "accepted",
                            "verified_by": "M1自动元数据与数值审计", "verification_date": str(entry_g.get("verification_date", "")),
                            "note": "保留蒸散负值并审计；时间边界缺失时采用已核验的向后3小时元数据。"})
                except (OSError, ValueError, KeyError, RuntimeError, TypeError) as error:
                    gldas = {"status": "failed", "reason": str(error)}
                    missing.append({"product_code": "gldas21", "reason": str(error)})
                    status = "failed"
            coverage = []
            first, last = era5land_years(params)
            for year in range(first, last + 1):
                annual = [row for row in files if row.get("product_code") == "era5land"
                          and row["time_start"].startswith(str(year))]
                annual_missing = [row.get("period", "") for row in missing
                                  if row.get("product_code") == "era5land" and row.get("period", "").startswith(str(year))]
                coverage.append({"product_code": "era5land", "year": year,
                    "n_source_files_expected": len({row["file_path"] for row in annual}),
                    "n_source_files_received": len({row["file_path"] for row in annual if "sha256" in row}),
                    "n_days_expected": (date(year + 1, 1, 1) - date(year, 1, 1)).days,
                    "n_pentads_expected": params["time"]["pentads_per_year"],
                    "missing_periods": ";".join(sorted(set(annual_missing))),
                    "coverage_status": "pending" if annual_missing else "native_time_checked"})
            for name in ("mcd12q1", "mcd12q2", "mcd15a3h", "soilgrids", "nasadem", "gldas21",
                         "chirps20", "mod13q1", "station", "circulation"):
                if name == "chirps20" and chirps is not None:
                    coverage.append({"product_code": name, "coverage_status": "native_time_checked"})
                    continue
                if name == "chirps20" and chirps_failure is not None:
                    coverage.append({"product_code": name, "coverage_status": "failed"})
                    continue
                if name == "gldas21" and gldas is not None:
                    coverage.append({"product_code": name, "coverage_status": gldas["status"]})
                    continue
                coverage.append({"product_code": name, "coverage_status": "conditional_skipped"})
                missing.append({"product_code": name, "reason": "该产品未接入本次 ERA5-Land 验收。"})
            coverage.append({"product_code": "cmfd2", "coverage_status": (cmfd or {}).get("status", "conditional_skipped")})
            primary_files = [row for row in files if row.get("product_code") == "era5land"]
            primary_paths = {row["file_path"] for row in primary_files}
            accepted = sum(all(row["audit_status"] == "accepted" for row in primary_files if row["file_path"] == path)
                           for path in primary_paths)
            reports = {"source_file_manifest": files, "source_variable_map": mappings,
                       "sop_native_acceptance": checks, "m1_missing_files": missing,
                       "sop_product_coverage": coverage,
                       "m1_data_coverage": [{"product_code": "era5land", "n_expected": len(primary_paths),
                                             "n_received": len({row["file_path"] for row in primary_files if "sha256" in row}),
                                             "n_accepted": accepted, "coverage_status": status}] + ([
                                             {"product_code": "chirps20", "n_expected": 1, "n_received": 1,
                                              "n_accepted": 1, "coverage_status": "native_time_checked"}] if chirps else
                                              ([{"product_code": "chirps20", "n_expected": 1,
                                                 "n_received": int((root / chirps_config.get("source_path", "")).is_file()),
                                                 "n_accepted": 0, "coverage_status": "failed"}] if chirps_failure else [])) + ([
                                             {"product_code": "gldas21", "n_expected": gldas.get("n_files"),
                                              "n_received": len(gldas_records), "n_accepted": len(gldas_records),
                                              "coverage_status": gldas["status"]}] if gldas else []),
                       "m1_sample_flow": [{"stage": "原生文件验收", "n_before": len(primary_paths),
                                            "n_after": accepted, "reason": "文件缺失或验收待完成"}]}
            emit(progress, "M1", "写入验收报告")
            output_files = []
            for name, rows in reports.items():
                path = output / "reports" / f"{name}.csv"
                emit(progress, "M1", "写入验收报告", operation="写入", path=path)
                atomic_write(path, csv_bytes(schema[name]["columns"], rows))
                output_files.append(file_record(path))
            if chirps is not None:
                path = output / "reports" / "m1_chirps_native_audit.json"
                atomic_write(path, json_bytes({**chirps, "source": file_record(source),
                                              "evidence_sha256": chirps_evidence_hash,
                                              "lineage": chirps_lineage}))
                output_files.append(file_record(path))
            elif chirps_failure is not None:
                path = output / "reports" / "m1_chirps_native_audit.json"
                atomic_write(path, json_bytes({"status": "failed", "reason": chirps_failure,
                                              "evidence_sha256": chirps_evidence_hash}))
                output_files.append(file_record(path))
            if gldas is not None:
                path = output / "reports" / "m1_gldas_native_audit.json"
                atomic_write(path, json_bytes({**gldas, "evidence_sha256": gldas_evidence_hash,
                                              "lineage": gldas_lineage}))
                output_files.append(file_record(path))
            if cmfd is not None:
                path = output / "reports" / "m1_cmfd_native_audit.json"
                atomic_write(path, json_bytes({**cmfd, "evidence_sha256": cmfd_evidence_hash,
                                              "lineage": cmfd_lineage}))
                output_files.append(file_record(path))
            input_records = [{"path": row["file_path"], "sha256": row["sha256"]}
                             for row in files if "sha256" in row] + chirps_lineage + gldas_lineage + cmfd_lineage
            unique_inputs = {}
            for item in input_records:
                if item["path"] in unique_inputs and unique_inputs[item["path"]] != item["sha256"]:
                    raise ValueError(f"M1 输入同一路径登记了不同哈希：{item['path']}")
                unique_inputs[item["path"]] = item["sha256"]
            m1 = {**base, "module_id": "M1", "status": status, "evidence_sha256": evidence_hash,
                  "chirps_evidence_sha256": chirps_evidence_hash, "chirps_audit": chirps,
                  "gldas_evidence_sha256": gldas_evidence_hash, "gldas_audit": gldas,
                  "cmfd_evidence_sha256": cmfd_evidence_hash, "cmfd_audit": cmfd,
                  "input_files": [{"path": path, "sha256": value} for path, value in unique_inputs.items()],
                  "output_files": output_files}
            emit(progress, "M1", "发布验收回执")
            publish("M1", m1, started)
        emit(progress, "M1", "验收结束",
             state="reused" if reused_m1 and m1["status"] == "passed" else m1["status"])

        result = {**plan, "run_id": record["run_id"], "module_status": {"M1": m1["status"]},
                  "m1_reports": str(output / "reports")}
        if plan["modules"][-1] == "M1" or m1["status"] != "passed":
            return result

        def verify_raw(stage):
            paths = [(root / item["path"], item["sha256"]) for item in m1["input_files"]]
            total = sum(path.stat().st_size for path, _ in paths)
            done = 0
            emit(progress, "M2", stage, total=total, unit="字节")
            for path, checksum in paths:
                emit(progress, "M2", stage, done=done, total=total, unit="字节", operation="校验", path=path)
                def advance(size):
                    nonlocal done
                    done += size
                    emit(progress, "M2", stage, path.name, done=done, total=total, unit="字节", operation="校验", path=path)

                if digest(path, advance) != checksum:
                    raise ValueError(f"M1 原始文件哈希已变化：{path.name}")

        started = monotonic()
        emit(progress, "M2", "核对预处理回执")
        m2 = read_receipt("M2")
        reused_m2 = m2 is not None
        destination = (root / params["output"]["interim"] / "era5land_base" / plan["run_alias"]).resolve()
        if not destination.is_relative_to(root / "data/interim"):
            raise ValueError("M2 路径超出中间数据目录。")
        if m2 is not None and m2["input_files"] != [file_record(logs / "module_io_M1.json")]:
            raise ValueError("M2 上游验收回执已变化，请使用新别名。")
        if m2 is None:
            verify_raw("核验原始输入")
            m1_link = file_record(logs / "module_io_M1.json")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                try:
                    with TemporaryDirectory(dir=destination.parent, prefix=".m2-") as temporary:
                        stage = Path(temporary) / "stage"
                        stage.mkdir()
                        emit(progress, "M2", "日候归并")
                        prepare_era5land(root, stage, params, bbox, schema, progress, plan.get("runtime"),
                                        study_geometry=record.get("study_area_audit", {}).get("geometry"))
                        if m1.get("chirps_audit"):
                            import pyarrow.parquet as pq
                            from src.M2.scr_prepare_alternative import write_chirps_table
                            grid = pq.read_table(stage / "grid_manifest.parquet",
                                                 columns=["grid_version", "grid_id", "lon", "lat"]).to_pylist()
                            emit(progress, "M2", "处理 CHIRPS 日候降水")
                            chirps_weight_cache = {}
                            write_chirps_table(root / chirps_config["source_path"],
                                               stage / "precip_pentad_era5land__chirps20.parquet", grid, params,
                                               study_geometry=record.get("study_area_audit", {}).get("geometry"),
                                               weight_cache=chirps_weight_cache)
                            for offset in params["robustness"].get("chirps_day_offsets", []):
                                name = "minus" if offset < 0 else "plus"
                                write_chirps_table(root / chirps_config["source_path"],
                                    stage / f"precip_pentad_chirps_day_{name}_{abs(offset)}.parquet", grid, params,
                                    study_geometry=record.get("study_area_audit", {}).get("geometry"),
                                    day_offset=offset, weight_cache=chirps_weight_cache)
                            if params["robustness"].get("chirps_max_pixel_min_target_fraction") is not None:
                                write_chirps_table(root / chirps_config["source_path"],
                                    stage / "precip_pentad_chirps_max_pixel.parquet", grid, params,
                                    study_geometry=record.get("study_area_audit", {}).get("geometry"),
                                    spatial_method="max_pixel", weight_cache=chirps_weight_cache)
                        if (m1.get("cmfd_audit") or {}).get("status") == "native_checks_passed":
                            import pyarrow.parquet as pq
                            from src.M2.scr_prepare_cmfd import write_cmfd_table
                            grid = pq.read_table(stage / "grid_manifest.parquet",
                                                 columns=["grid_version", "grid_id", "lon", "lat"]).to_pylist()
                            emit(progress, "M2", "处理 CMFD 日候降水")
                            paths = [root / item["path"] for item in m1["cmfd_audit"]["records"]]
                            write_cmfd_table(paths, stage / "precip_pentad_era5land__cmfd2.parquet", grid, params,
                                study_geometry=record.get("study_area_audit", {}).get("geometry"))
                        gldas_m2 = None
                        if (m1.get("gldas_audit") or {}).get("status") == "native_checks_passed":
                            from src.M2.scr_prepare_gldas import prepare_gldas
                            emit(progress, "M2", "处理 GLDAS 日候水量")
                            gldas_m2 = prepare_gldas(root / gldas_config["source_dir"], stage, params, bbox,
                                stage / "grid_manifest.parquet",
                                study_geometry=record.get("study_area_audit", {}).get("geometry"),
                                progress=lambda done, total, detail: emit(progress, "M2", "处理 GLDAS 日候水量", detail,
                                                                         done=done, total=total, unit="候"))
                            if m1.get("chirps_audit"):
                                from src.M2.scr_prepare_gldas import combine_gldas_chirps
                                emit(progress, "M2", "组合 GLDAS 与 CHIRPS")
                                combine_gldas_chirps(stage / "grid_pentad_base_gldas21__gldas21.parquet",
                                    stage / "precip_pentad_era5land__chirps20.parquet",
                                    stage / "gldas_nonprecip_coverage.parquet",
                                    stage / "grid_pentad_base_gldas21__chirps20.parquet", params)
                        verify_raw("复核原始输入")
                        emit(progress, "M2", "写入预处理清单", operation="写入", path=stage / "run.json")
                        atomic_write(stage / "run.json", json_bytes({**identity, "module": "M2",
                                                                    "status": "passed", "upstream": m1_link,
                                                                    "gldas_audit": gldas_m2,
                                                                    "table_sha256": {path.name: digest(path)
                                                                                        for path in stage.glob("*.parquet")}}))
                        stage.rename(destination)
                except Exception:
                    update_status(logs, "M2", "failed")
                    raise
            emit(progress, "M2", "校验预处理交接", operation="读取", path=destination / "run.json")
            saved = json.loads((destination / "run.json").read_bytes())
            expected = {"grid_manifest.parquet", "time_pentad_calendar.parquet", "run.json",
                        "grid_day_era5land.parquet", "grid_pentad_base_era5land.parquet", "study_area_sample_flow.parquet"}
            if m1.get("chirps_audit"):
                expected.add("precip_pentad_era5land__chirps20.parquet")
                for offset in params["robustness"].get("chirps_day_offsets", []):
                    name = "minus" if offset < 0 else "plus"
                    expected.add(f"precip_pentad_chirps_day_{name}_{abs(offset)}.parquet")
                if params["robustness"].get("chirps_max_pixel_min_target_fraction") is not None:
                    expected.add("precip_pentad_chirps_max_pixel.parquet")
            if (m1.get("cmfd_audit") or {}).get("status") == "native_checks_passed":
                expected.add("precip_pentad_era5land__cmfd2.parquet")
            if (m1.get("gldas_audit") or {}).get("status") == "native_checks_passed":
                expected.update({"grid_manifest_gldas_native_025.parquet",
                    "grid_pentad_base_gldas21__gldas21.parquet", "grid_pentad_base_gldas_native_025.parquet",
                    "gldas_native_overlap.parquet", "gldas_nonprecip_coverage.parquet"})
                if m1.get("chirps_audit"):
                    expected.add("grid_pentad_base_gldas21__chirps20.parquet")
            if (saved.get("upstream") != m1_link or saved.get("run_id") != record["run_id"]
                    or {path.name for path in destination.iterdir()} != expected
                    or saved.get("table_sha256") != {path.name: digest(path)
                                                       for path in destination.glob("*.parquet")}):
                raise ValueError("已有 M2 目录与登记产物不匹配。")
            m2 = {**base, "module_id": "M2", "status": "passed", "input_files": [m1_link],
                  "output_files": [file_record(path) for path in sorted(destination.iterdir())]}
            emit(progress, "M2", "发布预处理回执")
            publish("M2", m2, started)
        result["module_status"]["M2"] = m2["status"]
        emit(progress, "M2", "预处理结束", state="reused" if reused_m2 else m2["status"])
        return {**result, "m2_interim": str(destination)}
