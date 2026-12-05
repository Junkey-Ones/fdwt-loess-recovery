"""脚本名：scr_study_area.py（M0 · 研究区验收）。

功能：只读解析登记边界，修复几何并保留坐标冲突与来源状态。
作者：Codex。版本：2026-11-27。
输入：统一配置、原始 RAR、逐成员登记的解压边界或 GeoJSON；输出：内存几何和验收报告。
日志和持久化：由统一入口原子写入 M0 日志；原始文件不修改。
运行：python -m workflow.run_module M0；退出码由入口定义。
"""
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess

import shapely
from shapely.ops import transform
from pyproj import CRS, Transformer


def polygon_parts(geometry):
    """只提取面；修复产生的线和点不作为区域面积。"""
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [p for g in getattr(geometry, "geoms", []) for p in polygon_parts(g)]


def read_polygon_shp(content):
    """读取本项目边界的二维 Polygon SHP；按环包含层级保留孔洞。"""
    if len(content) < 100 or struct.unpack_from(">i", content)[0] != 9994:
        raise ValueError("研究区 SHP 文件头无效。")
    if struct.unpack_from("<i", content, 32)[0] != 5:
        raise ValueError("研究区仅接受二维 Polygon SHP。")
    offset, features, reasons, before = 100, [], [], 0.0
    while offset < len(content):
        size = struct.unpack_from(">i", content, offset + 4)[0] * 2
        data = content[offset + 8:offset + 8 + size]
        offset += 8 + size
        if len(data) != size or size < 44 or struct.unpack_from("<i", data)[0] != 5:
            raise ValueError("研究区 SHP 记录截断或包含非面要素。")
        count, n = struct.unpack_from("<2i", data, 36)
        if count < 1 or n < 4 or 44 + count * 4 + n * 16 != size:
            raise ValueError("研究区 SHP 环或点数不符。")
        starts = list(struct.unpack_from(f"<{count}i", data, 44)) + [n]
        if starts[0] != 0 or any(b <= a for a, b in zip(starts, starts[1:])):
            raise ValueError("研究区 SHP 环索引异常。")
        points = [struct.unpack_from("<2d", data, 44 + count * 4 + i * 16) for i in range(n)]
        rings = [shapely.Polygon(points[a:b]) for a, b in zip(starts, starts[1:])]
        geometry = shapely.Polygon()
        for ring in rings:
            reasons.append(shapely.is_valid_reason(ring))
            # 环的奇偶填充保留孔洞；只对声明的无效环执行有效化。
            fixed = shapely.union_all(polygon_parts(shapely.make_valid(ring)))
            depth = sum(other.contains(fixed.representative_point()) and other.area > ring.area
                        for other in rings)
            before += ring.area * (-1 if depth % 2 else 1)
            geometry = geometry.symmetric_difference(fixed)
        features.append(geometry)
    return shapely.union_all(features), before, reasons, len(features)


