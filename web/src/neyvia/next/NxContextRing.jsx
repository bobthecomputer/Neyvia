import { DisclosureSummary } from "./NxDisclosure.jsx";
import { useEffect, useRef, useState } from "react";
import { contextRing } from "./nxChatCardsModel.js";
import { turnUsage, costWords } from "./nxTurnSummary.js";
import { ContextArcs, ContextBar, SpendBar } from "./NxContextMeter.jsx";
import { fixedOrigin } from "./NxRunChip.jsx";
import { contextForTurn } from "./nxContextUsage.js";
import "./nxContextRing.css";

/** Where the window size came from, in plain words (compaction_policy.py and the app adapters name it). */
export function windowSourceWords(source) {
  const value = String(source || "");
  if (value === "model-default") return "The model's published size";
  if (value.startsWith("models.dev")) return "The public model list";
  if (value === "route-override") return "Your setting";
  if (value.startsWith("documented-")) return "The provider's documentation";
  return "The app";
}

const SOON = 0.6; // of the window: from here on how full the chat is shows on the message box, by name

function useContextFacts({ context: reportedContext, usage, run }) {
  const context = contextForTurn(reportedContext, run);
  return { context, ring: contextRing(context), spent: turnUsage(usage) };
}

/** What is in the chat's context and what its last turn used, in full. */
function ContextFacts({ context, ring, spent, compacting }) {
  const windowSize = ring?.size;
  const source = context?.window_source ?? context?.windowSource;
  const rows = [
    ["In context now", ring ? ring.used.toLocaleString() : "Not reported"],
    ["Context window", Number.isFinite(windowSize) ? windowSize.toLocaleString() : source === "unknown" ? "Not known" : "Not reported"],
    ...(source && source !== "unknown" ? [["Window size from", windowSourceWords(source)]] : []),
  ];
  return <>
    {compacting ? <p>Summarizing earlier messages to make room. The ring drops when it finishes.</p> : null}
    {ring ? <>
      <ContextBar meter={ring} title="In context now" />
      {ring.alsoParts.length ? <ContextBar meter={ring} parts={ring.alsoParts} title="How the provider served it" secondary /> : null}
      <p className={`nx-ctx-next is-${ring.level}`} role={ring.level === "ok" ? undefined : "status"}>{ring.next}</p>
    </> : <p>The app has not reported what is in this chat's context yet.</p>}
    <dl>{rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
    {spent ? <><hr className="nx-ctx-divide" /><SpendBar spent={spent} />
      <dl><div><dt>Turn total</dt><dd>{spent.total.toLocaleString()}</dd></div>
        {spent.cost != null ? <div><dt>Reported cost</dt><dd>{costWords(spent.cost)}</dd></div> : null}</dl>
      <p>A turn's tokens add up every request it made, so they can be more than the window holds.</p></> : null}
  </>;
}

/** How full the chat is, inside its settings: one line, the parts and the numbers on press. */
export function ContextSetting(props) {
  const facts = useContextFacts(props);
  if (!facts.ring && !facts.spent) return null;
  return <details className="nx-context is-setting">
    <DisclosureSummary aria-label={`Context and token usage: ${facts.ring?.spoken || "not reported yet"}`} title={facts.ring?.title}>
      <span>Context</span><span className="nx-ctx-label">{props.compacting ? "Making room" : facts.ring?.known ? `${facts.ring.label} full` : facts.ring?.label || "Not reported yet"}</span>
    </DisclosureSummary>
    <section className="nx-context-panel" aria-label="Context and token usage"><ContextFacts {...facts} compacting={props.compacting} /></section>
  </details>;
}

/** On the message box: nothing while there is plenty of room; then its name, the ring and how full it is. */
export function ContextRing({ compacting = false, ...props }) {
  const details = useRef(null), anchor = useRef(null);
  const [position, setPosition] = useState({});
  const facts = useContextFacts(props), { ring } = facts;
  useEffect(() => {
    const close = event => { if (details.current?.open && !details.current.contains(event.target)) details.current.open = false; };
    const escape = event => { if (event.key === "Escape" && details.current?.open) { details.current.open = false; anchor.current?.focus(); } };
    document.addEventListener("pointerdown", close); document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", escape); };
  }, []);
  const place = () => {
    const rect = anchor.current?.getBoundingClientRect(); if (!rect) return;
    const width = Math.min(350, innerWidth - 24);
    const height = Math.min(details.current.querySelector('.nx-context-panel')?.scrollHeight || 320, innerHeight - 24);
    const origin = fixedOrigin(anchor.current);
    setPosition({ width, left: Math.max(12, Math.min(rect.right - width, innerWidth - width - 12)) - origin.x,
      top: Math.max(12, Math.min(rect.top - height - 8, innerHeight - height - 12)) - origin.y });
  };
  if (!compacting && !(ring && (ring.high || (ring.known && ring.ratio >= SOON)))) return null;
  return <details className="nx-context" ref={details} onToggle={place}>
    <DisclosureSummary ref={anchor} aria-label={`Context and token usage: ${ring?.spoken || "not reported yet"}`} title={ring?.title}
      className={[ring ? `is-${ring.level}` : "", compacting ? "is-compacting" : ""].filter(Boolean).join(" ") || undefined}>
      <ContextArcs meter={ring} compacting={compacting} /><span className="nx-ctx-label">{compacting ? "Making room" : `Context ${ring.label}`}</span>
    </DisclosureSummary>
    <section className="nx-context-panel" style={position} aria-label="Context and token usage">
      <h3>What is in context now</h3>
      <ContextFacts {...facts} compacting={compacting} />
    </section>
  </details>;
}
