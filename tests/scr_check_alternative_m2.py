"""替代产品 M2 基础计算的 SOP 数值与缺测检查。"""

import numpy as np
import pytest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from src.M2.scr_prepare_alternative import (aggregate_precip_area, gldas_daily, gldas_pentad,
    chirps_pentad_batches, gldas_daily_timestamps, overlap_weights, precip_pentad, read_gldas_day,
    write_chirps_table)


@pytest.fixture
def short_tmp_path():
    """使用项目内短临时路径，避免 Windows 原生 I/O 路径长度限制。"""
    with TemporaryDirectory(prefix=".test_alt_", dir=Path(__file__).resolve().parent.parent) as path:
        yield Path(path)


def test_gldas_sop_units_and_missing():
    """区间速率乘秒，累计量不乘秒，根区与深层分开。"""
    state = {name: np.full((8, 1), value) for name, value in
             zip(("soil_0_10", "soil_10_40", "soil_40_100", "soil_100_200"), (10, 30, 60, 150))}
    flux = {name: np.full((8, 1), value) for name, value in
            zip(("rain_rate", "evap_rate", "surface_runoff", "subsurface_runoff"),
                (0.0001, 0.00002, 0.1, 0.05))}
    out = gldas_daily(state, flux, seconds_per_step=10800, steps_per_day=8)
    assert out["p_mm"][0] == pytest.approx(8.64)
    assert out["et_loss_mm"][0] == pytest.approx(1.728)
    assert out["runoff_mm"][0] == pytest.approx(1.2)
    assert out["balance_mm"][0] == pytest.approx(5.712)
    assert out["sm_0_100_mm"][0] == 100
    assert out["sm_deep_mm"][0] == 150
    flux["rain_rate"][0] = np.nan
    assert np.isnan(gldas_daily(state, flux, seconds_per_step=10800, steps_per_day=8)["p_mm"][0])


def test_chirps_area_and_missing():
    """按有效面积计算均值，覆盖不足保留缺失，负值报错。"""
    values = np.array([[1., 3., np.nan, 4.], [1., np.nan, np.nan, 4.]])
    out, coverage = aggregate_precip_area(values, [[1, 1, 1, 1]], [4], 0.7)
    assert out[0, 0] == pytest.approx(8 / 3)
    assert np.isnan(out[1, 0])
    assert list(coverage[:, 0]) == [0.75, 0.5]
    with pytest.raises(ValueError):
        aggregate_precip_area([[-1.]], [[1.]], [1], 0.7)
    out, coverage = aggregate_precip_area([[2.]], [[1.]], [2.], 0.7)
    assert np.isnan(out[0, 0]) and coverage[0, 0] == 0.5


def test_area_closure_tolerates_numeric_excess_only():
    """边界碎片的微小闭合误差可通过，真实超额仍报错。"""
    from scipy.sparse import csr_matrix

    weights = csr_matrix([[1., 1. + 1e-10]])
    out, coverage = aggregate_precip_area([[2., 6.], [2., np.nan]], weights, [2.], 0.7)
    assert coverage[:, 0].tolist() == [1., 0.5]
    assert out[0, 0] == pytest.approx(4.)
    assert np.isnan(out[1, 0])
    with pytest.raises(ValueError, match="源交叠面积超过目标面积"):
        aggregate_precip_area([[np.nan, np.nan]], [[1., 1.01]], [2.], 0.7)


def test_chirps_last_pentad_and_missing():
    """平闰年末候保留真实总量且缺一天时不计算。"""
    assert precip_pentad([0, 1, 2, 0, 3], requires_complete_days=True) == 6
    assert precip_pentad([0, 1, 2, 0, 3, 1], requires_complete_days=True) == 7
    assert np.isnan(precip_pentad([0, 1, np.nan, 0, 3], requires_complete_days=True))


def test_gldas_cross_day_and_year():
    """状态含当天零点；向后区间的末时次属于次日。"""
    states, fluxes = gldas_daily_timestamps(date(2020, 12, 31), step_hours=3, steps_per_day=8)
    assert states[0] == datetime(2020, 12, 31, 0)
    assert states[-1] == datetime(2020, 12, 31, 21)
    assert fluxes[0] == datetime(2020, 12, 31, 3)
    assert fluxes[-1] == datetime(2021, 1, 1, 0)


