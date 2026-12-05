"""脚本名：scr_check_m0_audit.py（测试 · M0 冻结前审计）

功能简介：核对预注册参数锚点和隔离环境下的审计入口。
作者：Codex
版本：v0.1.0
读取数据：仓库配置、登记与协议文档。
生成数据：pytest 临时目录内的审计日志。
其他文件：无。
运行示例：python -m pytest tests/scr_check_m0_audit.py
退出码：由 pytest 定义。
"""
from hashlib import sha256
from copy import deepcopy
import json
from pathlib import Path
from shutil import copytree

import pytest

from workflow import freeze_m0
import workflow.run_module as runner


def test_preregistered_parameters():
    """按预注册 §§2、3、7.3 核对发布配置中的时期、锚点和检验家族。"""
    params = runner.load_config(runner.DEFAULT_CONFIG)
    assert [params["time"]["year_start"], params["time"]["year_end"]] == [2003, 2023]
    assert params["clim"]["base_window"] == [2003, 2023]
    assert params["lai"]["complete_years"] == [2003, 2023]
    assert params["lai"]["exposure_years"] == params["ndvi"]["common_sample_years"] == [2008, 2023]
    assert params["lai"]["window_years"] == params["lai"]["main_requires_full"] == 5
    assert params["route1"]["recovery_risk_t0"] == "t_min"
    assert params["route2"]["t0"] == "t_s"
    assert params["drought"]["min_duration_pentads"] == 4
    assert params["recovery"]["terminate_smp"] == 20
    assert params["fr"]["window"] == ["t_e-1", "t_e+1"]
    assert params["pterm"]["window"] == ["t_min", "t_e+2"]
    assert params["fr"]["h1_uses"] == ["pre", "sync"]
    assert params["fr"]["percentile"] == params["pterm"]["percentile"] == 95
    assert params["fr"]["min_p_mm"] == params["pterm"]["min_p_mm"] == 1
    tests = params["multiple_testing"]
    assert tests["family_adjustment"] == "holm"
    assert tests["family_alpha"] == tests["map_bh_q"] == 0.05
    assert tests["families"] == {
        "q1": ["annual_rt_trend", "annual_delta_smp_trend", "annual_rr_trend"],
        "q2": ["fr_pre_sync_rr_contrast", "fr_pre_sync_delta_smp_contrast"],
        "q3": ["early_extreme_storage_difference"],
    }


def test_m0_rejects_unvalidated_candidate():
    """候选方法不能关闭验证后通过M0配置审计。"""
    from src.M0.scr_audit_protocol import audit_protocol
    root=runner.ROOT
    params=runner.load_config(runner.DEFAULT_CONFIG)
    params["lai"]["denoise"]["method"]="whittaker"
    params["lai"]["denoise_validation"]["enabled"]=False
    schema=runner.load_config(root/'config/schema_registry.yaml')
    matrix=runner.load_config(root/'config/specification_matrix.yaml')
    freeze=runner.load_config(root/'metadata/protocol_freeze.yaml')
    version=params["protocol"]["version"]
    titles=("预注册文档","详细技术手册","分产品原生变量与预处理SOP附录","说明书","权威文献引用解释","模块化思路理解","AI工作包_workflow搭建")
    docs=[f"docs/论文方向与构想/黄土高原FD-WT_{version}_{title}.md" for title in titles]
    paths=[*docs,"config/deviation_log.csv","metadata/study_area_manifest.csv","metadata/source_file_manifest.csv",
           "metadata/source_variable_map.csv","metadata/study_area_rectangle.geojson"]
    inputs={path:(root/path).read_bytes() for path in paths}
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_validation"]["enabled"]=True
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    checks={row["check_id"]:row["status"] for row in report["checks"]}
    assert checks["lai_denoise_configuration"]==checks["lai_denoise_deviation"]=="passed"
    params["lai"]["denoise_validation"]["computable_min"]=.90
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_validation"]["computable_min"]=.99
    params["lai"]["denoise"]["sg_candidates"]=[5,7,11]
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise"]["sg_candidates"]=[5,7,9]
    params["lai"]["denoise_validation"]["masking_rule"]="unregistered"
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_validation"]["masking_rule"]="disjoint_exact_gap_v1"
    params["lai"]["denoise_validation"]["masked_coverage_rule"]="unregistered"
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_validation"]["masked_coverage_rule"]="original_observations_only_v1"
    protocol=params["lai"]["denoise_validation"].pop("selection_protocol")
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise"]["method"]="none"
    params["lai"]["denoise_validation"]["enabled"]=False
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="passed"
    params["lai"]["denoise"]["method"]="whittaker"
    params["lai"]["denoise_validation"].update(enabled=True,selection_protocol=protocol)
    params["lai"]["denoise_evaluation"]["measurement_perturbation"]=True
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="passed"
    params["lai"]["denoise_validation"]["zero_reference_check"]="unregistered"
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_validation"]["zero_reference_check"]="candidate_annual_exposure_v2"
    params["lai"]["denoise_validation"]["perturb_block_assignment"]="unregistered"
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_evaluation"].update(measurement_perturbation=False,calibration="pilot")
    params["lai"]["calibration"].update(simulation_version="native_m6_quality_v6",scenarios=["null_random_noise"])
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="passed"
    params["lai"]["calibration"]["scenarios"]=["null_typo"]
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["calibration"]["simulation_version"]="unimplemented"
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["calibration"].update(simulation_version="hourly_null_v7",scenarios=["null_clean"])
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="passed"
    params["lai"]["denoise_evaluation"]["calibration"]="formal"
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"
    params["lai"]["denoise_evaluation"]["calibration"]="pilot"
    params["lai"]["calibration"]["scenarios"]=["additive_random_noise"]
    report=audit_protocol(params,schema,matrix,freeze,docs,inputs)
    assert next(r["status"] for r in report["checks"] if r["check_id"]=="lai_denoise_configuration")=="failed"


