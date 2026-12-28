// Release QA M16: between Send and the agent's first step a chat said only "Working…", for minutes. The run's
// start-up phase (or, from an older PC, the time since the message) says what is actually happening.

const PHASE_WORDS = {
  "workspace.preparing": () => "Reading the folder…",
  "startup.phase": (app, text, phase) => phase.stage === "native.dispatch" ? "Connecting to the model runtime…" : "Preparing your message…",
  "turn.retry": (app, text) => text || "Retrying the model runtime…",
  // "Connected to Codex": a Neyvia chat runs on a harness, and the phase names it.
  "thread.starting": (app, text) => `Starting ${/^Connected to (.+)$/.exec(text || "")?.[1]?.trim() || app}…`,
  "tools.loading": () => "Loading tools…",
  "thread.started": () => "Waiting for the model's first reply…",
  "turn.started": () => "Waiting for the model's first reply…",
};

function seconds(since, now) {
  const time = Date.parse(since || "");
  return Number.isFinite(time) ? Math.max(0, Math.round((now - time) / 1000)) : null;
}

function clock(total) {
  if (total < 60) return `${total}s`;
  const minutes = Math.floor(total / 60);
  return `${minutes}m ${String(total % 60).padStart(2, "0")}s`;
}

/** The line a working chat shows before the agent's first item of this turn, or null once one has arrived. */
export function startLine({ run = null, items = [], appName = "the agent", now = Date.now() } = {}) {
  // A correction joins the current turn; it does not restart the agent.
  const lastUser = items.findLastIndex(item => item?.kind === "user" && !item.data?.steered && !/#steer-\d+$/.test(String(item.id || '')));
  if (lastUser < 0) return null;
  if (items.slice(lastUser + 1).some(item => ["assistant", "tool", "reasoning"].includes(item?.kind))) return null;
  const sentAt = items[lastUser]?.at || run?.startedAt || null;
  const phase = run?.phase && PHASE_WORDS[run.phase.eventType] ? run.phase : null;
  const waited = seconds(sentAt, now);
  const words = phase ? PHASE_WORDS[phase.eventType](appName, phase.text, phase)
    : waited !== null && waited >= 20 ? `Waiting for ${appName}'s first reply…` : `Starting ${appName}…`;
  return waited !== null && waited >= 5 ? `${words} · ${clock(waited)}` : words;
}
