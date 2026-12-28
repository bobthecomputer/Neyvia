// How a chat stands, as the end of its row says it: at most one word and one time. The heading above the row may
// already have said the word ("Working"), so a row only adds what its heading does not.
import { chatAsks, chatFailed, openQuestion } from './nxOverviewPresentation.js';
import { etaReading, waitWords } from './nxWorkModel.js';
import { STUCK_MS, workPulse } from './nxStaleWork.js';
import { clockWords, exactWords, spanWords, when } from './nxWhen.js';
import { rowIdentity } from './nxRowRecognition.js';

const LIVE = new Set(['working', 'waiting', 'blocked']);

/**
 * `clockOnly`: the row sits under its day's heading, so only the hour is missing. `activity`: homeActivity(). `clock`: overviewClock(). `source`: this chat's row in the agents overview, when it has one.
 * Returns { live, tone, dot, word, time, wait, stuck, hint }: tone is the row's ("needs" | "error" | "running" | "").
 */
export function rowStanding({ row, activity = {}, source = null, clock = null, group = '', at = null, clockOnly = false, now = Date.now() }) {
  const asks = chatAsks(row, now), failed = chatFailed(row, now);
  const heard = at || row.updated_at || clock?.at || null;
  const base = { live: false, tone: '', dot: 'idle', word: '', time: clockOnly ? clockWords(heard) : when(heard, now), wait: '', stuck: false, hint: exactWords(heard) };
  if (failed) return { ...base, tone: 'error', dot: 'red', word: 'Stopped with an error' };
  if (asks === 'now') return { ...base, tone: 'needs', dot: 'gold', word: group === 'needs' ? '' : 'Needs you' };
  // The row's line is the question itself; the same short word as the sidebar leaves it room on a phone.
  if (!asks && openQuestion(row, now)) return { ...base, tone: 'needs', dot: 'gold', word: 'Question', hint: `Finished with a question, ${base.hint}` };
  if (!asks && ['stopped', 'interrupted', 'cancelled', 'canceled'].includes(row.status)) return { ...base, word: 'Stopped' };
  if (!LIVE.has(row.status) || asks) return base;

  const own = source && ['working', 'waiting', 'asking'].includes(source.state) ? source : null;
  const wait = own?.state === 'working' ? waitWords(own) : null;
  const waits = wait ? wait.line : activity.waiting ? `Waiting for ${activity.waiting.replace(/[.\s]+$/, '')}.` : '';
  const pulse = workPulse({ row, activity, state: activity.state, clock, now });
  const live = { ...base, live: true, tone: group === 'working' ? '' : 'running', dot: waits ? 'waiting' : 'live', word: group === 'working' ? '' : waits ? 'Waiting' : 'Working', wait: waits };
  // Nothing new for two hours is not "working" in any sense a person cares about.
  if (pulse.stuck && !waits) return { ...live, tone: '', word: 'No new step', time: `for ${spanWords(pulse.quietMs)}`, stuck: true, hint: `Last sign of life ${exactWords(pulse.lastAt)}` };
  if (pulse.delayed) return { ...live, tone: '', word: `Can't read ${rowIdentity(row).provider}`, time: pulse.lastAt ? `since ${when(pulse.lastAt, now)}` : '' };
  const eta = own ? etaReading(own.eta, now) : null;
  if (eta && !eta.overdue) return { ...live, time: live.word ? eta.left.replace(/^[AL](?=bout|ess)/, letter => letter.toLowerCase()) : eta.left, hint: eta.title };
  // Since this turn began, as the chat list says it; a run's own start can be hours and several turns earlier.
  const began = Date.parse(row.status_since || (clock?.kind === 'working' ? clock.at : own?.startedAt) || '');
  const ran = now - began;
  if (Number.isFinite(ran) && ran >= 0 && ran < 2 * STUCK_MS) return { ...live, time: `for ${spanWords(ran)}`, hint: `Started ${exactWords(began)}` };
  const last = pulse.lastAt || Date.parse(heard || '');
  return { ...live, time: waits && Number.isFinite(last) ? `for ${spanWords(now - last)}` : pulse.lastAt ? when(pulse.lastAt, now) : base.time };
}
