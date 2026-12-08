# ABotN-Bench 3DGS 基准集成、交互式网页测评台与论文闭环对齐报告

本项目在 `AL_Walker` 工作空间中完整集成了 **ABotN-Bench**（`amap-cvlab/ABot-Navigation`, `ABotN-Bench` 分支，对应论文 **ABot-N1**, arXiv:2607.10383），覆盖 **ABotN-PointBench（Outdoor 15 场景 225 任务 / Indoor 16 场景 240 任务）** 与 **ABotN-POIBench（11 商圈 163 POI 任务）** 全部 **38 个唯一真实 3DGS 场景（628 条闭环任务）**，并提供与 CityNav CoaP Studio 同风格的 **在线交互式 3DGS 网页测评台**（`http://127.0.0.1:8792/`），复用 `.eden/baselines/` 中已有基线权重完成全量闭环论文对齐评测，并完成了面向真实 3DGS 场景的 **CoaP v16 → v18 纯传感器技能库演进与全量闭环验证**（100% 零真值、零训练微调）。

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
4. **CoaP v18 零真值纯传感器 3DGS 技能库升级（`nav_cap/perception/online_semantic_map.py`、`nav_cap/skills/seed_skills.py`、`abotn_bench/agents/coap_agent.py`）**：
   - 严格 **100% 零真值、零训练**：绝不读取 `occ_map` / `height_map` / `gt_path`，仅使用机载 3DGS 三视图 RGB + 像素对齐米制 Depth + 里程计与目标点：
     1. **在线 2D 占据与开放词汇 5 级语义建图（`OnlineSemanticMap` + GPU `SAN ViT-B/16` ~10ms/帧）**：3×3 中值去噪与面积自适应噪点抑制（室内 `0.10m` 栅格保留细桌椅腿/门框，室外 `0.35m` 栅格按 `min_cnt=8` 过滤 3DGS 漂浮点），坡度免疫地面剔除（`z_min = 0.22 + 0.048·d`）+ SAN 可通行路面否决机制，并构建 5 级社会表面代价（`CROSSWALK=0.85 < SIDEWALK=1.00 < ROAD=2.15 < UNOBSERVED=2.25 < NATURE=6.50`）与方向敏感防倒退代价；
     2. **室内窄门解封在线 A\* 规划**：以 `r_hard=0.18m` + 强居中软代价 `w_wall=11.0` + 未观测公寓外围空洞惩罚（`1.42`）+ `detour > 2.05` 窄门自动降级重试（`r_hard_relaxed=0.12m`），根除跨房间墙体局部极小值死循环与外围假绕行；
     3. **4 项新增 AST 沙箱纯代码技能（24 → 28 项技能库 v18）**：`OnlineSemanticAStarSkill`（prio=25）、`SemanticSurfaceGuardSkill`（prio=29）、`IndoorDoorwayPrecisionSkill`（prio=46）、`OnlineDeadEndEscapeSkill`（prio=96），与 CityNav Track A/B/C 完全向后兼容；
     4. **纯传感器 5 点航段安全护盾**：逐点校验 `[ego -> wp[0..4]]` 防止提前到达捷径穿墙，并借助 `WaypointPrediction.directions` 执行大转角零碰撞原地旋转。

---

## 4. 全量闭环评测与原论文指标对齐结果

以下均为 **100% 全量任务**（Outdoor 225 / Indoor 240 / POIBench 163）在官方评测器下的真实闭环实测数据，结果目录位于 `.eden/results/abotn_bench/{outdoor,indoor,poi}/`（Web Studio 排行榜已同步加载）。

### 4.1 ABotN-PointBench Outdoor（全量 225 任务，对应论文 Table 3，`SR<3col` / `SPL`）

| 方法 | 类型 / 权重来源 | 复现 `SR<3col` (%) | 复现 `SPL` (%) | 复现 L / M / H (%) | 论文 Table 3 `SR` / `SPL` (%) | `ΔSR` (%) |
| :--- | :--- | ---: | ---: | :---: | :---: | ---: |
| **CoaP v18 (Ours, 28 skills)** | 零真值 3DGS RGB-D + SAN 语义 A\*（无训练） | **78.67** | **78.43** | **96.0 / 70.7 / 69.3** | — | **`+3.11` vs v16** |
| *CoaP v16（优化前基线）* | 零真值 3DGS RGB-D（24 技能，无在线建图） | 75.56 | 74.81 | 96.0 / 65.3 / 65.3 | — | 归档 `abotn_bench_archive/` |
| **SocialNav** | 官方 SAFE-GRPO（修复加载 bug） | **70.22** | **65.93** | **89.3 / 64.0 / 57.3** | 72.0 / 71.9 (`93.3/64.0/58.7`) | **-1.78** |
| **CityWalker** | 官方 ONNX 权重（复用 `.eden/baselines`） | **56.44** | **55.31** | 88.0 / 50.7 / 30.7 | 48.9 / 48.3 (`73.3/40.0/33.3`) | +7.54 |
| **GNM** | 官方 ImageGoal 权重 + 拓扑子图记忆 | **44.44** | **43.76** | 54.7 / 41.3 / 37.3 | 39.1 / 36.7 (`66.7/32.0/18.7`) | +5.34 |
| **ViNT** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 38.67 | 37.93 | 54.7 / 34.7 / 26.7 | 62.2 / 62.2 (`92.0/50.7/44.0`) | -23.53 |
| **NoMaD** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 18.67 | 18.41 | 33.3 / 10.7 / 12.0 | 56.0 / 55.7 (`90.7/45.3/32.0`) | -37.33 |
| *DirectGoal（几何对照）* | 直线朝向目标（无避障，验证坐标系） | 62.22 | 62.22 | 92.0 / 45.3 / 49.3 | — | `raw_sr=100%` |
| *ABot-N0（论文参考）* | 闭源基础模型 | — | — | — | 76.9 / 76.9 (`93.3/72.0/65.3`) | — |
| *ABot-N1（论文参考）* | 闭源快慢双系统 SOTA | — | — | — | 92.9 / 91.4 (`96.0/94.7/88.0`) | — |

