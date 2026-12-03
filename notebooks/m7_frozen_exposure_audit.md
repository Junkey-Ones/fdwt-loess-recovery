# 候选与暴露独立审计

非生产脚本 `m7_frozen_exposure_audit.py` 从M4候选与事件表、M6年度植被和暴露表以及M0内嵌参数核验候选逐键对应、排除原因、有效年份和L/D/I完整性。两方案共6个汇总验收项。运行 `python -m notebooks.m7_frozen_exposure_audit --output metadata/local/<新目录>`，只读输入且拒绝覆盖目录。当前年度表为单LAI产品单物候模式；该脚本不作为多产品混合表的通用验收器，也不复算原生像元QA。
