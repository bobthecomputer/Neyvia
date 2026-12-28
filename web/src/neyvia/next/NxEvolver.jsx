import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, CircleDashed, EyeOff, FlaskConical, MessageSquarePlus, Play, RefreshCw, X } from "lucide-react";

import "./nxEvolver.css";
import { callNx } from "./nxApi.js";
import { sendToChat } from "./nxDocsApi.js";
import { os } from "./nxOsStore.js";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { Facts } from "./NxDesk.jsx";
import { when } from "./nxWhen.js";
import { Button, CloseButton, Icon, local, Popover, Segmented, Sheet, useMedia } from "./nxPrimitives.jsx";
import {
  explainTrial, formatValue, groupFamilies, headlineStats, jobActive, jobOutcomes, jobState, latestDecisive, objectiveLabel,
  objectiveOrder, percentChange, runBudget, seconds,
} from "./nxEvolverModel.js";
import { Hash, Lineage, Panels, ParetoFront, TrialCard, Verdict } from "./NxEvolverParts.jsx";

// Improve: what is being made shorter or better is on the left, and for the open one whether the last try was kept, then
// every try. The measurements behind a verdict are folded. It reads the same frozen state the model reads with
// neyvia.evolver.* (state, receipt, lineage, genome, run, job); only built-in domains run, and judges, panels and scoring
// are locked and never editable here.

const DOMAIN_KEY = "evolver.domain";
const JOB_KEY = "evolver.job";

function useEvolverState() {
  const [state, setState] = useState({ status: "loading", domains: [], error: "" });
  const alive = useRef(true);
  const load = useCallback(async () => {
    setState(previous => ({ ...previous, refreshing: previous.status === "ready" }));
    try {
      const result = await callNx("evolver_state_command", {});
      if (alive.current) setState({ status: "ready", domains: result?.domains || [], scope: result?.scope || "", error: "" });
    } catch (error) {
      if (alive.current) setState(previous => ({ ...previous, status: previous.domains.length ? "ready" : "error", refreshing: false, error: error?.message || "Improve didn't answer." }));
    }
  }, []);
  useEffect(() => { alive.current = true; void load(); return () => { alive.current = false; }; }, [load]);
  return { ...state, refresh: load };
}

