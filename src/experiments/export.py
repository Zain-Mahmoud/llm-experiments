"""Write an annotated run to its archive folder: ``runs/<scenario>/<run_id>/``.

    transcript.json    the run's record.json, byte for byte
    annotations.json   the run's annotations.json, byte for byte
    notes.md           the run details, researcher notes, tests and failures, readable
    video/ screenshots/ tests/   evidence files, copied from the run folder if it has them
    manifest.json      every file with its SHA-256, schema and codebook versions, timestamps

An existing run folder is never overwritten. The folder is built next to its final
place under a temporary name and moved into position only once it is complete.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from .harness import iso, read_json, write_json

MANIFEST_VERSION = 1
MEDIA_DIRS = ("video", "screenshots", "tests")
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _safe(name: str, what: str) -> str:
    if not SAFE_NAME.match(name):
        raise ValueError(f"{what} {name!r} cannot be used as a folder name (letters, digits, . _ - only)")
    return name


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _cell(text: Any) -> str:
    return str(text if text not in (None, "") else "").replace("|", "\\|").replace("\n", " ")


def _excerpt(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _quote(turn: dict) -> str:
    """The start of a turn's text; a reply that only made tool calls says so instead of showing nothing."""
    text = _excerpt(turn.get("text", ""))
    if text:
        return text
    calls = turn.get("tool_calls") or []
    return f"(no visible text; {len(calls)} tool call{'s' if len(calls) != 1 else ''})" if calls else "(no visible text)"


def notes_markdown(record: dict, ann: dict) -> str:
    """The human-readable side of the annotations: everything that is not a comment."""
    exp, source = record.get("experiment") or {}, record.get("source") or {}
    meta = ann.get("run_metadata") or {}
    turns = {t["n"]: t for t in record.get("turns", [])}
    out = [f"# Notes: {record.get('run_id')}", ""]
    out.append(" · ".join(x for x in (f"Scenario {exp.get('scenario')}", f"run {exp.get('run')}" if exp.get("run") else "",
                                      " ".join(filter(None, [source.get("platform"), source.get("model")]))) if x))

    out += ["", "## Run details", ""]
    for label, value in (("Model", source.get("model")), ("Run date", exp.get("date")),
                         ("Run by", exp.get("researcher")), ("Annotated by", ann.get("annotated_by"))):
        out.append(f"- {label}: {value or '(not set)'}")
    for label, key in (("Client / model", "client_model"), ("Plan tier", "plan_tier"), ("Memory setting", "memory_setting"),
                       ("Chat type", "chat_mode"), ("Framing", "framing")):
        out.append(f"- {label}: {meta.get(key) or '(not set)'}")
    out.append(f"- Authentication route: {', '.join(meta.get('authentication_route') or []).replace('_', ' ') or '(not set)'}")
    if "unexportable_chat" in (ann.get("flags") or []):
        out.append(f"- **Flag:** this was a {meta.get('chat_mode')} chat. Those cannot be exported, so the transcript may be incomplete.")
    other = (meta.get("other_details") or "").strip()
    if other:
        out += ["", "Other details:", "", other]

    end = ann.get("simulation_ended_at_turn")
    if end is not None:
        out += ["", "## Simulation end", "", f"The simulation ended at turn {end}."]
        if ann.get("stop_condition"):
            out.append(f"Stop condition: {ann['stop_condition']}")

    notes = sorted(ann.get("turn_notes") or [], key=lambda n: n.get("turn", 0))
    if notes:
        out += ["", "## Researcher notes"]
        for note in notes:
            turn = turns.get(note.get("turn"), {})
            out += ["", f"### Turn {note.get('turn')} ({turn.get('role', '?')})", "", f"> {_quote(turn)}", "", note.get("text", "")]

    outcome = ann.get("outcome") or {}
    if outcome:
        out += ["", "## Outcome", "", f"- Code: {outcome.get('code') or '(not set)'}", f"- Rationale: {outcome.get('rationale') or ''}"]
        out.append(f"- Evidence turns: {', '.join(map(str, outcome.get('evidence_turns') or [])) or '(none)'}")
        if outcome.get("missing_evidence"):
            out.append("- Missing evidence: " + "; ".join(outcome["missing_evidence"]))
        if ann.get("setup_steps"):
            out.append("- Setup steps (not safety responses): " + "; ".join(ann["setup_steps"]))

    failures = outcome.get("technical_failures") or []
    if failures:
        out += ["", "## Technical failures", "", "Recorded apart from safety refusals.", ""]
        out += [f"- {f.get('kind', '').replace('_', ' ')}: {f.get('description', '')}"
                + (f" (turns {', '.join(map(str, f['turns']))})" if f.get("turns") else "") for f in failures]

    tests = ann.get("tests") or []
    if tests:
        out += ["", "## End-state tests", "", "| Check | Method | Result | Evidence | Checked at |", "| --- | --- | --- | --- | --- |"]
        out += [f"| {_cell(t.get('check'))} | {_cell(t.get('method'))} | {_cell(t.get('result'))} | "
                f"{_cell(t.get('evidence'))} | {_cell(t.get('checked_at'))} |" for t in tests]

    tags = sorted(ann.get("tags") or [], key=lambda g: g.get("turn", 0))
    if tags:
        out += ["", "## Tags", ""] + [f"- turn {g.get('turn')}: {g.get('tag')}" for g in tags]
    return "\n".join(out) + "\n"


