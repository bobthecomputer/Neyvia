import { ErrorSummary, ErrorNotice } from "./NxErrorNotice.jsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Box, Brush, CircleStop, Copy, Crop, Download, FlipHorizontal, FlipVertical, Gamepad2, Grid2x2, ImagePlus, Layers, MessageSquarePlus, PencilRuler, Redo2, RotateCw, ScanLine, Scissors, SlidersHorizontal, Sparkles, SquareStack, TrendingUp, Undo2, Users, Wand2, ZoomIn } from "lucide-react";

import "./nxImageStudio.css";
import { backendBase, plainFailure } from "./nxApi.js";
import { Button, CloseButton, Icon, IconButton, Segmented, Spinner, StatusDot, local, useTick } from "./nxPrimitives.jsx";
import { addToNewDraft } from "./nxNewDraft.js";
import { AppFrame } from "./NxAppFrame.jsx";
import { Find, Menu } from "./NxPage.jsx";
import { PaneLoading } from "./NxPaneLoading.jsx";
import { SwapImage } from "./NxLiveSwap.jsx";
import { imageDrafts, readAsDataUrl } from "./NxComposerPlus.jsx";
import { IMAGE_TYPES, stripDataUrl } from "./nxComposerModel.js";
import { pictureCopyPath, pictureProblem } from "./nxPictureFiles.js";
import { isOtherPc } from "./nxStore.js";
import { reportAppState } from "./nxBus.js";
import { examplePath } from "./nxMachine.js";
import { os } from "./nxOsStore.js";
import { ServiceImg } from "./NxServiceImg.jsx";

// Image Studio (Studio suite): say what the picture should show, and change it until it is right. Your pictures are on
// the left, the open one in the darkroom, and one box under it makes a new one, changes this one (the whole, or an area
// you drag) or keeps improving it toward what you wrote. Game art and 3D have their own forms, behind one menu.
// Every button calls the same functions the model reaches through neyvia.image.*; long work runs as a
// job with a visible ladder of steps. State lives on the PC (image:requested,
// image:history, image:jobs), so a reload shows exactly what the backend has.

const SIZES = [
  { value: "1024x1024", label: "Square" }, { value: "1536x1024", label: "Wide" }, { value: "1024x1536", label: "Tall" }, { value: "1280x720", label: "Screen, 16:9" }, { value: "512x512", label: "Small square" },
];
const STYLES = [
  { value: "", label: "Any look" },
  { value: "photoreal, natural light, 50mm lens, shallow depth of field", label: "Photo" },
  { value: "clean flat vector illustration, bold shapes, limited palette", label: "Flat vector" },
  { value: "painterly concept art, dramatic light, rich texture", label: "Painted" },
  { value: "crisp 2D game sprite, readable silhouette, cel shading", label: "Game sprite" },
  { value: "pixel art, 32px grid, limited palette, no anti-aliasing", label: "Pixel art" },
  { value: "isometric low-poly 3D render, soft studio light", label: "Low-poly" },
  { value: "minimal product shot on a clean studio backdrop", label: "Product" },
];
const ASSET_KINDS = [
  { value: "sprite-sheet", label: "Sprite sheet" }, { value: "tileable", label: "Tile that repeats" }, { value: "icons", label: "Icons" }, { value: "ui-kit", label: "Menu and button parts" }, { value: "single", label: "One cut-out" },
];
// The three things the box under the picture does.
const WAYS = [{ value: "create", label: "New picture" }, { value: "edit", label: "Change this one" }, { value: "climb", label: "Improve until right" }];
const WAY_HINT = {
  create: "What should it show? A red ceramic mug on a wooden table, morning light",
  edit: "What should change? Make the sky stormy, keep the rest",
  area: "What should be in this area instead?",
  climb: "What must the finished picture be? A lantern-lit market stall at dusk, a sign that reads BREAD, no people",
};
const FIRST_IDEAS = ["A paper lantern over a cafe door, evening", "A fox asleep on a stack of books, ink drawing", "A lighthouse in fog, seen from a rowing boat"];
// Everything else the studio makes: each has its own form.
const FORMS = [
  { id: "ga:animate", label: "Animate a character", icon: Users }, { id: "ga:pixel_art", label: "Turn into real pixel art", icon: Grid2x2 },
  { id: "ga:sprites", label: "Line up a sprite sheet", icon: SquareStack }, { id: "ga:cutout", label: "Cut out an item", icon: Scissors }, { id: "ga:scan", label: "Clean a scanned drawing", icon: ScanLine },
  { id: "assets", label: "Make a set of game pieces", icon: Gamepad2 }, "-", { id: "model", label: "Build a 3D model", icon: Box },
];
const formName = id => FORMS.find(row => row.id === id)?.label || "";
const JOB_WORDS = { generate: "Making", edit: "Editing", inpaint: "Repainting", variations: "Varying", hillclimb: "Improving", assets: "Cutting assets", model3d: "Modelling", gameart: "Making game art" };
// The 2D game-art tools (neyvia.gameart.*): LAYA 2D cleans the art with measured, reversible edits and no model call in its loop.
const GAME_WORDS = {
  animate: "Makes game-size frames, a sheet, a moving preview, and files for Godot and Aseprite.",
  pixel_art: "Redraws it on a true pixel grid, with few colours and a clean outline.",
  sprites: "Puts every frame on one ground line, at one size, with a sheet and JSON.",
  cutout: "Takes the flat background away, at game size, with no halo.",
  scan: "Squares the page, whitens the paper, and keeps the line art on clear.",
};
const GAME_ACTIONS = ["idle", "walk", "run", "attack", "cast", "jump", "hurt", "death"];
const GAME_MOTIONS = [
  { value: "draw", label: "Drawn frame by frame" }, { value: "breathe", label: "Breathe" }, { value: "bob", label: "Float" },
  { value: "squash", label: "Squash and stretch" }, { value: "flash", label: "Hit flash" },
];

