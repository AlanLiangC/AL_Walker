# 原生城市与社会导航实现

CityNav 提供机器人高度的城市画面、社会导航任务、评估指标和训练接口，供开发避障、礼让和遵守交通规则的策略。实时界面的目标是在 RTX 4090 上以 960×540 输出 30 FPS。[场景目录与近期验收](06-scene-and-episode-coverage.md)

## 现在从哪里打开

```bash
bash tools/visual/run.sh --native
# 浏览器：http://127.0.0.1:8771/
```

默认打开原生城市中心街坊的 S01 窄道迎面会车，可用 `/?episode=native-01-s01` 显式指定。已准备原生包时，直接运行 `run.sh` 也进入此场景。若默认 HTTP 端口已占用，可传 `--port`。首帧包含 UE 启动与材质预热。开始任务后，仿真按 20 Hz 推进，画面异步返回。

打开「选任务」，在场景下拉框中选择「社会导航」可浏览 308 条社会导航 Episode。每个原生街区提供 20 条标准路线和 8 条长距离路线。`--unreal-legacy` 启动 UE5.9 合成布局后端。离线 HTML 使用原生街区的轻量代理，原生 UE 后端显示完整资产。

在新机器上准备三张原生地图和 Python 训练环境。

```bash
bash tools/eden/prepare.sh env
bash tools/visual/prepare-native-city.sh --additional-maps
bash tools/social/prepare.sh
```

CARLA **1.0 / UE5.8** 基础包约 14.1 GB，另需约 6.8 GB 的 AdditionalMaps。准备脚本在 `.eden/carla/` 下校验发布包，并安装仓库提供的导航数据。重新提取地图可运行 `tools/visual/export-native-city.py`。基础包的 SHA256 为

`01581e8c6ef48b10094ed564129c74028ba65c10f7cd048da78d8e022881be0c`

本次选择可直接下载的 CARLA 原生后端。City Sample 的获取依赖 Epic/Fab 账号资产库。发布包和派生地图的来源与许可见 [sources.json](../assets/visual/native-city/sources.json) 和 [素材署名](../assets/visual/NOTICE.md)。

## 做了哪些变化

| 层 | 实现 | 边界 |
| --- | --- | --- |
| 写实场景 | CARLA 原始建筑、路面、围栏、树木、车辆、行人外观，以及 UE 原生光照、天气与 AutomotiveHDRClean 相机 | Town10HD_Opt、Town_C 和 Town15 共提供 7 个原生街区 |
| 地图与占地 | 从原始 NavMesh 提取可行走区域和道路；通过原生几何射线修正地面高度；按机器人半径追加安全边界 | 使用导航占地和高层运动学，未模拟 Go2/B2/G1 腿部动力学、接触或摔倒 |
| 交互人群 | lightsfm 衍生各向异性社会力、有限视野、静态遮挡、反应延迟、局部速度搜索、群体聚合和物理间距约束 | 是本项目的行为适配，未运行 HuNavSim ROS2 行为树；人群没有语言和高级意图推理 |
| 差异行为 | attentive、reserved、distracted、curious。期望速度、反应延迟、会车偏好和同行群体按种子复现。遇到停住的机器人时，行人可尝试从可通行的一侧绕开 | 行人感知受视野、遮挡和反应延迟约束，所有行人均受物理间距约束 |
| 车辆与规则 | 连续闭合的原生车道路由、实际车型占地与跨路线跟驰；CityNav 统一控制车辆位置、横道相位、礼让与紧急减速 | 车辆是高层运动学，未启用另一套 Traffic Manager 或 Chaos 驾驶；不是完整机动车路口法规仿真 |
| 多模态观测 | 原始 UE RGB、深度和 LiDAR；IMU/GPS 沿用 CityNav 采样与噪声 | 原生距离观测是干净几何传感器，尚未校准真实雨雾回波、相机 ISP 和定位误差分布 |
| 训练与评价 | Gymnasium `reset/step`，分离 policy 观测与评估真值；独立社会指标及严重规则终止 | 没有提供训练完成的策略，也没有宣称已达到真实机器人部署成功率 |

所有动态体只由 **CityEngine 的 50 ms 固定步长**推进。UE 接收不可变状态，负责显示、骨骼姿态和原始几何传感器。UE 内部同步 tick 用于成像；启动、相机跳转和曝光预热不推进 CityNav 时间，不存在两套系统同时移动同一个人。

