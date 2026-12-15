# ABotN-Bench 官方评测与 Web Studio

本地集成来自 `amap-cvlab/ABot-Navigation` 的 `ABotN-Bench` 分支。当前结果为 [CoCo v105](coap_benchmark_report.md) 在 628 条任务上的全量闭环评测。运行器读取[共享策略](coap_architecture.md)和安装的技能库。分集共有 42 个场景任务组，室外与 POI 复用 4 个 3DGS 场景，共 38 个不同场景资源。

---

## 1. 环境布局与本地安装清单

所有运行环境、编译产出的 CUDA 扩展、统一场景软链与评测结果均隔离存放在项目目录内，**不改动**用户数据集目录：

| 组件 | 路径 | 说明 |
| :--- | :--- | :--- |
| 上游基准仓库 | `.eden/abotn_bench/ABot-Navigation/` | `amap-cvlab/ABot-Navigation`（`ABotN-Bench` 分支） |
| 3DGS 渲染依赖 | `.eden/abotn_bench/render-site/` | 基于 `$EDEN_PY`（Python 3.12 + PyTorch 2.11+cu128）编译安装 `diff_plane_rasterization._C` 与 `simple_knn._C`（RTX 4090 `sm_89`），并补齐 `flask`、`plyfile`、`e3nn` 等渲染服务依赖 |
| 统一 3DGS 场景库 | `.eden/abotn_bench/scenes_unified/` | 38 个唯一 3DGS 场景软链（Outdoor 15 + Indoor 16 + POI 11，其中 4 个 Outdoor/POI 共享 `.ply` 经字节级一致性校验） |
| 外部只读数据集 | `/inspire/.../Datasets/ABotN-PointBench/datasets/` | `ABotN-PointBench/{Outdoor,Indoor}` + `ABotN-POIBench` |
| 集成评测包 | `abotn_bench/` | `config.py`（官方分集与论文表 3/4/5 真值）、`eval_runner.py`（官方协议全量闭环评测器）、`agents/`（12 项导航策略适配器）、`web/`（在线网页测评台） |
| 服务启停脚本 | `scripts/run_abotn_render_server.sh`、`scripts/abotn_ctl.sh` | 一键管理 `render`（3DGS 渲染 `:7036`）、`vllm`（可选 `:8878`）、`web`（Web Studio `:8792`） |
| 自动化验收测试 | `tests/test_abotn_bench.py` | 坐标系与上游 `PointGoalEvaluator.get_pred_poses` 一致性、论文参考表校验、REST/WebSocket 端到端闭环与漫游测试（5/5 通过） |

---

## 2. 一键启动与交互式网页测评台

### 2.1 启动与管理服务

```bash
# 一键启动 3DGS 渲染服务 (:7036) 与 ABotN-Bench Web Studio (:8792)
bash scripts/abotn_ctl.sh start

# 如需同时测试本地 Qwen2.5-VL-7B vlm-agent，可追加 --with-vllm
bash scripts/abotn_ctl.sh start all --with-vllm

# 查看服务健康状态、PID 与日志路径
bash scripts/abotn_ctl.sh status

# 停止或重启单个/全部服务
bash scripts/abotn_ctl.sh restart web
bash scripts/abotn_ctl.sh stop
```

### 2.2 网页测评台功能（`http://127.0.0.1:8792/`）

远程服务器通过 SSH 转发端口 `ssh -N -L 8792:127.0.0.1:8792 <user>@<host>` 或在 IDE Ports 面板转发 `8792` 后即可打开：

1. **Tab 1 — 在线场景查看与闭环测评**：
   - 支持 **PointBench Outdoor（15 场景 / 225 任务）**、**PointBench Indoor（16 场景 / 240 任务）**、**POIBench（11 商圈 / 163 POI）** 全量浏览与任意任务加载；
   - 实时渲染 3DGS **左/前/右三视图 RGB（110° HFOV）** 及可开关的 **像素对齐米制 Depth 画中画**；
   - 右侧 **交互式占据栅格 BEV 地图**：实时叠加 GT A* 参考路径、已走轨迹、模型预测的 5 步未来航点与碰撞标记；支持 **WASD / QE 键盘自由漫游** 与 **点击地图任意位置瞬移观察 3DGS 场景**；
   - 实时刷新官方指标（`SR<3col` / `SR<1col` / `SR<2m`、`SPL`、`TCR`、`DCR`、碰撞计数、距终点距离与单步推理/渲染耗时）。
2. **Tab 2 — 论文指标对齐排行榜与批量评测**：
   - 读取 `.eden/results/abotn_bench/` 中的评测汇总（v105 全量成绩位于 `coap_v105_full/`），与 **ABot-N1 论文 Table 3 / Table 4 / Table 5** 逐项对照并高亮偏差 `ΔSR`；
   - 支持直接从网页端下发单分集/多场景批量评测任务并查看实时日志。

