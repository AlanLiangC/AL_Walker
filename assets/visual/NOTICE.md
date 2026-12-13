# CityNav 光线追踪素材

- Asphalt、paver 和环境光素材是 Poly Haven 的 [Aerial Asphalt 01](https://polyhaven.com/a/aerial_asphalt_01)、[Concrete Pavers](https://polyhaven.com/a/concrete_pavers) 和 [Kloofendal 48d Partly Cloudy (Pure Sky)](https://polyhaven.com/a/kloofendal_48d_partly_cloudy_puresky)。[CC0 许可](https://polyhaven.com/license)
- `sedan-e30.glb` 源自 Martin Trafas 的 [FREE BMW M3 E30](https://sketchfab.com/3d-models/free-bmw-m3-e30-ac3c7013434e403e8faff87948caf422)。使用 Auto Atlas 提供的 [GLB 衍生文件](https://github.com/ahnuchen/auto-atlas/blob/master/public/models/free_bmw_m3_e30.glb)，解开 Meshopt 压缩。CityNav 渲染时将其适配到原车辆尺寸、朝向和颜色。[CC BY 4.0 许可](https://creativecommons.org/licenses/by/4.0/)
- `delivery-van.glb` 源自 tevy 的 [High-Roof Delivery Van，v1 LOD1](https://tevy.dev/models/delivery-van)。解开 Meshopt 压缩并移除栅格控制图未使用的 BasisU 贴图。这两种车辆的衍生网格位于 `vehicles/`。[CC0 1.0 许可](https://creativecommons.org/publicdomain/zero/1.0/)
- `vehicles/` 新增 tevy 的 [SUV](https://tevy.dev/models/suv)、[Hatchback](https://tevy.dev/models/hatchback) 和 [Family Sedan](https://tevy.dev/models/family-sedan)。前两款使用 v1 LOD0，第三款使用 v1 LOD1。按载具代理统一尺寸、拆分车灯和车漆，并添加格栅与虚构号牌。[下载地址与校验值](vehicles/sources.json) · [CC0 1.0 许可](https://creativecommons.org/publicdomain/zero/1.0/)
- `casual-walker.glb` 源自 tevy 的 [Casual Walker，v1 LOD1](https://tevy.dev/models/casual-walker)。解开 Meshopt 和 BasisU，`casual-walker.f32.gz` 保存标准站姿和八个步行周期姿势。[CC0 1.0 许可](https://creativecommons.org/publicdomain/zero/1.0/)
- `concrete_wall_006_*_1k.jpg` 是 Poly Haven 的 [Concrete Wall 006](https://polyhaven.com/a/concrete_wall_006) 漫反射和法线贴图。[CC0 许可](https://polyhaven.com/license)
- `grass_ground_*_1k.jpg` 是 Poly Haven 的 [Grass Ground](https://polyhaven.com/a/grass_ground) 漫反射和法线贴图。[CC0 许可](https://polyhaven.com/license)
- `storefront/bistro-corner.usdz` 使用 Amazon Lumberyard 的 [ORCA Bistro](https://developer.nvidia.com/orca/amazon-lumberyard-bistro)。CityNav 从 [GLB 转换版本](https://github.com/yamayuski/babylon-lumberyard-bistro/tree/96b9ea240f779c99f475d928e6037e60e7c4692b) 提取街角建筑，缩小纹理并将三轴尺寸归一化，方便按现有街区的建筑边界部署。[CC BY 4.0 许可](https://creativecommons.org/licenses/by/4.0/)
- `street-kit/bistro/` 使用 Amazon Lumberyard 的 ORCA Bistro 外景，由 CityNav 将 GLB 转换为 OpenUSD、缩小贴图，并从网格提取路面和障碍轮廓。CityNav 另行布置可通行路线、横道、信号和交通流。[Amazon Lumberyard Bistro](https://developer.nvidia.com/orca/amazon-lumberyard-bistro) · [GLB 转换版本](https://github.com/yamayuski/babylon-lumberyard-bistro/tree/96b9ea240f779c99f475d928e6037e60e7c4692b) · [CC BY 4.0 许可](https://creativecommons.org/licenses/by/4.0/)
- `street-kit/bistro/details/` 保留五类近景材质的原始 2K 贴图；`appearance/` 的铺装和灰泥颜色贴图由内置 ImageGen 基于上述 Bistro 材质生成，提示词保存在同目录 `prompts.json`。它们沿用原网格、UV 和法线，作为静态资产加载。
- `street-kit/` 的三种住宅由 Poly Haven Modular Urban Apartments Facade 的窗框、墙面、门洞与檐口组装。植被是简化后的 Tree Small 02，其他模型来自 Modular Street Seating、Metal Trash Can、Street Lamp 02 和 Potted Plant 02。[住宅模块](https://polyhaven.com/a/modular_urban_apartments_facade) · [树木](https://polyhaven.com/a/tree_small_02) · [CC0 许可](https://polyhaven.com/license)
- `street-kit/tree-canopy.usdc` 是 Tree Small 02 的叶片卡片衍生模型：按原始 glTF 中连通叶簇的位置和 UV 重建树冠，保留原纹理以及 `tree.usdc` 的简化树干和枝条。由 `tools/visual/prepare-street-canopy.py` 重建；原始树木 USD 保留。
- `street-kit/surfaces/` 与 `street-kit/skies/` 使用 Poly Haven 的 Worn Asphalt、Concrete Pavement 02、Brick Pavement 04 和 Overcast Soil Pure Sky。[CC0 许可](https://polyhaven.com/license)
- `urban-kit/` 的建筑由 CityNav 按米制尺寸生成并按街块和材质合批，墙面使用 Poly Haven 的 [Brick Wall 10](https://polyhaven.com/a/brick_wall_10) 与 [Concrete Wall 008](https://polyhaven.com/a/concrete_wall_008)。新树冠由 [Island Tree 01](https://polyhaven.com/a/island_tree_01) 简化枝干并重建叶片卡片，原始下载地址和 SHA256 保存在 `urban-kit/sources.json`。[CC0 许可](https://polyhaven.com/license)
- `urban-kit/treeStreet.usdc`、`treeStreet2.usdc`、`grove.usdc` 由现有 [Island Tree 01](https://polyhaven.com/a/island_tree_01) 和 [Island Tree 02](https://polyhaven.com/a/island_tree_02) 生成，保留树干和原叶片材质，按空间分组抽取树冠面片。[CC0 许可](https://polyhaven.com/license)
- `urban-kit/marquees.png` 与 `backwalls.png` 是 CityNav 自制的矢量店招与室内立面图集，使用 `tools/visual/build-shop-art.py` 排版和光栅化。橱窗陈列、雨篷、棕榈、灯笼、帆船和灯塔由 `streetscape.py` 建模。旧版 `shop-interiors.png` 由 ImageGen 生成，仅为历史版本保留，v5 合成街区不再引用。
- `people/` 的 16 种成人外观与基础步态来自 [Microsoft Rocketbox](https://github.com/microsoft/Microsoft-Rocketbox)。每种外观包含 24 个步行姿态和一个站立姿态。CityNav 为其中 8 种外观另制交谈手势，并用 Male_Adult_06 的骨骼和自制车架烘焙了 24 个骑行姿态。[来源版本及转换参数](people/sources.json) · [MIT 许可及版权声明](people/LICENSE.md)


## 原生城市与社会导航

- 原生后端使用 [CARLA 1.0](https://carla.org/2026/11/17/release-1.0/) 的 UE5.8 Linux 发布包、Town10HD_Opt、车辆和行人。CARLA Simulator，Computer Vision Center (CVC)，Universitat Autonoma de Barcelona (UAB)。官方区分 **MIT 代码**和 **CC-BY 的 CARLA 专属资产**，UE 及其他集成分别保留各自条款：[许可说明](https://github.com/carla-simulator/carla/blob/ue58-dev/README.md#licenses)。代码许可副本见 [CARLA-MIT.txt](licenses/CARLA-MIT.txt)。完整运行包保留在 `.eden/carla/release`，不作为本仓库源码分发。
- [native-city/sources.json](native-city/sources.json) 固定下载地址、大小、SHA256 和出处。`src/native-city-map.mjs` 是本项目从原始 OpenDRIVE、行人 NavMesh、几何射线与场景对象中提取的派生导航数据；坐标转换为本项目的米制 X/Z 平面，裁取导航区域并重建路线、过街区和诊断代理。原始建筑和材质没有转存为程序化网格，运行时由 CARLA 原生关卡渲染。
- 嘉定使用 CARLA 1.0 官方 AdditionalMaps 中的 Town_C，巴塞罗那大学校园使用基础包中的 Town15。仓库保存裁取后的导航、地表高度、显式横道和车辆路径，运行时从官方包加载完整材质和网格。[Town_C](https://carla-ue5.readthedocs.io/en/latest/map_town_c/) · [Town15](https://carla-ue5.readthedocs.io/en/latest/map_town15/)
- `src/social-navigation.mjs` 的各向异性行人相互作用计算改写自 [robotics-upo/lightsfm](https://github.com/robotics-upo/lightsfm)，审计版本 `b30327cca189af2fb90443a5d0040cceb46d7195`，BSD-3-Clause，完整版权与许可见 [lightsfm-BSD-3-Clause.txt](licenses/lightsfm-BSD-3-Clause.txt)。有限视野、反应延迟、速度候选、物理间距约束与任务编排是本项目的适配；未引入 HuNavSim ROS2 运行时。

## UnrealZoo 素材预览

- `unrealzoo/` 中的 JSON 来源于 UnrealZoo 3.1.1 的 DowntownWest、JapanTrainStation_Optimised 和 SuburbNeighborhood_Day。CityNav 将 UnrealCV 导出的可达点转换为米制坐标，生成供预览的候选路线。地图、纹理和角色在共享 UE5.7 运行包中加载。`unrealzoo-gym` 的 Apache 2.0 许可适用于该工具代码，包内地图和模型适用各自来源的条款。[导出清单](unrealzoo/manifest.json) · [预览用法](../../README.md#unrealzoo-素材预览)
