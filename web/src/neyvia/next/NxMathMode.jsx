import { useEffect, useSyncExternalStore } from "react";
import { Sigma } from "lucide-react";

import "./nxMathMode.css";
import { getEngineStatus, useEngineStatus } from "./nxDictationEngine.js";
import { saveDictationSettings } from "./nxDictation.js";
import { useKatex } from "./nxKatex.js";
import { CloseButton, Icon, Segmented } from "./nxPrimitives.jsx";

// Math mode for prompt dictation (plan 46). Off: plain words, as before. On: speech becomes formulas. "Formula" treats
// the whole utterance as one formula; "Text with formulas" keeps prose as words and writes the math parts as $...$.
// The backend converts (grant_agent.spoken_math); this file holds the shared on/off choice, the toggle beside the mic
// and the preview strip under the box, which renders the LaTeX with KaTeX (loaded only when Math is first used).

const KEY = "neyvia.dictation.mathMode";
const MODES = new Set(["note", "math", "auto"]);
export const MATH_TIP = "Math: speech becomes formulas, e.g. 'x squared over two' → x²/2";

let mode = (() => { try { const saved = localStorage.getItem(KEY); return MODES.has(saved) ? saved : "note"; } catch { return "note"; } })();
let lastOn = mode === "auto" ? "auto" : "math";
let fromService = false;
const listeners = new Set();
const emit = () => listeners.forEach(listener => listener());
const subscribe = listener => { listeners.add(listener); return () => listeners.delete(listener); };
export const getMathMode = () => mode;

/** Change the mode for every composer. save=false: only this page (the service already knows, e.g. it reported it). */
export function setMathMode(next, { save = true } = {}) {
  if (!MODES.has(next) || next === mode) return;
  mode = next;
  if (next !== "note") lastOn = next;
  try { localStorage.setItem(KEY, next); } catch { /* the service copy is the one that lasts */ }
  emit();
  if (save) void saveDictationSettings({ mathMode: next }).catch(() => { /* kept on this page; saved next time */ });
}

/** The mode, following the PC service's saved choice the first time a status arrives. */
export function useMathMode() {
  const engine = useEngineStatus();
  useEffect(() => {
    const saved = (engine || getEngineStatus())?.mathMode;
    if (!fromService && MODES.has(saved)) { fromService = true; setMathMode(saved, { save: false }); }
  }, [engine]);
  return useSyncExternalStore(subscribe, getMathMode, getMathMode);
}

/** The toggle beside the mic. Says what it does on hover and to screen readers; pressed while Math is on. */
export function MathToggle({ disabled = false }) {
  const current = useMathMode();
  const on = current !== "note";
  return (
    <button type="button" className={`nx-math-toggle${on ? " is-on" : ""}`} aria-pressed={on} disabled={disabled}
      title={on ? `${MATH_TIP}. Click for plain words.` : MATH_TIP} aria-label={on ? "Math on: speech becomes formulas. Click for plain words" : "Math: turn speech into formulas"}
      onClick={() => setMathMode(on ? "note" : lastOn)}>
      <Icon as={Sigma} size={15} /><span>Math</span>
    </button>
  );
}

function Formula({ latex, display, katex }) {
  if (!katex) return <code className="nx-math-src">{latex}</code>;
  let html = "";
  try { html = katex.renderToString(latex, { displayMode: true, throwOnError: false, output: "htmlAndMathml", strict: "ignore" }); }
  catch { return <code className="nx-math-src">{latex}</code>; }
  // Display style for reading (fractions full size); an inline formula stays left-aligned beside its words.
  // KaTeX escapes the source; trust stays off, so no commands that run or link.
  return <span className={`nx-math-formula${display ? " is-display" : ""}`} dangerouslySetInnerHTML={{ __html: html }} />;
}

/** The pieces to show: math as formulas, prose and anything not converted as plain words. */
function rows(math) {
  if (!math) return [];
  const out = [];
  for (const piece of math.pieces || [{ ...math, words: "" }]) {
    if (piece.mode === "auto" || math.mode === "auto" && !piece.mode) {
      for (const segment of piece.segments || []) out.push(segment.kind === "math" && segment.latex ? { latex: segment.latex } : { words: segment.words });
    } else if (piece.latex) out.push({ latex: piece.latex, display: piece.display });
    else out.push({ words: piece.text || piece.words || (piece.segments || []).map(segment => segment.words).join(" "), unconverted: true });
  }
  return out.filter(row => row.latex || String(row.words || "").trim());
}

