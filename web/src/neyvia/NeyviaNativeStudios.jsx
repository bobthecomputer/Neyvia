import { useEffect, useRef, useState } from "react";
import { Aperture, AudioLines, Download, FileText, Film, FlipHorizontal2, FolderOpen, Image as ImageIcon, Pause, Play, Plus, RotateCcw, RotateCw, ShieldCheck, Sparkles, Trash2 } from "lucide-react";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts } from "./next/NxDesk.jsx";
import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { Empty, Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button, IconButton } from "./next/nxPrimitives.jsx";
import "./next/nxDesk.css";
import "./neyviaNativeStudios.css";

// Five small studios on the app layout: a picture, a film, a piece of research, a permitted security test and a
// recording. Each keeps its one project on this PC, opens on it, and has its main action top right.
const STUDIO_META = Object.freeze({
  "lumaforge": {
    id: "lumaforge",
    name: "LumaForge",
    summary: "Adjust an image, create a variation, and export at full size.",
    icon: Aperture,
  },
  "frameweave": {
    id: "frameweave",
    name: "Frameweave",
    summary: "Review footage, mark a cut, and capture a frame.",
    icon: Film,
  },
  "citecraft": {
    id: "citecraft",
    name: "CiteCraft",
    summary: "Keep sources, claims, and research notes together.",
    icon: FileText,
  },
  "aegis-range": {
    id: "aegis-range",
    name: "Aegis Range",
    summary: "Set the scope of an authorized assessment and record your findings.",
    icon: ShieldCheck,
  },
  "cueledger": {
    id: "cueledger",
    name: "CueLedger",
    summary: "Listen, mark a moment, and keep your notes in time.",
    icon: AudioLines,
  },
});

function loadStored(key, fallback) {
  if (typeof window === "undefined") return fallback;
  try {
    const value = window.localStorage.getItem(key);
    return value ? { ...fallback, ...JSON.parse(value) } : fallback;
  } catch {
    return fallback;
  }
}

function usePersistentProject(key, fallback) {
  const [project, setProject] = useState(() => loadStored(key, fallback));
  useEffect(() => {
    try {
      window.localStorage.setItem(key, JSON.stringify(project));
    } catch {
      // The workspace remains usable when storage is unavailable.
    }
  }, [key, project]);
  return [project, setProject];
}

