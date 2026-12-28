import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";

// The cover and the sign-in page choose their colours before the app has drawn; with nothing saved both must be the look Neyvia opens in.
const read = name => readFileSync(new URL(name, import.meta.url), "utf8");

test("with no saved theme the reconnect cover and the sign-in page are light", () => {
  assert.match(read("./neyviaReconnect.js"), /includes\(theme\) \? theme : "light"/);
  assert.match(read("./NeyviaSignIn.jsx"), /=== theme\) \? theme : "light"/);
});

test("no reload by itself skips the draft guard", () => {
  assert.doesNotMatch(read("./neyviaReconnect.js"), /location\.reload/);
  assert.doesNotMatch(read("../pwa.ts"), /location\.reload/);
});

test("the opening screen and the cover have the colour of the theme the app then opens in", () => {
  const themes = read("./next/nxThemes.css"), splash = read("../../index.html"), cover = read("./neyviaReconnect.js");
  for (const theme of ["dark", "light", "sunset", "night", "star", "terminal", "paper", "ember"]) {
    const canvas = themes.match(new RegExp(`\\.nx\\[data-nx-theme="${theme}"\\] \\{[^}]*--nx-bg: (#[0-9a-f]{6})`))[1];
    const own = (text, name) => text.match(new RegExp(theme === "dark" ? `\\{\\s*--${name}-bg:\\s*(#[0-9a-f]{6})` : `\\[data-scheme="${theme}"\\]\\s*\\{\\s*--${name}-bg:\\s*(#[0-9a-f]{6})`))[1];
    assert.equal(own(splash, "nb"), canvas, `opening screen, ${theme}`);
    assert.equal(own(cover, "nr"), canvas, `cover, ${theme}`);
  }
});
