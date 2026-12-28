import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { RotateCw } from "lucide-react";
import { LayaLearned } from "./NxLayaLearned.jsx";

import { backendBase } from "./nxApi.js";
import { AppFrame } from "./NxAppFrame.jsx";
import { Fold } from "./NxPage.jsx";
import { Button, StatusDot } from "./nxPrimitives.jsx";
import { when } from "./nxWhen.js";
import { computerUseView, formatMs, formatTokens, hasDecisions, layaHealth, layaNotices, askedLabel, askedRows, outcomeLabel, outcomeReason } from "./nxLayaModel.js";
import "./nxDesk.css";
import "./nxLaya.css";

// The LAYA window and the chat's LAYA card (NxChatCards, while LAYA is active): whether the small local model is running
// (and if not, why, in plain words, with one way to start it), what it answered instead of the big
// one, how fast, roughly how many tokens that saved, and what computer use did. Every number is read
// from GET /api/ui/laya, which aggregates receipts written when each decision was made; Start and
// Try again call POST /api/ui/laya {operation: "restart"}.

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

async function callLaya(signal, body) {
  const response = await fetch(`${base()}/api/ui/laya`, body
    ? { method: "POST", credentials: "include", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : { credentials: "include", signal });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) throw new Error(result?.error || `LAYA ${body ? "restart" : "report"} failed (HTTP ${response.status})`);
  return result?.data ?? result;
}

/** Polls the report: slowly in the background, quickly while the detail is open. */
export function useLayaReport(fast) {
  const [state, setState] = useState({ report: null, error: "" });
  const displayed = useRef(new Map());
  const ledgerDrive = useRef(null);
  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    const selectedDrive = () => [...displayed.current.values()].at(-1) || ledgerDrive.current;
    const onDrive = event => {
      if (event.detail.drive) displayed.current.set(event.detail.id, event.detail.drive);
      else displayed.current.delete(event.detail.id);
      setState(current => ({ ...current, report: { ...current.report, latestDrive: selectedDrive() } }));
    };
    window.addEventListener("neyvia:laya-drive", onDrive);
    const load = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        const report = await callLaya(controller.signal);
        ledgerDrive.current = report.latestDrive;
        if (alive) setState({ report: { ...report, latestDrive: selectedDrive() }, error: "" });
      } catch (error) {
        if (alive && error?.name !== "AbortError") setState(current => ({ ...current, error: error.message }));
      }
    };
    void load();
    const timer = setInterval(load, fast ? 3000 : 15000);
    return () => { alive = false; controller.abort(); clearInterval(timer); window.removeEventListener("neyvia:laya-drive", onDrive); };
  }, [fast]);
  const apply = useCallback(report => setState({ report, error: "" }), []);
  return { ...state, apply };
}

/** One number and what it counts; a number nobody has counted is left out. */
function Stat({ label, value, tone }) {
  if (value === undefined || value === null || value === "") return null;
  return (
    <div className="nx-laya-stat">
      <span className={`nx-laya-num${tone ? ` is-${tone}` : ""}`}>{value}</span>
      <span className="nx-laya-label">{label}</span>
    </div>
  );
}

/** One way to start it, shared by the window's button and the chat card's. */
function useRestart(onReport) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const restart = async () => {
    setBusy(true); setFailure("");
    try { onReport(await callLaya(undefined, { operation: "restart" })); }
    catch (error) { setFailure(`LAYA couldn't be started. ${error.message}`); }
    finally { setBusy(false); }
  };
  return { busy, failure, restart };
}

const StartButton = ({ health, start }) => health.action
  ? <Button variant={health.action.variant} icon={RotateCw} loading={start.busy} onClick={start.restart}>{start.busy ? "Starting…" : health.action.label}</Button> : null;

const Notices = ({ report }) => layaNotices(report).map(line => <p key={line} className="nx-laya-quiet">{line}</p>);

/** Why it is not running, in plain words, with the technical reason behind a fold. */
function Why({ health, start, report }) {
  return <>
    {health.line ? <p>{health.line}</p> : null}
    {health.after ? <p className="nx-laya-quiet">{health.after}</p> : null}
    <Notices report={report} />
    {start.failure ? <p className="nx-laya-failure" role="alert"><ErrorNotice error={start.failure} /></p> : null}
    {health.details.length ? <Fold label="What exactly is wrong"><dl className="nx-laya-reason">{health.details.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{String(value)}</dd></div>)}</dl></Fold> : null}
  </>;
}

/** Running or not and one action, for the chat card (the window says the same in its tool line). */
function Health({ report, onReport }) {
  const health = layaHealth(report);
  const start = useRestart(onReport);
  return (
    <section className={`nx-laya-card nx-laya-health is-${health.kind}`} aria-label="LAYA status" aria-live="polite">
      <div className="nx-laya-health-head"><StatusDot tone={health.tone} pulse={health.kind === "starting"} /><strong>{health.title}</strong></div>
      <Why health={health} start={start} report={report} />
      {health.action ? <div className="nx-laya-actions"><StartButton health={health} start={start} /></div> : null}
    </section>
  );
}

/** In the window the details wait behind a fold; the chat card shows them, it is already behind one. */
const Frame = ({ page, label, children }) => (page ? <Fold label={label}>{children}</Fold> : children);