def test_spatial_overlap_respects_clipped_support_and_missing_source():
    """边界裁剪及源域不全均进入面积覆盖率。"""
    grid = [{"lat": 0.05, "lon": 0.05}, {"lat": 0.05, "lon": 0.15}]
    weights, area = overlap_weights(grid, [0.025, 0.075], [0.025, 0.075],
        native_resolution=0.05, target_resolution=0.1, rectangle_bbox=[0, 0, 0.2, 0.1],
        segmentize_deg=0.01)
    out, covered = aggregate_precip_area([[1., 1., 1., 1.]], weights, area, 0.7)
    assert covered[0, 0] == pytest.approx(1)
    assert covered[0, 1] == pytest.approx(0)
    assert out[0, 0] == pytest.approx(1)
    assert np.isnan(out[0, 1])


def test_float32_coordinates_do_not_create_overlapping_cells():
    """原生坐标 float32 量化误差不能造成虚假面积重叠。"""
    lat = np.array([42.975, 42.925], dtype=np.float32)
    lon = np.array([114.925, 114.975], dtype=np.float32)
    weights, area = overlap_weights([{"lat": 42.95, "lon": 114.95}], lat, lon,
        native_resolution=0.05, target_resolution=0.1,
        rectangle_bbox=[114.9, 42.9, 115.0, 43.0], segmentize_deg=0.01)
    _, coverage = aggregate_precip_area([[1., 1., 1., 1.]], weights, area, 0.7)
    assert coverage[0, 0] == pytest.approx(1, abs=3e-5)


def test_chirps_reader_leap_year_and_missing(tmp_path):
    """实格式合成年序列通过网格权重、闰年末候及日缺测规则。"""
    from netCDF4 import Dataset
    path = tmp_path / "rain.nc"
    with Dataset(path, "w") as f:
        for name, length in (("time", 366), ("latitude", 2), ("longitude", 2)):
            f.createDimension(name, length)
        time = f.createVariable("time", "i4", ("time",))
        time.units = "days since 2020-01-01 00:00:00"
        time[:] = np.arange(366)
        f.createVariable("latitude", "f8", ("latitude",))[:] = [0.075, 0.025]
        f.createVariable("longitude", "f8", ("longitude",))[:] = [0.025, 0.075]
        rain = f.createVariable("precip", "f4", ("time", "latitude", "longitude"), fill_value=-9999)
        rain.units = "mm/day"
        crs = f.createVariable("crs", "i4")
        crs.grid_mapping_name, crs.semi_major_axis, crs.inverse_flattening = "latitude_longitude", 6378137., 298.257223563
        rain[:] = 1
        rain[1, :, :] = -9999
    p = {"time": {"year_start": 2020, "year_end": 2020, "pentads_per_year": 73,
                  "index_base_year": 2000, "flux_requires_complete_days": True},
         "native_chirps": {"resolution_deg": 0.05}, "grid": {"resolution_deg": 0.1},
         "study_area": {"rectangle_bbox": [0, 0, 0.1, 0.1], "segmentize_deg": 0.01},
         "spatial": {"valid_area_min": 0.7}}
    batches = list(chirps_pentad_batches(path, [{"lat": 0.05, "lon": 0.05}], p))
    from src.M1.scr_audit_alternative import audit_chirps_netcdf
    audit = audit_chirps_netcdf(path, date(2020, 1, 1), date(2020, 12, 31), 0.05)
    assert audit["status"] == "native_checks_passed" and audit["missing_pixels"] == 4
    assert len(batches) == 73
    assert np.isnan(batches[0][1][0])
    assert batches[-1][0]["n_days"] == 6
    assert batches[-1][1][0] == pytest.approx(6)
    import pyarrow.parquet as pq
    out = tmp_path / "precip_pentad_era5land__chirps20.parquet"
    grid = [{"lat": 0.05, "lon": 0.05, "grid_id": "g1", "grid_version": "era5land_010"}]
    write_chirps_table(path, out, grid, p)
    rows = pq.read_table(out).to_pylist()
    assert len(rows) == 73 and rows[0]["p_mm"] is None
    assert rows[-1]["p_mm"] == pytest.approx(6) and rows[-1]["support_id"] == "own_full"
    with pytest.raises(FileExistsError):
        write_chirps_table(path, out, grid, p)


