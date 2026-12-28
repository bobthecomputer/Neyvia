import assert from "node:assert/strict";
import test from "node:test";

import { awayList, doneWhen } from "./nxAwayModel.js";
import { canMarkDone, shapeBoard } from "./nxNightShiftModel.js";
import { gpuKept, holdNote, holdReason, plainReason } from "./nxTogetherModel.js";

const task = fields => ({ id: "t1", title: "Water the herbs", prompt: "Water the herbs", owner: "Neyvia", status: "waiting", armed: false, needs: [], updatedAt: "2026-12-20T10:00:00Z", ...fields });
const list = (...tasks) => awayList(shapeBoard(tasks));

test("a task put on hold stays on the list with its note, and Start all leaves it alone", () => {
  const { needs, earlier, next, held } = list(task({ status: "blocked", reason: holdReason(" The new  icons ") }), task({ id: "t2" }));
  assert.deepEqual([needs.length, earlier.length, next.map(row => row.id)], [0, 0, ["t2", "t1"]]);
  assert.equal(next[1].line, "On hold: The new icons");
  assert.equal(next[1].waits, true);
  assert.deepEqual(held.map(row => row.id), ["t2"]);
  assert.equal(list(task({ status: "blocked", reason: holdReason("") })).next[0].line, "On hold until you press Start");
});

test("the PC reads a hold as a stop by the owner; a stop and a failure are no hold", () => {
  assert.match(holdReason("x"), /^Stopped by owner/); // nightshift_initiative.py OWNER_STOPS and the recap look for these words
  assert.equal(holdNote("Stopped by owner"), null);
  assert.equal(list(task({ status: "blocked", reason: "Stopped by owner" })).earlier[0].word, "Stopped by you");
  assert.equal(list(task({ status: "blocked", reason: "The build failed" })).needs[0].word, "Stuck");
});

test("a task started again does not say that it is on hold or stopped", () => {
  for (const reason of [holdReason("icons"), "Stopped by owner"]) assert.equal(list(task({ armed: true, reason })).next[0].line, "Starts as soon as there's room");
});

test("what a waiting task waits for is said in plain words", () => {
  assert.equal(plainReason("GPU reserved for ASR"), "Waits: the GPU is kept for dictation");
  assert.equal(gpuKept("Blender"), "the GPU is kept for Blender");
  assert.equal(plainReason("Waiting: 4 of 4 background tasks already run at once (the concurrency limit)"), "Starts when one of the 4 running tasks is done");
  assert.equal(plainReason("Something the PC says in words"), "Something the PC says in words");
});

test("done when names the file and the words, never the check's code", () => {
  const condition = "'open' in neyvia.workspace.read(path='/x/notes/sign.md', maxChars=100000).content";
  assert.equal(doneWhen({ type: "file", path: "C:\\work\\notes\\sign.md", contains: "open", condition }), "sign.md contains “open”");
  assert.equal(doneWhen({ type: "result", condition: "neyvia.nightshift.task(id='x')" }), "The result is what the task asked for");
});

test("a running task whose chat stopped to ask something needs the person, found by its run or its chat", () => {
  const board = shapeBoard([{ id: "a", title: "Price list", status: "running", runId: "run-1", harness: "codex" }, { id: "b", title: "Menu", status: "running", runId: "run-2", harness: "codex" }]);
  const seen = awayList(board, { waiting: [{ sessionId: "codex:1", runId: "run-1" }] });
  assert.deepEqual([seen.needs.map(row => row.id), seen.needs[0].sessionId, seen.now.map(row => row.id)], [["a"], "codex:1", ["b"]]);
});

test("a finished task that nothing can check is the person's to call done, and what waits for it says so", () => {
  const first = task({ id: "a", title: "Count the jars", status: "needs_review", dependents: [] });
  const { next, came } = list(first, task({ id: "b", title: "Order jars", armed: true, needs: ["a"] }));
  assert.equal(next[0].line, "Waits until you mark “Count the jars” done");
  assert.equal(canMarkDone(came[0].task), true);
  assert.equal(list(task({ id: "a", title: "Count the jars", status: "running" }), task({ id: "b", armed: true, needs: ["a"] })).next[0].line, "Starts after “Count the jars”");
  // Refused by the PC (nightshift.accept): its own check decides, a plan's last check, and work that still runs.
  assert.deepEqual([{ completionEvidence: { type: "file", path: "x" } }, { id: "m1:verify-all" }, { status: "running" }, { status: "waiting" }].map(more => canMarkDone({ ...first, ...more })), [false, false, false, false]);
  assert.equal(canMarkDone(task({ owner: "owner" })), true);
});
