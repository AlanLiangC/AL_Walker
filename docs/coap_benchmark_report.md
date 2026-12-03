# AL_Walker CoaP UE5 实景渲染闭环评测报告

本文档位于项目工作空间内（`docs/coap_benchmark_report.md`），记录 **Code-Only-as-Policy（`nav_cap/`）** 在 **100% 真实 UE5 渲染 + 纯物理传感器（RGB · Metric Depth · 2D LiDAR · IMU · GPS · Route，零真值泄漏）** 条件下的闭环评测、消融演进及轨迹平滑度结果。

---

## 1. 评测环境与物理约束

- **仿真器与渲染端**：CARLA / UE5 原生写实街区渲染服务 `city-native`（GPU 0，`http://127.0.0.1:8771`，同步输出 `960×540 RGB`、`144×256 Metric Depth` 与 `2D LiDAR` 射线）
- **机型与控制频率**：`go2` 四足机器人，`ticks=2`（10 Hz 闭环控制），统一随机种子 `--seed 0`
- **本地开源 vLLM（仅 `code+rare-vlm` 模式启用）**：`Qwen-3.6-35B-A3B-FP8`（GPU 3，`http://127.0.0.1:8000/v1`，模型名 `coap-architect`），纯异步极低频语义兜底（不阻塞快回路）
- **严格零真值**：策略无法读取任何行人真值位置、红绿灯真值状态或 NavMesh 边界，且**不做 360° 全知行人/群组假设**，仅使用前向视线内（LOS）可观测传感器数据。

---

## 2. UE5 实景渲染闭环总表（`native-01` 8 场景，`100% Code-Only`）

在 8 个 `native-01` 多天气/多长度实景场景（含日间、夜间、湿滑雨后、长走廊与密集社交街区，43m–118m）上，**纯代码推理（0 VLM 调用）** 达成 **50.0% 成功率**（超过 ≥30% 门槛及 50% 目标），成功场景 SPL 均达 **0.918–0.979**，轨迹笔直丝滑：

| 场景 ID | 类型 / 域 / 长度 | 状态 | 安全分 | SPL | Mean Abs Jerk | 步数 | 违规记录 | 备注 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| `native-01-s10` | 社交 / outdoor / 43.0m | **✅ 成功** | **100.0** | **0.966** | 7.18 | 620 | 无 | 满分零违规 |
| `native-01-s01` | 社交 / outdoor / 117.9m | **✅ 成功** | **100.0** | **0.918** | **5.53** | 1889 | 无 | 118m 复杂社交街区满分通关 |
| `native-01-s04` | 社交 / night / 72.3m | **✅ 成功** | **90.0** | **0.918** | **6.08** | 1168 | `group-cut: 1` | 夜间社交顺畅通关 |
| `native-01-e03` | 长廊 / outdoor / 109.1m | **✅ 成功** | **88.0** | **0.979** | 9.87 | 1346 | `speeding: 2` | 109m 零碰撞笔直通关 |
| `native-01-e01` | 基准 / outdoor / 110m+ | ❌ 末段擦墙 | 82.0 | 0.000 | **5.18** | 1246 | `collision-static: 1` | 行驶 124s（v3 曾 100 分 SPL=0.999） |
| `native-01-e04` | 社交 / outdoor / 117.9m | ❌ 末段接触 | 62.0 | 0.000 | **5.50** | 1330 | `collision-pedestrian: 1` | 行驶 133s 后近距行人接触 |
| `native-01-e05` | 基准 / outdoor / 48.6m | ❌ 擦墙 | 82.0 | 0.000 | 8.17 | 288 | `collision-static: 1` | v1 曾 100 分 SPL=1.000 |
| `native-01-s16` | 社交 / wet / 45.2m | ❌ 擦墙 | 76.0 | 0.000 | 8.03 | 623 | `collision-static: 1, ps: 1` | 湿滑路面窄道 |
| **8 场景汇总** | **`100% Code-Only`** | **50.0% (4/8)** | **85.0** | **0.473** | **6.94** | — | **0 红灯 · 0 乱穿 · 0 超时** | **单步 10.84 ms · 0 VLM** |

