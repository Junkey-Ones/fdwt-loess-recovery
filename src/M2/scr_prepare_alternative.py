"""脚本名：scr_prepare_alternative.py（M2 · 替代产品基础归约）

功能简介：提供 CHIRPS 面积归约及 GLDAS 三小时时段到日值的计算。
作者：Codex
版本：v0.1.0
读取数据：调用方提供的原生数值、已验收时段及冻结配置。
生成数据：日候数组，以及调用方指定的暂存降水表；不发布生产交接。
其他文件：无。
运行示例：由统一入口的 M2 产品适配器调用。
退出码：由统一入口定义。

CHIRPS 和 GLDAS 计算由统一入口调度，须通过相应 M1 验收。
"""

import numpy as np
from datetime import datetime, timedelta

# technical constant：独立细分和投影边界碎片所产生的面积闭合误差。
_AREA_CLOSURE_RTOL = 1e-9


def precip_pentad(days, *, requires_complete_days):
    """合并已按候历排序的逐日降水；任一日缺失则该格点的候值缺失。"""
    days = np.asarray(days, dtype=float)
    if days.ndim < 1 or not len(days) or not requires_complete_days:
        raise ValueError("必须提供非空日序列并启用完整日规则。")
    if np.any(np.isfinite(days) & (days < 0)):
        raise ValueError("候输入含负降水。")
    return np.where(np.isfinite(days).all(axis=0), np.sum(days, axis=0), np.nan)


def gldas_daily_timestamps(day, *, step_hours, steps_per_day):
    """生成日状态与向后区间通量的 UTC 有效时间，含次日零点。"""
    if step_hours <= 0 or step_hours * steps_per_day != 24:
        raise ValueError("GLDAS 时次必须完整覆盖一天。")
    origin = datetime.combine(day, datetime.min.time())
    step = timedelta(hours=step_hours)
    return ([origin + i * step for i in range(steps_per_day)],
            [origin + (i + 1) * step for i in range(steps_per_day)])


def overlap_weights(grid, latitudes, longitudes, *, native_resolution, target_resolution,
                    rectangle_bbox, segmentize_deg, study_geometry=None):
    """在单位球等积面建立目标格点与规则原生格点的稀疏交叠面积矩阵。

    原生格点以中心坐标和相同经纬度分辨率定义；目标格点须与已冻结
    grid_manifest 同序。所有面积为球面立体角，边界格点裁至研究区。
    """
    import shapely
    from scipy.sparse import csr_matrix
    from src.M2.scr_clip_study_area import equal_area_geometry

    latitudes = np.asarray(latitudes, dtype=float)
    longitudes = np.asarray(longitudes, dtype=float)
    if (not grid or latitudes.ndim != 1 or longitudes.ndim != 1 or native_resolution <= 0
            or target_resolution <= 0 or segmentize_deg <= 0 or not np.isfinite(latitudes).all()
            or not np.isfinite(longitudes).all() or len(set(latitudes)) != len(latitudes)
            or len(set(longitudes)) != len(longitudes)):
        raise ValueError("网格坐标或分辨率无效。")
    def regular_axis(axis):
        if len(axis) < 2:
            return axis
        direction = 1 if axis[-1] > axis[0] else -1
        increments = np.arange(len(axis)) * (direction * native_resolution)
        origin = np.mean(axis - increments)
        reconstructed = origin + increments
        # 坐标可能用 float32 保存；仅纠正远小于像元尺度的量化误差。
        if np.max(np.abs(axis - reconstructed)) > native_resolution * 1e-4:
            raise ValueError("原生坐标与登记的规则网格不符。")
        return reconstructed
    latitudes, longitudes = regular_axis(latitudes), regular_axis(longitudes)
    rectangle = shapely.box(*rectangle_bbox)
    region = rectangle if study_geometry is None else rectangle.intersection(shapely.geometry.shape(study_geometry))
    if region.is_empty or not region.is_valid:
        raise ValueError("冻结研究区为空或几何无效。")
    half_target, half_source = target_resolution / 2, native_resolution / 2
    rows, columns, weights, target_areas = [], [], [], []
    for i, item in enumerate(grid):
        x, y = float(item["lon"]), float(item["lat"])
        target = shapely.box(x-half_target, y-half_target, x+half_target, y+half_target).intersection(region)
        if target.is_empty:
            raise ValueError("已登记目标格点不在研究区。")
        # 以冻结精度细分，避免曲线投影造成边界面积偏差。
        project = lambda geom: equal_area_geometry(geom, 1, segmentize_deg)
        area = project(target).area
        target_areas.append(area)
        west, south, east, north = target.bounds
        iy = np.flatnonzero((latitudes + half_source > south) & (latitudes - half_source < north))
        ix = np.flatnonzero((longitudes + half_source > west) & (longitudes - half_source < east))
        for j in iy:
            for k in ix:
                source = shapely.box(longitudes[k]-half_source, latitudes[j]-half_source,
                                     longitudes[k]+half_source, latitudes[j]+half_source)
                part = target.intersection(source)
                if not part.is_empty:
                    overlap = project(part).area
                    if overlap > 0:
                        rows.append(i)
                        columns.append(int(j * len(longitudes) + k))
                        weights.append(overlap)
    matrix = csr_matrix((weights, (rows, columns)), shape=(len(grid), len(latitudes)*len(longitudes)))
    return matrix, np.asarray(target_areas)


