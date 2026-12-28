import { CloudSend } from "./NxCloudSessions.jsx";
import { takeSend } from "./nxFirstAsk.js";
import { DraftTextarea } from "./NxDraftTextarea.jsx";
import { ErrorNotice, ErrorRaw } from "./NxErrorNotice.jsx";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, ChevronLeft, CloudUpload, Layers3 } from "lucide-react";

import { NxRunChip } from "./NxRunChip.jsx";
import { NewChatProjectSettings, NewChatSettings } from "./NxNewChatSettings.jsx";
import { ComposerSettings } from "./NxComposerSettings.jsx";
import { timeOptions } from "./nxPersistentTime.js";
import { forgetProviderOptions, prefetchProviderOptions, useProviderOptions } from "./NxComposer.jsx";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { copyDraft, prepareCopy, recentFolders } from "./nxNewChatFolders.js";
import { billingNote, preferredTransport } from "./NxRoutePicker.jsx";
import { SignInCard } from "./NxSignIn.jsx";
import { appLabel } from "./NxSidebar.jsx";
import { callNx } from "./nxApi.js";
import { useOs } from "./nxOsStore.js";
import { refreshSettings } from "./nxSettingsApi.js";
import { newChatApp, newChatDefaults, offeredDefaults } from "./nxNewChatDefaults.js";
import { Button, CloseButton, DraftKeeper, Icon, local, Spinner, touchTyping } from "./nxPrimitives.jsx";
import { addToNewDraft } from "./nxNewDraft.js";
import { InterruptedStart, useInterruptedStarts } from "./NxInterruptedStarts.jsx";
import { appendDraft } from "./nxComposerDrafts.js";
import { loadList, startSession, useNx, waitForRunSession } from "./nxStore.js";
import { DictationGhost, DictationStrip, MicButton, useTextareaDictation } from "./NxDictation.jsx";
import { AttachButton, AttachmentTray, FileTray, PlusMenu, ToolRunner, attachAny, fileDrafts, imageDrafts, useFileDraft, useImageDraft } from "./NxComposerPlus.jsx";
import { imageBlocker } from "./nxComposerModel.js";
import { NxAccessAsk } from "./NxAccessAsk.jsx";
import { asksPicture, editMode, effectiveAccess, fullMode, isReadOnly, needsWrites, pickedMode, turnAccess } from "./nxAccessModel.js";
import { useDangerMode } from "./NxDangerMode.jsx";
import { PICKER_ROW_ID, useSlashPicker } from "./NxSlashPicker.jsx";
import { useSlashMenu } from "./NxSlashMenu.jsx";
import { chatPickers, pickerCommands, screenCommands, useLookPickers } from "./nxSlashPickers.jsx";
import { NxDraftTools, draftCommands } from "./NxDraftTools.jsx";
import { draftTool } from "./nxDraftTools.js";
import { noticeWords } from "./nxErrorModel.js";

import { MAC_Q6_ROUTE } from "./nxModelLabel.js";
import { ParallelNotice, sourceInChat, useParallelDrafts } from "./NxDraftTools.jsx";

const APPS = [
  { app: "neyvia", mark: "neyvia" },
  { app: "claude-code", mark: "claude" },
  { app: "codex", mark: "codex" },
  { app: "opencode", mark: "opencode" },
];

// The first message carries images and files like any later one; they wait here (in memory) until the chat starts.
const DRAFT = "new-chat";

