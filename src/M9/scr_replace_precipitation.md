# 固定事件的降水替换

登记输入为 precip_pentad_era5land__chirps20，使用主产品空间支撑和绝对候历，字段为 grid_version、grid_id、support_id、t_abs、year、pentad、p_mm。降水为候累计毫米。M9 在替代产品自身参考期内重算同期阈值，使用同一 M4 事件、同一 M5 深层结局及同一 M6 队列，仅替换降水暴露与前期降水协变量。空间或时间缺测保留未知。
