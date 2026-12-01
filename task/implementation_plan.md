# AL_Walker 城市社交导航 Code-Only-as-Policy (CoaP) 架构与代码落地计划

## 目标概述（Goal Description）

本计划旨在为 **AL_Walker (CityNav)** 城市机器人社交导航仿真器设计并落地一套**基于真实物理世界观测约束的 Code-Only-as-Policy（CoaP）社交导航框架**（位于 `nav_cap/`）。

相比 `task/07-coap.md` 的初始概念稿与 `task/bev.html` 的 2D 理想演示，本方案做出三项核心架构升级：

1. **严守物理世界可观测性边界（Zero-GT Leakage）**：完全遵循 `CityEngine.observePolicy()` 与真实室外机器人传感器限制，绝不读取仿真器真值（行人/车辆坐标、速度、群组 ID、真实红绿灯相位、精确位姿），所有高层态势均由**确定性感知代码技能（Perception Skills）**从原始传感器（2D LiDAR、噪声/延迟 IMU、漂移/丢星 GPS、稀疏全局路由折线、可选前视 RGB/Depth）重建。
2. **离线进化代码技能库 → 推理期真正 Code-Only**：将大模型的编码与推理算力前置到**离线进化阶段**——利用本地开源 vLLM（`/inspire/hdd/global_public/models` 及 `public_models`）在 CityNav 的 **1,545 条训练 Episode + 300 条验证 Episode** 上自动执行「批量仿真 → 失败归因诊断 → 技能代码生成/修复/调参 → 沙箱校验 → 验证集单调晋升」，不断打磨可复用的纯 Python 技能库。
3. **推理期纯代码高频闭环 + 极少量 VLM 语义兜底**：
   - **默认模式（`code-only`）**：**0 LLM/VLM 调用**，纯 Python/NumPy 以 >100 Hz 运行（匹配仿真器 20 Hz 控制周期，单步 < 5 ms）。
   - **混合视觉模式（`code+rare-vlm`）**：针对 UE5 写实街景中纯几何/轻量 OpenCV 难以判定的复杂交通语义（红绿灯相位歧义、护学横道、施工围挡标识、长时间未知卡滞），通过严格事件门控+冷却机制异步触发本地 VLM 输出结构化语义事实（**目标调用占比 < 2% 帧**），决策与底层运动控制仍 100% 由确定性代码与矢量场执行。

---

## 真实物理世界视角：能得到什么、不能得到什么、靠什么技能重建

经核查仿真器源码（[engine.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/engine.mjs)、[sensors.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/sensors.mjs)、[measurements.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/measurements.mjs)、[domain.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/domain.mjs)、[urban-episode.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/urban-episode.mjs)、[social-metrics.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/social-metrics.mjs)），物理世界观测边界与对应技能重建路径如下：

