import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, ChevronLeft, Play, Reply, Rows3, Square, X } from 'lucide-react';
import { callNx } from './nxApi.js';
import { NxAgentPlan } from './NxAgentPlan.jsx';
import { DisclosureIcon } from './NxDisclosure.jsx';
import { ErrorNotice } from './NxErrorNotice.jsx';
import { MarkedLines, readableLines } from './NxMarkedLines.jsx';
import { Menu } from './NxPage.jsx';
import { Moment, openStory } from './NxStory.jsx';
import { StorySummary } from './NxStorySummary.jsx';
import { SubAgents, WorkLines } from './NxWorkParts.jsx';
import { useRunView, refreshRunView } from './nxRunViewApi.js';
import { rememberTaskHistory } from './nxSidebarObserve.js';
import { addedMoments, historyDisconnected, historySummary } from './nxTaskHistoryModel.js';
import { askWords, plainText } from './nxOverviewPresentation.js';
import { rowIdentity } from './nxRowRecognition.js';
import { cutLine, plainLine } from './nxLineWords.js';
import { clockWords, dayWords, exactWords, when } from './nxWhen.js';
import { os } from './nxOsStore.js';
import { Button, CloseButton, IconButton, Spinner, local } from './nxPrimitives.jsx';
import { PaneLoading } from "./NxPaneLoading.jsx";

// What one chat did, newest step first, beside the list it was chosen from. Job: see in a few seconds where a chat got
// to, then open it or go to the next one.

const PAGE = 20;
const KIND = { user: 'You', question: 'Asked you', media: 'Images and clips' };
// An answer without steps is a failed read: what is already on screen stays.
const story = async (id, body, signal) => {
  const page = await callNx('connected_session_story_command', { id, ...body }, { signal });
  if (!Array.isArray(page?.moments)) throw new Error('The steps could not be read.');
  return page;
};

/** The steps, read newest page first. The chat's run view already carries the last few, so they are there at once. */
function useSteps(row, view, disconnected) {
  const [steps, setSteps] = useState({ from: 0, rows: [], count: 0 });
  const [facts, setFacts] = useState(null), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const version = view?.story?.version, known = view?.story?.moments || [], count = view?.story?.count ?? known.length;
  useEffect(() => {
    if (!version || disconnected) return undefined;
    const abort = new AbortController();
    setBusy(true); setError('');
    story(row.id, { latest: true, taskHistory: true }, abort.signal).then(page => {
      if (abort.signal.aborted) return;
      rememberTaskHistory(row.id, page.taskHistory); setFacts(page.taskHistory || null); setBusy(false);
      // Older steps already on screen stay; the newest page replaces its own part of the list.
      setSteps(old => old.rows.length && page.offset >= old.from && page.offset <= old.from + old.rows.length
        ? { from: old.from, rows: [...old.rows.slice(0, page.offset - old.from), ...page.moments], count: page.count } : { from: page.offset, rows: page.moments, count: page.count });
    }).catch(failure => { if (!abort.signal.aborted) { setBusy(false); setError(failure.message || 'The steps could not be read.'); } });
    return () => abort.abort();
  }, [row.id, version, disconnected]);
  const earlier = async () => {
    const offset = Math.max(0, shown.from - PAGE);
    setBusy(true); setError('');
    try { const page = await story(row.id, { offset, limit: Math.max(1, shown.from - offset) }); setSteps({ from: page.offset, rows: [...page.moments.slice(0, shown.from - page.offset), ...shown.rows], count: page.count }); }
    catch (failure) { setError(failure.message || 'The earlier steps could not be read.'); }
    finally { setBusy(false); }
  };
  const shown = steps.rows.length ? steps : { from: Math.max(0, count - known.length), rows: known, count };
  return { ...shown, facts, busy, error, earlier };
}

