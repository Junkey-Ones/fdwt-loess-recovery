"""原生LAI扰动保持时空标识、缺测和面积权重。
作者：Codex。版本：2026-11-28。输入：合成像元；输出：pytest结果。
运行：python -m pytest tests/scr_check_lai_perturb.py。
"""
import json
import numpy as np
import pytest
from workflow.run_module import load_config,DEFAULT_CONFIG
from src.M6.scr_perturb_lai import empirical_residuals,perturb_stack,aggregate_perturbed,annual_realization,native_pixel_block


def test_only_selection_residuals_are_used():
    rows=[dict(candidate="w",phase="selection",split="development",hidden_residual_values=json.dumps([1,3])),
          dict(candidate="w",phase="evaluation",split="holdout",hidden_residual_values=json.dumps([1000]))]
    assert empirical_residuals(rows,"w").tolist()==[-1,1]
    with pytest.raises(ValueError,match="经验残差"):
        empirical_residuals(rows,"other")


@pytest.mark.parametrize("mode",["independent","block_year"])
def test_repeated_year_and_pixel_order_are_stable(mode):
    p=load_config(DEFAULT_CONFIG)
    data=np.array([[20.,30.],[255.,40.],[25.,45.],[30.,50.],[35.,55.]])
    options=dict(grid_id="g",year=2007,block_id="b",residuals=np.array([-.2,.1,.3]),scale=1,
                 mode=mode,repetition=4,params=p)
    pixels=["h26v05:3000000","h26v05:3000001"]
    a,audit=perturb_stack(data,pixels,**options)
    b,_=perturb_stack(data[:,::-1],pixels[::-1],**options)
    np.testing.assert_allclose(a,b[:,::-1],equal_nan=True)
    assert np.isnan(a[1,0]) and audit["n_observed"]==9
    unchanged,_=perturb_stack(data,pixels,**{**options,"scale":0})
    np.testing.assert_allclose(unchanged,np.where(data<=100,data,np.nan),equal_nan=True)
    # 同一原生像元跨相邻目标格点和空间块仍是同一物理观测。
    adjacent,_=perturb_stack(data,pixels,**{**options,"grid_id":"adjacent","block_id":"other"})
    np.testing.assert_allclose(a,adjacent,equal_nan=True)


def test_native_pixel_block_matches_independent_spherical_projection():
    from pyproj import Transformer
    p=load_config(DEFAULT_CONFIG);bbox=p["study_area"]["rectangle_bbox"]
    radius=p["lai"]["denoise_validation"]["modis_sphere_radius_m"]
    pixel="h26v05:3000000";idx=3000000;iy,ix=divmod(idx,2400)
    tile=np.pi*radius/18
    x=-np.pi*radius+(26+(ix+.5)/2400)*tile
    y=np.pi*radius/2-(5+(iy+.5)/2400)*tile
    inv=Transformer.from_crs(f"+proj=sinu +R={radius} +units=m", "EPSG:4326",always_xy=True)
    lon,lat=inv.transform(x,y)
    lat0=(bbox[1]+bbox[3])/2;lon0=(bbox[0]+bbox[2])/2
    projection=Transformer.from_crs("EPSG:4326",f"+proj=laea +lat_0={lat0} +lon_0={lon0} +R={p['native_era5land']['earth_radius_km']*1000} +units=m",always_xy=True)
    xx,yy=projection.transform(lon,lat);size=p["block"]["km"]*1000
    expected=f"{int(np.floor(xx/size))}:{int(np.floor(yy/size))}"
    assert native_pixel_block(pixel,tuple(bbox),radius,p["native_era5land"]["earth_radius_km"],p["block"]["km"])==expected
    with pytest.raises(ValueError,match="像元身份"):
        native_pixel_block("bad",tuple(bbox),radius,p["native_era5land"]["earth_radius_km"],p["block"]["km"])


def test_annual_area_weighting_and_failed_method():
    p=load_config(DEFAULT_CONFIG)
    values=np.array([[20.,40.],[30.,50.]])
    annual,status=aggregate_perturbed(values,[1,3],[[(0,4)],[(1,4)]],[0,1],p)
    assert status=="passed" and annual==pytest.approx((2.5+3*4.5)/4)
    p["lai"]["denoise"]["method"]="whittaker"
    assert aggregate_perturbed(values,[1,3],[[(0,4)],[(1,4)]],[0,1],p)==(None,"denoise_failed")


def test_failed_pixel_outside_active_season_still_blocks_candidate():
    """扰动重算沿用生产链逐像元年失败门，不能只检查活跃候有值的像元。"""
    p=load_config(DEFAULT_CONFIG)
    p["lai"]["denoise"]["method"]="whittaker"
    values=np.full((10,2),255.)
    values[:,0]=np.arange(10)+20
    values[[7,8],1]=[30,31]
    weights=[[(i,4)] for i in range(10)]
    assert aggregate_perturbed(values,[1,1],weights,list(range(5)),p)==(None,"denoise_failed")


def test_complete_native_area_is_required():
    p=load_config(DEFAULT_CONFIG)
    row=dict(grid_id="g",year=2005,block_id="b",pixel_ids=["tile:1","tile:2"],
        areas=[1.,3.],stack=np.array([[20.,40.],[30.,50.]]),weights=[[(0,4)],[(1,4)]],
        active=[0,1],annual_valid=True)
    result=annual_realization([row],{"g":4},[-.1,.1],mode="independent",scale=0,repetition=0,params=p)
    assert result[0]["vegetation_annual_mean"]==pytest.approx(4.) and result[0]["status"]=="passed"
    with pytest.raises(ValueError,match="未覆盖完整"):
        annual_realization([row],{"g":5},[-.1,.1],mode="independent",scale=0,repetition=0,params=p)
