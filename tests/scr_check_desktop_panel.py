"""桌面入口及后台调度的隔离验证，不启动正式科学计算。"""
import argparse
import queue
import threading

from workflow.desktop_panel import WebDesktopBridge
from workflow.progress import RunProgress, ProgressEvent
from workflow import run_module as runner


def arguments(**changes):
    values = dict(modules=["M7"], config_path=runner.DEFAULT_CONFIG, run_id=None,
                  run_alias="2026-12-04_桌面测试", new=False, product_combo="era5land__era5land",
                  variant="main", dry_run=False, freeze=False, runtime={"profile": "low"},
                  study_area="rectangle", lai_candidate="none", lai_validation=False,
                  inherit_from=None, inherit_through="M6")
    values.update(changes)
    return argparse.Namespace(**values)


def app_without_window():
    app = WebDesktopBridge()
    app.meter = RunProgress()
    app.cancel = threading.Event()
    app.messages = queue.Queue()
    app.log_events = queue.SimpleQueue()
    return app


def test_desktop_entry_routes_without_command_arguments(monkeypatch):
    from workflow import desktop_panel
    monkeypatch.setattr(desktop_panel, "main", lambda: 17)
    assert runner.main([]) == 17


def test_select_modules_preserves_workflow_order():
    from workflow.desktop_panel import DesktopWizard
    panel = DesktopWizard(None, None)
    panel.question = lambda *args, **kwargs: ["M7", "M3"]
    modules = {"M3": {"name": "气候态"}, "M7": {"name": "主分析"}}
    assert panel.select_modules(modules) == ["M3", "M7"]


def test_worker_calls_unified_entry_and_reports_result(monkeypatch):
    app = app_without_window()
    captured = []
    def run(*args, **kwargs):
        captured.append((args, kwargs))
        kwargs["progress"].event(ProgressEvent("M7", "测试阶段"))
        return {"run_id": "fixture", "module_status": {"M7": "descriptive_only"}}
    monkeypatch.setattr(runner, "run_module", run)
    app.execute(arguments())
    assert captured[0][0][0] == "M7"
    assert captured[0][1]["study_area"] == "rectangle"
    assert app.meter.snapshot()["terminal"] == "passed"
    assert "运行编号：fixture" in app.messages.get_nowait()[1]


def test_worker_cancels_at_progress_checkpoint(monkeypatch):
    app = app_without_window()
    app.cancel.set()
    def run(*args, **kwargs):
        kwargs["progress"].event(ProgressEvent("M7", "测试阶段"))
        raise AssertionError("停止后不应继续")
    monkeypatch.setattr(runner, "run_module", run)
    app.execute(arguments())
    assert app.meter.snapshot()["terminal"] == "interrupted"
    assert "中断" in app.messages.get_nowait()[1]


def test_dry_run_populates_planned_modules(monkeypatch):
    app = app_without_window()
    monkeypatch.setattr(runner, "run_module", lambda *args, **kwargs: {
        "modules": ["M0", "M1"], "steps": {"M1": {"核对验收回执": "waiting"}}})
    app.execute(arguments(dry_run=True))
    assert set(app.meter.snapshot()["modules"]) == {"M0", "M1"}
    assert "预检完成" in app.messages.get_nowait()[1]


def test_worker_error_is_reported(monkeypatch):
    app = app_without_window()
    def fail(*args, **kwargs):
        raise ValueError("冻结身份不匹配")
    monkeypatch.setattr(runner, "run_module", fail)
    app.execute(arguments())
    assert app.meter.snapshot()["terminal"] == "failed"
    assert "冻结身份不匹配" in app.messages.get_nowait()[1]


def test_worker_inheritance_freezes_then_runs(monkeypatch):
    app = app_without_window()
    calls = []
    def run(*args, **kwargs):
        calls.append((args, kwargs))
        if args[0] == "M0":
            return {"m0_audit": {"formal_freeze_written": True}}
        return {"module_status": {"M7": "passed"}}
    monkeypatch.setattr(runner, "run_module", run)
    app.execute(arguments(inherit_from="2026-12-03_来源", inherit_through="M6", new=True))
    assert [call[0][0] for call in calls] == ["M0", "M7"]
    assert calls[0][1]["inherit_from"] == "2026-12-03_来源"
    assert calls[1][0][4] is True
    assert app.meter.snapshot()["terminal"] == "passed"