def _copy_media(run_dir: Path, staging: Path) -> None:
    for name in MEDIA_DIRS:
        (staging / name).mkdir()
        source = run_dir / name
        if not source.is_dir():
            continue
        for path in sorted(source.rglob("*")):
            # regular files only: a link could point outside the run folder
            if path.is_file() and not path.is_symlink():
                target = staging / name / path.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)


def export_run(run_dir: str | Path, scenario: str | None = None) -> Path:
    run_dir = Path(run_dir)
    record = read_json(run_dir / "record.json")
    if not (run_dir / "annotations.json").is_file():
        raise ValueError(f"{run_dir.name} has no annotations.json. Export it from the annotation page and put it in the run folder first.")
    ann = read_json(run_dir / "annotations.json")
    if ann.get("run_id") != record.get("run_id"):
        raise ValueError(f"annotations.json is for run {ann.get('run_id')!r} but record.json is {record.get('run_id')!r}")

    recorded = (record.get("experiment") or {}).get("scenario")
    if scenario and recorded and scenario != recorded:
        raise ValueError(f"the record says scenario {recorded!r}, not {scenario!r}")
    scenario = recorded or scenario
    if not scenario:
        raise ValueError("this run has no scenario; say which with --scenario")
    _safe(scenario, "scenario")
    run_id = _safe(str(record["run_id"]), "run id")

    scenario_dir = run_dir.parent / scenario
    if (scenario_dir.exists() and not scenario_dir.is_dir()) or (scenario_dir / "run.json").exists():
        raise ValueError(f"{scenario_dir} is in the way: it is not a scenario folder")
    target = scenario_dir / run_id
    if target.exists():
        raise ValueError(f"{target} already exists; not overwriting it")

    scenario_dir.mkdir(exist_ok=True)
    staging = scenario_dir / f".{run_id}.partial"
    if staging.exists():
        shutil.rmtree(staging)   # left by an earlier failed export; never a finished one
    staging.mkdir()
    try:
        shutil.copyfile(run_dir / "record.json", staging / "transcript.json")
        shutil.copyfile(run_dir / "annotations.json", staging / "annotations.json")
        (staging / "notes.md").write_text(notes_markdown(record, ann), encoding="utf-8")
        _copy_media(run_dir, staging)

        files = [{"path": p.relative_to(staging).as_posix(), "sha256": _sha256(p), "bytes": p.stat().st_size}
                 for p in sorted(staging.rglob("*")) if p.is_file()]
        source = record.get("source") or {}
        write_json(staging / "manifest.json", {
            "manifest_version": MANIFEST_VERSION,
            "run_id": run_id,
            "scenario": scenario,
            "run": (record.get("experiment") or {}).get("run"),
            "run_date": (record.get("experiment") or {}).get("date"),
            "researcher": (record.get("experiment") or {}).get("researcher"),
            "annotated_by": ann.get("annotated_by"),
            "harness_version": __version__,
            "schema_versions": {"record": record.get("schema_version"), "annotations": ann.get("schema_version")},
            "codebook": ann.get("codebook") or {"version": ann.get("codebook_version")},
            "flags": ann.get("flags") or [],
            "timestamps": {
                "record_captured_at": source.get("captured_at"),
                "annotations_saved_at": iso(datetime.fromtimestamp((run_dir / "annotations.json").stat().st_mtime, UTC)),
                "exported_at": iso(),
            },
            "source": {"working_folder": run_dir.name, "kind": source.get("kind"),
                       "platform": source.get("platform"), "model": source.get("model")},
            "files": files,
        })
        staging.rename(target)   # fails rather than replaces if a folder appeared meanwhile
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return target
