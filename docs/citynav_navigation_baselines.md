# CityNav 导航基线

基线从 `CityNavPhysicalAdapter` 读取传感器，输出仿真器的 `throttle`、`turn` 和 `brake`。Runner 使用普通 GPS/IMU、清单中的 Episode 种子、Go2 和 10 Hz 策略控制。内部事件与安全分只进入评测记录。指定 `--endpoint` 可使用写实后端，原生街区提供同帧 RGB、Depth 和 LiDAR，合成街区提供 UE5 RGB 与模拟 LiDAR。

## 2025–2026 年点目标基线

以下方法使用公开权重，在 CityNav 上直接推理。它们接收前视 RGB，以及由普通 GPS/IMU 估计位姿和清单路线生成的局部点目标。FlowPilot 沿路线前视 20 m，其余模型前视 3 m 并在转角处截断。模型航点使用统一的跟踪器转换为速度和角速度，评测默认关闭护盾。

| CLI 名称 | 公开版本 | 可用来评估的行为 |
| --- | --- | --- |
| `flowpilot` | CoRL 2026，公开的 20 Hz streaming point-goal 权重 | 人行道边界、迎面会车、行人避让。使用标准版 CityNav 前视相机和点目标，关闭可选路线栅格。[项目](https://vail.cs.ucla.edu/FlowPilot/) · [目标距离约定](https://github.com/VAIL-UCLA/FlowPilot/blob/b2085801f34eb55c66f141ecbc46f93483aa172e/README.md) · [权重](https://huggingface.co/UCLA-VAIL/Navigation-Model-Zoo-Public/tree/af52d30827b32f694c08e6232abd7ca7c75a5969/FlowPilot_Official) |
| `s2e-bc` | ICLR 2026 工作的公开 `S2EBC-PG-Web100` 行为克隆检查点 | 基于视觉历史的局部多模态航点。CityNav 以 5 Hz 采样 11 帧。[项目](https://metadriverse.github.io/s2e/) |
| `citywalker` | CVPR 2025，公开的 CityWalker 点目标模型 | 城市局部路线跟踪。按上游训练输入格式拼接 5 个估计历史位姿和当前局部目标。公开推理示例会填随机目标，此处修正为路线目标。其 ONNX 极坐标嵌入对零向量输出 NaN，适配器传入沿正横轴偏移 1 µm 的坐标以保持零角度。[项目](https://ai4ce.github.io/CityWalker/) · [训练输入源码](https://github.com/ai4ce/CityWalker/blob/ab0ef60b17dc4d1d16c7d95dd143e6dac91abed1/data/teleop_dataset.py) |
| `mbra` | 2025，公开的 MBRA 点目标模型 | 小尺寸视觉历史能否迁移到 CityNav 的遮挡与绕行场景。[论文](https://arxiv.org/abs/2505.05592) |
| `x-navdp` | CoRL 2026，公开的 RL 后训练权重 | 使用同步的 RGB-D、局部点目标和普通位姿估计，对比边界避让和遇障恢复。提供 Go2 和 G1 模式，本机验收使用 Go2。 [代码](https://github.com/InternRobotics/NavDP/tree/master/baselines/x-navdp) · [权重](https://huggingface.co/InternRobotics/X-NavDP) |

### 部署与运行

在一个终端启动原生渲染服务，再在另一个终端安装权重并运行整套基线。

```bash
bash tools/visual/run.sh --native --photo-gpu 0 --port 8771
```

```bash
bash scripts/install_recent_nav_baselines.sh --cuda --x-navdp
bash scripts/run_recent_nav_baselines.sh --x-navdp --episodes native-02-e02 \
  --worker http://127.0.0.1:8771,cuda:0 --output .eden/baselines/runs/commute
```

安装脚本固定公开模型库和 X-NavDP 源码版本，并校验权重 SHA-256。仅需四个 RGB 模型时省略命令里的 `--x-navdp`。批量脚本默认使用 `127.0.0.1:8771,cuda:0`，输出目录需为新目录。每增加一个独立渲染服务，可以多传一个 `--worker URL,DEVICE`。同机多服务需要不同的 HTTP 和 CARLA RPC 端口，例如用 `CITYNAV_CARLA_PORT=24615 bash tools/visual/run.sh --native --photo-gpu 1 --port 8891` 启动第二个服务。每个服务同一时间运行一个基线。

单独运行时用 `scripts/run_nav_baselines.sh --policy flowpilot`，指定 `--endpoint`、`--ticks 1`、`--device` 和 `--output`，加 `--record-video` 生成视频。批量运行自动保存视频。汇总在输出根目录的 `results.json`，每个 Episode 目录含 `result.json`、`trace.jsonl`、`rgb.mp4` 和首末帧。视频使用仿真时钟，包含初始观测及每次动作后的观测。

批量脚本以 50 ms 步长推进。FlowPilot 以 20 Hz 推理，CityWalker、MBRA、S2E-BC 和 X-NavDP 以 5 Hz 推理，两次推理之间沿用上次控制。X-NavDP 保留上游位姿引导和轨迹打分，适配器将 CityNav 的普通 GPS/IMU 位姿转换至它的坐标系，并使用仿真同步步进控制决策间隔。FlowPilot 训练使用鱼眼相机，本协议使用 CityNav 标准前视相机。相对目标与控制航点记录在 `trace.jsonl`。

### 2026-12-02 完整 Episode 验收

在原生渲染的 Go2 通勤高峰 `native-02-e02` 上使用清单种子 `184782051`、普通 GPS/IMU 和统一航点跟踪器，护盾关闭。五次均运行到仿真器的终止条件。

| 方法 | 终止原因 | 仿真耗时 | 步数 | 安全分 | SPL |
| --- | --- | ---: | ---: | ---: | ---: |
| FlowPilot | 碰撞场景边界 | 7.20 s | 144 | 82 | 0 |
| S2E-BC | 碰撞场景边界 | 10.60 s | 212 | 82 | 0 |
| CityWalker | 行人碰撞 | 20.30 s | 406 | 62 | 0 |
| MBRA | 到达，无违规 | 34.55 s | 691 | 100 | 0.9538 |
| X-NavDP | 碰撞场景边界 | 10.65 s | 213 | 82 | 0 |

本表覆盖一个 Episode。完整记录与视频索引位于 [本机部署验收结果](../.eden/baselines/deploy-20261202/results.json)。

## 2026 年推荐的七种方法

此前的点目标批测包含 FlowPilot 和 X-NavDP，以及补充对照组 S2E-BC、CityWalker、MBRA。以下按原推荐名单记录接入范围。

| 方法 | CityNav 部署状态 |
| --- | --- |
| FlowPilot（CoRL） | 公开权重完成原生渲染整集验收。CLI `--policy flowpilot`。 [项目](https://vail.cs.ucla.edu/FlowPilot/) |
| SocialNav（CVPR） | 官方 SAFE-GRPO 权重和 flow expert 完成同场景整集闭环。13.75 仿真秒发生场景边界碰撞。CLI `--policy socialnav`。 [源码](https://github.com/AMAP-EAI/SocialNav) · [模型](https://www.modelscope.cn/models/zjugyn/SocialNav-Qwen2.5-VL-SAFE-GRPO) |
| X-NavDP（CoRL） | 公开后训练权重完成原生渲染整集验收。CLI `--policy x-navdp`。 [源码](https://github.com/InternRobotics/NavDP/tree/master/baselines/x-navdp) |
| NavHarness（9 月） | 上游工具桥和文件记忆接到 CityNav 及共享盘 Qwen。本地工具循环通过短程闭环，验证了画面、局部 LiDAR 地图和离散运动。论文的跨任务编排、恢复阶梯和结束评审需要另行接入。 [源码](https://github.com/billzhao1030/NavHarness) |
| NavGPT-3（10 月） | 官方 4B VLA 已通过 100 tick 前视闭环验收。部署范围是语言指令到航点的 VLA，论文的三线程 Planner 尚待接入。 [源码](https://github.com/metacognitionai/NavGPT-3) · [4B 权重](https://huggingface.co/Metacognition-AI/NavGPT3-4B) |
| WayTrace（11 月） | 上游项目页仍标记轨迹预测器待发布。整套方法需要其训练权重和控制策略。 [项目](https://way-trace.github.io/) |
| ROAM（11 月，Science Robotics） | 共享盘 Qwen2.5-VL-7B 与官方 SAN ViT-B/16 已在 CityNav 画面上生成三层稠密语义地图。论文的低层 RL 导航控制仍缺对应该系统的可核验权重。 [源码](https://github.com/leggedrobotics/roam) |

七项方法的部署范围、结果、轨迹和视频路径见 [验收索引](../.eden/baselines/rollout-20261202/results.json)。

## CoaP Studio 交互测试

在 [CoaP Studio](http://127.0.0.1:8790/) 选择 Episode、机型和「导航方法」。菜单共 20 项，包括 18 个闭环入口、ROAM 语义检查和 WayTrace 发布状态。下表按输入及控制方式分组。

| 分组 | 方法 | 画面与决策面板 |
| --- | --- | --- |
| CoaP | CoaP、CoaP + Rare-VLM | 安全护盾、轨迹簇、当前技能代码与控制参数。Rare-VLM 返回语义事实时显示其依据。 |
| 经典控制 | Pure Pursuit、DWA、ORCA、MPPI | 局部目标与控制输出，显示 DWA 的采样选中轨迹及 ORCA、MPPI 的速度决策。 |
| 点目标 | FlowPilot、SocialNav、X-NavDP、CityWalker、MBRA、S2E-BC | 橙色表示路线目标，青色表示模型路径，绿色表示执行航点，紫色表示模型提供的其他候选。原始输出显示可用的轨迹分数。 |
| 图像目标 | GNM、ViNT、NoMaD | 按路线顺序上传最多 8 张目标图。面板显示观测历史就绪进度、当前选中参考图及其分数。 |
| 语言与工具 | NavGPT-3 VLA、NavHarness、VLM 航点 | NavGPT-3 将路线指令转为航点。NavHarness 显示工具请求、回复、局部 LiDAR 地图和模型返回的摘要。VLM 航点显示候选编号、选中的编号和模型返回的依据。 |
| 语义检查与研究 | ROAM、WayTrace | ROAM 在当前帧显示风险、可踩踏、优先通行热图及模型标签。WayTrace 提供项目入口和发布状态。 |

X-NavDP 使用原生 RGB-D 场景，机型选 Go2 或 G1。NavGPT-3 VLA、NavHarness 会从路线生成默认指令，或接受页面输入的英文指令。NavHarness 的观察与地图工具只更新决策面板，运动工具按 10 Hz 推进仿真。NavGPT-3 的接入范围为官方 VLA，NavHarness 的接入范围为上游工具桥与本地 Qwen 循环，ROAM 的接入范围为 Qwen 与 SAN 语义组件。

启动 UE5 后可直接运行 `bash scripts/run_web_studio.sh --port 8790`。外部权重、工具桥及 SAN 沿用本页安装命令。为 NavHarness、VLM 航点和 ROAM 启动下文的共享盘 Qwen 服务。Studio 默认在 GPU 2 加载外部策略，使用 `http://127.0.0.1:8878/v1` 和 `gpt-roam-qwen` 作为基线 VLM 接口。可用 `COAP_BASELINE_DEVICE`、`COAP_AUX_VLM_URL`、`COAP_AUX_VLM_MODEL` 调整。CoaP Rare-VLM 的模型配置沿用 `COAP_VLM_URL` 和 `COAP_VLM_MODEL`。

连续运行时勾选「快速评测」，页面约每 0.4 秒更新指标与决策，跳过逐步预览的编码与传输。暂停、单步或到达终点时刷新预览。策略采样率、仿真步长和录制帧率按方法预设。连续在同一个会话用 FlowPilot、SocialNav、X-NavDP、CityWalker、MBRA、S2E-BC 或 NavGPT-3 运行相同机型时，会重置 Episode 状态并复用模型。一次 FlowPilot 验收中，单条 WebSocket 更新从约 61 KB 降至 4 KB，同会话重载从约 13.1 秒降至 3.6 秒。

外部方法按步写入 `.eden/baselines/studio-runs/<run-id>/trace.jsonl`。可选「录制 MP4」及外部策略护盾。运行终止、重新加载或断开会话时写入 `result.json` 并封装视频，可在文件目录或面板的下载入口查看。先前七项方法的验收记录也可从对应方法的面板打开。做正式对照时，记录 Episode、机型、护盾与输入设置，并使用同一协议。整集批测继续使用本页列出的 CLI 入口。

### SocialNav、NavHarness 与 NavGPT VLA

SocialNav 使用普通定位和 1 Hz 五帧历史，按 CityWalker 评估的坐标约定输入 3 m 局部点目标。使用 0.8 m nominal step scale 和共享航点跟踪器。闭环结果与视频位于 [SocialNav 验收目录](../.eden/baselines/rollout-20261202/socialnav-closed-loop/native-02-e02/)。

```bash
bash scripts/install_recommended_nav_baselines.sh socialnav navharness
bash scripts/run_nav_baselines.sh --policy socialnav --episodes native-02-e02 \
  --endpoint http://127.0.0.1:8771 --device cuda:0 --ticks 1 --record-video \
  --output .eden/baselines/runs/socialnav

# 在另一个终端按下文 ROAM 的命令启动共享盘 Qwen 后运行
bash scripts/run_navharness.sh --episode native-02-e02 \
  --endpoint http://127.0.0.1:8771 --max-turns 20 \
  --output .eden/baselines/runs/navharness
```

NavHarness 的本地 Qwen 循环复用上游工具实现，地图由当前 LiDAR 和局部路线目标生成。CityNav 以 10 Hz 推进与录制，使用 0.5 秒离散动作。指定 `--memory-dir` 可让不同运行读取同一目录的地标照片。短程测试执行了 120 个仿真 tick，另一次验收了带文件工作区的启动入口。 [120 tick 记录](../.eden/baselines/rollout-20261202/navharness/result.json) · [工作区验收](../.eden/baselines/rollout-20261202/navharness-release/result.json)

NavGPT 的入口 `--policy navgpt3-vla` 使用上游 4B VLA、前视 RGB 和 Habitat 航点尺度。可用 `--instruction` 指定英文指令，省略时按任务路线生成距离和转向说明。 [100 tick 记录](../.eden/baselines/rollout-20261202/navgpt3-vla-verified/native-02-e02/result.json)

```bash
bash scripts/install_recommended_nav_baselines.sh navgpt3
bash scripts/run_nav_baselines.sh --policy navgpt3-vla --episodes native-02-e02 \
  --endpoint http://127.0.0.1:8771 --device cuda:0 --ticks 1 --max-steps 100 --record-video \
  --output .eden/baselines/runs/navgpt3-vla
```

### ROAM 语义组件

安装时加 `--roam`，并在单独的终端从共享盘启动 Qwen。模型服务名使用 `gpt-` 前缀以选择 ROAM 的 Responses API 客户端。

```bash
bash scripts/install_recent_nav_baselines.sh --roam
bash scripts/install_recommended_nav_baselines.sh roam-san
bash scripts/serve_vllm.sh --gpu 1 --port 8878 --name gpt-roam-qwen \
  --model /inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-7B-Instruct \
  --max-len 4096 --gpu-util 0.40
```

```bash
bash scripts/run_roam_semantics.sh \
  --image .eden/baselines/deploy-20261202/native-02-e02/mbra/native-02-e02/start.jpg \
  --output .eden/baselines/runs/roam-risk.json \
  --dense-map .eden/baselines/runs/roam-risk.npz
```

JSON 保存风险、可踩踏和优先通行标签及模型原始回答。选择 `--dense-map` 时，SAN 和 ROAM 将这些标签映射为逐像素数组。安装 SAN 时需要 CUDA 编译环境，省略 `--dense-map` 可单独运行 VLM 标签阶段。 [本机标签及地图尺寸](../.eden/baselines/rollout-20261202/roam-dense.json) · [三层地图](../.eden/baselines/rollout-20261202/roam-dense.npz)

## 其他基线

| CLI 名称 | 方法与主要输入 | 在 CityNav 上可检验的问题 |
| --- | --- | --- |
| `pure-pursuit` | 几何 Pure Pursuit，使用估计位姿与导航折线。 | 路线跟踪、转弯切角、终点收敛。可作为几何跟踪下限。 |
| `dwa` | PythonRobotics 的 DWA，使用导航折线、估计速度和 LiDAR／可用的 Depth。 | 短时窗速度搜索能否避免障碍，并沿路线持续推进。[上游源码](https://github.com/AtsushiSakai/PythonRobotics/tree/ef64608ceb0012f2a0b3d532fddc80243e807cfa/PathPlanning/DynamicWindowApproach) |
| `orca` | Python-RVO2 的 ORCA，使用 LiDAR 跟踪的参与者速度、静态测距点和路线。 | 对方动作不受本策略控制时，互惠避碰在对向会车、交叉人流和并行绕行中的表现。[上游源码](https://github.com/mit-acl/Python-RVO2) |
| `mppi` | `pytorch_mppi`，用独轮车运动学、路线目标和测距代价做采样式 MPC。 | 滚动优化与 CoaP 轨迹簇在窄道绕行、转弯和行驶平滑度上的差异。[上游源码](https://github.com/UM-ARM-Lab/pytorch_mppi) |
| `vlm-waypoints` | CityNav 的 VLMnav 式 harness，用测距筛选候选并投影编号到第一视角，Qwen-VL 根据图像和路线方向选择动作。 | 零样本交通语义、让行与动作选择。上游 Habitat 源码备查，当前运行接入为本仓库适配。[论文](https://proceedings.mlr.press/v288/goetting25a.html) · [上游源码](https://github.com/Jirl-upenn/VLMnav) |
| `gnm` | 官方 GNM 权重，输入连续 RGB 和图像目标。 | 纯视觉局部导航在 CityNav 街景与机器人上的零样本迁移。[上游源码与模型](https://github.com/robodhruv/visualnav-transformer) |
| `vint` | 官方 ViNT 权重，输入连续 RGB 和图像目标。 | 前视图参考匹配、遮挡以及多转弯路线的图像导航。[论文](https://proceedings.mlr.press/v229/shah23a.html) |
| `nomad` | 官方 NoMaD 权重，输入连续 RGB 和图像目标，扩散模型生成航点。 | 扩散航点在视觉退化与有动态障碍的街区中的闭环表现。[论文与模型](https://general-navigation-models.github.io/nomad/) |

经典方法无需训练。学习方法按各自的公开检查点推理，CityNav 上无需训练或微调。标准路线组可对比 DWA、ORCA、MPPI、VLM 航点和 CoaP。ImageGoal 测试要提供按路线排序的参考图，使用明确的参照图协议。是否给所有方法加同一安全护盾通过 `--shield` 指定，默认评估各方法自身的动作。当前工作区的 CoaP 默认使用精确 GPS/IMU。横向比较时需要让 CoaP 使用相同的普通传感器配置，并对齐后端、种子和护盾设置。

## 安装

源码与额外 Python 依赖放在 `.eden/baselines/`，运行复用 `tools/eden/env.sh` 对应的 CityNav Python、Torch、OpenCV 与 SciPy。安装脚本固定源码提交并编译 RVO2 扩展。加 `--weights` 可获取三个 ImageGoal 检查点。共享盘的 Qwen2.5-VL 权重直接由 vLLM 读取。

```bash
bash scripts/install_nav_baselines.sh
bash scripts/install_nav_baselines.sh --weights
```

## 运行

经典基线可无渲染运行。四个经典方法都支持添加相同的 `--endpoint` 以使用写实后端的测距数据。输出应为新的目录，内含逐 Episode 指标、事件、逐步轨迹，渲染模式下还保存首末帧。

```bash
bash scripts/run_nav_baselines.sh --policy dwa \
  --episodes native-02-e02,native-01-s10 \
  --output .eden/baselines/runs/dwa
```

在两个终端分别启动渲染服务和 vLLM，然后运行 VLM 航点基线。默认启用同步决策，每约 0.8 仿真秒调用一次模型。结果目录还包含每次模型回答与动作选择。

```bash
bash tools/visual/run.sh --native --photo-gpu 0 --port 8771

bash scripts/serve_vllm.sh --gpu 1 --port 8000 --name citynav-qwen-vl \
  --model /inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-3B-Instruct \
  --max-len 4096 --gpu-util 0.30

bash scripts/run_nav_baselines.sh --policy vlm-waypoints \
  --episodes native-02-e02 --endpoint http://127.0.0.1:8771 \
  --output .eden/baselines/runs/vlm
```

ImageGoal 可用人工采集的沿路参考图，也可以在评测前由渲染服务生成固定间隔的路线图。导出会移除动态参与者，只向策略提供 RGB 参考图。运行时模型根据观测历史与候选参考图预测航点，通用差速控制器把航点转成动作。

```bash
goal_dir=.eden/baselines/references/native-02-e02
node nav_baselines/capture_goal_images.mjs native-02-e02 http://127.0.0.1:8771 "$goal_dir" 5
goal_args=()
for image in "$goal_dir"/*.jpg; do goal_args+=(--goal-image "$image"); done
bash scripts/run_nav_baselines.sh --policy nomad \
  --episodes native-02-e02 --endpoint http://127.0.0.1:8771 \
  "${goal_args[@]}" --output .eden/baselines/runs/nomad
```

## 本机验收

经典方法各完成 `native-02-e02` 的整条无渲染闭环。DWA、ORCA 和 MPPI 到达终点，Pure Pursuit 触发行人碰撞。VLM 航点用本地 Qwen2.5-VL-3B 完成实景图像调用，模型返回可执行编号并推进仿真。GNM、ViNT 和 NoMaD 用官方检查点在原生渲染中各执行 20 个控制步，均在观测历史填满后生成非零推进指令。这些结果用于验收接入。汇总在 `.eden/baselines/verification.json`，原始输出在 `.eden/baselines/demo/` 与 `.eden/baselines/smoke/`。
