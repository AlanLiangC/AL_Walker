# CityNav 街区画质升级

UE5 Lumen 与 Omniverse RTX 共用新的 OpenUSD 场景资产。原有布局的两种渲染后端换用了立体窗框、门洞、檐口、树木与街具，并增加了路缘石和分区铺装。道路磨损、砖块和混凝土使用各自的纹理、法线和粗糙度。RTX 白天环境光引入实拍 HDRI，UE5 使用天空和方向补光，并在呈现首帧前处理 USD 材质和贴图。

餐馆街区 `bistro-01` 使用完整的 1,296 个网格，包括铺路石、立面凹凸、树木、护栏、灯具、标牌和街边露台。CityNav 在网格上采样地表高度，提取 150 个障碍轮廓，并定义弯道路网和可通行路径。交通支持双向跟车，路径规则包含信控、无灯礼让、停牌和露台慢行。离线原画使用同一地表采样和障碍轮廓生成轻量代理网格。 [Bistro 原始模型](https://developer.nvidia.com/orca/amazon-lumberyard-bistro) · [Poly Haven 住宅模块](https://polyhaven.com/a/modular_urban_apartments_facade)

## 启动与复测

```bash
bash tools/visual/run.sh --unreal --photo-gpu 3
```

打开 [CityNav 并排入口](http://127.0.0.1:8771/?edenCompare=1)。该入口预选餐馆街区，在同一「写实闭环」下拉框可选 UE5 Lumen、RTX 交互光追或 RTX 路径追踪。

```bash
source tools/eden/env.sh
node tools/verify-benchmark.mjs bistro go2
"$EDEN_PY" tools/visual/check-junction.py --method city-ue --episode bistro-01-e02 --domain outdoor --look daylight --actions 32 --output "$CITYNAV_EDEN_ROOT/results/streets/ue-loop"
"$EDEN_PY" tools/visual/check-junction.py --method city-rtx --episode bistro-01-e02 --domain outdoor --look daylight --actions 32 --output "$CITYNAV_EDEN_ROOT/results/streets/rtx-loop"
```

三个机型 Go2、B2、G1 均通过新街区的 20 条路线。原有 2,160 条标准路线和 48 条极限路线也通过 Go2 回归。新街区是独立的测试场景，原路线配置和划分可用旧清单逐条核对。 [Go2 回归](../.eden/results/streets/go2-regression.json) · [极限路线回归](../.eden/results/streets/extreme-regression.json)

UE5 和 RTX 交互光追均通过了 110 个布局的出图检查。每个引擎各输出 133 张验收图，覆盖 8 种环境、10 个外观预设、经典城区的 4 条任务路线和 1 个自定义种子。另检查了闯红灯、停牌未停稳和无灯横道未礼让的处罚。 [UE5 出图记录](../.eden/results/streets/verified/catalog-city-ue/catalog.json) · [RTX 出图记录](../.eden/results/streets/verified/catalog-city-rtx/catalog.json) · [违规探针](../.eden/results/streets/verified/rule-probe.json)

## 画面与时延

两种实时后端分别通过网页键盘前进、转向、暂停回起点和 32 次机载 RGB 动作。原画和写实图像的步号一致，旧观测被拒绝。同一动作序列在 RTX 路径追踪模式复跑后，仿真终态一致。近景探针通过了红绿灯颜色检查。 [原画和 UE5 同屏](../.eden/results/streets/verified/loop-city-ue/keyboard.png) · [UE5 与 RTX 路径追踪的同轨迹视频](../.eden/results/streets/verified/loop-city-ue/ue-vs-rtx-path.mp4)

在单张 RTX 4090 上测试餐馆街区的 `bistro-01-e02`，输出为 960×540。以下是热机后浏览器提交动作到获得下一张 PNG 的时延。

| 后端 | 中位数 | P95 |
| --- | ---: | ---: |
| UE5 Lumen | 50.4 ms | 58.8 ms |
| RTX 交互光追 | 41.0 ms | 45.5 ms |

UE5 首次载入完整街区时需初始化编辑器、导入纹理并准备材质，冷启动首帧约 40 秒。旧布局的路网和建筑布置仍影响街道密度，行人和车辆仍能看到仿真模型的痕迹。 [新旧同机位对照](../.eden/results/streets/verified/before-after.jpg) · [餐馆街区三种渲染](../.eden/results/streets/verified/bistro-renderers.jpg) · [实测数据](../.eden/results/streets/verified/summary.json)

### UE5 材质校准

餐馆街区原始 USD 的 132 个表面共用金属度 0.40、粗糙度约 0.30。UE5 在场景载入时按石材、木材、布料、植被、玻璃和金属设置相应参数，并按环境湿度调整路面粗糙度。白天采用现有 HDRI 天光，并降低补光的镜面高光。阴天、日落、雨夜和两个街区视角都实际出图。 [相同机位的新旧 UE5 画面](../.eden/results/ue-look/before-after.jpg)

在同一张 RTX 4090 上以 960×540 连续发送同一组仿真状态。每种环境各计 32 次请求。固定轨迹白天回帧 P95 从 122 ms 变为 110 ms，雨夜从 148 ms 变为 77 ms。另测的暗部调色和锐化在白天样本的 P95 为 152 ms。默认采用材质和布光校准。 [固定轨迹数据](../.eden/results/ue-look/comparison.json)

最终配置通过了餐馆街区的键盘、暂停回起点、逐步 RGB 和信号灯回归。32 次浏览器动作到 PNG 的中位数为 58.3 ms，P95 为 66.4 ms。 [浏览器验收数据](../.eden/results/ue-look/accepted/loop/closed-loop.json)

### 用 ImageGen 目标图校准 UE5

在餐馆街区 `bistro-01-e02` 用同一 Go2 机位采集白天和雨夜原始帧，再用内置 ImageGen 生成两张照片风格目标图。机器人光心离地 0.66 m，水平视场 70°。选取两幅图共有的立面、铺装和植被区域，用亮度分位数与色度中位数评价参数。生成图里的石缝、灯光和植物细节有偏移，因此按区域比较。 [白天目标图](../.eden/results/ue-imagegen/reference/day.png) · [雨夜目标图](../.eden/results/ue-imagegen/reference/rain.png) · [原始提示词](../.eden/results/ue-imagegen/reference/prompts.json)

白天分别调两侧的补光强度、方位、曝光和暗部响应。雨夜用原资产中 33 处挂灯和壁灯的空间位置布光，调整灯光发射、湿铺装和路缘的粗糙度。两个外观都校准了黑漆铁栏的反照率和粗糙度。参数与灯具位置跟随仓库保存，`UE5 Lumen` 的白天和雨夜预设在启动时读取。反射试验使用同一雨夜动作序列，选用原分辨率的 Lumen 反射。 [参数](../assets/visual/ue-bistro-look.json) · [反射实测](../.eden/results/ue-imagegen/reflection-trials/results.json)

实际 UE5 出图的区域色差白天从 9.92 降到 7.08，雨夜从 8.08 降到 6.70。与目标图的主要差距仍在立面风化、植被和湿路反光。另在 `bistro-01-e03` 采集了新机位，检查阴天、日落、干燥夜间和非 Bistro 布局可正常切换。 [三列同机位对照](../.eden/results/ue-imagegen/comparison.jpg) · [出图记录](../.eden/results/ue-imagegen/selected/output.json)

用 RTX 4090 以 960×540 分别验证两种外观。两个网页用例均完成键盘前进和转向、暂停回起点以及 32 次按帧交互。原画与 UE 帧步号一致，红绿灯测试通过，同动作复跑得到相同仿真终态。白天动作到画面中位数 64.6 ms、P95 106.0 ms，雨夜中位数 71.9 ms、P95 127.1 ms。 [白天闭环](../.eden/results/ue-imagegen/loop/day/closed-loop.json) · [雨夜闭环](../.eden/results/ue-imagegen/loop/rain/closed-loop.json)

## 资产与迁移

`assets/visual/street-kit/` 包含运行所需的 USD 和纹理，约 633 MiB。引擎与运行缓存保存在项目盘。外部资产路径使用 USD 相对引用。正常启动读取本地文件。素材来源与许可证见 [素材说明](../assets/visual/NOTICE.md)。

将资产放到同项目下另一目录，用 OpenUSD 实际检查了 9 份资产的 358 个纹理绑定。所有引用都解析到了移动后的目录。离线 HTML 也已验证可加载餐馆街区并重置 Go2。

需要重新制作资产时，用 `tools/visual/fetch-street-assets.py` 下载 Poly Haven 素材，把输入和输出目录交给 Blender 后台脚本 `tools/visual/build-street-kit.py`。完整餐馆街区由 `tools/visual/build-bistro-district.py` 从原始 GLB 导出 `assets/visual/street-kit/bistro/exterior.usdc` 和 `src/bistro-ground.mjs`。
