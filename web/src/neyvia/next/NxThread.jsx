import { DisclosureIcon, DisclosureSummary } from "./NxDisclosure.jsx";
import { ErrorNotice, ErrorRaw, ChatError } from "./NxErrorNotice.jsx";
import { NxAnswerReceipts, placeReceipts } from "./NxAnswerReceipts.jsx";
import { NxTimers } from "./NxTimers.jsx";
import { undouble } from "./nxCommandText.js";
import { NxAnsweredRequest } from "./NxAnsweredRequest.jsx";
import { overviewActivity } from './nxOverviewPresentation.js';
import { useWorkStatus } from './NxWorkStatus.jsx';
import { holdInView, useStickToBottom } from './nxThreadScroll.js';
import { useSearchJump } from './NxSearchJump.jsx';
import { matchingBlock } from './nxMessageSearch.js';
import { createContext, memo, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ArrowDown, Bot, FileDiff, FilePen, FileText, Globe, Layers, Maximize2, MessageSquare, Plug, RotateCcw, Search, SquareTerminal, Star, TriangleAlert, Wrench, X } from "lucide-react";

import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { SentWords } from "./NxMessageParts.jsx";
import { SecondLookNote } from "../secondlook/SecondLook.jsx";
import NxProgramRun, { programRun } from "./NxProgramRun.jsx";
import NxChatWork, { chatWork } from "./NxChatWork.jsx";
import { ActivityTime, Reasoning, ReasoningGroup } from "./NxThreadReasoning.jsx";
import { activityLabel, displayData, isPlanTool, planChange, stopGateLine, toolSummary, settleToolActivity } from "./nxThreadActivityModel.js";
import { groupItems } from "./nxThreadGroups.js";
import { useLastFirst } from "./nxLastFirst.js";
import { NxKnownUntil } from "./NxKnownUntil.jsx";
import { turnSummaries } from './nxTurnSummary.js';
import { answerToCopy, messageKind } from './nxTurnMessages.js';
import { NxTurnSummary, TurnClock } from './NxTurnSummary.jsx';
import { NxJudge, useJudgeCitation } from "./NxJudge.jsx";
import { NxThreadMoreActivity } from "./NxThreadMoreActivity.jsx";
import { placeJudgements } from "./nxJudgeModel.js";
import NxOptionsCard from "./NxOptionsCard.jsx";
import { NxNeedsChips } from "./NxNeedsChips.jsx";
import { NxGrowingTree } from "./NxGrowingTree.jsx";
import { Attachments, StepPictures } from "./NxMedia.jsx";
import { Button, Icon, Spinner, local, useTick } from "./nxPrimitives.jsx";
import { CompactionMark } from "./NxCompaction.jsx";
import { startLine } from "./nxStartModel.js";
import { followThread, holdThread, isFixtureId, isRunActive, isWorkingElsewhere, needsTranscriptFollow, loadEarlier, loadPreviousSent, markSeen, retryThread, retryChatTurn, useNx } from "./nxStore.js";
import { os, useOs } from "./nxOsStore.js";
import { morph } from "./nxMorph.js";
import { DiffRows, flatten } from "./NxWorkspaceDiff.jsx";
import { hollowClaims } from "./nxAccessModel.js";
import { splitContext } from "./nxContextBlock.js";
import { Fold } from "./NxPage.jsx";
import { PendingCard } from "./NxPendingCard.jsx";
// The sidebar, Home and the question pane show the same card; they take it from here.
export { PendingCard };
import "./nxAccess.css";
import "./nxChatPanel.css";
import { NxChecklistCard, NxPlanSteps } from "./NxChecklist.jsx";
import { NxMemoryHandover } from "./NxMemoryHandover.jsx";
import { NxSuggestionCards, suggestionCalls } from "./NxSuggestion.jsx";
import { NxDesignTasteCards } from "./NxDesignTaste.jsx";
import { NxNightCards, NxNightThreadCards } from "./NxNightCards.jsx";
import { NxRsiHistory } from "./NxRsiHistory.jsx";
import { NxSubAgents } from "./NxSubAgents.jsx";
import { RunAssets } from "./NxRunDeck.jsx";
import { StoryCard } from "./NxStory.jsx";
import { MainChatDays } from "./NxMainChat.jsx";
import { NxLandingClips } from "./NxLandingClips.jsx";
import { MessageMeta, NewSince, useCatchUpSeen } from "./NxCatchUp.jsx";
import { messageAuthor } from "./nxCatchUpModel.js";
import { plainWords } from "./nxRunViewModel.js";
import { useRunView } from "./nxRunViewApi.js";
import { assetsByItem, layaUse } from "./nxRunViewModel.js";
import { lazyScreen } from "./nxLazyScreen.jsx";
import { NxChatTeams, NxTeamCard } from "./NxTeamCard.jsx";
import { parsePatch } from "./nxWorkspaceModel.js";
import "./nxWorkspace.css";
import { callNx } from "./nxApi.js";
import { connectionSnapshot, subscribeConnection } from "./nxServiceFetch.js";
import { LIVE_TOOL, capacityWait, isCapacityContinue, isTurnLoopSendBack, isRoutedStep, openPending, runFailureInThread, stopLine } from "./nxTurnControl.js";
import { isLongMessage, retryText, sentParts, sentText, withHeldCorrections } from "./nxSentMessages.js";
import { putInComposer } from "./nxComposerDrafts.js";
import { isNeedsCall } from "./nxNeedsModel.js";
import { CopyButton as DetailCopyButton, useCalmLoading } from "./details/nxDetails.jsx";
import { Empty } from "./NxPage.jsx";
import { diffText, keptToItself, stripAnsi, toolDetails, toolFailed, toolMetadata, toolSucceeded, visibleTranscriptItems } from "./nxTransparencyModel.js";
import { useChatOutputs } from "./nxChatCardsApi.js";
import { needsConnecting, noticeWords } from "./nxErrorModel.js";
const NO_CLAIMS = new Set();
const NxOrchestraConfirm = lazyScreen(() => import("./NxOrchestraConfirm.jsx"), "NxOrchestraConfirm");

const TOOL_ICONS = {
  command: SquareTerminal, edit: FilePen, read: FileText, search: Search, web: Globe, mcp: Plug, agent: Bot, other: Wrench,
};
/** A tool card grows into its full pane on the stage (nxMorph): an edit into its diff, a read into the file. */
function openInPane(event, kind, target) {
  const card = event.currentTarget.closest(".nx-tool, .nx-diff-card, .nx-thread-diff");
  morph(() => os.showPane(kind, target), ".nx-main .nx-work-app", { from: card });
}

const PANE_FOR = { edit: ["diff", "Show the change"], read: ["file", "Open the file"] };
// 11 Dec: a chat without a project runs in Neyvia's own folder for it (…\.neyvia\chats\<id>). Approval cards and tool
// rows printed that whole path, user name included, on every card; the header already says it in words.
const PRIVATE_CHAT_FOLDER = /[\\/]\.neyvia[\\/]chats[\\/][a-f0-9]{24}[\\/]?$/i;
const folderWords = cwd => PRIVATE_CHAT_FOLDER.test(String(cwd || "")) ? "this chat's private folder" : cwd;
const FIELD_WORDS = { input: "Input", args: "Arguments", command: "Command", output: "Output", result: "Result" };

function useExpanded(sessionId, level) {
  const key = `expand.${sessionId}.${level}`;
  const [open, setOpen] = useState(() => new Set(local.get(key, [])));
  useEffect(() => setOpen(new Set(local.get(key, []))), [key]);
  const toggle = useCallback(id => {
    setOpen(current => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id); else next.add(id);
      local.set(key, next.size ? [...next].slice(-200) : null);
      return next;
    });
  }, [key]);
  const reveal = useCallback(ids => setOpen(current => ids.every(id => current.has(id)) ? current : new Set([...current, ...ids])), []);
  return [open, toggle, reveal];
}

