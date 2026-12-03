# AL_Walker Code-Only-as-Policy (CoaP) 城市社交导航架构与技术方案

本文档位于项目工作空间内（`docs/coap_architecture.md`），系统阐述 `nav_cap/` 城市社交导航框架的 **纯物理传感器观测边界、状态估计、导航骨干驱动的光滑轨迹簇规划（Smooth Trajectory Lattice）、纯代码技能库与离线进化闭环**。

---

## 1. 物理世界观测边界（零真值泄漏原则）

框架严格模拟真实具身机器人在城市街区部署时的传感器条件，由 [`CityNavPhysicalAdapter`](../nav_cap/adapters/citynav_adapter.py) 强制隔离仿真器内部状态：

| 类别 | 可观测物理量 | 物理约束与退化特征 | 严禁访问的仿真器真值 |
| :--- | :--- | :--- | :--- |
| **视觉** | 前视 `RGB`、米制 `Depth` (`144×256`) | 受雨/雾/夜视距衰减、延迟及像素噪声影响 | 语义分割真值、3D 包围盒 |
| **测距** | 同步 `2D LiDAR` 扫描（UE5 原生射线） | 仅能感知视线内（LOS）遮挡物，盲区后不可见 | 360° 全知行人列表、障碍物真值 |
| **惯性与定位** | `IMU`（3轴角速度 + 比力）、`GPS`（本地坐标） | CoaP 默认启用高精度 RTK-GNSS/IMU 定位（`exact: true`，20 Hz、0 ms 延迟，杜绝长距离建图漂移）；同时保留普通噪声/多径模式与延迟补偿 ICP+GPS 状态估计器供基线横向对照 | 外部行人/交通灯/NavMesh 真值 |
| **任务导航** | 全局导航折线 `mission.route`、必经点 `checkpoints` | 仅提供路段级大方向引导（类比手机地图导航），不包含动态行人、红绿灯状态或临时施工信息 | 信号灯相态真值、NavMesh 精确边界 |

> **关于宽视场行人/群组感知的物理诚实说明**：框架的 **240° 宽视场动态跟踪与涌现社交群组识别** 100% 由纯传感器 Skill 推断得出（零真值泄漏），现已升级为 **独立子进程零 GIL 开放词汇基础视觉模型 + 3D 深度 + 2D LiDAR 多模态融合**：
> - [`OpenVocabVisionSkill`](../nav_cap/perception/open_vocab_vision.py)：在独立子进程（默认 GPU 3，`COAP_VISION_ASYNC=1`）异步运行 `IDEA-Research/grounding-dino-tiny`（`448×800 bf16`），零样本检测 `person / bicycle / car / traffic light / stop sign / traffic cone / construction barrier`，并通过 `144×256` Metric Depth 反投影至 3D 世界坐标、对全视场 `[0.01, 0.99]` 信号灯 ROI 精准判色、结合横纵斑马线（白+黄）与水面视觉边缘风险判定；
> - [`DynamicTrackerSkill`](../nav_cap/perception/dynamic_tracker.py)：融合 240° 原始 2D LiDAR 聚类与开放视觉 3D 检出结果——近场首帧即锁定、禁止跨类别合并、静止行人稳定标记为 `visual_confirmed=True` 的 `PED`，并延长遮挡滑行保持窗口彻底消除 BEV 动态目标闪烁，同时稳定聚类涌现社交群组 `SocialGroupHull`。
> - **UE5 合成场景防闪烁**：在 [`CityNavUE.cpp`](../tools/visual/unreal/Source/CityNavUE/CityNavUE.cpp) 与 `DefaultEngine.ini` 中关闭 HZB/遮挡裁剪误剔除并同步帧尾渲染更新，消除合成街区动态行人闪烁。

---

## 2. 四层闭环架构

