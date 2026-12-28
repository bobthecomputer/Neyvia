// A read-only view of the owner's chats. Never rename or change provider state.
import { cardWords, milestoneText } from './nxSummarySignals.js';
import { hideMemoryIds } from './nxMemoryCitations.js';
import { endedLabel } from './nxSummaryMeaning.js';
import { taskAttention } from './nxTaskAttention.js';
import { childChatIds, isNeedsYou } from './nxSidebarModel.js';
import { attentionChat, attentionInbox } from './nxNotificationsModel.js';
import { ERROR_FRESH_MS, OLDER_AFTER_MS } from './nxAgentsOverviewModel.js';
import { liveWork } from './nxLiveWorkModel.js';
import { cutLine, firstSentence, tidyTitle, withoutCardCode } from './nxLineWords.js';
// A card (```neyvia-ui) reads as its own words, even when a length limit cut its JSON (cardWords).
// A heading leads into what follows it, and a list's numbers mean nothing once its lines are joined.
const joined = text => text.replace(/^[ \t]*(?:#{1,6}[ \t]+(.+?)|\*\*([^*\n]+)\*\*)[ \t]*:?[ \t]*$(?=\s*\S)/gm, (_, heading, bold) => { const words = heading || bold; return /[.!?:]$/.test(words) ? words : `${words}:`; })
  .replace(/^[ \t]*(?:\d{1,2}[.)]|[-•*+])[ \t]+/gm, '');
const cleanText = value => joined(cardWords(hideMemoryIds(value)).replace(/```[\s\S]*?```/g, '').replace(/(^|\n)[ \t]*>[ \t]?/g, '$1')).replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/[*_`#]/g, '').replace(/\s+/g, ' ').trim();
// Each render reads every chat's messages back to its last report: clean each text once (2 Nov profile: ~1 s per open).
const cleaned = new Map();
export const plainText = value => clean(value);
const clean = value => {
  const key = String(value || '');
  if (key.length > 16384) return cleanText(key);  // a huge output is cleaned each time, never kept
  let found = cleaned.get(key);
  if (found === undefined) {
    if (cleaned.size >= 2000) cleaned.clear();
    found = cleanText(key);
    cleaned.set(key, found);
  }
  return found;
};
const basename = value => String(value || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop() || '';
export const instructionTitle = title => /^(?:you (?:are|own|make|work|will|have|start|add|continue|review)|(?:first )?read C:[\\/]|your (?:task|job|role|worktree)|L design-coach|<neyvia-memory>)/i.test(title || '');

export function overviewTitle(session) {
  // A task written as "Title: …" names itself; the label word is not part of the name.
  const title = clean(session.title).replace(/^title:\s*/i, '');
  // Many chats carry their whole first message as a title: it becomes a short name (nxLineWords).
  if (!instructionTitle(title)) return tidyTitle(title) || 'Untitled chat';
  const project = session.project_name || session.project || basename(session.project_root) || basename(session.cwd);
  const role = session.role || session.agent_role || basename(session.cwd) || String(session.git_branch || '').replace(/^(?:codex|claude)\//, '');
  return [...new Set([project, role].filter(Boolean))].join(' · ') || 'Agent chat';
}

// Expand only a name that this list shortened. A rename, a project label in place of
// a task instruction, and a hidden context packet must stay that way in the chat bar.
export function fullChatName(session) {
  const name = session.title || 'Chat';
  if (!session.originalTitle || session.originalTitle === name) return name;
  const full = clean(session.originalTitle).replace(/^title:\s*/i, '');
  if (instructionTitle(full) || /<\/?(?:neyvia[-_:]|system[-_]reminder|environment_context)/i.test(full)) return name;
  return tidyTitle(full) === name ? full : name;
}

export function progressSentence(value) {
  // Sequence markers and tool names are not a progress report. Preserve the
  // prose after a heading, or let the caller use an earlier meaningful report.
  const line = withoutCardCode(clean(value).replace(/::[\w-]+\{[^}]*\}?/g, ' ')).replace(/^(?:(?:T\d+|\d+)[.)](?:\s+|$))+/i, '').trim();
  if (/^(?:neyvia\.cl|[\w-]+(?:\.[\w-]+)+)\s*(?:\(.*\))?$/i.test(line)) return '';
  if (!line || /^(?:ran (?:command|\d+ commands)|writing a reply)$/i.test(line) || /^[{[]/.test(line)) return '';
  // What it says in one line: every whole sentence that fits, since the newest is often the second one; else the first.
  // A heading without a sentence is cut at a word, never inside it.
  const whole = cutLine(line, 120);
  return whole.endsWith('…') ? cutLine(firstSentence(line), 240) : whole;
}

// Live tails can expose a shell step before the assistant has reported progress.
// Commands and their arguments belong in the chat, not the overview sentence.
export const isShellActivity = value => /^\s*(?:(?:cd|cat|python\d*|node|npm|npx|git|gh|rg|grep|sed|awk|head|tail|find|ls|dir|mkdir|rm|del|type|Get-Content|Set-Content|pwsh|powershell|cmd|ssh|curl|unset|export|Remove-Item)\s|(?:\$env:)?[A-Z_][\w]*=|&\s|[A-Z]:[\\/]|(?:\/|\.\/)[\w.-]+\/)/i.test(value || '');

export function contextPercent(context) {
  const used = Number(context?.used_tokens ?? context?.tokens), size = Number(context?.window_tokens ?? context?.windowTokens);
  return context?.window_source !== 'unknown' && Number.isFinite(used) && used >= 0 && Number.isFinite(size) && size > 0 ? Math.round(used / size * 100) : null;
}

export function waitingOn(session, progress = '') {
  if (!['working', 'waiting', 'blocked'].includes(session.status)) return '';
  const explicit = session.waiting_on || session.sidebar?.waitingOn;
  if (explicit) return cutLine(clean(typeof explicit === 'object' ? explicit.text || explicit.reason : explicit), 140);
  // Only an explicit present-tense report is a wait. Silence and future plans are not waits.
  const line = progressSentence(progress);
  const match = /^(?:I(?:'m| am) |We(?:'re| are) |Currently )?(?:waiting (?:on|for)|blocked (?:on|by))[:\s]+(.+?)(?:[.!]|$)/i.exec(line);
  if (match) return cutLine(match[1], 140);
  const guard = /\b(?:the )?(memory guard) is holding (?:it|the \w+)/i.exec(line);
  return guard ? guard[1] : '';
}

const validTime = value => typeof value === 'string' && Number.isFinite(Date.parse(value));

export function overviewRunStart(session, run) {
  return [run?.startedAt, session.run?.startedAt, session.startedAt, session.started_at, session.status_since].find(validTime) || null;
}

// Keep progress age separate from run duration and the row's last update.
export function overviewClock(session, activity, run) {
  // The newer of the last progress and the last update, as the sidebar row reads it (activityAt):
  // a screen without this chat loaded says the same.
  const progress = validTime(activity.at), updated = validTime(session.updated_at);
  if (progress) return updated && Date.parse(session.updated_at) > Date.parse(activity.at) ? { kind: 'updated', at: session.updated_at } : { kind: 'progress', at: activity.at };
  const start = overviewRunStart(session, run);
  if (session.status === 'working' && start) return { kind: 'working', at: start };
  return updated ? { kind: 'updated', at: session.updated_at } : null;
}

// Every chat's row asks this several times a render (state, needs-you, the strip, the bell): one answer per row, thread and
// run while it cannot change with the clock (a chat at work can: its last sighting grows old).
const activities = new WeakMap();
export function overviewActivity(session, thread = session.loadedThread, { now = Date.now(), run = thread?.run } = {}) {
  const kept = session && typeof session === 'object' ? activities.get(session) : null;
  if (kept && kept.thread === thread && kept.run === run && !['working', 'thinking', 'running'].includes(session.status)) return kept.value;
  const { value, clocked } = activityNow(session, thread, now, run);
  if (!clocked && session && typeof session === 'object') activities.set(session, { thread, run, value });
  return value;
}
const RUNNING = new Set(['running', 'queued', 'starting']);
/** When the turn it is on began, as a time; 0 when nobody said. For a Neyvia chat whose run is not known here, "since" can
 *  be when it last moved, so its own last message from you goes first. */
function turnBegan(session, run) {
  const own = RUNNING.has(run?.state) && run.startedAt || session.app === 'neyvia' && session.last_user_at;
  return Date.parse(own || session.status_since || session.last_user_at || '') || 0;
}
function activityNow(session, thread, now, run) {
  const live = liveWork(session, run, thread, { now });
  // While it works, only this turn's words are its step: the last answer of the turn before read as what it does now.
  const began = live.active ? turnBegan(session, run) : 0;
  const thisTurn = at => !(Date.parse(at) < began);
  // The list can still say idle for a chat whose last run failed (a native chat's row keeps its adapter status);
  // the run that was read says what happened, so a failed chat never reads "Idle".
  const status = run?.state === 'failed' && session.status !== 'working' ? 'failed' : session.status;
  const latest = (thread?.items || []).findLast(item => thisTurn(item.at) && (item.kind === 'assistant' ? progressSentence(item.data?.text) : milestoneText(item)));
  const reported = thisTurn(session.sidebar?.progress?.at) ? session.sidebar?.progress : null;
  const fromThread = latest && (!progressSentence(reported?.text) || !reported?.at || Date.parse(latest.at) >= Date.parse(reported.at));
  const progress = progressSentence(fromThread ? latest.kind === 'assistant' ? latest.data?.text : milestoneText(latest) : reported?.text);
  const items = thread?.items || [];
  const fallbackState = status === 'working' ? 'Working'
    : status === 'unknown' ? 'Unavailable'
    : status === 'failed' ? 'Stopped with an error'
    : ['done', 'completed'].includes(status) ? endedLabel(fromThread ? latest.kind === 'assistant' ? latest.data?.text : milestoneText(latest) : reported?.text || session.lastMessage)
    : status === 'waiting_approval' ? live.label
    : status === 'waiting_input' ? live.label
    : status === 'waiting' ? 'Waiting'
    : status === 'blocked' ? 'Blocked'
    : ['stopped', 'interrupted', 'cancelled'].includes(status) ? 'Stopped' : 'Idle';
  const attention = taskAttention(session);
  const state = ['working', 'thinking', 'waiting_user', 'error', 'unknown', 'waiting'].includes(live.kind) ? live.label
    : attention && attention.kind !== 'working' ? attention.label : fallbackState;
  const at = progress ? (fromThread ? latest.at : reported?.at) || null : null;
  const lastStep = items.findLast(item => ['assistant', 'user', 'tool', 'notice', 'question', 'approval'].includes(item.kind));
  const lastStepAt = Math.max(Date.parse(lastStep?.at) || 0, Date.parse(session.sidebar?.lastStep?.at) || 0, Date.parse(session.sidebar?.preview?.lastActivity) || 0);
  const earlier = Boolean(progress && at && lastStepAt > Date.parse(at));
  // It posted an update and kept going: say so, so a report is not read as the end (3 Nov).
  const shown = earlier && state === 'Working' ? 'Still working' : state;
  const text = earlier ? `Earlier update: ${progress}` : progress || shown;
  // A past wait is not evidence that a run is still waiting after a newer step.
  const waiting = waitingOn(session, earlier ? '' : progress);
  const percent = contextPercent(thread?.context || session.sidebar?.context || session.context);
  const needs = live.kind === 'waiting_user' || live.kind === 'error';
  return { clocked: live.active, value: { text, state: shown, at, progressReported: Boolean(progress), waiting, percent, needs, tone: live.tone } };
}

/** The order rows keep: a known row stays where it is, a new one comes in by its date. Only a chat newer than every known
 *  row goes on top: older pages of a long list arrive last, and used to land above today's chats. */
export function stableIds(sessions, previous = []) {
  const ids = new Set(Object.keys(sessions));
  const known = previous.filter(id => ids.delete(id));
  if (!ids.size) return known;
  const born = id => String(sessions[id].created_at || sessions[id].updated_at || '');
  const added = [...ids].sort((a, b) => born(b).localeCompare(born(a)) || b.localeCompare(a));
  const order = [];
  let next = 0;
  for (const id of known) {
    const date = born(id);
    while (next < added.length && (!date || !born(added[next]) || born(added[next]) > date)) order.push(added[next++]);
    order.push(id);
  }
  return [...order, ...added.slice(next)];
}

/** Whether one chat asks for the person: 'now' (a question or approval from the last day, or an error from the last two
 *  hours that you have not looked at), 'older' (an unanswered question from before that), else ''. Home, Activity, the bell and the sidebar's Needs
 *  you group all decide with this, so a chat is never counted in one place and missing in another. */
export function chatAsks(row, now = Date.now()) {
  const since = value => { const at = Date.parse(value || ''); return Number.isFinite(at) ? now - at : 0; };
  if (isNeedsYou(row, now)) {
    const pending = taskAttention(row)?.moment;
    return since(pending?.at || pending?.createdAt || row.updated_at) >= OLDER_AFTER_MS ? 'older' : 'now';
  }
  // An error asks for a look: once you had it, the row keeps "Failed" and the count lets go.
  return row.unread !== false && liveWork(row, row.run, row.loadedThread, { now }).kind === 'error' && since(row.updated_at) < ERROR_FRESH_MS ? 'now' : '';
}

/** What a chat asked in plain words as it ended its turn, while that still stands: from the last day, and nobody wrote
 *  since. It is no request, so it never counts as Needs you; its row says it, or the question is lost under Done. */
export function openQuestion(row, now = Date.now()) {
  const asked = row?.asked;
  if (!asked || row.attention?.relevant || !['idle', 'done', 'completed'].includes(row.status) || now - asked.at >= OLDER_AFTER_MS) return '';
  // The notice is written a moment after the turn ends.
  const later = Math.max(Date.parse(row.last_user_at || '') || 0, Date.parse(row.status_since || '') || 0);
  return later > asked.at + 5000 ? '' : cutLine(clean(asked.text), 220);
}

// The one count of who needs you and what is working, for every screen. A durable answer wins
// over an old transcript question; an old unanswered request stays reachable,
// but is not a new request for today. This never resolves or edits the source.
export function homeOverview(rows, events = [], now = Date.now()) {
  const children = childChatIds(rows);
  const eligible = rows.filter(row => !row.archived && row.origin !== 'neyvia-harness' && !row.sidebar?.check);
  const visible = eligible.filter(row => !children.has(row.id));
  const byId = new Map(eligible.map(row => [row.id, row]));
  const covered = new Set(events.filter(event => event.requestId || event.ref?.startsWith('approval:')).map(attentionChat));
  const needs = [], olderRequests = [], represented = new Set();
  const old = value => { const at = Date.parse(value); return Number.isFinite(at) && now - at >= OLDER_AFTER_MS; };
  const request = item => (old(item.at) ? olderRequests : needs).push(item);
  for (const event of attentionInbox(events).current) {
    const chatId = attentionChat(event), row = byId.get(chatId);
    if (chatId && rows.some(candidate => candidate.id === chatId) && !row) continue;
    represented.add(chatId);
    request({ id: `request:${event.requestId || event.ref || event.id}`, row, event, at: event.at });
  }
  for (const row of eligible) {
    if (represented.has(row.id)) continue;
    const asks = chatAsks(row, now);
    if (!asks) continue;
    const error = !isNeedsYou(row, now);
    if (!error && covered.has(row.id)) continue;
    const pending = error ? null : taskAttention(row)?.moment;
    (asks === 'older' ? olderRequests : needs).push({ id: `chat:${row.id}`, row, error, at: pending?.at || pending?.createdAt || row.updated_at });
  }
  const newest = (a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0);
  needs.sort(newest); olderRequests.sort(newest);
  const olderIds = new Set(olderRequests.map(item => item.row?.id).filter(Boolean));
  const needsIds = new Set(needs.map(item => item.row?.id).filter(Boolean));
  // The chat you wrote in last is the one you most likely want. That order also holds still while the chats work.
  const yours = row => Date.parse(row.last_user_at || row.created_at || '') || 0;
  const working = visible.filter(row => !needsIds.has(row.id) && !olderIds.has(row.id) && ['working', 'waiting', 'blocked'].includes(row.status)).sort((a, b) => yours(b) - yours(a));
  const waiting = working.filter(row => overviewActivity(row).waiting || ['waiting', 'blocked'].includes(row.status));
  const done = visible.filter(row => !needsIds.has(row.id) && !olderIds.has(row.id) && ['done', 'completed'].includes(row.status) && new Date(row.updated_at).toDateString() === new Date(now).toDateString());
  const shown = new Set([...needsIds, ...olderIds, ...working.map(row => row.id), ...done.map(row => row.id)]);
  return { visible, needs, working, waiting, done, olderRequests,
    other: visible.filter(row => !shown.has(row.id)),
    counts: { needs: needs.length, working: working.length, waiting: waiting.length, older: olderRequests.length } };
}

const ENDED = new Set(['idle', 'done', 'completed', 'stopped', 'interrupted', 'cancelled', 'failed']);
/** A chat whose last turn broke off, whenever that was: the Errors filter, the mark on its row and the words beside it. */
export const chatFailed = (row, now = Date.now()) => row?.status === 'failed' || liveWork(row, row?.run, row?.loadedThread, { now }).kind === 'error';
const endedAt = row => Date.parse(row.last_assistant_at || row.updated_at || '') || 0;
/** The chats worth going back to: the ones you wrote in that ended last, each name once (a job repeated six times is one
 *  place to go back to). One that ended on a question for you comes first; chats nobody ever wrote in, only reported by a
 *  program, come last. */
export function pickUpAgain(view, now = Date.now()) {
  const asking = new Set([...view.needs, ...view.olderRequests].map(item => item.row?.id)), names = new Set();
  return view.visible.filter(row => ENDED.has(row.status) && !asking.has(row.id))
    .map(row => ({ row, yours: openQuestion(row, now) ? 2 : Number(Boolean(row.last_user_at)), at: endedAt(row) })).sort((a, b) => b.yours - a.yours || b.at - a.at).map(item => item.row)
    .filter(row => !names.has(row.title) && names.add(row.title));
}

/** What a request asks, in one line. */
export function askWords(item) {
  const said = item.event ? item.event.body || item.event.detail || item.event.message : item.error ? '' : item.row?.attention?.text || taskAttention(item.row || {})?.moment?.text;
  return cutLine(clean(said), 220);
}

/** How things stand, as one sentence: who needs you, then what is working. `lead` is the part that matters. */
export function standingWords(view) {
  const { needs, working } = view.counts, unread = view.visible.filter(row => row.sidebar?.readError).length;
  const chats = (count, one, many) => `${count} ${count === 1 ? `chat ${one}` : `chats ${many}`}`;
  if (needs) return { lead: `${needs} ${needs === 1 ? 'needs' : 'need'} you`, rest: working ? `${chats(working, 'is', 'are')} working` : '', needs: true };
  if (unread) return { lead: `${chats(unread, 'could not be read', 'could not be read')}`, rest: working ? `${working} ${working === 1 ? 'is' : 'are'} working` : '' };
  return working ? { lead: 'No requests waiting', rest: `${chats(working, 'is', 'are')} working` } : { lead: 'No chats are running', rest: '' };
}

// Use the actual observation clock, not when a browser cache was saved. A
// refresh is announced only while one is in flight, and failure keeps its age.
export function homeFreshness(list, { at, busy = false, error = '', now = Date.now() } = {}) {
  const observed = Date.parse(at || '');
  const cached = Number(list.cachedAt) || Date.parse(list.cachedAt || '');
  // A successful fresh list can retain cachedAt during progressive loading.
  // That stamp describes the saved browser copy, never the current rows.
  const saved = ['cached', 'loading'].includes(list.status);
  const stamp = Number.isFinite(observed) ? observed : saved && Number.isFinite(cached) && cached > 0 ? cached : null;
  const age = stamp == null ? '' : now - stamp < 60000 ? 'just now' : now - stamp < 3600000 ? `${Math.floor((now - stamp) / 60000)}m ago` : now - stamp < 86400000 ? `${Math.floor((now - stamp) / 3600000)}h ago` : `${Math.floor((now - stamp) / 86400000)}d ago`;
  const failed = error || list.status === 'error';
  const refreshing = busy || ['loading', 'refreshing'].includes(list.status);
  const label = age ? `${observed === stamp ? 'Checked' : 'Saved view from'} ${age}` : list.status === 'ready' ? 'Up to date' : '';
  return [label, failed ? 'Could not refresh' : refreshing ? 'Refreshing' : list.status === 'cached' ? 'Checking for changes' : ''].filter(Boolean).join(' · ');
}
