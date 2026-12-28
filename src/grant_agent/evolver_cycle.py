"""Bound existing frozen trials to recoverable private artifacts, never new judges.

This is instruction/recipe evolution, not weight training. The existing job and
engine own execution, budget accounting, evaluation and incumbent selection.
"""
from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path
import time

from .durability import atomic_write_json
from .harness_jobs import _exclusive_job_lock
from .state_recovery import read_saved


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _directory(root, request_id):
    from .neyvia_evolver import _request_id
    identity = hashlib.sha256(_request_id(request_id).encode()).hexdigest()
    directory = Path(root).resolve() / ".neyvia" / "rsi" / identity
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _domain(root, domain):
    from .neyvia_evolver import state
    rows = state(root, domain)["domains"]
    return rows[0] if rows else None


def _model_files(root):
    return {p.name for p in (Path(root) / ".neyvia/evolver-model-runs").glob("*.receipt.json")}


def begin(root, args):
    from .neyvia_evolver import RUN_DOMAINS, start
    if set(args) - {"domain", "requestId", "maxTrials"}:
        raise ValueError("Cycles accept only domain, requestId and maxTrials; judges remain frozen")
    domain, request_id = args.get("domain"), args.get("requestId")
    maximum = args.get("maxTrials", 1)
    if domain not in RUN_DOMAINS or type(maximum) is not int or not 1 <= maximum <= 2:
        raise ValueError("Choose a built-in domain and one or two trials")
    directory = _directory(root, request_id)
    path = directory / "cycle.json"
    intent = {"domain": domain, "maxTrials": maximum}
    with _exclusive_job_lock(path):
        if path.exists():
            prior = json.loads(path.read_text(encoding="utf-8"))
            if prior["intent"] != intent:
                raise ValueError("requestId already belongs to another RSI intent")
        else:
            try:
                current = _domain(root, domain)
            except ValueError as exc:
                if str(exc) != "Unknown Evolver domain":
                    raise
                current = None
            record = {"schema": "neyvia.evolver-cycle.v1", "requestId": request_id,
                      "intent": intent, "jobId": "rsi:" + hashlib.sha256(request_id.encode()).hexdigest(),
                      "state": "starting", "started": time.time(), "before": current,
                      "modelFilesBefore": sorted(_model_files(root)), "publicPromotion": False,
                      "learningBoundary": "frozen instruction/recipe evaluation; no model weight training or installed skill promotion"}
            atomic_write_json(path, record)
            try:
                job = start(root, {"domain": domain, "requestId": record["jobId"], "maxTrials": maximum})
                record.update(state=job["job"]["state"])
            except Exception as exc:
                # A failed admission remains inspectable and never erases budget.
                record.update(state="blocked", error=str(exc), finished=time.time())
            atomic_write_json(path, record)
    return inspect(root, request_id)


def _cost(root, before):
    names = sorted(_model_files(root) - set(before))
    calls = []
    totals = {}
    for name in names:
        path = Path(root) / ".neyvia/evolver-model-runs" / name
        receipt = json.loads(path.read_text(encoding="utf-8"))
        usage = receipt.get("usage") or {}
        for key, value in usage.items():
            if type(value) in {int, float}:
                totals[key] = totals.get(key, 0) + value
        calls.append({"path": str(path), "sha256": _digest(path), "model": receipt.get("model"),
                      "seconds": receipt.get("seconds"), "exitCode": receipt.get("exitCode"), "usage": usage})
    return {"providerCalls": len(calls), "usage": totals, "calls": calls,
            "boundary": "new completed CLI receipts since cycle admission; no monetary price inferred"}


