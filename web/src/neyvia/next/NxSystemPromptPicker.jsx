import { DisclosureIcon } from "./NxDisclosure.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Pencil, RotateCcw, ScrollText, Search, Star, Trash2 } from "lucide-react";

import "./nxSystemPrompt.css";
import { Button, CloseButton, Icon, IconButton, Popover, Spinner } from "./nxPrimitives.jsx";
import { callTool } from "./nxBus.js";
import { callNx } from "./nxApi.js";
import { NeyviaPromptEditorDialog } from "../NeyviaPromptEditorDialog.jsx";
import { SystemPromptPreview } from "./NxSystemPromptPreview.jsx";

// The system prompt Neyvia chats use, one click from the message box (the "Prompt" chip under it) and in Settings.
// Favourites are saved on the PC (neyvia.system_prompts.*, system_prompt_favourites.py), so Claude Code and every
// device see the same list. Picking one makes it the Chat prompt from the next message on; the prompt it replaces
// is kept by the PC and comes back under "Found in your earlier prompts", so nothing written is lost.

const CHANGED = "nx:system-prompts-changed";

async function tool(name, args = {}) {
  const receipt = await callTool(`neyvia.system_prompts.${name}`, args);
  return receipt?.result ?? receipt;
}

export function useSystemPrompts(query = "", enabled = true) {
  const [state, setState] = useState({ status: "loading", data: null, error: "" });
  const generation = useRef(0);
  const refresh = useCallback(() => {
    if (!enabled) return;
    const request = ++generation.current;
    tool("list", { query, limit: 60 })
      .then(data => { if (request === generation.current) setState({ status: "ready", data, error: "" }); })
      .catch(failure => { if (request === generation.current) setState(current => ({ ...current, status: "error", error: failure?.message || "Your saved prompts couldn't be read from your PC." })); });
  }, [query, enabled]);
  useEffect(() => {
    refresh();
    // An action's answer carries the whole unfiltered list: shown at once where no search is typed.
    const onChanged = event => {
      if (event.detail?.items && !query) { generation.current++; setState({ status: "ready", data: event.detail, error: "" }); }
      else refresh();
    };
    window.addEventListener(CHANGED, onChanged);
    return () => { generation.current++; window.removeEventListener(CHANGED, onChanged); };
  }, [refresh, query]);
  useEffect(() => { // the PC service was starting or busy: try again shortly
    if (state.status !== "error") return undefined;
    const timer = setTimeout(refresh, 5000);
    return () => clearTimeout(timer);
  }, [state.status, refresh]);
  return { ...state, refresh };
}

/** Saves, uses or removes a prompt and tells every open picker to refresh. */
export async function systemPromptAction(name, args) {
  const result = await tool(name, args);
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: result }));
  return result;
}

const chars = count => `${Number(count || 0).toLocaleString()} characters`;

function emptyHint(active, earlier) {
  if (active?.kind === "own") return "None yet. Save the prompt in use as a favourite, or write a new one.";
  if (earlier) return "None yet. Star one of your earlier prompts below, or write a new one.";
  return "None yet. Write a prompt with the button below, then star it.";
}

function NameForm({ initial, label, onSave, onCancel, busy }) {
  const [name, setName] = useState(initial || "");
  return (
    <form className="nx-sp-name" onSubmitCapture={event => { event.preventDefault(); if (name.trim()) onSave(name.trim()); }}>
      <input className="nx-input" autoFocus onFocus={event => event.target.select()} aria-label={label} value={name} maxLength={80} placeholder="Name it, e.g. Red teaming"
        onChange={event => setName(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onCancel(); } }} />
      <Button size="sm" variant="primary" type="submit" disabled={!name.trim()} loading={busy}>Save</Button>
      <Button size="sm" onClick={onCancel}>Cancel</Button>
    </form>
  );
}

