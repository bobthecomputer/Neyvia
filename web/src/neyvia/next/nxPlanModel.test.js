import assert from "node:assert/strict";
import test from "node:test";

import { applyPlanOp, planFromPage, planOf, planProgress, showChecklist } from "./nxPlanModel.js";
import { limitTone, resetsIn } from "./nxDashboardModel.js";

const tool = (seq, plan) => ({ id: `t${seq}`, seq, kind: "tool", at: `t${seq}`, data: { plan } });
const add = (text, id = null) => ({ op: "add", item: { id, text, status: "pending" }, source: "claude-tasks" });
const update = (id, status) => ({ op: "update", id, status, source: "claude-tasks" });

test("live task calls fold onto the plan the read returned, once each", () => {
  const page = { items: [tool(1, add("Read", "1")), tool(2, add("Build", "2"))], plan: { items: [{ id: "1", text: "Read", status: "pending" }, { id: "2", text: "Build", status: "pending" }], source: "claude-tasks", throughSeq: 2 } };
  const thread = { items: [...page.items, tool(3, update("1", "completed")), tool(4, update("2", "in_progress")), tool(5, add("Prove"))], ...planFromPage(page) };
  const { done, total, current } = planProgress(planOf(thread));
  assert.deepEqual([done, total, current.text], [1, 3, "Build"]);
  // The same item updated again (its result named the id) does not add a second row.
  thread.items[4] = tool(5, add("Prove", "3"));
  assert.equal(planOf(thread).items.length, 3);
});

test("a replace clears or swaps the list; a read without a plan keeps the one already shown", () => {
  const plan = applyPlanOp(null, { op: "replace", items: [{ id: "1", text: "A", status: "completed" }], source: "codex" });
  assert.equal(applyPlanOp(plan, { op: "replace", items: [], source: "codex" }), null);
  assert.equal(applyPlanOp(null, update("1", "completed")), null);
  assert.deepEqual(planFromPage({ items: [] }, { plan, planSeq: 9 }), { plan, planSeq: 9 });
  assert.deepEqual(planFromPage({ items: [{ seq: 4 }], plan: null }), { plan: null, planSeq: 4 });
});

test("the checklist above the message box is live progress: it goes when the turn ends, finished or not", () => {
  const finished = { items: [{ id: "1", text: "A", status: "completed" }] };
  const open = { items: [{ id: "1", text: "A", status: "pending" }] };
  assert.equal(showChecklist(open, true), true);
  assert.equal(showChecklist(open, false), false, "its card in the chat says what was not done");
  assert.equal(showChecklist(finished, true), true);
  assert.equal(showChecklist(finished, false), false);
  assert.equal(showChecklist(null, true), false);
});

test("limits read as the app reported them", () => {
  const now = Date.parse("2026-10-02T10:00:00Z");
  assert.equal(resetsIn("2026-10-02T13:12:00Z", now), "in 3h 12m");
  assert.equal(resetsIn("2026-10-04T14:00:00Z", now), "in 2d 4h");
  assert.equal(resetsIn(null, now), "");
  const readAt = Date.now(), tone = limit => limitTone({ readAt, ...limit });
  assert.equal(tone({ usedPercent: 48 }), "green");
  assert.equal(tone({ usedPercent: 80 }), "caution");
  assert.equal(tone({ usedPercent: 50, status: "allowed_warning" }), "caution");
  assert.equal(tone({ usedPercent: 92 }), "red");
  assert.equal(tone({ status: "rejected" }), "red");
  // No reading, or an old one, is never a reassuring green or an alarm.
  assert.equal(tone({}), "idle");
  for (const old of [{ readAt: undefined }, { readAt: readAt - 3600000 }, { resetsAt: "2026-10-02T10:00:00Z" }]) for (const usedPercent of [48, 92]) assert.equal(tone({ usedPercent, ...old }), "idle");
});
