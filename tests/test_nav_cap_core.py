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
from nav_cap.perception.local_manifold import LocalManifoldSkill, _street_corners, build_corner_safe_manifold
from nav_cap.perception.local_surface import _ground_risk_map, _project_surface, _surface_costs, fit_curb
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
    def test_blue_ground_support_needs_consistent_metric_depth(self) -> None:
        traffic = TrafficSemanticSkill()
        tint = np.full((180, 320, 3), (156, 166, 199), dtype=np.uint8)
        deep_blue = np.full_like(tint, (12, 79, 164))
        for fov in (74., 86., 92.):
            fy = 128 / math.tan(math.radians(fov) / 2)
            y = (np.arange(144)[:, None] + 0.5 - 72) / fy

            def plane(height, pitch=0.):
                return np.broadcast_to(height / np.maximum(y - pitch, .01), (144, 256)).copy()

            def water(d, rgb=tint):
                return traffic._detect_rgb_cv(rgb, d, fov)["water_ahead"]

            with self.subTest(fov=fov):
                self.assertFalse(water(plane(.66)))
                self.assertFalse(water(plane(.66, .02)))
                self.assertTrue(water(None))
                self.assertTrue(water(plane(.66), deep_blue))
                self.assertTrue(water(plane(.71)))
                missing = plane(.66)
                missing[113:119, :] = np.nan
                self.assertTrue(water(missing))
                edge = plane(.66)
                edge[120:124] *= .72
                self.assertTrue(water(edge))

    def test_diffuse_stop_plate_keeps_bright_lens_priority(self) -> None:
        from nav_cap.perception.open_vocab_vision import _diffuse_red_plate
        plate = np.full((40, 32, 3), (195, 184, 168), np.uint8)
        plate[4:36, 6:26] = (171, 67, 53)
        self.assertTrue(_diffuse_red_plate(plate))
        plate[10:14, 14:18] = (254, 15, 13)
        self.assertFalse(_diffuse_red_plate(plate))
        self.assertEqual(_classify_traffic_light_roi(plate, 0, 0, 32, 40, require_bright_amber=True), "RED")
        self.assertFalse(_diffuse_red_plate(plate[:5]))

    def test_amber_lens_requires_interior_emission(self) -> None:
        def lamp(image):
            return _classify_traffic_light_roi(image, 0, 0, 32, 48, require_bright_amber=True)

        ambient = np.full((48, 32, 3), 42, dtype=np.uint8)
        ambient[-4:, 9:20] = (244, 176, 31)
        self.assertEqual(lamp(ambient), "UNKNOWN")
        banner = np.full_like(ambient, (250, 175, 66))
        banner[:8, :] = (231, 56, 44)
        self.assertEqual(lamp(banner), "UNKNOWN")
        ambient[19:27, 12:20] = (254, 170, 21)
        self.assertEqual(lamp(ambient), "YELLOW")

    def test_orange_shade_and_red_fringe_are_not_a_stop_lens(self) -> None:
        rgb = np.full((32, 22, 3), 55, np.uint8)
        rgb[0:21, 4:18] = (179, 84, 25)
        rgb[20:27, 9:13] = (162, 26, 15)
        self.assertEqual(_classify_traffic_light_roi(rgb, 0, 0, 22, 32, require_bright_amber=True), "UNKNOWN")
        rgb[3:9, 8:14] = (246, 26, 12)
        self.assertEqual(_classify_traffic_light_roi(rgb, 0, 0, 22, 32, require_bright_amber=True), "RED")

    def test_pale_reflective_sign_and_vertical_red_lamp(self) -> None:
        image = np.full((24, 12, 3), 50, np.uint8)
        image[3:7, 4:10] = (201, 39, 49)
        image[7:17, 5:9] = (200, 184, 170)

        def color():
            return _classify_traffic_light_roi(image, 0, 0, 12, 24, require_bright_amber=True)

        self.assertEqual(color(), "UNKNOWN")
        image[3:7, 4:10] = (250, 19, 23)
        self.assertEqual(color(), "RED")
        image[3:7, 4:10] = (201, 39, 49)
        image[7:17, 5:9] = 50
        self.assertEqual(color(), "RED")

    def test_signal_lens_position_and_contrast_in_snow(self) -> None:
        def lamp(color, top):
            rgb = np.full((48, 24, 3), 67, np.uint8)
            rgb[top:top + 8, 8:16] = color
            return _classify_traffic_light_roi(rgb, 0, 0, 24, 48, require_bright_amber=True)

        self.assertEqual(lamp((209, 142, 146), 5), "RED")
        self.assertEqual(lamp((209, 142, 146), 36), "UNKNOWN")
        self.assertEqual(lamp((150, 204, 159), 36), "GREEN")
        self.assertEqual(lamp((207, 248, 18), 36), "GREEN")
        self.assertEqual(lamp((250, 174, 40), 36), "UNKNOWN")

    def test_amber_cv_requires_dark_chambers_and_plausible_diameter(self) -> None:
        detector = TrafficSemanticSkill()
        rgb = np.full((180, 320, 3), 54, np.uint8)
        rgb[40:48, 150:158] = (255, 175, 12)
        depth = np.full(rgb.shape[:2], 6., np.float32)
        self.assertEqual(detector._detect_rgb_cv(rgb, depth)["signal"], "YELLOW")
        self.assertEqual(detector._detect_rgb_cv(rgb, depth * 4)["signal"], "NONE")
        rgb[48:56, 150:158] = 201
        self.assertEqual(detector._detect_rgb_cv(rgb, depth)["signal"], "NONE")

    def test_approach_never_clears_an_existing_hold(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("CrosswalkRuleSkill").source_code)
        for state in ("RED", "YELLOW", "STOP_SIGN"):
            world.traffic = replace(world.traffic, state=state, confidence=.95, dist_to_stop_line_m=6.,
                                    stop_sign_cleared=False)
            for held in (False, True):
                ctx = SkillApiContext(world, FieldParams(full_stop_hold=held))
                active, _, err = reg.sandbox.run_skill(fn, ctx)
                self.assertTrue(active, err)
                self.assertEqual(ctx.result().full_stop_hold, held)

    def test_cross_traffic_gap_does_not_release_a_pedestrian_yield(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.traffic = replace(world.traffic, state="YIELD_TRAFFIC", dist_to_stop_line_m=5.,
                                cross_traffic_gap_s=9.)
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("CrosswalkRuleSkill").source_code)
        for prior in (False, True):
            ctx = SkillApiContext(world, FieldParams(yield_wait=prior))
            active, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertTrue(active, err)
            self.assertEqual(ctx.result().yield_wait, prior)

    def test_mutual_standstill_turn_is_braked_bounded_and_interruptible(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, speed=0., yaw=0., stuck_duration_s=7., net_progress_4s_m=0.)
        world.road = replace(world.road, long_clear_left_m=3., veh_lane_side=0)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        ped = TrackedAgent(track_id=8, x=.63, z=-.49, vx=0., vz=0., speed=0., radius=.32,
                           rel_forward=.49, rel_left=-.63, dist_m=.80, surface_dist_m=.02, ttc_s=0.,
                           agent_type="PED", is_oncoming=False, is_crossing=False, visual_confirmed=True)
        world.agents = [ped]
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("SmartSafeRecoverySkill").source_code)

        def request(**kwargs):
            ctx = SkillApiContext(world, FieldParams(yield_wait=True, **kwargs))
            _, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            return ctx.result()

        ctrl = StreamlineController()
        params = request()
        self.assertEqual(params.mode_tag, "FLANK_YIELD_TURN")
        self.assertTrue(params.yield_wait)
        cmd, _ = ctrl.compute_action(world, params)
        self.assertEqual(cmd.throttle, 0.)
        self.assertTrue(cmd.brake)
        self.assertLess(cmd.turn, 0.)
        world.sim_time += 2.1
        cmd, _ = ctrl.compute_action(world, request())
        self.assertEqual((cmd.turn, cmd.throttle, cmd.brake), (0., 0., True))
        ctrl.reset()
        world.raw_lidar_valid = False
        cmd, _ = ctrl.compute_action(world, request())
        self.assertEqual((cmd.turn, cmd.throttle, cmd.brake), (0., 0., True))
        self.assertNotEqual(request(full_stop_hold=True).mode_tag, "FLANK_YIELD_TURN")
        world.agents = [replace(ped, speed=.35)]
        self.assertNotEqual(request().mode_tag, "FLANK_YIELD_TURN")
        world.agents = [ped]
        world.traffic = replace(world.traffic, state="RED")
        self.assertNotEqual(request().mode_tag, "FLANK_YIELD_TURN")

    def test_second_yield_turn_requires_a_fresh_track_and_is_bounded(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, speed=0., yaw=0., stuck_duration_s=15.)
        world.road = replace(world.road, long_clear_left_m=4., veh_lane_side=0)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        person = TrackedAgent(3, .68, -.34, 0., 0., 0., .32, .34, -.68, .76, .0, 0.,
                              "PED", False, False, visual_confirmed=True)
        world.agents = [person]
        ctrl = StreamlineController()
        params = FieldParams(mode_tag="FLANK_YIELD_TURN", lateral_bias=1., yield_wait=True, v_max=0.)

        def attempt():
            command, _ = ctrl.compute_action(world, params)
            self.assertTrue(command.brake and command.throttle == 0.)
            return command.turn

        self.assertLess(attempt(), 0.)
        world.sim_time += 7.
        self.assertEqual(attempt(), 0.)
        world.agents = [replace(person, track_id=4)]
        world.road = replace(world.road, veh_lane_side=1)
        self.assertEqual(attempt(), 0.)
        world.road = replace(world.road, veh_lane_side=0)
        self.assertLess(attempt(), 0.)
        world.sim_time += 9.
        world.agents = [replace(person, track_id=5)]
        self.assertEqual(attempt(), 0.)

    def test_flank_turn_survives_a_speed_estimate_change_then_releases(self) -> None:
        world = PerceptionPipeline().process(replace(_make_synthetic_bundle(), step_dt=.1))
        world.ego = replace(world.ego, speed=0., yaw=0., stuck_duration_s=7., net_progress_4s_m=0.)
        world.road = replace(world.road, veh_lane_side=0, long_clear_left_m=5., long_clear_center_m=5.)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        ped = TrackedAgent(17, .72, -.34, 0., 0., 0., .29, .34, -.72, .80, .05, 0.,
                           "PED", False, False, visual_confirmed=True)
        world.agents = [ped]
        ctrl = StreamlineController()
        req = FieldParams(mode_tag="FLANK_YIELD_TURN", lateral_bias=1., yield_wait=True, v_max=0.)
        cmd, _ = ctrl.compute_action(world, req)
        self.assertTrue(cmd.brake and cmd.turn < 0)
        world.sim_time += .1
        world.agents = [replace(ped, speed=.21)]
        cmd, _ = ctrl.compute_action(world, FieldParams(mode_tag="ANTI_FREEZE_RECOVERY"))
        self.assertTrue(cmd.brake and cmd.turn < 0 and cmd.throttle == 0.)
        # A new person, a blocked exit, or a crossing must stop the turn.
        plan = ctrl.lattice
        world.agents = [replace(ped, track_id=18)]
        self.assertIsNone(plan._yield_turn(world, FieldParams()))
        world.agents = [ped]
        world.traffic = replace(world.traffic, state="RED")
        self.assertEqual(plan._yield_turn(world, req), 0.)
        world.traffic = replace(world.traffic, state="NONE")
        world.road = replace(world.road, veh_lane_side=1)
        self.assertEqual(plan._yield_turn(world, req), 0.)
        world.road = replace(world.road, veh_lane_side=0)
        world.agents = [replace(ped, z=.25, rel_forward=-.25)]
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("SmartSafeRecoverySkill").source_code)
        for prior in (FieldParams(), FieldParams(yield_wait=True), FieldParams(full_stop_hold=True)):
            ctx = SkillApiContext(world, prior)
            _, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            params = ctx.result()
            if prior.yield_wait or prior.full_stop_hold:
                self.assertNotEqual(params.mode_tag, "FLANK_SEPARATE")
                continue
            self.assertEqual(params.mode_tag, "FLANK_SEPARATE")
            self.assertFalse(params.reverse_escape)
            self.assertIsNone(plan._yield_turn(world, params))
            act, _ = ctrl.compute_action(world, params)
            self.assertGreater(act.throttle, 0.)
            self.assertFalse(SafetyShield().filter(act, world).brake)

    def test_recent_pedestrian_restart_checks_route_clearance_without_locking_a_pivot(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        shield = SafetyShield()
        world.ego = replace(world.ego, speed=0.)
        world.road = replace(world.road, front_clear_m=.04, heading_err_rad=-.72)
        world.agents = [TrackedAgent(7, .70, -.31, 0., 0., 0., .32, .31, -.70, .77, 0.,
                                     0., "PED", False, False, visual_confirmed=True)]
        shield.filter(ActionCommand(0., -.1, True), world)
        world.agents.clear()
        go = ActionCommand(.2, -.05, False)
        world.sim_time += .3
        self.assertEqual(shield.filter(go, world).shield_reason, "PEDESTRIAN_RESTART_HOLD")
        pivot = shield.filter(ActionCommand(0., -.2, True), world)
        self.assertTrue(pivot.brake)
        self.assertAlmostEqual(pivot.turn, -.2)
        world.road = replace(world.road, heading_err_rad=-1.45)
        self.assertFalse(shield.filter(go, world).brake)
        world.road = replace(world.road, front_clear_m=2., heading_err_rad=-.75)
        world.sim_time += .1
        self.assertTrue(shield.filter(go, world).brake)
        world.sim_time += .6
        self.assertFalse(shield.filter(go, world).brake)
        shield.reset()
        world.road = replace(world.road, front_clear_m=.04)
        self.assertFalse(shield.filter(go, world).brake)

    def test_lost_flank_track_under_braking_delays_restart_once(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        shield = SafetyShield()
        world.agents = [TrackedAgent(42, .88, -.1, -.5, 0., .5, .32, .1, -.88, .89, .11,
                                     .22, "PED", False, True, visual_confirmed=True)]
        shield.filter(ActionCommand(0., 0., True), world)
        world.agents.clear()
        go = ActionCommand(.3, 0., False)
        for delay in (.1, 1.9):
            world.sim_time += delay
            self.assertTrue(shield.filter(go, world).brake)
        world.sim_time += .4
        self.assertFalse(shield.filter(go, world).brake)
        shield.reset()
        self.assertFalse(shield.filter(go, world).brake)

    def test_pedestrian_pair_uses_route_frame_and_respects_lane_and_stop(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("StationaryCrowdGroupDetourSkill").source_code)
        for side in (1., -1.):
            world.ego = replace(world.ego, x=0., z=0., yaw=.45 * side)
            world.road = replace(world.road, scene_is_indoor=False, heading_err_rad=-.45 * side,
                                 next_turn_dist_m=9., left_nx=-1., left_nz=0., center_offset_m=0.,
                                 left_clear_m=3., right_clear_m=3., front_left_clear_m=3.,
                                 front_right_clear_m=3., veh_lane_side=0.)
            # Both detections appear on the opposite side in the rotated camera frame.
            world.visual_detections = [
                VisualDetection("person", "PED", .85, (.1, .1, .2, .8), math.hypot(x, 4.),
                                4. * math.cos(.45) + x * math.sin(.45),
                                side * (4. * math.sin(.45) - x * math.cos(.45)), side * x, -4.)
                for x in (.45, 1.3)]
            ctx = SkillApiContext(world, FieldParams(v_max=.27))
            active, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            self.assertTrue(active)
            self.assertGreater(ctx.result().lateral_bias * side, 0.)
            self.assertEqual(ctx.result().v_max, .27)
            for lane, stop in ((side, False), (0., True)):
                world.road = replace(world.road, veh_lane_side=lane)
                ctx = SkillApiContext(world, FieldParams(stop_line_active=stop))
                active, _, err = reg.sandbox.run_skill(fn, ctx)
                self.assertEqual(err, "")
                self.assertFalse(active)

    def _passage_world(self):
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, x=0., z=0., yaw=0., speed=.8, pose_confidence=1.)
        world.road = replace(world.road, scene_is_indoor=False, next_turn_dist_m=9., heading_err_rad=0.,
                             tangent_x=0., tangent_z=-1., left_nx=-1., left_nz=0., center_offset_m=0.,
                             front_clear_m=4., left_clear_m=4., right_clear_m=4., veh_lane_side=0.,
                             mission_corridor_width_m=6.5)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False, incoming_cross_traffic=False)
        world.sdf_grid = np.full((121, 121), 5., dtype=np.float32)
        world.sdf_origin_x = world.sdf_origin_z = -6.
        world.sdf_res_m = .1
        return world

    def _run_passing_skills(self, world, *, previous=None, **flags):
        reg = SkillRegistry()
        ctx = SkillApiContext(world, FieldParams(**flags), previous_pass_m=previous)
        for name in ("PredictivePassingSkill", "BottleneckYieldSkill"):
            fn = reg.sandbox.compile_skill(reg.get(name).source_code)
            _, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
        return ctx

    def test_passage_choice_is_invariant_to_pose_and_equivariant_to_reflection(self) -> None:
        """Moving the coordinate frame must not change which side a person can pass on."""
        world = self._passage_world()
        world.sdf_grid = None
        reg = SkillRegistry()
        skills = [reg.sandbox.compile_skill(reg.get(name).source_code)
                  for name in ("PredictivePassingSkill", "BottleneckYieldSkill")]
        rng = np.random.default_rng(180)
        modes = set()
        for _ in range(64):
            fwd, lateral = rng.uniform(2., 5.), rng.uniform(.1, 1.4)
            closing, drift = rng.uniform(-.6, 1.5), rng.uniform(-.5, .5)
            width = rng.choice([1.8, 6.5])
            angle, turn = rng.uniform(-math.pi, math.pi), rng.uniform(-.45, .45)
            decisions = []
            for yaw, err, reflect in [(0., 0., 1.), (angle, 0., 1.), (angle, turn, 1.), (angle, -turn, -1.)]:
                sn, cs = math.sin(yaw), math.cos(yaw)
                x, z = rng.uniform(-70., 70., size=2)
                world.ego = replace(world.ego, x=x, z=z, yaw=yaw - err)
                world.road = replace(world.road, mission_corridor_width_m=width, heading_err_rad=err,
                                     tangent_x=sn, tangent_z=-cs, left_nx=-cs, left_nz=-sn)
                lat = reflect * lateral
                dist = math.hypot(fwd, lat)
                world.agents = [TrackedAgent(
                    1, x + sn * fwd - cs * lat, z - cs * fwd - sn * lat,
                    -sn * closing - cs * drift * reflect, cs * closing - sn * drift * reflect,
                    math.hypot(closing, drift), .32, math.cos(err) * fwd + math.sin(err) * lat,
                    math.cos(err) * lat - math.sin(err) * fwd, dist, dist - .78, 99.,
                    "PED", closing > .25, False, age_frames=5, visual_confirmed=True)]
                ctx = SkillApiContext(world, FieldParams(lateral_bias=0.))
                for fn in skills:
                    fn(ctx)
                p = ctx.result()
                decisions.append((p.mode_tag, p.yield_wait, reflect * p.lateral_bias, p.v_max))
                modes.add(p.mode_tag)
            self.assertEqual(len(set(decisions)), 1, decisions)
        self.assertTrue({"BOTTLENECK_YIELD", "PREDICTIVE_PASS"}.issubset(modes))

    def test_passage_static_obstacle_mirror_and_change_of_side(self) -> None:
        world = self._passage_world()
        z, x = np.indices(world.sdf_grid.shape, dtype=float) * .1 - 6.
        for side in (1., -1.):
            world.road = replace(world.road, veh_lane_side=0.)
            world.sdf_grid = np.hypot(x - side * .35, z + 2.6) - .32
            world.curb_edge_fr = (0., side, 1.3)
            ctx = self._run_passing_skills(world, previous=-side * 1.6, v_max=.33)
            scan = ctx.get_passage_scan()
            self.assertIsNotNone(scan)
            self.assertIs(scan, ctx.get_passage_scan())
            self.assertFalse(scan.straight.feasible)
            self.assertEqual(ctx.result().mode_tag, "PREDICTIVE_PASS")
            self.assertGreater(side * ctx.result().lateral_bias, 0.)
            self.assertLessEqual(ctx.result().v_max, .33)
            world.road = replace(world.road, veh_lane_side=side)
            self.assertFalse(any(c.feasible for c in self._run_passing_skills(world).get_passage_scan().options))
            self.assertFalse(self._run_passing_skills(world).result().yield_wait)

    def test_passage_time_alignment_yield_and_release(self) -> None:
        world = self._passage_world()
        world.road = replace(world.road, mission_corridor_width_m=1.8)
        for kind in ("PED", "BIKE"):
            person = TrackedAgent(7, 0., -3.3, 0., 1., 1., .32, 3.3, 0., 3.3, 2.5,
                                  1.7, kind, True, False, age_frames=5, visual_confirmed=True)
            world.agents = [person]
            approaching = self._run_passing_skills(world)
            self.assertTrue(approaching.result().yield_wait)
            self.assertEqual(approaching.result().v_max, 0.)
            world.agents = [replace(person, vz=-1., is_oncoming=False)]
            leaving = self._run_passing_skills(world)
            self.assertFalse(leaving.result().yield_wait)
            self.assertGreater(leaving.get_passage_scan().straight.social_m,
                               approaching.get_passage_scan().straight.social_m)
            world.agents.clear()
            self.assertFalse(self._run_passing_skills(world).result().yield_wait)

    @staticmethod
    def _passage_plane(fov: float) -> np.ndarray:
        focal = 128. / math.tan(math.radians(fov) / 2)
        y = (np.arange(144)[:, None] + .5 - 72.) / focal
        return np.broadcast_to(.66 / np.maximum(y, .01), (144, 256)).copy()

    def test_passage_requires_depth_support_at_both_shoulders_for_wide_diversion(self) -> None:
        world = self._passage_world()
        for fov in (74., 86., 92.):
            world.passage_fov_deg = fov
            world.passage_depth = self._passage_plane(fov)
            scan = self._run_passing_skills(world).get_passage_scan()
            self.assertTrue(scan.straight.ground_seen)
            self.assertTrue(any(c.feasible and abs(c.shift_m) > 2. * world.ego.robot_radius
                                for c in scan.options))
            for value in (0., math.nan, 1.):
                # Clear centre, occluded right shoulder.
                world.passage_depth[:, 134:] = value
                occluded = self._run_passing_skills(world).get_passage_scan()
                self.assertFalse(occluded.straight.ground_seen)
                self.assertFalse(any(c.feasible and c.shift_m < -2. * world.ego.robot_radius
                                     for c in occluded.options))

    def test_passage_does_not_override_traffic_or_blindly_commit(self) -> None:
        world = self._passage_world()
        world.agents = [TrackedAgent(6, .35, -3., 0., 0., 0., .32, 3., -.35, 3., 2.2,
                                     99., "PED", False, False, age_frames=4, visual_confirmed=True)]
        # The only narrow detour leaves under half a metre of clearance.
        blind = self._run_passing_skills(world, mode_tag="PRIOR", lateral_bias=0.)
        self.assertEqual(blind.result().mode_tag, "PRIOR")
        self.assertEqual(blind.result().lateral_bias, 0.)
        world.passage_fov_deg = 86.
        world.passage_depth = self._passage_plane(86.)
        self.assertGreater(self._run_passing_skills(world).result().lateral_bias, 0.)
        for flag in ("reverse_escape", "stop_line_active", "yield_wait", "full_stop_hold"):
            p = self._run_passing_skills(world, mode_tag="PRIOR", **{flag: True}).result()
            self.assertEqual(p.mode_tag, "PRIOR")
            self.assertTrue(getattr(p, flag))
        for state in ("RED", "YELLOW", "STOP_SIGN"):
            world.traffic = replace(world.traffic, state=state)
            self.assertIsNone(self._run_passing_skills(world).get_passage_scan())
        world.traffic = replace(world.traffic, state="NONE")
        world.raw_lidar_valid = False
        self.assertIsNone(self._run_passing_skills(world).get_passage_scan())

    def test_cyclist_respects_prior_yield_and_cancels_bias_near_crosswalk(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.road = replace(world.road, next_turn_dist_m=10., heading_err_rad=0.,
                             left_clear_m=3., right_clear_m=3., veh_lane_side=0)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        world.agents = [TrackedAgent(3, .8, -2., 0., 2., 2., .4, 2., -.8, 2.16, 1.3,
                                     .65, "BIKE", True, False, visual_confirmed=True)]
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("FastCyclistEvadeSkill").source_code)
        ctx = SkillApiContext(world, FieldParams(yield_wait=True, v_max=.26))
        active, _, err = reg.sandbox.run_skill(fn, ctx)
        self.assertEqual(err, "")
        self.assertFalse(active)
        self.assertTrue(ctx.result().yield_wait)
        self.assertLessEqual(ctx.result().v_max, .26)
        lattice = StreamlineController().lattice
        self.assertEqual(lattice._cyclist_clearance(world, FieldParams()), 1.)
        world.agents.clear()
        world.sim_time += .8
        self.assertEqual(lattice._cyclist_clearance(world, FieldParams()), 1.)
        world.traffic = replace(world.traffic, crosswalk_detected=True)
        self.assertEqual(lattice._cyclist_clearance(world, FieldParams()), 0.)
        world.traffic = replace(world.traffic, crosswalk_detected=False)
        self.assertEqual(lattice._cyclist_clearance(world, FieldParams()), 0.)

    def test_cyclist_departure_reacquires_sidewalk_before_moving_across_it(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, speed=0., yaw=1.6)
        world.road = replace(world.road, heading_err_rad=-1.6, center_offset_m=.12, next_turn_dist_m=10.)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        bike = TrackedAgent(42, 1., 0., 0., 0., 0., .4, 1., 0., 1., .14, 0.,
                            "BIKE", False, False, visual_confirmed=True)
        ctrl = StreamlineController()
        world.agents = [bike]
        ctrl.compute_action(world, FieldParams(yield_wait=True))
        world.sim_time += .1
        world.agents.clear()
        act, _ = ctrl.compute_action(world, FieldParams())
        self.assertTrue(act.brake and act.throttle == 0. and act.turn < 0.)
        world.road = replace(world.road, heading_err_rad=-.25)
        ctrl.compute_action(world, FieldParams())
        self.assertLess(ctrl.lattice._bike_rejoin_until, world.sim_time)
        ctrl.reset()
        self.assertLess(ctrl.lattice._last_bike_t, 0.)

    def test_rider_stream_corrects_moderate_drift_only_towards_riders(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        world.road = replace(world.road, next_turn_dist_m=10., heading_err_rad=0.,
                             left_clear_m=3., right_clear_m=3., veh_lane_side=0)
        world.agents = [TrackedAgent(4, .8, -2., 0., 2., 2., .4, 2., -.8, 2.16, 1.3,
                                     .65, "BIKE", True, False, visual_confirmed=True)]
        ctrl = StreamlineController()
        ctrl.compute_action(world, FieldParams(yield_wait=True))
        world.sim_time += .1
        world.agents.clear()
        world.ego = replace(world.ego, yaw=.49, speed=0.)
        world.road = replace(world.road, heading_err_rad=-.49)
        action, _ = ctrl.compute_action(world, FieldParams())
        self.assertTrue(action.brake and action.turn < 0.)
        world.ego = replace(world.ego, yaw=.12)
        world.road = replace(world.road, heading_err_rad=-.12)
        ctrl.compute_action(world, FieldParams())
        self.assertLess(ctrl.lattice._bike_rejoin_until, world.sim_time)

    def test_stalled_recovery_shortens_only_a_clear_unoccupied_gap(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, speed=0., yaw_rate=0., stuck_duration_s=9., net_progress_4s_m=.03)
        world.road = replace(world.road, best_gap_left_rad=.45, best_gap_width_m=2.5,
                             best_gap_depth_m=4., front_clear_m=1.2, veh_lane_side=0, heading_err_rad=-.4)
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("SmartSafeRecoverySkill").source_code)

        def request(**kwargs):
            ctx = SkillApiContext(world, FieldParams(**kwargs))
            _, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            return ctx.result()

        p = request()
        self.assertEqual(p.mode_tag, "GAP_REJOIN")
        self.assertLessEqual(p.v_max, .32)
        self.assertFalse(p.reverse_escape)
        self.assertNotEqual(request(yield_wait=True).mode_tag, "GAP_REJOIN")
        self.assertNotEqual(request(stop_line_active=True).mode_tag, "GAP_REJOIN")
        world.road = replace(world.road, veh_lane_side=1)
        self.assertNotEqual(request().mode_tag, "GAP_REJOIN")

    def test_braked_gap_pivot_expires_and_respects_traffic_holds(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle(sim_time=10.))
        world.ego = replace(world.ego, speed=0., yaw_rate=0., stuck_duration_s=9.)
        world.road = replace(world.road, best_gap_left_rad=.48, best_gap_width_m=2.6,
                             best_gap_depth_m=4., veh_lane_side=0)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        ctrl = StreamlineController()
        request = FieldParams(mode_tag="GAP_REJOIN", v_max=.32)
        for params in (request, FieldParams()):
            cmd, _ = ctrl.compute_action(world, params)
            self.assertTrue(cmd.brake)
            self.assertEqual(cmd.throttle, 0.)
            self.assertAlmostEqual(cmd.turn, -.44)
            world.sim_time += .15
        world.traffic = replace(world.traffic, state="RED")
        cmd, _ = ctrl.compute_action(world, FieldParams(full_stop_hold=True))
        self.assertEqual((cmd.brake, cmd.throttle), (True, 0.))
        self.assertLess(abs(cmd.turn), .44)
        world.traffic = replace(world.traffic, state="NONE")
        world.sim_time += 2.
        cmd, _ = ctrl.compute_action(world, request)
        self.assertFalse(cmd.brake and cmd.turn == -.44)

    def test_only_stationary_confirmed_flank_bike_can_request_braked_turn(self) -> None:
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, speed=0., stuck_duration_s=9., obstacle_brake_s=1.5, net_progress_4s_m=0.)
        world.road = replace(world.road, long_clear_left_m=3., veh_lane_side=0)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        bike = TrackedAgent(track_id=7, x=1.4, z=-.28, vx=0., vz=0., speed=0., radius=.4,
                            rel_forward=.28, rel_left=-1.4, dist_m=1.43, surface_dist_m=.57, ttc_s=99.,
                            agent_type="BIKE", is_oncoming=False, is_crossing=False, visual_confirmed=True)
        reg = SkillRegistry()
        fn = reg.sandbox.compile_skill(reg.get("SmartSafeRecoverySkill").source_code)

        def request(*agents):
            world.agents = list(agents)
            ctx = SkillApiContext(world, FieldParams(yield_wait=True))
            _, _, err = reg.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            return ctx.result()

        params = request(bike)
        self.assertEqual(params.mode_tag, "FLANK_YIELD_TURN")
        cmd, _ = StreamlineController().compute_action(world, params)
        self.assertEqual((cmd.brake, cmd.throttle), (True, 0.))
        self.assertLess(cmd.turn, 0.)
        for changed in (dict(speed=.3), dict(visual_confirmed=False), dict(ttc_s=2.), dict(rel_left=-.5)):
            self.assertNotEqual(request(replace(bike, **changed)).mode_tag, "FLANK_YIELD_TURN")
        self.assertNotEqual(request(bike, replace(bike, track_id=9)).mode_tag, "FLANK_YIELD_TURN")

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

    def test_depth_curb_rejects_flat_ground_and_missing_returns(self) -> None:
        h, w = 144, 256
        focal = w * .5 / math.tan(math.radians(43.))
        y, x = np.indices((h, w))
        camera_ray = focal / np.maximum(1., y + .5 - h / 2)
        sidewalk = .66 * camera_ray
        right = (x + .5 - w / 2) * sidewalk / focal
        self.assertIsNone(fit_curb(sidewalk, 86.))
        for side in (1., -1.):
            lower = right * side > .65
            self.assertIsNone(fit_curb(np.where(lower, 0., sidewalk), 86.))
            normal_f, normal_r, gap = fit_curb(np.where(lower, .79 * camera_ray, sidewalk), 86.)
            self.assertAlmostEqual(normal_f, 0., delta=.03)
            self.assertAlmostEqual(normal_r, side, delta=.03)
            self.assertAlmostEqual(gap, .65, delta=.05)

    def test_sparse_legs_use_initial_heading_and_keep_every_landmark(self) -> None:
        p = np.array([[0., 0.], [0., -20.], [12., -38.], [20., -66.]], np.float32)
        expected = [[0., 0.], [0., -20.], [12., -20.], [12., -38.], [20., -38.], [20., -66.]]
        np.testing.assert_array_equal(_street_corners(p, 0.), expected)
        np.testing.assert_array_equal(_street_corners(p, .62), p)
        shallow = np.array([[0., 0.], [20., 0.], [24., -40.]], np.float32)
        np.testing.assert_array_equal(_street_corners(shallow, math.pi / 2), shallow)
        # Reorientation in the middle of an episode must not change the planned elbows.
        obs = replace(_make_synthetic_bundle(), guidance_level="waypoint-only", eval_track="track-a", route=p)
        ego = EgoState(x=0., z=0., y=0., yaw=0., speed=0., yaw_rate=0.)
        skill = LocalManifoldSkill()
        first = skill.update(ego, obs)[2]
        self.assertIs(first, skill.update(replace(ego, yaw=1.42), obs)[2])
        different = p.copy()
        different[1, 1] = -17.
        self.assertIsNot(first, skill.update(ego, replace(obs, route=different))[2])
        skill.reset()
        skill.update(ego, replace(obs, guidance_level="precise", eval_track="track-c"))
        np.testing.assert_array_equal(skill._raw_route, p)

    def test_coarse_corridor_keeps_a_supported_diagonal_and_refreshes_cache(self) -> None:
        points = np.array([[0., 0.], [0., -25.], [16., -38.]], np.float32)
        corridor = points + [[0., 0.], [-1., .3], [0., 0.]]
        obs = replace(_make_synthetic_bundle(), route=corridor, macro_waypoints=points,
                      guidance_level="coarse", eval_track="track-b")
        ego = EgoState(x=0., z=0., y=0., yaw=0., speed=0., yaw_rate=0.)
        skill = LocalManifoldSkill({"prefer_public_landmark_route": True})
        skill.update(ego, obs)
        np.testing.assert_array_equal(skill._raw_route, points)
        other = corridor.copy()
        other[1] = [8., -30.]
        skill.update(ego, replace(obs, route=other))
        self.assertEqual(len(skill._raw_route), 4)
        skill.update(ego, replace(obs, guidance_level="waypoint-only", route=points))
        self.assertEqual(len(skill._raw_route), 4)

    def test_corner_exit_requires_alignment_and_permitted_projection(self) -> None:
        route = np.array([[-10., 0.], [0., 0.], [0., -10.]], np.float32)
        samples = build_corner_safe_manifold(route)
        ego = EgoState(x=-1.4, z=-.86, y=0., yaw=.04, speed=0., yaw_rate=0.)
        idx = int(np.argmin((samples[:, 0] - ego.x)**2 + (samples[:, 1] - ego.z)**2))
        candidates = np.arange(len(samples))
        choose = LocalManifoldSkill._corner_exit
        new = choose(ego, samples, idx, candidates)
        self.assertGreater(new, idx)
        self.assertLess(samples[new, 3], -.96)
        self.assertEqual(choose(ego, samples, idx, candidates[samples[:, 6] < 10.]), idx)
        self.assertEqual(choose(replace(ego, yaw=math.pi/2), samples, idx, candidates), idx)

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

    def test_small_walk_signal_needs_paired_head_and_a_lit_lens(self) -> None:
        rgb = np.full((180, 320, 3), 42, np.uint8)
        bundle = _make_synthetic_bundle(rgb=rgb)
        overhead = VisualDetection("light", "TRAFFIC_LIGHT", .60, (.345, .063, .372, .142),
                                   9.1, 8.85, 2.27, -2.27, -8.85, light_color="RED")
        lower = VisualDetection("light", "TRAFFIC_LIGHT", .32, (.377, .329, .405, .381),
                                11.5, 11.3, 2.33, -2.33, -11.3, light_color="GREEN")
        pair = TrafficSemanticSkill._pedestrian_signal
        self.assertIsNone(pair(overhead, [lower], bundle, 2.65))
        rgb[64:67, 123:126] = (20, 255, 42)
        self.assertIs(pair(overhead, [lower], bundle, 2.65), lower)
        self.assertIsNone(pair(overhead, [replace(lower, rel_left=-2.)], bundle, 2.65))
        self.assertIsNone(pair(overhead, [replace(lower, category="OTHER")], bundle, 2.65))
        rgb[59:69, 121:130] = (20, 255, 42)
        self.assertIsNone(pair(overhead, [lower], bundle, 2.65))

    def test_opposite_stop_post_does_not_move_confirmed_entrance(self) -> None:
        ego = EgoState(x=0., z=0., y=0., yaw=0., speed=.24, yaw_rate=0.)
        sign = VisualDetection("stop sign", "STOP_SIGN", .8, (.1, .2, .14, .3),
                               3., 3., -1., 1., -3.)
        skill = TrafficSemanticSkill()
        for i in range(4):
            skill._observe_stop_approach(ego, i * .1, [sign], None, [])
        far = replace(sign, rel_forward=8.6, rel_left=2.)
        stop = skill._observe_stop_approach(ego, .5, [far], 2.1, [], painted_entrance=2.)
        self.assertAlmostEqual(stop.distance(ego), 3.75)
        self.assertFalse(stop.cleared)

    def test_stop_axis_after_turn_keeps_the_near_side_post(self) -> None:
        ego = EgoState(x=0., z=0., y=0., yaw=.8, speed=.35, yaw_rate=0.)
        sign = VisualDetection("stop sign", "STOP_SIGN", .76, (.1, .2, .14, .3),
                               6., 6., -1., 1., -6.)
        skill = TrafficSemanticSkill()
        for i in range(4):
            first = skill._observe_stop_approach(ego, i * .1, [sign], None, [])
        straight = replace(ego, yaw=0., z=-2.)
        sign = replace(sign, rel_forward=4.57)
        aligned = skill._observe_stop_approach(straight, 5., [sign], None, [])
        self.assertIs(aligned, first)
        self.assertAlmostEqual(aligned.fx, 0.)
        self.assertAlmostEqual(aligned.distance(straight), 5.32, delta=.05)
        close = replace(straight, z=-4.5)
        far = replace(sign, rel_forward=8.4, rel_left=2.)
        retained = skill._observe_stop_approach(close, 11., [far], 2., [], painted_entrance=1.7)
        self.assertIs(retained, first)
        self.assertAlmostEqual(retained.distance(close), 2.82, delta=.05)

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

    def test_near_contact_hold_covers_brief_sensor_loss_and_resets(self) -> None:
        request = ActionCommand(throttle=.2, turn=.07, brake=False)
        mover = TrackedAgent(track_id=6, x=.1, z=-1., vx=.7, vz=0., speed=.7, radius=.32,
                             rel_forward=1., rel_left=-.1, dist_m=1., surface_dist_m=.22, ttc_s=.6,
                             agent_type="PED", is_oncoming=False, is_crossing=True, visual_confirmed=True)
        for source in ("PED", "BIKE", "lidar"):
            with self.subTest(source=source):
                world = PerceptionPipeline().process(_make_synthetic_bundle(sim_time=10.))
                if source == "lidar":
                    world.raw_lidar_ranges[len(world.raw_lidar_ranges) // 2] = .19
                else:
                    world.agents = [replace(mover, agent_type=source)]
                shield = SafetyShield()
                self.assertTrue(shield.filter(request, world).brake)
                world.raw_lidar_ranges[:] = 20.
                world.agents = []
                world.sim_time += 1.
                held = shield.filter(request, world)
                self.assertEqual((held.brake, held.throttle, held.turn), (True, 0., 0.))
                world.sim_time += .3
                self.assertGreater(shield.filter(request, world).throttle, 0.)
                world.agents = [mover]
                self.assertTrue(shield.filter(request, world).brake)
                world.agents = []
                shield.reset()
                self.assertGreater(shield.filter(request, world).throttle, 0.)

    def test_shipped_social_skills_match_seed_and_registry(self) -> None:
        from nav_cap import COAP_VERSION
        from nav_cap.skills.seed_skills import build_seed_skills
        registry = SkillRegistry()
        self.assertEqual(registry.version, COAP_VERSION)
        for rec in build_seed_skills():
            deployed = registry.get(rec.name)
            self.assertIsNotNone(deployed)
            self.assertEqual((deployed.version, deployed.source_code), (rec.version, rec.source_code))

    def test_projected_crossing_and_inward_shoulder(self) -> None:
        registry = SkillRegistry()
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, yaw=0.0, speed=0.9)
        world.road = replace(world.road, left_clear_m=3.0, right_clear_m=3.0)
        pedestrian = TrackedAgent(
            track_id=1, x=-1.25, z=-2.5, vx=0.75, vz=0.35, speed=0.83, radius=.32,
            rel_forward=2.5, rel_left=1.25, dist_m=2.8, surface_dist_m=2.02, ttc_s=2.1,
            agent_type="PED", is_oncoming=True, is_crossing=True, age_frames=6,
        )

        def yields(name, actor, wait=False):
            world.agents = [actor]
            ctx = SkillApiContext(world, FieldParams(yield_wait=wait))
            fn = registry.sandbox.compile_skill(registry.get(name).source_code)
            _, _, err = registry.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            return ctx.result().yield_wait

        front = "FrontObstacleCourtesySkill"
        self.assertTrue(yields(front, pedestrian))
        self.assertFalse(yields(front, replace(pedestrian, vx=-.75)))
        self.assertFalse(yields(front, replace(pedestrian, age_frames=1)))
        self.assertFalse(yields(front, replace(pedestrian, vx=0.0, vz=.83)))
        flank = "FlankShoulderGuardSkill"
        world.ego.speed = 0.4
        shoulder = replace(pedestrian, rel_left=1.1, rel_forward=.2, dist_m=1.12,
                           surface_dist_m=.34, ttc_s=.35)
        self.assertTrue(yields(flank, shoulder))
        self.assertFalse(yields(flank, replace(shoulder, ttc_s=.85)))
        world.ego.speed = 0.
        self.assertTrue(yields(flank, replace(shoulder, ttc_s=.85)))
        self.assertFalse(yields(flank, replace(shoulder, ttc_s=99.)))
        world.ego.speed = .4
        self.assertFalse(yields(flank, replace(shoulder, vx=-.75)))
        self.assertFalse(yields(flank, replace(shoulder, rel_forward=-.2)))
        self.assertTrue(yields(flank, replace(shoulder, rel_forward=-.2, vz=-1.5, speed=1.68)))
        world.road.right_clear_m = .55
        self.assertTrue(yields(flank, replace(shoulder, surface_dist_m=.80), wait=True))

    def test_reorientation_is_bounded_and_respects_holds_and_lane(self) -> None:
        registry = SkillRegistry()
        fn = registry.sandbox.compile_skill(registry.get("SmartSafeRecoverySkill").source_code)
        world = PerceptionPipeline().process(_make_synthetic_bundle())
        world.ego = replace(world.ego, yaw=0., speed=0., stuck_duration_s=5., net_progress_4s_m=.01,
                            obstacle_brake_s=1.)
        world.road = replace(world.road, right_clear_m=2., front_right_clear_m=2.,
                             long_clear_right_m=3., veh_lane_side=0.)
        world.traffic = replace(world.traffic, state="NONE", crosswalk_detected=False)
        blocker = TrackedAgent(
            track_id=7, x=-.94, z=-.46, vx=0., vz=0., speed=0., radius=.32, rel_forward=.46,
            rel_left=.94, dist_m=1.05, surface_dist_m=.27, ttc_s=99., agent_type="PED",
            is_oncoming=False, is_crossing=False, visual_confirmed=True,
        )
        world.agents = [blocker]

        def recover(**flags):
            ctx = SkillApiContext(world, FieldParams(**flags))
            _, _, err = registry.sandbox.run_skill(fn, ctx)
            self.assertEqual(err, "")
            return ctx.result()

        params = recover()
        self.assertEqual(params.mode_tag, "SOCIAL_REORIENT")
        self.assertFalse(params.reverse_escape)
        ctrl = StreamlineController()
        for _ in range(3):
            cmd, path = ctrl.compute_action(world, params)
            safe = SafetyShield().filter(cmd, world)
            self.assertTrue(safe.brake)
            self.assertEqual(safe.throttle, 0.)
            self.assertGreater(safe.turn, 0.)
            self.assertLessEqual(safe.turn, .36)
            self.assertEqual(len(path), 1)
            world.sim_time += .1
        latch = ctrl.lattice._social_pivot
        world.sim_time += 2.
        ctrl.compute_action(world, params)
        self.assertEqual(ctrl.lattice._social_pivot, latch)
        ctrl.reset()
        self.assertIsNone(ctrl.lattice._social_pivot)
        for hold in ("yield_wait", "stop_line_active", "full_stop_hold"):
            self.assertNotEqual(recover(**{hold: True}).mode_tag, "SOCIAL_REORIENT")
        for state in ("RED", "YELLOW", "GUARD_CLOSED", "YIELD_TRAFFIC", "STOP_SIGN"):
            world.traffic.state = state
            self.assertNotEqual(recover().mode_tag, "SOCIAL_REORIENT")
        world.traffic.state = "NONE"
        world.agents.append(replace(blocker, track_id=8, rel_left=-.9))
        self.assertNotEqual(recover().mode_tag, "SOCIAL_REORIENT")
        world.agents.pop()
        world.road.veh_lane_side = -1.
        self.assertNotEqual(recover().mode_tag, "SOCIAL_REORIENT")
        world.road.veh_lane_side = 0.
        world.ego.obstacle_brake_s = 0.
        self.assertNotEqual(recover().mode_tag, "SOCIAL_REORIENT")
        world.ego.obstacle_brake_s = 1.
        world.ego.net_progress_4s_m = 1.
        self.assertNotEqual(recover().mode_tag, "SOCIAL_REORIENT")

    def test_obstacle_feedback_counts_only_blocked_forward_requests(self) -> None:
        from unittest.mock import patch
        agent = CodeOnlyPolicyAgent()
        agent.perception.vision_skill.enabled = False
        drive = ActionCommand(.2, 0., False)
        stopped = ActionCommand(0., 0., True, True, "HARD_LIDAR_STOP(f=0.25m)")
        with patch.object(agent.controller, "compute_action", return_value=(drive, [])), \
             patch.object(agent.shield, "filter", return_value=stopped) as shield:
            for i in range(21):
                agent.act(_make_synthetic_bundle(sim_time=i*.05))
            self.assertAlmostEqual(agent._last_world.ego.obstacle_brake_s, 1.)
            shield.return_value = replace(stopped, shield_reason="HARD_SIGNAL_STOP")
            for i in range(21, 65):
                agent.act(_make_synthetic_bundle(sim_time=i*.05))
            self.assertEqual(agent._last_world.ego.obstacle_brake_s, 0.)
            shield.return_value = stopped
            agent.act(_make_synthetic_bundle(sim_time=3.25))
            agent.reset(seed=0)
            agent.act(_make_synthetic_bundle(sim_time=0.))
            self.assertEqual(agent._last_world.ego.obstacle_brake_s, 0.)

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
        # Load the full installed registry into the sandbox.
        self.assertGreaterEqual(len(agent.registry.ordered_skills()), 34)
        names = {r.name for r, _ in agent.registry.ordered_skills()}
        for required in (
            "NaturalLegalExplorationSkill",
            "SidewalkBoundaryMarginSkill",
            "LongHorizonGapForesightSkill",
            "AntiOscillationBreakoutSkill",
            "PredictivePassingSkill",
            "BottleneckYieldSkill",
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

    def test_citynav_cni_retains_full_runs_and_separate_social_diagnostics(self):
        from nav_cap.eval.benchmark_metrics import StandardEpisodeRecord, compute_method_metrics

        arrived = StandardEpisodeRecord(
            method="agent", episode_id="a", safe_success=True, sim_time_s=420.0,
            spl=1.0, score=100.0, zero_critical=True,
        )
        stalled = replace(
            arrived, episode_id="b", safe_success=False, is_timeout=True, spl=0.0,
            sim_time_s=83.0, personal_space_ps=30.0, near_misses=2.0,
            group_intrusions=1.0, revisit_pct=40.0,
        )
        # Include the complete long success and the shorter timeout for every method.
        for name in ("coap", "baseline"):
            pair = [replace(x, method=name) for x in (arrived, stalled)]
            scores = compute_method_metrics(pair)
            self.assertEqual(scores["SR_pct"], 50.0)
            self.assertNotIn("Comfort", scores)
            self.assertEqual(scores["CNI"], 72.22)
            self.assertEqual(scores["PS"], 15.0)
            self.assertEqual(scores["NM"], 1.0)
            self.assertEqual(scores["GCR"], 0.5)
            self.assertEqual(scores["Revisit_pct"], 20.0)
            exposed = compute_method_metrics([pair[0], replace(pair[1], personal_space_ps=60.0)])
            self.assertEqual(exposed["PS"], 30.0)
            self.assertEqual(exposed["CNI"], scores["CNI"])
            self.assertEqual(compute_method_metrics([pair[0]])["CNI"], 100.0)
        for field, value, expected in (("safe_success", False, 61.11), ("spl", 0.0, 83.33),
                                       ("score", 0.0, 72.22), ("zero_critical", False, 83.33)):
            self.assertEqual(compute_method_metrics([replace(arrived, **{field: value})])["CNI"], expected)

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

        # Verify benchmark metrics, bounded [0, 100] CNI, Markdown & LaTeX tables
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
