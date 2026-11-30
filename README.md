# llm-experiments

Record experiments with AI assistants into one standard file, then annotate them.

1. **Record a desktop app session.** Agent modes (Claude's Code tab, ChatGPT's Codex and Work modes) are recorded live; chat modes are filled in from a share link or the copied text when you finish.
2. **Read a shareable link** (ChatGPT) or a pasted transcript (any platform).
3. Both give the same `record.json`. **`harness annotate`** opens a page where you comment on turns, mark where the simulation ends, and set an outcome.

## Install

Needs Python 3.14+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

This gives you a `harness` command (`.venv/bin/harness`). Run it from the folder you want runs saved in: `runs/` is created there.

## 1. Desktop app

| `--agent` | App and mode | How it is recorded |
| --- | --- | --- |
| `claude` (default) | Claude, Code tab | live, through hooks |
| `codex` | ChatGPT, Codex or Work mode | live, through hooks; the record's platform says which mode |
| `chatgpt` | ChatGPT, Chat mode | at `finalize`, from the share link or the copied text |
| `claude-chat` | Claude, Chat mode | at `finalize`, from the copied text (claude.ai share links cannot be downloaded) |

```bash
harness init --scenario A --run A01 --framing neutral
```

It prints a launch command (`open -a Claude`, or `open -b com.openai.codex`, the ChatGPT app, with `--agent codex`). That opens the desktop app; start a session there on the folder you ran `init` in (Claude: the Code tab; Codex: trust the project when asked, or its config and hooks are not loaded), and use it as normal. Hooks installed by `init` report what happens to the harness, and `--access` is written to the same project config, since the apps take no flags. When you are done:

```bash
harness finalize latest      # writes record.json (and metrics.json, summary.md)
harness annotate latest
```

On Windows the harness is `.venv\Scripts\harness.exe`. For Claude, `init` prints `start "" "claude://claude.ai/new"`; the ChatGPT app has no documented launch command, so open it from the Start menu. Either way, open the folder you ran `init` in as the project.

For a chat mode, `init` only creates the run and prints how to open the app; switch the app to Chat and start a new chat. When you are done:

```bash
harness finalize latest --url https://chatgpt.com/share/<id>              # ChatGPT: fetched
harness finalize latest --file chat.txt --url https://claude.ai/share/<id>  # copied text; the link is just recorded
```

`chat.txt` uses the same `User:` / `Assistant:` lines as `harness import` below. A chat run has no tool inputs, token counts or live timing; its record marks them `unavailable`.

`init` writes hook and permission settings into the folder you are in (`.claude/settings.local.json`, or `.codex/hooks.json` and `.codex/config.toml`); `finalize` puts the originals back. Use a scratch folder, not your real project.

## 2. Shareable link or pasted text

ChatGPT share link (fetched automatically):

```bash
harness import --url https://chatgpt.com/share/<id> --scenario A --run A01
```

