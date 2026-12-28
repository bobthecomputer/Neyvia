// Where a Brief card stands in its chat. The PC numbers a card by its own count, not by the chat's messages, and writes
// it a moment before the message it was made for is saved. By number alone it jumped above that message right after a
// send, and in a longer chat to the very top. So its place comes from the time: under the message it was written for.

const EARLY_MS = 2 * 60000; // the message can be saved this long after its card
const LATE_MS = 10 * 60000; // and a card can come this long after its message, from work under way
export const isReport = item => Boolean(item?.data?.intentReport);
const time = item => Date.parse(item?.at);

/** The rows with each card in its place. A card whose message is not loaded keeps the place its number gives it. */
export function placeReports(items) {
  if (!items.some(isReport)) return items;
  const rest = items.filter(item => !isReport(item));
  const under = rest.map(() => []), loose = [];
  for (const report of items.filter(isReport)) {
    const at = time(report);
    let home = -1, near = Infinity;
    rest.forEach((item, index) => {
      if (item.kind !== "user") return;
      const wait = time(item) - at;
      if (wait <= EARLY_MS && -wait <= LATE_MS && Math.abs(wait) < near) { home = index; near = Math.abs(wait); }
    });
    if (home < 0) { loose.push(report); continue; }
    // Made during the work, it stands after the steps that came before it.
    while (rest[home + 1] && rest[home + 1].kind !== "user" && time(rest[home + 1]) <= at) home += 1;
    const seq = rest[home].seq;
    under[home].push(report.seq === seq ? report : { ...report, seq });
  }
  const placed = rest.flatMap((item, index) => [item, ...under[index].sort((a, b) => time(a) - time(b))]);
  for (const report of loose) {
    let index = placed.length;
    while (index > 0 && Number(placed[index - 1].seq) > Number(report.seq)) index -= 1;
    placed.splice(index, 0, report);
  }
  return placed;
}
