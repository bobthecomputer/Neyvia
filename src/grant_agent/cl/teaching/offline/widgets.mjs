// The trusted host supplies a fresh window and a hard action boundary. Menu
// text never authorizes a key. Only the tool's observations cross this API.
export async function inspectShortcuts({ name, identity, open, allowed }) {
  if (
    !/^[a-z][a-z0-9-]{1,39}$/.test(name) ||
    !/^[a-f0-9]{64}$/.test(identity) ||
    !(allowed instanceof Set)
  )
    throw Error("Expected approved display profile");
  const start = performance.now();
  const { surface, start: initial } = await open([], true);
  if (!Array.isArray(surface?.menu) || !initial) throw Error("No observable menu");
  const menu = surface.menu.filter((r) => r.enabled && allowed.has(r.key));
  const commands = menu.filter((r) => menu.filter((s) => r.key === s.key).length === 1).slice(0, 20);
  const events = [];
  async function probe(keys) {
    if (keys.some((k) => !allowed.has(k))) throw Error("Outside approved scope");
    const { start, states } = await open(keys, false);
    if (JSON.stringify(start) !== JSON.stringify(initial) || states.length !== keys.length)
      throw Error("Changed initial document or missing step");
    const event = { keys, states };
    events.push(event);
    return event;
  }
  for (const { key } of commands) await probe([key]);
  const toggles = commands.filter((r) => r.checked !== null).slice(0, 4);
  const edit = events.find((e) =>
    e.states[0].panels.some(
      (panel) =>
        !panel.readOnly &&
        initial.panels.some(
          (i) => i.role === panel.role && i.text && panel.text && i.text !== panel.text,
        ),
    ),
  );
  for (const { key } of toggles) {
    await probe([key, key]);
    if (edit) {
      await probe([key, ...edit.keys]);
      await probe([...edit.keys, key]);
    }
  }
  for (const a of toggles) for (const b of toggles) if (a !== b) await probe([a.key, b.key]);
  return { name, identity, surface, initial, events, ms: Math.round(performance.now() - start) };
}
