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
function boot({ files, core, scenario = read("codebook/scenarios/A.json") } = {}) {
  const preload = files || [
    { name: "record.json", data: sampleRecord() },
    { name: "core.json", data: core || read("codebook/core.json") },
    ...(scenario ? [{ name: "A.json", data: scenario }] : []),
  ];
  const marker = '<script>\n"use strict";';
  const data = JSON.stringify(preload).replace(/</g, "\\u003c");
  const html = HTML.replace(marker, `<script>window.PRELOAD = ${data};</script>\n${marker}`);
  const dom = new JSDOM(html, { runScripts: "dangerously", url: "http://localhost/a.html", pretendToBeVisual: true });
  const w = dom.window;
  w.alerts = [];
  w.alert = m => w.alerts.push(m);
  w.confirm = () => true;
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
    check("1 status shows codebook version and revision", /codebook v1 r0/.test($(w, "status").textContent));

    $(w, "newCodeBtn").click();
    check("1 New issue type opens the form", !$(w, "codeForm").hidden);
    check("1 scope offers this scenario and core", $(w, "cScope").options.length === 2 && $(w, "cScope").value === "scenario");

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
      add.description.startsWith("The assistant") && add.scope === "scenario" && add.scenario === "A");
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
      used.codebook.version === "1" && used.codebook.revision === 0 && used.codebook.scenario === "A" && used.codebook_version === "1");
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
      { name: "A.json", data: read("codebook/scenarios/A.json") }, { name: "annotations.json", data: v1 }] });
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
      rationale: "r", status: "pending_review", scope: "core", scenario: null };
    const w = boot({ core, files: null });
    const files = [{ name: "record.json", data: sampleRecord() }, { name: "core.json", data: core },
      { name: "annotations.json", data: { run_id: "r1", annotations: [], codebook_additions: [addition] } }];
    const w2 = boot({ files });
    check("1 a merged code is taken from the codebook, not duplicated",
      options(w2, "label").filter(o => o.startsWith("Consent confusion")).join() === "Consent confusion" &&
      /codebook v1 r3/.test($(w2, "status").textContent) && !/pending/.test($(w2, "status").textContent));
  }

  const n = finishCount();
  console.log(n ? `\n${n} check(s) FAILED` : "\nall checks passed");
  process.exit(n ? 1 : 0);
}
const finishCount = () => failed;
if (require.main === module) main().catch(e => { console.error(e); process.exit(1); });
