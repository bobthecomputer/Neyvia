import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { Check, CircleAlert, CircleHelp, Gamepad2, Maximize2, MousePointer2, Pause, Play, RotateCcw, X } from "lucide-react";

import "./nxPlayPanel.css";
import { callNx } from "./nxApi.js";
import { NxLiveControl } from "./NxLiveControl.jsx";
import { useSource } from "./NxMedia.jsx";
import { PlayFullView, PlayPicture, stripTiming, useShown, useStrip } from "./NxPlaySurface.jsx";
import { Icon, Spinner, ago } from "./nxPrimitives.jsx";

// "Play this build" in the "This chat" panel (src/grant_agent/playable_build.py). The chat's agent marks the one
// build its owner can play now (PLAYABLE.json in the chat's folder: what is new, agent-reported checks, hashed files); this
// card shows it with a picture (NxPlaySurface.jsx): the live view while the build runs hidden on the agent desktop,
// otherwise the most recent run as a short strip to play back (play_recent.py), and one button to play it or switch
// back to the normal game. Nothing shows for a chat that never marked a build. A build Forge made (MADE.json) says
// its kind, so the card words it per kind, and it carries the Forge gate's score: gate-measured checks have their own
// label and never count as Neyvia-observed passes.

const FAST_MS = 4000;   // while something runs: the build starting, the agent playing, a live view open
const SLOW_MS = 20000;
const AFTER_CONTROL_MS = 2500; // after Return: the live view closes (1.5 s grace), then its recording is the last run
const PHASE = {
  switching: ["Switching the build on…", "live"],
  restoring: ["Switching back to the normal game…", "live"],
  playing: ["Started. Have fun.", "green"],
  live: ["Started hidden on the agent desktop. Take control to play it here.", "green"],
  on: ["The build is on. Start the game as usual.", "green"],
  normal: ["Back to the normal game.", "muted"],
  failed: ["That did not work", "red"],
};

// Words per kind of build. A hand-made PLAYABLE.json names no kind and reads as a game mod (switch on, switch back).
const KIND = {
  game: { em: "Play this game", play: "Play", playTitle: "Check the files and start the game", off: "" },
  mod: { em: "Play this mod", play: "Play", playTitle: "Check the files and switch the mod on", off: "Back to normal game" },
  site: { em: "Open this site", play: "Open", playTitle: "Check the files and open the site", off: "" },
  app: { em: "Open this app", play: "Open", playTitle: "Check the files and open the app", off: "" },
};
const BUILD = { em: "Play this build", play: "Play", playTitle: "", off: "Back to normal game" };

/** "now" or "5m ago" for a file time in seconds. */
function since(seconds) {
  const words = seconds ? ago(new Date(seconds * 1000).toISOString()) : "";
  return !words || words === "now" ? words || "" : `${words} ago`;
}

function usePlayable(sessionId) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const seen = useRef("");
  const shown = useShown();
  const read = useCallback(async (action = "get") => {
    try {
      const next = await callNx("connected_playable_command", { id: sessionId, action });
      // The same answer again changes nothing on screen: no re-render, no new picture.
      const text = JSON.stringify(next);
      if (text !== seen.current) { seen.current = text; setData(next); }
      setError("");
      return next;
    } catch (failure) {
      if (action === "get") setData(current => current?.exists ? {
        ...current, checks: (current.checks || []).map(check => ({ ...check, ok: null, basis: "unavailable", status: "Not verified", note: "Refresh failed; last observation could not be checked." })),
      } : { exists: false });
      setError(action === "get" ? "Checks could not be refreshed. Showing the last read." : failure?.message || "That did not work.");
      return null;
    }
  }, [sessionId]);
  const fast = Boolean(data?.running || data?.inUse || data?.live?.enabled);
  useEffect(() => {
    // Nothing is read while the window is hidden; showing it again reads at once.
    if (!sessionId?.startsWith("external:") || !shown) return undefined;
    let live = true;
    let timer = null;
    const tick = async () => {
      await read();
      if (live) timer = setTimeout(tick, fast ? FAST_MS : SLOW_MS);
    };
    void tick();
    return () => { live = false; clearTimeout(timer); };
  }, [sessionId, read, fast, shown]);
  return { data, error, act: read };
}

/** "8 s", "4 min 19 s". */
function span(seconds) {
  const whole = Math.max(0, Math.round(seconds || 0));
  if (whole < 60) return `${whole} s`;
  return `${Math.floor(whole / 60)} min${whole % 60 ? ` ${whole % 60} s` : ""}`;
}

