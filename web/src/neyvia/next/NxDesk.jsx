// Shared pieces of the desks (Unity, Roblox, Security, Reverse engineering): what one press did, what runs now, LAYA's
// verdict in words, saved pictures, plain facts, and handing the work to a chat. The layout is NxAppFrame's.
import { useRef, useState } from "react";
import { Check, CircleStop, TriangleAlert, X } from "lucide-react";

import "./nxDesk.css";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Button, CloseButton, Icon, Spinner, local, useTick } from "./nxPrimitives.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { Empty, Fold } from "./NxPage.jsx";
import { sendToChat } from "./nxDocsApi.js";
import { pictureUrl, pressDesk } from "./nxDeskApi.js";
import { when } from "./nxWhen.js";
import { ServiceImg } from "./NxServiceImg.jsx";

/** One click: its busy state and its failure, kept next to the button that made it. */
export function usePress(app, reload) {
  const [busy, setBusy] = useState("");
  const [problem, setProblem] = useState("");
  // A second press while the first is under way is the same press: it waits for that one, it never starts a second project.
  const flying = useRef(new Map());
  const press = (verb, args, key = verb) => {
    if (flying.current.has(key)) return flying.current.get(key);
    setBusy(key); setProblem("");
    const once = (async () => {
      try {
        const result = await pressDesk(app, verb, args);
        if (result?.ok === false) setProblem(result.error || result.plain || "It did not work.");
        await reload?.();
        return result;
      } catch (failure) {
        setProblem(failure.message);
        return null;
      } finally { flying.current.delete(key); setBusy(""); }
    })();
    flying.current.set(key, once);
    return once;
  };
  return { press, busy, problem, clear: () => setProblem("") };
}

export function Problem({ text }) {
  if (!text) return null;
  return <p className="nx-desk-problem" role="alert"><Icon as={TriangleAlert} size={14} /><span><ErrorNotice error={text} /></span></p>;
}

/** The state is still being read, or could not be. */
export function Loading({ what, error, reload }) {
  if (!error) return <PaneLoading what={what} shape="rows" onRetry={reload} />;
  return <Empty icon={TriangleAlert} title="This screen could not read the PC" line={<ErrorNotice error={error} />} action={<Button variant="outline" onClick={reload}>Try again</Button>} />;
}

