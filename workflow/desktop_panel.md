# 桌面运行窗口

## Windows 环境

桌面面板使用 PyWebView 6.2.1，通过 Windows 的 Edge WebView2 渲染。项目的 `environment.yml` 会安装 Python 包。若使用已有的项目 `.venv`，从仓库根目录执行 `.\.venv\Scripts\python.exe -m pip install "pywebview==6.2.1"`。若 Windows 缺少运行时，从 [Microsoft WebView2 下载页](https://developer.microsoft.com/microsoft-edge/webview2/) 安装 Evergreen Runtime。系统运行时与 Python 包分别安装。见 [PyWebView 安装指南](https://pywebview.flowrl.com/guide/installation)。

可运行 `.\.venv\Scripts\python.exe -m pip show pywebview` 核对依赖是否装到了启动面板的解释器中。使用 Conda 时，在激活项目环境后运行 `python -m pip show pywebview`。若窗口启动失败，可先从 PowerShell 启动以查看错误，或用 `python -m workflow.run_module --terminal` 继续操作。

## 运行设置与状态

从项目根目录运行 `.\.venv\Scripts\python.exe -m workflow.run_module` 打开桌面窗口。第一页集中选择路线一、完整工作流或指定模块，输入或选择运行别名，设置前置数据来源、继承终点、数据与方案和资源。选择「指定模块」后可直接勾选多个目标，统一入口自动补齐依赖。第二页汇总依赖顺序、运行身份和输出路径，可返回修改或选择预检、M0 审计、正式冻结或执行。MX 清理从第一页右上角打开。

点击运行别名输入框右侧的下拉箭头，可从运行索引选择已有别名，并载入其冻结的方案、研究区和产品组合。输入框仍可手动填写新别名，日历按钮可重置日期前缀。「前置数据来源」用于新别名复用其他运行的上游交接。

运行页显示当前事件、模块状态、步骤、处理数量和可计算的估时。请求停止只在后续进度事件检查点生效，耗时计算及其子进程可能需要等待；窗口不会强制终止进程。运行结束显示状态、审计和路径，并保留完整运行计划；可以返回向导或关闭窗口。MX 使用原有独立清理窗口。旧别名仍须满足协议、代码及继承兼容性检查，界面迁移不放宽科学冻结要求。

设置页的「运行结束后 3 分钟关机」默认不勾选。勾选后，Windows 在正式任务结束时安排 180 秒后的系统关机，执行失败也会安排；只读预览和手动停止不会触发。倒计时期间可在运行页点击「取消关机」，也可在命令行执行 `shutdown /a`。Windows 的定时关机可能强制关闭未保存的程序，请先保存工作。

原终端向导通过 `python -m workflow.run_module --terminal` 启动；带模块参数的命令行入口和 stdout JSON 保持可用。单元测试使用隔离调度替身，不代表真实数据或图形交互的完整验收。
