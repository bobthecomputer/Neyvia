"""Consented, hidden harness installation; progress and receipts share the Connections card."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import tool_discovery
from .component_install import atomic_write_json, neyvia_managed_runtime_root, now
from .runtimes.base import runtime_subprocess_env, runtime_which
from .subprocess_utils import cli_error_line, hidden_windows_subprocess_kwargs, windows_command_line

PACKAGES = {"claude-code": ("npm", "@anthropic-ai/claude-code", "claude"),
            "codex": ("npm", "@openai/codex", "codex"), "opencode": ("npm", "opencode-ai", "opencode"),
            "kimi-code": ("uv", "kimi-cli", "kimi"), "gptme": ("uv", "gptme", "gptme"),
            "github": ("release", "cli/cli", "gh")}
# GitHub's own tool as GitHub publishes it: one fixed release and the SHA-256 GitHub lists for each archive
# (gh_<version>_checksums.txt on the release page). Change the version and every sum together.
GH_VERSION = "2.108.0"
GH_DOWNLOADS = "https://github.com/cli/cli/releases/download/"
GH_ARCHIVES = {
    ("darwin", "arm64"): ("macOS_arm64", "1d64e18a3b08c9c22109179b4c7e71efee59851afdcf36a67f0dbedbb77dc509"),
    ("darwin", "amd64"): ("macOS_amd64", "6cbee34b495083414c5d24539741b1cd0628ac96f8ee1007ca205f1a4a3f50c4"),
    ("win32", "amd64"): ("windows_amd64", "fbf16c540c4c167fd0b55da15e52cd62ee47a36bdb54e3092583699eff301ef7"),
    ("win32", "arm64"): ("windows_arm64", "b5c83ab9c836e89ebbe779902495565903b9eddf98688c7bf4af8898693c087e"),
}
_lock = threading.RLock()
_prerequisite_lock = threading.Lock()  # not _lock: that one guards the progress text the screen reads
_jobs: dict[tuple[str, str], dict[str, Any]] = {}


def environment(root: Path) -> dict[str, str]:
    env = runtime_subprocess_env(root)
    managed = neyvia_managed_runtime_root()
    extra = [managed / "bin", *tool_discovery.own_node(managed), managed / "bootstrap" / "Scripts",
             managed / "bootstrap" / "bin", managed / "bootstrap" / "uv", Path.home() / ".local/bin"]
    if os.name == "nt":
        extra += [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links",
                  *tool_discovery.registry_path()]  # a prerequisite installer can change PATH while this backend runs
    env["PATH"] = tool_discovery.with_tool_folders(os.pathsep.join([*map(str, extra), env.get("PATH", "")]))
    env.update(UV_TOOL_DIR=str(managed / "python-tools"), UV_TOOL_BIN_DIR=str(managed / "bin"),
               UV_PYTHON_INSTALL_DIR=str(managed / "python"), UV_NO_PROGRESS="1", UV_PYTHON="3.12")
    return env


def command(name: str, root: Path) -> str:
    tool_discovery.adopt()  # what a card finds, chats and bridges must find too
    return shutil.which(name, path=environment(root)["PATH"]) or runtime_which(name, root) or ""


def _gh_archive() -> tuple[str, str] | None:
    """(file name, SHA-256) of GitHub's tool for this computer, or None where Neyvia has no checked download for it."""
    import platform
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower())
    name, digest = GH_ARCHIVES.get((sys.platform, arch), ("", ""))
    return (f"gh_{GH_VERSION}_{name}.zip", digest) if name else None


def installable(ident: str) -> bool:
    """Can Neyvia itself install this one on this computer? Cards promise and offer Install only then."""
    return ident in PACKAGES and (PACKAGES[ident][0] != "release" or _gh_archive() is not None)


def _node_build() -> tuple[str, str, str] | None:
    """(name in nodejs.org's list, name in the file, ending) of the Node.js for this computer, or None where Neyvia cannot
    bring its own copy. nodejs.org lists macOS builds as "osx-arm64-tar" and names the file "darwin-arm64"."""
    import platform
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower())
    if not arch:
        return None
    if os.name == "nt":
        return f"win-{arch}-zip", f"win-{arch}", ".zip"
    return (f"osx-{arch}-tar", f"darwin-{arch}", ".tar.gz") if sys.platform == "darwin" else None


def needs_own_node(ident: str) -> bool:
    """Does installing this one use a Node.js the person must have, because Neyvia cannot bring its own copy here?"""
    return PACKAGES[ident][0] == "npm" and _node_build() is None


