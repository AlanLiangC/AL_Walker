
# AL_Walker 城市社交导航框架架构设计文档

> **核心范式**：Training-Free + Harness 运行时编排 + 上层 Code-as-Policies（CaP）规则调度 + 底层连续矢量场/流线执行

---

## 1. 设计动机与核心思想

城市环境下的社交导航（Social Navigation）同时包含两类数学性质截然不同的子问题：

1. **强离散、强语义的交通与社会规则**：如红绿灯相位切换、停止线驻留、让行优先级、导航跟随模式切换。这类问题适合用显式逻辑与条件分支表达。
2. **强连续、高动态的几何与运动学约束**：如多弯折道路贴合、动态行人/车辆绕行、平滑加减速与防抖动控制。这类问题适合用连续可微的动力学场表达。

本框架采用**快慢回路解耦（Dual-Loop Decoupling）**架构，无需训练模型权重（Training-Free），通过 **Harness** 将大模型的代码生成能力封装在确定性、可校验、可兜底的运行容器中：

* **慢回路（事件驱动 / 1–5 Hz）**：由 Code-as-Policies（CaP）根据结构化环境状态生成或更新规则调度代码，输出**连续矢量场的调控参数与模式开关**。
* **快回路（高频闭环 / 20–50+ Hz）**：由确定性的**BEV 连续矢量场引擎**合成瞬时速度场并做 RK4 流线积分，叠加底层**安全护盾（Safety Shield）**，输出平滑且合规的控制指令 `(v, ω)`。

---

## 2. 系统总体架构

```text
[ 仿真器 / 传感器输入 (BEV / 定位 / 感知) ]
                    │
                    ▼
┌──────────────────────────────────────────────────────────┐
│ 1. 状态抽象层 (WorldState & SimAdapter)                   │
│    统一 BEV 坐标系与物理单位，提取车道/红绿灯/障碍/目标     │
└───────────────────┬──────────────────────────────────────┘
                    │
       ┌────────────┴────────────┐
       │ (事件触发 / 慢回路)      │ (每帧同步 / 快回路)
       ▼                         ▼
┌─────────────────────┐   ┌────────────────────────────────┐
│ 2. CaP 策略生成层    │   │ 4. 连续矢量场与流线执行层        │
│   Event Trigger     │   │   - 弯道流形引导场 (Frenet+SDF) │
│   LLM Code Gen      │   │   - 动态障碍排斥+环流场 (Vortex) │
└──────────┬──────────┘   │   - 红绿灯时空门控场 (Gate)     │
           ▼              │   - 场叠加 + RK4 流线积分跟踪   │
┌─────────────────────┐   └───────────────┬────────────────┘
│ 3. Harness 沙箱校验  │  下发 FieldParams  │
│   AST 白名单检查     ├───────────────────┘
│   超时隔离 / 参数裁剪 │
│   Fallback 自动降级  │
└─────────────────────┘                   ▼
                          ┌────────────────────────────────┐
                          │ 5. 底层安全护盾 (Safety Shield) │
                          │   硬碰撞检测 / 越线 / 闯红灯兜底 │
                          └───────────────┬────────────────┘
                                          ▼
                                 [ 底层控制指令 (v, ω) ]

```

---

## 3. 底层：BEV 连续矢量场与流线执行引擎

在 BEV 平面上，将机器人位置记为 $\mathbf{p} = (x, y)^\top$，合成连续速度场 $\mathbf{v}(\mathbf{p}, t)$ 由三个正交职责的分量场叠加而成：

$$\mathbf{v}(\mathbf{p}, t) = \mathbf{v}_{\text{manifold}}(\mathbf{p}) + \mathbf{v}_{\text{social}}(\mathbf{p}, t) + \mathbf{v}_{\text{gate}}(\mathbf{p}, t)$$

### 3.1 复杂弯道流形引导场 $\mathbf{v}_{\text{manifold}}$

针对连续 S 弯、急弯与多折线道路，摒弃易导致“切弯越界”的全局直线吸引场，采用 **Frenet-Serret 局部投影 + 道路边界有向距离场（SDF）**：

