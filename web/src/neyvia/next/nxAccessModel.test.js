import assert from "node:assert/strict";
import test from "node:test";

import { afterPlan, carriedChoice, keptMode } from "./nxAccessModel.js";

const codex = [{ id: "ask", label: "Ask first", default: true }, { id: "read-only" }, { id: "auto" }, { id: "full" }];

test("a chat shows the access its last run had, in its own app's words", () => {
  assert.equal(keptMode({ permissionMode: "full-access" }, codex), "full");
  assert.equal(keptMode({ permissionMode: "workspace" }, codex), "auto");
  assert.equal(keptMode({ permissionMode: "read-only" }, codex), "read-only", "its own name first");
  assert.equal(keptMode({ permissionMode: "read-only" }, codex.filter(mode => mode.id !== "read-only")), "ask");
  assert.equal(keptMode({ permissionMode: "ask" }, codex), "ask");
});

test("a run kept to a few tools, an unknown mode or no run says nothing about the chat", () => {
  assert.equal(keptMode({ permissionMode: "read-only", toolScope: ["look"] }, codex), null);
  assert.equal(keptMode({ permissionMode: "something-new" }, codex), null);
  assert.equal(keptMode(null, codex), null);
  assert.equal(keptMode({ permissionMode: "full-access" }, []), null);
});

test("a new chat keeps the limit it was started with, and never full access as a pick", () => {
  assert.deepEqual(carriedChoice({ model: null, effort: null, permission: "read-only" }), { model: null, effort: null, permission: "read-only" });
  assert.deepEqual(carriedChoice({ model: "gpt-6.1-sol", permission: "auto" }), { model: "gpt-6.1-sol", effort: null, permission: "auto" });
  for (const permission of ["full", "full-access", "bypassPermissions", "something-new"]) {
    assert.equal(carriedChoice({ permission }), null, permission);
    assert.deepEqual(carriedChoice({ effort: "low", permission }), { model: null, effort: "low" });
  }
  assert.equal(carriedChoice(null), null);
});

test("Plan leaves the box once its plan got a yes; chosen again after that, it stays", () => {
  const run = { runId: "r1", permissionMode: "plan", planApproved: true };
  assert.equal(afterPlan({ permission: "plan" }, { ...run, planApproved: undefined }), null, "no answer yet");
  const patch = afterPlan({ permission: "plan", model: "opus" }, run);
  assert.deepEqual(patch, { planLeft: "r1", permission: null });
  assert.equal(afterPlan({ permission: "plan", ...{ planLeft: "r1" } }, run), null, "Plan chosen for the next message");
  assert.deepEqual(afterPlan({ permission: "acceptEdits" }, run), { planLeft: "r1" });
  const claude = [{ id: "manual" }, { id: "acceptEdits" }, { id: "plan" }];
  assert.equal(keptMode(run, claude), "manual", "what the PC goes on with");
  assert.equal(keptMode({ ...run, planApproved: undefined }, claude), "plan");
});
