"""Contract tests for agent handoff. Never read a real provider or call a remote service."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from flow import agent
from flow.journal import read, write

ROOT = agent.ROOT
PACK = ROOT / agent.DEMO


class HandoffTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.enterContext(patch.object(agent, "ROOT", self.root))
        self.enterContext(patch.object(agent, "DEMO", str(PACK)))
        self.enterContext(patch.dict(os.environ, {
            "CODERELAY_2_API_KEY": "", "FLOW_PROVIDERS": str(self.root / "missing.env")
        }))
        self.sdk = self.enterContext(patch("flow.claude.complete", side_effect=AssertionError("Unexpected SDK call")))
        self.search = self.enterContext(patch("flow.survey.search", side_effect=AssertionError("Unexpected HTTP")))

    def request(self, **fields):
        path = self.root / "request.json"
        write(path, {"task": "study", "pack": str(PACK), **fields})
        return path

    def call(self, *argv, code=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["ra", *map(str, argv)]), redirect_stdout(out), redirect_stderr(err):
            actual = agent.main()
        self.assertEqual(actual, code, (out.getvalue(), err.getvalue()))
        self.assertNotIn("never-print-the-value", out.getvalue() + err.getvalue())
        return json.loads(out.getvalue())

    def test_preflight_reads_no_split_and_makes_no_study(self):
        forbidden = {PACK.parent / f"{part}.json" for part in ("dev", "validation", "pilot", "test")}
        original = Path.open

        def checked(path, *args, **kwargs):
            self.assertNotIn(path.resolve(), forbidden)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", checked), patch("flow.claude.credential", side_effect=AssertionError):
            self.assertEqual(self.call()["status"], "ready")
            actual = self.call("check", self.request())
        self.assertEqual(actual["engine"], "local")
        self.assertEqual(actual["mode"], "semi")
        self.assertFalse((self.root / "runs").exists())
        self.assertEqual(actual["tasks"]["test"], 10)
        self.assertFalse(actual["api"]["required"])

    def test_preflight_reports_missing_and_configured_without_live_request(self):
        request = self.request(engine="claude")
        self.assertEqual(self.call("run", request, code=1)["status"], "missing_api")
        self.assertFalse((self.root / "runs").exists())
        providers = self.root / "providers.env"
        write(providers, "CODERELAY_2_API_KEY=never-print-the-value")
        with patch.dict(os.environ, {"FLOW_PROVIDERS": str(providers)}):
            result = self.call("check", request)
        self.assertTrue(result["api"]["configured"])
        self.assertFalse(result["api"]["connection_tested"])
        self.sdk.assert_not_called()

    def test_bad_request_fields_are_not_echoed_or_executed(self):
        for fields in ({"api_key": "never-print-the-value"}, {"mode": "never-print-the-value"},
                       {"name": "../escape"}, {"max_calls": 0}, {"rounds": True}):
            self.assertEqual(self.call("run", self.request(**fields), code=1)["status"], "error")
        self.assertEqual(self.call("run", self.request(pack=str(ROOT / "examples/labels.json")),
                                   code=1)["status"], "error")
        self.assertFalse((self.root / "runs").exists())

    def test_calibrated_is_not_a_full_study(self):
        data = self.call("demo")
        self.assertTrue(data["verified"])
        self.assertEqual(data["status"], "calibrated")
        self.assertIn("calibration.json", data["artifacts"])
        self.assertNotIn("results.json", data["artifacts"])
        self.assertFalse((Path(data["study"]) / "images").exists())
        self.assertEqual(self.call("resume", data["study"])["calls"], data["calls"])

    def test_resume_does_not_approve_or_overwrite(self):
        request = self.request(name="review")
        result = self.call("run", request)
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["gate"], "scope")
        frozen = read(Path(result["state"]))
        self.assertEqual(self.call("resume", result["study"])["next"], "human_review")
        self.assertEqual(self.call("run", request, code=1)["status"], "error")
        self.assertEqual(frozen, read(Path(result["state"])))
        self.assertEqual(frozen["approvals"], {})

    def test_bounded_run_returns_resumable_path(self):
        data = self.call("run", self.request(mode="auto", max_calls=1), code=1)
        self.assertEqual(data["status"], "paused")
        self.assertEqual(data["calls"], 1)
        self.assertTrue(self.call("verify", data["study"])["verified"])
        again = self.call("resume", data["study"], code=1)
        self.assertEqual(again["calls"], 1)
        self.assertEqual(again["study"], data["study"])

    def test_survey_routes_to_metadata_without_paid_selection(self):
        self.search.side_effect = None
        self.search.return_value = {"1234.56789v1": {"title": "Example", "summary": "Example.",
                                                     "source": "https://arxiv.org/abs/1234.56789v1"}}
        result = self.call("survey", "digit recognition")
        self.search.assert_called_once_with("digit recognition", 12)
        self.sdk.assert_not_called()
        self.assertEqual(result["papers"], 1)
        self.assertEqual(result["next"], "prepare_pack")
        self.assertTrue(Path(result["artifacts"]["survey.md"]).is_file())
        self.assertNotIn("candidates.json", result["artifacts"])
        self.assertFalse((Path(result["folder"]) / "state.json").exists())
