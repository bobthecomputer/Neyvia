import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { memo, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Pause, Play } from "lucide-react";
import { Viewer, useSource } from "./NxMedia.jsx";
import { CloseButton, Icon, local } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { storyLinks, storyMedia, storyPageRequest, storySeek, formatStoryTime } from "./nxStoryModel.js";
import { callNx } from "./nxApi.js";
import { StoryVideo } from "./NxStoryVideo.jsx";
import { StorySummary } from "./NxStorySummary.jsx";
import { refreshRunView } from './nxRunViewApi.js';
import { accountFreshness, recordedResult } from "./nxStoryAccount.js";
import "./nxStory.css";

export function openStory(sessionId, momentId = null) {
  local.set(`story.focus.${sessionId}`, momentId);
  local.set(`rundeck.tab.${sessionId}`, "story");
  os.showPane("runboard", sessionId);
  window.dispatchEvent(new CustomEvent("nx-story", { detail: { sessionId } }));
  window.dispatchEvent(new CustomEvent("nx-story-focus", { detail: { sessionId, momentId } }));
}

function Media({ asset, sessionId, onVideoPlay, compact }) {
  if (asset.kind === "video") return compact
    ? <figure className="nx-story-media"><button type="button" onClick={() => openStory(sessionId)} aria-label={`Open ${asset.name || "clip"} in Story`}><Icon as={Play} size={20} /><span>Clip</span></button></figure>
    : <StoryVideo asset={asset} sessionId={sessionId} onVideoPlay={onVideoPlay} />;
  return <Image asset={asset} sessionId={sessionId} />;
}


function Image({ asset, sessionId }) {
  const src = useSource(sessionId, asset);
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const label = asset.name || (asset.kind === "video" ? "Recorded clip" : "Image from this moment");
  useEffect(() => setFailed(false), [src]);
  if (failed) return <p className="nx-story-unavailable">{label} is unavailable.</p>;
  return <figure className="nx-story-media">
    <button type="button" onClick={() => src && setOpen(true)} aria-label={`Open ${label}`}>
      {src ? <img src={src} alt={label} loading="lazy" decoding="async" onError={() => setFailed(true)} /> : <span>Loading image…</span>}
    </button>
    {open && <Viewer src={src} alt={label} caption={label} onClose={() => setOpen(false)} />}
  </figure>;
}

const RESULT = { passed: "Passed", failed: "Failed", running: "Running", unknown: "Result not recorded" };