def aggregate_precip_area(values, weights, target_area, min_valid_fraction, *, require_nonnegative=True):
    """按实际交叠面积汇总日降水；无效覆盖不足的目标格点返回缺失。

    values 的末轴是原生格点，weights 的行是目标格点、列是原生格点。
    target_area 是完整目标面积，缺少源数据的面积计入分母。
    """
    values = np.asarray(values, dtype=float)
    from scipy.sparse import issparse

    weights = weights.astype(float) if issparse(weights) else np.asarray(weights, dtype=float)
    total = np.asarray(target_area, dtype=float)
    if weights.ndim != 2 or values.shape[-1] != weights.shape[1]:
        raise ValueError("降水和面积权重维度不一致。")
    data = weights.data if issparse(weights) else weights
    if not 0 <= min_valid_fraction <= 1 or not np.isfinite(data).all() or (data < 0).any():
        raise ValueError("面积权重或覆盖阈值无效。")
    if require_nonnegative and np.any(np.isfinite(values) & (values < 0)):
        raise ValueError("降水存在未识别的负值，须先完成原生缺测审计。")
    if total.shape != (weights.shape[0],) or not np.isfinite(total).all() or (total <= 0).any():
        raise ValueError("目标格点面积必须为正。")
    relative_excess = np.asarray(weights.sum(axis=1)).ravel() / total - 1
    excessive = relative_excess > _AREA_CLOSURE_RTOL
    if excessive.any():
        index = int(np.argmax(relative_excess))
        raise ValueError(f"源交叠面积超过目标面积：{excessive.sum()} 个目标格点超限，"
                         f"最大相对超差 {relative_excess[index]:.3g}（格点行索引 {index}）。")
    valid = np.isfinite(values)
    covered = valid.astype(float) @ weights.T
    weighted = np.where(valid, values, 0) @ weights.T
    coverage = np.minimum(covered / total, 1.0)
    return np.divide(weighted, covered, out=np.full_like(weighted, np.nan),
                     where=(covered > 0) & (coverage >= min_valid_fraction)), coverage


