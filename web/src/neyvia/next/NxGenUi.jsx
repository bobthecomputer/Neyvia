import { Component, Suspense, createContext, lazy, memo, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, Send, X } from "lucide-react";

import { Button, Segmented, radioGroupKeys, useMedia } from "./nxPrimitives.jsx";
import {
  CATALOG, cardId, display, drawable, fallbackText, formatNumber, interpolate, isOpen, normalizeOptions, optionsOf, parseLoose, readBlock, resolveValue,
  rowsOf, scopeFor, sendLabel, sendMessageFor, sendToChatAndWait,
} from "./nxGenUi.js";
import { callNx } from "./nxApi.js";
import { rawUrl } from "./nxDocsApi.js";
import { useSource } from "./NxMedia.jsx";
import { useServiceImageSrc } from "./NxServiceImg.jsx";
import { ServiceMedia } from "./NxPageAddress.jsx";
import { ContextBlock, ContextGap, RecapCard } from "./NxRecap.jsx";
import { AnswerRow } from "./NxAnswerRow.jsx";
import { normalizeContext } from "./nxQuestionContext.js";
import { assetAttachment } from "./nxRunViewModel.js";
import { noticeWords } from "./nxErrorModel.js";
import "./nxGenUi.css";

/** What the message around a block knows: its chat (for Send) and whether it is still arriving. */
export const GenUiContext = createContext({ sessionId: null, streaming: false, messageKey: "", assets: [] });

// The person's changes survive the reply re-rendering, a chat switch and scrolling away (this window only).
const memory = new Map();
function remember(key, value) {
  memory.delete(key);
  memory.set(key, value);
  if (memory.size > 200) memory.delete(memory.keys().next().value);
}

const known = new Set(CATALOG);

class Boundary extends Component {
  constructor(props) { super(props); this.state = { failed: false }; }
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { /* One piece that cannot draw must not take the reply with it. */ }
  render() { return this.state.failed ? <p className="nx-genui-note">This part could not be displayed. You can reply in the chat.</p> : this.props.children; }
}

function Skeleton({ wide = false }) {
  return <div className={`nx-genui-skel${wide ? " is-wide" : ""}`} aria-hidden="true" />;
}

function useWidth(ref, fallback) {
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver !== "function") return undefined;
    const observer = new ResizeObserver(([entry]) => { const next = Math.round(entry.contentRect.width); if (next > 0) setWidth(next); });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}

const toNumber = value => (typeof value === "number" ? value : Number(value));
const finite = value => Number.isFinite(toNumber(value));
const unitText = node => (typeof node.unit === "string" && node.unit ? node.unit : "");

// ---------------------------------------------------------------- inputs

function Slider({ node, scope, set }) {
  const id = useId();
  const min = finite(resolveValue(node.min, scope)) ? toNumber(resolveValue(node.min, scope)) : 0;
  const maxRaw = resolveValue(node.max, scope);
  const max = finite(maxRaw) && toNumber(maxRaw) > min ? toNumber(maxRaw) : min + 100;
  const step = finite(node.step) && toNumber(node.step) > 0 ? toNumber(node.step) : (max - min) / 100 >= 1 ? 1 : (max - min) / 100;
  const raw = toNumber(scope[node.bind]);
  const value = Number.isFinite(raw) ? Math.min(max, Math.max(min, raw)) : min;
  const fill = `${((value - min) / (max - min)) * 100}%`;
  const decimals = String(step).includes(".") ? String(step).split(".")[1].length : 0;
  const shown = `${formatNumber(value, decimals)}${unitText(node) ? ` ${unitText(node)}` : ""}`;
  return (
    <div className="nx-genui-field">
      <div className="nx-genui-fieldhead">
        <label htmlFor={id} className="nx-genui-label">{display(node.label || node.bind)}</label>
        <output htmlFor={id} className="nx-genui-value">{shown}</output>
      </div>
      <input id={id} type="range" className="nx-genui-range" min={min} max={max} step={step} value={value} style={{ "--fill": fill }}
        aria-valuetext={shown} onChange={event => set(node.bind, Number(event.target.value))} />
    </div>
  );
}