def test_accepted_polygon_freeze_records_gpkg_and_rejects_source_change(isolated_repo,monkeypatch):
    """仅隔离夹具模拟完成来源与偏离审批，核验真实M0冻结及后续哈希门。"""
    import csv
    import shapely
    import yaml
    from workflow.run_era5land import frozen_context
    from src.M1.scr_audit_era5land import digest
    root=isolated_repo
    path=root/'data/raw/test_boundary.geojson';path.parent.mkdir(parents=True)
    path.write_text(json.dumps(shapely.geometry.mapping(shapely.box(103,35,104,36))),encoding='utf-8')
    sha=sha256(path.read_bytes()).hexdigest()
    config=root/'config/params.yaml'
    params=runner.load_config(config)
    option=params["study_area"]["options"]["loess_plateau"]
    option.update(source_kind="geojson",source_path="data/raw/test_boundary.geojson",source_sha256=sha,
        source_status="verified",license_status="verified",acceptance_status="accepted",
        source_citation="隔离测试来源",license_reference="隔离测试许可")
    config.write_text(yaml.safe_dump(params,allow_unicode=True),encoding='utf-8')
    manifest=root/'metadata/study_area_manifest.csv'
    with manifest.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream);fields=reader.fieldnames;rows=list(reader)
    for row in rows:
        if row["boundary_id"]==option["boundary_id"]:
            row.update(acceptance_status="accepted",file_name=option["source_path"],file_sha256=sha,
                       validity_status="valid_after_repair",publisher="测试机构",license="测试许可")
    with manifest.open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    deviation=root/'config/deviation_log.csv'
    with deviation.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream);fields=reader.fieldnames;rows=list(reader)
    for row in rows:
        if row["deviation_id"]==option["deviation_id"]:row["status"]="approved"
    with deviation.open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    monkeypatch.setattr(freeze_m0.subprocess,"check_output",lambda *args,**kwargs:"a"*40)
    options=dict(config_path=config,run_alias="2026-11-28_区域隔离验证",study_area="loess_plateau")
    plan=runner.run_module("M0",freeze=True,**options)
    assert plan["m0_audit"]["formal_freeze_written"]
    assert (root/'data/frozen/study_area'/options["run_alias"]/'study_area.gpkg').is_file()
    record,_,_,_,bbox=frozen_context(root,plan,config,params,digest)
    assert record["study_area"]=="loess_plateau" and bbox==[102,34,115,41]
    path.write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match="原始边界已变化"):
        frozen_context(root,plan,config,params,digest)