function downloadText(filename, value, type = "text/plain;charset=utf-8") {
  const blob = new Blob([value], { type });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

function formatTimestamp(value) {
  const seconds = Math.max(0, Number(value) || 0);
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds - minutes * 60;
  return `${String(minutes).padStart(2, "0")}:${remainder.toFixed(2).padStart(5, "0")}`;
}

/** The studio's frame. `title` names the open project. */
function Studio({ meta, children, ...frame }) {
  return <AppFrame label={meta.name} data-native-studio={meta.id} {...frame}>{children}</AppFrame>;
}
/** The hidden file picker behind every "Open…" button of a studio. */
function usePicker(studio, accept, onChange) {
  const input = useRef(null);
  return [<input key="pick" ref={input} className="nx-visually-hidden" tabIndex={-1} aria-hidden="true" accept={accept} data-studio-file-input={studio} onChange={event => { onChange(event); event.target.value = ""; }} type="file" />, () => input.current?.click()];
}
const Field = ({ label, hint = "", children }) => <label className="nx-desk-field"><span>{label}</span>{children}{hint ? <small>{hint}</small> : null}</label>;
const Said = ({ children }) => (children ? <p className="nx-desk-muted" role="status">{children}</p> : null);

const IMAGE_DEFAULT = Object.freeze({
  name: "Untitled image",
  source: "",
  prompt: "",
  brightness: 100,
  contrast: 100,
  saturation: 100,
  blur: 0,
  rotation: 0,
  flipX: false,
  background: "#111317",
  receipt: null,
});

function LumaForge({ callBackend, meta }) {
  const [project, setProject] = usePersistentProject("neyvia.studio.lumaforge.v1", IMAGE_DEFAULT);
  const [runtimeSource, setRuntimeSource] = useState(project.source || "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const canvasRef = useRef(null);
  const [loadedImage, setLoadedImage] = useState(null);

  useEffect(() => {
    setLoadedImage(null);
    if (!runtimeSource) return;
    let cancelled = false;
    const image = new Image();
    image.crossOrigin = "anonymous";
    image.onload = () => {
      if (cancelled) return;
      setLoadedImage(image);
    };
    image.onerror = () => { if (cancelled) return; setMessage("That file could not be opened as a picture. Choose another one."); setRuntimeSource(""); };
    image.src = runtimeSource;
    return () => { cancelled = true; if (runtimeSource.startsWith('blob:')) URL.revokeObjectURL(runtimeSource); };
  }, [runtimeSource]);

  useEffect(() => {
    if (!loadedImage) return;
    const image = loadedImage;
      const canvas = canvasRef.current;
      const context = canvas?.getContext("2d");
      if (!context) return;
      const sideways = project.rotation % 180 !== 0;
      canvas.width = sideways ? image.naturalHeight : image.naturalWidth;
      canvas.height = sideways ? image.naturalWidth : image.naturalHeight;
      context.save();
      context.fillStyle = project.background;
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.filter = `brightness(${project.brightness}%) contrast(${project.contrast}%) saturate(${project.saturation}%) blur(${project.blur}px)`;
      context.translate(canvas.width / 2, canvas.height / 2);
      context.rotate((project.rotation * Math.PI) / 180);
      context.scale(project.flipX ? -1 : 1, 1);
      const width = image.naturalWidth;
      const height = image.naturalHeight;
      context.drawImage(image, -width / 2, -height / 2, width, height);
      context.restore();
  }, [
    loadedImage,
    project.background,
    project.blur,
    project.brightness,
    project.contrast,
    project.flipX,
    project.rotation,
    project.saturation,
  ]);

  const update = (field, value) => setProject(current => ({ ...current, [field]: value }));
  const resetAdjustments = () =>
    setProject(current => ({
      ...current,
      brightness: 100,
      contrast: 100,
      saturation: 100,
      blur: 0,
      rotation: 0,
      flipX: false,
    }));

  const onFile = event => {
    const file = event.target.files?.[0];
    if (!file) return;
    const source = URL.createObjectURL(file);
    setRuntimeSource(source);
    setProject(current => ({ ...current, name: file.name, receipt: null, source: "" }));
    setMessage("");
  };

  const generate = async () => {
    if (!project.prompt.trim() || typeof callBackend !== "function") return;
    setBusy(true);
    setMessage("");
    try {
      const requestId = `lumaforge-${Date.now().toString(36)}`;
      const result = await callBackend("image_playground_operation_command", {
        requestId,
        operation: "generate",
        providerId: "codex_subscription_gpt_image2",
        size: "1024x1024",
        canvas: { width: 1024, height: 1024 },
        prompt: { text: project.prompt.trim() },
        skillInvocation: {
          skillId: "imagegen",
          mode: "installed-skill",
          requireReceipt: true,
        },
      });
      const receipt = result?.receipt?.skillInvocation;
      const dimensionsMatch = result?.receipt?.dimensionCheck?.matches !== false;
      if (
        result?.providerStatus !== "available"
        || !result?.previewUrl
        || receipt?.status !== "executed"
        || receipt?.skillId !== "imagegen"
      ) {
        throw new Error(result?.message || "No picture came back.");
      }
      setRuntimeSource(result.previewUrl);
      setProject(current => ({
        ...current,
        name: `Generated ${new Date().toLocaleTimeString("en-GB")}`,
        source: result.previewUrl,
        receipt: {
          requestId: result.requestId || requestId,
          artifactPath: result.outputArtifactPath || result.imagePath || "",
          manifestPath: result.manifestPath || "",
          model: result.model || "gpt-image-2",
          provider: result.provider || "openai-codex",
          skillSha256: receipt.skillSha256 || "",
          dimensionsMatch,
          semanticReview: result?.receipt?.semanticReview || "required",
        },
      }));
      setMessage(
        dimensionsMatch
          ? "Made. Look at it closely before you use it."
          : "Made, but not in the size that was asked for.",
      );
    } catch (error) {
      setMessage(<ErrorNotice error={String(error?.message || error || "No picture was made.")} />);
    } finally {
      setBusy(false);
    }
  };

  const exportPng = () => {
    const canvas = canvasRef.current;
    if (!canvas || !loadedImage) return;
    const anchor = document.createElement("a");
    anchor.download = `${project.name.replace(/\.[^.]+$/, "") || "lumaforge"}-export.png`;
    anchor.href = canvas.toDataURL("image/png");
    anchor.click();
    setMessage("Saved as a copy. Your file stays as it was.");
  };

  const [picker, pick] = usePicker("lumaforge", "image/*", onFile);
  const changed = ["brightness", "contrast", "saturation"].some(field => project[field] !== 100) || project.blur || project.rotation || project.flipX;
  const make = (
    <form className="nx-desk-form" onSubmit={event => { event.preventDefault(); void generate(); }}>
      <Field label="What should the picture show?"><textarea className="nx-input" onChange={event => update("prompt", event.target.value)} rows={4} value={project.prompt} /></Field>
      <div><Button type="submit" variant="outline" icon={Sparkles} busy={busy} disabled={busy || !project.prompt.trim()}>Make it</Button></div>
    </form>
  );
  const open = Boolean(runtimeSource);
  return (
    <Studio meta={meta} title={open ? project.name : ""} status={open && loadedImage ? `${loadedImage.naturalWidth} × ${loadedImage.naturalHeight}` : null}
      tools={open ? <Button icon={RotateCw} onClick={() => update("rotation", (project.rotation + 90) % 360)}>Turn</Button> : null}
      action={loadedImage ? <Button variant="primary" icon={Download} onClick={exportPng}>Save a copy</Button> : null}
      menu={open ? <Menu label="More for this picture" items={[
        { id: "open", label: "Open another picture", icon: FolderOpen, onSelect: pick },
        { id: "flip", label: "Mirror it", icon: FlipHorizontal2, checked: Boolean(project.flipX), onSelect: () => update("flipX", !project.flipX) },
        changed ? { id: "reset", label: "Undo all changes", icon: RotateCcw, onSelect: resetAdjustments } : null]} /> : null}>
      {picker}
      {open ? (
        <div className="nx-st-split">
          <div className="nx-app-plate nx-st-plate"><canvas aria-label="The picture with your changes" ref={canvasRef} /></div>
          <aside className="nx-st-side" aria-label="Change the picture">
            {[["brightness", "Brightness", 25, 175], ["contrast", "Contrast", 25, 175], ["saturation", "Colour", 0, 200], ["blur", "Blur", 0, 12]].map(([field, label, min, max]) => (
              <label key={field} className="nx-st-slide"><span>{label}<output>{project[field]}</output></span>
                <input max={max} min={min} onChange={event => update(field, Number(event.target.value))} type="range" value={project[field]} /></label>
            ))}
            <Said>{message}</Said>
            <Fold label="Make a new picture">{make}</Fold>
            {project.receipt ? <Fold label="How it was made"><Facts rows={[["Made by", project.receipt.model], ["Through", project.receipt.provider], ["Size", project.receipt.dimensionsMatch === false ? "Not the one asked for" : "As asked"], ["Number", project.receipt.requestId]]} /></Fold> : null}
          </aside>
        </div>
      ) : (
        <div className="nx-desk-page">
          <Empty icon={Aperture} title="Open a picture to change its light and colour" line="Your file stays as it is. You save a copy." action={<Button variant="primary" icon={FolderOpen} onClick={pick}>Open a picture</Button>} />
          <div className="nx-st-centre"><Said>{message}</Said><Fold label="Or have one made">{make}</Fold></div>
        </div>
      )}
    </Studio>
  );
}

const VIDEO_DEFAULT = Object.freeze({
  name: "Untitled cut",
  inPoint: 0,
  outPoint: 0,
  duration: 0,
  notes: "",
  sourceName: "",
});

function Frameweave({ meta }) {
  const [project, setProject] = usePersistentProject("neyvia.studio.frameweave.v1", VIDEO_DEFAULT);
  const [videoUrl, setVideoUrl] = useState("");
  const [playing, setPlaying] = useState(false);
  const [message, setMessage] = useState("");
  const videoRef = useRef(null);
  const posterRef = useRef(null);

  const update = (field, value) => setProject(current => ({ ...current, [field]: value }));
  const onFile = event => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (videoUrl) URL.revokeObjectURL(videoUrl);
    setVideoUrl(URL.createObjectURL(file));
    setProject(current => ({ ...current, name: file.name.replace(/\.[^.]+$/, ""), sourceName: file.name }));
    setMessage("");
  };
  const onMetadata = event => {
    const duration = Number(event.currentTarget.duration || 0);
    setProject(current => ({ ...current, duration, inPoint: 0, outPoint: duration }));
  };
  const togglePlayback = async () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) {
      video.currentTime = Math.max(project.inPoint, Math.min(video.currentTime, project.outPoint || video.duration));
      try { await video.play(); } catch { setPlaying(false); setMessage(<ErrorNotice error={"This video does not play here. Choose another one."} />); }
    } else {
      video.pause();
      setPlaying(false);
    }
  };
  const onTimeUpdate = event => {
    if (project.outPoint > 0 && event.currentTarget.currentTime >= project.outPoint) {
      event.currentTarget.pause();
      event.currentTarget.currentTime = project.inPoint;
      setPlaying(false);
    }
  };
  const captureFrame = () => {
    const video = videoRef.current;
    const canvas = posterRef.current;
    const context = canvas?.getContext("2d");
    if (!video || !canvas || !context || !video.videoWidth) return;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    const anchor = document.createElement("a");
    anchor.download = `${project.name || "frameweave"}-frame.png`;
    anchor.href = canvas.toDataURL("image/png");
    anchor.click();
    setMessage(`Saved the picture at ${formatTimestamp(video.currentTime)}.`);
  };
  const exportDecision = () => {
    const receipt = {
      schema: "neyvia.frameweave.edl/v1",
      exportedAt: new Date().toISOString(),
      project: project.name,
      source: project.sourceName,
      durationSeconds: project.duration,
      inPointSeconds: project.inPoint,
      outPointSeconds: project.outPoint,
      selectedDurationSeconds: Math.max(0, project.outPoint - project.inPoint),
      notes: project.notes,
    };
    downloadText(`${project.name || "frameweave"}-edit.json`, JSON.stringify(receipt, null, 2), "application/json");
    setMessage("Saved. The file says where the cut starts and ends.");
  };

  const [picker, pick] = usePicker("frameweave", "video/*", onFile);
  const share = value => `${project.duration ? (value / project.duration) * 100 : 0}%`;
  return (
    <Studio meta={meta} title={videoUrl ? project.name : ""} status={videoUrl ? `${Math.max(0, project.outPoint - project.inPoint).toFixed(1)} s chosen` : null}
      action={videoUrl ? <Button variant="primary" icon={Download} onClick={exportDecision}>Save the cut</Button> : null}
      menu={videoUrl ? <Menu label="More for this video" items={[
        { id: "frame", label: "Save this moment as a picture", icon: ImageIcon, onSelect: captureFrame },
        { id: "open", label: "Open another video", icon: FolderOpen, onSelect: pick }]} /> : null}>
      {picker}
      <canvas hidden ref={posterRef} />
      <div className="nx-desk-page">
        {videoUrl ? <>
          <div className="nx-app-plate nx-st-plate"><video aria-label="The video" onEnded={() => setPlaying(false)} onLoadedMetadata={onMetadata} onPause={() => setPlaying(false)} onPlay={() => setPlaying(true)}
            onError={() => { setPlaying(false); setMessage("This video does not open here. Choose another one."); }} onTimeUpdate={onTimeUpdate} ref={videoRef} src={videoUrl} /></div>
          <div className="nx-st-line">
            <IconButton icon={playing ? Pause : Play} label={playing ? "Pause video" : "Play video"} onClick={togglePlayback} />
            <div className="nx-st-cut" aria-hidden="true"><i style={{ left: share(project.inPoint), right: `calc(100% - ${share(project.outPoint)})` }} /></div>
          </div>
          <Said>{message}</Said>
          <div className="nx-desk-form">
            <div className="nx-st-pair">
              <Field label="Starts at, seconds"><input className="nx-input" max={project.duration || 0} min="0" onChange={event => update("inPoint", Math.min(Number(event.target.value), project.outPoint))} step="0.01" type="number" value={project.inPoint} /></Field>
              <Field label="Ends at, seconds"><input className="nx-input" max={project.duration || 0} min={project.inPoint} onChange={event => update("outPoint", Number(event.target.value))} step="0.01" type="number" value={project.outPoint} /></Field>
            </div>
            <Field label="Name"><input className="nx-input" onChange={event => update("name", event.target.value)} value={project.name} /></Field>
            <Field label="Notes for the edit"><textarea className="nx-input" onChange={event => update("notes", event.target.value)} rows={3} value={project.notes} /></Field>
          </div>
        </> : <Empty icon={Film} title={project.sourceName ? `Open ${project.sourceName} again` : "Open a video and mark the part you want"} line={project.sourceName ? "Your marks and notes are still here." : "It stays on this PC."} action={<Button variant="primary" icon={FolderOpen} onClick={pick}>Open a video</Button>} />}
      </div>
    </Studio>
  );
}

