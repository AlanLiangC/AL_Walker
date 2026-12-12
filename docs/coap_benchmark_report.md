# CoaP v37 全量评测报告

**CoaP v37 是统一交付版本。** CityNav 的 Track A/B/C 共用 [默认配置](../configs/nav_cap_default.yaml)，策略根据观测和引导输入在代码中选择处理方式。ABotN-Bench 的三个分集由同一 CoaP 核心和 3DGS 适配器处理。两套全量评测均使用纯代码控制，在线 VLM 调用为 0。 [架构](coap_architecture.md)

| 基准 | 有效任务 | v37 计分成功数 | v37 SR / SPL | 相对 v36 的变化（百分点） |
| --- | ---: | ---: | ---: | ---: |
| CityNav v5 Test | 500 | 147 | **29.40% / 29.29%** | +3.40 / +3.33 |
| ABotN PointBench Outdoor | 225 | 201 | **89.33% / 85.57%** | +0.44 / +0.24 |
| ABotN PointBench Indoor | 240 | 213 | **88.75% / 74.57%** | −0.42 / −0.71 |
| ABotN POIBench | 163 | 157 | **96.32% / 93.76%** | 0.00 / −0.03 |

各基准按自己的到达与安全条件计分。CityNav 的安全成功要求到达且通过评测的安全判定。ABotN 三个分集分别使用 `SR<3col`、`SR<1col` 和 `SR<2m`。SPL 在本文统一写为百分数。 [机器可读汇总及协议](results/coap_v37.json) · [ABotN 官方协议、难度分层与论文对照](abotn_bench.md#4-全量闭环评测与原论文指标对齐结果)

## CityNav 500 条测试集

v36 和 v37 的 500 条任务按 ID、环境种子、规划种子、赛道、时钟和渲染后端逐条匹配。两次均以 Go2、RGB-D、10 Hz 步进、`step-locked` 和 RTK 位姿进行测试，任务步数上限为 6,000。到达上限的任务按失败计分。 [逐版本协议及分层统计](results/coap_v37.json)

| 指标 | v36 | v37 |
| --- | ---: | ---: |
| 安全成功 | 130/500（26.00%） | **147/500（29.40%）** |
| SPL | 25.96% | **29.29%** |
| CNI | 45.87 | **47.31** |
| 平均路线推进度 | 51.11% | **53.95%** |
| 平均安全分 | **89.39** | 88.04 |
| 碰撞任务比例 | 16.80% | 16.80% |
| 超时任务比例 | 44.20% | **40.60%** |
| 平均策略单步耗时 | **51.81 ms** | 65.05 ms |

| 赛道 | 任务数 | v36 安全成功 | v37 安全成功 |
| --- | ---: | ---: | ---: |
| A | 235 | 61（25.96%） | 58（24.68%） |
| B | 179 | 49（27.37%） | 59（32.96%） |
| C | 86 | 20（23.26%） | 30（34.88%） |

逐任务配对中，45 条由失败恢复，28 条由成功退化，净增 17 条。收益集中在 Track B/C。v37 在合成街区的安全成功为 132/369（35.77%），在 CARLA 原生街区为 15/131（11.45%）。 [v37 原始排行榜](../.eden/results/full_test_coap_v37_unified/report/leaderboard.md)

## 验证集与历史对照

下表是 CityNav 验证集上冻结的 v36–v37 RGB-D 配对。固定 50 条由历史失败筛选，后两组是在各自实验中冻结的独立样本。

| 验证组 | v36 安全成功 / SPL | v37 安全成功 / SPL | 严重违规任务（v36 → v37） |
| --- | ---: | ---: | ---: |
| 固定 50 条历史失败 | 8/50 / 15.99% | **19/50 / 37.96%** | 16 → 14 |
| 30 条独立验证 | 3/30 / 10.00% | **8/30 / 26.51%** | 9 → 5 |
| 额外 40 条冻结验证 | 8/40 / 19.96% | **9/40 / 22.44%** | 13 → 13 |

固定 50 条中有 13 条恢复、2 条退化。17 条超时和原生街区 1/8 的安全成功率仍指向停滞恢复与场景边界问题。两组独立验证合计安全成功从 11/70 增至 17/70，严重违规任务由 22 条降至 18 条。 [样本分层和配对统计](results/citynav_validation_v36_v37.json)

早期定向配置在 100 条历史失败任务上恢复了 25 条。这批任务来自测试集，使用当时的 v36 实验配置。统一版本全量成绩以上面的 500 条正式评测为准。 [历史消融与原始证据索引](coap_ablations.md)

## 复现全量评测

CityNav 使用已有的多卡调度脚本。以下命令在 8 卡上开启动态派发，每卡最多两个渲染实例。

```bash
bash scripts/run_full_benchmark.sh --gpus 8 --method coap \
  --split test --track auto --render-queue --render-replicas-per-gpu 2 \
  --output .eden/results/full_test_coap_v37_unified
```

ABotN-Bench 的多卡入口会启动各自的渲染进程，默认使用可见 GPU，每卡两个 worker。

```bash
source tools/eden/env.sh
"$EDEN_PY" -m scripts.run_abotn_benchmark
```

两套脚本都能用原输出路径续跑。CityNav 写入 `coap/_protocol.json`、逐任务记录及 `report/leaderboard.md`，ABotN 写入 `protocol.json`、逐任务记录及 `summary.json`。换协议或策略后使用新的输出目录。 [CityNav 评测选项](citynav_navigation_baselines.md#3-多卡高效全量评测脚本与-6-维度指标体系推荐) · [ABotN 命令与输出](abotn_bench.md#6-常用命令行评测示例)
