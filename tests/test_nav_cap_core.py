"""Unit and integration tests for AL_Walker nav_cap pure-sensor CoaP stack."""
from __future__ import annotations

import math
from pathlib import Path
import unittest

import numpy as np

from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter
from nav_cap.field.streamline_controller import StreamlineController
from nav_cap.harness.api_primitives import SkillApiContext
from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent
from nav_cap.harness.safety_shield import SafetyShield
from nav_cap.harness.sandbox import AstSandbox, SandboxError
from nav_cap.perception.local_manifold import build_corner_safe_manifold
from nav_cap.perception.pipeline import PerceptionPipeline
from nav_cap.skills.registry import SkillRegistry
from nav_cap.types import ActionCommand, FieldParams, RawSensorBundle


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
