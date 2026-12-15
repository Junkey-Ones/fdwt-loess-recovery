# M3–M9 下游运行

[2026-12-15 推断修订](../docs/统计方法修订_20261215.md)　三源共同样本储量差单独启用逐簇删除推断。

M6根据已冻结的 `variant` 执行5/5主方案或4/5敏感性，暴露簇以 `LAI_window_eligible` 筛选，避免误用仅表示五年完整的 `LAI_full_window`。M7模型清单与恢复风险人候表记录对应暴露版本；风险集本身不因LAI可用年数改变。两方案不自动跨运行别名复用数据。

M3 已接入原生 MODIS 地类和物候前置：无已验收 `grid_support` 登记时，从 MCD12Q1/Q2 自动生成本次运行的格点支撑和审计，随 M3 一起冻结。来源文件逐一计入输入哈希；无需手动执行 `metadata/local/build_grid_support.py`，也不回写共享登记。已有合法标准表仍可复用；无原始文件则保留缺输入退出，部分缺档或来源改变会报错。详见 [M3原生支撑](../src/M3/scr_prepare_native_support.md)。

从仓库根目录通过统一入口运行，例如：

```powershell
.\.venv\Scripts\python.exe -m workflow.run_module route1 --run-alias 2026-11-10_主分析 --dry-run
.\.venv\Scripts\python.exe -m workflow.run_module M3 --run-alias 2026-11-10_主分析
```

正式执行需要同别名的 M0 冻结和通过验收的 M1/M2。模块目录与哈希回执写入 `data/frozen/downstream/{run_alias}/`，状态和日志写入同别名日志目录。任意已冻结的输入内容发生变化时使用新别名。M3 缺少支撑时，下游登记为条件性跳过。

M5 接续候活跃窗修订支持沿用已有别名。统一入口会核对原 M0 快照、M1–M4 回执及产物哈希、来源登记和下游输入引用，并复用通过的上游交接。M5 起的回执引用 `logs/{run_alias}/m5_code_revision.json`，其中保存修订代码、Schema 哈希和上游回执引用。该修订仅在既有上游冻结输入和代码符合兼容范围时启用。

M3 按完整格点时间序列逐批写气候态和候表。M4、M5 投影所需字段，并逐格点处理候序列。M5 汇总区域事件与湿过程后统一生成超级块。M6 逐批汇总日尺度背景气候，M6–M8 只为包含事件的格点加载候序列。

当前附加资料通过 `metadata/local/downstream_inputs.json` 登记。每个键对应一个标准交接数据集，其值包含 `status: accepted`、项目相对 `path`、`sha256` 和非空的 `sources` 列表。每个来源包含原始文件的项目相对路径和 SHA-256。标准表在 `data/interim`，原始文件在 `data/raw`。这份登记依赖资料已经过原生 QA 和覆盖验收。

- `grid_support` 为 JSON 数组，逐格点含 `grid_id`、`vegetation_area_frac`、`native_exclude_frac`、`valid_landcover_years`、`baseline_land_cover` 和 `phenology` 数组。逐年物候项含 `year`、`valid_pixel_area_frac`、`valid_native_pixels`、`segments`。窗段为 ISO 日期起止对。
- `grid_static_covariates` 和 `vegetation_grid_year` 为 Parquet，前者含格点、砂黏比例、高程和坡度，后者沿用 schema 登记。M6 按配置选择掩膜和 QC 版本，再按事件的物候方案连接符合时间及空间覆盖要求的年值。
- `event_master_{product_combo}` 为可选的同支撑替代产品事件表，用于格点匹配。

当前交付覆盖 ERA5-Land 及 CHIRPS、GLDAS 的原生验收与下游计算子集。新运行在 M2 生成已验收 GLDAS 交接时，M9 自动复算 GLDAS/GLDAS、GLDAS/CHIRPS 和原生 0.25° 的 M3–M5：主网格复用同一网格的物候地类支撑，原生网格从 MCD12Q1/Q2 重新构建支撑。原生网格结果另写 `q3_native_grid.csv`，主网格 GLDAS 结果记录涉及的原生格点数。替代产品缺失仍在回执列明，不得将部分结果解释为全部组合通过。完整推断模型和规范重跑仍有待完成项目；全域正式结果以新运行验收为准。最终数据表由研究者自行绘图。

