import { Suspense, useLayoutEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import { connectionSnapshot, subscribeConnection } from './nxServiceFetch.js';
import { Bell, SquarePen } from 'lucide-react';
import { Icon, useTick } from './nxPrimitives.jsx';
import { loadList, useNx } from './nxStore.js';
import { askWords, pickUpAgain } from './nxOverviewPresentation.js';
import { useAgentsOverview } from './nxAgentsOverviewApi.js';
import { OverviewVerdict } from './NxOverviewVerdict.jsx';
import { Page, Row, Section } from './NxPage.jsx';
import { useGuest } from "./NxOwnerOnly.jsx";
import { AgentRow } from './NxAgentRow.jsx';
import { useRowTravel } from './nxRowTravel.js';
import { useRowKeys } from './nxRowKeys.js';
import { lazyScreen } from './nxLazyScreen.jsx';
import { os, useOs } from './nxOsStore.js';
import { openAttention } from './nxNotifications.js';
import { useNeedsYou } from './nxNeedsYou.js';
import { leftWords } from './nxActivityModel.js';
import { when } from './nxWhen.js';
import './nxHomeOverview.css';
import { PaneLoading } from "./NxPaneLoading.jsx";

// Home's one job: who waits for you or what is running, opened with one press, or the next thing started.
// A sentence, the message box, one short list. Everything that happened before is in Activity.

const NxHomeWidgets = lazyScreen(() => import('./NxHomeWidgets.jsx'), 'NxHomeWidgets');
const OWN_WIDGETS = new Set(['nightshift', 'usage', 'projects']); // what the rows don't already show
// Nothing has run yet: three real first jobs. One press puts the words in the message box; nothing is sent.
const STARTERS = ['Look through my Downloads folder and tell me what can go', 'Read the PDF I attach, then quiz me on it', 'Find what slows this project down and fix the worst part'];
const GROUP_ROWS = 5, AGAIN = 3, LINE_ROOM = 108;

let phoneScroll = 0;
const openActivity = (target = '') => os.showPane('agents', target);

export function NxHomeOverview({ rows, onOpenChat, onNewChat, composer, phone = false, navigation }) {
  const scroll = useRef(null);
  const list = useNx(state => state.list);
  const away = useSyncExternalStore(subscribeConnection, connectionSnapshot, () => "");
  const guest = useGuest();
  const { view } = useNeedsYou();
  const { data: live, reload, busy, error } = useAgentsOverview(scroll);
  const arranging = useOs(state => state.arranging);
  const widgets = useOs(state => state.layout.widgets);
  useLayoutEffect(() => {
    if (!phone) return undefined;
    const element = scroll.current;
    element.scrollTop = phoneScroll;
    return () => { phoneScroll = element.scrollTop; };
  }, [phone]);
  useRowTravel(scroll);
  useTick(true, 15000);
  const onKeyDown = useRowKeys(scroll, { idle: true });
  const now = Date.now();
  const sources = new Map((live?.nodes || []).filter(node => node.sessionId && !node.parentId).map(node => [node.sessionId, node]));
  const chat = (row, props) => <AgentRow key={row.id} row={row} source={sources.get(row.id)} now={now} ready={Boolean(live && !live.loading && !live.stillReading)} room={LINE_ROOM} onOpenChat={onOpenChat} {...props} />;
  const working = view.working;
  const busyRows = view.needs.length + working.length;
  const ended = useMemo(() => pickUpAgain(view).slice(0, AGAIN), [view]), again = busyRows > GROUP_ROWS ? [] : ended;
  const unknown = !view.visible.length && !view.needs.length;
  const loading = unknown && ['idle', 'loading'].includes(list.status);
  // The way into Activity sits on the last heading, once.
  const all = label => <button type="button" className="nx-link nx-home-all" onClick={() => openActivity()}>{label}</button>;
  const more = (count, target) => count > 0 ? <button type="button" className="nx-link nx-home-all" onClick={() => openActivity(target)}>{count} more</button> : null;

  return <div className="nx-home-layout"><div ref={scroll} className="nx-home-overview nx-scroll" onKeyDown={onKeyDown}>
    <Page className="nx-home-page">
      <OverviewVerdict view={view} list={list} away={away} observation={{ at: live?.loading ? null : live?.at, busy, error }} />
      {phone && !guest ? <button type="button" className="nx-home-ask" onClick={() => onNewChat()}><span>What do you want done?</span><Icon as={SquarePen} size={18} /></button> : composer}
      {!away && !unknown && (error || list.status === 'error') ? <p role="alert" className="nx-page-hint">Could not refresh, so this is the last view. <button type="button" className="nx-link" onClick={() => { void loadList({ query: '', fresh: true }); void reload(); }}>Try again</button></p> : null}
      {loading ? <PaneLoading what="your chats" shape="rows" compact /> : null}
      {unknown && !loading && list.status !== 'error' && !guest ? <Section title="A first job">
        {STARTERS.map(text => <Row key={text} title={text} onOpen={() => { if (phone) onNewChat(); requestAnimationFrame(() => window.dispatchEvent(new CustomEvent('nx:draft-new', { detail: text }))); }} />)}
      </Section> : null}
      {view.needs.length ? <Section title="Needs you" data-home-group="needs" action={more(view.needs.length - GROUP_ROWS, 'needs')}>
        {view.needs.slice(0, GROUP_ROWS).map(item => item.row ? chat(item.row, { group: 'needs', line: askWords(item) || leftWords(live?.turns?.[item.row.id]), at: item.at })
          : <Row key={item.id} data-home-request={item.id} mark={<Icon as={Bell} size={18} />} title={item.event?.title || 'A request needs your answer'} line={askWords(item)} tone="needs" meta={when(item.at, now)} onOpen={() => openAttention(item.event)} />)}
      </Section> : null}
      {working.length ? <Section title="Working" data-home-group="working" action={more(working.length - GROUP_ROWS, 'working') || (again.length ? null : all('All activity'))}>
        {working.slice(0, GROUP_ROWS).map(row => chat(row, { group: 'working' }))}
      </Section> : null}
      {again.length ? <Section title="Pick up again" data-home-group="recent" action={all('All activity')}>
        {again.map(row => chat(row, { group: 'recent' }))}
      </Section> : null}
      {!phone && (arranging || widgets.some(widget => OWN_WIDGETS.has(widget.id))) ? <Suspense fallback={null}><NxHomeWidgets rows={rows} onOpenChat={onOpenChat} onNewChat={onNewChat} /></Suspense> : null}
    </Page>
  </div>{phone ? navigation : null}</div>;
}