/**
 * Under the box while Math is on: what the formula looks like as Paul speaks (nothing is inserted until he stops),
 * then what went in. Words the converter could not place are shown plainly and kept in the text.
 */
export function MathPreview({ dictation }) {
  const current = useMathMode();
  const on = current !== "note";
  const talking = ["starting", "listening", "finishing"].includes(dictation.state.status);
  const math = talking ? dictation.liveMath : dictation.lastMath;
  const shown = rows(math);
  const katex = useKatex(on || Boolean(dictation.lastMath));
  if (!on && !dictation.lastMath) return null;
  // A held formula: the best reading is already in the text. The others are shown, never asked about; saying
  // "the other one" swaps (useTextareaDictation). Only the first held formula of a dictation takes part.
  const choice = !talking && "mathPicked" in dictation ? (math?.choices || []).find(item => (item.options || []).length) : null;
  const readings = choice ? [{ inline: choice.inserted, latex: choice.latex || "", markdown: choice.inserted }, ...choice.options] : [];
  const inText = choice ? dictation.mathPicked || choice.inserted : "";
  const at = Math.max(0, readings.findIndex(reading => reading.inline === inText));
  const others = readings.length > 1 ? [...readings.slice(at + 1), ...readings.slice(0, at)] : [];  // next swap first
  const unparsed = (math?.unparsed || []).filter(Boolean);
  const stub = math?.converter === "stub";
  return (
    <div className="nx-math-preview" role="status" aria-live="polite" data-math-state={shown.length ? "formula" : "empty"}>
      <div className="nx-math-head">
        <Icon as={Sigma} size={13} />
        <span className="nx-math-title">{talking ? "Math, as you speak" : math ? "Math inserted" : "Math is on"}</span>
        {on ? (
          <Segmented size="sm" label="What Math writes" value={current} onChange={value => setMathMode(value)}
            options={[{ value: "math", label: "Formula", title: "The whole dictation is one formula" },
              { value: "auto", label: "Text with formulas", title: "Words stay words; the math parts become formulas" }]} />
        ) : null}
        <CloseButton size="xs" label={on ? "Turn off Math (plain words)" : "Hide"} onClick={() => { if (on) setMathMode("note"); dictation.clearMath?.(); }} />
      </div>
      {shown.length ? (
        <div className="nx-math-body">
          {shown.map((row, index) => row.latex
            ? <Formula key={index} latex={row.latex} display={row.display} katex={katex} />
            : <span key={index} className={`nx-math-words${row.unconverted ? " is-unconverted" : ""}`}>{row.words}</span>)}
        </div>
      ) : (
        <p className="nx-math-hint">Say a formula, e.g. “x squared over two”. Say “text mode” for plain words.</p>
      )}
      {stub && shown.length ? <p className="nx-math-note">The formula converter isn't installed yet, so the words went in as words.</p>
        : math?.hold && !talking ? <p className="nx-math-note is-check" data-math-hold="true">Check this one: it may be wrong{(math.holdReasons || []).length ? ` (${math.holdReasons[0]})` : ""}.</p>
        : unparsed.length ? <p className="nx-math-note">Kept as words: <span className="nx-math-unparsed">{unparsed.join(" ")}</span></p> : null}
      {others.length ? (
        <div className="nx-math-choices" data-math-readings={readings.length}>
          <span className="nx-math-choices-label">{dictation.mathPicked ? "Swapped. Say “the other one” again for" : "Say “the other one” for"}</span>
          <span className="nx-math-choice">{others[0].latex ? <Formula latex={others[0].latex} katex={katex} /> : <span className="nx-math-words">{others[0].markdown}</span>}</span>
          {others.length > 1 ? <span className="nx-math-choices-label">(then {others.length - 1} more)</span> : null}
        </div>
      ) : null}
    </div>
  );
}
