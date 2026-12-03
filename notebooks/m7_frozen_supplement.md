# 补充只读发布审计

`m7_frozen_supplement.py` 为非生产审计。输入来自两方案M7冻结回执、冻结参数及模型表；输出独立CSV，不改变任何冻结结果。核对索引、同路径哈希声明、模型关联、可用联合区间包络、Holm及边际区间发布。运行 `python -m notebooks.m7_frozen_supplement --output metadata/local/<新目录>`。不独立重拟合协方差或边际预测；缺少组成区间时不冒充包络通过。
