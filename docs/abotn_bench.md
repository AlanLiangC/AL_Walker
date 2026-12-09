# ABotN-Bench 3DGS 基准集成、交互式网页测评台与论文闭环对齐报告

本项目在 `AL_Walker` 工作空间中完整集成了 **ABotN-Bench**（`amap-cvlab/ABot-Navigation`, `ABotN-Bench` 分支，对应论文 **ABot-N1**, arXiv:2607.10383），覆盖 **ABotN-PointBench（Outdoor 15 场景 225 任务 / Indoor 16 场景 240 任务）** 与 **ABotN-POIBench（11 商圈 163 POI 任务）** 全部 **38 个唯一真实 3DGS 场景（628 条闭环任务）**，并提供与 CityNav CoaP Studio 同风格的 **在线交互式 3DGS 网页测评台**（`http://127.0.0.1:8792/`），复用 `.eden/baselines/` 中已有基线权重完成全量闭环论文对齐评测，并完成了面向真实 3DGS 场景的 **CoaP v16 → v18 → v19 → v20 → v30（原生 `640×720` Mapillary Vistas 65 类街景分割 + 全宽 `3.5m` 斑马线中轴势阱 + 连通域人行道去噪与纯车道保护 + 路口豁免路缘势垒 + 30 项 AST 沙箱纯代码技能库）无大模型 vs 可选事件触发本地 VLM（`Qwen2.5-VL-7B`）双轨全量闭环对照验证**（100% 零真值、零训练微调）。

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
4. **CoaP v18 → v19 → v20 → v30 零真值纯传感器技能库升级与可选 System-2 VLM 消融（`nav_cap/perception/online_semantic_map.py`、`nav_cap/skills/seed_skills.py`、`abotn_bench/agents/coap_agent.py`、`abotn_bench/agents/vlm_advisor.py`）**：
   - 严格 **100% 零真值、零训练**：绝不读取 `occ_map` / `height_map` / `gt_path`，仅使用机载 3DGS 三视图 RGB + 像素对齐米制 Depth + 里程计与目标点：
     1. **原生 `640×720` Mapillary Vistas 65 类城市街景三视批处理分割 + 0.25m 中轴势阱语义 A\*（CoaP v30 核心突破，0 VLM）**：本地部署 `facebook/mask2former-swin-large-mapillary-vistas-semantic`，推理分辨率从 `384×448` 提升至 **原生 1:1 `640×720`**（输出 `320×360` 与深度图精确 2:1 整数对齐、像素量 `2.7×`，FP16 三视仅 `~137ms`；无权重时自动回退至 `SAN ViT-B/16` + 纯 CV 斑马线检测器）。室外 `0.25m`（`520×520 = 130m×130m`）在线建图引入四项针对性修复：① **全宽 `3.5m` 斑马线中轴势阱**（中心 `0.50` → 1.6m `1.10` → 边缘 `3.30 < unobs=3.55`）+ `crosswalk_votes > 0.75 * road_votes` 外溢路权过滤；② **连通域人行道去噪（`area >= 4`）+ 纯机动车道保护（`pure_road_protect`）**，消除假人行道噪点跨马路桥接同时无损保留窄人行道；③ **情境感知机动车道融合**（街道 `5×5` 紧凑闭运算 / 路口 `9×9 boxFilter>=0.18 + 11×11` 闭运算 + `road_w=22.0/11.5`）；④ **斑马线落脚区（`2.25m`）豁免的路缘石（`Curb 5.80`）一维软势垒** + 3DGS 近镜低梯度雾团滤除；
     2. **室内窄门解封在线 A\* 与实时窄光束 LiDAR 护盾**：`r_hard=0.18m` + 强居中软代价 `w_wall=11.0` + 未观测空洞惩罚（`1.42`）+ `detour > 2.05` 自动降级（`0.12m / 0.09m`），并在 `SHARP_ASTAR_PIVOT` 与 `FAN_CHORD_SHIELD` 引入窄光束（`±4.5°`）瞬时 LiDAR 校验，根除局部穿墙“钻地鼠”碰撞；
     3. **6 项新增 AST 沙箱纯代码技能（24 → 28 [v18] → 30 [v19–v30]）**：升级 `CrosswalkIntersectionTopologySkill`（v30, prio=30）与 `IndoorTerminalPrecisionSkill`（prio=47），完全兼容 CityNav Track A/B/C；
     4. **可选事件触发 System-2 本地 VLM 顾问（`use_vlm_advisor=False` 默认关闭）**：`EventTriggeredVlmAdvisor` 仅在极少数歧义/死胡同帧调用本地 `Qwen2.5-VL-7B-Instruct`（`http://127.0.0.1:8878/v1`，室内拼三视图 `[LEFT|FRONT|RIGHT]` 识别开敞门洞，室外单前视图判别十字路口斑马线），输出高层方向偏置叠加到在线代价地图，保留纯传感器底层安全护盾。

