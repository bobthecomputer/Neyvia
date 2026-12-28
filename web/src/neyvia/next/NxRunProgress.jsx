import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { Fragment } from "react";
import "./nxCrewPanel.css";

import { ago, clockTime, mapPlace, mapRange, progressOf } from "./nxRunViewModel.js";

// Progress points (the run board, the crew panel): every dot is something an agent really did, a step of its own
// plan or a report it made at that time; a working agent's current step glows at the tip. The progress map lays
// the whole crew on one real time axis, one lane each, so a glance shows who moved, when, and who is quiet.

const TONE = { running: "live", unknown: "muted", idle: "muted", done: "green", interrupted: "amber", error: "red", blocked: "red", waiting: "amber" };

/** Same reported checklist and activity time in the parent chat, dashboard and crew. No estimated progress. */
export function TaskProgress({ row, now = Date.now(), checklist = true }) {
  const progress = progressOf(row);
  const current = progress.kind === "plan" ? progress.points.find(point => point.state === "current") : null;
  const stamp = row.lastActiveAt || row.lastActivityAt || row.lastActionAt || row.endedAt;
  const epoch = typeof stamp === "number" ? stamp * (stamp < 1e12 ? 1000 : 1) : Date.parse(stamp || "");
  const last = Number.isFinite(epoch) ? epoch : null;
  return <div className={`nx-task-progress is-${TONE[row.status] || "muted"}`}>
    {current && (row.status === "running" || row.state === "working") ? <p className="nx-task-current" aria-live="polite">{current.text}</p> : null}
    {row.blocker ? <p className="nx-task-blocker" role="status">{row.blocker}</p> : null}
    {row.readError ? <p className="nx-task-blocker">Couldn't read its progress: {(<ErrorNotice error={row.readError} />)}</p> : null}
    {last ? <span className="nx-task-updated" title={new Date(last).toLocaleString("en-GB")}>Last activity {ago(last, now)}</span> : null}
    {checklist && progress.kind === "plan" && progress.points.length ? <details className="nx-task-checklist">
      <DisclosureSummary>{progress.done} of {progress.points.length} done <span>· Its checklist</span></DisclosureSummary>
      <ProgressTrack row={row} list now={now} />
    </details> : null}
  </div>;
}

/** One agent's points as a row of dots (`list`: also as a short timeline with words). */
export function ProgressTrack({ row, list = false, now = Date.now() }) {
  const progress = progressOf(row);
  const points = progress.kind === "plan" ? progress.points : [...progress.points, ...(progress.tip ? [progress.tip] : [])];
  if (!points.length) return null;
  const shown = points.slice(-12);
  const label = progress.kind === "plan" ? `${progress.done} of ${points.length} steps of its plan done` : `${progress.done} ${progress.done === 1 ? "report" : "reports"} so far${progress.tip ? ", working on the next" : ""}`;
  const short = progress.kind === "plan" ? `${progress.done}/${points.length} steps`
    : progress.done ? `${progress.done} ${progress.done === 1 ? "report" : "reports"}${progress.tip ? " · next under way" : ""}` : progress.tip ? "No report yet · running action" : row.status === "running" ? "No report yet · action unknown" : "No report yet";
  return (
    <div className={`nx-pp is-${TONE[row.status] || "muted"}`}>
      <div className="nx-pp-track" role="img" aria-label={label}>
        {points.length > shown.length ? <span className="nx-pp-more">+{points.length - shown.length}</span> : null}
        {shown.map((point, index) => (
          <Fragment key={`${index}:${point.text}`}>
            {index ? <i className={`nx-pp-link is-${point.state}`} /> : null}
            <span className={`nx-pp-dot is-${point.state}`} title={`${point.text}${point.at ? ` · ${ago(point.at, now)}` : ""}`} />
          </Fragment>
        ))}
        <span className="nx-pp-count" title={label}>{list ? label : short}</span>
      </div>
      {list ? (
        <ol className="nx-pp-list">
          {(progress.kind === "plan" ? points : points.slice(-5)).map((point, index) => (
            <li key={`${index}:${point.text}`} className={`is-${point.state}`}>
              <span className="nx-pp-dot" aria-hidden="true" />
              <span className="nx-pp-text">{point.text}</span>
              {point.at ? <span className="nx-pp-when">{point.state === "current" ? "now" : ago(point.at, now)}</span> : null}
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

/** The whole crew on one time axis: a lane per agent, a dot per report at its real time, the live tip at now. */
export function ProgressMap({ rows, now = Date.now(), onFind, compact = false }) {
  if (!rows.length) return null;
  const range = mapRange(rows, now);
  const ticks = [0, 0.5, 1].map(place => range.start + place * range.span);
  return (
    <div className={`nx-pmap${compact ? " is-compact" : ""}`} role="group" aria-label="Progress map: every agent on one time line">
      {rows.map(row => {
        const progress = progressOf(row);
        const tone = TONE[row.status] || "muted";
        const begun = row.sawStart !== false ? Date.parse(row.startedAt || "") : NaN;
        const first = progress.points.find(point => point.at)?.at;
        const from = Number.isFinite(begun) ? begun : first ?? null;
        const last = progress.tip ? progress.tip.at : progress.points.at(-1)?.at ?? from;
        return (
          <button key={row.id} type="button" className={`nx-pmap-lane is-${tone}`} onClick={() => onFind?.(row.id)}
            title={`${row.title}${row.nickname ? ` (${row.nickname})` : ""}: ${progress.kind === "plan" ? `${progress.done} of ${progress.points.length} plan steps done` : `${progress.done} reports`}. Click to find it.`}>
            <span className="nx-pmap-name">{row.nickname || row.title}</span>
            <span className="nx-pmap-track">
              {from != null && last != null ? <i className="nx-pmap-span" style={{ left: `${mapPlace(from, range) * 100}%`, width: `${Math.max(0.5, (mapPlace(last, range) - mapPlace(from, range)) * 100)}%` }} /> : null}
              {progress.kind === "plan" ? (
                <i className="nx-pmap-plan" style={{ width: `${progress.points.length ? (progress.done / progress.points.length) * 100 : 0}%` }} />
              ) : progress.points.filter(point => point.at).map((point, index) => (
                <span key={index} className="nx-pmap-dot" style={{ left: `${mapPlace(point.at, range) * 100}%` }} title={`${point.text} · ${clockTime(point.at)}`} />
              ))}
              {progress.tip ? <span className="nx-pmap-dot is-tip" style={{ left: `${mapPlace(progress.tip.at, range) * 100}%` }} title={`Running since ${clockTime(progress.tip.at)}: ${progress.tip.text}`} /> : null}
            {row.status === "running" && !progress.tip ? <i className="nx-pmap-dot" style={{ left: "100%", opacity: 0.4 }} aria-label="Agent observed running; current action unknown" /> : null}</span>
          </button>
        );
      })}
      <div className="nx-pmap-axis" aria-hidden="true">
        <span />
        <span className="nx-pmap-ticks">{ticks.map((tick, index) => <span key={tick}>{index === 2 ? "now" : clockTime(tick)}</span>)}</span>
      </div>
    </div>
  );
}
