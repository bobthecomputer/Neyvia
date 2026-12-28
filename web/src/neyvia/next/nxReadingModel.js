// Matching seconds are carried by the source; defaults cover older hosts.
export const READING_WINDOWS = { limits: 360, runs: 45, health: 60, preview: 15, usage: 120 };
export function readingTime(value) {
  if (typeof value === "number") return value > 1e10 ? value : value * 1000;
  return value ? Date.parse(value) : NaN;
}
export function readingState(row = {}, source = "limits", now = Date.now()) {
  const at = row.readAt ?? row.at;
  const stamp = readingTime(at), reset = readingTime(row.resetsAt);
  const age = Number.isFinite(stamp) ? Math.max(0, (now - stamp) / 1000) : null;
  const expired = Number.isFinite(reset) && reset <= now;
  const stale = Boolean(row.stale) || expired || age === null || stamp > now + 5000 || age > (row.staleAfterSeconds ?? READING_WINDOWS[source]);
  const minutes = age === null ? null : Math.floor(age / 60);
  const ago = age === null ? "at an unknown time" : minutes < 1 ? "just now" : minutes < 60 ? `${minutes} min ago` : `${Math.floor(minutes / 60)} h ago`;
  return { stale, expired, text: age === null ? "no read time recorded" : `read ${ago}${stale ? " · may be out of date" : ""}`, at };
}
export function currentLimits(rows = [], now = Date.now()) {
  return rows.filter(row => !readingState(row, "limits", now).expired);
}
