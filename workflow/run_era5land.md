# ERA5-Land M1／M2 编排

统一入口核验同一运行别名的 M0 回执、协议输入哈希、代码及 Git 身份。M1 从本地来源登记和原始文件生成审计报告。M2 使用 M1 回执及原始文件哈希，生成同别名的原生网格预处理表。结果分别位于运行的报告目录、日志目录和中间数据目录。

通过项目根目录的 `python -m workflow.run_module` 中文向导执行。主运行以 ERA5-Land 为基础；存在并验证通过 `metadata/local/chirps_sources.yaml` 和 `metadata/local/gldas_sources.yaml` 时，同一 M1 另验收 CHIRPS 和 GLDAS，M2 生成替代产品交接，并将源文件、登记与结果哈希纳入回执。登记缺失时保持条件跳过，不能视为跨产品复核已完成。GLDAS 检查逐文件时间与元数据，蒸散负值保留且计数；缺失 `time_bnds` 时仅在文件包含已核验的向后时段定义时继续并显式标记。

本机来源登记包含产品、路径、下载日期、来源、使用条件和 SHA-256；GLDAS 额外引用逐文件哈希清单。M2 输出 GLDAS 主网格、原生 0.25° 网格及两者交叠面积表；CHIRPS 可用于 ERA5-Land 或 GLDAS 的降水替换。新增链已通过合成测试和实文件抽查，完整实数据运行仍需按新运行回执验收。

CMFD v2 通过独立来源登记后在 M1 逐年验收，并在 M2 生成降水候表。登记须包含 inventory_sha256、time_assignment: decoded_calendar_day 和 time_assignment_evidence；来源登记状态非 verified 时条件跳过，日历日期归属可作为明确标注的探索性约定。

CMFD 按源文件解码日期归属为探索性处理约定；若来源尚未明确每日物理时段，M1 报告保留未核实标记，不将其写成官方时间定义。
