import { useCallback, useEffect, useMemo, useState } from "react";
import { BookOpen, FileText, FolderOpen, ImagePlus, MessageSquarePlus, MonitorSmartphone, NotebookPen, RefreshCw, Store, TriangleAlert } from "lucide-react";

import { NEYVIA_MANAGED_SUITE_CATALOG } from "../neyviaToolVisuals.js";
import { resolveTileAvailability } from "../neyviaToolAvailability.js";
import { NEYVIA_DOMAIN_EXPERIENCES } from "../neyviaDomainExperiences.js";
import { NeyviaDomainExperiencePanel } from "../NeyviaDomainExperiencePanel.jsx";
import { NeyviaEcosystemFabricPanel } from "../NeyviaEcosystemFabricPanel.jsx";
import { NeyviaLabEvidencePanel } from "../NeyviaLabEvidencePanel.jsx";
import { callNx as callNeyvia } from "./nxApi.js";
import { AppFrame } from "./NxAppFrame.jsx";
import { Facts, Loading } from "./NxDesk.jsx";
import { ErrorNotice } from "./NxErrorNotice.jsx";
import { os } from "./nxOsStore.js";
import { Empty, Find, Menu, Row, Section } from "./NxPage.jsx";
import { Button } from "./nxPrimitives.jsx";
import "./nxDesk.css";

// Notebook, Lab and Library: three lists of what Neyvia has, each on the app layout. What can be opened is on the left,
// the open thing beside it; a press that needs an agent writes the words into a new chat and sends nothing.

const asList = value => (Array.isArray(value) ? value : []);
const readSnapshot = () => callNeyvia("get_capability_os_snapshot_command", {});

// ------------------------------------------------------------------ Notebook

const documentOf = (item, index) => ({
  id: String(item.id || item.artifactId || `document-${index}`),
  title: item.title || item.name || String(item.path || "").split(/[\\/]/).pop() || "Without a name",
  line: item.summary || item.detail || "", kind: item.kind || item.type || "", path: item.path || item.file || "",
});

