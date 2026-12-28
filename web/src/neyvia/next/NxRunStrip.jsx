import { DisclosureSummary } from "./NxDisclosure.jsx";
import { useLayoutEffect, useRef } from 'react';
import { CornerDownRight } from 'lucide-react';
import { Icon, local, useTick } from './nxPrimitives.jsx';
import { isRunActive } from './nxStore.js';
import { useRunView } from './nxRunViewApi.js';
import { rosterRows, actionWords } from './nxRunViewModel.js';
import { TaskProgress } from './NxRunProgress.jsx';
import { noticeWords } from './nxErrorModel.js';
import './nxRunStrip.css';

// What the chat is doing lives once, as the live line at the end of the thread (NxThread). Above the composer only
// what belongs to the person's own typing stays: a correction on its way, or its delivery receipt (3 Nov: the same
// activity showed three times and the strip sat glued to the composer).
const STEER_RECEIPT_MS = 20000;
// The tasks line came in when its read landed and lifted the chat's words (18 Dec: 32 px, 3.5 s after an app start).
// The height it had last time is held, per chat, until the read lands; a chat without tasks keeps no room.
const ROOMS = 'runstrip.rooms', ROOMS_MAX = 60;
const heldRoom = sessionId => Number((local.get(ROOMS, {}) || {})[sessionId]) || 0;
function keepRoom(sessionId, height) {
  const rooms = { ...(local.get(ROOMS, {}) || {}) };
  if ((Number(rooms[sessionId]) || 0) === height) return;
  delete rooms[sessionId];
  if (height) rooms[sessionId] = height;
  for (const id of Object.keys(rooms).slice(0, -ROOMS_MAX)) delete rooms[id];
  local.set(ROOMS, Object.keys(rooms).length ? rooms : null);
}

export function NxRunStrip({ sessionId, run, steering, beside = false }) {
  const active = isRunActive(run);
  const { view, error, stale, status } = useRunView(sessionId, { working: active });
  const read = Boolean(view) || status === 'ready' || status === 'error';
  const group = useRef(null);
  // With the side panel open its crew list already shows these tasks; one place is enough.
  const tasks = beside ? [] : rosterRows(view);
  const steerAt = run?.lastSteer?.delivery === 'accepted' ? Date.parse(run.lastSteer.at) : NaN;
  const receipt = active && !steering && Number.isFinite(steerAt) && Date.now() - steerAt < STEER_RECEIPT_MS;
  const queued = active && run?.lastSteer?.delivery === 'queued';
  useTick(receipt || tasks.length > 0, receipt ? 1000 : 5000);
  useLayoutEffect(() => {
    if (!read || beside || !sessionId) return;
    const line = group.current?.querySelector('.nx-run-tasks');
    if (!line?.open) keepRoom(sessionId, line ? Math.round(line.getBoundingClientRect().height) : 0); // measured shut, as it opens
  }, [read, beside, sessionId, tasks.length]);
  const steerLine = active && (steering || queued || receipt);
  if (!steerLine && !tasks.length) {
    const held = !read && !beside && sessionId ? heldRoom(sessionId) : 0;
    return held ? <div className="nx-runstrip-group nx-runstrip-room" aria-hidden="true" style={{ '--nx-runstrip-room': `${held}px` }} /> : null;
  }
  return <div ref={group} className="nx-runstrip-group">
  {steerLine ? <div className="nx-steerline" role="status">
    <Icon as={CornerDownRight} size={13} />
    <span>{steering ? `Sending your correction: ${steering}` : queued ? 'Correction queued for the next model step' : 'Your correction reached the agent'}</span>
    {receipt ? <time className="nx-steerline-time" dateTime={run.lastSteer.at}>{new Date(run.lastSteer.at).toLocaleTimeString("en-GB", { hour: '2-digit', minute: '2-digit' })}{run.lastSteer.persistence === 'failed' ? ' · Receipt could not be saved' : ''}</time> : null}
  </div> : null}
  {tasks.length ? <details className="nx-run-tasks">
    <DisclosureSummary>{tasks.length} {tasks.length === 1 ? 'task' : 'tasks'}
      <span>{[view?.counts?.running ? `${view.counts.running} working` : null, view?.counts?.blocked ? `${view.counts.blocked} blocked` : null, view?.counts?.done ? `${view.counts.done} done` : null, stale && (error || tasks.some(row => !['done', 'error', 'interrupted'].includes(row.status))) ? 'Updates delayed' : null].filter(Boolean).join(' · ') || 'Latest reported progress'}</span>
    </DisclosureSummary>
    {error ? <p className="nx-task-blocker">{noticeWords(error)}</p> : null}
    <ol aria-label="Tasks delegated by this chat">{tasks.map(row => <li key={row.id}>
      <div className="nx-run-task-name"><strong>{row.title}</strong><span>{({ running: 'Working', done: 'Done', blocked: 'Blocked', waiting: 'Waiting', interrupted: 'Stopped', error: 'Failed', idle: 'Idle' })[row.status] || 'Status unknown'}</span></div>
      {row.lastAction ? <p>{row.lastActionRunning ? 'Now: ' : 'Last step: '}{actionWords(row.lastAction)}</p> : null}
      <TaskProgress row={row} />
    </li>)}</ol>
  </details> : null}
  </div>;
}