def node_is_missing(ident: str, root: Path) -> bool:
    """Must the person get Node.js first?"""
    return needs_own_node(ident) and not command("npm", root)


def progress(service: Any, ident: str) -> dict[str, Any] | None:
    key = (str(service.bus.root), ident)
    with _lock:
        live = _jobs.get(key)
        if live:
            return dict(live)
    saved = service.bus.get("connections.install:" + ident)
    if saved and saved.get("state") == "installing":
        return {**saved, "state": "failed", "line": "Neyvia restarted before installation finished. Please retry."}
    return saved


def _line(text: str) -> str:
    text = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text).strip()
    text = re.sub(r"https?://\S+", "[download]", text)
    # Package-manager output only: keep account-like material out of the card.
    if re.search(r"secret|password|api.?key|access.?token|refresh.?token|authorization|sk-[\w-]+", text, re.I):
        return "Working…"
    return text[-240:]


def run_hidden(argv: list[str] | str, root: Path, emit: Callable[[str], None], *, timeout: float = 1800,
               env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Stream both pipes without blocking timeouts; kill only this child tree on timeout."""
    from .harness_auth_inventory import _kill_tree
    actual = argv
    if os.name == "nt" and isinstance(argv, list) and Path(argv[0]).suffix.lower() in {".cmd", ".bat"}:
        actual = windows_command_line(argv)
    output: list[str] = []
    errors: list[str] = []
    process = subprocess.Popen(actual, cwd=str(root), env=env or environment(root), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               errors="replace", **hidden_windows_subprocess_kwargs())

    def drain(stream: Any, lines: list[str]) -> None:
        for line in stream:
            lines.append(line)
            shown = _line(line)
            if shown:
                emit(shown)

    readers = [threading.Thread(target=drain, args=(process.stdout, output), daemon=True),
               threading.Thread(target=drain, args=(process.stderr, errors), daemon=True)]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=timeout)  # cold Python tools can spend >15 min downloading and extracting 100+ packages
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        raise RuntimeError("Installation took too long on this PC. Retry to continue with the downloaded packages.") from None
    finally:
        for reader in readers:
            reader.join(3)
    return subprocess.CompletedProcess(argv, process.returncode, "".join(output), "".join(errors))


def _require(argv: list[str], root: Path, emit: Callable[[str], None]) -> None:
    result = run_hidden(argv, root, emit)
    if result.returncode:
        from .cli_installer import offline
        if offline(str(result.stderr or "") + "\n" + str(result.stdout or "")):
            raise RuntimeError("The download could not finish. Check your internet connection and press Retry.")
        raise RuntimeError("The installer could not finish. " + (_line(result.stderr or result.stdout) or "Check your connection and retry."))


def _portable_node(root: Path, emit: Callable[[str], None]) -> None:
    """Node.js and npm as nodejs.org publishes them, checksum verified, in Neyvia's own folder: Windows and macOS."""
    import http.client
    import ssl
    import tarfile
    import urllib.error
    import urllib.request
    import zipfile
    from .component_install import unique_staging, sha256_file, swap_dir, write_receipt
    build = _node_build()
    if not build:
        raise RuntimeError("Neyvia needs Node.js to install this agent and cannot install it on this computer. "
                           "Get it from nodejs.org, then press Retry.")
    listed, named, ending = build
    emit("Downloading Node.js and npm from their official distributor…")
    base = "https://nodejs.org/dist/"
    stage = unique_staging(neyvia_managed_runtime_root() / "bootstrap", "node")
    try:
        try:
            with urllib.request.urlopen(base + "index.json", timeout=30) as response:
                releases = json.load(response)
            version = next((row["version"] for row in releases if row.get("lts") and listed in row.get("files", [])), "")
            if not version:
                raise RuntimeError("nodejs.org has no Node.js for this computer. Install it another way, then press Retry.")
            filename = f"node-{version}-{named}{ending}"
            with urllib.request.urlopen(base + version + "/SHASUMS256.txt", timeout=30) as response:
                hashes = dict((line.split()[1], line.split()[0]) for line in response.read().decode().splitlines() if line.strip())
            archive = stage / filename
            with urllib.request.urlopen(base + version + "/" + filename, timeout=90) as response, archive.open("wb") as target:
                shutil.copyfileobj(response, target)
                size = int(response.headers.get("Content-Length") or 0)
                if target.tell() < size:  # a cut connection only looks like an early end
                    raise ConnectionError("the download stopped early")
        except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError, ConnectionError, TimeoutError,
                LookupError, ValueError):  # the last two: a hotel's or company's own page came instead of the lists
            raise RuntimeError("Node.js could not be downloaded. Check your connection and retry, or get it from nodejs.org.") from None
        if sha256_file(archive) != hashes.get(filename):
            raise RuntimeError("Node's download did not pass its security check. Please retry.")
        if ending == ".zip":
            with zipfile.ZipFile(archive) as bundle:
                for member in bundle.namelist():
                    if not (stage / member).resolve().is_relative_to(stage.resolve()):
                        raise RuntimeError("The Node download contains an unsafe file path.")
                bundle.extractall(stage)
        else:
            try:
                with tarfile.open(archive) as bundle:
                    bundle.extractall(stage, filter="data")  # bin/npm is a link inside the archive; a path or link that leaves it is refused
            except tarfile.FilterError:
                raise RuntimeError("The Node download contains an unsafe file path.") from None
        staged = stage / filename.removesuffix(ending)
        if ending == ".zip":
            _require([str(staged / "node.exe"), "--version"], root, emit)
            _require([str(staged / "npm.cmd"), "--version"], root, emit)
        else:
            node = str(staged / "bin" / "node")
            _require([node, "--version"], root, emit)
            _require([node, str(staged / "bin" / "npm"), "--version"], root, emit)  # npm looks for node on the PATH, where this one is not yet
        live = stage.parent / "node"
        swap_dir(staged, live, stage.parent / "node-previous")
        write_receipt(None, {"component": "node-prerequisite", "version": version, "archiveSha256": hashes[filename],
                             "installedPath": str(live), "status": "passed"})
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def prerequisite(kind: str, root: Path, emit: Callable[[str], None]) -> str:
    name = "npm" if kind == "npm" else "uv"
    found = command(name, root)
    if found:
        return found
    if not _prerequisite_lock.acquire(blocking=False):
        emit("Waiting for another installation to finish…")
        _prerequisite_lock.acquire()
    try:
        # A second agent asked for at the same time waits here, then uses what the first one installed.
        return command(name, root) or _install_prerequisite(kind, name, root, emit)
    finally:
        _prerequisite_lock.release()