def test_desktop_wizard_plan_with_current_deep_water_config():
    """以当前配置完成窗口向导问答并生成只读预检计划。"""
    from workflow.run_module import wizard, run_module
    class Panel:
        navigation = False
        def menu(self, prompt, options, default=None, **kwargs):
            answers = {"选择运行范围": "route1", "选择上游数据": "new",
                       "选择本机运行档位": "low", "核对设置并确认": "start"}
            choice = answers.get(prompt, default if default is not None else options[0][0])
            check = kwargs.get("check")
            return check(choice) if check else choice
        def ask(self, prompt, check, *args, **kwargs):
            return check("2026-12-04_桌面预检")
        def rewind(self):
            pass
    args = wizard(argparse.Namespace(config_path=runner.DEFAULT_CONFIG, run_id=None, variant="main"), Panel())
    assert args.dry_run and args.modules == ["route1"]
    result = run_module("route1", config_path=args.config_path, run_alias=args.run_alias,
                        product_combo=args.product_combo, variant=args.variant, dry_run=True,
                        runtime=args.runtime, study_area=args.study_area,
                        lai_candidate=args.lai_candidate, lai_validation=args.lai_validation)
    assert result["modules"][-1] == "M9"
    assert result["lai_selection"] == {"candidate": "none", "validation": False}


def test_two_page_request_custom_modules_and_resource_validation():
    import pytest
    from workflow.desktop_setup import build_request
    values = dict(scope="custom", modules=["M3", "M7"], alias="2026-12-04_两页预检", source="",
                  through="M6", product="era5land__era5land", variant="main", area="rectangle",
                  profile="low")
    args, plan, _, frozen, _ = build_request(values)
    assert args.modules == ["M3", "M7"]
    assert plan["modules"][-1] == "M7" and not frozen
    with pytest.raises(ValueError, match="至少选择"):
        build_request({**values, "modules": []})
    with pytest.raises(ValueError, match="正整数"):
        build_request({**values, "profile": "custom", "workers": "no", "memory_gib": "6", "io_workers": "2"})


def test_two_page_inheritance_checks_endpoints_and_frozen_choice(monkeypatch, tmp_path):
    import csv
    import json
    import pytest
    from workflow import desktop_setup as setup
    params = runner.load_config(runner.DEFAULT_CONFIG)
    dag = runner.load_config(runner.ROOT / "workflow/dag.yaml")
    matrix = runner.load_config(runner.ROOT / "config/specification_matrix.yaml")
    source = "2026-12-03_来源"
    (tmp_path / "metadata").mkdir()
    with (tmp_path / "metadata/run_index.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["run_alias"])
        writer.writeheader()
        writer.writerow({"run_alias": source})
    logs = tmp_path / params["output"]["logs"] / source
    logs.mkdir(parents=True)
    for number in range(1, 4):
        (logs / f"module_io_M{number}.json").write_text('{"status":"passed"}', encoding="utf-8")
    output = tmp_path / params["output"]["outputs"] / source
    output.mkdir(parents=True)
    (output / "protocol_freeze.json").write_text(json.dumps(dict(product_combo="era5land__era5land",
        variant="main", study_area="rectangle", lai_selection=dict(candidate="none", validation=False))), encoding="utf-8")
    monkeypatch.setattr(setup, "run_module", lambda target, **kwargs: {"modules": ["M0", "M1", "M2", "M3", "M4", "M5", "M6", "M7"]})
    values = dict(scope="custom", modules=["M7"], alias="2026-12-04_新分支", source=source,
                  through="M3", product="era5land__era5land", variant="main", area="rectangle", profile="low")
    args, _, _, frozen, _ = setup.build_request(values, root=tmp_path, params=params, dag=dag, matrix=matrix)
    assert args.inherit_from == source and args.inherit_through == "M3" and not frozen
    with pytest.raises(ValueError, match="继承终点"):
        setup.build_request({**values, "through": "M4"}, root=tmp_path, params=params, dag=dag, matrix=matrix)
    with pytest.raises(ValueError, match="研究区"):
        setup.build_request({**values, "area": "loess_plateau"}, root=tmp_path, params=params, dag=dag, matrix=matrix)
    with pytest.raises(ValueError, match="运行目标"):
        setup.build_request({**values, "modules": ["M3"]}, root=tmp_path, params=params, dag=dag, matrix=matrix)
