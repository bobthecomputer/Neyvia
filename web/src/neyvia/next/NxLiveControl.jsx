import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Gamepad2, Keyboard, MousePointer2, RotateCw, Undo2 } from "lucide-react";

import "./nxPlayPanel.css";
import { callNx } from "./nxApi.js";
import { LiveSurface } from "./NxLiveSurface.jsx";
import { Icon, Spinner, useFocusTrap } from "./nxPrimitives.jsx";

// Take control of something that runs hidden on the agent desktop (live_view.py). Nothing opens on the owner's screen:
// the target hands over its own frames (60 a second) and takes input back. What input it gets depends on what it is:
// a game gets a controller (the owner's pad through the Gamepad API, or the keyboard mapped onto the same pad); an app
// or a site gets the mouse, the wheel and the keyboard on its picture. Return hands it back.

const KEEPALIVE_MS = 200; // the target releases everything when it heard nothing for 0.5 s
const BUTTONS = ["left", "right", "up", "down", "a", "b", "x", "y", "lb", "rb", "lt", "rt", "start", "back", "ls", "rs"];
// Standard Gamepad API mapping -> pad names.
const STANDARD = { 0: "a", 1: "b", 2: "x", 3: "y", 4: "lb", 5: "rb", 6: "lt", 7: "rt", 8: "back", 9: "start", 10: "ls", 11: "rs", 12: "up", 13: "down", 14: "left", 15: "right" };
// Keyboard -> pad for games, shown in the legend.
const KEYS = {
  ArrowLeft: "left", KeyA: "left", ArrowRight: "right", KeyD: "right", ArrowUp: "up", KeyW: "up", ArrowDown: "down", KeyS: "down",
  Space: "a", Enter: "a", KeyJ: "x", KeyK: "y", KeyL: "b", Backspace: "b", KeyU: "lb", KeyI: "rb", KeyQ: "lt", KeyO: "rt",
  KeyP: "start", Tab: "back",
};
const PAD_LEGEND = [["Move", "Arrows / WASD"], ["A (jump, confirm)", "Space / Enter"], ["X", "J"], ["Y", "K"], ["B (back, roll)", "L / Backspace"],
  ["LB / RB", "U / I"], ["LT / RT", "Q / O"], ["Start / Back", "P / Tab"]];
const KIND = {
  game: { em: "You have control", hint: "It runs hidden on the agent desktop; nothing opens on your screen. Esc or Return hands it back.", leave: "Escape" },
  app: { em: "You have control", hint: "The app runs hidden on the agent desktop. Your mouse and keys go to it; Shift+Esc or Return hands it back.", leave: "ShiftEscape" },
  site: { em: "You have control", hint: "The page runs in the agent's hidden browser. Click, scroll and type; Shift+Esc or Return hands it back.", leave: "ShiftEscape" },
};

function padState(held) {
  const pad = Object.fromEntries(BUTTONS.map(name => [name, 0]));
  for (const name of held) pad[name] = 1;
  pad.lx = pad.right - pad.left; pad.ly = pad.down - pad.up; pad.rx = 0; pad.ry = 0;
  const gamepad = [...(navigator.getGamepads?.() || [])].find(Boolean);
  if (gamepad) {
    gamepad.buttons.forEach((button, index) => { if (STANDARD[index] && (button.pressed || button.value > 0.5)) pad[STANDARD[index]] = 1; });
    const [lx = 0, ly = 0, rx = 0, ry = 0] = gamepad.axes;
    const dead = value => (Math.abs(value) < 0.15 ? 0 : Math.round(value * 1000) / 1000);
    if (dead(lx) || dead(ly)) { pad.lx = dead(lx); pad.ly = dead(ly); }
    pad.rx = dead(rx); pad.ry = dead(ry);
  }
  return { pad, gamepad: gamepad?.id || "" };
}

