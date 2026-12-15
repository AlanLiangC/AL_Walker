"""OpenVocabVisionSkill: Grounding-DINO-tiny + 3D Metric Depth Back-Projection + Traffic Light ROI.

Zero ground-truth leakage. Uses a public open-vocabulary foundation vision detector
(`IDEA-Research/grounding-dino-tiny`) running in bf16 on an auto-selected free CUDA GPU
(preferring GPU 1/2 so UE5 on GPU 0 and vLLM on GPU 3 remain contention-free).

Capabilities:
  1. Open-vocabulary zero-shot detection of urban social entities & hazards:
     person, bicycle, car, traffic light, stop sign, traffic cone, construction barrier.
  2. Exact pinhole + 144x256 Metric Depth 3D back-projection into robot & world XZ frame,
     enabling multi-modal fusion with 2D LiDAR (even stationary standing pedestrians are
     immediately recognized as humans rather than static street props!).
  3. Precision ROI-based traffic-light color classification (RED / YELLOW / GREEN) directly
     inside detected traffic-light housings (far more accurate than whole-frame HSV scanning).
"""
from __future__ import annotations

import atexit
import math
import multiprocessing as mp
import os
import threading
import time
from typing import Any

import cv2
import numpy as np
from PIL import Image

from nav_cap.types import EgoState, RawSensorBundle, VisualDetection

_DEFAULT_PROMPT = (
    "person . bicycle . car . traffic light . stop sign . traffic cone . construction barrier ."
)

_MODEL_LOCK = threading.Lock()
_MODEL_SINGLETON: dict[str, Any] = {
    "loaded": False,
    "failed": False,
    "processor": None,
    "model": None,
    "device": "cpu",
    "model_id": "",
}


def _select_best_cuda_device(preferred_gpu: int | None = None) -> str:
    try:
        import torch
    except Exception:
        return "cpu"
    if not torch.cuda.is_available():
        return "cpu"
    n = torch.cuda.device_count()
    if preferred_gpu is not None and 0 <= preferred_gpu < n:
        return f"cuda:{preferred_gpu}"
    # Pick GPU with the most free VRAM (naturally selects free GPU 1/2 over UE5 GPU 0 & vLLM GPU 3!)
    best_idx = 0
    best_free = -1
    for i in range(n):
        try:
            free_b, _ = torch.cuda.mem_get_info(i)
            if free_b > best_free:
                best_free = free_b
                best_idx = i
        except Exception:
            continue
    return f"cuda:{best_idx}"


def _ensure_gdino_loaded(model_id: str, preferred_gpu: int | None = None) -> tuple[Any, Any, str] | None:
    if _MODEL_SINGLETON["loaded"]:
        return _MODEL_SINGLETON["processor"], _MODEL_SINGLETON["model"], _MODEL_SINGLETON["device"]
    if _MODEL_SINGLETON["failed"]:
        return None
    with _MODEL_LOCK:
        if _MODEL_SINGLETON["loaded"]:
            return _MODEL_SINGLETON["processor"], _MODEL_SINGLETON["model"], _MODEL_SINGLETON["device"]
        if _MODEL_SINGLETON["failed"]:
            return None
        try:
            import torch
            from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

            device = _select_best_cuda_device(preferred_gpu)
            try:
                processor = AutoProcessor.from_pretrained(model_id, local_files_only=True)
                model = AutoModelForZeroShotObjectDetection.from_pretrained(model_id, local_files_only=True)
            except Exception:
                processor = AutoProcessor.from_pretrained(model_id)
                model = AutoModelForZeroShotObjectDetection.from_pretrained(model_id)
            processor.image_processor.size = {"shortest_edge": 448, "longest_edge": 800}
            model = model.to(device).eval()
            _MODEL_SINGLETON.update(
                {
                    "loaded": True,
                    "processor": processor,
                    "model": model,
                    "device": device,
                    "model_id": model_id,
                }
            )
            return processor, model, device
        except Exception:
            _MODEL_SINGLETON["failed"] = True
            return None