function FavouriteRow({ item, busy, onUse, onRename, onRemove }) {
  const [mode, setMode] = useState(null); // "rename" | "remove"
  const [preview, setPreview] = useState(false);
  if (mode === "rename") return <div className="nx-sp-row is-editing"><NameForm initial={item.name} label={`New name for ${item.name}`} busy={busy} onCancel={() => setMode(null)} onSave={name => onRename(name).then(() => setMode(null), () => {})} /></div>;
  if (mode === "remove") {
    return (
      <div className="nx-sp-row is-confirm" role="alert">
        <span>Delete the favourite “{item.name}”? {item.inUse ? "Chats keep using it until you pick another." : ""}</span>
        <Button size="sm" variant="warn" loading={busy} onClick={() => onRemove().then(() => setMode(null), () => {})}>Delete</Button>
        <Button size="sm" onClick={() => setMode(null)}>Keep</Button>
      </div>
    );
  }
  return (
    <div role="listitem" className={`nx-sp-row${item.inUse ? " is-on" : ""}`}>
      <button type="button" aria-pressed={item.inUse} className="nx-sp-pick" disabled={busy || item.inUse} onClick={onUse}
        title={item.inUse ? "This is what agents are told now" : `Use “${item.name}” from your next message`}>
        <Icon as={Star} size={14} className="nx-sp-star is-filled" />
        <span className="nx-sp-main"><strong>{item.name}</strong><span>{item.preview}</span></span>
        {item.inUse ? <span className="nx-sp-inuse"><Icon as={Check} size={13} /> In use</span> : <span className="nx-sp-size">{chars(item.chars)}</span>}
      </button>
      <Button size="sm" aria-label={`View ${item.name}`} aria-expanded={preview} onClick={() => setPreview(value => !value)}>View</Button>
      <IconButton size="sm" icon={Pencil} label={`Rename ${item.name}`} onClick={() => setMode("rename")} />
      <IconButton size="sm" icon={Trash2} label={`Delete ${item.name}`} onClick={() => setMode("remove")} />
      {preview ? <SystemPromptPreview item={item} onClose={() => setPreview(false)} /> : null}
    </div>
  );
}

function SuggestionRow({ item, busy, onStar, onHide }) {
  const [naming, setNaming] = useState(false);
  const [preview, setPreview] = useState(false);
  if (naming) return <div className="nx-sp-row is-editing"><NameForm initial={item.name} label="Name for this favourite" busy={busy} onCancel={() => setNaming(false)} onSave={name => onStar(name).then(() => setNaming(false), () => {})} /></div>;
  return (
    <div className="nx-sp-row is-suggestion">
      <span className="nx-sp-main"><strong>{item.name}</strong><span>{item.foundIn} · {chars(item.chars)}</span><span className="nx-sp-preview">{item.preview}</span></span>
      <Button size="sm" aria-label={`View ${item.name}`} aria-expanded={preview} onClick={() => setPreview(value => !value)}>View</Button>
      <Button size="sm" variant="outline" icon={Star} onClick={() => setNaming(true)}>Star</Button>
      <CloseButton size="sm" label={`Hide ${item.name} from suggestions`} onClick={onHide} />
      {preview ? <SystemPromptPreview item={item} onClose={() => setPreview(false)} /> : null}
    </div>
  );
}

