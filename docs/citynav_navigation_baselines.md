# CityNav 导航基线与全策略技术参考

本页区分 21 种可以执行闭环任务的策略、ROAM 单帧语义检查组件和 WayTrace 研究条目。Web Studio 收录其中 20 项，命令行另支持 3 种本地语言模型控制方式。一个方法可使用多个模型权重，因此[全量对照表](results/citynav_test.csv)按实际运行配置列出 38 行，每行包含 500 条任务。当前默认策略为 [CoCo v105](coap_architecture.md)。

## 一、统一评测协议与核心设置

所有闭环基线均通过 `CityNavPhysicalAdapter` 读取纯物理传感器观测，并输出仿真器标准控制指令 `(throttle ∈ [-1, 1], turn ∈ [-1, 1], brake ∈ {True, False})`。内部违规事件与安全分只进入评测记录，绝不泄露给任何策略。

### 0. Track A / B / C 公平评测协议（`--track auto|track-a|track-b|track-c`）

全部 **21 项闭环导航方法**（经典控制、点目标神经网络、图像目标、本地 vLLM Agent-as-Policy、VLA/工具智能体与 CoaP）均已统一接入 **Track A / B / C 三轨公平评测协议**（Web Studio `#sel-track` 下拉框及 CLI 参数 `--track`）：

| 赛道 (`--track`) | 引导类型 | 策略可见导航输入 | 公平性与适用对象 |
| --- | :---: | --- | --- |
| **Track A (`track-a`)** | `waypoint-only` (`9.0 m`) | 稀疏**合法街角** `macro_waypoints`（22–45 m 间隔，严格位于机动车道矩形之外） | **点目标 & 真机部署主赛道**：`route_target(..., max_macro_horizon)` 直接指向合法街角方向，彻底消除旧版车行道中轴点对 `FlowPilot`/`X-NavDP`/`CityWalker`/`MBRA`/`S2E-BC`/`DWA`/`ORCA` 的无辜 `jaywalk` 惩罚 |
| **Track B (`track-b`)** | `coarse` (`6.5 m`) | 街区宽走廊 + 零真值 `256×256` 静态公开 OSM 风格 BEV 瓦片 `obs.public_map_rgb` + 自然街区指令 `guidance_hint` + 合法街角点 | **地图条件理解赛道**：`vlm-waypoints` 自动附加 `public_map_rgb` 作为多模态第二输入图，`navharness` 通过 `get_map` 返回 `public_bev_map`，`navgpt3-vla` 基于 `macro_waypoints` 生成街区级指令，`CoaP` 启用 U 型平底走廊自主选道 |
| **Track C (`track-c`)** | `precise` (`1.8 m`) | 精准人行道与斑马线参考折线 | **纯社交与交规控车对照组**：剥离寻路歧义，隔离比较人群避让、交规合规与运动平滑度 |

### 1. 仿真时钟模式（`step-locked` vs `realtime`）

测评平台提供两种严格区分的仿真时钟模式（Web Studio 下拉框「仿真时钟模式」及 CLI 参数 `--clock-mode`）：

| 时钟模式 | 参数值 | 运行机理 | 适用场景 |
| --- | --- | --- | --- |
| **等待决策时钟（默认）** | `step-locked` | 仿真器在每一步暂停等待策略完成推理，再推进固定仿真步长（`ticks × 0.05 s`）。推理耗时不影响仿真物理时间。 | **算法公平横向对比**（剥离不同硬件/模型大小带来的推理延迟差异，纯看决策质量） |
| **真实同步时钟** | `realtime` | 模拟真实世界时间流逝：若策略单步推理耗时 `compute_s` 超过当前控制步长 `step_dt`，仿真器先沿用**上一帧控制指令**推进 `delay_ticks = round((compute_s - step_dt) / 0.05)` 个物理 tick，再执行新决策。 | **部署可行性与实时性评测**（暴露慢速 VLM / VLA 在动态人流与急弯中因延迟引发的过冲与碰撞风险） |

> 界面反馈：在 `realtime` 模式下，状态徽章显示 `RUNNING · RT`，遥测条与决策面板实时展示单步延迟 `(+Nt)` 及累计延迟 `delay_ticks_total`。实测 `code-only`（12 ms/步）在真实时钟下延迟为 `0 tick`，而 `navgpt3-vla`（~120–154 ms/步，50 ms 控制周期）7 步即产生 `15 tick`（0.75 s）世界推进延迟。

### 2. 位姿精度对齐（`exact_pose` / RTK）

- **Web Studio 默认开启「精确位姿 (RTK)」**（`exact_pose=True`），CLI 可通过 `--exact-pose` 开启。
- 开启后，所有外部基线与 CoaP 使用完全一致的无漂移 GPS/IMU 定位，避免因城市峡谷普通 GPS 噪声（±1.8 m 偏移）掩盖策略本身的规划能力。
- 取消勾选（或 CLI 省略 `--exact-pose`）即可切换为带城市遮挡噪声的普通 GPS/IMU，专门评估策略对定位误差的鲁棒性。

### 3. 严规即停与违规原因显性化（`terminate_on_critical`）

- 仿真器会对静态碰撞、行人碰撞、越界驶入机动车道、闯红灯等严重违规标记 `critical: true`。其中 `collision-static` 的 `detail: "场景边界"` 表示机器人触碰了仿真器内置的**隐形可通行区 / 人行道 NavMesh 边界**（第一视角 RGB 画面中不一定存在可见实体障碍物）。
- **Web Studio 默认关闭「严规即停」**（`terminate_on_critical=False`），与 CoaP 保持一致：发生违规会记录扣分与完整事件详情（例如 `撞到障碍物 · 场景边界`），但不会不明不白直接中断运行，便于观察策略后续行为。
- 勾选「严规即停」后，一旦触发严重违规立即终止任务，并在顶部状态胶囊与右侧提示条直接显示完整原因（如 `ENDED: 撞到障碍物（场景边界）`），同时对 `场景边界` 给出隐形边界说明。CLI 批量评测仍默认 `terminate_on_critical=True` 以严格计算安全完成率与 SPL。

### 4. 30+ Hz 渲染与测评提速机制