def chirps_pentad_batches(path, grid, params, *, study_geometry=None, day_offset=0, spatial_method="mean",
                          weight_cache=None):
    """读取已验收 CHIRPS 日 NetCDF，逐候返回与主网格同序的降水和覆盖率。

    调用方须提供 M1 接受的源文件、实际冻结研究区和 M2 格点；本函数
    不登记或发布产物。候日完整、单位、坐标和负值均严格核对。
    """
    from netCDF4 import Dataset, num2date
    from src.M2.scr_prepare_era5land import pentad_calendar

    time = params["time"]
    calendar = pentad_calendar(time["year_start"], time["year_end"],
                               time["pentads_per_year"], time["index_base_year"])
    with Dataset(path) as source:
        if not {"precip", "time", "latitude", "longitude"}.issubset(source.variables):
            raise ValueError("CHIRPS 源文件缺少登记变量。")
        field = source["precip"]
        if field.dimensions != ("time", "latitude", "longitude") or getattr(field, "units", "") != "mm/day":
            raise ValueError("CHIRPS 变量维度或单位不符合日降水契约。")
        axis = source["time"]
        actual = num2date(axis[:], axis.units, calendar=getattr(axis, "calendar", "standard"))
        dates = [(v.year, v.month, v.day) for v in actual]
        if len(set(dates)) != len(dates):
            raise ValueError("CHIRPS 时间轴有重复日。")
        lookup = {day: i for i, day in enumerate(dates)}
        lat = np.asarray(source["latitude"][:], dtype=float)
        lon = np.asarray(source["longitude"][:], dtype=float)
        if len(lat) < 2 or len(lon) < 2:
            raise ValueError("CHIRPS 网格轴不足以验证分辨率。")
        native_resolution = float(params["native_chirps"]["resolution_deg"])
        identity = (tuple((row["grid_version"], row["grid_id"], row["lon"], row["lat"]) for row in grid),
                    native_resolution, params["grid"]["resolution_deg"],
                    tuple(params["study_area"]["rectangle_bbox"]), params["study_area"]["segmentize_deg"], study_geometry)
        if weight_cache is not None and weight_cache:
            if (weight_cache["identity"] != identity or not np.array_equal(weight_cache["lat"], lat)
                    or not np.array_equal(weight_cache["lon"], lon)):
                raise ValueError("CHIRPS 权重缓存与当前网格或研究区不一致。")
            weights, target = weight_cache["weights"], weight_cache["target"]
        else:
            weights, target = overlap_weights(grid, lat, lon,
                native_resolution=native_resolution, target_resolution=params["grid"]["resolution_deg"],
                rectangle_bbox=params["study_area"]["rectangle_bbox"],
                segmentize_deg=params["study_area"]["segmentize_deg"], study_geometry=study_geometry)
            if weight_cache is not None:
                weight_cache.update(identity=identity, lat=lat.copy(), lon=lon.copy(), weights=weights, target=target)
        for period in calendar:
            count = period["n_days"]
            first = period["start_date"]
            expected = [first + timedelta(days=i + day_offset) for i in range(count)]
            indices = [lookup.get((day.year, day.month, day.day)) for day in expected]
            if day_offset and any(i is None for i in indices):
                yield period, np.full(len(grid), np.nan), np.zeros((count, len(grid)))
                continue
            if any(i is None for i in indices) or indices != list(range(indices[0], indices[0] + count)):
                raise ValueError(f"CHIRPS 日期缺失或顺序异常：{first}")
            native = np.ma.filled(field[indices[0]:indices[0] + count], np.nan).reshape(count, -1)
            daily, coverage = aggregate_precip_area(native, weights, target, params["spatial"]["valid_area_min"])
            if spatial_method == "mean":
                total = precip_pentad(daily, requires_complete_days=time["flux_requires_complete_days"])
            elif spatial_method == "max_pixel":
                # 先对每个原生像元求完整候总量，再选取交叠面积达到门槛的最大值。
                totals = precip_pentad(native, requires_complete_days=True)
                complete = np.isfinite(totals)
                complete_coverage = np.asarray(weights @ complete.astype(float)).ravel() / target
                threshold = params["robustness"]["chirps_max_pixel_min_target_fraction"]
                if not 0 < threshold <= 1:
                    raise ValueError("最大像元的目标面积占比门槛必须在 0 与 1 之间。")
                total = np.full(len(grid), np.nan)
                for index in range(len(grid)):
                    start, end = weights.indptr[index:index + 2]
                    eligible = weights.indices[start:end][weights.data[start:end] / target[index] >= threshold]
                    if (eligible.size and complete[eligible].all()
                            and complete_coverage[index] >= params["spatial"]["valid_area_min"]):
                        total[index] = np.max(totals[eligible])
                coverage = np.minimum(coverage, complete_coverage[None, :])
            else:
                raise ValueError(f"未知 CHIRPS 空间汇总方法：{spatial_method}")
            yield period, total, coverage


