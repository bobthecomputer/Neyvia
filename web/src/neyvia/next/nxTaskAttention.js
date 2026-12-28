import { endedLabel, storyLabel, NEEDS_YOU } from './nxSummaryMeaning.js';
import { liveWork } from './nxLiveWorkModel.js';

// Sidebar, bell and Task history resolve the same transcript-backed facts.
// A provider can call a turn done while its question remains unanswered.
// Asked for every chat several times a render; a row and its facts give one answer (rows are rebuilt when they change).
const attentionKept = new WeakMap();
export function taskAttention(row, facts = row.sidebar?.taskHistory, working = false) {
  if (working || facts !== row.sidebar?.taskHistory || !row || typeof row !== 'object') return resolveAttention(row, facts, working);
  if (attentionKept.has(row)) return attentionKept.get(row);
  const value = resolveAttention(row, facts, false);
  attentionKept.set(row, value);
  return value;
}
function resolveAttention(row, facts, working) {
  const live = liveWork(row, row.run);
  if (live.kind === 'waiting_user') return { kind: 'needs_you', label: NEEDS_YOU, moment: row.attention };
  // A Codex chat whose rollout moved or vanished: its saved history is not current, so it says so.
  if (row.status === 'unknown') return { kind: 'unavailable', label: 'Unavailable' };
  if (row.sidebar?.readError) return { kind: 'unknown', label: row.sidebar.readErrorReason || "Couldn't read this chat" };
  if (row.sidebar?.readPending) return { kind: 'unknown', label: 'Checking chat history' };
  if (!facts) return null;
  const waiting = ['waiting', 'waiting_input', 'waiting_approval', 'blocked'].includes(row.status);
  if (working && !waiting || ['working', 'running'].includes(row.status)) return { kind: 'working', label: 'Working' };
  const report = facts.report;
  const answeredRequest = report?.title === 'Needs you' && !facts.pending;
  const attention = answeredRequest ? null : storyLabel(report?.text);
  if (!answeredRequest && (report?.kind === 'blocker' || report?.status === 'failed' || attention)) return {
    kind: 'blocked', label: 'Blocked', moment: report,
  };
  if (waiting) return { kind: 'waiting', label: 'Waiting' };
  if (row.status === 'failed') return { kind: 'blocked', label: 'Stopped with an error' };
  if (facts.incomplete) return { kind: 'unknown', label: 'Checking earlier steps' };
  if (['done', 'completed'].includes(row.status)) return { kind: 'ended', label: endedLabel(answeredRequest ? '' : report?.text) };
  if (['stopped', 'interrupted', 'cancelled'].includes(row.status)) return { kind: 'ended', label: 'Stopped, not finished' };
  return { kind: 'idle', label: 'Idle' };
}