def test_rectangle_method_lock_binds_primary_receipts_at_m0(isolated_repo,monkeypatch):
    """隔离模拟已放行主评价，锁定方法而不继承其空间表。"""
    import csv
    import yaml
    import pyarrow as pa
    import pyarrow.parquet as pq
    from workflow.run_era5land import frozen_context
    from src.M1.scr_audit_era5land import digest
    root=isolated_repo
    copytree(Path(__file__).resolve().parents[1]/'src',root/'src',
             ignore=lambda _, names: {'__pycache__'}.intersection(names))
    monkeypatch.setattr(freeze_m0.subprocess,"check_output",lambda *args,**kwargs:"a"*40)
    config=root/'config/params.yaml';params=runner.load_config(config)
    params.pop("q3_vertical", None)  # 历史 LAI 方法锁须在对应的旧估计对象下验证。
    params["lai"]["denoise"]["method"]="whittaker"
    params["lai"]["denoise_validation"]["enabled"]=True
    source_params=deepcopy(params)
    # 主评价可在none基线运行中锁定候选，不必重复留出以改变生产方法。
    source_params["lai"]["denoise"].update(method="none",whittaker_lambda=1)
    code_hash=freeze_m0.code_identity(root)[3]
    alias="2026-11-30_隔离主评价";source_id="primary-test"
    boundary=root/'data/raw/test_boundary';boundary.parent.mkdir(parents=True);boundary.write_bytes(b'boundary')
    snapshot=yaml.safe_dump(source_params,allow_unicode=True)
    record=dict(run_alias=alias,run_id=source_id,study_area="loess_plateau",code_hash=code_hash,
        product_combo=params["products"]["main"],study_area_audit=dict(formal_release=True,
            external_input_sha256={boundary.relative_to(root).as_posix():digest(boundary)}),
        input_snapshot={"config/params.yaml":snapshot},
        input_sha256={"config/params.yaml":sha256(snapshot.encode()).hexdigest()})
    protocol=root/'outputs'/alias/'protocol_freeze.json';protocol.parent.mkdir(parents=True)
    protocol.write_text(json.dumps(record,ensure_ascii=False),encoding='utf-8')
    logs=root/'logs'/alias;logs.mkdir(parents=True)
    m0=logs/'module_io_M0.json';m0.write_text(json.dumps(dict(module_id="M0",run_id=source_id,status="passed",
        output_files=[dict(path=protocol.relative_to(root).as_posix(),sha256=digest(protocol))])),encoding='utf-8')
    stage=root/'data/frozen/downstream'/alias/'M6';stage.mkdir(parents=True)
    rows=[]
    for years in (4,5):
        for split,phase,status in (("development","selection","selected_awaiting_validation"),
                                   ("validation","selection","validated_awaiting_holdout"),
                                   ("holdout","evaluation","passed")):
            rows.append(dict(candidate="whittaker_10",valid_years_required=years,split=split,phase=phase,
                             release_status=status,preliminary_pass=True,synthetic_pass=True))
    gate=stage/'lai_denoise_gate.parquet';pq.write_table(pa.Table.from_pylist(rows),gate)
    receipt=dict(module_id="M6",run_id=source_id,status="passed",
                 output_files=[dict(path=gate.relative_to(root).as_posix(),sha256=digest(gate))],
                 input_files=[dict(path=boundary.relative_to(root).as_posix(),sha256=digest(boundary))])
    receipt_bytes=json.dumps(receipt).encode();(stage/'module_io.json').write_bytes(receipt_bytes)
    m6=logs/'module_io_M6.json';m6.write_bytes(receipt_bytes)
    index=root/'metadata/run_index.csv'
    with index.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream);fields=reader.fieldnames;existing=list(reader)
    existing.append({"run_alias":alias,"run_id":source_id})
    with index.open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(existing)
    params["lai"]["method_lock"]=dict(source_alias=alias,source_run_id=source_id,source_config_path="config/params.yaml",
        protocol_sha256=digest(protocol),m0_receipt_sha256=digest(m0),m6_receipt_sha256=digest(m6),gate_sha256=digest(gate))
    config.write_text(yaml.safe_dump(params,allow_unicode=True),encoding='utf-8')
    options=dict(config_path=config,run_alias="2026-11-30_隔离矩形",study_area="rectangle")
    plan=runner.run_module("M0",freeze=True,**options)
    assert plan["m0_audit"]["formal_freeze_written"]
    frozen,_,_,_,_=frozen_context(root,plan,config,params,digest)
    assert frozen["method_lock_audit"]["primary_run_id"]==source_id
    assert frozen["method_lock_audit"]["candidate"]=="whittaker_10"
    # 目标别名登记后全局索引追加不应使方法锁失效。
    assert frozen_context(root,plan,config,params,digest)[0]["run_id"]==frozen["run_id"]
    boundary.write_bytes(b'tampered')
    with pytest.raises(ValueError,match="哈希不符"):
        frozen_context(root,plan,config,params,digest)
    boundary.write_bytes(b'boundary')
    gate.write_bytes(b'tampered')
    with pytest.raises(ValueError,match="哈希不符"):
        frozen_context(root,plan,config,params,digest)


