"""脚本名：scr_perturb_lai.py（M6 · 原生LAI测量扰动）。

功能：对合格原生观测施加可复现的经验扰动并重算活跃期年值。
作者：Codex。版本：2026-11-28。
输入：原生栈、像元身份、面积、候权重、残差与统一参数。
输出：扰动栈、年度汇总及裁剪审计；由工作流负责保存及日志。
运行：通过统一入口的敏感性流程；原始数据始终只读。
"""
import json
import re
from functools import lru_cache
import numpy as np
from src.M6.scr_denoise_lai import smooth_stack
from src.M6.scr_prepare_vegetation import native_year
from src.M6.scr_validate_denoise import stable_seed


@lru_cache(maxsize=100000)
def pixel_seed(seed, pixel):
    """为原生像元建立可跨格点、跨重复复用的稳定身份。"""
    return stable_seed(seed,"native_pixel",pixel)


@lru_cache(maxsize=100000)
def native_pixel_block(pixel, bbox, radius_m, earth_radius_km, block_km):
    """按 MODIS 原生像元中心确定与M2相同的等面积空间块。"""
    match=re.fullmatch(r"h(\d{2})v(\d{2}):(\d+)",str(pixel))
    if match is None:
        raise ValueError("原生LAI像元身份不符合 MODIS 瓦片与像元编号格式。")
    h,v,index=map(int,match.groups())
    if not (0<=h<36 and 0<=v<18 and 0<=index<2400**2 and radius_m>0 and earth_radius_km>0 and block_km>0):
        raise ValueError("原生LAI像元编号或空间块参数无效。")
    iy,ix=divmod(index,2400)
    tile_width=np.pi*radius_m/18
    x=-np.pi*radius_m+(h+(ix+.5)/2400)*tile_width
    lat=(np.pi*radius_m/2-(v+(iy+.5)/2400)*tile_width)/radius_m
    if abs(lat)>=np.pi/2 or abs(np.cos(lat))<1e-12:
        raise ValueError("原生LAI像元中心超出有效纬度。")
    lon=x/(radius_m*np.cos(lat))
    if abs(lon)>np.pi+1e-10:
        raise ValueError("原生LAI像元中心超出 MODIS 正弦投影有效范围。")
    west,south,east,north=bbox
    lat0=np.deg2rad((south+north)/2);lon0=np.deg2rad((west+east)/2)
    dlon=lon-lon0
    denominator=1+np.sin(lat0)*np.sin(lat)+np.cos(lat0)*np.cos(lat)*np.cos(dlon)
    if denominator<=0:
        raise ValueError("原生LAI像元无法映射研究区等面积空间块。")
    factor=np.sqrt(2/denominator)
    px=earth_radius_km*factor*np.cos(lat)*np.sin(dlon)
    py=earth_radius_km*factor*(np.cos(lat0)*np.sin(lat)-np.sin(lat0)*np.cos(lat)*np.cos(dlon))
    return f"{int(np.floor(px/block_km))}:{int(np.floor(py/block_km))}"


def empirical_residuals(validation_rows, candidate):
    """只使用选择期开发及验证组残差，不将留出数据用于误差模板。"""
    values = []
    for row in validation_rows:
        if (row.get("candidate") == candidate and row.get("phase") == "selection"
                and row.get("split") in {"development", "validation"}):
            values.extend(json.loads(row.get("hidden_residual_values") or "[]"))
    result = np.asarray(values,dtype=float)
    result = result[np.isfinite(result)]
    if not len(result):
        raise ValueError("所选方法缺少可用的选择期经验残差，不能构造测量扰动。")
    return result - result.mean()


