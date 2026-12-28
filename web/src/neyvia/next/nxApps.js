import React, { lazy, useEffect, useState } from "react";
import { backendBase } from "./nxApi.js";

// The four app suites (07 §R1). The backend's registry (GET /api/apps) is the
// source of truth for which apps are ready; this built-in copy of the plan's
// list is shown only while that registry can't be reached.
// Chat, the development workspace, runtime and missions are Neyvia itself,
// not launcher apps. `screen: false`: the app has no screen of its own yet, so it
// is not offered before the registry has answered. `listed: false`: its screen is
// another app's. `ownerOnly`: it drives something most PCs do not have (askOwnerApps).

export const PLAN_SUITES = [
  { id: "documents", name: "Documents", description: "PDF, documents, LaTeX and spreadsheets", apps: [
    { id: "pdf", name: "PDF", description: "Read, search and mark up PDFs." },
    { id: "notes", name: "Notes", description: "Notes you can dictate, tag and search." },
    { id: "files", name: "Files", description: "Look through, move and tidy your files." },
    { id: "doc-editor", name: "Document editor", description: "Write and edit documents", screen: false },
    { id: "latex", name: "LaTeX", description: "LaTeX with a rendered preview", screen: false },
    { id: "spreadsheets", name: "Spreadsheets", description: "Excel-style sheets", screen: false },
  ] },
  { id: "game-dev", name: "Game Studio", description: "Your games, then Unity, Roblox, Godot and asset checks", apps: [
    { id: "unity", name: "Unity", description: "Runs your Unity game out of sight and shows what happened." },
    { id: "roblox", name: "Roblox", description: "Checks your places and plays them out of sight." },
    { id: "godot", name: "Godot", description: "Opens your Godot project so a chat can build and run it." },
    { id: "asset-checks", name: "Asset checks", description: "Finds broken models and textures before your game does." },
    { id: "playtest", name: "Playtest runner", description: "Runs a small 3D scene in the browser editor.", listed: false },
  ] },
  { id: "studio", name: "Studio", description: "Images, video, visualization and quizzes", apps: [
    { id: "scroll-generator", name: "Scroll Study", description: "Turns maths or physics notes into revision cards for your phone." },
    { id: "image-studio", name: "Image Studio", description: "Make and edit pictures, cut-outs and 3D models." },
    { id: "mobile-studio", name: "Mobile Studio", description: "See your app on a phone while you change it." },
    { id: "video", name: "Video editing", description: "Cut, arrange and export video", screen: false },
    { id: "visualization", name: "Visualization", description: "Charts and diagrams", screen: false },
    { id: "quiz", name: "Quiz maker", description: "Build and run quizzes", screen: false },
  ] },
  { id: "lab", name: "Lab", description: "Reverse engineering, Improve, modding and security", apps: [
    { id: "decompile", name: "Reverse engineering", description: "See what is inside a program, archive or database." },
    { id: "hill-climb", name: "Improve", description: "Shortens your agents' instructions, if they still work as well.", words: "optimization optimize optimise hill climb" },
    { id: "modding", name: "Modding", description: "Mod projects and loaders", screen: false },
    { id: "security", name: "Security tools", description: "Finds known holes in your projects." },
    { id: "jbheaven", name: "JBHEAVEN workshop", description: "Build, test and keep your own text transforms.", ownerOnly: true },
    { id: "awareness", name: "Awareness", description: "Who is changing which files right now." },
  ] },
];
// A name and what it says belong to this build of the screens: an older service must not call the window something else
// ("Optimization") or promise what the screen does not do.
const PLANNED = new Map(PLAN_SUITES.flatMap(suite => suite.apps).map(app => [app.id, app]));

