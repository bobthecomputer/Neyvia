import assert from "node:assert/strict";
import test from "node:test";

import { OBSERVATION_MS, endedWords, liveNow, observationState, observedView } from "./nxRunViewModel.js";

const T = Date.parse("2026-12-20T10:00:00Z");
const step = status => [{ id: "s1", kind: "tool", at: "2026-12-20T09:55:00Z", data: { category: "command", command: "python check_split_bill.py", status, output: "ok" } }];
const late = T + OBSERVATION_MS + 1000;

test("what a finished chat did does not grow old; a working chat's reading does", () => {
  const read = { status: "ready", lastSuccessAt: T, view: { working: false, agents: [{ status: "done" }] } };
  assert.equal(observationState(read, T + 3600e3).stale, false);
  assert.equal(observationState({ ...read, view: { working: true } }, late).stale, true);
  assert.equal(observationState({ ...read, view: { working: false, agents: [{ status: "running" }] } }, late).stale, true);
  assert.equal(observationState({ ...read, status: "error" }, T).stale, true);
});

test("a step that ended keeps its result in an old reading; one that ran is unknown", () => {
  const old = observedView({ working: false }, true);
  const done = liveNow(old, step("ok"), late).terminal, running = liveNow(old, step("running"), late).terminal;
  assert.deepEqual([done.status, done.words], ["ok", "Ran check_split_bill.py"]);
  assert.deepEqual([running.status, running.live, running.words], ["unknown", false, "Running check_split_bill.py"]);
  assert.equal(liveNow(old, step("error"), late).terminal.failed, true);
});

test("a finished step is named in the past", () => {
  assert.equal(endedWords("Searching for “tide”"), "Searched for “tide”");
  assert.equal(endedWords("Edited notes.md"), "Edited notes.md");
});