def perturb_stack(stack, pixel_ids, *, grid_id, year, block_id, residuals, scale, mode, repetition, params):
    """同原生观测键固定随机扰动；事件共享年份和重叠暴露不会重复抽样。"""
    values = np.asarray(stack,dtype=float)
    if values.ndim != 2 or len(pixel_ids) != values.shape[1] or len(set(pixel_ids)) != len(pixel_ids):
        raise ValueError("原生像元身份缺失或重复。")
    if mode not in {"independent", "block_year"}:
        raise ValueError("测量扰动依赖结构未登记。")
    if scale not in params["lai"]["denoise_validation"]["perturb_scales"]:
        raise ValueError("测量扰动幅度未登记。")
    residuals=np.asarray(residuals,dtype=float)
    if not len(residuals) or not np.isfinite(residuals).all():
        raise ValueError("经验残差为空或无效。")
    cfg=params["lai"]["denoise"]
    low,high=cfg["valid_raw_range"]
    valid=np.isfinite(values)&(values>=low)&(values<=high)
    out=np.where(valid,values,np.nan)
    seed=params["random"]["seed"]
    units=params["lai"]["scale_factor"]
    # block/year两个共享分量与独立像元分量各分配相同方差。
    def draw(*key):
        rng=np.random.default_rng(stable_seed(seed,"lai_measurement",mode,repetition,*key))
        return float(residuals[rng.integers(len(residuals))])
    if mode=="block_year":
        validation=params["lai"]["denoise_validation"]
        if validation.get("perturb_block_assignment")!="native_pixel_center_configured_block_v1":
            raise ValueError("原生像元扰动空间块分配规则未登记。")
        bbox=tuple(params["study_area"]["rectangle_bbox"])
        pixel_blocks=[native_pixel_block(str(pixel),bbox,validation["modis_sphere_radius_m"],
                     params["native_era5land"]["earth_radius_km"],params["block"]["km"]) for pixel in pixel_ids]
        effects={block:draw("block",block) for block in set(pixel_blocks)}
        block_effect=np.array([effects[block] for block in pixel_blocks],dtype=float)[None,:]
    else:
        block_effect=0.
    year_effect=draw("year",year) if mode=="block_year" else 0.
    # SplitMix64将槽位和像元身份映射到经验残差，向量化且与输入排序无关。
    pixel_keys=np.array([pixel_seed(seed,str(pixel)) for pixel in pixel_ids],dtype=np.uint64)
    prefix=np.uint64(stable_seed(seed,"lai_pixel",mode,repetition,year))
    with np.errstate(over="ignore"):
        mixed=(prefix+pixel_keys[None,:]+np.arange(len(values),dtype=np.uint64)[:,None]*np.uint64(0x9e3779b97f4a7c15))
        mixed=(mixed^(mixed>>np.uint64(30)))*np.uint64(0xbf58476d1ce4e5b9)
        mixed=(mixed^(mixed>>np.uint64(27)))*np.uint64(0x94d049bb133111eb)
        mixed=mixed^(mixed>>np.uint64(31))
    random=residuals[(mixed % np.uint64(len(residuals))).astype(np.intp)]
    error=(random+block_effect+year_effect)/np.sqrt(3) if mode=="block_year" else random
    changed=out+scale*error/units
    clipped=int(np.sum(valid&((changed<low)|(changed>high))))
    out=np.where(valid,np.clip(changed,low,high),np.nan)
    return out, dict(n_observed=int(valid.sum()),n_clipped=clipped,mode=mode,scale=scale,repetition=repetition)


def aggregate_perturbed(stack, areas, weights, active, params):
    """对完整格点像元栈按原生产权重合成；失败显式返回空值。"""
    values=np.asarray(stack,dtype=float)
    areas=np.asarray(areas,dtype=float)
    if values.ndim != 2 or values.shape[1] != len(areas) or np.any(areas<=0):
        raise ValueError("扰动LAI栈与原生交叠面积不匹配。")
    source,_,counts,_=native_year(values,weights,active)
    valid=counts>0
    if params["lai"]["denoise"]["method"] != "none":
        fitted,failed,_=smooth_stack(values,params)
        # 与 M6 年度生产一致：任何像元年含失败观测均不发布候选格点年值，
        # 即使该像元在活跃候没有观测，也不能在扰动路径悄然放宽资格。
        if np.any(failed):
            return None, "denoise_failed"
        source,_,fitted_counts,_=native_year(fitted,weights,active)
        if np.any(fitted_counts[valid]!=counts[valid]):
            return None, "observation_support_changed"
    if not valid.any():
        return None,"no_active_observations"
    return float(np.dot(areas[valid],source[valid]/counts[valid])/areas[valid].sum()*
                 params["lai"]["scale_factor"]),"passed"


def annual_realization(records, expected_areas, residuals, *, mode, scale, repetition, params):
    """对完整格点—年原生栈重算一次；不同输入块不能冒充全格点支持。"""
    result=[]
    seen=set()
    for row in records:
        key=(row["grid_id"],row["year"])
        if key in seen:
            raise ValueError("原生扰动输入存在重复格点年，应先合并相交瓦片。")
        seen.add(key)
        areas=np.asarray(row["areas"],dtype=float)
        expected=expected_areas.get(row["grid_id"])
        if expected is None or not np.isclose(areas.sum(),expected,rtol=params["spatial"]["area_closure_rtol"],atol=0):
            raise ValueError("原生扰动输入未覆盖完整格点面积，不能使用抽样像元代替。")
        perturbed,audit=perturb_stack(row["stack"],row["pixel_ids"],grid_id=row["grid_id"],
            year=row["year"],block_id=row["block_id"],residuals=residuals,scale=scale,mode=mode,
            repetition=repetition,params=params)
        value,status=aggregate_perturbed(perturbed,areas,row["weights"],row["active"],params)
        # 年度原始资格由M6原始观测覆盖决定，扰动或重建不能让其通过。
        if not row["annual_valid"]:
            value,status=None,"original_coverage_failed"
        result.append(dict(grid_id=row["grid_id"],year=row["year"],mode=mode,scale=scale,
            repetition=repetition,vegetation_annual_mean=value,status=status,
            n_observed=audit["n_observed"],n_clipped=audit["n_clipped"]))
    return result
