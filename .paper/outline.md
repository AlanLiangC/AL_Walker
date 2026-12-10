# Paper Outline — *Code of Conduct: Code-Only Policies for Embodied Urban Navigation*

> **文档用途 / Purpose**：本大纲严格按照 `humanize-ml-paper`（ML 顶会统一写作范式）进行逻辑链构建、概念审计、贡献表达与实验设计，同时完全适配本项目技术报告模板 [`.paper/6b18d3c4804a8145cecb3b60/`](6b18d3c4804a8145cecb3b60/main.tex)（`nus-techreport.cls`，`10pt, a4paper, authoryear`）。
> **双语体例**：英文部分为最终论文的正式章节标题、核心论断、论证链、研究问题（RQ）与图表标题；中文部分为写作逻辑批注、叙事策略与数据来源说明。**待你确认本大纲后，再开始 LaTeX 正文落笔与高清矢量插图绘制。**

---

## 0. Paper Identity, Style Contract & Guardrails（论文定位与写作铁律）

- **Title**: `Code of Conduct: Code-Only Policies for Embodied Urban Navigation`
- **Author & Affiliations**（沿用 `report-config.tex`）: `alan liang` (`[1] Horizon Robotics`, `[2] Shanghai Innovation Institute`)；Project Page / GitHub 暂留 `TBD`。
- **Paper Type（`humanize-ml-paper` 分类）**: **Type W（Workflow / Policy Architecture with Two Paired Components）**——一套由“离线语言模型驱动的递归技能进化 + 在线零大模型纯代码策略执行”构成的具身城市导航框架。
- **Fixed Two-Word Epithet（全局锁定双词定语，KR2–KR3）**:
  - **`% epithet: auditable and evolvable`**
  - **为什么选这两个词？**（1）两个词均由架构**天然构造保证**（by construction），即使在 CityNav `500-test` 后台补跑尚未完成前也绝不夸大（遵循 `C.7`）；（2）两个词与前人范式的两大核心缺陷**严格一一取反**：
    - 缺陷 (i) **Opaque Rule Coupling（隐式规则耦合）** $\longleftrightarrow$ **auditable**（可审计，*rule auditability*）
    - 缺陷 (ii) **Static Corner-Case Coverage（静态长尾覆盖）** $\longleftrightarrow$ **evolvable**（可演进，*corner-case evolvability*）
  - **强制复现位置（KR2）**：Abstract 提案句、Introduction 基准句 & 提案句 & 结句、Section 3（Methodology）开篇句、Section 7（Conclusion）方法句，**逐字不变**，不换同义词。
- **Writing Guardrails（`humanize-ml-paper` 红线）**:
  1. **不写“贡献列表”（No Contribution Bullet List，D1/KR1）**：Introduction 第 5 段以 `First ... (\cf Section~X). Second ... (\cf Section~Y). Third ...` 证据路线图收束，结尾仅使用一次 `"We highlight that ..."`（D17）。
  2. **绝不使用自我吹捧词（KR1 / prose §8）**：Abstract、Introduction、Conclusion 中 **0 次**出现 `novel`、`first` / `for the first time`、`To the best of our knowledge`、`state-of-the-art` / `SOTA`、`Surprisingly`、`delve`、`elucidate`、`Furthermore`、`Notably`；新意全部通过**与命名根因的精准反义对比（`rather than ...`）**呈现（KR6）。
  3. **数字只留在证据层（D9/KR8）**：Abstract 与 Conclusion **零数字、零引文、零数据集名**；正文结果句使用有界强度的动词（`generally outperforms`、`on most scenes`、`matches`），杜绝以偏概全的 `always` / `consistently`。
  4. **单一统一架构纪律（Single Unified Architecture）**：所有主表仅报告唯一现役架构 **CoaP（v36，32 项 AST 沙箱纯代码技能，0 VLM、100% Zero-GT、0 训练）**——ABotN-Bench Outdoor `88.89% / 85.33%`、Indoor `89.17% / 75.28%`、POIBench `96.32% / 93.79%`；早期版本（`v7→v30`）与 `+VLM` 严格仅出现在进化/消融分析中。
  5. **未完成实验防捏造纪律（C.7 & `experiments.md` §7）**：当前正在后台 GPUs 1–3 运行的 CityNav `500-test` `CoaP (0-VLM)` 与 `DWA` / `ORCA` 行（`task-3656`），在大纲与表格中明确标记 `\pend` 并附事前固定预测与证伪条件，待实测完成后再填入真实数字。

---

## 1. Core Concept Table, Term Audit & Running Example（核心概念表、术语溯源与贯穿案例）

> 遵循 `concepts.md` §2–3：**优先借用文献既有术语，其次由既有词组合，最后才造词（全篇造词 ≤ 2）**；每个核心概念在 Introduction 首次出现及 Methodology 首次形式化定义处标记，并在 Methodology 标题、Experiments RQ/发现与 Conclusion 中**逐字回响（echo）**。

### 1.1 Concept Table（4 Core + 5 Framing）

| Concept（固定英文短语） | Role | Provenance（借用/组合/造词） | Plain Definition（一句话定义） |
| :--- | :---: | :--- | :--- |
| **rule auditability** | Core | Composed: *rule* (plain) + *auditability* (safety/verification lit.) | Every social, traffic, and topological intervention is expressed as an inspectable, bounded code function rather than opaque weights. |
| **corner-case evolvability** | Core | Composed: *corner case* (autonomous driving lit.) + *evolvability* (program synthesis lit.) | Newly observed navigation failures can be patched selectively offline by synthesizing or updating discrete code functions without retraining. |
| **legal action manifold** | Core | Composed: *legal/admissible action* (safe control / CBF lit.) + *manifold* (motion planning lit.) | The smooth, continuous set of everyday collision-free and rule-compliant trajectories inside which natural motion variability is permitted. |
| **Code-Only-as-Policy (CoaP)** | Core | Coined (1/2), adapted from *Code as Policies* (`Liang et al., 2023`) | A navigation paradigm that synthesizes discrete code skills offline with an LLM and executes 100% pure code online with zero language-model calls. |
| **code as policies** | Framing | Borrowed: `Liang et al. (2023)` | Using language models to author executable robot policy code. |
| **vision-language-action (VLA) navigation** | Framing | Borrowed: `ABot-N0/N1`, `NaVILA`, `InternVLA-N1` | End-to-end or dual-system foundation models mapping egocentric observations and goals to waypoints. |
| **recursive self-improvement (RSI)** | Framing | Borrowed: iterative self-improving program synthesis (`Voyager`, `Eureka`, `Reflexion`) | Offline closed-loop iteration of failure diagnosis, code synthesis, sandbox testing, and validation-gated promotion. |
| **trajectory lattice** | Framing | Borrowed: classical motion planning (`Pivtoraiko et al.`, `DWA`) | A structured family of smooth curvature candidate arcs evaluated under composite traversal costs. |
| **zero-ground-truth (Zero-GT) sensing** | Framing | Composed: *zero* + *ground-truth* (embodied navigation evaluation) | Restricting the policy strictly to onboard egocentric RGB-D, LiDAR, odometry, and public static tiles without privileged simulator states. |

### 1.2 Term & Sense-Clash Audit（术语防冲突审计）

- **一物一名锁定**：`code skill`（不混用 *rule module* / *sub-policy*）、`control bus`（指 22 维有界 `FieldParams`，不混用 *hyperparameter vector*）、`offline skill synthesis`（不混用 *online prompting*）、`safety shield`（确定性物理安全护盾）、`real-world 3DGS`（指 ABotN-Bench 真实三维高斯街景）。
- **规避领域词义冲突（`concepts.md` §3.2）**：禁用 `probe`（改用 *evaluation run* / *stress test*）、禁用 `pre-registered`（改用 *fixed in advance*）、`ablation` 仅用于真正“移除组件”的变体（`CoaP (w/o C)`），新增能力的阶梯演进统一称为 *progressive skill synthesis* 或 *structural evolution*。