```mermaid
flowchart TB
  S["真实物理传感器流 (UE5 同步渲染)<br/>RGB · Metric Depth · 2D LiDAR · IMU · GPS · Route"] --> P

  subgraph P["Layer 1 · 纯物理多模态感知与开放视觉 (nav_cap/perception)"]
    SE["StateEstimatorSkill<br/>延迟补偿 2D LiDAR Keyframe-ICP + IMU 陀螺 + 偏置消除 GPS 航向罗盘"]
    OV["OpenVocabVisionSkill (GPU 1)<br/>Grounding-DINO-tiny 开放词汇检测 + 3D Metric Depth 反投影 + 信号灯 ROI 判色"]
    LM["LocalManifoldSkill<br/>防切角路由样条 + 活跃路段顶点跟踪 + 滚动 LiDAR EDT-SDF + 遮挡边检测"]
    DT["DynamicTrackerSkill (240° 抗闪烁多模态融合)<br/>2D LiDAR 聚类 + 开放视觉 3D 确认 + SORT-2D 卡尔曼 + 涌现社交群组凸包"]
    TS["TrafficSemanticSkill + RareVLMOracle<br/>L1 雷达车流 -> L2 Grounding-DINO ROI + OpenCV 红灯优先 -> L3 极低频异步 vLLM (<2%)"]
  end

  P --> H

  subgraph H["Layer 2 · Code-Only-as-Policy 纯代码技能沙箱 (nav_cap/skills & harness)"]
    SK["v11 版本化 20 技能纯代码库 (AST 白名单安全执行)<br/>Cruise/Speed · CoarseSidewalk/VisualRoadEdge/CrosswalkSeek · ClutterSlalom · Cyclist/Flank/Crossing/Group · Crosswalk/SafeRecovery"]
  end

  H --> L

  subgraph L["Layer 3 · 导航骨干驱动的光滑轨迹簇规划 (nav_cap/field/trajectory_lattice.py)"]
    PP["活跃路段防切角 Pure-Pursuit + Stanley + 抗饱和积分偏航补偿 (消除 yawBias)"]
    LAT["19+2 常量曲率候选轨迹簇<br/>融合 2D LiDAR + 3D Metric Depth + 可见运动体短时预测"]
    VEL["曲率滞回滤波 + 连续无急刹加减速限幅 (丝滑低 Jerk)"]
    PP --> LAT --> VEL
  end

  L --> SH

  subgraph SH["Layer 4 · 独立确定性物理安全护盾 (nav_cap/harness/safety_shield.py)"]
    GUARD["LiDAR + 3D Depth 渐进减速与紧急制动 · TTC 碰撞保护 · 路口限速与红灯硬停车"]
  end

  SH --> ACT["控制输出: throttle · turn · brake (10–20 Hz 闭环)"]
```

---

## 3. 核心模块关键设计

### 3.1 精确 RTK-GNSS/IMU 定位与延迟补偿 SE(2) 状态估计（`state_estimator.py`）
- **默认高精度定位快路径（`exact: true`）**：仿真器 [`sensors.mjs`](../src/sensors.mjs) 与 [`measurements.mjs`](../src/measurements.mjs) 支持对 `gps`/`imu` 启用零漂移精确输出（20 Hz、0 ms 延迟），确保长路线中 LiDAR 点云与导航参考折线保持 `0.000m / 0.000°` 严格对齐，同时保留在线抓地力估计与卡滞计时。
- **普通传感器退化模式回退（`exact: false`）**：用于和外部基线在普通噪声 GPS/IMU 条件下横向公平对照，采用执行延迟匹配的运动学 + IMU 陀螺先验、2D LiDAR 关键帧 SVD-ICP 与多径偏置消除长基线航向罗盘。