针对原生写实后端（CARLA `city-native`），平台已实施四项零精度损失优化：
1. **纯 RGB 策略按需精简传感器**：`flowpilot`、`citywalker`、`mbra`、`s2e-bc`、`socialnav`、`navgpt3-vla`、`gnm`、`vint`、`nomad` 在未开启 Depth 画中画与 CoaP 护盾时，自动关闭 CARLA 冗余 Depth 与 3D LiDAR 采集及二次 JSON 传输，单帧渲染从 **`68.7 ms`（14.6 Hz）** 提速至 **`29.0 ms`（34.4 Hz）**。
2. **低频策略非采样帧跳过渲染**：对 1 Hz（`socialnav`）、4 Hz（`gnm`/`vint`/`nomad`）、5 Hz（`citywalker`/`mbra`/`s2e-bc`）策略，在复用了上一次控制指令的非采样 tick 上以 `render=False` 进行纯物理推进（~1.2 ms/tick），仅在下次采样前或前端预览帧触发渲染。
3. **轻量感知快路径与高频 WS 推送**：仅需位姿与局部路线的外部策略跳过完整动态目标跟踪/视觉检测管线（感知耗时从 ~15 ms 降至 ~0.5 ms）；WebSocket 正常预览推送周期放宽至 `35 ms`（最高 ~28.5 FPS），「快速评测」批处理步数提升至 `batch=12`。
4. **移除上游冗余可视化阻塞**：屏蔽 `X-NavDP` 上游每步自动调用但未被使用的两次 CPU `matplotlib` 轨迹图绘制，单步策略耗时从 **`~1,797 ms`** 降至 **`~114 ms`**（提速 >10×，输出轨迹 100% 比特一致）。

### 5. 策略实力保真审计修复（2026-12-02）

逐行核对 `.eden/baselines/src/` 上游官方推理源码后，修复了以下会影响策略发挥真实实力的问题：
- **`NavGPT-3 VLA`（`nav_baselines/navgpt3.py`）**：上游 `navgpt/vla/navigation.py` 已将预测点按 `[x_forward, y_left]` 组织（映射到 Habitat `[-y, 0, -x]`），此前适配器多做了一次 `y` 取反导致**左右转向完全颠倒**；现已修正为直接读取 `trajectory[:, :2]`，并启用上游默认 `frame_cache="precompute"` 加速推理。
- **`FlowPilot`（`nav_baselines/pointgoal.py`）**：此前 20 m 直线前视在城市 90° 街角不截断，导致目标点穿过建筑物直接指向墙体/场景边界，且忽略了模型学习到的速度输出头；现已启用转角截断（直道保持 20 m 前视、遇转角锚定街角）、启用 FlowPilot 原生速度头 `best_plan[23, 3]` 实现行人/弯道自然减速停车，并在 Web 端展示 Top-3 多模态候选轨迹。
- **`X-NavDP`（`nav_baselines/xnavdp.py`）**：禁用上游未使用的 CPU `matplotlib` 调试绘图，消除 ~400 ms/步无效开销。
- **全基线定位对齐**：Web Studio 默认统一使用 RTK 精确位姿，消除此前“CoaP 用精确位姿、外部基线用噪声 GPS”的不公平配置。

---

## 二、全量 23 项策略：输入、输出与导航原理

> **坐标系约定**：除特别说明外，适配器统一将局部航点/目标表示为机器人自车坐标系 `[x_forward (m), y_left (m)]`（前为正、左为正），并通过统一运动学跟踪器 `track_waypoint`（前视纯追踪 + 原地转向阈值 `|angle| > 0.65 rad`）或速度映射 `command(v, yaw_left)` 转为仿真器 `(throttle, turn, brake)`。

### 1. CoaP 框架（2 项）

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与特点 |
| --- | --- | --- | --- |
| **[CoCo](coap_architecture.md) (`code-only`)** | 前视 RGB (`86°` FoV)、同步 Metric Depth (`144×256`)、240° 2D LiDAR (`361` 射线 / `35 m`)、GPS/IMU 与 Track A/B/C 引导（默认 10 Hz / `ticks=2`） | 连续控制量 `(throttle, turn, brake)`，以及候选轨迹、选中轨迹、激活技能与参数遥测 | 多模态感知、6–14 m LiDAR 缺口前视与空间重访记忆，接入由 34 项种子技能定义的 [CoCo v105](coap_architecture.md)。技能调节轨迹簇规划参数，独立安全护盾约束最终动作。**0 次 VLM 调用**。 |
| **CoaP + Rare-VLM (`code+rare-vlm`)** | 同 `code-only`，外加在低置信度/复杂交通语义歧义时按需发送当前前视 RGB 至本地 VLM | 同 `code-only`，外加结构化语义事实 `SemanticFact`（信号灯、施工区、人群形态、建议通行侧与置信度） | 在 `code-only` 基础上增加**稀疏 VLM 语义门控**：仅在规则/CV 检测不确定时异步请求本地 Qwen-VL 返回结构化场景事实（绝不直接输出底层控制动作），将语义事实注入技能树辅助决策，VLM 调用率通常 `< 3%`。 |

### 2. 经典机器人控制基线（4 项）

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与特点 |
| --- | --- | --- | --- |
| **Pure Pursuit (`pure-pursuit`)** | 估计自车位姿 `(x, z, yaw)`、导航折线（前视 `1.8 m`，转角截断）；**不使用** RGB / LiDAR / 障碍感知 | 局部目标点 `goal_m` → 纯追踪圆弧曲率 `κ = 2y / d²` → `(v ≤ 0.8 m/s, ω)` → `(throttle, turn, brake)` | **纯几何路径跟踪下限**：仅根据前视点几何曲率计算角速度，无任何避障或社交礼让能力，用于衡量纯路线跟踪在无障/转弯/终点收敛上的基准表现。 |
| **DWA (`dwa`)** | 估计位姿与速度 `(v, ω)`、导航折线（前视 `1.8 m`）、2D LiDAR（`≤ 7 m`）及可用 Metric Depth 障碍点云 | 速度窗口搜索得到的最优速度指令 `(v ∈ [0, 0.8], ω ∈ [-1.65, 1.65])` 及 `1.6 s` 预测弧线 `path_m` | **动态窗口法（PythonRobotics 上游实现）**：受加速度约束采样可行 `(v, ω)` 网格，前向模拟 `1.6 s` 轨迹，按目标朝向、速度与最近障碍距离加权打分；若全部轨迹碰撞则原地刹停。 |
| **ORCA (`orca`)** | 估计位姿与速度、导航折线（前视 `1.8 m`）、`6 m` 内 LiDAR 跟踪的动态参与者位置/速度/半径、`5 m` 内静态障碍点 | 最优无碰速度向量 `(vx, vy)` → 转换为前进速度与角速度 `(throttle, turn, brake)` | **最优互惠避碰（Python-RVO2 上游实现）**：对每个邻近移动行人构建半平面速度障碍约束，在速度空间线性规划求解距离首选速度最近的安全速度，检验单边互惠假设在真实非合作人群中的表现。 |
| **MPPI (`mppi`)** | 估计位姿、导航折线（前视 `1.8 m`）、2D LiDAR / Depth 障碍点云 | 滚动优化得到的首步控制 `(v ∈ [0, 0.8], ω ∈ [-1.65, 1.65])` → `(throttle, turn, brake)` | **模型预测路径积分（`pytorch_mppi` 上游实现）**：基于独轮车运动学并行采样 `128` 条 `14` 步随机扰动控制序列，对目标误差、转向平滑度与障碍穿透惩罚进行指数加权求期望，实现采样式 MPC 局部规划。 |

