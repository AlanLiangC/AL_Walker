# 写实街区与 Episode 覆盖

## 场景和任务

| UI 中的原生街区 | 地图 | 标准 | 极限 | 社会 |
| --- | --- | ---: | ---: | ---: |
| 原生城市街区 · 中心街坊 | Town10HD_Opt | 20 | 0 | 16 |
| 西南信控街口 | Town10HD_Opt | 20 | 4 | 16 |
| 西侧沿街步道 | Town10HD_Opt | 20 | 4 | 16 |
| 东侧支路街区 | Town10HD_Opt | 20 | 3 | 15 |
| 北侧横道街坊 | Town10HD_Opt | 20 | 4 | 16 |
| 嘉定酒店与沿街商铺 | Town_C | 20 | 3 | 14 |
| 巴塞罗那大学校园 | Town15 | 20 | 3 | 15 |
| 合计 | 3 张地图、7 个街区 | 140 | 21 | 108 |

新增路线来自原地图的行人导航网格，每条路线抽样检查 Go2 通行宽度和过街位置。嘉定导出街面层，并将起终点设在人行道。校园沿实际起伏筛选路线。横道和交通信号能力取自地图及通行路径。社会任务包含侧向人流并入、停步后重新起步、行人犹豫折返、绕行交谈圈、候车与沿街排队、窄道交替通行和共享通道中的骑行者交会。新增街区归入测试集。

**2,428 条合成布局任务**覆盖 108 个分族布局和 1 个餐馆街区，可用 UE5.9 查看路线上的行人、车辆、规则和天气。12 个合成场景族使用各自的立面尺度、窗洞深度、檐口和材质外观。加上 7 个 CARLA 原生街区的 269 条任务，合计 **116 个场景、2,697 个 Episode**。[基准清单](../benchmark/episodes.json)

基准覆盖 8 种仿真环境和 10 种画面风格。使用任务原配环境时，写实渲染会读取该任务的默认风格，并应用暴雨、浓雾等环境强度。手动选择风格会覆盖默认外观。CARLA 原生街区的任务使用该后端支持的环境和风格，薄雪和暴雪任务可在合成布局中运行。记录实验时保留 Episode ID、随机种子、环境、画面风格及 `sceneDesignVersion`。

## 启动与选择

```bash
# 首次准备或升级原生地图数据时执行
bash tools/visual/prepare-native-city.sh --additional-maps
bash tools/visual/run.sh
```

打开 [UI](http://127.0.0.1:8771/)。在「选任务」选择街区，任务下拉框会按标准路线、极限挑战和社会导航分组。也可以通过 URL 指定 Episode，例如 [嘉定沿街路线](http://127.0.0.1:8771/?episode=native-06-e02) 或 [校园路线](http://127.0.0.1:8771/?episode=native-07-e02)。切换地图需加载 UE 关卡。原布局使用同页的 UE5 渲染选项，独立启动可用 `bash tools/visual/run.sh --unreal-legacy`。

浏览器「写实」以实时方式输出 960×540 RGB。开始任务后，仿真按 20 Hz 推进，首帧等待和画面延迟期间仍可驾驶。模型可用 `CityNav.rendered.openLive()` 接收画面并随时发动作。Python 接入见 [社会导航实现](05-social-navigation.md)。

## 验证与复现

下面的检查使用 `8771` 上的原生服务。合成服务可用 `bash tools/visual/run.sh --unreal-legacy --port 8788` 启动。

```bash
node --test tests/*.test.mjs
source tools/eden/env.sh

# 已启动原生服务。每个街区检查一组同帧观测。
"$EDEN_PY" tools/visual/check-native-catalog.py \
  --url http://127.0.0.1:8771 --output .eden/results/native-catalog

# 已启动原布局 UE 服务。逐条获取合成布局 Episode 的首帧。
"$EDEN_PY" tools/visual/check-rtx-catalog.py --url http://127.0.0.1:8788 --method city-ue \
  --group episode --output .eden/results/full-episode-scenes/exact-episodes

# Go2 参考控制器每隔 67 条抽取一条标准路线。
node tools/verify-benchmark.mjs '' go2 --sample=67
```

原生检查可加 `--all-episodes` 逐条取首帧，或加 `--scene native-07` 单独复测校园。合成检查可用 `--group layout` 按布局抽样，或用 `--group episode --episode-prefix boulevard-01-` 分批验证。采样耗时取决于关卡和材质加载。

浏览器跟路线测试报告实际显示的帧数、帧间隔、机器人位移和本机渲染进程 RSS。

```bash
source tools/eden/env.sh
"$EDEN_PY" tools/visual/check-realtime-street.py --url http://127.0.0.1:8771 \
  --episode native-01-e02 --follow-route --seconds 30 --min-fps 28 \
  --output .eden/results/native-route-30s
"$EDEN_PY" tools/visual/check-realtime-street.py --url http://127.0.0.1:8788 \
  --episode boulevard-01-e02 --follow-route --seconds 30 --min-fps 28 \
  --output .eden/results/ue-route-30s
```

## 本轮验收

16 项单元测试通过，包含 308 条社会任务的布置检查。标准路线抽测中，参考控制器完成 33/35 条。`waterfront-03-e20` 和 `depot-05-e18` 在人潮中超时。社会任务的全量闭环验证在运行时限内未完成。

上一版采集了当时全部 231 个原生 Episode 的首帧。本轮按街区复验了七组 RGB、深度和 LiDAR 同帧观测。合成 UE 抽检了日光、雨夜、阴天、夕照、干燥夜街和薄雪。

| RTX 4090 浏览器跟路线，960×540，30 秒 | 实测 FPS | 帧间隔 P95 | 位移 | 渲染进程 RSS 变化 |
| --- | ---: | ---: | ---: | ---: |
| CARLA `native-01-e02` | 28.29 | 50.0 ms | 6.01 m | −157 MiB |
| CARLA `native-01-e02` 另一次复测 | 24.89 | 66.5 ms | 5.92 m | −560 MiB |
| 合成 UE `boulevard-01-e02` | 29.59 | 34.7 ms | 7.19 m | +18 MiB |

CARLA 的帧率和帧间隔仍有波动。RSS 为单次窗口首尾之差。本机原始报告保存在 `.eden/results/` 下的 `citynav-native-ground-30s`、`citynav-native-route-repeat`、`citynav-ue-queue-30s` 和 `citynav-standard-final-reference.json`。

UnrealZoo 的三张地图均通过 JPEG 出图检查，DowntownWest 另验证了 PNG 与相机深度输出。DowntownWest 候选路线 `uzoo-downtownwest-r01` 在 30.03 秒内输出 795 帧，26.48 FPS。该数字为预览工具的相机回放速度。[UnrealZoo 预览命令](../README.md#unrealzoo-素材预览)

### 上一版记录

| 上一版 RTX 4090 浏览器画面，960×540，20 秒 | 实测 FPS | 帧间隔 P95 |
| --- | ---: | ---: |
| 北侧横道街坊 `native-05-e02` | 25.3 | 50.2 ms |
| 嘉定酒店与沿街商铺 `native-06-e02` | 28.0 | 39.4 ms |
| 巴塞罗那大学校园 `native-07-e02` | 28.7 | 39.5 ms |

原生地图出处与许可见 [素材来源](../assets/visual/native-city/sources.json)。