### 3.2 导航骨干驱动的光滑轨迹簇与 v7 智能脱困（`trajectory_lattice.py` & `safety_shield.py`）
针对传统势场法（`manifold + SDF + vortex` 矢量叠加）容易产生高频合力震荡（`jerk > 22`）、人行道越界以及窄处起步卡死的问题，框架升级为 **硬走廊约束光滑轨迹簇 + 两阶段闭环倒车绕障状态机 + 精确几何物理护盾**：
1. **强导航引导与硬通行走廊约束**：实时跟踪活跃路段顶点（`active_seg_end`）防止切角；引入 `hard_corridor_m` 硬可行门控（常规 `0.72m`、绕障 `0.92–1.20m`、活跃脱困 `1.50m`，水域风险时强制锁定）防止冲入机动车道或水域。
2. **Pure-Pursuit + Stanley + 抗饱和 I-Trim**：显式加入跨轨误差积分项 `_lat_integral`，抵消持续机械偏航（`domain.yawBias`）与侧风漂移。
3. **2D LiDAR + 3D Metric Depth 融合碰撞检测**：提取深度图机身中段水平投影，与 2D LiDAR、可见运动体短时预测及群组凸包融合，在 19+2 条常量曲率光滑圆弧上并行打分；平滑曲率滞回与非对称加减速限幅消除开关式急刹冲击。
4. **v7 两阶段智能倒车与绕障脱困（`BACKUP` → `BYPASS` + 自动换侧）**：
   - 区分“交通规则停车（红灯/护导/路缘 `<1.28m` 停牌）”与“礼让/遇障滞停”：仅交通停车暂停卡滞计时，避免礼让演变为长期停滞；
   - 遇静障或驻足行人卡滞 `>= 1.9–2.2s` 时，基于真实前向 LiDAR+Depth 自由空间选出开阔侧，先确认车尾本体宽度净空安全（`_rear_clear_m` + `HARD_REAR_LIDAR_STOP`），再以**相对路线航向闭环控角 `±26°`** 轻柔倒车 `0.5–0.8m`；
   - 随即进入世界坐标系同步绕行阶段（`BYPASS` 同步偏移前瞻点与轨迹簇走廊参考 `lattice_shift_r`），顺利越过障碍 `1.3m` 后平滑归中；若单侧受阻则自动反向换侧。
5. **精确几何与早制动物理安全护盾（`safety_shield.py`）**：
   - 过滤 `r <= 0.10m` 传感器自遮挡/顶棚杂波，收紧侧肩盲区防止平行侧墙误锁起步；
   - 增加原始 LiDAR 分扇区闭合速率 TTC 早制动、前向视觉 `PED/BIKE` 独立兜底、视觉水面边缘硬刹以及倒车专用后向防撞保护。

### 3.3 CoaP v11 20 技能纯代码库、BEV 街区小地图与交互式测试台
- **推理阶段（v11 · 20 项 AST 验证纯代码技能）**：针对 CityNav v5 粗略 BEV 导航走廊、人行道局部占道与高密复合社交场景，将技能库从 8 项大幅扩充为 **6 大领域共 20 项正交纯代码技能**（全部经 [`AstSandbox`](../nav_cap/harness/sandbox.py) 编译校验，并将 `_SAFE_MATH` 完整注入执行命名空间；推理 `100% Code-Only`，`0 VLM`，`~8–10 ms/step`）：
  1. **巡航与城市限速（2 项）**：`RouteGuidedCruiseSkill` (10)、`UrbanSpeedComplianceSkill` (15，按几何窄度与行人密度自动限速 `0.88–1.12 m/s`)；
  2. **粗略 BEV 走廊与道路/人行道理解（4 项）**：`CoarseCorridorSidewalkSkill` (20，基于 3 点建筑立面 LiDAR 居中保持人行道)、`VisualRoadEdgeSidewalkSkill` (22，RGB 暗色沥青机动车道与浅色人行道分离)、`RoadwayVehicleBarrierSkill` (24，基于纯传感器平行机动车流记忆减速戒备)、`VisualCrosswalkSeekSkill` (28，RGB 斑马线水平质心对齐)；
  3. **天气与静态几何绕障（4 项）**：`AdverseWeatherSkill` (32，真实低附着/重度遮蔽 `>68%` 丢点降速)、`TurnAnticipationSkill` (36)、`SidewalkClutterSlalomSkill` (40，前左右 `±28°` 锥角占道主动蛇形绕行)、`BlindOcclusionCreepSkill` (44)；
  4. **高密动态社交博弈（7 项）**：`CrossingFlowYieldSkill` (56，横向穿行礼让)、`OncomingKeepRightSkill` (60，迎面提前靠右)、`OvertakeSlowWalkerSkill` (64，慢行宽侧超车)、`FrontObstacleCourtesySkill` (68，近距礼让)、`FlankShoulderGuardSkill` (70，贴肩侧方行人防擦碰)、`StationaryCrowdGroupDetourSkill` (72，群组 O-space 外缘大绕行)、`FastCyclistEvadeSkill` (76，9.5 m 视距迎面骑行者主动侧闪 + 横穿礼让)；
  5. **危险、交规与安全脱困（3 项）**：`WorkZoneAndWaterGuardSkill` (82)、`CrosswalkRuleSkill` (90，红灯/护学/路缘停牌停车 + 过街防逗留提速)、`SmartSafeRecoverySkill` (100，结合滚动静态 SDF 后向校验与近人倒车锁，彻底规避 120° 车尾雷达盲区倒车撞人，并解锁静障原地转向脱困)。
