# CityNav 全合成场景的 Omniverse RTX 闭环

RTX 入口初始使用雨夜路口 `boulevard-09-x06`。它覆盖 CityNav 的 108 个基准布局及经典城区，共 109 个布局和 2,212 条任务路线。道路边界、斑马线、车辆和行人的位置、交通灯、碰撞和任务推进来自 CityNav。Omniverse RTX 从同一个 OpenUSD 场景输出 960×540 机器人视角 RGB，交互光追用于驾驶，路径追踪用于同轨迹画质对照。

## 启动

在项目根目录运行下方命令。

```bash
bash tools/visual/run.sh --junction
```

打开 [CityNav](http://127.0.0.1:8771/)，在「场景与任务」选择任务、机器人和仿真环境。选择「加载到起点」可停在待出发状态。进入机器人视角，在「写实闭环」选择「Omniverse RTX · 交互光追」或「Omniverse RTX · 路径追踪」。访问 [同仿真步并排视图](http://127.0.0.1:8771/?edenCompare=1) 可以同时查看 CityNav 原画和 RTX 画面。

项目目录已安装 RTX 运行依赖时，普通的 `bash tools/visual/run.sh` 也将 RTX 和现有生成式选项放在同一下拉框。用 `--photo-gpu 3` 可以选择渲染卡。

## 场景与风格

首次选中一个布局时按需导出静态 USD。随后在相同布局重新加载任务时复用它和共享车辆、行人资产，按 Episode、环境和种子重建动态对象。切场景会有首次加载开销。运行依赖和 USD 缓存在项目的 `.eden/junction/`，渲染器缓存和临时文件在 `.eden/`。

8 种仿真环境驱动照明、湿路、积雪和深度感知的雾。雨雪位置随仿真步推进，并根据场景深度判断遮挡。风格菜单支持「跟随仿真环境」及 10 个外观预设。文本输入可将“金色夕照”“雨后湿路”等描述映射到对应预设。外观设置可调整光照、材质和曝光，物理参数使用「仿真环境」里的选项。

`assets/visual/rain-junction.json` 保存雨夜的基础曝光、环境光、街灯和店面资产配置。USDZ 实例按 CityNav 的建筑边界缩放。布局和交通定义沿用 `src/urban-scene.mjs` 和 `src/urban-traffic.mjs`。设置 `CITYNAV_JUNCTION_EPISODE` 可以更改启动时打开的 Episode。需要手动导出独立 USD 时运行下方命令。[资产来源](../assets/visual/NOTICE.md)

```bash
bash tools/visual/prepare-junction.sh boulevard-09-x06 assets/visual/rain-junction.json
```

## 导航器接口

```js
CityNav.policy.reset({ episodeId: 'boulevard-09-x06', robotId: 'go2' });
let frame = await CityNav.rendered.observe({ method: 'city-rtx' });
frame = await CityNav.rendered.step({ throttle: 0.5, turn: 0 }, {
  observationId: frame.observationId,
  ticks: 2,
});
```

导航器读取 `frame.image` 中的 PNG。动作只能引用当前有效的观测，提交后得到对应新仿真步的画面和观测。

## 闭环复测

保持页面服务运行，在项目根目录执行下方命令。

```bash
source tools/eden/env.sh
"$EDEN_PY" tools/visual/check-junction.py --actions 32 --max-p95 50 --output "$CITYNAV_EDEN_ROOT/results/junction/acceptance"
"$EDEN_PY" tools/visual/check-rtx-catalog.py --output "$CITYNAV_EDEN_ROOT/results/junction/catalog"
```

复测包括键盘行驶、转向、暂停、回到起点、基于 RGB 提交动作、旧观测拒绝和同一信号灯的红绿像素校验。路径追踪会重放交互模式的同一组动作，脚本对比最终仿真状态，并把两种渲染的同轨迹帧写入输出目录。

## 本机实测

单张 RTX 4090，960×540，在同节点浏览器热机后测量导航动作到新 PNG 的延迟。每个场景执行 32 次 RGB 反馈动作，再用路径追踪重放相同动作。两种模式的最终仿真状态一致，键盘试跑中原画和 RTX 的仿真步号一致。

| 场景 | 动作到 PNG 中位数 | P95 | 路径追踪中位耗时 |
| --- | ---: | ---: | ---: |
| 暴雨夜间 `boulevard-09-x06` | 40.2 ms | 42.9 ms | 481.8 ms |
| 白天 `boulevard-01-e02` | 35.4 ms | 40.0 ms | 526.4 ms |
| 多车道路口排队 `office-09-x05` | 33.2 ms | 38.4 ms | 451.0 ms |
| 暴雪、阴天风格及自定义种子 `school-02-x02` | 34.6 ms | 36.6 ms | 519.4 ms |
| 经典城区 · 滨河通勤 | 34.5 ms | 44.4 ms | 548.1 ms |

雨夜原型此前为 72 ms 中位延迟和 79 ms P95。分段探针定位到 PNG 编码占主要时间。优化后 RTX worker 在内存中生成无损 PNG，按变化写入场景变换，并在共享静态场景之上加载动态对象。对原始帧做了逐像素无损编码往返校验。

109 个布局、8 种仿真环境、10 个风格、经典城区的 4 条路线以及自定义种子共通过 132 次 RTX 出图检查。该批次切换后的首帧延迟中位数为 1.35 秒。2,212 条任务路线都生成并检查了渲染所需的交通类型与配置。[全量场景数据](../.eden/results/junction/optimization/verified/catalog/catalog.json) · [各类场景样张](../.eden/results/junction/optimization/verified/scene-samples.jpg) · [性能汇总](../.eden/results/junction/optimization/verified/summary.json)

照片级观感仍随场景资产而变。白天能看到模型立面和树木的简化，雨雪和雾使用深度感知的画面合成。性能数据与画质对照均来自实际浏览器闭环。[雨夜数据](../.eden/results/junction/optimization/verified/rain/closed-loop.json) · [同轨迹视频，左交互光追，右路径追踪](../.eden/results/junction/optimization/verified/rain/rtx-vs-path.mp4) · [NVIDIA 渲染模式](https://nvidia-omniverse.github.io/ovrtx/0.7.0/sensors/cameras/render_modes.html)
