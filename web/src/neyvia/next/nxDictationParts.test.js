import assert from "node:assert/strict";
import test from "node:test";
import { joinAnswers, quietestCut, splitAtPauses } from "./nxDictationParts.js";

const RATE = 1000; // small numbers: a "second" is 1,000 samples
const speech = (seconds, pauses = []) => {
  const pcm = new Int16Array(seconds * RATE).fill(900);
  for (const at of pauses) pcm.fill(0, at * RATE - 300, at * RATE + 300);
  return pcm;
};

test("a cut lands in the pause, not in a word", () => {
  const cut = quietestCut(speech(60, [42]), 30 * RATE, 60 * RATE, RATE);
  assert.ok(Math.abs(cut - 42 * RATE) <= 100, String(cut));
});

test("parts stay under the limit and together are the recording, sample for sample", () => {
  const pcm = Int16Array.from({ length: 95 * RATE }, (_, i) => (i % 700) + 1);
  const parts = splitAtPauses(pcm, 30 * RATE, 10 * RATE, RATE);
  assert.ok(parts.length >= 4 && parts.every(part => part.length > 0 && part.length <= 30 * RATE));
  assert.deepEqual(parts.flatMap(part => [...part]), [...pcm]);
});

test("a short recording stays one part, also exactly at the limit", () => {
  assert.equal(splitAtPauses(speech(30), 30 * RATE, 10 * RATE, RATE).length, 1);
  assert.equal(splitAtPauses(new Int16Array(0), 30 * RATE, 10 * RATE, RATE).length, 1);
});

test("answers join in order: text, commands and name fixes", () => {
  const joined = joinAnswers([
    { segments: [{ type: "text", text: "The ferry leaves at nine." }], stable: "The ferry leaves at nine.", text: "The ferry leaves at nine.", fixes: [{ from: "a", to: "A" }], redecode: true },
    { segments: [{ type: "command", op: "scratch" }, { type: "text", text: "It leaves at ten." }], stable: "It leaves at ten.", text: "It leaves at ten.", fixes: [], route_note: "Check it.", redecode: true },
  ]);
  assert.deepEqual(joined.segments.map(row => row.op || row.text), ["The ferry leaves at nine.", "scratch", "It leaves at ten."]);
  assert.equal(joined.text, "The ferry leaves at nine. It leaves at ten.");
  assert.equal(joined.fixes.length, 1);
  assert.equal(joined.route_note, "Check it.");
  assert.equal(joined.redecode, false);
});

test("an answer without segments still gives its words, and one answer is left alone", () => {
  assert.deepEqual(joinAnswers([{ segments: [], stable: "One." }, { segments: [{ type: "text", text: "Two." }], stable: "Two." }]).segments.map(row => row.text), ["One.", "Two."]);
  const only = { segments: [], stable: "", redecode: true };
  assert.equal(joinAnswers([only]), only);
});