def _install_prerequisite(kind: str, name: str, root: Path, emit: Callable[[str], None]) -> str:
    winget = command("winget", root)
    if winget:
        emit("Installing Node.js and npm…" if kind == "npm" else "Installing the Python tool installer…")
        package = "OpenJS.NodeJS.LTS" if kind == "npm" else "astral-sh.uv"
        try:
            _require([winget, "install", "--id", package, "--exact", "--silent", "--accept-package-agreements",
                      "--accept-source-agreements", "--disable-interactivity"], root, emit)
        except (OSError, RuntimeError):
            # No administrator rights, a declined prompt or a company policy: the copies below need none of them.
            emit("Windows did not install it. Neyvia is getting its own copy…")
        found = command(name, root)
        if found:
            return found
    if kind == "uv":
        import sys
        emit("Installing the Python tool installer…")
        _require([sys.executable, "-P", "-m", "pip", "install", "--target", str(neyvia_managed_runtime_root() / "bootstrap"), "uv"], root, emit)
    else:
        _portable_node(root, emit)
    found = command(name, root)
    if not found:
        raise RuntimeError("The prerequisite was installed but cannot start yet. Restart Neyvia and retry.")
    return found


def install_package(ident: str, root: Path, emit: Callable[[str], None], approval_id: str, *, npm_version: str = "") -> str:
    if npm_version:
        # A previous verified npm install can differ from today's Install card (notably Kimi).
        from .cli_catalog import CATALOG
        entry = CATALOG[ident]
        kind, package, executable = entry.package_kind, entry.package_name, entry.command_name
        installer = command("npm", root)
        if not installer:
            raise RuntimeError("The installed agent needs npm to update. Open Connections to repair it.")
    else:
        kind, package, executable = PACKAGES[ident]
        if kind == "release":
            return _install_gh(root, emit)
        installer = prerequisite(kind, root, emit)
    if kind == "npm":
        from .cli_installer import perform_cli_action
        emit("Downloading and checking the official package…")

        def runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
            def log(line: str) -> None:
                if not line.startswith(("{", "}", "[", "]", '"')):
                    emit(line)
            return run_hidden(argv, Path(kwargs.get("cwd") or root), log, timeout=kwargs.get("timeout", 900))

        result = perform_cli_action(root, ident, "update" if npm_version else "install", version=npm_version or "latest", approved=True,
                                    approval_id=approval_id, npm_path=installer, runner=runner)
        if not result.get("ok"):
            raise RuntimeError(_line(result.get("detail") or "Installation failed. Please retry."))
    else:
        emit("Downloading the harness and its Python environment…")
        # PyPI's final 1.52 release is a migration stub: login/chat no longer run.
        # Keep the user's requested uv route on its last functional release.
        requirement = "kimi-cli==1.51.0" if ident == "kimi-code" else package
        _require([installer, "tool", "install", "--upgrade", requirement, "--python", "3.12"], root, emit)
    emit("Checking that the installed harness starts…")
    exe = result.get("launcherPath") if kind == "npm" else command(executable, root)
    if not exe:
        raise RuntimeError("The download finished but the harness was not found. Please retry.")
    version = run_hidden([exe, "--version"], root, lambda _: None, timeout=90)
    if version.returncode or not version.stdout.strip():
        raise RuntimeError(cli_error_line(version.stderr or version.stdout) or f"{executable} did not report its version.")
    if npm_version:
        from .runtime_auto_update import reported_version_error
        if error := reported_version_error(exe, version.stdout, npm_version):
            raise RuntimeError(error)
    if "no longer maintained" in (version.stdout + version.stderr).lower():
        raise RuntimeError("This Kimi package only shows a migration notice. Retry to install the working legacy CLI.")
    return _line(version.stdout.splitlines()[0])


