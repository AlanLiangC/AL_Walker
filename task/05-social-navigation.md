# 原生城市与社会导航实现

后续扩展到三张原生地图，场景目录、任务数和复测入口见 [场景与 Episode 覆盖](06-scene-and-episode-coverage.md)。

2026-11-29。目标：使用机器人高度的真实城市画面训练避障、礼让、群体交互和交通规则；RTX 4090、960×540，实时 UI 以 30 FPS 为目标。这里交付的是环境、任务、评估与训练接口，没有训练好的导航策略。

## 现在从哪里打开

```bash
bash tools/visual/run.sh --native
# 浏览器：http://127.0.0.1:8771/
```

关闭以前启动的 UI 服务，再运行以上命令。默认打开原生城市中心街坊的 S01 窄道迎面会车。普通 `run.sh` 和 `--unreal` 在已准备原生包时也选择此入口。旧 URL 如果包含 `episode=boulevard-...` 会继续打开旧地图。可使用根 URL，或显式指定 `/?episode=native-01-s01`。首次画面包含 UE 启动与材质预热。开始任务后，仿真按 20 Hz 推进，画面异步返回。

打开「选任务」，在场景下拉框中选择「社会导航」可浏览 99 条社会导航 Episode。每个原生街区另有 20 条标准路线。`--unreal-legacy` 启动 UE5.9 合成布局后端。离线 HTML 使用原生街区的轻量代理，完整资产在原生 UE 后端中显示。

新机器准备：

```bash
# 需要既有项目 Python/NumPy/Pillow 运行环境、uv、pigz、Vulkan 和 NVIDIA 驱动。
bash tools/visual/prepare-native-city.sh
bash tools/social/prepare.sh
```

原生运行包压缩后约 14.1 GB，保存在 `.eden/carla/`。准备脚本校验 CARLA **1.0 / UE5.8 / Town10HD_Opt** 的发布包，再安装仓库中已经验证的导航数据。需要重新提取地图时可单独运行 `tools/visual/export-native-city.py`。发布包的 SHA256 为

`01581e8c6ef48b10094ed564129c74028ba65c10f7cd048da78d8e022881be0c`

本次选择可直接下载的 CARLA 原生后端。City Sample 的获取依赖 Epic/Fab 账号资产库。发布包和派生地图的来源与许可见 [sources.json](../assets/visual/native-city/sources.json) 和 [素材署名](../assets/visual/NOTICE.md)。

## 做了哪些变化

| 层 | 实现 | 边界 |
| --- | --- | --- |
| 写实场景 | CARLA 原始建筑、路面、围栏、树木、车辆、多人外观；UE 原生光照、天气与 AutomotiveHDRClean 相机 | 新增 1 个原生城市地图；原有 109 个布局保留，并未逐个重建为原生资产 |
| 地图与占地 | 从原始 NavMesh 提取可行走区域和道路；通过原生几何射线修正地面高度；按机器人半径追加安全边界 | 使用导航占地和高层运动学，未模拟 Go2/B2/G1 腿部动力学、接触或摔倒 |
| 交互人群 | lightsfm 衍生各向异性社会力、有限视野、静态遮挡、反应延迟、局部速度搜索、群体聚合和物理间距约束 | 是本项目的行为适配，未运行 HuNavSim ROS2 行为树；人群没有语言和高级意图推理 |
| 差异行为 | attentive、reserved、distracted、curious；期望速度、反应延迟、会车偏好、同行群体按种子复现 | 少量行人不主动感知机器人，仍受硬占地约束；机器人主动撞人仍产生碰撞 |
| 车辆与规则 | 连续闭合的原生车道路由、实际车型占地与跨路线跟驰；CityNav 统一控制车辆位置、横道相位、礼让与紧急减速 | 车辆是高层运动学，未启用另一套 Traffic Manager 或 Chaos 驾驶；不是完整机动车路口法规仿真 |
| 多模态观测 | 原始 UE RGB、深度和 LiDAR；IMU/GPS 沿用 CityNav 采样与噪声 | 原生距离观测是干净几何传感器，尚未校准真实雨雾回波、相机 ISP 和定位误差分布 |
| 训练与评价 | Gymnasium `reset/step`，分离 policy 观测与评估真值；独立社会指标及严重规则终止 | 没有提供训练完成的策略，也没有宣称已达到真实机器人部署成功率 |

