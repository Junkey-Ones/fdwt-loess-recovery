# M7 冻结运行只读审计（非生产）

`m7_frozen_audit.py` 审计两套已登记运行，不调用拟合器，不修改冻结表。

运行：`python -m notebooks.m7_frozen_audit --output metadata/local/<新的审计目录>`。
输出目录存在即拒绝；逐文件SHA-256按解析后的路径缓存，共享文件只读一次。
输出为哈希、身份、样本计数、重建成员签名、模型发布状态、检查和问题CSV及summary.json。

公开接口：`digest(path)`读取实际字节；`unique(rows,key)`核验唯一性；`publication(manifest,rows,threshold)`返回发布状态、自举分母是否闭合、是否残留未放行区间。`audit(destination)`运行固定双方案审计。

限制：最终模型原始成员清单未发布，重建签名不能证明与原拟合逐键完全相同；原生SMP删失复算、联合区间及边际预测逐值核对和Holm完整家族重算仍需进一步补齐。工具明确输出待完成，不将这些未覆盖项计作通过。

全量哈希可能长时间占用磁盘；异常退出的目录保留，不覆盖重跑，需使用新目录。审计失败不改写原始证据。
