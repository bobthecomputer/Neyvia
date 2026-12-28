// An empirical grammar for a bounded keyboard grid. Infer the effect of
// each path from pixels. The values in a save are opaque consistency checks.
import { isDeepStrictEqual as same } from "node:util";
import { identify, shifts, shifted, track } from "./tiles.mjs";
import { sha } from "./browser.mjs";

export function paths(columns, rows, mode) {
  const values = [];
  for (const [walk, back, limit, keys] of [
    ["D", "U", rows, "RL"],
    ["R", "L", columns, "DU"],
  ]) {
    for (let i = 0; i < limit; i++)
      for (const key of keys) values.push(walk.repeat(i) + mode + key + mode + back.repeat(i));
  }
  return values;
}

export function label({ axis, index, delta }) {
  const pair = axis === "row" ? ["left", "right"] : ["up", "down"];
  return axis + " " + (index + 1) + " " + pair[delta === -1 ? 0 : 1];
}

export async function inspectSlides({ columns, rows, open, limit = 500 }) {
  if (
    ![columns, rows].every((n) => Number.isInteger(n) && n >= 3 && n <= 6) ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 900
  )
    throw Error("Unsupported grid exploration");
  const order = shifts(columns, rows),
    start = Array.from({ length: columns * rows }, (_, i) => i);
  const failures = [];
  let calls = 0,
    baseline;
  async function run(keys) {
    if (calls >= limit || keys.length > 24) return null;
    calls++;
    const trial = await open(keys);
    const frame = sha(trial.before.data);
    if (!baseline) baseline = frame;
    if (frame !== baseline) throw Error("Inconsistent initial frame");
    if (
      !Array.isArray(trial.moves) ||
      trial.moves.some((m) => typeof m !== "string" || !m || m.length > 100)
    )
      throw Error("Expected observed move records");
    return trial;
  }

  async function attempt(begin, mode) {
    const rules = [];
    let pitch;
    for (const keys of paths(columns, rows, mode)) {
      const sample = await run(begin + keys);
      if (!sample || sample.moves.length !== 1) return { reason: "Expected one recorded change", keys };
      const found = identify(sample.before, sample.after, columns, rows);
      if (!found || (pitch !== undefined && pitch !== found.pitch))
        return { reason: "No unique visual shift", keys };
      pitch = found.pitch;
      const change = found.change,
        record = sample.moves[0];
      if (rules.some((r) => r.record === record || same(r.change, change)))
        return { reason: "Ambiguous control", keys };
      rules.push({ keys, change, record });
    }
    const table = order.map((change) => rules.find((r) => same(r.change, change)));
    if (table.some((r) => !r)) return { reason: "Incomplete control table" };
    const pairs = [];
    for (const first of table)
      for (const second of table) {
        const keys = begin + first.keys + second.keys;
        const reply = await run(keys);
        const expected = shifted(
          shifted(start, columns, rows, first.change),
          columns,
          rows,
          second.change,
        );
        if (!reply || !same(reply.moves, [first.record, second.record]))
          return { reason: "The next control did not start in the same mode or position", keys };
        const view = track(reply.before, reply.after, columns, rows, pitch);
        if (!view || !same(view.observed, expected))
          return { reason: "Unverified composed change", keys };
        pairs.push({ keys, obscured: view.unknown });
      }
    const a = table[0],
      b = table.find((r) => r.change.axis !== a.change.axis);
    const example = {
      a: a.change,
      b: b.change,
      forward: begin + a.keys + b.keys,
      reverse: begin + b.keys + a.keys,
    };
    const repeated = begin + a.keys + begin + b.keys;
    if (begin && repeated.length <= 24) {
      const extra = await run(repeated);
      if (
        extra &&
        extra.moves.length === 2 &&
        extra.moves[0] === a.record &&
        extra.moves[1] !== b.record
      ) {
        const wrong = table.find((r) => r.record === extra.moves[1]);
        const actual = track(extra.before, extra.after, columns, rows, pitch);
        if (
          wrong &&
          same(
            actual?.observed,
            shifted(shifted(start, columns, rows, a.change), columns, rows, wrong.change),
          )
        )
          example.diagnostic = { repeated, actual: wrong.change };
      }
    }
    return { begin, mode, pitch, table, pairs, example };
  }
  configurations: for (const begin of ["", "R", "D", "L", "U"])
    for (const mode of ["E", "S"]) {
      const trial = await attempt(begin, mode);
      if (!trial.reason) return { baseline, columns, rows, calls, failures, ...trial };
      failures.push({ begin, mode, ...trial });
      if (calls >= limit) break configurations;
    }
  return { baseline, columns, rows, calls, failures, reason: "No complete reproducible keyboard table" };
}

export function slideReferences(capture) {
  const { example, table, pairs, begin } = capture;
  if (capture.reason || !table?.length || pairs?.length !== table.length ** 2) return {};
  const head = begin ? "Begin with " + begin + " once. " : "";
  const guide = [
    head +
      "For each of two one-place shifts append its complete key sequence. Join them without spaces or any extra movement.",
    "Rows from top, columns from left, both numbered from 1.",
    ...["row", "column"].map((axis) =>
      table
        .filter((r) => r.change.axis === axis)
        .map((r) => label(r.change) + " = " + r.keys)
        .join(" | "),
    ),
  ].join("\n");
  const order =
    guide +
    "\nOrder matters at crossings. " +
    example.forward +
    " shifts " +
    label(example.a) +
    " then " +
    label(example.b) +
    ". " +
    example.reverse +
    " reverses their order and gives a different board. Simulate both orders including the wrapped tiles before choosing.";
  const out = { guide, order };
  if (example.diagnostic)
    out.diagnostic =
      order +
      "\nRepeating the start changes the second shift. " +
      example.diagnostic.repeated +
      " moved " +
      label(example.diagnostic.actual) +
      " instead of " +
      label(example.b) +
      ". Check the join between blocks.";
  return out;
}
