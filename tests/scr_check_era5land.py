"""脚本名：scr_check_era5land.py（测试 · M1/M2）
功能简介：用微型原生文件验证验收、冻结交接和水量换算。
作者：Codex
版本：v0.1.0
读取数据：测试夹具和项目配置。
生成数据：pytest 临时目录中的 NetCDF 和 Parquet。
其他文件：无。
运行示例：python -m pytest tests/scr_check_era5land.py
退出码：由 pytest 定义。
"""
from datetime import date
import json
from pathlib import Path
from shutil import copytree

from netCDF4 import Dataset
import numpy as np
import pyarrow.parquet as pq
import pytest
import yaml

from src.M1.scr_audit_era5land import digest, expected_files
from src.M2.scr_prepare_era5land import FLUX, STATE, aggregate_pentad, daily_flux, pentad_calendar
from workflow import run_module as runner


def test_sop_day_boundary_and_missing():
    """E1/E2/U3 验证日界、符号与缺日传播。"""
    settings = runner.load_config(runner.DEFAULT_CONFIG)
    raw = np.arange(24, dtype=float)[:, None] * 0.0002
    raw[0] = 0.008
    assert daily_flux("tp", raw, np.array([0.005]), settings["native_era5land"])[0, 0] == 5
    evaporation = -raw.copy()
    assert daily_flux("e", evaporation, np.array([-0.003]), settings["native_era5land"])[0, 0] == 3
    raw[13] = np.nan
    assert np.isnan(daily_flux("tp", raw, np.array([0.005]), settings["native_era5land"])[0, 0])
    days = {name: np.ones((6, 2)) for name in (*FLUX, *STATE)}
    for field in STATE:
        days[field][1:3, 0] = np.nan
        days[field][1:4, 1] = np.nan
    days["p_mm"][1, 0] = np.nan
    result = aggregate_pentad(days, settings["time"])
    assert result["sm_0_100_mm"][0] == 1
    assert np.isnan(result["sm_0_100_mm"][1])
    assert np.isnan(result["p_mm"][0])
    assert result["p_mm"][1] == 6
    assert result["p_5day_equivalent_mm"][1] == 5


