import { ErrorNotice } from "./NxErrorNotice.jsx";
import { NxHistoryFrames } from "./NxHistoryFrames.jsx";
import { NxReplayStep } from "./NxReplayStep.jsx";
import { useHistoryRecording } from "./useHistoryRecording.js";
import { historyItems, changesMoment } from "./nxHistoryModel.js";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Bell, Brain, FileDiff, Pause, Play, RotateCcw, Scissors, Wrench } from "lucide-react";

import "./nxReplay.css";
import { NxGrowingTree } from "./NxGrowingTree.jsx";
import { Icon, IconButton, Segmented, Spinner, local } from "./nxPrimitives.jsx";
import { holdThread, loadEarlier, openThread, useNx } from "./nxStore.js";
import { IDLE_CAP_MS, SPEEDS, buildTimeline, formatSpan, playbackMs, recordedAt, timelineMarks, visibleCount } from "./nxReplayModel.js";
import { historyChapters, messageAuthor } from "./nxCatchUpModel.js";
import { sentText } from "./nxSentMessages.js";
import { useRunView } from "./nxRunViewApi.js";
import { AssetThumb } from "./NxRunBoard.jsx";
import { useCatchUpHistory } from "./nxCatchUpHistory.js";
import { milestoneText, plainWords } from './nxSummarySignals.js';

// Accelerated playback of a whole chat: everything the user and the agents
// did, in order, at 1-60x, with long silences squeezed (nxReplayModel). Opens
// as a stage pane ("replay", target = chat id) so the live chat stays docked.