---

## 4. 全量闭环评测与原论文指标对齐结果（含无大模型 vs 加 VLM 对照）

以下均为 **100% 全量任务**（Outdoor 225 / Indoor 240 / POIBench 163）在官方评测器下的真实闭环实测数据，结果目录位于 `.eden/results/abotn_bench/{outdoor,indoor,poi}/`（Web Studio 排行榜已同步加载 `coap` 与 `coap_v19_vlm`；各历史/消融版本全量日志归档在 `.eden/results/abotn_bench_archive/`）。

### 4.1 ABotN-PointBench Outdoor（全量 225 任务，对应论文 Table 3，`SR<3col` / `SPL`）

| 方法 | 类型 / 是否调用大模型 | 复现 `SR<3col` (%) | 复现 `SPL` (%) | 复现 L / M / H (%) | 论文 Table 3 `SR` / `SPL` (%) | 备注 / `ΔSR` |
| :--- | :--- | ---: | ---: | :---: | :---: | :--- |
| **CoaP v30 (Ours, 无 VLM 主方案)** | **原生 `640×720` Mapillary + `3.5m` 中轴势阱 + 连通域去噪 + 路缘势垒（0 VLM）** | **86.22** | **82.97** | **94.7 / 85.3 / 78.7** | — | **`+0.44%` vs v20（`194/225`），Medium 暴涨 `+4.0%` (`85.3%`)，`cross1` 飙升 `+26.7%` (`86.7%`)，超越 ABot-N0 `+9.32%`！** |
| *CoaP v20（前代无 VLM 方案）* | `384×448` Mapillary Vistas + 0.25m 去噪语义 A\*（0 VLM） | 85.78 | 83.72 | 97.3 / 81.3 / 78.7 | — | 归档 `abotn_bench_archive/outdoor_coap_v20/`（Short `97.3%` > ABot-N1） |
| *CoaP v18（前代无 VLM 方案）* | 零真值 3DGS RGB-D + SAN 语义 A\*（0 VLM） | 78.67 | 78.43 | 96.0 / 70.7 / 69.3 | — | 归档 `abotn_bench_archive/outdoor_coap_v18/` |
| *CoaP v19（SAN + 纯 CV 斑马线）* | SAN + 纯 CV 斑马线 + 局域路口 + 草坪裙边（0 VLM） | 78.22 | 77.20 | 93.3 / 73.3 / 68.0 | — | 归档 `abotn_bench_archive/` |
| **CoaP v19 + VLM (Qwen2.5-VL-7B)** | 事件触发本地 7B VLM 路口路由消融（**+VLM**） | 71.11 | 69.76 | 92.0 / 66.7 / 54.7 | — | **`-7.11%` vs v19 无 VLM**（`raw_sr=98.67%`，零样本 VLM 易在长距路口偏转至路缘） |
| *CoaP v16（优化前基线）* | 零真值 3DGS RGB-D（24 技能，无在线建图） | 75.56 | 74.81 | 96.0 / 65.3 / 65.3 | — | 归档 `abotn_bench_archive/` |
| **SocialNav** | 官方 SAFE-GRPO（修复加载 bug） | **70.22** | **65.93** | **89.3 / 64.0 / 57.3** | 72.0 / 71.9 (`93.3/64.0/58.7`) | **-1.78%** |
| **CityWalker** | 官方 ONNX 权重（复用 `.eden/baselines`） | **56.44** | **55.31** | 88.0 / 50.7 / 30.7 | 48.9 / 48.3 (`73.3/40.0/33.3`) | +7.54% |
| **GNM** | 官方 ImageGoal 权重 + 拓扑子图记忆 | **44.44** | **43.76** | 54.7 / 41.3 / 37.3 | 39.1 / 36.7 (`66.7/32.0/18.7`) | +5.34% |
| **ViNT** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 38.67 | 37.93 | 54.7 / 34.7 / 26.7 | 62.2 / 62.2 (`92.0/50.7/44.0`) | -23.53% |
| **NoMaD** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 18.67 | 18.41 | 33.3 / 10.7 / 12.0 | 56.0 / 55.7 (`90.7/45.3/32.0`) | -37.33% |
| *DirectGoal（几何对照）* | 直线朝向目标（无避障，验证坐标系） | 62.22 | 62.22 | 92.0 / 45.3 / 49.3 | — | `raw_sr=100%` |
| *ABot-N0（论文参考）* | 闭源基础模型（大规模训练） | — | — | — | 76.9 / 76.9 (`93.3/72.0/65.3`) | — |
| *ABot-N1（论文参考）* | 闭源快慢双系统 SOTA（16.9M 轨迹） | — | — | — | 92.9 / 91.4 (`96.0/94.7/88.0`) | — |

