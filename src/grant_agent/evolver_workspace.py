"""Keep installed evaluation writes in the workspace admitted by the host."""
from __future__ import annotations

import os
from pathlib import Path

from .evolver_core import EvolutionError

WORKSPACE_ENV = "NEYVIA_EVOLVER_WORKSPACE_ROOT"
REPO = Path(__file__).resolve().parents[2]


def run_root(value):
    root = Path(value).resolve(strict=True)
    admitted = os.environ.get(WORKSPACE_ENV)
    if admitted:
        allowed = Path(admitted).resolve(strict=True)
        if root != allowed:
            raise EvolutionError("Run root must match the workspace admitted by the host")
    elif not root.is_relative_to(REPO):
        raise EvolutionError("Run root must be in the owned worktree")
    if not root.is_dir():
        raise EvolutionError("Run root must be a workspace folder")
    return root


def output_path(root, value):
    target = Path(value).resolve() if value else root / ".neyvia/evolver-last-run.json"
    if not target.is_relative_to(root):
        raise EvolutionError("Output must be within owned run root")
    return target



def source_identity(root):
    """Hash actual source bytes, including new files; exclude runtime state."""
    import hashlib
    from .behavioral_experiments import _hash
    from .rsi_loop import _git, _runtime_state, _secret_like, _is_link, _through_link
    root = Path(root).resolve(strict=True)
    names = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").stdout.split("\0")
    files = {}
    for name in sorted(set(names) - {""}):
        path = root / name
        if _runtime_state(name, path) or _secret_like(name):
            continue
        if not path.exists() and not path.is_symlink():
            continue
        if _is_link(path) or _through_link(root, name):
            raise ValueError("Linked source is not admitted: " + name)
        path.resolve().relative_to(root)
        if path.is_file():
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"sha256": _hash(files), "files": files}


def changed_paths(before, after):
    a, b = before["files"], after["files"]
    return sorted(name for name in a.keys() | b.keys() if a.get(name) != b.get(name))


def owned_paths(root, paths):
    """Explicit existing harness/manual files, never a broad folder prefix."""
    from .rsi_loop import _secret_like, _is_link, _through_link
    if not isinstance(paths, list) or not 1 <= len(paths) <= 24:
        raise ValueError("ownedPaths must name 1-24 source files")
    if not all(isinstance(name, str) for name in paths) or len(set(paths)) != len(paths):
        raise ValueError("ownedPaths must contain distinct strings")
    root = Path(root).resolve()
    for name in paths:
        path = root / name
        if ("\\" in name or Path(name).is_absolute() or Path(name).as_posix() != name
                or ".." in Path(name).parts or not name.startswith(("src/grant_agent/", "manuals/"))
                or not path.is_file() or _secret_like(name) or _is_link(path)
                or _through_link(root, name) or "/proof" in name):
            raise ValueError("Scope must name existing non-judge harness/manual files: " + name)
        path.resolve().relative_to(root)
    return sorted(paths)



def self_check():
    """Executable C5 contracts over actual disposable files, git and ledger."""
    import json
    import shutil
    import tempfile
    from .rsi_loop import _git
    from .experiment_studio import ExperimentStudio
    from .behavioral_experiments import BehavioralExperimentLedger
    checks = []
    with tempfile.TemporaryDirectory(prefix="neyvia-c5-") as folder:
        root = Path(folder)
        _git(root, "init", "-q")
        owned = root / "src/grant_agent/owned.py"
        owned.parent.mkdir(parents=True)
        owned.write_text("value = 1\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "-c", "user.email=c5@neyvia.local", "-c", "user.name=C5", "commit", "-qm", "Frozen contract input")
        assert owned_paths(root, ["src/grant_agent/owned.py"]) == ["src/grant_agent/owned.py"]
        try:
            owned_paths(root, ["../escape.py"])
            raise AssertionError("Escaping scope accepted")
        except ValueError:
            pass
        try:
            output_path(root, str(root.parent / "outside.json"))
            raise AssertionError("Escaping output accepted")
        except EvolutionError:
            pass
        checks.append("c5.scope.source")
        before = source_identity(root)
        frozen = root / ".agent_control/frozen"
        target = frozen / "src/grant_agent/owned.py"
        target.parent.mkdir(parents=True)
        shutil.copy2(owned, target)
        owned.write_text("value = 2\n", encoding="utf-8")
        pair = ExperimentStudio(root).contract_pair("contract-pair", baseline=root, candidate=root,
                 baseline_commit=_git(root, "rev-parse", "HEAD").stdout.strip(), baseline_identity=before,
                 baseline_files=frozen, changes=["src/grant_agent/owned.py"])
        a, b = Path(pair["roots"]["baseline"]), Path(pair["roots"]["variant"])
        assert (a / "src/grant_agent/owned.py").read_text() == "value = 1\n"
        assert (b / "src/grant_agent/owned.py").read_text() == "value = 2\n"
        (a / "private-cache").write_text("A only", encoding="utf-8")
        assert not (b / "private-cache").exists()
        checks.append("c5.comparison.cold-state")
        ledger = BehavioralExperimentLedger(root / ".agent_control/behavioral_experiments.json")
        route = {"runtime": "local", "model": "none"}
        ledger.create("actual-bytes", baseline_input="owned.py", variant_input="owned.py",
                      acceptance={"kind": "variant_differs"}, requested_route=route, budget={"maxCalls": 2})
        ledger.record("actual-bytes", variant="baseline", response=(a / "src/grant_agent/owned.py").read_text(),
                      actual_route=route, cost=None)
        ledger.record("actual-bytes", variant="variant", response=(b / "src/grant_agent/owned.py").read_text(),
                      actual_route=route, cost=None)
        assert ledger.compare("actual-bytes")["criterionPassed"]
        saved = json.loads(ledger.path.read_text(encoding="utf-8"))
        saved["experiments"]["actual-bytes"]["observations"][0]["response"] = "changed"
        ledger.path.write_text(json.dumps(saved), encoding="utf-8")
        try:
            BehavioralExperimentLedger(ledger.path)
            raise AssertionError("Changed evidence accepted")
        except ValueError:
            pass
        checks.append("c5.ledger.retention")
        # Explicitly remove nested worktrees through git so Windows does not
        # retain registrations or open files when TemporaryDirectory exits.
        for path in (a, b):
            _git(root, "worktree", "remove", "--force", str(path))
    from .experiment_studio import inline_self_check
    checks.extend(inline_self_check()["contracts"])
    return {"ok": True, "contracts": checks, "boundary": "Local scope, independent snapshots and ledger integrity; live promotion still requires the owning real manual checks"}


def runtime_identity(root):
    """Actual runtime Python bytes, also in a sealed installation without git."""
    import hashlib
    from .behavioral_experiments import _hash
    root = Path(root).resolve(strict=True)
    files = {}
    for path in sorted((root / 'src/grant_agent').rglob('*.py')):
        if '__pycache__' in path.parts:
            continue
        if path.is_symlink():
            raise ValueError('Linked runtime source is not admitted')
        path.resolve().relative_to(root)
        files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not files:
        raise ValueError('No runtime source to bind the inline workers')
    return {'sha256': _hash(files), 'files': files}