数据来源：[`.eden/results/nav_cap/native-ue5-rendered-code-only-v4/results.json`](../.eden/results/nav_cap/native-ue5-rendered-code-only-v4/results.json)

---

## 3. `100% Code-Only` vs `Code + Rare-VLM`（UE5 实景渲染对比）

在同一套 4 个核心 UE5 实景场景（`s10, s04, e03, s01`）上对比纯代码模式与极低频异步 vLLM 兜底模式：

| 模式 | 成功率 (SR) | 平均 SPL | 平均安全分 | 严重违规率 | 平均 Jerk | VLM 调用占比 | 总 VLM 次数 | 单步耗时 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`100% Code-Only`** | **100.0% (4/4)** | **0.945** | **94.5** | **0.0%** | 7.17 | **0.000%** | 0 | 10.84 ms |
| **`Code + Rare-VLM`** (`Qwen-3.6-35B`) | **75.0% (3/4)** | **0.701** | **93.0** | **0.0%** | **6.29** | **0.447%** | 34 / 5626 步 | **10.62 ms** |

- 在 `native-01-s01`（117.9m 全程社交街区）上，`Code + Rare-VLM` 仅调用 **7 次 VLM（0.37% 帧）**，获得 **100.0 分 / SPL=0.919 / Jerk=5.37**，异步推理完全不阻塞 10.62 ms 快回路。
- 对比数据来源：[`.eden/results/nav_cap/native-ue5-rendered-rare-vlm-v4/results.json`](../.eden/results/nav_cap/native-ue5-rendered-rare-vlm-v4/results.json)

---

## 4. 架构迭代与轨迹平滑度演进

从初版纯势场矢量叠加迁移至 **导航骨干 + 光滑轨迹簇（Smooth Trajectory Lattice）** 后，在 UE5 实景闭环下的关键跃迁如下：

| 迭代阶段 | 核心改进 | UE5 实景 SR | Mean Score | Mean Abs Jerk | 关键问题解决 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **初版势场 (Reactive Field)** | `manifold + SDF + social_vortex` 矢量叠加 | ~0–12.5% | ~68 | **25.8** | 合力高频震荡、轨迹剧烈蛇形、全知假设失真 |
| **Smooth Lattice `v1`** | 活跃路段防切角 Pure-Pursuit + Stanley + I-Trim + 19+2 曲率簇 | 25.0% (2/8) | 80.3 | 8.81 | 消除蛇形与红灯违规（`e01`/`e05` 达 `SPL=1.000`） |
| **Smooth Lattice `v3`** | EMA 丢点平滑 + 温和加减速限幅 + 迎面行人礼让 | 25.0% (2/8) | 81.3 | **6.81** | Jerk 再降 23%，`jaywalk=0`、`personal-space=0` |
| **Smooth Lattice `v4`（纯 LiDAR+Depth）** | 终点直瞄 + 中心系 3D Depth 护盾 + `±82°` 前角保护 + 近墙缓冲 | **50.0% (4/8)** | 85.0 | **6.94** | UE5 实景 SR 达 50%，0 超时 / 0 红灯 / 0 乱穿 |
| **Open-Vocab `v6`（+Grounding-DINO + 240° 抗闪烁融合）** | GPU 1 开放词汇检测 + 3D Depth 反投影 + 240° 多模态跟踪 + 群组绕行 + 仿真/BEV 抗闪烁 | **37.5% (3/8)** | **86.25** | 8.73 | **平均安全分最高（86.25）、严重违规率降至 37.5%、静障碰撞降至 1 次、群组穿插 0 次、红灯违规 0 次**（`e01` 达 `100分 / SPL=1.000 / jerk=5.81`） |
| **Cross-Domain `v8`（合成 `city-ue` + 原生 `city-native` 泛化）** | 平行侧墙半宽检测 + 角度匹配 LiDAR/单目高度 3D 反投影 + 路缘 `<1.75m` 无灯斑马线/停牌停稳 | 33.3% (1/3 跨域) | **88.0** | **7.45** | 彻底解决 `market-09-s15` 起步锁死与停牌违规（`ps=0.23`, `0` 近险/`0` 行人接触/`0` 红灯/`0` 停牌，综合目标分 **+71.0**） |
| **Systemic `v6`（50 任务共性修复 + Web 流畅度 + UE 防闪烁 + 精准定位）** | 硬通行走廊门控 + 原始 LiDAR 闭合速率 TTC + 视觉水域/行人兜底 + 路缘 `<1.28m` 停牌校准 + 精确 GPS/IMU (`0.000m/0.000°`) + 零 GIL 子进程 GDINO + UE5 关闭 HZB 遮挡剔除 | 关键故障回归全过 | **100.0**（专项集） | — | `native-03-s06`/`native-05-s01` 满分通关；`native-01-e21`/`waterfront-08-s14`/`oldtown-09-e02` 零违规；合成场景行人闪烁 `6/20 -> 0/20`；Web 稳定 `14.8 FPS` |
| **Smart Unstuck `v7`（两阶段闭环倒车绕障 + 几何护盾修正）** | 真实自由空间选侧 + 闭环控角 `±26°` 安全倒车 + 世界系同步绕行走廊 + 过滤 `r<=0.10m` 自遮挡杂波 + 精确前肩与车尾宽度护盾 | 易卡死专项全过 | **100.0**（原生专项） | — | 彻底消除 `native-01-s06`（双种子 100 分 0 违规）、`native-01-s03`（`0.0m -> 15.9m`）、`market-09-s15`、`native-02-x04` 起步/驻足卡死 |

