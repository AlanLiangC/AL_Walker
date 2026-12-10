# AL_Walker Code-Only-as-Policy（CoaP v36）架构

**CoaP v36** 是 CityNav 与 ABotN-Bench 共用的导航策略。两套基准共用感知、AST 技能、光滑轨迹簇和安全护盾四层决策核心。CityNav 提供机载传感器与 Track A/B/C 引导，ABotN-Bench 从 3DGS RGB-D、里程计和任务目标生成在线地图与 A\* 路径。

---

## 1. 框架定位、设计原则与坐标系约定

### 1.1 核心定位：Code-Only-as-Policy（CoaP）
CoaP 将城市社交导航拆解为**离线代码进化**与**在线纯代码闭环**两个解耦阶段：
- **在线默认模式（`code-only`）**：每步通过 AST 沙箱编译的 Python 技能、多时域光滑轨迹簇和确定性安全护盾完成控制，LLM/VLM 调用次数为 0。v36 的种子库包含 32 项技能。
- **在线混合模式（`code+rare-vlm`）**：保持相同快回路，仅在低置信度模糊路口、未知静障或长期卡滞时以非阻塞异步线程触发极低频本地 VLM（`< 2%` 帧），且 VLM 仅输出结构化语义事实 `SemanticFact`（严禁直接输出底盘控制动作）。
- **零真值泄漏原则**：由 [`CityNavPhysicalAdapter`](../nav_cap/adapters/citynav_adapter.py) 强制隔离仿真器内部状态，任何策略技能与规划器均无法访问行人真值坐标、信号灯真值相态、NavMesh 边界或 Web Studio 专用的 `district_map` 街区底图元数据。

### 1.2 坐标系与机型物理规格
坐标系严格对齐 CityNav 物理引擎（[`nav_cap/types.py`](../nav_cap/types.py)）：
- **世界水平面 `XZ`**：`+X` 向东/右，`+Z` 向南/后，`+Y` 向上。
- **航向角 `yaw`**：`yaw = 0` 朝向 `-Z`；前向单位向量 `forward(yaw) = [sin(yaw), -cos(yaw)]`，右向单位向量 `right(yaw) = [cos(yaw), sin(yaw)]`。
- **路线 Frenet 切法向**：给定路线切向 `(tx, tz)`，俯视左法向为 `left_normal = (tz, -tx)`，右法向为 `(-tz, tx)`。跨轨偏置 `center_offset_m` 与技能横向偏置 `lateral_bias` 统一约定：**`> 0` 向左，`< 0` 向右**。
- **机载 2D LiDAR 扫描系**：视场 **`[-120°, +120°]`**（361 束射线），负角向左、正角向右；传感器安装于机器人中心前方 **`lidar_forward_offset = +0.368 m`**（正后方 `±120°..±180°` 为 120° 雷达盲区）。

