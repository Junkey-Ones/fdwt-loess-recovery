"""运行面板的步骤清单及 LAI 方案登记。"""


def lai_choices(params):
    """按配置列出可选方法及其冻结参数。"""
    cfg = params["lai"].get("denoise", {})
    return {"none": {"method": "none"},
            **{f"whittaker_{v}": {"method": "whittaker", "whittaker_lambda": v}
               for v in cfg.get("whittaker_candidates", [])},
            **{f"local_sg_{v}": {"method": "local_sg", "sg_window": v}
               for v in cfg.get("sg_candidates", [])}}


def lai_selection(params):
    cfg = params["lai"].get("denoise", {})
    method = cfg.get("method", "none")
    if method == "whittaker":
        method += f"_{cfg['whittaker_lambda']}"
    elif method == "local_sg":
        method += f"_{cfg['sg_window']}"
    return dict(candidate=method, validation=params["lai"].get("denoise_validation", {}).get("enabled", False))


def apply_lai_selection(params, selection):
    choices = lai_choices(params)
    candidate = selection["candidate"]
    if candidate not in choices or not isinstance(selection["validation"], bool):
        raise ValueError("LAI 降噪方案未登记。")
    if candidate != "none" and not selection["validation"]:
        raise ValueError("候选方法需要开启验证。")
    params["lai"].setdefault("denoise", {}).update(choices[candidate])
    params["lai"].setdefault("denoise_validation", {})["enabled"] = selection["validation"]


STEPS = {
    "M0": ("读取协议与登记", "审计配置与研究区", "写入审计日志", "正式冻结协议"),
    "M1": ("核对验收回执", "原始数据验收", "验收 CHIRPS 原生数据", "验收 CMFD 原生数据", "验收 GLDAS 原生数据", "写入验收报告", "发布验收回执"),
    "M2": ("核验原始输入", "核对预处理回执", "日候归并", "处理 CHIRPS 日候降水", "处理 CMFD 日候降水", "处理 GLDAS 日候水量", "组合 GLDAS 与 CHIRPS", "复核原始输入", "写入预处理清单", "校验预处理交接", "发布预处理回执"),
    "M3": ("盘点原生输入", "核验前置原始数据", "聚合原生地类", "聚合原生物候", "核验原生面积", "格点支撑与物候", "构建气候态与活跃候"),
    "M4": ("识别闪旱与审计候选", "连接区域事件"),
    "M5": ("派生格点结局", "建立空间超块"),
    "M6": ("盘点原生输入", "核验前置原始数据", "准备原生输入", "读取 SoilGrids", "汇总 SoilGrids",
           "汇总 NASADEM", "读取 LAI 活跃候", "登记 LAI 文件", "建立 LAI 格点映射", "合成 LAI 年值", "汇总背景气候", "连接事件前暴露", "审计暴露簇", "验证降噪候选"),
    "M7": ("构建模型风险集", "降噪共同样本对照", "拟合主模型与空间自举", "模拟校准",
           "模型诊断与匹配", "敏感性与分支补充", "恢复风险及随访窗", "年度汇总与趋势"),
    "M8": ("计算双起点随访、降水水量与分层结果",),
    "M9": ("准备 GLDAS 原生空间支撑", "复算 GLDAS 事件与结局", "登记待评估规格", "跨产品事件匹配"),
}


def module_steps(modules, params, freeze=False):
    """列出当前范围的可见步骤，保留可选分支的关闭状态。"""
    selection = lai_selection(params)
    disabled = set()
    if params.get("q3_vertical"):
        disabled.update(("读取 LAI 活跃候", "登记 LAI 文件", "建立 LAI 格点映射", "合成 LAI 年值",
                         "审计暴露簇", "验证降噪候选", "降噪共同样本对照", "模拟校准"))
    if not selection["validation"]:
        disabled.add("验证降噪候选")
    if selection["candidate"] == "none":
        disabled.add("降噪共同样本对照")
    if params["lai"].get("denoise_evaluation", {}).get("calibration", "disabled") == "disabled":
        disabled.add("模拟校准")
    if not freeze:
        disabled.add("正式冻结协议")
    plan = {}
    for module in modules:
        steps = STEPS[module]
        if module == "M0" and len(modules) > 1:
            steps = ("核验冻结身份",)
        if int(module[1:]) >= 3:
            steps = ("核对交接", *steps, "写入产物", "核验输入输出哈希", "发布交接与报告")
        plan[module] = {s: "disabled" if s in disabled else "waiting" for s in steps}
    return plan
