# AL_Walker Code-Only-as-Policy (CoaP) 城市社交导航架构与技术方案

本文档位于项目工作空间内（`docs/coap_architecture.md`），系统阐述 `nav_cap/` 城市社交导航框架的 **纯物理传感器观测边界、状态估计、导航骨干驱动的光滑轨迹簇规划（Smooth Trajectory Lattice）、纯代码技能库与离线进化闭环**。

---

## 1. 物理世界观测边界（零真值泄漏原则）

框架严格模拟真实具身机器人在城市街区部署时的传感器条件，由 [`CityNavPhysicalAdapter`](../nav_cap/adapters/citynav_adapter.py) 强制隔离仿真器内部状态：

| 类别 | 可观测物理量 | 物理约束与退化特征 | 严禁访问的仿真器真值 |
| :--- | :--- | :--- | :--- |
| **视觉** | 前视 `RGB`、米制 `Depth` (`144×256`) | 受雨/雾/夜视距衰减、延迟及像素噪声影响 | 语义分割真值、3D 包围盒 |
| **测距** | 同步 `2D LiDAR` 扫描（UE5 原生射线） | 仅能感知视线内（LOS）遮挡物，盲区后不可见 | 360° 全知行人列表、障碍物真值 |
| **惯性与定位** | `IMU`（3轴角速度 + 比力）、`GPS`（本地坐标） | 城市峡谷存在最高 `±1.8m` 多径偏置、250ms 延迟与随机丢包；驱动存在 `yawBias` 偏航与地面摩擦变化 | 机器人精确 `(x, z, yaw)` 与真值速度 |
| **任务导航** | 全局导航折线 `mission.route`、必经点 `checkpoints` | 仅提供路段级大方向引导（类比手机地图导航），不包含动态行人、红绿灯状态或临时施工信息 | 信号灯相态真值、NavMesh 精确边界 |

> **关于宽视场行人/群组感知的物理诚实说明**：框架的 **240° 宽视场动态跟踪与涌现社交群组识别** 100% 由纯传感器 Skill 推断得出（零真值泄漏），现已升级为 **开放词汇基础视觉模型 + 3D 深度 + 2D LiDAR 多模态融合**：
> - [`OpenVocabVisionSkill`](../nav_cap/perception/open_vocab_vision.py)：在空闲 GPU（默认 GPU 1）运行开源开放词汇检测基础模型 `IDEA-Research/grounding-dino-tiny`（`448×800 bf16`），零样本检测 `person / bicycle / car / traffic light / stop sign / traffic cone / construction barrier`，并通过 `144×256` Metric Depth 反投影至 3D 世界坐标、对检测到的信号灯 ROI 精准判色；
> - [`DynamicTrackerSkill`](../nav_cap/perception/dynamic_tracker.py)：融合 240° 原始 2D LiDAR 聚类与开放视觉 3D 检出结果——即使**完全静止站立的行人**也会被稳定标记为 `visual_confirmed=True` 的 `PED`（不再被静态栅格误剔除或闪烁），并延长遮挡滑行保持窗口（`missed <= 3` 显示、`<= 6` 存活）彻底消除 BEV 动态目标闪烁，同时稳定聚类同行与站立交谈的涌现社交群组 `SocialGroupHull`。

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
    SK["版本化纯代码技能库 (AST 白名单安全执行)<br/>Cruise · Weather · TurnAnticipation · Occlusion · SocialCourtesy · Crosswalk · AntiFreeze"]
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

### 3.1 延迟补偿 SE(2) 状态估计（`state_estimator.py`）
- **运动学 + IMU 陀螺先验**：维护与执行延迟匹配的指令队列（`~100ms`），直接融合 `IMU.angularVelocity[1]` 并在线校准零偏；绝不积分易受坡度与步态俯仰污染的 `specificForce`。
- **2D LiDAR 关键帧 SVD-ICP**：按 `lidar_sample_time` 回溯历史位姿进行延迟对齐配准，采用 85% 截尾残差抵抗动态行人干扰，以 `>= 36` 有效点、`inlier_ratio >= 0.52`、单步修正 `< 0.28m` 防止雨雾噪点跳变，常规街区精度达 **1–5 cm**。
- **多径免疫 GPS 辅助**：利用 3.2–7.0m 长基线 GPS 位移向量与估计位移向量之差消除常值多径偏置，提供零漂移绝对航向约束，并仅在显著漂移时做低增益防发散修正。

