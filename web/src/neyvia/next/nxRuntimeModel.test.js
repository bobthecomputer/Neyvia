import assert from "node:assert/strict";
import test from "node:test";

import { mergeRuntimes, runtimeSummary } from "./nxRuntimeModel.js";

// The catalog and the live matrix name runtimes differently; a missed id
// silently shows a ready runtime as "Catalog only".
test("joins catalog and matrix rows across their different ids", () => {
  const catalog = { harnesses: [
    { harnessId: "neyvia-agent", label: "Neyvia Native", installed: true, readiness: "ready", version: "0.1.0" },
    { harnessId: "kimi-code", label: "Kimi Code", installed: false, readiness: "not-installed", authState: "not-installed" },
    { harnessId: "codex", label: "Codex CLI", installed: true, readiness: "ready", authState: "authenticated-live", version: "codex-cli 0.154.0" },
  ] };
  const matrix = {
    runtimes: [
      { id: "neyvia", kind: "native", connected: true, capabilities: { start: true, continue: true }, options: { models: [{ id: "m1", default: true }] } },
      { id: "codex", kind: "connected", connected: true, capabilities: { continue: true, interrupt: true } },
      { id: "kimi", kind: "wrapped", connected: false, reason: "No verified connected adapter" },
    ],
    policies: { codex: { permissionCeiling: "workspace", allowedModels: ["gpt-5.6-sol"] } },
  };
  const rows = mergeRuntimes(catalog, matrix);
  assert.equal(rows.length, 3);
  const byName = Object.fromEntries(rows.map(row => [row.name, row]));
  assert.equal(byName["Neyvia Native"].mode, "Native");
  assert.equal(byName["Neyvia Native"].starts, true);
  assert.equal(byName["Neyvia Native"].defaultModel, "m1");
  assert.equal(byName["Kimi Code"].mode, "Wrapped");
  assert.equal(byName["Kimi Code"].status, "Not installed");
  assert.equal(byName["Codex CLI"].ceiling, "workspace");
  assert.deepEqual(byName["Codex CLI"].allowedModels, ["gpt-5.6-sol"]);
  assert.equal(byName["Codex CLI"].auth, "Signed in");
  assert.equal(byName["Codex CLI"].policyId, "codex");
  assert.equal(byName["Kimi Code"].policyId, null);
  assert.deepEqual(runtimeSummary(rows), { ready: 2, installed: 2, total: 3 });
});

test("works with only one source while the other is still loading", () => {
  const rows = mergeRuntimes(null, { runtimes: [{ id: "opencode", kind: "connected", connected: true, version: "1.18.31" }] });
  assert.equal(rows[0].name, "opencode");
  assert.equal(rows[0].version, "1.18.31");
  assert.equal(mergeRuntimes({ harnesses: [{ harnessId: "pi", label: "Pi" }] }, null)[0].mode, "Catalog only");
});
