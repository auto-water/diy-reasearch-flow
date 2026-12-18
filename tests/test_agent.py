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
from zipfile import ZipFile

from flow import __main__ as flow
from flow import agent, workspace
from flow.journal import Stop, Study, read, write
from tests.test_workspace import selection_metadata

ROOT = agent.ROOT
PACK = ROOT / "tests/fixtures/optical/pack.json"


class HandoffTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.enterContext(patch.object(agent, "ROOT", self.root))
        self.workspace = self.root / "runs/selection"
        self.enterContext(patch.dict(os.environ, {
            "CODERELAY_2_API_KEY": "", "FLOW_PROVIDERS": str(self.root / "missing.env")
        }))
        self.sdk = self.enterContext(patch("flow.claude.complete", side_effect=AssertionError("Unexpected SDK call")))
        self.search = self.enterContext(patch("flow.survey.search", side_effect=AssertionError("Unexpected HTTP")))

    def request(self, **fields):
        path = self.root / "request.json"
        write(path, {"task": "study", "workspace": "runs/selection", "pack": str(PACK), **fields})
        return path

    def pending(self):
        result = self.call("init", "metadata test", "--name", "selection")
        write(Path(result["selection"]), selection_metadata())
        return self.call("review", self.workspace)

    def confirm_metadata(self):
        reply = "确认 " + self.pending()["revision"]
        return self.call("confirm", self.workspace, "--reply", reply)

    def isolated_engine(self):
        # Only the downstream engine tests below use the legacy regression fixture.
        self.confirm_metadata()
        self.enterContext(patch("flow.workspace.check_pack"))

    def call(self, *argv, code=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["ra", *map(str, argv)]), redirect_stdout(out), redirect_stderr(err):
            actual = agent.main()
        self.assertEqual(actual, code, (out.getvalue(), err.getvalue()))
        self.assertNotIn("never-print-the-value", out.getvalue() + err.getvalue())
        return json.loads(out.getvalue())

    def test_fresh_agent_and_legacy_requests_start_with_research(self):
        with patch("flow.claude.credential", side_effect=AssertionError):
            self.assertEqual(self.call()["status"], "research_required")
            self.assertEqual(self.call("check")["next"], "research_open_sources")
            path = self.request()
            self.assertEqual(self.call("run", path)["status"], "research_required")
            write(path, {"task": "study", "mode": "auto", "pack": str(PACK)})
            self.assertEqual(self.call("run", path)["gate"], "selection")
        self.assertFalse((self.root / "runs").exists())
        self.assertEqual(self.call("init", "study", "--name", "../escape", code=1)["gate"], "selection")
        self.sdk.assert_not_called()
        self.search.assert_not_called()

    def test_existing_pack_auto_and_resume_do_not_imply_consent(self):
        pending = self.pending()
        with patch("flow.claude.credential", side_effect=AssertionError), patch.object(agent, "start", side_effect=AssertionError):
            for action in ("run", "check"):
                for mode in ("semi", "auto"):
                    job = self.request(mode=mode, engine="claude", pack="not-installed.json")
                    self.assertEqual(self.call(action, job), pending)
            for action in ("resume", "status", "verify"):
                self.assertEqual(self.call(action, self.workspace), pending)
        with patch.object(sys, "stdin", io.StringIO("确认 " + pending["revision"])):
            self.assertEqual(self.call("confirm", self.workspace, code=1)["status"], "error")
        self.assertEqual(self.call("confirm", self.workspace, "--reply", "yes", code=1)["gate"], "selection")
        self.assertFalse((self.workspace / "confirmation.json").exists())
        self.assertEqual(list((self.root / "runs").iterdir()), [self.workspace])

    def test_low_level_run_checks_selection_before_any_pack_access(self):
        self.pending()
        with patch.object(flow, "read", side_effect=AssertionError):
            with self.assertRaisesRegex(workspace.SelectionError, "Waiting"):
                flow.main(["run", str(self.root / "study"), "--workspace", str(self.workspace),
                           "--pack", "missing.json", "--mode", "auto"])
        self.assertFalse((self.root / "study").exists())
        for flag in ("--workspace", "--pack"):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                flow.arguments(["run", "new", flag, "value"])

    def test_legacy_study_can_be_read_but_not_executed(self):
        path = self.root / "old"
        study = Study(path, dict(engine="offline", mode="semi"))
        self.assertEqual(self.call("status", path)["gate"], "selection")
        with patch("flow.report.verify", autospec=True) as verify:
            self.assertTrue(self.call("verify", path)["verified"])
            verify.assert_called_once()
        for command in (["resume"], ["approve", "scope"], ["predict", "input"]):
            with self.assertRaisesRegex(workspace.SelectionError, "Legacy"):
                flow.main([command[0], str(path), *command[1:]])
        self.assertEqual(study.state, read(path / "state.json"))

    def test_fixture_is_not_a_research_fallback_even_after_confirmation(self):
        self.confirm_metadata()
        failed = self.call("run", self.request(pack="missing.json"), code=1)
        self.assertIn("docs/reproduction.md", failed["error"])
        for path in (PACK, ROOT / "tests/fixtures/labels.json"):
            with self.assertRaises(workspace.SelectionError):
                flow.main(["run", str(self.root / "study"), "--workspace", str(self.workspace),
                           "--pack", str(path)])
        self.assertEqual(self.call("run", self.request(mode="auto"), code=1)["gate"], "selection")
        self.assertEqual(list((self.root / "runs").iterdir()), [self.workspace])

    def test_confirmed_native_work_has_no_pack_or_sdk_requirement(self):
        with patch("flow.agent.with_dependencies", side_effect=AssertionError):
            confirmed = self.confirm_metadata()
            self.assertEqual(confirmed["next"], "reproduce_upstream")
            self.assertFalse(self.call("verify", self.workspace)["file_hashes_checked"])
            for name in ("recipe", "log", "lock"):
                write(self.workspace / name, "unit test file " + name)
            pair = (self.workspace, "b", "d")
            self.call("record", *pair, "--blocked", "dependency unavailable")
            self.call("record", *pair, "--recipe", "recipe", "--log", "log", "--file", "lock")
            actual = self.call("verify", self.workspace)
            self.assertEqual({i["status"] for i in actual["records"]}, {"blocked", "evidence_recorded"})
            self.assertTrue(actual["file_hashes_checked"])
            self.assertEqual(actual["files_checked"], 3)
            write(self.workspace / "log", "changed")
            self.assertEqual(self.call("resume", self.workspace, code=1)["status"], "error")

    def test_transfer_only_includes_reviewed_metadata_and_registered_files(self):
        pending = self.pending()
        archive = self.root / "transfer.zip"
        self.assertEqual(self.call("handoff", self.workspace, "--output", archive), pending)
        self.assertFalse(archive.exists())
        self.call("confirm", self.workspace, "--reply", "确认 " + pending["revision"])
        for name in ("env/recipe", "logs/first", "env/deps.lock", ".env", "unrelated"):
            write(self.workspace / name, "test " + name)
        self.call("record", self.workspace, "b", "d", "--recipe", "env/recipe",
                  "--log", "logs/first", "--file", "env/deps.lock")
        preview = self.call("handoff", self.workspace)
        self.assertFalse(archive.exists())
        self.assertNotIn(".env", preview["files"])
        self.assertNotIn("unrelated", preview["files"])
        self.assertIn("env/deps.lock", preview["files"])
        transfer = self.call("handoff", self.workspace, "--output", archive)
        with ZipFile(transfer["archive"]) as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertEqual(bundle.namelist(), ["selection/" + name for name in preview["files"]])
            bundle.extractall(self.root / "second")
        copied = self.call("verify", self.root / "second/selection")
        self.assertTrue(copied["file_hashes_checked"])
        self.assertEqual(copied["revision"], pending["revision"])
        self.assertEqual(len(copied["records"]), 1)
        self.assertEqual(self.call("handoff", self.workspace, "--output", archive, code=1)["error"],
                         "FileExistsError")
        self.call("record", self.workspace, "b", "d", "--recipe", "env/recipe", "--log", "logs/first",
                  "--file", ".env")
        self.assertEqual(self.call("handoff", self.workspace, code=1)["status"], "error")

    def test_preflight_reads_no_split_and_makes_no_study(self):
        self.isolated_engine()
        forbidden = {PACK.parent / f"{part}.json" for part in ("dev", "validation", "pilot", "test")}
        original = Path.open

        def checked(path, *args, **kwargs):
            self.assertNotIn(path.resolve(), forbidden)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", checked), patch("flow.claude.credential", side_effect=AssertionError):
            actual = self.call("check", self.request())
        self.assertEqual(actual["engine"], "local")
        self.assertEqual(actual["mode"], "semi")
        self.assertEqual(list((self.root / "runs").iterdir()), [self.workspace])
        self.assertEqual(actual["tasks"]["test"], 10)
        self.assertFalse(actual["api"]["required"])

    def test_preflight_reports_missing_and_configured_without_live_request(self):
        self.isolated_engine()
        request = self.request(engine="claude")
        self.assertEqual(self.call("run", request, code=1)["status"], "missing_api")
        self.assertEqual(list((self.root / "runs").iterdir()), [self.workspace])
        providers = self.root / "providers.env"
        write(providers, "CODERELAY_2_API_KEY=never-print-the-value")
        with patch.dict(os.environ, {"FLOW_PROVIDERS": str(providers)}):
            result = self.call("check", request)
        self.assertTrue(result["api"]["configured"])
        self.assertFalse(result["api"]["connection_tested"])
        self.sdk.assert_not_called()

    def test_bad_request_fields_are_not_echoed_or_executed(self):
        self.confirm_metadata()
        for fields in ({"api_key": "never-print-the-value"}, {"mode": "never-print-the-value"},
                       {"name": "../escape"}, {"max_calls": 0}, {"rounds": True}):
            self.assertEqual(self.call("run", self.request(**fields), code=1)["status"], "error")
        self.assertEqual(self.call("run", self.request(pack=str(ROOT / "tests/fixtures/labels.json")),
                                   code=1)["status"], "error")
        self.assertEqual(list((self.root / "runs").iterdir()), [self.workspace])

    def test_calibrated_is_not_a_full_study(self):
        self.isolated_engine()
        data = self.call("run", self.request(engine="offline"))
        self.assertTrue(data["verified"])
        self.assertEqual(data["status"], "calibrated")
        self.assertIn("calibration.json", data["artifacts"])
        self.assertNotIn("results.json", data["artifacts"])
        self.assertFalse((Path(data["study"]) / "images").exists())
        self.assertEqual(self.call("resume", data["study"])["calls"], data["calls"])

    def test_resume_does_not_approve_or_overwrite(self):
        self.isolated_engine()
        request = self.request(name="review")
        result = self.call("run", request)
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["gate"], "scope")
        self.assertIn("upstream.json", result["artifacts"])
        frozen = read(Path(result["state"]))
        self.assertEqual(self.call("resume", result["study"])["next"], "human_review")
        self.assertEqual(self.call("run", request, code=1)["status"], "error")
        self.assertEqual(frozen, read(Path(result["state"])))
        self.assertEqual(frozen["approvals"], {})

    def test_bounded_run_returns_resumable_path(self):
        self.isolated_engine()
        data = self.call("run", self.request(mode="auto", max_calls=1), code=1)
        self.assertEqual(data["status"], "paused")
        self.assertEqual(data["calls"], 1)
        self.assertTrue(self.call("verify", data["study"])["verified"])
        again = self.call("resume", data["study"], code=1)
        self.assertEqual(again["calls"], 1)
        self.assertEqual(again["study"], data["study"])
        draft = self.workspace / "selection.json"
        write(draft, {**read(draft), "comparison": "changed"})
        self.assertEqual(self.call("resume", data["study"], code=1)["gate"], "selection")
        self.assertTrue(self.call("verify", data["study"])["verified"])

    def test_survey_routes_to_metadata_without_paid_selection(self):
        self.search.side_effect = None
        self.search.return_value = {"1234.56789v1": {"title": "Example", "summary": "Example.",
                                                     "source": "https://arxiv.org/abs/1234.56789v1"}}
        result = self.call("survey", "digit recognition")
        self.search.assert_called_once_with("digit recognition", 12)
        self.sdk.assert_not_called()
        self.assertEqual(result["papers"], 1)
        self.assertEqual(result["next"], "research_open_sources")
        self.assertEqual(read(Path(result["selection"]))["baselines"], [])
        self.assertEqual(self.call("status", result["workspace"])["status"], "research_required")
        self.assertTrue(Path(result["artifacts"]["survey.md"]).is_file())
        self.assertNotIn("candidates.json", result["artifacts"])
        self.assertFalse((Path(result["folder"]) / "state.json").exists())

    def test_repeated_searches_are_independent_and_do_not_admit_projects(self):
        self.call("init", "metadata test", "--name", "selection")
        self.search.side_effect = [{}, {}, OSError("unavailable")]
        results = [self.call("survey", topic, "--workspace", self.workspace) for topic in ("one", "two")]
        self.assertNotEqual(results[0]["folder"], results[1]["folder"])
        failed = self.call("survey", "three", "--workspace", self.workspace, code=1)
        self.assertEqual(failed["next"], "research_open_sources")
        self.assertEqual(self.call("status", self.workspace)["status"], "research_required")
        self.sdk.assert_not_called()