def write_chirps_table(source, destination, grid, params, *, study_geometry=None, day_offset=0,
                       spatial_method="mean", weight_cache=None):
    """向调用方提供的暂存目录写出 M9 降水表；不得覆盖已有文件。

    来源验收、输入哈希、运行身份、暂存目录发布和模块回执由编排入口负责。
    """
    from pathlib import Path
    import pyarrow as pa
    import pyarrow.parquet as pq

    path = Path(destination)
    if path.exists():
        raise FileExistsError("禁止覆盖已有的 CHIRPS 交接表。")
    if not grid or len({(row["grid_version"], row["grid_id"]) for row in grid}) != len(grid):
        raise ValueError("目标网格为空或格点键重复。")
    schema = pa.schema([("grid_version", pa.string()), ("grid_id", pa.string()),
                        ("support_id", pa.string()), ("t_abs", pa.int64()),
                        ("year", pa.int64()), ("pentad", pa.int64()), ("p_mm", pa.float64()),
                        ("valid_native_area_frac", pa.float64())])
    with pq.ParquetWriter(path, schema) as writer:
        for period, precip, coverage in chirps_pentad_batches(source, grid, params, study_geometry=study_geometry,
                                                              day_offset=day_offset, spatial_method=spatial_method,
                                                              weight_cache=weight_cache):
            count = len(grid)
            table = pa.table({"grid_version": [row["grid_version"] for row in grid],
                              "grid_id": [row["grid_id"] for row in grid],
                              "support_id": ["own_full"] * count,
                              "t_abs": [period["t_abs"]] * count,
                              "year": [period["year"]] * count,
                              "pentad": [period["pentad"]] * count,
                              "p_mm": pa.array(precip, from_pandas=True),
                              "valid_native_area_frac": np.min(coverage, axis=0)}, schema=schema)
            writer.write_table(table)


def read_gldas_day(day, files, *, step_hours, steps_per_day):
    """读取按 UTC 有效时间索引的 GLDAS 文件，返回日值和原生坐标。

    files 映射时间到经 M1 验收的源文件；状态用当日零点至末时次，
    平均率与累计通量用当日首个区间末至次日零点，时间错位立即报错。
    本函数不代替来源、缺测元数据与时间区间的正式验收。
    """
    from netCDF4 import Dataset, num2date

    names = {"soil_0_10": ("SoilMoi0_10cm_inst", "kg m-2"),
             "soil_10_40": ("SoilMoi10_40cm_inst", "kg m-2"),
             "soil_40_100": ("SoilMoi40_100cm_inst", "kg m-2"),
             "soil_100_200": ("SoilMoi100_200cm_inst", "kg m-2"),
             "rain_rate": ("Rainf_f_tavg", "kg m-2 s-1"),
             "evap_rate": ("Evap_tavg", "kg m-2 s-1"),
             "surface_runoff": ("Qs_acc", "kg m-2"),
             "subsurface_runoff": ("Qsb_acc", "kg m-2")}
    state_names = ("soil_0_10", "soil_10_40", "soil_40_100", "soil_100_200")
    flux_names = ("rain_rate", "evap_rate", "surface_runoff", "subsurface_runoff")
    state_times, flux_times = gldas_daily_timestamps(day, step_hours=step_hours, steps_per_day=steps_per_day)
    state, flux, axes = {name: [] for name in state_names}, {name: [] for name in flux_names}, None
    for timestamp in sorted(set(state_times + flux_times)):
        if timestamp not in files:
            raise ValueError(f"GLDAS 缺少有效时次：{timestamp.isoformat()}")
        with Dataset(files[timestamp]) as source:
            clock = source["time"]
            if len(clock) != 1:
                raise ValueError("GLDAS 文件须恰有一个有效时间。")
            decoded = num2date(clock[0], clock.units, calendar=getattr(clock, "calendar", "standard"))
            if (decoded.year, decoded.month, decoded.day, decoded.hour, decoded.minute, decoded.second) != (
                    timestamp.year, timestamp.month, timestamp.day, timestamp.hour, timestamp.minute, timestamp.second):
                raise ValueError("GLDAS 文件时间与期望有效时次不一致。")
            current_axes = tuple(np.asarray(source[name][:], dtype=float) for name in ("lat", "lon"))
            if axes is None:
                axes = current_axes
            elif any(not np.array_equal(a, b) for a, b in zip(axes, current_axes)):
                raise ValueError("GLDAS 相邻文件坐标不一致。")
            selected = ((state_names if timestamp in state_times else ()) +
                        (flux_names if timestamp in flux_times else ()))
            for key in selected:
                native, unit = names[key]
                variable = source[native]
                if variable.dimensions != ("time", "lat", "lon") or getattr(variable, "units", "") != unit:
                    raise ValueError(f"GLDAS 变量维度或单位不匹配：{native}")
                value = np.ma.filled(np.ma.asarray(variable[0], dtype=float), np.nan)
                (state if key in state else flux)[key].append(value)
    result = gldas_daily({k: np.stack(v) for k, v in state.items()},
                         {k: np.stack(v) for k, v in flux.items()},
                         seconds_per_step=step_hours * 3600, steps_per_day=steps_per_day)
    return result, axes


