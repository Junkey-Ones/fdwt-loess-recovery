"""合成产品字段经原生 LAI 读取、质量位和年度合成的链路测试。
作者：Codex。版本：2026-11-29。输入：仿真 HDF 字段；输出：pytest 结果。
运行：python -m pytest tests/scr_check_lai_native_qc_chain.py。
"""
from pathlib import Path
import json

import numpy as np
import pytest

from src.M2.scr_prepare_era5land import pentad_calendar
from src.M6.scr_prepare_vegetation import vegetation_years
from src.M7.scr_simulate_lai_observation import simulated_native_grid_year, simulated_native_product_year
from workflow.run_module import DEFAULT_CONFIG, load_config


def test_missing_active_period_keeps_unavailable_quality_values_null(monkeypatch):
    import pyhdf.SD as hdf
    import src.M6.scr_prepare_vegetation as vegetation
    params=load_config(DEFAULT_CONFIG);params["lai"]["complete_years"]=[2005,2005]
    total=1e6*(6371.007181/params["native_era5land"]["earth_radius_km"])**2
    monkeypatch.setattr(vegetation,"tile_geometry",lambda dataset:(0,0,1,1,6371007.181))
    monkeypatch.setattr(vegetation,"tile_mapping",lambda *args:{0:(np.array([0]),np.array([total]))})
    values=np.zeros((2400,2400),dtype=np.uint8)
    class Field:
        def __getitem__(self,key):return values
        def attributes(self):return {"scale_factor":.1,"add_offset":0}
        def endaccess(self):pass
    class Dataset:
        def __init__(self,*args):pass
        def select(self,name):return Field()
        def datasets(self):return {}
        def end(self):pass
    monkeypatch.setattr(hdf,"SD",Dataset)
    audit=[];calendar={2005:pentad_calendar(2005,2005,73,params["time"]["index_base_year"])}
    vegetation_years([Path("MCD15A3H.A2005001.h00v00.061.1.hdf")],
        [dict(grid_id="g",block_id="b",area_km2=1.,baseline_land_cover="grassland")],
        [102,34,115,41],calendar,{("g",2005,"dynamic"):[]},params,lambda *a,**k:None,audit_rows=audit)
    row=audit[0]
    assert row["longest_gap_area_mean"] is None and row["clipped_observations_area_mean"] is None
    assert row["stddev_missing_field_area_slots"] is None and row["stddev_special_area_slot_histogram"] is None
    assert json.loads(row["monthly_observed_fraction"])==[None]*12


