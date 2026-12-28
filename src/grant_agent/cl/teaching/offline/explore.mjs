import { sha } from "./browser.mjs";

// Each direction probe starts on a new copy. No reference goals are inputs.
// The second pass looks at how the same controls behave after a successful edit.
export async function explore(program) {
  const start = performance.now(),
    seed = 287421;
  const initial = await program.run(seed, "", true);
  const { frame, ...page } = initial.look;
  const out = {
    name: program.name,
    identity: program.identity,
    game: initial.game,
    params: initial.params,
    seed,
    board: initial.board,
    page: { ...page, image: sha(frame) },
    events: [],
  };
  const steps = ["E", "S", "A", "B", "EA", "SA", "EB", "SB"];
  const probe = async (keys) => {
    const r = await program.run(seed, keys);
    if (r.board !== initial.board) throw Error("Non-repeatable initial board");
    const row = { keys, moves: r.moves, save: sha(r.save), ms: r.ms };
    out.events.push(row);
    return row;
  };
  for (const prefix of ["", "R", "D", "RR", "DD", "RD", "RRD", "RDD", "L", "U"]) {
    for (const key of steps) await probe(prefix + key);
  }
  if (!out.events.some((e) => e.moves.length)) {
    for (const a of ["E", "S"])
      for (const before of ["", "R", "D", "RR", "RD", "RRD"])
        for (const after of ["R", "D", "RD", "DR", "RE", "DE"]) await probe(before + a + after);
  }
  const useful = out.events.filter((e) => e.moves.length === 1);
  const actions = [
    ...new Set(useful.map((e) => e.keys.replace(/^[RDLU]+/, "")).filter((k) => k.length <= 2)),
  ];
  // Try both modes and a change of position, without consulting test prompts.
  for (const action of actions.slice(0, 4)) {
    const a =
      useful.find((e) => e.keys.endsWith(action) && /^[RD]/.test(e.keys)) ||
      useful.find((e) => e.keys.endsWith(action));
    for (const direction of ["R", "D", "RR", "DD", "RD"]) {
      for (const next of actions.slice(0, 2)) await probe(a.keys + direction + next);
    }
  }
  out.ms = Math.round(performance.now() - start);
  return { out, frame };
}
