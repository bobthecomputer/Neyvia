import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Gamepad2, MousePointer2, Pause, Play } from "lucide-react";

import { loadStrip, watchLive } from "./nxPlayStrip.js";
import { CloseButton, Icon, Spinner, useFocusTrap } from "./nxPrimitives.jsx";

// The picture on the play card (NxPlayPanel.jsx) and its full view. One canvas, three sources:
// - live: the build runs hidden on the agent desktop and its live view is open (live_view.py): newest frame, drawn on
//   the next display refresh, watch only (no input is sent, so whoever is playing keeps control);
// - strip: the most recent run, a few seconds of frames (play_recent.py), played back on demand;
// - still: one frame, swapped only once the next one has decoded.
// A canvas keeps showing its last frame until the next is drawn, so nothing ever blinks between frames.

const HOLD_LAST_MS = 1200;  // the strip rests on its last frame before it loops
const STRIP_TARGET_MS = 8000; // a longer run plays as a time-lapse this long
const MIN_STEP_MS = 60;
const MAX_STEP_MS = 1500;

/** True while the window is shown; streams and players stop when it is hidden. */
export function useShown() {
  const [shown, setShown] = useState(() => !document.hidden);
  useEffect(() => {
    const update = () => setShown(!document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return shown;
}

function draw(canvas, bitmap) {
  if (!canvas || !bitmap) return;
  if (canvas.width !== bitmap.width || canvas.height !== bitmap.height) { canvas.width = bitmap.width; canvas.height = bitmap.height; }
  canvas.getContext("2d").drawImage(bitmap, 0, 0);
}

/** The strip's frames, fetched once per run (summary.id) and kept while the next run's frames load. */
export function useStrip(sessionId, summary, enabled = true) {
  const id = summary?.id || "";
  const [strip, setStrip] = useState({ id: "", frames: [], loading: false, error: "" });
  useEffect(() => {
    if (!enabled || !id || !sessionId) return undefined;
    const abort = new AbortController();
    setStrip(current => ({ ...current, loading: true, error: "" }));
    let poster = null;
    loadStrip(sessionId, {
      signal: abort.signal,
      // The newest frame comes first: show it as soon as it lands, as a one-frame strip, before the rest of the run.
      onFrame: frame => { if (!poster) { poster = frame; setStrip(current => (current.id === id ? current : { id: `${id}:poster`, frames: [frame], loading: true, error: "" })); } },
    }).then(frames => {
      if (!abort.signal.aborted) setStrip({ id, frames: frames.filter(Boolean), loading: false, error: "" });
    }, failure => {
      if (!abort.signal.aborted) setStrip(current => ({ ...current, loading: false, error: failure?.message || "The last run could not be loaded." }));
    });
    return () => abort.abort();
  }, [sessionId, id, enabled]);
  return strip;
}

/** How long each frame of a strip shows, so a long run plays as a short time-lapse and a short one in real time. */
export function stripTiming(frames) {
  const span = frames.length > 1 ? frames[frames.length - 1].t - frames[0].t : 0;
  const factor = span > STRIP_TARGET_MS ? span / STRIP_TARGET_MS : 1;
  const steps = frames.map((frame, index) => {
    const next = frames[index + 1];
    if (!next) return HOLD_LAST_MS;
    return Math.min(MAX_STEP_MS, Math.max(MIN_STEP_MS, (next.t - frame.t) / factor));
  });
  return { factor, steps, seconds: span / 1000 };
}

function LiveCanvas({ sessionId, onFps, onEnded, onReady }) {
  const canvas = useRef(null);
  useEffect(() => {
    let live = true; let pending = null; let decoding = false; let latest = null; let raf = 0;
    let painted = 0; let since = performance.now(); const opened = performance.now();
    const abort = new AbortController();
    const decode = async () => {
      if (decoding) return;
      decoding = true;
      while (pending && live) {
        const blob = pending; pending = null;
        try {
          const bitmap = await createImageBitmap(blob);
          if (!live) { bitmap.close(); break; }
          latest?.close(); latest = bitmap;
        } catch { /* one bad frame; the next replaces it */ }
      }
      decoding = false;
    };
    const paint = () => {
      if (!live) return;
      if (latest) {
        draw(canvas.current, latest);
        latest.close(); latest = null; painted += 1;
        if (painted === 1 && canvas.current) { canvas.current.dataset.readyMs = String(Math.round(performance.now() - opened)); onReady?.(); }
      }
      const now = performance.now();
      if (now - since >= 1000) { onFps?.(Math.round((painted * 1000) / (now - since))); painted = 0; since = now; }
      raf = requestAnimationFrame(paint);
    };
    raf = requestAnimationFrame(paint);
    watchLive(sessionId, { signal: abort.signal, onFrame: frame => { pending = frame.blob; void decode(); } })
      .then(why => { if (live) onEnded?.(why || ""); }, failure => { if (live) onEnded?.(failure?.message || "The live picture stopped."); });
    return () => { live = false; abort.abort(); cancelAnimationFrame(raf); latest?.close(); };
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps -- callbacks are read live; a new one must not restart the stream
  return <canvas ref={canvas} className="nx-play-canvas" />;
}

function StripCanvas({ frames, at, playing, onAt, onReady }) {
  const canvas = useRef(null);
  const timing = useMemo(() => stripTiming(frames), [frames]);
  const opened = useRef(performance.now());
  // Draw the frame at `at` once it has decoded; the previous one stays until then.
  useEffect(() => {
    const frame = frames[at];
    if (!frame) return undefined;
    let live = true;
    createImageBitmap(frame.blob).then(bitmap => {
      if (!live) { bitmap.close(); return; }
      draw(canvas.current, bitmap); bitmap.close();
      if (canvas.current && !canvas.current.dataset.readyMs) { canvas.current.dataset.readyMs = String(Math.round(performance.now() - opened.current)); onReady?.(); }
    }, () => {});
    return () => { live = false; };
  }, [frames, at]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!playing || frames.length < 2) return undefined;
    const timer = setTimeout(() => onAt((at + 1) % frames.length), timing.steps[at] ?? 200);
    return () => clearTimeout(timer);
  }, [playing, at, frames, timing, onAt]);
  return <canvas ref={canvas} className="nx-play-canvas" />;
}

/** One image, replaced only after the next has decoded: the old frame stays on screen meanwhile. */
function StillImage({ src, alt }) {
  const [shown, setShown] = useState(src);
  useEffect(() => {
    if (!src || src === shown) return undefined;
    let live = true;
    const next = new Image();
    next.src = src;
    next.decode().then(() => { if (live) setShown(src); }, () => { if (live) setShown(src); });
    return () => { live = false; };
  }, [src, shown]);
  return shown ? <img src={shown} alt={alt} /> : <Spinner size={14} />;
}

/** The picture itself; `mode` is live | strip | still | empty. */
export function PlayPicture({ sessionId, mode, strip, still, alt, at, playing, onAt, onFps, onEnded, onReady }) {
  if (mode === "live") return <LiveCanvas sessionId={sessionId} onFps={onFps} onEnded={onEnded} onReady={onReady} />;
  if (mode === "strip" && strip.frames.length) return <StripCanvas frames={strip.frames} at={Math.min(at, strip.frames.length - 1)} playing={playing} onAt={onAt} onReady={onReady} />;
  if (still) return <StillImage src={still} alt={alt} />;
  return <span className="nx-play-empty"><Icon as={Gamepad2} size={22} /><span>No game frame yet</span></span>;
}

/** The full view: the same picture, big, with the strip's player and Take control. Opens on frames already loaded. */
export function PlayFullView({ sessionId, mode, strip, still, label, detail, canControl, controlWords, onControl, onClose }) {
  const box = useRef(null);
  const [at, setAt] = useState(() => Math.max(0, strip.frames.length - 1));
  const [playing, setPlaying] = useState(mode === "strip" && strip.frames.length > 1);
  const [fps, setFps] = useState(0);
  const [ended, setEnded] = useState("");
  const timing = useMemo(() => stripTiming(strip.frames), [strip.frames]);
  useFocusTrap(box, true);
  useEffect(() => { box.current?.focus(); }, []);
  useEffect(() => {
    const onKey = event => {
      if (event.key === "Escape") { event.preventDefault(); onClose(); }
      else if (event.key === " " && mode === "strip") { event.preventDefault(); setPlaying(value => !value); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mode, onClose]);
  const start = strip.frames.length ? strip.frames[0].t : 0;
  const when = strip.frames[at] ? Math.max(0, (strip.frames[at].t - start) / 1000) : 0;
  return createPortal(
    <div ref={box} className="nx-play-full" role="dialog" aria-modal="true" aria-label={label} tabIndex={-1} onClick={onClose}>
      <div className="nx-play-full-stage" onClick={event => event.stopPropagation()}>
        <PlayPicture sessionId={sessionId} mode={mode} strip={strip} still={still} alt={label} at={at} playing={playing}
          onAt={setAt} onFps={setFps} onEnded={setEnded} />
      </div>
      <div className="nx-play-full-bar" onClick={event => event.stopPropagation()}>
        <span className="nx-play-full-words">
          <strong>{mode === "live" ? `${label}${fps ? ` · ${fps} fps here` : ""}` : label}</strong>
          {ended && mode === "live" ? <span>{ended}</span> : detail ? <span>{detail}</span> : null}
        </span>
        {mode === "strip" && strip.frames.length > 1 ? (
          <span className="nx-play-full-player">
            <button type="button" onClick={() => setPlaying(value => !value)} aria-label={playing ? "Pause" : "Play"} title={playing ? "Pause (Space)" : "Play (Space)"}>
              <Icon as={playing ? Pause : Play} size={14} />
            </button>
            <input type="range" min={0} max={strip.frames.length - 1} value={at} aria-label="Frame"
              onChange={event => { setPlaying(false); setAt(Number(event.target.value)); }} />
            <span className="nx-play-full-time">
              {when.toFixed(when < 10 ? 1 : 0)} s{timing.factor > 1.5 ? ` · time-lapse ×${Math.round(timing.factor)}` : ""}
            </span>
          </span>
        ) : null}
        {canControl ? (
          <button type="button" className="is-primary" onClick={onControl}><Icon as={MousePointer2} size={13} />{controlWords}</button>
        ) : null}
        <CloseButton size="md" className="nx-play-full-close" onClick={onClose} label="Close" />
      </div>
    </div>,
    document.querySelector(".nx") || document.body,
  );
}
