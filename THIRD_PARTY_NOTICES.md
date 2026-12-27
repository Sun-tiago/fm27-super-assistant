# 第三方组件、署名与致谢

本项目自身代码与文档采用 **MITNC-1.1（MIT + No Capture License）**，见根目录 `LICENSE`。以下第三方组件与参考来源保留各自原有许可，本项目的许可不改变、不覆盖它们的许可。

## 1. fmsave（随源码分发）

- 项目：**fmsave** — Read Football Manager 26 and supported 27 save files into Python records, DataFrames, CSV, and JSON
- 上游：https://github.com/rhiever/fmsave
- 许可：**MIT License**，Copyright (c) 2026 Randal S. Olson
- 许可证原文：`src/vendor/LICENSE`（请勿删除或修改）
- 说明：`src/vendor/fmsave/` 为 2026-12-19 取自上游的随附副本，本项目未修改其源码；仅将其用于只读解析 Football Manager 存档。升级该库时请同步保留上游 `LICENSE` 与版本说明。

## 2. 参考的社区项目（不随本仓库分发其源码）

- **fm27-trainer** — https://github.com/SemHiel2003/fm27-trainer — **MIT License**
  - 训练日历格式（`.fmf` / 训练课程）与“实时写入运行中 FM27 训练日程”的能力范围与实现思路参考了该项目；本仓库不包含其源代码，开发调研材料仅保留在作者本地。
- **FMLibreEditor** — https://github.com/tozmoz/FMLibreEditor — **GPL-3.0**
  - 开发过程中仅查阅其公开的 FM27 版本内存布局数值与说明文字，**未复制其源代码或数据文件**；本仓库不包含其任何代码或文件。
- **fm-editor** — https://github.com/barak14/fm-editor — **GPL-3.0**
  - 仅作为 FM27 内存布局的公开研究线索被间接提及，本仓库不包含其任何代码或文件。

## 3. 社区训练方案（内容与思路致谢）

训练计划中心的周模板、强度规则与个人训练重点思路来自 FM27 社区公开的实测与讨论，在此致谢：

- **FM-Arena — ZaZ**
- **爆棚（PlayGM）— harvestgreen22**
- **FM Portugal** 的汇总整理

这些方案属于社区经验与测试结论，不代表官方机制；本项目的实现与任何官方机构无关。

## 4. 游戏名称与商标

Football Manager、Sports Interactive、SEGA 及相关名称与标识为其各自权利人的商标或注册商标。本项目为非官方爱好者工具，与 Sports Interactive 及 SEGA 无任何关联，未获其授权、赞助或背书。

本项目不包含游戏本体、游戏存档、官方数据库、官方头像/队徽图形包或任何官方素材；`data/names.sqlite` 与 `config/training_catalog.json` 由使用者在本机用 `tools/build_names.py`、`tools/build_training_catalog.py` 从自己安装的游戏生成，不在仓库中分发。
