"""脚本名：scr_prepare_gldas.py（M2 · GLDAS 日候与空间支持）。

功能简介：将 M1 验收的 GLDAS 三小时子集转换到主网格和原生网格。
作者：Codex。版本：v0.1.0。
读取数据：经统一入口验收的原生文件、主网格和冻结参数。
生成数据：调用方暂存目录内的两套网格与候表。
其他文件：哈希、回执和原子发布由统一入口负责。
运行示例：python -m workflow.run_module M2 --run-alias 2026-12-04_主分析。
退出码：由统一入口定义。
"""
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from src.M2.scr_clip_study_area import clip_grid
from src.M2.scr_prepare_alternative import (aggregate_precip_area, gldas_daily_timestamps,
                                             gldas_pentad, overlap_weights, read_gldas_day)
from src.M2.scr_prepare_era5land import pentad_calendar, spatial_grid


def native_grid(axes, params, bbox, geometry):
    """构造 GLDAS 原生格点，沿用项目研究区裁剪和空间块规则。"""
    # 原生坐标常为 float32；球面面积必须先转换为 float64 再做三角运算。
    lat, lon = (np.asarray(axis, dtype=np.float64) for axis in axes)
    cfg = deepcopy(params)
    resolution = params["native_gldas"]["resolution_deg"]
    cfg["grid"]["resolution_deg"] = resolution
    version = params["products"]["native_grid"]
    _, _, rows = spatial_grid(lat, lon, bbox, resolution, params["native_era5land"]["earth_radius_km"], version)
    _, rows = clip_grid(rows, geometry, cfg)
    west, south, east, north = bbox
    lat0, lon0 = np.deg2rad((south + north) / 2), (west + east) / 2
    radius, size = params["native_era5land"]["earth_radius_km"], params["block"]["km"]
    for row in rows:
        latitude, dlon = np.deg2rad(row["lat"]), np.deg2rad(row["lon"] - lon0)
        factor = np.sqrt(2 / (1 + np.sin(lat0)*np.sin(latitude) + np.cos(lat0)*np.cos(latitude)*np.cos(dlon)))
        x = radius*factor*np.cos(latitude)*np.sin(dlon)
        y = radius*factor*(np.cos(lat0)*np.sin(latitude)-np.sin(lat0)*np.cos(latitude)*np.cos(dlon))
        row["block_id"] = f"{int(np.floor(x/size))}:{int(np.floor(y/size))}"
        row["native_gldas_grid_id"] = row["grid_id"]
    return rows


