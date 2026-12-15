"""M1：逐文件验收 CMFD v2 逐日降水；只读原始文件。"""
from datetime import date, timedelta
from pathlib import Path
import numpy as np


def audit_cmfd(paths, first_year, last_year, resolution, bbox, digest, hashes, progress=None):
    """检查连续年份、网格、单位、时间、缺测和全域非负值；核对逐文件哈希。"""
    from netCDF4 import Dataset, num2date
    if len(paths) != last_year - first_year + 1:
        raise ValueError("CMFD 年文件数与分析期不符。")
    records, axes_ref = [], None
    for year, path in zip(range(first_year, last_year + 1), paths):
        path = Path(path)
        if not path.is_file() or path.as_posix() not in hashes or digest(path) != hashes[path.as_posix()]:
            raise ValueError(f"CMFD 文件不存在或哈希不符：{path.name}")
        with Dataset(path) as ds:
            if not {"prec", "time", "lat", "lon"} <= set(ds.variables):
                raise ValueError(f"CMFD 字段缺失：{path.name}")
            v = ds['prec']
            if v.dimensions != ('time', 'lat', 'lon') or getattr(v, 'units', '') != 'kg m-2 s-1' or not any(k in v.ncattrs() for k in ('_FillValue', 'missing_value')):
                raise ValueError(f"CMFD 降水维度、单位或缺测元数据不符：{path.name}")
            axes = tuple(np.asarray(ds[k][:], dtype=float) for k in ('lat', 'lon'))
            for axis in axes:
                if len(axis) < 2 or not np.isfinite(axis).all() or not (np.all(np.diff(axis)>0) or np.all(np.diff(axis)<0)) or not np.allclose(np.abs(np.diff(axis)), resolution, rtol=1e-4, atol=0):
                    raise ValueError("CMFD 网格坐标或分辨率不符。")
            if axes_ref is not None and any(not np.array_equal(a,b) for a,b in zip(axes,axes_ref)):
                raise ValueError("CMFD 年文件网格不一致。")
            axes_ref = axes
            lat, lon = axes
            west, south, east, north = bbox
            half, tol = resolution / 2, resolution * 1e-4
            if lon.min()-half > west+tol or lon.max()+half < east-tol or lat.min()-half > south+tol or lat.max()+half < north-tol:
                raise ValueError("CMFD 未覆盖研究区外接矩形。")
            clock = ds['time']
            times = num2date(clock[:], clock.units, calendar=getattr(clock,'calendar','standard'))
            dates = [date(t.year,t.month,t.day) for t in times]
            count = (date(year+1,1,1)-date(year,1,1)).days
            if dates != [date(year,1,1)+timedelta(days=i) for i in range(count)]:
                raise ValueError(f"CMFD 年时间轴缺日、重复或错年：{path.name}")
            offsets = {(t.hour,t.minute,t.second,t.microsecond) for t in times}
            if len(offsets) != 1 or (records and list(offsets)[0] != tuple(records[0]['time_of_day'])):
                raise ValueError("CMFD 日时间标签不一致。")
            missing = negative = 0
            low = high = None
            for i in range(count):
                values = np.ma.masked_invalid(v[i])
                missing += int(np.ma.count_masked(values))
                negative += int(np.ma.filled(values < 0, False).sum())
                if values.count():
                    a,b = float(values.min()),float(values.max())
                    low = a if low is None else min(low,a)
                    high = b if high is None else max(high,b)
            if negative or low is None:
                raise ValueError(f"CMFD 含负降水或无有效值：{path.name}")
            records.append(dict(path=path.as_posix(), sha256=hashes[path.as_posix()], year=year,
                                days=count, missing_pixels=missing, minimum=low, maximum=high,
                                time_of_day=list(next(iter(offsets)))))
        if progress:
            progress(len(records), len(paths), path.name)
    return {'status':'native_checks_passed','records':records, 'time_assignment':'decoded_calendar_day'}
