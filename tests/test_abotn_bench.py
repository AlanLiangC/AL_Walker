"""Unit and end-to-end tests for ABotN-Bench integration and Web Studio."""
from __future__ import annotations

import asyncio
import base64
import json
import math
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / ".eden/social/python") not in sys.path:
    sys.path.insert(0, str(ROOT / ".eden/social/python"))

from abotn_bench.agents.base import fl_to_rf, rf_to_fl, world_xy_to_local_fl
from abotn_bench.config import (
    METHOD_CATALOG,
    PAPER_BENCHMARK_RESULTS,
    SPLIT_CONFIGS,
    ensure_abotn_on_path,
)

ensure_abotn_on_path()
from abotn_evaluator.point_goal.evaluator import PointGoalEvaluator


class TestCoordinatesAndConfig(unittest.TestCase):
    def test_fl_rf_roundtrip(self) -> None:
        pts_fl = np.array([[1.0, 0.0], [2.0, 1.5], [0.5, -0.8]], dtype=np.float32)
        pts_rf = fl_to_rf(pts_fl)
        np.testing.assert_allclose(pts_rf, [[0.0, 1.0], [-1.5, 2.0], [0.8, 0.5]], atol=1e-6)
        np.testing.assert_allclose(rf_to_fl(pts_rf), pts_fl, atol=1e-6)

    def test_matches_upstream_get_pred_poses(self) -> None:
        # Agent facing +Y (yaw = +90 deg): local forward = +Y world, local left = -X world
        pose = np.eye(4, dtype=np.float64)
        pose[:2, :2] = [[0.0, -1.0], [1.0, 0.0]]
        pose[:2, 3] = [10.0, 20.0]

        # Goal is 3m forward (+Y) and 2m left (-X) -> world (8.0, 23.0)
        goal_xy = np.array([8.0, 23.0])
        local_fl = world_xy_to_local_fl(pose, goal_xy)
        np.testing.assert_allclose(local_fl, [3.0, 2.0], atol=1e-5)

        # Convert to [right, forward] and pass through upstream PointGoalEvaluator.get_pred_poses
        wp_rf = fl_to_rf(np.array([local_fl * 0.5, local_fl], dtype=np.float32))
        class _DummyMem:
            def __init__(self, p):
                self.poses = [p]
            def get_last_pose(self):
                return self.poses[-1]
        pred_poses = PointGoalEvaluator.get_pred_poses(wp_rf, None, _DummyMem(pose))
        np.testing.assert_allclose(pred_poses[1][:2, 3], goal_xy, atol=1e-4)

    def test_paper_tables_integrity(self) -> None:
        self.assertEqual(set(SPLIT_CONFIGS.keys()), {"outdoor", "indoor", "poi"})
        self.assertGreaterEqual(len(METHOD_CATALOG), 10)
        # Verify key Table 3 / 4 / 5 reference values from arXiv:2607.10383
        out_by_id = {r["id"]: r for r in PAPER_BENCHMARK_RESULTS["outdoor"]}
        self.assertAlmostEqual(out_by_id["socialnav"]["sr_all"], 72.0)
        self.assertAlmostEqual(out_by_id["vint"]["sr_all"], 62.2)
        self.assertAlmostEqual(out_by_id["nomad"]["sr_all"], 56.0)
        self.assertAlmostEqual(out_by_id["citywalker"]["sr_all"], 48.9)
        self.assertAlmostEqual(out_by_id["gnm"]["sr_all"], 39.1)

        in_by_id = {r["id"]: r for r in PAPER_BENCHMARK_RESULTS["indoor"]}
        self.assertAlmostEqual(in_by_id["socialnav"]["sr_all"], 42.5)
        self.assertAlmostEqual(in_by_id["vint"]["sr_all"], 27.9)
        self.assertAlmostEqual(in_by_id["citywalker"]["sr_all"], 21.7)

        poi_by_id = {r["id"]: r for r in PAPER_BENCHMARK_RESULTS["poi"]}
        self.assertAlmostEqual(poi_by_id["vint"]["sr_all"], 19.0)
        self.assertAlmostEqual(poi_by_id["abot-n1"]["sr_all"], 77.3)