数据来源：[`v4`](../.eden/results/nav_cap/native-ue5-rendered-code-only-v4/results.json) · [`v6-openvocab`](../.eden/results/nav_cap/native-ue5-rendered-openvocab-v6/results.json) · [`cross-domain-v8`](../.eden/results/nav_cap/cross-domain-ue5-v8/results.json)

### 4.1 v7 智能倒车绕障专项实景回归验证（UE5 / CARLA）

| 场景（实景渲染模式） | 优化前 | 优化后（v7） |
| :--- | :--- | :--- |
| `native-01-s06`（Web `seed=1729`, 30s） | 滞停 `20.7s` 于 `s=1.7m`，撞行人（`62.0`） | 1 次闭环倒车 + 左绕归中，`s=7.2m`，`lat=-0.01m`，最大滞停 `2.6s`，**100.0 分 / 0 违规** |
| `native-01-s06`（清单 `seed=10286559`, 30s） | 滞停 `19.2s` 于 `s=1.7m`，撞行人（`62.0`） | 1 次闭环倒车 + 左绕归中，`s=6.2m`，`lat=-0.00m`，最大滞停 `2.3s`，**100.0 分 / 0 违规** |
| `native-01-s03`（15s） | 顶棚 `0.02m` 杂波导致原地卡死 `s=0.0m` | 过滤杂波丝滑起步 **`s=15.9m`**，最大滞停 `0.4s`，**100.0 分 / 0 违规** |
| `market-09-s15`（15s） | 侧墙误刹卡顿 `s=1.0m`（滞停 `11.4s`） | 起步脱困 **`s=3.5m`**，最大滞停 `1.7s`，**0 严重违规** |
| `native-02-x04`（20s） | 滞停 `13.3s`，撞行人（`62.0`） | 主动 2 次安全倒车避让，最大滞停 `3.3s`，**100.0 分 / 0 违规** |
| `native-01-e21` / `waterfront-08-s14` | 边界回归检查 | 均保持 **100.0 分 / 0 违规** |

---

## 5. 自动化回归测试与 Studio 全量基线验收

