"""Offline validation of v2 admission, isolation, accounting and measurement."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from flow import claude
from flow.episodes import ledger, protocol, worker
from flow.episodes.metrics import contrasts, score, summary
from flow.episodes.native import screen
from flow.episodes.replay import replay
from flow.episodes.report import verify
from flow.episodes.run import episode, materialize
from flow.episodes.spec import EpisodePack, runtime_lock, sha, snapshot, variant
from flow.journal import Stop, Study, read
from flow.pipeline import approve

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "tests/fixtures/optical/pack.json"


def local_job(job, path):
    return worker.execute(job, lambda _: None)


class EpisodeTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name)
        self.raw = read(PACK)
        self.pack = EpisodePack.model_validate(self.raw)
        self.files = snapshot(PACK.parent, self.pack)
        self.bench, self.task = self.pack.tasks("dev")[0]
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def create(self, name="study", **opts):
        options = dict(mode="auto", engine="local", rounds=1, budget={}, max_calls=None,
                       max_evals=None, runner=None, pack=PACK, study=self.folder / name)
        return protocol.create(SimpleNamespace(**{**options, **opts}), self.raw)

    def run_one(self, files=None, study=None):
        s = study or self.create()
        image = materialize(s, self.pack, "dev")[self.task.id]
        arm = variant(self.pack, s.state["lock"], "solo", ["retain"])
        return episode(s, self.pack, files or self.files, arm, "dev", "solo", self.bench,
                       self.task, self.pack.seeds[0], image)

    def test_admission(self):
        b = self.raw["benchmarks"][0]
        changes = [(b, "license_checked", False), (b, "reproducible", False),
                   (b, "protocol", " "), (b, "success_check", ""),
                   (b["tasks"][-1], "goal", ""), (b["tasks"][-1], "repeats", 1),
                   (b["tasks"][-1], "id", b["tasks"][0]["id"]),
                   (b["tasks"][-1], "input_digest", b["tasks"][0]["input_digest"]),
                   (b["tasks"][-1]["target_env"], "sha256", "moving tag"),
                   (self.raw, "seeds", [1, 1, 2]), (self.raw["agents"][2], "harness", " "),
                   (self.raw["agents"][2]["model"], "fine_tuned_from", None),
                   (self.raw, "optimizers", ["unknown"]), (self.raw["agents"][1], "stages", ["one"])]
        for obj, key, value in changes:
            with self.subTest(field=key), patch.dict(obj, {key: value}):
                with self.assertRaises(ValueError):
                    EpisodePack.model_validate(self.raw)
        b["tasks"].pop()
        with self.assertRaises(ValueError):
            EpisodePack.model_validate(self.raw)

    def test_changed_version(self):
        def stamp(pack, files):
            return variant(pack, runtime_lock(pack, files), "solo", ["retain"])["version"]
        version = stamp(self.pack, self.files)
        for file in ("base.json", "memory.json", "solo.js", "model.js", "environment.js", "score.js",
                     self.pack.arm("solo").framework.bundle):
            with self.subTest(file=file):
                self.assertNotEqual(version, stamp(self.pack, {**self.files, file: self.files[file] + " "}))
        self.pack.seeds.reverse()
        self.assertNotEqual(version, stamp(self.pack, self.files))
        self.pack.arm("solo").framework.sha256 = "a" * 64
        with self.assertRaisesRegex(ValueError, "Framework checksum"):
            snapshot(PACK.parent, self.pack)

    def test_skill_trace(self):
        self.raw["interventions"][0]["kind"] = "skill"
        self.pack = EpisodePack.model_validate(self.raw)
        s = self.create()
        output = self.run_one(study=s)
        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["transcript"][-1]["skills"], {"retain": sha(self.files["memory.json"])})
        verify(s)
        ignores_file = self.files["solo.js"].replace('readSkill("retain")', """'{"capacity":2}'""")
        row = self.run_one({**self.files, "solo.js": ignores_file}, self.create("unused"))
        self.assertEqual(row["reason"], "no_skill_trace")

    def test_classifier_receipt(self):
        receipt = {"model": claude.MODEL, "tokens": {"input_tokens": 10, "output_tokens": 4}}
        with patch("flow.claude.complete", return_value=({"digit": 6}, receipt)) as complete:
            actual, usage = worker.classify({"pixels": [1] * 64, "extra": "private"}, 3)
            self.assertEqual(actual, {"model": claude.MODEL, "digit": 6, "tokens": 14})
            self.assertEqual(receipt, usage)
            self.assertEqual(complete.call_args.args[1], {"pixels": [1] * 64})
            for invalid in ([True] * 64, [-1] * 64, [17] * 64, [0] * 63):
                with self.assertRaises(worker.Failure):
                    worker.classify({"pixels": invalid}, 1)
            self.assertEqual(complete.call_count, 1)
            for wrong in ({"model": "other"}, {"tokens": {}}, {"tokens": {"input_tokens": -2}}):
                complete.return_value = ({"digit": 6}, {**receipt, **wrong})
                with self.assertRaises((worker.Failure, claude.ModelError)):
                    worker.classify({"pixels": [1] * 64}, 3)

    def test_closed_calibration_cannot_be_extended(self):
        s = self.create(engine="offline")
        with patch("flow.episodes.run.invoke", side_effect=local_job):
            protocol.run(s)
        self.assertEqual(s.state["status"], "calibrated")
        self.assertFalse((s.path / "images").exists())
        with self.assertRaises(Stop):
            ledger.extend(s, {"episodes": 12345}, None)
        self.assertEqual(s.state["limits"], s.state["initial_limits"])
        verify(s)

    def test_neutral_behavior_change_stops_study(self):
        files = dict(self.files)
        files["solo.js"] = files["solo.js"].replace("const digit = observation.model_response.digit;",
                                                     "const digit = capacity;")
        with patch("flow.episodes.protocol.snapshot", return_value=files):
            s = self.create()
        with patch("flow.episodes.run.invoke", side_effect=local_job):
            with self.assertRaisesRegex(Stop, "Neutral check failed"):
                protocol.run(s)
        self.assertEqual(s.state["status"], "invalid")
        self.assertFalse(s.get("calibration.json")["passed"])
        self.assertFalse((s.path / "images").exists())
        verify(s)

    def test_optimizer_sees_dev_failures_only(self):
        s = self.create(engine="claude", max_calls=1)
        usage = {"model": claude.MODEL, "tokens": {"input_tokens": 50, "output_tokens": 8}}
        dev = [dict(status="ok", metrics={"goal": success}, transcript=[{"text": text}], artifacts={})
               for success, text in [(0, "failure"), (1, "success")]]
        dev.append(dict(status="env_unreachable", transcript=[{"text": "unmeasured"}]))
        with patch("flow.claude.complete", return_value=({"edit": "retain"}, usage)) as complete:
            for _ in range(2):
                self.assertEqual(protocol.propose(s, self.pack, "ordered", "solo", dev, [], 0), "retain")
            complete.assert_awaited_once()
            serialized = json.dumps(complete.call_args.args[1])
            self.assertIn("failure", serialized)
            for forbidden in ("unmeasured", "success", "test.json", self.pack.tasks("test")[0][1].id):
                self.assertNotIn(forbidden, serialized)
            with self.assertRaisesRegex(Stop, "max-calls"):
                self.run_one(study=s)
        self.assertEqual(ledger.totals(s.state)["optimizer_tokens"], claude.REQUEST_TOKENS)
        verify(s)

    def test_live_model_is_opt_in_and_metered(self):
        self.raw["agents"] = [self.raw["agents"][0]]
        self.raw["agents"][0]["model"] = {"name": claude.MODEL, "provider": "claude_digit"}
        self.raw["episode"]["tokens"] = claude.REQUEST_TOKENS
        self.raw["budget"]["agent_tokens"] = claude.REQUEST_TOKENS
        self.pack = EpisodePack.model_validate(self.raw)
        with self.assertRaisesRegex(Stop, "explicit"):
            self.create()
        with patch("flow.claude.credential", return_value="mock-not-a-key"):
            s = self.create(engine="claude")
        usage = {"model": claude.MODEL, "tokens": {"input_tokens": 40, "output_tokens": 8}}
        with patch("flow.claude.complete", return_value=({"digit": 3}, usage)) as complete:
            with patch("flow.episodes.run.invoke", side_effect=local_job):
                measured = self.run_one(study=s)
                self.assertEqual(measured["status"], "ok")
                self.assertEqual(measured["usage"]["tokens"], 48)
                self.assertEqual(measured["receipts"], [usage])
                self.assertNotIn("mock-not-a-key", json.dumps(measured))
            verify(s)
            complete.assert_awaited_once()

    def test_replay_rejects_fabricated_success(self):
        s = self.create()
        row = self.run_one(study=s)
        image = materialize(s, self.pack, "dev")[self.task.id]
        row["artifacts"]["reached"] = not row["artifacts"]["reached"]
        row["metrics"] = score(self.files["score.js"], row["artifacts"], row["claimed"])
        with self.assertRaisesRegex(ValueError, "Replay artifacts"):
            replay(row, self.bench, image, self.pack, self.files, s.state["lock"])

    def test_native_optimizers_reuse_dev_pairs(self):
        def rows(goal):
            return [dict(benchmark="b", task=str(t), seed=seed, status="ok", metrics={"goal": goal})
                    for t in range(4) for seed in self.pack.seeds]

        for method in ("gepa", "grasp"):
            accepted = screen(method, "digits", "retain", rows(0), rows(1))
            self.assertTrue(accepted["accepted"])
            self.assertTrue(any(e["enabled"] for e in accepted["events"]))
            self.assertIsNone(screen(method, "digits", "retain", rows(0), rows(1)[:-1])["accepted"])

    def test_sealed_holdout(self):
        s = self.create()
        with self.assertRaises(Stop):
            materialize(s, self.pack, "test")
        self.assertFalse((s.path / "images").exists())
        with self.assertRaises(Stop):
            materialize(s, self.pack.model_copy(update={"benchmarks": [self.bench.model_copy(
                update={"tasks": [self.task.model_copy(update={"target_env": self.task.target_env.model_copy(
                    update={"sha256": "a" * 64})})]})]}), "dev")

    def test_real_worker_and_reuse(self):
        s = self.create()
        output = self.run_one(study=s)
        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["lifecycle"], ["provision", "healthcheck", "reset", "teardown"])
        self.assertEqual(output["triggered"], ["retain"])
        self.assertEqual(output["probes"][0]["control"], "1")
        self.assertEqual(output["probes"][0]["observed"], "2")
        self.assertEqual(output, self.run_one(study=Study(s.path)))
        self.assertEqual(ledger.totals(Study(s.path).state)["episodes"], 1)
        verify(s)

    def test_bad_probe_invalidates_not_zero(self):
        bad = self.files["solo.js"].replace("String(capacity)", '"2"')
        result = self.run_one({**self.files, "solo.js": bad})
        self.assertEqual(result["reason"], "probe_failed")
        self.assertEqual(result["status"], "agent_error")
        self.assertNotIn("metrics", result)

    def test_environment_and_token_failures(self):
        cases = [
            ("environment.js", "return true;", "return false;", "env_unreachable"),
            ("model.js", "tokens: 0", "tokens: 999", "budget_exhausted"),
            ("model.js", "return weights.model", 'return "other"', "agent_error"),
            ("solo.js", "memory = []", "memory = process.env", "agent_error"),
        ]
        for n, (file, old, new, expected) in enumerate(cases):
            with self.subTest(kind=expected):
                files = {**self.files, file: self.files[file].replace(old, new)}
                row = self.run_one(files, self.create(f"failure{n}"))
                self.assertEqual(row["status"], expected)
                self.assertNotIn("metrics", row)

    def test_no_label_in_checker_arguments(self):
        result = score("function success_check(a) {return {goal: arguments.length===1 && "
                       "a.answer===undefined, stages:{one:1,two:0},labels:['a','b']}}",
                       {"submitted": True}, {"labels": ["a", "b", "c"]})
        self.assertEqual(result["goal"], 1)
        self.assertEqual(result["partial"], .5)
        self.assertAlmostEqual(result["precision"], 2/3)
        self.assertEqual(result["recall"], 1)

    def test_precharge_all_limits(self):
        for k, cap in [("agent_tokens", 15), ("wall_s", 3), ("optimizer_tokens", 10)]:
            s = self.create(k, budget={k: cap})
            with self.assertRaises(Stop):
                ledger.reserve(s, "op", tokens=16, wall_s=4, optimizer=k=="optimizer_tokens")
            self.assertFalse(s.state["ledger"])
        for k in ("episodes", "max_calls"):
            s = self.create(k, **({"budget":{"episodes":1}} if k == "episodes" else {"max_calls": 1}))
            ledger.reserve(s, "first", tokens=16, wall_s=4)
            with self.assertRaises(Stop):
                ledger.reserve(s, "second", tokens=16, wall_s=4)

    def test_interruption_spends_again(self):
        s = self.create()
        with patch("flow.episodes.run.invoke", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_one(study=s)
        resumed = Study(s.path)
        ledger.interrupt(resumed)
        self.run_one(study=resumed)
        self.assertEqual([i["status"] for i in resumed.state["ledger"]], ["interrupted", "ok"])
        self.assertEqual(ledger.totals(resumed.state)["agent_tokens"], 32)
        verify(resumed)

    def test_seed_pairs_not_global_difference(self):
        def item(seed, n):
            metrics = dict(goal=n, stages={"score": n}, precision=n, recall=n, partial=n)
            return dict(task="x", benchmark="b", seed=seed, metrics=metrics,
                        status="ok" if n is not None else "env_unreachable")

        before = [item(3, 1), item(2, 1), item(1, 0)]
        after = [item(1, 1), item(2, 0), item(3, None)]
        comparison = contrasts(before, after)
        self.assertEqual(comparison["net"], 0)
        self.assertEqual(comparison["fixed"], [["b", "x", 1]])
        self.assertEqual(comparison["lost"], [["b", "x", 2]])
        self.assertEqual(comparison["missing"], [["b", "x", 3]])
        self.assertEqual(summary(after)["goal"]["mean"], .5)
        self.assertEqual(summary(after)["goal"]["tasks"], 1)
        self.assertIsNone(summary([item(1, None)])["goal"]["mean"])
        self.assertEqual(protocol.challenge({"a": before}, {"a": after})["verdict"], "inconclusive")
        with self.assertRaises(ValueError):
            contrasts(before * 2, after)

    def test_neutral_trigger_rejected(self):
        s = self.create(engine="offline")
        files = dict(self.files)
        files["solo.js"] = files["solo.js"].replace("memory.length > 1 ?", "capacity > 1 ?")
        with patch("flow.episodes.run.invoke", side_effect=local_job):
            calibration = protocol.calibrate(s, self.pack, files, ["solo"])
        self.assertFalse(calibration["passed"])
        self.assertIn("retain", calibration["rows"][1]["triggered"])

    def test_semi_auto_end_to_end(self):
        s = self.create(mode="semi")
        with patch("flow.episodes.run.invoke", side_effect=local_job):
            protocol.run(s)
            approve(s, "scope", {"agents": ["team"]})
            protocol.run(s)
            self.assertEqual(s.state["gate"], "question")
            self.assertFalse(s.has("pilot.json"))
            approve(s, "question")
            protocol.run(s)
            self.assertEqual(s.state["gate"], "design")
            self.assertFalse(s.has("frozen.json"))
            self.assertFalse(s.has("images/" + self.pack.tasks("test")[0][1].target_env.sha256 + ".json"))
            approve(s, "design")
            protocol.run(s)
        self.assertEqual(s.state["status"], "complete")
        self.assertIn("without-retain", s.get("frozen.json")["arms"])
        self.assertEqual(s.get("results.json")["paired"]["repeat-system"]["reference"], "system")
        self.assertEqual(s.get("results.json")["metrics"]["system"]["measured"], 30)
        verify(Study(s.path))
        (s.path / "attempts/e-000001.json").write_text("{}")
        with self.assertRaises(Stop):
            Study(s.path)