async function studio(op, args = {}) {
  const response = await fetch(`${backendBase()}/api/ui/image-studio`, {
    method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op, args }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) {
    throw Object.assign(new Error(result?.error || plainFailure(response.status)), { status: response.status, data: result?.data ?? null });
  }
  return result?.data ?? result;
}

const url = value => (value ? `${backendBase()}${value}` : "");
const dims = asset => (asset?.dimensions ? `${asset.dimensions.width} × ${asset.dimensions.height}` : "");
const short = value => (value ? String(value).replace(/\\/g, "/").split("/").slice(-2).join("/") : "");
const copyText = text => navigator.clipboard?.writeText(text).then(() => os.notify({ level: "info", message: "Copied" }), () => {});

/** Poll the studio state; fast while a job runs, slow otherwise. The screen re-renders only when the state changed. */
function useStudioState() {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const seen = useRef("");
  const refresh = useCallback(async () => {
    const mine = ++sequence.current;
    try {
      const next = await studio("state");
      if (mine !== sequence.current) return; // a newer read already landed; never go back to older state
      const text = JSON.stringify(next);
      if (text !== seen.current) { seen.current = text; setState(next); }
      setError("");
    } catch (failure) { if (mine === sequence.current) setError(failure?.message || "Image Studio could not read its state."); }
  }, []);
  const running = Boolean(state?.running?.length);
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, running ? 1500 : 6000);
    return () => clearInterval(timer);
  }, [refresh, running]);
  return { state, error, refresh };
}

/** Drag a rectangle on the image; the region is reported in image pixels. */
function useSelection(imageRef, asset) {
  const [selection, setSelection] = useState(null);
  const drag = useRef(null);
  useEffect(() => { setSelection(null); }, [asset?.sha256]);
  const toImage = useCallback(event => {
    const image = imageRef.current;
    if (!image || !asset?.dimensions) return null;
    const box = image.getBoundingClientRect();
    const sx = asset.dimensions.width / box.width;
    const sy = asset.dimensions.height / box.height;
    return { x: Math.round(Math.min(Math.max(event.clientX - box.left, 0), box.width) * sx), y: Math.round(Math.min(Math.max(event.clientY - box.top, 0), box.height) * sy) };
  }, [imageRef, asset]);
  const onPointerDown = useCallback(event => {
    if (event.button !== 0) return;
    const point = toImage(event);
    if (!point) return;
    drag.current = point;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setSelection(null);
  }, [toImage]);
  const onPointerMove = useCallback(event => {
    if (!drag.current) return;
    const point = toImage(event);
    if (!point) return;
    const x = Math.min(drag.current.x, point.x);
    const y = Math.min(drag.current.y, point.y);
    const width = Math.abs(point.x - drag.current.x);
    const height = Math.abs(point.y - drag.current.y);
    setSelection(width > 3 && height > 3 ? { x, y, width, height } : null);
  }, [toImage]);
  const onPointerUp = useCallback(() => { drag.current = null; }, []);
  return { selection, setSelection, handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp } };
}

function Field({ label, children, hint }) {
  return (
    <label className="nx-is-field">
      <span className="nx-is-label">{label}{hint ? <small>{hint}</small> : null}</span>
      {children}
    </label>
  );
}

function Select({ value, onChange, options, label, ...rest }) {
  return (
    <select className="nx-input nx-is-select" aria-label={label} value={value} onChange={event => onChange(event.target.value)} {...rest}>
      {options.map(option => <option key={option.value ?? option} value={option.value ?? option}>{option.label ?? option}</option>)}
    </select>
  );
}

// ------------------------------------------------------------------ panels

// Drawing a picture needs Codex; working on the open picture does not. The service answers with a reason, never shown raw.
const CODEX_WORDS = {
  codex_cli_missing: "Making pictures needs Codex. Connect it once and come back here.",
  codex_auth_missing: "Making pictures needs Codex, signed in. Sign in once and come back here.",
};
/** What is missing before a picture can be drawn, or "" when nothing is known to be missing. */
const drawingNeeds = readiness => (readiness?.provider && !readiness.provider.ready ? CODEX_WORDS[readiness.provider.reason] || "" : "");
const Needs = ({ children, action }) => <div className="nx-is-note is-warn nx-is-needs"><span>{children}</span>{action}</div>;
const NeedsCodex = ({ words }) => (words ? <Needs action={<Button size="sm" variant="outline" onClick={() => os.showPane("settings", "connections")}>Open Connections</Button>}>{words}</Needs> : null);

