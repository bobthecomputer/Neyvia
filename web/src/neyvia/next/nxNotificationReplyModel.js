// This packet is descriptive; the server rereads the exact live request before accepting it.
export function notificationReply(reply, actionId) {
  const match = /^question-choice-([0-2])$/.exec(String(actionId || ''));
  if (!match || !reply?.sessionId || !reply.requestId || !reply.questionId) return null;
  const answer = reply.choices?.[Number(match[1])];
  if (typeof answer !== 'string' || !answer.trim()) return null;
  return { runId: reply.runId || '', sessionId: reply.sessionId, requestId: reply.requestId,
    response: { decision: 'approve', answers: { [reply.questionId]: answer } } };
}
export const notificationActions = reply => (reply?.choices || []).slice(0, 3).map((title, index) => ({ action: `question-choice-${index}`, title }));
