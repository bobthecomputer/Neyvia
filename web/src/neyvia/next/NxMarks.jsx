import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Crosshair, Trash2 } from "lucide-react";

import { ErrorNotice } from "./NxErrorNotice.jsx";
import { presentError } from "./nxErrorModel.js";
import { keys } from "./nxMachine.js";
import { Button, CloseButton, IconButton, Segmented } from "./nxPrimitives.jsx";
import { browserCall } from "./nxBrowserApi.js";
import { sendToChatAndWait } from "./nxGenUi.js";
import { sendMessage } from "./nxStore.js";
import { useServiceImageSrc } from "./NxServiceImg.jsx";
import "./nxMarks.css";

// Paul's marks on a page (plan 41 L4, backend view_marks.py): each tap or drawn box is numbered on the page and listed
// here with what it is on, and his note for it. Send gives the chat every note with exactly what it is about, a
// picture of it and its source line. Used by the project preview (desktop, phone width, phone picture) and Search.

const KIND = { button: "Button", a: "Link", img: "Image", svg: "Drawing", canvas: "Canvas", input: "Field", textarea: "Text box",
  select: "Menu", label: "Label", h1: "Heading", h2: "Heading", h3: "Heading", h4: "Heading", p: "Paragraph", li: "List item",
  ul: "List", ol: "List", nav: "Navigation", header: "Header", footer: "Footer", section: "Section", form: "Form", table: "Table",
  video: "Video", main: "Main area", article: "Article", span: "Text", strong: "Text", em: "Text", small: "Text", div: "Block" };
const ROLE = { button: "Button", link: "Link", heading: "Heading", img: "Image", tab: "Tab", checkbox: "Checkbox", switch: "Switch" };

/** What a mark is on, in a few plain words: Button “Add”, Heading “Trail Notes”, Area around 3 items. */
export function markLabel(mark) {
  const element = mark.element;
  if (mark.kind === "area" && mark.covered?.length) return `Area around ${mark.covered.length === 1 ? `“${mark.covered[0].slice(0, 40)}”` : `${mark.covered.length} items`}`;
  if (!element) return mark.kind === "area" ? "Area you drew" : "The spot you tapped";
  const kind = ROLE[element.role] || KIND[element.tag] || `<${element.tag}>`;
  const name = element.ariaLabel || element.alt || element.text || "";
  return name ? `${kind} “${name.slice(0, 48)}${name.length > 48 ? "…" : ""}”` : kind;
}

/** Page coordinates of a mark's pin (and box), for drawing it where it was made. */
export function markPin(mark, n) {
  const scroll = mark.scroll || { x: 0, y: 0 };
  return mark.area
    ? { n, area: { x: mark.area.x + scroll.x, y: mark.area.y + scroll.y, w: mark.area.w, h: mark.area.h } }
    : { n, x: mark.point.x + scroll.x, y: mark.point.y + scroll.y };
}

export function NxMarksTray({ marks, onNote, onRemove, onClear, onSend, sending = false, error = "", sendLabel, hint }) {
  const fields = useRef({});
  const newest = marks.length ? marks[marks.length - 1].n : 0;
  useEffect(() => { if (newest) fields.current[newest]?.focus(); }, [newest]);
  if (!marks.length) return null;
  const empty = marks.filter(row => !row.note.trim()).length;
  return (
    <section className="nx-marks" aria-label="Your notes on this page">
      <header>
        <strong>{marks.length} note{marks.length === 1 ? "" : "s"}</strong>
        <span>{hint || "Each note goes to the chat with exactly what you marked and a picture of it."}</span>
        <IconButton size="sm" icon={Trash2} label="Remove every mark" onClick={onClear} />
      </header>
      <ol>
        {marks.map(row => (
          <li key={row.n}>
            <span className="nx-marks-pin" aria-hidden="true">{row.n}</span>
            <div className="nx-marks-body">
              <p className="nx-marks-what">{markLabel(row.mark)}{row.device ? <small>{row.device === "phone" ? "Phone width" : "Desktop width"}{row.mark.from === "picture" ? " · on the picture" : ""}</small> : null}</p>
              <textarea ref={element => { fields.current[row.n] = element; }} rows={1} value={row.note} aria-label={`Note ${row.n}: what should change`}
                placeholder="What should change here?" onChange={event => onNote(row.n, event.target.value)}
                onKeyDown={event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); onSend(); } }} />
            </div>
            <CloseButton size="sm" label={`Remove mark ${row.n}`} onClick={() => onRemove(row.n)} />
          </li>
        ))}
      </ol>
      {error ? <p className="nx-marks-error"><ErrorNotice error={error} /></p> : null}
      <footer>
        {empty ? <span>{empty === marks.length ? "No notes yet: the chat gets only what you marked." : `${empty} without a note`}</span> : <span>{keys("Ctrl Enter")} sends</span>}
        <Button size="sm" variant="primary" loading={sending} onClick={onSend}>{sendLabel || `Send ${marks.length} note${marks.length === 1 ? "" : "s"} to the chat`}</Button>
      </footer>
    </section>
  );
}

