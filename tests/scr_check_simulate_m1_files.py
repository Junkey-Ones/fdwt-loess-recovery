"""合成NetCDF通过生产M1字段审计与解码。"""
from datetime import date

import numpy as np
import pytest

from src.M7.scr_simulate_hourly_null import hourly_null_inputs
from src.M7.scr_simulate_m1_files import audit_synthetic_month
from workflow.run_module import DEFAULT_CONFIG, load_config


def test_synthetic_month_roundtrip_through_m1():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["calibration"]["block_count"]=1
    params["time"]["year_end"]=2003
    params["clim"]["base_window"]=[2003,2003]
    source=next(hourly_null_inputs(params,"null_clean",0))["hourly"]["hourly"]
    month={name:values[:31*24] for name,values in source.items()}
    result=audit_synthetic_month(date(2003,1,1),month,params)
    for name,values in month.items():
        np.testing.assert_allclose(result[name],values,equal_nan=True)
    with pytest.raises(ValueError,match="完整等长小时轴"):
        audit_synthetic_month(date(2003,1,1),{**month,"tp":month["tp"][:-1]},params)
