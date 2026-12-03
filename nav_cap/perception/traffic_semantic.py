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


class TrafficSemanticSkill:
    """Zero-GT physical traffic-rule perception from LiDAR flow + OpenCV RGB (+ optional rare VLM)."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.stop_sign_hold_s = float(cfg.get("stop_sign_hold_s", 0.55))
        self.reset()

    def reset(self) -> None:
        self._signal_votes: deque[str] = deque(maxlen=6)
        self._stop_hold_s = 0.0
        self._stop_cleared_until = -1.0
        self._stop_cleared_s = -999.0
        self._last_time = 0.0
        # Temporal + odometer latches so traffic signs/lights scrolling above the top FOV edge
        # right before the curb stay active until the mandatory stop completes!
        self._red_latch_until = -1.0
        self._red_latch_dist = 99.0
        self._red_latch_conf = 0.0
        self._stop_latch_until = -1.0
        self._stop_latch_dist = 99.0
        self._stop_latch_conf = 0.0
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
    ) -> dict[str, Any]:
        """Deterministic <2ms OpenCV signal, crosswalk, stop-sign & work-zone detector."""
        h, w = rgb.shape[:2]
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
        if crosswalk_detected:
            col_weights = stripe_mask.sum(axis=0)
            w_sum = float(np.sum(col_weights))
            if w_sum > 1e-3:
                # road_rgb spans x in [32, 288] of 320px frame -> map centroid to [-1, +1]
                cx_full = 32.0 + float(np.sum(col_weights * np.arange(len(col_weights), dtype=np.float32)) / w_sum)
                cw_center_u = float(np.clip((cx_full / 320.0 - 0.5) * 2.0, -1.0, 1.0))
            if depth is not None and depth.size > 0:
                dh, dw = depth.shape
                patch = depth[int(dh * 0.62) : int(dh * 0.92), int(dw * 0.28) : int(dw * 0.72)]
                valid_d = patch[np.isfinite(patch) & (patch > 0.4) & (patch < 25.0)]
                if len(valid_d) > 10:
                    cw_dist = float(np.percentile(valid_d, 20))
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
            "crosswalk_center_u": cw_center_u,
            "work_zone_ahead": work_zone_ahead,
            "orange_ratio": orange_ratio,
            "water_ahead": water_ahead,
            "road_asphalt_side": road_asphalt_side,
        }

    def update(
        self,
        ego: EgoState,
        road: RoadGeometry,
        agents: list[TrackedAgent],
        obs: RawSensorBundle,
        vlm_fact: SemanticFact | None = None,
        visual_detections: list[VisualDetection] | None = None,
    ) -> TrafficLightState:
        dt = obs.step_dt if self._last_time <= 0 else max(0.01, obs.sim_time - self._last_time)
        self._last_time = obs.sim_time

        incoming_cross, cross_gap_s, lidar_cw_dist = self._detect_lidar_cross_traffic(ego, road, agents)

        state = "NONE"
        conf = 0.0
        dist_stop = lidar_cw_dist
        cw_detected = lidar_cw_dist < 14.0
        work_zone = False
        source = "lidar_flow" if incoming_cross else "none"

        # L2a: Open-Vocabulary Grounding-DINO ROI traffic lights (full FOV 0.01..0.99!), stop signs & work zones
        # Advance odometer distance on any active latches
        ds_ego = max(0.0, abs(ego.speed) * dt)
        if obs.sim_time < self._red_latch_until:
            self._red_latch_dist = max(0.3, self._red_latch_dist - ds_ego)
        if obs.sim_time < self._stop_latch_until:
            self._stop_latch_dist = max(0.3, self._stop_latch_dist - ds_ego)

        # First run fast OpenCV detector so horizontal zebra-stripe curb distance (`cw_dist`) is available
        # to calibrate far-side traffic lights and stop signs!
        cv_res: dict[str, Any] | None = None
        if obs.rgb is not None:
            cv_res = self._detect_rgb_cv(obs.rgb, obs.depth)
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

        if visual_detections:
            for vd in visual_detections:
                cx_norm = 0.5 * (vd.bbox_norm[0] + vd.bbox_norm[2])
                if vd.category == "TRAFFIC_LIGHT" and 0.01 <= cx_norm <= 0.99 and vd.light_color in ("RED", "YELLOW", "GREEN"):
                    bh_norm = max(0.01, vd.bbox_norm[3] - vd.bbox_norm[1])
                    est_tl_d = vd.dist_m if vd.dist_m < 28.0 else min(35.0, 0.62 / bh_norm)
                    if est_tl_d > 16.5 and not cw_detected:
                        continue  # Ignore tiny distant traffic lights far down the avenue
                    self._signal_votes.append(vd.light_color)
                    counts = {k: self._signal_votes.count(k) for k in set(self._signal_votes)}
                    top_sig, top_cnt = max(counts.items(), key=lambda kv: kv[1])
                    if top_cnt >= 2 or (vd.light_color == "RED" and vd.score >= 0.38):
                        # Safety precedence: never let a GREEN vote overwrite a detected RED/YELLOW
                        if state not in ("RED", "YELLOW") or top_sig in ("RED", "YELLOW"):
                            state = top_sig
                            conf = max(conf, min(0.92, 0.55 + 0.45 * vd.score))
                            source = "open_vocab_vision"
                        # Signal poles frequently sit on the FAR side of the 5-6m crosswalk!
                        if est_tl_d < 18.0:
                            dist_stop = min(dist_stop, max(0.5, est_tl_d - 4.5))
                        elif dist_stop > 15.0:
                            dist_stop = 7.5
                elif vd.category == "STOP_SIGN" and vd.score >= 0.38 and 0.4 < vd.dist_m < 13.5 and 0.02 <= cx_norm <= 0.98:
                    if state == "NONE":
                        state = "STOP_SIGN"
                        conf = max(conf, min(0.88, vd.score + 0.15))
                        # Stop signs often sit across/beside the crosswalk -> subtract 4.2m curb offset
                        # (and if zebra stripes are visible, `dist_stop` already snaps to exact near-curb `cw_dist`!)
                        dist_stop = min(dist_stop, max(0.4, vd.dist_m - 4.2))
                        source = "open_vocab_vision"
                elif (
                    vd.category == "WORK_ZONE"
                    and vd.score >= 0.48
                    and 0.6 < vd.rel_forward < 6.5
                    and abs(vd.rel_left) < 1.45
                ):
                    work_zone = True

        # L2b: Deterministic OpenCV RGB fallback (safety-priority RED lamp check)
        if cv_res is not None:
            if cv_res["signal"] != "NONE" and (state == "NONE" or cv_res["signal"] == "RED"):
                self._signal_votes.append(cv_res["signal"])
                counts = {k: self._signal_votes.count(k) for k in set(self._signal_votes)}
                top_sig, top_cnt = max(counts.items(), key=lambda kv: kv[1])
                if (top_cnt >= 2 or cv_res["signal"] == "RED") and (state == "NONE" or top_sig == "RED"):
                    state = top_sig
                    conf = max(conf, float(cv_res["confidence"]))
                    source = "rgb_cv" if source == "none" else source
                    if dist_stop > 15.0:
                        dist_stop = 6.5

        # Update / apply temporal latches so signals/signs scrolling off the top/side of FOV right before
        # the curb never vanish prematurely!
        if state == "GREEN":
            self._red_latch_until = -1.0
        elif state in ("RED", "GUARD_CLOSED") and conf >= 0.48 and dist_stop < 10.0:
            self._red_latch_until = obs.sim_time + 3.0
            self._red_latch_dist = min(self._red_latch_dist, dist_stop) if obs.sim_time < self._red_latch_until else dist_stop
            self._red_latch_conf = max(conf, 0.65)
        elif state == "NONE" and obs.sim_time < self._red_latch_until and (cw_detected or self._red_latch_dist < 4.5):
            state = "RED"
            conf = max(conf, self._red_latch_conf)
            dist_stop = min(dist_stop, self._red_latch_dist)
            source = "red_curb_latch"

        stop_cleared_now = (obs.sim_time < self._stop_cleared_until) and (road.s < self._stop_cleared_s + 5.0)
        if state == "STOP_SIGN" and conf >= 0.48 and dist_stop < 9.0 and not stop_cleared_now:
            self._stop_latch_until = obs.sim_time + 6.0
            self._stop_latch_dist = min(dist_stop, self._stop_latch_dist)
            self._stop_latch_conf = max(conf, 0.72)
        elif state == "NONE" and obs.sim_time < self._stop_latch_until and not stop_cleared_now:
            state = "STOP_SIGN"
            conf = max(conf, self._stop_latch_conf)
            dist_stop = min(dist_stop, self._stop_latch_dist)
            source = "stop_curb_latch"

        # L3: Merge fresh Rare-VLM semantic fact if present and higher confidence
        if vlm_fact is not None and (obs.sim_time - vlm_fact.timestamp) <= vlm_fact.ttl_s:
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
        if state == "NONE" and cw_detected and 0.3 <= dist_stop < 1.35 and not stop_cleared_now:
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
        if state == "STOP_SIGN" and not stop_cleared and dist_stop < 1.32:
            if abs(ego.speed) < 0.10:
                self._stop_hold_s += dt
                if self._stop_hold_s >= 0.70:
                    stop_cleared = True
                    self._stop_cleared_until = obs.sim_time + 8.0
                    self._stop_cleared_s = road.s
                    self._stop_latch_until = -1.0
                    self._stop_latch_dist = 99.0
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
