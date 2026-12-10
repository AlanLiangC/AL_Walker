# CityNav v5 城市社交导航仿真器与评测基准设计（测试集 500 · 总计 2,800）

> 基准版本：`citynav-urban-v5-understanding`（`urban-district-v4` / `citynav-social-v3` / `citynav-extreme-v2`）。CoaP 策略版本为 [v36](coap_architecture.md)。

本版本围绕**真实城市机器人导航训练与验证**的核心目标，重点解决传统导航仿真器“导航折线过度精确、路径过于干净、无视觉盲跟模型也能拿高分”的痛点，系统性重构了引导真实度、静态/动态占道复杂度、布局/风格/规则覆盖度与 **2,000 训练 / 300 验证 / 500 测试** 零泄漏基准集。

---

## 一、核心升级亮点

### 1. Track A / B / C 公平评测协议与手机地图级导航引导（`evalTrack` + `guidanceLevel` + `corridorWidthM`）

针对传统城市导航仿真器两大核心痛点——① 精确折线过分泄露斑马线与绕障细节；② 粗略路线强行拉向机动车道中心轴，导致 `X-NavDP` / `FlowPilot` / `CityWalker` / `DWA` 等点目标（Point-Goal）策略因为忠实朝向车行道内子目标行驶而被无辜判处 `jaywalk`——本版本统一升级为**零真值泄漏、面向真机部署的 Track A / B / C 三轨公平评测协议**：

- **Track A（`track-a` · `waypoint-only` · 主评测与真机默认轨，~49%）**：**合法街角宏观航点（Macro Legal Point-Goal）**。`src/navigation.mjs` 的 `extractLegalMacroWaypoints()` 通过 Douglas-Peucker 简化（`ε = 3.2 m`、直道 `22 m` / 急转弯 `14 m` 采样）生成**100% 位于人行道/合法步行区、严格位于所有机动车道矩形之外**的稀疏街角坐标 `macroWaypoints`（仅施加 `≤ 0.30 m` 真实 RTK 误差且保证不落入车行道）。点目标基线与 CoaP 在各自原生前视范围内直接瞄准下一合法街角，彻底消除车行道中轴陷阱，直接对齐真实室外机器人“地图给出大路口坐标 + 机载传感器自主选道与过街”的部署范式。
- **Track B（`track-b` · `coarse` · 地图条件走廊 + 指令轨，~38%）**：**手机地图 BEV 走廊 + 静态公开底图瓦片 + 街区指令**。提供街区级宽幅 BEV 走廊（`6.5 m`）、自然语言转弯指令（`guidanceHint`）及 `CityNavPhysicalAdapter` 实时渲染的 **零真值 `256×256×3` 公开静态 OSM 风格 BEV 瓦片（`obs.public_map_rgb`）**（仅含静态建筑、道路、人行道、广场、水体、蓝色粗走廊、终点与自车 GPS 箭头，**严格剥离动态行人/车辆、信号相态与临时施工区**），供 VLM / NavHarness / CoaP 等地图条件方法公平消费。
- **Track C（`track-c` · `precise` · 精准参考线社交控车轨，~13%）**：**精准人行道参考线（`1.8 m`）**。剥离宏观寻路歧义，专门隔离评测局部人群礼让、交通规则遵守、占道绕行与运动平滑度。
- **任意场景运行时覆写（`evalTrackOverride`）**：`CityEngine`、`CityNavPhysicalAdapter`、`nav_baselines/runner.py`（`--track auto|track-a|track-b|track-c`）、`scripts/eval_coap_validation.py`（`--track`）及 Web Studio（`#sel-track` 下拉框）均支持对任意 Episode 实时切换三条赛道，实现**同场景同种子 1:1 配对公平消融**。

| 赛道 (`evalTrack`) | 对应引导 (`guidanceLevel`) | 走廊宽度 | 全集占比（验证 / 测试） | 策略输入形态 | 考察核心能力与典型适用方法 |
| --- | :---: | :---: | :---: | --- | --- |
| **Track A (`track-a`)** | `waypoint-only` | `9.0 m` | **49.3%**（137 / 235 集） | 稀疏**合法街角** `macroWaypoints`（22–45 m 间隔，严格在车行道外） | **公平点目标 & 真机部署主赛道**：`X-NavDP`、`FlowPilot`、`CityWalker`、`MBRA`、`S2E-BC`、`DWA`、`ORCA`、`CoaP` 全部同台公平竞技 |
| **Track B (`track-b`)** | `coarse` | `6.5 m` | **37.6%**（106 / 179 集） | 宽幅街区走廊 + `256×256` **零真值公开静态 BEV 图** `public_map_rgb` + 街区自然导航指令 `guidance_hint` + 合法街角点 | **地图条件理解与跨街寻道**：`VLM Waypoints`、`NavHarness`、`NavGPT-3 VLA`、`CoaP`（U 型平底走廊自主选人行道） |
| **Track C (`track-c`)** | `precise` | `1.8 m` | **13.0%**（57 / 86 集） | 贴合人行道与斑马线中心线的精细折线 | **纯社交礼让与交规控制对照组**：剥离寻路误差，聚焦人群协商、红绿灯/停牌合规与低 Jerk 平滑控制 |

