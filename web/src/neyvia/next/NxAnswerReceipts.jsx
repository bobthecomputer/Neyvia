import { NxAnsweredRequest } from "./NxAnsweredRequest.jsx";
import { answerKey, answerReceipts } from "./nxAnswerReceiptsModel.js";

// Each answer sits after the part of the chat it was given in, so old choices never collect under the newest steps.
// starts: the time each thread block began; the last block's answers render at the live end of the chat.
const ms = value => typeof value === "number" ? (value < 1e12 ? value * 1000 : value) : Date.parse(value || "") || 0;

export function placeReceipts(sessionId, server, items, blockStarts) {
  const starts = blockStarts.length ? blockStarts.map(ms) : [0];
  const placed = starts.map(() => []);
  const receipts = answerReceipts(sessionId, server, items);
  for (const row of receipts) {
    const at = ms(row.at);
    let index = starts.length - 1;
    while (index > 0 && starts[index] && at < starts[index]) index -= 1;
    if (index >= 0) placed[index].push(row);
  }
  return { placed, latest: receipts.length ? answerKey(receipts.at(-1)) : null };
}

export function NxAnswerReceipts({ rows, latest }) {
  if (!rows?.length) return null;
  return <div aria-label="Answers you sent">{rows.map(row => <NxAnsweredRequest key={answerKey(row)} item={row} changeable={answerKey(row) === latest} />)}</div>;
}