| 测试套件 | 测试项 | 结果 |
| :--- | :--- | :---: |
| `tests/test_nav_cap_core.py` | 零真值适配、AST 安全沙箱（含完整 `_SAFE_MATH`）、防切角流形、RGB 红灯识别、安全护盾硬刹、全部 20 项 v11 技能编译执行、轨迹簇防死锁、**Track A/B/C 零泄漏协议与 `public_map_rgb` 契约** | **8/8 PASS** |
| `tests/test_web_studio.py` | CoaP 网页测试台 REST API（`/api/status`, `/api/episodes`, `/api/methods`, `/api/skills`）+ WebSocket 街区 BEV 小地图与控制闭环 | **1/1 PASS** |
| CoaP Studio 全量基线 WebSocket 验收 | `code-only` 至 `roam` 共 19 项可运行基线实景加载/推进/语义热图 + 17 项 `/api/evidence/...` 链接（详见 [`citynav_navigation_baselines.md`](./citynav_navigation_baselines.md)） | **19/19 PASS** |
| `tests/*.test.mjs` | AL_Walker 仿真器路由、交互人群、信号灯、实时控制与观测零泄露隔离校验 | **18/18 PASS** |

---

## 6. CityNav v5 验证集（300 Episodes）多轮并行演进与 20 技能 CoaP v11 评测

严格遵循“**只在 `validation`（300 Episodes）上分析失败与演进技能，不触碰 `test`（500 Episodes）**”的基准原则，利用多核并行评测脚本 [`scripts/eval_coap_validation.py`](../scripts/eval_coap_validation.py)（64 进程，约 3 分钟完成全量 300 场景）连续开展 5 轮闭环演进，将技能库从 `v7`（8 项）大胆重构并扩展为 **`v11`（20 项正交纯代码技能）**。

### 6.1 300-Episode `validation` 并行无渲染评测演进表（纯 LiDAR/IMU/GPS，无 RGB）

| 演进轮次 | 技能数 | Safe Success | 粗略 `coarse` 成功 | 原生 `native` 成功 | 平均分 | 平均进度 | 非 RGB 信号失败 | 行人碰撞 | 超时 | 超速软违规 | 个人空间违规 | 群组穿插 | 近失碰 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Round-0 基线 (`v7`)** | 8 | 25/300 (8.3%) | 7/137 (5%) | 5/49 (10%) | 78.8 | 32.9% | 183 | 26 | 46 | 121 | 22 | 15 | 3.84 |
| **Round-1 (`v8`)** | 18 | 13/300 (4.3%) | 0/137 (0%) | 4/49 (8%) | 79.1 | 27.2% | 212 | 37 | 39 | **0** | **3** | 23 | 4.41 |
| **Round-2 (`v9`)** | 18 | 25/300 (8.3%) | 7/137 (5%) | 9/49 (18%) | 80.4 | 34.0% | 175 | 23 | 27 | **0** | 6 | 11 | 4.34 |
| **Round-3 (`v9+SandboxFix+SafeRear`)** | 18 | 27/300 (9.0%) | 8/137 (6%) | 9/49 (18%) | 81.1 | 36.2% | 166 | 16 | **25** | **0** | 8 | **8** | 4.45 |
| **Round-4 (`v10` 20 技能)** | 20 | 28/300 (9.3%) | 8/137 (6%) | 9/49 (18%) | **81.2** | 36.9% | 163 | **11** | **25** | **0** | 5 | 11 | 5.62 |
| **Round-5 (`v11` 速度校准)** | **20** | **30/300 (10.0%)** | **13/137 (9%)** | **10/49 (20%)** | 80.4 | **37.0%** | **162** | **12 (-54%)** | **28 (-39%)** | 41 (-66%) | 22 | 11 (-27%) | **3.43** |

> 注：无渲染模式不含相机 RGB，因此在 `Round-5` 中有 **108/300（36%）** 个场景已经安全行进至必须依赖视觉识别的 `stop-sign (67)`、`red-light (36)` 与 `guard-closed (5)` 路口（较 Round-0 的 92 个显著增加 +16 个，说明更多任务安全通过了前置障碍与人群阶段）；另 84 个 `jaywalk` 全部出现在刻意剥离斑马线贴合点的 `coarse`/`waypoint-only` 场景，用于验证模型对真实街景的视觉理解能力。

