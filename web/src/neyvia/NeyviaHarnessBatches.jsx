import { useEffect, useRef, useState } from "react";
import { usePoller } from "./usePoller.js";
import { parseBatchPrompts } from "./neyviaHarnessBatchModel.js";
import { Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";

const ACTIVE = new Set(["running", "cancelling"]);

export function NeyviaHarnessBatches({ callBackend, workspacePath, harness, profile, onInspectJob }) {
  const [text, setText] = useState("");
  const [model, setModel] = useState("");
  const [provider, setProvider] = useState("");
  const [parallel, setParallel] = useState(2);
  const [turns, setTurns] = useState(4);
  const [seconds, setSeconds] = useState(120);
  const [record, setRecord] = useState(null);
  const [history, setHistory] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef(null);
  const revision = useRef(0);
  const editable = !record;
  const supported = harness && !harness.securityOnly && harness.harnessId !== "fluxio-hybrid";

  useEffect(() => {
    const suggested = profile?.model || harness?.defaultModel || "";
    setModel(["provider-selected", "route-selected", "profile-selected", "auto"].includes(suggested) ? "" : suggested);
    setProvider(profile?.providerId || (harness?.harnessId === "neyvia-agent" ? "openai-codex" : harness?.executionAdapter || ""));
    request.current = null;
  }, [harness?.harnessId, profile?.model, profile?.providerId]);

  // Fast while a batch runs, slow otherwise; both back off when nothing changes and pause when hidden.
  const batchRunning = ACTIVE.has(record?.status);
  usePoller(async () => {
    const data = await callBackend("list_harness_batches_command");
    const next = record?.id && batchRunning ? await callBackend("get_harness_batch_command", { batchId: record.id }) : null;
    return { batches: data.batches || [], next };
  }, {
    activeMs: batchRunning ? 2500 : 15000, maxMs: batchRunning ? 10000 : 60000,
    onValue: ({ batches, next }) => { setHistory(batches); if (next) setRecord(next); },
    onError: e => setError(e.message || String(e)),
  });

  const perform = async action => {
    if (busy) return;
    setBusy(true); setError("");
    const currentRevision = ++revision.current;
    try {
      const result = await action();
      if (currentRevision === revision.current) setRecord(result);
    } catch (e) { setError(e.message || String(e)); }
    finally { setBusy(false); }
  };
  const prepare = () => perform(() => {
    const prompts = parseBatchPrompts(text);
    const payload = { runtime: harness.harnessId, workspacePath, prompts, model, provider,
      harnessProfileId: profile?.id || "", maxParallel: parallel, maxTurns: turns, runtimeBudgetSeconds: seconds };
    const fingerprint = JSON.stringify(payload);
    if (request.current?.fingerprint !== fingerprint) request.current = { fingerprint, id: `batch_${Date.now()}_${Math.random().toString(36).slice(2)}` };
    return callBackend("prepare_harness_batch_command", { ...payload, requestId: request.current.id });
  });
  const download = () => {
    const content = record.items.map(item => JSON.stringify({ ...item, batchId: record.id, runtime: record.runtime, model: record.model })).join("\n") + "\n";
    const url = URL.createObjectURL(new Blob([content], { type: "application/x-ndjson" }));
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = `${record.id}.jsonl`; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const state = { prepared: "ready to start", running: "running", cancelling: "stopping", completed: "finished", cancelled: "stopped", failed: "did not work" };
  const said = value => state[value] || String(value || "").replace(/[_-]+/g, " ");
  const field = (label, control) => <label className="nx-desk-field"><span>{label}</span>{control}</label>;
  return <div className="nx-desk-form" data-harness-batch={record?.status || "new"}>
    {editable ? <>
      {supported ? null : <p className="nx-desk-muted" role="status">This program takes one task at a time. Choose another one above.</p>}
      {field("Tasks, one on each line", <textarea className="nx-input" aria-label="Batch prompts" value={text} onChange={event => setText(event.target.value)} rows={6} disabled={busy} />)}
      {field("Model", <input className="nx-input" aria-label="Batch model" value={model} onChange={event => setModel(event.target.value)} disabled={busy} />)}
      {field("Provider", <input className="nx-input" aria-label="Batch provider" value={provider} onChange={event => setProvider(event.target.value)} disabled={busy} />)}
      {field("How many at once", <select className="nx-input" aria-label="Batch concurrency" value={parallel} onChange={event => setParallel(Number(event.target.value))} disabled={busy}>{[1, 2, 3, 4].map(n => <option key={n} value={n}>{n}</option>)}</select>)}
      {harness?.harnessId === "neyvia-agent" ? field("Steps each may take", <input className="nx-input" aria-label="Batch turn limit" type="number" min="1" max="20" value={turns} onChange={event => setTurns(Number(event.target.value))} disabled={busy} />) : null}
      {field("Seconds each may take", <input className="nx-input" aria-label="Batch time limit" type="number" min="30" max="300" value={seconds} onChange={event => setSeconds(Number(event.target.value))} disabled={busy} />)}
      <p className="nx-desk-muted">They only read, and each keeps its own result. Nothing is spent until you start them.</p>
      <div><Button variant="primary" busy={busy} disabled={!supported || !text.trim() || !model.trim() || !provider.trim()} onClick={prepare}>Get them ready</Button></div>
    </> : <>
      <p className="nx-desk-copy" role="status">{record.items.length} tasks, {said(record.status)}. {record.runtime} with {record.model}, {record.maxParallel} at once.</p>
      {record.error ? <p className="nx-desk-muted" role="status">{record.error}</p> : null}
      <div className="neyvia-harnesses__line">
        {record.status === "prepared" || ACTIVE.has(record.status) ? <Button variant="primary" disabled={busy} onClick={() => perform(() => callBackend("start_harness_batch_command", { batchId: record.id }))}>{record.status === "prepared" ? "Start them" : "Carry on"}</Button> : null}
        {record.status === "prepared" || ACTIVE.has(record.status) ? <Button disabled={busy} onClick={() => perform(() => callBackend("cancel_harness_batch_command", { batchId: record.id }))}>Stop</Button> : null}
        <Button onClick={download}>Save the results</Button>
        <Button disabled={busy} onClick={() => { revision.current += 1; setRecord(null); request.current = null; }}>New list</Button>
      </div>
      <div>{record.items.map(item => <Row key={item.jobId} title={item.prompt} line={item.error || undefined} meta={said(item.status)} onOpen={item.receiptPath ? () => onInspectJob?.(item.jobId) : undefined} />)}</div>
    </>}
    {error ? <p className="nx-desk-problem" role="alert">{error}</p> : null}
    {history.length ? <Section title="Earlier lists" count={history.length}>{history.map(item => <Row key={item.id} title={item.title} meta={said(item.status)} current={item.id === record?.id} onOpen={busy ? undefined : () => void perform(() => callBackend("get_harness_batch_command", { batchId: item.id }))} />)}</Section> : null}
    {harness?.harnessId === "hermes" ? <a className="nx-desk-link" href="https://hermes-agent.nousresearch.com/docs/user-guide/features/batch-processing/" target="_blank" rel="noreferrer">Hermes has its own runner for large sets</a> : null}
  </div>;
}
