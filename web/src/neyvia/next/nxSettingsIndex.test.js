import assert from "node:assert/strict";
import test from "node:test";

import { SETTINGS_BY_ID, settingAway } from "./nxSettingsIndex.js";

const away = (id, theme, background) => settingAway(SETTINGS_BY_ID[id], { theme, background });

test("the Routines search result opens its saved list in Settings", () => {
  const entry = SETTINGS_BY_ID.routines;
  assert.equal(entry.open, undefined);
  assert.equal(entry.group, "agents");
  assert.equal(entry.card, "routines");
  assert.equal(entry.anchor, "summary");
});

test("a setting only some themes have says which, and leads to Theme", () => {
  assert.equal(away("follow-sun", "light"), null);
  assert.equal(away("matrix-rain", "terminal"), null);
  assert.deepEqual([away("follow-sun", "star").where, away("follow-sun", "star").go], ["Works with Forest, Morning, Sunset and Paper", "theme"]);
  assert.equal(away("matrix-rain", "dark").where, "Works with Terminal");
  assert.equal(away("theme", "star"), null);
});

test("the light behind the chat is left out where nothing shows it", () => {
  assert.equal(away("ambient", "light", "theme"), null);
  assert.ok(away("ambient", "paper", "theme").hidden && away("ambient", "light", "solid").hidden);
});
