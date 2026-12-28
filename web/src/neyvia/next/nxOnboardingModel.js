import { checkedProofsEModel } from "./nxProofsEContracts.js";
// First-run setup, pure parts: what interests recommend, how long the tour
// lasts, and what the download and runtime cards say. The catalog comes from
// the backend (config/neyvia_onboarding.json) so the bot side reads the same.

export const STEPS = ["welcome", "unique", "downloads", "connections", "done"];
// Older callers (the model's neyvia.onboarding.open, saved links) still say runtimes, interests or tour.
const LEGACY_STEPS = { runtimes: "connections", interests: "downloads", tour: "unique" };
export const stepFor = id => (STEPS.includes(id) ? id : LEGACY_STEPS[id] || "welcome");

/** What unlocks a feature: the download group it belongs to (config/neyvia_onboarding.json, chapter.unlockedBy). */
export const UNLOCKS = {
  core: { label: "Included in Core", step: "" },
  connections: { label: "Needs a connection", step: "connections" },
  "claude-mod": { label: "Claude Code mod", step: "downloads" },
  "codex-skills": { label: "Codex skills", step: "downloads" },
};
export const uniqueChapters = chapters => (chapters || []).filter(row => row.unique);

/** One plain line for each kind of download, shown wherever its name appears (downloads, the summary, the tour). */
export const PART_WORDS = {
  core: "The Neyvia app and the helpers it needs. Always installed, and it keeps itself current.",
  "claude-mod": "Adds Neyvia's tools, manuals and live status to the Claude Code you already have.",
  "codex-skills": "Gives the Codex you already have Neyvia's skills for PDFs, images and design.",
  optional: "Optional extras for one kind of work. Nothing downloads until you pick it.",
  connections: "Sign in to an agent app such as Claude Code or Codex, or use Neyvia's own agent.",
};

/** How long a tour lasts, in words: "75 s", "3 min 58 s". */
export function tourLength(ms) {
  const seconds = Math.round((Number(ms) || 0) / 1000);
  if (seconds < 90) return `${seconds} s`;
  const rest = seconds % 60;
  return `${Math.floor(seconds / 60)} min${rest ? ` ${rest} s` : ""}`;
}
/** What a tour scene shows, as one text: the scene is written to the store again only when this changes. A run's start time
 *  is worked out on every draw, so it stays out: with it, each write asked for the next draw until the window gave up. */
export const sceneKey = frame => JSON.stringify(frame, (name, value) => (name === "startedAt" ? undefined : value));
export const TOUR_MIN_MS = 60000;
export const TOUR_MAX_MS = 90000;

/** Interests chosen directly win; a tier only fills in when none are picked. */
function raw_interestsFor(catalog, { interests = [], tier = "" } = {}) {
  if (interests.length) return interests;
  return catalog?.tiers?.find(row => row.id === tier)?.interests || [];
}

/** Union of what the chosen interests recommend, in catalog order (same rule as the backend). */
function raw_recommend(catalog, chosen) {
  const set = new Set(chosen);
  const union = key => {
    const out = [];
    for (const row of catalog?.interests || []) {
      if (!set.has(row.id)) continue;
      for (const value of row[key] || []) if (!out.includes(value)) out.push(value);
    }
    return out;
  };
  const wanted = new Set(union("chapters"));
  const chapters = (catalog?.tutorial?.chapters || []).filter(row => !row.interests.length || wanted.has(row.id));
  return { apps: union("apps"), packs: union("packs"), runtimes: union("runtimes"), chapters };
}

/**
 * Lay the chapters on one timeline. A chosen short tour (fit, the default) is stretched or sped up evenly so it
 * lasts 60–90 s; the full replay (fit: false) plays every chapter at its authored length.
 */
function raw_timeline(chapters, { fit = true } = {}) {
  const total = chapters.reduce((sum, row) => sum + row.durationMs, 0);
  if (!total) return { chapters: [], totalMs: 0 };
  const target = fit ? Math.min(TOUR_MAX_MS, Math.max(TOUR_MIN_MS, total)) : total;
  const scale = target / total;
  let start = 0;
  let elapsed = 0;
  const rows = chapters.map((row, index) => {
    // Round cumulative boundaries so thousands of chapters cannot accumulate
    // rounding error and leave a negative final duration.
    elapsed += row.durationMs;
    const end = index === chapters.length - 1 ? Math.round(target) : Math.round(elapsed * scale);
    const durationMs = end - start;
    const placed = { ...row, start, durationMs };
    start += durationMs;
    return placed;
  });
  return { chapters: rows, totalMs: start };
}