export function NxLiveControl({ sessionId, title, kind = "game", onClose, command = "connected_playable_command" }) {
  const box = useRef(null);
  const held = useRef(new Set());
  const outbox = useRef([]); // pointer/key events for apps and sites, sent in order
  const pump = useRef(() => {}); // sends now: key and pointer events go out at once, not on the next frame
  const [shown, setShown] = useState(false);
  const [status, setStatus] = useState({ error: "", gamepad: "", ended: "" });
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState(""); // a source's notice about one input it refused (a password field, say)
  const [named, setNamed] = useState(""); // the source's current title (a page Paul navigated to)
  const noticeTimer = useRef(0);
  const words = KIND[kind] || KIND.game;
  const game = !KIND[kind] || kind === "game";
  useFocusTrap(box, true);

  // The picture (NxLiveSurface.jsx): the newest frame drawn once per display refresh. A source a pane opened already (a
  // browser tab's or an app window's live op) streams at once; naming this view as the one in control runs alongside.
  // A game's channel opens with live_on, so its stream waits for that answer.
  const viewer = useRef(Math.random().toString(36).slice(2));
  const source = useCallback(async () => {
    const claim = callNx(command, { id: sessionId, action: "live_on", viewer: viewer.current });
    if (command === "connected_live_command") claim.catch(failure => setStatus(current => ({ ...current, error: failure?.message || "The live view has closed." })));
    else await claim;
    return sessionId;
  }, [sessionId, command]);
  useEffect(() => {
    box.current?.focus();
    const id = sessionId; const mine = viewer.current;
    return () => { void callNx(command, { id, action: "live_off", viewer: mine }).catch(() => {}); };
  }, [sessionId, command]);
  const onStatus = useCallback(next => {
    if (next.state === "live") setShown(true);
    setStatus(current => {
      const ended = next.state === "ended" ? next.error : "";
      const error = next.state === "error" ? next.error : next.state === "live" || ended ? "" : current.error;
      return current.error === error && current.ended === ended ? current : { ...current, error, ended };
    });
  }, []);

  // Input: sent the moment a key or the pointer changes, and polled once per display refresh for a controller (the
  // Gamepad API has no events for held buttons); a keepalive goes out every 200 ms. One request in flight at a time, so
  // the newest state always goes next and nothing queues up behind a slow call.
  useEffect(() => {
    let live = true; let previous = ""; let sentAt = 0; let inFlight = false; let raf = 0; let again = false;
    const send = () => {
      if (!live) return;
      if (inFlight) { again = true; return; }
      const now = performance.now();
      let body = null;
      if (game) {
        const { pad, gamepad } = padState(held.current);
        const text = JSON.stringify(pad);
        setStatus(current => (current.gamepad === gamepad ? current : { ...current, gamepad }));
        if (text !== previous || now - sentAt >= KEEPALIVE_MS) { previous = text; body = { pad }; }
      } else if (outbox.current.length) {
        body = { events: outbox.current.splice(0, 32) };
      } else if (now - sentAt >= KEEPALIVE_MS) {
        body = { events: [] };
      }
      if (!body) return;
      sentAt = now; inFlight = true;
      void callNx(command, { id: sessionId, action: "input", ...body }, { priority: "high" }).then(result => {
        if (live && result?.title) setNamed(current => (current === result.title ? current : result.title));
        if (!live || !result?.note) return;
        setNotice(result.note);
        clearTimeout(noticeTimer.current);
        noticeTimer.current = setTimeout(() => setNotice(""), 5000);
      }).catch(() => {}).finally(() => {
        inFlight = false;
        if (again) { again = false; send(); }
      });
    };
    const tick = () => { if (!live) return; raf = requestAnimationFrame(tick); send(); };
    const keepalive = setInterval(send, KEEPALIVE_MS); // still alive when the page is throttled
    pump.current = send;
    raf = requestAnimationFrame(tick);
    return () => { live = false; pump.current = () => {}; cancelAnimationFrame(raf); clearInterval(keepalive); clearTimeout(noticeTimer.current); };
  }, [sessionId, command, game]);

  const leaving = event => event.key === "Escape" && (words.leave === "Escape" || event.shiftKey);
  const key = down => event => {
    if (leaving(event)) { if (down) onClose(); event.preventDefault(); return; }
    if (game) {
      const name = KEYS[event.code];
      if (!name) return;
      event.preventDefault();
      if (event.repeat) return;
      if (down) held.current.add(name); else held.current.delete(name);
      pump.current();
      return;
    }
    // Ctrl/Cmd+V pastes the owner's clipboard (the paste event below), not the hidden target's own clipboard.
    if ((event.ctrlKey || event.metaKey) && !event.altKey && event.code === "KeyV") return;
    event.preventDefault();
    const mods = { ctrl: event.ctrlKey, shift: event.shiftKey, alt: event.altKey, meta: event.metaKey };
    outbox.current.push({ key: { type: down ? "down" : "up", code: event.code, key: event.key, ...mods } });
    pump.current();
  };
  // Pointer and wheel come from the picture already as fractions of it; of a run of moves only the newest goes out.
  const pointer = useCallback(event => {
    if (game) return;
    if (event.pointer.type === "down") box.current?.focus();
    if (event.pointer.type === "move") {
      const last = outbox.current[outbox.current.length - 1];
      if (last?.pointer?.type === "move") outbox.current.pop();
    }
    outbox.current.push(event);
    pump.current();
  }, [game]);
  const paste = event => {
    if (game) return;
    event.preventDefault();
    const text = event.clipboardData?.getData("text/plain") || "";
    if (text) { outbox.current.push({ text: text.slice(0, 2000) }); pump.current(); }
  };
  const problem = status.error || status.ended;

  return createPortal(
    <div ref={box} className={`nx-live is-${game ? "game" : kind}`} role="dialog" aria-modal="true" aria-label={`Taking control of ${title}`} tabIndex={-1}
      onKeyDown={key(true)} onKeyUp={key(false)} onPaste={paste} onBlur={() => held.current.clear()}>
      <header className="nx-live-head">
        <span className="nx-live-words"><em>{words.em}</em><strong>{named || title}</strong><span>{words.hint}</span></span>
        <span className="nx-live-meter" role="status">
          {shown && !problem ? "Live" : problem ? null : <><Spinner size={11} /> Connecting…</>}
        </span>
        <button type="button" className="nx-live-return" onClick={onClose}><Icon as={Undo2} size={14} />Return</button>
      </header>
      <div className="nx-live-screen">
        <LiveSurface key={attempt} source={source} retry={false} onStatus={onStatus} label={`Live picture of ${title}`}
          onInput={game ? undefined : pointer} input="pointer" />
        {!shown || problem ? (
          <div className="nx-live-empty">
            <p>{(problem ? (<ErrorNotice error={problem} />) : "The picture shows here once the target opens its live channel.")}</p>
            {problem ? <button type="button" onClick={() => { setShown(false); setStatus(current => ({ ...current, error: "", ended: "" })); setAttempt(value => value + 1); }}><Icon as={RotateCw} size={13} />Try again</button> : null}
          </div>
        ) : null}
      </div>
      <footer className="nx-live-foot">
        {game ? (
          <>
            <span className="nx-live-device"><Icon as={status.gamepad ? Gamepad2 : Keyboard} size={13} />
              {status.gamepad ? `Controller: ${status.gamepad.replace(/\s*\(.*\)\s*$/, "")}` : "Keyboard (press any controller button to use a pad)"}</span>
            {!status.gamepad ? <span className="nx-live-legend">{PAD_LEGEND.map(([what, keys]) => <span key={what}><b>{keys}</b> {what}</span>)}</span> : null}
          </>
        ) : (
          <span className="nx-live-device"><Icon as={MousePointer2} size={13} />Mouse, wheel and keyboard go to the {kind === "site" ? "page" : "app"}</span>
        )}
        {notice ? <span className="nx-live-notice" role="status">{notice}</span> : null}
      </footer>
    </div>,
    document.querySelector(".nx") || document.body,
  );
}
