"""脚本名：scr_audit_alternative.py（M1 · 替代产品原生检查）。

功能简介：检查 CHIRPS 日文件与 GLDAS 三小时文件的元数据、时间和数值。
作者：Codex。版本：v0.1.0。
输入：调用方提供的源文件、冻结时期及网格分辨率。
输出：内存验收结果；由统一入口负责哈希、正式门、日志和写入。
其他文件：无。运行：由统一入口的 M1 产品适配器调用。
退出码：由统一入口定义。

CHIRPS 和 GLDAS 检查由 M1 调度；正式放行取决于来源登记与回执。
"""
from datetime import date, timedelta
import json

import numpy as np


def audit_chirps_netcdf(path, first, last, resolution, *, bbox=None):
    """完整扫描逐日降水；缺测保留并计数，负值不当作零。"""
    from netCDF4 import Dataset, num2date
    if first > last or resolution <= 0:
        raise ValueError("CHIRPS 验收时间或分辨率无效。")
    with Dataset(path) as source:
        if not {"precip", "time", "latitude", "longitude", "crs"}.issubset(source.variables):
            raise ValueError("CHIRPS 缺少必需字段。")
        crs = source["crs"]
        if (getattr(crs, "grid_mapping_name", "") != "latitude_longitude"
                or not np.isclose(getattr(crs, "semi_major_axis", np.nan), 6378137.0)
                or not np.isclose(getattr(crs, "inverse_flattening", np.nan), 298.257223563)):
            raise ValueError("CHIRPS 坐标参考元数据不是已登记的 WGS84 经纬网。")
        rain = source["precip"]
        if rain.dimensions != ("time", "latitude", "longitude") or getattr(rain, "units", "") != "mm/day":
            raise ValueError("CHIRPS 降水单位或维度不符。")
        if not any(name in rain.ncattrs() for name in ("_FillValue", "missing_value")):
            raise ValueError("CHIRPS NetCDF 未登记原生缺测值。")
        axes = {}
        for name in ("latitude", "longitude"):
            values = np.asarray(source[name][:], dtype=float)
            if (len(values) < 2 or not np.isfinite(values).all()
                    or not (np.all(np.diff(values) > 0) or np.all(np.diff(values) < 0)) or not np.allclose(
                    np.abs(np.diff(values)), resolution, rtol=1e-4, atol=0)):
                raise ValueError(f"CHIRPS {name} 坐标不符合规则网格。")
            axes[name] = values
        if bbox is not None:
            west, south, east, north = bbox
            half, tolerance = resolution / 2, resolution * 1e-4
            lat, lon = axes["latitude"], axes["longitude"]
            if (lon.min() - half > west + tolerance or lon.max() + half < east - tolerance
                    or lat.min() - half > south + tolerance or lat.max() + half < north - tolerance):
                raise ValueError("CHIRPS 原生范围未覆盖冻结研究区外接矩形。")
        clock = source["time"]
        decoded = num2date(clock[:], clock.units, calendar=getattr(clock, "calendar", "standard"))
        if any((value.hour, value.minute, value.second, value.microsecond) != (0, 0, 0, 0) for value in decoded):
            raise ValueError("CHIRPS 日时间轴不是每日零点。")
        dates = [date(value.year, value.month, value.day) for value in decoded]
        if len(set(dates)) != len(dates) or any(b - a != timedelta(days=1) for a, b in zip(dates, dates[1:])):
            raise ValueError("CHIRPS 时间轴有重复、缺日或乱序。")
        if not dates or dates[0] > first or dates[-1] < last:
            raise ValueError("CHIRPS 未覆盖冻结的分析期。")
        missing, negative, minimum, maximum = 0, 0, None, None
        for index, day in enumerate(dates):
            if day < first or day > last:
                continue
            value = np.ma.masked_invalid(rain[index])
            missing += int(np.ma.count_masked(value))
            negative += int(np.ma.filled(value < 0, False).sum())
            if value.count():
                low, high = float(value.min()), float(value.max())
                minimum = low if minimum is None else min(minimum, low)
                maximum = high if maximum is None else max(maximum, high)
        return {"first": first.isoformat(), "last": last.isoformat(), "missing_pixels": missing,
                "negative_pixels": negative, "minimum": minimum, "maximum": maximum,
                "fill_value": str(getattr(rain, "_FillValue", getattr(rain, "missing_value", ""))),
                "scale_factor": str(getattr(rain, "scale_factor", 1)),
                "add_offset": str(getattr(rain, "add_offset", 0)),
                "status": "failed" if negative else "native_checks_passed"}