export const Moment = memo(function Moment({ moment, sessionId, compact = false, onVideoPlay, historyDates = false, isNew = false }) {
  const [expanded, setExpanded] = useState(false);
  const [loaded, setLoaded] = useState(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const request = useRef(null);
  useEffect(() => () => request.current?.abort(), []);
  async function load(more = "") {
    request.current?.abort();
    const abort = new AbortController();
    request.current = abort;
    setBusy(true); setFailure("");
    try {
      const result = await callNx("connected_session_story_command", { id: sessionId, momentId: moment.id,
        detailOffset: more === "steps" ? loaded?.details.length || 0 : 0,
        mediaOffset: more === "media" ? loaded?.media.length || 0 : 0 }, { signal: abort.signal });
      if (!abort.signal.aborted) setLoaded(previous => ({ ...result.moment,
        details: more === "steps" ? [...(previous?.details || []), ...result.moment.details] : more ? previous?.details || result.moment.details : result.moment.details,
        media: more === "media" ? [...(previous?.media || []), ...result.moment.media] : more ? previous?.media || result.moment.media : result.moment.media }));
    } catch (error) { if (!abort.signal.aborted) setFailure(error.message || "This moment could not be loaded."); }
    finally { if (!abort.signal.aborted) setBusy(false); }
  }
  useEffect(() => { if (loaded && !compact) void load(); }, [moment]);
  const shown = loaded || moment;
  const media = storyMedia(shown);
  const links = storyLinks(`${shown.text || ""}\n${shown.answer || ""}`);
  const details = loaded?.details || [];
  return <article className={`nx-story-moment is-${moment.kind}${isNew ? ' is-new' : ''}`} data-story-id={moment.id} tabIndex={-1}>
    <header><strong>{moment.title}</strong>{moment.status && <span className={`nx-story-result is-${moment.status}`}>{RESULT[moment.status]}</span>}<time dateTime={moment.at || undefined}>{formatStoryTime(moment.at, historyDates)}</time></header>
    {isNew && <span className="nx-story-new">New since review</span>}
    {moment.replyTo && <span className="nx-story-reply">Your reply</span>}
    {shown.text && (moment.kind === "test" || moment.kind === "git" ? <pre className="nx-story-command">{shown.text}</pre> : <p className="nx-story-words">{shown.text}</p>)}
    {!compact && !loaded && (moment.hasMoreText || moment.hasAnswer || moment.mediaCount > media.length) && <button type="button" disabled={busy} onClick={() => load()}>Open moment</button>}
    {(compact ? media.slice(-1) : media).map((asset, i) => <Media key={asset.mediaRef || asset.url || i} asset={asset} sessionId={sessionId} onVideoPlay={onVideoPlay} compact={compact} />)}
    {!compact && links.map(link => <a className="nx-story-link" key={link} href={link} target="_blank" rel="noreferrer">{link.replace(/^https:\/\//, "")}</a>)}
    {!compact && loaded && moment.mediaCount > media.length && <button type="button" disabled={busy} onClick={() => load("media")}>More images and clips</button>}
    {!compact && shown.answer && <details className="nx-story-details" open={moment.kind === "question"}><DisclosureSummary>{moment.kind === "question" ? "Answer" : "Result"}</DisclosureSummary><pre>{shown.answer}</pre></details>}
    {!compact && (moment.detailCount > 0 || moment.reasoningCount > 0) && <details className="nx-story-details" onToggle={event => { setExpanded(event.currentTarget.open); if (event.currentTarget.open && !loaded && !busy) void load(); }}><DisclosureSummary>{[moment.detailCount ? `${moment.detailCount} ${moment.detailCount === 1 ? "step" : "steps"}` : "", moment.reasoningCount ? "Reasoning" : ""].filter(Boolean).join(" · ")}</DisclosureSummary>
      {expanded && details.map(detail => <details key={detail.id}><DisclosureSummary>{detail.text || "Step"}</DisclosureSummary><pre>{detail.output || RESULT[detail.status]}</pre></details>)}
      {expanded && moment.detailCount > details.length && loaded && <button type="button" disabled={busy} onClick={() => load("steps")}>More steps</button>}
      {expanded && moment.reasoningCount > 0 && <p>{moment.reasoningCount} reasoning {moment.reasoningCount === 1 ? "entry" : "entries"} in the chat.</p>}
    </details>}
    {!compact && busy && <p role="status">Loading moment…</p>}
    {!compact && failure && <p role="alert">{(<ErrorNotice error={failure} />)} <button type="button" onClick={() => load()}>Try again</button></p>}
  </article>;
});

// The story opens under the header from the chat's menu, or from "waits on you" beside the title. Closed, it takes no room.
const storyKey = sessionId => `story.expanded.${sessionId}`;
export const storyOpen = sessionId => local.get(storyKey(sessionId), false) === true;
export function toggleStory(sessionId, open = !storyOpen(sessionId)) {
  local.set(storyKey(sessionId), open);
  window.dispatchEvent(new CustomEvent("nx-story-card", { detail: { sessionId, open } }));
}
/** What waits on the person: the recap's waiting rows, else the account's open questions. */
export function storyWaiting(view) {
  const account = view?.story?.account;
  return (account?.narrative?.recap?.rows || []).filter(row => row.kind === "waiting").length || (account?.needsYouCount ?? account?.needsYou?.length ?? 0);
}

export function StoryCard(props) {
  return <StoryCardSession key={props.sessionId} {...props} />;
}

function StoryCardSession({ view, sessionId, updating, stale, error, working }) {
  const [open, setOpen] = useState(() => storyOpen(sessionId));
  // Asked for, it takes the keyboard; closed while it has it, the keyboard goes back to the menu it came from. A story
  // that was left open and is only drawn again with its chat takes nothing.
  const card = useRef(null), asked = useRef(false);
  useEffect(() => {
    const changed = event => {
      if (event.detail?.sessionId !== sessionId) return;
      if (!event.detail.open && card.current?.contains(document.activeElement)) card.current.closest(".nx-main, .nx-mini")?.querySelector("[aria-label='Chat menu'], [aria-label='Menu for this chat']")?.focus();
      asked.current = event.detail.open;
      setOpen(event.detail.open);
    };
    window.addEventListener("nx-story-card", changed);
    return () => window.removeEventListener("nx-story-card", changed);
  }, [sessionId]);
  useEffect(() => { if (open && asked.current) card.current?.focus({ preventScroll: true }); asked.current = false; }, [open]);
  if (!open) return null;
  const moments = view?.story?.moments || [];
  const account = view?.story?.account;
  const freshness = account ? accountFreshness(account, { revision: view.story.version, updating, stale, error, working }) : "";
  return <section ref={card} tabIndex={-1} className="nx-story-card is-expanded" aria-label="Story so far"
    onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); toggleStory(sessionId, false); } }}>
    <header><h2>Story so far</h2>
      {freshness === "Updating" && <span className="nx-story-card-updating" role="status" aria-label="Updating"><i aria-hidden="true" /></span>}
      {moments.length ? <button type="button" onClick={() => openStory(sessionId)}>All {view.story.count ?? moments.length} moments</button> : null}
      <CloseButton size="sm" label="Close the story" onClick={() => toggleStory(sessionId, false)} /></header>
    <div className="nx-story-card-body nx-scroll">
      {!moments.length ? <p className="nx-story-account-freshness" role="status">{view ? "Nothing has happened here yet." : "Reading what happened here…"}</p> : <>
        {freshness && freshness !== "Updating" && <p className="nx-story-account-freshness" role="status">{freshness}</p>}
        {account?.narrative && <StorySummary key={sessionId} narrative={account.narrative} needs={account.needsYou || []} quietUpdate={freshness === "Updating"} onSource={id => openStory(sessionId, id)} onRefresh={() => refreshRunView(sessionId)} />}
        {account ? <StoryAccount account={account} sessionId={sessionId} /> : <div className="nx-story-card-preview">{moments.slice(-3).map(moment => <Moment key={`${sessionId}:${moment.id}`} moment={moment} sessionId={sessionId} compact />)}</div>}
      </>}
    </div>
  </section>;
}

function StoryAccount({ account, sessionId }) {
  return <details className="nx-story-details"><DisclosureSummary>Recorded context</DisclosureSummary><StoryRecords account={account} sessionId={sessionId} /></details>;
}

function StoryRecords({ account, sessionId }) {
  const plan = account.plan || {};
  const request = account.asked;
  const report = account.report;
  const needs = account.needsYou || [];
  return <div className="nx-story-account">
    {needs.length > 0 && <div className="nx-story-account-needs"><h3>Needs you</h3>{needs.map(row => <p key={row.id}>{row.text}</p>)}
      {account.needsYouCount > needs.length && <small>{account.needsYouCount - needs.length} more open questions in Story</small>}
    </div>}
    {request && <div><h3>{account.complete ? 'You asked' : 'Earlier request in this history'}</h3><p>{request.text}</p></div>}
    {account.direction && <div><h3>Latest direction</h3><p>{account.direction.text}</p></div>}
    {(plan.completed?.length > 0 || account.results?.length > 0) && <div><h3>Work recorded</h3>
      {plan.completed?.map((step, index) => <p key={index} className="nx-story-account-done"><span aria-label="Completed">✓</span> {step.text}</p>)}
      {account.results?.map(row => <p key={row.id}><strong>{recordedResult(row)}</strong><span className="nx-story-account-source">{row.text}</span></p>)}
    </div>}
    {account.earlierReport && <div><h3>Earlier report</h3><p>{account.earlierReport.text}</p></div>}
    {report && <div><h3>Latest report<time dateTime={report.at}>{formatStoryTime(report.at)}</time></h3><p>{report.text}</p>
      {account.afterReport && <small>More steps were recorded after this report.</small>}
    </div>}
    {!!plan.remaining?.length && <div><h3>Plan still open <small>{plan.done} of {plan.total} steps recorded complete</small></h3>
      {plan.remaining.map((step,index) => <p key={index}><strong>{step.status === 'in_progress' ? 'In progress' : 'Next'}</strong><span className="nx-story-account-source">{step.text}</span></p>)}
      {plan.remainingCount > plan.remaining.length && <small>{plan.remainingCount - plan.remaining.length} more steps in the plan</small>}
    </div>}
    {account.media && storyMedia(account.media).length > 0 && <div><h3>Latest image or clip <time dateTime={account.media.at}>{formatStoryTime(account.media.at)}</time></h3>{storyMedia(account.media).map((asset,index) => <Media key={index} asset={asset} sessionId={sessionId} compact />)}</div>}
  </div>;
}

export function Story(props) {
  // Unmount the old chat before starting any reads for the next one.
  return <StorySession key={props.sessionId} {...props} />;
}

function StorySession({ view, sessionId, stale, error, onBoard, focusMoment, historyDates = false, reviewedAnchor }) {
  const [page, setPage] = useState(null);
  const [source, setSource] = useState(() => local.get(`story.focus.${sessionId}`, null));
  const [target, setTarget] = useState(() => source ? { anchorId: source } : { latest: true });
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(true);
  const [playing, setPlaying] = useState(false);
  const [running, setRunning] = useState(false);
  const [selected, setSelected] = useState(0);
  const [seconds, setSeconds] = useState(7);
  const scroll = useRef(null);
  const initialPosition = useRef(true);
  const anchor = useRef(null);
  const previousTarget = useRef(target);
  const previousOffset = useRef(0);
  const focusedRequest = useRef(null);
  const version = view?.story?.version;
  useEffect(() => {
    const focus = event => {
      if (event.detail?.sessionId !== sessionId || !event.detail.momentId) return;
      setPlaying(false); setRunning(false); setSource(event.detail.momentId);
      setTarget({ anchorId: event.detail.momentId });
    };
    window.addEventListener('nx-story-focus', focus);
    return () => window.removeEventListener('nx-story-focus', focus);
  }, [sessionId]);
  useEffect(() => {
    if (!source || busy) return;
    const element = [...(scroll.current?.querySelectorAll('[data-story-id]') || [])].find(node => node.dataset.storyId === source);
    element?.scrollIntoView({ block: 'nearest' });
    element?.focus({ preventScroll: true });
  }, [source, page, busy]);
  useEffect(() => {
    if (!focusMoment) return;
    setPlaying(false); setRunning(false);
    setTarget({ offset: focusMoment.offset });
  }, [focusMoment]);
  useEffect(() => {
    const abort = new AbortController();
    const changedPage = previousTarget.current !== target;
    previousTarget.current = target;
    setBusy(true); setFailure("");
    void callNx("connected_session_story_command", storyPageRequest(sessionId, target, changedPage ? null : anchor.current), { signal: abort.signal }).then(result => {
      if (abort.signal.aborted) return;
      const delta = result.offset - previousOffset.current;
      if (!changedPage && delta) setSelected(value => value + delta);
      previousOffset.current = result.offset;
      anchor.current = result.moments[0]?.id;
      setPage(result); setBusy(false);
    }).catch(error => {
      if (!abort.signal.aborted) { setFailure(error.message || "Story could not be loaded."); setBusy(false); }
    });
    return () => abort.abort();
  }, [sessionId, version, target]);
  useEffect(() => {
    if (page && !source && !playing && scroll.current && initialPosition.current) {
      scroll.current.scrollTop = scroll.current.scrollHeight;
      initialPosition.current = false;
    }
  }, [page, playing]);
  useEffect(() => {
    if (!focusMoment || busy || page?.offset !== focusMoment.offset || focusedRequest.current === focusMoment.request) return;
    const elements = [...(scroll.current?.querySelectorAll('[data-story-id]') || [])];
    const element = focusMoment.id ? elements.find(node => node.dataset.storyId === focusMoment.id) : elements[0];
    if (!element) return;
    element.scrollIntoView({ block: 'nearest' });
    element.focus({ preventScroll: true });
    focusedRequest.current = focusMoment.request;
  }, [focusMoment, page, busy]);
  const count = page?.count ?? view?.story?.count ?? 0;
  const rows = page?.moments || [];
  const offset = page?.offset || 0;
  const current = rows[selected - offset];
  const go = index => {
    const next = storySeek(index, count, page);
    setSelected(next.index);
    if (next.target) setTarget(next.target);
  };
  useEffect(() => {
    if (!playing || !running || busy || !current) return undefined;
    const timer = setTimeout(() => {
      if (selected + 1 < count) go(selected + 1);
      else setRunning(false);
    }, seconds * 1000);
    return () => clearTimeout(timer);
  }, [playing, running, busy, current?.id, selected, count, seconds]);
  const move = delta => { setRunning(false); go(selected + delta); };
  const start = () => { go(0); setPlaying(true); setRunning(true); };
  const changePage = next => { setTarget({ offset: next }); if (scroll.current) scroll.current.scrollTop = 0; };
  return <section className={`nx-story${playing ? " is-playing" : ""}`} aria-label="Story">
    <header className="nx-story-head"><div><h2>Story</h2><span>{view?.story?.count ?? count} moments{view.working && !stale ? " · Happening now" : ""}</span></div>
      {playing ? <CloseButton size="lg" onClick={() => { setPlaying(false); setRunning(false); }} label="Close Play mode" /> : <><button type="button" onClick={onBoard}>Who's on it</button><button type="button" className="nx-story-play" onClick={start} disabled={!count}><Icon as={Play} size={15} />Play</button></>}
    </header>
    {stale && <p className="nx-story-notice" role="status">Updates paused. {(error ? (<ErrorNotice error={error} />) : "Reconnecting to your PC…")}</p>}
    {view.story?.complete === false && <p className="nx-story-notice">Earlier moments are still loading.</p>}
    {failure && <p className="nx-story-notice" role="alert">{(<ErrorNotice error={failure} />)} <button type="button" onClick={() => setTarget({ offset })}>Try again</button></p>}
    {!page && busy ? <p role="status">Loading Story…</p> : !count ? <p className="nx-story-empty">Progress, images and your messages will appear here as the chat unfolds.</p> : playing ? <>
      <div className="nx-story-frame nx-scroll" tabIndex={0} aria-label="Playing Story" onKeyDown={event => {
        if (event.target !== event.currentTarget) return;
        if (event.key === "ArrowRight") { event.preventDefault(); move(1); }
        if (event.key === "ArrowLeft") { event.preventDefault(); move(-1); }
        if (event.key === " ") { event.preventDefault(); setRunning(value => !value); }
      }}>{current ? <Moment key={current.id} moment={current} sessionId={sessionId} onVideoPlay={() => setRunning(false)} /> : <p role="status">Loading moment…</p>}</div>
      <footer className="nx-story-controls">
        <input type="range" min="0" max={Math.max(0, count - 1)} value={selected} aria-label="Choose a moment" onChange={event => { go(Number(event.target.value)); setRunning(false); }} />
        <div><button type="button" aria-label="Previous moment" disabled={selected === 0} onClick={() => move(-1)}><Icon as={ArrowLeft} size={18} /></button>
          <button type="button" className="nx-story-play" aria-label={running ? "Pause Story" : "Play Story"} onClick={() => { if (!running && selected === count - 1) go(0); setRunning(!running); }}><Icon as={running ? Pause : Play} size={18} /></button>
          <button type="button" aria-label="Next moment" disabled={selected === count - 1} onClick={() => move(1)}><Icon as={ArrowRight} size={18} /></button>
          <span>{selected + 1} of {count}</span><select aria-label="Time per moment" value={seconds} onChange={event => setSeconds(Number(event.target.value))}><option value={4}>4 seconds</option><option value={7}>7 seconds</option><option value={12}>12 seconds</option></select>
        </div>
      </footer>
    </> : <div className="nx-story-timeline nx-scroll" ref={scroll} aria-busy={busy}>
      <StorySummary narrative={view?.story?.account?.narrative} needs={view?.story?.account?.needsYou || []} onSource={id => openStory(sessionId, id)} onRefresh={() => refreshRunView(sessionId)} />
      {offset > 0 && <button type="button" className="nx-story-page" disabled={busy} onClick={() => changePage(Math.max(0, offset - 20))}>Earlier moments</button>}
      {rows.map((moment, index) => <Moment key={moment.id} moment={moment} sessionId={sessionId} historyDates={historyDates}
        isNew={Boolean(reviewedAnchor && page.version === reviewedAnchor.version && offset + index > reviewedAnchor.offset)} />)}
      {offset + rows.length < count && <button type="button" className="nx-story-page" disabled={busy} onClick={() => changePage(offset + rows.length)}>Next moments</button>}
      {offset + rows.length < count && <button type="button" className="nx-story-page" disabled={busy} onClick={() => changePage(Math.max(0, count - 20))}>Latest moments</button>}
    </div>}
  </section>;
}
