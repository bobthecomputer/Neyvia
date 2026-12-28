// Only automation request metadata marks a check; chat titles never do. A chat already listed is never reclassified,
// and the service keeps game lanes (a folder holding PLAYABLE.json) listed when it classifies.
export const isCheckRequest = id => /(?:^|[-_:])(proof|live-new|live-send|real-request|worker-check|chat-work)(?:[-_:]|$)/.test(String(id || ""));

export function checkSessionEvent(session, event, existing) {
  if (existing || !isCheckRequest(event.runId)) return session;
  return { ...session, origin: "neyvia-harness" };
}