原生路线使用地图 NavMesh 中的人行道、过街区与可行走区域。每个街区的 20 条标准路线均检查了 Go2 通行宽度和过街位置。其他体型的可达性需要单独验证。行人地面高度来自导航数据，原生车辆在渲染时用 `world.cast_ray` 测量路面与 OpenDRIVE 的高度差，并按车道段缓存校正值。简化物体用于离线示意与遮挡诊断。

## 任务、观测和指标

全库有 **116 个场景、2,320 条标准路线、56 条长距离路线、69 条极限挑战和 308 条社会任务**。训练、验证、测试分别包含 72、12、32 个场景，七个原生街区均属于测试集，其社会任务共 108 条。下表列出中心街坊的部分任务。[Episode 清单](../benchmark/episodes.json)

| ID | 任务 |
| --- | --- |
| `native-01-s01` | 窄道迎面会车 |
| `native-01-s02` | 同向跟随与超越 |
| `native-01-s03` | 交叉人流协商 |
| `native-01-s04` | 同行群体绕行 |
| `native-01-s05` | 候车排队通行 |
| `native-01-s06` | 遮挡后行人出现 |
| `native-01-s07` | 信控横道与来车 |
| `native-01-s08` | 无灯横道安全间隙 |

18 类社会交互按各街区的道路和横道条件编排，包含停步后重新起步、犹豫折返、交谈圈绕行和骑行者会车。布置检查覆盖参与者数量、整段行人路径和需要的横道类型。遮挡任务要求物体遮住初始视线。无法布置时返回 `unavailable`。当前 308 条任务通过布置检查。

`CityNav.policy` 仍只包含任务路线先验、传感器与状态；行人世界真值、未来目标、群组、反应类型不作为 policy 输入。`snapshot().social`、轨迹导出及 Gym `info['social']` 提供：

- 有方向性的个人空间侵入人秒、群体空间侵入时长和次数。
- 最近表面净间距、行人预计碰撞时间 TTC、近失碰与行人接触次数。
- 交会人数、停止时间、平均绝对加速度与 jerk。
- `nearbyHumanSlowdownPersonSeconds`：机器人附近的行人减速代理量；没有反事实对照，不能解释成机器人造成的真实延误。

`group-cut` 记录穿行同行或交谈群体，`personal-space` 记录高速侵入行人个人空间。两者在各自速度条件持续满足 0.35 秒时扣分。奖励考虑任务进度、耗时、个人及群体空间和交通违规，评测可分别读取这些分项指标。机动车 TTC/PET、因果行人延误、正式死锁判别和群体拆散评价尚未实现。

## Python 训练接口

```bash
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH"
"$EDEN_PY" tools/social/check-env.py
```

```python
import numpy as np
from services.social import CityNavSocialEnv

# 快速行为训练，不需要 GPU；训练集社会任务可用 boulevard-01-s01 等。
env = CityNavSocialEnv(episode="boulevard-01-s01", ticks=1)
obs, info = env.reset(seed=1729)
obs, reward, terminated, truncated, info = env.step(
    np.array([0.2, 0.0, 0.0], dtype=np.float32))  # throttle, turn, brake
# 将自己的 PPO / SAC / 模仿学习策略接在这里。
env.close()

# 原生 RGB + LiDAR；提前启动上面的 --native 服务。
env = CityNavSocialEnv(episode="native-01-s01", method="city-native",
                      endpoint="http://127.0.0.1:8771")
obs, info = env.reset(seed=1729)
assert obs["rgb"].shape == (540, 960, 3)
env.close()
```

数值观测包括 LiDAR 361 槽及 mask、IMU 6 维、GPS 4 维、路线 64×2 及 mask；未配置或未送达的通道由 mask/有效位区分。端点启用后增加原生 RGB；显式配置 depth 时增加 144×256 的米制深度。

长距离任务按顺序判定必经点。浏览器策略观测中的 `mission.checkpoints` 提供必经点坐标，`mission.nextCheckpoint` 为下一个必经点的零基索引。完成全部必经点后，索引等于数组长度。Gymnasium 的 `info.checkpointProgress` 提供已通过数量和总数。

