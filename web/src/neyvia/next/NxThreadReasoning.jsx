import { DisclosureIcon } from "./NxDisclosure.jsx";
import { Brain } from "lucide-react";
import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { useRef } from "react";
import { elapsed, Icon, useTick } from "./nxPrimitives.jsx";
import { reasoningNotice } from "./nxTransparencyModel.js";

/** Keep the clock local: ticking one running step never renders the thread. */
export function ActivityTime({ item, active }) {
  const firstSeen = useRef(new Date().toISOString());
  useTick(active);
  const raw = item.data?.startedAt || item.at;
  const start = typeof raw === 'number' && Number.isFinite(raw) ? new Date(raw < 1e12 ? raw * 1000 : raw).toISOString()
    : Number.isFinite(Date.parse(raw)) ? raw : firstSeen.current;
  const value = item.data?.resultAvailability === "not_reported" ? "" : active ? elapsed(start)
    : Number.isFinite(item.data?.durationMs) ? `${Math.max(0, Math.round(item.data.durationMs / 1000))}s` : '';
  return value ? <span className="nx-activity-time" aria-label={`${active ? 'Running for' : 'Took'} ${value}`}>{value}</span> : null;
}

/** Consecutive provider notes are one disclosure, at their recorded position. */
export function ReasoningGroup({ items, open, onToggle, groupKey, liveId, appName }) {
  const last = items.at(-1);
  const active = Boolean(last.streaming || last.id === liveId);
  return <div className={`nx-reason${open ? ' is-open' : ''}${active ? ' is-live' : ''}`}>
    <button type="button" className="nx-reason-head" aria-expanded={open} onClick={() => onToggle(groupKey)}>
      <Icon as={Brain} size={13} /><span className="nx-reason-label">Thinking{active ? '…' : ''}</span>
      <span className="nx-reason-peek">{items.length} notes</span><ActivityTime item={items[0]} active={active} />
      <DisclosureIcon open={open} />
    </button>
    {open ? <div className="nx-reason-body">{items.map(item => <div key={item.id} data-item-id={item.id}>
      <NeyviaMessageBody text={item.data?.summary || item.data?.text || reasoningNotice(item.data || {}, appName)} streaming={Boolean(item.streaming)} />
      {item.data?.truncated ? <p className="nx-notice">Only part of the thinking was kept by the app.</p> : null}
    </div>)}</div> : null}
  </div>;
}

/** Provider-shared thinking stays at its recorded position, with detail on demand. */
export function Reasoning({ item, open, onToggle, live, appName }) {
  const data = item.data || {};
  const thinking = Boolean(item.streaming || live);
  const text = String(data.summary || data.text || data.content || data.reasoningSummary || "").trim();
  if ((data.hidden || data.notice) && !text) {
    return <div className={`nx-reason is-hidden${thinking ? " is-live" : ""}`} role="status">
      <Icon as={Brain} size={13} /><span>{reasoningNotice(data, appName)}</span><ActivityTime item={item} active={thinking} />
    </div>;
  }
  // Summary headings can arrive back-to-back without a newline. Show only the
  // first heading, not joined markdown from several provider summary entries.
  const firstLine = (text.match(/^\*\*([^*]+)\*\*/)?.[1] || text.split(/\n+/)[0])
    .replace(/^[#*\s]+|\*+$/g, "").replace(/\s+/g, " ").trim();
  const label = "Thinking";
  return <div className={`nx-reason${open ? " is-open" : ""}${thinking ? " is-live" : ""}`} data-item-id={item.id}>
    <button type="button" className="nx-reason-head" aria-expanded={open} onClick={() => onToggle(item.id)}>
      <Icon as={Brain} size={13} />
      <span className="nx-reason-label">{label}{thinking ? "…" : ""}</span>
      {!open ? <span className="nx-reason-peek">{firstLine || "Waiting for shared thinking"}</span> : null}
      <ActivityTime item={item} active={thinking} />
      <DisclosureIcon open={open} />
    </button>
    {open ? <div className="nx-reason-body">
      {text ? <NeyviaMessageBody text={text} streaming={Boolean(item.streaming)} />
        : <p className="nx-notice">{thinking ? "Thinking; the text appears here as it is shared." : "No reasoning text was shared for this step."}</p>}
      {data.truncated ? <p className="nx-notice">Only part of the thinking was kept by the app.</p> : null}
    </div> : null}
  </div>;
}
