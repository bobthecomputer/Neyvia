import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { PlanLines } from "./NxPlanLines.jsx";
import { RefreshCw } from "lucide-react";

import { GoCard, goSummary } from "./NxUsageGo.jsx";
import { ErrorNotice, PanelError } from "./NxErrorNotice.jsx";
import { Row, Section } from "./NxPage.jsx";
import { useReading } from "./NxReading.jsx";
import { Setting, SettingError, SettingMore, Switch } from "./NxSettingsKit.jsx";
import { ProviderMark, resolveProviderMarkId } from "./ProviderMark.jsx";
import { backendBase } from "./nxApi.js";
import { limitFillWords } from "./nxChatCardsModel.js";
import { limitPercent, limitTone, usedLeft } from "./nxDashboardModel.js";
import { prettyModel } from "./nxModelLabel.js";
import { Button, IconButton, Segmented, Spinner } from "./nxPrimitives.jsx";
import { openSetting } from "./nxSettingsOpen.js";
import {
  RANGES, agentName, allTokens, appName, billingLabel, chartModel, dayLabel, dayName, fmtCount, fmtPercent, fmtTokens, fmtUsd, fmtUsdRange, fmtUsdWhole,
  freshTokens, headline, partsText, planGroups, pricingNote, reasonsText, resetWords, sourceName, windowName,
} from "./nxUsageModel.js";
import "./nxUsage.css";

// Usage: how much of each plan is gone and when it comes back, then where the tokens went.
// One read-only endpoint, GET /api/ui/usage?range=. Plan windows are what the apps last reported; tokens come from the
// records the apps already keep on this PC; a billed amount exists only for API-key traffic.

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function usageApi(range) {
  const response = await fetch(`${base()}/api/ui/usage?range=${encodeURIComponent(range)}`, { credentials: "include" });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || (response.status >= 500 ? "Neyvia didn't answer (it may be restarting)." : `the PC answered ${response.status}.`));
  return result?.data ?? result;
}

const lastReading = {}; // per range, so coming back shows the last numbers at once
const KEPT = "neyvia.usage.last";
// Kept on this device too: after a restart the page opens with the last numbers, and says how old they are.
let lastShown = (() => {
  try { const kept = JSON.parse(localStorage.getItem(KEPT) || "null"); return kept?.totals && Array.isArray(kept.plans) ? kept : null; } catch { return null; }
})();
const SCAN_POLL_MS = 3000;
const IDLE_POLL_MS = 60000;

/** The last reading stays on screen while the next one is on its way, so nothing jumps when the range changes. */
function useUsage(range) {
  const [data, setData] = useState(() => lastReading[range] || lastShown);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  const load = useCallback(async () => {
    setBusy(true);
    try {
      const next = { ...await usageApi(range), range };
      lastReading[range] = next; lastShown = next;
      if (!next.scan?.active) try { localStorage.setItem(KEPT, JSON.stringify(next)); } catch { /* it still shows until Neyvia closes */ }
      if (alive.current) { setData(next); setError(""); }
    } catch (failure) {
      if (alive.current) setError(failure?.message || "the PC didn't answer.");
    } finally {
      if (alive.current) setBusy(false);
    }
  }, [range]);
  useEffect(() => {
    alive.current = true;
    if (lastReading[range]) setData(lastReading[range]);
    void load();
    return () => { alive.current = false; };
  }, [range, load]);
  const scanning = Boolean(data?.scan?.active);
  useEffect(() => {
    const timer = setInterval(() => { if (!globalThis.document?.hidden) void load(); }, scanning ? SCAN_POLL_MS : IDLE_POLL_MS);
    return () => clearInterval(timer);
  }, [scanning, load]);
  return { data, error, busy, reload: load, waiting: Boolean(data && data.range !== range) };
}

function Mark({ app }) {
  const mark = resolveProviderMarkId(app);
  return mark ? <ProviderMark id={mark} size={18} /> : null;
}