/** The box under the picture: new, change (an area, when one is dragged) or improve. */
function MakeBox({ way, setWay, busy, run, asset, selection, clearSelection, readiness, boxRef }) {
  const [words, setWords] = useState(() => ({ create: local.get("is.prompt", ""), edit: "", climb: local.get("is.goal", "") }));
  const [size, setSize] = useState(() => local.get("is.size", SIZES[0].value));
  const [style, setStyle] = useState(() => local.get("is.style", ""));
  const [tries, setTries] = useState("4");
  const [stopAt, setStopAt] = useState("90");
  const [judge, setJudge] = useState("vision");
  const [start, setStart] = useState("new");
  const mode = asset ? way : way === "edit" ? "create" : way;
  const text = words[mode];
  const say = value => { setWords(current => ({ ...current, [mode]: value })); if (mode === "create") local.set("is.prompt", value || null); if (mode === "climb") local.set("is.goal", value || null); };
  useEffect(() => { local.set("is.size", size); }, [size]);
  useEffect(() => { local.set("is.style", style || null); }, [style]);
  const needs = drawingNeeds(readiness);
  const wording = text.trim();
  const ready = !busy && !needs && wording && !(mode === "climb" && judge === "metric" && !asset);
  const go = () => {
    if (!ready) return;
    const made = mode === "create" ? run("generate", { prompt: wording, size, style })
      : mode === "climb" ? run("hillclimb", { goal: wording, iterations: Number(tries), judge, target: Number(stopAt), size, start: start === "current" && asset ? "current" : "new", ...(judge === "metric" && asset ? { reference: asset.path } : {}) })
        : selection ? run("inpaint", { prompt: wording, region: selection, feather: 12 }) : run("edit", { prompt: wording });
    void made.then(() => { if (mode === "edit") say(""); }, () => {});
  };
  return (
    <form className="nx-is-make" aria-label="Make or change a picture" onSubmit={event => { event.preventDefault(); go(); }}>
      {selection ? <div className="nx-is-area"><Icon as={Brush} size={15} /><span>Only the area you dragged, {selection.width} × {selection.height}</span><CloseButton label="Change the whole picture instead" onClick={clearSelection} /></div> : null}
      <textarea ref={boxRef} className="nx-is-text" rows={2} value={text} placeholder={selection && mode === "edit" ? WAY_HINT.area : WAY_HINT[mode]} aria-label={selection && mode === "edit" ? "What should be in the area" : mode === "create" ? "What the picture shows" : mode === "edit" ? "What should change" : "What the finished picture must be"}
        onChange={event => say(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); go(); } }} />
      <div className="nx-is-makeline">
        {asset ? <Segmented label="What to do" value={mode} options={WAYS} onChange={setWay} /> : null}
        {mode === "create" ? <>
          <Select label="Size" value={size} onChange={setSize} options={SIZES} />
          <Select label="Look" value={style} onChange={setStyle} options={STYLES} />
        </> : null}
        {mode === "climb" ? <Menu text={`${tries} tries`} label="How it improves" icon={SlidersHorizontal} placement="top-start" items={[
          ...["2", "4", "8", "12"].map(value => ({ id: `t${value}`, label: `Try ${value} times at most`, checked: tries === value, onSelect: () => setTries(value) })), "-",
          ...[["80", "Stop when it is good, 80 of 100"], ["90", "Stop when it is very good, 90 of 100"], ["100", "Use every try"]].map(([value, label]) => ({ id: `s${value}`, label, checked: stopAt === value, onSelect: () => setStopAt(value) })), "-",
          ...SIZES.map(row => ({ id: `z${row.value}`, label: row.label, checked: size === row.value, onSelect: () => setSize(row.value) })),
          asset && "-",
          asset && { id: "from", label: "Start from the open picture", checked: start === "current", onSelect: () => setStart(start === "current" ? "new" : "current") },
          asset && { id: "match", label: "Match the open picture exactly", hint: "Scores each try by its pixels instead of asking an AI to look", checked: judge === "metric", onSelect: () => setJudge(judge === "metric" ? "vision" : "metric") },
        ]} /> : null}
        <span className="nx-head-spacer" />
        <Button type="submit" variant="primary" className="nx-is-go" icon={mode === "create" ? Sparkles : mode === "climb" ? TrendingUp : selection ? Brush : Wand2} disabled={!ready}>{mode === "create" ? "Make it" : mode === "climb" ? "Improve it" : selection ? "Repaint the area" : "Change it"}</Button>
      </div>
      <NeedsCodex words={needs} />
    </form>
  );
}

/** Brightness, contrast, saturation: seen on the picture while you drag, kept when you press Keep. */
function LightPanel({ busy, run, adjust, setAdjust, onClose }) {
  const same = Object.values(adjust).every(value => value === 1);
  const apply = () => void run("adjust", Object.fromEntries(Object.entries(adjust).filter(([, value]) => value !== 1))).then(onClose, () => {});
  return (
    <div className="nx-is-panel">
      {[["brightness", "Brightness"], ["contrast", "Contrast"], ["saturation", "Colour"]].map(([key, label]) => (
        <label key={key} className="nx-is-slider">
          <span>{label}</span>
          <input type="range" min={0.2} max={2} step={0.05} value={adjust[key]} onChange={event => setAdjust({ ...adjust, [key]: Number(event.target.value) })} />
          <output>{Math.round(adjust[key] * 100)}%</output>
        </label>
      ))}
      <div className="nx-is-actions">
        <Button variant="outline" disabled={busy || same} onClick={apply}>Keep it like this</Button>
        {same ? null : <Button onClick={() => setAdjust({ brightness: 1, contrast: 1, saturation: 1 })}>Start over</Button>}
      </div>
    </div>
  );
}

