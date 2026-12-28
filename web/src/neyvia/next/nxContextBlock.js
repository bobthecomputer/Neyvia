// What a chat that floats over an app sends along with the person's words: a few lines about what is open there
// (nxBubbleChat contextBlock). The words go first, so the chat is named after them; the chat shows the lines folded.
const HEAD = /^\[Neyvia context · ([^\]\n]*)\]$/;

export const withContext = (words, block) => (block ? `${words}\n\n${block}` : words);

/** { words, title, lines } of a sent message; also for older chats, where the lines came first. */
export function splitContext(text) {
  const all = String(text || ""), none = { words: all, title: "", lines: [] };
  if (!all.includes("[Neyvia context · ")) return none;
  const rows = all.split("\n");
  const at = rows.findLastIndex((row, index) => HEAD.test(row) && (index === 0 || !rows[index - 1].trim()));
  if (at < 0) return none;
  let end = at + 1;
  // Behind the words the lines run on to the files the PC adds; in front they end at the first blank line.
  while (end < rows.length && (at > 0 ? !rows[end].startsWith("Attached file: ") : rows[end].trim())) end += 1;
  const words = [...rows.slice(0, at), ...rows.slice(end)].join("\n").trim();
  return words ? { words, title: HEAD.exec(rows[at])[1], lines: rows.slice(at + 1, end).filter(row => row.trim()) } : none;
}
