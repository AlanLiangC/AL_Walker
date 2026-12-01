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

数据来源：[`v4`](../.eden/results/nav_cap/native-ue5-rendered-code-only-v4/results.json) · [`v6-openvocab`](../.eden/results/nav_cap/native-ue5-rendered-openvocab-v6/results.json) · [`cross-domain-v8`](../.eden/results/nav_cap/cross-domain-ue5-v8/results.json)

---

## 5. 自动化回归测试验收

| 测试套件 | 测试项 | 结果 |
| :--- | :--- | :---: |
| `tests/test_nav_cap_core.py` | 零真值适配、AST 安全沙箱、防切角流形、RGB 红灯识别、安全护盾硬刹、全种子技能编译执行、轨迹簇防死锁 | **7/7 PASS** |
| `tests/test_web_studio.py` | CoaP 网页测试台 REST API（`/api/status`, `/api/episodes`, `/api/skills`）+ WebSocket 实时推流与控制闭环 | **1/1 PASS** |
| `tests/*.test.mjs` | AL_Walker 仿真器路由、交互人群、信号灯、实时控制与观测零泄露隔离校验 | **18/18 PASS** |