function ComputerUse({ cu, page }) {
  if (!cu) return null;
  const rest = [cu.refused ? `${cu.refused} refused before they started` : "", cu.uncertain ? `${cu.uncertain} with an unsure result (${cu.failed} failed)` : "", cu.byUnknown ? `${cu.byUnknown} done by someone unknown` : "", cu.workflows].filter(Boolean);
  const label = cu.used ? `Work in apps on this PC: ${cu.actions ?? 0} things done` : "Work in apps on this PC";
  return (
    <Frame page={page} label={label}>
    <section className="nx-laya-card" aria-label="Computer use">
      {page ? null : <h4 className="nx-laya-h">In apps on this PC</h4>}
      {cu.used ? null : <p className="nx-laya-quiet">{[cu.line, cu.hint].filter(Boolean).join(" ")}</p>}
      {cu.used ? (
        <div className="nx-laya-stats">
          <Stat label="Clicks and keys tried" value={cu.attempts} />
          <Stat label="Sent to the app" value={cu.dispatched} />
          <Stat label="Finished" value={cu.actions} />
          <Stat label="By agents" value={cu.byAgent} />
          <Stat label="By you" value={cu.byPerson} />
          <Stat label="Got in your way" value={cu.disturbances ? `${cu.disturbances} times` : "Never"} tone={cu.disturbanceTone === "red" ? "bad" : ""} />
          <Stat label="Usual time for one" value={cu.avg} />
        </div>
      ) : null}
      {cu.used && rest.length ? <p className="nx-laya-quiet">{rest.join(". ")}.</p> : null}
    </section>
    </Frame>
  );
}

/** What it answered instead of the big model. `page`: in the window, where the tool line already says whether it runs. */
export function LayaDetail({ report, error, onReport, page = false }) {
  if (!report) {
    return (
      <section className="nx-laya-card nx-laya-health" aria-live="polite">
        <div className="nx-laya-health-head"><StatusDot tone="idle" /><strong>LAYA</strong></div>
        <p title={error || undefined}>{error ? "LAYA's activity couldn't be read just now. Neyvia will try again in a moment." : "Reading what LAYA did…"}</p>
      </section>
    );
  }
  const { totals } = report;
  const tasks = askedRows(report);
  return (
    <>
      {page ? null : <Health report={report} onReport={onReport} />}
      {hasDecisions(report) ? (
        <section className="nx-laya-card" aria-label="LAYA decisions">
          {page ? null : <h4 className="nx-laya-h">Small decisions</h4>}
          <div className="nx-laya-stats">
            <Stat label="Answered on this PC" value={totals.answered || 0} />
            <Stat label="Passed on to your main model" value={totals.escalated || 0} />
            <Stat label="Usual time to answer" value={formatMs(totals.p50Ms)} />
            {page && !totals.tokensKeptOut ? null : <Stat label="Tokens your main model did not have to read" value={formatTokens(totals.tokensKeptOut)} />}
          </div>
          {tasks.length ? <Fold label="What it was asked">
            <div className="nx-laya-rows">{tasks.map(row => (
              <div key={row.label} className="nx-laya-row">
                <span className="nx-laya-task" title={row.ids.join("\n")}>{row.label}</span>
                <span className="nx-laya-figures" title={row.keptOut > 0 ? `${formatTokens(row.keptOut)} tokens the main model did not have to read` : undefined}>{row.answered ? `${row.answered} answered here` : ""}{row.answered && row.escalated ? ", " : ""}{row.escalated ? `${row.escalated} passed on` : ""}</span>
              </div>))}</div>
          </Fold> : null}
          {report.recent?.length ? <Fold label="The latest few">
            <div className="nx-laya-rows">{report.recent.slice(0, 5).map((row, index) => (
              <div key={`${row.at}-${index}`} className="nx-laya-row"><span className="nx-laya-task" title={row.task}>{askedLabel(row.task)}: {outcomeLabel(row.outcome)}{outcomeReason(row) ? <small>{outcomeReason(row)}</small> : null}</span><span className="nx-laya-figures">{when(row.at)}</span></div>))}</div>
          </Fold> : null}
          {report.boundary ? (page ? <Fold label="How this is counted"><p className="nx-laya-quiet">{report.boundary}</p></Fold> : <p className="nx-laya-quiet">{report.boundary}</p>) : null}
        </section>
      ) : ["ready", "partial"].includes(layaHealth(report).kind) ? <p className="nx-laya-quiet">Nothing answered yet. Each small decision an agent hands to LAYA shows here.</p> : null}
      <ComputerUse cu={computerUseView(report.computerUse)} page={page} />
      <LayaLearned instant={report.instant} page={page} />
    </>
  );
}

/** LAYA as a window of its own (NxStage app "laya"): whether it runs and the one way to start it on top, what it did below. */
export function NxLayaApp() {
  const { report, error, apply } = useLayaReport(true);
  const health = layaHealth(report);
  const start = useRestart(apply);
  return (
    <AppFrame className="nx-laya-app" label="LAYA" title={report ? health.title : ""} action={report ? <StartButton health={health} start={start} /> : null}>
      <div className="nx-desk-page nx-laya-detail">
        {report ? <div className="nx-laya-why"><p>LAYA is the small model on this PC. It answers easy questions, like which button an agent should press, so your main model has less to read.</p>{health.kind === "ready" ? <Notices report={report} /> : <Why health={health} start={start} report={report} />}</div> : null}
        <LayaDetail report={report} error={error} onReport={apply} page />
      </div>
    </AppFrame>
  );
}