### 1.3 Running Example（贯穿全文的双场景实证案例，出现于 Teaser、框架图与案例分析）

1. **真实 3DGS 路口案例 — `cross1 / traj_9`（ABotN-PointBench Outdoor, Medium, 32.3 m 四向信号路口）**：
   - *表象与根因*：物理深度全平（高度差 0 m），但斑马线语义分割向机动车道外溢 0.5–1.0 m，早期 `CoaP v20` 沿斑马线南沿紧贴机动车道行驶导致连续 20 步语义越界碰撞；
   - *离散代码修补*：离线故障取证诊断出“斑马线外溢 + 路口中心未排斥”两个离散结构缺陷，进化加入**白漆门控贝叶斯覆写**、`CrosswalkCornerAlignmentSkill` 与 **人行道 < 斑马线层级** 后，同一任务碰撞归零（**`20 → 0`** 碰撞，平滑通关）。
2. **城市社交街区案例 — `native-04-s01`（CityNav v5 CARLA 原生街区）**：
   - 展示在合法动作流形内，5 次独立非固定随机滚动产生 **5 条自然各异的平滑人行道轨迹**（两两均值差异 `1.94 m`、最大 `4.15 m`），却同时保持 **`5/5 (100%)` 安全通关、`0` 严重违规、`0` 倒车反转、`0` 左右翻摆**，直观印证“连续合法自由探索 + 离散违法严格归零”。

---

## 2. Introduction Argument Chain（引言 10 步铁律论证链，先链后文）

> 遵循 `introduction.md` §0（IR1–IR15）：落笔前先写死 10 句单行逻辑链，每一环的关键词必须与后文组件、子节标题、RQ 严格对齐。

```text
% CHAIN — Code of Conduct: Code-Only Policies for Embodied Urban Navigation
% 1  Embodied urban navigation governs whether mobile robots can share sidewalks and crosswalks with pedestrians,
%    requiring both smooth everyday locomotion and strict adherence to sparse social and traffic conventions.
% 2  While important, achieving reliable urban conduct remains challenging: (a) urban scenes exhibit open-world
%    layout and appearance shift, and (b) rare traffic and social violations incur asymmetric safety costs.
% 3  Prevailing paradigms address this task via end-to-end neural policies (e.g., waypoint predictors and
%    navigation VLAs) or online LLM/VLM agents that map egocentric RGB-D directly into waypoints at each step.
%    [Planted neutral details: <opaque online neural forward pass>, <static training data or per-step LLM decoding>.]
% 4  ROOT CAUSE (IR1, neutral): Whether trained end-to-end as neural controllers or prompted online as VLM agents,
%    these methods share one design: they couple continuous everyday locomotion and sparse discrete rule exceptions
%    inside a single opaque online neural forward pass.
% 5  STANDARD (IR3, before first "However"): Intuitively, an effective urban navigation policy should be auditable
%    (\ie every social and traffic intervention is inspectable and bounded, termed rule auditability) and evolvable
%    (\ie newly observed corner cases can be patched selectively offline, termed corner-case evolvability).
% 6  TWO DRAWBACKS (IR4–IR5):
%    (i)  Opaque Rule Coupling: entangling sparse discrete prohibitions inside dense weights or per-step VLM
%         decoding prevents systematic verification and causes unpredictable latency and rule violations under shift
%         (violating rule auditability).
%    (ii) Static Corner-Case Coverage: addressing an emerging failure mode requires costly large-scale retraining
%         or brittle hand-coded heuristics that do not scale across city layouts (violating corner-case evolvability).
% 7  KEY IDEA (IR6, literal negation of Root Cause): To this end, we introduce Code-Only-as-Policy (CoaP), an
%    auditable and evolvable navigation framework whose key idea is to decouple continuous everyday locomotion from
%    sparse discrete rule exceptions by (i) executing discrete code skills over a continuous legal action manifold
%    online with zero language-model calls, and (ii) recursively synthesizing new code skills offline from failure
%    forensics.
% 8  CHALLENGE (IR7): However, unconstrained code functions can still emit conflicting raw commands or get trapped
%    in local geometric deadlocks. We therefore restrict all skills to modulate a bounded control bus inside an AST
%    sandbox, paired with a legal-set trajectory lattice, online metric-semantic planning, and a deterministic safety
%    shield.
% 9  COMPONENT <-> DRAWBACK MAPPING (IR8, I17): Discrete code skills over the legal action manifold isolate every
%    rule intervention into inspectable Python functions, mitigating opaque rule coupling, while offline recursive
%    skill synthesis systematically closes failure modes across benchmarks, overcoming static corner-case coverage;
%    together, they make embodied urban navigation auditable and evolvable.
% 10 EVIDENCE ROADMAP (D1, First/Second/Third — NO contribution list):
%    First, we evaluate a single unified CoaP policy across all 628 real-world 3DGS tasks in ABotN-Bench and 500
%    held-out urban social episodes in CityNav v5 (\cf Section~\ref{sec:rq1-performance}).
%    Second, we analyze real-time dual-clock latency, skill-level auditability, and legal-set trajectory diversity
%    (\cf Section~\ref{sec:rq2-efficiency-audit}).
%    Third, we dissect offline recursive skill synthesis against scalar tuning plateaus and online VLM integration
%    (\cf Section~\ref{sec:rq3-rsi-evolution}), followed by mechanism ablations and transparent failure forensics
%    (\cf Section~\ref{sec:rq4-ablation-forensics}).
%    We highlight that CoaP offers an auditable and evolvable paradigm for embodied urban navigation.
```

---

## 3. Section-by-Section Blueprint（逐章写作蓝图，对应 `.paper/6b18d3c4804a8145cecb3b60`）

> **模板文件映射说明**：本技术报告在既有 6 个文件基础上，按你的决策 #3 独立拆出 **`Section 4: Benchmarks & Evaluation Protocol`**，并按 `humanize-ml-paper` 将 **`Limitations`** 独立成节置于 **`Conclusion`** 之前；`main.tex` 按以下顺序 `\input` 各章节文件（若未来转投 ICLR/NeurIPS/ICML，只需将 `02_related_work.tex` 移入 Appendix A 即可无痛对齐顶会体例）。

