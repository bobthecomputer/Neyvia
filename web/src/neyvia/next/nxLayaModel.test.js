import test from "node:test";
import assert from "node:assert/strict";
import { layaHealth, layaNotices, outcomeLabel, outcomeReason } from "./nxLayaModel.js";

const service = host => ({ service: { ready: host.state === "ready", configured: true, status: host.state === "ready" ? "ready" : "unavailable", host } });

test("a slow start and another window's LAYA are named, not only unavailable", () => {
  assert.equal(layaHealth(service({ state: "unavailable", problem: "too-slow" })).line, "It took too long to start on this PC. Close some programs, then try again.");
  assert.match(layaHealth(service({ state: "unavailable", problem: "in-use" })).line, /Another Neyvia window/);
});

test("half its readers loaded: it answers, but cannot learn", () => {
  const health = layaHealth(service({ state: "ready", instantEncoders: { state: "partial", text: { ready: false, reason: "no such file" }, vision: { ready: true } } }));
  assert.equal(health.title, "LAYA answers, but cannot learn yet");
  assert.deepEqual(health.details, [["Words", "no such file"]]);
  assert.equal(layaHealth(service({ state: "ready", instantEncoders: { state: "ready" } })).kind, "ready");
});

test("its notices are shown once each, and an older service sends none", () => {
  assert.deepEqual(layaNotices(service({ state: "ready", notices: ["LAYA's memory is full.", "LAYA's memory is full.", ""] })), ["LAYA's memory is full."]);
  assert.deepEqual(layaNotices(service({ state: "ready" })), []);
  assert.deepEqual(layaNotices(null), []);
});

test("a question without an answer gives its own reason; a bare code is kept back", () => {
  assert.equal(outcomeLabel("unavailable"), "it gave no answer");
  assert.equal(outcomeReason({ outcome: "unavailable", detail: "LAYA refused this question: too many options" }), "LAYA refused this question: too many options");
  assert.equal(outcomeReason({ outcome: "unavailable", detail: "TimeoutError" }), "");
  assert.equal(outcomeReason({ outcome: "answered", detail: "postcheck required" }), "");
});
