import { ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { Download, FileUp, ListChecks, NotebookPen, Plus, RotateCw, SearchCheck, Smartphone, TriangleAlert } from "lucide-react";
import { backendBase } from "./nxApi.js";
import { examplePath } from "./nxMachine.js";
import { droppedPath } from "./nxDevicesModel.js";
import { AppFrame } from "./NxAppFrame.jsx";
import { Fold, Menu, Row, Section } from "./NxPage.jsx";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import "./nxDesk.css";
import "./nxDocs.css";

// What each kind of card asks, in the order they are studied (the first seven make one idea).
const PART_LABELS = { formula: "The formula", when: "When to use it", write: "What to write", pattern: "The pattern", course_example: "From the course", your_exercise: "Your exercise", variations_traps: "Variations and traps", pattern_drill: "Recognise the type", exercise_variant: "Changed exercise" };

// A card's review state in plain words.
const STATUS_WORDS = { pending: "Waiting for you", approved: "Kept", dropped: "Dropped", flagged: "Needs a look" };

// User and bot operate the same durable draft, job, review and approved archive.
async function studyCall(operation, args = {}) {
  const response = await fetch(`${backendBase()}/api/ui/scroll`, {
    method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operation, ...args }),
  });
  const result = await response.json();
  if (!response.ok || result.ok === false) throw new Error(result.error || `${operation} failed`);
  return result.data ?? result;
}

