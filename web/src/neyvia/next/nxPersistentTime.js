// Give the first hour as much room as a long background task.
export const LIMITS = [1, 2, 3, 4, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60,
  75, 90, 105, 120, 135, 150, 165, 180, 210, 240, 270, 300, 330, 360, 420, 480, 540, 600, 660, 720, null];

export function timeLabel(minutes) {
  if (!minutes) return "No limit";
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return [h && h + "h", m && m + "m"].filter(Boolean).join(" ");
}

export function timeOptions(app, choice) {
  const minutes = choice.persistentMinutes;
  return ["codex", "neyvia"].includes(app) && choice.effort === "persistent" && minutes && LIMITS.includes(minutes)
    ? { persistentMinutes: minutes } : {};
}

export function timeRemaining(deadlineMs, now) {
  const seconds = Math.ceil((deadlineMs - now) / 1000);
  if (seconds <= 0) return "Limit reached";
  if (seconds < 60) return seconds + "s left";
  return timeLabel(Math.ceil(seconds / 60)) + " left";
}

export function persistentResult(run) {
  if (run?.effort !== "persistent" || !["completed", "interrupted", "cancelled", "failed"].includes(run.state)) return null;
  const outcome = run.limitReached ? "Time limit reached" : run.state === "failed" ? "Run failed"
    : run.state !== "completed" ? "Stopped" : run.reportedError ? "Reply reported an error"
    : run.verifiedOutcome === "failed" ? "Checks failed" : run.verifiedOutcome === "done" ? "Checks passed"
    : run.verifiedOutcome === "unverified" ? "Unverified" : "Answered";
  const rows = [];
  const seconds = ms => (ms / 1000).toFixed(1) + "s";
  const elapsed = Date.parse(run.updatedAt) - Date.parse(run.startedAt);
  if (Number.isFinite(elapsed) && elapsed >= 0) rows.push(["Elapsed", seconds(elapsed)]);
  if (Number.isFinite(run.firstAssistantDeltaMs)) rows.push(["First text", seconds(run.firstAssistantDeltaMs)]);
  // Only use per-run totals. A provider's cumulative thread total includes earlier turns.
  const usage = run.usage || {};
  if (Number.isFinite(usage.totalTokens)) rows.push(["Tokens", usage.totalTokens.toLocaleString()]);
  if (Number.isFinite(usage.inputTokens) && usage.inputTokens > 0 && Number.isFinite(usage.cachedInputTokens)
      && usage.cachedInputTokens >= 0 && usage.cachedInputTokens <= usage.inputTokens) {
    rows.push(["Input cached", Math.round(100 * usage.cachedInputTokens / usage.inputTokens) + "%"]);
  }
  return { outcome, rows };
}
