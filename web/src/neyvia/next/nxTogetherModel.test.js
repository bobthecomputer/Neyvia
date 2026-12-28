import assert from "node:assert/strict";
import test from "node:test";

import { nextStep, teamFromJob, teamFromMission } from "./nxTogetherModel.js";

const job = (review, more = {}) => ({ id: "j1", status: "blocked", error: "The checker could not prove it", createdAt: "2026-12-20T10:00:00Z", conductor: {
  goal: "Price list", folder: "/home/me/shop", phase: "needs_review", acceptanceChecks: ["Every price is there"], review,
  tasks: [{ id: "part1", title: "Read the list", status: "needs_review", needs: [], prompt: "Read" }, { id: "part2", title: "Write it", status: "waiting", needs: ["part1"], prompt: "Write" }], ...more } });

test("a goal held for the person asks for their word on that step, not to plan it all again", () => {
  const team = teamFromJob(job({ task: "part1", reason: "Nothing here can check it", unconfirmed: true, checks: ["Every price is there"] }));
  assert.equal(nextStep(team).kind, "review");
  assert.equal(nextStep(team).helper.title, "Read the list");
  assert.deepEqual(team.held, { task: "part1", unconfirmed: true, checks: ["Every price is there"] });
  assert.deepEqual(teamFromJob(job({ task: "part1", reason: "x", checks: [{ check: "Old shape", holds: false }] })).held.checks, ["Old shape"]);
});

test("a goal that failed is still planned again", () => {
  const failed = teamFromJob({ ...job(undefined, { phase: "failed" }), status: "failed" });
  assert.deepEqual([failed.held, nextStep(failed).kind], [null, "again"]);
});

test("a step of a plan that nothing can check is marked done by the person; one with its own check is not", () => {
  const step = (id, more) => ({ id: `m1:${id}`, localId: id, title: id, status: "waiting", needs: [], prompt: id, ...more });
  const mission = first => teamFromMission({ id: "m1", goal: "Shop", folder: "/home/me/shop", status: "running", tasks: [first, step("second", { needs: ["m1:first"] })] });
  const waits = nextStep(mission(step("first", { status: "needs_review" })));
  assert.deepEqual([waits.kind, waits.helper.id], ["done", "m1:first"]);
  assert.equal(nextStep(mission(step("first", { status: "needs_review", completionEvidence: { type: "file", path: "a" } }))).kind, "look");
});