/** Steps since this device last had this chat open. Looking is reviewing: there is nothing to press. */
function useNewSteps(row, last, version) {
  const key = `task.reviewed.${row.id}`;
  const [before] = useState(() => local.get(key, null));
  const [added, setAdded] = useState(null);
  useEffect(() => {
    if (!before?.momentId || !version) return undefined;
    const abort = new AbortController();
    story(row.id, { anchorId: before.momentId, limit: 1 }, abort.signal).then(page => { if (!abort.signal.aborted) setAdded(addedMoments(page, before)); }, () => {});
    return () => abort.abort();
  }, [row.id, before, version]);
  useEffect(() => {
    if (!last) return undefined;
    const timer = setTimeout(() => { if (!document.hidden) local.set(key, { momentId: last, at: new Date().toISOString() }); }, 2000);
    return () => clearTimeout(timer);
  }, [key, last]);
  return { added, at: before?.at };
}

function Step({ step, sessionId, dates, now, focus }) {
  const [open, setOpen] = useState(false);
  const line = useRef(null);
  useEffect(() => { if (focus) { setOpen(true); line.current?.scrollIntoView({ block: 'center' }); line.current?.focus({ preventScroll: true }); } }, [focus]);
  const word = KIND[step.kind] || (step.status ? { failed: 'Failed', passed: 'Passed', running: 'Running' }[step.status] : '') || '';
  // Your own words are shown as you wrote them; only an agent's line can be a cut-off piece of a sentence.
  const text = (step.kind === 'user' ? cutLine(plainText(step.text), 300) : plainLine(plainText(step.text), 300)) || step.title;
  return <li className={`nx-act-step is-${step.kind}${step.status ? ` is-${step.status}` : ''}`}>
    <button ref={line} type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      <time dateTime={step.at || undefined} title={exactWords(step.at)}>{dates && dayWords(step.at, now) !== 'Today' ? when(step.at, now) : clockWords(step.at)}</time>
      <span>{word ? <b>{word}</b> : null}{text}</span><DisclosureIcon open={open} direction="down" />
    </button>
    {open ? <Moment moment={step} sessionId={sessionId} /> : null}
  </li>;
}

