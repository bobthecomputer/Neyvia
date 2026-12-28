import { callNx } from "./next/nxApi.js";
import { useEffect, useState } from "react";
import { Play } from "lucide-react";
import { Problem } from "./next/NxDesk.jsx";
import { Fold, Row, Section } from "./next/NxPage.jsx";
import { Button } from "./next/nxPrimitives.jsx";
import {
  buildBenchmarkResultPayload,
  canConcludeExperiment,
  canSubmitBenchmarkResult,
} from "./neyviaEcosystemActionModel.js";
import { NeyviaComputerUseProofPanel } from "./NeyviaComputerUseProofPanel.jsx";
import { NeyviaAuthoredToolPanel } from "./NeyviaAuthoredToolPanel.jsx";
import { NeyviaMcpBrokerPanel } from "./NeyviaMcpBrokerPanel.jsx";

function asList(value) {
  return Array.isArray(value) ? value : [];
}

function parseSubjects(value) {
  return Array.from(
    new Set(
      String(value || "")
        .split(/[\n,]/)
        .map(item => item.trim())
        .filter(Boolean),
    ),
  ).map(subjectId => ({ subjectId }));
}

/** One part of the Lab. The Lab's own list chooses it and its menu asks for a fresh read (`reload` goes up). */
export function NeyviaLabEvidencePanel({ onRequestAction, tab = "experiments", reload = 0 }) {
  const [experiments, setExperiments] = useState([]);
  const [benchmarks, setBenchmarks] = useState([]);
  const [state, setState] = useState("loading");
  const [error, setError] = useState("");
  const [experimentForm, setExperimentForm] = useState({
    title: "",
    hypothesis: "",
    lifetime: "session",
    authorizationContext: "",
  });
  const [benchmarkForm, setBenchmarkForm] = useState({
    task: "",
    subjects: "Neyvia\nCodex",
    maxTurns: "20",
    maxMinutes: "30",
  });
  const [selectedExperiment, setSelectedExperiment] = useState("");
  const [actionTier, setActionTier] = useState("observe");
  const [actionTarget, setActionTarget] = useState("");
  const [actionPlan, setActionPlan] = useState(null);
  const [observation, setObservation] = useState("");
  const [verdict, setVerdict] = useState("");
  const [selectedBenchmark, setSelectedBenchmark] = useState("");
  const [resultForm, setResultForm] = useState({
    subjectId: "",
    success: "not-reported",
    comparableContext: true,
    budgetExceeded: false,
    measuredFacts: "",
  });

  const refresh = async () => {
    setState("loading");
    setError("");
    try {
      const [experimentData, benchmarkData] = await Promise.all([
        callNx("get_experimental_systems_command"),
        callNx("get_deep_benchmark_lab_command"),
      ]);
      const experimentRows = asList(experimentData.experiments);
      setExperiments(experimentRows);
      setBenchmarks(asList(benchmarkData.runs));
      setSelectedExperiment(current => current || experimentRows[0]?.experimentId || "");
      setSelectedBenchmark(current => current || benchmarkData.runs?.[0]?.runId || "");
      setState("ready");
    } catch (nextError) {
      setState("unavailable");
      const detail = nextError instanceof Error ? nextError.message : "";
      setError(/login|sign.?in|unauthor/i.test(detail)
        ? "Sign in to use experiments and comparisons."
        : "Experiments and comparisons could not be read.");
    }
  };

  useEffect(() => {
    refresh();
  }, [reload]);

  const createExperiment = async event => {
    event.preventDefault();
    setError("");
    try {
      const created = await callNx("create_experimental_system_command", {
        title: experimentForm.title,
        hypothesis: experimentForm.hypothesis,
        lifetime: { kind: experimentForm.lifetime },
        authorizationContext: experimentForm.authorizationContext,
      });
      setSelectedExperiment(created.experimentId);
      setExperimentForm({ title: "", hypothesis: "", lifetime: "session", authorizationContext: "" });
      await refresh();
      onRequestAction?.("neyvia:lab:experiment-created", { experimentId: created.experimentId });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Experiment could not be created");
    }
  };

  const planAction = async event => {
    event.preventDefault();
    setError("");
    setActionPlan(null);
    try {
      const plan = await callNx("plan_experimental_system_action_command", {
        experimentId: selectedExperiment,
        tier: actionTier,
        target: actionTarget,
      });
      setActionPlan(plan);
      onRequestAction?.("neyvia:lab:experiment-action-planned", {
        experimentId: selectedExperiment,
        tier: actionTier,
      });
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Action could not be planned");
    }
  };

  const createBenchmark = async event => {
    event.preventDefault();
    setError("");
    try {
      await callNx("create_deep_benchmark_run_command", {
        subjects: parseSubjects(benchmarkForm.subjects),
        taskContract: { task: benchmarkForm.task, contextState: "comparable" },
        budget: {
          maxTurns: Number(benchmarkForm.maxTurns),
          maxMinutes: Number(benchmarkForm.maxMinutes),
        },
      });
      setBenchmarkForm(current => ({ ...current, task: "" }));
      await refresh();
      onRequestAction?.("neyvia:lab:benchmark-created", {});
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Benchmark could not be created");
    }
  };

  const recordObservation = async event => {
    event.preventDefault();
    setError("");
    try {
      await callNx("record_experimental_observation_command", {
        experimentId: selectedExperiment,
        observation,
        kind: "measurement",
      });
      setObservation("");
      await refresh();
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Observation could not be recorded");
    }
  };

  const concludeExperiment = async () => {
    const experiment = experiments.find(item => item.experimentId === selectedExperiment);
    if (!canConcludeExperiment(experiment, verdict)) return;
    setError("");
    try {
      await callNx("conclude_experimental_system_command", {
        experimentId: selectedExperiment,
        verdict,
      });
      setVerdict("");
      await refresh();
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Experiment could not be concluded");
    }
  };

  const selectedRun = benchmarks.find(item => item.runId === selectedBenchmark) || null;

  const recordBenchmarkResult = async event => {
    event.preventDefault();
    if (!canSubmitBenchmarkResult(selectedRun, resultForm)) return;
    setError("");
    try {
      await callNx("record_deep_benchmark_result_command", {
        runId: selectedRun.runId,
        result: buildBenchmarkResultPayload(resultForm),
      });
      setResultForm(current => ({ ...current, measuredFacts: "" }));
      await refresh();
    } catch (nextError) {
      setError(nextError instanceof Error ? nextError.message : "Benchmark result could not be recorded");
    }
  };

  const experiment = experiments.find(item => item.experimentId === selectedExperiment) || null;
  const set = (change, key, event) => change(current => ({ ...current, [key]: event.target.value }));

  return (
    <section className="nx-desk-group" data-neyvia-lab-evidence="true">
      <Problem text={error} />
      {tab === "experiments" ? (
        <>
          {experiments.length ? <Section title="Experiments" count={experiments.length}>
            {experiments.map(item => <Row key={item.experimentId} title={item.title} line={item.hypothesis} current={item.experimentId === selectedExperiment}
              meta={item.journal?.length ? `${item.journal.length} seen` : String(item.state || "").replace(/_/g, " ")} onOpen={() => setSelectedExperiment(item.experimentId)} />)}
          </Section> : state === "ready" ? <p className="nx-desk-muted">No experiment yet. Write down one idea and what you expect to happen.</p> : null}

          {experiment ? <>
            <form className="nx-desk-form" onSubmit={event => { event.preventDefault(); void recordObservation(event); }}>
              <label className="nx-desk-field"><span>What did you see?</span><textarea className="nx-input" onChange={event => setObservation(event.target.value)} rows={3} value={observation} /></label>
              <div><Button type="submit" disabled={!observation.trim()}>Keep what I saw</Button></div>
            </form>
            <Fold label="Plan the next step">
              <form className="nx-desk-form" onSubmit={planAction}>
                <label className="nx-desk-field"><span>What it may do</span>
                  <select className="nx-input" onChange={event => setActionTier(event.target.value)} value={actionTier}>
                    <option value="observe">Only look</option>
                    <option value="simulate">Try it without touching anything</option>
                    <option value="act">Do it for real, asking you each time</option>
                  </select>
                </label>
                <label className="nx-desk-field"><span>On which device or service{actionTier === "act" ? "" : <small> optional</small>}</span><input className="nx-input" onChange={event => setActionTarget(event.target.value)} value={actionTarget} /></label>
                <div><Button type="submit" icon={Play}>Write the plan, run nothing</Button></div>
                {actionPlan ? <p className="nx-desk-muted" data-action-tier={actionPlan.tier} role="status">{actionPlan.executable ? "Planned. A tool on this PC can do it." : "Planned. No tool on this PC can do it yet."} {actionPlan.approval ? `Approval: ${String(actionPlan.approval).replace(/[_-]+/g, " ")}.` : ""}</p> : null}
              </form>
            </Fold>
            <Fold label="Close this experiment">
              <div className="nx-desk-form">
                <label className="nx-desk-field"><span>What did it show?</span><textarea className="nx-input" onChange={event => setVerdict(event.target.value)} rows={3} value={verdict} /><small>One that did not work is kept too.</small></label>
                <div><Button disabled={!canConcludeExperiment(experiment, verdict)} onClick={concludeExperiment}>Close it</Button></div>
              </div>
            </Fold>
          </> : null}

          <Fold label="New experiment" open={state === "ready" && !experiments.length}>
            <form className="nx-desk-form" onSubmit={createExperiment}>
              <label className="nx-desk-field"><span>Name</span><input className="nx-input" onChange={event => set(setExperimentForm, "title", event)} required value={experimentForm.title} /></label>
              <label className="nx-desk-field"><span>What you expect to happen</span><textarea className="nx-input" onChange={event => set(setExperimentForm, "hypothesis", event)} required rows={3} value={experimentForm.hypothesis} /></label>
              <label className="nx-desk-field"><span>Keep it open</span>
                <select className="nx-input" onChange={event => set(setExperimentForm, "lifetime", event)} value={experimentForm.lifetime}>
                  <option value="session">For this chat</option>
                  <option value="one-day">For a day</option>
                  <option value="until-concluded">Until I close it</option>
                </select>
              </label>
              <label className="nx-desk-field"><span>What you allow it to touch<small> only if it should act for real</small></span><input className="nx-input" onChange={event => set(setExperimentForm, "authorizationContext", event)} placeholder="A device or service of yours" value={experimentForm.authorizationContext} /></label>
              <div><Button type="submit" variant="primary">Start the experiment</Button></div>
            </form>
          </Fold>
        </>
      ) : tab === "benchmarks" ? (
        <>
          <p className="nx-desk-copy">Neyvia does not run the agents here. Set the task and the limits, run each agent yourself, then write down what happened.</p>
          {benchmarks.length ? <Section title="Comparisons" count={benchmarks.length}>
            {benchmarks.map(run => <Row key={run.runId} title={run.taskContract?.task || "A comparison without a task"} current={selectedBenchmark === run.runId}
              line={run.claim?.interpretation || (run.claim?.eligible ? "Fair to compare" : "Not all results are in yet")} meta={`${run.results?.length || 0} of ${run.subjects?.length || 0} results`}
              onOpen={() => {
                setSelectedBenchmark(run.runId);
                const first = run.subjects?.[0];
                setResultForm(current => ({ ...current, subjectId: String(typeof first === "object" ? first?.subjectId || "" : first || "") }));
              }} />)}
          </Section> : state === "ready" ? <p className="nx-desk-muted">No comparison yet.</p> : null}

          {selectedRun ? <Fold label="Write down a result">
            <form className="nx-desk-form" onSubmit={recordBenchmarkResult}>
              <label className="nx-desk-field"><span>Which agent</span>
                <select className="nx-input" onChange={event => set(setResultForm, "subjectId", event)} value={resultForm.subjectId}>
                  <option value="">Choose one</option>
                  {(selectedRun.subjects || []).map(subject => { const id = String(typeof subject === "object" ? subject.subjectId : subject); return <option key={id} value={id}>{id}</option>; })}
                </select>
              </label>
              <label className="nx-desk-field"><span>Did it work?</span>
                <select className="nx-input" onChange={event => set(setResultForm, "success", event)} value={resultForm.success}>
                  <option value="not-reported">It did not say</option>
                  <option value="true">Yes</option>
                  <option value="false">No</option>
                </select>
              </label>
              <label className="nx-desk-field"><span>What you measured</span><textarea className="nx-input" onChange={event => set(setResultForm, "measuredFacts", event)} rows={3} value={resultForm.measuredFacts} /></label>
              <div>
                <label className="nx-desk-check"><input checked={resultForm.comparableContext} onChange={event => setResultForm(current => ({ ...current, comparableContext: event.target.checked }))} type="checkbox" /> It started from the same place as the others</label>
                <label className="nx-desk-check"><input checked={resultForm.budgetExceeded} onChange={event => setResultForm(current => ({ ...current, budgetExceeded: event.target.checked }))} type="checkbox" /> It went over its limits</label>
              </div>
              <div><Button type="submit" disabled={!canSubmitBenchmarkResult(selectedRun, resultForm)}>Keep the result</Button></div>
            </form>
          </Fold> : null}

          <Fold label="New comparison" open={state === "ready" && !benchmarks.length}>
            <form className="nx-desk-form" onSubmit={createBenchmark}>
              <label className="nx-desk-field"><span>The task</span><textarea className="nx-input" onChange={event => set(setBenchmarkForm, "task", event)} required rows={3} value={benchmarkForm.task} /></label>
              <label className="nx-desk-field"><span>Agents</span><textarea className="nx-input" onChange={event => set(setBenchmarkForm, "subjects", event)} required rows={3} value={benchmarkForm.subjects} /><small>One per line</small></label>
              <label className="nx-desk-field"><span>Most turns each may take</span><input className="nx-input" min="1" onChange={event => set(setBenchmarkForm, "maxTurns", event)} type="number" value={benchmarkForm.maxTurns} /></label>
              <label className="nx-desk-field"><span>Most minutes each may take</span><input className="nx-input" min="1" onChange={event => set(setBenchmarkForm, "maxMinutes", event)} type="number" value={benchmarkForm.maxMinutes} /></label>
              <div><Button type="submit" variant="primary">Set it up</Button></div>
            </form>
          </Fold>
        </>
      ) : tab === "computer-use" ? <NeyviaComputerUseProofPanel key={reload} />
        : tab === "authored-tools" ? <NeyviaAuthoredToolPanel key={reload} />
          : <NeyviaMcpBrokerPanel key={reload} />}
    </section>
  );
}
