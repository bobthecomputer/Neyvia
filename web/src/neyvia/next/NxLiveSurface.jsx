import { useEffect, useRef, useState } from "react";

import { openLiveStream } from "./nxLive.js";
import "./nxLiveSurface.css";

// One live picture for everything Neyvia shows running hidden: an agent's browser tab while it works, the same tab when
// the owner takes it over, a game or an app window. Frames arrive as JPEG over one long request (nxLive.js), are decoded
// off the main thread (createImageBitmap) and drawn on a canvas once per display refresh, newest only. Nothing in React
// re-renders per frame. The picture pauses while it is hidden (another tab, scrolled away, a paused prop) and keeps its
// last frame on screen meanwhile; it reconnects by itself, asking `source` again, when it comes back or the stream ends.
//
//   <LiveSurface source={key | async ({ signal }) => key} paused={false} retry={true}
//     onInput={event => ...} input="click" | "pointer"
//     onStatus={({ state, fps, width, height, error, code }) => ...} frameRef={ref} label="Live picture of …">
//     {overlays, positioned in percent of the picture}
//   </LiveSurface>
//
// `onInput` gets { pointer: { type: "down" | "up" | "move" | "wheel", x, y (0..1 of the picture), button, buttons, dx, dy } }.
// useInputPump(send) turns those (and keys) into ordered requests with one in flight.

const RETRY_MS = [250, 800, 2000, 4000];

// Where a pointer lands on the picture (0..1). The canvas box has the picture's own aspect, so no letterbox math.
function onPicture(element, event, clamp = false) {
  const box = element.getBoundingClientRect();
  if (box.width <= 0 || box.height <= 0) return null;
  const x = (event.clientX - box.left) / box.width;
  const y = (event.clientY - box.top) / box.height;
  if (!clamp && (x < 0 || y < 0 || x > 1 || y > 1)) return null;
  const at = value => Math.round(Math.min(1, Math.max(0, value)) * 10000) / 10000;
  return { x: at(x), y: at(y) };
}

/** True while the element is on screen and the page is visible. */
function useVisible(ref) {
  const [visible, setVisible] = useState(() => typeof document === "undefined" || !document.hidden);
  useEffect(() => {
    const element = ref.current;
    let inView = true;
    const update = () => setVisible(!document.hidden && inView);
    const observer = typeof IntersectionObserver === "function" && element
      ? new IntersectionObserver(entries => { inView = entries.some(entry => entry.isIntersecting); update(); })
      : null;
    observer?.observe(element);
    document.addEventListener("visibilitychange", update);
    return () => { observer?.disconnect(); document.removeEventListener("visibilitychange", update); };
  }, [ref]);
  return visible;
}

