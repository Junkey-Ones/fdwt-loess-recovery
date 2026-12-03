"""按替代陆面产品本身的事件、土层、气候态与空间块派生深层风险队列。"""
from collections import defaultdict
from itertools import groupby

from src.M5.scr_vertical_state import derive_vertical_state
from src.M6.scr_vertical_cohort import build_vertical_cohort


def product_cohort(events, pentads, grids, params, combo):
    """在已登记的产品原生支撑内建队列，候表已按网格版本、格点与支撑排序。"""
    blocks = {(row["grid_version"], row["grid_id"]): row["block_id"] for row in grids}
    if len(blocks) != len(grids):
        raise ValueError("替代产品格点登记重复。")
    pending = defaultdict(list)
    for event in events:
        pending[event["grid_version"], event["grid_id"], event["support_id"]].append(event)
    output = []
    for key, records in groupby(pentads, key=lambda r: (r["grid_version"], r["grid_id"], r["support_id"])):
        group = pending.pop(key, [])
        if not group:
            continue
        rows = list(records)
        if any(r["product_combo"] != combo for r in rows):
            raise ValueError(f"替代陆面候序列产品与登记不符：{combo}")
        states = list(derive_vertical_state(group, rows, params))
        output.extend(build_vertical_cohort(group, states, {key[1]: blocks[key[:2]]}, params))
    if pending:
        raise ValueError(f"替代产品事件缺少对应原生格点候序列：{combo}")
    return output
