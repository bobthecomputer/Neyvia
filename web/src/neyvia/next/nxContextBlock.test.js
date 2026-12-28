import assert from "node:assert/strict";
import test from "node:test";

import { splitContext, withContext } from "./nxContextBlock.js";

const BLOCK = "[Neyvia context · Notes]\nOpen: Lantern order (notes:/studio/Lantern order.md)\nSelected: \"12 lanterns\"";
const LINES = ["Open: Lantern order (notes:/studio/Lantern order.md)", "Selected: \"12 lanterns\""];

test("the person's words come first, so the chat is named after them", () => {
  assert.equal(withContext("Which items are still missing?", BLOCK).split("\n")[0], "Which items are still missing?");
  assert.equal(withContext("Hello", ""), "Hello");
});

test("the shown message holds only the person's words", () => {
  assert.deepEqual(splitContext(withContext("Which items are\n\nstill missing?", BLOCK)), { words: "Which items are\n\nstill missing?", title: "Notes", lines: LINES });
  assert.deepEqual(splitContext("Just words"), { words: "Just words", title: "", lines: [] });
});

test("chats from before keep working: the lines came first there", () => {
  assert.deepEqual(splitContext(`${BLOCK}\n\nWhich items\n\nare missing?`), { words: "Which items\n\nare missing?", title: "Notes", lines: LINES });
});

test("files the PC adds behind the lines stay with the words", () => {
  assert.equal(splitContext(`${withContext("Check this", BLOCK)}\n\nAttached file: /studio/plan.pdf`).words, "Check this\n\nAttached file: /studio/plan.pdf");
});

test("words that only mention the lines are left alone", () => {
  const text = "Why does it say [Neyvia context · Notes] in my chat?";
  assert.equal(splitContext(text).words, text);
  assert.equal(splitContext(BLOCK).words, BLOCK);
});
