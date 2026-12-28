import assert from "node:assert/strict";
import test from "node:test";

import { dropIntent, parsePcTarget, pcTarget, sendTarget, transferFraction, transferLine } from "./nxDevicesModel.js";

test("a drop moves, takes or sends depending on which PC each side is on", () => {
  assert.equal(dropIntent({ path: "C:\\a" }, { path: "C:\\b" }), "move");
  assert.equal(dropIntent({ device: "laptop", path: "/x" }, { path: "C:\\b" }), "take");
  assert.equal(dropIntent({ path: "C:\\a" }, { device: "laptop", path: null }), "send");
  assert.equal(dropIntent({ device: "laptop", path: "/x" }, { device: "laptop", path: "/y" }), null);
  assert.equal(dropIntent(null, { path: "C:\\b" }), null);
});

test("a send lands in the folder only where that PC allows saving, else its inbox", () => {
  const device = { theyShare: { inbox: "D:\\Inbox", writeAnywhere: false } };
  assert.equal(sendTarget(device, { kind: "shared", write: false }, "D:\\Work"), null);
  assert.equal(sendTarget(device, { kind: "shared", write: true }, "D:\\Work"), "D:\\Work");
  assert.equal(sendTarget(device, { kind: "inbox" }, "D:\\Inbox\\sub"), "D:\\Inbox\\sub");
  assert.equal(sendTarget({ theyShare: { writeAnywhere: true } }, { kind: "shared" }, "D:\\Work"), "D:\\Work");
  assert.equal(sendTarget(device, null, null), null);
});

test("progress text and fraction stay sane at the edges", () => {
  assert.equal(transferFraction({ size: 0, done: 0, status: "running" }), null);
  assert.equal(transferFraction({ size: 100, done: 150 }), 1);
  assert.equal(transferLine({ status: "running", done: 512 * 1024 * 1024, size: 1024 ** 3, bytesPerSecond: 8 * 1024 * 1024 }),
    "512 MB of 1.0 GB · 8.0 MB/s · about 1 min left");
  assert.equal(transferLine({ status: "paused", done: 10, size: 20, files: { done: 1, total: 3 } }), "Paused at 10 B of 20 B · 1 of 3 files");
  assert.equal(transferLine({ status: "failed", error: "SHA-256 mismatch" }), "Stopped: SHA-256 mismatch");
});

test("Files targets for another PC round-trip, paths with | included", () => {
  assert.deepEqual(parsePcTarget(pcTarget("dev1")), { device: "dev1", path: null });
  assert.deepEqual(parsePcTarget(pcTarget("dev1", "D:\\a|b")), { device: "dev1", path: "D:\\a|b" });
  assert.equal(parsePcTarget("C:\\Users"), null);
});