/** Which chapter is playing at `ms`, and how far into it (0–1). */
function raw_locate(plan, ms) {
  const clamped = Math.max(0, Math.min(ms, plan.totalMs));
  if (!plan.chapters.length) return { index: 0, chapter: null, progress: 0 };
  const found = plan.chapters.findIndex(row => clamped < row.start + row.durationMs);
  const index = found === -1 ? plan.chapters.length - 1 : found;
  const chapter = plan.chapters[index];
  return { index, chapter, progress: chapter.durationMs > 0 ? Math.max(0, Math.min(1, (clamped - chapter.start) / chapter.durationMs)) : 1 };
}

/** Toggle an id in a list, keeping order. */
export function toggle(list, id) {
  return list.includes(id) ? list.filter(value => value !== id) : [...list, id];
}

export function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(0)} KB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MB`;
  return `${(value / 1024 ** 3).toFixed(2)} GB`;
}

/** The download card's words and numbers. */
function raw_downloadView(status) {
  const state = status?.state || "idle";
  const total = Number(status?.totalBytes) || 0;
  const done = Math.min(total || Infinity, Number(status?.doneBytes) || 0);
  const percent = total ? Math.floor((done / total) * 100) : state === "done" ? 100 : 0;
  const speed = Number(status?.bytesPerSecond) || 0;
  const left = speed && total ? Math.ceil((total - done) / speed) : null;
  const headline = {
    idle: "Getting the essentials",
    starting: "Getting the essentials",
    running: "Getting the essentials",
    verifying: "Getting the essentials",
    paused: "Paused",
    done: "Essentials ready",
    failed: "The download stopped",
  }[state] || "Getting the essentials";
  const detail = state === "done" ? `${formatBytes(total)} · every file checked`
    : state === "failed" ? (status?.error || "Something went wrong.")
      : state === "paused" ? `${formatBytes(done)} of ${formatBytes(total)} · resumes where it left off`
        : total ? `${formatBytes(done)} of ${formatBytes(total)}${left != null && left > 0 ? ` · about ${left < 60 ? `${left} s` : `${Math.ceil(left / 60)} min`} left` : ""}`
          : "Starting…";
  return { state, percent, headline, detail, busy: ["starting", "running", "verifying"].includes(state) };
}

/**
 * The Core download as one truthful line (UI words over downloadView's measured numbers):
 * idle = ready, running = progress with no Start, done = installed.
 */
export function essentialsView(status, { still: quiet = false } = {}) {
  // Nothing published to fetch: Neyvia's own parts are already in the app.
  if (status?.nothingToFetch) status = { ...status, state: "done" };
  const view = downloadView(status);
  const still = quiet && view.busy && view.state !== "verifying"; // checking the files needs no connection
  const failed = view.state === "failed";
  const headline = view.state === "idle" ? "Ready to download"
    : view.busy ? `Downloading… ${view.percent} %`
      : view.state === "done" ? "Installed" : failed ? "The download stopped" : "Paused";
  const detail = view.state === "idle" ? "Press Download when you are ready." : view.busy ? (still ? "No progress for a while. Check this PC's internet connection." : view.detail.replace(/^Starting…$/, "Starting the download"))
    : failed ? downloadTrouble(status?.error) : view.detail;
  return { ...view, headline, detail, still };
}

/** Why a download of Neyvia's own parts ended, without the PC's raw error. */
function downloadTrouble(error) {
  const text = String(error || "");
  if (/urlopen|url error|getaddrinfo|nodename|name or service|timed? ?out|connection|network|unreachable|ssl|certificate|remote end/i.test(text)) return "The download could not be reached. Check this PC's internet connection, then try again.";
  return /checksum|size/i.test(text) ? "A part did not arrive whole. Try again." : "The download could not finish. Try again.";
}

/**
 * One add-on pack row: what it says and which button it offers. `row` is the
 * catalog entry from onboarding_state_command; `status` the matching entry of
 * onboarding_pack_status_command (state unavailable | not-installed | queued |
 * installing | installed | failed).
 */
function raw_packView(row, status) {
  const state = status?.state || (row?.ready === false ? "unavailable" : "not-installed");
  const total = Number(status?.totalBytes) || 0;
  const done = Math.min(total || Infinity, Number(status?.doneBytes) || 0);
  const percent = total ? Math.floor((done / total) * 100) : state === "installed" ? 100 : 0;
  const files = status?.files?.total || 0;
  const missing = status?.missing?.length ? status.missing : row?.missing || [];
  const size = row?.resourceClass === "heavy" ? "Large" : row?.resourceClass === "light" ? "Tiny" : "Small";
  const detail = {
    unavailable: `Not ready yet · ${missing.length || "some"} thing${missing.length === 1 ? "" : "s"} missing`,
    "not-installed": `${size} pack · ${missing.length ? "some parts still to come" : "installs on its own"}`,
    queued: "Starting…",
    installing: total ? `${formatBytes(done)} of ${formatBytes(total)}` : "Installing…",
    installed: `Installed · ${files ? `${files} file${files === 1 ? "" : "s"} checked` : "checked"}${total ? ` · ${formatBytes(total)}` : ""}`,
    failed: status?.error || "The install stopped.",
  }[state] || "";
  return {
    state, percent, detail, missing,
    busy: state === "queued" || state === "installing",
    canInstall: state === "not-installed" || state === "failed",
  };
}

/** Why each pack this version can't install isn't ready, in plain words (its catalog notes are for builders). */
const PACK_WAITING = {
  "pack.documents-office": "Office work uses WordCraft, GridCraft, DeckCraft and PDFCraft. LaTeX, grammar and translation downloads are still being completed.",
  "pack.ocr-local": "Neyvia can't download the OCR models (GLM-OCR, Tesseract, PaddleOCR) for you yet.",
  "pack.android-lab": "Neyvia can't download the Android SDK, emulator and Appium for you yet.",
  "pack.developer-toolchains": "Neyvia can't download Git, Docker, PostgreSQL and a Python data stack for you yet.",
  "pack.models-gpu": "Neyvia can't download a GPU build of PyTorch and the model files for you yet.",
  "pack.media-creative": "Craft apps handle editing and publishing; the remaining external tools are codecs, 3D, game and engineering tools.",
  "pack.mesh-control-plane": "It runs on a Linux or NAS machine, not on this computer.",
};
/** Short names for the one-line summary; the rows keep the full names. */
const PACK_SHORT = {
  "pack.creator-sdk": "Creator SDK", "pack.apple-builder": "iOS studio", "pack.nas-worker": "NAS worker", "pack.nearby-share": "Nearby send",
  "pack.folder-sync": "Folder sync", "pack.encrypted-chat": "Encrypted chat", "pack.password-vault": "Password vault", "pack.p2p-cache": "Peer cache",
  "pack.documents-office": "Documents and office", "pack.ocr-local": "Local OCR", "pack.android-lab": "Android lab", "pack.developer-toolchains": "Developer toolchains",
  "pack.models-gpu": "Local models and GPU", "pack.media-creative": "Media and 3D studio", "pack.mesh-control-plane": "Private mesh",
};
export const packShortName = pack => PACK_SHORT[pack?.id] || String(pack?.name || "").split(/,| and /)[0].trim();

/** Neyvia's own files are always small, whatever the pack is for; only other makers' programs can be a large download. */
const isLarge = row => row?.resourceClass === "heavy" && row.deliveryScope !== "local-components";

/** The one line under a pack's name: ready, installing, installed, or what it is still waiting for. */
export function packWords(row, status) {
  const view = packView(row, status);
  const bytes = Number(status?.totalBytes) || 0;
  const size = isLarge(row) ? "large download" : row?.resourceClass === "light" ? "tiny download" : "small download";
  if (view.state === "unavailable") return `Not in this version yet. ${PACK_WAITING[row?.id] || "Neyvia can't download its tools for you yet."}`;
  if (view.state === "installed") return `Installed${bytes ? ` · ${formatBytes(bytes)}` : ""}${view.missing.length ? " · more of it comes in later updates" : ""}`;
  if (view.state === "not-installed") return bytes ? formatBytes(bytes) : `${size[0].toUpperCase()}${size.slice(1)}`;
  return view.detail;
}

/**
 * The answer to "what's left to install?" for the top of the downloads step: what one button can install now,
 * what is already in, and what this version can't install at all (with names, so nothing reads as "missing").
 */
export function setupSummary({ rows, packs = [], statuses = {}, busy = {} } = {}) {
  if (!rows) return { checking: true, ready: [], installed: 0, unavailable: [], working: false };
  const ready = [];
  const unavailable = [];
  let installed = 0;
  let working = false;
  for (const id of ["claude-mod", "codex-skills", "laya-weights", "dictation"]) {
    const row = rows.find(item => item.id === id);
    if (!row) continue;
    const view = componentView(row, busy[id] || (row.installing ? "install" : ""));
    if (view.busy) working = true;
    if (view.installed) installed += 1;
    else if (view.canToggle && (row.actions || []).includes("install")) ready.push({ kind: "component", id, name: id === "claude-mod" ? "Claude Code mod" : id === "codex-skills" ? "Codex skills" : EXTRA_NAMES[id] || row.title, large: Boolean(EXTRA_NAMES[id]) });
  }
  for (const pack of packs) {
    const view = packView(pack, statuses[pack.id]);
    if (view.busy) working = true;
    if (view.state === "installed") installed += 1;
    else if (view.canInstall) ready.push({ kind: "pack", id: pack.id, name: packShortName(pack), large: isLarge(pack) });
    else if (view.state === "unavailable") unavailable.push(packShortName(pack));
  }
  const extras = rows.filter(row => row.group === "optional" && row.state === "not-installed" && !(row.actions || []).includes("install")).map(row => EXTRA_NAMES[row.id] || row.title);
  return { checking: false, ready, installed, unavailable, extras, working };
}
const EXTRA_NAMES = { "laya-weights": "the LAYA model", dictation: "offline dictation" };

/** Said before one button installs everything: which of it takes long and much room. "" when nothing does. */
export function largeWords(ready) {
  const names = (ready || []).filter(item => item.large).map(item => item.name);
  if (!names.length) return "";
  const list = listWords(names);
  return `${list[0].toUpperCase()}${list.slice(1)} ${names.length > 1 ? "are large downloads" : "is a large download"}.`;
}

/** "a, b and c" */
export function listWords(items) {
  const list = (items || []).filter(Boolean);
  return list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list.at(-1)}`;
}

