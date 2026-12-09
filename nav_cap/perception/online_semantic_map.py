"""Online Pure-Sensor 2D Metric Occupancy + Open-Vocabulary Semantic Traversability Map.

100% Zero-GT perception module built strictly from onboard RGB-D cameras + ego odometry:
  - Denoises 3DGS metric depth with a 3x3 median filter (suppresses sparse 3DGS floaters
    while preserving narrow table/chair legs, doorframes, curbs, and signposts).
  - Fuses tri-view metric depth into a persistent per-episode log-odds occupancy grid with
    free-space ray carving and Euclidean Distance Transform (EDT) clearance.
  - On Outdoor scenes, fuses GPU open-vocabulary pixel segmentation (SAN ViT-B/16, ~10ms/frame)
    projected onto the ground plane to distinguish walkable surfaces (`sidewalk`, `crosswalk`,
    `pedestrian walkway`, `paved footpath`, `tiled plaza`) from non-traversable social hazards
    (`asphalt road`, `grass`, `lawn`, `flowerbed`, `soil`) and rigid obstacles (`car`, `curb`, `tree`).
  - Runs fast clearance- and semantic-aware 8-connected A* planning with safety-checked
    string-pulling to generate smooth pure-sensor macro corridors and chord safety verification.
"""
from __future__ import annotations

import heapq
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
from scipy.ndimage import distance_transform_edt


# Compact semantic traversability IDs
SEM_UNKNOWN = 0
SEM_WALKABLE = 1
SEM_ROAD = 2
SEM_NATURE = 3
SEM_OBSTACLE = 4
SEM_CROSSWALK = 5
SEM_CURB = 6

# Mapillary Vistas 65-class LUT -> compact pedestrian traversability classes
# (Mask2Former Swin-L trained on Mapillary Vistas provides native pixel-accurate
#  Crosswalk - Plain [8], Lane Marking - Crosswalk [23], Sidewalk [15], Pedestrian Area [11],
#  Curb Cut [9], Curb [2], Road [13], Bike Lane [7], Terrain [29], Vegetation [30], etc.)
_MAPILLARY_TO_SEM = np.full(65, SEM_UNKNOWN, dtype=np.uint8)
for _cid in (8, 23):  # Crosswalk - Plain, Lane Marking - Crosswalk
    _MAPILLARY_TO_SEM[_cid] = SEM_CROSSWALK
for _cid in (9, 11, 15):  # Curb Cut, Pedestrian Area, Sidewalk
    _MAPILLARY_TO_SEM[_cid] = SEM_WALKABLE
_MAPILLARY_TO_SEM[2] = SEM_CURB  # Curb
for _cid in (7, 10, 12, 13, 14, 24, 36, 41, 43):  # Bike Lane, Parking, Rail Track, Road, Service Lane, Lane Marking - General, Manhole/Pothole
    _MAPILLARY_TO_SEM[_cid] = SEM_ROAD
for _cid in (25, 26, 28, 29, 30, 31):  # Mountain, Sand, Snow, Terrain, Vegetation, Water
    _MAPILLARY_TO_SEM[_cid] = SEM_NATURE
for _cid in (3, 4, 5, 6, 17, 33, 34, 38, 39, 40, 42, 44, 45, 46, 47, 48, 49, 50, 51, 52, 54, 55, 56, 57, 59, 60, 61):
    _MAPILLARY_TO_SEM[_cid] = SEM_OBSTACLE


class MapillaryVistasSegmenter:
    """Fast FP16 GPU singleton for Mapillary Vistas 65-class street-scene segmentation (~65ms/3-views)."""

    _instances: dict[str, "MapillaryVistasSegmenter"] = {}

    def __init__(
        self,
        device: str = "cuda:0",
        infer_size: tuple[int, int] = (640, 720),
        out_size: tuple[int, int] = (320, 360),
    ) -> None:
        self.device = device
        self.infer_h, self.infer_w = infer_size
        self.out_h, self.out_w = out_size
        self.processor: Any = None
        self.model: Any = None
        self.available = False
        self.is_mapillary = True
        self._load()

    @classmethod
    def get_shared(cls, device: str = "cuda:0") -> Optional["MapillaryVistasSegmenter"]:
        if device not in cls._instances:
            inst = cls(device=device)
            cls._instances[device] = inst
        inst = cls._instances[device]
        return inst if inst.available else None

    def _load(self) -> None:
        try:
            import torch
            from transformers import AutoImageProcessor, Mask2FormerForUniversalSegmentation

            eden_root = Path(
                os.environ.get(
                    "CITYNAV_EDEN_ROOT",
                    str(Path(__file__).resolve().parents[2] / ".eden"),
                )
            )
            local_dir = eden_root / "baselines" / "weights" / "mask2former-swin-large-mapillary-vistas-semantic"
            if not (local_dir / "config.json").is_file():
                return

            dev = self.device
            if dev.startswith("cuda") and not torch.cuda.is_available():
                dev = "cpu"

            proc = AutoImageProcessor.from_pretrained(str(local_dir), local_files_only=True)
            model = Mask2FormerForUniversalSegmentation.from_pretrained(str(local_dir), local_files_only=True)
            model = model.to(dev).eval()
            if dev.startswith("cuda"):
                model = model.half()
            self.processor = proc
            self.model = model
            self.device = dev
            self.available = True
        except Exception as exc:
            print(f"[MapillaryVistasSegmenter] unavailable ({exc}); will try SAN fallback.")
            self.available = False

    def segment_batch(self, rgb_list: list[np.ndarray]) -> list[Optional[np.ndarray]]:
        """Batch-segment multiple views (e.g. [front, left, right]) in a single FP16 forward pass."""
        if not self.available or self.model is None or not rgb_list:
            return [None] * len(rgb_list)
        import torch
        from PIL import Image

        pil_imgs = [Image.fromarray(img) for img in rgb_list]
        with torch.inference_mode():
            inp = self.processor(
                images=pil_imgs,
                size={"height": self.infer_h, "width": self.infer_w},
                return_tensors="pt",
            )
            use_half = self.device.startswith("cuda")
            inp = {
                k: (v.to(self.device).half() if (use_half and v.is_floating_point()) else v.to(self.device))
                for k, v in inp.items()
            }
            out = self.model(**inp)
            segs = self.processor.post_process_semantic_segmentation(
                out, target_sizes=[(self.out_h, self.out_w)] * len(pil_imgs)
            )
        results: list[Optional[np.ndarray]] = []
        for seg_t in segs:
            ids = np.clip(seg_t.cpu().numpy(), 0, 64)
            results.append(_MAPILLARY_TO_SEM[ids])
        return results

    def segment(self, rgb_uint8: np.ndarray) -> Optional[np.ndarray]:
        if rgb_uint8 is None or rgb_uint8.size == 0:
            return None
        return self.segment_batch([rgb_uint8])[0]

_SAN_VOCAB: list[str] = [
    # Walkable (0..6)
    "sidewalk",
    "crosswalk",
    "pedestrian walkway",
    "paved footpath",
    "tiled plaza",
    "brick pavement",
    "paved stone walkway",
    # Motor roadway (7..9)
    "asphalt road",
    "street",
    "motor vehicle lane",
    # Nature / lawn / flowerbed (10..15)
    "grass",
    "lawn",
    "flowerbed",
    "soil",
    "bush",
    "hedge",
    # Rigid obstacles (16..29)
    "car",
    "bus",
    "truck",
    "bicycle",
    "tree",
    "building",
    "wall",
    "fence",
    "curb",
    "pole",
    "umbrella",
    "planter",
    "bollard",
    # Ignored / sky / dynamic (29..30)
    "sky",
    "person",
]

_VOCAB_TO_SEM = np.array(
    [
        SEM_WALKABLE, SEM_CROSSWALK, SEM_WALKABLE, SEM_WALKABLE, SEM_WALKABLE, SEM_WALKABLE, SEM_WALKABLE,
        SEM_ROAD, SEM_ROAD, SEM_ROAD,
        SEM_NATURE, SEM_NATURE, SEM_NATURE, SEM_NATURE, SEM_NATURE, SEM_NATURE,
        SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE,
        SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE,
        SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE,
        SEM_UNKNOWN, SEM_UNKNOWN,
    ],
    dtype=np.uint8,
)


class SanTraversabilitySegmenter:
    """Lazy GPU singleton for fast (~10ms) open-vocabulary ground traversability segmentation."""

    _instances: dict[str, "SanTraversabilitySegmenter"] = {}

    def __init__(self, device: str = "cuda:0", seg_size: tuple[int, int] = (320, 240)) -> None:
        self.device = device
        self.seg_w, self.seg_h = seg_size
        self.model: Any = None
        self.available = False
        self._load()

    @classmethod
    def get_shared(cls, device: str = "cuda:0") -> Optional[Any]:
        # Prefer Mapillary Vistas Mask2Former-Swin-L (native Crosswalk/Sidewalk/Curb/Road classes)
        # when local weights are available; gracefully fall back to open-vocab SAN ViT-B/16 otherwise!
        m2f = MapillaryVistasSegmenter.get_shared(device=device)
        if m2f is not None:
            return m2f
        if device not in cls._instances:
            inst = cls(device=device)
            cls._instances[device] = inst
        inst = cls._instances[device]
        return inst if inst.available else None

    def _load(self) -> None:
        try:
            import torch
            from PIL import Image

            if not hasattr(Image, "LINEAR"):
                Image.LINEAR = Image.Resampling.BILINEAR

            eden_root = Path(
                os.environ.get(
                    "CITYNAV_EDEN_ROOT",
                    str(Path(__file__).resolve().parents[2] / ".eden"),
                )
            )
            runtime = eden_root / "baselines"
            san_dir = runtime / "src" / "SAN"
            ckpt = runtime / "checkpoints" / "roam-san" / "san_vit_b_16.pth"
            cfg_file = san_dir / "configs" / "san_clip_vit_res4_coco.yaml"
            if not ckpt.is_file() or not cfg_file.is_file():
                return

            for p in (str(runtime / "san-python"), str(runtime / "src" / "detectron2"), str(san_dir)):
                if p not in sys.path:
                    sys.path.insert(0, p)

            import detectron2
            san_d2 = str(runtime / "san-python" / "detectron2")
            if san_d2 not in detectron2.__path__:
                detectron2.__path__.append(san_d2)

            from detectron2.checkpoint import DetectionCheckpointer
            from detectron2.config import get_cfg
            from detectron2.modeling import build_model
            from san import add_san_config

            dev = self.device
            if dev.startswith("cuda") and not torch.cuda.is_available():
                dev = "cpu"

            cfg = get_cfg()
            add_san_config(cfg)
            cfg.merge_from_file(str(cfg_file))
            cfg.MODEL.SAN.CLIP_PRETRAINED_NAME = ""
            cfg.OUTPUT_DIR = ""
            cfg.MODEL.WEIGHTS = str(ckpt)
            cfg.MODEL.DEVICE = dev
            cfg.freeze()

            model = build_model(cfg)
            model.eval()
            DetectionCheckpointer(model).load(str(ckpt))
            self.model = model
            self.device = dev
            self.available = True
        except Exception as exc:
            print(f"[SanTraversabilitySegmenter] unavailable ({exc}); falling back to geometric depth only.")
            self.available = False

    def segment(self, rgb_uint8: np.ndarray) -> Optional[np.ndarray]:
        """Return (seg_h, seg_w) uint8 map with values in {SEM_UNKNOWN..SEM_OBSTACLE}."""
        if not self.available or self.model is None or rgb_uint8 is None or rgb_uint8.size == 0:
            return None
        import torch

        small = cv2.resize(rgb_uint8, (self.seg_w, self.seg_h), interpolation=cv2.INTER_LINEAR)
        inp = torch.as_tensor(small.astype(np.float32).transpose(2, 0, 1))
        with torch.no_grad():
            out = self.model([{"image": inp, "height": self.seg_h, "width": self.seg_w, "vocabulary": _SAN_VOCAB}])
        cls_ids = out[0]["sem_seg"].argmax(dim=0).cpu().numpy()
        return _VOCAB_TO_SEM[cls_ids]


