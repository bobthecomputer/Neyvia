import { useMemo } from 'react';
import { useNx } from './nxStore.js';
import { withOverrides, useOs } from './nxOsStore.js';
import { useObserved } from './nxSidebarObserve.js';
import { useNotifications } from './nxNotifications.js';
import { closingQuestions } from './nxNotificationsModel.js';
import { knownProjectFor, knownRoots, basename } from './nxSidebarModel.js';
import { overviewTitle } from './nxOverviewPresentation.js';

// The chat list and the agents overview are two readings of one chat, taken at different moments. The later one is its
// state everywhere, so a chat never sits under one heading while its own line says another.
const ENDED = new Set(['idle', 'done', 'completed']);
export const laterIsWorking = (row, node) => Boolean(node?.state === 'working' && ENDED.has(row.status) && Date.parse(node.lastActivityAt) > Date.parse(row.updated_at));

export const sidebarHidden = row => row.origin === 'neyvia-harness' || Boolean(row.sidebar?.check);

// The sidebar, the shell, the bell and Home all read these rows in the same paint. They share one reading, and a row is
// rebuilt only when something it is made from changed: a reply streaming into one chat, or an old chat being read in the
// background, no longer makes every chat's row (and everything sorted from them) new.
let last = { sources: [], all: [], shown: [] };
let made = new Map();

function readRows(sources) {
  if (last.sources.length && sources.every((value, index) => value === last.sources[index])) return last;
  const [order, sessions, runs, threads, overrides, projects, created, observed, folders, errors, live, events] = sources;
  const questions = closingQuestions(events);
  const rows = [...new Set([...order, ...Object.keys(sessions)])].map(id => sessions[id]).filter(Boolean);
  for (const row of Object.values(created)) if (!sessions[row.id]) rows.unshift(row);
  const known = { ...projects, ...folders };
  // Repositories the PC already traced for other chats place a chat it hasn't traced yet (src/x -> its repo).
  const roots = { ...known };
  for (const row of rows) if (row.project_root && !roots[row.project_root]) roots[row.project_root] = { name: row.project_name || basename(row.project_root), path: row.project_root };
  const prepared = knownRoots(roots);
  const place = prepared.map(({ root }) => root).join("|");
  const next = new Map();
  const all = rows.map((session, overviewIndex) => {
    const working = !runs[session.id] && laterIsWorking(session, live[session.id]);
    const inputs = [session, working, runs[session.id], overrides[session.id], observed[session.id]?.sidebar, errors[session.id], threads[session.id], overviewIndex, place, projects, folders, questions.get(session.id)?.text, questions.get(session.id)?.at];
    const kept = made.get(session.id);
    if (kept && kept.inputs.every((value, index) => value === inputs[index])) { next.set(session.id, kept); return kept.row; }
    const row = withOverrides(knownProjectFor(session, prepared) || session, overrides, known);
    const observation = observed[session.id]?.sidebar;
    const sidebar = errors[session.id] ? { ...observation, readError: true, readErrorReason: errors[session.id] } : observation;
    const value = { ...row, run: runs[session.id], loadedThread: threads[session.id], originalTitle: row.title, asked: questions.get(session.id), ...(working ? { status: 'working' } : {}), title: overrides[session.id]?.title || overviewTitle(row), overviewIndex, ...(sidebar ? { sidebar } : {}) };
    next.set(session.id, { inputs, row: value });
    return value;
  });
  made = next;
  // Nothing a row shows changed: keep the lists themselves, so nobody sorts them again.
  if (all.length === last.all.length && all.every((row, index) => row === last.all[index])) return last = { ...last, sources };
  return last = { sources, all, shown: all.filter(row => !sidebarHidden(row)) };
}

export function useSidebarRows({ includeHidden = false } = {}) {
  const order = useNx(state => state.order);
  const sessions = useNx(state => state.sessions);
  const threads = useNx(state => state.listThreads);
  const runs = useNx(state => state.runs);
  const overrides = useOs(state => state.overrides);
  const projects = useOs(state => state.projects);
  const created = useOs(state => state.created);
  const observed = useObserved(state => state.byId);
  const folders = useObserved(state => state.folders);
  const errors = useObserved(state => state.errors);
  const live = useObserved(state => state.liveById);
  const { events } = useNotifications();
  const read = useMemo(() => readRows([order, sessions, runs, threads, overrides, projects, created, observed, folders, errors, live, events]),
    [order, sessions, runs, threads, overrides, projects, created, observed, folders, errors, live, events]);
  return includeHidden ? read.all : read.shown;
}
