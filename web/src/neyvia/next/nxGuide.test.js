import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { guideDocument, readGuide } from "./nxGuide.js";

const FILE = `<!doctype html>\n<html><head></head>\n<body><p>Words, é.</p>\n<!--pictures-->\n<script type="text/plain" id="p-one">AAAA</script>\n<script type="text/plain" id="p-two-b">BBBB</script>\n</body>\n</html>\n`;
const inPieces = (text, size) => { const bytes = new TextEncoder().encode(text); let at = 0;
  return new Response(new ReadableStream({ pull(way) { if (at >= bytes.length) way.close(); else { way.enqueue(bytes.slice(at, at + size)); at += size; } } })); };

test("the guide's words are a whole page before any picture, however the file is cut on its way", async () => {
  for (const size of [1, 7, 64, 4096]) {
    const seen = [];
    await readGuide(inPieces(FILE, size), { onWords: html => seen.push(html), onPicture: (name, data) => seen.push([name, data]) });
    assert.equal(seen[0], "<!doctype html>\n<html><head></head>\n<body><p>Words, é.</p>\n</body>\n</html>");
    assert.deepEqual(seen.slice(1), [["one", "AAAA"], ["two-b", "BBBB"]]);
  }
});

test("the five-part guide opens in under a megabyte and has no external assets", async () => {
  const file = readFileSync(new URL("./guide/neyvia-slowly.html", import.meta.url), "utf8");
  let words = "";
  await readGuide(new Response(file), { onWords: html => { words = html; }, onPicture: () => assert.fail("unexpected picture stream") });
  assert.ok(words.length < 1_000_000);
  assert.equal((words.match(/\{id:.*?,topic:/g) || []).length, 5);
  assert.doesNotMatch(words, /(?:src=|url\()["']?https?:/);
});

test("Less motion chosen in Neyvia reaches the guide", () => {
  assert.match(guideDocument("<head>", { theme: "light", still: true }), /"still":true/);
  assert.match(guideDocument("<head>", { theme: "light" }), /"still":false/);
});
