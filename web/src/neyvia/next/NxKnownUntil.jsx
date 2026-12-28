import { useEffect, useState } from 'react';
import { retryThread, useCheckedSince, useNx, wordsKnownAt } from './nxStore.js';
import { Spinner } from './nxPrimitives.jsx';

// The words already known show at once while the PC is asked for newer ones. Usually the answer replaces them before
// anyone could tell; only when it is late or fails does this line say how old the words are. It is as high as the
// free strip above the first row and takes no room: it covers no words of a short chat and moves nothing.
const LATE_MS = 2000;

export function NxKnownUntil({ sessionId }) {
  const checking = useCheckedSince(sessionId);
  const failed = useNx(state => state.threads[sessionId]?.status === 'error' && state.threads[sessionId].items?.length > 0);
  const trying = useNx(state => Boolean(state.threads[sessionId]?.retrying)); // a short gap: the read runs again by itself
  const newest = useNx(state => state.threads[sessionId]?.items?.at(-1)?.at || ''); // a live update can be newer than the last read
  const [late, setLate] = useState(0);
  useEffect(() => {
    if (!checking) return undefined;
    const timer = setTimeout(() => setLate(checking), Math.max(0, checking + LATE_MS - Date.now()));
    return () => clearTimeout(timer);
  }, [checking]);
  if (!failed && !(checking && late === checking)) return null;
  const knownAt = Math.max(wordsKnownAt(sessionId), Date.parse(newest) || 0), day = new Date(knownAt), today = day.toDateString() === new Date().toDateString();
  const which = knownAt ? `messages after ${day.toLocaleString([], { ...(today ? {} : { day: 'numeric', month: 'short' }), hour: 'numeric', minute: '2-digit' })}` : 'newer messages';
  return (
    <div className="nx-known-until"><div className={`nx-notice${failed && !trying ? " is-warning" : ""}`} role="status">
      {failed && !trying ? <span>Couldn't read {which}.</span> : <><Spinner size={11} /><span>Looking for {which}…</span></>}
      {failed && !trying ? <button type="button" className="nx-link" onClick={() => void retryThread(sessionId)}>Try again</button> : null}
    </div></div>
  );
}
