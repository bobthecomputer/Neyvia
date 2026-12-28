import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Ban, Play, Plus, RefreshCw, RotateCcw, Save, ShieldCheck, Square, TerminalSquare, TriangleAlert } from "lucide-react";

import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Loading } from "./next/NxDesk.jsx";
import { ErrorNotice } from "./next/NxErrorNotice.jsx";
import { pcSystem } from "./next/nxMachine.js";
import { Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import { os } from "./next/nxOsStore.js";
import { when } from "./next/nxWhen.js";
import "./next/nxConnections.css";
import "./next/nxDesk.css";
import "./harnesses.css";
import { NeyviaProviderAuthQueue } from "./NeyviaProviderAuthQueue.jsx";
import { NeyviaHarnessBatches } from "./NeyviaHarnessBatches.jsx";
import { checkHarnessView } from "./proofsBViewContracts.js";

const ACTIVE_STATUSES = new Set(["queued", "running", "cancelling"]);
const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled", "interrupted"]);
const ATTENTION_STATUSES = new Set(["blocked", "failed", "interrupted"]);
const CLEANUP_STATUSES = new Set(["queued", "running", "cancelling", "blocked"]);
const RETRYABLE_STATUSES = new Set(["completed", "failed", "cancelled", "interrupted", "blocked"]);
const FLAGSHIP_HARNESS_IDS = Object.freeze([
  "neyvia-agent",
  "fluxio-hybrid",
  "deepseek-harness",
  "rook",
  "claude-code",
  "pi",
  "wallbreaker",
]);

// Neyvia's own two, by the names every other screen uses; the catalog's words about them are for builders.
const OWN = {
  "neyvia-agent": { name: "Neyvia", about: "Neyvia's own agent. It works with the AI you connect: it plans, uses Neyvia's tools and checks what it made." },
  "fluxio-hybrid": { name: "Neyvia Hybrid", about: "Neyvia leading other agents on this PC: Codex plans and checks, Hermes does the work in between.", needs: ["codex", "hermes"] },
};
const programName = (id, label) => OWN[id]?.name || label || id || "";
const SIGNIN_STATES = ["account-action-required", "provider-setup-required", "route-setup-required"];
const needsSignin = item => item?.readiness === "provider-setup-required" || SIGNIN_STATES.includes(String(item?.authState || ""));

function list(value) {
  return Array.isArray(value) ? value : [];
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error || "Unknown backend error");
}

async function withDeadline(promise, milliseconds, label) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        timer = window.setTimeout(
          () => reject(new Error(`${label} did not answer within ${Math.round(milliseconds / 1000)} seconds.`)),
          milliseconds,
        );
      }),
    ]);
  } finally {
    window.clearTimeout(timer);
  }
}

function timeLabel(value) {
  if (!value) return "not started";
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? String(value) : parsed.toLocaleString();
}

function median(values) {
  const measured = list(values)
    .filter(value => Number.isFinite(value) && value >= 0)
    .slice()
    .sort((left, right) => left - right);
  if (!measured.length) return null;
  const middle = Math.floor(measured.length / 2);
  return measured.length % 2
    ? measured[middle]
    : Math.round((measured[middle - 1] + measured[middle]) / 2);
}

function durationLabel(value) {
  if (!Number.isFinite(value) || value < 0) return "a time nobody measured";
  if (value < 1000) return `${Math.round(value)} ms`;
  if (value < 60000) return `${(value / 1000).toFixed(value < 10000 ? 1 : 0)} s`;
  const minutes = Math.floor(value / 60000);
  const seconds = Math.round((value % 60000) / 1000);
  return `${minutes}m ${seconds}s`;
}

function summarizeHarnessJobs(jobs, harnessId, mode) {
  const terminal = list(jobs)
    .filter(job => job.harnessId === harnessId && job.mode === mode && TERMINAL_STATUSES.has(job.status))
    .slice(0, 10);
  const completed = terminal.filter(job => job.status === "completed").length;
  const receipts = terminal.filter(job => job.metrics?.receiptPresent).length;
  return {
    sampleSize: terminal.length,
    completionRate: terminal.length ? Math.round((completed / terminal.length) * 100) : null,
    receiptCoverage: terminal.length ? Math.round((receipts / terminal.length) * 100) : null,
    medianQueueMs: median(terminal.map(job => job.metrics?.queueLatencyMs)),
    medianExecutionMs: median(terminal.map(job => job.metrics?.executionDurationMs)),
  };
}

/** The PC ends a failed run with one fixed sentence; the part that stopped it often says why. */
function failureWords(job) {
  if (!/^Harness execution ended with status/.test(job.error)) return job.error;
  const why = String(list(job.result?.laneResults).find(lane => lane.status === "failed" && lane.error)?.error || "");
  const missing = why.match(/^(.+?)(?: CLI)? was not found on PATH/);
  if (missing) return `It could not run: ${missing[1]} is not on this PC. Get it in Connections, then run this again.`;
  return why ? `It did not finish: ${why}` : "It did not finish, and the program gave no reason. Check in Connections that its AI is connected, then run it again.";
}

function jobOutput(job) {
  if (!job) return "Choose a run to see what it did.";
  const result = job.result;
  if ((job.status === "blocked" || job.cancelOutcome === "blocked-cleanup") && result) return JSON.stringify(result, null, 2);
  if (job.error) return failureWords(job);
  if (!result) {
    if (job.waitingReason === "execution-capacity") {
      return "Waiting for a free place on this PC. Nothing has started yet; it starts by itself.";
    }
    if (ACTIVE_STATUSES.has(job.status)) {
      return "Working now. The answer shows here when it is done.";
    }
    if (job.status === "blocked") {
      return "It stopped and needs you. You can try it again, or clear it away.";
    }
    return "It left no answer.";
  }
  if (typeof result.reply === "string" && result.reply.trim()) return result.reply.trim();
  if (typeof result.summary === "string" && result.summary.trim()) return result.summary.trim();
  return JSON.stringify(result, null, 2);
}