所有动态体只由 **CityEngine 的 50 ms 固定步长**推进。UE 接收不可变状态，负责显示、骨骼姿态和原始几何传感器。UE 内部同步 tick 用于成像；启动、相机跳转和曝光预热不推进 CityNav 时间，不存在两套系统同时移动同一个人。

原生地图导出约 2,977 个非封闭 NavMesh 多边形；路由使用其中的人行道、过街区与可行走区域。NavMesh 已为 0.2 m 行人半径侵蚀，运行时只追加机器人半径与该值之间的差额。20 条路线按 Go2 的 0.46 m 占地和额外转向余量生成；其他体型仍需分别验证，不能由 Go2 成绩推断 B2 全部可达。地面经 `world.cast_ray` 投影，避免直接使用 Recast 量化高度造成行人悬浮。1,303 个简化物体只用于示意与遮挡诊断，不代替原生深度、LiDAR 或 NavMesh 碰撞边界。

## 任务、观测和指标

全库现在是 **110 个场景、2,200 条标准 Episode、48 条极限挑战、37 条社会任务**。标准场景划分为 train/validation/test = 72/12/26；原生地图全部属于 test，避免把同一地图的随机种子冒充空间泛化。其 8 条社会任务可用于预实验；若用这些任务训练，必须另设未见区域/地图作为最终测试。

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

任务编排验证参与者数量、整段行人路径是否可走以及信号类型。遮挡任务要求原有物体确实遮住初始视线。无法布置时返回 `unavailable`，不把墙内生成或缺失参与者的任务当作通过。当前发布的 37 条都完成布置检查；训练、验证和测试划分均覆盖全部八类能力。

`CityNav.policy` 仍只包含任务路线先验、传感器与状态；行人世界真值、未来目标、群组、反应类型不作为 policy 输入。`snapshot().social`、轨迹导出及 Gym `info['social']` 提供：

- 有方向性的个人空间侵入人秒、群体空间侵入时长和次数。
- 最近表面净间距、行人预计碰撞时间 TTC、近失碰与行人接触次数。
- 交会人数、停止时间、平均绝对加速度与 jerk。
- `nearbyHumanSlowdownPersonSeconds`：机器人附近的行人减速代理量；没有反事实对照，不能解释成机器人造成的真实延误。

机动车 TTC/PET、因果行人延误、正式死锁判别和群体拆散评价尚未实现。奖励采用进度、耗时、个人/群体空间、安全扣分与严重违规惩罚；评测保留分项值，不只报告一个合成分数。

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

原生严格闭环的 **RGB、首台深度相机和首台 2D LiDAR 在同一个 UE frame、同一个 CityNav tick 采集**，保持各自安装位。该模式显式使用当前步同步观测，成像类通道设为 20 Hz、零人工延迟，不混用默认异步成像延迟；IMU/GPS 时钟保持原定义。原生 LiDAR 不返回全局人物真值。当前原生渲染器串行处理请求，同一个 GPU 上切换不同环境会重布动态体；批量并行的纯行为训练应先使用无渲染环境。UI 中的几何示意传感器预览仍来自 WebGL 代理，训练应使用 `rendered.nativeSensors` 或上述 Python 接口。

实时 UI 以 960×540 采 RGB，使用 JPEG 94、4:4:4 和 DLSS 60%。渲染请求队列有上限，骨骼姿态按与相机的距离分级更新。严格闭环使用 PNG、DLSS 66.7%，并采集深度和 LiDAR。每个显示帧都由 UE 渲染。后端在项目运行目录生成 `Engine.ini`，使用 8 GiB 贴图池并限制远处阴影开销。独立的旁观窗口为 320×180。

## 验证与复现

```bash
node --test tests/social-navigation.test.mjs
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
