import React, { useEffect, useState } from "react";
import { openSetting } from "./nxSettingsOpen.js";
import { Button } from "./nxPrimitives.jsx";
import { Compass, Target } from "lucide-react";
import { filesCall } from "./nxDocsApi.js";
import { draftHints, draftProposal, draftSources, draftTool } from "./nxDraftTools.js";
import "./nxDraftTools.css";

// An explicit local writing operation. Leave the provider, access and file
// destination alone. The server independently checks them before dispatch.
const template = [
  "Write one short pitch of about 60 words for the game below. Put its title alone on the first line. Then give one paragraph of original copy. No Markdown.",
  "Title: Night Signal\nIdea: Guide a sailboat by listening to a distant radio.",
  "Title: Metro Chef\nIdea: Cook for passengers between train stops.",
  "Title: Cloud Keeper\nIdea: Grow an orchard in a moving sky.",
].join("\n\n");

// Do not ask for edit access just because someone wants code in their reply.
// This does not grant any access. An operation on disk keeps the normal check.
export function sourceInChat(text) {
  const opening = text.slice(0, 2048).toLowerCase();
  if (text.length > 32768 || !/\b(?:code|source|functions?|javascript|typescript|python|swift|rust|java|fonctions?)\b/.test(opening)) return false;
  if (!/\b(?:return|output|give|provide|reply|respond|donne|renvoie|réponds|rends)\b.{0,32}\b(?:only|exactly|just|uniquement|seulement|exactement)\b/.test(opening)) return false;
  if (!/\b(?:no markdown|without markdown|no (?:code )?fences|only (?:the )?(?:source )?code|in (?:the )?chat|no files?|sans markdown|uniquement le code|dans le chat)\b/.test(opening)) return false;
  if (/\b(?:terminal|repository|workspace|folder|attachment|uploaded|attached|dossier|dépôt|pièce jointe|pull request|commit|checkout|tools?|codebase|shell|browser|command line|stdout|stdin|lint|npm|compiler?|run|test|debug|benchmark|verify|validate|refactor|patch|execute|install|save|overwrite|download|search|web|internet|existing|prior|previous|yesterday|ci-dessus|outils?|modifie|ouvre|exécute|lance|enregistre|vérifie|installe|sauvegarde|fichier existant|to disk|on disk|export|disk|clone|git|push|readme|publish|deployment|deploy|upload|modify|directory|zip)\b/i.test(text)) return false;
  if (/\b(?:create|read|open|update|edit|lis|ouvre|mets à jour|modifie)\b.{0,55}\b(?:tests?|it|code|files?|scripts?|fichiers?|programme|program|commands?|commandes?)\b/i.test(text)) return false;
  return !/(?:https?:\/\/|\/Users\/|(?:\.\.?|~)\/|[\w-]+\.(?:[cm]?[jt]sx?|py|rs|go|swift|cpp|java)\b|\bwrite (?:it |this |them )?to\b)/i.test(text);
}

export const parallelCommand = text => /^\s*\/parallel(?=\s|$)/.test(text);
const bytes = text => new TextEncoder().encode(text).length;

export function useParallelDrafts({ draft, current, local, low, readOnly, project, attached }) {
  const active = current && parallelCommand(draft);
  const [status, setStatus] = useState(null);
  useEffect(() => {
    if (!active || !local) { setStatus(null); return; }
    let live = true, request = 0;
    const update = async () => {
      const currentRequest = ++request;
      try {
        const { connectionsApi } = await import("./NxConnections.jsx");
        const { metal } = await connectionsApi({ id: "local-models", operation: "model-status" });
        if (live && request === currentRequest) setStatus(metal?.parallelDrafts === true && metal.decoder === "dflash2" ? "on" : "off");
      } catch {
        if (live && request === currentRequest) setStatus("error");
      }
    };
    void update();
    window.addEventListener("focus", update);
    window.addEventListener("nx:local-model-status", update);
    return () => {
      live = false;
      window.removeEventListener("focus", update);
      window.removeEventListener("nx:local-model-status", update);
    };
  }, [active, local]);
  if (!active) return null;
  const raw = draft.trim().slice("/parallel".length).trim();
  const [rules, ...tasks] = raw.split(/\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*/).map(s => s.trim());
  let issue = "";
  if (!local) issue = "Choose Qwen4 35B · Unbound Q6 on this Mac.";
  else if (!status) issue = "Checking the Q6 engine…";
  else if (status === "error") issue = "Couldn’t check Q6. Reopen this chat to try again.";
  else if (status === "off") issue = "Choose Try Parallel drafts under Local models. Unload Q6 first if needed.";
  else if (!low || !readOnly || project) issue = "Choose Low, Read only and No folder.";
  else if (attached) issue = "Remove attachments. Each draft can use only the text you give it.";
  else if (tasks.length < 2 || !rules) issue = "Write one paragraph of shared instructions, then 2–16 separate tasks. Leave a blank line between paragraphs.";
  else if (tasks.length > 16) issue = "Split this into smaller requests. One reply can include up to 16 drafts.";
  else if (bytes(draft.trim()) > 24576 || bytes(rules) > 4096 || tasks.some(t => bytes(t) > 6144))
    issue = "Use up to 4 KB of shared instructions, 6 KB per task and 24 KB in all.";
  return { issue, raw, count: tasks.length, needsProfile: local && ["off", "error"].includes(status) };
}