### 2. 真实杂乱的城市路径（静动态复合占道）

- **人行道局部静态占道微障碍（`src/urban-design.mjs` 第 8 层）**：
  - 打破此前人行道中线 1.55 m 内“一尘不染”的理想假设，在长度 `≥ 15.5 m`、距路口与斑马线 `≥ 5.0 m` 的人行道直道单侧，布置真实城市占道物：反光施工锥桶组（`cone`）、外摆餐桌伞（`cafe_table`）、垃圾桶（`bin`）、花箱（`planter`）、共享单车停放架（`bike_rack`）与配电箱（`utility_box`）；
  - 严格校验另一侧保留 **`≥ 1.65 m` 连续无遮挡净宽**，确保 Go2（宽 0.92 m）与 B2（宽 1.20 m）均可合法顺畅绕行，绝不制造死锁，但盲目沿中线直行的无感知模型会直接碰撞；
  - 所有占道物均同步进入 **UE5 3D PBR 渲染、UE5 像素对齐米制 Depth（`144×256`）、2D LiDAR 与物理碰撞**。
- **动态障碍全难度覆盖（`src/urban-traffic.mjs` + `src/social-encounters.mjs`）**：
  - 新增 **4 种高认知复杂度社交/语义场景**（共 **22 种**）：`social-jaywalk-trap`（粗略引导寻斑马线）、`social-sidewalk-detour`（占道窄缝动态会车绕行）、`social-mixed-rush`（人车+骑行者混行路口协商）、`social-night-glare`（雨夜/雾雪低可见度交谈圈与迎面避让）；
  - 对所有 `medium` / `hard` / `extreme` 非社交任务自动注入沿路动态行人/同行群体（距机器人出生点 `≥ 5.5 m`），彻底消除“空街跑直道”现象。

### 3. 16 类城市布局 × 10 种视觉风格 × 8 种天气域 × 17 项城市规则

- **新增 2 类高复杂真实城市布局**（合计 **16 类**，含 `tools/visual/urban_district.py` 专属 UE5 建筑材质与几何风格）：
  1. **`nightmarket`（夜市与小吃街）**：窄砖石商业街、高密度摊位与外摆餐桌、慢行限速 `0.90 m/s`、雨夜/干夜/蓝调/黄金时刻光影为主、`stop` + `yield` 横道；
  2. **`plaza`（枢纽商业广场）**：大尺度开放广场与共享通道、多向穿行人流、混合 `signal` / `yield` / `stop` 横道、强空间语义理解挑战。
- **新增城市交通合规规则（`src/rules.mjs` / `src/urban-episode.mjs`）**：
  - 在原有 16 项安全与社交规则基础上新增 **`crosswalk-linger`（斑马线内滞停阻挡车流）**：当机器人在横道内速度 `< 0.16 m/s` 滞停超过 `4.5 s` 且信号已切红灯或有来车逼近时触发违规扣分。
- **全场景同步 RGB-D**：不仅 CARLA 原生街区（`city-native`），UE5 合成街区（`city-ue`）现也通过 `CityNavUE.cpp` 的 `SCS_SceneDepth` 渲染通道原生输出像素对齐 `144×256` 米制深度图，`X-NavDP` 与 CoaP 3D 感知在原生与合成街区全面通用。

---

## 二、2,800-Episode 零泄漏基准集分布（测试集 500，`benchmark/episodes.json`）

严格按物理地理街区划分 `train` / `validation` / `test`（**场景交集严格为 `0`**，且三个子集均同时包含 CARLA 原生写实街区与 UE5 合成街区，其中原生街区 `native-01..03 → train`、`native-04 → validation`、`native-05..07 → test`）：