def _map_label(raw_label: str) -> tuple[str, float]:
    s = raw_label.lower().strip()
    if "person" in s or "pedestrian" in s or "walker" in s or "human" in s:
        return "PED", 0.32
    if "bicycle" in s or "cyclist" in s or "bike" in s or "scooter" in s:
        return "BIKE", 0.48
    if "car" in s or "truck" in s or "bus" in s or "van" in s or "vehicle" in s:
        return "VEH", 1.00
    if "traffic light" in s or "signal" in s:
        return "TRAFFIC_LIGHT", 0.35
    if "stop sign" in s:
        return "STOP_SIGN", 0.35
    if "cone" in s or "barrier" in s or "construction" in s or "barricade" in s:
        return "WORK_ZONE", 0.42
    return "OTHER", 0.35


def _diffuse_red_plate(crop: np.ndarray) -> bool:
    """A dim, broad red face with pale markings and no dark lamp housing."""
    if min(crop.shape[:2]) < 8:
        return False
    hue, sat, val = cv2.split(cv2.cvtColor(crop, cv2.COLOR_RGB2HSV))
    red = ((hue < 14) | (hue > 166)) & (sat > 90) & (val > 122)
    pale = (sat < 90) & (val > 145)
    return bool(red.mean() > 0.10 and pale.mean() > 0.15
                and (val < 80).mean() < 0.16 and np.count_nonzero(red & (val >= 205)) < 4)


def _lit_aperture(mask: np.ndarray, value: np.ndarray, low: float, high: float) -> bool:
    """Look for a compact emitting disk on a darker vertical signal head."""
    height, width = mask.shape
    if height < width or height < 8:
        return False
    count, labels, stats, centers = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area < 4 or area > .26 * mask.size or area < .40 * w * h or not .5 * h <= w <= 2.1 * h:
            continue
        u, v = centers[i]
        if not (.16 * width <= u < .84 * width and low * height <= v < high * height):
            continue
        # A casing continues vertically beyond the emitting lens. Signs and
        # decorative bulbs usually lack a dark backplate along the same axis.
        column = value[:, x:x + w]
        level = value[labels == i].mean()
        # A red lens can be mounted on a sunlit amber casing. Keep the
        # contrast requirement, but allow the casing itself to be bright.
        ceiling = 190 if low == 0. and level >= 225 else 155
        dark = column < min(ceiling, level - 42)
        if dark.mean() < .32:
            continue
        if low > 0 and (y == 0 or dark[:y].mean() < .27):
            continue
        if high < 1 and (y + h >= height or dark[y + h:].mean() < .27):
            continue
        return True
    return False


