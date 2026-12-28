import { Bell } from 'lucide-react';
import { AgentRow } from './NxAgentRow.jsx';
import { Fold, Row, Section } from './NxPage.jsx';
import { Duplicate } from './NxWorkParts.jsx';
import { ProviderMark } from './ProviderMark.jsx';
import { markForHarness } from './nxMissionsModel.js';
import { askWords, isShellActivity } from './nxOverviewPresentation.js';
import { applyUiAction } from './nxOsStore.js';
import { openAttention } from './nxNotifications.js';
import { Icon, StatusDot } from './nxPrimitives.jsx';
import { when } from './nxWhen.js';

const openTarget = ({ kind, target = '' }) => kind === 'app' ? applyUiAction('app.open', { app: target }) : applyUiAction('pane.show', { kind, target, placement: 'full' });
const ownStep = node => isShellActivity(node.activity) || /^Activity unavailable:/i.test(node.activity || '') ? '' : node.activity || '';

/** A timer, a goal run or a queued job: no chat of its own, so its name, what kind of thing it is and how it stands. */
function OwnRow({ entry, now }) {
  const { node } = entry;
  return <Row title={node.title} where={node.sourceName} line={ownStep(node) || entry.line()} mark={<ProviderMark id={markForHarness(node.app === 'you' ? 'neyvia' : node.app)} size={18} />}
    tone={node.state === 'failed' ? 'error' : ''} meta={<>{node.state === 'failed' ? <StatusDot tone="red" /> : null}{[node.state === 'failed' ? 'Stopped with an error' : '', when(node.lastAt, now)].filter(Boolean).join(', ')}</>}
    onOpen={node.openTarget ? () => openTarget(node.openTarget) : undefined} />;
}

/** The sections of Activity, one line a chat. `chosen` is the chat whose steps are open. */
export function NxActivityList({ sections, duplicates = [], titles, found, asks, chosen, now, ready, onChoose }) {
  const draw = (entry, group) => {
    const { row, node, request } = entry;
    if (request) return <Row key={entry.id} data-home-request={entry.id} mark={<Icon as={Bell} size={18} />} title={request.event?.title || row?.title || 'A request needs your answer'} line={askWords(request)}
      tone="needs" meta={when(request.at, now)} onOpen={() => openAttention(request.event)} />;
    if (!node.sessionId) return <OwnRow key={entry.id} entry={entry} now={now} />;
    const ask = asks.get(row.id), more = entry.more || [];
    const doubles = duplicates.filter(one => one.ids.includes(node.id));
    return <AgentRow key={entry.id} row={row} source={node} ready={ready} now={now} group={group} at={['needs', 'working'].includes(group) ? ask?.at : entry.at} current={chosen === row.id}
      line={found.get(row.id) || ask && askWords(ask) || (group === 'working' ? '' : entry.line())} onOpenChat={onChoose} data-running-row={node.id} data-state={node.state} data-work-group={entry.job && more.length ? node.workId : undefined}>
      {doubles.map(one => <Duplicate key={one.ids.join('|')} entry={one} titles={titles} />)}
      {more.length ? <Fold className="nx-act-more" label={entry.job ? `${more.length} more ${more.length === 1 ? 'chat' : 'chats'} on this job` : `${more.length} more with this name`}>
        <div>{more.map(one => draw({ ...one, more: [] }, ''))}</div></Fold> : null}
    </AgentRow>;
  };
  return sections.map(section => <Section key={section.id} title={section.title} data-home-group={section.id} data-nx-tour={section.id === 'fresh' ? 'morning' : undefined}>
    {section.entries.map(entry => draw(entry, section.id))}
  </Section>);
}
