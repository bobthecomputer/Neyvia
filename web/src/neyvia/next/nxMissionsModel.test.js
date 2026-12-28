import assert from "node:assert/strict";
import test from "node:test";

import { createRequest, draftProblems, emptyDraft, planPrompt, shapeMission } from "./nxMissionsModel.js";

const mission = {
  id: "m1", goal: "Ship the replay", status: "running", executionStatus: "running", acceptanceChecks: ["Replay plays at 60x"],
  tasks: [
    { id: "m1:plan", status: "done", needs: [] },
    { id: "m1:ui", status: "running", needs: ["m1:plan"] },
    { id: "m1:api", status: "waiting", needs: ["m1:plan"] },
    { id: "m1:review", status: "weird", needs: ["m1:ui", "m1:api"] },
  ],
};

test("tasks fall into levels by their prerequisites, with local ids and counts", () => {
  const shaped = shapeMission(mission);
  assert.deepEqual(shaped.levels.map(level => level.map(task => task.localId)), [["plan"], ["ui", "api"], ["review"]]);
  assert.deepEqual(shaped.counts, { waiting: 2, running: 1, blocked: 0, needs_review: 0, done: 1 });
  assert.equal(shaped.progress, 0.25);
  assert.equal(shaped.phase, "running");
  assert.equal(shapeMission({ ...mission, status: "draft" }).phase, "draft");
  const review = shapeMission({ ...mission, tasks: mission.tasks.map(task => ({ ...task, status: task.id === "m1:plan" ? "done" : "needs_review" })) });
  assert.deepEqual([review.counts.needs_review, review.progress], [3, 0.25], "work that still needs a review is not done");
});

test("a cycle in stored data can't hang the screen", () => {
  const shaped = shapeMission({ id: "c", tasks: [{ id: "c:a", needs: ["c:b"] }, { id: "c:b", needs: ["c:a"] }] });
  assert.equal(shaped.tasks.length, 2);
});

test("a draft explains what is missing, then becomes a clean create request", () => {
  const draft = emptyDraft();
  assert.equal(draftProblems(draft).length, 4);
  draft.goal = " Ship replay ";
  draft.folder = "C:\\Projects\\Neyvia";
  draft.acceptance = "Plays at 60x\n\n Scrubber seeks ";
  draft.tasks = [
    { id: "t1", title: "", prompt: "Build the model", harness: "codex", model: "", needs: ["t1", "gone"] },
    { id: "t2", title: "Review", prompt: "Review it", harness: "claude-code", model: "opus", needs: ["t1"] },
  ];
  assert.deepEqual(draftProblems(draft), []);
  assert.deepEqual(createRequest(draft), {
    goal: "Ship replay", folder: "C:\\Projects\\Neyvia", acceptanceChecks: ["Plays at 60x", "Scrubber seeks"],
    tasks: [
      { id: "t1", prompt: "Build the model", harness: "codex", needs: [] },
      { id: "t2", prompt: "Review it", title: "Review", harness: "claude-code", model: "opus", needs: ["t1"] },
    ],
  });
  draft.maxTokens = "abc";
  assert.match(draftProblems(draft).join(" "), /positive number/);
});

test("planning with Neyvia asks for the mission tool and leaves the start to the person", () => {
  const prompt = planPrompt("Ship replay", "C:\\P");
  assert.match(prompt, /neyvia\.mission\.create/);
  assert.match(prompt, /Do not start it/);
});
