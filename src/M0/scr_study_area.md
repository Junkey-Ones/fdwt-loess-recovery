# 研究区边界技术审计

功能：读取登记的只读边界，核对SHA-256、坐标、几何和矩形交叠，留存修复、投影与面积审计。

输入：统一参数登记的原始RAR或用于测试的GeoJSON；矩形来自配置。输出：M0日志、本地审计JSON、GeoPackage和叠加图；正式冻结后另在 `data/frozen/study_area/{run_alias}/` 留存GeoPackage及运行身份。运行：`python -m workflow.run_module M0 --run-alias <新别名> --study-area loess_plateau`。

限制：本文件的PRJ和XML坐标冲突，当前按PRJ及近似基准转换；来源、许可和后验偏离均须正式登记后才可冻结。几何技术检查通过不等于来源或区域分析放行。原始RAR不改写。
