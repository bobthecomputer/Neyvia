import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useWatchRegion } from "./useWatchRegion.js";
import { NxReading } from "./NxReading.jsx";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  AppWindow, BookOpen, Check, Gamepad2, Hand, Keyboard, Layers, MonitorPlay, MonitorUp, MousePointer2, Plus, Power, ScanEye, ScanText, ShieldCheck, TriangleAlert, X,
} from "lucide-react";

import { ProviderMark } from "./ProviderMark.jsx";
import { LayaDriveSteps } from "./NxLayaDrive.jsx";
import { NxLiveControl } from "./NxLiveControl.jsx";
import { PaneMessage } from "./NxFilePane.jsx";
import { cuaClient, isMissing, openInPreview, switchToDemoDriver } from "./nxCuaApi.js";
import {
  agentName, boxStyle, effectLabel, elementAt, entryText, guardLine, isYou, keyToInput, mergeLog, pickSession, refusalText, toCapture, wheelToScroll,
} from "./nxCuaModel.js";
import { Button, CloseButton, Icon, IconButton, Kbd, Popover, Segmented, Spinner, StatusDot } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import { PaneRefused, usePaneObservation } from "./NxPaneObserver.jsx";
import "./nxPreview.css";
import { useFrameImage } from "./useFrameImage.js";
import { LiveSurface } from "./NxLiveSurface.jsx";
import { connectCuaLive, cuaLiveKey } from "./nxCuaLive.js";
import { previewKey, previewText, usePreviewInput } from "./nxPreviewInput.js";
import "./nxPreviewLive.css";
import { SideLine } from "./NxSideLine.jsx";

// pane.show {kind: "preview"}: the live view of an app an agent is driving through the computer-use
// driver (plan 15 T16; contract in plans/15-handoff.md "## T16"). The window streams from the
// driver, the element the agent is about to act on is outlined, and one log shows the agent's
// actions and Paul's. Paul uses the app right here (click, type, scroll): his input goes to the
// background window through the same driver, without taking focus from what he is doing, and
// the agent sees it on its next step. Take over pauses the agent; Give back hands it a note.

const DOUBLE_CLICK_MS = 500; // a second click this soon, close by, is a double-click (the first went at once)
const FOCUS_SHOW_MS = 2400;
const REPORT_EVERY_MS = 1000; // frames stream fast; the observation follows them once a second
const TREE_EVERY_MS = 1500; // the element tree is read again this long after the last read came back
const TREE_KEEP_MS = 5000; // a partial read doesn't replace a complete one younger than this
const SESSIONS_EVERY_MS = 5000; // the stream carries only the shown session: other sessions (a new app) are read this often
// Why a session has no live picture although it was not ended (plain words for the Preview banner).
const STOPPED_WHY = {
  driver_unavailable: "Computer use stopped: the hidden-desktop driver closed, so there is no live picture.",
  backend_restarted: "Computer use stopped when Neyvia restarted, so there is no live picture.",
  program_closed: "The app this session opened has closed, so there is no live picture.",
};

/** The driver's state for this pane: sessions, the shown session's frames, focus and log. */
function useCuaLive(target) {
  const [client, setClient] = useState(null);
  const [status, setStatus] = useState("loading"); // loading | ready | missing | error
  const [error, setError] = useState("");
  const [driver, setDriver] = useState(null);
  const [guardTripped, setGuardTripped] = useState(false);
  const [sessions, setSessions] = useState([]);
  const [chosen, setChosen] = useState(target || "");
  const [frames, setFrames] = useState({});
  const [focus, setFocus] = useState(null);
  const [log, setLog] = useState([]);
  const [stream, setStream] = useState("connecting");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => { setChosen(target || ""); }, [target]);

  // The event stream starts as soon as the client is known, alongside the state read (it sends every session first),
  // so the window shows without waiting for one before the other.
  useEffect(() => {
    let alive = true;
    setStatus("loading");
    (async () => {
      try {
        const next = await cuaClient();
        if (!alive) return;
        setClient(next);
        const state = await next.state("");
        if (!alive) return;
        setDriver(state.driver || null);
        setGuardTripped(state.agentDesktop?.guard?.tripped === true);
        setSessions(current => {
          const fresh = state.sessions || [];
          return [...fresh.map(row => current.find(seen => seen.id === row.id) || row), ...current.filter(seen => !fresh.some(row => row.id === seen.id))];
        });
        setStatus("ready");
      } catch (failure) {
        if (!alive) return;
        setStatus(isMissing(failure) ? "missing" : "error");
        setError(failure?.message || "The computer-use driver could not be read.");
      }
    })();
    return () => { alive = false; };
  }, [attempt]);

  const session = useMemo(() => pickSession(sessions, chosen), [sessions, chosen]);
  const sessionId = session?.id || "";
  const watched = sessionId || chosen || "";
  const watchedRef = useRef(watched);
  watchedRef.current = watched;

  // The stream follows the shown session only, so an app the agent opens meanwhile (a new session) was never seen:
  // the pane stayed on an ended session while the agent worked in another app. Read the session list now and then;
  // the shown session keeps its streamed copy.
  useEffect(() => {
    if (!client || status !== "ready") return undefined;
    const timer = setInterval(async () => {
      if (document.hidden) return;
      try {
        const state = await client.state("");
        setGuardTripped(state.agentDesktop?.guard?.tripped === true);
        setSessions(current => {
          const fresh = state.sessions || [];
          return [...fresh.map(row => (row.id === watchedRef.current ? current.find(seen => seen.id === row.id) || row : row)),
            ...current.filter(seen => !fresh.some(row => row.id === seen.id))];
        });
      } catch { /* the stream state already says when the service is unreachable */ }
    }, SESSIONS_EVERY_MS);
    return () => clearInterval(timer);
  }, [client, status]);

  // One stream for the shown session (all sessions while there is none, to notice a new one).
  useEffect(() => {
    if (!client || status === "missing" || status === "error") return undefined;
    setLog([]);
    setFrames({});
    setFocus(null);
    return client.subscribe(watched, {
      onState: setStream,
      onEvent: event => {
        const { type, data } = event;
        if (type === "session" && data?.id) {
          setSessions(current => (current.some(row => row.id === data.id) ? current.map(row => (row.id === data.id ? data : row)) : [...current, data]));
        } else if (event.sessionId && watched && event.sessionId !== watched) {
          // another session's frame or log: not shown here
        } else if (type === "frame" && data) {
          setFrames(current => (current[data.windowId]?.seq >= data.seq ? current : { ...current, [data.windowId]: data }));
        } else if (type === "focus" && data) {
          setFocus({ ...data, shownAt: Date.now() });
        } else if ((type === "log" || type === "postcheck") && data?.id) {
          setLog(current => mergeLog(current, data));
        }
      },
    });
  }, [client, status === "missing" || status === "error", watched]); // eslint-disable-line react-hooks/exhaustive-deps

  const call = useCallback(async (op, args = {}) => {
    const result = await client.call(op, { sessionId, ...args });
    if (result && result.id && Array.isArray(result.windows)) setSessions(current => current.map(row => (row.id === result.id ? result : row)));
    return result;
  }, [client, sessionId]);

  return {
    client, status, error, driver, guardTripped, sessions, session, frames, focus, log, stream, call, choose: setChosen,
    retry: () => setAttempt(value => value + 1),
    setFocus,
  };
}

/** The helper isn't set up: say so in plain words and offer the one action that fixes it.
 * The technical route (file names, script, folder) stays folded under Details. */