| 维度 | `train`（2,000） | `validation`（300） | `test`（500） | 总计（2,800） |
| --- | ---: | ---: | ---: | ---: |
| **原生写实 / 合成街区** | 152 / 1,848 | 49 / 251 | 131 / 369 | **332 / 2,468** |
| **难度（简 / 中 / 难 / 极）** | 204 / 722 / 678 / 396 | 31 / 112 / 112 / 45 | 51 / 187 / 181 / 81 | **286 / 1,021 / 971 / 522** |
| **评测赛道（Track A / B / C）** | 1,009 / 769 / 222 | 137 / 106 / 57 | 235 / 179 / 86 | **1,381 / 1,054 / 365** |
| **占道（清爽 / 适中 / 杂乱）** | 204 / 357 / 1,439 | 31 / 57 / 212 | 51 / 100 / 349 | **286 / 514 / 2,000** |
| **布局家族覆盖数** | 15 类（每类 129–152） | 15 类（每类 17–49） | 16 类（含 `bistro`，每类 14–134） | **16 / 16 全覆盖** |
| **视觉风格 / 天气域覆盖** | 10 风格 / 8 天气 | 10 风格 / 8 天气 | 10 风格 / 8 天气 | **全覆盖** |

---

## 三、Web Studio 分组与筛选交互

Web Studio（`http://127.0.0.1:8790/`）已精简重构任务选择器：
- **主场景分组**仅保留 **训练集 (Train · 2000)**、**验证集 (Validation · 300)**、**测试集 (Test · 500)** 三项；
- 每个分集下内置 **4 个实时细分子筛选下拉框**：
  1. **布局 / 后端**（原生写实 CARLA / 合成街区 UE5 / 16 类城市布局家族）
  2. **难度 / 引导**（简单 / 中等 / 困难 / 极限 / 精准路线 / 粗略导航 / 稀疏意图）
  3. **风格 / 天气**（10 种光照与天气外观）
  4. **规则 / 任务**（信控红绿灯 / 停牌 / 学区护导 / 无灯让行 / 施工禁行 / 装卸禁区 / 非机动车道 / 社交交互 / 粗略寻道 / 稀疏理解）
- **公平评测协议实时切换器（`#sel-track`）**：支持一键覆写当前加载任务的赛道模式（`自动 / Track A 合法宏观航点 / Track B 地图BEV走廊+指令 / Track C 精准参考线社交控制`），并在主 BEV 与右下角街区导航小地图上分别渲染对应视觉语义（Track A 发光编号合法街角 Pin `W1..Wn→G` 与淡虚弦线，无误导中轨；Track B 纯宽幅半透明蓝色走廊带，无尖锐中轨；Track C 曲率着色人行道参考线）；
- 主视口 HUD 新增实时赛道与引导徽章（`Track A · 合法宏观航点` / `Track B · 地图BEV走廊` / `Track C · 精准社交控制`）。

重新生成清单命令：

```bash
node tools/benchmark-manifest.mjs benchmark/episodes.json
```

---

## 四、6 维度评测指标体系、Agent-as-Policy 框架与多卡全量评测

- **统一指标与排行榜生成器（[nav_cap/eval/benchmark_metrics.py](../nav_cap/eval/benchmark_metrics.py)）**：统一聚合 CoaP、经典控制、点目标/图像目标/VLA 与 Agent-as-Policy 结果，覆盖 **任务完成效率（SR / SPL / Prog / NE）**、**安全合规（Score / ZCR / 分类碰撞 CR / JWR / SVR / TOR）**、**社交礼仪（PS / NM / GCR / Comfort）**、**运动与抗振荡（Jerk / Rev / YawF / Revisit%）**、**实时延迟与 Token 成本** 及 **Track A/B/C 分层切片**，计算有界 `[0, 100]` 综合指数 `CNI`，自动生成 `benchmark_summary.json`、`leaderboard.md` 与论文级 `leaderboard.tex`。
- **通用本地 vLLM Agent-as-Policy 框架（[nav_baselines/vlm_agent.py](../nav_baselines/vlm_agent.py)）**：支持任意本地开源 VLM/LLM 权重以 **`vlm-agent`**（Set-of-Mark 多模态直控）、**`vlm-skill-agent`**（VLM 高层参数 + CoaP 光滑轨迹簇 1:1 消融）与 **`llm-agent`**（零真值纯文本推理控车）三种范式接入。
- **多卡高效全量评测脚本（[scripts/run_full_benchmark.sh](../scripts/run_full_benchmark.sh)）**：输入 `--gpus N --method M [--vlm-model ...] --split test`，自动按显存与 TP 拓扑切分 Render 与 vLLM GPU、按场景聚类分片减少关卡重载、进程内常驻模型权重并自动产出完整排行榜。详见 [CityNav 导航基线与评测参考](citynav_navigation_baselines.md)。