class TestWebStudioEndToEnd(unittest.TestCase):
    BASE_URL = "http://127.0.0.1:8792"

    def _run(self, coro):
        return asyncio.run(coro)

    def test_rest_endpoints(self) -> None:
        import aiohttp

        async def _check() -> None:
            async with aiohttp.ClientSession(trust_env=False) as sess:
                # 1. HTML index
                async with sess.get(f"{self.BASE_URL}/") as r:
                    self.assertEqual(r.status, 200)
                    html = await r.text()
                    self.assertIn("ABotN-Bench", html)

                # 2. /api/status
                async with sess.get(f"{self.BASE_URL}/api/status") as r:
                    self.assertEqual(r.status, 200)
                    st = await r.json()
                    self.assertTrue(st.get("render_online"), f"Render server offline: {st}")

                # 3. /api/catalog
                async with sess.get(f"{self.BASE_URL}/api/catalog") as r:
                    self.assertEqual(r.status, 200)
                    cat = await r.json()
                    self.assertEqual(len(cat["splits"]["outdoor"]["scenes"]), 15)
                    self.assertEqual(len(cat["splits"]["indoor"]["scenes"]), 16)
                    self.assertEqual(len(cat["splits"]["poi"]["scenes"]), 11)
                    self.assertGreaterEqual(len(cat["methods"]), 10)

                # 4. /api/results
                async with sess.get(f"{self.BASE_URL}/api/results") as r:
                    self.assertEqual(r.status, 200)
                    res = await r.json()
                    self.assertIn("paper", res)
                    self.assertIn("reproduced", res)

                # 5. /api/map for all 3 splits (returns PNG image)
                for split, scene_id in [
                    ("outdoor", "20260212160022"),
                    ("indoor", cat["splits"]["indoor"]["scenes"][0]["scene_id"]),
                    ("poi", cat["splits"]["poi"]["scenes"][0]["scene_id"]),
                ]:
                    async with sess.get(f"{self.BASE_URL}/api/map/{split}/{scene_id}") as r:
                        self.assertEqual(r.status, 200, f"Map failed for {split}/{scene_id}")
                        self.assertEqual(r.content_type, "image/png")
                        raw = await r.read()
                        self.assertGreater(len(raw), 1000)

        self._run(_check())

    def test_websocket_closed_loop_and_explore(self) -> None:
        import aiohttp

        async def _ws_test() -> None:
            async with aiohttp.ClientSession(trust_env=False) as sess:
                async with sess.get(f"{self.BASE_URL}/api/catalog") as r:
                    cat = await r.json()

                async def _recv_frame(ws, timeout: float = 30.0) -> dict:
                    while True:
                        m = await ws.receive_json(timeout=timeout)
                        if m.get("type") == "loading":
                            continue
                        return m

                async with sess.ws_connect(f"{self.BASE_URL}/ws", max_msg_size=16 * 1024 * 1024) as ws:
                    # Load an Outdoor task with direct agent
                    out_scene = cat["splits"]["outdoor"]["scenes"][0]
                    await ws.send_json({
                        "cmd": "load",
                        "split": "outdoor",
                        "scene_id": out_scene["scene_id"],
                        "task_id": out_scene["tasks"][0]["task_id"],
                        "method": "direct",
                        "show_depth": True,
                    })
                    msg = await _recv_frame(ws, timeout=30)
                    self.assertEqual(msg["type"], "frame", f"Unexpected load response: {msg}")
                    for k in ("left", "front", "right"):
                        self.assertTrue(msg["images"].get(k), f"Missing images.{k}")
                        raw = base64.b64decode(msg["images"][k].split(",")[-1])
                        self.assertGreater(len(raw), 1000)
                    self.assertTrue(msg.get("depth_front"), "Missing depth_front")
                    self.assertGreater(len(base64.b64decode(msg["depth_front"].split(",")[-1])), 1000)

                    init_dist = float(msg["metrics"]["distance_to_goal"])
                    self.assertGreater(init_dist, 1.0)

                    # Step 3 times closed-loop
                    last_msg = msg
                    for _ in range(3):
                        await ws.send_json({"cmd": "step"})
                        last_msg = await _recv_frame(ws, timeout=20)
                        self.assertEqual(last_msg["type"], "frame")
                    self.assertGreaterEqual(int(last_msg["metrics"]["step"]), 3)
                    self.assertLess(float(last_msg["metrics"]["distance_to_goal"]), init_dist)

                    # Free exploration WASD move
                    ego_before = (last_msg["ego"]["x"], last_msg["ego"]["y"])
                    await ws.send_json({"cmd": "explore_move", "dx_fwd": 0.8, "dy_left": 0.0, "dyaw_deg": 15.0})
                    exp_msg = await _recv_frame(ws, timeout=20)
                    self.assertEqual(exp_msg["type"], "frame")
                    moved = math.hypot(
                        exp_msg["ego"]["x"] - ego_before[0],
                        exp_msg["ego"]["y"] - ego_before[1],
                    )
                    self.assertGreater(moved, 0.5)

                    # Teleport test
                    target_xy = msg["ref_path"][len(msg["ref_path"]) // 2]
                    await ws.send_json({"cmd": "teleport", "x": target_xy[0], "y": target_xy[1]})
                    tp_msg = await _recv_frame(ws, timeout=20)
                    self.assertEqual(tp_msg["type"], "frame")
                    self.assertAlmostEqual(tp_msg["ego"]["x"], target_xy[0], places=2)
                    self.assertAlmostEqual(tp_msg["ego"]["y"], target_xy[1], places=2)

                    # Load Indoor & POI scenes to verify cross-split rendering
                    for split in ("indoor", "poi"):
                        sc = cat["splits"][split]["scenes"][0]
                        await ws.send_json({
                            "cmd": "load",
                            "split": split,
                            "scene_id": sc["scene_id"],
                            "task_id": sc["tasks"][0]["task_id"],
                            "method": "direct",
                            "show_depth": False,
                        })
                        smsg = await _recv_frame(ws, timeout=30)
                        self.assertEqual(smsg["type"], "frame", f"Failed loading {split}/{sc['scene_id']}: {smsg}")
                        self.assertTrue(smsg["images"].get("front"))

        self._run(_ws_test())


if __name__ == "__main__":
    unittest.main(verbosity=2)
