# 审计证据合并

非生产脚本 `m7_frozen_consolidate.py` 读取已完成的独立审计目录，补核验冻结回执来源和Q1 Holm，再生成最终acceptance.csv、remaining.csv、summary.json。保留原始证据目录及早期未决记录，不回写它们；最终报告以合并结果为准。

本次复现命令：

```powershell
.\.venv\Scripts\python.exe -m notebooks.m7_frozen_consolidate --base metadata/local/m7_frozen_audit_20261120_v2 --output metadata/local/<新的合并目录>
```

其余补充目录名在脚本中固定为本次验收记录，仅供本次两方案使用。`--output`必须不存在。全部科学产物只读；模型成员逐键对照因原拟合清单未发布保留待完成。汇总条数为检查记录，不是独立科学假设数。