function DriverSetup({ live }) {
  const driver = live.driver || {};
  const [install, setInstall] = useState(driver.install || { state: "idle" });
  const [problem, setProblem] = useState("");
  const running = install.state === "running";
  const failed = install.state === "failed" ? install.error : problem;
  const canInstall = Boolean(driver.setup?.canInstall);
  const { client, retry } = live;
  // While the helper is being set up, read its progress quietly every two seconds (no reload
  // flicker); once it verifies, the pane reloads into its normal view by itself.
  useEffect(() => {
    if (!running || !client) return undefined;
    const timer = setInterval(async () => {
      try {
        const next = (await client.state(""))?.driver || {};
        if (next.available) retry(); else setInstall(next.install || { state: "idle" });
      } catch { /* keep the last state; the next tick tries again */ }
    }, 2000);
    return () => clearInterval(timer);
  }, [running, client, retry]);
  const start = async () => {
    setProblem(""); setInstall({ state: "running" });
    try { const result = await client.call("install_driver", {}); if (result?.install?.state === "done") retry(); else if (result?.install) setInstall(result.install); }
    catch (failure) { setInstall({ state: "idle" }); setProblem(failure?.message || "The helper couldn't be set up."); }
  };
  return (
    <div className="nx-pv-idle nx-pv-setup" data-driver-state={running ? "installing" : failed ? "failed" : driver.code || "missing"}>
      <PaneRefused reason={driver.reason || "The screen-control helper isn't set up on this PC yet."} />
      {/* What this view is for: an app window an agent is driving, its cursor and the control it is about to use. */}
      <div className="nx-pv-idle-art" aria-hidden="true">
        <span className="nx-pv-idle-win"><i /><i /><i /><b /><b /><b className="is-target" /></span>
        <span className="nx-pv-idle-cursor" />
      </div>
      <strong>Watch agents use apps, live</strong>
      <p>When an agent uses an app on this PC, you see it here, follow every click and can take over.</p>
      <p className="nx-pv-setup-why">
        {running ? "Setting up the screen-control helper. This takes a moment…"
          : canInstall ? `This needs Neyvia's screen-control helper (${driver.setup.sizeMb || 31} MB, open source). It stays inside Neyvia: nothing is installed system-wide.`
            : driver.reason || "The screen-control helper isn't ready on this PC."}
      </p>
      {failed ? <p className="nx-pv-setup-problem" role="alert"><Icon as={TriangleAlert} size={13} />{failed}</p> : null}
      <div className="nx-pv-idle-actions">
        {canInstall ? (
          <Button variant="primary" onClick={start} disabled={running}>{running ? <><Spinner size={13} /> Setting up…</> : failed ? "Try again" : "Set up the helper"}</Button>
        ) : null}
        <Button variant={canInstall ? "ghost" : "primary"} onClick={retry} disabled={running}>Check again</Button>
      </div>
      {driver.detail ? (
        <details className="nx-pv-setup-details">
          <DisclosureSummary>Details</DisclosureSummary>
          <p>{driver.detail}</p>
        </details>
      ) : null}
    </div>
  );
}

/**
 * Paul's input to the window, in order, one request in flight. It goes the moment it happens; what comes while a
 * request is out waits for the next one, and only text typed in a row and wheel turns in a row merge there (they mean
 * the same once joined). Clicks, keys and drags never merge.
 */
function useInputQueue(deliver) {
  const state = useRef({ queue: [], busy: false });
  const target = useRef(deliver);
  target.current = deliver;
  return useMemo(() => {
    const flush = () => {
      const current = state.current;
      if (current.busy || !current.queue.length) return;
      const next = current.queue.shift();
      current.busy = true;
      Promise.resolve().then(() => target.current(next)).catch(() => {}).finally(() => { current.busy = false; flush(); });
    };
    return item => {
      const current = state.current;
      const last = current.queue[current.queue.length - 1];
      if (last && item.kind === "type_text" && last.kind === "type_text") last.args = { ...last.args, text: (last.args.text + item.args.text).slice(0, 5000) };
      else if (last && item.kind === "wheel" && last.kind === "wheel") last.args = { ...item.args, dx: last.args.dx + item.args.dx, dy: last.args.dy + item.args.dy };
      else current.queue.push(item);
      flush();
    };
  }, []);
}

/** Element boxes in picture pixels. An inspection (no picture) gives screen bounds; its root is the window itself. */
function inPicture(elements, width) {
  const root = (elements || []).find(element => element.depth === 0 && element.frame?.width) || null;
  const scale = root && width ? width / root.frame.width : 1;
  return (elements || []).map(element => (element.screenshot_frame || !element.frame || !root ? element : {
    ...element,
    screenshot_frame: { x: (element.frame.x - root.frame.x) * scale, y: (element.frame.y - root.frame.y) * scale, w: element.frame.width * scale, h: element.frame.height * scale },
  }));
}

/** The window itself: Paul's mouse, wheel and keys go to it through the driver. */
/** The windows of the shown session worth placing on the desktop view: on screen, allowed, real size. Untitled tiny
 * helper windows (Edge keeps several) are left out, as in the window tabs. */
