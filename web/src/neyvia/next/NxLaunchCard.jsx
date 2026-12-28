import { useEffect, useMemo, useState } from "react";
import "./nxLaunch.css";
import { callNx } from "./nxApi.js";
import { Button, Spinner } from "./nxPrimitives.jsx";
import { ModelPicker } from "./NxModelPicker.jsx";
import { useProviderOptions } from "./NxComposer.jsx";
import { PlanText } from "./NxPlanLines.jsx";

// The start card: the agent proposes the sessions, the person adjusts and starts them here. Nothing starts before
// the click, and the click is the yes for exactly what the card shows.

const APPS = { "claude-code": "Claude Code", codex: "Codex", opencode: "OpenCode", neyvia: "Neyvia" };
const ACCESS = { "read-only": "Only read", workspace: "Read and edit" };

// The person's changes outlive a redraw of the chat, which makes the card anew.
const kept = new Map();
const answered = new Map();
const proposed = list => (Array.isArray(list) ? list : []).map(item => ({
  ...item, app: item.app || item.agent || "claude-code", access: item.access || "read-only", include: item.include !== false,
}));

function openChat(id) {
  const params = new URLSearchParams(window.location.search);
  params.set("chat", id); params.delete("view");
  window.history.pushState(null, "", `${window.location.pathname}?${params}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

function SessionModel({ row, onChange }) {
  const options = useProviderOptions(row.app, null);
  const models = options?.models || [];
  // An agent writes a short name ("sonnet"); the list holds exact ones.
  const named = row.model ? models.find(model => model.id === row.model) || models.find(model => `${model.id} ${model.label}`.toLowerCase().includes(row.model.toLowerCase())) : null;
  return (
    <ModelPicker app={row.app} models={models} loading={!options} unavailable={options?.unavailable}
      value={named?.id || row.model || null} effort={row.effort || null}
      onChange={({ model, effort }) => onChange({ model, effort })} />
  );
}

export default function NxLaunchCard({ node, sessionId }) {
  const key = `${sessionId || ""}|${JSON.stringify(node.sessions)}`;
  const card = useMemo(() => proposed(node.sessions), [key]);
  const [rows, setRows] = useState(() => kept.get(key) || card);
  const [data, setData] = useState(() => answered.get(key) || null);
  const [paidOk, setPaidOk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => { setRows(kept.get(key) || card); }, [key]);
  useEffect(() => { if (data) answered.set(key, data); }, [key, data]);
  const request = { parent: sessionId, goal: node.goal || "", sessions: rows, card: node.sessions };
  const asked = JSON.stringify(request);

  useEffect(() => {
    if (!sessionId || !card.length) return undefined;
    let live = true;
    const wait = setTimeout(() => callNx("neyvia_launch_command", { op: "view", ...JSON.parse(asked) })
      .then(value => { if (live) { setData(value); setError(""); } })
      .catch(failure => { if (live) setError(failure.message || "The card could not be checked."); }), 250);
    return () => { live = false; clearTimeout(wait); };
  }, [asked, sessionId, card.length, tick]);
  useEffect(() => { const timer = setInterval(() => setTick(value => value + 1), 30000); return () => clearInterval(timer); }, []);

  if (!card.length) return null;
  const checked = new Map((data?.rows || []).map(row => [row.n, row]));
  const started = data?.started?.rows;
  const chosen = rows.filter(row => row.include);
  const clash = chosen.length && rows.some((row, index) => row.include && checked.get(index)?.clash);
  const paid = rows.filter((row, index) => row.include && checked.get(index)?.price?.paid);
  const used = [...new Set(rows.filter(row => row.include).map(row => row.app))];
  const change = (index, patch) => setRows(current => {
    const next = current.map((row, at) => at === index ? { ...row, ...patch } : row);
    kept.set(key, next);
    return next;
  });

  const start = async () => {
    setBusy(true); setError("");
    try {
      const answer = await callNx("neyvia_launch_command", { op: "start", ...request, paidOk: paid.length ? paidOk : false });
      if (answer?.started) { // also kept here: the chat may have redrawn the card while this was on its way
        answered.set(key, { ...answered.get(key), started: answer.started });
        setData(current => ({ ...current, started: answer.started }));
        setTick(value => value + 1);
      }
      if (answer && !answer.ok) setError(answer.error || "Nothing could start. The reason is on each row.");
    } catch (failure) { setError(failure.message || "Nothing started."); }
    finally { setBusy(false); }
  };

  return (
    <section className="nx-launch" aria-label="Start sessions">
      <header>
        <strong>{node.goal || "Start sessions"}</strong>
        <span>{started ? "Started. An overseer watches them and gives one recap at the end."
          : "Suggested choices are filled in. Change any, then start. An overseer watches them."}</span>
      </header>
      {started ? (
        <ul className="nx-launch-rows">
          {started.map(row => (
            <li key={row.n}>
              <div className="nx-launch-head">
                <strong>{row.title}</strong>
                <span className={row.ok ? "is-ok" : "is-low"}>{row.status === "held" ? "Waiting to start" : row.ok ? "Started" : "Not started"}</span>
                {row.childId ? <Button size="sm" onClick={() => openChat(row.childId)}>Open</Button> : null}
              </div>
              {row.note && (row.status === "held" || !row.ok) ? <p className="nx-launch-warn">{row.note}</p> : null}
            </li>
          ))}
        </ul>
      ) : (
        <>
          <div className="nx-launch-plans">
            {used.map(app => data?.plans?.[app] ? <PlanText key={app} plan={data.plans[app]} /> : null)}
          </div>
          <ul className="nx-launch-rows">
            {rows.map((row, index) => {
              const seen = checked.get(index);
              return (
                <li key={index} className={row.include ? "" : "is-off"}>
                  <label className="nx-launch-head">
                    <input type="checkbox" checked={row.include} onChange={event => change(index, { include: event.target.checked })} />
                    <strong>{row.title || seen?.title || `Session ${index + 1}`}</strong>
                  </label>
                  {row.why ? <p className="nx-launch-why">{row.why}</p> : null}
                  <div className="nx-launch-picks">
                    <select className="nx-input" aria-label="App" value={row.app} onChange={event => change(index, { app: event.target.value, model: null, effort: null })}>
                      {Object.entries(APPS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
                    </select>
                    <SessionModel row={row} onChange={patch => change(index, patch)} />
                    <select className="nx-input" aria-label="Access" value={row.access} onChange={event => change(index, { access: event.target.value })}>
                      {Object.entries(ACCESS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
                    </select>
                  </div>
                  {seen?.price ? <p className={`nx-launch-price ${seen.price.paid ? "is-low" : ""}`}>{seen.price.text}</p> : null}
                  {row.include && seen?.clash ? <p className="nx-launch-warn">{seen.clash}</p> : null}
                  {row.include && seen?.waits ? <p className="nx-launch-warn">Will wait, then start by itself. {seen.waits}</p> : null}
                  <details className="nx-page-fold">
                    <summary>What it is told, and where</summary>
                    <p className="nx-launch-brief">{row.brief}</p>
                    <p className="nx-launch-why">Folder: {seen?.folder || row.folder || "this chat's folder"}</p>
                  </details>
                </li>
              );
            })}
          </ul>
          <footer>
            {paid.length ? (
              <label className="nx-launch-paid">
                <input type="checkbox" checked={paidOk} onChange={event => setPaidOk(event.target.checked)} />
                Yes, use paid credits for {paid.map(row => row.title || "one session").join(", ")}
              </label>
            ) : null}
            <Button variant="primary" disabled={busy || !data || !chosen.length || Boolean(clash) || (paid.length > 0 && !paidOk)} onClick={() => void start()}>
              {busy ? <Spinner size={11} /> : null}{chosen.length === 1 ? "Start this session" : `Start ${chosen.length} sessions`}
            </Button>
          </footer>
        </>
      )}
      {!sessionId ? <p className="nx-launch-why">Open this in its chat to start them.</p> : null}
      {error ? <p className="nx-launch-warn" role="alert">{error}</p> : null}
    </section>
  );
}
