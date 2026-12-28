import { useCallback, useEffect, useRef, useState } from "react";
import { RotateCcw } from "lucide-react";

import "./nxGuide.css";
import guideFile from "./guide/neyvia-slowly.html?url";
import { Button, Spinner } from "./nxPrimitives.jsx";
import { callNx } from "./nxApi.js";
import { os, useOs } from "./nxOsStore.js";
import { guideDocument, guideMessage, guidePlace, keepGuidePlace, readGuide } from "./nxGuide.js";
import { reducedMotion } from "./nxMorph.js";

// The guide "Neyvia quick guide", full window: before Setup on a fresh install, and from More, Help and search later.
// It is one page that needs nothing from the app, so it runs in a sealed frame: it cannot reach the chats, the
// service or what this browser saved. It opens as soon as its words are here; its pictures are handed in as they come.
// Whatever happens to it, the way on to Setup stays.

export function NxGuide() {
  const request = useOs(state => state.guide);
  const open = Boolean(request), first = Boolean(request?.first);
  const [address, setAddress] = useState("");
  const [shown, setShown] = useState(false);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const root = useRef(null), frame = useRef(null), hand = useRef(null);

  const leave = useCallback(finished => {
    keepGuidePlace({ seen: true, ...(finished ? { done: true, page: "" } : {}) }); // read to the end: next time it starts at the beginning
    os.closeGuide();
    if (first) os.openOnboarding("welcome");
  }, [first]);

  useEffect(() => {
    if (!open) return undefined;
    let live = true, made = "", queue = [];
    const stop = new AbortController();
    const send = message => { if (queue) queue.push(message); else frame.current?.contentWindow?.postMessage(message, "*"); };
    hand.current = () => { const waiting = queue || []; queue = null; waiting.forEach(send); };
    setShown(false); setFailed(false); setAddress("");
    const place = guidePlace();
    const light = getComputedStyle(root.current).colorScheme.includes("light");
    const onWords = html => {
      made = URL.createObjectURL(new Blob([guideDocument(html, { theme: light ? "light" : "dark", still: reducedMotion(), first, page: request.page || place.page, answers: place.answers })], { type: "text/html" }));
      setAddress(made);
    };
    fetch(guideFile, { signal: stop.signal }).then(answer => {
      if (!answer.ok) throw new Error(String(answer.status));
      return readGuide(answer, { onWords, onPicture: (neyviaPicture, data) => send({ neyviaPicture, data }) });
    }).catch(() => { if (!live) return; if (made) send({ neyviaPicturesLost: true }); else setFailed(true); });
    return () => { live = false; hand.current = null; stop.abort(); if (made) URL.revokeObjectURL(made); };
  }, [open, first, request, attempt]);

  // Setup starts this download itself; on a first start it can run while the person reads.
  useEffect(() => {
    if (!first) return;
    callNx("onboarding_base_pack_status_command").then(pack => (pack?.state === "idle" ? callNx("onboarding_base_pack_start_command") : null)).catch(() => { /* Setup shows it, with Try again */ });
  }, [first]);

  useEffect(() => {
    if (!open) return undefined;
    const onMessage = event => {
      const told = guideMessage(event, frame.current?.contentWindow);
      if (!told) return;
      if (told.page) keepGuidePlace({ page: told.page, answers: told.answers });
      if (told.said === "starters" && !first) { leave(true); os.openOnboarding("done", "starters"); return; }
      if (told.said !== "page") leave(told.said === "done");
    };
    const onKey = event => { if (event.key === "Escape" && !first) { event.stopPropagation(); leave(false); } };
    window.addEventListener("message", onMessage);
    window.addEventListener("keydown", onKey, true);
    return () => { window.removeEventListener("message", onMessage); window.removeEventListener("keydown", onKey, true); };
  }, [open, first, leave]);

  if (!open) return null;
  const wayOn = first ? "Set up Neyvia" : "Close";
  return (
    <div className="nx-onb-scrim nx-guide" ref={root} role="dialog" aria-modal="true" aria-label="Neyvia quick guide" data-guide-state={failed ? "failed" : shown ? "open" : "loading"}>
      {address ? (
        <iframe ref={frame} className={shown ? "is-shown" : ""} title="Neyvia quick guide" src={address} sandbox="allow-scripts" allow="clipboard-write *; autoplay *"
          onLoad={() => { setShown(true); hand.current?.(); frame.current?.focus(); }} />
      ) : null}
      {shown ? null : (
        <div className="nx-guide-wait" role={failed ? "alert" : "status"}>
          {failed ? <p>The guide did not open.{first ? " You can read it later from More." : ""}</p> : <p><Spinner size={16} /> Opening the guide…</p>}
          <div>
            {failed ? <Button variant="outline" icon={RotateCcw} onClick={() => setAttempt(count => count + 1)}>Try again</Button> : null}
            <Button variant={failed && first ? "primary" : "ghost"} onClick={() => leave(false)}>{wayOn}</Button>
          </div>
        </div>
      )}
    </div>
  );
}
