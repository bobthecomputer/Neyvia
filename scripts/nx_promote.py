"""Promote sandbox work (Neyvia-next) into the main working tree, gated and reversible.

The sandbox is a plain copy of the main tree with a local git repo whose first
commit is the snapshot it was copied from. Promotion three-way merges each file
the sandbox changed (base = that snapshot, ours = main tree now, theirs =
sandbox), so edits made in the main tree meanwhile are kept. Nothing is written
until every file merges cleanly; every overwritten file is backed up first.

    python scripts/nx_promote.py status
    python scripts/nx_promote.py apply            # dry-run unless --write
    python scripts/nx_promote.py rollback <stamp>
    python scripts/nx_promote.py release          # freeze main tree into a release
    python scripts/nx_promote.py serve <release-dir> [--restart-supervisor]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SANDBOX = Path(__file__).resolve().parents[1]
# The launcher accepts only services under its own folder, so an update run from another checkout points this at the app's.
LAUNCHER = Path(__file__).with_name("start-neyvia-controller.ps1")
MAIN = Path(os.environ.get("NX_MAIN_TREE", r"C:\Users\user\Projects\Neyvia"))
PROMOTIONS = MAIN / ".agent_control" / "promotions"

# Sandbox-only material that must never reach the main tree.
EXCLUDE_PREFIXES = (
    ".sandbox-scratch/", ".agent_runs_test/", ".agent_control/", "node_modules/", ".venv/",
    "web/dist/", "src-tauri/target/",
    # Evidence and proof receipts stay in the sandbox: they are large and never product code.
    "scripts/evidence/", "docs/evidence/", "proof/",
)
EXCLUDE_FILES = {
    "SANDBOX.md", ".agent_memory_test.json", "web/src/neyvia/next/provider-marks-preview.html",
}


sys.path.insert(0, str(SANDBOX / "src"))
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs  # noqa: E402


def _hidden() -> dict:
    return hidden_windows_subprocess_kwargs()


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(SANDBOX), *args], capture_output=True, check=check, **_hidden())


def _base_commit() -> str:
    explicit = os.environ.get("NX_PROMOTION_BASE", "").strip()
    if explicit:
        commit = _git("rev-parse", "--verify", explicit + "^{commit}").stdout.decode().strip()
        if _git("merge-base", "--is-ancestor", commit, "HEAD", check=False).returncode:
            raise ValueError("Promotion base must be a committed ancestor of the candidate")
        return commit
    # Worktrees share history with live main. A standalone legacy sandbox has no
    # common history; only that layout uses its initial snapshot.
    head = subprocess.run(["git", "-C", str(MAIN), "rev-parse", "HEAD"], capture_output=True, **_hidden())
    if head.returncode == 0:
        common = _git("merge-base", "HEAD", head.stdout.decode().strip(), check=False)
        if common.returncode == 0:
            return common.stdout.decode().strip()
    return _git("rev-list", "--max-parents=0", "HEAD").stdout.decode().split()[0]


# Only product folders are promotable; test runs write scratch folders at the root.
INCLUDE_PREFIXES = ("src/", "web/", "tests/", "scripts/", "docs/", "config/", "src-tauri/", "plugins/", ".claude-plugin/", "manuals/",
                    "modules/", "tools/", "apps/", "templates/", "packages/", "rust/", "third_party/")
# Top-level files a change may legitimately need (the build config and the declared dependencies).
INCLUDE_ROOT_FILES = frozenset({"vite.config.mjs", "package.json", "package-lock.json", "pyproject.toml", "uv.lock", ".gitattributes", "MODULES.md"})


def _excluded(path: str) -> bool:
    return ((not path.startswith(INCLUDE_PREFIXES) and path not in INCLUDE_ROOT_FILES) or path in EXCLUDE_FILES or path.startswith(EXCLUDE_PREFIXES)
            or "/__pycache__/" in path or path.endswith(".pyc"))


def changed_paths() -> list[tuple[str, str]]:
    """(status, path) for every sandbox change since the base snapshot, including untracked files."""
    base = _base_commit()
    rows: dict[str, str] = {}
    diff = _git("diff", "--name-status", "--no-renames", "-z", base, "--").stdout.decode("utf-8").split("\0")
    for status, path in zip(diff[0::2], diff[1::2]):
        rows[path] = status[:1]
    untracked = _git("ls-files", "--others", "--exclude-standard", "-z").stdout.decode("utf-8")
    for path in filter(None, untracked.split("\0")):
        rows.setdefault(path, "A")
    return sorted((status, path) for path, status in rows.items() if not _excluded(path))


_BASE_READER = None
_BASE_COMMIT = None


def _base_bytes(path: str) -> bytes | None:
    """Read a file at the base snapshot through one long-lived `git cat-file --batch` process."""
    global _BASE_READER, _BASE_COMMIT
    if _BASE_COMMIT is None:
        _BASE_COMMIT = _base_commit()
    if _BASE_READER is None or _BASE_READER.poll() is not None:
        _BASE_READER = subprocess.Popen(["git", "-C", str(SANDBOX), "cat-file", "--batch"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, **_hidden())
    _BASE_READER.stdin.write((_BASE_COMMIT + ":" + path + chr(10)).encode("utf-8"))
    _BASE_READER.stdin.flush()
    header = _BASE_READER.stdout.readline().decode("utf-8", "replace").split()
    if len(header) < 3 or header[-1] == "missing":
        return None
    data = _BASE_READER.stdout.read(int(header[2]))
    _BASE_READER.stdout.read(1)
    return data


def _eol(data: bytes) -> bytes:
    return b"\r\n" if data.count(b"\r\n") * 2 >= max(1, data.count(b"\n")) else b"\n"


def _to_eol(data: bytes, eol: bytes) -> bytes:
    normalized = data.replace(b"\r\n", b"\n")
    return normalized.replace(b"\n", eol) if eol == b"\r\n" else normalized


def _norm(data: bytes | None) -> bytes | None:
    return data.replace(b"\r\n", b"\n") if data is not None else None


def plan(paths: list[str] | None = None) -> list[dict]:
    """Classify every change without writing anything.

    Comparisons ignore line endings (the sandbox repo stores LF; the main
    tree keeps CRLF on disk), and results keep the main file's line endings.
    """
    entries = []
    snapshots = {}
    for status, path in changed_paths():
        if paths is not None and path not in paths:
            continue
        target = MAIN / path
        theirs_path = SANDBOX / path
        base = _base_bytes(path)
        ours = target.read_bytes() if target.is_file() else None
        theirs = theirs_path.read_bytes() if theirs_path.is_file() else None
        snapshots[path] = (base, ours, theirs)
        if status == "D":
            if ours is None:
                action = "already-absent"
            elif base is not None and _norm(ours) == _norm(base):
                action = "delete"
            else:
                action = "conflict-delete-modified"
            entries.append({"path": path, "action": action})
            continue
        if ours is None:
            action = "add" if base is None else "conflict-deleted-in-main"
            entries.append({"path": path, "action": action, "result": theirs if action == "add" else None})
            continue
        if _norm(ours) == _norm(theirs):
            entries.append({"path": path, "action": "identical"})
            continue
        if base is not None and _norm(ours) == _norm(base):
            entries.append({"path": path, "action": "copy", "result": _to_eol(theirs, _eol(ours))})
            continue
        if base is None:
            entries.append({"path": path, "action": "conflict-added-both"})
            continue
        eol = _eol(ours)
        with tempfile.TemporaryDirectory() as scratch:
            files = []
            for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
                file = Path(scratch) / name
                file.write_bytes(_to_eol(data, eol))
                files.append(str(file))
            merged = subprocess.run(["git", "merge-file", "-p", *files], capture_output=True, **_hidden())
        if merged.returncode == 0:
            entries.append({"path": path, "action": "merge", "result": merged.stdout})
        else:
            entries.append({"path": path, "action": "conflict", "conflicts": merged.returncode})
    from grant_agent.live_change_guard import annotate
    return annotate(entries, snapshots)


def _sha(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def apply(write: bool, *, keep_live_changes: bool = False, overwrite_live_changes: bool = False, paths: list[str] | None = None) -> int:
    from grant_agent.live_change_guard import protected, stop_message, verify_unchanged
    if keep_live_changes and overwrite_live_changes:
        raise ValueError("Choose Keep them (merge first) or Overwrite anyway, not both.")
    entries = plan(paths)
    live_changes = protected(entries)
    if live_changes and not (keep_live_changes or overwrite_live_changes):
        print(stop_message(live_changes))
        return 2
    if overwrite_live_changes:
        for entry in entries:
            if entry.get("liveOnly"):
                candidate = SANDBOX / entry["path"]
                entry.update(action="copy" if candidate.is_file() else "delete",
                             result=candidate.read_bytes() if candidate.is_file() else None)
    conflicts = [entry for entry in entries if entry["action"].startswith("conflict")]
    summary = {}
    for entry in entries:
        summary[entry["action"]] = summary.get(entry["action"], 0) + 1
    print(json.dumps({"files": len(entries), "actions": summary}, indent=1))
    for entry in conflicts:
        print(f"CONFLICT {entry['action']}: {entry['path']}")
    if conflicts:
        print("Keep them (merge first): resolve these conflicts in the worktree, then apply again. Nothing written.")
        return 2
    if not write:
        print("Dry run only. Re-run with --write to apply.")
        return 0
    verify_unchanged(entries, MAIN, SANDBOX)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    PROMOTIONS.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=stamp + "-", dir=PROMOTIONS))
    stamp = folder.name
    backup = folder / "backup"
    manifest = {"stamp": stamp, "baseCommit": _base_commit(), "sandboxHead": _git("rev-parse", "HEAD").stdout.decode().strip(), "files": []}
    temporary = None
    try:
        for entry in entries:
            path = entry["path"]
            target = MAIN / path
            verify_unchanged([entry], MAIN, SANDBOX)
            before = target.read_bytes() if target.is_file() else None
            if entry["action"] in {"identical", "already-absent"}:
                continue
            if before is not None:
                saved = backup / path
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(before)
            if entry["action"] == "delete":
                target.unlink()
                after = None
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(f".{target.name}.nx-promote")
                temporary.write_bytes(entry["result"])
                verify_unchanged([entry], MAIN, SANDBOX)
                os.replace(temporary, target)
                after = entry["result"]
            manifest["files"].append({"path": path, "action": entry["action"], "before": _sha(before), "after": _sha(after), "existed": before is not None})
    except BaseException:
        if temporary:
            temporary.unlink(missing_ok=True)
        if manifest["files"]:
            print(f"Stopped after {len(manifest['files'])} files. Put them back with: python scripts/nx_promote.py rollback {stamp}")
        raise
    finally:  # what was already replaced is written down also when a later file stops the rest, so rollback can undo it
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"Applied {len(manifest['files'])} files. Rollback: python scripts/nx_promote.py rollback {stamp}")
    return 0


def rollback(stamp: str) -> int:
    folder = PROMOTIONS / stamp
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    changed_since = []
    for row in manifest["files"]:
        target = MAIN / row["path"]
        current = target.read_bytes() if target.is_file() else None
        if _sha(current) not in (row["after"], row["before"]):  # before: a rollback that stopped halfway put it back already
            changed_since.append(row["path"])
    if changed_since:
        print("These files changed after promotion; not rolling back to avoid losing that work:")
        for path in changed_since:
            print(f"  {path}")
        return 2
    for row in manifest["files"]:
        target = MAIN / row["path"]
        if row["existed"]:
            shutil.copy2(folder / "backup" / row["path"], target)
        elif target.exists():
            target.unlink()
    print(f"Rolled back {len(manifest['files'])} files from promotion {stamp}.")
    return 0


# ---------------------------------------------------------------- gate

GATE_DIR = SANDBOX / ".sandbox-scratch" / "gate"


GATE_WORKERS = max(2, min(8, (os.cpu_count() or 4) // 2))
NEW_TEST_FILE_SECONDS = 5.0


def _junit_cases(files: list[Path]):
    """(key, seconds, failed) for every test case in these junit reports."""
    import xml.etree.ElementTree as ET
    for file in files:
        if file.is_file():
            for case in ET.parse(file).getroot().iter("testcase"):
                failed = case.find("failure") is not None or case.find("error") is not None
                yield f"{case.get('classname')}::{case.get('name')}", float(case.get("time") or 0), failed


def _python_failures(junit: Path | list[Path]) -> tuple[int, set[str]]:
    cases = list(_junit_cases(junit if isinstance(junit, list) else [junit]))
    return len(cases), {key for key, _, failed in cases if failed}


def _node_failures(tap: Path) -> tuple[int, set[str]]:
    total, failed = 0, set()
    for line in tap.read_text(encoding="utf-8", errors="replace").splitlines():
        text = line.strip()
        if text.startswith("ok ") or text.startswith("not ok "):
            total += 1
            if text.startswith("not ok "):
                failed.add(text.split(" - ", 1)[-1].strip())
    return total, failed


def _baseline_junit() -> list[Path]:
    return sorted(GATE_DIR.glob("baseline-py*.xml"))


def _durations() -> dict[str, float]:
    """Measured seconds per test: the last recorded runs, seeded from every junit report on hand."""
    store = GATE_DIR / "durations.json"
    if store.is_file():
        return json.loads(store.read_text(encoding="utf-8"))
    return {key: seconds for key, seconds, _ in _junit_cases(sorted(GATE_DIR.glob("*-py*.xml")))}


def _gate_plan(tree: Path, workers: int, skip: set[str]) -> tuple[dict, list[list[str]]]:
    """Give each test to one worker so all workers finish together (longest tests placed first).

    Tests are split one by one, not by file: three test files hold two thirds of the
    suite's time, so a split by file leaves one worker running long after the others.
    """
    files = sorted(path.relative_to(tree).as_posix() for path in (tree / "tests").glob("test_*.py"))
    modules = {name[:-3].replace("/", "."): name for name in files}

    def file_of(key: str) -> str | None:
        parts = key.split("::", 1)[0].split(".")
        for end in range(len(parts), 0, -1):
            if ".".join(parts[:end]) in modules:
                return modules[".".join(parts[:end])]
        return None

    known = [(seconds, key, file_of(key)) for key, seconds in _durations().items() if key not in skip]
    known = [row for row in known if row[2]]
    timed_files = {name for _, _, name in known}
    work = known + [(NEW_TEST_FILE_SECONDS, "", name) for name in files if name not in timed_files]
    loads = [0.0] * workers
    assign: dict[str, int] = {}
    owners: dict[str, int] = {}
    worker_files: list[set[str]] = [set() for _ in range(workers)]
    for seconds, key, name in sorted(work, reverse=True):
        worker = loads.index(min(loads))
        loads[worker] += seconds
        if key:
            assign[key] = worker
        owners.setdefault(name, worker)  # the owner also runs the file's tests no report has timed yet
        worker_files[worker].add(name)
    plan = {"assign": assign, "owners": owners, "skip": sorted(skip), "estimatedSeconds": [round(x) for x in loads]}
    return plan, [sorted(names) for names in worker_files]


def run_gate(tree: Path, label: str, workers: int = GATE_WORKERS) -> dict:
    """Run both test suites and a production build in `tree` at once; compare with the baseline.

    Tests the baseline already fails are not run: they cannot change the verdict.
    """
    GATE_DIR.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    python = str(MAIN / ".venv" / "Scripts" / "python.exe")
    plugin_dir = GATE_DIR / "plugin"
    plugin_dir.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name("nx_gate_shard.py"), plugin_dir / "nx_gate_shard.py")
    base_py = _python_failures(_baseline_junit())[1]
    plan, worker_files = _gate_plan(tree, workers, base_py)
    plan_path = GATE_DIR / f"{label}-plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    for old in GATE_DIR.glob(f"{label}-py*.xml"):
        old.unlink()
    junit = [GATE_DIR / f"{label}-py-{index}.xml" for index in range(workers)]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tree / "src"), str(plugin_dir)]),
           "PYTHONDONTWRITEBYTECODE": "1", "NX_GATE_PLAN": str(plan_path)}
    procs = [subprocess.Popen([python, "-m", "pytest", *names, "-q", "-p", "no:cacheprovider", "-p", "nx_gate_shard",
                               "-o", "faulthandler_timeout=600", f"--junitxml={junit[index]}"],
                              cwd=tree, env={**env, "NX_GATE_WORKER": str(index)}, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, **_hidden())
             for index, names in enumerate(worker_files) if names]
    # The node tests and the production build run alongside: they need little of what pytest uses.
    tap = GATE_DIR / f"{label}-node.tap"
    build_log = GATE_DIR / f"{label}-build.log"
    tests = sorted(str(path.relative_to(tree)) for path in (tree / "tests").glob("*.mjs"))
    npx = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    with tap.open("wb") as tap_out, build_log.open("wb") as build_out:
        node = subprocess.Popen(["node", "--test", "--test-reporter=tap", *tests], cwd=tree, stdout=tap_out,
                                stderr=subprocess.STDOUT, **_hidden())
        build = subprocess.Popen([npx, "vite", "build", "--config", "vite.config.mjs", "--outDir", str(GATE_DIR / f"{label}-dist"),
                                  "--emptyOutDir"], cwd=tree, stdout=build_out, stderr=subprocess.STDOUT, **_hidden())
        for proc in (*procs, node, build):
            proc.wait()
    ran = list(_junit_cases(junit))
    durations = _durations()
    durations.update({key: seconds for key, seconds, _ in ran})
    (GATE_DIR / "durations.json").write_text(json.dumps(durations, indent=0, sort_keys=True), encoding="utf-8")
    py_total, py_failed = len(ran), {key for key, _, failed in ran if failed}
    if not py_total:
        py_failed = {"<pytest did not run>"}
    node_total, node_failed = _node_failures(tap)
    base_node = _node_failures(GATE_DIR / "baseline-node.tap")[1] if (GATE_DIR / "baseline-node.tap").is_file() else set()
    build_text = build_log.read_text(encoding="utf-8", errors="replace")
    report = {
        "tree": str(tree),
        "seconds": round(time.monotonic() - started),
        "python": {"total": py_total, "failed": len(py_failed), "newFailures": sorted(py_failed - base_py),
                   "notRunBaselineFailures": len(base_py)},
        "node": {"total": node_total, "failed": len(node_failed), "newFailures": sorted(node_failed - base_node), "fixed": sorted(base_node - node_failed)},
        "build": {"ok": build.returncode == 0, "tail": build_text[-1500:] if build.returncode else ""},
    }
    report["passed"] = bool(py_total) and not report["python"]["newFailures"] and not report["node"]["newFailures"] and report["build"]["ok"]
    (GATE_DIR / f"{label}-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


# ---------------------------------------------------------------- releases

RELEASES = MAIN / ".agent_control" / "releases"
SUPERVISOR_STATE = (Path(os.environ.get("LOCALAPPDATA", "")) / "Neyvia" / "controller-supervisor" if os.name == "nt"
                    else MAIN / ".agent_control" / "neyvia-update" / "port-47881" / "supervisor")
SUPERVISOR_TASK = "Neyvia Remote Controller Backend"


def _installed_matches_lock(source: Path) -> bool:
    """True when node_modules already holds exactly the locked tree, so `npm ci` (wipe and reinstall,
    the slowest step of an update) would change nothing. npm records the installed tree in
    node_modules/.package-lock.json; every required locked package must be there at the same
    version and integrity, installed on disk, with nothing extra. Optional packages for other
    platforms (esbuild's binaries) are absent by design. Any doubt falls back to `npm ci`."""
    try:
        locked = json.loads((source / "package-lock.json").read_text(encoding="utf-8"))["packages"]
        hidden_lock = source / "node_modules" / ".package-lock.json"
        installed = json.loads(hidden_lock.read_text(encoding="utf-8"))["packages"]
        if hidden_lock.stat().st_mtime < (source / "package-lock.json").stat().st_mtime:
            return False
        pin = lambda entry: (entry.get("version"), entry.get("resolved"), entry.get("integrity"))
        import platform
        here_os = {"win32": "win32", "darwin": "darwin"}.get(sys.platform, sys.platform)
        here_cpu = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
        foreign = lambda entry: bool(entry.get("optional")) and (
            (entry.get("os") and here_os not in entry["os"]) or (entry.get("cpu") and here_cpu not in entry["cpu"]))
        wanted = {name: entry for name, entry in locked.items() if name}
        if any(name not in wanted for name in installed):
            return False
        for name, entry in wanted.items():
            if name not in installed:
                if foreign(entry):
                    continue
                return False
            if pin(installed[name]) != pin(entry) or not (source / name / "package.json").is_file():
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


BROWSER_ENGINE_MISSING = "Browser engine missing; the built-in browser will not start until it is rebuilt"


def package_browser_admission(source: Path, backend: Path) -> dict:
    """Keep the explicitly admitted local engine discoverable in a frozen runtime.

    The engine is optional, as in the installer (prepare_backend_bundle.mjs): when its admitted files are gone, nothing
    is packaged and the release says so, instead of the whole update failing. Files that are there but changed are
    still refused: those are not the admitted engine.
    """
    names = ("browser-context-engine-admission.json", "C2h-engine-admission.json", "C2g-engine-fragment-admission.json",
             "C2g-engine-admission.json", "C2f-engine-admission.json", "C2d-resource-proof.json")
    receipt = next((source / "scripts/evidence" / name for name in names if (source / "scripts/evidence" / name).is_file()), None)
    if receipt is None:
        return {"available": False, "reason": "No admitted Obscura engine"}
    from grant_agent.browser_obscura import admission_here
    admission = admission_here(json.loads(receipt.read_text(encoding="utf-8")), source)
    for key in ("engineBinary", "workerBinary"):
        if key not in admission:
            continue
        row = admission[key]
        binary = (source / row["path"]).resolve()
        if not binary.is_file():
            return {"available": False, "reason": BROWSER_ENGINE_MISSING, "missing": str(binary)}
        if hashlib.sha256(binary.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"The admitted Obscura {key} is changed")
        row["path"] = str(binary)
    destination = backend / "scripts/evidence" / receipt.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(admission, indent=2), encoding="utf-8")
    if json.loads(destination.read_text(encoding="utf-8")) != admission:
        raise ValueError("Packaged browser admission readback disagreed")
    return {"available": True, "receipt": str(destination), "sourceSha256": hashlib.sha256(receipt.read_bytes()).hexdigest(),
            "engineSha256": admission["engineBinary"]["sha256"]}