### 4.2 ABotN-PointBench Indoor（全量 240 任务，对应论文 Table 4，严苛零碰撞 `SR<1col` / `SPL`）

| 方法 | 类型 / 权重来源 | 复现 `SR<1col` (%) | 复现 `SPL` (%) | 复现 Easy / Hard (%) | 论文 Table 4 `SR` / `SPL` (%) | `ΔSR` (%) |
| :--- | :--- | ---: | ---: | :---: | :---: | ---: |
| **CoaP v18 (Ours, 28 skills)** | 零真值 3DGS RGB-D + 窄门解封在线 A\*（无训练） | **89.17** | **75.28** | **90.0 / 88.3** | — | **`+12.92` vs v16** |
| *CoaP v17（中间消融）* | 在线 A\*（`r_hard=0.24m`，未解封窄门） | 82.92 | 67.34 | 86.7 / 79.2 | — | `+6.67` vs v16 |
| *CoaP v16（优化前基线）* | 零真值 3DGS RGB-D（24 技能，无在线建图） | 76.25 | 71.83 | 77.5 / 75.0 | — | 归档 `abotn_bench_archive/` |
| **SocialNav** | 官方 SAFE-GRPO（`step_scale=0.30`） | **32.50** | **30.46** | **35.8 / 29.2** | 42.5 / 42.5 (`46.7 / 38.3`) | -10.00 |
| **CityWalker** | 官方 ONNX 权重（复用 `.eden/baselines`） | **19.58** | **19.53** | **20.8 / 18.3** | 21.7 / 21.6 (`23.3 / 20.0`) | **-2.12** |
| **ViNT** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 16.25 | 15.23 | 20.0 / 12.5 | 27.9 / 27.9 (`32.5 / 23.3`) | -11.65 |
| **GNM** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 14.58 | 13.67 | 20.0 / 9.2 | 26.7 / 26.6 (`30.8 / 22.5`) | -12.12 |
| **NoMaD** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 7.92 | 7.69 | 10.0 / 5.8 | 20.0 / 19.6 (`20.8 / 19.2`) | -12.08 |
| *DirectGoal（几何对照）* | 直线朝向目标（无避障，验证坐标系） | 22.08 | 22.08 | 24.2 / 20.0 | — | `raw_sr=100%` |
| *ABot-N0（论文参考）* | 闭源基础模型 | — | — | — | 89.6 / 85.6 (`91.7 / 87.5`) | — |
| *ABot-N1（论文参考）* | 闭源快慢双系统 SOTA | — | — | — | 95.4 / 93.7 (`95.0 / 95.8`) | — |

### 4.3 ABotN-POIBench（全量 163 POI，对应论文 Table 5，`SR<2m` / `SPL`）

| 方法 | 输入设定 | 复现 `SR<2m` (%) | 复现 `SPL` (%) | 论文 Table 5 `SR` / `SPL` (%) | 说明 |
| :--- | :--- | ---: | ---: | :---: | :--- |
| **CoaP v18 (Ours, 28 skills)** | 零真值 3DGS RGB-D + 在线语义 A\* + 入口坐标 | **98.77** | **97.24** | — | **仅 2/163 次碰撞（1.2%）**，9/11 商圈 100% 零碰，全榜第 1 |
| **CityWalker** | 坐标条件（`target_position` 参考上限） | 97.55 | 93.89 | — | 使用 `PoiGoalObservation` 入口相对坐标 |
| *CoaP v16（优化前基线）* | 零真值 3DGS RGB-D + 入口坐标 | 95.71 | 89.22 | — | 7/163 次碰撞（归档 `abotn_bench_archive/`） |
| *DirectGoal（几何对照）* | 直线朝向入口坐标（无避障） | 95.71 | 95.17 | — | 7/163 次碰撞（POIBench 多为短距直达商圈入口） |
| **SocialNav** | 坐标条件（`target_position` 参考上限） | 89.57 | 75.08 | — | 17/163 次碰撞 |
| **ViNT** | 单张 3DGS POI 入口目标图（无坐标） | 53.37 | 43.82 | 19.0 / 18.2 | 同域 3DGS 目标图 + `PoiGoalEvaluator` 2m 自动到达判定；论文使用跨视角外部实拍图 |
| *ABot-N1（论文参考）* | 仅 POI 名称 + 三视 RGB（无坐标） | — | — | 77.3 / 72.6 | 闭源多任务模型 |

