"""原生 MODIS 四日 LAI 质控和逐格点逐年合成。"""
from collections import defaultdict
from datetime import date, timedelta
import json
import re

import numpy as np


def lai_qc(raw, qc, extra, *, strict=False, allow_aerosol=False):
    """解码质量位；候选修订仅释放气溶胶位，原始填充值仍排除。"""
    # Extra_QC 第3位为气溶胶；116保留原124掩码中的其他质量限制。
    extra_mask = 116 if allow_aerosol else 124
    return ((raw <= 100) & (qc != 255) & ((qc & 29) == 0)
            & ((qc >> 5) <= (0 if strict else 1)) & (extra != 255)
            & ((extra & 3) <= 1) & ((extra & extra_mask) == 0))


def composite_weights(year, calendar):
    """按名义四日区间与候的交叠天数构造权重。"""
    start = date(year, 1, 1)
    stop = date(year + 1, 1, 1)
    result = []
    for row in calendar:
        left, right = row["start_date"], row["end_date"] + timedelta(days=1)
        weights = []
        first_slot = max(0, (left - start).days // 4)
        stop_slot = (min(right, stop) - start).days
        for offset in range(first_slot * 4, stop_slot, 4):
            a = start + timedelta(days=offset)
            days = (min(right, stop, a + timedelta(days=4)) - max(left, a)).days
            if days > 0:
                weights.append((offset // 4, days))
        result.append(weights)
    return result


def native_year(stack, weights, active):
    """原生像元先按日重叠合成候，再对有效活跃候等权平均。"""
    n = stack.shape[1]
    total, days = np.zeros(n), np.zeros(n)
    valid_count = np.zeros(n, dtype=np.int16)
    observed_pentads = []
    for pentad in active:
        # 四日 LAI 原始值最多 100，一候最长 6 天，整数累加后再转浮点求均值。
        numerator = np.zeros(n, dtype=np.float64 if stack.dtype.kind == "f" else np.uint16)
        denominator = np.zeros(n, dtype=np.uint8)
        for idx, count in weights[pentad]:
            values = stack[idx]
            valid = np.isfinite(values) & (values >= 0) & (values <= 100)
            numerator += np.where(valid, values, 0).astype(numerator.dtype) * count
            denominator += valid.astype(np.uint8) * count
        valid = denominator > 0
        if valid.any():
            observed_pentads.append(pentad)
        total += np.divide(numerator, denominator, out=np.zeros(n), where=valid)
        days += denominator
        valid_count += valid
    return total, days, valid_count, observed_pentads


def tile_geometry(ds):
    """核对 MODIS 原生正弦等积投影及瓦片范围。"""
    text = ds.attributes()["StructMetadata.0"]
    if ("Projection=GCTP_SNSOID" not in text or "PixelRegistration=HDFE_CENTER" not in text
            or ("GridOrigin=" in text and "GridOrigin=HDFE_GD_UL" not in text)):
        raise ValueError("MODIS 原生投影异常")
    def values(key):
        return tuple(float(x) for x in re.search(rf"{key}=\(([^)]+)\)", text)[1].split(","))
    left, top = values("UpperLeftPointMtrs")
    right, bottom = values("LowerRightMtrs")
    radius, *parameters = values("ProjParams")
    if radius != 6371007.181 or any(parameters):
        raise ValueError("MODIS 正弦投影参数异常")
    return left, top, right, bottom, radius


def tile_mapping(grid, bbox, resolution, geometry):
    """解析积分求裁边后的 ERA5-Land 格点与 MODIS 原生像元交叠。"""
    left, top, right, bottom, radius = geometry
    dx, dy = (right-left)/2400, (top-bottom)/2400
    west, south, east, north = bbox
    half = resolution / 2
    def positive(k, edge, low, high):
        end = np.clip(radius * np.arccos(np.clip(edge/k, -1, 1)), low, high)
        delta = end-low
        return 2*k*radius*np.cos((end+low)/(2*radius))*np.sin(delta/(2*radius))-edge*delta
    mapping = {}
    for cell, row in enumerate(grid):
        if row.get("study_geometry_wkb"):
            from src.M2.scr_clip_study_area import native_overlap
            pixels, areas = native_overlap(row, (*geometry, 2400, 2400))
            if len(pixels):
                mapping[cell] = (pixels, areas)
            continue
        lo, hi = radius*np.deg2rad([max(south,row["lat"]-half),min(north,row["lat"]+half)])
        w, e = radius*np.deg2rad([max(west,row["lon"]-half),min(east,row["lon"]+half)])
        x0 = max(0,int(np.floor((w*np.cos(hi/radius)-left)/dx)))
        x1 = min(2400,int(np.ceil((e*np.cos(lo/radius)-left)/dx)))
        y0 = max(0,int(np.floor((top-hi)/dy)))
        y1 = min(2400,int(np.ceil((top-lo)/dy)))
        if x0 >= x1 or y0 >= y1:
            continue
        y,x = np.ogrid[y0:y1,x0:x1]
        a,b = left+x*dx,left+(x+1)*dx
        low,high = np.maximum(lo,top-(y+1)*dy),np.minimum(hi,top-y*dy)
        area = positive(e,a,low,high)-positive(e,b,low,high)-positive(w,a,low,high)+positive(w,b,low,high)
        good = (area > 0) & (a < e*np.cos(low/radius)) & (b > w*np.cos(high/radius))
        if good.any():
            mapping[cell] = ((y*2400+x)[good], area[good])
    return mapping


def vegetation_years(paths, grid, bbox, calendar, active, params, report, *, audit_rows=None, validation_rows=None,
                     validation_manifest=None, native_stack_sink=None, failure_sink=None):
    """逐瓦片逐年生成 LAI 年值，缺档按实际时间覆盖传播。"""
    from pyhdf.SD import SD, SDC

    settings = params["lai"]
    from src.M6.scr_denoise_lai import method_identity, smooth_stack, longest_gap
    method = method_identity(params)
    if settings["mask_version"] != "main" or settings["qc_version"] not in {"main","best_only","aerosol_allowed"}:
        raise ValueError("原生 LAI 前置仅支持主掩膜及 main／best_only／aerosol_allowed QA。")
    strict = settings["qc_version"] == "best_only"
    allow_aerosol = settings["qc_version"] == "aerosol_allowed"
    report("登记 LAI 文件", f"检查 {len(paths)} 个 HDF 的日期与瓦片编号")
    files = defaultdict(dict)
    tiles = set()
    for path in paths:
        match = re.fullmatch(r"MCD15A3H\.A(\d{4})(\d{3})\.(h\d{2}v\d{2})\.061\.\d+\.hdf",path.name)
        if not match:
            raise ValueError(f"LAI 文件名不符：{path.name}")
        year, day, tile = int(match[1]), int(match[2]), match[3]
        if not 1 <= day <= (date(year+1,1,1)-date(year,1,1)).days or (day-1)%4:
            raise ValueError(f"LAI 名义日期异常：{path.name}")
        slot = (day-1)//4
        if slot in files[year,tile]:
            raise ValueError(f"LAI 日期与瓦片重复：{path.name}")
        files[year,tile][slot] = path
        tiles.add(tile)
    first,last = settings["complete_years"]
    expected_tiles = {tile for _, tile in files}
    for year in range(first, last + 1):
        if {tile for y, tile in files if y == year} != expected_tiles:
            raise ValueError(f"LAI {year} 年缺少整块瓦片。")
    mode = next(iter(active))[2]
    mapping, geometries, tile_pixels = {}, {}, {}
    for done, tile in enumerate(sorted(tiles)):
        report("建立 LAI 格点映射", f"{tile} · 核对瓦片几何并计算交叠面积",
               done=done, total=len(tiles), unit="瓦片")
        sample = next(path for (_,t), slots in files.items() if t==tile for path in slots.values())
        ds = SD(str(sample),SDC.READ)
        try:
            geometries[tile] = tile_geometry(ds)
        finally:
            ds.end()
        cells = tile_mapping(grid, bbox, params["grid"]["resolution_deg"], geometries[tile])
        if cells:
            pixels = np.unique(np.concatenate([indices for indices, _ in cells.values()]))
            tile_pixels[tile] = pixels
            mapping[tile] = {cell: (np.searchsorted(pixels, indices), area)
                             for cell, (indices, area) in cells.items()}
    selected_pixels={}
    if validation_rows is not None and params["lai"].get("denoise_validation", {}).get("enabled"):
        from src.M6.scr_validate_denoise import stable_seed
        requested=params["lai"]["denoise_validation"]["pixels_per_grid_tile"]
        if not isinstance(requested,int) or isinstance(requested,bool) or requested<1:
            raise ValueError("验证像元抽样数量必须是正整数。")
        for tile,cells in sorted(mapping.items()):
            pixels=tile_pixels[tile]
            for cell,(indices,area) in sorted(cells.items()):
                order=sorted(range(len(indices)),key=lambda j:stable_seed(params["random"]["seed"],
                    tile,int(pixels[indices[j]]),grid[cell]["grid_id"]))[:requested]
                selected_pixels[tile,cell]=order
                if validation_manifest is not None:
                    for j in order:
                        pixel=int(pixels[indices[j]])
                        validation_manifest.append(dict(sample_id=f"{grid[cell]['grid_id']}:{tile}:{pixel}",
                            grid_id=grid[cell]["grid_id"],block_id=grid[cell]["block_id"],
                            land_cover=grid[cell].get("baseline_land_cover"),tile=tile,pixel_id=pixel,area_m2=float(area[j])))
    total_area = np.array([g["area_km2"] * 1e6
                           * (6371.007181 / params["native_era5land"]["earth_radius_km"])**2 for g in grid])
    result = []
    total = sum(len(slots) for (year, tile), slots in files.items()
                if first <= year <= last and tile in mapping)
    done = 0
    for year in range(first,last+1):
        year_calendar = calendar[year]
        weights = composite_weights(year,year_calendar)
        covered = np.zeros(len(grid))
        sums = np.zeros((len(grid),3))
        processed = np.zeros((len(grid), 2))
        failed_area = np.zeros(len(grid))
        clipped_weight = np.zeros(len(grid))
        quality = np.zeros((len(grid), 8))
        # 产品标准差原始字节的面积×时槽直方图；只用于质量描述。
        std_histogram = np.zeros((len(grid), 256))
        std_missing_field = np.zeros(len(grid))
        monthly_coverage = np.zeros((len(grid), 12))
        monthly_denominator = np.zeros((len(grid), 12))
        valid_pentads = np.zeros((len(grid),len(year_calendar)),dtype=bool)
        active_by_cell = [active.get((g["grid_id"],year,mode),[]) for g in grid]
        native_chunks = defaultdict(list) if native_stack_sink is not None else None
        for tile in sorted(mapping):
            cells = mapping[tile]
            for cell, (_, area) in cells.items():
                covered[cell] += area.sum()
            pixels = tile_pixels[tile]
            slots = files.get((year,tile),{})
            if not slots:
                continue
            slots_in_year = ((date(year+1,1,1)-date(year,1,1)).days + 3)//4
            stack = np.full((slots_in_year,len(pixels)),255,dtype=np.uint8)
            validation_stack = (np.full_like(stack,255) if validation_rows is not None
                                and params["lai"].get("denoise_validation", {}).get("enabled") else None)
            qa_counts = np.zeros((len(pixels), 5))
            for slot,path in sorted(slots.items()):
                report("合成 LAI 年值", f"{year} 年 {tile} · 读取与质控 {path.name}",
                       done=done, total=total, unit="HDF 文件")
                ds = SD(str(path),SDC.READ)
                try:
                    if tile_geometry(ds)!=geometries[tile]:
                        raise ValueError(f"LAI 瓦片几何变化：{path.name}")
                    layers = []
                    for name in ("Lai_500m","FparLai_QC","FparExtra_QC"):
                        field=ds.select(name)
                        try:
                            values=field[:]
                            if values.shape!=(2400,2400) or values.dtype!=np.uint8:
                                raise ValueError(f"LAI 字段维度或类型异常：{path.name} {name}")
                            if name=="Lai_500m":
                                attrs=field.attributes()
                                if not np.isclose(attrs["scale_factor"],settings["scale_factor"]) or attrs["add_offset"]!=0:
                                    raise ValueError(f"LAI 比例或偏移异常：{path.name}")
                            layers.append(values.ravel()[pixels])
                        finally:
                            field.endaccess()
                    raw,qc,extra=layers
                    good = lai_qc(raw,qc,extra,strict=strict,allow_aerosol=allow_aerosol)
                    stack[slot]=np.where(good,raw,255)
                    if validation_stack is not None:
                        best=lai_qc(raw,qc,extra,strict=True,allow_aerosol=False)
                        validation_stack[slot]=np.where(best,raw,255)
                    qa_counts[:, 0] += ~good
                    qa_counts[:, 1] += (extra != 255) & ((extra & 8) != 0)
                    qa_counts[:, 2] += (qc != 255) & ((qc >> 5) == 1)
                    if "LaiStdDev_500m" in ds.datasets():
                        field = ds.select("LaiStdDev_500m")
                        try:
                            std_values = field[:]
                            attrs = field.attributes()
                            if (std_values.shape != (2400,2400) or std_values.dtype != np.uint8
                                    or not np.isclose(attrs["scale_factor"],settings["scale_factor"])
                                    or attrs["add_offset"] != 0):
                                raise ValueError(f"LAI标准差字段维度、类型或缩放异常：{path.name}")
                            std = std_values.ravel()[pixels]
                            available = (std <= 100) & good
                            qa_counts[:, 3] += available
                            qa_counts[:, 4] += np.where(available, std*settings["scale_factor"], 0.)
                            if audit_rows is not None:
                                for cell, (indices, area) in cells.items():
                                    if not active_by_cell[cell]:
                                        continue
                                    selected = good[indices]
                                    if selected.any():
                                        std_histogram[cell] += np.bincount(std[indices][selected],
                                            weights=area[selected], minlength=256)
                        finally:
                            field.endaccess()
                    elif audit_rows is not None:
                        for cell, (indices, area) in cells.items():
                            if active_by_cell[cell]:
                                std_missing_field[cell] += area[good[indices]].sum()
                finally:
                    ds.end()
                done += 1
            for tile_done, (cell, (indices, area)) in enumerate(cells.items()):
                if tile_done % 8 == 0:
                    report("合成 LAI 年值", f"{year} 年 {tile} · 活跃候合成 {tile_done}/{len(cells)} 格点",
                           done=done, total=total, unit="HDF 文件")
                periods=active_by_cell[cell]
                if not periods:
                    continue
                pixel_stack = stack[:, indices]
                if native_chunks is not None:
                    native_chunks[cell].append((tile,pixels[indices].copy(),area.copy(),pixel_stack.copy()))
                if validation_rows is not None and params["lai"].get("denoise_validation", {}).get("enabled"):
                    best_stack=validation_stack[:,indices]
                    for j in selected_pixels[tile,cell]:
                        validation_rows.append(dict(sample_id=f"{grid[cell]['grid_id']}:{tile}:{pixels[indices[j]]}",
                            grid_id=grid[cell]["grid_id"],block_id=grid[cell]["block_id"],year=year,
                            land_cover=grid[cell].get("baseline_land_cover"),raw_values=json.dumps(best_stack[:,j].tolist()),
                            pentad_weights=json.dumps(weights),active_pentads=json.dumps(periods)))
                from datetime import timedelta
                for slot, observed_values in enumerate(pixel_stack):
                    month = (date(year,1,1)+timedelta(days=slot*4)).month-1
                    monthly_coverage[cell,month] += area[observed_values<=100].sum()
                    monthly_denominator[cell,month] += area.sum()
                quality[cell, :5] += area @ qa_counts[indices]
                quality[cell, 5] += np.dot(area, longest_gap(pixel_stack))
                quality[cell, 6] += area.sum() * slots_in_year
                quality[cell, 7] += area.sum() * len(slots)
                values, days, counts, observed = native_year(pixel_stack, weights, periods)
                valid=counts>0
                if valid.any():
                    sums[cell]+=(area[valid].sum(), np.dot(area[valid], values[valid]/counts[valid]), np.dot(area[valid],days[valid]))
                valid_pentads[cell, observed] = True
                if method["denoise_method"] != "none":
                    smoothed, failures, clipped, failure_details = smooth_stack(pixel_stack, params, include_reasons=True)
                    failed_area[cell] += area[failures].sum()
                    clipped_weight[cell] += np.dot(area, clipped)
                    if failure_sink is not None:
                        for j in np.flatnonzero(failures):
                            detail=failure_details[j]
                            failure_sink(dict(grid_id=grid[cell]["grid_id"],year=year,tile=tile,
                                pixel_id=int(pixels[indices[j]]),area_m2=float(area[j]),
                                n_observed=detail["n_observed"],n_failed=detail["n_failed"],
                                n_failed_short=detail["n_failed_short"],n_failed_rank=detail["n_failed_rank"],
                                n_failed_numerical=detail["n_failed_numerical"],**method))
                    fitted, _, n_fitted, _ = native_year(smoothed, weights, periods)
                    usable = (counts > 0) & ~failures & (n_fitted == counts)
                    processed[cell] += (area[usable].sum(), np.dot(area[usable], fitted[usable]/counts[usable]))
        report("合成 LAI 年值", f"{year} 年 · 核对覆盖并整理 {len(grid)} 个格点年值",
               done=done, total=total, unit="HDF 文件")
        if not np.allclose(covered,total_area,rtol=1e-6,atol=0):
            raise ValueError("LAI 原生瓦片覆盖与 M2 格点交叠面积不闭合。")
        for i,g in enumerate(grid):
            area,value,days=sums[i]
            periods=active_by_cell[i]
            space=min(1.,area/total_area[i])
            time=min(1.,days/(area*sum(year_calendar[p]["n_days"] for p in periods))) if area else 0.
            valid=space>=settings["annual_space_cover_min"] and time>=settings["annual_time_cover_min"]
            baseline = float(value/area*settings["scale_factor"]) if valid else None
            success = method["denoise_method"] == "none" or (failed_area[i] == 0 and processed[i, 0] > 0)
            estimate = baseline if method["denoise_method"] == "none" else (
                float(processed[i, 1]/processed[i, 0]*settings["scale_factor"]) if valid and success else None)
            if audit_rows is not None:
                q = quality[i]
                audit_rows.append(dict(grid_id=g["grid_id"], year=year, block_id=g.get("block_id"),
                    land_cover=g.get("baseline_land_cover"),
                    qa_rejected_fraction=float(q[0]/q[7]) if q[7] else None,
                    aerosol_fraction=float(q[1]/q[7]) if q[7] else None,
                    saturated_fraction=float(q[2]/q[7]) if q[7] else None,
                    stddev_available_fraction=float(q[3]/q[7]) if q[7] else None,
                    missing_file_slot_fraction=float(1-q[7]/q[6]) if q[6] else None,
                    stddev_mean=float(q[4]/q[3]) if q[3] else None,
                    stddev_area_slot_histogram=json.dumps({str(k):float(v) for k,v in enumerate(std_histogram[i,:101]) if v>0}) if q[3] else None,
                    stddev_special_area_slot_histogram=(json.dumps({str(k+101):float(v) for k,v in enumerate(std_histogram[i,101:]) if v>0}) if q[7] else None),
                    stddev_missing_field_area_slots=float(std_missing_field[i]) if q[7] else None,
                    longest_gap_area_mean=float(q[5]/total_area[i]) if q[6] else None, temporal_coverage=float(time),
                    annual_observed_area_slot_fraction=float(max(0.,min(1.,(q[7]-q[0])/q[6]))) if q[6] else None,
                    active_observed_area_day_fraction=float(max(0.,min(1.,days/(total_area[i]*sum(
                        year_calendar[p]["n_days"] for p in periods))))) if periods else None,
                    monthly_observed_fraction=json.dumps([float(a/b) if b else None
                        for a,b in zip(monthly_coverage[i],monthly_denominator[i])]),
                    spatial_coverage=float(space), failed_area_fraction=float(failed_area[i]/total_area[i]),
                    clipped_observations_area_mean=float(clipped_weight[i]/total_area[i]) if q[6] else None,
                    denoise_status="passed" if success else "failed", **method))
            result.append(dict(grid_id=g["grid_id"],year=year,vegetation_product="mcd15a3h",phenology_mode=mode,
                               mask_version=settings["mask_version"],qc_version=settings["qc_version"],
                               vegetation_annual_mean=estimate, baseline_annual_mean=baseline,
                               denoise_status="passed" if success else "failed", **method,
                               active_pentad_n=len(periods),valid_pentad_n=int(valid_pentads[i].sum()),
                               temporal_coverage=float(time),native_valid_area=float(area),
                               total_native_area=float(total_area[i]),spatial_coverage=float(space),
                               annual_valid=bool(valid),strict_qc_flag=strict,
                               exclusion_reason=None if valid else "活跃候缺失或覆盖不足"))
            if native_stack_sink is not None and valid:
                chunks=native_chunks.get(i,[])
                if not chunks:
                    raise ValueError("有效LAI格点年缺少完整原生栈。")
                pixel_ids=[f"{tile}:{pixel}" for tile,pixels,_,_ in chunks for pixel in pixels.tolist()]
                areas=np.concatenate([item[2] for item in chunks])
                full_stack=np.concatenate([item[3] for item in chunks],axis=1)
                if (len(set(pixel_ids))!=len(pixel_ids) or not np.isclose(areas.sum(),total_area[i],
                        rtol=params["spatial"]["area_closure_rtol"],atol=0)):
                    raise ValueError("保存的LAI原生栈像元重复或面积不闭合。")
                native_stack_sink(dict(grid_id=g["grid_id"],year=year,block_id=g["block_id"],phenology_mode=mode,
                    pixel_ids=json.dumps(pixel_ids),areas=json.dumps(areas.tolist()),
                    stack=json.dumps(full_stack.tolist()),weights=json.dumps(weights),active=json.dumps(periods),annual_valid=True))
        report("合成 LAI 年值", f"{year} 年合成完成", done=done, total=total, unit="HDF 文件")
    return result