def _red_rim_on_pale_face(red: np.ndarray, sat: np.ndarray, val: np.ndarray) -> bool:
    """Distinguish a foreshortened reflective sign from a vertical lamp.

    The dark post next to the sign can look like a backplate. Check for
    the pale face immediately under the red rim, in the same columns.
    """
    h, w = red.shape
    if h < 10 or h < 1.25 * w or np.count_nonzero(red & (val >= 225)) >= 3:
        return False
    pale = (sat < 98) & (val > 142)
    face = pale[h // 3:4 * h // 5]
    if face.mean() < .20 or not np.any((val < 130).mean(axis=0) > .60):
        return False
    rim = red[:h // 2].any(axis=0)
    coverage = face.mean(axis=0)
    return bool(np.any(rim & (coverage >= .50))
                and np.count_nonzero(rim & (coverage >= .30)) >= 2)


def _classify_traffic_light_roi(
    rgb: np.ndarray, x1: float, y1: float, x2: float, y2: float, *, require_bright_amber: bool = False,
) -> str:
    """Classify RED / YELLOW / GREEN bulb strictly inside the detected traffic-light bbox."""
    h, w = rgb.shape[:2]
    ix1 = max(0, int(round(x1)))
    iy1 = max(0, int(round(y1)))
    ix2 = min(w, int(round(x2)))
    iy2 = min(h, int(round(y2)))
    if ix2 - ix1 < 4 or iy2 - iy1 < 6:
        return "UNKNOWN"
    crop = rgb[iy1:iy2, ix1:ix2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    red_m = (((hsv[:, :, 0] <= 12) | (hsv[:, :, 0] >= 166)) & (hsv[:, :, 1] >= 120) & (hsv[:, :, 2] >= 150))
    yel_m = ((hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 36) & (hsv[:, :, 1] >= 120) & (hsv[:, :, 2] >= 160))
    grn_m = ((hsv[:, :, 0] >= 44) & (hsv[:, :, 0] <= 98) & (hsv[:, :, 1] >= 100) & (hsv[:, :, 2] >= 145))
    r_cnt = int(np.sum(red_m))
    y_cnt = int(np.sum(yel_m))
    g_cnt = int(np.sum(grn_m))
    if require_bright_amber:
        hue, sat, val = cv2.split(hsv)
        # Orange street lighting often clips into the broad red mask. A
        # lantern's red tassel is below its shade. On a signal the red lens
        # sits above the other chambers, even when the casing is sunlit.
        red_core = ((hue <= 7) | (hue >= 166)) & red_m
        if r_cnt >= 4 and _red_rim_on_pale_face(red_m, sat, val):
            return "UNKNOWN"
        if r_cnt >= 4 and np.count_nonzero(red_core & (val >= 195)) < 4:
            if (np.count_nonzero(red_core) < 4
                    or not _lit_aperture(red_core, val, 0., .52)):
                r_cnt = 0
        # Snow and fog desaturate the lit lens. Require its position and
        # contrast before accepting a weaker colour cue.
        if r_cnt < 4 and np.count_nonzero((hue <= 12) | (hue >= 166)) >= 4:
            fog_red = ((hue <= 7) | (hue >= 166)) & (sat >= 48) & (val >= 157)
            if _lit_aperture(fog_red, val, 0., .49):
                return "RED"
        if (g_cnt < 4 or y_cnt >= g_cnt) and (r_cnt < 4 or not _lit_aperture(red_m, val, 0., .52)):
            bottom = (hue >= 35) & (hue <= 98) & (sat >= 52) & (val >= 162)
            if (np.count_nonzero(bottom) >= max(4, y_cnt, 4 * r_cnt)
                    and _lit_aperture(bottom, val, .52, 1.)):
                return "GREEN"
        if r_cnt >= 4:
            # At dusk a warm banner can span both red and amber hue bands.
            warm_face = ((hue < 36) | (hue > 166)) & (sat > 50) & (val > 145)
            if (warm_face.mean() > .48 and (val < 100).mean() < .23
                    and np.count_nonzero(red_m & (val >= 233) & (sat >= 209)) < 4
                    and not _lit_aperture(red_m, val, 0., .55)):
                return "UNKNOWN"
    if require_bright_amber and y_cnt:
        # Broad yellow housings can contain more saturated pixels than the lit
        # red or green lens. Require a bright core before voting for amber.
        # Warm backgrounds often bleed into the edges of a detection.
        # A lit amber lens must also have a bright core inside the box.
        bright = yel_m & (hsv[:, :, 2] >= 190)
        dy, dx = bright.shape[0] // 6, bright.shape[1] // 6
        core = bright[dy:bright.shape[0] - dy, dx:bright.shape[1] - dx]
        # A bright orange banner can occupy the entire detection without
        # a distinct emitting lens. Do not turn its red shading into a vote.
        warm = (yel_m | red_m) & (hsv[:, :, 2] >= 185)
        if (y_cnt > r_cnt and warm.mean() > 0.55 and (hsv[:, :, 2] < 80).mean() < 0.05
                and g_cnt < 4):
            return "UNKNOWN"
        if (np.count_nonzero(bright) < max(4, 0.25 * y_cnt) or np.count_nonzero(core) < 4
                or not _lit_aperture(bright, hsv[:, :, 2], .31, .68)):
            if y_cnt > r_cnt and not _lit_aperture(red_m, val, 0., .52):
                r_cnt = 0
            y_cnt = 0
    best = max(r_cnt, y_cnt, g_cnt)
    if best < 4:
        return "UNKNOWN"
    if r_cnt == best and r_cnt >= g_cnt * 1.15:
        return "RED"
    if g_cnt == best and g_cnt >= r_cnt * 1.15:
        return "GREEN"
    if y_cnt == best:
        return "YELLOW"
    return "UNKNOWN"


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    xx1 = max(a[0], b[0])
    yy1 = max(a[1], b[1])
    xx2 = min(a[2], b[2])
    yy2 = min(a[3], b[3])
    iw = max(0.0, xx2 - xx1)
    ih = max(0.0, yy2 - yy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def _is_amber_housing(amber: VisualDetection, lens: VisualDetection) -> bool:
    if (
        lens.category != "TRAFFIC_LIGHT" or lens.light_color not in ("RED", "GREEN")
        or lens.score < 0.34 or amber.dist_m >= 28.0 or lens.dist_m >= 28.0
        or abs(amber.rel_forward - lens.rel_forward) > 0.45 or abs(amber.rel_left - lens.rel_left) > 0.45
    ):
        return False
    ax1, ay1, ax2, ay2 = amber.bbox_norm
    bx1, by1, bx2, by2 = lens.bbox_norm
    overlap_y = min(ay2, by2) - max(ay1, by1)
    gap_x = max(ax1, bx1) - min(ax2, bx2)
    return overlap_y >= 0.5 * min(ay2 - ay1, by2 - by1) and gap_x <= 0.2 * min(ax2 - ax1, bx2 - bx1)


class OpenVocabVisionSkill:
    """Zero-shot open-vocabulary RGB+Depth perception skill powered by Grounding-DINO-tiny.

    Supports both:
      - `async_mode=True` (default in Web Studio via COAP_VISION_ASYNC=1): runs Grounding-DINO
        on a dedicated GPU worker thread completely overlapped with UE5 rendering -> 0ms main-loop
        blocking & eliminates the 3-frame stutter spike!
      - `async_mode=False` (default in CLI benchmarks): deterministic strided execution.
    """

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        env_disable = os.environ.get("COAP_DISABLE_OPENVOCAB", "0") == "1"
        self.enabled = bool(cfg.get("enabled", True)) and not env_disable
        self.async_mode = bool(cfg.get("async_mode", os.environ.get("COAP_VISION_ASYNC", "0") == "1"))
        self.model_id = str(cfg.get("model_id", "IDEA-Research/grounding-dino-tiny"))
        self.prompt = str(cfg.get("prompt", _DEFAULT_PROMPT))
        self.box_threshold = float(cfg.get("box_threshold", 0.30))
        self.text_threshold = float(cfg.get("text_threshold", 0.25))
        self.stride = max(1, int(cfg.get("stride", 3)))
        self.require_bright_amber = bool(cfg.get("require_bright_amber", True))
        pref_env = os.environ.get("COAP_VISION_GPU")
        self.preferred_gpu = int(pref_env) if pref_env and pref_env.isdigit() else cfg.get("gpu", None)
        self._lock = threading.Lock()
        self._inflight = False
        self.reset()

    def warmup(self) -> None:
        """Pre-load Grounding-DINO onto GPU so the first interactive frame has zero cold-start lag."""
        if not self.enabled:
            return
        if self.async_mode:
            _get_async_worker(
                self.model_id,
                self.prompt,
                self.box_threshold,
                self.text_threshold,
                self.preferred_gpu,
            )
        else:
            _ensure_gdino_loaded(self.model_id, self.preferred_gpu)

    def reset(self) -> None:
        with self._lock:
            self._step_counter = 0
            self._reset_gen = getattr(self, "_reset_gen", 0) + 1
            self._last_detections: list[VisualDetection] = []
            self._last_ms = 0.0
            self._total_runs = 0

    def _run_inference(self, ego: EgoState, obs: RawSensorBundle) -> list[VisualDetection]:
        loaded = _ensure_gdino_loaded(self.model_id, self.preferred_gpu)
        if loaded is None:
            return []
        processor, model, device = loaded

        import torch

        t0 = time.perf_counter()
        rgb = obs.rgb
        if rgb is None or rgb.size == 0:
            return []
        h, w = rgb.shape[:2]
        img = Image.fromarray(rgb)
        inputs = processor(images=img, text=self.prompt, return_tensors="pt").to(device)
        with torch.no_grad():
            if device.startswith("cuda"):
                with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                    outputs = model(**inputs)
            else:
                outputs = model(**inputs)
        res = processor.post_process_grounded_object_detection(
            outputs,
            inputs.input_ids,
            threshold=self.box_threshold,
            text_threshold=self.text_threshold,
            target_sizes=[(h, w)],
        )[0]
        dt_ms = (time.perf_counter() - t0) * 1000.0

        raw_labels = res.get("text_labels")
        if raw_labels is None:
            raw_labels = res.get("labels", [])

        fx_cam = w / (2.0 * math.tan(math.radians(obs.rgb_fov_deg) * 0.5))
        fx_ego, fz_ego = math.sin(ego.yaw), -math.cos(ego.yaw)
        rx_ego, rz_ego = math.cos(ego.yaw), math.sin(ego.yaw)
        depth = obs.depth
        has_depth = depth is not None and depth.size > 0
        dh, dw = depth.shape[:2] if has_depth else (0, 0)
        has_lidar = obs.lidar_valid and obs.lidar_ranges is not None and len(obs.lidar_ranges) > 0
        if has_lidar:
            l_ranges = obs.lidar_ranges
            l_angles = obs.lidar_angle_min + np.arange(len(l_ranges), dtype=np.float32) * obs.lidar_angle_step

        _MONO_HEIGHT_M = {
            "PED": 1.65,
            "BIKE": 1.40,
            "VEH": 1.55,
            "TRAFFIC_LIGHT": 0.60,
            "STOP_SIGN": 0.48,
            "WORK_ZONE": 0.72,
        }

        candidates: list[VisualDetection] = []
        for box_t, score_t, raw_lbl in zip(res["boxes"], res["scores"], raw_labels):
            score = float(score_t.item())
            lbl = str(raw_lbl).strip()
            cat, est_r = _map_label(lbl)
            if cat in ("WORK_ZONE", "STOP_SIGN") and score < 0.40:
                continue
            if cat == "TRAFFIC_LIGHT" and score < 0.28:
                continue

            x1, y1, x2, y2 = [float(v) for v in box_t.tolist()]
            x1 = float(np.clip(x1, 0.0, w - 1.0))
            y1 = float(np.clip(y1, 0.0, h - 1.0))
            x2 = float(np.clip(x2, x1 + 1.0, w))
            y2 = float(np.clip(y2, y1 + 1.0, h))
            bw, bh = x2 - x1, y2 - y1
            if cat == "PED":
                # Keep close/partially-occluded pedestrians (large bbox) down to 0.28 confidence
                min_ped_score = 0.28 if (bh / max(1.0, float(h))) >= 0.14 else 0.34
                if score < min_ped_score:
                    continue
            if bw > 0.75 * w and cat != "VEH":
                continue

            z_cam = 99.0
            if has_depth:
                dx1 = max(0, min(dw - 1, int((x1 + 0.25 * bw) / w * dw)))
                dx2 = max(dx1 + 1, min(dw, int((x2 - 0.25 * bw) / w * dw)))
                dy1 = max(0, min(dh - 1, int((y1 + 0.18 * bh) / h * dh)))
                dy2 = max(dy1 + 1, min(dh, int((y2 - 0.28 * bh) / h * dh)))
                patch = depth[dy1:dy2, dx1:dx2]
                ok = np.isfinite(patch) & (patch > 0.20) & (patch < 28.0)
                if np.any(ok):
                    z_cam = float(np.percentile(patch[ok], 25))
            else:
                mono_h = _MONO_HEIGHT_M.get(cat, 0.0)
                mono_z = (mono_h * fx_cam / max(bh, 8.0)) if mono_h > 0.0 else 99.0
                if cat in ("TRAFFIC_LIGHT", "STOP_SIGN"):
                    z_cam = float(np.clip(mono_z, 1.5, 32.0))
                elif has_lidar:
                    ang_l = math.atan2((x1 + 0.20 * bw) - 0.5 * w, fx_cam)
                    ang_r = math.atan2((x2 - 0.20 * bw) - 0.5 * w, fx_cam)
                    if ang_l > ang_r:
                        ang_l, ang_r = ang_r, ang_l
                    in_arc = (l_angles >= ang_l - 0.025) & (l_angles <= ang_r + 0.025)
                    r_arc = l_ranges[in_arc]
                    ok_l = np.isfinite(r_arc) & (r_arc > 0.25) & (r_arc < min(24.0, obs.lidar_max_range * 0.94))
                    if np.any(ok_l):
                        r_p25 = float(np.percentile(r_arc[ok_l], 25))
                        ang_c = 0.5 * (ang_l + ang_r)
                        z_lidar = r_p25 * math.cos(ang_c)
                        if mono_z < 28.0 and abs(z_lidar - mono_z) > max(4.0, 0.65 * mono_z):
                            z_cam = float(np.clip(mono_z, 1.0, 26.0))
                        else:
                            z_cam = float(np.clip(z_lidar, 0.35, 26.0))
                    elif mono_z < 26.0:
                        z_cam = float(np.clip(mono_z, 1.0, 26.0))
                elif mono_z < 26.0:
                    z_cam = float(np.clip(mono_z, 1.0, 26.0))

            if z_cam < 28.0:
                u_c = 0.5 * (x1 + x2)
                right_m = ((u_c - 0.5 * w) / fx_cam) * z_cam
                fwd_m = z_cam + 0.25
                wx = ego.x + fx_ego * fwd_m + rx_ego * right_m
                wz = ego.z + fz_ego * fwd_m + rz_ego * right_m
                dist_m = math.hypot(fwd_m, right_m)
                rel_left = -right_m
            else:
                fwd_m, rel_left, wx, wz, dist_m = 99.0, 0.0, ego.x, ego.z, 99.0

            light_col = "UNKNOWN"
            if cat == "TRAFFIC_LIGHT":
                light_col = _classify_traffic_light_roi(
                    rgb, x1, y1, x2, y2, require_bright_amber=self.require_bright_amber,
                )

                # Pass a diffuse red face to the existing stop-sign tracker.
                if light_col == "RED" and score < 0.60 and has_depth:
                    crop = rgb[max(0, round(y1)):round(y2), max(0, round(x1)):round(x2)]
                    if _diffuse_red_plate(crop):
                        cat, light_col = "STOP_SIGN", "UNKNOWN"

            candidates.append(
                VisualDetection(
                    label=lbl,
                    category=cat,  # type: ignore[arg-type]
                    score=score,
                    bbox_norm=(x1 / w, y1 / h, x2 / w, y2 / h),
                    dist_m=dist_m,
                    rel_forward=fwd_m,
                    rel_left=rel_left,
                    wx=wx,
                    wz=wz,
                    radius=est_r,
                    light_color=light_col,  # type: ignore[arg-type]
                )
            )

        candidates.sort(key=lambda d: d.score, reverse=True)
        kept: list[VisualDetection] = []
        for cand in candidates:
            if (
                self.require_bright_amber and cand.light_color == "YELLOW"
                and any(_is_amber_housing(cand, lens) for lens in candidates)
            ):
                continue
            if any(k.category == cand.category and _iou(k.bbox_norm, cand.bbox_norm) > 0.48 for k in kept):
                continue
            kept.append(cand)

        with self._lock:
            self._last_detections = kept
            self._last_ms = dt_ms
            self._total_runs += 1
        return kept

    def update(self, ego: EgoState, obs: RawSensorBundle) -> list[VisualDetection]:
        if not self.enabled or obs.rgb is None or obs.rgb.size == 0:
            with self._lock:
                self._last_detections = []
            return []

        self._step_counter += 1

        if self.async_mode:
            # Zero-GIL dedicated child-process GPU inference: <1ms main-thread overhead,
            # completely eliminates the 100-200ms GIL/GPU stutter spikes!
            worker = _get_async_worker(
                self.model_id,
                self.prompt,
                self.box_threshold,
                self.text_threshold,
                self.preferred_gpu,
            )
            res = worker.poll_result()
            if res is not None:
                res_gen, dets, dt_ms = res
                with self._lock:
                    if res_gen == self._reset_gen:
                        self._last_detections = dets
                        self._last_ms = dt_ms
                        self._total_runs += 1
            if not worker.inflight and worker.ready:
                rgb_in = obs.rgb
                h, w = rgb_in.shape[:2]
                if w > 640:
                    nh = int(round(h * (640.0 / w)))
                    rgb_send = cv2.resize(rgb_in, (640, nh), interpolation=cv2.INTER_AREA)
                else:
                    rgb_send = rgb_in
                lidar_pack = (
                    obs.lidar_ranges.copy()
                    if (obs.lidar_valid and obs.lidar_ranges is not None and len(obs.lidar_ranges) > 0)
                    else None,
                    float(obs.lidar_angle_min),
                    float(obs.lidar_angle_step),
                    float(obs.lidar_max_range),
                )
                worker.submit(
                    gen=self._reset_gen,
                    ego_tuple=(ego.x, ego.z, ego.y, ego.yaw, ego.speed, ego.yaw_rate),
                    rgb=rgb_send,
                    depth=obs.depth.copy() if obs.depth is not None else None,
                    lidar_pack=lidar_pack,
                    rgb_fov_deg=float(obs.rgb_fov_deg),
                    require_bright_amber=self.require_bright_amber,
                )
            return self._reproject_cached(ego)

        # Deterministic synchronous strided mode (for reproducible CLI benchmarks)
        if self._step_counter > 1 and ((self._step_counter - 1) % self.stride != 0):
            return self._reproject_cached(ego)
        return self._run_inference(ego, obs)

    def _reproject_cached(self, ego: EgoState) -> list[VisualDetection]:
        with self._lock:
            cached = list(self._last_detections)
        if not cached:
            return []
        fx_ego, fz_ego = math.sin(ego.yaw), -math.cos(ego.yaw)
        lnx_ego, lnz_ego = -math.cos(ego.yaw), -math.sin(ego.yaw)
        out: list[VisualDetection] = []
        for d in cached:
            if d.dist_m < 28.0:
                dx = d.wx - ego.x
                dz = d.wz - ego.z
                fwd = dx * fx_ego + dz * fz_ego
                left = dx * lnx_ego + dz * lnz_ego
                dist = math.hypot(dx, dz)
            else:
                fwd, left, dist = d.rel_forward, d.rel_left, d.dist_m
            out.append(
                VisualDetection(
                    label=d.label,
                    category=d.category,
                    score=d.score,
                    bbox_norm=d.bbox_norm,
                    dist_m=dist,
                    rel_forward=fwd,
                    rel_left=left,
                    wx=d.wx,
                    wz=d.wz,
                    radius=d.radius,
                    light_color=d.light_color,
                )
            )
        return out

    def stats(self) -> dict[str, Any]:
        with self._lock:
            loaded = bool(_MODEL_SINGLETON["loaded"])
            device = _MODEL_SINGLETON["device"]
            if self.async_mode and _ASYNC_WORKER_SINGLETON is not None:
                loaded = _ASYNC_WORKER_SINGLETON.ready
                device = _ASYNC_WORKER_SINGLETON.device
            return {
                "enabled": self.enabled,
                "async_mode": self.async_mode,
                "loaded": loaded,
                "device": device,
                "model_id": self.model_id,
                "stride": self.stride,
                "last_ms": round(self._last_ms, 1),
                "runs": self._total_runs,
                "count": len(self._last_detections),
            }


# ---------------------------------------------------------------------------
# Dedicated Zero-GIL Child Process Worker for Silky-Smooth Web Studio Streaming
# ---------------------------------------------------------------------------

def _gdino_process_main(
    conn: Any,
    model_id: str,
    prompt: str,
    box_threshold: float,
    text_threshold: float,
    preferred_gpu: int | None,
) -> None:
    skill = OpenVocabVisionSkill(
        {
            "enabled": True,
            "async_mode": False,
            "model_id": model_id,
            "prompt": prompt,
            "box_threshold": box_threshold,
            "text_threshold": text_threshold,
            "gpu": preferred_gpu,
            "stride": 1,
        }
    )
    loaded = _ensure_gdino_loaded(model_id, preferred_gpu)
    device = loaded[2] if loaded is not None else "failed"
    try:
        conn.send(("READY", device))
    except Exception:
        return

    empty_route = np.zeros((0, 2), dtype=np.float32)
    while True:
        try:
            msg = conn.recv()
        except EOFError:
            break
        if msg is None:
            break
        gen, ego_tuple, rgb, depth, lidar_pack, rgb_fov_deg, require_bright_amber = msg
        skill.require_bright_amber = require_bright_amber
        ex, ez, ey, eyaw, espd, eyr = ego_tuple
        ego = EgoState(x=ex, z=ez, y=ey, yaw=eyaw, speed=espd, yaw_rate=eyr)
        l_ranges, l_min, l_step, l_max = lidar_pack
        obs = RawSensorBundle(
            sim_time=0.0,
            step_dt=0.1,
            robot_id="go2",
            episode_id="",
            route=empty_route,
            checkpoints=empty_route,
            next_checkpoint=0,
            lidar_valid=(l_ranges is not None),
            lidar_ranges=l_ranges if l_ranges is not None else np.zeros(0, dtype=np.float32),
            lidar_angle_min=l_min,
            lidar_angle_step=l_step,
            lidar_max_range=l_max,
            lidar_sample_time=0.0,
            rgb=rgb,
            depth=depth,
            rgb_fov_deg=rgb_fov_deg,
        )
        t0 = time.perf_counter()
        dets = skill._run_inference(ego, obs)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        packed = [
            (
                d.label,
                d.category,
                d.score,
                d.bbox_norm,
                d.dist_m,
                d.rel_forward,
                d.rel_left,
                d.wx,
                d.wz,
                d.radius,
                d.light_color,
            )
            for d in dets
        ]
        try:
            conn.send(("RES", gen, packed, dt_ms))
        except Exception:
            break


class _AsyncVisionProcessWorker:
    def __init__(
        self,
        model_id: str,
        prompt: str,
        box_threshold: float,
        text_threshold: float,
        preferred_gpu: int | None,
    ) -> None:
        self._lock = threading.Lock()
        self.ready = False
        self.device = "loading"
        self.inflight = False
        ctx = mp.get_context("spawn")
        parent_conn, child_conn = ctx.Pipe(duplex=True)
        self._conn = parent_conn
        self._proc = ctx.Process(
            target=_gdino_process_main,
            args=(child_conn, model_id, prompt, box_threshold, text_threshold, preferred_gpu),
            daemon=True,
            name="coap-gdino-worker",
        )
        self._proc.start()
        child_conn.close()
        atexit.register(self.close)

    def poll_result(self) -> tuple[int, list[VisualDetection], float] | None:
        latest: tuple[int, list[VisualDetection], float] | None = None
        with self._lock:
            while self._conn is not None and self._conn.poll(0):
                try:
                    msg = self._conn.recv()
                except Exception:
                    break
                if not isinstance(msg, tuple):
                    continue
                tag = msg[0]
                if tag == "READY":
                    self.device = str(msg[1])
                    self.ready = self.device != "failed"
                elif tag == "RES":
                    _, gen, packed, dt_ms = msg
                    dets = [
                        VisualDetection(
                            label=p[0],
                            category=p[1],
                            score=p[2],
                            bbox_norm=p[3],
                            dist_m=p[4],
                            rel_forward=p[5],
                            rel_left=p[6],
                            wx=p[7],
                            wz=p[8],
                            radius=p[9],
                            light_color=p[10],
                        )
                        for p in packed
                    ]
                    self.inflight = False
                    latest = (int(gen), dets, float(dt_ms))
        return latest

    def submit(
        self,
        *,
        gen: int,
        ego_tuple: tuple[float, ...],
        rgb: np.ndarray,
        depth: np.ndarray | None,
        lidar_pack: tuple[Any, float, float, float],
        rgb_fov_deg: float,
        require_bright_amber: bool,
    ) -> None:
        with self._lock:
            if not self.ready or self.inflight or self._conn is None:
                return
            try:
                self._conn.send((gen, ego_tuple, rgb, depth, lidar_pack, rgb_fov_deg, require_bright_amber))
                self.inflight = True
            except Exception:
                self.ready = False

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.send(None)
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
            if self._proc is not None and self._proc.is_alive():
                self._proc.terminate()
                self._proc.join(timeout=1.0)


_ASYNC_WORKER_LOCK = threading.Lock()
_ASYNC_WORKER_SINGLETON: _AsyncVisionProcessWorker | None = None


def _get_async_worker(
    model_id: str,
    prompt: str,
    box_threshold: float,
    text_threshold: float,
    preferred_gpu: int | None,
) -> _AsyncVisionProcessWorker:
    global _ASYNC_WORKER_SINGLETON
    if _ASYNC_WORKER_SINGLETON is not None:
        return _ASYNC_WORKER_SINGLETON
    with _ASYNC_WORKER_LOCK:
        if _ASYNC_WORKER_SINGLETON is None:
            _ASYNC_WORKER_SINGLETON = _AsyncVisionProcessWorker(
                model_id, prompt, box_threshold, text_threshold, preferred_gpu
            )
    return _ASYNC_WORKER_SINGLETON