### 3. 点目标学习型导航基线（6 项）

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与特点 |
| --- | --- | --- | --- |
| **FlowPilot (`flowpilot`)** | 单帧前视 RGB（`384×216`，20 Hz，通过内部 `19×2048` 流式特征缓存 `feat_buffer` 维护时序）、路线局部点目标（直道前视 `20 m`，转角截断，`[dist, cos θ, sin θ]`）、自车运动状态 `(v, -ω)` | 多模态轨迹集合 `modes` + 概率 `probs`（含学习速度头 `plan[23, 3]`）→ 选最高概率模态取 `≥ 0.9 m` 航点 + 原生速度上限 → `track_waypoint` | **CoRL 2026 流式 ViT-B/14 点目标策略**：利用循环特征缓存实现 20 Hz 低延迟视觉流推理，预测多条候选路径与速度曲线。*注：上游权重在鱼眼相机数据上训练，且本测评关闭 `route_patch` 栅格，存在针孔相机 FoV 域差。* |
| **CityWalker (`citywalker`)** | 连续 `5` 帧前视 RGB（`630×350`，5 Hz，ImageNet 归一化）、`5` 个历史相对位姿 + 当前 `3 m` 局部路线目标（转换为 `[right, forward]` 极坐标序列） | 未来局部航点序列 `wp_pred` → 转换回 `[forward, left]` 并取首个 `≥ 0.9 m` 航点 → `track_waypoint` | **CVPR 2025 城市步行导航基础模型**：在大规模真实城市第一视角步行视频上训练，通过视觉历史与极坐标轨迹嵌入直接预测人类风格的人行道行走航点。 |
| **MBRA (`mbra`)** | 连续 `6` 帧前视 RGB（`96×96` 拼接为 `18` 通道，5 Hz，ImageNet 归一化）、缩放后的 `3 m` 局部点目标 `[fwd/0.8, left/0.8, cos θ, sin θ]` | 归一化未来航点序列 `waypoints × 0.8 m` → 取 `≥ 0.9 m` 航点 → `track_waypoint` | **2025 轻量多视角/行为克隆点目标模型**：以极低分辨率（`96×96`）与短时视觉历史端到端回归局部路径，计算轻量、对 CityNav 针孔相机泛化表现稳健。 |
| **S2E-BC (`s2e-bc`)** | 连续 `11` 帧前视 RGB（`256×256`，5 Hz，`[0, 1]` 归一化）、归一化点目标 `[clip(dist, 0.1, 200)/200, cos θ, sin θ]` | 未来局部航点序列 `wp_pred × 0.25 m` → 取 `≥ 0.9 m` 航点 → `track_waypoint` | **ICLR 2026 S2E 行为克隆检查点（`S2EBC-PG-Web100`）**：利用长达 2.2 s（11 帧）的视觉历史建模动态场景与遮挡，端到端预测多模态局部航点。 |
| **X-NavDP (`x-navdp`)** | 同步 RGB-D（原生街区 CARLA 与合成街区 UE5 均支持全分辨率 RGB + `144×256` 像素对齐米制 Depth + 相机内参）、`3 m` 局部点目标、自车位姿与四元数朝向（5 Hz；支持 `go2` / `g1` 具身标识） | 扩散/引导生成的候选轨迹集 `candidates`、评分 `scores` 及最优轨迹 `trajectory` → 取 `≥ 0.9 m` 航点 → `track_waypoint` | **CoRL 2026 RGB-D 扩散导航策略（RL 后训练权重）**：将 RGB-D 投影编码为 3D 空间特征并结合具身先验，生成多条候选 3D 轨迹后由价值/引导函数打分择优，兼顾几何避障与遇障恢复。 |
| **SocialNav (`socialnav`)** | 连续 `5` 帧前视 RGB（`630×350`，1 Hz）、英文社交安全导航提示词、`5` 个历史相对位姿 + `3 m` 局部路线目标（步长 `0.8 m` 单位） | Flow Expert 解码的未来航点序列 `coordinates × 0.8 m` → 取 `≥ 0.9 m` 航点 → `track_waypoint` | **CVPR 2026 社交安全 VLM+Flow 策略（`Qwen2.5-VL-SAFE-GRPO`）**：通过多模态大模型理解行人意图与社交规则，结合 GRPO 安全强化学习微调与流匹配动作专家生成礼让轨迹。 |

### 4. 图像目标导航基线（3 项）

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与特点 |
| --- | --- | --- | --- |
| **GNM (`gnm`)** | 连续前视 RGB 观测历史（4 Hz，按 `gnm.yaml` 缩放到 `85×64`）、按路线排序的拓扑参考目标图序列（最多 8 张） | 对窗口内候选参考图预测拓扑距离 `distances` 与航点路径 `paths` → 选最近/下一目标图的第 3 个航点 → `track_waypoint` | **General Navigation Model（跨具身通用视觉导航）**：纯视觉目标条件网络，通过估计当前画面到各参考图的步数距离实现子目标自动切换，无需 GPS/路线坐标即可沿参考图序列导航。 |
| **ViNT (`vint`)** | 连续前视 RGB 观测历史（4 Hz，`vint.yaml` 规格）+ 有序拓扑参考目标图序列 | 候选参考图距离分数 + Transformer 预测的未来航点路径 → `track_waypoint` | **Visual Navigation Transformer**：以 EfficientNet 编码图像上下文与目标图 token，通过多头自注意力跨帧融合实现更强的跨视角匹配与多转弯拓扑视觉导航。 |
| **NoMaD (`nomad`)** | 连续前视 RGB 观测历史（4 Hz，`nomad.yaml` 规格）+ 有序拓扑参考目标图序列（含 `input_goal_mask`） | DDPM 条件 1D-UNet 扩散去噪生成的增量动作 `delta` 累和路径 `path` + 距离分数 → `track_waypoint` | **Goal-Masked Diffusion Policy**：在 ViNT 视觉编码基础上引入扩散策略头，能表达分叉路口、绕行行人等多模态动作分布，避免传统回归在障碍物前取均值撞障。 |