# A chat whose folder is scripts/ or src/ keeps its live history in .agent_control there; it never belongs in a release.
# neyvia_apply's freeze leaves out the same names.
NOT_IN_RELEASE = ("__pycache__", "*.pyc", "node_modules", ".git", ".agent_control")


def copy_release_scripts(source: Path, backend: Path) -> None:
    """Put the scripts the running service calls into the release.

    The self-check runs scripts/cl_compile_manuals.py and the contract gate runs scripts/gate.py from the release
    folder. Only run_web_backend.py used to be copied, so from 26 Oct every release's self-check failed with
    "can't open file ... cl_compile_manuals.py". scripts/evidence is packaged by package_browser_admission, not here.
    """
    skip = shutil.ignore_patterns(*NOT_IN_RELEASE, "evidence")
    shutil.copytree(source / "scripts", backend / "scripts", ignore=skip, dirs_exist_ok=True)
    for needed in RELEASE_SCRIPTS:
        if not (backend / "scripts" / needed).is_file():
            raise RuntimeError(f"Release is missing scripts/{needed}, which the self-check runs")


def release_self_check(backend: Path) -> None:
    """Run the release's own manual compile check from inside the release folder, the first step of its self-check.

    A release that cannot pass this would show a red self-check on every start, so refuse to build it.
    """
    check = subprocess.run([sys.executable, "-B", str(backend / "scripts" / "cl_compile_manuals.py"), "--check", "--manuals-only"],
                           cwd=str(backend), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=600, **_hidden())
    if check.returncode:
        raise RuntimeError("Candidate fails its own manual check from inside the release folder:\n"
                           + (check.stdout + check.stderr)[-2000:])


