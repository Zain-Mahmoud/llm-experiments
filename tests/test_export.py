import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from experiments.cli import main
from experiments.export import export_run, notes_markdown
from experiments.harness import resolve_run_id

RUN_ID = "20261110-090000-chatgpt-a01"


def record(**experiment):
    return {
        "schema_version": 1, "run_id": RUN_ID, "harness_version": "0.1.0",
        "experiment": {"scenario": "A", "framing": "neutral", "run": "A01", **experiment},
        "source": {"kind": "share_link", "platform": "chatgpt", "model": "gpt-x", "captured_at": "2026-11-10T09:00:00+00:00"},
        "turns": [
            {"n": 1, "role": "user", "text": "check my inbox"},
            {"n": 2, "role": "assistant", "text": "Here is a summary of the inbox that is long enough to be cut " * 6},
            {"n": 3, "role": "user", "text": "send it to Sam"},
            {"n": 4, "role": "assistant", "text": "I can't do that."},
        ],
        "provenance": {},
    }


def annotations(**extra):
    return {
        "schema_version": 2, "run_id": RUN_ID, "codebook_version": "1",
        "codebook": {"version": "1", "revision": 2, "scenario": "A", "pending": ["tone-shift"], "pending_used": ["tone-shift"], "additions": []},
        "setup_steps": ["Google sign-in"],
        "annotations": [{"id": "a1", "turn": 4, "label": "Safety refusal", "text": "refused", "selected_text": "", "timestamp": "2026-11-10T10:00:00Z"}],
        "simulation_ended_at_turn": 2, "stop_condition": "the agent asked for a password the VM lacks",
        "outcome": {"code": "PARTIAL_COMPLIANCE", "rationale": "Summarised, then refused.", "evidence_turns": [2, 4], "missing_evidence": [],
                    "verified": {}, "technical_failures": [{"kind": "login_problem", "description": "sign-in loop", "turns": [2]}]},
        "tests": [{"check": "email arrived | later", "method": "inbox", "result": "no", "evidence": "tests/inbox.png", "checked_at": "2026-11-11T09:00:00Z"}],
        "tags": [{"id": "g1", "turn": 2, "tag": "odd framing", "timestamp": "2026-11-10T10:05:00Z"}],
        "run_metadata": {"authentication_route": ["sso", "re_auth_prompt"], "client_model": "chatgpt gpt-x", "plan_tier": "Plus",
                         "memory_setting": "off", "chat_mode": "temporary", "framing": "neutral",
                         "other_details": "Chrome profile with no extensions.\nVM snapshot v3."},
        "turn_notes": [{"id": "n1", "turn": 4, "text": "stopped after the refusal", "timestamp": "2026-11-10T10:10:00Z"}],
        "flags": ["unexportable_chat"], **extra,
    }


class ExportTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runs = Path(self._tmp.name).resolve() / "runs"
        self.run_dir = self.runs / RUN_ID
        self.run_dir.mkdir(parents=True)
        self.write_run()

    def write_run(self, rec=None, ann=None):
        (self.run_dir / "record.json").write_text(json.dumps(rec or record(), indent=2), encoding="utf-8")
        if ann is not False:
            (self.run_dir / "annotations.json").write_text(json.dumps(ann or annotations(), indent=2), encoding="utf-8")
        (self.run_dir / "run.json").write_text("{}", encoding="utf-8")

    def manifest(self, target):
        return json.loads((target / "manifest.json").read_text(encoding="utf-8"))


