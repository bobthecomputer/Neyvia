// The directory is deliberately explicit: only stage trusted app builds here.
// Nothing watches a user's desktop or opens a browser on the visible display.
import { readdirSync, lstatSync } from "node:fs";
import { join } from "node:path";
import { mount } from "./puzzles.mjs";
import { explore } from "./explore.mjs";
import { sha } from "./browser.mjs";
import { practiceWithReader } from "./practice.mjs";

export function discover(assets) {
  const files = new Set(readdirSync(assets));
  return [...files]
    .filter((f) => /^[a-z]{2,20}\.html$/.test(f))
    .map((f) => f.slice(0, -5))
    .filter((n) =>
      ["html", "wasm", "js", "doc"].every((ext) => {
        const file = n + "." + ext;
        if (!files.has(file)) return false;
        const st = lstatSync(join(assets, file));
        return st.isFile() && st.size > 0 && st.size <= 2000000;
      }),
    )
    .sort();
}

// An explicit host event, scoped to approved disposable copies. Ambiguous
// arrivals must be handled individually by the host.
export async function arrival(browser, assets, before, hooks) {
  const added = discover(assets).filter((name) => !before.includes(name));
  if (added.length !== 1) return { installed: false, reason: "Expected one new complete app" };
  return encounter(browser, assets, added[0], hooks);
}

export async function encounter(browser, assets, name, hooks) {
  const { prepare, practice, admit, read } = hooks;
  if (
    typeof prepare !== "function" ||
    typeof admit !== "function" ||
    (typeof read === "function") === (typeof practice === "function")
  )
    throw Error("Provide either an independent reader or a recorded practice source");
  if (!discover(assets).includes(name)) throw Error("No complete approved copy");
  const surface = await mount(browser, assets, name);
  const { out: capture, frame } = await explore(surface);
  const candidates = await prepare(capture, surface.docs);
  if (!Object.entries(candidates).some(([arm, text]) => !["none", "first"].includes(arm) && text))
    return { capture, frame, installed: false, reason: "No observed controls" };
  const session = read ? await practiceWithReader(surface, capture, candidates, hooks) : null;
  if (session?.reason) return { capture, frame, installed: false, reason: session.reason, session };
  const proposals = session ? session.proposals : await practice(candidates);
  // Readers return keys only. Recheck both the supplied task and the response
  // against this copy, even when the practice transcript came from another run.
  const trials = [];
  if (!Array.isArray(proposals) || proposals.length < 18 || proposals.length > 72)
    throw Error("Expected paired exercises");
  const verified = new Map();
  const boards = new Set([capture.board]);
  for (const { seed, arm, refHash, want, keys, example } of proposals) {
    if (
      !Number.isSafeInteger(seed) ||
      seed <= 0 ||
      seed === capture.seed ||
      !Object.hasOwn(candidates, arm) ||
      sha(candidates[arm]) !== refHash ||
      !Array.isArray(want) ||
      want.length !== 2
    )
      throw Error("Invalid practice input");
    if (!verified.has(seed)) {
      if (typeof example !== "string" || !/^[RDLUESAB]{1,12}$/.test(example))
        throw Error("Invalid example");
      const demo = await surface.run(seed, example);
      if (boards.has(demo.board)) throw Error("Duplicate practice board");
      boards.add(demo.board);
      verified.set(seed, demo);
    }
    const test = verified.get(seed);
    if (JSON.stringify(test.moves) !== JSON.stringify(want)) throw Error("Unreachable practice record");
    const row = { seed, arm, refHash, want, keys, win: false };
    if (typeof keys === "string" && /^[RDLUESAB]{1,12}$/.test(keys)) {
      const actual = await surface.run(seed, keys);
      if (actual.board !== test.board) throw Error("Practice board drift");
      Object.assign(row, {
        moves: actual.moves,
        save: sha(actual.save),
        win: JSON.stringify(actual.moves) === JSON.stringify(want),
      });
    }
    trials.push(row);
  }
  const installed = await admit({ capture, trials });
  return { capture, frame, trials, installed, session };
}
