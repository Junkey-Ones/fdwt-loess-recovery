"""M2：将已验收 CMFD 日降水率面积加权并汇总至候。"""
from datetime import date, timedelta
import numpy as np
from src.M2.scr_prepare_alternative import overlap_weights, aggregate_precip_area, precip_pentad
from src.M2.scr_prepare_era5land import pentad_calendar


def write_cmfd_table(paths, destination, grid, params, *, study_geometry=None):
    """日速率乘每日秒数；日空间归并后要求候内所有日均有效。"""
    from pathlib import Path
    from netCDF4 import Dataset, num2date
    import pyarrow as pa
    import pyarrow.parquet as pq
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError('禁止覆盖 CMFD 交接表。')
    if not grid or len({(r['grid_version'],r['grid_id']) for r in grid}) != len(grid):
        raise ValueError('目标网格为空或键重复。')
    cfg, time = params['native_cmfd'], params['time']
    schema = pa.schema([('grid_version',pa.string()),('grid_id',pa.string()),('support_id',pa.string()),
                        ('t_abs',pa.int64()),('year',pa.int64()),('pentad',pa.int64()),
                        ('p_mm',pa.float64()),('valid_native_area_frac',pa.float64())])
    calendar = pentad_calendar(time['year_start'],time['year_end'],time['pentads_per_year'],time['index_base_year'])
    by_year = {}
    for path in paths:
        with Dataset(path) as ds:
            t=ds['time']; v=num2date(t[0],t.units,calendar=getattr(t,'calendar','standard'))
            if v.year in by_year:
                raise ValueError('CMFD 年文件重复。')
            by_year[v.year]=path
    cached_axes = weights = area = None
    with pq.ParquetWriter(destination,schema) as writer:
        for year in range(time['year_start'],time['year_end']+1):
            if year not in by_year:
                raise ValueError(f'CMFD 缺少年文件：{year}')
            with Dataset(by_year[year]) as ds:
                lat=np.asarray(ds['lat'][:],dtype=float); lon=np.asarray(ds['lon'][:],dtype=float)
                west,south,east,north=params['study_area']['rectangle_bbox']
                pad=cfg['resolution_deg']
                iy=np.flatnonzero((lat>=south-pad)&(lat<=north+pad)); ix=np.flatnonzero((lon>=west-pad)&(lon<=east+pad))
                if not len(iy) or not len(ix):
                    raise ValueError('CMFD 研究区网格为空。')
                ys=slice(int(iy[0]),int(iy[-1])+1); xs=slice(int(ix[0]),int(ix[-1])+1)
                axes = (lat[ys], lon[xs])
                if cached_axes is None:
                    weights,area=overlap_weights(grid,*axes,native_resolution=cfg['resolution_deg'],
                        target_resolution=params['grid']['resolution_deg'],rectangle_bbox=params['study_area']['rectangle_bbox'],
                        segmentize_deg=params['study_area']['segmentize_deg'],study_geometry=study_geometry)
                    cached_axes = tuple(axis.copy() for axis in axes)
                elif any(not np.array_equal(a, b) for a, b in zip(cached_axes, axes)):
                    raise ValueError('CMFD 年文件裁切网格不一致。')
                clock=ds['time']; dates=num2date(clock[:],clock.units,calendar=getattr(clock,'calendar','standard'))
                lookup={(v.year,v.month,v.day):i for i,v in enumerate(dates)}
                for period in (p for p in calendar if p['year']==year):
                    expected=[period['start_date']+timedelta(days=i) for i in range(period['n_days'])]
                    indices=[lookup.get((d.year,d.month,d.day)) for d in expected]
                    if any(i is None for i in indices) or indices != list(range(indices[0],indices[0]+len(indices))):
                        raise ValueError(f"CMFD 候内日期异常：{period['start_date']}")
                    native=np.ma.filled(np.ma.masked_invalid(ds['prec'][indices[0]:indices[-1]+1,ys,xs]),np.nan).reshape(len(indices),-1)
                    daily,coverage=aggregate_precip_area(native*cfg['seconds_per_day'],weights,area,params['spatial']['valid_area_min'])
                    totals=precip_pentad(daily,requires_complete_days=time['flux_requires_complete_days'])
                    n=len(grid)
                    writer.write_table(pa.table({'grid_version':[r['grid_version'] for r in grid], 'grid_id':[r['grid_id'] for r in grid],
                        'support_id':['own_full']*n,'t_abs':[period['t_abs']]*n,'year':[year]*n,'pentad':[period['pentad']]*n,
                        'p_mm':pa.array(totals,from_pandas=True),'valid_native_area_frac':np.min(coverage,axis=0)},schema=schema))