### 5. 本地 vLLM Agent-as-Policy 统一框架（3 项，`nav_baselines/vlm_agent.py`）

为公平评测任意本地部署的开源多模态大模型（VLM）与纯文本推理大模型（LLM）作为“Agent-as-Policy”在城市社交导航基准上的原生能力（零 GT 泄漏，兼容 `<think>...</think>` 思考模型输出与 `--vlm-model auto` 模型名自动探测），平台实现了三种互补范式（均按 `--vlm-interval 0.8s` 低频决策 + 10 Hz 闭环执行，并记录 `vlm_calls`、`parse_ok_rate`、`total_tokens` 与 P95 延迟）：

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与对比意义 |
| --- | --- | --- | --- |
| **VLM Direct Agent (`vlm-agent`)** | ① LiDAR+Depth 验证的无碰扇形 Set-of-Mark 前视 RGB（标注 `M1..M7` 落脚点）；② Track B 零真值 `256×256` 公开静态 OSM 风格 BEV 图 `public_map_rgb`；③ 6–14 m 远视缺口、动态行人/交规状态与 4 步情景工作记忆 | JSON `{decision: MARK / STOP / YIELD / TURN_LEFT / TURN_RIGHT / BACKUP, mark_id, speed_mps, reason, memory}` → 跟踪对应无碰航点或安全原语 | **直接多模态 Agent-as-Policy**：检验端到端 VLM 直接看图+读静态地图做选点与交规决策的上限 |
| **VLM-Skill Agent (`vlm-skill-agent`)** | 与 `vlm-agent` 相同的多模态观测（RGB + `public_map_rgb` + 物理状态 + 工作记忆） | JSON 输出高层连续规划参数 `{v_max, lateral_bias, full_stop_hold, yield_wait, reverse_escape, reason}` → 注入 CoaP 同款 `SmoothTrajectoryLatticePlanner` | **与 CoaP 1:1 严格消融对照组**：共享完全相同的底盘感知、光滑轨迹簇与安全护盾，唯一变量是“大模型实时调制参数 vs 纯代码技能库调制参数” |
| **Text LLM Agent (`llm-agent`)** | 零真值结构化物理感知文本（自车速度/航向、合法街角方位与距离、7 向无碰扇形深度表、6–14 m LiDAR 缺口、最近动态体、视觉信号灯/停牌置信度、4 步记忆） | 同 `vlm-agent` 的 JSON 决策 → 无碰航点跟踪或原语控制 | **纯文本推理大模型赛道**：无需视觉编码器，支持直接评测 `DeepSeek-V4-Flash` / `DeepSeek-R1` / `Qwen3-32B` / `GLM-5` / `Llama-3.3-70B` 等推理模型 |

支持本地 `/inspire/hdd/global_public/public_models/` 全系列权重（可通过 `scripts/run_full_benchmark.sh --vlm-model <alias|path>` 一键自动拉起多卡 TP vLLM 服务）：
- **多模态 VLM**：`qwen2.5-vl-3b` / `qwen2.5-vl-7b` / `qwen2.5-vl-32b` / `qwen2.5-vl-72b`、`qwen3.6-35b`（`Qwen-3.6-35B-A3B-FP8`）、`qwen3-vl-235b`（`Qwen3-VL-235B-A22B-Instruct-FP8`）、`gemma-3-27b`、`gemma-4-31b`、`kimi-k2.5` / `kimi-k2.6`。
- **纯文本 LLM（`llm-agent`）**：`deepseek-v4-flash`、`deepseek-v4-pro`、`deepseek-r1`、`qwen3-8b` / `qwen3-14b` / `qwen3-32b` / `qwen3-30b-a3b`、`glm-4.5-air`、`glm-5`、`llama-3.3-70b`。

### 6. 语言指令与多模态工具智能体基线（3 项）

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与特点 |
| --- | --- | --- | --- |
| **NavGPT-3 VLA (`navgpt3-vla`)** | 前视 RGB 序列（按 `frame_cache="precompute"` 缓存视觉特征，10 Hz / `ticks=1`）+ 英文路线导航指令（可自定义，默认由路线自动生成转向与距离说明） | 4B VLA 模型直接预测的自车局部航点序列 `[x_forward, y_left]` → 取 `≥ 0.9 m` 航点 → `track_waypoint` | **NavGPT-3 官方 4B 视觉-语言-动作模型**：端到端将自然语言路线描述与第一视角视频流映射为连续空间航点（当前接入范围为官方 4B VLA，论文三线程异步 Planner 待另行接入）。 |
| **VLM 航点 (`vlm-waypoints`)** | 每 `0.8 s` 一帧标注了候选编号圆点的第一视角 RGB、2D LiDAR/Depth 障碍点云（筛选 `-32°..+32°` 可行前向射线）、路线相对方位角 `bearing` | 本地 Qwen-VL 返回结构化 JSON `{"action": id, "summary": ...}` → 选择原地等待/左转/右转或走向对应投影航点 → `track_waypoint` | **VLMnav 式视觉提示选点（Set-of-Mark）**：先用测距过滤无碰候选落脚点并投影编号到 RGB 画面，再让通用 VLM 结合交通规则与路线方向直接“看图选号”，验证零样本交通语义理解能力。 |
| **NavHarness (`navharness`)** | 英文路线指令、按需通过工具获取的前视 RGB、局部 LiDAR+路线俯视图（`get_map`）、持久化地标文件记忆（`read_file`/`write_file`） | 本地 Qwen 工具调用流（`observe` / `get_map` / `mark` / `step` / `close_task`）；`step` 工具下发 `0.5 s` 离散运动原语（前进/转向）按 10 Hz 推进仿真 | **工具增强型具身导航 Agent**：复用上游 NavHarness 工具桥与文件工作区记忆，让大模型自主决定“看图、查地图、记地标还是走一步”，用于评估长程推理与工具闭环能力。 |

