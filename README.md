# CityNav 城市机器人导航仿真

CityNav 用于开发和验证室外机器人的导航策略。机器人需要沿路线到达终点，在人车混行环境中避障、礼让行人、遵守信号和通行规则。任务覆盖人流交会、跟随与超越、排队、群体绕行、遮挡后行人出现，以及雨夜、浓雾和高峰拥堵。

可以用浏览器手动驾驶，也可以用模型发出前进、转向和制动指令。每次运行可记录轨迹、用时、碰撞、交通违规、个人空间侵入和近失碰。

## CoaP v37 全量成绩

CityNav 和 ABotN-Bench 共用 **CoaP v37**。同一架构和默认配置处理 CityNav 的三种引导输入，ABotN 通过 3DGS RGB-D 适配器接入。在线控制使用 32 项 AST 沙箱技能，VLM 调用为 0。

| 基准 | 任务数 | SR / SPL |
| --- | ---: | ---: |
| CityNav v5 Test | 500 | **29.40% / 29.29%** |
| ABotN PointBench Outdoor | 225 | **89.33% / 85.57%** |
| ABotN PointBench Indoor | 240 | **88.75% / 74.57%** |
| ABotN POIBench | 163 | **96.32% / 93.76%** |

[全量报告与复现命令](docs/coap_benchmark_report.md) · [历史消融与归档](docs/coap_ablations.md)

## 文档导航

| 文档 | 内容定位 |
| :--- | :--- |
| [CityNav v5 仿真器与基准设计](docs/citynav_benchmark_v5.md) | `2,800` 集零泄漏基准分布、Track A/B/C 公平评测协议、16 类街区/占道/动态场景与 Web Studio 筛选规范 |
| [CityNav 23 项导航方法与评测参考](docs/citynav_navigation_baselines.md) | 全量 23 项导航方法（Web Studio 20 项 + CLI Agent-as-Policy 3 项）输入输出、双时钟协议、6 维度指标/`CNI` 公式与多卡全量评测命令 |
| [CoaP v37 架构与光滑轨迹簇技术方案](docs/coap_architecture.md) | 纯物理传感器契约、四层决策闭环、32 项 AST 沙箱技能、合法轨迹簇与安全护盾，以及 ABotN 的在线语义建图与 A\* |
| [CoaP v37 全量评测报告](docs/coap_benchmark_report.md) | CityNav 500 条和 ABotN 628 条正式成绩、分层对照、验证集和续跑命令 |
| [ABotN-Bench 3DGS 基准与在线网页测评台](docs/abotn_bench.md) | PointBench（Outdoor 225 / Indoor 240）与 POIBench（163 POI）的安装、测评台（`:8792`）、CoaP v37 架构及论文表 3/4/5 的闭环评测记录（含 [Outdoor 失败分析](docs/abotn_outdoor_failure_analysis.md)） |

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

### 合成街区实景与传感器

