import assert from "node:assert/strict";
import test from "node:test";

import {
  avatarHue, deviceKind, generatePassword, initials, lastSeen, newAccountProblem, passwordStrength,
} from "./nxAccountsModel.js";

test("initials and avatar hues are stable", () => {
  assert.equal(initials("Paul Martin"), "PM");
  assert.equal(initials("maya"), "M");
  assert.equal(initials("jean-luc.picard"), "JP");
  assert.equal(initials(""), "?");
  assert.equal(avatarHue("Paul"), avatarHue("paul"));
});

test("last use reads like a person would say it", () => {
  const now = Date.parse("2026-10-02T12:00:00Z");
  assert.equal(lastSeen("2026-10-02T11:58:00Z", now), "active now");
  assert.equal(lastSeen("2026-10-02T11:30:00Z", now), "30 min ago");
  assert.equal(lastSeen("2026-10-02T07:00:00Z", now), "5 h ago");
  assert.equal(lastSeen("2026-10-01T10:00:00Z", now), "yesterday");
  assert.equal(lastSeen("2026-09-20T12:00:00Z", now), "12 days ago");
  assert.equal(lastSeen(null, now), "");
});

test("password strength and generated passwords", () => {
  assert.equal(passwordStrength("short"), 0);
  assert.equal(passwordStrength("abcdefgh"), 1);
  assert.equal(passwordStrength("Abcdefgh12"), 2);
  assert.equal(passwordStrength("Correct-Horse-9-Battery"), 3);
  let seed = 7;
  const random = limit => (seed = (seed * 17 + 3) % 101) % limit;
  const made = generatePassword(random);
  assert.match(made, /^[a-z]{4}-[a-z]{4}-\d{2}-[a-z]{4}$/);
  assert.ok(passwordStrength(made) >= 2);
  assert.notEqual(generatePassword(), generatePassword());
});

test("the add-someone form explains what is missing", () => {
  assert.equal(newAccountProblem({ username: "", password: "" }), "Type a name for them to sign in with.");
  assert.match(newAccountProblem({ username: "two words", password: "longenough" }), /no spaces/);
  assert.match(newAccountProblem({ username: "Maya", password: "longenough" }, ["maya"]), /already/);
  assert.match(newAccountProblem({ username: "maya", password: "short" }), /8 characters/);
  assert.equal(newAccountProblem({ username: "maya", password: "longenough" }, ["paul"]), "");
});

test("device kinds", () => {
  assert.equal(deviceKind("Safari on iPhone"), "phone");
  assert.equal(deviceKind("Chrome on Android"), "phone");
  assert.equal(deviceKind("Safari on iPad"), "tablet");
  assert.equal(deviceKind("Neyvia desktop app"), "app");
  assert.equal(deviceKind("Edge on Windows"), "computer");
});
