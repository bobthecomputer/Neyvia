// The composer's slash commands: typing "/" lists the chat's actions (the same ones the + menu holds), each with
// what it does in one line, so the bar needs fewer buttons. Ordered like the chats in the sidebar: what you use
// often and lately comes first (a two-week half-life), and before anything is used, the likeliest actions lead
// (`rank`). Pure, so the ordering is checkable; NxComposer supplies the handlers.

import { local } from "./nxPrimitives.jsx";

const KEY = "slash.usage";
const HALF_LIFE_DAYS = 14;

/** The draft is a command being typed: a slash at the very start and no space yet. */
export function slashQuery(draft) {
  const found = /^\/([^\s/]*)$/.exec(String(draft || ""));
  return found ? found[1].toLowerCase() : null;
}

export function readUsage() {
  const value = local.get(KEY, {});
  return value && typeof value === "object" ? value : {};
}

export function recordUse(id, now = Date.now()) {
  const usage = readUsage();
  const row = usage[id] || { n: 0, at: 0 };
  local.set(KEY, { ...usage, [id]: { n: row.n + 1, at: now } });
}

/** The marked row when the whole command was typed ("/settings"): Send, and a phone's Return, run that instead of
 *  sending the word to the agent. Half a name is still a message. */
export function typedCommand(list, index, query) {
  const row = list[Math.min(index, list.length - 1)];
  return query && row && (row.name === query || (row.aliases || []).includes(query)) ? row : null;
}

/** Often and lately: each use counts less as it ages (two-week half-life), like the sidebar's recent chats. */
export function useScore(row, now = Date.now()) {
  if (!row || !(row.n > 0)) return 0;
  const days = Math.max(0, (now - (row.at || 0)) / 86_400_000);
  return row.n * Math.pow(0.5, days / HALF_LIFE_DAYS);
}

function match(command, query) {
  if (!query) return 0;
  if (command.name.startsWith(query)) return 1;
  if ((command.aliases || []).some(alias => alias.startsWith(query))) return 2;
  // Short queries match the label's words only; from three letters, the explanation's words too.
  const words = `${command.label} ${query.length >= 3 ? command.description || "" : ""}`.toLowerCase();
  return words.split(/[^a-z0-9]+/).some(word => word.startsWith(query)) ? 3 : null;
}

/**
 * The commands to show for a query, best first. Hidden commands (not for this chat) are dropped; unavailable
 * ones stay, after the available ones, so a person sees why they cannot run. With no query, used commands lead
 * by score, then the rest in their likely order.
 */
export function orderCommands(commands, query = "", usage = {}, now = Date.now()) {
  return commands
    .filter(command => !command.hidden)
    .map(command => ({ command, fit: match(command, query), score: useScore(usage[command.id], now) }))
    .filter(row => row.fit !== null)
    .sort((a, b) => Number(Boolean(a.command.disabled)) - Number(Boolean(b.command.disabled))
      || a.fit - b.fit || b.score - a.score || a.command.rank - b.command.rank)
    .map(row => row.command);
}
