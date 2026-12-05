"""验证界面更新不会改变分析身份，分析代码仍受冻结保护。"""
import hashlib
import subprocess
from pathlib import Path

from workflow.code_identity_compat import LEGACY_UPDATES, significant_changes
from workflow.freeze_m0 import code_identity


def test_identity_ignores_presentation_and_commit(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "workflow").mkdir()
    science = tmp_path / "src" / "analysis.py"
    ui = tmp_path / "workflow" / "desktop_panel.py"
    science.write_text("value = 1\n", encoding="utf-8")
    ui.write_text("title = 'old'\n", encoding="utf-8")
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: "commit-a\n")
    first = code_identity(tmp_path)
    ui.write_text("title = 'new'\n", encoding="utf-8")
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: "commit-b\n")
    second = code_identity(tmp_path)
    assert first[3] == second[3]
    assert first[2] != second[2]
    science.write_text("value = 2\n", encoding="utf-8")
    assert code_identity(tmp_path)[3] != first[3]


def test_legacy_comparison_ignores_only_explicit_ui_and_exact_migration():
    path = "workflow/freeze_m0.py"
    before, after = LEGACY_UPDATES[path]
    old = {path: before, "workflow/desktop_panel.py": "old", "src/M1/a.py": "a"}
    current = {path: after, "workflow/desktop_panel.py": "new", "src/M1/a.py": "a",
               "workflow/code_identity_compat.py": "new"}
    assert significant_changes(old, current) == set()
    current["src/M1/a.py"] = hashlib.sha256(b"changed").hexdigest()
    current[path] = hashlib.sha256(b"unrelated change").hexdigest()
    assert significant_changes(old, current) == {path, "src/M1/a.py"}


def test_compatibility_file_is_frozen_for_new_runs():
    path = "workflow/code_identity_compat.py"
    assert significant_changes({path: "old"}, {path: "new"}) == {path}


def test_legacy_migration_hashes_match_current_files():
    root = Path(__file__).resolve().parents[1]
    for path, (_, expected) in LEGACY_UPDATES.items():
        assert hashlib.sha256((root / path).read_bytes()).hexdigest() == expected
