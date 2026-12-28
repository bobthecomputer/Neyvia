// Discover literal switches from an installed console application's own help.
// The host supplies a read-only executor for a reviewed, offline filter. Never
// pass a shell or a live terminal. The parser is not an execution boundary.
import { sha } from "./browser.mjs";

const atom = /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,40}$/;
const inactive =
  /(?:^|-)(?:help|version|file|files|output|config|test|self-test|compare|command|shell|plugin|install|eval|encoding|url|include-path|write|verbose)(?:-|$)/;

export function options(text) {
  if (typeof text !== "string" || text.length > 32000) throw Error("Expected short plain help");
  const bullets = [],
    rows = [];
  for (const s of text.split(/\r?\n/)) {
    const b = /^\* ([a-z0-9-]+):\s*(.+)/.exec(s);
    if (b) bullets.push({ value: b[1], label: b[2] });
    const m =
      /^\s*(?:-[A-Za-z0-9],\s+)?(--[A-Za-z][A-Za-z0-9_-]{1,48})(?:[ =]([A-Z][A-Z_0-9]*|\{[a-z,_-]+\}))?(?:\s{2,}(.+))?\s*$/.exec(
        s,
      );
    if (m) rows.push({ key: m[1], arg: m[2], label: m[3] || "" });
    else if (/^\s{4,}[^-\s]/.test(s) && rows.length) rows.at(-1).label += " " + s.trim();
  }
  const commands = new Map();
  for (const { key, arg, label } of rows) {
    if (inactive.test(key) || !label.trim()) continue;
    let values = [];
    if (!arg) values.push({ value: "", label });
    else if (arg.startsWith("{"))
      values = arg
        .slice(1, -1)
        .split(",")
        .map((value) => ({ value, label }));
    else if (/extra/i.test(arg) && bullets.length) values = bullets;
    else
      values = [...label.matchAll(/['"]([a-z][a-z0-9_-]{1,34})['"]/gi)].map((m) => ({
        value: m[1],
        label,
      }));
    for (const { value, label } of values) {
      if (value && !atom.test(value)) continue;
      const argv = value ? [key, value] : [key];
      const summary = label
        .split(/\bChoices?:/i)[0]
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 115);
      commands.set(argv.join(" "), { argv, summary });
      if (commands.size >= 64) break;
    }
    if (commands.size >= 64) break;
  }
  return [...commands.values()];
}
export async function inspectFilter({ name, identity, sample, invoke }) {
  if (!atom.test(name) || !identity || typeof sample !== "string" || !sample || sample.length > 4096)
    throw Error("Expected a pinned command and small disposable input");
  const start = performance.now();
  const help = await invoke(["--help"], "");
  if (help.status !== 0) throw Error("No usable help");
  const controls = options(help.out);
  if (!controls.length) throw Error("No supported switches");
  const probes = [],
    seen = new Map();
  const run = async (argv) => {
    const id = JSON.stringify(argv);
    if (seen.has(id)) return seen.get(id);
    if (probes.length >= 160) throw Error("Probe limit");
    const reply = await invoke(argv, sample);
    if (typeof reply.out !== "string" || reply.out.length > 64000) throw Error("Unsupported output");
    const row = {
      argv,
      status: reply.status,
      out: reply.out,
      hash: sha(reply.out),
      error: reply.err?.trim().split("\n").at(-1)?.slice(0, 160) || "",
    };
    probes.push(row);
    seen.set(id, row);
    return row;
  };
  const normal = await run([]);
  if (normal.status !== 0 || !normal.out)
    throw Error("A stdin filter with no required arguments is needed");
  for (const c of controls) await run(c.argv);
  const flags = controls.filter((c) => c.argv.length === 1).map((c) => c.argv[0]);
  const choices = controls.filter((c) => c.argv.length === 2);
  let base = normal;
  // A long wrapper can hide the difference we want to show. Find a compact,
  // content-preserving mode, then see which second flag reveals value choices.
  const words = new Set(sample.match(/[A-Za-z]{4,}/g) || []);
  const retained = (r) => [...words].filter((s) => r.out.includes(s)).length;
  const candidates = probes.filter(
    (r) =>
      !r.status &&
      r.argv.length === 1 &&
      r.out.length > 10 &&
      r.out.length < normal.out.length / 4 &&
      retained(r) >= Math.max(1, retained(normal) * 0.75),
  );
  if (candidates.length && choices.length && choices.length <= 12) {
    const compact = candidates.sort((a, b) => a.out.length - b.out.length)[0];
    const menu = [compact];
    for (const flag of flags.filter((k) => !compact.argv.includes(k)).slice(0, 12)) {
      const row = await run([...compact.argv, flag]);
      if (
        !row.status &&
        row.out.length <= compact.out.length * 3 &&
        row.out !== compact.out &&
        retained(row) >= retained(compact)
      )
        menu.push(row);
    }
    let most = 0;
    for (const row of menu) {
      const changes = new Set();
      for (const { argv } of choices.slice(0, 3)) {
        const alt = await run([...row.argv, ...argv]);
        if (!alt.status && alt.hash !== row.hash) changes.add(alt.hash);
      }
      if (changes.size > most) {
        base = row;
        most = changes.size;
      }
    }
    if (!most) base = compact;
    for (const c of controls) if (!base.argv.includes(c.argv[0])) await run([...base.argv, ...c.argv]);
  }
  return {
    name,
    identity,
    sample,
    help: help.out,
    controls,
    probes,
    anchor: base.argv,
    ms: Math.round(performance.now() - start),
  };
}

// Contrast two spellings for multiple values without assuming either works.
// Returning a zero exit code alone is not evidence that both edits happened.
export async function combinations(capture, invoke) {
  const t = performance.now();
  const { anchor, probes, sample } = capture;
  const byArgs = new Map(probes.map((p) => [JSON.stringify(p.argv), p]));
  const baseline = byArgs.get(JSON.stringify(anchor));
  const changes = capture.controls.filter((c) => {
    const p = byArgs.get(JSON.stringify([...anchor, ...c.argv]));
    return p && p.status === 0 && p.hash !== baseline.hash && p.out.length <= 2048;
  });
  const menu = [];
  const flags = changes.filter((x) => x.argv.length === 1);
  if (flags.length >= 2) menu.push([...anchor, ...flags[0].argv, ...flags[1].argv]);
  for (const flag of new Set(changes.filter((x) => x.argv.length === 2).map((x) => x.argv[0]))) {
    const parts = changes.filter((x) => x.argv[0] === flag).map((x) => x.argv[1]);
    if (parts.length < 2) continue;
    menu.push([...anchor, flag, parts[0], flag, parts[1]], [...anchor, flag, parts[0] + "," + parts[1]]);
  }
  const rows = [];
  for (const argv of menu.slice(0, 7)) {
    const r = await invoke(argv, sample);
    if (r.out.length > 64000) throw Error("Combination output too long");
    const same = probes.find((p) => p.status === 0 && p.out === r.out);
    rows.push({
      argv,
      code: r.status,
      hash: sha(r.out),
      same: same?.argv ?? null,
      note: r.err.trim().split("\n").at(-1)?.slice(0, 140) || "",
    });
  }
  return { name: capture.name, identity: capture.identity, rows, ms: Math.round(performance.now() - t) };
}
