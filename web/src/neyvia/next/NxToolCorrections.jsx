import { useCallback, useEffect, useState } from "react";
import { Button } from "./nxPrimitives.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { callNx } from "./nxApi.js";

const reasons = {
  immediate_replacement: "Switched tools for the same request",
  ignored_result: "The agent dismissed the result",
  user_correction: "You corrected the agent",
};

export function ToolCorrectionsCard() {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const read = useCallback(async () => {
    try {
      setData(await callNx("tool_corrections_command", { action: "list" }));
      setError("");
    } catch (failure) { setError(failure.message || "Corrections could not be read."); }
  }, []);
  useEffect(() => { void read(); }, [read]);
  const change = async row => {
    setBusy(row.id);
    setError("");
    try {
      await callNx("tool_corrections_command", { action: "review", id: row.id, active: !row.active, revision: row.revision });
      await read();
    } catch (failure) {
      setError(failure.message || "That change could not be saved. Refresh and try again.");
    } finally { setBusy(""); }
  };
  const hints = Object.values(data?.hints || {});
  return <section id="nx-set-tool-corrections" aria-label="Mistakes agents learned from" aria-busy={Boolean(busy)}>
    <p>An agent that swaps tools twice for the same request, or that you correct once, gets a short hint next time.</p>
    {error ? <div role="alert" className="nx-notice is-error"><ErrorNotice error={error} /></div> : null}
    <div aria-live="polite">{!data && !error ? <p>Reading corrections…</p> : null}
      {data && !data.entries.length ? <p>Nothing noticed yet.</p> : null}
      {hints.length ? <div className="nx-set-entry"><strong>What agents are told now</strong>
        {hints.map(hint => <p key={hint.tool}><strong>{hint.tool}</strong>: {hint.line}</p>)}
      </div> : null}
    </div>
    {data?.entries.map(row => {
      const hint = hints.find(item => item.entryIds.includes(row.id));
      return <article key={row.id} className="nx-set-entry" data-tool-correction={row.id}>
        <strong>{row.feature}: {row.signals.includes("user_correction") ? "you corrected it" : "maybe the wrong tool"}</strong>
        <p className="nx-set-said">{row.signals.map(signal => reasons[signal] || signal).join(", ")}, {new Date(row.createdAt).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}</p>
        <dl><dt>Expected</dt><dd>{row.expected}</dd><dt>What happened</dt><dd>{row.happened}</dd></dl>
        {row.attribution ? <p className="nx-set-said">{row.attribution}</p> : null}
        <p>{!row.active ? "Not used. Kept here so you can bring it back." : hint ? `Part of a hint, seen ${hint.evidenceCount} time${hint.evidenceCount === 1 ? "" : "s"}.` : "Seen once, so no hint yet."}</p>
        <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={() => void change(row)}>
          {busy === row.id ? "Saving…" : row.active ? "Don't learn from this" : "Learn from this again"}
        </Button>
      </article>;
    })}
    {data?.nextOffset != null ? <Button variant="ghost" disabled={Boolean(busy)} onClick={async () => {
      setBusy("more");
      try {
        const next = await callNx("tool_corrections_command", { offset: data.nextOffset });
        setData(previous => ({ ...next, entries: [...previous.entries, ...next.entries.filter(row => !previous.entries.some(old => old.id === row.id))] }));
      } catch (failure) { setError(failure.message || "Older corrections could not be read."); }
      finally { setBusy(""); }
    }}>Older corrections</Button> : null}
  </section>;
}