* **切向巡航分量**：将 $\mathbf{p}$ 投影至参考中心线样条 $\Gamma(s)$，沿道路切线方向 $\mathbf{t}(s)$ 施加前向引导速度 $v_{\text{cruise}}(\kappa) \cdot \mathbf{t}(s)$，其中巡航速度随前方曲率 $\kappa$ 自适应衰减。
* **法向恢复与边界势垒**：沿法线方向 $\mathbf{n}(s)$ 计算横向偏移 $d$，施加向中心线（或 CaP 指定的横向偏置 $d_{\text{bias}}$）收敛的恢复力 $-k_{\text{lane}}(d - d_{\text{bias}})\mathbf{n}(s)$；当 $\vert{}d\vert{}$ 逼近道路半宽 $W/2$ 时，通过道路边界 SDF 施加陡峭的向内排斥势垒。

### 3.2 动态障碍排斥与切向环流场 $\mathbf{v}_{\text{social}}$

对影响半径 $R_i$ 内的第 $i$ 个动态障碍物（行人/车辆），位置为 $\mathbf{o}_i(t)$、速度为 $\mathbf{u}_i(t)$，记相对向量 $\mathbf{r}_i = \mathbf{p} - \mathbf{o}_i$，距离 $d_i = \Vert{}\mathbf{r}_i\Vert{}$：

* **径向排斥分量**：防止碰撞，随距离减小非线性增强：

$$\mathbf{v}_{\text{rep}, i} = k_{\text{rep}} \cdot \phi(d_i, R_i) \cdot \frac{\mathbf{r}_i}{d_i}$$


* **切向环流分量（Vortex / Deflection）**：消除正对障碍物时的局部平衡死点（Freeze Robot），引导流线顺滑绕行：

$$\mathbf{v}_{\text{vor}, i} = s_i \cdot \omega_{\text{vortex}} \cdot \psi(d_i, R_i) \cdot \mathbf{R}_{90^\circ} \frac{\mathbf{r}_i}{d_i}$$



其中旋转方向 $s_i \in \{+1, -1\}$ 根据障碍物相对运动方向与道路可通行侧宽自动选定（优先从行人后方或道路空旷侧绕行）。

### 3.3 红绿灯时空门控场 $\mathbf{v}_{\text{gate}}$

当 `stop_line_active == True` 时，在停止线纵向位置 $s_{\text{stop}}$ 前方的制动区间 $[s_{\text{stop}} - L_{\text{brake}}, s_{\text{stop}}]$ 内施加高阻尼反向减速势垒，使合成速度场的纵向分量在停止线前平滑衰减至 $0$；绿灯放行时门控场瞬时清零。

### 3.4 流线积分与运动学跟踪

* 在每个快回路控制周期，以当前位姿为起点，采用 **4 阶 Runge-Kutta（RK4）** 沿 $\mathbf{v}(\mathbf{p}, t)$ 向前积分生成短时域平滑参考流线 $\{\mathbf{p}_k\}_{k=0}^H$。
* 对合成速度施加最大线速度 $v_{\max}$、最大加速度 $a_{\max}$ 与最大曲率/角速度 $\omega_{\max}$ 限幅，输出 `(v, ω)` 驱动底层执行器。

---

## 4. 上层：Training-Free Code-as-Policies (CaP) 规则调度

LLM 不直接输出底层轮速或离散航点，而是编写**无状态/轻状态的策略调度函数**，通过调用受控 API 动态调整底层矢量场的参数。

### 4.1 原子 API 契约（API Primitives）

**只读查询原语（Observation APIs）**：

```python
get_ego_state() -> EgoState
# 返回: (x, y, yaw, v, stuck_duration_s)

get_road_geometry(lookahead_m: float = 15.0) -> RoadGeo
# 返回: (center_offset_m, heading_err_rad, max_curvature, lane_width_m, left_clear_m, right_clear_m)

get_traffic_light() -> TrafficLight
# 返回: (state: "RED"|"YELLOW"|"GREEN"|"NONE", dist_to_stop_line_m, time_remaining_s)

get_dynamic_agents(radius_m: float = 15.0) -> list[AgentInfo]
# 返回: 列表，每项包含 (rel_x, rel_y, vx, vy, dist_m, ttc_s, agent_type: "PED"|"VEH")

get_nav_goal() -> NavGoal
# 返回: (dist_m, bearing_rad, mode: "POINT"|"FOLLOW")

```

