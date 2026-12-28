// Optional second pass for keyboards. Probe the transition at one location
// before moving on. Neither practice seeds nor goals are available here.
import { isDeepStrictEqual as equal } from "node:util";
import { sha } from "./browser.mjs";

function controls(events) {
  const locations = new Map();
  for (const { keys, moves } of events) {
    const m = /^([RDLU]{1,10})([ESAB])$/.exec(keys);
    if (!m || moves.length !== 1) continue;
    const [, prefix, key] = m;
    if (!locations.has(prefix)) locations.set(prefix, new Map());
    const observed = locations.get(prefix);
    if (observed.has(key) && observed.get(key) !== moves[0]) throw Error("Inconsistent action");
    observed.set(key, moves[0]);
  }
  for (const [prefix, observed] of locations) {
    const actions = [...observed].map(([key, move]) => ({ key, move }));
    const other = actions.find((a) => a.move !== actions[0].move);
    if (other) return { prefix, actions: [actions[0], other] };
  }
  return null;
}

export async function repeatAtCursor(program, capture) {
  const start = performance.now();
  if (
    program.name !== capture.name ||
    program.params !== capture.params ||
    !equal(program.identity, capture.identity)
  )
    throw Error("Changed app");
  if (capture.events.length > 252) throw Error("No room for four probes");
  const choice = controls(capture.events);
  if (!choice) return { changed: false, choice, events: [], ms: 0 };
  const { prefix, actions } = choice;
  const events = [];
  let changed = false;
  for (const first of actions) {
    for (const next of actions) {
      const keys = prefix + first.key + next.key;
      const row = await program.run(capture.seed, keys);
      if (
        row.board !== capture.board ||
        row.game !== capture.game ||
        row.params !== capture.params ||
        row.seed !== capture.seed
      )
        throw Error("Cannot reproduce navigation");
      const moves = row.moves;
      if (
        moves.length === 2 &&
        moves[0] === first.move &&
        moves[1] !== first.move &&
        moves[1] !== next.move
      )
        changed = true;
      events.push({ keys, moves, save: sha(row.save), ms: row.ms });
    }
  }
  const ms = Math.round(performance.now() - start);
  const result = { changed, choice, events, ms };
  if (changed) {
    // Compile through the ordinary candidate generator. The original capture
    // stays immutable and no text is eligible without a new practice panel.
    result.capture = { ...capture, events: [...events, ...capture.events], ms: capture.ms + ms };
  }
  return result;
}