def test_gldas_reader_uses_next_midnight_for_flux(tmp_path):
    """九个合成原生文件验证时次、变量单位和跨日通量归属。"""
    from netCDF4 import Dataset
    start = date(2020, 12, 31)
    states, fluxes = gldas_daily_timestamps(start, step_hours=3, steps_per_day=8)
    names = {"SoilMoi0_10cm_inst": (10, "kg m-2"), "SoilMoi10_40cm_inst": (30, "kg m-2"),
             "SoilMoi40_100cm_inst": (60, "kg m-2"), "SoilMoi100_200cm_inst": (150, "kg m-2"),
             "Rainf_f_tavg": (0.0001, "kg m-2 s-1"), "Evap_tavg": (0.00002, "kg m-2 s-1"),
             "Qs_acc": (0.1, "kg m-2"), "Qsb_acc": (0.05, "kg m-2")}
    paths = {}
    source_dir = tmp_path / "data/raw/gldas"
    source_dir.mkdir(parents=True)
    for i, stamp in enumerate(sorted(set(states + fluxes))):
        path = source_dir / f"GLDAS_NOAH025_3H.A{stamp:%Y%m%d.%H%M}.021.nc4"
        paths[stamp] = path
        with Dataset(path, "w") as f:
            for name, size in (("time", 1), ("lat", 2), ("lon", 2)):
                f.createDimension(name, size)
            f.setncattr("tavg%20definision:", "past 3-hour average")
            f.setncattr("acc%20definision:", "past 3-hour accumulation")
            f.setncattr("inst%20definision:", "instantaneous")
            f.setncattr("source_dataset", "GLDAS_NOAH025_3H.2.1")
            f.setncattr("doi", "10.5067/E7TYRXPJKWOQ")
            time = f.createVariable("time", "i4", ("time",))
            time.units = "hours since 2020-12-31 00:00:00"
            time[:] = i * 3
            f.createVariable("lat", "f8", ("lat",))[:] = [35, 35.25]
            f.createVariable("lon", "f8", ("lon",))[:] = [105, 105.25]
            for name, (value, unit) in names.items():
                v = f.createVariable(name, "f8", ("time", "lat", "lon"), fill_value=-9999)
                v.units = unit
                v.cell_methods = "time: point" if name.endswith("_inst") else (
                    "time: mean" if name.endswith("_tavg") else "time: sum")
                v[:] = value * (2 if name == "Rainf_f_tavg" and i == 8 else 1)
    from src.M1.scr_audit_alternative import audit_gldas_file, audit_gldas_sequence
    from src.M1.scr_audit_era5land import digest
    audit, axes = audit_gldas_file(paths[states[0]], states[0])
    assert not audit["time_bounds_present"] and audit["fields"]["Rainf_f_tavg"]["negative"] == 0
    audit_gldas_file(paths[states[1]], states[1], axes)
    hashes = {path.relative_to(tmp_path).as_posix(): digest(path) for path in paths.values()}
    summary, records = audit_gldas_sequence(tmp_path, "data/raw/gldas", hashes, states[0], fluxes[-1],
        step_hours=3, resolution=0.25, bbox=[104.875, 34.875, 105.375, 35.375], digest=digest)
    assert summary["n_files"] == len(records) == 9
    assert summary["n_without_time_bounds"] == 9
    result, _ = read_gldas_day(start, paths, step_hours=3, steps_per_day=8)
    assert result["p_mm"][0, 0] == pytest.approx(9 * 0.0001 * 10800)
    assert result["sm_0_100_mm"][0, 0] == 100
    paths.pop(fluxes[-1])
    with pytest.raises(ValueError, match="缺少有效时次"):
        read_gldas_day(start, paths, step_hours=3, steps_per_day=8)


