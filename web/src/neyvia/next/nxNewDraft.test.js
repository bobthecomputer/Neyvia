import assert from "node:assert/strict";
import test from "node:test";

import { addToNewDraft, withNewWords } from "./nxNewDraft.js";

const memory = (start = {}) => { const map = new Map(Object.entries(start)); return { map, get: (key, or) => map.has(key) ? map.get(key) : or, set: (key, value) => { if (value == null) map.delete(key); else map.set(key, value); } }; };

test("new words go after what is being written", () => {
  assert.equal(withNewWords("Plan the harbour walk", "Find a bus back"), "Plan the harbour walk\n\nFind a bus back");
  assert.equal(withNewWords("", "Find a bus back"), "Find a bus back");
  assert.equal(withNewWords("  \n", "Open a tab and "), "Open a tab and ");
});

test("a second suggestion takes the place of the first, and never of the person's words", () => {
  const local = memory({ "draft.new": "Plan the harbour walk" });
  addToNewDraft(local, "Quiz me on this PDF", { suggestion: true });
  assert.equal(addToNewDraft(local, "Sort my downloads", { suggestion: true }), "Plan the harbour walk\n\nSort my downloads");
  local.set("draft.new", "Plan the harbour walk\n\nSort my downloads by month");
  assert.equal(addToNewDraft(local, "Quiz me on this PDF", { suggestion: true }), "Plan the harbour walk\n\nSort my downloads by month\n\nQuiz me on this PDF");
});

test("the person's own words are not a suggestion: nothing replaces them later", () => {
  const local = memory();
  addToNewDraft(local, "Is there a ferry on Sunday?");
  assert.equal(addToNewDraft(local, "Quiz me on this PDF", { suggestion: true }), "Is there a ferry on Sunday?\n\nQuiz me on this PDF");
});
