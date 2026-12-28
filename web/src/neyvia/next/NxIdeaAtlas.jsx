import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowRight, Check, ChevronLeft, CircleHelp, Compass, FlaskConical, Minus, Plus, RotateCcw, Search, Sparkles, X } from "lucide-react";
import { Button, Icon, IconButton, Segmented, Spinner, local } from "./nxPrimitives.jsx";
import { DisclosureSummary } from "./NxDisclosure.jsx";
import { Empty, Fold, Menu, Page, Row, Section } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { docsCall } from "./nxDocsApi.js";
import { AREA_STATE, areaShares, atlasPoint, atlasNeighbours, fromOpenAtlas, scoreLabel, scoreOrder, sentNote, VIEW_COPY } from "./nxIdeaAtlasModel.js";
import { sendToChat } from "./nxGenUi.js";
import { NxAtlasBrief } from "./NxAtlasBrief.jsx";
import { noticeWords } from "./nxErrorModel.js";
import { reducedMotion } from "./nxMorph.js";
import { when } from "./nxWhen.js";
import "./nxIdeaAtlas.css";
import "./nxWork.css";

// Idea Atlas, beside a chat or on its own screen. It opens on a list: the questions agents looked into, and the labs. One
// opened reads as a document (NxAtlasBrief) with how the agent got there folded under it; its map is one press away. It
// reads and runs the options engine's atlas through POST /api/ui/atlas.

const fixtures = () => import.meta.env?.DEV === true && /[?&]fixtures=1/.test(globalThis.location?.search || "") && /[?&]atlas=/.test(globalThis.location?.search || "");
const atlasCall = async (op, args) => (import.meta.env?.DEV && fixtures() ? (await import("./nxAtlasFixture.js")).fixtureAtlas(op) : docsCall("atlas", op, args));

function Bars({ scores, floors }) {
  const rows = Object.entries(scores || {}).filter(([k]) => k !== "overall" && k !== "measured").sort(([a], [b]) => scoreOrder(a) - scoreOrder(b));
  return <ul className="nx-atlas-bars">{rows.map(([key, value]) => {
    const floor = floors?.[key];
    const ok = floor == null || value >= floor;
    return <li key={key}>
      <span className="nx-atlas-bar-label">{scoreLabel(key)}</span>
      <span className="nx-atlas-bar" aria-hidden="true"><span className={ok ? "is-ok" : "is-low"} style={{ width: `${Math.round(value * 100)}%` }} />{floor != null ? <i style={{ left: `${floor * 100}%` }} /> : null}</span>
      <span className="nx-atlas-bar-value">{Math.round(value * 100)}{floor != null ? <small> of {Math.round(floor * 100)} needed</small> : null}</span>
    </li>;
  })}</ul>;
}

function Verdict({ judge, untested = false }) {
  if (!judge) return untested ? <span className="nx-atlas-verdict is-untested">Not tested yet</span> : null;
  return <span className={`nx-atlas-verdict ${judge.passed ? "is-pass" : "is-fail"}`}>
    <Icon as={judge.passed ? Check : X} size={14} />{judge.passed ? "Passed its test" : "Did not pass"}, {Math.round((judge.scores?.overall || 0) * 100)}
  </span>;
}

function CandidateCard({ c, onPick }) {
  const [rules, setRules] = useState(false);
  return <div className="nx-atlas-card">
    <h4>{c.title}</h4>
    <Verdict judge={c.judge} untested />
    <p>{c.text}</p>
    <Bars scores={c.judge?.scores} floors={c.judge?.metrics?.floors} />
    {c.judge ? <><h5>What the test saw</h5>
      <ul className="nx-atlas-evidence">{(c.judge.evidence || []).map((line, i) => <li key={i}>{line}</li>)}</ul></>
      : <p className="nx-atlas-muted">Not tested yet. An idea passes on a real result, never on an opinion.</p>}
    <dl className="nx-atlas-facts">
      {c.servesTitles?.length ? <><dt>{c.servesTitles.length > 1 ? "Goals it serves" : "Goal it serves"}</dt><dd>{c.servesTitles.join("; ")}</dd></>
        : c.goal ? <><dt>Closest goal</dt><dd>{c.goal.title}</dd></> : null}
      {c.summary ? <><dt>What was done</dt><dd>{c.summary}</dd></> : null}
      {c.landing ? <><dt>Aimed at</dt><dd>an empty spot{c.anchors?.length ? ` next to ${c.anchors.slice(0, 2).join(" and ")}` : ""}; it {c.landing.plain}.</dd></> : null}
      {c.novelty != null ? <><dt>How new</dt><dd>{Math.round(c.novelty * 100)} away from the five closest things that exist (0 = a copy).</dd></> : null}
      {c.closest?.length ? <><dt>Closest existing</dt><dd>{c.closest.map((g, i) => <button key={g.id} type="button" className="nx-atlas-link" onClick={() => onPick({ type: "item", id: g.id })}>{g.title}{i < c.closest.length - 1 ? "," : ""}</button>)}</dd></> : null}
      {c.archive ? <><dt>Kept</dt><dd>{c.archive.kept ? "Yes, the best of its kind so far." : "No, a better one of its kind is kept."}</dd></> : null}
      {c.lensInstruction ? <><dt>How it was made</dt><dd>{c.lensInstruction}</dd></> : null}
    </dl>
    {c.genome ? <Button size="sm" aria-expanded={rules} onClick={() => setRules(v => !v)}>{rules ? "Hide the rules that were tested" : "Show the rules that were tested"}</Button> : null}
    {rules && c.genome ? <pre className="nx-atlas-rules">{JSON.stringify(c.genome, null, 2)}</pre> : null}
  </div>;
}

