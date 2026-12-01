# AL_Walker Code-Only-as-Policy (CoaP) 落地总结与实测报告

## 1. 已交付的核心模块与文件

全部代码按真实物理世界纯传感器原则落地（严禁读取仿真器真值，策略仅依赖原始 `RGB` / `Depth` / `2D LiDAR` / `IMU` / `GPS` / `Route & Checkpoints`）：

- **配置与模型脚本**：
  - [nav_cap_default.yaml](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/configs/nav_cap_default.yaml) · [evolution_config.yaml](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/configs/evolution_config.yaml) · [vllm_models.yaml](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/configs/vllm_models.yaml)
  - [serve_vllm.sh](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/scripts/serve_vllm.sh)（含项目内 [sitecustomize.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/scripts/_vllm_compat/sitecustomize.py) 安全隔离损坏 ABI 的 `flash_attn`，使本地 `Qwen-3.6-35B-A3B-FP8` 在单张 RTX 4090 上稳定运行 `TRITON_ATTN + TORCH_SDPA + Triton FP8 MoE`）
  - [run_benchmark.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/scripts/run_benchmark.py) · [evolve_skills.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/scripts/evolve_skills.py) · [run_web_studio.sh](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/scripts/run_web_studio.sh)
- **Layer 0 零真值纯物理适配器**：
  - [types.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/types.py) · [citynav_adapter.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/adapters/citynav_adapter.py)（同步拉取 `city-native` 与 `city-ue` 的同帧 RGB/Depth/LiDAR 与传感器时间戳、角度元数据、必经点）
- **Layer 1 纯传感器物理感知技能重建层**：
  - [state_estimator.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/perception/state_estimator.py)（延迟补偿 EKF + IMU + LiDAR 扫描匹配 + **起始锚点城市峡谷 GPS 多径偏置在线标定**）
  - [local_manifold.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/perception/local_manifold.py)（Corner-Safe 防切弯路由流形 + 2D LiDAR 滚动静态占据图与 `scipy` 精确 EDT-SDF 梯度 + 遮挡边缘检测）
  - [dynamic_tracker.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/perception/dynamic_tracker.py)（背景差分聚类 + 静止杆件过滤 + SORT-2D 卡尔曼多目标跟踪 + **涌现社交群组凸包检测**）
  - [traffic_semantic.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/perception/traffic_semantic.py) & [rare_vlm_oracle.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/perception/rare_vlm_oracle.py)（L1 LiDAR 横穿车流间隙 + L2 OpenCV 轻量红绿灯/斑马线/施工围挡检测 + L3 严格门控冷却的异步 Rare-VLM 语义顾问）
- **Layer 2 & 4 可进化纯代码技能库、AST 沙箱与独立安全护盾**：
  - [seed_skills.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/skills/seed_skills.py)（10 个纯 Python 种子技能）· [registry.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/skills/registry.py) · [skill_registry.json](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/skills/evolved/skill_registry.json)（已含离线进化晋升的 `v1` 技能库）
  - [sandbox.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/harness/sandbox.py) · [api_primitives.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/harness/api_primitives.py) · [safety_shield.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/harness/safety_shield.py) · [policy_engine.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/harness/policy_engine.py)
- **Layer 3 连续 BEV 矢量场与非完整运动学执行层**：
  - [manifold_field.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/field/manifold_field.py) · [social_field.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/field/social_field.py) · [gate_field.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/field/gate_field.py) · [streamline_controller.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/field/streamline_controller.py)
- **离线 vLLM 技能进化与评测套件**：
  - [failure_forensics.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/evolution/failure_forensics.py) · [llm_architect.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/evolution/llm_architect.py) · [evolution_loop.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/evolution/evolution_loop.py) · [benchmark_runner.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/eval/benchmark_runner.py)