def _gh_program() -> Path:
    return neyvia_managed_runtime_root() / "bin" / ("gh.exe" if os.name == "nt" else "gh")


def _install_gh(root: Path, emit: Callable[[str], None]) -> str:
    """GitHub's official release in Neyvia's own folder: a fixed version, a checked download, no admin rights."""
    import http.client
    import ssl
    import urllib.error
    import urllib.request
    import zipfile
    from .component_install import sha256_file, unique_staging, write_receipt
    found = _gh_archive()
    if not found:
        raise RuntimeError("Neyvia has no GitHub download for this computer. Get it from cli.github.com, then check again.")
    filename, expected = found
    program = _gh_program()
    stage = unique_staging(neyvia_managed_runtime_root() / "bootstrap", "gh")
    try:
        archive, staged = stage / filename, stage / program.name
        emit("Downloading GitHub's own tool from GitHub…")
        try:
            with urllib.request.urlopen(f"{GH_DOWNLOADS}v{GH_VERSION}/{filename}", timeout=60) as response, archive.open("wb") as target:
                size, done, shown = int(response.headers.get("Content-Length") or 0), 0, 0
                while chunk := response.read(1 << 18):
                    target.write(chunk)
                    done += len(chunk)
                    if size and done * 100 // size >= shown + 10:
                        shown = done * 100 // size
                        emit(f"Downloading GitHub's own tool from GitHub: {shown}%")
                if size and done < size:  # read() reports a cut connection only as an early end
                    raise ConnectionError("the download stopped early")
        except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError, ConnectionError, TimeoutError):
            raise RuntimeError("GitHub's tool could not be downloaded. Check your connection and retry, or get it from cli.github.com.") from None
        if sha256_file(archive) != expected:
            raise RuntimeError("GitHub's download did not pass its security check, so nothing was installed. Please retry.")
        with zipfile.ZipFile(archive) as bundle:
            # macOS archives wrap everything in one folder, Windows archives do not. Only the program is taken out.
            members = [row for row in bundle.infolist() if row.filename.split("/")[-2:] == ["bin", program.name]]
            if len(members) != 1:
                raise RuntimeError("GitHub's download does not hold its program. Get it from cli.github.com, then check again.")
            with bundle.open(members[0]) as source, staged.open("wb") as target:
                shutil.copyfileobj(source, target)
        staged.chmod(0o755)
        emit("Checking that GitHub's tool starts…")
        answer = run_hidden([str(staged), "--version"], root, lambda _: None, timeout=90)
        if answer.returncode or GH_VERSION not in answer.stdout:
            raise RuntimeError(cli_error_line(answer.stderr or answer.stdout) or "GitHub's tool does not start on this computer.")
        program.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(10):
            try:
                os.replace(staged, program)
                break
            except PermissionError:  # Windows: a virus scan of the new file, or the old copy still running
                if attempt == 9:
                    raise RuntimeError("GitHub's tool is in use right now. Wait a moment and retry.") from None
                time.sleep(.5)
        write_receipt(None, {"component": "github-cli", "version": GH_VERSION, "archiveSha256": expected,
                             "installedPath": str(program), "status": "passed"})
        return _line(answer.stdout.splitlines()[0])
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _update_gh(root: Path, marker: Path) -> dict[str, Any] | None:
    """Neyvia's own copy follows the release this Neyvia carries. A copy the person installed is theirs to update."""
    from .runtime_updates import compare_npm_versions
    try:
        settings = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(settings, dict) or settings.get("autoUpdate") is not True or not _gh_program().is_file() or not _gh_archive():
        return None
    row = {"package": PACKAGES["github"][1], "runtimeId": "github", "source": "managed", "before": str(settings.get("version") or "")}
    known = re.search(r"(?<!\d)\d+\.\d+\.\d+", row["before"])
    if known and compare_npm_versions(known.group(), GH_VERSION) >= 0:
        return {**row, "status": "skipped", "reason": "already_current"}
    from .tool_update_question import WAITING, must_wait
    if must_wait("github", "managed", row["before"], GH_VERSION):
        return {**row, **WAITING}
    if _update_in_use(str(_gh_program()).casefold(), "", "neyvia-gh"):
        return {**row, "status": "deferred", "reason": "in_use_retry_later"}
    try:
        version = _install_gh(root, lambda _: None)
    except Exception as exc:  # noqa: BLE001 - the working copy stays; the reason is shown
        error = _line(str(exc))
        return {**row, "status": "failed", "reason": error, "message": f"gh update failed. {error}"}
    atomic_write_json(marker, {**settings, "version": version, "updatedAt": now()})
    return {**row, "status": "updated", "after": version}


