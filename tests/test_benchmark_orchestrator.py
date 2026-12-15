"""Regression checks for resumable policies and rendered CityNav work queues."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.benchmark_orchestrator import partition_rendered_work
from scripts.benchmark_sources import _LEGACY_REPORTER, policy_fingerprint
from scripts.run_abotn_benchmark import show_progress


class BenchmarkOrchestratorTests(unittest.TestCase):
    def test_native_map_loading_and_no_lost_tasks(self):
        native = [{"id": i, "sceneId": "large" if i < 8 else "small",
                   "backend": "native", "maxSeconds": 10} for i in range(10)]
        ue = [{"id": 10 + i, "backend": "synthetic", "maxSeconds": 5} for i in range(4)]
        shards, queue = partition_rendered_work(native + ue, 4)
        self.assertEqual(queue, ue)
        self.assertEqual(sorted(len(s) for s in shards), [0, 2, 4, 4])
        self.assertTrue(all(len({e["sceneId"] for e in s}) <= 1 for s in shards))
        # Also cover resumes, when one backend or a small subset remains.
        for sample in (native + ue, native, ue, native[:2] + ue[:1], native[:1]):
            for n in range(1, len(sample) + 2):
                shards, queue = partition_rendered_work(sample, n)
                self.assertEqual(len(shards), min(n, len(sample)))
                self.assertCountEqual([e["id"] for s in shards + [queue] for e in s],
                                      [e["id"] for e in sample])
                if len(shards) == 1:
                    self.assertFalse(queue)
                if not queue:
                    self.assertTrue(all(shards))

    def test_budget_takes_priority_over_episode_count(self):
        eps = [{"sceneId": "long", "backend": "native", "maxSeconds": seconds}
               for seconds in [1, 1, 1, 3]]
        shards, queue = partition_rendered_work(eps, 2)
        self.assertFalse(queue)
        self.assertEqual([sum(e["maxSeconds"] for e in s) for s in shards], [3, 3])

    def test_only_offline_reporter_can_change_on_resume(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            nav = base / "nav_cap"
            (nav / "eval").mkdir(parents=True)
            policy, scorer = nav / "policy.py", nav / "eval" / "benchmark_metrics.py"
            for root in (base, nav):
                policy.write_text("policy")
                scorer.write_text("report")
                paths = [policy, scorer]
                old = sha256()
                for path, digest in [(scorer, _LEGACY_REPORTER), (policy, sha256(b"policy").digest())]:
                    old.update(path.relative_to(root).as_posix().encode() + b"\0" + digest)
                previous = old.hexdigest()
                current = policy_fingerprint(root, paths)
                scorer.write_text("updated report")
                self.assertEqual(policy_fingerprint(root, paths), current)
                self.assertEqual(policy_fingerprint(root, paths, previous), previous)
                policy.write_text("changed policy")
                self.assertNotEqual(policy_fingerprint(root, paths, previous), previous)
                self.assertNotEqual(policy_fingerprint(root, paths), current)

    def test_abotn_progress_ignores_partial_or_unrelated_results(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = base / "indoor" / "hall"
            row = {"episode_id": "hall", "task_id": "a", "status": "stop", "metrics": {"success": False}}
            files = {"a": json.dumps(row), "b": "{", "c": json.dumps(row),
                     "d": json.dumps(dict(row, task_id="d", status="running")),
                     "extra": json.dumps(dict(row, task_id="extra"))}
            for key, raw in files.items():
                (folder / key).mkdir(parents=True)
                (folder / key / "result.json").write_text(raw)
            output = StringIO()
            with redirect_stdout(output):
                show_progress(base, [("indoor", "hall", ("a", "b", "c", "d", "e"))])
            self.assertIn("1/5 tasks  0/1 scenes", output.getvalue())
            self.assertIn("4 pending", output.getvalue())
            self.assertEqual({f.parent.name: f.read_text() for f in base.rglob("result.json")}, files)
            self.assertFalse((base / "_logs").exists())