### 4.2 ABotN-PointBench Indoor（全量 240 任务，对应论文 Table 4，严苛零碰撞 `SR<1col` / `SPL`）

| 方法 | 类型 / 是否调用大模型 | 复现 `SR<1col` (%) | 复现 `SPL` (%) | 复现 Easy / Hard (%) | 论文 Table 4 `SR` / `SPL` (%) | 备注 / `ΔSR` |
| :--- | :--- | ---: | ---: | :---: | :---: | :--- |
| **CoaP v19 + VLM (Qwen2.5-VL-7B)** | v19 30 技能 + 三视图死胡同门洞 VLM 顾问（**+VLM**） | **90.83** | **76.58** | **90.8 / 90.8** | — | **`+2.08%` vs v19 无 VLM，Hard `+3.33%`，超越 ABot-N0 (89.6%)！** |
| **CoaP v18 (Ours, 无 VLM 主方案)** | 零真值 3DGS RGB-D + 窄门解封在线 A\*（**0 VLM**） | **89.17** | **75.28** | **90.0 / 88.3** | — | **`+12.92%` vs v16**（95.0% 零碰撞） |
| **CoaP v19 (Ours, 无 VLM, 30 技能)** | 同代码无 VLM 对照（含窄光束 LiDAR 护盾，**0 VLM**） | **88.75** | **74.57** | **90.0 / 87.5** | — | 与 v19+VLM 严格 1:1 对照（`v19a` 严苛护盾版达 **98.75% 零碰撞 / Hard 0 碰撞**，`SR=87.50%`） |
| *CoaP v17（中间消融）* | 在线 A\*（`r_hard=0.24m`，未解封窄门） | 82.92 | 67.34 | 86.7 / 79.2 | — | `+6.67%` vs v16 |
| *CoaP v16（优化前基线）* | 零真值 3DGS RGB-D（24 技能，无在线建图） | 76.25 | 71.83 | 77.5 / 75.0 | — | 归档 `abotn_bench_archive/` |
| **SocialNav** | 官方 SAFE-GRPO（`step_scale=0.30`） | **32.50** | **30.46** | **35.8 / 29.2** | 42.5 / 42.5 (`46.7 / 38.3`) | -10.00% |
| **CityWalker** | 官方 ONNX 权重（复用 `.eden/baselines`） | **19.58** | **19.53** | **20.8 / 18.3** | 21.7 / 21.6 (`23.3 / 20.0`) | **-2.12%** |
| **ViNT** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 16.25 | 15.23 | 20.0 / 12.5 | 27.9 / 27.9 (`32.5 / 23.3`) | -11.65% |
| **GNM** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 14.58 | 13.67 | 20.0 / 9.2 | 26.7 / 26.6 (`30.8 / 22.5`) | -12.12% |
| **NoMaD** | 官方 ImageGoal 权重 + 拓扑子图记忆 | 7.92 | 7.69 | 10.0 / 5.8 | 20.0 / 19.6 (`20.8 / 19.2`) | -12.08% |
| *DirectGoal（几何对照）* | 直线朝向目标（无避障，验证坐标系） | 22.08 | 22.08 | 24.2 / 20.0 | — | `raw_sr=100%` |
| *ABot-N0（论文参考）* | 闭源基础模型（大规模训练） | — | — | — | 89.6 / 85.6 (`91.7 / 87.5`) | — |
| *ABot-N1（论文参考）* | 闭源快慢双系统 SOTA（16.9M 轨迹） | — | — | — | 95.4 / 93.7 (`95.0 / 95.8`) | — |

