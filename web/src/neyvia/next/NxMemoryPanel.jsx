import { DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Brain, Plus, RefreshCw } from "lucide-react";
import { backendBase, callNx } from "./nxApi.js";
import { protectAttachmentDrafts as protectWindowDrafts } from "./nxComposerModel.js";
import { memoryDrafts, memoryProject } from "./nxMemoryDrafts.js";
import { Icon, IconButton, local } from "./nxPrimitives.jsx";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { recentFolders } from "./nxNewChatFolders.js";
import { useNx } from "./nxStore.js";
import { spanWords } from "./nxWhen.js";
import { isProjectLesson, memorySaidLine, saidOrigin } from "./NxMemoryHandover.jsx";
import "./nxMemory.css";

if (typeof window !== "undefined") {
  const dispose = protectWindowDrafts(window, [memoryDrafts]);
  if (import.meta.hot) import.meta.hot.dispose(dispose);
}

// A memory exists for the agents to use: new ones are allowed in agent context unless unticked.
const emptyDraft = (kind = "fact") => ({ key: "", content: "", kind, cues: "", cueFields: {}, expiresAt: "", exportPolicy: "provider" });
const editable = row => ({ ...row, cueFields: row.cues, cues: (row.cues?.intent || [row.key]).join(", "),
  expiresAt: row.expiresAt ? new Date(new Date(row.expiresAt).getTime() - new Date(row.expiresAt).getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "" });

const KIND_WORDS = { fact: "Fact", preference: "Preference", procedure: "How to do something", pitfall: "Pitfall", decision: "Decision", intent: "Goal kept in this project", map: "Project map" };
const KIND_LABELS = { fact: "Fact", preference: "Preference", procedure: "How to do something", pitfall: "Pitfall", decision: "Decision", map: "Project map", project_map: "Project map", sticky_intent: "Goal kept in this project", intent: "Goal kept in this project" };
const memoryStatus = row => row.status === "pending" ? "Waiting for more evidence"
  : row.expiresAt && row.expiresAt <= new Date().toISOString() ? "Expired"
  : row.resting ? "Resting"
  : isProjectLesson(row) ? row.provenance?.kind === "chat_capture" ? "Automatic summary" : "Edited in Memory"
  : ({ current: "Current", stale: "Needs checking", expired: "Expired", unverified: "Not checked", historical: "Older record" }[row.freshness] || "Active");
// Neyvia's own project maps carry machine details: "[scope 7c8ed6a4]" in the title, "Expand: memory.project level=2…" and
// run ids in the body. The person sees a plain title and the readable lines; the full text stays one click away.
const SCOPE_TAG = /\s*\[scope [0-9a-f]{6,}\]/gi;
const MACHINE_LINE = /^(?:Expand:\s*memory\.|Last completed run:)/i;
const RUN_ID = /\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi;
const isMap = row => ["map", "project_map"].includes(row.kind);
const madeByNeyvia = row => isMap(row) && (/\[scope [0-9a-f]{6,}\]/i.test(row.key) || /^Expand:\s*memory\./im.test(row.content));
export function memoryTitle(row, project = "") {
  const key = String(row.key || "").replace(SCOPE_TAG, "").trim();
  if (isMap(row) && /^project (?:skeleton|map)$/i.test(key)) {
    // Each map covers part of the project: name the first folders it lists, so nine maps don't share one title.
    const folders = [...String(row.content || "").matchAll(/^([^\s/][^/\n]*)\/ \(folder\)/gm)].map(match => match[1]).filter(name => name !== "__pycache__").slice(0, 2);
    return [project ? `Project map: ${project}` : "Project map", folders.length ? folders.map(name => `${name}/`).join(", ") : ""].filter(Boolean).join(" · ");
  }
  // Keys written as-ids ("teammate-access-no-dev-tools", "Outcome astra-stance-19nov-1795060810") read as words.
  const words = key.replace(/[-_][0-9a-f]{8,}$|-\d{9,}$/i, "");
  if (/^(?:\w+ )?[a-z0-9]+(?:[-_][a-z0-9]+)+$/i.test(words)) { const plain = words.replace(/[-_]+/g, " "); return plain.charAt(0).toUpperCase() + plain.slice(1); }
  return words || key || "Untitled memory";
}
export function memoryText(row) {
  return String(row.content || "").split("\n").filter(line => !MACHINE_LINE.test(line.trim())).join("\n").replace(RUN_ID, "").replace(/[ \t]+$/gm, "").trim();
}
// Copies that say the same thing under the same title fold into the newest one.
function foldCopies(rows, project) {
  const kept = new Map();
  for (const row of rows) {
    const key = `${memoryTitle(row, project)}\u0000${memoryText(row).slice(0, 160)}`;
    const held = kept.get(key);
    if (!held) kept.set(key, { row, copies: 0 });
    else { held.copies += 1; if (String(row.updatedAt || row.observedAt || "") > String(held.row.updatedAt || held.row.observedAt || "")) held.row = row; }
  }
  return [...kept.values()];
}
// An account name worth showing: never the service's placeholder accounts.
const personName = user => (user && !["admin", "local", "owner", "default", "user"].includes(String(user).toLowerCase()) ? user : "");
const memoryTime = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString() : "Not reported";
/** A line new chats are handed as the person's own words (said_memory.py): says so, with who said it and when. */
function SaidMark({ row }) {
  const said = memorySaidLine(row);
  return said ? <p className="nx-memory-said" data-memory-said="">Given to every new chat as your words · {saidOrigin(said)}</p> : null;
}
function MemorySources({ row }) {
  return <>
    {isProjectLesson(row) ? <p className="nx-memory-source">{row.resting
      ? "No recorded use in five turns. Edit this lesson to bring it back."
      : "Used only when the subject matches."}</p>
    : row.captureEvidence ? <div className="nx-memory-source" aria-label="Learned from your words">
      <p>Your words, learned automatically · {row.captureEvidence.scope === "global" ? "Across projects" : "This project"}</p>
      <blockquote>{row.captureEvidence.quote}</blockquote>
      <small>Source chat: {row.captureEvidence.chat} · {memoryTime(row.captureEvidence.at)}</small>
    </div> : row.automaticLearning ? <p>Learned automatically · {row.automaticLearning.reason}</p> : null}
    {!isProjectLesson(row) && (row.verification || row.freshness) ? <p className="nx-memory-freshness" data-memory-freshness={row.freshness}>
      {row.verification === "verified" ? "You wrote or confirmed this" : "Nobody confirmed this yet"}{row.shared ? " · Shared in this project" : ""}
    </p> : null}
    {row.conflicts?.length ? <details className="nx-memory-conflicts"><DisclosureSummary>{row.conflicts.some(item => item.resolution === "unresolved") ? "Disagreement needs review" : "Earlier versions and disagreements"} · {row.conflicts.length}</DisclosureSummary>
      {row.conflicts.map((item, index) => <div key={`${item.observedAt}-${index}`}><p>{item.content}</p><small>
        {item.resolution === "newer-verified-wins" ? "Replaced by a newer verified fact" : "Unresolved"} · {item.source?.ref || "Source not reported"} · {memoryTime(item.observedAt)}
      </small></div>)}
    </details> : null}
  </>;
}

function MemoryContent({ row }) {
  const text = memoryText(row);
  const lesson = isProjectLesson(row) && /^Asked: (.+)\nMiss: (.+)\nCause: (.+)\nNext: (.+)$/.exec(text);
  if (lesson) return <dl className="nx-memory-lesson">
    <dt>Asked for</dt><dd>{lesson[1]}</dd>
    <dt>What went wrong</dt><dd>{lesson[2]}</dd>
    <dt>Cause</dt><dd>{lesson[3] === "unknown" ? "Not established" : lesson[3]}</dd>
    <dt>Next time</dt><dd>{lesson[4]}</dd>
  </dl>;
  const content = <p className="nx-memory-content">{text}</p>;
  return text.length > 360 ? <details className="nx-memory-long">
    <DisclosureSummary>{text.split("\n")[0].slice(0, 160)} · Read the full memory</DisclosureSummary>{content}
  </details> : content;
}

/** `titled`: the place it is shown in already says "What Neyvia remembers here". */
export function NxMemoryPanel({ session = null, titled = false }) {
  const sessionId = session?.id || "";
  const [state, setState] = useState(null), [draft, setDraft] = useState(null);
  const [error, setError] = useState(""), [receipt, setReceipt] = useState("");
  const [busy, setBusy] = useState(false), [forget, setForget] = useState(null);
  const [query, setQuery] = useState(""), [preview, setPreview] = useState(null);
  const epoch = useRef(0), controller = useRef(null), pageSize = useRef(100);
  // Outside a chat the person says which project: the last one worked in stands ready. Chats without a folder share one.
  const sessions = useNx(state => state.sessions);
  const folders = useMemo(() => (sessionId ? [] : recentFolders(sessions)), [sessionId, sessions]);
  const [chosen, setChosen] = useState(() => local.get("memory.folder", null));
  const first = useRef(null); first.current ||= folders[0] || null; // it does not change under the person as chats move on
  const folder = sessionId ? null : chosen?.none ? null : chosen || first.current;
  const choose = next => { setChosen(next); local.set("memory.folder", next); };
  const scope = sessionId ? { sessionId } : folder?.path ? { folder: folder.path } : {};
  const host = backendBase(), projectKey = memoryProject(state?.scope, host);
  const reading = useRef(null);

  const read = async (token = epoch.current, limit = pageSize.current) => {
    const value = await callNx("memory_list_command", { ...scope, limit }, { signal: controller.current?.signal });
    if (token === epoch.current) {
      const key = memoryProject(value.scope, host);
      if (reading.current !== key) {
        setDraft(memoryDrafts.latest(key));
        setForget(null); setPreview(null); setQuery(""); setError(""); setReceipt("");
      }
      reading.current = key;
      pageSize.current = limit;
      setState(value);
    }
    return value;
  };
  const showMore = async () => {
    const token = epoch.current;
    setBusy(true); setError("");
    try { await read(token, state.nextLimit); }
    catch (err) { if (token === epoch.current && err.name !== "AbortError") setError(err.message); }
    finally { if (token === epoch.current) setBusy(false); }
  };
  useLayoutEffect(() => {
    const token = ++epoch.current;
    reading.current = null;
    controller.current = new AbortController();
    setState(null); setDraft(null); setForget(null); setPreview(null); setQuery(""); setError(""); setReceipt(""); setBusy(false);
    void read(token, 100).catch(err => { if (token === epoch.current && err.name !== "AbortError") setError(err.message); });
    return () => { ++epoch.current; controller.current?.abort(); };
  }, [sessionId, folder?.path, host]);

  const change = (key, value) => {
    const next = { ...draft, [key]: value };
    memoryDrafts.keep(projectKey, next);
    setDraft(next);
  };
  const cancel = () => {
    memoryDrafts.clear(projectKey, draft);
    setDraft(memoryDrafts.latest(projectKey)); setError("");
  };
  // A second Save while the first is on its way is the same save: one memory, never two.
  const saving = useRef(null);
  const mutate = async (operation, payload) => {
    const token = epoch.current;
    if (saving.current === token) return;
    saving.current = token;
    const edit = operation === "forget" ? memoryDrafts.get(projectKey, payload.id) : draft;
    const requestId = operation === "forget" ? crypto.randomUUID() : memoryDrafts.request(draft);
    setBusy(true); setError(""); setReceipt("");
    try {
      await callNx(`memory_${operation}_command`, { ...scope, ...payload, requestId }, { signal: controller.current?.signal });
      memoryDrafts.clear(projectKey, edit);
      if (token !== epoch.current) return;
      if (operation !== "forget" || draft?.id === payload.id) {
        setDraft(current => current === draft ? memoryDrafts.latest(projectKey) : current);
      }
      setForget(null); setPreview(null);
      await read(token);
      if (token === epoch.current) setReceipt(operation === "forget" ? "Forgotten. Future context will exclude this memory; text already sent to a model cannot be taken back." : "Saved on this PC.");
    } catch (err) {
      if (token !== epoch.current || err.name === "AbortError") return;
      setError(err.code === "memory_revision_conflict" ? "Someone changed this memory. Your draft is kept; reload the current version before saving." : err.message);
      await read(token).catch(() => {});
    } finally {
      if (saving.current === token) saving.current = null;
      if (token === epoch.current) setBusy(false);
    }
  };
  const save = event => {
    event.preventDefault();
    const payload = { key: draft.key, content: draft.content, kind: draft.kind,
      cues: { ...draft.cueFields, intent: (draft.cues || draft.key).split(",").map(item => item.trim()).filter(Boolean) },
      expiresAt: draft.expiresAt ? new Date(draft.expiresAt).toISOString() : null, exportPolicy: draft.exportPolicy };
    if (draft.id) Object.assign(payload, { id: draft.id, expectedRevision: draft.revision });
    void mutate(draft.id ? "correct" : "remember", payload);
  };
  const recall = async event => {
    event.preventDefault();
    const token = epoch.current;
    setBusy(true); setError("");
    try {
      const value = await callNx("memory_recall_command", { ...scope, situation: { intent: query }, budget: 256 }, { signal: controller.current?.signal });
      if (token === epoch.current) setPreview(value);
    } catch (err) { if (token === epoch.current && err.name !== "AbortError") setError(err.message); }
    finally { if (token === epoch.current) setBusy(false); }
  };

  const project = state && !sessionId && !folder ? "Chats without a project" : state ? session?.project || folder?.name || String(state.scope?.project || "").split(/[\\/]/).pop() : "";
  const rows = state?.memories || [];
  const own = foldCopies(rows.filter(row => !madeByNeyvia(row)), project);
  const lessons = own.filter(({ row }) => isProjectLesson(row)).sort((a, b) => a.row.key.localeCompare(b.row.key));
  const maps = foldCopies(rows.filter(madeByNeyvia), project);
  const renderRow = ({ row, copies }) => <article key={row.id} className="nx-memory-row" data-memory-id={row.id}>
        <h3>{memoryTitle(row, project)}{copies ? <small className="nx-memory-copies" title="Copies that say the same thing; the newest is shown">{copies + 1} copies</small> : null}</h3>
        <MemoryContent row={row} />
        <span className="nx-memory-meta">{isProjectLesson(row) ? "Project lesson" : KIND_LABELS[row.kind] || row.kind} · {memoryStatus(row)}
          {!row.resting && (row.exportPolicy === "provider" ? " · Agents may use it" : isProjectLesson(row) ? " · This PC only" : " · Only you see it")}
          {row.provenance?.kind === "agent" ? " · Saved by the agent" : ""}</span>
        <SaidMark row={row} />
        <MemorySources row={row} />
        <details><DisclosureSummary>When and why</DisclosureSummary><p>Used when you talk about: {[...new Set(Object.values(row.cues || {}).flat())].join(", ") || "anything here"}</p>
          <p>{row.captureEvidence?.quoteHash ? "Neyvia summarized your correction." : (row.factSource?.kind || row.provenance?.kind) === "agent" ? "An agent wrote it down" : ["user_action", "user"].includes(row.factSource?.kind || row.provenance?.kind) ? "You wrote it" : `Comes from ${row.factSource?.ref || row.provenance?.sourceId || "this page"}`}</p>
          {row.observedAt ? <p>Seen {memoryTime(row.observedAt)}{row.freshnessRule?.maxAgeSeconds ? ` · Checked again after ${spanWords(row.freshnessRule.maxAgeSeconds * 1000)}` : ""}</p> : null}{row.expiresAt ? <p>Forgotten on {new Date(row.expiresAt).toLocaleString("en-GB")}</p> : null}</details>
        <div className="nx-memory-actions"><button type="button" disabled={busy} onClick={() => {
          setDraft(memoryDrafts.get(projectKey, row.id) || editable(row)); setForget(null); setError("");
        }}>{memoryDrafts.get(projectKey, row.id) ? "Continue editing" : "Edit"}</button>
          <button type="button" disabled={busy} onClick={() => row.captureEvidence || row.automaticLearning
            ? void mutate("forget", { id: row.id, expectedRevision: row.revision }) : setForget(row)}>Forget</button></div>
        {forget?.id === row.id ? <div className="nx-memory-confirm"><p>Forget this memory? Its saved content and cues will be removed.</p>
          <button type="button" disabled={busy} onClick={() => void mutate("forget", { id: row.id, expectedRevision: row.revision })}>Forget this memory</button>
          <button type="button" onClick={() => setForget(null)}>Keep memory</button></div> : null}
      </article>;
  return <section className="nx-memory nx-scroll" aria-label="Memory">
    {/* The pane's own header already says Memory: this heading names the project instead of a third "Memory". */}
    <header className="nx-memory-head"><div><h2><Icon as={Brain} size={18} /> {state ? project || "This project" : "Reading your project…"}</h2>
      {titled ? null : <p>{state ? ["What Neyvia remembers here", personName(state.scope.user) ? `for ${personName(state.scope.user)}` : ""].filter(Boolean).join(" ") : ""}</p>}</div>
      <IconButton icon={RefreshCw} label="Refresh memories" disabled={busy} onClick={() => void read().catch(err => setError(err.message))} />
    </header>
    {sessionId ? null : <div className="nx-memory-project"><NxFolderPicker compact value={folder} recent={folders} title="Choose a project" noneLabel="Chats without a project" noneHint="What they remember is kept together" hint="Whose memory to show" onNone={() => choose({ none: true })} onChange={choose} /></div>}
    <p className="nx-memory-note">Agents in this project get what matters to the job at hand. What you correct replaces the old version.</p>
    {error ? <p role="alert" className="nx-memory-error">{(<ErrorNotice error={error} />)}</p> : null}
    {receipt ? <p role="status">{receipt}</p> : null}
    {draft?.id && memoryDrafts.get(projectKey, "") ? <div className="nx-memory-actions">
      <button type="button" disabled={busy} onClick={() => { setDraft(memoryDrafts.get(projectKey, "")); setError(""); setForget(null); }}>
        Continue new memory
      </button>
    </div> : null}
    {state && !draft ? <div className="nx-memory-actions"><button type="button" className="nx-memory-add" onClick={() => { setDraft(emptyDraft("intent")); setError(""); }}><Icon as={Plus} size={14} /> Keep a goal in this project</button><button type="button" onClick={() => { setDraft(emptyDraft()); setError(""); }}>Remember something</button></div> : null}
    {draft ? <form className="nx-memory-editor" onSubmit={save}>
      <h3>{draft.id ? "Edit memory" : "New memory"}</h3>
      <small>Save before reloading this window.</small>
      <label>Subject<input required maxLength={160} value={draft.key} onChange={event => change("key", event.target.value)} /></label>
      <label>Memory<textarea key={draft.id} aria-label="Memory" required autoFocus={isProjectLesson(draft)}
        maxLength={draft.kind === "intent" ? 400 : 2000} rows={isProjectLesson(draft) ? 7 : 4}
        value={draft.content} onChange={event => change("content", event.target.value)} /></label>
      <label>Kind<select value={draft.kind} onChange={event => change("kind", event.target.value)}>{["fact", "preference", "procedure", "pitfall", "decision", "intent", "map"].map(kind => <option key={kind} value={kind}>{KIND_WORDS[kind] || kind}</option>)}</select></label>
      {!["intent", "map"].includes(draft.kind) ? <label>When needed <small>Words that bring it to mind, with commas between them</small><input required value={draft.cues} onChange={event => change("cues", event.target.value)} placeholder="launch, release notes" /></label> : <p>Every agent in this project gets this. You can change or forget it here.</p>}
      <label>Forget after<input type="datetime-local" value={draft.expiresAt} onChange={event => change("expiresAt", event.target.value)} /></label>
      <label className="nx-memory-check"><input type="checkbox" checked={draft.exportPolicy === "provider"} onChange={event => change("exportPolicy", event.target.checked ? "provider" : "local")} /> Let agents use it</label>
      <div className="nx-memory-actions"><button disabled={busy} type="submit">{busy ? "Saving…" : "Save memory"}</button>
        <button type="button" disabled={busy} onClick={cancel}>Cancel</button>
        {draft.id ? <button type="button" disabled={busy} onClick={() => {
          const latest = state?.memories.find(row => row.id === draft.id);
          if (latest) { memoryDrafts.clear(projectKey, draft); setDraft(editable(latest)); setError(""); }
        }}>{memoryDrafts.get(projectKey, draft.id) ? "Discard edits and reload" : "Reload current version"}</button> : null}</div>
    </form> : null}
    <div className="nx-memory-list">
      {state?.memories.length === 0 ? <p>No memories in this project yet. Add one here, or use <code>/remember subject = fact</code> in chat. Add <code>--share</code> to let agents use it.</p> : null}
      {state?.nextLimit ? <div className="nx-memory-actions"><button type="button" disabled={busy} onClick={showMore}>Show more memories</button></div> : null}
      {lessons.map(renderRow)}
      {own.filter(({ row }) => !isProjectLesson(row)).map(renderRow)}
      {/* Neyvia's own project maps: one folded line, so they never crowd out what you told it. */}
      {maps.length ? <details className="nx-memory-made"><DisclosureSummary>Project map, made by Neyvia{maps.length > 1 ? ` · ${maps.length}` : ""}</DisclosureSummary>
        <p className="nx-memory-note">Neyvia keeps a map of this project's folders and files so agents find their way. It is rebuilt as the project changes.</p>
        {maps.map(renderRow)}</details> : null}
    </div>
    {state ? <form className="nx-memory-preview" onSubmit={recall}><label>Check what comes to mind<input value={query} onChange={event => setQuery(event.target.value)} required placeholder="What are you working on?" /></label><button type="submit" disabled={busy}>Try it</button>
      {preview ? <div role="status"><p>{preview.selected.length ? `${preview.selected.length} ${preview.selected.length === 1 ? "memory" : "memories"} would be used` : "Nothing here would come to mind"}</p>
        {preview.selected.map(row => <p key={row.id}>{state.memories.find(memory => memory.id === row.id)?.key}: {row.why.map(cue => cue.cue).join(", ")}</p>)}</div> : null}</form> : null}
  </section>;
}