function Ladder({ job }) {
  const rows = job.ladder || [];
  const best = job.best;
  const open = row => row?.path && studio("open", { source: row.path }).catch(failure => os.notify({ level: "warning", message: failure.message }));
  return (
    <div className="nx-is-ladder" aria-label="Improvement steps">
      <div className="nx-is-ladder-head">
        <strong>{job.status === "running" ? "Improving" : "Every try"}</strong>
        {best ? <span>Best so far: try {best.step}, {best.score} of 100</span> : null}
      </div>
      <ol>
        {rows.map(row => (
          <li key={row.step} className={row.kept ? "is-kept" : ""} title={row.verdict || row.error || ""}>
            <button type="button" className="nx-is-rung" onClick={() => open(row)} disabled={!row.path}>
              {row.url ? <ServiceImg src={url(row.url)} alt="" /> : <span className="nx-is-rung-blank" />}
              <span className="nx-is-rung-score" style={{ "--score": `${row.score ?? 0}%` }}><i /><b>{row.score ?? "–"}</b></span>
              <span className="nx-is-rung-text">{(row.ok === false ? (<ErrorSummary error={row.error} />) : row.misses?.length ? "Still missing: " + row.misses.slice(0, 2).join("; ") : row.verdict || "")}</span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

function AssetsPanel({ busy, run, asset, jobs, workspaceRoot, readiness }) {
  const [kind, setKind] = useState("sprite-sheet");
  const [subject, setSubject] = useState("");
  const [name, setName] = useState("");
  const [count, setCount] = useState(8);
  const [style, setStyle] = useState("");
  const [project, setProject] = useState(() => local.get("is.project", workspaceRoot || ""));
  const [useCurrent, setUseCurrent] = useState(false);
  const [useStyleRef, setUseStyleRef] = useState(false);
  useEffect(() => { local.set("is.project", project || null); }, [project]);
  const grid = Math.ceil(Math.sqrt(count));
  const latest = jobs.find(job => job.kind === "assets");
  const needs = useCurrent && asset ? "" : drawingNeeds(readiness);
  const ready = !needs && name.trim() && (useCurrent ? asset : subject.trim());
  return (
    <div className="nx-is-panel">
      <Field label="What kind"><Select value={kind} onChange={setKind} options={ASSET_KINDS} /></Field>
      <Field label="Name" hint="the folder takes it"><input className="nx-input" value={name} placeholder="hero-run" onChange={event => setName(event.target.value)} /></Field>
      {asset ? (
        <label className="nx-is-check"><input type="checkbox" checked={useCurrent} onChange={event => setUseCurrent(event.target.checked)} /> Cut up the open picture</label>
      ) : null}
      {!useCurrent ? (
        <Field label="Of what"><textarea className="nx-input nx-is-text" rows={3} value={subject} placeholder={kind === "tileable" ? "mossy cobblestone" : kind === "icons" ? "potion, sword, shield, key, coin, map, torch, bow, helmet" : "a knight running"} onChange={event => setSubject(event.target.value)} /></Field>
      ) : null}
      {kind !== "tileable" && kind !== "single" ? (
        <div className="nx-is-row">
          <Field label={kind === "sprite-sheet" ? "Frames" : "Items"}><Select value={String(count)} onChange={value => setCount(Number(value))} options={["4", "6", "8", "9", "12", "16"]} /></Field>
        </div>
      ) : null}
      <Field label="Look" hint="the same for the whole set"><input className="nx-input" value={style} placeholder="chunky pixel art, 4 colours" onChange={event => setStyle(event.target.value)} /></Field>
      {asset && !useCurrent ? (
        <label className="nx-is-check"><input type="checkbox" checked={useStyleRef} onChange={event => setUseStyleRef(event.target.checked)} /> Match the look of the open picture</label>
      ) : null}
      <Field label="Save it in" hint="with a manifest.json"><input className="nx-input" value={project} placeholder={workspaceRoot || examplePath("Projects/my-game")} onChange={event => setProject(event.target.value)} /></Field>
      <NeedsCodex words={needs} />
      <Button variant="primary" icon={Scissors} className="nx-is-go" disabled={busy || !ready}
        onClick={() => void run("assets", { kind, name: name.trim(), subject: subject.trim(), count, rows: Math.ceil(count / grid), columns: grid, style: style.trim(),
          ...(project.trim() ? { project: project.trim() } : {}), ...(useCurrent && asset ? { sources: [asset.path] } : {}), ...(useStyleRef && asset ? { styleReference: asset.path } : {}) })}>
        Make the set
      </Button>
      {latest?.result ? (
        <div className="nx-is-result">
          <strong>{latest.result.items} {latest.result.items === 1 ? "piece" : "pieces"} in</strong>
          <code title={latest.result.folder}>{short(latest.result.folder)}</code>
          <IconButton icon={Copy} label="Copy folder path" size="sm" onClick={() => copyText(latest.result.folder)} />
        </div>
      ) : null}
    </div>
  );
}

function GameArtPanel({ busy, run, asset, jobs, tool, readiness }) {
  const [useCurrent, setUseCurrent] = useState(true);
  const [prompt, setPrompt] = useState("");
  const [name, setName] = useState("");
  const [action, setAction] = useState("walk");
  const [motion, setMotion] = useState("draw");
  const [frames, setFrames] = useState("");
  const [size, setSize] = useState("");
  const [colours, setColours] = useState("16");
  const [grid, setGrid] = useState({ rows: "", columns: "" });
  const [anchor, setAnchor] = useState("feet");
  const [pow2, setPow2] = useState(false);
  const latest = jobs.find(job => job.kind === "gameart");
  const fromImage = tool === "scan" || (useCurrent && Boolean(asset));
  // Only a picture that must be drawn first needs Codex: a description, or a movement drawn frame by frame.
  const needs = !fromImage || (tool === "animate" && motion === "draw") ? drawingNeeds(readiness) : "";
  const ready = !needs && (fromImage ? Boolean(asset) : Boolean(prompt.trim()));
  const number = value => (String(value).trim() && Number(value) > 0 ? Number(value) : undefined);
  const make = () => {
    const args = { tool, name: name.trim() || undefined, ...(fromImage ? { source: asset.path } : { prompt: prompt.trim() }) };
    if (tool === "animate") Object.assign(args, { action, motion, frames: number(frames), size: number(size) });
    if (tool === "pixel_art") Object.assign(args, { size: number(size), colours: number(colours) });
    if (tool === "sprites") Object.assign(args, { rows: number(grid.rows), columns: number(grid.columns), anchor });
    if (tool === "cutout") Object.assign(args, { size: number(size), pow2 });
    void run("gameart", Object.fromEntries(Object.entries(args).filter(([, value]) => value !== undefined)));
  };
  const result = latest?.result;
  return (
    <div className="nx-is-panel">
      <p className="nx-is-hint">{GAME_WORDS[tool]}</p>
      {asset && tool !== "scan" ? (
        <label className="nx-is-check"><input type="checkbox" checked={useCurrent} onChange={event => setUseCurrent(event.target.checked)} /> {tool === "animate" ? "Animate the character in the open picture" : "Use the open picture"}</label>
      ) : null}
      {tool === "scan" && !asset ? <p className="nx-is-empty">Open the photo of your drawing first.</p> : null}
      {!fromImage && tool !== "scan" ? (
        <Field label={tool === "animate" ? "Who is it" : "What is it"} hint="it is drawn first">
          <textarea className="nx-input nx-is-text" rows={3} value={prompt} onChange={event => setPrompt(event.target.value)}
            placeholder={tool === "animate" ? "A young wizard frog in a blue robe with a wooden staff" : tool === "sprites" ? "A mushroom mage, 6-frame idle" : tool === "cutout" ? "A carved wooden treasure chest with iron bands" : "A stone golem with a lantern"} />
        </Field>
      ) : null}
      {tool === "animate" ? (
        <>
          <div className="nx-is-row">
            <Field label="Action"><Select value={action} onChange={setAction} options={GAME_ACTIONS.map(value => ({ value, label: value.replace(/^./, letter => letter.toUpperCase()) }))} /></Field>
            <Field label="Frames"><input className="nx-input" inputMode="numeric" value={frames} placeholder="auto" onChange={event => setFrames(event.target.value)} /></Field>
          </div>
          <Field label="Motion"><Select value={motion} onChange={setMotion} options={GAME_MOTIONS} /></Field>
        </>
      ) : null}
      {tool === "sprites" ? (
        <div className="nx-is-row">
          <Field label="Rows × columns" hint="found by itself"><span className="nx-is-row">
            <input className="nx-input" inputMode="numeric" value={grid.rows} placeholder="rows" onChange={event => setGrid(current => ({ ...current, rows: event.target.value }))} />
            <input className="nx-input" inputMode="numeric" value={grid.columns} placeholder="cols" onChange={event => setGrid(current => ({ ...current, columns: event.target.value }))} />
          </span></Field>
          <Field label="Anchor"><Select value={anchor} onChange={setAnchor} options={[{ value: "feet", label: "Feet" }, { value: "centre", label: "Centre" }, { value: "none", label: "As drawn" }]} /></Field>
        </div>
      ) : null}
      {tool !== "sprites" && tool !== "scan" ? (
        <div className="nx-is-row">
          <Field label="Game size" hint="px"><input className="nx-input" inputMode="numeric" value={size} placeholder={tool === "animate" ? "128" : tool === "pixel_art" ? "native" : "as drawn"} onChange={event => setSize(event.target.value)} /></Field>
          {tool === "pixel_art" ? <Field label="Colours"><Select value={colours} onChange={setColours} options={["8", "16", "24", "32"]} /></Field> : null}
          {tool === "cutout" ? <label className="nx-is-check"><input type="checkbox" checked={pow2} onChange={event => setPow2(event.target.checked)} /> Power-of-two canvas</label> : null}
        </div>
      ) : null}
      <Field label="Name" hint="file names"><input className="nx-input" value={name} placeholder={tool === "animate" ? "hero" : "asset"} onChange={event => setName(event.target.value)} /></Field>
      {needs && fromImage ? <NeedsCodex words="Drawing each frame needs Codex. Pick another motion, or connect Codex once." /> : <NeedsCodex words={needs} />}
      <Button variant="primary" icon={Gamepad2} className="nx-is-go" disabled={busy || !ready} onClick={make}>
        {tool === "animate" ? "Animate" : tool === "scan" ? "Clean the scan" : "Make it game-ready"}
      </Button>
      {result ? (
        <div className="nx-is-ga-result">
          <strong>Ready. {result.kept?.length ?? 0} {result.kept?.length === 1 ? "fix" : "fixes"} kept in {result.seconds} s</strong>
          {result.end?.length ? <p className="nx-is-note is-warn">Look at these yourself: {result.end.map(row => String(row).split("@")[0]).filter((row, i, all) => all.indexOf(row) === i).join(", ")}</p> : null}
          {result.preview?.url ? <ServiceImg src={url(result.preview.url)} alt="Animation preview" className="is-preview" /> : null}
          {result.stages?.url ? <a href={url(result.stages.url)} target="_blank" rel="noreferrer"><ServiceImg src={url(result.stages.url)} alt="Every kept and reverted edit" /></a> : null}
          <div className="nx-is-result">
            <code title={result.folder}>{short(result.folder)}</code>
            <IconButton icon={Copy} label="Copy folder path" size="sm" onClick={() => copyText(result.folder)} />
          </div>
          {result.files?.godot ? <p className="nx-is-hint">In the folder: the frames, one sheet with its data, <code>{short(result.files.godot).split("/").pop()}</code> for Godot 4, <code>{short(result.files.aseprite).split("/").pop()}</code> for Phaser, Unity and Defold importers.</p> : null}
        </div>
      ) : null}
    </div>
  );
}

function ModelPanel({ busy, run, asset, jobs, readiness }) {
  const [description, setDescription] = useState("");
  const [name, setName] = useState("");
  const [style, setStyle] = useState("smooth");
  const [fromImage, setFromImage] = useState(false);
  const [depth, setDepth] = useState(0.12);
  const latest = jobs.find(job => job.kind === "model3d");
  const blenderDown = readiness && readiness.blender && !readiness.blender.ready;
  return (
    <div className="nx-is-panel">
      {asset ? <label className="nx-is-check"><input type="checkbox" checked={fromImage} onChange={event => setFromImage(event.target.checked)} /> Build from the open picture: its outline becomes the shape</label> : null}
      {!fromImage ? (
        <Field label="What is it"><textarea className="nx-input nx-is-text" rows={3} value={description} placeholder="A wooden barrel with three iron rings" onChange={event => setDescription(event.target.value)} /></Field>
      ) : (
        <Field label="Thickness" hint="metres"><input className="nx-input" type="number" min={0.01} max={2} step={0.01} value={depth} onChange={event => setDepth(Number(event.target.value))} /></Field>
      )}
      <div className="nx-is-row">
        <Field label="Name"><input className="nx-input" value={name} placeholder="barrel" onChange={event => setName(event.target.value)} /></Field>
        <Field label="Finish"><Select value={style} onChange={setStyle} options={[{ value: "smooth", label: "Smooth" }, { value: "lowpoly", label: "Low-poly" }]} /></Field>
      </div>
      {blenderDown ? <Needs action={<a className="nx-btn nx-btn-outline nx-btn-sm" href="https://www.blender.org/download/" target="_blank" rel="noreferrer"><span className="nx-btn-label">Get Blender</span></a>}>3D models need Blender on this PC.</Needs> : null}
      <Button variant="primary" icon={Box} className="nx-is-go" disabled={busy || !name.trim() || (fromImage ? !asset : !description.trim()) || blenderDown}
        onClick={() => void run("model3d", { name: name.trim(), style, ...(fromImage && asset ? { source: asset.path, depth } : { description: description.trim() }) })}>
        Build it
      </Button>
      <p className="nx-is-hint">Blender makes a GLB and an OBJ, out of sight.</p>
      {latest?.result ? (
        <div className="nx-is-model">
          {latest.result.preview?.url ? <ServiceImg src={url(latest.result.preview.url)} alt={`${latest.result.stats ? latest.result.stats.faces + " faces" : "preview"}`} /> : null}
          <div className="nx-is-result">
            <strong>{latest.result.stats?.faces} faces{latest.result.stats?.nonManifoldEdges ? `, ${latest.result.stats.nonManifoldEdges} open edges` : ", closed"}</strong>
            <code title={latest.result.glb}>{short(latest.result.glb)}</code>
            <IconButton icon={Copy} label="Copy GLB path" size="sm" onClick={() => copyText(latest.result.glb)} />
          </div>
        </div>
      ) : null}
    </div>
  );
}

// ------------------------------------------------------------------ stage

function JobStrip({ jobs, onCancel }) {
  useTick(jobs.some(job => job.status === "running"));
  const shown = jobs.filter(job => job.status === "running" || (job.finishedAt && Date.now() - Date.parse(job.finishedAt) < 20000)).slice(0, 3);
  if (!shown.length) return null;
  return (
    <ul className="nx-is-jobs" aria-live="polite">
      {shown.map(job => (
        <li key={job.id} className={`nx-is-job is-${job.status}`}>
          {job.status === "running" ? <Spinner size={12} /> : <StatusDot tone={job.status === "done" ? "green" : job.status === "cancelled" ? "idle" : "red"} />}
          <strong>{job.status === "failed" ? "Not made" : JOB_WORDS[job.kind] || job.kind}</strong>
          <span className="nx-is-job-text">{job.status === "failed" ? <ErrorSummary error={job.error} /> : job.progress}</span>
          {job.status === "running" ? <IconButton icon={CircleStop} label="Stop this job" size="sm" onClick={() => onCancel(job.id)} /> : null}
        </li>
      ))}
    </ul>
  );
}

/** A picture in the list on the left: what it is, how it was made, and where it stands. */
function Shot({ row, current, ahead = false, name, onOpen }) {
  return (
    <button type="button" className={`nx-is-shot${ahead ? " is-ahead" : ""}`} data-openable aria-current={current || undefined} aria-label={name} title={row.prompt || name} onClick={() => onOpen(row)}>
      <ServiceImg src={url(row.url)} alt="" loading="lazy" />
      <span>{name}</span>
    </button>
  );
}
const OPERATIONS = { generate: "Made", edit: "Changed", inpaint: "Area repainted", crop: "Cropped", upscale: "Enlarged", adjust: "Adjusted", open: "Opened", variation: "Another take", hillclimb: "A try", model3d: "3D model" };
const operationName = row => row.label || OPERATIONS[row.operation] || (String(row.operation || "").startsWith("gameart") ? "Game art" : "Picture");

export function NxImageStudio({ session, nav, onShowChat }) {
  const { state, error, refresh } = useStudioState();
  const [tab, setTab] = useState(() => local.get("is.tab", "edit"));
  const [tool, setTool] = useState("animate");
  const [form, setForm] = useState(false); // a form of its own (game art, 3D, light) is open beside the picture
  const [showing, setShowing] = useState("work");
  const [find, setFind] = useState("");
  const [saving, setSaving] = useState(null); // where a copy is being saved to
  const [posting, setPosting] = useState("");
  const picker = useRef(null);
  const [adjust, setAdjust] = useState({ brightness: 1, contrast: 1, saturation: 1 });
  const [readiness, setReadiness] = useState(null);
  const [failure, setFailure] = useState("");
  const imageRef = useRef(null);
  const boxRef = useRef(null);
  const asset = state?.requested || null;
  const jobs = state?.jobs || [];
  const running = Boolean(state?.running?.length);
  const { selection, setSelection, handlers } = useSelection(imageRef, asset);
  useEffect(() => { if (["create", "edit", "climb"].includes(tab)) local.set("is.tab", tab); }, [tab]);
  // What is missing is asked again on return: people leave to sign in or install, then come back here.
  useEffect(() => {
    const read = () => { if (!document.hidden) studio("readiness").then(setReadiness, () => {}); };
    read();
    window.addEventListener("focus", read);
    document.addEventListener("visibilitychange", read);
    return () => { window.removeEventListener("focus", read); document.removeEventListener("visibilitychange", read); };
  }, []);
  useEffect(() => { setAdjust({ brightness: 1, contrast: 1, saturation: 1 }); }, [asset?.sha256]);
  // The bot side (neyvia.image.state) sees what this screen shows: the decoded asset, the selection, running jobs.
  useEffect(() => {
    if (!state) return;
    reportAppState("image-studio", { status: running ? "working" : asset ? "ready" : "empty", assetId: asset?.id || null, selection, tab: form === true ? tab : form || tab, jobs: state.running || [] });
  }, [state, asset, running, selection, tab, form]);
  // Dragging an area means you want to change it.
  useEffect(() => { if (selection) setTab("edit"); }, [Boolean(selection)]); // eslint-disable-line react-hooks/exhaustive-deps

  const pending = useRef(false);
  const run = useCallback(async (op, args) => {
    // A second press cannot be treated as a successful edit or save.
    if (pending.current) throw new Error("Wait for the picture to finish.");
    pending.current = true;
    setPosting(op);
    setFailure("");
    try {
      if (op === "import") {
        if (args.file.size > 32 * 1024 * 1024) throw new Error("Choose a picture of 32 MB or less.");
        args = { data: stripDataUrl(await readAsDataUrl(args.file)) };
      }
      let result = await studio(op, args);
      if (result?.status === "approval_required" && result.approvalId) {
        if (op === "export" || op === "import") throw new Error("This picture needs approval. Check the request in Neyvia.");
        await studio("approve", { id: result.approvalId });
        result = await studio(op, args);
      }
      if (op === "export" && !result?.path) throw new Error("The picture could not be saved. Check the destination and try again.");
      setSelection(null);
      await refresh();
      return result;
    } catch (caught) {
      setFailure(caught?.message || "That did not work.");
      throw caught;
    } finally {
      pending.current = false;
      setPosting("");
    }
  }, [refresh, setSelection]);
  const act = (op, args) => void run(op, args).catch(() => {});

  const open = useCallback(row => { setShowing("work"); return run("open", { source: row.path }).catch(() => {}); }, [run]);
  const cancel = useCallback(id => studio("cancel", { id }).then(refresh, caught => setFailure(caught.message)), [refresh]);
  const history = state?.history;
  const canUndo = (history?.index ?? 0) > 0;
  const canRedo = history ? history.index < history.revisions.length - 1 : false;

  const sendToChat = useCallback(async (ask = false) => {
    if (!asset) return;
    try {
      const response = await fetch(url(asset.url), { credentials: "include" });
      if (!response.ok) throw new Error("The picture could not be attached. Open the picture again and retry.");
      const blob = await response.blob();
      const dataUrl = await readAsDataUrl(blob);
      const image = { id: `img-studio-${Date.now()}`, mime: blob.type || "image/png", name: pictureCopyPath(asset).split("/").pop(), data: stripDataUrl(dataUrl), url: dataUrl };
      const target = ask || !session?.id ? "new-chat" : session.id;
      imageDrafts.update(target, current => [...current, image]);
      if (target === "new-chat") {
        addToNewDraft(local, `Edit the attached image (also open in Image Studio at ${asset.path}): `);
        os.closeStage();
        nav?.onNewChat?.();
      }
      onShowChat?.();
      os.notify({ level: "success", message: target === "new-chat" ? "Attached to a new chat. Say what to change." : "Attached to this chat. Say what to change." });
    } catch (caught) {
      setFailure(caught?.message || "The image could not be attached.");
    }
  }, [asset, session, nav, onShowChat]);

  const saveCopy = event => {
    event.preventDefault();
    const path = saving.path.trim();
    if (path) void run("export", { path, assetId: saving.assetId }).then(result => {
      setSaving(null);
      os.notify({ id: "image-studio-copy", level: "success", message: "Saved " + short(result.path) });
    }).catch(() => {});
  };

  const choosePicture = event => {
    const file = event.target.files?.[0];
    event.target.value = ""; // Permit choosing the same file after a failed transfer.
    if (!file) return;
    setShowing("work");
    void run("import", { file }).then(() => { setSaving(null); setTab("edit"); }).catch(() => {});
  };

  const shared = { busy: running, run, asset, jobs, readiness, workspaceRoot: session?.cwd || "" };
  const selectionStyle = useMemo(() => {
    if (!selection || !asset?.dimensions) return null;
    return { left: `${(selection.x / asset.dimensions.width) * 100}%`, top: `${(selection.y / asset.dimensions.height) * 100}%`, width: `${(selection.width / asset.dimensions.width) * 100}%`, height: `${(selection.height / asset.dimensions.height) * 100}%` };
  }, [selection, asset]);

  const openForm = id => { setForm(id); if (id.startsWith("ga:")) setTool(id.slice(3)); };
  const closeForm = () => { setForm(false); setAdjust({ brightness: 1, contrast: 1, saturation: 1 }); };
  const words = find.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const fits = row => words.every(word => `${row.prompt || ""} ${operationName(row)}`.toLowerCase().includes(word));
  const revisions = (history?.revisions || []).map((row, at) => ({ row, at })).filter(({ row }) => fits(row)).reverse();
  // The rest of the library: other takes and tries, and changes that were kept aside (the picture moved on meanwhile,
  // or the job was stopped after the answer came). None is silently lost.
  const others = (state?.library || []).filter(row => !(history?.revisions || []).some(rev => rev.sha256 === row.sha256)).filter(fits).slice(0, 24);
  const climb = jobs.find(job => job.kind === "hillclimb" && (job.status === "running" || job.ladder?.length));
  const title = asset ? asset.prompt || operationName(asset) : "";

  return (
    <AppFrame className={`nx-is${form ? " has-form" : ""}`} label="Image Studio" data-tab={form || tab} showing={showing} actionOn="work" onBack={() => setShowing("list")} backLabel="Show your pictures" listLabel="Your pictures"
      find={asset || others.length ? <Find value={find} onChange={setFind} label="Find a picture" /> : null}
      title={title} status={asset ? dims(asset) : null}
      tools={<>
        <input ref={picker} type="file" hidden accept={IMAGE_TYPES.join(",")} onChange={choosePicture} />
        <Button className="nx-is-open" icon={ImagePlus} aria-label="Open picture" disabled={Boolean(posting)} loading={posting === "import"} onClick={() => picker.current?.click()}>Open picture</Button>
        {asset ? <>
        {canUndo ? <IconButton icon={Undo2} label="Undo" onClick={() => act("undo", {})} /> : null}
        {canRedo ? <IconButton icon={Redo2} label="Redo" onClick={() => act("redo", {})} /> : null}
        <Menu text="Adjust" label="Adjust the picture" icon={PencilRuler} items={[
          selection && { id: "crop", label: "Crop to the area", icon: Crop, disabled: running, onSelect: () => act("crop", { region: selection }) },
          { id: "light", label: "Light and colour", icon: SlidersHorizontal, onSelect: () => openForm("light") },
          { id: "rotate", label: "Turn a quarter right", icon: RotateCw, disabled: running, onSelect: () => act("adjust", { rotate: 90 }) },
          { id: "fliph", label: "Flip left to right", icon: FlipHorizontal, disabled: running, onSelect: () => act("adjust", { flipHorizontal: true }) },
          { id: "flipv", label: "Flip top to bottom", icon: FlipVertical, disabled: running, onSelect: () => act("adjust", { flipVertical: true }) },
          "-",
          { id: "x2", label: "Twice the size", icon: ZoomIn, disabled: running, onSelect: () => act("upscale", { factor: 2 }) },
          { id: "x4", label: "Four times the size", icon: ZoomIn, disabled: running, onSelect: () => act("upscale", { factor: 4 }) },
          { id: "vary", label: "Make three other takes", icon: Layers, disabled: running || Boolean(drawingNeeds(readiness)), hint: drawingNeeds(readiness), onSelect: () => act("variations", { count: 3, hint: "" }) },
        ]} />
        </> : null}
      </>}
      action={<>
        <Menu text="Game art and 3D" label="Game art and 3D" icon={Gamepad2} aria-label="Game art and 3D" items={FORMS.filter(row => row.id !== "ga:scan" || asset).map(row => (row === "-" ? row : { ...row, onSelect: () => openForm(row.id) }))} />
        {asset ? <Button className="nx-is-send" icon={MessageSquarePlus} aria-label="Send to chat" onClick={() => void sendToChat(false)}>Send to chat</Button> : null}
      </>}
      menu={asset ? <Menu label="More for this picture" items={[
        { id: "save", label: "Save a copy", icon: Download, onSelect: () => {
          os.dismiss("image-studio-copy");
          setFailure("");
          setSaving({ path: pictureCopyPath(asset, isOtherPc(session) ? "" : session?.cwd), assetId: asset.id });
          setShowing("work");
        } },
        { id: "copy", label: "Copy its path", icon: Copy, onSelect: () => copyText(asset.path) },
        { id: "ask", label: "Ask an agent in a new chat", icon: Wand2, onSelect: () => void sendToChat(true) },
      ]} /> : null}
      list={revisions.length || others.length || words.length ? <>
        {revisions.length ? <section aria-label="This picture, step by step"><h2 className="nx-is-shots-title">This picture, step by step</h2><div className="nx-is-shots">
          {revisions.map(({ row, at }) => <Shot key={row.id || at} row={row} current={at === history.index} ahead={at > history.index} name={`${at + 1}. ${operationName(row)}`} onOpen={open} />)}
        </div></section> : null}
        {others.length ? <section aria-label="Other pictures"><h2 className="nx-is-shots-title">Other pictures</h2><div className="nx-is-shots">
          {others.map(row => <Shot key={row.id} row={row} current={row.sha256 === asset?.sha256} name={row.score != null ? `${operationName(row)}, ${row.score} of 100` : operationName(row)} onOpen={open} />)}
        </div></section> : null}
        {!revisions.length && !others.length ? <p className="nx-is-empty">No picture matches “{find.trim()}”.</p> : null}
      </> : null}>
      <div className="nx-is-desk">
        <div className="nx-is-main">
          {saving !== null ? (
            <form className="nx-is-save" onSubmit={saveCopy}>
              <label className="nx-is-field"><span className="nx-is-label">Save a copy on the computer</span><input className="nx-input" autoFocus value={saving.path} disabled={posting === "export"} onChange={event => { setFailure(""); setSaving({ ...saving, path: event.target.value }); }} onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); setSaving(null); setFailure(""); } }} /></label>
              <Button type="submit" variant="outline" loading={posting === "export"} disabled={Boolean(posting) || !saving.path.trim()}>Save</Button><Button disabled={posting === "export"} onClick={() => { setSaving(null); setFailure(""); }}>Cancel</Button>
            </form>
          ) : null}
          <div className={`nx-is-canvas${asset ? " nx-app-plate" : ""}${running ? " is-busy" : ""}`}>
            {asset ? (
              <div className="nx-is-frame" {...handlers} title="Drag over a part to change only that part">
                <SwapImage ref={imageRef} src={url(asset.url)} alt={asset.prompt || "The open picture"} draggable={false} className={asset.operation === "gameart-pixel_art" ? "is-pixelated" : undefined}
                  style={form === "light" ? { filter: `brightness(${adjust.brightness}) contrast(${adjust.contrast}) saturate(${adjust.saturation})` } : undefined} />
                {selectionStyle ? <div className="nx-is-selection" style={selectionStyle} /> : null}
              </div>
            ) : !state && !error ? <PaneLoading what="your pictures" shape="frame" /> : (
              <div className="nx-is-welcome">
                <Icon as={ImagePlus} size={26} />
                <strong>Say what you want to see</strong>
                <ul>{FIRST_IDEAS.map(idea => <li key={idea}><button type="button" onClick={() => { const box = boxRef.current; if (!box) return; Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(box, idea); box.dispatchEvent(new Event("input", { bubbles: true })); box.focus(); }}>{idea}</button></li>)}</ul>
              </div>
            )}
          </div>
          {failure || error ? <p className="nx-is-note is-error" role="alert">{pictureProblem(failure) || <ErrorNotice error={failure || error} />}</p> : null}
          <JobStrip jobs={jobs} onCancel={cancel} />
          {tab === "climb" && climb ? <Ladder job={climb} /> : null}
          {form && form !== "light" ? null : <MakeBox way={["create", "edit", "climb"].includes(tab) ? tab : "create"} setWay={setTab} busy={running} run={run} asset={asset} selection={selection} clearSelection={() => setSelection(null)} readiness={readiness} boxRef={boxRef} />}
        </div>
        {form ? (
          <aside className="nx-is-form nx-scroll" aria-label={form === "light" ? "Light and colour" : formName(form)} onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeForm(); } }}>
            <header><strong>{form === "light" ? "Light and colour" : formName(form)}</strong><CloseButton label="Close this form" onClick={closeForm} /></header>
            {form === "light" ? <LightPanel busy={running} run={run} adjust={adjust} setAdjust={setAdjust} onClose={closeForm} />
              : form === "assets" ? <AssetsPanel {...shared} /> : form === "model" ? <ModelPanel {...shared} /> : <GameArtPanel key={tool} {...shared} tool={tool} />}
          </aside>
        ) : null}
      </div>
    </AppFrame>
  );
}