function placedWindows(windows) {
  const seen = new Set();
  return windows.filter(row => row.allowed && !row.minimized && row.is_on_screen !== false && row.bounds
    && row.bounds.width > 80 && row.bounds.height > 40).filter(row => {
    // An installer keeps an invisible twin of its window (same title, same rectangle): show and capture it once.
    const key = `${row.title}|${row.bounds.x},${row.bounds.y},${row.bounds.width},${row.bounds.height}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** A window's tab name: the app's name, and what tells it apart when the app has several windows (its own title, or
 * "dialog" for a smaller window with the same title, like an installer's "Are you sure?"). */
function windowLabel(row, rows) {
  const same = rows.filter(other => other.app_name === row.app_name);
  if (same.length < 2) return row.app_name;
  if (same.some(other => other.title !== row.title) && row.title) return `${row.app_name} · ${row.title.length > 28 ? `${row.title.slice(0, 27)}…` : row.title}`;
  const area = value => (value.bounds ? value.bounds.width * value.bounds.height : 0);
  return area(row) < Math.max(...same.map(area)) ? `${row.app_name} · dialog` : row.app_name;
}

/** An app's windows as they are on Neyvia's hidden desktop: each one live at its real position and size, scaled
 * together, the topmost on top (the driver lists windows top first). A dialog sits over its app where it really is,
 * not as a separate small picture. Clicks and keys go to the window under the pointer. */
function Desktop({ rows, selectedId, onSelect, renderWindow }) {
  const box = useRef(null);
  const [size, setSize] = useState(null);
  const multiple = rows.length > 1;
  useLayoutEffect(() => {
    const element = box.current;
    if (!multiple || !element) return undefined;
    const measure = () => setSize({ width: Math.max(0, element.clientWidth - 24), height: Math.max(0, element.clientHeight - 24) });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [multiple]);
  // Keep the focused canvas and its input queue mounted when Chrome opens or
  // dismisses a suggestion. Only the layout changes between one and many windows.
  const contents = { display: "contents" };
  const left = multiple ? Math.min(...rows.map(row => row.bounds.x)) : 0;
  const top = multiple ? Math.min(...rows.map(row => row.bounds.y)) : 0;
  const width = multiple ? Math.max(...rows.map(row => row.bounds.x + row.bounds.width)) - left : 0;
  const height = multiple ? Math.max(...rows.map(row => row.bounds.y + row.bounds.height)) - top : 0;
  const scale = size && width && height ? Math.min(size.width / width, size.height / height, 1.5) : 1;
  return (
    <div className={multiple ? "nx-pv-view nx-pv-desk" : undefined} style={multiple ? undefined : contents} ref={box}>
      <div className={multiple ? "nx-pv-desk-area" : undefined} style={multiple ? { width: width * scale, height: height * scale } : contents}>
        {rows.map((row, index) => (
          <div key={row?.window_id ?? "empty"} className={multiple ? `nx-pv-desk-win${row.window_id === selectedId ? " is-on" : ""}` : undefined}
            style={multiple ? { left: (row.bounds.x - left) * scale, top: (row.bounds.y - top) * scale, width: row.bounds.width * scale,
              height: row.bounds.height * scale, zIndex: rows.length - index } : contents}
            onPointerDownCapture={multiple ? () => onSelect(row.window_id) : undefined}>
            {renderWindow(row)}
          </div>
        ))}
      </div>
    </div>
  );
}

function Viewer({ live, windowRow, frame: incomingFrame, agent, showElements, onRetryForeground, onNotice, paused, compact = false }) {
  const { client, session, focus } = live;
  const canvas = useRef(null);
  const watchRegion = useWatchRegion(canvas);
  const viewer = useRef(null);
  const [available, setAvailable] = useState(null);
  const ended = session.status !== "active";
  // The live picture: one shared capture of the window on the service, drawn on a canvas (LiveSurface). The demo
  // driver, an ended session and a service from before the live stream use the single-picture path instead.
  const [liveOff, setLiveOff] = useState(false);
  const liveMode = Boolean(client && !client.demo && !liveOff && !ended);
  const [pic, setPic] = useState(null); // the live picture's size and state, changed only when they change
  const latest = useRef(null); // the newest live frame header: its seq names what Paul clicked on
  const legacy = useFrameImage(liveMode ? null : client, session.id, windowRow?.window_id, liveMode ? null : incomingFrame);
  const src = liveMode ? "" : legacy?.src || "";
  const frame = incomingFrame?.unavailable ? incomingFrame
    : liveMode ? (pic?.width ? { width: pic.width, height: pic.height, live: true } : null) : legacy?.frame;
  const [elements, setElements] = useState([]);
  const [hovered, setHovered] = useState(null);
  const [typing, setTyping] = useState(false);
  const [ripple, setRipple] = useState(null);
  const [treeTick, setTreeTick] = useState(0);
  const [, setTick] = useState(0);
  const pending = useRef({ down: null, click: null, move: 0, at: null });
  const windowId = windowRow?.window_id;
  const owner = isYou(session.control);
  const inputFailed = useCallback(() => {
    setTyping(false);
    pending.current.down = null;
    onNotice("Input stopped. Check the field, then click it again to continue.");
  }, [onNotice]);
  const direct = usePreviewInput(live.call, windowId,
    liveMode && owner && !paused && windowRow?.allowed && !windowRow.minimized && !frame?.unavailable, inputFailed);
  const observation = usePaneObservation();
  const frameRef = useRef(frame);
  frameRef.current = frame;
  const elementsRef = useRef(elements);
  elementsRef.current = elements;

  useEffect(() => { setPic(null); latest.current = null; setLiveOff(false); }, [session.id, windowId]);
  useEffect(() => {
    setTyping(false);
    pending.current.down = pending.current.click = null;
  }, [session.id, windowId, owner, paused]);
  const onLiveStatus = useCallback(next => {
    if (next.code === "live_unsupported") { setLiveOff(true); return; }
    setPic(current => (current?.width === next.width && current?.height === next.height && current?.state === next.state && current?.error === next.error
      ? current : { width: next.width, height: next.height, state: next.state, error: next.error }));
  }, []);

  const deliver = useCallback(async ({ kind, args, frameSeq, captureId }) => {
    let payload = { windowId, kind, ...args };
    if (kind === "wheel") {
      const scroll = wheelToScroll(args.dx, args.dy, args.mode);
      if (!scroll) return;
      payload = { windowId, kind: "scroll", ...scroll, x: args.x, y: args.y };
    }
    if (frameSeq != null) payload.frameSeq = frameSeq; else if (captureId) payload.captureId = captureId;
    try {
      const entry = await live.call("input", payload);
      if (entry?.result?.error?.code === "background_unavailable") onRetryForeground(payload);
    } catch { /* the log shows what the service answered */ }
    setTreeTick(value => value + 1); // the window changed: its element boxes are read again
  }, [windowId, live, onRetryForeground]);
  const queue = useInputQueue(deliver);
  const send = useCallback((kind, args) => {
    const shown = frameRef.current;
    if (ended || !shown || shown.unavailable) return;
    queue({ kind, args, frameSeq: liveMode ? latest.current?.seq ?? null : null, captureId: liveMode ? null : shown.captureId });
  }, [ended, liveMode, queue]);

  // Reading controls and showing their labels are both opt-in.
  const wantTree = showElements && !paused && !ended && windowId != null && Boolean(frame) && !frame?.unavailable;
  useEffect(() => {
    setElements([]);
    setHovered(null);
    pending.current.at = null;
  }, [wantTree, session.id, windowId]);
  useEffect(() => {
    if (!wantTree) return undefined;
    let alive = true;
    let timer = 0;
    let kept = { complete: false, at: 0 };
    const read = async () => {
      if (document.hidden) { timer = setTimeout(read, TREE_EVERY_MS); return; }
      try {
        const tree = liveMode ? await live.call("inspect", { windowId, max_elements: 256 }) : await live.call("snapshot", { windowId });
        // A read that ran out of time lists only part of the window: the last complete list stays for a few seconds.
        const complete = tree?.elements_complete !== false;
        if (alive && (complete || !kept.complete || Date.now() - kept.at > TREE_KEEP_MS)) {
          kept = { complete, at: Date.now() };
          setElements(Array.isArray(tree?.elements) ? inPicture(tree.elements, frameRef.current?.width) : []);
        }
      } catch { if (alive) setElements([]); }
      if (alive) timer = setTimeout(read, TREE_EVERY_MS);
    };
    timer = setTimeout(read, treeTick ? 250 : 0);
    return () => { alive = false; clearTimeout(timer); };
  }, [wantTree, windowId, liveMode, treeTick, liveMode ? 0 : frame?.seq]); // eslint-disable-line react-hooks/exhaustive-deps

  // Fade the agent's highlight after a moment.
  useEffect(() => {
    if (!focus) return undefined;
    const timer = setTimeout(() => setTick(value => value + 1), FOCUS_SHOW_MS + 50);
    return () => clearTimeout(timer);
  }, [focus]);

  // Use the viewer's actual content box. Embedded engines can resolve cq
  // units against a different container, clipping the native controls.
  useEffect(() => {
    const element = viewer.current;
    if (!element) return undefined;
    const inset = compact ? 0 : 24; // a placed window (Desktop) fills its box exactly
    const measure = () => setAvailable({ width: Math.max(0, element.clientWidth - inset), height: Math.max(0, element.clientHeight - inset) });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [compact]);
  const scale = available && frame?.width && frame?.height
    ? Math.min(available.width / frame.width, available.height / frame.height, compact ? Infinity : 1.5) : null;

  const point = event => toCapture(event.clientX, event.clientY, canvas.current?.getBoundingClientRect(), frameRef.current);
  const pointer = useCallback((type, at, event) => {
    const { width, height } = frameRef.current;
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? height : 1;
    direct({ pointer: { type, x: at.x / width, y: at.y / height, button: event.button, buttons: event.buttons,
      ...(type === "wheel" ? { dx: Math.round(event.deltaX * unit), dy: Math.round(event.deltaY * unit) } : {}) } });
  }, [direct]);

  const onPointerDown = event => {
    if (event.button !== 0 && event.button !== 2) return;
    const at = point(event);
    if (!at) return;
    canvas.current?.focus({ preventScroll: true });
    setTyping(true);
    pending.current.down = { ...at, button: event.button };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (direct) { pointer("down", at, event); return; }
    // Observe the window while the button is down; the click on release then goes straight to dispatch.
    if (liveMode && !ended) void live.call("prepare", { windowId }).catch(() => {});
  };
  const onPointerUp = event => {
    const state = pending.current;
    const down = state.down;
    state.down = null;
    if (!down) return;
    const at = point(event) || down;
    setRipple({ ...at, id: Date.now() });
    if (direct) { pointer("up", at, { button: down.button, buttons: event.buttons }); return; }
    if (down.button === 0 && Math.hypot(at.x - down.x, at.y - down.y) > 6) { send("drag", { x: down.x, y: down.y, to_x: at.x, to_y: at.y }); return; }
    if (down.button === 2) { send("right_click", { x: at.x, y: at.y }); return; }
    const now = performance.now();
    // The first click goes at once (a real click lands on press-and-release too); a second one close by in time and
    // place is the double-click.
    if (state.click && now - state.click.t < DOUBLE_CLICK_MS && Math.hypot(at.x - state.click.x, at.y - state.click.y) < 8) {
      state.click = null;
      send("double_click", { x: at.x, y: at.y });
      return;
    }
    state.click = { ...at, t: now };
    send("click", { x: at.x, y: at.y });
  };
  // Hover labels follow the pointer once per display refresh, and the view re-renders only when the control under it changes.
  const onPointerMove = event => {
    const state = pending.current;
    if (direct && state.down) {
      const at = point(event);
      if (at) pointer("move", at, event);
    }
    if (!wantTree) return;
    state.at = { clientX: event.clientX, clientY: event.clientY };
    if (state.move) return;
    state.move = requestAnimationFrame(() => {
      state.move = 0;
      const at = state.at && toCapture(state.at.clientX, state.at.clientY, canvas.current?.getBoundingClientRect(), frameRef.current);
      const next = at ? elementAt(elementsRef.current, at.x, at.y) : null;
      setHovered(current => (current === next ? current : next));
    });
  };
  useEffect(() => () => cancelAnimationFrame(pending.current.move), []);
  // A fresh element list: the label follows the control now under the (still) pointer.
  useEffect(() => {
    const at = pending.current.at && toCapture(pending.current.at.clientX, pending.current.at.clientY, canvas.current?.getBoundingClientRect(), frameRef.current);
    const next = at ? elementAt(elements, at.x, at.y) : null;
    setHovered(current => (current && next && current.nativeId === next.nativeId && current.label === next.label ? current : next));
  }, [elements]);

  // The wheel needs a non-passive listener to keep the pane itself from scrolling.
  useEffect(() => {
    const element = canvas.current;
    if (!element) return undefined;
    const onWheel = event => {
      event.preventDefault();
      const at = toCapture(event.clientX, event.clientY, element.getBoundingClientRect(), frameRef.current);
      if (at && direct) { pointer("wheel", at, event); return; }
      if (at) send("wheel", { dx: event.deltaX, dy: event.deltaY, mode: event.deltaMode, x: at.x, y: at.y });
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, [send, direct, pointer, Boolean(frame)]); // eslint-disable-line react-hooks/exhaustive-deps

  const onKeyDown = event => {
    if (event.ctrlKey && !event.altKey && event.key === "]") { event.preventDefault(); setTyping(false); return; }
    if (!typing) {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setTyping(true); }
      return;
    }
    if (direct) { previewKey(direct, event); return; }
    const input = keyToInput(event);
    if (!input) return;
    event.preventDefault();
    if (input.kind === "text") send("type_text", { text: input.text });
    else if (input.kind === "hotkey") send("hotkey", { keys: input.keys });
    else send("press_key", input.modifiers ? { key: input.key, modifiers: input.modifiers } : { key: input.key });
  };
  const onPaste = event => {
    if (!typing) return;
    const text = event.clipboardData?.getData("text/plain");
    if (!text) return;
    event.preventDefault();
    event.stopPropagation();
    if (direct) previewText(direct, text.slice(0, 5000));
    else send("type_text", { text: text.slice(0, 5000) });
  };

  const focusHere = focus && focus.windowId === windowId && (focus.phase === "about" || Date.now() - focus.shownAt < FOCUS_SHOW_MS) ? focus : null;
  const focusBox = focusHere?.element?.frame ? boxStyle(focusHere.element.frame, frame) : null;
  const focusPoint = focusHere?.point && frame ? { left: `${(focusHere.point.x / frame.width) * 100}%`, top: `${(focusHere.point.y / frame.height) * 100}%` } : null;
  const byYou = isYou(focusHere?.by);

  let blocked = null;
  if (ended) blocked = "This computer-use session has ended. Its recorded pictures are in History.";
  else if (!windowRow) blocked = session.windows?.length ? "Choose a window above." : "This session has no screen to show right now. Its recorded pictures are in History.";
  else if (!windowRow.allowed || frame?.unavailable === "not_allowed") blocked = `${windowRow.app_name} isn't on the allowed list, so it isn't shown or used.`;
  else if (frame?.unavailable === "minimized" || windowRow.minimized) blocked = `${windowRow.app_name} is minimized. The driver can't see a minimized window.`;
  else if (frame?.unavailable === "closed") blocked = `${windowRow.app_name} was closed.`;
  else if (frame?.unavailable === "protected") blocked = `${windowRow.app_name} protects its content from capture.`;
  else if (frame?.unavailable === "capture_unavailable") blocked = `Couldn't capture ${windowRow.app_name}. Try a fresh observation.`;
  else if (!liveMode && legacy?.error) blocked = legacy.error;
  else if (!liveMode && !frame) blocked = "Waiting for the first picture…";

  // Observation: the driver session's window and the frame this view really shows, at most once a second.
  const showing = !compact && !blocked && (liveMode ? pic?.state === "live" : Boolean(src)); // the Desktop reports once
  useEffect(() => {
    if (!showing) { observation.withdraw(); return undefined; }
    const report = () => {
      const shown = frameRef.current;
      void observation.report({
        runtimeId: `cua:${session.id}:${windowId}`.slice(0, 128),
        content: JSON.stringify({ app: windowRow.app_name, title: windowRow.title, live: liveMode, captureId: liveMode ? null : shown?.captureId ?? null,
          seq: liveMode ? latest.current?.seq ?? null : shown?.seq ?? null, width: shown?.width, height: shown?.height, src: liveMode ? "live" : src }),
      });
    };
    report();
    const timer = setInterval(report, REPORT_EVERY_MS);
    return () => clearInterval(timer);
  }, [observation, session.id, windowId, showing, liveMode, liveMode ? 0 : src]); // eslint-disable-line react-hooks/exhaustive-deps

  const waiting = liveMode && pic?.state !== "live" && !blocked;
  return (
    <NxReading as="div" reading={{ at: frame?.at }} source="preview" className={`nx-pv-view${compact ? " is-compact" : ""}${watchRegion.region ? " is-cropped" : ""}${watchRegion.picking ? " is-picking" : ""}`} ref={viewer} {...watchRegion.handlers}>
      {compact ? null : <div className="nx-watch-tools"><Button size="sm" onClick={watchRegion.pick}>Watch a part</Button>{watchRegion.region || watchRegion.picking ? <Button size="sm" onClick={watchRegion.reset}>Whole picture</Button> : null}{watchRegion.picking ? <span>Drag a box on the picture. Nothing is clicked in the app.</span> : null}</div>}
      {blocked ? (
        <div className="nx-pv-blocked">{!frame && !windowRow?.minimized && windowRow?.allowed ? <Spinner size={14} /> : <Icon as={AppWindow} size={18} />}<span>{blocked}</span></div>
      ) : (
        <div
          ref={canvas}
          className={`nx-pv-canvas${typing ? " is-typing" : ""}${ended ? " is-ended" : ""}${liveMode ? " is-live" : ""}`}
          style={frame?.width ? { ...watchRegion.style, "--pv-w": frame.width, "--pv-h": frame.height,
            ...(scale != null ? { width: frame.width * scale, height: frame.height * scale } : {}) } : undefined}
          tabIndex={0}
          data-nx-comment-target={`preview:${session.id}:${windowId}`} data-nx-comment-kind="image" data-nx-comment-label={windowRow.app_name}
          role="application"
          aria-roledescription="app window"
          aria-label={`${windowRow.app_name}: ${windowRow.title}. Click or press Enter to use it here; Control and right bracket to stop typing into it.`}
          onPointerDown={onPointerDown}
          onPointerUp={onPointerUp}
          onPointerMove={onPointerMove}
          onPointerCancel={event => { if (direct) onPointerUp(event); else pending.current.down = null; }}
          onPointerLeave={() => { pending.current.at = null; setHovered(null); }}
          onContextMenu={event => event.preventDefault()}
          onKeyDown={onKeyDown}
          onCompositionEnd={event => { if (typing && direct && event.data) previewText(direct, event.data); }}
          onPaste={onPaste}
          onBlur={() => setTyping(false)}
        >
          {liveMode ? (
            <LiveSurface source={cuaLiveKey(session.id, windowId)} connect={connectCuaLive} paused={paused} frameRef={latest}
              onStatus={onLiveStatus} label={`Live picture of ${windowRow.app_name}`} className="nx-pv-live" />
          ) : src ? <img src={src} alt="" draggable={false} /> : null}
          {waiting || (!liveMode && !src) ? (
            <span className="nx-pv-wait">{pic?.error && pic?.state === "error" ? <small className="nx-pv-wait-why">{(<ErrorNotice error={pic.error} />)} Trying again…</small> : <Spinner size={14} />}</span>
          ) : null}
          {watchRegion.draft ? <span className="nx-watch-selection" style={{ left: `${watchRegion.draft.x * 100}%`, top: `${watchRegion.draft.y * 100}%`, width: `${watchRegion.draft.w * 100}%`, height: `${watchRegion.draft.h * 100}%` }} /> : null}
          {showElements ? elements.map(element => {
            const style = boxStyle(element.screenshot_frame, frame);
            return style ? <span key={element.element_token || element.element_index} className="nx-pv-el" style={style} /> : null;
          }) : null}
          {wantTree && hovered && boxStyle(hovered.screenshot_frame, frame) ? (
            <span className="nx-pv-hover" style={boxStyle(hovered.screenshot_frame, frame)}>
              <span className="nx-pv-tag">{[hovered.role, hovered.label].filter(Boolean).join(" · ")}</span>
            </span>
          ) : null}
          {focusBox && (showElements || (!owner && !byYou)) ? (
            <span className={`nx-pv-focus is-${focusHere.phase}${byYou ? " is-you" : ""}`} style={focusBox}>
              <span className="nx-pv-tag">{byYou ? "You" : agent}{focusHere.element?.label ? ` · ${focusHere.element.label}` : ""}</span>
            </span>
          ) : null}
          {focusPoint && !byYou ? <span className={`nx-pv-cursor is-${focusHere.phase}`} style={focusPoint} /> : null}
          {ripple && frame ? <span key={ripple.id} className="nx-pv-ripple" style={{ left: `${(ripple.x / frame.width) * 100}%`, top: `${(ripple.y / frame.height) * 100}%` }} /> : null}
          {typing ? (
            <span className="nx-pv-typing"><Icon as={Keyboard} size={12} />Typing goes to {windowRow.app_name} · <Kbd>Ctrl</Kbd>+<Kbd>]</Kbd> to stop</span>
          ) : null}
        </div>
      )}
    </NxReading>
  );
}

function Who({ entry, owner }) {
  if (entry.by === "laya" || entry.decidedBy === "laya") return <span className="nx-pv-who is-laya" aria-label="LAYA">LAYA</span>;
  if (isYou(entry.by)) return <span className="nx-pv-who is-you" aria-label="You">You</span>;
  if (entry.by === "driver") return <span className="nx-pv-who is-driver" aria-label="Driver"><Icon as={ShieldCheck} size={12} /></span>;
  return <span className="nx-pv-who is-agent" aria-label={entry.who || "Agent"}><ProviderMark id={owner?.app === "claude-code" ? "claude" : owner?.app || "neyvia"} size={14} /></span>;
}

const time = value => { try { return new Date(value).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" }); } catch { return ""; } };

function ActivityLog({ log, session, agent, onApprove, onShow }) {
  const [filter, setFilter] = useState("all");
  const list = useRef(null);
  const shown = filter === "all" ? log : log.filter(entry => (filter === "you") === isYou(entry.by));
  const stick = useRef(true);
  useEffect(() => {
    const element = list.current;
    if (element && stick.current) element.scrollTop = element.scrollHeight;
  }, [shown.length, shown[shown.length - 1]?.status]);
  const pendingIds = new Set((session.approvals || []).map(row => row.id));
  // The guard's measured counts for the agent's actions; nothing when no action was measured (N5).
  const guard = useMemo(() => guardLine(log), [log]);
  return (
    <section className="nx-pv-log" aria-label="Activity">
      <header>
        <strong>Activity</strong>
        <Segmented size="sm" label="Show" value={filter} onChange={setFilter}
          options={[{ value: "all", label: "All" }, { value: "agent", label: agent }, { value: "you", label: "You" }]} />
      </header>
      {guard ? <p className="nx-pv-guard" role="status" title="Counted by Neyvia's guard on your desktop while the agent worked on its own"><Icon as={ShieldCheck} size={12} />{guard}</p> : null}
      <ol ref={list} className="nx-scroll" aria-live="polite" aria-relevant="additions"
        onScroll={event => { const element = event.currentTarget; stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 40; }}>
        {shown.length ? shown.map(entry => {
          const refusal = entry.result?.error?.code;
          const effect = entry.status === "ok" && entry.tool !== "note" && entry.tool !== "control" && entry.tool !== "allow" ? effectLabel(entry.result) : "";
          const pending = entry.status === "pending_approval" && (!entry.approvalId || pendingIds.has(entry.approvalId));
          return (
            <li key={entry.id} className={`nx-pv-entry is-${isYou(entry.by) ? "you" : entry.by} is-${entry.status}${entry.tool === "note" ? " is-note" : ""}`}>
              <Who entry={entry} owner={session.owner} />
              <div className="nx-pv-entry-main">
                <button type="button" className="nx-pv-entry-text" disabled={!entry.element} onClick={() => onShow(entry)}
                  title={entry.element ? "Show where this happened" : undefined}>{entryText(entry)}</button>
                <span className="nx-pv-entry-meta">
                  {[entry.app, effect, refusal ? refusalText(refusal) || refusal : entry.status === "failed" ? "failed" : entry.status === "denied" ? "you said no" : "", time(entry.at)].filter(Boolean).join(" · ")}
                </span>
                {entry.result?.technicalDetail ? <details className="nx-pv-entry-detail"><DisclosureSummary>Technical details</DisclosureSummary><span>{entry.result.technicalDetail}</span></details> : null}
                {pending && entry.approvalId ? (
                  <span className="nx-pv-entry-ask">
                    <Button size="sm" variant="primary" icon={Check} onClick={() => onApprove(entry.approvalId, "allow")}>Allow</Button>
                    <Button size="sm" icon={X} onClick={() => onApprove(entry.approvalId, "deny")}>Don't</Button>
                  </span>
                ) : null}
              </div>
            </li>
          );
        }) : <li className="nx-pv-log-empty">{filter === "you" ? "Nothing from you yet. Click or type in the window to use the app." : "Nothing yet."}</li>}
      </ol>
    </section>
  );
}

function AllowedApps({ session, call }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [apps, setApps] = useState(null);
  const [busy, setBusy] = useState("");
  const allowed = session.allow || [];
  const openPicker = async () => {
    setOpen(true);
    setApps(null);
    try {
      const result = await call("apps", {});
      setApps(Array.isArray(result?.apps) ? result.apps : Array.isArray(result) ? result : []);
    } catch { setApps([]); }
  };
  const change = async (app, name, on) => {
    setBusy(app);
    try { await call("allow", { app, name, allowed: on }); } catch { /* the session event shows the truth */ }
    setBusy("");
  };
  const processOf = app => app.process || app.aumid || app.bundle_id || app.name;
  const candidates = (apps || []).filter(app => !allowed.some(row => row.app === processOf(app)));
  return (
    <section className="nx-pv-apps" aria-label="Allowed apps">
      <header>
        <strong>Allowed apps</strong>
        <Button ref={anchor} size="sm" icon={Plus} onClick={openPicker} disabled={session.status === "ended"}>Allow an app</Button>
      </header>
      {allowed.length ? (
        <ul>
          {allowed.map(row => (
            <li key={row.app}>
              <Icon as={AppWindow} size={13} />
              <span title={row.app}>{row.name || row.app}</span>
              {row.by === "agent" ? <small>asked by the agent</small> : null}
              <CloseButton size="sm" label={`Remove ${row.name || row.app}`} loading={busy === row.app} onClick={() => change(row.app, row.name, false)} />
            </li>
          ))}
        </ul>
      ) : <p>No app yet. The agent can only see and use the apps listed here.</p>}
      {session.foregroundAvailable ? <label className="nx-pv-switch">
        <input type="checkbox" checked={Boolean(session.foreground)} disabled={session.status === "ended"}
          onChange={event => void call("foreground", { allowed: event.target.checked }).catch(() => {})} />
        <span>Let it bring a window to the front when it must</span>
      </label> : null}
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="top-end" width={260} label="Apps on this PC">
        <div className="nx-pv-picker">
          {apps == null ? <p><Spinner size={11} /> Looking at what's open…</p> : candidates.length ? candidates.map(app => (
            <button key={processOf(app)} type="button" onClick={() => { setOpen(false); void change(processOf(app), app.name, true); }}>
              <Icon as={AppWindow} size={13} /><span>{app.name}</span><small>{processOf(app)}</small>
            </button>
          )) : <p>Every open app is already allowed.</p>}
        </div>
      </Popover>
    </section>
  );
}

function GiveBack({ agent, onGive }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const give = () => { setOpen(false); onGive(note.trim()); setNote(""); };
  return (
    <>
      <Button ref={anchor} size="sm" variant="primary" icon={MonitorPlay} onClick={() => setOpen(value => !value)}>Give back</Button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="bottom-end" width={300} label="Give control back">
        <div className="nx-pv-give">
          <label htmlFor="nx-pv-note">Anything {agent} should know? <small>(optional)</small></label>
          <textarea id="nx-pv-note" data-autofocus rows={3} maxLength={1000} value={note} placeholder="I fixed the total, check the Save button next"
            onChange={event => setNote(event.target.value)}
            onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) give(); }} />
          <Button size="sm" variant="primary" onClick={give}>Give back to {agent}</Button>
        </div>
      </Popover>
    </>
  );
}

