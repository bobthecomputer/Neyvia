import {useState} from "react";
import {Check, CircleAlert, Copy, Square} from "lucide-react";
import {shortPath} from "./nxMachine.js";
import {Button, Icon, IconButton, Spinner, StatusDot, useTick} from "./nxPrimitives.jsx";
import {when} from "./nxWhen.js";
export function Missing({ items, title }) {
  if (!items?.length) return null;
  return (
    <div className="nx-ms-missing">
      {title ? <p className="nx-ms-missing-title">{title}</p> : null}
      <ul>
        {items.map(item => (
          <li key={item.id}>
            <span>{item.label}{item.why ? <em>, {item.why}</em> : null}</span>
            <strong>{item.size}</strong>
            <code title={item.how}>{item.how}</code>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Check1({ ok, children, detail }) {
  return (
    <li className={`nx-ms-check${ok ? " is-ok" : ""}`}>
      <Icon as={ok ? Check : CircleAlert} size={13} />
      <span>{children}</span>
      {detail ? <em>{detail}</em> : null}
    </li>
  );
}

export function CopyPath({ path }) {
  const [done, setDone] = useState(false);
  if (!path) return null;
  return (
    <span className="nx-ms-path">
      <code title={path}>{shortPath(path)}</code>
      <IconButton icon={done ? Check : Copy} label="Copy path" onClick={() => {
        void navigator.clipboard?.writeText(path).then(() => { setDone(true); setTimeout(() => setDone(false), 1400); });
      }} />
    </span>
  );
}

const JOB_WORDS = { build: "Build", install: "Install", setup: "Download" };
const ENDED = { done: "finished", failed: "failed", stopped: "stopped", interrupted: "stopped when Neyvia closed" };
const TONE = { done: "green", failed: "red", stopped: "idle", interrupted: "caution" };

/** One build, install or download job. A running build or install can be stopped: Stop ends every program the job
 *  started (neyvia.mobile.stop) and keeps what was already built. */
export function JobLine({ job, onStop }) {
  const [stopping, setStopping] = useState(false);
  useTick(job?.status === "running", 1000);
  if (!job) return null;
  const running = job.status === "running";
  const stoppable = running && job.kind !== "setup" && onStop;
  return (
    <div className={`nx-ms-job is-${job.status}`}>
      {running ? <Spinner size={11} /> : <StatusDot tone={TONE[job.status] || "red"} />}
      <span>{running ? `${JOB_WORDS[job.kind] || "Job"}: ${job.step}` : `${JOB_WORDS[job.kind] || "Job"} ${ENDED[job.status] || job.status}`}</span>
      <em>{when(job.finishedAt || job.startedAt)}</em>
      {stoppable ? (
        <Button size="sm" variant="outline" icon={Square} disabled={stopping || job.stopRequested} className="nx-ms-stop"
          onClick={async () => { setStopping(true); try { await onStop(job); } finally { setStopping(false); } }}>
          {stopping || job.stopRequested ? "Stopping" : "Stop"}
        </Button>
      ) : null}
      {job.status === "stopped" && job.killed?.length ? <small>Ended {job.killed.length} program{job.killed.length > 1 ? "s" : ""} it had started.</small> : null}
      {job.error ? <pre>{job.error}</pre> : null}
    </div>
  );
}

