// How long a "working" chat has gone without a sign of life, in words. A turn that has shown no new step for hours is
// not working in any sense a person cares about: Home said "Working for 155h 37m" under the same yellow dot as a chat
// that answered a minute ago.

export const STUCK_MS = 2 * 3600 * 1000;
const LIVE_STATES = new Set(["Working", "Thinking", "Starting", "Starting…", "Updates delayed", "Checking status"]);

const stamp = value => { const at = Date.parse(value || ""); return Number.isFinite(at) ? at : 0; };

/** "6 days", "3 h", "45 min", "under a minute". */
export function quietWords(ms) {
  const minutes = Math.floor(ms / 60000);
  if (minutes < 1) return "under a minute";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h`;
  return `${Math.floor(hours / 24)} days`;
}

export function clockTime(at) {
  const date = new Date(at);
  const today = new Date().toDateString() === date.toDateString();
  return date.toLocaleString("en-GB", today ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/**
 * The reading of a chat's last sign of life. `lastAt` is the newest of its last reported step and its last update
 * (the run start only when nothing else exists); `stuck` is true for a chat shown as live with nothing new for 2 h.
 */
export function workPulse({ row, activity, state, clock, now = Date.now() }) {
  const live = LIVE_STATES.has(state) || ["working", "running", "thinking"].includes(row?.status);
  const lastAt = Math.max(stamp(activity?.at), stamp(row?.updated_at), stamp(row?.sidebar?.activityAt)) || stamp(clock?.at);
  const quietMs = lastAt ? Math.max(0, now - lastAt) : 0;
  const stuck = Boolean(live && lastAt && quietMs >= STUCK_MS);
  return { live, lastAt, quietMs, stuck, delayed: state === "Updates delayed" };
}
