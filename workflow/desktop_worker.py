"""由不同运行界面共用的后台调度及结果摘要。"""
import traceback

from .progress import LABELS


def describe_result(plan, *, dry_run=False):
    """生成供运行卡片逐行显示的中文摘要。"""
    lines = [f"运行别名：{plan.get('run_alias', '')}"]
    if dry_run:
        lines.append("只读预检完成")
        lines.append("模块计划  " + " → ".join(plan.get("modules", ())))
    if plan.get("run_id"):
        lines.append(f"运行编号：{plan['run_id']}")
    report = plan.get("m0_audit")
    if report:
        lines.append(f"M0 审计：{LABELS.get(report.get('status'), report.get('status'))}")
        lines.append("正式冻结：" + ("已完成" if report.get("formal_freeze_written") else "未完成"))
        lines.extend(f"  [{row['status']}] {row['detail']}" for row in report.get("checks", []) if row.get("status") != "passed")
    for module, state in plan.get("module_status", {}).items():
        lines.append(f"{module}：{LABELS.get(state, state)}")
    for key, label in (("m1_reports", "审计报告"), ("downstream", "冻结交接"), ("audit_log", "审计日志")):
        if plan.get(key):
            lines.append(f"{label}：{plan[key]}")
    return "\n".join(lines)


def execute(self, args):
    from .run_module import run_module, load_config, plan_modules, ROOT
    meter = self.meter
    previous_entry = None
    class Progress:
        def configure_run(inner, *values):
            meter.configure_run(*values)
        def event(inner, event):
            nonlocal previous_entry
            if self.cancel.is_set():
                raise KeyboardInterrupt
            meter.event(event)
            entry = (event.module, event.stage, event.state, event.operation, event.path)
            if event.module and entry != previous_entry:
                previous_entry = entry
                self.log_events.put(event)
    try:
        targets = args.modules[0] if len(args.modules) == 1 else args.modules
        if args.inherit_from and not args.dry_run:
            dag = load_config(ROOT / "workflow/dag.yaml")
            selected = plan_modules(dag, dag["targets"].get(targets, [targets]) if isinstance(targets, str) else targets)
            if len(selected) < 4 or int(selected[-1][1:]) <= int(args.inherit_through[1:]):
                raise ValueError("接力执行目标须为继承终点之后的模块。")
            prepared = run_module("M0", args.config_path, args.run_id, args.run_alias, True,
                product_combo=args.product_combo, variant=args.variant, freeze=True, progress=Progress(),
                runtime=args.runtime, inherit_from=args.inherit_from, inherit_through=args.inherit_through,
                study_area=args.study_area, lai_candidate=args.lai_candidate, lai_validation=args.lai_validation)
            if not prepared.get("m0_audit", {}).get("formal_freeze_written"):
                raise ValueError("M0 冻结未放行，未执行接力。")
            args.new = False
        plan = run_module(targets, args.config_path, args.run_id, args.run_alias, not args.new,
            product_combo=args.product_combo, variant=args.variant, dry_run=args.dry_run, freeze=args.freeze,
            progress=Progress(), runtime=args.runtime, study_area=args.study_area,
            lai_candidate=args.lai_candidate, lai_validation=args.lai_validation)
        if args.dry_run:
            meter.configure(plan["modules"], {})
            meter.steps = {module: dict(steps) for module, steps in plan.get("steps", {}).items()}
        outcomes = plan.get("module_status", {})
        report = plan.get("m0_audit", {})
        failed = report.get("status") == "failed" or any(value == "failed" or (value == "exited" and module != "M8") for module, value in outcomes.items())
        meter.finish("failed" if failed else "passed")
        try:
            meter.save_history()
        except OSError:
            pass
        self.messages.put(("result", describe_result(plan, dry_run=args.dry_run)))
    except KeyboardInterrupt:
        meter.finish("interrupted")
        self.messages.put(("result", "运行已中断；已冻结的产物保持不变，可检查日志后续跑。"))
    except Exception as error:
        meter.finish("failed")
        traceback.print_exc()
        self.messages.put(("result", f"运行失败：{error}"))
