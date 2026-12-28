import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useState } from "react";
import { Map as MapIcon, Pin, Plus } from "lucide-react";
import { callNx } from "./nxApi.js";
import { Icon, ago } from "./nxPrimitives.jsx";
import { os } from "./nxOsStore.js";
import "./nxMemory.css";

// The project wall travels with every new chat in a folder: Paul's sticky intent notes (so agents
// don't water down an ambitious ask) and the skeleton map Neyvia refreshes after each session.
export function NxProjectWall({ folder }) {
  const [wall, setWall] = useState(null), [adding, setAdding] = useState(false);
  const [text, setText] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!folder) { setWall(null); return undefined; }
    const controller = new AbortController();
    callNx("memory_list_command", { folder }, { signal: controller.signal })
      .then(value => setWall((value?.memories || []).filter(row => row.kind === "intent" || row.kind === "map")))
      .catch(() => setWall(null));
    return () => controller.abort();
  }, [folder, version]);

  if (!folder || !wall) return null;
  const notes = wall.filter(row => row.kind === "intent" && row.status === "active");
  const proposed = wall.filter(row => row.kind === "intent" && row.status === "pending");
  const map = wall.find(row => row.kind === "map" && row.status === "active");

  const save = async event => {
    event.preventDefault();
    const content = text.trim();
    if (!content || busy) return;
    setBusy(true); setError("");
    try {
      await callNx("memory_remember_command", { folder, key: content.slice(0, 80), content, kind: "intent", cues: { app: ["project"] },
        exportPolicy: "provider", requestId: crypto.randomUUID() });
      setText(""); setAdding(false); setVersion(value => value + 1);
    } catch (failure) { setError(failure?.message || "The note couldn't be saved."); }
    finally { setBusy(false); }
  };

  return (
    <section className="nx-wall" aria-label="Project wall">
      <header>
        <span>Travels with this chat</span>
        <button type="button" className="nx-wall-link" onClick={() => os.openApp("memory", "")}>Manage</button>
      </header>
      {notes.length ? <ul className="nx-wall-notes">
        {notes.map(row => <li key={row.id} className="nx-wall-note"><Icon as={Pin} size={12} /><span>{row.content}</span></li>)}
      </ul> : null}
      {proposed.length ? <p className="nx-wall-meta">{proposed.length} intent {proposed.length === 1 ? "note" : "notes"} suggested by an agent wait for you in Memory.</p> : null}
      {map ? <details className="nx-wall-map">
        <DisclosureSummary><Icon as={MapIcon} size={12} /> Project map{map.updatedAt ? ` · updated ${ago(map.updatedAt)}` : ""}</DisclosureSummary>
        <pre>{map.content}</pre>
      </details> : null}
      {adding ? <form className="nx-wall-add" onSubmitCapture={save}>
        <textarea aria-label="Sticky intent" rows={2} maxLength={400} autoFocus value={text} onChange={event => setText(event.target.value)}
          placeholder="What must every agent in this project keep in mind? e.g. Build the ambitious version I ask for; never quietly simplify." />
        <div><button type="submit" disabled={!text.trim() || busy}>Pin it</button><button type="button" onClick={() => { setAdding(false); setError(""); }}>Cancel</button></div>
        {error ? <p className="nx-memory-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      </form> : <button type="button" className="nx-wall-pin" onClick={() => setAdding(true)}><Icon as={Plus} size={12} /> {notes.length ? "Pin another intent" : "Pin a lasting intent for this project"}</button>}
    </section>
  );
}