def _label(ident: str) -> str:
    from .connections_catalog import SPECS
    return next((spec["label"] for spec in SPECS if spec["id"] == ident), ident)


def open_question(service: Any, ident: str) -> dict[str, Any] | None:
    """The install question of this card that nobody answered yet, so a card opened again can show it."""
    identity = str(service.bus.get("connections.install-question:" + ident) or "")
    asked = (service.bus.get("approval:" + identity) or {}) if identity else {}
    if not asked or asked.get("resolvedAt"):
        return None
    return {"approvalId": identity, "question": asked.get("title") or "", "detail": asked.get("description") or ""}


def approve_and_install(service: Any, identity: str, asked: dict[str, Any]) -> dict[str, Any]:
    """Yes in the bell or on the phone is the same answer as Yes on the card: the install it was about starts.

    Both happen under one lock: an agent that asks again in between would leave the same question open once more."""
    from .neyvia_connections import request
    with _lock:
        with service.lock:
            answer = service._approve(identity)
        if service.backend is not None:  # None in a chat's own tool process: there the agent that asked goes on with this yes
            try:
                request(service.backend, service, {"operation": "install", "id": str((asked.get("details") or {}).get("id") or ""),
                                                   "approvalId": identity, "consent": True, "fromClick": True}, "POST")
            except (OSError, RuntimeError, ValueError) as exc:
                service.bus.emit("notify", {"level": "warning", "message": _line(str(exc))})
    return answer


