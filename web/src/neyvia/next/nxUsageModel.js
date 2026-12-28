import { currentLimits } from "./nxReadingModel.js";
// Usage pane model: formatting and shaping for GET /api/ui/usage. Pure functions, no I/O.
// Rule: plan traffic is shown as tokens and plan percent, never as a price; a price exists only for API-key rows.

export const RANGES = [
  { value: "day", label: "Day" },
  { value: "week", label: "Week" },
  { value: "month", label: "Month" },
];

export const APP_ORDER = ["claude-code", "codex", "opencode"];
// Dates follow the interface language (English), not the PC's regional format, so labels match the rest of the UI.
const UI_LOCALE = "en-GB";
const APP_NAMES = { "claude-code": "Claude Code", codex: "Codex", opencode: "OpenCode" };
const AGENT_NAMES = { "claude-code": "Claude Code", codex: "Codex", "neyvia-agent": "Neyvia agent", opencode: "OpenCode" };
const PROVIDER_NAMES = { anthropic: "Claude", openai: "Codex / OpenAI", "opencode-go": "OpenCode Go", "openai-codex": "Codex login", deepseek: "DeepSeek", openrouter: "OpenRouter", google: "Google" };
const SOURCE_NAMES = { "codex-rollout": "Codex session log", "codex-cli": "Codex app", "claude-mod": "Claude Code mod", "claude-usage": "Claude /usage", "claude-statusline": "Claude status line", "claude-stream": "Claude chat stream" };

export const appName = app => APP_NAMES[app] || app;
export const agentName = agent => AGENT_NAMES[agent] || agent;
export const providerName = provider => PROVIDER_NAMES[provider] || provider;
export const sourceName = source => SOURCE_NAMES[source] || source || "reader";

/** 1234567 -> "1.23M". Always says the magnitude; the unit ("tokens") is written by the caller. */
export function fmtTokens(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const n = Number(value);
  const abs = Math.abs(n);
  const trim = (x, digits) => x.toFixed(digits).replace(/\.0+$/, "").replace(/(\.\d*?)0+$/, "$1");
  if (abs >= 1e9) return `${trim(n / 1e9, abs >= 1e10 ? 1 : 2)}B`;
  if (abs >= 1e6) return `${trim(n / 1e6, abs >= 1e7 ? 1 : 2)}M`;
  if (abs >= 1e3) return `${trim(n / 1e3, abs >= 1e4 ? 0 : 1)}K`;
  return String(Math.round(n));
}

export const fmtPercent = (share, digits = 0) => (share == null || !Number.isFinite(Number(share)) ? "—" : `${(Number(share) * 100).toFixed(digits)}%`);