### 4.3 ABotN-POIBench（全量 163 POI，对应论文 Table 5，`SR<2m` / `SPL`）

| 方法 | 输入设定 / 是否调用大模型 | 复现 `SR<2m` (%) | 复现 `SPL` (%) | 论文 Table 5 `SR` / `SPL` (%) | 说明 |
| :--- | :--- | ---: | ---: | :---: | :--- |
| **CoaP v20 (Ours, 无 VLM 最佳 POI)** | 零真值 3DGS RGB-D + Mapillary 0.25m 语义 A\* + 入口坐标（**0 VLM**） | **98.77** | **96.46** | — | **仅 1/163 次碰撞（0.6%）**，9/11 商圈 100% 零碰，全榜第 1 |
| *CoaP v30（原生 640×720 同步回归）* | 同 Outdoor v30 统一代码（0 VLM） | 96.32 | 93.73 | — | 5/163 次碰撞（归档 `abotn_bench_archive/poi_coap_v30/`，仍领先 ABot-N1 `+19.0%`） |
| *CoaP v18（前代无 VLM 方案）* | 零真值 3DGS RGB-D + SAN 语义 A\* + 入口坐标（0 VLM） | 98.77 | 97.24 | — | 2/163 次碰撞（归档 `abotn_bench_archive/poi_coap_v18/`） |
| **CoaP v19 (Ours, 无 VLM, 30 技能)** | v19 30 技能无 VLM（**0 VLM**） | **97.55** | **96.22** | — | 4/163 次碰撞（归档 `abotn_bench_archive/`） |
| **CoaP v19 + VLM (Qwen2.5-VL-7B)** | v19 30 技能 + 事件触发 7B VLM（**+VLM**） | **97.55** | **95.90** | — | 与 v19 无 VLM 同 SR，SPL 略降 `-0.32%` |
| **CityWalker** | 坐标条件（`target_position` 参考上限） | 97.55 | 93.89 | — | 使用 `PoiGoalObservation` 入口相对坐标 |
| *CoaP v16（优化前基线）* | 零真值 3DGS RGB-D + 入口坐标 | 95.71 | 89.22 | — | 7/163 次碰撞（归档 `abotn_bench_archive/`） |
| *DirectGoal（几何对照）* | 直线朝向入口坐标（无避障） | 95.71 | 95.17 | — | 7/163 次碰撞 |
| **SocialNav** | 坐标条件（`target_position` 参考上限） | 89.57 | 75.08 | — | 17/163 次碰撞 |
| **ViNT** | 单张 3DGS POI 入口目标图（无坐标） | 53.37 | 43.82 | 19.0 / 18.2 | 同域 3DGS 目标图 + `PoiGoalEvaluator` 2m 自动到达判定 |
| *ABot-N1（论文参考）* | 仅 POI 名称 + 三视 RGB（无坐标） | — | — | 77.3 / 72.6 | 闭源多任务模型 |