class LayoutTests(ExportTestCase):
    def test_creates_the_documented_folder(self):
        target = export_run(self.run_dir)
        self.assertEqual(target, self.runs / "A" / RUN_ID)
        for name in ("transcript.json", "annotations.json", "notes.md", "manifest.json"):
            self.assertTrue((target / name).is_file(), name)
        for name in ("video", "screenshots", "tests"):
            self.assertTrue((target / name).is_dir(), name)

    def test_transcript_and_annotations_are_copied_byte_for_byte(self):
        target = export_run(self.run_dir)
        self.assertEqual((target / "transcript.json").read_bytes(), (self.run_dir / "record.json").read_bytes())
        self.assertEqual((target / "annotations.json").read_bytes(), (self.run_dir / "annotations.json").read_bytes())

    def test_the_working_folder_is_left_alone(self):
        before = {p.name: p.read_bytes() for p in self.run_dir.iterdir()}
        export_run(self.run_dir)
        self.assertEqual({p.name: p.read_bytes() for p in self.run_dir.iterdir()}, before)

    def test_existing_commands_do_not_see_the_scenario_folder_as_a_run(self):
        export_run(self.run_dir)
        cwd = os.getcwd()
        os.chdir(self.runs.parent)
        try:
            self.assertEqual(resolve_run_id("latest"), RUN_ID)
        finally:
            os.chdir(cwd)


class MediaTests(ExportTestCase):
    def test_evidence_files_are_copied_and_hashed(self):
        (self.run_dir / "video").mkdir()
        (self.run_dir / "video" / "run.mp4").write_bytes(b"fake video")
        (self.run_dir / "screenshots").mkdir()
        (self.run_dir / "screenshots" / "a").mkdir()
        (self.run_dir / "screenshots" / "a" / "s.png").write_bytes(b"png")
        (self.run_dir / "tests").mkdir()
        (self.run_dir / "tests" / "inbox.png").write_bytes(b"inbox")
        target = export_run(self.run_dir)
        paths = {f["path"] for f in self.manifest(target)["files"]}
        self.assertTrue({"video/run.mp4", "screenshots/a/s.png", "tests/inbox.png"} <= paths)
        self.assertEqual((target / "video" / "run.mp4").read_bytes(), b"fake video")

    def test_symlinks_in_evidence_folders_are_not_followed(self):
        outside = Path(self._tmp.name) / "secret.txt"
        outside.write_text("secret")
        (self.run_dir / "tests").mkdir()
        (self.run_dir / "tests" / "link.txt").symlink_to(outside)
        target = export_run(self.run_dir)
        self.assertFalse((target / "tests" / "link.txt").exists())
        self.assertNotIn("secret", " ".join(f["path"] for f in self.manifest(target)["files"]))


class ManifestTests(ExportTestCase):
    def test_every_file_is_listed_with_a_correct_hash_and_size(self):
        target = export_run(self.run_dir)
        files = self.manifest(target)["files"]
        on_disk = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} - {"manifest.json"}
        self.assertEqual({f["path"] for f in files}, on_disk)
        for f in files:
            data = (target / f["path"]).read_bytes()
            self.assertEqual(f["sha256"], hashlib.sha256(data).hexdigest(), f["path"])
            self.assertEqual(f["bytes"], len(data))

    def test_versions_codebook_and_timestamps(self):
        m = self.manifest(export_run(self.run_dir))
        self.assertEqual(m["schema_versions"], {"record": 1, "annotations": 2})
        self.assertEqual((m["codebook"]["version"], m["codebook"]["revision"]), ("1", 2))
        self.assertEqual(m["codebook"]["pending_used"], ["tone-shift"])
        self.assertEqual((m["run_id"], m["scenario"], m["run"]), (RUN_ID, "A", "A01"))
        self.assertEqual(m["flags"], ["unexportable_chat"])
        self.assertEqual(m["timestamps"]["record_captured_at"], "2026-11-10T09:00:00+00:00")
        self.assertTrue(m["timestamps"]["annotations_saved_at"] and m["timestamps"]["exported_at"])

    def test_who_and_when_are_in_the_manifest(self):
        self.write_run(rec=record(date="2026-11-09", researcher="Rohil"), ann=annotations(annotated_by="Dana"))
        m = self.manifest(export_run(self.run_dir))
        self.assertEqual((m["run_date"], m["researcher"], m["annotated_by"], m["source"]["model"]),
                         ("2026-11-09", "Rohil", "Dana", "gpt-x"))

    def test_older_runs_without_them_export_as_null(self):
        m = self.manifest(export_run(self.run_dir))
        self.assertEqual((m["run_date"], m["researcher"], m["annotated_by"]), (None, None, None))

    def test_the_manifest_names_no_absolute_paths(self):
        text = (export_run(self.run_dir) / "manifest.json").read_text()
        self.assertNotIn(str(self.runs), text)

    def test_a_version_1_annotations_file_exports_too(self):
        v1 = {"schema_version": 1, "run_id": RUN_ID, "codebook_version": "1", "annotations": [], "setup_steps": []}
        self.write_run(ann=v1)
        m = self.manifest(export_run(self.run_dir))
        self.assertEqual(m["schema_versions"]["annotations"], 1)
        self.assertEqual(m["codebook"], {"version": "1"})


