export function timerDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  return total >= 3600 ? `${Math.floor(total / 3600)}h ${Math.floor(total % 3600 / 60)}m`
    : `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

// live: the event stream is open, so any start, stop or new estimate would have arrived and the reading still holds.
export function timerReading(timer, now, readAt, live = false) {
  const running = timer.status === "running";
  const stale = !live && now - readAt > 10000;
  const elapsed = timer.elapsedSeconds + (running && !stale ? Math.max(0, now - readAt) / 1000 : 0);
  const remaining = timer.targetSeconds == null ? null : timer.targetSeconds - elapsed;
  const overdue = running && remaining != null && remaining <= 0;
  let text = remaining == null ? `${timerDuration(elapsed)} elapsed`
    : running ? remaining > 0 ? `About ${timerDuration(remaining)} left` : `${timerDuration(-remaining)} over estimate`
    : `${timerDuration(elapsed)} elapsed`;
  if (!running && timer.targetSeconds != null) {
    const difference = elapsed - timer.targetSeconds;
    text += ` · ${timerDuration(Math.abs(difference))} ${difference < 0 ? "under" : "over"} ${timer.revisions?.length ? "revised estimate" : "estimate"}`;
  }
  const review = timer.review || {};
  const note = stale && running ? "Reconnecting — last confirmed reading"
    : running && review.status === "requested" ? "Reassessment requested"
    : running && review.status === "dispatching" ? "Requesting a progress update…"
    : running && review.status === "unconfirmed" ? "Reassessment unconfirmed; no duplicate request sent"
    : running && review.status === "unavailable" ? "Elapsed-time tracking; automatic reassessment unavailable"
    : overdue && timer.sessionId ? "Progress review due" : null;
  return { elapsed, remaining, overdue, running, stale, text, note };
}
