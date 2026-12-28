import { ErrorNotice, ErrorSummary } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { CalendarDays, Columns2, FolderCog, FolderOpen, Lightbulb, MessageSquarePlus, MessageSquareQuote, NotebookPen, Pin, PinOff, Plus, SearchX, Trash2, Users, TriangleAlert } from "lucide-react";

import "./nxDocs.css";
import NeyviaMessageBody from "../NeyviaMessageBody.jsx";
import { DictationGhost, DictationStrip, MicButton, useTextareaDictation } from "./NxDictation.jsx";
import { Button, local, Segmented } from "./nxPrimitives.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Find, Fold, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { atOnce, keptNotice } from "./nxAtOnce.js";
import { when } from "./nxWhen.js";
import { binName } from "./nxMachine.js";
import { os, useOs } from "./nxOsStore.js";
import { filesCall, joinPath, notesCall, sendToChat } from "./nxDocsApi.js";
import { dropPage, dropWords, fileKey, heldFiles, heldPages, heldWords, holdWords, tickTask } from "./nxNotesModel.js";
import { plainSentence } from "./nxErrorModel.js";

// The one notice for the last delete (or change) here: what comes next takes its place.
const NOTE_GONE = "notes-trash";
const NOTE_WAITS = "notes-unsaved";

// Notes: write something down and find it again. Markdown files in a folder (default ~/Neyvia Notes). The app opens on
// the note that was open last, set as a page; a press on the page starts writing in it.
// The bot side (neyvia.notes.*) works on the same files; its changes arrive as
// notes.changed and refresh this screen. Autosave never overwrites a note that
// changed elsewhere: that becomes a choice for the person. Words that are not saved are never dropped on the way to
// another note, out of the app or through a reload: they stay on screen, and on this device (nxNotesModel.js).

