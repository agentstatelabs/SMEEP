"""Tests for `smeep aggregate`, which builds the data behind the results page."""

import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from smeep_runner import aggregate, cli

REPO = Path(__file__).resolve().parent.parent

PLAN = """\
schema_version: "1"
plan: {id: demo, version: "2", title: Demo plan, description: "  A demo.  "}
tests:
  - {id: t1-ping, tier: 1, name: Ping, mode: infer, prompt: hi, checks: [{kind: contains, value: pong}]}
"""


def result(version: str, **extra) -> dict:
    return {
        "schema_version": "2",
        "result_id": str(uuid.uuid4()),
        "submitted_at": "2026-12-14T12:00:00Z",
        "plan": {"id": "demo", "version": version},
        "submitter": {"github": "someone"},
        "hardware": {"fingerprint": "orin-nano-8gb-cuda", "board": "Jetson"},
        "runtime": {"name": "ollama", "version": "0.20.5", "endpoint": "http://private-host:11434"},
        "model": {"id": "qwen3:4b-instruct"},
        "smeep_version": "git:abc",
        "runs": [{"test_id": "t1-ping", "status": "PASS", "duration_ms": 120}],
        "summary": {"passes": 1, "fails": 0, "eligible": 1, "score": "1/1", "by_tier": {"1": "1/1"}},
        **extra,
    }


class AggregateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(REPO / "schemas", self.root / "schemas")
        (self.root / "plans").mkdir()
        (self.root / "plans" / "demo.yaml").write_text(PLAN)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, r: dict, path: Path | None = None) -> Path:
        path = path or cli.canonical_result_path(r, self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(r))
        return path

    def test_collects_and_marks_older_versions(self):
        self.put(result("2"))
        self.put(result("1", submitted_at="2026-06-01T00:00:00Z"))
        doc, problems = aggregate.collect(self.root)
        self.assertEqual(problems, [])
        self.assertEqual([r["plan_version"] for r in doc["runs"]], ["2", "1"])  # newest first
        self.assertEqual([r["current"] for r in doc["runs"]], [True, False])
        self.assertEqual(doc["plans"]["demo"]["tests"][0]["name"], "Ping")
        self.assertEqual(doc["plans"]["demo"]["description"], "A demo.")

    def test_drops_the_endpoint(self):
        self.put(result("2"))
        doc, _ = aggregate.collect(self.root)
        self.assertNotIn("endpoint", doc["runs"][0]["runtime"])
        self.assertNotIn("private-host", json.dumps(doc))

    def test_reports_what_it_skips(self):
        good = result("2")
        self.put(good)
        misfiled = result("2")
        wrong = self.root / "results/demo/v2/some-other-board/qwen3-4b-instruct/2026-12-14-x-1.json"
        self.put(misfiled, wrong)
        broken = self.root / "results/demo/v2/orin-nano-8gb-cuda/qwen3-4b-instruct/broken.json"
        broken.write_text("{not json")
        doc, problems = aggregate.collect(self.root)
        self.assertEqual([r["result_id"] for r in doc["runs"]], [good["result_id"]])
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("broken.json" in p for p in problems))
        self.assertTrue(any("some-other-board" in p for p in problems))

    def test_real_repo_aggregates_cleanly(self):
        doc, problems = aggregate.collect(REPO)
        self.assertEqual(problems, [])
        self.assertIn("tool-ladder", doc["plans"])


if __name__ == "__main__":
    unittest.main()
