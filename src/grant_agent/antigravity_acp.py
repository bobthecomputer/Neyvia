"""Gemini on the person's own Google AI subscription, through Google's own Antigravity agent, with a warning first.

Since June 2026 a personal Google AI Pro/Ultra subscription is served only inside Google's own Antigravity tools; the
Gemini API (gemini_google.py) bills a Cloud project at API prices. T3 Code reaches the subscription by running
**Google's official Antigravity ACP agent** (``agy-acp-server``, published by Google LLC in the Agent Client Protocol
registry for editors such as Zed), which signs in with Google itself. Neyvia uses Google's Antigravity CLI in ACP mode.

* Install uses the official CLI and verifies new downloads against Google's published SHA-512 digest. Older
  installations may use the pinned ACP registry package. Model discovery and chat use the recorded installation.
* **Risk, said and accepted first**: Google has not confirmed that apps other than its own may use a personal
  subscription this way, and a reply on Google's forum called it a terms violation. Nothing installs, signs in or
  runs until Paul turns on "I accept this risk" on the card; the warning stays on the card and in the picker.
* **Sign-in**: the agent's own ACP ``authenticate`` with its Google-account method (read from ``initialize``, never
  guessed); the sign-in page opens in Paul's browser and returns to the agent on 127.0.0.1. Neyvia never sees or
  stores Google tokens; the agent keeps them.
* **Models**: the choices advertised by the signed-in agent for this account.
* **Chats**: an ``antigravity`` harness in Neyvia runs each turn over ACP (harness_acp.py) with the bound read-only
  Neyvia tools, like Grok Build and Prime Agent. Quota and plan tier are Google's; Neyvia never falls back to an API
  key to get past a subscription limit.

Store: <state>/.agent_control/antigravity/ (settings.json, status.json, models.json).
"""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

SCHEMA = "neyvia.antigravity.v1"
HARNESS_ID = "antigravity"
COMMAND = "agy-acp"
VERSION = "1.5.2"
REGISTRY_URL = "https://raw.githubusercontent.com/agentclientprotocol/registry/main/antigravity-acp/agent.json"
_BASE = "https://dl.google.com/agy-extensions/releases/"
BINARIES = {
    "darwin-aarch64": (_BASE + "macos/agy-acp-server-1.5.2-darwin-arm64.zip", "./agy_acp_server.par", [], "123a16d5c40a8ac99e20f01a62b68dd860fd96b1c528dfb8eaa37ca8733d4845"),
    "darwin-x86_64": (_BASE + "macos/agy-acp-server-1.5.2-darwin-x86_64.zip", "./agy_acp_server.par", [], "92addb5580577b5356d35484d72d1a113d9c5312ad766bcb304983aa8e3fbb06"),
    "linux-x86_64": (_BASE + "linux/agy-acp-server-1.5.2-linux-x86_64.zip", "./agy_acp_server.par", ["--uid="], "99dd8612450805011619d7b8447ce374c289e00549d8557f36790e1dd6256852"),
    "linux-aarch64": (_BASE + "linux/agy-acp-server-1.5.2-linux-arm64.zip", "./agy_acp_server.par", ["--uid="], "e729e05ef54ef0763e48900032466b47fa7c9939cde257f93ba49410ab577acb"),
    "windows-x86_64": (_BASE + "windows/agy-acp-server-1.5.2-windows-x86_64.zip", "./agy_acp_server.exe", [], "5cbadd4f4df698572473d8890fc26ec2dc1724501f06e3a963941daec2bd21d6"),
    "windows-aarch64": (_BASE + "windows/agy-acp-server-1.5.2-windows-arm64.zip", "./agy_acp_server.exe", [], "8a4b2ea8df2ffefae33309348752e9119d21a6d36090c0eb48631c2e8f5781ab"),
}
WARNING = ("Uses your Google AI Pro or Ultra subscription through Google's official Antigravity agent, the way T3 Code "
           "and Zed do. Google has not confirmed that apps other than its own may use a personal subscription like "
           "this, and a reply on Google's developer forum called it a terms violation: your Google account could be "
           "limited or suspended. For no risk, use the Gemini API door (API pricing on your own Cloud project).")
HOSTS = ["accounts.google.com"]
_lock = threading.RLock()
_signins: dict[str, dict[str, Any]] = {}


# ------------------------------------------------------------------------------------------ store

def folder(root: str | Path) -> Path:
    from .ui_command_bus import state_root
    path = state_root(Path(root)) / ".agent_control" / "antigravity"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temp, path)


def accepted(root: str | Path) -> bool:
    return bool(_read(folder(root) / "settings.json", {}).get("acceptedRisk"))


