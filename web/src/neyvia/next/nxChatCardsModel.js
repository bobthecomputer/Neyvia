// What a chat's panel says about its context and background work, and the marks that read the same numbers: the
// composer's context mark, plan windows, the sidebar's tidy bar and search scopes. Pure, so the chat-ux
// contracts can run it under node (proofs_chat_ux.py). Readings the backend didn't send stay
// unknown ("—"), never zero.

const isCount = value => typeof value === "number" && Number.isFinite(value) && value >= 0;

/** 1234 -> "1.2k", 32712 -> "33k", 2400000 -> "2.4M"; unknown -> "". */
export function shortTokens(value) {
  if (!isCount(value)) return "";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value >= 10_000_000 ? 0 : 1).replace(/\.0$/, "")}M`;
  if (value >= 10_000) return `${Math.round(value / 1000)}k`;
  if (value >= 1000) return `${(value / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return String(value);
}

const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

/** "37%", "0%" for a measured 0, "<1%" for a non-zero share under one percent; never rounded up to 1%. */
export function percentLabel(used, size) {
  if (!isCount(used) || !isCount(size) || size <= 0) return null;
  const ratio = Math.min(1, used / size);
  return used > 0 && ratio < 0.01 ? "<1%" : `${Math.round(ratio * 100)}%`;
}

// ---- What fills the context window (the composer's ring, its popover and the Context card's bar) ----
// Parts come only from the backend's context.parts (connected_sessions/context_parts.py): the provider's own
// cache split, and for Neyvia's runs what the prompt holds as Neyvia counted it. Nothing here invents a split;
// with no parts the meter is one arc and says which app did not report a breakdown.

export const CONTEXT_PARTS = Object.freeze({
  instructions: { label: "Instructions", tone: 4, hint: "Neyvia's own instructions to the model (Neyvia's estimate)" },
  manuals: { label: "Manuals", tone: 3, hint: "The how-to manuals Neyvia sends with every request (Neyvia's estimate)" },
  tools: { label: "Tool definitions", tone: 2, hint: "The description of every tool the model may call (Neyvia's estimate)" },
  conversation: { label: "Conversation", tone: 1, hint: "Your messages, the replies and tool results: the provider's total minus the parts above" },
  cached: { label: "Re-read from cache", tone: 3, hint: "Sent before; the provider served it from its cache" },
  cache_write: { label: "Written to cache", tone: 2, hint: "New this request; the provider saved it for the next one" },
  fresh: { label: "Read fresh", tone: 1, hint: "New input the provider read in full" },
  output: { label: "Latest reply", tone: 4, hint: "The model's last reply, which this app counts inside the total" },
});
const GROUP_ORDER = { content: ["instructions", "manuals", "tools", "conversation"], cache: ["cached", "cache_write", "fresh", "output"] };

/** Who reported this context, in plain words: the app that owns the chat (from context.source), else null. */
export function contextApp(context) {
  const source = String(context?.source || "");
  if (source.startsWith("claude")) return "Claude Code";
  if (source.startsWith("codex")) return "Codex";
  if (source.startsWith("opencode")) return "OpenCode";
  if (source === "provider-usage" || source.startsWith("neyvia")) return "Neyvia";
  return null;
}

const groupParts = (raw, group, used, size) => {
  const rows = (Array.isArray(raw) ? raw : []).filter(row => row?.group === group && CONTEXT_PARTS[row.id] && isCount(row.tokens) && row.tokens > 0);
  if (!rows.length || rows.reduce((sum, row) => sum + row.tokens, 0) !== used) return [];
  return GROUP_ORDER[group].map(id => rows.find(row => row.id === id)).filter(Boolean).map(row => ({
    id: row.id, ...CONTEXT_PARTS[row.id], tokens: row.tokens, estimated: row.estimated === true,
    share: used > 0 ? row.tokens / used : 0, ratio: size > 0 ? Math.min(1, row.tokens / size) : null,
    percent: size > 0 ? percentLabel(row.tokens, size) : percentLabel(row.tokens, used),
  }));
};

/**
 * The context window as parts: what fills it (`parts`, the ring's arcs), the other reported split (`alsoParts`),
 * free space, where the app compacts and what happens next in plain words. `level` is "ok", "near" (amber: close to
 * the compaction point, or to a full window when no compaction is reported) or "full" (red: the next request will not
 * fit). null when nothing was measured.
 */
export function contextMeter(context) {
  const used = context?.used_tokens ?? context?.usedTokens;
  if (!isCount(used)) return null;
  const size = context?.window_tokens ?? context?.windowTokens;
  const rawTrigger = context?.auto_compact_tokens ?? context?.autoCompactTokens;
  const source = context?.window_source ?? context?.windowSource;
  const known = isCount(size) && size > 0;
  const trigger = isCount(rawTrigger) && rawTrigger > 0 && (!known || rawTrigger <= size) ? rawTrigger : null;
  const ratio = known ? Math.min(1, used / size) : 0;
  const app = contextApp(context);
  const content = groupParts(context?.parts, "content", used, known ? size : 0);
  const cache = groupParts(context?.parts, "cache", used, known ? size : 0);
  const [parts, alsoParts, group] = content.length ? [content, cache, "content"] : cache.length ? [cache, [], "cache"] : [[], [], null];
  const level = known && used >= size ? "full" : trigger != null ? (used >= trigger * 0.9 ? "near" : "ok") : known && ratio >= 0.9 ? "near" : "ok";
  const who = app || "The app";
  const at = trigger == null ? "" : known ? percentLabel(trigger, size) : `${shortTokens(trigger)} tokens`;
  const next = level === "full" ? "The window is full: the next request will not fit. Start a new chat or ask for a summary first."
    : trigger != null ? (used >= trigger ? `${who} will summarise older messages before the next request.` : `${who} will summarise older messages at ${at}.`)
    : known ? `${who} did not report when it summarises older messages. At 100% the next request will not fit.`
    : "The window size is not known, so there is no percentage.";
  return {
    used, size: known ? size : null, known, ratio, level, app, group, parts, alsoParts, next,
    trigger, triggerRatio: trigger != null && known ? trigger / size : null,
    free: known ? { tokens: Math.max(0, size - used), ratio: Math.max(0, 1 - ratio), percent: percentLabel(Math.max(0, size - used), size) } : null,
    windowSource: source || null,
    unsplit: parts.length ? null : `Breakdown not reported by ${app || "this app"}`,
  };
}

/**
 * The composer's context ring (NxComposer ContextRing): the share of the window in use when the app reported the
 * window, else the tokens in context and whether the window is unknown (an assumed window, window_source
 * "unknown") or simply not reported. Built on contextMeter, so it carries the same parts. null when nothing was measured.
 */
export function contextRing(context) {
  const meter = contextMeter(context);
  if (!meter) return null;
  const { used, size, known, ratio, trigger } = meter;
  const unknown = meter.windowSource === "unknown";
  const missing = unknown ? "window not known" : "window not reported";
  const modelDefault = meter.windowSource === "model-default";
  const compacts = trigger != null ? ` · compacts at ${trigger.toLocaleString()}` : "";
  const label = known ? percentLabel(used, size) : `${shortTokens(used)} tokens`;
  const spoken = meter.parts.length ? meter.parts.map(part => `${part.label} ${part.percent}`).join(", ") : meter.unsplit;
  return {
    ...meter, high: meter.level !== "ok",
    // The bar keeps the label short ("12k tokens"); whether the window is known or reported is in the tooltip.
    label,
    title: known ? `${used.toLocaleString()} of ${size.toLocaleString()} tokens${modelDefault ? " · model default" : ""}${compacts}`
      : `${used.toLocaleString()} tokens in context · ${missing}${compacts}`,
    // The composer button's accessible name: how full, what fills it, what happens next.
    spoken: `Context in use: ${known ? `${label} of the window` : `${label}, window size not known`}. ${spoken}. ${meter.next}`,
  };
}

/** A plan window (Codex, Claude Code) arrives as one percentage; the apps do not say which chats used it. */
export function limitFillWords(appName, { inUsage = false } = {}) {
  return `${appName || "The app"} reports how full this window is, not what used it. Tokens by agent and model are ${inUsage ? "in the table on this page" : "in Usage"}.`;
}

/**
 * Context: how full the window is (when the app reported its size), what this chat's runs cost in new
 * and cached tokens, how often it was compacted (measured before and after), and how many older steps fading
 * history sends as one-line notes.
 */
export function contextCard({ context = null, usage = null, compactions = null, fading = null, compactor = null } = {}) {
  const used = context?.usedTokens ?? context?.used_tokens;
  const size = context?.windowTokens ?? context?.window_tokens;
  const trigger = context?.autoCompactTokens ?? context?.auto_compact_tokens;
  const windowUnknown = (context?.windowSource ?? context?.window_source) === "unknown";
  const percent = isCount(used) && isCount(size) && size > 0 ? Math.min(100, Math.round((used / size) * 100)) : null;
  // Collapsed, the card says the most telling number it has: how full the window is, else what is in it,
  // else this chat's new tokens (the bottom strip's old "Latest run · tokens", per chat).
  const headline = percent != null ? percentLabel(used, size) : isCount(used) ? `${shortTokens(used)} tokens`
    : isCount(usage?.newTokens) ? `${shortTokens(usage.newTokens)} new` : isCount(usage?.totalTokens) ? `${shortTokens(usage.totalTokens)} tokens` : "—";
  const rows = [];
  if (isCount(used)) rows.push({ id: "window", label: "In context", value: isCount(size) ? `${shortTokens(used)} of ${shortTokens(size)}` : `${shortTokens(used)} · window ${windowUnknown ? "not known" : "not reported yet"}`,
    ...(windowUnknown && !isCount(size) ? { hint: "This model has no known context size, so no percentage is shown" } : {}) });
  if (isCount(trigger)) rows.push({ id: "trigger", label: "Compacts at", value: shortTokens(trigger) });
  if (usage && isCount(usage.runs) && usage.runs > 0) {
    rows.push({ id: "new", label: "New tokens", value: isCount(usage.newTokens) ? shortTokens(usage.newTokens) : "not reported",
      hint: `Input not read from cache, plus output, over ${plural(usage.runs, "run")}${usage.unknownRuns ? ` (${usage.unknownRuns} without a breakdown)` : ""}` });
    if (isCount(usage.cachedTokens) && usage.cachedTokens > 0) rows.push({ id: "cached", label: "Cached", value: shortTokens(usage.cachedTokens), hint: "Re-read from the provider's cache, billed at a fraction" });
    if (isCount(usage.unknownRuns) && usage.unknownRuns > 0) rows.push({ id: "unsplit", label: "Not split", value: `${plural(usage.unknownRuns, "run")} of ${usage.runs}`, hint: "Runs whose app reported no new/cached breakdown; they are left out of the totals above, not counted as zero" });
    const latest = usage.latest;
    if (latest && (isCount(latest.newTokens) || isCount(latest.totalTokens))) {
      rows.push({ id: "latest", label: "Latest run", value: isCount(latest.newTokens) ? `${shortTokens(latest.newTokens)} new${isCount(latest.cachedTokens) && latest.cachedTokens ? ` · ${shortTokens(latest.cachedTokens)} cached` : ""}` : `${shortTokens(latest.totalTokens)} tokens` });
    }
  }
  if (compactions && isCount(compactions.count) && compactions.count > 0) {
    const last = compactions.last;
    rows.push({ id: "compacted", label: "Compacted", value: `${plural(compactions.count, "time")}${last && isCount(last.beforeTokens) && isCount(last.afterTokens) ? ` · last ${shortTokens(last.beforeTokens)} → ${shortTokens(last.afterTokens)}` : ""}` });
  }
  // Neyvia's own compaction (older records replayed as a summary), measured by the provider: the input tokens of
  // the last request before it and of the first request after it. Never an estimate; an after not yet reported
  // says so. Omitted when the Compacted row above already shows the same two numbers.
  if (compactor && ["compacted", "reused"].includes(compactor.status)) {
    const before = isCount(compactor.beforeTokens) && compactor.beforeTokens > 0 ? compactor.beforeTokens : null;
    const after = isCount(compactor.afterTokens) && compactor.afterTokens > 0 ? compactor.afterTokens : null;
    const last = compactions?.last;
    const shown = before != null && after != null && last?.beforeTokens === before && last?.afterTokens === after;
    if (!shown) {
      const from = before != null ? shortTokens(before) : "before not measured";
      const to = after != null ? `${shortTokens(after)} input` : "after: measured on the next reply";
      rows.push({ id: "summary", label: "Summarised", value: `${from} → ${to}`,
        hint: "Input tokens the provider reported for the last request before Neyvia summarised older records, and for the first request after" });
    }
  }
  // Fading history: a real count of older steps sent as notes. What that kept out of a request is not measured
  // (the provider never sees the unfaded history), so no token figure is shown.
  if (fading && fading.status === "faded" && isCount(fading.faded) && fading.faded > 0) {
    rows.push({ id: "fading", label: "Fading history", value: `${plural(fading.faded, "older step")} as notes`, hint: "Older steps are sent as one-line notes; every record stays on disk and the agent can zoom back in" });
  } else if (fading && isCount(fading.steps) && fading.steps > 0) {
    rows.push({ id: "fading", label: "Fading history", value: `${plural(fading.steps, "step")} kept in full`, hint: "Short enough to send whole; older steps fade once the chat grows" });
  }
  // Red only when the next request will not fit; caution (amber) near the compaction point; never red for "fairly full".
  const meter = contextMeter(context);
  const tone = percent == null ? "" : meter?.level === "full" ? "red" : meter?.level === "near" ? "caution" : "ok";
  // percentText is what people read ("<1%", "0%", "37%"); percent stays the rounded number the meter fills to.
  return { headline, percent, percentText: percent != null ? percentLabel(used, size) : null, tone, rows, ...(meter ? { meter } : {}) };
}

const RUNNING = new Set(["running", "working", "queued", "starting", "planning", "active", "waiting", "waiting_approval", "waiting_input", "waiting_capacity", "paused", "held"]);
const isLive = status => RUNNING.has(String(status || "").toLowerCase());

/**
 * Background tasks: this chat's helpers (sub-agents, walked as a tree), Autopilot runs, routine (workflow) runs
 * and parallel branches. `running` counts the live ones; the header reads "1 running" or how many ran.
 */
export function backgroundCard({ helpers = [], autopilot = [], workflows = [], branches = [] } = {}) {
  const rows = [];
  const walk = (nodes, depth) => {
    for (const node of nodes || []) {
      rows.push({ kind: "helper", id: String(node.id || node.sessionId || node.name || rows.length), title: node.title || node.name || "Helper", status: String(node.status || ""), live: isLive(node.status), depth });
      walk(node.children, depth + 1);
    }
  };
  walk(helpers, 0);
  // A run the owner removed from the chat leaves this card too; its record stays in What's running.
  // A saved "running" whose worker the PC says is gone (workerActive false) is not running; Stop shows as stopping.
  for (const run of (autopilot || []).filter(run => !run?.dismissed)) {
    const saved = String(run.state || run.status || "");
    const gone = run.workerActive === false && isLive(saved);
    const stopping = Boolean(run.stopping) && !gone && isLive(saved);
    rows.push({ kind: "autopilot", id: String(run.runId || run.id), title: run.title || run.goal || run.text || "Autopilot run",
      status: stopping ? "stopping" : gone ? "not_running" : saved, live: stopping || (!gone && isLive(saved)), depth: 0 });
  }
  for (const run of workflows || []) rows.push({ kind: "workflow", id: String(run.runId || run.id), title: run.title || run.name || "Routine run", status: String(run.state || run.status || ""), live: isLive(run.state || run.status), depth: 0 });
  for (const branch of branches || []) rows.push({ kind: "branch", id: String(branch.id || branch.branch), title: branch.title || branch.branch || "Branch", status: String(branch.state || branch.status || ""), live: isLive(branch.state || branch.status), depth: 0 });
  const running = rows.filter(row => row.live).length;
  const stalled = rows.filter(row => row.status === "not_running").length;  // its worker is gone: neither running nor finished
  const headline = running ? `${running} running` : stalled ? `${stalled} not running` : rows.length ? `${rows.length} finished` : "None";
  return { rows, running, total: rows.length, headline };
}

/**
 * The stale-chats bar under search shows only when tidying is worth an action: ten or more stale chats,
 * or stale chats making up at least one in twenty of a list over the tidy threshold. Below that the
 * count lives in the search filter menu, one click away.
 */
export function tidyBarWorthwhile(total, stale, threshold = 30) {
  if (!isCount(total) || !isCount(stale) || stale <= 0) return false;
  return stale >= 10 || (total > threshold && stale * 20 >= total);
}

/** The chat scope that search narrows to (the old All / Native / Hybrid / Connected tabs). */
export const CHAT_SCOPES = [
  { value: "all", label: "All chats" },
  { value: "native", label: "Neyvia’s own agent" },
  { value: "hybrid", label: "Your apps, run by Neyvia" },
  { value: "connected", label: "Your apps’ own chats" },
];

export function scopeLabel(scope) {
  return CHAT_SCOPES.find(option => option.value === scope)?.label || CHAT_SCOPES[0].label;
}
