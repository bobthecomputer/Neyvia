import { MARKS } from "./nxReports.js";
import "./nxMarkedLines.css";

// A reply that carried a card (a ```neyvia-ui fence of JSON) arrived here split into report lines: the person saw
// `{"title": "Brief", "report": "brief", …` and `", "options": [{"label": …` tagged Claimed. Fence markers and JSON
// pieces are machine text; a run of them becomes one plain line naming the card, and nothing else of it is shown.
const FENCE = /^\s*```/;
const JSON_PIECE = /^\s*(?:[{}[\]]|",|"\w+"\s*:)/;

function cardName(text) {
  const title = /"title"\s*:\s*"([^"]{1,80})"/.exec(text)?.[1];
  return title ? `Showed a card: ${title}` : "";
}

export function readableLines(lines) {
  const out = [];
  let machine = null; // the run of machine lines being folded: { mark, name }
  const flush = () => { if (machine?.name) out.push({ text: machine.name, mark: machine.mark }); machine = null; };
  for (const line of lines || []) {
    const text = String(line?.text ?? "");
    // A piece can also start mid-string ('Work continues meanwhile.", "options": [{"label": …'): two or more JSON keys in
    // one line mark it as machine text too.
    if (FENCE.test(text) || JSON_PIECE.test(text) || (text.match(/"\w+"\s*:/g) || []).length >= 2) {
      machine ||= { mark: line.mark, name: "" };
      machine.name ||= cardName(text);
      continue;
    }
    flush();
    if (text.trim()) out.push(line);
  }
  flush();
  return out;
}

/** A turn's plain lines, each with one mark: checked (a real check ran), claimed (the agent says so) or felt. */
export function MarkedLines({ lines, className = "" }) {
  const shown = readableLines(lines);
  if (!shown.length) return null;
  return <ul className={`nx-marks ${className}`} aria-label="What the agent reported, with how sure it is">
    {shown.map((line, index) => { const mark = MARKS[line.mark] || MARKS.claimed; return <li key={index} className={`is-${line.mark || "claimed"}`}>
      <span className="nx-mark" title={mark.title} aria-hidden="true">{mark.glyph}</span><span>{line.text}</span>
      <span className="nx-mark-word" title={mark.title}>{mark.label}</span></li>; })}
  </ul>;
}