def test_gldas_pentad_state_gap_and_flux_complete():
    """候状态按最少有效日与最长缺口保留，通量缺任一日即缺失。"""
    state = ("sm_l1_mm", "sm_l2_mm", "sm_l3_mm", "sm_0_100_mm", "sm_deep_mm")
    flux = ("p_mm", "et_loss_mm", "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm")
    days = {name: np.ones((6, 1)) for name in state + flux}
    days["sm_deep_mm"][2:4] = np.nan
    days["p_mm"][1] = np.nan
    settings = {"state_min_valid_days": 4, "state_max_consecutive_missing_days": 2,
                "flux_requires_complete_days": True}
    out = gldas_pentad(days, settings)
    assert out["sm_deep_mm"][0] == pytest.approx(1)
    assert np.isnan(out["p_mm"][0])
    days["sm_deep_mm"][4] = np.nan
    assert np.isnan(gldas_pentad(days, settings)["sm_deep_mm"][0])


def test_gldas_writer_creates_main_and_native_support(short_tmp_path, monkeypatch):
    """合成年日数据同时形成主网格与原生网格候表，并保留缺少的 PET。"""
    tmp_path = short_tmp_path
    import pyarrow as pa
    import pyarrow.parquet as pq
    from src.M2 import scr_prepare_gldas
    from workflow.run_module import load_config, DEFAULT_CONFIG
    params = load_config(DEFAULT_CONFIG)
    params["time"].update(year_start=2021, year_end=2021)
    params["study_area"]["rectangle_bbox"] = [102, 34, 102.5, 34.5]
    params["study_area"]["segmentize_deg"] = 0.01
    axes = (np.array([34.125, 34.375], dtype=np.float32), np.array([102.125, 102.375], dtype=np.float32))
    names = ("sm_l1_mm", "sm_l2_mm", "sm_l3_mm", "sm_0_100_mm", "sm_deep_mm", "p_mm", "et_loss_mm",
             "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm")
    values = {name: np.ones((2, 2)) for name in names}
    monkeypatch.setattr(scr_prepare_gldas, "read_gldas_day", lambda *a, **kw: (values, axes))
    grid = pa.Table.from_pylist([{"grid_version": "era5land_010", "grid_id": "g1", "lon": 102.1,
                                  "lat": 34.1, "area_km2": 1., "block_id": "0:0"}])
    path = tmp_path / "grid.parquet"
    pq.write_table(grid, path)
    report = scr_prepare_gldas.prepare_gldas(tmp_path, tmp_path, params, [102, 34, 102.5, 34.5], path)
    assert report["pentads"] == 73 and report["native_grid_cells"] == 4
    table = pq.read_table(tmp_path / "grid_pentad_base_gldas21__gldas21.parquet")
    assert table.num_rows == 73
    assert table.to_pylist()[0]["p_mm"] == pytest.approx(5)
    assert table.to_pylist()[0]["pet_loss_mm"] is None
    assert pq.read_table(tmp_path / "grid_pentad_base_gldas_native_025.parquet").num_rows == 73 * 4
    native_rows = pq.read_table(tmp_path / "grid_manifest_gldas_native_025.parquet").to_pylist()
    latitude = native_rows[0]["lat"]
    expected_area = params["native_era5land"]["earth_radius_km"] ** 2 * np.deg2rad(.25) * (
        np.sin(np.deg2rad(latitude + .125)) - np.sin(np.deg2rad(latitude - .125)))
    assert native_rows[0]["area_km2"] == pytest.approx(expected_area, rel=1e-10)
    overlap = pq.read_table(tmp_path / "gldas_native_overlap.parquet").to_pylist()
    assert sum(row["fraction_of_target"] for row in overlap) == pytest.approx(1)
    rain_path = tmp_path / "rain.parquet"
    rain_schema = pa.schema([("grid_version", pa.string()), ("grid_id", pa.string()),
        ("support_id", pa.string()), ("t_abs", pa.int64()), ("year", pa.int64()),
        ("pentad", pa.int64()), ("p_mm", pa.float64()), ("valid_native_area_frac", pa.float64())])
    with pq.ParquetWriter(rain_path, rain_schema) as writer:
        for row in table.to_pylist():
            writer.write_table(pa.Table.from_pylist([{**{k: row[k] for k in
                ("grid_version", "grid_id", "support_id", "t_abs", "year", "pentad")},
                "p_mm": 3., "valid_native_area_frac": .95}], schema=rain_schema))
    combined = tmp_path / "combined.parquet"
    scr_prepare_gldas.combine_gldas_chirps(tmp_path / "grid_pentad_base_gldas21__gldas21.parquet", rain_path,
        tmp_path / "gldas_nonprecip_coverage.parquet", combined, params)
    combined_row = pq.read_table(combined).to_pylist()[0]
    assert combined_row["p_mm"] == 3 and combined_row["balance_mm"] == pytest.approx(-7)
    assert combined_row["valid_native_area_frac"] == pytest.approx(.95)

    # 复用相同主网格支撑；原生网格单独生成支撑并执行 M3–M5。
    import json
    from src.M3 import scr_prepare_native_support
    from workflow.run_gldas_downstream import prepare_gldas_handoffs
    def support_record(grid_id):
        return {"grid_id": grid_id, "vegetation_area_frac": 1., "native_exclude_frac": 0.,
                "valid_landcover_years": 21, "baseline_land_cover": "grassland",
                "phenology": [{"year": 2021, "valid_pixel_area_frac": 1., "valid_native_pixels": 100,
                               "segments": [["2021-04-01", "2021-09-30"]]}]}
    params["phenology"]["valid_years_min"] = 1
    monkeypatch.setattr(scr_prepare_native_support, "prepare_native_support",
        lambda sources, rows, cfg, bbox, callback: ([support_record(row["grid_id"]) for row in rows], {}))
    support_path = tmp_path / "support.json"
    support_path.write_text(json.dumps([support_record("g1")]), encoding="utf-8")
    schema = load_config(DEFAULT_CONFIG.parent / "schema_registry.yaml")["tables"]
    tables = {"grid_manifest": path, "grid_manifest_gldas_native_025": tmp_path / "grid_manifest_gldas_native_025.parquet",
        "grid_pentad_base_gldas21__gldas21": tmp_path / "grid_pentad_base_gldas21__gldas21.parquet",
        "grid_pentad_base_gldas_native_025": tmp_path / "grid_pentad_base_gldas_native_025.parquet",
        "grid_pentad_base_gldas21__chirps20": combined}
    stage = tmp_path / "m9_stage"
    stage.mkdir()
    results = prepare_gldas_handoffs(stage, tables, support_path, [tmp_path / "fake.hdf"], params,
        {"variant": "main", "product_combo": "era5land__era5land"}, {}, schema,
        [102, 34, 102.5, 34.5], None)
    assert set(results) == {f"{table}_{combo}" for table in ("event_master", "grid_pentad", "grid_manifest")
                            for combo in ("gldas21__gldas21", "gldas21__chirps20", "gldas_native_025")}
    assert pq.read_table(results["grid_pentad_gldas_native_025"]).num_rows == 73 * 4
    from workflow.run_downstream import compute_module, write_table
    main_tables = {}
    for name in ("event_master", "event_vertical_cohort", "q3_vertical_estimates"):
        main_tables[name] = tmp_path / f"{name}.parquet"
        write_table(main_tables[name], [], schema[name])
    results["precip_pentad_era5land__chirps20"] = rain_path
    matrix = load_config(DEFAULT_CONFIG.parent / "specification_matrix.yaml")
    output, status, details = compute_module("M9", main_tables, results, params,
        {"variant": "main", "product_combo": "era5land__era5land"}, matrix)
    assert status == "descriptive_only" and details["gldas_native_grid"] == "computed"
    assert output["q3_native_grid"]
    assert not details["vertical_missing_inputs"]