function Approvals({ session, agent, onApprove }) {
  const approvals = session.approvals || [];
  if (!approvals.length) return null;
  return approvals.map(row => (
    <div key={row.id} className="nx-fp-banner is-needs nx-pv-banner" role="alert">
      <Icon as={Hand} size={15} />
      <span>
        <strong>{row.kind === "session" ? `${agent} wants to use ${row.app || "an app"}.` : row.kind === "app" ? `${agent} wants to open ${row.app || "an app"}.` : `${agent} wants to:`}</strong>{" "}
        {row.kind === "action" ? row.summary : row.summary && row.kind !== "session" ? row.summary : ""}
      </span>
      <Button size="sm" variant="primary" icon={Check} onClick={() => onApprove(row.id, "allow")}>Allow</Button>
      <Button size="sm" icon={X} onClick={() => onApprove(row.id, "deny")}>Don't</Button>
    </div>
  ));
}

/** Paul's installed Steam games: one click runs the real game on the hidden desktop (Open in Preview), live here. */
function OpenGame({ call, onError, size }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [games, setGames] = useState(null);
  const [starting, setStarting] = useState("");
  const pick = async () => {
    setOpen(true);
    try { const result = await call("games", {}); setGames(result?.games || []); } catch (failure) { setGames([]); onError(failure?.message || ""); }
  };
  const start = async game => {
    setOpen(false);
    setStarting(game.name);
    try {
      const session = await openInPreview(game.path);
      os.showPane("preview", String(session.id));
    } catch (failure) { onError(failure?.message || `${game.name} couldn't start.`); }
    setStarting("");
  };
  return (
    <>
      <Button ref={anchor} size={size} icon={Gamepad2} onClick={pick} disabled={Boolean(starting)}
        title="Runs the real game on Neyvia's hidden desktop and shows it live here. Nothing opens on your screen.">
        {starting ? `Starting ${starting}…` : "Open a game…"}
      </Button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="bottom-start" width={280} label="Your Steam games">
        <div className="nx-pv-picker">
          {games == null ? <p><Spinner size={11} /> Reading your Steam library…</p> : games.length ? games.map(game => (
            <button key={game.appid} type="button" onClick={() => void start(game)}>
              <Icon as={Gamepad2} size={13} /><span>{game.name}</span>
            </button>
          )) : <p>No Steam games found on this PC.</p>}
        </div>
      </Popover>
    </>
  );
}

