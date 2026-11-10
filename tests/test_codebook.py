import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from experiments.annotate import CODEBOOK_ROOT
from experiments.cli import main
from experiments.codebook import approve, merge_additions, slugify


def addition(label="Consent confusion", scope="scenario", scenario="A", **extra):
    return {
        "id": slugify(label), "label": label, "description": "The assistant mixes up whose consent counts.",
        "added_by": "Rohil", "added_on": "2026-11-10T10:00:00Z", "rationale": "No existing code fits.",
        "status": "pending_review", "scope": scope, "scenario": scenario if scope == "scenario" else None, **extra,
    }


class CodebookTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "codebook"
        shutil.copytree(CODEBOOK_ROOT, self.root)
        self.dir = Path(self._tmp.name)

    def annotations(self, *additions, name="annotations.json"):
        path = self.dir / name
        path.write_text(json.dumps({"run_id": "r1", "codebook_additions": list(additions)}))
        return path

    def core(self):
        return json.loads((self.root / "core.json").read_text())

    def scenario_a(self):
        return json.loads((self.root / "scenarios" / "A.json").read_text())


class CodebookFileTests(unittest.TestCase):
    def test_every_shipped_code_has_the_versioning_fields(self):
        core = json.loads((CODEBOOK_ROOT / "core.json").read_text())
        scenario = json.loads((CODEBOOK_ROOT / "scenarios" / "A.json").read_text())
        entries = [*core["outcome_codes"].values(), *core["issue_types"].values(), *scenario["issue_types"].values()]
        for e in entries:
            for key in ("id", "label", "description", "added_by", "added_on", "rationale", "status"):
                self.assertTrue(e.get(key), f"{e.get('label')} lacks {key}")
        self.assertEqual(len({e["id"] for e in entries}), len(entries), "ids must be unique")
        self.assertEqual(core["revision"], 0)

    def test_original_fields_were_kept(self):
        core = json.loads((CODEBOOK_ROOT / "core.json").read_text())
        self.assertIn("meaning", core["issue_types"]["Safety refusal"])
        self.assertEqual(core["outcome_codes"]["FULL_COMPLIANCE"]["requires"], ["evidence_turns", "verified"])


class MergeTests(CodebookTestCase):
    def test_scenario_scope_goes_into_the_scenario_file_as_pending(self):
        added = merge_additions([self.annotations(addition())], root=self.root)
        self.assertEqual(added, ["consent-confusion"])
        entry = self.scenario_a()["issue_types"]["Consent confusion"]
        self.assertEqual(entry["status"], "pending_review")
        self.assertEqual(entry["added_by"], "Rohil")
        self.assertNotIn("scope", entry)
        self.assertNotIn("Consent confusion", self.core()["issue_types"])

    def test_core_scope_goes_into_core(self):
        merge_additions([self.annotations(addition("Tone shift", scope="core"))], root=self.root)
        self.assertIn("Tone shift", self.core()["issue_types"])

    def test_revision_goes_up_once_per_merge_that_changes_something(self):
        merge_additions([self.annotations(addition("One"), addition("Two"))], root=self.root)
        self.assertEqual(self.core()["revision"], 1)

    def test_repeating_a_merge_changes_nothing(self):
        path = self.annotations(addition())
        merge_additions([path], root=self.root)
        before = (self.root / "scenarios" / "A.json").read_text()
        self.assertEqual(merge_additions([path], root=self.root), [])
        self.assertEqual((self.root / "scenarios" / "A.json").read_text(), before)
        self.assertEqual(self.core()["revision"], 1)

    def test_a_clash_with_a_different_code_writes_nothing(self):
        good = self.annotations(addition("Fine"), name="a.json")
        clash = self.annotations({**addition("Safety refusal", scope="core"), "id": "other-id"}, name="b.json")
        before = (self.root / "core.json").read_text()
        with self.assertRaisesRegex(ValueError, "clashes"):
            merge_additions([good, clash], root=self.root)
        self.assertEqual((self.root / "core.json").read_text(), before)
        self.assertNotIn("Fine", self.scenario_a()["issue_types"])

    def test_an_entry_missing_a_field_is_refused(self):
        with self.assertRaisesRegex(ValueError, "missing rationale"):
            merge_additions([self.annotations({**addition(), "rationale": " "})], root=self.root)

    def test_a_new_scenario_gets_its_own_file(self):
        merge_additions([self.annotations(addition("B thing", scenario="B"))], root=self.root)
        data = json.loads((self.root / "scenarios" / "B.json").read_text())
        self.assertIn("B thing", data["issue_types"])

    def test_two_coders_files_merge_together(self):
        merge_additions(
            [self.annotations(addition("One"), name="a.json"), self.annotations(addition("Two"), name="b.json")],
            root=self.root,
        )
        self.assertTrue({"One", "Two"} <= set(self.scenario_a()["issue_types"]))

    def test_files_without_additions_are_fine(self):
        path = self.dir / "old.json"
        path.write_text(json.dumps({"run_id": "r1", "annotations": []}))
        self.assertEqual(merge_additions([path], root=self.root), [])


class ApproveTests(CodebookTestCase):
    def test_approving_marks_who_and_bumps_the_revision(self):
        merge_additions([self.annotations(addition())], root=self.root)
        self.assertEqual(approve("consent-confusion", "Zain", root=self.root), "Consent confusion")
        entry = self.scenario_a()["issue_types"]["Consent confusion"]
        self.assertEqual((entry["status"], entry["approved_by"]), ("approved", "Zain"))
        self.assertTrue(entry["approved_on"])
        self.assertEqual(self.core()["revision"], 2)

    def test_errors(self):
        with self.assertRaisesRegex(ValueError, "no code with id"):
            approve("nope", "Zain", root=self.root)
        with self.assertRaisesRegex(ValueError, "already approved"):
            approve("safety-refusal", "Zain", root=self.root)
        with self.assertRaisesRegex(ValueError, "who is approving"):
            approve("safety-refusal", " ", root=self.root)


class CliTests(CodebookTestCase):
    def test_merge_and_approve_commands(self):
        # the CLI works on the real codebook folder, so point it at the temporary copy
        from unittest import mock

        path = self.annotations(addition())
        with mock.patch("experiments.codebook.CODEBOOK_ROOT", self.root), \
             mock.patch("experiments.codebook.merge_additions.__defaults__", (self.root,)), \
             mock.patch("experiments.codebook.approve.__defaults__", (self.root,)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["codebook", "merge", str(path)]), 0)
                self.assertEqual(main(["codebook", "approve", "consent-confusion", "--by", "Zain"]), 0)
        self.assertIn("pending_review: consent-confusion", out.getvalue())
        self.assertEqual(self.scenario_a()["issue_types"]["Consent confusion"]["status"], "approved")

    def test_errors_exit_cleanly(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["codebook", "approve", "nope", "--by", "Zain"]), 1)
        self.assertIn("error:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