const TOOL_NAMES = { "latex-suite": "LaTeX", "pytorch-huggingface": "PyTorch and Hugging Face", "scientific-python": "Scientific Python", "docker-engine": "Docker", "android-sdk": "Android SDK", glmocr: "GLM-OCR", paddleocr: "PaddleOCR", ocrmypdf: "OCRmyPDF", "craft-office": "Craft office", languagetool: "LanguageTool", "argos-translate": "Argos Translate", libretranslate: "LibreTranslate", ffmpeg: "FFmpeg", imagemagick: "PhotoCraft", kicad: "KiCad", freecad: "FreeCAD", openscad: "OpenSCAD", postgresql: "PostgreSQL", duckdb: "DuckDB", gimp: "PhotoCraft" };
const toolName = id => TOOL_NAMES[id] || id.charAt(0).toUpperCase() + id.slice(1);

/** The catalog's gap notes in plain words: "tool.pandoc … bundle absent" → "Pandoc isn't packaged yet". */
function raw_plainMissing(text) {
  const tool = /No scoped redistributable runtime payload for tool\.([\w.-]+)/.exec(String(text || ""));
  if (tool) return `${toolName(tool[1])} isn't packaged yet`;
  return String(text || "").replace(/\btool\.([\w-]+)/g, (_, id) => toolName(id));
}