def _package(root, directory, record, current, trials):
    from .evolver_core import EvolverEngine
    from .neyvia_evolver import _store
    engine = EvolverEngine(_store(root, record["intent"]["domain"]))
    engine._verify_frozen(record["intent"]["domain"])
    selected = current["incumbent"]
    genome = engine._genome(record["intent"]["domain"], selected)
    instructions = directory / "instructions.txt"
    instructions.write_text(genome["text"], encoding="utf-8", newline="\n")
    evidence = directory / "evaluation.json"
    atomic_write_json(evidence, {"manifestHash": current["manifest_hash"], "trials": trials,
                               "selectedGenome": selected, "publicPromotion": False})
    local_recipe = record["intent"]["domain"] == "manual_json_local_v1"
    tool = directory / "tool.json"
    atomic_write_json(tool, {"schema": "neyvia.private-tool-artifact.v1", "enabled": local_recipe and any(t["promoted"] for t in trials),
                            "operation": "neyvia.evolver.apply" if local_recipe else "neyvia.evolver.artifact",
                            "arguments": {"requestId": record["requestId"]}, "genome": selected,
                            "authority": "private workspace artifact only; existing tool grants still apply",
                            "boundary": "lossless manual transformation" if local_recipe else "exact evaluated instructions; does not execute arbitrary model-generated code"})
    # A private, offline report application: exact observations only, no scripts,
    # remote resources, synthesized scores, or claims of independent quality.
    chart = []
    for trial in trials:
        for stage in trial.get("stages", []):
            for objective, stats in stage["statistics"].items():
                chart.append(f"<tr><td>{html.escape(stage['panel'])}</td><td>{html.escape(objective)}</td>"
                             f"<td>{stats['incumbent_mean']:.6g}</td><td>{stats['candidate_mean']:.6g}</td></tr>")
    report = directory / "index.html"
    report.write_text("<!doctype html><meta charset='utf-8'><title>Private RSI evidence</title>"
                      "<style>body{font:16px system-ui;max-width:960px;margin:48px auto;padding:24px;color:#eee;background:#181a1e}"
                      "td,th{text-align:left;padding:10px}table{width:100%}a{color:#acd8ff}</style>"
                      f"<h1>{html.escape(record['intent']['domain'])}</h1><p>Selected local genome: {selected}</p>"
                      "<p>Frozen paired measurements. Not weight training, public release, or a Hermes superiority benchmark.</p>"
                      "<table><thead><tr><th>Panel</th><th>Objective</th><th>Incumbent</th><th>Candidate</th></tr></thead><tbody>"
                      + "".join(chart) + "</tbody></table><p><a href='evaluation.json'>Exact evidence</a> · "
                      "<a href='instructions.txt'>Selected instructions</a> · <a href='tool.json'>Private tool contract</a></p>", encoding="utf-8")
    files = [{"path": str(p.relative_to(Path(root).resolve())), "sha256": _digest(p)}
             for p in (instructions, evidence, tool, report)]
    manifest = directory / "artifact.json"
    atomic_write_json(manifest, {"schema": "neyvia.rsi-artifact.v1", "domain": record["intent"]["domain"],
                                "selectedGenome": selected, "files": files, "publicPromotion": False})
    return {"manifest": str(manifest.relative_to(Path(root).resolve())), "sha256": _digest(manifest), "files": files}


def inspect(root, request_id):
    from .neyvia_evolver import job
    directory = _directory(root, request_id)
    path = directory / "cycle.json"
    with _exclusive_job_lock(path):
        if not path.is_file():
            raise ValueError("Unknown RSI cycle")
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["state"] not in {"completed", "blocked"}:
            try:
                running = job(root, record["jobId"])["job"]
            except ValueError:
                # An admission interrupted before job creation must not retrigger
                # effects under a new identity or reset its baseline.
                record.update(state="blocked", error="Interrupted admission; no job exists. Inspect before using a new requestId.")
            else:
                record["state"] = running["state"]
                if running["state"] in {"completed", "failed"}:
                    _finish(root, directory, record, running)
            atomic_write_json(path, record)
    return {"ok": True, "cycle": record}


def _finish(root, directory, record, job):
    from .experience_learning import ExperienceStore
    from .improvement_lab import ImprovementLab
    try:
        current = _domain(root, record["intent"]["domain"])
        before = record["before"] or {}
        # A new version of the domain counts its trials from one again.
        counted = before.get("trials", 0) if before.get("manifest_hash") == current["manifest_hash"] else 0
        trials = [t for t in current["receipts"] if t["trial_number"] > counted]
        record.update(finished=time.time(), elapsedSeconds=time.time() - record["started"],
                      cost=_cost(root, record["modelFilesBefore"]),
                      trials=[{"trial": t["trial_number"], "candidate": t["candidate"], "state": t["state"], "retained": t["promoted"]} for t in trials],
                      decision="retain_candidate" if any(t["promoted"] for t in trials) else "retain_incumbent",
                      incumbent=current["incumbent"], remainingTrials=max(0, current["budget"]["max_trials"] - current["trials"]))
        if job["state"] == "failed" or not current["frozen_lock"]["ok"] or not trials or any(t["state"] == "blocked" for t in trials):
            record.update(state="blocked", error=job.get("error") or "No fresh, valid frozen evaluation; private application disabled")
            return
        record["artifact"] = _package(root, directory, record, current, trials)
        receipt = ImprovementLab(root).quality._receipt({"kind": "rsi_cycle", "requestId": record["requestId"],
                    "domain": current["id"], "manifestHash": current["manifest_hash"], "decision": record["decision"],
                    "trials": record["trials"], "artifact": record["artifact"], "cost": record["cost"], "publicPromotion": False})
        experience = ExperienceStore(root, "evolver:" + current["id"])
        candidates = [experience.candidate(skill_id=current["id"], version=t["candidate"],
                      changes={"operator": "existing-frozen-evolver", "trial": t["trial_number"], "decision": t["state"],
                               "installed": False, "receiptPath": receipt["receiptPath"]}, evidence_ids=[receipt["receiptId"]]) for t in trials]
        record.update(state="completed", labReceipt=receipt["receiptPath"], experienceRecords=[c["recordId"] for c in candidates])
    except Exception as exc:
        record.update(state="blocked", error=job.get("error") or str(exc), finished=time.time())


