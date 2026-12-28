// What Activity lists: who needs you, what is working, what ended since you last looked, then day by day. "Needs you"
// and "Working" are Home's and the sidebar's own lists (homeOverview), so no two numbers can disagree.
import { foldWork } from './nxWorkModel.js';
import { chatFailed, openQuestion } from './nxOverviewPresentation.js';
import { plainLine } from './nxLineWords.js';
import { dayWords } from './nxWhen.js';

const LIVE = new Set(['working', 'waiting', 'asking']);
const LOOK_BACK_MS = 7 * 86400000;
// A sentence that leans on the one before it ("Those limits do not make the evidence useless.") says nothing on its own.
const LEANS = /^(?:those|these|that|this|it|they|them|he|she|such|both|either|neither|hence|thus|therefore|however|moreover|otherwise|instead|still)\b/i, LOST = /^(?:those|these|that|they|such|both|either|neither|hence|thus|therefore|however|moreover|otherwise|instead)\b/i;

/** What a chat's last turn left, as one sentence: the question it ended on, which only the person can answer, else its own
 *  plain summary, without the parts that say nothing. `story`: the
 *  chat's one-line account of the whole job, when the turn itself left nothing readable. */
export function leftWords(turn, { said = '', story = '' } = {}) {
  const question = turn?.outcome === 'needs_you' && plainLine(turn.question);
  if (question) return question;
  const lines = [said, ...(turn?.lines || []).map(line => line?.text ?? line), turn?.text, story].map(text => plainLine(text)).filter(Boolean);
  return lines.find(line => !LEANS.test(line)) || lines.find(line => !LOST.test(line)) || '';
}

const wordsOf = entry => `${entry.row.title} ${entry.row.project || ''} ${entry.row.cwd || ''} ${entry.line()}`.toLowerCase();

/**
 * The page as sections of entries, each section in the order it is read.
 * `rows`: recentRows() (every chat, newest first). `chats`: the sidebar's rows by id. `view`: homeOverview().
 * `filter`: "all" | "needs" | "working" | "errors". `find`: what the person typed. `found`: chats the PC found in their
 * messages, id to the words it matched. `hidden`: chats the list leaves out (helpers, checks). `since`: when this device last looked at Activity.
 * An entry is { id, row, node, line(), at, more } (more: the other chats of one job, or of one name on one day), or
 * { id, request } for a request that belongs to no chat. line() is worked out when it is read: a thousand chats, fourteen shown.
 */
export function activitySections({ rows, chats, view, hidden = new Set(), filter = 'all', find = '', found = new Map(), since = 0, now = Date.now() }) {
  const asks = new Map([...view.needs, ...view.olderRequests].filter(item => item.row).map(item => [item.row.id, item]));
  const needs = new Set(view.needs.map(item => item.row?.id).filter(Boolean)), working = new Set(view.working.map(row => row.id));
  const entry = node => {
    const row = chats.get(node.sessionId) || { id: node.sessionId || node.id, title: node.title, app: node.app, project: node.project, status: node.state, updated_at: node.lastActivityAt };
    let line;
    return { id: node.id, row, node, at: node.lastAt, line: () => line ??= openQuestion(row, now) || leftWords(node.turnSummary, { story: node.storySummary?.sentences?.[0]?.text }), more: [] };
  };
  const words = find.trim().toLowerCase();
  const wanted = item => (!words || wordsOf(item).includes(words) || found.has(item.row.id))
    && (filter === 'all' || filter === 'working' || (filter === 'needs' ? asks.has(item.row.id) : item.node.sessionId ? chatFailed(item.row, now) : item.node.state === 'failed'));
  const sections = { needs: [], working: [], own: [], older: [] }, ended = [];
  // A job nobody can open and that never reported a state says nothing in a list; "Who works with whom" still has it.
  for (const item of foldWork(rows.filter(node => node.sessionId || node.state !== 'unknown'))) {
    const members = (item.kind === 'work' ? [item.lead, ...item.helpers] : [item.row]).map(entry).filter(wanted);
    if (!members.length) continue;
    const place = one => needs.has(one.row.id) ? 'needs' : working.has(one.row.id) ? 'working' : asks.has(one.row.id) ? 'older' : LIVE.has(one.node.state) && (hidden.has(one.row.id) || !chats.has(one.row.id)) ? 'own' : '';
    const groups = ['needs', 'working', 'own', 'older', ''];
    const group = groups[Math.min(...members.map(one => groups.indexOf(place(one))))];
    const at = members.findIndex(one => place(one) === group), lead = { ...members[at], more: members.filter((_, index) => index !== at), job: item.kind === 'work' };
    // Runs the chat list does not carry (a helper's chat, a check, a timer) show under Working when asked for, and by
    // search; they are not news.
    if (group === 'own' ? filter === 'working' : group && !(group === 'older' && filter !== 'needs')) sections[group].push(lead);
    else if (filter !== 'working' && (words || !group && !hidden.has(lead.row.id))) ended.push(lead);
  }
  const order = new Map(view.working.map((row, index) => [row.id, index])), asked = new Map(view.needs.map((item, index) => [item.row?.id, index]));
  sections.working.sort((a, b) => order.get(a.row.id) - order.get(b.row.id));
  sections.needs.sort((a, b) => asked.get(a.row.id) - asked.get(b.row.id));
  const listed = new Set(rows.map(node => node.sessionId));
  const requests = !words && ['all', 'needs'].includes(filter) ? view.needs.filter(item => !listed.has(item.row?.id)).map(item => ({ id: item.id, request: item, row: item.row })) : [];
  const out = [
    { id: 'needs', title: 'Needs you', entries: [...sections.needs, ...requests] }, { id: 'working', title: 'Working', entries: sections.working },
    { id: 'own', title: 'In the background', entries: sections.own }, { id: 'older', title: 'Asked earlier', entries: sections.older },
  ];
  const floor = Math.max(since, now - LOOK_BACK_MS), days = new Map();
  for (const item of ended.sort((a, b) => b.at - a.at)) {
    const fresh = since && !words && filter === 'all' && item.at > floor;
    const title = fresh ? 'Since you last looked' : dayWords(item.at, now);
    if (!days.has(title)) days.set(title, { id: fresh ? 'fresh' : `day:${title}`, title, entries: [], names: new Map() });
    const day = days.get(title), twin = !item.job && item.node.sessionId && day.names.get(item.row.title);
    // The same job sent off six times in a day is one line, not six.
    if (twin && !words) twin.more.push(item);
    else { day.entries.push(item); if (!item.job) day.names.set(item.row.title, item); }
  }
  return [...out, ...days.values()].filter(section => section.entries.length);
}

/** The first `limit` ended rows; what needs you and what is working is always whole. */
export function firstRows(sections, limit) {
  let left = limit, kept = 0;
  const shown = [];
  for (const section of sections) {
    if (!section.id.startsWith('day:') && section.id !== 'fresh') { shown.push(section); continue; }
    if (left <= 0) { kept += section.entries.length; continue; }
    shown.push({ ...section, entries: section.entries.slice(0, left) });
    kept += Math.max(0, section.entries.length - left);
    left -= section.entries.length;
  }
  return { shown, rest: kept };
}
