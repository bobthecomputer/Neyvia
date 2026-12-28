import assert from "node:assert/strict";
import test from "node:test";

import { runSentence, scopeOf, scopeTools, shapeRun, statusOf, workerView } from "./nxAutopilotModel.js";

const observed = item => ({ ...item, acceptance: { ask: item.ask, doneWhen: item.doneWhen },
  verification: { basis: "outcome-observation", passed: true, observedAt: "2026-12-20T10:00:00Z", bindingSha256: "ab12", ask: item.ask, doneWhen: item.doneWhen } });
const step = { ask: "Write the tide table", doneWhen: "tides.md has 12 rows", route: "agent", status: "completed", agentTurns: [{ runId: "r1", report: "Done: wrote it" }] };

test("an agent's own report never makes a step or a run done", () => {
  const claimed = shapeRun({ status: "completed", items: [step] });
  assert.equal(claimed.status, "needs_review");
  assert.equal(claimed.done, 0);
  assert.deepEqual(claimed.state, statusOf("needs_review"));
  assert.match(runSentence(claimed), /^Reported done — not verified\./);

  const proven = shapeRun({ status: "completed", items: [observed(step)] });
  assert.equal(proven.done, 1);
  assert.equal(proven.state.label, "Done");
  assert.equal(runSentence(proven), "Finished all 1 step.");

  // A check of an earlier wording of the step proves nothing about the step as it stands now.
  assert.equal(shapeRun({ status: "completed", items: [{ ...observed(step), doneWhen: "tides.md has 24 rows" }] }).done, 0);
});

test("a run whose worker is gone is not shown as working", () => {
  const run = shapeRun({ status: "running", items: [{ ask: "Read the notes", route: "manual", status: "in_progress" }, { ask: "Write it up", route: "manual", status: "pending" }] });
  assert.equal(runSentence(run), "Working on step 1 of 2: Read the notes");
  const gone = workerView({ ...run, workerActive: false });
  assert.equal(gone.live, false);
  assert.equal(gone.state.label, "Not running");
  assert.match(runSentence(gone), /^Nothing on the PC is working on it now/);
  // An older PC does not say whether the worker is alive: what it saved then stands.
  assert.equal(workerView(run).state.label, "Working");
  assert.equal(workerView({ ...run, stopping: true }).state.label, "Stopping…");
});

test("look only can never change a file, and an unknown access falls back to it", () => {
  assert.equal(scopeTools("look").includes("workspace.write"), false);
  assert.equal(scopeTools("edit").includes("workspace.write"), true);
  assert.deepEqual(scopeTools("anything else"), scopeTools("look"));
  assert.equal(scopeOf(undefined), "look");
  assert.equal(scopeOf(scopeTools("edit")), "edit");
});
