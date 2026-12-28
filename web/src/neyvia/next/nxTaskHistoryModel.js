// Locate the checked moment in the current history. Loading older moments
// shifts both its offset and the count, without inventing new progress.
export function addedMoments(page, checkpoint) {
  return checkpoint?.momentId && page?.moments?.[0]?.id === checkpoint.momentId &&
    Number.isSafeInteger(page.count) && Number.isSafeInteger(page.offset) && page.offset >= 0 && page.count > page.offset
    ? page.count - page.offset - 1 : null;
}
import { taskAttention } from './nxTaskAttention.js';

// Age alone says nothing about connectivity once an agent stops polling.
export function historyDisconnected(error) { return Boolean(error); }

export function historySummary(row, facts, working) {
  const attention = taskAttention(row, facts || {}, working);
  return { label: attention.kind === 'blocked' && attention.moment ? 'Stuck at' : attention.label,
    ...(attention.moment ? { moment: attention.moment } : {}) };
}