const RESEARCH_DEFAULT = Object.freeze({
  title: "New research",
  question: "",
  sources: [],
  claims: [],
});

// A small, real example review: shown faded while the ledger is empty, and loadable as a start.
const RESEARCH_EXAMPLE = Object.freeze({
  title: "Do street trees cool a city?",
  question: "How much do street trees lower summer street temperatures, and when?",
  sources: [
    { id: "source-s1", title: "Ziter et al. 2019, PNAS: Scale-dependent interactions between tree canopy cover and impervious surfaces reduce daytime urban heat", url: "https://doi.org/10.1073/pnas.1817561116", note: "Canopy above about 40% cools a block by up to 5 °C in the day; the effect grows with canopy share." },
    { id: "source-s2", title: "Bowler et al. 2010, Landscape and Urban Planning: Urban greening to cool towns and cities", url: "https://doi.org/10.1016/j.landurbplan.2010.05.006", note: "Meta-analysis: parks are about 1 °C cooler than built areas in the day." },
  ],
  claims: [
    { id: "claim-c1", text: "Dense street canopy lowers daytime street temperature by a few degrees.", sourceIds: ["source-s1", "source-s2"] },
    { id: "claim-c2", text: "The cooling needs enough canopy; a few scattered trees do little.", sourceIds: ["source-s1"] },
  ],
});