const between = (a, b) => ({ x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) });

/** The page as one picture (a phone over Tailscale cannot load this PC's live preview): a tap marks a spot, Box mode
 * draws a box; the service finds the element there in its own render. viewport = the page's CSS size it was taken at. */
export function NxMarkPicture({ src, viewport, rows, onMark, alt }) {
  const holder = useRef(null);
  const start = useRef(null);
  const [width, setWidth] = useState(0);
  const [boxMode, setBoxMode] = useState(false);
  const [drawing, setDrawing] = useState(null);
  const shown = useServiceImageSrc(src); // the desktop shell's service calls carry a header a plain <img> cannot send
  useLayoutEffect(() => {
    const element = holder.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const k = width && viewport?.width ? viewport.width / width : 1;
  const at = event => {
    const rect = holder.current.getBoundingClientRect();
    return { x: Math.round((event.clientX - rect.left) * k), y: Math.round((event.clientY - rect.top) * k) };
  };
  const up = event => {
    const begun = start.current;
    start.current = null; setDrawing(null);
    if (!begun) return;
    const end = at(event);
    const moved = Math.hypot(end.x - begun.x, end.y - begun.y) > 10;
    if (moved && !boxMode) return; // a scroll, not a tap
    const base = { scroll: { x: 0, y: 0 }, viewport: { w: viewport.width, h: viewport.height }, from: "picture", element: null };
    onMark(moved ? { ...base, kind: "area", area: between(begun, end) } : { ...base, kind: "point", point: end });
  };
  return (
    <div className="nx-mark-picture">
      <div className="nx-mark-picture-tools"><Segmented size="sm" label="Marking" value={boxMode ? "box" : "tap"} onChange={value => setBoxMode(value === "box")}
        options={[{ value: "tap", label: "Tap an element" }, { value: "box", label: "Draw a box" }]} /></div>
      <div ref={holder} className={`nx-mark-picture-inner${boxMode ? " is-box" : ""}`}
        onPointerDown={event => { start.current = at(event); if (boxMode) event.currentTarget.setPointerCapture(event.pointerId); }}
        onPointerMove={event => { if (start.current && boxMode) setDrawing(between(start.current, at(event))); }}
        onPointerUp={up} onPointerCancel={() => { start.current = null; setDrawing(null); }}>
        {shown ? <img src={shown} alt={alt} draggable={false} /> : <div className="nx-mark-picture-wait" role="status">Loading the picture…</div>}
        {rows.map(row => {
          const pin = markPin(row.mark, row.n);
          const place = pin.area || pin;
          return (
            <span key={row.n}>
              {pin.area ? <i className="nx-mark-picture-box" style={{ left: pin.area.x / k, top: pin.area.y / k, width: pin.area.w / k, height: pin.area.h / k }} /> : null}
              <b className="nx-mark-picture-pin" style={{ left: place.x / k, top: place.y / k }}>{row.n}</b>
            </span>
          );
        })}
        {drawing ? <i className="nx-mark-picture-box is-drawing" style={{ left: drawing.x / k, top: drawing.y / k, width: drawing.w / k, height: drawing.h / k }} /> : null}
      </div>
    </div>
  );
}

/** Marks on a real page in Search (Paul's own tab): the pins are drawn inside the page itself (a native page view covers
 * anything drawn over it), read back while marking is on, and sent with a picture of each to the chat that handed him
 * the page, else the chat he has open. */
export function NxSearchMarks({ tab, sessionId }) {
  const [on, setOn] = useState(false);
  const [marks, setMarks] = useState([]);
  const [notes, setNotes] = useState({});
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState("");
  // Notes already turned into a batch (the page's pins are gone) that the chat did not take: kept here to send again.
  const [pending, setPending] = useState(null);
  const tabId = tab.id;
  const call = (mode, extra = {}) => browserCall("marks", { tabId, mode, ...extra });
  const watching = on || marks.length > 0;
  useEffect(() => {
    if (!watching) return undefined;
    let alive = true;
    const read = () => call("read").then(value => {
      if (!alive) return;
      setMarks(value.marks || []);
      setOn(Boolean(value.on));
    }, failure => alive && setError(failure.message));
    read();
    const timer = setInterval(read, 800);
    return () => { alive = false; clearInterval(timer); };
  }, [watching, tabId]);
  // Leaving the pane turns marking off so the page takes clicks again.
  useEffect(() => () => { void browserCall("marks", { tabId, mode: "off" }).catch(() => {}); }, [tabId]);
  const toggle = async () => {
    setError(""); setSent("");
    try { const value = await call(on ? "off" : "on"); setOn(Boolean(value.on)); setMarks(value.marks || []); }
    catch (failure) { setError(failure.message); }
  };
  const deliver = async batch => {
    let { how, outcome } = sendToChatAndWait(batch.chat, batch.text);
    if (!how) await sendMessage(batch.chat, batch.text);
    else if (!outcome) throw new Error("The notes are in the chat's box; they have not been sent.");
    else { const ended = await outcome; if (!ended.ok) throw new Error(ended.message || "The notes weren't sent. Check the chat's box."); }
    setSent(`Sent ${batch.count} note${batch.count === 1 ? "" : "s"} to the chat.`);
    setPending(null);
  };
  const send = async () => {
    if (!marks.length || sending) return;
    setSending(true); setError("");
    let batch = null;
    try {
      const result = await browserCall("marks.send", { tabId, chatId: sessionId || "", notes: marks.map(row => ({ n: row.n, note: notes[row.n] || "" })) });
      batch = { id: result.batchId, text: result.text, chat: result.chatId || sessionId, count: result.marks.length };
      setMarks([]); setNotes({});
      if (!batch.chat) throw new Error("No chat is open to send them to. Open the chat they are for, then send again.");
      await deliver(batch);
      await call("off"); setOn(false);
    } catch (failure) { if (batch) setPending({ ...batch, why: failure.message }); else setError(failure.message); }
    finally { setSending(false); }
  };
  const again = async () => {
    if (!pending || sending) return;
    const batch = { ...pending, chat: pending.chat || sessionId };
    setSending(true);
    try { if (!batch.chat) throw new Error("No chat is open to send them to."); await deliver(batch); await call("off"); setOn(false); }
    catch (failure) { setPending({ ...batch, why: failure.message }); }
    finally { setSending(false); }
  };
  const copyNotes = () => { void navigator.clipboard?.writeText(pending.text).catch(() => {}); };
  // Refused because another device owns this chat: say so plainly and offer the handover step (Devices and controls).
  const owned = pending ? presentError(pending.why).kind === "device_control" : false;
  const rows = marks.map(mark => ({ n: mark.n, device: "", mark, note: notes[mark.n] || "" }));
  return (
    <>
      <div className="nx-search-marks">
        <IconButton size="sm" icon={Crosshair} active={on} label={on ? "Stop marking: the page takes clicks again" : "Mark this page: tap an element or draw a box, then say what should change"} onClick={() => void toggle()} />
        <span role="status">{on ? "Tap an element on the page, or drag a box around an area. The page waits for clicks until you stop." : sent || (error && !marks.length ? "" : "Mark this page to tell the chat exactly what to change.")}</span>
        {error && !marks.length ? <ErrorNotice error={error} /> : null}
      </div>
      {pending ? <div className="nx-search-marks-pending" role="alert">
        <p><strong>Your {pending.count} note{pending.count === 1 ? " is" : "s are"} saved but the chat did not take {pending.count === 1 ? "it" : "them"}.</strong> {owned ? "Another device controls this chat. Ask for control here, then send again." : pending.why}</p>
        <footer>
          {owned ? <Button size="sm" variant="primary" onClick={() => window.dispatchEvent(new CustomEvent("nx:device-controls"))}>Ask for control</Button> : null}
          <Button size="sm" variant={owned ? "ghost" : "primary"} loading={sending} onClick={() => void again()}>Send again</Button>
          <Button size="sm" variant="ghost" onClick={copyNotes}>Copy the notes</Button>
          <Button size="sm" variant="ghost" onClick={() => setPending(null)}>Drop them</Button>
        </footer>
      </div> : null}
      <NxMarksTray marks={rows} sending={sending} error={marks.length ? error : ""}
        hint="Each note goes to the chat with exactly what you marked on this page and a picture of it."
        onNote={(n, note) => setNotes(current => ({ ...current, [n]: note }))}
        onRemove={n => void call("remove", { n }).then(value => setMarks(value.marks || []), failure => setError(failure.message))}
        onClear={() => void call("clear").then(value => { setMarks(value.marks || []); setNotes({}); }, failure => setError(failure.message))}
        onSend={() => void send()} />
    </>
  );
}