function statusLabel(status, waitingReason = "") {
  if (waitingReason === "execution-capacity") return "waiting for capacity";
  if (status === "blocked") return "needs attention";
  return String(status || "unknown").replaceAll("-", " ");
}

function readinessLabel(value) {
  const normalized = String(value || "").trim();
  const labels = {
    "not-installed": "not installed",
    "provider-configured": "set up",
    "provider-setup-required": "set up its provider",
    "provider-unverified": "sign-in not checked",
  };
  return labels[normalized] || normalized.replaceAll("-", " ") || "not reported";
}

function harnessPresentation(item, catalog) {
  const hasJSpace = item.harnessId === "deepseek-harness" && list(catalog?.extensions).some(extension =>
    extension.hostHarnessId === "deepseek-harness" &&
    /j[- ]?space/i.test(`${extension.id || ""} ${extension.label || ""}`) &&
    (extension.detected === true || String(extension.readiness || "").toLowerCase() === "installed"),
  );
  const authStatus = {
    "authenticated-live": "ready",
    "account-action-required": "sign in first",
    "provider-setup-required": "set up its provider",
    "route-setup-required": "set up its model",
    "configured-unverified": "set up, not tried yet",
    "route-dependent": "uses the model's sign-in",
    "security-scope-required": "only for security work you may do",
    "not-installed": "not installed",
    "unverified": "sign-in not checked",
  }[String(item.authState || "")];
  const own = OWN[item.harnessId];
  return {
    label: own ? own.name : hasJSpace ? "DSH + J-Space" : item.label,
    status: own && !item.detected ? "start a chat instead" : authStatus || (hasJSpace
      ? `J-Space installed · ${readinessLabel(item.readiness)}`
      : readinessLabel(item.readiness)),
  };
}

function emptyProfile(harnessId = "") {
  const isKimi = harnessId === "kimi-code";
  return {
    id: `${harnessId || "harness"}-default`,
    harnessId,
    label: "Default route",
    model: isKimi ? "k3" : "",
    smallModel: isKimi ? "k3-256k" : "",
    baseUrl: "",
    credentialEnv: isKimi ? "KIMI_API_KEY" : "",
    credentialKind: "api-key",
    compatibilityMode: "native",
  };
}

const PARTS = [
  { id: "program", title: "The chosen program", line: "Is it ready, and what it can do" },
  { id: "signin", title: "Sign in to providers", line: "The accounts the programs use" },
  { id: "route", title: "Model and key", line: "Which model it runs, and through whom" },
  { id: "instructions", title: "Instructions it reads", line: "AGENTS.md and CLAUDE.md in this folder" },
  { id: "batch", title: "Several tasks at once", line: "One run for each, with limits" },
  { id: "compare", title: "How they compare", line: "The same task given to each program" },
];
const runLine = job => [programName(job.harnessId, job.harnessLabel), when(job.updatedAt || job.createdAt)].filter(Boolean).join(", ");