/** What the picture shows now, in plain words: which source, how old, and for a strip how much of the run. */
function pictureState(data, { control = false } = {}) {
  const status = data?.live?.status;
  const recent = data?.recent;
  if (status && !status.closed && !control) {
    if (status.connected && status.frame) {
      return { mode: "live", label: "Live · hidden on the agent desktop", detail: `${status.fps || 0} fps from the game${status.encodeMs != null ? ` · Neyvia adds ${status.encodeMs} ms a frame` : ""}` };
    }
    return { mode: "starting", label: "Starting hidden on the agent desktop…", detail: "The game boots out of sight; its live view appears here." };
  }
  if (recent?.count) {
    const who = recent.source === "neyvia" ? "Last run" : data.inUse ? "The agent is playing" : "The agent's last run";
    const when = data.inUse && recent.source === "agent" ? `newest ${since(recent.endedAt)}` : since(recent.endedAt);
    const other = recent.sameBuild === false ? ` · another build${recent.build ? ` (${recent.build})` : ""}` : "";
    return {
      mode: "strip", label: `${who} · ${when}`,
      detail: `${recent.count} frame${recent.count === 1 ? "" : "s"} over ${span(recent.seconds)}${other}`,
    };
  }
  if (data?.frame) {
    return { mode: "still", label: data.inUse ? `The agent is playing now · ${since(data.frame.modified)}` : `Newest frame · ${since(data.frame.modified)}`, detail: "" };
  }
  return { mode: "empty", label: "", detail: "" };
}

/** The card's picture: live, the last run (plays in place), or one frame; a click opens the full view. */
function Picture({ sessionId, data, control, live, controlWords, onControl }) {
  const shown = useShown();
  const state = pictureState(data, { control });
  const [open, setOpen] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [at, setAt] = useState(Number.MAX_SAFE_INTEGER); // the newest frame until played
  const [fps, setFps] = useState(0);
  const strip = useStrip(sessionId, data?.recent, state.mode === "strip" || state.mode === "live");
  const still = useSource(sessionId, data?.frame?.mediaRef ? { id: data.frame.mediaRef, mediaRef: data.frame.mediaRef, kind: "image", label: data.frame.name } : null);
  useEffect(() => { setPlaying(false); setAt(Number.MAX_SAFE_INTEGER); }, [strip.id]);
  const hasStrip = strip.frames.length > 0 && (state.mode === "strip" || state.mode === "live");
  // While the full view is open, or the window is hidden, the card's own picture rests on its last frame.
  const mode = state.mode === "live" && !open && shown ? "live" : hasStrip ? "strip" : still ? "still" : "empty";
  const timing = hasStrip ? stripTiming(strip.frames) : null;
  const index = Math.min(at, Math.max(0, strip.frames.length - 1));
  const tag = state.mode === "live" && fps ? `${state.label} · ${fps} fps` : state.label;
  const playable = hasStrip && state.mode === "strip" && strip.frames.length > 1;
  return (
    <>
      <div className={`nx-play-frame is-${state.mode}`}>
        <button type="button" className="nx-play-frame-open" onClick={() => setOpen(true)} disabled={state.mode === "empty" || state.mode === "starting"}
          title={state.mode === "live" ? "Watch it bigger" : hasStrip ? "Open the last run bigger" : "See this frame bigger"} aria-label={`${tag || "Game picture"}. Open it bigger.`}>
          {state.mode === "starting" && !hasStrip && !still ? <Spinner size={14} /> : (
            <PlayPicture sessionId={sessionId} mode={mode} strip={strip} still={still} alt={tag || "Game frame"}
              at={index} playing={playing && shown} onAt={setAt} onFps={setFps} />
          )}
        </button>
        {tag ? <span className="nx-play-frame-tag">{state.mode === "starting" ? <Spinner size={10} /> : null}{tag}</span> : null}
        {playable ? (
          <button type="button" className="nx-play-frame-play" onClick={() => { if (!playing && index >= strip.frames.length - 1) setAt(0); setPlaying(value => !value); }}
            aria-label={playing ? "Pause the last run" : "Play the last run"} title={`${playing ? "Pause" : "Play"} · ${state.detail}${timing?.factor > 1.5 ? ` · time-lapse ×${Math.round(timing.factor)}` : ""}`}>
            <Icon as={playing ? Pause : Play} size={13} />
          </button>
        ) : null}
        {state.mode !== "empty" && state.mode !== "starting" ? (
          <button type="button" className="nx-play-frame-grow" onClick={() => setOpen(true)} aria-label="Open bigger" title="Open bigger">
            <Icon as={Maximize2} size={12} />
          </button>
        ) : null}
      </div>
      {state.detail ? <p className="nx-play-frame-detail">{state.detail}</p> : null}
      {open ? (
        <PlayFullView sessionId={sessionId} mode={state.mode === "live" ? "live" : hasStrip ? "strip" : "still"} strip={strip} still={still}
          label={state.label || "Game frame"} detail={state.detail} canControl={live} controlWords={controlWords}
          onControl={() => { setOpen(false); onControl(); }} onClose={() => setOpen(false)} />
      ) : null}
    </>
  );
}