def artifact(root, request_id):
    record = inspect(root, request_id)["cycle"]
    if record["state"] != "completed" or not record.get("artifact"):
        raise ValueError("Cycle has no completed private artifact")
    reference = record["artifact"]
    path = (Path(root) / reference["manifest"]).resolve()
    path.relative_to(Path(root).resolve())
    if _digest(path) != reference["sha256"]:
        raise ValueError("Private artifact manifest changed")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for row in manifest["files"]:
        p = (Path(root) / row["path"]).resolve()
        p.relative_to(Path(root).resolve())
        if _digest(p) != row["sha256"]:
            raise ValueError("Private artifact file changed")
    instructions = Path(root) / manifest["files"][0]["path"]
    return {"ok": True, "manifest": manifest, "instructions": instructions.read_text(encoding="utf-8"), "reference": reference}


def apply(root, request_id, source, output_id):
    """Execute the retained local recipe; arbitrary writes/code are unsupported."""
    from .evolver_manual_local import COMPACT, DOMAIN
    from .improvement_lab import ImprovementLab
    from .cl.manuals import manual_to_cl, cl_to_manual
    from .manual_contracts import validate_structure
    from .native_tools import NativeToolRegistry
    from .cl.tokens import count_tokens
    started = time.monotonic()
    package = artifact(root, request_id)
    cycle = inspect(root, request_id)["cycle"]
    if package["manifest"]["domain"] != DOMAIN or package["instructions"] != COMPACT or cycle["decision"] != "retain_candidate":
        raise ValueError("Only an accepted frozen local lossless recipe is executable")
    if not _domain(root, DOMAIN)["frozen_lock"]["ok"]:
        raise ValueError("The programs that judge this recipe changed, for example with an update of Neyvia. Run this domain once more, then apply it")
    lab = ImprovementLab(root)
    lab.quality._safe(output_id)
    path, source_hash = lab.artifact(source)
    original = json.loads(path.read_text(encoding="utf-8"))
    validate_structure(original)
    registry = NativeToolRegistry(root)
    metadata = {name: {"mutability_class": spec.mutability_class} for name, spec in registry._specs.items()}
    rendered = json.dumps(original, ensure_ascii=False, separators=(",", ":"))
    compiled = manual_to_cl(json.loads(rendered), metadata)
    if cl_to_manual(compiled) != original:
        raise ValueError("Application did not preserve exact executable manual semantics")
    directory = _directory(root, request_id) / "uses" / output_id
    directory.mkdir(parents=True, exist_ok=True)
    with _exclusive_job_lock(directory / "use.json"):
        receipt_path = directory / "use.json"
        if receipt_path.exists():
            prior = json.loads(receipt_path.read_text(encoding="utf-8"))
            if prior["sourceSha256"] != source_hash:
                raise ValueError("outputId is already bound to different source bytes")
            for row in prior["artifacts"]:
                if _digest(Path(root) / row["path"]) != row["sha256"]:
                    raise ValueError("Applied artifact changed; inspect before retrying")
            return {"ok": True, **prior, "replayed": True}
        target, cl_path = directory / "manual.json", directory / "manual.cl"
        target.write_text(rendered, encoding="utf-8", newline="\n")
        cl_path.write_text(compiled, encoding="utf-8", newline="\n")
        receipt = {"source": str(path), "sourceSha256": source_hash, "exactSemantics": True, "compiledRoundtrip": True,
                   "tokensBefore": count_tokens(json.dumps(original, ensure_ascii=False, indent=2)), "tokensAfter": count_tokens(rendered),
                   "providerCalls": 0, "elapsedSeconds": time.monotonic() - started,
                   "artifacts": [{"path": str(p.relative_to(Path(root).resolve())), "sha256": _digest(p)} for p in (target, cl_path)],
                   "boundary": "new private output only; source and installed manuals unchanged"}
        atomic_write_json(receipt_path, receipt)
    return {"ok": True, **receipt}



