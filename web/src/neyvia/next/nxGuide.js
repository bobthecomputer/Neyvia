// The quick guide: where the reader stopped, and whether this browser has shown it. The guide itself runs
// in a sealed frame and cannot store anything, so it tells the app its page and the app keeps it here.
const KEY = "nx-guide";

const guideAnswers = value => Array.isArray(value) ? value.slice(0, 4).map(n => n === 0 || n === 1 ? n : null) : [];

export function guidePlace() {
  try { const saved = JSON.parse(localStorage.getItem(KEY) || "{}"); return { answers: guideAnswers(saved.answers), page: typeof saved.page === "string" ? saved.page : "", seen: Boolean(saved.seen), done: Boolean(saved.done) }; } catch { return { page: "", seen: false, done: false }; }
}

export function keepGuidePlace(patch) {
  try { localStorage.setItem(KEY, JSON.stringify({ ...guidePlace(), ...patch })); } catch { /* private window: it opens at the start next time */ }
}

/** What the guide's frame may tell the app: turned a page, finished, or left. Anything else is ignored. */
export function guideMessage(event, frame) {
  if (!frame || event.source !== frame) return null;
  const said = event.data?.neyviaGuide;
  if (!["page", "done", "skip", "starters"].includes(said)) return null;
  const page = typeof event.data.page === "string" && /^[\w-]{1,40}$/.test(event.data.page) ? event.data.page : "";
  return { said, page, answers: guideAnswers(event.data.answers) };
}

const PICTURES = "<!--pictures-->", PICTURE = /^<script type="text\/plain" id="p-([\w-]+)">(.*)<\/script>$/;

/** The guide's file as it comes in: its words are a whole page (`onWords`), and each picture follows (`onPicture`). */
export async function readGuide(answer, { onWords, onPicture }) {
  let held = "", words = false;
  const take = last => {
    if (!words) {
      const at = held.indexOf(PICTURES);
      if (at < 0 && !last) return;
      words = true;
      onWords(at < 0 ? held : `${held.slice(0, at)}</body>\n</html>`);
      held = at < 0 ? "" : held.slice(at + PICTURES.length);
    }
    const lines = held.split("\n");
    held = lines.pop();
    for (const line of lines) { const found = PICTURE.exec(line); if (found) onPicture(found[1], found[2]); }
  };
  if (!answer.body?.getReader) { held = await answer.text(); take(true); return; }
  const reader = answer.body.getReader(), decoder = new TextDecoder();
  for (let part = await reader.read(); !part.done; part = await reader.read()) { held += decoder.decode(part.value, { stream: true }); take(false); }
  held += decoder.decode();
  take(true);
}

/** The guide's own file with what the app knows put in front: theme, Less motion, first start, page to open on. */
export function guideDocument(html, { theme, still, first, page, answers }) {
  const told = JSON.stringify({ theme, answers: guideAnswers(answers), still: Boolean(still), first: Boolean(first), page: page || "" }).replace(/</g, "\\u003c");
  return html.replace(/<head[^>]*>/i, head => `${head}<script>window.NEYVIA=${told}</script>`);
}