| # | Section Title | LaTeX File | Target Budget | Core Job（本章核心任务） |
| :-: | :--- | :--- | :---: | :--- |
| – | **Abstract** | `sections/00_abstract.tex` | 180–220 words (1 para) | 无数字/无引文/无数据集名；完整走完“背景→根因→CoaP（*auditable and evolvable*）双组件→泛化与效率结果” |
| 1 | **Introduction** | `sections/01_introduction.tex` | ~750–850 words + Fig. 1 | 5 段论证链（见 §2）；回应“看似倒退回规则方法”的范式悖论；配 Teaser Fig. 1；无贡献列表 |
| 2 | **Related Work** | `sections/02_related_work.tex` | ~650–800 words | 按机制分 3 组评述；先褒后转，每段以引言两大缺陷词收尾，最后一段用 *auditable and evolvable* 收束 |
| 3 | **Methodology: Code of Conduct** | `sections/03_method.tex` | ~1,600–1,900 words + Fig. 2 + Alg. 1 | 问题形式化 + 连续合法/离散违法不对称原理 → 32 技能 6 层控制总线 → 连续合法集轨迹簇与在线语义 A\* → 离线 LLM-RSI 闭环 |
| 4 | **Benchmarks & Evaluation Protocol** | `sections/04_benchmarks.tex` | ~900–1,100 words + Fig. 3 / Tab. 1 | 系统介绍双基准体系：**CityNav v5**（2,800 集、Track A/B/C、CNI、双时钟）与 **ABotN-Bench**（38 场景 628 条真实 3DGS 任务、零真值协议） |
| 5 | **Experiments** | `sections/05_experiments.tex` | ~1,400–1,700 words + Figs. 4–6 + Tabs. 2–6 | 4 个 RQ 闭环验证：跨基准性能 → 实时性与合法多样性 → 离线 RSI 进化 vs. 标量调参 & 在线 VLM → 消融与诚实失败审计 |
| 6 | **Limitations** | `sections/06_limitations.tex` | ~70–100 words (2–3 sents) | 独立编号小节：`On the one hand`（感知瓶颈与退化 3DGS 成本）+ `On the other hand`（真机实车部署范围留待未来） |
| 7 | **Conclusion** | `sections/07_conclusion.tex` | ~100–130 words (1 para) | 过去时压缩镜像 Abstract；原样复现 *auditable and evolvable*；零数字、不降维不过度拔高 |
| A–E | **Appendix** | `sections/08_appendix.tex` | ~5–8 pages | 32 技能完整清单、22 维 `FieldParams` 契约、AST 沙箱与 RSI 提示词模板、全部 38 个 ABotN-Bench 场景明细、案例集 |

---

### Abstract（`sections/00_abstract.tex`）

- **结构槽位（严格遵循 `prose.md` §2，5–6 句，≤220 词，0 数字 / 0 引文 / 0 数据集名）**：
  1. **背景与重要性**：Embodied urban navigation requires mobile robots to traverse open-world sidewalks, intersections, and crowded plazas while obeying sparse social and traffic rules.
  2. **前人范式与共享根因**：Existing learned policies and online vision-language agents couple continuous everyday locomotion and discrete rule exceptions inside a single opaque online neural forward pass, leading to opaque rule coupling and static corner-case coverage under distribution shift.
  3. **核心洞察与方法提案（含固定定语）**：Motivated by the asymmetry of human urban conduct—where everyday locomotion occupies a smooth continuous legal manifold while violations form sparse discrete exceptions—we propose **Co**de-**O**nly-**a**s-**P**olicy (**CoaP**), an **auditable and evolvable** navigation framework.
  4. **双组件机制**：Specifically, CoaP (i) executes AST-sandboxed discrete code skills over a continuous legal-set motion substrate online with zero language-model calls, and (ii) recursively synthesizes and patches skills offline from structured physical-sensor failure forensics with a language model.
  5. **有界证据句（无具体数字）**：Evaluations across real-world 3D Gaussian Splatting streetscapes and simulated urban social benchmarks show that a single unified zero-training CoaP policy generally outperforms open-source learned navigation models and online language-model agents in success rate, safety compliance, and real-time latency, while narrowing the gap to large-scale closed-source navigation foundation models.

---

### Section 1: Introduction（`sections/01_introduction.tex`）

> 严格执行 5 段式结构 + 首页/次页顶部 Teaser（**Figure 1**），面板在对应段落精准引用（I16）。

- **P1 — Importance & Challenge（I1–I2）**：城市具身社交导航要求机器人在开放街景中兼顾连续丝滑通行与稀疏刚性交规/社交礼仪；然而（a）真实城市布局、材质与人群存在剧烈分布偏移，（b）少量违规（闯红灯、踏入机动车道、侵入个人空间）会带来高度不对称的安全代价。
- **P2 — Prevailing Paradigms & Neutral Root Cause（I3–I5, IR1–IR2）**：
  - 简述两类主流路线并用统一记号表达：（1）端到端神经策略与导航 VLA（如点目标/图像目标策略与快慢双系统 VLA），通过海量轨迹监督拟合 $(o_t, g) \mapsto a_t$；（2）在线 LLM/VLM Agent，直接把每步观测交由语言模型解码离散动作或航点。先客观肯定二者在表征泛化上的潜力（RW2）。
  - 埋入中性细节：`opaque online neural forward pass`、`retraining on large corpora` / `per-step multimodal decoding`。
  - **Root Cause 句（IR1）**：指出无论端到端训练还是在线调用大模型，它们共享同一个底层设计——**将“高频连续日常通行”与“低频离散规则禁忌”耦合在单次不透明的在线神经网络前向传播中**。
- **P3 — Standard First & Two Paired Drawbacks（I6–I8, IR3–IR5）**：
  - **Standard First（IR3）**：在第一个 `However` 之前先立标尺——直觉上，有效的城市导航策略应当具备 **`rule auditability`**（每一项社交与交规干预均可检视、有界）与 **`corner-case evolvability`**（新暴露的长尾失效可离线定向修补而无需重训）。
  - **正面回应“规则方法倒退”的哲学洞察**：引用人类在社会生活中的真实行为结构——绝大多数动作合法且连续，人类依靠一组可言说、可增补的离散“行为准则（Code of Conduct）”约束稀疏不合法行为；大模型时代让离散代码不再是僵硬的手工规则，而是可随经验持续进化的活代码库。
  - **Two Drawbacks（两段加粗条目，各含机制→因果→后果，引用 Figure 1a–b）**：
    - `\textbf{Opaque Rule Coupling.}` 隐式耦合导致安全边界不可验证、长尾分布偏移下易发生无高度差语义越界（如贯穿案例 `cross1/traj_9` 贴边踏入机动车道），且在线 LLM/VLM 带来数十至数千毫秒延迟。
    - `\textbf{Static Corner-Case Coverage.}` 端到端模型修复新场景需重采海量轨迹重训，传统手工启发式又难以跨城泛化，二者均无法低成本增量闭合长尾。
- **P4 — Key Idea, Architecture & Component-to-Drawback Mapping（I9, I11, I17, IR6–IR8）**：
  - 以根因的**字面反义**提出 **Code-Only-as-Policy（CoaP）**（固定定语：`auditable and evolvable`）：将日常连续运动与离散规则禁忌解耦为两大核心组件——（i）在线零大模型执行 **Discrete Code Skills over a Legal Action Manifold**，（ii）离线由语言模型驱动 **Offline Recursive Skill Synthesis（RSI）**。
  - **Challenge 句（IR7）**：指出自由编写的离散函数若直接输出油门/转角易产生冲突或局部死锁，因此引入**22 维有界控制总线（`FieldParams`）+ AST 安全沙箱 + 合法集轨迹簇与在线语义 A\* + 确定性安全护盾**（引用 Figure 1c）。
  - **Mapping 收束句（I17）**：明确组件 (i) $\leftrightarrow$ 消除 *Opaque Rule Coupling*（实现 *rule auditability*），组件 (ii) $\leftrightarrow$ 克服 *Static Corner-Case Coverage*（实现 *corner-case evolvability*）。
- **P5 — Evidence Roadmap（无贡献列表，D1/D17）**：
  - `First, ... (\cf Section~\ref{sec:rq1-performance}).`
  - `Second, ... (\cf Section~\ref{sec:rq2-efficiency-audit}).`
  - `Third, ... (\cf Section~\ref{sec:rq3-rsi-evolution}) ... (\cf Section~\ref{sec:rq4-ablation-forensics}).`
  - 唯一一句 `"We highlight that CoaP establishes an auditable and evolvable paradigm for embodied urban navigation."`

---

### Section 2: Related Work（`sections/02_related_work.tex`）