- **离线进化与并行验证**：新增 [`scripts/eval_coap_validation.py`](../scripts/eval_coap_validation.py)（支持 64 核并行 3 分钟完成全量 300-Episode `validation` 评测与单/多场景 UE5+CARLA 实景 RGB-D 评测），以及 [`scripts/evolve_skills.py`](../scripts/evolve_skills.py) 失败取证与 AST 门控进化闭环，结果持久化至 [`nav_cap/skills/evolved/skill_registry.json`](../nav_cap/skills/evolved/skill_registry.json)（当前 `v11`）。
- **Web Studio 街区 BEV 导航小地图与一键总控**：[`nav_cap/web/`](../nav_cap/web/) 实时俯视图右下角新增仿真实手机地图风格的 **街区 BEV 导航小地图**（`#district-minimap-box`，展示周边建筑、机动车道、人行道、斑马线、施工区、宽幅导航走廊、终点图钉、历史轨迹与实时定位箭头/视锥，支持 **全景/跟随切换** 与 **缩放展开**，且地图几何严格作为 UI 元数据与 `RawSensorBundle` 物理隔离，零真值泄漏）；统一由 [`scripts/studio_ctl.sh`](../scripts/studio_ctl.sh) 一键管理渲染、共享 vLLM 与 Web 服务。

---

## 4. 目录结构速览

- [`scripts/studio_ctl.sh`](../scripts/studio_ctl.sh)：一键总控脚本（`start / stop / kill / restart / status / logs` 统一管理 UE5 渲染、共享 vLLM 与 Web Studio）
- [`nav_cap/adapters/citynav_adapter.py`](../nav_cap/adapters/citynav_adapter.py)：物理传感器适配层（同步对接 UE5 `city-native` / `city-ue`）
- [`nav_cap/perception/`](../nav_cap/perception/)：状态估计、路由流形与 SDF、独立子进程 Grounding-DINO 开放视觉、240° 抗闪烁动态跟踪、三层交通语义与 Rare-VLM
- [`nav_cap/field/trajectory_lattice.py`](../nav_cap/field/trajectory_lattice.py)：导航骨干硬走廊光滑轨迹簇规划器与 v7 两阶段智能倒车绕障状态机
- [`nav_cap/skills/`](../nav_cap/skills/)：20 个纯代码技能（[`seed_skills.py`](../nav_cap/skills/seed_skills.py)）与 v11 版本化注册表（[`skill_registry.json`](../nav_cap/skills/evolved/skill_registry.json)）
- [`nav_cap/harness/`](../nav_cap/harness/)：AST 沙箱（含完整 `_SAFE_MATH` 命名空间）、几何安全护盾（含闭合速率 TTC / 视觉 / 水域 / 倒车后向保护 / 静障原地转向解锁）与主控策略引擎
- [`nav_cap/evolution/`](../nav_cap/evolution/)：失败取证、本地 vLLM 代码架构师与闭环进化脚本
- [`scripts/eval_coap_validation.py`](../scripts/eval_coap_validation.py)：多核并行 300-Episode `validation` 验证集快速评测与实景 RGB-D 评测脚本
- [`nav_cap/web/`](../nav_cap/web/)：交互式 CoaP + 20 项基线统一测试台（含右下角街区 BEV 导航小地图、三分集多维筛选、分阶段加载遮罩、慢推理浮标与在线 AST 技能热编辑）
- [`nav_baselines/`](../nav_baselines/)：经典控制、点目标、图像目标、VLA/工具代理与 ROAM 语义基线适配层
- [`docs/citynav_navigation_baselines.md`](./citynav_navigation_baselines.md)：全部 20 项导航基线部署、Web 集成与验收报告
- [`docs/coap_benchmark_report.md`](./coap_benchmark_report.md)：UE5 实景渲染闭环评测报告与平滑度分析
