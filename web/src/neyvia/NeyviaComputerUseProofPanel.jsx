import { useEffect, useMemo, useState } from "react";
import { callPcHost, PC_OFFLINE_MESSAGE, usePcHostStatus } from "./neyviaPcHost.js";
import { Facts, Problem } from "./next/NxDesk.jsx";
import { FolderOpen } from "lucide-react";
import { Fold, Row, Section } from "./next/NxPage.jsx";
import { ErrorSummary } from "./next/NxErrorNotice.jsx";
import { parentOf } from "./next/nxDocsApi.js";
import { os } from "./next/nxOsStore.js";
import { Button } from "./next/nxPrimitives.jsx";

const FLOW_OPTIONS = Object.freeze([
  { id: "login_session", label: "Signing in", detail: "Opens the sign-in page and presses one thing. No password is kept." },
  { id: "library_or_preview", label: "Opening one screen", detail: "Opens the Library or a preview and checks that it shows." },
  { id: "product_mode_switch", label: "Switching between chat and teams", detail: "Goes there and back, and checks nothing is lost." },
  { id: "harnesses_surface", label: "Opening Harnesses", detail: "Opens it and checks its buttons are there." },
  { id: "surface_navigation", label: "Moving around", detail: "Presses each main place in the sidebar." },
  { id: "control_room", label: "The control room", detail: "Signs in and checks the control room is all there." },
]);

// Computer use runs on the PC, so every call goes to the PC app.
const callNeyvia = callPcHost;

function defaultBaseUrl() {
  if (typeof window === "undefined") return "";
  return window.location.origin;
}

function displayNumber(value, suffix = "") {
  return Number.isFinite(Number(value)) ? `${Number(value)}${suffix}` : "";
}

