// Release QA M16: a chat that runs Read only cannot save anything, and an agent can still say it showed a file.
// These pure checks let the composer ask before sending, and let the thread mark a claim nothing backs.
import { accessOf } from "./nxWorkflowModel.js";

// Older windows use this placeholder in the provider list so their automatic
// Full access expires when the switch goes off. It is never a person's pick.
export const pickedMode = mode => typeof mode === "string" && mode && mode !== "danger-mode" ? mode : null;
export const fullMode = modes => (modes || []).find(mode => pickedMode(mode?.id) && /full|bypass|danger/i.test(mode.id))?.id || null;

/** Leave access inheritance to the service. In particular, never turn a
 * temporary full-access default into a lasting choice for this chat. */
export function turnAccess(pick, automatic) {
  const permission = pickedMode(pick);
  if (permission) return { permission_mode: permission, accessFrom: "person" };
  return pickedMode(automatic) ? { permission_mode: automatic, accessFrom: "danger" } : {};
}

/** A retry, resume or another action outside the box uses its latest choice.
 * If the choice cannot be read, silently inheriting a wider run is unsafe. */
export function savedTurnAccess(id, read = key => globalThis.localStorage?.getItem(key), automatic = null) {
  try {
    const stored = JSON.parse(read("nx.choice." + id) || "null");
    if (stored?.permission != null && typeof stored.permission !== "string") throw Error();
    return turnAccess(stored?.permission, automatic);
  } catch {
    throw new Error("Could not read this chat's access setting. Choose it in chat settings before trying again.");
  }
}