@pytest.mark.parametrize("qc_version,valid", [("aerosol_allowed", True), ("best_only", False)])
@pytest.mark.parametrize("method", ["none", "whittaker", "local_sg"])
def test_product_flags_propagate_to_annual_coverage_and_audit(monkeypatch, qc_version, valid, method):
    """以真实生产入口检查不同 QA 口径，而不依赖外部数据或 HDF 文件。"""
    import pyhdf.SD as hdf
    import src.M6.scr_prepare_vegetation as vegetation

    params = load_config(DEFAULT_CONFIG)
    params["lai"]["complete_years"] = [2005, 2005]
    params["lai"]["qc_version"] = qc_version
    params["lai"]["denoise"]["method"] = method
    params["lai"]["denoise_validation"]["enabled"] = True
    total = 1e6 * (6371.007181 / params["native_era5land"]["earth_radius_km"]) ** 2
    monkeypatch.setattr(vegetation, "tile_geometry", lambda dataset: (0, 0, 1, 1, 6371007.181))
    monkeypatch.setattr(vegetation, "tile_mapping", lambda *args: {0: (np.arange(3), np.full(3, total / 3))})

    raw = np.zeros((2400, 2400), dtype=np.uint8)
    qc = np.zeros_like(raw)
    extra = np.zeros_like(raw)
    std = np.full_like(raw, 7)
    qc.flat[:3] = [0, 32, 0]  # 第二维像元为饱和反演。
    extra.flat[:3] = [8, 0, 0]  # 第一像元携带气溶胶标记。

    class Field:
        def __init__(self, values):
            self.values = values

        def __getitem__(self, key):
            return self.values

        def attributes(self):
            return {"scale_factor": 0.1, "add_offset": 0}

        def endaccess(self):
            pass

    class Dataset:
        def __init__(self, path, mode):
            self.slot = (int(Path(path).name.split(".")[1][5:]) - 1) // 4

        def select(self, name):
            raw.flat[:3] = [20, 30, 255 if self.slot < 10 else 40]
            std.flat[:3] = [255 if self.slot == 1 else 7, 7, 7]
            return Field({"Lai_500m": raw, "FparLai_QC": qc,
                          "FparExtra_QC": extra, "LaiStdDev_500m": std}[name])

        def datasets(self):
            return {} if self.slot == 0 else {"LaiStdDev_500m": None}

        def end(self):
            pass

    monkeypatch.setattr(hdf, "SD", Dataset)
    paths = [Path(f"MCD15A3H.A2005{slot * 4 + 1:03d}.h00v00.061.1.hdf") for slot in range(92)]
    calendar = {2005: pentad_calendar(2005, 2005, 73, params["time"]["index_base_year"])}
    grid = [dict(grid_id="g", block_id="b", area_km2=1., baseline_land_cover="grassland")]
    active = {("g", 2005, "dynamic"): list(range(73))}
    audit = [];validation=[];manifest=[]
    rows = vegetation_years(paths, grid, [102, 34, 115, 41], calendar, active, params,
                            lambda *args, **kwargs: None, audit_rows=audit,validation_rows=validation,
                            validation_manifest=manifest)
    assert len(rows) == len(audit) == 1
    assert len(validation)==len(manifest)==params["lai"]["denoise_validation"]["pixels_per_grid_tile"]
    assert validation[0]["sample_id"]==manifest[0]["sample_id"]
    assert manifest[0]["area_m2"]==pytest.approx(total/3)
    assert rows[0]["annual_valid"] is valid
    assert audit[0]["aerosol_fraction"] == pytest.approx(1 / 3)
    assert audit[0]["saturated_fraction"] == pytest.approx(1 / 3)
    assert audit[0]["missing_file_slot_fraction"] == pytest.approx(0)
    assert audit[0]["stddev_mean"] == pytest.approx(.7)
    assert audit[0]["annual_observed_area_slot_fraction"] == pytest.approx(1-audit[0]["qa_rejected_fraction"])
    assert audit[0]["active_observed_area_day_fraction"] == pytest.approx(rows[0]["temporal_coverage"]*rows[0]["spatial_coverage"])
    hist=json.loads(audit[0]["stddev_area_slot_histogram"])
    assert set(hist)=={"7"}
    assert hist["7"] == pytest.approx(audit[0]["stddev_available_fraction"] * total * 92)
    special=json.loads(audit[0]["stddev_special_area_slot_histogram"])
    assert special.get("255",0) == pytest.approx(total/3 if valid else 0)
    assert audit[0]["stddev_missing_field_area_slots"] == pytest.approx(total*2/3 if valid else 0)
    truth = np.tile([20., 30., 40.], (92, 1))
    raw_product = truth.astype(np.uint8)
    raw_product[:10, 2] = 255
    qc_product = np.tile(np.array([0, 32, 0], dtype=np.uint8), (92, 1))
    extra_product = np.tile(np.array([8, 0, 0], dtype=np.uint8), (92, 1))
    product = simulated_native_product_year(truth, raw_product, qc_product, extra_product,
                                            [1., 1., 1.], 2005, params,
                                            active_pentads=list(range(73)))
    assert product["qa_total"] == 92 * 3
    assert product["qa_rejected"] == pytest.approx(audit[0]["qa_rejected_fraction"] * product["qa_total"])
    assert product["qa_accepted"] + product["qa_rejected"] == product["qa_total"]
    assert product["spatial_coverage"] == pytest.approx(rows[0]["spatial_coverage"])
    if valid:
        assert product["observed_annual"] == pytest.approx(rows[0]["vegetation_annual_mean"])
        assert product["temporal_coverage"] == pytest.approx(rows[0]["temporal_coverage"])
    else:
        assert product["status"] == "original_coverage_failed"
    if valid:
        assert rows[0]["vegetation_annual_mean"] == pytest.approx(3.)
        assert rows[0]["spatial_coverage"] == pytest.approx(1.)
        assert audit[0]["qa_rejected_fraction"] == pytest.approx(10 / (92 * 3))
        assert audit[0]["stddev_available_fraction"] == pytest.approx(1 - 13 / (92 * 3))
        truth = np.tile([20., 30., 40.], (92, 1))
        observed = truth.copy()
        observed[:10, 2] = np.nan
        synthetic = simulated_native_grid_year(truth, observed, [1., 1., 1.], 2005, params,
                                               active_pentads=list(range(73)))
        assert synthetic["observed_annual"] == pytest.approx(rows[0]["vegetation_annual_mean"])
        assert synthetic["temporal_coverage"] == pytest.approx(rows[0]["temporal_coverage"])
        assert synthetic["spatial_coverage"] == pytest.approx(rows[0]["spatial_coverage"])
    else:
        assert rows[0]["vegetation_annual_mean"] is None
        assert rows[0]["spatial_coverage"] == pytest.approx(1 / 3)
        assert audit[0]["qa_rejected_fraction"] == pytest.approx((2 * 92 + 10) / (92 * 3))