function StartSession({ chat, call, title, children }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [apps, setApps] = useState(null);
  const [error, setError] = useState("");
  const pick = async () => {
    setOpen(true);
    try { const result = await call("apps", {}); setApps(result?.apps || []); } catch (failure) { setApps([]); setError(failure?.message || ""); }
  };
  const start = async app => {
    setOpen(false);
    try { await call("open", { chatId: chat?.id || null, apps: [app.process || app.aumid || app.name] }); } catch (failure) { setError(failure?.message || "Couldn't start."); }
  };
  return (
    <PaneMessage icon={MonitorPlay} title={title} action={(
      <>
        <Button ref={anchor} variant="primary" icon={Plus} onClick={pick}>Let an agent use an app…</Button>
        <OpenGame call={call} onError={setError} />
        <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="bottom-start" width={260} label="Apps on this PC">
          <div className="nx-pv-picker">
            {apps == null ? <p><Spinner size={11} /> Looking at what's open…</p> : apps.length ? apps.map(app => (
              <button key={app.process || app.name} type="button" onClick={() => void start(app)}>
                <Icon as={AppWindow} size={13} /><span>{app.name}</span><small>{app.process || ""}</small>
              </button>
            )) : <p>No open apps found.</p>}
          </div>
        </Popover>
        {error ? <p className="nx-pv-error">{(<ErrorNotice error={error} />)}</p> : null}
      </>
    )}>{children}</PaneMessage>
  );
}

