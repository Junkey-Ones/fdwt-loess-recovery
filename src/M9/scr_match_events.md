# scr_match_events

匹配不同产品格点事件。输入同支撑事件表，输出最优一对一匹配。
作者：Codex。版本：v0.1.0。运行：python -m workflow.run_module M9。
日志、路径和退出码由统一入口管理。

模块由统一入口调度，读取同别名的已验证交接。详见下游编排说明。

主匹配使用 `robustness.match_tolerance`。已见结果后新增的匹配容差敏感性使用 `robustness.match_tolerance_sensitivity`，分别重新执行一对一匹配。`cross_product_match_sensitivity` 记录相对主匹配保留、新增及移除的配对；对应共同样本估计在 `q3_product_pairs` 中以 `matched_events_tolerance_<候数>` 标记。该比较是探索性分析，不能替代主匹配或推断配对差异的显著性。
