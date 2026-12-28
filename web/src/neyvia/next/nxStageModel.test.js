import assert from "node:assert/strict";
import test from "node:test";

import { coversWork, stageAfterPick } from "./nxStageModel.js";

const pane = (kind, target = "") => ({ type: "pane", kind, target });

test("picking a chat closes the window that covers it", () => {
  for (const kind of ["settings", "accounts", "usage", "agents", "runtime", "builder"]) {
    assert.equal(stageAfterPick(pane(kind), { from: "a", to: "b" }), "close");
    assert.equal(stageAfterPick(pane(kind), { from: "a", to: "a" }), "close");
  }
  assert.equal(stageAfterPick(pane("mission", "nightshift"), { to: "b" }), "close");
  assert.ok(coversWork(pane("accounts", "other-pcs")) && !coversWork(pane("browser", "https://x")) && !coversWork(null));
});

test("a pane about the chat being left goes with it; one beside the chat on a desktop stays", () => {
  assert.equal(stageAfterPick(pane("live", "a"), { from: "a", to: "b" }), "close");
  assert.equal(stageAfterPick(pane("live", "a"), { from: "a", to: "a" }), "keep");
  assert.equal(stageAfterPick(pane("live", ""), { from: "a", to: "b" }), "keep");
  assert.equal(stageAfterPick(pane("browser", "https://x"), { from: "a", to: "b" }), "keep");
  assert.equal(stageAfterPick({ type: "app", app: "notes" }, { from: "a", to: "b" }), "keep");
  assert.equal(stageAfterPick(null, { from: "a", to: "b" }), "keep");
});

test("on a phone the chat takes the screen: an app becomes a bubble, a pane closes", () => {
  assert.equal(stageAfterPick({ type: "app", app: "notes" }, { phone: true, from: "a", to: "b" }), "bubble");
  assert.equal(stageAfterPick(pane("browser", "https://x"), { phone: true, from: "a", to: "b" }), "close");
});
