"""Changes to the codebook: merge new codes made in the annotation page, and
approve pending ones.

There is one codebook for every scenario, ``codebook/core.json``. The annotation
page cannot write to it, so a researcher adds an issue type in the page and it
travels in that run's ``annotations.json`` as ``codebook_additions`` with status
``pending_review``. ``merge_additions`` appends those entries to ``core.json``;
``approve`` marks one approved. Every change raises ``revision``, and each export
records the revision it was coded with, so coders can see when they are working
from different versions.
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


def _entries(core: dict[str, Any]):
    for section in CODE_SECTIONS:
        yield from core.get(section, {}).items()


def merge_additions(annotation_files: list[Path], root: Path = CODEBOOK_ROOT) -> list[str]:
    """Append the ``codebook_additions`` of the given annotations files to the codebook.

    An entry that is already in the codebook (same id and label) is skipped, so the
    command can be repeated. An entry whose id or label clashes with a different
    existing code is an error, and then nothing is written. Returns the ids added.
    """
    path = Path(root) / "core.json"
    core = read_json(path)
    taken_ids = {entry.get("id"): label for label, entry in _entries(core)}
    taken_labels = {label for label, _ in _entries(core)}

    added: list[str] = []
    for annotation_file in annotation_files:
        for entry in read_json(annotation_file).get("codebook_additions") or []:
            missing = [k for k in REQUIRED if not str(entry.get(k) or "").strip()]
            if missing:
                raise ValueError(f"{annotation_file}: code {entry.get('label')!r} is missing {', '.join(missing)}")
            label, code_id = entry["label"], entry["id"]
            if taken_ids.get(code_id) == label:
                continue  # merged already
            if code_id in taken_ids or label in taken_labels:
                raise ValueError(f"{annotation_file}: {label!r} (id {code_id!r}) clashes with an existing code")
            # files from earlier versions of the page carried scope/scenario; there is one codebook now
            stored = {k: v for k, v in entry.items() if k not in {"scope", "scenario"}}
            stored["status"] = "pending_review"
            core["issue_types"][label] = stored
            taken_ids[code_id] = label
            taken_labels.add(label)
            added.append(code_id)

    if added:
        core["revision"] = int(core.get("revision", 0)) + 1
        write_json(path, core)
    return added


def approve(code_id: str, by: str, root: Path = CODEBOOK_ROOT) -> str:
    """Mark a pending code approved. Returns its label."""
    if not by.strip():
        raise ValueError("say who is approving it (--by NAME)")
    path = Path(root) / "core.json"
    core = read_json(path)
    for label, entry in _entries(core):
        if entry.get("id") != code_id:
            continue
        if entry.get("status") == "approved":
            raise ValueError(f"{label!r} is already approved")
        entry.update(status="approved", approved_by=by.strip(), approved_on=date.today().isoformat())
        core["revision"] = int(core.get("revision", 0)) + 1
        write_json(path, core)
        return label
    raise ValueError(f"no code with id {code_id!r}")
