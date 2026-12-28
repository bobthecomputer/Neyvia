// Plain-words presentation of source apps and mods (the Apps and mods screen).
// Pure functions over what SourceMarketplace returns; nothing here calls the backend.
import { shortPath } from "./next/nxMachine.js";

const own = (name, what, does) => ({ line: `${what}. Needs ${name}.`, summary: `${does} You need ${name} itself on this PC.` });
// What a person gets from each mod that comes with Neyvia. The mods' own files say it for agents (their purpose is part of
// the module map), so the words for people are here: `line` in the list, `summary` on its own page.
const BUILT_IN = {
  cadcraft: own("CadCraft", "2D drawings", "Lets your agents make 2D technical drawings in CadCraft."),
  craft: { name: "All Craft apps", line: "Finds the Craft apps you have.", summary: "Finds the Craft apps you have, such as PhotoCraft and FilmCraft, so your agents can use them. The apps themselves are not part of Neyvia." },
  deckcraft: own("DeckCraft", "Slides", "Lets your agents make and edit slides in DeckCraft."),
  designcraft: own("DesignCraft", "Posters and books", "Lets your agents lay out posters, flyers and books in DesignCraft."),
  effectcraft: own("EffectCraft", "Titles and video effects", "Lets your agents make moving titles and video effects in EffectCraft."),
  figcraft: own("FigCraft", "App and web screens", "Lets your agents design screens for apps and websites in FigCraft."),
  filmcraft: own("FilmCraft", "Films", "Lets your agents cut and export films in FilmCraft."),
  gridcraft: own("GridCraft", "Spreadsheets", "Lets your agents make spreadsheets with formulas and charts in GridCraft."),
  "hello-module": { name: "Example mod", line: "For people who write mods.", summary: "A small example for people who write their own mods. It lets your agent say hello." },
  hyperframes: own("HyperFrames", "Web pages to video", "Lets your agents turn a web page into a video with HyperFrames."),
  "laya-video": { line: "A first cut of a video, checked.", summary: "Lets LAYA make a first cut of a video, check it and fix what it finds." },
  lightcraft: own("LightCraft", "Photo developing", "Lets your agents develop photos in LightCraft."),
  pdfcraft: own("PdfCraft", "PDF editing", "Lets your agents join, turn, fill in and tidy PDFs in PdfCraft."),
  photocraft: own("PhotoCraft", "Picture editing", "Lets your agents edit pictures in PhotoCraft."),
  soundcraft: own("SoundCraft", "Sound editing", "Lets your agents edit sound in SoundCraft."),
  vectorcraft: own("VectorCraft", "Logos and icons", "Lets your agents draw logos and icons in VectorCraft."),
  wordcraft: own("WordCraft", "Documents", "Lets your agents write and edit documents in WordCraft."),
};

/** An app or mod with the words a person reads. Only what comes with Neyvia: somebody else's mod keeps its own. */
export const plainItem = item => (item.origin === "bundled" && Object.hasOwn(BUILT_IN, item.id) ? { ...item, ...BUILT_IN[item.id] } : item);

/** What the page lists: everything on this PC, and of the rest only what can be added here. */
export const listedItems = (items = [], available = []) => [...items, ...available.filter(item => item.state !== "unavailable")].map(plainItem);

/** An app is code that runs as you: said for every app, before it is installed and before it is switched on. */
export const APP_RIGHTS = "An app runs inside Neyvia with your own rights. It can read your chats and files and change your settings, including what agents may do without asking. Only switch on an app you trust.";

/** Short version id, as Git shows commits. */
export const shortVersion = version => String(version || "").slice(0, 7);

/** The one state a card shows: blocked beats update beats on beats off. On and Off are the words the switch uses too. */
export function storeState(item, updates = {}) {
  if (item.state === "removed") return { id: "removed", label: "Removed", tone: "idle" };
  if (item.state === "integrity-blocked") return { id: "blocked", label: "Files changed, reinstall", tone: "red" };
  if (item.state === "incompatible") return { id: "blocked", label: "Can't run here", tone: "idle" };
  if (item.unavailableReason && !["available", "unavailable"].includes(item.state)) return { id: "blocked", label: "Can't run here", tone: "idle" };
  if (item.state === "unavailable" || item.unavailableReason) return { id: "blocked", label: "Can't install here", tone: "idle" };
  if (item.state === "available") return { id: "available", label: "Install", tone: "idle" };
  if (updates[item.id]?.available) return { id: "update", label: "Update available", tone: "gold" };
  return { id: "installed", label: "Installed", tone: "green" };
}

/** Trust, signature, staging and runtime are independent host checks. Missing is never verified. */
export function packageEvidence(item) {
  return [
    { label: "Publisher trust", value: item.publisherTrust?.detail || item.publisherTrust?.state || "Not reported" },
    { label: "Signature", value: item.signatureReceipt?.detail || item.signatureReceipt?.state || "Not reported" },
    { label: "Staged activation", value: item.staging?.detail || item.staging?.state || "Not reported" },
    { label: "Runtime", value: item.activationBlockedBy?.length ? item.activationBlockedBy.join(", ") : item.state === "active" ? "Active" : "Not active" },
  ];
}

export const sourceLabel = item => (item.origin === "signed" ? "Signed package" : item.origin === "bundled" ? "Built into Neyvia" : item.sourceKind === "github" ? "GitHub"
  : item.origin === "example" ? "Example in Neyvia" : "Local folder");