/**
 * A version as people read it: "v0.2.0"; a content hash says nothing to a person, so it is left out; a list of hashes
 * (one per skill) becomes its count, or the bundle's own words ("8 skills").
 */
export function versionWords(value, bundled = "") {
  const text = String(value || "").trim();
  if (!text) return "";
  const hash = part => /^[0-9a-f]{8,64}$/i.test(part);
  const parts = text.split(/,\s*/).filter(Boolean);
  if (parts.length > 1) {
    const words = String(bundled || "").trim();
    return words && !/,/.test(words) && !hash(words) ? words : parts.every(hash) ? `${parts.length} parts` : text;
  }
  if (hash(text)) return "";
  return /^v?\d/.test(text) ? `v${text.replace(/^v/, "")}` : text;
}

/**
 * One download row (a component from components_status_command, config/components.json): the words under
 * its title and what the switch does. State: not-installed | current | update-available | broken |
 * unavailable | check-only | unknown.
 */
export function componentView(row, busy = "") {
  const state = row?.state || "unknown";
  const installed = state === "current" || state === "update-available";
  const version = versionWords(row?.installedVersion, row?.bundledVersion);
  const latest = versionWords(row?.bundledVersion);
  const detail = busy ? (busy === "remove" ? "Removing…" : busy === "update" ? "Updating…" : "Installing…")
    : state === "current" ? `Installed${version ? ` · ${version}` : ""}${row?.autoUpdate ? " · stays current on its own" : ""}`
      : state === "update-available" ? `Update ready${version && latest ? (version === latest ? " · this build changed its files" : ` · ${version} to ${latest}`) : ""}`
        : state === "broken" ? (row?.detail || "Something is missing. Repair puts it back.")
          : state === "unavailable" ? (row?.detail || "Not available on this PC.")
            : state === "check-only" ? `${version || latest || "Present"} · updated with Neyvia`
              : state === "not-installed" ? "Off. Nothing has been changed on this PC."
                : "Checking this PC…";
  return {
    state, installed, detail, busy: Boolean(busy),
    on: installed || busy === "install", // the switch shows the wish while an install runs
    canToggle: !busy && state !== "unavailable" && state !== "unknown" && (row?.actions || []).some(name => name === "install" || name === "remove"),
    canUpdate: !busy && state === "update-available" && (row?.actions || []).includes("update"),
    canRepair: !busy && state === "broken" && (row?.actions || []).includes("install"),
    tone: state === "broken" ? "bad" : state === "update-available" ? "warn" : state === "current" ? "good" : "idle",
  };
}

