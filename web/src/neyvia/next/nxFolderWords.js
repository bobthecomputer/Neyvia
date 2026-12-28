// A folder's name as a person would say it. Agents make folders named after a link, a date or an id
// ("https-share-goodnotes-com-s-xdjf…", "scratch-2026-12-15-421cd2"); those names help nobody find a chat again.
// Only the words change: grouping, search and tooltips keep the real name and path.
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const ID = /^(?:[\w-]*[_-])?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^[0-9a-f]{16,}$/i;
const known = new Map();

// Codex names the folder of a chat started without one after its first words ("please", "https-www-youtube-com-…").
const CODEX_HOME = /[\\/]documents[\\/]codex[\\/](\d{4}-\d{2}-\d{2})[\\/][^\\/]+[\\/]?$/i;
const SCRATCH = /^scratch-(\d{4}-\d{2}-\d{2})(?:-[0-9a-f]+)?$/i;

function words(name, path) {
  const [, month, day] = (CODEX_HOME.exec(path) || SCRATCH.exec(name))?.[1].split("-") || [];
  if (MONTHS[month - 1]) return `Scratch, ${Number(day)} ${MONTHS[month - 1]}`;
  if (/^https?-/i.test(name)) return "Scratch";
  return ID.test(name) ? "Private folder" : name;
}

/** `path` tells a folder an agent app made apart from a project that happens to carry the same name. */
export function folderWords(name, path = "") {
  const key = `${name || ""}\n${CODEX_HOME.test(path) ? path : ""}`;
  if (!known.has(key)) { if (known.size > 2000) known.clear(); known.set(key, words(String(name || ""), String(path || ""))); }
  return known.get(key);
}