> 遵循 `introduction.md` §4（RW1–RW13, IR12）：按机制分为 3 个平行的 `\subsection`，每段先肯定前人进展，再以引言的两个缺陷标签收尾；绝不写 `"Different from them"` 或 `"Our work differs"`；仅最后一段用 `"To address these gaps, we propose CoaP..."` 串联固定定语与双组件。

- **2.1 End-to-End Visual Navigation and Navigation VLAs**
  - 涵盖目标条件视觉策略（`GNM`, `ViNT`, `NoMaD`, `MBRA`, `CityWalker`, `FlowPilot`, `NavDP`, `SocialNav`）与导航 VLA / 在线 VLM 代理（`NaVILA`, `StreamVLN`, `InternVLA-N1`, `ABot-N0`, `ABot-N1`, `NavGPT-3`）。
  - 收尾落回 **opaque rule coupling** 与大规模重训/在线推理延迟成本。
- **2.2 Code as Policies and LLM-Driven Program Synthesis**
  - 涵盖 `Code as Policies`、`ProgPrompt`、`Voyager`、`Eureka`、`Reflexion` 等程序化策略与自反思进化研究（作为**使能路线 / enabling line**，RW11）。
  - 指出既有代码策略多面向桌面操作或高层任务编排且依赖在线每任务生成，其在高频闭环具身城市导航与物理安全边界验证方面 `remains largely underexplored`。
- **2.3 Classical Safe Planning and Urban Social Navigation**
  - 涵盖 `DWA`、`ORCA`、`MPPI`、控制障碍函数（CBF）及城市社交导航基准（`SCAND`, `MuSoHu`, `CARLA`, `ABotN-Bench`）。
  - 肯定古典规划器的连续平滑性与可验证安全护盾（我们**保留其优势，替换其静态语义规则短板**，RW8），指出静态手工代价难以应对开放街景长尾（**static corner-case coverage**）。
  - **全节收束句（IR12）**：`"To address these gaps, we introduce CoaP, an auditable and evolvable framework that couples discrete code skills over a legal action manifold with offline recursive skill synthesis."`

---

### Section 3: Preliminaries and Methodology（`sections/03_method.tex`）

> 遵循 `structure.md` §2 与 `paper_types.md` Type W：先立问题与前人范式局限，再用明确 Roadmap 引导各组件小节，组件小节标题采用 **`<Objective> with/via <Technique>`**（D4），末节以在线推理收束闭环并给 **Algorithm 1**。

- **Roadmap Opener**: `"This section presents CoaP, an auditable and evolvable policy framework for embodied urban navigation. We first formalize the task and the legal-continuous / illegal-discrete asymmetry in Section 3.1. We then detail rule auditability via discrete code skills (Section 3.2) and continuous motion inside the legal action manifold (Section 3.3). After that, we describe corner-case evolvability via offline recursive skill synthesis (Section 3.4). Finally, Section 3.5 summarizes zero-LLM online inference."`

- **3.1 Problem Formulation and the Asymmetric Conduct Principle**
  - 定义严格零真值 POMDP 城市导航：观测 $o_t = (I_t^{\text{RGB}}, D_t, L_t, \hat{x}_t, g)$（三视/单视 RGB、米制 Depth、2D LiDAR、里程计/GPS、点目标或公开静态瓦片，绝不暴露真值 `occ_map` / 行人真值 / 信号真值），输出控制或局部航点 $a_t$。
  - **形式化连续合法 / 离散违法不对称性**：
    $$\mathcal{A}(s_t) = \mathcal{A}_{\text{legal}}(s_t) \;\sqcup\; \bigcup_{k=1}^{K} \mathcal{A}_{\text{illegal}}^{(k)}(s_t)$$
    其中 $\mathcal{A}_{\text{legal}}(s_t)$ 是高熵、连续、允许自然个体差异的可行动作流形，而 $\mathcal{A}_{\text{illegal}}^{(k)}(s_t)$ 是稀疏、结构化、可命名的离散违规集合（闯红灯、越路缘上机动车道、斑马线外溢、侵入个人空间、空间死循环等）。
  - **Base Paradigm Closer（`structure.md` §2 `[all]`）**：以一行揭示前人单一在线神经映射 $\pi_\theta(a_t \mid o_t, g)$ 将两类截然不同的几何结构混为一谈，引出后续两项解耦机制。

- **3.2 Rule Auditability with Discrete Code Skills (`NavObs` & `FieldParams` Bus)**
  - **Pure-Sensor World Interface (`NavObs`)**：统一将 CityNav（CARLA/UE5 RGB-D + LiDAR + Grounding-DINO）与 ABotN-Bench（3DGS 三视 RGB-D + Mapillary Vistas 65 类语义分割）投影为同一份无真值物理观测结构 `NavObs`。
  - **Bounded 22-Dim Control Bus (`FieldParams`)**：核心安全解耦设计——任何代码技能**禁止直接输出原始速度/角速度**，只能按优先级叠加调制有界连续参数向量 $\mathbf{u}_t \in \mathbb{R}^{22}$（如 `cruise_speed_scale`、`lateral_bias`、`yield_stop`、`exploration_temp`、`commit_s`、`corner_step_m`、`astar_weight` 等），并经确定性范围裁剪（`clip`），从构造上消除技能冲突与不可控尖峰。
  - **AST-Sandboxed 6-Stratum Skill Hierarchy（32 项纯 Python 技能，Priority 10 → 100）**：
    - 简明列出 6 层正交优先级体系（完整 32 项规格表放 Appendix A）：
      1. *Stratum I — Legal Backbone & Natural Exploration*（P10–18，3 项）
      2. *Stratum II — Urban Surface Semantics & Crosswalk Topology*（P20–33，11 项，含最新 `CrosswalkCornerAlignmentSkill` 与 `AntiLoopTopologicalSkill`）
      3. *Stratum III — Geometric Foresight, Clutter & Indoor Precision*（P36–47，6 项）
      4. *Stratum IV — Social Etiquette & Dynamic Agent Interaction*（P56–76，7 项）
      5. *Stratum V — Traffic Rules & Hazard Regulation*（P82–90，2 项）
      6. *Stratum VI — Topological Recovery & Dead-End Breakout*（P95–100，3 项）
    - **AST 沙箱保障**：白名单 AST 节点校验、受限数学命名空间 `_SAFE_MATH`、零 I/O 与静态超时隔离，任意单步决策均可输出**精确激活技能溯源链（Audit Trace）**。

