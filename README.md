# CityNav 城市机器人导航仿真

CityNav 用于开发和验证室外机器人的导航策略。机器人需要沿路线到达终点，在人车混行环境中避障、礼让行人、遵守信号和通行规则。任务覆盖人流交会、跟随与超越、排队、群体绕行、遮挡后行人出现，以及雨夜、浓雾和高峰拥堵。

可以用浏览器手动驾驶，也可以用模型发出前进、转向和制动指令。每次运行可记录轨迹、用时、碰撞、交通违规、个人空间侵入和近失碰。

## 启动

### UE5 写实街景

已准备好运行环境时，在项目根目录执行，然后打开 [本机界面](http://127.0.0.1:8771/)。

```bash
bash tools/visual/run.sh
```

新机器使用 Linux、支持 Vulkan 的 NVIDIA 驱动，以及 Node.js、Python、`uv` 和 `pigz`。执行以下命令准备运行环境和三张原生地图。嘉定使用官方 AdditionalMaps，基础包和附加包下载共约 21 GB。

```bash
bash tools/eden/prepare.sh env
bash tools/visual/prepare-native-city.sh --additional-maps
bash tools/visual/run.sh --native
```

单卡机器可用 `bash tools/visual/run.sh --native --photo-gpu 0` 指定 GPU。切换地图时会加载关卡。浏览器可用 `?episode=native-06-e02` 直接打开指定任务。

要用 UE5 渲染原有合成布局，先设置本机 Unreal Engine 5.9 安装路径，再构建渲染桥。服务准备了两个后端时，浏览器按当前任务自动选用兼容的后端。[原布局与原生场景覆盖](task/06-scene-and-episode-coverage.md)

```bash
export CITYNAV_UE_ROOT=/path/to/UE5.9
bash tools/visual/prepare-ue.sh
bash tools/visual/run.sh --unreal-legacy
```

### 离线 WebGL

在浏览器打开项目根目录的 [index.html](index.html)，可离线选任务、驾驶和检查路线规则。修改界面源码后，运行 `python3 build.py` 重新生成根目录和 `dist/` 中的单文件入口。

## 使用界面

1. 点「选任务」，依次选场景、路线和仿真环境。需要修改机型、种子或传感器时，展开「机器人与传感器」。
2. 点「加载任务」查看起点和路线，或直接点「加载并开始」。画面工具栏可切换原画与写实，底部选择机器人、追踪或俯视视角。
3. 用 `W/A/S/D` 或方向键驾驶，空格制动，`Esc` 暂停。全部快捷键在「操作帮助」中。

UE5「写实」显示街景、实际帧率和画面延迟。默认使用任务的环境和画面风格。更换仿真环境后，默认画面会随新环境调整。也可在「画面风格」手动指定外观，操控和传感器参数仍由所选环境决定。点「开始任务」后，仿真按 20 Hz 推进，首帧还在加载时也可以驾驶。地图显示剩余转弯和过街次数，过街距离量到横道入口。「事件与社会指标」可展开查看详细记录。

## Episode 统计

任务选择器提供 **116 个场景、2,753 个基准 Episode**，任务库覆盖 8 种仿真环境和 10 种画面风格。每个场景支持的环境以界面选项为准，雪天任务使用合成 UE 布局。

| 划分 | 场景 | 标准路线 | 长距离路线 | 极限挑战 | 社会导航 | Episode 合计 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 训练 | 72 | 1,440 | 0 | 22 | 83 | 1,545 |
| 验证 | 12 | 240 | 0 | 9 | 51 | 300 |
| 测试 | 32 | 640 | 56 | 38 | 174 | 908 |
| **合计** | **116** | **2,320** | **56** | **69** | **308** | **2,753** |

同一场景的全部任务属于同一划分。基准场景包含 108 个合成城市布局、1 个餐馆街区、7 个 CARLA 原生街区。原生街区来自 Town10HD_Opt、嘉定 Town_C 和巴塞罗那大学校园 Town15，提供 **325 个测试 Episode**。各街区的 `e21`–`e28` 归入「长距离路线」，路线长约 81–280 米，导航时需按顺序通过 2–4 个必经点。可直接打开 [中心街坊长路线](http://127.0.0.1:8771/?episode=native-01-e21)。

任务清单记录 ID、划分、随机种子、路线点、时限、横道类型、环境和画面风格。长距离任务还记录 `routeTier`、转弯数和必经点。可用 `node tools/benchmark-manifest.mjs benchmark/episodes.json` 重新导出。[Episode 清单](benchmark/episodes.json) · [场景覆盖与验收](task/06-scene-and-episode-coverage.md)

## UnrealZoo 素材预览

共享 UnrealZoo 3.1.1 的运行包可通过项目里的 UnrealCV 工具直接渲染。已有 DowntownWest、JapanTrainStation_Optimised 和 SuburbNeighborhood_Day 三张地图的可达点与 36 条相机候选路线。可单独回放路线并导出样帧，也可省略 `--route` 检查三张地图、行人、车辆和十种画面风格。

```bash
source tools/eden/env.sh
"$EDEN_PY" tools/visual/check-unrealzoo.py --gpu 1 --port 19012 \
  --route uzoo-downtownwest-r01 --seconds 30 --out-dir .eden/results/unrealzoo-preview
```

默认读取共享运行包，也可通过 `--root /path/to/UnrealZoo_standalone_3.1.1` 指定本机安装。回放会输出 JPEG 样帧和 `route-replay.json`。候选路线从可达点生成，属于独立的选景与画面测试流程。纳入正式导航评测前，仍需逐段检查碰撞，并标注实际车道、斑马线和信号灯。[UnrealZoo 素材清单](assets/visual/unrealzoo/manifest.json) · [素材来源及许可](assets/visual/NOTICE.md)

## 接入模型

- **确定性步进**通过 `CityNav.policy.reset()` 和 `CityNav.policy.step()` 推进，仿真步长为 0.05 秒。策略观测包含任务路线和配置的机载传感器。
- **用画面让模型实时驾驶**，通过 `CityNav.rendered.openLive()` 接收 UE5 彩色图像。模型看图决定前进、转向或制动，再用 `live.act()` 发送动作。
- **原生同帧传感器**通过 `CityNav.rendered.observe()` 和 `CityNav.rendered.step()` 获取。CARLA 后端可同步获取 RGB、深度和 LiDAR。
- **Python** 可用 [Gymnasium 适配器](services/social/env.py) 运行策略。用法和依赖准备见 [社会导航与 Python 接入](task/05-social-navigation.md)。

实时会话开启后，世界以 20 Hz 更新。模型可以随时调用 `live.act(action)`，机器人会沿用最近发出的动作，直到收到新动作。

等待 `live.next()` 期间，世界照常更新。返回的 `simTick` 和 `ageMs` 标明画面拍摄时的仿真步以及距拍摄经过的时间，供策略判断如何处理延迟。

下面的浏览器示例调用使用者提供的 `policy` 函数。原生街区用 `city-native`，原布局用 `city-ue`。

```js
CityNav.policy.reset({episodeId: 'native-01-e02', robotId: 'go2'});
const live = await CityNav.rendered.openLive({method: 'city-native'});

try {
  for (;;) {
    const frame = await live.next();
    if (frame.done) break;
    const action = await policy(frame.image, frame.observation);
    live.act(action);
  }
} finally {
  live.close();
}
```

## CoaP 城市社交导航框架与交互式网页测试台

`nav_cap/` 实现了基于 **Code-Only-as-Policy（纯传感器 + Grounding-DINO 开放词汇视觉与 3D 深度反投影 + 240° 抗闪烁多模态跟踪 + 导航骨干光滑轨迹簇 Smooth Trajectory Lattice + 离线进化纯代码技能库）** 的城市社交导航框架，并提供实时交互式网页测试台 [CoaP Studio](http://127.0.0.1:8790/)。策略严格遵循真实物理世界约束，仅读取原始 `RGB`、`Depth`、`2D LiDAR`、`IMU`、`GPS` 与全局导航折线，零真值泄漏。

详细架构与实景渲染评测报告均保存在项目工作空间 [`docs/`](docs/) 目录：
- [CoaP 架构与光滑轨迹簇技术方案](docs/coap_architecture.md)
- [UE5 实景渲染闭环评测报告](docs/coap_benchmark_report.md)

### 1. 启动服务

在项目根目录启动 UE5 渲染和网页测试台。CoaP 的 `CODE + RARE-VLM` 和离线技能进化使用 CoaP 的 vLLM 服务。NavHarness、VLM 航点和 ROAM 使用共享权重启动的 [基线 VLM 服务](docs/citynav_navigation_baselines.md#coap-studio-交互测试)。

```bash
# 终端 1：启动 UE5 写实街景渲染服务（默认端口 8771，指定 GPU 0）
bash tools/visual/run.sh --native --photo-gpu 0 --port 8771

# 终端 2（可选）：启动本地开源 vLLM（默认 GPU 3、端口 8000，加载 Qwen-3.6-35B-A3B-FP8）
# 也可用 --fast-7b 切换至 Qwen2.5-VL-7B-Instruct，或 --fast-9b 切换至 Qwen3.5-9B
bash scripts/serve_vllm.sh --gpu 3 --port 8000

# 终端 3：启动 CoaP 交互式网页测试台（默认监听 0.0.0.0:8790）
bash scripts/run_web_studio.sh --port 8790
```

### 2. 打开网页测试台

- **本机浏览器**：直接访问 [http://127.0.0.1:8790/](http://127.0.0.1:8790/)。
- **远程 GPU 服务器 / 容器访问**：
  - 若通过 VS Code / Cursor / Jupyter 等远程连接，在「端口（Ports）」面板转发 `8790` 端口后访问 `http://127.0.0.1:8790/`；
  - 若通过 SSH 连接，在本地电脑执行端口转发后打开 `http://127.0.0.1:8790/`：
    ```bash
    ssh -N -L 8790:127.0.0.1:8790 <user>@<server-ip>
    ```

### 3. 测试台操作说明

1. 确认页面右上角状态灯：`UE5 在线`（端口 `8771`）、`WS 在线`，启用 `Rare-VLM` 时需同时看到 `vLLM 在线`（端口 `8000`）。
2. 在右侧控制栏选择场景分组（推荐「UE5 原生写实 · 社交导航」，如 `native-01-s01` / `native-01-s07`）、机型（`go2` / `b2` / `g1`），保持渲染模式为「UE5 实时渲染」。
3. 在「导航方法」按输入和控制方式选择策略。CoaP 提供两种模式：
   - **`100% CODE-ONLY`**：纯 Python 高频闭环（0 VLM 介入、单步约 8–10 ms）。
   - **`CODE + RARE-VLM`**：快回路保持纯代码，仅在路口歧义/未知围挡/长时间卡滞时低频异步调用本地 vLLM（< 2% 帧）。
4. 点击 **「▶ 加载并运行」**（也可用「⏭ 单步推进」逐帧观察）：
   - **左上视口**：实时查看 UE5 第一视角街景、**Grounding-DINO 开放词汇 2D+3D 检测框叠加（行人/车辆/红绿灯判色/锥桶围挡及米制测距）**、`Depth 画中画`、逐向导航转向提示与安全护盾 HUD。
   - **右上视口**：实时查看 2D LiDAR 点云、导航骨干流形、**光滑候选轨迹簇（Smooth Trajectory Lattice）与最优高亮弧线**、240° 抗闪烁多模态动态跟踪（白圈标识视觉确认目标）与涌现社交群组凸包。
   - **底部工作台**：可实时查看当前激活的纯代码技能源码与下发参数；切到 **「技能库浏览与 AST 热编辑」** 可直接修改技能代码并经 AST 安全白名单校验后热加载生效。
   - **右侧滑块与看板**：可在线微调 `v_max_scale`、`k_tangent`、`k_boundary`、`w_vortex`、`social_radius`，实时观察安全得分、个人空间侵入、群组穿插与违规事件流。

外部方法共用 RGB 与 LiDAR/BEV 视口。画面叠加局部点目标、候选轨迹、模型输出和执行航点，底部面板显示语言指令、模型返回的决策摘要、工具调用和各方法的原始输出。图像目标方法支持上传有序参考图。ROAM 可在当前画面生成三层语义热图。方法范围、快速评测与记录下载见 [CoaP Studio 交互测试](docs/citynav_navigation_baselines.md#coap-studio-交互测试)。

### 4. 命令行批量评测与离线技能库进化

```bash
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH:."

# 原生 UE5 街区批量评测（可选 --mode code-only 或 --mode code+rare-vlm）
"$EDEN_PY" scripts/run_benchmark.py \
  --episodes native-01-s01,native-01-s04,native-01-s07,native-01-s08,native-01-s10 \
  --endpoint http://127.0.0.1:8771 --mode code-only --ticks 2

# 基于本地 vLLM 与渲染训练集离线进化纯代码技能库（结果自动晋升至 nav_cap/skills/evolved/skill_registry.json）
"$EDEN_PY" scripts/evolve_skills.py \
  --iterations 5 --endpoint http://127.0.0.1:8771 \
  --vlm-url http://127.0.0.1:8000/v1 --vlm-model coap-architect

# 运行框架核心与网页端自动化测试
"$EDEN_PY" -m unittest tests/test_nav_cap_core.py tests/test_web_studio.py -v
```

### 5. 运行外部导航基线

使用上面的原生渲染服务批量运行点目标模型，每个 Episode 保存结果、轨迹和第一视角 MP4。完整推荐清单及各方法的实际部署状态见 [2026 年推荐方法](docs/citynav_navigation_baselines.md#2026-年推荐的七种方法)。

```bash
bash scripts/install_recent_nav_baselines.sh --cuda --x-navdp
bash scripts/run_recent_nav_baselines.sh --x-navdp --episodes native-02-e02 \
  --worker http://127.0.0.1:8771,cuda:0 --output .eden/baselines/runs/commute

bash scripts/install_recommended_nav_baselines.sh socialnav
bash scripts/run_nav_baselines.sh --policy socialnav --episodes native-02-e02 \
  --endpoint http://127.0.0.1:8771 --device cuda:0 --ticks 1 --record-video \
  --output .eden/baselines/runs/socialnav
```

部署参数、多 GPU 并行方式、ROAM 语义组件和完整 Episode 验收见 [CityNav 导航基线](docs/citynav_navigation_baselines.md)。

更多技术资料见 [历史渲染与闭环测试](task/02-rendered-loop.md)、[合成布局 UE5 实现](task/03-urban-rebuild.md)、[框架设计思想](task/07-coap.md) 和 [素材来源及许可](assets/visual/NOTICE.md)。
