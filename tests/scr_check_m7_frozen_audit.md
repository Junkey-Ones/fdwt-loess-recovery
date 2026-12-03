# 冻结验收反例测试

验证真实文件哈希变化、重复键、未知误作阴性、自举分母不守恒、未放行区间被发布及正常路径。运行 `python -m pytest -q tests/scr_check_m7_frozen_audit.py`。不拟合真实模型、不修改冻结文件。