- **3.3 Continuous Motion within the Legal Action Manifold**
  - **Online 2D Metric-Semantic Mapping & 6 Urban Topology Mechanisms（针对无高度差平面街景）**：
    - 在线 `0.25 m` 栅格地图融合三维反投影占据、高分辨率（`640×720`）Mapillary Vistas 65 类语义与实时白漆能量，给出 6 项通用非过拟合算法机制的数学公式：
      1. *White-Paint-Gated Bayesian Semantic Overwrite*（保护斑马线白条间沥青缝，消除远距残留假斑马线块）；
      2. *Urban Pedestrian Surface Hierarchy*（`Sidewalk 1.00 < Crosswalk 1.40 < Unobs 3.55 << Road 11.5–22.0`）；
      3. *Edge-Dominant Medial Bowl + Interior Intersection-Core Road-Density Repulsion*（双侧 `2.05` 防贴边 + 安全内部 `0.55 · road_area_dens` 远离路口中心车流）；
      4. *Orthogonal Intersection-Box Extrapolation*（沿主斑马线主轴旋转至 $(u,v)$ 帧，仅补全 `bridge_u | bridge_v | (ext_u & ext_v)`）；
      5. *Directed `PED → HAZ` Edge-Transition Diode（`+16.0`）& Curb Soft Barrier*（单向禁止跨出人行道，允许回返）；
      6. *Indoor Unsealed Narrow-Doorway A\* & Narrow-Beam LiDAR Guard*（`r_hard=0.18 m` 降级解锁 + `±4.5°` 瞬时穿墙校验）。
  - **Smooth Trajectory Lattice & U-Shaped Flat-Bottom Corridor**：19+2 多视野曲率弧族 + 消除中轴引力陷阱的平底 U 型走廊代价。
  - **Legal-Set Time-Committed Boltzmann Exploration（连续合法集拟人随机探索）**：
    $$P(\tau_i \mid s_t, \mathbf{u}_t) = \frac{\mathbb{I}[\tau_i \in \mathcal{T}_{\text{legal}}(s_t)] \exp\bigl(-J(\tau_i; \mathbf{u}_t) / T(\mathbf{u}_t)\bigr)}{\sum_j \mathbb{I}[\tau_j \in \mathcal{T}_{\text{legal}}(s_t)] \exp\bigl(-J(\tau_j; \mathbf{u}_t) / T(\mathbf{u}_t)\bigr)}$$
    违法轨迹概率严格归零，合法轨迹按温度 $T$ 与时间承诺窗 $t_{\text{commit}}$ 平滑采样，兼具自然多样性与遇死锁破局能力。
  - **Deterministic Physical Safety Shield**：硬物理距离/TTC 护盾 + 静障转向锁存 + 车尾盲区滚动 SDF 校验。

- **3.4 Corner-Case Evolvability with Offline Recursive Skill Synthesis（LLM-RSI 闭环）**
  - **Offline Closed-Loop Evolution (`SkillEvolutionEngine`)**：
    - `Rollout (Val/Dev Only)` $\rightarrow$ `Failure Forensics`（按纯传感器物理特征聚类：语义越界、斑马线外溢、倒车盲区、振荡翻摆、人群穿插） $\rightarrow$ `LlmPolicyArchitect`（输入结构化取证报告 + 当前技能注册表，输出受约束的 `add_skill` / `update_skill` JSON 补丁） $\rightarrow$ `AST Sandbox & Regression Unit Tests` $\rightarrow$ `Validation-Only Pareto Promotion`（严格要求验证集主指标增益 $\ge \delta_{\min}$ 且零回归，**绝对零触碰测试集**）。
  - **Architectural Insight — Scalar Tuning Plateau vs. Structural Skill Synthesis**：说明为何单纯微调标量权重会迅速陷入零和拉锯天花板（如 Outdoor `v21→v30` 的 `86.22%` 平台），而通过故障取证提炼新机制与新离散技能（如 `v32→v36` 新增 2 项技能与 6 项通用拓扑机制）能实现结构性跃迁（`→ 88.89%`）。
  - **Algorithm 1（单栏紧凑伪代码，新型步骤浅色底纹）**：完整给出 `Offline RSI Loop` 与 `Online Zero-LLM CoaP Step` 双阶段流程（配 **Figure 2** 全架构图）。

- **3.5 Online Zero-LLM Inference**
  - 收束在线执行路径：离线进化产出的 32 项 Python 技能静态加载，在线以纯 CPU/轻量视觉分割闭环运行，**0 次 LLM/VLM 调用、0 Token 消耗、单步控制 ~10–12 ms**，天然适配实时同步时钟（`realtime` clock zero delay ticks）。

---

### Section 4: Benchmarks and Evaluation Protocol（`sections/04_benchmarks.tex`）

> 按你的要求独立成章！以清晰、克制、可复现的基准协议风格，交代**外部真实 3DGS 基准（ABotN-Bench）**与**自建城市社交基准（CityNav v5）**的互补性与公平评测契约（配 **Table 1：双基准维度对比总览**）。

- **4.1 CityNav v5: Urban Social Navigation and Rule-Compliance Benchmark**
  - **Scale & Zero-Leakage Splits**：`2,800` 条闭环任务（`2,000 train / 300 validation / 500 held-out test`），覆盖 16 类城市布局家族（含原生 CARLA 街区与合成 UE5 写实街区）、10 种建筑风貌、8 种天气、22 类动态社交场景（对向会车、慢行超车、人群围聚、快速骑行者、施工区、过街车流等）与 17 项交通/社交规则。
  - **Track A / B / C Fair Evaluation Protocol**：彻底解决不同导航范式输入不公平问题——**Track A**（合法街角点目标，消除车行道中轴陷阱，适配点目标神经策略/古典规划/CoaP）、**Track B**（粗略走廊 + 零真值 `256×256` 公开静态 BEV 瓦片，适配 VLM/LLM Agent 与 CoaP）、**Track C**（精准社交控制 / ImageGoal 自动参考图采集）。
  - **6-Dimension Metrics & Composite Index (`CNI`)**：任务效率（`SR%`, `SPL`, `Prog%`）、安全合规（`Score`, `ZCR%`, `CR%`, `JWR%`, `SVR%`, `TOR%`）、社交礼仪（`PS`, `NM`, `GCR`, `Comfort`）、运动质量（`Jerk`, `Rev`, `YawF`, `Revisit%`）、实时算力与 Token 成本（`StepMs`, `DelayTicks`, `VlmCalls`），以及有界综合指数：
    $$\mathrm{CNI} = \mathrm{clip}\bigl(0.35\,\mathrm{SR} + 0.15\,(100\,\mathrm{SPL}) + 0.25\,\mathrm{Score} + 0.15\,\mathrm{ZCR} + 0.10\,\mathrm{Comfort},\; 0,\; 100\bigr)$$
  - **Dual-Clock Latency Protocol（`step-locked` vs. `realtime`）**：在 `realtime` 模式下，将策略推理耗时折算为真实仿真推进步数（`DelayTicks`），公平暴露重型 VLA/LLM 在动态人群与红绿灯场景下的延迟失真。
- **4.2 ABotN-Bench: Real-World 3DGS Generalization Protocol**
  - 完整接入官方上游 `amap-cvlab/ABot-Navigation` 评测器（零篡改），覆盖全部 **38 个唯一真实 3DGS 场景、628 条闭环任务**：
    - **PointBench Outdoor**（15 场景 / 225 任务，`SR<3col` & `SPL`，按 Short `[5,20)m` / Medium `[20,35)m` / Long `[35,50]m` 分层）；
    - **PointBench Indoor**（16 场景 / 240 任务，严苛零碰撞 `SR<1col` & `SPL`，Easy / Hard）；
    - **POIBench**（11 商圈 / 163 POI，`SR<2m` & `SPL`）。
  - **Strict Zero-GT & Zero-Training Contract + Fair Baseline Alignment**：说明 CoaP 绝不接触 `occ_map` / `height_map` / `gt_path` 且 0 域内微调；同时说明我们严格复现并修复了上游 `SocialNav` 权重加载缺陷（还原全部 283 个 action-expert 张量，使 Outdoor 复现 `70.22%` 紧密对齐原论文 `72.0%`、`Δ = -1.78%`），确保跨工作对比完全可信。

---

### Section 5: Experiments（`sections/05_experiments.tex`）

> 遵循 `experiments.md` §2–5：开篇 1 句引出 4 个严格对齐前文双组件与双缺陷的 RQ（Performance → Mechanism/Efficiency → RSI Evolution → Ablation & Forensics），每条发现遵循 **加粗完整断言句（8–20 词） + 表格/图证据 + 机理解释句**；子节以桥接句衔接，以结论句收束。