class HarnessLoop:
    """Own source repairs through the existing RSI ledger and Night Shift."""

    def __init__(self, service):
        from . import rsi_loop
        self.service, self.store = service, rsi_loop
        self.root = Path(service.root).resolve()
        self.live = rsi_loop.repo_for(self.root)
        self.base = rsi_loop.base_dir(self.root)
        self.base.mkdir(parents=True, exist_ok=True)
        self.policy_path = self.base / "harness-policy.json"

    def policy(self):
        return read_saved(self.policy_path, self.root, "The settings for daily repairs of Neyvia's own code could not be read, so these "
                          "repairs are off. Set them again if you want them.", instead={"enabled": False}) or {"enabled": False}

    def _event(self, kind, detail):
        from .durability import append_jsonl_durable
        append_jsonl_durable(self.base / "harness-decisions.jsonl", {"at": time.time(), "kind": kind, **detail})

    def _judges(self, policy):
        paths = [self.live / "scripts/verify_proofs.py", self.live / "src/grant_agent/nightshift_contracts.py"]
        paths += list((self.live / "config/proofs").glob("*.json"))
        paths += list((self.live / "src/grant_agent").glob("proof*.py"))
        for name in policy["manuals"]:
            paths += [self.live / "manuals" / (name + ".manual.json"), self.live / "manuals/cl" / (name + ".cl")]
        return {p.relative_to(self.live).as_posix(): _digest(p) for p in paths}

    def configure(self, policy):
        from .evolver_workspace import owned_paths
        from .nightshift_contracts import validate, contract_rows
        from .rsi_policy import read as legacy_policy
        allowed = {"enabled", "ownedPaths", "area", "contracts", "manuals", "harness", "model", "effort", "timeoutSeconds"}
        if not isinstance(policy, dict) or set(policy) - allowed:
            raise ValueError("Unknown harness policy field")
        if type(policy.get("enabled", True)) is not bool:
            raise ValueError("enabled must be boolean")
        if legacy_policy(self.root)["enabled"] and policy.get("enabled", True):
            raise ValueError("Disable the legacy RSI nightly policy first; one daily repair job per source")
        expected = validate({"type": "contracts", "area": policy.get("area"), "contracts": policy.get("contracts")}, self.live)
        manuals = policy.get("manuals")
        if not isinstance(manuals, list) or not 1 <= len(manuals) <= 8:
            raise ValueError("Name 1-8 owning executable manuals")
        declared = set()
        for name in manuals:
            if not isinstance(name, str) or not name.replace("-", "").isalnum():
                raise ValueError("Invalid manual identity")
            manual = json.loads((self.live / "manuals" / (name + ".manual.json")).read_text(encoding="utf-8"))
            owned_contracts = {r["id"] for r in manual.get("proofs", {}).get("contracts", [])}
            if not owned_contracts.intersection(expected["contracts"]):
                raise ValueError("Each selected manual must own a selected contract")
            declared.update(owned_contracts)
        if not set(expected["contracts"]) <= declared:
            raise ValueError("Every selected contract must belong to the selected manuals")
        owned = owned_paths(self.live, policy.get("ownedPaths"))
        if set(owned) & set(self._judges({**expected, "manuals": manuals})):
            raise ValueError("A repair cannot edit its own frozen judges")
        # Require a declared source binding, not a passing but unrelated manual.
        sites = [site for r in contract_rows(expected["area"], expected["contracts"], self.live) for site in r.get("checkedAt", [])]
        for name in owned:
            module = name.removeprefix("src/").removesuffix(".py").replace("/", ".")
            if not any(name in site or module in site for site in sites):
                raise ValueError("Owned file has no selected contract binding: " + name)
        if not policy.get("harness") or not policy.get("model"):
            raise ValueError("Explicit repair harness and model required")
        timeout = policy.get("timeoutSeconds", 120)
        if type(timeout) is not int or not 10 <= timeout <= 600:
            raise ValueError("timeoutSeconds must be 10-600 per arm")
        saved = {**policy, **expected, "ownedPaths": owned, "manuals": manuals,
                 "enabled": policy.get("enabled", True), "timeoutSeconds": timeout, "configuredAt": time.time()}
        atomic_write_json(self.policy_path, saved)
        (self.base / "harness-observation.json").unlink(missing_ok=True)
        self._event("policy", saved)
        return saved

    def rows(self):
        return [r for r in self.store.candidates(self.root, limit=500) if r.get("harnessLoop")]

    def _save(self, row, state, event, **fields):
        saved = self.store._save(self.root, row, state, (event, fields), **fields)
        if row.get("directRepair") and state in {"held", "watched", "rolled_back", "rollback_blocked"} and saved.get("arms"):
            from .behavioral_experiments import BehavioralExperimentLedger
            ledger = BehavioralExperimentLedger(self.root / ".agent_control/behavioral_experiments.json")
            observation = ledger.state.get("contractPairs", {}).get(row["id"], {})
            if observation and observation.get("taskOutcome") is None:
                ledger.finish_contract_task(row["id"], {"taskId": row["id"], "status": state,
                    "verifiedSuccess": state == "watched", "liveCheck": saved.get("liveCheck"),
                    "sourceSha256": saved.get("liveSourceSha256"), "reason": saved.get("reason")})
        return saved

    def observe(self, *, refresh=False):
        """Observe real use, then run the owned manual contracts when needed."""
        from .evolver_workspace import source_identity
        from .harness_comparison import run_owned_contracts as run_area
        from .behavioral_experiments import _hash
        policy = self.policy()
        existing = self.store.observe(self.service, {"limit": 100})
        if not policy.get("enabled"):
            return existing
        path = self.base / "harness-observation.json"
        prior = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        before = source_identity(self.live)
        if not refresh and prior.get("sourceSha256") == before["sha256"] and time.time() - prior.get("at", 0) < 86400:
            return {**existing, "weaknesses": prior.get("weaknesses", []) + existing["weaknesses"]}
        checked = run_area(self.live, policy["area"], policy["contracts"],
                           label="harness-observe", timeout_s=policy["timeoutSeconds"])
        stable = before == source_identity(self.live)
        failures = [name for name in policy["contracts"] if checked.get("results", {}).get(name, {}).get("ok") is False]
        weaknesses = []
        if failures and stable:
            weaknesses.append({"id": "wk-harness-" + _hash({"source": before["sha256"], "failed": failures})[:16],
                               "kind": "contracts", "title": "Real manual regression in " + policy["area"],
                               "detail": checked.get("error") or ", ".join(failures), "area": policy["area"],
                               "contracts": policy["contracts"], "sourceSha256": before["sha256"],
                               "evidence": [{"kind": "file", "ref": checked["receipt"], "sha256": checked["sha256"]}]})
        observation = {"at": time.time(), "sourceSha256": before["sha256"], "sourceStable": stable,
                       "check": checked, "weaknesses": weaknesses}
        atomic_write_json(path, observation)
        self._event("observed-contracts", {"sourceSha256": before["sha256"], "ok": checked["ok"], "sourceStable": stable,
                                         "receipt": checked.get("receipt"), "failed": failures})
        return {**existing, "weaknesses": weaknesses + existing["weaknesses"]}

    def propose(self, weakness_id, *, request_id, real_task_id=None, changes=None):
        from .behavioral_experiments import _hash
        from .evolver_workspace import source_identity
        from .nightshift_repair import create
        from .neyvia_evolver import _request_id
        _request_id(request_id)
        policy = self.policy()
        if changes is not None and (not isinstance(changes, dict) or not changes or set(changes) - set(policy.get("ownedPaths", []))):
            raise ValueError("Proposed changes must name nonempty owned paths")
        if not policy.get("enabled"):
            raise ValueError("Configure an enabled owned harness policy first")
        identity = "harness-" + _hash({"request": request_id, "weakness": weakness_id})[:20]
        prior = self.store.get(self.root, identity)
        if prior:
            if prior.get("realTaskId") != real_task_id or prior.get("policy") != policy or prior.get("proposalHash") != _hash(changes):
                raise ValueError("requestId belongs to a different repair intent")
            return prior
        weakness = next((r for r in self.observe()["weaknesses"]
                         if r["id"] == weakness_id and r.get("area") == policy["area"]), None)
        if weakness is None:
            raise ValueError("Choose a current real failure in the configured contract area")
        if real_task_id:
            task = self.service.get(real_task_id)
            if not task or task["status"] != "running":
                raise ValueError("Inline experiments must attach to an actual running task")
            expected = task.get("completionEvidence") or {}
            if expected.get("area") != policy["area"] or not set(policy["contracts"]) <= set(expected.get("contracts") or []):
                raise ValueError("Inline experiments must measure the real task's own completion contracts")
        active = [r for r in self.rows() if r["state"] in {"building", "evaluating", "kept", "promoting", "rolling_back", "rollback_blocked"}]
        if active:
            raise ValueError("One owned repair may be in flight at a time")
        row = self._save({"id": identity, "harnessLoop": True, "kind": "repair", "title": weakness["title"],
                          "weakness": weakness, "area": policy["area"], "contracts": policy["contracts"],
                          "policy": policy, "realTaskId": real_task_id, "proposalHash": _hash(changes)}, "proposed", "scoped-proposal")
        try:
            before = source_identity(self.live)
            isolation = self.store.isolate(self.root, row)
            candidate = Path(isolation["path"])
            if isolation.get("reused") or isolation.get("skipped") or source_identity(candidate) != before or source_identity(self.live) != before:
                raise ValueError("Source moved or was incompletely copied; use a new requestId")
            # Preserve exact bytes before any repair; git normalization cannot
            # change the preimages or contaminate the two starting arm states.
            from .durability import atomic_write_bytes
            frozen = self.base / identity / "preimages"
            for name in before["files"]:
                atomic_write_bytes(frozen / name, (candidate / name).read_bytes())
            if source_identity(candidate) != before:
                raise ValueError("Baseline moved during freezing")
            row = self._save(row, "building", "candidate-applied", isolation=isolation, baselineSource=before,
                             frozenBaseline=str(frozen), frozenJudges=self._judges(policy), taskId=identity + "-repair")
            if changes is not None:
                from .durability import atomic_write_bytes
                size = 0
                for name, change in changes.items():
                    if not isinstance(change, dict) or set(change) != {"beforeSha256", "text"} or not isinstance(change["text"], str):
                        raise ValueError("Each proposed change requires beforeSha256 and text")
                    size += len(change["text"].encode("utf-8"))
                    if change["beforeSha256"] != before["files"][name] or size > 4 * 1024 * 1024:
                        raise ValueError("Stale or oversized proposed change")
                for name, change in changes.items():
                    atomic_write_bytes(candidate / name, change["text"].encode("utf-8"))
                return self._save(row, "building", "agent-patch-applied", directRepair=True, taskId=None)
            create(self.service, {"id": row["taskId"], "area": policy["area"], "contracts": policy["contracts"],
                   "folder": str(candidate), "harness": policy["harness"], "model": policy["model"], "effort": policy.get("effort"),
                   "goal": "Repair this observed real failure: " + weakness["title"] + "\n" + weakness.get("detail", ""),
                   "limits": {"maxTaskSeconds": 1200, "maxTaskTokens": 100000},
                   "notes": ["Only edit these owned files: " + ", ".join(policy["ownedPaths"]),
                             "Never edit proof code, runner, selected manuals or contract declarations. Preserve adverse evidence.",
                             "No commits, installs or rsi promote. The host evaluates and promotes exact bytes."]}, start=False)
            self.service.start([row["taskId"]])
            return row
        except Exception as exc:
            return self._save(row, "held", "preparation-failed", reason=str(exc)[:600])

    def evaluate(self, row):
        from .evolver_workspace import source_identity, changed_paths
        from .experiment_studio import ExperimentStudio
        from .behavioral_experiments import BehavioralExperimentLedger
        from .harness_comparison import run_contract_pair
        task = self.service.get(row["taskId"]) if row.get("taskId") else None
        if not task and not row.get("directRepair"):
            return self._save(row, "held", "interrupted-preparation", reason="No repair task exists; no blind replay")
        if not row.get("directRepair") and task["status"] in {"needs_review", "blocked", "stopped"} and not task.get("runId"):
            # Stopped or refused before it ever launched: no run will come, so release the candidate.
            return self._save(row, "held", "repair-ended-before-launch",
                              reason=(task.get("reason") or "The repair task ended before it started")[:600])
        if not row.get("directRepair") and (task["status"] not in {"done", "needs_review", "blocked"} or not task.get("runId")):
            return row
        candidate = Path(row["isolation"]["path"])
        source = source_identity(candidate)
        changes = changed_paths(row["baselineSource"], source)
        if (not changes or set(changes) - set(row["policy"]["ownedPaths"])
                or any(name not in source["files"] for name in changes)
                or any(_digest(candidate / name) != sha for name, sha in row["frozenJudges"].items())):
            return self._save(row, "held", "scope-refused", reason="Empty repair, out-of-scope edit, deletion or changed judge", files=changes)
        row = self._save(row, "evaluating", "evaluation-started", candidateSource=source, files=changes)
        try:
            pair = ExperimentStudio(self.root).contract_pair(row["id"], baseline=candidate, candidate=candidate,
                     baseline_commit=row["isolation"]["baseline"], baseline_identity=row["baselineSource"],
                     baseline_files=row["frozenBaseline"], changes=changes)
            if pair["candidateSource"] != source:
                raise ValueError("Arm candidate differs from the repaired candidate")
            row = self._save(row, "evaluating", "comparison-frozen", pair=pair)
            arms = run_contract_pair(pair, row["policy"], progress_path=self.base / row["id"] / "arm-progress.json")
            BehavioralExperimentLedger(self.root / ".agent_control/behavioral_experiments.json").record_contract_pair(
                row["id"], task_id=row.get("realTaskId") or row.get("taskId") or row["id"], pair=pair, arms=arms, source_hash=source["sha256"])
            fixed = [c for c in row["contracts"] if arms["baseline"].get("results", {}).get(c, {}).get("ok") is False
                     and arms["variant"].get("results", {}).get(c, {}).get("ok") is True]
            winner = bool(fixed and arms["variant"].get("ok") is True and source_identity(candidate) == source)
            row = self._save(row, "kept" if winner else "held", "evaluated", arms=arms, fixedContracts=fixed,
                             reason="Measured repair of an observed regression" if winner else "No proven repair; adverse arms retained")
        except Exception as exc:
            if row.get("pair"):
                row = self._interrupted(row)
            row = self._save(row, "held", "evaluation-failed", reason=str(exc)[:600])
        return self.finish_task(row)

    def finish_task(self, row):
        from .behavioral_experiments import BehavioralExperimentLedger
        task = self.service.get(row.get("realTaskId") or row.get("taskId"))
        if not task or task["status"] not in {"done", "blocked", "needs_review", "stopped"} or not row.get("arms"):
            return row
        ledger = BehavioralExperimentLedger(self.root / ".agent_control/behavioral_experiments.json")
        prior = ledger.state.get("contractPairs", {}).get(row["id"], {})
        if not prior:
            return row
        if prior.get("taskOutcome") is None:
            evidence = task.get("evidence") or {}
            inner = evidence.get("evidence") if evidence.get("type") == "run" else evidence
            try:
                run = self.service.broker.get_run(task["runId"]) if task.get("runId") else {}
            except Exception:
                run = {}
            outcome = {"taskId": task["id"], "status": task["status"], "runId": task.get("runId"), "evidence": inner,
                       "actualModel": run.get("model"), "actualRuntime": run.get("app"), "usage": run.get("usage"),
                       "cost": run.get("cost"), "reason": task.get("reason"),
                       "verifiedSuccess": task["status"] == "done" and (inner or {}).get("verified") is True}
            ledger.finish_contract_task(row["id"], outcome)
            row = self._save(row, row["state"], "real-task-measured", taskOutcome=outcome)
        return row

    def _interrupted(self, row):
        from .behavioral_experiments import BehavioralExperimentLedger
        progress = self.base / row["id"] / "arm-progress.json"
        arms = json.loads(progress.read_text(encoding="utf-8")).get("arms", {}) if progress.exists() else {}
        for arm in ("baseline", "variant"):
            arms.setdefault(arm, {"ok": False, "status": "interrupted_or_not_started", "cost": None})
        if row.get("pair"):
            ledger = BehavioralExperimentLedger(self.root / ".agent_control/behavioral_experiments.json")
            if row["id"] not in ledger.state.get("contractPairs", {}):
                ledger.record_contract_pair(row["id"], task_id=row.get("realTaskId") or row.get("taskId") or row["id"],
                    pair=row["pair"], arms=arms, source_hash=row["candidateSource"]["sha256"])
        return self._save(row, "held", "interrupted-evaluation", arms=arms,
                          reason="Interrupted comparison is inconclusive; every spent arm retained")

    def advance(self, *, observe=True):
        from .mission_control_release import harness_decision
        from .rsi_policy import read as legacy_policy
        self.finish_inline_tasks()
        if not self.policy().get("enabled"):
            return {"enabled": False}
        if legacy_policy(self.root)["enabled"]:
            return {"enabled": False, "reason": "Legacy daily policy is enabled; refusing a second daily job"}
        with _exclusive_job_lock(self.base / "harness-loop.lock"):
            for row in self.rows():
                try:
                    if row["state"] == "building":
                        row = self.evaluate(row)
                    elif row["state"] == "evaluating":
                        row = self._interrupted(row)
                    row = self.finish_task(row)
                    if row["state"] in {"kept", "promoting", "promoted", "watched", "rolling_back", "rollback_blocked"}:
                        harness_decision(self, row)
                except Exception as exc:
                    self._event("advance-error", {"candidateId": row["id"], "error": str(exc)[:600]})
            if not observe:
                return self.status()
            stamp = time.time()
            daily_path = self.base / "harness-daily.json"
            previous = json.loads(daily_path.read_text(encoding="utf-8")) if daily_path.exists() else {}
            if stamp - previous.get("startedAt", 0) < 86400:
                return self.status()
            run = {"startedAt": stamp, "state": "observing", "requestId": "daily-" + str(int(stamp // 86400))}
            # Durable claim before effects: a restart never repeats today's build.
            atomic_write_json(daily_path, run)
            try:
                active = [r for r in self.rows() if r["state"] in {"building", "evaluating", "kept", "promoting", "rolling_back", "rollback_blocked"}]
                recent = self.observe()["weaknesses"]
                match = next((w for w in recent if w.get("area") == self.policy()["area"]), None)
                if match and not active:
                    row = self.propose(match["id"], request_id=run["requestId"])
                    run.update(state="repairing", candidateId=row["id"])
                else:
                    run.update(state="observed", reason="Repair already in flight" if active else "No matching real failure")
            except Exception as exc:
                run.update(state="failed", error=str(exc)[:600])
            atomic_write_json(daily_path, run)
            self._event("daily", run)
        return self.status()

    def finish_inline_tasks(self):
        from .experiment_studio import finish_inline_tasks
        return finish_inline_tasks(self.service)

    def status(self):
        return {"ok": True, "policy": self.policy(), "candidates": self.rows(),
                "decisions": str(self.base / "harness-decisions.jsonl"),
                "promotionBoundary": "Owned source only. Installed services stay sealed; Apply retains its preview, idle switch and live rollback."}


def harness_request(service, body):
    loop = HarnessLoop(service)
    op = body.get("op", "status")
    if op == "status":
        return loop.status()
    if op == "configure":
        with _exclusive_job_lock(loop.base / "harness-loop.lock"):
            return {"ok": True, "policy": loop.configure(body["policy"])}
    if op == "observe":
        with _exclusive_job_lock(loop.base / "harness-loop.lock"):
            return loop.observe(refresh=True)
    if op == "inline":
        from .experiment_studio import inline_manual_experiment
        return inline_manual_experiment(service, body)
    if op == "propose":
        with _exclusive_job_lock(loop.base / "harness-loop.lock"):
            return {"candidate": loop.propose(body["weaknessId"], request_id=body["requestId"], real_task_id=body.get("realTaskId"), changes=body.get("changes"))}
    if op == "advance":
        return loop.advance(observe=body.get("observe", True))
    if op == "evaluate":
        with _exclusive_job_lock(loop.base / "harness-loop.lock"):
            row = loop.store.get(loop.root, body["candidateId"])
            if not row or not row.get("harnessLoop") or row["state"] != "building":
                raise ValueError("Evaluation requires a building owned candidate")
            return {"candidate": loop.evaluate(row)}
    if op in {"promote", "rollback", "watch"}:
        from .mission_control_release import harness_decision
        with _exclusive_job_lock(loop.base / "harness-loop.lock"):
            row = loop.store.get(loop.root, body["candidateId"])
            if not row or not row.get("harnessLoop"):
                raise ValueError("Unknown harness candidate")
            return {"candidate": harness_decision(loop, row, rollback=op == "rollback", check_now=op == "watch")}
    raise ValueError("Use status, configure, observe, propose, advance, promote, watch or rollback")


if __name__ == "__main__":
    import argparse
    from .neyvia_apply import Service
    parser = argparse.ArgumentParser(description="Owned harness loop through the authenticated local Neyvia backend")
    parser.add_argument("--port", type=int, default=47881)
    parser.add_argument("--request", type=Path, required=True, help="JSON body file; no shell-interpolated JSON")
    options = parser.parse_args()
    client = Service(options.port)
    client.call("onboarding_state_command", {}, timeout=60)
    print(json.dumps(client.call("connected_harness_loop_command", json.loads(options.request.read_text(encoding="utf-8")), timeout=1800), ensure_ascii=False))