### 7. 语义检查与前沿研究追踪（2 项）

| 方法 (`CLI / ID`) | 精确输入 | 精确输出 | 导航原理与特点 |
| --- | --- | --- | --- |
| **ROAM 语义 (`roam`)** | 单帧前视 RGB（点击「分析当前帧」或运行 `run_roam_semantics.sh`） | ① 本地 Qwen2.5-VL-7B 生成的场景对象语义标签及分数（`risk`、`steppable`、`preferred_area`）；② 官方 SAN ViT-B/16 生成的三层逐像素稠密语义热图（可叠加在 RGB 视口切换查看） | **Science Robotics 开放词汇可通行性语义映射**：结合 VLM 常识推理与开放词汇分割网络 SAN，将任意城市场景元素实时映射为风险、可踩踏性与优先通行三层热图（当前接入语义感知组件，论文低层 RL 控制器待核验权重）。 |
| **WayTrace (`waytrace`)** | （上游待发布）前视 RGB + 目标轨迹上下文 | （上游待发布）轨迹预测与控制策略 | **研究状态跟踪入口**：上游项目页当前仍标记轨迹预测器权重待发布，Web Studio 提供官方项目页与状态提示，权重发布后按同接口接入。 |

---

## 三、一键启停与 CoaP Studio 交互测试

### 1. 统一总控脚本（推荐）

无需再开三个终端，使用 [scripts/studio_ctl.sh](../scripts/studio_ctl.sh) 统一管理全部服务：

```bash
bash scripts/studio_ctl.sh start          # 一键启动 UE5(GPU0:8771) + 共享 Qwen-VL(GPU1:8878) + Web Studio(:8790)
bash scripts/studio_ctl.sh status         # 查看全部服务状态、PID、日志路径与 4 张 GPU 显存占用
bash scripts/studio_ctl.sh restart web    # 仅重启 Web Studio（省略参数则重启全部）
bash scripts/studio_ctl.sh stop           # 一键停止并清理所有子进程（同 kill）
bash scripts/studio_ctl.sh logs web 50    # 查看指定服务最近 50 行日志
```

默认 4 卡 GPU 隔离分配：
- **GPU 0**：UE5 / CARLA 原生渲染服务（`127.0.0.1:8771`）
- **GPU 1**：共享 `Qwen2.5-VL-7B-Instruct`（`gpt-roam-qwen`，`127.0.0.1:8878/v1`）
- **GPU 2**：外部基线模型权重（`COAP_BASELINE_DEVICE=cuda:2`）
- **GPU 3**：CoaP Grounding-DINO 异步视觉检测（`COAP_VISION_GPU=3`）

### 2. Web Studio 交互面板与反馈机制