已部署 UE5 合成后端时，可以直接查看[滨水区雨后](http://127.0.0.1:8771/?episode=waterfront-01-s14&renderer=city-ue&look=after-rain)、[夜市雨夜](http://127.0.0.1:8771/?episode=nightmarket-01-s14&renderer=city-ue&look=rainy-night)、[林荫大道日光](http://127.0.0.1:8771/?episode=boulevard-01-s14&renderer=city-ue&look=daylight&presentation=standard)。点击「开始任务」可观察交谈手势、骑行蹬踏和车流。

`urban-district-v5` 把店铺陈列、绿化、街灯装饰和码头直接建在 UE5 使用的三维场景中。标准相机与米制深度也会看到这些几何变化。原有碰撞代理、交通规则和任务划分沿用原设置，装饰物没有逐件增加碰撞体。离线 WebGL 仍显示简化几何。CARLA 原生地图沿用原有资产。用新版本重测时，请同时记录场景版本、任务、种子、机器人、天气和光照。

在独立的渲染服务上执行以下检查会依次切换 14 类合成街区，保存原始 JPEG、起始帧深度、逐帧毫秒数和 `timing.csv`。每个街区先记录一次载入，再分别统计 45 帧连续行驶。计时采用渲染工作进程返回的 `X-CityNav-Render-Ms`，包含读回和编码，未计入服务启动、排队、网络和浏览器显示。首次载入还受磁盘缓存和着色器影响。[技术细节与重建步骤](task/03-urban-rebuild.md) · [素材来源](assets/visual/NOTICE.md)

```bash
source tools/eden/env.sh
"$EDEN_PY" -B tools/visual/check-streets.py --output .eden/results/streets-v5
```

### 离线 WebGL

在浏览器打开项目根目录的 [index.html](index.html)，可离线选任务、驾驶和检查路线规则。修改界面源码后，运行 `python3 build.py` 重新生成根目录和 `dist/` 中的单文件入口。

## 使用界面

1. 点「选任务」，依次选场景、路线和仿真环境。需要修改机型、种子或传感器时，展开「机器人与传感器」。
2. 点「加载任务」查看起点和路线，或直接点「加载并开始」。画面工具栏可切换原画与写实，底部选择机器人、追踪或俯视视角。
3. 用 `W/A/S/D` 或方向键驾驶，空格制动，`Esc` 暂停。全部快捷键在「操作帮助」中。

UE5「写实」显示街景、实际帧率和画面延迟。默认使用任务的环境和画面风格。更换仿真环境后，默认画面会随新环境调整。也可在「画面风格」手动指定外观，操控和传感器参数仍由所选环境决定。点「开始任务」后，仿真按 20 Hz 推进，首帧还在加载时也可以驾驶。地图显示剩余转弯和过街次数，过街距离量到横道入口。「事件与社会指标」可展开查看详细记录。

### 电影光照预览

启动 `bash tools/visual/run.sh --native` 后，打开同一组街角行人的[金色夕照](http://127.0.0.1:8771/?episode=native-01-s14&look=golden-hour)、[清晨薄雾](http://127.0.0.1:8771/?episode=native-01-s14&look=morning-mist)、[街灯雨夜](http://127.0.0.1:8771/?episode=native-01-s14&look=rainy-night)或[冬日薄雪](http://127.0.0.1:8771/?episode=native-01-s14&look=light-snow)。在「写实 → 画面风格」选择街景渲染模式和风格预设，点「应用场景风格」。选「跟随任务与仿真环境」可清除手动指定的风格。用 [标准光照](http://127.0.0.1:8771/?episode=native-01-s14&look=golden-hour&presentation=standard) 对照同一场景。

普通浏览器预览在支持的 `city-native` 和 `city-ue` 后端默认启用电影光照。十种风格沿用项目中的 HDR 天空。显示相机使用同一帧的深度处理雾、天空遮挡和地面效果。雨雪由仿真时间和种子驱动。原生街区使用 CARLA 路灯和湿路材质，合成街区使用 UE 灯光、路面材质和屏幕空间反射。屏幕外物体无法参与这层反射。场景内容随任务变化，论文图 3 外圈的 Blender 镜头独立布景。

预览需要项目的天空贴图、Eden 环境中的 OpenCV 及支持 C++17 的 `c++` 编译器。首次启用会编译显示处理模块，切换合成街区的风格会重新加载 UE 场景。电影光照仅用于预览。策略采集、诊断和基准沿用标准相机，UE5 合成街区会加载新版三维资产。直接请求 `/eden/photo/frame` 时，仅预览请求使用 `"presentation": "cinematic"`，不得与 `"nativeSensors": true` 同用。可用风格由 `/eden/photo/config` 中的 `presentationLooks` 列出。原生薄雪仅在电影光照下提供。

在服务运行时，以下命令导出同机位对照帧，检查传感器切换，并记录连续驾驶时的耗时。将任务改成 `waterfront-01-s14` 可测试已部署的合成街区后端。

```bash
source tools/eden/env.sh
"$EDEN_PY" -B tools/visual/check-cinematic.py --episode native-01-s14 --output .eden/results/lighting-native
```

## Episode 统计与 v5 场景理解基准（测试集 500 · 总计 2,800 Episode）

基准清单已升级至 **`citynav-urban-v5-understanding`**，面向真实城市导航算法训练与泛化评测，严格按物理街区划分 **2,800 个无地理场景泄漏的分层 Episode**（**训练集 `2,000` / 验证集 `300` / 测试集 `500`**），覆盖 **16 类城市街区布局**（14 类合成街区含新增「夜市与小吃街 `nightmarket`」「枢纽商业广场 `plaza`」+ `bistro` 手工街区 + `native` CARLA 原生城市街区）、**10 种写实画面风格**、**8 种物理天气域**、**4 档任务难度**、**3 档导航引导精度** 与 **22 种动态社交/理解场景**。原生街区与合成街区均已支持 **UE5 像素对齐米制 Depth（`144×256`）**。

| 划分 | 原生写实 (CARLA) | 合成街区 (UE5) | Track A (合法宏观航点) | Track B (BEV走廊+静态图) | Track C (精准社交控制) | 简单 / 中等 / 困难 / 极限 | Episode 合计 |
| --- | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| 训练集 (`train`) | 152 | 1,848 | 1,009 | 769 | 222 | 204 / 722 / 678 / 396 | **2,000** |
| 验证集 (`validation`) | 49 | 251 | 137 | 106 | 57 | 31 / 112 / 112 / 45 | **300** |
| 测试集 (`test`) | 131 | 369 | 235 | 179 | 86 | 51 / 187 / 181 / 81 | **500** |
| **合计** | **332** | **2,468** | **1,381** | **1,054** | **365** | **286 / 1,021 / 971 / 522** | **2,800** |

核心真实性与公平评测协议升级（详见 [CityNav v5 仿真器与 Track A/B/C 基准设计](docs/citynav_benchmark_v5.md)）：
- **Track A / B / C 统一公平评测协议（`evalTrack` + 运行时 `--track` 覆写）**：
  - **Track A（`track-a` · `waypoint-only` · 49.3% · 主评测与真机默认轨）**：由 `extractLegalMacroWaypoints()` 提取严格位于机动车道之外的**合法街角宏观航点**（22–45 m 间隔），让 `X-NavDP` / `FlowPilot` / `CityWalker` / `MBRA` / `S2E-BC` / `DWA` / `ORCA` / `CoaP` 全部在零车行道中轴陷阱下公平竞争；
  - **Track B（`track-b` · `coarse` · 37.6% · 地图条件走廊 + 指令轨）**：提供 `6.5 m` 宽幅 BEV 走廊、自然导航指令 `guidance_hint` 及适配器实时生成的 **零真值 `256×256` 静态公开 OSM 风格 BEV 图（`public_map_rgb`）**（仅含建筑/道路/人行道/水体/走廊/GPS，无动态体/红绿灯真值）；
  - **Track C（`track-c` · `precise` · 13.0% · 精准参考线社交控车轨）**：剥离宏观寻路误差，聚焦人群协商、交规合规与低 Jerk 平滑控制；
  - **任意任务运行时一键切换**：CLI（`--track auto|track-a|track-b|track-c`）与 Web Studio（`#sel-track` 下拉框）均支持同场景同种子 1:1 配对评测。
- **真实人行道局部占道 + 动态复合障碍**：在直道单侧合理侵入布置施工锥桶、外摆餐桌、摊位、花箱、共享单车架与配电箱（同时保证另一侧 `≥ 1.65 m` 合法绕行净宽，绝不封死通道），并在中/高/极限非社交任务中也自动注入沿路动态行人/群体/骑行者。
- **Web Studio 三分集 + 多维子筛选 + 街区 BEV 导航小地图**：场景分组仅保留 **训练集 / 验证集 / 测试集**，每个分集内置 **布局/后端、难度/引导、风格/天气、规则/任务** 四个实时细分子下拉框；实时俯视图右下角新增仿手机地图的 **街区 BEV 导航小地图**（实时显示街区建筑/道路/人行道/斑马线、宽幅导航走廊、终点与机器人位置/朝向视锥，支持全景/跟随与放大展开）。
- **CoaP v37** 集成 6–14 m LiDAR 缺口远视、滚动 SDF 前瞻、空间重访记忆、合法轨迹采样与安全护盾，支持 Track A/B/C。上述控制机制的验证集演进记录见 [CoaP 评测报告](docs/coap_benchmark_report.md)。

可用 `node tools/benchmark-manifest.mjs benchmark/episodes.json` 重新导出。[Episode 清单](benchmark/episodes.json) · [v5 基准设计文档](docs/citynav_benchmark_v5.md) · [23 项导航方法与评测参考](docs/citynav_navigation_baselines.md)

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

`nav_cap/` 实现了 CityNav 和 ABotN-Bench 共用的 **Code-Only-as-Policy（CoaP v37）** 决策核心。统一策略包含 32 项 AST 沙箱技能，配合光滑轨迹簇与独立安全护盾。CityNav 通过物理适配器提供 `RGB`、`Depth`、`2D LiDAR`、`IMU`、`GPS` 和 Track A/B/C 引导，可在 [CoaP Studio](http://127.0.0.1:8790/) 观察运行。

详细架构与评测报告见项目 [`docs/`](docs/) 目录：
- [CoaP v37 架构与光滑轨迹簇技术方案](docs/coap_architecture.md)
- [CoaP 验证集演进与实景闭环评测报告](docs/coap_benchmark_report.md)

### 1. 一键启停全部服务（推荐）

使用统一总控脚本 [scripts/studio_ctl.sh](scripts/studio_ctl.sh) 即可一条命令启停全部 3 项服务（UE5/CARLA 原生渲染 GPU 0 `8771` + 共享 Qwen2.5-VL-7B vLLM GPU 1 `8878` + CoaP Web Studio `8790` [外置基线 GPU 2 · Grounding-DINO GPU 3]），自动管理 PID、健康探针与 GPU 显存隔离，并彻底清理残留子进程：

```bash
# 一键启动全部服务（自动等待各端口健康就绪，支持追加 --no-vllm 跳过 vLLM）
bash scripts/studio_ctl.sh start

# 一键全部停止 / 强清残留进程（stop 与 kill 等效；也可单独指定 render / vllm / web）
bash scripts/studio_ctl.sh stop
bash scripts/studio_ctl.sh kill

# 一键重启（全部或单个服务，如仅重启 web）
bash scripts/studio_ctl.sh restart
bash scripts/studio_ctl.sh restart web

# 查看三项服务在线状态、PID、日志路径与 GPU 显存占用
bash scripts/studio_ctl.sh status

# 查看服务日志（render / vllm / web / all）
bash scripts/studio_ctl.sh logs web 50
```

如需分终端手动启动单个服务，仍可使用独立脚本：

```bash
bash tools/visual/run.sh --native --photo-gpu 0 --port 8771
bash scripts/serve_vllm.sh --gpu 1 --port 8878 --name gpt-roam-qwen \
  --model /inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-7B-Instruct --max-len 8192 --gpu-util 0.45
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

1. 确认页面右上角状态灯：`UE5 在线`（端口 `8771`）、`WS 在线`，使用 `Rare-VLM` / `NavHarness` / `VLM 航点` / `ROAM` 时需同时看到 `vLLM 在线`（共享端口 `8878`，悬停可查看各服务地址与基线设备）。
2. 在右侧控制栏选择场景分组（推荐「UE5 原生写实 · 社交导航」，如 `native-01-s01` / `native-01-s06`）、机型（`go2` / `b2` / `g1`），保持渲染模式为「UE5 实时渲染」。
3. 在「导航方法」按输入和控制方式选择策略（Web Studio 收录 **20 项**，涵盖 CoaP×2、经典控制×4、2025–2026 点目标×6 / 图像目标×3 / VLA 与工具代理×3、ROAM 语义检查与 WayTrace 跟踪；CLI 另含 **3 项**本地 vLLM Agent-as-Policy 共 **23 项**）。CoaP 提供两种模式：
   - **`100% CODE-ONLY`**：CoaP v37 默认模式，在线控制使用代码技能、轨迹簇与安全护盾，VLM 调用次数为 0。
   - **`CODE + RARE-VLM`**：快回路保持纯代码，仅在路口歧义/未知围挡/长时间卡滞时低频异步调用本地 vLLM（< 2% 帧）。
4. 点击 **「▶ 加载并运行」**（也可用「⏭ 单步推进」逐帧观察）：
   - **实时加载与推理反馈**：加载大权重模型（如 SocialNav / NavGPT-3 VLA / X-NavDP / ROAM）时主视口会显示磨砂进度遮罩、精确阶段提示（启动进程 → 连接场景 → 加载权重 → 渲染首帧）与实时已耗时计时器；慢推理单步或连续推理超过 `0.7s` 时会在顶部弹出非遮挡推理浮标；若后端或参数出错，右侧反馈卡片会保留完整报错与子进程异常原因（不会被后续帧冲掉）。
   - **左上视口**：实时查看 UE5 第一视角街景、**Grounding-DINO 开放词汇 2D+3D 检测框叠加（行人/车辆/红绿灯判色/锥桶围挡及米制测距）**、`Depth 画中画`、逐向导航转向提示与安全护盾 HUD。
   - **右上视口**：实时查看 2D LiDAR 点云、导航骨干流形、**光滑候选轨迹簇（Smooth Trajectory Lattice）与最优高亮弧线**、240° 抗闪烁多模态动态跟踪（白圈标识视觉确认目标）与涌现社交群组凸包。
   - **底部工作台**：可实时查看当前激活的纯代码技能源码与下发参数；切到 **「技能库浏览与 AST 热编辑」** 可直接修改技能代码并经 AST 安全白名单校验后热加载生效。
   - **右侧滑块与看板**：可在线微调 `v_max_scale`、`k_tangent`、`k_boundary`、`w_vortex`、`social_radius`，实时观察安全得分、个人空间侵入、群组穿插与违规事件流。

外部方法共用 RGB 与 LiDAR/BEV 视口。画面叠加局部点目标、候选轨迹、模型输出和执行航点，底部面板显示语言指令、模型返回的决策摘要、工具调用和各方法的原始输出。图像目标方法支持上传有序参考图。ROAM 可在当前画面生成三层语义热图。方法范围、快速评测与记录下载见 [CoaP Studio 交互测试](docs/citynav_navigation_baselines.md#2-web-studio-交互面板与反馈机制)。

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

### 5. 全量多卡高效评测与 Agent-as-Policy（本地 vLLM 权重）

CityNav 的 Track A、B、C 共用 [CoaP v37 默认配置](configs/nav_cap_default.yaml)，策略在代码中根据输入的引导信息选择处理方式。 [全量评测与续跑](docs/coap_benchmark_report.md#复现全量评测)

平台现已支持 **23 项导航方法**（21 项闭环策略：CoaP、经典控制、2025–2026 点目标/图像目标/VLA/工具智能体，以及面向本地开源 vLLM 权重的 **`vlm-agent` / `vlm-skill-agent` / `llm-agent`** 三种 Agent-as-Policy 范式；外加 ROAM 语义检查与 WayTrace 研究跟踪），并内置 **6 维度评测指标与 `CNI` 综合排行榜生成器**（`nav_cap/eval/benchmark_metrics.py`）和 **多卡自动调度全量评测脚本**（`scripts/run_full_benchmark.sh`）：

```bash
# 预检 8 卡 GPU 自动拓扑切分（0 闲置）
bash scripts/run_full_benchmark.sh --gpus 8 --method "vlm-agent,vlm-skill-agent" \
  --vlm-model qwen2.5-vl-32b --split test --dry-run

# 8 卡运行统一 CoaP v37 的 500 条测试任务
bash scripts/run_full_benchmark.sh --gpus 8 --method coap \
  --split test --track auto --render-queue --render-replicas-per-gpu 2 \
  --output .eden/results/full_test_coap_v37_unified

# 8 卡全量评测核心基线 + CoaP，并自动生成 leaderboard.md & leaderboard.tex
bash scripts/run_full_benchmark.sh --gpus 8 --method "coap,flowpilot,citywalker,mbra,s2e-bc,x-navdp,socialnav" \
  --split test --output .eden/results/full_test_core

# 8 卡全量评测本地纯文本推理模型（如 DeepSeek-V4-Flash / Qwen3-32B / GLM-5）
bash scripts/run_full_benchmark.sh --gpus 8 --method "llm-agent" \
  --vlm-model deepseek-v4-flash --split test --output .eden/results/full_test_deepseek
```

完整 23 项方法输入输出、本地 vLLM 模型别名、6 维度指标公式与多卡参数参考见 [CityNav 导航基线与评测参考](docs/citynav_navigation_baselines.md)。

### 6. 外部 3DGS 基准：ABotN-Bench（PointBench & POIBench）在线测评台

项目空间内已完整集成 **ABotN-Bench**（`amap-cvlab/ABot-Navigation` 3DGS 渲染服务 + 38 个真实场景 628 条闭环任务），并提供独立交互式网页测评台 [http://127.0.0.1:8792/](http://127.0.0.1:8792/)（支持三视图 RGB + 像素对齐深度、BEV 地图自由漫游与点击传送、官方闭环指标实时计算与论文 Table 3/4/5 排行榜对照）：

```bash
# 一键启停 ABotN-Bench 3DGS 渲染服务 (:7036) 与 Web Studio (:8792)
bash scripts/abotn_ctl.sh start
bash scripts/abotn_ctl.sh status
```

全量测评可以直接用现有多卡入口。脚本启动独立渲染 worker，并从原输出目录续跑。

```bash
source tools/eden/env.sh
"$EDEN_PY" -m scripts.run_abotn_benchmark
```

[分集成绩、论文对照与运行参数](docs/abotn_bench.md)

更多技术资料见 [历史渲染与闭环测试](task/02-rendered-loop.md)、[合成布局 UE5 实现](task/03-urban-rebuild.md)、[框架设计思想](task/07-coap.md) 和 [素材来源及许可](assets/visual/NOTICE.md)。