export function HarnessesSurface({ callBackend, workspaceRoot, onSetSurface }) {
  const [catalog, setCatalog] = useState(null);
  const [catalogError, setCatalogError] = useState("");
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [comparison, setComparison] = useState(null);
  const [htmlBenchmark, setHtmlBenchmark] = useState(null);
  const [comparisonError, setComparisonError] = useState("");
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonOpened, setComparisonOpened] = useState(false);
  const [jobs, setJobs] = useState([]);
  const [selectedHarnessId, setSelectedHarnessId] = useState(""); // picked by the person in this window
  const [savedHarnessId] = useState(() => {
    try {
      return window.localStorage?.getItem("neyvia.harnesses.selected")
        || window.localStorage?.getItem("fluxio.harnesses.selected")
        || "";
    } catch {
      return "";
    }
  });
  const [connected, setConnected] = useState(null); // whether Connections has an AI that works; null until it answered
  const [selectedJobId, setSelectedJobId] = useState("");
  const [mode, setMode] = useState("direct");
  const [taskLane, setTaskLane] = useState("routine");
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [inspection, setInspection] = useState(null);
  const [inspectionBusy, setInspectionBusy] = useState(false);
  const [cliProxyBusy, setCliProxyBusy] = useState(false);
  const [part, setPart] = useState("run"); // "run", or one of the set-up pages in PARTS
  const [showing, setShowing] = useState("list");
  const [instructionPath, setInstructionPath] = useState("AGENTS.md");
  const [instructionContent, setInstructionContent] = useState("");
  const [instructionStatus, setInstructionStatus] = useState("");
  const [securityAuthorized, setSecurityAuthorized] = useState(false);
  const [profileDraft, setProfileDraft] = useState(() => emptyProfile("neyvia-agent"));

  const workspacePath = workspaceRoot || catalog?.workspace || "";
  const harnesses = useMemo(() => {
    const rank = new Map(FLAGSHIP_HARNESS_IDS.map((id, index) => [id, index]));
    return list(catalog?.harnesses).slice().sort((left, right) => {
      const leftRank = rank.has(left.harnessId) ? rank.get(left.harnessId) : FLAGSHIP_HARNESS_IDS.length;
      const rightRank = rank.has(right.harnessId) ? rank.get(right.harnessId) : FLAGSHIP_HARNESS_IDS.length;
      return leftRank - rightRank;
    });
  }, [catalog?.harnesses]);
  const byId = id => harnesses.find(item => item.harnessId === id);
  // Only an answer of "nothing is connected" holds a run back; not knowing never does.
  const noAi = connected === false && !harnesses.some(item => item.authenticatedLive === true);
  const missingParts = item => (OWN[item?.harnessId]?.needs || []).filter(id => !byId(id)?.detected).map(id => programName(id, byId(id)?.label).replace(/ CLI$/, ""));
  const canRun = item => Boolean(item?.detected) && !needsSignin(item) && !missingParts(item).length && !(noAi && item.authState === "route-dependent");
  // Your pick, or what you used last if it can run, or the first program that can.
  const selectedHarness = byId(selectedHarnessId) || (canRun(byId(savedHarnessId)) ? byId(savedHarnessId) : null)
    || harnesses.find(item => !item.securityOnly && canRun(item)) || harnesses[0];
  const harnessChoices = useMemo(() => harnesses.map(item => {
    const shown = harnessPresentation(item, catalog);
    return { ...item, ...shown, status: item.detected && missingParts(item).length ? `needs ${missingParts(item).join(" and ")}` : noAi && item.detected && item.authState === "route-dependent" ? "connect an AI first" : shown.status };
  }), [catalog, harnesses, noAi]); // eslint-disable-line react-hooks/exhaustive-deps
  const selectedJob = selectedJobId === "new" ? null : jobs.find(item => item.id === selectedJobId) || jobs[0] || null;
  const profiles = list(catalog?.profiles).filter(item => item.harnessId === selectedHarness?.harnessId);
  const extensions = list(catalog?.extensions).filter(
    item => item.hostHarnessId === selectedHarness?.harnessId,
  );
  const instructions = list(catalog?.context?.instructions);
  const executorModel = (
    selectedHarness?.harnessId === "kimi-code" && taskLane === "routine"
      ? profileDraft.smallModel || "k3-256k"
      : profileDraft.model || selectedHarness?.defaultModel || "reported after start"
  );
  const selectedJobRoutes = list(
    selectedJob?.request?.routeOverrides || selectedJob?.request?.route_overrides,
  );
  const selectedJobResultRoute = selectedJob?.result?.route
    || selectedJob?.result?.receipt?.route
    || selectedJob?.result?.routeReceipt
    || {};
  const savedRoute = role => selectedJobRoutes.find(item => item?.role === role) || {};
  const readRoute = savedRoute("context-reader");
  const planRoute = savedRoute("planner");
  const executeRoute = savedRoute("executor");
  const verifyRoute = savedRoute("verifier");
  const executedModel = selectedJobResultRoute.model
    || selectedJobResultRoute.modelId
    || executeRoute.model
    || executorModel;
  const visibleRoute = [
    ["Read", "Neyvia cache", readRoute.model || "receipt-bound"],
    ["Plan", planRoute.model || "GPT-5.6 Sol", planRoute.effort || "high"],
    ["Execute", selectedJob ? programName(selectedJob.harnessId, selectedJob.harnessLabel) : programName(selectedHarness?.harnessId, selectedHarness?.label), executedModel],
    ["Verify", verifyRoute.model || "GPT-5.6 Sol", verifyRoute.effort || "high"],
  ];

  const refreshCatalog = useCallback(async () => {
    setCatalogLoading(true);
    if (typeof callBackend !== "function") {
      setCatalogError("Neyvia on this PC is not answering. Restart it, then try again.");
      setCatalogLoading(false);
      return;
    }
    try {
      const value = await withDeadline(
        callBackend("get_harness_catalog_command", { workspacePath }),
        18000,
        "The list of agents",
      );
      setCatalog(value || null);
      setCatalogError("");
    } catch (error) {
      setCatalogError(errorMessage(error));
    } finally {
      setCatalogLoading(false);
    }
  }, [callBackend, workspacePath]);

  const refreshConnected = useCallback(async () => {
    try {
      const { connectionsApi } = await import("./next/NxConnections.jsx");
      const cards = list((await connectionsApi()).cards);
      setConnected(cards.some(card => !OWN[card.id] && card.kind !== "connector" && card.id !== "github" && ["connected", "configured"].includes(card.state)));
    } catch { setConnected(null); }
  }, []);

  const refreshJobs = useCallback(async () => {
    if (typeof callBackend !== "function") return;
    try {
      const value = await callBackend("list_harness_jobs_command", { limit: 50 });
      const rows = list(value?.jobs);
      setJobs(rows);
      setSelectedJobId(current => current || rows[0]?.id || "");
    } catch (error) {
      setNotice(<ErrorNotice error={`The runs could not be read: ${errorMessage(error)}`} />);
    }
  }, [callBackend]);

  const refreshComparison = useCallback(async () => {
    if (typeof callBackend !== "function") return;
    setComparisonLoading(true);
    try {
      const [value, htmlValue] = await withDeadline(
        Promise.all([
          callBackend("get_harness_comparison_command", {}),
          callBackend("get_html_site_benchmark_command", {}),
        ]),
        8000,
        "The comparison",
      );
      setComparison(value || null);
      setHtmlBenchmark(htmlValue || null);
      setComparisonError("");
    } catch (error) {
      setComparisonError(errorMessage(error));
    } finally {
      setComparisonLoading(false);
    }
  }, [callBackend]);

  useEffect(() => {
    void refreshCatalog();
    void refreshConnected();
    void refreshJobs();
  }, [refreshCatalog, refreshConnected, refreshJobs]);

  // While nothing can run, an AI connected in Settings meanwhile is noticed here by itself.
  const wasConnected = useRef(null);
  useEffect(() => {
    if (connected && wasConnected.current === false) void refreshCatalog();
    wasConnected.current = connected;
    if (connected !== false) return undefined;
    const timer = window.setInterval(() => { if (!document.hidden) void refreshConnected(); }, 5000);
    return () => window.clearInterval(timer);
  }, [connected, refreshCatalog, refreshConnected]);

  useEffect(() => {
    let pending = false;
    const timer = window.setInterval(async () => {
      if (pending || document.hidden) return;
      pending = true;
      try { await refreshJobs(); } finally { pending = false; }
    }, jobs.some(job => ACTIVE_STATUSES.has(job.status)) ? 1800 : 15000);
    return () => window.clearInterval(timer);
  }, [refreshJobs, jobs.some(job => ACTIVE_STATUSES.has(job.status))]);

  useEffect(() => {
    if (!selectedHarness) return;
    try {
      if (selectedHarnessId) window.localStorage?.setItem("neyvia.harnesses.selected", selectedHarnessId);
    } catch {
      // Storage can be unavailable in hardened browser contexts.
    }
    const saved = list(catalog?.profiles).find(item => item.harnessId === selectedHarness.harnessId);
    setProfileDraft(saved ? { ...emptyProfile(selectedHarness.harnessId), ...saved } : emptyProfile(selectedHarness.harnessId));
    setTaskLane(selectedHarness.harnessId === "kimi-code" ? "routine" : "standard");
    if (selectedHarness.securityOnly || selectedHarness.harnessId === "fluxio-hybrid") setMode("orchestration");
    setSecurityAuthorized(false);
    setInspection(null);
  }, [catalog?.profiles, selectedHarness]);

  const telemetry = useMemo(
    () => summarizeHarnessJobs(jobs, selectedHarness?.harnessId, mode),
    [jobs, mode, selectedHarness?.harnessId],
  );
  const selectedJobTimeline = list(selectedJob?.timeline);
  const selectedJobBlocked = selectedJob?.status === "blocked";
  const comparisonRows = useMemo(
    () => list(comparison?.summaries).filter(item => item.eligible),
    [comparison?.summaries],
  );
  const excludedComparisonRows = useMemo(
    () => list(comparison?.eligibility).filter(item => item.included !== true),
    [comparison?.eligibility],
  );
  const comparisonLeader = comparisonRows.find(
    item => item.harnessId === comparison?.leader?.harnessId,
  );
  const htmlBenchmarkLeader = list(htmlBenchmark?.attempts).find(
    item => item.id === htmlBenchmark?.leader,
  );
  const failureReasons = useMemo(() => {
    const values = new Map();
    list(comparison?.attempts).forEach(attempt => {
      if (!attempt?.failureReason || values.has(attempt.harnessId)) return;
      values.set(attempt.harnessId, attempt.failureReason);
    });
    return values;
  }, [comparison?.attempts]);

  async function launch() {
    const message = prompt.trim();
    if (
      !message
      || !selectedHarness
      || busy
      || (selectedHarness.securityOnly && !securityAuthorized)
    ) return;
    setBusy(true);
    setNotice("");
    try {
      const catalogModel = String(selectedHarness.defaultModel || "").trim();
      const isKimi = selectedHarness.harnessId === "kimi-code";
      const requestedModel = (
        isKimi && taskLane === "routine"
          ? String(profileDraft.smallModel || "").trim()
            || (profileDraft.baseUrl
              ? String(profileDraft.model || "").trim()
              : "k3-256k")
          : String(profileDraft.model || "").trim()
      ) || (["provider-selected", "route-selected", "auto"].includes(catalogModel) ? "" : catalogModel);
      const job = await callBackend("start_harness_job_command", {
        mode,
        authorizedSecurity: selectedHarness.securityOnly && securityAuthorized,
        taskLane: isKimi ? taskLane : "standard",
        harnessId: selectedHarness.harnessId,
        harnessLabel: selectedHarness.label,
        runtime: selectedHarness.executionAdapter,
        runtimeId: selectedHarness.executionAdapter,
        defaultRuntime: selectedHarness.executionAdapter,
        harnessProfileId: profileDraft.id || "",
        model: requestedModel,
        route: {
          provider: selectedHarness.executionAdapter,
          model: requestedModel,
          role: "executor",
          taskLane: isKimi ? taskLane : "standard",
          budgetClass: isKimi && taskLane === "routine" ? "efficient" : "premium",
        },
        routeOverrides: [
          {
            role: "context-reader",
            runtimeId: "neyvia-context",
            provider: "neyvia-context",
            model: "receipt-bound-cache",
            effort: "retrieval",
            budgetClass: "efficient",
          },
          {
            role: "planner",
            runtimeId: "codex",
            provider: "openai-codex",
            model: "gpt-5.6-sol",
            effort: "high",
            budgetClass: "premium",
          },
          {
            role: "executor",
            runtimeId: selectedHarness.executionAdapter,
            provider: selectedHarness.executionAdapter,
            model: requestedModel,
            effort: "high",
            budgetClass: isKimi && taskLane === "routine" ? "efficient" : "premium",
          },
          {
            role: "verifier",
            runtimeId: "codex",
            provider: "openai-codex",
            model: "gpt-5.6-sol",
            effort: "high",
            budgetClass: "premium",
          },
        ],
        workspacePath,
        message,
        objective: message,
      });
      setPrompt("");
      setSelectedJobId(job.id);
      setJobs(current => [job, ...current.filter(item => item.id !== job.id)]);
      setNotice("");
    } catch (error) {
      setNotice(<ErrorNotice error={`The run did not start: ${errorMessage(error)}`} />);
    } finally {
      setBusy(false);
    }
  }

  async function cancelSelected() {
    if (!selectedJob || !CLEANUP_STATUSES.has(selectedJob.status) || busy) return;
    const wasBlocked = selectedJob.status === "blocked";
    setBusy(true);
    try {
      const job = await callBackend("cancel_harness_job_command", { jobId: selectedJob.id });
      setJobs(current => current.map(item => item.id === job.id ? job : item));
      setNotice(
        wasBlocked
          ? `Cleaned up. The run is ${job.status}, and what it did is kept.`
          : `The run is ${job.status}.`,
      );
    } catch (error) {
      setNotice(<ErrorNotice error={`The run could not be ${wasBlocked ? "cleaned up" : "stopped"}: ${errorMessage(error)}`} />);
    } finally {
      setBusy(false);
    }
  }

  async function retrySelected() {
    if (!selectedJob || !RETRYABLE_STATUSES.has(selectedJob.status)) return;
    const wasBlocked = selectedJob.status === "blocked";
    setPrompt(selectedJob.prompt || selectedJob.request?.message || "");
    setMode(selectedJob.mode === "orchestration" ? "orchestration" : "direct");
    const matching = harnesses.find(item => item.harnessId === selectedJob.harnessId);
    if (matching) setSelectedHarnessId(matching.harnessId);
    setNotice(
      wasBlocked
        ? "Your words are back in the box. Fix what was in the way, then run it. The old run stays until you clean it up."
        : "Your words are back in the box. Change them if you like, then run it.",
    );
  }

  async function inspectRuntime() {
    if (!selectedHarness || selectedHarness.harnessId === "fluxio-hybrid") return;
    setInspectionBusy(true);
    try {
      const value = await callBackend("get_harness_runtime_inspection_command", {
        workspacePath,
        harnessId: selectedHarness.harnessId,
      });
      setInspection(value);
      setNotice("");
    } catch (error) {
      setNotice(<ErrorNotice error={`The check did not finish: ${errorMessage(error)}`} />);
    } finally {
      setInspectionBusy(false);
    }
  }

  async function manageCliProxy(action) {
    if (cliProxyBusy) return;
    setCliProxyBusy(true);
    try {
      const value = await callBackend("manage_cli_proxy_api_command", {
        workspacePath,
        action,
      });
      setInspection(current => ({ ...(current || {}), cliProxyApi: value?.status || null }));
      setNotice(value?.message || `CLIProxyAPI ${action} completed.`);
      await inspectRuntime();
    } catch (error) {
      setNotice(<ErrorNotice error={`CLIProxyAPI ${action} failed: ${errorMessage(error)}`} />);
    } finally {
      setCliProxyBusy(false);
    }
  }

  async function loadInstruction(path) {
    setInstructionStatus("Loading…");
    try {
      const value = await callBackend("get_harness_instruction_command", { workspacePath, path });
      setInstructionPath(value.relativePath || path);
      setInstructionContent(value.content || "");
      setInstructionStatus(value.exists ? "" : "This file does not exist yet. Saving makes it.");
    } catch (error) {
      setInstructionStatus(errorMessage(error));
    }
  }

  async function saveInstruction() {
    setInstructionStatus("Saving");
    try {
      const value = await callBackend("save_harness_instruction_command", {
        workspacePath,
        path: instructionPath,
        content: instructionContent,
      });
      setInstructionStatus(value.backupPath ? `Saved. The old version is kept at ${value.backupPath}` : "Saved.");
      await refreshCatalog();
    } catch (error) {
      setInstructionStatus(errorMessage(error));
    }
  }

  async function saveProfile() {
    setNotice("Saving");
    try {
      const value = await callBackend("save_harness_profile_command", {
        workspacePath,
        profile: { ...profileDraft, harnessId: selectedHarness.harnessId },
      });
      setProfileDraft(current => ({ ...current, ...value }));
      setNotice("Saved. Only the name of the key is kept, never the key.");
      await refreshCatalog();
    } catch (error) {
      setNotice(<ErrorNotice error={`This was not saved: ${errorMessage(error)}`} />);
    }
  }

  const receiptView = checkHarnessView({
    job: selectedJob,
    label: selectedJob ? statusLabel(selectedJob.status, selectedJob.waitingReason) : "No run selected",
    output: jobOutput(selectedJob),
    terminal: Boolean(selectedJob && TERMINAL_STATUSES.has(selectedJob.status)),
    attention: Boolean(selectedJob && ATTENTION_STATUSES.has(selectedJob.status)),
    cleanup: Boolean(selectedJob && CLEANUP_STATUSES.has(selectedJob.status)),
    retry: Boolean(selectedJob && RETRYABLE_STATUSES.has(selectedJob.status)),
    rows: jobs.map(job => ({ job, label: statusLabel(job.status, job.waitingReason) })),
  });

  const own = OWN[selectedHarness?.harnessId];
  const name = programName(selectedHarness?.harnessId, selectedHarness?.label);
  const missing = missingParts(selectedHarness);
  const blockedFromRunning = !canRun(selectedHarness) || (selectedHarness?.securityOnly && !securityAuthorized);
  // Why Run it is off, and the one press that gets further.
  const connect = words => <Button variant="outline" onClick={() => os.showPane("settings", "connections")}>{words}</Button>;
  const stuck = !selectedHarness || canRun(selectedHarness) ? null
    : noAi && own ? [`No AI is connected yet, and ${name} needs one.`, connect("Connect an AI")]
      : own && !own.needs && !selectedHarness.detected ? [`${name} can't be run from here on this PC. Start a chat instead, or choose another program.`, <Button key="chat" variant="outline" onClick={() => window.dispatchEvent(new Event("nx:new-chat"))}>New chat</Button>]
        : missing.length ? [`${name} works through ${own.needs.map(id => programName(id, byId(id)?.label).replace(/ CLI$/, "")).join(" and ")}. ${missing.join(" and ")} ${missing.length > 1 ? "are" : "is"} not on this PC yet.`, connect("Open Connections")]
          : [selectedHarness.detected ? `${name} needs a sign-in first.` : `${name} is not on this PC yet.`, connect("Open Connections")];
  const fixedMode = selectedHarness?.securityOnly || selectedHarness?.harnessId === "fluxio-hybrid";
  const go = id => {
    setPart(id); setNotice(""); setShowing("work");
    if (id === "compare" && !comparisonOpened) { setComparisonOpened(true); void refreshComparison(); }
    if (id === "instructions" && !instructionContent) void loadInstruction(instructionPath);
  };
  const openRun = id => { setSelectedJobId(id); setPart("run"); setNotice(""); setShowing("work"); };
  const set = key => event => setProfileDraft(current => ({ ...current, [key]: event.target.value }));
  const said = notice ? <p className="nx-desk-muted neyvia-harnesses__notice" role="status">{notice}</p> : null;
  const field = (label, control, hint = "") => <label className="nx-desk-field"><span>{label}</span>{control}{hint ? <small>{hint}</small> : null}</label>;
  const claude = selectedHarness?.harnessId === "claude-code";
  const kimi = selectedHarness?.harnessId === "kimi-code";
  const proxy = claude ? inspection?.cliProxyApi : null;

  const programs = (
    <select aria-label="Which program runs it" className="nx-input nx-desk-select" disabled={catalogLoading || !harnessChoices.length} value={selectedHarness?.harnessId || ""}
      onChange={event => { setSelectedHarnessId(event.target.value); setNotice(""); }}>
      {!harnessChoices.length ? <option value="">{catalogLoading ? "Looking for programs" : "No program found"}</option> : null}
      {harnessChoices.map(item => <option key={item.harnessId} value={item.harnessId}>{item.label}, {item.status}</option>)}
    </select>
  );

  const runPage = (
    <>
      {selectedJob ? (
        <article className="nx-desk-group" aria-live="polite" data-empty="false" data-harness-attention={receiptView.attention ? "true" : "false"} data-harness-receipt="true" data-harness-terminal={receiptView.terminal ? "true" : "false"} id="neyvia-harness-receipt">
          {selectedJob.prompt ? <p className="nx-desk-copy">{selectedJob.prompt}</p> : null}
          {selectedJobBlocked ? <p className="nx-desk-problem" data-harness-blocker="true" role="status"><TriangleAlert size={14} aria-hidden="true" /><span>It stopped and needs you. Fix what it says below, then prepare it again, or clean it up. What it did so far is kept.</span></p> : null}
          <pre className="nx-desk-pre neyvia-harnesses__output" data-words={!/^\s*[[{]/.test(receiptView.output) || undefined}>{receiptView.output}</pre>
          {receiptView.cleanup || receiptView.retry ? <div className="neyvia-harnesses__line">
            {receiptView.cleanup ? <Button icon={selectedJobBlocked ? Ban : Square} disabled={busy} onClick={() => void cancelSelected()}>{selectedJobBlocked ? "Cancel & clean up" : "Stop"}</Button> : null}
            {receiptView.retry ? <Button icon={RotateCcw} data-harness-action={selectedJobBlocked ? "prepare-retry" : "retry"} disabled={busy} onClick={() => void retrySelected()}>{selectedJobBlocked ? "Prepare retry" : "Run it again"}</Button> : null}
          </div> : null}
          <Fold label="How it went">
            <Facts rows={[["State", receiptView.label], ["Program", programName(selectedJob.harnessId, selectedJob.harnessLabel || selectedJob.runtime)], ["Model", executedModel], ["Took", selectedJob.metrics?.totalDurationMs ? durationLabel(selectedJob.metrics.totalDurationMs) : ""],
              ...selectedJobTimeline.map(step => [step.label, `${timeLabel(step.at)}, after ${durationLabel(step.elapsedMs)}`]),
              ...(selectedJob.mode === "orchestration" ? visibleRoute.map(([role, owner, detail]) => [role, [owner, detail].filter(Boolean).join(", ")]) : [])]} />
          </Fold>
        </article>
      ) : <p className="nx-desk-copy">A harness is the program an agent works in, such as Claude Code or Codex. Give one of them a task here.</p>}
      {said}
      <form className="neyvia-harnesses__box" onSubmit={event => { event.preventDefault(); void launch(); }}>
        <textarea aria-label="Harness objective" rows={3} value={prompt} onChange={event => setPrompt(event.target.value)}
          onKeyDown={event => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") void launch(); }}
          placeholder={mode === "direct" ? "What should it look at or explain?" : "What should it change? It is planned, done and checked."} />
        {selectedHarness?.securityOnly ? <label className="nx-desk-check"><input checked={securityAuthorized} onChange={event => setSecurityAuthorized(event.target.checked)} type="checkbox" /> I own this target or am allowed to test it</label> : null}
        <div className="neyvia-harnesses__line">
          {programs}
          {kimi ? <select aria-label="Which model size" className="nx-input nx-desk-select" value={taskLane} onChange={event => setTaskLane(event.target.value)}>
            <option value="routine">Everyday, {profileDraft.smallModel || "k3-256k"}</option><option value="deep">Hard work, {profileDraft.model || "k3"}</option>
          </select> : null}
          <select aria-label="What it may do" className="nx-input nx-desk-select" disabled={fixedMode} value={mode} onChange={event => setMode(event.target.value)}>
            <option value="direct">Only look, on a copy</option><option value="orchestration">Change files in this folder</option>
          </select>
          <Button type="submit" variant="primary" icon={Play} loading={busy} className="neyvia-harnesses__go" disabled={!prompt.trim() || blockedFromRunning}>Run it</Button>
        </div>
      </form>
      {stuck ? <div className="neyvia-harnesses__line"><p className="nx-desk-muted">{stuck[0]}</p>{stuck[1]}</div> : null}
    </>
  );

  const programPage = selectedHarness ? (
    <>
      <div className="neyvia-harnesses__line">{programs}{!own ? <Button icon={TerminalSquare} loading={inspectionBusy} onClick={() => void inspectRuntime()}>Check it now</Button> : null}</div>
      {own || selectedHarness.description ? <p className="nx-desk-copy">{own?.about || selectedHarness.description}</p> : null}
      {stuck ? <div className="neyvia-harnesses__line"><p className="nx-desk-muted">{stuck[0]}</p>{stuck[1]}</div> : null}
      {selectedHarness.readinessDetail ? <p className="nx-desk-muted">{selectedHarness.readinessDetail}</p> : null}
      {said}
      <Facts rows={[
        ["On this PC", own ? "Built into Neyvia" : selectedHarness.installed ? `Yes${selectedHarness.version ? `, ${selectedHarness.version}` : ""}` : "No"],
        ["Signed in", own ? "Uses the AI you connect" : selectedHarness.authenticatedLive === true ? "Yes" : selectedHarness.authenticatedLive === null ? "Depends on the model" : "Not checked"],
        ["Models", own ? "" : String(selectedHarness.modelPolicy || "").replace(/[_-]+/g, " ")],
        ["Runs that finished", telemetry.completionRate === null ? "" : `${telemetry.completionRate}% of the last ${telemetry.sampleSize}`],
        ["Usual wait to start", telemetry.medianQueueMs === null ? "" : durationLabel(telemetry.medianQueueMs)],
        ["Usual time to finish", telemetry.medianExecutionMs === null ? "" : durationLabel(telemetry.medianExecutionMs)],
        ["Licence", selectedHarness.licenseId || ""],
      ]} />
      {inspection ? <Section title={inspection.ready ? "Ready to run" : "Something is missing"}>
        {list(inspection.checks).map(check => <Row key={check.key} title={check.detail || check.key} meta={String(check.status || "").replace(/[_-]+/g, " ")} />)}
      </Section> : null}
      {proxy ? <Section title="Other models through CLIProxyAPI" action={<Button size="sm" icon={RefreshCw} loading={cliProxyBusy} disabled={!proxy.installed} onClick={() => void manageCliProxy(proxy.serviceRunning ? "restart" : "start")}>{proxy.serviceRunning ? "Restart it" : "Start it"}</Button>}>
        <Facts rows={[["State", proxy.ready ? "Connected" : proxy.serviceRunning ? "Running, no account yet" : "Stopped"], ["Address", proxy.recommendedBaseUrl], ["Models", proxy.modelCount || 0], ["In the way", proxy.ready ? "" : proxy.blocker]]} />
        <div className="neyvia-harnesses__line">
          {!proxy.ready && proxy.installed ? <Button icon={ShieldCheck} disabled={cliProxyBusy} onClick={() => void manageCliProxy("connect-codex")}>Use your Codex sign-in</Button> : null}
          {proxy.serviceRunning ? <Button icon={Square} disabled={cliProxyBusy} onClick={() => void manageCliProxy("stop")}>Stop it</Button> : null}
        </div>
        <p className="nx-desk-muted">This pays for the model through that account. It does not sign you in to Claude.</p>
      </Section> : null}
      {!own && list(selectedHarness.capabilities).length ? <Fold label="What it can do"><Facts rows={list(selectedHarness.capabilities).map(item => [item.label, !item.support || item.support === "native" ? "Yes" : String(item.support).replace(/[_-]+/g, " ")])} /></Fold> : null}
      {extensions.length ? <Fold label={`Add-ons (${extensions.length})`}>{extensions.map(item => <Row key={item.id} title={item.label} line={item.description} meta={readinessLabel(item.readiness)} actions={<a className="nx-desk-link" href={item.docsUrl} rel="noreferrer" target="_blank">Its page</a>} />)}</Fold> : null}
      {selectedHarness.docsUrl ? <a className="nx-desk-link" href={selectedHarness.docsUrl} rel="noreferrer" target="_blank">Its own manual</a> : null}
    </>
  ) : null;

  const routePage = (
    <>
      <div className="neyvia-harnesses__line">{programs}</div>
      <div className="nx-desk-form">
        {profiles.length > 1 ? field("Saved choice", <select className="nx-input" value={profileDraft.id} onChange={event => { const value = profiles.find(item => item.id === event.target.value); if (value) setProfileDraft({ ...emptyProfile(selectedHarness.harnessId), ...value }); }}>{profiles.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select>) : null}
        {field("Name of this choice", <input className="nx-input" onChange={set("label")} value={profileDraft.label} />)}
        {field("Model", <input className="nx-input" onChange={set("model")} placeholder={selectedHarness?.defaultModel} value={profileDraft.model} />)}
        {kimi || claude ? field(kimi ? "Model for everyday work" : "Small model", <input className="nx-input" onChange={set("smallModel")} placeholder={kimi ? "k3-256k" : "haiku"} value={profileDraft.smallModel} />) : null}
        {field("How it signs in", <select className="nx-input" value={profileDraft.compatibilityMode} onChange={event => {
          const compatibilityMode = event.target.value;
          setProfileDraft(current => ({ ...current, compatibilityMode, ...(claude && compatibilityMode === "cliproxy" ? { baseUrl: current.baseUrl || "http://127.0.0.1:8317", credentialEnv: current.credentialEnv || "CLIPROXY_API_KEY" } : {}) }));
        }}>
          {(claude ? [["native", "Your Claude account"], ["api-key", "An Anthropic key"], ["cliproxy", "CLIProxyAPI, for other models"], ["anthropic-gateway", "A gateway that speaks Anthropic"], ["aws-bedrock", "Amazon Bedrock"], ["google-vertex", "Google Vertex AI"]]
            : [["native", "Its own sign-in"], ["api-key", "A key"], ["xai-native", "Your xAI account"], ["openai-compatible", "A service that speaks OpenAI"], ["local-proxy", "A proxy on this PC"]]).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>)}
        {claude && profileDraft.compatibilityMode === "anthropic-gateway" ? <p className="nx-desk-problem"><TriangleAlert size={14} aria-hidden="true" /><span>Sending a personal Claude subscription through a gateway can break Anthropic's terms and put that account at risk. Use a key or a gateway your company approved.</span></p> : null}
        {claude && profileDraft.compatibilityMode === "cliproxy" ? <p className="nx-desk-muted">The provider signed in to CLIProxyAPI pays for the model. Your Claude account is not used.</p> : null}
        {kimi ? <p className="nx-desk-muted">Kimi signs in with <code>kimi login</code>. With your own key, use the exact model name its service knows.</p> : null}
        {field("Address of the service", <input className="nx-input" onChange={set("baseUrl")} placeholder="https://…" value={profileDraft.baseUrl} />, "Only for a gateway or a proxy")}
        {field("Where the key is", <input className="nx-input" onChange={event => setProfileDraft(current => ({ ...current, credentialEnv: event.target.value.toUpperCase() }))} placeholder="PROVIDER_API_KEY" value={profileDraft.credentialEnv} />, `The name of the ${pcSystem() === "windows" ? "Windows " : "environment "}variable that holds it. The key itself is never kept here.`)}
        <div><Button variant="primary" icon={Save} onClick={() => void saveProfile()}>Save</Button></div>
        {said}
      </div>
    </>
  );

  const instructionsPage = (
    <div className="nx-desk-form is-wide">
      {field("File", <select className="nx-input" value={instructionPath} onChange={event => { setInstructionPath(event.target.value); void loadInstruction(event.target.value); }}>
        {[...new Set(["AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", ...instructions.map(item => item.path)])].map(path => <option key={path} value={path}>{path}</option>)}
      </select>)}
      <textarea aria-label="Harness instruction content" className="nx-input" onChange={event => setInstructionContent(event.target.value)} rows={16} value={instructionContent} />
      <div className="neyvia-harnesses__line"><Button variant="primary" icon={Save} onClick={() => void saveInstruction()}>Save</Button>{instructionStatus ? <span className="nx-desk-muted" role="status">{instructionStatus}</span> : null}</div>
    </div>
  );

  const comparePage = (
    <>
      <p className="nx-desk-copy">{comparison?.leader?.status === "measured-leader" ? `${comparisonLeader?.label || "One program"} got everything right.` : htmlBenchmarkLeader ? `${htmlBenchmarkLeader.harness} with ${htmlBenchmarkLeader.model} built the best page.` : comparisonLoading ? "Reading the results" : "No program is clearly ahead yet."}</p>
      {comparisonError ? <p className="nx-desk-muted"><ErrorNotice error={comparisonError} /></p> : null}
      {comparisonRows.length ? <Section title="The same questions for each" count={comparisonRows.length}>
        {comparisonRows.map(row => {
          const missed = [["right answers", row.correctnessRate], ["finished", row.completionRate], ["kept its proof", row.receiptCoverage], ["used the model asked for", row.routeIntegrity], ["changed nothing", row.readOnlyCoverage]].filter(([, value]) => value !== 100).map(([label]) => label);
          const run = jobs.find(job => job.harnessId === row.harnessId && TERMINAL_STATUSES.has(job.status));
          return <Row key={row.harnessId} title={row.label} line={[list(row.models).join(", "), `${durationLabel(row.medianExecutionMs)} as a rule`, missed.length ? failureReasons.get(row.harnessId) || `Not every time: ${missed.join(", ")}` : ""].filter(Boolean).join(", ")} meta={missed.length ? "not all" : "all right"} onOpen={run ? () => openRun(run.id) : undefined} />;
        })}
      </Section> : null}
      {list(htmlBenchmark?.attempts).length ? <Section title="The same small website, built by each">
        {list(htmlBenchmark.attempts).map(attempt => <Row key={attempt.id} title={attempt.harness} line={`${attempt.model}, ${durationLabel(attempt.elapsedMs)}${attempt.status === "completed" ? "" : attempt.artifact ? ", ran out of time with a page made" : ", did not work"}`} meta={`${attempt.score?.score ?? 0} of 100`} />)}
      </Section> : null}
      <p className="nx-desk-muted">{[excludedComparisonRows.length ? `${excludedComparisonRows.length} left out, because they could not run the same way.` : "", comparison?.limitations?.[0] || ""].filter(Boolean).join(" ")}</p>
    </>
  );

  const pages = {
    run: runPage, program: programPage, route: routePage, instructions: instructionsPage, compare: comparePage,
    signin: <div className="nx-cn-keys"><NeyviaProviderAuthQueue callBackend={callBackend} /></div>,
    batch: <><div className="neyvia-harnesses__line">{programs}</div><NeyviaHarnessBatches callBackend={callBackend} workspacePath={workspacePath} harness={selectedHarness} profile={profileDraft} onInspectJob={async id => {
      try {
        const job = await callBackend("get_harness_job_command", { jobId: id });
        setJobs(current => [job, ...current.filter(item => item.id !== id)]);
        openRun(id);
      } catch (error) { setNotice(<ErrorNotice error={`This result could not be read: ${errorMessage(error)}`} />); }
    }} />{said}</>,
  };
  const title = part === "run" ? (selectedJob ? programName(selectedJob.harnessId, selectedJob.harnessLabel) : "New task") : PARTS.find(row => row.id === part)?.title;

  return (
    <AppFrame label="Harnesses" showing={showing} onBack={() => setShowing("list")} listLabel="Runs and set-up" title={title} status={part === "run" && selectedJob ? receiptView.label : null}
      data-catalog-state={catalogLoading ? "loading" : selectedHarness ? "ready" : "unavailable"} data-harnesses-surface="true"
      menu={<Menu label="More for harnesses" items={[
        { id: "read", label: "Read it again", icon: RefreshCw, onSelect: () => { void refreshCatalog(); void refreshConnected(); void refreshJobs(); if (comparisonOpened) void refreshComparison(); } }]} />}
      list={<>
        <Section title="Runs" className="neyvia-harnesses__jobs" action={selectedJob ? <Button size="sm" icon={Plus} onClick={() => openRun("new")}>New</Button> : null}>
          {jobs.length ? receiptView.rows.map(({ job, label }) => <Row key={job.id} data-status={job.status} title={job.promptPreview || "A task without words"} line={runLine(job)} meta={job.status === "completed" ? null : label} tone={job.status === "blocked" ? "needs" : job.status === "failed" ? "error" : job.status === "running" ? "running" : ""} current={part === "run" && job.id === selectedJob?.id} onOpen={() => openRun(job.id)} />)
            : <Row title="New task" line="Runs you start stay here" current={part === "run"} onOpen={() => openRun("new")} />}
        </Section>
        <Section title="Set up">
          {PARTS.map(row => <Row key={row.id} title={row.title} line={row.line} current={part === row.id} onOpen={() => go(row.id)} />)}
        </Section>
      </>}>
      <div className="nx-desk-page">
        {!catalog && part !== "signin" && !selectedJob ? <Loading what="the programs on this PC" error={catalogError || (catalogLoading ? "" : "No program answered.")} reload={() => void refreshCatalog()} /> : pages[part]}
      </div>
    </AppFrame>
  );
}