def test_rectangle_candidate_cannot_freeze_without_primary_lock(isolated_repo,monkeypatch):
    """没有主评价方法证据时，矩形候选不得写入M0冻结。"""
    import yaml
    root=isolated_repo
    monkeypatch.setattr(freeze_m0.subprocess,"check_output",lambda *args,**kwargs:"a"*40)
    config=root/'config/params.yaml';params=runner.load_config(config)
    params.pop("q3_vertical", None)
    params["lai"]["denoise"]["method"]="whittaker"
    params["lai"]["denoise_validation"]["enabled"]=True
    params["lai"]["method_lock"]=None
    config.write_text(yaml.safe_dump(params,allow_unicode=True),encoding='utf-8')
    result=runner.run_module("M0",config_path=config,run_alias="2026-11-30_缺主锁",study_area="rectangle",freeze=True)
    assert result["m0_audit"]["status"]=="failed"
    assert any(row["check_id"]=="primary_method_lock" and row["status"]=="failed" for row in result["m0_audit"]["checks"])
    assert not (root/'outputs'/'2026-11-30_缺主锁'/'protocol_freeze.json').exists()


@pytest.fixture
def isolated_repo(tmp_path, monkeypatch):
    """提供隔离的协议、登记及工作流副本。"""
    for directory in ("config", "metadata", "docs", "workflow"):
        copytree(runner.ROOT / directory, tmp_path / directory,
                 ignore=lambda _, names: {"local", "__pycache__"}.intersection(names))
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    return tmp_path


def test_audit_retry(isolated_repo):
    """构造主键缺列，验证阻断、证据哈希和重跑日志隔离。"""
    tmp_path = isolated_repo
    schema_path = tmp_path / "config" / "schema_registry.yaml"
    with schema_path.open("a", encoding="utf-8") as schema:
        schema.write("\n  test_missing_key:\n    columns: [value]\n    primary_key: [id]\n")
    params_path = tmp_path / "config" / "params.yaml"
    options = {"config_path": params_path, "run_alias": "2026-11-10_测试"}
    assert runner.run_module("M0", dry_run=True, **options)["modules"] == ["M0"]
    assert not (tmp_path / "logs").exists()
    first = runner.run_module("M0", **options)
    path = Path(first["audit_log"])
    first_log = path.read_bytes()
    second = runner.run_module("M0", **options)
    assert first["audit_log"] != second["audit_log"]
    assert path.read_bytes() == first_log
    report = first["m0_audit"]
    assert report == second["m0_audit"] == json.loads(first_log)["stdout"]
    assert report["status"] == "failed"
    assert not report["formal_freeze_written"] and not report["regional_release"]
    assert first["run_id"] is None
    assert report["input_sha256"]["config/params.yaml"] == sha256(params_path.read_bytes()).hexdigest()
    checks = {row["check_id"]: row["status"] for row in report["checks"]}
    assert checks["schema_test_missing_key"] == "failed"
    assert checks["research_boundary"] == "passed"
    assert checks["random_seed"] == "passed"
    assert not (tmp_path / "outputs").exists()
    with pytest.raises(ValueError, match="不能绑定正式"):
        runner.run_module("M0", run_id="test_run", **options)
    boundary_path = tmp_path / "metadata" / "study_area_rectangle.geojson"
    with boundary_path.open("ab") as boundary:
        boundary.write(b"\n")
    changed = runner.run_module("M0", **options)["m0_audit"]
    checks = {row["check_id"]: row["status"] for row in changed["checks"]}
    assert checks["research_boundary"] == "failed"


def test_freeze_retry(isolated_repo, monkeypatch):
    """验证首次登记、幂等续跑及参数变更时保护已冻结内容。"""
    monkeypatch.setattr(freeze_m0.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    params = isolated_repo / "config/params.yaml"
    options = {"config_path": params, "run_alias": "2026-11-10_M0", "freeze": True}
    first = runner.run_module("M0", **options)
    frozen = Path(first["freeze_record"])
    original = frozen.read_bytes()
    index = isolated_repo / "metadata/run_index.csv"
    registered = index.read_bytes()
    assert first["m0_audit"]["formal_freeze_written"]
    assert first["run_id"] == json.loads(original)["run_id"]
    assert first["run_id"] in registered.decode("utf-8")
    receipt = isolated_repo / "logs/2026-11-10_M0/module_io_M0.json"
    receipt.unlink()
    assert runner.run_module("M0", **options)["run_id"] == first["run_id"]
    assert receipt.exists()
    with pytest.raises(ValueError, match="别名已登记"):
        runner.run_module("M0", resume=False, **options)
    with params.open("ab") as handle:
        handle.write(b"\n")
    with pytest.raises(ValueError, match="别名已登记"):
        runner.run_module("M0", **options)
    assert frozen.read_bytes() == original and index.read_bytes() == registered