function TextInput({ node, scope, set }) {
  const id = useId();
  const numeric = node.kind === "number";
  const value = scope[node.bind];
  return (
    <div className="nx-genui-field">
      <label htmlFor={id} className="nx-genui-label">{display(node.label || node.bind)}</label>
      <div className="nx-genui-inputline">
        <input id={id} className="nx-input" type={numeric ? "number" : "text"} inputMode={numeric ? "decimal" : undefined}
          value={value == null ? "" : String(value)} placeholder={typeof node.placeholder === "string" ? node.placeholder : undefined}
          min={numeric && finite(node.min) ? node.min : undefined} max={numeric && finite(node.max) ? node.max : undefined}
          step={numeric && finite(node.step) ? node.step : undefined}
          onChange={event => {
            const text = event.target.value;
            set(node.bind, numeric ? (text === "" || !Number.isFinite(Number(text)) ? text : Number(text)) : text);
          }} />
        {unitText(node) ? <span className="nx-genui-unit">{unitText(node)}</span> : null}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- shared primitives (stable exports)
// GenChips, GenSelect and GenButton are the catalog's controls with plain props, so other Neyvia surfaces
// (the orchestra's "confirm this orchestration" card) can reuse them. Options: strings or {value, label}.

/** Selectable pills. Single: a radio group (arrows move), value is one option value or "". Multi: toggle buttons, value is an array. */
export function GenChips({ label, options, value, onChange, multi = false, disabled = false, hideLabel = false }) {
  const items = normalizeOptions(options);
  const chosen = multi ? (Array.isArray(value) ? value : []) : value;
  const on = option => (multi ? chosen.includes(option.value) : chosen === option.value);
  const tabValue = multi ? null : (items.some(on) ? items.find(on).value : items[0]?.value);
  const pick = option => {
    if (disabled) return;
    if (!multi) { onChange?.(option.value); return; }
    onChange?.(on(option) ? chosen.filter(item => item !== option.value) : items.filter(item => on(item) || item === option).map(item => item.value));
  };
  const name = display(label) || "Choices";
  return (
    <div className="nx-genui-field">
      {label && !hideLabel ? <span className="nx-genui-label" aria-hidden="true">{display(label)}</span> : null}
      <div className={`nx-genui-chips${multi ? " is-multi" : ""}`} role={multi ? "group" : "radiogroup"} aria-label={name}
        onKeyDown={multi ? undefined : radioGroupKeys}>
        {items.map((option, at) => (
          <button key={at} type="button" className={`nx-genui-chip${on(option) ? " is-on" : ""}`} disabled={disabled}
            {...(multi ? { "aria-pressed": on(option) } : { role: "radio", "aria-checked": on(option), tabIndex: option.value === tabValue ? 0 : -1 })}
            onClick={() => pick(option)}>
            {multi ? <Check aria-hidden="true" className="nx-genui-chip-check" size={13} strokeWidth={2} /> : null}
            <span>{option.label}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** A labelled native select; `value` is an option value (any JSON type), "" shows "Choose…". */
export function GenSelect({ label, options, value, onChange, disabled = false }) {
  const id = useId();
  const items = normalizeOptions(options);
  const index = items.findIndex(option => option.value === value);
  return (
    <div className="nx-genui-field">
      <label htmlFor={id} className="nx-genui-label">{display(label)}</label>
      <select id={id} className="nx-input nx-genui-select" value={index < 0 ? "" : String(index)} disabled={disabled}
        onChange={event => onChange?.(items[Number(event.target.value)]?.value)}>
        {index < 0 ? <option value="" disabled>Choose…</option> : null}
        {items.map((option, at) => <option key={at} value={String(at)}>{option.label}</option>)}
      </select>
    </div>
  );
}

/** The catalog's button: tone "primary" | "outline" | "ghost"; `send` adds the send icon. Without a tone a send button is
 * primary and others outline; an explicit tone wins, so a question's recommended answer stands out from the rest. */
export function GenButton({ label, onClick, tone, send = false, disabled = false, loading = false }) {
  return (
    <Button size="sm" variant={["primary", "outline", "ghost"].includes(tone) ? tone : send ? "primary" : "outline"} icon={send ? Send : undefined}
      disabled={disabled} loading={loading} onClick={onClick}>{display(label) || (send ? "Send" : "Apply")}</Button>
  );
}

function Select({ node, scope, set }) {
  return <GenSelect label={node.label || node.bind} options={node.options} value={scope[node.bind]} onChange={value => set(node.bind, value)} />;
}

function Chips({ node, scope, set }) {
  return <GenChips label={node.label || node.bind} hideLabel={!node.label} options={node.options} multi={node.multi === true}
    value={scope[node.bind]} onChange={value => set(node.bind, value)} />;
}

function Choice({ node, scope, set }) {
  const options = optionsOf(node);
  const label = display(node.label || node.bind);
  const index = options.findIndex(option => option.value === scope[node.bind]);
  return (
    <div className="nx-genui-field">
      {node.label ? <span className="nx-genui-label" aria-hidden="true">{label}</span> : null}
      <Segmented size="sm" label={label} value={String(index)} onChange={value => set(node.bind, options[Number(value)]?.value)}
        options={options.map((option, at) => ({ value: String(at), label: option.label }))} />
    </div>
  );
}

function Toggle({ node, scope, set }) {
  const on = Boolean(scope[node.bind]);
  return (
    <label className="nx-genui-toggle">
      <span className="nx-genui-label">{display(node.label || node.bind)}</span>
      <input type="checkbox" role="switch" checked={on} onChange={event => set(node.bind, event.target.checked)} />
    </label>
  );
}

function Action({ node, scope, set, onSend, canSend }) {
  const sends = node.send === true;
  const apply = () => {
    if (sends) {
      const next = { ...scope };
      for (const [key, raw] of Object.entries(node.set || {})) if (/^[A-Za-z_]\w*$/.test(key) && key !== "__proto__") next[key] = resolveValue(raw, scope);
      onSend(next, next.pick ?? node.label);
      return;
    }
    if (!node.set || typeof node.set !== "object") return;
    for (const [key, raw] of Object.entries(node.set)) set(key, resolveValue(raw, scope));
  };
  return <GenButton label={node.label} tone={node.tone} send={sends} disabled={sends && !canSend} onClick={apply} />;
}

// ---------------------------------------------------------------- media (the chat/Files routes already own local bytes)

function useReportSource(raw, medium) {
  const { sessionId, assets } = useContext(GenUiContext);
  const src = typeof raw === "string" ? raw.trim() : "";
  const asset = (assets || []).find(item => item.mediaRef && (item.path === src || item.mediaRef === src));
  // Model-authored remote URLs do not start background requests. Only local files,
  // the existing chat attachment grant and inert image/audio data are displayed.
  const data = medium === "audio" ? /^data:audio\/(?:wav|wave|mpeg|mp3|ogg|mp4|webm);base64,/i : /^data:image\/(?:png|jpeg|jpg|webp|gif|avif);base64,/i;
  const local = src && !/^[a-z][a-z0-9+.-]*:/i.test(src) && !src.startsWith("//") || /^[a-z]:[\\/]/i.test(src);
  const attachment = asset ? assetAttachment(asset) : { url: data.test(src) ? src : local ? rawUrl(src) : null };
  const resolved = useSource(asset ? sessionId : null, attachment);
  return !asset && !attachment.url ? false : resolved;
}

function Image({ node }) {
  // A local picture comes from the PC service: the desktop app must fetch it with the session (a plain <img> sends
  // no credentials across sites, so First look drafts showed nothing there).
  const source = useReportSource(node.src, "image");
  const fetched = useServiceImageSrc(typeof source === "string" ? source : "");
  const src = typeof source === "string" ? fetched : source;
  const [failed, setFailed] = useState(false);
  useEffect(() => { setFailed(false); }, [src]);
  return <figure className="nx-genui-image">
    {src && !failed ? <img src={src} alt={display(node.label) || display(node.caption) || "Report image"} loading="lazy" onError={() => setFailed(true)} />
      : <p className="nx-genui-note">{src === false || failed || !node.src ? "This picture is not available here." : "Loading picture…"}</p>}
    {node.label || node.caption ? <figcaption>{node.label ? <strong>{display(node.label)}</strong> : null}{node.caption ? <span>{display(node.caption)}</span> : null}</figcaption> : null}
  </figure>;
}

function Images({ node, scope, set, onSend, canSend }) {
  const items = (Array.isArray(node.items) ? node.items : []).filter(item => item && typeof item === "object").slice(0, 12);
  return <div className="nx-genui-images" role="group" aria-label={display(node.label) || "Choose a picture"}>
    {items.map((item, index) => {
      const value = item.value ?? item.label ?? index;
      const selected = scope[node.bind] === value;
      return typeof node.bind === "string" ? <button type="button" className={`nx-genui-picture${selected ? " is-on" : ""}`} key={index}
        aria-label={`Choose ${display(item.label) || index + 1}`} aria-pressed={selected} disabled={!canSend}
        onClick={() => { set(node.bind, value); onSend({ ...scope, [node.bind]: value }, value); }}><Image node={item} /></button>
        : <Image key={index} node={item} />;
    })}
  </div>;
}

function Audio({ node }) {
  const src = useReportSource(node.src, "audio");
  const player = useRef(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { setFailed(false); }, [src]);
  const marks = (Array.isArray(node.marks) ? node.marks : []).filter(mark => mark && finite(mark.at) && Number(mark.at) >= 0).slice(0, 40);
  return <figure className="nx-genui-audio">
    {node.label ? <figcaption>{display(node.label)}</figcaption> : null}
    {src && !failed ? <ServiceMedia as="audio" playerRef={player} src={src} controls preload="metadata" aria-label={display(node.label) || "Listen to the result"} onError={() => setFailed(true)} />
      : <p className="nx-genui-note">{src === false || failed || !node.src ? "This sound is not available here." : "Loading sound…"}</p>}
    {marks.length ? <div className="nx-genui-marks">{marks.map((mark, index) => <button key={index} type="button" disabled={!src || failed}
      onClick={() => { if (player.current) { player.current.currentTime = Number(mark.at); void player.current.play().catch(() => {}); } }}>
      {Number(mark.at).toFixed(1)}s · {display(mark.label) || "Listen here"}</button>)}</div> : null}
  </figure>;
}

function Compare({ node }) {
  const [side, setSide] = useState("before");
  const current = node[side] && typeof node[side] === "object" ? node[side] : {};
  return <div className="nx-genui-compare">
    <Segmented size="sm" label="Compare versions" value={side} onChange={setSide}
      options={[{ value: "before", label: display(node.before?.label) || "Before" }, { value: "after", label: display(node.after?.label) || "After" }]} />
    <Image node={current} />
    {Array.isArray(node.changes) && node.changes.length ? <ul>{node.changes.slice(0, 12).map((change, index) => <li key={index}>{display(change)}</li>)}</ul> : null}
  </div>;
}

// ---------------------------------------------------------------- display

function Stat({ node, scope }) {
  const value = interpolate(node.value, scope);
  const hint = node.hint ? interpolate(node.hint, scope) : "";
  return (
    <div className="nx-genui-stat">
      <span className="nx-genui-stat-label">{display(node.label)}</span>
      <strong className="nx-genui-stat-value">{value || "—"}{unitText(node) ? <small> {unitText(node)}</small> : null}</strong>
      {hint ? <span className="nx-genui-stat-hint">{hint}</span> : null}
    </div>
  );
}

function Text({ node, scope, partial }) {
  // A half-written {expression} at the end of a streaming line waits instead of showing braces.
  let raw = typeof node.text === "string" ? node.text : "";
  if (partial && /\{[^}]*$/.test(raw)) raw = raw.replace(/\{[^}]*$/, "");
  const tone = ["muted", "strong", "accent"].includes(node.tone) ? node.tone : "plain";
  return <p className={`nx-genui-text is-${tone}`}>{interpolate(raw, scope)}</p>;
}

function Table({ node, scope }) {
  const columns = (Array.isArray(node.columns) ? node.columns : []).map(display).slice(0, 12);
  const rows = rowsOf(node, scope);
  const numeric = columns.map((_, at) => rows.length > 0 && rows.every(row => row[at] == null || typeof row[at] === "number"));
  return (
    <div className="nx-genui-tablewrap">
      <table className="nx-genui-table">
        {node.caption ? <caption>{display(node.caption)}</caption> : null}
        {columns.length ? <thead><tr>{columns.map((column, at) => <th key={at} scope="col" className={numeric[at] ? "is-num" : ""}>{column}</th>)}</tr></thead> : null}
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>{(columns.length ? columns : row).map((_, at) => <td key={at} className={numeric[at] ? "is-num" : ""}>{display(row[at])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const SERIES = ["var(--nx-accent)", "var(--nx-gold)", "var(--nx-text-2)", "var(--nx-accent-hi)"];

function niceMax(value) {
  if (!(value > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  for (const step of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (step * power >= value) return step * power;
  return 10 * power;
}

function Chart({ node, scope, title }) {
  const box = useRef(null);
  const width = Math.max(240, useWidth(box, 520));
  const rows = rowsOf(node, scope).filter(row => row.length >= 2);
  const series = (Array.isArray(node.series) ? node.series : []).map(display);
  const count = Math.max(1, ...rows.map(row => row.length - 1));
  const names = Array.from({ length: Math.min(4, count) }, (_, at) => series[at] || (count > 1 ? `Series ${at + 1}` : ""));
  const values = rows.flatMap(row => row.slice(1, 1 + names.length).map(toNumber)).filter(Number.isFinite);
  const line = node.kind === "line";
  const height = 176, left = 44, right = 12, top = 10, bottom = 26;
  const plotW = width - left - right, plotH = height - top - bottom;
  const low = Math.min(0, ...values), high = niceMax(Math.max(0, ...values) - low) + low;
  const y = value => top + plotH - ((value - low) / (high - low || 1)) * plotH;
  const band = plotW / Math.max(1, rows.length);
  const x = at => (line ? left + (rows.length > 1 ? (at / (rows.length - 1)) * plotW : plotW / 2) : left + band * at + band / 2);
  const labelEvery = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor(plotW / 64))));
  const ticks = [0, 0.5, 1].map(part => low + (high - low) * part);
  const summary = `${display(node.label || title || "Chart")}: ${line ? "line" : "bar"} chart of ${names.filter(Boolean).join(", ") || "values"}, ${rows.length} points`
    + (values.length ? `, from ${formatNumber(Math.min(...values))} to ${formatNumber(Math.max(...values))}` : "");
  return (
    <figure className="nx-genui-chart" ref={box}>
      {node.label ? <figcaption className="nx-genui-label">{display(node.label)}</figcaption> : null}
      {names.length > 1 ? (
        <ul className="nx-genui-legend">{names.map((name, at) => <li key={at}><i style={{ background: SERIES[at] }} aria-hidden="true" />{name}</li>)}</ul>
      ) : null}
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={summary}>
        {ticks.map((tick, at) => (
          <g key={at} className="nx-genui-grid">
            <line x1={left} x2={width - right} y1={y(tick)} y2={y(tick)} />
            <text x={left - 6} y={y(tick)} dy="0.32em" textAnchor="end">{formatNumber(tick, Math.abs(high - low) < 10 ? 1 : 0)}</text>
          </g>
        ))}
        {rows.map((row, at) => at % labelEvery === 0 ? (
          <text key={at} className="nx-genui-xlabel" x={x(at)} y={height - 8} textAnchor="middle">{display(row[0]).slice(0, 12)}</text>
        ) : null)}
        {line ? names.map((name, s) => {
          const points = rows.map((row, at) => [x(at), toNumber(row[s + 1]), row]).filter(([, value]) => Number.isFinite(value));
          return (
            <g key={s} className="nx-genui-line" style={{ color: SERIES[s] }}>
              <polyline fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round"
                points={points.map(([px, value]) => `${px},${y(value)}`).join(" ")} />
              {points.length <= 40 ? points.map(([px, value, row], at) => (
                <circle key={at} cx={px} cy={y(value)} r="2.6" fill="currentColor"><title>{`${display(row[0])}${name ? ` · ${name}` : ""}: ${display(value)}`}</title></circle>
              )) : null}
            </g>
          );
        }) : rows.map((row, at) => {
          const inner = Math.min(36, band * 0.72), each = inner / names.length;
          return names.map((name, s) => {
            const value = toNumber(row[s + 1]);
            if (!Number.isFinite(value)) return null;
            const top0 = y(Math.max(0, value)), base = y(Math.min(0, value));
            return (
              <rect key={`${at}-${s}`} className="nx-genui-bar" x={x(at) - inner / 2 + each * s} y={top0} width={Math.max(1, each - 2)} height={Math.max(1, base - top0)}
                rx="3" fill={SERIES[s]}><title>{`${display(row[0])}${name ? ` · ${name}` : ""}: ${display(value)}`}</title></rect>
            );
          });
        })}
        <line className="nx-genui-axis" x1={left} x2={width - right} y1={y(Math.max(low, 0))} y2={y(Math.max(low, 0))} />
      </svg>
    </figure>
  );
}

function Steps({ node, scope, set }) {
  const items = (Array.isArray(node.items) ? node.items : []).slice(0, 20);
  const current = toNumber(resolveValue(node.current ?? (typeof node.bind === "string" ? scope[node.bind] : 0), scope));
  const at = Number.isFinite(current) ? current : 0;
  const pick = typeof node.bind === "string" ? index => set(node.bind, index) : null;
  return (
    <ol className="nx-genui-steps">
      {items.map((item, index) => {
        const label = display(item && typeof item === "object" ? item.label : item);
        const detail = item && typeof item === "object" && item.detail ? interpolate(item.detail, scope) : "";
        const status = item && typeof item === "object" && ["done", "active", "todo"].includes(item.status) ? item.status
          : index < at ? "done" : index === at ? "active" : "todo";
        const body = (
          <>
            <span className="nx-genui-step-mark" aria-hidden="true">{status === "done" ? "✓" : index + 1}</span>
            <span className="nx-genui-step-text"><span>{label}</span>{detail ? <small>{detail}</small> : null}</span>
          </>
        );
        return (
          <li key={index} className={`is-${status}`} aria-current={status === "active" ? "step" : undefined}>
            {pick ? <button type="button" onClick={() => pick(index)} aria-label={`${label} (${status === "done" ? "done" : status === "active" ? "current" : "to do"})`}>{body}</button> : body}
          </li>
        );
      })}
    </ol>
  );
}

function Progress({ node, scope }) {
  const max = finite(resolveValue(node.max, scope)) ? toNumber(resolveValue(node.max, scope)) : 100;
  const value = toNumber(resolveValue(node.value, scope));
  const ratio = Number.isFinite(value) && max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  const label = display(node.label);
  return (
    <div className="nx-genui-field">
      <div className="nx-genui-fieldhead">
        <span className="nx-genui-label">{label}</span>
        <span className="nx-genui-value">{Number.isFinite(value) ? `${formatNumber(value)} / ${formatNumber(max)}` : "—"}</span>
      </div>
      <div className="nx-genui-meter" role="progressbar" aria-label={label || "Progress"} aria-valuemin={0} aria-valuemax={max} aria-valuenow={Number.isFinite(value) ? value : undefined}>
        <span style={{ width: `${ratio * 100}%` }} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- composition

function Nodes({ list, node: _parent, partial: _partial, ...rest }) {
  return (Array.isArray(list) ? list : []).map((node, index) => (
    <Boundary key={index}><Piece {...rest} node={node} /></Boundary>
  ));
}

// A row made only of buttons that send is the question's answers: each reads as on an approval, its name and what it
// does (from the card's own context), the recommended one first.
const CardAnswers = createContext({ context: null, below: false });
const answersOnly = node => !isOpen(node) && Array.isArray(node.ui) && node.ui.length > 1 && node.ui.every(item => item?.type === "button" && item.send === true && display(item.label));
const CardContext = ({ node }) => <ContextBlock context={node} answersBelow={useContext(CardAnswers).below} />;
function Answers({ node, scope, onSend, canSend }) {
  const { context } = useContext(CardAnswers);
  const same = (a, b) => String(a ?? "").trim().toLowerCase() === String(b ?? "").trim().toLowerCase();
  const rows = node.ui.map((item, at) => {
    const label = display(item.label), choice = item.set?.pick ?? item.pick;
    const option = context?.options?.find(row => same(row.label, label) || same(row.label, choice));
    const recommended = Boolean(context?.recommended?.choice) && [label, choice, option?.label].some(value => same(value, context.recommended.choice));
    return { item, at, label, effect: option?.effect || "", recommended };
  }).sort((a, b) => Number(b.recommended) - Number(a.recommended));
  const send = item => {
    const next = { ...scope };
    for (const [key, raw] of Object.entries(item.set || {})) if (/^[A-Za-z_]\w*$/.test(key) && key !== "__proto__") next[key] = resolveValue(raw, scope);
    onSend(next, next.pick ?? item.label);
  };
  return <div className="nx-question-options">{rows.map(row => <AnswerRow key={row.at} label={row.label} effect={row.effect} recommended={row.recommended} because={row.recommended ? context.recommended.why : ""} disabled={!canSend} onPick={() => send(row.item)} />)}</div>;
}

function Piece({ node, scope, set, onSend, canSend, title }) {
  if (!node || typeof node !== "object" || !known.has(node.type)) {
    // A type still arriving, or one outside the catalog: hold a calm space while streaming, nothing after.
    return isOpen(node) ? <Skeleton /> : null;
  }
  const partial = isOpen(node);
  if (node.when !== undefined && !partial && !resolveValue(node.when, scope)) return null;
  const props = { node, scope, set, onSend, canSend, title, partial };
  switch (node.type) {
    case "text": return <Text {...props} />;
    case "row": if (answersOnly(node)) return <Answers {...props} />; return <div className="nx-genui-row"><Nodes list={node.ui} {...props} /></div>;
    case "card": return (
      <div className="nx-genui-card">
        {node.title ? <h4 className="nx-genui-cardtitle">{interpolate(node.title, scope)}</h4> : null}
        <Nodes list={node.ui} {...props} />
      </div>
    );
    default: break;
  }
  // Controls and figures wait until their object has closed, so nothing jumps while its numbers arrive.
  if (partial) return <Skeleton wide={["chart", "table"].includes(node.type)} />;
  switch (node.type) {
    case "slider": return typeof node.bind === "string" ? <Slider {...props} /> : null;
    case "input": return typeof node.bind === "string" ? <TextInput {...props} /> : null;
    case "select": return typeof node.bind === "string" ? <Select {...props} /> : null;
    case "choice": return typeof node.bind === "string" ? <Choice {...props} /> : null;
    case "chips": return typeof node.bind === "string" ? <Chips {...props} /> : null;
    case "toggle": return typeof node.bind === "string" ? <Toggle {...props} /> : null;
    case "button": return <Action {...props} />;
    case "stat": return <Stat {...props} />;
    case "table": return <Table {...props} />;
    case "chart": return <Chart {...props} />;
    case "steps": return <Steps {...props} />;
    case "progress": return <Progress {...props} />;
    case "atlas": return typeof node.id === "string" ? <AtlasNode id={node.id} /> : null;
    case "launch": return Array.isArray(node.sessions) ? <LaunchNode node={node} /> : null;
    case "image": return <Image {...props} />;
    case "images": return <Images {...props} />;
    case "audio": return <Audio {...props} />;
    case "compare": return <Compare {...props} />;
    case "context": return <CardContext node={node} />;
    case "recap": return <RecapCard lead={display(node.lead)} rows={node.rows} />;
    default: return null;
  }
}

// An Idea Atlas brief, drawn in full from the atlas itself: the agent writes only its id.
const LazyBrief = lazy(() => import("./NxAtlasBrief.jsx").then(module => ({ default: module.NxAtlasBrief })));
const LazyLaunch = lazy(() => import("./NxLaunchCard.jsx"));
function LaunchNode({ node }) {
  const { sessionId } = useContext(GenUiContext);
  return <Suspense fallback={<Skeleton wide />}><LazyLaunch node={node} sessionId={sessionId} /></Suspense>;
}

function AtlasNode({ id }) {
  const { sessionId } = useContext(GenUiContext);
  return <Suspense fallback={<Skeleton wide />}><LazyBrief atlasId={id} sessionId={sessionId} /></Suspense>;
}

/** One ```neyvia-ui block in a reply. `source` is the block's text as it stands (it may still be arriving). */
// The phone shape: the question and the first thing to choose stay; everything else folds under Details, because on a
// phone the thumb is the tool. Same nodes, same answers; nothing is dropped.
const DECIDES = new Set(["choice", "chips", "select", "button", "slider", "input", "toggle", "compare", "atlas"]);
export function phoneFold(list = []) {
  const first = list.findIndex(node => DECIDES.has(node?.type));
  if (list.length <= 3 || first < 0) return [list, []];
  const keep = new Set([first]);
  const lead = list.findIndex(node => node?.type === "text");
  if (lead >= 0 && lead < first) keep.add(lead);
  // A question's context is what the decision rests on: it stays beside the first choice, never folded away.
  list.forEach((node, index) => { if (node?.type === "context") keep.add(index); });
  return [list.filter((_, index) => keep.has(index)), list.filter((_, index) => !keep.has(index))];
}
function PhoneShape({ list, ...rest }) {
  const [main, more] = phoneFold(list);
  return <>
    <Nodes list={main} {...rest} />
    {more.length ? <details className="nx-genui-details"><summary>Details ({more.length})</summary><Nodes list={more} {...rest} /></details> : null}
  </>;
}

// A card that waits on Paul (an answer button, a picture pick, an input it sends) must carry a context node
// (question_context.asks in Python); without one the card says so instead of asking blind.
const ASKING_INPUTS = new Set(["slider", "input", "select", "choice", "chips", "toggle"]);
function* walk(list) { for (const node of Array.isArray(list) ? list : []) if (node && typeof node === "object") { yield node; yield* walk(node.ui); } }
const hasNode = (list, type) => { for (const node of walk(list)) if (node.type === type) return true; return false; };
function asksPerson(spec) {
  if (spec.send) return true;
  for (const node of walk(spec.ui)) {
    if (node.send === true || node.type === "images" && node.bind || spec.send !== false && node.bind && ASKING_INPUTS.has(node.type)) return true;
  }
  return false;
}

export const NxGenUi = memo(function NxGenUi({ source, at = 0 }) {
  const { sessionId, streaming, messageKey } = useContext(GenUiContext);
  const parsed = useMemo(() => parseLoose(source), [source]);
  const spec = useMemo(() => readBlock(parsed.value), [parsed]);
  const id = cardId(spec, messageKey, at);
  const memoryKey = `${sessionId || ""}|${id}`;
  const [changes, setChanges] = useState(() => memory.get(memoryKey) || {});
  const [sent, setSent] = useState(null); // "sent" | "drafted" | false after a Send
  const [receipt, setReceipt] = useState(null);
  const [ready, setReady] = useState(!sessionId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sending = useRef(false);
  const pendingReply = useRef(null);
  const scope = useMemo(() => scopeFor(spec, receipt?.reply?.state || changes), [spec, changes, receipt]);
  const complete = parsed.complete;
  const label = sendLabel(spec);
  const asks = useMemo(() => complete && asksPerson(spec), [complete, spec]);
  const answers = useMemo(() => {
    const nodes = [...walk(spec.ui)], context = nodes.find(node => node.type === "context");
    return { context: context ? normalizeContext(context) : null, below: nodes.some(node => node.type === "row" && answersOnly(node)) };
  }, [spec]);
  // Cards that learn (card_sense.py): each read, pick and removal says which kind of card it was and on which device,
  // so the next cards adapt without Paul labelling anything. A phone gets the decision first and details folded.
  const phone = useMedia("(max-width: 760px)");
  const sense = { kind: spec.report || "custom", device: phone ? "phone" : "desktop" };

  useEffect(() => { if (Object.keys(changes).length) remember(memoryKey, changes); }, [memoryKey, changes]);
  useEffect(() => {
    setChanges(memory.get(memoryKey) || {}); setReceipt(null); setReady(!sessionId); setSent(null);
    pendingReply.current = null;
    if (!sessionId || !complete && streaming) return undefined;
    let live = true;
    const read = async () => {
      try {
        const result = await callNx("connected_session_report_cards_command", { id: sessionId, cardId: id, ...sense, seen: true,
          ...(pendingReply.current ? { action: "answer", text: pendingReply.current } : {}) });
        if (live) {
          setReceipt(current => current?.dismissed || current?.reply && !result.reply ? current : result);
          setError(""); pendingReply.current = null;
        }
      } catch (failure) { if (live) setError(failure.message || "The saved card could not be loaded."); }
      finally { if (live) setReady(true); }
    };
    void read();
    // Another device can dismiss or answer while this chat is open. Poll only
    // while visible; focus also refreshes immediately after returning to it.
    const refresh = () => { if (document.visibilityState !== "hidden") void read(); };
    const timer = setInterval(refresh, 15000);
    window.addEventListener("focus", refresh);
    return () => { live = false; clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [sessionId, id, memoryKey, complete, streaming]);

  const set = (key, value) => {
    if (sending.current || receipt?.reply) return;
    if (typeof key !== "string" || !/^[A-Za-z_]\w*$/.test(key) || key === "__proto__") return;
    setChanges(current => ({ ...current, [key]: value }));
    setSent(null);
  };
  const canSend = complete && ready && Boolean(sessionId) && !busy && !receipt?.reply && !receipt?.dismissed;
  const onSend = async (next = scope, pick) => {
    if (!canSend || sending.current) return;
    sending.current = true; setBusy(true); setError("");
    const message = sendMessageFor(spec, next, pick);
    try {
      // Re-read just before sending: another device may already have answered.
      const current = await callNx("connected_session_report_cards_command", { id: sessionId, cardId: id });
      if (current.dismissed || current.reply) { setReceipt(current); return; }
      const delivery = sendToChatAndWait(sessionId, message.text);
      setSent(delivery.how);
      const accepted = delivery.outcome ? (await delivery.outcome)?.ok === true : delivery.how === "sent";
      if (!accepted) return;
      setReceipt({ id, dismissed: false, reply: message.reply });
      pendingReply.current = message.text;
      const result = await callNx("connected_session_report_cards_command", { id: sessionId, cardId: id, ...sense, action: "answer", text: message.text });
      pendingReply.current = null;
      setReceipt(result);
    } catch (failure) { setError(failure.message || "The answer could not be sent. Try again."); }
    finally { sending.current = false; setBusy(false); }
  };
  const remove = async () => {
    if (sending.current) return;
    setBusy(true); setError("");
    try {
      if (!sessionId) { setReceipt({ dismissed: true }); return; }
      setReceipt(await callNx("connected_session_report_cards_command", { id: sessionId, cardId: id, ...sense, action: "dismiss" }));
    } catch (failure) { setError(failure.message || "This card could not be removed. Try again."); }
    finally { setBusy(false); }
  };
  if (receipt?.dismissed) return null;

  const fallback = parsed.error || parsed.trailing || !streaming && (!complete || !drawable(spec.ui));
  const waiting = !parsed.value || (!spec.ui.length && !complete);
  const unfinished = !complete && !streaming;
  const chosen = receipt?.reply ? display(receipt.reply.pick?.choice) || Object.values(receipt.reply.state || {}).map(display).filter(Boolean).join(", ") || "Your choices" : "";
  return (
    <section className={`nx-genui${complete ? "" : " is-arriving"}`} aria-label={spec.title || "Interactive panel"} aria-busy={streaming && !complete || undefined}
      data-asks={asks && !receipt?.reply ? "" : undefined} data-genui-complete={complete ? "true" : "false"} data-report-card-id={id}>
      <header className="nx-genui-head"><h3>{spec.title || "Report"}</h3>
        <button type="button" className="nx-genui-remove" aria-label="Remove card" title="Remove card" disabled={busy} onClick={remove}><X size={16} aria-hidden="true" /></button>
      </header>
      {fallback ? <div className="nx-genui-fallback"><p>{fallbackText(source)}</p><p className="nx-genui-note">This card couldn’t be displayed. You can reply in the chat.</p></div> : waiting ? (
        <div className="nx-genui-body"><Skeleton /><Skeleton wide /></div>
      ) : (
        <fieldset className="nx-genui-body" disabled={Boolean(receipt?.reply) || busy}>
          <legend className="nx-genui-sr">{spec.title || "Report controls"}</legend>
          {asks && !hasNode(spec.ui, "context") ? <ContextGap context={null} /> : null}
          <CardAnswers.Provider value={answers}>
          {phone ? <PhoneShape list={spec.ui} scope={scope} set={set} onSend={onSend} canSend={canSend && !fallback} title={spec.title} />
            : <Nodes list={spec.ui} scope={scope} set={set} onSend={onSend} canSend={canSend && !fallback} title={spec.title} />}
          </CardAnswers.Provider>
        </fieldset>
      )}
      {unfinished ? <p className="nx-genui-note">This panel stopped before it was finished; what arrived is shown.</p> : null}
      {receipt?.reply ? <p className="nx-genui-status" role="status">Chosen: {chosen}. Sent to the agent.</p> : null}
      {error ? <p className="nx-genui-note" role="alert">{noticeWords(error)}</p> : null}
      {label && sessionId && !waiting && !fallback && !receipt?.reply ? (
        <footer className="nx-genui-foot">
          <span className="nx-genui-status" role="status" aria-live="polite">
            {!complete ? "Still arriving…" : sent === "sent" ? "Sent to the agent as your next message."
              : sent === "drafted" ? "Added to your message box: send it when you're ready." : sent === false ? "Open this chat to send it."
                : "Changes here stay local until you send them."}
          </span>
          <Button size="sm" variant="primary" icon={Send} disabled={!canSend} onClick={() => onSend()}>{label}</Button>
        </footer>
      ) : null}
    </section>
  );
});
