import { local } from "./nxPrimitives.jsx";

// Where "Work on its own" opens. Every old way in names one of its places: the two tabs, one team, or the plan editor.
//   ""                                   the tab you used last (and the team you left to read a helper's chat)
//   nightshift, task:<id>                A list for while you're away
//   limits                               that list's "Limits and quiet hours"
//   conductor, together                  Several agents, one goal
//   conductor:<id>, mission:<id>, <id>, parallel:<id>   that team
//   new[:<folder>], conductor:new[:<folder>]            the ask box, with the folder chosen
//   plan[:<folder>], edit:<id>, autopilot:<run>         the plan editor

export const TEAMS = "together";
export const AWAY = "away";

export function workPlace(kind, target = "") {
  const value = String(target || "");
  if (kind === "parallel") return value ? { tab: TEAMS, open: `parallel:${value}` } : { tab: TEAMS, open: "" };
  if (value === "nightshift" || value === AWAY) return { tab: AWAY, open: "" };
  if (value === "limits") return { tab: AWAY, open: "", panel: { name: value } };
  if (value.startsWith("task:")) return { tab: AWAY, open: value.slice(5) };
  if (["conductor", TEAMS].includes(value)) return { tab: TEAMS, open: "" };
  if (value === "new" || value.startsWith("new:")) return { tab: TEAMS, open: "", folder: value.slice(4) };
  if (value.startsWith("conductor:new")) return { tab: TEAMS, open: "", folder: value.slice(14) };
  if (value === "plan" || value.startsWith("plan:")) return { tab: TEAMS, open: "", plan: value.startsWith("plan:") ? `new:${value.slice(5)}` : "draft" };
  if (value.startsWith("edit:")) return { tab: TEAMS, open: "", plan: value.slice(5) };
  if (value.startsWith("autopilot:")) return { tab: TEAMS, open: "", plan: value };
  if (/^(conductor|mission|parallel):/.test(value)) return { tab: TEAMS, open: value };
  if (value) return { tab: TEAMS, open: `mission:${value}` };
  return null;
}

// Leaving a team to read a helper's chat, then coming back, lands on that team: one press each way. Used once.
let left = null;
export const leaveFor = place => { left = { ...place, at: Date.now() }; };
export const cameFrom = () => (left && Date.now() - left.at < 6 * 3600e3 ? left : null);
export const forgetWhere = () => { left = null; };

export const lastTab = () => (local.get("work.tab", TEAMS) === AWAY ? AWAY : TEAMS);
export const rememberTab = tab => local.set("work.tab", tab);
