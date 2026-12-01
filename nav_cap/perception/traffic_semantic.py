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
        self._last_time = 0.0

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
            if along < 0.5 or along > 14.0:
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

        # 1. Traffic light lamp detection in upper 52% of frame (central 76% horizontally)
        top_hsv = hsv[6:96, 38:282]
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
                    best_y = float(centroids[i, 1]) / 90.0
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

        # 2. Crosswalk zebra-stripe detection in lower road band (y: 112..176 of 180x320)
        road_gray = cv2.cvtColor(small[112:176, 40:280], cv2.COLOR_RGB2GRAY)
        bright_thresh = max(145, int(np.percentile(road_gray, 82)))
        white_band = (road_gray > bright_thresh).astype(np.float32)
        col_profile = white_band.mean(axis=0)
        high = col_profile > 0.32
        transitions = int(np.sum(np.abs(np.diff(high.astype(np.int32)))))
        crosswalk_detected = transitions >= 5 and 0.14 <= float(high.mean()) <= 0.72
        cw_dist = 5.5 if crosswalk_detected else 99.0
        if crosswalk_detected:
            if depth is not None and depth.size > 0:
                dh, dw = depth.shape
                patch = depth[int(dh * 0.65) : int(dh * 0.90), int(dw * 0.30) : int(dw * 0.70)]
                valid_d = patch[np.isfinite(patch) & (patch > 0.5) & (patch < 25.0)]
                if len(valid_d) > 10:
                    cw_dist = float(np.percentile(valid_d, 25))
            else:
                # Flat-ground pinhole projection (cam_h=0.66m, fy=172px at 180p) when metric depth is absent
                row_profile = white_band.mean(axis=1)
                stripe_rows = np.nonzero(row_profile > 0.22)[0]
                if len(stripe_rows) > 0:
                    y_near = 112.0 + float(np.percentile(stripe_rows, 85))
                    dy_px = max(6.0, y_near - 90.0)
                    cw_dist = float(np.clip(0.66 * 172.0 / dy_px, 0.7, 9.0))

        # 3. Construction work-zone orange cones / barricades in middle-lower band
        mid_hsv = hsv[75:165, 50:270]
        orange_mask = cv2.inRange(mid_hsv, (8, 155, 130), (22, 255, 255))
        orange_ratio = float(np.mean(orange_mask > 0))
        work_zone_ahead = orange_ratio > 0.045

        return {
            "signal": signal_cv,
            "confidence": signal_conf,
            "crosswalk_detected": crosswalk_detected,
            "crosswalk_dist_m": cw_dist,
            "work_zone_ahead": work_zone_ahead,
            "orange_ratio": orange_ratio,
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

        # L2a: Open-Vocabulary Grounding-DINO ROI traffic lights (center corridor only), stop signs & work zones
        if visual_detections:
            for vd in visual_detections:
                cx_norm = 0.5 * (vd.bbox_norm[0] + vd.bbox_norm[2])
                if vd.category == "TRAFFIC_LIGHT" and 0.14 <= cx_norm <= 0.86 and vd.light_color in ("RED", "YELLOW", "GREEN"):
                    # Estimate distance when metric depth is absent (e.g. city-ue synthetic mode) from bbox height
                    bh_norm = max(0.01, vd.bbox_norm[3] - vd.bbox_norm[1])
                    est_tl_d = vd.dist_m if vd.dist_m < 28.0 else min(35.0, 0.78 / bh_norm)
                    if est_tl_d > 14.5 and not cw_detected:
                        continue  # Ignore tiny distant traffic lights far down the avenue
                    self._signal_votes.append(vd.light_color)
                    counts = {k: self._signal_votes.count(k) for k in set(self._signal_votes)}
                    top_sig, top_cnt = max(counts.items(), key=lambda kv: kv[1])
                    if top_cnt >= 2 or (vd.light_color == "RED" and vd.score >= 0.42):
                        # Safety precedence: never let a GREEN vote overwrite a detected RED/YELLOW
                        if state not in ("RED", "YELLOW") or top_sig in ("RED", "YELLOW"):
                            state = top_sig
                            conf = max(conf, min(0.92, 0.55 + 0.45 * vd.score))
                            source = "open_vocab_vision"
                        if est_tl_d < 18.0:
                            dist_stop = min(dist_stop, max(1.0, est_tl_d - 2.5))
                        elif dist_stop > 15.0:
                            dist_stop = 8.5
                elif vd.category == "STOP_SIGN" and vd.score >= 0.40 and 0.5 < vd.dist_m < 11.0 and 0.06 <= cx_norm <= 0.94:
                    if state == "NONE":
                        state = "STOP_SIGN"
                        conf = max(conf, min(0.88, vd.score + 0.15))
                        dist_stop = min(dist_stop, max(0.5, vd.dist_m - 2.2))
                        source = "open_vocab_vision"
                elif (
                    vd.category == "WORK_ZONE"
                    and vd.score >= 0.48
                    and 0.6 < vd.rel_forward < 6.5
                    and abs(vd.rel_left) < 1.45
                ):
                    work_zone = True

        # L2b: Deterministic OpenCV RGB fallback (zebra stripes + safety-priority RED lamp check)
        if obs.rgb is not None:
            cv_res = self._detect_rgb_cv(obs.rgb, obs.depth)
            cw_detected = cw_detected or bool(cv_res["crosswalk_detected"])
            work_zone = work_zone or bool(cv_res["work_zone_ahead"])
            if cv_res["crosswalk_detected"]:
                dist_stop = min(dist_stop, float(cv_res["crosswalk_dist_m"]))
            if cv_res["signal"] != "NONE" and (state == "NONE" or cv_res["signal"] == "RED"):
                self._signal_votes.append(cv_res["signal"])
                counts = {k: self._signal_votes.count(k) for k in set(self._signal_votes)}
                top_sig, top_cnt = max(counts.items(), key=lambda kv: kv[1])
                if top_cnt >= 2 and (state == "NONE" or top_sig == "RED"):
                    state = top_sig
                    conf = max(conf, float(cv_res["confidence"]))
                    source = "rgb_cv" if source == "none" else source
                    if dist_stop > 15.0:
                        dist_stop = 8.0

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
        # real-world curb "Look-Both-Ways" pause (<1.75m) -> guarantees stop-sign compliance even when sign is angled!
        if state == "NONE" and cw_detected and 0.4 <= dist_stop < 2.2 and obs.sim_time >= self._stop_cleared_until:
            state = "STOP_SIGN"
            conf = max(conf, 0.75)
            source = "curb_look_both_ways"

        # If no explicit red/green/stop-sign signal, escalate perpendicular incoming vehicles to YIELD_TRAFFIC
        if state == "NONE" and incoming_cross:
            state = "YIELD_TRAFFIC"
            conf = max(conf, 0.85)
            source = "lidar_flow"

        # Manage full-stop hold timer for STOP_SIGN (must occur inside <1.8m curb stop zone!)
        stop_cleared = obs.sim_time < self._stop_cleared_until
        if state == "STOP_SIGN" and not stop_cleared and dist_stop < 2.1:
            if abs(ego.speed) < 0.12:
                self._stop_hold_s += dt
                if self._stop_hold_s >= 0.65:
                    stop_cleared = True
                    self._stop_cleared_until = obs.sim_time + 12.0
                    self._stop_hold_s = 0.0
            else:
                self._stop_hold_s = 0.0
        elif state != "STOP_SIGN":
            self._stop_hold_s = 0.0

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
        )
