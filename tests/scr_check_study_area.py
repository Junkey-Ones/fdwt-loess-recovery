"""研究区真实交叠、坐标修复、冻结门与向导身份的合成验收。
作者：Codex。版本：2026-11-27。输入为合成几何与只读配置；输出仅pytest临时文件。
运行：python -m pytest tests/scr_check_study_area.py。
"""
from copy import deepcopy
import json
import numpy as np
import pytest
import shapely

from workflow.run_module import load_config, DEFAULT_CONFIG, run_module
from src.M2.scr_prepare_era5land import spatial_grid
from src.M2.scr_clip_study_area import clip_grid, native_overlap, angular_overlap
from src.M0.scr_study_area import audit_study_area,geopackage_bytes


def test_partial_holes_and_stable_grid_ids():
    """孔洞和无交叠删除，边缘保留实际面积及原格点编号。"""
    params = load_config(DEFAULT_CONFIG)
    params["grid"]["resolution_deg"] = 1
    params["study_area"]["rectangle_bbox"] = [102, 34, 105, 35]
    _, _, grid = spatial_grid(np.array([34.5]), np.array([102.5,103.5,104.5]),
        [102,34,105,35], 1, params["native_era5land"]["earth_radius_km"], "test")
    shape = shapely.box(102.5,34,105,35).difference(shapely.box(103,34,104,35))
    positions, rows = clip_grid(grid, shapely.geometry.mapping(shape), params)
    assert list(positions) == [0,2]
    assert [r["grid_id"] for r in rows] == ["g000001","g000003"]
    assert rows[0]["study_area_fraction"] == pytest.approx(.5)
    assert rows[1]["study_area_fraction"] == pytest.approx(1.)
    assert rows[0]["valid_area_fraction"] == 1
    areas, total = angular_overlap(rows[0]["study_geometry_wkb"],
                                   np.array([102,102.5]),34,np.array([102.5,103]),35)
    assert areas[0] == 0 and areas[1] == pytest.approx(total)


def test_native_sinusoidal_closure():
    """边缘多边形在MODIS原生等积像元中的权重与M2球面面积闭合。"""
    params=load_config(DEFAULT_CONFIG)
    _,_,grid=spatial_grid(np.array([35.]),np.array([105.]),[102,34,115,41],.1,
                        params["native_era5land"]["earth_radius_km"],"test")
    region=shapely.Polygon([(104.95,34.95),(105.05,34.95),(104.95,35.05)])
    _,rows=clip_grid(grid,shapely.geometry.mapping(region),params)
    radius=6371007.181
    pixels,area=native_overlap(rows[0],(9e6,4e6,10e6,3e6,radius,1000,1000))
    expected=rows[0]["area_km2"]*(radius/params["native_era5land"]["earth_radius_km"])**2
    assert len(pixels)>0
    assert area.sum()==pytest.approx(expected,rel=1e-6)


def test_m3_m6_and_angular_weights_share_multipart_support():
    """地类、LAI 与经纬度静态层对孔洞及多部件使用同一裁剪几何。"""
    from src.M3.scr_prepare_native_support import overlap
    from src.M6.scr_prepare_vegetation import tile_mapping
    params=load_config(DEFAULT_CONFIG)
    bbox=params["study_area"]["rectangle_bbox"]
    _,_,grid=spatial_grid(np.array([35.]),np.array([105.]),bbox,.1,
                          params["native_era5land"]["earth_radius_km"],"test")
    left=shapely.box(104.951,34.951,104.985,35.049).difference(shapely.box(104.96,34.98,104.97,35.02))
    right=shapely.box(105.005,34.955,105.045,35.045)
    _,rows=clip_grid(grid,shapely.geometry.mapping(shapely.MultiPolygon([left,right])),params)
    radius=6371007.181
    geometry=(9e6,4e6,10e6,3e6,radius)
    cells,pixels_m3,area_m3=overlap(rows,bbox,.1,(*geometry,2400,2400))
    pixels_m6,area_m6=tile_mapping(rows,bbox,.1,geometry)[0]
    assert np.all(cells==0)
    assert np.array_equal(pixels_m3,pixels_m6)
    assert np.allclose(area_m3,area_m6,rtol=0,atol=1e-9)
    expected=rows[0]["area_km2"]*(radius/params["native_era5land"]["earth_radius_km"])**2
    assert area_m3.sum()==pytest.approx(expected,rel=1e-6)
    # 将同一裁剪范围划成四块，检验地形/土壤经纬度权重面积闭合。
    west=np.array([104.95,105.0,104.95,105.0]); east=west+.05
    south=np.array([34.95,34.95,35.0,35.0]); north=south+.05
    area,whole=angular_overlap(rows[0]["study_geometry_wkb"],west,south,east,north)
    assert area.sum()==pytest.approx(whole,rel=1e-10)
    assert whole*(params["native_era5land"]["earth_radius_km"]**2)==pytest.approx(rows[0]["area_km2"],rel=1e-10)