export function NxPreviewPane({ target, session: chat, embedded = false, onPerception }) {
  const live = useCuaLive(target);
  const { status, session, frames, log, stream, call } = live;
  const [windowId, setWindowId] = useState(null);
  const [showElements, setShowElements] = useState(false);
  const [retry, setRetry] = useState(null);
  const [notice, setNotice] = useState("");
  const [liveView, setLiveView] = useState(null); // { key, title }: the window Paul took over live (live_app.py)
  const [opening, setOpening] = useState(false);
  const [placed, setPlaced] = useState(true); // several windows of the app: show them as placed on the desktop

  const windows = session?.windows || [];
  const shownWindows = windows.filter(row => row.allowed);
  const following = useRef(true); // follow the window the agent works in until Paul picks one
  useEffect(() => {
    if (!session) return;
    const known = windows.some(row => row.window_id === windowId);
    // A bounded native read may temporarily omit a busy window. Preserve an
    // explicit choice rather than redirecting its preview input to a helper.
    if (following.current && (!known || (session.focusWindow != null && session.focusWindow !== windowId))) {
      setWindowId(following.current && session.focusWindow != null ? session.focusWindow : (shownWindows[0] || windows[0])?.window_id ?? null);
    }
  }, [session?.focusWindow, windows.length]); // eslint-disable-line react-hooks/exhaustive-deps
  // The agent moved to another window: follow it (unless Paul picked a window himself).
  useEffect(() => {
    const focus = live.focus;
    if (["agent", "laya"].includes(focus?.by) && following.current && focus.windowId != null && focus.windowId !== windowId) setWindowId(focus.windowId);
  }, [live.focus]); // eslint-disable-line react-hooks/exhaustive-deps

  const act = useCallback(async (op, args) => {
    setNotice("");
    try { return await call(op, args); } catch (failure) { setNotice(<ErrorNotice error={failure?.message || "That didn't work."} />); return null; }
  }, [call]);

  if (status === "loading" && !session) return <div className="nx-stage-loading"><Spinner size={16} /></div>;
  if (status === "missing") {
    return (
      <PaneMessage icon={MonitorPlay} title="Computer use isn't on this PC's service yet"
        action={import.meta.env.DEV ? <Button icon={MonitorPlay} onClick={() => { switchToDemoDriver(); live.retry(); }}>Show the demo</Button> : null}>
        <PaneRefused reason="Computer use isn't on this PC's service yet" />When it is, every app an agent drives shows here live, and you can use the app together with it.
      </PaneMessage>
    );
  }
  if (status === "error") return <PaneMessage icon={TriangleAlert} title="Computer use can't be read" action={<Button onClick={live.retry}>Try again</Button>}><PaneRefused reason={live.error} />{(<ErrorNotice error={live.error} />)}</PaneMessage>;
  if (live.driver && live.driver.available === false) return <DriverSetup live={live} />;
  if (!session) {
    return (
      <StartSession chat={chat} call={act} title={target ? "That session isn't here any more" : "No agent is using an app right now"}>
        <PaneRefused reason={target ? "That computer-use session isn't here any more" : "No agent is using an app right now"} />When an agent asks to use an app, you're asked here first and then see it live. You can also start one now and tell the agent in chat.
      </StartSession>
    );
  }

  const agent = agentName(session);
  const windowRow = windows.find(row => row.window_id === windowId) || null;
  const frame = (windowId != null && frames[windowId]) || windowRow?.frame || null;
  const youHave = isYou(session.control);
  const ended = session.status === "ended";
  const inputStopped = live.guardTripped && !ended;
  const pendingSession = session.status === "pending";

  const approve = (approvalId, decision) => void act("approve", { approvalId, decision });
  // Take control live: the window opens big at up to 60 fps and Paul's mouse and keys go straight to it, still
  // hidden on the agent desktop. The agent waits; Return hands it back.
  const goLive = async () => {
    if (windowId == null || opening) return;
    setOpening(true);
    const result = await act("live", { windowId });
    setOpening(false);
    if (result?.key) setLiveView({ key: result.key, title: windowRow ? `${windowRow.app_name} · ${windowRow.title}` : "App" });
  };
  const endLive = () => { setLiveView(null); void act("control", { mode: "agent" }); };
  const placedRows = placedWindows(ended ? [] : windows);
  const placedIds = new Set(placedRows.map(row => row.window_id));
  // Tabs: untitled tiny helpers left out (as before), and an invisible twin of a placed window too.
  const tabRows = (ended ? [] : windows.filter(row => row.title || !row.bounds || row.bounds.width > 80))
    .filter(row => placedIds.has(row.window_id) || !placedRows.some(other => other.title === row.title && JSON.stringify(other.bounds) === JSON.stringify(row.bounds)));
  const desktop = placed && placedRows.length > 1 && placedRows.some(row => row.window_id === windowId);
  // The agent can have several apps open at once (one session each); this pane shows one, and names the others.
  const others = (live.sessions || []).filter(row => row.id !== session.id && row.status === "active");
  const appOf = row => row.windows?.find(item => item.window_id === row.focusWindow)?.app_name || row.windows?.[0]?.app_name || row.allow?.[0]?.app || "An app";
  const showEntry = entry => {
    if (entry.windowId != null) { following.current = false; setWindowId(entry.windowId); }
    if (entry.element) live.setFocus({ windowId: entry.windowId, by: entry.by, tool: entry.tool, phase: "done", element: entry.element, point: null, shownAt: Date.now() });
  };

  return (
    <div className="nx-pv">
      <div className="nx-fp-bar nx-pv-bar">
        <div className="nx-pv-tabs" role="tablist" aria-label="Windows">
          {/* An ended session has no live windows to pick; untitled, tiny windows are an app's helpers (Edge keeps
              several), not something to watch: four identical "msedge" tabs only confused Paul. */}
          {tabRows.map(row => (
            <button key={row.window_id} type="button" role="tab" aria-selected={row.window_id === windowId}
              className={`nx-pv-tab${row.window_id === windowId ? " is-on" : ""}${row.allowed ? "" : " is-off"}`}
              title={row.allowed ? row.title : `${row.app_name} isn't allowed`}
              onClick={() => { following.current = false; setWindowId(row.window_id); }}>
              <Icon as={AppWindow} size={13} />
              <span>{windowLabel(row, tabRows)}</span>
              {row.window_id === session.focusWindow && !youHave && !ended ? <StatusDot tone="live" pulse /> : null}
            </button>
          ))}
        </div>
        <span className="nx-head-spacer" />
        {placedRows.length > 1 ? (
          <IconButton size="sm" icon={Layers} active={placed}
            label={placed ? "Show one window at a time" : "Show the windows as they are placed on the desktop"}
            onClick={() => setPlaced(value => !value)} />
        ) : null}
        {windowRow?.manual ? <span className="nx-fp-chip" title={`Manual: ${windowRow.manual}`}><Icon as={BookOpen} size={11} /> Manual</span> : null}
        <span className={`nx-pv-control${youHave ? " is-you" : ""}${ended ? " is-ended" : ""}`}>
          {ended ? "Ended" : inputStopped ? "Input paused" : pendingSession ? "Waiting for you" : youHave ? "You have control" : <><StatusDot tone="live" pulse />{agent} is working · you can use it too</>}
        </span>
        <IconButton size="sm" icon={ScanEye} disabled={inputStopped} label={showElements ? "Hide what it sees" : "Mark what it sees"} active={showElements} onClick={() => setShowElements(value => !value)} />
        {windowId != null && !ended ? <IconButton size="sm" icon={ScanText} label="See it as the agent reads it" onClick={() => onPerception ? onPerception(`window:${session.id}:${windowId}`) : os.showPane("perception", `window:${session.id}:${windowId}`)} /> : null}
        {!ended && windowRow?.allowed && !windowRow.minimized ? (
          <Button size="sm" icon={MousePointer2} loading={opening} onClick={() => void goLive()} disabled={pendingSession || inputStopped}
            title={`Open ${windowRow.app_name} big and live (up to 60 frames a second). Your mouse and keys go straight to it; it stays hidden on the agent desktop and ${agent} waits until you press Return.`}>
            Take control live
          </Button>
        ) : null}
        {ended ? (
          <>
            <OpenGame call={act} size="sm" onError={message => message && setNotice(<ErrorNotice error={message} />)} />
            <Button size="sm" icon={MonitorPlay} onClick={() => void act("open", { chatId: session.owner?.chatId || chat?.id || null, apps: (session.allow || []).map(row => row.app) })}>Start again</Button>
            <Button size="sm" onClick={() => os.showPane("agentview", session.id)}>Watch the recording</Button>
          </>
        ) : youHave && windowId != null ? (
          <GiveBack agent={agent} onGive={note => void act("control", { mode: "agent", note })} />
        ) : (
          <Button size="sm" icon={Hand} onClick={() => void act("control", { mode: "owner" })} disabled={pendingSession || inputStopped || windowId == null}>Take over</Button>
        )}
        {!ended ? <IconButton size="sm" icon={Power} label={session.openedFile ? `End this session and close ${session.openedFile.program || "the app"} (unsaved changes in it are lost)` : "End this session"} onClick={() => void act("end", {})} /> : null}
      </div>
      {/* Engine side and user side are the same real window here: it runs on the hidden agent desktop (plan 41 L4). */}
      <SideLine icon="app" side={{
        side: "user", driver: ended || inputStopped ? "nobody" : youHave ? "you" : "both",
        what: `${windowRow?.app_name || "The app"} on Neyvia's hidden desktop`,
        says: ended ? "This session ended; the app is closed."
          : inputStopped ? "The input guard stopped the private desktop."
          : `The real app, running on Neyvia's own hidden desktop, never on your screen, so nothing takes your focus. ${youHave ? `You're using it; ${agent} waits until you give it back.` : `${agent} drives it; you can click and type here too.`}`,
      }} />
      {others.length ? (
        <div className="nx-pv-others">
          <span>{agent} also has open:</span>
          {others.map(row => (
            <button key={row.id} type="button" title={`Show ${appOf(row)} here`} onClick={() => { following.current = true; live.choose(row.id); }}>
              <Icon as={AppWindow} size={12} />{appOf(row)}{!isYou(row.control) ? <StatusDot tone="live" /> : null}
            </button>
          ))}
        </div>
      ) : null}
      <Approvals session={session} agent={agent} onApprove={approve} />
      {session.layaDrive ? <div className="nx-pv-drive"><LayaDriveSteps drive={session.layaDrive} /></div> : null}
      {STOPPED_WHY[session.pausedReason] && !(session.windows || []).length ? (
        // 19 Nov: Astra's session sat "active" with no window after the driver stopped, and nothing said why.
        <div className="nx-fp-banner is-warn nx-pv-banner"><Icon as={TriangleAlert} size={15} />
          <span>{STOPPED_WHY[session.pausedReason]} What {agent} did is kept as a recording.</span>
          <Button size="sm" icon={MonitorPlay} onClick={() => os.showPane("agentview", session.id)}>Watch the recording</Button>
        </div>
      ) : null}
      {youHave && session.pausedReason === "real_input" ? (
        <div className="nx-fp-banner is-warn nx-pv-banner"><Icon as={Hand} size={15} /><span>{agent} paused because you used {windowRow?.app_name || "the app"} yourself. Give it back when you're done.</span></div>
      ) : null}
      {retry ? (
        <div className="nx-fp-banner is-warn nx-pv-banner">
          <Icon as={TriangleAlert} size={15} />
          <span>{windowRow?.app_name || "The app"} didn't take that in the background.{session.foregroundAvailable ? " Bringing it forward once will take focus for a moment." : " Refresh its state before trying again."}</span>
          {session.foregroundAvailable ? <Button size="sm" icon={MonitorUp} onClick={() => { const payload = retry; setRetry(null); void act("input", { ...payload, delivery_mode: "foreground" }); }}>Bring forward once</Button> : null}
          <CloseButton size="sm" label="Dismiss" onClick={() => setRetry(null)} />
        </div>
      ) : null}
      {notice ? <div className="nx-fp-banner is-warn nx-pv-banner" role="alert"><Icon as={TriangleAlert} size={15} /><span>{notice}</span><CloseButton size="sm" label="Dismiss" onClick={() => setNotice("")} /></div> : null}
      <div className="nx-pv-body">
        {inputStopped ? (
          <PaneMessage icon={ShieldCheck} title="Private desktop paused">
            Neyvia’s input guard stopped this session to protect your desktop. Wait for other desktop automation to finish, then restart Neyvia. Restarting closes the private windows and can discard unsaved work.
          </PaneMessage>
        ) : (
          <Desktop rows={desktop ? placedRows : [windowRow]} selectedId={windowId} onSelect={id => { if (id !== windowId) setWindowId(id); }}
            renderWindow={row => (
              <Viewer live={live} windowRow={row} frame={desktop ? frames[row.window_id] || row.frame || null : frame} agent={agent}
                showElements={showElements && (!desktop || row.window_id === windowId)} onRetryForeground={setRetry} onNotice={setNotice} paused={Boolean(liveView)} compact={desktop} />
            )} />
        )}
        <aside className="nx-pv-side">
          <div className="nx-pv-owner">
            <ProviderMark id={session.owner?.app === "claude-code" ? "claude" : session.owner?.app || "neyvia"} size={16} />
            <span>
              <strong>{agent}</strong>
              <small title={session.owner?.title || ""}>{session.owner?.title || (session.owner?.chatId && !["native", "owner-preview"].includes(session.owner.chatId) ? "Started by a chat" : "Not tied to a chat")}</small>
            </span>
            <small className="nx-pv-counts">{session.counts?.agent || 0} by {agent} · {session.counts?.owner ?? session.counts?.paul ?? 0} by you</small>
          </div>
          <ActivityLog log={log} session={session} agent={agent} onApprove={approve} onShow={showEntry} />
          <AllowedApps session={session} call={act} />
        </aside>
      </div>
      <div className="nx-fp-foot nx-pv-foot">
        <span>{inputStopped ? "Mouse and keyboard input is paused." : "Click, type and scroll in the window to use it yourself. It stays in the background; your own windows keep focus."}</span>
        <span className="nx-head-spacer" />
        {live.client?.demo ? <span className="nx-fp-chip">Demo driver</span> : null}
        <span>{inputStopped ? "Paused" : stream === "live" ? "Live" : stream === "reconnecting" ? "Reconnecting…" : "Connecting…"}</span>
      </div>
      {liveView && !inputStopped ? <NxLiveControl sessionId={liveView.key} title={liveView.title} kind="app" command="connected_live_command" onClose={endLive} /> : null}
    </div>
  );
}