- **炫酷的实时交互网页端测试台**：
  - [server.py](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/web/server.py) · [index.html](file:///inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Projects/Code_World/AL_Walker/nav_cap/web/static/index.html)

---

## 2. 实测验证结果

### 2.1 自动化测试套件（全部通过）
- `tests/test_nav_cap_core.py` + `tests/test_web_studio.py`：**8/8 通过（5.04s）**，覆盖：
  - Corner-Safe 流形防切弯、AST 沙箱恶意代码拦截、10 个种子技能编译与计时、OpenCV 红灯检测、SafetyShield 硬急停、矢量场流线无死点、零真值 `worker.mjs` 闭环，以及网页测试台 REST + AST 在线编辑拦截 + WebSocket 实时推流 UE5 RGB/Depth/BEV 矢量场。
- 原生 CityNav 回归测试 `node --test tests/*.test.mjs`：**全部通过（零破坏）**。

### 2.2 真实物理调试演进（UE5 原生渲染 `native-01-s01`，100% Code-Only）
在真实渲染闭环中通过轨迹切片依次定位并修复了三大物理世界难题：

| 迭代 | 关键改进 | `personal_space_ps` | `near_misses` | `worst_ttc_s` | `jaywalk` | 综合目标分 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 初始版 | 初始种子技能与默认追踪器 | 44.55 | 14 | 0.084 s | 0 | -242.2 |
| 修复 1 | 修复技能激活标志复用 + 过滤静态街景杆件假行人 + 人行道走廊收紧 | 12.25 | 7 | 0.469 s | 1 | -64.9 |
| 修复 2 | 加入**起始锚点城市峡谷 GPS 偏置在线标定**（实测校准 0.80m 静态漂移） | **6.10** | **0** | **1.525 s** | **0** | **-18.1** |

### 2.3 有渲染离线技能库进化（本地 `Qwen-3.6-35B-A3B-FP8` + UE5 渲染）
- 运行 `scripts/evolve_skills.py --endpoint http://127.0.0.1:8771` 后，本地 vLLM 自主分析渲染训练集失败切片，为 `ManifoldCruiseSkill` 合成了带动态近人距离与 TTC 衰减的 **`ManifoldCruiseSkill v2`**，通过 AST 沙箱校验并在独立渲染验证集上单调晋升至 **`Registry v1`**：
  - 独立渲染验证集 `Mean Score`：**66.0 → 75.0（+9.0）**
  - `Group Intrusions`：**1.00 → 0.00**
  - `Val Composite Objective`：**-37.25 → -32.00（+5.25）**

### 2.4 原生 UE5 3D 写实街区实测对比（5 条任务：`native-01-s01/s04/s07/s08/s10`）

| 指标 | 100% Code-Only（0 VLM） | Code + Rare-VLM（`Qwen-3.6-35B-A3B-FP8`） |
| --- | ---: | ---: |
| **成功率 SR** | **20.0%（1/5）** *(高于参考控制器 12.5%)* | **20.0%（1/5）** |
| **SPL** | **0.1881** | **0.1881** |
| **行人碰撞 / 闯红灯** | **0 / 0** | **0 / 0** |
| **个人空间侵入 (人·秒)** | 9.69 | **9.22** |
| **静态碰撞次数** | 4 | **3** |
| **综合目标分** | -16.983 | **-14.823** |
| **快回路策略均值耗时** | **8.53 ms**（>115 Hz） | **8.53 ms**（异步非阻塞零拖慢） |
| **VLM 调用帧占比** | **0.00%（0 次）** | **1.15%（仅 6 次，< 2% 目标）** |
| **沙箱回退率** | **0.00%** | **0.00%** |

---

## 3. 实时服务与网页端测试台使用说明

当前本机已就绪三套在线服务：
1. **CoaP 交互式网页测试台**：打开 `http://127.0.0.1:8790/`
   - 左视口：UE5 实时机器人第一视角 RGB + 可切换 Metric Depth 画中画 + 信号灯/安全护盾/VLM% HUD；
   - 右视口：实时 BEV 矢量场箭头 + 2D LiDAR 点云 + 曲率着色 Corner-Safe 流形 + RK4 规划流线 + 跟踪动态体速度矢量与社交环流圈 + 涌现群组凸包 + 实际轨迹；
   - 底部工作台：实时高亮显示当前执行的纯 Python 技能源码、生效参数、Rare-VLM 监控，支持切换至**技能库浏览器**在线修改代码并经 AST 沙箱校验后**一键热更新**；
   - 右侧控制栏：自由切换原生 UE5 社交/长距离/合成任务、机型（`go2/b2/g1`）、`100% CODE-ONLY` vs `CODE + RARE-VLM` 模式、矢量场滑块实时微调及社交评分看板。
2. **UE5 写实街景渲染后端（GPU 0）**：`http://127.0.0.1:8771/`（启动命令：`bash tools/visual/run.sh --native --photo-gpu 0 --port 8771`）
3. **本地开源 vLLM 服务（GPU 3，`Qwen-3.6-35B-A3B-FP8`）**：`http://127.0.0.1:8000/v1`（启动命令：`bash scripts/serve_vllm.sh --gpu 3 --port 8000`）
