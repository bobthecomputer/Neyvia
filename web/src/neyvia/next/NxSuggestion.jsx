import { Fold, Menu } from "./NxPage.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Lightbulb, Moon, Pencil, RotateCcw, Undo2, X } from "lucide-react";

import "./nxSuggestion.css";
import { callNx } from "./nxApi.js";
import { sendToChatAndWait } from "./nxGenUi.js";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";
import { startSession, useNx, waitForRunSession, loadList } from "./nxStore.js";
import { applyUiAction, os, useOs } from "./nxOsStore.js";
import { layaText, nightText, suggestionCalls } from "./nxSuggestionModel.js";

// A follow-up task an agent proposed with neyvia.suggest, shown as a card where the call sits in the chat.
// The saved suggestion (src/grant_agent/neyvia_suggest.py) is the truth: the card reads it by id through
// nightshift_suggestions_command and every action (edit, dismiss, give to Night Shift, started) is saved
// there, so it survives a reload. Before the saved record arrives, the card shows the call's own arguments.

export { suggestionCall, suggestionCalls } from "./nxSuggestionModel.js";

// ---------------------------------------------------------------- the saved records, shared by every card

export function suggestions(payload) {
  return callNx("nightshift_suggestions_command", payload);
}

const cache = new Map(); // id -> { status: "loading" | "ready" | "missing" | "error", row?, error? }
const listeners = new Set();
const wanted = new Set();
let flushTimer = 0;

function publish() { for (const listener of listeners) listener(); }
function subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); }

async function flush() {
  const ids = [...wanted];
  wanted.clear();
  if (!ids.length) return;
  try {
    const { suggestions: rows = [] } = await suggestions({ op: "list", ids });
    const found = new Map(rows.map(row => [row.id, row]));
    for (const id of ids) cache.set(id, found.has(id) ? { status: "ready", row: found.get(id) } : { status: "missing" });
  } catch (error) {
    for (const id of ids) cache.set(id, { status: "error", error: error?.message || "Suggestions can't be read right now." });
  }
  publish();
}

export function refreshSuggestion(id) {
  if (!id) return;
  wanted.add(id);
  clearTimeout(flushTimer);
  flushTimer = setTimeout(() => void flush(), 40); // the cards of one chat load in one request
}

function useSuggestion(id) {
  const entry = useSyncExternalStore(subscribe, () => (id ? cache.get(id) : undefined));
  useEffect(() => {
    if (id && !cache.has(id)) { cache.set(id, { status: "loading" }); refreshSuggestion(id); }
  }, [id]);
  return entry;
}

async function act(op, id, extra = {}) {
  const { suggestion } = await suggestions({ op, id, ...extra });
  if (suggestion) { cache.set(id, { status: "ready", row: suggestion }); publish(); }
  return suggestion;
}

// ---------------------------------------------------------------- the card

const STATE_TEXT = {
  given: "Saved for later",
  started: "Started as a chat",
  dismissed: "Dismissed",
};

