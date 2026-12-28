import { useEffect, useState, useSyncExternalStore } from "react";
import { Check, CircleAlert, Download, Eye, Film, ImageOff, Images, Palette, RefreshCw, ScanSearch } from "lucide-react";

import "./nxDesignTaste.css";
import { callNx } from "./nxApi.js";
import { Button, Icon, Spinner } from "./nxPrimitives.jsx";
import { useNx } from "./nxStore.js";
import { os } from "./nxOsStore.js";
import { byline, clock, designCalls } from "./nxDesignTasteModel.js";

// Art direction in the chat, where the call sits: the pictures an agent found with neyvia.design.pictures as a strip
// (thumbnail, credit, licence, Use this), the directions neyvia.design.directions proposed as one card (Propose three
// more asks for a new set, never one already proposed), and a neyvia.design.check page check as a card with its
// findings and screenshots. The saved record (src/grant_agent/neyvia_design_taste.py) is the truth; cards read it
// through design_taste_command, thumbnails come from Neyvia's own cache (museum image servers refuse plain browser
// requests), and Use this downloads the picture into the chat's folder with its credit.

const records = new Map(); // id -> { status: "loading" | "ready" | "missing" | "error", row?, error? }
const thumbs = new Map(); // id|ref -> { status, url? }
const listeners = new Set();
const wanted = new Set();
let timer = 0;

const publish = () => { for (const listener of listeners) listener(); };
const subscribe = listener => { listeners.add(listener); return () => listeners.delete(listener); };

async function flush() {
  const ids = [...wanted];
  wanted.clear();
  if (!ids.length) return;
  try {
    const { records: rows = [] } = await callNx("design_taste_command", { op: "get", ids });
    const found = new Map(rows.filter(row => !row.missing).map(row => [row.id, row]));
    for (const id of ids) records.set(id, found.has(id) ? { status: "ready", row: found.get(id) } : { status: "missing" });
  } catch (error) {
    for (const id of ids) records.set(id, { status: "error", error: error?.message || "Saved results can't be read right now." });
  }
  publish();
}

function useRecord(id) {
  const entry = useSyncExternalStore(subscribe, () => (id ? records.get(id) : undefined));
  useEffect(() => {
    if (id && !records.has(id)) {
      records.set(id, { status: "loading" });
      wanted.add(id);
      clearTimeout(timer);
      timer = setTimeout(() => void flush(), 40); // the cards of one chat load in one request
    }
  }, [id]);
  return entry;
}

function useThumb(id, ref, has) {
  const key = `${id}|${ref}`;
  const entry = useSyncExternalStore(subscribe, () => thumbs.get(key));
  useEffect(() => {
    if (!has || thumbs.has(key)) return;
    thumbs.set(key, { status: "loading" });
    callNx("design_taste_command", { op: "thumb", id, ref })
      .then(result => thumbs.set(key, result?.dataUrl ? { status: "ready", url: result.dataUrl } : { status: "none" }))
      .catch(() => thumbs.set(key, { status: "none" }))
      .finally(publish);
  }, [key, has]); // eslint-disable-line react-hooks/exhaustive-deps
  return has ? entry : { status: "none" };
}

// ---------------------------------------------------------------- pictures

