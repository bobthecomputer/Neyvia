"""Activate hash-verified add-on payloads; never equate an archive with a runtime.

Recipes are shipped inside the backend, not accepted from downloaded manifests.
All children are hidden and every output remains inside the add-on version folder.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

from .durability import atomic_write_json
from .subprocess_utils import hidden_windows_subprocess_kwargs


def payload_root():
    from .runtimes.base import neyvia_managed_runtime_root
    override = os.environ.get("NEYVIA_ADDONS_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    # Add-ons already on D: stay there; a D: drive alone can be a USB stick, so new ones go beside Neyvia's other files.
    if os.name == "nt" and Path("D:/NeyviaRuns/addons/runtime").is_dir():
        return Path("D:/NeyviaRuns/addons/runtime")
    return neyvia_managed_runtime_root() / "addons"


def this_platform():
    """This computer as an add-on manifest names it: windows-x64, macos-arm64, macos-x64, linux-x64."""
    import platform
    system = "windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux"
    return system + ("-arm64" if platform.machine().casefold() in {"arm64", "aarch64"} else "-x64")


def for_this_computer(data):
    """The manifest with this system's files and recipe, or None when it has none for it.

    ``platforms`` holds one {files, totalSize, install} per system. A manifest without it is the same everywhere.
    """
    platforms = data.get("platforms")
    if platforms is None:
        return data
    name = this_platform()
    entry = platforms.get(name) or (platforms.get("windows-x64") if name == "windows-arm64" else None)  # Windows on Arm runs x64
    return {**{key: value for key, value in data.items() if key != "platforms"}, **entry} if entry else None


def venv_python(target):
    """The Python of an installed add-on's own environment."""
    return Path(target) / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


# The project's own release: only people with access to that repository can download from it.
PRIVATE_RELEASE = "https://github.com/bobthecomputer/Neyvia-Dogfood"
UNDELIVERABLE = {
    "dictation": "Neyvia can't download the offline speech engine for this computer yet. You can dictate with an OpenAI "
                 "API key (add it in Settings, Connections, then choose OpenAI in Settings, Speech) or with your "
                 "computer's own dictation.",
    "laya-weights": "Neyvia can't download LAYA's small model yet. You don't need it: "
                    "your chat model makes those small decisions instead.",
}


def undeliverable(identity, data):
    """One plain sentence when this add-on can't be downloaded and run on this computer, "" when it can.

    Read from the manifest: this system needs an entry whose every file has an address, a size and a SHA-256.
    """
    entry = for_this_computer(data)
    if entry is None or ("platforms" not in data and os.name != "nt"):  # the add-ons without "platforms" are Windows recipes
        return UNDELIVERABLE[identity]
    addresses = [str(row.get("url") or "") for row in entry["files"]]
    if not all(re.match(r"https://|file:", address) and row.get("size") and re.fullmatch(r"[0-9a-f]{64}", str(row.get("sha256")))
               for address, row in zip(addresses, entry["files"])):
        return UNDELIVERABLE[identity]
    if any(address.startswith(PRIVATE_RELEASE + "/") for address in addresses):
        from .source_marketplace import PRIVATE_SOURCE_REASON, source_access_reason
        reason = source_access_reason(PRIVATE_RELEASE)
        if reason:
            return UNDELIVERABLE[identity] if reason == PRIVATE_SOURCE_REASON else reason  # else GitHub didn't answer
    return ""


def bundled_recipe(source):
    """Only an exact, hash-pinned manifest in the shipped registry may execute."""
    from .component_install import REPO
    path = Path(source).resolve()
    for registry in ("onboarding_packs.json", "addon_components.json"):
        config = REPO / "config" / registry
        if not config.is_file():
            continue
        data = json.loads(config.read_text(encoding="utf-8"))
        for identity, relative in data.get("manifests", {}).items():
            candidate = (REPO / relative).resolve()
            expected = data.get("manifestSha256", {}).get(identity)
            if candidate == path and candidate.is_relative_to(REPO / "config") and expected:
                # A copy of the source can hold this text with either line ending; nothing else about it may differ.
                text = candidate.read_bytes().replace(b"\r\n", b"\n")
                if expected not in {hashlib.sha256(form).hexdigest() for form in (text, text.replace(b"\n", b"\r\n"))}:
                    raise ValueError("Bundled add-on manifest checksum failed")
                return (for_this_computer(json.loads(candidate.read_text(encoding="utf-8"))) or {}).get("install")
    return None


