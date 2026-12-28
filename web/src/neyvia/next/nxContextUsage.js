// Only provider context measurements belong in this meter. Accumulated turn
// usage is shown separately and is never a substitute for the current input.
const ACTIVE = ["queued", "running", "starting", "thinking", "waiting", "waiting_approval", "waiting_input"];
const time = value => {
  if (typeof value === "number" || typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value)) {
    const n = Number(value);
    return Number.isFinite(n) ? n * (n < 1e12 ? 1000 : 1) : NaN;
  }
  return Date.parse(value || "");
};

/** A prior turn's input size, or another run's or model's, must not become this turn's context meter. */
export function contextForTurn(reported, run) {
  const context = run?.context || reported;
  if (!context) return null;
  const identity = context.runId || context.run_id;
  if (identity && run?.runId && identity !== run.runId) return null;
  if (context.model && run?.model && context.model !== run.model) return null;
  // A chat-level report made before the active turn started describes the previous turn.
  if (context === run?.context || !ACTIVE.includes(run?.state)) return context;
  const at = time(context.updated_at ?? context.updatedAt), started = time(run.startedAt);
  return Number.isFinite(at) && Number.isFinite(started) && at < started ? null : context;
}