// Sources are numbered in the order they were added; a claim cites them as [1], [2]. Internal ids stay internal.
const sourceRefs = (sources, ids) => ids.map(id => {
  const index = sources.findIndex(source => source.id === id);
  return index >= 0 ? `[${index + 1}]` : "A removed source";
}).join(" ");

function Citecraft({ meta }) {
  const [project, setProject] = usePersistentProject("neyvia.studio.citecraft.v1", RESEARCH_DEFAULT);
  const [sourceDraft, setSourceDraft] = useState({ title: "", url: "", note: "" });
  const [claimDraft, setClaimDraft] = useState({ claim: "", sourceIds: [] });
  const [message, setMessage] = useState("");
  const [adding, setAdding] = useState(""); // "source" or "claim": the form that is open
  const update = (field, value) => setProject(current => ({ ...current, [field]: value }));
  const addSource = event => {
    event?.preventDefault();
    if (!sourceDraft.title.trim() || !sourceDraft.url.trim()) return;
    const source = { ...sourceDraft, id: `source-${Date.now().toString(36)}` };
    setProject(current => ({ ...current, sources: [...current.sources, source] }));
    setSourceDraft({ title: "", url: "", note: "" });
    setAdding(""); setMessage("");
  };
  const addClaim = event => {
    event?.preventDefault();
    if (!claimDraft.claim.trim()) return;
    const { sourceIds } = claimDraft;
    const claim = { id: `claim-${Date.now().toString(36)}`, text: claimDraft.claim.trim(), sourceIds };
    setProject(current => ({ ...current, claims: [...current.claims, claim] }));
    setClaimDraft({ claim: "", sourceIds: [] });
    setAdding(""); setMessage("");
  };
  const loadExample = () => {
    setProject({ ...RESEARCH_EXAMPLE, sources: RESEARCH_EXAMPLE.sources.map(item => ({ ...item })), claims: RESEARCH_EXAMPLE.claims.map(item => ({ ...item, sourceIds: [...item.sourceIds] })) });
    setMessage("");
  };
  const exportMarkdown = () => {
    const lines = [
      `# ${project.title}`,
      "",
      project.question ? `Research question: ${project.question}` : "Research question: not set",
      "",
      "## Claims",
      "",
      ...project.claims.flatMap((claim, index) => [
        `${index + 1}. ${claim.text}`,
        `   - Sources: ${sourceRefs(project.sources, claim.sourceIds) || "unlinked"}`,
      ]),
      "",
      "## Source ledger",
      "",
      ...project.sources.flatMap((source, index) => [
        `### [${index + 1}] ${source.title}`,
        "",
        `- URL: ${source.url}`,
        `- Note: ${source.note || "None"}`,
        "",
      ]),
    ];
    downloadText(`${project.title || "citecraft"}.md`, lines.join("\n"));
    setMessage("Saved as a text file.");
  };

  const empty = !project.sources.length && !project.claims.length;
  const draft = field => event => { const { value } = event.target; setSourceDraft(current => ({ ...current, [field]: value })); };
  const sourceForm = (
    <form className="nx-desk-form" onSubmit={addSource}>
      <Field label="Its title"><input className="nx-input" aria-label="Source title" onChange={draft("title")} value={sourceDraft.title} /></Field>
      <Field label="Where it is"><input className="nx-input" aria-label="Source URL" onChange={draft("url")} placeholder="https:// or a DOI" value={sourceDraft.url} /></Field>
      <Field label="What it really says"><textarea className="nx-input" aria-label="Source note" onChange={draft("note")} rows={3} value={sourceDraft.note} /></Field>
      <div className="nx-desk-buttons"><Button type="submit" variant={empty ? "primary" : "outline"} icon={Plus} data-studio-action="add-source" disabled={!sourceDraft.title.trim() || !sourceDraft.url.trim()}>Add source</Button>{empty ? null : <Button onClick={() => setAdding("")}>Cancel</Button>}</div>
    </form>
  );
  const claimForm = (
    <form className="nx-desk-form" onSubmit={addClaim}>
      <Field label="One thing you can say"><textarea className="nx-input" aria-label="Research claim" onChange={event => { const { value } = event.target; setClaimDraft(current => ({ ...current, claim: value })); }} rows={3} value={claimDraft.claim} /></Field>
      {project.sources.length ? <fieldset className="nx-st-picks"><legend>Which sources back it?</legend>{project.sources.map((source, index) => (
        <label key={source.id} className="nx-desk-check"><input type="checkbox" checked={claimDraft.sourceIds.includes(source.id)} onChange={event => { const { checked } = event.target; setClaimDraft(current => ({ ...current, sourceIds: checked ? [...current.sourceIds, source.id] : current.sourceIds.filter(id => id !== source.id) })); }} /> [{index + 1}] {source.title}</label>
      ))}</fieldset> : null}
      <div className="nx-desk-buttons"><Button type="submit" variant="outline" icon={Plus} data-studio-action="add-claim" disabled={!claimDraft.claim.trim()}>Add claim</Button><Button onClick={() => setAdding("")}>Cancel</Button></div>
    </form>
  );

  return (
    <Studio meta={meta} title={project.title} action={empty ? null : <Button variant="primary" icon={Download} onClick={exportMarkdown}>Save as a file</Button>}>
      <div className="nx-desk-page">
        <Field label="What do you want to find out?"><textarea className="nx-input" onChange={event => update("question", event.target.value)} rows={2} value={project.question} /></Field>
        <Section title="Sources" count={project.sources.length || null} action={empty || adding === "source" ? null : <Button size="sm" icon={Plus} onClick={() => setAdding("source")}>Add a source</Button>}>
          {project.sources.length ? <ul className="neyvia-research-list" aria-label="Sources">
            {project.sources.map((source, index) => (
              <li key={source.id}><span>[{index + 1}]</span>
                <div><strong>{source.title}</strong>{source.note ? <p>{source.note}</p> : null}</div>
                <IconButton size="sm" icon={Trash2} label={`Remove ${source.title}`} onClick={() => update("sources", project.sources.filter(item => item.id !== source.id))} /></li>
            ))}
          </ul> : null}
          {empty || adding === "source" ? sourceForm : null}
        </Section>
        {empty ? <button type="button" className="nx-desk-link" data-studio-action="load-example" onClick={loadExample}>Or look at an example first</button>
          : <Section title="What you can say" count={project.claims.length || null} action={adding === "claim" ? null : <Button size="sm" icon={Plus} onClick={() => setAdding("claim")}>Add a claim</Button>}>
            {project.claims.length ? <ul className="neyvia-claim-list">
              {project.claims.map((claim, index) => (
                <li key={claim.id} data-linked={claim.sourceIds.length ? "true" : "false"}><span>{index + 1}</span>
                  <div><strong>{claim.text}</strong><small>{sourceRefs(project.sources, claim.sourceIds) || "Nothing backs this yet"}</small></div>
                  <IconButton size="sm" icon={Trash2} label={`Remove claim ${index + 1}`} onClick={() => update("claims", project.claims.filter(item => item.id !== claim.id))} /></li>
              ))}
            </ul> : null}
            {adding === "claim" ? claimForm : null}
          </Section>}
        <Said>{message}</Said>
        {empty ? null : <Fold label="Name of this research"><Field label="Name"><input className="nx-input" onChange={event => update("title", event.target.value)} value={project.title} /></Field></Fold>}
      </div>
    </Studio>
  );
}