def _free_commit():
    """How much memory Windows can still promise to programs, in bytes; None when it does not say."""
    try:
        answer = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "[string](Get-CimInstance Win32_OperatingSystem).FreeVirtualMemory"],
            capture_output=True, text=True, encoding="utf-8", errors="console", timeout=30, **hidden_windows_subprocess_kwargs())
    except (OSError, subprocess.SubprocessError):
        return None
    return int(answer.stdout.strip()) * 1024 if not answer.returncode and answer.stdout.strip().isdigit() else None


def check_room(target, download_size, steps=()):
    """Say before the first byte when an add-on does not fit on the drive it goes to, instead of stopping half way.

    The programs inside take about five times their download, and the Python packages of an add-on that has some 4 GB.
    What an earlier attempt already left in its folder counts as done.
    """
    target = Path(target)
    kept = sum(path.stat().st_size for path in target.rglob("*") if path.is_file()) if target.is_dir() else 0
    packages = 4 * 1024**3 if any(step["kind"] == "venv" for step in steps) else 0
    needed = max(6 * download_size, download_size + packages) - kept
    folder = next((path for path in (target, *target.parents) if path.is_dir()), None)
    if folder is None:
        raise RuntimeError(f"The drive for this add-on is not connected: {target.anchor}")
    free = shutil.disk_usage(folder).free
    if free < needed:
        drive = f"on {folder.drive}" if folder.drive else "on this computer"
        raise RuntimeError(f"This needs about {needed / 1024**3:.1f} GB free {drive}, and {free / 1024**3:.1f} GB is free. "
                           "Make room, then try again.")


def wait_for_memory(report=lambda **kw: None, patience=600):
    """Before a heavy step on Windows: give other programs a few minutes to finish, then say what is wrong."""
    if os.name != "nt":
        return
    deadline = time.monotonic() + patience
    while (free := _free_commit()) is not None and free < 3 * 1024**3:
        if time.monotonic() >= deadline:
            raise RuntimeError("There is not enough free memory right now. Close some programs, then try again.")
        report(detail="Waiting for free memory. Closing some programs helps.")
        time.sleep(10)


def resource_gate(report=lambda **kw: None):
    """For the script that builds the add-ons on a shared Windows PC: wait, however long, until that PC has room.
    An install on someone's own computer uses check_room and wait_for_memory, which end."""
    if os.name != "nt":
        return
    next_notice = 0.0
    while True:
        commit = _free_commit()
        if commit is None:
            raise RuntimeError("Cannot read Windows free commit; heavy work was not started")
        disk = shutil.disk_usage("C:/").free
        if commit >= 3 * 1024**3 and disk >= 25.5 * 1024**3:
            return
        detail = f"Waiting for resources: {commit // 1048576} MB free commit; {disk // 1048576} MB free on C:"
        if time.monotonic() >= next_notice:
            print(detail, flush=True)
            report(detail=detail)
            next_notice = time.monotonic() + 300
        time.sleep(10)
        report()


def run(argv, *, cwd, env=None, timeout=1800, report=lambda **kw: None):
    process = subprocess.Popen([str(v) for v in argv], cwd=cwd, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace",
                               **hidden_windows_subprocess_kwargs())
    deadline = time.monotonic() + timeout
    while True:
        try:
            stdout, stderr = process.communicate(timeout=5)
            break
        except subprocess.TimeoutExpired:
            report()
            if time.monotonic() >= deadline:
                from .subprocess_utils import stop_owned_process
                stop_owned_process(process)
                raise TimeoutError(f"{Path(str(argv[0])).name} exceeded its installation time limit")
    if process.returncode:
        raise RuntimeError(f"{Path(str(argv[0])).name} failed ({process.returncode}): "
                           + (stderr or stdout)[-1500:])
    return stdout.strip()


def _short_folder(destination: Path) -> Path:
    """A fresh empty folder with a short path, on the destination's drive when its root is writable."""
    import tempfile
    try:
        parent = Path(destination.anchor) / ".nx-msi"
        parent.mkdir(exist_ok=True)
        return Path(tempfile.mkdtemp(dir=parent))
    except OSError:
        return Path(tempfile.mkdtemp(prefix="nxmsi-"))


