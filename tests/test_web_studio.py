"""End-to-end verification tests for the CoaP Interactive Web Testing Studio."""
from __future__ import annotations

import asyncio
import json
import unittest

import aiohttp


STUDIO_URL = "http://127.0.0.1:8790"


class TestCoaPWebStudio(unittest.TestCase):
    def test_rest_and_live_rendered_websocket(self) -> None:
        async def _run() -> None:
            timeout = aiohttp.ClientTimeout(total=120)
            async with aiohttp.ClientSession(timeout=timeout) as sess:
                # 1. Index HTML
                async with sess.get(f"{STUDIO_URL}/") as r:
                    self.assertEqual(r.status, 200)
                    html = await r.text()
                    self.assertIn("AL_Walker", html)
                    self.assertIn("bev-canvas", html)

                # 2. Live backend status (UE5 + vLLM + evolution report)
                async with sess.get(f"{STUDIO_URL}/api/status") as r:
                    self.assertEqual(r.status, 200)
                    st = await r.json()
                    self.assertTrue(st["render_online"], f"UE5 offline: {st}")
                    self.assertTrue(st["vlm_online"], f"vLLM offline: {st}")

                # 3. Episodes catalog & evolved skill registry
                async with sess.get(f"{STUDIO_URL}/api/episodes") as r:
                    eps = await r.json()
                    self.assertGreater(len(eps["native_social"]), 20)
                async with sess.get(f"{STUDIO_URL}/api/skills") as r:
                    sk = await r.json()
                    self.assertGreaterEqual(sk["version"], 1)
                    self.assertGreaterEqual(len(sk["skills"]), 8)

                # 4. Live AST Sandbox Guard on /api/skill/save
                async with sess.post(
                    f"{STUDIO_URL}/api/skill/save",
                    json={"name": "BadSkill", "priority": 50, "source_code": "import os\ndef apply_skill(api):\n    return True\n"},
                ) as r:
                    self.assertEqual(r.status, 400)
                    body = await r.json()
                    self.assertIn("AST Sandbox Rejected", body["error"])

                # 5. Live WebSocket session with REAL UE5 RGB + Depth + BEV Vector Field
                async with sess.ws_connect(f"ws://127.0.0.1:8790/ws") as ws:
                    await ws.send_json(
                        {
                            "cmd": "load",
                            "episode_id": "native-01-s10",
                            "robot_id": "go2",
                            "mode": "code-only",
                            "use_render": True,
                            "ticks": 2,
                        }
                    )
                    frame0 = await ws.receive_json(timeout=60)
                    self.assertEqual(frame0["type"], "frame")
                    self.assertTrue(frame0["rendered"])
                    self.assertTrue(frame0["rgb_b64"] and len(frame0["rgb_b64"]) > 2000)
                    self.assertTrue(frame0["depth_b64"] and len(frame0["depth_b64"]) > 500)
                    tele = frame0["telemetry"]
                    self.assertIn("field_arrows", tele)
                    self.assertGreater(len(tele["field_arrows"]), 20)
                    self.assertGreater(len(tele["streamline"]), 1)
                    self.assertIn("def apply_skill", tele["policy"]["source_code"])

                    # Step twice and verify motion + telemetry
                    for _ in range(2):
                        await ws.send_json({"cmd": "step"})
                        fr = await ws.receive_json(timeout=30)
                        self.assertEqual(fr["type"], "frame")
                        self.assertTrue(fr["rgb_b64"])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
