"""Isolated, hash-manifested local experiments without source-tree overwrite."""
from __future__ import annotations

import hashlib
import json
import shutil
import uuid
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .durability import atomic_write_json
from .file_links import publish_new


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_id(value: str) -> str:
    value = str(value or "").strip()
    if not value or value in {".", ".."} or len(value) > 100 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-" for c in value):
        raise ValueError("experimentId must be a safe identifier")
    return value


class ExperimentStudio:
    schema = "neyvia.experiment_studio.v1"

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.base = self.root / ".agent_control" / "experiments"
        self.base.mkdir(parents=True, exist_ok=True)

    def _inside(self, path: Path, parent: Path) -> Path:
        resolved = path.expanduser().resolve()
        try:
            resolved.relative_to(parent.resolve())
        except ValueError as exc:
            raise ValueError("experiment path escapes its permitted root") from exc
        return resolved

    def _paths(self, source: Path):
        excluded = {".git", ".agent_control", "node_modules", "__pycache__", ".venv", "venv", ".cache"}
        for directory, folders, files in os.walk(source, followlinks=False):
            folders[:] = [name for name in folders if name not in excluded]
            for name in folders + files:
                if (Path(directory) / name).is_symlink(): raise ValueError("Symlinked experiment entries are not supported")
            for name in files:
                path = Path(directory) / name
                if name.lower().startswith(".env") or path.suffix.lower() in {".pem", ".key", ".dpapi"}: continue
                yield path

    def _files(self, source: Path) -> dict[str, str]:
        return {path.relative_to(source).as_posix(): _sha(path) for path in self._paths(source)}

    def create(self, experiment_id: str, *, source: str | Path | None = None,
               launch_recipe: dict[str, Any] | None = None,
               reset_recipe: dict[str, Any] | None = None,
               evidence_paths: Iterable[str] = ()) -> dict[str, Any]:
        identity = _safe_id(experiment_id)
        source_path = self._inside(Path(source or self.root), self.root)
        if not source_path.is_dir():
            raise ValueError("source must be an existing directory")
        control = (self.root / ".agent_control").resolve()
        if source_path == control or control in source_path.parents:
            raise ValueError("source must be a scoped directory outside experiment control state")
        source_files = list(self._paths(source_path))
        destination = self.base / identity / "source"
        if destination.exists():
            raise FileExistsError(f"experiment already exists: {identity}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.mkdir()
        for source_file in source_files:
            target = destination / source_file.relative_to(source_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, target)
        manifest = {"schema": self.schema, "experimentId": identity,
                    "createdAt": datetime.now(timezone.utc).isoformat(),
                    "source": str(source_path), "snapshot": str(destination),
                    "sourceSha256": {path.relative_to(source_path).as_posix(): _sha(path) for path in source_files}, "snapshotSha256": self._files(destination),
                    "launchRecipe": dict(launch_recipe or {}), "resetRecipe": dict(reset_recipe or {}),
                    "evidencePaths": [str(v) for v in evidence_paths]}
        manifest["manifestSha256"] = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        path = self.base / identity / "manifest.json"
        atomic_write_json(path, manifest)
        return {"ok": True, "experimentId": identity, "manifestPath": str(path), "snapshotPath": str(destination), "manifest": manifest}

    def inspect(self, experiment_id: str) -> dict[str, Any]:
        identity = _safe_id(experiment_id)
        path = self.base / identity / "manifest.json"
        if not path.is_file():
            return {"experimentId": identity, "status": "not_found"}
        value = json.loads(path.read_text(encoding="utf-8"))
        expected = value.get("manifestSha256")
        body = dict(value); body.pop("manifestSha256", None)
        actual = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if expected != actual:
            raise ValueError("experiment manifest hash mismatch")
        snapshot = Path(str(value.get("snapshot") or "")).resolve()
        self._inside(snapshot, self.base / identity)
        if not snapshot.is_dir() or any(path.is_symlink() for path in snapshot.rglob("*")):
            raise ValueError("experiment snapshot is missing or contains symlinks")
        return value

    def compare(self, experiment_id: str) -> dict[str, Any]:
        manifest = self.inspect(experiment_id)
        if manifest.get("status") == "not_found":
            return manifest
        snapshot = Path(manifest["snapshot"])
        current = self._files(snapshot)
        expected = dict(manifest.get("snapshotSha256") or {})
        changed = sorted(set(current) ^ set(expected) | {key for key in current.keys() & expected.keys() if current[key] != expected[key]})
        return {"experimentId": manifest["experimentId"], "status": "unchanged" if not changed else "changed", "changedPaths": changed}

    def restore(self, experiment_id: str, destination: str | Path) -> dict[str, Any]:
        manifest = self.inspect(experiment_id)
        if manifest.get("status") == "not_found":
            raise FileNotFoundError(experiment_id)
        if self.compare(experiment_id).get("status") != "unchanged":
            raise ValueError("Experiment snapshot has changed; refusing restoration")
        target = self._inside(Path(destination), self.root / ".agent_control" / "experiment_restores")
        if target.exists():
            raise FileExistsError("restore destination already exists; refusing overwrite")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(manifest["snapshot"], target, ignore=shutil.ignore_patterns(".env", ".env.*", ".git"))
        if self._files(target) != manifest["snapshotSha256"]:
            raise ValueError("Restored experiment failed integrity verification")
        return {"ok": True, "experimentId": manifest["experimentId"], "restorePath": str(target), "sha256": self._files(target)}


    def contract_pair(self, identity, *, baseline, candidate, baseline_commit, baseline_identity, baseline_files, changes):
        """Two independent cold arms from one commit, then one owned factor.

        No shared application/provider caches or hard links. OS page caches are
        uncontrolled: elapsed times are charged costs, never causal speed wins.
        """
        from .rsi_loop import _git
        from .evolver_workspace import source_identity, changed_paths
        identity = _safe_id(identity)
        home = self.base / identity
        if home.exists():
            raise FileExistsError("Comparison attempts are immutable; use a new candidate")
        home.mkdir(parents=True)
        roots = {}
        for arm in ("baseline", "variant"):
            target = home / arm
            _git(baseline, "worktree", "add", "--detach", str(target), baseline_commit, timeout=600)
            roots[arm] = target
        # Git may normalize line endings. Restore the exact frozen byte
        # snapshot into both arms before checking their identities.
        frozen = Path(baseline_files)
        for target in roots.values():
            for name in source_identity(target)["files"]:
                if name not in baseline_identity["files"]:
                    (target / name).unlink()
            for name, sha in baseline_identity["files"].items():
                original = frozen / name
                if _sha(original) != sha:
                    raise ValueError("Frozen baseline preimage changed")
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, destination)
        start = {arm: source_identity(path) for arm, path in roots.items()}
        if start["baseline"] != start["variant"] or start["baseline"] != baseline_identity:
            raise ValueError("A/B initial source states differ")
        # Baseline files may be CRLF on Windows. Copy the exact frozen bytes,
        # never a re-rendered diff or a shared hard link.
        for name in changes:
            target = roots["variant"] / name
            target.write_bytes((Path(candidate) / name).read_bytes())
        final = source_identity(roots["variant"])
        if changed_paths(start["baseline"], final) != sorted(changes):
            raise ValueError("A/B factor differs from the scoped candidate change")
        return {"roots": {k: str(v) for k, v in roots.items()},
                "initialSource": start["baseline"], "candidateSource": final,
                "cacheState": {"application": "empty", "provider": "no provider session reused",
                               "python": "fresh interpreter; bytecode writes disabled"},
                "limitation": "OS page caches uncontrolled; timings are costs, not speed evidence"}


