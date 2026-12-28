/** Adapter request counters can start over on the next turn. */
export const answerKey = row => JSON.stringify([row.runId || "", row.requestId]);

export function confirmedAnswer(request, response, at = new Date().toISOString()) {
  const secret = new Set((request.questions || []).filter(q => q.isSecret).map(q => q.id));
  const answers = Object.fromEntries(Object.entries(response.answers || {}).map(([key, value]) => [key, secret.has(key) ? "Private answer saved" : value]));
  return { requestId: request.requestId, ...(request.runId ? { runId: request.runId } : {}), at,
    kind: request.kind === "approval" || !request.questions?.length ? "approval" : "question",
    data: { title: request.title, command: request.command, questions: request.questions, decision: response.decision, answers } };
}
export function rememberConfirmedAnswer(sessionId, request, response) {
  const receipt = confirmedAnswer(request, response);
  try {
    const key = `nx.confirmed-answers.${sessionId}`;
    const rows = JSON.parse(localStorage.getItem(key) || "[]");
    localStorage.setItem(key, JSON.stringify([...rows.filter(row => answerKey(row) !== answerKey(receipt)), receipt]));
  } catch { /* The server receipt remains the shared record; an accepted answer must not look refused. */ }
  return receipt;
}
export function answerReceipts(sessionId, server = [], items = []) {
  let cached = [];
  try { cached = JSON.parse(localStorage.getItem(`nx.confirmed-answers.${sessionId}`) || "[]"); } catch { /* read-only storage */ }
  const rows = new Map([...cached, ...server].filter(row => row?.requestId).map(row => [answerKey(row), row]));
  for (const item of items) {
    if (!["question", "approval"].includes(item.kind) || (!item.data?.decision && !item.data?.answers)) continue;
    const requestId = item.data.requestId || item.id;
    const runId = item.data.runId || item.runId;
    if (runId) rows.delete(answerKey({ requestId, runId }));
    else {
      const matches = [...rows.values()].filter(row => row.requestId === requestId);
      if (matches.length === 1) rows.delete(answerKey(matches[0]));
    }
  }
  return [...rows.values()].sort((a, b) => String(a.at).localeCompare(String(b.at)));
}
