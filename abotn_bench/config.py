"""Central configuration, dataset splits, method catalog, and ABot-N1 paper reference tables."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EDEN_ROOT = Path(os.environ.get("CITYNAV_EDEN_ROOT", PROJECT_ROOT / ".eden")).resolve()
BASELINES_RUNTIME = EDEN_ROOT / "baselines"
ABOTN_RUNTIME = EDEN_ROOT / "abotn_bench"
ABOTN_REPO_ROOT = ABOTN_RUNTIME / "ABot-Navigation"
ABOTN_RENDER_SITE = ABOTN_RUNTIME / "render-site"
UNIFIED_SCENES_ROOT = ABOTN_RUNTIME / "scenes_unified"
RESULTS_ROOT = EDEN_ROOT / "results" / "abotn_bench"

DEFAULT_DATASET_ROOT = Path(
    "/inspire/qb-ilm2/project/spatiotemporal-intelligence-research/ky26298/Datasets/ABotN-PointBench/datasets"
)
DATASET_ROOT = Path(os.environ.get("ABOTN_DATASET_ROOT", str(DEFAULT_DATASET_ROOT))).resolve()
DEFAULT_RENDER_URL = os.environ.get("ABOTN_RENDER_URL", "http://127.0.0.1:7036/render_gs")


def ensure_abotn_on_path() -> None:
    """Ensure upstream `abotn_evaluator` package is importable."""
    repo_str = str(ABOTN_REPO_ROOT)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)


SPLIT_CONFIGS: dict[str, dict[str, Any]] = {
    "outdoor": {
        "id": "outdoor",
        "label": "ABotN-PointBench · Outdoor",
        "short_label": "PointBench Outdoor",
        "task_type": "point_goal",
        "mode": "outdoor",
        "data_dir": str(DATASET_ROOT / "ABotN-PointBench" / "Outdoor" / "annotations"),
        "map_dir": str(DATASET_ROOT / "ABotN-PointBench" / "Outdoor" / "occmaps"),
        "arrive_threshold": 0.5,
        "collision_threshold": 3,
        "occ_dilation_meters": 0.5,
        "render_scale": 1.0,
        "max_steps": 100,
        "primary_sr_label": "SR<3col",
        "primary_spl_label": "SPL",
        "description": "15 real-world outdoor 3DGS scenes · 225 tasks · Low [5-20m] / Medium [20-35m] / High [35-50m] · collision budget < 3",
    },
    "indoor": {
        "id": "indoor",
        "label": "ABotN-PointBench · Indoor",
        "short_label": "PointBench Indoor",
        "task_type": "point_goal",
        "mode": "indoor",
        "data_dir": str(DATASET_ROOT / "ABotN-PointBench" / "Indoor" / "annotations"),
        "map_dir": str(DATASET_ROOT / "ABotN-PointBench" / "Indoor" / "occmaps"),
        "arrive_threshold": 0.5,
        "collision_threshold": 1,
        "occ_dilation_meters": 0.2,
        "render_scale": 1.0,
        "max_steps": 100,
        "primary_sr_label": "SR<1col",
        "primary_spl_label": "SPL",
        "description": "16 real-world indoor 3DGS scenes · 240 tasks · Low (8 easy) / High (8 hard) · strict 0-collision budget",
    },
    "poi": {
        "id": "poi",
        "label": "ABotN-POIBench · Commercial POI",
        "short_label": "POIBench",
        "task_type": "poi_goal",
        "mode": "outdoor",
        "data_dir": str(DATASET_ROOT / "ABotN-POIBench" / "annotations"),
        "map_dir": str(DATASET_ROOT / "ABotN-POIBench" / "occmaps"),
        "arrive_threshold": 2.0,
        "collision_threshold": 1,
        "collision_mode": "hard",
        "occ_dilation_meters": 0.5,
        "render_scale": 1.5,
        "max_steps": 100,
        "primary_sr_label": "SR<2m",
        "primary_spl_label": "SPL",
        "description": "11 commercial areas (126k m²) · 163 named POI entrances · hard collision termination + 2m terminal exemption",
    },
}

# Exact reference metrics reported in ABot-N1 (arXiv:2607.10383) Tables 3, 4, 5
PAPER_BENCHMARK_RESULTS: dict[str, list[dict[str, Any]]] = {
    "outdoor": [
        {"method": "GNM", "id": "gnm", "sr_all": 39.1, "sr_l": 66.7, "sr_m": 32.0, "sr_h": 18.7, "spl_all": 36.7, "spl_l": 65.3, "spl_m": 28.4, "spl_h": 16.5, "installed": True},
        {"method": "ViNT", "id": "vint", "sr_all": 62.2, "sr_l": 92.0, "sr_m": 50.7, "sr_h": 44.0, "spl_all": 62.2, "spl_l": 92.0, "spl_m": 50.6, "spl_h": 44.0, "installed": True},
        {"method": "NoMaD", "id": "nomad", "sr_all": 56.0, "sr_l": 90.7, "sr_m": 45.3, "sr_h": 32.0, "spl_all": 55.7, "spl_l": 90.0, "spl_m": 45.3, "spl_h": 31.6, "installed": True},
        {"method": "CityWalker", "id": "citywalker", "sr_all": 48.9, "sr_l": 73.3, "sr_m": 40.0, "sr_h": 33.3, "spl_all": 48.3, "spl_l": 72.2, "spl_m": 39.7, "spl_h": 32.8, "installed": True},
        {"method": "SocialNav", "id": "socialnav", "sr_all": 72.0, "sr_l": 93.3, "sr_m": 64.0, "sr_h": 58.7, "spl_all": 71.9, "spl_l": 93.2, "spl_m": 63.9, "spl_h": 58.7, "installed": True},
        {"method": "ABot-N0", "id": "abot-n0", "sr_all": 76.9, "sr_l": 93.3, "sr_m": 72.0, "sr_h": 65.3, "spl_all": 76.9, "spl_l": 93.3, "spl_m": 72.0, "spl_h": 65.3, "installed": False},
        {"method": "ABot-N1†", "id": "abot-n1-dagger", "sr_all": 92.0, "sr_l": 98.7, "sr_m": 90.7, "sr_h": 86.7, "spl_all": 90.7, "spl_l": 96.7, "spl_m": 89.4, "spl_h": 85.8, "installed": False},
        {"method": "ABot-N1", "id": "abot-n1", "sr_all": 92.9, "sr_l": 96.0, "sr_m": 94.7, "sr_h": 88.0, "spl_all": 91.4, "spl_l": 95.6, "spl_m": 92.3, "spl_h": 86.4, "installed": False},
    ],
    "indoor": [
        {"method": "GNM", "id": "gnm", "sr_all": 26.7, "sr_l": 30.8, "sr_h": 22.5, "spl_all": 26.6, "spl_l": 30.6, "spl_h": 22.5, "installed": True},
        {"method": "ViNT", "id": "vint", "sr_all": 27.9, "sr_l": 32.5, "sr_h": 23.3, "spl_all": 27.9, "spl_l": 32.4, "spl_h": 23.3, "installed": True},
        {"method": "NoMaD", "id": "nomad", "sr_all": 20.0, "sr_l": 20.8, "sr_h": 19.2, "spl_all": 19.6, "spl_l": 20.5, "spl_h": 18.6, "installed": True},
        {"method": "CityWalker", "id": "citywalker", "sr_all": 21.7, "sr_l": 23.3, "sr_h": 20.0, "spl_all": 21.6, "spl_l": 23.3, "spl_h": 19.9, "installed": True},
        {"method": "SocialNav", "id": "socialnav", "sr_all": 42.5, "sr_l": 46.7, "sr_h": 38.3, "spl_all": 42.5, "spl_l": 46.7, "spl_h": 38.3, "installed": True},
        {"method": "ABot-N0", "id": "abot-n0", "sr_all": 89.6, "sr_l": 91.7, "sr_h": 87.5, "spl_all": 85.6, "spl_l": 87.5, "spl_h": 83.7, "installed": False},
        {"method": "ABot-N1†", "id": "abot-n1-dagger", "sr_all": 90.4, "sr_l": 92.5, "sr_h": 88.3, "spl_all": 89.4, "spl_l": 91.5, "spl_h": 87.4, "installed": False},
        {"method": "ABot-N1", "id": "abot-n1", "sr_all": 95.4, "sr_l": 95.0, "sr_h": 95.8, "spl_all": 93.7, "spl_l": 93.3, "spl_h": 94.2, "installed": False},
    ],
    "poi": [
        {"method": "ViNT", "id": "vint", "sr_all": 19.0, "spl_all": 18.2, "installed": True},
        {"method": "ABot-N0", "id": "abot-n0", "sr_all": 20.9, "spl_all": 17.7, "installed": False},
        {"method": "OmniNav (vanilla)", "id": "omninav-vanilla", "sr_all": 23.9, "spl_all": 22.4, "installed": False},
        {"method": "OmniNav (BridgeNav)", "id": "omninav-bridgenav", "sr_all": 34.4, "spl_all": 31.5, "installed": False},
        {"method": "POINav", "id": "poinav", "sr_all": 42.3, "spl_all": 40.3, "installed": False},
        {"method": "ABot-N1†", "id": "abot-n1-dagger", "sr_all": 69.9, "spl_all": 59.8, "installed": False},
        {"method": "ABot-N1", "id": "abot-n1", "sr_all": 77.3, "spl_all": 72.6, "installed": False},
    ],
}

METHOD_CATALOG: list[dict[str, Any]] = [
    {
        "id": "coap",
        "name": "CoaP (Ours · 3DGS RGB-D)",
        "group": "Ours (CoaP)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": True,
        "needs_vlm": False,
        "checkpoint": "",
        "description": "Code-Only-as-Policy：3DGS 像素对齐深度反投影合成虚拟 2D LiDAR + 24 技能库 + 光滑轨迹簇 + 安全护盾（零训练跨域迁移）",
    },
    {
        "id": "socialnav",
        "name": "SocialNav (CVPR 2026)",
        "group": "论文基线 (ABot-N1)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": True,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "checkpoints/socialnav/model-00002-of-00002.safetensors",
        "description": "Qwen2.5-VL-SAFE-GRPO + Flow Expert（论文 Outdoor 72.0% / Indoor 42.5%）",
    },
    {
        "id": "citywalker",
        "name": "CityWalker (CVPR 2025)",
        "group": "论文基线 (ABot-N1)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": True,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "src/Navigation-Model-Zoo/CityWalker_PG_Official/citywalker.onnx",
        "description": "5 帧历史 RGB + 相对位姿与目标点端到端预测 5 步航点（论文 Outdoor 48.9% / Indoor 21.7%）",
    },
    {
        "id": "vint",
        "name": "ViNT (CoRL 2023)",
        "group": "论文基线 (ABot-N1)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": True,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "checkpoints/vint.pth",
        "description": "Visual Navigation Transformer 拓扑子目标图导航（论文 Outdoor 62.2% / Indoor 27.9% / POI 19.0%）",
    },
    {
        "id": "nomad",
        "name": "NoMaD (ICRA 2024)",
        "group": "论文基线 (ABot-N1)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": True,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "checkpoints/nomad.pth",
        "description": "Goal-Masked Diffusion Policy 拓扑视觉扩散导航（论文 Outdoor 56.0% / Indoor 20.0%）",
    },
    {
        "id": "gnm",
        "name": "GNM (ICRA 2023)",
        "group": "论文基线 (ABot-N1)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": True,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "checkpoints/gnm.pth",
        "description": "General Navigation Model 跨具身图像目标导航（论文 Outdoor 39.1% / Indoor 26.7%）",
    },
    {
        "id": "mbra",
        "name": "MBRA (2025)",
        "group": "扩展点目标基线 (.eden)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "src/Navigation-Model-Zoo/MBRA_PG_Official/mbra.onnx",
        "description": "6 帧 96×96 RGB 轻量行为克隆点目标导航（复用 .eden/baselines 权重）",
    },
    {
        "id": "s2e-bc",
        "name": "S2E-BC (ICLR 2026)",
        "group": "扩展点目标基线 (.eden)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "src/Navigation-Model-Zoo/S2E/s2e.onnx",
        "description": "11 帧 256×256 RGB 长时序行为克隆点目标导航（复用 .eden/baselines 权重）",
    },
    {
        "id": "flowpilot",
        "name": "FlowPilot (CoRL 2026)",
        "group": "扩展点目标基线 (.eden)",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "src/Navigation-Model-Zoo/FlowPilot_Official/flowpilot_dst_dune_vitb14_streaming_point_goal.onnx",
        "description": "流式 ViT-B/14 多模态点目标策略（复用 .eden/baselines 权重）",
    },
    {
        "id": "vlm-agent",
        "name": "VLM Agent (Qwen2.5-VL · 三视角)",
        "group": "多模态大模型 Agent",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": False,
        "needs_vlm": True,
        "checkpoint": "",
        "description": "复用本地 vLLM（Qwen2.5-VL-7B）读取左/前/右三视角 3DGS RGB 与 POI 门店名/目标方向做闭环推理控车",
    },
    {
        "id": "direct",
        "name": "Direct-to-Goal (几何基线)",
        "group": "诊断与验证基线",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "",
        "description": "无视觉纯几何直走目标基线（用于验证坐标系与碰撞检测对齐）",
    },
    {
        "id": "random",
        "name": "RandomPointGoalAgent (官方示例)",
        "group": "诊断与验证基线",
        "tasks": ["outdoor", "indoor", "poi"],
        "paper_baseline": False,
        "needs_depth": False,
        "needs_vlm": False,
        "checkpoint": "",
        "description": "ABotN-Bench 风格带噪声随机前进诊断基线",
    },
]


def method_available(method_info: dict[str, Any]) -> bool:
    ckpt = method_info.get("checkpoint", "")
    if not ckpt:
        return True
    return (BASELINES_RUNTIME / ckpt).exists()