def audit_study_area(root, params, selection):
    """解析边界并返回可冻结内容；来源和许可待核实不会被标成通过。"""
    cfg = params["study_area"]
    option = cfg["options"][selection]
    path = (Path(root) / option["source_path"]).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError("研究区来源路径越出项目。")
    if option["source_kind"] == "directory_shapefile":
        registered = option.get("member_sha256", {})
        required = {option["shape_member"], option["prj_member"], option["xml_member"]}
        if set(registered) != required:
            raise ValueError("解压边界必须逐一登记 SHP、PRJ 和 XML 哈希。")
        content, evidence = {}, {}
        for name, expected in registered.items():
            member_path = (path / name).resolve()
            if member_path.parent != path or not member_path.is_file():
                raise ValueError("边界成员路径无效或缺失。")
            raw = member_path.read_bytes()
            if sha256(raw).hexdigest() != expected:
                raise ValueError(f"边界成员与登记哈希不符：{name}")
            content[name] = raw
            evidence[member_path.relative_to(Path(root).resolve()).as_posix()] = expected
        if registered[option["shape_member"]] != option.get("source_sha256"):
            raise ValueError("边界 SHP 哈希与主登记不一致。")
        member = content.__getitem__
    else:
        raw = path.read_bytes()
        if option.get("source_sha256") and sha256(raw).hexdigest() != option["source_sha256"]:
            raise ValueError("研究区原始文件与来源登记的SHA-256不一致。")
        evidence = {option["source_path"]: sha256(raw).hexdigest()}
    if option["source_kind"] in {"rar_shapefile", "directory_shapefile"}:
        if option["source_kind"] == "rar_shapefile":
            def member(name):
                return subprocess.check_output(["tar", "-xOf", str(path), name], stderr=subprocess.PIPE)
        geometry, before, reasons, count = read_polygon_shp(member(option["shape_member"]))
        prj = member(option["prj_member"]).decode("utf-8-sig")
        xml = member(option["xml_member"]).decode("utf-8-sig")
        projection = Transformer.from_crs(CRS.from_wkt(prj), "EPSG:4326", always_xy=True)
        geo = transform(projection.transform, geometry)
        conversion = projection.description
        source_crs = prj
        conflict = "配套PRJ优先；XML记录的中央经线110°与PRJ的105°冲突"
    else:
        feature = json.loads(raw)
        original = shapely.geometry.shape(feature.get("geometry", feature))
        before, count = original.area, 1
        reasons = [shapely.is_valid_reason(original)]
        geometry = shapely.union_all(polygon_parts(shapely.make_valid(original)))
        geo = geometry
        conversion, source_crs, conflict, xml = "经纬度原样读取", "OGC:CRS84", None, ""
    if geo.is_empty or not geo.is_valid or not polygon_parts(geo):
        raise ValueError("研究区有效化后没有合法面。")
    rectangle = shapely.box(*cfg["rectangle_bbox"])
    clipped = geo.intersection(rectangle)
    if clipped.is_empty or clipped.area <= 0:
        raise ValueError("研究区与登记矩形没有面积交叠。")
    from src.M2.scr_clip_study_area import equal_area_geometry
    radius = params["native_era5land"]["earth_radius_km"] * 1000
    step = cfg["segmentize_deg"]
    full_area = equal_area_geometry(geo, radius, step).area / 1e6
    inside = equal_area_geometry(clipped, radius, step).area / 1e6
    west, south, east, north = cfg["rectangle_bbox"]
    # 角区优先归入东西两侧，四片互斥，可与裁除总面积核对。
    cuts = {"west": (-180,-90,west,90), "east": (east,-90,180,90),
            "south": (west,-90,east,south), "north": (west,north,east,90)}
    removed = {side: equal_area_geometry(geo.intersection(shapely.box(*bounds)), radius, step).area / 1e6
               for side, bounds in cuts.items()}
    accepted = (option.get("acceptance_status") == "accepted"
                and option.get("source_status") == "verified"
                and option.get("license_status") == "verified"
                and bool(option.get("source_citation")) and bool(option.get("license_reference"))
                and bool(option.get("source_sha256")))
    return dict(study_area=selection, boundary_id=option["boundary_id"],
                bbox=cfg["rectangle_bbox"], geometry=shapely.geometry.mapping(clipped),
                source_geometry=shapely.geometry.mapping(geo), external_input_sha256=evidence,
                source_crs=source_crs, transformation=conversion, coordinate_conflict=conflict,
                xml_sha256=sha256(xml.encode()).hexdigest() if xml else None,
                feature_count=count, validity_before=reasons, validity_after=shapely.is_valid_reason(geo),
                repair_rule="make_valid_polygon_parts", area_before_source_units=before,
                area_after_source_units=geometry.area, repair_relative_area_change=(geometry.area-before)/before,
                outside_by_side_km2=removed, outside_fraction=(full_area-inside)/full_area,
                full_area_km2=full_area, inside_area_km2=inside, outside_area_km2=full_area-inside,
                source_status=option.get("source_status", "pending"),
                license_status=option.get("license_status", "pending"),
                source_citation=option.get("source_citation"), license_reference=option.get("license_reference"),
                acceptance_status="accepted" if accepted else "pending", formal_release=accepted)