/** "C:\Users\user\Projects\app" -> "…\Projects\app"; GitHub URLs -> "owner/repo". */
export function shortSource(source) {
  const text = String(source || "");
  const github = text.match(/^https:\/\/github\.com\/([^/]+\/[^/]+?)(?:\.git)?\/?$/);
  if (github) return github[1];
  return shortPath(text);
}

/** Which part of Neyvia an item belongs to: what it says itself, else what its words say. */
export function storeSuite(item) {
  const declared = item.suite || item.manifest?.suite || item.category;
  if (declared) return declared;
  const words = `${item.id} ${item.name} ${item.summary}`;
  if (/game|godot|unity|roblox|sprite|tilemap|playtest/i.test(words)) return "game-dev";
  if (/photo|image|video|film|motion|animat|3d|cadcraft|effectcraft|hyperframe|vector|design|illustrat/i.test(words)) return "studio";
  if (/research|evolv|security|experiment|lab|laya/i.test(words)) return "lab";
  return "documents";
}

/** What the search box shows; a filter narrows it by kind, state or part. */
export function filterItems(items, { filter = "all", query = "", updates = {} } = {}) {
  const needle = query.trim().toLowerCase();
  return items.filter(item => {
    if (filter === "app" && item.kind !== "app") return false;
    if (filter === "mod" && item.kind !== "mod") return false;
    if (filter === "installed" && ["available", "unavailable", "removed"].includes(item.state)) return false;
    if (filter === "updates" && (item.state === "removed" || !updates[item.id]?.available)) return false;
    if (["studio", "game-dev", "lab"].includes(filter)) {
      const suite = storeSuite(item);
      if (suite !== filter) return false;
    }
    if (!needle) return true;
    return [item.name, item.id, item.summary, item.kind].join(" ").toLowerCase().includes(needle);
  });
}

const PLAIN_ERRORS = [
  [/Source folder is missing/i, () => "That folder isn't on this PC. Check the path and try again."],
  [/exactly one neyvia\.app\.json or neyvia\.module\.json/i, () => "There is no Neyvia app or mod there. Choose the folder or repository that holds one."],
  [/executable \.cl manual and contracts/i, () => "It has no manual (.cl) or contracts file, so it can't be reviewed. Add them and try again."],
  [/observer goals and public actions/i, () => "Its manual doesn't say what it does or how to check it. Add goals (G) and actions (A)."],
  [/unique lowercase instance\/id/i, () => "Its manifest needs a lowercase id, like my-app."],
  [/static web entry point/i, () => "The app has no www/index.html to open."],
  [/Use a GitHub HTTPS git URL/i, () => "Use the address of a GitHub repository, and a branch or tag if you want one."],
  [/HTTP Error 404|Not Found|GitHub could not find .+ \(HTTP \d+\)/i, () => "GitHub couldn't find that repository, branch or tag."],
  [/HTTP Error 40[13]/i, () => "GitHub refused access. Sign in to GitHub in Neyvia, then try again."],
  [/urlopen error|getaddrinfo|Name or service not known|nodename nor servname/i, () => "GitHub did not answer. Check the internet connection on this PC, then try again."],
  [/Active dependency: (.+)/i, (match, intent) => intent === "enable"
    ? `Turn on ${match[1]} first; this one needs it.`
    : `${match[1]} needs this one. Turn ${match[1]} off first.`],
  [/Needed by: (.+)/i, match => `${match[1]} needs this one. Remove ${match[1]} first.`],
  [/Installed source changed/i, () => "Its installed files changed on disk. Update it to take a fresh copy, then turn it on."],
  [/Live Neyvia source is outside/i, () => "Neyvia's own working folder can't be installed from. Use a copy, or a GitHub address."],
  [/exceeds 200 MB|200 MB download limit/i, () => "That source is bigger than 200 MB."],
  [/signed package/i, () => "A signed package with the same id is already installed."],
  [/symbolic links? or junctions?|symbolic link/i, () => "The source contains links to other folders. Copy the real files in and try again."],
  [/Source changed during snapshot/i, () => "The folder changed while it was being copied. Try again."],
  [/change an app into a mod|mod into an app/i, () => "An installed item with that id is a different kind. Remove it first."],
  [/Update changed item identity/i, () => "The source now has a different id. Install it as a new item instead."],
  [/Update requires active dependencies/i, () => "Turn on the things it needs, then update."],
  [/is not installed/i, () => "It isn't installed any more. The list has been refreshed."],
  [/Failed to fetch|NetworkError|Load failed/i, () => "Neyvia did not answer. Try again in a moment."],
];

/** What a screen shows for a failure: the plain words, with the original kept for Details. */
export function shownError(failure, intent = "") {
  const { text, raw } = plainError(failure, intent);
  return raw && raw !== text ? { message: text, detail: raw } : text;
}

/** Errors in plain words; the original stays available for Copy details. */
export function plainError(failure, intent = "") {
  const raw = String(failure?.message || failure || "").replace(/^(Error|ValueError):\s*/i, "").trim();
  if (/expected sha256/i.test(raw)) return { text: "The files don't match the expected hash. Nothing was changed.", raw };
  for (const [pattern, say] of PLAIN_ERRORS) {
    const match = raw.match(pattern);
    if (match) return { text: say(match, intent), raw };
  }
  return { text: raw || "That didn't work. Try again.", raw };
}
