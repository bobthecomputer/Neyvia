import { useEffect, useState } from "react";
import { CopyButton } from "./details/nxDetails.jsx";
import { useKatex } from "./nxKatex.js";
import { reducedMotion } from "./nxMorph.js";
import { formulaPieces } from "./nxMessageMarkdown.js";
import { drawTex, isChemistry, needsOwnLine } from "./nxTex.js";
import "./nxMessageParts.css";

/** A box whose content can be wider than the message: the keyboard reaches it only then, and data-more names the sides
 *  that hide something. */
function useSideScroll() {
  const [element, box] = useState(null);
  const [wide, setWide] = useState(false);
  useEffect(() => {
    if (!element || typeof ResizeObserver === "undefined") return undefined;
    const read = () => {
      const hidden = element.scrollWidth - element.clientWidth, at = Math.abs(element.scrollLeft);
      const sides = getComputedStyle(element).direction === "rtl" ? ["right", "left"] : ["left", "right"];
      setWide(hidden > 2);
      element.dataset.more = hidden > 2 ? sides.filter((side, index) => (index ? at < hidden - 2 : at > 2)).join(" ") : "";
      // While a reply is written its columns stand still, so a later row never moves words already read. Where a word
      // does not fit its column that would print one over the next: such a table takes the width its words need.
      if (!element.dataset.tight && element.closest(".nv-flow-layout") && [...element.querySelectorAll("th, td")].some(cell => cell.scrollWidth > cell.clientWidth + 1)) element.dataset.tight = "true";
    };
    element.addEventListener("scroll", read, { passive: true });
    // Reading changes the width of a wide table, so it waits for the next frame instead of looping in this one.
    let frame = 0;
    const watch = new ResizeObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(read); });
    watch.observe(element);
    if (element.firstElementChild) watch.observe(element.firstElementChild);
    return () => { element.removeEventListener("scroll", read); watch.disconnect(); cancelAnimationFrame(frame); };
  }, [element]);
  return [box, wide];
}

export function MessageTable({ node, dir, children, ...rest }) {
  const [box, wide] = useSideScroll();
  return <div ref={box} className="nx-table-box nx-side-scroll" dir={dir} {...(wide ? { role: "region", tabIndex: 0, "aria-label": "Table, scrolls sideways" } : {})}><table {...rest}>{children}</table></div>;
}

/** Code with its Copy button: shown on hover, always on a touch screen. */
export function MessageCode({ text, children, ...rest }) {
  const [box, wide] = useSideScroll();
  return <div className="nx-pre-wrap nx-code-box"><pre {...rest} ref={box} {...(wide ? { role: "region", tabIndex: 0, "aria-label": "Code, scrolls sideways" } : {})}>{children}</pre>
    {text.trim() ? <CopyButton text={text} label="Copy code" className="nx-copy" /> : null}</div>;
}

/** A formula in an answer, drawn; its source while KaTeX loads and when it cannot be drawn. */
export function MessageFormula({ tex, display, children }) {
  const katex = useKatex(true, isChemistry(tex));
  const [box, wide] = useSideScroll();
  const alone = Boolean(display) || needsOwnLine(tex);
  const html = katex ? drawTex(katex, tex, alone) : "";
  if (!html) return <code className={`nx-formula-source${katex ? "" : " is-waiting"}`}>{children}</code>;
  return alone ? <span ref={box} className="nx-formula is-display nx-side-scroll" {...(wide ? { role: "group", tabIndex: 0, "aria-label": "Formula, scrolls sideways" } : {})} dangerouslySetInnerHTML={{ __html: html }} />
    : <span className="nx-formula" dangerouslySetInnerHTML={{ __html: html }} />;
}

/** A sent message stays as it was typed, apart from its formulas (dictation's Math writes them as $…$). */
export function SentWords({ text }) {
  return formulaPieces(text).map((piece, index) => (typeof piece === "string" ? piece : <MessageFormula key={index} tex={piece.tex} display={piece.display}>{piece.source}</MessageFormula>));
}

const slug = text => String(text).trim().toLowerCase().replace(/[^\p{L}\p{N}\s-]/gu, "").replace(/\s+/g, "-");
/** A footnote's number, its way back, or a heading of the same answer: go there. Two answers can use the same names, so
 *  only this one is searched. */
export function jumpInMessage(event, href) {
  event.preventDefault();
  event.stopPropagation();
  const body = event.currentTarget.closest(".neyvia-message-body");
  let id = href.slice(1);
  try { id = decodeURIComponent(id); } catch { /* as written */ }
  const target = body && id && (body.querySelector(`#${CSS.escape(id)}`) || [...body.querySelectorAll("h1, h2, h3, h4, h5, h6")].find(heading => slug(heading.textContent) === id.toLowerCase()));
  if (!target) return;
  target.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
  if (!target.matches("a[href], [tabindex]")) target.tabIndex = -1;
  target.focus({ preventScroll: true });
}
