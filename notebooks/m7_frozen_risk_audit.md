# 独立风险轨迹审计

`m7_frozen_risk_audit.py` 为非生产审计。从冻结M3的逐候SMP、M5事件和冻结随访长度独立构造风险行，与M7逐事件逐候对照；不调用生产风险构造器。运行 `python -m notebooks.m7_frozen_risk_audit --output metadata/local/<新目录>`。输出仅写新目录，原子发布CSV。该检查验证M3到M7风险派生，不独立验证M3从原始土壤水计算SMP的正确性。
