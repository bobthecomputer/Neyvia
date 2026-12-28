import { MAC_Q6_ROUTE } from "./nxModelLabel.js";
import { parallelCommand } from "./NxDraftTools.jsx";
import { CloudSend } from "./NxCloudSessions.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { awayNotice } from "./nxErrorModel.js";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, CloudUpload, GitBranch, ListChecks, Minimize2, MonitorSmartphone, Paperclip, Repeat2, Sparkles, Square, Workflow, Wrench, Zap } from "lucide-react";
import { NxSlashMenu } from "./NxSlashMenu.jsx";
import { PICKER_ROW_ID, useSlashPicker } from "./NxSlashPicker.jsx";
import { getOs } from "./nxOsStore.js";
import { chatPickers, pickerCommands, screenCommands, useLookPickers } from "./nxSlashPickers.jsx";
import { NxDraftTools, draftCommands } from "./NxDraftTools.jsx";
import { draftTool } from "./nxDraftTools.js";
import { orderCommands, readUsage, recordUse, slashQuery, typedCommand } from "./nxSlashModel.js";

import { NxGoalInfo } from "./NxGoalInfo.jsx";
import { NxRunChip, RunSetting, RunSwitch } from "./NxRunChip.jsx";
import { ChatDestination } from "./NxChatDestination.jsx";
import { CloseButton, DraftKeeper, Icon, local, Spinner, touchTyping, useMedia } from "./nxPrimitives.jsx";
import { DraftTextarea } from "./NxDraftTextarea.jsx";
import { ContextRing, ContextSetting } from "./NxContextRing.jsx";
import { ChatViewChoice } from "./NxSettingsInline.jsx";
import { callNx } from "./nxApi.js";
import { answerRun, compactSession, forgetUnanswered, getNx, isFixtureId, isOtherPc, isRunActive, loadList, retryThread, sendMessage, startSession, steerRun, stopRun, useNx, waitForRunSession } from "./nxStore.js";
import { ModelPicker } from "./NxModelPicker.jsx";
import { billingNote, preferredTransport } from "./NxRoutePicker.jsx";
import { PermissionPicker } from "./NxPermissionPicker.jsx";
import { ComposerSettings } from "./NxComposerSettings.jsx";
import { timeOptions } from "./nxPersistentTime.js";
import { JudgeChatSetting } from "./NxJudgeSettings.jsx";
import { chatAccessReason, chatSetupApp } from "./nxChatNames.js";
import { useDangerMode } from "./NxDangerMode.jsx";
import { ChatSetup, SignInCard } from "./NxSignIn.jsx";
import {
  AttachButton, AttachmentTray, FileTray, PlusMenu, ToolRunner, attachAny, fileDrafts, imageDrafts, useFileDraft, useImageDraft,
} from "./NxComposerPlus.jsx";
import { boxQuestion, imageBlocker } from "./nxComposerModel.js";
import { DictationGhost, DictationStrip, MicButton, useTextareaDictation } from "./NxDictation.jsx";
import { TalkButton, TalkStrip, talkModeAllowed, useTalkMode } from "./NxTalkMode.jsx";
import { useRunAnnouncer } from "./nxAnnounce.js";
import { AutopilotPanel, AutopilotScope, startAutopilot, useAutopilotMode, useAutopilotRuns } from "./NxAutopilot.jsx";
import { WorkflowPanel, draftWorkflow, useWorkflowMode, useWorkflowRuns } from "./NxWorkflow.jsx";
import { accessOf } from "./nxWorkflowModel.js";
import { NxAmplifyCard, useAmplifier, useAmplifyMode } from "./NxAmplifyCard.jsx";
import { usePrepareSetting, useTypingPrepare } from "./useTypingPrepare.js";
import { learningLine, sendOptions, shouldAmplify } from "./nxAmplifyModel.js";
import { NxRunStrip } from "./NxRunStrip.jsx";
import { ChatMoved } from "./NxChatMoved.jsx";
import { chatOwner } from "./nxChatMovedModel.js";
import { NxAccessAsk } from "./NxAccessAsk.jsx";
import { afterPlan, blockedByReadOnly, editMode, effectiveAccess, fullMode, isReadOnly, keptMode, needsWrites, pickedMode, turnAccess } from "./nxAccessModel.js";
import { interruptAndSend, isCapacityContinue, isRoutedStep, isTurnLoopSendBack, openPending } from "./nxTurnControl.js";
import { planOf } from "./nxPlanModel.js";
import { mirrorsPlan } from "./nxAutopilotModel.js";
import { steerSuggestions } from "./nxCatchUpModel.js";
import { appendDraft, draftAfterFailure, draftAfterSuccess, pendingPanelSend } from "./nxComposerDrafts.js";
import { splitContext, withContext } from "./nxContextBlock.js";
import { keepQueued, leftOver, onTheWay, queuedFor, queuedStep, timesSaid } from "./nxComposerKept.js";
import { cachedProviderOptions, expireProviderOptions, loadProviderOptions, watchProviderOptions } from "./nxProviderOptions.js";
import "./nxCatchUp.css";

// Composer notes that are not failures (12 Nov): shown as a plain status line.
const NOTE_CODES = new Set(["busy", "chat_start_pending", "words_back"]);

export { ModelPicker, PermissionPicker };

export function forgetProviderOptions(app) {
  expireProviderOptions([app], true);
}

function readProviderOptions(app, sessionId) {
  if (isFixtureId(sessionId)) return Promise.resolve({ models: [{ id: app === "claude-code" ? "claude-sonnet-5-5" : "gpt-6.1-sol", label: app === "claude-code" ? "Sonnet 5.5" : "GPT-6.1 Sol", efforts: ["medium"], defaultEffort: "medium", default: true }], permissionModes: [{ id: "workspace", label: "Edit folder", default: true }] });
  return callNx("connected_provider_options_command", { app, id: sessionId });
}

/** Ask every agent for its models in the background, so switching agent in a new chat shows them at once. */
export function prefetchProviderOptions(apps) {
  for (const app of apps || []) if (app) loadProviderOptions(app, null, readProviderOptions).catch(() => {});
}

/** null while loading; `{ unavailable: true, models: [] }` only after the app failed to answer a few times. */
export function useProviderOptions(app, sessionId, version = 0) {
  const [options, setOptions] = useState(() => cachedProviderOptions(app, sessionId));
  useEffect(() => {
    if (!app) return undefined;
    return watchProviderOptions(app, sessionId, readProviderOptions, setOptions);
  }, [app, sessionId, version]);
  return options;
}