| 机型 (`robot_id`) | 碰撞半径 `radius` | 最大前速 `speed` | 最大倒速 `reverse` | 最大角速 `turn` | 机身尺寸 (`L × W × H`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`go2`**（默认四足） | `0.46 m` | `1.85 m/s` | `0.95 m/s` | `2.60 rad/s` | `0.80 × 0.42 × 0.60 m` |
| **`b2`**（重载四足） | `0.60 m` | `2.35 m/s` | `1.12 m/s` | `2.20 rad/s` | `1.04 × 0.52 × 0.78 m` |
| **`g1`**（人形） | `0.34 m` | `1.65 m/s` | `0.72 m/s` | `2.35 rad/s` | `0.42 × 0.48 × 1.32 m` |

---

## 2. 完整输入 / 中间状态 / 输出数据契约

### 2.1 系统输入：`RawSensorBundle`（纯物理传感器观测）
[`RawSensorBundle`](../nav_cap/types.py) 是 CoaP 在每一控制步唯一允许接收的外部输入：

| 类别 | 字段名 | 类型 / 维度 | 物理语义与约束 | 严禁访问的真值 |
| :--- | :--- | :--- | :--- | :--- |
| **时钟与任务** | `sim_time`, `step_dt`, `robot_id`, `episode_id` | `float / str` | 当前仿真时间与步长（`ticks=2/3` 对应 `0.10s / 0.15s`） | 仿真内部时钟以外的状态 |
| **宏观导航与 Track A/B/C 协议** | `eval_track`, `route`, `macro_waypoints`, `guidance_level`, `corridor_width_m`, `guidance_hint`, `public_map_rgb` | `str`, `(N,2)`, `(K,2)`, `str`, `float`, `str`, `(256,256,3)?` | 统一三轨公平协议：`track-a`（`9.0m`）仅提供合法街角 `macro_waypoints`（严格在机动车道外）；`track-b`（`6.5m`）额外提供零真值 `256×256` 静态公开 OSM 风格 BEV 瓦片 `public_map_rgb` 与自然街区指令 `guidance_hint`；`track-c`（`1.8m`）提供精准参考线 | 真实人行道/斑马线多边形、NavMesh 边界、动态目标或信号相态（`public_map_rgb` 严格零动态/零信号真值） |
| **2D LiDAR** | `lidar_valid`, `lidar_ranges`, `lidar_angle_min`, `lidar_angle_step`, `lidar_max_range`, `lidar_forward_offset` | `(361,) float32` | 仅原始距离值（`-120°..+120°`，量程 `35m`），无语义类别标签、受视线遮挡与雨雾丢点影响 | 360° 全知障碍/行人列表 |
| **IMU** | `imu_valid`, `imu_ang_vel`, `imu_spec_force`, `imu_sample_time` | `(3,) float32` | 三轴角速度与比力测量（含域随机化偏置/延迟或 RTK 精确模式） | 无 |
| **GPS / RTK** | `gps_valid`, `gps_pos`, `gps_sample_time`, `gps_exact`, `gps_heading`, `gps_speed` | `(3,) float32`, `bool`, `float?` | 支持高精度 RTK（`exact=True`，20 Hz 零延迟）或带城市峡谷多径噪声与遮挡丢星的普通 GPS | 外部目标位置 |
| **相机与深度** | `rgb`, `depth`, `rgb_fov_deg` | `(H,W,3) uint8`, `(H_d,W_d) float32`, `float` | CityNav 支持同步前视 RGB 与 `144×256` 米制深度。ABotN 适配器将前视 RGB-D 交给决策核心，并用多视角观测更新在线地图。CityNav 无渲染模式下图像为 `None` | 语义分割真值、3D 框真值、红绿灯相态真值 |
| **在线建图摘要** | `online_astar_active`, `online_subgoal_left_rad`, `online_corridor_clear_m`, `online_detour_ratio`, `online_corner_bend_rad`, `online_loop_detected` 等 | `bool / float` | ABotN 适配器从在线地图生成局部子目标、净空、路口形状与重访状态 | 官方占据图、高度图、参考路径 |

> **Web 街区小地图隔离说明**：仿真器 `reset` 返回的 `districtMap`（建筑/道路/人行道/斑马线多边形）在适配器入口即被 `pop()` 存入 `adapter.district_map` 仅供前端 Canvas 渲染，**绝不写入 `RawSensorBundle`**。

### 2.2 感知重建中间态：`WorldState`
Layer 1 感知流水线将 `RawSensorBundle` 重建为结构化的 [`WorldState`](../nav_cap/types.py)，供后续三层消费：
- **`EgoState`**：自车位姿 `(x, z, y, yaw)`、线/角速度 `(speed, yaw_rate)`、防震荡卡滞时长 `stuck_duration_s`、**抗振荡遥测（`oscillation_score ∈ [0,1]`、`reversal_count_recent`、`net_progress_4s_m`、`revisit_heat`）**、GPS 丢星时长 `gps_dropout_s`、雷达最大量程占比 `lidar_dropout_ratio`、在线抓地力估计 `traction_est`、位姿置信度与机型几何参数。
- **`RoadGeometry`**：沿路线弧长 `s / total_length`、**三轨标识 `eval_track` 与当前激活合法街角目标 `macro_goal_x/z / macro_goal_dist_m / macro_wp_index / macro_wp_count`**、跨轨偏置 `center_offset_m`、航向误差 `heading_err_rad`、切法向 `(tangent_x/z, left_nx/z)`、曲率 `curvature_ego / max_curvature`、下个弯道 `next_turn_dist_m / next_turn_angle_rad`、活跃路段终点 `active_seg_end_x/z`、三向净空 `left/right/front_clear_m`、盲区遮挡边 `occlusion_edge_ahead / occlusion_dist_m`、引导宽度 `mission_corridor_width_m`、**3 点建筑立面距 `left/right_wall_dist_m`**、**前左右 `±28°` 占道净空 `front_left/right_clear_m`**、**平行机动车道观测 `veh_lane_ahead_m / veh_lane_side`**、**6–14 m 长视野 LiDAR 可通行通道与缺口漏斗（`long_clear_left/center/right_m`、`best_gap_left_rad`、`best_gap_width_m`、`best_gap_depth_m`、`ahead_deadend_risk`）**。
- **`TrafficLightState`**：信号状态 `state ∈ {RED, YELLOW, GREEN, STOP_SIGN, GUARD_CLOSED, YIELD_TRAFFIC, NONE}`、停止线距离 `dist_to_stop_line_m`、置信度 `confidence`、斑马线检出 `crosswalk_detected`、**斑马线水平质心 `crosswalk_center_u ∈ [-1, +1]`**、**过街持续时长 `in_crosswalk_s`**、**下视野沥青路缘侧向 `road_asphalt_side ∈ {-1, 0, +1}`**、施工区 `work_zone_ahead`、横向车流间隙 `cross_traffic_gap_s`、停牌停稳计时 `stop_sign_hold_elapsed_s / stop_sign_cleared` 及数据来源 `source`。
- **`NavGoal`**：当前激活目标（下一 `checkpoint` 或最终终点）的世界坐标、距离 `dist_m`、相对方位 `bearing_rad`、剩余路线弧长 `remaining_route_m` 及模式 `POINT / CHECKPOINT / APPROACH`。
- **`agents: list[TrackedAgent]`** 与 **`groups: list[SocialGroupHull]`**：多模态跟踪的动态/驻足目标（位置、速度、半径、自车系 `rel_forward / rel_left`、表面净距 `surface_dist_m`、解析 `ttc_s`、类别 `PED / BIKE / VEH / STATIC_TEMP`、迎面/横穿标记、`visual_confirmed`）以及涌现社交群组胶囊凸包。
- **底层几何场与传感器缓存**：密集路由流形 `manifold_samples (S, 8)`、滚动静态 `sdf_grid / sdf_grad_x / sdf_grad_z`、**衰减空间禁忌记忆 `taboo_points [(wx, wz, strength), ...]`（28s 衰减、最多 24 个死角/振荡锚点）**、原始 LiDAR 数组、3D Depth 中段投影点云 `depth_pts_fr (M, 2)`、开放视觉检出 `visual_detections`、可选 `vlm_fact` 与诊断字典（含 `water_hazard_ahead`）。

### 2.3 技能→规划参数总线：`FieldParams`
Layer 2 纯代码技能**禁止直接输出底层油门/转向**，只能通过 `api.set_field_params(**kwargs)` 调制 22 个有界高层控制参数（每次写入均执行 `clamp_safe` 边界保护）：

| 参数字段 | 合法范围 | 决策语义 |
| :--- | :---: | :--- |
| `v_max` | `[0.0, min(2.0, robot_max_speed)]` | 目标巡航速度上限（m/s） |
| `lateral_bias` | `[-2.6, +2.6]` | 相对路线中心线的目标横向偏置（m，`+` 左 / `-` 右） |
| `corridor_slack_m` | `[0.0, 4.8]` | 额外走廊横向自由度（供粗略走廊寻路、占道蛇形与群组绕行放宽硬走廊门控） |
| `social_radius` | `[0.55, 2.8]` | 轨迹簇舒适避让缓冲半径（m） |
| `k_tangent`, `k_lane`, `k_boundary`, `k_repulse`, `w_vortex` | `[0.0–0.3, 3.0–4.0]` | 路线/边界/排斥/旋涡权重（`k_repulse` 直接调制轨迹簇障碍代价，其余兼供 BEV 势场可视化） |
| `lookahead_scale` | `[0.4, 1.6]` | 前瞻距离缩放因子（弯道/占道时收紧至 `0.72–0.86`） |
| `exploration_temp` | `[0.0, 1.0]` | **严格合法集 Boltzmann 随机采样温度**（`0.0` 近人零抖动；`0.06–0.14` 日常自然步行变化；`0.42–0.78` 破振探索） |
| `horizon_scale` | `[0.8, 2.2]` | **多时域远视倍率**（将轨迹簇视野从 `2.4 m` 延展至 `4.3 m` + 滚动 SDF 两段延续 `~7.5 m`） |
| `commit_s` | `[0.4, 4.0]` | **时间承诺窗口（秒）**：保持已采样合法分支/缺口方向，防止逐帧随机抖动与左右翻摆 |
| `taboo_weight` | `[0.0, 4.0]` | 空间禁忌/重访死角排斥权重（阻止重复踩入同一死角） |
| `stop_line_active`, `stop_line_dist_m` | `bool`, `[-2.0, 99.0]` | 激活路口平滑制动速度斜坡 |
| `full_stop_hold`, `yield_wait` | `bool` | 显式交规红灯/停牌驻停 vs 动态礼让暂停 |
| `reverse_escape` | `bool` | 允许规划器在安全条件下触发后退绕障脱困 |
| `active_skill`, `mode_tag`, `reason` | `str` | 最终生效技能名、运行模态标签与可解释决策理由 |

### 2.4 系统输出：`ActionCommand` 与遥测
Layer 4 输出最终控制指令 [`ActionCommand`](../nav_cap/types.py)：
- **`throttle ∈ [-1.0, 1.0]`**：归一化前向/倒车油门（`< 0` 表示倒车）。
- **`turn ∈ [-1.0, 1.0]`**：归一化转向指令（`-1` 满左转，`+1` 满右转）。
- **`brake: bool`**：驻车制动开关（在 CityNav 引擎中 `brake=True` 会同时锁止线速度与角速度）。
- **`shield_triggered: bool` & `shield_reason: str`**：安全护盾是否介入及具体触发原因（如 `HARD_LIDAR_STOP`、`HARD_TTC_STOP`、`HARD_SIGNAL_STOP`）。
- 此外 `CodeOnlyPolicyAgent.telemetry()` 实时导出自车、道路、交通语义、命中技能链 `fired_skills`、当前技能源码、候选轨迹簇 `candidate_arcs` 与安全护盾状态，供 Web Studio 与离线失败取证消费。

---

## 3. 四层端到端架构与单步决策闭环

下图以 CityNav 的传感器与控制接口为例。ABotN 的观测、路线和航点接口见第 4.6 节。

```mermaid
flowchart TB
  OBS["输入: RawSensorBundle<br/>2D LiDAR (-120°~+120°) · IMU · GPS/RTK · Route/Guidance · 可选 RGB + Metric Depth"] --> L1

  subgraph L1["Layer 1 · 纯物理多模态感知流水线 (nav_cap/perception/pipeline.py)"]
    direction TB
    SE["1. StateEstimatorSkill<br/>RTK 快路径 或 延迟补偿 ICP+IMU+GPS<br/>抓地力 · 丢点率 · 双窗卡滞与抗振荡遥测"]
    LM["2. LocalManifoldSkill<br/>防切角样条 · 走廊缩放路点推进 · 22m 滚动 EDT-SDF<br/>3点建筑立面 · ±28°占道 · 6-14m 缺口漏斗 · 28s 空间禁忌"]
    OV["3. OpenVocabVisionSkill (独立子进程 GPU 3)<br/>Grounding-DINO-tiny 7类检出 + 3D Depth 反投影 + 信号灯 ROI 判色"]
    DT["4. DynamicTrackerSkill<br/>LiDAR 前景聚类 + 视觉 3D 确认 + SORT-2D 卡尔曼 + 解析 TTC + 涌现群组凸包"]
    TS["5. TrafficSemanticSkill + RareVlmOracleSkill<br/>L1 雷达车流 -> L2 GDINO + OpenCV (灯/斑马线质心/施工/水面/沥青路缘) -> L3 异步 vLLM"]
    SE --> LM --> OV --> DT --> TS
  end

  L1 -->|"WorldState"| L2

  subgraph L2["Layer 2 · AST 沙箱与分层技能决策 (nav_cap/skills & harness)"]
    direction TB
    CTX["SkillApiContext (9 只读观测原语 + 唯一写出口 set_field_params)"]
    ROUTE["按 priority 升序依次执行全部启用技能 (AstSandbox < 10ms/skill)<br/>10~18 巡航/限速/自然探索 -> 20~28 走廊/路缘/斑马线 -> 32~44 天气/弯道/远视缺口/占道<br/>-> 56~76 社交/贴肩/群组/骑行者 -> 82~90 施工/交规 -> 95~100 防振荡与安全脱困"]
    FB["异常熔断 -> FallbackSafeSkill 保守兜底"]
    CTX --> ROUTE --> FB
  end

  L2 -->|"FieldParams (clamp_safe)"| L3

  subgraph L3["Layer 3 · 导航骨干光滑轨迹簇规划器 (nav_cap/field/trajectory_lattice.py)"]
    direction TB
    HOLD["1. 停车/礼让平滑降速门控"]
    OBS_F["2. 障碍融合: LiDAR + 3D Depth + 运动体短时预测 + 5点群组胶囊 + 视觉锥桶"]
    ESC["3. 安全脱困状态机 (NONE -> BACKUP -> BYPASS)<br/>滚动静态 SDF 车尾检验 + 4.5s 近人倒车锁 + 自动换侧"]
    PP["4. U 型平底走廊 (Track A/B) / 精准追踪 (Track C) · 活跃路段防切角 · 偏置速率限幅"]
    LAT["5. 17+4 多时域圆弧簇 + SDF 两段远视 (~7.5m) + 严格合法集随机探索 + 硬走廊门控"]
    VEL["6. 曲率滞回 + 5重速度剖面 + 静障原地转向解锁 + 非对称加减速限幅"]
    HOLD --> OBS_F --> ESC --> PP --> LAT --> VEL
  end

  L3 -->|"原始 ActionCommand"| L4

  subgraph L4["Layer 4 · 独立确定性物理安全护盾 (nav_cap/harness/safety_shield.py)"]
    SH["0. 原始 LiDAR 10扇区闭合速率 TTC -> 0b. 车尾防撞 (-0.35m 偏置)<br/>1. 精确前保险杠管 (静障 brake=False 转向解锁) -> 1b. 3D Depth 硬刹<br/>2. VEH/BIKE/PED 分级 TTC (骑行者侧闪豁免) -> 2b. 视觉 PED/BIKE -> 2c. 水域硬刹<br/>3. 红灯/护学/停牌/横穿车流硬刹 -> 4. 路口与近人限速器"]
  end

  L4 -->|"最终安全 ActionCommand (throttle, turn, brake)"| ENV["CityNav 仿真/真机执行"]
  L4 -.->|"last_action & 交规驻停标志 intentionally_waiting"| SE
```

### 单步反馈闭环要点（[`CodeOnlyPolicyAgent.act`](../nav_cap/harness/policy_engine.py)）
1. **交规等待与滞停解耦**：只有当 `params.full_stop_hold == True` 且 `world.traffic.state ∈ {RED, GUARD_CLOSED, STOP_SIGN}` 时，才将 `intentionally_waiting = True` 反馈给下一帧的 `StateEstimatorSkill` 以暂停卡滞计时；社交礼让或障碍刹停**不暂停卡滞计时**，确保站立行人或占道堵死能按时进入绕障脱困。
2. **UI 参数热覆盖**：支持在 Web Studio 中通过 `set_field_overrides` 实时缩放 `v_max_scale` 或调整 `k_repulse / social_radius` 等参数，同样强制经过 `clamp_safe`。

---

## 4. Layer 1：纯物理多模态感知流水线详解

### 4.1 `StateEstimatorSkill`（[`state_estimator.py`](../nav_cap/perception/state_estimator.py)）
- **RTK 精确快路径（`obs.gps_exact == True`）**：直接读取精确位姿与速度，仍持续维护在线抓地力估计 `traction_est`（实测速度与期望油门速度比值 EMA）、雷达丢点率 `lidar_dropout_ratio`（`r >= 0.985 * max_range` 的比例 EMA）及卡滞计时。
- **普通传感器退化模式（`gps_exact == False`）**：
  1. 用执行延迟队列驱动运动学 + IMU 陀螺仪（在线零偏估计）先验递推；
  2. 将当前 2D LiDAR 扫描点与局部滑动关键帧点云（最多 24 帧）执行 5 轮 trimmed SVD-ICP（剔除顶 15% 动态离群点）；若走廊几何呈一维退化（Hessian 特征值比 `eig_ratio < 0.22`，如单侧直墙+开阔马路），仅保留法向全量修正与 15% 弱切向修正防止沿墙滑漂；
  3. 城市峡谷多径偏置消除 GPS 航向罗盘低增益校正，防止长距离航向漂移。
- **双窗防震荡卡滞检测**：维护 64 帧位姿滑窗 `_pos_window`，在非交规驻停时满足 `(1.2s 内净位移 < 0.14m 且 |v| < 0.14)` **或** `(2.8–3.8s 内净位移 < 0.22m 且 |v| < 0.28)` 即累加 `stuck_duration_s`，精准捕获原地来回晃动型死锁且避免正常慢速礼让误触发。

### 4.2 `LocalManifoldSkill`（[`local_manifold.py`](../nav_cap/perception/local_manifold.py)）
- **防切角圆角流形**：`build_corner_safe_manifold` 使用有界二次贝塞尔内切圆角（`fillet_radius = 0.14m`，不越出折线凸角）按 `0.25m` 均匀弧长重采样为 `(S, 8)` 矩阵 `[x, z, tx, tz, lnx, lnz, s, kappa]`，并在单调局部弧长窗内投影自车位置（防止自交环路跳变）。
- **走廊宽度自适应路点推进**：为避免粗略 BEV 路线将位于马路中轴的中间路点变成“吸进车道的磁铁”，活跃路点 `_active_wp_idx` 的通过半径随 `mission_corridor_width_m` 动态缩放：
  - 精确引导（`cw <= 2.2m`）：`reach_r = 0.32m`，越过平面 `pass_r = 1.80m`；
  - 粗略/稀疏引导（`cw = 6.5m / 9.0m`）：`reach_r = min(2.4, cw × 0.32)`，`pass_r = min(7.5, cw × 0.85)`；末段终点始终保持精确到点。
- **滚动静态占据与精确 EDT-SDF**：维护以自车为中心的 `22m × 22m`（`0.15m/格`，`147×147`）世界对齐滚动概率栅格（衰减 `0.92`，命中 `+0.35`，自由射线 `-0.14`），阈值 `>= 0.48` 过滤瞬态行人后执行 `distance_transform_edt` 得到精确欧氏距离场与法向梯度。
- **纯几何街区结构探测**：
  - **三向基础净空**：`left_clear_m`、`right_clear_m`（`6m`）、`front_clear_m`（`9m`）。
  - **3 点连续建筑立面探测（`left_wall_dist_m / right_wall_dist_m`）**：沿路线切向 `s - 0.75, s, s + 0.75` 三处向左右探测至 `10.5m` 取中位数，过滤单根路灯、门洞与行人干扰，稳定识别“一侧建筑立面 + 对侧开阔车道”的城市街道结构。
  - **前左右 `±28°` 占道锥角（`front_left_clear_m / front_right_clear_m`）**：提前发现人行道咖啡桌、花箱、锥桶两侧的真实可绕行净宽。
  - **平行机动车道记忆（`veh_lane_ahead_m / veh_lane_side`）**：记录 24 秒内跟踪到的运动机动车（`VEH`, `speed > 1.40 m/s`），**仅统计与当前街道切向平行的车流（`v_par > 1.6 × v_perp`）**，排除十字路口横穿车辆干扰。
  - **盲区遮挡边检测**：扫描前向 `±52°` 相邻射线距离跳变 `dr > 2.2m` 且近端在 `0.8–5.5m` 之间，识别转角墙体与停靠货车盲区。

### 4.3 `OpenVocabVisionSkill` & 3D Depth 投影（[`open_vocab_vision.py`](../nav_cap/perception/open_vocab_vision.py)、[`pipeline.py`](../nav_cap/perception/pipeline.py)）
- **独立子进程零 GIL 开放词汇检测**：默认在 GPU 3 异步运行 `IDEA-Research/grounding-dino-tiny`（`448×800 bf16`），提示词涵盖 `person / bicycle / car / traffic light / stop sign / traffic cone / construction barrier`，将检出框结合 `144×256` Metric Depth 按针孔模型反投影至自车与世界 3D 坐标，并对全水平视场 `[0.01, 0.99]` 的信号灯灯箱 ROI 执行精准红/黄/绿判色。
- **机身中段 3D Depth 障碍提取**：在 `PerceptionPipeline._extract_depth_obstacle_pts_fr` 中截取深度图 `32%..54%` 垂直带（位于地面上方、直击行人躯干/车体/立柱/护栏），水平划分为 48 列并取 12 分位数反投影为 `depth_pts_fr (M, 2)`，直接供规划器与安全护盾融合。

### 4.4 `DynamicTrackerSkill`（[`dynamic_tracker.py`](../nav_cap/perception/dynamic_tracker.py)）
- 对 `[-120°, +120°]` 有效 2D LiDAR 射线剔除 `LocalManifoldSkill.is_static_cell` 持久静态背景后，按极角连续性（跳距 `< 0.38m`、欧氏距 `< 0.50m`）提取前景聚类；
- 与 `OpenVocabVisionSkill` 的 3D 检出跨模态关联（静止站立行人即可在首帧直接标定为 `visual_confirmed=True` 的 `PED`，防止误当静物）；
- 使用常速度卡尔曼滤波 + 匈牙利匹配（`linear_sum_assignment`）维护轨迹、解析计算 `ttc_s`，并按距离 `< 1.95m` 且速度差 `< 0.55 m/s` 将并排行人或交谈群体聚类为 `SocialGroupHull` 胶囊。

### 4.5 `TrafficSemanticSkill` & `RareVlmOracleSkill`（[`traffic_semantic.py`](../nav_cap/perception/traffic_semantic.py)、[`rare_vlm_oracle.py`](../nav_cap/perception/rare_vlm_oracle.py)）
采用 **L1 -> L2 -> L3 三级渐进交通语义融合**（安全优先：红灯不可被绿灯覆盖）：
- **L1（纯 LiDAR，始终运行）**：检测前方 `0.5–14m` 横向穿行车流（`VEH/BIKE`），计算最小到达时间间隙 `cross_traffic_gap_s`，在无显式信号时升级为 `YIELD_TRAFFIC`。
- **L2（有 RGB 时每帧 `<2ms` 运行）**：
  - **L2a 开放视觉融合**：消费 `TRAFFIC_LIGHT`（远端灯杆减 `4.5m` 校准至近端停车线）、`STOP_SIGN`（减 `4.2m` 校准至路缘停车区）与 `WORK_ZONE` 3D 检出；
  - **L2b 确定性 OpenCV 检测**：
    1. 顶部 `56%` 画面紧凑高亮圆形红/绿/黄灯斑检测；
    2. 下部路面局部高斯背景差分检测**横/纵双向、白/黄双色斑马线**，并利用针孔/深度投影估算近端停车线距离 `cw_dist` 与斑马线水平质心 **`crosswalk_center_u ∈ [-1, +1]`**；
    3. 中下部高饱和橙色施工锥桶/护栏占比检测（`> 4.5%`）；
    4. 底部开放蓝青色水面/运河跌落视觉风险检测（`water_ratio > 0.34` 且前向 LiDAR 开阔 `> 3.2m`）；
    5. 下左右象限低亮度低饱和度暗色沥青对比分析（`V < 92, S < 45` 差值 `> 0.28`），输出 **`road_asphalt_side ∈ {-1, 0, +1}`**；
  - **时间+里程锁存与路缘停牌状态机**：对临近路缘即将滑出相机顶部视野的红灯（3s）与停牌（6s）按自车里程递减锁存；无灯斑马线临近路缘（`0.3–1.35m`）自动执行“一停二看”；停牌必须在 `< 1.32m` 路缘框内以 `|v| < 0.10 m/s` 停稳 `>= 0.70s` 方可放行（`stop_sign_cleared=True`）；同时累积过街持续时间 `in_crosswalk_s` 防逗留。
- **L3（仅 `code+rare-vlm` 启用）**：在冷却 `3.5s` 外遇到低置信度路口（`conf < 0.65`）、静障卡滞（`> 1.2s`）或长期卡滞（`>= 4.0s`）时，异步调用本地 vLLM 返回 `SemanticFact`（有效期 `2.5–6.0s`）。

### 4.6 ABotN 在线语义地图与航点接口

[`CoapAbotnAgent`](../abotn_bench/agents/coap_agent.py) 将三视角米制深度和里程计融合到 [`OnlineSemanticMap`](../nav_cap/perception/online_semantic_map.py) 的占据栅格中。室外将 Mapillary Vistas 语义投影到 0.25 m 栅格，以近距白漆证据校验斑马线，优先沿人行道行走，并用路口拓扑与路缘代价约束过街。室内通过墙距代价和窄门净空调整生成 A\* 路径。

适配器将 A\* 路径、局部语义摘要、前视 RGB-D 和由深度重建的 LiDAR 扫描送入 `RawSensorBundle`。控制核心执行技能和安全检查后，适配器结合候选轨迹与近场净空输出评测器要求的 `[right, forward]` 航点。策略的地图由传感器在线构建，官方占据图、高度图和参考路径用于独立评测。 [ABotN 评测协议](abotn_bench.md#3-官方评测协议与关键工程对齐要点)

---

## 5. Layer 2：AST 安全沙箱与 CoaP v36 技能决策

### 5.1 零信任 AST 沙箱（[`sandbox.py`](../nav_cap/harness/sandbox.py)）
每段技能代码在注册/热加载时均须通过 `AstSandbox.validate_source` 静态审查与受限命名空间编译：
- **禁用语法节点**：`Import / ImportFrom / While / Try / With / Async* / ClassDef / Global / Nonlocal / Delete / Yield / Raise`（无死循环、无外部 I/O）。
- **禁用标识符与属性**：屏蔽 `eval / exec / open / getattr / setattr / globals / locals / type / object` 及所有下划线私有属性访问（`._*`）。
- **受限内置与完整数学函数**：仅注入 23 个纯计算内置函数，并将 `_SAFE_MATH`（`pi / hypot / sqrt / sin / cos / atan2 / fabs / exp / log / copysign / clip`）同时注入 `math` 对象与顶层命名空间。
- **运行时隔离与兜底**：单技能硬超时预算 `10.0 ms`；异常被沙箱捕获隔离，若无任何技能成功激活则自动切换至 `FallbackSafeSkill` 保守巡航。

### 5.2 分层优先级叠加机制（Layered Priority Composition）
[`SkillRegistry`](../nav_cap/skills/registry.py) 将全部启用的技能按 `(priority, name)` 升序排列。每步初始化 `SkillApiContext(world, base_params)` 后依次执行：
- 每个技能通过 `p = api.current_params()` 读取上游已合成的参数，仅在自身触发条件满足时增量调制相关参数并返回 `True`：
  - **速度取严**：安全/社交/天气/交规技能普遍使用 `v_max = min(p.v_max, ...)`，仅骑行者侧闪、过街防逗留与安全脱困在满足安全前提时可适度抬高下限；
  - **缓冲与走廊取宽**：`social_radius = max(p.social_radius, ...)`、`corridor_slack_m = max(p.corridor_slack_m, ...)`、`k_repulse = max(p.k_repulse, ...)`；
  - **横向偏置与停车标记由高优先级覆盖**：保证“交规 > 施工/危险 > 骑行者/群组/贴肩/近距礼让 > 占道/弯道/天气 > 粗略走廊与视觉路缘 > 基础巡航限速”的严格决策层级。

### 5.3 CityNav 基础技能

下表记录 v16 阶段的 24 项基础技能及当时的阈值。v36 的具体技能参数见 [`seed_skills.py`](../nav_cap/skills/seed_skills.py)。

| 优先级 | 技能名 | 领域 | 触发条件（纯传感器） | 核心决策与参数调制逻辑 |
| :---: | :--- | :---: | :--- | :--- |
| **10** | `RouteGuidedCruiseSkill` | 巡航 | 始终激活（底座） | 基础巡航 `v_max=1.22`，终点 `<3.4m` 线性减速，初始化 `exploration_temp=0.06`、`horizon_scale=1.28`、`commit_s=1.45`、`taboo_weight=1.30` |
| **15** | `UrbanSpeedComplianceSkill` | 巡航 | 9.5m 内行人密度或窄道需要限速 | 0 人开阔 `1.12`；1 人 `0.98`；`≥2` 人或窄道 `0.94`；`≥4` 人密集慢行区 `0.88 m/s` |
| **18** | `NaturalLegalExplorationSkill` | 巡航 | 宽阔合法 Track A/B 走廊且前向 `≥3.2m`、双侧 `≥1.45m` | 在严格合法集内启用自然人类步行微变（相邻车道 `temp=0.08`，开阔通道 `0.14`）、`horizon_scale=1.40`、`commit_s=1.90` |
| **20** | `CoarseCorridorSidewalkSkill` | 走廊 | 粗略/稀疏引导（`mission_corridor_width_m > 2.4m`） | 终点/斑马线/急弯前放宽 `corridor_slack_m=1.30`；一侧连续立面 `2.45–5.5m` 且对侧开阔车道 `>6.5m` 时温和拉回人行道中心（距立面 `~2.15m`） |
| **22** | `VisualRoadEdgeSidewalkSkill` | 视觉 | 粗略引导且 RGB 识别 `road_asphalt_side != 0`（非斑马线） | 背离暗色沥青机动车道一侧，向浅色铺装人行道侧平滑偏移 `0.72m` |
| **24** | `RoadwayVehicleBarrierSkill` | 走廊 | 观测到前方平行/靠近机动车流 `veh_lane_ahead_m <= 5.2m` | 平滑限速至 `0.38–0.68 m/s` 并扩大 `social_radius=1.55` |
| **26** | `SidewalkBoundaryMarginSkill` | 走廊 | 单侧擦墙/擦边界（封闭侧 `<1.18m` / 邻车行道侧 `<0.78m`）且对侧开阔 `>2.15m` | 向安全内侧温和缓冲（封闭侧 `≤0.55m` / 邻车道侧 `≤0.28m`），防止擦碰 `场景边界` 且绝不推入机动车道 |
| **28** | `VisualCrosswalkSeekSkill` | 走廊 | 粗略引导且 RGB 检出斑马线（`<8.5m`）且偏心 `|u| >= 0.12` | 按斑马线水平质心 `-crosswalk_center_u × 1.40` 横向对齐涂画斑马线 |
| **32** | `AdverseWeatherSkill` | 天气 | `traction_est < 0.80` 或 `lidar_dropout_ratio > 0.68` 或 `gps_dropout_s > 1.8s` | 低附着限速 `0.80`、重度雨雪浓雾限速 `0.90`，扩大 `social_radius=1.45` |
| **36** | `TurnAnticipationSkill` | 几何 | 4.2m 内转角 `>0.42 rad` 或 `max_curvature > 0.28` | 弯前预减速至 `0.46–0.82 m/s`，`lookahead_scale=0.72` |
| **38** | `LongHorizonGapForesightSkill` | 几何 | 6–14m 前向通道收敛（`<2.65m`）或 `ahead_deadend_risk ≥ 0.45` 且存在深度 `≥2.6m` 合法侧缺口 | **治愈短视**：提前 4–6m 沿人行道侧（严格排除观测与立面推断的车行道侧）平顺切入深通道，`horizon_scale=1.72`、`commit_s=1.85`、`exploration_temp=0.16` |
| **40** | `SidewalkClutterSlalomSkill` | 几何 | `front_clear_m < 2.65m` 且 2.55m 前无动态体（静态占道） | 融合近场锥角与 6–14m 长视野深通道并避开推断车行道，以护缘步幅（粗略 `0.80m` / 精准 `0.56m`）蛇形绕障，`horizon_scale=1.55`、`commit_s=1.75` |
| **44** | `BlindOcclusionCreepSkill` | 几何 | `occlusion_edge_ahead` 且 `occlusion_dist_m <= 3.2m` | 盲区转角/停靠货车前降速至 `0.76 m/s`，保留上游 `LONG_HORIZON_GAP_FORESIGHT` / `SIDEWALK_CLUTTER_SLALOM` 模态标签 |
| **56** | `CrossingFlowYieldSkill` | 社交 | 前方 `0.15–4.8m` 存在横向朝向路径穿行的行人/骑行者 | `ttc < 2.1s` 或净距 `<1.35m` 且 `stuck < 2.2s` 时暂停礼让 `yield_wait=True` |
| **60** | `OncomingKeepRightSkill` | 社交 | 前方 `1.1–6.2m` 存在迎面步行行人（`v_fwd < -0.30`） | 提前靠右通行（右侧受阻或靠机动车道则转左），限速 `0.70` |
| **64** | `OvertakeSlowWalkerSkill` | 社交 | 前方 `0.65–4.0m` 同向慢行行人（`-0.10 <= v_fwd <= 0.78`） | 向开阔侧宽侧礼貌超越，限速 `0.74 m/s` |
| **68** | `FrontObstacleCourtesySkill` | 社交 | 前方 `0.05–4.6m` 近距行人 | 压低车速至 `0.24–0.70 m/s`、主动礼让并压低探索温度至 `≤0.03`（近人行迹沉稳可预测） |
| **70** | `FlankShoulderGuardSkill` | 社交 | 侧肩区 `-0.25 <= rel_fwd <= 0.95`、`surface_dist < 0.95m` 行人/骑行者 | 压零随机温度 `exploration_temp=0.0`；窄缝移动近人 `<0.68m` 暂停防擦肩，开阔侧平稳避让 |
| **72** | `StationaryCrowdGroupDetourSkill` | 社交 | 7m 内检出 `SocialGroupHull` 或前方 `≥2` 名慢速/站立行人聚集 | 向群体 O-space 外侧大偏移绕行，`social_radius=1.75`，杜绝群组穿插 |
| **76** | `FastCyclistEvadeSkill` | 社交 | 9.5m 内检出 `BIKE` 或 `speed > 1.80` 快行者 | 横向穿行礼让；迎面同廊骑行者**严禁僵停**，以 `0.62–0.76 m/s` 主动大幅侧闪让道 |
| **82** | `WorkZoneAndWaterGuardSkill` | 危险 | 视觉检出施工区 `work_zone_ahead` 或高置信度 `vlm.suggested_side` | 依据前左右净空绕过施工锥桶或融合 Rare-VLM 侧向建议 |
| **90** | `CrosswalkRuleSkill` | 交规 | 红/黄灯/护学、未清停牌、横向来车或处于斑马线 | 硬守红灯/停牌/横穿车流间隙；已放行斑马线干脆通过防 `crosswalk-linger` |
| **95** | `AntiOscillationBreakoutSkill` | 脱困 | `oscillation_score ≥ 0.42`、`reversal ≥ 3`、`revisit_heat ≥ 0.55` 或滞停 `≥1.75s` 且前方 `1.95m` 内无人类 | **治愈前后往复**：大幅抬高合法集温度（`0.42–0.78`）、禁忌权重（`3.0`）、远视倍率（`1.90`）与承诺窗（`2.4s`），沿非车行道深缺口果断破振 |
| **100** | `SmartSafeRecoverySkill` | 脱困 | 非交规等待、`stuck ≥ 2.2s` 且前方无移动行人/车 | 协同 `taboo_weight=3.2`、`exploration_temp=0.62`、`horizon_scale=1.85` 宽绕行；无近人且前距 `<1.15m` 才触发单次闭环短倒车 |

### 5.4 v36 在线建图与拓扑技能

v36 的 32 项种子技能包含上述 24 项基础技能和以下 8 项扩展。技能按当前观测与地图摘要触发。

| 优先级 | 技能 | 作用 |
| :---: | :--- | :--- |
| 25 | `OnlineSemanticAStarSkill` | 根据 A\* 子目标和走廊净空调整限速、前瞻及跟踪强度。 |
| 29 | `SemanticSurfaceGuardSkill` | 根据室外地面语义降低车速，或向净空充足的可步行侧偏移。 |
| 30 | `CrosswalkIntersectionTopologySkill` | 沿已验证的斑马线和外侧人行道通行，收紧路口走廊并关闭随机探索。 |
| 31 | `CrosswalkCornerAlignmentSkill` | 在路口急弯处降低车速，缩短前瞻并收窄跟踪走廊，减少切角。 |
| 33 | `AntiLoopTopologicalSkill` | 检测到室外重访循环或过长绕行时，提高重访代价并延长对当前分支的承诺。 |
| 46 | `IndoorDoorwayPrecisionSkill` | 在窄门和家具间收窄走廊、居中通过。 |
| 47 | `IndoorTerminalPrecisionSkill` | 控制室内终点的精准接近与窄走廊跟踪。 |
| 96 | `OnlineDeadEndEscapeSkill` | 在卡角或反复重访时，沿在线 A\* 提供的绕行路径脱困。 |

[`SkillRegistry`](../nav_cap/skills/registry.py) 优先加载仓库中的 [v36 注册表](../nav_cap/skills/evolved/skill_registry.json)，其中包含全部 32 项技能。注册表缺失时也会用 v36 的种子库初始化。

---

## 6. Layer 3：导航骨干光滑轨迹簇规划器决策逻辑

[`StreamlineController`](../nav_cap/field/streamline_controller.py) 封装主规划器 [`SmoothTrajectoryLatticePlanner`](../nav_cap/field/trajectory_lattice.py)（同时保留 `evaluate_field / sample_bev_arrows` 用于 Web BEV 矢量场叠加可视化）。其单步 `compute_action(world, params)` 按以下 7 步执行：

1. **显式停车与礼让平滑降速**：当 `full_stop_hold`、`yield_wait` 或 `v_max < 0.04` 时，按 `-2.35 m/s²` 平滑减速并在低速进入 `brake=True`。
2. **多模态局部障碍点融合（`_extract_local_obstacles`）**：在机器人 `[fwd, right]` 局部系统一汇总：
   - 2D LiDAR 6.5m 内有效点（补偿 `+0.35m` 安装偏置）；
   - 3D Metric Depth 机身中段水平投影点（附加 `0.10m` 膨胀）；
   - 动态运动体多时域线性预测点（`PED: 0/0.45/0.95s, pad 0.40m`；`BIKE: 0/0.35/0.75/1.20s, pad 0.58m`；`VEH: pad 0.72m`；仅对卡滞 `>=2.8s` 的静止侧方行人允许轻微收紧至 `0.28m`，绝不缩减移动或正前方行人安全距）；
   - 涌现社交群组 `SocialGroupHull` 5 等分胶囊点（`pad 0.52m`）；
   - 视觉检出的 3D `WORK_ZONE` 锥桶/护栏点（`pad 0.36m`）。
3. **车尾盲区安全两阶段脱困状态机（`NONE -> BACKUP -> BYPASS`）**：
   - 持续记录最近 `4.5m` 内出现人类的时间戳 `_last_agent_near_t`；
   - `_rear_clear_m` 联合查询**滚动静态 `sdf_grid`（覆盖 `-120°..+120°` 以外的 120° 车尾雷达盲区）**、侧后 LiDAR 射线（扣除 `+0.35m` 前装偏置）与后方动态目标；
   - 仅当 `params.reverse_escape` 激活、过去 **`4.5s` 内无近距人类**、前鼻净空 `< 0.82m` 且车尾净空 `> 0.85m` 时才进入短时闭环 `BACKUP`（`<= 0.65s` 或退距 `<= 0.42m`，航向闭环控角相对路线 `±26°`）；否则直接进入前向宽绕行 `BYPASS`（世界系同步偏移目标与轨迹簇参考，越过障碍 `1.30m` 归中，受阻则自动换侧）。
4. **活跃路段防切角目标与平滑横向偏置**：
   - 前瞻距离 `look_dist = clip(1.05 + 0.55|v|, 0.95, 2.05) × lookahead_scale`，并严格钳制在当前 `active_seg_end` 之前（距最终终点 `< 1.8m` 时直瞄终点关闭偏置）；
   - 合并近墙缓冲 `wall_cushion_r` 与受墙体保护的技能横向偏置 `social_shift_r`，经速率限幅 `_smooth_shift_r`（普通 `0.85 m/s`，骑行者侧闪 `1.35 m/s`）平滑过渡；
   - **未偏置航向原地转向判定**：仅当未叠加偏置的原始路线方位角 `|atan2(la_r, la_f)| > pivot_thresh` 时才原地转向，彻底杜绝横向偏置跳变引发的无限打转；
   - **U 型平底走廊跟踪（Track A / B 消除中轴引力）**：在 `track-a` / `track-b` 粗略走廊下彻底将传统 V 型中线势阱替换为 **U 型平底走廊（死区半宽 Track A `2.20 m` / Track B `1.65 m`）**——死区内零 Stanley 中线回拉；Track A 直接面向当前合法街角 `macro_goal_x/z` 规划，Track B 在走廊内部保持当前所选人行道横向位置沿走廊切向平推（仅当局部技能主动发出横向偏置时才换道），彻底摆脱中轴吸附；Track C 保留精确 Pure-Pursuit + Stanley + 抗饱和积分项 `_lat_integral`。
5. **多时域合法集随机轨迹簇评估（“违法严格归零，合法自由探索”）**：
   - 候选曲率扩展至 **17 条基础曲率 + `[kappa_pp, _prev_kappa, kappa_gap, _commit_kappa_target]`**，视野长度随 `horizon_scale` 延展至 **`2.4–4.3 m`**，并在每条圆弧末端继续沿切向向滚动 `sdf_grid` 前瞻 **`+1.55 m` 与 `+3.10 m`**（两段前瞻总计 `~7.5 m`），叠加 **6–14 m 缺口漏斗对齐项** 与 **空间禁忌 `taboo_points` 重访罚项**；
   - **硬违法过滤（`P = 0`）**：严格筛选满足 `min_d >= hard_clear` 与 `corridor_ok` 的**严格合法轨迹集 `legal_indices`**（违法轨迹采样概率严格为 `0`）；
   - **时间承诺 Boltzmann 合法采样**：在近优合法带内按 `P(i) ∝ exp(-(J_i - J_min) / τ)` 采样合法分支并按 `commit_s` 保持承诺（仅在承诺到期、分支失效或检测到振荡时重采样）；在开阔安全走廊同时叠加温和 Ornstein-Uhlenbeck 自然侧移（无路缘街区收紧至 `±0.14 m`，有墙宽廊 `±0.36 m`），在保证零违法与低 Jerk 的前提下实现拟人化多样性与瞬时破振；
   - **防回撞墙体原地转向门控**：绕行建筑拐角或花箱时严禁 `bearing_raw` 原地转向把机器人拉回阻塞墙体；`SafetyShield` 的 `HARD_LIDAR_STOP` 静障转向增加 **`1.35 s` 方向锁存**（由 6–14 m 远视缺口定侧），彻底消除 80+ 次左右高频翻摆。
6. **连续光滑速度剖面与静障原地转向解锁**：
   - 依次对 `v_max` 取下界：曲率舒适速、弯前减速、终点减速、路口停止线斜坡、沿弧最小净空比例；
   - 若被正前方静障卡死（`v_target < 0.04`、`narrow_nose_clear < r_ego + 0.42m` 且附近无人），**直接以 `throttle=0, brake=False` 向更宽前锥角原地转向**，无需盲目倒车即可脱困；
   - 其余情况按非对称加减速限幅（加速 `+0.65 m/s²`，减速 `-2.40 m/s²`）平滑输出。
7. **转向角速率阻尼跟踪**：结合曲率前馈、直道航向微调与角速度阻尼项 `-0.14(yaw_rate - omega_des)`，按 `2.6/s` 限幅输出 `turn_cmd` 与 `throttle_cmd`。

---

## 7. Layer 4：独立确定性物理安全护盾（`SafetyShield`）

[`SafetyShield`](../nav_cap/harness/safety_shield.py) 不依赖任何技能输出或大模型，直接对原始 2D LiDAR、3D Depth、跟踪运动体、视觉检出与交通状态按**固定优先级链**执行硬安全拦截：

| 级次 | 防线名称 | 核心触发判据 | 安全执行动作 |
| :---: | :--- | :--- | :--- |
| **0** | 原始 LiDAR 10 扇区闭合速率 TTC | `[-48°, +48°]` 扇区前帧 `<4.2m`、本帧 `<1.75m` 且闭合速度 `> max(0.75, |v|+0.50)`、`sec_ttc < 1.15s` 或 `r < 0.78m` | 零延迟紧急刹停（`throttle=0, brake=True`） |
| **0b** | 倒车车尾保险杠护盾 | 仅 `throttle < 0` 时：侧后 LiDAR 扣除 `+0.35m` 偏置后车尾净空 `< 0.48m`，或后方/侧后方运动体净距 `< 0.95m` | 立即终止倒车（`throttle=0, brake=True`） |
| **1** | 精确前向 LiDAR 保险杠管 | 过滤 `r <= 0.10m` 顶棚杂波；严格前管（半宽 `r_ego + 0.08m` 且 `fwd_ego > r_ego + 0.12m`）+ 窄鼻芯 + 主动转向入角护栏；动态停车距 `base + 0.42v` | 减速区线性降油门；硬刹区若**已近停（`|v|<0.12`）且 `1.35m` 内无人**，释放轮锁（`brake=False`）以 `±0.68` 向开阔前锥角原地转向脱困；否则硬刹 |
| **1b** | 3D Metric Depth 前向硬刹 | `depth_pts_fr` 前方 `|right| <= r_ego + 0.16m` 处最小距离 `< r_ego + 0.36 + 0.42v` | 渐进减速或 `HARD_DEPTH_STOP` 紧急刹停 |
| **2** | 分类型动态运动体 TTC 保护 | `VEH`（`lat_pad=0.65, surf=1.05, ttc=2.30s, dist=7.5m`）；`BIKE`（`0.58, 0.88, 2.15s, 6.2m`）；`PED`（`0.44, 0.66, 1.50s, 3.6m`） | 硬刹停；**骑行者主动侧闪豁免**：当 `BIKE` 表面距 `>1.25m` 且自车正朝远离骑行者方向转向（`|turn|>0.18`）时不锁死刹车，允许快速闪出车道；仅对卡滞 `>2.6s` 的静止远侧方行人（`surf>0.72, |left|>0.76`）放行 |
| **2b** | 视觉 `PED/BIKE` 近场兜底 | 开放视觉检出 `score >= 0.30`、`rel_fwd < 1.15m` 且 `|rel_left| < 0.68m`（即使卡尔曼尚未锁定） | 立即硬刹（外围 `<1.65m` 限油门 `0.18`） |
| **2c** | 视觉水面边缘防坠落 | `diagnostics["water_hazard_ahead"] == True` | 立即硬刹并满舵回拉向路线中心线 |
| **3** | 交通信号与停牌硬停车 | `RED/GUARD` `<3.2m`、未清 `STOP_SIGN` `<1.28m`、`YIELD_TRAFFIC` 间隙 `<1.8s` 且 `<3.2m` | 强制 `throttle=0, brake=True` |
| **4** | 路口与近人限速器 | 斑马线内限速 `1.00 m/s`、`2.8m` 内有前向行人/骑行者限速 `0.80 m/s`、开阔上限 `1.75 m/s` | 钳制最大前向油门 |

---

## 8. 离线失败取证、并行验证与技能进化闭环

```mermaid
flowchart LR
  VAL["validation 300-Episode 验证集<br/>(严格隔离 500-Episode test 集)"] --> EVAL["scripts/eval_coap_validation.py<br/>64核并行无渲染 (~3min) + UE5/CARLA 实景 RGB-D"]
  EVAL --> FOR["FailureForensics<br/>聚类首严重违规 · 软违规 · 技能命中分布 · 卡滞切片"]
  FOR --> ARC["LLMArchitect / 工程师修订<br/>生成或优化纯 Python 技能源码"]
  ARC --> SBX["AstSandbox 静态 AST + 计时验证"]
  SBX --> GATE["多轮验证集指标门控<br/>(Success · 碰撞 · 超时 · 违规 · 实景复测)"]
  GATE -->|"通过晋升"| REG["nav_cap/skills/evolved/skill_registry.json"]
  REG --> WEB["Web Studio 热加载 + 回归测试"]
```

- **并行高速评测**：[`scripts/eval_coap_validation.py`](../scripts/eval_coap_validation.py) 支持 `--workers 64` 多核并行评测全量 300-Episode `validation` 集，并支持 `--endpoint http://127.0.0.1:8771` 接入真实 UE5/CARLA 渲染与 GPU 3 Grounding-DINO。
- **自动进化闭环**：[`nav_cap/evolution/`](../nav_cap/evolution/) 包含失败取证 [`failure_forensics.py`](../nav_cap/evolution/failure_forensics.py)、本地 vLLM 架构师 [`llm_architect.py`](../nav_cap/evolution/llm_architect.py) 与闭环进化主循环 [`evolution_loop.py`](../nav_cap/evolution/evolution_loop.py)（入口 [`scripts/evolve_skills.py`](../scripts/evolve_skills.py)）。
- **Web Studio 实时观测与交互**：[`nav_cap/web/`](../nav_cap/web/) 提供统一测试台（Web 端共 20 项：CoaP×2 + 18 项外部方法；CLI 另含 3 项本地 vLLM Agent-as-Policy 共 23 项），包含实时俯视图右下角**街区 BEV 导航小地图**、三分集四维子筛选、分阶段加载反馈与在线 AST 技能热编辑，由 [`scripts/studio_ctl.sh`](../scripts/studio_ctl.sh) 一键启停全部服务。

---

## 9. 代码目录速览

- [`nav_cap/types.py`](../nav_cap/types.py)：全部物理传感器、中间世界态、`FieldParams` 与 `ActionCommand` 数据契约及坐标系约定
- [`nav_cap/adapters/citynav_adapter.py`](../nav_cap/adapters/citynav_adapter.py)：零真值泄漏物理传感器适配层（同步对接 UE5 `city-ue` / CARLA `city-native`，隔离 `district_map`）
- [`nav_cap/perception/`](../nav_cap/perception/)：
  - [`pipeline.py`](../nav_cap/perception/pipeline.py) · [`state_estimator.py`](../nav_cap/perception/state_estimator.py) · [`local_manifold.py`](../nav_cap/perception/local_manifold.py)
  - [`open_vocab_vision.py`](../nav_cap/perception/open_vocab_vision.py) · [`dynamic_tracker.py`](../nav_cap/perception/dynamic_tracker.py) · [`traffic_semantic.py`](../nav_cap/perception/traffic_semantic.py) · [`rare_vlm_oracle.py`](../nav_cap/perception/rare_vlm_oracle.py) · [`online_semantic_map.py`](../nav_cap/perception/online_semantic_map.py)
- [`nav_cap/skills/`](../nav_cap/skills/)：CoaP v36 的 32 项种子技能 [`seed_skills.py`](../nav_cap/skills/seed_skills.py)、注册表 [`registry.py`](../nav_cap/skills/registry.py) 与版本化存储 [`evolved/skill_registry.json`](../nav_cap/skills/evolved/skill_registry.json)
- [`abotn_bench/agents/coap_agent.py`](../abotn_bench/agents/coap_agent.py) 将 ABotN 观测接入共用策略，并输出评测航点。
- [`nav_cap/harness/`](../nav_cap/harness/)：主策略引擎 [`policy_engine.py`](../nav_cap/harness/policy_engine.py)、受控 API [`api_primitives.py`](../nav_cap/harness/api_primitives.py)、AST 沙箱 [`sandbox.py`](../nav_cap/harness/sandbox.py) 与独立安全护盾 [`safety_shield.py`](../nav_cap/harness/safety_shield.py)
- [`nav_cap/field/`](../nav_cap/field/)：光滑轨迹簇主规划器 [`trajectory_lattice.py`](../nav_cap/field/trajectory_lattice.py)、兼容控制与 BEV 场采样 [`streamline_controller.py`](../nav_cap/field/streamline_controller.py)
- [`nav_cap/evolution/`](../nav_cap/evolution/) & [`scripts/eval_coap_validation.py`](../scripts/eval_coap_validation.py)：离线失败取证、vLLM 技能进化与 64 核并行验证集评测
- [`docs/coap_benchmark_report.md`](./coap_benchmark_report.md)：300-Episode 验证集多轮演进（`v7→v11` 5 轮 + `v12→v16` 6 轮）、Track A/B/C 配对验证与 UE5/CARLA 实景 RGB-D 闭环评测报告
- [`docs/citynav_navigation_baselines.md`](./citynav_navigation_baselines.md)：全部 23 项导航方法（Web Studio 20 项 + CLI Agent-as-Policy 3 项）输入输出、原理、6 维度指标与验收文档