/** One plan window: whose it is, how much of it is gone, and when it starts again. */
function PlanWindow({ row, first }) {
  const reading = useReading(row);
  const percent = limitPercent(row);
  const used = percent == null ? 0 : Math.max(0, Math.min(100, percent));
  const when = row.resetsAt ? (row.resetPassed ? "started again since" : resetWords(row.resetsAt)) : "no reset time given";
  return (
    <li className={`nx-us-plan is-${limitTone(row)}`}>
      <span className="nx-us-plan-mark" aria-hidden="true">{first ? <Mark app={row.app} /> : null}</span>
      <span className="nx-us-plan-name">{first ? <strong>{appName(row.app)}</strong> : null}<small>{windowName(row)}</small></span>
      <span className="nx-us-bar" role="progressbar" aria-label={`${appName(row.app)}, ${windowName(row)}, used`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent == null ? undefined : Math.round(percent)} title={`From ${sourceName(row.source)}, ${reading.text}`}>
        <i style={{ width: `${used}%` }} />
      </span>
      <span className="nx-us-plan-said"><strong>{percent == null ? "Not said" : usedLeft(percent)}</strong><small>{when}{reading.stale && !/just now/.test(reading.text) ? `, ${reading.text.split(" · ")[0]}` : ""}</small></span>
    </li>
  );
}

/** The plans this person has: a bar for each window that answered, and a plain row for a plan that did not. */
function Plans({ data }) {
  const groups = useMemo(() => planGroups(data.plans, data.providers), [data]);
  const told = groups.filter(group => group.rows.length);
  const silent = groups.filter(group => !group.rows.length && group.app !== "opencode" && data.billing?.[group.app]?.login === "plan");
  const go = data.opencodeGo?.models?.length ? data.opencodeGo : null;
  const check = label => <Button onClick={() => openSetting("agents-connected")}>{label}</Button>;
  return (
    <Section aria-label="Your plans">
      {told.length ? <ul className="nx-us-plans">{told.flatMap(group => group.rows.map((row, index) => <PlanWindow key={`${row.app}-${row.window}`} row={row} first={index === 0} />))}</ul> : null}
      {silent.map(group => (
        <Row key={group.app} mark={<Mark app={group.app} />} title={appName(group.app)} actions={check("Check its sign-in")}
          line={<PlanLines app={group.app} />} />
      ))}
      {go ? <SettingMore className="nx-us-gorow" mark={<Mark app="opencode" />} title="OpenCode Go" value={goSummary(go)}><GoCard data={go} /></SettingMore> : null}
      {!told.length && !silent.length && !go ? <Row title="No plan has said how full it is yet" line="Sign in to Claude Code or Codex and it shows here." actions={check("Connect an agent")} /> : null}
    </Section>
  );
}

/** Tokens a day, stacked by who used them. Pointing at a day, or moving to it with the arrow keys, reads it out. */
function Chart({ byDay, mode }) {
  const model = useMemo(() => chartModel(byDay, mode), [byDay, mode]);
  const [at, setAt] = useState(null);
  const plot = useRef(null);
  if (model.empty) return <p className="nx-us-none">No tokens in this time. Chats with Claude Code, Codex or Neyvia's own agent on this PC count here.</p>;
  const { columns, scale, series } = model;
  const move = (event, index) => {
    const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: columns.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    plot.current?.querySelectorAll(".nx-us-col")[Math.max(0, Math.min(columns.length - 1, next))]?.focus();
  };
  const shown = at == null ? null : columns[at];
  return (
    <figure className="nx-us-chart" aria-label={`${mode === "all" ? "All" : "New"} tokens a day, by agent`}>
      {series.length > 1 ? <ul className="nx-us-legend">{series.map(s => <li key={s.name}><i style={{ background: s.color }} />{s.label}</li>)}</ul> : null}
      <div className="nx-us-plot">
        <div className="nx-us-yaxis" aria-hidden="true">{[...scale.ticks].reverse().map(tick => <span key={tick}>{fmtTokens(tick)}</span>)}</div>
        <div ref={plot} className="nx-us-cols" style={{ "--nx-us-n": columns.length }} onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)}>
          <div className="nx-us-grid" aria-hidden="true"><i /><i /><i /></div>
          {columns.map((col, index) => (
            <div key={col.day} className={`nx-us-col${at === index ? " is-at" : ""}`} role="img" tabIndex={index === (at ?? columns.length - 1) ? 0 : -1}
              aria-label={`${dayName(col.day)}: ${fmtTokens(col.total)} tokens. ${col.said.map(p => `${p.label} ${fmtTokens(p.value)}`).join(", ")}`}
              onPointerEnter={() => setAt(index)} onFocus={() => setAt(index)} onKeyDown={event => move(event, index)}>
              <div className="nx-us-stack">{col.parts.filter(p => p.value > 0).map(p => <i key={p.name} style={{ height: `${(p.value / scale.top) * 100}%`, background: p.color }} />)}</div>
              <span className="nx-us-x">{dayLabel(col.day, index, columns.length)}</span>
            </div>
          ))}
          {shown ? (
            <div className="nx-us-tip" aria-hidden="true" data-side={at >= columns.length / 2 ? "left" : "right"} style={{ "--nx-us-at": (at + 0.5) / columns.length }}>
              <p>{dayName(shown.day)}</p>
              {shown.said.length ? <ul>{shown.said.map(p => <li key={p.name}><i style={{ background: p.color }} /><strong>{fmtTokens(p.value)}</strong><span>{p.label}</span></li>)}</ul> : <p>Nothing ran</p>}
              {shown.said.length > 1 ? <p><strong>{fmtTokens(shown.total)}</strong> together</p> : null}
            </div>
          ) : null}
        </div>
      </div>
    </figure>
  );
}

