import assert from "node:assert/strict";
import test from "node:test";

import { firstFolder, isPath, noFolder } from "./nxFolderFind.js";

const recent = [{ path: "/Users/you/Projects/lantern-cafe" }], rows = [{ path: "/Users/you/Projects/harbour-tides" }];

test("a path is told apart from a name, on a Mac and on Windows", () => {
  for (const path of ["~", "~/Documents", "/Users/you", " /Users/you", "C:\\Users\\you", "C:/Users", "\\\\nas\\share"]) assert.ok(isPath(path), path);
  for (const name of ["", "Documents", "projects/tides", "c:", "~tides"]) assert.ok(!isPath(name), name);
});

test("Enter takes the first folder listed, and never one that was not asked for", () => {
  assert.equal(firstFolder("lan", { recent, rows }), recent[0]);
  assert.equal(firstFolder("tides", { recent: [], rows }), rows[0]);
  assert.equal(firstFolder("", { recent, rows }), null, "an empty field takes nothing");
  assert.equal(firstFolder("nothing", {}), null);
});

test("a typed path takes that folder, not a recent one inside it", () => {
  const direct = { path: "/Users/you/Projects" };
  assert.equal(firstFolder("/Users/you/Projects", { direct, recent, rows }), direct);
  assert.equal(firstFolder("/Users/you/Projects", { recent, rows }), null);
});

test("nothing found says that a full path works, in the PC's own style", () => {
  assert.equal(noFolder("", { root: "/Users/mara/Projects" }), "No folders in /Users/mara/Projects yet. To use any other folder, paste its full path above, such as /Users/you/Documents/Recipes");
  assert.match(noFolder("Documents", { root: "C:\\Users\\mara\\Projects" }), /^No folders match\. .*C:\\Users\\you\\Documents\\Recipes$/);
  assert.match(noFolder("tides", { root: "/home/mara/projects", others: true }), /^No other folders match\. .*\/home\/you\/Documents\/Recipes$/);
  assert.match(noFolder("~/Documnts", { root: "/Users/mara/Projects" }), /^No folder at that path on your PC\./);
});