export function NeyviaNotebookSurface({ onRequestAction, onSetSurface }) {
  const [state, setState] = useState({ status: "loading", rows: [], error: "" });
  const [open, setOpen] = useState("");
  const [showing, setShowing] = useState("list");
  const load = useCallback(async () => {
    setState(current => ({ ...current, status: current.rows.length ? current.status : "loading", error: "" }));
    try {
      const snapshot = await readSnapshot();
      setState({ status: "ready", rows: asList(snapshot?.artifactGraph?.artifacts || snapshot?.artifactGraph?.nodes).slice(0, 60).map(documentOf), error: "" });
    } catch (error) { setState({ status: "error", rows: [], error: error.message }); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const picked = state.rows.find(row => row.id === open) || state.rows[0] || null;
  const write = () => onRequestAction?.("neyvia:notebook:plan", { prompt: "Help me write a document. Ask me what it is about first." });

  return (
    <AppFrame label="Notebook" showing={showing} onBack={() => setShowing("list")} listLabel="Documents your agents made" title={picked?.title || ""} status={picked?.kind || null} actionOn="work"
      action={picked?.path ? <Button variant="primary" icon={BookOpen} onClick={() => os.showPane("artifact", picked.path)}>Read it</Button> : null}
      menu={<Menu label="More for the notebook" items={[
        { id: "write", label: "Ask a chat to write one", icon: MessageSquarePlus, onSelect: write },
        { id: "pdf", label: "Open a PDF", icon: FileText, onSelect: () => onSetSurface?.("pdf") },
        { id: "notes", label: "Your own notes", icon: NotebookPen, onSelect: () => onSetSurface?.("notes") },
        { id: "read", label: "Read the list again", icon: RefreshCw, onSelect: () => void load() }]} />}
      list={state.rows.length ? <Section title="Documents" count={state.rows.length}>
        {state.rows.map(row => <Row key={row.id} title={row.title} line={row.line || row.kind} current={row.id === picked?.id} onOpen={() => { setOpen(row.id); setShowing("work"); }} />)}
      </Section> : null}>
      <div className="nx-desk-page" data-neyvia-notebook-canvas="true">
        {state.status === "loading" || state.status === "error" ? <Loading what="your documents" error={state.error} reload={() => void load()} />
          : picked ? <>{picked.line ? <p className="nx-desk-copy">{picked.line}</p> : null}<Facts rows={[["Kind", picked.kind], ["Where it is", picked.path]]} /></>
            : <Empty icon={BookOpen} title="No documents yet" line="Reports and papers your agents write are kept here, with what they were made from."
              action={<Button variant="primary" icon={MessageSquarePlus} onClick={write}>Ask a chat to write one</Button>} />}
      </div>
    </AppFrame>
  );
}

// ------------------------------------------------------------------ Lab

const LAB = [
  { id: "experiments", title: "Experiments", line: "Try an idea and keep what you saw" },
  { id: "benchmarks", title: "Compare agents", line: "You run them, then write down what happened" },
  { id: "computer-use", title: "Computer use", line: "Check a run in an app, step by step" },
  { id: "authored-tools", title: "Tools agents made", line: "What they may do, and their results" },
  { id: "mcp", title: "Tool servers", line: "The MCP servers you set up" },
];
const RUN_WORDS = { completed: "finished", succeeded: "finished", failed: "did not work", running: "working" };

/** What the PC reports about its connections. A reply with another shape is "not known", never zero. */
function connectionFacts(snapshot) {
  const adapters = snapshot?.catalog?.adapters?.adapters;
  const known = Array.isArray(adapters) && adapters.every(row => typeof row?.available === "boolean" && typeof row?.supportsExecution === "boolean");
  const sessions = snapshot?.catalog?.adapters?.bridgeSessions?.sessions;
  const sessionsKnown = Array.isArray(sessions) && sessions.every(row => typeof row?.available === "boolean");
  const names = value => asList(value).slice(0, 6).map(row => row.name || row.title || row.id).filter(Boolean).join(", ");
  return [
    ["Ways to reach a tool", known ? `${adapters.length} set up, ${adapters.filter(row => row.available).length} working, ${adapters.filter(row => row.supportsExecution).length} can act` : "Not known: the PC answered in a way this screen can't read"],
    ["Outside chats connected", sessionsKnown ? String(sessions.filter(row => row.available).length) : "Not known"],
    ["Apps agents learned", names(snapshot?.computerUseTwins?.specs || snapshot?.computerUseTwins)],
    ["Tools agents made", names(snapshot?.authoredTools?.tools || snapshot?.authoredTools)],
  ];
}

export function NeyviaLabSurface({ onRequestAction, onSetSurface, onOpenPanel, requestedTab }) {
  const asked = value => (LAB.some(row => row.id === value) || value === "connected" ? value : "experiments");
  const [tab, setTab] = useState(() => asked(requestedTab));
  const [showing, setShowing] = useState(requestedTab ? "work" : "list");
  const [reload, setReload] = useState(0);
  const [state, setState] = useState({ status: "loading", snapshot: null, error: "" });
  useEffect(() => { if (requestedTab) { setTab(asked(requestedTab)); setShowing("work"); } }, [requestedTab]);
  const refresh = useCallback(async () => {
    try { setState({ status: "ready", snapshot: await readSnapshot(), error: "" }); }
    catch (error) { setState({ status: "error", snapshot: null, error: error.message }); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  const runsKnown = Array.isArray(state.snapshot?.runs);
  const runs = runsKnown ? state.snapshot.runs.slice(0, 8) : [];
  const open = id => { setTab(id); setShowing("work"); };

  return (
    <AppFrame label="Lab" showing={showing} onBack={() => setShowing("list")} listLabel="What you can do in the lab" title={LAB.find(row => row.id === tab)?.title || "What is connected"}
      menu={<Menu label="More for the lab" items={[
        { id: "read", label: "Read it again", icon: RefreshCw, onSelect: () => { void refresh(); setReload(value => value + 1); } }, "-",
        { id: "images", label: "Image Studio", icon: ImagePlus, onSelect: () => onSetSurface?.("images") },
        { id: "office", label: "Office tools", icon: FileText, onSelect: () => onOpenPanel?.("office-suite") },
        { id: "pcs", label: "Phones and Folder Sync", icon: MonitorSmartphone, onSelect: () => onOpenPanel?.("personal-mesh") },
        { id: "store", label: "Apps and mods", icon: Store, onSelect: () => onOpenPanel?.("marketplace") }]} />}
      list={<Section title="Workbench">
        {LAB.map(row => <Row key={row.id} title={row.title} line={row.line} current={row.id === tab} onOpen={() => open(row.id)} />)}
        <Row title="What is connected" line={state.status === "loading" ? "Reading it" : runs.length ? `${runs.length} runs seen lately` : "Tools, chats and runs"} current={tab === "connected"} onOpen={() => open("connected")} />
      </Section>}>
      <div className="nx-desk-page nx-lab-page">
        {tab !== "connected" ? <NeyviaLabEvidencePanel onRequestAction={onRequestAction} tab={tab} reload={reload} />
          : state.status !== "ready" ? <Loading what="what is connected" error={state.error} reload={() => void refresh()} />
            : <>
              <Facts rows={connectionFacts(state.snapshot)} />
              <Section title="Runs seen lately">
                {runs.map((run, index) => <Row key={run.runId || run.id || index} title={run.goal || run.name || run.runId || run.id || "A run without a name"} meta={RUN_WORDS[run.status || run.state] || String(run.status || run.state || "not known").replace(/_/g, " ")} />)}
                {runs.length ? null : <p className="nx-desk-muted">{runsKnown ? "None yet." : "Not known: the PC did not say."}</p>}
              </Section>
            </>}
      </div>
    </AppFrame>
  );
}

// ------------------------------------------------------------------ Library

const LINKS = [
  { id: "communication", title: "Mail and messages", line: "Which accounts Neyvia may use" },
  { id: "presentation", title: "Ask ChatGPT", line: "Prepare a question, bring the answer back" },
  { id: "sharing", title: "Share something", line: "Checked for private things first" },
];
const packId = row => String(row.id || row.capabilityId || row.packId || row.name);
const packName = row => row.label || row.name || packId(row);
const usable = row => row.available !== false && row.state !== "unavailable";
// The programs an agent can use, by what a person would call the job, with what each one does.
const PROGRAMS = [
  ["PDF and scans", { "tool.poppler": "Takes the words and pictures out of a PDF", "tool.tesseract": "Reads the words in a photo or a scan", "tool.ocrmypdf": "Makes a scanned PDF searchable", "tool.paddleocr": "Reads tables and other alphabets in a scan" }],
  ["Documents", { "tool.craft-office": "Word, Excel and PowerPoint files", "tool.pandoc": "Turns one kind of document into another", "tool.latex-suite": "Typesets papers and formulas", "tool.zotero": "Your sources and citations" }],
  ["Languages", { "tool.languagetool": "Finds spelling and grammar mistakes", "tool.argos-translate": "Translates on this PC", "tool.libretranslate": "Translates on a server of your own" }],
  ["Numbers and data", { "tool.duckdb": "Asks questions of big tables", "tool.polars": "Works through big tables fast", "tool.postgresql": "A database that keeps running", "tool.scientific-python": "Sums, statistics and charts", "tool.pytorch-huggingface": "Runs AI models on this PC" }],
  ["Pictures, video and 3D", { "tool.ffmpeg": "Cuts, joins and converts video and sound", "tool.blender": "Makes 3D models, scenes and animations", "tool.godot": "Makes games" }],
  ["Making things", { "tool.freecad": "Draws parts to be made", "tool.openscad": "Describes a part in code", "tool.kicad": "Draws circuits and boards", "tool.ros-gazebo": "Drives and simulates robots", "tool.seamly": "Draws sewing patterns" }],
  ["Software", { "tool.git": "Keeps every version of a project", "tool.docker-engine": "Runs programs in a box of their own", "tool.playwright": "Opens and checks web pages" }],
  ["Phones", { "tool.android-sdk": "Builds Android apps", "tool.appium": "Presses and checks phone apps", "tool.scrcpy": "Shows an Android phone on this PC" }],
  ["Security, on what is yours", { "tool.trivy": "Finds known holes in what a project uses", "tool.semgrep": "Finds risky code", "tool.owasp-zap": "Checks a web site", "tool.ghidra": "Shows what is inside a program", "tool.mobile-security": "Checks a phone app" }],
  ["Study and hobbies", { "tool.anki": "Flashcards that come back in time", "tool.gramps": "Family trees", "tool.astronomy-suite": "The sky tonight" }],
];
const KNOWN = new Set(PROGRAMS.flatMap(([, tools]) => Object.keys(tools)));

export function NeyviaLibrarySurface({ onApplyExperience, onRequestAction, onSelectPrompt, onSetSurface, toolAvailability = null }) {
  const [state, setState] = useState({ status: "loading", rows: [], error: "" });
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState({ kind: "work", id: NEYVIA_DOMAIN_EXPERIENCES[0].id });
  const [showing, setShowing] = useState("list");
  const load = useCallback(async text => {
    try {
      const found = await callNeyvia("search_capabilities_command", { query: text.trim() || "pack", limit: 24, includeUnavailable: true });
      setState({ status: "ready", rows: asList(found?.results || found?.capabilities || found?.items), error: "" });
    } catch (error) { setState({ status: "error", rows: [], error: error.message }); }
  }, []);
  useEffect(() => {
    const timer = window.setTimeout(() => void load(query), query ? 200 : 0);
    return () => window.clearTimeout(timer);
  }, [query, load]);
  const words = query.trim().toLowerCase();
  const has = text => !words || String(text).toLowerCase().includes(words);
  const works = NEYVIA_DOMAIN_EXPERIENCES.filter(row => has(`${row.label} ${row.intent}`));
  const packs = state.rows.filter(usable);
  const missing = state.rows.length - packs.length;
  const groups = useMemo(() => {
    const byId = new Map(NEYVIA_MANAGED_SUITE_CATALOG.map(tool => [tool.id, tool]));
    const others = NEYVIA_MANAGED_SUITE_CATALOG.filter(tool => !KNOWN.has(tool.id));
    return [...PROGRAMS.map(([label, tools]) => ({ label, rows: Object.entries(tools).filter(([id]) => byId.has(id)).map(([id, line]) => ({ ...byId.get(id), line })) })),
      { label: "Others", rows: others }].filter(group => group.rows.length);
  }, []);
  const pack = open.kind === "pack" ? packs.find(row => packId(row) === open.id) : null;
  const title = open.kind === "work" ? NEYVIA_DOMAIN_EXPERIENCES.find(row => row.id === open.id)?.label : open.kind === "pack" ? (pack ? packName(pack) : "") : LINKS.find(row => row.id === open.kind)?.title || "Programs agents use";
  const show = (kind, id = "") => { setOpen({ kind, id }); setShowing("work"); };
  const use = (id, name, extra = {}) => onRequestAction?.(id, { ...extra, prompt: `Use ${name} for this: ` });

  return (
    <AppFrame label="Library" showing={showing} onBack={() => setShowing("list")} listLabel="What Neyvia can do" title={title || ""} actionOn="work"
      find={<Find value={query} onChange={setQuery} label="Find something it can do" />}
      action={pack ? <Button variant="primary" icon={MessageSquarePlus} onClick={() => use("neyvia:library:describe", packName(pack), { capabilityId: packId(pack) })}>Use it in a chat</Button> : null}
      menu={<Menu label="More for the library" items={[
        { id: "read", label: "Read it again", icon: RefreshCw, onSelect: () => void load(query) },
        { id: "store", label: "Apps and mods", icon: Store, onSelect: () => onSetSurface?.("marketplace") },
        { id: "files", label: "Files", icon: FolderOpen, onSelect: () => onSetSurface?.("files") }]} />}
      list={<>
        {works.length ? <Section title="Kinds of work">
          {works.map(row => <Row key={row.id} title={row.label} line={row.intent} current={open.kind === "work" && open.id === row.id} onOpen={() => show("work", row.id)} />)}
        </Section> : null}
        {packs.length || state.status === "error" ? <Section title="Skill packs" count={packs.length || null} hint={missing ? `${missing} more ${missing === 1 ? "is" : "are"} not set up on this PC.` : ""}>
          {packs.map(row => <Row key={packId(row)} title={packName(row)} line={row.summary || row.description || ""} current={open.kind === "pack" && open.id === packId(row)} onOpen={() => show("pack", packId(row))} />)}
          {state.status === "error" ? <p className="nx-desk-muted"><TriangleAlert size={13} aria-hidden="true" /> <ErrorNotice error={state.error} /></p> : null}
        </Section> : null}
        {words ? null : <Section title="Also here">
          <Row title="Programs agents use" line="Pick one to use it in a chat" current={open.kind === "tools"} onOpen={() => show("tools")} />
          {LINKS.map(row => <Row key={row.id} title={row.title} line={row.line} current={open.kind === row.id} onOpen={() => show(row.id)} />)}
        </Section>}
        {words && !works.length && !packs.length && state.status === "ready" ? <Empty title={`Nothing for "${query.trim()}"`} action={<Button onClick={() => setQuery("")}>Clear the search</Button>} /> : null}
      </>}>
      <div className="nx-desk-page">
        {open.kind === "work" ? <NeyviaDomainExperiencePanel experienceId={open.id} onApplyExperience={onApplyExperience} onRequestAction={onRequestAction} onSelectPrompt={onSelectPrompt} onSetSurface={onSetSurface} /> : null}
        {LINKS.some(row => row.id === open.kind) ? <NeyviaEcosystemFabricPanel part={open.kind} onRequestAction={onRequestAction} /> : null}
        {pack ? <>
          <p className="nx-desk-copy">{pack.summary || pack.description || "It has no description."}</p>
          <Facts rows={[["What it is for", pack.domain || ""], ["What it does", pack.verb || ""]]} />
        </> : null}
        {open.kind === "tools" ? groups.map(group => <Section key={group.label} title={group.label} data-tool-category={group.label}>
          {group.rows.map(tool => {
            const ready = resolveTileAvailability(tool.id, toolAvailability).agentReady;
            return <Row key={tool.id} data-tool-id={tool.id} title={tool.label} line={tool.line} meta={ready ? "ready" : null} onOpen={() => use(`neyvia:tool:${tool.id}`, tool.label, { toolId: tool.id })} />;
          })}
        </Section>) : null}
      </div>
    </AppFrame>
  );
}