export function NxActivityPanel({ row, node, ask, brief, narrow, phone, now, onClose, onOpenChat, onAction }) {
  const hasSteps = row.id.startsWith('external:');
  const { view, error } = useRunView(hasSteps ? row.id : '', { working: row.status === 'working' });
  const disconnected = historyDisconnected(error);
  const steps = useSteps(row, hasSteps ? view : null, disconnected);
  const fresh = useNewSteps(row, steps.rows.at(-1)?.id, view?.story?.version);
  const [jump, setJump] = useState('');
  const identity = rowIdentity(row), live = ['working', 'waiting', 'blocked'].includes(row.status);
  const standing = steps.facts ? historySummary(row, steps.facts, view?.working) : null;
  const decision = node?.decidedAlone, question = ask ? askWords(ask) : '';
  const narrative = view?.story?.account?.narrative;
  const report = readableLines(node?.turnSummary?.lines).map(line => ({ ...line, text: plainLine(line.text) })).filter(line => line.text);
  const proof = (brief?.proof || []).filter(link => link.href && !/^open the chat$/i.test(link.label) && !/^(?:not )?checked\b/i.test(link.label));
  const newest = [...steps.rows].reverse(), dates = newest.length > 1 && new Date(newest[0].at).toDateString() !== new Date(newest.at(-1).at).toDateString();
  const stuckAt = standing?.moment && !question ? standing : null;
  const jumpTo = moment => { const found = newest.find(step => step.id === moment.id); if (found) setJump(found.id); else openStory(row.id, moment.id); };
  const actions = node?.actions || {};
  return <section className="nx-act-panel" aria-label={`Steps of ${row.title}`} data-activity-chat={row.id}>
    <header>
      {narrow ? <IconButton icon={ChevronLeft} label="Back to Activity" onClick={onClose} /> : null}
      <div><h2 title={row.title}>{row.title}</h2><p>{identity.provider}{identity.project && identity.project !== 'No project' ? ` in ${identity.project}` : ''}{live ? '' : `, ${when(row.updated_at, now)}`}</p></div>
      <Button variant="primary" size="sm" icon={ArrowUpRight} data-nx-tour="open-result" onClick={() => onOpenChat(row.id)}>Open chat</Button>
      <Menu label={`More for ${row.title}`} data-nx-tour={actions.stop ? 'open-working' : undefined} items={[
        actions.message && { id: 'reply', label: 'Reply', icon: Reply, onSelect: () => onAction('message', node) },
        hasSteps && { id: 'play', label: 'Play it back', icon: Play, onSelect: () => openStory(row.id) },
        hasSteps && { id: 'board', label: "Who's on it", icon: Rows3, hint: 'Its helpers, files, pictures and checks', onSelect: () => os.showPane('runboard', row.id) },
        ...proof.map(link => ({ id: link.label, label: link.label, icon: ArrowUpRight, onSelect: () => window.open(link.href, '_blank', 'noreferrer') })),
        '-', actions.stop ? { id: 'stop', label: 'Stop', icon: Square, danger: true, onSelect: () => onAction('stop', node) }
          : actions.remove && { id: 'remove', label: 'Remove from this list', icon: X, hint: 'Nothing is deleted. It comes back if it does something new.', onSelect: () => onAction('remove', node) },
      ]} />
      {narrow ? null : <CloseButton label="Close the steps" onClick={onClose} />}
    </header>
    <div className="nx-act-panel-body nx-scroll" tabIndex={-1}>
      {disconnected ? <p role="alert" className="nx-page-hint">Updates paused. <ErrorNotice error={error} /> <button type="button" className="nx-link" onClick={() => refreshRunView(row.id)}>Try again</button></p> : null}
      {question ? <p className="nx-act-ask">{question}</p> : null}
      {stuckAt ? <p className="nx-act-ask" data-kind="blocked">{stuckAt.label}: {plainLine(stuckAt.moment.text) || stuckAt.moment.title} <button type="button" className="nx-link" onClick={() => jumpTo(stuckAt.moment)}>Show the step</button></p> : null}
      {live && node ? <WorkLines row={node} /> : null}
      {node?.stallLine ? <p className="nx-act-stall">{node.stallLine}.</p> : null}
      {decision ? <p>{decision.held ? <>It holds this for you: <strong>{decision.question}</strong></> : <>You were away when it asked “{decision.question}”. It chose <strong>{decision.choice}</strong>.</>}{decision.why ? ` ${decision.why}` : ''}</p> : null}
      {narrative?.recap || narrative?.sentences?.length ? <StorySummary narrative={narrative} quietUpdate needs={question ? [] : view.story.account.needsYou || []} onSource={id => jumpTo({ id })} onRefresh={() => refreshRunView(row.id)} />
        : !hasSteps && report.length ? <MarkedLines lines={report} /> : null}
      {brief?.why ? <p className="nx-page-hint">{brief.why}</p> : null}
      {node ? <><SubAgents helpers={node.helpers || []} /><NxAgentPlan row={{ ...node, helpers: [] }} /></> : null}
      {!hasSteps ? report.length ? null : <p className="nx-page-hint">This chat keeps no list of steps. Open it to read what happened.</p>
        : newest.length ? <ol className="nx-act-steps" aria-label="Steps, newest first">
          {newest.map((step, index) => [
            fresh.added > 0 && index === fresh.added ? <li key="seen" className="nx-act-seen">You saw the rest {when(fresh.at, now)}</li> : null,
            <Step key={step.id} step={step} sessionId={row.id} dates={dates} now={now} focus={jump === step.id} />,
          ])}
        </ol> : disconnected ? null : view && !steps.busy ? <p className="nx-page-hint">Nothing has happened in this chat yet.</p> : <PaneLoading what="the steps" shape="rows" compact />}
      {steps.error && !disconnected ? <p className="nx-page-hint">The earlier steps could not be read. <button type="button" className="nx-link" onClick={() => refreshRunView(row.id)}>Try again</button></p>
        : steps.from > 0 ? <Button className="nx-act-earlier" disabled={steps.busy} onClick={steps.earlier}>{steps.busy ? <Spinner size={14} /> : null}{Math.min(PAGE, steps.from)} earlier steps</Button> : null}
      {view?.story?.complete === false && steps.from === 0 && newest.length ? <p className="nx-page-hint" role="status">Reading its older steps…</p> : null}
    </div>
  </section>;
}
