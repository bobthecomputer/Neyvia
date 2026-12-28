// Agents cite a memory by id and revision ("`mem_…`, r1") so Neyvia can tell which memories a turn used
// (memory_intelligence.finish_turn reads the stored reply). The person sees which memory it was in the
// "From your memory" row; in the reply the raw id is noise, so it is left out of what is drawn. The stored
// text and Copy response keep it.
const ID = "`?\\bmem_[a-f0-9]{32}\\b`?(?:,?\\s*(?:r|rev(?:ision)?\\s*)\\d+\\b)?";
// A lead-in that only points at the id ("per `mem_…` r1: Gran only reads French") goes with it.
const LEAD = "(?:per|see|from|via|according to|cf\\.?)\\s+(?:memory\\s+)?";
const BRACKETED = new RegExp(`\\s*\\(\\s*(?:${LEAD}|memory\\s+)?${ID}\\s*\\)`, "gi");
const LED = new RegExp(`\\b${LEAD}${ID}\\s*[:,]\\s*`, "gi");
const CITATION = new RegExp(`\\s*(?:[\\u2014\\u2013-]|,|;)?\\s*${ID}`, "gi");

export function hideMemoryIds(text) {
  const value = String(text || "");
  if (!value.includes("mem_")) return value;
  return value.replace(BRACKETED, "").replace(LED, "").replace(CITATION, "");
}
