// One time axis for chat events and the frame recorder. No generated pictures.
export function belongsToChat(run, sessionId) {
  return Boolean(sessionId && (run.key === sessionId || run.agent?.chatId === sessionId || run.agent?.chatId === String(sessionId).split(":").pop()));
}
export function historyItems(items = [], recording = null) {
  const frames = (recording?.keyframes || []).map(row => ({ id: `frame:${row.id}`, kind: "frame", at: new Date(row.t * 1000).toISOString(), data: row }));
  const actions = (recording?.entries || []).map(row => ({ id: `screen:${row.id || row.n}`, kind: "screen-action", at: new Date(row.t * 1000).toISOString(), data: row }));
  return [...items, ...frames, ...actions].filter(row => row && !row.optimistic).map((row, index) => ({ ...row, historyOrder: index })).sort((a, b) => {
    const at = Date.parse(a.at), bt = Date.parse(b.at);
    return Number.isFinite(at) && Number.isFinite(bt) && at !== bt ? at - bt : a.historyOrder - b.historyOrder;
  }).map((row, seq) => ({ ...row, seq }));
}
export function framePair(frames = [], at, surface = "") {
  const eligible = frames.filter(row => (!surface || row.surface === surface) && row.t * 1000 <= at).sort((a, b) => a.t - b.t);
  const after = eligible.at(-1) || null;
  const before = after ? eligible.slice(0, -1).findLast(row => row.surface === after.surface) || null : null;
  return { before, after };
}
export function changesMoment(item) {
  return ["diff", "approval", "question", "frame", "screen-action"].includes(item.kind) || item.kind === "tool" && ["error", "failed"].includes(item.data?.status);
}
