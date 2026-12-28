// The ledger records turn outcomes, not acceptance of the user's whole task.
import { endedLabel, needsYou } from './nxSummaryMeaning.js';
const LINE = /^(.+?) · (.+?) \[([^\]]+)\] (finished|FAILED|stopped|was cancelled|LAYA FAILED)(?: after (\S+))?(?:: (.*))?$/;
export function feedLine(text) {
  const match = String(text || '').match(LINE);
  if (!match) return { app: '', title: text, chat: null, ended: '', took: '', said: '' };
  const [, app, title, chat, ended, took = '', said = ''] = match;
  return { app, title, chat, ended, took, said };
}
export function turnOutcome(ended, text = '') {
  return ({ finished: [endedLabel(text), needsYou(text) ? 'gold' : 'muted'], FAILED: ['Failed', 'red'], 'LAYA FAILED': ['LAYA step failed', 'red'], stopped: ['Stopped', 'amber'], 'was cancelled': ['Cancelled', 'amber'], working: ['Working now', 'green'] })[ended] || ['Ended', 'muted'];
}