def test_gldas_nonempty_events_reach_m9(short_tmp_path, monkeypatch):
    """21 年合成气候态产生已知骤旱，并贯通替代产品 M3–M5 与 M9。"""
    import json
    import pyarrow as pa
    import pyarrow.parquet as pq
    from src.M2.scr_prepare_era5land import pentad_calendar
    from src.M3 import scr_prepare_native_support
    from src.M7.scr_vertical_estimates import estimate_vertical
    from src.M9.scr_product_cohort import product_cohort
    from workflow.run_downstream import compute_module, write_table
    from workflow.run_gldas_downstream import prepare_gldas_handoffs
    from workflow.run_module import DEFAULT_CONFIG, load_config

    root = short_tmp_path
    params = load_config(DEFAULT_CONFIG)
    params["block"]["bootstrap_n"] = 5
    schema = load_config(DEFAULT_CONFIG.parent / "schema_registry.yaml")["tables"]
    matrix = load_config(DEFAULT_CONFIG.parent / "specification_matrix.yaml")
    first, last = params["clim"]["base_window"]
    calendar = pentad_calendar(first, last, 73, params["time"]["index_base_year"])
    def records(grid_id, version):
        rows = []
        for period in calendar:
            year, pentad = period["year"], period["pentad"]
            water = 200. + 2 * (year - first)
            if year == 2015:
                water = {10: 213., 11: 209., 12: 205., 13: 201., 14: 220.}.get(pentad, water)
            p = 50. if year == 2015 and pentad == 13 else 2.
            rows.append({**period, "grid_id": grid_id, "grid_version": version, "support_id": "own_full",
                "product_code": "gldas21", "sm_0_100_mm": water, "sm_deep_mm": 100.,
                "sm_l1_mm": water / 3, "sm_l2_mm": water / 3, "sm_l3_mm": water / 3,
                "p_mm": p, "p_mm_per_day": p / period["n_days"], "p_5day_equivalent_mm": 5*p/period["n_days"],
                "et_loss_mm": 0., "runoff_surface_mm": 0., "runoff_subsurface_mm": 0.,
                "runoff_mm": 0., "balance_mm": p, "qc_status": "passed"})
        return rows
    main_grid = [{"grid_version": "era5land_010", "grid_id": "g", "lon": 105., "lat": 35.,
                  "area_km2": 100., "block_id": "0:0"}]
    native_grid = [{"grid_version": "gldas_native_025", "grid_id": "n", "lon": 105., "lat": 35.,
                    "area_km2": 600., "block_id": "0:0"}]
    tables = {}
    for name, rows in (("grid_manifest", main_grid), ("grid_manifest_gldas_native_025", native_grid),
        ("grid_pentad_base_gldas21__gldas21", records("g", "era5land_010")),
        ("grid_pentad_base_gldas21__chirps20", records("g", "era5land_010")),
        ("grid_pentad_base_gldas_native_025", records("n", "gldas_native_025"))):
        tables[name] = root / f"{name}.parquet"
        pq.write_table(pa.Table.from_pylist(rows), tables[name])
    def support(grid_id):
        return {"grid_id": grid_id, "vegetation_area_frac": 1., "native_exclude_frac": 0.,
            "valid_landcover_years": 21, "baseline_land_cover": "grassland", "phenology": [
            {"year": year, "valid_pixel_area_frac": 1., "valid_native_pixels": 100,
             "segments": [[f"{year}-01-01", f"{year}-12-31"]]} for year in range(first, last+1)]}
    support_file = root / "support.json"
    support_file.write_text(json.dumps([support("g")]), encoding="utf-8")
    monkeypatch.setattr(scr_prepare_native_support, "prepare_native_support",
        lambda sources, grid, cfg, bbox, callback: ([support("n")], {}))
    stage = root / "m9_stage"
    stage.mkdir()
    alternate = prepare_gldas_handoffs(stage, tables, support_file, [root/"fake.hdf"], params,
        {"variant": "main", "product_combo": params["products"]["main"]}, matrix, schema,
        [102, 34, 115, 41], None)
    events = pq.read_table(alternate["event_master_gldas21__gldas21"]).to_pylist()
    assert any(e["year"] == 2015 and e["t_s_pentad"] == 10 for e in events)
    native_events = pq.read_table(alternate["event_master_gldas_native_025"]).to_pylist()
    assert any(e["year"] == 2015 and e["t_s_pentad"] == 10 for e in native_events)
    pentads = pq.read_table(alternate["grid_pentad_gldas21__gldas21"]).to_pylist()
    pentads.sort(key=lambda row: (row["grid_version"], row["grid_id"], row["support_id"], row["t_abs"]))
    cohort = product_cohort(events, pentads, main_grid, params, "gldas21__gldas21")
    main_events = [dict(e, episode_id="main:"+e["episode_id"], product=params["products"]["main"],
                        soil_product="era5land", precip_product="era5land") for e in events]
    main_cohort = [dict(row, episode_id="main:"+row["episode_id"]) for row in cohort]
    main_tables = {}
    for name, rows in (("event_master", main_events), ("event_vertical_cohort", main_cohort),
                       ("q3_vertical_estimates", estimate_vertical(main_cohort, params))):
        main_tables[name] = root / f"main_{name}.parquet"
        write_table(main_tables[name], rows, schema[name])
    main_tables["gldas_native_overlap"] = root / "native_overlap.parquet"
    pq.write_table(pa.Table.from_pylist([{"grid_id": "g", "native_gldas_grid_id": "n"}]),
                   main_tables["gldas_native_overlap"])
    output, _, details = compute_module("M9", main_tables, alternate, params,
        {"variant": "main", "product_combo": params["products"]["main"]}, matrix)
    assert details["gldas_native_grid"] == "computed"
    assert any(row["n_match"] > 0 for row in output["cross_product_match_summary"])
    assert any(row["n_native_grid"] == 1 for row in output["q3_native_grid"])
    assert any(row["n_native_grid"] == 1 for row in output["q3_cross_product"]
               if row["product_combo"] == "gldas21__gldas21")