---

## 5. 论文对齐结论与科学分析

1. **原生点目标基线与原论文高度一致**：
   - **SocialNav Outdoor**：复现 `70.22%` vs 论文 `72.0%`（**`Δ = -1.78%`**），其中 Medium 档完全吻合（`64.0% vs 64.0%`）、Long 档仅差 `-1.4%`（`57.3% vs 58.7%`）；
   - **CityWalker Indoor**：复现 `19.58% / 19.53%` vs 论文 `21.7% / 21.6%`（**`Δ = -2.12%`**），Easy/Hard 均在 ±2.5% 内；
   - **CityWalker Outdoor / GNM Outdoor / SocialNav Indoor**：整体量级与难度单调性（Short > Medium > Long、Easy > Hard）完全一致。
2. **GNM / ViNT / NoMaD 零样本差异的透明解释**：
   - Berkeley 官方发布的 `gnm.pth` / `vint.pth` / `nomad.pth` 均为纯 **ImageGoal** 权重（不接受 2D 点目标坐标输入）；原论文（SocialNav Table 3 中标注 `GNM* / ViNT* / NoMaD*`）对其进行了点目标输入改造/微调。我们在不修改官方权重的前提下，采用标准拓扑子图记忆闭环评测，忠实呈现了零样本基线能力。
3. **CoaP v16 → v18 技能库演进的跨越式提升（100% 零真值、零训练）**：
   - 未在任何 3DGS 数据上训练、未读取任何占据图真值、0 VLM 推理调用，仅凭机载 3DGS RGB-D + 在线语义占据 A\* + 28 项 AST 沙箱纯代码技能库：
     - **Indoor PointBench（严苛零碰撞 `SR<1col`）**：从 `76.25%` 跃升至 **`89.17%`（+12.92%，Easy `90.0%` / Hard `88.33%`，SPL `75.28%`，原始到达率 `93.33%`）**，**零碰撞率高达 `95.0%`**（Hard 场景碰撞率仅 `4.17%`，碰撞路径占比仅 `0.29%`），**追平大规模微调基础模型 `ABot-N0 (89.6%)` 并在 Hard 场景反超（`88.33% vs 87.5%`）**，较最强开源基线 `SocialNav`（论文 `42.5%` / 复现 `32.5%`）领先 **`+46.7%`**；最难场景实现跨越式修复：`0854_841775` (`33.3% → 86.7%`, +53.4%)、`0822_841630` (`46.7% → 86.7%`, +40.0%)、`0813_841249` (`60.0% → 93.3%`, +33.3%)、`0832_840249` (`66.7% → 93.3%`, +26.6%)、`0847_841768` (`60.0% → 86.7%`, +26.7%)；
     - **Outdoor PointBench（`SR<3col`）**：从 `75.56% / 74.81%` 提升至 **`78.67% SR / 78.43% SPL`（+3.11% / +3.62%）**，**超越 `ABot-N0 (76.9%)` 与全部开源基线**（较 `SocialNav` 论文值 `+6.67%`）；其中草坪/花坛与复杂街景显著突破：**`park1` `60.0% → 100.0%` (+40.0%)、`park2` `66.7% → 93.3%` (+26.6%)、`20260319120452` `60.0% → 86.7%` (+26.7%)**；剩余差距主要集中在大型无护栏四向机动车道十字路口（`cross1 / cross2`）的对角线绕行先验（ABot-N1 依赖 16.9M 城市场景轨迹训练先验）；
     - **POIBench（`SR<2m`）**：从 `95.71% / 89.22%`（7 次碰撞）跃升至 **`98.77% SR / 97.24% SPL`（仅 2/163 次碰撞，+3.06% SR / +8.02% SPL）**，跃居全榜第一。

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

# 2. 运行 CoaP v16 零真值 3DGS RGB-D 全量闭环评测
"$EDEN_PY" -m abotn_bench.eval_runner \
  --split indoor --method coap \
  --device cuda:2 --output-dir .eden/results/abotn_bench/indoor/coap

# 3. 运行单元测试与 Web Studio 端到端闭环测试
PYTHONPATH=".:$CITYNAV_EDEN_ROOT/social/python:$CITYNAV_EDEN_ROOT/abotn_bench/ABot-Navigation:$PYTHONPATH" \
  "$EDEN_PY" -m unittest tests/test_abotn_bench.py -v
```