const clock = seconds => new Date(seconds * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

/** What left the pack: the export on disk and the newest phone link, read again from the backend. */
function Delivery({ receipt, link }) {
  const archive = receipt?.archive;
  const newest = receipt?.links?.[0];
  if (!archive && !link) return null;
  return <div className="nx-sst-delivery" role="status">
    {archive ? <p>{archive.matchesReview
      ? `Exported ${archive.cards} card${archive.cards === 1 ? "" : "s"} to ${archive.path}.`
      : "Your review changed after the last export: export again to include it."}</p> : null}
    {!link && newest ? <p>{newest.state === "unused" && !newest.archiveMatches
      ? "The last phone link was made for an older export, so it won't deliver this one. Send to phone makes a new one."
      : newest.state === "unused"
      ? `A phone link made earlier still works once, until ${clock(newest.expires)}. Its address is shown only when it is made: send again for a new QR code.`
      : newest.state === "used" ? "The last phone link was used: it worked once. Send to phone makes a new one."
      : "The last phone link expired. Send to phone makes a new one."}</p> : null}
    {link ? <div className="nx-sst-link">
      {link.qrSvg ? <img className="nx-sst-qr" alt="QR code for the phone link" src={`data:image/svg+xml;utf8,${encodeURIComponent(link.qrSvg)}`} /> : null}
      <div>
        <p><a href={link.url}>{link.url}</a></p>
        <p>{newest?.id === link.linkId && newest.state !== "unused"
          ? newest.state === "used" ? "This link was used: it works once. Make a new one to send again." : "This link expired. Make a new one."
          : newest?.id === link.linkId && !newest.archiveMatches
          ? "This link was made for an older export, so it won't deliver this one. Send to phone makes a new one."
          : `Downloads the pack once, until ${clock(link.expires)}.`}</p>
        {link.lanReachable === false ? <p>Only this PC can open it now: Neyvia's service listens on this PC only, so a phone on the network can't reach it.</p> : null}
      </div>
    </div> : null}
  </div>;
}

export function NxScrollStudy({ target }) {
  const [snapshot, setSnapshot] = useState({ packs: [], jobs: [], reading: true });
  const [pack, setPack] = useState(target || "");
  const [path, setPath] = useState("");
  const [subject, setSubject] = useState("math");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [preview, setPreview] = useState("");
  const [validation, setValidation] = useState(null);
  const [receipt, setReceipt] = useState(null);
  const [link, setLink] = useState(null);
  const [over, setOver] = useState(false);
  const pathField = useRef(null);
  const [adding, setAdding] = useState(false); // the form for a new pack
  const [showing, setShowing] = useState("work");
  const refresh = useCallback(async () => {
    const value = { packs: [], jobs: [], ...(await studyCall("state", pack ? { pack } : {})) };
    setSnapshot(value);
    if (!pack && value.packs.length) setPack(value.packs[0].id);
    if (pack) setReceipt(await studyCall("receipt", { pack }));
  }, [pack]);
  useEffect(() => { void refresh().catch(cause => { setError(cause.message); setSnapshot(current => ({ ...current, reading: false })); }); }, [refresh]);
  const job = snapshot.jobs.find(row => row.pack === pack && ["queued", "running"].includes(row.state));
  useEffect(() => {
    if (!job) return undefined;
    const timer = setInterval(() => void refresh().catch(cause => setError(cause.message)), 2000);
    return () => clearInterval(timer);
  }, [job?.id, refresh]);
  const run = async (operation, args = {}, label = operation) => {
    setBusy(label); setError("");
    try {
      const result = await studyCall(operation, { ...(pack && operation !== "import" ? { pack } : {}), ...args });
      if (operation === "import") { setPack(result.pack.meta.id); setAdding(false); }
      if (operation === "validate") setValidation(result);
      if (operation === "preview") setPreview(`${backendBase()}${result.preview.url}`);
      if (operation === "send") setLink(result);
      await refresh();
    } catch (cause) { setError(cause.message); }
    finally { setBusy(""); }
  };
  const active = snapshot.active;
  const selected = snapshot.packs.find(row => row.id === pack);
  const cards = active?.review?.chapters.flatMap(chapter => chapter.cards) || [];
  const unavailable = Boolean(busy || job);
  const importNote = value => {
    const note = String(value ?? path).trim();
    if (!note) { pathField.current?.focus(); return; }
    setPath(note);
    void run("import", { paths: [note], subject });
  };
  const decide = (row, action) => run("review", { decisions: [{ cardId: row.id, action }] }, action === "drop" ? "Dropping it" : "Keeping it");
  // Export and phone links ship only approved cards, so every card needs a decision first.
  const reviewed = cards.length > 0 && cards.every(card => card.status === "approved" || card.status === "dropped");
  const approvedCount = cards.filter(card => card.status === "approved").length;
  const steps = [
    { op: "concepts", label: "Find the ideas", icon: SearchCheck, hint: "Reads the note and lists what it teaches and what comes first", ready: Boolean(pack), go: () => run("concepts", {}, "Finding the ideas") },
    { op: "generate", label: "Write the cards", icon: NotebookPen, hint: "Seven cards for each idea, with every answer solved a second time", ready: Boolean(active?.graph?.concepts.length), go: () => run("generate", { requestId: `study-${crypto.randomUUID()}` }, "Writing the cards") },
    { op: "validate", label: "Check the cards", icon: ListChecks, hint: "Every rule, without a model: sources quoted exactly, parts in order, answers checked", ready: cards.length > 0, go: () => run("validate", {}, "Checking the cards") },
    { op: "preview", label: "Study them here", icon: Smartphone, hint: "Opens the cards you kept as they look on the phone", ready: reviewed && approvedCount > 0, go: () => run("preview", {}, "Opening the cards") },
  ];
  const making = adding || !pack;
  const ship = reviewed && approvedCount > 0;
  // The one thing to do now: the last step whose inputs exist; once every card is decided, the phone.
  const next = ship ? { label: "Send to phone", icon: Smartphone, hint: "A link and a QR code that give the cards once, within 15 minutes", go: () => run("send", {}, "Making a phone link") }
    : steps.slice(0, 3).filter(step => step.ready).at(-1);
  const undecided = cards.filter(card => card.status !== "approved" && card.status !== "dropped").length;
  if (snapshot.reading && !error) return <PaneLoading what="your cards" shape="rows" />;
  const open = id => { setPack(id); setAdding(false); setShowing("work"); setValidation(null); setPreview(""); setLink(null); setReceipt(null); setError(""); };
  const failed = snapshot.jobs.find(row => row.pack === pack && row.state === "failed");
  return <AppFrame className="nx-scroll-study" label="Scroll Study" showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show your card packs" listLabel="Your card packs"
    title={making ? "New cards from a note" : selected?.title || "Your cards"}
    status={busy || job ? <><Spinner size={14} /> {job ? `${job.stage}, ${job.progress.done} of ${job.progress.total}` : busy}</> : null}
    action={making || !next ? null : <Button variant="primary" icon={next.icon} title={next.hint} disabled={unavailable} onClick={next.go}>{next.label}</Button>}
    menu={making ? null : <Menu label="More for these cards" items={[
      ...steps.filter(step => step.ready && step.label !== next?.label).map(step => ({ id: step.op, label: step.label, icon: step.icon, hint: step.hint, disabled: unavailable, onSelect: step.go })),
      "-", ship && { id: "export", label: "Save as a file", icon: Download, hint: "A .scrollpack file with the cards you kept and their notes", disabled: unavailable, onSelect: () => run("pack", {}, "Saving") },
      { id: "read", label: "Read it again", icon: RotateCw, onSelect: () => void refresh().catch(cause => setError(cause.message)) }]} />}
    list={snapshot.packs.length ? <Section title="Your packs" action={<Button icon={Plus} onClick={() => { setAdding(true); setShowing("work"); }}>New</Button>}>
      {snapshot.packs.map(row => <Row key={row.id} title={row.title} line={row.subject === "physics" ? "Physics" : row.subject === "math" ? "Maths" : ""} current={!making && row.id === pack} onOpen={() => open(row.id)} />)}
    </Section> : null}>
    <div className="nx-desk-page">
      {error ? <p className="nx-desk-problem" role="alert"><Icon as={TriangleAlert} size={15} /><span><ErrorNotice error={error} /></span></p> : null}
      {making ? <form className={`nx-sst-drop${over ? " is-over" : ""}`} aria-label="Import a note" onSubmit={event => { event.preventDefault(); if (!unavailable) importNote(); }}
        onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={event => {
          event.preventDefault(); setOver(false);
          const note = droppedPath(event.dataTransfer);
          if (note) importNote(note); else setError("That file has no path on this PC. Drop it from Files, or type its path.");
        }}>
        <Icon as={FileUp} size={22} />
        <strong>Turn a maths or physics note into cards</strong>
        <p>Drop the note here, or type where it is. Each idea in it becomes seven short cards, and you keep or drop each one.</p>
        <label><span>The note</span><input ref={pathField} className="nx-input" aria-label="Study note path" placeholder={examplePath("Documents/waves.md")} value={path} onChange={event => setPath(event.target.value)} spellCheck={false} /></label>
        <div className="nx-desk-buttons">
          <select className="nx-input nx-desk-select" aria-label="Study subject" value={subject} onChange={event => setSubject(event.target.value)}><option value="math">Maths</option><option value="physics">Physics</option></select>
          <Button type="submit" variant="primary" icon={FileUp} loading={busy === "import"} disabled={unavailable || !path.trim()}>Read the note</Button>
        </div>
      </form> : <>
        {failed ? <p className="nx-desk-problem" role="alert"><Icon as={TriangleAlert} size={15} /><span><ErrorNotice error={failed.error} /></span></p> : null}
        {validation ? <p className="nx-desk-copy" role="status">{validation.ok ? "Every card passes the checks." : validation.errors.map(item => item.message).join(" ")}</p> : null}
        <Delivery receipt={receipt} link={link} />
        {!cards.length && !preview && next ? <p className="nx-desk-copy">Next: {next.label.toLowerCase()}. {next.hint}.</p> : null}
        {cards.length ? <p className="nx-desk-copy">{undecided ? `${undecided} ${undecided === 1 ? "card needs" : "cards need"} you to keep or drop ${undecided === 1 ? "it" : "them"}, then the pack can leave.` : `${approvedCount} ${approvedCount === 1 ? "card" : "cards"} ready for your phone.`}</p> : null}
        {preview ? <div className="nx-app-plate nx-sst-preview"><iframe title="Scroll Study approved pack" src={preview} /></div> : null}
        {active?.review?.chapters.map(chapter => {
          const waiting = chapter.cards.filter(row => row.status === "pending").length;
          return <Section key={chapter.id} title={chapter.name} action={waiting ? <Button disabled={unavailable} title="Keeps every card that is waiting; cards that need a look stay for you"
            onClick={() => run("review", { chapter: chapter.id, action: "approve" }, "Keeping them")}>Keep all {waiting}</Button> : null}>
            {chapter.cards.map(row => <Fold key={row.id} className={`nx-sst-card is-${row.status}`} label={<><span className="nx-sst-kind">{PART_LABELS[row.type] || row.type}</span><span className="nx-sst-name">{row.card.title || row.card.front || row.card.body?.slice(0, 80)}</span><span className="nx-sst-state">{STATUS_WORDS[row.status] || row.status}</span></>}>
              <p>{row.card.body}</p>
              {row.card.steps?.map((step, index) => <p key={index}>{index + 1}. {step.text}</p>)}
              {row.card.back ? <p><strong>Answer:</strong> {row.card.back}</p> : null}
              {row.card.answerCheck ? <p>{row.card.answerCheck.ok ? "Solved a second time with the same answer." : "A second solution came out different. Look at it before you keep it."}</p> : null}
              {row.flag ? <p role="alert">{row.flag.message}</p> : null}
              <div className="nx-desk-buttons">
                {row.status === "approved" ? null : <Button variant="outline" disabled={unavailable} onClick={() => decide(row, "approve")}>Keep</Button>}
                {row.status === "dropped" ? null : <Button disabled={unavailable} title="Leaves this card out of the pack" onClick={() => decide(row, "drop")}>Drop</Button>}
              </div>
            </Fold>)}
          </Section>;
        })}
        {selected?.cost?.costPerCard?.tokens != null ? <p className="nx-desk-muted">Writing one card cost about {Math.round(selected.cost.costPerCard.tokens)} tokens.</p> : null}
      </>}
    </div>
  </AppFrame>;
}
