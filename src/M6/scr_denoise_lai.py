"""脚本名：scr_denoise_lai.py（M6 · 事件前 LAI 降噪）。

功能：逐完整年度处理原生像元，缺测位置不作为新增观测。
作者：Codex。版本：2026-11-27。
输入：四日槽位数组和统一配置；输出：浮点数组、质量及失败统计。
日志和文件：由统一入口写入本模块产物。运行：workflow.run_module M6。
"""
from hashlib import sha256
from functools import lru_cache
import json
import numpy as np
from scipy.linalg import solveh_banded


@lru_cache(maxsize=128)
def _penalty_bands(length, order):
    """缓存年度段长度对应的差分罚矩阵，避免逐像元重复构造稠密矩阵。"""
    d=np.diff(np.eye(length),n=order,axis=0)
    matrix=d.T@d
    band=np.zeros((order+1,length))
    for k in range(order+1):
        band[k,:length-k]=np.diag(matrix,-k)
    return band


def method_identity(params):
    """核验配置并生成科学参数身份，不按模型结局选择参数。"""
    cfg = params["lai"].get("denoise", {"method": "none"})
    method = cfg["method"]
    if method not in {"none", "whittaker", "local_sg"}:
        raise ValueError("LAI降噪方法未登记。")
    if method != "none" or params["lai"].get("denoise_validation",{}).get("enabled",False):
        penalties=cfg["whittaker_candidates"];windows=cfg["sg_candidates"]
        if (not isinstance(penalties,list) or not penalties or any(
                isinstance(v,bool) or not isinstance(v,(int,float)) or not np.isfinite(v) or v<=0 for v in penalties)
                or len(set(penalties))!=len(penalties)):
            raise ValueError("Whittaker候选须为不重复的有限正数。")
        if (not isinstance(windows,list) or not windows or any(
                isinstance(v,bool) or not isinstance(v,int) or v<3 or v%2!=1 for v in windows)
                or len(set(windows))!=len(windows)):
            raise ValueError("局部SG候选须为不重复且不小于3的奇数。")
        if (cfg["difference_order"]!=2 or cfg["polynomial_order"]!=2
                or isinstance(cfg["min_segment_observations"],bool)
                or not isinstance(cfg["min_segment_observations"],int) or cfg["min_segment_observations"]<3
                or isinstance(cfg["max_gap_slots"],bool) or not isinstance(cfg["max_gap_slots"],int)
                or cfg["max_gap_slots"]<0):
            raise ValueError("首期降噪只支持二阶差分、二阶多项式及有效的分段设置。")
    if method == "whittaker" and (isinstance(cfg["whittaker_lambda"],bool) or cfg["whittaker_lambda"] not in cfg["whittaker_candidates"]):
        raise ValueError("Whittaker参数不在冻结候选集合内。")
    if method == "local_sg" and (isinstance(cfg["sg_window"],bool) or not isinstance(cfg["sg_window"],int)
                                 or cfg["sg_window"] not in cfg["sg_candidates"]):
        raise ValueError("局部SG窗口不在冻结候选集合内。")
    return dict(denoise_method=method, denoise_version=cfg.get("version", "none"),
                denoise_params_hash=sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest())


def smooth_series(values, cfg, *, predict_missing=False):
    """处理单像元年序列；验证遮挡时可返回内部预测，生产默认只保留观测位置。"""
    y = np.asarray(values, dtype=float)
    low, high = cfg.get("valid_raw_range", [0, 100])
    observed = np.isfinite(y) & (y >= low) & (y <= high)
    if cfg["method"] == "none":
        return np.where(observed, y, np.nan), dict(n_observed=int(observed.sum()), n_failed=0, n_clipped=0,
            n_failed_short=0, n_failed_rank=0, n_failed_numerical=0)
    indices = np.flatnonzero(observed)
    result = np.full(y.shape, np.nan)
    reasons = np.zeros(y.shape, dtype=np.uint8)  # 1=短段，2=局部秩不足，3=数值失败
    clipped = 0
    segments = np.split(indices, np.flatnonzero(np.diff(indices)-1 > cfg["max_gap_slots"]) + 1)
    for points in segments:
        if len(points) < cfg["min_segment_observations"]:
            reasons[points] = 1
            continue
        first, last = points[0], points[-1] + 1
        local = y[first:last]
        mask = observed[first:last]
        fitted = np.full(len(local), np.nan)
        if cfg["method"] == "whittaker":
            # 五对角正定系统，避免为每像元使用稠密求解。
            band = cfg["whittaker_lambda"] * _penalty_bands(len(local),cfg["difference_order"])
            band[0] += mask.astype(float)
            try:
                fitted = solveh_banded(band, np.where(mask, local, 0.), lower=True, check_finite=True)
            except (ValueError, np.linalg.LinAlgError):
                reasons[points] = 3
                continue
        else:
            half = cfg["sg_window"] // 2
            for i in range(len(local)):
                positions = np.arange(max(0, i-half), min(len(local), i+half+1))
                positions = positions[mask[positions]]
                x = positions-i  # 等间隔四日槽位，平移缩放不改变预测截距。
                design = np.vander(x, cfg["polynomial_order"]+1, increasing=True)
                if len(x) <= cfg["polynomial_order"]:
                    if mask[i]: reasons[first+i] = 2
                    continue
                try:
                    if np.linalg.matrix_rank(design) < design.shape[1]:
                        if mask[i]: reasons[first+i] = 2
                        continue
                    fitted[i] = np.linalg.lstsq(design, local[positions], rcond=None)[0][0]
                except np.linalg.LinAlgError:
                    if mask[i]: reasons[first+i] = 3
        # 缺测位置仅供内部预测；生产质量审计只能计入原始观测槽位。
        clipped += int(np.sum(mask & np.isfinite(fitted) & ((fitted < low) | (fitted > high))))
        result[first:last] = np.clip(fitted, low, high)
    if not predict_missing:
        result[~observed] = np.nan
    failed = observed & ~np.isfinite(result)
    reasons[failed & (reasons == 0)] = 3
    return result, dict(n_observed=int(observed.sum()), n_failed=int(failed.sum()), n_clipped=clipped,
                        n_failed_short=int(np.sum(failed & (reasons==1))),
                        n_failed_rank=int(np.sum(failed & (reasons==2))),
                        n_failed_numerical=int(np.sum(failed & (reasons==3))))


def smooth_stack(stack, params, *, include_reasons=False):
    """单格点像元批次处理，失败像元年不混入原值。"""
    cfg = params["lai"]["denoise"]
    output = np.full(stack.shape, np.nan)
    failed, clipped = np.zeros(stack.shape[1], dtype=bool), np.zeros(stack.shape[1], dtype=int)
    details = [] if include_reasons else None
    for i in range(stack.shape[1]):
        values, audit = smooth_series(stack[:, i], cfg)
        failed[i] = audit["n_failed"] > 0
        clipped[i] = audit["n_clipped"]
        if include_reasons: details.append(audit)
        if not failed[i]:
            output[:, i] = values
    return (output, failed, clipped, details) if include_reasons else (output, failed, clipped)


def longest_gap(stack):
    """逐像元计算包括首尾的最长观测缺口。"""
    current = np.zeros(stack.shape[1], dtype=int)
    longest = current.copy()
    for values in stack:
        current = np.where(np.isfinite(values) & (values <= 100), 0, current+1)
        longest = np.maximum(longest, current)
    return longest
