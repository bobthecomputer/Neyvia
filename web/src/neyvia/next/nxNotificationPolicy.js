// Which attention events interrupt (PR #210). Choices keep their own lifecycle in nxNotifications.js.
import rules from '../../../../src/grant_agent/notification_rules.json' with { type: 'json' };

const negative = new RegExp(rules.futureOrNegative, 'i');
const outcomes = Object.values(rules.outcomes).map(pattern => new RegExp(pattern, 'i'));
/** A concrete result, a failure or an owner question interrupts; turn endings and routine progress stay in the bell. */
export function shouldNotify(event) {
  if (typeof event.interrupt === 'boolean') return event.interrupt;
  if (event.state === 'failed' || event.state === 'needs_you') return true;
  if (event.kind !== 'run') return true;
  // Older services have no interrupt field. Do not blanket-suppress run/done.
  return String(event.body || '').split(/(?<=[.!?])\s+|\n/).some(line => !negative.test(line) && outcomes.some(pattern => pattern.test(line)));
}
const clipped = (text, max = 140) => text.length <= max ? text : text.slice(0, max - 1).replace(/\s+\S*$/, '') + '…';
export function combinedNotice(events) {
  const latest = events.at(-1);
  if (events.length === 1) return { ...latest, members: events };
  const chats = events.map(event => {
    try { return new URL(event.href, 'https://neyvia.local').searchParams.get('chat'); } catch { return null; }
  });
  const distinctAgents = chats.every(Boolean) && new Set(chats).size === events.length;
  return { ...latest, title: `Neyvia: ${events.length} ${distinctAgents ? 'agents finished' : 'updates ready'}`,
    body: clipped(events.map(event => event.title).join('; ')), members: events };
}
/** One fixed two-minute window for successful results. Urgent notices bypass it; retries replace, never add. */
export function attentionBatch({ send, schedule = setTimeout, cancel = clearTimeout, now = Date.now, windowMs = 120000 }) {
  let timer = null;
  const pending = new Map();
  const flush = () => {
    timer = null;
    const events = [...pending.values()].filter(event => now() - Date.parse(event.at) < 7200000);
    pending.clear();
    if (events.length) send(combinedNotice(events));
  };
  return {
    add(event) {
      if (!shouldNotify(event)) return;
      if (event.state !== 'done' || event.phase === 'owner-digest') {
        pending.delete(event.ref || event.id);
        send(combinedNotice([event]));
        return;
      }
      pending.set(event.ref || event.id, event);
      if (timer === null) timer = schedule(flush, windowMs);
    },
    flush,
    close() { if (timer !== null) cancel(timer); pending.clear(); timer = null; },
  };
}
