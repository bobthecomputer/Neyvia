import { useEffect, useId, useRef } from "react";
import { Check } from "lucide-react";

import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Page } from "./NxPage.jsx";
import { folderWords } from "./nxFolderWords.js";
import { Button, Icon, StatusDot, local } from "./nxPrimitives.jsx";
import { useRowKeys } from "./nxRowKeys.js";

// The pieces both tabs of "Work on its own" share: the box work is handed over in, the ring that says how far something
// is, the one card that asks for an answer, and the row of words a state is told in.

const named = row => { const words = folderWords(row.name, row.path); return !words.startsWith("Scratch") && words !== "Private folder"; };
/** The folders a person works in, latest first; the one chosen here last leads. */
export function workFolders(folders = []) {
  const rows = [...folders].sort((a, b) => String(b.updated || "").localeCompare(String(a.updated || "")));
  return [...rows.filter(named), ...rows.filter(row => !named(row))];
}
export const startFolder = folders => local.get("work.folder", null) || (folders[0] ? { name: folders[0].name, path: folders[0].path } : null);
export const keepFolder = folder => local.set("work.folder", folder?.path ? { name: folder.name, path: folder.path } : null);

/** A screen whose rows can be walked with the arrow keys; Enter opens the one you are on. */
export function ListPage({ onKeyDown, ...page }) {
  const list = useRef(null);
  const walk = useRowKeys(list);
  return <Page {...page} onKeyDown={event => { list.current = event.currentTarget; walk(event); onKeyDown?.(event); }} />;
}

/** One sentence and Enter. `foot`: the choices already made, each changed in place. `more`: the rest, one press away.
    `busy`: nothing else can be asked now. `working`: what was asked is on its way, and the next can be written and sent. */
export function AskBox({ label, placeholder, value, onChange, onSubmit, busy = false, working = false, action, icon, foot = null, more = null, error = "", focus = false, note = null }) {
  const field = useRef(null);
  useEffect(() => { if (focus) field.current?.focus({ preventScroll: true }); }, [focus]);
  const ready = Boolean(value.trim()) && !busy;
  return (
    <form className="nx-wk-ask" aria-label={label} onSubmit={event => { event.preventDefault(); if (ready) onSubmit(); else field.current?.focus(); }}>
      <textarea ref={field} rows={1} value={value} placeholder={placeholder} aria-label={label} data-nx-tour="work-ask" onChange={event => onChange(event.target.value)}
        onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); if (ready) onSubmit(); } }} />
      <footer>
        {foot}
        <Button variant="primary" icon={icon} type="submit" loading={busy || (working && !value.trim())} data-nx-tour="work-go" aria-disabled={!ready || undefined}>{action}</Button>
      </footer>
      {note}
      {error ? <div className="nx-wk-fault"><ErrorNotice {...(error.title ? error : { error })} /></div> : null}
      {more ? <div className="nx-wk-more">{more}</div> : null}
    </form>
  );
}

/** A labelled line in "More choices". */
export function Choice({ label, hint = "", children }) {
  const id = useId();
  return <div className="nx-wk-field" role="group" aria-labelledby={id}><span id={id}>{label}{hint ? <small>{hint}</small> : null}</span><div>{children}</div></div>;
}

const RING = 2 * Math.PI * 7;
/** How far it is, as a ring that closes: parts finished out of all parts. Full and done shows a tick. */
export function Ring({ done = 0, total = 0, state = "" }) {
  const share = state === "finished" ? 1 : total ? Math.min(1, done / total) : 0;
  return (
    <span className="nx-wk-ring" data-state={state} aria-hidden="true">
      <svg viewBox="0 0 18 18" width="18" height="18"><circle cx="9" cy="9" r="7" /><circle cx="9" cy="9" r="7" strokeDasharray={RING} strokeDashoffset={RING * (1 - share)} /></svg>
      {state === "finished" ? <Icon as={Check} size={10} /> : null}
    </span>
  );
}

const TONE = { needs: "gold", ready: "gold", working: "live", planning: "live", failed: "red" };
/** A state in its word. Only running, needs you and failed carry a coloured dot. */
export function StateWord({ state, children }) {
  return <span className="nx-wk-word" data-state={state}>{TONE[state] ? <StatusDot tone={TONE[state]} pulse={state === "needs"} /> : null}{children}</span>;
}

/**
 * The one thing to answer now, raised above everything else on the screen: what it is, what pressing does, and the press.
 * `quiet` buttons come after the main one. Before something that can't be undone it is Confirm (details/nxDetails.jsx).
 */
export function AnswerCard({ title, children = null, primary = null, quiet = [], error = "", tone = "needs" }) {
  return (
    <section className="nx-wk-card" data-tone={tone} role="group" aria-label={typeof title === "string" ? title : undefined}>
      <strong>{title}</strong>
      {children}
      {error ? <div className="nx-wk-fault"><ErrorNotice error={error} /></div> : null}
      {primary || quiet.length ? (
        <footer>
          {primary ? <Button variant="primary" icon={primary.icon} loading={primary.busy} disabled={primary.disabled} onClick={primary.onPress} data-nx-tour={primary.tour}>{primary.label}</Button> : null}
          {quiet.filter(Boolean).map(item => <Button key={item.label} icon={item.icon} loading={item.busy} disabled={item.disabled} onClick={item.onPress}>{item.label}</Button>)}
        </footer>
      ) : null}
    </section>
  );
}