/** The picker's body: what is in use, favourites with search, earlier prompts to star, and the full editor. */
export function SystemPromptPanel({ onEditFull, onPicked }) {
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [savingCurrent, setSavingCurrent] = useState(false);
  const changing = useRef(false);
  const { status, data, error: loadError } = useSystemPrompts(query);
  const run = async (key, name, args, after) => {
    if (changing.current) return;
    changing.current = true;
    setBusy(key); setError("");
    try { const result = await systemPromptAction(name, args); after?.(result); return result; }
    catch (failure) { setError(failure?.message || "That didn't work on your PC."); throw failure; }
    finally { changing.current = false; setBusy(""); }
  };
  const quiet = promise => promise.catch(() => {});
  const active = data?.active;
  const items = data?.items || [];
  const suggestions = data?.suggestions || [];
  const searching = Boolean(query.trim());
  const showSearch = searching || (data?.total || 0) + suggestions.length > 3;
  return (
    <div className="nx-sp">
      <p className="nx-sp-lead">What agents are told before your own words. A change applies from your next message.</p>
      {status === "loading" && !data ? <p className="nx-sp-quiet"><Spinner /> Reading your saved prompts…</p> : null}
      {loadError ? <p className="nx-sp-error" role="alert">{(<ErrorNotice error={loadError} />)}</p> : null}
      {error ? <p className="nx-sp-error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
      {active ? (
        <div className="nx-sp-now">
          <span className="nx-sp-main"><span className="nx-sp-label">In use</span><strong>{active.name}</strong><span>{active.kind === "default" ? "Neyvia's own instructions" : chars(active.chars)}</span></span>
          {active.kind === "own" && !savingCurrent ? <Button size="sm" variant="outline" icon={Star} onClick={() => setSavingCurrent(true)}>Save as favourite</Button> : null}
          {active.kind !== "default" ? <Button size="sm" icon={RotateCcw} disabled={Boolean(busy)} loading={busy === "default"} onClick={() => quiet(run("default", "use", { default: true }, onPicked))} title="Go back to Neyvia's own instructions. Yours stay in your favourites or earlier prompts.">Use Neyvia's default</Button> : null}
        </div>
      ) : null}
      {savingCurrent ? <NameForm label="Name for the prompt in use" busy={busy === "current"} onCancel={() => setSavingCurrent(false)}
        onSave={name => quiet(run("current", "save", { name, current: true }, () => setSavingCurrent(false)))} /> : null}
      {showSearch ? (
        <label className="nx-sp-search">
          <Icon as={Search} size={14} />
          <input className="nx-input" type="search" value={query} placeholder="Find a saved prompt by name or words in it" aria-label="Find a saved prompt" onChange={event => setQuery(event.target.value)} />
        </label>
      ) : null}
      <div className="nx-sp-head">Favourites{data?.total ? ` · ${searching ? `${items.length} of ${data.total}` : data.total}` : ""}</div>
      {items.length ? (
        <div role="list" aria-label="Favourite system prompts" className="nx-sp-list">
          {items.map(item => (
            <FavouriteRow key={item.id} item={item} busy={Boolean(busy)}
              onUse={() => quiet(run(item.id, "use", { id: item.id }, onPicked))}
              onRename={name => run(item.id, "save", { id: item.id, name })}
              onRemove={() => run(item.id, "remove", { id: item.id })} />
          ))}
        </div>
      ) : data ? <p className="nx-sp-quiet">{searching ? "No favourite matches that." : emptyHint(active, suggestions.length)}</p> : null}
      {suggestions.length ? (
        <>
          <div className="nx-sp-head">Found in your earlier prompts</div>
          <p className="nx-sp-quiet">Prompts you wrote before that aren't favourites. Star one to keep it here; nothing is saved until you do.</p>
          <div className="nx-sp-list">
            {suggestions.map(item => (
              <SuggestionRow key={item.id} item={item} busy={Boolean(busy)}
                onStar={name => run(item.id, "save", { id: item.id, name })}
                onHide={() => quiet(run(item.id, "remove", { id: item.id }))} />
            ))}
          </div>
        </>
      ) : null}
      {onEditFull ? (
        <div className="nx-sp-foot">
          <Button size="sm" variant="outline" icon={Pencil} onClick={onEditFull}>Write or edit the full prompt…</Button>
        </div>
      ) : null}
    </div>
  );
}

const AGENT_NAMES = { "claude-code": "Claude Code", codex: "Codex" };

/** The "Prompt" chip under a chat's message box and on the new-chat screen. Claude Code and Codex keep their own
 * instructions and add the chosen prompt on top (connected_sessions/claude.py, codex.py); with the default chosen,
 * they add nothing. */
export function SystemPromptPicker({ agent = "neyvia" }) {
  const anchor = useRef(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const { data } = useSystemPrompts("", true);
  const active = data?.active;
  const other = AGENT_NAMES[agent];
  const label = active ? (active.kind === "default" ? (other ? `${other}'s own prompt` : "Default prompt") : active.name) : "Prompt";
  const note = other ? `${other} keeps its own instructions. Neyvia adds the prompt you choose here on top, in chats it runs.` : "";
  return (
    <>
      <button ref={anchor} type="button" className={`nx-chip nx-sp-chip${active && active.kind !== "default" ? " is-custom" : ""}`} aria-haspopup="dialog" aria-expanded={open}
        onClick={() => setOpen(value => !value)} title={`Agent instructions: ${other && active?.kind === "default" ? `${other}'s own` : active?.name || "loading"} · change it or pick a favourite`}>
        <Icon as={ScrollText} size={14} />
        <span className="nx-chip-label">System prompt: {label}</span>
        <DisclosureIcon open={open} direction="down" />
      </button>
      <Popover anchor={anchor} open={open} onClose={() => setOpen(false)} width={Math.min(480, window.innerWidth - 16)} className="nx-sp-container" label="System prompt">
        <div className="nx-picker nx-sp-popover">
          <div className="nx-picker-head">System prompt</div>
          {note ? <p className="nx-sp-agent-note">{note}</p> : null}
          <SystemPromptPanel onPicked={() => setOpen(false)} onEditFull={() => { setOpen(false); setEditing(true); }} />
        </div>
      </Popover>
      {editing ? <NeyviaPromptEditorDialog callBackend={callNx} initialRole="chat" onClose={() => { setEditing(false); window.dispatchEvent(new Event(CHANGED)); }} /> : null}
    </>
  );
}
