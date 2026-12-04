"""两页桌面设置：读取登记、校验选项并构造统一运行入口参数。"""
import argparse
import csv
import json
from pathlib import Path

from .run_module import DEFAULT_CONFIG, ROOT, frozen_lai_selection, load_config, plan_modules, run_module, validate_alias
from .runtime import resolve_runtime, runtime_lines
from .panel_steps import lai_selection


def available_runs(root, params):
    """读取已登记别名及其连续通过的上游回执，不读取大型产物。"""
    index = root / "metadata/run_index.csv"
    if not index.is_file():
        return {}
    with index.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    result = {}
    for row in rows:
        alias = row.get("run_alias", "")
        try:
            validate_alias(alias)
        except ValueError:
            continue
        logs = root / params["output"]["logs"] / alias
        available = []
        for number in range(1, 7):
            try:
                receipt = json.loads((logs / f"module_io_M{number}.json").read_bytes())
            except (OSError, ValueError):
                break
            if receipt.get("status") not in ({"passed", "descriptive_only"} if number == 6 else {"passed"}):
                break
            available.append(f"M{number}")
        result[alias] = available
    return dict(sorted(result.items(), reverse=True))


def frozen_record(root, params, alias):
    """读取已冻结的方案信息；未冻结时返回空映射。"""
    if not alias:
        return {}
    validate_alias(alias)
    path = root / params["output"]["outputs"] / alias / "protocol_freeze.json"
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise ValueError(f"运行 {alias} 的冻结记录无法读取。") from error
    if not isinstance(value, dict):
        raise ValueError(f"运行 {alias} 的冻结记录无效。")
    return value


def build_request(values, *, root=ROOT, config_path=DEFAULT_CONFIG, params=None, dag=None, matrix=None):
    """校验表单并调用统一入口做只读预检。"""
    params = params or load_config(config_path)
    dag = dag or load_config(root / "workflow/dag.yaml")
    matrix = matrix or load_config(root / "config/specification_matrix.yaml")
    alias = validate_alias(values["alias"].strip())
    scope = values["scope"]
    if scope == "custom":
        targets = [key for key in dag["modules"] if key in values.get("modules", ())]
        if not targets:
            raise ValueError("请至少选择一个目标模块。")
    elif scope in dag["targets"]:
        targets = list(dag["targets"][scope])
    else:
        raise ValueError("请选择有效运行范围。")
    ordered = plan_modules(dag, targets)
    source = values.get("source") or None
    through = values.get("through") or "M6"
    existing = frozen_record(root, params, alias)
    status = root / params["output"]["logs"] / alias / "module_status.csv"
    new = not status.is_file()
    if source:
        validate_alias(source)
        if source == alias or not new or existing:
            raise ValueError("只读继承需要不同于来源的全新别名。")
        available = available_runs(root, params).get(source, [])
        if through not in available or through == "M1" or through not in {"M2", "M3", "M4", "M5", "M6"}:
            raise ValueError("来源没有通过所选继承终点；请选择可用的连续上游。")
        if len(ordered) < 4 or int(ordered[-1][1:]) <= int(through[1:]):
            raise ValueError("运行目标须位于继承终点之后。")
    record = existing or (frozen_record(root, params, source) if source else {})
    product, variant, area = values["product"], values["variant"], values["area"]
    if record:
        for key, chosen, label in (("product_combo", product, "产品组合"), ("variant", variant, "分析方案"),
                                   ("study_area", area, "研究区")):
            expected = record.get(key, "rectangle" if key == "study_area" else None)
            if expected is not None and chosen != expected:
                raise ValueError(f"{label}与{'来源' if source else '当前别名'}冻结记录不同，请修改选择。")
    selected = frozen_lai_selection(record, config_path, params) if record else lai_selection(params)
    if params.get("q3_vertical") and (selected["candidate"] != "none" or selected["validation"]):
        raise ValueError("该运行冻结的是旧 LAI 方案，不能作为当前深层水方案继续使用。")
    runtime = {"profile": values["profile"]}
    if values["profile"] == "custom":
        try:
            runtime.update({key: int(values[key]) for key in ("workers", "memory_gib", "io_workers")})
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("自定义进程数、内存和读盘并发须为正整数。") from error
    resources = resolve_runtime(runtime)
    args = argparse.Namespace(modules=[scope] if scope != "custom" else targets, config_path=config_path,
        run_id=None, run_alias=alias, new=new, product_combo=product, variant=variant,
        study_area=area, lai_candidate=selected["candidate"], lai_validation=selected["validation"],
        runtime=runtime, inherit_from=source, inherit_through=through, dry_run=False, freeze=False)
    target = args.modules[0] if len(args.modules) == 1 else args.modules
    plan = run_module(target, config_path=config_path, run_alias=alias, product_combo=product,
                      variant=variant, study_area=area, lai_candidate=args.lai_candidate,
                      lai_validation=args.lai_validation, runtime=runtime, dry_run=True)
    return args, plan, resources, bool(existing), tuple(runtime_lines(resources))
