"""The discovery, review and evidence paths must work with the standard library alone."""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flow import workspace as ws


def selection_metadata():
    # Reserved test URLs are only used for local validation. No tasks or baseline code are generated.
    def row(key):
        return dict(id=key, name="Test metadata " + key, source=f"https://source.invalid/{key}",
                    revision="v1", license="MIT", evidence=f"https://evidence.invalid/{key}",
                    why="unit test", entry="documented command", environment="CPU")
    return dict(domain="metadata test", baselines=[row("b")], benchmarks=[row("d")],
                comparison="official split and metric", exclusions="other projects lack releases")


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "workspace"
        self.data = selection_metadata()
        ws.initialize(self.folder, self.data["domain"])
        self.draft = self.folder / ws.DRAFT

    def submit(self):
        ws.save(self.draft, self.data)
        return ws.review(self.folder)

    def confirmed(self):
        reply = "确认 " + self.submit()["revision"]
        return ws.confirm(self.folder, reply)

    def test_empty_checkout_needs_no_packages_or_credentials(self):
        result = subprocess.run([sys.executable, "-BS", "-m", "flow.agent"],
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)["status"], "research_required")
        self.assertEqual(list(self.folder.iterdir()), [self.draft])
        blank = ws.read(self.draft)
        self.assertEqual((blank["baselines"], blank["benchmarks"]), ([], []))
        self.assertEqual(ws.status(self.folder)["status"], "research_required")
        self.assertNotIn("start", ws.status(self.folder))
        self.assertIn(str(self.folder), ws.status(self.folder)["then"])
        with self.assertRaises(ws.SelectionError):
            ws.review(self.folder)
        with self.assertRaises(FileExistsError):
            ws.initialize(self.folder, "other")
        self.assertFalse((self.folder / "review.md").exists())

    def test_incomplete_or_unresolved_metadata_cannot_be_reviewed(self):
        for group in ws.GROUPS:
            for field in ws.FIELDS:
                with self.subTest(group=group, field=field):
                    broken = copy.deepcopy(self.data)
                    del broken[group][0][field]
                    with self.assertRaisesRegex(ws.SelectionError, field):
                        ws.validate(broken)
            row = self.data[group][0]
            for key, value in [("id", "../a"), ("license", "closed"), ("revision", "latest"),
                               ("source", "relative/path"), ("source", "https://user@source.invalid/test"),
                               ("evidence", "unknown"), ("why", "  ")]:
                with patch.dict(row, {key: value}), self.assertRaises(ws.SelectionError):
                    ws.validate(self.data)
            for entries in ([], [row, {**row, "id": row["id"].upper()}]):
                with self.assertRaises(ws.SelectionError):
                    ws.validate({**self.data, group: entries})
        with self.assertRaises(ws.SelectionError):
            ws.validate({**self.data, "comparison": ""})
        with self.assertRaises(ws.SelectionError):
            ws.validate({**self.data, "confirmed": True})

    def test_review_is_stable_and_always_waits_for_this_revision(self):
        pending = self.submit()
        self.assertEqual(pending, self.submit())
        self.assertEqual((pending["status"], pending["gate"]), ("waiting", "selection"))
        self.assertEqual(Path(pending["review"]).read_text().rstrip(), pending["prompt"])
        for group in ws.GROUPS:
            for value in self.data[group][0].values():
                self.assertIn(value, pending["prompt"])
        self.assertIn(self.data["exclusions"], pending["prompt"])
        for wrong in ("", "yes", "确认", "确认 " + "x" * 12):
            with self.assertRaises(ws.SelectionError):
                ws.confirm(self.folder, wrong)
        self.assertFalse((self.folder / "confirmation.json").exists())
        confirmed = self.confirmed()
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertEqual(self.submit(), confirmed)
        self.assertFalse((self.folder / "records").exists())
        self.data["baselines"][0]["revision"] = "v2"
        ws.save(self.draft, self.data)
        self.assertEqual(ws.status(self.folder)["status"], "research_required")
        with self.assertRaises(ws.SelectionError):
            ws.approved(self.folder)
        new = self.submit()
        self.assertNotEqual(new["revision"], pending["revision"])
        with self.assertRaises(ws.SelectionError):
            ws.confirm(self.folder, "确认 " + pending["revision"])
        self.data["baselines"][0]["revision"] = "v1"
        self.assertEqual(self.submit()["status"], "waiting")
        self.assertEqual(len(list((self.folder / "decisions").glob("*.json"))), 1)

    def test_review_or_receipt_changes_require_new_decision(self):
        state = self.confirmed()
        ws.save(Path(state["confirmation"]), {"reply": "确认"})
        self.assertEqual(ws.status(self.folder)["status"], "waiting")
        with self.assertRaises(ws.SelectionError):
            ws.approved(self.folder)
        state = self.confirmed()
        ws.save(Path(state["review"]), "different text")
        with self.assertRaisesRegex(ws.SelectionError, "Review differs"):
            ws.approved(self.folder)
        regenerated = self.submit()
        self.assertEqual(regenerated["status"], "waiting")
        self.assertNotEqual(regenerated["revision"], state["revision"])

    def test_no_evidence_prior_to_review_or_for_new_candidates(self):
        self.submit()
        with self.assertRaises(ws.SelectionError):
            ws.record(self.folder, "b", "d", blocked="missing dependency")
        self.confirmed()
        for baseline, benchmark in (("other", "d"), ("b", "new")):
            with self.assertRaises(ws.SelectionError):
                ws.record(self.folder, baseline, benchmark, blocked="test")
        blocked = ws.record(self.folder, "b", "d", blocked="missing dependency")
        self.assertEqual(blocked["status"], "blocked")
        self.assertNotIn("score", blocked)
        self.assertEqual(ws.status(self.folder, verify=True)["records"], [blocked])
        ws.save(Path(blocked["record"]), {**blocked, "reason": "changed"})
        with self.assertRaisesRegex(ws.SelectionError, "record changed"):
            ws.status(self.folder, verify=True)

    def test_reproduction_files_verify_in_another_directory_without_execution(self):
        self.confirmed()
        for filename in ("recipe.md", "log.txt", "deps.lock", "run.sh"):
            ws.save(self.folder / filename, "unit test " + filename)
        item = ws.record(self.folder, "b", "d", "recipe.md", "log.txt", files=["deps.lock", "run.sh"])
        self.assertEqual(item["status"], "evidence_recorded")
        self.assertEqual(len(item["files"]), 2)
        self.assertNotIn("score", item)
        other = self.root / "copy"
        shutil.copytree(self.folder, other)
        self.assertTrue(ws.status(other, verify=True)["file_hashes_checked"])
        ws.save(other / "deps.lock", "changed")
        with self.assertRaisesRegex(ws.SelectionError, "Evidence changed"):
            ws.status(other, verify=True)
        self.assertEqual(ws.status(self.folder, verify=True)["records"], [item])

    def test_files_are_nonempty_distinct_and_scoped(self):
        self.confirmed()
        ws.save(self.folder / "recipe", "text")
        ws.save(self.root / "outside", "text")
        (self.folder / "empty").touch()
        (self.folder / "redirect").symlink_to(self.root / "outside")
        for name in ("empty", "recipe", "../outside", "redirect", str(self.root / "outside")):
            with self.assertRaises(ws.SelectionError):
                ws.record(self.folder, "b", "d", "recipe", name)
        with self.assertRaises(ws.SelectionError):
            ws.record(self.folder, "b", "d", "recipe", blocked="not available")
        self.assertFalse((self.folder / "records").exists())

    def test_optional_pack_must_refer_to_the_approved_sources(self):
        self.confirmed()
        receipt = ws.approved(self.folder)
        raw = dict(domain=self.data["domain"], agents=self.data["baselines"], benchmarks=self.data["benchmarks"])
        ws.check_pack(receipt, raw)
        for mismatch in [dict(synthetic=True), dict(domain="elsewhere"), dict(agents=[]), dict(benchmarks=[]),
                         dict(agents=[dict(id="b", source="other")]), dict(benchmarks=[dict(id="X")])]:
            with self.assertRaises(ws.SelectionError):
                ws.check_pack(receipt, {**raw, **mismatch})