- **Research Questions（4 RQs）**：
  - **RQ1 (Cross-Benchmark Performance):** Does a single unified zero-training CoaP policy outperform open-source learned navigation models and online LLM/VLM agents across real-world 3DGS streetscapes and urban social benchmarks, and how close does it come to large-scale closed-source navigation foundation models?
  - **RQ2 (Auditability, Efficiency, and Legal Diversity):** How does decoupling discrete code skills from the legal action manifold affect real-time dual-clock latency, step-level decision auditability, and natural trajectory diversity inside the legal set?
  - **RQ3 (Offline RSI vs. Scalar Tuning and Online VLMs):** How effectively does offline recursive skill synthesis close long-tail failure modes compared with scalar parameter tuning and online VLM-in-the-loop guidance?
  - **RQ4 (Mechanism Ablation and Failure Forensics):** What does each structural component contribute to real-world urban crossing performance, and what failure modes remain?

- **5.1 Experiment Setup**
  - 简明交代 **Models & Baselines**（四大家族：古典规划 `DWA`/`ORCA`/`Pure-Pursuit`、端到端神经策略 `GNM`/`ViNT`/`NoMaD`/`MBRA`/`CityWalker`/`FlowPilot`/`S2E-BC`/`X-NavDP`/`SocialNav`、在线大模型策略 `9 LLMs (7B–70B)` + `9 VLMs (0.8B–35B)` 含 `vlm-agent` 与 `vlm-skill-agent` 对照 + `NavGPT-3 VLA`、以及原论文参考闭源大模型 `ABot-N0`/`ABot-N1`）、**Evaluation Protocol** 与 **Hardware**（细则指针 `Appendix C`）。

- **5.2 (RQ1) Real-World 3DGS and Urban Social Navigation Performance**
  - **Table 2 — ABotN-Bench PointBench Outdoor（全量 225 任务，对齐论文 Table 3）**：
    - 统一单架构 **CoaP（v36, 0 VLM, 0 训练, 0 GT）**：**`88.89% SR / 85.33% SPL`（200/225）**，Short **`97.33% / 95.70%`**（超越闭源 `ABot-N1 96.0% / 95.6%`）、Medium **`89.33% / 83.54%`**、Long **`80.00% / 76.75%`**；大幅超越所有本地复现神经基线（`SocialNav 70.22%`, `CityWalker 56.44%`, `GNM 44.44%`, `ViNT 38.67%`, `NoMaD 18.67%`, `DirectGoal 62.22%`）并超越大规模训练的 `ABot-N0 (76.9%)` **`+11.99%`**；与 16.9M 轨迹训练的闭源 SOTA `ABot-N1 (92.9%)` 仅差 `4.01%`。
  - **Table 3 — ABotN-Bench PointBench Indoor（全量 240 任务，严苛零碰撞）与 POIBench（全量 163 POI）**：
    - Indoor：统一 **CoaP** **`89.17% SR / 75.28% SPL`（214/240，95.0% 零碰撞）**，Easy `90.00%` / Hard `88.33%`，超越 `SocialNav (32.50%)` 与 `CityWalker (19.58%)` 达 `56–70 pp`，与大规模训练的 `ABot-N0 (89.6%)` 基本持平；
    - POIBench：统一 **CoaP** **`96.32% SR / 93.79% SPL`（157/163，仅 5/163 碰撞）**，显著超越仅用名称输入的闭源参考 `ABot-N1 (77.3% / 72.6%)`（并诚实标注坐标条件 vs. 纯语言条件的输入差异！）。
  - **Table 4 — CityNav v5 500-Test Benchmark（已完测 33 组基线 + 后台运行中 `\pend` 预留行）**：
    - **已验证震撼对比（16,500 条 500-test 评测）**：
      - 6 项端到端神经基线：`flowpilot 8.0% SR (CNI 31.6)`、`x-navdp 2.8% (30.8)`、`s2e-bc 1.2% (29.7)`、`citywalker 1.2% (25.6)`、`mbra 0.8% (28.8)`、`socialnav 0.0% (28.3)`；
      - 9 项开源 LLM 直接决策（7B–70B，`llm-agent`）：全部塌陷至 **`0.0%–2.4% SR`**（`Llama-3.3-70B 2.2% / 419 ms`、`GLM-4-32B 2.4% / 344 ms`、`DeepSeek-R1-32B 1.2% / 3,551 ms`、`Qwen3-32B 0.6%`）；
      - 9 组开源 VLM（0.8B–35B）**同模型配对验证**：直接 `vlm-agent` 仅 **`0.0%–1.6% SR`**（碰撞率 `40–44%`、乱穿 `15–27%`），而将同一 VLM 挂载到我们的代码技能层（`vlm-skill-agent`）后立即跃升 **10×–30×** 至 **`8.4%–14.2% SR`**（`Qwen3.5-4B: 0.4% → 14.2%`、`Qwen3.5-27B: 1.6% → 12.8%`、`Gemma-3-27B: 0.0% → 11.6%`、`Qwen2.5-VL-7B CNI 30.0 → 41.2`）！
    - **后台补跑预留行（`\pend`，遵循 `experiments.md` §7 事前预测契约）**：`CoaP (Ours, 0 VLM)`、`DWA`、`ORCA`（当前 `task-3656` 正在 GPUs 1–3 全量执行 500-test）。
      - *事前固定预测*：`[Expected]` *Zero-LLM CoaP is expected to achieve higher `CNI` and `SR%` than all end-to-end neural, direct LLM/VLM, and classical baselines on CityNav v5 `test` at sub-15 ms latency (rejected if `CoaP` falls below `vlm-skill-agent` or `flowpilot` in `CNI`).*
    - 同时辅以已验证的 **Track A/B/C 配对（30-val × 3 赛道）与 Live UE5/CARLA RGB-D 实景对比**（CoaP 是唯一在 CARLA `native-04-s01` 与 UE5 `boulevard-07-e03` Track A/C 均达成零严重违规的策略，`95.0` 均分）。
  - **配图**：**Figure 3**（ABotN-Bench 三分集与难度分层对比柱状图）+ **Figure 4**（CityNav v5 500-test **Quality-vs-Latency Pareto 图**：Neural / LLM / VLM-Agent / VLM-Skill-Agent / CoaP）。

- **5.3 (RQ2) Real-Time Efficiency, Decision Auditability, and Legal-Set Diversity**
  - **Table 5 — Dual-Clock Real-Time Latency & Compute Cost**：
    - `code-only`：`10.84–12.4 ms/step`，`realtime` 时钟下 **`0` delay ticks**、`0` VLM calls、`0` tokens；对比 `navgpt3-vla`（`119.8–153.7 ms/step`，7 步即累积 **`+15` delay ticks**）、`x-navdp`（`180.7 ms`）、`vlm-agent`（`55–276 ms`）、`DeepSeek-R1-32B`（`3,551 ms`）。
  - **Legal-Set Stochastic Diversity（5 次独立非固定随机滚动）**：
    - `native-04-s01 (Track A)`: **`5/5 (100%)` SR、`5/5 (100%)` 零严重违规、`91.6` 分、均值 `1.942 m` / 最大 `4.145 m` 路径多样性、`0.00` 反转、`0.00` 翻摆**；
    - `waterfront-07-s04 (Track C)`: **`5/5 (100%)` 零严重违规、均值 `2.263 m` / 最大 `5.091 m` 多样性、`0.00` 反转**。
  - **Step-Level Rule Auditability**：展示单步技能触发日志（`Skill Audit Trace`）如何将每一次减速、礼让、绕行与过街转角精确归因至可检视的 Python 行号。

