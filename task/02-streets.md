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

### UE5 传感器、材质与天气优化

独立 SceneCapture 显式启用 TAA，保留跨帧状态，在切换场景时重置历史，并关闭传感器景深。相机位置同时送给纹理流送器；道路、铺装、立面和叶片使用的一小组纹理在采集期间保持驻留，空闲后释放驻留要求。运行分辨率保持 960×540，Lumen 和反射沿用 Epic 级配置。

Bistro 中剩余的 BC3/BC5 DDS 在首次使用时转换为缓存 PNG，解决 UE 纹理工厂拒绝导入的问题。叶片恢复 Alpha 裁剪和双面属性，并使用共享的 Two Sided Foliage 材质。铺装保留原 UV 和法线，增加按世界坐标采样的粗糙度变化。路缘、铺装及灰泥五类材质保留原始 2K 贴图；ImageGen 另生成铺装和灰泥的静态颜色贴图，提示词和绑定清单位于 `assets/visual/street-kit/bistro/appearance/`。非二次幂图像由 UE 在构建纹理时缩放并生成 mip 链，维持原有 UV 范围。

内置 ImageGen 的输出包括 [白天参考图](../.eden/results/ue-quality-v2/reference/day.png)、[雨夜参考图](../.eden/results/ue-quality-v2/reference/rain.png) 和 [参考图提示词](../.eden/results/ue-quality-v2/reference/prompts.json)。实际材质使用 [铺装颜色图](../assets/visual/street-kit/bistro/appearance/slate-paving.png)、[灰泥颜色图](../assets/visual/street-kit/bistro/appearance/limestone-plaster.png) 和 [材质提示词](../assets/visual/street-kit/bistro/appearance/prompts.json)。这些文件作为静态资产使用。

白天降低多方向补光与暗部提升，调整黑漆、叶片和车身材质；普通城区也使用已导入的 HDRI 天光。雨夜最多让附近一处新增灯具投射阴影，距离排序带有滞后以减少切换。雨雪的初始种子仅在载入时写入实例数据，运动改由 GPU 材质计算，时间来自 `tick * 0.05`；相机位置、风速、下落速度和循环体积保留原有定义。暂停、回到起点和轨迹重放不依赖引擎的墙钟时间。

检查实际 USD 材质和同轨迹性能：

```bash
source tools/eden/env.sh
PYTHONPATH="$CITYNAV_EDEN_ROOT/junction/usd:$PYTHONPATH" "$EDEN_PY" tools/visual/check-unreal-assets.py
"$EDEN_PY" tools/visual/check-unreal-quality.py --url http://127.0.0.1:8771 --output "$CITYNAV_EDEN_ROOT/results/ue-quality"
```

性能脚本保存相机、种子和固定动作对应的 `states.json`。配对复测时将同一文件传给 `--states`，每种环境默认预热 8 帧，再测两轮各 49 帧；出图和统计保存在输出目录。`Server-Timing` 中的 `renderReadback` 包括渲染等待与同步回读，不能当作独立 GPU pass 时间。需要重新提取原始近景贴图时，运行 `tools/visual/prepare-ue-details.py` 并传入原始 Bistro GLB。

单张 RTX 4090、960×540 的固定轨迹 HTTP 回帧对照如下，每项前后各 98 帧。首次载入和预热不计入表内，PNG 编码及传输计入。

| 场景 | 原版中位数 / P95 | 优化后中位数 / P95 |
| --- | ---: | ---: |
| Bistro 白天 | 50.1 / 56.5 ms | 49.6 / 57.3 ms |
| Bistro 雨夜 | 58.8 / 162.6 ms | 57.8 / 128.1 ms |
| Bistro 第二机位 | 51.0 / 57.1 ms | 51.7 / 58.7 ms |
| 普通城区 | 41.1 / 48.9 ms | 40.9 / 49.4 ms |

雨夜多次复测的尾延迟有波动；材质与天气优化主要保住了中位耗时，并未消除同步回读的慢帧。表中雨夜选用一处新增灯具阴影的最终配置。 [原版数据](../.eden/results/ue-quality-v2/baseline/results.json) · [优化后数据](../.eden/results/ue-quality-v2/accepted/results.json) · [一处灯具阴影数据](../.eden/results/ue-quality-v2/one-shadow/results.json) · [最终参数](../.eden/results/ue-quality-v2/one-shadow/settings.json) · [实际 UE 前后对照](../.eden/results/ue-quality-v2/comparison.png)

资产检查验证了 284 个有效贴图引用、6 类裁剪叶片材质和 53 个双面网格。最终版本完成 133 项出图，覆盖 110 个布局、8 种环境、10 种外观、4 条经典路线及自定义种子；2,232 条 Episode 的渲染元数据校验通过。 [资产检查](../.eden/results/ue-quality-v2/assets/validation.json) · [全量出图](../.eden/results/ue-quality-v2/catalog-final/catalog.json) · [第二机位与普通城区对照](../.eden/results/ue-quality-v2/comparison-layouts.png)

最终浏览器验收中，白天和雨夜均通过键盘、暂停回起点、32 次按帧动作、旧观测拒绝、同动作重放终态一致和红绿灯切换检查。动作到画面中位数分别为 66.0 / 69.1 ms，P95 为 114.9 / 103.2 ms；该闭环按图像亮度决定转向，轨迹不同于固定状态性能回放。 [白天闭环](../.eden/results/ue-quality-v2/browser/final-day/closed-loop.json) · [雨夜闭环](../.eden/results/ue-quality-v2/browser/rain/closed-loop.json)

### 普通城区补做与 UI 渲染器标识

