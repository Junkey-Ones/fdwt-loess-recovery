"""地形局部梯度在边界与缺失邻域下的合成检查。
作者：Codex。版本：2026-11-28。输入：合成高程；输出：pytest结果。
运行：python -m pytest tests/scr_check_static_edge.py。
"""
import numpy as np
import pytest
from src.M6.scr_prepare_static import slope_patch


def test_slope_uses_local_neighbours_outside_the_reporting_region():
    y,x=np.mgrid[1:-2:-1,-1:2]
    elevation=100.+3*x+2*y
    lat=np.array([[35.]])
    phi=np.deg2rad(35.)
    e2=.0066943799901413165
    factor=1-e2*np.sin(phi)**2
    step=np.deg2rad(1/3600)
    dx=step*6378137*np.cos(phi)/np.sqrt(factor)
    dy=step*6378137*(1-e2)/factor**1.5
    expected=np.rad2deg(np.arctan(np.hypot(3/dx,2/dy)))
    original=slope_patch(elevation,lat)[0,0]
    assert original==pytest.approx(expected,rel=1e-12)
    # 即使该邻点在研究区外，局部坡度仍使用它；区域权重另行裁剪。
    changed=elevation.copy();changed[0,0]+=10
    assert slope_patch(changed,lat)[0,0]!=pytest.approx(original)


def test_slope_missing_neighbours_are_not_filled_or_silently_reused():
    y,x=np.mgrid[1:-2:-1,-1:2]
    elevation=(100.+3*x+2*y).astype(float)
    lat=np.array([[35.]])
    elevation[0,0]=np.nan
    # 其余8点仍可唯一拟合二次面，恢复同一局部平面。
    full=(100.+3*x+2*y).astype(float)
    assert slope_patch(elevation,lat)[0,0]==pytest.approx(slope_patch(full,lat)[0,0],rel=1e-12)
    elevation.flat[[1,2,3]]=np.nan
    assert np.isnan(slope_patch(elevation,lat)[0,0])
