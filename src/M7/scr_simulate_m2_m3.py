"""脚本名：scr_simulate_m2_m3.py（M7 · 合成逐日数据的上游处理）。

功能：将调用方提供的合成逐日水文和气象量送入生产M2候聚合与M3气候态。
输入：逐格点逐日记录、已构造的物候和地类支持、统一参数与产品组合。
输出：M3气候态、候记录与活跃候；不读取或写入正式产物。
运行：由模拟校准调用或合成测试调用。
"""
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from src.M2.scr_prepare_era5land import FLUX, FLUX_NAMES, STATE, aggregate_pentad, daily_flux, pentad_calendar
from src.M3.scr_build_climatology import build_climatology


def synthetic_hourly_to_daily(grid_id, first_date, hourly, next_midnight, params):
    """合成ERA5-Land小时状态和累积通量转换为逐日输入；未替代M1原始文件验收。"""
    state_fields = ("swvl1", "swvl2", "swvl3", "swvl4", "t2m")
    required = (*state_fields, *FLUX_NAMES)
    if not isinstance(first_date, date) or any(name not in hourly for name in required):
        raise ValueError("合成小时输入缺少起始日期或字段。")
    arrays = {name: np.asarray(hourly[name], dtype=float) for name in required}
    length = len(arrays["t2m"])
    if not length or length % 24 or any(value.ndim != 1 or len(value) != length for value in arrays.values()):
        raise ValueError("合成小时输入必须为等长、完整日的一维序列。")
    if set(next_midnight) != set(FLUX_NAMES):
        raise ValueError("合成小时输入缺少末日次日零时累计通量。")
    cfg = params["native_era5land"]
    means = {name: value.reshape(-1, 24).mean(axis=1) for name, value in arrays.items() if name in state_fields}
    root = sum(means[f"swvl{i}"] * thickness for i, thickness in enumerate(cfg["root_layer_thickness_m"], 1))
    state = dict(sm_0_100_mm=root * cfg["mm_per_m"],
                 sm_deep_mm=means["swvl4"] * cfg["deep_layer_thickness_m"] * cfg["mm_per_m"],
                 t2m_c=means["t2m"] - cfg["kelvin_offset"])
    flux = {output: daily_flux(name, arrays[name], np.asarray(next_midnight[name], dtype=float), cfg)
            for name, output in FLUX_NAMES.items()}
    rows = []
    for i in range(length // 24):
        record = {"grid_id": grid_id, "date": first_date + timedelta(days=i)}
        for name, values in {**state, **flux}.items():
            record[name] = float(values[i]) if np.isfinite(values[i]) else None
        rows.append(synthetic_daily_water_balance(record))
    return rows


def synthetic_daily_water_balance(row):
    """从逐日基本分量构造与生产M2一致的径流及水量平衡，缺测向下游传播。"""
    fields = ("p_mm", "et_loss_mm", "runoff_surface_mm", "runoff_subsurface_mm")
    if any(field not in row for field in fields):
        raise ValueError("合成逐日输入缺少水量平衡分量。")
    def finite(field):
        value = row[field]
        return value is not None and np.isfinite(value)
    runoff = (row["runoff_surface_mm"] + row["runoff_subsurface_mm"]
              if finite("runoff_surface_mm") and finite("runoff_subsurface_mm") else None)
    balance = row["p_mm"] - row["et_loss_mm"] - runoff if runoff is not None and finite("p_mm") and finite("et_loss_mm") else None
    for name, derived in (("runoff_mm", runoff), ("balance_mm", balance)):
        if name not in row:
            continue
        supplied = row[name]
        if (derived is None and supplied is not None and np.isfinite(supplied)) or (
                derived is not None and (supplied is None or not np.isfinite(supplied)
                                         or not np.isclose(supplied, derived, rtol=1e-12, atol=1e-12))):  # 数值一致性容差
            raise ValueError(f"合成逐日{name}与基本分量不一致。")
    return {**row, "runoff_mm": runoff, "balance_mm": balance}


def aggregate_synthetic_daily(rows, support, params, combo):
    """按日历完整性核对合成输入，使用生产M2/M3处理，不自行赋予模拟真值。"""
    by_grid = defaultdict(dict)
    for row in rows:
        grid, day = row["grid_id"], row["date"]
        if not isinstance(day, date) or day in by_grid[grid]:
            raise ValueError("合成逐日输入日期无效或格点日期重复。")
        row = synthetic_daily_water_balance(row)
        if any(name not in row for name in (*STATE, *FLUX)):
            raise ValueError("合成逐日输入缺少M2状态或通量字段。")
        by_grid[grid][day] = row
    if set(by_grid) != set(support):
        raise ValueError("合成逐日格点与M3支持格点不一致。")
    if not rows:
        return [], [], []
    first = min(day.year for data in by_grid.values() for day in data)
    last = max(day.year for data in by_grid.values() for day in data)
    calendar = pentad_calendar(first, last, params["time"]["pentads_per_year"],
                               params["time"]["index_base_year"])
    pentads = []
    for grid, daily in sorted(by_grid.items()):
        for period in calendar:
            dates = [period["start_date"] + timedelta(days=i) for i in range(period["n_days"])]
            if any(day not in daily for day in dates):
                raise ValueError(f"合成逐日输入缺少日历记录：{grid} {period['year']} {period['pentad']}")
            days = {name: np.asarray([daily[day][name] if daily[day][name] is not None else np.nan
                                      for day in dates], dtype=float) for name in (*STATE, *FLUX)}
            values = aggregate_pentad(days, params["time"])
            values = {key: value.item() if isinstance(value, np.ndarray) and value.ndim == 0 else value
                      for key, value in values.items()}
            values = {key: (None if isinstance(value, (float, np.floating)) and not np.isfinite(value)
                            else value.item() if isinstance(value, np.generic) else value)
                      for key, value in values.items()}
            valid = all(values[name] is not None and np.isfinite(values[name]) for name in (*STATE, *FLUX))
            pentads.append({**period, **values, "grid_id": grid, "grid_version": "simulation",
                            "support_id": "own_full", "qc_status": "passed" if valid else "missing"})
    return build_climatology(pentads, support, params, combo)


def simulate_daily_event_chain(rows, support, params, combo):
    """合成逐日输入依次通过生产M2—M5与M7风险集；不假设事件已知。"""
    from src.M4.scr_detect_events import detect_events
    from src.M5.scr_derive_outcomes import derive_outcomes
    from src.M7.scr_route1_summary import recovery_risk

    climate, pentads, active = aggregate_synthetic_daily(rows, support, params, combo)
    events, event_audit = detect_events(pentads, params)
    derived, precip, branch, trajectory = derive_outcomes(events, pentads, params)
    risk = recovery_risk(derived, pentads, params)
    return dict(climate=climate, pentads=pentads, active=active, events=derived,
                event_audit=event_audit, precip=precip, branch=branch,
                trajectory=trajectory, risk=risk)


def simulate_daily_q3_chain(rows, support, vegetation, covariates, blocks, params, identity, combo, *, variant="main"):
    """在合成事件链后调用M6暴露连接和M7四个LAI模型；输入须由调用方生成。"""
    chain = simulate_daily_event_chain(rows, support, params, combo)
    return _fit_q3(chain, vegetation, covariates, blocks, params, identity, variant)


def _fit_q3(chain, vegetation, covariates, blocks, params, identity, variant):
    """对已经计算的事件与风险集连接暴露和模型，避免重复重建上游。"""
    from src.M6.scr_link_exposures import link_exposures
    from src.M7.scr_fit_route1_models import fit_route1_models

    if any(event["grid_id"] not in blocks for event in chain["events"]):
        raise ValueError("合成事件缺少登记空间块。")
    exposures, cluster_audit = link_exposures(chain["events"], chain["pentads"], vegetation,
                                               covariates, params, variant=variant)
    fit = fit_route1_models(chain["events"], exposures, chain["risk"], blocks, {}, params, identity,
                            selection="q3_lai")
    return {**chain, "exposures": exposures, "exposure_cluster_audit": cluster_audit, "q3": fit}


def simulate_hourly_q3_chain(hourly_inputs, support, vegetation, covariates, blocks, params, identity, combo, *, variant="main"):
    """逐格点小时输入经M2—M7；调用方负责生成数据和独立真值。"""
    if set(hourly_inputs) != set(support):
        raise ValueError("合成小时输入与M3支持格点不一致。")
    daily = []
    for grid_id, source in sorted(hourly_inputs.items()):
        if not {"first_date", "hourly", "next_midnight"}.issubset(source):
            raise ValueError("合成小时格点缺少起始日期、小时字段或次日零时值。")
        daily.extend(synthetic_hourly_to_daily(grid_id, source["first_date"], source["hourly"],
                                               source["next_midnight"], params))
    result = simulate_daily_q3_chain(daily, support, vegetation, covariates, blocks, params, identity,
                                     combo, variant=variant)
    result["daily"] = daily
    return result


def simulate_hourly_native_q3_chain(hourly_inputs, support, lai_records, covariates, blocks,
                                    params, identity, combo, *, variant="main"):
    """从合成小时气象及原生LAI观测构建Q3；LAI物候使用同一次M3活跃候。"""
    chain = prepare_hourly_native_chain(hourly_inputs, support, lai_records, params, combo)
    return _fit_q3(chain, chain["vegetation"], covariates, blocks, params, identity, variant)


def prepare_hourly_native_chain(hourly_inputs, support, lai_records, params, combo):
    """生成各格点事件、风险及LAI年表；模型可在汇合所有格点后统一拟合。"""
    from src.M7.scr_simulate_lai_observation import simulated_vegetation_rows

    if set(hourly_inputs) != set(support):
        raise ValueError("合成小时输入与M3支持格点不一致。")
    daily = []
    for grid_id, source in sorted(hourly_inputs.items()):
        daily.extend(synthetic_hourly_to_daily(grid_id, source["first_date"], source["hourly"],
                                               source["next_midnight"], params))
    chain = simulate_daily_event_chain(daily, support, params, combo)
    active = defaultdict(list)
    for row in chain["active"]:
        if row["active_flag"]:
            active[row["grid_id"], row["year"]].append(row["pentad"] - 1)
    records = []
    for record in lai_records:
        key = record["grid_id"], record["year"]
        periods = active.get(key, [])
        if not periods:
            raise ValueError("合成LAI格点年缺少同一M3活跃候。")
        if "active_pentads" in record and record["active_pentads"] != periods:
            raise ValueError("合成LAI活跃候与同一M3输出不一致。")
        records.append({**record, "active_pentads": periods})
    vegetation, annual_truth, diagnostics = simulated_vegetation_rows(records, params)
    return {**chain, "daily": daily, "vegetation": vegetation,
            "lai_annual_truth": annual_truth, "lai_diagnostics": diagnostics}