export function ParallelNotice({ plan, update }) {
  if (!plan) return null;
  return <div className="nx-notice" style={{ flexWrap: "wrap" }}>
    <span role="status" style={{ flex: "1 1 270px" }}><strong>Parallel drafts</strong> · {plan.issue ||
      (plan.count + " tasks. Each sees only the shared instructions and its own paragraph. Check that the parts agree.")}</span>
    <div className="nx-set-buttons">
      {plan.needsProfile ? <Button type="button" variant="outline" size="sm" onClick={() => openSetting("local-models")}>Local models</Button> : null}
      {!plan.raw ? <Button type="button" variant="outline" size="sm" onClick={() => update("/parallel " + template)}>Use example</Button> : null}
      <Button type="button" variant="ghost" size="sm" onClick={() => update(plan.raw)}>Use regular chat</Button>
    </div>
  </div>;
}

export function draftCommands(setDraft) {
  return [
    { name: "reframe", icon: Compass, label: "Find the right terms", description: "Explore project names and technical language before sending." },
    { name: "sharpen", icon: Target, label: "Make the result measurable", description: "Add a clear outcome and checks to your draft." },
  ].map(item => ({ ...item, id: item.name, run: () => setDraft("/" + item.name + " ") }));
}

function DraftEditor({ tool, project, apply }) {
  const [focus, setFocus] = useState("");
  const [excluded, setExcluded] = useState([]);
  const [listing, setListing] = useState(null);
  const reframe = tool.mode === "reframe";
  useEffect(() => {
    if (!reframe || !project) return;
    let active = true;
    const timer = setTimeout(() => {
      filesCall("list", { path: project, showHidden: false })
        .then(data => { if (active) setListing(data.entries || []); })
        .catch(() => { if (active) setListing(false); });
    }, 250);
    return () => { active = false; clearTimeout(timer); };
  }, [project, reframe]);
  const hints = draftHints(tool.text);
  const names = listing ? draftSources(tool.text, listing) : [];
  const selected = hints.filter(h => !excluded.includes(h.term));
  const picks = names.filter(name => !excluded.includes(name));
  const choice = (key, label) => <label key={key}><input type="checkbox" checked={!excluded.includes(key)}
    onChange={event => setExcluded(event.target.checked ? excluded.filter(k => k !== key) : [...excluded, key])} />{label}</label>;
  const preview = draftProposal(tool, selected, picks, focus);
  return <section className="nx-draft-tools" aria-label="Draft review" onKeyDown={e => {
    if (e.key === "Enter" && e.target.tagName === "INPUT") e.preventDefault();
    e.stopPropagation();
  }}>
    <header><strong>{reframe ? "Find the right terms" : "Define success"}</strong>
      <button type="button" onClick={() => apply(tool.text)}>Keep original</button></header>
    {!tool.text.trim() ? "Type or dictate your request after the command." : <>
      {hints.map(h => choice(h.term, reframe ? h.term + " — " + h.meaning : h.check))}
      {reframe && <small>{!project ? "Choose a project to match file names." : listing === false ? "Project unavailable. Using your words only."
        : !listing ? "Checking project names…" : names.length ? "Matching names in this folder" : "No matching names in this folder."}</small>}
      {names.map(name => choice(name, name))}
      <input type="text" aria-label="Success means" placeholder="Success means… (optional)" value={focus} onChange={e => setFocus(e.target.value)} />
      {preview && <details><summary>Preview draft</summary><div>{preview}</div></details>}
      <footer><button type="button" disabled={!preview} onClick={() => apply(preview)}>Use draft</button>
        <button type="button" onClick={() => apply(draftProposal(tool, selected, picks, focus, true))}>Draft agent review</button></footer>
      <small>Both options stay in the composer until you send.</small>
    </>}
  </section>;
}

export function NxDraftTools({ draft, setDraft, project }) {
  const [undo, setUndo] = useState(null);
  const tool = draftTool(draft);
  useEffect(() => { if (undo && draft !== undo.after) setUndo(null); }, [draft, undo]);
  if (!tool) return undo && draft === undo.after ? <div className="nx-draft-tools">
    <button type="button" onClick={() => setDraft(undo.before)}>Undo draft change</button></div> : null;
  return <DraftEditor key={JSON.stringify([tool.mode, project])} tool={tool} project={project}
    apply={after => { setUndo({ before: draft, after }); setDraft(after); }} />;
}