/** The last run started from this screen, followed until it finishes (also after a reload). */
function useJob(onFinished) {
  const [saved, setSaved] = useState(() => local.get(JOB_KEY, null));
  const [job, setJob] = useState(null);
  const [error, setError] = useState("");
  const finished = useRef(onFinished);
  finished.current = onFinished;
  useEffect(() => {
    if (!saved?.id) { setJob(null); return undefined; }
    let alive = true;
    let timer = 0;
    let wasActive = false;
    const poll = async () => {
      try {
        const result = await callNx("evolver_job_command", { requestId: saved.id });
        if (!alive) return;
        setJob(result?.job || null); setError("");
        if (jobActive(result?.job)) { wasActive = true; timer = setTimeout(poll, 4000); }
        else if (wasActive) finished.current?.();
      } catch (problem) {
        if (!alive) return;
        setError(problem?.message || "The run can't be read.");
        timer = setTimeout(poll, 8000);
      }
    };
    void poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [saved?.id]);
  const follow = useCallback(value => { local.set(JOB_KEY, value); setSaved(value); }, []);
  return { saved, job, error, follow, update: setJob };
}

function RunForm({ domain, family, budget, onStarted, onClose }) {
  const [trials, setTrials] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef("");
  const start = async () => {
    setBusy(true); setError("");
    // One id per attempt: a retry after a network error replays the same job instead of starting a second one.
    if (!requestId.current) requestId.current = `ui-${domain.id}-${Date.now().toString(36)}`;
    try {
      const result = await callNx("evolver_run_command", { domain: domain.id, requestId: requestId.current, maxTrials: trials });
      onStarted({ id: requestId.current, domain: domain.id }, result?.job);
    } catch (problem) {
      setError(problem?.message || "The run didn't start.");
      if (problem?.code !== "network") requestId.current = "";
    } finally { setBusy(false); }
  };
  const minutes = Math.round((Number(domain.budget?.max_seconds) || 0) / 60);
  return (
    <div className="nx-evo-run">
      <p><strong>{family.name}</strong>, {budget.left} of {budget.max} tries left</p>
      {budget.options.length > 1 ? <Segmented label="How many tries" value={trials} onChange={setTrials} options={budget.options.map(value => ({ value, label: value === 1 ? "One try" : `${value} tries` }))} /> : null}
      <p className="nx-evo-muted">A model writes a shorter text. It and the current one then do the same {domain.budget?.min_pairs || 10} tasks, then tasks kept aside, then new ones. Up to {minutes} minutes a try. Only the current version in this workspace can change.</p>
      {error ? <p className="nx-evo-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      <div className="nx-evo-run-actions">
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button variant="primary" icon={Play} disabled={busy} onClick={start}>{busy ? "Starting" : "Start"}</Button>
      </div>
    </div>
  );
}

function RunButton({ domain, family, budget, onStarted, phone, disabled }) {
  const [open, setOpen] = useState(false);
  const anchor = useRef(null);
  const started = (saved, job) => { setOpen(false); onStarted(saved, job); };
  const form = <RunForm domain={domain} family={family} budget={budget} onStarted={started} onClose={() => setOpen(false)} />;
  return (
    <>
      <Button ref={anchor} variant="primary" icon={Play} disabled={disabled} title="Write a shorter version and test it against the current one" onClick={() => setOpen(true)}>Try a shorter version</Button>
      {phone
        ? <Sheet open={open} onClose={() => setOpen(false)} title="Try a shorter version">{form}</Sheet>
        : <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} placement="bottom-end" width={360} label="Try a shorter version">{form}</Popover>}
    </>
  );
}

function JobCard({ job, saved, error, onDismiss, onShowTrial, onStopped }) {
  const [stopping, setStopping] = useState(false);
  if (!saved?.id) return null;
  // Stop ends the worker for real (evolver.cancel); the X only stops following the run here.
  const stop = async () => {
    setStopping(true);
    try {
      const result = await callNx("evolver_cancel_command", { requestId: saved.id });
      if (result?.job) onStopped(result.job);
      os.notify({ level: "info", message: "Run stopped. The current version stays." });
    } catch (problem) {
      os.notify({ level: "warning", message: problem?.message || "The run could not be stopped." });
    } finally { setStopping(false); }
  };
  const view = jobState(job?.state);
  const outcomes = jobOutcomes(job);
  const took = job?.finished && job?.created ? seconds(job.finished - job.created) : "";
  const running = jobActive(job);
  return (
    <div className="nx-desk-jobs nx-evo-job" aria-live="polite" aria-label="Latest run">
      <div className={`nx-desk-job is-${running ? "running" : job?.state === "failed" ? "failed" : "done"}`}>
        <span className="nx-desk-job-text">
          <strong title={saved.id}>{error ? "The run can't be read" : job ? view.word : "Reading the run"}</strong>
          <span>{error ? <ErrorNotice error={error} /> : job ? [job.payload?.maxTrials ? `${job.payload.maxTrials} ${job.payload.maxTrials > 1 ? "tries" : "try"}` : "", took ? `took ${took}` : "",
            job.state === "failed" && job.error ? `${job.error.split(/;\s*raw receipt/i)[0]}. The current version stays` : ""].filter(Boolean).join(", ") : ""}</span>
        </span>
        {outcomes.map(outcome => (
          <button key={`${outcome.domain}-${outcome.trial}`} type="button" className="nx-evo-link" onClick={() => onShowTrial(outcome.domain, outcome.trial)}>
            Try {outcome.trial ?? "?"}: <Verdict state={outcome.state} />
          </button>
        ))}
        {running ? <Button variant="outline" loading={stopping} disabled={stopping} onClick={() => void stop()} title="End this run now: the try is kept as interrupted and the current version stays">Stop</Button> : null}
        <CloseButton label="Hide this line (the run keeps going)" onClick={onDismiss} />
        {running ? <span className="nx-desk-job-bar" aria-hidden="true" /> : null}
      </div>
    </div>
  );
}

/** The latest try in one sentence, why, and what moved. */
function Summary({ domain, family }) {
  const receipt = latestDecisive(domain.receipts);
  const why = explainTrial(receipt, domain.objectives, family.id);
  const headline = headlineStats(receipt);
  const good = why.tone === "green";
  return (
    <section className={`nx-desk-verdict is-${good ? "good" : why.tone === "red" ? "bad" : "none"}`} aria-label="Current state">
      {receipt ? (
        <>
          <header>
            <span className="nx-desk-verdict-mark"><Icon as={good ? Check : why.tone === "red" ? X : CircleDashed} size={18} /></span>
            <strong>{good ? "The last try was kept" : why.tone === "red" ? "The last try was not better" : "The last try did not finish"}</strong>
            <span className="nx-desk-muted">{when((receipt.finished || receipt.started || 0) * 1000)}</span>
          </header>
          <ul className="nx-desk-findings">{why.reasons.map(reason => <li key={reason}><span>{reason}</span></li>)}</ul>
          {headline ? <Facts rows={objectiveOrder(headline.statistics).map(name => {
            const stat = headline.statistics[name];
            const change = percentChange(stat.incumbent_mean, stat.candidate_mean);
            return [objectiveLabel(name, family.id), `${formatValue(name, stat.incumbent_mean)} before, ${formatValue(name, stat.candidate_mean)} in this try${change ? ` (${change})` : ""}${stat.noninferior === false ? ", could be worse" : ""}`];
          })} /> : null}
        </>
      ) : <Empty icon={FlaskConical} title="Nothing tried yet" line="A try writes a shorter version and tests it on the same tasks as the one in use." />}
    </section>
  );
}

// What the lab is for, said plainly, and a first step that goes through the chat (never sent by itself).
const START_DRAFT = "In Improve, start a trial: try a shorter version of the instructions agents get for Notes (its manual), test it against the current one on the same tasks, and keep it only if it does at least as well. Show me the result there before anything changes.";

const startInChat = ({ session, nav, onShowChat }) => {
  const where = sendToChat(START_DRAFT, { session, onNewChat: nav?.onNewChat, onShowChat, local, request: true });
  os.notify({ level: "success", message: where === "chat" ? "It is in your chat's message box. Read it, then send it." : "It is in a new chat's message box. Read it, then send it." });
};

export function NxEvolver({ target, session, nav, onShowChat }) {
  const phone = useMedia("(max-width: 760px)");
  const data = useEvolverState();
  const families = useMemo(() => groupFamilies(data.domains), [data.domains]);
  const [domainId, setDomainId] = useState(() => (typeof target === "string" && target) || local.get(DOMAIN_KEY, ""));
  const [focusTrial, setFocusTrial] = useState(null);
  const [showing, setShowing] = useState("work");
  const run = useJob(data.refresh);

  const all = families.flatMap(family => family.versions);
  const domain = all.find(row => row.id === domainId) || families[0]?.current || null;
  const family = domain ? families.find(entry => entry.versions.includes(domain)) : null;
  const choose = id => { setDomainId(id); local.set(DOMAIN_KEY, id); setFocusTrial(null); setShowing("work"); };

  const chat = { session, nav, onShowChat };
  if (data.status === "loading") return <PaneLoading what="Improve" shape="rows" onRetry={data.refresh} />;
  if (data.status === "error") return <Empty icon={FlaskConical} title="Improve can't be read right now" line={<ErrorNotice error={data.error} />} action={<Button variant="outline" icon={RefreshCw} onClick={data.refresh}>Try again</Button>} />;
  if (!domain) return <Empty icon={FlaskConical} title="Make your agents' instructions shorter" line="It writes a shorter version, tests it on the same tasks as the one in use, and keeps it only when it does at least as well."
    action={<Button variant="primary" icon={MessageSquarePlus} title="Puts a message in the chat. Nothing runs until you send it." onClick={() => startInChat(chat)}>Start in a chat</Button>} />;
  const budget = runBudget(domain, family.current);
  const receipts = [...(domain.receipts || [])].sort((a, b) => b.trial_number - a.trial_number);
  const showTrial = (id, trial) => { choose(id); setFocusTrial(trial); };
  const started = (saved, job) => { run.follow(saved); if (job) void data.refresh(); };
  const old = domain !== family.current;
  const tries = count => `${count} ${count === 1 ? "try" : "tries"}`;
  const lastOf = entry => {
    const last = latestDecisive(entry.current.receipts);
    return last ? `${explainTrial(last, entry.current.objectives, entry.id).tone === "green" ? "Last try kept" : "Last try not better"}, ${tries(entry.totalTrials)}` : "Nothing tried yet";
  };

  return (
    <AppFrame className="nx-evo" label="Improve" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show what is being improved" listLabel="What is being improved"
      title={family.name} titleHint={family.goal} status={old ? `version ${domain.version}, kept as history` : null}
      action={old || budget.blocked ? null : <RunButton domain={domain} family={family} budget={budget} phone={phone} disabled={jobActive(run.job)} onStarted={started} />}
      menu={<Menu label="More for this one" items={[
        { id: "chat", label: "Start one in a chat", icon: MessageSquarePlus, onSelect: () => startInChat(chat) },
        { id: "read", label: "Read it again", icon: RefreshCw, onSelect: data.refresh },
        run.saved?.id && { id: "hide", label: "Stop showing the last run", icon: EyeOff, onSelect: () => run.follow(null) }]} />}
      list={<>
        <Section title="Being improved">{families.map(entry => <Row key={entry.id} title={entry.name} line={lastOf(entry)} current={entry === family && !old} onOpen={() => choose(entry.current.id)} />)}</Section>
        {family.versions.length > 1 ? <Section title="Earlier versions">
          {family.versions.filter(row => row !== family.current).reverse().map(row => <Row key={row.id} title={`Version ${row.version}`} meta={tries(Number(row.trials) || 0)} current={row === domain} onOpen={() => choose(row.id)} />)}
        </Section> : null}
      </>}>
      <div className="nx-desk-page">
        {data.error ? <p className="nx-desk-problem" role="alert"><span><ErrorNotice error={data.error} /></span></p> : null}
        <JobCard job={run.job} saved={run.saved} error={run.error} onDismiss={() => run.follow(null)} onShowTrial={showTrial} onStopped={stopped => { run.update(stopped); void data.refresh(); }} />
        {budget.blocked && !old ? <p className="nx-desk-needs" role="status">{budget.blocked}</p> : null}
        <Summary domain={domain} family={family} />
        {receipts.length ? <Section title="Every try" count={receipts.length}>
          <ul className="nx-evo-trials">{receipts.map(receipt => <TrialCard key={`${domain.id}-${receipt.id}-${focusTrial === receipt.trial_number}`} receipt={receipt} domain={domain} family={family.id} defaultOpen={focusTrial === receipt.trial_number} />)}</ul>
        </Section> : null}
        <div className="nx-evo-more">
          <Fold label="Better against shorter, on one chart"><ParetoFront domain={domain} family={family.id} /></Fold>
          <Fold label="The tasks it is tested on"><Panels domain={domain} /></Fold>
          <Fold label="Where each version came from"><Lineage domain={domain} /></Fold>
          <Fold label="Limits and locked checks"><Facts rows={[
            ["Version in use", <Hash key="now" value={domain.incumbent} />], ["Tries", `${budget.used} of ${budget.max} in version ${domain.version}, ${family.totalTrials} in all`], ["Task runs", `${domain.evaluations} of ${domain.budget?.max_evaluations}`],
            ["Task sets kept aside", `${(domain.held_out_used || []).length} of ${(domain.panels || []).filter(panel => panel.role !== "discovery").length} used`], ["How sure it must be", `error risk ${domain.budget?.alpha}, at least ${domain.budget?.min_pairs} pairs`],
            ["What counts", family.fitness], ["Judge files", domain.frozen_lock?.ok === false ? "Changed, needs review" : `${Object.keys(domain.judge_hashes || {}).length} locked`]]} /></Fold>
        </div>
      </div>
    </AppFrame>
  );
}