def inside(root, relative):
    root = Path(root).resolve()
    if relative.startswith("glob:"):
        matches = [p for p in root.glob(relative[5:]) if p.is_file()]
        if len(matches) != 1:
            raise ValueError(f"Expected one installed entry point for {relative}; found {len(matches)}")
        relative = matches[0].relative_to(root)
    path = root / relative
    if not path.resolve().is_relative_to(root) or path.is_symlink() or path.is_junction():
        raise ValueError("Add-on recipe escapes its own folder")
    return path


def unzip(source, destination, report=lambda **kw: None, folder=""):
    """``folder``: the one folder everything in the archive is in; it is left out of the unpacked paths."""
    destination.mkdir(parents=True, exist_ok=True)
    prefix = folder + "/" if folder else ""
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if not info.filename.startswith(prefix):
                raise ValueError(f"Add-on archive has a file outside its folder {folder}")
            inside(destination, info.filename[len(prefix):])
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Add-on archive contains a symbolic link")
        for info in archive.infolist():
            output = inside(destination, info.filename[len(prefix):])
            if info.is_dir():
                output.mkdir(parents=True, exist_ok=True)
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as stream, output.open("wb") as out:
                while block := stream.read(1024 * 1024):
                    out.write(block)
                    report()


def checksum_error(target, listing):
    """What is wrong with the files this JSON file names under "artifact_sha256"; empty when all are beside it and unchanged."""
    from .neyvia_onboarding import _pack_snapshot_sha256
    path = inside(target, listing)
    try:
        expected = json.loads(path.read_text(encoding="utf-8"))["artifact_sha256"]
        for name, sha256 in expected.items():
            file = inside(path.parent, name)
            stamp = file.stat()
            if _pack_snapshot_sha256(str(file), stamp.st_size, stamp.st_mtime_ns) != sha256:
                return f"{name} was changed"
        return "" if expected else f"{listing} names no files"
    except FileNotFoundError as exc:
        return f"{Path(exc.filename or listing).name} is missing"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return f"{listing} can't be read"