function Picture({ record, row, project }) {
  const thumb = useThumb(record.id, row.ref, row.hasThumb);
  const [busy, setBusy] = useState(false);
  const used = record.used?.[row.ref];
  const video = row.media === "video";
  const use = async () => {
    setBusy(true);
    try {
      const result = await callNx("design_taste_command", { op: "use", id: record.id, ref: row.ref, ...(project ? { project } : {}) });
      if (result?.record) { records.set(record.id, { status: "ready", row: result.record }); publish(); }
      const saved = result?.saved?.[0];
      os.notify(saved ? { level: "success", message: `Saved ${saved.file} with its credit.` }
        : { level: "error", message: result?.failed?.[0]?.error || "The picture didn't download." });
    } catch (error) {
      os.notify({ level: "error", message: error?.message || "The picture didn't download." });
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className={`nx-dt-pic${used ? " is-used" : ""}`}>
      <a className="nx-dt-frame" href={row.page} target="_blank" rel="noreferrer" title="Open the source page">
        {thumb?.status === "ready" ? <img src={thumb.url} alt={row.title} loading="lazy" decoding="async" />
          : thumb?.status === "loading" ? <span className="nx-dt-wait"><Spinner size={12} /></span>
          : <span className="nx-dt-wait"><Icon as={ImageOff} size={18} /><span>No preview</span></span>}
        {video ? <span className="nx-dt-badge"><Icon as={Film} size={11} />{clock(row.duration) || "clip"}</span> : null}
      </a>
      <div className="nx-dt-meta">
        <span className="nx-dt-title" title={row.title}>{row.title}</span>
        {byline(row) ? <span className="nx-dt-by" title={byline(row)}>{byline(row)}</span> : null}
        <span className="nx-dt-lic">
          <span className="nx-dt-chip">{row.licence || "Licence on the page"}</span>
          <span className="nx-dt-fine">{row.creditRequired ? "Credit required" : "Credit anyway"}</span>
        </span>
        {used ? (
          <span className="nx-dt-saved" title={used.file}><Icon as={Check} size={12} />{used.file}</span>
        ) : (
          <Button size="sm" variant="outline" icon={Download} loading={busy} disabled={!project} title={project ? `Download into ${project}` : "No folder is known for this chat"}
            onClick={() => void use()}>Use this</Button>
        )}
      </div>
    </li>
  );
}

function PictureStrip({ call, sessionId }) {
  const entry = useRecord(call.id);
  const session = useNx(state => state.sessions[sessionId]);
  const record = entry?.row;
  const label = record?.query || call.query || "the subject";
  if (call.running && !record) {
    return <div className="nx-dt is-pending" role="status"><Spinner size={11} /><span>Looking for pictures of “{label}”</span></div>;
  }
  if (!record) {
    if (entry?.status === "missing" || entry?.status === "error") return null;
    return <div className="nx-dt is-pending" role="status"><Spinner size={11} /><span>Loading pictures of “{label}”</span></div>;
  }
  const items = record.items || [];
  const project = record.project || session?.cwd || "";
  const video = record.media === "video";
  return (
    <section className="nx-dt" aria-label={`${video ? "Footage" : "Pictures"} found for ${label}`} data-nx-design-pictures={record.id}>
      <header className="nx-dt-head">
        <Icon as={video ? Film : Images} size={14} className="nx-dt-mark" />
        <strong>{video ? "Footage" : "Pictures"} of “{label}”</strong>
        <span className="nx-dt-count">{items.length ? `${items.length} found, open licences` : "nothing usable"}</span>
      </header>
      {items.length ? (
        <ul className="nx-dt-strip" role="list">
          {items.map(row => <Picture key={row.ref} record={record} row={row} project={project} />)}
        </ul>
      ) : (
        <p className="nx-dt-note">Try fewer words, the place's own name for things, or a medium such as postcard, old map or engraving.</p>
      )}
      {record.failed?.length ? <p className="nx-dt-note">Not searched: {record.failed.map(row => row.source).join(", ")}.</p> : null}
      {items.length ? <p className="nx-dt-note">These show the subject's world. Credit them on the page; never present one as the client's own.</p> : null}
    </section>
  );
}

// ---------------------------------------------------------------- directions

function Swatches({ palette }) {
  const chips = [["Ground", palette?.bg], ["Ink", palette?.ink], ["Accent", palette?.accent], ...((palette?.fields || []).slice(0, 1).map(field => ["Field", field.bg]))];
  return (
    <span className="nx-dt-swatches" aria-label={`Palette ${palette?.name || ""}`}>
      {chips.filter(([, colour]) => colour).map(([name, colour]) => <span key={name} className="nx-dt-swatch" style={{ background: colour }} title={`${name} ${colour}`} />)}
    </span>
  );
}

function Direction({ row, chosen }) {
  const face = row.type?.display?.family || row.type?.name;
  return (
    <li className={`nx-dt-dir${chosen ? " is-chosen" : ""}`}>
      <div className="nx-dt-poster" style={{ background: row.palette?.bg, color: row.palette?.ink }}>
        <span className="nx-dt-poster-name">{row.name}</span>
        <span className="nx-dt-poster-accent" style={{ background: row.palette?.accent }} />
      </div>
      <div className="nx-dt-dir-body">
        {chosen ? <span className="nx-dt-title">{row.name}<span className="nx-dt-chip is-chosen">Chosen</span></span> : null}
        <p className="nx-dt-idea">{row.idea}</p>
        <span className="nx-dt-facts"><Swatches palette={row.palette} /><span>{row.palette?.name}</span></span>
        <span className="nx-dt-facts">{face}{row.type?.text?.family && row.type.text.family !== face ? ` with ${row.type.text.family}` : ""} · {row.hero?.name}</span>
        {row.sections?.length ? <span className="nx-dt-fine">{row.sections.map(section => section.name).join(" → ")}</span> : null}
      </div>
    </li>
  );
}

function DirectionsCard({ call }) {
  const entry = useRecord(call.id);
  const record = entry?.row;
  // The first proposal keeps the chain of "three more" sets; the card shows the newest one.
  const latest = useRecord(record?.again?.at(-1));
  const [busy, setBusy] = useState(false);
  if (call.running && !record) return <div className="nx-dt is-pending" role="status"><Spinner size={11} /><span>Proposing art directions</span></div>;
  if (!record) return null;
  const shown = latest?.row || record;
  const rows = shown.chosen ? [shown.chosen] : shown.options || [];
  const sets = 1 + (record.again?.length || 0);
  const more = async () => {
    setBusy(true);
    try {
      const result = await callNx("design_taste_command", { op: "again", id: shown.id });
      records.set(result.record.id, { status: "ready", row: result.record });
      records.set(record.id, { status: "ready", row: { ...record, again: result.again } });
      publish();
    } catch (error) {
      os.notify({ level: "error", message: error?.message || "No more directions could be proposed." });
    } finally {
      setBusy(false);
    }
  };
  const title = shown.chosen ? "Art direction" : sets > 1 ? `${rows.length === 3 ? "Three" : rows.length === 2 ? "Two" : "One"} more direction${rows.length === 1 ? "" : "s"} proposed` : "Three directions proposed";
  return (
    <section className="nx-dt" aria-label="Art direction" data-nx-design-directions={record.id}>
      <header className="nx-dt-head">
        <Icon as={Palette} size={14} className="nx-dt-mark" />
        <strong>{title}</strong>
        <span className="nx-dt-count" title={record.input?.brief}>{record.input?.brief}</span>
      </header>
      <ul className={`nx-dt-dirs${shown.chosen ? " is-one" : ""}`} role="list">
        {rows.map(row => <Direction key={row.id} row={row} chosen={Boolean(shown.chosen)} />)}
      </ul>
      {shown.chosen ? null : (
        <footer className="nx-dt-foot">
          <p className="nx-dt-note">
            {shown.exhausted ? "That's every direction the library has for this brief. " : ""}
            Tell the agent which one to build by its name{sets > 1 ? `; set ${sets} of ${sets}, none repeated` : ""}.
          </p>
          {shown.exhausted ? null : (
            <Button size="sm" variant="outline" icon={RefreshCw} loading={busy} onClick={() => void more()}
              title="A new set for the same brief; none of the directions already proposed">Propose three more</Button>
          )}
        </footer>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- page check

const SCREEN_NAME = width => (width >= 1100 ? "Desktop" : width >= 600 ? "Tablet" : "Phone");

function Shot({ record, width, count }) {
  const [index, setIndex] = useState(0);
  const key = `${record.id}|${width}|${index}`;
  const entry = useSyncExternalStore(subscribe, () => thumbs.get(key));
  useEffect(() => {
    if (thumbs.has(key)) return;
    thumbs.set(key, { status: "loading" });
    callNx("design_taste_command", { op: "shot", id: record.id, width: Number(width), index })
      .then(result => thumbs.set(key, result?.dataUrl ? { status: "ready", url: result.dataUrl } : { status: "none" }))
      .catch(() => thumbs.set(key, { status: "none" }))
      .finally(publish);
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const label = `${SCREEN_NAME(Number(width))} ${width} px, screen ${index + 1} of ${count}`;
  return (
    <li className="nx-dt-shot">
      <button type="button" className="nx-dt-frame" title={count > 1 ? "Show the next screen" : label} aria-label={label}
        onClick={() => count > 1 && setIndex((index + 1) % count)}>
        {entry?.status === "ready" ? <img src={entry.url} alt={label} loading="lazy" decoding="async" />
          : entry?.status === "loading" ? <span className="nx-dt-wait"><Spinner size={12} /></span>
          : <span className="nx-dt-wait"><Icon as={ImageOff} size={18} /><span>No screenshot</span></span>}
      </button>
      <span className="nx-dt-fine">{label}</span>
    </li>
  );
}

function CheckCard({ call }) {
  const entry = useRecord(call.id);
  const record = entry?.row;
  const page = record?.url || call.url || "the page";
  if (call.running && !record) return <div className="nx-dt is-pending" role="status"><Spinner size={11} /><span>Checking {page} at three widths</span></div>;
  if (!record) return null;
  // What to fix leads; what to look at follows, each in the order the rules found it.
  const findings = [...(record.findings || [])].sort((a, b) => (b.level === "FAIL") - (a.level === "FAIL"));
  const name = String(page).split(/[\\/]/).filter(Boolean).at(-1) || page;
  return (
    <section className="nx-dt" aria-label={`Page check of ${name}`} data-nx-design-check={record.id}>
      <header className="nx-dt-head">
        <Icon as={ScanSearch} size={14} className="nx-dt-mark" />
        <strong>Page check</strong>
        <span className="nx-dt-count" title={page}>{name}</span>
        <span className={`nx-dt-chip${record.fails ? " is-fail" : " is-pass"}`}>
          {record.fails ? `${record.fails} to fix` : "Nothing to fix"}{record.warns ? ` · ${record.warns} to look at` : ""}
        </span>
      </header>
      {findings.length ? (
        <ul className="nx-dt-findings" role="list">
          {findings.slice(0, 8).map((row, position) => (
            <li key={`${row.id}-${row.width}-${position}`} className={row.level === "FAIL" ? "is-fail" : ""}>
              <Icon as={row.level === "FAIL" ? CircleAlert : Eye} size={13} role="img" aria-hidden={false} aria-label={row.level === "FAIL" ? "To fix" : "To look at"} />
              <span><strong>{row.message}</strong>{row.fix ? <em>{row.fix}</em> : null}</span>
            </li>
          ))}
          {findings.length > 8 ? <li className="nx-dt-fine">and {findings.length - 8} more in the report</li> : null}
        </ul>
      ) : <p className="nx-dt-note">The house rules found nothing to fix. That is the floor; judge the screenshots yourself.</p>}
      {record.errors?.length ? <p className="nx-dt-note">Not measured: {record.errors.map(row => `${row.width} px`).join(", ")}.</p> : null}
      <ul className="nx-dt-shots" role="list">
        {Object.entries(record.shots || {}).filter(([, count]) => count > 0).sort(([a], [b]) => Number(b) - Number(a)).map(([width, count]) => <Shot key={width} record={record} width={width} count={count} />)}
      </ul>
    </section>
  );
}

/** Every design card for one rendered thread block. */
export function NxDesignTasteCards({ block, sessionId }) {
  const calls = designCalls(block);
  if (!calls.length) return null;
  return calls.map(({ item, call }) => call.tool === "pictures"
    ? <PictureStrip key={item.id} call={call} sessionId={sessionId} />
    : call.tool === "check" ? <CheckCard key={item.id} call={call} />
    : <DirectionsCard key={item.id} call={call} />);
}
