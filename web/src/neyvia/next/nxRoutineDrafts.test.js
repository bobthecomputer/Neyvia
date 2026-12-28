import assert from "node:assert/strict";
import test from "node:test";

import { routineDrafts } from "./nxRoutineDrafts.js";

const memory = () => { const map = new Map(); return { map, get: (key, fallback) => map.get(key) ?? fallback, set: (key, value) => { if (value == null) map.delete(key); else map.set(key, value); } }; };
const made = { workflow: { title: "Weekly order" }, text: "Order every Monday" };

test("a routine that comes back later belongs to the chat it was asked in", async () => {
  const box = memory(), drafts = routineDrafts(box);
  let finish; const making = drafts.make("a", made.text, () => new Promise(resolve => { finish = resolve; }));
  assert.equal(drafts.get("a").making, made.text); assert.equal(drafts.get("b").making, "");
  finish(made); await making;
  assert.deepEqual(drafts.get("a"), { draft: made, making: "", failure: null });
  assert.equal(drafts.get("b").draft, null);
  assert.deepEqual(routineDrafts(box).get("a").draft, made, "still there after a reload");
});

test("run or discard removes it", () => {
  const box = memory(), drafts = routineDrafts(box);
  drafts.setDraft("a", made); drafts.setDraft("a", null);
  assert.equal(drafts.get("a").draft, null); assert.equal(routineDrafts(box).get("a").draft, null);
});

test("reading a saved one does not throw away the kept draft", () => {
  const box = memory(), drafts = routineDrafts(box);
  drafts.setDraft("a", made); drafts.setDraft("a", { workflow: null, pending: "weekly" });
  assert.equal(drafts.get("a").draft.pending, "weekly"); assert.deepEqual(routineDrafts(box).get("a").draft, made);
});

test("a failure waits for the chat", async () => {
  const drafts = routineDrafts(memory());
  await assert.rejects(drafts.make("a", "x", async () => { throw Object.assign(new Error("No model answered."), { code: "no_model" }); }));
  assert.deepEqual(drafts.get("a").failure, { code: "no_model", message: "No model answered." });
  drafts.heard("a"); assert.equal(drafts.get("a").failure, null);
});
