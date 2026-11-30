# 写实街区与 Episode 覆盖

## 场景和任务

| UI 中的原生街区 | 地图 | 标准 | 长距离 | 极限 | 社会 |
| --- | --- | ---: | ---: | ---: | ---: |
| 原生城市街区 · 中心街坊 | Town10HD_Opt | 20 | 8 | 0 | 16 |
| 西南信控街口 | Town10HD_Opt | 20 | 8 | 4 | 16 |
| 西侧沿街步道 | Town10HD_Opt | 20 | 8 | 4 | 16 |
| 东侧支路街区 | Town10HD_Opt | 20 | 8 | 3 | 15 |
| 北侧横道街坊 | Town10HD_Opt | 20 | 8 | 4 | 16 |
| 嘉定酒店与沿街商铺 | Town_C | 20 | 8 | 3 | 14 |
| 巴塞罗那大学校园 | Town15 | 20 | 8 | 3 | 15 |
| 合计 | 3 张地图、7 个街区 | 140 | 56 | 21 | 108 |

新增路线来自原地图的行人导航网格，每条路线抽样检查 Go2 通行宽度和过街位置。嘉定导出街面层，并将起终点设在人行道。校园沿实际起伏筛选路线。横道和交通信号能力取自地图及通行路径。社会任务包含侧向人流并入、停步后重新起步、行人犹豫折返、绕行交谈圈、候车与沿街排队、窄道交替通行和共享通道中的骑行者交会。新增街区归入测试集。

**2,428 条合成布局任务**覆盖 108 个分族布局和 1 个餐馆街区，可用 UE5.9 查看路线上的行人、车辆、规则和天气。12 个合成场景族使用各自的立面尺度、窗洞深度、檐口和材质外观。加上 7 个 CARLA 原生街区的 325 条任务，合计 **116 个场景、2,753 个 Episode**。[基准清单](../benchmark/episodes.json)

基准覆盖 8 种仿真环境和 10 种画面风格。使用任务原配环境时，写实渲染会读取该任务的默认风格，并应用暴雨、浓雾等环境强度。手动选择风格会覆盖默认外观。CARLA 原生街区的任务使用该后端支持的环境和风格，薄雪和暴雪任务可在合成布局中运行。记录实验时保留 Episode ID、随机种子、环境、画面风格及 `sceneDesignVersion`。

## 导航与画面审计

| 维度 | 当前覆盖 | 主要缺口 |
| --- | --- | --- |
| 社会规则 | 308 条社会任务覆盖 18 种交互，原生 108 条覆盖其中 16 种。包括迎面错行、超越、横向人流、并入、群体、排队、遮挡、礼让、信控、停步折返、骑行会车等。 | 靠右是行人行为偏置，排队任务有队列与个人空间但无排队次序判分。原生缺少专用自行车道、施工禁区和人工护导等可执行语义。原生拥挤使用背景行人密度，合成任务才有按编排横穿的人流。 |
| 路线难度 | 原生 140 条旧标准路线中位 73 米和 2 次转弯，其中 68 条无横道。合成标准路线中位 154 米和 5 次转弯。新增原生长路线中位 188 米，跨度 81–280 米，有 3–14 次转弯和 2–4 个必经点。40 条长路线经过横道，单条最多 5 处。 | 路线是任务提供的参考折线。路上受阻时，策略负责局部避让与重规划。嘉定和校园长路线沿已验证的人行道，未加入未标定的过街点。 |
| 街区布局 | 12 个合成场景族调整路网、支路和广场，并配置街边设施。另有单独布置的餐馆街区，以及 3 张 CARLA 地图中的 7 个原生街区。 | 108 个合成布局共享程序化生成方法和不少资产。7 个原生街区中 5 个来自同一张 Town10HD_Opt，城市形态的独立来源仍有限。 |
| 动作监管 | 20 Hz 推进并限制动作输入。接触会记录并回退位移。信号、停车、横穿、限速、占用车道、施工/装卸区、未礼让及侵入群体和个人空间会按规则记录。到终点还需安全分至少 70、无严重事件，并在长路线中按序通过必经点。 | 行为判定多用几何范围、相对方向和持续时间。无信号横道使用近处车辆与航向判断，未估算完整的到达冲突时间。 |

长路线使用原地图 NavMesh，按不超过 4 厘米的间隔检查 Go2 占地、地面高差与横道合法性。任务选择、地图、闭环状态和清单都记录必经点。原有 Episode ID 继续可用。

Town10 的长路线连接多处横道与沿街转弯。嘉定的 8 条路线约 97–245 米，覆盖沿街商铺和酒店周边。校园的 8 条路线约 81–87 米，转弯和实际地形起伏构成主要难度。

### 写实风格抽检

固定机位获取了合成 UE 的 10 种风格和 CARLA 的 9 种可用风格，每帧 960×540。下表为画面观察，样帧可用于比较色调、材质和能见度。真实传感器噪声、夜间曝光及动态天气需要独立校准。