export function NeyviaComputerUseProofPanel() {
  const [catalogState, setCatalogState] = useState("loading");
  const [twins, setTwins] = useState([]);
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [form, setForm] = useState({
    changeLabel: "Check from Lab",
    baseUrl: defaultBaseUrl(),
    flow: "login_session",
    baselineReceiptPath: "",
    approved: false,
  });

  const pc = usePcHostStatus();
  // A backend with no paired PC app runs the check on its own host.
  const pcOffline = pc.checked && pc.registered && !pc.online;

  const selectedFlow = useMemo(
    () => FLOW_OPTIONS.find(item => item.id === form.flow) || FLOW_OPTIONS[0],
    [form.flow],
  );

  const refreshTwins = async () => {
    setCatalogState("loading");
    setError("");
    try {
      const data = await callNeyvia("list_computer_use_twins_command", {});
      setTwins(Array.isArray(data?.specs) ? data.specs : []);
      setCatalogState("ready");
    } catch (nextError) {
      setTwins([]);
      setCatalogState("unavailable");
      // The offline banner already says why; do not repeat it as a second error.
      setError(nextError?.offline ? "" : nextError instanceof Error ? nextError.message : "The saved checks could not be read");
    }
  };

  // Load once the PC is known to be answering, and again when it comes back.
  useEffect(() => {
    if (pc.checked && (pc.online || !pc.registered)) void refreshTwins();
  }, [pc.checked, pc.online, pc.registered]);

  const runProof = async event => {
    event.preventDefault();
    if (!form.approved || running || pcOffline) return;
    setRunning(true);
    setError("");
    setResult(null);
    try {
      const data = await callNeyvia("verify_computer_use_change_command", {
        approved: true,
        changeLabel: form.changeLabel.trim(),
        name: form.changeLabel.trim(),
        mode: "live",
        baseUrl: form.baseUrl.trim(),
        flows: [form.flow],
        repetitions: 1,
        baselineReceiptPath: form.baselineReceiptPath.trim(),
        thresholds: {
          requireLiveProof: true,
          minimumFlowSuccessRate: 1,
          minimumDeterministicAgreement: 1,
          maximumCompactReceiptBytes: 256000,
        },
        metadata: {
          requestedFrom: "neyvia.lab",
          boundedFlow: form.flow,
        },
      });
      setResult(data);
      await refreshTwins();
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "The check could not run");
    } finally {
      setRunning(false);
    }
  };

  const flows = Array.isArray(result?.flows) ? result.flows : [];
  const flowName = id => FLOW_OPTIONS.find(item => item.id === id)?.label || String(id || "One thing").replace(/_/g, " ");
  const passed = result ? ["passed", "ok", "success", "completed"].includes(String(result.status)) || (flows.length > 0 && flows.every(flow => flow.pass || flow.status === "passed")) : false;
  // The browser that does the pressing is not installed: nothing was pressed, so there is nothing to measure.
  const notInstalled = flows.length > 0 && flows.every(flow => /No module named|ModuleNotFoundError|ImportError|Executable doesn.t exist|playwright install/i.test(String(flow.reason || flow.error || "")));
  const set = (key, value) => setForm(current => ({ ...current, [key]: value }));

  return (
    <section aria-label="Computer use" className="nx-desk-group" data-neyvia-cu-proof="true">
      {pcOffline ? <p className="nx-desk-muted" data-pc-host-state="offline" role="alert">{pc.reason || PC_OFFLINE_MESSAGE} This check runs on your PC.</p>
        : pc.checked && pc.registered ? <p className="nx-desk-muted" data-pc-host-state="online" role="status">Runs on {pc.deviceName || "your PC"}, once, in Neyvia only.</p> : null}

      <form className="nx-desk-form" onSubmit={runProof}>
        <label className="nx-desk-field"><span>What to try</span>
          <select className="nx-input" onChange={event => set("flow", event.target.value)} value={form.flow}>
            {FLOW_OPTIONS.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
          </select>
          <small>{selectedFlow.detail}</small></label>
        <Fold label="More choices">
          <label className="nx-desk-field"><span>Name of this check</span><input className="nx-input" onChange={event => set("changeLabel", event.target.value)} required value={form.changeLabel} /></label>
          <label className="nx-desk-field"><span>Address of the app</span><input className="nx-input" inputMode="url" onChange={event => set("baseUrl", event.target.value)} required value={form.baseUrl} /></label>
          <label className="nx-desk-field"><span>Earlier result to compare with (optional)</span><input className="nx-input" onChange={event => set("baselineReceiptPath", event.target.value)} value={form.baselineReceiptPath} />
            <small>Without one, the result says whether it works, not whether it got faster.</small></label>
        </Fold>
        <label className="nx-desk-check"><input checked={form.approved} onChange={event => set("approved", event.target.checked)} type="checkbox" /><span>Let an agent press things in Neyvia, this once</span></label>
        <div><Button type="submit" variant="primary" loading={running} disabled={!form.approved || !form.changeLabel.trim() || !form.baseUrl.trim() || running || pcOffline}>Run the check</Button></div>
      </form>

      <div aria-live="polite" className="nx-desk-group">
        <Problem text={error} />
        {result && notInstalled ? <Section title="It could not start"><p className="nx-desk-copy">The part that presses buttons is not installed on this computer.</p></Section>
          : result ? <Section title={passed ? "It worked" : "It did not work"}>
          {flows.map((flow, index) => <Row data-flow-status={flow.status || "unknown"} key={`${flow.flow || "flow"}-${index}`} title={flowName(flow.flow)} line={flow.reason ? <ErrorSummary error={flow.reason} /> : ""}
            meta={flow.pass || flow.status === "passed" ? "Worked" : "Did not work"} tone={flow.pass || flow.status === "passed" ? "" : "needs"} />)}
          <Facts rows={[
            ["Really pressed", result.liveProof ? "yes" : "no, this was a replay"],
            ["Went through", displayNumber(Number(result.metrics?.flowSuccessRate) * 100, "%")],
            ["Same result each time", displayNumber(Number(result.metrics?.deterministicAgreement) * 100, "%")],
            ["Slowest step", displayNumber(result.metrics?.latency?.p95Ms, " ms")],
            ["Compared with earlier", result.comparison?.comparativeClaimAllowed ? "yes, with a real earlier run" : "no"],
          ]} />
          {result.receiptPath ? <div><Button icon={FolderOpen} onClick={() => os.openApp("files", "documents", parentOf(result.receiptPath))}>Show the file</Button></div> : null}
        </Section> : null}
      </div>

      {twins.length ? <Section title="Saved checks" count={twins.length}>
        {twins.slice(0, 6).map(twin => <Row key={twin.specId} title={twin.name || twin.specId} line={(twin.flows || []).map(flowName).join(", ")} />)}
      </Section> : catalogState === "unavailable" && !error && !pcOffline ? <p className="nx-desk-muted">The saved checks could not be read.</p> : null}
    </section>
  );
}