def accept(root: str | Path, yes: bool = True) -> dict[str, Any]:
    """Paul's own switch on the card: the risk sentence is what he accepts, with the time."""
    settings = _read(folder(root) / "settings.json", {})
    settings.update(acceptedRisk=bool(yes), acceptedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) if yes else "",
                    acceptedWarning=WARNING if yes else "")
    _write(folder(root) / "settings.json", settings)
    if not yes:
        with _lock:
            ids = [key for key, row in _signins.items() if row.get("root") == str(root)]
        for key in ids:
            cancel_signin(key)
    return {"ok": True, "acceptedRisk": bool(yes)}


def _require_accepted(root: str | Path) -> None:
    if not accepted(root):
        raise PermissionError("Turn on 'I accept this risk' on the Antigravity card first. " + WARNING)


# ------------------------------------------------------------------------------------------ install

def platform_key(system: str | None = None, machine: str | None = None) -> str:
    # The platform module starts a command program on Windows to answer (3.9 s of the first chat list on a busy PC).
    system = (system or {"win32": "windows"}.get(sys.platform, sys.platform)).lower()
    machine = (machine or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()).lower()
    arch = "aarch64" if machine in {"arm64", "aarch64"} else "x86_64"
    return {"darwin": "darwin", "linux": "linux", "windows": "windows"}.get(system, system) + "-" + arch


def runtime_root() -> Path:
    from .runtimes.base import neyvia_managed_runtime_root
    return neyvia_managed_runtime_root()


def install_dir(base: Path | None = None) -> Path:
    return (base or runtime_root()) / "antigravity-acp" / VERSION


def launcher_path(base: Path | None = None) -> Path:
    return (base or runtime_root()) / "bin" / (COMMAND + (".cmd" if os.name == "nt" else ""))


def _download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "Neyvia"})
    with urllib.request.urlopen(request, timeout=600) as response, target.open("wb") as handle:
        shutil.copyfileobj(response, handle, 1 << 20)


