// Reverse engineering: open a program, archive or database without running it and read what is inside. The files read here are
// on the left; each read is saved as rea Evidence, so an agent and this screen see the same facts.
import { useEffect, useMemo, useState } from "react";
import { Copy, FileSearch, FolderOpen, MessageSquare, ScanText, Search } from "lucide-react";

import { AddForm, Facts, Loading, Problem, Verdict, askAgent, usePress } from "./NxDesk.jsx";
import { AppFrame } from "./NxAppFrame.jsx";
import { Empty, Menu, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { fileName, useDesk } from "./nxDeskApi.js";
import { examplePath, pcSystem } from "./nxMachine.js";
import { Button, Segmented, local } from "./nxPrimitives.jsx";
import { reportAppState } from "./nxBus.js";
import { os } from "./nxOsStore.js";
import { joinPath, parentOf } from "./nxDocsApi.js";
import { when } from "./nxWhen.js";

const KINDS = { pe: "Windows program", elf: "Linux program", macho: "Mac program", zip: "Zip archive", tar: "Tar archive", asar: "Electron app bundle",
  sqlite: "SQLite database", directory: "Folder", javascript: "JavaScript", hashlink: "HashLink game code" };
const MACHINES = { 332: "32-bit x86", 34404: "64-bit x64", 43620: "64-bit ARM", 452: "32-bit ARM" };
// A Mac program holds one part per kind of processor ("x86-64", "arm64", "arm64e") and names the oldest system it runs on.
const SLICES = [[/^arm64/, "Apple silicon"], [/^x86[-_]64/, "Intel"], [/^(?:i386|x86)$/, "32-bit Intel"], [/^arm/, "32-bit ARM"]];
const slicesLine = slices => [...new Set((slices || []).map(name => SLICES.find(([pattern]) => pattern.test(name))?.[1] || name))].sort().join(" and ");
const APPLE = { macos: "macOS", ios: "iOS", tvos: "tvOS", watchos: "watchOS", visionos: "visionOS" };
const oldestSystem = build => (build?.minOs ? `${APPLE[String(build.platform).toLowerCase()] || build.platform || ""} ${String(build.minOs).replace(/(\.0)+$/, "")} or later`.trim() : null);

export function NxDecompile({ session, nav, onShowChat }) {
  const { data, error, reload } = useDesk("decompile");
  const { press, busy, problem, clear } = usePress("decompile", reload);
  const [path, setPath] = useState(() => local.get("desk.pick.decompile", ""));
  const [read, setRead] = useState(null);
  const [asking, setAsking] = useState(false); // typing the path of another file
  const [showing, setShowing] = useState("work");
  const files = data?.files || [];

  const open = async next => {
    setRead(null); clear(); setAsking(false); setShowing("work");
    setPath(next);
    const result = await press("read", { path: next }, "read");
    if (result?.inspect) {
      setRead(result);
      const resolved = result.inspect.subject?.path || next;
      setPath(resolved); local.set("desk.pick.decompile", resolved);
    } else local.set("desk.pick.decompile", ""); // a path that did not open is not opened again by itself next time
    return Boolean(result?.inspect);
  };
  useEffect(() => { if (path) void open(path); }, []);
  useEffect(() => { reportAppState("decompile", { path: path || null, format: read?.inspect?.format || null }); }, [path, read?.inspect?.format]);

  if (!data) return <Loading what="Reverse engineering" error={error} reload={reload} />;
  const format = read?.inspect?.format;
  const folder = format === "directory";
  const starting = asking || (!read && busy !== "read");

  return (
    <AppFrame className="nx-desk" label="Reverse engineering" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show the files read here" listLabel="Files"
      title={starting ? "" : fileName(path)} titleHint={starting ? "" : path} status={starting || !format ? null : KINDS[format] || format}
      action={starting || !read ? null : <Button variant="primary" icon={MessageSquare} onClick={() => askAgent(`Work out what ${path} does and how. Read it, do not run it. Say what you could not settle.`, { session, nav, onShowChat })}>Ask what it does</Button>}
      menu={starting ? null : <Menu label="More for this file" items={[
        { id: "files", label: "Show it in Files", icon: FolderOpen, onSelect: () => os.openApp("files", "documents", (!folder && parentOf(path)) || path) },
        { id: "path", label: "Copy its path", icon: Copy, onSelect: () => navigator.clipboard?.writeText(path) },
        read?.inspect?.subject?.sha256 && { id: "sha", label: "Copy its fingerprint (SHA-256)", icon: Copy, onSelect: () => navigator.clipboard?.writeText(read.inspect.subject.sha256) },
      ]} />}
      list={files.length ? <Section title="Files you opened" action={starting ? null : <Button icon={FileSearch} onClick={() => { setAsking(true); setShowing("work"); }}>Open</Button>}>
        {files.map(file => <Row key={file.path} title={file.name} line={`${when(file.at)}, ${KINDS[file.what?.split("/")[0]] || file.what || file.reads.join(", ")}`} current={!starting && file.path === path} onOpen={() => open(file.path)} />)}
      </Section> : null}>
      <div className="nx-desk-page">
        <Problem text={error} />
        <Problem text={problem} />
        {busy === "read" ? <PaneLoading what={fileName(path)} shape="rows" compact /> : null}
        {starting ? <Empty icon={ScanText} title="See what is inside a file" line="A program shows what it calls and the text it holds, an archive its files, a database its tables. It is read, never run."
          action={<AddForm mono label="Its full path" placeholder={pcSystem() === "windows" ? "C:\\Program Files\\App\\app.exe" : examplePath("Downloads/app.zip")} action="Open" icon={FileSearch} busy={busy === "read"} start={problem ? path : folder ? joinPath(path, "") : ""} onSubmit={open} />} /> : null}
        {read && !starting ? <>
          {read.verdict && (read.verdict.errors?.length || read.verdict.warnings?.length) ? <Verdict verdict={read.verdict} passed="Readable" failed="Hard to read" /> : null}
          {folder ? <Empty icon={FolderOpen} title="This is a folder" line="Type the path of one file inside it." action={<>
            <Button variant="primary" icon={FileSearch} onClick={() => setAsking(true)}>Type the path</Button>
            <Button icon={FolderOpen} onClick={() => os.openApp("files", "documents", path)}>Show it in Files</Button></>} />
            : <><FileFacts read={read} /><Contents key={path} read={read} path={path} format={format} press={press} busy={busy} /></>}
        </> : null}
      </div>
    </AppFrame>
  );
}

function FileFacts({ read }) {
  const inspect = read.inspect;
  const facts = inspect.facts || {};
  const size = inspect.subject?.bytes ?? inspect.subject?.size;
  return <Facts rows={[
    ["Built for", MACHINES[facts.machine] || facts.machine || slicesLine(facts.slices)],
    ["Runs on", oldestSystem(facts.buildVersion)],
    ["Size", size != null ? (size > 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${(size / 1024).toFixed(1)} KB`) : null],
    ["Signed", facts.signed == null ? null : facts.signed ? "Yes" : "No"],
    ["Functions it calls", facts.imports],
    [".NET types", facts.managed?.types],
    ["Files inside", facts.entryCount],
    ["Tables", facts.tableCount],
    ["Game engine", facts.game ? `${facts.game.engine} ${facts.game.version || ""}`.trim() : null],
  ]} />;
}

function Contents({ read, path, format, press, busy }) {
  const detail = read.detail || {};
  const dylibs = read.inspect.facts?.dylibs || [];
  const tabs = [
    dylibs.length ? { value: "dylibs", label: "Libraries", count: dylibs.length } : null,
    detail.imports?.length ? { value: "imports", label: "Libraries", count: detail.imports.length } : null,
    detail.sections?.length ? { value: "sections", label: "Sections" } : null,
    read.managed?.types?.length ? { value: "types", label: ".NET types" } : null,
    detail.entries?.length ? { value: "entries", label: "Files" } : null,
    detail.tables?.length ? { value: "tables", label: "Tables" } : null,
    read.inspect.subject?.kind !== "directory" ? { value: "strings", label: "Text inside" } : null,
  ].filter(Boolean);
  const [tab, setTab] = useState(() => tabs[0]?.value || "strings");
  const [filter, setFilter] = useState("");
  const match = text => !filter || String(text).toLowerCase().includes(filter.toLowerCase());
  const imports = useMemo(() => (detail.imports || []).map(lib => ({ ...lib, shown: lib.functions.filter(match) }))
    .filter(lib => lib.shown.length || match(lib.library)), [detail.imports, filter]);
  if (!tabs.length) return <p className="nx-desk-copy">Nothing more could be read from this.</p>;
  return (
    <section className="nx-desk-block">
      <header>
        {tabs.length > 1 ? <Segmented label="What to show" value={tab} onChange={setTab} options={tabs} /> : <strong>{tabs[0].label}</strong>}
        <span className="nx-head-spacer" />
        {tab !== "strings" && tab !== "sections" ? <input className="nx-input nx-desk-filter" aria-label="Filter" placeholder="Filter" value={filter} onChange={event => setFilter(event.target.value)} /> : null}
      </header>
      {tab === "dylibs" ? <ul className="nx-desk-lines">{dylibs.filter(match).map(name => <li key={name}>{name}</li>)}</ul> : null}
      {tab === "imports" ? (
        <ul className="nx-desk-imports">
          {imports.slice(0, 60).map(lib => (
            <li key={`${lib.delayed}:${lib.library}`}>
              <details open={Boolean(filter)}>
                <summary><strong>{lib.library}</strong>{lib.delayed ? <em>loaded when first used</em> : null}<span>{lib.count}</span></summary>
                <p>{(filter ? lib.shown : lib.functions).join(", ")}</p>
              </details>
            </li>
          ))}
        </ul>
      ) : null}
      {tab === "sections" ? (
        <table className="nx-desk-grid">
          <thead><tr><th>Section</th><th>Size</th><th>Entropy</th><th>Access</th></tr></thead>
          <tbody>
            {detail.sections.map(row => (
              <tr key={row.name}><td>{row.name}</td><td>{Number(row.rawSize || 0).toLocaleString()}</td><td>{row.entropy != null ? Number(row.entropy).toFixed(2) : "-"}</td>
                <td>{[row.readable && "read", row.writable && "write", row.executable && "run"].filter(Boolean).join(", ")}</td></tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {tab === "types" ? <ul className="nx-desk-lines">{read.managed.types.map(row => row.fullName || row.name || String(row)).filter(match).map(name => <li key={name}>{name}</li>)}</ul> : null}
      {tab === "entries" ? <ul className="nx-desk-lines">{detail.entries.map(row => row.name || row.path).filter(match).map(name => <li key={name}>{name}</li>)}</ul> : null}
      {tab === "tables" ? <ul className="nx-desk-lines">{detail.tables.map(row => row.name).filter(match).map(name => <li key={name}>{name}</li>)}</ul> : null}
      {tab === "strings" ? <Strings path={path} press={press} busy={busy} /> : null}
    </section>
  );
}

function Strings({ path, press, busy }) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState(null);
  const search = async (offset = 0) => {
    const result = await press("strings", { path, pattern: query.trim(), offset }, "strings");
    if (result?.strings) setFound(current => (offset && current ? { ...result, strings: [...current.strings, ...result.strings] } : result));
  };
  useEffect(() => { void search(0); }, [path]);
  return (
    <>
      <form className="nx-desk-add" onSubmit={event => { event.preventDefault(); void search(0); }}>
        <label><span>A word, or a pattern like https?://</span>
          <input className="nx-input is-mono" value={query} onChange={event => setQuery(event.target.value)} spellCheck={false} /></label>
        <Button type="submit" variant="outline" icon={Search} loading={busy === "strings"}>Search</Button>
      </form>
      {found ? (
        found.strings.length ? (
          <>
            <ul className="nx-desk-lines">
              {found.strings.map((row, index) => <li key={`${row.offset}-${index}`}><code>{row.section || row.offset}</code>{row.value ?? row.text}</li>)}
            </ul>
            {found.nextOffset != null ? <div className="nx-desk-buttons"><Button onClick={() => search(found.nextOffset)}>Show more</Button></div> : null}
          </>
        ) : <p className="nx-desk-muted">No text matches.</p>
      ) : <PaneLoading what="the text inside" shape="rows" compact />}
    </>
  );
}
