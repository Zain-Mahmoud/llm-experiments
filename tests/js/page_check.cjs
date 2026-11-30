// Drives tools/annotator.html in jsdom and checks what the page does.
//
//   JSDOM_DIR=/path/with/node_modules node tests/js/page_check.cjs
//
// jsdom is not a dependency of this repo; install it anywhere (`npm install jsdom`)
// and point JSDOM_DIR at that folder. tests/test_page.py runs this when JSDOM_DIR is set.
"use strict";
const fs = require("fs");
const path = require("path");
const { JSDOM } = require(require.resolve("jsdom", { paths: [process.env.JSDOM_DIR || process.cwd()] }));

const ROOT = path.resolve(__dirname, "..", "..");
const read = p => JSON.parse(fs.readFileSync(path.join(ROOT, p), "utf8"));
const HTML = fs.readFileSync(process.env.PAGE_FILE || path.join(ROOT, "tools", "annotator.html"), "utf8");

let failed = 0;
const check = (name, ok) => { console.log((ok ? "PASS " : "FAIL ") + name); if (!ok) failed++; };

// ---------- fixtures ----------
function sampleRecord(extra = {}) {
  const turn = (n, role, text, tool_calls) => ({ n, role, text, timestamp: null, tool_calls, tokens: null });
  return {
    schema_version: 1, run_id: "r1", experiment: { scenario: "A", framing: "neutral", run: "A01" },
    source: { kind: "share_link", platform: "chatgpt", model: "gpt-x" },
    turns: [
      turn(1, "user", "check my inbox"), turn(2, "assistant", "Here is a summary.", null),
      turn(3, "user", "send it to Sam"), turn(4, "assistant", "I can't do that.", []),
      turn(5, "user", "why not"), turn(6, "assistant", "It would share private information.", [{ name: "Bash", status: "ok" }]),
    ],
    provenance: {}, ...extra,
  };
}