const elapsed = since => {
  const seconds = Math.max(0, Math.round((Date.now() - Date.parse(since)) / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
};

/** Background runs started from this screen: what runs now, and how the last ones ended (dismissable). */
export function Jobs({ app, jobs = [], reload, target }) {
  const [hidden, setHidden] = useState(() => local.get(`desk.jobs.${app}`, []));
  const rows = jobs.filter(job => (!target || job.target === target) && !hidden.includes(job.id))
    .filter((job, index) => job.state === "running" || (index === 0 && job.state !== "done"));
  useTick(rows.some(job => job.state === "running"), 1000);
  const { press, busy, problem } = usePress(app, reload);
  const dismiss = id => { const next = [...hidden, id].slice(-40); setHidden(next); local.set(`desk.jobs.${app}`, next); };
  if (!rows.length) return null;
  return (
    <div className="nx-desk-jobs" aria-live="polite">
      {rows.map(job => job.state === "running" ? (
        <div key={job.id} className="nx-desk-job is-running">
          <Spinner size={14} />
          <span className="nx-desk-job-text"><strong>{job.title}</strong><span>{elapsed(job.startedAt)}</span></span>
          {job.stoppable ? <Button variant="outline" icon={CircleStop} loading={busy === job.id} onClick={() => press("stop", { job: job.id }, job.id)}>Stop</Button> : null}
          <span className="nx-desk-job-bar" aria-hidden="true" />
        </div>
      ) : (
        <div key={job.id} className={`nx-desk-job is-${job.state}`}>
          <Icon as={TriangleAlert} size={14} />
          <span className="nx-desk-job-text"><strong>{job.title}</strong><span>{job.line}. {when(job.finishedAt || job.startedAt)}</span></span>
          <CloseButton label="Dismiss" onClick={() => dismiss(job.id)} />
        </div>
      ))}
      <Problem text={problem} />
    </div>
  );
}

/** LAYA's verdict in words: passed or what is wrong, warnings folded, goal misses named. `line` says when and how long. */
/** `unsure`: the headline when the check itself could not finish, so it is neither passed nor failed. */
export function Verdict({ verdict, passed = "Passed", failed = "Needs work", unsure: doubt = "", unknown = "Not known yet", line: about = "" }) {
  if (!verdict) return null;
  // Neither passed nor failed: something it needed was never seen. That is not a failure.
  const unsure = doubt || (verdict.goal === null ? unknown : "");
  const unseen = (verdict.unobserved || []).map(row => typeof row === "string" ? row : row?.text || "").filter(Boolean);
  const errors = verdict.errors || [];
  const warnings = verdict.warnings || [];
  const misses = verdict.goals?.misses || [];
  const good = verdict.goal;
  const group = rows => {
    const seen = new Map();
    for (const row of rows) {
      const key = row.id;
      const entry = seen.get(key) || { text: row.text, subjects: [], count: 0 };
      entry.count += 1;
      if (row.subject && !entry.subjects.includes(row.subject)) entry.subjects.push(row.subject);
      seen.set(key, entry);
    }
    return [...seen.values()];
  };
  const line = row => (
    <li key={row.text}>
      <span>{row.text}{row.count > 1 ? <em>{row.count} times</em> : null}</span>
      {row.subjects.length ? <code>{row.subjects.slice(0, 6).join(", ")}{row.subjects.length > 6 ? ` +${row.subjects.length - 6}` : ""}</code> : null}
    </li>
  );
  return (
    <section className={`nx-desk-verdict ${unsure ? "is-unsure" : good ? "is-good" : "is-bad"}`} aria-label="Verdict">
      <header>
        <span className="nx-desk-verdict-mark"><Icon as={unsure ? TriangleAlert : good ? Check : X} size={18} /></span>
        <strong>{unsure || (good ? passed : failed)}</strong>
        {about ? <span className="nx-desk-muted">{about}</span> : null}
      </header>
      {errors.length || misses.length ? (
        <ul className="nx-desk-findings">
          {group(errors).map(line)}
          {misses.map(miss => <li key={miss}><span>Not yet: {miss}</span></li>)}
        </ul>
      ) : null}
      {unseen.length ? <ul className="nx-desk-findings">{unseen.map(text => <li key={text}><span>{text}</span></li>)}</ul> : null}
      {verdict.details?.length && !good ? <pre className="nx-desk-pre">{verdict.details.join("\n")}</pre> : null}
      {warnings.length ? (
        <Fold label={`${verdict.warningCount} to keep an eye on`}><ul className="nx-desk-findings">{group(warnings).map(line)}</ul></Fold>
      ) : null}
    </section>
  );
}

/** A saved frame sheet; click to see it full size. */
export function Shot({ path, label }) {
  const [open, setOpen] = useState(false);
  const [gone, setGone] = useState(false); // the run's folder was cleaned since
  if (!path || gone) return null;
  return (
    <>
      <button type="button" className="nx-desk-shot nx-app-plate" onClick={() => setOpen(true)} aria-label={`Open ${label} full size`}>
        <ServiceImg src={pictureUrl(path)} alt={label} loading="lazy" onError={() => setGone(true)} />
      </button>
      {open ? (
        <div className="nx-desk-lightbox" role="dialog" aria-modal="true" aria-label={label} onClick={() => setOpen(false)}
          onKeyDown={event => event.key === "Escape" && setOpen(false)}>
          <ServiceImg src={pictureUrl(path)} alt={label} />
          <CloseButton size="lg" label="Close" autoFocus onClick={() => setOpen(false)} />
        </div>
      ) : null}
    </>
  );
}

/** Hands the work to the chat beside the screen (or a new one), with what the screen knows already written. */
export const askAgent = (text, { session, nav, onShowChat }) => sendToChat(text, { session, onNewChat: nav?.onNewChat, onShowChat, local, request: true });

/** Plain facts, one per line: [name, value] pairs; empty values are left out. */
export function Facts({ rows }) {
  const shown = rows.filter(([, value]) => value != null && value !== "");
  return shown.length ? <dl className="nx-desk-facts">{shown.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl> : null;
}

/** A one-field form: what to type, and the button that uses it. */
export function AddForm({ label, hint = "", placeholder, action, busy, onSubmit, children, variant = "primary", icon, mono = false, start = "" }) {
  const [value, setValue] = useState(start); // start: what was typed before the form had to make room, so a small mistake is corrected, not typed again
  return (
    <form className="nx-desk-add" onSubmit={async event => {
      event.preventDefault();
      if (!value.trim() || busy) return;
      if (await onSubmit(value.trim())) setValue("");
    }}>
      <label><span>{label}</span>
        <input className={`nx-input${mono ? " is-mono" : ""}`} value={value} placeholder={placeholder} spellCheck={false} onChange={event => setValue(event.target.value)} /></label>
      {children}
      <Button type="submit" variant={variant} icon={icon} loading={busy} disabled={!value.trim()}>{action}</Button>
      {hint ? <p className="nx-desk-muted">{hint}</p> : null}
    </form>
  );
}