function ItemCard({ item, items, onPick }) {
  const near = atlasNeighbours(item, items, 5);
  const tags = [...["camera", "pillar", "acquire", "time", "platform", "input", "session"].map(k => item[k]).filter(Boolean), ...(item.tags || [])];
  const proof = ["claimed only", "thinly proven", "proven", "strongly proven"][item.proven];
  const traits = [...tags, item.onboarding ? `easy to start ${item.onboarding} of 5` : "", item.depth ? `depth ${item.depth} of 5` : "",
    ...Object.entries(item.measures || {}).map(([key, value]) => `${key.replace(/([A-Z])/g, " $1").toLowerCase()} ${value}`)].filter(Boolean).join(", ");
  return <div className="nx-atlas-card">
    <h4>{item.title}{item.year ? <small>, {item.year}</small> : null}</h4>
    {item.kind !== "existing" ? <span className="nx-atlas-verdict is-note">{item.kind === "goal" ? "A goal" : "Your brief and notes"}</span> : null}
    {item.kind === "existing" && proof ? <span className={`nx-atlas-verdict ${item.proven >= 2 ? "is-pass" : "is-untested"}`}>{proof}</span> : null}
    <p>{item.text}</p>
    {item.source ? <p className="nx-atlas-muted">Source: {item.source}</p> : null}
    {traits ? <p className="nx-atlas-muted nx-atlas-tags">{traits}</p> : null}
    <h5>Closest on the map</h5>
    <div className="nx-atlas-chips">{near.map(n => <button key={n.id} type="button" onClick={() => onPick({ type: "item", id: n.id })}>{n.title}</button>)}</div>
  </div>;
}

function TargetCard({ t, index, running, onExplore, onPick, open = false }) {
  return <div className="nx-atlas-card">
    <h4>Empty spot {index + 1}</h4>
    <p>{t.why}</p>
    <h5>Proven things beside it</h5>
    <div className="nx-atlas-chips">{(t.anchorIds || []).map((id, i) => <button key={id} type="button" onClick={() => onPick({ type: "item", id })}>{t.anchorTitles[i]}</button>)}</div>
    <p className="nx-atlas-muted">Closeness to your brief: {Math.round((t.relevance || 0) * 100)} of 100.</p>
    {open ? <p className="nx-atlas-muted">Ask the agent in this chat for an idea here, spot {t.id}.</p>
      : <Button size="sm" variant="outline" icon={Sparkles} disabled={running} onClick={() => onExplore([t.id])}>{running ? "Testing…" : "Invent and test ideas here"}</Button>}
  </div>;
}