/** One day is one column, which says nothing: show how the day splits instead. */
function Split({ byDay, mode }) {
  const { columns, series, empty } = useMemo(() => chartModel(byDay, mode), [byDay, mode]);
  if (empty) return <Chart byDay={byDay} mode={mode} />;
  const totals = series.map(s => ({ ...s, value: columns.reduce((sum, col) => sum + (col.parts.find(p => p.name === s.name)?.value || 0), 0) }));
  return (
    <figure className="nx-us-split" aria-label={`Tokens by agent: ${totals.map(s => `${s.label} ${fmtTokens(s.value)}`).join(", ")}`}>
      <div aria-hidden="true">{totals.map(s => <i key={s.name} style={{ flexGrow: s.value, background: s.color }} />)}</div>
      <ul className="nx-us-legend">{totals.map(s => <li key={s.name}><i style={{ background: s.color }} />{s.label}<strong>{fmtTokens(s.value)}</strong></li>)}</ul>
    </figure>
  );
}

function Billed({ row }) {
  if (row.billing !== "api") return <span>Nothing</span>;
  const signed = value => `${value < 0 ? "−" : "+"}${fmtUsd(Math.abs(value))}`;
  return (
    <>
      <b>{row.billedUsd == null ? "No price" : fmtUsdRange(row.billedUsd, row.billedHighUsd)}</b>
      <small>{row.billedSource || "list price"}{row.billedDeltaUsd != null ? `, ${signed(row.billedDeltaUsd)} against the list${row.billedDeltaHighUsd !== row.billedDeltaUsd ? ` (${signed(row.billedDeltaHighUsd)} at its dearest)` : ""}` : ""}</small>
      {row.billedPricing?.unknownRequests ? <small>{row.billedPricing.unknownRequests} requests without a price</small> : null}
    </>
  );
}

const FEW_MODELS = 5;