def audit_gldas_file(path, expected_time, expected_axes=None, *, resolution=None, bbox=None):
    """检查单个 GLDAS 生产流子集；缺测独立计数，蒸散负值保留审计。"""
    from netCDF4 import Dataset, num2date
    names = {"SoilMoi0_10cm_inst": ("kg m-2", "time: point"),
             "SoilMoi10_40cm_inst": ("kg m-2", "time: point"),
             "SoilMoi40_100cm_inst": ("kg m-2", "time: point"),
             "SoilMoi100_200cm_inst": ("kg m-2", "time: point"),
             "Rainf_f_tavg": ("kg m-2 s-1", "time: mean"),
             "Evap_tavg": ("kg m-2 s-1", "time: mean"),
             "Qs_acc": ("kg m-2", "time: sum"), "Qsb_acc": ("kg m-2", "time: sum")}
    if "_EP" in str(path):
        raise ValueError("GLDAS Early Product 不能与主生产流混用。")
    with Dataset(path) as source:
        if not {"time", "lat", "lon", *names}.issubset(source.variables):
            raise ValueError("GLDAS 原生字段缺失。")
        clock = source["time"]
        if len(clock) != 1:
            raise ValueError("GLDAS 文件应只有一个有效时间。")
        value = num2date(clock[0], clock.units, calendar=getattr(clock, "calendar", "standard"))
        if (value.year, value.month, value.day, value.hour, value.minute, value.second) != (
                expected_time.year, expected_time.month, expected_time.day, expected_time.hour,
                expected_time.minute, expected_time.second):
            raise ValueError("GLDAS 文件时间与登记有效时间不一致。")
        axes = tuple(np.asarray(source[name][:], dtype=float) for name in ("lat", "lon"))
        if any(axis.ndim != 1 or len(axis) < (2 if resolution is not None else 1)
               or not np.isfinite(axis).all() or not (np.all(np.diff(axis) > 0)
               or np.all(np.diff(axis) < 0)) for axis in axes):
            raise ValueError("GLDAS 空间坐标无效。")
        if resolution is not None:
            if resolution <= 0 or any(not np.allclose(np.abs(np.diff(axis)), resolution, rtol=1e-4, atol=0)
                                      for axis in axes):
                raise ValueError("GLDAS 网格分辨率不符。")
            if bbox is not None:
                west, south, east, north = bbox
                lat, lon = axes
                half, tolerance = resolution / 2, resolution * 1e-4
                if (lon.min()-half > west+tolerance or lon.max()+half < east-tolerance
                        or lat.min()-half > south+tolerance or lat.max()+half < north-tolerance):
                    raise ValueError("GLDAS 原生范围未覆盖冻结研究区外接矩形。")
        if expected_axes is not None and any(not np.array_equal(a, b) for a, b in zip(axes, expected_axes)):
            raise ValueError("GLDAS 文件空间坐标不一致。")
        bounds = getattr(clock, "bounds", None)
        attrs = {key: str(source.getncattr(key)) for key in source.ncattrs()}
        if attrs.get("source_dataset") != "GLDAS_NOAH025_3H.2.1" or attrs.get("doi") != "10.5067/E7TYRXPJKWOQ":
            raise ValueError("GLDAS 子集缺少匹配的生产流和产品 DOI 元数据。")
        semantics = (attrs.get("tavg%20definision:") == "past 3-hour average"
                     and attrs.get("acc%20definision:") == "past 3-hour accumulation"
                     and attrs.get("inst%20definision:") == "instantaneous")
        result = {"time_bounds_present": bool(bounds and bounds in source.variables),
                  "backward_interval_metadata": semantics, "fields": {}}
        for name, (unit, method) in names.items():
            variable = source[name]
            if (variable.dimensions != ("time", "lat", "lon") or getattr(variable, "units", "") != unit
                    or getattr(variable, "cell_methods", "") != method
                    or not any(attr in variable.ncattrs() for attr in ("_FillValue", "missing_value"))):
                raise ValueError(f"GLDAS 字段元数据不符：{name}")
            values = np.ma.masked_invalid(variable[:])
            negative = int(np.ma.filled(values < 0, False).sum())
            result["fields"][name] = {"missing": int(np.ma.count_masked(values)), "negative": negative,
                "minimum": float(values.min()) if values.count() else None,
                "maximum": float(values.max()) if values.count() else None,
                "fill_value": str(getattr(variable, "_FillValue", getattr(variable, "missing_value", ""))),
                "scale_factor": str(getattr(variable, "scale_factor", 1)),
                "add_offset": str(getattr(variable, "add_offset", 0))}
            if negative and name != "Evap_tavg":
                raise ValueError(f"GLDAS 字段存在未识别的负值：{name}")
        return result, axes