def plot_audit(report, path):
    """原子保存边界、矩形和交集检查图；不依赖底图服务。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    figure, ax = plt.subplots(figsize=(9, 7))
    for data, color, label in ((report["source_geometry"], "0.5", "Source boundary"),
                               (report["geometry"], "tab:orange", "Study intersection")):
        for i, polygon in enumerate(polygon_parts(shapely.geometry.shape(data))):
            x, y = polygon.exterior.xy
            ax.plot(x, y, color=color, label=label if i == 0 else None)
            for hole in polygon.interiors:
                ax.plot(*hole.xy,color=color,linestyle=":")
    box = shapely.box(*report["bbox"])
    ax.plot(*box.exterior.xy, color="tab:blue", linestyle="--", label="Rectangle")
    ax.set(xlabel="Longitude", ylabel="Latitude", aspect="equal")
    ax.legend()
    temporary = Path(path).with_suffix(".tmp")
    try:
        figure.savefig(temporary, format="png", dpi=150)
        temporary.replace(path)
    finally:
        plt.close(figure)
        temporary.unlink(missing_ok=True)


def geopackage_bytes(geometry, boundary_id):
    """生成单要素OGC GeoPackage；固定元数据时间确保相同几何可重复。"""
    import sqlite3
    from contextlib import closing
    from tempfile import TemporaryDirectory
    from pyproj import CRS

    shape=shapely.geometry.shape(geometry)
    if shape.is_empty or not shape.is_valid:
        raise ValueError("只有合法非空研究区可写入GeoPackage。")
    with TemporaryDirectory() as directory:
        path=Path(directory)/"study_area.gpkg"
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA application_id=1196444487")  # technical constant: GPKG
            db.execute("PRAGMA user_version=10300")  # technical constant: GeoPackage 1.3.0
            db.execute("CREATE TABLE gpkg_spatial_ref_sys (srs_name TEXT NOT NULL, srs_id INTEGER NOT NULL PRIMARY KEY, organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT)")
            db.execute("CREATE TABLE gpkg_contents (table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE, description TEXT DEFAULT '', last_change DATETIME NOT NULL, min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER)")
            db.execute("CREATE TABLE gpkg_geometry_columns (table_name TEXT NOT NULL, column_name TEXT NOT NULL, geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL, z TINYINT NOT NULL, m TINYINT NOT NULL, PRIMARY KEY (table_name,column_name))")
            db.execute("CREATE TABLE study_area (fid INTEGER PRIMARY KEY AUTOINCREMENT, boundary_id TEXT NOT NULL, geom GEOMETRY NOT NULL)")
            srs=CRS.from_epsg(4326).to_wkt(version="WKT1_GDAL")
            db.executemany("INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)",[
                ("Undefined Cartesian",-1,"NONE",-1,"undefined","undefined Cartesian coordinate reference system"),
                ("Undefined geographic",0,"NONE",0,"undefined","undefined geographic coordinate reference system"),
                ("WGS 84",4326,"EPSG",4326,srs,"longitude and latitude on WGS 84")])
            # GeoPackage 规定的时间列为格式元数据；固定值不表示实际运行时间。
            db.execute("INSERT INTO gpkg_contents VALUES (?,?,?,?,?,?,?,?,?,?)",("study_area","features","study_area",
                "frozen study-area intersection","1970-01-01T00:00:00.000Z",*shape.bounds,4326))
            db.execute("INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)",("study_area","geom","GEOMETRY",4326,0,0))
            blob=b"GP\x00\x01"+struct.pack("<i",4326)+shapely.to_wkb(shape,byte_order=1)
            db.execute("INSERT INTO study_area (fid,boundary_id,geom) VALUES (1,?,?)",(boundary_id,sqlite3.Binary(blob)))
            db.commit()
        return path.read_bytes()