def test_chirps_hash_failure_is_recorded_and_blocks_m2(short_tmp_path, monkeypatch):
    """原生来源哈希错误须产生失败回执，不能静默跳过或进入 M2。"""
    import json
    import shutil
    import yaml
    from src.M1 import scr_audit_era5land
    from workflow import run_era5land
    from workflow.run_module import DEFAULT_CONFIG, load_config
    root = short_tmp_path
    (root / "config").mkdir()
    shutil.copy2(DEFAULT_CONFIG.parent / "schema_registry.yaml", root / "config/schema_registry.yaml")
    params = load_config(DEFAULT_CONFIG)
    params["native_chirps"]["source_path"] = "data/raw/chirps.nc"
    raw = root / params["native_chirps"]["source_path"]
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"changed")
    evidence = root / params["native_chirps"]["evidence"]
    evidence.parent.mkdir(parents=True)
    evidence.write_text(yaml.safe_dump({"status": "verified", "product": "chirps20",
        "path": params["native_chirps"]["source_path"], "sha256": "0" * 64,
        "source_url": "fixture", "download_date": "2026-01-01", "license": "fixture"}), encoding="utf-8")
    output, logs = root / "outputs/run", root / "logs/run"
    logs.mkdir(parents=True)
    (logs / "module_status.csv").write_text("module_id,status\nM1,not_run\nM2,not_run\n", encoding="utf-8")
    record = {"run_id": "test", "params_hash": "p", "code_hash": "c"}
    monkeypatch.setattr(run_era5land, "frozen_context", lambda *a, **kw: (record, {}, output, logs, [102, 34, 115, 41]))
    monkeypatch.setattr(scr_audit_era5land, "audit_era5land", lambda *a, **kw: ([], [], [], []))
    plan = {"product_combo": "era5land__era5land", "variant": "main", "resume": True,
            "run_alias": "run", "modules": ["M0", "M1", "M2"]}
    result = run_era5land.run_era5land(root, plan, DEFAULT_CONFIG, params, load_config, None)
    assert result["module_status"]["M1"] == "failed" and "M2" not in result["module_status"]
    receipt = json.loads((logs / "module_io_M1.json").read_text(encoding="utf-8"))
    audit = json.loads((output / "reports/m1_chirps_native_audit.json").read_text(encoding="utf-8"))
    assert receipt["status"] == audit["status"] == "failed" and "哈希" in audit["reason"]
