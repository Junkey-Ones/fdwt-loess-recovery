# 原始数据与实际读取路径

主分析期为 **2003–2023 年**。下表区分磁盘库存和运行实际使用范围。路径相对于本目录，文件数按 2026-12-14 本地盘点，包含辅助文件。读取路径与产品组合见 [参数](../../config/params.yaml)。核对一次运行时查其 [来源清单](../../outputs/2026-12-06_三源交叉深层水分析/reports/source_file_manifest.csv) 和模块回执。

## 主产品与研究区

| 目录 | 库存与用途 |
|---|---|
| [ERA5-land-huangtu/instant](ERA5-land-huangtu/instant/) | 288 个月文件，2001–2024 年逐小时。`t2m` 和 `swvl1` 至 `swvl4`。 |
| [ERA5-land-huangtu/accumulated](ERA5-land-huangtu/accumulated/) | 同期 288 个月文件。`tp`、`e`、`pev`、`sro`、`ssro` 在同一文件内。日累计需核对下一日 00 UTC，年末需跨年读取。 |
| [Spatial_extent_of_the_Loess_Plateau](Spatial_extent_of_the_Loess_Plateau/) | `fr.shp` 与配套文件共 7 件。查看 [研究区登记](../../metadata/study_area_manifest.csv) 和对应 M0 几何审计。 |

[ERA5-Land](https://doi.org/10.24381/cds.e2161bac) 的原生网格为 0.1°，经度 99–115°E，纬度 42–32°N，101 行 × 161 列。矩形完整包含本地高原矢量。估计时使用研究区交叠和有效格点掩膜，不能把整个矩形当作高原。三源运行实际登记 505 个不同的 ERA5-Land 文件，757 条记录包含对同一文件的多次引用。

## 跨产品输入

| 目录 | 文件数 | 实际读取与限制 |
|---|---:|---|
| [GLDAS-2.1 Noah](GLDAS-2.1%20Noah/GLDAS-2.1%20Noah/) | 70,129 | [Noah 2.1](https://doi.org/10.5067/E7TYRXPJKWOQ)，0.25°、3 小时子集。比较深层时区分 100–200 cm 与 ERA5-Land 的 100–289 cm。 |
| [CHIRP5-v2.0-final](CHIRP5-v2.0-final/) | 8,780 | [CHIRPS v2.0](https://data.chc.ucsb.edu/products/CHIRPS-2.0/) 读取 `chirps-v2.0.2001-2024.subset_p05.nc`。日 TIFF、年度文件和合并文件覆盖重叠。目录名中的数字 5 沿用本机命名。 |
| [CMFD2_prec](CMFD2_prec/) | 24 | 2003–2023 年共 21 个逐日年度 NetCDF，另有 3 个辅助文件。10:30 时间标签的日期归属按冻结方案和敏感性分析解释。 |

跨产品比较按实际共同样本和空间支持计算。来源证据位于 `metadata/local/`，具体文件由 `native_*` 配置指定。

## 物候、地类和协变量

| 目录 | 文件数 | 用途 |
|---|---:|---|
| [modis](modis/) | 15,143 | MCD12Q1 地类、MCD12Q2 物候、MCD15A3H 四日 LAI。MCD15A2H 为八日产品，单独保存。处理时先核对填充值、QA 和瓦片覆盖。 |
| [nasadem](nasadem/) | 108 | 高程与地形，覆盖按 M6 格点审计判断。 |
| [soilgrids](soilgrids/) | 6 | 砂土、黏土各 3 层。2026-12-07 用 EPSG:4326 全域子集替换了旧裁剪文件，旧字节未保留。核对 [来源登记](../../metadata/local/soilgrids_sources.yaml) 与运行中的 M6 修订。 |
| [aridity](aridity/) | 2 | 干湿背景。 |
| [irrigation](irrigation/) | 1 | 灌溉背景。 |

## 其他库存

| 目录 | 文件数 | 区别 |
|---|---:|---|
| [era5_land](era5_land/) | 1,118 | 旧网格与独立径流目录，仅供历史复核。 |
| [era5_single_levels](era5_single_levels/) | 1,044 | ERA5 单层场，独立于 ERA5-Land。 |
| [esa_cci_sm](esa_cci_sm/) | 8,766 | 卫星土壤水。 |
| [gleam](gleam/) | 79 | 蒸腾与土壤水产品。 |
| [gosif](gosif/) | 1,143 | 植被荧光。 |
| [GWs_cn_1km](GWs_cn_1km/) | 216 | 2005–2022 年月尺度地下水位埋深，不能代替深层土壤水。 |

分析时保持原件只读。来源登记应区分官方原件、区域裁剪和重新打包的文件。新增批次核对产品版本、时间、单位、坐标、质量标志及校验值。历史结果引用当次清单，不能用今天的同名文件推定历史输入。
