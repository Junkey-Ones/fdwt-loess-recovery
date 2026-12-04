# 图 1 真实数据核对版

基于 `2026-12-03_深层水主分析`，run_id `v1.3.1__877cc24208c8__67eb7400bbdd__seed_m0_v1`。M0–M6 passed，M7 descriptive_only，M9 未运行。此图用于本地核对，不代表 M10 独立复核完成。

- A：`data/frozen/study_area/2026-12-03_深层水主分析/study_area.gpkg` 冻结研究区和 `outputs/2026-12-03_深层水主分析/figure_01/figure_01a_source.csv` 格点累计事件数。边界为 RESDC 黄土高原范围与 102–115°E、34–41°N 矩形交集，采用近似基准转换，边缘格点中心可位于边界外。颜色在 20 截断；不表示深层水亏缺。边界数据来源及许可见 `metadata/study_area_manifest.csv`，本地许可约定科研教学、标注来源、不再分发或商业使用。
- B：`tables/q3_vertical_sample_flow.csv` 的独立分析队列与分支，箭头宽度无数量含义；条件 A 和风险队列不能视为严格的依次分流。
- C：`tables/q3_vertical_estimates.csv`，深层亏缺解除从根区最低候起算；阴影为逐候 95% 空间块自举区间；早期降水与储量差是调整后条件关联，区间为空间自举与双向聚类区间包络。
- D：`tables/q1_recovery_risk.csv` 逐候恢复概率以及 `figure_02/figure_02a_source.csv` 的降水时序频数，后者使用 15,842 个条件 A 阳性事件；8 候以上合并。
- E：与 C 同一降水关联结果的展开展示，并非独立估计。

原图中历史矩形研究区数据、手绘曲线和不能验证的河流、入渗箭头均未沿用。图 A 含冻结研究区平面图、DataV 中国定位图和 NASADEM 36.5°N 示例地表高程剖面；示例线不是区域平均，也不反映地下分层。中国定位图南海未全显，坐标、使用许可及审图状态仍待核，不作为正式发表地图。详见《地理素材说明》。项目研究区的限制性许可也适用于包含该几何的导出文件。

在项目根目录运行 `.\.venv\Scripts\python.exe figure_real_data/plot_figure_real_data.py` 可重生成 SVG、PNG、PDF；HTML 采用生成的 SVG 快照；重新绘图后需同步替换 HTML 中的 SVG。原冻结目录和用户原始 HTML 未修改。
