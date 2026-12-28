import assert from "node:assert/strict";
import test from "node:test";

import { launcherGroups, offeredApps } from "./nxLauncherModel.js";
import { findPlaces } from "./nxSwitcherModel.js";

const app = (id, name, more = {}) => ({ id, name, description: "", status: "ready", ...more });
const SUITES = [
  { id: "game-dev", name: "Game Studio", apps: [app("unity", "Unity"), app("roblox", "Roblox"), app("playtest", "Playtest runner", { listed: false })] },
  { id: "lab", name: "Lab", apps: [app("security", "Security tools"), app("jbheaven", "JBHEAVEN", { ownerOnly: true })] },
  { id: "documents", name: "Documents", apps: [app("latex", "LaTeX", { status: "coming" })] },
];
const ids = groups => groups.flatMap(group => group.apps.map(row => row.id));

test("the app list leaves out what has no screen of its own and what this PC does not have", () => {
  assert.deepEqual(ids(offeredApps(SUITES)), ["unity", "roblox", "security"]);
  assert.deepEqual(ids(offeredApps(SUITES, ["jbheaven"])), ["unity", "roblox", "security", "jbheaven"]);
  assert.equal(offeredApps(SUITES).some(suite => suite.id === "documents"), false);
});

test("typing the name the lessons use for a group finds every app in it", () => {
  const groups = launcherGroups(offeredApps(SUITES), [app("3d-studio", "3D Studio")]);
  const apps = groups.flatMap(group => group.apps);
  const found = findPlaces("Game Studio", { apps }).filter(row => row.payload.type === "app").map(row => row.payload.app);
  assert.deepEqual(found.sort(), ["3d-studio", "roblox", "unity"]);
});