/** The card; nothing until the chat's folder has a PLAYABLE.json. */
export function NxPlayPanel({ session }) {
  const sessionId = session?.id;
  const { data, error, act } = usePlayable(sessionId);
  const [asking, setAsking] = useState("");
  const [control, setControl] = useState(false);
  const handBack = () => {
    setControl(false);
    setTimeout(() => void act(), AFTER_CONTROL_MS); // the recording of the run just played becomes the strip
  };
  if (!data?.exists) return null;
  if (data.problem) {
    return (
      <section className="nx-play is-problem" aria-label="Play this build">
        <header className="nx-play-head">
          <span className="nx-play-mark"><Icon as={Gamepad2} size={17} /></span>
          <span className="nx-play-words"><em>Play this build</em><strong>The chat's build note can't be used</strong><span>{(<ErrorNotice error={data.problem} />)}</span></span>
        </header>
      </section>
    );
  }
  const words = KIND[data.kind] || (data.kind ? { ...BUILD, em: "Use this build", off: "" } : BUILD);
  const passing = data.checks.filter(check => check.basis === "observed" && check.ok === true).length;
  const gateOnly = data.checks.length > 0 && data.checks.every(check => check.basis === "gate-measured" || check.basis === "unavailable") && Boolean(data.gate);
  const changed = data.files.filter(file => !file.ok);
  const busy = Boolean(data.running || asking);
  const last = data.last?.build === data.build || data.running ? data.last : null;
  // A game, app or site that runs hidden needs a way to end it; only a build that replaces files goes "back to normal".
  const off = words.off || (last?.phase === "live" ? "End the hidden run" : "");
  const [phaseWords, phaseTone] = PHASE[data.running === "play" ? "switching" : data.running === "off" ? "restoring" : last?.phase] || [];
  const run = async action => {
    setAsking(action);
    await act(action);
    setAsking("");
  };
  const live = Boolean(data.live?.available);
  const blocked = data.inUse ? "The agent is using the game right now; Play opens when its run ends."
    : changed.length ? "The build changed after it was marked playable. Ask the chat to mark it again." : "";
  return (
    <section className={`nx-play${data.inUse ? " is-agent" : ""}`} aria-label="Play this build">
      <header className="nx-play-head">
        <span className="nx-play-mark"><Icon as={Gamepad2} size={17} /></span>
        <span className="nx-play-words">
          <em>{words.em}</em>
          <strong>{data.title}</strong>
          <span title={data.folder}>{data.build} · marked {since(data.markedAt)}</span>
        </span>
        {data.checks.length && !gateOnly ? (
          <span className={`nx-play-score${passing === data.checks.length ? " is-green" : ""}`} title="Only build-bound observations count. Agent reports do not count as passing checks.">
            <span><b>{passing}</b>/{data.checks.length}</span><i>observed passes</i>
          </span>
        ) : null}
      </header>
      <Picture sessionId={sessionId} data={data} control={control} live={live && !changed.length && data.running !== "off"}
        controlWords={data.inUse ? "Take over" : "Take control"} onControl={() => setControl(true)} />
      {data.gate ? (
        <p className={`nx-play-gate${data.gate.fresh ? (data.gate.green ? " is-green" : " is-red") : " is-stale"}`}
          title="Forge measured the real build in the chat's own run. Neyvia checks that this result and the files are unchanged; it did not watch the run itself.">
          <b>{data.gate.passed ?? "?"}/{data.gate.total ?? "?"}</b>
          <span>{data.gate.fresh ? `Forge gate ${data.gate.green ? "green" : "red"}${data.gate.draft ? " (draft)" : ""}` : "Forge gate result changed since it was marked"}
            {data.gate.measuredAt ? ` · measured ${since(Date.parse(data.gate.measuredAt) / 1000)}` : ""}</span>
        </p>
      ) : null}
      {data.notes.length ? (
        <div className="nx-play-new">
          <em>What's new</em>
          <ul>{data.notes.map(note => <li key={note}>{note}</li>)}</ul>
        </div>
      ) : null}
      {data.checks.length ? (
        <div className="nx-play-check-section">
        {data.checks.every(check => check.basis === "agent-reported") ? <em>Agent-reported checks</em>
          : gateOnly ? <em>Forge gate checks{data.gate.total > data.checks.length ? ` · ${data.checks.length} of ${data.gate.total}, red first` : ""}</em>
          : <em>Checks · evidence basis</em>}
        <ul className="nx-play-checks" aria-label="Checks">
          {data.checks.map((check, index) => {
            const observed = check.basis === "observed" && typeof check.ok === "boolean";
            const gated = check.basis === "gate-measured" && typeof check.reportedOk === "boolean";
            const status = observed ? (check.ok ? "Observed pass" : "Observed fail")
              : gated ? check.status
              : check.basis === "agent-reported" ? `Agent-reported · ${check.reportedOk === true ? "asserted pass" : check.reportedOk === false ? "asserted fail" : "unknown"}` : "Not verified";
            const tone = observed ? (check.ok ? "is-ok" : "is-open") : gated ? (check.reportedOk ? "is-gate" : "is-gate-red") : "is-open";
            return (
              <li key={`${index}:${check.name}`} className={tone} title={`${status}${check.note ? ` · ${check.note}` : ""}`}>
                <Icon as={observed ? (check.ok ? Check : X) : gated ? (check.reportedOk ? Check : X) : CircleHelp} size={11} />
                <span>{check.name}<small>{status}</small></span>
              </li>
            );
          })}
        </ul>
        </div>
      ) : null}
      {blocked ? <p className="nx-play-blocked"><Icon as={CircleAlert} size={13} />{blocked}</p> : null}
      {phaseWords ? (
        <p className={`nx-play-phase is-${phaseTone}`} role="status">
          {data.running ? <Spinner size={11} /> : null}<span>{phaseWords}{phaseTone === "red" && last?.said ? `: ${last.said.split(/\r?\n/).filter(Boolean).slice(-1)[0]}` : ""}</span>
        </p>
      ) : null}
      {error ? <p className="nx-play-phase is-red" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      <div className="nx-play-actions">
        {/* A build with a live view plays inside Neyvia first: hidden on the agent desktop, nothing on the owner's
            screen. Starting it on the owner's own screen stays possible, as the second choice. */}
        {live ? (
          <button type="button" className="is-primary" disabled={changed.length > 0 || data.running === "off"} onClick={() => setControl(true)}
            title={data.inUse ? "The agent is playing it now. Take over: your input wins while you play, and Return hands it back."
              : "Runs hidden on the agent desktop; you play it here with your controller, keyboard or mouse. Nothing opens on your screen."}>
            <Icon as={MousePointer2} size={13} />{data.inUse ? "Take over" : "Take control"}
          </button>
        ) : null}
        <button type="button" className={live ? "" : "is-primary"} disabled={busy || Boolean(blocked)} onClick={() => void run("play")}
          title={live ? "Start it on your own screen, outside Neyvia" : words.playTitle || (data.canLaunch ? "Check the files, switch this build on and start the game" : "Check the files and switch this build on")}>
          {asking === "play" || data.running === "play" ? <Spinner size={12} /> : <Icon as={Gamepad2} size={14} />}{live ? "On my screen" : words.play}
        </button>
        {off ? (
          <button type="button" disabled={busy || Boolean(data.inUse)} onClick={() => void run("off")} title={words.off ? "Put the original game files back" : "Stops the run you do not see on your screen"}>
            {asking === "off" || data.running === "off" ? <Spinner size={12} /> : <Icon as={RotateCcw} size={13} />}{off}
          </button>
        ) : null}
      </div>
      {control ? <NxLiveControl sessionId={sessionId} title={data.title} kind={data.kind === "app" || data.kind === "site" ? data.kind : "game"} onClose={handBack} /> : null}
    </section>
  );
}