/** Every model that ran: what it read and wrote, and what that is worth. `full` adds how each number was made. */
function Models({ rows, mode, full }) {
  const [all, setAll] = useState(false);
  const measure = mode === "all" ? allTokens : freshTokens;
  const sorted = useMemo(() => [...rows].sort((a, b) => measure(b) - measure(a)), [rows, measure]);
  if (!rows.length) return null;
  const list = all ? sorted : sorted.slice(0, FEW_MODELS);
  const first = mode === "all" ? "All tokens" : "New tokens";
  return (
    <>
      <div className={`nx-us-table${full ? " is-full" : ""}`} role="table" aria-label="Tokens by model">
        <div className="nx-us-tr nx-us-th" role="row">
          <span role="columnheader">Model</span>
          <span role="columnheader">{first}</span>
          {full ? <><span role="columnheader">Read</span><span role="columnheader">From cache</span></> : null}
          <span role="columnheader">Written</span><span role="columnheader">Worth</span>
          {full ? <><span role="columnheader">Paid with</span><span role="columnheader">Billed to you</span></> : null}
        </div>
        {list.map(row => {
          const note = pricingNote(row);
          const why = [partsText(row.apiEquivParts), reasonsText(row.pricing?.rangeReasons), reasonsText(row.pricing?.unpricedReasons), ...(row.pricing?.notCounted || [])].filter(Boolean).join("\n");
          const unsaid = row.cacheShare == null && row.cachedUnknownInput > 0;
          return (
            <div className="nx-us-tr" role="row" key={`${row.agent}-${row.provider}-${row.model}-${row.billing}`}>
              <span role="cell" className="nx-us-who"><b title={row.model}>{prettyModel(row.model)}</b><small>{agentName(row.agent)}</small></span>
              <span role="cell" data-label={first}><b>{fmtTokens(measure(row))}</b></span>
              {full ? <>
                <span role="cell" data-label="Read">{fmtTokens(row.input)}</span>
                <span role="cell" data-label="From cache">{unsaid ? "Not said" : fmtPercent(row.cacheShare)}{!unsaid && row.cachedUnknownInput > 0 ? <small>{fmtTokens(row.cachedUnknownInput)} not said</small> : null}</span>
              </> : null}
              <span role="cell" data-label="Written">{fmtTokens(row.output)}</span>
              <span role="cell" data-label="Worth" title={why || undefined}>
                {row.apiEquivUsd == null ? "No list price" : full ? fmtUsdRange(row.apiEquivUsd, row.apiEquivHighUsd) : fmtUsdWhole(row.apiEquivHighUsd ?? row.apiEquivUsd)}
                {full && note ? <small>{note}</small> : null}
              </span>
              {full ? <>
                <span role="cell" data-label="Paid with" title={row.billingSource || "Where this was read is not known"}>{billingLabel(row.billing)}</span>
                <span role="cell" data-label="Billed to you"><Billed row={row} /></span>
              </> : null}
            </div>
          );
        })}
      </div>
      {sorted.length > FEW_MODELS ? <Button className="nx-us-more" variant="ghost" aria-expanded={all} onClick={() => setAll(value => !value)}>{all ? "Show fewer models" : `Show ${sorted.length - FEW_MODELS} more models`}</Button> : null}
    </>
  );
}

/** How an app is paid, from what its sign-in is; the PC's own reason names files. */
const PAID_BY = { plan: "your plan", api: "an API key" };
const paidBy = login => PAID_BY[login] || "not signed in, or it could not tell";

/** Everything a careful reader asks of these numbers, in one place. */
function Counted({ data, head, mode, setMode, full, setFull }) {
  const { billing, savings } = data;
  const told = planGroups(data.plans, data.providers).filter(group => group.rows.length).map(group => group.app);
  return (
    <SettingMore id="nx-us-counted" title="How this is counted" className="nx-us-counted">
      <Setting title="Show every number for each model" line="What was read, how much came from cache, how it is paid."><Switch label="Show every number for each model" checked={full} onChange={setFull} /></Setting>
      <Setting title="Count what was read again from cache" line="An agent reads the whole chat again at every step, so this dwarfs the new work."><Switch label="Count what was read again from cache" checked={mode === "all"} onChange={on => setMode(on ? "all" : "fresh")} /></Setting>
      {told.map(app => <p key={app}>{limitFillWords(appName(app), { inUsage: true })}</p>)}
      <p><b>Worth</b> is what the same tokens cost through an API key at public list prices{data.cost?.pricesChecked ? `, checked ${dayName(data.cost.pricesChecked)}` : ""}. It is not a bill: your plans cover them. Each of the {fmtCount(head.requests)} requests is priced on its own, with cache reads, cache writes, long prompts and off-peak hours at their own rates{head.equivalentUsd == null ? "" : `: ${fmtUsdRange(head.equivalentUsd, head.equivalentHighUsd)} in all`}.</p>
      {head.rangeReasons.length ? <p>Where a price is a range, the records do not say which rate applied: {reasonsText(head.rangeReasons)}.</p> : null}
      {head.unpricedReasons.length ? <p>Left out of what it is worth: {reasonsText(head.unpricedReasons)}.</p> : null}
      {head.unpriced.length ? <p>No public price yet for {head.unpriced.map(prettyModel).join(", ")}, so {head.pricedShare == null ? "their tokens are" : `${fmtPercent(1 - head.pricedShare)} of the tokens are`} left out of what it is worth.</p> : null}
      {head.cacheShare != null ? <p>{fmtPercent(head.cacheShare, 1)} of what was read came from cache ({fmtTokens(head.cached)} tokens){savings?.apiEquivalentSavedUsd != null ? `, about ${fmtUsdWhole(savings.apiEquivalentSavedUsd)} less at list prices than sending it fresh` : ""}{savings?.billedSavedUsd != null ? `. On your own keys it saved about ${fmtUsd(savings.billedSavedUsd)}` : ""}.{head.cachedUnknownInput ? ` For ${fmtTokens(head.cachedUnknownInput)} tokens the app did not say.` : ""}</p> : null}
      {data.unreported?.length ? <p>Not counted, because the app reported no tokens: {data.unreported.map(u => `${fmtCount(u.turns)} ${agentName(u.agent)} ${u.turns === 1 ? "answer" : "answers"} on ${prettyModel(u.model)}`).join(", ")}.</p> : null}
      <p>The numbers come from the records Claude Code, Codex, OpenCode and Neyvia's own agent keep on this PC for the last {data.windowDays} days. Each message or answer counts once, thinking counts as written, and other devices are not included.</p>
      {billing ? <p>How you pay is read from how each app is signed in now. Codex: {paidBy(billing.codex?.login)}{billing.codex?.router ? `, through the local router at ${billing.codex.router}` : ""}. Claude Code: {paidBy(billing["claude-code"]?.login)}{billing["claude-code"]?.extraUsage ? ". Its extra usage beyond the plan is switched on and may be billed; its records do not mark which" : ""}. An earlier change of sign-in is not in the records.</p> : null}
    </SettingMore>
  );
}

