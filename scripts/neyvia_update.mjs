// Local operator tool; deliberately not a default agent capability or general shell.
// Usage: node scripts/neyvia_update.mjs status|build
// After inspecting the candidate: apply --stamp YYYYMMDD-HHMMSS --confirm "Switch to this previewed candidate"
import { pathToFileURL } from "node:url";

const origin = "http://127.0.0.1:47881";
const confirmation = "Switch to this previewed candidate";
const active = new Set(["starting", "freezing", "dependencies", "compiling", "checking", "switching", "waiting_turns", "rolling_back"]);

export function parseUpdateRequest(args) {
  const [action, ...options] = args;
  if (!["status", "build", "apply"].includes(action)) throw new Error("Use status, build, or apply. This tool only updates local Neyvia.");
  const fields = {};
  for (let i = 0; i < options.length; i += 2) {
    const key = options[i];
    if (!["--stamp", "--confirm"].includes(key) || !options[i + 1] || fields[key]) throw new Error("Unknown, missing, or repeated option.");
    fields[key] = options[i + 1];
  }
  if (action !== "apply" && options.length) throw new Error("Only apply accepts candidate confirmation.");
  if (action === "apply" && (!/^\d{8}-\d{6}$/.test(fields["--stamp"] || "") || fields["--confirm"] !== confirmation)) {
    throw new Error("Apply requires an exact candidate stamp and explicit preview confirmation; build never publishes automatically.");
  }
  return { action, payload: action === "apply" ? { stamp: fields["--stamp"], confirm: confirmation } : {} };
}

function summary(state) {
  const job = state.job || {};
  return { running: state.running, supported: state.supported, stage: job.stage, message: job.message,
    candidate: job.candidate, servingStamp: job.servingStamp, checkPassed: job.check?.ok,
    error: job.error, rollback: job.rollback, activeTurns: job.activeTurnPids?.length || 0 };
}

export async function runUpdate(args, report = value => console.log(JSON.stringify(value))) {
  // Validate before connecting. No custom host, path, arbitrary restart, or shared permission grant.
  const { action, payload } = parseUpdateRequest(args);
  const bootstrap = await fetch(`${origin}/api/auth/local-session`, {
    method: "POST", headers: { Origin: origin, "Content-Type": "application/json" }, body: "{}", signal: AbortSignal.timeout(15000),
  });
  if (!bootstrap.ok) throw new Error(`Local owner session refused: HTTP ${bootstrap.status}`);
  const cookie = bootstrap.headers.getSetCookie().map(value => value.split(";")[0]).join("; ");
  if (!cookie) throw new Error("Local owner session returned no cookie; app authentication is required.");
  const command = async (name, data = {}) => {
    const response = await fetch(`${origin}/api/backend`, { method: "POST",
      headers: { Origin: origin, Cookie: cookie, "Content-Type": "application/json" },
      // Switching verifies thousands of frozen files before launch; match the
      // supervisor's recovery window rather than abandoning it after 30 seconds.
      body: JSON.stringify({ command: `neyvia_update_${name}_command`, payload: data }), signal: AbortSignal.timeout(name === "switch" ? 420000 : 30000) });
    const body = await response.json();
    if (!response.ok || body.ok === false) throw new Error(body.error || `Update request refused: HTTP ${response.status}`);
    return body.data ?? body;
  };
  const initial = await command("status");
  if (action === "status") { report(summary(initial)); return initial; }
  if (action === "apply" && (initial.job?.stage !== "ready" || initial.job?.candidate?.stamp !== payload.stamp || !initial.job?.check?.ok)) {
    throw new Error("That exact candidate is not checked and ready. Build and inspect its preview first.");
  }
  await command(action === "apply" ? "switch" : "build", payload);
  let previous = "";
  for (;;) {
    const state = await command("status");
    const compact = summary(state);
    const signature = JSON.stringify(compact);
    if (signature !== previous) { report(compact); previous = signature; }
    // A switch launched inside a chat must not wait for its own turn to end.
    // The existing detached worker remains responsible for safe completion/rollback.
    if (state.job?.stage === "waiting_turns") {
      report({ pending: true, message: "Switch is queued until active turns finish. No running work was killed; use status after this turn." });
      return state;
    }
    if (!active.has(state.job?.stage)) {
      if (state.job?.stage === "failed") throw new Error(state.job.error || "Update failed; inspect its durable job receipt.");
      if (state.job?.stage !== (action === "build" ? "ready" : "switched")) throw new Error("Update did not reach its expected final stage.");
      return state;
    }
    await new Promise(resolve => setTimeout(resolve, 2500));
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  runUpdate(process.argv.slice(2)).catch(error => { console.error(error.message); process.exitCode = 1; });
}
