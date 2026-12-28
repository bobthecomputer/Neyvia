import test from "node:test";
import assert from "node:assert/strict";
import { sendToChat } from "./nxDocsApi.js";

const box = () => { const kept = new Map(); return { get: (key, fallback) => kept.get(key) ?? fallback, set: (key, value) => { kept.set(key, value); }, words: () => kept.get("draft.new") }; };

test("a request takes the place of the unsent one a button wrote before it", () => {
  const local = box();
  sendToChat("Work out what ls does.", { local, request: true });
  sendToChat("Start a trial.", { local, request: true });
  assert.equal(local.words(), "Start a trial.");
});

test("the person's own words always stay", () => {
  const local = box();
  local.set("draft.new", "Before lunch, please.");
  sendToChat("Work out what ls does.", { local, request: true });
  sendToChat("Start a trial.", { local, request: true });
  assert.equal(local.words(), "Before lunch, please.\n\nStart a trial.");
  local.set("draft.new", "Before lunch, please.\n\nStart a trial. Keep it short.");
  sendToChat("Fix the place.", { local, request: true });
  assert.equal(local.words(), "Before lunch, please.\n\nStart a trial. Keep it short.\n\nFix the place.");
});

test("notes and quotes add up", () => {
  const local = box();
  sendToChat("First note", { local });
  sendToChat("Second note", { local });
  assert.equal(local.words(), "First note\n\nSecond note");
});

test("an open chat's box works the same way", () => {
  globalThis.window = { dispatchEvent: () => true };
  const local = box(), session = { id: "c1" };
  local.set("draft.c1", "Before lunch, please.");
  sendToChat("Work out what ls does.", { local, session, request: true });
  sendToChat("Start a trial.", { local, session, request: true });
  assert.equal(local.get("draft.c1"), "Before lunch, please.\n\nStart a trial.");
  delete globalThis.window;
});
