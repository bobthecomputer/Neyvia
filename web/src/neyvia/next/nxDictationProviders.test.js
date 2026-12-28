import assert from "node:assert/strict";
import test from "node:test";
import { providerChoices } from "./nxDictationProviders.js";

const status = {
  state: "missing", localState: "missing", provider: "local", providerWanted: "local",
  providers: [
    { id: "browser", label: "Browser speech input", available: true, reason: "" },
    { id: "local", label: "On this PC", available: false, reason: "The local speech engine isn't installed or failed to start." },
    { id: "openai", label: "OpenAI (API key)", available: false, reason: "Needs an OpenAI API key (set OPENAI_API_KEY or add it under providers)." },
  ],
};

test("each choice that can't be used says why in words a person can act on", () => {
  const rows = Object.fromEntries(providerChoices(status).map(row => [row.id, row]));
  assert.equal(rows.local.reason, "Not set up on your PC yet.");
  assert.equal(rows.openai.reason, "Needs an OpenAI API key.");
  assert.equal(rows.browser.available, true);
});

test("a window without speech input does not offer the browser's", () => {
  const row = providerChoices(status, { browserSpeech: false }).find(item => item.id === "browser");
  assert.equal(row.available, false);
  assert.equal(row.reason, "This window has no speech input.");
});

test("an engine that failed keeps the service's own reason", () => {
  const rows = providerChoices({ ...status, state: "error", localState: "error" });
  assert.equal(rows[0].id, "local");
  assert.match(rows[0].reason, /failed to start/);
});