// `placeholder` and `contextBlock` are the bubble mini window chat's (NxBubbles): its own hint, and a compact text block about the app it floats over
// that goes in front of each message. Neither changes the chat's own composer.
export function NxComposer({ goalBeside = false, sessionId, session, appName, onOpenChat, onOrchestrate = null, placeholder = null, contextBlock = null, className = "" }) {
  const phone = useMedia("(max-width: 760px)");
  const otherComputer = isOtherPc(sessionId) ? session?.pc?.name || "the other computer" : null;
  const run = useNx(state => state.runs[sessionId]);
  useRunAnnouncer(sessionId, run, appName);
  const context = useNx(state => state.threads[sessionId]?.context);
  const agentCompacting = useNx(state => Boolean(state.threads[sessionId]?.items?.findLast(item => item?.kind === "compaction")?.data?.state === "started"));
  const capabilities = useMemo(() => ({ ...session?.capabilities, reason: chatAccessReason(session) }), [session]);
  const app = session?.app;
  const [authVersion, setAuthVersion] = useState(0);
  const providerOptions = useProviderOptions(app, sessionId, authVersion);
  const [draft, setDraft] = useState(() => local.get(`draft.${sessionId}`, ""));
  const [choice, setChoice] = useState(() => local.get(`choice.${sessionId}`, {}));
  const [error, setError] = useState(null);
  const [sendingFor, setSendingFor] = useState(null);
  const [steering, setSteering] = useState(null);
  // "Send after this turn" (12 Nov, after Codex and Claude Code): for an app that can't take a message mid-turn, Enter
  // keeps the message in the box, marked to go as soon as the turn ends. Stopping the turn is a separate, explicit action.
  // The mark stays with its chat ({sessionId, text}): only the open chat sends it, and it is still there on return.
  const [queuedRow, setQueuedRow] = useState(() => ({ sessionId, ...queuedFor(sessionId) }));
  const queued = queuedRow.sessionId === sessionId && typeof queuedRow.text === "string" ? queuedRow : null;
  const setQueued = text => { keepQueued(sessionId, text); setQueuedRow({ sessionId, text }); };
  const [cloudOpen, setCloudOpen] = useState(false);
  const [images, setImages] = useImageDraft(sessionId);
  const [files, setFiles] = useFileDraft(sessionId);
  const [compacting, setCompacting] = useState(false);
  const [branchNext, setBranchNext] = useState(false);
  const [imageNotice, setImageNotice] = useState("");
  const [toolsOpen, setToolsOpen] = useState(false);
  const [slashActive, setSlashActive] = useState(0);
  const [slashClosed, setSlashClosed] = useState(null);
  const lookPickers = useLookPickers();
  // M16: "before" while a Read only send that must save files waits on one choice; a blocked turn offers it after.
  const [accessAsk, setAccessAsk] = useState(null);
  const [accessKept, setAccessKept] = useState(() => local.get(`access.kept.${sessionId}`, null));
  const lastAgent = useNx(state => state.threads[sessionId]?.items?.findLast(item => item?.kind === "assistant" && !item.streaming) || null);
  const [dragging, setDragging] = useState(false);
  const input = useRef(null);
  const attachRef = useRef(null);
  const formRef = useRef(null);
  // "Send it" sends after a short preview, with the text as it is then; so do Enter and Send while talking.
  const dictation = useTextareaDictation({ inputRef: input, setText: setDraft, containerRef: formRef, targetId: sessionId, kind: "composer", onSend: () => pressRef.current?.(),
    // One of them listens at a time, however Speak was started (its button, or the keys held down).
    onBegin: () => { if (talk.on) talk.stop("Voice chat ended, because you started Speak."); } });
  const submitRef = useRef(null);
  const pressRef = useRef(null);
  const talk = useTalkMode({ sessionId });
  const startTalk = () => { if (dictation.active) dictation.press(); talk.start(); }; // words already spoken are still written
  useEffect(() => {
    const onDraft = event => {
      if (event.detail?.sessionId !== sessionId) return;
      setDraft(current => current.trim() ? `${current}\n\n${event.detail.text}` : event.detail.text);
      requestAnimationFrame(() => input.current?.focus());
    };
    window.addEventListener("nx-steer-draft", onDraft);
    return () => window.removeEventListener("nx-steer-draft", onDraft);
  }, [sessionId]);
  // The Chat menu's two actions that end in this box: summarize, and continue as a new chat with this history.
  const chatActions = useRef({});
  useEffect(() => {
    const act = event => { if (event.detail?.sessionId === sessionId) chatActions.current[event.detail.do]?.(); };
    window.addEventListener("nx:chat-do", act);
    return () => window.removeEventListener("nx:chat-do", act);
  }, [sessionId]);
  // The chat on screen and its text right now, for work that finishes after a switch.
  const shown = useRef({ sessionId, draft });
  shown.current = { sessionId, draft };
  const active = isRunActive(run);
  // A branch only when asked for (+ menu); otherwise a chat open in the Claude app continues in place.
  const branching = branchNext && Boolean(capabilities.fork);
  const relayToApp = !branching && Boolean(capabilities.message_owner);
  // An app can hold an idle chat too. That is a delivery restriction, never evidence that the agent is busy.
  const heldByApp = !active && !branching && capabilities.continue_session === false && ["app", "cli"].includes(chatOwner(session));
  const canSend = relayToApp || active || capabilities.continue_session !== false || branching || heldByApp;
  const setupApp = !canSend && chatSetupApp(session);
  // canSend gates Send only, never the box: it flickers off for a moment while a sent turn starts, and a disabled
  // textarea dropped the letter typed then ("nex " for "next ", wave 42). A draft is always safe to type.
  const canSteer = active && (run?.canSteer ?? capabilities.steer);
  const canInterrupt = active && !canSteer && run?.canStop !== false && capabilities.continue_session !== false;
  // Autopilot (plan 15 T17) is Neyvia's own: it works in Neyvia's workspace, so it is offered on Neyvia chats.
  const autopilotAllowed = app === "neyvia" && Boolean(sessionId) && !isFixtureId(sessionId);
  const [autopilotMode, setAutopilotMode] = useAutopilotMode(sessionId);
  const autopilot = useAutopilotRuns(autopilotAllowed ? sessionId : null);
  const autopilotOn = autopilotAllowed && autopilotMode.on && !active;
  const autopilotBusy = ["planning", "running"].includes(autopilot.latest?.status);
  // Workflows (plan 33 T8): reusable one-click pipelines, drafted from the next message when the switch is on; the panel lives here in the chat.
  const workflowAllowed = Boolean(sessionId) && !isFixtureId(sessionId);
  const [workflowMode, setWorkflowMode] = useWorkflowMode(sessionId);
  const workflow = useWorkflowRuns(workflowAllowed ? sessionId : null);
  const workflowOn = workflowAllowed && workflowMode.on && !autopilotOn && !active;
  const queueOnly = heldByApp && !relayToApp && !workflowOn && !autopilotOn;
  // A routine is being made from this chat's words, also when they were sent before looking at another chat.
  const drafting = Boolean(workflow.making);
  const sending = sendingFor === sessionId || drafting;
  // Rough prompt in, good prompt out (plan 20 C14): the card under the composer.
  const items = useNx(state => state.listThreads[sessionId]?.items);
  const thread = useNx(state => state.listThreads[sessionId]);
  // While the chat is still loading its checklist, a chat with an Autopilot run shows the run's item only, so the Goal
  // card (read separately, from that same checklist) doesn't flash in beside it.
  const autopilotMirror = useMemo(() => autopilotAllowed && autopilot.runs.length > 0
    && (!thread || thread.status === "loading" || autopilot.runs.some(entry => mirrorsPlan(entry, planOf(thread)))), [autopilotAllowed, autopilot.runs, thread]);
  const [amplifyMode, setAmplifyMode] = useAmplifyMode();
  const [amplifyNote, setAmplifyNote] = useState(null); // {id, learning} of the last edited prompt sent
  const noteLearning = useNx(state => (amplifyNote ? state.amplifyLearning[amplifyNote.id] : null));
  const noteText = amplifyNote ? learningLine(noteLearning || amplifyNote.learning) : "";
  // A chat on another PC is sent as typed: the rewrite reads this PC's memory and project, not that PC's.
  const amplifyAllowed = Boolean(sessionId) && !isFixtureId(sessionId) && !isOtherPc(sessionId) && canSend && !active && session?.status !== 'working' && !sending && !autopilotOn && !branching && amplifyMode !== "off";
  const amplifier = useAmplifier({ sessionId, draft, enabled: amplifyAllowed, items, project: session?.cwd, mode: amplifyMode });
  // Typing pauses get this chat's project ready (warm agent, the files the draft names); never a model call.
  const [prepareOn, setPrepareOn] = usePrepareSetting();
  useTypingPrepare({ sessionId, draft, enabled: prepareOn && Boolean(sessionId) && !isFixtureId(sessionId) && !isOtherPc(sessionId) && canSend && !sending });
  useEffect(() => {
    const onStop = event => { if (event.detail?.sessionId === sessionId) amplifier.cancel(); };
    window.addEventListener("nx:stop", onStop);
    return () => window.removeEventListener("nx:stop", onStop);
  }, [sessionId, amplifier.cancel]);

  useEffect(() => {
    setDraft(local.get(`draft.${sessionId}`, ""));
    setChoice(local.get(`choice.${sessionId}`, {}));
    setAccessAsk(null);
    setAccessKept(local.get(`access.kept.${sessionId}`, null));
    setError(null);
    setImageNotice("");
    setToolsOpen(false);
    setBranchNext(false);
    setAmplifyNote(null);
    setQueuedRow({ sessionId, ...queuedFor(sessionId) });
  }, [sessionId]);

  // Making a routine ended: its words leave the box once the routine is kept with the chat, and a failure is told here,
  // also when this chat was not on screen at that moment.
  useEffect(() => {
    if (workflow.failure) { setError(workflow.failure); workflow.heard(); }
    else if (workflow.draft?.text && shown.current.draft.trim() === workflow.draft.text) setDraft("");
  }, [sessionId, workflow.draft, workflow.failure, workflow.heard]);

  // A message whose page closed while the PC was taking it: back in the box, unless the chat turns out to hold it.
  const threadRead = useNx(state => { const read = state.threads[sessionId]; return read?.status === "ready" && !read.fromCache; });
  const runStarting = ["queued", "starting"].includes(run?.state);
  useEffect(() => {
    if (!threadRead || runStarting || !onTheWay.any(sessionId)) return undefined;
    let live = true, timer = 0;
    const look = async () => {
      const rows = await onTheWay.left(sessionId);
      if (!live) return;
      if (onTheWay.any(sessionId)) timer = setTimeout(() => void look(), 30000); // another window may still be sending them
      const { threads, runs } = getNx(), now = runs[sessionId];
      const lost = rows.filter(row => {
        const how = leftOver(row, { items: threads[sessionId]?.items, run: now, active: isRunActive(now) });
        return how !== "wait" && onTheWay.drop(sessionId, row.id) && how === "lost";
      });
      if (!lost.length) return;
      const back = lost.reduceRight((kept, row) => (row.text ? draftAfterFailure(kept, row.text) : kept), shown.current.draft);
      local.set(`draft.${sessionId}`, back); setDraft(back);
      setError({ code: "words_back", message: "The page closed before your PC confirmed this message. It isn't in the chat, so it is back in the box." + (lost.some(row => row.with) ? " Attach its pictures and files again." : "") });
    };
    timer = setTimeout(() => void look(), 1200);
    return () => { live = false; clearTimeout(timer); };
  }, [sessionId, threadRead, runStarting, active]);

  // Words that came back because no answer came may have arrived all the same. Then the chat shows them, and they leave the
  // box; changed or thrown away, the same words typed later are a new message.
  const [unsure, setUnsure] = useState(null);
  const arrived = useNx(state => Boolean(unsure) && unsure.chat === sessionId && timesSaid(state.threads[sessionId]?.items, unsure.words) > unsure.said);
  useEffect(() => {
    if (!unsure || unsure.chat !== sessionId) return;
    if (arrived && draft.trim() === unsure.words) { setDraft(""); local.set(`draft.${sessionId}`, null); setError(null); unsure.clear(); }
    else if (!arrived && draft.includes(unsure.words)) return;
    forgetUnanswered(sessionId); setUnsure(null);
  }, [unsure, arrived, draft, sessionId]);

  // An app (Notes: Send to chat) put text in this chat's saved draft. A panel in a reply (NxGenUi "Send to agent")
  // brings `text` with send: it goes as the next message through this same send path when the box is free and
  // sendable; otherwise it joins the box for the person to send (`detail.handled` tells the panel which).
  // A panel's message waiting for the box to hold it; its panel hears how it ended (sendToChatAndWait).
  const pending = useRef(null);
  if (!pending.current) pending.current = pendingPanelSend();
  const sendable = useRef(false);
  // A chat switch or a closed composer settles a panel's message that never went; its words stay in its chat's box.
  useEffect(() => () => pending.current.cancel(), [sessionId]);
  useEffect(() => {
    const onCompose = event => {
      if (event.detail?.sessionId !== sessionId) return;
      const text = typeof event.detail.text === "string" ? event.detail.text.trim() : "";
      if (text) {
        const kept = shown.current.draft;
        if (event.detail.send === true && !kept.trim() && sendable.current) {
          event.detail.handled = "sent";
          event.detail.outcome = pending.current.offer(text);
          local.set(`draft.${sessionId}`, text);  // kept in this chat's box until it went, even if the chat closes first
          setDraft(text);
          return;
        }
        event.detail.handled = "drafted";
        event.detail.outcome = Promise.resolve({ ok: false, code: "drafted", message: "It is in the chat's box for you to send." });
        const next = appendDraft(kept, text);
        local.set(`draft.${sessionId}`, next);
        setDraft(next);
      } else {
        setDraft(local.get(`draft.${sessionId}`, ""));
      }
      requestAnimationFrame(() => { const element = input.current; if (element) { element.focus(); element.setSelectionRange(element.value.length, element.value.length); } });
    };
    window.addEventListener("nx:compose", onCompose);
    return () => window.removeEventListener("nx:compose", onCompose);
  }, [sessionId]);

  useLayoutEffect(() => {
    const element = input.current;
    if (!element) return;
    // Never collapse the focused field to measure it: Safari lays out its caret
    // against that temporary height and can pan the page/clamp the thread.
    if (CSS.supports("field-sizing", "content")) {
      element.style.fieldSizing = "content";
      element.style.height = "auto";
      return;
    }
    const measure = element.cloneNode();
    measure.removeAttribute("id");
    measure.removeAttribute("data-neyvia-draft-key");
    measure.setAttribute("aria-hidden", "true");
    measure.tabIndex = -1;
    measure.value = element.value;
    Object.assign(measure.style, { position: "fixed", top: "0", left: "0", visibility: "hidden", pointerEvents: "none",
      width: `${element.getBoundingClientRect().width}px`, height: "0px", maxHeight: "none", overflow: "hidden" });
    measure.style.setProperty("min-height", "0", "important");
    element.after(measure);
    const height = measure.scrollHeight;
    measure.remove();
    element.style.height = `${Math.min(height, 280)}px`;
  }, [draft]);

  const updateChoice = useCallback(patch => {
    setChoice(current => {
      const next = { ...current, ...patch };
      local.set(`choice.${sessionId}`, next);
      queueMicrotask(() => window.dispatchEvent(new Event("nx:chat-settings")));
      return next;
    });
  }, [sessionId]);

  const models = providerOptions?.models || [];
  useEffect(() => {
    const changed = event => {
      if (event.key === `nx.choice.${sessionId}` || event.key === null) setChoice(local.get(`choice.${sessionId}`, {}));
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, [sessionId]);
  useEffect(() => { const patch = afterPlan(local.get(`choice.${sessionId}`, {}), run); if (patch) updateChoice(patch); }, [sessionId, run?.runId, run?.planApproved, updateChoice]);
  const modes = providerOptions?.permissionModes || [];
  // Danger mode on: unless this chat has a mode chosen, the picker starts at full access.
  const dangerOn = useDangerMode();
  const automatic = dangerOn && !otherComputer && capabilities.permission_choice ? fullMode(modes) : null;
  const permission = pickedMode(choice.permission) || automatic;
  // Nothing picked here: the chat goes on with the access of its last run (the PC keeps it), so that is what shows. It is
  // never saved or sent as a pick.
  const kept = capabilities.permission_choice && !permission ? keptMode(run, modes) : null;
  const shownPermission = permission || kept;
  // A routine runs with the access the picker shows for this chat (its choice, else the mode it would start in); a chat
  // without a picker sends none and the PC uses what it last ran with. The PC
  // honours it only on the owner's own call (plan 36 B23).
  const routineAccess = capabilities.permission_choice ? accessOf(effectiveAccess(shownPermission, modes)) : "";
  const readOnlyNow = Boolean(capabilities.permission_choice && isReadOnly(effectiveAccess(shownPermission, modes)) && editMode(modes));
  const accessNow = accessAsk === "before" ? "before"
    : readOnlyNow && !active && lastAgent && accessKept !== lastAgent.id && blockedByReadOnly(lastAgent.data?.text) ? "after" : null;
  const transports = providerOptions?.transports?.length ? providerOptions.transports : null;
  const transport = transports ? (choice.transport || preferredTransport(transports)) : null;
  // With nothing picked, nothing is sent and the app keeps the chat's own model and effort: the picker shows those
  // (providerOptions.defaults), not the model's default level.
  const modelValue = choice.model || session?.model || providerOptions?.defaults?.model || null;
  const blocker = imageBlocker({ app, appName, capabilities, transport, transports, model: models.find(model => model.id === modelValue) });
  const imagesBlocked = images.length > 0 && Boolean(blocker);
  const message = draft.trim();
  const needsNewChat = app === "neyvia" && modelValue === MAC_Q6_ROUTE && parallelCommand(draft);
  const ready = !needsNewChat && !draftTool(draft) && (autopilotOn
    ? Boolean(message) && !images.length && !files.length && !sending && !autopilotBusy && !active
    : Boolean(message || images.length || files.length) && !imagesBlocked && !sending && canSend && (!active || canSteer || canInterrupt || relayToApp));
  // An open question: typed words answer it when it is the only one. Everything else goes as before, after the card.
  const request = useNx(state => openPending({ thread: state.threads[sessionId], run: state.runs[sessionId] }));
  const question = !branching && !autopilotOn && !workflowOn && !images.length && !files.length ? boxQuestion(request) : null;
  sendable.current = autopilotOn ? !images.length && !files.length && !sending && !autopilotBusy && !active
    : !imagesBlocked && !sending && canSend && (!active || canSteer || canInterrupt || relayToApp);
  // A panel's message sends once the box holds it, so submit sends exactly that text; changed first, it stays unsent.
  useEffect(() => {
    const taken = pending.current.take(draft);
    if (taken) void submitRef.current?.({ raw: true, report: taken.report });
  }, [draft]);
  const canCompact = Boolean(capabilities.compact) && !active && !compacting;
  // The button and a typed /compact take this one path, with the model and billing mode a message would use.
  const compact = async (instructions = null) => {
    setCompacting(true); setError(null);
    try {
      await compactSession(sessionId, { model: choice.model || null, effort: choice.effort || null, transport: transports ? transport : null }, instructions);
    }
    catch (failure) { setError({ code: failure?.code || "", message: failure?.message || "The chat couldn't be compacted." }); }
    finally { setCompacting(false); }
  };

  const addFiles = picked => {
    const origin = sessionId;
    void attachAny(picked, origin).then(notice => { if (shown.current.sessionId === origin) setImageNotice(notice); });
  };

  useEffect(() => {
    if (!noteText) return undefined;
    const timer = setTimeout(() => setAmplifyNote(null), 12000);
    return () => clearTimeout(timer);
  }, [noteText]);

  // `via`: the amplification the card sends (its id and revision go with the original words);
  // `raw`: send as typed, without the card; `stopFirst`: stop the running turn, then send
  // (offered when the app can't take a steer right now); `fresh`: start a new chat in this chat's folder with the
  // message (offered, never done on its own, when this chat's memory was withdrawn and it refuses new messages).
  // `report` hears how it ended: { ok } once the message went, else the reason it is still in the box.
  const submit = async ({ report = null, ...how } = {}) => {
    const result = { ok: false, code: "not_sent", message: "The message is still in the chat's box." };
    try { await submitNow({ ...how, result }); }
    finally { report?.(result); }
  };
  const submitNow = async ({ via = null, raw = false, stopFirst = false, accessChecked = false, permission: picked = null, fresh = false, result }) => {
    if (draftTool(draft) || needsNewChat) return;
    // Read the live store at the click, including a run that arrived between
    // this render and submission. A steer never waits for a rewrite or its card.
    const currentRun = getNx().runs[sessionId];
    const steerNow = isRunActive(currentRun) && (currentRun.canSteer ?? capabilities.steer) && !stopFirst && !fresh;
    if (steerNow) amplifier.cancel();
    const typedCompact = /^\/compact(\s|$)/i.test(message) && !images.length && !files.length && capabilities.compact && !branching;
    if (typedCompact) {
      if (!canCompact || sending) { if (active) setError({ code: "busy", message: "Wait until the current turn finishes, then compact." }); return; }
      const origin = sessionId;
      await compact(message.slice("/compact".length).trim() || null);
      if (shown.current.sessionId === origin) setDraft("");
      local.set(`draft.${origin}`, null);
      return;
    }
    if (!ready) {
      // The card waits on this answer; an unsent prompt must not look sent.
      if (via) throw new Error(active ? "Wait until the current turn finishes, then send." : "This message can't be sent from here right now.");
      return;
    }
    const origin = sessionId;
    // The card opens only for a ready, real wording fix; a pending, failed or no-change check never holds the words back.
    if (!via && !raw && amplifyAllowed && amplifier.worth && shouldAmplify({ mode: amplifyMode, message, steering: steerNow, attachmentsOnly: !message })) {
      amplifier.stage();
      return;
    }
    if (workflowOn && !steerNow && !fresh) {
      // The message becomes a workflow draft for this chat (a step list to run, save or schedule); the chat's own agent is not asked.
      setSendingFor(origin); setError(null);
      try {
        await draftWorkflow({ sessionId: origin, text: message });
        // The routine is kept with its chat now, so its words can go, whichever chat is on screen.
        local.set(`draft.${origin}`, draftAfterSuccess(local.get(`draft.${origin}`, ""), message));
      } catch { /* the chat says it (workflow.failure), and the words stay in the box */ }
      finally { setSendingFor(current => (current === origin ? null : current)); }
      return;
    }
    if (autopilotOn && !steerNow && !fresh) {
      // The message becomes an Autopilot run for this chat: steps a manual covers run as manual steps, and every other
      // step goes to the chat's agent only as a broker-held look-only turn (Look and edit never delegates); the chat's
      // permission pick is not used for those turns.
      setSendingFor(origin); setError(null);
      try {
        const turnOptions = Object.fromEntries(Object.entries({ model: choice.model || null, effort: choice.effort || null,
          permission_mode: "read-only", transport: transports ? transport : null }).filter(([, value]) => typeof value === "string" && value));
        autopilot.put(await startAutopilot({ sessionId: origin, text: message, scope: autopilotMode.scope, turnOptions }));
        local.set(`draft.${origin}`, null);
        if (shown.current.sessionId === origin && shown.current.draft.trim() === message) setDraft("");
      } catch (failure) {
        if (shown.current.sessionId === origin) setError({ code: failure?.code || "", message: failure?.message || "Autopilot didn't start." });
      } finally {
        setSendingFor(current => (current === origin ? null : current));
      }
      return;
    }
    const sendPermission = picked || permission;
    if (!steerNow && !accessChecked && !via && capabilities.permission_choice && isReadOnly(effectiveAccess(sendPermission || kept, modes)) && editMode(modes) && needsWrites(message)) { setAccessAsk("before"); return; }
    setAccessAsk(null);
    const outgoing = withContext(message, contextBlock ? contextBlock() : "");
    const sent = new Set(images.map(image => image.id));
    const sentFiles = new Set(files.map(file => file.id));
    setSendingFor(origin); setError(null); setUnsure(null);
    // Kept until the PC took or refused it: a page that reloads after the box emptied puts these words back.
    const before = { said: timesSaid(getNx().threads[origin]?.items, message), run: currentRun?.runId || "", with: images.length + files.length };
    let keptId = "";
    const leaving = () => { if ((message || before.with) && !keptId) keptId = onTheWay.keep(origin, message, before); };
    try {
      // Sent exactly as chosen; images go only when attached, without a data-URL prefix.
      const options = {
        model: choice.model || null, effort: choice.effort || null, ...turnAccess(picked || choice.permission, automatic),
        ...timeOptions(app, choice),
        transport: transports ? transport : null,
        ...(via ? sendOptions(via) : {}),
        ...(images.length ? { images: images.map(({ mime, data, name }) => ({ mime, data, name })) } : {}),
        ...(files.length ? { files: files.map(({ name, data }) => ({ name, data })) } : {}),
      };
      if (steerNow) {
        setSteering({ sessionId: origin, message: 'Delivering to the current turn…' });
        // Into the turn that is working now; the app takes it in at its next step.
        // Between steps it waits in the chat and goes in as soon as the step ends.
        await steerRun(origin, outgoing, { ...(images.length ? { images: options.images } : {}), ...(files.length ? { files: options.files } : {}) }, {
          sendOptions: options,
          onWaiting: () => {
            setSteering({ sessionId: origin, message: `Queued: goes in when ${appName} finishes this step` });
            leaving();
            if (shown.current.sessionId === origin && shown.current.draft.trim() === message) setDraft("");
          },
        });
      } else if ((canInterrupt || stopFirst) && run?.runId && !fresh) {
        setSteering({ sessionId: origin, message: 'Stopping the current turn…' });
        await interruptAndSend({ id: origin, runId: run.runId, message: outgoing, options,
          stop: stopRun, read: id => callNx('connected_session_read_command', { id, limit: 1 }), send: sendMessage,
          onWaiting: message => setSteering({ sessionId: origin, message }) });
      } else if (branching || fresh) {
        const started = await startSession(app, session.cwd, outgoing, fresh ? options : { ...options, forkFrom: origin });
        const createdId = started?.sessionId || await waitForRunSession(started?.runId || started?.run?.runId);
        if (createdId) {
          local.set(`choice.${createdId}`, choice);
          onOpenChat?.(createdId);
        } else {
          setError({ code: "chat_start_pending", message: "Your message was accepted and the chat is starting. Open it from the sidebar when it appears; don't resend." });
        }
        void loadList();
        setBranchNext(false);
      } else {
        // The box empties as the message leaves (its bubble is already in the chat): words typed while the PC accepts
        // it start the next message instead of being added to this one. A failure puts it back (below).
        leaving();
        if (shown.current.sessionId === origin && shown.current.draft.trim() === message) setDraft("");
        await sendMessage(origin, outgoing, options);
      }
      result.ok = true; result.code = ""; result.message = "";
      // Clear what was sent from the chat it was sent in, even if another chat is on screen now.
      imageDrafts.update(origin, current => current.filter(image => !sent.has(image.id)));
      fileDrafts.update(origin, current => current.filter(file => !sentFiles.has(file.id)));
      // Typed on while it sent (here, or in that chat before switching away): keep that, never the sent words.
      const onScreen = shown.current.sessionId === origin;
      local.set(`draft.${origin}`, draftAfterSuccess(onScreen ? shown.current.draft : local.get(`draft.${origin}`, ""), message));
      if (onScreen) {
        if (shown.current.draft.trim() === message) setDraft("");
        setImageNotice("");
        if (via) { amplifier.reset(); setAmplifyNote(via.learning ? { id: via.id, learning: via.learning } : null); }
      }
    } catch (failure) {
      result.code = failure?.code || "send_failed"; result.message = failure?.message || "The message didn't reach the app.";
      // The box emptied as it left: the unsent message goes back in front of anything typed since, never lost, and into
      // the chat it was written in, also when another chat is on screen now (never into that one).
      if (shown.current.sessionId !== origin) {
        local.set(`draft.${origin}`, draftAfterFailure(local.get(`draft.${origin}`, ""), message) || null);
        return;
      }
      const away = awayNotice(failure, steerNow ? "steer" : "send");
      if (message && !branching && !fresh && (away || /timeout|delivery_unconfirmed|action_uncertain/.test(failure?.code || ""))) setUnsure({ chat: origin, words: message, said: before.said, clear: () => {
        imageDrafts.update(origin, current => current.filter(image => !sent.has(image.id)));
        fileDrafts.update(origin, current => current.filter(file => !sentFiles.has(file.id)));
      } });
      const back = draftAfterFailure(shown.current.draft, message);
      local.set(`draft.${origin}`, back || null);
      if (back !== shown.current.draft) setDraft(back);
      // The draft and images stay, so the person can retry or change something.
      const imageOnly = !message && images.length && failure?.code === "invalid_message";
      // The card shows it next to the prompt it tried to send. A chat whose memory was withdrawn refuses every
      // rewrite too, and the card unmounts while the send is out: that refusal stays here, with its fresh-chat button.
      if (via && failure?.code !== "memory_context_revoked") throw failure;
      if (via) amplifier.reset();
      // Still between steps after waiting the whole time: offer to stop the turn and send.
      const unsteerable = canSteer && !stopFirst && ['turn_not_ready', 'turn_not_steerable', 'not_supported'].includes(failure?.code);
      setError(away || {
        code: failure?.code || "",
        stopAndSend: unsteerable,
        message: imageOnly ? "This PC's Neyvia service doesn't take image-only messages yet. Add a few words and send again." : failure?.message || "The message didn't reach the app.",
      });
    } finally {
      if (keptId) onTheWay.drop(origin, keptId);
      setSteering(current => current?.sessionId === origin ? null : current);
      setSendingFor(current => (current === origin ? null : current));
    }
  };

  const onPaste = event => {
    const pastedFiles = [...(event.clipboardData?.files || [])];
    if (!pastedFiles.length) return;
    // A copied picture with no text replaces the paste; mixed content keeps its text too.
    if (!event.clipboardData.getData("text/plain")) event.preventDefault();
    addFiles(pastedFiles);
  };
  const hasFiles = event => [...(event.dataTransfer?.types || [])].includes("Files");

  // A soft keyboard's return key fires Enter with isComposing false on Android IMEs and on
  // iOS alike, so on a touch screen Enter must never send: it inserts a newline and the send
  // button stays the only dispatcher (phone typing, 3 Nov).
  const touchKeyboard = useMemo(touchTyping, []);
  const sendKey = touchKeyboard ? "Press Send" : "Press Enter";
  // Opening a chat puts the keyboard in its box when nothing else has it (after the first message, Ctrl K, a row on
  // Home), so the next words are not lost. A sidebar row, a question card, an app or a dialog keeps it.
  useEffect(() => {
    if (touchKeyboard || !formRef.current?.closest(".nx-main")) return undefined;
    const take = () => {
      const at = document.activeElement, box = input.current;
      if (!box || at && at !== document.body && !at.matches("#nx-main, .nx-stage-body") || document.querySelector("[aria-modal=true]")) return;
      box.focus({ preventScroll: true });
      box.setSelectionRange(box.value.length, box.value.length); // after the words that wait here, not in front of them
    };
    take();
    // The search that opened the chat closes a moment later, and leaves the keyboard on nothing.
    const timers = [120, 400].map(ms => setTimeout(take, ms));
    return () => timers.forEach(clearTimeout);
  }, [sessionId, touchKeyboard]);
  // A failure that was only the PC being away is over once it is back.
  const connection = useNx(state => state.connection);
  useEffect(() => { if (connection === "live") setError(current => (current?.away ? null : current)); }, [connection]);
  // Slash commands: the + menu's actions, typed. Each says what it does; `rank` is the likely order before any use.
  const compactReason = active ? "Wait until the current turn finishes." : capabilities.reason ? "Not available while this chat can't take messages from here." : capabilities.reason || "This app can't summarize its chat from Neyvia.";
  const slashCommands = [
    { id: "stop", name: "stop", aliases: ["cancel", "esc"], icon: Square, rank: 0, label: "Stop this turn", description: `Stops ${appName} now. What it already did stays.`, hidden: !(active && run?.canStop !== false), run: () => stopNow() },
    { id: "attach", name: "attach", aliases: ["file", "image", "upload", "add"], icon: Paperclip, rank: 1, label: "Attach files or images", description: "Pick files from this device. You can also paste or drop them in the box.", disabled: !canSend, reason: "This chat can't take messages from here.", run: () => attachRef.current?.click() },
    { id: "compact", name: "compact", aliases: ["summarize", "summary", "room"], icon: Minimize2, rank: 2, label: "Summarize this chat", description: "Frees room for a longer conversation by summarizing older messages. Type /compact and what to keep to steer it.", hidden: !session, disabled: !canCompact, reason: compactReason, run: () => void compact() },
    { id: "branch", name: "branch", aliases: ["fork", "new", "copy"], icon: GitBranch, rank: 3, label: branchNext ? "Cancel new branch" : "Continue in a new chat", description: "Your next message starts a new chat with this whole history. This one stays as it is.", hidden: !capabilities.fork, run: () => setBranchNext(on => !on) },
    { id: "orchestrate", name: "orchestrate", aliases: ["plan", "helpers", "agents"], icon: Workflow, rank: 4, label: "Split this between agents", description: "Plan the work here, then start helper agents. Their progress and results stay in this chat.", hidden: !onOrchestrate, run: () => onOrchestrate() },
    { id: "autopilot", name: "autopilot", aliases: ["tasks", "list", "todo"], icon: ListChecks, rank: 5, label: autopilotMode.on ? "Turn off Autopilot" : "Run a task list with Autopilot", description: "Autopilot works through a list of tasks one by one and checks each.", hidden: !autopilotAllowed, disabled: active || sending, reason: "Wait until the current turn finishes.", run: () => setAutopilotMode({ on: !autopilotMode.on }) },
    { id: "tool", name: "tool", aliases: ["run", "tools"], icon: Wrench, rank: 6, label: "Run a tool yourself", description: "Choose one of Neyvia's tools, see what it will do, then run it.", run: () => setToolsOpen(true) },
    { id: "cloud", name: "cloud", aliases: ["codex", "remote"], icon: CloudUpload, rank: 7, label: "Send to a cloud session", description: "Hand a task to Codex Cloud. It works from your pushed branch while you keep going here.", run: () => setCloudOpen(true) },
    { id: "rewrite", name: "rewrite", aliases: ["amplify", "fix", "names"], icon: Sparkles, rank: 8, label: amplifyMode !== "off" ? "Turn off prompt rewriting" : "Turn on prompt rewriting", description: amplifyMode !== "off" ? "Send messages exactly as you write them." : "Catches misheard names (Nevia to Neyvia) before sending, only when it has a fix.", run: () => setAmplifyMode(amplifyMode === "off" ? "auto" : "off") },
    { id: "routine", name: "routine", aliases: ["workflow", "repeat", "save"], icon: Repeat2, rank: 9, label: workflowMode.on ? "Cancel making a routine" : "Make a reusable routine", description: "Describe a job once; Neyvia saves it as steps you can run again.", hidden: !workflowAllowed || autopilotOn, disabled: active || sending, reason: "Wait until the current turn finishes.", run: () => setWorkflowMode({ on: !workflowMode.on }) },
    { id: "ready", name: "ready", aliases: ["warm", "prepare"], icon: Zap, rank: 10, label: prepareOn ? "Stop getting ready while I type" : "Get ready while I type", description: prepareOn ? "Nothing is prepared until you press Send." : "Keeps the agent warm and opens the files you name while you type. Nothing is sent.", run: () => setPrepareOn(!prepareOn) },
    { id: "devices", name: "devices", aliases: ["phone", "controller", "hand"], icon: MonitorSmartphone, rank: 11, label: "Devices and controls", description: "Which device controls this chat, handing it over, controller and voice options.", run: () => window.dispatchEvent(new CustomEvent("nx:device-controls")) },
  ];
  // Slash pickers: "/theme", "/model", "/font", "/access"… open a row of choices above the box, from any chat, idle or
  // mid-turn (NxSlashPicker.jsx). The "/" menu lists each one, then the screens the launcher opens.
  const setDraftTo = text => { local.set(`draft.${sessionId}`, text); setDraft(text); };
  const pickers = [...lookPickers, ...chatPickers({ appName, models, model: modelValue, effort: choice.effort || null, modes, permission: shownPermission, onChange: updateChoice,
    modelChoice: capabilities.model_choice !== false, permissionChoice: Boolean(capabilities.permission_choice), loading: !providerOptions })];
  const themeSlash = useSlashPicker({ draft, clearDraft: () => setDraftTo(""), pickers });
  slashCommands.push(...draftCommands(setDraftTo), ...pickerCommands(pickers, setDraftTo), ...screenCommands({ chatId: sessionId || "", floating: Boolean(getOs().bubbles?.some(bubble => bubble.id === sessionId)) }));
  const slashText = slashQuery(draft);
  const slashOpen = slashText !== null && slashClosed !== draft && !themeSlash.typed;
  const slashUsage = slashOpen ? readUsage() : null;
  const slashList = slashOpen ? orderCommands(slashCommands, slashText, slashUsage) : [];
  const slashTyped = slashOpen ? typedCommand(slashList, slashActive, slashText) : null;
  const slashPick = command => {
    if (!command || command.disabled) return;
    recordUse(command.id);
    local.set(`draft.${sessionId}`, ""); setDraft(""); setSlashActive(0);
    command.run();
    requestAnimationFrame(() => input.current?.focus());
  };
  const onKeyDown = event => {
    if (themeSlash.onKeyDown(event)) return;
    if (slashOpen && !event.isComposing) {
      if (slashList.length && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
        event.preventDefault();
        const step = event.key === "ArrowDown" ? 1 : -1;
        setSlashActive(index => (Math.min(index, slashList.length - 1) + step + slashList.length) % slashList.length);
        return;
      }
      if (slashList.length && (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey && (!touchKeyboard || slashTyped)))) {
        event.preventDefault();
        slashPick(slashList[Math.min(slashActive, slashList.length - 1)]);
        return;
      }
      if (event.key === "Escape") { event.preventDefault(); setSlashClosed(draft); return; }
    }
    if (event.key === "Escape" && amplifier.open) {
      event.preventDefault();
      amplifier.close();
      return;
    }
    // Up in an empty box brings back your last message to edit and send again (Codex, Claude Code).
    if (event.key === "ArrowUp" && !draft && !event.shiftKey && !event.altKey && !event.metaKey && !event.ctrlKey && !event.isComposing) {
      const last = (items || []).findLast(item => item?.kind === "user" && typeof item.data?.text === "string" && item.data.text.trim()
        && !isCapacityContinue(item.data) && !isTurnLoopSendBack(item.data) && !isRoutedStep(item.data));
      if (last) { const { words } = splitContext(last.data.text); event.preventDefault(); local.set(`draft.${sessionId}`, words); setDraft(words); }
      return;
    }
    // Esc: first drops a queued send, then stops the running turn (Codex, Claude Code). Text in the box is kept.
    if (event.key === "Escape" && queued) { event.preventDefault(); setQueued(null); return; }
    if (event.key === "Escape" && active && run?.canStop !== false) { event.preventDefault(); stopNow(); return; }
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !touchKeyboard) {
      event.preventDefault();
      pressSend();
    }
  };

  const answer = async () => {
    if (sending) return;
    const origin = sessionId;
    setSendingFor(origin); setError(null);
    try {
      await answerRun(origin, { decision: "approve", answers: { [question.id]: message } }, request.requestId, run?.runId || "");
      local.set(`draft.${origin}`, draftAfterSuccess(local.get(`draft.${origin}`, ""), message));
      if (shown.current.sessionId === origin && shown.current.draft.trim() === message) setDraft("");
    } catch (failure) {
      if (shown.current.sessionId === origin) setError(awayNotice(failure, "typed_answer") || { code: failure?.code || "", message: failure?.message || "That answer didn't reach the app. Try again." });
    } finally { setSendingFor(current => (current === origin ? null : current)); }
  };
  // Send, however it was asked for: Enter, the button, or a dictation that ends with it. An app that can't take words
  // mid-turn gets them after the turn.
  const spoken = dictation.busy && Boolean(message || dictation.live?.stable || dictation.live?.provisional);
  const canPress = !dictation.sendsNext && (spoken || themeSlash.canPress || Boolean(slashTyped) || (question && message && !draftTool(draft) ? !sending : ready));
  const pressSend = () => {
    if (dictation.busy) { if (spoken) dictation.finishAndSend(); return; } // back here once the words are in the box
    if (themeSlash.press()) return;
    if (slashTyped) { if (slashTyped.disabled) setError({ code: "busy", message: slashTyped.reason || slashTyped.description }); else slashPick(slashTyped); return; }
    if (question && message && !draftTool(draft)) { void answer(); return; }
    if (canInterrupt && !canSteer && !relayToApp && !autopilotOn && !workflowOn) { if (ready) setQueued(message); return; }
    if (queued) setQueued(null);
    void submit();
  };
  const watched = useRef(""); // the chat whose turn this box saw working
  if (active) watched.current = sessionId; else if (watched.current !== sessionId) watched.current = "";
  const queuedNow = queuedStep({ queued, draft, active, ready: !sending && canSend, watched: watched.current === sessionId });
  useEffect(() => {
    if (!queued) return;
    if (!draft.trim() && !images.length && !files.length) { setQueued(null); return; }
    // Taken out before it goes: the same chat in a second box of this window finds nothing left to send.
    if (queuedNow === "send") { const mine = queuedFor(sessionId); setQueued(null); if (mine) void submit({ raw: true }); }
  }, [queued, queuedNow, draft, images.length, files.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const stopNow = () => { setQueued(null); void stopRun(sessionId).catch(failure => setError(awayNotice(failure, "stop") || { code: failure?.code || "", message: failure?.message || "Stop did not reach the app." })); };
  submitRef.current = submit;
  pressRef.current = pressSend;
  const suggestions = canSteer && !message && !request ? steerSuggestions(items) : [];
  chatActions.current = { summarize: () => void compact(), branch: () => { setBranchNext(true); requestAnimationFrame(() => input.current?.focus()); } };
  return (
    <div className={`nx-composer-wrap${className ? ` ${className}` : ""}`}>
      {needsNewChat ? <p className="nx-notice" role="status">Start a new Q6 chat for /parallel. It works only on the first message.</p> : null}
      <CloudSend cwd={session?.cwd} sessionId={sessionId} prompt={draft} open={cloudOpen} onClose={() => setCloudOpen(false)} folderChoice={<ChatDestination session={session} run={run} />} />
      <SignInCard app={app} auth={error?.code === "auth_failed" ? { kind: "signed-out" } : providerOptions?.auth}
        onSignedIn={() => { forgetProviderOptions(app); setError(null); setAuthVersion(value => value + 1); }} />
      {/* An Autopilot run publishes its asks as this chat's checklist, and the chat's Mission is built from that
          checklist: while they only mirror a run, the run's own item below is the one place it shows (15 Oct). */}
      {autopilotMirror ? null : <NxGoalInfo sessionId={sessionId} working={active || session?.status === "working"} onOpenChat={onOpenChat} beside={goalBeside} />}
      {autopilotAllowed ? <AutopilotPanel sessionId={sessionId} runs={autopilot.runs} latest={autopilot.latest} readError={autopilot.error} onChanged={autopilot.put} /> : null}
      {workflowAllowed ? <WorkflowPanel sessionId={sessionId} runs={workflow.runs} latest={workflow.latest} draft={workflow.draft} readError={workflow.error} onChanged={workflow.put} onDraftChange={workflow.setDraft} idle={workflowOn} access={routineAccess} /> : null}
      {drafting ? <p className="nx-wf-hint" role="status">Making the routine from your words… You can open another chat meanwhile; the routine will be here.</p> : workflowOn && !workflow.draft && !workflow.latest ? (
        <p className="nx-wf-hint">{"Describe a job you want done more than once. Neyvia turns it into a routine: a list of steps, each checked when it finishes, that you can run now, save, schedule or hand over to work on its own. Turning this off only changes how your next message is sent."}</p>
      ) : null}
      {autopilotOn && !autopilot.latest ? (
        <p className="nx-ap-hint">Say what you want done. Autopilot splits it into steps, does them one by one and checks each. {autopilotMode.scope === "edit"
          ? "It may edit files in this folder. Steps it can't check are left for you."
          : "It only reads files, so nothing in your folder changes. To let it edit, choose Look and edit in the chat settings below."}</p>
      ) : null}
      <NxRunStrip sessionId={sessionId} run={run} beside={goalBeside} steering={steering?.sessionId === sessionId ? steering.message : null} />
      {suggestions.length ? <div className="nx-steer-suggestions" role="group" aria-label="Steer suggestions">{suggestions.map(suggestion => <button type="button" key={suggestion.label} title={suggestion.text} disabled={sending} onClick={() => { pending.current.hold(suggestion.text); setDraft(suggestion.text); }}>{suggestion.label}</button>)}</div> : null}
      {branching ? (
        <p className="nx-composer-branch">
          Your next message starts a branch: a new chat with this whole history. This chat stays as it is.
          <button type="button" onClick={() => setBranchNext(false)}>Cancel</button>
        </p>
      ) : setupApp ? (
        <ChatSetup key={sessionId} app={setupApp} onRefresh={() => {
          forgetProviderOptions(setupApp);
          setAuthVersion(value => value + 1);
          void retryThread(sessionId);
          void loadList({ fresh: true });
        }} />
      ) : !canSend && capabilities.reason ? (
        <p className="nx-composer-branch is-quiet">{capabilities.reason}</p>
      ) : null}
      {accessNow ? (
        <NxAccessAsk busy={sending}
          text={accessNow === "before" ? "This needs to save files. Allow edits for this chat?" : "The agent couldn't save files because this chat is Read only. Allow edits for this chat?"}
          allowLabel={accessNow === "before" ? "Allow edits and send" : "Allow edits"} keepLabel={accessNow === "before" ? "Send read only" : "Keep read only"}
          onAllow={() => { const next = editMode(modes); updateChoice({ permission: next }); if (accessNow === "before") void submit({ accessChecked: true, permission: next }); else setAccessAsk(null); }}
          onKeep={() => { if (accessNow === "before") void submit({ accessChecked: true }); else { local.set(`access.kept.${sessionId}`, lastAgent?.id || null); setAccessKept(lastAgent?.id || null); } }} />
      ) : null}
      {error ? (
        <div className={`nx-composer-error${NOTE_CODES.has(error.code) ? " is-note" : ""}`}>
          {/* A wait or "it's starting" note is information, not a failure: one plain line, never "Something went wrong". */}
          {NOTE_CODES.has(error.code) ? <span role="status">{error.message}</span> : <span>{(<ErrorNotice error={error} title={error.title} />)}</span>}
          {error.stopAndSend && active ? (
            <button type="button" className="nx-composer-switch" disabled={sending} onClick={() => { setError(null); void submit({ raw: true, stopFirst: true }); }}>Stop & send</button>
          ) : null}
          {error.code === "memory_context_revoked" && session?.cwd && !active ? (
            <button type="button" className="nx-composer-switch" disabled={sending || !message} title="Starts a new chat in this chat's folder with your message and today's memory. This chat stays as it is."
              onClick={() => { setError(null); void submit({ raw: true, fresh: true }); }}>Send in a new chat</button>
          ) : null}
          <CloseButton size="xs" label="Dismiss" onClick={() => setError(null)} />
        </div>
      ) : null}
      {toolsOpen ? <ToolRunner session={session} appName={appName} onClose={() => setToolsOpen(false)} /> : null}
      {imageNotice ? (
        <div className="nx-composer-error" role="alert">
          <span>{imageNotice}</span>
          <CloseButton size="xs" label="Dismiss" onClick={() => setImageNotice("")} />
        </div>
      ) : null}
      {imagesBlocked ? (
        <div className="nx-composer-error is-warn" role="alert">
          <span>{blocker.reason}</span>
          {blocker.switchTo ? (
            <button type="button" className="nx-composer-switch" onClick={() => updateChoice({ transport: blocker.switchTo.id })}>Use {blocker.switchTo.label}</button>
          ) : null}
        </div>
      ) : null}
      {["waiting", "changed"].includes(queuedNow) && active ? (
        <div className="nx-composer-queued" role="status">
          <span>{queuedNow === "changed" ? `You changed this message, so it waits for you. ${sendKey} to send it when ${appName} finishes.`
            : `Your message sends when ${appName} finishes this turn, while this chat is open. You can still edit it.`}</span>
          <button type="button" className="nx-composer-switch" disabled={sending} onClick={() => { setQueued(null); void submit({ raw: true, stopFirst: true }); }}>Stop and send now</button>
          <button type="button" className="nx-composer-switch" onClick={() => setQueued(null)}>Don't send</button>
        </div>
      ) : ["ended-changed", "ended-away"].includes(queuedNow) && threadRead ? (
        <div className="nx-composer-queued" role="status">
          <span>{queuedNow === "ended-changed" ? `${appName} finished while you were changing this message, so it was not sent.`
            : `${appName} finished while this chat was closed, so your message was not sent.`}</span>
          <button type="button" className="nx-composer-switch" disabled={!ready} onClick={() => { setQueued(null); void submit({ raw: true }); }}>Send now</button>
          <button type="button" className="nx-composer-switch" onClick={() => setQueued(null)}>Keep it in the box</button>
        </div>
      ) : null}
      {heldByApp && !isOtherPc(sessionId) ? <ChatMoved key={`moved-${sessionId}`} session={session} appName={appName} /> : null}
      <DraftKeeper at={`draft.${sessionId}`} draft={draft} />
      <form ref={formRef} data-nx-tour="composer" className={`nx-composer${!canSend ? " is-disabled" : ""}${dragging ? " is-drop" : ""}`} onSubmit={event => { event.preventDefault(); pressSend(); }}
        onDragOver={event => { if (canSend && hasFiles(event)) { event.preventDefault(); setDragging(true); } }}
        onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false); }}
        onDrop={event => { if (!hasFiles(event)) return; event.preventDefault(); setDragging(false); if (canSend) addFiles(event.dataTransfer.files); }}>
        {slashOpen ? <NxSlashMenu commands={slashList} active={Math.min(slashActive, Math.max(0, slashList.length - 1))} used={Boolean(slashUsage && Object.keys(slashUsage).length)}
          onHover={setSlashActive} onPick={slashPick} /> : null}
        {themeSlash.row}
        <NxDraftTools key={sessionId} draft={draft} setDraft={setDraftTo} project={isOtherPc(sessionId) ? "" : session?.cwd} />
        <AttachmentTray images={images} disabled={sending} onRemove={id => setImages(current => current.filter(image => image.id !== id))} />
        <FileTray files={files} disabled={sending} onRemove={id => setFiles(current => current.filter(file => file.id !== id))} />
        <DictationStrip dictation={dictation} />
        <TalkStrip talk={talk} />
        <DraftTextarea inputRef={input} data-neyvia-draft-key={`nx.draft.${sessionId}`} rows={1} value={draft} onChange={event => { local.set(`draft.${sessionId}`, event.target.value); setDraft(event.target.value); if (accessAsk === "before") setAccessAsk(null); }} onKeyDown={onKeyDown} onPaste={onPaste}
          aria-label={`Message ${appName}`} aria-autocomplete="list" aria-controls={themeSlash.open ? PICKER_ROW_ID : slashOpen ? "nx-slash-list" : undefined}
          aria-activedescendant={themeSlash.open ? themeSlash.activeId : slashOpen && slashList.length ? `nx-slash-${slashList[Math.min(slashActive, slashList.length - 1)].id}` : undefined} enterKeyHint={touchKeyboard ? "enter" : "send"} autoCapitalize="sentences" autoCorrect="on"
          placeholder={workflowOn ? (drafting ? "Making the routine…" : "Describe the job; Neyvia makes it a routine you can run again") : autopilotOn ? (autopilotBusy ? "Autopilot is working on this chat's last list…" : "Give Autopilot a few things to get done") : setupApp ? "Draft a reply to send after setup" : !canSend ? (capabilities.reason ? "You can't send from here right now" : `${appName} can't be continued from this device.`) : branching ? "Continue as a branch: your message starts a new chat with the whole history" : question ? "Type your answer, or pick one above" : request ? "Answer the question above first" : relayToApp ? "Message this chat in the Codex app…" : canSteer ? `Steer ${appName} while it works…` : active ? "Write your next message…" : placeholder || `Message ${appName}, or type / for commands`} />
        <DictationGhost dictation={dictation} />
        <div className="nx-composer-bar">
          <div className="nx-composer-left">
            <PlusMenu disabled={!canSend} imagesUnavailable={session && !capabilities.images ? blocker?.reason : ""}
              onOpenTools={() => { setCloudOpen(false); setToolsOpen(true); }} onAttach={() => attachRef.current?.click()} onTalk={talkModeAllowed() && !talk.on ? startTalk : null}
              onOrchestrate={onOrchestrate}
              extraActions={[...(autopilotAllowed ? [{ label: autopilotMode.on ? "Turn off Autopilot" : "Run a task list with Autopilot", icon: ListChecks, description: "Autopilot works through a list of tasks and checks each one.", run: () => setAutopilotMode({ on: !autopilotMode.on }), disabled: active || sending }] : []),
                ...(workflowAllowed && !autopilotOn ? [{ label: workflowMode.on ? "Cancel making a routine" : "Make a routine", icon: Repeat2, description: "Save a job you repeat as steps you can run again.", run: () => setWorkflowMode({ on: !workflowMode.on }), disabled: active || sending }] : []),
                { label: "Send to the cloud", icon: CloudUpload, description: "Codex Cloud works on it from your pushed branch while you go on here.", run: () => { setToolsOpen(false); setCloudOpen(true); } }]} />
            <AttachButton hidden disabled={!canSend} onFiles={addFiles} inputRef={attachRef} />
            <MicButton dictation={dictation} disabled={!canSend} words />
            {talk.on ? <TalkButton talk={talk} disabled={!canSend} /> : null}
          </div>
          <div className="nx-composer-setup">
          {phone ? null : <ChatDestination key={sessionId} session={session} run={run} />}
          <NxRunChip session={session} run={run} app={app} models={models} model={modelValue} effort={choice.effort || null} {...timeOptions(app, choice)} modes={modes} permission={shownPermission}>
            {phone ? <ChatDestination key={sessionId} session={session} run={run} menu /> : null}
            {autopilotOn ? <RunSetting name="What Autopilot may do"><AutopilotScope value={autopilotMode.scope} disabled={sending || autopilotBusy} onChange={scope => setAutopilotMode({ scope })} /></RunSetting> : null}
            <ComposerSettings app={app} otherComputer={otherComputer} models={models} loading={!providerOptions} model={modelValue} effort={choice.effort || null}
              {...timeOptions(app, choice)}
              billing={capabilities.billing} note={billingNote(providerOptions, transport)} onChange={updateChoice}
              modes={modes} permission={shownPermission} transports={transports} transport={transport}
              modelChoice={capabilities.model_choice !== false} permissionChoice={Boolean(capabilities.permission_choice)}>
              {!otherComputer ? <JudgeChatSetting sessionId={sessionId} /> : null}
              {!otherComputer ? <RunSetting name="While you write">
                <RunSwitch on={amplifyMode !== "off"} onChange={on => setAmplifyMode(on ? "auto" : "off")} label="Offer to fix misheard names" hint="Shows a corrected message before it goes, only when it has a fix" />
                <RunSwitch on={prepareOn} onChange={setPrepareOn} label="Get ready while I type" hint="Keeps this chat's agent warm and opens the files you name. Nothing is sent." />
              </RunSetting> : null}
              <ChatViewChoice />
            </ComposerSettings>
            <ContextSetting context={context} usage={run?.usage} run={run} compacting={agentCompacting || compacting} />
          </NxRunChip>
          </div>
          {/* How full the chat is shows here, by name, once it is worth knowing; before that it is a line in the chat's settings. */}
          <ContextRing context={context} usage={run?.usage} run={run} compacting={agentCompacting || compacting} />
          <div className="nx-composer-right">
            {/* Stop sits beside Send while a turn runs, as in Codex; Esc does the same from the box. */}
            {active && run?.canStop !== false ? <button type="button" className="nx-stop-turn" aria-label="Stop" title="Stop this turn (Esc)" onClick={stopNow}><Icon as={Square} size={12} /></button> : null}
            <button type="submit" className={`nx-send${queueOnly ? " is-queue" : ""}`} aria-label={autopilotOn ? "Start Autopilot" : question ? "Send your answer" : canSteer ? "Steer" : canInterrupt ? "Send after this turn" : queueOnly ? "Queue message" : "Send"} title={autopilotOn ? "Start Autopilot (Enter)" : question ? "Send your answer (Enter)" : canSteer ? "Steer the current turn (Enter)" : canInterrupt ? `Send when ${appName} finishes this turn (Enter). Esc stops the turn.` : queueOnly ? `Keep your message for this chat; it can be delivered when ${appName} releases it.` : relayToApp ? "Send into this Codex chat now (Enter)" : active ? `${appName} is working. Esc stops it.` : "Send (Enter)"}
              disabled={!canPress}>
              {sending || dictation.sendsNext ? <Spinner size={13} /> : queueOnly ? "Queue" : <Icon as={ArrowUp} size={16} />}
            </button>
          </div>
        </div>
      </form>
      {/* Model, effort, permission and route as plain text under the box (15 Oct, after Claude Code). */}
      {amplifyAllowed ? (
        <NxAmplifyCard amplifier={amplifier} appName={appName} mode={amplifyMode} onModeChange={setAmplifyMode} sending={sending}
          onSend={amplification => submitRef.current?.({ via: amplification })}
          onSendOriginal={() => void submitRef.current?.({ raw: true })} />
      ) : null}
      {noteText ? <p className="nx-amp-note" role="status">{noteText}</p> : null}
    </div>
  );
}