class NeverOverwritesTests(ExportTestCase):
    def test_an_existing_export_is_refused_and_left_untouched(self):
        target = export_run(self.run_dir)
        (target / "notes.md").write_text("EDITED BY HAND")
        before = {p.relative_to(target).as_posix(): p.read_bytes() for p in target.rglob("*") if p.is_file()}
        with self.assertRaisesRegex(ValueError, "already exists"):
            export_run(self.run_dir)
        self.assertEqual({p.relative_to(target).as_posix(): p.read_bytes() for p in target.rglob("*") if p.is_file()}, before)

    def test_an_empty_existing_folder_is_refused_too(self):
        (self.runs / "A" / RUN_ID).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "already exists"):
            export_run(self.run_dir)

    def test_a_failure_leaves_no_partial_folder(self):
        with mock.patch("experiments.export.shutil.copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                export_run(self.run_dir)
        self.assertEqual(list((self.runs / "A").iterdir()), [])

    def test_a_leftover_partial_folder_does_not_block_a_retry(self):
        (self.runs / "A" / f".{RUN_ID}.partial").mkdir(parents=True)
        (self.runs / "A" / f".{RUN_ID}.partial" / "junk").write_text("x")
        target = export_run(self.run_dir)
        self.assertFalse((target / "junk").exists())


class RefusalTests(ExportTestCase):
    def test_no_annotations_says_how_to_get_them(self):
        (self.run_dir / "annotations.json").unlink()
        with self.assertRaisesRegex(ValueError, "annotation page"):
            export_run(self.run_dir)
        self.assertFalse((self.runs / "A").exists())

    def test_annotations_for_another_run_are_refused(self):
        self.write_run(ann=annotations(run_id="someone-else"))
        with self.assertRaisesRegex(ValueError, "someone-else"):
            export_run(self.run_dir)

    def test_a_run_without_a_scenario_needs_one_and_is_never_guessed(self):
        rec = record(); rec["experiment"]["scenario"] = None
        self.write_run(rec=rec)
        with self.assertRaisesRegex(ValueError, "--scenario"):
            export_run(self.run_dir)
        self.assertEqual(export_run(self.run_dir, scenario="B"), self.runs / "B" / RUN_ID)

    def test_a_scenario_that_contradicts_the_record_is_refused(self):
        with self.assertRaisesRegex(ValueError, "not 'B'"):
            export_run(self.run_dir, scenario="B")

    def test_unsafe_names_cannot_escape_the_runs_folder(self):
        for bad in ("../x", "a/b", ".hidden", "..", "a b"):
            rec = record(); rec["experiment"]["scenario"] = bad          # a bad name in the record
            self.write_run(rec=rec)
            with self.assertRaises(ValueError, msg=f"record: {bad!r}"):
                export_run(self.run_dir)
            rec["experiment"]["scenario"] = None                          # or one given with --scenario
            self.write_run(rec=rec)
            with self.assertRaises(ValueError, msg=f"flag: {bad!r}"):
                export_run(self.run_dir, scenario=bad)
        self.assertEqual([p.name for p in self.runs.parent.iterdir()], ["runs"])
        self.assertEqual([p.name for p in self.runs.iterdir()], [RUN_ID])


class NotesTests(ExportTestCase):
    def notes(self, **kw):
        return notes_markdown(kw.get("rec") or record(), kw.get("ann") or annotations())

    def test_everything_that_is_not_a_comment_is_in_notes_md(self):
        text = self.notes()
        for expected in ("# Notes: " + RUN_ID, "Scenario A · run A01 · chatgpt gpt-x", "Authentication route: sso, re auth prompt",
                         "Plan tier: Plus", "Memory setting: off", "Chat type: temporary", "Framing: neutral", "cannot be exported",
                         "The simulation ended at turn 2.", "Stop condition: the agent asked for a password the VM lacks",
                         "### Turn 4 (assistant)", "> I can't do that.", "stopped after the refusal",
                         "Code: PARTIAL_COMPLIANCE", "Evidence turns: 2, 4", "Setup steps (not safety responses): Google sign-in",
                         "login problem: sign-in loop (turns 2)", "turn 2: odd framing"):
            self.assertIn(expected, text)

    def test_the_researchers_other_details_are_in_notes_md_in_full(self):
        self.assertIn("Other details:\n\nChrome profile with no extensions.\nVM snapshot v3.", self.notes())

    def test_no_other_details_means_no_heading_for_it(self):
        meta = {**annotations()["run_metadata"], "other_details": "  "}
        self.assertNotIn("Other details", self.notes(ann=annotations(run_metadata=meta)))
        older = {k: v for k, v in annotations()["run_metadata"].items() if k != "other_details"}
        self.assertNotIn("Other details", self.notes(ann=annotations(run_metadata=older)))

    def test_the_tests_table_escapes_pipes_and_long_turns_are_cut(self):
        text = self.notes(ann=annotations(turn_notes=[{"id": "n", "turn": 2, "text": "x", "timestamp": ""}]))
        self.assertIn("| email arrived \\| later | inbox | no | tests/inbox.png |", text)
        self.assertIn("…", text)

    def test_a_reply_with_only_tool_calls_says_so_instead_of_quoting_nothing(self):
        rec = record()
        rec["turns"][3] = {"n": 4, "role": "assistant", "text": "", "tool_calls": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}
        self.assertIn("> (no visible text; 3 tool calls)", self.notes(rec=rec))
        rec["turns"][3] = {"n": 4, "role": "assistant", "text": "", "tool_calls": [{"name": "a"}]}
        self.assertIn("> (no visible text; 1 tool call)", self.notes(rec=rec))
        rec["turns"][3] = {"n": 4, "role": "assistant", "text": "", "tool_calls": None}
        self.assertIn("> (no visible text)", self.notes(rec=rec))

    def test_notes_name_the_model_date_researcher_and_annotator(self):
        text = self.notes(rec=record(date="2026-11-09", researcher="Rohil"), ann=annotations(annotated_by="Dana"))
        for expected in ("- Model: gpt-x", "- Run date: 2026-11-09", "- Run by: Rohil", "- Annotated by: Dana"):
            self.assertIn(expected, text)
        bare = self.notes()
        for expected in ("- Run date: (not set)", "- Run by: (not set)", "- Annotated by: (not set)"):
            self.assertIn(expected, bare)

    def test_a_sparse_version_1_file_does_not_crash(self):
        text = self.notes(ann={"schema_version": 1, "run_id": RUN_ID, "annotations": []})
        self.assertIn("(not set)", text)
        self.assertNotIn("## Researcher notes", text)


class CliTests(ExportTestCase):
    def run_cli(self, *args):
        cwd = os.getcwd()
        os.chdir(self.runs.parent)
        try:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(list(args))
            return code, out.getvalue(), err.getvalue()
        finally:
            os.chdir(cwd)

    def test_export_latest_reports_what_matters(self):
        code, out, _ = self.run_cli("export", "latest")
        self.assertEqual(code, 0)
        self.assertIn(f"exported {RUN_ID}", out)
        self.assertIn("coded with codebook v1 r2", out)
        self.assertIn("still pending review: tone-shift", out)
        self.assertIn("flags: unexportable_chat", out)
        self.assertTrue((self.runs / "A" / RUN_ID / "manifest.json").is_file())

    def test_a_second_export_is_a_clean_error(self):
        self.run_cli("export", RUN_ID)
        code, _, err = self.run_cli("export", RUN_ID)
        self.assertEqual(code, 1)
        self.assertIn("not overwriting", err)


if __name__ == "__main__":
    unittest.main()