上一轮的 133 项检查验证了布局、环境和风格可出图，并不表示每个场景都完成了独立的美术升级。Bistro 获得了专门的材质和贴图处理，普通城区当时主要调整天光和纹理流送。通过普通 `run.sh` 手动选择 UE5 后仍觉得主干道变化不明显，原因在于这部分改动范围不足。

本轮以 `boulevard-01-e02`、晴天户外为同机位验收对象，补做使用 street-kit 的普通城区：商业、公交、医院、市场和作业区空地采用铺装，保留已有树木周围的树池；公园等布局继续保留绿地。UE 住宅灰泥共享材质增加稳定的建筑色调差异和墙脚积灰；玻璃采用低粗糙度不透明反射，沿用已有室内遮挡。普通铺装随干湿环境调整粗糙度。调整无阴影补光、天光和白天曝光，避免多方向镜面补光。

实际检查外观图片后，进一步修正普通阴天、雨后和薄雪外观无主光时的曝光与柔光强度，降低蓝色瑞利散射并增加米氏散射，使阴天天空与照明一致。薄雪通过共享 UE 材质显式混合雪色与原地面，保留原 UV 和法线，并沿用现有道路、铺装和草地不同的覆盖系数；实际降雪环境的覆盖更厚。此修改不增加后处理或额外绘制通道。

树冠由原始 glTF 的 30,250 个连通叶簇生成卡片，保留叶片分布与 UV，通过现有颜色图裁剪空白区域。新树共 61,582 个三角形，原树约 55,000 个；清除未引用顶点后 USD 约 4.7 MiB。所有实例共享模型与纹理。原始树木文件保留，运行资产由 `street-kit/manifest.json` 指向新树。重建命令为 `PYTHONPATH="$CITYNAV_EDEN_ROOT/junction/usd:$PYTHONPATH" "$EDEN_PY" tools/visual/prepare-street-canopy.py`。

UE 场景首次导入时，在材质编译之后重新提出纹理驻留要求，并等待这一小组地面、墙面和叶片纹理完成流送。避免 UI 停在起点时长期显示低清 mip；后续帧继续沿用限时驻留。此等待仅发生在切换场景时。

UI 左下角显示当前实际画面的渲染器；等待 UE 首帧期间仍标明 WebGL。`run.sh --unreal` 自动选择 UE，普通 `run.sh` 保留手动选择，并且两种入口都会在本地 UE 源码更新时重编译模块。根目录和 dist HTML 已重新构建。WebGL 和实景扫描路径本轮仅增加渲染器标识，未套用 UE 的材质升级。

建筑仍复用三种住宅模块，行人也仍使用原有离散步态。这次补做覆盖共享资产和材质，不能代替每个街区的建筑类型、街道密度和商业立面设计。

在同一 RTX 4090 上以 960×540 回放同一组 98 帧，主干道 HTTP 回帧中位数从 40.96 ms 变为 44.63 ms，P95 从 54.85 ms 变为 63.92 ms，均排除冷启动并包含 PNG 编码和传输。该次测量中位耗时增加 3.67 ms（约 9%），前一次复测为 41.03 ms；尾延迟有波动，不能推算所有布局的性能。 [实际 UE 同机位对照](../.eden/results/ue-boulevard-v3/comparison.png) · [配对统计](../.eden/results/ue-boulevard-v3/comparison.json) · [完整原始数据](../.eden/results/ue-boulevard-v3/final-verified/results.json)

实际浏览器验证了 UE 自动启动、原画与 UE 手动切换、阴天外观切换、显式原画入口及重新构建的离线 HTML。主干道 20 条 Go2 Episode 全部通过。新树通过 UV、法线和材质分区完整性检查，原树源文件哈希与 Git LFS 一致。 [浏览器检查](../.eden/results/ue-boulevard-v3/browser-final/entry.json) · [UE 起点 UI](../.eden/results/ue-boulevard-v3/browser-final/ue-boulevard.png) · [树木检查](../.eden/results/ue-boulevard-v3/assets/canopy-validation.json)

普通城区材质与资产版完成 133 项出图，覆盖 110 个布局、8 种环境、10 种风格和 4 条经典路线。随后补校阴天与薄雪，并在最终版本重测了全部 8 种环境和 10 种风格。最终主干道浏览器完成键盘、暂停回起点、32 次按帧动作、旧观测拒绝、同动作重放及信号灯切换；动作到画面中位数为 51.8 ms、P95 为 58.7 ms。出图覆盖与逐场景美术升级仍须区分。 [布局出图](../.eden/results/ue-boulevard-v3/catalog/catalog.json) · [最终环境与外观复测](../.eden/results/ue-boulevard-v3/styles-accepted/catalog.json) · [十种风格实图](../.eden/results/ue-boulevard-v3/styles.png) · [最终闭环](../.eden/results/ue-boulevard-v3/loop-final/closed-loop.json)

## 资产与迁移

`assets/visual/street-kit/` 包含运行所需的 USD 和纹理，约 690 MiB。引擎与运行缓存保存在项目盘。外部资产路径使用 USD 相对引用。正常启动读取本地文件。素材来源与许可证见 [素材说明](../assets/visual/NOTICE.md)。

将资产放到同项目下另一目录，用 OpenUSD 实际检查了 9 份资产的 358 个纹理绑定。所有引用都解析到了移动后的目录。离线 HTML 也已验证可加载餐馆街区并重置 Go2。

需要重新制作资产时，用 `tools/visual/fetch-street-assets.py` 下载 Poly Haven 素材，把输入和输出目录交给 Blender 后台脚本 `tools/visual/build-street-kit.py`。完整餐馆街区由 `tools/visual/build-bistro-district.py` 从原始 GLB 导出 `assets/visual/street-kit/bistro/exterior.usdc` 和 `src/bistro-ground.mjs`。
