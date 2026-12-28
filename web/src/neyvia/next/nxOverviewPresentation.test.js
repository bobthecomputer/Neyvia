import test from "node:test";
import assert from "node:assert/strict";
import { chatAsks, openQuestion, overviewActivity, progressSentence, stableIds } from "./nxOverviewPresentation.js";
import { plainLine } from "./nxLineWords.js";
import { choiceTitle, closingQuestions, plainNotice } from "./nxNotificationsModel.js";
import { leftWords } from "./nxActivityModel.js";

const day = n => ({ created_at: `2026-12-${String(n).padStart(2, "0")}T09:00:00Z` });

test("a later, older page of a long list goes under today's chats, not above them", () => {
  const first = { today: day(25), yesterday: day(24) };
  const order = stableIds(first);
  assert.deepEqual(order, ["today", "yesterday"]);
  const all = { ...first, november: { created_at: "2026-11-23T09:00:00Z" }, eighth: day(8) };
  assert.deepEqual(stableIds(all, order), ["today", "yesterday", "eighth", "november"]);
});

test("a chat left out of the saved list comes back in its own place", () => {
  assert.deepEqual(stableIds({ a: day(25), b: day(20), c: day(22) }, ["a", "b"]), ["a", "c", "b"]);
});

test("a chat newer than every row goes on top, and known rows never move", () => {
  assert.deepEqual(stableIds({ a: day(1), b: day(20), c: day(21) }, ["a", "b"]), ["c", "a", "b"]);
  assert.deepEqual(stableIds({ a: day(1), b: day(20) }, ["a", "b"]), ["a", "b"]);
});

test("a working chat shows this turn's words, never the last answer of the turn before", () => {
  const row = { status: "working", updated_at: "2026-12-20T10:05:00Z", workObservedAt: Date.now(), status_since: "2026-12-20T10:00:00Z",
    sidebar: { progress: { text: "Everything is built. I need your OK.", at: "2026-12-20T09:00:00Z" } } };
  assert.equal(overviewActivity(row).progressReported, false);
  assert.equal(overviewActivity({ ...row, sidebar: { progress: { text: "The page is up.", at: "2026-12-20T10:03:00Z" } } }).text, "The page is up.");
  // Ended, the same sentence is what it left; and a Neyvia chat's "since" can be when it last moved.
  assert.match(overviewActivity({ ...row, status: "done" }).text, /Everything is built/);
  assert.match(overviewActivity({ ...row, app: "neyvia", last_user_at: "2026-12-20T08:59:00Z" }).text, /Everything is built/);
});

test("a fresh failure asks for a look until you have had it", () => {
  const now = Date.parse("2026-12-20T10:30:00Z"), row = { status: "failed", updated_at: "2026-12-20T10:00:00Z", unread: true };
  assert.equal(chatAsks({ ...row }, now), "now");
  assert.equal(chatAsks({ ...row, unread: false }, now), "");
});

test("a question a chat ended on is said on its row until somebody writes, and never as a request", () => {
  const event = { id: "4", kind: "run", state: "needs_you", actionable: false, at: "2026-12-20T10:00:01Z", href: "/control?chat=flour",
    title: "Order the flour: needs your decision", body: "Needs you: Should I pay the 240 euros?" };
  const now = Date.parse("2026-12-20T10:30:00Z"), asked = closingQuestions([event]).get("flour");
  const row = { status: "idle", status_since: "2026-12-20T10:00:00Z", asked };
  assert.equal(openQuestion(row, now), "Should I pay the 240 euros?");
  assert.equal(chatAsks(row, now), "");
  assert.equal(openQuestion({ ...row, last_user_at: "2026-12-20T10:20:00Z" }, now), "");
  assert.equal(openQuestion({ ...row, status: "working" }, now), "");
  assert.equal(openQuestion(row, now + 86400000), "");
  assert.equal(closingQuestions([event, { ...event, id: "5", state: "done", at: "2026-12-20T10:25:00Z", body: "Paid." }]).size, 0);
  assert.equal(closingQuestions([{ ...event, actionable: true, requestId: "q-1" }]).size, 0);
  assert.deepEqual([plainNotice(event, "Order the flour").title, plainNotice(event).title, plainNotice(event).body], ["Order the flour", "Order the flour", "Should I pay the 240 euros?"]);
  assert.equal(leftWords({ outcome: "needs_you", question: "Should I pay the 240 euros?", lines: ["The flour order is ready."] }), "Should I pay the 240 euros?");
});

test("a question's notice says which chat asks", () => {
  assert.equal(choiceTitle({ title: "Agent needs your answer" }, "Reprice the $& menu"), "Reprice the $& menu needs your answer");
  assert.equal(choiceTitle({ title: "Computer access requested" }, "Tidy the scans"), "Tidy the scans: Computer access requested");
  assert.equal(choiceTitle({ title: "Tidy the scans: needs your answer" }, "Tidy the scans"), "Tidy the scans: needs your answer");
  assert.equal(choiceTitle({ title: "Agent needs your answer" }, ""), "Agent needs your answer");
});

test("a line under a chat never shows a card's code", () => {
  const middle = 'Work continues meanwhile.", "options": [{"label": "Use this brief", "effect": "Neyvia works from it"}]';
  assert.deepEqual([plainLine(middle), progressSentence(middle)], ["", ""]);
  const start = 'The three days are in the file. {"title": "Brief", "report": "brief", "id": "b1"}';
  assert.deepEqual([plainLine(start), progressSentence(start)], ["The three days are in the file.", "The three days are in the file."]);
  assert.equal(plainLine('"title": "Brief", "report": "brief"'), "");
  assert.equal(plainLine('The sign says "Open", and the menu says "Fresh": both stay.'), 'The sign says "Open", and the menu says "Fresh": both stay.');
});

test("a program's own error is said in plain words, or not at all", () => {
  assert.equal(plainLine("RuntimeError: Provider credential is missing from OPENAI_API_KEY. (exit code 1)."), "The model this chat uses is not connected yet. Connect it, or pick another model.");
  assert.equal(plainLine("KeyError: 'tide'"), "");
});
