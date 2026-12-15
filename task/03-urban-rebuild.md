# 街区重建与 30 FPS 实时显示

本文说明合成 UE 街区与渲染实现。下文保留街区重建阶段的历史实测，当前版本的任务数和帧率见验收页。[场景与 Episode 覆盖](06-scene-and-episode-coverage.md)

目标是在 RTX 4090、960×540 输出下优先保证真实感，持续显示 30 FPS。用以下命令直接启动合成布局后端。

```bash
bash tools/visual/run.sh --unreal-legacy
```

该命令自动打开「城市主干道 · 中心街坊」的 UE5「写实」画面。准备好两个后端后，默认入口会按 Episode 选择对应的 UE5 后端。源码修改后重启服务并刷新页面，启动器会检查并编译原生模块。

## 场景和资产

`src/urban-design.mjs` 按道路、横道和导航通道切分建筑地块，布置街角广场、路侧港湾、公交站、市集摊位、装卸设施、围挡和自行车架。公园、滨水、学校和园区保留开放空间。非 Bistro 的合成城市场景由 `urban_district.py` 生成窗框、窗台、店铺室内、雨篷、店招、屋顶和远景建筑。建筑按街块和材质合批。

墙面使用 Poly Haven 的扫描贴图。16 套商铺和 8 套公共设施标识由矢量图集提供，书架、柜台、吊灯、花盆和侧招牌具有独立的三维几何。橱窗最深约 1.34 米，转角处根据相邻窗口缩短进深。远景只保留可见立面和主要轮廓。滨水区的开阔水面和防波堤位于任务边界以外。

行道树保留原始枝干和叶片纹理。两种近景树分别有 36,878 和 25,044 个三角面，场外树木使用 9,444 个三角面的精简网格。装饰按 32 米网格和材质合批。加载任务时，USD 会话层仅启用本次使用的角色、车辆和姿态，公共原型库可在不同任务间复用。合成街区切换时，相机会在同一仿真时刻额外捕获两帧，相关耗时计入第一次请求。

16 种 Rocketbox 行人均有站姿和 24 帧步态。UE5 对话组从其中 8 人中按组和角色选择外观及手势相位。24 个骑行姿态使用双骨骼逆向运动学，使脚与踏板保持接触，传动比为每次蹬踏两圈车轮。蹬踏相位由交通模型的行进距离驱动。旧客户端省略 `cyclePhase` 时保留第一个骑行姿态。旧 RTX 路径仍使用静态骑行模型。车流按原有颜色键分配轿车、SUV、掀背车与厢式车，车辆沿用已有碰撞尺寸。

合成街区当前标记为 `urban-district-v5`。三维陈列和装饰会改变 UE5 的彩色画面及可见表面的深度，原有导航碰撞代理没有按装饰网格细分。商铺只建模临街空间，不提供新室内路线。`CityNav.catalog.describeEpisode(id)` 和 `CityNav.snapshot()` 提供 `sceneDesignVersion`。完整来源、版本和许可证见[素材声明](../assets/visual/NOTICE.md)。

## 显示和模型接口

- UE5「写实」连续输出 JPEG，使用有限并发和位姿插值。状态栏报告实际 FPS 和端到端延迟，渲染请求的服务端排队时间随 `Server-Timing` 返回。
- 点击「开始任务」后，交通、规则和传感器时间线以 50 ms 步长推进。画面异步返回。
- 模型用 `CityNav.rendered.openLive()` 接收实时画面，用 `live.act()` 随时发送动作。逐步采集数据可调用 `CityNav.rendered.observe()` 和 `CityNav.rendered.step()`。

硬件光追、Lumen、TAA 和近景贴图保留。该离屏服务没有主视口，必须在每次捕获前推进 `World->Scene` 的渲染帧号，否则 Lumen 会跳过更新区域的清理，产生持续内存增长和秒级停顿。原生模块已补上这个生命周期步骤。

`r.DistanceFields.SupportEvenIfHardwareRayTracingSupported=0` 避免在支持硬件光追的 GPU 上同时维护软件距离场。这是 [Epic 的 Lumen 技术文档](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine) 中提供的配置；该运行实例不支持运行中切换到软件 Lumen。

## v5 合成街区渲染实测

