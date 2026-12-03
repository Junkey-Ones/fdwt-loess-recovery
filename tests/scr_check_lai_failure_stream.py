"""降噪失败逐像元明细的有界写出及空表契约。
作者：Codex。版本：2026-11-28。输入：合成表；输出：pytest结果。
运行：python -m pytest tests/scr_check_lai_failure_stream.py。
"""
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from workflow.run_module import load_config,DEFAULT_CONFIG
from src.M6.scr_prepare_native import prepare_native_inputs


@pytest.mark.parametrize("n_rows",[0,2050])
def test_failure_stream_is_complete_and_has_schema_when_empty(tmp_path,monkeypatch,n_rows):
    params=load_config(DEFAULT_CONFIG)
    tables={}
    def table(name,rows):
        path=tmp_path/f"{name}.parquet"
        pq.write_table(pa.Table.from_pylist(rows),path)
        tables[name]=path
    table("grid_manifest",[dict(grid_id="g",block_id="b")])
    table("time_pentad_calendar",[dict(year=2005,pentad=1)])
    table("grid_active_pentad",[dict(grid_id="g",year=2005,pentad=1,phenology_mode="test",active_flag=True)])
    def fake(*args, failure_sink=None, **kwargs):
        assert failure_sink is not None
        for pixel in range(n_rows):
            failure_sink(dict(grid_id="g",year=2005,tile="h00v00",pixel_id=pixel,area_m2=1.,
                n_observed=5,n_failed=2,n_failed_short=1,n_failed_rank=1,n_failed_numerical=0,
                denoise_method="local_sg",denoise_version="test",denoise_params_hash="hash"))
        return []
    monkeypatch.setattr("src.M6.scr_prepare_vegetation.vegetation_years",fake)
    path=tmp_path/"failure.parquet"
    prepare_native_inputs({"vegetation_grid_year":[tmp_path/"source"]},tables,params,
                          params["study_area"]["rectangle_bbox"],lambda *args,**kwargs:None,
                          native_failure_path=path)
    output=pq.read_table(path)
    schema=load_config(DEFAULT_CONFIG.parent/"schema_registry.yaml")["tables"]["lai_denoise_failure"]
    assert output.column_names==schema["columns"] and output.num_rows==n_rows
    if n_rows:
        assert output.column("pixel_id").to_pylist()==list(range(n_rows))


def test_external_failure_table_validates_identity_and_failure_counts(tmp_path):
    from src.M6.scr_denoise_lai import method_identity
    from workflow.run_downstream import validate_external_lai_failures
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise"]["method"]="whittaker"
    schema=load_config(DEFAULT_CONFIG.parent/"schema_registry.yaml")["tables"]["lai_denoise_failure"]
    grid=tmp_path/"grid.parquet"
    pq.write_table(pa.Table.from_pylist([dict(grid_id="g")]),grid)
    row=dict(grid_id="g",year=2005,tile="h26v05",pixel_id=12,area_m2=100.,n_observed=8,n_failed=2,
             n_failed_short=2,n_failed_rank=0,n_failed_numerical=0,**method_identity(params))
    path=tmp_path/"failure.parquet"
    pq.write_table(pa.Table.from_pylist([row]).select(schema["columns"]),path)
    validate_external_lai_failures(path,params,schema,grid)
    annual=tmp_path/"annual.parquet"
    quality=tmp_path/"quality.parquet"
    pq.write_table(pa.Table.from_pylist([dict(grid_id="g",year=2005,vegetation_product="mcd15a3h",total_native_area=1000.)]),annual)
    pq.write_table(pa.Table.from_pylist([dict(grid_id="g",year=2005,failed_area_fraction=.1,**method_identity(params))]),quality)
    validate_external_lai_failures(path,params,schema,grid,annual_path=annual,quality_path=quality)
    pq.write_table(pa.Table.from_pylist([row,row]).select(schema["columns"]),path)
    with pytest.raises(ValueError,match="重复像元主键"):
        validate_external_lai_failures(path,params,schema,grid)
    pq.write_table(pa.Table.from_pylist([row]).select(schema["columns"]),path)
    empty=pq.read_table(path).slice(0,0)
    pq.write_table(empty,path)
    with pytest.raises(ValueError,match="不闭合"):
        validate_external_lai_failures(path,params,schema,grid,annual_path=annual,quality_path=quality)
    bad={**row,"n_failed_short":1}
    pq.write_table(pa.Table.from_pylist([bad]).select(schema["columns"]),path)
    with pytest.raises(ValueError,match="无效记录"):
        validate_external_lai_failures(path,params,schema,grid)
    pq.write_table(pa.Table.from_pylist([row]).select(schema["columns"]),path)
    params["lai"]["denoise"]["whittaker_lambda"]=100
    with pytest.raises(ValueError,match="不匹配"):
        validate_external_lai_failures(path,params,schema,grid)