def audit_gldas_sequence(root, source_dir, expected_hashes, start, end, *, step_hours, resolution, bbox,
                         digest, progress=None):
    """逐时次核对 GLDAS 文件、原生字段、时间、空间及已登记的每文件哈希。

    start 与 end 均为含端点的 UTC 有效时间，覆盖末日通量所需次日零点。
    蒸散负值和缺少 time_bnds 逐项计数；时段语义须有文件元数据证据。
    """
    from pathlib import Path
    if end < start or step_hours <= 0:
        raise ValueError("GLDAS 验收时间范围无效。")
    step = timedelta(hours=step_hours)
    total = int((end - start) / step) + 1
    if start + (total - 1) * step != end:
        raise ValueError("GLDAS 验收终点不在时次上。")
    base = (Path(root) / source_dir).resolve()
    if not base.is_relative_to(Path(root).resolve() / "data/raw"):
        raise ValueError("GLDAS 原生目录超出 data/raw。")
    summary = {"n_files": 0, "n_without_time_bounds": 0, "negative_evap_count": 0,
               "missing_by_field": {}, "range_by_field": {}, "first": start.isoformat(), "last": end.isoformat()}
    records, axes = [], None
    for i in range(total):
        timestamp = start + i * step
        path = base / f"GLDAS_NOAH025_3H.A{timestamp:%Y%m%d.%H%M}.021.nc4"
        relative = path.relative_to(Path(root).resolve()).as_posix()
        expected = expected_hashes.get(relative)
        if not expected or not path.is_file() or digest(path) != expected:
            raise ValueError(f"GLDAS 文件缺失或与来源哈希不一致：{relative}")
        checked, axes = audit_gldas_file(path, timestamp, axes, resolution=resolution, bbox=bbox)
        if digest(path) != expected:
            raise ValueError(f"GLDAS 验收期间文件发生变化：{relative}")
        if not checked["backward_interval_metadata"]:
            raise ValueError(f"GLDAS 文件缺少区间语义元数据：{relative}")
        summary["n_files"] += 1
        summary["n_without_time_bounds"] += int(not checked["time_bounds_present"])
        summary["negative_evap_count"] += checked["fields"]["Evap_tavg"]["negative"]
        for name, stats in checked["fields"].items():
            summary["missing_by_field"][name] = summary["missing_by_field"].get(name, 0) + stats["missing"]
            extent = summary["range_by_field"].setdefault(name, {"minimum": None, "maximum": None})
            if stats["minimum"] is not None:
                extent["minimum"] = stats["minimum"] if extent["minimum"] is None else min(extent["minimum"], stats["minimum"])
                extent["maximum"] = stats["maximum"] if extent["maximum"] is None else max(extent["maximum"], stats["maximum"])
        records.append({"path": relative, "sha256": expected,
                        "time": timestamp.isoformat(), "size": path.stat().st_size,
                        "time_bounds_present": checked["time_bounds_present"],
                        "negative_evap_count": checked["fields"]["Evap_tavg"]["negative"],
                        **{attr: json.dumps({name: stats[attr] for name, stats in checked["fields"].items()},
                                            ensure_ascii=False, sort_keys=True)
                           for attr in ("fill_value", "scale_factor", "add_offset")}})
        if progress and (i % 256 == 0 or i + 1 == total):  # technical constant: 减少面板事件数量
            progress(i + 1, total, path.name)
    summary["status"] = "native_checks_passed"
    return summary, records