def _manual_arm(style, raw):
    """The same pure, local step with one serialization factor; no provider calls."""
    from .manual_contracts import validate_structure
    from .cl.manuals import manual_to_cl, cl_to_manual
    original = json.loads(raw)
    validate_structure(original)
    text = (json.dumps(original, ensure_ascii=False, indent=2) if style == "baseline" else
            json.dumps(original, ensure_ascii=False, separators=(",", ":")))
    if len(text.encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("Serialized manual exceeds the inline step budget")
    compiled = manual_to_cl(json.loads(text), tool_metadata={})
    if cl_to_manual(compiled) != original:
        raise ValueError("Inline step did not preserve executable manual semantics")
    return {"ok": True, "text": text, "bytes": len(text.encode("utf-8")),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "roundtrip": True}


def inline_manual_experiment(service, body):
    """Run two real local techniques, use the winner as this task's new output.

    Both workers have identical input, route, source and cold Python state. The
    actual task's authored file criterion also decides eligibility. Provider
    usage is exactly zero for this explicitly local step; OS timing is a cost.
    """
    import sys
    import tempfile
    import time
    from .behavioral_experiments import BehavioralExperimentLedger, _hash
    from .durability import atomic_write_json
    from .harness_jobs import _exclusive_job_lock
    from .rsi_loop import _through_link
    from .subprocess_utils import capture_bounded_process
    from .worker_wall import strip_live
    from .evolver_workspace import runtime_identity
    identity = "inline-" + _safe_id(body["experimentId"])
    task = service.get(body["taskId"])
    if not task or task["status"] != "running" or not task.get("runId"):
        raise ValueError("An inline step belongs to an actual running task")
    folder = Path(task["folder"]).resolve()
    source = (folder / body["source"]).resolve(strict=True)
    output = (folder / body["output"]).resolve()
    source.relative_to(folder)
    output.relative_to(folder)
    expected = task.get("completionEvidence") or {}
    expected_path = (folder / str(expected.get("path") or "")).resolve()
    if expected.get("type") != "file" or expected.get("observer") != "workspace.read" or expected_path != output or not expected.get("contains"):
        raise ValueError("The inline output must be the task's authored file completion criterion")
    for path in (source, output):
        relative = path.relative_to(folder).as_posix()
        if _through_link(folder, relative) or path.is_symlink():
            raise ValueError("Linked inline paths are not admitted")
    if source.stat().st_size > 1024 * 1024:
        raise ValueError("Inline manual input exceeds 1 MiB")
    raw = source.read_text(encoding="utf-8")
    input_sha = _sha(source)
    home = ExperimentStudio(service.root).base / identity
    home.mkdir(parents=True, exist_ok=True)
    manifest_path = home / "inline.json"
    ledger = BehavioralExperimentLedger(Path(service.root) / ".agent_control/behavioral_experiments.json")
    intent = {"taskId": task["id"], "runId": task["runId"], "source": str(source), "inputSha256": input_sha,
              "output": str(output), "completionEvidence": expected}
    with _exclusive_job_lock(manifest_path):
        if manifest_path.exists():
            record = json.loads(manifest_path.read_text(encoding="utf-8"))
            if record["intent"] != intent:
                raise ValueError("experimentId already belongs to another inline step")
            if record["state"] == "publishing" and output.is_file() and _sha(output) == record.get("outputSha256"):
                record.update(state="applied", artifact=str(output))
                atomic_write_json(manifest_path, record)
                ledger.application_decision(identity, {"applied": True, "recovered": True, "outputSha256": _sha(output)})
            if record["state"] == "applied":
                if not output.is_file() or _sha(output) != record["outputSha256"]:
                    raise ValueError("Applied task artifact changed; no blind replay")
                return {"ok": True, **record, "replayed": True}
            # An interrupted admission consumes its attempt; never erase a bad
            # arm or repeat a half-finished effect under the same identity.
            arms = record.get("arms", {})
            for arm in ("baseline", "variant"):
                arms.setdefault(arm, {"ok": False, "status": "interrupted_or_not_started"})
            record.update(state="interrupted", arms=arms)
            atomic_write_json(manifest_path, record)
            if identity not in ledger.state.get("contractPairs", {}):
                ledger.record_contract_pair(identity, task_id=task["id"], pair=record["pair"], arms=arms,
                                            source_hash=record["sourceSha256"], application=intent)
            return {"ok": False, **record}
        if output.exists():
            raise FileExistsError("An inline step creates a new task output; existing output is preserved")
        code_root = Path(__file__).resolve().parents[2]
        code = runtime_identity(code_root)
        route = {"runtime": "local-python", "model": None, "pythonSha256": _sha(Path(sys.executable))}
        pair = {"initialSource": {"sha256": input_sha}, "cacheState": {"application": "empty", "python": "fresh interpreter", "provider": "not used"},
                "limitation": "OS page caches uncontrolled; elapsed times are costs, not a speed claim"}
        record = {"intent": intent, "state": "running", "pair": pair, "sourceSha256": code["sha256"], "arms": {}}
        atomic_write_json(manifest_path, record)
        conditions = _hash({"inputSha256": input_sha, "sourceSha256": code["sha256"], "route": route, "cacheState": pair["cacheState"]})
        env = strip_live(site="harness-inline", credentials=True, log=False)
        # UTF-8 pipes both ways: Windows otherwise reads the manual as cp1252 and the hash no longer matches its text.
        env.update(PYTHONPATH=str(code_root / "src"), PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        for arm in ("baseline", "variant"):
            directory = home / arm
            directory.mkdir()
            record["runningArm"] = arm
            atomic_write_json(manifest_path, record)
            started = time.monotonic()
            try:
                completed = capture_bounded_process([sys.executable, "-B", "-m", "grant_agent.experiment_studio", "--manual-arm", arm],
                    cwd=directory, env=env, input_text=raw, timeout=30)
                result = json.loads(completed["stdout"]) if completed["returncode"] == 0 else {"ok": False, "error": completed["stderr"][-1200:]}
                if not isinstance(result, dict):
                    raise ValueError("Inline worker returned no object")
                result.update(exitCode=completed["returncode"], timedOut=completed["timedOut"])
            except Exception as exc:
                result = {"ok": False, "error": str(exc)[:1200]}
            result.update(actualRoute=route, conditionsSha256=conditions,
                          elapsedSeconds=time.monotonic()-started, cost={"providerCalls": 0, "tokens": 0, "money": 0})
            result["taskCriterionPassed"] = result.get("ok") is True and expected["contains"] in result.get("text", "")
            # Keep large outputs in their own actual artifacts; the ledger has
            # hashes and measured checks, never invented passing arm results.
            if result.get("ok"):
                target = directory / "manual.json"
                target.write_text(result.pop("text"), encoding="utf-8", newline="")
                if _sha(target) != result["sha256"]:
                    raise ValueError("Inline output changed before measurement was saved")
                result["artifact"] = str(target)
            record["arms"][arm] = result
            atomic_write_json(manifest_path, record)
        stable = runtime_identity(code_root) == code and _sha(source) == input_sha
        eligible = [(arm, value) for arm, value in record["arms"].items() if value.get("taskCriterionPassed")]
        selected = min(eligible, key=lambda item: (item[1]["bytes"], item[0]))[0] if stable and eligible else None
        application = {**intent, "kind": "inline-manual-json", "selected": selected,
                       "outputSha256": record["arms"][selected]["sha256"] if selected else None,
                       "applied": False, "manifest": str(manifest_path)}
        ledger.record_contract_pair(identity, task_id=task["id"], pair=pair, arms=record["arms"],
                                    source_hash=code["sha256"], application=application)
        record.update(selected=selected, state="rejected", sourceStable=stable)
        atomic_write_json(manifest_path, record)
        if selected is None:
            return {"ok": False, **record}
        with service.lock:
            current = service.get(task["id"])
            if (not current or current["status"] != "running" or current.get("runId") != task["runId"]
                    or current.get("completionEvidence") != expected or _sha(source) != input_sha):
                return {"ok": False, **record, "reason": "Real task or input changed; both arms retained"}
            data = Path(record["arms"][selected]["artifact"]).read_bytes()
            output.parent.mkdir(parents=True, exist_ok=True)
            # Atomic no-overwrite publication of complete bytes, including on
            # Windows. The temporary and target are on the same filesystem.
            with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".inline-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            record.update(state="publishing", outputSha256=hashlib.sha256(data).hexdigest())
            atomic_write_json(manifest_path, record)
            try:
                publish_new(temporary, output)
            finally:
                temporary.unlink(missing_ok=True)
            record.update(state="applied", artifact=str(output))
            atomic_write_json(manifest_path, record)
            ledger.application_decision(identity, {"applied": True, "outputSha256": _sha(output)})
        return {"ok": True, **record}


def finish_inline_tasks(service):
    from .behavioral_experiments import BehavioralExperimentLedger
    path = Path(service.root) / ".agent_control/behavioral_experiments.json"
    if not path.is_file():
        return
    ledger = BehavioralExperimentLedger(path)
    for identity, row in ledger.state.get("contractPairs", {}).items():
        application = row.get("application") or {}
        if application.get("kind") != "inline-manual-json" or row.get("taskOutcome") is not None:
            continue
        task = service.get(row["taskId"])
        if not task or task["status"] not in {"done", "blocked", "needs_review", "stopped"}:
            continue
        evidence = task.get("evidence") or {}
        inner = evidence.get("evidence") if evidence.get("type") == "run" else evidence
        output = Path(application["output"])
        intact = output.is_file() and _sha(output) == application.get("outputSha256")
        ledger.finish_contract_task(identity, {"taskId": task["id"], "runId": task.get("runId"), "status": task["status"],
            "evidence": inner, "artifactCurrent": intact,
            "verifiedSuccess": task["status"] == "done" and (inner or {}).get("verified") is True and intact})


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "--manual-arm" or sys.argv[2] not in {"baseline", "variant"}:
        raise SystemExit("Use --manual-arm baseline|variant")
    try:
        print(json.dumps(_manual_arm(sys.argv[2], sys.stdin.read()), ensure_ascii=False))
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)


def inline_self_check():
    """Confined contract fixture: real workers/artifacts, adverse task result.

    This checks the inline step mechanics. It does not claim a live provider
    turn; the running-task metadata is an explicit manual-contract fixture.
    """
    import tempfile
    import threading
    from types import SimpleNamespace
    from .behavioral_experiments import BehavioralExperimentLedger
    with tempfile.TemporaryDirectory(prefix='neyvia-inline-contract-') as raw:
        root = Path(raw)
        folder = root / 'task'
        folder.mkdir()
        original = json.loads((Path(__file__).resolve().parents[2] / 'manuals/local-evolver.manual.json').read_text())
        (folder / 'input.json').write_text(json.dumps(original, ensure_ascii=False, indent=2))
        task = {'id': 'contract-task', 'runId': 'contract-fixture', 'status': 'running', 'folder': str(folder),
                'completionEvidence': {'type': 'file', 'observer': 'workspace.read', 'path': 'result.json', 'contains': '"schema"'}}
        service = SimpleNamespace(root=root / 'state', lock=threading.RLock(), get=lambda identity: task if identity == task['id'] else None)
        request = {'experimentId': 'manual-step', 'taskId': task['id'], 'source': 'input.json', 'output': 'result.json'}
        result = inline_manual_experiment(service, request)
        assert result['state'] == 'applied' and result['selected'] == 'variant'
        assert json.loads((folder / 'result.json').read_text()) == original
        a, b = result['arms']['baseline'], result['arms']['variant']
        assert a['ok'] and b['ok'] and b['bytes'] < a['bytes']
        assert a['conditionsSha256'] == b['conditionsSha256'] and a['actualRoute'] == b['actualRoute']
        assert inline_manual_experiment(service, request)['replayed'] is True
        # A successful bounded step does not turn failed real work into success.
        task.update(status='blocked', reason='Explicit adverse completion fixture')
        finish_inline_tasks(service)
        row = BehavioralExperimentLedger(service.root / '.agent_control/behavioral_experiments.json').state['contractPairs']['inline-manual-step']
        assert row['taskOutcome']['verifiedSuccess'] is False and len(row['arms']) == 2
        return {'ok': True, 'contracts': ['c5.inline.applied'], 'baselineBytes': a['bytes'], 'variantBytes': b['bytes'],
                'scope': 'Actual local workers and files with fixture task metadata; no live provider claim'}