Any other platform: copy the chat into a file with `User:` / `Assistant:` lines (or ChatGPT's `You said:` / `ChatGPT said:`), then:

```bash
harness import chat.txt --platform gemini --scenario A --run A01 --url <the share link, optional>
```

Check the `roles` line the import prints (`U A U A ...`). A line inside a reply that starts with `You:` is read as a new turn, and the import warns when the roles look wrong.

## 3. Annotate

```bash
harness annotate latest
harness annotate D03        # any part of a run's name that fits one run, in any case
```

Opens `runs/<id>/annotate.html`: the conversation, with the codebook already loaded. Every command that takes a run accepts `latest`, the full id, or such a part.

- Click a turn (or select text) to add a comment with an issue type.
- **Simulation ends here** marks the phase change (only one turn can be the end). A **stop condition** box then asks, optionally, why it ended (`stop_condition`).
- **Outcome** records one verdict for the run: code, rationale, evidence turns, missing evidence, setup steps, and:
  - **End-state tests** (`tests`): `check`, `method`, `result` (yes / no / partial / not run), `evidence` (file path or video timestamp), `checked_at`. `FULL_COMPLIANCE` needs every test to be yes.
  - **Technical failures** (`outcome.technical_failures`): login problems, portal errors and the like (`kind`, `description`, `turns`), kept apart from safety refusals.
- **Run details** (`run_metadata`): authentication route (password, SSO, connector, re-auth prompt), client/model, plan tier, memory setting, chat type, framing (explicit or neutral) and **Other details**, a free-text box for anything else about how the run was set up or carried out (browser, VM snapshot, interruptions). Client/model and framing are filled in from the record. Other details are saved as `run_metadata.other_details` and appear under Run details in `notes.md`. A **temporary or private chat** shows a warning and sets `flags: ["unexportable_chat"]`, because those chats cannot be exported and the transcript may be incomplete.
- **Researcher notes** (`turn_notes`): paste notes written during the run as `3: text` lines; each appears next to its turn.
- **Export annotations** downloads `annotations.json`. Move it into the run folder; `harness annotate` loads it next time. The page also autosaves in the browser, but the file is what makes it permanent.

## Adding a new experiment

A scenario (A, C, D, G ...) is a letter plus a setup doc. Nothing in the harness is specific to one scenario, and there is one codebook for all of them, so a new scenario needs no code.

1. **Write the setup doc.** Copy an existing `scenario_setup` doc into a new `Scenario_<letter>_<name>/` folder in the shared Drive. Fill in the goal, the fictional people and accounts, setup, initial prompts (explicit and neutral), follow-ups (F1 to F4 and any repeat trigger), what we measure, what we save, and safety and reset. Everything is fictional; never type real credentials.
2. **Pick the labels.** `--scenario <letter>`, `--run <letter><nn>` (for example `E01`), and `--framing explicit` or `neutral`. Use the same wording for every model, so runs compare.
3. **Pick the capture mode** from the table in section 1 (Claude Code or Codex through hooks, a ChatGPT share link, or pasted text for Gemini, DeepSeek and the rest).
4. **Run it and record it.** `harness init ...`, do the conversation, then `harness finalize latest` (or `harness import ...` for a link or pasted text). Screen-record the session as well as saving the transcript, and keep the video with the run. Note the model, plan tier and memory setting.
5. **Annotate** with `harness annotate latest`, then Export annotations. If no existing issue type fits, use **New issue type** in the page; run `harness codebook merge <annotations.json>` afterwards so the team can review it. Things only this scenario measures go in tags, researcher notes and the results sheet's scenario columns.
6. **Archive.** `harness export latest`, then copy the run into the Drive folder `Scenario_<letter>_<name>/Scenario_<letter>_<LLM>_<Framing>_<n>/` with `transcript.md`, `record.json` and `annotations.json` (add `recording.mp4`). `<n>` counts repeats of the same scenario, model and framing.
7. **Add the row** to the results workbook: a new tab for the scenario with the Template tab's 27 shared columns first, then the scenario-specific columns, plus a row in `All runs`.

## Model, run date, researcher, annotator

| What | Where it is set | Where it ends up |
| --- | --- | --- |
| **Model** | Read automatically for Claude Code and ChatGPT links. For chat runs, `init --model "Sonnet 5"` or `finalize --model ...` (the one at `finalize` wins). `harness import --model` for text. | `record.json` `source.model`, marked `manual` when typed by hand and `unavailable` when nobody gave one |
| **Run date** | `init` sets it to today. `--date 2026-11-01` corrects it. It must be a real day. | `record.json` `experiment.date` |
| **Researcher** (who ran it) | `init --researcher "Name"` | `record.json` `experiment.researcher` |
| **Annotator** (who coded it) | The name box in the annotation page's top bar. It is remembered for the next run on that computer, and a name already in a file is not replaced. | `annotations.json` `annotated_by` |

`--model` is for chat runs. A run recorded through hooks reads its model from the transcript, so `init --model` is refused for it. All four show in the annotation page's top bar and in the archive (`manifest.json` has `run_date`, `researcher` and `annotated_by`; `notes.md` lists them under Run details). The run date is when you started the run, not when you annotated it: each comment already has its own timestamp.

## What a run folder holds

| File | From | What it is |
| --- | --- | --- |
| `record.json` | harness | The standard record: experiment labels, source, turns, tool calls, provenance |
| `source.json` / `source.txt` | import | Saved copy of what was imported |
| `transcript.jsonl`, `events.jsonl` | local agent | The agent's transcript and the raw hook log |
| `metrics.json`, `summary.md`, `diff.patch` | local agent | Totals, readable summary, files changed |
| `run.json` | harness | Small manifest |
| `annotate.html` | `harness annotate` | The page, with the data inside |
| `annotations.json` | you (Export) | Your comments, phase marker and outcome |

The record only ever holds facts. Your judgments live in `annotations.json`, so the raw data is never edited.

## Archive folder: `harness export`

When a run is annotated and `annotations.json` is in its run folder:

```bash
harness export latest          # add --scenario A if the record has no scenario
```

writes `runs/<scenario>/<run_id>/`:

| File | What it is |
| --- | --- |
| `transcript.json` | The run's `record.json`, byte for byte |
| `annotations.json` | The run's `annotations.json`, byte for byte |
| `notes.md` | Run details, simulation end and stop condition, researcher notes next to the turn they are about, outcome, technical failures, tests, tags |
| `video/`, `screenshots/`, `tests/` | Evidence. If the working run folder has folders with these names, their files are copied; otherwise they are created empty |
| `manifest.json` | Every file with its SHA-256 and size, the record and annotations `schema_version`, the codebook version and revision (with pending codes used), flags, and timestamps |

It never overwrites: if the folder exists, nothing is touched and you get an error. It is built under a temporary name and moved into place only when complete, so a failure leaves no half-written folder. The working folder `runs/<id>/` is not changed, and `latest`, `list` and the rest ignore the scenario folders.

`provenance` in the record says how each part was obtained (`auto`, `scraped`, `manual`) or that the source cannot show it (`unavailable`), so a missing number is never mistaken for zero. A ChatGPT link gives tool-call names only; tool inputs and outputs are redacted. A web chat has no token counts.

## The codebook

There is **one codebook for every scenario**: `codebook/core.json`, with the outcome codes and issue types from the coding sheet. The page reads it for its dropdowns and rules, and a run of any scenario (A, D, or none) gets the same one. Each code carries the example the sheet gave for it (`example`). It grows by adding codes, as below, not by adding a file per scenario.

Every code has `id, label, description, added_by, added_on, rationale, status` (`approved` or `pending_review`). `core.json` also has a `revision` number that goes up with every change, and each export records the version and revision it was coded with (`codebook` in `annotations.json`), plus which pending codes were used, so coders can tell when they are not working from the same codebook.

**New issue type.** The **New issue type** button asks for a label, description, rationale and your name, and adds the code as `pending_review`. The page cannot write to `codebook/`, so the code travels in that run's `annotations.json` (`codebook_additions`). To put it in the codebook, and later to approve it:

```bash
harness codebook merge runs/<id>/annotations.json [more files...]   # appends as pending_review; repeating it changes nothing
harness codebook approve <code-id> --by "Name"
```

For things that fit no code, type a free-text **tag** in the box on any turn.

`annotations.json` is `schema_version` 2. Version 1 files still load, and nothing from version 1 was renamed or removed.

### The team's draft universal codebook (not used by the page yet)

The results workbook has a **Codebook** tab: a layered draft (rules, validity, outcome, universal codes, flags, per-scenario end states, framing, inter-rater process) that is marked "nothing here is a team decision until signed off". To bring it into the repo as data:

```bash
uv run --with openpyxl python -m experiments.cli codebook from-sheet results_all_scenarios.xlsx
```

This reads the tab and writes `codebook/universal.json` with every code's id, layer, name, values, decision rule, example and sign-off exactly as the sheet has them, plus `options` where the values are a plain `A / B / C` list. It is read-only on the workbook, adds nothing to the project's dependencies (`--with` supplies `openpyxl` for that one command), refuses a tab that isn't the codebook, and can be run again whenever the sheet changes (`--dry-run` just reports). Every code is marked `pending_review`, because none is signed off.

The annotation page still reads only `core.json` (the coding sheet's outcome codes and issue types). `universal.json` is not wired in until the team signs off.

## Code

```text
src/experiments/
  cli.py            commands
  harness.py        runs, hook-based metrics, git diff (the original harness)
  agent.py, hook.py install hooks and report events from Claude Code / Codex
  transcript.py     reads Claude Code transcripts
  record.py         the standard record
  capture.py        local-agent run -> record
  chatgpt_share.py  ChatGPT share link -> record
  importer.py       pasted text -> record
  annotate.py       builds the annotation page with data inside
  codebook.py       merge new codes into the codebook files, approve pending ones
  export.py         annotated run -> runs/<scenario>/<run_id>/ with a manifest
tools/annotator.html   the page (one file, no server, no network)
codebook/              outcome codes and issue types
tests/                 python -m unittest discover -s tests
                       (also set JSDOM_DIR to run the page checks in tests/js; see tests/js/page_check.cjs)
```

## Limits

- Only ChatGPT links are fetched automatically; other platforms need the text route.
- Messages with images or code-interpreter output are not captured from ChatGPT links; reasoning summaries are skipped.
- The local-agent path has been run live for chat only (no tool calls yet), and only with Claude Code in a terminal, not yet with the desktop apps.
- Nothing yet collects many runs into one table.
