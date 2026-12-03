"""使用冻结活跃候和格点清单生成 M6 的两张原生输入表。"""
from collections import defaultdict


def native_sources(root, params, missing):
    """列出本次前置需要读取的原始文件。"""
    raw = root / "data/raw"
    first,last = params["lai"]["complete_years"]
    modis = raw / "modis/MCD15A3H/V061"
    soil = raw / "soilgrids/v2.0"
    terrain = raw / "nasadem/HGT.001"
    sources = {}
    if "vegetation_grid_year" in missing:
        files = sorted(path for year in range(first, last + 1)
                       for path in modis.rglob(f"MCD15A3H.A{year}*.hdf"))
        if files:
            sources["vegetation_grid_year"] = files
    if "grid_static_covariates" in missing:
        layers = [soil/f"{variable}_{depth}cm_mean.tif" for variable in ("sand","clay")
                  for depth in ("0-5","5-15","15-30")]
        tiles = sorted(terrain.glob("NASADEM_HGT_*.zip"))
        if all(path.is_file() for path in layers) and tiles:
            sources["grid_static_covariates"] = layers + tiles
    return sources


def prepare_native_inputs(sources, tables, params, bbox, report, *, workers=1, native_stack_path=None,
                          native_failure_path=None):
    """按 M3 冻结的活跃候和空间支撑生成待发布记录。"""
    import pyarrow.parquet as pq
    import pyarrow as pa
    from src.M6.scr_prepare_static import static_covariates
    from src.M6.scr_prepare_vegetation import vegetation_years

    report("读取冻结格点", tables["grid_manifest"].name)
    grid = pq.read_table(tables["grid_manifest"]).to_pylist()
    if "grid_mask" in tables:
        covers = {r["grid_id"]: r.get("baseline_land_cover") for r in pq.read_table(tables["grid_mask"]).to_pylist()}
        grid = [dict(r,baseline_land_cover=covers.get(r["grid_id"])) for r in grid]
    result = {}
    if "grid_static_covariates" in sources:
        files = sources["grid_static_covariates"]
        result["grid_static_covariates"] = static_covariates(
            files[:6], files[6:], grid, bbox, params, report, workers=workers)
    if "vegetation_grid_year" in sources:
        report("读取 LAI 活跃候", "读取冻结候历")
        calendar = defaultdict(list)
        for row in pq.read_table(tables["time_pentad_calendar"]).to_pylist():
            calendar[row["year"]].append(row)
        for rows in calendar.values():
            rows.sort(key=lambda row:row["pentad"])
        active = defaultdict(list)
        columns = ["grid_id","year","pentad","phenology_mode"]
        report("读取 LAI 活跃候", "从冻结表筛选有效活跃候")
        active_table = pq.read_table(tables["grid_active_pentad"], columns=columns,
                                     filters=[("active_flag", "=", True)])
        total = active_table.num_rows
        done = 0
        for batch in active_table.to_batches(max_chunksize=8192):
            for row in batch.to_pylist():
                active[row["grid_id"],row["year"],row["phenology_mode"]].append(row["pentad"]-1)
            done += batch.num_rows
            report("读取 LAI 活跃候", "按格点、年份和物候方案整理", done=done, total=total, unit="记录")
        del active_table
        if len({key[2] for key in active})!=1:
            raise ValueError("M6 原生 LAI 需要 M3 提供唯一物候方案的有效活跃候。")
        included = {key[0] for key in active}
        result["lai_quality_audit"] = []
        result["lai_validation_series"] = []
        result["lai_validation_manifest"] = []
        stack_writer=None
        failure_writer=None
        if native_stack_path is not None:
            native_schema=pa.schema([("grid_id",pa.string()),("year",pa.int32()),("block_id",pa.string()),("phenology_mode",pa.string()),
                ("pixel_ids",pa.string()),("areas",pa.string()),("stack",pa.string()),("weights",pa.string()),
                ("active",pa.string()),("annual_valid",pa.bool_())])
            stack_writer=pq.ParquetWriter(native_stack_path,native_schema,compression="zstd")
        buffer=[]
        failure_buffer=[]
        if native_failure_path is not None:
            failure_schema=pa.schema([("grid_id",pa.string()),("year",pa.int32()),("tile",pa.string()),
                ("pixel_id",pa.int32()),("area_m2",pa.float64()),("n_observed",pa.int32()),
                ("n_failed",pa.int32()),("n_failed_short",pa.int32()),("n_failed_rank",pa.int32()),
                ("n_failed_numerical",pa.int32()),("denoise_method",pa.string()),
                ("denoise_version",pa.string()),("denoise_params_hash",pa.string())])
            failure_writer=pq.ParquetWriter(native_failure_path,failure_schema,compression="zstd")
        def save_stack(row):
            buffer.append(row)
            if len(buffer)>=8:  # 有界批次，避免全域原生序列进入内存。
                stack_writer.write_table(pa.Table.from_pylist(buffer,schema=native_schema))
                buffer.clear()
        def save_failure(row):
            failure_buffer.append(row)
            if len(failure_buffer)>=2048:
                failure_writer.write_table(pa.Table.from_pylist(failure_buffer,schema=failure_schema))
                failure_buffer.clear()
        try:
            result["vegetation_grid_year"] = vegetation_years(sources["vegetation_grid_year"],
                [row for row in grid if row["grid_id"] in included],bbox,calendar,active,params,report,
                audit_rows=result["lai_quality_audit"], validation_rows=result["lai_validation_series"],
                validation_manifest=result["lai_validation_manifest"],
                native_stack_sink=save_stack if stack_writer is not None else None,
                failure_sink=save_failure if failure_writer is not None else None)
            if buffer:
                stack_writer.write_table(pa.Table.from_pylist(buffer,schema=native_schema))
            if failure_buffer:
                failure_writer.write_table(pa.Table.from_pylist(failure_buffer,schema=failure_schema))
        finally:
            if stack_writer is not None:
                stack_writer.close()
            if failure_writer is not None:
                failure_writer.close()
    return result