def activate(target, recipe, report=lambda **kw: None):
    """Return only after every step and declared probe succeeds."""
    target = Path(target)
    results = []
    for step in recipe.get("steps", []):
        kind = step["kind"]
        if kind not in {"zip", "tar"}:  # these unpack a little at a time
            wait_for_memory(report)
        report(state="installing", detail=step["title"])
        if kind == "zip":
            unzip(inside(target, step["file"]), inside(target, step["to"]), report, step.get("folder", ""))
        elif kind == "tar":
            destination = inside(target, step["to"])
            destination.mkdir(parents=True, exist_ok=True)
            with tarfile.open(inside(target, step["file"])) as archive:
                # "links": "skip" leaves an archive's shortcuts out (Python for Mac has bin/python -> python3.12).
                members = [m for m in archive.getmembers() if not (m.issym() and step.get("links") == "skip")]
                for member in members:
                    inside(destination, member.name)
                    if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                        raise ValueError("Add-on tar archive contains a link or special file")
                for member in members:
                    archive.extract(member, destination, filter="data")
                    report()
        elif kind == "msi":
            destination = inside(target, step["to"])
            destination.mkdir(parents=True, exist_ok=True)
            # msiexec /a stops at 260 characters (error 1320, exit 1603) even with long paths on: Blender's deepest file
            # needs 174 under a 97-character pack folder. Unpack in a short folder, then move the tree in.
            staging = _short_folder(destination)
            try:
                run(["msiexec.exe", "/a", inside(target, step["file"]), "/qn", "/norestart",
                     "TARGETDIR=" + str(staging)], cwd=target, timeout=3600, report=report)
                for item in staging.iterdir():
                    landed = destination / item.name
                    if landed.is_dir():
                        shutil.rmtree(landed)
                    elif landed.exists():
                        landed.unlink()
                    shutil.move(str(item), str(landed))
                    report()
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        elif kind == "7zip":
            destination = inside(target, step["to"])
            destination.mkdir(parents=True, exist_ok=True)
            sevenzip = inside(target, step["extractor"])
            listing = run([sevenzip, "l", "-slt", inside(target, step["file"])], cwd=target)
            # The archive name precedes the member section in 7-Zip's listing.
            members = listing.split("----------", 1)[-1]
            for line in members.splitlines():
                if line.startswith("Path = "):
                    inside(destination, line[7:].replace("\\", "/"))
                if line.startswith(("Symbolic Link = ", "Hard Link = ")):
                    raise ValueError("Add-on archive contains a link")
            run([sevenzip, "x", inside(target, step["file"]), "-o" + str(destination), "-y"], cwd=target, timeout=3600, report=report)
        elif kind == "venv":
            venv = inside(target, step["to"])
            python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if not python.is_file():
                bootstrap = inside(target, step["python"]) if step.get("python") else sys.executable
                run([bootstrap, "-m", "venv", str(venv)], cwd=target, report=report)
            env = {**os.environ, "PIP_CACHE_DIR": str(target / "pip-cache"), "TMP": str(target / "tmp"),
                   "TEMP": str(target / "tmp"), "PYTHONNOUSERSITE": "1"}
            (target / "tmp").mkdir(exist_ok=True)
            env.pop("PYTHONPATH", None)
            requirements = step["requirements"]
            if step.get("cudaRequirements") and shutil.which("nvidia-smi"):
                gpu = run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], cwd=target, timeout=30)
                if gpu:
                    requirements = step["cudaRequirements"]
            run([python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--require-hashes",
                 "-r", inside(target, requirements)], cwd=target, env=env, timeout=7200, report=report)
        elif kind == "command":
            argv = [str(inside(target, arg[1:])) if arg.startswith("@") else
                    arg.replace("{target}", str(target)) for arg in step["argv"]]
            run(argv, cwd=target, timeout=step.get("timeout", 1800), report=report)
        else:
            raise ValueError(f"Unknown add-on activation step: {kind}")
    for probe in recipe.get("probes", []):
        if probe.get("checksums"):  # a pack of data: nothing in it runs, so its files are compared instead
            if problem := checksum_error(target, probe["checksums"]):
                raise ValueError(problem)
            results.append({"title": probe["title"], "checksums": probe["checksums"]})
            continue
        argv = [str(inside(target, arg[1:])) if arg.startswith("@") else
                arg.replace("{target}", str(target)) for arg in probe["argv"]]
        output = run(argv, cwd=target, timeout=180, report=report)
        if probe.get("contains") and probe["contains"] not in output:
            raise RuntimeError(f"{probe['title']} did not report the required runtime")
        results.append({"title": probe["title"], "output": output[-2000:]})
    if not results:
        raise ValueError("A runtime recipe must declare at least one probe")
    required = []
    for relative in recipe.get("requiredFiles", []):
        path = inside(target, relative)
        if not path.is_file():
            raise ValueError(f"Installed runtime is missing {relative}")
        required.append({"path": path.relative_to(target).as_posix(), "size": path.stat().st_size})
    from .component_install import sha256_file
    executables = {}
    for adapter, relative in recipe.get("executables", {}).items():
        path = inside(target, relative)
        if not path.is_file():
            raise ValueError(f"Installed tool entry point is missing: {relative}")
        executables[adapter] = {"path": path.relative_to(target).as_posix(), "sha256": sha256_file(path)}
    receipt = {"schema": "neyvia.addon-runtime/v1", "probes": results, "requiredFiles": required,
               "executables": executables}
    atomic_write_json(target / "runtime.json", receipt)
    return receipt


def installation_error(target):
    target = Path(target)
    try:
        receipt = json.loads((target / "runtime.json").read_text(encoding="utf-8"))
        if not receipt.get("probes"):
            return "Runtime activation has not completed; try again."
        for entry in receipt["requiredFiles"]:
            path = inside(target, entry["path"])
            if not path.is_file() or path.stat().st_size != entry["size"]:
                return f"Runtime file {entry['path']} is missing or changed; try again."
        for probe in receipt["probes"]:
            if probe.get("checksums") and (problem := checksum_error(target, probe["checksums"])):
                return problem
        return ""
    except (OSError, ValueError, KeyError):
        return "Runtime activation has not completed; try again."


def active(identity):
    """Installed paths shared by component status and the real model callers."""
    try:
        record = json.loads((payload_root() / identity / "active.json").read_text(encoding="utf-8"))
        target = Path(record["target"]).resolve()
        if not target.is_relative_to((payload_root() / identity).resolve()) or installation_error(target):
            return None
        return {**record, "target": str(target)}
    except (OSError, ValueError, KeyError):
        return None