function EditForm({ row, onCancel, onSaved }) {
  const [value, setValue] = useState({ title: row.title, why: row.why, brief: row.brief, project: row.project || "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const first = useRef(null);
  useEffect(() => { first.current?.focus(); }, []);
  const set = key => event => setValue(current => ({ ...current, [key]: event.target.value }));
  const save = async () => {
    const patch = {};
    for (const key of ["title", "why", "brief"]) if (value[key].trim() !== row[key]) patch[key] = value[key];
    if ((value.project.trim() || null) !== (row.project || null) && value.project.trim()) patch.project = value.project.trim();
    if (!Object.keys(patch).length) { onCancel(); return; }
    setBusy(true); setError("");
    try { await act("edit", row.id, { patch, expectedUpdatedAt: row.updatedAt }); onSaved(); }
    catch (failure) { setError(failure?.message || "Not saved."); refreshSuggestion(row.id); }
    finally { setBusy(false); }
  };
  const ready = value.title.trim() && value.brief.trim() && value.why.trim();
  return (
    <form className="nx-suggest-edit" aria-label="Edit suggestion" onSubmit={event => { event.preventDefault(); if (ready && !busy) void save(); }}
      onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); onCancel(); } }}>
      <label className="nx-suggest-field"><span>Title</span>
        <input ref={first} className="nx-input" value={value.title} maxLength={160} onChange={set("title")} />
      </label>
      <label className="nx-suggest-field"><span>Why</span>
        <textarea className="nx-input nx-suggest-area" rows={2} value={value.why} maxLength={1000} onChange={set("why")} />
      </label>
      <label className="nx-suggest-field"><span>Brief</span>
        <textarea className="nx-input nx-suggest-area is-brief" rows={7} value={value.brief} maxLength={20000} onChange={set("brief")} />
      </label>
      <label className="nx-suggest-field"><span>Project folder</span>
        <input className="nx-input is-mono" value={value.project} placeholder="C:\Users\you\Projects\…" onChange={set("project")} />
      </label>
      {error ? <p className="nx-suggest-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      <footer className="nx-suggest-actions">
        <Button size="sm" variant="primary" type="submit" loading={busy} disabled={!ready}>Save</Button>
        <Button size="sm" onClick={onCancel}>Cancel</Button>
      </footer>
    </form>
  );
}

