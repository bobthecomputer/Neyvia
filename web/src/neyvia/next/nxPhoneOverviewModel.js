import { overviewActivity, progressSentence, isShellActivity } from './nxOverviewPresentation.js';
import { endedLabel } from './nxSummaryMeaning.js';

// The aggregate already reads live tails. Home need not wait for the sidebar's full batch.
// Keep its run clock separate: lastActivityAt can be a tool, not the sentence's timestamp.
export function homeActivity(row, thread, run, source) {
  // An older overview reading never speaks for a chat the list already shows as ended (or the other way round).
  const agrees = source?.state !== 'working' || ['working', 'waiting', 'blocked', 'unknown'].includes(row.status);
  const activity = overviewActivity(row, thread, { run: run || (agrees ? source : null) });
  // The aggregate may have only a shell command while its assistant tail is unread.
  // Keep the real state and clock instead of presenting command arguments as prose.
  const command = isShellActivity(source?.activity);
  const sentence = command ? '' : progressSentence(source?.activity);
  if (!activity.progressReported && /^Activity unavailable:/i.test(sentence)) return { ...activity, error: 'Could not read its latest step.' };
  return !activity.progressReported && sentence && !['Working', 'Starting…', 'Idle', 'Done'].includes(sentence)
    ? { ...activity, text: sentence, progressReported: true, state: ['done', 'completed'].includes(row.status) ? endedLabel(source.activity) : activity.state }
    : activity;
}