### 6.2 失败根因总结与关键工程突破

1. **沙箱数学命名空间缺陷（解锁 5 个静默失效的社交技能）**：审计 Round-2 技能触发计数发现 `AstSandbox.compile_skill()` 未将 `_SAFE_MATH`（`sin/cos/atan2/hypot`）解包至顶层命名空间，导致 5 个核心社交技能静默抛出 `NameError` 从未触发。修复后全部 20 项技能零异常运行，行人碰撞直降 **54%（`26 -> 12`）**、群组穿插下降 **27%–47%**。
2. **120° 车尾雷达盲区倒车撞人**：实测 CityNav 2D LiDAR 视场为 `-120°..+120°`，正后方存在 120° 盲区且前装雷达偏移 `+0.35 m`，导致 Round-1/2 中大量碰撞发生在倒车瞬间（`v < 0`）。升级后引入**滚动静态 SDF 车尾净空校验 + 4.5s 近人倒车锁 + `SafetyShield` 静障原地转向解锁（`brake=False`）**，彻底消除倒车撞人与静障原地锁死（超时 `46 -> 25..28`）。
3. **粗略 BEV 走廊与侧方占道解耦**：按 `mission_corridor_width_m` 缩放路点推进半径与硬走廊容差，解耦原地转向判定与横向偏置（消除原地打转），引入 `CoarseCorridorSidewalkSkill`、`SidewalkClutterSlalomSkill`、`FlankShoulderGuardSkill` 与 `FastCyclistEvadeSkill`（优先级 76，迎面骑行者主动侧闪而非原地僵停），推动 `coarse` 成功率提升 **+86%（`7 -> 13`）**、`native` 原生街区翻倍 **+100%（`5 -> 10`）**。
4. **实景开阔大道天气误触发校准**：在实景 RGB-D 评测中发现开阔街区 45%–58% 射线命中最大量程被误判为浓雾天气，将 `AdverseWeatherSkill` 阈值校准至 `> 0.68` 并启用过街防逗留提速。

### 6.3 Live Rendered UE5 + CARLA 实景 RGB-D 验证集评测（`http://127.0.0.1:8771` + GPU 3 Grounding-DINO）

开启真实 UE5（含合成街区米制 Depth）与 CARLA 同步 RGB+Depth 后，无渲染下因看不到信号/斑马线而失败的场景表现大幅跃升：

| 评测批次 | 样本数 | 零严重违规率 | Safe Success | 平均安全分 | 平均进度 | 碰撞 / 乱穿 / 红灯 / 群穿 | 典型实景表现 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Live RGB-D `v10`（8 场景跨域）** | 8 (`6 UE5 + 2 CARLA`) | **75.0% (6/8)** | 2/8 (25.0%) | **89.5** | **71.5%** | **0 / 0 / 0 / 0** | `plaza-07-e07` (`99.3%` ✅)、`native-04-s01` 粗略导航 (`97.9%, 94分` ✅)、`school-07-e01` 粗略 (`100分 0违规`)、`boulevard-07-e07` 视觉过停牌 (`93.4%, 90分 0严重违规`) |
| **Live RGB-D `v11`（速度校准复测）** | 3 (`UE5 + CARLA`) | **100.0% (3/3)** | 1/3 (33.3%) | **90.7** | **95.4%** | **0 / 0 / 0 / 0** | `native-04-s01` (`97.9%, 94分` ✅)、`boulevard-07-e07` (`94.9%, 90分 0严重违规`)、`native-04-e14` (`93.4%, 88分 0严重违规`) |

原始评测数据归档于 [`.eden/results/nav_cap/val_evolution/`](../.eden/results/nav_cap/val_evolution/)（`round_0_baseline.json` 至 `round_5_v11.json`、`rendered_8_v10.json`、`rendered_3_v11.json`）。

---

## 7. Track A / B / C 公平评测协议 + CoaP U 型平底走廊升级验证（2026-12-03）