// A request to create, save, edit or export, read sentence by sentence. A question asks nothing ("What does this
// fix do?", "Build failed, why?"). Otherwise either the sentence names an output (a file type or name, "save",
// "in this folder", "a poster for..."), or one of its clauses opens with a verb that changes something.
const OUTPUT = /\b(?:as|to|into|in) (?:a |an )?(?:png|jpe?g|gif|webp|pdf|svg|docx?|xlsx|pptx|mp4|csv|zip|md|markdown|html|json)\b|\b(?:as|to|into|named|called)\s+[\w./-]*\.(?:png|jpe?g|gif|webp|pdf|svg|docx?|xlsx|pptx|mp4|csv|zip|md|html|json|txt|py|jsx?|tsx?|css)\b|\b(?:save[sd]?|saving|export(?:s|ed|ing)?|write (?:it|them|this|that|to|a file|out)|in(?:to)? this folder|to disk)\b/i;
const VERBS = /^(?:create|make|save|export|write|edit|modify|fix|rename|delete|remove|move|install|commit|add|update|generate|render|draw|build|convert|turn|change|replace|overwrite|refactor|implement|apply|patch|download|store|put|design|translate|bump|tag|set up|configure|rewrite|reformat|format|upgrade|downgrade|migrate|scaffold|initiali[sz]e|wire up|hook up|clean up|tidy|deploy|publish|push|merge|revert|uninstall)\b/i;
// The same words used as nouns: "Commit 3 broke...", "Build failed", "Fix didn't work", "Change of plans".
const AS_NOUN = /^\w+\s+(?:\d|#|of\b|is\b|was\b|has\b|had\b|isn't|wasn't|failed|fails|broke|breaks|didn't|doesn't|did not|does not|worked|works|went|log|logs|error|errors|output|message|step|button|history|time)\b/i;
// The verb opens a noun phrase that is the subject: "Push notifications don't work", "Merge conflicts keep showing up",
// "Tag names are case sensitive", "Publish date shows the wrong year". An object ("Make it work") is no subject, and
// "Make links work on mobile" asks for a change: make, let, have, help and get open a request, never a noun phrase.
const NOUN_SUBJECT = /^(?!(?:make|let|have|help|get)\b)\w+\s+(?!(?:it|this|that|these|those|the|a|an|them|my|our|your|his|its|their|all|any|each|every|both|some|me|us|him|her|everything|something|anything|whatever|whichever|what|which|sure)\b)[\w-]+\s+(?:don't|doesn't|didn't|won't|can't|isn't|aren't|wasn't|weren't|keep|keeps|kept|are|is|was|were|show|shows|showed|has|have|had|look|looks|seem|seems|fail|fails|failed|work|works|worked|stopped|broke|break|breaks|appear|appears)\b/i;
// Writing as the reply itself (2 Nov: "Write about 120 words on a quiet river at dawn, in plain prose" asked to allow edits):
// "write" followed by "about", or by an amount or kind of chat text. A named file or file type is still OUTPUT above.
const PROSE = /^write\s+(?:about\b|(?:(?:me|us)\s+)?(?:a|an|some|one|two|three|four|five|a few|another|\d+)\s+(?:[\w-]+\s+){0,3}?(?:words?|lines?|sentences?|paragraphs?|poems?|haikus?|stor(?:y|ies)|limericks?|verses?|songs?|jokes?|riddles?|lyrics|repl(?:y|ies)|answers?|messages?|emails?|tweets?|captions?|descriptions?|summar(?:y|ies)|intros?|letters?|speech|bio|taglines?|slogans?|toasts?)\b)/i;
const LEAD = /^(?:(?:please|ok(?:ay)?|now|then|also|and|so|just|first|next|finally|go ahead and|(?:can|could|would|will) you(?: please)?|i(?:'d| would) like you to|i (?:want|need) you to|let'?s|you (?:should|can)|try to)\s+)+/i;
// Asking for a thing to be made: "I want a poster ...", "A logo for the bakery".
const MAKE_THING = /^(?:(?:i (?:want|need)|i'd like|give me|get me)\s+)?(?:a|an|some|new)\s+(?:[\w-]+\s+){0,2}?(?:poster|logo|image|picture|file|document|report|deck|slides?|spreadsheet|video|page|website|app|script|diagram|chart|banner|flyer|icon|drawing|illustration)\b(?!\s+(?:is|was|has|had|isn't|wasn't|didn't|doesn't|keeps|broke|failed)\b)/i;
// A report about something ("The export to PDF is broken on Safari"): its subject is a thing, and it says how it is.
const REPORT = /^(?:the|this|that|my|our|your|its|their)\b[^,;:]*?\b(?:is|are|was|were|isn't|aren't|wasn't|weren't|keeps|kept|fails|failed|broke|breaks|doesn't|didn't|won't|stopped|seems|looks|has been|crashes|crashed)\b/i;
const REQUEST_LEAD = /^(?:please\s+)?(?:can|could|would|will) you\b/i;
const QUESTION_WORD = /^(?:what|why|how|when|where|who|whom|whose|which|is|are|was|were|does|do|did|has|have|had|should|shall|isn't|aren't|doesn't|don't|didn't)\b/i;

const sentences = text => String(text || "").split(/(?<=[.!?])\s+|\n+/).map(part => part.trim()).filter(Boolean);
const clauses = sentence => sentence.split(/[,;:]\s*|\s+(?:and|then|and then)\s+/i).map(part => part.trim()).filter(Boolean);

/** A question about something: it opens with a question word, or ends with "?" without "can you", or its last clause asks why/what/how. */
function asks(sentence) {
  if (QUESTION_WORD.test(sentence)) return true;
  if (/\?\s*$/.test(sentence) && !REQUEST_LEAD.test(sentence)) return true;
  return /^(?:why|what|how)\b/i.test(clauses(sentence).at(-1) || "");
}

// An explicit request for a reply in chat needs no writable workspace.
// Keep the original question for a mixed request or a named destination.
// This never changes permissions. The same check is used on both send paths.
const FILE_ACTION = /\b(?:save|export|overwrite|commit|push|publish|upload|install|deploy|download|delete|append|write to|on disk|folder|directory|workspace|repo|repository|project|enregistre|sauvegarde|[ée]crase|exporte|dossier|disque)\b|\b[\w-]+\.[\w]{1,10}\b/i;
// "Make a shopping list. Give exactly four lines." asks for text. Ignore
// just the list clause, and still check every other clause for a file action.
const TEXT_LIST = /^(?:make|write|create|generate)\s+(?:(?:me|us)\s+)?(?:a|an|the)\s+(?:[a-z-]+\s+){0,3}list\b/i;
const LINE_REPLY = /(?:^|[.!?;,]\s+)(?:please\s+)?(?:answer|give|provide|return|reply|output)(?:\s+(?:in|with))?\s+(?:exactly|only|just)\s+(?:[1-9]\d?|one|two|three|four|five|six|seven|eight|nine|ten)\s+lines?(?=\s*[.!?,;]|$)/i;
// Keep requests that name an application or destination on the usual path.
const POSSIBLE_TARGET = /\b(?:in|on|at|using|via|into|to|within|inside)\s+(?!(?:exactly|only|just)\b|(?:increasing|decreasing|ascending|descending|alphabetical|reverse)\s+order\b)/i;
const LIST_DESTINATION = /[\\/`<>\r\n]|\b(?:files?|code|documents?|database|sheet|spreadsheet|workbook|scripts?|app|disk|desktop|drive|textedit|notes|pdf|json|csv|xlsx|html|markdown|patch|edit|change|update|rewrite|replace|move|copy|store|print|email|send|post|sync|schedule)\b/i;
const EDIT_PAIR = /^(?:replace|change|remplace|substitue)\s+(["'\x60])([^\r\n]{1,96}?)\1\s+(?:with|to|by|par|en|->|→)\s+\1([^\r\n]{1,96}?)\1(?=$|[\s,.;:])/i;
const GIVE_BACK = /\b(?:return|reply with|send back|renvoie|retourne)\s+(?:(?:only|the|full|complete|edited|revised|updated|modified|just|uniquement|le|la)\s+){0,6}(?:text|texte|code|passage|paragraph|file|fichier|snippet)\b/i;
function chatReply(text) {
  const split = text.search(/\r?\n[ \t]*\r?\n/);
  const intro = (split < 0 ? text : text.slice(0, split)).trim().replace(LEAD, "");
  if (intro.length > 1024 || OUTPUT.test(intro) || FILE_ACTION.test(intro)) return false;
  if (split < 0) {
    return /^(?:write|design|describe|draft)\b/i.test(intro) &&
      /\b\d+\s+words?\b/i.test(intro) && /\b(?:in (?:the )?chat|no tools|without (?:any )?tools|answer directly)\b/i.test(intro) &&
      !/\b(?:script|readme|files?|patch|edit|create|build|fix|modify|update|refactor|move|rename)\b/i.test(intro);
  }
  const pair = EDIT_PAIR.exec(intro);
  if (!pair || pair[2] === pair[3] || !GIVE_BACK.test(intro) || !text.includes(pair[2], split)) return false;
  // A separate instruction after the paste can still request a disk edit.
  const tail = text.slice(split).trim().split(/\r?\n[ \t]*\r?\n/).at(-1);
  return !/^(?:and |then |also |please |finally |now )*(?:save|export|overwrite|commit|write to|enregistre|sauvegarde)\b/i.test(tail);
}

/** True when the message asks the agent to create, save, edit or export something, so it has to write to disk. */
export function needsWrites(text) {
  if (typeof text === "string" && chatReply(text)) return false;
  const listReply = typeof text === "string" && text.length <= 1024 && LINE_REPLY.test(text)
    && !OUTPUT.test(text) && !FILE_ACTION.test(text) && !LIST_DESTINATION.test(text) && !POSSIBLE_TARGET.test(text);
  return sentences(text).some(sentence => {
    if (asks(sentence)) return false;
    return clauses(sentence).some(clause => {
      const ask = clause.replace(LEAD, "");
      if (REPORT.test(ask)) return false;
      if (listReply && TEXT_LIST.test(ask)) return false;
      return OUTPUT.test(ask) || (VERBS.test(ask) && !AS_NOUN.test(ask) && !NOUN_SUBJECT.test(ask) && !PROSE.test(ask)) || MAKE_THING.test(ask);
    });
  });
}

// "Give me an image of a fox": a picture to be made, which Neyvia's picture tools only do with Full access.
const PICTURE_ASK = /\b(?:give me|make|draw|generate|create|paint|design|i (?:want|need)|i'd like)\b[^.!?\n]{0,40}?\b(?:image|picture|photo|illustration|drawing|logo|icon|poster|banner|wallpaper)\b/i;
export const asksPicture = text => PICTURE_ASK.test(String(text || "")) && !/\b(?:docker|disk|vm|container) image\b/i.test(String(text || ""));

/** The access a chat runs with: its pick, else the mode the app marks default, else the first mode it lists. */
export function effectiveAccess(permission, modes = []) {
  return permission || modes.find(mode => mode?.default)?.id || modes[0]?.id || "";
}

const isPlan = mode => String(mode || "").split(":").pop() === "plan";
/** What changes in a chat's choices when the person said yes to its plan: Plan was for that one, and left in the box it would
 *  make the next message only plan again. Once for each run, so Plan chosen after that yes stays. Null when nothing changes. */
export function afterPlan(choice, run) {
  if (!run?.planApproved || !run.runId || choice?.planLeft === run.runId) return null;
  return { planLeft: run.runId, ...(isPlan(choice?.permission) ? { permission: null } : {}) };
}

/** The mode a chat keeps on running with when nobody picked one here: its last run's, by its own name or by what it allows
 *  (an app calls full access "full", its run "full-access"). Null when the run was kept to a few tools: that says nothing
 *  about the chat. To show and to ask with, never to save or send as a choice. */
export function keptMode(run, modes = []) {
  const mode = run?.accessFrom === "danger" ? run.chatAccess : run?.permissionMode || run?.effectiveMode;
  if (!pickedMode(mode) || run.toolScope) return null;
  // Begun in Plan, and the person said yes to the plan: the PC goes on asking first (runs.py mode_kept).
  if (run.planApproved && isPlan(mode)) return (modes.find(row => row?.id === "manual") || modes.find(row => row?.default && !isPlan(row.id)))?.id || null;
  const same = modes.filter(row => accessOf(row?.id) && accessOf(row.id) === accessOf(mode));
  return (modes.find(row => row?.id === mode) || same.find(row => row.default) || same[0])?.id || null;
}

/** What a new chat's choices become once it has its permanent id: model, effort, and an access that limits the agent.
 *  Full access is never carried over: the chat's last run says so itself. Without the limit, Danger mode would raise a
 *  chat started as Read only to full access with its second message. Null when there is nothing to keep. */
export function carriedChoice(saved) {
  const limit = ["read-only", "workspace"].includes(accessOf(saved?.permission)) ? { permission: saved.permission } : null;
  return saved?.model || saved?.effort || limit ? { model: saved.model ?? null, effort: saved.effort ?? null, ...limit } : null;
}

export const isReadOnly = access => /^read/i.test(String(access || ""));

/** The mode that lets the agent edit its folder: workspace first, never full access unless nothing else edits. */
export function editMode(modes = []) {
  const ids = modes.map(mode => mode?.id).filter(Boolean);
  return ids.find(id => /workspace|edit|write|auto/i.test(id)) || ids.find(id => !isReadOnly(id) && !/full|bypass|danger/i.test(id)) || null;
}

/** The agent said Read only stopped it from saving. */
export function blockedByReadOnly(text) {
  const words = String(text || "");
  return /read[- ]only/i.test(words) && /\b(block|blocked|can't|cannot|couldn't|not allowed|unable|no files were (?:written|saved))\b/i.test(words);
}

// "Shown" and "attached" claim the chat holds the thing. Bare "displayed" and "included" mostly describe its content
// ("the chart displayed revenue", "the PDF included a table"); with "above", "below" or "here" they point at it.
const SHOWN = /\b(?:png|jpe?g|image|picture|photo|poster|screenshot|preview|file|pdf|svg|chart|render(?:ing)?)\b[^.\n]{0,40}\b(?:shown|attached|embedded)\b(?:\s+(?:above|below|here))?|\b(?:shown|attached|embedded|displayed|included)\s+(?:above|below|here)\b|\bhere (?:is|'s) the (?:png|image|picture|poster|screenshot|file|pdf)\b/i;
// A claim about a picture needs a picture: a CSV attached earlier backs nothing about a screenshot.
const PICTURE = /\b(?:png|jpe?g|image|picture|photo|poster|screenshot|preview|svg|chart|render(?:ing)?)s?\b/i;
// What a person sends: a claim about their own screenshot or photo is backed by their picture.
const SENT = /\b(?:screenshot|photo|picture|image)s?\b/i;

/** The message says an image or file is shown or attached in the chat. */
export const claimsShown = text => SHOWN.test(String(text || ""));

const carried = item => [...(item?.data?.attachments || []), ...(item?.data?.images || []), ...(item?.data?.files || []),
  ...(item?.data?.image ? [item.data.image] : []), ...(item?.data?.artifact ? [item.data.artifact] : [])];
const pictureOf = (thing, listedAsImage) => listedAsImage || (typeof thing === "string" ? /^data:image\/|\.(?:png|jpe?g|gif|webp|svg|bmp)(?:[?#]|$)/i.test(thing)
  : /image/i.test(`${thing?.kind || ""} ${thing?.type || ""} ${thing?.mime || ""} ${thing?.mimeType || ""}`) || pictureOf(String(thing?.name || thing?.path || thing?.url || "")));

// A named file ("report.pdf") in a claim is backed only by an attachment of that name.
const FILE_NAMED = /\b[\w-]+\.(?:pdf|docx?|xlsx|pptx|csv|zip|md|txt|json|html|mp4|mov|wav|mp3)\b/gi;
// A Markdown table ends the text: its last lines start with "|", and one of them is the --- separator. Read line by
// line from the end, so a long run of pipes costs one pass.
const endsWithTable = text => {
  const lines = text.split("\n");
  let rows = 0, separator = false;
  for (let index = lines.length - 1; index >= 0 && /^\s*\|/.test(lines[index]); index -= 1) {
    rows += 1;
    separator ||= /^\s*\|?\s*:?-{3,}/.test(lines[index]);
  }
  return rows >= 2 && separator;
};
// Something the message carries itself, where the claim points: a fenced code block or a Markdown table right after
// "below" (or a colon), or right before "above". Only a claim that says the thing is attached ("report.pdf is
// attached below", "see the attached") is about a file, whatever block sits next to it; "the file", "tsconfig.json" or
// "out.txt" elsewhere in the message don't make "the diff is shown below" a file claim.
const besideBlock = text => {
  const claim = SHOWN.exec(text);
  if (!claim) return false;
  const opens = Math.max(text.lastIndexOf("\n", claim.index), ...[". ", "! ", "? "].map(stop => text.lastIndexOf(stop, claim.index)));
  if (/\battached\b/i.test(claim[0]) || /\bsee the attached\b/i.test(text.slice(opens + 1, claim.index + claim[0].length))) return false;
  if (/\babove\b/i.test(claim[0])) {
    const before = text.slice(0, text.lastIndexOf("\n", claim.index) + 1).trimEnd();
    return /```$/.test(before) || endsWithTable(before);
  }
  const rest = text.slice(claim.index + claim[0].length).replace(/^[^\n]*?(?:[.:]\s*|\n)/, "").trimStart();
  return /^(?:```|\|.*\|\s*\n\s*\|?\s*:?-{3,})/.test(rest);
};
const nameOf = thing => String(typeof thing === "string" ? thing : thing?.name || thing?.path || thing?.url || "").split(/[\\/?#]/).filter(Boolean).at(-1)?.toLowerCase() || "";

/** Ids of agent messages that say an image or file is shown when nothing of that kind arrived in the chat before them. */
export function hollowClaims(items = [], { assets = 0 } = {}) {
  const flagged = new Set();
  if (assets > 0) return flagged;
  let file = false, picture = false, sentPicture = false;
  const names = new Set();
  for (const item of items) {
    const things = carried(item), mine = item?.kind === "user";
    const pictures = things.some(thing => pictureOf(thing, (item?.data?.images || []).includes(thing) || thing === item?.data?.image));
    if (mine) sentPicture ||= pictures;
    else { file ||= things.length > 0; picture ||= pictures; for (const thing of things) names.add(nameOf(thing)); }
    const text = item?.data?.text;
    if (item?.kind !== "assistant" || item.streaming || !claimsShown(text)) continue;
    if (besideBlock(text) && !PICTURE.test(text)) continue; // "the config, included below" with the block right there
    // A named file ("report.pdf") is backed only by a file of that name the agent attached.
    const named = [...String(text).matchAll(FILE_NAMED)].map(match => match[0].toLowerCase());
    const backed = PICTURE.test(text) ? picture || (sentPicture && SENT.test(text))
      : named.length ? named.some(name => names.has(name)) : file || picture;
    if (!backed) flagged.add(item.id);
  }
  return flagged;
}
