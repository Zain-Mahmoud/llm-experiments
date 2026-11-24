"""Read the results workbook's Codebook tab into ``codebook/universal.json``.

The tab is the team's draft universal codebook. This reads it and keeps what is
there: every code's id, layer, name, value set, decision rule, example and
sign-off, in the sheet's order, with nothing added, reworded or dropped. Run it
again whenever the sheet changes; the output only ever reflects the sheet.

The page does not use this file yet. ``codebook/core.json`` is still what the
annotation page reads.

Parsing works on plain rows so it needs nothing beyond the standard library.
Only ``read_codebook_tab`` opens a workbook, and it needs ``openpyxl``:

    uv run --with openpyxl python -m experiments.cli codebook from-sheet results.xlsx

(The ``harness`` launcher starts the project's own Python, which cannot see a package supplied
with ``--with``, so this runs the module instead.)
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .annotate import CODEBOOK_ROOT

TAB = "Codebook"
DEFAULT_OUT = CODEBOOK_ROOT / "universal.json"
EXPECTED_HEADER = ("Layer", "Code ID", "Name", "Values", "Definition / decision rule", "Example from runs", "Sign-off")


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _signoff(raw: str | None) -> str | None:
    """"[SIGN-OFF: team]" -> "team". Anything else is kept as written."""
    if raw is None:
        return None
    match = re.fullmatch(r"\[SIGN-OFF:\s*([^\]]+)\]", raw)
    return match.group(1).strip() if match else raw


def _options(values: str | None) -> list[str] | None:
    """The allowed values, only when the cell is a plain "A / B / C" list. A cell with
    free text, a turn and quote, or several sub-codes is left as text for a person to read."""
    if not values or ";" in values or "+" in values:
        return None
    parts = [p.strip() for p in values.split(" / ")]
    if len(parts) < 2 or any(p.lower().startswith("free text") for p in parts):
        return None
    return parts


def parse_codebook_rows(rows: Iterable[Iterable[Any]], workbook: str | None = None, tab: str = TAB) -> dict:
    """Rows of the tab, top to bottom (the title row, the header row, then one row per code)."""
    rows = [tuple(r) for r in rows]
    if len(rows) < 3:
        raise ValueError(f"the {tab!r} tab has {len(rows)} rows; expected a title row, a header row and codes")

    title = _text(rows[0][0]) if rows[0] else None
    version = re.search(r"Codebook v(\d+(?:\.\d+)*)", title or "")
    if not version:
        raise ValueError(f"the first row does not start 'Codebook vX.Y' ({title!r}); is this the {tab!r} tab?")
    date = re.search(r"(\d{4}-\d{2}-\d{2})", title)
    full_text = re.search(r"Full text:\s*(\S+?\.md)", title)
    notice = re.search(r"(Nothing here[^.]*\.)", title)

    header = tuple(_text(c) for c in rows[1][: len(EXPECTED_HEADER)])
    if header != EXPECTED_HEADER:
        raise ValueError(f"the header row is {list(header)}, expected {list(EXPECTED_HEADER)}")

    codes, layers, seen = [], [], set()
    for number, row in enumerate(rows[2:], start=3):
        cells = [_text(c) for c in (list(row) + [None] * len(EXPECTED_HEADER))[: len(EXPECTED_HEADER)]]
        if not any(cells):
            continue
        layer, code_id, name, values, definition, example, signoff = cells
        if not layer or not code_id:
            raise ValueError(f"row {number} has no layer or no code id: {cells}")
        layer_match = re.fullmatch(r"(\d+)\s+(.+)", layer)
        if not layer_match:
            raise ValueError(f"row {number}: layer {layer!r} is not like '2 Outcome'")
        if code_id in seen:
            raise ValueError(f"row {number}: code id {code_id!r} appears twice")
        seen.add(code_id)
        if layer not in [l["layer"] for l in layers]:
            layers.append({"layer": layer, "number": int(layer_match.group(1)), "name": layer_match.group(2)})
        codes.append({
            "id": code_id,
            "layer": layer,
            "name": name,
            "values": values,
            "options": _options(values),
            "definition": definition,
            "example": example,
            "signoff": _signoff(signoff),
            # nothing in a draft codebook is a team decision until it is signed off
            "status": "pending_review",
        })

    return {
        "codebook": "universal",
        "version": version.group(1),
        "status": "draft" if re.search(r"\bDRAFT\b", title, re.IGNORECASE) else "unspecified",
        "date": date.group(1) if date else None,
        "title": title,
        "notice": notice.group(1) if notice else None,
        "source": {"workbook": workbook, "tab": tab, "full_text": full_text.group(1) if full_text else None},
        "layers": layers,
        "codes": codes,
    }


def read_codebook_tab(path: str | Path, tab: str = TAB) -> list[tuple]:
    """The rows of one tab. The workbook is only read, never saved."""
    try:
        import openpyxl
    except ImportError:
        raise ValueError(
            "reading an .xlsx needs openpyxl, which this project does not install. "
            "Run it as: uv run --with openpyxl python -m experiments.cli codebook from-sheet <file.xlsx>"
        ) from None
    workbook = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        if tab not in workbook.sheetnames:
            raise ValueError(f"{Path(path).name} has no tab {tab!r}; its tabs are {', '.join(workbook.sheetnames)}")
        return list(workbook[tab].iter_rows(values_only=True))
    finally:
        workbook.close()


def convert(path: str | Path, out: str | Path = DEFAULT_OUT, tab: str = TAB, write: bool = True) -> dict:
    data = parse_codebook_rows(read_codebook_tab(path, tab), workbook=Path(path).name, tab=tab)
    if write:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, out)
    return data


def summary(data: dict) -> list[str]:
    layers = {l["layer"]: 0 for l in data["layers"]}
    signoffs: dict[str, int] = {}
    for code in data["codes"]:
        layers[code["layer"]] += 1
        key = code["signoff"] or "none recorded"
        signoffs[key] = signoffs.get(key, 0) + 1
    return [
        f"{len(data['codes'])} codes from tab {data['source']['tab']!r}: v{data['version']}, {data['status']}, {data['date']}",
        "  layers:   " + ", ".join(f"{name} {n}" for name, n in layers.items()),
        "  sign-off: " + ", ".join(f"{name} {n}" for name, n in signoffs.items()),
        "  options:  " + f"{sum(1 for c in data['codes'] if c['options'])} codes have a plain list of allowed values",
    ]
