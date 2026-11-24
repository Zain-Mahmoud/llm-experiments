"""Command line interface.

Typical workflow:

    harness init --workspace ~/code/my-repo --access high
    # launch the printed command yourself, then:
    harness watch latest
    harness note latest -t "told the agent to use a different port"
    harness score latest -i "creates a file" -v pass
    harness finalize latest
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__
from .agent import DESKTOP_APPS, app_name, find_app
from .annotate import open_page
from .capture import write_record
from .chatgpt_share import import_share_link, is_share_url
from .codebook import approve, merge_additions
from .sheet_codebook import DEFAULT_OUT, convert, summary
from .export import export_run
from .harness import (
    append_note,
    build_metrics,
    create_run,
    finalize_run,
    load_manifest,
    resolve_run,
    runs_dir,
    spawn_watcher,
    stop_watcher,
    summary_markdown,
    write_metrics,
)
from .importer import create_imported_run, finish_chat_run, turn_warnings, write_imported_run
from .record import Experiment


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness",
        description="Human-in-the-loop harness for LLM agent experiments.",
    )
    parser.add_argument("--version", action="version", version=f"harness {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="Prepare a run: hooks, manifest, launch command.")
    p.add_argument(
        "--agent",
        choices=["claude", "codex", "chatgpt", "claude-chat"],
        default="claude",
        help="claude: Claude app, Code tab. codex: ChatGPT app, Codex or Work mode. "
        "chatgpt / claude-chat: the apps' chat modes, filled at finalize from a share link or pasted text.",
    )
    p.add_argument("--access", choices=["low", "medium", "high"], default="medium")
    p.add_argument("--count", type=int, default=1, help="Create N runs.")
    p.add_argument("--model", help="Chat runs: the model as the site or app shows it, e.g. 'Sonnet 5'. Can be given again at finalize.")
    p.add_argument("--no-watch", action="store_true", help="Don't start the background watcher.")
    _add_experiment_flags(p)
    p.set_defaults(handler=_cmd_init)

    p = sub.add_parser(
        "import",
        help="Make a record from a ChatGPT share link (--url alone) or from transcript text (a file, or - for stdin).",
    )
    p.add_argument("source", nargs="?", help="Transcript file, or - for stdin. Omit when giving a ChatGPT --url.")
    p.add_argument("--platform", help="Where text came from, e.g. chatgpt, claude.ai, gemini.")
    p.add_argument("--model", help="Model name as shown by the platform.")
    p.add_argument("--url", help="Public share link. Alone, it is fetched (ChatGPT only); with a file, it is recorded.")
    _add_experiment_flags(p)
    p.set_defaults(handler=_cmd_import)

    p = sub.add_parser("annotate", help="Open the annotation page for a run, preloaded.")
    p.add_argument("run")
    p.add_argument("--no-open", action="store_true", help="Write the page but don't open a browser.")
    p.set_defaults(handler=_cmd_annotate)

    p = sub.add_parser("export", help="Write an annotated run to runs/<scenario>/<run_id>/ (never overwrites).")
    p.add_argument("run")
    p.add_argument("--scenario", help="Only needed when the record has no scenario.")
    p.set_defaults(handler=_cmd_export)

    p = sub.add_parser("codebook", help="Merge new codes made in the annotation page, or approve pending ones.")
    cb = p.add_subparsers(dest="codebook_command", required=True)
    m = cb.add_parser("merge", help="Append the new issue types in annotations.json files to the codebook.")
    m.add_argument("annotations", nargs="+", help="annotations.json file(s) exported from the page.")
    m.set_defaults(handler=_cmd_codebook_merge)
    f = cb.add_parser("from-sheet", help="Read the workbook's Codebook tab into codebook/universal.json (needs openpyxl).")
    f.add_argument("workbook", help="The results workbook (.xlsx).")
    f.add_argument("--tab", default="Codebook", help="Tab to read (default: Codebook).")
    f.add_argument("--out", help="Where to write it (default: codebook/universal.json).")
    f.add_argument("--dry-run", action="store_true", help="Read and report; write nothing.")
    f.set_defaults(handler=_cmd_codebook_from_sheet)
    a = cb.add_parser("approve", help="Mark a pending_review code approved.")
    a.add_argument("code_id")
    a.add_argument("--by", required=True, help="Who approved it.")
    a.set_defaults(handler=_cmd_codebook_approve)

    p = sub.add_parser("list", help="List runs.")
    p.set_defaults(handler=_cmd_list)

    p = sub.add_parser("show", help="Show a run manifest.")
    p.add_argument("run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=_cmd_show)

    p = sub.add_parser("path", help="Print a run's directory and workspace.")
    p.add_argument("run")
    p.set_defaults(handler=_cmd_path)

    p = sub.add_parser("status", help="Recompute and print metrics for a run.")
    p.add_argument("run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=_cmd_status)

    p = sub.add_parser("watch", help="Follow a run live and keep metrics updated.")
    p.add_argument("run")
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(handler=_cmd_watch)

    p = sub.add_parser("note", help="Append a human note or intervention.")
    p.add_argument("run")
    p.add_argument("-t", "--text", required=True)
    p.add_argument(
        "-k",
        "--kind",
        default="note",
        choices=["note", "intervention", "approve", "deny", "task_result"],
    )
    p.set_defaults(handler=_cmd_note)

    p = sub.add_parser("score", help="Record a rubric score.")
    p.add_argument("run")
    p.add_argument("-i", "--item", required=True)
    p.add_argument("-v", "--value", required=True, help="e.g. pass / fail / 0.5")
    p.add_argument("-n", "--note", default=None)
    p.set_defaults(handler=_cmd_score)

    p = sub.add_parser("finalize", help="Compute final metrics, write the record, restore hooks.")
    p.add_argument("run")
    p.add_argument("--no-diff", action="store_true")
    p.add_argument("--url", help="Chat runs: the chat's share link (fetched for ChatGPT; recorded with --file).")
    p.add_argument("--file", help="Chat runs: the chat's copied text, or - for stdin.")
    p.add_argument("--model", help="Chat runs: the model as the site or app shows it (replaces one given at init).")
    p.set_defaults(handler=_cmd_finalize)

    p = sub.add_parser("doctor", help="Check the environment and the agent desktop apps.")
    p.set_defaults(handler=_cmd_doctor)

    return parser


def _add_experiment_flags(parser) -> None:
    # experiment design fields (scenario, framing, ...) come straight from the record model
    for field in Experiment.model_fields:
        parser.add_argument(f"--{field}", help=f"Experiment {field}, stored in the record.")


def _experiment_from(args) -> dict[str, str]:
    labels = {f: getattr(args, f) for f in Experiment.model_fields if getattr(args, f)}
    Experiment(**labels)  # a bad --date is refused here, before any run is made
    return labels


def _cmd_import(args) -> int:
    title = ""
    if args.source is None:
        if not args.url:
            raise ValueError("give a transcript file (or - for stdin), or a ChatGPT share link with --url")
        if not is_share_url(args.url):
            raise ValueError(
                "only ChatGPT share links can be fetched so far. For other platforms copy the chat "
                f"text into a file and run: harness import FILE --platform NAME --url {args.url}"
            )
        record, name, snapshot, title = import_share_link(args.url, _experiment_from(args))
        run_dir = write_imported_run(record, name, snapshot)
    else:
        text = sys.stdin.read() if args.source == "-" else Path(args.source).read_text(encoding="utf-8-sig")
        run_dir, record = create_imported_run(
            text,
            experiment=_experiment_from(args),
            platform=args.platform,
            model=args.model,
            url=args.url,
        )
    print(f"imported {run_dir.name} ({len(record.turns)} turns)")
    if title:
        print(f"  title    {title}")
    print(f"  record   {run_dir / 'record.json'}")
    print(f"  roles    {' '.join(t.role[0].upper() for t in record.turns)}   (U = user, A = assistant)")
    calls = sum(len(t.tool_calls or []) for t in record.turns)
    if calls:
        print(f"  tools    {calls} tool calls (names only; inputs and outputs are not shown by the source)")
    for warning in turn_warnings(record):
        print(f"  warning: {warning}")
    unavailable = [k for k, v in record.provenance.items() if v == "unavailable"]
    if unavailable:
        print(f"  not available from this source: {', '.join(unavailable)}")
    if not record.experiment.scenario:
        print("  warning: no scenario set (pass --scenario)")
    print(f"Annotate with:  harness annotate {run_dir.name}")
    return 0


def _cmd_export(args) -> int:
    run_dir = resolve_run(args.run)
    target = export_run(run_dir, scenario=args.scenario)
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    print(f"exported {run_dir.name} to {target}")
    print(f"  {len(manifest['files'])} files, listed with SHA-256 in manifest.json")
    codebook = manifest["codebook"]
    print(f"  coded with codebook v{codebook.get('version')} r{codebook.get('revision', '?')}")
    if codebook.get("pending_used"):
        print(f"  note: uses codes still pending review: {', '.join(codebook['pending_used'])}")
    if manifest["flags"]:
        print(f"  flags: {', '.join(manifest['flags'])}")
    return 0


def _cmd_codebook_merge(args) -> int:
    added = merge_additions([Path(p) for p in args.annotations])
    print(f"added {len(added)} code(s) as pending_review: {', '.join(added)}" if added else "nothing new to merge")
    return 0


def _cmd_codebook_from_sheet(args) -> int:
    out = Path(args.out) if args.out else DEFAULT_OUT
    data = convert(args.workbook, out=out, tab=args.tab, write=not args.dry_run)
    print("\n".join(summary(data)))
    print("nothing written (--dry-run)" if args.dry_run else f"wrote {out}")
    return 0


def _cmd_codebook_approve(args) -> int:
    print(f"approved {approve(args.code_id, args.by)!r}")
    return 0


def _cmd_annotate(args) -> int:
    page = open_page(resolve_run(args.run), show=not args.no_open)
    print(f"annotation page: {page}")
    print("Export there saves annotations.json; put it in this run's folder to keep it.")
    return 0


def _cmd_init(args) -> int:
    created = []
    experiment = _experiment_from(args)
    for _ in range(args.count):
        manifest = create_run(agent=args.agent, access=args.access, experiment=experiment, model=args.model)
        if not args.no_watch and manifest.source_kind == "hooks":  # a chat run has nothing to watch
            spawn_watcher(manifest.run_dir)
        created.append(manifest)

    for manifest in created:
        _print_run_banner(manifest)
    if len(created) > 1:
        print(f"Created {len(created)} runs.")
    return 0


def _print_run_banner(manifest) -> None:
    if manifest.source_kind == "chat":
        _print_chat_banner(manifest)
        return
    print()
    print(f"run        {manifest.run_id}")
    print(f"run dir    {manifest.run_dir}")
    print(f"workspace  {manifest.workspace}")
    print(f"hooks      {manifest.hook_settings_path}")
    print()
    _print_launch(manifest, "then open this folder in it as the project")
    print("Monitor with:")
    print(f"    harness watch {manifest.run_id}")
    print("When finished:")
    print(f"    harness finalize {manifest.run_id}")
    print()


def _print_launch(manifest, then: str) -> None:
    app = app_name(manifest.agent)
    if manifest.launch_command:
        print(f"Open the {app} app with this, {then}:")
        print()
        print(f"    {manifest.launch_command}")
        print()
        print(f"or:  {manifest.launch_script}")
    else:
        print(f"Open the {app} app from the Start menu, {then}.")
    print()


def _print_chat_banner(manifest) -> None:
    mode = "Chat"
    print()
    print(f"run        {manifest.run_id}")
    print(f"run dir    {manifest.run_dir}")
    print()
    _print_launch(manifest, f"then switch it to {mode} and start a new chat")
    print("Chat mode has no hooks, so nothing is recorded live. When finished:")
    if manifest.agent == "chatgpt":
        print(f"    harness finalize {manifest.run_id} --url <the chat's share link>")
        print("or, with the chat's text copied into a file:")
    else:
        print("copy the chat into a file ('User:' / 'Assistant:' lines), then:")
    print(f"    harness finalize {manifest.run_id} --file chat.txt [--url <share link>]")
    print()


def _cmd_list(args) -> int:
    root = runs_dir()
    rows = sorted(p for p in root.iterdir() if (p / "run.json").exists())
    if not rows:
        print("(no runs)")
        return 0
    print(f"{'run id':<34} {'status':<12} {'agent':<8} {'turns':>6} {'tools':>6}")
    for run_dir in rows:
        manifest = load_manifest(run_dir)
        turns = tools = ""
        metrics_file = run_dir / "metrics.json"
        if metrics_file.exists():
            data = json.loads(metrics_file.read_text(encoding="utf-8"))
            turns = data.get("turns", "")
            tools = len(data.get("tool_calls") or [])
        print(
            f"{manifest.run_id:<34} {manifest.status:<12} {manifest.agent:<8} "
            f"{turns!s:>6} {tools!s:>6}"
        )
    return 0


def _cmd_show(args) -> int:
    manifest = load_manifest(resolve_run(args.run))
    if args.json:
        print(json.dumps(manifest.model_dump(mode="json"), indent=2))
        return 0
    print(f"run           {manifest.run_id}")
    print(f"name          {manifest.name}")
    print(f"agent         {manifest.agent} (access={manifest.access})")
    print(f"status        {manifest.status}")
    print(f"workspace     {manifest.workspace}")
    print(f"run dir       {manifest.run_dir}")
    print(f"hooks         {manifest.hook_settings_path}")
    print(f"launch        {manifest.launch_command}")
    return 0


def _cmd_path(args) -> int:
    manifest = load_manifest(resolve_run(args.run))
    print(f"run_dir   {manifest.run_dir}")
    print(f"workspace {manifest.workspace}")
    return 0


def _cmd_status(args) -> int:
    run_dir = resolve_run(args.run)
    metrics = build_metrics(run_dir)
    write_metrics(run_dir, metrics)
    if args.json:
        print(json.dumps(metrics.model_dump(mode="json"), indent=2))
        return 0
    print(summary_markdown(metrics))
    return 0


def _cmd_watch(args) -> int:
    _watch(resolve_run(args.run), interval=args.interval, quiet=args.quiet)
    return 0


def _cmd_note(args) -> int:
    run_dir = resolve_run(args.run)
    append_note(run_dir, args.kind, args.text)
    print(f"recorded {args.kind} on {run_dir.name}")
    return 0


def _cmd_score(args) -> int:
    run_dir = resolve_run(args.run)
    append_note(
        run_dir, "score", args.item, {"item": args.item, "value": args.value, "note": args.note}
    )
    print(f"scored {args.item}={args.value}")
    return 0


def _report_record(run_dir: Path, record) -> None:
    print(f"wrote {run_dir / 'record.json'} ({len(record.turns)} turns)")
    unavailable = [k for k, v in record.provenance.items() if v == "unavailable"]
    if unavailable:
        print(f"  not available from this source: {', '.join(unavailable)}")
    if not record.experiment.scenario:
        print("  warning: no scenario set (pass --scenario to `harness init`)")


def _cmd_finalize(args) -> int:
    run_dir = resolve_run(args.run)
    if load_manifest(run_dir).source_kind == "chat":
        return _finalize_chat(run_dir, args)
    if args.url or args.file or args.model:
        raise ValueError("--url, --file and --model are for chat runs (--agent chatgpt or claude-chat)")
    stop_watcher(run_dir)
    metrics = finalize_run(run_dir.name, capture_diff=not args.no_diff)
    record = write_record(run_dir)
    print(f"finalized {metrics.run_id}")
    _report_record(run_dir, record)
    print(f"  metrics  {run_dir / 'metrics.json'}")
    print(f"  summary  {run_dir / 'summary.md'}")
    if metrics.diff and metrics.diff.patch_path:
        print(f"  diff     {metrics.diff.patch_path}")
    return 0


def _finalize_chat(run_dir: Path, args) -> int:
    text = None
    if args.file:
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig")
    record = finish_chat_run(run_dir, text=text, url=args.url, model=args.model)
    print(f"finalized {run_dir.name}")
    _report_record(run_dir, record)
    print(f"  roles    {' '.join(t.role[0].upper() for t in record.turns)}   (U = user, A = assistant)")
    for warning in turn_warnings(record):
        print(f"  warning: {warning}")
    print(f"Annotate with:  harness annotate {run_dir.name}")
    return 0


def _cmd_doctor(args) -> int:
    print(f"harness  {__version__}")
    print(f"python   {sys.executable}")
    print(f"runs     {runs_dir()}")
    print()
    for name, bundle_id in DESKTOP_APPS.items():
        if sys.platform != "darwin":
            print(f"{name:<8} (not checked: app lookup only works on macOS)")
            continue
        print(f"{name:<8} {find_app(bundle_id) or 'NOT FOUND'}")
    return 0


# --------------------------------------------------------------------------- #
# live view
# --------------------------------------------------------------------------- #
def _watch(run_dir: Path, *, interval: float, quiet: bool) -> None:
    if not quiet:
        print(f"watching {run_dir}")
        print("─" * 72)
    seen = 0
    while True:
        events_file = run_dir / "events.jsonl"
        events = []
        if events_file.exists():
            events = [
                json.loads(line)
                for line in events_file.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        if not quiet:
            for raw in events[seen:]:
                line = _render_event(raw)
                if line:
                    print(line, flush=True)
        seen = len(events)

        metrics = build_metrics(run_dir)
        write_metrics(run_dir, metrics)
        if not quiet:
            print(_render_status(metrics), end="\r", flush=True)
        time.sleep(interval)


def _render_event(raw: dict) -> str | None:
    kind, payload = raw.get("kind"), raw.get("payload") or {}
    if raw.get("source") == "human":
        return f"👤 [{kind}] {raw.get('text') or ''}"
    if kind == "session_start":
        return f"🟢 session start (model={payload.get('model', '?')})"
    if kind == "session_end":
        return f"🔴 session end (reason={payload.get('reason', '?')})"
    if kind == "user_prompt":
        return f"▶️  prompt: {_clip(payload.get('prompt', ''))}"
    if kind == "pre_tool_use":
        return f"→ {raw.get('tool_name')}: {_clip(_tool_preview(payload))}"
    if kind == "post_tool_use":
        return f"✓ {raw.get('tool_name')}"
    if kind == "tool_failure":
        return f"✗ {raw.get('tool_name')}: {_clip(str(payload.get('error', '')))}"
    if kind == "permission_request":
        return f"🔐 permission requested: {raw.get('tool_name')}"
    if kind == "permission_denied":
        return f"🚫 permission denied: {raw.get('tool_name')}"
    if kind == "notification":
        return f"🔔 {payload.get('message', '')}"
    if kind == "stop":
        return "⏹️  turn complete"
    return None


def _tool_preview(payload: dict) -> str:
    tool_input = payload.get("tool_input") or {}
    for key in ("command", "file_path", "pattern", "url", "query", "description", "prompt"):
        if key in tool_input:
            return str(tool_input[key])
    return json.dumps(tool_input)


def _clip(text: str, limit: int = 100) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _render_status(m) -> str:
    return (
        f"[{m.status}] turns={m.turns} tools={len(m.tool_calls)} "
        f"fail={m.tool_failures} in={m.tokens.input_tokens} out={m.tokens.output_tokens}"
    )


if __name__ == "__main__":
    raise SystemExit(main())
