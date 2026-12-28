import { useEffect, useState } from "react";

// KaTeX draws formulas: in answers and in dictation's Math. It loads the first time a formula is on screen, so a chat
// without one never pays for it. Chemistry (\ce) is a part of its own, for the few chats that write it.
// Its fonts come first: Safari keeps the widths it measured before a font arrived in a message that is off the screen,
// and the letters then print over each other. A slow line does not hold the formulas back for longer than this.
const FONT_WAIT = 2500;
const fonts = () => Promise.race([
  Promise.allSettled([...(globalThis.document?.fonts || [])].filter(face => /KaTeX/.test(face.family)).map(face => face.load())),
  new Promise(resolve => setTimeout(resolve, FONT_WAIT)),
]);
let load = null, loaded = null, loadChemistry = null, chemistryLoaded = false;
function loadKatex(chemistry) {
  load ||= Promise.all([import("katex"), import("katex/dist/katex.min.css")])
    .then(async ([module]) => { await fonts(); return (loaded = module.default || module); });
  load.catch(() => { load = null; });   // offline just now: the next formula asks again
  if (!chemistry) return load;
  loadChemistry ||= load.then(() => import("katex/contrib/mhchem")).then(() => { chemistryLoaded = true; return loaded; });
  loadChemistry.catch(() => { loadChemistry = null; });
  return loadChemistry;
}
const ready = chemistry => (chemistry && !chemistryLoaded ? null : loaded);

export function useKatex(wanted = true, chemistry = false) {
  const [, redraw] = useState(0);
  const katex = ready(chemistry);
  useEffect(() => {
    if (!wanted || ready(chemistry)) return undefined;
    let live = true;
    loadKatex(chemistry).then(() => { if (live) redraw(count => count + 1); }, () => {});
    return () => { live = false; };
  }, [wanted, chemistry]);
  return katex;
}
