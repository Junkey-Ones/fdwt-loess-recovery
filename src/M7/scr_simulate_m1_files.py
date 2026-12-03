"""脚本名：scr_simulate_m1_files.py（M7 · 合成ERA5-Land月文件适配）。

功能：将合成小时数组写入临时NetCDF，复用M1单文件审计和读取接口。
输入：单个完整月的小时数组、日期和统一参数；输出：解码后小时数组。
运行：供模拟校准调用；临时文件不进入原始数据目录或正式交接。
"""
from calendar import monthrange
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from netCDF4 import Dataset

from src.M1.scr_audit_era5land import FIELDS, inspect_file, native_axes, read_field


def audit_synthetic_month(first_date, hourly, params):
    """临时编码三组月文件，通过生产M1文件检查并读回单个合成格点。"""
    if first_date.day != 1:
        raise ValueError("合成M1月文件必须从月初零时开始。")
    n_days=monthrange(first_date.year,first_date.month)[1]
    n_hours=n_days*24
    fields=[name for names in FIELDS.values() for name in names]
    if any(name not in hourly for name in fields):
        raise ValueError("合成M1月文件缺少原生字段。")
    arrays={name:np.asarray(hourly[name],dtype=float) for name in fields}
    if any(value.ndim!=1 or len(value)!=n_hours for value in arrays.values()):
        raise ValueError("合成M1月文件要求完整等长小时轴。")
    start=datetime(first_date.year,first_date.month,1)
    stop=start+timedelta(days=n_days)
    resolution=params["grid"]["resolution_deg"]
    # 两个坐标轴各两个点以满足生产M1的规则网格检查；它们均复制同一合成序列。
    south,west=34.,102.
    bbox=[west,south,west+resolution,south+resolution]
    decoded={}
    with TemporaryDirectory(prefix="synthetic_m1_") as scratch:
        for group,names in FIELDS.items():
            path=Path(scratch)/f"{group}.nc"
            with Dataset(path,"w",format="NETCDF4") as dataset:
                dataset.createDimension("time",n_hours)
                dataset.createDimension("latitude",2)
                dataset.createDimension("longitude",2)
                clock=dataset.createVariable("time","i8",("time",))
                clock.units=f"hours since {start:%Y-%m-%d} 00:00:00"
                clock.calendar="standard";clock[:]=np.arange(n_hours)
                dataset.createVariable("latitude","f8",("latitude",))[:]=[south,south+resolution]
                dataset.createVariable("longitude","f8",("longitude",))[:]=[west,west+resolution]
                for name in names:
                    variable=dataset.createVariable(name,"f8",("time","latitude","longitude"),fill_value=np.nan)
                    variable.units="m3/m3" if name.startswith("swvl") else "K" if name=="t2m" else "m"
                    variable[:]=np.broadcast_to(arrays[name][:,None,None],(n_hours,2,2))
            inspect_file(path,names,start,stop,params,bbox,None)
            with Dataset(path) as dataset:
                time_name,_,_,_=native_axes(dataset)
                for name in names:
                    decoded[name]=read_field(dataset,name,time_name,slice(None),
                        soil_water_zero_roundoff=params["native_era5land"]["soil_water_zero_roundoff_m3_m3"])[:,0,0]
    return decoded


def replay_synthetic_hourly(first_date, hourly, next_midnight, params):
    """逐月经M1审计并解码小时输入，核对跨月累计及末日零时边界。"""
    if not isinstance(first_date,date) or first_date.day!=1:
        raise ValueError("合成M1序列必须从月初开始。")
    fields=[name for names in FIELDS.values() for name in names]
    if any(name not in hourly for name in fields) or set(next_midnight)!={"tp","e","pev","sro","ssro"}:
        raise ValueError("合成M1序列缺少小时字段或末日零时值。")
    if any(not np.isfinite(next_midnight[name]) for name in next_midnight):
        raise ValueError("合成M1序列的末日零时值必须有限。")
    arrays={name:np.asarray(hourly[name],dtype=float) for name in fields}
    size=len(arrays[fields[0]])
    if not size or any(value.ndim!=1 or len(value)!=size for value in arrays.values()):
        raise ValueError("合成M1序列各字段必须等长且非空。")
    output={name:[] for name in fields};month=first_date;offset=0;previous={};count=0
    tolerance=params["native_era5land"]["water_roundoff_m"]
    while offset<size:
        n=monthrange(month.year,month.month)[1]*24
        if offset+n>size:
            raise ValueError("合成M1序列末月不完整。")
        decoded=audit_synthetic_month(month,{name:values[offset:offset+n] for name,values in arrays.items()},params)
        for name in ("tp","sro","ssro"):
            if name in previous and decoded[name][0]-previous[name]<-tolerance:
                raise ValueError(f"合成M1 {name} 跨月累计回落。")
            previous[name]=decoded[name][-1]
        for name in fields:
            output[name].append(decoded[name])
        offset+=n;count+=len(FIELDS)
        month=date(month.year+(month.month==12),month.month%12+1,1)
    for name in ("tp","sro","ssro"):
        if float(next_midnight[name])-previous[name]<-tolerance:
            raise ValueError(f"合成M1 {name} 末日零时累计回落。")
    # 终点补档为单独的下一月首小时文件，复制单格点至规则2×2技术网格。
    with TemporaryDirectory(prefix="synthetic_m1_terminal_") as scratch:
        path=Path(scratch)/"terminal.nc"
        start=datetime(month.year,month.month,1)
        resolution=params["grid"]["resolution_deg"]
        south,west=34.,102.
        with Dataset(path,"w",format="NETCDF4") as dataset:
            for name,length in (("time",1),("latitude",2),("longitude",2)):
                dataset.createDimension(name,length)
            clock=dataset.createVariable("time","i8",("time",))
            clock.units=f"hours since {start:%Y-%m-%d} 00:00:00"
            clock.calendar="standard";clock[:]=[0]
            dataset.createVariable("latitude","f8",("latitude",))[:]=[south,south+resolution]
            dataset.createVariable("longitude","f8",("longitude",))[:]=[west,west+resolution]
            for name,value in next_midnight.items():
                field=dataset.createVariable(name,"f8",("time","latitude","longitude"))
                field.units="m";field[:]=np.full((1,2,2),value)
        bbox=[west,south,west+resolution,south+resolution]
        inspect_file(path,tuple(next_midnight),start,start+timedelta(hours=1),params,bbox,None)
        with Dataset(path) as dataset:
            time_name,_,_,_=native_axes(dataset)
            terminal={name:float(read_field(dataset,name,time_name,slice(None))[0,0,0]) for name in next_midnight}
    return {name:np.concatenate(chunks) for name,chunks in output.items()},terminal,count+1