def dismiss_install(service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Close this one inline request. 'Not now' must not block a future setup."""
    ident, identity = str(args.get("id") or ""), str(args.get("approvalId") or "")
    if args.get("fromClick") is not True or ident not in PACKAGES or not identity:
        raise ValueError("Choose Not now on a pending installation.")
    with _lock, service.lock:
        bus = service.owner_bus()
        request = bus.get("approval:" + identity, {})
        if (request.get("key") != "connections-install:" + ident
                or (request.get("details") or {}).get("package") != PACKAGES[ident][1]):
            raise ValueError("The install request does not match this provider.")
        if not request.get("resolvedAt"):
            service.resolve_approval(identity, request, "decline")
            bus.emit("approval.closed", {"approvalId": identity})
    return {"ok": True, "id": ident}


def install(service: Any, args: dict[str, Any], finished: Callable[[str], None]) -> dict[str, Any]:
    ident = str(args.get("id") or "")
    if args.get("fromClick") is not True or not installable(ident):
        raise ValueError("Use Install on a supported harness card.")
    root = Path(service.bus.root)
    key = (str(root), ident)
    approval_key = "connections-install:" + ident
    with _lock:
        if _jobs.get(key, {}).get("state") == "installing":
            return {"ok": True, "started": False, "install": dict(_jobs[key])}
        previous = progress(service, ident) or {}
        # Retry is the same download the person already approved, including after a restart.
        retired = ident == "kimi-code" and "1.52.0" in str(previous.get("version", ""))
        retry_approval = previous.get("approvalId") if previous.get("state") == "failed" or retired else None
        if previous.get("state") == "failed" and not retry_approval:
            # Earlier install receipts did not keep the approval ID. An existing job was
            # only written after consent; recover its exact fixed-package approval.
            with service.bus.connect() as db:
                requests = db.execute("SELECT key,value FROM state WHERE key LIKE 'approval:%'").fetchall()
            for row in requests:
                record = json.loads(row["value"])
                if (record.get("key") == approval_key and record.get("decision") == "approve"
                        and (record.get("details") or {}).get("package") == PACKAGES[ident][1]):
                    retry_approval = row["key"][9:]
                    break
        approval_id = str(args.get("approvalId") or "")
        if approval_id and approval_id == previous.get("approvalId") and previous.get("state") == "completed" and not retired:
            return {"ok": True, "started": False, "install": previous}  # this yes has already installed it
        if retry_approval and not args.get("consent"):
            approval_id = str(retry_approval)
        approved = service.bus.get("approval:" + approval_id, {}) if approval_id else {}
        # consent=true is the person's own press on the card. From an agent it is only a claim: the saved answer must be Yes.
        unanswered = args.get("byAgent") is True and approved.get("decision") != "approve"
        if (unanswered or not (args.get("consent") is True or retry_approval) or approved.get("key") != approval_key
                or approved.get("decision") == "decline" or (approved.get("details") or {}).get("package") != PACKAGES[ident][1]):
            service.bus.put("grant:" + approval_key, False)
            if args.get("byAgent") is not True:  # an earlier No in the bell never blocks the person's own Install button
                service.bus.put("denied:" + approval_key, False)
            # The text asks too: a notice drops the title's question mark, and some lists show only the text.
            title, question = (("Install GitHub's tool?", "Neyvia downloads GitHub's own tool from GitHub into Neyvia's folder. Install it?")
                               if PACKAGES[ident][0] == "release" else
                               (f"Install {_label(ident)}?", f"Neyvia downloads {_label(ident)} and anything it needs, then checks that it starts. Install it?"))
            refusal = service.require_approval(approval_key, question,
                                               {"id": ident, "package": PACKAGES[ident][1], "hidden": True}, always_ask=True, title=title)
            service.owner_bus().put("connections.install-question:" + ident, (refusal or {}).get("approvalId") or "")
            return {**(refusal or {}), "ok": True, "needsConsent": True}
        with service.lock:
            service._approve(approval_id)  # not approve(): that would start this same install a second time
        service.bus.put("grant:" + approval_key, False)  # one consent, one install attempt
        service.bus.emit("approval.closed", {"approvalId": approval_id})
        _jobs[key] = {"state": "installing", "line": "Preparing installation…", "startedAt": now(), "approvalId": approval_id}

    def emit(line: str) -> None:
        with _lock:
            _jobs[key]["line"] = line
            snapshot = dict(_jobs[key])
        service.bus.put("connections.install:" + ident, snapshot)

    def worker() -> None:
        try:
            version = install_package(ident, root, emit, approval_id)
            tool_discovery.adopt()
            atomic_write_json(neyvia_managed_runtime_root() / "connections" / (ident + ".json"),
                              {"id": ident, "version": version, "installedAt": now(), "autoUpdate": True})
            with _lock:
                _jobs[key].update(state="completed", line="Installed and checked.", version=version, completedAt=now())
            finished(ident)
        except Exception as exc:
            with _lock:
                line = _line(str(exc))  # "Working…" stands for text that may not be shown, and is no reason
                _jobs[key].update(state="failed", line=line if line not in {"", "Working…"} else "Installation failed. Please retry.", completedAt=now())
        finally:
            service.bus.put("connections.install:" + ident, dict(_jobs[key]))

    emit("Preparing installation…")
    threading.Thread(target=worker, name="connections-install-" + ident, daemon=True).start()
    return {"ok": True, "started": True, "install": progress(service, ident)}


def update_label(root: Path, ident: str, version: str = "") -> str:
    if ident == "kimi-code":
        release = re.search(r"\b(\d+)\.(\d+)", version)
        if not release:
            return "Kimi's version could not be read."
        if release and int(release.group(1)) >= 2:
            return "Native Kimi Code: use its official updater"
        return "Legacy Kimi CLI: the provider has stopped updating it"
    if ident == "github" and not _gh_program().is_file():
        return "Neyvia updates only the copy it installs itself"
    from .runtime_auto_update import tool_update_admission
    admission = tool_update_admission(root)
    if admission["reason"] == "owner_approval_required":
        return "Neyvia asks you before it updates it"
    return "Neyvia keeps it updated" if admission["allowed"] else "Automatic updates are paused. Enable tool updates in Settings." if admission["policy"] != "allow" else "Automatic updates paused in this workspace"


def _external_python_tools(root: Path) -> dict[str, tuple[list[str], dict[str, str]]]:
    """Find user-owned uv/pipx tools without installing anything that is absent."""
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(Path.home() / ".local/bin"), env.get("PATH", "")])
    tools: dict[str, tuple[list[str], dict[str, str]]] = {}
    uv = command("uv", root)
    if uv:
        done = run_hidden([uv, "tool", "list"], root, lambda _: None, timeout=30, env=env)
        if done.returncode == 0 and re.search(r"^gptme\s+v", done.stdout, re.M):
            tools["gptme"] = ([uv, "tool", "upgrade", "gptme"], env)
    pipx = command("pipx", root)
    if pipx:
        done = run_hidden([pipx, "list", "--json"], root, lambda _: None, timeout=30, env=env)
        try:
            installed = json.loads(done.stdout).get("venvs", {}) if done.returncode == 0 else {}
            if "gptme" in installed and "gptme" not in tools:
                tools["gptme"] = ([pipx, "upgrade", "gptme"], env)
        except ValueError:
            pass
    return tools


def _update_in_use(target: str, launcher: str, package: str) -> bool:
    try:
        import psutil
        package_path = re.compile(r"[\\/]" + re.escape(package) + r"[\\/]", re.I)
        return any(target in (line := " ".join([p.info.get("exe") or "", *(p.info.get("cmdline") or [])]).casefold())
                   or bool(launcher and launcher in line) or bool(package_path.search(line))
                   for p in psutil.process_iter(["exe", "cmdline"]))
    except Exception:  # an unreadable process list cannot establish that the package is free
        return True


def _update_one(root, ident, package, executable, npm, marker, user_tool, managed):
    from .cli_installer import _launcher_path
    from .runtime_auto_update import _can_install, _version_probe, npm_update_release, tool_update_admission
    from .runtime_updates import compare_npm_versions, latest_npm_release, latest_pypi_release
    from .tool_update_question import WAITING, looking, must_wait
    attempts = 0
    try:
        target = Path(npm["installDir"]) if npm else managed / "python-tools" / package
        launcher = str(_launcher_path(managed, executable))
        if npm:
            release = npm_update_release(package, latest_npm_release)
            if release.get("paused"):
                return {"package": package, "status": "skipped", "reason": release["paused"]}
            latest = release.get("version")
            if not latest:
                return {"package": package, "status": "deferred", "reason": "latest_version_unknown"}
            before = npm["version"]
            if compare_npm_versions(before, latest) >= 0:
                fault = _version_probe(root, launcher, environment(root), package=package,
                                       modules=target / "node_modules", expected=npm["version"])
                if not fault:
                    return {"package": package, "status": "skipped", "before": before, "reason": "already_current"}
                latest = before  # repair a newer installation without downgrading it
        else:
            if user_tool:
                argv, env = user_tool
                launcher = shutil.which(executable, path=env["PATH"]) or ""
            else:
                uv = command("uv", root)
                if not uv:
                    raise RuntimeError("uv is required to upgrade this managed tool.")
                argv, env = [uv, "tool", "upgrade", package], environment(root)
                launcher = str(managed / "bin" / (executable + (".exe" if os.name == "nt" else "")))
            if not launcher or not Path(launcher).is_file():
                return {"package": package, "status": "skipped", "reason": "missing_launcher"}

            def python_version():
                checked = run_hidden([launcher, "--version"], root, lambda _: None, timeout=90, env=env)
                if checked.returncode or not checked.stdout.strip():
                    raise RuntimeError(cli_error_line(checked.stderr) or "The tool did not report its version.")
                return _line(checked.stdout.splitlines()[0])

            before = python_version()
            if looking():  # uv and pipx install what they find, so ask the package index first
                latest = latest_pypi_release(package)
                if not latest:
                    return {"package": package, "status": "deferred", "reason": "latest_version_unknown"}
                known = re.search(r"\d+(?:\.\d+)+", before)
                if known and compare_npm_versions(known[0], latest) >= 0:
                    return {"package": package, "status": "skipped", "before": before, "reason": "already_current"}
        if looking() and must_wait(ident, target if npm or not user_tool else "own", before, latest):
            return {"package": package, "before": before, **WAITING}

        def busy():
            return _update_in_use(str(target).casefold(), launcher.casefold(), package)

        for attempt in (1, 2):
            if not tool_update_admission(root)["allowed"]:
                return {"package": package, "status": "blocked"}
            if not _can_install(root, ident, busy, None):
                return {"package": package, "status": "deferred", "reason": "in_use_retry_later"}
            attempts = attempt
            try:
                if not npm:
                    done = run_hidden(argv, root, lambda _: None, env=env)
                    if done.returncode:
                        raise RuntimeError(cli_error_line(done.stderr or done.stdout) or "The installer failed.")
                    version = python_version()
                    if version == before:
                        return {"package": package, "status": "skipped", "before": before, "reason": "already_current"}
                else:
                    version = install_package(ident, root, lambda _: None, "owner-tool-updates", npm_version=latest)
            except RuntimeError:
                if attempt == 1:
                    continue
                raise
            if not user_tool:
                atomic_write_json(marker, {"id": ident, "version": version, "updatedAt": now(), "autoUpdate": True})
            return {"package": package, "status": "updated", "before": before, "after": version, "attempts": attempts}
    except Exception as exc:
        error = _line(str(exc))
        return {"package": package, "status": "failed", "reason": error, "attempts": attempts,
                "message": f"{executable} update failed. {error}" + (
                    f" If {executable} no longer starts, its row in Settings, Connections offers Reinstall." if installable(ident) else "")}


def update_installed(root: Path, *, record: bool = True) -> dict[str, Any]:
    """Called by the existing hourly updater, under its owner/environment policy."""
    from .cli_catalog import CATALOG
    from .cli_installer import load_manifest
    from .runtime_auto_update import tool_update_admission, record_tool_update
    admission = tool_update_admission(root)
    if not admission["allowed"]:
        return {"status": "blocked", **admission}
    rows = []
    managed = neyvia_managed_runtime_root()
    # Only the catalog supplies package names. A stale Connections marker must never reinstall an uninstalled CLI.
    packages = {ident: (entry.package_kind, entry.package_name, entry.command_name)
                for ident, entry in CATALOG.items()
                if entry.package_kind == "npm" and entry.package_name and entry.command_name}
    packages.update({ident: spec for ident, spec in PACKAGES.items() if spec[0] == "uv" and ident not in packages})
    for ident, (kind, package, executable) in packages.items():
        if not tool_update_admission(root)["allowed"]:
            rows.append({"package": package, "status": "blocked"})
            break
        marker = managed / "connections" / (ident + ".json")
        if marker.is_file():
            try:
                settings = json.loads(marker.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                settings = None
            if not isinstance(settings, dict) or settings.get("id") != ident or settings.get("autoUpdate") is not True:
                rows.append({"package": package, "status": "skipped", "reason": "automatic_updates_not_enabled"})
                continue
        npm = user_tool = None
        if kind == "npm":
            npm = load_manifest(ident)
            if not npm:
                if ident == "kimi-code" and marker.is_file():
                    rows.append({"package": "kimi-cli", "status": "skipped", "reason": "legacy_kimi_archived"})
                continue
            if (npm.get("state") != "active" or npm.get("runtimeId") != ident or npm.get("package") != package
                    or npm.get("commandName") != executable or not npm.get("version")
                    or not Path(npm["installDir"]).is_dir() or npm.get("autoUpdate") is False):
                rows.append({"package": package, "status": "skipped", "reason": "inactive_managed_install"})
                continue
        elif not (marker.is_file() and (managed / "python-tools" / package).is_dir()):
            try:
                user_tool = _external_python_tools(root).get(package)
            except (OSError, RuntimeError, ValueError) as exc:
                rows.append({"package": package, "status": "failed", "reason": _line(str(exc))})
                continue
            if not user_tool:
                continue
        row = _update_one(root, ident, package, executable, npm, marker, user_tool, managed)
        rows.append({**row, "runtimeId": ident, "source": "external" if user_tool else "managed"})
        if row["status"] == "blocked":
            break
    if tool_update_admission(root)["allowed"] and (row := _update_gh(root, managed / "connections" / "github.json")):
        rows.append(row)
    receipt = {"schema": "neyvia.connection-updates/v1", "completedAt": now(), "clis": rows,
               "updatedCount": sum(row["status"] == "updated" for row in rows),
               "status": next((state for state in ("failed", "blocked", "deferred") if any(
                   row["status"] == state for row in rows)), "passed")}
    messages = [row["message"] for row in rows if row.get("message")]
    if messages:
        receipt["message"] = "\n".join(messages)
    atomic_write_json(managed / "connections" / "updates.json", receipt)
    if record:
        record_tool_update(root, receipt)
    return receipt
