# 写实街区与 Episode 覆盖

## 场景和任务

| UI 中的原生街区 | 地图 | 标准 | 极限 | 社会 |
| --- | --- | ---: | ---: | ---: |
| 原生城市街区 · 中心街坊 | Town10HD_Opt | 20 | 0 | 8 |
| 西南信控街口 | Town10HD_Opt | 20 | 4 | 11 |
| 西侧沿街步道 | Town10HD_Opt | 20 | 4 | 11 |
| 东侧支路街区 | Town10HD_Opt | 20 | 3 | 10 |
| 北侧横道街坊 | Town10HD_Opt | 20 | 4 | 11 |
| 嘉定酒店与沿街商铺 | Town_C | 20 | 3 | 9 |
| 巴塞罗那大学校园 | Town15 | 20 | 3 | 10 |
| 合计 | 3 张地图、7 个街区 | 140 | 21 | 70 |

新增路线来自原地图的行人导航网格，每条路线抽样检查 Go2 通行宽度和过街位置。嘉定导出街面层，并将起终点设在人行道。校园沿实际起伏筛选路线。横道和交通信号能力取自地图及通行路径。社会任务包含已有的八类交互，以及侧向人流并入、前方行人驻足后重新起步、双向人流交会三类新交互。新增街区归入测试集。

**2,257 条合成布局任务**覆盖 108 个分族布局和 1 个餐馆街区，可用 UE5.9 查看路线上的行人、车辆、规则和天气。12 个合成场景族使用各自的立面尺度、窗洞深度、檐口和材质外观。加上 7 个 CARLA 原生街区的 231 条任务，合计 **116 个场景、2,488 个 Episode**。[基准清单](../benchmark/episodes.json)

## 启动与选择

```bash
# 首次准备或升级原生地图数据时执行
bash tools/visual/prepare-native-city.sh --additional-maps
bash tools/visual/run.sh
```

打开 [UI](http://127.0.0.1:8771/)。在「选任务」选择街区，任务下拉框会按标准路线、极限挑战和社会导航分组。也可以通过 URL 指定 Episode，例如 [嘉定沿街路线](http://127.0.0.1:8771/?episode=native-06-e02) 或 [校园路线](http://127.0.0.1:8771/?episode=native-07-e02)。切换地图需加载 UE 关卡。原布局使用同页的 UE5 渲染选项，独立启动可用 `bash tools/visual/run.sh --unreal-legacy`。

浏览器「写实」以实时方式输出 960×540 RGB。开始任务后，仿真按 20 Hz 推进，首帧等待和画面延迟期间仍可驾驶。模型可用 `CityNav.rendered.openLive()` 接收画面并随时发动作。Python 接入见 [社会导航实现](05-social-navigation.md)。

## 验证

```bash
node --test tests/*.test.mjs
source tools/eden/env.sh

# 已启动原生服务。逐条取原生 Episode 首帧，并对每街区检查同帧传感器。
"$EDEN_PY" tools/visual/check-native-catalog.py --all-episodes \
  --output .eden/results/full-episode-scenes/native

# 已启动原布局 UE 服务。逐条获取合成布局 Episode 的首帧。
"$EDEN_PY" tools/visual/check-rtx-catalog.py --method city-ue \
  --group episode --output .eden/results/full-episode-scenes/exact-episodes
```

逐条采样耗时取决于关卡和材质加载。原布局可用 `--group layout` 按布局抽样，或用 `--group episode --episode-prefix boulevard-01-` 分批验证。实时帧率用 `tools/visual/check-realtime-street.py` 单独测量。

本轮验收采集了 231 个原生 Episode 的首帧，并在七个街区检查 RGB、深度和 LiDAR 的步号。合成布局按场景类别抽样，并检查了八种环境和十种风格预设。

| RTX 4090 浏览器画面，960×540，20 秒 | 实测 FPS | 帧间隔 P95 |
| --- | ---: | ---: |
| 北侧横道街坊 `native-05-e02` | 25.3 | 50.2 ms |
| 嘉定酒店与沿街商铺 `native-06-e02` | 28.0 | 39.4 ms |
| 巴塞罗那大学校园 `native-07-e02` | 28.7 | 39.5 ms |

实时稳定 30 FPS 仍有差距。表中使用浏览器实际显示的 UE 帧计数。

原生地图出处与许可见 [素材来源](../assets/visual/native-city/sources.json)。