**参数调度原语（Action APIs — 唯一控制出口）**：

```python
set_field_params(
    v_max: float,            # 最大巡航速度 (m/s)
    k_lane: float,           # 车道中心恢复增益
    k_repulse: float,        # 障碍物径向排斥增益
    w_vortex: float,         # 切向绕行环流增益
    social_radius: float,    # 社交舒适禁通半径 (m)
    stop_line_active: bool,  # 是否激活红绿灯停止线门控场
    lateral_bias: float      # 目标横向偏置 (m，左正右负)
) -> None

```

### 4.2 事件驱动触发机制（Event Trigger）

为消除 LLM 推理延迟对高频控制的影响，仅在以下状态跃迁事件发生时触发 LLM 重新生成/更新策略代码，其余时间复用当前缓存的策略函数：

1. **信号灯状态变化**：新进入路口范围，或红绿灯相位切换。
2. **道路几何突变**：前方 `lookahead_m` 内最大曲率超过入弯阈值。
3. **近场社交交互**：出现动态障碍物满足 `ttc_s < 3.0` 或 `dist_m < social_alert_radius`。
4. **卡滞检测（Anti-Freeze）**：机器人非红灯等待状态下，连续 $T_{\text{stuck}}$ 秒速度低于阈值。
5. **任务指令变更**：导航目标或跟随模式发生切换。

### 4.3 典型 CaP 策略代码示例

```python
def select_navigation_policy():
    tl = get_traffic_light()
    road = get_road_geometry(lookahead_m=15.0)
    agents = get_dynamic_agents(radius_m=10.0)
    ego = get_ego_state()

    # 默认巡航参数
    v_max = 1.5
    k_lane = 1.2
    k_repulse = 1.0
    w_vortex = 0.8
    social_radius = 1.2
    stop_line_active = False
    lateral_bias = 0.0

    # 1. 红绿灯规则优先
    if tl.state in ("RED", "YELLOW") and 0.0 < tl.dist_to_stop_line_m < 12.0:
        stop_line_active = True
        v_max = min(v_max, 0.8)

    # 2. 急弯主动降速与收紧车道约束
    if road.max_curvature > 0.15:
        v_max = min(v_max, 0.9)
        k_lane = 2.0

    # 3. 近场行人社交礼让与环流绕行
    near_peds = [a for a in agents if a.agent_type == "PED" and a.dist_m < 4.5]
    if near_peds:
        v_max = min(v_max, 0.7)
        social_radius = 1.6
        w_vortex = 1.5  # 增强切向平滑绕行

    # 4. 非红灯卡滞脱困
    if not stop_line_active and ego.stuck_duration_s > 3.0:
        w_vortex = 2.2
        lateral_bias = 0.5 if road.left_clear_m > road.right_clear_m else -0.5

    set_field_params(
        v_max=v_max, k_lane=k_lane, k_repulse=k_repulse,
        w_vortex=w_vortex, social_radius=social_radius,
        stop_line_active=stop_line_active, lateral_bias=lateral_bias
    )


## 5. 中枢：Harness 运行时容器与安全护盾

Training-Free 系统的可靠性完全取决于 Harness 的确定性边界控制：

### 5.1 沙箱与契约校验（Sandbox & Guard）

* **AST 静态白名单**：解析 LLM 生成代码的抽象语法树，严禁 `import`、`exec`、`eval`、`open`、属性反射及无界 `while` 循环；仅允许调用注册的原子 API 与基础算术/比较运算。
* **执行隔离与超时**：单次策略函数执行设置严格超时（如 `10 ms`），捕获除零、空指针、类型错误等运行时异常。
* **参数硬裁剪（Clamping）**：对 `set_field_params` 传入的所有数值执行物理合法区间裁剪（例如 `v_max ∈ [0.0, 2.0]`，`social_radius ∈ [0.6, 3.0]`）。

### 5.2 确定性回退策略（Fallback Policy）

当发生 LLM 响应超时、AST 校验失败或运行时异常时，Harness 自动无缝切换至内置的保守确定性策略（保持当前车道、低速巡航、严格响应红灯、放大安全半径），并将异常日志记录到上下文缓冲区供下次触发纠偏。

### 5.3 底层高频安全护盾（Safety Shield）

独立于 LLM 与矢量场参数，在控制指令下发前做最终硬拦截：

* **硬碰撞拦截**：若预测短时域内与任意静态/动态障碍物最小距离小于硬安全阈值 $d_{\text{hard}}$，强制触发急停或最大减速。
* **硬规则拦截**：若红灯状态下即将越过停止线，或即将冲出道路硬边界，直接覆盖纵向/横向控制量。

---

## 6. 推荐目录结构与分阶段开发计划

### 6.1 仓库目录结构（`AL_Walker/nav_cap/`）

```text
AL_Walker/
├── sim/                        # 既有仿真器
├── nav_cap/
│   ├── adapters/
│   │   └── sim_adapter.py      # 仿真器观测/控制桥接，统一 BEV 坐标系
│   ├── perception/
│   │   └── world_state.py      # 结构化 WorldState 数据类定义
│   ├── field/
│   │   ├── manifold_field.py   # Frenet 切向引导 + 道路边界 SDF 势场
│   │   ├── social_field.py     # 动态障碍排斥 + 切向环流（Vortex）场
│   │   ├── gate_field.py       # 红绿灯停止线时空门控场
│   │   └── field_planner.py    # 场叠加 + RK4 流线积分 + 运动学跟踪
│   ├── harness/
│   │   ├── api_primitives.py   # 暴露给 LLM 的只读查询与参数调度原语
│   │   ├── sandbox.py          # AST 白名单校验、超时控制与参数裁剪
│   │   ├── policy_engine.py    # 事件触发器、LLM 调用缓存与 Fallback 切换
│   │   └── safety_shield.py    # 底层硬安全护盾
│   ├── prompts/
│   │   ├── system_prompt.md    # API 契约、坐标系规范与规则约束
│   │   └── few_shot_rules.py   # 典型城市场景规则示例
│   └── eval/
│       ├── metrics.py          # 核心指标计算
│       └── benchmark_runner.py # 批量场景自动化评测
└── configs/
    └── nav_cap_default.yaml    # 矢量场默认权重、触发阈值与安全边界

