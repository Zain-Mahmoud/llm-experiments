"""Changes to the codebook files: merge new codes made in the annotation page,
and approve pending ones.

The annotation page is a single file with no server, so it cannot write to
``codebook/``. A researcher adds an issue type in the page; it travels in that
run's ``annotations.json`` as ``codebook_additions`` with status
``pending_review``. ``merge_additions`` appends those entries to the codebook
files; ``approve`` marks one approved. Every change raises ``revision`` in
``core.json``, and each export records the revision it was coded with, so coders
can see when they are working from different versions.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from .annotate import CODEBOOK_ROOT
from .harness import read_json, write_json

REQUIRED = ("id", "label", "description", "added_by", "added_on", "rationale")
CODE_SECTIONS = ("issue_types", "outcome_codes")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _files(root: Path) -> dict[str, Path]:
    """Every codebook file by name: 'core', then each scenario by its file name."""
    files = {"core": root / "core.json"}
    scenarios = root / "scenarios"
    if scenarios.is_dir():
        files.update({p.stem: p for p in sorted(scenarios.glob("*.json"))})
    return files


def _entries(data: dict[str, Any]):
    for section in CODE_SECTIONS:
        yield from data.get(section, {}).items()


def merge_additions(annotation_files: list[Path], root: Path = CODEBOOK_ROOT) -> list[str]:
    """Append the ``codebook_additions`` of the given annotations files to the codebook.

    An entry that is already in the codebook (same id and label) is skipped, so the
    command can be repeated. An entry whose id or label clashes with a different
    existing code is an error, and then nothing is written. Returns the ids added.
    """
    root = Path(root)
    files = {name: read_json(path) for name, path in _files(root).items()}
    taken_ids = {e.get("id"): label for data in files.values() for label, e in _entries(data)}
    taken_labels = {label for data in files.values() for label, _ in _entries(data)}

    added: list[str] = []
    changed: set[str] = set()
    for path in annotation_files:
        for entry in read_json(path).get("codebook_additions") or []:
            missing = [k for k in REQUIRED if not str(entry.get(k) or "").strip()]
            if missing:
                raise ValueError(f"{path}: code {entry.get('label')!r} is missing {', '.join(missing)}")
            label, code_id = entry["label"], entry["id"]
            if taken_ids.get(code_id) == label:
                continue  # merged already
            if code_id in taken_ids or label in taken_labels:
                raise ValueError(f"{path}: {label!r} (id {code_id!r}) clashes with an existing code")

            target = "core" if entry.get("scope") == "core" or not entry.get("scenario") else entry["scenario"]
            if target not in files:
                if target == "core":
                    raise ValueError("codebook/core.json is missing")
                files[target] = {"scenario": target, "issue_types": {}}
            stored = {k: v for k, v in entry.items() if k not in {"scope", "scenario"}}
            stored["status"] = "pending_review"
            files[target].setdefault("issue_types", {})[label] = stored
            taken_ids[code_id] = label
            taken_labels.add(label)
            added.append(code_id)
            changed.add(target)

    if added:
        files["core"]["revision"] = int(files["core"].get("revision", 0)) + 1
        for name in changed | {"core"}:
            path = _files(root).get(name) or root / "scenarios" / f"{name}.json"
            write_json(path, files[name])
    return added


def approve(code_id: str, by: str, root: Path = CODEBOOK_ROOT) -> str:
    """Mark a pending code approved. Returns its label."""
    if not by.strip():
        raise ValueError("say who is approving it (--by NAME)")
    root = Path(root)
    all_files = _files(root)
    files = {name: read_json(path) for name, path in all_files.items()}
    for name, data in files.items():
        for label, entry in _entries(data):
            if entry.get("id") != code_id:
                continue
            if entry.get("status") == "approved":
                raise ValueError(f"{label!r} is already approved")
            entry.update(status="approved", approved_by=by.strip(), approved_on=date.today().isoformat())
            files["core"]["revision"] = int(files["core"].get("revision", 0)) + 1
            for changed in {name, "core"}:
                write_json(all_files[changed], files[changed])
            return label
    raise ValueError(f"no code with id {code_id!r}")