function AtlasMap({ data, view, selected, onPick }) {
  const svg = useRef(null);
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const [zoom, setZoom] = useState({ k: 1, x: 0, y: 0 });
  const drag = useRef(null);
  const items = data.map.items;
  const candidates = useMemo(() => {
    const byId = new Map();
    for (const c of data.latest || []) byId.set(c.id, { ...c, layer: "latest" });
    for (const c of data.archive?.elites || []) byId.set(c.id, { ...c, layer: "elite" });
    return [...byId.values()];
  }, [data]);
  const size = 100;
  // One screen pixel in map units, so names keep the app's text size at any width and zoom.
  const [wide, setWide] = useState(0);
  useEffect(() => {
    const seen = new ResizeObserver(([entry]) => setWide(entry.contentRect.width));
    seen.observe(svg.current);
    return () => seen.disconnect();
  }, []);
  const at = (row, kind) => atlasPoint(row, kind, view);
  const toScreen = ([x, y]) => [x * size, (1 - y) * size];
  const reset = () => setZoom({ k: 1, x: 0, y: 0 });
  useEffect(reset, [view]);
  const wheel = useCallback(event => {
    event.preventDefault();
    const rect = svg.current.getBoundingClientRect();
    const px = (event.clientX - rect.left) / rect.width * size, py = (event.clientY - rect.top) / rect.height * size;
    setZoom(z => {
      const k = Math.max(1, Math.min(6, z.k * (event.deltaY < 0 ? 1.2 : 1 / 1.2)));
      return { k, x: px - (px - z.x) * k / z.k, y: py - (py - z.y) * k / z.k };
    });
  }, []);
  useEffect(() => {
    const node = svg.current;
    node?.addEventListener("wheel", wheel, { passive: false });
    return () => node?.removeEventListener("wheel", wheel);
  }, [wheel]);
  const step = factor => setZoom(z => { const k = Math.max(1, Math.min(6, z.k * factor)); return { k, x: 50 - (50 - z.x) * k / z.k, y: 50 - (50 - z.y) * k / z.k }; });
  const r = 1 / zoom.k;
  const px = size / (wide || 600) / zoom.k;
  const isSel = (type, id) => selected?.type === type && selected?.id === id;
  const copy = VIEW_COPY[view];
  const axes = view === "similar" ? data.map.axes : copy.axes;
  // Threads from the selection to what it is built on: an idea to its closest existing work, an empty spot to its
  // proven neighbours, a thing to its nearest things. The eye sees the neighbourhood without reading a list.
  const threads = useMemo(() => {
    if (!selected || view !== "similar") return [];
    const byId = new Map(items.map(item => [item.id, item]));
    const ends = ids => (ids || []).map(id => byId.get(id)).filter(Boolean).map(item => atlasPoint(item, "item", view));
    if (selected.type === "candidate") { const c = candidates.find(row => row.id === selected.id); return c ? ends((c.closest || []).map(n => n.id)).map(to => [atlasPoint(c, "candidate", view), to]) : []; }
    if (selected.type === "target") { const t = data.targets.find(row => row.id === selected.id); return t ? ends(t.anchorIds).map(to => [t.xy, to]) : []; }
    const item = byId.get(selected.id);
    return item ? atlasNeighbours(item, items, 4).map(n => [[item.x, item.y], [n.x, n.y]]) : [];
  }, [selected, view, items, candidates, data.targets]);
  const points = [
    ...items.map(item => ({ pick: { type: "item", id: item.id }, at: toScreen(at(item, "item")) })),
    ...(view === "similar" ? data.targets.map(t => ({ pick: { type: "target", id: t.id }, at: toScreen(t.xy) })) : []),
    ...candidates.map(c => ({ pick: { type: "candidate", id: c.id }, at: toScreen(at(c, "candidate")) })),
  ];
  // Arrow keys walk from the chosen point to the nearest one that way; plus and minus zoom.
  const keys = event => {
    if (event.key === "+" || event.key === "=") { event.preventDefault(); step(1.4); return; }
    if (event.key === "-") { event.preventDefault(); step(1 / 1.4); return; }
    const way = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
    if (!way) return;
    event.preventDefault();
    const from = points.find(point => isSel(point.pick.type, point.pick.id))?.at || [size / 2, size / 2];
    const next = points.map(point => { const dx = point.at[0] - from[0], dy = point.at[1] - from[1]; const along = dx * way[0] + dy * way[1]; return { ...point, along, cost: along + 2 * Math.abs(dx * way[1] + dy * way[0]) }; })
      .filter(point => point.along > .01).sort((a, b) => a.cost - b.cost)[0];
    if (next) onPick(next.pick);
  };
  // An area's name stays inside the map, on the line of the area that covers no point and no other name; the top or
  // bottom edge first.
  const placed = [];
  const place = (x, y, w, words) => {
    const line = 14 * px, long = Math.min(words.length * 6.8 * px, size - 12 * px);
    const left = Math.max(6 * px, Math.min(x + 10 * px, size - long - 6 * px));
    const top = Math.max(y, 0), end = Math.min(y + w, size), lines = [];
    for (let at = top + 18 * px; at <= end - 6 * px; at += line) lines.push(at);
    lines.sort((a, b) => Math.min(a - top, end - a) - Math.min(b - top, end - b));
    const covers = at => points.filter(({ at: [cx, cy] }) => cx > left - 4 && cx < left + long + 4 && cy > at - line - 3 && cy < at + 4).length
      + placed.filter(name => name.left < left + long && name.left + name.long > left && Math.abs(name.at - at) < line * 1.4).length * 3;
    const best = lines.reduce((found, at) => { const over = covers(at); return over < found.over ? { at, over } : found; }, { at: top + 18 * px, over: Infinity });
    placed.push({ left, long, at: best.at });
    return { x: left, y: best.at };
  };
  const open = data.kind === "open";
  const marks = [
    ["dot", open ? "exists already" : "existing game", items.some(item => item.kind === "existing")],
    ["note", open ? "a goal" : "your brief", items.some(item => item.kind !== "existing")],
    ["target", "empty spot", view === "similar" && data.targets.length],
    ["elite", "best of its kind", candidates.some(c => c.layer === "elite")],
    ["pass", "passed", candidates.some(c => c.layer !== "elite" && c.judge?.passed)],
    ["fail", "did not pass", candidates.some(c => c.judge && !c.judge.passed)],
    ["wait", "not tested yet", candidates.some(c => !c.judge)],
    ["fog", "not looked at", view === "similar" && (data.regions || []).some(region => region.box && !region.ideas)],
  ].filter(mark => mark[2]);
  const named = [axes?.x?.low, axes?.x?.high, axes?.y?.low, axes?.y?.high].every(word => word && word !== "-");
  return <figure className="nx-atlas-figure">
    <div className="nx-atlas-zoom" role="group" aria-label="Zoom">
      <span className="nx-atlas-muted">Scroll to zoom, drag to move.</span>
      <IconButton icon={Plus} label="Zoom in" onClick={() => step(1.4)} />
      <IconButton icon={Minus} label="Zoom out" onClick={() => step(1 / 1.4)} />
      <IconButton icon={RotateCcw} label="Reset the view" onClick={reset} />
    </div>
    <svg ref={svg} viewBox={`0 0 ${size} ${size}`} className="nx-atlas-svg" role="group" tabIndex={0} style={{ "--nx-atlas-halo": `${3 * px}px` }} aria-label={`Map of ${points.length} points. Arrow keys go from one to the next.`} onKeyDown={keys}
      onPointerDown={event => { if (event.target.closest("[data-pick]")) return; drag.current = { x: event.clientX, y: event.clientY, z: zoom }; event.currentTarget.setPointerCapture(event.pointerId); }}
      onPointerMove={event => { const d = drag.current; if (!d) return; const rect = svg.current.getBoundingClientRect(); setZoom({ ...d.z, x: d.z.x + (event.clientX - d.x) / rect.width * size, y: d.z.y + (event.clientY - d.y) / rect.height * size }); }}
      onPointerUp={() => { drag.current = null; }}>
      <defs>
        <filter id={`${uid}-land`} x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="3.2" /></filter>
        <filter id={`${uid}-glow`} x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="1.1" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
        <pattern id={`${uid}-dots`} width="5" height="5" patternUnits="userSpaceOnUse"><circle cx="2.5" cy="2.5" r=".22" className="nx-atlas-speck" /></pattern>
        <pattern id={`${uid}-fog`} width="2.4" height="2.4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="2.4" className="nx-atlas-hatch" /></pattern>
      </defs>
      <g transform={`translate(${zoom.x} ${zoom.y}) scale(${zoom.k})`}>
        <rect x="0" y="0" width={size} height={size} className="nx-atlas-ground" />
        <rect x="0" y="0" width={size} height={size} fill={`url(#${uid}-dots)`} />
        {/* Land: where existing things gather, the map glows. Empty water between glows is where ideas may be hiding. */}
        {view === "similar" ? <g filter={`url(#${uid}-land)`} className="nx-atlas-land" aria-hidden="true">
          {items.filter(item => item.kind === "existing").map(item => { const [x, y] = toScreen(at(item, "item")); return <circle key={item.id} cx={x} cy={y} r={3.2 + (item.acclaim || 1)} />; })}
        </g> : null}
        {view === "similar" ? (data.regions || []).filter(region => region.box).map(region => { const [bx, by, side] = region.box; const x = bx * size, y = (1 - by - side) * size, w = side * size; const name = region.label || region.name; return <g key={region.id} className={`nx-atlas-region${region.ideas ? " is-looked" : ""}`}>
          {region.ideas ? null : <rect x={x} y={y} width={w} height={w} fill={`url(#${uid}-fog)`} className="nx-atlas-fog" />}
          {region.ideas ? null : <rect x={x + .5} y={y + .5} width={w - 1} height={w - 1} rx="1.6" className="nx-atlas-region-edge" />}
          <text {...place(x, y, w, name)} fontSize={12 * px}>{name}</text>
        </g>; }) : null}
        {threads.map(([from, to], index) => { const [x1, y1] = toScreen(from), [x2, y2] = toScreen(to); return <line key={index} x1={x1} y1={y1} x2={x2} y2={y2} className="nx-atlas-thread" />; })}
        {items.map(item => { const [x, y] = toScreen(at(item, "item")); const note = item.kind !== "existing"; return <g key={item.id} data-pick className={`nx-atlas-dot${note ? " is-note" : ""} is-proof-${item.acclaim || 1}${isSel("item", item.id) ? " is-selected" : ""}`} onClick={() => onPick({ type: "item", id: item.id })}>
          {note ? <rect x={x - 1.5 * r} y={y - 1.5 * r} width={3 * r} height={3 * r} rx={.4 * r} transform={`rotate(45 ${x} ${y})`} filter={`url(#${uid}-glow)`} /> : <circle cx={x} cy={y} r={(0.7 + 0.42 * (item.acclaim || 1)) * r} />}
          <title>{item.title}</title>
          <text x={x > size * .66 ? x - 14 * px : x + 14 * px} y={y + 4 * px} textAnchor={x > size * .66 ? "end" : "start"} fontSize={13 * px} className={zoom.k >= 2.2 || isSel("item", item.id) || item.id === `${data.brief}-brief` ? "is-shown" : ""}>{item.title}</text>
        </g>; })}
        {view === "similar" ? data.targets.map((t, i) => { const [x, y] = toScreen(t.xy); return <g key={t.id} data-pick className={`nx-atlas-target${isSel("target", t.id) ? " is-selected" : ""}`} onClick={() => onPick({ type: "target", id: t.id })}>
          <circle cx={x} cy={y} r={3.3 * Math.max(.5, r)} /><text x={x} y={y + 1 * Math.max(.5, r)} fontSize={2.8 * Math.max(.5, r)}>{i + 1}</text><title>{`Empty spot ${i + 1}: next to ${t.anchorTitles.slice(0, 2).join(" and ")}`}</title>
        </g>; }) : null}
        {candidates.map(c => { const [x, y] = toScreen(at(c, "candidate")); const pass = c.judge?.passed; const s = (c.layer === "elite" ? 2.4 : 1.7) * r; return <g key={c.id} data-pick className={`nx-atlas-cand ${pass ? "is-pass" : c.judge ? "is-fail" : "is-untested"}${c.layer === "elite" ? " is-elite" : ""}${isSel("candidate", c.id) ? " is-selected" : ""}`} onClick={() => onPick({ type: "candidate", id: c.id })}>
          <polygon points={c.layer === "elite" ? star(x, y, s) : `${x},${y - s} ${x + s},${y + s * .8} ${x - s},${y + s * .8}`} filter={pass ? `url(#${uid}-glow)` : undefined} />
          <title>{`${c.title} (${pass ? "passed" : c.judge ? "did not pass" : "not tested yet"})`}</title>
        </g>; })}
      </g>
    </svg>
    <figcaption className="nx-atlas-axes">
      {named ? <><span className="nx-atlas-axis-x"><span>← {axes.x.low}</span><span>{axes.x.high} →</span></span>
      <span className="nx-atlas-axis-y">↑ {axes.y.high}, ↓ {axes.y.low}</span></> : null}
      <span className="nx-atlas-legend">{marks.map(([id, word]) => <span key={id}><i className={`lg-${id}`} />{word}</span>)}</span>
    </figcaption>
  </figure>;
}

