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

_SAN_VOCAB: list[str] = [
    # Walkable (0..4)
    "sidewalk",
    "crosswalk",
    "pedestrian walkway",
    "paved footpath",
    "tiled plaza",
    # Motor roadway (5..7)
    "asphalt road",
    "street",
    "motor vehicle lane",
    # Nature / lawn / flowerbed (8..13)
    "grass",
    "lawn",
    "flowerbed",
    "soil",
    "bush",
    "hedge",
    # Rigid obstacles (14..23)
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
    # Ignored / sky / dynamic (24..25)
    "sky",
    "person",
]

_VOCAB_TO_SEM = np.array(
    [
        SEM_WALKABLE, SEM_CROSSWALK, SEM_WALKABLE, SEM_WALKABLE, SEM_WALKABLE,
        SEM_ROAD, SEM_ROAD, SEM_ROAD,
        SEM_NATURE, SEM_NATURE, SEM_NATURE, SEM_NATURE, SEM_NATURE, SEM_NATURE,
        SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE,
        SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE, SEM_OBSTACLE,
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
    def get_shared(cls, device: str = "cuda:0") -> Optional["SanTraversabilitySegmenter"]:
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
            self.res = 0.35
            self.size = 380          # 133.0m x 133.0m (fast <3ms A* over 50m+ outdoor goals)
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
        self.road_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.nature_votes = np.zeros((self.size, self.size), dtype=np.float32)
        self.visit_taboo = np.zeros((self.size, self.size), dtype=np.float32)
        self._prev_ego_xy: Optional[tuple[float, float]] = None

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
        self.road_votes.fill(0.0)
        self.nature_votes.fill(0.0)
        self.visit_taboo.fill(0.0)
        self._prev_ego_xy = None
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

        # Always mark ego's exact occupied footprint as verified free space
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

        ranges = np.full(self.LIDAR_N, self.LIDAR_MAX_RANGE, dtype=np.float32)
        angle_step = (self.LIDAR_MAX_RAD - self.LIDAR_MIN_RAD) / (self.LIDAR_N - 1)
        front_depth_small: Optional[np.ndarray] = None

        # Camera yaw offsets: ABotN yaw (+CCW=left, -CW=right), LiDAR sign (-left, +right)
        view_specs = {
            "front": (0.0, 0.0),
            "left": (math.pi / 2.0, -math.pi / 2.0),
            "right": (-math.pi / 2.0, math.pi / 2.0),
        }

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

            # Run SAN segmentation FIRST on Outdoor for every available view (~10ms/view) so walkable
            # sidewalks & crosswalks are mapped across the full 290-deg panoramic FOV!
            sem_map: Optional[np.ndarray] = None
            if (not self.is_indoor) and segmenter is not None and vname in rgbs:
                sem_map = segmenter.segment(rgbs[vname])

            # 1) Dense obstacle band projection (stride-4 vertically, stride-3 horizontally)
            r_start = int(h * 0.18)
            r_end = int(h * 0.80)
            band = dmap[r_start:r_end:4, ::3]
            if band.size == 0:
                continue
            vs_arr = (np.arange(r_start, r_end, 4, dtype=np.float32) - cy_s) / fy_s
            us_arr = (np.arange(0, w, 3, dtype=np.float32) - cx_s) / fx_s

            valid = (band > 0.18) & (band < self.max_depth_obs)
            z_world = cam_h - vs_arr[:, None] * band
            # Slope-immune ground-plane rejection: linear margin grows with depth so 2-deg uphill streets
            # NEVER get painted as brick walls at 6-8m!
            slope_k = 0.015 if self.is_indoor else 0.048
            z_min_dyn = self.z_obs_min + slope_k * band
            obs_mask = valid & (z_world >= z_min_dyn) & (z_world <= self.z_obs_max)

            if sem_map is not None:
                # Align SAN semantic map to exact band resolution
                sh, sw = sem_map.shape[:2]
                sr0 = int(round(sh * (r_start / float(h))))
                sr1 = max(sr0 + 1, int(round(sh * (r_end / float(h)))))
                sem_band = cv2.resize(
                    sem_map[sr0:sr1, :],
                    (band.shape[1], band.shape[0]),
                    interpolation=cv2.INTER_NEAREST,
                )
                # Veto sloped paved sidewalks/crosswalks from being marked as rigid walls!
                obs_mask = obs_mask & ~(((sem_band == SEM_WALKABLE) | (sem_band == SEM_CROSSWALK)) & (z_world < 0.60))
                # Conversely, catch real cars/trees/poles/walls labeled SEM_OBSTACLE cleanly above 0.22m within 6.5m!
                obs_mask = obs_mask | (valid & (band < 6.5) & (sem_band == SEM_OBSTACLE) & (z_world >= 0.22) & (z_world <= self.z_obs_max))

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

            # 3) Outdoor Open-Vocabulary Semantic Ground Projection (SAN)
            if sem_map is not None:
                self._project_semantics(
                    sem_map=sem_map,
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
                )

        return ranges, front_depth_small

    def _project_semantics(
        self,
        *,
        sem_map: np.ndarray,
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
    ) -> None:
        """Back-project SAN pixel classes to world (x, y) via pixel-aligned 3DGS metric depth."""
        sh, sw = sem_map.shape[:2]
        dh, dw = dmap.shape[:2]
        d_small = cv2.resize(dmap, (sw, sh), interpolation=cv2.INTER_NEAREST)

        scale_x = sw / float(dw)
        scale_y = sh / float(dh)
        fx_m, fy_m = fx_s * scale_x, fy_s * scale_y
        cx_m, cy_m = cx_s * scale_x, cy_s * scale_y

        # Focus on lower 62% of image (ground plane + low obstacles up to 11m)
        r0 = int(sh * 0.38)
        sub_sem = sem_map[r0::2, ::2]
        sub_d = d_small[r0::2, ::2]
        vs = (np.arange(r0, sh, 2, dtype=np.float32) - cy_m) / max(fy_m, 1.0)
        us = (np.arange(0, sw, 2, dtype=np.float32) - cx_m) / max(fx_m, 1.0)

        valid_d = (sub_d > 0.35) & (sub_d < 15.0)
        z_world = cam_h - vs[:, None] * sub_d

        # A) Ground semantic classes with inverse-distance trust weighting & active walkable/crosswalk override!
        gnd_mask = valid_d & (z_world > -0.45) & (z_world < (0.45 + 0.05 * sub_d))
        for sem_id, target_grid, base_w in (
            (SEM_CROSSWALK, self.crosswalk_votes, 2.60),
            (SEM_WALKABLE, self.walk_votes, 2.20),
            (SEM_ROAD, self.road_votes, 1.15),
            (SEM_NATURE, self.nature_votes, 1.65),
        ):
            m = gnd_mask & (sub_sem == sem_id)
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
                min_z = np.full(uniq_flat.shape, 15.0, dtype=np.float32)
                np.minimum.at(min_z, inv_idx, z_ok)
                w_dist = base_w / (1.0 + 0.16 * min_z)
                uy, ux = uniq_flat // self.size, uniq_flat % self.size
                target_grid[uy, ux] = np.minimum(12.0, target_grid[uy, ux] + w_dist)
                if sem_id in (SEM_WALKABLE, SEM_CROSSWALK):
                    if sem_id == SEM_CROSSWALK:
                        self.walk_votes[uy, ux] = np.minimum(12.0, self.walk_votes[uy, ux] + w_dist * 0.8)
                    # Close-range verified zebra crosswalk / sidewalk immediately overrides stale oblique road votes!
                    self.road_votes[uy, ux] *= 0.40
                    self.nature_votes[uy, ux] *= 0.50
                    self.occ_logodds[uy, ux] = np.maximum(-2.5, self.occ_logodds[uy, ux] - 0.35)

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
        if self.is_indoor:
            # Prefer verified free indoor hallways (occ < -0.15 => 1.00) over unobserved exterior void (1.42)
            # so A* never hallucinates 25m loops outside the apartment walls!
            unobserved = np.abs(self.occ_logodds) < 0.15
            cost[unobserved] = 1.42
        else:
            tot = self.walk_votes + self.crosswalk_votes + self.road_votes + self.nature_votes
            has_sem = tot > 0.35
            # Anisotropic UNOBSERVED cost: forward toward goal = 2.25 (> ROAD=2.15 so gray asphalt side-paths
            # never falsely swerve into unobserved space), backward away from goal = 5.50 (prevents 180-deg runaway!).
            unobs_cost = np.full((self.size, self.size), 2.25, dtype=np.float32)
            if ego_xy is not None and goal_xy is not None:
                ex, ey = float(ego_xy[0]), float(ego_xy[1])
                gx_w, gy_w = float(goal_xy[0]), float(goal_xy[1])
                gd = math.hypot(gx_w - ex, gy_w - ey)
                if gd > 1.0:
                    ugx, ugy = (gx_w - ex) / gd, (gy_w - ey) / gd
                    xs = self.origin_x + (np.arange(self.size, dtype=np.float32) + 0.5) * self.res - ex
                    ys = self.origin_y + (np.arange(self.size, dtype=np.float32) + 0.5) * self.res - ey
                    proj = ys[:, None] * ugy + xs[None, :] * ugx
                    rad = np.hypot(ys[:, None], xs[None, :])
                    cos_g = proj / np.maximum(rad, 1e-3)
                    back_t = np.clip((-cos_g - 0.10) / 0.35, 0.0, 1.0)
                    far_mask = (rad > 2.5).astype(np.float32)
                    unobs_cost = (2.25 + 3.25 * back_t * far_mask).astype(np.float32)

            cost = unobs_cost.copy()
            if np.any(has_sem):
                p_cw = np.where(has_sem, self.crosswalk_votes / np.maximum(tot, 1e-4), 0.0)
                p_walk = np.where(has_sem, self.walk_votes / np.maximum(tot, 1e-4), 0.0)
                p_road = np.where(has_sem, self.road_votes / np.maximum(tot, 1e-4), 0.0)
                p_nat = np.where(has_sem, self.nature_votes / np.maximum(tot, 1e-4), 0.0)
                base_c = np.where(p_cw > 0.25, 0.85, 1.00)
                sem_pen = (
                    1.15 * np.clip(p_road - 0.45 * (p_walk + p_cw), 0.0, 1.0)
                    + 5.50 * np.clip(p_nat - 0.30 * (p_walk + p_cw), 0.0, 1.0)
                )
                cost = np.where(has_sem, base_c + sem_pen, cost)

        # Soft wall-centering clearance cost so A* walks down doorway/hallway centerlines
        wall_pen = np.maximum(0.0, self.r_soft - self.edt_m)
        w_wall = 11.0 if self.is_indoor else 4.2
        cost += w_wall * (wall_pen * wall_pen)
        cost += 0.55 * self.visit_taboo
        self.sem_cost = cost.astype(np.float32)

    def _run_astar(
        self,
        start: tuple[int, int],
        goal: tuple[int, int],
        r_hard: float,
        max_expansions: int = 24000,
    ) -> tuple[Optional[list[tuple[int, int]]], bool]:
        """Fast 8-connected weighted A* over the online EDT + semantic costmap.

        Returns `(grid_path_or_none, reached_goal)`.
        """
        sx, sy = start
        gx, gy = goal
        if not (self._in_bounds(sx, sy) and self._in_bounds(gx, gy)):
            return None, False
        if sx == gx and sy == gy:
            return [start], True

        size = self.size
        edt = self.edt_m
        cost_grid = self.sem_cost
        res = self.res
        h_weight = 1.15 if self.is_indoor else 1.32

        # Allow escaping immediate start/goal bubbles even if slightly inside r_hard inflation
        start_bub_r2 = max(3, int(round(0.40 / res))) ** 2
        goal_bub_r2 = max(3, int(round(0.45 / res))) ** 2
        min_bub_edt = 0.08 if self.is_indoor else 0.14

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
                ng = cg + step_len * c_val
                if ng < g_score[n_idx]:
                    g_score[n_idx] = ng
                    parent[n_idx] = cur
                    h = math.hypot(gx - nx, gy - ny) * h_weight
                    heapq.heappush(heap, (ng + h, n_idx))

        if best_idx == s_idx and g_idx != s_idx:
            return None, False

        # Reconstruct path
        path: list[tuple[int, int]] = []
        cur = best_idx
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
            for j in range(min(n - 1, i + 28), i + 1, -1):
                if math.hypot(pts[j][0] - pts[i][0], pts[j][1] - pts[i][1]) > (3.2 if self.is_indoor else 6.0):
                    continue
                gx_j, gy_j = self.world_to_grid(pts[j][0], pts[j][1])
                end_c = float(self.sem_cost[gy_j, gx_j]) if self._in_bounds(gx_j, gy_j) else 1.5
                max_allow = max(base_c, end_c) + 0.9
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

        self._rebuild_cost_and_edt(ego_xy=(ab_x, ab_y), goal_xy=(gx_w, gy_w))

        s_cell = self.world_to_grid(ab_x, ab_y)
        # Clamp goal cell into map bounds if goal is beyond grid boundary (very rare, >64m)
        raw_gx, raw_gy = self.world_to_grid(gx_w, gy_w)
        g_cell = (int(np.clip(raw_gx, 1, self.size - 2)), int(np.clip(raw_gy, 1, self.size - 2)))

        edt_ego = float(self.edt_m[s_cell[1], s_cell[0]]) if self._in_bounds(*s_cell) else 2.0
        straight_dist = max(0.25, math.hypot(gx_w - ab_x, gy_w - ab_y))

        used_r = self.r_hard
        grid_path, reached = self._run_astar(s_cell, g_cell, self.r_hard)
        # On Indoor, if strict r_hard either failed OR hallucinated a huge >2.0x outer-void detour
        # because it sealed a narrow bedroom doorway, check r_hard_relaxed!
        strict_len = (len(grid_path) * self.res) if grid_path is not None else 999.0
        need_relax = (not reached) or (self.is_indoor and strict_len > max(3.5, 2.05 * straight_dist))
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
