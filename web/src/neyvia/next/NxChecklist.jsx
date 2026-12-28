import { DisclosureIcon } from "./NxDisclosure.jsx";
import { useEffect, useMemo, useState } from "react";


import "./nxChecklist.css";
import { reducedMotion } from "./nxMorph.js";
import { local } from "./nxPrimitives.jsx";
import { useNx } from "./nxStore.js";
import { RollingNumber, Strike } from "./details/nxDetails.jsx";
import { planOf, planProgress, showChecklist } from "./nxPlanModel.js";

// The agent's own checklist, pinned just above the composer (plan 12 §1A). It comes from the
// agent's plan tool calls (Claude Code todos and tasks, Codex's plan, a Neyvia run's plan) as
// data the backend reads from each call's input; nothing here parses tool text.

function Ring({ done, total }) {
  const r = 7;
  const circumference = 2 * Math.PI * r;
  const ratio = total ? done / total : 0;
  return (
    <svg className="nx-checklist-ring" width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <circle cx="9" cy="9" r={r} className="nx-checklist-ring-track" />
      <circle cx="9" cy="9" r={r} className="nx-checklist-ring-fill" transform="rotate(-90 9 9)"
        strokeDasharray={`${circumference * ratio} ${circumference}`} />
    </svg>
  );
}

function Mark({ status }) {
  if (status === "completed") {
    return (
      <svg className="nx-checklist-mark is-done" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="8" cy="8" r="7" />
        <path d="M4.8 8.3 7 10.4l4.2-4.6" pathLength="1" />
      </svg>
    );
  }
  return <span className={`nx-checklist-mark is-${status === "in_progress" ? "current" : "pending"}`} aria-hidden="true" />;
}

const STATUS_WORDS = { completed: "done", in_progress: "working on it", pending: "to do" };
const TICK_MS = 200; // ticks that land in one update follow each other this far apart

// What each chat's checklist last showed, kept across remounts: the card moves down the chat with every update
// (a new element), and only what changed since should move. Steps finished since then tick one by one, the count
// and the ring follow them, and steps already shown stay still. One view per change, so a remount or a second
// render of the same change never replays it.
const shown = new Map(); // key -> { sig, at, ids, done, count, view }
const itemKey = (item, index) => String(item.id || `${index}:${item.text}`);

function viewOf(key, items) {
  const sig = items.map((item, index) => `${itemKey(item, index)}=${item.status}`).join("|");
  const before = shown.get(key);
  if (before?.sig === sig) {
    // The same change seen again: right after it (a second render) it plays as it did; later (back in this chat) it is still.
    return Date.now() - before.at < 1500 ? before.view : { landing: new Map(), first: false, known: before.ids, from: before.count };
  }
  const keys = items.map(itemKey);
  const doneKeys = keys.filter((_, index) => items[index].status === "completed");
  const fresh = before ? doneKeys.filter(k => !before.done.has(k)) : [];
  const view = { landing: new Map(fresh.map((k, order) => [k, order])), first: !before, known: before?.ids || null, from: before ? Math.min(before.count, doneKeys.length) : doneKeys.length };
  shown.set(key, { sig, at: Date.now(), ids: new Set(keys), done: new Set(doneKeys), count: doneKeys.length, view });
  return view;
}

function useLanding(key, items) {
  const view = viewOf(key, items);
  const done = items.filter(item => item.status === "completed").length;
  // The count and ring start where they were and step up as each tick lands (at once when motion is reduced).
  const still = reducedMotion();
  const [count, setCount] = useState(still ? done : view.from);
  useEffect(() => {
    if (count === done) return undefined;
    const timer = setTimeout(() => setCount(value => (value < done && !still ? value + 1 : done)), count < done && !still ? TICK_MS : 0);
    return () => clearTimeout(timer);
  }, [count, done, still]);
  return { ...view, count };
}

function Items({ plan, items, landing, known }) {
  return (
    <ol className="nx-checklist-list nx-scroll">
      {plan.explanation ? <li className="nx-checklist-why">{plan.explanation}</li> : null}
      {items.map((item, index) => (
        <li key={item.id || index} className={`nx-checklist-item is-${item.status === "in_progress" ? "current" : item.status === "completed" ? "done" : "pending"}${landing.has(itemKey(item, index)) ? " is-landing" : ""}${known && known.has(itemKey(item, index)) ? " is-known" : ""}`}
          style={{ "--i": index, "--tick": landing.get(itemKey(item, index)) ?? 0 }}>
          <Mark status={item.status} />
          <span className="nx-checklist-number" aria-hidden="true">{index + 1}.</span>
          <span className="nx-checklist-text"><Strike on={item.status === "completed"}>{item.status === "in_progress" && item.active ? item.active : item.text}</Strike></span>
          <span className="nx-visually-hidden">, {STATUS_WORDS[item.status] || "to do"}</span>
        </li>
      ))}
    </ol>
  );
}

