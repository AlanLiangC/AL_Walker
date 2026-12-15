# AL_Walker · CityNav 与 CoCo

CityNav 模拟机器人在人车混行街区中的长程导航。机器人需要在路口识别信号，遇到行人和自行车时让行，绕过占道物，并沿任务提供的引导到达终点。

**当前策略为 CoCo v105**，采用 Code-Only-as-Policy（CoaP）架构。Studio、CityNav 批量评测和 ABotN-Bench 使用同一套 [34 项技能](nav_cap/skills/evolved/skill_registry.json)与[决策核心](nav_cap/harness/policy_engine.py)。代码中的方法名为 `coap`。默认策略直接执行代码技能，在线控制无需启动语言模型。

## 全量评测

| 基准 | 任务数 | 成功条件 | SR | SPL |
| --- | ---: | --- | ---: | ---: |
| CityNav v5 Test | 500 | 安全到达 | 33.60% | 33.50% |
| ABotN PointBench Outdoor | 225 | 0.5 m 内到达，碰撞少于 3 次 | 89.78% | 86.26% |
| ABotN PointBench Indoor | 240 | 0.5 m 内到达且零碰撞 | 88.75% | 74.57% |
| ABotN POIBench | 163 | 给定入口坐标，2 m 到达阈值 | 96.32% | 93.74% |

CityNav 覆盖全部三种引导。v105 安全到达 168/500，CNI 为 54.62。原生地图的静态碰撞仍是主要短板。各基准使用各自的成功判据，上表将 SPL 统一显示为百分比。

[分组成绩与版本对照](docs/coap_benchmark_report.md) · [CityNav 38 个配置](docs/results/citynav_test.csv) · [ABotN 逐任务结果](docs/results/abotn_v105_tasks.csv) · [计分方法](docs/citynav_navigation_baselines.md#4-citynav-指标与排名)

## 启动与评测

从仓库根目录运行。以下命令适用于已准备好资源的 Linux 节点。新环境先看 [CityNav 安装与渲染](docs/citynav_studio.md)或 [ABotN 依赖与数据路径](docs/abotn_bench.md)。

### 交互运行

```bash
bash scripts/studio_ctl.sh start all --no-vllm
bash scripts/studio_ctl.sh status
```

打开 [CoaP Studio](http://127.0.0.1:8790/) 运行单条任务，观察传感器、激活技能和候选轨迹。[CityNav 渲染服务](http://127.0.0.1:8771/)支持手动驾驶。使用语言模型策略时可运行 `bash scripts/studio_ctl.sh start`。离线浏览器演示见 [index.html](index.html)。

### CityNav

```bash
bash scripts/run_citynav_8gpu.sh --dry-run
bash scripts/run_citynav_8gpu.sh --smoke --gpu-ids 0
bash scripts/run_citynav_8gpu.sh
```

短测在独立目录运行 8 条验证任务，每条最多 10 步。全量入口使用八卡、Go2、电影光照和逐步同步时钟。重复同一命令可续跑。v105 的结果位于 `.eden/results/citynav_coap_v105_test/report/leaderboard.md`。多模型评测使用 [run_full_benchmark.sh](scripts/run_full_benchmark.sh)。

### ABotN-Bench

```bash
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH"
"$EDEN_PY" -m scripts.run_abotn_benchmark --dry-run
"$EDEN_PY" -m scripts.run_abotn_benchmark
```

默认使用所有可见 GPU，每卡两个进程。运行器自动启动独立的 3DGS 渲染服务，按场景分配任务。v105 的分集结果写入 `.eden/results/abotn_bench/coap_v105_full/summary.json`。交互调试可另用 `bash scripts/abotn_ctl.sh start` 和 [ABotN Studio](http://127.0.0.1:8792/)。

## 项目导航

| 任务 | 文档 | 代码与数据 |
| --- | --- | --- |
| 配置渲染、光照、驾驶或传感器 | [仿真器与 Studio 手册](docs/citynav_studio.md) | [渲染工具](tools/visual/) · [仿真逻辑](src/) · [素材许可](assets/visual/NOTICE.md) |
| 了解 2,800 条任务的划分与引导 | [CityNav v5 基准](docs/citynav_benchmark_v5.md) | [任务清单](benchmark/episodes.json) |
| 开发技能或检查安全制动 | [CoCo 架构与技能清单](docs/coap_architecture.md) | [策略](nav_cap/) · [配置](configs/nav_cap_default.yaml) · [技能](nav_cap/skills/) |
| 接入基线和重算指标 | [CityNav 方法与计分](docs/citynav_navigation_baselines.md) | [基线](nav_baselines/) · [计分器](nav_cap/eval/benchmark_metrics.py) |
| 运行 3DGS 跨场景评测 | [ABotN-Bench 协议](docs/abotn_bench.md) | [适配器](abotn_bench/agents/coap_agent.py) · [运行器](scripts/run_abotn_benchmark.py) |
| 复核版本演进 | [街区与会车回归](docs/citynav_street_validation.md) · [历史消融](docs/coap_ablations.md) | [逐任务核验](scripts/audit_citynav_pairs.py) · [结果](docs/results/) |