/** Components by group, in the order the downloads step shows them. */
export function componentGroups(rows) {
  const list = rows || [];
  return {
    core: list.filter(row => row.group === "core"),
    claudeMod: list.find(row => row.group === "claude-mod" || row.id === "claude-mod") || null,
    codexSkills: list.find(row => row.group === "codex-skills" || row.id === "codex-skills") || null,
    optional: list.filter(row => row.group === "optional"),
  };
}

/** True while any pack is still copying, so the screen keeps asking. */
export function packsBusy(statuses) {
  return Object.values(statuses || {}).some(row => row?.state === "queued" || row?.state === "installing");
}

/** "You're set to start" when something was found, "Begin with…" when not. */
function raw_runtimeHeadline(result) {
  const found = (result?.runtimes || []).filter(row => row.found);
  if (!result) return { title: "Looking at this PC…", sub: "" };
  if (found.length) {
    const names = found.map(row => row.label);
    return { title: "You're set to start", sub: `Found ${names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`} on this PC.` };
  }
  return { title: "Begin with…", sub: "No agent app was found on this PC yet. Pick one to set up, or start with Neyvia Native." };
}

// Public observers check the executable manual claims on every invocation.
export function interestsFor(...args) { return checkedProofsEModel("onboarding.interestsFor", args, raw_interestsFor(...args)); }
export function recommend(...args) { return checkedProofsEModel("onboarding.recommend", args, raw_recommend(...args)); }
export function timeline(...args) { return checkedProofsEModel("onboarding.timeline", args, raw_timeline(...args)); }
export function locate(...args) { return checkedProofsEModel("onboarding.locate", args, raw_locate(...args)); }
export function downloadView(...args) { return checkedProofsEModel("onboarding.downloadView", args, raw_downloadView(...args)); }
export function packView(...args) { return checkedProofsEModel("onboarding.packView", args, raw_packView(...args)); }
export function plainMissing(...args) { return checkedProofsEModel("onboarding.plainMissing", args, raw_plainMissing(...args)); }
export function runtimeHeadline(...args) { return checkedProofsEModel("onboarding.runtimeHeadline", args, raw_runtimeHeadline(...args)); }

/** Talking instead of typing, on this computer: what setup recommends today. `row` is the offline speech add-on's status,
 * `system` the computer's ("mac", "windows", other). Only what can really be had is recommended. */
export function speechHere(row, system) {
  if (row && (row.state === "current" || row.state === "update-available")) return { state: "installed", line: "Offline speech is installed (recommended). Nothing you say leaves this computer." };
  if (row?.actions?.includes("install")) return { state: "download", line: "Recommended: offline speech. Nothing you say leaves this computer." };
  const own = system === "mac" ? "your Mac's Dictation" : system === "windows" ? "Windows voice typing (Windows + H)" : "your computer's own dictation";
  return { state: "own", line: `Recommended for now: ${own}. Neyvia's offline speech can't be downloaded for this computer yet.` };
}