def test_pending_provenance_is_not_release(tmp_path):
    """几何有效不代表来源与许可通过；正式门独立保留。"""
    params=load_config(DEFAULT_CONFIG)
    path=tmp_path/'boundary.json'
    path.write_text(json.dumps(shapely.geometry.mapping(shapely.box(103,35,104,36))))
    option=params["study_area"]["options"]["loess_plateau"]
    option.update(source_kind="geojson",source_path="boundary.json",source_status="pending",
                  license_status="pending",acceptance_status="pending")
    from hashlib import sha256
    option["source_sha256"] = sha256(path.read_bytes()).hexdigest()
    report=audit_study_area(tmp_path,params,"loess_plateau")
    assert not report["formal_release"]
    assert report["inside_area_km2"]>0 and report["outside_area_km2"]==pytest.approx(0)
    option.update(source_status="verified",license_status="verified",acceptance_status="accepted",
                  source_citation="测试来源",license_reference="测试许可")
    assert audit_study_area(tmp_path,params,"loess_plateau")["formal_release"]


def test_unpacked_boundary_tracks_all_members(tmp_path, monkeypatch):
    """解压边界各成员均受哈希保护，任何成员变更不能继续放行。"""
    from hashlib import sha256
    from pyproj import CRS
    from src.M0 import scr_study_area
    directory = tmp_path / "boundary"
    directory.mkdir()
    values = {"fr.shp": b"synthetic shp", "fr.prj": CRS.from_epsg(4326).to_wkt().encode(),
              "fr.shp.xml": b"synthetic xml"}
    for name, content in values.items():
        (directory / name).write_bytes(content)
    params = load_config(DEFAULT_CONFIG)
    opt = params["study_area"]["options"]["loess_plateau"]
    hashes = {name: sha256(content).hexdigest() for name, content in values.items()}
    opt.update(source_kind="directory_shapefile", source_path="boundary", member_sha256=hashes,
               source_sha256=hashes["fr.shp"])
    monkeypatch.setattr(scr_study_area, "read_polygon_shp",
                        lambda content: (shapely.box(103, 35, 104, 36), 1., ["Valid Geometry"], 1))
    result = audit_study_area(tmp_path, params, "loess_plateau")
    assert result["formal_release"] and len(result["external_input_sha256"]) == 3
    (directory / "fr.prj").write_bytes(b"changed")
    with pytest.raises(ValueError, match="哈希不符"):
        audit_study_area(tmp_path, params, "loess_plateau")


def test_supplement_identity_rejects_changed_science_and_preserves_legacy_rectangle(tmp_path):
    """外部表绑定配置、边界与变体；旧矩形无降噪登记保持兼容。"""
    from hashlib import sha256
    from workflow.run_downstream import registered_inputs, supplement_processing_identity
    root=tmp_path.resolve()
    source=root/'data/raw/lai.hdf'; target=root/'data/interim/lai.parquet'
    source.parent.mkdir(parents=True); target.parent.mkdir(parents=True)
    source.write_bytes(b'raw'); target.write_bytes(b'table')
    digest=lambda p: sha256(p.read_bytes()).hexdigest()
    registry=root/'supplement.json'
    entry=dict(status='accepted',path='data/interim/lai.parquet',sha256=digest(target),
               sources=[dict(path='data/raw/lai.hdf',sha256=digest(source))])
    def read(area,method,identity,boundary=None):
        return registered_inputs(root,registry,digest,study_area=area,denoise_method=method,
                                 boundary_sha256=boundary,processing_identity=identity)
    params=load_config(DEFAULT_CONFIG)
    identity=supplement_processing_identity(params,'rectangle','main','frozen-code')
    registry.write_text(json.dumps(dict(vegetation_grid_year=entry)),encoding='utf-8')
    assert 'vegetation_grid_year' in read('rectangle','none',identity)[0]
    with pytest.raises(ValueError,match='处理身份'):
        registered_inputs(root,registry,digest,study_area='rectangle',denoise_method='none',
                          processing_identity=identity,validation_enabled=True)
    entry.update(study_area='loess_plateau',boundary_sha256='boundary')
    registry.write_text(json.dumps(dict(vegetation_grid_year=entry)),encoding='utf-8')
    loess_id=supplement_processing_identity(params,'loess_plateau','main','frozen-code')
    with pytest.raises(ValueError,match='处理身份'):
        read('loess_plateau','none',loess_id,'boundary')
    entry['processing_identity_sha256']=loess_id
    registry.write_text(json.dumps(dict(vegetation_grid_year=entry)),encoding='utf-8')
    assert 'vegetation_grid_year' in read('loess_plateau','none',loess_id,'boundary')[0]
    altered=deepcopy(params); altered['lai']['qc_version']='best_only'
    for other in (supplement_processing_identity(altered,'loess_plateau','main','frozen-code'),
                  supplement_processing_identity(params,'loess_plateau','lai_four_of_five','frozen-code'),
                  supplement_processing_identity(params,'loess_plateau','main','different-code')):
        with pytest.raises(ValueError,match='处理身份'):
            read('loess_plateau','none',other,'boundary')
    entry.update(study_area='rectangle',denoise_method='whittaker')
    entry.pop('processing_identity_sha256')
    registry.write_text(json.dumps(dict(vegetation_grid_year=entry)),encoding='utf-8')
    with pytest.raises(ValueError,match='处理身份'):
        read('rectangle','whittaker',identity)


