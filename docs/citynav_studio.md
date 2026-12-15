# CityNav 仿真器与 Studio 使用手册

从[项目根目录](../README.md)运行下面的命令。仅使用默认代码策略时，可直接运行 `bash scripts/studio_ctl.sh start all --no-vllm`，然后打开 [CoaP Studio](http://127.0.0.1:8790/)。渲染服务由启动器管理。下文的手动启动方式适用于独立调试，请留意端口占用。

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

要用 UE5 渲染原有合成布局，先设置本机 Unreal Engine 5.9 安装路径，再构建渲染桥。服务准备了两个后端时，浏览器按当前任务自动选用兼容的后端。[原布局与原生场景覆盖](../task/06-scene-and-episode-coverage.md)

```bash
export CITYNAV_UE_ROOT=/path/to/UE5.9
bash tools/visual/prepare-ue.sh
bash tools/visual/run.sh --unreal-legacy
```

### 合成街区实景与传感器

已部署 UE5 合成后端时，可以直接查看[滨水区雨后](http://127.0.0.1:8771/?episode=waterfront-01-s14&renderer=city-ue&look=after-rain)、[夜市雨夜](http://127.0.0.1:8771/?episode=nightmarket-01-s14&renderer=city-ue&look=rainy-night)、[林荫大道日光](http://127.0.0.1:8771/?episode=boulevard-01-s14&renderer=city-ue&look=daylight)。点击「开始任务」可观察交谈手势、骑行蹬踏和车流。

`urban-district-v5` 把店铺陈列、绿化、街灯装饰和码头直接建在 UE5 使用的三维场景中。标准相机与米制深度也会看到这些几何变化。原有碰撞代理、交通规则和任务划分沿用原设置，装饰物没有逐件增加碰撞体。离线 WebGL 仍显示简化几何。CARLA 原生地图沿用原有资产。用新版本重测时，请同时记录场景版本、任务、种子、机器人、天气和光照。

在独立的渲染服务上执行以下检查会依次切换 14 类合成街区，保存原始 JPEG、起始帧深度、逐帧毫秒数和 `timing.csv`。每个街区先记录一次载入，再分别统计 45 帧连续行驶。计时采用渲染工作进程返回的 `X-CityNav-Render-Ms`，包含读回和编码，未计入服务启动、排队、网络和浏览器显示。首次载入还受磁盘缓存和着色器影响。[技术细节与重建步骤](../task/03-urban-rebuild.md) · [素材来源](../assets/visual/NOTICE.md)

```bash
source tools/eden/env.sh
"$EDEN_PY" -B tools/visual/check-streets.py --output .eden/results/streets-v5
```

### 离线 WebGL

在浏览器打开项目根目录的 [index.html](../index.html)，可离线选任务、驾驶和检查路线规则。修改界面源码后，运行 `python3 build.py` 重新生成根目录和 `dist/` 中的单文件入口。

## 使用界面

1. 点「选任务」，依次选场景、路线和仿真环境。需要修改机型、种子或传感器时，展开「机器人与传感器」。
2. 点「加载任务」查看起点和路线，或直接点「加载并开始」。画面工具栏可切换原画与写实，底部选择机器人、追踪或俯视视角。
3. 用 `W/A/S/D` 或方向键驾驶，空格制动，`Esc` 暂停。全部快捷键在「操作帮助」中。

UE5「写实」显示街景、实际帧率和画面延迟。默认使用任务的环境和画面风格。更换仿真环境后，默认画面会随新环境调整。也可在「画面风格」手动指定外观，操控和传感器参数仍由所选环境决定。点「开始任务」后，仿真按 20 Hz 推进，首帧还在加载时也可以驾驶。地图显示剩余转弯和过街次数，过街距离量到横道入口。「事件与社会指标」可展开查看详细记录。

### 训练、测评与交互驾驶的电影光照

启动 `bash tools/visual/run.sh --native` 后，打开同一组街角行人的[金色夕照](http://127.0.0.1:8771/?episode=native-01-s14&look=golden-hour)、[清晨薄雾](http://127.0.0.1:8771/?episode=native-01-s14&look=morning-mist)、[街灯雨夜](http://127.0.0.1:8771/?episode=native-01-s14&look=rainy-night)或[冬日薄雪](http://127.0.0.1:8771/?episode=native-01-s14&look=light-snow)。在「写实 → 画面风格」选择街景渲染模式和风格预设，点「应用场景风格」。选「跟随任务与仿真环境」可清除手动指定的风格。用 [标准光照](http://127.0.0.1:8771/?episode=native-01-s14&look=golden-hour&presentation=standard) 对照同一场景。

**默认光照由渲染服务统一决定。** 在本项目已配置的 `city-native` 和 `city-ue` 上，`bash scripts/studio_ctl.sh start`、浏览器驾驶、Gymnasium 训练、CoaP 与基线测评均默认使用电影光照。运行中的渲染服务会被启动脚本复用，更新代码后可用 `bash scripts/studio_ctl.sh restart render` 单独重启它。纯数值无头训练和离线 WebGL 沿用原路径。

十种风格使用项目内的 HDR 天空。光照处理按当前 RGB 机位和同帧深度计算雾、天空遮挡与地表效果，雨雪由仿真时间和种子驱动。自动模式区分雨后湿路和持续暴雨，并保留浓雾、暴雪及暴雨夜间的能见度变化。手动选择风格只覆盖外观，物理环境仍由任务决定。原生街区使用 CARLA 路灯和湿路材质。合成街区使用 UE 灯光、路面材质和屏幕空间反射，屏幕外物体无法参与这层反射。原生薄雪仅在电影光照下提供。

**模型收到的深度和雷达**来自原有传感器。CARLA 按各自安装位和视场角采集 RGB、米制深度和 2D LiDAR，并校验同帧同仿真步。RGB 与深度相机对齐时复用深度，机位、朝向或视场角不一致时，光照单独使用 RGB 机位的深度。UE5 合成街区的深度始终对齐 RGB，2D LiDAR 继续使用 CityNav 的测距模型和采样时钟。仅请求 RGB 时不会传输内部深度缓冲。

| 入口 | 如何选择和确认光照 |
| --- | --- |
| 服务 | `GET /eden/photo/config` 返回各方法的 `defaultPresentation`、电影光照的 `presentationLooks` 和标准光照的 `looks`。可用 `CITYNAV_PRESENTATION=standard` 启动服务以切换全局默认值。 |
| 渲染请求 | `POST /eden/photo/frame` 可同时传入 `"presentation": "cinematic"` 和 `"nativeSensors": true`。省略光照字段会使用服务默认值。`X-CityNav-Presentation` 返回实际模式。 |
| 浏览器 | `CityNav.rendered.observe()` 和 `openLive()` 接受 `presentation`。步进和实时会话沿用起始模式，帧的 `presentation` 字段记录实际模式。 |
| Python | `CityNavPhysicalAdapter` 和 `CityNavSocialEnv` 支持 `presentation="standard"` 或 `"cinematic"`。有渲染时可读取 `info["presentation"]`。 |
| 测评 | `scripts/run_benchmark.py` 和 `scripts/eval_coap_validation.py` 连接渲染端点时可选 `--presentation standard` 或 `--presentation cinematic`。 |

电影光照需要项目的天空贴图、Eden 环境中的 OpenCV 和支持 C++17 的 `c++` 编译器。首次采集时编译光照模块。未安装依赖时默认使用标准光照。指定 `CITYNAV_PRESENTATION=cinematic` 可在启动时检查依赖，缺失时直接报错。切换合成街区风格会重新载入 UE 场景。

以下命令保存同机位 JPEG、原始米制深度数组、传感器元数据和逐帧计时，检查二进制 RGB-D、JSON 传感器和实时 RGB 三种请求。CARLA 还会检查偏置深度相机和自定义雷达。将任务换成 `waterfront-01-s14` 可测试合成街区。连续行驶计时使用指定列表中两种模式均支持的最后一种风格。

```bash
source tools/eden/env.sh
"$EDEN_PY" -B tools/visual/check-cinematic.py --episode native-01-s14 \
  --looks daylight golden-hour light-snow rainy-night --frames 120 --output .eden/results/lighting-native
```

## UnrealZoo 素材预览

共享 UnrealZoo 3.1.1 的运行包可通过项目里的 UnrealCV 工具直接渲染。已有 DowntownWest、JapanTrainStation_Optimised 和 SuburbNeighborhood_Day 三张地图的可达点与 36 条相机候选路线。可单独回放路线并导出样帧，也可省略 `--route` 检查三张地图、行人、车辆和十种画面风格。

```bash
source tools/eden/env.sh
"$EDEN_PY" tools/visual/check-unrealzoo.py --gpu 1 --port 19012 \
  --route uzoo-downtownwest-r01 --seconds 30 --out-dir .eden/results/unrealzoo-preview
```

默认读取共享运行包，也可通过 `--root /path/to/UnrealZoo_standalone_3.1.1` 指定本机安装。回放会输出 JPEG 样帧和 `route-replay.json`。候选路线从可达点生成，属于独立的选景与画面测试流程。纳入正式导航评测前，仍需逐段检查碰撞，并标注实际车道、斑马线和信号灯。[UnrealZoo 素材清单](../assets/visual/unrealzoo/manifest.json) · [素材来源及许可](../assets/visual/NOTICE.md)

## 接入模型

- **确定性步进**通过 `CityNav.policy.reset()` 和 `CityNav.policy.step()` 推进，仿真步长为 0.05 秒。策略观测包含任务路线和配置的机载传感器。
- **用画面让模型实时驾驶**，通过 `CityNav.rendered.openLive()` 接收 UE5 彩色图像。模型看图决定前进、转向或制动，再用 `live.act()` 发送动作。
- **原生同帧传感器**通过 `CityNav.rendered.observe()` 和 `CityNav.rendered.step()` 获取。两个 UE5 后端都可获取同步 RGB 和深度。CARLA 还会返回同帧 LiDAR。
- **Python** 可用 [Gymnasium 适配器](../services/social/env.py) 运行策略。用法和依赖准备见 [社会导航与 Python 接入](../task/05-social-navigation.md)。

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

## CoaP Studio 与模型接入

### 1. 一键启停全部服务（推荐）

使用统一总控脚本 [scripts/studio_ctl.sh](../scripts/studio_ctl.sh) 即可一条命令启停全部 3 项服务（UE5/CARLA 原生渲染 GPU 0 `8771` + 共享 Qwen2.5-VL-7B vLLM GPU 1 `8878` + CoaP Web Studio `8790` [外置基线 GPU 2 · Grounding-DINO GPU 3]），自动管理 PID、健康探针与 GPU 显存隔离，并彻底清理残留子进程：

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
   - **`100% CODE-ONLY`**：CoaP 默认模式，在线控制使用代码技能、轨迹簇与安全护盾，VLM 调用次数为 0。
   - **`CODE + RARE-VLM`**：快回路保持纯代码，仅在路口歧义/未知围挡/长时间卡滞时低频异步调用本地 vLLM（< 2% 帧）。
4. 点击 **「▶ 加载并运行」**（也可用「⏭ 单步推进」逐帧观察）：
   - **实时加载与推理反馈**：加载大权重模型（如 SocialNav / NavGPT-3 VLA / X-NavDP / ROAM）时主视口会显示磨砂进度遮罩、精确阶段提示（启动进程 → 连接场景 → 加载权重 → 渲染首帧）与实时已耗时计时器；慢推理单步或连续推理超过 `0.7s` 时会在顶部弹出非遮挡推理浮标；若后端或参数出错，右侧反馈卡片会保留完整报错与子进程异常原因（不会被后续帧冲掉）。
   - **左上视口**：实时查看 UE5 第一视角街景、**Grounding-DINO 开放词汇 2D+3D 检测框叠加（行人/车辆/红绿灯判色/锥桶围挡及米制测距）**、`Depth 画中画`、逐向导航转向提示与安全护盾 HUD。
   - **右上视口**：实时查看 2D LiDAR 点云、导航骨干流形、**光滑候选轨迹簇（Smooth Trajectory Lattice）与最优高亮弧线**、240° 抗闪烁多模态动态跟踪（白圈标识视觉确认目标）与涌现社交群组凸包。
   - **底部工作台**：可实时查看当前激活的纯代码技能源码与下发参数；切到 **「技能库浏览与 AST 热编辑」** 可直接修改技能代码并经 AST 安全白名单校验后热加载生效。
   - **右侧滑块与看板**：可在线微调 `v_max_scale`、`k_tangent`、`k_boundary`、`w_vortex`、`social_radius`，实时观察安全得分、个人空间侵入、群组穿插与违规事件流。

外部方法共用 RGB 与 LiDAR/BEV 视口。画面叠加局部点目标、候选轨迹、模型输出和执行航点，底部面板显示语言指令、模型返回的决策摘要、工具调用和各方法的原始输出。图像目标方法支持上传有序参考图。ROAM 可在当前画面生成三层语义热图。方法范围、快速评测与记录下载见 [CoaP Studio 交互测试](citynav_navigation_baselines.md)。

### 4. 命令行批量评测与离线技能库进化

```bash
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH:."

# 原生 UE5 街区批量评测（可选 --mode code-only 或 --mode code+rare-vlm）
"$EDEN_PY" scripts/run_benchmark.py \
  --episodes native-01-s01,native-01-s04,native-01-s07,native-01-s08,native-01-s10 \
  --endpoint http://127.0.0.1:8771 --mode code-only --ticks 2

# 在独立副本上用训练集和本地 vLLM 产生候选技能，保留当前默认注册表
workdir=$(mktemp -d)
cp nav_cap/skills/evolved/skill_registry.json "$workdir/candidate.json"
"$EDEN_PY" scripts/evolve_skills.py --registry "$workdir/candidate.json" \
  --iterations 5 --endpoint http://127.0.0.1:8771 \
  --vlm-url http://127.0.0.1:8878/v1 --vlm-model gpt-roam-qwen

# 运行框架核心与网页端自动化测试
"$EDEN_PY" -m unittest discover -s tests -p "test_nav_cap_core.py"
"$EDEN_PY" -m unittest discover -s tests -p "test_web_studio.py"
```
