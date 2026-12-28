import assert from "node:assert/strict";
import test from "node:test";

import { parsePatch } from "./nxWorkspaceModel.js";

const names = text => parsePatch(text).files.map(file => file.name);

test("each part of a patch carries its file's name, and an ordinary edit is not a rename", () => {
  const patch = [
    "diff --git a/menu.md b/menu.md", "index 1..2 100644", "--- a/menu.md", "+++ b/menu.md", "@@ -1,2 +1,2 @@", " Soup", "--- a line that begins with two dashes", "+++ and one with two pluses",
    "diff --git a/notes/new page.md b/notes/new page.md", "new file mode 100644", "--- /dev/null", "+++ b/notes/new page.md", "@@ -0,0 +1 @@", "+Hello",
    "diff --git a/old.md b/old.md", "deleted file mode 100644", "--- a/old.md", "+++ /dev/null", "@@ -1 +0,0 @@", "-Bye",
    "diff --git a/terrace.png b/terrace.png", "Binary files a/terrace.png and b/terrace.png differ",
    'diff --git "a/caf\\303\\251.md" "b/caf\\303\\251.md"', '--- "a/caf\\303\\251.md"', '+++ "b/caf\\303\\251.md"', "@@ -1 +1 @@", "-a", "+b",
  ].join("\n");
  assert.deepEqual(names(patch), ["menu.md", "notes/new page.md", "old.md", "terrace.png", "café.md"]);
  const { files, additions, deletions } = parsePatch(patch);
  assert.deepEqual(files.map(file => file.notes), [[], ["New file"], ["Deleted file"], [], []]);
  assert.deepEqual([additions, deletions], [3, 3]);
});

test("a rename keeps its note, and a patch without git's own lines still splits into its files", () => {
  const renamed = parsePatch("diff --git a/one.md b/two.md\nsimilarity index 90%\nrename from one.md\nrename to two.md\n").files[0];
  assert.equal(renamed.newPath, "two.md");
  assert.deepEqual(renamed.notes, ["Renamed from one.md (90% similar)"]);
  assert.deepEqual(names("--- a/one.md\n+++ b/one.md\n@@ -1 +1 @@\n-a\n+b\n--- a/two.md\t2026-01-01\n+++ b/two.md\t2026-01-02\n@@ -1 +1 @@\n-a\n+b"), ["one.md", "two.md"]);
});
