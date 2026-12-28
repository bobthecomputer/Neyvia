import test from "node:test";
import assert from "node:assert/strict";
import { appleKeyboard, binName, examplePath, keys, shortPath, systemOfPath } from "./nxMachine.js";

test("a path says which system the PC runs", () => {
  assert.equal(systemOfPath("C:\\Users\\sam\\Projects"), "windows");
  assert.equal(systemOfPath("\\\\studio\\share"), "windows");
  assert.equal(systemOfPath("/Users/sam/Projects"), "mac");
  assert.equal(systemOfPath("/home/sam"), "linux");
  assert.equal(systemOfPath("notes/today.md"), "");
});

test("shortcuts read as this keyboard shows them", () => {
  assert.equal(keys("Ctrl K", { apple: false }), "Ctrl K");
  assert.equal(keys("Ctrl K", { apple: true }), "⌘K");
  assert.equal(keys("Ctrl+Shift+Space", { apple: true, control: true }), "⌃⇧ Space");
  assert.equal(keys("Ctrl /", { apple: true, control: true }), "⌃/");
  assert.equal(appleKeyboard({ platform: "MacIntel" }), true);
  assert.equal(appleKeyboard({ platform: "Win32", userAgent: "Windows NT 10.0" }), false);
});

test("bin and example paths follow the PC, and stay neutral when it is unknown", () => {
  assert.equal(binName("mac"), "Trash");
  assert.equal(binName("windows"), "Recycle Bin");
  assert.equal(binName(""), "bin");
  assert.equal(examplePath("Projects/harbour-tides", "windows"), "C:\\Users\\you\\Projects\\harbour-tides");
  assert.equal(examplePath("Projects/harbour-tides", "mac"), "/Users/you/Projects/harbour-tides");
});

test("a long path keeps its last two folders and its own separator", () => {
  assert.equal(shortPath("/Users/sam/projects/harbour-tides"), "…/projects/harbour-tides");
  assert.equal(shortPath("C:\\Users\\sam\\projects\\harbour-tides"), "…\\projects\\harbour-tides");
  assert.equal(shortPath("/Users/sam/notes"), "/Users/sam/notes");
});
