# CityNav 的 Unreal Engine 5 后端

本文记录合成布局后端的早期验收。表格中的经典城区路线现已下线，当前 UE5 导航启动方式见 [项目 README](../README.md)。

UE 5.9 Preview 2 保存在项目盘的 `Projects/pure_projects/UE_5.9.0-preview-2`。桥接源码位于 `tools/visual/unreal/`，工程副本、着色器、材质转换结果和缓存位于 `.eden/unreal/`。部署到不同目录时，可用 `CITYNAV_UE_ROOT` 指向已解压的引擎。

## 启动

```bash
bash tools/visual/run.sh --unreal-legacy --photo-gpu 3
```

在 [CityNav](http://127.0.0.1:8771/) 选择任务和仿真环境，点击「加载任务」查看起点。机器人视角的「写实」实时显示 UE5 Lumen。首次使用会编译桥接模块并加载着色器。已准备 Omniverse RTX 时，可以从 [并排测试入口](http://127.0.0.1:8771/?edenCompare=1&renderBench=1) 选择渲染器。

迁移项目和引擎后可用 `bash tools/visual/prepare-ue.sh` 重建桥接模块。原生和合成布局的启动命令见 [项目 README](../README.md)。

UE 通过 USD Stage 加载场景几何和 PBR 资产。CityNav 逐步提交机载相机、车辆、行人和信号灯状态。UE 在 Vulkan SM6 上用 Lumen 渲染独立的机载相机，再用进程内相机回读和无损 PNG 返回 RGB。雪、雨和雾由已选仿真环境驱动，灯光与曝光可随外观预设调整。碰撞、动作和任务推进使用 CityNav。[Epic 的 USD 接入文档](https://dev.epicgames.com/documentation/unreal-engine/universal-scene-description-in-unreal-engine) · [Lumen 平台与硬件支持](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine)

导航器调用下面的 API。回传帧携带仿真步号和动作提交所需的观测 ID。

```js
CityNav.policy.reset({ episodeId: 'boulevard-09-x06', robotId: 'go2' });
let frame = await CityNav.rendered.observe({ method: 'city-ue' });
frame = await CityNav.rendered.step({ throttle: 0.5, turn: 0 }, {
  observationId: frame.observationId,
  ticks: 2,
});
```

## 复测

服务启动后在项目根目录运行。对照视频使用 UE5 Lumen 和 Omniverse RTX 路径追踪的同一轨迹。

```bash
source tools/eden/env.sh
"$EDEN_PY" tools/visual/check-junction.py --method city-ue --actions 32 --output "$CITYNAV_EDEN_ROOT/results/unreal/loop"
"$EDEN_PY" tools/visual/check-rtx-catalog.py --method city-ue --output "$CITYNAV_EDEN_ROOT/results/unreal/catalog"
```

## 验收结果

以下是初版 CityNav USD 资产的测试记录。高细节街区、替换资产和新一轮验证见 [街区画质升级](02-streets.md)。

在单张 RTX 4090 上以 960×540 实际渲染了 108 个基准布局和经典城区。真实出图检查共 132 项，另包含经典城区 4 条任务路线、8 种仿真环境、10 个外观预设和 1 个自定义种子。2,212 条路线均校验了渲染配置与对象类型。热机后切换场景到首帧的中位数为 2.67 秒。[全量出图记录](../.eden/results/unreal/final/catalog/catalog.json) · [13 类布局样张](../.eden/results/unreal/final/scene-samples.jpg)

对雨夜、白天、密集交通、暴雪和经典城区进行浏览器验收。每条路线测试键盘前进与转向、暂停后回到起点、原画与 UE5 同步显示、32 次机载 RGB 导航动作和交通灯红绿切换。用 Omniverse RTX 路径追踪重放相同动作后，CityNav 的最终状态逐字段一致。[原画与 UE5 同屏](../.eden/results/unreal/final/rain/keyboard.png) · [雨夜同轨迹视频](../.eden/results/unreal/final/rain/ue-vs-rtx-path.mp4)

| 浏览器动作到新 PNG | 中位数 | P95 |
| --- | ---: | ---: |
| 雨夜 | 50.3 ms | 186.9 ms |
| 白天 | 44.3 ms | 86.9 ms |
| 密集交通 | 44.3 ms | 67.2 ms |
| 暴雪、阴天外观及自定义种子 | 50.3 ms | 120.1 ms |
| 经典城区 · 滨河通勤 | 45.1 ms | 48.6 ms |

50 ms P95 门槛仅在本次经典城区样本上达到。GPU 回读包含渲染等待，分段计时显示这是慢帧的主要耗时。[逐场统计](../.eden/results/unreal/final/summary.json)

测试过异步 GPU 回读与 Lumen High 组合。雨夜 P95 从 186.9 ms 降到 123.4 ms，暴雪从 120.1 ms 升到 150.3 ms，经典城区从 48.6 ms 升到 59.5 ms。当前使用同步回读配置。[雨夜对照数据](../.eden/results/unreal/async/mapped-rain/closed-loop.json) · [暴雪对照数据](../.eden/results/unreal/async/mapped-snow/closed-loop.json) · [经典城区对照数据](../.eden/results/unreal/async/mapped-riverside/closed-loop.json)

画面上仍可辨出程序化建筑和树木的简化。雨雪使用随仿真步更新的场景粒子，路面湿度、雾和照明来自仿真环境与外观预设。