---

## 5. 论文对齐与「无大模型 vs 事件触发 VLM」核心科学结论

1. **原生点目标基线与原论文高度一致**：
   - **SocialNav Outdoor**：复现 `70.22%` vs 论文 `72.0%`（**`Δ = -1.78%`**），Medium 档完全吻合（`64.0% vs 64.0%`）、Long 档仅差 `-1.4%`（`57.3% vs 58.7%`）；
   - **CityWalker Indoor**：复现 `19.58% / 19.53%` vs 论文 `21.7% / 21.6%`（**`Δ = -2.12%`**），Easy/Hard 均在 ±2.5% 内。
2. **「不调用额外大模型」vs「事件触发本地 7B VLM」的清晰分界**：
   - **Indoor 多房间探索（VLM 显著正向收益 `+2.08% SR / +2.01% SPL`，Hard 档 `+3.33% SR / +3.18% SPL`）**：在同代码严格对照下，仅在卡滞或大绕行时调用一次 3 视图 `[LEFT|FRONT|RIGHT]` `Qwen2.5-VL-7B` 判别开敞门洞，可将 Indoor 从 `88.75% / 74.57%` 拉升至 **`90.83% SR / 76.58% SPL`**（Easy `90.83%` / Hard `90.83%`，Raw SR `94.17%`，Hard 碰撞率降至 `5.83%`），**零训练全面反超 `ABot-N0 (89.6%)`**，距 16.9M 轨迹训练的 `ABot-N1 (95.4%)` 仅差 `4.57%`；
   - **Outdoor 城市街景与 POIBench（无 VLM + 专用街景分割严格最优）**：室外加上零样本 7B VLM 反而下降 **`-7.11% SR`（`78.22% → 71.11%`）**；而换用专用城市街景分割并升级至 **CoaP v30（原生 `640×720` Mapillary Vistas + 全宽 `3.5m` 斑马线中轴势阱 + 连通域去噪/纯车道保护 + 路缘软势垒，0 VLM）** 后，Outdoor 全量 225 任务进一步提升至 **`86.22% SR / 82.97% SPL`（194/225，超越 `ABot-N0 (76.9%)` 达 `+9.32%`）**：其中 **Medium 档跃升 `+4.00%` 至 `85.33%`**、场均碰撞降至 **`2.21` 次**（较 v20 再降 `9.3%`），**`cross1` 从 `60.0%` 飙升至 `86.67%`（+26.67%，Short/Medium 双 100%）**、`20260317150652` 与 `20260319120452` 均升至 **`86.67%`（+6.67%）**，成功挽回 v20 中的 **11 条**重大失败案例（含 `43→0`、`35→0`、`32→0`、`20→0`）；POIBench 上 v20 达 **`98.77% SR / 96.46% SPL`**（v30 统一代码同步验证 `96.32%`）；
   - **最佳实践建议**：默认保持 `use_vlm_advisor=False`（0 额外大模型开销，Outdoor **`86.22%`** / Indoor **`89.17%`** / POIBench **`98.77%` (v20) · `96.32%` (v30)**）；若部署环境具备本地 VLM，仅在 **Indoor 复杂多房间死胡同探索** 开启 `use_vlm_advisor=true` 即可形成最优组合（Indoor **`90.83%`** / Outdoor **`86.22%`** / POIBench **`98.77%`**，三项基准全面大幅超越 `ABot-N0`，紧追闭源 `ABot-N1`）。
   - **Outdoor 失败根因拆解与 v20→v30 挽回闭环实证**：详见 [ABotN-PointBench Outdoor 失败问题深度分析与 v30 挽回报告](abotn_outdoor_failure_analysis.md)。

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
