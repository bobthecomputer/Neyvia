import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

// The desktop window is another site than the PC service: an address that starts with /api reaches the window's own files,
// and what a tag loads by itself carries no sign-in. Both look right in a browser, so only the source can say it here.
const root = fileURLToPath(new URL("../..", import.meta.url));
const files = readdirSync(root, { recursive: true }).map(String).filter(name => /\.(jsx?|tsx?)$/.test(name) && !/\.test\.|Fixture/.test(name))
  .map(name => ({ name: name.replaceAll("\\", "/"), text: readFileSync(join(root, name), "utf8") }));
const found = (pattern, skip = () => false) => files.filter(file => !skip(file.name)).flatMap(file => [...file.text.matchAll(pattern)].map(hit => `${file.name}: ${hit[0]}`));

test("no screen asks the service at an address of the window itself", () => {
  // The phone's entry pages are served by the service they ask.
  assert.deepEqual(found(/fetch\(\s*["'`]\/api\/[^"'`]*/g, name => /NxPhoneEntry|NxNasProfiles/.test(name)), []);
  assert.deepEqual(found(/createNeyviaClient\(\)/g), []);
});

test("no picture, film, sound or frame of the PC is loaded by its plain address", () => {
  assert.deepEqual(found(/<(?:img|video|audio|iframe)\b[^>]*?\bsrc=\{(?:`\/api\/|captureUrl|pictureUrl|landingClipUrl|previewFileUrl|rawUrl)[^}]*/g), []);
});