export function LiveSurface({ source, paused = false, retry: again = true, onInput, input = "click", onStatus, frameRef, label = "Live picture", className = "", children, connect = openLiveStream }) {
  const box = useRef(null);
  const canvas = useRef(null);
  const visible = useVisible(box);
  const [size, setSize] = useState(null); // the picture's own size; set when it changes, never per frame
  const status = useRef({ state: "starting", fps: 0, width: 0, height: 0, error: "", code: "" });
  const report = useRef(onStatus);
  report.current = onStatus;
  const sourceRef = useRef(source);
  sourceRef.current = source;
  const sourceKey = typeof source === "function" ? "" : String(source || "");
  const running = !paused && visible && Boolean(source);

  const say = patch => {
    const next = { ...status.current, ...patch };
    if (Object.keys(next).every(name => next[name] === status.current[name])) return;
    status.current = next;
    report.current?.(next);
  };

  useEffect(() => {
    if (!running) { if (status.current.state === "live") say({ state: "paused", fps: 0 }); return undefined; }
    let live = true;
    let abort = null;
    let pending = null; let decoding = false; let latest = null; let drawn = null; let raf = 0; let retry = 0; let timer = 0;
    let painted = 0; let since = performance.now();
    const decode = async () => {
      if (decoding) return;
      decoding = true;
      while (pending && live) {
        const blob = pending; pending = null;
        try {
          const bitmap = await createImageBitmap(blob);
          if (!live) { bitmap.close(); break; }
          if (latest && latest !== drawn) latest.close();
          latest = bitmap;
        } catch { /* one bad frame; the next replaces it */ }
      }
      decoding = false;
    };
    const paint = () => {
      if (!live) return;
      const target = canvas.current;
      if (latest && latest !== drawn && target) {
        if (target.width !== latest.width || target.height !== latest.height) {
          target.width = latest.width; target.height = latest.height;
          setSize(current => (current?.width === latest.width && current?.height === latest.height ? current : { width: latest.width, height: latest.height }));
        }
        target.getContext("2d", { alpha: false }).drawImage(latest, 0, 0);
        if (drawn) drawn.close();
        drawn = latest; painted += 1;
        if (status.current.state !== "live") say({ state: "live", error: "", code: "", width: latest.width, height: latest.height });
      }
      const now = performance.now();
      if (now - since >= 500) {
        say({ fps: Math.round((painted * 1000) / (now - since)) });
        painted = 0; since = now;
      }
      raf = requestAnimationFrame(paint);
    };
    const open = async () => {
      abort = new AbortController();
      let why = "";
      try {
        const current = sourceRef.current;
        const key = typeof current === "function" ? await current({ signal: abort.signal }) : current;
        if (!live) return;
        if (!key) throw new Error("The live picture is not ready yet.");
        why = await connect(key, {
          signal: abort.signal,
          onFrame: frame => {
            retry = 0;
            if (frameRef) frameRef.current = frame;
            pending = frame.blob; void decode();
          },
        });
      } catch (failure) {
        if (!live || failure?.name === "AbortError") return;
        why = failure?.message || "The live picture could not start.";
        say({ state: status.current.state === "live" ? "live" : "error", error: why, code: failure?.code || "" });
      }
      if (!live) return;
      if (!again) { say({ state: "ended", fps: 0, error: why || "The live picture stopped." }); return; }
      // The stream ended (the source stopped, the service restarted, the page went away): ask the source again.
      if (why) say({ error: why });
      timer = setTimeout(() => { if (live) void open(); }, RETRY_MS[Math.min(retry, RETRY_MS.length - 1)]);
      retry += 1;
    };
    raf = requestAnimationFrame(paint);
    void open();
    return () => {
      live = false;
      abort?.abort();
      clearTimeout(timer);
      cancelAnimationFrame(raf);
      // The canvas keeps the last picture it drew; only the decoded bitmaps go.
      if (latest && latest !== drawn) latest.close();
      drawn?.close();
    };
  }, [running, sourceKey, connect, again]); // eslint-disable-line react-hooks/exhaustive-deps

  const send = useRef(onInput);
  send.current = onInput;
  const pressed = useRef(null);
  const pointer = type => event => {
    if (!send.current || !size) return;
    if (input === "click" && type === "move") return;
    const dragging = (event.buttons ?? 0) !== 0 || type === "up";
    const at = onPicture(event.currentTarget, event, dragging);
    if (!at) return;
    if (type === "down") { try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* no capture for this pointer */ } }
    const step = { pointer: { type, ...at, button: event.button ?? 0, buttons: event.buttons ?? 0 } };
    // A click only: the press waits for its release, so both go to the page in one request (one round trip, not two).
    if (input === "click" && type === "down") { pressed.current = step; return; }
    if (input === "click" && pressed.current) { send.current(pressed.current); pressed.current = null; }
    send.current(step);
  };
  const wheel = event => {
    if (!send.current || !size || input !== "pointer") return;
    const at = onPicture(event.currentTarget, event);
    if (at) send.current({ pointer: { type: "wheel", ...at, dx: Math.round(event.deltaX), dy: Math.round(event.deltaY), button: 0, buttons: 0 } });
  };

  const ratio = size ? size.width / size.height : 16 / 10;
  return (
    <div ref={box} className={`nx-ls${size ? " is-shown" : ""}${onInput ? " is-input" : ""} ${className}`}>
      <div className="nx-ls-pic" style={{ "--nx-ls-ratio": ratio, aspectRatio: `${size?.width || 16} / ${size?.height || 10}` }}
        onPointerDown={pointer("down")} onPointerUp={pointer("up")} onPointerMove={input === "pointer" ? pointer("move") : undefined}
        onWheel={input === "pointer" ? wheel : undefined} onContextMenu={onInput ? event => event.preventDefault() : undefined}>
        <canvas ref={canvas} width={16} height={10} role="img" aria-label={label} />
        {size ? children : null}
      </div>
    </div>
  );
}

/**
 * Ordered input for a live source: `push(event)` sends at the end of the current task (events pushed together, such as
 * a press and its release, share one request), one request in flight; what arrives meanwhile goes in the next request
 * (of a run of pointer moves, only the newest). `send(events)` returns the source's reply.
 */
export function useInputPump(send, { onReply } = {}) {
  const queue = useRef([]);
  const busy = useRef(false);
  const target = useRef(send);
  target.current = send;
  const reply = useRef(onReply);
  reply.current = onReply;
  const pushRef = useRef(null);
  if (!pushRef.current) {
    const flush = () => {
      if (busy.current || !queue.current.length || !target.current) return;
      const events = queue.current.splice(0, 32);
      busy.current = true;
      Promise.resolve(target.current(events)).then(result => reply.current?.(result), failure => reply.current?.({ error: failure?.message || String(failure) }))
        .finally(() => { busy.current = false; flush(); });
    };
    pushRef.current = event => {
      const last = queue.current[queue.current.length - 1];
      if (event?.pointer?.type === "move" && last?.pointer?.type === "move") queue.current.pop();
      queue.current.push(event);
      queueMicrotask(flush);
    };
  }
  return pushRef.current;
}