| 信息维度 | 物理世界 / `observePolicy` **直接可得** | 物理世界 **绝对不可得（严禁作弊读取）** | 通过**确定性代码技能（Skills）**如何重建 |
|---|---|---|---|
| **1. 自车定位与运动状态** | • IMU（20 Hz, 50ms 延迟, 含零偏+高斯噪声）<br>• GPS（5 Hz, 250ms 延迟, 建筑旁漂移 ≤1.8m 且可丢星 `fix=false`）<br>• 历史下发指令 `[throttle, turn, brake]`<br>• 注：`t=0` 初期 1–5 帧因传感器延迟 `available=false` | 精确 `(x, y, z, yaw, speed, yawRate)`、真实打滑系数 `traction`、真实侧风 `sideSpeed`、精确控制延迟 `delayMs` | **`StateEstimatorSkill`**：<br>① 初始预热期从 `route[0]→route[1]` 初始化航向并低速等待传感器就绪；<br>② 2D EKF 融合 IMU 陀螺仪/加速度计 + 机器人运动学前推（内置控制延迟队列估计）+ GPS 抗野值（Mahalanobis 门控）更新；<br>③ 2D LiDAR 帧间扫描匹配（ICP/相关里程计）在 GPS 丢星或多径漂移时锁定相对位移与航向；<br>④ 实时估计 `stuck_duration_s` 与速度跟踪残差（隐式感知冰雪打滑/侧风）。 |
| **2. 全局路径与道路流形** | • 稀疏导航折线 `mission.route` (`[[x,z], ...]`)，等效手机/OSM 步行导航路线<br>• 长距离有序必经点 `mission.checkpoints` 与 `nextCheckpoint` | 真实人行道/机动车道/非机动车道多边形、真实路沿宽度、施工区/限速区多边形 | **`LocalManifoldSkill`**：<br>① **防切弯保形流形**：CityNav 折线含大量 90° 人行道直角弯，不能直接用 `bev.html` 的无约束 Catmull-Rom（否则切弯触发 `jaywalk` 或撞墙！），改为**LiDAR 可通行半径约束的局部圆角折线（Corner-Safe Fillet）**并弧长参数化 `(s, d, tx, tz, nx, nz, kappa_ego, kappa_ahead)`；<br>② **局部滚动 BEV 占据图与欧氏距离场（Local EDT-SDF）**：将多帧 LiDAR 投影至自车中心局部栅格（如 24m×24m, 0.15m 分辨率），计算 `scipy.ndimage.distance_transform_edt` 得到真实建筑、花箱、围挡、路沿障碍的**精确梯度 `-∇SDF`** 与左右净空 `(left_clear_m, right_clear_m)`。 |
| **3. 动态行人、车辆、骑行者与社交群组** | • 2D LiDAR 极坐标距离扫描（91–361 束, 240° FOV, 26–35m, 雨雾下含距离衰减与随机丢点，**无语义标签**）<br>• 可选同步 RGB (960×540) / Depth (144×256) | 行人/车/骑行者真值坐标与速度、真实 `groupId`、行人性格（`attentive`/`distracted` 等）与意图 | **`DynamicTrackerSkill`（纯代码，0 神经网络）**：<br>① 极坐标跳变距离聚类（Jump-Distance Clustering）+ 局部静态占用栅格背景差分，分离静态建筑/树干与动态/临时前景团块；<br>② 结合点云弦长与持续速度启发式估计目标尺寸与类型（`PED`: 宽 0.25–0.85m 速 <2.2m/s；`BIKE`: 0.8–2.1m；`VEH`: >2.2m 或高速）；<br>③ **SORT-2D 卡尔曼多目标跟踪 + 匈牙利关联**：输出每个障碍的 `(x, z, vx, vz, radius, ttc_s, rel_bearing)`；<br>④ **涌现群体凸包技能（`EmergentGroupSkill`）**：将间距 <1.8m 且速度向量相近（或共同静止）的多个行人聚类合成**虚拟社交群组包络（Group Capsule/Hull）**，在矢量场中整体绕行以杜绝 `group-cut` 扣分。 |
| **4. 交通规则与语义（红绿灯 / 停牌 / 护学 / 无灯横道 / 施工区）** | • **无渲染模式（纯 LiDAR/IMU/GPS）**：**无 RGB 像素**，无法直接看到红绿灯颜色或停牌文字！<br>• **UE5 渲染模式（`--native`）**：真实 3D 渲染的前视 RGB，CARLA 场景中的 `traffic.traffic_light*` 与信号相位实时同步（已验证于 [native_city.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/tools/visual/native_city.py#L192-L597)） | 仿真器内部 `crossingSignal()` 状态与剩余秒数、`stopReady` 内部计时、非机动车道/限速区标签 | **三层渐进式语义技能（最小化 VLM 依赖）**：<br>• **L1 纯几何/运动学推断（0 VLM，无 RGB 也可用）**：通过 LiDAR 跟踪前方横向高速车流（垂直于路线方向的大尺寸运动体）自动判定「横道/机动车道入口」与来车安全间隙（直接应对 `unsafe-gap` 与无灯横道礼让）；并从横向车流集体制动/通行节奏辅助估计路口放行窗口。<br>• **L2 轻量确定性视觉技能（`RgbCvTrafficSkill`，OpenCV <2ms，0 VLM）**：有 RGB 时，检测图像上半区红/绿高亮点斑（支持晴天与雨夜）、路面斑马线周期性白条纹、施工橙色围挡/锥桶色块、红白停牌区域，输出带置信度的语义读数。<br>• **L3 极少量异步 VLM 兜底（`RareVlmOracleSkill`，目标 <2% 帧）**：**仅在** L1/L2 置信度低且进入高风险语义事件（疑似信控/护学/停牌路口首次接近、未知围挡阻路、卡滞 >4s）时触发本地 vLLM 单帧识别，返回结构化 JSON 事实并缓存数秒。 |

### 物理坐标系与动力学关键约束（已从源码核实）

- **CityNav 世界坐标系**：水平面为 `(x, z)`，高度为 `y`；`yaw = 0` 指向 **`-Z`**，`forward(yaw) = [sin(yaw), -cos(yaw)]`，`right(yaw) = [cos(yaw), sin(yaw)]`（见 [math.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/math.mjs#L5-L7)）。所有矢量场、Frenet 切法向、LiDAR 射线投影必须严格统一到此右手 XZ 约定。
- **底层动作空间**：`action = [throttle ∈ [-1,1], turn ∈ [-1,1], brake ∈ {0,1}]`，经由环境控制延迟队列 `delayMs`（0–300ms）与路面牵引力 `traction`（雨/雪/暴风衰减）转化为 `(speed, yawRate, sideSpeed)`（见 [domain.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/domain.mjs#L88-L106)）。
- **机型差异**：`go2` (`r=0.46m, v_max=1.85`), `b2` (`r=0.60m, v_max=2.35`), `g1` (`r=0.34m, v_max=1.65`)，矢量场安全半径与控制增益需按机器人半径与速度上限参数化，天然支持多机型泛化。

---

## 需要你确认的关键设计决策（User Review Required）

> [!IMPORTANT]
> **决策 1：无渲染（Headless）批量训练时如何处理「红绿灯 / 停牌 / 护学横道」观测缺口？**
>
> CityNav 的 1,545 条训练 Episode 默认在无 UE5 渲染的 Node Headless 模式下极速运行（无 RGB 图像）。在真实物理世界中，红绿灯颜色与停牌文字必须靠视觉（RGB）或路侧 V2X 获取，纯 LiDAR 无法看到静止灯色。
>
> **建议方案（双轨诚实设计）**：
> - **默认训练轨（`strict_physical`）**：仅用 `LiDAR + IMU + GPS + Route`，0 额外先验；重点进化所有几何定位、弯道贴合、动态行人/群组/骑行者/排队/遮挡/狭窄会车、雨雾抗噪、无灯横道车流间隙等技能。
> - **可选语义决策训练轨（`train_noisy_v2x_proxy` — 仅限训练集，测试/评测期硬断言禁用）**：为让「红灯驻留」「停牌 0.5s 停稳」「护学等待」等**上层代码决策技能**也能在无渲染训练集上高速进化，在训练适配器中提供一个模拟真实摄像头特性的**噪声视觉代理**（仅在前方 `< 15m`、视角 `86°` 内、叠加 150ms 延迟与雨雾丢检概率输出近似灯色/标志）；而在 UE5 真实渲染推理（`--native`）中强制关闭该代理，100% 切换为 `RgbCvTrafficSkill + RareVlmOracleSkill`。
>
> 请确认是否同意这一双轨设计，或是否希望完全纯传感器无代理训练？

> [!IMPORTANT]
> **决策 2：本地开源 vLLM 模型选型与 GPU 分配**
>
> 已核实本机配置 **4× RTX 4090 (48GB)**，且 `/usr/local/bin/vllm` 已安装，本地已有多个多模态/编码强模型：
> - **推荐主力模型（一机两用）**：`/inspire/hdd/global_public/models/Qwen3.6-35B-A3B-W8A8`（已确认 `Qwen3_5MoeForConditionalGeneration`，**原生支持 Vision + 强代码推理**，W8A8 MoE 激活参数仅 3B，单张 48GB 4090 即可高速部署！既可作为离线技能进化的 **Code Architect**，也可作为线上极少量兜底的 **VLM Oracle**）。
> - **轻量视觉备选**：`/inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-7B-Instruct` 或 `Qwen3.5-9B`（显存占用仅 ~16–20GB，单帧推理 <250ms，适合与 UE5 渲染并行运行）。
> - **GPU 规划建议**：`GPU 0` 留给 UE5 CARLA 原生渲染（`--photo-gpu 0`），`GPU 3` 部署 vLLM 服务（端口 `8000`）。
>
> 请确认优先选用哪款本地模型（或双模型分离部署）。

> [!NOTE]
> **决策 3：仿真器适配器是否保持现有 `services/social/env.py` 零侵入？**
>
> 经核查，[worker.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/tools/social/worker.mjs#L44) 已经通过 `observePolicy()` 输出了完整的物理传感器元数据（`sampleTime`, `latencyMs`, `angleMin`, `angleStep`, `maxRange`, `mission.checkpoints`, `nextCheckpoint`），而 [env.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/services/social/env.py) 为适配扁平 Gym Dict 丢弃了这些字段。
>
> **建议方案**：**不修改任何现有仿真器核心代码**（零破坏性变更），在 `nav_cap/adapters/citynav_adapter.py` 中直接对接 `tools/social/worker.mjs`（并同时提供兼容 `CityNavSocialEnv` 的薄封装），完整保留物理传感器时间戳、LiDAR 角度元数据与必经点列表，同时严格保证推理期只读取 `result["observation"]`（以及可选的 `/eden/photo/frame` + `/eden/photo/sensors/`）。

---

## 系统总体架构（System Architecture）

### 1. 线上推理闭环（Default: 100% Code-Only @ 20 Hz；Optional: Rare-Event VLM < 2% 帧）

```mermaid
flowchart TD
    subgraph ENV["CityNav 仿真器 / 真实物理接口 (零真值泄露)"]
        S_RAW["原始物理观测<br/>LiDAR(91-361) · IMU(6D) · GPS(4D) · Route/Checkpoints<br/>(可选: 同步 RGB 960x540 + Depth 144x256)"]
    end

    subgraph PERC["Layer 1: 确定性感知技能层 (Perception Skills, <2ms)"]
        P1["StateEstimatorSkill<br/>EKF(IMU+GPS+运动学延迟) + LiDAR ScanMatch"]
        P2["LocalManifoldSkill<br/>Corner-Safe 路由样条 + LiDAR BEV EDT-SDF"]
        P3["DynamicTrackerSkill<br/>背景差分聚类 + SORT-2D + 涌现社交群组凸包"]
        P4["TrafficSemanticSkill<br/>L1 LiDAR横穿车流间隙 + L2 OpenCV红绿灯/斑马线"]
    end

    subgraph VLM_BOX["可选极少量 VLM 语义兜底 (仅 code+rare-vlm 模式, <2% 帧)"]
        VGATE{"不确定性 & 冷却门控<br/>(低置信路口/未知围挡/卡滞>4s)"}
        VLM["本地 vLLM (Qwen3.6-35B-A3B / Qwen2.5-VL-7B)<br/>异步输出结构化 SemanticFact JSON"]
    end

    subgraph CAP["Layer 2: 离线进化后的纯代码策略库 (Evolved Code-Only Policy, <1ms)"]
        ROUTER["SkillRouter (确定性分层状态机)"]
        SKILLS["版本化技能库 nav_cap/skills/<br/>巡航 · 急弯 · 窄道会车 · 群组绕行 · 排队跟随<br/>遮挡防鬼探头 · 路口门控 · 无灯间隙 · 脱困"]
        SAND["Harness 校验与参数裁剪<br/>(FieldParams Hard Clamping + Fallback)"]
    end

    subgraph FIELD["Layer 3: BEV 连续矢量场与非完整运动学执行 (<1.5ms)"]
        VF["矢量场合成 v(x,z,t)<br/>Manifold+EDT-SDF + Anisotropic Social Vortex + Gate"]
        RK4["RK4 流线积分 + 曲率自适应速度规划"]
        CTRL["延迟补偿 Pure-Pursuit / 差速映射<br/>输出 (throttle, turn, brake)"]
    end

    subgraph SHIELD["Layer 4: 独立底层安全护盾 (Safety Shield, <0.5ms)"]
        SH["LiDAR 碰撞锥急停 · 路沿/台阶防越界<br/>限速上限锁死 · 红灯/停牌硬驻留"]
    end

    S_RAW --> P1 & P2 & P3 & P4
    P1 --> P2 & P3
    P4 -.->|"仅不确定且有RGB时"| VGATE
    VGATE -.->|"触发(<2%)"| VLM
    VLM -.->|"缓存 SemanticFact"| P4
    P1 & P2 & P3 & P4 -->|"统一 WorldState"| ROUTER
    ROUTER --> SKILLS --> SAND
    SAND -->|"FieldParams"| VF
    P2 & P3 & P4 --> VF
    VF --> RK4 --> CTRL --> SH
    SH -->|"action = [throttle, turn, brake]"| ENV
```

### 2. 离线代码技能库进化闭环（利用 1,545 条训练 Episode + 300 条验证 Episode）

```mermaid
flowchart LR
    TRAIN["CityNav 训练集<br/>(1,545 Episodes: 标准/社会/极限/8种天气)"] --> ROLL["多进程 Headless 批量 Rollout<br/>(并行 worker.mjs, 百倍实时加速)"]
    REG["版本化技能库<br/>nav_cap/skills/ + skill_registry.json"] --> ROLL
    ROLL --> DIAG["自动化失败归因器 (Failure Forensics)<br/>按事件/社会指标聚类 + 生成紧凑 BEV 轨迹诊断报告"]
    DIAG --> ARCH["本地 Coding vLLM (Offline Policy Architect)<br/>诊断物理根因 -> 生成新技能 / 修复逻辑 / 调整路由"]
    ARCH --> GATE1["静态与单步沙箱校验<br/>AST 白名单 · 确定性 · 单步耗时 <5ms · 单元测试"]
    GATE1 -->|"未通过: 反馈报错"| ARCH
    GATE1 -->|"通过"| OPT["可选数值精调 (CMA-ES / 坐标搜索)<br/>优化矢量场与门控连续超参"]
    OPT --> GATE2["验证集 Pareto 晋升门控<br/>(300 Val Episodes + 回归集防退化)"]
    GATE2 -->|"指标提升且无回归"| REG
    GATE2 -->|"退化: 自动回滚并记录反例"| DIAG
```

---

## 详细代码落地计划（Proposed Changes）

所有新代码均组织在独立模块 `nav_cap/`、`configs/` 与 `scripts/` 下，保持对 CityNav 原有 `src/`、`services/`、`tools/` 的零破坏。

### 目录结构总览

```text
AL_Walker/
├── configs/
│   ├── nav_cap_default.yaml         # 默认物理感知、矢量场、护盾与运行模式配置
│   ├── evolution_config.yaml        # 离线进化超参（批量大小、训练集课程、vLLM 端点、晋升阈值）
│   └── vllm_models.yaml             # 本地开源模型路径与部署参数映射
├── scripts/
│   ├── serve_vllm.sh                # 一键启动本地 vLLM OpenAI 兼容服务（支持单卡/双卡）
│   ├── run_episode.py               # 单 Episode 调试运行与轨迹/BEV 诊断导出
│   ├── run_benchmark.py             # 全量/分组（train/val/test/social/native）自动化评测
│   └── evolve_skills.py             # 离线技能库迭代进化主入口
└── nav_cap/
    ├── __init__.py
    ├── types.py                     # 统一数据结构（RawSensorBundle, WorldState, FieldParams, SemanticFact）
    ├── adapters/
    │   ├── __init__.py
    │   ├── citynav_adapter.py       # 零 GT 物理适配器（直连 worker.mjs + 可选原生 UE5 HTTP + 训练期可选噪声代理）
    │   └── gym_wrapper.py           # 兼容现有 CityNavSocialEnv 的策略适配器
    ├── perception/
    │   ├── __init__.py
    │   ├── state_estimator.py       # EKF (IMU+GPS+运动学延迟) + 2D LiDAR 扫描匹配 + 卡滞/打滑估计
    │   ├── local_manifold.py        # Corner-Safe 路由样条 + Frenet 投影 + LiDAR 滚动占据栅格与 EDT-SDF
    │   ├── dynamic_tracker.py       # LiDAR 跳变聚类 + 背景差分 + SORT-2D 卡尔曼跟踪 + 涌现群组凸包
    │   ├── traffic_semantic.py      # L1 LiDAR 横穿车流间隙 + L2 OpenCV RGB 信号/斑马线/围挡检测
    │   ├── rare_vlm_oracle.py       # L3 异步事件门控 VLM 语义顾问（调用本地 vLLM，严格限频与超时兜底）
    │   └── pipeline.py              # 串联 4 大感知技能输出标准 WorldState
    ├── field/
    │   ├── __init__.py
    │   ├── manifold_field.py        # 弯道切向流形引导 + LiDAR EDT-SDF 边界势场
    │   ├── social_field.py          # 各向异性社交排斥 + 速度感知切向环流 Vortex + 群组凸包整体绕行
    │   ├── gate_field.py            # 红灯/护学平滑刹停门控 + 停牌 0.5s 停稳状态机 + 无灯间隙门控
    │   └── streamline_controller.py # 场叠加 + RK4 流线积分 + 曲率降速 + 延迟补偿非完整 [throttle, turn, brake] 映射
    ├── skills/
    │   ├── __init__.py
    │   ├── base.py                  # Skill 基类、声明式元数据与纯代码契约
    │   ├── registry.py              # 版本化技能注册表与热加载器（配合 skill_registry.json）
    │   ├── seed_skills.py           # 10 个物理先验种子技能（巡航/急弯/窄道会车/群组绕行/排队跟随/遮挡防鬼探头/横道门控/脱困/雨雪防滑/终点收敛）
    │   └── evolved/                 # 离线进化自动产出并校验通过的增量技能模块存放目录
    ├── harness/
    │   ├── __init__.py
    │   ├── api_primitives.py        # 暴露给技能代码的受控只读查询与 FieldParams 下发原语
    │   ├── sandbox.py               # AST 静态安全白名单、确定性检查、10ms 超时与参数硬裁剪
    │   ├── policy_engine.py         # 确定性 SkillRouter、Fallback 降级与策略主控器
    │   └── safety_shield.py         # 独立底层高频安全护盾（LiDAR 碰撞锥、路沿越界、限速、硬停车锁）
    ├── evolution/
    │   ├── __init__.py
    │   ├── rollout_pool.py          # 多进程并行无头仿真采样池（带课程分桶：标准/社会/极限/天气）
    │   ├── failure_forensics.py     # 自动失败聚类与紧凑物理轨迹诊断器（BEV ASCII + 传感器/规则时间线）
    │   ├── llm_architect.py         # 本地 vLLM 代码策略架构师（Prompt 模板、代码补丁解析、自修复循环）
    │   ├── param_tuner.py           # 基于验证集的轻量连续超参优化（Coordinate / Evolutionary Search）
    │   └── evolution_loop.py        # 端到端离线迭代进化、回归测试与 Pareto 晋升管理器
    └── eval/
        ├── __init__.py
        ├── metrics.py               # 完整指标汇总（SR, SPL, Score, Critical, PersonalSpace, GroupIntrusions, TTC, Jerk, Hz, VLM%）
        ├── benchmark_runner.py      # 批量评测、消融对比（Code-Only vs Code+RareVLM vs No-Vortex vs No-SDF）
        └── bev_exporter.py          # 导出可供 task/bev.html 同款交互回放的 BEV 矢量场与轨迹 JSON
```

---

### Component 1: 统一数据契约与零真值仿真适配器 (`nav_cap/types.py`, `nav_cap/adapters/`)

#### [NEW] `nav_cap/types.py`
定义贯穿感知、策略、矢量场与安全护盾的严格强类型数据结构（使用 `@dataclass(slots=True)` 保证 20 Hz+ 极低开销）：

```python
@dataclass(slots=True)
class RawSensorBundle:
    sim_time: float
    step_dt: float
    robot_id: str                       # "go2" | "b2" | "g1"
    route: np.ndarray                   # (N, 2) float32 world XZ polyline
    checkpoints: np.ndarray             # (M, 2) float32 ordered checkpoints
    next_checkpoint: int
    # LiDAR (物理观测：无标签)
    lidar_valid: bool
    lidar_ranges: np.ndarray            # (K,) float32 meters
    lidar_angle_min: float
    lidar_angle_step: float
    lidar_max_range: float
    lidar_sample_time: float
    # IMU & GPS (带物理噪声/延迟/丢星)
    imu_valid: bool
    imu_ang_vel: np.ndarray             # (3,) [wx, wy, wz]
    imu_spec_force: np.ndarray          # (3,) [fx, fy, fz]
    imu_sample_time: float
    gps_valid: bool
    gps_pos: np.ndarray                 # (3,) [x, y, z]
    gps_sample_time: float
    # 可选原生视觉传感器（仅渲染模式存在）
    rgb: np.ndarray | None = None       # (540, 960, 3) uint8
    depth: np.ndarray | None = None     # (144, 256) float32 meters
```

#### [NEW] `nav_cap/adapters/citynav_adapter.py`
- 直接拉起 `node tools/social/worker.mjs` 子进程，并完整保留 `observation.mission.checkpoints`、`observation.sensors[*].angleMin/angleStep/maxRange/sampleTime/latencyMs`。
- 当传入 `endpoint="http://127.0.0.1:8771"` 时，复用 `services/social/env.py` 的同步帧校验协议（`X-CityNav-Frame`、`X-CityNav-Tick`、`sampleTick`）拉取同帧原生 UE5 `RGB + Depth + 361-ray LiDAR`。
- **物理合规守卫**：类内提供 `strict_physical: bool = True` 标志。测试/评估期强制禁用任何训练期辅助代理；`info` 里的 `events`/`social`/`score` **绝不传入策略的 `act(raw_obs)` 方法**，仅在 episode 结束后交给离线 `FailureForensics` 与 `metrics.py` 统计。

---

### Component 2: 物理感知技能重建层 (`nav_cap/perception/`)

#### [NEW] `nav_cap/perception/state_estimator.py`
解决现实中 **GPS 5Hz/250ms 延迟/建筑旁 1.8m 漂移/丢星** 与 **IMU 偏置+控制延迟** 问题：
- **状态向量**：$\mathbf{x} = [x, z, \psi, v, \omega, b_\omega]^\top$（含陀螺仪零偏在线估计）。
- **预热策略**：若首帧 `gps_valid == False`（`outdoor/wet/storm` 前 5 ticks），从 `route[0]` 与 `heading(route[0], route[1])` 初始化先验并标记 `pose_initialized_from_route=True`，待首帧 GPS 到来后平滑收敛。
- **预测步（20 Hz）**：使用机器人动作延迟队列估计值 + IMU `angularVelocity[1]`（俯仰补偿）与纵向加速度做运动学更新。
- **更新步**：
  1. **GPS 异步延迟补偿更新**：用 `gps_sample_time` 回溯历史状态缓存计算残差，使用 Huber/Mahalanobis 门控抑制建筑旁突跳多径漂移；
  2. **2D LiDAR 帧间扫描匹配（Correlative Scan-Matching / 轻量 ICP）**：从局部静态点云配准得到高精度短时位移 $(\Delta x, \Delta z, \Delta\psi)$，在 GPS 丢星或漂移期充当主里程计。
- **卡滞与摩擦估计**：维护滑动窗口位移，计算 `stuck_duration_s`（非主动等待状态下位移 <0.15m 持续时长）及 `speed_tracking_ratio`（实际速度 / 期望速度，用于感知雪地/雨天低抓地力）。

#### [NEW] `nav_cap/perception/local_manifold.py`
将 `task/bev.html` 的道路流形思想升级为**真实城市人行道防切弯流形 + LiDAR 真实 SDF**：
- **Corner-Safe 分段流形**：对 `mission.route` 的转角点仅施加 `r_fillet ∈ [0.35m, 0.85m]` 的紧凑圆角（确保不切入机动车道 `jaywalk` 也不切进街角建筑），按当前活跃航段（受 `checkpoints[next_checkpoint]` 顺序约束）弧长重采样，计算 `s, signed_d, tx, tz, nx, nz, kappa_ego, kappa_ahead_6m, next_turn_dist, next_turn_angle`。
- **局部滚动 BEV 占据图 & EDT-SDF**：
  - 以机器人为中心维护 `20m × 20m`（`0.15m/cell`，`134×134` 网格）的指数衰减局部占据概率图（区分持久静态障碍 vs 瞬态动态点）；
  - 使用 `scipy.ndimage.distance_transform_edt` 在 <0.6ms 内算出真实静态环境的欧氏距离场 `sdf_grid` 及归一化梯度 `(gx, gz)`；
  - 沿当前流形法向左右射线扫描算出真实可通行走廊宽度 `(left_clear_m, right_clear_m)` 与前方最窄瓶颈宽度 `corridor_width_ahead_m`。

#### [NEW] `nav_cap/perception/dynamic_tracker.py`
纯几何 2D LiDAR 多目标检测、跟踪与**涌现社交群组识别**（0 神经网络，<1ms）：
- **背景差分 + 极坐标聚类**：过滤落在持久静态占据网格内的 LiDAR 击中点，对前景点按极坐标跳变阈值（$\Delta r > 0.35\text{m}$ 或欧氏距离 $> 0.45\text{m}$）聚类。
- **轻量 SORT-2D 卡尔曼跟踪**：用 `scipy.optimize.linear_sum_assignment` 进行帧间关联，每目标用常速度卡尔曼滤波估计 `(x, z, vx, vz, speed, heading, radius)` 及相对自车的精确解析 **TTC**（对齐 `SocialMetrics` 公式）。
- **目标类型启发式估计**：根据点云包络弦长与速度分布粗分为 `PED` / `BIKE` / `VEH` / `STATIC_TEMP`（如临时施工围挡/锥桶）。
- **涌现群体检测（`EmergentGroupSkill`）**：对距离 `< 1.8m` 且速度差 `< 0.5m/s`（或均接近静止如交谈圈 `chat-circle`、排队 `cafe-line`）的行人聚类，输出 `SocialGroupHull(center, endpoints, radius, member_count)`，直接避免机器人穿行人群触发 `group-cut`。

#### [NEW] `nav_cap/perception/traffic_semantic.py` & `rare_vlm_oracle.py`
三层语义感知架构（推理期严格控制 VLM 占比 < 2%）：
- **L1 `LidarCrossTrafficSkill`（纯代码，无 RGB 亦可用）**：检测与当前路线方向近似垂直（夹角 $60^\circ\sim120^\circ$）的运动车辆/骑行者流，估计「前方疑似横道入口距离」「横穿车辆最近到达时间（PET/Gap）」「横向车流是否正在停车让行」。
- **L2 `RgbCvTrafficSkill`（OpenCV 纯代码，<2ms，有 RGB 时启用）**：
  - 针对图像上方灯杆 ROI 做 HSV + 亮度对比度分割，检测红/绿灯亮斑并做多帧时序投票去抖；
  - 针对地面近景 ROI 检测斑马线周期性高对比白条纹（1D FFT / 投影峰检测）判断横道边界；
  - 检测高饱和橙色施工围挡/锥桶与红色八角形停牌区域，输出 `confidence ∈ [0, 1]`。
- **L3 `RareVlmOracleSkill`（可选，仅 `code+rare-vlm` 模式）**：
  - **严格门控触发条件**（满足其一且距上次调用超过冷却时间 `cooldown_s = 3.5s`）：
    1. 首次进入疑似路口/横道前 `2.5–10m` 且 L2 置信度 `< 0.65`；
    2. 前方 `4m` 内出现未知非行人静态阻挡（疑似施工区/装卸区/护学栅栏）；
    3. 非等待状态下卡滞 `stuck_duration_s > 4.0s` 且纯代码脱困未生效。
  - **非阻塞异步协议**：后台线程请求本地 vLLM（OpenAI Vision API，`max_tokens=128`，`temperature=0.0`，超时 `2.0s`），推理期间快回路维持安全保守减速，绝不阻塞 20 Hz 控制；若超时或服务不可用自动降级为纯代码模式。
  - 输出强制 Pydantic/JSON Schema 校验的 `SemanticFact`，附带 TTL 有效期（如信号灯 2.0s、静态施工区 10.0s）。

---

### Component 3: BEV 连续矢量场与非完整运动学执行器 (`nav_cap/field/`)

完整继承 `task/bev.html` 的流形+SDF+环流+门控数学框架，并针对真实室外机器人的非完整动力学与 CityNav 规则做关键工程化升级：

#### [NEW] `nav_cap/field/manifold_field.py`
- 沿 Corner-Safe 路线样条混合局部切向 $\mathbf{t}(s)$ 与自适应前瞻锚点（随前方曲率 $\kappa_{\text{ahead}}$ 缩短前瞻弧长）；
- 叠加两级法向约束：
  1. 路线走廊恢复力（保持在 `lateral_bias` 偏置线上，右侧通行或让行靠边）；
  2. **真实 LiDAR EDT-SDF 边界排斥梯度** $-\nabla \text{SDF}(x, z)$（当距真实墙体/花箱/围挡/路沿小于 `robot_radius + wall_margin` 时指数增强，彻底杜绝碰静态障碍与切弯越界）。

#### [NEW] `nav_cap/field/social_field.py`
- **各向异性个人空间势场**（与 [social-metrics.mjs](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/src/social-metrics.mjs#L29-L34) 的前向 `0.9m` / 侧后 `0.35m` 椭圆对齐）：在行人运动前方扩大排斥权重，避免切入行人正面；
- **速度感知切向环流（Velocity-Aware Social Vortex）**：
  - 环流方向 $s_i \in \{+1, -1\}$ 不再只看障碍物偏左还是偏右，而是综合考虑：（a）**优先从横穿行人后方绕行**（与行人速度方向反向切出，极大降低 `personal-space` 与 `nearbyHumanSlowdown`），（b）避开 LiDAR 狭窄路沿一侧（向 `left_clear_m / right_clear_m` 更宽侧绕行），（c）迎面会车默认右行（Keep-Right 社交共识）以防双人左右摇摆死锁！
- **群组凸包整体排斥场**：对 `SocialGroupHull` 施加线段胶囊排斥 + 统一侧向绕行环流，严禁穿过两人之间（杜绝 `group-cut`）。

#### [NEW] `nav_cap/field/gate_field.py`
- **红灯 / 护学横道门控**：停止线前方 $[s_{\text{stop}} - L_{\text{brake}}, s_{\text{stop}}]$ 沿道路切向平滑衰减至 0；
- **停牌（`FULL_STOP`）驻留状态机**：进入停止线前 `<1.5m` 强制减速至 `<0.08m/s` 并计时 `>= 0.55s`（略高于规则要求 `0.45s`），确认停稳后解锁通行；
- **无灯横道间隙门控（`YIELD`）**：当 L1/L2 检测到横穿来车预计到达横道时间 `PET < 2.8s` 或横道被占时，在入口前柔和驻留，车流出现安全间隙后平稳通过。

#### [NEW] `nav_cap/field/streamline_controller.py`
- **RK4 流线积分**：以当前估计位姿为起点，用 4 阶 Runge-Kutta 沿合成场 $\mathbf{v}(x, z, t)$ 前向积分 12–20 步（步长 $\Delta t = 0.08\text{s}$），生成短时域平滑局部流线；
- **非完整运动学与延迟补偿跟踪**：
  - 选取流线上自适应前视点计算期望航向误差 $\Delta\psi$ 与期望线速度 $v_{\text{des}}$；
  - 结合 `robot` 机型参数（`go2/b2/g1` 的 `speed/turn/radius`）与 EKF 估计的抓地力/航向角速度，做 PD 航向控制（含航向误差大时原地/低速先转向再加速的 **Brake-Turn 机制**，应对 90° 急弯与窄巷掉头）；
  - 施加纵向加速度与加加速度（Jerk）限幅，最终映射为合法指令 `action = [throttle, turn, brake]`。

---

### Component 4: 纯代码技能库、确定性 Harness 与底层安全护盾 (`nav_cap/skills/`, `nav_cap/harness/`)

#### [NEW] `nav_cap/skills/seed_skills.py` & `registry.py`
面向 CityNav 的 18 类社会交互场景、4 类横道规则与 8 种天气域，设计 **10 个高内聚、可独立进化的纯代码种子技能**（全部以标准 Python 模块注册到 `skill_registry.json`）：

1. `ManifoldCruiseSkill`：常规流形巡航与曲率前瞻降速；
2. `SharpCornerManeuverSkill`：90° 急弯与连续折弯的紧凑前瞻、低速对准与防切弯；
3. `NarrowCorridorYieldSkill`：窄道迎面会车（`S01`）/ 瓶颈交替通行（`S16`）靠右礼让、必要时短暂停靠让出侧向净空；
4. `OvertakeAndFollowSkill`：同向慢行行人（`S02`）与排队队尾（`S05`/`S18`）的空间判定——宽道平稳超越、窄道保持安全车距跟行；
5. `SocialGroupDetourSkill`：同行群体（`S04`）与交谈圈（`S14`）整体外侧绕行，绝不穿插；
6. `CrossflowNegotiationSkill`：交叉/双向人流（`S03`/`S11`）从人流后方绕行与间隙汇入；
7. `OcclusionCreepSkill`：拐角/停放厢货/立柱盲区（`S06`）通过 LiDAR 视距突变检测遮挡边缘并提前降速防“鬼探头”；
8. `CrosswalkRuleSkill`：信控红绿灯（`S07`）、停牌 0.5s 驻留、护学横道、无灯横道来车间隙（`S08`）统一门控；
9. `AdverseWeatherSkill`：根据 EKF 速度跟踪残差、LiDAR 有效点率与 GPS 漂移程度自动收紧安全半径、降速并提前制动（应对雨夜/暴风/暴雪/浓雾）；
10. `AntiFreezeRecoverySkill`：非红灯等待状态下卡滞超时后的有序脱困（增大环流偏向空旷侧、必要时小幅低速倒车重规划，杜绝死锁超时）。

#### [NEW] `nav_cap/harness/sandbox.py`, `api_primitives.py`, `policy_engine.py`, `safety_shield.py`
- **`AstSandbox`**：解析所有离线进化生成的新技能代码，禁止 `import`（仅允许注入 `math` 与白名单只读原语）、禁止 `eval/exec/open/__dunder__`、禁止无界 `while` 循环；执行限时 `5 ms`，异常自动降级至 `FallbackSkill`。
- **`FieldParams` 硬裁剪**：对技能输出的 `v_max, k_tangent, k_boundary, k_repulse, w_vortex, social_radius, lateral_bias, stop_line_active` 等参数做严格物理区间裁剪。
- **`SafetyShield`（最后一道确定性防线）**：独立于上层技能与矢量场，直接读原始 LiDAR 扫描扇区：
  - 前向碰撞锥（`±35°`, 距离 `< robot_radius + 0.35m + v*0.45s`）急停拦截；
  - 区域/横道限速硬上限（如横道内严守 `<= 1.05 m/s`，普通区 `<= 1.85 m/s`，杜绝 `speeding`）；
  - 当检测到明确红灯/护学关闭或停牌未停稳且距停止线 `< 1.0m` 时硬锁 `brake = True`。

---

### Component 5: 基于本地开源 vLLM 与训练集的离线技能进化引擎 (`nav_cap/evolution/`, `scripts/serve_vllm.sh`)

#### [NEW] `scripts/serve_vllm.sh`
一键以 OpenAI 兼容 API 启动本地开源 vLLM 服务（默认使用 `/usr/local/bin/vllm` + `GPU 3`，端口 `8000`）：
```bash
CUDA_VISIBLE_DEVICES=3 /usr/local/bin/vllm serve \
  /inspire/hdd/global_public/models/Qwen3.6-35B-A3B-W8A8 \
  --served-model-name coap-architect \
  --host 127.0.0.1 --port 8000 \
  --gpu-memory-utilization 0.85 --max-model-len 16384
```
（同时在 `configs/vllm_models.yaml` 提供 `Qwen2.5-VL-7B-Instruct` 与 `Qwen3.5-9B` 轻量预设。）

#### [NEW] `nav_cap/evolution/rollout_pool.py` & `failure_forensics.py`
- **课程化训练集采样**（充分利用 CityNav 1,545 条训练 Episode）：
  - Stage 1（几何与基础规则）：`ideal` + `outdoor` 标准路线子集（100 eps）；
  - Stage 2（社会交互攻坚）：全部 83 条训练集社会导航 Episode（覆盖 18 类交互）+ 22 条极限挑战 Episode；
  - Stage 3（极端天气与鲁棒性）：覆盖 `wet / night / fog / storm / blizzard / storm-night` 的分层抽样（200 eps）。
- **自动化失败归因器**：对每条失败或低分轨迹提取事故前 3 秒的**物理诊断切片**——包含：事故类型（`collision-pedestrian / group-cut / personal-space / jaywalk / timeout / ...`）、当时激活的技能名称、局部 BEV ASCII 态势图（标注路线、LiDAR 墙体、跟踪到的动态障碍矢量与机器人流线）、EKF 与速度遥测曲线，压缩为 <1,200 tokens 的结构化案例报告。

#### [NEW] `nav_cap/evolution/llm_architect.py`, `param_tuner.py`, `evolution_loop.py`
- **进化主循环**（支持 `--iterations N` 断点续跑）：
  1. 批量跑当前 `skill_registry.json` 在当前课程 batch 上的指标，统计 Top-3 失败模式集群；
  2. 将 Top 失败集群的 3–5 个代表性物理诊断切片 + 当前相关技能源码 + API 契约送入本地 Coding vLLM；
  3. vLLM 输出候选修改（修改现有技能逻辑 / 新增专用子技能 / 调整 Router 触发优先级），经过 `AstSandbox` + 单元测试 + 快速语法/性能门控（若报错自动带 traceback 重试最多 3 次）；
  4. 对通过沙箱的候选版本在**固定验证集（Val split 300 eps 的分层锚定集 + 历史已解决回归集）**上并行评测；
  5. **Pareto 单调晋升准则**：仅当综合得分 $J = 100\cdot\text{SR} + 0.5\cdot\text{MeanScore} - 15\cdot\text{CriticalRate} - 5\cdot\text{PS\_Sec} - 8\cdot\text{GroupCut} + 10\cdot\text{SPL}$ 严格提升且未引起已解决回归集退化时，将新版本提交到 `nav_cap/skills/evolved/` 并更新 `skill_registry.json`（保留完整 Git/JSON 版本快照与进化日志）；
  6. 每隔 3 轮代码结构进化，插入 1 轮无梯度数值优化（`param_tuner.py`），精细校准矢量场与各技能的连续物理阈值。

---

### Component 6: 评测基准、消融实验与 BEV 可视化回放 (`nav_cap/eval/`)

#### [NEW] `nav_cap/eval/metrics.py`, `benchmark_runner.py`, `bev_exporter.py`
- **统一评测指标**：
  - 任务完成：`Success Rate (SR)`, `SPL`, `Timeout Rate`, `Mean Safety Score`；
  - 规则合规：`Critical Violation Rate`（碰撞/闯红灯/停牌/横穿机动车道/施工区），分项违规计数；
  - 社交质量：`Personal Space Person-Seconds`, `Group Intrusions`, `Min Surface Clearance`, `Min TTC`, `Near Misses`, `Nearby Human Slowdown`；
  - 运动与系统效率：`Mean Abs Accel`, `Mean Abs Jerk`, `Fast-Loop Mean/P95 Latency (ms)`, **`VLM Call Rate (% frames)`**, `Fallback Rate`。
- **关键消融实验一键脚本**：
  1. Pure Manifold + SDF（无 Social Vortex） vs. 完整矢量场；
  2. 初始种子技能库（Iteration 0） vs. 训练集离线进化后技能库（Iteration K）在 **未见 Test 集（908 eps，含 7 个原生街区 325 eps）** 上的零样本泛化对比；
  3. **100% Code-Only** vs. **Code + Rare-VLM (<2% 帧)** 在原生 UE5 写实街景（含 `native-01-s07` 信控横道等）上的实测对比。
- **BEV 诊断可视化**：`bev_exporter.py` 将真实运行中的 LiDAR SDF、估算流形、跟踪障碍、矢量场箭头、RK4 流线与激活技能轨迹导出，便于在浏览器中直接复盘任意 Episode 的微观决策细节。

---

## 分阶段落地里程碑（Phased Execution Roadmap）

| 阶段 | 核心交付物 | 验证目标 |
|---|---|---|
| **M1：物理适配器与数据契约** | `types.py`, `citynav_adapter.py`, `gym_wrapper.py`, `configs/nav_cap_default.yaml` | 零 GT 泄露打通 `worker.mjs` 与可选 UE5 原生端点；正确处理 `t=0` 传感器预热与 `checkpoints` |
| **M2：物理感知技能重建层** | `state_estimator.py`, `local_manifold.py`, `dynamic_tracker.py`, `traffic_semantic.py` | EKF+ScanMatch 在 `outdoor/fog/wet` 稳定跟踪位姿；EDT-SDF + SORT-2D + 群组凸包单步 <2ms |
| **M3：BEV 矢量场与运动学控制** | `manifold_field.py`, `social_field.py`, `gate_field.py`, `streamline_controller.py` | 无需 LLM，纯矢量场跑通标准/弯折/动态障碍场景，无切弯、无死点、平滑转弯 |
| **M4：种子技能库、Harness 与安全护盾** | `seed_skills.py`, `registry.py`, `sandbox.py`, `policy_engine.py`, `safety_shield.py` | AST 沙箱 100% 拦截非法代码；纯代码基线跑通 `train`/`val` 抽样并产出 Iteration-0 基准报告 |
| **M5：离线 vLLM 技能库进化闭环** | `serve_vllm.sh`, `rollout_pool.py`, `failure_forensics.py`, `llm_architect.py`, `evolution_loop.py` | 在训练集上完成多轮自动化失败诊断→代码进化→验证集晋升，验证指标单调提升 |
| **M6：UE5 原生视觉接入与 Rare-VLM 评测** | `rare_vlm_oracle.py`, `benchmark_runner.py`, `bev_exporter.py` | 在 UE5 原生测试街区（`native-01..07`）完成 Code-Only vs. Code+Rare-VLM (<2% 帧) 闭环实测与全量指标报告 |

---

## 验证计划（Verification Plan）

### 自动化单元测试与集成检查
1. **适配器与零真值隔离测试**：
   ```bash
   source tools/eden/env.sh
   PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:." "$EDEN_PY" -m pytest tests/nav_cap/test_adapter_and_perception.py -v
   ```
   验证：`RawSensorBundle` 不含任何 GT 字段；`outdoor/fog` 首帧 `available=false` 无 NaN/崩溃；EKF 在 GPS 丢星 2s 内误差受控；SORT-2D 正确聚出同行群组凸包。
2. **矢量场数学与沙箱安全测试**：
   ```bash
   PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:." "$EDEN_PY" -m pytest tests/nav_cap/test_field_and_sandbox.py -v
   ```
   验证：90° 急弯流线不越界；正对障碍物因 Vortex 无局部死点；AST 沙箱 100% 拒绝 `import os`、`exec`、死循环；`SafetyShield` 在前方 `0.6m` 突然出现障碍时强制 `brake=True`。
3. **纯代码基线与单步性能验收（Headless）**：
   ```bash
   PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:." "$EDEN_PY" scripts/run_benchmark.py \
     --split val --mode code-only --workers 8 --output .eden/results/nav_cap/val-iter0
   ```
   验收标准：纯代码策略单步耗时 P95 `< 5 ms`，`VLM Call Rate = 0.0%`，零运行时崩溃。
4. **离线技能库进化冒烟与实跑验证**：
   ```bash
   bash scripts/serve_vllm.sh --gpu 3 --port 8000
   PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:." "$EDEN_PY" scripts/evolve_skills.py \
     --config configs/evolution_config.yaml --iterations 5
   ```
   验收标准：自动生成失败诊断报告、沙箱拦截与自修复正常、至少产生 1 次在 Val 锚定集上通过 Pareto 晋升门控的技能更新。
5. **UE5 原生街区多模态闭环实测（Code-Only & Code+Rare-VLM）**：
   ```bash
   bash tools/visual/run.sh --native --photo-gpu 0 --port 8771
   PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:." "$EDEN_PY" scripts/run_benchmark.py \
     --episodes native-01-s01,native-01-s02,native-01-s04,native-01-s07,native-01-s08 \
     --endpoint http://127.0.0.1:8771 --mode code+rare-vlm \
     --output .eden/results/nav_cap/native-rare-vlm
   ```
   验收标准：同帧 RGB+Depth+LiDAR 闭环稳定运行，**`VLM Call Rate < 2.0%`**，成功识别原生 3D 红绿灯并合规通行。

### 手动核验项
- 用浏览器打开导出的 BEV 回放数据与 UE5 实时界面（`http://127.0.0.1:8771/`），肉眼检查急弯贴合、窄道迎面礼让、群组外侧绕行与红灯前平稳刹停的物理自然度。
