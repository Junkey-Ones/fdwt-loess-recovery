"""脚本名：run_gldas_downstream.py（编排层 · 替代陆面产品 M3–M5）。

功能简介：基于 M2 已验收交接复用 M3–M5，准备 M9 跨产品输入。
作者：Codex。版本：v0.1.0。
输入：本次 M2 表、已验收地类物候原始文件和冻结配置。
输出：M9 暂存目录中的产品交接；原子发布及回执由统一入口负责。
其他文件：无。运行：python -m workflow.run_module M9。
退出码：由统一入口定义。
"""
from copy import deepcopy
import json
from pathlib import Path

import pyarrow.parquet as pq

from .freeze_m0 import atomic_write, json_bytes
from .progress import emit


def prepare_gldas_handoffs(stage, tables, support_path, native_sources, params, plan, matrix,
                           schema, bbox, progress):
    """对两种主网格组合和原生网格构造气候态、事件和结局交接。"""
    from src.M3.scr_prepare_support import prepare_support
    from src.M3.scr_prepare_native_support import prepare_native_support
    from .run_downstream import compute_module, write_climatology, write_table

    if not native_sources:
        raise ValueError("GLDAS 原生网格复算缺少 MCD12Q1/Q2 年度原生支撑。")
    main_grid = pq.read_table(tables["grid_manifest"]).to_pylist()
    native_grid_path = tables["grid_manifest_gldas_native_025"]
    native_grid = pq.read_table(native_grid_path).to_pylist()
    native_params = deepcopy(params)
    native_params["grid"]["resolution_deg"] = params["native_gldas"]["resolution_deg"]
    native_records, native_audit = prepare_native_support(native_sources, native_grid, native_params, bbox,
        lambda name, detail, **counts: emit(progress, "M9", "准备 GLDAS 原生空间支撑", detail, **counts))
    atomic_write(stage / "gldas_native_support.json", json_bytes(native_records))
    atomic_write(stage / "gldas_native_support_audit.json", json_bytes(native_audit))
    main_records = json.loads(Path(support_path).read_bytes())
    combinations = [("gldas21__gldas21", tables["grid_pentad_base_gldas21__gldas21"],
                     tables["grid_manifest"], main_grid, main_records, params, "gldas21__gldas21"),
                    ("gldas_native_025", tables["grid_pentad_base_gldas_native_025"],
                     native_grid_path, native_grid, native_records, native_params, "gldas21__gldas21")]
    combined = "grid_pentad_base_gldas21__chirps20"
    if combined in tables:
        combinations.append(("gldas21__chirps20", tables[combined], tables["grid_manifest"],
                             main_grid, main_records, params, "gldas21__chirps20"))
    output = {}
    for suffix, base_path, grid_path, grid, records, settings, combo in combinations:
        emit(progress, "M9", "复算 GLDAS 事件与结局", suffix)
        class ProductProgress:
            """把复算内部模块进度归到当前 M9 阶段，不改写主链模块状态。"""
            def event(self, event):
                emit(progress, "M9", "复算 GLDAS 事件与结局",
                     f"{suffix} · {event.module} {event.stage} {event.detail}", done=event.done,
                     total=event.total, unit=event.unit, operation=event.operation, path=event.path)
        product_progress = ProductProgress() if progress is not None else None
        subdir = stage / f"alternative_{suffix}"
        subdir.mkdir()
        support, masks, phenology = prepare_support(records, grid, settings, plan["variant"])
        write_table(subdir / "grid_mask.parquet", masks, schema["grid_mask"])
        write_table(subdir / "grid_phenology_year.parquet", phenology, schema["grid_phenology_year"])
        write_climatology(subdir, base_path, support, settings, combo, schema, product_progress)
        local_tables = {"grid_manifest": grid_path, "grid_pentad": subdir / "grid_pentad.parquet"}
        alt_plan = {**plan, "product_combo": combo}
        for module in ("M4", "M5"):
            result, status, _ = compute_module(module, local_tables, {}, settings, alt_plan, matrix,
                                               schema=schema, progress=product_progress)
            if status != "passed":
                raise ValueError(f"{suffix} 的 {module} 未通过：{status}")
            for name, rows in result.items():
                definition = schema["event_master" if name == "event_master_base" else name]
                if name == "event_master_base":
                    definition = {**definition, "columns": [field for field in definition["columns"]
                                                            if field != "route1_FR_eligible"]}
                target = subdir / f"{name}.parquet"
                write_table(target, rows, definition)
                local_tables[name] = target
        output[f"event_master_{suffix}"] = subdir / "event_master.parquet"
        output[f"grid_pentad_{suffix}"] = subdir / "grid_pentad.parquet"
        output[f"grid_manifest_{suffix}"] = grid_path
    return output
