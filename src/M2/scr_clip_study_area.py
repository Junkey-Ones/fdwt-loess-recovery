"""脚本名：scr_clip_study_area.py（M2 · 真实研究区交叠）。

功能：裁剪格点并为 M3/M6 提供同一边界的原生像元面积。
作者：Codex。版本：2026-11-27。
输入：冻结几何、格点及统一参数；输出：内存格点和交叠数组。
日志与写入：由统一入口负责。运行：workflow.run_module M2。
"""
from functools import lru_cache
import numpy as np
import shapely
from shapely.ops import transform
from pyproj import Transformer


def equal_area_geometry(geometry, radius, step):
    """细分后投影到球面圆柱等积坐标；纬线格点面积与现有球面算法一致。"""
    dense = shapely.segmentize(geometry, step)
    return transform(lambda x, y, z=None: (radius*np.deg2rad(x), radius*np.sin(np.deg2rad(y))), dense)


def clip_grid(grid, geometry, params):
    """保留正面积交叠和原编号，返回原数组位置及裁剪后的清单。"""
    region = shapely.geometry.shape(geometry) if geometry else None
    radius = params["native_era5land"]["earth_radius_km"] * 1000
    half = params["grid"]["resolution_deg"] / 2
    cfg = params["study_area"]
    rectangle = shapely.box(*cfg["rectangle_bbox"])
    indices, result = [], []
    for i, original in enumerate(grid):
        row = dict(original)
        cell = shapely.box(row["lon"]-half, row["lat"]-half, row["lon"]+half, row["lat"]+half)
        support = cell.intersection(rectangle)
        part = support.intersection(region) if region is not None else support
        if part.is_empty or part.area <= 0:
            continue
        # 经纬网整格的球面面积有解析式，避免对全域内部格点细分投影。
        full = radius**2 * np.deg2rad(2*half) * (
            np.sin(np.deg2rad(row["lat"]+half))-np.sin(np.deg2rad(row["lat"]-half))) / 1e6
        if region is not None:
            if not part.equals(support):
                row["area_km2"] = equal_area_geometry(part, radius, cfg["segmentize_deg"]).area / 1e6
        row.update(grid_total_area_km2=full, study_area_fraction=min(1., row["area_km2"]/full),
                   study_geometry_wkb=(shapely.to_wkb(shapely.segmentize(part, cfg["segmentize_deg"]), hex=True)
                                       if region is not None and not part.equals(support) else None))
        indices.append(i)
        result.append(row)
    if not result:
        raise ValueError("研究区与目标格点没有正面积交叠。")
    return np.asarray(indices, dtype=int), result


@lru_cache(maxsize=4096)
def projected_geometry(wkb, target):
    """复用边缘格点的已细分几何，缓存键包含实际几何及目标投影。"""
    project = Transformer.from_crs("EPSG:4326", target, always_xy=True)
    return transform(project.transform, shapely.from_wkb(wkb))


def native_overlap(row, tile):
    """计算边缘格点在 MODIS 正弦等积像元中的交叠。"""
    left, top, right, bottom, radius, width, height = tile
    polygon = projected_geometry(row["study_geometry_wkb"], f"+proj=sinu +R={radius} +units=m")
    dx, dy = (right-left)/width, (top-bottom)/height
    l, b, r, t = polygon.bounds
    x0, x1 = max(0, int(np.floor((l-left)/dx))), min(width, int(np.ceil((r-left)/dx)))
    y0, y1 = max(0, int(np.floor((top-t)/dy))), min(height, int(np.ceil((top-b)/dy)))
    if x0 >= x1 or y0 >= y1:
        return np.empty(0, dtype=np.int32), np.empty(0)
    y, x = np.mgrid[y0:y1, x0:x1]
    px, py = left+x*dx, top-y*dy
    area = shapely.area(shapely.intersection(polygon, shapely.box(px, py-dy, px+dx, py)))
    good = area > 0
    return (y*width+x)[good].astype(np.int32), area[good]


def intersection_areas(polygon, cells):
    """内部像元直接取完整面积，仅对边界相交像元执行几何求交。"""
    if np.ndim(cells) == 0:
        return shapely.area(shapely.intersection(polygon, cells))
    shapely.prepare(polygon)
    inside = shapely.contains_properly(polygon, cells)
    overlapping = shapely.intersects(polygon, cells)
    areas = np.zeros(cells.shape, dtype=float)
    areas[inside] = shapely.area(cells[inside])
    boundary = overlapping & ~inside
    areas[boundary] = shapely.area(shapely.intersection(polygon, cells[boundary]))
    return areas


def angular_overlap(wkb, west, south, east, north):
    """在单位球圆柱等积面计算地形 posting 的裁剪权重（球面立体角）。"""
    geometry = shapely.from_wkb(wkb)
    polygon = transform(lambda x, y, z=None: (np.deg2rad(x), np.sin(np.deg2rad(y))), geometry)
    cells = shapely.box(np.deg2rad(west), np.sin(np.deg2rad(south)),
                        np.deg2rad(east), np.sin(np.deg2rad(north)))
    return intersection_areas(polygon, cells), polygon.area
