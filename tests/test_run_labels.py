"""Model, run date and researcher: set at `init`, kept in the record, shown in the archive."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from experiments.capture import record_from_run
from experiments.cli import main
from experiments.harness import load_manifest
from experiments.importer import import_transcript
from experiments.record import Experiment, load_record
from pydantic import ValidationError
from test_chatgpt_share import NODES, URL, conversation, page

CHAT = "User: hello\nAssistant: hi\n"
TODAY = datetime.now().strftime("%Y-%m-%d")


class RunLabelTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        self._old = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self._old)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def only_run(self):
        return next((self.root / "runs").iterdir())

    def finalize_text(self, *flags):
        (self.root / "chat.txt").write_text(CHAT, encoding="utf-8")
        return self.run_cli("finalize", self.only_run().name, "--file", "chat.txt", *flags)

    # ---- the run date
    def test_the_date_is_today_unless_given(self):
        self.run_cli("init", "--agent", "claude-chat")
        self.assertEqual(load_manifest(self.only_run()).experiment["date"], TODAY)

    def test_date_can_be_corrected(self):
        self.run_cli("init", "--agent", "claude-chat", "--date", "2026-11-01")
        self.assertEqual(load_manifest(self.only_run()).experiment["date"], "2026-11-01")

    def test_a_date_that_is_not_a_day_is_refused_before_any_run_is_made(self):
        for bad in ("2026-13-45", "yesterday", "24/11/2026"):
            code, _, err = self.run_cli("init", "--agent", "claude-chat", "--date", bad)
            self.assertEqual(code, 1, bad)
            self.assertIn("not a day", err)
        self.assertFalse((self.root / "runs").exists())

    def test_the_experiment_model_checks_the_date_too(self):
        self.assertEqual(Experiment(date="2026-11-24").date, "2026-11-24")
        with self.assertRaises(ValidationError):
            Experiment(date="2026-02-30")

    def test_a_hooked_record_carries_the_date_and_researcher(self):
        self.run_cli("init", "--agent", "claude", "--no-watch", "--researcher", "Rohil", "--date", "2026-11-02")
        rec = record_from_run(self.only_run())
        self.assertEqual((rec.experiment.date, rec.experiment.researcher), ("2026-11-02", "Rohil"))

    # ---- the model
    def test_a_model_given_at_init_reaches_the_record_as_typed_by_hand(self):
        self.run_cli("init", "--agent", "claude-chat", "--model", "Sonnet 5", "--researcher", "Rohil")
        self.assertEqual(load_manifest(self.only_run()).model, "Sonnet 5")
        self.assertEqual(self.finalize_text()[0], 0)
        rec = load_record(self.only_run())
        self.assertEqual((rec.source.model, rec.provenance["model"]), ("Sonnet 5", "manual"))
        self.assertEqual((rec.experiment.date, rec.experiment.researcher), (TODAY, "Rohil"))

    def test_a_model_given_at_finalize_replaces_the_one_from_init(self):
        self.run_cli("init", "--agent", "claude-chat", "--model", "Sonnet 5")
        self.finalize_text("--model", "Opus 5.5")
        self.assertEqual(load_record(self.only_run()).source.model, "Opus 5.5")

    def test_no_model_stays_unavailable(self):
        self.run_cli("init", "--agent", "claude-chat")
        self.finalize_text()
        rec = load_record(self.only_run())
        self.assertEqual((rec.source.model, rec.provenance["model"]), (None, "unavailable"))

    def test_a_typed_model_is_manual_even_when_a_link_is_recorded_with_the_text(self):
        rec, _ = import_transcript(CHAT, model="gemini 2.5 pro", url="https://example.com/share/1")
        self.assertEqual(rec.provenance["model"], "manual")

    def test_a_typed_model_replaces_the_one_a_chatgpt_page_shows(self):
        self.run_cli("init", "--agent", "chatgpt")
        with mock.patch("experiments.chatgpt_share.fetch_html", return_value=page(conversation(NODES, "r3"))):
            code, _, _ = self.run_cli("finalize", self.only_run().name, "--url", URL, "--model", "GPT-5 Thinking")
        rec = load_record(self.only_run())
        self.assertEqual((code, rec.source.model, rec.provenance["model"]), (0, "GPT-5 Thinking", "manual"))

    def test_model_is_refused_for_a_hooked_run_and_leaves_nothing_behind(self):
        code, _, err = self.run_cli("init", "--agent", "claude", "--no-watch", "--model", "x")
        self.assertEqual(code, 1)
        self.assertIn("reads its model from the transcript", err)
        self.assertFalse((self.root / "runs").exists())
        self.assertFalse((self.root / ".claude").exists())

    def test_finalize_refuses_model_for_a_hooked_run(self):
        self.run_cli("init", "--agent", "claude", "--no-watch")
        code, _, err = self.run_cli("finalize", self.only_run().name, "--model", "x")
        self.assertEqual(code, 1)
        self.assertIn("--model", err)


if __name__ == "__main__":
    unittest.main()
