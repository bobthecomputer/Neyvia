import test from "node:test";
import assert from "node:assert/strict";
import { createDictation } from "./neyviaDictation.js";

function fixture({ checkAllowed = () => {} } = {}) {
  let engine;
  const text = [], states = [];
  class Recognition {
    constructor() { engine = this; }
    start() { this.onstart(); }
    stop() { this.onend(); }
    abort() { this.aborted = true; }
  }
  const capture = createDictation(Recognition, { language: "fr-FR", checkAllowed, onText: value => text.push(value), onState: value => states.push(value) });
  const result = (value, final) => Object.assign([{ transcript: value }], { isFinal: final });
  return { capture, engine, text, states, result };
}

test("interim speech is previewed; repeated final results append only once", () => {
  const f = fixture();
  f.capture.start();
  assert.equal(f.engine.lang, "fr-FR");
  f.engine.onresult({ resultIndex: 0, results: [f.result("Bonjour", false)] });
  assert.deepEqual(f.text, []);
  const event = { resultIndex: 0, results: [f.result("Bonjour", true), f.result("Neyvia", true)] };
  f.engine.onresult(event); f.engine.onresult(event);
  assert.deepEqual(f.text, ["Bonjour", "Neyvia"]);
  f.capture.stop();
  assert.equal(f.states.at(-1).status, "idle");
});

test("permission failure stays actionable after the speech service ends", () => {
  const f = fixture(); f.capture.start();
  f.engine.onerror({ error: "not-allowed" }); f.engine.onend();
  assert.equal(f.states.at(-1).status, "error");
  assert.match(f.states.at(-1).message, /site settings/);
});

test("navigation aborts capture and detaches callbacks", () => {
  const f = fixture(); f.capture.start(); f.capture.dispose();
  assert.equal(f.engine.aborted, true);
  assert.equal(f.engine.onresult, null);
});

test("unsupported browsers get an honest alternative instead of a no-op microphone", () => {
  assert.throws(() => createDictation(null, { checkAllowed() {} }), /unavailable.*Chrome/);
});

test("browser speech never starts unless the person's privacy choice allows it", () => {
  let made = 0, started = 0, allowed = true;
  class Recognition { constructor() { made++; } start() { started++; } abort() {} }
  const checkAllowed = () => { if (!allowed) throw new Error("Only on this PC"); };
  assert.throws(() => createDictation(Recognition, { onState() {} }), /checked Local-only policy/, "a caller that forgot to ask gets no microphone");
  allowed = false;
  assert.throws(() => createDictation(Recognition, { checkAllowed, onState() {} }), /Only on this PC/);
  assert.equal(made, 0);
  allowed = true;
  const capture = createDictation(Recognition, { checkAllowed, onState() {} });
  allowed = false; // the choice changed between opening the microphone button and pressing it
  assert.throws(() => capture.start(), /Only on this PC/);
  assert.equal(started, 0);
});

test("Stop may throw after audio input disconnects. Finish once and ignore a late result", () => {
  const f = fixture();
  f.capture.start();
  const late = f.engine.onresult;
  f.engine.stop = () => { throw new Error("already disconnected"); };
  f.engine.abort = () => { throw new Error("already ended"); };
  assert.doesNotThrow(() => f.capture.stop());
  f.capture.stop();
  late({ resultIndex: 0, results: [f.result("late", true)] });
  assert.equal(f.states.filter(s => s.status === "error").length, 1);
  assert.deepEqual(f.text, []);
  assert.doesNotThrow(() => f.capture.dispose());
});

test("a silent recognizer cannot leave Stop waiting forever or finish twice", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const f = fixture();
  let stops = 0;
  f.engine.stop = () => { ++stops; };
  f.capture.start();
  const end = f.engine.onend;
  f.capture.stop(); f.capture.stop();
  assert.equal(stops, 1);
  t.mock.timers.tick(4000);
  assert.equal(f.states.at(-1).status, "error");
  assert.equal(f.engine.aborted, true);
  end();
  assert.equal(f.states.at(-1).status, "error");
});

test("a final result arriving after Stop is kept and cancels the timeout", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const f = fixture();
  f.capture.start();
  f.engine.stop = () => {};
  f.capture.stop();
  f.engine.onresult({ resultIndex: 0, results: [f.result("The pier", true)] });
  f.engine.onend();
  t.mock.timers.tick(4000);
  assert.deepEqual(f.text, ["The pier"]);
  assert.equal(f.states.at(-1).status, "idle");
  assert.equal(f.engine.aborted, undefined);
});
