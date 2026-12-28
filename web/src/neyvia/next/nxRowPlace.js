// The keyboard's place in the chat list. A row that leaves takes the focus with it, and the next Tab began at the top of the
// page: the row after it gets the focus, or the one before it at the end of the list.

const WAIT_MS = 2000; // a row the PC keeps after all stays where it is, and so does the focus

/** Call it just before the row that holds `element` leaves. `id`: a chat that only moves to another heading keeps the focus. */
export function keepPlace(element, id = "") {
  const row = element?.closest(".nx-leaf"), list = row?.closest(".nx-side-list");
  if (!list) return;
  const stops = [...list.querySelectorAll("[data-roving]")], own = stops.filter(stop => row.contains(stop));
  const nearest = [...stops.slice(stops.indexOf(own.at(-1)) + 1), ...stops.slice(0, stops.indexOf(own[0])).reverse()];
  const until = performance.now() + WAIT_MS;
  const look = () => {
    if (row.isConnected) { if (performance.now() < until) requestAnimationFrame(look); return; }
    if (document.activeElement && document.activeElement !== document.body) return; // the person is somewhere else already
    const moved = id && [...list.querySelectorAll(".nx-leaf")].find(leaf => leaf.dataset.sessionId === id)?.querySelector("[data-roving]");
    [moved, ...nearest].find(stop => stop?.isConnected)?.focus();
  };
  requestAnimationFrame(look);
}
