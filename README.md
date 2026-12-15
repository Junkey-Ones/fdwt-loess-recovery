# 黄土高原骤旱恢复与极端降水接续（FD-WT）

研究 2003–2023 年黄土高原根区骤旱恢复、终止前后极端降水接续，以及根区恢复后深层土壤水是否仍偏干。主产品为 ERA5-Land，跨产品分析用 GLDAS 对照土壤水，用 CHIRPS 和 CMFD 对照降水。

## 从研究问题进入

- 查已有结论和适用范围，读 [研究进展](docs/最新研究进展.md)。核对具体数字时按 [运行登记](metadata/run_index.csv) 找到目标运行和对应结果表。
- 查数据位置、覆盖和变量，读 [原始数据说明](data/raw/README.md)。主数据目录为 `data/raw/ERA5-land-huangtu/`，地表与地下径流都在累计场内。
- 查科学口径，先看 [预注册](docs/论文方向与构想/黄土高原FD-WT_v1.3.1_预注册文档.md)、[Q3 深层水修订](docs/论文方向与构想/Q3转向实施计划_深层土壤水响应.md) 和 [偏离台账](config/deviation_log.csv)。解释历史结果时使用当次冻结版本。

## 启动工作流

在已配置项目环境的 Windows 仓库根目录运行。无参数打开 [桌面向导](workflow/desktop_panel.md)，`--terminal` 打开终端向导。

```powershell
.\.venv\Scripts\python.exe -B -m workflow.run_module
```

只核对依赖和计划时，可使用下面的示例。`route1` 的目标是 M9，`full` 同时包含 M8 和 M9。只需要路线一统计时选 M7。

```powershell
.\.venv\Scripts\python.exe -B -m workflow.run_module full --run-alias 2026-12-14_计划核对 --dry-run --progress plain
```

预检不会替代原始数据审计或科学验收。新计算使用新别名，续跑先核实冻结身份和上游交接。仅查阅已有结果无需启动工作流。

## 开发与维护

[接手规则](AGENTS.md) · [模块依赖与文件归属](docs/项目系统架构.md) · [开发与验证](docs/脚本书写规范.md) · [环境定义](environment.yml)

原始数据、机器本地来源登记和运行产物独立保管。克隆代码后需另行准备这些输入。
