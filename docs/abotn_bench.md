# ABotN-Bench 3DGS 基准集成、交互式网页测评台与论文闭环对齐报告

本项目在 `AL_Walker` 工作空间中集成了 **ABotN-Bench**（`amap-cvlab/ABot-Navigation` 的 `ABotN-Bench` 分支，对应论文 ABot-N1，arXiv:2607.10383）。网页测评台（`http://127.0.0.1:8792/`）覆盖 38 个 3DGS 场景与 628 条任务，包括 PointBench Outdoor 225 条、Indoor 240 条及 POIBench 163 条。三个分集与 CityNav 共用 **[CoaP v36](coap_architecture.md)** 决策核心，v36 定义 32 项 AST 沙箱技能，默认以 0 次 VLM 调用运行。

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
   - 自动扫描 `.eden/results/abotn_bench/` 中的全量评测结果，与 **ABot-N1 论文 Table 3 / Table 4 / Table 5** 逐项对照并高亮偏差 `ΔSR`；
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
4. **CoaP v36（0 VLM / 100% 零真值 / 零训练，32 项 AST 种子技能）**（`nav_cap/perception/online_semantic_map.py`、`nav_cap/skills/seed_skills.py`、`abotn_bench/agents/coap_agent.py`）：
   - 严格 **100% 零真值、零训练、0 额外大模型**：绝不读取 `occ_map` / `height_map` / `gt_path`，仅使用机载 3DGS 三视图 RGB + 像素对齐米制 Depth + 里程计与目标点，以**同一套统一架构**同时服务 PointBench Outdoor、PointBench Indoor 与 POIBench：
     1. **室外街景与路口六项通用算法机制（Native `640×720` Mapillary Vistas 65 类语义 + `0.25m` 在线地图）**：
        - **白漆门控近距贝叶斯语义覆写 + BEV 白漆斑马线校验**：将高对比度中性白漆投影至 BEV（`zebra_paint_votes`）并做 `1.0m` 膨胀以无损桥接 `0.45m` 条纹间沥青缝；近距（`<7.5m`）实测 `SEM_ROAD` 仅在无白漆支撑区域衰减远距残留的 `crosswalk_votes`，同时彻底解耦 `crosswalk_votes` 与 `walk_votes`、对近距无漆外溢边缘施加额外代价惩罚；
        - **真实城市行人优先级层级（`Sidewalk 1.00 < Crosswalk 1.40 < Unobs 3.55 << Road 11.5–22.0`）**：优先保持在连续安全人行道上，仅在确需过街时使用斑马线；
        - **边缘主导中轴碗 + 内部非对称路口中心排斥**：保留双侧 `2.05` 强边缘排斥防止压线越界，同时在 `rd_dist_m >= 1.10m` 的斑马线安全内部叠加基于 `10m×10m` 局域车道密度的路口中心排斥（`0.55 * road_area_dens`），自动偏向更安全的外侧/人行道侧；
        - **正交对齐精确路口箱外推（`bridge_u | bridge_v | (ext_u & ext_v)`）**：由最长斑马线连通域拟合街道主轴旋转至 `(u, v)` 帧，仅补全同轴内部空隙与双向车道交集路口箱，补足远半侧未观测路口且绝不误涂直行路段人行道；
        - **纯 `PED → HAZ` 有向边跃迁二极管（`+16.0`）+ 路口豁免路缘软势垒（`5.80`）**：仅对已验证行人面跨越至危险面施加单向跃迁惩罚（回返行人面与院内通道均为 `0.0`）；
        - **曲率感知转角致密执行 + 确认循环拓扑脱困**：内置 **`CrosswalkCornerAlignmentSkill`（prio=31）** 与 **`AntiLoopTopologicalSkill`（prio=33）**，转弯弯角 `>24°` 自动加密步长至 `0.52m` 并启用语义防切角弦截断，确认多次空间复访循环自动触发拓扑脱困；
     2. **室内窄门解封在线 A\* 与实时窄光束 LiDAR 护盾**：`r_hard=0.18m` + 强居中软代价 `w_wall=11.0` + 未观测空洞惩罚（`1.42`）+ `detour > 2.05` 自动降级（`0.12m / 0.09m`），并在 `SHARP_ASTAR_PIVOT` 与 `FAN_CHORD_SHIELD` 引入窄光束（`±4.5°`）瞬时 LiDAR 校验，根除局部穿墙碰撞；
     3. **32 项 AST 种子技能**，包括 24 项 CityNav 基础技能和 8 项在线建图与路口、室内拓扑技能。 [v36 技能清单](coap_architecture.md#54-v36-在线建图与拓扑技能)

---

## 4. 全量闭环评测与原论文指标对齐结果

**CoaP v36 统一架构的全量闭环成绩**由 ABotN 官方评测器计算。三个分集共 628 条任务，各分集的现役汇总位于 `.eden/results/abotn_bench/{outdoor,indoor,poi}/coap/paper_comparison.json`，Web Studio 从这些结果读取版本与指标。

下表为 v36 默认策略配置合入本轮导航优化前的官方评测存档。 [当前统一配置](../configs/nav_cap_default.yaml)

| 基准分集 | 全量任务 | CoaP v36 SR / SPL | 细分表现 | 论文参考 |
| --- | ---: | ---: | --- | --- |
| PointBench Outdoor | 225 | **88.89% / 85.33%**（200/225） | Short 97.33% / 95.70%，Medium 89.33%，Long 80.00%，原始到达率 97.78% | SR 高于 ABot-N0（76.9%）11.99 个百分点。Short 的 SR / SPL 高于 ABot-N1（96.0% / 95.6%）。 |
| PointBench Indoor | 240 | **89.17% / 75.28%**（214/240） | Easy 90.00%，Hard 88.33%，95.0% 零碰撞 | SR 接近 ABot-N0（89.6%），相差 0.43 个百分点。 |
| POIBench | 163 | **96.32% / 93.79%**（157/163） | 5/163 个任务发生碰撞（3.1%） | SR / SPL 分别高于 ABot-N1（77.3% / 72.6%）19.02 / 21.19 个百分点。CoaP 使用入口坐标，ABot-N1 使用 POI 名称与三视 RGB。 |

### 4.1 ABotN-PointBench Outdoor（全量 225 任务，对应论文 Table 3，`SR<3col` / `SPL`）

| 方法 | 类型 / 说明 | 复现 `SR<3col` (%) | 复现 `SPL` (%) | 复现 L / M / H (%) | 论文 Table 3 `SR` / `SPL` (%) | 备注 / `ΔSR` |
| :--- | :--- | ---: | ---: | :---: | :---: | :--- |
| **CoaP v36** | **0.25 m 在线语义 A\*，0 VLM / 0 GT / 0 训练** | **88.89** | **85.33** | **97.3 / 89.3 / 80.0** | — | **`200/225`**，`cross1` `93.3%`、`cross3` `73.3%`、`cross2` `66.7%` |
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
| **CoaP v36** | **3DGS RGB-D + 窄门在线 A\*，0 VLM / 0 GT / 0 训练** | **89.17** | **75.28** | **90.0 / 88.3** | — | **`214/240`**，95.0% 零碰撞 |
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
| **CoaP v36** | **3DGS RGB-D + 0.25 m 语义 A\* + 入口坐标，0 VLM / 0 训练** | **96.32** | **93.79** | — | **`157/163`**，5/163 个任务记录碰撞（3.1%） |
| **CityWalker** | 坐标条件（`target_position` 参考上限） | 97.55 | 93.89 | — | 使用 `PoiGoalObservation` 入口相对坐标 |
| *DirectGoal（几何对照）* | 直线朝向入口坐标（无避障） | 95.71 | 95.17 | — | 7/163 次碰撞 |
| **SocialNav** | 坐标条件（`target_position` 参考上限） | 89.57 | 75.08 | — | 17/163 次碰撞 |
| **ViNT** | 单张 3DGS POI 入口目标图（无坐标） | 53.37 | 43.82 | 19.0 / 18.2 | 同域 3DGS 目标图 + `PoiGoalEvaluator` 2m 自动到达判定 |
| *ABot-N1（论文参考）* | 仅 POI 名称 + 三视 RGB（无坐标） | — | — | 77.3 / 72.6 | 闭源多任务模型 |

---

## 5. 论文对齐与单一统一架构核心结论

1. **原生点目标基线与原论文高度一致**：
   - **SocialNav Outdoor**：复现 `70.22%` vs 论文 `72.0%`（**`Δ = -1.78%`**），Medium 档完全吻合（`64.0% vs 64.0%`）、Long 档仅差 `-1.4%`（`57.3% vs 58.7%`）；
   - **CityWalker Indoor**：复现 `19.58% / 19.53%` vs 论文 `21.7% / 21.6%`（**`Δ = -2.12%`**），Easy/Hard 均在 ±2.5% 内。
2. **CoaP v36 全量闭环成绩**
   - **PointBench Outdoor（最高优先级主指标）**完成 200/225 个任务，SR / SPL 为 **88.89% / 85.33%**。SR 高于 ABot-N0（76.9%）11.99 个百分点。Short 的 SR / SPL 为 97.33% / 95.70%，高于 ABot-N1 的 96.0% / 95.6%。Medium 和 Long 的 SR 分别为 89.33% 和 80.00%，原始到达率为 97.78%。5 个场景达到 100% SR，`cross1`、`cross3`、`cross2` 分别为 93.33%、73.33%、66.67%。
   - **PointBench Indoor** 完成 214/240 个任务，SR / SPL 为 **89.17% / 75.28%**。Easy 和 Hard 的 SR 分别为 90.00% 和 88.33%，95.0% 的任务零碰撞。
   - **POIBench** 在入口坐标条件下完成 157/163 个任务，SR / SPL 为 **96.32% / 93.79%**。5 个任务发生碰撞（3.1%）。
   - **Outdoor 失败根因拆解与算法突破详录**：详见 [ABotN-PointBench Outdoor 失败问题深度分析与 CoaP v36 突破报告](abotn_outdoor_failure_analysis.md)。

历史消融中，CoaP v20 的 POIBench 成绩为 `98.77% SR / 96.46% SPL`，v19 + Qwen2.5-VL-7B 的 PointBench Indoor 成绩为 `90.83% SR / 76.58% SPL`。对应归档目录为 `.eden/results/abotn_bench_archive/poi_coap_v20/` 与 `.eden/results/abotn_bench_archive/indoor_coap_v19_vlm/`。

---

## 6. 常用命令行评测示例

```bash
source tools/eden/env.sh
export PYTHONPATH=".:$CITYNAV_EDEN_ROOT/abotn_bench/ABot-Navigation:$PYTHONPATH"
export NO_PROXY="${NO_PROXY:+$NO_PROXY,}localhost,127.0.0.1,::1"

# 1. 运行单方法官方协议闭环评测（支持 outdoor / indoor / poi）
"$EDEN_PY" -m abotn_bench.eval_runner \
  --split outdoor --method socialnav \
  --device cuda:1 --output-dir .eden/results/abotn_bench/outdoor/socialnav

# 2. 运行 CoaP v36 的 3DGS RGB-D 全量闭环评测
"$EDEN_PY" -m abotn_bench.eval_runner \
  --split indoor --method coap \
  --device cuda:2 --output-dir .eden/results/abotn_bench/indoor/coap

# 3. 运行单元测试与 Web Studio 端到端闭环测试
PYTHONPATH=".:$CITYNAV_EDEN_ROOT/social/python:$CITYNAV_EDEN_ROOT/abotn_bench/ABot-Navigation:$PYTHONPATH" \
  "$EDEN_PY" -m unittest tests/test_abotn_bench.py -v
```