export function NxNewChat({ phone, onBack, onStarted, compact = false }) {
  const sessions = useNx(state => state.sessions);
  const sources = useNx(state => state.list.sources);
  const available = useMemo(() => sources?.length
    ? sources.map(source => ({ ...source, available: source.canStart ?? source.available, mark: source.app === "claude-code" ? "claude" : source.app }))
    : APPS, [sources]);
  const folders = useMemo(() => recentFolders(sessions), [sessions]);
  const [app, setApp] = useState(() => local.get("new.app", "neyvia"));
  const [folder, setFolder] = useState(() => {
    const preset = local.get("new.folderOnce", null);
    local.set("new.folderOnce", null);
    return preset || (local.get("new.worktree", null)?.on ? local.get("new.folder", null) : null);
  });
  const policy = useOs(state => state.prefs?.settings?.newChatFolder);
  const [folderMode, setFolderMode] = useState(null);
  const [routeVersion, setRouteVersion] = useState(0);
  const connection = useNx(state => state.connection);
  const touchKeyboard = useMemo(touchTyping, []);
  const routeId = useRef(null);
  if (!routeId.current) routeId.current = globalThis.crypto.randomUUID();
  const [destination, setDestination] = useState(null);
  const [worktree, setWorktree] = useState(() => copyDraft(local.get("new.worktree", null), folder));
  const [worktreeJob, setWorktreeJob] = useState(() => local.get("new.worktreeJob", null));
  // Open when a worktree is already asked for (the chat's "New chat in a worktree"), so its branch name shows.
  const [envOpen, setEnvOpen] = useState(worktree.on);
  const branchName = useRef(null);
  const [draft, setDraft] = useState(() => local.get("draft.new", ""));
  const starts = useInterruptedStarts({ app, draft, folder, folderMode, branch: worktree.on ? worktree.branch.trim() : "", setFolder, setFolderMode });
  const destinationId = starts.retry?.start.routeId || routeId.current;
  // A private or explicitly chosen folder does not change with the words.
  // Keep it ready while typing, including an immediate Enter on a quick question.
  const routeMessage = !folder?.path && (folderMode || policy?.mode) !== "none" ? draft : "";
  const routeKey = JSON.stringify([app, folder?.path, folderMode, policy, routeMessage, routeVersion, destinationId]);
  const destinationReady = destination?.key === routeKey && !destination.error;
  // The last answer for this agent and folder, kept on this device: shown while new words are checked and on the next
  // visit, so the line never blinks to a placeholder. Starting still waits for this exact draft's own answer.
  const placeKey = JSON.stringify([app, folder?.path || "", folderMode || ""]);
  const knownPlace = destinationReady ? destination : local.get("new.places", {})[placeKey] || null;
  // The destination is checked against the words, 250 ms after the last key and one round trip later. An Enter that
  // lands before that answer used to be dropped silently, so on Home the first Enter did nothing and only a second one
  // sent (11 Dec). Now that Enter waits here for this exact draft's destination, asks for it at once, then starts.
  const [sendWaiting, setSendWaiting] = useState(null);
  // The person's own choices and words, without the folder rule still being read: that one arriving is no reason to drop an Enter.
  const sendKey = JSON.stringify([app, folder?.path, folderMode, draft, destinationId]);
  const waitingNow = sendWaiting === sendKey;
  useEffect(() => { if (!policy) void refreshSettings().catch(() => {}); }, [policy]);
  useEffect(() => {
    if (!policy) return;
    if (destination?.key === routeKey) return; // already answered for these words
    let alive = true;
    const timer = setTimeout(() => {
      callNx("connected_folder_route_command", { app, cwd: folder?.path || "", mode: folderMode || policy.mode,
        message: routeMessage.trim(), requestId: destinationId })
        .then(route => {
          if (!alive) return;
          setDestination({ ...route, key: routeKey });
          const { [placeKey]: _, ...others } = local.get("new.places", {});
          local.set("new.places", { [placeKey]: { name: route.name, reason: route.reason, path: route.path, private: Boolean(route.private) },
            ...Object.fromEntries(Object.entries(others).slice(0, 19)) });
        })
        .catch(error => { if (alive) setDestination({ key: routeKey, error: error?.message || "The destination could not be checked.", away: error?.code === "network" }); });
    }, waitingNow ? 0 : 250);
    return () => { alive = false; clearTimeout(timer); };
  }, [routeKey, waitingNow, destination === null]); // eslint-disable-line react-hooks/exhaustive-deps
  const lookPickers = useLookPickers();
  const [choice, setChoice] = useState(() => {
    const saved = local.get("draft.new.persistent", null);
    return saved?.app === app && saved.effort === "persistent"
      ? { model: saved.model, effort: saved.effort, ...timeOptions(app, saved) } : newChatDefaults(app);
  });
  // Settings > Basics says what a new chat starts with; a change there shows here at once.
  useEffect(() => {
    const onDefaults = () => { setApp(newChatApp()); setChoice(newChatDefaults(newChatApp())); };
    window.addEventListener("nx:new-chat-defaults", onDefaults);
    return () => window.removeEventListener("nx:new-chat-defaults", onDefaults);
  }, []);
  useEffect(() => {
    // Keep an unsent limit across reloads. Permission and transport choices stay ephemeral.
    local.set("draft.new.persistent", ["codex", "neyvia"].includes(app) && choice.effort === "persistent"
      ? { app, model: choice.model, effort: choice.effort, ...timeOptions(app, choice) } : null);
  }, [app, choice]);
  // Danger mode makes Full access the default for every chat. The chip already shows it, so the first turn must
  // start with it too, the way NxComposer sends later turns (6 Nov: it said Full access but started Read only).
  const dangerOn = useDangerMode();
  // What a new chat will start with: the picked access, else Full access while the owner's switch is on. The chip says
  // that up front; with the real Native options loaded it read "Access set by the agent" though Full access was sent.
  const [state, setState] = useState({ busy: false, error: "" });
  // A Read only start whose words ask for saved files waits on one choice instead of failing quietly (M16).
  const [accessAsk, setAccessAsk] = useState(false);
  const changeWorktree = next => {
    setWorktree(next);
    setState(current => ({ ...current, error: "" }));
  };
  const chooseNoFolder = () => {
    setFolder(null);
    setFolderMode("none");
    local.set("new.folder", null);
    changeWorktree({ on: false, branch: "" });
  };
  const [images, setImages] = useImageDraft(DRAFT);
  const [files, setFiles] = useFileDraft(DRAFT);
  const [notice, setNotice] = useState("");
  const [toolsOpen, setToolsOpen] = useState(false);
  const [cloudOpen, setCloudOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const attachRef = useRef(null);
  const input = useRef(null);
  const mounted = useRef(true);
  const formRef = useRef(null);
  const startRef = useRef(null);
  const pressRef = useRef(null);
  const dictation = useTextareaDictation({ inputRef: input, setText: setDraft, containerRef: formRef, kind: "new-chat", onSend: () => pressRef.current?.() });
  const [authVersion, setAuthVersion] = useState(0);
  const options = useProviderOptions(app, null, authVersion);
  useEffect(() => { if (options) setChoice(current => offeredDefaults(current, options)); }, [options]);
  const isGit = Boolean(worktree.on || folder?.isGit || folder?.branch || folder?.github);
  const transports = app === "claude-code" && options?.transports?.length ? options.transports : null;
  const transport = transports ? (choice.transport || preferredTransport(transports)) : null;
  // Catalog transports explicitly report attachment support; existing native sources retain theirs.
  const blocker = imageBlocker({ app, appName: appLabel(app), capabilities: options?.capabilities || { images: true }, transport, transports,
    model: (options?.models || []).find(model => model.id === choice.model) });
  const imagesBlocked = images.length > 0 && Boolean(blocker);
  // The agent's access modes come first: until they are known, a start could not tell it would run Read only.
  const noProjectReason = destination?.private && options?.noProject?.available === false ? options.noProject.reason : "";
  const automatic = dangerOn ? fullMode(options?.permissionModes) : null;
  const shownPermission = pickedMode(choice.permission) || automatic;
  const mac = app === "neyvia" && Boolean(options?.models?.some(m => m.id === MAC_Q6_ROUTE));
  const localQ6 = mac && choice.model === MAC_Q6_ROUTE;
  const parallel = useParallelDrafts({ draft, current: mac, local: localQ6, low: choice.effort === "low",
    readOnly: effectiveAccess(shownPermission, options?.permissionModes || []) === "read-only",
    project: worktree.on || Boolean(folder?.path) || (destinationReady && !destination?.private),
    attached: images.length + files.length > 0 });
  const ready = !parallel?.issue && !draftTool(draft) && destinationReady && !noProjectReason && Boolean(draft.trim() || images.length || files.length) && !state.busy && !imagesBlocked && Boolean(options) && available.find(entry => entry.app === app)?.available !== false;
  const addFiles = picked => { void attachAny(picked, DRAFT).then(text => { if (mounted.current) setNotice(text); }); };
  const hasFiles = event => [...(event.dataTransfer?.types || [])].includes("Files");
  const onPaste = event => {
    const pasted = [...(event.clipboardData?.files || [])];
    if (!pasted.length) return;
    if (!event.clipboardData.getData("text/plain")) event.preventDefault();
    addFiles(pasted);
  };

  useEffect(() => {
    if (sources?.length && !available.some(entry => entry.app === app)) {
      setApp("neyvia");
    }
  }, [available, app, sources]);
  // Every agent's models load in the background, so switching agent never waits on a first slow answer (Claude Code's takes seconds).
  // Only once the chat list is in: asked at the same time, they delay the first screen by several seconds.
  const listIn = useNx(state => state.list.status === "ready" || state.list.status === "error");
  useEffect(() => { if (listIn) prefetchProviderOptions(available.filter(entry => entry.available !== false).map(entry => entry.app)); }, [available, listIn]);
  useLayoutEffect(() => {
    const element = input.current;
    if (!element) return undefined;
    // Measured again when the box gets its width: behind a page it has none, and every word would take a line of its own.
    let width = -1;
    const fit = () => {
      if (!element.clientWidth || element.clientWidth === width) return;
      width = element.clientWidth;
      element.style.height = "0px";
      element.style.height = `${Math.min(element.scrollHeight, 280)}px`;
    };
    fit();
    // Resizing the observed box during notification can discard a later
    // measurement in WebKit. Keep the initial fit synchronous on typing.
    let frame = null;
    const observer = new ResizeObserver(() => {
      if (frame !== null || element.clientWidth === width) return;
      frame = requestAnimationFrame(() => { frame = null; fit(); });
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [draft]);
  // The caret goes after the words that wait here, or what is typed next would land in front of them.
  useEffect(() => { const box = input.current; if (!compact && box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); } }, [compact]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    local.set("new.worktree", worktree.on ? { ...worktree, sourcePath: folder?.path } : null);
    if (worktree.on && folder?.path) local.set("new.folder", folder);
  }, [worktree, folder]);
  const saveJob = job => { local.set("new.worktreeJob", job); if (mounted.current) setWorktreeJob(job); };
  useEffect(() => {
    if (!worktreeJob?.jobId || !["queued", "running"].includes(worktreeJob.status) || state.busy) return;
    let alive = true, timer;
    const poll = async () => {
      try {
        const next = await callNx("connected_folder_worktree_command", { jobId: worktreeJob.jobId });
        if (!alive) return;
        saveJob({ ...next, sourcePath: worktreeJob.sourcePath });
        if (!["queued", "running"].includes(next.status)) return;
      } catch { /* Keep the durable job visible through a temporary disconnect. */ }
      if (alive) timer = setTimeout(poll, 1000);
    };
    void poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [worktreeJob?.jobId, state.busy]);

  const start = async ({ accessChecked = false, permission: picked = null } = {}) => {
    if (starts.received) return;
    if (draftTool(draft) || parallel?.issue) return;
    const message = draft.trim();
    if (!(message || images.length || files.length) || state.busy || imagesBlocked || noProjectReason) return;
    // Still being checked (the destination for these words, or the agent's options): keep this Enter and start the
    // moment both are known. A check that failed is asked again: its old answer goes first, or it would end the wait at once.
    if (!options || !destinationReady) {
      if (destination?.key === routeKey && destination.error) setDestination(null);
      setState(current => (current.error ? { ...current, error: "" } : current));
      setSendWaiting(sendKey);
      return;
    }
    setSendWaiting(null);
    const modes = options?.permissionModes || [];
    const permission = picked || shownPermission;
    const codeOnly = localQ6 && choice.effort === "low" && destination?.private && !folder?.path && !worktree.on
      && !images.length && !files.length && isReadOnly(effectiveAccess(permission, modes)) && sourceInChat(message);
    // A picture needs Full access in a Neyvia or Claude Code chat (Codex draws its own): "Allow edits" would not do.
    if (!parallel && !accessChecked && app !== "codex" && fullMode(modes) && !/full|bypass|danger/i.test(effectiveAccess(permission, modes)) && asksPicture(message)) { setAccessAsk("picture"); return; }
    if (!parallel && !codeOnly && !accessChecked && modes.length && isReadOnly(effectiveAccess(permission, modes)) && editMode(modes) && needsWrites(message)) { setAccessAsk(true); return; }
    setAccessAsk(false);
    const sentImages = new Set(images.map(image => image.id)), sentFiles = new Set(files.map(file => file.id));
    if (worktree.on && !worktree.branch.trim()) {
      branchName.current?.focus();
      setState({ busy: false, error: "Name the new branch for the separate working copy." });
      return;
    }
    setState({ busy: true, error: "" });
    local.set("new.app", app);
    local.set("new.folder", folder);
    let kept;
    try {
      let cwd = folder?.path || "";
      if (worktree.on && !folder?.path) throw new Error("Choose a project folder before making a worktree, or turn the separate working copy off to chat without a project.");
      if (worktree.on) {
        cwd = await prepareCopy(folder.path, worktree.branch.trim(), worktreeJob,
          args => callNx("connected_folder_worktree_command", args), saveJob);
      }
      const run = await startSession(app, cwd, message, {
        model: choice.model || null, effort: choice.effort || null, transport,
        ...timeOptions(app, choice),
        ...(parallel ? { permission_mode: "read-only", effort: "low", routing: "off" } : turnAccess(picked || choice.permission, automatic)),
        ...(!worktree.on ? { folderMode: folderMode || policy.mode, folderRouteId: destinationId, folderExpectedPath: destination.path } : {}),
        ...(images.length ? { images: images.map(({ mime, data, name }) => ({ mime, data, name })) } : {}),
        ...(files.length ? { files: files.map(({ name, data }) => ({ name, data })) } : {}),
      }, requestId => { kept = starts.keep(requestId, message, images.length + files.length, destinationId); });
      starts.settle(kept);
      kept = null;
      // Only a successful start consumes the requested copy. A refusal must
      // never send the next attempt back to the original project.
      if (worktree.on) {
        local.set("new.worktree", null);
        setWorktree({ on: false, branch: "" });
        saveJob(null);
      }
      imageDrafts.update(DRAFT, current => current.filter(image => !sentImages.has(image.id)));
      fileDrafts.update(DRAFT, current => current.filter(file => !sentFiles.has(file.id)));
      // Text written during checkout belongs to the next message.
      setDraft(current => current.trim() === message ? "" : current);
      routeId.current = globalThis.crypto.randomUUID();
      if (local.get("draft.new", "").trim() === message) local.set("draft.new", null);
      // A Neyvia run names its chat a moment after it starts; open it as soon as it does.
      const sessionId = run?.sessionId || await waitForRunSession(run?.runId || run?.run?.runId);
      // Open the chat now; the full chat list (slow on a PC with many chats) catches up behind it.
      void loadList({ fresh: true });
      if (sessionId) {
        // The access picked here is this chat's. Full access from Danger mode is not: it ends with that switch.
        local.set(`choice.${sessionId}`, { model: choice.model || null, effort: choice.effort || null, permission: picked || choice.permission || null, transport, ...timeOptions(app, choice) });
        local.set("draft.new.persistent", null);
        if (mounted.current) onStarted(sessionId);
      }
      setState({ busy: false, error: "" });
    } catch (failure) {
      starts.settle(kept, failure);
      setState({ busy: false, error: failure?.message || "The chat couldn't be started.", away: failure?.code === "network" });
      if (failure?.code === "folder_exists") routeId.current = globalThis.crypto.randomUUID();
      setRouteVersion(value => value + 1); // busy matches and disconnected previews get a fresh destination before retry
    }
  };

  // Lost contact is no longer true once the PC answers again. The words stay here; nothing is sent by itself.
  useEffect(() => {
    if (connection !== "live") return;
    setState(current => (current.away ? { busy: false, error: "" } : current));
    setDestination(current => (current?.away ? null : current));
  }, [connection]);
  startRef.current = start;
  useEffect(() => {
    if (!sendWaiting) return;
    // New words after the Enter mean the person is still writing: drop the wait rather than send half a thought.
    if (sendWaiting !== sendKey) { setSendWaiting(null); return; }
    if (destination?.key !== routeKey || !options) return;
    setSendWaiting(null);
    if (!destination.error) void startRef.current?.();
  }, [sendWaiting, sendKey, routeKey, destination, options]);
  // Slash pickers and the "/" menu, as inside a chat: "/theme", "/model", "/access"… open a row; "/" lists them all.
  const setDraftTo = text => { local.set("draft.new", text || null); setDraft(text); };
  // Setup's one tap (nxFirstAsk) sends its words from here, so they pass the same checks as typed ones. Words of the
  // person's own already in the box are left alone, and then nothing is sent.
  const [autoSend, setAutoSend] = useState("");
  useEffect(() => {
    if (compact) return undefined;
    const take = () => {
      const text = takeSend();
      if (!text) return;
      const next = addToNewDraft(local, text, { suggestion: true, current: input.current?.value });
      setDraft(next);
      if (next.trim() === text) setAutoSend(text);
    };
    take();
    window.addEventListener("nx:send-new", take);
    return () => window.removeEventListener("nx:send-new", take);
  }, [compact]);
  useEffect(() => {
    if (!autoSend || draft.trim() !== autoSend) return;
    setAutoSend("");
    void startRef.current?.();
  }, [autoSend, draft]);
  // Home's first jobs put their words here, ready to change; nothing is sent.
  useEffect(() => {
    const take = event => {
      setDraft(addToNewDraft(local, String(event.detail || ""), { suggestion: true, current: input.current?.value }));
      requestAnimationFrame(() => { const box = input.current; if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); } });
    };
    window.addEventListener("nx:draft-new", take);
    return () => window.removeEventListener("nx:draft-new", take);
  }, []);
  const writeDraft = text => {
    setDraftTo(text); setAccessAsk(false); setState(current => ({ ...current, error: "" }));
    requestAnimationFrame(() => input.current?.focus());
  };
  const parallelAction = { name: "parallel", id: "parallel", label: "Parallel drafts", icon: Layers3,
    description: "Write 2–16 independent parts of one reply on this Mac.", run: () => writeDraft("/parallel ") };
  const pickers = [...lookPickers, ...chatPickers({ appName: appLabel(app), models: options?.models || [], model: choice.model || null, effort: choice.effort || null,
    modes: options?.permissionModes || [], permission: shownPermission, onChange: patch => setChoice(current => ({ ...current, ...patch })), loading: !options })];
  const themeSlash = useSlashPicker({ draft, clearDraft: () => setDraftTo(""), pickers });
  const slashMenu = useSlashMenu({ draft, touch: touchKeyboard, blocked: themeSlash.typed, onClear: () => setDraftTo(""), afterPick: () => requestAnimationFrame(() => input.current?.focus()),
    commands: [...(localQ6 ? [parallelAction] : []), ...draftCommands(setDraftTo), ...pickerCommands(pickers, setDraftTo, 0), ...screenCommands({ newChat: false })] });
  // Enter and Send: words still being spoken are written first, and a typed command runs instead of going to the agent.
  const spoken = dictation.busy && Boolean(draft.trim() || dictation.live?.stable || dictation.live?.provisional);
  const checkFailed = destination?.key === routeKey && Boolean(destination.error) && !state.busy && Boolean(draft.trim() || images.length || files.length);
  const canPress = !dictation.sendsNext && (spoken || (!starts.received && (themeSlash.canPress || Boolean(slashMenu.typed) || ready || checkFailed)));
  const pressSend = () => {
    if (dictation.busy) { if (spoken) dictation.finishAndSend(); return; }
    if (!themeSlash.press() && !slashMenu.runTyped()) void start();
  };
  pressRef.current = pressSend;
  return (
    <div className={`nx-new${compact ? ' is-overview' : ''}`}>
      {/* On a phone this is the only way back to where you came from. */}
      {!compact ? <header className="nx-head is-bare">
        {onBack ? <Button size="sm" variant="ghost" icon={ChevronLeft} onClick={onBack}>Back</Button> : null}
      </header> : null}
      <div className="nx-new-body nx-scroll">
        <div className="nx-new-col">
          {!compact ? <h1 className="nx-new-title">What should be finished when you come back?</h1> : null}

          {worktree.on ? <div className="nx-branch-draft">
            <label>New branch name
              <input ref={branchName} className="nx-input is-mono" value={worktree.branch} placeholder="e.g. harbour-notes"
                autoCapitalize="none" autoCorrect="off" spellCheck={false} disabled={state.busy}
                onChange={event => changeWorktree({ ...worktree, branch: event.target.value })}
                onKeyDown={event => { if (event.key === "Enter" && !event.nativeEvent.isComposing) { event.preventDefault(); input.current?.focus(); } }} />
            </label>
            <Button size="sm" variant="ghost" disabled={state.busy} onClick={() => changeWorktree({ on: false, branch: "" })}>Use original folder</Button>
          </div> : null}
          {worktree.on && worktreeJob?.sourcePath === folder?.path && worktreeJob?.branch === worktree.branch.trim() ? <div className="nx-worktree-progress" role="status" aria-live="polite">
            <span>{worktreeJob.error || worktreeJob.message || "Preparing worktree"}{worktreeJob.progress != null ? ` · ${worktreeJob.progress}%` : "…"}</span>
            {["queued", "running"].includes(worktreeJob.status) ? <><progress max="100" value={worktreeJob.progress ?? undefined} aria-label="Worktree checkout" /><small>Runs in the background. You can keep writing or open another chat.</small></> : null}
          </div> : null}

          <CloudSend cwd={folder?.path} open={cloudOpen} onClose={() => setCloudOpen(false)}
            folderChoice={<NxFolderPicker compact value={folder} recent={folders} title="Choose a folder" onChange={next => { setFolder(next); changeWorktree({ on: false, branch: "" }); }} />} />
          {toolsOpen ? <ToolRunner session={folder?.path ? { cwd: folder.path } : null} appName={appLabel(app)} onClose={() => setToolsOpen(false)} /> : null}
          {notice ? (
            <div className="nx-composer-error" role="alert">
              <span>{notice}</span>
              <CloseButton size="xs" label="Dismiss" onClick={() => setNotice("")} />
            </div>
          ) : null}
          <DraftKeeper at="draft.new" draft={draft} />
          {!state.busy ? starts.rows.map(row => <InterruptedStart key={row.id} row={row} draft={draft} remove={starts.remove}
            restore={text => writeDraft(appendDraft(draft, text))}
            open={(id, inBox) => { if (inBox) setDraftTo(""); onStarted(id); }} />) : null}
          {!state.busy ? <ParallelNotice plan={parallel} update={writeDraft} /> : null}
          {imagesBlocked ? <div className="nx-composer-error is-warn" role="alert"><span>{blocker.reason}</span></div> : null}
          {noProjectReason ? <p className="nx-notice" role="status">{noProjectReason}</p> : null}
          {/* While contact is lost the notice at the top already says so; this one is for a folder the PC refused. */}
          {destination?.key === routeKey && destination.error && !(destination.away && connection !== "live") ? <div className="nx-composer-error" role="alert"><span>{noticeWords(destination.error)}<ErrorRaw error={destination.error} /></span>
            <button type="button" className="nx-composer-switch" onClick={() => setRouteVersion(value => value + 1)}>Check the folder again</button></div> : null}
          <form ref={formRef} data-nx-tour="composer" className={`nx-composer is-hero${dragging ? " is-drop" : ""}`} onSubmit={event => { event.preventDefault(); pressSend(); }}
            onDragOver={event => { if (hasFiles(event)) { event.preventDefault(); setDragging(true); } }}
            onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false); }}
            onDrop={event => { if (!hasFiles(event)) return; event.preventDefault(); setDragging(false); addFiles(event.dataTransfer.files); }}>
            <AttachmentTray images={images} disabled={state.busy} onRemove={id => setImages(current => current.filter(image => image.id !== id))} />
            <FileTray files={files} disabled={state.busy} onRemove={id => setFiles(current => current.filter(file => file.id !== id))} />
            <DictationStrip dictation={dictation} />
            {slashMenu.menu}
            {themeSlash.row}
            <NxDraftTools draft={draft} setDraft={setDraftTo} project={folder?.path} />
            <DraftTextarea inputRef={input} data-neyvia-draft-key="nx.draft.new" rows={3} value={draft} placeholder="Describe the outcome you want, or type / for commands" aria-label="First message" aria-autocomplete="list" aria-controls={themeSlash.open ? PICKER_ROW_ID : slashMenu.open ? "nx-slash-list" : undefined} aria-activedescendant={themeSlash.activeId || slashMenu.activeId}
              onChange={event => { local.set("draft.new", event.target.value); setDraft(event.target.value); setAccessAsk(false); }} onPaste={onPaste}
              onKeyDown={event => { if (themeSlash.onKeyDown(event) || slashMenu.onKeyDown(event)) return; if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !touchKeyboard) { event.preventDefault(); pressSend(); } }} enterKeyHint={touchKeyboard ? "enter" : "send"} />
            <DictationGhost dictation={dictation} />
            <div className="nx-composer-bar">
              <div className="nx-composer-left">
                <PlusMenu disabled={state.busy} imagesUnavailable={blocker?.reason || ""}
                  onOpenTools={() => { setCloudOpen(false); setToolsOpen(true); }} onAttach={() => attachRef.current?.click()}
                  extraActions={[
                    ...(localQ6 && !parallel ? [{ ...parallelAction, run: () => writeDraft("/parallel " + draft) }] : []),
                    { label: "Send to the cloud", icon: CloudUpload, description: "Codex Cloud works on it from your pushed branch while you go on here.", run: () => { setToolsOpen(false); setCloudOpen(true); } }]} />
                <AttachButton hidden disabled={state.busy} onFiles={addFiles} inputRef={attachRef} />
                <MicButton dictation={dictation} words />
              </div>
              {/* Where it runs and what runs it, on the box they configure. Enter in one of their fields never sends the message. */}
              <div className="nx-composer-setup" onKeyDown={event => { if (event.key === "Enter" && event.target.matches("input") && event.target.form === event.currentTarget.closest("form")) event.preventDefault(); }}>
                <NxFolderPicker compact value={folder || (knownPlace && !knownPlace.private ? knownPlace : null)} recent={folders} title="Choose a folder" noneLabel="No folder" reason={folder ? "" : knownPlace?.reason}
                  noneHint="This chat gets its own private folder for files" hint="Where the agent should work" status={destinationReady ? "ready" : "checking"}
                  onNone={chooseNoFolder}
                  onReset={folder || folderMode ? () => { setFolder(null); setFolderMode(null); changeWorktree({ on: false, branch: "" }); } : null}
                  onChange={next => { setFolder(next); changeWorktree({ on: false, branch: "" }); }} />
                <NxRunChip app={app} models={options?.models || []} model={choice.model} effort={choice.effort} {...timeOptions(app, choice)} modes={options?.permissionModes || []} permission={shownPermission}>
                  <NewChatSettings available={available} app={app} onApp={next => { setApp(next); setChoice(newChatDefaults(next)); }} onSetUp={() => setAuthVersion(value => value + 1)} />
                  <ComposerSettings app={app} models={options?.models || []} loading={!options} unavailable={options?.unavailable} onRetry={() => { forgetProviderOptions(app); setAuthVersion(value => value + 1); }} model={choice.model || null} effort={choice.effort || null}
                    {...timeOptions(app, choice)}
                    billing={app === "claude-code" ? "agent-sdk-credits" : null} note={billingNote(transports ? options : null, transport)}
                    modes={options?.permissionModes || []} permission={shownPermission} transports={transports} transport={transport}
                    onChange={patch => setChoice(current => ({ ...current, ...patch }))}>
                    <NewChatProjectSettings app={app} folder={folder} isGit={isGit} worktree={worktree} setWorktree={changeWorktree}
                      envOpen={envOpen} setEnvOpen={setEnvOpen} onFolderPolicy={() => { setFolder(null); setFolderMode(null); changeWorktree({ on: false, branch: "" }); }} />
                  </ComposerSettings>
                </NxRunChip>
              </div>
              <div className="nx-composer-right">
                <button type="submit" className="nx-send" aria-label="Start chat" title="Start chat (Enter)" disabled={!canPress}>
                  {state.busy || waitingNow || dictation.sendsNext ? <Spinner size={13} /> : <Icon as={ArrowUp} size={16} />}
                </button>
              </div>
            </div>
          </form>
          {accessAsk === "picture" ? (
            <NxAccessAsk text="Making a picture needs Full access, which also lets this chat run commands on this computer. Turn it on for this chat?" busy={state.busy}
              allowLabel="Full access and start" keepLabel="Start without it"
              onAllow={() => { const permission = fullMode(options?.permissionModes || []); setChoice(current => ({ ...current, permission })); void start({ accessChecked: true, permission }); }}
              onKeep={() => void start({ accessChecked: true })} />
          ) : accessAsk ? (
            <NxAccessAsk text="This needs to save files. Allow edits for this chat?" busy={state.busy}
              allowLabel="Allow edits and start" keepLabel="Start read only"
              onAllow={() => { const permission = editMode(options?.permissionModes || []); setChoice(current => ({ ...current, permission })); void start({ accessChecked: true, permission }); }}
              onKeep={() => void start({ accessChecked: true })} />
          ) : null}
          {state.error ? <p className="nx-new-error" role="alert">{(<ErrorNotice error={state.error} />)}</p> : null}
          {app !== "neyvia" ? (
            <SignInCard app={app} auth={options?.auth} onSignedIn={() => { forgetProviderOptions(app); setAuthVersion(value => value + 1); }} />
          ) : null}
        </div>
      </div>
    </div>
  );
}