/** One checklist update inside the chat, as the card's own steps (still, no ticking): what that call set. */
export function NxPlanSteps({ change }) {
  if (change.steps) return <Items plan={{ explanation: change.explanation }} items={change.steps} landing={new Map()} known={null} />;
  return (
    <ol className="nx-checklist-list">
      <li className={`nx-checklist-item is-${change.status === "in_progress" ? "current" : change.status === "completed" ? "done" : "pending"}`}>
        <Mark status={change.status} />
        <span className="nx-checklist-text">{change.line}</span>
      </li>
    </ol>
  );
}

// After the turn ends, a plan the agent left unfinished says so; it does not keep promising a next step (M16).
function headline({ items, current, next, finished, done, total }, working = true) {
  if (!working && !finished && total) return `Stopped with ${total - done} of ${total} not done`;
  return current ? current.active || current.text : finished ? "All done" : next ? `Next: ${next.text}` : "";
}

function Head({ progress, open, onClick, title, caret = true, count = progress.done, working = true }) {
  const { total, current } = progress;
  const line = headline(progress, working);
  return (
    <button type="button" className="nx-checklist-head" aria-expanded={open} onClick={onClick} title={title}>
      <Ring done={count} total={total} />
      <span className="nx-checklist-count"><RollingNumber value={count} /> of {total} done</span>
      {line ? <span className="nx-checklist-sep" aria-hidden="true">·</span> : null}
      <span className={`nx-checklist-now${current && working ? " is-current" : ""}${!working && !progress.finished ? " is-stopped" : ""}`} aria-live="polite">{line}</span>
      {caret ? <DisclosureIcon open={open} /> : null}
      <span className="nx-checklist-line" aria-hidden="true"><i style={{ "--nx-check-ratio": total ? count / total : 0 }} /></span>
    </button>
  );
}

/** The checklist inside the conversation, where the agent last updated it: it moves down with each
 *  update and ticks steps off as they finish. The composer keeps only the one-line count. */
export function NxChecklistCard({ sessionId, working }) {
  const thread = useNx(state => state.threads[sessionId]);
  const plan = useMemo(() => planOf(thread), [thread]);
  const [open, setOpen] = useState(true);
  const progress = planProgress(plan);
  const { landing, count, first, known } = useLanding(`card:${sessionId}`, progress.items);
  if (!progress.total) return null;
  return (
    <section data-nx-checklist-card="" className={`nx-checklist is-inline${open ? " is-open" : ""}${progress.finished ? " is-finished" : ""}${working ? " is-live" : ""}${first ? " is-first" : ""}`} aria-label="Agent checklist">
      <Head progress={progress} count={count} open={open} working={working} onClick={() => setOpen(!open)} title={open ? "Fold the checklist" : "Show every step"} />
      {open ? <Items plan={plan} items={progress.items} landing={landing} known={known} /> : null}
    </section>
  );
}

/** Above the composer: the count and the step being worked on. With the card in the chat it jumps
 *  there; without one (its updates are in earlier, unloaded messages) it opens the list here. */
export function NxChecklist({ sessionId, working }) {
  const thread = useNx(state => state.threads[sessionId]);
  const plan = useMemo(() => planOf(thread), [thread]);
  const [open, setOpen] = useState(() => Boolean(local.get("checklist.open", false)));
  const progress = planProgress(plan);
  const { landing, count, known } = useLanding(`bar:${sessionId}`, progress.items);
  if (!showChecklist(plan, working)) return null;
  const card = () => document.querySelector(`[data-nx-checklist-card]`);
  const onClick = () => {
    const inline = card();
    if (inline) { inline.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "nearest" }); return; }
    setOpen(!open); local.set("checklist.open", !open);
  };
  const listed = open && !card();
  return (
    <section className={`nx-checklist is-bar${listed ? " is-open" : ""}${progress.finished ? " is-finished" : ""}${working ? " is-live" : ""}`} aria-label="Agent checklist progress">
      <Head progress={progress} count={count} open={listed} working={working} onClick={onClick} title="Show the checklist" />
      {listed ? <Items plan={plan} items={progress.items} landing={landing} known={known} /> : null}
    </section>
  );
}