const SECURITY_DEFAULT = Object.freeze({
  engagement: "New test",
  target: "",
  scope: "",
  rules: "Only systems explicitly listed in scope. Stop on instability or unexpected data exposure.",
  authorizationConfirmed: false,
  checklist: {
    inventory: false,
    boundaries: false,
    evidence: false,
    cleanup: false,
  },
  findings: [],
});

const SEVERITIES = { critical: "Very bad", high: "Bad", medium: "Medium", low: "Small", informational: "Good to know" };

function AegisRange({ meta }) {
  const [project, setProject] = usePersistentProject("neyvia.studio.aegis-range.v1", SECURITY_DEFAULT);
  const [draft, setDraft] = useState({ title: "", severity: "medium", evidence: "", remediation: "" });
  const [message, setMessage] = useState("");
  const [adding, setAdding] = useState(false);
  const update = (field, value) => setProject(current => ({ ...current, [field]: value }));
  const ready = Boolean(project.authorizationConfirmed && project.target.trim() && project.scope.trim());
  const [limits, setLimits] = useState(!ready); // the page of what may be tested: open until it is agreed
  const addFinding = event => {
    event?.preventDefault();
    if (!ready || !draft.title.trim()) return;
    const finding = { ...draft, id: `finding-${Date.now().toString(36)}`, createdAt: new Date().toISOString() };
    setProject(current => ({ ...current, findings: [...current.findings, finding] }));
    setDraft({ title: "", severity: "medium", evidence: "", remediation: "" });
    setAdding(false); setMessage("");
  };
  const exportReport = () => {
    const report = {
      schema: "neyvia.aegis-range.report/v1",
      exportedAt: new Date().toISOString(),
      engagement: project.engagement,
      target: project.target,
      scope: project.scope,
      rules: project.rules,
      authorizationConfirmed: project.authorizationConfirmed,
      checklist: project.checklist,
      findings: project.findings,
    };
    downloadText(`${project.engagement || "aegis-range"}-report.json`, JSON.stringify(report, null, 2), "application/json");
    setMessage("Saved, with what you were allowed to test.");
  };

  const draftField = field => event => { const { value } = event.target; setDraft(current => ({ ...current, [field]: value })); };
  return (
    <Studio meta={meta} title={project.engagement} status={ready ? null : "Say what you may test first"}
      action={ready && project.findings.length ? <Button variant="primary" icon={Download} onClick={exportReport}>Save the report</Button> : null}>
      <div className="nx-desk-page">
        <Fold label={ready ? `What you may test: ${project.target}` : "What you may test"} open={limits} onToggle={event => setLimits(event.currentTarget.open)}>
          <div className="nx-desk-form">
            <Field label="The thing you test"><input className="nx-input" aria-label="Authorized target" onChange={event => update("target", event.target.value)} placeholder="A computer, an app or a lab" value={project.target} /></Field>
            <Field label="Exactly which parts"><textarea className="nx-input" aria-label="Exact scope" onChange={event => update("scope", event.target.value)} placeholder="Addresses, ports, accounts, dates" rows={3} value={project.scope} /></Field>
            <Field label="When to stop"><textarea className="nx-input" onChange={event => update("rules", event.target.value)} rows={3} value={project.rules} /></Field>
            <Field label="Name of this test"><input className="nx-input" onChange={event => update("engagement", event.target.value)} value={project.engagement} /></Field>
            <label className="nx-desk-check"><input checked={project.authorizationConfirmed} onChange={event => { update("authorizationConfirmed", event.target.checked); if (event.target.checked && project.target.trim() && project.scope.trim()) setLimits(false); }} type="checkbox" /> I own this or have permission to test it</label>
          </div>
        </Fold>
        {ready ? <>
          <Section title="What you found" count={project.findings.length || null} action={adding ? null : <Button size="sm" icon={Plus} onClick={() => setAdding(true)}>Add a problem</Button>}>
            {project.findings.length || adding ? null : <p className="nx-desk-muted">Nothing yet.</p>}
            {project.findings.map(finding => <Row key={finding.id} title={finding.title} line={[finding.evidence, finding.remediation].filter(Boolean).join(" Fix: ")} meta={SEVERITIES[finding.severity]} tone={["critical", "high"].includes(finding.severity) ? "error" : ""}
              actions={<IconButton size="sm" icon={Trash2} label={`Remove ${finding.title}`} onClick={() => update("findings", project.findings.filter(item => item.id !== finding.id))} />} />)}
            {adding ? <form className="nx-desk-form" onSubmit={addFinding}>
              <Field label="The problem"><input className="nx-input" aria-label="Finding title" onChange={draftField("title")} value={draft.title} /></Field>
              <Field label="How bad is it?"><select className="nx-input" aria-label="Finding severity" onChange={draftField("severity")} value={draft.severity}>{Object.entries(SEVERITIES).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></Field>
              <Field label="What you saw, and how to see it again"><textarea className="nx-input" aria-label="Finding evidence" onChange={draftField("evidence")} rows={3} value={draft.evidence} /></Field>
              <Field label="How to fix it"><textarea className="nx-input" aria-label="Finding remediation" onChange={draftField("remediation")} rows={3} value={draft.remediation} /></Field>
              <div className="nx-desk-buttons"><Button type="submit" variant="outline" icon={Plus} data-studio-action="record-finding" disabled={!draft.title.trim()}>Keep it</Button><Button onClick={() => setAdding(false)}>Cancel</Button></div>
            </form> : null}
          </Section>
          <Section title="Along the way">
            {[["inventory", "Write down what is there, and who owns it"], ["boundaries", "Check that every test stays inside the limits"], ["evidence", "Keep the time and the steps of what you see"], ["cleanup", "Take out your test data and see that all still works"]].map(([id, label]) => (
              <label key={id} className="nx-desk-check"><input checked={project.checklist[id]} onChange={event => update("checklist", { ...project.checklist, [id]: event.target.checked })} type="checkbox" /> {label}</label>
            ))}
          </Section>
        </> : null}
        <Said>{message}</Said>
      </div>
    </Studio>
  );
}

const AUDIO_DEFAULT = Object.freeze({
  title: "",
  sourceName: "",
  sourceType: "",
  sourceSize: 0,
  duration: 0,
  inPoint: 0,
  outPoint: 0,
  peaks: [],
  notes: [],
});

function audioPeaks(buffer, count = 112) {
  const channel = buffer.getChannelData(0);
  const blockSize = Math.max(1, Math.floor(channel.length / count));
  return Array.from({ length: count }, (_, index) => {
    const start = index * blockSize;
    const end = Math.min(channel.length, start + blockSize);
    let peak = 0;
    for (let cursor = start; cursor < end; cursor += 1) {
      peak = Math.max(peak, Math.abs(channel[cursor]));
    }
    return Number(Math.max(0.035, Math.min(1, peak)).toFixed(4));
  });
}

function CueLedger({ meta }) {
  const [project, setProject] = usePersistentProject("neyvia.studio.cueledger.v1", AUDIO_DEFAULT);
  const [audioUrl, setAudioUrl] = useState("");
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(Number(project.duration) || 0);
  const [playing, setPlaying] = useState(false);
  const [noteDraft, setNoteDraft] = useState("");
  const [message, setMessage] = useState("");
  const audioRef = useRef(null);

  useEffect(() => () => {
    if (audioUrl) URL.revokeObjectURL(audioUrl);
  }, [audioUrl]);

  const update = (field, value) => setProject(current => ({ ...current, [field]: value }));
  const activeDuration = Math.max(0, duration || Number(project.duration) || 0);
  const activeOutPoint = Math.max(Number(project.inPoint) || 0, Number(project.outPoint) || activeDuration);
  const sourceLinked = Boolean(audioUrl);

  const selectAudio = async event => {
    const file = event.target.files?.[0];
    if (!file) return;
    const nextUrl = URL.createObjectURL(file);
    setAudioUrl(nextUrl);
    setCurrentTime(0);
    setPlaying(false);
    setMessage("Reading the recording");

    let decodedDuration = 0;
    let peaks = [];
    const AudioContextImplementation = window.AudioContext || window.webkitAudioContext;
    if (AudioContextImplementation) {
      const context = new AudioContextImplementation();
      try {
        const decoded = await context.decodeAudioData(await file.arrayBuffer());
        decodedDuration = Number(decoded.duration) || 0;
        peaks = audioPeaks(decoded);
      } catch {
        setMessage(<ErrorNotice error={"It plays, but its wave cannot be drawn."} />);
      } finally {
        await context.close().catch(() => {});
      }
    }

    setDuration(decodedDuration);
    setProject(current => ({
      ...current,
      sourceName: file.name,
      sourceType: file.type || "audio",
      sourceSize: file.size,
      duration: decodedDuration,
      inPoint: 0,
      outPoint: decodedDuration,
      peaks,
      notes: [],
    }));
    if (peaks.length) setMessage("");
  };

  const handleLoadedMetadata = event => {
    const nextDuration = Number(event.currentTarget.duration) || 0;
    setDuration(nextDuration);
    setProject(current => ({
      ...current,
      duration: nextDuration,
      outPoint: Number(current.outPoint) > 0
        ? Math.min(Number(current.outPoint), nextDuration)
        : nextDuration,
    }));
  };

  const handleTimeUpdate = event => {
    const nextTime = Number(event.currentTarget.currentTime) || 0;
    if (activeOutPoint > Number(project.inPoint) && nextTime >= activeOutPoint) {
      event.currentTarget.pause();
      event.currentTarget.currentTime = Number(project.inPoint) || 0;
      setCurrentTime(Number(project.inPoint) || 0);
      setPlaying(false);
      setMessage("");
      return;
    }
    setCurrentTime(nextTime);
  };

  const togglePlayback = async () => {
    const audio = audioRef.current;
    if (!audio) {
      setMessage("Open the recording first.");
      return;
    }
    if (!audio.paused) {
      audio.pause();
      return;
    }
    const inPoint = Number(project.inPoint) || 0;
    if (audio.currentTime < inPoint || audio.currentTime >= activeOutPoint) {
      audio.currentTime = inPoint;
      setCurrentTime(inPoint);
    }
    try {
      await audio.play();
    } catch {
      setMessage(<ErrorNotice error={"It did not start. Press play again."} />);
    }
  };

  const seek = event => {
    const nextTime = Number(event.target.value) || 0;
    if (audioRef.current) audioRef.current.currentTime = nextTime;
    setCurrentTime(nextTime);
  };

  const markIn = () => {
    const nextIn = Math.max(0, Math.min(currentTime, activeDuration));
    setProject(current => ({
      ...current,
      inPoint: nextIn,
      outPoint: Math.max(Number(current.outPoint) || activeDuration, Math.min(activeDuration, nextIn + 0.05)),
    }));
    setMessage("");
  };

  const markOut = () => {
    const inPoint = Number(project.inPoint) || 0;
    const nextOut = Math.max(inPoint + 0.05, Math.min(currentTime, activeDuration));
    update("outPoint", Math.min(activeDuration, nextOut));
    setMessage("");
  };

  const addNote = event => {
    event?.preventDefault();
    const note = noteDraft.trim();
    if (!note || !project.sourceName) return;
    const entry = {
      id: `cue-${Date.now().toString(36)}`,
      time: Number(currentTime.toFixed(3)),
      note,
    };
    setProject(current => ({
      ...current,
      notes: [...current.notes, entry].sort((left, right) => left.time - right.time),
    }));
    setNoteDraft("");
    setMessage("");
  };

  const jumpToCue = cue => {
    const nextTime = Math.min(Number(cue.time) || 0, activeDuration);
    if (audioRef.current) audioRef.current.currentTime = nextTime;
    setCurrentTime(nextTime);
    setMessage("");
  };

  const exportCueSheet = () => {
    const payload = {
      schema: "neyvia.cueledger.cue-sheet/v1",
      exportedAt: new Date().toISOString(),
      title: project.title,
      source: {
        name: project.sourceName,
        mediaType: project.sourceType,
        bytes: project.sourceSize,
        durationSeconds: activeDuration,
        localOnly: true,
      },
      range: {
        inSeconds: Number(project.inPoint) || 0,
        outSeconds: activeOutPoint,
      },
      cues: project.notes,
    };
    const filename = (project.title || "cueledger").trim().replace(/[^\w.-]+/g, "-").toLowerCase();
    downloadText(`${filename || "cueledger"}-cues.json`, JSON.stringify(payload, null, 2), "application/json");
    setMessage("Saved, with the part you chose and your notes.");
  };

  const [picker, pick] = usePicker("cueledger", "audio/*,.wav,.mp3,.m4a,.aac,.flac,.ogg,.opus", selectAudio);
  const length = Math.max(0, activeOutPoint - Number(project.inPoint || 0));
  return (
    <Studio meta={meta} title={sourceLinked ? project.title || project.sourceName : ""} status={sourceLinked ? `${formatTimestamp(length)} chosen` : null}
      action={sourceLinked ? <Button variant="primary" icon={Download} onClick={exportCueSheet}>Save the notes</Button> : null}
      menu={sourceLinked ? <Menu label="More for this recording" items={[{ id: "open", label: "Open another recording", icon: FolderOpen, onSelect: pick }]} /> : null}>
      {picker}
      <div className="nx-desk-page">
        {sourceLinked ? <>
          <audio onEnded={() => setPlaying(false)} onLoadedMetadata={handleLoadedMetadata} onPause={() => setPlaying(false)} onPlay={() => setPlaying(true)} onTimeUpdate={handleTimeUpdate} ref={audioRef} src={audioUrl} />
          <div className="nx-app-plate nx-st-wave">
            {project.peaks.length ? <div aria-label="The wave of the recording" role="img" className="nx-st-peaks">{project.peaks.map((peak, index) => {
              const position = activeDuration ? (index / Math.max(1, project.peaks.length - 1)) * activeDuration : 0;
              return <span data-inside={position >= Number(project.inPoint) && position <= activeOutPoint ? "true" : "false"} data-passed={position <= currentTime ? "true" : "false"} key={`${index}-${peak}`} style={{ "--nx-st-peak": peak }} />;
            })}</div> : null}
            <input aria-label="Audio playhead" max={Math.max(activeDuration, 0.01)} min="0" onChange={seek} onInput={seek} step="0.01" type="range" value={Math.min(currentTime, activeDuration)} />
          </div>
          <div className="nx-st-line">
            <IconButton icon={playing ? Pause : Play} label={playing ? "Pause audio" : "Play audio"} onClick={togglePlayback} />
            <span className="nx-st-time">{formatTimestamp(currentTime)} of {formatTimestamp(activeDuration)}</span>
            <Button onClick={markIn}>Start here</Button><Button onClick={markOut}>End here</Button>
          </div>
        </> : <Empty icon={AudioLines} title={project.sourceName ? `Open ${project.sourceName} again` : "Open a recording and note what happens when"} line={project.sourceName ? "Your notes are still here." : "It stays on this PC."} action={<Button variant="primary" icon={FolderOpen} onClick={pick}>Open a recording</Button>} />}
        <Said>{message}</Said>
        {project.sourceName ? <Section title="Notes" count={project.notes.length || null}>
          {project.notes.map(cue => <Row key={cue.id} title={cue.note} meta={formatTimestamp(cue.time)} onOpen={sourceLinked ? () => jumpToCue(cue) : undefined}
            actions={<IconButton size="sm" icon={Trash2} label={`Remove the note at ${formatTimestamp(cue.time)}`} onClick={() => update("notes", project.notes.filter(item => item.id !== cue.id))} />} />)}
          {sourceLinked ? <form className="nx-desk-add" onSubmit={addNote}>
            <label><span>What happens at {formatTimestamp(currentTime)}?</span><input className="nx-input" aria-label="Cue note" onChange={event => setNoteDraft(event.target.value)} value={noteDraft} /></label>
            <Button type="submit" variant="outline" icon={Plus} data-studio-action="add-cue" disabled={!noteDraft.trim()}>Add it</Button>
          </form> : null}
        </Section> : null}
        {sourceLinked ? <Fold label="Name and file"><div className="nx-desk-form"><Field label="Name"><input className="nx-input" onChange={event => update("title", event.target.value)} value={project.title} /></Field>
          <Facts rows={[["File", project.sourceName], ["Size", project.sourceSize ? `${(Number(project.sourceSize) / 1_000_000).toFixed(1)} MB` : ""]]} /></div></Fold> : null}
      </div>
    </Studio>
  );
}

export function NeyviaNativeStudioSurface({ callBackend, studioId }) {
  const meta = STUDIO_META[studioId] || STUDIO_META.lumaforge;
  if (meta.id === "lumaforge") return <LumaForge callBackend={callBackend} meta={meta} />;
  if (meta.id === "frameweave") return <Frameweave meta={meta} />;
  if (meta.id === "citecraft") return <Citecraft meta={meta} />;
  if (meta.id === "aegis-range") return <AegisRange meta={meta} />;
  return <CueLedger meta={meta} />;
}

export { STUDIO_META };