2026-12-13 在同一张 RTX 4090 上，用 UE 5.9.0 Preview 2 对照资产升级前后的 14 类合成街区。每类固定一个任务、种子、机器人、光照和驾驶动作，使用 960 × 540 的标准 JPEG 相机与 256 × 144 的米制深度。每个版本记录 14 个首帧和 630 个行驶帧。首帧包含切图和预热。行驶帧分位数由全部样本合并计算，包含卡顿帧。

| 工作进程耗时 | 升级前 | v5 |
| --- | ---: | ---: |
| 各场景首帧中位数 | 21.80 秒 | 9.03 秒 |
| 行驶帧中位数 | 25.8 毫秒 | 24.5 毫秒 |
| 行驶帧 P95 | 42.26 毫秒 | 31.45 毫秒 |
| 行驶帧最大值 | 186.0 毫秒 | 190.6 毫秒 |
| 超过 50 毫秒的行驶帧 | 25 | 15 |

数据来自 `X-CityNav-Render-Ms`，包含渲染、读回和编码，不含进程启动、服务排队、网络和浏览器显示。磁盘缓存、编译和并发负载会影响单轮结果。老城与校园这轮的 P95 分别是 69.9 和 80.7 毫秒。另在滨水和夜市各连续采样 300 帧，合并 P95 为 31.41 毫秒。用 [check-streets.py](../tools/visual/check-streets.py) 复测这组标准相机数据时加上 `--presentation standard`，省略该参数会采用当前服务默认光照。

## 电影光照与传感器同步实测

2026-12-13 在 RTX 4090 上，用 [check-cinematic.py](../tools/visual/check-cinematic.py) 分别采集原生城市 `native-01-s14` 和合成滨水街区 `waterfront-01-s14` 的十种电影光照。标准模式下 CARLA 没有薄雪，两个后端共保存 39 组静态观测。RGB 为 960 × 540 JPEG，深度为 256 × 144 米制浮点数组。原生城市还采集了 361 束 2D LiDAR。另用 52° 侧向深度相机和 157 束雷达检查自定义安装位。

测完十种风格后，在雨夜用相同起点和控制序列分别采集两个模式下的 120 个仿真步。下表单位为毫秒。计时包含渲染、读回与 JPEG 编码，排除场景加载、网络与推理。光照处理已计入电影模式耗时。

| 任务 | 标准 P50 | 标准 P95 | 电影 P50 | 电影 P95 | 其中光照处理 P50 |
| --- | ---: | ---: | ---: | ---: | ---: |
| CARLA 原生城市 | 47.20 | 50.14 | 50.75 | 55.01 | 3.04 |
| UE5 合成滨水街区 | 24.60 | 26.32 | 33.80 | 36.80 | 5.68 |

另一次单测滨水雨夜的电影光照 P50 为 27.90 毫秒，P95 为 32.21 毫秒。CARLA 同步采集的中位耗时略高于 20 Hz 的 50 毫秒预算。以上为两条短轨迹的渲染开销，不能据此推断全地图实时帧率。

```bash
source tools/eden/env.sh
for episode in native-01-s14 waterfront-01-s14; do
  "$EDEN_PY" -B tools/visual/check-cinematic.py --episode "$episode" --frames 120 \
    --output ".eden/results/lighting-$episode" --looks daylight midday overcast after-rain \
    morning-mist golden-hour blue-hour dry-night light-snow rainy-night
done
```

## 街区重建阶段历史实测

2026-11-29，本机 RTX 4090（GPU 3）、UE 5.9.0 Preview 2（60738873）、960×540 输出，实际浏览器驾驶，预热后测量：

| 场景 | 测量时长 | 实际显示 FPS | 帧间隔 P95 |
| --- | --- | --- | --- |
| 默认街区 | 30 s | 29.59 | 34.5 ms |
| 雨夜极端交通 | 30 s | 29.99 | 34.4 ms |
| 模拟 150 ms 网络延迟 | 30 s | 29.99 | 34.1 ms |
| 餐馆街区 | 30 s | 29.73 | 34.0 ms |

默认场景多轮测试为 29.59–29.99 FPS，另一次 60 秒持续测试为 29.93 FPS。仿真时间与墙钟时间之比约 1.00；连续捕获期间 UE 内存没有持续增长。高延迟测试的实际渲染请求率为 30.03 次/秒。