def executable(adapter):
    """Resolve only installed and unchanged tools; leave OS PATH untouched."""
    from .component_install import sha256_file
    root = payload_root()
    if not root.is_dir():
        return None
    for folder in root.iterdir():
        record = active(folder.name) if folder.is_dir() else None
        if record:
            target = Path(record["target"])
            receipt = json.loads((target / "runtime.json").read_text(encoding="utf-8"))
            entry = receipt.get("executables", {}).get(adapter)
            if entry:
                path = inside(target, entry["path"])
                if sha256_file(path) != entry["sha256"]:
                    raise ValueError(f"Installed {adapter} checksum failed; repair the add-on")
                return str(path), {"managedInstallation": True, "runtimeIdentityVerified": True,
                                   "resolvedSha256": entry["sha256"], "addon": folder.name}
    return None


def shipped_manifest(identity):
    """This add-on's manifest, or None in a copy of Neyvia without it: a public copy leaves out what is not published."""
    from .component_install import REPO
    registry = REPO / "config/addon_components.json"
    if not registry.is_file():
        return None
    path = REPO / json.loads(registry.read_text(encoding="utf-8"))["manifests"][identity]
    return path if path.is_file() else None


def component_state(identity):
    from .component_install import components_root
    from .neyvia_onboarding import base_pack_status
    source, record = shipped_manifest(identity), active(identity)
    if source is None:
        return {"state": "current" if record else "not-installed", "installing": False, "actions": [],
                "detail": "Installed and verified." if record else UNDELIVERABLE[identity],
                **({"installedVersion": record["version"], "target": record["target"]} if record else {})}
    source = str(source)
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    if record:
        expected = data["version"]
        changed = record["version"] != expected and not undeliverable(identity, data)
        progress = base_pack_status(components_root() / identity)
        return {"state": "update-available" if changed else "current", "installedVersion": record["version"],
                "bundledVersion": expected, "detail": "A newer add-on is ready to install." if changed else "Installed and verified.",
                "installing": progress["state"] in {"starting", "running", "verifying", "installing"},
                "target": record["target"]}
    state = base_pack_status(components_root() / identity)
    installing = state["state"] in {"starting", "running", "verifying", "installing"}
    problem = "" if installing else undeliverable(identity, data)
    if not installing and (payload_root() / identity / "active.json").is_file():
        return {"state": "broken", "installing": False, "manifest": source, "progress": state,
                "detail": "Some of its files are missing or were changed. " + (problem or "Install it again to repair it."),
                **({"actions": []} if problem else {})}
    if problem:
        # Nothing to press: the row says why and what works instead. An earlier attempt's error adds nothing.
        return {"state": "not-installed", "installing": False, "actions": [], "detail": problem, "manifest": source}
    return {"state": "broken" if state["state"] == "failed" else "not-installed",
            "installing": installing,
            "detail": state.get("error") or state.get("detail") or "Ready to download and install.",
            "manifest": source, "progress": state}


def install_component(identity, *, worker=False):
    from .component_install import REPO, components_root
    from .neyvia_onboarding import _pack_dir, _status_base, _write_json, base_pack_status, load_manifest, run_download
    if not worker:
        current = component_state(identity)
        if current["state"] == "current" or current.get("installing"):
            return {"ok": True, "status": "installed" if current["state"] == "current" else "installing"}
        if current.get("actions") == []:
            return {"ok": False, "status": "unavailable", "detail": current["detail"]}
    manifest = load_manifest(str(shipped_manifest(identity)))
    root = components_root() / identity
    pack = _pack_dir(root)
    pack.mkdir(parents=True, exist_ok=True)
    if not worker:
        _write_json(pack / "status.json", {**_status_base(manifest, base_pack_status(root)),
                    "state": "starting", "heartbeat": time.time(), "error": ""})
        env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
        with (pack / "worker.log").open("ab") as log:
            subprocess.Popen([sys.executable, "-m", "grant_agent.addon_runtime", identity], cwd=REPO,
                             env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             **hidden_windows_subprocess_kwargs(new_process_group=True))
        return {"ok": True, "status": "installing"}
    state = run_download(root, manifest)
    if state["state"] != "done":
        return {"ok": False, "status": "failed", "detail": state.get("error", "Installation failed")}
    record = {"target": state["target"], "version": manifest["version"], "component": identity}
    atomic_write_json(payload_root() / identity / "active.json", record)
    return {"ok": True, "status": "installed", **record}


if __name__ == "__main__":
    outcome = install_component(sys.argv[1], worker=True)
    print(json.dumps(outcome), flush=True)
    raise SystemExit(0 if outcome["ok"] else 1)