def install(root: str | Path, *, key: str | None = None, base: Path | None = None,
            download: Callable[[str, Path], None] | None = None) -> dict[str, Any]:
    """Download Google's archive for this PC, check its sha256, unpack, and put the agy-acp launcher on the path."""
    _require_accepted(root)
    key = key or platform_key()
    if key not in BINARIES:
        return {"ok": False, "why": f"Google publishes no Antigravity agent for this PC ({key})."}
    url, cmd, args, digest = BINARIES[key]
    target = install_dir(base)
    with tempfile.TemporaryDirectory(prefix="neyvia-agy-") as scratch:
        archive = Path(scratch) / "agy.zip"
        (download or _download)(url, archive)
        got = hashlib.sha256(archive.read_bytes()).hexdigest()
        if got != digest:
            return {"ok": False, "why": "The download did not match Google's published checksum, so nothing was installed.",
                    "expected": digest, "got": got}
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():  # no path may leave the install folder
                path = (target / member.filename).resolve()
                if target.resolve() not in path.parents and path != target.resolve():
                    return {"ok": False, "why": "The archive held a path outside its folder, so nothing was installed."}
            bundle.extractall(target)
    exe = (target / cmd).resolve()
    if not exe.is_file():
        found = next((p for p in target.rglob(Path(cmd).name)), None)
        if not found:
            return {"ok": False, "why": f"The archive did not contain {Path(cmd).name}."}
        exe = found.resolve()
    for path in target.rglob("*"):
        if path.is_file() and (path == exe or "localharness" in path.name):
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = launcher_path(base)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # The exact one-line form external_cli_bridge._popen_args runs directly, without a command shell.
        line = f'"{exe}" ' + "".join(arg + " " for arg in args) + "%*"
        launcher.write_text("@echo off\r\n" + line + "\r\n", encoding="utf-8", newline="")
    else:
        launcher.write_text("#!/bin/sh\nexec " + _sh(str(exe)) + "".join(" " + _sh(a) for a in args) + ' "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    record = {"version": VERSION, "platform": key, "sha256": digest, "path": str(exe), "launcher": str(launcher),
              "installedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _write(folder(root) / "install.json", record)
    return {"ok": True, **record}


# Keep the native executable in Google's install folder so its updater can maintain it. The signed-in ACP session
# supplies the model catalog for this installation.
CLI_MANIFEST = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/{}.json"
CLI_HOSTS = {"storage.googleapis.com"}
CLI_PLATFORMS = {"windows-x86_64": "windows_amd64", "windows-aarch64": "windows_arm64", "darwin-aarch64": "darwin_arm64",
                 "darwin-x86_64": "darwin_amd64", "linux-x86_64": "linux_amd64", "linux-aarch64": "linux_arm64"}


def cli_path() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "agy" / "bin" / "agy.exe"
    return Path.home() / ".local" / "bin" / "agy"


def _packed(path: str | Path) -> bool:
    """A gzip package saved under the program's name (builds before 23 Dec did this on a Mac): it can never start."""
    try:
        with Path(path).open("rb") as handle:
            return handle.read(2) == b"\x1f\x8b"
    except OSError:
        return False


def _unpack(package: Path, target: Path) -> None:
    """Take the one program out of Google's .tar.gz. Nothing else in it is written."""
    with tarfile.open(package, "r:gz") as bundle:
        programs = [row for row in bundle if row.isfile() and Path(row.name).name in ("antigravity", "agy")]
        if len(programs) != 1:
            raise ValueError("Google's package did not hold exactly one Antigravity program.")
        with bundle.extractfile(programs[0]) as source, target.open("wb") as out:
            shutil.copyfileobj(source, out, 1 << 20)


def find_cli() -> str:
    """Google's CLI in Google's own place only. Any other program called agy (an editor's own command, say) is not
    known to be it, and starting it to find out could open a window."""
    path = cli_path()
    return str(path) if path.is_file() and not _packed(path) else ""


def _write_launcher(exe: str, args: list[str], base: Path | None = None, root: str | Path | None = None) -> Path:
    launcher = launcher_path(base)
    targets = [launcher]
    if base is None and root is not None:
        # The launcher Neyvia actually finds first must change too (24 Nov: an older agy-acp in ~/.local/bin shadowed
        # the new one, so chats would have kept starting the old package).
        from .runtimes.base import runtime_which
        found = runtime_which(COMMAND, Path(root))
        if found and Path(found).resolve() != launcher.resolve():
            targets.append(Path(found))
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            # The exact one-line form external_cli_bridge._popen_args runs directly, without a command shell.
            text = "@echo off\r\n" + f'"{exe}" ' + "".join(arg + " " for arg in args) + "%*\r\n"
            if not target.is_file() or target.read_text(encoding="utf-8", errors="replace") != text:
                target.write_text(text, encoding="utf-8", newline="")
        else:
            target.write_text("#!/bin/sh\nexec " + _sh(exe) + "".join(" " + _sh(a) for a in args) + ' "$@"\n', encoding="utf-8")
            target.chmod(0o755)
    return targets[-1]


def install_cli(root: str | Path, *, key: str | None = None, base: Path | None = None, target: Path | None = None,
                fetch: Callable[[str], dict[str, Any]] | None = None,
                download: Callable[[str, Path], None] | None = None) -> dict[str, Any]:
    """Install Google's Antigravity CLI the way its install script does, then point the agy-acp launcher at `agy acp`."""
    _require_accepted(root)
    from urllib.parse import urlparse
    key = key or platform_key()
    if key not in CLI_PLATFORMS:
        return {"ok": False, "why": f"Google publishes no Antigravity CLI for this PC ({key})."}
    target = target or cli_path()
    if not target.is_file() or _packed(target):
        def _fetch(url: str) -> dict[str, Any]:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Neyvia"}), timeout=60) as reply:
                return json.loads(reply.read())
        manifest = (fetch or _fetch)(CLI_MANIFEST.format(CLI_PLATFORMS[key]))
        url, digest = str(manifest.get("url") or ""), str(manifest.get("sha512") or "").lower()
        if urlparse(url).scheme != "https" or urlparse(url).hostname not in CLI_HOSTS or len(digest) != 128:
            return {"ok": False, "why": "Google's release list pointed somewhere unexpected, so nothing was installed."}
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(target.name + ".download")

        def _sum(path: Path) -> str:
            hasher = hashlib.sha512()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    hasher.update(chunk)
            return hasher.hexdigest()
        if target.is_file() and _sum(target) == digest:
            os.replace(target, staging)  # the package itself is good, it was only never unpacked: no second download
        else:
            (download or _download)(url, staging)
            if _sum(staging) != digest:
                staging.unlink(missing_ok=True)
                return {"ok": False, "why": "The download did not match Google's published checksum, so nothing was installed."}
        if _packed(staging):
            program = target.with_name(target.name + ".unpacked")
            try:
                _unpack(staging, program)
            except (OSError, ValueError, EOFError, tarfile.TarError):
                program.unlink(missing_ok=True)
                return {"ok": False, "why": "Google's package could not be unpacked, so nothing was installed. Try again."}
            finally:
                staging.unlink(missing_ok=True)
            staging = program
        staging.chmod(staging.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(staging, target)
        version = str(manifest.get("version") or "")
    else:
        version = ""
    launcher = _write_launcher(str(target), ["acp"], base, root)
    record = {"kind": "cli", "version": version or _read(folder(root) / "install.json", {}).get("version", ""),
              "platform": key, "path": str(target), "launcher": str(launcher),
              "installedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _write(folder(root) / "install.json", record)
    return {"ok": True, **record}


_upgrading: set[str] = set()


def _upgrade_soon(root: str | Path) -> None:
    """A setup still on the older package moves to Google's CLI by itself, once, in the background; a failure is retried on a later read, never shown as a button."""
    key = str(Path(root))
    record = _read(folder(root) / "install.json", {})
    try:  # only the install whose launcher is the one on the path (never a stand-in under a temporary folder)
        from .runtimes.base import runtime_which
        found = runtime_which(COMMAND, Path(root))
        real = bool(found and record.get("launcher")) and Path(found).resolve() == Path(record["launcher"]).resolve()
    except (OSError, ValueError):
        real = False
    if not real:
        return
    marker = folder(root) / "upgrade.json"
    tried = _read(marker, {}).get("at", 0)
    with _lock:
        if key in _upgrading or time.time() - float(tried or 0) < 600:
            return
        _upgrading.add(key)

    def work() -> None:
        try:
            done = install_cli(root)
            _write(marker, {"at": time.time(), "ok": bool(done.get("ok")), "why": done.get("why", "")})
            if done.get("ok"):
                probe(root)
        except Exception as error:  # noqa: BLE001 - kept for the next read
            _write(marker, {"at": time.time(), "ok": False, "why": str(error)[:200]})
        finally:
            with _lock:
                _upgrading.discard(key)
    threading.Thread(target=work, daemon=True, name="antigravity-cli-upgrade").start()


def _prefer_cli(root: str | Path) -> None:
    """Google's CLI on this PC (installed by Neyvia or by Paul) always wins over the older registry package."""
    exe = find_cli()
    if exe and accepted(root) and _read(folder(root) / "install.json", {}).get("kind") != "cli":
        try:
            install_cli(root, target=Path(exe))
        except OSError:
            pass


def _sh(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _stranger(root: str | Path, record: dict[str, Any]) -> bool:
    """Builds before 25 Dec took any program called agy. One that never signed in to Google may be a stranger."""
    return (record.get("kind") == "cli" and Path(record.get("path") or "") != cli_path()
            and not _read(folder(root) / "status.json", {}).get("signedIn"))


def installed(root: str | Path) -> dict[str, Any]:
    from .runtimes.base import runtime_which
    _prefer_cli(root)
    record = _read(folder(root) / "install.json", {})
    found = runtime_which(COMMAND, Path(root))
    if record.get("kind") == "cli" and (_packed(record.get("path") or "") or _stranger(root, record)):
        found = ""  # say Install again, not Sign in, while the program cannot start
    return {"installed": bool(found), "command": found or "", "version": record.get("version", ""), "path": record.get("path", "")}


# ------------------------------------------------------------------------------------------ ACP (small client)

class _Acp:
    """A minimal JSON-RPC 2.0 client over the agent's stdio, for probe and sign-in (turns use harness_acp)."""

    def __init__(self, command: list[str], cwd: str, env: dict[str, str] | None = None):
        from .external_cli_bridge import _popen_args
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        from .tool_discovery import agent_env
        self.proc = subprocess.Popen(_popen_args(command), cwd=cwd, env=agent_env(command[0], subscription_env(env)), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                                     start_new_session=os.name != "nt", **hidden_windows_subprocess_kwargs())
        self.replies: dict[int, queue.Queue] = {}
        self.notes: list[dict[str, Any]] = []
        self.text: list[str] = []  # stderr and notification text, scanned for the sign-in page
        self.next = 0
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._err, daemon=True).start()

    def _read(self) -> None:
        from .connected_sessions.codex_host import MessageTooLong
        try:
            self._read_lines()
        except MessageTooLong:
            from .subprocess_utils import stop_owned_process
            stop_owned_process(self.proc)
            for waiting in tuple(self.replies.values()):
                waiting.put({"error": {"message": "It sent one message too large to keep, so Neyvia stopped it. Try again."}})

    def _read_lines(self) -> None:
        from .connected_sessions.codex_host import whole_lines
        for line in whole_lines(self.proc.stdout):
            try:
                row = json.loads(line)
            except ValueError:
                self.text.append(line[:2000])
                continue
            if "id" in row and ("result" in row or "error" in row) and row["id"] in self.replies:
                self.replies[row["id"]].put(row)
            elif "method" in row:
                self.notes.append(row)
                self.text.append(json.dumps(row.get("params") or {})[:4000])
                if "id" in row:  # a request from the agent: politely refuse what Neyvia does not offer here
                    self._send({"jsonrpc": "2.0", "id": row["id"], "error": {"code": -32601, "message": "Not offered by Neyvia's probe"}})

    def _err(self) -> None:
        for line in iter(lambda: self.proc.stderr.readline(1 << 20), ""):
            self.text.append(line[:2000])

    def _send(self, row: dict[str, Any]) -> None:
        self.proc.stdin.write(json.dumps(row) + "\n")
        self.proc.stdin.flush()

    def call(self, method: str, params: dict[str, Any], timeout: float = 30.0, *,
             cancelled: threading.Event | None = None, on_wait: Callable[[], None] | None = None) -> dict[str, Any]:
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError("Sign-in cancelled.")
        self.next += 1
        ident = self.next
        self.replies[ident] = queue.Queue()
        self._send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            if cancelled is not None and cancelled.is_set():
                raise InterruptedError("Sign-in cancelled.")
            try:
                return self.replies[ident].get(timeout=min(left, 0.2) if cancelled is not None or on_wait else left)
            except queue.Empty:
                if on_wait:
                    on_wait()
                if self.proc.poll() is not None:
                    raise RuntimeError("The Antigravity agent closed before it answered.")
        raise TimeoutError(f"The Antigravity agent did not answer {method} within {int(timeout)} s.")

    def close(self, *, interrupt: bool = False) -> None:
        from .subprocess_utils import stop_owned_process
        if interrupt and self.proc.poll() is None:
            stop_owned_process(self.proc)
            return
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            stop_owned_process(self.proc)


INIT = {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
        "clientInfo": {"name": "neyvia", "version": "1"}}


def subscription_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Use the CLI's own Google sign-in without supplying Gemini API or Cloud billing credentials."""
    api_settings = {"GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_GENAI_USE_VERTEXAI",
                    "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_QUOTA_PROJECT", "FLUXIO_HARNESS_MODEL"}
    return {key: value for key, value in (os.environ if env is None else env).items() if key.upper() not in api_settings}


def _google_method(methods: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The agent's own Google-account sign-in among its methods (never an API key, Vertex or Enterprise one)."""
    def score(row: dict[str, Any]) -> int:
        words = (str(row.get("id")) + " " + str(row.get("name")) + " " + str(row.get("description") or "")).lower()
        if re.search(r"api[ _-]?key|vertex|enterprise|agent platform|workspace", words):
            return -1
        return 2 if "google" in words else 1 if re.search(r"oauth|login|sign", words) else 0
    ranked = sorted((row for row in methods or [] if score(row) > 0), key=score, reverse=True)
    return ranked[0] if ranked else None


def _command(root: str | Path) -> list[str]:
    found = installed(root)["command"]
    if not found:
        raise FileNotFoundError("Install the Antigravity agent from its Connections card first.")
    return agent_command(root, [found])


def agent_command(root: str | Path, argv: list[str]) -> list[str]:
    """Start managed CLI sessions with the MCP servers supplied by this client."""
    record = _read(folder(root) / "install.json", {})
    if len(argv) == 1 and Path(argv[0]).stem.lower() == COMMAND and record.get("kind") == "cli":
        exe = Path(record.get("path") or "")
        if not exe.is_file() or _stranger(root, record):
            raise FileNotFoundError("Google's Antigravity agent is missing. Open Antigravity in Settings, Connections and press Set up.")
        return [str(exe), "acp", "--include-default-customizations=false"]
    return argv


OWN_FOLDER = "neyvia-read-only"


def _grants(data: Any) -> list[str]:
    """Every "allow" list in these settings, however deep: a project of the person's or the global grants hold one too."""
    if isinstance(data, list):
        return [rule for value in data for rule in _grants(value)]
    if not isinstance(data, dict):
        return []
    own = [rule for rule in data["allow"] if isinstance(rule, str)] if isinstance(data.get("allow"), list) else []
    return own + [rule for value in data.values() for rule in _grants(value)]


def _acts(rule: str) -> bool:
    name, _, inside = rule.strip().partition("(")
    return bool(inside) and name not in {"read_file", "read_url", "search_web"} and not (name == "mcp" and "neyvia" in inside)


def only_reads(argv: list[str], env: dict[str, str]) -> list[str]:
    """This start of Antigravity, held to reading whatever the person's own Antigravity settings allow.

    Antigravity asks Neyvia only about what those settings leave open. With "always-proceed", or a command on their allowed
    list, it ran the command in its Plan mode without a question (looked at with Google's program 1.6.3). A refusal of
    everything that acts comes before all of them. It stands in a settings folder of Neyvia's own beside the person's: the
    sign-in and the saved conversations stay where they are, and the person's settings are not written to."""
    home = Path(env.get("USERPROFILE" if os.name == "nt" else "HOME") or Path.home()) / ".gemini"
    app = home / "antigravity-cli"
    files = [app / "settings.json", home / "config" / "config.json", *sorted((home / "config" / "projects").glob("*.json"))[:200]]
    own: dict[str, Any] = {}
    opened: list[str] = []
    changed = False
    for file in files:
        if not file.is_file():
            continue
        data = _read(file, None)
        if not isinstance(data, dict):
            changed = True  # Antigravity may read it differently
            continue
        if file == files[0]:
            own = data
            changed = str(data.get("toolPermission") or "request-review") not in {"request-review", "strict"}
        opened += [rule for rule in _grants(data) if _acts(rule)]
    if not opened and not changed:
        return argv
    if not _has_own_folder(argv[0]):
        raise RuntimeError("Your Antigravity settings let it act without asking, and this version cannot leave them out, so Read only "
                           "would not hold. Update Antigravity in Settings, Connections, or turn that off in Antigravity.")
    said = own.get("permissions") if isinstance(own.get("permissions"), dict) else {}
    refused = [rule for rule in said.get("deny") or [] if isinstance(rule, str)] if isinstance(said.get("deny"), list) else []
    held = {key: value for key, value in own.items() if key != "toolPermission"}
    held["permissions"] = {**{key: value for key, value in said.items() if key != "allow"},
                           "deny": list(dict.fromkeys(["command(*)", "write_file(*)", *refused, *opened]))}
    place = app / OWN_FOLDER
    place.mkdir(parents=True, exist_ok=True)
    if _read(place / "settings.json", None) != held:
        temporary = place / f"settings.{os.getpid()}.tmp"
        temporary.write_text(json.dumps(held, indent=1), encoding="utf-8")
        temporary.chmod(0o600)
        os.replace(temporary, place / "settings.json")
    return [*argv, "--cli_dir_name", OWN_FOLDER]


def _has_own_folder(command: str) -> bool:
    from .external_cli_bridge import _popen_args
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    try:
        said = subprocess.run(_popen_args([command, "acp", "--help"]), capture_output=True, timeout=30, env=subscription_env(),
                              **hidden_windows_subprocess_kwargs())
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return False
    return b"cli_dir_name" in (said.stdout or b"") + (said.stderr or b"")


def _session_catalog(session: dict[str, Any]) -> dict[str, Any]:
    from .harness_acp import model_config_option, select_options

    # The CLI's exact model IDs include separately selectable thinking variants.
    # Some ACP agents expose only a model config option, optionally with groups.
    block = session.get("models") or {}
    options = block.get("availableModels") or []
    current = block.get("currentModelId")
    if not options:
        config = model_config_option(session.get("configOptions")) or {}
        options = select_options(config.get("options"))
        current = config.get("currentValue")
    models = {}
    for option in options:
        if not isinstance(option, dict):
            continue
        ident = option.get("modelId") or option.get("id") or option.get("value")
        if isinstance(ident, str) and ident and ident not in models:
            models[ident] = {"model": ident, "label": str(option.get("name") or ident),
                             "description": str(option.get("description") or "")}
    return {"models": list(models.values()), "current": current if current in models else ""}


def _saved_catalog(root: str | Path, seen: dict[str, Any]) -> dict[str, Any]:
    if not seen.get("signedIn"):
        return {}
    if "models" in seen:
        return seen
    # Earlier versions saved the signed-in catalog in a separate file.
    return _read(folder(root) / "models.json", {})


def _neon_note(models: list[dict[str, Any]]) -> str:
    if any("neon" in (row["model"] + " " + row["label"]).casefold() for row in models):
        return ""
    return "Google’s Antigravity CLI did not list Gemini 4 Neon for this sign-in."


def probe(root: str | Path, *, command: list[str] | None = None, timeout: float = 45.0,
          cancelled: threading.Event | None = None) -> dict[str, Any]:
    """Is the agent signed in, and which models does this account get? A session is opened and closed, no prompt."""
    _require_accepted(root)
    with tempfile.TemporaryDirectory(prefix="neyvia-agy-probe-") as cwd:
        client = _Acp(command or _command(root), cwd)
        try:
            init = client.call("initialize", INIT, timeout, cancelled=cancelled)
            if "error" in init:
                raise RuntimeError("The agent refused to start: " + str(init["error"].get("message")))
            info = init.get("result") or {}
            methods = info.get("authMethods") or []
            opened = client.call("session/new", {"cwd": cwd, "mcpServers": []}, timeout, cancelled=cancelled)
        finally:
            client.close(interrupt=cancelled is not None and cancelled.is_set())
    signed_in = "result" in opened
    error = opened.get("error") or {}
    if not signed_in and error.get("code") != -32000:
        raise RuntimeError(str(error.get("message") or "The Antigravity CLI could not open a session.")[:300])
    catalog = _session_catalog(opened.get("result") or {})
    status = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "signedIn": signed_in,
              "agent": (info.get("agentInfo") or {}), "authMethods": [{k: m.get(k) for k in ("id", "name")} for m in methods],
              "error": None if signed_in else str(error.get("message") or "Authentication required")[:300],
              "neon": _neon_note(catalog["models"]) if signed_in else "", **catalog}
    with _lock:
        _write(folder(root) / "models.json", {"at": status["at"], **catalog})
        _write(folder(root) / "status.json", status)
    return status


def start_signin(root: str | Path, *, command: list[str] | None = None) -> dict[str, Any]:
    """Run the agent's own Google sign-in (ACP authenticate); the page it opens is surfaced for Paul's browser."""
    _require_accepted(root)
    from .connections_auth import safe_url
    session = "agy-" + hashlib.sha256(str(time.time()).encode()).hexdigest()[:10]
    cancelled = threading.Event()
    row: dict[str, Any] = {"status": "starting", "message": "Starting Google's Antigravity agent…", "url": "",
                           "root": str(root), "cancel": cancelled, "closed": threading.Event()}
    with _lock:
        _signins[session] = row

    def work() -> None:
        cwd = tempfile.mkdtemp(prefix="neyvia-agy-signin-")
        client = None
        try:
            client = _Acp(command or _command(root), cwd)
            init = client.call("initialize", INIT, 60, cancelled=cancelled)
            method = _google_method(((init.get("result") or {}).get("authMethods")) or [])
            if not method:
                row.update(status="failed", message="The agent offered no Google-account sign-in.")
                return
            row.update(status="waiting", message="Finish Google's sign-in in your browser.")

            def scan() -> None:
                for chunk in list(client.text):
                    for raw in re.findall(r"https://[^\s\"'<>\\]+", chunk):
                        url = safe_url(raw, HOSTS)
                        if url and not row["url"]:
                            row["url"] = url
            answer = client.call("authenticate", {"methodId": method["id"]}, 900, cancelled=cancelled, on_wait=scan)
            if cancelled.wait(0.2):  # the agent's last stderr lines can trail its answer
                return
            scan()
            if "result" in answer:
                # Probe before saying "authenticated", so the card that reads next already has the models
                # (on Windows the probe's process start took long enough for the read to see none).
                row.update(message="Signed in. Reading the models on your subscription…")
                try:
                    probe(root, command=command, cancelled=cancelled)
                except Exception:  # noqa: BLE001 - the card's next read probes again
                    pass
                row.update(status="authenticated", message="Signed in with Google in the Antigravity agent.")
            else:
                row.update(status="failed", message="Google's sign-in did not finish: " + str((answer.get("error") or {}).get("message") or "no answer")[:200])
        except Exception as error:  # noqa: BLE001 - the card says why in plain words
            row.update(status="failed", message=str(error)[:240])
        finally:
            try:
                if client:
                    client.close(interrupt=cancelled.is_set())
            finally:
                shutil.rmtree(cwd, ignore_errors=True)
                if cancelled.is_set():
                    row.update(status="cancelled", url="", message="Sign-in cancelled.")
                row["closed"].set()

    threading.Thread(target=work, daemon=True, name="antigravity-signin").start()
    for _ in range(10):  # Return the ID promptly so Stop waiting can reach a slow agent.
        if row["url"] or row["status"] in {"failed", "authenticated", "cancelled"}:
            break
        time.sleep(0.1)
    return {**signin_status(session), "sessionId": session}


def cancel_signin(session: str) -> None:
    with _lock:
        row = _signins.get(session)
        if not row or row["status"] not in {"starting", "waiting"}:
            return
        row["cancel"].set()
        row["url"] = ""
    row["closed"].wait(1.0)


def signin_status(session: str) -> dict[str, Any]:
    with _lock:
        row = dict(_signins.get(session) or {})
    if not row:
        return {"status": "expired", "authenticated": False}
    if row["cancel"].is_set():
        return {"status": "cancelled", "authenticated": False, "authUrl": "", "message": "Sign-in cancelled."}
    return {"status": row["status"], "authenticated": row["status"] == "authenticated", "authUrl": row["url"], "message": row["message"]}


# ------------------------------------------------------------------------------------------ status

_refreshing: set[str] = set()
_last_attempt: dict[str, float] = {}


def _refresh_soon(root: str | Path, seen: dict[str, Any], after: float = 60.0) -> bool:
    """A card that is not connected checks the agent again by itself (at most once a minute, one check at a time):
    a sign-in that finished in Google's agent shows without Paul pressing anything."""
    key = str(Path(root))
    try:
        age = time.time() - calendar.timegm(time.strptime(str(seen.get("at") or ""), "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        age = 1e9
    with _lock:
        if key in _refreshing or age < after or time.monotonic() - _last_attempt.get(key, -float("inf")) < 60:
            return key in _refreshing
        _refreshing.add(key)
        _last_attempt[key] = time.monotonic()

    def work() -> None:
        try:
            probe(root)
        except Exception:  # noqa: BLE001 - keep the last observation and its actual timestamp
            pass
        finally:
            with _lock:
                _refreshing.discard(key)
    threading.Thread(target=work, daemon=True, name="antigravity-refresh").start()
    return True


def status(root: str | Path, *, check: bool = True) -> dict[str, Any]:
    """``check=False`` only reads what was seen before: no program is started and nothing is updated."""
    have = installed(root)
    seen = _read(folder(root) / "status.json", {})
    ok = accepted(root)
    enabled = ok and have["installed"]
    catalog = _saved_catalog(root, seen) if enabled else {}
    models = catalog.get("models", [])
    checking = False
    if enabled and check:
        checking = _refresh_soon(root, seen, 6 * 3600.0 if models and "models" in seen else 60.0)
    neon = _neon_note(models) if enabled and seen.get("signedIn") else ""
    cli = (_read(folder(root) / "install.json", {}).get("kind") == "cli") if have["installed"] else None
    if cli is False and ok and check:
        _upgrade_soon(root)
    state = ("not-accepted" if not ok else "not-installed" if not have["installed"] else
             "connected" if seen.get("signedIn") else "needs-signin")
    lines = [WARNING]
    if state == "not-accepted":
        lines.append("Off until you turn on 'I accept this risk'.")
    elif state == "not-installed":
        lines.append("Install downloads Google's Antigravity CLI (about 240 MB, it keeps itself up to date) and checks it against Google's published checksum.")
    elif state == "needs-signin":
        lines.append("Checking whether you are signed in…" if checking else
                     "Sign in with Google inside the agent; your Google tokens stay with Google's agent, never with Neyvia.")
    else:
        lines.append("Available on your subscription: " + ", ".join(m["label"] for m in models) + "."
                     if models else "The CLI returned no model choices.")
        if cli is False:
            lines.append("Updating to Google's Antigravity CLI.")
        elif neon:
            lines.append(neon)
    return {"schema": SCHEMA, "state": state, "acceptedRisk": ok, "installed": have["installed"], "version": have["version"] or VERSION,
            "signedIn": bool(seen.get("signedIn")), "models": models, "checkedAt": seen.get("at", ""), "warning": WARNING,
            "lines": lines, "platform": platform_key(), "checking": checking, "neon": neon, "cli": cli}


def card_overlay(root: str | Path, card: dict[str, Any]) -> dict[str, Any]:
    """The Antigravity harness card: the warning first, then the one next step (accept, install, sign in)."""
    state = status(root)
    card.update(antigravity=state, installed=state["installed"], authenticatedLive=False,
                version=state["version"] if state["installed"] else "")
    if state["state"] == "connected":
        # The agent's own session/new answer is the observed sign-in (the Connections guard asks for exactly that).
        card.update(state="connected", why=" ".join(state["lines"][1:]), fix=None, authenticatedLive=True,
                    authObservedAt=state["checkedAt"])
    elif state["state"] == "needs-signin":
        card.update(state="needs-signin", why=state["lines"][1], authenticatedLive=False,
                    fix={"kind": "provider", "label": "Sign in with Google", "providerId": HARNESS_ID})
    else:
        # The next step opens this provider's own controls. A generic Install or
        # Connect would skip the warning or start an agent before opt-in.
        card.update(state="unchecked" if not state["acceptedRisk"] else "not-installed",
                    why=state["lines"][1], fix={"kind": "setup", "label": "Set up"})
    return card


def model_rows(root: str | Path) -> list[dict[str, Any]]:
    """Picker rows: only the models the agent listed for this signed-in account, and only after the risk was accepted."""
    if not accepted(root):
        return []
    catalog = _saved_catalog(root, _read(folder(root) / "status.json", {}))
    return [{"model": row["model"], "label": row["label"], "efforts": [], "defaultEffort": None,
             "current": row["model"] == catalog.get("current"),
             "description": "Your Google subscription, through Google's Antigravity agent (unconfirmed by Google: see the card)"}
            for row in catalog.get("models", [])]


# ------------------------------------------------------------------------------------------ tool

DEFINITIONS = [
    ("antigravity.status", "Gemini on the person's own Google AI subscription through Google's official Antigravity agent: the risk "
     "warning, whether they accepted it, installed version, signed in or not, and the models the agent lists for their "
     "account. Read-only; nothing here installs, signs in or switches anything on.", {}, []),
    ("antigravity.check", "Run the Antigravity contracts with a stand-in ACP agent and a stand-in download: no network, "
     "no Google account, no model call.", {}, []),
]
MUTABILITY = {"antigravity.status": "read", "antigravity.check": "read"}


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "antigravity.check":
        from .antigravity_acp_contracts import self_check
        return self_check()
    root = Path(getattr(getattr(service, "bus", None), "root", None) or service.root)
    return status(root)


def ui_request(root: str | Path, body: dict[str, Any]) -> dict[str, Any]:
    """Paul's own buttons on the card (Connections POST, owner only): accept or withdraw the risk, install, check again."""
    action = str(body.get("action") or "")
    if action == "accept":
        return {**accept(root, body.get("accept") is not False), "card": status(root)}
    if action == "install":
        _require_accepted(root)
        # The button names the official CLI. Never substitute another package
        # on an invalid manifest, failed verification or unavailable download.
        try:
            done = install_cli(root)
        except (OSError, ValueError, TimeoutError):
            return {"ok": False, "why": "Could not download or install Google's Antigravity CLI. Check your connection and try again.",
                    "card": status(root)}
        if done.get("ok"):
            try:  # the new agent keeps its own sign-in: the card must say so at once, not show the old one's models
                probe(root)
            except Exception:  # noqa: BLE001 - the card re-checks by itself
                pass
        return {**done, "card": status(root)}
    if action == "probe":
        _require_accepted(root)
        try:
            probe(root)
        except (OSError, RuntimeError, TimeoutError, ValueError):
            return {"ok": False, "why": "The Antigravity CLI did not answer. Check the installation and try again.",
                    "card": status(root)}
        return {"ok": True, "card": status(root)}
    raise ValueError("Use accept, install or probe")