访问 [http://127.0.0.1:8790/](http://127.0.0.1:8790/)（后端已支持 IPv4/IPv6 双栈绑定及资源禁缓存）：
- **任务与协议控制**：可自由切换场景分组、Episode、机型（`go2` / `b2` / `g1`）、渲染模式、步进粒度、**仿真时钟模式（等待决策 / 真实同步）**、**精确位姿 (RTK)**、**严规即停**、**快速评测**、**CoaP 护盾**与 **保存 MP4**。
- **全流程实时反馈**：加载与 ROAM 分析期间流式推送分阶段遮罩与 `0.1s` 计时器；慢推理超过 `0.7s` 显示顶部非遮挡浮标；子进程异常自动透传真实 `stderr` 报错并在红色卡片持久保留；违规事件列表与结束状态完整展示 `label + detail`。
- **同会话模型复用**：连续在同机型下重跑 `flowpilot`、`socialnav`、`x-navdp`、`citywalker`、`mbra`、`s2e-bc` 或 `navgpt3-vla` 时自动复用已驻留显存的权重，仅重置 Episode 状态。

---

## 四、CLI 安装与批量评测命令

### 1. 安装依赖与权重

```bash
# 经典基线（DWA / ORCA / MPPI）与可选 ImageGoal（GNM / ViNT / NoMaD）权重
bash scripts/install_nav_baselines.sh --weights

# 2025-2026 点目标模型库 + X-NavDP + ROAM 依赖
bash scripts/install_recent_nav_baselines.sh --cuda --x-navdp --roam

# SocialNav / NavHarness / NavGPT-3 / ROAM SAN 分割器
bash scripts/install_recommended_nav_baselines.sh socialnav navharness navgpt3 roam-san
```

### 2. 单策略与批量运行（支持 `--track`、`--clock-mode` 与 `--exact-pose`）

```bash
# 示例 1：Track A（合法宏观航点）+ 等待决策时钟 + RTK 精确位姿评测 FlowPilot（RGB-only 34 Hz 加速）
bash scripts/run_nav_baselines.sh --policy flowpilot --episodes native-04-s01 \
  --endpoint http://127.0.0.1:8771 --device cuda:2 --ticks 1 --track track-a \
  --clock-mode step-locked --exact-pose --record-video \
  --output .eden/baselines/runs/flowpilot-track-a

# 示例 2：真实同步时钟评测 NavGPT-3 VLA（将 4B VLA 推理耗时计入仿真推进）
bash scripts/run_nav_baselines.sh --policy navgpt3-vla --episodes native-01-s10 \
  --endpoint http://127.0.0.1:8771 --device cuda:2 --ticks 1 --max-steps 100 \
  --clock-mode realtime --exact-pose --record-video \
  --output .eden/baselines/runs/navgpt3-realtime

# 示例 3：批量对比 2025-2026 五项点目标基线
bash scripts/run_recent_nav_baselines.sh --x-navdp --episodes native-02-e02 \
  --worker http://127.0.0.1:8771,cuda:2 --output .eden/baselines/runs/commute

# 示例 4：NavHarness 工具循环（需共享盘 Qwen 8878 在线）
bash scripts/run_navharness.sh --episode native-02-e02 \
  --endpoint http://127.0.0.1:8771 --max-turns 20 \
  --output .eden/baselines/runs/navharness

# 示例 5：ImageGoal 自动采集沿路参考图并运行 NoMaD
goal_dir=.eden/baselines/references/native-02-e02
node nav_baselines/capture_goal_images.mjs native-02-e02 http://127.0.0.1:8771 "$goal_dir" 5
goal_args=(); for image in "$goal_dir"/*.jpg; do goal_args+=(--goal-image "$image"); done
bash scripts/run_nav_baselines.sh --policy nomad --episodes native-02-e02 \
  --endpoint http://127.0.0.1:8771 --device cuda:2 "${goal_args[@]}" \
  --output .eden/baselines/runs/nomad

# 示例 6：ROAM 离线三层稠密语义热图
bash scripts/run_roam_semantics.sh \
  --image .eden/baselines/deploy-20261202/native-02-e02/mbra/native-02-e02/start.jpg \
  --output .eden/baselines/runs/roam-risk.json \
  --dense-map .eden/baselines/runs/roam-risk.npz
```

### 3. 多卡评测与计分

面向多卡服务器（4 / 8 / 16 卡）的大规模 500-Episode 测试集与 300-Episode 验证集评测，平台提供统一总控脚本 [scripts/run_full_benchmark.sh](../scripts/run_full_benchmark.sh)、场景亲和调度器 [scripts/benchmark_orchestrator.py](../scripts/benchmark_orchestrator.py) 与论文级指标聚合器 [nav_cap/eval/benchmark_metrics.py](../nav_cap/eval/benchmark_metrics.py)：

- **核心高效特性**：
  1. **GPU 拓扑**。渲染和策略按可用显存共置或分卡。多模态 VLM 按模型规模和显存选择张量并行度。`--render-replicas-per-gpu` 可以在每张渲染卡上启动多个独立实例，实例使用各自的端口。
  2. **任务调度**。渲染任务按场景分片，减少 CARLA / UE5 地图重载。开启 `--render-queue` 后，调度器按任务的 `maxSeconds` 估计负载。整张 CARLA 地图的预算超过每个进程的平均预算时，空闲进程可以分担这张地图上的长任务。完成原生地图后，进程从共享队列继续领取 UE5 任务。无渲染任务从共享队列动态领取。两种队列都优先提交仿真预算较长的任务。默认 worker 数参考 CPU 亲和性和容器配额，可通过 `--cpu-workers` 调整。
  3. **进程复用和断点续跑**。CoaP worker 跨集复用策略、模型权重、仿真子进程和 HTTP 会话，结果写完后生成 `.done`。同目录续跑按 `_protocol.json` 核对时钟、步数上限、Track、数据清单和生效的 CoaP 配置。v36 之后的新版本还会核对版本号和策略源码与技能库的 SHA-256。同一输出目录由一个运行占用。并行运行各用独立输出目录，并通过 `--render-port-base` 和 `--carla-port-base` 分配不同端口。
  4. **传感器传输和评测口径**。支持的渲染实例在一次响应中返回同帧 RGB 和深度。CARLA 原生 LiDAR 也随帧返回。评测器从仿真器读取参考路径长度、剩余长度与实际行程，用于计算推进度和 SPL。`--deadlock-seconds` 可在诊断跑中提前结束长时间原地停滞的任务，默认值为 `0`。

常用一键命令（支持 `--dry-run` 预检多卡拓扑）：

```bash
# 1. 预检 8 卡 GPU 拓扑规划（不启动任何进程）
bash scripts/run_full_benchmark.sh --gpus 8 --method "vlm-agent,vlm-skill-agent" --vlm-model qwen2.5-vl-32b --split test --dry-run

# 2. 8 卡全量跑核心神经基线 + CoaP（500 test 集，自动生成 leaderboard.md + leaderboard.tex）
bash scripts/run_full_benchmark.sh --gpus 8 --method "coap,flowpilot,citywalker,mbra,s2e-bc,x-navdp,socialnav" \
  --split test --output .eden/results/full_test_core

# 3. 8 卡全量跑本地 vLLM Agent-as-Policy（自动按 TP=2 拉起 3 组 Qwen2.5-VL-32B + 2 组 Render）
bash scripts/run_full_benchmark.sh --gpus 8 --method "vlm-agent,vlm-skill-agent" \
  --vlm-model qwen2.5-vl-32b --split test --output .eden/results/full_test_qwen32b

# 4. 8 卡纯文本推理大模型（8 组 DeepSeek-V4-Flash TP=1 + 无渲染高并发物理 worker）
bash scripts/run_full_benchmark.sh --gpus 8 --method "llm-agent" \
  --vlm-model deepseek-v4-flash --split test --output .eden/results/full_test_deepseek_v4

# 5. 复用已在线的 Render/vLLM 服务做快速小规模验证
bash scripts/run_full_benchmark.sh --gpus 2 --gpu-ids 2,3 --method "dwa,coap,flowpilot,vlm-agent" \
  --split validation --ids "native-04-s01,boulevard-07-e03" --max-steps 60 \
  --render-urls http://127.0.0.1:8771 --vlm-urls http://127.0.0.1:8878/v1 \
  --output .eden/results/mini_verify
```

### 4. CityNav 指标与排名

[统一计分器](../nav_cap/eval/benchmark_metrics.py)读取每条任务的完整终止记录。总体、赛道、渲染后端和难度分组分别聚合，按组内任务等权。排行榜按 CNI 降序排列。SR、Score 和 ZCR 使用 0 到 100 的数值，SPL 使用 0 到 1 的比例。

$$
\mathrm{CNI} = \operatorname{clip}\left(
\frac{7\,\mathrm{SR}+3\,(100\,\mathrm{SPL})+5\,\mathrm{Score}+3\,\mathrm{ZCR}}{18},0,100\right)
$$

四个分量保留原相对权重。计算使用未舍入的分组均值，最后保留两位小数。安全到达要求抵达且没有严重违规。超时、步数耗尽、碰撞等失败任务都进入分母。长时间停滞按原运行的终止条件统计。

| 指标组 | 报表字段与单位 | 读数说明 |
| --- | --- | --- |
| 任务完成 | `SR_pct`、`ARR_pct`、`SPL`、`Prog_pct`、`NE_m` | 安全到达率、总抵达率、成功加权路径效率、推进度和终点剩余距离 |
| 安全与规则 | `Score`、`ZCR_pct`、`CR_pct`、`JWR_pct`、`SVR_pct`、`TOR_pct` | 环境评分、零严重违规率、碰撞率、违规穿行率、信号等违规率和超时率。碰撞另按静态物体、行人、自行车、车辆拆分 |
| 社交行为 | `PS`、`NM`、`GCR`、`SoftV` | 每条任务平均的个人空间侵入人秒、险情次数、群体穿行次数和软违规次数 |
| 运动质量 | `Jerk`、`Rev`、`YawF`、`Revisit_pct` | 加加速度、前后切换、转向反转和空间重访率 |
| 推理成本 | `StepMs`、`P95Ms`、`DelayTicks`、`VlmCalls`、`VlmTokens`、`WallS` | 任务内平均和 P95 单步耗时、延迟步数、模型调用次数、词元数和单任务墙钟时间 |

停住时仍可能持续占用行人的个人空间，PS 按人和物理步累计。请结合险情次数、轨迹和终止原因判断。各项诊断单列展示，环境本身的违规事件和安全评分保持原定义。[近身停滞案例](citynav_personal_space.md) · [当前完整成绩](coap_benchmark_report.md)

以下命令只读逐任务文件，生成 `benchmark_summary.json`、`leaderboard.md` 与 `leaderboard.tex`。每个输入目录选取一个版本的一套记录，避免把同名策略的多次运行合并。

```bash
source tools/eden/env.sh
run=.eden/results/citynav_coap_v105_test
"$EDEN_PY" -m nav_cap.eval.benchmark_metrics --inputs "$run/coap" --out-dir "$run/report"
```

## 五、实测性能与验收记录

### 2026-12-10 CoaP v36 评测吞吐对照

CityNav 的 300 集无渲染验证在同一台机器上完成。旧链路用时 **451.8 秒**，复用仿真进程和减少每步传输后用时 **369.8 秒**，使用动态任务队列和 44 个 worker 后用时 **294.2 秒**，总耗时减少 **34.9%**。三轮均成功 **49/300**。首轮与末轮逐集的结束步数、分数及违规计数一致。机器有 4 张 GPU，容器 CPU 配额为 55 核。

单独对 `transit-07-s21` 测量固定 160 步。一次响应传输 RGB-D 用时 **35.39 秒**，分次传输用时 **39.92 秒**，两轮终点位置一致。另在 4 张卡上同时运行 8 个渲染实例，完成 12 集诊断，每集最多 450 步。使用 45 秒停滞阈值时，`native-04-e22` 在仿真时间 168.8 秒结束，原超时为 549.0 秒，两轮的最终推进度均为 23.91%。

在 12 集定步诊断中，观察到的 4 次停牌违规在修正后均消失。`clinic-07-s20` 曾在第 306 步触发红灯违规，同一渲染实例复跑 360 步未触发严重违规。`native-04-s02` 在匹配渲染条件的原策略与候选策略回放中均记录了行人碰撞。

Track B 的 60 集无渲染配对实验中，公开地图表面代价加权与对照均成功 3 集，平均推进度分别为 29.17% 和 30.79%。本轮撤回了该代价项。

### 1. 2026-12-02 渲染加速、策略修复与双时钟实测（`native-01-s10` WebSocket 闭环）

开启原生写实渲染（`8771`）、RTK 精确位姿，对比优化后的吞吐、单步耗时与真实时钟延迟：

| 方法 | 时钟模式 | 模式 | 步进速率 | 策略耗时 | 环境耗时 | 真实时钟延迟 | 关键验证点 |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| `code-only` (`ticks=2`) | `step-locked` | 实时预览 | 9.8 st/s (`0.90×` 仿真) | 12.2 ms | 86.0 ms | 0 tick | 满血 RGB+Depth+LiDAR+检测框 |
| `code-only` (`ticks=2`) | `realtime` | 实时预览 | 8.2 st/s (`0.76×` 仿真) | 12.4 ms | 107.3 ms | **0 tick** | 高频纯代码推理 `< 100 ms`，零延迟 |
| `flowpilot` (`ticks=1`) | `step-locked` | 快速评测 | 10.3 st/s | 19.1 ms | 54–75 ms | 0 tick | 启用速度头 + 转角截断 + `candidates_xz` |
| `citywalker` (`ticks=1`) | `step-locked` | 实时预览 | **17.1 st/s** | 16.8 ms | 37.9 ms | 0 tick | RGB-only + 非采样帧跳过渲染提速 ~2× |
| `citywalker` (`ticks=1`) | `step-locked` | 快速评测 | **19.1 st/s** (`0.96×` 仿真) | 16.3 ms | 33.8 ms | 0 tick | 接近 1× 实时速度 |
| `mbra` (`ticks=1`) | `step-locked` | 快速评测 | 10.1 st/s | 64.8 ms | 32.4 ms | 0 tick | 5 Hz 非采样帧跳过渲染 |
| `x-navdp` (`ticks=1`) | `step-locked` | 实时预览 | 4.5 st/s | **114.2 ms** | 101.2 ms | 0 tick | 移除 matplotlib 后策略提速 **>10×**（原 1,797 ms） |
| `navgpt3-vla` (`ticks=1`) | `step-locked` | 实时预览 | 5.2 st/s | 153.7 ms | 32.4 ms | **0 tick** | 已修复左右符号取反；7 步推进 `0.35 s` |
| `navgpt3-vla` (`ticks=1`) | `realtime` | 实时预览 | 5.8 st/s | 119.8 ms | 34.8 ms | **+15 tick** | 7 步计入延迟共推进 `1.10 s` 仿真时间 |

### 2. 2026-12-02 CoaP Studio 全量基线 WebSocket 验收（19/19 通过）

在 `native-02-e02` 原生写实渲染模式下，全部 19 项可运行方法均通过端到端加载、推进/语义分析与前端可视化验收（17/17 `/api/evidence/...` 样本链接均返回 `200 OK`，`waytrace` 正确展示未发布说明）：

| 方法 | 状态 | 实测输出与显示字段 |
| --- | :---: | --- |
| `code-only` / `code+rare-vlm` | PASS | RGB+Depth、开放检测框、光滑轨迹簇、实时 Python 技能源码监控 |
| `pure-pursuit` / `dwa` / `orca` / `mppi` | PASS | `goal_xz`、`path_xz`、`waypoint_xz`、速度决策 |
| `flowpilot` | PASS | `goal_xz`、`path_xz`、`waypoint_xz`、`candidates_xz`、速度头控制 |
| `citywalker` / `mbra` / `s2e-bc` | PASS | `goal_xz`、`warmup`、多帧历史就绪后输出局部轨迹 |
| `x-navdp` | PASS | 同步 RGB-D、`goal_xz`、`path_xz`、`waypoint_xz`、`candidates_xz` |
| `socialnav` | PASS | `goal_xz`、`warmup`（1 Hz 五帧历史后输出礼让轨迹） |
| `gnm` / `vint` / `nomad` | PASS | 有序目标参考图校验、`warmup`、参考图匹配分数与路径 |
| `navgpt3-vla` | PASS | `instruction`、`path_xz`、`waypoint_xz` |
| `vlm-waypoints` | PASS | `goal_xz`、`menu` 编号圆点投影与模型决策依据 |
| `navharness` | PASS | `instruction`、`goal_xz`、`request` 工具流与局部 LiDAR 地图 |
| `roam` | PASS | `risk`、`steppable`、`preferred_area` 三层稠密热图 + 语义标签 |

### 3. 2026-12-03 Track A / B / C 公平评测协议同场景配对实测

1. **全 15 类城市布局 30 验证集 × 3 赛道 × 4 策略（360 次无渲染配对，数据见 [paired_30val_4policies.json](../.eden/results/nav_cap/track_protocol/paired_30val_4policies.json)）**：

| 策略 | Track A（合法街角点目标）Safe / 分 / Jaywalk | Track B（BEV走廊+静态图）Safe / 分 / Jaywalk / PubMap | Track C（精准社交控制）Safe / 分 / Jaywalk |
| --- | :---: | :---: | :---: |
| `pure-pursuit` | `2/30` · `76.67` · **`1`** | `2/30` · `77.13` · `0` · `30/30` | `4/30` · `75.53` · `0` |
| `dwa` | **`5/30`** · `87.40` · **`1`** | `3/30` · `87.53` · `2` · `30/30` | `2/30` · `90.40` · `2` |
| `orca` | `4/30` · `85.33` · `6` | `2/30` · `82.67` · `10` · `30/30` | `4/30` · `87.80` · `0` |
| **`coap` (`code-only`)** | **`5/30`** · `84.40` · **`2`** | **`3/30`** · `85.07` · `7` · `30/30` | **`6/30`** · `85.07` · **`0`** |

2. **Live Rendered RGB-D 实景 Track A vs Track C 配对实测（`http://127.0.0.1:8771` · GPU 2 外置基线 / GPU 3 CoaP GDINO · RTK 位姿 · `native-04-s01` + `boulevard-07-e03`）**：

| 策略 | `native-04-s01` (CARLA) Track A vs Track C | `boulevard-07-e03` (UE5) Track A vs Track C | 协议公平性结论 |
| --- | --- | --- | --- |
| `flowpilot` (20 Hz RGB) | `A: 82.0 (526步, 边界)` vs `C: 82.0 (527步, 边界)` | `A: 78.0 (1314步, 红灯)` vs `C: 78.0 (1325步, 红灯)` | **0 次乱穿**，Track A 与 Track C 步数与表现几乎完全对齐 |
| `citywalker` (5 Hz RGB) | `A: 76.0 (293步, 乱穿)` vs `C: 82.0 (346步, 边界)` | **`A: 100.0 (600步, 0违规)` vs `C: 100.0 (600步, 0违规)`** | 大道场景 Track A/C 均零违规 |
| `x-navdp` (5 Hz RGB-D) | `A: 82.0 (150步, 边界)` vs `C: 82.0 (508步, 边界)` | `A: 82.0 (155步, 路灯)` vs `C: 82.0 (155步, 路灯)` | **0 次乱穿**，UE5 街区深度推理与 Track A 兼容一致 |
| **`coap` (10 Hz RGB-D+LiDAR)** | **`A: ✅ 到达 (88.0, 796步, 0严重违规)`** vs **`C: ✅ 到达 (88.0, 886步, 0严重违规)`** | **`A: 100.0 (0严重违规)`** vs **`C: 90.0 (0严重违规)`** | **唯一在实景 Track A/C 均达成零严重违规安全到达的策略**，且 Track A U 型走廊更快 |

### 4. 2026-12-03 全量 20 项闭环方法 Smoke Test 与多卡流水线端到端验证

1. **全量 20 项闭环方法对应 Track A / B / C 实景 Smoke Test（`native-04-s01`，注：`coap` 代表 `code-only` 主路径；统一聚合输出见 [benchmark_smoke_all20_report/leaderboard.md](../.eden/results/benchmark_smoke_all20_report/leaderboard.md)）**：
   - **Track A（经典 + 点目标 + CoaP，11/11 PASS）**：`pure-pursuit`、`dwa`、`orca`、`mppi`、`flowpilot`、`citywalker`、`mbra`、`s2e-bc`、`x-navdp`、`socialnav`、`coap`；
   - **Track B（Agent-as-Policy + VLA + 工具代理，6/6 PASS）**：`vlm-agent`（`parse_ok=100%`, `6,035 tok`）、`vlm-skill-agent`（`parse_ok=100%`, `6,233 tok`）、`llm-agent`（`parse_ok=100%`, `4,157 tok`）、`vlm-waypoints`、`navharness`、`navgpt3-vla`；
   - **Track C（ImageGoal + 自动参考图采集，3/3 PASS）**：`capture_goal_images` → `gnm`、`vint`、`nomad`。
2. **多卡总控脚本端到端小规模闭环验证（`scripts/run_full_benchmark.sh`）**：
   - 验证了 8 卡 `--dry-run` 自动拓扑规划（`x-navdp` 8×Render+Policy、`Qwen2.5-VL-7B` 4R+4V、`Qwen2.5-VL-32B` 2R+3×TP2、`Qwen2.5-VL-72B` 4R+1×TP4、`DeepSeek-V4-Flash` 8×TP1+48 CPU workers，0 卡闲置）；
   - 验证了 5 方法 × 2 集（`dwa`, `coap`, `flowpilot`, `vlm-agent`, `vlm-skill-agent` × `native-04-s01`, `boulevard-07-e03`）真实调度、汇总与 `benchmark_summary.json` / `leaderboard.md` / `leaderboard.tex` 一键产出（`.eden/results/pipeline_e2e_verify/report/`）。

### 5. 历史整集基线验收存档

- 原生渲染 `native-02-e02`（普通 GPS/IMU、严规即停、护盾关闭）五项点目标基线整集记录见 [deploy-20261202/results.json](../.eden/baselines/deploy-20261202/results.json)（MBRA 34.55 s 到达、安全分 100、SPL 0.9538；其余 4 项分别在 7.2–20.3 s 触碰场景边界或行人）。
- 2026 推荐七项方法接入范围、轨迹与视频索引见 [rollout-20261202/results.json](../.eden/baselines/rollout-20261202/results.json)。
- 经典基线与 ImageGoal 验收记录见 `.eden/baselines/verification.json`。