const SHOWN = 160;
const plain = plainWords;
const clock = ms => (ms ? new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");

function useWholeHistory(sessionId) {
  const thread = useNx(state => state.threads[sessionId]);
  useEffect(() => { void openThread(sessionId); return holdThread(sessionId); }, [sessionId]);
  return { thread, complete: thread?.status === "ready", truncated: Boolean(thread?.hasEarlier) };
}

function Entry({ item }) {
  const data = item.data || {};
  const milestone = milestoneText(item);
  if (milestone) return <p className="nx-rp-reply">{plain(milestone)}</p>;
  switch (item.kind) {
    case "user": return <p className="nx-rp-user"><small>{messageAuthor(item)}</small> {plain(sentText(data))}</p>;
    case "assistant": return <p className="nx-rp-reply">{plain(data.text)}</p>;
    case "reasoning": return <p className="nx-rp-line is-faint"><Icon as={Brain} size={13} />Thought</p>;
    case "tool":
      return (
        <p className={`nx-rp-line is-tool${data.status === "error" ? " is-error" : ""}`}>
          <Icon as={Wrench} size={13} /><span>{data.title || ({ command: "Ran a command", read: "Read a file", edit: "Changed a file", search: "Searched" })[data.category] || "Used a tool"}</span>
        </p>
      );
    case "diff": return <p className="nx-rp-line is-tool"><Icon as={FileDiff} size={13} />{data.title || "Changed files"}</p>;
    case "approval":
    case "question": return <p className="nx-rp-line is-needs"><Icon as={Bell} size={13} />{data.title || (item.kind === "approval" ? "Asked for approval" : "Asked a question")}</p>;
    case "frame": return <p className="nx-rp-line">Recorded picture</p>;
    case "screen-action": return <p className="nx-rp-line">{data.summary || data.tool || "Screen changed"}</p>;
    case "compaction": return <p className="nx-rp-line is-faint"><Icon as={Scissors} size={13} />Context compacted</p>;
    default: return data.title || data.text ? <p className="nx-rp-line is-faint">{plain(data.title || data.text).slice(0, 160)}</p> : null;
  }
}

export function NxReplay({ sessionId, title }) {
  const [catchUp, setCatchUp] = useState(() => Boolean(local.get(`history.catchup.${sessionId}`, false)));
  const { view } = useRunView(sessionId);
  const { thread, complete, truncated } = useWholeHistory(sessionId);
  const hour = useCatchUpHistory(sessionId, catchUp);
  const recording = useHistoryRecording(sessionId);
  const saved = useRef(local.get(`history.cursor.${sessionId}`, null));
  const [mode, setMode] = useState(() => saved.current?.mode || "story");
  const [moments, setMoments] = useState(false);
  const [speed, setSpeed] = useState(() => local.get("replay.speed", 16));
  const [squeeze, setSqueeze] = useState(true);
  const [playing, setPlaying] = useState(catchUp);
  const [pos, setPos] = useState(0);
  const feed = useRef(null);
  const track = useRef(null);
  const combined = useMemo(() => historyItems(thread?.items, recording.data), [thread?.items, recording.data]);
  const recent = useMemo(() => {
    if (!catchUp) return combined;
    const endAt = hour.end || Math.max(...combined.map(row => Date.parse(row.at) || 0));
    return combined.filter(row => (Date.parse(row.at) || 0) >= (hour.start ?? endAt - 3600000) && (Date.parse(row.at) || 0) <= endAt);
  }, [combined, catchUp, hour.end, hour.start]);
  const timeline = useMemo(() => buildTimeline(recent, { idleCap: squeeze ? IDLE_CAP_MS : Infinity }), [recent, squeeze]);
  const chapters = useMemo(() => historyChapters(timeline.entries, view?.assets), [timeline, view?.assets]);
  const effectiveSpeed = catchUp ? Math.max(16, Math.ceil(timeline.replayDuration / 45000)) : speed;
  const marks = useMemo(() => timelineMarks(moments ? { ...timeline, entries: timeline.entries.filter(({ item }) => changesMoment(item)) } : timeline), [timeline, moments]);
  const end = timeline.replayDuration;
  const count = visibleCount(timeline, pos);
  const chapterIds = new Set(chapters.map(row => row.item.id));
  const reached = timeline.entries.slice(0, count).filter(({ item }) => catchUp ? chapterIds.has(item.id) || changesMoment(item) : !moments || changesMoment(item));
  const shown = reached.slice(-SHOWN);
  const currentChapter = chapters.findLast(row => row.rt <= pos);
  useEffect(() => {
    local.set(`history.catchup.${sessionId}`, null);
    const start = event => { if (event.detail?.sessionId === sessionId) { local.set(`history.catchup.${sessionId}`, null); saved.current = null; setCatchUp(true); setMode("story"); setPos(0); setPlaying(true); } };
    window.addEventListener("nx-catch-up", start);
    return () => window.removeEventListener("nx-catch-up", start);
  }, [sessionId]);

  const lastPosition = useRef(null);
  lastPosition.current = { at: recordedAt(timeline, pos), mode };
  useEffect(() => () => { if (lastPosition.current?.at) local.set(`history.cursor.${sessionId}`, lastPosition.current); }, [sessionId]);
  useEffect(() => {
    if (catchUp || !saved.current?.at || !timeline.entries.length) return;
    const entry = timeline.entries.findLast(row => row.at <= saved.current.at);
    if (entry) setPos(entry.rt);
    if (!recording.loading) saved.current = null;
  }, [timeline, recording.loading]);
  useEffect(() => {
    if (!playing || !complete || !end || (catchUp && (hour.loading || hour.failed))) return undefined;
    let frame = 0;
    let last = performance.now();
    const step = now => {
      const dt = now - last;
      last = now;
      setPos(current => {
        const next = Math.min(end, current + dt * effectiveSpeed);
        if (next >= end) setPlaying(false);
        return next;
      });
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, effectiveSpeed, end, complete, catchUp, hour.loading, hour.failed]);
  useLayoutEffect(() => { if (playing && feed.current) feed.current.scrollTop = feed.current.scrollHeight; }, [count, playing]);

  const seekTo = clientX => {
    const rect = track.current.getBoundingClientRect();
    setPos(Math.min(1, Math.max(0, (clientX - rect.left) / rect.width)) * end);
  };
  const onTrackKey = event => {
    const stepMs = end * (event.shiftKey ? 0.1 : 0.02);
    const next = { ArrowLeft: pos - stepMs, ArrowRight: pos + stepMs, Home: 0, End: end }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setPos(Math.min(end, Math.max(0, next)));
  };
  const toggle = () => { if (pos >= end) setPos(0); setPlaying(value => !value); };

  if (!thread || !complete) {
    return (
      <div className="nx-rp-loading"><Spinner size={16} /><span>Opening history{thread?.items?.length ? ` · ${thread.items.length} items so far` : ""}…</span></div>
    );
  }
  if (!timeline.entries.length) return <div className="nx-rp-loading"><span>This chat has nothing to replay yet.</span></div>;

  return (
    <section className="nx-rp" aria-label={`History of ${title || "this chat"}`}
      onKeyDown={event => { if (event.key === " " && event.target === event.currentTarget) { event.preventDefault(); toggle(); } }} tabIndex={-1}>
      <header className="nx-rp-head">
        {playing ? <NxGrowingTree size={22} /> : <NxGrowingTree size={22} growing={false} />}
        <div className="nx-rp-facts">
          <strong>{catchUp ? "Catch me up" : "What the agent did"}</strong>
          <span>{catchUp ? (hour.loading ? "Reading the last hour" : hour.failed ? "Some history is unavailable" : "Last hour loaded") : `${formatSpan(timeline.duration)} recorded`} · {timeline.entries.length} events · plays in {formatSpan(playbackMs(timeline, effectiveSpeed))} at {effectiveSpeed}×{truncated ? " · earlier events available below" : ""}</span>
        </div>
        <span className="nx-rp-recorded" title="Pictures and steps saved while the agent worked. The live app or page is in the Live, Browser or Preview pane.">Recorded, not live</span>
        <span className="nx-rp-clock" title="When this happened">{clock(recordedAt(timeline, pos))}</span>
      </header>
      {catchUp && hour.loading ? <p className="nx-rp-line" role="status">Reading the last hour…</p> : null}
      {catchUp && hour.failed ? <p className="nx-rp-line" role="alert">Earlier history could not be read. <button type="button" onClick={hour.retry}>Try again</button></p> : null}
      <nav className="nx-history-chapters" aria-label="History chapters">{chapters.map(row => <button type="button" key={row.item.id} aria-current={currentChapter?.item.id === row.item.id ? "step" : undefined} onClick={() => { setPos(row.rt); setPlaying(false); }}>{clock(row.at).slice(0, 5)} · {row.label}</button>)}</nav>

      <div className="nx-history-options">
        {recording.loading ? <span role="status">Reading recorded pictures…</span> : recording.error ? <span role="status">{(<ErrorNotice error={recording.error} />)}</span> : null}
        <Segmented size="sm" label="Read history as" value={mode} onChange={setMode} options={[{value:"story",label:"Story"},{value:"steps",label:"Step through"},{value:"frames",label:"Time-lapse"},{value:"compare",label:"Before and after"}]} />
        <label><input type="checkbox" checked={moments} onChange={e => setMoments(e.target.checked)} />Only moments that changed something</label>
        {recording.runs.length > 1 ? <select aria-label="Recorded run" value={recording.run?.key || ""} onChange={e => recording.select(e.target.value)}>{recording.runs.map(row => <option value={row.key} key={row.key}>{row.title || row.agent?.name} · {new Date(row.startedAt).toLocaleDateString("en-GB")}</option>)}</select> : null}
      </div>
      {mode === "steps" ? <NxReplayStep entries={timeline.entries} recording={recording} sessionId={sessionId} pos={pos} onSeek={rt => { setPos(rt); setPlaying(false); }} /> : null}
      {mode !== "story" && mode !== "steps" ? <NxHistoryFrames recording={recording} at={recordedAt(timeline, pos)} compare={mode === "compare"} onMoment={at => { const point = timeline.entries.findLast(row => row.at <= at); if (point) { setPos(point.rt); setPlaying(false); } }} /> : null}
      <div className="nx-rp-feed nx-scroll" ref={feed} aria-live="off">
        {count > SHOWN ? <p className="nx-rp-line is-faint">{count - SHOWN} earlier events</p> : null}
        {mode === "story" ? shown.map(({ item, rt, at }) => <article key={item.id} className="nx-rp-entry"><button type="button" onClick={() => { setPos(rt); setPlaying(false); }}>{clock(at)}</button><Entry item={item} />{(view?.assets || []).filter(asset => asset.kind === "image" && asset.itemId === item.id).map(asset => <AssetThumb key={asset.mediaRef || asset.path} asset={asset} sessionId={sessionId} view={view} size="lg" />)}{item.kind === "frame" && recording.run ? <NxHistoryFrames recording={{ ...recording, data: { ...recording.data, keyframes: recording.data.keyframes.filter(row => row.surface === item.data.surface) } }} at={at} /> : null}</article>) : <p className="nx-rp-line">{shown.at(-1)?.item.data?.summary || shown.at(-1)?.item.data?.title || "Play or move along the timeline to see what happened."}</p>}
        {truncated ? <button type="button" className="nx-btn" disabled={thread.loadingEarlier} onClick={() => { setCatchUp(false); setPlaying(false); void loadEarlier(sessionId); }}>Load earlier history</button> : null}
      </div>

      <footer className="nx-rp-controls">
        <IconButton icon={playing ? Pause : Play} label={playing ? "Pause" : pos >= end ? "Play again" : "Play"} onClick={toggle} />
        <IconButton icon={RotateCcw} label="Back to the start" onClick={() => setPos(0)} />
        <div className="nx-rp-track" ref={track} role="slider" tabIndex={0} aria-label="Replay position"
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={end ? Math.round((pos / end) * 100) : 0} aria-valuetext={clock(recordedAt(timeline, pos))}
          onKeyDown={onTrackKey}
          onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); setPlaying(false); seekTo(event.clientX); }}
          onPointerMove={event => { if (event.buttons === 1) seekTo(event.clientX); }}>
          {marks.map(mark => <i key={mark.id} className={`nx-rp-mark is-${mark.tone}`} style={{ left: `${mark.at * 100}%` }} />)}
          <span className="nx-rp-fill" style={{ transform: `scaleX(${end ? pos / end : 0})` }} />
          <span className="nx-rp-head-dot" style={{ left: `${end ? (pos / end) * 100 : 0}%` }} />
        </div>
        <Segmented size="sm" label="Speed" value={catchUp ? null : speed}
          options={SPEEDS.map(value => ({ value, label: `${value}×` }))}
          onChange={value => { setCatchUp(false); setSpeed(value); local.set("replay.speed", value); }} />
        <label className="nx-rp-squeeze" title="Shorten long silences to a short pause">
          <input type="checkbox" checked={squeeze} onChange={event => setSqueeze(event.target.checked)} />Skip idle
        </label>
      </footer>
    </section>
  );
}