---

## 3. 官方评测协议与关键工程对齐要点

1. **官方评测器零篡改封装（`abotn_bench/eval_runner.py`）**：
   - 直接调用上游 `abotn_evaluator` 的 `make_eval_config`、`PointGoalEvaluator`、`PoiGoalEvaluator`、`analyze_and_report`：
     - **PointBench Outdoor（Table 3, 225 任务）**：`arrive=0.5m`、`occ_dilation=0.5m`、`max_steps=100`、主指标 `SR<3col`（碰撞 `< 3` 次且到达）与 `SPL`，按最短路径长度分层为 Short `[5,20)m` / Medium `[20,35)m` / Long `[35,50]m`；
     - **PointBench Indoor（Table 4, 240 任务）**：`arrive=0.5m`、`occ_dilation=0.2m`、`max_steps=100`、严苛零碰撞主指标 `SR<1col`（`0` 碰撞到达）与 `SPL`，按场景分为 Easy / Hard；
     - **POIBench（Table 5, 163 POI）**：`arrive=2.0m`、`occ_dilation=0.5m`、`render_scale=1.5`、`collision_mode="hard"`（含终点 2m 豁免区），主指标 `SR<2m` 与 `SPL`。
2. **上游坐标系约定严格校验**：
   - 上游 `Observation.target_position` 为 `[front, left]`，但 `PointGoalEvaluator.get_pred_poses` 在旋转至世界系前会执行 `wp[:, 0] *= -1; wp[:, [0, 1]] = wp[:, [1, 0]]`，要求 `WaypointPrediction.waypoint` 必须为 **`[right, forward]`**（`[-left, front]`）。我们已通过单元测试（`test_matches_upstream_get_pred_poses`）与 `DirectGoal` 全量闭环验证严格对齐。
3. **修复 SocialNav 上游权重加载缺陷（AMAP-EAI/SocialNav Issue #10）**：
   - 诊断发现 `SocialNav` 官方仓库自带的 `transformers/src/transformers/modeling_utils.py`（L5071–5106）在 `from_pretrained` 加载完 safetensors 之后，错误地用随机初始化覆写了 **43 个 action-expert 权重张量**（`query_action`、`query_multihead_multi_attn.blocks.0–3`、`velocity_predictor.{pos_emb,cond_pos_emb}`），且不报任何 missing key，导致模型输出完全忽略目标点（Outdoor 初始复现为 `0%`）。
   - 在 `abotn_bench/agents/socialnav.py` 中实现加载后直接从 checkpoint `.safetensors` 还原并校验全部 **283 个 action-expert 张量**，配合官方慢速图像处理器（`use_fast=False`）与 392px 等比缩放后，SocialNav Outdoor 全量 225 任务立刻恢复至 **`70.22%`**（与论文 `72.0%` 仅差 `-1.78%`）。
