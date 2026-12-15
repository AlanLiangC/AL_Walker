# CoaP 历史消融与实验归档

[CoCo v105 全量评测报告](coap_benchmark_report.md)汇总正式成绩和复现命令。这里保留有完整闭环对照、明确研究变量或典型失败证据的历史实验。CityNav 各组任务筛选和传感器条件见对应表格。

## CityNav

### 早期验证与 v36 定向实验

| 实验 | 对照结果 | 结论 |
| --- | --- | --- |
| v11、v16、v17，无渲染 300 条验证 | 安全成功分别为 46、43、44 条。物理净通率分别为 191、195、189 条 | v16 降低了个人空间违规，完整指标见 [早期并行演进记录](../.eden/results/nav_cap/v12_evolution/) |
| v36，单独给 Track B 启用公开航点，106 条无渲染验证 | 安全成功 11 → 21，SPL 10.16% → 19.71%，乱穿马路 21 → 6 | 公共引导对粗走廊输入有效。[配置与配对结果](../.eden/results/coap_archive/citynav_quality/) |
| v36，Track A 转向与净空门槛，137 条无渲染验证 | 基线、转向、转向加净空的安全成功为 23、25、25 条，行人碰撞为 6、7、5 条 | 单独启用转向引入碰撞，净空门槛减轻该问题。[配对明细](../.eden/results/coap_archive/citynav_hard100/validation_realign_guarded_comparison.json) |
| v36，Track B 定向配置，100 条测试集历史失败样本 | 安全成功 0 → 25，SPL 0.00% → 24.94%，严重违规任务 60 → 37 | 这是按历史失败筛选的诊断样本。A/B/C 分别恢复 9/47、9/36、7/17。[逐任务配对](../.eden/results/coap_archive/citynav_hard100/test_comparison.json) |
| v36，统一配置，300 条无渲染验证 | 安全成功 49 → 60，SPL 16.22% → 19.93%，严重违规任务 233 → 212 | 同一策略配置覆盖 A/B/C。[逐任务配对](../.eden/results/coap_archive/citynav_unified_v36/validation_comparison.json) |

早期实验中的物理净通率计入安全到达及无碰撞、无乱穿地抵达信号路口的任务。CityNav 500 条全量 v36 对照的原始报告单独保留，成绩为 130/500、SR 26.00%、SPL 25.96%。 [v36 全量原始报告](../.eden/results/coap_archive/citynav_test_v36/coap/_report/leaderboard.md)

### v37 后续候选的闭环对照

以下是固定样本上的安全到达数和 SPL。空白项表示该候选在此表中无完整配对记录。版本号用于定位历史源码和结果。

| 版本 | 固定 50 条 | 独立 30 条 | 额外 40 条 | 主要改动或观测 |
| --- | ---: | ---: | ---: | --- |
| v37 | 19 / 37.96% | 8 / 26.51% | 9 / 22.44% | 统一交付策略 |
| v47 | 19 / 37.85% | 6 / 19.82% | — | 停线和灯芯观测组合 |
| v51 | 19 / 38.00% | 9 / 29.77% | — | 近距红灯灯芯校验，30 条组严重违规 9 条 |
| v71 | 23 / 45.89% | 6 / 19.91% | 14 / 34.97% | 视觉目标身份保持，独立 70 条严重违规 25 条（v37 为 18 条） |
| v80 | — | 9 / 29.80% | — | 侧向车身净空，30 条组严重违规 10 条 |
| v82 | 18 / 35.81% | 4 / 13.30% | — | 动态目标速度估计 |
| v86 | 15 / 29.99% | 7 / 23.22% | 14 / 34.98% | 交通等待从停滞计时剔除，三组与 v37 均安全到达 36/120 条，严重违规为 33 对 32 |

v89 对铺装与水域的判别在四条配对中恢复了广场案例，原生街区对照增加一次边界碰撞，两版均安全到达 2/4 条。 [v89 配对结果](../.eden/results/coap_archive/citynav_validation/v89_surface_disagreement_pilot_pairing.json)

按版本检索的配对结果和逐任务记录在 [CityNav 验证归档](../.eden/results/coap_archive/citynav_validation/)。固定验证组、两组独立验证和 v37 结果的机器可读对照可直接在仓库中查阅。 [v36–v37 冻结样本统计](results/citynav_validation_v36_v37.json)

## ABotN-Bench

| 版本与设定 | 分集 | 任务数 | SR / SPL |
| --- | --- | ---: | ---: |
| v20 | Outdoor | 225 | 85.78% / 83.72% |
| v30 | Outdoor | 225 | 86.22% / 82.97% |
| v36 | Outdoor | 225 | 88.89% / 85.33% |
| v36 | Indoor | 240 | 89.17% / 75.28% |
| v36 | POI | 163 | 96.32% / 93.79% |
| v19 + Qwen2.5-VL-7B | Indoor | 240 | 90.83% / 76.58% |
| v20 | POI | 163 | 98.77% / 96.46% |

Outdoor 保留 v20、v30、v36 的整集对照及带图失败分析。Indoor 的 v19 使用额外的在线 VLM，POI 历史结果使用入口坐标。 [Outdoor 失败分析](abotn_outdoor_failure_analysis.md) · [ABotN 原始归档](../.eden/results/abotn_bench_archive/) · [v37 全量成绩和论文对照](abotn_bench.md#4-全量闭环评测与原论文指标对齐结果)

## 文件索引

| 内容 | 路径 |
| --- | --- |
| CityNav v37 全量 500 条 | `.eden/results/full_test_coap_v37_unified/` |
| ABotN-Bench v37 全量 628 条 | `.eden/results/abotn_bench/coap_v37_full/` |
| CityNav 历史实验、源代码和配置 | `.eden/results/coap_archive/` |
| ABotN-Bench 历史版本与消融 | `.eden/results/abotn_bench_archive/` |
| 仓库中的正式成绩快照 | [全量 JSON](results/coap_v37.json) · [CityNav 验证配对 JSON](results/citynav_validation_v36_v37.json) |

`.eden/` 是本地运行目录。原始报告中的绝对路径记录的是实验执行时的位置。候选源码使用 base commit 和压缩补丁保存，版本及校验和见 [源码归档清单](../.eden/results/coap_archive/source_patches/manifest.json)。仓库历史中也可定位 v16（`ae1cfa0`）、v19（`b4c3e13`）和 v36（`eb77533`）的技能注册表。需要检查源码时，在对应 base commit 的临时工作树中使用 `gzip -dc <patch> | git apply --check` 校验补丁，随后用 `git apply` 恢复。
