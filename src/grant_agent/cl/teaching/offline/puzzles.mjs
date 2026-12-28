// One format driver for any locally supplied Portable Puzzles web build.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { offlineCopy, sha } from "./browser.mjs";
export function readSave(text) {
  const values = {},
    moves = [];
  for (const line of text.trimEnd().split("\n")) {
    const m = /^([A-Z]+) *:(\d+):(.*)$/.exec(line);
    if (!m || Number(m[2]) !== Buffer.byteLength(m[3]))
      throw Error("Invalid exported record " + line.slice(0, 48));
    if (m[1] === "MOVE") moves.push(m[3]);
    else values[m[1]] = m[3];
  }
  if (
    !values.GAME ||
    !values.DESC ||
    Number(values.NSTATES) !== moves.length + 1 ||
    values.NSTATES !== values.STATEPOS
  )
    throw Error("Incomplete move history");
  return { game: values.GAME, params: values.CPARAMS, board: values.DESC, moves };
}
export async function mount(browser, root, name, params) {
  if (!/^[a-z]{2,20}$/.test(name)) throw Error("Bad app name");
  const assets = new Map(
    ["html", "js", "wasm"].map((ext) => [name + "." + ext, readFileSync(join(root, name + "." + ext))]),
  );
  const html = name + ".html";
  const docs = readFileSync(join(root, name + ".doc"), "utf8");
  const identity = Object.fromEntries([...assets, [name + ".doc", docs]].map(([k, v]) => [k, sha(v)]));
  async function run(seed, keys = "", inspect = false) {
    const t = performance.now();
    const suffix = seed ? "#" + encodeURIComponent(params + "#" + seed) : "";
    const copy = await offlineCopy(browser, assets, html + suffix);
    try {
      const look = inspect ? await copy.inspect() : null;
      const save = await copy.exportAfter(keys);
      const out = readSave(save);
      if (
        seed &&
        (!save.split("\n").some((s) => s.startsWith("SEED ") && s.endsWith(":" + seed)) ||
          out.params !== params)
      )
        throw Error("Seed or settings changed");
      return { ...out, keys, seed, look, save, ms: Math.round(performance.now() - t) };
    } finally {
      await copy.close();
    }
  }
  if (!params) params = (await run(null)).params;
  return { name, params, identity, docs, run };
}
