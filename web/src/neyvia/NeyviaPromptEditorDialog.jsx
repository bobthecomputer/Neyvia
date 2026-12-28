import { X } from "lucide-react";
import { DisclosureSummary } from "./next/NxDisclosure.jsx";
import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { useEffect, useRef, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import "./NeyviaPromptEditorDialog.css";
import { readPromptImport } from "./promptFileImport.js";
import { callTool } from "./next/nxBus.js";

// Favourite prompts (system_prompt_favourites.py): load one into the text box, or star the text being edited.
const favouriteTool = async (name, args = {}) => { const receipt = await callTool(`neyvia.system_prompts.${name}`, args); return receipt?.result ?? receipt; };

const ROLES = ["common", "chat", "reader", "planner", "executor", "verifier"];
// The service's names for the kinds of agent, in words: the tab, what its text box holds, and when it is used.
const ROLE_WORDS = {
  common: ["All of them", "What all of them are told", "Every kind of agent follows this. What you write for one kind is added after it."],
  chat: ["Chat", "What agents are told in a chat", "For the agent you talk to in a chat."],
  reader: ["Reader", "What the reader is told", "For the helper that reads and reports, and changes nothing."],
  planner: ["Planner", "What the planner is told", "For the helper that writes the plan."],
  executor: ["Worker", "What the worker is told", "For the helper that carries out the plan."],
  verifier: ["Checker", "What the checker is told", "For the helper that checks the result."],
};
// Who a text is for; the service's label names its own parts ("Runtime · claude-code").
const scopeWords = (item, route = {}) => ({ global: "All agents and models", runtime: `Every ${route.runtime} chat`, provider: `Every ${route.provider} model`,
  model: `Only ${route.model}`, route: `Only ${route.model} in ${route.runtime}` })[item.kind] || item.label;
const MAX_PROMPT_CHARACTERS = 100_000;
const SYSTEM_PROMPT_RUNTIMES = new Set(["neyvia-agent", "neyvia", "own", "codex", "codex-cli", "openai-codex", "opencode", "open-code", "opencode-native", "opencode-go", "claude", "claude-code"]);
const promptKey = (scopeId, role) => `${scopeId}::${role}`;

function instructionsFor(library, role) {
  return String(role === "common" ? library?.common?.instructions || "" : library?.roles?.[role]?.instructions || "");
}
function scopedInstructions(library, scopeId, role) {
  return String(library?.scopes?.[scopeId]?.roles?.[role]?.instructions || "");
}
function globalEffectivePrompt(library, role) {
  const composition = library?.composition?.[role];
  if (composition?.mode === "role-replaces-defaults") return instructionsFor(library, role);
  if (composition?.mode === "shared-replaces-defaults") return instructionsFor(library, "common");
  return `${instructionsFor(library, "common")}\n\n${instructionsFor(library, role)}`;
}
function inheritedPrompt(library, scopeId, role) {
  const index = (library?.scopeOptions || []).findIndex(item => item.id === scopeId);
  for (let cursor = index - 1; cursor >= 0; cursor--) {
    const prompt = scopedInstructions(library, library.scopeOptions[cursor].id, role);
    if (prompt) return prompt;
  }
  return globalEffectivePrompt(library, role);
}
function scopeDescriptor(library, scopeId) {
  const kind = library?.scopeOptions?.find(item => item.id === scopeId)?.kind;
  const route = library?.activeRoute || {};
  if (kind === "runtime") return { runtime: route.runtime, provider: null, model: null };
  if (kind === "provider") return { runtime: null, provider: route.provider, model: null };
  if (kind === "model") return { runtime: null, provider: route.provider, model: route.model };
  if (kind === "route") return { runtime: route.runtime, provider: route.provider, model: route.model };
  return { runtime: null, provider: null, model: null };
}

export function NeyviaPromptEditorDialog({ callBackend, initialRole = "chat", activeRoute, onClose }) {
  const dialog = useRef(null);
  const fileInput = useRef(null);
  const [library, setLibrary] = useState(null);
  const [role, setRole] = useState(ROLES.includes(initialRole) ? initialRole : "chat");
  const [scopeId, setScopeId] = useState("global");
  const [drafts, setDrafts] = useState({});
  const [state, setState] = useState("loading");
  const [error, setError] = useState("");
  const [fileName, setFileName] = useState("");
  const [alternatePicker, setAlternatePicker] = useState(false);
  const [favourites, setFavourites] = useState([]);
  const [favouriteName, setFavouriteName] = useState(null); // null: not naming; text: the name being typed
  const [favouriteNote, setFavouriteNote] = useState("");
  useEffect(() => {
    favouriteTool("list", { limit: 200 }).then(data => setFavourites(data?.items || [])).catch(() => setFavourites([]));
  }, []);
  const loadFavourite = async id => {
    if (!id) return;
    try {
      const favourite = await favouriteTool("read", { id });
      if (!favourite?.exists) throw new Error("it was deleted");
      setDrafts(current => ({ ...current, [promptKey(scopeId, role)]: favourite.text }));
      setFileName(""); setError(""); setState("ready");
      setFavouriteNote(`Loaded the favourite “${favourite.name}”. Save to use it.`);
    } catch (cause) { setError(`Could not load that favourite: ${cause?.message || cause}`); }
  };
  const saveFavourite = async () => {
    const name = (favouriteName || "").trim();
    if (!name) return;
    try {
      await favouriteTool("save", { name, text: drafts[promptKey(scopeId, role)] ?? savedFor(scopeId, role) });
      const data = await favouriteTool("list", { limit: 200 }); // an owner click's answer is its receipt, not the list
      setFavourites(data?.items || []);
      setFavouriteName(null); setError("");
      setFavouriteNote(`Saved “${name}” to your favourites.`);
      window.dispatchEvent(new Event("nx:system-prompts-changed"));
    } catch (cause) { setError(`Could not save the favourite: ${cause?.message || cause}`); }
  };

  const callPromptBackend = async (command, payload = {}) => {
    const data = await callBackend(command, payload, { throwOnError: true });
    if (data == null) throw new Error("Neyvia did not answer. Check that it is running on the PC, then try again.");
    return data;
  };
  const loadLibrary = () => callPromptBackend("get_agent_prompt_library_command", {
    runtime: activeRoute?.runtime, provider: activeRoute?.provider, model: activeRoute?.model,
  });
  const hydrate = data => {
    setLibrary(data);
    setScopeId(current => data.scopeOptions?.some(item => item.id === current) ? current : "global");
    setDrafts(current => {
      const next = { ...current };
      for (const item of ROLES) {
        const key = promptKey("global", item);
        if (!(key in next)) next[key] = instructionsFor(data, item);
      }
      return next;
    });
    setState("ready");
  };
  const savedFor = (selectedScope, selectedRole) => selectedScope === "global"
    ? instructionsFor(library, selectedRole)
    : scopedInstructions(library, selectedScope, selectedRole) || inheritedPrompt(library, selectedScope, selectedRole);
  const dirty = selectedRole => selectedScopeDirty(scopeId, selectedRole);
  const selectedScopeDirty = (selectedScope, selectedRole) => Boolean(library
    && !(selectedScope !== "global" && selectedRole === "common")
    && (drafts[promptKey(selectedScope, selectedRole)] ?? savedFor(selectedScope, selectedRole)) !== savedFor(selectedScope, selectedRole));
  const dirtyRoles = ROLES.filter(item => selectedScopeDirty(scopeId, item));
  const allDirtyEntries = Object.entries(drafts).filter(([key, value]) => {
    const splitAt = key.lastIndexOf("::");
    if (splitAt < 0) return false;
    const savedScope = key.slice(0, splitAt);
    const savedRole = key.slice(splitAt + 2);
    return ROLES.includes(savedRole) && selectedScopeDirty(savedScope, savedRole) && value !== savedFor(savedScope, savedRole);
  });

  useEffect(() => {
    const element = dialog.current;
    if (element) element.showModal();
    return () => { if (element?.open) element.close(); };
  }, []);
  useEffect(() => {
    let active = true;
    loadLibrary().then(data => { if (active) hydrate(data); }).catch(cause => {
      if (!active) return;
      setError(String(cause?.message || cause));
      setState("error");
    });
    return () => { active = false; };
  }, [callBackend, activeRoute?.runtime, activeRoute?.provider, activeRoute?.model]);

  const draft = drafts[promptKey(scopeId, role)] ?? savedFor(scopeId, role);
  const roleDirty = dirty(role);
  const roleCanEdit = scopeId === "global" || role !== "common";
  const savedEffectivePrompt = scopeId === "global" ? globalEffectivePrompt(library, role === "common" ? "chat" : role)
    : scopedInstructions(library, scopeId, role) || inheritedPrompt(library, scopeId, role);
  const ownOverride = scopeId !== "global" && Boolean(scopedInstructions(library, scopeId, role));
  const [held, setHeld] = useState(false); // asked to close with changes that are not saved
  const unsaved = allDirtyEntries.length;
  useEffect(() => { if (!unsaved) setHeld(false); }, [unsaved]);
  const close = () => { if (unsaved) setHeld(true); else onClose(); };
  const save = async () => {
    if (!library || !draft.trim() || !roleCanEdit) return;
    setState("saving"); setError("");
    try {
      const payload = scopeId === "global"
        ? role === "common"
          ? { expectedRevision: library.revision, common: { instructions: draft } }
          : { expectedRevision: library.revision, roles: { [role]: { instructions: draft } } }
        : { expectedRevision: library.revision, scopeId, ...scopeDescriptor(library, scopeId), role, instructions: draft };
      await callPromptBackend("save_agent_prompt_library_command", payload);
      const data = await loadLibrary();
      setLibrary(data);
      setDrafts(current => ({ ...current, [promptKey(scopeId, role)]: scopeId === "global" ? instructionsFor(data, role) : scopedInstructions(data, scopeId, role) }));
      setState("saved");
    } catch (cause) {
      setError(String(cause?.message || cause));
      setState("error");
    }
  };
  const reset = async () => {
    if (!library) return;
    setState("saving"); setError("");
    try {
      const payload = { role, expectedRevision: library.revision, ...(scopeId === "global" ? {} : { scopeId, ...scopeDescriptor(library, scopeId) }) };
      await callPromptBackend("reset_agent_prompt_library_command", payload);
      const data = await loadLibrary();
      setLibrary(data);
      setDrafts(current => ({ ...current, [promptKey(scopeId, role)]: scopeId === "global" ? instructionsFor(data, role) : inheritedPrompt(data, scopeId, role) }));
      setState("saved");
    } catch (cause) {
      setError(String(cause?.message || cause));
      setState("error");
    }
  };
  const applyPromptFile = (name, text) => {
    const content = String(text || "").replace(/^\uFEFF/, "");
    if (content.length > MAX_PROMPT_CHARACTERS) {
      setError(`This file has ${content.length.toLocaleString()} characters. The limit is ${MAX_PROMPT_CHARACTERS.toLocaleString()}.`);
      setFileName("");
      return;
    }
    setDrafts(current => ({ ...current, [promptKey(scopeId, role)]: content }));
    setFileName(name); setError(""); setState("ready");
  };
  const importPrompt = async event => {
    const file = event.target.files?.[0]; event.target.value = "";
    if (!file) return;
    try { const imported = await readPromptImport(file); applyPromptFile(imported.fileName, imported.text); }
    catch (cause) { setError(`Could not read ${file.name}: ${cause?.message || "file access failed"}`); setFileName(""); }
  };
  const importPromptFromExplorer = async () => {
    try {
      const selected = await invoke("import_agent_prompt_file_command");
      if (selected) applyPromptFile(selected.fileName, selected.text);
    } catch (cause) { setError(`The file picker couldn't open: ${String(cause?.message || cause)}. Choose a file below to try the other picker.`); setAlternatePicker(true); setFileName(""); }
  };
  const discardAll = () => {
    setDrafts(current => ({ ...current, ...Object.fromEntries(ROLES.map(item => [promptKey(scopeId, item), savedFor(scopeId, item)])) }));
    setFileName(""); setError("");
  };

  const options = library?.scopeOptions || [{ id: "global", kind: "global", label: "" }];

  return <dialog aria-label="What agents are told" className="neyvia-prompt-editor" onCancel={event => { event.preventDefault(); close(); }} ref={dialog}>
    <header>
      <div><h2>What agents are told</h2><p>Choose who this is for. It applies{library?.scopeOptions?.length > 1 ? "" : " to every agent and model,"} from your next message.</p></div>
      <button aria-label="Close" title="Close" onClick={close} type="button"><X aria-hidden="true" size={16} strokeWidth={1.75} /></button>
    </header>
    {state === "loading" ? <div role="status" className="neyvia-prompt-editor__loading"><span className="neyvia-prompt-editor__spinner" /> Reading what agents are told…</div> : null}
    {held && unsaved ? <p className="neyvia-prompt-editor__error" role="alert">{unsaved === 1 ? "You have one unsaved change. Save it or discard it first." : `You have ${unsaved} unsaved changes. Save them or discard them first.`}</p> : null}
    {error ? <p className="neyvia-prompt-editor__error" role="alert">{(<ErrorNotice error={error} />)}</p> : null}
    {state === "error" && !library ? <div className="neyvia-prompt-editor__retry"><button onClick={() => { setState("loading"); setError(""); loadLibrary().then(hydrate).catch(cause => { setError(String(cause?.message || cause)); setState("error"); }); }} type="button">Try again</button></div> : null}
    {library ? <>
      {options.length > 1 ? <><label className="neyvia-prompt-editor__scope-label" htmlFor="neyvia-prompt-editor-scope">For</label>
      <select id="neyvia-prompt-editor-scope" className="neyvia-prompt-editor__scope" onChange={event => { setScopeId(event.target.value); setError(""); setFileName(""); }} value={scopeId}>
        {options.map(item => <option key={item.id} value={item.id}>{scopeWords(item, library.activeRoute)}{library.scopes?.[item.id]?.roles?.[role] ? " · has its own" : ""}</option>)}
      </select></> : null}
      {activeRoute?.runtime === "hermes" ? <p className="neyvia-prompt-editor__composition">Hermes keeps its own instructions and gets this text on top of them.</p> : activeRoute?.runtime && !SYSTEM_PROMPT_RUNTIMES.has(activeRoute.runtime) ? <p className="neyvia-prompt-editor__composition">This agent keeps its own instructions and gets this text with your message.</p> : null}
      <div className="neyvia-prompt-editor__roles" role="tablist" aria-label="Kind of agent">
        {ROLES.map(item => <button aria-disabled={scopeId !== "global" && item === "common"} aria-selected={role === item} disabled={scopeId !== "global" && item === "common"} key={item} onClick={() => { setRole(item); setError(""); setFileName(""); }} role="tab" type="button">{ROLE_WORDS[item][0]}{selectedScopeDirty(scopeId, item) ? <span aria-label="not saved" className="neyvia-prompt-editor__dirty-dot" /> : null}</button>)}
      </div>
      <p className="neyvia-prompt-editor__composition">{ROLE_WORDS[role][2]}{scopeId === "global" ? "" : role === "common" ? " To change it, choose All agents and models above." : ownOverride ? " This choice has its own text, used instead of the general one." : " It uses the general text until you save its own here."}</p>
      <details className="neyvia-prompt-editor__effective">
        <DisclosureSummary>{role === "common" ? "See all of what a chat is told now" : "See all of what it is told now"}</DisclosureSummary>
        <pre>{savedEffectivePrompt}</pre>
      </details>
      <div className="neyvia-prompt-editor__field-head"><label htmlFor="neyvia-prompt-editor-content">{ROLE_WORDS[role][1]}</label><button disabled={state === "saving" || !roleCanEdit} onClick={() => isTauri() ? void importPromptFromExplorer() : fileInput.current?.click()} type="button">Import .txt or .md</button><input accept=".txt,.md,text/plain,text/markdown" aria-label="Import a text or Markdown file" className="neyvia-prompt-editor__file" onChange={importPrompt} ref={fileInput} type="file" /></div>
      <div className="neyvia-prompt-editor__favourites">
        {favourites.length ? <select aria-label="Load a favourite prompt into the text box" disabled={state === "saving" || !roleCanEdit} onChange={event => { void loadFavourite(event.target.value); event.target.value = ""; }} value="">
          <option value="">Load a favourite…</option>
          {favourites.map(item => <option key={item.id} value={item.id}>{item.name} · {item.chars.toLocaleString()} characters</option>)}
        </select> : <span>No favourite prompts yet.</span>}
        {favouriteName === null
          ? <button disabled={!draft.trim()} onClick={() => { setFavouriteName(""); setFavouriteNote(""); }} type="button">☆ Save this text as a favourite</button>
          : <form onSubmit={event => { event.preventDefault(); void saveFavourite(); }}>
              <input aria-label="Favourite name" autoFocus maxLength={80} onChange={event => setFavouriteName(event.target.value)} placeholder="Name it, e.g. Red teaming" value={favouriteName} />
              <button className="primary" disabled={!favouriteName.trim()} type="submit">Save favourite</button>
              <button onClick={() => setFavouriteName(null)} type="button">Cancel</button>
            </form>}
      </div>
      {alternatePicker ? <div className="neyvia-prompt-editor__retry"><button type="button" onClick={() => fileInput.current?.click()}>Choose a file</button></div> : null}
      {favouriteNote ? <p className="neyvia-prompt-editor__file-note" role="status">{favouriteNote}</p> : null}
      {fileName ? <p className="neyvia-prompt-editor__file-note">Imported {fileName}. Read it through below, then save to use it.</p> : null}
      <textarea aria-describedby="neyvia-prompt-editor-count" disabled={state === "saving" || !roleCanEdit} id="neyvia-prompt-editor-content" maxLength={MAX_PROMPT_CHARACTERS} onChange={event => { setDrafts(current => ({ ...current, [promptKey(scopeId, role)]: event.target.value })); setState("ready"); }} rows={14} value={draft} />
      <span className="neyvia-prompt-editor__count" id="neyvia-prompt-editor-count">{draft.length.toLocaleString()} / {MAX_PROMPT_CHARACTERS.toLocaleString()} characters</span>
      <footer>
        <span role="status">{unsaved ? `${unsaved} unsaved change${unsaved === 1 ? "" : "s"}` : state === "saved" ? "Saved" : ""}</span>
        <div><button disabled={state === "saving" || !dirtyRoles.length} onClick={discardAll} type="button">Discard changes</button><button disabled={state === "saving" || (scopeId !== "global" && !ownOverride)} onClick={reset} type="button">{scopeId === "global" ? "Back to Neyvia’s own" : "Use the general text"}</button><button className="primary" disabled={state === "saving" || !roleDirty || !draft.trim()} onClick={save} type="button">{state === "saving" ? "Saving…" : "Save"}</button></div>
      </footer>
    </> : null}
  </dialog>;
}