def test_supplement_support_is_bound_to_actual_grid_and_phenology(tmp_path):
    """相同参数与边界仍不能复用对应不同物候或格点的外部年表。"""
    from hashlib import sha256
    from workflow.run_downstream import verify_supplement_support
    digest=lambda p: sha256(p.read_bytes()).hexdigest()
    tables={}
    for name in ('grid_manifest','grid_mask','grid_active_pentad'):
        path=tmp_path/name; path.write_bytes(name.encode()); tables[name]=path
    entry={f'{name}_sha256':digest(path) for name,path in tables.items()}
    registry=tmp_path/'registry.json'
    registry.write_text(json.dumps({'vegetation_grid_year':entry}),encoding='utf-8')
    supplements={'vegetation_grid_year':tmp_path/'unused'}
    verify_supplement_support(registry,supplements,tables,digest,'M6',strict=True)
    tables['grid_active_pentad'].write_bytes(b'other phenology')
    with pytest.raises(ValueError,match='grid_active_pentad'):
        verify_supplement_support(registry,supplements,tables,digest,'M6',strict=True)
    # 历史矩形、无降噪路径不要求新登记字段。
    verify_supplement_support(registry,supplements,tables,digest,'M6',strict=False)
    # 继承 M6 后直接运行 M7 时，外部原生栈仍需核验物候支撑。
    registry.write_text(json.dumps({'lai_native_stacks':entry}),encoding='utf-8')
    with pytest.raises(ValueError,match='grid_active_pentad'):
        verify_supplement_support(registry,{'lai_native_stacks':tmp_path/'unused'},tables,digest,'M7',strict=True)
    registry.write_text(json.dumps({'lai_validation_manifest':entry,'lai_validation_series':entry}),encoding='utf-8')
    with pytest.raises(ValueError,match='grid_active_pentad'):
        verify_supplement_support(registry,{'lai_validation_manifest':tmp_path/'unused',
                                           'lai_validation_series':tmp_path/'unused'},tables,digest,'M6',strict=True)


def test_study_area_dry_run_and_reject_unknown():
    """预检选择独立于5/5和4/5，不写生产文件。"""
    plan=run_module("M7",run_alias="2026-11-27_研究区测试",study_area="loess_plateau",dry_run=True)
    assert plan["study_area"]=="loess_plateau"
    with pytest.raises(ValueError,match="研究区"):
        run_module("M0",run_alias="2026-11-27_研究区测试",study_area="unknown",dry_run=True)


def test_geopackage_contains_deterministic_boundary(tmp_path):
    """可读的GeoPackage保存WGS84几何，重复写出字节一致。"""
    import sqlite3
    shape=shapely.box(103,35,104,36).difference(shapely.box(103.2,35.2,103.3,35.3))
    geometry=shapely.geometry.mapping(shape)
    content=geopackage_bytes(geometry,"test")
    assert content==geopackage_bytes(geometry,"test")
    path=tmp_path/'study_area.gpkg';path.write_bytes(content)
    with sqlite3.connect(path) as db:
        assert db.execute('PRAGMA application_id').fetchone()[0]==0x47504b47
        srid,=db.execute('SELECT srs_id FROM gpkg_geometry_columns').fetchone()
        boundary,blob=db.execute('SELECT boundary_id,geom FROM study_area').fetchone()
    assert srid==4326 and boundary=="test" and blob[:4]==b'GP\x00\x01'
    assert shapely.from_wkb(blob[8:]).equals(shape)


def test_other_area_supplement_is_not_reused(tmp_path):
    """其他区域登记不进入当前运行，允许本区域从原生资料构建。"""
    import json
    from hashlib import sha256
    from workflow.run_downstream import registered_inputs
    registry=tmp_path/'supplements.json'
    registry.write_text(json.dumps({'grid_support':{'status':'accepted','study_area':'rectangle',
        'sources':[{'path':'data/raw/old.hdf','sha256':'old'}],
        'path':'data/interim/old.json','sha256':'old'}}),encoding='utf-8')
    datasets,inputs=registered_inputs(tmp_path,registry,lambda p:sha256(p.read_bytes()).hexdigest(),
        study_area='loess_plateau',boundary_sha256='boundary',processing_identity='identity')
    assert datasets=={} and len(inputs)==1
