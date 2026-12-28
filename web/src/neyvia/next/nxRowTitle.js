// "Neyvia-Dogfood · calm-overview": the part after the last " · " is what tells sibling chats apart, so a narrow row
// shortens the project in front and keeps that part (the full title stays in the tooltip).
export function rowTitleParts(title) {
  const text = String(title || "");
  const at = text.lastIndexOf(" · ");
  if (at <= 0 || at + 3 >= text.length) return null;
  return { head: text.slice(0, at), tail: text.slice(at + 3) };
}