| 风格 | 固定机位样帧观察 |
| --- | --- |
| 自然日光 | 两个后端的近景纹理与阴影都清晰，色调自然。 |
| 正午硬光 | 直射对比与硬边阴影明显，最容易辨认路面和道路使用者。 |
| 阴天柔光 | 两个后端的阴影都变柔，立面层次可辨。 |
| 雨后湿路 | CARLA 湿路反光偏均一，有镜面感。合成 UE 的抽检机位与阴天较接近。 |
| 清晨薄雾 | 合成 UE 的远景雾化明显，CARLA 在抽检机位的雾化较淡。 |
| 金色夕照 | 合成 UE 暖色较明显，CARLA 的背阴街面主要表现为亮度下降。 |
| 蓝调暮色 | 冷色和局部灯光能区分暮色，暗部细节有限。 |
| 街灯雨夜 | 合成 UE 可见雨丝和光斑。CARLA 的湿路高光出现明显颗粒。 |
| 暖色夜街 | 和雨夜的路面光泽有差异，灯光外的深暗区域仍较多。 |
| 冬日薄雪 | 合成 UE 有轻微覆白，积雪和湿路的材质差异偏弱。CARLA 未提供薄雪。 |

本机样帧保存在 `.eden/results/citynav-navigation-audit/`。骑行会车中土黄色自行车已加入渲染角色白名单，合成任务 `market-09-s17` 写实首帧复测通过。

### 长路线验收

18 项测试通过。56 条路线全部通过 Go2 几何与必经点检查。移除动态参与者后，参考控制器完成 56/56 条。保留交通时，对七个街区的 `e21` 各跑一次，参考控制器完成东侧支路和嘉定两条，另外五条等待超时，其中四条已通过全部必经点。该参考控制器沿给定折线行驶，遇阻会等候，缺少绕行能力。

七个街区的 `e21` 都取得了 960×540 RGB、深度和 LiDAR 同帧观测。中心街坊晴天跟路线 30 秒实测 29.99 FPS、帧间隔 P95 37.4 ms、行进 23.4 米。闭环与性能原始记录在本机结果目录中的 `reference/`、`final-native-catalog/` 和 `long-route-browser/`。

## 启动与选择

```bash
# 首次准备或升级原生地图数据时执行
bash tools/visual/prepare-native-city.sh --additional-maps
bash tools/visual/run.sh
```

打开 UI 后，在「选任务」选择街区，任务下拉框会按标准路线、长距离路线、极限挑战和社会导航分组。也可通过 URL 指定 Episode。切换地图需加载 UE 关卡。原布局独立启动可用 `bash tools/visual/run.sh --unreal-legacy`。[中心街坊长路线](http://127.0.0.1:8771/?episode=native-01-e21) · [嘉定沿街长路线](http://127.0.0.1:8771/?episode=native-06-e21) · [校园长路线](http://127.0.0.1:8771/?episode=native-07-e21)

浏览器「写实」以实时方式输出 960×540 RGB。开始任务后，仿真按 20 Hz 推进，首帧等待和画面延迟期间仍可驾驶。模型可用 `CityNav.rendered.openLive()` 接收画面并随时发动作。Python 接入见 [社会导航实现](05-social-navigation.md)。

## 验证与复现

下面的检查使用 `8771` 上的原生服务。合成服务可用 `bash tools/visual/run.sh --unreal-legacy --port 8788` 启动。

```bash
node --test tests/*.test.mjs
source tools/eden/env.sh

# 已启动原生服务。每个街区检查一组同帧观测。
"$EDEN_PY" tools/visual/check-native-catalog.py \
  --url http://127.0.0.1:8771 --extended --output .eden/results/native-extended

# 地图数据更新后重新生成长路线及清单。
node tools/visual/generate-native-extended.mjs
node tools/benchmark-manifest.mjs benchmark/episodes.json

# 已启动原布局 UE 服务。逐条获取合成布局 Episode 的首帧。
"$EDEN_PY" tools/visual/check-rtx-catalog.py --url http://127.0.0.1:8788 --method city-ue \
  --group episode --output .eden/results/full-episode-scenes/exact-episodes

# Go2 参考控制器每隔 67 条抽取一条标准路线。
node tools/verify-benchmark.mjs '' go2 --sample=67

# 单独评估原生长路线，可用完整 ID 选择一条。
node tools/verify-benchmark.mjs native-06-e21 go2 --extended
```

原生检查传入 `--extended --all-episodes` 可取 56 条长路线的首帧，或用 `--scene native-07` 单独复测校园。合成检查可用 `--group layout` 按布局抽样，或用 `--group episode --episode-prefix boulevard-01-` 分批验证。采样耗时取决于关卡和材质加载。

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

## 既有性能与覆盖验收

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
