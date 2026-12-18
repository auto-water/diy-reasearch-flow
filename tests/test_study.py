import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flow import claude
from flow.journal import Study, Stop, read, locked
from flow.pipeline import approve, run
from flow.report import verify
from flow.spec import Pack


class StudyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "run"
        self.pack = read(Path(__file__).parent / "fixtures/labels.json")
        self.ctx = contextlib.redirect_stdout(io.StringIO())
        self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__, None, None, None)

    def study(self, **settings):
        options = dict(max_calls=8, max_evals=1000, engine="offline", mode="auto",
                       model=None, runner=None, rounds=1)
        s = Study(self.root, {**options, **settings})
        s.put("pack.json", Pack.model_validate(self.pack).model_dump())
        return s

    def test_auto(self):
        s = self.study()
        run(s)
        self.assertEqual(s.state["status"], "complete")
        self.assertEqual(len(s.get("analysis.json")["history"]), 4)
        self.assertEqual(set(s.state["approvals"]), {"scope", "question", "design"})
        self.assertEqual(s.state["calls"], [])
        verify(s)
        before = read(self.root / "state.json")
        run(Study(self.root))
        self.assertEqual(before, read(self.root / "state.json"))
        (self.root / "results.json").write_text("{}")
        with self.assertRaises(Stop):
            Study(self.root)

    def test_semi_auto_and_resume(self):
        s = self.study(mode="semi")
        run(s)
        self.assertEqual(s.state["gate"], "scope")
        self.assertEqual(s.state["evaluations"], 0)
        with self.assertRaises(Stop):
            approve(s, "design")
        with self.assertRaises(ValueError):
            approve(s, "scope", {"agents": ["fiction"]})
        approve(s, "scope", {"agents": ["edge"], "reason": "solo"})
        run(s)
        self.assertEqual(s.state["gate"], "question")
        self.assertFalse(s.has("pilot.json"))
        self.assertIn("space", s.get("analysis.json")["failures"])
        approve(s, "question", feedback="isolate mechanism")
        run(s)
        self.assertEqual(s.state["gate"], "design")
        self.assertFalse(s.has("results.json"))
        with self.assertRaises(ValueError):
            approve(s, "design", {"append": ["unknown"]})
        approve(s, "design", {"append": [], "reason": "control"})
        s = Study(self.root)
        run(s)
        self.assertEqual(s.state["status"], "complete")
        self.assertEqual(s.get("frozen.json")["system"]["edits"], ["trim"])
        verify(s)

    def test_budget_and_no_repeated_baseline(self):
        s = self.study(max_evals=14)
        with self.assertRaises(Stop):
            run(s)
        self.assertEqual(s.state["evaluations"], 14)
        self.assertTrue(s.has("trials/base-edge-val.json"))
        s = Study(self.root)
        s.options["max_evals"] = 2000
        run(s)
        self.assertEqual(sum(row.get("name") == "trials/base-edge-val.json"
                             for row in s.state["log"]), 1)
        verify(s)

    def test_no_viable_agents(self):
        for agent in self.pack["agents"]:
            agent["unavailable"] = "no compatible build"
        s = self.study()
        run(s)
        self.assertEqual(s.state["status"], "insufficient")
        self.assertIn("no compatible build", (self.root / "report.md").read_text())
        self.assertFalse(s.has("results.json"))

    def test_bad_split_or_duplicate(self):
        cases = self.pack["benchmarks"][0]["cases"]
        cases[-1]["input"] = cases[0]["input"]
        with self.assertRaises(ValueError):
            Pack.model_validate(self.pack)

    def test_concurrent_writer(self):
        s = self.study()
        with locked(s.path):
            with self.assertRaises(Stop), locked(s.path):
                pass

    def test_sdk_calls_bounded(self):
        s = self.study(engine="claude", max_calls=1)
        with patch.object(claude, "complete", side_effect=claude.ModelError("timeout")):
            with self.assertRaises(claude.ModelError):
                run(s)
        with self.assertRaises(Stop):
            run(Study(self.root))
        self.assertEqual(s.state["calls"][0]["status"], "failed")

    def test_runner_must_confirm_edits(self):
        from flow.evaluate import Unavailable, predict

        with patch("flow.evaluate.subprocess.run") as call:
            call.return_value.stdout = json.dumps(dict(output="hi", loaded=[], trace=[]))
            with self.assertRaises(Unavailable):
                predict("runner", "A", "HI", ["lower"])
            req = json.loads(call.call_args.kwargs["input"])
            self.assertEqual(set(req), {"input", "agent", "edits"})

    def test_negative_pilot(self):
        from flow.pipeline import pilot

        for case in self.pack["benchmarks"][0]["cases"]:
            if case["split"] == "pilot":
                case["target"] = case["input"].strip()
        s = self.study()
        result = pilot(s, Pack.model_validate(self.pack), {"initial": {"edge": ["trim"]}}, {"edit": "upper"})
        self.assertEqual(result["verdict"], "refuted")
        self.assertLess(result["evidence"]["edge"]["delta"], 0)

    def test_cached_survey_and_citation(self):
        from flow.survey import parse, validate, survey

        papers = parse(b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                       b'<id>http://arxiv.org/abs/1234.56789v1</id><title>Example</title>'
                       b'<summary>Agent</summary></entry></feed>')
        with patch("flow.survey.search", return_value=papers) as search:
            survey(self.root, "demo", 5, "metadata")
            survey(self.root, "demo", 5, "metadata")
            search.assert_called_once()
        data = dict(candidates=[dict(paper="absent", name="X", role="baseline", evidence="test")], gaps="test")
        with self.assertRaises(ValueError):
            validate(data, papers)
        data["candidates"][0]["paper"] = "1234.56789v1"
        self.assertEqual(validate(data, papers), data)

    def test_no_leak_into_researcher(self):
        s = self.study(engine="claude")
        replies = [
            {"agents": ["edge"], "reason": "sample"},
            {"choose": {"gepa-edge": "upper", "grasp-edge": "upper"}, "why": "errors"},
            {"edit": "upper", "rq": "transfer", "explanation": "shared", "alternative": "noise"},
            {"agent": "edge", "append": ["upper"], "reason": "pilot"},
        ]

        async def mock_model(task, data):
            for sample in self.pack["benchmarks"][0]["cases"]:
                if sample["split"] == "test":
                    self.assertNotIn(sample["input"], json.dumps(data, ensure_ascii=False))
            return replies.pop(0), {"usd_estimate": 0}

        with patch.object(claude, "complete", side_effect=mock_model):
            run(s)
        self.assertEqual(s.state["status"], "complete")
        self.assertFalse(replies)
        verify(s)