# The scripts the service starts from a release folder (self-check and contract gate); the packer refuses a release without them.
RELEASE_SCRIPTS = ("run_web_backend.py", "cl_compile_manuals.py", "gate.py")


def build_release(source: Path = MAIN, releases: Path = RELEASES, *, progress=None) -> Path:
    """Freeze the backend and a fresh web build into releases/<stamp>/."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = releases / stamp
    if progress:
        progress("freezing", "Freezing the current source tree")
    backend = folder / "backend"
    ignore = shutil.ignore_patterns(*NOT_IN_RELEASE)
    shutil.copytree(source / "src", backend / "src", ignore=ignore)
    shutil.copytree(source / "config", backend / "config", ignore=ignore)
    # The model reads the manuals at run time, and Claude Code loads Neyvia's plugin from here.
    # docs/standard holds the CL primer the native agent loads after every model turn (12 Oct: missing, every turn failed).
    # web/src: the self-check's web journeys bundle the interface from source (1 Nov: without it every release read red).
    for extra in ("manuals", "docs/manuals", "docs/standard", "plugins", ".claude-plugin", "modules", "packages", "apps", "templates", "tools", *(("web/src",) if os.environ.get("NEYVIA_RELEASE_WEB_SOURCE", "1") != "0" else ())):
        if (source / extra).is_dir():
            shutil.copytree(source / extra, backend / extra, ignore=ignore)
    (backend / "scripts").mkdir(parents=True)
    copy_release_scripts(source, backend)
    # The standalone release needs the same startup proof inputs as Settings > Apply.
    from grant_agent.neyvia_apply import _freeze_proof_support
    _freeze_proof_support(source, backend, {}, {"copied": 0})
    engine = package_browser_admission(source, backend)
    if engine.get("missing"):
        print(engine["reason"])
    # The promoted lockfile may name packages the main tree never installed (motion, 12 Oct). A missing package
    # resolves from a parent folder's node_modules with its own React, and the release crashes on the first hook.
    npm = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
    if _installed_matches_lock(source):
        if progress:
            progress("dependencies", "Frontend dependencies already match the lockfile")
    else:
        if progress:
            progress("dependencies", "Installing locked frontend dependencies")
        install = subprocess.run([npm, "ci", "--prefer-offline", "--no-audit", "--no-fund"],
                                 cwd=source, capture_output=True, text=True, encoding="utf-8", errors="replace", **_hidden())
        if install.returncode != 0:
            shutil.rmtree(folder, ignore_errors=True)
            raise RuntimeError(f"Locked dependency install failed:\n{install.stdout[-3000:]}\n{install.stderr[-3000:]}")
    npx = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    if progress:
        progress("compiling", "Compiling the candidate interface")
    build = subprocess.run(
        [npx, "vite", "build", "--config", "vite.config.mjs", "--outDir", str(folder / "web-release"), "--emptyOutDir"],
        cwd=source, capture_output=True, text=True, encoding="utf-8", errors="replace", **_hidden(),
    )
    if build.returncode != 0:
        shutil.rmtree(folder, ignore_errors=True)
        raise RuntimeError(f"Web build failed:\n{build.stdout[-3000:]}\n{build.stderr[-3000:]}")
    # Two React copies in one bundle render nothing ("reading 'useState'"): refuse the release instead of serving it.
    for chunk in (folder / "web-release" / "assets").glob("vendor-react-*.js"):
        if "react-dom" not in chunk.name and chunk.read_text(encoding="utf-8", errors="replace").count(
                "__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE") > 1:
            shutil.rmtree(folder, ignore_errors=True)
            raise RuntimeError(f"Web build bundles React twice ({chunk.name}); a dependency resolved outside {source}.")
    manifest = {
        "stamp": stamp,
        "entry": str(backend / "scripts" / "run_web_backend.py"),
        "staticRoot": str(folder / "web-release"),
        "source": str(source),
        "by": "build",
        "version": json.loads((source / "package.json").read_text(encoding="utf-8"))["version"],
        "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "browserEngine": {key: engine[key] for key in ("available", "reason", "missing") if key in engine},
    }
    from grant_agent.neyvia_updates import source_hashes
    manifest["sourceHashes"] = source_hashes(source)
    primer = backend / "docs" / "standard" / "1.1" / "primer.md"
    if not primer.is_file() or not primer.read_text(encoding="utf-8").strip():
        raise RuntimeError(f"Candidate is missing its CL primer: {primer}")
    # 20 Oct: a release shipped forge.manual.json older than forge.cl, and every native chat start failed on it.
    stale = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                            "from grant_agent.neyvia_manuals import stale_manuals; print(','.join(stale_manuals()))",
                            str(backend / "src")], cwd=str(backend), capture_output=True, text=True, timeout=600,
                           **hidden_windows_subprocess_kwargs())
    if stale.returncode or stale.stdout.strip():
        raise RuntimeError("Candidate has stale compiled manuals: " + (stale.stdout.strip() or stale.stderr[-2000:])
                           + ". Run python scripts/cl_compile_manuals.py in the source tree first.")
    try:
        release_self_check(backend)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    (folder / "release.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"Built release {stamp} at {folder}")
    return folder


def _tcp_connections():
    """(process id, connection) of this PC's TCP connections. macOS refuses the whole list unless it is asked as root, so
    there each process is asked for its own and the ones that belong to someone else are left out."""
    import psutil
    try:
        return [(connection.pid, connection) for connection in psutil.net_connections(kind="tcp")]
    except (psutil.AccessDenied, RuntimeError):
        # macOS can lose a process between the two proc_pidinfo reads.
        # Its failure must not hide a different, still-running listener.
        found = []
        for process in psutil.process_iter():
            try:
                found += [(process.pid, connection) for connection in process.net_connections(kind="tcp")]
            except (psutil.Error, RuntimeError):
                continue
        return found


def _port_owner(port: int) -> int | None:
    import psutil
    for pid, connection in _tcp_connections():
        # Windows 11 26300 reports many listeners with no known state (psutil: NONE); a listener has no remote end.
        listening = connection.status == psutil.CONN_LISTEN or (connection.status == psutil.CONN_NONE and not connection.raddr)
        if listening and connection.laddr and connection.laddr.port == port:
            return pid
    return None


def _command_line(pid: int) -> str:
    import psutil
    try:
        return " ".join(psutil.Process(pid).cmdline())
    except (psutil.Error, OSError):
        return ""


def _open_here(url: str, timeout: float):
    """A company's proxy cannot reach this PC's own service, and would make a good release look broken."""
    import urllib.request
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=timeout)


def _healthy(port: int) -> bool:
    try:
        with _open_here(f"http://127.0.0.1:{port}/health", 3) as response:
            return 200 <= response.status < 300
    except OSError:
        return False


def _smoke(port: int) -> list[str]:
    """Checks a freshly served release must pass before it is kept."""
    failures = []
    for path in ("/health", "/", "/api/auth/status"):
        try:
            with _open_here(f"http://127.0.0.1:{port}{path}", 8) as response:
                if not 200 <= response.status < 300:
                    failures.append(f"{path} -> HTTP {response.status}")
        except OSError as exc:
            failures.append(f"{path} -> {exc}")
    return failures


def _stop(pid: int, *, check: bool = False) -> None:
    import psutil
    tree = []
    if check:
        try:
            owner = psutil.Process(pid)
            tree = [owner, *owner.children(recursive=True)]
            # Bind each handle to its creation time before taskkill can free a PID.
            for process in tree:
                process.create_time()
        except psutil.NoSuchProcess:
            tree = [process for process in tree if process.is_running()]
        if not tree:
            return
    if os.name == "nt":
        result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False,
                                **hidden_windows_subprocess_kwargs())
        said = f"Taskkill returned {result.returncode}."
    else:
        said = "Some of its processes could not be ended."
        try:
            targets = tree or [psutil.Process(pid), *psutil.Process(pid).children(recursive=True)]
        except psutil.NoSuchProcess:
            targets = []
        for process in targets:
            try:
                process.kill()
            except psutil.Error:
                pass  # already gone, or not ours: the check below says what is still running
    if check:
        # taskkill can return 128 when a conhost exits during /T, even though
        # the whole service tree stopped. Conversely, exit 0 is not proof.
        # On a busy Windows host, taskkill can report success while Python is
        # still closing its service process. Wait for that exit before deciding
        # the switch failed and starting the rollback service.
        _, alive = psutil.wait_procs(tree, timeout=30)
        alive = [process.pid for process in alive if process.is_running()]
        if alive:
            raise RuntimeError(f"The service process tree did not stop: {alive}. {said}")


def _agent_gone(updated: float | None, agent_pid: int | None, agent_started: float | None) -> bool:
    """A run row whose recorded agent process (the broker's ``agentProcess``) has exited and that has not changed
    for two minutes: the broker ends such a run within a minute, so one still active is stuck, not working, and
    the restart does not wait for it (22 Oct: two such rows held an update for half an hour)."""
    import psutil
    if not agent_pid or time.time() - float(updated or 0) < 120:
        return False
    try:
        started = psutil.Process(int(agent_pid)).create_time()
    except (psutil.Error, ValueError):
        return True
    return bool(agent_started) and abs(started - float(agent_started)) > 2.0


def _agent_program(name: str, command: list[str]) -> str:
    """codex, claude or opencode, or nothing for any other program. Windows names them codex.exe and so on. A Mac can know
    the same program by its version folder ("2.1.140") or as the node that runs its script, so the words it was started
    with count too."""
    words = [name, *command[:2]] if name.casefold() == "node" else [name, *command[:1]]
    names = [Path(word).name.casefold().removesuffix(".exe") for word in words]
    return next((word for word in names if word in {"codex", "claude", "opencode"}), "")


def _active_turn_children(pid: int | None) -> list[int]:
    """Do not kill CLI turns with the service tree during a local update."""
    if not pid:
        return []
    import psutil
    try:
        owner = psutil.Process(pid)
        owner_command = owner.cmdline()
        children = owner.children(recursive=True)
        # Windows' venv redirector and its base-Python listener have the same
        # launch arguments. Neither is a one-shot agent, even when the OS names
        # the launcher as the port owner. Do not exclude genuine agent descendants.
        service_pids = {pid}
        for process in [owner.parent(), *children]:
            try:
                if process and process.cmdline()[1:] == owner_command[1:]:
                    service_pids.add(process.pid)
            except psutil.Error:
                continue  # gone, or the system itself: the parent of a service that an update started
    except psutil.NoSuchProcess:
        return []
    active = []
    # Connected Codex/Claude turns can run inside a persistent app-server,
    # without a one-shot CLI child. Read the real broker's ownership records.
    root = next((Path(arg[7:]) for arg in owner_command if arg.startswith("--root=") and arg[7:]), None)
    if "--root" in owner_command and owner_command.index("--root") + 1 < len(owner_command):
        root = Path(owner_command[owner_command.index("--root") + 1])
    if root is not None:
        database = root / ".agent_control/connected_chats.sqlite3"
        if database.is_file():
            import sqlite3
            from urllib.parse import quote
            # As state_recovery.database_address: the service that loads this script may be an older one without it.
            with sqlite3.connect("file:" + quote(str(database.resolve())) + "?mode=ro", uri=True, timeout=3) as db:
                # A running turn on Codex's detached app-server outlives the restart (codex_host); it is not waited for.
                placeholders = ",".join("?" * len(service_pids))
                busy = db.execute("SELECT pid, updated, json_extract(data, '$.agentProcess.pid'), "
                                  f"json_extract(data, '$.agentProcess.startedAt') FROM connected_session_runs WHERE pid IN ({placeholders}) AND "
                                  "state IN ('queued','running','waiting_approval','waiting_input') AND NOT (state='running' AND "
                                  "COALESCE(json_extract(data, '$.detachedHost'), 0))",
                                  list(service_pids)).fetchall()
            # A broker row is evidence of an active chat, rather than evidence
            # that the service Python itself is an agent. Return its recorded
            # owner so Apply can name and resume that chat.
            active.extend({row[0] for row in busy if not _agent_gone(*row[1:])})
    for child in children:
        if child.pid in service_pids:
            continue
        try:
            command = child.cmdline()
            joined = " ".join(command).casefold()
            native = "grant_agent.neyvia_agent_cli" in joined
            provider = _agent_program(child.name(), command)
            # A persistent provider server is not itself an active turn. Its
            # task CLI parent, when present, remains covered above.
            persistent = "app-server" in command or "--version" in command
            # A one-shot helper that keeps no session (the turn loop's warm second checker, browser and brief
            # models) is no chat turn: nothing could resume it, and it dies with the service as it should. A chat
            # turn always keeps its session (2 Nov: the warm checker made a surviving Codex turn look active).
            helper = "--no-session-persistence" in command and os.environ.get("NEYVIA_PROMOTE_HELPERS_ARE_TURNS") != "1"
            if native or (provider and not persistent and not helper):
                active.append(child.pid)
        except psutil.NoSuchProcess:
            continue
    return active


def _wait_for(port: int, marker: str, timeout: float) -> int | None:
    """Wait until the port is healthy and served by a process whose command line contains marker."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pid = _port_owner(port)
        if pid and marker in _command_line(pid) and _healthy(port):
            return pid
        time.sleep(1)
    return None


def _wait_for_release(port: int, manifest: dict, timeout: float, replaced_pid: int | None = None, logs: Path | None = None,
                      child: subprocess.Popen | None = None) -> int | None:
    """Confirm the specific launch, including when a release reuses service code.

    ``logs``: the launcher's folder, which gets one backend-<time>.err.log per start. A release that stops by itself
    again and again never comes up, so the wait ends then instead of keeping the app away for the whole ``timeout``.
    ``child``: the service this update started itself (_start_service); nothing starts that one a second time."""
    import psutil
    first = time.strftime("backend-%Y%m%d-%H%M%S.err.log")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pid = _port_owner(port)
        if pid and pid != replaced_pid:
            try:
                process = psutil.Process(pid)
                command = process.cmdline()
                if (manifest["entry"] in command
                        and "--static-root" in command
                        and command[command.index("--static-root") + 1] == manifest["staticRoot"]
                        and _healthy(port)):
                    return pid
            except (psutil.Error, OSError, ValueError, IndexError):
                pass
        if child is not None and child.poll() is not None:
            raise RuntimeError(f"release {manifest.get('stamp')} stopped by itself while it was starting")
        if logs and sum(log.name >= first for log in logs.glob("backend-*.err.log")) > 4:
            raise RuntimeError(f"release {manifest.get('stamp')} stopped by itself right after each of 4 starts")
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    return None


def _launch_marker(manifest: dict, running: str) -> str:
    """Text in the new process's command line that the one being replaced lacks. A release made by Apply update
    can run one release's service code with another's interface, so its own stamp may appear in neither path."""
    candidates = [manifest["stamp"]] if manifest.get("stamp") else []
    for key, depth in (("entry", 2), ("staticRoot", 0)):
        path = Path(str(manifest.get(key) or ""))
        if len(path.parents) > depth:
            candidates.append((path.parents[depth] if depth else path.parent).name)
    return next((stamp for stamp in candidates if stamp and stamp not in running), "installed")


class RestartNeeded(RuntimeError):
    """The running service must be left alone because no launcher is confirmed."""


def _venv_python(process, command: list[str]) -> Path | None:
    """The Python of the .venv a service was started with. Outside Windows it is a link, and the running program is the
    Python behind it, which has none of the packages in the .venv."""
    environment = process.environ()
    asked = Path(process.cwd()) / command[0] if os.sep in command[0] else None
    active = Path(environment["VIRTUAL_ENV"]) / "bin" / "python" if environment.get("VIRTUAL_ENV") and not asked else None
    behind = environment.get("__PYVENV_LAUNCHER__")  # a Python made as a Mac framework starts itself again under another name
    for python in (asked, active, Path(behind) if behind else None):
        if python and python.exists() and (python.parent.parent / "pyvenv.cfg").is_file():
            return python
    return None


def _restart_context(port: int) -> dict:
    """Read the running backend's launch inputs, never guess its data folder."""
    import psutil
    try:
        pid = _port_owner(port)
        if not pid:
            raise ValueError("No service is listening.")
        process = psutil.Process(pid)
        command = process.cmdline()
        entry = next(Path(word) for word in command if Path(word).name == "run_web_backend.py")
        if not entry.is_absolute():
            entry = Path(process.cwd()) / entry
        named = {} if {"--root", "--static-root"} <= set(command) and "--host" in command else process.environ()  # where the service looks itself
        root = (Path(command[command.index("--root") + 1]) if "--root" in command
                else Path(named.get("FLUXIO_WORKSPACE_ROOT") or entry.parent.parent)).resolve()
        web = (Path(command[command.index("--static-root") + 1]) if "--static-root" in command
               else Path(named.get("FLUXIO_STATIC_ROOT") or entry.parent.parent / "web/dist")).resolve()
        python = Path(process.exe())
        # On Windows a venv redirector owns the actual Python listener. Using
        # the listener's base executable would silently lose the installed deps.
        # Elsewhere the parent can be the system itself, which nobody may look into.
        parent = process.parent() if os.name == "nt" else None
        if os.name != "nt":
            python = _venv_python(process, command) or python
        if parent and parent.cmdline()[1:] == command[1:]:
            launcher = Path(parent.exe())
            if (launcher.parent.parent / "pyvenv.cfg").is_file():
                python = launcher
        if not (entry.exists() and web.exists()):
            # Its own release folders can be gone while it runs (11 Dec: an in-place reload left the process in folders
            # that a later prune removed). The supervisor's pointer names the release it would start; use that.
            pointed = json.loads((SUPERVISOR_STATE / "release.json").read_text(encoding="utf-8-sig")) if port == 47881 else {}
            if pointed.get("entry") and pointed.get("staticRoot"):
                entry, web = Path(pointed["entry"]), Path(pointed["staticRoot"])
        if not all(path.exists() for path in (entry, root, web, python)):
            raise ValueError("The running service's launch files are missing.")
        host = command[command.index("--host") + 1] if "--host" in command else named.get("NEYVIA_WEB_HOST") or named.get("FLUXIO_WEB_HOST")
        return {"pid": process.pid, "python": str(python), "root": str(root), "host": host or "127.0.0.1",
                "entry": str(entry.resolve()), "staticRoot": str(web), "stamp": "installed",
                "skipProofSelfCheck": "--skip-proof-self-check" in command,
                "skipRuntimeAutoUpdate": "--skip-runtime-auto-update" in command}
    except (psutil.Error, OSError, ValueError, StopIteration, IndexError, TypeError) as exc:
        raise RestartNeeded("Restart needed. Neyvia could not confirm how to start the service. The running app was left running.") from exc


def _supervisor_ready(state_dir: Path, port: int, context: dict) -> bool:
    import psutil
    try:
        record = json.loads((state_dir / "supervisor-ready.json").read_text(encoding="utf-8-sig"))
        process = psutil.Process(int(record["pid"]))
        return (record["port"] == port and Path(record["workspaceRoot"]).resolve() == Path(context["root"])
                and Path(record["stateDir"]).resolve() == state_dir.resolve()
                and Path(record["python"]).resolve() == Path(context["python"]).resolve()
                and abs(process.create_time() - float(record["startedAt"])) < 2
                and any(Path(word).name == "start-neyvia-controller.ps1" for word in process.cmdline()))
    except (psutil.Error, OSError, ValueError, KeyError, TypeError):
        return False


def _service_environment(pid: int, port: int) -> dict:
    """The settings the running service was started with. The update's own process leaves out the ones that name the
    folder and address of the live chats, and the next service needs them. Kept in memory only: it can hold keys."""
    import psutil
    try:
        environment = psutil.Process(pid).environ()
    except (psutil.Error, OSError):
        environment = {}
    if not environment:
        raise RestartNeeded("Restart needed. Neyvia could not confirm how to start the service. The running app was left running.")
    return {**environment, "NEYVIA_UI_BACKEND_URL": f"http://127.0.0.1:{port}"}


def _start_service(manifest: dict, context: dict, environment: dict, port: int, state_dir: Path) -> subprocess.Popen:
    """Off Windows there is no launcher beside the service: the update, which runs apart from the service it replaces,
    starts the next one itself. It goes on when the update ends, and the desktop program follows it by its port."""
    if _port_owner(port):
        raise RuntimeError("The running service still holds its port.")
    logs = sorted(state_dir.glob("backend-*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
    for old in logs[20:]:
        old.unlink(missing_ok=True)
    name = time.strftime("backend-%Y%m%d-%H%M%S")
    command = [context["python"], manifest["entry"], "--host", context.get("host") or "127.0.0.1", "--port", str(port), "--root", context["root"],
               "--static-root", manifest["staticRoot"]]
    command += [flag for key, flag in (("skipRuntimeAutoUpdate", "--skip-runtime-auto-update"),
                                       ("skipProofSelfCheck", "--skip-proof-self-check")) if context.get(key)]
    with (state_dir / f"{name}.out.log").open("ab") as said, (state_dir / f"{name}.err.log").open("ab") as failed:
        child = subprocess.Popen(command, cwd=context["root"], env=environment, stdin=subprocess.DEVNULL,
                                 stdout=said, stderr=failed, start_new_session=True)
    (state_dir / "service.json").write_text(json.dumps({"pid": child.pid, "at": time.time()}), encoding="utf-8")  # launch_neyvia.py goes on with it
    return child


def prepare_restart(port: int, state_dir: Path, timeout: float = 30) -> dict:
    """Confirm a live launcher before changing a pointer or stopping any chats.

    Installed desktop apps have no scheduled supervisor. Start the existing
    hidden controller beside the healthy child and wait for its acknowledgement.
    """
    context = _restart_context(port)
    if os.name != "nt":
        _service_environment(context["pid"], port)  # what the next start needs, or the reason why it cannot be done
        return context
    return _ensure_launcher(context, port, state_dir, timeout)


def _ensure_launcher(context: dict, port: int, state_dir: Path, timeout: float = 30) -> dict:
    """Also usable during rollback when no backend is left to inspect."""
    state_dir = state_dir.resolve()
    if _supervisor_ready(state_dir, port, context):
        return context
    script = LAUNCHER
    shell = shutil.which("powershell.exe") if os.name == "nt" else None
    if not shell or not script.is_file():
        raise RestartNeeded("Restart needed. Neyvia could not start its service launcher. The running app was left running.")
    state_dir.mkdir(parents=True, exist_ok=True)
    mutex = ("Local\\NeyviaRemoteControllerSupervisor" if state_dir == SUPERVISOR_STATE.resolve() and port == 47881
             else "Local\\NeyviaUpdate-" + hashlib.sha256(str(state_dir).encode()).hexdigest()[:20])
    command = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script),
               "-PythonExe", context["python"], "-Port", str(port), "-StateDir", str(state_dir),
               "-WorkspaceRoot", context["root"], "-BackendEntry", context["entry"],
               "-PollSeconds", "1", "-MutexName", mutex]
    # Test services preserve their explicit structural-only startup option.
    import psutil
    if context.get("skipProofSelfCheck"):
        command.append("-SkipProofSelfCheck")
    log = state_dir / "supervisor-start.log"
    try:
        with log.open("ab") as output:
            launcher = subprocess.Popen(command, cwd=script.parent.parent, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=output, **_hidden())
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _supervisor_ready(state_dir, port, context):
                return context
            if launcher.poll() is not None:
                break
            time.sleep(0.2)
    except OSError as exc:
        raise RestartNeeded("Restart needed. Neyvia could not start its service launcher. The running app was left running.") from exc
    # Do not leave an unacknowledged launcher that could start a different copy later.
    if launcher.poll() is None:
        _stop(launcher.pid)
        launcher.wait(timeout=10)
    raise RestartNeeded("Restart needed. Neyvia could not confirm its service launcher. The running app was left running.")


def serve(folder: Path, *, port: int = 47881, state_dir: Path = SUPERVISOR_STATE, timeout: float = 420, report=None,
          previous_manifest: dict | None = None, after_check: bool = False) -> int:
    """Point the supervisor at a release and swap the served process, rolling back on failure.

    The supervisor restarts whatever release.json names a few seconds after the
    served process exits; clients see a short reconnect, never a lost chat.
    """
    manifest = json.loads((folder / "release.json").read_text(encoding="utf-8"))
    if not Path(manifest["entry"]).is_file() or not Path(manifest["staticRoot"]).is_dir():
        raise ValueError("The new service is incomplete. The running app was left running.")
    try:
        fallback = prepare_restart(port, state_dir)
    except RestartNeeded as exc:
        if report:
            report("restart_needed", {"error": str(exc), "rollback": "not_required"})
        print(str(exc))
        return 4
    # The update worker is detached, but user/mission CLI turns can still be
    # owned by the old backend. Keep its pointer and service intact until they
    # finish. Waiting is visible and never starts a second update job.
    while turns := _active_turn_children(_port_owner(port)):
        if report:
            report("waiting_turns", {"activeTurnPids": turns, "rollback": "not_required"})
        import psutil
        try:
            psutil.Process(turns[0]).wait(timeout=1)
        except (psutil.NoSuchProcess, psutil.TimeoutExpired):
            pass  # The broker can finish a turn without exiting. Reobserve its rows.
    fallback = prepare_restart(port, state_dir)
    switch_started = time.time()
    pointer = state_dir / "release.json"
    # A pointer can be stale, corrupt or left at a failed candidate. Ground the
    # default rollback in the healthy process we observed; Apply may explicitly
    # supply its sealed snapshot of that prior code/interface composition.
    prior_manifest = previous_manifest or fallback
    if previous_manifest is None and pointer.is_file():
        try:
            pointed = json.loads(pointer.read_bytes())
            if all(Path(pointed[key]).resolve() == Path(fallback[key]).resolve() for key in ("entry", "staticRoot")):
                prior_manifest = pointed
        except (OSError, ValueError, KeyError, TypeError):
            pass
    prior_manifest = {**prior_manifest, "stamp": prior_manifest.get("stamp") or "installed"}
    previous = json.dumps(prior_manifest).encode()
    if not Path(prior_manifest["entry"]).is_file() or not Path(prior_manifest["staticRoot"]).is_dir():
        raise RestartNeeded("Restart needed. Neyvia could not prepare a working rollback. The running app was left running.")
    state_dir.mkdir(parents=True, exist_ok=True)
    temporary = pointer.with_name("release.json.tmp")
    temporary.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    os.replace(temporary, pointer)
    stopped, child, environment = False, None, None
    try:
        old = _port_owner(port)
        marker = _launch_marker(manifest, _command_line(old) if old else "")
        if os.name != "nt":
            environment = _service_environment(old or fallback["pid"], port)
        elif not _supervisor_ready(state_dir, port, fallback):
            raise RestartNeeded("The service launcher stopped before the switch.")
        if old:
            _stop(old, check=True)
        stopped = True
        if environment:
            child = _start_service(manifest, fallback, environment, port, state_dir)
        pid = _wait_for_release(port, manifest, timeout, replaced_pid=old, logs=state_dir, child=child)
        failures = _smoke(port) if pid else [f"release {marker} did not come up healthy within {int(timeout)}s"]
    except Exception as exc:
        failures = [f"Switch failed: {exc}"]
    if not failures:
        if report:
            report("switched", {"rollback": "not_needed", "servingStamp": marker})
        print(f"Serving release {marker} on port {port} (pid {pid}).")
        if after_check:
            # Apply runs the same check at its own end; only a hand-run serve asks for it here, so it never runs twice.
            from grant_agent.after_switch import check, root_of
            result = check(port, root_of(port))
            print(result["line"])
            # The sentence names the first failure; a hand-run serve has no details screen, so the rest go here
            # (2 Nov red case: a stale test item hid behind "1 more in the details").
            for row in [row for row in result.get("rows", []) if row.get("verdict") == "FAIL"][1:]:
                print(f"Also failed: {row['check']}: {row['reason']} What to do: {row.get('whatToDo', '')}")
        return 0
    print("Release failed its checks; rolling back:")
    try:
        logs = sorted(state_dir.glob("backend-*.err.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for log in logs[:3]:  # the newest can be empty: a start that has not said anything yet
            detail = log.read_text(encoding="utf-8", errors="replace").strip() if log.stat().st_mtime >= switch_started else ""
            if detail:
                failures.append(f"Candidate startup error ({log.name}, last 4000 characters):\n{detail[-4000:]}")
                break
    except OSError as exc:
        failures.append(f"Candidate startup log could not be read: {exc}")
    if report:
        report("rolling_back", {"error": "\n".join(failures), "rollback": "in_progress"})
    for failure in failures:
        print(f"  {failure}")
    prior = prior_manifest.get("stamp") or "installed"
    try:
        temporary.write_bytes(previous)
        os.replace(temporary, pointer)
        bad = _port_owner(port)
        prior = _launch_marker(prior_manifest, _command_line(bad) if bad else "")
        # taskkill can return without stopping the old process, or raise after
        # a partial stop. A healthy prior launch is already a successful recovery;
        # do not kill it again or require its PID to change.
        restored = _wait_for_release(port, prior_manifest, min(1, timeout))
        if not restored:
            if os.name == "nt":
                _ensure_launcher(fallback, port, state_dir)
            if child is not None and child.poll() is None:  # it may still be starting, without the port
                _stop(child.pid, check=True)
                bad = None if bad == child.pid else bad
            if bad and stopped:
                _stop(bad, check=True)
            child = _start_service(prior_manifest, fallback, environment, port, state_dir) if environment and not _port_owner(port) else None
            restored = _wait_for_release(port, prior_manifest, timeout, replaced_pid=bad if stopped else None, child=child)
    except Exception as exc:
        restored = None
        failures.append(f"Rollback failed: {exc}")
    print(f"Rolled back to {prior}: {'healthy' if restored else 'NOT healthy, check the service launcher log'}.")
    if report:
        report("failed", {"error": "\n".join(failures), "rollback": "restored" if restored else "unhealthy", "servingStamp": prior})
    return 3


def restart_supervisor() -> None:
    """Reload the supervisor script (needed once, when it gains release support)."""
    for action in ("/End", "/Run"):
        subprocess.run(["schtasks", action, "/TN", SUPERVISOR_TASK], capture_output=True, check=action == "/Run", **_hidden())
        time.sleep(2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    apply_parser = sub.add_parser("apply")
    apply_parser.add_argument("--write", action="store_true")
    apply_parser.add_argument("--paths", nargs="+", help="Only promote these product paths; other agents may have unrelated changes")
    choice = apply_parser.add_mutually_exclusive_group()
    choice.add_argument("--keep-live-changes", action="store_true", help="Keep them (merge first): apply only clean three-way merges")
    choice.add_argument("--overwrite-live-changes", action="store_true", help="Overwrite anyway: back up and replace the listed live changes")
    rollback_parser = sub.add_parser("rollback")
    rollback_parser.add_argument("stamp")
    sub.add_parser("release")
    gate_parser = sub.add_parser("gate")
    gate_parser.add_argument("--tree", choices=["sandbox", "main"], default="sandbox")
    gate_parser.add_argument("--workers", type=int, default=GATE_WORKERS)
    serve_parser = sub.add_parser("serve")
    serve_parser.add_argument("release_dir")
    serve_parser.add_argument("--port", type=int, default=47881)
    serve_parser.add_argument("--state-dir", default=str(SUPERVISOR_STATE))
    serve_parser.add_argument("--restart-supervisor", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "gate":
        report = run_gate(SANDBOX if args.tree == "sandbox" else MAIN, args.tree, args.workers)
        print(json.dumps(report, indent=1))
        return 0 if report["passed"] else 4
    if args.command == "release":
        build_release()
        return 0
    if args.command == "serve":
        if args.restart_supervisor:
            restart_supervisor()
        return serve(Path(args.release_dir), port=args.port, state_dir=Path(args.state_dir), after_check=True)
    if args.command == "status":
        for entry in plan():
            print(f"{entry['action']:<24} {entry['path']}")
        return 0
    if args.command == "apply":
        return apply(args.write, keep_live_changes=args.keep_live_changes, overwrite_live_changes=args.overwrite_live_changes, paths=args.paths)
    return rollback(args.stamp)


if __name__ == "__main__":
    sys.exit(main())