标准路线 2,180/2,180、极端路线 48/48 通过。109 个场景的道路、导航图、横道和路线保持一致。原生出图验证共 37 项：13 个家族的代表布局、经典城区、4 条经典路线、8 种环境、10 种风格及一个自定义种子。行人 50 个姿态的朝向和两种遮罩材质通过检查。

无损 PNG 模型闭环执行 32 次动作，每次推进 2 个仿真步；UE/RTX 同动作回放轨迹一致，旧观测拒绝和红绿灯响应检查通过。闭环中位数 41.9 ms，P95 45.8 ms。启动首帧等待、自动选择 UE、模式切换、风格切换和离线 HTML 检查通过。

原始记录、同机位前后对照图、场景/风格图集保存在 `.eden/results/urban-rebuild-v4/`；汇总为 `report.json`。首次编辑器启动、场景导入和着色器编译不计入持续 FPS。

## 复测

```bash
source tools/eden/env.sh
node tools/visual/check-presentation.mjs
node tools/verify-benchmark.mjs
node tools/verify-benchmark.mjs --extreme
"$EDEN_PY" tools/visual/check-realtime-street.py --seconds 60 \
  --url http://127.0.0.1:8771 --output .eden/results/street-realtime
"$EDEN_PY" tools/visual/check-rtx-catalog.py --method city-ue --families-only \
  --url http://127.0.0.1:8771 --output .eden/results/street-catalog
```

实时测试检查真正显示的唯一渲染帧、实际 FPS、请求率、帧间隔、仿真时间流速、浏览器错误，以及本机 UE 进程的内存增长。加 `--latency-ms 150` 可模拟远程连接。目录测试按家族选择代表布局，并检查全部环境与风格；省略 `--families-only` 可逐布局检查。出图检查不能替代逐个场景的美术评价。

## 重建资产

素材下载、建模和动画烘焙在准备阶段完成，运行时出图不依赖在线图像服务：

```bash
source tools/eden/env.sh
"$EDEN_PY" tools/visual/fetch-urban-assets.py
.eden/visual/bin/blender-4.5.17-linux-x64/blender --background \
  --python tools/visual/build-urban-tree.py --
PYTHONPATH="$CITYNAV_EDEN_ROOT/junction/usd:$PYTHONPATH" "$EDEN_PY" \
  tools/visual/prepare-street-canopy.py \
  --source .eden/streets/source/urban/island_tree_01/island_tree_01_1k.gltf \
  --original assets/visual/urban-kit/tree-base.usdc \
  --output assets/visual/urban-kit/tree-island.usdc
```

`street-kit/manifest.json` 的 `tree` 项引用 `../urban-kit/tree-island.usdc`，叶材质为 `island_tree_01_leaves`。重建树木后保留该映射。Rocketbox 源码取自 `people/sources.json` 记录的提交，放入 `.eden/streets/source/rocketbox`，然后运行：

```bash
.eden/visual/bin/blender-4.5.17-linux-x64/blender --background \
  --python tools/visual/build-urban-people.py --
PYTHONPATH="$CITYNAV_EDEN_ROOT/junction/usd:$PYTHONPATH" "$EDEN_PY" \
  tools/visual/prepare-urban-people.py
```

已有前八种角色的资产时，给 `build-urban-people.py` 的 `--` 后追加 `--expand` 可只烘焙新增的八种外观和骑行者。重新构建图集和树木时使用已有的两种 Island Tree 源网格。车辆重建命令会下载并验证 `assets/visual/vehicles/sources.json` 固定的文件。项目内的运行资产可直接使用。

```bash
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/junction/usd:$PYTHONPATH"
"$EDEN_PY" -B tools/visual/build-shop-art.py
"$EDEN_PY" -B tools/visual/build-canopy-lod.py
npm install --prefix .eden/visual/node @gltf-transform/core@4.5.0 @gltf-transform/extensions@4.5.0 meshoptimizer@0.24.0
"$EDEN_PY" -B tools/visual/build-fleet.py
"$EDEN_PY" -B -m unittest discover -s tests -p 'test_street*.py'
node --test tests/streetscape.test.mjs
```

重建后重启合成渲染服务。运行 `tools/visual/check-streets.py` 会固定机位、任务和动作输出 RGB-D 样帧及耗时。附加的多角度观察机位只用于检查资产，可能被街景物体遮挡。使用 `--no-views` 可仅测机器人相机，使用 `--families waterfront nightmarket` 可限制检查范围。