def gldas_pentad(days, settings):
    """按冻结有效日规则将 GLDAS 日状态与完整日通量合成为候值。"""
    states = ("sm_l1_mm", "sm_l2_mm", "sm_l3_mm", "sm_0_100_mm", "sm_deep_mm")
    fluxes = ("p_mm", "et_loss_mm", "runoff_surface_mm", "runoff_subsurface_mm", "runoff_mm", "balance_mm")
    arrays = {name: np.asarray(days[name], dtype=float) for name in (*states, *fluxes)}
    shape = arrays[states[0]].shape
    if not shape or not shape[0] or any(array.shape != shape for array in arrays.values()):
        raise ValueError("GLDAS 日数组长度或形状不一致。")
    if not settings["flux_requires_complete_days"]:
        raise ValueError("GLDAS 候通量必须采用完整日规则。")
    result, counts, gaps = {}, [], []
    for name in states:
        values = arrays[name]
        valid = np.isfinite(values)
        count = valid.sum(axis=0)
        run = np.zeros_like(count)
        longest = run.copy()
        for present in valid:
            run = np.where(present, 0, run + 1)
            longest = np.maximum(longest, run)
        enough = (count >= settings["state_min_valid_days"]) & (longest <= settings["state_max_consecutive_missing_days"])
        result[name] = np.divide(np.nansum(values, axis=0), count,
                                 out=np.full_like(count, np.nan, dtype=float), where=enough & (count > 0))
        if name in ("sm_0_100_mm", "sm_deep_mm"):
            counts.append(count)
            gaps.append(longest)
    for name in fluxes:
        values = arrays[name]
        result[name] = np.where(np.isfinite(values).all(axis=0), np.sum(values, axis=0), np.nan)
    result["p_mm_per_day"] = result["p_mm"] / shape[0]
    result["p_5day_equivalent_mm"] = result["p_mm_per_day"] * 5
    result["state_valid_days"] = np.minimum.reduce(counts)
    result["state_max_consecutive_missing_days"] = np.maximum.reduce(gaps)
    result["flux_complete_flag"] = np.logical_and.reduce([np.isfinite(result[name]) for name in fluxes])
    return result


def gldas_daily(states, fluxes, *, seconds_per_step, steps_per_day):
    """将同日瞬时状态和向后区间通量归约为毫米，缺任一时次则相应结果缺失。

    states 是按 D00 至 D21 排列的四层数组；fluxes 是按 D03 至次日
    D00 排列的降水率、蒸散率、地表径流和地下径流数组。首轴为时次。
    负值及缺测不在此函数中修正；须由调用方按验收规则保留与审计。
    """
    required_state = ("soil_0_10", "soil_10_40", "soil_40_100", "soil_100_200")
    required_flux = ("rain_rate", "evap_rate", "surface_runoff", "subsurface_runoff")
    arrays = {name: np.asarray(states[name], dtype=float) for name in required_state}
    arrays.update({name: np.asarray(fluxes[name], dtype=float) for name in required_flux})
    shape = arrays[required_state[0]].shape
    if not shape or shape[0] != steps_per_day or seconds_per_step <= 0:
        raise ValueError("三小时时次数或步长不正确。")
    if any(value.shape != shape for value in arrays.values()):
        raise ValueError("GLDAS 字段形状不一致。")
    def complete_mean(value):
        return np.where(np.isfinite(value).all(axis=0), np.mean(value, axis=0), np.nan)
    def complete_sum(value):
        return np.where(np.isfinite(value).all(axis=0), np.sum(value, axis=0), np.nan)
    result = {"sm_l1_mm": complete_mean(arrays["soil_0_10"]),
              "sm_l2_mm": complete_mean(arrays["soil_10_40"]),
              "sm_l3_mm": complete_mean(arrays["soil_40_100"]),
              "sm_deep_mm": complete_mean(arrays["soil_100_200"]),
              "p_mm": complete_sum(arrays["rain_rate"]) * seconds_per_step,
              "et_loss_mm": complete_sum(arrays["evap_rate"]) * seconds_per_step,
              "runoff_surface_mm": complete_sum(arrays["surface_runoff"]),
              "runoff_subsurface_mm": complete_sum(arrays["subsurface_runoff"])}
    result["sm_0_100_mm"] = result["sm_l1_mm"] + result["sm_l2_mm"] + result["sm_l3_mm"]
    result["runoff_mm"] = result["runoff_surface_mm"] + result["runoff_subsurface_mm"]
    result["balance_mm"] = result["p_mm"] - result["et_loss_mm"] - result["runoff_mm"]
    return result