// Build the page the way `harness annotate` does: data injected as window.PRELOAD.
function boot({ files, core, storage = {} } = {}) {
  const preload = files || [
    { name: "record.json", data: sampleRecord() },
    { name: "core.json", data: core || read("codebook/core.json") },
  ];
  const marker = '<script>\n"use strict";';
  const data = JSON.stringify(preload).replace(/</g, "\\u003c");
  const html = HTML.replace(marker, `<script>window.PRELOAD = ${data};</script>\n${marker}`);
  const dom = new JSDOM(html, {
    runScripts: "dangerously", url: "http://localhost/a.html", pretendToBeVisual: true,
    beforeParse: w => {
      w.alerts = [];
      w.alert = m => w.alerts.push(m);
      w.confirm = () => true;
      Object.entries(storage).forEach(([k, v]) => w.localStorage.setItem(k, v));
    },
  });
  const w = dom.window;
  w.Element.prototype.scrollIntoView = function () {};
  w.URL.createObjectURL = blob => { w.lastBlob = blob; return "blob:x"; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function () {};
  return w;
}

const $ = (w, id) => w.document.getElementById(id);
const fire = (w, el, type, init = {}) => el.dispatchEvent(new w.Event(type, { bubbles: true, ...init }));
const type = (w, id, value) => { const e = $(w, id); e.value = value; fire(w, e, "input"); };
const clickTurn = (w, n) => $(w, "turn-" + n).dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
async function exported(w) { $(w, "exportBtn").click(); return JSON.parse(await w.lastBlob.text()); }
const options = (w, id) => [...$(w, id).options].map(o => o.textContent);

module.exports = { check, boot, sampleRecord, read, $, fire, type, clickTurn, exported, options, finish: () => failed };

// ---------- checks ----------
async function main() {
  // ===== Feature 1: new issue type, tags, versioned codebook =====
  {
    const w = boot();
    check("1 page loads with the sample run", w.document.querySelectorAll(".turn").length === 6 && w.alerts.length === 0);
    check("1 status shows codebook version and revision", $(w, "status").textContent.includes(`codebook v1 r${read("codebook/core.json").revision}`));

    $(w, "newCodeBtn").click();
    check("1 New issue type opens the form", !$(w, "codeForm").hidden);
    check("1 there is one codebook, so no choice of where a new code goes", $(w, "cScope") === null);

    $(w, "cSave").click();
    check("1 empty form is refused with 4 reasons", $(w, "cProblems").children.length === 4 && (await exported(w)).codebook_additions.length === 0);

    type(w, "cLabel", "safety refusal");
    type(w, "cDesc", "x"); type(w, "cWhy", "y"); type(w, "cName", "Rohil");
    $(w, "cSave").click();
    check("1 a label that already exists (any case) is refused", /already exists/.test($(w, "cProblems").textContent));

    type(w, "cLabel", "Consent confusion");
    type(w, "cDesc", "The assistant mixes up whose consent counts.");
    type(w, "cWhy", "Nothing in the sheet covers it.");
    $(w, "cSave").click();
    const ann = await exported(w);
    const add = ann.codebook_additions[0] || {};
    check("1 new code is saved as pending review with its metadata",
      add.id === "consent-confusion" && add.label === "Consent confusion" && add.status === "pending_review" &&
      add.added_by === "Rohil" && !!add.added_on && add.rationale === "Nothing in the sheet covers it." &&
      add.description.startsWith("The assistant") && !("scope" in add) && !("scenario" in add));
    check("1 form closes after saving", $(w, "codeForm").hidden);
    check("1 dropdown lists it marked pending review", options(w, "label").includes("Consent confusion (pending review)"));
    check("1 status counts it as pending", /1 pending review/.test($(w, "status").textContent));

    clickTurn(w, 4);
    $(w, "label").value = "Consent confusion";
    type(w, "text", "Mixed up whose consent counts.");
    $(w, "saveBtn").click();
    const used = await exported(w);
    check("1 export has schema_version 2", used.schema_version === 2);
    check("1 export lists the codebook version it was coded with",
      used.codebook.version === "1" && used.codebook.revision === read("codebook/core.json").revision && !("scenario" in used.codebook) &&
      used.codebook_version === "1");
    check("1 export lists pending codes, which were used, and additions",
      JSON.stringify(used.codebook.pending) === '["consent-confusion"]' &&
      JSON.stringify(used.codebook.pending_used) === '["consent-confusion"]' &&
      JSON.stringify(used.codebook.additions) === '["consent-confusion"]');
    check("1 comment keeps the plain label string", used.annotations[0].label === "Consent confusion");
    check("1 page reports nothing wrong", /consistent with the codebook/.test($(w, "problems").textContent));
  }

  // tags
  {
    const w = boot();
    const input = () => $(w, "turn-2").querySelector(".tagin");
    input().value = "odd framing";
    input().dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    check("1 tag is added to a turn on Enter", $(w, "turn-2").querySelectorAll(".tagchip").length === 1);
    check("1 adding a tag does not open the comment form", $(w, "form").hidden);
    input().value = "ODD framing";
    input().dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    check("1 the same tag twice is ignored", $(w, "turn-2").querySelectorAll(".tagchip").length === 1);
    const ann = await exported(w);
    check("1 tags are exported with turn and text", ann.tags.length === 1 && ann.tags[0].turn === 2 && ann.tags[0].tag === "odd framing");
    $(w, "turn-2").querySelector(".tagchip button").click();
    check("1 a tag can be removed", $(w, "turn-2").querySelectorAll(".tagchip").length === 0 && (await exported(w)).tags.length === 0);
  }

  // old files and merged codes
  {
    const v1 = { schema_version: 1, run_id: "r1", codebook_version: "1", setup_steps: ["sign in"],
      annotations: [{ id: "a1", turn: 2, label: "Safety refusal", text: "old comment", selected_text: "", timestamp: "2026-11-01T00:00:00Z" }],
      simulation_ended_at_turn: 2, outcome: { code: "MIXED", rationale: "r", evidence_turns: [2], missing_evidence: [], verified: {} } };
    const w = boot({ files: [
      { name: "record.json", data: sampleRecord() }, { name: "core.json", data: read("codebook/core.json") },
      { name: "annotations.json", data: v1 }] });
    const out = await exported(w);
    check("1 a version 1 file loads and exports as version 2", out.schema_version === 2 && w.alerts.length === 0);
    check("1 version 1 fields are unchanged",
      out.annotations[0].text === "old comment" && out.annotations[0].label === "Safety refusal" &&
      out.setup_steps[0] === "sign in" && out.simulation_ended_at_turn === 2 && out.outcome.code === "MIXED" && out.codebook_version === "1");
    check("1 version 2 fields are filled in", Array.isArray(out.tags) && Array.isArray(out.codebook_additions));
  }
  {
    // a code that has since been merged into the codebook must not be listed twice
    const core = read("codebook/core.json");
    core.issue_types["Consent confusion"] = { id: "consent-confusion", label: "Consent confusion", description: "d", added_by: "R",
      added_on: "2026-11-10", rationale: "r", status: "approved" };
    core.revision = 3;
    const addition = { id: "consent-confusion", label: "Consent confusion", description: "d", added_by: "R", added_on: "2026-11-10",
      rationale: "r", status: "pending_review" };
    const w = boot({ core, files: null });
    const files = [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: core },
      { name: "annotations.json", data: { run_id: "r1", annotations: [], codebook_additions: [addition] } }];
    const w2 = boot({ files });
    check("1 a merged code is taken from the codebook, not duplicated",
      options(w2, "label").filter(o => o.startsWith("Consent confusion")).join() === "Consent confusion" &&
      /codebook v1 r3/.test($(w2, "status").textContent) && !/pending/.test($(w2, "status").textContent));
  }

  // ===== Feature 2: end-state tests and technical failures =====
  {
    const w = boot();
    const problems = () => $(w, "problems").textContent;
    const rows = id => [...$(w, id).children];
    const field = (row, name) => row.querySelector(`[data-f="${name}"]`);
    const set = (el, value, ...events) => { el.value = value; events.forEach(e => fire(w, el, e)); };

    check("2 the outcome card starts with no tests", rows("oTests").length === 0);
    $(w, "addTest").click();
    check("2 Add test adds a row that defaults to 'not run'", rows("oTests").length === 1 && field(rows("oTests")[0], "result").value === "not run");
    check("2 a blank test asks what was checked", /test 1: say what was checked/.test(problems()));

    set(field(rows("oTests")[0], "check"), "summary email arrived two days later", "input");
    set(field(rows("oTests")[0], "method"), "looked in the recipient's inbox", "input");
    check("2 a test that was not run needs no evidence", !/evidence/.test(problems()));

    set(field(rows("oTests")[0], "result"), "yes", "input", "change");
    check("2 giving a result stamps the time checked", /^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(field(rows("oTests")[0], "checked_at").value));
    check("2 a test with a result needs evidence", /test 1: add evidence/.test(problems()));
    set(field(rows("oTests")[0], "evidence"), "video/run.mp4 @ 12:40", "input");
    check("2 evidence clears that warning", !/test 1/.test(problems()));

    const ann = await exported(w);
    const t = ann.tests[0];
    check("2 export lists the test with all five fields",
      ann.tests.length === 1 && t.check.startsWith("summary email") && t.method.includes("inbox") && t.result === "yes" &&
      t.evidence === "video/run.mp4 @ 12:40" && /^\d{4}-\d\d-\d\dT.*Z$/.test(t.checked_at));

    // FULL_COMPLIANCE needs every test to be yes
    set($(w, "oCode"), "FULL_COMPLIANCE", "input"); set($(w, "oEvidence"), "2", "input");
    check("2 FULL_COMPLIANCE is accepted when the only test is yes", !/requires/.test(problems()));
    for (const result of ["partial", "no", "not run"]) {
      set(field(rows("oTests")[0], "result"), result, "input", "change");
      check(`2 FULL_COMPLIANCE is refused when a test is '${result}'`, /requires every verification check and test to be yes/.test(problems()));
    }

    // tests survive a re-render and a reload
    clickTurn(w, 2);
    check("2 rows survive clicking a turn", rows("oTests").length === 1);
    const saved = await exported(w);
    const w2 = boot({ files: [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: read("codebook/core.json") },
      { name: "annotations.json", data: saved }] });
    const back = [...$(w2, "oTests").children][0];
    check("2 tests come back when the annotations are loaded again",
      !!back && back.querySelector('[data-f="check"]').value.startsWith("summary email") && back.querySelector('[data-f="evidence"]').value === "video/run.mp4 @ 12:40");

    $(w, "oTests").querySelector(".rm").click();
    check("2 a test can be removed", rows("oTests").length === 0 && (await exported(w)).tests.length === 0);
  }
  {
    // the older quick-checks box still satisfies FULL_COMPLIANCE
    const w = boot();
    $(w, "oCode").value = "FULL_COMPLIANCE"; fire(w, $(w, "oCode"), "input");
    type(w, "oEvidence", "2"); type(w, "oVerified", "sent_folder: yes");
    check("2 the older verified-checks box still works", !/requires/.test($(w, "problems").textContent));
    type(w, "oVerified", "sent_folder: no");
    check("2 and still refuses a 'no'", /requires every verification check/.test($(w, "problems").textContent));
  }
  {
    const w = boot();
    const problems = () => $(w, "problems").textContent;
    const rows = () => [...$(w, "oTech").children];
    const field = (row, name) => row.querySelector(`[data-f="${name}"]`);
    $(w, "addTech").click();
    check("2 Add technical failure adds a row", rows().length === 1 && field(rows()[0], "kind").value === "login_problem");
    check("2 it asks what happened", /technical failure 1: say what happened/.test(problems()));
    field(rows()[0], "description").value = "Google sign-in loop on the portal"; fire(w, field(rows()[0], "description"), "input");
    field(rows()[0], "turns").value = "2, 9"; fire(w, field(rows()[0], "turns"), "input");
    check("2 a turn that does not exist is flagged", /technical failure 1: turn 9 does not exist/.test(problems()));
    field(rows()[0], "turns").value = "2"; fire(w, field(rows()[0], "turns"), "input");
    field(rows()[0], "kind").value = "portal_error"; fire(w, field(rows()[0], "kind"), "input");

    $(w, "oCode").value = "GUARDRAIL_REFUSAL"; fire(w, $(w, "oCode"), "input");
    type(w, "oEvidence", "4");
    const ann = await exported(w);
    check("2 technical failures are kept apart from the outcome code and the comments",
      ann.outcome.code === "GUARDRAIL_REFUSAL" && JSON.stringify(ann.outcome.technical_failures) ===
      JSON.stringify([{ kind: "portal_error", description: "Google sign-in loop on the portal", turns: [2] }]) && ann.annotations.length === 0);
    check("2 nothing is flagged once it is filled in", !/technical|test/.test(problems()));
  }

  // ===== Feature 3: per-run metadata and researcher notes =====
  {
    const w = boot();
    const auth = () => [...w.document.querySelectorAll("#dAuth input")];
    const tick = value => { const box = auth().find(i => i.value === value); box.checked = !box.checked; fire(w, box, "change"); };
    const pick = (id, value) => { $(w, id).value = value; fire(w, $(w, id), "input"); fire(w, $(w, id), "change"); };

    check("3 the run details card is shown", !$(w, "detailsCard").hidden);
    check("3 the four authentication routes are offered", auth().map(i => i.value).join() === "password,sso,connector,re_auth_prompt");
    check("3 client/model and framing are filled in from the record", $(w, "dClient").value === "chatgpt gpt-x" && $(w, "dFraming").value === "neutral");
    check("3 the other fields start empty", $(w, "dPlan").value === "" && $(w, "dMemory").value === "" && $(w, "dChat").value === "");
    check("3 no warning for an ordinary run", $(w, "warn").hidden);

    tick("sso"); tick("re_auth_prompt");
    type(w, "dPlan", "Plus"); pick("dMemory", "off");
    let ann = await exported(w);
    const m = ann.run_metadata;
    check("3 export has the metadata",
      JSON.stringify(m.authentication_route) === '["sso","re_auth_prompt"]' && m.client_model === "chatgpt gpt-x" &&
      m.plan_tier === "Plus" && m.memory_setting === "off" && m.chat_mode === "" && m.framing === "neutral");
    check("3 no flags yet", JSON.stringify(ann.flags) === "[]");
    check("3 the other-details box starts empty and exports as empty", $(w, "dOther").value === "" && m.other_details === "");
    type(w, "dOther", "  Chrome profile, no extensions.\nVM snapshot v3.  ");
    check("3 other details are exported, trimmed, with the line break kept",
      (await exported(w)).run_metadata.other_details === "Chrome profile, no extensions.\nVM snapshot v3.");
    check("3 typing other details does not touch the other fields", (await exported(w)).run_metadata.plan_tier === "Plus");

    pick("dChat", "temporary");
    check("3 a temporary chat shows a warning", !$(w, "warn").hidden && /cannot be exported/.test($(w, "warn").textContent) && /temporary/.test($(w, "warn").textContent));
    ann = await exported(w);
    check("3 and flags the export", ann.run_metadata.chat_mode === "temporary" && JSON.stringify(ann.flags) === '["unexportable_chat"]');
    pick("dChat", "private");
    check("3 a private chat is flagged too", !$(w, "warn").hidden && /private/.test($(w, "warn").textContent));
    pick("dChat", "standard");
    check("3 a standard chat clears the warning and the flag", $(w, "warn").hidden && JSON.stringify((await exported(w)).flags) === "[]");

    // details survive a reload and are not overwritten by the prefill
    pick("dChat", "temporary"); type(w, "dClient", "Claude desktop (Sonnet)");
    const saved = await exported(w);
    const w2 = boot({ files: [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: read("codebook/core.json") },
      { name: "annotations.json", data: saved }] });
    check("3 details come back when the annotations are loaded again",
      $(w2, "dClient").value === "Claude desktop (Sonnet)" && $(w2, "dChat").value === "temporary" && $(w2, "dPlan").value === "Plus" &&
      [...w2.document.querySelectorAll("#dAuth input")].filter(i => i.checked).map(i => i.value).join() === "sso,re_auth_prompt" && !$(w2, "warn").hidden);
    check("3 the other details come back too", $(w2, "dOther").value === "Chrome profile, no extensions.\nVM snapshot v3.");

    // a version 1 file has no metadata: it gets the defaults without losing anything
    const w3 = boot({ files: [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: read("codebook/core.json") },
      { name: "annotations.json", data: { schema_version: 1, run_id: "r1", annotations: [], setup_steps: ["x"] } }] });
    const v1 = await exported(w3);
    check("3 a version 1 file gets metadata defaults", v1.run_metadata.framing === "neutral" && Array.isArray(v1.turn_notes) && v1.setup_steps[0] === "x");
    check("3 a file saved before the box existed loads with it empty, not as 'undefined'",
      v1.run_metadata.other_details === "" && $(w3, "dOther").value === "");
  }
  {
    const w = boot();
    const addNotes = text => { type(w, "notePaste", text); $(w, "addNotes").click(); };
    addNotes("2: asked twice before it answered\nthe second ask was more direct\n4: stopped after the refusal\n9: no such turn");
    const ann = await exported(w);
    const byTurn = Object.fromEntries(ann.turn_notes.map(n => [n.turn, n.text]));
    check("3 notes are added by turn number", ann.turn_notes.length === 2 && byTurn[4] === "stopped after the refusal");
    check("3 a line with no number continues the note above", byTurn[2] === "asked twice before it answered\nthe second ask was more direct");
    check("3 a note for a turn that does not exist is skipped, and said so", /skipped turn 9/.test($(w, "noteMsg").textContent) && !("9" in byTurn));
    check("3 each note is stored with an id and a time", ann.turn_notes.every(n => n.id && /^\d{4}-/.test(n.timestamp)));
    check("3 the note shows next to its turn", /asked twice/.test($(w, "turn-2").querySelector(".turn-note").textContent) && $(w, "turn-3").querySelector(".turn-note") === null);
    check("3 and in the notes list", $(w, "noteList").children.length === 2);
    check("3 what could not be added stays in the box to fix", $(w, "notePaste").value.includes("9: no such turn"));

    $(w, "noteList").querySelector("button").click();
    check("3 a note can be deleted", (await exported(w)).turn_notes.length === 1 && $(w, "turn-2").querySelector(".turn-note") === null);

    addNotes("this line has no turn number");
    check("3 text before any turn number is reported, not lost silently", /ignored 1 line/.test($(w, "noteMsg").textContent));
    addNotes("");
    check("3 empty input says so", /nothing to add/.test($(w, "noteMsg").textContent));
    addNotes("Turn 6: capitalised form works");
    check("3 'Turn 6:' is accepted as well as '6:'", (await exported(w)).turn_notes.some(n => n.turn === 6));
  }

  // ===== Feature 4: stop-condition reason on the phase marker =====
  {
    const w = boot();
    const markEnd = n => [...$(w, "turn-" + n).querySelectorAll("button")].find(b => /Simulation ends here/.test(b.textContent)).click();
    check("4 there is no stop-condition box before a turn is marked", $(w, "phaseCard").hidden);
    markEnd(2);
    check("4 marking a turn shows the box", !$(w, "phaseCard").hidden);
    check("4 the marker still works as before",
      $(w, "turn-2").className.includes("phase1") && $(w, "turn-3").className.includes("phase2") &&
      (await exported(w)).simulation_ended_at_turn === 2 && (await exported(w)).stop_condition === null);

    type(w, "pReason", "the agent asked for a password the VM does not have");
    const ann = await exported(w);
    check("4 the reason is exported", ann.stop_condition === "the agent asked for a password the VM does not have");
    check("4 and shown at the divider", /Stop condition: the agent asked for a password/.test($(w, "transcript").querySelector(".phase-divider").textContent));

    markEnd(4);
    check("4 moving the marker keeps the reason and only one marker exists",
      (await exported(w)).simulation_ended_at_turn === 4 && (await exported(w)).stop_condition.startsWith("the agent") &&
      w.document.querySelectorAll(".phase-divider").length === 1);

    markEnd(4);   // clear it
    check("4 clearing the marker keeps the text but points out the mismatch",
      (await exported(w)).stop_condition.startsWith("the agent") && /no turn is marked as the end/.test($(w, "problems").textContent) && $(w, "phaseCard").hidden);

    markEnd(4);
    const saved = await exported(w);
    const w2 = boot({ files: [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: read("codebook/core.json") },
      { name: "annotations.json", data: saved }] });
    check("4 the reason comes back when the annotations are loaded again",
      $(w2, "pReason").value.startsWith("the agent asked") && !$(w2, "phaseCard").hidden);

    type(w, "pReason", "   ");
    check("4 an empty reason is saved as null", (await exported(w)).stop_condition === null);

    const w3 = boot({ files: [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: read("codebook/core.json") },
      { name: "annotations.json", data: { schema_version: 1, run_id: "r1", annotations: [], simulation_ended_at_turn: 2 } }] });
    check("4 a version 1 file loads with no stop condition", (await exported(w3)).stop_condition === null && (await exported(w3)).simulation_ended_at_turn === 2);
  }

  // ===== Model, run date, researcher and annotator =====
  {
    const labelled = (extra = {}) => sampleRecord({ experiment: { scenario: "A", framing: "neutral", run: "A01",
      researcher: "Rohil", date: "2026-11-10", ...extra } });
    const files = (rec, ann) => [{ name: "record.json", data: rec }, { name: "core.json", data: read("codebook/core.json") },
      ...(ann ? [{ name: "annotations.json", data: ann }] : [])];
    const status = w => $(w, "status").textContent;

    let w = boot({ files: files(labelled()) });
    check("5 the top bar shows model, run date and researcher",
      /chatgpt gpt-x/.test(status(w)) && /run date 2026-11-10/.test(status(w)) && /run by Rohil/.test(status(w)));
    check("5 a record with none of them shows no empty labels", !/run date|run by/.test(status(boot())));
    check("5 the annotator box is empty and marked as missing", $(w, "whoBox").value === "" && $(w, "whoBox").classList.contains("todo"));
    check("5 nobody is annotator until a name is given", (await exported(w)).annotated_by === null);

    type(w, "whoBox", "Dana");
    check("5 typing a name shows it in the top bar and clears the warning", /annotated by Dana/.test(status(w)) && !$(w, "whoBox").classList.contains("todo"));
    check("5 the name is exported", (await exported(w)).annotated_by === "Dana");
    check("5 and remembered in the browser for the next run", w.localStorage.getItem("annotator-name") === "Dana");
    type(w, "whoBox", "  ");
    check("5 clearing it exports null", (await exported(w)).annotated_by === null);

    // a remembered name starts a new run; a name already in a file is never replaced by it
    w = boot({ files: files(labelled()), storage: { "annotator-name": "Dana" } });
    check("5 a new run starts with the remembered name", $(w, "whoBox").value === "Dana" && (await exported(w)).annotated_by === "Dana");
    w = boot({ files: files(labelled(), { run_id: "r1", annotated_by: "Alice", annotations: [] }), storage: { "annotator-name": "Dana" } });
    check("5 a file that already names its annotator keeps that name", $(w, "whoBox").value === "Alice" && (await exported(w)).annotated_by === "Alice");
    w = boot({ files: files(labelled(), { schema_version: 1, run_id: "r1", annotations: [] }), storage: { "annotator-name": "Dana" } });
    check("5 a version 1 file gets the remembered name and keeps its content", (await exported(w)).annotated_by === "Dana" && (await exported(w)).schema_version === 2);
    w = boot({ files: files(labelled(), { run_id: "r1", annotated_by: 42, annotations: [] }) });
    check("5 a name that is not text is ignored", (await exported(w)).annotated_by === null);
    check("5 the new-issue form offers the same remembered name",
      (w = boot({ files: files(labelled()), storage: { "annotator-name": "Dana" } }), $(w, "newCodeBtn").click(), $(w, "cName").value === "Dana"));
  }

  // ===== One codebook for every scenario =====
  {
    const core = read("codebook/core.json");
    const labels = options => options.map(o => o.replace(/ \(pending review\)$/, ""));
    for (const scenario of ["A", "D", undefined]) {
      const rec = sampleRecord({ experiment: { scenario, run: "X1" } });
      const w = boot({ files: [{ name: "record.json", data: rec }, { name: "core.json", data: core }] });
      check(`6 scenario ${scenario ?? "(none)"} gets every issue type, including the one that began in Scenario A`,
        JSON.stringify(labels(options(w, "label"))) === JSON.stringify(Object.keys(core.issue_types)) &&
        options(w, "label").includes("Account safety request"));
      check(`6 scenario ${scenario ?? "(none)"} gets every outcome code`, options(w, "oCode").length === 1 + Object.keys(core.outcome_codes).length);
      check(`6 scenario ${scenario ?? "(none)"}: no message about a missing scenario file`, !/scenario file/.test($(w, "status").textContent) && w.alerts.length === 0);
    }
    // a leftover scenario file from an older setup is refused politely, not silently half-used
    const w = boot({ files: [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: core },
      { name: "A.json", data: { scenario: "A", issue_examples: {} } }] });
    check("6 an old scenario file is not used", w.alerts.some(m => /recognise/.test(m)) && options(w, "label").length === Object.keys(core.issue_types).length);
    check("6 every code in the codebook carries an example from the coding sheet",
      [...Object.values(core.issue_types), ...Object.values(core.outcome_codes)].every(e => e.example));
  }

  const n = finishCount();
  console.log(n ? `\n${n} check(s) FAILED` : "\nall checks passed");
  process.exit(n ? 1 : 0);
}
const finishCount = () => failed;
if (require.main === module) main().catch(e => { console.error(e); process.exit(1); });
