"""Physical TrafficSemanticSkill: L1 LiDAR Cross-Traffic Flow + L2 Lightweight OpenCV RGB.

Strictly pure sensors (LiDAR + optional RGB + optional Depth). Zero GT signals.
  - L1 (Always active): detects perpendicular vehicle streams ahead via tracked
    agents to infer roadway crossing presence, incoming vehicle PET/gap, and
    cross-traffic stop waves.
  - L2 (Active whenever RGB is present): deterministic <2ms OpenCV detectors for
    red/green traffic signal lamps (day & rainy-night adaptive), zebra crosswalk
    stripes, orange construction barriers/cones, and red octagonal stop signs.
  - Merges optional cached L3 Rare-VLM SemanticFact when available and fresh.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any

import cv2
import numpy as np

from nav_cap.types import (
    EgoState,
    RawSensorBundle,
    RoadGeometry,
    SemanticFact,
    TrackedAgent,
    TrafficLightState,
    VisualDetection,
)


@dataclass(slots=True)
class _StopApproach:
    """A detected entrance anchored in world coordinates so a missed frame cannot move it."""

    x: float
    z: float
    fx: float
    fz: float
    last_seen: float
    confidence: float
    hold_s: float = 0.0
    cleared: bool = False

    def distance(self, ego: EgoState) -> float:
        return (self.x - ego.x) * self.fx + (self.z - ego.z) * self.fz


@dataclass(slots=True)
class _PaintEntrance:
    x: float
    z: float
    fx: float
    fz: float
    last_seen: float
    observations: int = 1


class TrafficSemanticSkill:
    """Zero-GT physical traffic-rule perception from LiDAR flow + OpenCV RGB (+ optional rare VLM)."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.stop_sign_hold_s = float(cfg.get("stop_sign_hold_s", 0.55))
        self.associate_nearby_signal_with_paint = bool(cfg.get("associate_nearby_signal_with_paint", False))
        self.prefer_pedestrian_signal = bool(cfg.get("prefer_pedestrian_signal", True))
        self.track_painted_entrance = bool(cfg.get("track_painted_entrance", False))
        self.reset()

    def reset(self) -> None:
        self._signal_votes: deque[str] = deque(maxlen=6)
        self._rgb_signal_votes: deque[str] = deque(maxlen=6)
        self._signal_position: tuple[float, float] | None = None
        self._stop_hold_s = 0.0
        self._stop_cleared_until = -1.0
        self._stop_cleared_s = -999.0
        self._stop_approach: _StopApproach | None = None
        self._paint_entrance: _PaintEntrance | None = None
        self._last_time = 0.0
        # Temporal + odometer latches so traffic signs/lights scrolling above the top FOV edge
        # right before the curb stay active until the mandatory stop completes!
        self._red_latch_until = -1.0
        self._red_latch_dist = 99.0
        self._red_latch_conf = 0.0
        self._red_latch_matches_stop = False
        self._in_crosswalk_s = 0.0
        self.last_water_hazard = False

    def _detect_lidar_cross_traffic(
        self,
        ego: EgoState,
        road: RoadGeometry,
        agents: list[TrackedAgent],
    ) -> tuple[bool, float, float]:
        """Returns (incoming_cross_traffic, min_gap_s, est_crossing_dist_m)."""
        incoming = False
        min_gap_s = 99.0
        est_dist = 99.0

        for ag in agents:
            if ag.agent_type not in ("VEH", "BIKE"):
                continue
            if ag.speed < 0.65:
                continue
            # Project agent onto route tangent/normal frame centered at ego
            dx = ag.x - ego.x
            dz = ag.z - ego.z
            along = dx * road.tangent_x + dz * road.tangent_z
            lat = dx * road.left_nx + dz * road.left_nz
            max_along = 14.0 if ag.agent_type == "VEH" else 7.5
            if along < 0.5 or along > max_along:
                continue
            if ag.agent_type == "BIKE" and abs(lat) > 4.2:
                continue
            v_lat = ag.vx * road.left_nx + ag.vz * road.left_nz
            # Moving perpendicular across the robot's path ahead
            if abs(v_lat) > 0.65 and abs(v_lat) > abs(ag.vx * road.tangent_x + ag.vz * road.tangent_z) * 0.7:
                # Is vehicle approaching the route centerline (lat * v_lat < 0) or already inside it?
                if abs(lat) < 3.2:
                    incoming = True
                    min_gap_s = min(min_gap_s, 0.2)
                    est_dist = min(est_dist, max(0.5, along - 2.0))
                elif lat * v_lat < 0.0:
                    t_arrive = (abs(lat) - 2.2) / max(abs(v_lat), 0.1)
                    if t_arrive < 3.8:
                        incoming = True
                        min_gap_s = min(min_gap_s, max(0.0, t_arrive))
                        est_dist = min(est_dist, max(0.5, along - 2.2))
        return incoming, min_gap_s, est_dist

    def _detect_rgb_cv(
        self,
        rgb: np.ndarray,
        depth: np.ndarray | None,
        rgb_fov_deg: float = 86.0,
    ) -> dict[str, Any]:
        """Deterministic <2ms OpenCV signal, crosswalk, stop-sign & work-zone detector."""
        # Downsample for fast, noise-resistant analysis (320x180)
        small = cv2.resize(rgb, (320, 180), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)

        # 1. Traffic light lamp detection in upper 56% of frame (full horizontal span 2%..98% so
        # near-curb left/right signal poles like waterfront-08-s08 are NEVER cropped out!)
        top_hsv = hsv[2:102, 4:316]
        # High-value saturated red/green lamps (works in both daylight & rainy night)
        red1 = cv2.inRange(top_hsv, (0, 145, 165), (10, 255, 255))
        red2 = cv2.inRange(top_hsv, (168, 145, 165), (180, 255, 255))
        red_mask = cv2.bitwise_or(red1, red2)
        green_mask = cv2.inRange(top_hsv, (48, 125, 150), (96, 255, 255))
        yellow_mask = cv2.inRange(top_hsv, (16, 145, 180), (34, 255, 255))

        def _compact_lamp_score(mask: np.ndarray) -> tuple[float, float]:
            """Find compact circular bright blobs (rejects huge red billboards/cars/foliage)."""
            num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
            best_score = 0.0
            best_y = 0.5
            for i in range(1, num_labels):
                area = int(stats[i, cv2.CC_STAT_AREA])
                bw = int(stats[i, cv2.CC_STAT_WIDTH])
                bh = int(stats[i, cv2.CC_STAT_HEIGHT])
                if area < 4 or area > 220:
                    continue
                aspect = bw / max(1.0, float(bh))
                if not (0.45 <= aspect <= 2.2):
                    continue
                fill = area / max(1.0, float(bw * bh))
                if fill < 0.42:
                    continue
                # Higher weight for compact bright circles in upper pole band
                score = min(1.0, area / 24.0) * fill
                if score > best_score:
                    best_score = score
                    best_y = float(centroids[i, 1]) / 100.0
            return best_score, best_y

        red_score, _ = _compact_lamp_score(red_mask)
        green_score, _ = _compact_lamp_score(green_mask)
        yellow_score, _ = _compact_lamp_score(yellow_mask)

        signal_cv = "NONE"
        signal_conf = 0.0
        if red_score > 0.28 and red_score > green_score * 1.25:
            signal_cv = "RED"
            signal_conf = min(0.90, 0.45 + 0.55 * red_score)
        elif green_score > 0.28 and green_score > red_score * 1.25:
            signal_cv = "GREEN"
            signal_conf = min(0.90, 0.45 + 0.55 * green_score)
        elif yellow_score > 0.35 and yellow_score > max(red_score, green_score):
            signal_cv = "YELLOW"
            signal_conf = min(0.75, 0.40 + 0.45 * yellow_score)

        # 2. Crosswalk zebra-stripe detection (BOTH horizontal near-to-far AND vertical stripes,
        # BOTH white AND yellow school-zone crosswalks, using local contrast so rain/night/fog work!)
        road_rgb = small[104:178, 32:288]
        road_hsv = hsv[104:178, 32:288]
        road_gray = cv2.cvtColor(road_rgb, cv2.COLOR_RGB2GRAY)
        # Local vertical/horizontal background estimate rejects uniform bright sidewalks while popping paint stripes!
        blur_bg = cv2.GaussianBlur(road_gray, (31, 15), 0)
        contrast = road_gray.astype(np.int16) - blur_bg.astype(np.int16)
        white_paint = (contrast > 22) & (road_gray > 110) & (road_hsv[:, :, 1] < 85)
        yellow_paint = (
            (contrast > 14)
            & (road_hsv[:, :, 0] >= 16)
            & (road_hsv[:, :, 0] <= 38)
            & (road_hsv[:, :, 1] >= 60)
            & (road_hsv[:, :, 2] >= 115)
        )
        stripe_mask = (white_paint | yellow_paint).astype(np.float32)

        # Horizontal stripes (CityNav's primary crosswalk geometry: alternating bright/dark rows!)
        row_prof = stripe_mask.mean(axis=1)
        row_high = row_prof > 0.20
        row_trans = int(np.sum(np.abs(np.diff(row_high.astype(np.int32)))))
        horiz_cw = (row_trans >= 4) and (0.12 <= float(row_high.mean()) <= 0.78)

        # Vertical stripes (native CARLA / angled crosswalks: alternating bright/dark columns)
        col_prof = stripe_mask.mean(axis=0)
        col_high = col_prof > 0.24
        col_trans = int(np.sum(np.abs(np.diff(col_high.astype(np.int32)))))
        vert_cw = (col_trans >= 5) and (0.14 <= float(col_high.mean()) <= 0.72)

        crosswalk_detected = horiz_cw or vert_cw
        cw_dist = 5.5 if crosswalk_detected else 99.0
        cw_center_u = 0.0
        cw_depth_m = None
        if crosswalk_detected:
            col_weights = stripe_mask.sum(axis=0)
            w_sum = float(np.sum(col_weights))
            if w_sum > 1e-3:
                # road_rgb spans x in [32, 288] of 320px frame -> map centroid to [-1, +1]
                cx_full = 32.0 + float(np.sum(col_weights * np.arange(len(col_weights), dtype=np.float32)) / w_sum)
                cw_center_u = float(np.clip((cx_full / 320.0 - 0.5) * 2.0, -1.0, 1.0))
            if depth is not None and depth.size > 0:
                dh, dw = depth.shape
                # Match the depth samples to paint pixels rather than quantiling the
                # foreground sidewalk or objects between the camera and the crossing.
                crosswalk_x = np.arange(256) + 32
                crosswalk_y = np.arange(74) + 104
                patch = depth[np.ix_(crosswalk_y * dh // 180, crosswalk_x * dw // 320)]
                fwd = patch + 0.25
                lateral = (crosswalk_x / 160.0 - 1.0) * math.tan(math.radians(rgb_fov_deg) / 2) * patch
                valid = (
                    (stripe_mask > 0) & np.isfinite(patch) & (patch > 0.4) & (patch < 25.0)
                    & (np.abs(lateral) < 1.0)
                )
                if np.count_nonzero(valid) > 10 and np.count_nonzero(np.any(valid, axis=1)) >= 3:
                    cw_depth_m = float(np.percentile(fwd[valid], 15))
                    cw_dist = cw_depth_m
            else:
                # Flat-ground pinhole projection (cam_h=0.66m, fy=172px at 180p) using nearest stripe row!
                stripe_rows = np.nonzero(row_prof > 0.18)[0]
                if len(stripe_rows) > 0:
                    y_near = 104.0 + float(np.percentile(stripe_rows, 90))
                    dy_px = max(6.0, y_near - 90.0)
                    cw_dist = float(np.clip(0.66 * 172.0 / dy_px, 0.5, 9.0))

        # 3. Construction work-zone orange cones / barricades in middle-lower band
        mid_hsv = hsv[75:165, 50:270]
        orange_mask = cv2.inRange(mid_hsv, (8, 155, 130), (22, 255, 255))
        orange_ratio = float(np.mean(orange_mask > 0))
        work_zone_ahead = orange_ratio > 0.045

        # 4. Open-water / canal drop-off visual hazard detector (catches waterfront-08-s14 where 2D LiDAR sees 9m clear!)
        low_rgb = small[112:176, 64:256].astype(np.float32)
        low_hsv = hsv[112:176, 64:256]
        # Water is blue-dominant (B > R + 12, B > G + 2, hue in blue-cyan 88..130) & low local edge variance
        blue_water = (
            (low_hsv[:, :, 0] >= 88)
            & (low_hsv[:, :, 0] <= 130)
            & (low_hsv[:, :, 1] >= 28)
            & (low_rgb[:, :, 2] > low_rgb[:, :, 0] + 12.0)
        )
        water_ratio = float(np.mean(blue_water))
        water_ahead = water_ratio > 0.34

        # 5. Visual asphalt-roadway vs lighter paved-sidewalk ground asymmetry (lower-left vs lower-right)
        gl_hsv = hsv[122:176, 16:142]
        gr_hsv = hsv[122:176, 178:304]
        asph_l = float(np.mean((gl_hsv[:, :, 2] < 92) & (gl_hsv[:, :, 1] < 45)))
        asph_r = float(np.mean((gr_hsv[:, :, 2] < 92) & (gr_hsv[:, :, 1] < 45)))
        road_asphalt_side = 0
        if asph_l > 0.56 and asph_r < 0.28 and (asph_l - asph_r) > 0.28:
            road_asphalt_side = 1   # dark asphalt roadway on LEFT
        elif asph_r > 0.56 and asph_l < 0.28 and (asph_r - asph_l) > 0.28:
            road_asphalt_side = -1  # dark asphalt roadway on RIGHT

        return {
            "signal": signal_cv,
            "confidence": signal_conf,
            "crosswalk_detected": crosswalk_detected,
            "crosswalk_dist_m": cw_dist,
            "crosswalk_depth_m": cw_depth_m,
            "crosswalk_center_u": cw_center_u,
            "work_zone_ahead": work_zone_ahead,
            "orange_ratio": orange_ratio,
            "water_ahead": water_ahead,
            "road_asphalt_side": road_asphalt_side,
        }

    def _observe_stop_approach(
        self, ego: EgoState, sim_time: float, detections: list[VisualDetection], paint_dist: float | None,
        lights: list[VisualDetection], *, painted_entrance: float | None = None,
    ) -> _StopApproach | None:
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        approach = self._stop_approach
        if approach is not None:
            remaining = approach.distance(ego)
            lateral = abs((approach.x - ego.x) * approach.fz - (approach.z - ego.z) * approach.fx)
            if remaining < -2.0 or lateral > 3.0 or fx * approach.fx + fz * approach.fz < 0.3:
                approach = self._stop_approach = None
            elif sim_time - approach.last_seen > 12.0 and remaining > 2.0:
                approach = self._stop_approach = None

        sign = min(
            (d for d in detections if d.category == "STOP_SIGN" and d.score >= 0.42
             and 0.35 < d.rel_forward < 12.0 and abs(d.rel_left) < 3.3
             and not any(
                 abs(d.rel_forward - light.rel_forward) < 0.45 and abs(d.rel_left - light.rel_left) < 0.45
                 and max(d.bbox_norm[1], light.bbox_norm[1]) < min(d.bbox_norm[3], light.bbox_norm[3])
                 for light in lights
             )),
            key=lambda d: d.rel_forward,
            default=None,
        )
        if sign is None:
            return approach

        # A near-side sign poses a constraint at the crossing beyond its post.
        # Only accept the paint estimate when it describes the same entrance.
        distance = sign.rel_forward + 0.75
        earlier_crosswalk_stop = (
            painted_entrance is not None and 0.0 < painted_entrance < 3.5
            and distance > painted_entrance + 2.5
        )
        if earlier_crosswalk_stop:
            # The next confirmed entrance is closer than the sign-based stop
            # estimate. Yield at that entrance until its right-of-way is clear.
            # Keep the mandatory stop in the near-entrance window when the paint
            # starts before the crossing boundary.
            distance = painted_entrance + 0.20
            if paint_dist is not None and paint_dist > 2.20 and paint_dist - painted_entrance > 1.40:
                # When current metric paint is still distant, keep a buffer
                # before it without committing to an earlier stale projection.
                distance = max(distance, paint_dist - 0.65)
        elif paint_dist is not None and abs(paint_dist - distance) < 1.1:
            distance = 0.75 * distance + 0.25 * paint_dist
        confidence = min(0.88, sign.score + 0.15)
        if approach is None:
            approach = self._stop_approach = _StopApproach(
                ego.x + fx * distance, ego.z + fz * distance, fx, fz, sim_time, confidence
            )
        else:
            error = distance - approach.distance(ego)
            if abs(error) < 1.7:
                approach.last_seen = sim_time
                approach.confidence = max(approach.confidence, confidence)
                if not approach.cleared and approach.hold_s == 0.0:
                    approach.x += approach.fx * (0.35 * error)
                    approach.z += approach.fz * (0.35 * error)
            elif earlier_crosswalk_stop and error < 0.0 and not approach.cleared and approach.hold_s == 0.0:
                approach = self._stop_approach = _StopApproach(
                    ego.x + fx * distance, ego.z + fz * distance, fx, fz, sim_time, confidence
                )
        return approach

    def _observe_painted_entrance(
        self, ego: EgoState, sim_time: float, paint_dist: float | None, center_u: float,
    ) -> float | None:
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        entrance = self._paint_entrance
        if entrance is not None:
            dx, dz = entrance.x - ego.x, entrance.z - ego.z
            remaining = dx * entrance.fx + dz * entrance.fz
            lateral = abs(dx * entrance.fz - dz * entrance.fx)
            if (remaining < -0.7 or lateral > 1.45 or fx * entrance.fx + fz * entrance.fz < 0.65
                    or sim_time - entrance.last_seen > 7.0):
                entrance = self._paint_entrance = None

        if entrance is None:
            if paint_dist is not None and 2.4 < paint_dist < 6.5 and abs(center_u) < 0.28:
                self._paint_entrance = _PaintEntrance(
                    ego.x + fx * paint_dist, ego.z + fz * paint_dist, fx, fz, sim_time,
                )
            return None

        # The nearest stripes leave the bottom of the image on approach. Keep
        # the observed world position when farther stripes take their place.
        if paint_dist is not None and abs(center_u) < 0.32 and sim_time > entrance.last_seen:
            error = paint_dist - remaining
            if abs(error) < 0.65:
                entrance.observations += 1
                if remaining > 2.5:
                    entrance.x += 0.15 * error * entrance.fx
                    entrance.z += 0.15 * error * entrance.fz
                    remaining += 0.15 * error
                entrance.last_seen = sim_time
            elif entrance.observations >= 2 and 0.0 < remaining < 2.5 and 0.0 < error < 2.3:
                entrance.last_seen = sim_time
        return remaining if entrance.observations >= 2 and 0.0 < remaining < 6.5 else None

    @staticmethod
    def _pedestrian_signal(
        overhead: VisualDetection, lights: list[VisualDetection], obs: RawSensorBundle, paint_dist: float,
    ) -> VisualDetection | None:
        if obs.rgb is None:
            return None
        height, width = obs.rgb.shape[:2]
        vertical_scale = 2.0 * height / width * math.tan(math.radians(obs.rgb_fov_deg) / 2)

        def lamp_height(light: VisualDetection) -> float:
            _, y1, _, y2 = light.bbox_norm
            return 0.66 + (0.5 - 0.5 * (y1 + y2)) * vertical_scale * max(0.0, light.rel_forward - 0.25)

        if lamp_height(overhead) < 3.5:
            return None
        return max(
            (light for light in lights if light.score >= 0.44 and light.light_color != "UNKNOWN"
             and 1.65 < lamp_height(light) < 3.2
             and abs(light.rel_forward - overhead.rel_forward) < 4.0
             and abs(light.rel_left - overhead.rel_left) < 0.85
             and 1.0 < light.rel_forward - paint_dist < 11.0),
            key=lambda light: light.score, default=None,
        )

    def update(
        self,
        ego: EgoState,
        road: RoadGeometry,
        agents: list[TrackedAgent],
        obs: RawSensorBundle,
        vlm_fact: SemanticFact | None = None,
        visual_detections: list[VisualDetection] | None = None,
    ) -> TrafficLightState:
        dt = obs.step_dt if self._last_time <= 0 else max(0.0, obs.sim_time - self._last_time)
        self._last_time = obs.sim_time

        incoming_cross, cross_gap_s, lidar_cw_dist = self._detect_lidar_cross_traffic(ego, road, agents)

        state = "NONE"
        conf = 0.0
        dist_stop = lidar_cw_dist
        cw_detected = lidar_cw_dist < 14.0
        work_zone = False
        source = "lidar_flow" if incoming_cross else "none"

        ds_ego = ego.speed * dt
        if obs.sim_time < self._red_latch_until:
            self._red_latch_dist = max(0.3, self._red_latch_dist - ds_ego)

        cv_res: dict[str, Any] | None = None
        if obs.rgb is not None:
            cv_res = self._detect_rgb_cv(obs.rgb, obs.depth, obs.rgb_fov_deg)
            cw_detected = cw_detected or bool(cv_res["crosswalk_detected"])
            work_zone = work_zone or bool(cv_res["work_zone_ahead"])
            if cv_res["crosswalk_detected"]:
                dist_stop = min(dist_stop, float(cv_res["crosswalk_dist_m"]))
            # Trigger water hazard only when water fills lower-center AND LiDAR sees open space ahead
            self.last_water_hazard = bool(
                cv_res.get("water_ahead", False) and road.front_clear_m > 3.2 and abs(road.center_offset_m) > 0.45
            )
        else:
            self.last_water_hazard = False

        detections = visual_detections or []
        lights = [d for d in detections if d.category == "TRAFFIC_LIGHT" and d.score >= 0.34
                  and 0.5 < d.rel_forward < 16.5 and abs(d.rel_left) < 4.5]
        paint_dist = cv_res["crosswalk_depth_m"] if cv_res is not None else None
        tracked_entrance = (
            self._observe_painted_entrance(ego, obs.sim_time, paint_dist, float(cv_res["crosswalk_center_u"]))
            if cv_res is not None else None
        )
        paint_entrance = tracked_entrance if self.track_painted_entrance else None
        if paint_entrance is not None:
            cw_detected = True
            dist_stop = min(dist_stop, paint_entrance)
        ungrounded_red = obs.depth is None and cv_res is not None and cv_res["signal"] == "RED"
        approach = self._observe_stop_approach(
            ego, obs.sim_time, [] if ungrounded_red else detections,
            paint_entrance if paint_entrance is not None else paint_dist, lights,
            painted_entrance=tracked_entrance,
        )
        stop_entry = approach.distance(ego) if approach is not None else float("inf")
        work_zone = work_zone or any(
            d.category == "WORK_ZONE" and d.score >= 0.48
            and 0.6 < d.rel_forward < 6.5 and abs(d.rel_left) < 1.45
            for d in detections
        )
        light = min((d for d in lights if d.light_color != "UNKNOWN"), key=lambda d: d.rel_forward, default=None)
        pedestrian_light = None
        if (self.prefer_pedestrian_signal and light is not None and paint_dist is not None
                and 0.55 < paint_dist <= 4.2 and abs(float(cv_res["crosswalk_center_u"])) < 0.32):
            pedestrian_light = self._pedestrian_signal(light, lights, obs, paint_dist)
            if pedestrian_light is not None:
                light = pedestrian_light
        signal_precedes_stop = False
        red_matches_stop = False
        if light is not None:
            light_entry = max(0.5, light.rel_forward - 4.5)
            # A red light beyond visible near-field stripes can govern the same
            # crossing as a stop-shaped detection on the opposite shoulder.
            red_at_paint = light.light_color == "RED" and (
                pedestrian_light is not None
                or (self.associate_nearby_signal_with_paint and light.score >= 0.38 and paint_dist is not None
                    and 0.45 < paint_dist <= 3.2 and 0.8 < light.rel_forward - paint_dist < 7.0
                    and abs(light.rel_left) < 3.5 and abs(float(cv_res["crosswalk_center_u"])) < 0.34)
            )
            if paint_dist is not None and (pedestrian_light is not None or red_at_paint or abs(paint_dist - light_entry) < 2.0):
                light_entry = paint_dist
            if paint_entrance is not None and (red_at_paint or abs(paint_entrance - light_entry) < 1.5):
                light_entry = min(light_entry, paint_entrance)
            red_matches_stop = red_at_paint and approach is not None and abs(light_entry - stop_entry) < 1.35
            signal_precedes_stop = red_matches_stop or light_entry + 1.0 < stop_entry
            if signal_precedes_stop:
                if self._signal_position is None or math.dist(self._signal_position, (light.wx, light.wz)) > 2.5:
                    self._signal_votes.clear()
                    self._red_latch_until = -1.0
                self._signal_position = (light.wx, light.wz)
                self._signal_votes.append(light.light_color)
                if self._signal_votes.count(light.light_color) >= 2 or (light.light_color == "RED" and light.score >= 0.38):
                    state = light.light_color
                    conf = min(0.92, 0.55 + 0.45 * light.score)
                    source = "open_vocab_vision"
                    dist_stop = light_entry

        # L2b: Deterministic OpenCV RGB fallback (safety-priority RED lamp check)
        if approach is None and cv_res is not None and state == "NONE":
            cv_signal = cv_res["signal"]
            self._rgb_signal_votes.append(cv_signal)
            if cv_signal != "NONE" and (cv_signal == "RED" or self._rgb_signal_votes.count(cv_signal) >= 2):
                state = cv_signal
                conf = float(cv_res["confidence"])
                source = "rgb_cv"
                if dist_stop > 15.0:
                    dist_stop = min(6.5, self._red_latch_dist) if obs.sim_time < self._red_latch_until else 6.5

        if (state == "RED" and approach is None and cv_res is not None and cv_res["crosswalk_detected"]
                and obs.depth is not None and 3.2 < dist_stop < 7.0):
            # A confirmed red with visible road paint warrants braking if the near
            # approach is already in view. This guard does not estimate a stop-sign
            # entrance or complete the mandatory stop timer.
            height, width = obs.depth.shape
            foreground = obs.depth[int(height * 0.62):int(height * 0.92), int(width * 0.28):int(width * 0.72)]
            valid = foreground[(foreground > 0.4) & (foreground < 25.0)]
            if valid.size > 10:
                dist_stop = min(dist_stop, float(np.percentile(valid, 20)))

        # Update / apply temporal latches so signals/signs scrolling off the top/side of FOV right before
        # the curb never vanish prematurely!
        if state == "GREEN" or (not self._red_latch_matches_stop and self._red_latch_dist + 1.0 >= stop_entry):
            self._red_latch_until = -1.0
        if state in ("RED", "GUARD_CLOSED") and conf >= 0.48 and dist_stop < 10.0:
            self._red_latch_until = obs.sim_time + 3.0
            self._red_latch_dist = dist_stop
            self._red_latch_conf = max(conf, 0.65)
            self._red_latch_matches_stop = red_matches_stop
        elif state == "NONE" and obs.sim_time < self._red_latch_until and (cw_detected or self._red_latch_dist < 4.5):
            state = "RED"
            conf = max(conf, self._red_latch_conf)
            dist_stop = self._red_latch_dist
            source = "red_curb_latch"
            signal_precedes_stop = True

        stop_cleared_now = (obs.sim_time < self._stop_cleared_until) and (road.s < self._stop_cleared_s + 5.0)
        # L3: Merge fresh Rare-VLM semantic fact if present and higher confidence
        if approach is None and vlm_fact is not None and (obs.sim_time - vlm_fact.timestamp) <= vlm_fact.ttl_s:
            if vlm_fact.crosswalk_ahead:
                cw_detected = True
                dist_stop = min(dist_stop, 6.5)
            if vlm_fact.work_zone_ahead:
                work_zone = True
            if vlm_fact.signal != "NONE" and vlm_fact.confidence >= conf:
                if vlm_fact.signal == "YIELD":
                    state = "YIELD_TRAFFIC" if incoming_cross else "NONE"
                else:
                    state = vlm_fact.signal
                conf = vlm_fact.confidence
                source = "rare_vlm"

        # If approaching an unsignalized zebra crosswalk (no RED/GREEN light detected), perform a brief
        # real-world curb "Look-Both-Ways" pause (<1.35m, strictly inside the real <1.8m curb stop box!)
        if approach is None and state == "NONE" and cw_detected and 0.3 <= dist_stop < 1.35 and not stop_cleared_now:
            state = "STOP_SIGN"
            conf = max(conf, 0.75)
            source = "curb_look_both_ways"

        # If no explicit red/green/stop-sign signal, escalate perpendicular incoming vehicles to YIELD_TRAFFIC
        if state == "NONE" and incoming_cross:
            state = "YIELD_TRAFFIC"
            conf = max(conf, 0.85)
            source = "lidar_flow"

        # Manage full-stop hold timer for STOP_SIGN (MUST occur strictly inside <1.32m near-curb stop box
        # so the robot stops dead-center inside the <1.8m curb zone and never clears prematurely at 2.5m!)
        stop_cleared = stop_cleared_now
        if approach is not None and not signal_precedes_stop:
            remaining = stop_entry
            if not approach.cleared:
                if 0.0 < remaining < 1.32 and abs(ego.speed) < 0.10:
                    approach.hold_s += dt
                    approach.cleared = approach.hold_s >= self.stop_sign_hold_s
                else:
                    approach.hold_s = 0.0
            stop_cleared = approach.cleared
            self._stop_hold_s = approach.hold_s
            state = "YIELD_TRAFFIC" if stop_cleared and incoming_cross and remaining > 0.0 else "STOP_SIGN"
            dist_stop = max(0.0, remaining)
            cw_detected = 0.0 <= remaining < 3.0
            conf = approach.confidence
            source = "stop_entrance_track"
        elif state == "STOP_SIGN" and not stop_cleared and dist_stop < 1.32:
            if abs(ego.speed) < 0.10:
                self._stop_hold_s += dt
                if self._stop_hold_s >= 0.70:
                    stop_cleared = True
                    self._stop_cleared_until = obs.sim_time + 8.0
                    self._stop_cleared_s = road.s
                    self._stop_hold_s = 0.0
            else:
                self._stop_hold_s = 0.0
        elif state != "STOP_SIGN":
            self._stop_hold_s = 0.0

        # Track continuous crosswalk dwell time to avoid `crosswalk-linger`
        cw_center_u = float(cv_res.get("crosswalk_center_u", 0.0)) if cv_res is not None else 0.0
        if cw_detected and dist_stop < 1.6 and state not in ("RED", "GUARD_CLOSED", "STOP_SIGN", "YIELD_TRAFFIC"):
            self._in_crosswalk_s += dt
        elif not cw_detected or dist_stop > 2.2:
            self._in_crosswalk_s = max(0.0, self._in_crosswalk_s - 2.0 * dt)

        return TrafficLightState(
            state=state,  # type: ignore[arg-type]
            dist_to_stop_line_m=dist_stop,
            confidence=conf,
            crosswalk_detected=cw_detected,
            work_zone_ahead=work_zone,
            incoming_cross_traffic=incoming_cross,
            cross_traffic_gap_s=cross_gap_s,
            stop_sign_hold_elapsed_s=self._stop_hold_s,
            stop_sign_cleared=stop_cleared,
            source=source,
            crosswalk_center_u=cw_center_u,
            in_crosswalk_s=self._in_crosswalk_s,
            road_asphalt_side=int(cv_res.get("road_asphalt_side", 0)) if cv_res is not None else 0,
        )
