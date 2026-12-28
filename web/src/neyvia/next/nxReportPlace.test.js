import test from "node:test";
import assert from "node:assert/strict";
import { placeReports } from "./nxReportPlace.js";

const at = seconds => new Date(Date.UTC(2026, 11, 25, 9, 0, seconds)).toISOString();
const user = (id, seq, seconds, more = {}) => ({ id, seq, kind: "user", at: at(seconds), ...more });
const said = (id, seq, seconds) => ({ id, seq, kind: "assistant", at: at(seconds), data: { text: id } });
const card = (id, seq, seconds) => ({ id, seq, kind: "assistant", at: at(seconds), data: { intentReport: true } });
const ids = items => items.map(item => item.id).join(" ");

test("a card stands under its message, though it is numbered lower and written first", () => {
  const items = [card("card", 2, 9.6), user("old", 100, -4000), said("answer", 101, -3990), user("ask", 199, 10), said("reply", 200, 12)];
  const placed = placeReports(items);
  assert.equal(ids(placed), "old answer ask card reply");
  assert.equal(placed[3].seq, 199);
  assert.equal(ids(placeReports(placed)), ids(placed));
});

test("the message shown while sending keeps its card, and so does the saved one that replaces it", () => {
  assert.equal(ids(placeReports([card("card", 5, 1), user("optimistic", 5, 0, { optimistic: true })])), "optimistic card");
  assert.equal(ids(placeReports([card("card", 5, 1), user("saved", 5, 1.4)])), "saved card");
});

test("a card made during the work stays after the steps before it, and never moves to the next message", () => {
  const items = [user("ask", 10, 0), said("step", 11, 20), said("later", 12, 60), user("next", 13, 70), card("card", 3, 30)];
  assert.equal(ids(placeReports(items)), "ask step card later next");
});

test("a card whose message is not loaded keeps its number's place, and a chat without cards is left as it is", () => {
  const items = [card("card", 2, -9000), user("ask", 199, 10)];
  assert.equal(ids(placeReports(items)), "card ask");
  const plain = [user("ask", 1, 0)];
  assert.equal(placeReports(plain), plain);
});
