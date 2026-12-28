import { useEffect, useState } from 'react';
import { openThread, useNx } from './nxStore.js';
import { inlineQuestion, liveWork } from './nxLiveWorkModel.js';
import { os } from './nxOsStore.js';
import { windowKey } from './nxPlacementModel.js';
import { PendingCard } from './NxPendingCard.jsx';

export function NxQuestionPane({ target }) {
  let identity;
  try { identity = JSON.parse(target) || {}; } catch { identity = {}; }
  const { sessionId, requestId } = typeof identity === "object" ? identity : {};
  const session = useNx(state => state.sessions[sessionId]);
  const run = useNx(state => state.runs[sessionId]);
  const thread = useNx(state => state.threads[sessionId]);
  const [read, setRead] = useState(false);
  useEffect(() => {
    let current = true;
    if (sessionId && requestId) void openThread(sessionId).finally(() => { if (current) setRead(true); });
    return () => { current = false; };
  }, [sessionId, requestId]);
  const work = liveWork(session || {}, run, thread);
  const request = inlineQuestion(session?.attention, run?.pendingRequest || thread?.pendingRequest);
  const current = request?.requestId === requestId && work.kind === 'waiting_user';
  useEffect(() => {
    if (read && thread?.status === 'ready' && !current) {
      os.closeWindow(windowKey({ type: 'pane', kind: 'question', target }));
    }
  }, [read, thread?.status, current, target]);
  if (!sessionId || !requestId) return <p className="nx-question-pane">This question is unavailable. Open the current chat to read its request.</p>;
  return <div className="nx-question-pane nx-scroll">
    <p>Answer for <strong>{session?.title || 'this chat'}</strong>. Move this card wherever it helps.</p>
    {current ? <PendingCard key={request.requestId} sessionId={sessionId} request={request} appName="The agent" />
      : thread?.status === 'error' ? <p role="alert">Could not read this question. <button type="button" className="nx-link" onClick={() => void openThread(sessionId)}>Try again</button></p>
      : <p role="status">Checking the current question…</p>}
  </div>;
}