```

### 6.2 分阶段里程碑（Milestones）

| 阶段 | 核心目标 | 关键交付物 | 验收标准 |
| --- | --- | --- | --- |
| **M1：仿真桥接与状态抽象** | 打通仿真器到标准 BEV 状态的双向闭环 | `sim_adapter.py`, `world_state.py` | 每帧输出统一坐标系 `WorldState`，稳定接收 `(v, ω)` 指令 |
| **M2：连续矢量场引擎** | 不接 LLM，纯矢量场跑通复杂弯道与避障 | `field/` 全套模块 | 多弯折道路不切弯、动态绕障无死点、红灯前平稳刹停 |
| **M3：Harness 与安全护盾** | 构建零信任代码沙箱与底层硬兜底 | `api_primitives.py`, `sandbox.py`, `safety_shield.py` | 非法代码/越界参数 100% 拦截并降级 Fallback；护盾守住碰撞与红灯底线 |
| **M4：事件驱动 CaP 闭环** | 接入 LLM 实现 Training-Free 规则编排 | `policy_engine.py`, `prompts/` | 仅在状态跃迁时触发 LLM；常规巡航 0 LLM 延迟 |
| **M5：社交基准评测** | 量化评估与消融实验 | `eval/` 模块与评测报告 | 输出覆盖四类规则的自动化测试指标与对比分析 |

---

## 7. 评测指标体系

| 维度 | 指标 | 说明 |
| --- | --- | --- |
| **任务完成** | Success Rate (SR) / SPL | 规定时间内无碰撞到达终点或稳定跟随目标的比例及路径效率 |
| **规则合规** | Red-Light Violation / Out-of-Lane Rate | 闯红灯次数、压线/冲出车道边界的时间占比 |
| **社交舒适** | Personal Space Intrusion / Min TTC | 侵入行人舒适半径（如 `< 0.8 m`）的次数与最差碰撞时间 |
| **运动平滑** | Mean Jerk / Curvature Jump | 纵向与横向加加速度均值、轨迹曲率突变频次 |
| **系统效率** | Fast-Loop Hz / LLM Trigger Rate / Fallback Rate | 快回路控制频率、LLM 平均触发间隔、沙箱拦截与回退比例 |

```

```