原生严格闭环的 **RGB、首台深度相机和首台 2D LiDAR 在同一个 UE frame、同一个 CityNav tick 采集**，保持各自安装位。该模式显式使用当前步同步观测，成像类通道设为 20 Hz、零人工延迟，不混用默认异步成像延迟；IMU/GPS 时钟保持原定义。原生 LiDAR 不返回全局人物真值。当前原生渲染器串行处理请求，同一个 GPU 上切换不同环境会重布动态体；批量并行的纯行为训练应先使用无渲染环境。UI 中的几何示意传感器预览仍来自 WebGL 代理，训练应使用 `rendered.nativeSensors` 或上述 Python 接口。

原生实时界面以 960×540 采集 RGB，使用 JPEG 94 和 4:4:4 色度采样。实时预览及同步传感器模式均将相机内部渲染比例设为 100%，并关闭运动模糊和景深。严格闭环使用 PNG，并可采集同帧深度和 LiDAR。原生步态速度随行人位移调整，近景车辆同步车轮滚动、转向和车身姿态。后端生成的 `Engine.ini` 使用 8 GiB 贴图池，旁观窗口为 320×180。

浏览器根据网络传输时间限制在途请求数量，服务端通过 `Server-Timing` 单独记录队列等待。近期帧率、帧间隔和内存结果见验收页。[场景覆盖与验收](06-scene-and-episode-coverage.md#既有性能与覆盖验收)

## 验证与复现

```bash
node --test tests/*.test.mjs
node tools/benchmark-manifest.mjs benchmark/episodes.json
# 参考控制器是带真值的保守回归工具，不是训练出的导航策略。
node tools/verify-benchmark.mjs native
node tools/verify-benchmark.mjs native --social

source tools/eden/env.sh
"$EDEN_PY" tools/visual/check-renderer-entry.py --url http://127.0.0.1:8771 \
  --output .eden/results/native-city/entry
"$EDEN_PY" tools/visual/check-realtime-street.py --url http://127.0.0.1:8771 \
  --episode native-01-s01 --seconds 60 --windows 10 --output .eden/results/native-city/soak-day
PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH" "$EDEN_PY" tools/social/check-env.py \
  --endpoint http://127.0.0.1:8771 --output .eden/results/native-city/gym
```

## 2026-11-29 版本的历史实测

2,285 条任务均通过重置检查。六项专项测试覆盖交互避让、确定性、观测隔离、社会指标、任务编排和车辆跟驰。109 个旧布局的代表路线通过回归检查，8 个原生社会任务均通过 960×540 首帧检查。新地图 20 条标准路线在移除动态参与者后全部可达。有动态参与者时，参考控制器完成 15 条，另外 5 条等待超时。同一控制器在 8 条原生社会任务中完成 1 条，见 `social-reference.json`。

同一台 RTX 4090 上，使用 `native-01-s01` 的浏览器键盘输入测试 960×540 实时预览。测试从按住前进键 3 秒后开始统计，窗口内机器人可能遇障停下。验收线为平均至少 29.5 FPS，帧间隔 P95 不超过 50 ms。

| 环境 | 统计时长 | 平均帧率 | 帧间隔 P95 | 验收 |
| --- | ---: | ---: | ---: | --- |
| 晴天 | 60 s | 29.96 FPS | 38.4 ms | 通过 |
| 雨夜 | 30 s | 29.52 FPS | 38.9 ms | 通过 |
| 干燥夜景 | 30 s | 28.95 FPS | 49.8 ms | 帧率低于验收线 |

早期晴天耐久测试包含十个 60 秒窗口，窗口间重置。平均 **29.90 FPS**，最低窗口 **29.76 FPS**，窗口帧间隔 P95 最大 **38.6 ms**。仿真时间与墙钟时间之比约 1.001，原生 RSS 从 7,032 降到 6,770 MiB，无页面错误。

Gymnasium 的 30 步同帧检查通过，覆盖原生 RGB、深度和 361 束 LiDAR。严格 PNG 全传感器闭环实测 **7.83 步/秒**，中位 **133.8 ms/步**，P95 **136.6 ms/步**，包括采集、传输和解析时间。策略推理会额外占用时间。

`.eden/results/native-city/` 保留测试截图及原始帧记录。三档画面和闭环数据位于 `delivery-day/`、`delivery-rainy-night/`、`delivery-dry-night/` 和 `delivery-gym/`。8 个原生任务的截图位于 `social-render-smoke/`，耐久记录位于 `soak-day/`。
