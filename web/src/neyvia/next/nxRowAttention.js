import { storyLabel, endedLabel, NEEDS_YOU } from './nxSummaryMeaning.js';
import { taskAttention } from './nxTaskAttention.js';

// Keep state separate from progress. A wait for another agent is not a request to Paul.
export function recognitionState(activity, source = {}) {
  if (['Thinking', 'Working', 'Waiting for you', 'Error', 'Updates delayed', 'Checking status'].includes(activity.state)) return activity.state;
  const attention = taskAttention(source);
  if (attention?.kind === 'unknown') return attention.label;
  if (activity.waiting && attention?.kind !== 'needs_you') return `Blocked · Waiting on: ${activity.waiting}`;
  if (attention && attention.kind !== 'working') return attention.label;
  if (activity.state === 'Needs your approval') return NEEDS_YOU;
  if (activity.state === 'Waiting for your answer') return NEEDS_YOU;
  if (activity.state === 'Stopped with an error') return 'Blocked · Stopped with an error';
  const text = activity.progressReported ? activity.text : source.activity || activity.text;
  const ended = ['Done', 'Turn ended', 'Stopped, not finished'].includes(activity.state);
  return ended ? storyLabel(text) || source.outcomeLabel || (activity.state === 'Done' ? endedLabel(text) : activity.state) : activity.state;
}

export function recognitionTone(activity, source) {
  if (['Thinking', 'Working', 'Waiting for you', 'Error', 'Updates delayed', 'Checking status'].includes(activity.state)) return activity.tone;
  const state = recognitionState(activity, source);
  // Gold is a request that waits for an answer. Words that only sound like one are not, or the sidebar's own check
  // (nxProofsEShellContracts) counts a chat that its list does not, and the whole list fails.
  return taskAttention(source || {})?.kind === 'needs_you' ? 'gold' : state.startsWith('Blocked') && !activity.waiting ? 'red' : activity.tone;
}