function star(x, y, s) {
  return Array.from({ length: 10 }, (_, i) => { const a = -Math.PI / 2 + i * Math.PI / 5, rr = i % 2 ? s * .45 : s; return `${x + rr * Math.cos(a)},${y + rr * Math.sin(a)}`; }).join(" ");
}

function IdeaRows({ rows, onPick }) {
  return <ul>{rows.map(c => <li key={c.id}><button type="button" onClick={() => onPick({ type: "candidate", id: c.id })}><span>{c.title}</span><Verdict judge={c.judge} untested /></button></li>)}</ul>;
}

// An agent-made atlas, said for a person: how much of the option space has been looked at, area by area, and
// what to do about it. Every "send" hands one ready sentence to the chat beside the panel; the map is one tap away.
const numbered = (label, count) => `${label}, ${count}`;

/** An atlas made in a chat, for a person: the advice first, what to do next, and how the agent got there folded under it. */
function Overview({ data, items, picked, onPick, onAsk, sent, detail, sessionId }) {
  const people = data.people;
  const shares = areaShares(people.areas);
  const [looked, total] = people.numbers.areas;
  const [areasOpen, setAreasOpen] = useState(!data.proposal);
  const jump = id => { setAreasOpen(true); requestAnimationFrame(() => document.getElementById(`nx-atlas-area-${id}`)?.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" })); };
  const ideaById = new Map(data.latest.map(idea => [idea.id, idea]));
  const moves = <ol>{people.moves.map(move => <li key={move.label}><button type="button" onClick={() => onAsk(move.label, move.ask)}><span>{move.label}</span>{sent[move.label] ? <em>{sent[move.label]}</em> : <Icon as={ArrowRight} size={14} />}</button></li>)}</ol>;
  return (
    <div className="nx-atlas-over">
      {data.proposal ? <NxAtlasBrief data={{ title: data.briefInfo.title, question: data.briefInfo.question, brief: data.proposal }} sessionId={sessionId} /> : (
        <>
          {people.moves.length ? <Section title="What to do next" hint="One press tells the agent in this chat." className="nx-atlas-moves">{moves}</Section> : null}
          {data.toDecide.length ? <Section title="Still to decide"><ul className="nx-atlas-asks">{data.toDecide.map(row => <li key={row.area}><strong>{row.what}</strong> {row.ask}</li>)}</ul></Section> : null}
          {data.openQuestions.length ? <Section title="You asked, and there is no answer yet"><ul className="nx-atlas-asks">{data.openQuestions.map(question => <li key={question}>{question}</li>)}</ul></Section> : null}
        </>
      )}
      <div className="nx-wk-folds">
        {data.proposal && people.moves.length ? <Fold label="What to do next" className="nx-atlas-moves">{moves}</Fold> : null}
        <Fold label={`How much was looked at: ${looked} of ${total} areas`} className="nx-atlas-cover">
          <p>{people.headline.split(". ").slice(1).join(". ") || people.headline}</p>
          <div className="nx-atlas-strip" role="group" aria-label="Each area, sized by how much already exists there">
            {people.areas.map((area, index) => <button key={area.id} type="button" className={`is-${AREA_STATE[area.state].tone}`} style={{ flexGrow: shares[index], "--i": index }}
              title={`${area.label}: ${AREA_STATE[area.state].label.toLowerCase()}`} aria-label={`${area.label}: ${AREA_STATE[area.state].label}`} onClick={() => jump(area.id)} />)}
          </div>
          <ul className="nx-atlas-legend" aria-hidden="true">{Object.values(AREA_STATE).map(state => <li key={state.tone} className={`is-${state.tone}`}>{state.label}</li>)}</ul>
          <p className="nx-atlas-muted">{people.numbers.goals[0]} of {people.numbers.goals[1]} goals covered. {people.numbers.passed[0]} of {people.numbers.passed[1]} ideas passed a real test, {people.numbers.waiting} waiting for one.</p>
        </Fold>
        <details className="nx-page-fold nx-atlas-areas" open={areasOpen} onToggle={event => setAreasOpen(event.currentTarget.open)}>
          <DisclosureSummary>{numbered("The options, area by area", people.areas.length)}</DisclosureSummary>
          <div>
            {detail}
            <ol>{people.areas.map((area, index) => <li key={area.id} id={`nx-atlas-area-${area.id}`} className={`nx-atlas-area is-${AREA_STATE[area.state].tone}`} style={{ "--i": index }}>
              <header><h5>{area.label}</h5><span className={`nx-atlas-verdict is-${AREA_STATE[area.state].tone}`}>{AREA_STATE[area.state].label}</span></header>
              <p className="nx-atlas-muted">{area.things} things already exist here{area.goals ? `, ${area.goals} goal${area.goals > 1 ? "s" : ""} sit${area.goals > 1 ? "" : "s"} in it` : ""}</p>
              <div className="nx-atlas-chips">{area.members.map(id => items.find(item => item.id === id)).filter(Boolean).sort((x, y) => y.proven - x.proven).slice(0, 3)
                .map(item => <button key={item.id} type="button" aria-pressed={picked?.id === item.id} onClick={() => onPick({ type: "item", id: item.id })}>{item.title.replace(/^[^:]{3,24}: (?=\d+\. )/, "").replace(/^\d+\.\s+/, "")}</button>)}
                {area.things > 3 ? <span className="nx-atlas-more">and {area.things - 3} more</span> : null}</div>
              {area.ideas.length ? <ul className="nx-atlas-area-ideas">{area.ideas.map(idea => <li key={idea.id}><button type="button" onClick={() => onPick({ type: "candidate", id: idea.id })}>
                <span>{idea.title}</span>{ideaById.get(idea.id)?.judge ? <Verdict judge={ideaById.get(idea.id).judge} /> : <span className="nx-atlas-quiet">not tested yet</span>}</button></li>)}</ul>
                : <div className="nx-atlas-area-empty"><span>Nobody has had an idea here yet.</span>
                  <Button size="sm" onClick={() => onAsk(area.id, area.ask)}>{sent[area.id] || "Send the agent here"}</Button></div>}
            </li>)}</ol>
          </div>
        </details>
        {people.openGoals.length ? <Fold label={numbered("Goals nothing covers yet", people.openGoals.length)} className="nx-atlas-open-goals">
          <ul>{people.openGoals.map(goal => <li key={goal.id}><span>{goal.title}</span>
            <Button size="sm" onClick={() => onAsk(goal.id, goal.ask)}>{sent[goal.id] || "Ask for an idea"}</Button></li>)}</ul>
          {people.noGoalAsksAbout.length ? <p className="nx-atlas-muted">No goal asks about {people.noGoalAsksAbout.map(name => `“${name}”`).join(", ")}. If one should, tell the agent and it becomes a goal.</p> : null}
        </Fold> : null}
      </div>
    </div>
  );
}

/** Every question an agent looked into, and the labs that test ideas on this PC. Kept for this page, so coming back paints at once. */
let knownList = null;
function useAtlasList() {
  const [state, setState] = useState(() => ({ list: knownList, error: "" }));
  useEffect(() => {
    let live = true;
    // "list" reads only the saved atlases; a PC that doesn't know it yet answers with the whole games map, which carries the list.
    const whole = () => atlasCall("state", { domain: "games", brief: "chronos" });
    atlasCall("list", {}).then(value => (Array.isArray(value?.openAtlases) ? value : whole()), whole).then(value => {
      knownList = { atlases: value.openAtlases || [], labs: value.domains || [] };
      if (live) setState({ list: knownList, error: "" });
    }).catch(failure => { if (live) setState(now => ({ ...now, error: failure?.message || "They couldn't be read." })); });
    return () => { live = false; };
  }, []);
  return state;
}

function AtlasList({ onOpen }) {
  const { list, error } = useAtlasList();
  const [all, setAll] = useState(false);
  const atlases = list?.atlases || [];
  return (
    <Page label="Idea Atlas" className="nx-atlas">
      {atlases.length ? (
        <Section title="Questions agents looked into" hint="Each one opens on what the agent advises and what you can choose." action={atlases.length > 8 ? <Button size="sm" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${atlases.length}`}</Button> : null}>
          {(all ? atlases : atlases.slice(0, 8)).map(atlas => <Row key={atlas.id} className="nx-wk-row" mark={<Icon as={Compass} size={18} />} title={atlas.title} line={atlas.question && atlas.question !== atlas.title ? atlas.question : ""} meta={<span>{atlas.updatedAt ? when(new Date(atlas.updatedAt * 1000).toISOString()) : ""}</span>} onOpen={() => onOpen(`open:${atlas.id}`)} />)}
        </Section>
      ) : null}
      {list?.labs.length ? <Section title="Labs" hint="Maps of a whole field, where new ideas are invented and tested on this PC.">{list.labs.map(lab => <Row key={lab.id} className="nx-wk-row" mark={<Icon as={FlaskConical} size={18} />} title={lab.title} line={lab.plain} meta={lab.status === "built" ? null : <span>Not ready yet</span>} onOpen={() => onOpen(lab.id)} />)}</Section> : null}
      {!list && !error ? <PaneLoading what="the questions agents looked into" shape="rows" compact /> : null}
      {list && !atlases.length ? <p className="nx-page-hint">No question yet. Ask an agent to compare ideas before you build something, and its advice shows here.</p> : null}
      {error && !list ? <Empty icon={Compass} title="Your PC isn't answering" line={noticeWords(error)} /> : null}
    </Page>
  );
}

export function NxIdeaAtlas({ session = null, target = "" }) {
  const asked = typeof target === "string" ? target : target?.atlas ? `open:${target.atlas}` : "";
  const [domain, setDomain] = useState(() => asked || local.get("atlas.open", ""));
  const open = value => { setDomain(value); local.set("atlas.open", value || null); };
  return domain ? <AtlasOpen key={domain} domain={domain} session={session} onBack={() => open("")} /> : <AtlasList onOpen={open} />;
}

function AtlasOpen({ domain, session, onBack }) {
  const [brief, setBrief] = useState(() => local.get("atlas.brief", "chronos"));
  const [view, setView] = useState(() => local.get("atlas.view", "similar"));
  const [tab, setTab] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);
  const [lastRun, setLastRun] = useState(null);
  const [selected, setSelected] = useState(null);
  const [query, setQuery] = useState("");
  const [about, setAbout] = useState(false);
  const [mode, setMode] = useState(() => local.get("atlas.openMode", "overview"));
  const [sent, setSent] = useState({});
  const ask = (key, text) => setSent(now => ({ ...now, [key]: sentNote(sendToChat(session?.id, text)) }));
  useEffect(() => { local.set("atlas.brief", brief); local.set("atlas.view", view); }, [brief, view]);
  useEffect(() => {
    let live = true;
    setError(""); setData(null); setSelected(null); setLastRun(null); setTab(null); setSent({});
    const load = domain.startsWith("open:") ? atlasCall("open", { atlas: domain.slice(5) }).then(fromOpenAtlas) : atlasCall("state", { domain, brief });
    load.then(value => { if (live) setData(value); }).catch(failure => { if (live) setError(failure?.message || "This couldn't be opened."); });
    return () => { live = false; };
  }, [domain, brief]);
  const explore = async targetIds => {
    setRunning(true); setError("");
    try {
      const result = await atlasCall("run", { domain, brief, ...(targetIds ? { targetIds } : {}) });
      setData(result.state); setLastRun(result.run); setTab("latest");
      const best = result.state.latest?.[0];
      if (best) setSelected({ type: "candidate", id: best.id });
    } catch (failure) { setError(failure?.message || "The run did not finish."); }
    finally { setRunning(false); }
  };
  const isOpen = data?.kind === "open";
  const overview = isOpen && Boolean(data.people) && mode === "overview";
  const shownView = isOpen ? "similar" : view;
  const domainInfo = data?.domains?.find(d => d.id === domain);
  const items = data?.map?.items || [];
  const matches = query.trim().length >= 2 ? items.filter(i => i.title.toLowerCase().includes(query.trim().toLowerCase())).slice(0, 6) : [];
  const allCandidates = [...(data?.latest || []), ...(data?.archive?.elites || [])];
  const picked = selected?.type === "item" ? items.find(i => i.id === selected.id)
    : selected?.type === "target" ? data?.targets?.find(t => t.id === selected.id)
    : selected?.type === "candidate" ? allCandidates.find(c => c.id === selected.id) : null;
  const tabs = !data?.built ? [] : isOpen
    ? [["next", "Next"], ["goals", "Goals"], ["regions", "Areas"], ["ideas", "Ideas"]]
    : [["best", "Best ideas"], ["latest", "Last run"], ["compare", "What you have"]];
  const shownTab = tabs.some(([id]) => id === tab) ? tab : tabs[0]?.[0];
  const covered = isOpen ? data.goals.filter(g => g.state.startsWith("covered")).length : 0;
  const waiting = isOpen ? data.latest.filter(c => !c.judge).length : 0;
  const known = knownList?.atlases.find(atlas => `open:${atlas.id}` === domain)?.title || knownList?.labs.find(lab => lab.id === domain)?.title || "";
  const title = isOpen ? data.briefInfo.title : domainInfo?.title || known;
  const escape = event => { if (event.key === "Escape" && !event.defaultPrevented && !event.target.closest?.("input, textarea")) { event.stopPropagation(); if (selected) setSelected(null); else onBack(); } };
  return <Page label={title || "Idea Atlas"} width={data?.built && !overview ? "work" : "read"} className="nx-wk-team nx-atlas" onKeyDown={escape} tools={<>
    <Button icon={ChevronLeft} onClick={onBack}>All questions</Button>
    <span data-end="" className="nx-wk-end">
      {isOpen && data.people ? <Segmented label="Show" value={mode} onChange={id => { setMode(id); local.set("atlas.openMode", id); }} options={[{ value: "overview", label: "Advice" }, { value: "map", label: "Map" }]} /> : null}
      {!isOpen && domainInfo?.briefs?.length ? <Menu text={domainInfo.briefs.find(item => item.id === brief)?.title || "Which game"} label="Which brief" items={domainInfo.briefs.map(item => ({ id: item.id, label: item.title, checked: item.id === brief, onSelect: () => setBrief(item.id) }))} /> : null}
      {data?.explain ? <Menu label="More" items={[{ id: "about", label: about ? "Hide how it works" : "How it works", icon: CircleHelp, onSelect: () => setAbout(!about) }]} /> : null}
    </span></>}>
    {data?.proposal && overview ? <p className="nx-page-hint nx-atlas-question">{data.briefInfo.question}</p>
      : title ? <header className="nx-wk-top"><div className="nx-wk-goal"><h2>{title}</h2></div>{data?.built && data.briefInfo.question !== title ? <p className="nx-page-hint nx-atlas-question">{data.briefInfo.question}</p> : null}</header> : null}
    {about && data?.explain ? <div className="nx-atlas-about"><p>{data.explain.what} {data.explain.how}</p><p>{data.explain.limits} {data.encoder?.note} {data.provenance}</p></div> : null}
    {error ? <p className="nx-atlas-error" role="alert">{noticeWords(error)}</p> : null}
    {!data && !error ? <PaneLoading what={domain.startsWith("open:") ? "what the agent found" : "the map"} shape="form" compact /> : null}
    {data && !data.built ? <div className="nx-atlas-card">
      <p>{domainInfo?.plain}</p>
      {domainInfo?.guard ? <p className="nx-atlas-guard">{domainInfo.guard}</p> : null}
      <h5>What it still needs</h5><ul>{(domainInfo?.needs || []).map(n => <li key={n}>{n}</li>)}</ul>
    </div> : null}
    <div className={`nx-atlas-grid${data?.built && !overview ? " has-map" : ""}`}>
    {data?.built ? <>
      {overview ? <Overview data={data} items={items} picked={picked} onPick={setSelected} onAsk={ask} sent={sent} sessionId={session?.id}
        detail={picked ? <section className="nx-atlas-detail" aria-label="Selected">
          <IconButton className="nx-atlas-close" icon={X} label="Clear the selection" onClick={() => setSelected(null)} />
          {selected.type === "item" ? <ItemCard item={picked} items={items} onPick={setSelected} /> : selected.type === "candidate" ? <CandidateCard c={picked} onPick={setSelected} /> : null}
        </section> : null} /> : <>
        <div className="nx-atlas-stage">
          <div className="nx-atlas-toolbar">
            {isOpen ? null : <Segmented label="How the map is laid out" value={view} onChange={setView} options={Object.entries(VIEW_COPY).map(([id, copy]) => ({ value: id, label: copy.title }))} />}
            <label className="nx-atlas-search"><Icon as={Search} size={13} /><input value={query} onChange={event => setQuery(event.target.value)} placeholder={isOpen ? "Find on the map" : "Find a game"} aria-label="Find a game on the map" /></label>
          </div>
          {matches.length ? <div className="nx-atlas-chips">{matches.map(m => <button key={m.id} type="button" onClick={() => { setSelected({ type: "item", id: m.id }); setQuery(""); }}>{m.title}</button>)}</div> : null}
          <AtlasMap data={data} view={shownView} selected={selected} onPick={setSelected} />
          {isOpen ? null : <div className="nx-atlas-run">
            <Button variant="primary" icon={Sparkles} disabled={running} onClick={() => explore(null)}>{running ? "Inventing and testing…" : `Find ideas for ${Math.min(4, data.targets.length)} empty spots`}</Button>
            {running ? <Spinner /> : null}
            <span className="nx-atlas-muted">{data.briefInfo.test}</span>
          </div>}
          {lastRun ? <p className="nx-atlas-status" role="status">{lastRun.candidates} ideas tested in {(lastRun.durationMs / 1000).toFixed(1)} s, {lastRun.passed} passed, {lastRun.keptInArchive} kept. Written by {lastRun.writer}.</p> : null}
        </div>
        <div className="nx-atlas-side">
          <p className="nx-atlas-stat" aria-label="At a glance">{isOpen
            ? `${covered} of ${data.goals.length} goals covered, ${data.awareness?.lookedAt ?? 0} of ${data.awareness?.regions ?? 0} areas looked at. ${data.counts.passed} of ${data.counts.ideas} ideas passed a test${waiting ? `, ${waiting} wait for one` : ""}.`
            : `${items.filter(i => i.kind === "existing").length} games, ${data.targets.length} empty spots between them. ${data.archive.cells ? `${data.archive.cells} tested ideas kept` : "No tested idea kept yet"}${data.latest.length ? `, ${data.latest.filter(c => c.judge?.passed).length} of ${data.latest.length} passed in the last run` : ""}.`}</p>
          {picked ? <section className="nx-atlas-detail" aria-label="Selected on the map">
            <IconButton className="nx-atlas-close" icon={X} label="Clear the selection" onClick={() => setSelected(null)} />
            {selected.type === "item" ? <ItemCard item={picked} items={items} onPick={setSelected} /> : selected.type === "target"
              ? <TargetCard t={picked} index={data.targets.indexOf(picked)} running={running} onExplore={explore} onPick={setSelected} open={isOpen} />
              : <CandidateCard c={picked} onPick={setSelected} />}
          </section> : <p className="nx-page-hint nx-atlas-hint">Press a dot, a numbered empty spot or an idea to see why it is there.</p>}
          <Segmented label="What was found" value={shownTab} onChange={setTab} options={tabs.map(([id, label]) => ({ value: id, label }))} />
          {shownTab === "next" ? <section className="nx-atlas-list nx-atlas-next" aria-label="Next moves">
            <ol>{(data.people?.moves?.map(move => move.label) || data.next).map(line => <li key={line}>{line}</li>)}</ol>
            <p className="nx-atlas-muted">{data.briefInfo.test}</p>
          </section> : null}
          {shownTab === "goals" ? <section className="nx-atlas-list" aria-label="Goals, least covered first">
            <ul>{data.goals.map(g => <li key={g.id}><button type="button" onClick={() => setSelected({ type: "item", id: g.id })}><span>{g.title}</span><span className={`nx-atlas-verdict ${g.state.startsWith("covered") ? "is-pass" : "is-untested"}`}>{g.state.split(" (")[0]}</span></button></li>)}</ul>
          </section> : null}
          {shownTab === "regions" ? <section className="nx-atlas-list" aria-label="Areas of the map">
            <ul className="nx-atlas-regions">{data.regions.map(region => <li key={region.id}>
              <span><strong>{region.label || region.name}</strong>, {region.things} things{region.examples.length > 1 ? `, e.g. ${region.examples.filter(e => !e.endsWith(region.label || "\u0000")).slice(0, 2).join(", ")}` : ""}</span>
              <span className={`nx-atlas-verdict ${region.ideas ? "is-pass" : "is-untested"}`}>{region.ideas ? `${region.ideas} idea${region.ideas > 1 ? "s" : ""}` : "not looked at"}</span>
            </li>)}</ul>
            {data.people?.noGoalAsksAbout?.length ? <p className="nx-atlas-muted">No goal asks about: {data.people.noGoalAsksAbout.join("; ")}. Ask whoever set the goals about it.</p> : null}
            {data.blind?.length ? <p className="nx-atlas-muted">Proven work far from every goal and idea: {data.blind.map(b => b.titles.slice(0, 2).join(", ")).join("; ")}.</p> : null}
          </section> : null}
          {shownTab === "ideas" ? <section className="nx-atlas-list" aria-label="Ideas">
            {data.latest.length ? <IdeaRows rows={[...data.latest].sort((a, b) => Number(Boolean(b.judge?.passed)) - Number(Boolean(a.judge?.passed)))} onPick={setSelected} /> : <p className="nx-atlas-muted">No ideas yet. Ask the agent in this chat for some.</p>}
          </section> : null}
          {shownTab === "best" ? <section className="nx-atlas-list" aria-label="Best ideas">
            {data.archive.elites.length ? <IdeaRows rows={data.archive.elites} onPick={setSelected} />
              : <p className="nx-atlas-muted">Nothing kept yet. Only an idea that passes its test is kept, and a better one replaces it.</p>}
          </section> : null}
          {shownTab === "latest" ? <section className="nx-atlas-list" aria-label="Last run">
            {data.latest.length ? <IdeaRows rows={data.latest} onPick={setSelected} /> : <p className="nx-atlas-muted">No run yet. Press Find ideas under the map.</p>}
          </section> : null}
          {shownTab === "compare" && data.reference ? <section className="nx-atlas-list" aria-label="Compared with what you have now">
            <p><strong>{data.reference.title}</strong> <Verdict judge={data.reference.judge} /></p>
            <Bars scores={data.reference.judge.scores} floors={data.reference.judge.metrics?.floors} />
          </section> : null}
          <p className="nx-atlas-muted">{isOpen ? data.explain.map : VIEW_COPY[shownView].caption}</p>
        </div>
      </>}
    </> : null}
    </div>
  </Page>;
}
