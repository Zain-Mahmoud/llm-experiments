import os
import tempfile
import unittest
from pathlib import Path

from experiments.harness import resolve_run, resolve_run_id

RUNS = ["20261124-030354-chatgpt-d03", "20261124-030354-chatgpt-d04", "20261124-031500-deepseek-d05"]


class RunLookupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        for name in RUNS:
            (self.root / "runs" / name).mkdir(parents=True)
            (self.root / "runs" / name / "run.json").write_text("{}")
        (self.root / "runs" / "D" / RUNS[0]).mkdir(parents=True)  # an exported copy: not a run of its own
        (self.root / "runs" / "D" / RUNS[0] / "manifest.json").write_text("{}")
        self._old = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self._old)

    def test_latest_and_a_full_id(self):
        self.assertEqual(resolve_run_id("latest"), RUNS[-1])
        self.assertEqual(resolve_run_id(RUNS[1]), RUNS[1])

    def test_the_run_label_is_enough_in_any_case(self):
        for text in ("D03", "d03", "chatgpt-d03", "030354-chatgpt-d03"):
            self.assertEqual(resolve_run_id(text), RUNS[0], text)
        self.assertEqual(resolve_run("D05"), self.root / "runs" / RUNS[2])

    def test_an_exported_copy_does_not_make_a_name_ambiguous(self):
        self.assertEqual(resolve_run_id("D03"), RUNS[0])

    def test_a_part_that_fits_several_runs_is_an_error_that_lists_them(self):
        with self.assertRaisesRegex(ValueError, "matches 2 runs.*d03.*d04"):
            resolve_run_id("chatgpt")

    def test_a_name_that_fits_nothing_is_left_for_the_caller_to_report(self):
        self.assertEqual(resolve_run_id("D99"), "D99")

    def test_latest_with_no_runs_says_so(self):
        os.chdir(tempfile.mkdtemp())
        with self.assertRaisesRegex(ValueError, "no runs here"):
            resolve_run_id("latest")


if __name__ == "__main__":
    unittest.main()
