import { providerName } from "./nxRowRecognition.js";

// What a message search could and could not read, in words for the person who searched. The service counts every agent
// it knows, also the ones that are not on this PC, so those are left out here: nobody misses messages from them.

const NOT_HERE = new Set(["missing", "off"]);
const HEADS = {
  pending: "Still searching messages…", slow: "Message search is slow right now", partial: "Some messages were not searched",
  cut: "Long chats were searched in part", titles: "Only names were searched", done: "Search tips",
};
const chats = count => `${count} ${count === 1 ? "chat" : "chats"}`;

/** `state`: pending, slow, partial, cut, titles or done. `rows`: one line for each agent whose messages were not all read. */
export function searchCoverageView(coverage, sources = []) {
  if (!coverage) return { state: "pending", head: HEADS.pending, rows: [] };
  const gone = new Set((sources || []).filter(source => source.available === false && NOT_HERE.has(source.state)).map(source => source.app));
  const providers = Object.entries(coverage.providers || {}).filter(([app]) => !gone.has(app));
  const rows = [];
  let gaps = coverage.queryValid === false;
  for (const [app, value] of providers) {
    const left = [value.pending ? `${chats(value.pending)} still to search` : "", value.limited ? `${chats(value.limited)} searched in part` : "",
      value.failed || value.unavailable ? `${chats((value.failed || 0) + (value.unavailable || 0))} not searched` : ""].filter(Boolean);
    if (left.length) rows.push({ app, name: providerName(app), text: left.join(", ") });
    gaps ||= Boolean(value.failed || value.unavailable);
  }
  for (const app of coverage.unavailableSources || []) {
    if (gone.has(app)) continue;
    gaps = true;
    if (!rows.some(row => row.app === app)) rows.push({ app, name: providerName(app), text: "did not answer" });
  }
  const state = coverage.mode === "titles-only" ? "titles" : coverage.stalled ? "slow" : coverage.pending ? "pending"
    : gaps ? "partial" : rows.length ? "cut" : "done";
  return { state, head: HEADS[state], rows };
}

/** The one sentence a screen reader hears once a search has settled. */
export function searchSpoken(found, state, unloaded = false) {
  const words = found ? `${chats(found)} found` : unloaded ? "No matches in loaded chats" : "No chats match";
  return `${words}${state === "pending" || state === "slow" ? " so far" : state === "partial" ? ". Some messages were not searched" : ""}.`;
}