const SAVE_DELAY = 700;
const TRY_AGAIN = 4000; // a save that failed: on its own again, without the notice jumping in between
// A new page is only a page until something is written on it: then it becomes a file, named after its first line, so the
// first save gives that line a moment. `lastSave` keeps page id or path -> its last save (null when it failed), so one page
// never becomes two files and two saves of a note follow each other instead of looking like somebody else's change.
const FIRST_LINE_DELAY = 2000;
const lastSave = new Map();
const savedBefore = note => lastSave.get(note.id) || lastSave.get(note.path) || null;
const newest = (a, b) => (Number(a?.modified || 0) > Number(b?.modified || 0) ? a : b);
const samePage = (a, b) => Boolean(a && b) && (a.id ? a.id === b.id : a.path === b.path);
const unsaved = page => Boolean(page.note) && page.draft !== page.saved;
const called = page => (page.note.path ? page.note.title : page.draft.trim().split("\n")[0].replace(/^#+\s*/, "").slice(0, 60) || page.note.title);
const VIEWS = [{ value: "preview", label: "Read" }, { value: "write", label: "Write" }];
const today = () => new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
// New notes that start with something on the page.
const STARTERS = [
  { id: "today", label: "New note for today", icon: CalendarDays, body: () => `# ${today()}\n\n- \n\n#daily\n` },
  { id: "meeting", label: "New meeting note", icon: Users, body: () => `# Meeting, ${today()}\n\n## Who\n- \n\n## Decided\n- \n\n## Next\n- [ ] First step\n\n#meeting\n` },
  { id: "idea", label: "New idea", icon: Lightbulb, body: () => "# \n\nWhat if…\n\nWhy it matters:\n\n#idea\n" },
];
// What was on screen when the app closed, so opening it again shows the same note at once, before the PC answers.
let kept = null;
let goBackTo = null; // the open app's way to a page that was left before it was saved

/** New pages that were written on and never became files (a reload, the app closed): they become files now. The path of the last one. */
async function bringPagesBack(rows, onScreen) {
  let last = "";
  for (const page of heldPages()) {
    if (onScreen() === page.id || await lastSave.get(page.id)) continue; // it saves itself
    // A save sent on the way out may have made the file: then a note holds exactly those words.
    const sizes = [page.body, page.sent].filter(text => text != null).map(text => new TextEncoder().encode(text).length);
    let made = null;
    for (const row of rows.filter(row => sizes.includes(row.size))) {
      const there = await notesCall("read", { path: row.path }).catch(() => null);
      if (there && [page.body, page.sent].includes(there.body)) { made = there; break; }
    }
    if (made?.body !== page.body) made = await notesCall("write", made ? { path: made.path, body: page.body, expectedModified: made.modified } : { body: page.body });
    dropPage(page.id);
    last = made.path;
  }
  return last;
}

export function NxNotesApp({ target, session, nav, onShowChat }) {
  const [list, setList] = useState(() => kept?.list || { status: "loading", notes: [], tags: [], folder: "", exists: true });
  const [query, setQuery] = useState("");
  const [note, setNote] = useState(() => kept?.note || null); // { path, title, modified, pinned, tags, file }, or { id } for a page that is not a file yet
  const [draft, setDraft] = useState(() => kept?.text || "");
  const [saved, setSaved] = useState(() => kept?.saved ?? "");
  const [save, setSave] = useState(() => kept?.save || { status: "idle" }); // idle | saving | saved | error | conflict
  const [view, setView] = useState(() => local.get("notes.view", "preview"));
  const [pane, setPane] = useState(() => (kept && !kept.note ? "list" : "editor")); // beside a chat: the list or the note
  const [folderEdit, setFolderEdit] = useState(null);
  const editor = useRef(null);
  const startTyping = useRef(false);
  const opening = useRef(0); // only the last note asked for may land: a slow read never replaces the page being written
  // Some embedded engines leave a newly mounted controlled textarea empty.
  // Keep the actual editor synchronized with the loaded draft, as File does.
  useLayoutEffect(() => {
    if (editor.current && editor.current.value !== draft) editor.current.value = draft;
    // A new page: the cursor is on it in the same frame it appears.
    if (editor.current && startTyping.current) { startTyping.current = false; editor.current.focus(); }
  }, [draft, note, view, pane]);
  const live = useRef({ note, draft, saved, save });
  live.current = { note, draft, saved, save, list };
  const mounted = useRef(true);
  const sending = useRef(null); // the words of a save still on its way
  const signal = useOs(state => state.appSignals?.notes);
  const dirty = Boolean(note) && draft !== saved;

  const asked = useRef(0); // a slow older search never replaces a newer one
  const loadList = useCallback(async (text = query) => {
    const turn = ++asked.current;
    try {
      const result = await notesCall("list", { query: text });
      if (turn !== asked.current) return;
      setList({ status: "ready", notes: [], tags: [], ...result });
    } catch (error) {
      if (turn !== asked.current) return;
      setList(current => ({ ...current, status: "error", error: error.message }));
    }
  }, [query]);

  useEffect(() => {
    const timer = setTimeout(() => void loadList(query), query ? 200 : 0);
    return () => clearTimeout(timer);
  }, [query, loadList]);

  // What stands in the way of leaving this note: "" once its words are saved, else "conflict" or "error".
  const settle = async () => {
    for (let tries = 0; tries < 3; tries += 1) {
      const page = live.current;
      if (!unsaved(page)) return "";
      if (page.save.status === "conflict") return "conflict";
      const why = await saveNow();
      if (why || live.current.draft === page.draft) return why;
    }
    return ""; // still being written: the last words are kept on this device
  };
  // Left before it was saved: where its words are, and the way back.
  const waitsFor = (page, how) => {
    const left = { note: page.note, text: page.draft, saved: page.saved, save: how };
    os.notify({ id: NOTE_WAITS, level: "warning", message: `Your words in “${called(page)}” are kept, but not saved${how.status === "conflict" ? ": the note changed somewhere else" : " yet"}.`,
      action: { label: "Open", run: () => { if (goBackTo) goBackTo(left); else kept = { ...kept, ...left }; os.openApp("notes", "documents"); } } });
  };
  // A note that needs a choice stays open, with the choice in view.
  const stay = why => {
    setPane("editor");
    os.notify({ id: NOTE_WAITS, level: "warning", message: why === "conflict" ? "Choose which version of this note to keep first." : "This note is not saved yet, so it stays open." });
  };

  // `leave`: go on without saving what is on screen (the person chose the other version, or deleted the note).
  const openNote = useCallback(async (path, { leave = false } = {}) => {
    const ticket = ++opening.current;
    const theirs = leave && live.current.note?.path === path;
    let why = leave ? "" : await settle();
    // A save that keeps failing is no reason to lock the other notes, as long as this device really has the words.
    const left = why === "error" && heldWords(live.current.note)?.body === live.current.draft ? live.current : null;
    if (why && !left) { stay(why); return; }
    try {
      const result = await notesCall("read", { path });
      if (ticket !== opening.current) return;
      if (left && live.current.draft === left.draft) { if (left.note.path === result.path) return; waitsFor(left, { status: "error" }); }
      else if (!leave && unsaved(live.current)) { // written on while the other one was being read
        if (live.current.note.path === result.path) { void saveNow(); return; }
        why = await settle();
        if (why) { stay(why); return; }
        if (ticket !== opening.current) return;
      }
      // Words of this note that never reached the PC come back with it; if the note changed since, the person chooses.
      const held = theirs ? null : heldWords(result);
      const clash = held && held.body !== result.body && held.modified !== result.modified && held.sent !== result.body;
      const read = clash ? { ...result, modified: held.modified } : result; // still written on the older version, also after another reload
      setNote(previous => (previous?.id && previous.path === read.path ? { ...read, id: previous.id } : read));
      setDraft(held ? held.body : result.body); setSaved(result.body);
      setSave(clash ? { status: "conflict", by: "elsewhere" } : { status: "idle" }); setPane("editor");
      setView(local.get("notes.view", "preview"));
      local.set("notes.last", result.path);
    } catch (error) {
      os.notify({ level: "error", message: error.message });
    }
    // saveNow is stable through refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { if (target) void openNote(target); }, [target, openNote]);

  // Open where the person was: a page that never became a file, the note that was open last, else the newest one.
  const started = useRef(Boolean(target || kept?.note));
  const bringing = useRef(null);
  useEffect(() => {
    if (list.status !== "ready") return undefined;
    bringing.current ||= bringPagesBack(list.notes, () => live.current.note?.id).catch(() => "").then(path => { bringing.current = null; if (path) void loadList(); return path; });
    let gone = false;
    void bringing.current.then(back => {
      if (gone || started.current || !back && !list.notes.length) return;
      started.current = true;
      const last = local.get("notes.last", "");
      void openNote(back || (list.notes.find(row => row.path === last) || [...list.notes].sort((a, b) => String(b.changed || "").localeCompare(String(a.changed || "")))[0]).path);
    });
    return () => { gone = true; };
  }, [list, openNote]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    mounted.current = true;
    goBackTo = page => { if (page.note.path) void openNote(page.note.path); else void settle().then(why => { if (why) { stay(why); return; } opening.current += 1; setNote(page.note); setDraft(page.text); setSaved(page.saved); setSave(page.save); setPane("editor"); }); };
    return () => {
      const { note: current, draft: text, saved: base, save: how } = live.current;
      mounted.current = false; goBackTo = null;
      kept = { list: live.current.list, note: current?.path || text.trim() ? current : null, text, saved: base, save: how.status === "saving" ? { status: "idle" } : how };
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Until the PC has them, the words are kept on this device as well.
  useEffect(() => {
    if (!note) return;
    if (dirty) holdWords(note, draft, sending.current); else dropWords(note);
  }, [note, draft, dirty]);

  // Resolves to "" when the words are saved, else to what stands in the way: "conflict" or "error". `page`: a page that is
  // no longer on screen. `leaving`: the browser page may be going away. `asked`: the person pressed for it.
  const saveNow = useCallback(async ({ force = false, asked = false, leaving = false, page = live.current, quiet = false } = {}) => {
    const { note: current, draft: text } = page;
    if (!current || !current.path && !text.trim()) return "";
    const onScreen = () => mounted.current && samePage(live.current.note, current);
    const settled = result => {
      if (result.path && current.id && !current.path) dropPage(current.id); else dropWords(current, text);
      setNote(previous => (samePage(previous, current) ? { ...previous, ...result } : previous));
      if (kept && samePage(kept.note, current)) kept = { ...kept, note: { ...kept.note, ...result }, saved: text, save: { status: "idle" } };
      if (onScreen()) { setSaved(text); setSave({ status: "saved", at: Date.now() }); }
      if (result.created) { local.set("notes.last", result.path); void loadList(""); }
      else setList(previous => ({ ...previous, notes: previous.notes.map(row => (row.path === result.path ? { ...row, ...result } : row)) }));
      return "";
    };
    // A failed save keeps its notice while it tries again.
    if (onScreen()) setSave(previous => (previous.status === "error" && !force && !asked ? previous : { status: "saving" }));
    sending.current = text;
    let file = null;
    try {
      const before = await savedBefore(current);
      file = newest(before, current.path ? current : before);
      const writing = notesCall("write", file ? { path: file.path, body: text, ...(force ? {} : { expectedModified: file.modified }) } : { body: text }, { leaving });
      const outcome = writing.catch(() => null);
      for (const key of [current.id, file?.path]) if (key) lastSave.set(key, outcome);
      return settled(await writing);
    } catch (error) {
      // The same words are there already (sent on the way out, or typed in another window): nothing to choose.
      const there = error.status === 409 && file ? await notesCall("read", { path: file.path }).catch(() => null) : null;
      if (there && there.body === text) { const { body, ...result } = there; return settled(result); }
      const how = error.status === 409 ? { status: "conflict", by: "elsewhere" } : { status: "error", message: error.message };
      if (kept && samePage(kept.note, current)) kept = { ...kept, save: how };
      if (onScreen()) setSave(how); else if (!quiet && !leaving) waitsFor(page, how);
      return how.status;
    } finally { if (sending.current === text) sending.current = null; }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Autosave a moment after typing stops.
  useEffect(() => {
    if (!dirty || save.status === "conflict" || save.status === "saving") return undefined;
    const timer = setTimeout(() => void saveNow(), save.status === "error" ? TRY_AGAIN : note.path || draft.trim().includes("\n") ? SAVE_DELAY : FIRST_LINE_DELAY);
    return () => clearTimeout(timer);
  }, [draft, dirty, save, saveNow]); // eslint-disable-line react-hooks/exhaustive-deps

  // Save before leaving the app or the page. A reload may only say pagehide, and a phone may drop a hidden page without a word.
  useEffect(() => {
    const onLeave = () => { if (unsaved(live.current) && live.current.save.status !== "conflict" && sending.current !== live.current.draft) void saveNow({ leaving: true }); };
    const onHidden = () => { if (document.visibilityState === "hidden") onLeave(); };
    window.addEventListener("beforeunload", onLeave);
    window.addEventListener("pagehide", onLeave);
    document.addEventListener("visibilitychange", onHidden);
    return () => {
      window.removeEventListener("beforeunload", onLeave); window.removeEventListener("pagehide", onLeave); document.removeEventListener("visibilitychange", onHidden);
      if (unsaved(live.current)) void saveNow(); // the app closes, the page stays: a refusal is said in a notice
    };
  }, [saveNow]);

  // A model changed notes: refresh, and reload the open note if nothing in it is unsaved.
  useEffect(() => {
    if (!signal) return;
    void loadList();
    const { note: current, draft: text, saved: base } = live.current;
    if (current && signal.payload?.path === current.path && signal.payload?.op === "write") {
      if (text === base) void openNote(current.path);
      else setSave({ status: "conflict", by: "model" });
    }
    // only on a new signal
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signal?.seq]);

  // An empty page with the cursor on it, at once, whatever is still loading. It becomes a file with the first words, so
  // pressing twice, or pressing and leaving, leaves nothing behind.
  const newNote = (body = "") => {
    if (dirty && save.status === "conflict") { stay("conflict"); return; }
    if (dirty) void saveNow(); // when that is refused, a notice leads back to it
    started.current = true;
    opening.current += 1;
    startTyping.current = true;
    if (!note || note.path || draft !== body) { setNote({ id: crypto.randomUUID(), title: "New note", tags: [] }); setDraft(body); setSaved(body); setSave({ status: "idle" }); }
    setQuery(""); setPane("editor");
    if (view === "preview") setView("write"); else editor.current?.focus();
  };

  const togglePin = async (row = note) => {
    if (!row?.path) return;
    try {
      const result = await notesCall("pin", { path: row.path, pinned: !row.pinned });
      setNote(current => (current?.path === row.path ? { ...current, pinned: result.pinned } : current));
      void loadList();
    } catch (error) { os.notify({ level: "error", message: error.message }); }
  };

  // The note leaves the list at the press and the next one opens; Windows' Recycle Bin can take seconds. If it refuses,
  // the note comes back with the reason. Undo waits for the delete under way.
  const remove = (gone = note) => {
    if (!gone?.path) return;
    const rows = list.notes, at = rows.findIndex(row => row.path === gone.path);
    const next = rows[at + 1] || rows[at - 1] || null;
    const wasOpen = note?.path === gone.path; // a note deleted from its row while another is open leaves that one open
    const last = wasOpen && dirty ? live.current : null; // its last words go to the bin with it
    const done = atOnce({
      show: () => {
        setList(current => ({ ...current, notes: current.notes.filter(row => row.path !== gone.path) }));
        if (wasOpen) { setNote(null); setDraft(""); setSaved(""); if (next) void openNote(next.path, { leave: true }); else setPane("list"); }
        return () => setList(current => ({ ...current, notes: rows }));
      },
      send: async () => {
        await (last ? saveNow({ page: last, quiet: true }) : savedBefore(gone)); // a save that lands after the delete would bring the file back
        return filesCall("trash", { path: gone.file || joinPath(list.folder, gone.path) });
      },
    }).then(error => {
      if (error) os.notify(keptNotice(gone.title, error, NOTE_GONE)); // in place of "is in the Recycle Bin", never beside it
      void loadList();
      return error;
    });
    os.notify({ id: NOTE_GONE, level: "success", message: `“${gone.title}” is in the ${binName()}`, action: { label: "Undo", run: async () => {
      if (await done) return; // it never left
      try { await filesCall("undo"); void loadList(); os.notify({ id: NOTE_GONE, level: "success", message: `“${gone.title}” is back` }); }
      catch (error) { os.notify({ id: NOTE_GONE, level: "error", message: error.message }); }
    } } });
  };

  const editorPane = useRef(null);
  // Dictation writes at the cursor; "send it" sends the note to the chat after a short preview.
  const chatRef = useRef(null);
  const dictation = useTextareaDictation({ inputRef: editor, setText: setDraft, getText: () => live.current.draft, containerRef: editorPane, targetId: note?.id || note?.path, kind: "notes", onSend: () => chatRef.current?.("send") });

  const chat = mode => {
    if (!note || !note.path && !draft.trim()) return;
    if (mode === "ask" && !note.file) { os.notify({ level: "info", message: "Write something first, then ask about it." }); return; }
    const text = mode === "ask"
      ? `About my note “${note.title}” (${note.file}):\n\n`
      : `${draft.trim()}\n\n(from my note “${note.title}”)`;
    const where = sendToChat(text, { session, onNewChat: nav?.onNewChat, onShowChat, local });
    os.notify({ level: "success", message: where === "chat" ? (mode === "ask" ? "Note added to your message. Type your question." : "Note added to your message.") : "Note added to a new chat." });
  };
  chatRef.current = chat;

  const changeFolder = async () => {
    const folder = String(folderEdit || "").trim();
    if (!folder) return;
    const why = await settle();
    if (why) { stay(why); return; }
    try {
      await notesCall("folder", { folder });
      setFolderEdit(null); setNote(null); setDraft(""); setSaved("");
      void loadList();
    } catch (error) { os.notify({ id: "notes-folder", level: "warning", message: plainSentence(error) || "Neyvia can't make a folder there. Choose another place." }); }
  };

  const groups = useMemo(() => {
    const pinned = list.notes.filter(row => row.pinned);
    return pinned.length && !query ? [["Pinned", pinned], ["Notes", list.notes.filter(row => !row.pinned)]] : [["", list.notes]];
  }, [list.notes, query]);
  // Words of a note that is not open and did not reach the PC: its row says so.
  const waiting = useMemo(() => heldFiles(), [list.notes, note, save.status]); // eslint-disable-line react-hooks/exhaustive-deps
  const setViewSaved = value => { setView(value); local.set("notes.view", value); };
  // Tick boxes work on the page itself: the nth box is the nth "- [ ]" in the text.
  const page = useRef(null);
  useEffect(() => {
    for (const box of page.current?.querySelectorAll("input[type=checkbox]") || []) { box.disabled = false; box.setAttribute("aria-label", box.closest("li")?.textContent.trim() || "Done"); }
  });
  const tick = box => {
    const at = [...page.current.querySelectorAll("input[type=checkbox]")].indexOf(box);
    setDraft(text => tickTask(text, at));
  };
  // A press on the page starts writing. A link, a tick box or selected words keep doing what they do.
  const writeHere = event => {
    // After this press is over: a press that was prevented puts the box back as it was.
    if (event.target.matches?.("input[type=checkbox]")) { const box = event.target; event.preventDefault(); setTimeout(() => tick(box)); return; }
    if (event.target.closest?.("a, button, input, summary") || String(window.getSelection?.() || "")) return;
    setView(view === "split" ? "split" : "write");
    requestAnimationFrame(() => editor.current?.focus());
  };

  const wrong = save.status === "error" || save.status === "conflict";
  const statusText = save.status === "saving" ? "Saving" : wrong ? "Not saved" : dirty ? "Typing" : save.status === "saved" ? "Saved" : note?.changed ? `Changed ${when(note.changed)}` : note ? "New" : "";
  const none = list.status === "ready" && !list.notes.length && !query && !note;
  const broken = list.status === "error" && !list.notes.length && !note;
  const bare = none || broken; // nothing to list or show: one message in the middle, with the one thing to press
  const newButton = <Button variant="primary" icon={Plus} aria-label="New note" onClick={() => newNote()}>New note</Button>;
  const menu = (
    <Menu label="More for notes" items={[
      ...(note?.path ? [
        { id: "pin", label: note.pinned ? "Unpin this note" : "Pin this note to the top", icon: note.pinned ? PinOff : Pin, onSelect: () => void togglePin() },
        { id: "ask", label: "Ask about this note", icon: MessageSquareQuote, onSelect: () => chat("ask") },
        { id: "split", label: "Write and read side by side", icon: Columns2, checked: view === "split", onSelect: () => setViewSaved(view === "split" ? "write" : "split") },
        "-",
      ] : []),
      ...STARTERS.map(starter => ({ ...starter, onSelect: () => newNote(starter.body()) })),
      "-",
      { id: "folder", label: "Show the notes folder in Files", icon: FolderOpen, hint: list.folder, onSelect: () => os.openApp("files", "documents", list.folder) },
      { id: "move", label: "Keep notes in another folder", icon: FolderCog, hint: list.folder, onSelect: () => setFolderEdit(list.folder) },
      ...(note?.path ? ["-", { id: "delete", label: "Delete note", icon: Trash2, danger: true, onSelect: () => void remove() }] : []),
    ]} />
  );

  const rows = (
    <>
      {list.status === "loading" ? <PaneLoading what="your notes" shape="rows" compact /> : null}
      {list.status === "error" ? <ErrorNotice error={list.error} onRetry={() => void loadList()} /> : null}
      {list.status === "ready" && !list.notes.length && query ? <Empty icon={SearchX} title="No note has that" line="Every word has to be in the note. #idea finds a tag." /> : null}
      {groups.map(([title, notes]) => (notes.length ? (
        <Section key={title || "all"} title={title}>
          {notes.map(row => (
            <Row key={row.path} className="nx-notes-row" title={row.title} line={<><time>{when(row.changed)}</time>{row.path !== note?.path && waiting.has(fileKey(joinPath(list.folder, row.path))) ? "Has words that are not saved" : row.snippet || row.excerpt || "Empty"}</>}
              current={note?.path === row.path} onOpen={() => void openNote(row.path)} menuLabel={`More for ${row.title}`} menu={[
                { id: "open", label: "Open", icon: FolderOpen, onSelect: () => void openNote(row.path) },
                { id: "pin", label: row.pinned ? "Unpin" : "Pin to the top", icon: row.pinned ? PinOff : Pin, onSelect: () => void togglePin(row) },
                "-",
                { id: "delete", label: "Delete note", icon: Trash2, danger: true, onSelect: () => remove(row) },
              ]} />
          ))}
        </Section>
      ) : null))}
      {list.tags.length && !query ? (
        <Fold className="nx-notes-tags" label={`Tags (${list.tags.length})`}>
          <div>{list.tags.map(row => <button key={row.tag} type="button" className="nx-notes-tag" onClick={() => setQuery(`#${row.tag}`)}>#{row.tag}<small>{row.count}</small></button>)}</div>
        </Fold>
      ) : null}
    </>
  );

  return (
    <AppFrame className="nx-notes" label="Notes" listLabel="Notes" showing={pane === "editor" && (note || list.status !== "ready") ? "work" : "list"} onBack={() => setPane("list")} backLabel="All notes"
      find={bare ? null : <Find value={query} onChange={setQuery} label="Find a note" />}
      list={bare ? null : rows}
      status={note ? <span className={wrong ? "is-error" : ""}>{statusText}</span> : null}
      tools={note ? (
        <>
          <MicButton dictation={dictation} size={32} />
          <Segmented label="Read or write" value={view === "split" ? "write" : view} options={VIEWS} onChange={setViewSaved} />
          <Button className="nx-notes-send" icon={MessageSquarePlus} aria-label={session?.id ? "Send to chat" : "Send to a new chat"} onClick={() => chat("send")}>Send to chat</Button>
        </>
      ) : null}
      action={bare ? null : newButton} actionOn="both" menu={menu}>
      {folderEdit != null ? (
        <form className="nx-notes-folder" onSubmit={event => { event.preventDefault(); void changeFolder(); }}>
          <label htmlFor="nx-notes-folder">Keep notes in</label>
          <input id="nx-notes-folder" className="nx-input" autoFocus value={folderEdit} onChange={event => setFolderEdit(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); setFolderEdit(null); } }} />
          <Button variant="outline" type="submit">Use this folder</Button>
          <Button onClick={() => setFolderEdit(null)}>Cancel</Button>
        </form>
      ) : null}
      {none ? <Empty icon={NotebookPen} title="No notes yet" line="Type or talk. It is saved as you go, and agents can read it." action={newButton} />
        : broken ? <Empty icon={TriangleAlert} title="Your notes could not be read" line={<><ErrorSummary error={list.error} />{heldPages().length || waiting.size ? " Words you wrote that are not saved yet are kept on this device." : ""}</>} action={<Button variant="primary" onClick={() => void loadList()}>Try again</Button>} />
        : !note && list.status === "ready" ? <Empty icon={NotebookPen} title="No note open" line="Pick one, or start a new one." /> : (
      <div ref={element => { editorPane.current = element; if (element) element.__nxText = () => live.current.draft; }} className="nx-notes-editor nx-app-plate" data-nx-comment-target={note ? `notes:${String(note.file || note.path).replace(/\\/g, "/")}` : undefined} data-nx-comment-kind="text" data-nx-comment-label={note?.title}>
        {note ? (
          <>
            <div className="nx-notes-dictation"><DictationStrip dictation={dictation} /></div>
            {save.status === "conflict" ? (
              <div className="nx-notes-banner is-warning" role="alert">
                <span>{save.by === "model" ? "An agent changed this note while you were typing." : "This note changed somewhere else since you opened it."}</span>
                <Button variant="outline" onClick={() => void openNote(note.path, { leave: true })}>Take the other version</Button>
                <Button variant="outline" onClick={() => void saveNow({ force: true })}>Keep mine</Button>
              </div>
            ) : null}
            {save.status === "error" ? (
              <div className="nx-notes-banner is-error" role="alert"><span><ErrorSummary error={save.message} /> What you write is kept on this device meanwhile.</span><Button variant="outline" onClick={() => void saveNow({ asked: true })}>Save again</Button></div>
            ) : null}
            <div className={`nx-notes-panes is-${view}`}>
              {view !== "preview" ? (
                <textarea ref={editor} className="nx-notes-text nx-scroll" value={draft} spellCheck
                  placeholder={"# A title, or just start writing"}
                  aria-label="Note text"
                  onChange={event => setDraft(event.target.value)}
                  onKeyDown={event => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") { event.preventDefault(); void saveNow({ asked: true }); } }} />
              ) : null}
              {view !== "preview" ? <DictationGhost dictation={dictation} /> : null}
              {view !== "write" ? (
                <div ref={page} className="nx-notes-preview nx-scroll" aria-label="The note as a page" onClick={writeHere}>
                  {draft.trim() ? <NeyviaMessageBody text={draft} breaks /> : <p className="nx-notes-hint">Empty. Press here to write.</p>}
                </div>
              ) : null}
            </div>
          </>
        ) : null}
      </div>
      )}
    </AppFrame>
  );
}