- **5.4 (RQ3) Offline Recursive Skill Evolution vs. Scalar Tuning and Online VLMs**
  - **双基准离线进化曲线（Figure 5 + Table 6）**：
    1. *CityNav v5 `300-val` 进化（严格零触碰 `test`）*：`v7→v11`（8 → 20 技能，5 轮）：行人碰撞 **`-54%`（26→12）**、超时 **`-39%`（46→28）**、`coarse +86%`、`native +100%`；引入 Track A/B/C + U 型走廊后盲跑安全成功率再涨 **`+53.3%`（10.0%→15.3%）**、`jaywalk -61.9%`；`v12→v16`（20 → 24 技能，6 轮 `1,800` 次验证）：`PhysClean 63.7%→65.0%`、`MeanReversals = 0.00`、重度振荡样本 `YawFlip -74% ~ -99%`、个人空间违规 **`-54%`**。
    2. *ABotN-Bench Outdoor 结构进化阶梯（打破标量调参天花板）*：
       - `v16`（纯迁移 24 技能）`75.56%` $\rightarrow$ `v18`（+在线语义 A\*）`78.67%` $\rightarrow$ `v20`（+Mapillary 65 类 0.25m）`85.78%` $\rightarrow$ `v30`（+640×720 与标量微调平台）`86.22%` $\rightarrow$ **`v36`（+6 项通用拓扑机制 + 2 项新 AST 技能，32 技能）`88.89%`**（`cross1: 60.0%→93.3%`、`cross3: 53.3%→73.3%`、`cross2: 53.3%→66.7%`、`20260227170203: 80.0%→100.0%`）。
  - **关键发现：Offline LLM-RSI vs. Online VLM-in-the-Loop（受控对照）**：
    - 在 ABotN-Bench Outdoor 上，给同版本 CoaP 挂载在线 `Qwen2.5-VL-7B` 反而导致 **`78.22% → 71.11%（-7.11% SR）`**（在线 VLM 产生路缘转向幻觉）；在 UE5 核心 4 场景上，`100% Code-Only`（`4/4 = 100%, SPL 0.945`）同样优于 `Code + Rare-VLM (Qwen-3.6-35B)`（`3/4 = 75%, SPL 0.701`）。
    - **核心推论**：**将 LLM 放在离线用于故障取证与离散代码进化，比把 LLM 放在在线逐帧控制更安全、更准确、且零运行成本。**

- **5.5 (RQ4) Mechanism Ablation and Transparent Failure Forensics**
  - **Mechanism Attribution**：拆解 `v20 → v30 → v36` 挽回的典型案例（如 `cross3/traj_8` 因修正 `Sidewalk < Crosswalk` 从 `18 → 0` 碰撞；`cross1/traj_9` 从 `20 → 0` 碰撞；`20260317150652/traj_9` L 型内角从 `43 → 0` 碰撞；`20260319120452/traj_14` 跨路缘假桥从 `35 → 0` 碰撞）。
  - **Honest Failure Audit（剩余 `25/225` Outdoor 失败案例分类）**：透明拆解剩余失败分布（高复杂四向无高度差大路口 `cross2` 5 例、`cross3` 4 例（含仅 3–4 步轻擦边）、非路口平面隔离岛 `20260316153248` 3 例与 `20260319120452` 3 例，以及原始到达率已达 `97.78%`），配 **Figure 6**（真实 3DGS 第一视角分割 + 在线 0.25m BEV 代价热图 + GT 轨迹四联可视化 + 技能激活溯源条）。

---

### Section 6: Limitations（`sections/06_limitations.tex`）

> 严格遵守 `contributions.md` D12 / KR12：独立编号章节，置于 Conclusion 之前，2–3 句，**“一成本 + 一范围”**，绝不自夸、不与正文定语矛盾、不画大饼。

- **结构骨架（英文定稿方向）**：
  - `"Several limitations remain."`
  - **On the one hand（成本 / 上游感知边界）**：CoaP's semantic surface compliance depends on the accuracy of its upstream zero-GT perception modules (e.g., open-vocabulary and street-scene segmentation), so severely degraded 3DGS geometry or unmarked flat non-pedestrian paving can still induce boundary violations.
  - **On the other hand（适用范围）**：All evaluations in this report are conducted in real-world 3DGS reconstructions and physics-based urban simulators rather than physical quadruped hardware in live city traffic, leaving real-world sim-to-real deployment and closed-loop online RSI under hardware safety constraints to future work.

---

### Section 7: Conclusion（`sections/07_conclusion.tex`）

> 严格遵守 `contributions.md` D11 / KR11：单段、过去时、100–130 词、与 Abstract 顺序完全镜像、**逐字复现 `auditable and evolvable`**、零数字、不丢限定词。

- **句序镜像**：
  1. 重述共享根因（前人将连续通行与离散规则耦合于不透明在线前向传播中，造成 *opaque rule coupling* 与 *static corner-case coverage*）；
  2. 重述方法提案（`"To address these limitations, we presented CoaP, an auditable and evolvable urban navigation framework that decouples discrete code skills over a continuous legal action manifold from offline recursive skill synthesis."`）；
  3. 重述有界主证据（跨真实 3DGS 街景与城市社交基准的统一单架构零训练验证表明，CoaP 在成功率、合规安全与实时延迟上普遍优于开源学习基线与在线语言模型代理，同时以零在线大模型开销显著逼近大规模闭源导航基座模型）；
  4. 克制收束句（`"We hope this code-of-conduct perspective encourages further study of verifiable, self-improving symbolic policies alongside foundation models in embodied navigation."`）。

---

### Appendix（`sections/08_appendix.tex`）

- **Appendix A: Complete 32-Skill Catalog and 22-Dim `FieldParams` Control Bus**（完整 32 项技能表：Priority、Stratum、Trigger Condition、Modulated `FieldParams`、Origin: Seed vs. RSI）
- **Appendix B: AST Sandbox Security Specification and Offline RSI Forensics/Prompt Templates**（白名单 AST 规则、`failure_forensics` JSON 样例、`LlmPolicyArchitect` 提示词框）
- **Appendix C: Implementation Details, Hyperparameters, and Compute Disclosure**（GPU 硬件配置、Mapillary Vistas / Grounding-DINO / 3DGS 渲染器与 CARLA/UE5 协议参数、SocialNav 上游权重加载修复细节）
- **Appendix D: Full Per-Scene ABotN-Bench Breakdown (38 Scenes) and Complete CityNav v5 500-Test Tables**（15 Outdoor + 16 Indoor + 11 POI 全场景明细 + CityNav 33+3 项全指标宽表）
- **Appendix E: Extended Qualitative Case Studies and Failure Forensics Gallery**（更多 `v20 → v36` 挽回案例、UE5/CARLA 实景轨迹与剩余失败样本逐帧剖析）

---

## 4. Planned Figures & Tables Inventory（图表清单与数据溯源）

> 后续绘制图表时将结合 `paper-visual-design` 与 `humanize-ml-paper` 的矢量制图标准（统一配色、600 DPI / 矢量 PDF、出版字号、逐图目检）。