function Reading({ scan }) {
  return <p className="nx-us-scan" role="status"><Spinner size={12} />{scan ? `Reading this PC's chat records, ${fmtCount(scan.done)} of ${fmtCount(scan.total)}. The numbers fill in as it goes.` : "Reading how full your plans are…"}</p>;
}

export function NxUsage() {
  const [range, setRange] = useState("week");
  const [mode, setMode] = useState("fresh");
  const [full, setFull] = useState(false);
  const { data, error, busy, reload, waiting } = useUsage(range);
  const head = useMemo(() => headline(data), [data]);
  const read = useReading({ at: data?.scan?.builtAt }, "usage");
  const total = mode === "all" ? allTokens(data?.totals) : head.fresh;
  const figures = data ? [
    [fmtTokens(total), mode === "all" ? "tokens, cache included" : "new tokens"],
    [fmtTokens(head.output), "of them written"],
    head.equivalentUsd == null ? null : [`${head.unpriced.length ? "Over" : "About"} ${fmtUsdWhole(head.equivalentUsd)}`, "at list prices, not billed"],
    head.apiRows ? [head.billedUsd == null ? "No price" : fmtUsd(head.billedHighUsd), `billed to your keys${data.cost?.billedUnknownRequests ? `, ${data.cost.billedUnknownRequests} requests without a price` : ""}`] : null,
  ].filter(Boolean) : [];
  return (
    <div className="nx-us">
      {error ? data ? <p className="nx-notice is-error"><ErrorNotice error={error} title="These are the last numbers" onRetry={reload} /></p> : <PanelError error={error} onRetry={reload} /> : null}
      {!data && !error ? <Reading /> : null}
      {data ? (
        <>
          <Plans data={data} />
          <Section title="Tokens" className={`nx-us-tokens${waiting ? " is-waiting" : ""}`} action={<>
            <IconButton size="sm" icon={RefreshCw} label={`Read it again, ${read.text.split(" · ")[0]}`} loading={busy} onClick={reload} />
            <Segmented label="Time" value={range} options={RANGES} onChange={setRange} />
          </>}>
            {data.scan?.active ? <Reading scan={data.scan} /> : null}
            {total ? <dl className="nx-us-figures">{figures.map(([value, label]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl> : null}
            {(data.byDay || []).length > 1 ? <Chart byDay={data.byDay} mode={mode} /> : <Split byDay={data.byDay || []} mode={mode} />}
            <Models rows={data.rows || []} mode={mode} full={full} />
          </Section>
          <Section aria-label="How this is counted"><Counted data={data} head={head} mode={mode} setMode={setMode} full={full} setFull={setFull} /></Section>
        </>
      ) : null}
    </div>
  );
}
