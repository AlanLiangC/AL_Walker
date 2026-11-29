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

UE5「写实」实时显示街景、实际帧率和画面延迟。点「开始任务」后，仿真按 20 Hz 推进，首帧还在加载时也可以驾驶。地图标出路线和过街状态，运行指标显示剩余时间、路线、安全分和当前速度。「事件与社会指标」可展开查看详细记录。

## Episode 统计

任务选择器提供 **116 个场景、2,488 个基准 Episode**。

| 划分 | 场景 | 标准路线 | 极限挑战 | 社会导航 | Episode 合计 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 训练 | 72 | 1,440 | 22 | 14 | 1,476 |
| 验证 | 12 | 240 | 9 | 8 | 257 |
| 测试 | 32 | 640 | 38 | 77 | 755 |
| **合计** | **116** | **2,320** | **69** | **99** | **2,488** |

同一场景的全部任务属于同一划分。基准场景包含 108 个合成城市布局、1 个餐馆街区、7 个 CARLA 原生街区。原生街区来自 Town10HD_Opt、嘉定 Town_C 和巴塞罗那大学校园 Town15，提供 **231 个测试 Episode**，其中标准路线 140 条、极限挑战 21 条、社会导航 70 条。

[Episode 清单](benchmark/episodes.json) 记录 ID、划分、随机种子、路线点、时限和横道类型。可用 `node tools/benchmark-manifest.mjs benchmark/episodes.json` 重新导出，原生街区和批量验证命令见 [场景与 Episode 覆盖](task/06-scene-and-episode-coverage.md)。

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

更多技术资料见 [历史渲染与闭环测试](task/02-rendered-loop.md)、[合成布局 UE5 实现](task/03-urban-rebuild.md) 和 [素材来源及许可](assets/visual/NOTICE.md)。