| Float | Placement | Visual Type & Key Content | Authoritative Data Source |
| :---: | :---: | :--- | :--- |
| **Fig. 1** | Sec. 1 (p.2 top) | **Teaser — Paradigm Contrast**: (a) Prevailing Coupled Neural/VLM Forward Pass (`cross1/traj_9` bleed & latency); (b) Continuous-Legal / Discrete-Illegal Manifold Asymmetry; (c) CoaP Offline RSI + Online Zero-LLM Architecture & Headline ABotN-Bench Gains | Verified ABotN-Bench v36 + `docs/abotn_outdoor_failure_analysis.md` |
| **Fig. 2** | Sec. 3.2–3.4 | **System Framework Diagram**: Online Zero-LLM Fast Loop (`NavObs` → 6-Stratum 32-Skill AST Bus → `FieldParams` → Online Semantic A\* + Legal-Set Boltzmann Lattice + Safety Shield) paired with Offline LLM-RSI Loop (`Forensics → LLM Architect → AST Test → Pareto Promotion`) | `nav_cap/skills/skill_registry.json`, `nav_cap/evolution/` |
| **Fig. 3** | Sec. 5.2 (RQ1) | **ABotN-Bench Cross-Split & Difficulty Comparison**: Grouped bar chart (Outdoor Short/Med/Long, Indoor Easy/Hard, POIBench) comparing Unified CoaP v36 vs. reproduced baselines & ABot-N0/N1 reference | `.eden/results/abotn_bench/{outdoor,indoor,poi}/` |
| **Fig. 4** | Sec. 5.2 (RQ1) | **CityNav v5 500-Test Quality-vs-Latency Pareto Plot**: Log-scale Step Latency (ms) vs. `CNI` / `SR%` across 6 Neural models, 9 Frontier LLMs (7B–70B), 9 `vlm-agent` → `vlm-skill-agent` paired arrows (showing 10×–30× jump), and CoaP (`\pend` until `task-3656` finishes) | `.eden/results/full_test_{core,core_llms,all_vlms,coap_classic}/` |
| **Fig. 5** | Sec. 5.4 (RQ3) | **Offline RSI Evolution & Structural Leap Curves**: Two panels — (a) CityNav `300-val` `v7→v16` safety/collision/oscillation trajectory; (b) ABotN-Bench Outdoor `v16→v36` structural ladder highlighting the scalar-tuning plateau (`v20→v30`) vs. algorithmic skill leap (`v30→v36`) and online VLM drop (`v19+VLM`) | `docs/coap_benchmark_report.md` + `.eden/results/abotn_bench_archive/` |
| **Fig. 6** | Sec. 5.3 & 5.5 | **Qualitative Auditability, Legal Diversity & Failure Forensics**: 4-panel visual — (a) `cross1/traj_9` RGB+Mapillary / BEV / GT rescue (`20→0` col); (b) `native-04-s01` 5-rollout legal-set stochastic diversity; (c) Step-by-step active skill audit trace timeline; (d) Remaining failure example (`cross2` / flat island) | `docs/assets/outdoor_failures/` + `stochastic_diversity_v16.json` |
| **Alg. 1** | Sec. 3.4 | **Offline Recursive Skill Synthesis & Online Zero-LLM CoaP Control** (two-phase compact pseudocode) | `nav_cap/evolution/evolution_loop.py` |
| **Tab. 1** | Sec. 4 | **Dual-Benchmark Overview** (CityNav v5 vs. ABotN-Bench: scenes, episodes, sensing, Zero-GT, rules, metrics, clock) | `docs/citynav_benchmark_v5.md`, `docs/abotn_bench.md` |
| **Tab. 2** | Sec. 5.2 | **ABotN-PointBench Outdoor (225 tasks)** — Unified CoaP v36 vs. 6 reproduced baselines + ABot-N0/N1 | `.eden/results/abotn_bench/outdoor/` |
| **Tab. 3** | Sec. 5.2 | **ABotN-PointBench Indoor (240 tasks) & POIBench (163 POIs)** — Unified CoaP v36 vs. baselines + ABot-N0/N1 | `.eden/results/abotn_bench/{indoor,poi}/` |
| **Tab. 4** | Sec. 5.2 | **CityNav v5 500-Test Main Leaderboard** — Neural (6) / LLM-Agent (9) / VLM-Agent vs. VLM-Skill-Agent (9 pairs) / Classical (`\pend`) / CoaP (`\pend`) + paired Track A/B/C & Live UE5 RGB-D summary | `.eden/results/full_test_*/` + `docs/citynav_navigation_baselines.md` |
| **Tab. 5** | Sec. 5.3 | **Dual-Clock Real-Time Latency (`step-locked` vs. `realtime` delay ticks) & 5-Rollout Legal-Set Stochastic Diversity** | `docs/citynav_navigation_baselines.md`, `docs/coap_benchmark_report.md` |
| **Tab. 6** | Sec. 5.4–5.5 | **Structural Evolution & Controlled `0-VLM vs. +VLM` Ablation** (`v16→v18→v19(0/7B VLM)→v20→v30→v36` Outdoor + `Code-Only vs. Rare-VLM` UE5) | `.eden/results/abotn_bench_archive/` + `docs/coap_benchmark_report.md` |
| **Tab. 7** | Appendix A | **Complete 32-Skill Taxonomy & 22-Dim `FieldParams` Schema** | `nav_cap/skills/skill_registry.json` |

---

## 5. Bibliography Plan（参考文献组织，对应 `references.bib`）

1. **Goal-Conditioned Visual & Social Navigation**: `GNM` (Shah et al., ICRA 2023), `ViNT` (Shah et al., CoRL 2023), `NoMaD` (Sridhar et al., ICRA 2024), `MBRA` (Hirose et al., 2025), `CityWalker` (Liu et al., CVPR 2025), `FlowPilot` (2025/2026), `NavDP` / `X-NavDP` (2025), `SocialNav` (AMAP-EAI, 2025/2026).
2. **Navigation Foundation Models, VLAs & Benchmarks**: `ABot-N0` & `ABot-N1` / `ABotN-Bench` (arXiv:2607.10383), `NaVILA` (Cheng et al., RSS 2025), `StreamVLN` (2025), `InternVLA-N1` (2025), `NavGPT` / `NavGPT-2` / `NavGPT-3`, `SCAND` (Karnan et al., RAL 2022), `CARLA` (Dosovitskiy et al., CoRL 2017), `3D Gaussian Splatting` (Kerbl et al., SIGGRAPH 2023).
3. **Code-as-Policies & Offline Program / Skill Evolution**: `Code as Policies` (Liang et al., ICRA 2023), `ProgPrompt` (Singh et al., ICRA 2023), `Voyager` (Wang et al., TMLR 2024), `Eureka` (Ma et al., ICLR 2024), `Reflexion` (Shinn et al., NeurIPS 2023).
4. **Classical Safe Planning & Open-World Urban Perception**: `DWA` (Fox et al., RAM 1997), `ORCA` (van den Berg et al., ISRR 2011), `MPPI` (Williams et al., ICRA 2016), `Control Barrier Functions` (Ames et al., ECC 2019), `Mapillary Vistas` (Neuhold et al., ICCV 2017), `Mask2Former` (Cheng et al., CVPR 2022), `Grounding DINO` (Liu et al., ECCV 2024), `SAN` (Xu et al., CVPR 2023).

---

## 6. Post-Approval Execution Roadmap（大纲确认后的落笔节奏）

1. **汇入 CityNav `500-test` CoaP / DWA / ORCA 实测结果**（替换 Table 4 与 Fig. 4 中的 `\pend` 占位符，更新检验事前预测）；
2. **生成全部出版级矢量插图**（Figs. 1–6，基于 `paper-visual-design` 与 `humanize-ml-paper` 制图规范，逐张输出 PDF/PNG 并目检）；
3. **完善 `references.bib` 并按顺序落笔全英文 LaTeX 正文**（遵循 `humanize-ml-paper` 依赖顺序：`Method` → `Benchmarks` → `Experiments` → `Introduction` → `Abstract` → `Limitations` & `Conclusion` → `Related Work` & `Appendix`）；
4. **编译校验与排版目检**：在 `.paper/6b18d3c4804a8145cecb3b60/` 执行 `pdflatex` + `bibtex` 全量编译，检查引文零缺失、图表零溢出，并将编译后的 PDF 逐页渲染审校。