2026-11-17：M7新增Q1删失/年度伴随/联合区间，Q2均值及Q3样本权重、随访、分块尺度、协变量敏感性，均按配置和规范矩阵调度。敏感性输出独立sensitivity_*表，不进入主Holm家族；model_diagnostics报告预设等价界及近似MDE。M7从冻结上下文取得边界并核对100km投影一致性。上游继承支持已继承来源链，只允许明确M7配置投影差异。仍按推进清单报告未验收和条件性未实现项，不自动升级模块总状态。

M7本轮新增PSM配对、平衡与条件差值表，审计进入模块details；RT中位数采用CDF反演并保留开放界。Schema及只读继承白名单同步更新。参见 [代码收尾状态](../docs/M7代码收尾说明_20261117.md)，尚未宣称最终正式验收。

2026-11-20：M7冻结前新增模型级正式推断发布检查，主表及敏感性表均按敏感性×模型键核对。未放行模型若仍带正式标准误、联合区间或检验值，入口拒绝冻结；点估计和分方法诊断表不受影响。检查结果记录为details.model_publication_check。

2026-11-28：新增研究区选择、LAI候选验证、共同样本对照、原生测量扰动及模拟校准流程。高原源数据来源和许可待核实，M0冻结门仍关闭；降噪及模拟参数默认关闭，正式结果、全域对照和覆盖率验收尚未完成。详细状态见[研究区与LAI降噪实施进度](../docs/研究区与LAI降噪实施进度_20261128.md)。
# 新研究区和降噪的外部交接身份

黄土高原研究区或非 `none` 降噪方法的已接受附加输入，登记中必须给出 `processing_identity_sha256`：调用 `workflow.run_downstream.supplement_processing_identity(params, study_area, variant, code_hash)`，以当前冻结配置对象、研究区标识、分析变体和 M0 的冻结代码哈希计算。该身份覆盖 LAI 方法与参数、QA、掩膜、物候、边界处理规则、其他配置和代码；黄土高原还须登记匹配的原始 `boundary_sha256`。

新路径中，`grid_support`、`vegetation_grid_year`、`grid_static_covariates` 和 `lai_native_stacks` 须登记 `grid_manifest_sha256`；`vegetation_grid_year` 和 `lai_native_stacks` 还须登记 `grid_mask_sha256` 及 `grid_active_pentad_sha256`。这些值分别为实际 M2／M3 输出文件的 SHA-256，运行到对应模块时与实际交接文件核对；仅有相同参数不代表相同的物候或格点支撑。外部表本身及原始来源文件的哈希仍须通过既有核验。历史矩形且无降噪的旧登记可缺少新字段；如主动提供处理身份，仍须匹配。

外部非 `none` LAI 年表必须同时登记 `lai_denoise_failure` 和 `lai_quality_audit`：前者包含与原生输出相同结构的逐像元失败记录（没有失败时也需空表），后者提供格点年的失败面积比例；两表均须绑定相同的配置身份及格点、掩膜、活跃候哈希。M6 逐批核验记录结构、方法身份和失败原因计数，使用临时磁盘索引检测重复像元主键，并按格点年核对失败面积与质量表闭合，将失败表纳入冻结回执；原生计算则直接分批生成该表。索引需额外临时磁盘空间，验证完成后清理。

M6回执的 `lai_quality_diagnostic_availability` 记录质量源表是否提供、行数、标准差分布及新增覆盖字段是否存在及非空行数。外部旧表缺少新诊断字段时，写出表保留空值并在回执明确列出缺项；不把空值解释为零或诊断通过。
# 降噪有效年方案放行

候选进入M7时，黄土高原5/5和4/5分别要求M6门表中与当前方案有效年数匹配的独立空间留出通过记录，不能借用另一方案的通过状态。矩形范围仅使用经M0、续跑和发布前复核的主评价方法锁，其本地验证只作敏感性诊断，不自行放行或重选参数；M2及以后仍从矩形自身上游重建。

## M9 跨产品候表读取

M9 按各自事件表的格点筛选候表，再逐产品排序。入选格点保留完整候序列，供参考期阈值和事件随访计算。一个产品读取完成后即释放其候表。

2026-12-07 SoilGrids 无交集修复：对仅发生该已固定代码修复、参数与来源未变的既有运行，可核验 M0–M5 冻结与回执后，从 M6 接续；运行记录追加 M6 代码修订引用。仅解决子集外格点报错，土壤输入仍需补齐才能获得完整覆盖。

五项补充分析经 M7–M9 发布，见[统计方法](../docs/统计方法修订_20261215.md)。
