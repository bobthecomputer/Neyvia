// Every time on screen is written here, the way a person says it. A number is seconds or milliseconds since 1970, a text any date.

const stamp = value => typeof value === 'number' ? (value < 1e12 ? value * 1000 : value) : Date.parse(value || '');

/** "under a minute", "5 min", "3 h", "2 days". */
export function spanWords(ms) {
  const minutes = Math.floor(Math.max(0, ms) / 60000), hours = Math.floor(minutes / 60);
  return minutes < 1 ? 'under a minute' : minutes < 60 ? `${minutes} min` : hours < 48 ? `${hours} h` : `${Math.floor(hours / 24)} days`;
}

// One formatter per shape: making one costs a hundred times more than using it, and Activity names a thousand days at once.
const shapes = { day: { day: 'numeric', month: 'short' }, long: { weekday: 'long', day: 'numeric', month: 'long' }, clock: { hour: '2-digit', minute: '2-digit' },
  exact: { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' } };
const made = new Map();
function spell(shape, date, year = false) {
  const key = shape + year;
  if (!made.has(key)) made.set(key, new Intl.DateTimeFormat('en-GB', { ...shapes[shape], ...(year ? { year: 'numeric' } : {}) }));
  return made.get(key).format(date);
}
const otherYear = (date, now) => date.getFullYear() !== new Date(now).getFullYear();

/** "now", "5 min ago", "2 h ago", "yesterday", "12 Dec". */
export function when(value, now = Date.now()) {
  const at = stamp(value);
  if (!Number.isFinite(at)) return '';
  const age = Math.max(0, now - at);
  if (age < 45000) return 'now';
  if (age < 3600000) return `${Math.max(1, Math.floor(age / 60000))} min ago`;
  const date = new Date(at), day = new Date(now);
  if (date.toDateString() === day.toDateString() || age < 6 * 3600000) return `${Math.floor(age / 3600000)} h ago`;
  day.setDate(day.getDate() - 1);
  if (date.toDateString() === day.toDateString()) return 'yesterday';
  return spell('day', date, otherYear(date, now));
}

/** The heading a day gets in a list: "Today", "Yesterday", "Monday 15 December". */
export function dayWords(value, now = Date.now()) {
  const date = new Date(stamp(value)), day = new Date(now);
  if (date.toDateString() === day.toDateString()) return 'Today';
  day.setDate(day.getDate() - 1);
  if (date.toDateString() === day.toDateString()) return 'Yesterday';
  return spell('long', date, otherYear(date, now));
}

export const clockWords = value => { const at = stamp(value); return Number.isFinite(at) ? spell('clock', new Date(at)) : ''; };
export const exactWords = value => { const at = stamp(value); return Number.isFinite(at) ? spell('exact', new Date(at), otherYear(new Date(at), Date.now())) : ''; };

/** "40 s", "12 min", "1 h 5 min", "3 days": how long something has taken. */
export function lasted(ms) {
  if (!Number.isFinite(ms) || ms < 0) return "";
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
  return `${Math.round(hours / 24)} days`;
}
export const lastedSince = (value, now = Date.now()) => lasted(now - Date.parse(value || ""));