export function fmtUsd(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const n = Number(value);
  if (n > 0 && n < 0.01) return "<$0.01";
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** One round figure to read: "$1,714", "$12", "$2.46". The exact one is in "How this is counted". */
export function fmtUsdWhole(value) {
  const n = Number(value);
  return value == null || !Number.isFinite(n) || n < 10 ? fmtUsd(value) : `$${Math.round(n).toLocaleString("en-US")}`;
}

/** A price whose tier was not fully recorded is a low–high range; one figure when both ends round the same. */
export function fmtUsdRange(low, high) {
  const a = fmtUsd(low);
  const b = fmtUsd(high ?? low);
  return a === b || high == null ? a : `${a}–${b}`;
}

export const fmtCount = value => (value == null || !Number.isFinite(Number(value)) ? "—" : Number(value).toLocaleString("en-US"));

/** New work in a bucket: input that was not read from cache, plus output. */
export const freshTokens = cell => Math.max(0, (cell?.input || 0) - (cell?.cached || 0)) + (cell?.output || 0);
export const allTokens = cell => (cell?.input || 0) + (cell?.output || 0);

export function dayLabel(day, index, count) {
  const date = new Date(`${day}T12:00:00`);
  if (count <= 8) return date.toLocaleDateString(UI_LOCALE, { weekday: "short", day: "numeric" });
  return index % 5 === 0 || index === count - 1 ? date.toLocaleDateString(UI_LOCALE, { month: "short", day: "numeric" }) : "";
}

/** "Nice" axis maximum and three ticks, so the axis never invents precision. */
export function axis(max) {
  if (!(max > 0)) return { top: 1, ticks: [0] };
  const exp = 10 ** Math.floor(Math.log10(max));
  const step = [1, 2, 2.5, 5, 10].map(m => m * exp).find(s => s * 4 >= max) || 10 * exp;
  const top = Math.ceil(max / step) * step;
  return { top, ticks: [0, top / 2, top] };
}

/**
 * Series for the stacked chart, in a fixed order with fixed colours: the two agents most people run, then everyone else as
 * one grey part (named when it is a single agent; `said` lists each one either way).
 */
// The colours are the meter part tokens (nxThemes.css "Meter parts"), never the sun or red: gold means something needs you
// and red a real failure. Claude Code and Codex stay apart for colour-blind eyes in all eight themes (17 Dec: the theme's
// blue against its accent, worst pair 8.3 in OKLab x100); no third hue does next to both of them, hence the grey.
const AGENT_COLORS = { "claude-code": "var(--nx-part-2)", codex: "var(--nx-part-1)" };
const OTHER_COLOR = "var(--nx-faint)";
const MAIN_AGENTS = ["claude-code", "codex"];
export function chartModel(byDay = [], mode = "fresh") {
  const measure = mode === "all" ? allTokens : freshTokens;
  const names = new Set(byDay.flatMap(day => Object.keys(day.agents || {}).filter(agent => measure(day.agents[agent]) > 0)));
  const others = [...names].filter(name => !MAIN_AGENTS.includes(name)).sort();
  const series = [
    ...MAIN_AGENTS.filter(name => names.has(name)).map(name => ({ name, label: agentName(name), color: AGENT_COLORS[name], agents: [name] })),
    ...(others.length ? [{ name: "others", label: others.length === 1 ? agentName(others[0]) : "Others", color: OTHER_COLOR, agents: others }] : []),
  ];
  const columns = byDay.map(day => {
    const of = agent => measure(day.agents?.[agent]);
    const parts = series.map(s => ({ name: s.name, label: s.label, color: s.color, value: s.agents.reduce((sum, agent) => sum + of(agent), 0) }));
    const said = series.flatMap(s => s.agents.map(agent => ({ name: agent, label: agentName(agent), color: s.color, value: of(agent) }))).filter(p => p.value > 0);
    return { day: day.day, parts, said, total: parts.reduce((sum, p) => sum + p.value, 0) };
  });
  const scale = axis(Math.max(0, ...columns.map(c => c.total)));
  return { series, columns, scale, empty: columns.every(c => c.total === 0) };
}

export function planGroups(plans = [], providers = []) {
  const groups = APP_ORDER.map(app => ({ app, rows: [], provider: providers.find(p => p.app === app) || null }));
  for (const row of currentLimits(plans)) {
    let group = groups.find(g => g.app === row.app);
    if (!group) { group = { app: row.app, rows: [], provider: providers.find(p => p.app === row.app) || null }; groups.push(group); }
    group.rows.push(row);
  }
  for (const group of groups) group.rows.sort((a, b) => (a.window === "five_hour" || a.window === "5h" ? 0 : 1) - (b.window === "five_hour" || b.window === "5h" ? 0 : 1));
  return groups;
}

export function ageText(iso, now = Date.now()) {
  const time = iso ? Date.parse(iso) : NaN;
  if (!Number.isFinite(time)) return "";
  const minutes = Math.max(0, Math.round((now - time) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} d ago`;
}

/** "resets today at 17:30", "resets tomorrow at 05:39", "resets Saturday at 05:39", "resets 24 Dec". */
export function resetWords(iso, now = Date.now()) {
  const time = iso ? Date.parse(iso) : NaN;
  if (!Number.isFinite(time)) return "";
  const date = new Date(time);
  const clock = date.toLocaleTimeString(UI_LOCALE, { hour: "2-digit", minute: "2-digit" });
  const days = Math.round((new Date(time).setHours(12, 0, 0, 0) - new Date(now).setHours(12, 0, 0, 0)) / 86400000);
  if (days >= 0 && days < 7) return `resets ${days === 0 ? "today" : days === 1 ? "tomorrow" : date.toLocaleDateString(UI_LOCALE, { weekday: "long" })} at ${clock}`;
  return `resets ${date.toLocaleDateString(UI_LOCALE, { day: "numeric", month: "short" })}`;
}

const WINDOW_NAMES = { five_hour: "5 hours", "5h": "5 hours", weekly: "This week", seven_day: "This week", "7d": "This week", monthly: "This month", "30d": "30 days" };
export const windowName = row => WINDOW_NAMES[row.window] || row.label || row.window;

/** "Thu 11 Dec", for reading a day out. */
export const dayName = day => new Date(`${day}T12:00:00`).toLocaleDateString(UI_LOCALE, { weekday: "short", day: "numeric", month: "short" });

/** Headline numbers. API-equivalent (all priced usage) and billed (API-key rows only) are separate and never added. */
export function headline(data) {
  const totals = data?.totals || {};
  const cost = data?.cost || {};
  return {
    fresh: Math.max(0, (totals.input || 0) - (totals.cached || 0)) + (totals.output || 0),
    cached: totals.cached || 0,
    output: totals.output || 0,
    cacheShare: totals.cacheShare,
    cachedUnknownInput: totals.cachedUnknownInput || 0,
    equivalentUsd: cost.apiEquivalentTotalUsd ?? null,
    equivalentHighUsd: cost.apiEquivalentHighTotalUsd ?? cost.apiEquivalentTotalUsd ?? null,
    billedUsd: cost.billedTotalUsd ?? null,
    billedHighUsd: cost.billedHighTotalUsd ?? cost.billedTotalUsd ?? null,
    requests: cost.requests || 0,
    longContextRequests: cost.longContextRequests || 0,
    rangedRequests: cost.rangedRequests || 0,
    unpricedRequests: cost.unpricedRequests || 0,
    rangeReasons: cost.rangeReasons || [],
    unpricedReasons: cost.unpricedReasons || [],
    apiRows: cost.apiRows || 0,
    pricedShare: cost.pricedShare ?? null,
    unpriced: cost.unpricedModels || [],
  };
}

const BILLING = { api: "API key", plan: "Plan login", free: "Free tier", unknown: "Billing unknown" };
export const billingLabel = billing => BILLING[billing] || BILLING.unknown;

/** One line under a row's price: requests priced in a higher tier, a range, or requests left unpriced, in counts. */
export function pricingNote(row) {
  const p = row?.pricing;
  if (!p || row.apiEquivUsd == null && !p.unpricedRequests) return "";
  const bits = [];
  if (p.longContextRequests) bits.push(`${fmtCount(p.longContextRequests)} of ${fmtCount(p.requests)} requests above ${fmtTokens(p.longContextAbove)}`);
  if (p.offPeakRequests) bits.push(`${fmtCount(p.offPeakRequests)} off-peak`);
  if (p.rangedRequests) bits.push(`${fmtCount(p.rangedRequests)} with an unrecorded tier`);
  if (p.unpricedRequests) bits.push(`${fmtCount(p.unpricedRequests)} not priced`);
  if (p.perRequest === false) bits.push("priced as one total");
  return bits.join(" · ");
}

export function reasonsText(reasons = []) {
  return reasons.map(r => `${r.reason} (${fmtCount(r.requests)} ${r.requests === 1 ? "request" : "requests"})`).join("; ");
}

export function partsText(parts) {
  if (!parts) return "";
  const money = value => (value > 0 && value < 0.01 ? "<$0.01" : `$${value.toFixed(2)}`);
  return `API-equivalent: input ${money(parts.input)} · cache reads ${money(parts.cached)} · cache writes ${money(parts.cacheWrite)} · output ${money(parts.output)}`;
}
