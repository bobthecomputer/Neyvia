import assert from "node:assert/strict";
import test from "node:test";
import { followMic, onOtherMic } from "./nxFollowMic.js";

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const stream = label => { const track = { label, stopped: false, stop() { this.stopped = true; } }; return { track, getAudioTracks: () => [track], getTracks: () => [track] }; };
const source = of => ({ of, to: new Set(), connect(node) { this.to.add(node); }, disconnect() { this.to.clear(); } });
const setup = label => { const first = stream(label); return { first, mic: { stream: first, source: source(first), context: { createMediaStreamSource: source } } }; };

test("a name nobody knows is never a change", () => {
  assert.equal(onOtherMic("Logitech BRIO", ""), false);
  assert.equal(onOtherMic("", "iPad Microphone"), false);
  assert.equal(onOtherMic("Logitech BRIO", "Logitech BRIO"), false);
  assert.equal(onOtherMic("Logitech BRIO", "iPad Microphone"), true);
});

test("a running recording moves to the iPad's microphone, and only once", async () => {
  const { first, mic } = setup("Logitech BRIO"); const node = {}; mic.source.connect(node);
  let name = "Logitech BRIO", opened = 0; const second = stream("iPad Microphone"), old = mic.source;
  const stop = followMic({ mic, nodes: () => [node], every: 5, current: async () => name, open: async () => { opened++; return second; } });
  await wait(30); assert.equal(opened, 0);
  name = "iPad Microphone"; await wait(40); stop();
  assert.equal(opened, 1); assert.equal(mic.stream, second); assert.ok(mic.source.to.has(node));
  assert.equal(old.to.size, 0); assert.ok(first.track.stopped); assert.ok(!second.track.stopped);
});

test("when the new one can't be opened, the old one keeps recording and it isn't asked for every second", async () => {
  for (const open of [async () => { throw new Error("no"); }, async () => stream("Logitech BRIO")]) {
    const { first, mic } = setup("Logitech BRIO"); let opened = 0;
    const stop = followMic({ mic, nodes: () => [], every: 5, current: async () => "iPad Microphone", open: () => { opened++; return open(); } });
    await wait(50); stop(); assert.equal(opened, 1); assert.equal(mic.stream, first); assert.ok(!first.track.stopped);
  }
});

test("a microphone that opens after the recording ended is closed again", async () => {
  const { first, mic } = setup("Logitech BRIO"); const late = stream("iPad Microphone"); let give;
  const stop = followMic({ mic, nodes: () => [], every: 5, current: async () => "iPad Microphone", open: () => new Promise(resolve => { give = resolve; }) });
  await wait(20); stop(); give(late); await wait(5); assert.ok(late.track.stopped); assert.equal(mic.stream, first);
});