export function NxSuggestionCard({ call, sessionId }) {
  const entry = useSuggestion(call.id);
  const session = useNx(state => state.sessions[sessionId]);
  const row = entry?.row;
  const live = useOs(state => (row?.taskId ? state.nightshift[row.taskId] : null));
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  // Night Shift moves a given suggestion along: re-read it when its task changes.
  useEffect(() => { if (row?.taskId && live?.status && live.status !== row.task?.status) refreshSuggestion(row.id); }, [live?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const title = row?.title || call.title || "Suggested task";
  const why = row?.why ?? call.why;
  const brief = row?.brief ?? call.brief;
  const status = row?.status || (call.running ? "running" : "open");
  const canAct = Boolean(row) && !busy;

  const run = async (key, work) => {
    setBusy(key); setError("");
    try { await work(); }
    catch (failure) { setError(failure?.message || "That didn't work."); if (row) refreshSuggestion(row.id); }
    finally { setBusy(""); }
  };

  const start = () => run("start", async () => {
    const folder = row.project || session?.cwd;
    const app = session?.app && session.app !== "claude" ? session.app : "claude-code";
    if (!folder) { // no folder known: the brief waits in a new chat's box
      applyUiAction("newchat.open", { prompt: row.brief, app });
      return;
    }
    const started = await startSession(app, folder, row.brief, {});
    const chatId = started?.sessionId || await waitForRunSession(started?.runId || started?.run?.runId);
    await act("started", row.id, { chatId: chatId || "" });
    void loadList();
    if (chatId) applyUiAction("session.open", { id: chatId });
    else os.notify({ level: "info", message: "Started. The new chat appears in the list in a moment." });
  });
  // The usual next step: the brief goes into this chat as its next message, through the composer, so the chat's
  // model, mode and steering apply. A busy chat or a box holding unsent words gets the brief in the box instead.
  const continueHere = () => run("here", async () => {
    const { how, outcome } = sendToChatAndWait(sessionId, row.brief);
    if (!how) throw new Error("This chat's message box isn't on screen. Open the chat, then try again.");
    if (how === "drafted") { os.notify({ level: "info", message: "The brief is in the message box. Send it when the chat is ready." }); return; }
    const result = await outcome;
    if (result && result.ok === false) throw new Error(result.message || "The chat did not take the message.");
    await act("started", row.id, { chatId: sessionId });
  });
  const give = mode => run("give", async () => {
    await act("give", row.id, { nightShift: { mode } });
    os.notify({ level: "success", message: "Handed over to work on its own. It asks you in Needs you; while you are away it decides the safe part itself." });
  });

  if (call.running && !row) {
    return <div className="nx-suggest is-pending" role="status"><Spinner size={11} /><span>Suggesting a task: {title}</span></div>;
  }
  if (status === "dismissed") {
    return (
      <div className="nx-suggest is-dismissed">
        <Icon as={Lightbulb} size={13} />
        <span className="nx-suggest-dismissed-title">Dismissed: {title}</span>
        <Button size="sm" icon={RotateCcw} disabled={!canAct} loading={busy === "restore"} onClick={() => run("restore", () => act("restore", row.id))}>Restore</Button>
      </div>
    );
  }

  const night = status === "taken" ? nightText(row, live) : null;
  const verdict = layaText(row);
  const here = status === "started" && row?.chatId && row.chatId === sessionId;
  const state = night ? night.label : here ? "Continued here" : verdict?.tone === "approved" ? verdict.label : STATE_TEXT[status] || "";
  const waits = (status === "open" || status === "given") && row;
  return (
    <section className={`nx-suggest is-${status}`} aria-label={`Suggested next step: ${title}`}>
      <header className="nx-suggest-head">
        <Icon as={Lightbulb} size={14} />
        <h4 className="nx-suggest-title">{title}</h4>
        {state ? <span className="nx-suggest-state">{state}</span> : null}
        {waits ? <Menu label="More for this next step" size="sm" items={[
          status === "open" ? { label: "Let it work on its own", icon: Moon, disabled: !canAct, onSelect: () => give("autonomous"),
            hint: "Starts when the budget allows. If it needs you and you are away, it decides the safe part itself." } : { label: "Take back", icon: Undo2, disabled: !canAct, onSelect: () => run("ungive", () => act("ungive", row.id)) },
          { label: "Edit the brief", icon: Pencil, disabled: !canAct, onSelect: () => setEditing(true) }, "-",
          { label: "Dismiss", icon: X, disabled: !canAct, onSelect: () => run("dismiss", () => act("dismiss", row.id)) }]} /> : null}
      </header>
      {editing && row ? (
        <EditForm row={row} onCancel={() => setEditing(false)} onSaved={() => setEditing(false)} />
      ) : (
        <>
          {why ? <p className="nx-suggest-why">{why}</p> : null}
          {brief ? <Fold label={row?.edited ? "The brief, edited by you" : "The brief"}><div className="nx-suggest-brief nx-scroll" tabIndex={0}>{brief}</div></Fold> : null}
          {verdict?.note ? <p className="nx-suggest-note">{verdict.note} You can still continue it here or keep it for later.</p> : null}
          {night?.reason ? <p className="nx-suggest-note">{night.reason}</p> : null}
          {row?.nightShiftError && status !== "taken" ? <p className="nx-suggest-note is-warn">Can't hand it over yet: {(<ErrorNotice error={row.nightShiftError} />)}</p> : null}
          {entry?.status === "error" ? <p className="nx-suggest-note is-warn">{(<ErrorNotice error={entry.error} />)}</p> : null}
          {entry?.status === "missing" ? <p className="nx-suggest-note">This suggestion isn't saved on this PC.</p> : null}
          {error ? <p className="nx-suggest-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
          {status === "open" || status === "given" ? (
            <footer className="nx-suggest-actions">
              <Button size="sm" variant="outline" disabled={!canAct} loading={busy === "here"} onClick={continueHere}
                title="Send the brief to this chat as its next message">Continue here</Button>
              <Button size="sm" variant="ghost" disabled={!canAct} loading={busy === "start"} onClick={start}
                title={row?.project || session?.cwd ? `Start a new chat in ${row?.project || session?.cwd}` : "Open a new chat with this brief"}>In a new chat</Button>
            </footer>
          ) : null}
          {status === "started" && row?.chatId && !here ? (
            <footer className="nx-suggest-actions">
              <Button size="sm" onClick={() => applyUiAction("session.open", { id: row.chatId })}>Open the chat</Button>
            </footer>
          ) : null}
        </>
      )}
    </section>
  );
}

/** The cards for the suggest calls in one thread block; nothing for any other block. */
export function NxSuggestionCards({ block, sessionId }) {
  const calls = suggestionCalls(block);
  if (!calls.length) return null;
  return calls.map(({ item, call }) => <NxSuggestionCard key={item.id} call={call} sessionId={sessionId} />);
}
