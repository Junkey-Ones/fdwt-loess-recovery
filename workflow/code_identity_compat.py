"""代码身份升级的兼容规则，不改变既有冻结记录。"""

PRESENTATION_CODE = frozenset({"workflow/desktop_panel.py", "workflow/desktop_theme.py",
                               "workflow/terminal_panel.py"})
COMPAT_PATH = "workflow/code_identity_compat.py"
# 只接受本次身份核验修订前后的精确文件哈希；后续修改仍须重新冻结。
LEGACY_UPDATES = {
    "workflow/freeze_m0.py": ("89f400d8b1515c9e7b9ffeefa550a5e386693014a5788a1e19fc616edc114418", "eda14f7b6c1463bd3669ec9218e7218d7a9555c743fda1cf6e3cfcf56b460b1b"),
    "workflow/run_era5land.py": ("3824da928c3e7220631ef1decd50bb44eba1021b62283cd65285f166590cbe64", "3c91439ff625e0c84841e19c426125dc0c1d60dbce14ebcd8d0025d35422a263"),
    "workflow/inherit_upstream.py": ("51bbd56d22a8c639ef3a26d8b789ccc9baf9a30741b0f22179113a11faac1e79", "36e1353fa3012e2cbbe3a5efb8559e7d90b5c7669b36e09bc49e4bebc3962b4b"),
    "workflow/resume_m5.py": ("8d36620fcf24257895094328058cfda153cb5366c9403d4ecfb3907d9f89b25d", "26833e8c36715571b336f30871d6633c4a93557fbe2f3b8883735338566a5392"),
}


def significant_changes(old, current):
    """计算影响分析的变化，并识别本次核验规则自身的安全升级。"""
    changed = set()
    for path in old.keys() | current.keys():
        if path in PRESENTATION_CODE or old.get(path) == current.get(path):
            continue
        if path == COMPAT_PATH and path not in old:
            continue
        if (old.get(path), current.get(path)) == LEGACY_UPDATES.get(path, (None, None)):
            continue
        changed.add(path)
    return changed
