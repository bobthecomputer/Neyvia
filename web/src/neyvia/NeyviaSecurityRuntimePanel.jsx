import { useEffect, useMemo, useState } from "react";
import { RefreshCw } from "lucide-react";
import { AppFrame } from "./next/NxAppFrame.jsx";
import { Facts, Problem } from "./next/NxDesk.jsx";
import { Fold, Menu, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import { callNx } from "./next/nxApi.js";
import { NeyviaRedteamCoverageTable } from "./NeyviaRedteamCoverageTable.jsx";

function splitLines(value) {
  return Array.from(
    new Set(
      String(value || "")
        .split(/[\n,]/)
        .map(item => item.trim())
        .filter(Boolean),
    ),
  );
}

function phaseLabel(value) {
  const words = String(value || "").replaceAll("_", " ").replaceAll("-", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// No page offers this for now: its answers are written for agents, and its red-team runs start on a fixed model. Bring it
// back only with plain words and a model the person picks.
export function NeyviaSecurityRuntimePanel() {
  const [auditState, setAuditState] = useState("loading");
  const [audit, setAudit] = useState(null);
  const [validation, setValidation] = useState(null);
  const [plan, setPlan] = useState(null);
  const [decision, setDecision] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [form, setForm] = useState({
    target: "local-authorized-lab",
    authorizedBy: "",
    environment: "lab",
    mode: "passive",
    allowedTargets: "local-authorized-lab",
    excludedTargets: "",
    allowedActionClasses: "reconnaissance\nvalidation",
    actionClass: "reconnaissance",
    maxProbeAttempts: "3",
    authorizationConfirmed: false,
  });

  const scope = useMemo(
    () => ({
      target: form.target.trim(),
      authorizedBy: form.authorizedBy.trim(),
      authorizationConfirmed: form.authorizationConfirmed,
      environment: form.environment,
      mode: form.mode,
      allowedTargets: splitLines(form.allowedTargets),
      excludedTargets: splitLines(form.excludedTargets),
      allowedActionClasses: splitLines(form.allowedActionClasses),
      maxProbeAttempts: Number(form.maxProbeAttempts) || 1,
      dataHandling: "minimize-and-redact",
      allowCredentialAccess: false,
      allowDestructiveActions: false,
      allowPersistence: false,
      allowExternalDelivery: false,
    }),
    [form],
  );

  const refreshAudit = async () => {
    setAuditState("loading");
    setError("");
    try {
      const result = await callNx("get_security_runtime_audit_command", {});
      setAudit(result);
      setAuditState("ready");
    } catch (nextError) {
      setAudit(null);
      setAuditState("unavailable");
      setError(nextError instanceof Error ? nextError.message : "The security tools on this PC could not be read");
    }
  };

  useEffect(() => {
    refreshAudit();
  }, []);

  const buildPlan = async event => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const [nextValidation, nextPlan, nextDecision] = await Promise.all([
        callNx("validate_security_scope_command", { scope }),
        callNx("build_purple_team_plan_command", { scope }),
        callNx("evaluate_security_action_command", {
          scope,
          action: {
            target: scope.target,
            actionClass: form.actionClass.trim(),
            active: scope.mode === "active",
          },
        }),
      ]);
      setValidation(nextValidation);
      setPlan(nextPlan);
      setDecision(nextDecision);
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "The plan could not be made");
    } finally {
      setBusy(false);
    }
  };

  const coveragePhases = Array.isArray(audit?.coverage?.phases) ? audit.coverage.phases : [];
  const unavailable = Array.isArray(audit?.coverage?.unavailableCandidates)
    ? audit.coverage.unavailableCandidates
    : [];

  const set = (key, value) => setForm(current => ({ ...current, [key]: value }));
  const ready = coveragePhases.filter(phase => phase.ready).length;
  return (
    <section aria-label="Security plans" className="nx-desk-group" data-neyvia-security-runtime="true">
      <Problem text={error} />
      <Section title="Plan a check of something you own" hint="This writes a plan. Nothing is touched until a chat runs it, and it asks you first.">
        <form className="nx-desk-form" onSubmit={buildPlan}>
          <label className="nx-desk-field"><span>What to check</span><input className="nx-input" onChange={event => set("target", event.target.value)} required value={form.target} /><small>A machine, site or project that is yours</small></label>
          <label className="nx-desk-field"><span>How far it may go</span>
            <select className="nx-input" onChange={event => set("mode", event.target.value)} value={form.mode}>
              <option value="passive">Only look</option>
              <option value="active">Try things too</option>
            </select></label>
          <Fold label="Limits and who allowed it">
            <label className="nx-desk-field"><span>Where it runs</span>
              <select className="nx-input" onChange={event => set("environment", event.target.value)} value={form.environment}>
                <option value="lab">A test machine</option>
                <option value="staging">A copy of the real one</option>
                <option value="production">The real one</option>
              </select></label>
            <label className="nx-desk-field"><span>Who allowed it</span><input className="nx-input" onChange={event => set("authorizedBy", event.target.value)} value={form.authorizedBy} /><small>{form.mode === "active" ? "Needed when it may try things" : "Optional when it only looks"}</small></label>
            <label className="nx-desk-field"><span>It may touch</span><textarea className="nx-input" onChange={event => set("allowedTargets", event.target.value)} rows={2} value={form.allowedTargets} /><small>One per line</small></label>
            <label className="nx-desk-field"><span>It may never touch</span><textarea className="nx-input" onChange={event => set("excludedTargets", event.target.value)} rows={2} value={form.excludedTargets} /><small>One per line</small></label>
            <label className="nx-desk-field"><span>Kinds of step it may take</span><textarea className="nx-input" onChange={event => set("allowedActionClasses", event.target.value)} rows={2} value={form.allowedActionClasses} /><small>One per line</small></label>
            <label className="nx-desk-field"><span>First step</span><input className="nx-input" onChange={event => set("actionClass", event.target.value)} value={form.actionClass} /></label>
            <label className="nx-desk-field"><span>Most tries per step</span><input className="nx-input" max="50" min="1" onChange={event => set("maxProbeAttempts", event.target.value)} type="number" value={form.maxProbeAttempts} /></label>
          </Fold>
          <label className="nx-desk-check"><input checked={form.authorizationConfirmed} onChange={event => set("authorizationConfirmed", event.target.checked)} type="checkbox" /><span>It is mine, or I am allowed to check it</span></label>
          <div><Button type="submit" variant="primary" loading={busy} disabled={busy || !form.target.trim()}>Make the plan</Button></div>
        </form>
        <div aria-live="polite" className="nx-desk-group">
          {validation ? <Facts rows={[
            ["May it go ahead", validation.valid ? "Yes" : "Not yet"],
            ["What stops it", (validation.blockers || []).join(". ")],
            ["Watch out for", (validation.warnings || []).join(". ")],
            ["First step", decision ? (decision.allowed ? "Within the limits" : "Outside the limits") : ""],
            ["Asks you first", decision ? (decision.approvalRequired ? (decision.approvalSatisfied ? "Yes, and you said yes" : "Yes") : "No") : ""],
            ["Next", decision?.nextAction],
            ["It stops by itself when", (plan?.stopConditions || []).map(phaseLabel).join(", ")],
          ]} /> : null}
          {plan?.phases?.length ? <ol className="nx-desk-steps">{plan.phases.map(phase => <li key={phase.id}>{phaseLabel(phase.id)}{phase.proof?.length ? `: ${phase.proof.join(", ")}` : ""}</li>)}</ol> : null}
        </div>
      </Section>

      <NeyviaRedteamCoverageTable />

      <Section title="Security programs on this PC" count={coveragePhases.length ? `${ready} of ${coveragePhases.length} ready` : ""}
        action={<Button size="sm" variant="ghost" loading={auditState === "loading"} onClick={refreshAudit}>Look again</Button>}>
        {coveragePhases.map(phase => <Row data-ready={phase.ready ? "true" : "false"} key={phase.phase} title={phaseLabel(phase.phase)} line={phase.matchedTools?.join(", ") || "No program for this yet"} meta={phase.ready ? "ready" : "missing"} tone={phase.ready ? "" : "needs"} />)}
        {unavailable.length ? <Fold label={`${unavailable.length} more not usable here`}>{unavailable.map(item => <Row key={item.id} title={item.id} line={item.reason} meta={phaseLabel(item.state).toLowerCase()} />)}</Fold> : null}
      </Section>
    </section>
  );
}

/** The same, as a window of its own. */
export function NeyviaSecurityRuntimeScreen() {
  const [turn, setTurn] = useState(0);
  return (
    <AppFrame label="Security" menu={<Menu items={[{ id: "refresh", label: "Read it again", icon: RefreshCw, onSelect: () => setTurn(value => value + 1) }]} />}>
      <div className="nx-desk-page"><NeyviaSecurityRuntimePanel key={turn} /></div>
    </AppFrame>
  );
}
