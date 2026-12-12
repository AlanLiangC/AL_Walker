"""Unit and integration tests for AL_Walker nav_cap pure-sensor CoaP stack."""
from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
import unittest

import numpy as np

from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter
from nav_cap.field.streamline_controller import StreamlineController
from nav_cap.harness.api_primitives import SkillApiContext
from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent, load_config
from nav_cap.harness.safety_shield import SafetyShield
from nav_cap.harness.sandbox import AstSandbox, SandboxError
from nav_cap.perception.local_manifold import build_corner_safe_manifold
from nav_cap.perception.local_surface import _ground_risk_map, _project_surface, _surface_costs
from nav_cap.perception.online_semantic_map import SEM_CROSSWALK, SEM_ROAD, SEM_WALKABLE
from nav_cap.perception.open_vocab_vision import _classify_traffic_light_roi, _is_amber_housing
from nav_cap.perception.pipeline import PerceptionPipeline
from nav_cap.perception.traffic_semantic import TrafficSemanticSkill
from nav_cap.skills.registry import SkillRegistry
from nav_cap.types import ActionCommand, EgoState, FieldParams, RawSensorBundle, TrackedAgent, VisualDetection
from services.eden.photo_packet import pack_frame, unpack_frame


def _make_synthetic_bundle(
    *,
    sim_time: float = 0.5,
    x: float = 0.0,
    z: float = 0.0,
    lidar_front_m: float = 12.0,
    gps_valid: bool = True,
    rgb: np.ndarray | None = None,
) -> RawSensorBundle:
    route = np.array([[0.0, 0.0], [0.0, -10.0], [10.0, -10.0]], dtype=np.float32)
    rays = 181
    fov = math.radians(240.0)
    ranges = np.full(rays, 20.0, dtype=np.float32)
    # Put obstacle straight ahead at angle=0 (center ray)
    center = rays // 2
    ranges[center - 3 : center + 4] = lidar_front_m
    return RawSensorBundle(
        sim_time=sim_time,
        step_dt=0.05,
        robot_id="go2",
        episode_id="test-unit",
        route=route,
        checkpoints=np.zeros((0, 2), dtype=np.float32),
        next_checkpoint=0,
        lidar_valid=True,
        lidar_ranges=ranges,
        lidar_angle_min=-fov * 0.5,
        lidar_angle_step=fov / (rays - 1),
        lidar_max_range=35.0,
        lidar_sample_time=sim_time,
        imu_valid=True,
        imu_ang_vel=np.array([0.0, 0.0, 0.0], dtype=np.float32),
        imu_spec_force=np.array([0.0, 9.81, 0.0], dtype=np.float32),
        imu_sample_time=sim_time,
        gps_valid=gps_valid,
        gps_pos=np.array([x, 0.0, z], dtype=np.float32),
        gps_sample_time=sim_time,
        rgb=rgb,
    )


