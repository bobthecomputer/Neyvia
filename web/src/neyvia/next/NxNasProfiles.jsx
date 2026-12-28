import { useEffect, useRef, useState } from "react";
import { noticeWords } from "./nxErrorModel.js";

async function request(action, fields = {}) {
  const response = await fetch("/api/phone-entry/profiles", {
    method: "POST", cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Neyvia-Profile": "owner" },
    body: JSON.stringify({ action, ...fields }),
  });
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || "PC profile unavailable.");
  return data;
}

function NasTask({ profile }) {
  const [task, setTask] = useState(null);
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const running = ["running", "stopping"].includes(task?.state);
  const refresh = useRef(0);
  const target = { pc: profile.pc, version: profile.version };
  useEffect(() => {
    if (task && !running) return;
    let active = true;
    const epoch = refresh.current;
    const timer = setTimeout(() => {
      request("read", target).then(value => {
        if (active && epoch === refresh.current) setTask(value);
      }).catch(e => { if (active) setError(e.message); });
    }, task ? 1500 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [task, running, profile]);
  const submit = async action => {
    setError(""); setPending(true); refresh.current++;
    try {
      const result = await request(action, { ...target, ...(action === "ask" ? { question } : {}) });
      setTask(result);
      if (action === "ask") setQuestion("");
    } catch (e) { setError(e.message); }
    finally { setPending(false); }
  };
  return <section aria-label={"NAS chat for " + profile.label}>
    <small>Each request uses your NAS ChatGPT sign-in. Only the text below is sent. PC controls stay in the PC workspace.</small>
    {task?.question && <p>{task.question}</p>}
    {task?.answer && <pre>{task.answer}</pre>}
    {task?.state === "stopped" && <p>Stopped</p>}
    {running ? <button disabled={pending} onClick={() => submit("stop")}>Stop request</button> : <>
      <textarea rows={3} value={question} onChange={event => setQuestion(event.target.value)} placeholder="Ask Codex on the NAS" maxLength={24000} />
      <button disabled={pending || !question.trim() || !task} onClick={() => submit("ask")}>Send to Codex</button>
    </>}
    <small>Latest reply available for 30 minutes or until the NAS service restarts.</small>
    {error && <p role="alert">{noticeWords(error)} <button onClick={() => submit("read")}>Refresh</button></p>}
  </section>;
}

function Profile({ initial }) {
  const [saved, setSaved] = useState(initial);
  const [label, setLabel] = useState(initial.label || initial.name);
  const [shared, setShared] = useState(initial.provider === "codex");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const changed = label !== (saved.label || initial.name) || shared !== (saved.provider === "codex");
  async function save() {
    setBusy(true); setError("");
    try {
      const result = await request("save", { pc: initial.pc, label, version: saved.version, provider: shared ? "codex" : "local" });
      setSaved(result);
      setLabel(result.label);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <details>
    <summary><strong>{saved.label || saved.name}</strong><small>{saved.provider === "codex" ? "Codex on NAS" : "PC connections only"}</small></summary>
    <label>Profile for {saved.name}<input type="text" disabled={busy} maxLength={48} value={label} onChange={event => setLabel(event.target.value)} /></label>
    <label><input type="checkbox" disabled={busy} checked={shared} onChange={event => setShared(event.target.checked)} /> Use my NAS Codex connection</label>
    {changed && <button onClick={save} disabled={busy || !label.trim()}>Save profile</button>}
    {error && <p role="alert">{noticeWords(error)}</p>}
    {!changed && saved.provider === "codex" && <NasTask key={saved.version} profile={saved} />}
  </details>;
}

export function NasProfiles() {
  const [rows, setRows] = useState([]);
  const [error, setError] = useState("");
  useEffect(() => {
    request("list").then(value => setRows(value.profiles)).catch(e => setError(e.message));
  }, []);
  return <div className="nx-entry-installed nx-nas-profiles">
    <strong>My PC profiles</strong>
    <small>One profile per PC. Link the same subscription to any of your profiles.</small>
    {error && <p role="alert">{noticeWords(error)}</p>}
    {rows.map(row => <Profile key={row.pc} initial={row} />)}
  </div>;
}
