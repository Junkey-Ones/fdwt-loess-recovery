# 黄土高原骤旱恢复与极端降水接续（FD-WT）

本项目研究 2003–2023 年黄土高原根区骤旱的恢复时间、极端降水接续及深层土壤水响应。Q3 研究根区首次恢复时 100–289 cm 土层仍干的比例、深层亏缺解除时间及早期极端降水与后续储量变化的关联。新运行冻结 v1.3.1 基础协议及[深层水转向修订](docs/论文方向与构想/Q3转向实施计划_深层土壤水响应.md)。

当前研究区采用黄土高原矢量与原矩形范围的交集，本次边界已通过 M0 审计。2026-12-05 的跨产品运行已完成至 M9；后续复核发现旧 Q3 储量差双向聚类协方差非正半定，旧联合区间不再视为已放行，路线一其他模型须重跑逐项核验。历史结果见[最新研究进展](docs/最新研究进展.md)。

**当前支持架构预检、[M0 冻结前审计](src/M0/scr_audit_protocol.md)和 [M0 正式冻结](workflow/freeze_m0.md)。** 中文向导可核对模块依赖、运行别名、数据组合和输出路径。单独选择 M0 可审计或冻结。ERA5-Land 主产品的 [M1 验收](src/M1/scr_audit_era5land.md) 和 [M2 日／候预处理](src/M2/scr_prepare_era5land.md) 可用同一 M0 正式冻结别名续接。[M3–M9 下游计算子集](workflow/run_downstream.md)已接入统一入口；CHIRPS 和 GLDAS 来源登记齐全并通过 M1 后会进入替代产品交接。新增链的全域正式运行仍以新运行验收为准。Snakemake 已安装，DAG 试运行尚未验收。

## 启动与验证

各模块以冻结交接、逐项状态和验收结果为准。

在已配置项目环境的 Windows 机器上，从仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe -m workflow.run_module
```

该命令打开中文桌面窗口。第一页集中选择路线一、完整工作流或指定模块，输入 `YYYY-MM-DD_短描述` 格式的运行别名，并设置来源、方案和资源；第二页核对计划并选择预检或执行。MX 清理可从第一页打开。运行页显示模块、步骤、处理数量与估时，并可请求在进度检查点停止。窗口中的「返回运行向导」可开始下一次设置。需要原终端向导时使用 `python -m workflow.run_module --terminal`；高级命令行参数仍然可用。

独立测试脚本已按要求移除，`tests/` 仅保留历史测试说明。历史测试结果不能视为当前代码的完整验收。

Windows 桌面面板使用 **PyWebView 6.2.1** 和 **Microsoft Edge WebView2 Runtime**。已有项目 `.venv` 的用户，用同一个 Python 补装依赖。WebView2 Runtime 是系统组件，安装方法见 [桌面窗口说明](workflow/desktop_panel.md)。

```powershell
.\.venv\Scripts\python.exe -m pip install "pywebview==6.2.1"
```

默认使用动态物候主方案 main。以新别名冻结 M0，再用同一别名选择 route1 执行至 M9。M7 输出 q3_vertical_estimates.csv，M9 输出 q3_cross_product.csv，均位于 outputs/<运行别名>/tables/。替代产品交接缺失时，M9 回执记录缺项。

首次在其他机器上配置时，可从 [environment.yml](environment.yml) 创建 Conda 环境：

```powershell
conda env create -f environment.yml
conda activate fdwt-loess-recovery
python -m workflow.run_module
```

已有同名 Conda 环境时，运行 `conda env update -f environment.yml`，再激活环境。使用 Conda 时，后续命令使用激活环境中的 `python`。

## 数据与运行路线

原始数据按产品存放在 `data/raw/`，数据清单、覆盖缺口和获取入口见 [原始数据 README](data/raw/README.md)。目录盘点与 M1 正式验收分别记录。正式分析前还需冻结研究区边界和随机种子，验收现有数据并补齐对应分析所需输入。

| 模块 | 职责 |
| --- | --- |
| M0–M3 | 协议冻结、原始数据审计、时空与土层预处理、掩膜物候与气候态 |
| M4–M7 | 骤旱事件库、根区恢复和降水接续、深层水状态与主要估计 |
| M8 | 可退出的深层水扩展：双起点随访、水量和分层对照 |
| M9 | 跨产品稳健性与数据表输出 |

路线一独立运行，M8 只在选定时进入下游汇总。依赖定义见 [DAG](workflow/dag.yaml)。

## 仓库导航

当前研究阶段、结果和待办见 [最新研究进展](docs/最新研究进展.md)，历史记录见 [研究日志](logs/研究日志.md)（本地日志按忽略规则不纳入 Git）。文件职责与工程约束见 [项目系统架构](docs/项目系统架构.md)。


| 位置 | 内容 |
| --- | --- |
| `config/` | 科学参数、表结构、规范矩阵与偏离台账 |
| `metadata/` | 数据验收、协议冻结和运行登记 |
| `src/M0/` 至 `src/M9/` | M0 冻结前审计及各模块职责 |
| `workflow/` | 统一入口、依赖图、Snakemake 骨架和终端面板 |
| `data/interim/`、`data/frozen/` | 中间数据与冻结交接表 |
| `outputs/`、`logs/` | 运行结果与审计日志 |
| `tests/`、`docs/` | 历史测试说明、工程规范和研究协议 |

开发前阅读 [项目系统架构](docs/项目系统架构.md)和[脚本书写规范](docs/脚本书写规范.md)。研究口径见[预注册文档](docs/论文方向与构想/黄土高原FD-WT_v1.3.1_预注册文档.md)和[预处理 SOP](docs/论文方向与构想/黄土高原FD-WT_v1.3.1_分产品原生变量与预处理SOP附录.md)。AI 接手从 [AGENTS.md](AGENTS.md) 开始，Claude Code 通过 [CLAUDE.md](CLAUDE.md) 读取同一份说明。

## 版本管理与引用

提交源代码、测试说明、工作流、环境清单、科学配置、协议文档和可公开的登记表模板。原始数据、中间与冻结数据、输出、日志、虚拟环境、缓存和本机凭据按 [`.gitignore`](.gitignore) 排除。含受限站点信息或本机路径的登记副本放在 `metadata/local/`。

提交前用 `git status --short --untracked-files=all` 核对范围，用 `git check-ignore -v -- <路径>` 查询忽略规则。引用计算结果时记录协议版本、代码提交、完整 `run_id` 和数据产品版本。论文 DOI 和外部预注册编号待登记。

新运行的 M8 扩展 M7 深层水主分析，入口为 `workflow.run_module M8`，完整路线含 M8 与 M9。M8 输出双起点解除曲线、逐事件转移与水量、共同样本降水锚点及地类和干湿分层对照。M9 在具备替代产品登记交接时另输出同一批事件的双产品对照。`2026-12-05_深层水跨产品分析` 已运行至 M9；该运行早于协方差非正半定检查修正，结果按上述复核限制解释。[M8 分析口径](src/M8/scr_extend_vertical.md)

2026-12-04 的 CHIRPS／GLDAS 自动接入、源数据审计、合成链和实文件抽验见 [M9 数据接入与验收](docs/M9数据接入与验收_20261204.md)。该文的“全域新运行尚未执行”是当时状态；修正代码后的全域运行仍待验收。