def write_native(path, fields, start, count):
    """构造两行两列的 UTC 小时 NetCDF。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with Dataset(path, "w") as dataset:
        dataset.createDimension("valid_time", count)
        dataset.createDimension("latitude", 2)
        dataset.createDimension("longitude", 2)
        time = dataset.createVariable("valid_time", "i4", ("valid_time",))
        time.units = f"hours since {start:%Y-%m-%d} 00:00:00"
        time[:] = np.arange(count)
        dataset.createVariable("latitude", "f8", ("latitude",))[:] = [34.1, 34]
        dataset.createVariable("longitude", "f8", ("longitude",))[:] = [103, 103.1]
        for name in fields:
            variable = dataset.createVariable(name, "f8", ("valid_time", "latitude", "longitude"))
            if name.startswith("swvl"):
                variable.units = "m3/m3"
                variable[:] = int(name[-1]) / 10
            elif name == "t2m":
                variable.units = "K"
                variable[:] = 293.15
            else:
                variable.units = "m"
                step = (np.arange(count) - 1) % 24 + 1
                sign = -1 if name in {"e", "pev"} else 1
                variable[:] = (sign * step / 24000)[:, None, None]


def test_m2_polygon_filters_daily_and_pentad_values_consistently(tmp_path,monkeypatch):
    """微型原生网格中排除无交叠格点，日表、候表与格点编号一一对应。"""
    import shapely
    import workflow.runtime as runtime
    import src.M2.scr_prepare_era5land as m2

    params=runner.load_config(runner.DEFAULT_CONFIG)
    params["time"].update(year_start=2020,year_end=2020)
    params["clim"]["base_window"]=[2020,2020]
    params["covariates"]["climate_years"]=[2020,2020]
    entries=list(expected_files(params["native_era5land"],2020,2020))
    first,_,fields,start,_=entries[0]
    write_native(tmp_path/first,fields,start,1)
    def sample(task):
        year,month=task[:2]
        start=date(year,month,1);stop=date(year+(month==12),month%12+1,1)
        daily=np.broadcast_to(np.array([[1.,2.],[3.,4.]]),((stop-start).days,2,2)).copy()
        return {name:daily.copy() for name in (*m2.STATE,*m2.FLUX,"sm_l1_mm","sm_l2_mm","sm_l3_mm")}
    monkeypatch.setattr(m2,"monthly_values",sample)
    monkeypatch.setattr(runtime,"ordered_tasks",lambda fn,tasks,*a,**k:(fn(task) for task in tasks))
    schema=runner.load_config(runner.DEFAULT_CONFIG.parent/'schema_registry.yaml')["tables"]
    destination=tmp_path/'result';destination.mkdir()
    region=shapely.geometry.mapping(shapely.box(103,34,103.05,34.1))
    m2.prepare_era5land(tmp_path,destination,params,[103,34,103.1,34.1],schema,lambda *a:None,
                        {"effective":{"workers":1}},study_geometry=region)
    grid=pq.read_table(destination/'grid_manifest.parquet').to_pylist()
    day=pq.read_table(destination/'grid_day_era5land.parquet').to_pylist()
    pentad=pq.read_table(destination/'grid_pentad_base_era5land.parquet').to_pylist()
    assert [r["grid_id"] for r in grid]==["g000001","g000003"]
    assert {r["grid_id"] for r in day}=={r["grid_id"] for r in pentad}=={"g000001","g000003"}
    assert len(day)==366*2 and len(pentad)==73*2
    assert [(r["grid_id"],r["p_mm"]) for r in day[:2]]==[("g000001",1.),("g000003",3.)]
    flow=pq.read_table(destination/'study_area_sample_flow.parquet').to_pylist()[0]
    assert (flow["n_grid_before"],flow["n_grid_after"],flow["n_grid_excluded"])==(4,2,2)


@pytest.mark.parametrize("native_support,variant", [(False, "main"), (True, "fixed_season")])
def test_m0_m1_m2_handoff(tmp_path, monkeypatch, native_support, variant):
    """验证合成闰年贯通、E3/E4 数值、Parquet 键与原始哈希阻断。"""
    # 后台实数据验收可能改变可用内存；此测试验证同资源签名的历史复用。
    # 资源探测变化本身由runtime测试覆盖，不能依赖测试机器当时的内存余量。
    from workflow import runtime as runtime_module
    monkeypatch.setattr(runtime_module, "memory_gib", lambda: (16., 12.))
    original = runner.ROOT
    for name in ("config", "metadata", "docs", "workflow"):
        copytree(original / name, tmp_path / name,
                 ignore=lambda _, names: {"local", "__pycache__"}.intersection(names))
    config_path = tmp_path / "config/params.yaml"
    params = runner.load_config(config_path)
    params["time"].update(year_start=2015, year_end=2020)
    params["clim"]["base_window"] = params["covariates"]["climate_years"] = [2015, 2020]
    params["lai"]["complete_years"] = [2015, 2020]
    params["lai"]["exposure_years"] = params["ndvi"]["common_sample_years"] = [2020, 2020]
    config_path.write_text(yaml.safe_dump(params, allow_unicode=True), encoding="utf-8")
    # 隔离测试保留真实的 M0 边界验收，再为微型网格替换运行边界。
    from workflow import run_era5land
    frozen_context = run_era5land.frozen_context

    def synthetic_context(*args, **kwargs):
        record, identity, output, logs, _ = frozen_context(*args, **kwargs)
        return record, identity, output, logs, [103, 34, 103.1, 34.1]

    monkeypatch.setattr(run_era5land, "frozen_context", synthetic_context)
    from workflow import run_downstream, inherit_upstream
    monkeypatch.setattr(run_downstream, "frozen_context", synthetic_context)
    monkeypatch.setattr(inherit_upstream, "frozen_context", synthetic_context)
    monkeypatch.setattr(run_era5land.subprocess, "check_output", lambda *a, **k: "a" * 40)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    entries = list(expected_files(params["native_era5land"], 2015, 2020))
    for path, _, fields, start, stop in entries:
        write_native(tmp_path / path, fields, start, int((stop - start).total_seconds() // 3600))
    evidence = {"collection_version": "fixture", "download_date": "2026-11-10", "license": "fixture",
                "access_status": "allowed", "request_id": "fixture", "reviewer": "fixture",
                "verification_date": "2026-11-10", "time_zone": "UTC", "timestamp_meaning": "valid_time",
                "production_stream": "consolidated", "accumulation_type": "forecast_step_cumulative",
                "evaporation_sign": "upward_negative"}
    local = tmp_path / params["native_era5land"]["evidence"]
    local.parent.mkdir(parents=True)
    local.write_text(yaml.safe_dump({key: evidence for key in
                                    ("instant", "accumulated", "runoff_components", "terminal")}),
                     encoding="utf-8")
    chirps_path = tmp_path / params["native_chirps"]["source_path"]
    chirps_path.parent.mkdir(parents=True, exist_ok=True)
    with Dataset(chirps_path, "w") as dataset:
        days = (date(2021, 1, 1) - date(2015, 1, 1)).days
        for name, size in (("time", days), ("latitude", 2), ("longitude", 2)):
            dataset.createDimension(name, size)
        clock = dataset.createVariable("time", "i4", ("time",))
        clock.units = "days since 2015-01-01 00:00:00"
        clock[:] = np.arange(days)
        dataset.createVariable("latitude", "f8", ("latitude",))[:] = [34.075, 34.025]
        dataset.createVariable("longitude", "f8", ("longitude",))[:] = [103.025, 103.075]
        rain = dataset.createVariable("precip", "f4", ("time", "latitude", "longitude"), fill_value=-9999)
        rain.units = "mm/day"
        crs = dataset.createVariable("crs", "i4")
        crs.grid_mapping_name, crs.semi_major_axis, crs.inverse_flattening = "latitude_longitude", 6378137., 298.257223563
        rain[:] = 1
    chirps_evidence = {"status": "verified", "product": "chirps20",
        "path": params["native_chirps"]["source_path"], "sha256": digest(chirps_path),
        "source_url": "fixture", "download_date": "2026-11-10", "license": "fixture"}
    (tmp_path / params["native_chirps"]["evidence"]).write_text(
        yaml.safe_dump(chirps_evidence), encoding="utf-8")
    gldas_extra_bytes = 0
    if not native_support:
        # 单文件代表已完成的批量审计；M2 日读取由合成值替代，生产批量和读取另有实格式测试。
        from src.M1 import scr_audit_alternative
        from src.M2 import scr_prepare_gldas
        gldas_dir = tmp_path / params["native_gldas"]["source_dir"]
        gldas_dir.mkdir(parents=True)
        gldas_file = gldas_dir / "fixture.nc4"
        gldas_file.write_bytes(b"gldas synthetic source")
        relative = gldas_file.relative_to(tmp_path).as_posix()
        inventory = tmp_path / "metadata/local/gldas_inventory.csv"
        inventory.write_text(f"product_code,file_path,sha256\ngldas21,{relative},{digest(gldas_file)}\n", encoding="utf-8")
        gldas_evidence = {"status": "verified", "product": "gldas21", "source_dir": params["native_gldas"]["source_dir"],
            "inventory_path": inventory.relative_to(tmp_path).as_posix(), "inventory_sha256": digest(inventory),
            "source_url": "fixture", "download_date": "2026-11-10", "license": "fixture"}
        (tmp_path / params["native_gldas"]["evidence"]).write_text(yaml.safe_dump(gldas_evidence), encoding="utf-8")
        monkeypatch.setattr(scr_audit_alternative, "audit_gldas_sequence", lambda *a, **kw:
            ({"status": "native_checks_passed", "n_files": 1}, [{"path": relative, "sha256": digest(gldas_file),
             "time": "2015-01-01T00:00:00", "size": gldas_file.stat().st_size,
             "time_bounds_present": False, "negative_evap_count": 0}]))
        axes = (np.array([34., 34.25]), np.array([103., 103.25]))
        fields = ("sm_l1_mm", "sm_l2_mm", "sm_l3_mm", "sm_0_100_mm", "sm_deep_mm", "p_mm", "et_loss_mm",
                  "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm")
        daily = {name: np.ones((2, 2)) for name in fields}
        monkeypatch.setattr(scr_prepare_gldas, "read_gldas_day", lambda *a, **kw: (daily, axes))
        gldas_extra_bytes = gldas_file.stat().st_size + inventory.stat().st_size
    options = {"config_path": config_path, "run_alias": "2026-11-10_合成验证", "variant": variant}
    # 合成链只提供基础 LAI 交接，显式运行无降噪基线；续跑应自动沿用冻结设置。
    options["lai_validation"] = False
    assert runner.run_module("M0", freeze=True, **options)["m0_audit"]["formal_freeze_written"]
    resumed_plan = runner.run_module("M2", dry_run=True, **{k:v for k,v in options.items() if k != "lai_validation"})
    assert resumed_plan["lai_selection"] == {"candidate": "none", "validation": False}
    with pytest.raises(ValueError, match="深层水主分析|同一冻结别名"):
        runner.run_module("M2", dry_run=True, **{**options, "lai_validation": True})
    mismatch = {**options, "variant": "main" if variant == "fixed_season" else "fixed_season"}
    with pytest.raises(ValueError, match="冻结身份与请求不匹配"):
        runner.run_module("M2", **mismatch)
    from types import SimpleNamespace

    events = []
    outcome = runner.run_module("M2", **options, progress=SimpleNamespace(event=events.append))
    assert outcome["module_status"] == {"M1": "passed", "M2": "passed"}
    for stage, expected in (("原始数据验收", len(entries)), ("日候归并", 72)):
        counts = [event.done for event in events if event.stage == stage and event.done]
        assert counts == list(range(1, expected + 1))
    hashes = [event for event in events if event.stage == "核验原始输入"]
    assert hashes[-1].done == hashes[-1].total == sum((tmp_path / item[0]).stat().st_size for item in entries) + chirps_path.stat().st_size + gldas_extra_bytes
    assert events[-1].module == "M2" and events[-1].state == "passed"
    out = Path(outcome["m2_interim"])
    chirps_table = pq.read_table(out / "precip_pentad_era5land__chirps20.parquet")
    assert chirps_table.num_rows == 6 * 73 * 4
    table = pq.read_table(out / "grid_pentad_base_era5land.parquet")
    assert table.num_rows == 6 * 73 * 4
    row = table.slice(table.num_rows - 4, 1).to_pylist()[0]
    assert row["start_date"] == date(2020, 12, 26)
    assert row["n_days"] == 6 and row["p_mm"] == pytest.approx(6)
    assert row["et_loss_mm"] == pytest.approx(6)
    assert row["sm_0_100_mm"] == pytest.approx(265)
    assert row["sm_deep_mm"] == pytest.approx(756)
    assert row["balance_mm"] == pytest.approx(-12)
    assert pq.ParquetFile(out / "grid_day_era5land.parquet").metadata.num_rows == (date(2021, 1, 1) - date(2015, 1, 1)).days * 4
    serial = {**options, "run_alias": "2026-11-10_串行对照", "runtime": {"profile": "low"}}
    assert runner.run_module("M0", freeze=True, **serial)["m0_audit"]["formal_freeze_written"]
    comparison = runner.run_module("M2", **serial)
    assert comparison["module_status"] == outcome["module_status"]
    for path in out.glob("*.parquet"):
        assert pq.read_table(path).equals(pq.read_table(Path(comparison["m2_interim"]) / path.name))
    for path in Path(outcome["m1_reports"]).glob("*.csv"):
        assert path.read_bytes() == (Path(comparison["m1_reports"]) / path.name).read_bytes()
    assert runner.run_module("M2", **options)["module_status"] == outcome["module_status"]
    from workflow.progress import RunProgress

    for attempt in range(3):
        meter = RunProgress()
        meter.on_stage_change = lambda: meter.observe(meter.snapshot())
        repeated = runner.run_module("M2", **options, runtime={"profile": "low"}, progress=meter)
        assert repeated["module_status"] == outcome["module_status"]
        assert meter.snapshot()["modules"] == {"M0": "reused", "M1": "reused", "M2": "reused"}
        assert ("M2" in meter.history) == (attempt == 2)
        meter.finish("passed")
        quality = meter.forecast_accuracy()["historical_total"]
        assert (quality["estimates"] > 0) == (attempt == 2)
        meter.save_history()
    support = tmp_path / "data/interim/synthetic_support.json"
    grid = pq.read_table(out / "grid_manifest.parquet").to_pylist()
    support.write_text(json.dumps([
        dict(grid_id=cell["grid_id"], vegetation_area_frac=0.9, native_exclude_frac=0,
             valid_landcover_years=20, baseline_land_cover="forest",
             phenology=[dict(year=y, valid_pixel_area_frac=1, valid_native_pixels=100,
                             segments=[[f"{y}-04-01", f"{y}-09-30"]]) for y in range(2015, 2021)])
        for cell in grid]), encoding="utf-8")
    manifest = tmp_path / params["downstream"]["supplement_manifest"]
    calls = []
    if native_support:
        from src.M3 import scr_prepare_native_support as native_m3

        native_file = tmp_path / "data/raw/synthetic_modis.hdf"
        native_file.write_bytes(b"synthetic native source")
        monkeypatch.setattr(native_m3, "native_support_sources", lambda root, cfg: [native_file])

        def build_support(paths, current_grid, cfg, bbox, report):
            calls.append(paths)
            assert current_grid == grid
            return json.loads(support.read_bytes()), {"grid_cells": len(grid)}

        monkeypatch.setattr(native_m3, "prepare_native_support", build_support)
    else:
        manifest.write_text(json.dumps({"grid_support": {
            "status": "accepted", "path": support.relative_to(tmp_path).as_posix(), "sha256": digest(support),
            "sources": [{"path": entries[0][0].as_posix(), "sha256": digest(tmp_path / entries[0][0])}],
        }}), encoding="utf-8")
        from src.M3 import scr_prepare_native_support as native_m3
        support_source = tmp_path / "data/raw/synthetic_modis.hdf"
        support_source.write_bytes(b"synthetic native source")
        monkeypatch.setattr(native_m3, "native_support_sources", lambda root, cfg: [support_source])
        def native_support_fixture(paths, native_grid, cfg, bbox, report):
            return ([dict(grid_id=row["grid_id"], vegetation_area_frac=1., native_exclude_frac=0.,
                valid_landcover_years=20, baseline_land_cover="grassland", phenology=[dict(year=y,
                valid_pixel_area_frac=1., valid_native_pixels=100, segments=[[f"{y}-04-01", f"{y}-09-30"]])
                for y in range(2015, 2021)]) for row in native_grid], {})
        monkeypatch.setattr(native_m3, "prepare_native_support", native_support_fixture)
    route1 = runner.run_module("route1", **options)
    m9_receipt = json.loads((Path(route1["downstream"]) / "M9" / "module_io.json").read_bytes())
    assert "precip_pentad_era5land__chirps20" not in m9_receipt["details"].get("vertical_missing_inputs", [])
    if not native_support:
        assert m9_receipt["details"]["gldas_native_grid"] == "computed"
        assert not m9_receipt["details"]["vertical_missing_inputs"]
    assert route1["module_status"]["M3"] == "passed"
    if native_support:
        m3 = Path(route1["downstream"]) / "M3"
        assert json.loads((m3 / "grid_support.json").read_bytes()) == json.loads(support.read_bytes())
        assert json.loads((m3 / "grid_support_audit.json").read_bytes())["grid_cells"] == len(grid)
        receipt = json.loads((m3 / "module_io.json").read_bytes())
        assert any(row["path"].endswith("synthetic_modis.hdf") for row in receipt["input_files"])
        assert not manifest.exists()
    from workflow.run_downstream import compute_module

    old_m3, _, _ = compute_module("M3", {path.stem: path for path in out.glob("*.parquet")},
                                 {"grid_support": support}, params, route1, {})
    for name, rows in old_m3.items():
        actual = pq.read_table(Path(route1["downstream"]) / "M3" / f"{name}.parquet")
        assert actual.to_pylist() == [{column: row.get(column) for column in actual.column_names} for row in rows]
    assert route1["module_status"]["M9"] == "descriptive_only"
    outputs = tmp_path / "outputs" / options["run_alias"]
    assert not (outputs / "figures/figure_manifest.json").exists()
    assert "M8" not in route1["module_status"]
    if not native_support:
        # 分别从早期和后期连续交接接力，检查重新计算范围。
        for endpoint, target in (("M2", "M3"), ("M3", "M4"), ("M4", "M5"), ("M5", "M6")):
            partial = {**options, "run_alias": f"2026-11-16_接力{endpoint}"}
            prepared_partial = runner.run_module("M0", freeze=True, inherit_from=options["run_alias"],
                                                 inherit_through=endpoint, **partial)
            assert prepared_partial["inheritance"]["inherit_through"] == endpoint
            replay_partial = runner.run_module(target, **partial)
            assert replay_partial["module_status"][target] in ("passed", "descriptive_only")
            directory = Path(replay_partial["downstream"])
            assert (directory / target / "module_io.json").is_file()
            assert not (directory / endpoint).exists()
    # 新身份只读继承M1–M6，运行M7时不得触发原始产品计算。
    inherited = {**options, "run_alias": "2026-11-16_继承验证"}
    prepared = runner.run_module("M0", freeze=True, inherit_from=options["run_alias"], **inherited)
    assert prepared["inheritance"]["source_run_id"] == route1["run_id"]
    # 清单已发布或状态更新被中断时，可重复登记而不重置既有状态。
    from workflow.run_era5land import update_status
    inherited_logs = tmp_path / "logs" / inherited["run_alias"]
    update_status(inherited_logs, "M4", "not_run")
    resumed = runner.run_module("M0", freeze=True, inherit_from=options["run_alias"], **inherited)
    assert resumed["inheritance"] == prepared["inheritance"]
    assert "M4,passed" in (inherited_logs / "module_status.csv").read_text(encoding="utf-8-sig")
    from workflow import run_downstream as downstream_runner
    with monkeypatch.context() as guard:
        def forbidden(*args, **kwargs):
            raise AssertionError("继承运行不得执行M1/M2")
        guard.setattr(downstream_runner, "run_era5land", forbidden)
        replay = runner.run_module("M7", **inherited)
    assert all(replay["module_status"][m] == route1["module_status"][m] for m in ("M1", "M2", "M3", "M4", "M5", "M6"))
    inherited_root = Path(replay["downstream"])
    assert (inherited_root / "M7/module_io.json").is_file()
    assert not (inherited_root / "M6").exists()
    wrong_variant = {**inherited, "variant": "main" if variant == "fixed_season" else "fixed_season"}
    with pytest.raises(ValueError, match="冻结身份与请求不匹配"):
        runner.run_module("M7", **wrong_variant)
    assert runner.run_module("full", **inherited)["module_status"]["M9"] == "descriptive_only"
    full = runner.run_module("full", **options)
    if params.get("q3_vertical"):
        assert full["module_status"]["M8"] == "descriptive_only"
        assert (outputs / "tables/q3_extended_event.csv").is_file()
        assert (outputs / "tables/q3_extended_curve.csv").is_file()
    else:
        assert full["module_status"]["M8"] == "exited"
        assert (outputs / "reports/route2_exit_report.md").is_file()
        assert (outputs / "tables/route2_sample_audit.csv").is_file()
    assert full["module_status"]["M9"] == "descriptive_only"
    if native_support:
        assert len(calls) == 1
        native_file.write_bytes(b"changed")
    else:
        support.write_text("[]", encoding="utf-8")
    if not native_support:
        with pytest.raises(ValueError, match="哈希不符|输入已变化"):
            runner.run_module("full", **options)
    else:
        # 已冻结模块的原始数据不再重新读取；交接产物仍核验。
        assert runner.run_module("full", **options)["module_status"]["M3"] == "passed"
    with (tmp_path / entries[0][0]).open("ab") as raw:
        raw.write(b"changed")
    assert runner.run_module("M2", **options)["module_status"]["M2"] == "passed"
    with (out / "grid_manifest.parquet").open("ab") as frozen_file:
        frozen_file.write(b"changed")
    with pytest.raises(ValueError, match="产物哈希不符"):
        runner.run_module("M2", **options)


def test_calendar_continuity():
    """U1 检查平闰年余日与跨年连续键。"""
    rows = pentad_calendar(2019, 2020, 73, 2000)
    assert rows[0]['t_abs'] == 19 * 73 + 1
    assert [rows[index]["n_days"] for index in (72, 145)] == [5, 6]
    assert rows[72]["next_t_abs"] == rows[73]["t_abs"]
    assert rows[73]["previous_t_abs"] == rows[72]["t_abs"]
    assert rows[-1]["next_t_abs"] is None