4. **CoCo v105 的传感器适配**：
   - 策略输入为三视角 RGB-D、里程计和任务给定的目标位置。占据真值、高度图和参考轨迹由评测器独立使用。
   - 室外适配使用 0.25 m 在线语义地图，用白漆校验、人行道代价和路口拓扑约束 A*，并在转角收窄跟踪走廊。
   - 室内适配使用窄门净空、居中代价和窄束深度重建 LiDAR 校验。POI 沿用相同决策核心，由评测器提供入口位置和到达规则。
   - 三个分集共享 34 项技能，由观测与地图摘要触发。 [架构与技能清单](coap_architecture.md#54-在线建图与拓扑技能)

---

## 4. 全量闭环评测与原论文指标对齐结果

[运行汇总](results/abotn_v105.json)保留运行指纹、任务数、碰撞和分组成绩。[逐任务表](results/abotn_v105_tasks.csv)包含每条路线的到达判定、碰撞次数、步数与路程，`success` 表示官方计分成功，`spl` 为 0 到 1 的比例。v37 列来自[历史运行](results/coap_v37.json)。

| 分集 | 成功数 | 原始到达率 | SR | SPL | TCR | DCR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PointBench Outdoor | 202/225 | 98.22% | 89.78% | 86.26% | 89.69% | 89.76% |
| PointBench Indoor | 213/240 | 92.92% | 88.75% | 74.57% | 88.75% | 88.75% |
| POIBench | 157/163 | 96.32% | 96.32% | 93.74% | — | — |

PointBench 成功要求到达且满足该分集的碰撞预算。未成功任务的 SPL、TCR 和 DCR 均计零。成功任务的 TCR 与 DCR 分别按无碰撞步数占比和无碰撞路程占比计算。POIBench 使用入口坐标，以扣除到达半径后的有效最短路径计算 SPL。

| 难度分组 | 任务数 | SR | SPL |
| --- | ---: | ---: | ---: |
| Outdoor Short | 75 | 97.33% | 95.71% |
| Outdoor Medium | 75 | 90.67% | 84.72% |
| Outdoor Long | 75 | 81.33% | 78.33% |
| Indoor Easy | 120 | 90.00% | 74.15% |
| Indoor Hard | 120 | 87.50% | 75.00% |

下表中，CoCo v105 的数据来自本次运行。其他方法保留各自的历史复现成绩和文献参考值。

### 4.1 ABotN-PointBench Outdoor（全量 225 任务，对应论文 Table 3，`SR<3col` / `SPL`）

| 方法 | 类型 / 说明 | 复现 `SR<3col` (%) | 复现 `SPL` (%) | 复现 L / M / H (%) | 论文 Table 3 `SR` / `SPL` (%) | 备注 / `ΔSR` |
| :--- | :--- | ---: | ---: | :---: | :---: | :--- |
| **CoCo v105** | 0.25 m 在线语义 A* | **89.78** | **86.26** | 97.33 / 90.67 / 81.33 | — | 202/225，原始到达率 98.22% |
| **SocialNav** | 官方 SAFE-GRPO（修复加载 bug） | **70.22** | **65.93** | **89.3 / 64.0 / 57.3** | 72.0 / 71.9 (`93.3/64.0/58.7`) | **-1.78%** |
| **CityWalker** | 官方 ONNX 权重（复用 `.eden/baselines`） | **56.44** | **55.31** | 88.0 / 50.7 / 30.7 | 48.9 / 48.3 (`73.3/40.0/33.3`) | +7.54% |
| **GNM** | 官方 ImageGoal 权重 + 拓扑子图记忆 | **44.44** | **43.76** | 54.7 / 41.3 / 37.3 | 39.1 / 36.7 (`66.7/32.0/18.7`) | +5.34% |
| **ViNT** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 38.67 | 37.93 | 54.7 / 34.7 / 26.7 | 62.2 / 62.2 (`92.0/50.7/44.0`) | -23.53% |
| **NoMaD** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 18.67 | 18.41 | 33.3 / 10.7 / 12.0 | 56.0 / 55.7 (`90.7/45.3/32.0`) | -37.33% |
| *DirectGoal（几何对照）* | 直线朝向目标（无避障，验证坐标系） | 62.22 | 62.22 | 92.0 / 45.3 / 49.3 | — | `raw_sr=100%` |
| *ABot-N0（论文参考）* | 闭源基础模型（大规模训练） | — | — | — | 76.9 / 76.9 (`93.3/72.0/65.3`) | — |
| *ABot-N1（论文参考）* | 闭源快慢双系统 SOTA（16.9M 轨迹） | — | — | — | 92.9 / 91.4 (`96.0/94.7/88.0`) | — |

### 4.2 ABotN-PointBench Indoor（全量 240 任务，对应论文 Table 4，严苛零碰撞 `SR<1col` / `SPL`）

| 方法 | 类型 / 说明 | 复现 `SR<1col` (%) | 复现 `SPL` (%) | 复现 Easy / Hard (%) | 论文 Table 4 `SR` / `SPL` (%) | 备注 / `ΔSR` |
| :--- | :--- | ---: | ---: | :---: | :---: | :--- |
| **CoCo v105** | 3DGS RGB-D 与窄门在线 A* | **88.75** | **74.57** | 90.00 / 87.50 | — | 213/240，12 条记录碰撞 |
| **SocialNav** | 官方 SAFE-GRPO（`step_scale=0.30`） | **32.50** | **30.46** | **35.8 / 29.2** | 42.5 / 42.5 (`46.7 / 38.3`) | -10.00% |
| **CityWalker** | 官方 ONNX 权重（复用 `.eden/baselines`） | **19.58** | **19.53** | **20.8 / 18.3** | 21.7 / 21.6 (`23.3 / 20.0`) | **-2.12%** |
| **ViNT** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 16.25 | 15.23 | 20.0 / 12.5 | 27.9 / 27.9 (`32.5 / 23.3`) | -11.65% |
| **GNM** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 14.58 | 13.67 | 20.0 / 9.2 | 26.7 / 26.6 (`30.8 / 22.5`) | -12.12% |
| **NoMaD** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 7.92 | 7.69 | 10.0 / 5.8 | 20.0 / 19.6 (`20.8 / 19.2`) | -12.08% |
| *DirectGoal（几何对照）* | 直线朝向目标（无避障，验证坐标系） | 22.08 | 22.08 | 24.2 / 20.0 | — | `raw_sr=100%` |
| *ABot-N0（论文参考）* | 闭源基础模型（大规模训练） | — | — | — | 89.6 / 85.6 (`91.7 / 87.5`) | — |
| *ABot-N1（论文参考）* | 闭源快慢双系统 SOTA（16.9M 轨迹） | — | — | — | 95.4 / 93.7 (`95.0 / 95.8`) | — |

### 4.3 ABotN-POIBench（全量 163 POI，对应论文 Table 5，`SR<2m` / `SPL`）

| 方法 | 输入设定 / 说明 | 复现 `SR<2m` (%) | 复现 `SPL` (%) | 论文 Table 5 `SR` / `SPL` (%) | 说明 |
| :--- | :--- | ---: | ---: | :---: | :--- |
| **CoCo v105** | 3DGS RGB-D、在线 A* 与入口坐标 | **96.32** | **93.74** | — | 157/163，5 条记录碰撞 |
| **CityWalker** | 坐标条件（`target_position` 参考上限） | 97.55 | 93.89 | — | 使用 `PoiGoalObservation` 入口相对坐标 |
| *DirectGoal（几何对照）* | 直线朝向入口坐标（无避障） | 95.71 | 95.17 | — | 7/163 次碰撞 |
| **SocialNav** | 坐标条件（`target_position` 参考上限） | 89.57 | 75.08 | — | 17/163 次碰撞 |
| **ViNT** | 单张 3DGS POI 入口目标图（无坐标） | 53.37 | 43.82 | 19.0 / 18.2 | 同域 3DGS 目标图 + `PoiGoalEvaluator` 2m 自动到达判定 |
| *ABot-N1（论文参考）* | 仅 POI 名称 + 三视 RGB（无坐标） | — | — | 77.3 / 72.6 | 闭源多任务模型 |

---

## 5. 输入条件和版本比较

与 v37 逐条配对，Outdoor 的原有 201 条成功全部保留，新增 1 条。变化来自中距离任务 `20260212163520/traj_6`。两个版本都在第 30 步停止并到达目标，v37 记录 3 次路径碰撞，v105 记录 0 次。Outdoor 要求少于 3 次，因此只有后者计为成功。Indoor 和 POIBench 的成功任务集合均与 v37 相同，POI 的 SPL 从 93.76% 变为 93.74%。这些是单次全量运行的观测值。

PointBench 使用局部目标位置、观测与在线建图。POIBench 向本地 CoCo 适配器提供入口坐标，表中仅使用名称和三视 RGB 的方法还需定位入口，任务信息量不同。比较策略版本时可按[逐任务表](results/abotn_v105_tasks.csv)核对相同任务的成功变化和 SPL。

[历史消融](coap_ablations.md#abotn-bench) · [Outdoor 历史错误分析](abotn_outdoor_failure_analysis.md)

## 6. 命令行评测与进度检查

这次全量运行使用 4 张 RTX 4090，主进程记录的用时为 1,631 秒。室内和 POI 额外使用了独立端口并行运行。按协议、场景和任务 ID 归并后，240 条室内记录与 163 条 POI 记录均与独立运行结果逐字节一致，主目录共 628 条。以下命令给出单次启动方式，实际吞吐受显存和场景加载影响。

```bash
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH"

"$EDEN_PY" -m scripts.run_abotn_benchmark --dry-run
"$EDEN_PY" -m scripts.run_abotn_benchmark --gpus 0,1,2,3 --workers-per-gpu 2
"$EDEN_PY" -m scripts.run_abotn_benchmark --progress
```

省略 `--gpus` 时自动使用所有可见 GPU。每个进程独占一个渲染端口。大场景显存紧张时可用 `--workers-per-gpu 1`，多组并行运行时用 `--render-port-base` 和 `--output` 隔离端口与目录。默认全量结果在 `.eden/results/abotn_bench/coap_v105_full/`。

- `--progress` 只读检查当前输出目录的任务与场景完成数，可在另一个终端执行。它按标注路径、任务 ID、终止状态和指标记录核对，未完成任务不参与计分。
- `--split outdoor`、`--split indoor` 或 `--split poi` 单独运行一个分集。调试命令加 `--smoke`，每个所选分集运行一条，默认输出至独立目录。
- 重跑同一命令可续测。启动器核验 `protocol.json`，跳过已完整写入的任务，保留失败结果。结束后读取 `summary.json` 与各分集的 `paper_comparison.json`。
- 其他基线可先用 `bash scripts/abotn_ctl.sh start render` 启动渲染，再运行 `"$EDEN_PY" -m abotn_bench.eval_runner --split outdoor --method socialnav --device cuda:0`。