### 3.2 导航骨干驱动的光滑轨迹簇（`trajectory_lattice.py`）
针对传统势场法（`manifold + SDF + vortex` 矢量叠加）容易产生高频合力震荡（`jerk > 22`）及人行道边缘切角的问题，框架将轨迹建模升级为 **导航骨干 + 滚动时域光滑轨迹簇（Smooth Trajectory Lattice）**：
1. **强导航引导与防切角**：实时跟踪原始导航折线的当前活跃顶点（`active_seg_end`），未抵达顶点前将前瞻点严格钳位在当前路段上，直道笔直平滑、直角拐弯贴合窄人行道不切角。
2. **Pure-Pursuit + Stanley + 抗饱和 I-Trim**：显式加入跨轨误差积分项 `_lat_integral`，彻底抵消域随机化引入的持续机械偏航（`domain.yawBias`）与侧风漂移。
3. **2D LiDAR + 3D Metric Depth 融合碰撞检测**：提取深度图 `32%–54%` 机身中段水平投影（过滤地面与步态俯仰干扰），与 2D LiDAR 及可见运动体短时预测融合，在 19+2 条常量曲率光滑圆弧上并行打分；近程跟踪窗（`1.35m`）避免长时域常量曲率回中过冲惩罚，侧缘擦碰脱困逻辑避免窄道假死锁。
4. **丝滑速度曲线（低 Jerk）**：采用曲率滞回项、速度变化死区与非对称加减速限幅，仅在车速低于 `0.16 m/s` 时才触发 `brake=True`，消除开关式急刹冲击。

### 3.3 纯代码推理与离线技能进化（`nav_cap/evolution/`）
- **推理阶段**：默认 `100% Code-Only`（`0 VLM`、`~6 ms/step`）；亦支持 `Code + Rare-VLM` 模式，仅在信号灯视觉不确定、未知围挡或长时间卡滞时低频异步触发本地 vLLM（`< 2%` 帧，绝不阻塞快回路）。
- **离线进化**：通过 [`scripts/evolve_skills.py`](../scripts/evolve_skills.py) 在 UE5 渲染训练集上执行失败切片取证（`FailureForensics`），调用本地开源大模型（如 `Qwen-3.6-35B-A3B-FP8`）生成或修订纯 Python 技能，经 AST 安全白名单编译并在固定验证集上通过综合目标函数门控后晋升至 [`nav_cap/skills/evolved/skill_registry.json`](../nav_cap/skills/evolved/skill_registry.json)。

---

## 4. 目录结构速览

- [`nav_cap/adapters/citynav_adapter.py`](../nav_cap/adapters/citynav_adapter.py)：零真值纯物理传感器适配层（同步对接 UE5 `city-native` / `city-ue`）
- [`nav_cap/perception/`](../nav_cap/perception/)：状态估计、路由流形与 SDF、前向 LOS 动态跟踪、三层交通语义与 Rare-VLM
- [`nav_cap/field/trajectory_lattice.py`](../nav_cap/field/trajectory_lattice.py)：导航骨干光滑轨迹簇规划器
- [`nav_cap/skills/`](../nav_cap/skills/)：8 个物理诚实种子技能与版本化注册表
- [`nav_cap/harness/`](../nav_cap/harness/)：AST 沙箱、安全护盾与主控策略引擎
- [`nav_cap/evolution/`](../nav_cap/evolution/)：失败取证、本地 vLLM 代码架构师与闭环进化脚本
- [`nav_cap/web/`](../nav_cap/web/)：交互式 CoaP 实时测试台（UE5 第一视角 + BEV 光滑轨迹簇 + 在线 AST 技能热编辑）
- [`docs/coap_benchmark_report.md`](./coap_benchmark_report.md)：UE5 实景渲染闭环评测报告与平滑度分析