def prepare_gldas(source_dir, stage, params, bbox, main_grid_path, *, study_geometry=None, progress=None):
    """生成 GLDAS 主空间支撑和原生空间支撑的候数据；调用方负责验证与发布。"""
    source_dir, stage = Path(source_dir), Path(stage)
    grid_table = pq.read_table(main_grid_path)
    main = grid_table.to_pylist()
    time_cfg, cfg = params["time"], params["native_gldas"]
    calendar = pentad_calendar(time_cfg["year_start"], time_cfg["year_end"],
                               time_cfg["pentads_per_year"], time_cfg["index_base_year"])
    def load(day):
        states, fluxes = gldas_daily_timestamps(day, step_hours=cfg["step_hours"],
                                                steps_per_day=24 // cfg["step_hours"])
        paths = {t: source_dir / f"GLDAS_NOAH025_3H.A{t:%Y%m%d.%H%M}.021.nc4" for t in set(states + fluxes)}
        return read_gldas_day(day, paths, step_hours=cfg["step_hours"],
                              steps_per_day=24 // cfg["step_hours"])

    first_day = date(time_cfg["year_start"], 1, 1)
    first_values, axes = load(first_day)
    native = native_grid(axes, params, bbox, study_geometry)
    pq.write_table(pa.Table.from_pylist(native, schema=grid_table.schema), stage / "grid_manifest_gldas_native_025.parquet")
    weights = {}
    for name, grid in (("main", main), ("native", native)):
        weights[name] = overlap_weights(grid, *axes, native_resolution=cfg["resolution_deg"],
            target_resolution=params["grid"]["resolution_deg"] if name == "main" else cfg["resolution_deg"],
            rectangle_bbox=bbox,
            segmentize_deg=params["study_area"]["segmentize_deg"], study_geometry=study_geometry)
    # 保留每个主网格对全部原生格点的面积贡献，避免将重网格行数当作独立信息。
    native_keys = {(round(float(row["lat"]), 8), round(float(row["lon"]), 8)): row["grid_id"] for row in native}
    matrix, target = weights["main"]
    coo = matrix.tocoo()
    lat, lon = axes
    links = []
    for target_i, source_i, area in zip(coo.row, coo.col, coo.data):
        y, x = divmod(int(source_i), len(lon))
        key = (round(float(lat[y]), 8), round(float(lon[x]), 8))
        if key not in native_keys:
            raise ValueError("主网格交叠的 GLDAS 原生格点未进入原生支撑。")
        links.append({"grid_version": main[target_i]["grid_version"], "grid_id": main[target_i]["grid_id"],
            "native_grid_version": params["products"]["native_grid"], "native_gldas_grid_id": native_keys[key],
            "overlap_area_km2": float(area * params["native_era5land"]["earth_radius_km"] ** 2),
            "fraction_of_target": float(area / target[target_i])})
    link_schema = pa.schema([("grid_version", pa.string()), ("grid_id", pa.string()),
        ("native_grid_version", pa.string()), ("native_gldas_grid_id", pa.string()),
        ("overlap_area_km2", pa.float64()), ("fraction_of_target", pa.float64())])
    pq.write_table(pa.Table.from_pylist(links, schema=link_schema), stage / "gldas_native_overlap.parquet")
    names = ("sm_l1_mm", "sm_l2_mm", "sm_l3_mm", "sm_0_100_mm", "sm_deep_mm", "p_mm", "et_loss_mm",
             "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm")
    schema = pa.schema([("product_code", pa.string()), ("grid_version", pa.string()), ("grid_id", pa.string()),
        ("t_abs", pa.int64()), ("year", pa.int64()), ("pentad", pa.int64()), ("support_id", pa.string()),
        ("start_date", pa.date32()), ("end_date", pa.date32()), ("n_days", pa.int64()),
        *[(name, pa.float64()) for name in ("sm_0_100_mm", "sm_deep_mm", "sm_l1_mm", "sm_l2_mm", "sm_l3_mm",
            "p_mm", "p_mm_per_day", "p_5day_equivalent_mm", "et_loss_mm", "pet_loss_mm",
            "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm", "t2m_c")],
        ("state_valid_days", pa.int64()), ("state_max_consecutive_missing_days", pa.int64()),
        ("flux_complete_flag", pa.bool_()), ("valid_native_area_frac", pa.float64()),
        ("qc_status", pa.string()), ("missing_reason", pa.string())])
    destinations = {"main": stage / "grid_pentad_base_gldas21__gldas21.parquet",
                    "native": stage / "grid_pentad_base_gldas_native_025.parquet"}
    coverage_schema = pa.schema([("grid_version", pa.string()), ("grid_id", pa.string()),
        ("support_id", pa.string()), ("t_abs", pa.int64()), ("valid_native_area_frac", pa.float64())])
    from contextlib import ExitStack
    with ExitStack() as stack:
        writers = {name: stack.enter_context(pq.ParquetWriter(path, schema)) for name, path in destinations.items()}
        other_writer = stack.enter_context(pq.ParquetWriter(stage / "gldas_nonprecip_coverage.parquet", coverage_schema))
        for index, period in enumerate(calendar):
            daily = {key: {field: [] for field in names} for key in weights}
            cover = {key: [] for key in weights}
            cover_nonprecip = []
            for offset in range(period["n_days"]):
                day = period["start_date"] + timedelta(days=offset)
                values, current_axes = (first_values, axes) if day == first_day else load(day)
                if any(not np.array_equal(a, b) for a, b in zip(axes, current_axes)):
                    raise ValueError("GLDAS 日文件间原生网格发生变化。")
                for key, (matrix, target) in weights.items():
                    daily_cover = []
                    nonprecip_cover = []
                    for field in names:
                        result, fraction = aggregate_precip_area(values[field].reshape(1, -1), matrix, target,
                            params["spatial"]["valid_area_min"], require_nonnegative=field not in {"et_loss_mm", "balance_mm"})
                        daily[key][field].append(result[0])
                        daily_cover.append(fraction[0])
                        if field not in {"p_mm", "balance_mm"}:
                            nonprecip_cover.append(fraction[0])
                    cover[key].append(np.minimum.reduce(daily_cover))
                    if key == "main":
                        cover_nonprecip.append(np.minimum.reduce(nonprecip_cover))
            for key, grid in (("main", main), ("native", native)):
                values = gldas_pentad({name: np.stack(days) for name, days in daily[key].items()}, time_cfg)
                frac = np.min(np.stack(cover[key]), axis=0)
                complete = np.isfinite(values["sm_0_100_mm"]) & np.isfinite(values["sm_deep_mm"]) & values["flux_complete_flag"]
                n = len(grid)
                columns = {"product_code": ["gldas21"] * n, "grid_version": [r["grid_version"] for r in grid],
                    "grid_id": [r["grid_id"] for r in grid], "support_id": ["own_full"] * n,
                    **{field: [period[field]] * n for field in ("t_abs", "year", "pentad", "start_date", "end_date", "n_days")},
                    **{field: pa.array(value, from_pandas=True) for field, value in values.items()},
                    "pet_loss_mm": [None] * n, "t2m_c": [None] * n, "valid_native_area_frac": frac,
                    "qc_status": np.where(complete, "passed", "missing"),
                    "missing_reason": np.where(complete, "", "原生时段或空间覆盖缺失")}
                writers[key].write_table(pa.table({field.name: columns[field.name] for field in schema}, schema=schema))
                if key == "main":
                    other_writer.write_table(pa.table({"grid_version": [r["grid_version"] for r in grid],
                        "grid_id": [r["grid_id"] for r in grid], "support_id": ["own_full"] * n,
                        "t_abs": [period["t_abs"]] * n,
                        "valid_native_area_frac": np.min(np.stack(cover_nonprecip), axis=0)}, schema=coverage_schema))
            if progress:
                progress(index + 1, len(calendar), f"{period['year']} 第{period['pentad']}候")
    return {"native_grid_cells": len(native), "main_grid_cells": len(main), "pentads": len(calendar),
            "pet_and_temperature": "原生子集未提供，保留缺失"}


def combine_gldas_chirps(gldas_path, chirps_path, coverage_path, destination, params):
    """在一致的主格点和候键上替换降水，重新计算水量平衡并保留缺失。"""
    gl, rain, support = (pq.ParquetFile(path) for path in (gldas_path, chirps_path, coverage_path))
    if gl.num_row_groups != rain.num_row_groups or gl.num_row_groups != support.num_row_groups:
        raise ValueError("GLDAS 与 CHIRPS 候批次数不一致。")
    keys = ("grid_version", "grid_id", "support_id", "t_abs", "year", "pentad")
    with pq.ParquetWriter(destination, gl.schema_arrow) as writer:
        for group in range(gl.num_row_groups):
            left, right = gl.read_row_group(group).to_pylist(), rain.read_row_group(group).to_pylist()
            cov = support.read_row_group(group).to_pylist()
            if len(left) != len(right) or len(left) != len(cov):
                raise ValueError("GLDAS 与 CHIRPS 候批次行数不一致。")
            for row, other, fraction in zip(left, right, cov):
                if any(row[key] != other[key] for key in keys):
                    raise ValueError("GLDAS 与 CHIRPS 格点或候键不一致。")
                if any(row[key] != fraction[key] for key in ("grid_version", "grid_id", "support_id", "t_abs")):
                    raise ValueError("GLDAS 非降水空间支撑与候键不一致。")
                p = other["p_mm"]
                row["valid_native_area_frac"] = min(fraction["valid_native_area_frac"], other["valid_native_area_frac"])
                row["p_mm"] = p
                row["p_mm_per_day"] = None if p is None else p / row["n_days"]
                row["p_5day_equivalent_mm"] = None if p is None else 5 * p / row["n_days"]
                et, runoff = row["et_loss_mm"], row["runoff_mm"]
                row["balance_mm"] = None if p is None or et is None or runoff is None else p - et - runoff
                fields = ("p_mm", "et_loss_mm", "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm")
                row["flux_complete_flag"] = all(row[name] is not None for name in fields)
                complete = (row["flux_complete_flag"] and row["sm_0_100_mm"] is not None
                            and row["sm_deep_mm"] is not None and row["valid_native_area_frac"] is not None
                            and row["valid_native_area_frac"] >= params["spatial"]["valid_area_min"])
                row["qc_status"] = "passed" if complete else "missing"
                row["missing_reason"] = "" if complete else "替代降水或原生状态、通量覆盖缺失"
            writer.write_table(pa.Table.from_pylist(left, schema=gl.schema_arrow))