// Copy shows a drawn check when it worked and says so when the clipboard refused (details library).
function CopyButton({ text, label = "Copy" }) {
  return <DetailCopyButton text={text} label={label} className="nx-copy" />;
}

// The chat's folder, so a command's paths can read relative to it.
const ThreadFolder = createContext("");

const ToolRow = memo(function ToolRow({ item, open, onToggle, sessionId }) {
  const cwd = useContext(ThreadFolder);
  const [fullOutput, setFullOutput] = useState(null);
  const [outputError, setOutputError] = useState("");
  useEffect(() => {
    // Neyvia's own chats keep only the shortened output, so asking for more is a refusal every time.
    if (!open || item.data?.status === "running" || !item.data?.outputTruncated || fullOutput || !sessionId || sessionId.startsWith("external:neyvia:")) return;
    let active = true;
    callNx("connected_session_tool_output_command", { id: sessionId, itemId: item.id })
      .then(result => { if (active) { setFullOutput(result); setOutputError(""); } })
      .catch(error => { if (active && error?.code !== "not_supported") setOutputError(error.message || "Full output could not be loaded."); });
    return () => { active = false; };
  }, [open, item.id, item.data?.status, item.data?.outputTruncated, sessionId, fullOutput]);
  const data = displayData(fullOutput ? { ...item.data, output: fullOutput.output, outputTruncated: fullOutput.truncated } : item.data || {});
  const work = chatWork(data);
  if (work) return <NxChatWork item={item} data={data} open={open} onToggle={onToggle} work={work} />;
  const program = programRun(data);
  if (program) return <NxProgramRun item={item} data={data} open={open} onToggle={onToggle} run={program} />;
  const running = data.status === "running";
  const failed = toolFailed(data);
  const fields = open ? toolDetails(data).filter(field => !(data.resultAvailability === "not_reported" && field.label === "Output" && field.text === "(empty output)")).map(field => field.label === "Output" ? { ...field, text: stripAnsi(field.text) } : field) : [];
  const metadata = toolMetadata(data);
  // A checklist call reads as the steps it set; its recorded call stays one click further (raw JSON before, 1 Nov).
  const change = !running && !failed && isPlanTool(data) ? planChange(data) : null;
  // Which recorded fields the app shortened, in words (not the field ids).
  const cut = Object.entries(FIELD_WORDS).filter(([field]) => data[field + "Truncated"]).map(([, word]) => word);
  // A refused edit still has input, but it does not have a change to display.
  const confirmedEdit = data.category === "edit" && toolSucceeded(data);
  const rows = open && confirmedEdit ? editRows(data) : null;
  const pane = !running && (data.category !== "edit" || confirmedEdit) && typeof data.files?.[0] === "string" && data.files[0] ? PANE_FOR[data.category] : null;
  // A finished command whose output the app never reported says so, rather than showing nothing.
  const outputMissing = !running && data.category === "command" && data.output == null && data.result == null;
  const hasBody = Boolean(fields.length || ['input', 'args', 'command', 'output', 'result'].some(field => data[field] != null)
    || data.attachments?.length || metadata || pane || data.inputTruncated || data.outputTruncated || outputMissing);
  // A step that used LAYA (the screen and vision layer) is marked, and glows while it runs.
  const laya = layaUse(data);
  return (
    <div className={`nx-tool${failed ? " is-error" : ""}${running ? " is-running" : ""}${laya ? " is-laya" : ""}`} data-item-id={item.id}>
      <button type="button" className="nx-tool-head" aria-expanded={hasBody ? open : undefined} disabled={!hasBody}
        onClick={() => hasBody && onToggle(item.id)}>
        <Icon as={TOOL_ICONS[data.category] || Wrench} size={14} className="nx-tool-icon" />
        {laya ? <span className="nx-laya-badge" title="This step used LAYA, Neyvia's screen and vision layer">LAYA</span> : null}
        <span className="nx-tool-title" title={data.category === "command" && data.command ? undouble(String(data.command)) : undefined}>{activityLabel(data, data.cwd || cwd)}</span>
        <span className="nx-tool-state">
          <ActivityTime item={item} active={running} />
          {data.resultAvailability === "not_reported" ? <span className="nx-exit" title="The app ran this step but did not send back what came of it">No result came back</span> : running ? null : failed ? <span className="nx-exit">{data.exitCode != null && Number(data.exitCode) !== 0 ? `Exit ${data.exitCode}` : "Failed"}</span> : null}
          {hasBody ? <DisclosureIcon open={hasBody ? open : undefined} /> : null}
        </span>
      </button>
      {/* A running command shows its last lines under the row, as Codex and Claude Code do; the full output opens below. */}
      {running && !open && data.category === "command" && typeof data.output === "string" && data.output.trim() ? (
        <pre className="nx-tool-tail" aria-label="Latest output">{stripAnsi(data.output).trimEnd().split("\n").slice(-3).join("\n")}</pre>
      ) : null}
      {open && hasBody && change ? (
        <div className="nx-tool-body is-plan">
          <NxPlanSteps change={change} />
          <details className="nx-tool-raw">
            <DisclosureSummary>What the agent sent</DisclosureSummary>
            {fields.map(field => <div className="nx-tool-detail" key={field.label}>
              <span className="nx-detail-label">{field.label}</span>
              <div className="nx-pre-wrap">
                <pre tabIndex={0} aria-label={`${field.label} from ${data.name || "tool"}`} className="nx-pre is-input">{field.text}</pre>
                <CopyButton text={field.text} label={`Copy ${field.label.toLowerCase()}`} />
              </div>
            </div>)}
          </details>
        </div>
      ) : open && hasBody ? (
        <div className="nx-tool-body">
          {rows ? <InlineDiff rows={rows} label={`Change to ${activityLabel(data, data.cwd || cwd)}`} /> : null}
          {(rows ? fields.filter(field => !["Input", "Arguments"].includes(field.label) && !(field.label === "Output" && field.text === "(empty output)")) : fields).map(field => field.label === "Output" && field.text === "(empty output)" ? (
            <p className="nx-tool-meta" key={field.label}>{running ? "No output yet." : data.category === "command" ? "The command printed nothing." : "No output."}</p>
          ) : <div className="nx-tool-detail" key={field.label}>
            <span className="nx-detail-label">{field.label}</span>
            <div className="nx-pre-wrap">
              <pre tabIndex={0} aria-label={`${field.label} from ${data.name || "tool"}`} className={`nx-pre${field.label === "Output" && failed ? " is-error" : " is-input"}`}>{field.text}</pre>
              <CopyButton text={field.text} label={`Copy ${field.label.toLowerCase()}`} />
            </div>
          </div>)}
          {data.resultAvailability === "not_reported" ? <p className="nx-notice">The chat turn ended without a result for this step. Its output, exit code and duration were not confirmed.</p> : null}
          {outputMissing ? <p className="nx-tool-meta">The app didn't report this command's output.</p> : null}
          {metadata ? <p className="nx-tool-meta">{metadata}</p> : null}
          {outputError ? <p className="nx-notice is-error" role="alert">{(<ErrorNotice error={outputError} />)}</p> : null}
          {cut.length ? <p className="nx-notice">{`${cut.join(", ")}: only part was kept by the app.`}</p> : null}
          <Attachments items={data.attachments} sessionId={sessionId} />
          {data.cwd ? <p className="nx-tool-cwd" title={data.cwd}>{folderWords(data.cwd)}</p> : null}
          {pane ? (
            <button type="button" className="nx-tool-open" onClick={event => openInPane(event, pane[0], data.files[0])}>
              <Icon as={Maximize2} size={12} />{pane[1]}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
});

// Steps between two messages (commands, tool groups, thoughts): drawn as one tight column, not message-spaced rows.
const ACTIVITY_BLOCKS = new Set(["tools", "reasoning", "reasoning-group"]);

/** The steps between two messages as one line. `now` is what the chat is doing this moment (only on its last line,
 *  while it works, since `since`); finished, the line says what was done. The steps themselves open below it. */
function ToolGroup({ items, expanded, onToggle, groupKey, sessionId, level, liveId, appName, now = "", since }) {
  const cwd = useContext(ThreadFolder);
  const steps = items.filter(item => item.kind !== "reasoning" && !isNeedsCall(item));
  const running = steps.findLast(item => item.data?.status === "running");
  const failures = items.filter(item => item.kind === "tool" && toolFailed(item.data)).length;
  const single = items.length === 1 && !now;
  if (!now && items.every(keptToItself)) return null;
  // Folded stays folded: a failure is counted on the line, one click from its output.
  const open = expanded.has(groupKey) || single;
  const laya = items.some(item => item.kind === "tool" && layaUse(item.data));
  const layaLive = running && layaUse(running.data);
  const one = steps.length === 1 && steps[0].kind === "tool" ? steps[0] : null;
  return (
    <div className={`nx-toolgroup${open ? " is-open" : ""}${laya ? " has-laya" : ""}${layaLive ? " is-laya-live" : ""}${now ? " is-now" : ""}`}>
      {!single ? (
        <button type="button" className="nx-toolgroup-head" aria-expanded={open} onClick={() => onToggle(groupKey)}>
          {/* Same shape as a single step and a thought: icon, words, then time and chevron on the right. */}
          {now ? <NxGrowingTree size={22} /> : <Icon as={one ? TOOL_ICONS[displayData(one.data || {}).category] || Wrench : Layers} size={14} className="nx-tool-icon" />}
          {laya ? <span className="nx-laya-badge" title="Steps here used LAYA, Neyvia's screen and vision layer">LAYA</span> : null}
          <span className="nx-toolgroup-title" role={now ? "status" : undefined}>{now || (one || running ? activityLabel(displayData((running || one).data || {}), cwd) : toolSummary(items))}</span>
          {now && steps.length > 1 ? <span className="nx-toolgroup-count">{steps.length} steps</span> : null}
          {failures && !now && steps.length > 1 ? <span className="nx-toolgroup-count">{failures} failed</span> : null}
          {now ? <TurnClock turn={{ startedAt: since }} /> : running ? <ActivityTime item={running} active /> : null}
          <DisclosureIcon open={open} />
        </button>
      ) : null}
      {open ? (
        <div className="nx-toolgroup-body">
          {items.map(item => isNeedsCall(item) ? <NxNeedsChips key={item.id} item={item} sessionId={sessionId} /> : item.kind === "tool"
            ? <ToolRow key={item.id} item={item} open={expanded.has(`activity.${item.id}`)} onToggle={() => onToggle(`activity.${item.id}`)} sessionId={sessionId} />
            : <Block key={item.id} inSteps block={{ type: item.kind, key: item.id, item }} expanded={expanded} onToggle={onToggle} appName={appName} sessionId={sessionId} liveId={liveId} level={level} />)}
        </div>
      ) : null}
      {/* An opened step shows its own pictures; the ones still folded stay in sight here. */}
      <StepPictures items={items.filter(item => item.kind === "tool" && !(open && expanded.has(`activity.${item.id}`)))} sessionId={sessionId} />
    </div>
  );
}

// A unified patch reads as the coloured lines Codex and Claude Code show inline (12 Nov: it was one-colour text).
function patchRows(patch) {
  if (!patch || !patch.includes("@@")) return null;
  try { const parsed = parsePatch(patch); return parsed.files.length ? flatten(parsed) : null; } catch { return null; }
}

// An edit call's own old and new text (Claude Code Edit, Codex apply_patch replacements, Neyvia workspace.edit) as
// removed and added lines, so an expanded edit row shows the change rather than its JSON arguments.
function editRows(data) {
  let input = data.input ?? data.args;
  if (typeof input === "string") { try { input = JSON.parse(input); } catch { input = null; } }
  if (!input || typeof input !== "object") return null;
  if (typeof input.patch === "string" || typeof input.diff === "string") return patchRows(input.patch || input.diff);
  const before = [input.old_string, input.oldString, input.old_str, input.search].find(value => typeof value === "string");
  const after = [input.new_string, input.newString, input.new_str, input.replace].find(value => typeof value === "string");
  if (before == null || after == null) return null;
  const lines = (text, t) => (text === "" ? [] : text.replace(/\n$/, "").split("\n")).map((line, index) => ({ kind: "line", key: `${t}${index}`, line: { t, o: null, n: null, text: line } }));
  const rows = [...lines(before, "del"), ...lines(after, "add")];
  return rows.length && rows.length <= 400 ? rows : null;
}

function InlineDiff({ rows, label }) {
  // An edit's own old/new text has no line numbers: drop the empty number columns, keep the +/− signs.
  const bare = rows.every(row => row.kind !== "line" || (row.line.o == null && row.line.n == null));
  return <div className={`nx-diff nx-scroll nx-inline-diff${bare ? " is-bare" : ""}`} role="region" aria-label={label} tabIndex={0}><div className="nx-diff-body"><DiffRows rows={rows} /></div></div>;
}

function Diff({ item, open, onToggle }) {
  const data = item.data || {};
  const files = data.files || [];
  const patch = diffText(data);
  return <section className="nx-thread-diff" data-item-id={item.id} aria-label="File changes">
    <button type="button" className="nx-diff-card" aria-expanded={open} onClick={() => onToggle(item.id)}>
      <Icon as={FileDiff} size={14} />
      <span>{files.length} file{files.length === 1 ? "" : "s"} changed</span>
      <span className="nx-diff-stat"><b className="is-add">+{files.reduce((sum, file) => sum + (file.additions || 0), 0)}</b> <b className="is-del">−{files.reduce((sum, file) => sum + (file.deletions || 0), 0)}</b></span>
      <DisclosureIcon open={open} />
    </button>
    {open ? <div className="nx-tool-body">
      {data.scope === "replacement" ? <p className="nx-notice">Changed text from the edit arguments.</p> : data.scope === "new-content" ? <p className="nx-notice">New file content; the previous content wasn’t supplied.</p> : null}
      {files.map((file, index) => <p className="nx-tool-cwd" key={file.path || index}>{typeof file === "string" ? file : file.path || file.name}</p>)}
      {patch ? <div className="nx-pre-wrap">{patchRows(patch) ? <InlineDiff rows={patchRows(patch)} label="File diff" /> : <pre className="nx-pre is-input" tabIndex={0} aria-label="File diff">{patch}</pre>}<CopyButton text={patch} label="Copy diff" /></div> : <p className="nx-notice">The app didn’t share the change for this edit.</p>}
      {data.truncated ? <p className="nx-notice">Only part of the change was kept by the app.</p> : null}
      <button type="button" className="nx-tool-open" onClick={event => openInPane(event, "diff", "workspace")}><Icon as={Maximize2} size={12} />Open the changes</button>
    </div> : null}
  </section>;
}

/** Neyvia's stop gate sent the turn back to finish its list, or let it end unproven at the limit (N4). One quiet row;
 *  the hover says how many send-backs a turn gets. */
function StopGateRow({ gate, text }) {
  const line = stopGateLine(gate) || String(text || "");
  if (!line) return null;
  const limit = Number(gate.max) || 0;
  const title = limit ? `Neyvia sends a turn back at most ${limit} time${limit === 1 ? "" : "s"} while its list has open items${gate.attempt && !gate.unproven ? ` (this was ${gate.attempt} of ${limit})` : ""}.` : undefined;
  return <div className={`nx-notice nx-stop-gate is-${gate.unproven ? "warning" : "info"}`} role="status" data-stop-gate={gate.unproven ? "unproven" : "sent-back"} title={title}>
    <Icon as={gate.unproven ? TriangleAlert : RotateCcw} size={13} /><span>{line}</span>
  </div>;
}

// "Background command "Build it" completed (exit code 0)": the sentence an agent gets when its own command ends.
const COMMAND_ENDED = /^Background command "([^]+)" (completed|failed|was stopped|timed out)\b(?:[^]*?exit code (-?\d+))?[^]{0,4}$/;

function HelperReport({ data }) {
  const [open, setOpen] = useState(false);
  const report = String(data.report || "Report unavailable");
  const ended = report.length < 4000 && report.trim().match(COMMAND_ENDED);
  if (ended) {
    const word = ended[2] === "completed" && !Number(ended[3]) ? "Finished in the background" : ended[2] === "was stopped" ? "Stopped in the background" : ended[2] === "timed out" ? "Ran out of time in the background" : "Failed in the background";
    // A command the agent gave no name arrives as its own text: say in words that one ended; the command is one press away.
    const name = ended[1].replace(/&gt;/g, ">").replace(/&lt;/g, "<").replace(/&amp;/g, "&").replace(/\s+/g, " ");
    const command = /[\\/|&;<>=$]|\s--?\w/.test(name);
    const said = command ? `A command ${word[0].toLowerCase()}${word.slice(1)}` : `${word}: ${name}`;
    if (!command) return <div className="nx-notice nx-helper-report" title={ended[3] ? `Exit code ${ended[3]}` : undefined}><span className="nx-helper-report-heading is-one-line"><Icon as={SquareTerminal} size={13} /><span>{said}</span></span></div>;
    return <div className={`nx-notice nx-helper-report${open ? " is-open" : ""}`}>
      <button type="button" className="nx-helper-report-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="nx-helper-report-heading is-one-line"><Icon as={SquareTerminal} size={13} /><span>{said}</span><DisclosureIcon open={open} /></span>
      </button>
      {open ? <pre className="nx-pre nx-helper-report-body">{name}{ended[3] ? `\nExit code ${ended[3]}` : ""}</pre> : null}
    </div>;
  }
  // A helper without a name of its own arrives under a code; the code stays in the tooltip.
  const code = /^(?=.*\d)[a-z0-9]{8,12}$/.test(data.helper || "");
  // Closed, the report is one run of sentences: its marks and tables wait for the drawn report.
  const preview = plainWords(report.replace(/^\s*\|.*$/gm, "")).replace(/([^\s.,:;!?…])\s*\n\s*/g, "$1. ").replace(/\s+/g, " ") || "Open the report to read it.";
  const heading = data.helper === "Other chats" ? "Updates from your other chats" : code || !data.helper ? "A helper reported" : `${data.helper} reported`;
  return <div className={`nx-notice nx-helper-report is-${data.level || "info"}${open ? " is-open" : ""}`}>
    <button type="button" className="nx-helper-report-toggle" title={code ? data.helper : undefined} aria-expanded={open}
      aria-label={`${open ? "Collapse report · " : ""}${heading}`} onClick={() => setOpen(!open)}>
      <span className="nx-helper-report-heading"><Icon as={Bot} size={13} /><span>{heading}</span><DisclosureIcon open={open} /></span>
      {!open ? <span className="nx-helper-report-preview">{preview.slice(0, 180)}{preview.length > 180 ? "…" : ""}</span> : null}
    </button>
    {open ? <div className="nx-helper-report-body"><NeyviaMessageBody text={report} /></div> : null}
    {data.truncated ? <span>Only part of the report was kept.</span> : null}
  </div>;
}

function MoreActivity({ data, sessionId, appName, level }) {
  const [expanded, onToggle, reveal] = useExpanded(`activity.${sessionId}.${data.more.turnId}`, level);
  return <NxThreadMoreActivity data={data} sessionId={sessionId} appName={appName} level={level}
    expanded={expanded} onToggle={onToggle} reveal={reveal} Block={Block} />;
}

// Every message sent to the chat stays visible with its recorded sender: You, Overseer, Neyvia, or the agent's name.
// A sub-agent's brief and Neyvia's own notes (capacity continue, resume after an update) are labelled, never shown as Paul's.
function SentMessage({ item, sessionId, steered }) {
  const data = item.data || {};
  const [open, setOpen] = useState(false);
  const [restored, setRestored] = useState(null);
  const { title, lines } = splitContext(data.text);
  const said = useMemo(() => sentParts(data), [data]);
  const long = isLongMessage(said.text);
  const system = data.author === "neyvia" || isCapacityContinue(data);
  const shown = system ? { ...item, data: { ...data, author: "neyvia" } } : item;
  const other = system || ["overseer", "agent"].includes(data.author) || data.brief;
  return (
    <div role="article" aria-label={messageAuthor(shown)} data-item-id={item.id} data-sent-id={item.id} data-capacity-continue={isCapacityContinue(data) ? "true" : undefined}
      className={`nx-msg-user${other ? " is-overseer" : ""}${system ? " is-system-note" : ""}${item.optimistic ? " is-pending" : ""}${steered ? " is-steered" : ""}`}>
      {!data.notDelivered ? <MessageMeta item={shown} /> : null}
      {steered && !data.notDelivered ? <span className="nx-steer-tag">{data.steerDelivery === "queued"
        ? (item.optimistic ? "Queued for the next model step" : "Turn ended before this correction reached a model step")
        : item.optimistic && !(data.steerDelivery === "accepted" && data.deliveredAt) ? (data.queued ? "Queued: goes in after this step" : "Steering…") : data.deliveredAt
        ? `Delivered mid-turn at ${new Date(data.deliveredAt).toLocaleTimeString("en-GB", { hour: '2-digit', minute: '2-digit', second: '2-digit' })}` : "Sent mid-turn"}</span> : null}
      <div className="nx-bubble">
        {data.notDelivered ? <strong className="nx-held-label">{messageAuthor(shown)}</strong> : null}
        {said.text ? <div dir="auto" className={`nx-user-text${long && !open ? " is-folded" : ""}`}><SentWords text={said.text} /></div> : null}
        {said.comments?.map((row, index) => <div className="nx-sent-comment" dir="auto" key={row.id || index}>{row.quote ? <q>{row.quote}</q> : null}<p>{row.text}</p></div>)}
        {long ? <button className="nx-sent-expand" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>{open ? "Show less" : "Show all"}</button> : null}
        {lines.length ? <Fold className="nx-sent-context" label={`About ${title}`}>{lines.map((line, index) => <p key={index}>{line}</p>)}</Fold> : null}
        <Attachments items={data.attachments} sessionId={sessionId} />
        {said.files.length ? <div className="nx-attachments">{said.files.map((name, index) => <span className="nx-attach-file" key={`${name}:${index}`}><Icon as={FileText} size={14} />{name}</span>)}</div> : null}
        {data.notDelivered ? <div className="nx-held-review">
          {data.deliveryUnconfirmed ? <span>Check the chat before sending again.</span> : null}
          {data.missingImages > 0 ? <span>Reattach {data.missingImages === 1 ? "the picture" : "the pictures"} before sending.</span> : null}
          {said.files.length ? <span>Reattach files before sending.</span> : null}
          {said.text ? <button type="button" onClick={() => setRestored(putInComposer(local, sessionId,
            said.comments ? sentText(data) : said.text))}>Put in message box</button> : null}
          {restored !== null ? <span role="status">{restored ? "In the message box for review." : "Couldn't save the draft. Copy the message."}</span> : null}
        </div> : null}
        {data.text ? <DetailCopyButton text={sentText(data)} label="Copy message" /> : null}
      </div>
    </div>
  );
}

// "Go to my previous message" in the chat's menu: the nearest one above what is on screen, paging back through the real
// history only when none of the loaded messages is it.
function SentHistory({ sessionId, scroller, leaveBottom }) {
  const [state, setState] = useState({ busy: false, note: "" });
  useEffect(() => {
    let alive = true;
    // The heights above are guesses until drawn, so one scroll lands short: hold the message there while they settle.
    const show = element => { if (element) { leaveBottom(); holdInView(scroller.current, element); } };
    const find = async event => {
      if (event.detail?.sessionId !== sessionId) return;
      const top = scroller.current?.getBoundingClientRect().top ?? 0;
      const above = [...(scroller.current?.querySelectorAll("[data-sent-id]") || [])].findLast(element => element.getBoundingClientRect().top < top);
      if (above) { show(above); return; }
      setState({ busy: true, note: "" });
      try {
        const id = await loadPreviousSent(sessionId);
        if (!alive) return;
        setState({ busy: false, note: id ? "" : "There is no earlier message of yours in this chat." });
        if (id) requestAnimationFrame(() => { if (alive) show(scroller.current?.querySelector(`[data-sent-id="${CSS.escape(id)}"]`)); });
      } catch (error) { if (alive) setState({ busy: false, note: error.message }); }
    };
    window.addEventListener("nx:find-sent", find);
    return () => { alive = false; window.removeEventListener("nx:find-sent", find); };
  }, [sessionId, scroller, leaveBottom]);
  return state.busy ? <p className="nx-notice" role="status"><Spinner size={11} /> Looking for your message…</p>
    : state.note ? <p className="nx-notice" role="status">{state.note}</p> : null;
}

const Block = memo(function Block({ block, expanded, onToggle, appName, sessionId, liveId, level, hollow = null, now = "", since, finished = false, inSteps = false }) {
  // A proposed next step is its card right below; the step that made the card is not also listed.
  if (block.type === "tools" && !now && suggestionCalls(block).length === block.items.length) return null;
  if (block.type === "tools") return <ToolGroup now={now} since={since} items={block.items} expanded={expanded} onToggle={onToggle} groupKey={`g:quiet:${block.key}`} sessionId={sessionId} level={level} liveId={liveId} appName={appName} />;
  if (block.type === "needs") return <NxNeedsChips item={block.item} sessionId={sessionId} />;
  if (block.type === 'reasoning-group') return !inSteps && block.items.every(keptToItself) ? null : <ReasoningGroup items={block.items} open={expanded.has(`reasoning.${block.key}`)} onToggle={onToggle} groupKey={`reasoning.${block.key}`} liveId={liveId} appName={appName} />;
  const { item } = block;
  const data = item.data || {};
  const copyText = item.kind === "assistant" && !item.streaming && !finished ? answerToCopy(item) : "";
  // Sent into a running turn: flagged by the backend, or by its "<turnId>#steer-N" id.
  const steered = item.kind === "user" && (data.steered === true || /#steer-\d+$/.test(String(item.id || "")));
  switch (item.kind) {
    case "user":
      // Neyvia's one send-back when proof was missing: folded, with what it asked for, never shown as Paul's message.
      if (isTurnLoopSendBack(data)) return <details className="nx-sub-brief" data-turn-loop="sent-back"><DisclosureSummary>{"Neyvia sent this back once: " + (String(data.text).split("\n")[1] || "").replace(/^Neyvia's second check \([^)]*\) says the /, "").slice(0, 160)}</DisclosureSummary><div className="nx-reason-body"><NeyviaMessageBody text={String(data.text).split("\n").slice(1).join("\n")} /></div></details>;
      // Model routing handed the turn to its next step (repair, step-up, hand-back, final check): folded, never shown as Paul's message.
      if (isRoutedStep(data)) return <details className="nx-sub-brief" data-model-routing="step"><DisclosureSummary>{"Neyvia's next step: " + String(data.text).split(/\r?\n/)[0].replace(/^Neyvia:? ?/, "").slice(0, 140)}</DisclosureSummary><div className="nx-reason-body"><NeyviaMessageBody text={String(data.text)} /></div></details>;
      return <>
        <SentMessage item={item} sessionId={sessionId} steered={steered} />
        {!steered && !data.brief && data.author === "person" && data.turnReading
          ? <div className="nx-turn-reading" role="note" dir="auto"><strong>Neyvia</strong> {data.turnReading}</div>
          : null}
      </>;
    case "assistant":
      if (data.modelPolicy && String(item.id).startsWith("neyvia-model-policy:")) return data.modelAdvice ? <aside className="nx-model-policy" data-item-id={item.id} aria-label="Model advice"><details><DisclosureSummary>Model advice</DisclosureSummary><div className="nx-reason-body"><NeyviaMessageBody text={data.text} /></div></details></aside> : null;
      return (
        <div role="article" className={`nx-msg-assistant${messageKind(item) === "mid_report" ? " is-mid-report" : ""}`}
          data-item-id={item.id} data-message-kind={messageKind(item) || undefined}
          aria-label={`${appName || "Agent"} ${messageKind(item) === "mid_report" ? "progress update" : messageKind(item) === "final_answer" ? "final answer" : "message"}`}>
          <MessageMeta item={item} />
          {!item.streaming && data.usage?.sourceReply === true && messageKind(item) === "final_answer"
            ? <pre data-source-reply="" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", tabSize: 4, margin: 0 }}>{data.text}</pre>
            : !item.streaming && data.usage?.parallelDrafts?.delivered === true && messageKind(item) === "final_answer"
            ? <div data-parallel-drafts="" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", tabSize: 4 }}>{data.text}</div>
            : <NxOptionsCard data={data} streaming={Boolean(item.streaming)} revealKey={item.id} sessionId={sessionId} />}
          {!item.streaming ? <SecondLookNote receipt={data.secondLook} /> : null}
          <Attachments items={data.attachments} sessionId={sessionId} />
          {/* A turn that stopped early keeps the answer it already gave; this one line says why it stopped. */}
          {data.stopped?.text && !item.streaming ? <p className={`nx-notice nx-kept-stop is-${data.stopped.level || "warning"}`} role="status" data-kept-reply="stopped"><Icon as={TriangleAlert} size={13} />{data.stopped.text}</p> : null}
          {hollow?.has(item.id) ? (
            <p className="nx-hollow-claim" role="note" data-nx-hollow-claim=""><Icon as={TriangleAlert} size={13} />This says an image or file is shown, but none arrived in this chat.</p>
          ) : null}
          {copyText ? <DetailCopyButton text={copyText} label="Copy message" /> : null}
        </div>
      );
    case "reasoning": {
      if (!inSteps && keptToItself(item)) return null;
      // Thinking is collapsed at every detail level, including while streaming.
      // A separate key avoids treating old "collapse" preferences as new opens.
      const toggleId = `reasoning.${item.id}`;
      return <Reasoning item={item} open={expanded.has(toggleId)} onToggle={() => onToggle(toggleId)} live={item.id === liveId} appName={appName} />;
    }
    case "compaction":
      return <CompactionMark item={item} />;
    case "goal":
      return <div className="nx-goal-line" data-item-id={item.id}><Icon as={Star} size={13} /><span>{data.state === "cleared" ? "Goal cleared" : data.state === "achieved" ? "Goal achieved" : "Goal"}{data.text ? `: ${data.text}` : ""}</span></div>;
    case "diff":
      return <Diff item={item} open={expanded.has(`activity.${item.id}`)} onToggle={() => onToggle(`activity.${item.id}`)} />;
    case "approval":
    case "question":
      return data.decision || data.answers ? (
        <NxAnsweredRequest item={item} />
      ) : null;
    case "notice":
      if (data.helper) return <HelperReport data={data} />;
      // The person's remembered words this turn was given, or a line a finished turn just kept (said_memory.py).
      if (data.memoryHandover) return <NxMemoryHandover data={data.memoryHandover} />;
      if (data.stopGate) return <StopGateRow gate={data.stopGate} text={data.text} />;
      if (data.more?.turnId && sessionId) return <MoreActivity data={data} sessionId={sessionId} appName={appName} level={level} />;
      return data.level === "error" ? <ChatError error={data.text} /> : <div className={`nx-notice is-${data.level || "info"}`}>{data.text}</div>;
    default:
      return null;
  }
}, (before, after) => {
  if (['onToggle', 'appName', 'sessionId', 'level', 'now', 'since'].some(key => before[key] !== after[key])) return false;
  const a = before.block, b = after.block;
  if (a.type !== b.type || a.key !== b.key || a.item !== b.item) return false;
  if (a.items && (a.items.length !== b.items?.length || a.items.some((item, i) => item !== b.items[i]))) return false;
  const ids = [a.item?.id, ...(a.items || []).map(item => item.id)];
  if (ids.includes(before.liveId) !== ids.includes(after.liveId)) return false;
  if (before.expanded !== after.expanded) {
    const keys = [`g:quiet:${a.key}`, `reasoning.${a.key}`, ...ids.flatMap(id => [`activity.${id}`, `reasoning.${id}`])];
    if (keys.some(key => before.expanded.has(key) !== after.expanded.has(key))) return false;
  }
  return before.finished === after.finished && Boolean(before.hollow?.has(a.item?.id)) === Boolean(after.hollow?.has(b.item?.id));
});

/** Another thread's items with this chat's own rows (a sub-agent's thread inside its card). Nested sub-agents
 *  show as plain agent rows there; their own cards live in the chat that started them. */
export function ThreadItems({ items, scope, appName, live = false, sessionId = null, hit = null }) {
  const level = useOs(state => state.transparency);
  const [expanded, onToggle, reveal] = useExpanded(scope, level);
  const blocks = useMemo(() => groupItems(visibleTranscriptItems(items, level), level)
    .map(block => (block.type === "agents" ? { ...block, type: "tools" } : block.type === "orchestration" ? { ...block, type: "tools", items: [block.item] } : block)), [items, level]);
  const liveId = live ? items.at(-1)?.id : null;
  const match = matchingBlock(blocks, hit);
  useEffect(() => {
    if (match) reveal([`g:quiet:${match.key}`, `activity.${hit.id}`]);
  }, [match, hit, reveal]);
  return blocks.map(block => {
    const node = <Block key={block.key} block={block} expanded={expanded} onToggle={onToggle} appName={appName} sessionId={sessionId} liveId={liveId} level={level} />;
    return block === match ? <div key={block.key} className="nx-search-hit">{node}</div> : node;
  });
}

/** The model was at capacity: a live countdown to the retry on the same model, in place of the working line.
 *  Stop is the run strip's, above the composer, so the chat never shows two Stop buttons for one wait. */
function ChatStartFailure({ run, sessionId, canRetry, errorShown = false }) {
  const [retry, setRetry] = useState({ busy: false, error: "" });
  const again = async () => {
    setRetry({ busy: true, error: "" });
    try { await retryChatTurn(sessionId, run.runId); setRetry({ busy: false, error: "" }); }
    catch (error) { setRetry({ busy: false, error: error.message || "The chat could not restart." }); }
  };
  return <section className={errorShown ? "nx-chat-retry" : "nx-notice is-error nx-chat-start-failure"} role={errorShown ? undefined : "alert"} aria-label={errorShown ? "Retry failed turn" : "Chat could not start"}>
    {!errorShown ? <Icon as={TriangleAlert} size={16} /> : null}<div>
      {/* A model or an agent that was never connected: Try again cannot help until it is, so the way to connect it comes first. */}
      {!errorShown && needsConnecting(run.error) ? <ErrorNotice error={run.error} /> : !errorShown ? <><strong>{run.pendingSessionId === sessionId ? "This chat couldn't start" : "This turn couldn't finish"}</strong>
        {/* The run's reason is Neyvia's own sentence, shown as written. Read through the error classifier, Claude
            Code's footer "bypass permissions on" inside it made this read "Access is needed" (16 Nov). */}
        <p className="nx-chat-start-reason">{run.error || "The app stopped before it could answer."}</p></> : null}
      {canRetry ? <Button size="sm" variant="outline" icon={RotateCcw} disabled={retry.busy || isFixtureId(sessionId)} onClick={() => void again()}>{retry.busy ? "Trying again…" : "Try again"}</Button>
        : <p>Review your message and any attachments before sending again.</p>}
      {retry.error ? <p>{noticeWords(retry.error)}</p> : null}
    </div>
  </section>;
}

function CapacityWaitLine({ run }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const text = capacityWait(run, now);
  const model = run.waiting?.model || run.model;
  return (
    <div className="nx-working nx-capacity-wait" data-capacity-wait="true">
      <NxGrowingTree size={22} />
      <span className="nx-working-label">{text}{model ? ` · ${model}` : ""}</span>
    </div>
  );
}

/** `lead` is pinned above the first message (the chat's orchestration document). */
export function NxThread({ sessionId, appName, lead = null, searchItem = null, onSearchDone }) {
  const thread = useNx(state => state.threads[sessionId]);
  const run = useNx(state => state.runs[sessionId]);
  useEffect(() => holdThread(sessionId), [sessionId]);
  const level = useOs(state => state.transparency);
  const [expanded, onToggle, reveal] = useExpanded(sessionId, level);
  const [judgeTarget, setJudgeTarget] = useState(null);
  const session = useNx(state => state.sessions[sessionId]);
  const items = useMemo(() => withHeldCorrections(settleToolActivity(thread?.items || [], session, run), run), [thread?.items, session, run]);
  // The latest turn already ends on its kept answer plus a stop line (turn_items data.stopped): no second error box for the same stop.
  const keptStop = useMemo(() => Boolean(items.findLast((item) => item.kind === "user" || item.data?.stopped)?.data?.stopped), [items]);
  const unread = useCatchUpSeen(sessionId, items, thread?.status);
  // While the live countdown shows the wait, its notice would repeat it with a frozen number; it returns as
  // "Continued after…" once the wait ends.
  const waitingLive = run?.waiting?.reason === "capacity" && isRunActive(run);
  const visibleItems = useMemo(() => {
    const visible = visibleTranscriptItems(waitingLive ? items.filter(item => !(item.kind === "notice" && item.data?.retryKind === "capacity")) : items, level);
    if (!judgeTarget || visible.some(item => item.id === judgeTarget.itemId)) return visible;
    return items.filter(item => item.id === judgeTarget.itemId || visible.some(row => row.id === item.id));
  }, [items, level, waitingLive, judgeTarget]);
  const blocks = useMemo(() => groupItems(visibleItems, level, unread.id), [visibleItems, level, unread.id]);
  const answers = placeReceipts(sessionId, thread?.answeredRequests, items, blocks.map(block => (block.item || block.items?.[0])?.at));
  const lastSignature = `${level}:${items.length}:${items.at(-1)?.id}:${String(items.at(-1)?.data?.text || items.at(-1)?.data?.output || items.at(-1)?.data?.summary || "").length}:${(run?.pendingRequest || thread?.pendingRequest)?.requestId || ""}:${run?.state || ""}`;
  const from = useLastFirst(sessionId, blocks);
  const onNearTop = useCallback(() => { if (!from && !searchItem) void loadEarlier(sessionId); }, [sessionId, from, searchItem]);
  // "New below" is about words the reader has not got: an agent's newest item, or a question. Older messages loading
  // above, the PC's page replacing the saved one, and the person's own message are not news.
  const newest = items.findLast(item => item.kind !== "user");
  const news = thread?.status === "ready" && !thread.fromCache
    ? `${newest?.id}:${String(newest?.data?.text || newest?.data?.output || newest?.data?.summary || "").length}:${(run?.pendingRequest || thread?.pendingRequest)?.requestId || ""}` : null;
  const last = items.at(-1);
  // The work may well go on without this screen, so its clock stays; only what is happening right now is not known.
  // A stream that comes back within two seconds is not worth saying.
  const unreachable = useSyncExternalStore(subscribeConnection, connectionSnapshot, () => ""); // a frozen PC fails nothing, the live updates included
  const cutOff = useCalmLoading(useNx(state => state.connection === "reconnecting" || state.connection === "offline") || Boolean(unreachable), { delay: 2000 });
  // Drawing the rest of the first page inserts rows without changing items.
  // Position it before paint even if the browser does no scroll anchoring.
  const { scroller, onScroll, intentHandlers, away, fresh, toBottom, leaveBottom } = useStickToBottom(`${from}:${lastSignature}`, { resetKey: sessionId, firstId: blocks[from]?.key ?? null, onNearTop,
    news, sentId: last?.kind === "user" && last.optimistic ? last.id : null, hold: cutOff });
  const { showStep } = useJudgeCitation({ sessionId, target: judgeTarget, setTarget: setJudgeTarget, blocks, reveal, scroller, leaveBottom });
  const jump = useSearchJump({ target: searchItem, sessionId, ready: !from && thread?.status === 'ready' && !thread.fromCache,
    blocks, reveal, scroller, leaveBottom, toBottom, onSearchDone, sending: last?.kind === 'user' && last.optimistic });
  const judgements = useMemo(() => placeJudgements(thread?.judge?.entries || run?.judge?.entries, items, blocks), [thread?.judge, run?.judge, items, blocks]);
  // A chat that opens quickly never flashes the skeleton; a slow one shows it after 240 ms.
  const skeleton = useCalmLoading(!thread || thread.status === "loading");

  // On screen is read: also when the answer only grew, or the chat was marked unread behind another window.
  useEffect(() => {
    if (thread?.status !== "ready" || searchItem) return undefined;
    // Under a page or an app nobody has seen it yet: the shell marks it when the chat is back on screen.
    const seen = () => { if (!document.hidden && !scroller.current?.closest("[inert]")) markSeen(sessionId); };
    seen();
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  }, [sessionId, thread?.status, items.length, session?.unread, searchItem]);

  const elsewhere = isWorkingElsewhere(session, run) && thread?.status === "ready";
  const following = needsTranscriptFollow(session, run) && thread?.status === "ready";
  useEffect(() => {
    if (!following) return undefined;
    const tick = () => { if (!document.hidden) void followThread(sessionId); };
    tick();
    const timer = setInterval(tick, 2500);
    document.addEventListener("visibilitychange", tick);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
  }, [following, sessionId]);

  // Working here (a Neyvia run) or in the Claude app / Codex: either way the chat shows it is alive.
  const work = useWorkStatus(session);
  const working = work.moving;
  const turnCache = useMemo(() => new WeakMap(), [sessionId]);
  const turns = useMemo(() => turnSummaries(items, { run, working, cache: turnCache }), [items, run, working, turnCache]);
  const halted = stopLine(run);
  const saidStopped = halted === "Stopped by you." && items.slice(items.findLastIndex(item => item.kind === "user") + 1)
    .some(item => ["cancelled", "interrupted"].includes(turns.finished.get(item.id)?.state));
  // The question card: a live run's own request, else a question the chat is waiting on (kept by the PC). A chat
  // waiting for the person counts as working elsewhere, yet its stored question is answered here: without this the
  // card that answers it stayed hidden (2 Nov, the browser's "Can the agent open 127.0.0.1?" had no buttons).
  // A live local run shows only its own open request; an answered or closed request never shows (openPending).
  const pending = openPending({ thread, run });
  const watched = useRef(false); // work went on while this chat was on screen
  useEffect(() => () => { if (watched.current && !document.hidden) markSeen(sessionId, { watched: true }); watched.current = false; }, [sessionId]);
  useEffect(() => {
    if (working) watched.current = true;
    else if (watched.current && !document.hidden) markSeen(sessionId, { watched: true });
  }, [working, sessionId]);
  // Some providers record encrypted-only reasoning. If its row is filtered out,
  // keep live activity visible instead of hiding both the row and the working line.
  const visibleThinking = last?.kind === "reasoning" && !keptToItself(last) && visibleItems.some(item => item.id === last.id);
  const liveId = working ? last?.id : null;
  const runningTool = working && last?.kind === "tool" && LIVE_TOOL.has(last?.data?.status);
  // The chat's last steps are its live line while it works. Without steps on screen (it is starting, or writing) the
  // same line stands on its own in the same place, so nothing jumps between the two.
  const liveSteps = working && !run?.pendingRequest && !waitingLive && blocks.at(-1)?.type === "tools";
  const showWorking = working && !run?.pendingRequest && !liveSteps && !visibleThinking;
  // The checklist card sits after the block holding the agent's latest checklist update.
  const planAt = useMemo(() => {
    const id = items.findLast(item => item?.data?.plan && !item.optimistic)?.id;
    if (!id) return -1;
    const at = blocks.findLastIndex(block => block.type === "tools" ? block.items.some(item => item.id === id) : block.item?.id === id);
    return at >= 0 ? at : blocks.length - 1;
  }, [items, blocks]);
  // The run view (sub-agents of any harness, images, live preview, LAYA): images show after the step that named them.
  const { view: runView, stale: storyStale, error: storyError, updating: storyUpdating } = useRunView(sessionId, { working });
  const assetMap = useMemo(() => assetsByItem(runView), [runView]);
  // An agent message that says it showed an image or file when nothing arrived is marked, not passed as done (M16).
  const claimed = useMemo(() => hollowClaims(items, { assets: assetMap.size }), [items, assetMap]);
  // A file the chat published to its Outputs card (directly or from a CL program) backs the claim too; the card's
  // list is read only when a claim is in question, and the note waits for it rather than flashing.
  const published = useChatOutputs(claimed.size ? { id: sessionId } : null, true);
  const hollow = !claimed.size || isFixtureId(sessionId) ? claimed
    : published.items.length || !["ready", "error"].includes(published.status) ? NO_CLAIMS : claimed;
  const assetsOf = block => (assetMap.size ? (block.items || [block.item]).flatMap(item => assetMap.get(item?.id) || []) : []);
  // Before the first step of a turn: what the run is doing (reading the folder, starting the agent, waiting on the model).
  const starting = working && !elsewhere ? startLine({ run, items, appName }) : null;
  useTick(Boolean(starting), 1000);
  const dependency = overviewActivity(session || {}, thread).waiting;
  const workingLabel = cutOff ? "Lost contact with your PC. Waiting for it." : dependency ? `Waiting on: ${dependency}` : session?.status === "waiting_approval" ? "Waiting for your approval…"
    : session?.status === "waiting_input" ? "Waiting for your answer…"
    : starting ? starting
    : last?.kind === "reasoning" ? "Thinking…"
    : runningTool && layaUse(last.data) ? "LAYA is looking at the screen…"
    : runningTool ? activityLabel(displayData(last.data), session?.cwd || "")
    : elsewhere && session?.pc ? `Working on ${session.pc.name}…`
    : last?.streaming ? "Writing…"
    : "Working…";

  if (!thread || thread.status === "loading") {
    return (
      <div className="nx-thread-state" aria-busy="true">
        {skeleton ? <div className="nx-thread-skeleton">{Array.from({ length: 8 }, (_, index) => <span key={index} className={index % 4 ? "" : "is-right"} />)}</div> : null}
      </div>
    );
  }
  if (thread.status === "error" && !items.length) {
    const title = thread.retrying ? "Still opening this chat…" : thread.code === "network" ? "Can't reach your PC" : "This chat couldn't be opened";
    const detail = thread.code === "network" ? "The conversation lives on your PC. Reconnect and it will load; nothing is lost." : noticeWords(thread.error);
    return (
      <div className="nx-thread-state">
        <div className="nx-empty" role={thread.retrying ? "status" : "alert"}>
          {thread.retrying ? <Spinner size={16} /> : <Icon as={TriangleAlert} size={20} />}
          <strong>{title}</strong>
          <p>{detail}{thread.retrying ? " Neyvia keeps trying by itself." : ""}</p>
          {thread.code === "network" ? null : <ErrorRaw error={thread.error} />}
          {sessionId ? <Button size="sm" icon={RotateCcw} onClick={() => void retryThread(sessionId)}>Try again now</Button> : null}
        </div>
      </div>
    );
  }

  return (
    <ThreadFolder.Provider value={session?.cwd || ""}>
    <div className="nx-thread-wrap" data-session-id={sessionId}>
      <StoryCard view={runView} sessionId={sessionId} updating={storyUpdating} stale={storyStale} error={storyError} working={working} />
      <NxKnownUntil sessionId={sessionId} />
      {jump.bar}
      <div className="nx-thread nx-scroll" ref={scroller} onScroll={onScroll} {...intentHandlers}>
        <div className={`nx-thread-col${lead ? " has-lead" : ""}`}>
          {lead}
          {jump.older ? (
            <>
              <ThreadItems items={jump.older} scope={`found.${sessionId}`} appName={appName} sessionId={sessionId} hit={searchItem} />
              <div className="nx-search-gap">Recent messages</div>
            </>
          ) : null}
          {thread.transportTruncated ? <p className="nx-notice" role="status">A live update was shortened. {thread.error ? "The complete thread could not be loaded. Reconnect to try again." : "Loading the complete thread…"}</p> : null}
          {/* Sibling keys must differ: two children keyed by the bare chat id let React leave stale copies behind (16 Nov). */}
          <div className="nx-thread-back" key={`back:${sessionId}`}>
            {thread.hasEarlier ? (
              <button type="button" className="nx-earlier" disabled={thread.loadingEarlier} onClick={() => void loadEarlier(sessionId)}>
                {thread.loadingEarlier ? <><Spinner size={11} /> Loading earlier messages…</> : "Show earlier messages"}
              </button>
            ) : null}
            <SentHistory key={`sent:${sessionId}`} sessionId={sessionId} scroller={scroller} leaveBottom={leaveBottom} />
          </div>
          {!items.length && !lead ? <Empty icon={MessageSquare} title="No messages yet" line="Write below and the chat starts here." /> : null}
          {blocks.map((block, index) => index < from ? null : (
            <div key={block.key} data-thread-block={block.key} data-thread-members={block.items ? JSON.stringify(block.items.map(item => item.id)) : undefined} className={block.key === jump.key ? "nx-thread-block nx-search-hit" : "nx-thread-block"} data-thread-live={index === blocks.length - 1 ? 'true' : undefined}
              data-activity={ACTIVITY_BLOCKS.has(block.type) ? "true" : undefined}>
              <NewSince block={block} unread={unread} />
              {block.type === "agents"
                ? <NxSubAgents items={block.items} all={items} sessionId={sessionId} appName={appName} following={working} ThreadItems={ThreadItems} />
                : block.type === "orchestration"
                ? <Suspense fallback={null}><NxOrchestraConfirm item={block.item} sessionId={sessionId} appName={appName} ThreadItems={ThreadItems} /></Suspense>
                : block.type === "team"
                ? <NxTeamCard item={block.item} sessionId={sessionId} />
                : turns.finished.get(block.item?.id)?.stoppedByYou ? null
                : <Block block={block} expanded={expanded} onToggle={onToggle} appName={appName} sessionId={sessionId} liveId={liveId} level={level} hollow={hollow} finished={turns.finished.has(block.item?.id)}
                    now={liveSteps && index === blocks.length - 1 ? workingLabel : ""} since={liveSteps && index === blocks.length - 1 && Number.isFinite(turns.live?.startedAt) ? turns.live.startedAt : undefined} />}
              {block.type !== "agents" ? <RunAssets assets={assetsOf(block)} sessionId={sessionId} view={runView} /> : null}
              {index === planAt ? <NxChecklistCard sessionId={sessionId} working={working} /> : null}
              <NxTurnSummary turn={turns.finished.get(block.item?.id)} copy={block.item?.kind === "assistant" ? answerToCopy(block.item) : ""}
                sessionId={sessionId} run={block.item?.id === turns.rated && !working && !pending && run?.pendingSessionId !== sessionId ? run : null} />
              <NxJudge entries={judgements.get(block.key)} onReveal={showStep} />
              <NxSuggestionCards block={block} sessionId={sessionId} />
              <NxDesignTasteCards block={block} sessionId={sessionId} />
              <NxNightCards block={block} sessionId={sessionId} />
              {index < blocks.length - 1 ? <NxAnswerReceipts rows={answers.placed[index]} latest={answers.latest} /> : null}
            </div>
          ))}
          <NxNightThreadCards sessionId={sessionId} />
          <NxTimers key={`timers:${sessionId}`} sessionId={sessionId} />
          <NxChatTeams key={`teams:${sessionId}`} sessionId={sessionId} hidden={blocks.some(block => block.type === "team")} />
          <NxAnswerReceipts rows={answers.placed.at(-1)} latest={answers.latest} />
          <MainChatDays sessionId={sessionId} />
          <NxLandingClips sessionId={sessionId} />
          {pending ? <PendingCard key={pending.requestId} sessionId={sessionId} request={pending} appName={appName} inThread /> : null}
          {/* The chat's live line: what it is doing now, where its next output appears; the one place for it. */}
          {isRunActive(run) && run?.resourceNote ? <div className="nx-notice nx-resource-notice" role="status">{run.resourceNote}</div> : null}
          {isRunActive(run) && run?.waiting?.reason === "resources" ? <div className="nx-notice nx-resource-notice" role="status"><Spinner size={13} />{run.waiting.message}</div> : null}
          {run?.waiting?.reason === "capacity" && isRunActive(run) ? <CapacityWaitLine run={run} /> : showWorking ? (
            /* Not a live region: its clock would be read out every second. Changes are said once by useRunAnnouncer. */
            <div className="nx-working">
              <NxGrowingTree size={22} />
              <span className="nx-working-label" key={workingLabel}>{workingLabel}</span>
              {/* Before the first output the start line carries its own wait ("Starting… · 7s"): one clock, not two. */}
              {starting ? null : <TurnClock turn={turns.live} />}
            </div>
          ) : null}
          {/* One failure per turn: when the thread already ends on its own error notice (plain words), the run's raw
              error ("native.live: …") folds into quiet details under it instead of a second red line. */}
          {run?.state === "failed" ? <ChatStartFailure run={run} sessionId={sessionId} canRetry={Boolean(retryText(items))} errorShown={runFailureInThread(visibleItems, run)} /> : null}
          {/* The person's own stop is no failure: one quiet line, and none at all when the finish line already says it. */}
          {(run?.state === "interrupted" || run?.state === "stop_unconfirmed" || run?.state === "cancelled" && run.error) && !keptStop && !saidStopped
            ? <div className="nx-notice"><Icon as={X} size={13} />{halted || (run.error ? <ErrorNotice error={run.error} /> : "Stopped. Nothing was resent.")}</div> : null}
          {/* A finished turn whose after-turn checks a Neyvia restart cut off (runs.AFTER_TURN_CUT_OFF): one quiet line. */}
          {run?.state === "completed" && run.note ? <div className="nx-notice" role="status">{run.note}</div> : null}
          {!working && run?.impact ? (
            <details className="nx-notice" aria-label="Edited files impact">
              <DisclosureSummary>{run.impact.files?.length || 0} changed {run.impact.files?.length === 1 ? "file" : "files"}: what else to check</DisclosureSummary>
              <pre style={{ whiteSpace: "pre-wrap", font: "inherit" }}>{run.impact.ok ? run.impact.text : `Couldn't work out what else they affect: ${run.impact.error}`}</pre>
            </details>
          ) : null}
          {!working && !pending && !isFixtureId(sessionId) ? <NxRsiHistory /> : null}
        </div>
      </div>
      {searchItem ? null : away && fresh ? (
        <button type="button" className="nx-jump nx-new-below" onClick={toBottom} aria-label="New below, jump to latest"><Icon as={ArrowDown} size={15} /><span>New below</span></button>
      ) : away ? (
        <button type="button" className="nx-jump nx-jump-latest" onClick={toBottom} aria-label="Jump to latest" title="Jump to latest"><Icon as={ArrowDown} size={15} /></button>
      ) : null}
    </div>
    </ThreadFolder.Provider>
  );
}