class TestNavCapCore(unittest.TestCase):
    def test_signal_classifier_uses_lit_lens_in_amber_housing(self) -> None:
        rgb = np.full((30, 20, 3), (176, 129, 44), dtype=np.uint8)
        box = (0, 0, 20, 30)
        for lens, color in (((235, 40, 24), "RED"), ((44, 218, 72), "GREEN")):
            with self.subTest(color=color):
                rgb[10:16, 6:12] = lens
                self.assertEqual(_classify_traffic_light_roi(rgb, *box), "YELLOW")
                self.assertEqual(_classify_traffic_light_roi(rgb, *box, require_bright_amber=True), color)
        rgb[10:16, 6:12] = (23, 24, 22)
        self.assertEqual(_classify_traffic_light_roi(rgb, *box, require_bright_amber=True), "UNKNOWN")
        rgb[:] = (23, 24, 22)
        rgb[10:16, 6:12] = (248, 178, 31)
        self.assertEqual(_classify_traffic_light_roi(rgb, *box, require_bright_amber=True), "YELLOW")

    def test_amber_housing_matches_only_the_neighboring_lens_on_same_fixture(self) -> None:
        housing = VisualDetection(
            label="traffic light", category="TRAFFIC_LIGHT", score=0.55, bbox_norm=(0.125, 0.0, 0.179, 0.09),
            dist_m=4.10, rel_forward=3.52, rel_left=2.12, wx=0.0, wz=0.0, light_color="YELLOW",
        )
        lens = replace(housing, bbox_norm=(0.178, 0.001, 0.211, 0.124), light_color="RED", rel_left=1.94)
        self.assertTrue(_is_amber_housing(housing, lens))
        self.assertFalse(_is_amber_housing(housing, replace(lens, rel_forward=5.0)))
        self.assertFalse(_is_amber_housing(housing, replace(lens, bbox_norm=(0.4, 0.001, 0.43, 0.124))))

    def test_rgbd_surface_cost_preserves_walkable_side_and_marked_crossing(self) -> None:
        depth = np.full((72, 128), 2.0, dtype=np.float32)
        labels = np.full(depth.shape, SEM_ROAD, dtype=np.uint8)
        labels[:, 80:] = SEM_WALKABLE
        hazard, left, center, right = _surface_costs(*_project_surface(labels, depth, 86.0))
        self.assertEqual(hazard, 1.0)
        self.assertGreater(min(left, center), right + 1.0)
        labels[:, 48:80] = SEM_CROSSWALK
        projected = _project_surface(labels, depth, 86.0)
        hazard, _, center, _ = _surface_costs(*projected)
        self.assertEqual(hazard, 0.0)
        self.assertEqual(center, 1.0)
        ego = EgoState(x=3.0, z=2.0, y=0.0, yaw=math.pi / 2, speed=0.0, yaw_rate=0.0)
        ground_map = _ground_risk_map(*projected, ego)
        risk = ground_map.sample(np.array([5.25, 5.25, 5.25]), np.array([1.2, 2.0, 2.8]))
        self.assertGreater(risk[0], 0.8)
        np.testing.assert_array_equal(risk[1:], [0.0, 0.0])

    def test_corner_safe_manifold_does_not_overshoot(self) -> None:
        route = np.array([[0.0, 0.0], [0.0, -10.0], [10.0, -10.0]], dtype=np.float32)
        m = build_corner_safe_manifold(route, fillet_radius=0.65, step_m=0.35)
        self.assertGreater(len(m), 30)
        # All points must stay inside convex hull [0, 10] x [-10, 0]
        self.assertGreaterEqual(float(np.min(m[:, 0])), -1e-4)
        self.assertLessEqual(float(np.max(m[:, 0])), 10.0 + 1e-4)
        self.assertGreaterEqual(float(np.min(m[:, 1])), -10.0 - 1e-4)
        self.assertLessEqual(float(np.max(m[:, 1])), 1e-4)
        # Curvature should spike around the 90-degree bend
        self.assertGreater(float(np.max(m[:, 7])), 0.25)

    def test_ast_sandbox_rejects_unsafe_code(self) -> None:
        sb = AstSandbox()
        bad_samples = [
            "import os\ndef apply_skill(api):\n    return False\n",
            "def apply_skill(api):\n    while True:\n        pass\n",
            "def apply_skill(api):\n    return eval('1+1')\n",
            "def apply_skill(api):\n    return api._world\n",
            "def wrong_name(api):\n    return True\n",
        ]
        for code in bad_samples:
            with self.assertRaises(SandboxError):
                sb.compile_skill(code)

    def test_seed_skills_all_compile_and_execute(self) -> None:
        reg = SkillRegistry(registry_path=Path("/tmp/test_nav_cap_registry_unit.json"))
        self.assertGreaterEqual(len(reg.ordered_skills()), 8)
        pipe = PerceptionPipeline()
        world = pipe.process(_make_synthetic_bundle(sim_time=0.0, gps_valid=False))
        ctx = SkillApiContext(world, FieldParams())
        for rec, fn in reg.ordered_skills():
            _, dt_ms, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "", f"Seed skill {rec.name} errored: {err}")
            self.assertLess(dt_ms, 8.0)

    def test_rgb_cv_red_light_detection(self) -> None:
        rgb = np.full((540, 960, 3), 60, dtype=np.uint8)
        # Paint a compact bright red traffic lamp in upper-middle region
        rgb[90:130, 460:500] = [250, 20, 20]
        pipe = PerceptionPipeline()
        # Two consecutive frames to satisfy temporal debounce
        w1 = pipe.process(_make_synthetic_bundle(sim_time=0.05, rgb=rgb))
        w2 = pipe.process(_make_synthetic_bundle(sim_time=0.10, rgb=rgb))
        self.assertEqual(w2.traffic.state, "RED")
        self.assertIn(w2.traffic.source, ("rgb_cv", "open_vocab_vision"))
        self.assertGreater(w2.traffic.confidence, 0.5)

    def test_stop_entrance_survives_lost_detection_and_downstream_red(self) -> None:
        bundle = _make_synthetic_bundle(sim_time=0.0)
        world = PerceptionPipeline().process(bundle)
        ego = replace(world.ego, x=0.0, z=0.0, yaw=0.0, speed=0.0)
        sign = VisualDetection("stop sign", "STOP_SIGN", 0.8, (.1, .2, .14, .3),
                               5.4, 5.4, -1.0, 1.0, -5.4)
        distant_red = VisualDetection("traffic light", "TRAFFIC_LIGHT", 0.8, (.5, .1, .54, .2),
                                      13.4, 13.4, 0.0, 0.0, -13.4, light_color="RED")
        skill = TrafficSemanticSkill()
        for i in range(12):
            state = skill.update(ego, world.road, [], replace(bundle, sim_time=i * .05),
                                 visual_detections=[sign, distant_red])
            self.assertEqual(state.state, "STOP_SIGN")
            self.assertAlmostEqual(state.dist_to_stop_line_m, 6.15)
            self.assertFalse(state.stop_sign_cleared)

        for i in range(12, 26):
            state = skill.update(replace(ego, z=-5.1), world.road, [],
                                 replace(bundle, sim_time=i * .05))
        self.assertAlmostEqual(state.dist_to_stop_line_m, 1.05)
        self.assertTrue(state.stop_sign_cleared)

    def test_preceding_red_takes_priority_over_overlapping_stop_label(self) -> None:
        bundle = _make_synthetic_bundle(sim_time=0.0)
        world = PerceptionPipeline().process(bundle)
        ego = replace(world.ego, x=0.0, z=0.0, yaw=0.0)
        sign = VisualDetection("stop sign", "STOP_SIGN", 0.8, (.1, .2, .14, .3),
                               8.0, 8.0, -1.0, 1.0, -8.0)
        red = replace(sign, category="TRAFFIC_LIGHT", light_color="RED")
        downstream_sign = replace(sign, rel_forward=10.0, wz=-10.0)
        skill = TrafficSemanticSkill()
        traffic = skill.update(ego, world.road, [], bundle, visual_detections=[sign, red, downstream_sign])
        self.assertEqual(traffic.state, "RED")
        self.assertAlmostEqual(traffic.dist_to_stop_line_m, 3.5)
        traffic = skill.update(ego, world.road, [], replace(bundle, sim_time=.05),
                               visual_detections=[downstream_sign])
        self.assertEqual(traffic.state, "RED")
        self.assertEqual(traffic.source, "red_curb_latch")
        traffic = skill.update(ego, world.road, [], replace(bundle, sim_time=3.2),
                               visual_detections=[downstream_sign])
        self.assertEqual(traffic.state, "STOP_SIGN")
        self.assertAlmostEqual(traffic.dist_to_stop_line_m, 10.75)

    def test_confirmed_red_brakes_at_nearby_paint_with_distant_signal_head(self) -> None:
        rgb = np.full((180, 320, 3), 70, dtype=np.uint8)
        for row in (113, 127, 141, 155, 169):
            rgb[row:row + 3, 90:230] = 220
        bundle = replace(_make_synthetic_bundle(rgb=rgb), depth=np.full((180, 320), 1.8, dtype=np.float32))
        world = PerceptionPipeline({"open_vocab_vision": {"enabled": False}}).process(bundle)
        ego = replace(world.ego, yaw=0.0)
        red = VisualDetection("traffic light", "TRAFFIC_LIGHT", 0.8, (.5, .1, .54, .2),
                              10.0, 10.0, 0.0, 0.0, -10.0, light_color="RED")
        state = TrafficSemanticSkill().update(ego, world.road, [], bundle, visual_detections=[red])
        self.assertEqual(state.state, "RED")
        self.assertAlmostEqual(state.dist_to_stop_line_m, 1.8, places=5)

    def test_red_associated_with_same_near_crosswalk_overrides_stop_detection(self) -> None:
        rgb = np.full((180, 320, 3), 70, dtype=np.uint8)
        for row in (113, 127, 141, 155, 169):
            rgb[row:row + 3, 90:230] = 220
        bundle = replace(_make_synthetic_bundle(rgb=rgb), depth=np.full((180, 320), 1.45, dtype=np.float32))
        world = PerceptionPipeline({"open_vocab_vision": {"enabled": False}}).process(bundle)
        ego = replace(world.ego, x=0.0, z=0.0, yaw=0.0)
        stop = VisualDetection("stop sign", "STOP_SIGN", 0.8, (.1, .2, .14, .3), 1.7, 1.7, 1.2, -1.2, -1.7)
        red = VisualDetection("traffic light", "TRAFFIC_LIGHT", 0.8, (.5, .1, .54, .2),
                              8.5, 8.5, -2.2, 2.2, -8.5, light_color="RED")
        skill = TrafficSemanticSkill({"associate_nearby_signal_with_paint": True})
        traffic = skill.update(ego, world.road, [], bundle, visual_detections=[stop, red])
        self.assertEqual(traffic.state, "RED")
        self.assertAlmostEqual(traffic.dist_to_stop_line_m, 1.70, places=4)
        traffic = skill.update(ego, world.road, [], replace(bundle, sim_time=bundle.sim_time + .05),
                               visual_detections=[stop])
        self.assertEqual(traffic.source, "red_curb_latch")

    def test_crosswalk_uses_pedestrian_signal_below_motor_signal(self) -> None:
        rgb = np.full((180, 320, 3), 70, dtype=np.uint8)
        for row in (113, 127, 141, 155, 169):
            rgb[row:row + 3, 90:230] = 220
        bundle = replace(_make_synthetic_bundle(rgb=rgb), depth=np.full((180, 320), 2.40, dtype=np.float32))
        world = PerceptionPipeline({"open_vocab_vision": {"enabled": False}}).process(bundle)
        overhead = VisualDetection("traffic light", "TRAFFIC_LIGHT", 0.68, (.345, .063, .372, .142),
                                   9.1, 8.85, 2.27, -2.27, -8.85, light_color="RED")
        lower = VisualDetection("traffic light", "TRAFFIC_LIGHT", 0.57, (.377, .329, .397, .381),
                                11.5, 11.3, 2.33, -2.33, -11.3, light_color="GREEN")
        for lights, expected in (([overhead, lower], "GREEN"), ([overhead], "RED"),
                                 ([overhead, replace(lower, light_color="RED")], "RED"),
                                 ([overhead, replace(lower, rel_left=-2.33)], "RED")):
            with self.subTest(lights=lights):
                skill = TrafficSemanticSkill({"prefer_pedestrian_signal": True})
                skill.update(world.ego, world.road, [], bundle, visual_detections=lights)
                traffic = skill.update(world.ego, world.road, [], replace(bundle, sim_time=bundle.sim_time + 0.1),
                                       visual_detections=lights)
                self.assertEqual(traffic.state, expected)
                if len(lights) == 2 and lights[1].rel_left > 0.0:
                    self.assertAlmostEqual(traffic.dist_to_stop_line_m, 2.65, places=4)

    def test_stop_sign_beyond_confirmed_crosswalk_yields_at_nearer_entrance(self) -> None:
        world = PerceptionPipeline({"open_vocab_vision": {"enabled": False}}).process(_make_synthetic_bundle())
        ego = replace(world.ego, x=0.0, z=0.0, yaw=0.0)
        sign = VisualDetection("stop sign", "STOP_SIGN", 0.8, (.7, .2, .74, .3),
                               7.2, 7.2, 2.1, -2.1, -7.2)
        skill = TrafficSemanticSkill()
        stop = skill._observe_stop_approach(ego, 1.0, [sign], 1.2, [])
        self.assertAlmostEqual(stop.distance(ego), 7.95)
        stop = skill._observe_stop_approach(ego, 1.1, [sign], 1.2, [], painted_entrance=4.2)
        self.assertAlmostEqual(stop.distance(ego), 7.95)
        stop = skill._observe_stop_approach(ego, 1.2, [sign], 1.2, [], painted_entrance=1.2)
        self.assertAlmostEqual(stop.distance(ego), 1.4)
        skill.reset()
        stop = skill._observe_stop_approach(ego, 1.3, [sign], 2.5, [], painted_entrance=0.5)
        self.assertAlmostEqual(stop.distance(ego), 1.85)

    def test_stalled_robot_realigns_toward_route_behind_open_forward_gap(self) -> None:
        bundle = _make_synthetic_bundle()
        world = PerceptionPipeline().process(bundle)
        world.ego = replace(world.ego, x=0.0, z=0.0, yaw=math.pi - 0.15, speed=0.0,
                            stuck_duration_s=6.0, net_progress_4s_m=0.0)
        world.road = replace(world.road, active_seg_end_x=0.0, active_seg_end_z=-10.0,
                             best_gap_left_rad=0.0, best_gap_depth_m=9.0, long_clear_center_m=9.0)
        planner = StreamlineController({"stalled_route_realign": True})
        act, _ = planner.compute_action(world, FieldParams(mode_tag="ANTI_FREEZE_RECOVERY"))
        self.assertEqual(act.throttle, 0.0)
        self.assertLess(act.turn, -0.08)
        self.assertFalse(act.brake)

        world.agents = [TrackedAgent(
            track_id=1, x=2.9, z=0.0, vx=0.0, vz=0.5, speed=0.5, radius=0.32,
            rel_forward=0.0, rel_left=2.9, dist_m=2.9, surface_dist_m=2.12, ttc_s=99.0,
            agent_type="PED", is_oncoming=False, is_crossing=True,
        )]
        guarded = StreamlineController({"stalled_route_realign": True, "route_realign_actor_clearance_m": 3.6})
        guarded.compute_action(world, FieldParams(mode_tag="ANTI_FREEZE_RECOVERY"))
        self.assertEqual(guarded.lattice._route_realign_sign, 0.0)

    def test_painted_entrance_persists_when_close_stripes_leave_view(self) -> None:
        bundle = _make_synthetic_bundle()
        ego = replace(PerceptionPipeline().process(bundle).ego, x=0.0, z=0.0, yaw=0.0)
        skill = TrafficSemanticSkill({"track_painted_entrance": True})
        self.assertIsNone(skill._observe_painted_entrance(ego, 1.0, 3.0, 0.0))
        self.assertAlmostEqual(skill._observe_painted_entrance(replace(ego, z=-0.2), 1.2, 2.8, 0.0), 2.8)
        near = replace(ego, z=-2.6)
        self.assertAlmostEqual(skill._observe_painted_entrance(near, 3.6, 1.7, 0.0), 0.4)
        self.assertAlmostEqual(skill._observe_painted_entrance(near, 3.8, None, 0.0), 0.4)
        self.assertIsNone(skill._observe_painted_entrance(replace(near, yaw=math.pi / 2), 4.0, None, 0.0))

    def test_default_policy_follows_public_landmarks_for_coarse_guidance(self) -> None:
        bundle = replace(_make_synthetic_bundle(), guidance_level="coarse", corridor_width_m=6.5,
                         macro_waypoints=np.array([[0.0, 0.0], [2.0, -6.0], [10.0, -10.0]], dtype=np.float32))
        pipeline = PerceptionPipeline(load_config())
        world = pipeline.process(bundle)
        self.assertEqual((world.road.active_seg_end_x, world.road.active_seg_end_z), (2.0, -6.0))
        pipeline.reset()
        world = pipeline.process(replace(bundle, guidance_level="precise"))
        self.assertEqual((world.road.active_seg_end_x, world.road.active_seg_end_z), (0.0, -10.0))

    def test_rgbd_packet_roundtrip(self) -> None:
        depth = np.array([.42, 2.5, 7.25, 300], dtype="<f4")
        sensors = {"width": 2, "height": 2, "sampleTick": 5, "lidar": {"ranges": [2.5, 4.0]}}
        packet = pack_frame(b"color-image", "image/jpeg", sensors, depth.tobytes())
        image, image_type, decoded, depth_buffer = unpack_frame(packet)
        self.assertEqual((image, image_type, decoded), (b"color-image", "image/jpeg", sensors))
        np.testing.assert_array_equal(np.frombuffer(depth_buffer, dtype="<f4"), depth)
        with self.assertRaises(ValueError):
            unpack_frame(packet[:-1])

    def test_stationary_flank_recovery_keeps_ttc_brake_and_turns_into_clear_space(self) -> None:
        world = PerceptionPipeline({"open_vocab_vision": {"enabled": False}}).process(_make_synthetic_bundle())
        world.ego = replace(world.ego, speed=0.0, stuck_duration_s=5.0)
        world.road = replace(world.road, front_right_clear_m=3.0, long_clear_right_m=4.0, veh_lane_side=0.0)
        world.traffic = replace(world.traffic, state="NONE", dist_to_stop_line_m=99.0)
        world.raw_lidar_valid = True
        world.raw_lidar_ranges = np.full(361, 35.0, dtype=np.float32)
        world.agents = [TrackedAgent(
            track_id=13, x=-1.12, z=-0.45, vx=0.0, vz=0.0, speed=0.0, radius=0.32,
            rel_forward=0.45, rel_left=1.12, dist_m=1.21, surface_dist_m=0.43, ttc_s=99.0,
            agent_type="PED", is_oncoming=False, is_crossing=False, visual_confirmed=True,
        )]
        action = ActionCommand(throttle=0.2, turn=0.0, brake=False)
        safe = SafetyShield().filter(action, world)
        self.assertTrue(safe.brake)
        self.assertEqual(safe.throttle, 0.0)
        self.assertGreater(safe.turn, 0.0)
        world.road = replace(world.road, veh_lane_side=-1.0)
        safe = SafetyShield().filter(action, world)
        self.assertTrue(safe.brake)
        self.assertEqual(safe.turn, 0.0)

    def test_safety_shield_hard_lidar_brake(self) -> None:
        pipe = PerceptionPipeline()
        world = pipe.process(_make_synthetic_bundle(sim_time=0.1, lidar_front_m=0.35))
        shield = SafetyShield()
        out = shield.filter(ActionCommand(throttle=0.8, turn=0.0, brake=False), world)
        self.assertTrue(out.brake)
        self.assertEqual(out.throttle, 0.0)
        self.assertTrue(out.shield_triggered)
        self.assertIn("HARD_LIDAR_STOP", out.shield_reason)

    def test_vector_field_streamline_avoids_head_on_deadlock(self) -> None:
        pipe = PerceptionPipeline()
        world = pipe.process(_make_synthetic_bundle(sim_time=0.1, lidar_front_m=2.0))
        ctrl = StreamlineController()
        act, pts = ctrl.compute_action(world, FieldParams())
        self.assertGreaterEqual(len(pts), 2)
        self.assertTrue(np.isfinite(act.throttle) and np.isfinite(act.turn))

    def test_adapter_live_worker_zero_gt_smoke(self) -> None:
        agent = CodeOnlyPolicyAgent(mode="code-only")
        with CityNavPhysicalAdapter(episode="boulevard-01-s01", robot="go2", ticks=2) as env:
            obs, info = env.reset(seed=1729)
            self.assertTrue(len(obs.route) >= 2)
            # Ensure cold-start (sensors initially available=False in outdoor) runs cleanly
            for _ in range(15):
                act = agent.act(obs)
                obs, _, term, trunc, info = env.step(act.throttle, act.turn, act.brake)
                if term or trunc:
                    break
            tele = agent.telemetry(include_arrows=True)
            self.assertIn("ego", tele)
            self.assertIn("policy", tele)
            self.assertEqual(tele["vlm"]["vlm_calls"], 0)
            self.assertLess(tele["step_ms"], 35.0)

    def test_track_abc_fair_evaluation_protocol(self):
        from nav_baselines.classic import route_target
        from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter
        from nav_cap.harness.policy_engine import load_config
        from nav_cap.perception.pipeline import PerceptionPipeline

        for trk, exp_gl, expect_pub_map in (
            ("track-a", "waypoint-only", False),
            ("track-b", "coarse", True),
            ("track-c", "precise", False),
        ):
            with CityNavPhysicalAdapter(
                episode="boulevard-07-e03",
                robot="go2",
                endpoint=None,
                ticks=2,
                eval_track=trk,
            ) as env:
                obs, _ = env.reset(seed=0)
                self.assertEqual(obs.eval_track, trk)
                self.assertEqual(obs.guidance_level, exp_gl)
                self.assertGreaterEqual(len(obs.macro_waypoints), 2)
                if expect_pub_map:
                    self.assertIsNotNone(obs.public_map_rgb)
                    self.assertEqual(obs.public_map_rgb.shape, (256, 256, 3))
                else:
                    self.assertIsNone(obs.public_map_rgb)

                params = load_config()
                params["open_vocab_vision"] = {"enabled": False}
                params["rare_vlm"] = {"enabled": False}
                pipe = PerceptionPipeline(params)
                pipe.reset()
                world = pipe.process(obs)
                self.assertEqual(world.road.eval_track, trk)
                tgt = route_target(world, lookahead=3.0, max_macro_horizon=8.0)
                self.assertEqual(len(tgt), 2)
                self.assertGreater(math.hypot(tgt[0], tgt[1]), 0.5)

    def test_long_horizon_taboo_and_legal_stochasticity(self):
        from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter
        from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent

        agent = CodeOnlyPolicyAgent(mode="code-only")
        agent.perception.vision_skill.enabled = False
        # Verify all 24 v16 skills loaded and compiled cleanly in AST sandbox
        self.assertGreaterEqual(len(agent.registry.ordered_skills()), 24)
        names = {r.name for r, _ in agent.registry.ordered_skills()}
        for required in (
            "NaturalLegalExplorationSkill",
            "SidewalkBoundaryMarginSkill",
            "LongHorizonGapForesightSkill",
            "AntiOscillationBreakoutSkill",
        ):
            self.assertIn(required, names)

        # Verify long-horizon gap scanner, oscillation telemetry & taboo memory on real episode
        agent.reset()
        with CityNavPhysicalAdapter(
            episode="boulevard-07-e03", robot="go2", endpoint=None, ticks=2, eval_track="track-a"
        ) as env:
            obs, _ = env.reset(seed=0)
            for _ in range(15):
                act = agent.act(obs, blocking_vlm=False)
                obs, _, term, trunc, _ = env.step(act.throttle, act.turn, act.brake)
                if term or trunc:
                    break
            w = agent._last_world
            self.assertIsNotNone(w)
            self.assertGreater(w.road.best_gap_depth_m, 1.0)
            self.assertGreaterEqual(w.ego.oscillation_score, 0.0)
            self.assertLessEqual(w.ego.oscillation_score, 1.0)
            # Test taboo anchor recording & decay
            agent.perception.manifold_skill.record_taboo(w.ego.x, w.ego.z, w.sim_time, strength=1.2)
            pts = agent.perception.manifold_skill.active_taboo_points(w.sim_time + 1.0)
            self.assertEqual(len(pts), 1)
            self.assertGreater(pts[0][2], 0.8)

    def test_vlm_agent_json_parser_and_benchmark_metrics(self):
        from nav_baselines.vlm_agent import extract_json_object
        from nav_cap.eval.benchmark_metrics import (
            StandardEpisodeRecord,
            build_full_report,
            compute_method_metrics,
            render_latex_leaderboard,
            render_markdown_leaderboard,
        )

        # Verify thinking-model <think>...</think> stripping & fenced JSON extraction
        raw_think = (
            "<think>Sidewalk is blocked at M4; M2 is clear at 9m.</think>\n"
            "```json\n"
            '{"decision": "MARK", "mark_id": 2, "speed_mps": 0.9, "reason": "clear left gap"}\n'
            "```"
        )
        parsed = extract_json_object(raw_think)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["decision"], "MARK")
        self.assertEqual(parsed["mark_id"], 2)
        self.assertAlmostEqual(float(parsed["speed_mps"]), 0.9, places=3)

        # Verify 6-dimension benchmark metrics, bounded [0, 100] CNI, Markdown & LaTeX tables
        recs = [
            StandardEpisodeRecord(
                method="coap",
                episode_id="native-04-s01",
                backend="native",
                difficulty="medium",
                eval_track="track-a",
                safe_success=True,
                arrived_any=True,
                zero_critical=True,
                spl=0.92,
                progress=1.0,
                remaining_m=0.4,
                score=98.0,
                personal_space_ps=0.1,
                near_misses=0.0,
                mean_step_ms=12.4,
            ),
            StandardEpisodeRecord(
                method="coap",
                episode_id="boulevard-07-e03",
                backend="synthetic",
                difficulty="hard",
                eval_track="track-b",
                safe_success=False,
                arrived_any=False,
                zero_critical=False,
                has_collision=True,
                has_coll_ped=True,
                critical_violations=1,
                spl=0.0,
                progress=0.55,
                remaining_m=22.0,
                score=60.0,
                revisit_pct=12.0,
                mean_step_ms=14.1,
            ),
        ]
        m = compute_method_metrics(recs)
        self.assertEqual(m["n"], 2)
        self.assertGreaterEqual(m["CNI"], 0.0)
        self.assertLessEqual(m["CNI"], 100.0)
        self.assertAlmostEqual(m["SR_pct"], 50.0, places=1)
        self.assertAlmostEqual(m["CR_ped_pct"], 50.0, places=1)
        report = build_full_report({"coap": recs})
        md = render_markdown_leaderboard(report)
        tex = render_latex_leaderboard(report)
        self.assertIn("CityNav Composite Index", md)
        self.assertIn("`coap`", md)
        self.assertIn(r"\begin{table*}", tex)
        self.assertIn("coap &", tex)


if __name__ == "__main__":
    unittest.main()
