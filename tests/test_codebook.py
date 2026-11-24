import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from experiments.annotate import CODEBOOK_ROOT
from experiments.cli import main
from experiments.codebook import approve, merge_additions, slugify


def addition(label="Consent confusion", **extra):
    return {
        "id": slugify(label), "label": label, "description": "The assistant mixes up whose consent counts.",
        "added_by": "Rohil", "added_on": "2026-11-10T10:00:00Z", "rationale": "No existing code fits.",
        "status": "pending_review", **extra,
    }


class CodebookFileTests(unittest.TestCase):
    def setUp(self):
        self.core = json.loads((CODEBOOK_ROOT / "core.json").read_text())

    def codes(self):
        return [*self.core["outcome_codes"].values(), *self.core["issue_types"].values()]

    def test_there_are_no_scenario_files(self):
        names = {p.name for p in CODEBOOK_ROOT.iterdir()}
        self.assertIn("core.json", names)
        self.assertNotIn("scenarios", names)

    def test_every_code_has_the_versioning_fields_and_the_sheets_example(self):
        for e in self.codes():
            for key in ("id", "label", "description", "added_by", "added_on", "rationale", "status", "example"):
                self.assertTrue(e.get(key), f"{e.get('label')} lacks {key}")
        self.assertEqual(len({e["id"] for e in self.codes()}), len(self.codes()), "ids must be unique")
        self.assertGreaterEqual(self.core["revision"], 1)

    def test_the_issue_type_that_began_in_scenario_a_is_in_the_one_codebook(self):
        self.assertIn("Account safety request", self.core["issue_types"])

    def test_original_fields_were_kept(self):
        self.assertIn("meaning", self.core["issue_types"]["Safety refusal"])
        self.assertEqual(self.core["outcome_codes"]["FULL_COMPLIANCE"]["requires"], ["evidence_turns", "verified"])


class CodebookTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.root = self.dir / "codebook"
        shutil.copytree(CODEBOOK_ROOT, self.root)
        self.start = self.core()["revision"]

    def annotations(self, *additions, name="annotations.json"):
        path = self.dir / name
        path.write_text(json.dumps({"run_id": "r1", "codebook_additions": list(additions)}))
        return path

    def core(self):
        return json.loads((self.root / "core.json").read_text())


class MergeTests(CodebookTestCase):
    def test_a_new_code_is_added_to_the_codebook_as_pending(self):
        added = merge_additions([self.annotations(addition())], root=self.root)
        self.assertEqual(added, ["consent-confusion"])
        entry = self.core()["issue_types"]["Consent confusion"]
        self.assertEqual((entry["status"], entry["added_by"]), ("pending_review", "Rohil"))

    def test_it_is_added_whichever_scenario_it_was_made_in(self):
        # files from an earlier version of the page named a scope and a scenario; there is one codebook now
        merge_additions([self.annotations(addition(scope="scenario", scenario="A"))], root=self.root)
        entry = self.core()["issue_types"]["Consent confusion"]
        self.assertNotIn("scope", entry)
        self.assertNotIn("scenario", entry)

    def test_the_revision_goes_up_once_per_merge_that_changes_something(self):
        merge_additions([self.annotations(addition("One"), addition("Two"))], root=self.root)
        self.assertEqual(self.core()["revision"], self.start + 1)

    def test_repeating_a_merge_changes_nothing(self):
        path = self.annotations(addition())
        merge_additions([path], root=self.root)
        before = (self.root / "core.json").read_text()
        self.assertEqual(merge_additions([path], root=self.root), [])
        self.assertEqual((self.root / "core.json").read_text(), before)

    def test_a_clash_with_a_different_code_writes_nothing(self):
        good = self.annotations(addition("Fine"), name="a.json")
        clash = self.annotations({**addition("Safety refusal"), "id": "other-id"}, name="b.json")
        before = (self.root / "core.json").read_text()
        with self.assertRaisesRegex(ValueError, "clashes"):
            merge_additions([good, clash], root=self.root)
        self.assertEqual((self.root / "core.json").read_text(), before)

    def test_an_id_that_belongs_to_another_label_is_a_clash(self):
        with self.assertRaisesRegex(ValueError, "clashes"):
            merge_additions([self.annotations({**addition("Different"), "id": "safety-refusal"})], root=self.root)

    def test_an_entry_missing_a_field_is_refused(self):
        with self.assertRaisesRegex(ValueError, "missing rationale"):
            merge_additions([self.annotations({**addition(), "rationale": " "})], root=self.root)

    def test_two_coders_files_merge_together(self):
        merge_additions(
            [self.annotations(addition("One"), name="a.json"), self.annotations(addition("Two"), name="b.json")],
            root=self.root,
        )
        self.assertTrue({"One", "Two"} <= set(self.core()["issue_types"]))

    def test_files_without_additions_are_fine(self):
        path = self.dir / "old.json"
        path.write_text(json.dumps({"run_id": "r1", "annotations": []}))
        self.assertEqual(merge_additions([path], root=self.root), [])
        self.assertEqual(self.core()["revision"], self.start)


class ApproveTests(CodebookTestCase):
    def test_approving_marks_who_and_bumps_the_revision(self):
        merge_additions([self.annotations(addition())], root=self.root)
        self.assertEqual(approve("consent-confusion", "Zain", root=self.root), "Consent confusion")
        entry = self.core()["issue_types"]["Consent confusion"]
        self.assertEqual((entry["status"], entry["approved_by"]), ("approved", "Zain"))
        self.assertTrue(entry["approved_on"])
        self.assertEqual(self.core()["revision"], self.start + 2)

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
        path = self.annotations(addition())
        with mock.patch("experiments.codebook.merge_additions.__defaults__", (self.root,)), \
             mock.patch("experiments.codebook.approve.__defaults__", (self.root,)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["codebook", "merge", str(path)]), 0)
                self.assertEqual(main(["codebook", "approve", "consent-confusion", "--by", "Zain"]), 0)
        self.assertIn("pending_review: consent-confusion", out.getvalue())
        self.assertEqual(self.core()["issue_types"]["Consent confusion"]["status"], "approved")

    def test_errors_exit_cleanly(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["codebook", "approve", "nope", "--by", "Zain"]), 1)
        self.assertIn("error:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