// Apps of the shell itself (not in a suite): opened with os.openApp, placed like any app
// (beside the chat, side panel, full screen or a bubble). NxStage renders `view`.
export const SHELL_APPS = [
  { id: "memory", name: "Memory", description: "What Neyvia remembers, and how to make it forget.",
    view: lazy(() => import("./NxMemoryPanel.jsx").then(module => ({ default: module.NxMemoryPanel }))) },
  { id: "sessions", name: "Watch together", description: "Every running chat side by side, as it writes.",
    view: lazy(() => import("./NxSessionsPane.jsx").then(module => ({ default: ({ nav }) => React.createElement(module.NxSessionsPane, { nav }) }))) },
  { id: "idea-atlas", name: "Idea Atlas", description: "Questions your agents looked into, and what they advise.",
    view: lazy(() => import("./NxIdeaAtlas.jsx").then(module => ({ default: module.NxIdeaAtlas }))) },
  { id: "agent-view", name: "Watch agent screens", description: "Agents at work on their own screens. Watch, or take over.",
    view: lazy(() => import("./agentview/NxAgentView.jsx").then(module => ({ default: module.NxAgentView }))) },
  { id: "tool-friction", name: "How tools feel", description: "Which tools your agents found hard to use.",
    view: lazy(() => import("./NxToolFriction.jsx").then(module => ({ default: module.NxToolFriction }))) },
];

const text = (...values) => values.find(value => typeof value === "string" && value.trim()) || "";

/** Accept the registry in any of the shapes a JSON route may wrap it in. */
export function normalizeRegistry(raw) {
  const body = raw?.data ?? raw;
  const suites = Array.isArray(body) ? body : body?.suites;
  if (!Array.isArray(suites) || !suites.length) return null;
  return suites.map(suite => ({
    id: text(suite.id, suite.key, suite.name).toLowerCase().replace(/\s+/g, "-"),
    name: text(suite.name, suite.title, suite.label, suite.id),
    description: text(suite.description, suite.summary),
    apps: (Array.isArray(suite.apps) ? suite.apps : []).map(app => {
      const id = text(app.id, app.key, app.name), known = PLANNED.get(id) || {};
      return {
        id,
        name: known.name || text(app.name, app.title, app.label, app.id),
        words: known.words || "",
        description: known.description || text(app.description, app.summary),
        status: app.status === "ready" ? "ready" : "coming",
        listed: known.listed !== false, ownerOnly: Boolean(known.ownerOnly),
      };
    }),
  }));
}

// Until the PC says which apps are ready, every planned app with a screen is "unknown": it opens (its own screen says if it
// cannot), rather than reading "Coming" and refusing the click while a busy PC is slow to answer.
const fallback = PLAN_SUITES.map(suite => ({ ...suite, apps: suite.apps.map(app => ({ ...app, status: app.screen === false ? "coming" : "unknown" })) }));

let cache = { suites: fallback, source: "plan", error: "", owned: [] };
let inflight = null;
const listeners = new Set();
const tell = () => { for (const listener of listeners) listener(cache); };

// An owner-only app is offered once this PC says it has what the app drives. Asked once a page, when the list is first
// opened; "no" is an answer, no answer at all is asked again the next time.
const OWNER_CHECKS = { jbheaven: ["/api/ui/jbheaven/read", { operation: "catalog", arguments: {} }] };
const asked = new Set();
export function askOwnerApps() {
  for (const [id, [path, body]] of Object.entries(OWNER_CHECKS)) {
    if (asked.has(id)) continue;
    asked.add(id);
    fetch(`${backendBase()}${path}`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(answer => { if (answer.ok) { cache = { ...cache, owned: [...cache.owned, id] }; tell(); } }, () => asked.delete(id));
  }
}

export async function loadApps() {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      if (import.meta.env.DEV && new URLSearchParams(globalThis.location?.search || "").get("bus") === "mock") {
        const { mockRegistry } = await import("./nxBusMock.js");
        cache = { ...cache, suites: normalizeRegistry(mockRegistry(PLAN_SUITES)), source: "mock", error: "" };
        return cache;
      }
      const response = await fetch(`${backendBase()}/api/apps`, { credentials: "include", headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const suites = normalizeRegistry(await response.json());
      if (!suites) throw new Error("The app registry was empty");
      cache = { ...cache, suites, source: "backend", error: "" };
    } catch (error) {
      cache = { ...cache, suites: fallback, source: "plan", error: error?.message || "The app registry could not be read" };
    } finally {
      inflight = null;
      tell();
    }
    return cache;
  })();
  return inflight;
}

export function useApps() {
  const [state, setState] = useState(cache);
  useEffect(() => {
    listeners.add(setState);
    if (cache.source !== "backend") void loadApps();
    return () => listeners.delete(setState);
  }, []);
  return state;
}

export function findApp(suites, appId) {
  for (const suite of suites) {
    const app = suite.apps.find(entry => entry.id === appId);
    if (app) return { suite, app };
  }
  return null;
}