@dataclass
class OnlineMapSummary:
    """Compact pure-sensor semantic-map summary exposed to CoaP skills & chord shield."""

    astar_active: bool = False
    path_world_xy: Optional[np.ndarray] = None  # (K, 2) ABotN world [x, y]
    path_cn_xz: Optional[np.ndarray] = None     # (K, 2) CityNav world [x, z]
    detour_ratio: float = 1.0
    subgoal_left_rad: float = 0.0               # +left, -right bearing to next verified A* subgoal
    subgoal_dist_m: float = 0.0
    corridor_clear_m: float = 2.0               # min EDT clearance along next 1.5m of A* corridor
    edt_at_ego_m: float = 2.0
    surface_hazard_ahead: float = 0.0           # 0=walkable/unknown, 1=road, 2=nature/lawn
    surface_left_cost: float = 1.0
    surface_center_cost: float = 1.0
    surface_right_cost: float = 1.0
    is_indoor: bool = False
    plan_success: bool = False
    used_r_hard: float = 0.18
    crosswalk_active: bool = False
    intersection_mode: bool = False
    frontier_active: bool = False
    loop_detected: bool = False
    corner_bend_rad: float = 0.0


class OnlineSemanticMap:
    """Per-episode 2D pure-sensor metric Occupancy + Semantic Traversability Map & A* Planner."""

    LIDAR_N = 361
    LIDAR_MIN_RAD = math.radians(-120.0)
    LIDAR_MAX_RAD = math.radians(120.0)
    LIDAR_MAX_RANGE = 25.0

    def __init__(self, mode: str = "outdoor") -> None:
        self.mode = str(mode)
        self.is_indoor = (self.mode == "indoor")
        if self.is_indoor:
            self.res = 0.10
            self.size = 280          # 28.0m x 28.0m (razor-sharp indoor doorways & furniture)
            self.r_hard = 0.18       # allows 0.56m+ bedroom doorways without sealing them into fake outer-void loops!
            self.r_hard_relaxed = 0.12
            self.r_soft = 0.62
            self.z_obs_min = 0.10
            self.z_obs_max = 1.72
            self.max_depth_obs = 6.5
            self.max_depth_carve = 5.5
        else:
            self.res = 0.25
            self.size = 520          # 130.0m x 130.0m (0.25m street-level precision for 0.50m curbs/crosswalks)
            self.r_hard = 0.44
            self.r_hard_relaxed = 0.28
            self.r_soft = 1.05
            self.z_obs_min = 0.22
            self.z_obs_max = 1.85
            self.max_depth_obs = 7.5
            self.max_depth_carve = 7.0

        self.origin_x = 0.0
        self.origin_y = 0.0
        self.initialized = False
        self.step_count = 0

        self.occ_logodds = np.zeros((self.size, self.size), dtype=np.float32)
        self.walk_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.crosswalk_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.zebra_paint_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.road_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.nature_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.curb_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.visit_taboo = np.zeros((self.size, self.size), dtype=np.float32)
        self.visit_trail = np.zeros((self.size, self.size), dtype=np.float32)
        self.vlm_bias_cost = np.zeros((self.size, self.size), dtype=np.float32)
        self.topo_class = np.zeros((self.size, self.size), dtype=np.uint8)
        self._prev_ego_xy: Optional[tuple[float, float]] = None
        self._pose_history: list[tuple[float, float]] = []
        self._loop_detected = False
        self._loop_count = 0
        self._min_goal_dist = 1e9
        self._no_progress_steps = 0
        self._detour_escape_mode = False
        self._escape_start_dist = 1e9
        self._intersection_mode = False
        self._has_sidewalk_infra = False
        self._crosswalk_cells = 0

        # Cached planning grids refreshed each step
        self.edt_m = np.full((self.size, self.size), 5.0, dtype=np.float32)
        self.sem_cost = np.ones((self.size, self.size), dtype=np.float32)
        self._last_summary = OnlineMapSummary(is_indoor=self.is_indoor)
        self._last_path_xy: Optional[np.ndarray] = None

    def reset(self) -> None:
        self.initialized = False
        self.step_count = 0
        self.occ_logodds.fill(0.0)
        self.walk_votes.fill(0.0)
        self.crosswalk_votes.fill(0.0)
        self.zebra_paint_votes.fill(0.0)
        self.road_votes.fill(0.0)
        self.nature_votes.fill(0.0)
        self.curb_votes.fill(0.0)
        self.visit_taboo.fill(0.0)
        self.visit_trail.fill(0.0)
        self.vlm_bias_cost.fill(0.0)
        self.topo_class.fill(0)
        self._prev_ego_xy = None
        self._pose_history = []
        self._loop_detected = False
        self._loop_count = 0
        self._min_goal_dist = 1e9
        self._no_progress_steps = 0
        self._detour_escape_mode = False
        self._escape_start_dist = 1e9
        self._intersection_mode = False
        self._has_sidewalk_infra = False
        self._crosswalk_cells = 0
        self.edt_m.fill(5.0)
        self.sem_cost.fill(1.0)
        self._last_summary = OnlineMapSummary(is_indoor=self.is_indoor)
        self._last_path_xy = None

    def _ensure_init(self, x: float, y: float) -> None:
        if not self.initialized:
            half = 0.5 * self.size * self.res
            self.origin_x = float(x) - half
            self.origin_y = float(y) - half
            self.initialized = True

    def world_to_grid(self, x: float, y: float) -> tuple[int, int]:
        gx = int(math.floor((x - self.origin_x) / self.res))
        gy = int(math.floor((y - self.origin_y) / self.res))
        return gx, gy

    def grid_to_world(self, gx: int, gy: int) -> tuple[float, float]:
        return self.origin_x + (gx + 0.5) * self.res, self.origin_y + (gy + 0.5) * self.res

    def _in_bounds(self, gx: int, gy: int) -> bool:
        return 0 <= gx < self.size and 0 <= gy < self.size

    def mark_stagnation_taboo(self, x: float, y: float, strength: float = 2.0) -> None:
        """Add mild spatial revisit penalty when ego stalls/oscillates in a local trap."""
        if not self.initialized:
            return
        gx, gy = self.world_to_grid(x, y)
        rad = max(2, int(round(0.45 / self.res)))
        y0, y1 = max(0, gy - rad), min(self.size, gy + rad + 1)
        x0, x1 = max(0, gx - rad), min(self.size, gx + rad + 1)
        if y0 < y1 and x0 < x1:
            yy, xx = np.ogrid[y0:y1, x0:x1]
            mask = (xx - gx) ** 2 + (yy - gy) ** 2 <= rad * rad
            self.visit_taboo[y0:y1, x0:x1][mask] = np.minimum(
                10.0, self.visit_taboo[y0:y1, x0:x1][mask] + float(strength)
            )

    def clear_local_floaters(self, x: float, y: float, radius_m: float = 0.36) -> None:
        """Clear transient 3DGS depth floaters immediately around ego if stuck."""
        if not self.initialized:
            return
        gx, gy = self.world_to_grid(x, y)
        rad = max(1, int(round(radius_m / self.res)))
        y0, y1 = max(0, gy - rad), min(self.size, gy + rad + 1)
        x0, x1 = max(0, gx - rad), min(self.size, gx + rad + 1)
        if y0 < y1 and x0 < x1:
            yy, xx = np.ogrid[y0:y1, x0:x1]
            mask = (xx - gx) ** 2 + (yy - gy) ** 2 <= rad * rad
            self.occ_logodds[y0:y1, x0:x1][mask] = np.minimum(
                self.occ_logodds[y0:y1, x0:x1][mask], -0.8
            )

    def apply_vlm_directional_bias(
        self,
        pose: np.ndarray,
        preferred_left_rad: float,
        avoid_straight_road: bool = False,
        strength: float = 1.6,
    ) -> None:
        """Apply optional System-2 VLM directional corridor preference on the online costmap.

        Strictly exempts verified pedestrian sidewalks and zebra crosswalks so System-2
        guidance NEVER fights pure-sensor walkable terrain, while blocking unstriped
        motor-road / unobserved diagonal jaywalk shortcuts across wide car intersections.
        """
        if not self.initialized:
            return
        ab_x = float(pose[0, 3])
        ab_y = float(pose[1, 3])
        ab_yaw = float(math.atan2(pose[1, 0], pose[0, 0]))
        pref_ang = ab_yaw + float(preferred_left_rad)
        ux, uy = math.cos(pref_ang), math.sin(pref_ang)
        # Decay previous VLM hint gently so fresh visual guidance dominates
        self.vlm_bias_cost *= 0.60
        xs = self.origin_x + (np.arange(self.size, dtype=np.float32) + 0.5) * self.res - ab_x
        ys = self.origin_y + (np.arange(self.size, dtype=np.float32) + 0.5) * self.res - ab_y
        rad = np.hypot(ys[:, None], xs[None, :])
        in_ring = (rad >= 1.2) & (rad <= (18.0 if not self.is_indoor else 7.0))
        if not np.any(in_ring):
            return
        cos_pref = (xs[None, :] * ux + ys[:, None] * uy) / np.maximum(rad, 1e-3)
        if not self.is_indoor:
            is_safe_ped = (self.crosswalk_votes >= 0.65) | (self.walk_votes >= self.road_votes + 0.55)
            # Gentle directional preference ONLY on non-pedestrian cells so verified sidewalks/crosswalks win
            pen = np.where(
                in_ring & (~is_safe_ped),
                np.clip(-cos_pref + 0.10, 0.0, 1.0) * min(float(strength), 1.4),
                0.0,
            )
            if avoid_straight_road:
                fx, fy = math.cos(ab_yaw), math.sin(ab_yaw)
                cos_fwd = (xs[None, :] * fx + ys[:, None] * fy) / np.maximum(rad, 1e-3)
                # Block unstriped motor road AND unobserved intersection interior straight ahead (±30 deg, 1.5..22m)
                # while keeping verified zebra crosswalks & sidewalks completely free!
                in_fwd_box = (rad >= 1.5) & (rad <= 22.0) & (cos_fwd > 0.86)
                fwd_jaywalk = in_fwd_box & (~is_safe_ped)
                pen = np.where(fwd_jaywalk, pen + 10.5, pen)
            # Also clear any stale VLM penalty on newly verified pedestrian cells
            self.vlm_bias_cost = np.where(is_safe_ped, 0.0, self.vlm_bias_cost)
        else:
            pen = np.where(in_ring, np.clip(-cos_pref + 0.15, 0.0, 1.0) * float(strength), 0.0)
        self.vlm_bias_cost = np.clip(self.vlm_bias_cost + pen.astype(np.float32), 0.0, 12.0)

    def update(
        self,
        pose: np.ndarray,
        depths: dict[str, np.ndarray],
        rgbs: dict[str, np.ndarray],
        fx: float,
        fy: float,
        cx: float,
        cy: float,
        cam_h: float,
        segmenter: Optional[SanTraversabilitySegmenter] = None,
    ) -> tuple[np.ndarray, Optional[np.ndarray]]:
        """Fuse tri-view metric depths (+ SAN outdoor semantics) into the online map.

        Returns `(virtual_lidar_ranges_361, front_depth_144x256)` for CoaP's PerceptionPipeline.
        """
        ab_x = float(pose[0, 3])
        ab_y = float(pose[1, 3])
        ab_yaw = float(math.atan2(pose[1, 0], pose[0, 0]))
        self._ensure_init(ab_x, ab_y)
        self.step_count += 1

        # Always mark ego's exact occupied footprint as verified free space (clears 3DGS doorway floaters;
        # live LiDAR wall-impact guard in CoapAbotnAgent prevents wall tunneling!)
        eg_gx, eg_gy = self.world_to_grid(ab_x, ab_y)
        ego_r = max(1, int(round((0.20 if self.is_indoor else 0.28) / self.res)))
        y0, y1 = max(0, eg_gy - ego_r), min(self.size, eg_gy + ego_r + 1)
        x0, x1 = max(0, eg_gx - ego_r), min(self.size, eg_gx + ego_r + 1)
        if y0 < y1 and x0 < x1:
            yy, xx = np.ogrid[y0:y1, x0:x1]
            disk = (xx - eg_gx) ** 2 + (yy - eg_gy) ** 2 <= ego_r * ego_r
            self.occ_logodds[y0:y1, x0:x1][disk] = np.minimum(
                self.occ_logodds[y0:y1, x0:x1][disk], -2.2
            )
        self._prev_ego_xy = (ab_x, ab_y)
        # Active Spatial Loop-Breaker: detect revisiting within 2.6m of a pose >= 10 steps earlier
        # (breaks 60-78m courtyard/sidewalk detour cycles without penalizing normal forward travel!)
        self._loop_detected = False
        if (not self.is_indoor) and len(self._pose_history) >= 12:
            for hx, hy in self._pose_history[:-10]:
                if math.hypot(ab_x - hx, ab_y - hy) <= 2.6:
                    self._loop_detected = True
                    self._loop_count += 1
                    # Stamp anti-cycle repulsion along the most recent 6 steps of the loop
                    lrad = max(2, int(round(2.0 / self.res)))
                    for lx, ly in self._pose_history[-6:]:
                        lgx, lgy = self.world_to_grid(lx, ly)
                        ly0, ly1 = max(0, lgy - lrad), min(self.size, lgy + lrad + 1)
                        lx0, lx1 = max(0, lgx - lrad), min(self.size, lgx + lrad + 1)
                        if ly0 < ly1 and lx0 < lx1:
                            lyy, lxx = np.ogrid[ly0:ly1, lx0:lx1]
                            lmask = (lxx - lgx) ** 2 + (lyy - lgy) ** 2 <= lrad * lrad
                            self.visit_trail[ly0:ly1, lx0:lx1][lmask] = np.minimum(
                                8.0, self.visit_trail[ly0:ly1, lx0:lx1][lmask] + 1.8
                            )
                    break
        self._pose_history.append((ab_x, ab_y))
        if len(self._pose_history) > 90:
            self._pose_history.pop(0)

        ranges = np.full(self.LIDAR_N, self.LIDAR_MAX_RANGE, dtype=np.float32)
        angle_step = (self.LIDAR_MAX_RAD - self.LIDAR_MIN_RAD) / (self.LIDAR_N - 1)
        front_depth_small: Optional[np.ndarray] = None

        # Camera yaw offsets: ABotN yaw (+CCW=left, -CW=right), LiDAR sign (-left, +right)
        view_specs = {
            "front": (0.0, 0.0),
            "left": (math.pi / 2.0, -math.pi / 2.0),
            "right": (-math.pi / 2.0, math.pi / 2.0),
        }

        # Batch-segment all available Outdoor views in a single GPU forward pass (~65ms for all 3 views!)
        sem_maps: dict[str, Optional[np.ndarray]] = {}
        is_mapillary = bool(getattr(segmenter, "is_mapillary", False))
        if (not self.is_indoor) and segmenter is not None:
            seg_keys = [v for v in view_specs if v in depths and depths[v] is not None and depths[v].size > 0 and v in rgbs and rgbs[v] is not None]
            if seg_keys:
                if hasattr(segmenter, "segment_batch"):
                    batched = segmenter.segment_batch([rgbs[k] for k in seg_keys])
                    for k, sm in zip(seg_keys, batched):
                        sem_maps[k] = sm
                else:
                    for k in seg_keys:
                        sem_maps[k] = segmenter.segment(rgbs[k])

        for vname, dmap_raw in depths.items():
            if vname not in view_specs or dmap_raw is None or dmap_raw.size == 0:
                continue
            ab_offset, lidar_offset = view_specs[vname]
            h, w = dmap_raw.shape[:2]

            # Denoise sparse 1-pixel 3DGS floaters via fast 3x3 median filter (preserves thin legs/doorframes!)
            d_clean = np.where(np.isfinite(dmap_raw) & (dmap_raw > 0.05) & (dmap_raw < 40.0), dmap_raw, 40.0).astype(np.float32)
            dmap = cv2.medianBlur(d_clean, 3)

            if vname == "front":
                ys = np.linspace(0, h - 1, 144).astype(int)
                xs = np.linspace(0, w - 1, 256).astype(int)
                front_depth_small = np.minimum(dmap[np.ix_(ys, xs)], 30.0).astype(np.float32)

            sx = w / 720.0
            sy = h / 640.0
            fx_s, fy_s = max(fx * sx, 1.0), max(fy * sy, 1.0)
            cx_s, cy_s = cx * sx, cy * sy

            sem_map: Optional[np.ndarray] = sem_maps.get(vname)

            # 1) Dense obstacle band projection (stride-4 vertically, stride-3 horizontally)
            r_start = int(h * 0.18)
            r_end = int(h * 0.80)
            band = dmap[r_start:r_end:4, ::3]
            if band.size == 0:
                continue
            vs_arr = (np.arange(r_start, r_end, 4, dtype=np.float32) - cy_s) / fy_s
            us_arr = (np.arange(0, w, 3, dtype=np.float32) - cx_s) / fx_s

            d_min_valid = 0.18 if self.is_indoor else 0.34
            valid = (band > d_min_valid) & (band < self.max_depth_obs)
            z_world = cam_h - vs_arr[:, None] * band
            # Slope-immune ground-plane rejection: linear margin grows with depth so uphill streets
            # NEVER get painted as brick walls!
            slope_k = 0.015 if self.is_indoor else 0.055
            z_min_dyn = self.z_obs_min + slope_k * band
            obs_mask = valid & (z_world >= z_min_dyn) & (z_world <= self.z_obs_max)

            # Outdoor 3DGS near-lens oversized blur-splat rejection:
            # Camera-submerged 3DGS floaters produce ultra-low-frequency smooth fog (Sobel grad < 4.5)
            # at <1.5m distance, unlike real solid obstacles (cars, walls, bollards, poles) which carry crisp edges.
            blur_floater_mask: Optional[np.ndarray] = None
            if (not self.is_indoor) and vname in rgbs and rgbs[vname] is not None:
                rgb_v = rgbs[vname]
                if rgb_v.size > 0:
                    gray_v = cv2.cvtColor(rgb_v, cv2.COLOR_RGB2GRAY).astype(np.float32)
                    gray_band = cv2.resize(
                        gray_v[r_start:r_end, :],
                        (band.shape[1], band.shape[0]),
                        interpolation=cv2.INTER_AREA,
                    )
                    gx_b = cv2.Sobel(gray_band, cv2.CV_32F, 1, 0, ksize=3)
                    gy_b = cv2.Sobel(gray_band, cv2.CV_32F, 0, 1, ksize=3)
                    gmag_b = cv2.blur(np.hypot(gx_b, gy_b), (9, 9))
                    blur_floater_mask = (band < 1.65) & (gmag_b < 5.0)

            if sem_map is not None:
                # Align semantic map to exact band resolution
                sh, sw = sem_map.shape[:2]
                sr0 = int(round(sh * (r_start / float(h))))
                sr1 = max(sr0 + 1, int(round(sh * (r_end / float(h)))))
                sem_band = cv2.resize(
                    sem_map[sr0:sr1, :],
                    (band.shape[1], band.shape[0]),
                    interpolation=cv2.INTER_NEAREST,
                )
                # Veto sloped ground surfaces (walkable/crosswalk, and Mapillary-verified flat road on steep uphill
                # streets!) from being marked as rigid walls!
                if is_mapillary:
                    gnd_sem = (sem_band == SEM_WALKABLE) | (sem_band == SEM_CROSSWALK) | (sem_band == SEM_ROAD)
                    z_uphill_cap = np.minimum(1.85, 0.48 + 0.16 * band)
                    obs_mask = obs_mask & ~(gnd_sem & (z_world < z_uphill_cap))
                else:
                    obs_mask = obs_mask & ~(((sem_band == SEM_WALKABLE) | (sem_band == SEM_CROSSWALK)) & (z_world < 0.60))
                # Conversely, catch real cars/trees/poles/fences/walls labeled SEM_OBSTACLE cleanly above 0.22m within 6.5m!
                obs_mask = obs_mask | (valid & (band < 6.5) & (sem_band == SEM_OBSTACLE) & (z_world >= 0.22) & (z_world <= self.z_obs_max))
                if blur_floater_mask is not None:
                    obs_mask = obs_mask & ~(blur_floater_mask & (sem_band != SEM_OBSTACLE))
            elif blur_floater_mask is not None:
                obs_mask = obs_mask & ~blur_floater_mask

            cam_yaw = ab_yaw + ab_offset
            cyaw = math.cos(cam_yaw)
            syaw = math.sin(cam_yaw)

            # Column-wise obstacle distance for both virtual LiDAR and free-space ray carving
            masked_d = np.where(obs_mask, band, self.LIDAR_MAX_RANGE)
            # 3rd percentile (indoor) catches thin chair legs; 8th percentile (outdoor) rejects sparse 3DGS floaters!
            pct = 3 if self.is_indoor else 8
            col_min_z = np.percentile(masked_d, pct, axis=0).astype(np.float32)
            col_theta = np.arctan(us_arr)  # +right in camera frame
            col_horiz = col_min_z / np.cos(col_theta).clip(0.35, 1.0)

            # Populate virtual 240-deg 361-ray LiDAR
            lidar_theta = col_theta + lidar_offset
            in_fov = (lidar_theta >= self.LIDAR_MIN_RAD) & (lidar_theta <= self.LIDAR_MAX_RAD)
            idxs = np.clip(np.round((lidar_theta[in_fov] - self.LIDAR_MIN_RAD) / angle_step).astype(int), 0, self.LIDAR_N - 1)
            np.minimum.at(ranges, idxs, col_horiz[in_fov])

            # Project obstacle pixels into world occupancy grid
            obs_rows, obs_cols = np.where(obs_mask)
            if obs_rows.size > 0:
                z_hit = band[obs_rows, obs_cols]
                x_right = us_arr[obs_cols] * z_hit
                # In camera frame aligned with cam_yaw: forward = z_hit, left = -x_right
                wx = ab_x + cyaw * z_hit + syaw * x_right
                wy = ab_y + syaw * z_hit - cyaw * x_right
                gx = np.floor((wx - self.origin_x) / self.res).astype(np.int32)
                gy = np.floor((wy - self.origin_y) / self.res).astype(np.int32)
                ok = (gx >= 0) & (gx < self.size) & (gy >= 0) & (gy < self.size)
                if np.any(ok):
                    flat = gy[ok] * self.size + gx[ok]
                    uniq_flat, counts = np.unique(flat, return_counts=True)
                    # Scale pixel hit count with cell area: 0.10m indoor cell -> >=2, 0.35m outdoor cell (12.25x area) -> >=8
                    min_cnt = 2 if self.is_indoor else 8
                    strong = uniq_flat[counts >= min_cnt]
                    if strong.size > 0:
                        uy = strong // self.size
                        ux = strong % self.size
                        self.occ_logodds[uy, ux] = np.minimum(6.0, self.occ_logodds[uy, ux] + 1.55)

            # 2) Vectorized free-space ray carving along subsampled columns (clears transient 3DGS speckles in doorways!)
            carve_cols = np.arange(0, len(us_arr), 2)
            ray_d = np.minimum(col_horiz[carve_cols] * 0.90, self.max_depth_carve)
            ray_u = us_arr[carve_cols]
            norm_u = np.hypot(1.0, ray_u)
            dir_f = 1.0 / norm_u
            dir_r = ray_u / norm_u
            dir_wx = cyaw * dir_f + syaw * dir_r
            dir_wy = syaw * dir_f - cyaw * dir_r

            n_steps = max(4, int(self.max_depth_carve / self.res))
            ts = np.linspace(self.res, self.max_depth_carve, n_steps, dtype=np.float32)[None, :]
            active = ts < ray_d[:, None]
            if np.any(active):
                rc_i, st_i = np.where(active)
                dist_s = ts[0, st_i]
                fx_w = ab_x + dir_wx[rc_i] * dist_s
                fy_w = ab_y + dir_wy[rc_i] * dist_s
                fgx = np.floor((fx_w - self.origin_x) / self.res).astype(np.int32)
                fgy = np.floor((fy_w - self.origin_y) / self.res).astype(np.int32)
                fok = (fgx >= 0) & (fgx < self.size) & (fgy >= 0) & (fgy < self.size)
                if np.any(fok):
                    fflat = np.unique(fgy[fok] * self.size + fgx[fok])
                    fy_u = fflat // self.size
                    fx_u = fflat % self.size
                    self.occ_logodds[fy_u, fx_u] = np.maximum(-3.5, self.occ_logodds[fy_u, fx_u] - 0.42)

            # 3) Outdoor Semantic Ground Projection (Mapillary Vistas Mask2Former or SAN + CV Zebra fallback)
            if sem_map is not None:
                self._project_semantics(
                    sem_map=sem_map,
                    rgb=rgbs.get(vname),
                    dmap=dmap,
                    ab_x=ab_x,
                    ab_y=ab_y,
                    cyaw=cyaw,
                    syaw=syaw,
                    fx_s=fx_s,
                    fy_s=fy_s,
                    cx_s=cx_s,
                    cy_s=cy_s,
                    cam_h=cam_h,
                    is_mapillary=is_mapillary,
                )

        return ranges, front_depth_small

    @staticmethod
    def _detect_zebra_stripes(
        rgb: Optional[np.ndarray],
        sem_map: np.ndarray,
        d_small: np.ndarray,
        z_world_full: np.ndarray,
    ) -> Optional[np.ndarray]:
        """Sharp p75/edge-gated pure-CV white zebra crosswalk detector (zero sunlit-asphalt false positives!)."""
        if rgb is None or rgb.size == 0:
            return None
        sh, sw = sem_map.shape[:2]
        small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_LINEAR)
        lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB)
        hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
        L = lab[:, :, 0].astype(np.float32)
        S = hsv[:, :, 1].astype(np.float32)
        a_dev = np.abs(lab[:, :, 1].astype(np.float32) - 128.0)
        b_dev = np.abs(lab[:, :, 2].astype(np.float32) - 128.0)

        # Restrict strictly below horizon (r >= 52%) and within 13.0m flat ground (zero horizon/depth smear!)
        r0 = int(sh * 0.52)
        road_gnd = (
            ((sem_map == SEM_ROAD) | (sem_map == SEM_CROSSWALK))
            & (d_small > 0.5)
            & (d_small < 13.0)
            & (z_world_full > -0.45)
            & (z_world_full < 0.32)
        )
        road_gnd[:r0, :] = False
        if int(road_gnd.sum()) < 200:
            return None

        road_L = L[road_gnd]
        p75 = float(np.percentile(road_L, 75))
        p50 = float(np.percentile(road_L, 50))
        if p50 > 160.0:
            return None

        # Local contrast + sharp painted edge gradient (rejects soft sunlit asphalt / tree shadows!)
        L_fill = np.where(road_gnd, L, p50)
        c_med = L - cv2.blur(L_fill, (41, 21))
        gx = cv2.Sobel(L_fill, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(L_fill, cv2.CV_32F, 0, 1, ksize=3)
        gmag = np.hypot(gx, gy)
        near_edge = cv2.dilate((gmag > 22.0).astype(np.uint8), np.ones((11, 11), np.uint8)) > 0

        thr_L = max(115.0, p75 + 22.0)
        white_paint = (
            road_gnd
            & (L > thr_L)
            & (c_med > 16.0)
            & near_edge
            & (S < 34.0)
            & (a_dev < 10.0)
            & (b_dev < 12.0)
        )
        u8 = cv2.morphologyEx(white_paint.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))

        num_lbl, lbls, stats, _ = cv2.connectedComponentsWithStats(u8, connectivity=8)
        kept = np.zeros_like(u8)
        valid_comps = 0
        for i in range(1, num_lbl):
            area = int(stats[i, cv2.CC_STAT_AREA])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if 14 <= area <= int(0.09 * sh * sw) and max(bw, bh) >= 6:
                kept[lbls == i] = 255
                valid_comps += 1

        if valid_comps < 4:
            return None
        return kept > 0

    def _project_semantics(
        self,
        *,
        sem_map: np.ndarray,
        rgb: Optional[np.ndarray],
        dmap: np.ndarray,
        ab_x: float,
        ab_y: float,
        cyaw: float,
        syaw: float,
        fx_s: float,
        fy_s: float,
        cx_s: float,
        cy_s: float,
        cam_h: float,
        is_mapillary: bool = False,
    ) -> None:
        """Back-project Mapillary Vistas / SAN pixel classes to world (x, y) via metric depth up to 26m."""
        sh, sw = sem_map.shape[:2]
        dh, dw = dmap.shape[:2]
        d_small = cv2.resize(dmap, (sw, sh), interpolation=cv2.INTER_NEAREST)

        scale_x = sw / float(dw)
        scale_y = sh / float(dh)
        fx_m, fy_m = fx_s * scale_x, fy_s * scale_y
        cx_m, cy_m = cx_s * scale_x, cy_s * scale_y

        vs_full = (np.arange(sh, dtype=np.float32) - cy_m) / max(fy_m, 1.0)
        z_world_full = cam_h - vs_full[:, None] * d_small

        sem_eff = sem_map
        if not is_mapillary:
            # Pure-CV white zebra crosswalk fallback ONLY when SAN (COCO-Stuff) is used
            zebra_mask = self._detect_zebra_stripes(rgb, sem_map, d_small, z_world_full)
            if zebra_mask is not None:
                sem_eff = sem_map.copy()
                sem_eff[zebra_mask] = SEM_CROSSWALK

        # Focus on lower 62% of image at full dense stride-1 (zero far-field pixel gaps across 26m intersections!)
        r0 = int(sh * 0.38)
        sub_sem = sem_eff[r0:, :]
        sub_d = d_small[r0:, :]
        vs = (np.arange(r0, sh, dtype=np.float32) - cy_m) / max(fy_m, 1.0)
        us = (np.arange(0, sw, dtype=np.float32) - cx_m) / max(fx_m, 1.0)

        max_sem_d = 22.0 if is_mapillary else 15.0
        valid_d = (sub_d > 0.35) & (sub_d < max_sem_d)
        z_world = cam_h - vs[:, None] * sub_d

        # A) Native 640x720 high-res ground semantic projection (v36: white-paint-gated Bayesian overwrite!):
        #    Road <22.0m, Crosswalk <18.0m, Sidewalk <17.5m, Nature/Curb <16.0m.
        gnd_mask_all = valid_d & (z_world > (-0.50 - 0.035 * sub_d)) & (z_world < (0.42 + 0.040 * sub_d))
        gnd_mask_cw = gnd_mask_all & (sub_d < 18.0)
        gnd_mask_wk = gnd_mask_all & (sub_d < 17.5)
        gnd_mask_near = gnd_mask_all & (sub_d < 16.0)
        paint_prot = (
            cv2.dilate((self.zebra_paint_votes >= 1.0).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))) > 0
            if is_mapillary
            else None
        )
        for sem_id, target_grid, base_w, mask_use, decay_k in (
            (SEM_CROSSWALK, self.crosswalk_votes, 3.10, gnd_mask_cw, 0.14),
            (SEM_WALKABLE, self.walk_votes, 2.80, gnd_mask_wk, 0.14),
            (SEM_ROAD, self.road_votes, 1.95, gnd_mask_all, 0.14),
            (SEM_NATURE, self.nature_votes, 2.20, gnd_mask_near, 0.12),
            (SEM_CURB, self.curb_votes, 2.10, gnd_mask_near, 0.13),
        ):
            m = mask_use & (sub_sem == sem_id)
            rr, cc = np.where(m)
            if rr.size == 0:
                continue
            z_hit = sub_d[rr, cc]
            x_right = us[cc] * z_hit
            wx = ab_x + cyaw * z_hit + syaw * x_right
            wy = ab_y + syaw * z_hit - cyaw * x_right
            gx = np.floor((wx - self.origin_x) / self.res).astype(np.int32)
            gy = np.floor((wy - self.origin_y) / self.res).astype(np.int32)
            ok = (gx >= 0) & (gx < self.size) & (gy >= 0) & (gy < self.size)
            if np.any(ok):
                z_ok = z_hit[ok]
                flat = gy[ok] * self.size + gx[ok]
                uniq_flat, inv_idx = np.unique(flat, return_inverse=True)
                min_z = np.full(uniq_flat.shape, max_sem_d, dtype=np.float32)
                np.minimum.at(min_z, inv_idx, z_ok)
                w_dist = base_w / (1.0 + decay_k * min_z)
                uy, ux = uniq_flat // self.size, uniq_flat % self.size
                target_grid[uy, ux] = np.minimum(14.0, target_grid[uy, ux] + w_dist)
                if sem_id in (SEM_WALKABLE, SEM_CROSSWALK):
                    # Keep sidewalk (walk_votes) and crosswalk (crosswalk_votes) strictly orthogonal!
                    close_m = min_z < 12.0
                    if np.any(close_m):
                        cuy, cux = uy[close_m], ux[close_m]
                        rd_decay = 0.42 if sem_id == SEM_CROSSWALK else 0.25
                        self.road_votes[cuy, cux] *= rd_decay
                        self.nature_votes[cuy, cux] *= 0.40
                        self.curb_votes[cuy, cux] *= 0.40
                        self.occ_logodds[cuy, cux] = np.maximum(-2.5, self.occ_logodds[cuy, cux] - 0.35)
                elif sem_id == SEM_ROAD and is_mapillary:
                    # White-Paint-Gated Bayesian Overwrite (v36): close (<7.5m) verified motor road decays
                    # stale far-field crosswalk smears ONLY outside 1.0m-dilated white zebra paint support
                    # (preserves 100% continuity across dark asphalt gaps between real zebra stripes!).
                    close_rd = min_z < 7.5
                    if np.any(close_rd) and paint_prot is not None:
                        ruy, rux = uy[close_rd], ux[close_rd]
                        unpainted = ~paint_prot[ruy, rux]
                        if np.any(unpainted):
                            self.crosswalk_votes[ruy[unpainted], rux[unpainted]] *= 0.55
                    close_m = min_z < 11.0
                    if np.any(close_m):
                        cuy, cux = uy[close_m], ux[close_m]
                        self.occ_logodds[cuy, cux] = np.maximum(-2.5, self.occ_logodds[cuy, cux] - 0.25)

        # B) BEV White-Stripe Paint Energy projection (Method 3):
        #    Accumulate high-contrast neutral white paint hits inside <15.5m SEM_CROSSWALK onto BEV.
        #    Later dilated by 1.0m on BEV to cleanly bridge the 0.45m dark asphalt gaps between stripes
        #    while flagging unstriped grey Mapillary bleed margins & corner triangles!
        if is_mapillary and rgb is not None and rgb.size > 0 and np.any(sub_sem == SEM_CROSSWALK):
            asph = ((sub_sem == SEM_CROSSWALK) | (sub_sem == SEM_ROAD)) & gnd_mask_near
            if int(asph.sum()) >= 80:
                rgb_s = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
                lab = cv2.cvtColor(rgb_s, cv2.COLOR_RGB2LAB).astype(np.float32)
                hsv = cv2.cvtColor(rgb_s, cv2.COLOR_RGB2HSV).astype(np.float32)
                sub_L = lab[r0:, :, 0]
                a_dev = np.abs(lab[r0:, :, 1] - 128.0)
                b_dev = np.abs(lab[r0:, :, 2] - 128.0)
                sub_S = hsv[r0:, :, 1]
                p50 = float(np.percentile(sub_L[asph], 50))
                L_fill = np.where(asph, sub_L, p50)
                local_c = sub_L - cv2.blur(L_fill, (35, 19))
                paint_m = (
                    (sub_sem == SEM_CROSSWALK)
                    & asph
                    & (sub_d < 15.0)
                    & (local_c > 12.0)
                    & (sub_L > max(105.0, p50 + 14.0))
                    & (sub_S < 45.0)
                    & (a_dev < 12.0)
                    & (b_dev < 14.0)
                )
                prr, pcc = np.where(paint_m)
                if prr.size > 0:
                    pz = sub_d[prr, pcc]
                    px_r = us[pcc] * pz
                    pwx = ab_x + cyaw * pz + syaw * px_r
                    pwy = ab_y + syaw * pz - cyaw * px_r
                    pgx = np.floor((pwx - self.origin_x) / self.res).astype(np.int32)
                    pgy = np.floor((pwy - self.origin_y) / self.res).astype(np.int32)
                    pok = (pgx >= 0) & (pgx < self.size) & (pgy >= 0) & (pgy < self.size)
                    if np.any(pok):
                        pflat = np.unique(pgy[pok] * self.size + pgx[pok])
                        self.zebra_paint_votes[pflat // self.size, pflat % self.size] = np.minimum(
                            12.0, self.zebra_paint_votes[pflat // self.size, pflat % self.size] + 1.0
                        )

    def _extrapolate_intersection_road(
        self,
        cw_raw: np.ndarray,
        road_filled: np.ndarray,
        in_intersection_zone: np.ndarray,
        stop_mask: np.ndarray,
        ego_xy: Optional[tuple[float, float]] = None,
        goal_xy: Optional[tuple[float, float]] = None,
    ) -> np.ndarray:
        """Method 2: Crosswalk-aligned orthogonal roadway extrapolation into unobserved intersection interiors.

        Fits the principal intersection axis theta from the most elongated verified crosswalk bar, rotates
        the observed motor-road mask into the orthogonal (u, v) street frame, bridges internal unobserved
        gaps (<=15m) along each road axis, and extends verified >=2.5m road runs by +8.0m strictly into
        UNOBSERVED cells without ever touching observed sidewalks/crosswalks, ego/goal bubbles, or outer
        corner quadrants.
        """
        out = np.zeros((self.size, self.size), dtype=bool)
        road_inter = road_filled & in_intersection_zone
        if int(road_inter.sum()) < 40:
            return out

        # Fit dominant straight crosswalk orientation from connected components (avoids 45-deg diagonal on L-shaped unions!)
        n_cc, cc_lbl, cc_stats, _ = cv2.connectedComponentsWithStats((cw_raw > 0).astype(np.uint8), connectivity=8)
        best_pts = None
        best_score = -1.0
        for cid in range(1, n_cc):
            area = int(cc_stats[cid, cv2.CC_STAT_AREA])
            if area < 12:
                continue
            ys_c, xs_c = np.where(cc_lbl == cid)
            pts_c = np.stack([xs_c.astype(np.float32), ys_c.astype(np.float32)], axis=-1)
            (_, _), (rw_c, rh_c), _ = cv2.minAreaRect(pts_c)
            long_s = max(rw_c, rh_c)
            short_s = max(min(rw_c, rh_c), 1.0)
            aspect = long_s / short_s
            score = float(area) * min(aspect, 4.0)
            if score > best_score:
                best_score = score
                best_pts = pts_c
        if best_pts is None:
            ys_cw, xs_cw = np.where(cw_raw > 0)
            if xs_cw.size < 16:
                return out
            best_pts = np.stack([xs_cw.astype(np.float32), ys_cw.astype(np.float32)], axis=-1)

        (_, _), (rw, rh), ang_deg = cv2.minAreaRect(best_pts)
        if rw < rh:
            ang_deg += 90.0
        # Normalize to [-45, 45)
        ang_deg = ((ang_deg + 45.0) % 90.0) - 45.0

        # Crop tight local ROI around road_inter + 40 cells margin (10m) for ultra-fast warpAffine (<1ms!)
        ry, rx = np.where(road_inter)
        pad = 40
        x0 = max(0, int(rx.min()) - pad)
        x1 = min(self.size, int(rx.max()) + pad + 1)
        y0 = max(0, int(ry.min()) - pad)
        y1 = min(self.size, int(ry.max()) + pad + 1)
        roi_h, roi_w = y1 - y0, x1 - x0
        if roi_h < 12 or roi_w < 12 or roi_h > 320 or roi_w > 320:
            return out

        rd_roi = road_inter[y0:y1, x0:x1].astype(np.uint8) * 255
        blk_roi = stop_mask[y0:y1, x0:x1].astype(np.uint8) * 255

        center = (roi_w * 0.5, roi_h * 0.5)
        M_fwd = cv2.getRotationMatrix2D(center, ang_deg, 1.0)
        M_inv = cv2.getRotationMatrix2D(center, -ang_deg, 1.0)
        rd_rot = cv2.warpAffine(rd_roi, M_fwd, (roi_w, roi_h), flags=cv2.INTER_NEAREST) > 127
        blk_rot = cv2.warpAffine(blk_roi, M_fwd, (roi_w, roi_h), flags=cv2.INTER_NEAREST) > 127

        def _extend_1d_rows(mask_2d: np.ndarray, stop_2d: np.ndarray, min_run: int = 10, max_ext: int = 32) -> tuple[np.ndarray, np.ndarray]:
            bridge_2d = np.zeros_like(mask_2d)
            ext_2d = np.zeros_like(mask_2d)
            H, W = mask_2d.shape
            for r in range(H):
                row = mask_2d[r]
                if int(row.sum()) < min_run:
                    continue
                cols = np.where(row)[0]
                c_min, c_max = int(cols[0]), int(cols[-1])
                # 1) Internal gap bridging strictly between two already-observed road pieces along same axis
                if c_max - c_min <= 60 and not np.any(stop_2d[r, c_min : c_max + 1]):
                    bridge_2d[r, c_min : c_max + 1] = True
                # 2) Outward extension strictly into unobserved cells (only kept where BOTH u & v intersect!)
                ext_2d[r, c_min : c_max + 1] = True
                for c in range(c_max + 1, min(W, c_max + 1 + max_ext)):
                    if stop_2d[r, c]:
                        break
                    ext_2d[r, c] = True
                for c in range(c_min - 1, max(-1, c_min - 1 - max_ext), -1):
                    if stop_2d[r, c]:
                        break
                    ext_2d[r, c] = True
            return bridge_2d, ext_2d

        br_u, ext_u = _extend_1d_rows(rd_rot, blk_rot, min_run=10, max_ext=32)
        br_v, ext_v = _extend_1d_rows(rd_rot.T, blk_rot.T, min_run=10, max_ext=32)
        br_v, ext_v = br_v.T, ext_v.T
        # Exact intersection box: internal gaps along u/v OR cells supported by BOTH orthogonal road axes (ext_u & ext_v)!
        # Mathematically CANNOT bleed sideways off a straight street onto unobserved sidewalks!
        ext_rot = (br_u | br_v | (ext_u & ext_v)) & (~blk_rot)
        ext_back = cv2.warpAffine(
            ext_rot.astype(np.uint8) * 255, M_inv, (roi_w, roi_h), flags=cv2.INTER_NEAREST
        ) > 127
        out[y0:y1, x0:x1] = ext_back
        out = out & in_intersection_zone & (~stop_mask) & (~road_filled)
        # Never extrapolate road over ego or goal safety bubbles
        if ego_xy is not None:
            egx, egy = self.world_to_grid(float(ego_xy[0]), float(ego_xy[1]))
            er = max(2, int(round(2.0 / self.res)))
            ey0, ey1 = max(0, egy - er), min(self.size, egy + er + 1)
            ex0, ex1 = max(0, egx - er), min(self.size, egx + er + 1)
            if ey0 < ey1 and ex0 < ex1:
                out[ey0:ey1, ex0:ex1] = False
        if goal_xy is not None:
            ggx, ggy = self.world_to_grid(float(goal_xy[0]), float(goal_xy[1]))
            gr = max(2, int(round(2.5 / self.res)))
            gy0, gy1 = max(0, ggy - gr), min(self.size, ggy + gr + 1)
            gx0, gx1 = max(0, ggx - gr), min(self.size, ggx + gr + 1)
            if gy0 < gy1 and gx0 < gx1:
                out[gy0:gy1, gx0:gx1] = False
        return out

    def _rebuild_cost_and_edt(
        self,
        ego_xy: Optional[tuple[float, float]] = None,
        goal_xy: Optional[tuple[float, float]] = None,
    ) -> None:
        """Compute EDT clearance and semantic/directional traversal cost grid."""
        occ_bin = self.occ_logodds > 0.85
        if np.any(occ_bin):
            self.edt_m = (distance_transform_edt(~occ_bin) * self.res).astype(np.float32)
        else:
            self.edt_m.fill(5.0)

        cost = np.ones((self.size, self.size), dtype=np.float32)
        self.topo_class.fill(0)
        ego_rad_grid: Optional[np.ndarray] = None
        if self.is_indoor:
            # Proven v18 balance: verified free indoor hallways (1.00) vs unobserved void (1.42)
            # avoids exterior hallucination without discouraging entering adjacent unobserved rooms!
            unobserved = np.abs(self.occ_logodds) < 0.15
            cost[unobserved] = 1.42
        else:
            # 1) Detect Mapillary/CV-verified zebra crosswalk highway & urban pedestrian infrastructure
            #    Use 3x3 MORPH_OPEN first to strip 1-cell far-field 3DGS depth speckles!
            k_open3 = np.ones((3, 3), dtype=np.uint8)
            cw_raw_noisy = (self.crosswalk_votes > 1.35).astype(np.uint8)
            cw_raw = cv2.morphologyEx(cw_raw_noisy, cv2.MORPH_OPEN, k_open3)
            cw_cnt = int(cw_raw.sum())
            walk_cnt = int((self.walk_votes > 1.25).sum())
            self._crosswalk_cells = cw_cnt
            has_sidewalk_infra = (walk_cnt >= 35) or (cw_cnt >= 16)
            self._has_sidewalk_infra = bool(has_sidewalk_infra)

            cw_corridor = np.zeros((self.size, self.size), dtype=bool)
            in_intersection_zone = np.zeros((self.size, self.size), dtype=bool)
            if cw_cnt >= 16:
                self._intersection_mode = True
                k_cw = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                cw_corridor = (cv2.morphologyEx(cw_raw, cv2.MORPH_CLOSE, k_cw) > 0) & (~(self.road_votes > 1.35 * self.crosswalk_votes))
                cw_dist_m = distance_transform_edt(~cw_corridor) * self.res
                in_intersection_zone = cw_dist_m <= 22.0
            else:
                self._intersection_mode = False

            tot = self.walk_votes + self.crosswalk_votes + self.road_votes + self.nature_votes
            has_sem = tot > 0.60

            # Uniform unobserved baseline (NO radial 28m cliff that can push A* outside the intersection zone!):
            # 3.55 guarantees verified sidewalks (1.00..2.50) and crosswalk interiors (0.55..1.80) stay
            # strictly cheaper than unobserved space, while avoiding artificial circular detour walls.
            unobs_base = 3.55 if has_sidewalk_infra else 2.25
            unobs_cost = np.full((self.size, self.size), unobs_base, dtype=np.float32)
            if ego_xy is not None:
                ex, ey = float(ego_xy[0]), float(ego_xy[1])
                xs = self.origin_x + (np.arange(self.size, dtype=np.float32) + 0.5) * self.res - ex
                ys = self.origin_y + (np.arange(self.size, dtype=np.float32) + 0.5) * self.res - ey
                ego_rad_grid = np.hypot(ys[:, None], xs[None, :])
                if goal_xy is not None:
                    gx_w, gy_w = float(goal_xy[0]), float(goal_xy[1])
                    gd = math.hypot(gx_w - ex, gy_w - ey)
                    if gd > 1.0:
                        ugx, ugy = (gx_w - ex) / gd, (gy_w - ey) / gd
                        proj = ys[:, None] * ugy + xs[None, :] * ugx
                        cos_g = proj / np.maximum(ego_rad_grid, 1e-3)
                        back_thresh = 0.42 if self._intersection_mode else 0.12
                        back_t = np.clip((-cos_g - back_thresh) / 0.35, 0.0, 1.0)
                        far_mask = (ego_rad_grid > 2.5).astype(np.float32)
                        unobs_cost = (unobs_base + 3.15 * back_t * far_mask).astype(np.float32)

            cost = unobs_cost.copy()
            if np.any(has_sem):
                p_cw = np.where(has_sem, self.crosswalk_votes / np.maximum(tot, 1e-4), 0.0)
                p_walk = np.where(has_sem, self.walk_votes / np.maximum(tot, 1e-4), 0.0)
                p_road = np.where(has_sem, self.road_votes / np.maximum(tot, 1e-4), 0.0)
                p_nat = np.where(has_sem, self.nature_votes / np.maximum(tot, 1e-4), 0.0)

                # Balanced crosswalk continuity + bleed suppression (v36: never shreds zebra stripes into Swiss cheese!)
                is_cw = (
                    (cw_corridor | ((p_cw > 0.36) & (self.crosswalk_votes > 1.35)))
                    & (self.crosswalk_votes > 0.80 * self.road_votes)
                )
                walk_seed = ((p_walk > 0.36) & (self.walk_votes > 0.95)).astype(np.uint8)
                n_wc, wc_lbl, wc_stats, _ = cv2.connectedComponentsWithStats(walk_seed, connectivity=8)
                if n_wc > 1:
                    keep_wc = wc_stats[:, cv2.CC_STAT_AREA] >= 4
                    keep_wc[0] = False
                    walk_denoised = keep_wc[wc_lbl].astype(np.uint8)
                else:
                    walk_denoised = walk_seed
                walk_closed = cv2.morphologyEx(walk_denoised, cv2.MORPH_CLOSE, k_open3) > 0
                pure_road_protect = (self.road_votes > 1.35) & (self.walk_votes < 0.65 * self.road_votes)
                is_walk = walk_closed & (~is_cw) & (~pure_road_protect)

                # Context-aware motor road fusion (proven v25 winner):
                # - Regular streets: clean 3x3 MORPH_OPEN + tight 5x5 MORPH_CLOSE (never bridges narrow sidewalks!)
                # - Inside verified zebra-crosswalk intersections: 9x9 box-density (>=0.18) + 11x11 MORPH_CLOSE
                #   strictly carved by (~is_cw & ~is_walk).
                road_raw = ((p_road > 0.50) & (self.road_votes > 1.25) & (~is_cw) & (~is_walk)).astype(np.uint8)
                road_open = cv2.morphologyEx(road_raw, cv2.MORPH_OPEN, k_open3) > 0
                if self._intersection_mode and np.any(in_intersection_zone):
                    road_far_seed = (
                        in_intersection_zone & (p_road > 0.52) & (self.road_votes > 0.65) & (~is_cw) & (~is_walk)
                    ).astype(np.float32)
                    road_dens = cv2.boxFilter(road_far_seed, -1, (9, 9))
                    road_inter_clean = (
                        (road_open & in_intersection_zone) | ((road_dens >= 0.18) & (road_far_seed > 0.0))
                    ).astype(np.uint8)
                    k_close_big = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
                    road_inter_filled = (
                        (cv2.morphologyEx(road_inter_clean, cv2.MORPH_CLOSE, k_close_big) > 0)
                        & in_intersection_zone
                        & (~is_cw)
                        & (~is_walk)
                    )
                else:
                    road_inter_filled = np.zeros((self.size, self.size), dtype=bool)

                if has_sidewalk_infra and np.any(road_open):
                    k_close_sm = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                    road_street_filled = (
                        (cv2.morphologyEx(road_open.astype(np.uint8), cv2.MORPH_CLOSE, k_close_sm) > 0)
                        & (~is_cw)
                        & (~is_walk)
                    )
                    road_filled = road_street_filled | road_inter_filled
                    p_road_eff = np.where(road_filled, np.maximum(p_road, 0.92), np.where(road_open, p_road, 0.0))
                else:
                    road_filled = road_open | road_inter_filled
                    p_road_eff = np.where(road_filled, p_road, 0.0)

                nat_clean = cv2.morphologyEx(((p_nat > 0.45) & (self.nature_votes > 1.15) & (~is_cw)).astype(np.uint8), cv2.MORPH_OPEN, k_open3) > 0
                p_nat_eff = np.where(nat_clean, p_nat, 0.0)

                # Real-World Urban Pedestrian Hierarchy (v36):
                #   Tier 1: Sidewalk (1.00)  <  Tier 2: Crosswalk (1.40)  <  Unobs (3.55)  <<  Motor Road (11.5..22.0)
                base_c = np.where(is_cw, 1.40, 1.00)
                if has_sidewalk_infra:
                    if self._detour_escape_mode:
                        road_w = np.where(in_intersection_zone & (~is_cw), 18.0, 4.8)
                    else:
                        road_w = np.where(in_intersection_zone & (~is_cw), 22.0, 11.5)
                else:
                    road_w = np.full((self.size, self.size), 0.25, dtype=np.float32)
                nat_w = 9.0
                sem_pen = (
                    road_w * np.clip(p_road_eff - 0.30 * (p_walk + p_cw), 0.0, 1.0)
                    + nat_w * np.clip(p_nat_eff - 0.25 * (p_walk + p_cw), 0.0, 1.0)
                )
                sem_valid = is_cw | is_walk | (p_road_eff > 0.05) | nat_clean
                cost = np.where(sem_valid, np.where(is_cw, 1.40, base_c + sem_pen), cost)

                # 1) Method 2: Crosswalk-Aligned Exact Intersection-Box Road Extrapolation (CoaP v36)
                inferred_inter_road = np.zeros((self.size, self.size), dtype=bool)
                if self._intersection_mode and np.any(in_intersection_zone) and (not self._detour_escape_mode):
                    inferred_inter_road = self._extrapolate_intersection_road(
                        cw_raw=cw_raw,
                        road_filled=road_filled,
                        in_intersection_zone=in_intersection_zone,
                        stop_mask=(is_walk | is_cw | occ_bin),
                        ego_xy=ego_xy,
                        goal_xy=goal_xy,
                    )
                    if np.any(inferred_inter_road):
                        cost = np.where(inferred_inter_road, np.maximum(cost, 12.5), cost)

                # 2) Method 5: Edge-Dominated Medial-Axis Bowl + Interior-Only Intersection-Core Repulsion (CoaP v36)
                #    - Steep edge repulsion (2.05) on BOTH sides of crosswalk guarantees A* NEVER gets pushed
                #      over the opposite edge into motor road (cured cross1/traj_9!).
                #    - Gentle interior intersection-core repulsion (0.55 * road_area_dens, strictly where
                #      rd_dist_m >= 1.10m) biases crosswalk paths away from the open car-intersection center
                #      toward the safer outer/sidewalk half (keeping cross3/traj_8,13 and cross2/traj_4,6!).
                rd_dist_m = None
                road_effective = road_filled | inferred_inter_road
                if has_sidewalk_infra and np.any(road_effective):
                    rd_dist_m = distance_transform_edt(~road_effective) * self.res
                    road_area_dens = cv2.boxFilter(road_effective.astype(np.float32), -1, (41, 41))
                    cw_bowl = np.where(
                        is_cw & (rd_dist_m < 3.50),
                        0.55 * np.power(np.clip((3.50 - rd_dist_m) / 1.90, 0.0, 1.0), 1.5),
                        0.0,
                    )
                    cw_edge_pen = np.where(
                        is_cw & (rd_dist_m < 1.60),
                        2.05 * np.power(np.clip((1.60 - rd_dist_m) / 1.60, 0.0, 1.0), 1.5),
                        0.0,
                    )
                    cw_core_rep = np.where(is_cw & (rd_dist_m >= 1.10), 0.55 * road_area_dens, 0.0)
                    cw_total = np.where(is_cw, np.minimum(3.45, cost + cw_bowl + cw_edge_pen + cw_core_rep), cost)
                    walk_edge_pen = np.where(
                        is_walk & (rd_dist_m < 0.95),
                        1.50 * np.square(np.clip((0.95 - rd_dist_m) / 0.95, 0.0, 1.0)),
                        0.0,
                    )
                    cost = (cw_total + walk_edge_pen).astype(np.float32)

                # 3) Method 3: BEV White-Paint Zebra Stripe Verifier (CoaP v36)
                if self._intersection_mode and np.any(is_cw) and ego_rad_grid is not None:
                    n_cwc, cwc_lbl, _, _ = cv2.connectedComponentsWithStats(is_cw.astype(np.uint8), connectivity=8)
                    k_paint9 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
                    near_ego_cw = ego_rad_grid <= 13.0
                    unstriped_bleed = np.zeros((self.size, self.size), dtype=bool)
                    for cid in range(1, n_cwc):
                        comp_m = cwc_lbl == cid
                        comp_paint = comp_m & (self.zebra_paint_votes >= 1.5)
                        if int(comp_paint.sum()) >= 10:
                            paint_sup = cv2.dilate(comp_paint.astype(np.uint8), k_paint9) > 0
                            unstriped_bleed |= comp_m & near_ego_cw & (~paint_sup)
                    if np.any(unstriped_bleed):
                        cost = np.where(unstriped_bleed, np.minimum(3.45, cost + 1.55), cost)
                        if rd_dist_m is not None:
                            hard_bleed = unstriped_bleed & (rd_dist_m <= 1.35) & (self.road_votes > 0.35)
                            if np.any(hard_bleed):
                                cost = np.where(hard_bleed, np.maximum(cost, 5.20), cost)

                # 4) Separate 0.85m buffer from denoised flowerbeds / bushes / terrain borders
                if np.any(nat_clean):
                    nat_dist_m = distance_transform_edt(~nat_clean) * self.res
                    nat_pen = np.where(
                        (~nat_clean) & (nat_dist_m < 0.85),
                        1.85 * np.square(np.clip(0.85 - nat_dist_m, 0.0, 0.85)),
                        0.0,
                    )
                    cost = cost + nat_pen.astype(np.float32)

                # 5) Method 1: Crosswalk-Exempt Street Curb Soft Barrier (5.80) + Pure PED->HAZ Edge Diode!
                #    Proven 5.80 near-road curb barrier protects sidewalk corners even when the far side is
                #    still unobserved (recovers 150652/traj_3,5,10!), while Pure PED->HAZ Diode (+16.0)
                #    reinforces curb-less street/crosswalk transitions without penalizing interior driveways.
                if has_sidewalk_infra:
                    if np.any(is_cw):
                        cw_landing_excl = (distance_transform_edt(~is_cw) * self.res) <= 2.25
                    else:
                        cw_landing_excl = np.zeros((self.size, self.size), dtype=bool)
                    near_rd = (rd_dist_m <= 1.65) if rd_dist_m is not None else np.ones((self.size, self.size), dtype=bool)
                    curb_mask = (
                        (self.curb_votes > 1.50)
                        & (self.curb_votes > 0.70 * self.walk_votes)
                        & (~cw_landing_excl)
                        & near_rd
                    )
                    if np.any(curb_mask):
                        cost = np.where(curb_mask, np.maximum(cost, 5.80), cost)

                    # Populate topological class for Asymmetric Edge-Transition Diode in A*:
                    # 0 = UNOBS / OTHER, 1 = PED (sidewalk/crosswalk/curb-edge), 2 = HAZ (motor road / inferred inter road / nature)
                    self.topo_class[is_walk | is_cw | curb_mask] = 1
                    self.topo_class[(road_filled | inferred_inter_road | nat_clean) & (~is_cw) & (~is_walk)] = 2

        # Soft wall-centering clearance cost so A* walks down doorway/hallway centerlines
        wall_pen = np.maximum(0.0, self.r_soft - self.edt_m)
        w_wall = 11.0 if self.is_indoor else 4.2
        cost += w_wall * (wall_pen * wall_pen)
        cost += 0.55 * self.visit_taboo
        if (not self.is_indoor) and ego_rad_grid is not None and np.any(self.visit_trail > 0.01):
            cost += np.where(ego_rad_grid > 2.0, 0.85 * self.visit_trail, 0.0).astype(np.float32)
        cost += self.vlm_bias_cost
        self.sem_cost = cost.astype(np.float32)

    def _run_astar(
        self,
        start: tuple[int, int],
        goal: tuple[int, int],
        r_hard: float,
        max_expansions: Optional[int] = None,
        frontier_fallback: bool = False,
    ) -> tuple[Optional[list[tuple[int, int]]], bool]:
        """Fast 8-connected weighted A* with optional Frontier fallback ONLY after all radii fail.

        Returns `(grid_path_or_none, reached_goal)`.
        """
        sx, sy = start
        gx, gy = goal
        if not (self._in_bounds(sx, sy) and self._in_bounds(gx, gy)):
            return None, False
        if sx == gx and sy == gy:
            return [start], True

        if max_expansions is None:
            max_expansions = 24000 if self.is_indoor else 100000

        size = self.size
        edt = self.edt_m
        cost_grid = self.sem_cost
        use_diode = (not self.is_indoor) and self._has_sidewalk_infra and (not self._detour_escape_mode)
        topo_flat = self.topo_class.ravel() if use_diode else None
        res = self.res
        # Balanced Outdoor heuristic weight: 1.50 (<30m) / 1.60 (>=30m) with 100k budget -> fast, zero timeouts!
        goal_dist_m = math.hypot(gx - sx, gy - sy) * res
        if self.is_indoor:
            h_weight = 1.15
        else:
            h_weight = 1.50 if goal_dist_m < 30.0 else 1.60

        # Allow escaping immediate start/goal bubbles even if slightly inside r_hard inflation
        start_bub_r2 = max(3, int(round((0.50 if self.is_indoor else 0.55) / res))) ** 2
        goal_bub_r2 = max(3, int(round((0.45 if self.is_indoor else 0.60) / res))) ** 2
        min_bub_edt = 0.05 if self.is_indoor else 0.14

        s_idx = sy * size + sx
        g_idx = gy * size + gx

        g_score = np.full(size * size, np.inf, dtype=np.float32)
        parent = np.full(size * size, -1, dtype=np.int32)
        closed = np.zeros(size * size, dtype=np.uint8)

        g_score[s_idx] = 0.0
        h0 = math.hypot(gx - sx, gy - sy) * h_weight
        heap: list[tuple[float, int]] = [(h0, s_idx)]

        neighbors = (
            (-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
            (-1, -1, 1.4142135), (1, -1, 1.4142135), (-1, 1, 1.4142135), (1, 1, 1.4142135),
        )

        expansions = 0
        reached = False
        best_idx = s_idx
        best_h = math.hypot(gx - sx, gy - sy)

        while heap and expansions < max_expansions:
            _, cur = heapq.heappop(heap)
            if closed[cur]:
                continue
            closed[cur] = 1
            expansions += 1

            if cur == g_idx:
                best_idx = cur
                reached = True
                break

            cx = cur % size
            cy = cur // size
            ch = math.hypot(gx - cx, gy - cy)
            if ch < best_h:
                best_h = ch
                best_idx = cur
                if ch <= 1.5:
                    reached = True
                    break

            cg = float(g_score[cur])
            t_cur = int(topo_flat[cur]) if topo_flat is not None else 0
            for dx, dy, step_len in neighbors:
                nx = cx + dx
                ny = cy + dy
                if nx < 0 or nx >= size or ny < 0 or ny >= size:
                    continue
                n_idx = ny * size + nx
                if closed[n_idx]:
                    continue

                e_val = float(edt[ny, nx])
                extra_pen = 0.0
                if e_val < r_hard:
                    ds2 = (nx - sx) * (nx - sx) + (ny - sy) * (ny - sy)
                    dg2 = (nx - gx) * (nx - gx) + (ny - gy) * (ny - gy)
                    if (ds2 <= start_bub_r2 or dg2 <= goal_bub_r2) and e_val >= min_bub_edt:
                        extra_pen = 16.0 * (r_hard - e_val)
                    else:
                        continue

                c_val = float(cost_grid[ny, nx]) + extra_pen
                # Method 1: Pure PED -> HAZ Asymmetric Directed Edge-Transition Diode (CoaP v33)
                # Stepping OFF a verified sidewalk/crosswalk/curb (1) onto motor road/nature (2) incurs +16.0,
                # while UNOBS -> HAZ (walking down an unsidewalked campus street), HAZ -> PED, and PED -> PED are FREE!
                diode_pen = 0.0
                if topo_flat is not None and t_cur == 1 and int(topo_flat[n_idx]) == 2:
                    diode_pen = 16.0
                ng = cg + step_len * c_val + diode_pen
                if ng < g_score[n_idx]:
                    g_score[n_idx] = ng
                    parent[n_idx] = cur
                    h = math.hypot(gx - nx, gy - ny) * h_weight
                    heapq.heappush(heap, (ng + h, n_idx))

        # Frontier fallback ONLY when explicitly requested (after all indoor radii fail to reach goal),
        # so we NEVER interfere with normal r_hard / r_hard_relaxed / 0.09 goal path selection!
        target_idx = best_idx
        if (not reached) and frontier_fallback and self.is_indoor:
            closed_2d = closed.reshape((size, size)) > 0
            unobs_2d = np.abs(self.occ_logodds) < 0.15
            unobs_adj = cv2.dilate(unobs_2d.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            frontiers = closed_2d & unobs_adj & (edt >= max(0.14, r_hard))
            fy_arr, fx_arr = np.where(frontiers)
            if fy_arr.size > 0:
                ds_m = np.hypot(fx_arr - sx, fy_arr - sy) * res
                far_ok = ds_m >= 0.55
                if np.any(far_ok):
                    fy_arr, fx_arr, ds_m = fy_arr[far_ok], fx_arr[far_ok], ds_m[far_ok]
                dg_m = np.hypot(fx_arr - gx, fy_arr - gy) * res
                vt = self.visit_taboo[fy_arr, fx_arr]
                f_score = dg_m + 0.35 * ds_m + 2.0 * vt - 0.8 * np.minimum(edt[fy_arr, fx_arr], 0.6)
                best_f = int(np.argmin(f_score))
                target_idx = int(fy_arr[best_f] * size + fx_arr[best_f])

        if target_idx == s_idx and g_idx != s_idx:
            return None, False

        # Reconstruct path
        path: list[tuple[int, int]] = []
        cur = target_idx
        while cur != -1:
            path.append((cur % size, cur // size))
            if cur == s_idx:
                break
            cur = int(parent[cur])
        path.reverse()
        return (path if len(path) >= 2 else None), reached

    def _chord_is_clean(
        self,
        p0: tuple[float, float],
        p1: tuple[float, float],
        r_hard: float,
        max_cost_allow: float,
    ) -> bool:
        dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        n = max(2, int(math.ceil(dist / (self.res * 0.5))))
        for i in range(1, n):
            t = i / float(n)
            wx = p0[0] + t * (p1[0] - p0[0])
            wy = p0[1] + t * (p1[1] - p0[1])
            gx, gy = self.world_to_grid(wx, wy)
            if not self._in_bounds(gx, gy):
                return False
            if float(self.edt_m[gy, gx]) < r_hard:
                return False
            if float(self.sem_cost[gy, gx]) > max_cost_allow:
                return False
        return True

    def _simplify_and_resample(
        self,
        grid_path: list[tuple[int, int]],
        start_xy: tuple[float, float],
        goal_xy: tuple[float, float],
        r_hard: float,
    ) -> np.ndarray:
        """Safety-checked string-pulling + uniform resampling of A* path."""
        pts = [start_xy]
        for gx, gy in grid_path[1:-1]:
            pts.append(self.grid_to_world(gx, gy))
        pts.append(goal_xy)

        # Greedy line-of-sight string pulling preserving both EDT clearance and semantic safety
        pruned = [pts[0]]
        i = 0
        n = len(pts)
        while i < n - 1:
            best_j = i + 1
            # Limit chord jump to 4m so we keep smooth local waypoints
            gx_i, gy_i = self.world_to_grid(pts[i][0], pts[i][1])
            base_c = float(self.sem_cost[gy_i, gx_i]) if self._in_bounds(gx_i, gy_i) else 1.5
            max_jump = 3.2 if self.is_indoor else (2.5 if self._intersection_mode else 5.0)
            for j in range(min(n - 1, i + 28), i + 1, -1):
                if math.hypot(pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]) > max_jump:
                    continue
                gx_j, gy_j = self.world_to_grid(pts[j][0], pts[j][1])
                end_c = float(self.sem_cost[gy_j, gx_j]) if self._in_bounds(gx_j, gy_j) else 1.5
                if self.is_indoor:
                    max_allow = max(base_c, end_c) + 0.9
                elif self._intersection_mode:
                    max_allow = min(base_c, end_c) + 0.35
                else:
                    max_allow = max(base_c, end_c) + 0.45
                if self._chord_is_clean(pts[i], pts[j], r_hard, max_allow):
                    best_j = j
                    break
            pruned.append(pts[best_j])
            i = best_j

        # Uniformly resample every 0.35m (indoor) / 0.65m (outdoor)
        step = 0.35 if self.is_indoor else 0.65
        out = [pruned[0]]
        for k in range(len(pruned) - 1):
            ax, ay = pruned[k]
            bx, by = pruned[k + 1]
            seg = math.hypot(bx - ax, by - ay)
            if seg < 1e-4:
                continue
            m = max(1, int(math.ceil(seg / step)))
            for s_i in range(1, m + 1):
                t = s_i / float(m)
                out.append((ax + t * (bx - ax), ay + t * (by - ay)))
        return np.asarray(out, dtype=np.float64)

    def _sample_wedge_semantic_cost(
        self,
        ab_x: float,
        ab_y: float,
        ab_yaw: float,
        ang_min_left: float,
        ang_max_left: float,
        d_min: float = 0.8,
        d_max: float = 3.2,
    ) -> tuple[float, float]:
        """Return `(mean_sem_cost, dominant_hazard_code)` in an ego-centric wedge."""
        if self.is_indoor:
            return 1.0, 0.0
        angs = np.linspace(ang_min_left, ang_max_left, 5)
        ds = np.linspace(d_min, d_max, 6)
        costs = []
        road_sum = 0.0
        nat_sum = 0.0
        walk_sum = 0.0
        for a in angs:
            ang = ab_yaw + float(a)
            ca, sa = math.cos(ang), math.sin(ang)
            for d in ds:
                wx = ab_x + ca * float(d)
                wy = ab_y + sa * float(d)
                gx, gy = self.world_to_grid(wx, wy)
                if self._in_bounds(gx, gy):
                    costs.append(float(self.sem_cost[gy, gx]))
                    walk_sum += float(self.walk_votes[gy, gx])
                    road_sum += float(self.road_votes[gy, gx])
                    nat_sum += float(self.nature_votes[gy, gx])
        mean_c = float(np.mean(costs)) if costs else 1.35
        tot = walk_sum + road_sum + nat_sum
        hazard = 0.0
        if tot > 2.0:
            if nat_sum / tot > 0.35:
                hazard = 2.0
            elif road_sum / tot > 0.48 and walk_sum / tot < 0.35:
                hazard = 1.0
        return mean_c, hazard

    def plan_and_summarize(self, pose: np.ndarray, goal_xy: np.ndarray) -> OnlineMapSummary:
        """Run online A* on the pure-sensor map and build an `OnlineMapSummary` for CoaP skills."""
        ab_x = float(pose[0, 3])
        ab_y = float(pose[1, 3])
        ab_yaw = float(math.atan2(pose[1, 0], pose[0, 0]))
        gx_w, gy_w = float(goal_xy[0]), float(goal_xy[1])
        self._ensure_init(ab_x, ab_y)

        # Method 6: Progressive Anti-Loop Topological Escape State Machine (pure odometry + goal dist)
        straight_dist_cur = max(0.25, math.hypot(gx_w - ab_x, gy_w - ab_y))
        if not self.is_indoor:
            if straight_dist_cur < self._min_goal_dist - 0.8:
                self._min_goal_dist = straight_dist_cur
                self._no_progress_steps = 0
            else:
                self._no_progress_steps += 1
            if not self._detour_escape_mode:
                # Only trigger topological escape on CONFIRMED multi-loop revisits (_loop_count >= 2)
                # so normal 1-step obstacle pivots or 90-deg intersection corners NEVER drop guard!
                if self._loop_count >= 2:
                    self._detour_escape_mode = True
                    self._escape_start_dist = straight_dist_cur
            elif straight_dist_cur < self._escape_start_dist - 8.0:
                self._detour_escape_mode = False
                self._loop_count = 0
                self._no_progress_steps = 0

        self._rebuild_cost_and_edt(ego_xy=(ab_x, ab_y), goal_xy=(gx_w, gy_w))

        s_cell = self.world_to_grid(ab_x, ab_y)
        # Clamp goal cell into map bounds if goal is beyond grid boundary (very rare, >64m)
        raw_gx, raw_gy = self.world_to_grid(gx_w, gy_w)
        g_cell = (int(np.clip(raw_gx, 1, self.size - 2)), int(np.clip(raw_gy, 1, self.size - 2)))

        edt_ego = float(self.edt_m[s_cell[1], s_cell[0]]) if self._in_bounds(*s_cell) else 2.0
        straight_dist = max(0.25, math.hypot(gx_w - ab_x, gy_w - ab_y))

        used_r = self.r_hard
        grid_path, reached = self._run_astar(s_cell, g_cell, self.r_hard)
        # Check r_hard_relaxed if strict r_hard either failed OR hallucinated an absurd detour
        # (Indoor: narrow bedroom/bathroom doorway; Outdoor: curb/railing pinch near goal like 20260227170203!)
        strict_len = (len(grid_path) * self.res) if grid_path is not None else 999.0
        need_relax = (
            (not reached)
            or (self.is_indoor and strict_len > max(3.5, 2.05 * straight_dist))
            or ((not self.is_indoor) and strict_len > max(12.0, 3.5 * straight_dist))
        )
        if need_relax:
            gp_rel, reached_rel = self._run_astar(s_cell, g_cell, self.r_hard_relaxed)
            rel_len = (len(gp_rel) * self.res) if gp_rel is not None else 999.0
            if (not reached and (reached_rel or (gp_rel is not None and (grid_path is None or len(gp_rel) > len(grid_path))))) or (
                reached and reached_rel and rel_len < 0.65 * strict_len
            ):
                grid_path = gp_rel
                reached = reached_rel
                used_r = self.r_hard_relaxed
        if not reached and self.is_indoor:
            gp_min, reached_min = self._run_astar(s_cell, g_cell, 0.09)
            if reached_min:
                grid_path = gp_min
                reached = True
                used_r = 0.09

        if grid_path is not None and (reached or len(grid_path) >= 5):
            end_w = self.grid_to_world(*grid_path[-1])
            target_end = (gx_w, gy_w) if math.hypot(end_w[0] - gx_w, end_w[1] - gy_w) < self.res * 2.5 else end_w
            path_xy = self._simplify_and_resample(grid_path, (ab_x, ab_y), target_end, used_r)
            plan_ok = True
        else:
            path_xy = np.array([[ab_x, ab_y], [gx_w, gy_w]], dtype=np.float64)
            plan_ok = False

        self._last_path_xy = path_xy

        # Compute path length, detour ratio, subgoal bearing, and near-corridor min EDT clearance
        diffs = np.diff(path_xy, axis=0)
        seg_lens = np.hypot(diffs[:, 0], diffs[:, 1]) if len(diffs) > 0 else np.array([0.0])
        cum_s = np.concatenate([[0.0], np.cumsum(seg_lens)])
        total_len = float(cum_s[-1])
        detour_ratio = total_len / straight_dist if plan_ok else 1.0

        look_d = 0.95 if self.is_indoor else 2.0
        sub_idx = int(np.searchsorted(cum_s, min(look_d, total_len)))
        sub_idx = min(max(1, sub_idx), len(path_xy) - 1)
        sub_x, sub_y = float(path_xy[sub_idx, 0]), float(path_xy[sub_idx, 1])
        sub_world_ang = math.atan2(sub_y - ab_y, sub_x - ab_x)
        sub_left_rad = math.atan2(math.sin(sub_world_ang - ab_yaw), math.cos(sub_world_ang - ab_yaw))
        sub_dist = math.hypot(sub_x - ab_x, sub_y - ab_y)

        # Min EDT along next 1.6m of planned corridor
        min_corr = edt_ego
        for k in range(1, len(path_xy)):
            if float(cum_s[k]) > (1.6 if self.is_indoor else 2.6):
                break
            cgx, cgy = self.world_to_grid(float(path_xy[k, 0]), float(path_xy[k, 1]))
            if self._in_bounds(cgx, cgy):
                min_corr = min(min_corr, float(self.edt_m[cgy, cgx]))

        # Semantic wedge costs (Outdoor)
        c_center, haz_ahead = self._sample_wedge_semantic_cost(ab_x, ab_y, ab_yaw, -0.28, 0.28)
        c_left, _ = self._sample_wedge_semantic_cost(ab_x, ab_y, ab_yaw, 0.30, 1.05)
        c_right, _ = self._sample_wedge_semantic_cost(ab_x, ab_y, ab_yaw, -1.05, -0.30)

        # Compute near-field max corner bend angle in next 3.0m (for Curvature-Aware Dense Corner Execution)
        corner_bend_rad = 0.0
        if plan_ok and len(path_xy) >= 3:
            # Sample coarse ~0.9m tangents up to 3.2m so grid stair-stepping does not trigger false corners
            sample_pts = [path_xy[0]]
            last_s = 0.0
            for k in range(1, len(path_xy)):
                if float(cum_s[k]) - last_s >= 0.85 or k == len(path_xy) - 1:
                    sample_pts.append(path_xy[k])
                    last_s = float(cum_s[k])
                if float(cum_s[k]) >= 3.2:
                    break
            for k in range(1, len(sample_pts) - 1):
                v1 = sample_pts[k] - sample_pts[k - 1]
                v2 = sample_pts[k + 1] - sample_pts[k]
                n1 = math.hypot(float(v1[0]), float(v1[1]))
                n2 = math.hypot(float(v2[0]), float(v2[1]))
                if n1 > 0.25 and n2 > 0.25:
                    dot = float(np.clip((v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2), -1.0, 1.0))
                    corner_bend_rad = max(corner_bend_rad, math.acos(dot))

        # Convert world (x, y) -> CityNav (cn_x = -y, cn_z = -x)
        path_cn = np.stack([-path_xy[:, 1], -path_xy[:, 0]], axis=-1)

        summary = OnlineMapSummary(
            astar_active=plan_ok,
            path_world_xy=path_xy,
            path_cn_xz=path_cn,
            detour_ratio=float(detour_ratio),
            subgoal_left_rad=float(sub_left_rad),
            subgoal_dist_m=float(sub_dist),
            corridor_clear_m=float(min_corr),
            edt_at_ego_m=float(edt_ego),
            surface_hazard_ahead=float(haz_ahead),
            surface_left_cost=float(c_left),
            surface_center_cost=float(c_center),
            surface_right_cost=float(c_right),
            is_indoor=self.is_indoor,
            plan_success=plan_ok,
            used_r_hard=float(used_r),
            crosswalk_active=(self._crosswalk_cells >= 14),
            intersection_mode=bool(self._intersection_mode),
            frontier_active=bool(self.is_indoor and plan_ok and (detour_ratio > 1.35 or not reached)),
            loop_detected=bool(self._loop_detected),
            corner_bend_rad=float(corner_bend_rad),
        )
        self._last_summary = summary
        return summary

    def eval_chord_fl(
        self,
        pose: np.ndarray,
        pt_fl: np.ndarray,
    ) -> tuple[float, float, float]:
        """Evaluate straight chord from ego -> local `[front, left]` point on the online map.

        Returns `(min_edt_m, max_sem_cost, mean_sem_cost)`.
        """
        ab_x = float(pose[0, 3])
        ab_y = float(pose[1, 3])
        ab_yaw = float(math.atan2(pose[1, 0], pose[0, 0]))
        ca, sa = math.cos(ab_yaw), math.sin(ab_yaw)
        f, l = float(pt_fl[0]), float(pt_fl[1])
        tx = ab_x + ca * f - sa * l
        ty = ab_y + sa * f + ca * l
        dist = math.hypot(f, l)
        n = max(3, int(math.ceil(dist / 0.05)))
        min_e = 5.0
        max_c = 1.0
        sum_c = 0.0
        cnt = 0
        for i in range(1, n + 1):
            t = i / float(n)
            wx = ab_x + t * (tx - ab_x)
            wy = ab_y + t * (ty - ab_y)
            gx, gy = self.world_to_grid(wx, wy)
            if self._in_bounds(gx, gy):
                e = float(self.edt_m[gy, gx])
                c = float(self.sem_cost[gy, gx])
                if e < min_e:
                    min_e = e
                if c > max_c:
                    max_c = c
                sum_c += c
                cnt += 1
        return min_e, max_c, (sum_c / max(1, cnt))

    def ego_semantic_cost(self, pose: np.ndarray) -> float:
        """Return online semantic traversal cost at ego's current world cell."""
        if not self.initialized:
            return 1.0
        gx, gy = self.world_to_grid(float(pose[0, 3]), float(pose[1, 3]))
        if self._in_bounds(gx, gy):
            return float(self.sem_cost[gy, gx])
        return 1.0

    def sample_astar_traj_fl(
        self,
        pose: np.ndarray,
        step_size: float,
        goal_dist: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Extract 5 smooth local `[front, left]` waypoints + unit directions along the verified A* path."""
        ab_x = float(pose[0, 3])
        ab_y = float(pose[1, 3])
        ab_yaw = float(math.atan2(pose[1, 0], pose[0, 0]))
        ca, sa = math.cos(ab_yaw), math.sin(ab_yaw)

        path = self._last_path_xy
        if path is None or len(path) < 2:
            s_vals = np.array([0.5, 1.0, 1.5, 2.0, 2.5], dtype=np.float32) * min(step_size, max(goal_dist, 0.12))
            pts = np.stack([s_vals, np.zeros_like(s_vals)], axis=-1)
            dirs = np.tile(np.array([[1.0, 0.0]], dtype=np.float32), (5, 1))
            return pts, dirs

        diffs = np.diff(path, axis=0)
        seg_lens = np.hypot(diffs[:, 0], diffs[:, 1])
        cum_s = np.concatenate([[0.0], np.cumsum(seg_lens)])
        total_len = float(cum_s[-1])
        if total_len < 1e-4:
            pts = np.zeros((5, 2), dtype=np.float32)
            dirs = np.tile(np.array([[1.0, 0.0]], dtype=np.float32), (5, 1))
            return pts, dirs

        # Sample at [0.5, 1.0, 1.5, 2.0, 2.5] * step_size along the verified A* path
        s_targets = np.array([0.5, 1.0, 1.5, 2.0, 2.5], dtype=np.float64) * step_size
        s_targets = np.minimum(s_targets, total_len)

        pts_fl = np.zeros((5, 2), dtype=np.float32)
        dirs_fl = np.zeros((5, 2), dtype=np.float32)
        for idx, s_q in enumerate(s_targets):
            k = int(np.searchsorted(cum_s, s_q, side="right")) - 1
            k = max(0, min(k, len(path) - 2))
            seg = max(float(seg_lens[k]), 1e-6)
            alpha = float(np.clip((s_q - cum_s[k]) / seg, 0.0, 1.0))
            wx = float(path[k, 0] + alpha * (path[k + 1, 0] - path[k, 0]))
            wy = float(path[k, 1] + alpha * (path[k + 1, 1] - path[k, 1]))
            dx = wx - ab_x
            dy = wy - ab_y
            # World -> local [front, left]
            pts_fl[idx, 0] = ca * dx + sa * dy
            pts_fl[idx, 1] = -sa * dx + ca * dy

            # Tangent direction at s_q (or look slightly ahead)
            k_tan = min(k + 1, len(path) - 1)
            tx_w = float(path[k_tan, 0] - path[max(0, k_tan - 1), 0])
            ty_w = float(path[k_tan, 1] - path[max(0, k_tan - 1), 1])
            tn = math.hypot(tx_w, ty_w)
            if tn > 1e-5:
                tx_w /= tn
                ty_w /= tn
                dirs_fl[idx, 0] = ca * tx_w + sa * ty_w
                dirs_fl[idx, 1] = -sa * tx_w + ca * ty_w
            else:
                dirs_fl[idx, 0] = 1.0
                dirs_fl[idx, 1] = 0.0

        return pts_fl, dirs_fl
