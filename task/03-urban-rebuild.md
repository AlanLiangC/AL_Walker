# 街区重建与 30 FPS 实时显示

本文的验收数据来自街区重建阶段，覆盖当时的经典城区路线。当前场景目录和启动方式见 [场景与 Episode 覆盖](06-scene-and-episode-coverage.md)。

目标是在 RTX 4090、960×540 输出下优先保证真实感，持续显示 30 FPS。用以下命令直接启动合成布局后端。

```bash
bash tools/visual/run.sh --unreal-legacy
```

该命令自动打开「城市主干道 · 中心街坊」的 UE5「写实」画面。准备好两个后端后，默认入口会按 Episode 选择对应的 UE5 后端。源码修改后重启服务并刷新页面，启动器会检查并编译原生模块。

## 场景和资产

`src/urban-design.mjs` 在商业、交通、医疗、市场和施工类场景中重新划分建筑地块，保留道路、横道、导航图、路线及交通规则。公园、滨水、学校和园区保留开放空间的布局。非 Bistro 的城市场景共用 `urban_district.py` 生成的新建筑：米制层高和窗洞、窗框、窗台、窗洞侧壁、退后 1.1 m 的店铺室内、雨篷、店招、屋顶和远景建筑。建筑按街块和材质合批。

墙面使用 Poly Haven 的 2K 扫描颜色、法线、粗糙度。树木采用 Island Tree 01 的枝干和重建的叶片卡片。行人改为 Microsoft Rocketbox 的两种带贴图模型，烘焙为 24 个步行姿态和 1 个站立姿态，统一为 USD +Y 朝前；头发、眉毛和睫毛使用透明遮罩。步行相位由仿真的行进距离驱动。学校、医院、公园和工业类建筑采用普通窗洞，商业橱窗保留在商业、换乘和市场街区。

ImageGen 只生成四种店铺室内的静态背景图集，放置在真正的三维窗洞后方。窗框、侧壁、地板和顶板提供视差。它不生成运行中的交通画面。完整提示词见 `assets/visual/urban-kit/prompts.json`；下载版本、哈希和许可证见各资产目录的 `sources.json` 与 [素材声明](../assets/visual/NOTICE.md)。

重新设计的建筑、树木和设施占地同步用于碰撞世界。道路图一致不代表旧版静态避障基准完全一致：`CityNav.describeEpisode()` 与 `CityNav.snapshot()` 提供 `sceneDesignVersion`，重建的地块为 `urban-district-v2`，应将该字段连同种子和 Episode 一起记录。

## 显示和模型接口

- UE5「写实」连续输出 JPEG，使用有限并发和位姿插值。状态栏报告实际 FPS 和端到端延迟。
- 点击「开始任务」后，交通、规则和传感器时间线以 50 ms 步长推进。画面异步返回。
- 模型用 `CityNav.rendered.openLive()` 接收实时画面，用 `live.act()` 随时发送动作。逐步采集数据可调用 `CityNav.rendered.observe()` 和 `CityNav.rendered.step()`。

硬件光追、Lumen、TAA 和近景贴图保留。该离屏服务没有主视口，必须在每次捕获前推进 `World->Scene` 的渲染帧号，否则 Lumen 会跳过更新区域的清理，产生持续内存增长和秒级停顿。原生模块已补上这个生命周期步骤。

`r.DistanceFields.SupportEvenIfHardwareRayTracingSupported=0` 避免在支持硬件光追的 GPU 上同时维护软件距离场。这是 [Epic 的 Lumen 技术文档](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine) 中提供的配置；该运行实例不支持运行中切换到软件 Lumen。

## 当前实测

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

模型和动画的原始路径在构建脚本中明确指定。重建素材后重启渲染服务，使 USD 和 UE 重新加载资产。

当前建筑仍采用模块化生成，店铺内部主要由室内背景图提供细节，两种行人外观也会重复。后续最有价值的美术提升是按场景家族制作不同的建筑立面组合、更多行人和车型，以及可近距离观察的完整店铺模型。