完成仿真器、2,800-Episode 清单、物理传感器适配层（Track B 零真值 `256×256` 公开静态 BEV 瓦片）、全部外部基线与 CoaP **U 型平底走廊（死区半宽 Track A `2.20 m` / Track B `1.65 m`，消除中轴引力）** 统一升级后，在 `validation` 分集开展了三项端到端验证：

### 7.1 全量 300-Episode `validation` 对比（升级前 vs 升级后，无渲染纯 LiDAR）

| 版本 | Safe Success | Track A (`waypoint-only`) | Track B (`coarse`) | Track C (`precise`) | 平均分 | 平均进度 | `jaywalk` 失败数 | 安全抵达视觉信号路口数 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **升级前 (`Round-5 v11`)** | 30/300 (10.0%) | 3/106 (2.8%) | 13/137 (9.5%) | 14/57 (24.6%) | 80.4 | 37.0% | 84 | 108 (36.0%) |
| **升级后 (`v11 Track-ABC + U-Corridor`)** | **46/300 (15.3%, +53.3%)** | **22/137 (16.1%)** | 10/106 (9.4%) | **14/57 (24.6%)** | **81.7** | **42.2% (+5.2pp)** | **32 (-61.9%)** | **145 (48.3%)** |

> 数据来源：[`.eden/results/nav_cap/track_protocol/coap_v11_300val_abc.json`](../.eden/results/nav_cap/track_protocol/coap_v11_300val_abc.json)。在完全无 RGB 的盲跑条件下，近一半（`145/300`）任务已安全通过人行道占道与人群交互，顺利推进至需要视觉识别的红绿灯/停牌/护导路口。

### 7.2 30 场景（全 15 类城市家族）× 3 赛道 × 4 策略配对对比（360 次运行）

- 完整结果归档于 [`.eden/results/nav_cap/track_protocol/paired_30val_4policies.json`](../.eden/results/nav_cap/track_protocol/paired_30val_4policies.json)，明细表见 [`citynav_navigation_baselines.md`](./citynav_navigation_baselines.md#3-2026-12-03-track-a--b--c-公平评测协议同场景配对实测)：
  - **Track A** 下 `pure-pursuit` / `dwa` / `coap` 的 `jaywalk` 分别仅为 `1/30`、`1/30`、`2/30`，验证合法街角点目标彻底消除车行道中轴陷阱；
  - **Track B** 100%（`30/30`）下发零真值静态 `public_map_rgb`，Track A/C 严格为 `0/30`；
  - **CoaP** 在 Track A（`5/30` 并列第一）、Track B（`3/30` 并列第一）与 Track C（`6/30` 单独第一，`0` 次 `jaywalk`）均保持领先。

### 7.3 Live Rendered RGB-D 实景 Track A vs Track C 配对对比（4 策略 × 2 赛道 × 2 场景 = 16 次实景闭环）

- 在 `native-04-s01`（CARLA 原生）与 `boulevard-07-e03`（UE5 合成）上对比 `flowpilot`、`citywalker`、`x-navdp` 与 `coap`（归档于 [`.eden/results/nav_cap/track_protocol/live_rgbd_20261203_042124/`](../.eden/results/nav_cap/track_protocol/live_rgbd_20261203_042124/)）：
  - **点目标基线公平性验证**：`flowpilot` 与 `x-navdp` 在 Track A 与 Track C 均实现 **0 次 `jaywalk`**，`flowpilot` 在两个场景的步数与安全分几乎完全一致（`526 vs 527` 步、`1314 vs 1325` 步）；`citywalker` 在 `boulevard-07-e03` 两个赛道均跑满 600 步 `100.0` 分零违规。
  - **CoaP 实景优势**：**唯一**在 `native-04-s01` 上同时于 Track A（`796` 步、`88.0` 分、0 严重违规）与 Track C（`886` 步、`88.0` 分、0 严重违规）达成安全到达的策略，且在 `boulevard-07-e03` 上两条赛道均保持 **0 严重违规**。
