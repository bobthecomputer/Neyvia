from __future__ import annotations

import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from . import claude_updates, tool_update_question
from .durability import atomic_write_json
from .models import RuntimeInstallStatus, utc_now_iso
from .runtimes import (
    detect_runtime_statuses,
    invalidate_runtime_status_cache,
    runtime_adapter_map,
)
from .runtime_updates import compare_npm_versions, compare_version_tokens, latest_npm_release, node_engine_satisfied
from .runtimes.base import neyvia_managed_runtime_root, opencode_data_home, runtime_subprocess_env
from .subprocess_utils import capture_bounded_process, cli_error_line, hidden_windows_subprocess_kwargs
from .proofs_e_sv import enforced
from .state_recovery import read_quietly, read_saved
from .work_running import running as work_running

DEFAULT_RUNTIME_UPDATE_IDS = ("openclaw", "hermes", "opencode")
# ``ALL_RUNTIMES`` asks for every installed runtime Neyvia knows (Claude Code, Codex,
# Cursor, OpenCode, Hermes, ...); ones that are not installed are skipped quietly.
ALL_RUNTIMES = "all"
DEFAULT_UPDATE_TTL_SECONDS = 6 * 60 * 60
DEFAULT_UPDATE_TIMEOUT_SECONDS = 900
_NPM_GLOBAL_UPDATE = re.compile(r"\bnpm(?:\.cmd)?\s+(?:install|i)\s+-g\s+(?:--\S+\s+)*((?:@[\w.-]+/)?[\w.-]+)@latest\b")


@enforced("sv.update.package-parse")
def npm_package_of(update_command: str) -> str | None:
    """The package an ``npm install -g <package>@latest`` update command installs."""
    match = _NPM_GLOBAL_UPDATE.search(update_command or "")
    return match.group(1) if match else None


def user_npm_prefix() -> Path | None:
    """Resolve the terminal's npm prefix without inheriting Neyvia's generated runtime environment."""
    if prefix := os.environ.get("NPM_CONFIG_PREFIX"):
        return Path(prefix).expanduser().resolve()
    npm = shutil.which("npm")
    if npm:
        try:
            done = capture_bounded_process([npm, "prefix", "-g"], cwd=Path.home(), env=dict(os.environ),
                                           input_text=None, timeout=10)
            path = Path(done["stdout"].strip())
            if not done["returncode"] and path.is_absolute() and path.is_dir():
                if path.resolve().is_relative_to(Path.home().resolve()) or (
                        os.name != "nt" and path.stat().st_uid == os.getuid() and os.getuid() != 0):
                    return path.resolve()
        except OSError:
            pass
    if os.name == "nt" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "npm"
    return None


def npm_package_dir(package: str, prefix: str | os.PathLike[str] | None = None) -> Path | None:
    """Where a global npm package is installed under ``prefix`` (default: the person's own npm folder)."""
    base = Path(prefix) if prefix else user_npm_prefix()
    if base is None:
        return None
    folder = (base / "node_modules" if os.name == "nt" else base / "lib" / "node_modules") / Path(*package.split("/"))
    return folder if folder.is_dir() else None


def runtime_in_use(update_command: str, prefix: str | os.PathLike[str] | None = None) -> bool:
    """Whether a program from this runtime's npm package is running now (updating it would fail or break it)."""
    package = npm_package_of(update_command)
    folder = npm_package_dir(package, prefix) if package else None
    if folder is None:
        return False
    return executable_in_use(folder)


def executable_in_use(path: Path) -> bool:
    """Both a native binary and its symlink can appear in the process list."""
    markers = {str(path).casefold(), str(path.resolve()).casefold()}
    try:
        import psutil
        for process in psutil.process_iter(["exe", "cmdline"]):
            exe = str(process.info.get("exe") or "").casefold()
            cmdline = " ".join(process.info.get("cmdline") or []).casefold()
            if any(exe.startswith(marker) or marker in cmdline for marker in markers):
                return True
    except (ImportError, OSError):
        return True
    except psutil.Error:
        return True
    return False


# Agent CLIs a person may have installed with npm themselves; Neyvia's connected chats use these
# copies (not Neyvia's own managed ones), so they are kept current too. The value is the
# connected-chat app that may hold the CLI open.
USER_GLOBAL_AGENT_CLIS = {
    claude_updates.PACKAGE: "claude-code",
    "@openai/codex": "codex",
    "opencode-ai": None,
    "@google/gemini-cli": None,
    "openclaw": None,
    "@moonshot-ai/kimi-code": None,
    "@earendil-works/pi-coding-agent": None,
    "@deepseek-ai/dsh": None,
}

_BIN_NAMES = {"@anthropic-ai/claude-code": "claude", "@google/gemini-cli": "gemini", "opencode-ai": "opencode",
              "@deepseek-ai/dsh": "dsh", "@earendil-works/pi-coding-agent": "pi", "@moonshot-ai/kimi-code": "kimi"}
_RUNTIME_IDS = {"@moonshot-ai/kimi-code": "kimi-code", "@deepseek-ai/dsh": "deepseek-harness"}
_PROBE_CACHE: dict[tuple, tuple] = {}


def _npm_bin(package: str, prefix: Path) -> Path:
    name = _BIN_NAMES.get(package, package.rsplit("/", 1)[-1])
    return prefix / (name + ".cmd") if os.name == "nt" else prefix / "bin" / name


def npm_payload_files(package: str, modules: Path) -> list[Path]:
    folder = modules / package
    files = [folder / "package.json"]
    try:
        manifest = json.loads(files[0].read_text(encoding="utf-8"))
        entries = manifest.get("bin", {}) if isinstance(manifest, dict) else {}
        if isinstance(entries, str):
            entries = {"bin": entries}
        if isinstance(entries, dict):
            for entry in entries.values():
                if isinstance(entry, str) and entry and not Path(entry).anchor and ".." not in Path(entry).parts:
                    files.append(folder / entry)
    except (OSError, ValueError):
        pass  # The CLI's launch supplies its own diagnostic for a damaged manifest.
    if package != "@openai/codex":
        return files
    target = {"amd64": ("x64", "x86_64"), "x86_64": ("x64", "x86_64"),
              "arm64": ("arm64", "aarch64"), "aarch64": ("arm64", "aarch64")}.get(platform.machine().lower())
    suffix = {"win32": "pc-windows-msvc", "darwin": "apple-darwin", "linux": "unknown-linux-musl"}.get(sys.platform)
    if target and suffix:
        name = f"codex-{sys.platform}-{target[0]}"
        nested = folder / "node_modules/@openai" / name
        hoisted = folder.parent / name
        native = hoisted if not (nested / "package.json").is_file() and hoisted.is_dir() else nested
        vendor = native / "vendor" / f"{target[1]}-{suffix}"
        files.append(native / "package.json")
        # Older Unix packages shipped the CLI alone under codex/. The current layout ships both under bin/.
        if os.name != "nt" and (vendor / "codex/codex").is_file() and not (vendor / "bin").is_dir():
            files.append(vendor / "codex/codex")
        else:
            ext = ".exe" if os.name == "nt" else ""
            files.extend(vendor / "bin" / (command + ext) for command in ("codex", "codex-code-mode-host"))
    return files


def reported_version_error(binary: str, output: str, expected: str | None) -> str:
    if not output.strip():
        return f"{Path(binary).name} did not report a version."
    # Native tools may use a dated build id. npm packages have a dotted release version.
    if expected:
        version = re.search(r"(?<!\d)\d+(?:\.\d+)+|\d{4}-\d{2}-\d{2}", output)
        if not version or compare_version_tokens(version[0], expected.split("-")[0]) < 0:
            return f"{Path(binary).name} reports {output.strip().splitlines()[0][:80]}. Expected {expected}."
    return ""


def _version_probe(root: Path, binary: str, env: dict, *, package: str | None = None, prefix: Path | None = None,
                   expected: str | None = None, fresh: bool = False, modules: Path | None = None) -> str:
    """Return a short fault, or an empty string after a successful launch of this copy."""
    wsl = binary in {"wsl:hermes", "wsl:cursor-agent"}
    argv = ["wsl", "bash", "-lc", binary[4:] + " --version"] if wsl else [binary, "--version"]
    required = [] if wsl else [Path(binary)]
    if prefix and modules is None:
        modules = prefix / ("node_modules" if os.name == "nt" else "lib/node_modules")
    if package and modules:
        required.extend(npm_payload_files(package, modules))
    elif Path(binary).name.lower() == "codex.exe":
        required.append(Path(binary).resolve().with_name("codex-code-mode-host.exe"))  # beside the program, not beside a link to it
    stamp = []
    missing = None
    for path in required:
        try:
            info = path.stat()
            if info.st_size <= 0 or not stat.S_ISREG(info.st_mode):
                missing = path
                break
            stamp.append((path, info.st_mtime_ns, info.st_size))
        except OSError:
            missing = path
            break
    key = (binary, str(modules or ""))
    signature = (expected, *stamp)
    if not fresh and stamp and missing is None and _PROBE_CACHE.get(key) == signature:
        return ""
    _PROBE_CACHE.pop(key, None)
    limit = 30 if fresh else 10  # a virus scanner reads a new program before its first start
    try:
        done = capture_bounded_process(argv, cwd=root, env=env, input_text=None, timeout=limit)
    except OSError as exc:
        return f"Could not start {Path(binary).name}. {exc}"
    if done["timedOut"]:
        return f"{Path(binary).name} did not answer --version within {limit} seconds."
    if done["returncode"]:
        return cli_error_line(done["stderr"] or done["stdout"]) or f"{Path(binary).name} exited with code {done['returncode']}."
    if missing is not None:
        return f"{missing.name} is missing or empty in {missing.parent}."
    fault = reported_version_error(binary, done["stdout"] or done["stderr"] or "", expected)
    if fault:
        return fault
    if stamp:
        _PROBE_CACHE[key] = signature
    return ""


def _can_install(root, app, busy, release, *, automatic=True):
    if automatic and work_running(root):
        return False  # nobody asked for it now, and an agent may be using any of these tools: wait for a quiet moment
    # A process scan can miss detached servers or proxies. The session owner can veto the update too.
    if app not in {"codex", "claude-code"} and not busy():
        return True
    if not app:
        return False
    if release is None:
        from .connected_sessions.broker import loaded_broker
        broker = loaded_broker(root)
        if broker and not broker.release_for_update(app):
            return False
    elif not release(app):
        return False
    return not busy()


def _held_path(root: Path) -> Path:
    return Path(root) / ".agent_control" / "held_tool_releases.json"


_HELD_DAMAGED = "The list of tool updates that did not start here could not be read, so Neyvia tries them once more."


def held_release(root: Path, key: str) -> dict[str, Any]:
    """The release of this install that did not start here: its version, the one that works, and until when it waits."""
    row = (read_quietly(_held_path(root), root, _HELD_DAMAGED) or {}).get(key)
    return row if isinstance(row, dict) and isinstance(row.get("until"), (int, float)) else {}


def hold_release(root: Path, key: str, version: str | None, before: str) -> None:
    """Leave a release alone that did not start here: for a day, and twice as long each time it fails again. A newer
    one is tried at once. Not for good: a busy computer can also be too slow to answer once."""
    rows = read_saved(_held_path(root), root, _HELD_DAMAGED) or {}
    earlier = rows.get(key) if isinstance(rows.get(key), dict) and rows[key].get("version") == version else {}
    failures = int(earlier.get("failures") or 0) + 1
    rows[key] = {"version": version, "before": before, "failures": failures,
                 "until": time.time() + 86400 * min(30, 2 ** (failures - 1))}
    atomic_write_json(_held_path(root), rows)


def forget_held_release(root: Path, key: str) -> None:
    """A release of this install starts here, so what an earlier one did no longer matters."""
    if held_release(root, key):
        rows = read_saved(_held_path(root), root, _HELD_DAMAGED) or {}
        rows.pop(key, None)
        atomic_write_json(_held_path(root), rows)


def _npm_command_for(command: str, package: str, version: str) -> str:
    return re.sub(re.escape(package) + r"@\S+", lambda _: f"{package}@{version}", command, count=1)


def _npm_put_back(command, package, version, prefix, root, cwd, env, timeout) -> Callable[..., tuple[bool, str]] | None:
    """How to give the person the version that worked before: (whether it had to be installed again, why it fails).
    ``offline``: only from the packages npm kept on this PC."""
    if not version:
        return None

    def fault(expected):
        return _version_probe(root, str(_npm_bin(package, prefix)), env, package=package, prefix=prefix, expected=expected, fresh=True)

    def put_back(*, offline=False):
        now = _installed_npm_version(package, prefix)
        if now and not fault(now):
            return False, ""  # the one that is there starts: the old one was left alone, or only the check after it failed
        if npm_package_dir(package, prefix) and not _owns_npm_launcher(package, prefix):
            return False, ""  # somebody else's copy by now
        again = _npm_command_for(command, package, version)
        try:
            done = capture_bounded_process(again.replace(" -g ", " -g --offline ", 1) if offline else again, shell=True,
                                           cwd=cwd, env=env, input_text=None, timeout=timeout)
        except OSError as exc:
            return True, str(exc)
        if done["timedOut"]:
            return True, f"The installer did not finish within {timeout} seconds."
        if done["returncode"]:
            return True, cli_error_line(done["stderr"] or done["stdout"]) or f"Installer exited with code {done['returncode']}."
        return True, fault(version)

    return put_back


def _verified_install(command, root, env, timeout, *, probe, ready, package=None, before=None, put_back=None):
    """One install and at most one repair. Every attempt rechecks admission and bypasses the probe cache.
    When both fail, the version that worked before is put back."""
    started = time.monotonic()
    repair = command.replace(" -g ", " -g --include=optional --force ", 1) if package else command
    result = {}
    guard, installer_runs = None, False
    for attempt in (1, 2):
        guard = ready()
        if guard:
            if attempt == 1:
                return guard
            break
        try:
            done = capture_bounded_process(command if attempt == 1 else repair, shell=True, cwd=root, env=env,
                                           input_text=None, timeout=timeout)
            result = {"exitCode": done["returncode"], "stdoutPreview": _preview(done["stdout"]),
                      "stderrPreview": _preview(done["stderr"])}
            if done["timedOut"]:
                error = f"The installer did not finish within {timeout} seconds."
                if not done["processTreeStopped"]:
                    installer_runs = True
                    result.update(status="failed", reason=error, attempts=attempt,
                                  durationMs=int((time.monotonic() - started) * 1000))
                    break
            elif done["returncode"]:
                error = cli_error_line(done["stderr"] or done["stdout"]) or f"Installer exited with code {done['returncode']}."
            else:
                error = probe()
        except OSError as exc:
            error = str(exc)
        result.update(attempts=attempt, durationMs=int((time.monotonic() - started) * 1000))
        if not error:
            return {**result, "status": "updated", "reason": "cli_verified"}
        result.update(status="failed", reason=error)
    label = "Codex" if package == "@openai/codex" else package or command.split()[0]
    not_back = ""
    # Never two installers in one folder. Once the person switched updates off or went local only, Neyvia still mends what
    # it broke, but without the network.
    switched_off = bool(guard and guard["status"] == "blocked")
    if put_back and not installer_runs:
        changed, problem = put_back(offline=switched_off)
        result["durationMs"] = int((time.monotonic() - started) * 1000)
        if changed and not problem:
            return {**result, "status": "rolled_back", "reason": error, "message":
                    f"The update of {label} did not work, so Neyvia put version {before} back. "
                    f"{error.rstrip('.')}.{'' if switched_off else ' Neyvia tries again later.'}"}
        if changed:
            repair = _npm_command_for(command, package, before)
            not_back = f"Version {before} could not be put back. {problem} "
    if guard and not not_back:
        return {**result, **guard}
    prefix = env.get("NPM_CONFIG_PREFIX")
    if package and prefix:
        quoted = ('"' + prefix + '"') if os.name == "nt" else shlex.quote(prefix)
        repair += " --prefix " + quoted
    return {**result, "repairCommand": repair, "message": f"{label} update failed. {error} {not_back}To repair it, run {repair}"}


def _updates_disabled() -> bool:
    return os.environ.get("NEYVIA_TOOL_AUTO_UPDATE", "1").strip().lower() in {"0", "false", "off", "no", "disabled"}


def tool_update_admission(root: Path) -> dict[str, Any]:
    """An environment opt-in cannot override owner policy or a disposable checkout."""
    from .ui_command_bus import bus_for
    root = Path(root).resolve()
    temporary = Path(tempfile.gettempdir()).resolve()
    disposable = root.is_relative_to(temporary) or any(
        part.name.casefold() in {".agent_control", "scratch", "dev", "test", "tests"}
        or part.name.casefold().startswith("nx-") or (part / ".git").is_file()
        for part in (root, *root.parents))
    settings = bus_for(root).get("settings", {})
    policy = settings.get("toolAutoUpdate", "allow")
    proof = os.environ.get("NEYVIA_PROOF_CREDENTIAL_GUARD", "").strip().lower() in {"1", "true", "on", "yes"}
    reason = ("development_or_scratch_root" if disposable or proof else "local_only" if settings.get("localOnly") else
              "updates_disabled" if policy == "off" else
              # A round that asks first may look; tool_update_question.must_wait stands in front of every installer.
              "owner_approval_required" if policy != "allow" and not (tool_update_question.looking() and not _updates_disabled()) else
              "disabled_by_environment" if _updates_disabled() else "owner_allowed")
    return {"allowed": reason == "owner_allowed", "policy": policy, "reason": reason,
            "message": "Global CLI updates are disabled in development and scratch roots." if disposable or proof else
            "Settings says to ask before agent programs are updated." if reason == "owner_approval_required" else reason.replace("_", " ")}


def record_tool_update(root: Path, receipt: dict[str, Any]) -> None:
    """Keep a compact shared activity event; full details remain in the update receipt."""
    from .ui_command_bus import bus_for
    bus = bus_for(root)
    activity = {"status": receipt.get("status"), "reason": receipt.get("reason"),
                "updatedCount": receipt.get("updatedCount", 0),
                "packages": [{key: row[key] for key in ("package", "runtimeId", "source", "before", "after", "status", "reason", "repairCommand") if key in row}
                             for row in receipt.get("clis", [])]}
    previous = bus.get("tool.update.last", {})
    if not activity["updatedCount"] and previous == activity:
        return
    bus.put("tool.update.last", activity)
    bus.emit("tool.update", activity)
    if activity["updatedCount"] or activity["status"] in {"blocked", "failed", "rolled_back"}:
        updated = [row["package"] for row in activity["packages"] if row["status"] == "updated" and row.get("package")]
        summary = "Updated " + ", ".join(updated) + "." if updated else "An agent update needs attention."
        bus.emit("notify", {"level": "info" if activity["status"] == "blocked" else "success" if activity["status"] == "passed" else "warning",
                            "message": receipt.get("message") or summary})


def blocked_tool_update(root: Path, admission: dict[str, Any]) -> dict[str, Any]:
    receipt = {"schema": "neyvia.user_cli_update.v1", "completedAt": utc_now_iso(), "status": "blocked",
               **admission, "updatedCount": 0, "clis": []}
    record_tool_update(root, receipt)
    return receipt


def _update_existing_tools(root: Path) -> list[dict[str, Any]]:
    """Each install has one owner. A PATH match alone never authorizes npm to create a second copy."""
    from .connections_install import update_installed
    rows = []

    def run(source, operation):
        admission = tool_update_admission(root)
        if not admission["allowed"]:
            rows.append({"source": source, "status": "blocked", "reason": admission["reason"]})
            return
        try:
            rows.extend({"source": source, **row} for row in operation() if row)
        except Exception as exc:
            # A missing package manager must not suppress the other independent installers.
            rows.append({"source": source, "status": "failed", "reason": type(exc).__name__,
                         "message": f"Could not check {source} updates. {type(exc).__name__}."})

    def global_packages():
        prefix = user_npm_prefix()
        prefixes = [prefix] if prefix else []
        for key in ("FLUXIO_RUNTIME_ROOT", "SYNTELOS_RUNTIME_ROOT", "SYNTHELOS_RUNTIME_ROOT"):
            if value := os.environ.get(key):
                prefixes.append(Path(value).expanduser().resolve())
        prefixes.append(neyvia_managed_runtime_root())
        for folder in dict.fromkeys(prefixes):
            if not (folder / ("node_modules" if os.name == "nt" else "lib/node_modules")).is_dir():
                continue
            receipt = update_user_global_clis(root, prefix=folder, record=False)
            if folder == prefix:
                atomic_write_json(user_cli_update_receipt_path(root), receipt)
            for row in receipt["clis"]:
                yield {**row, "source": "npm" if folder == prefix else "runtime-npm"}

    def adapter_updates():
        # Hermes has its own release lookup and installer. Do not run every adapter's sign-in diagnostics.
        receipt = ensure_runtime_auto_update(root, runtime_ids=["hermes"], skip_missing=True, automatic=True)
        if not receipt.get("cacheHit"):
            for row in receipt["runtimes"]:
                if row["reason"] != "not_installed":
                    yield {"runtimeId": row["runtimeId"], "package": row["runtimeId"],
                           "status": row["status"], "reason": row["reason"],
                           "before": row["before"].get("version"), "after": row.get("after", {}).get("version")}

    run("Claude Code", lambda: [claude_updates.update_native(root)])
    run("npm", global_packages)
    run("Connections", lambda: update_installed(root, record=False).get("clis", []))
    run("runtime", adapter_updates)
    return rows


def update_tools_when_due(root: Path, *, round_seconds: float = 3600) -> dict[str, Any]:
    """Serialize desktop and service checks, including after a restart. Retry busy or failed installs sooner."""
    from .cli_installer import _installer_file_lock
    admission = tool_update_admission(root)
    asking = admission.get("reason") == "owner_approval_required" and not _updates_disabled()
    if not asking:
        tool_update_question.withdraw(root)
        if not admission["allowed"]:
            return blocked_tool_update(root, admission)
    directory = neyvia_managed_runtime_root() / "connections"
    path = directory / "automatic-updates.json"
    with _installer_file_lock(directory):
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
            remaining = float(previous["nextCheck"]) - time.time()
            failures = int(previous["failures"])
            pending = set(previous.get("pendingModelRefresh", []))
        except (OSError, KeyError, TypeError, ValueError):
            remaining, failures, pending = 0, 0, set()
        if 0 < remaining <= round_seconds and not (asking and tool_update_question.new_yes(root)):
            return {"status": "skipped", "reason": "recent_check", "retryAfter": remaining}
        if work_running(root):
            return {"status": "deferred", "reason": "work_running", "retryAfter": min(300, round_seconds)}
        with tool_update_question.asking_round(root) if asking else nullcontext({}) as asked:
            rows = asked["rows"] = _update_existing_tools(root)
            changed = [row for row in rows if row["status"] == "updated"]
            pending.update(row["runtimeId"] for row in changed if row.get("runtimeId"))
            if pending and tool_update_admission(root)["allowed"]:
                try:
                    from .model_catalog import refresh_after_tool_update
                    invalidate_runtime_status_cache(root)
                    refresh_after_tool_update(root, pending)
                    pending = set()
                except Exception as exc:
                    rows.append({"source": "models", "status": "failed", "reason": type(exc).__name__,
                                 "message": "Model refresh will retry after the tool update."})
        status = next((state for state in ("failed", "blocked", "rolled_back", "deferred")
                       if any(row["status"] == state for row in rows)), "passed")
        transient = status == "failed" or any(row.get("reason") == "latest_version_unknown" for row in rows)
        failures = min(5, max(0, failures) + 1) if transient else 0
        delay = round_seconds
        if failures or status == "deferred":
            delay = min(round_seconds, 300 * 2 ** max(0, failures - 1))
        receipt = {"schema": "neyvia.tool-updates/v1", "status": status, "completedAt": utc_now_iso(),
                   "updatedCount": len(changed), "clis": rows, "failures": failures,
                   "nextCheck": time.time() + delay, "retryAfter": delay, "pendingModelRefresh": sorted(pending)}
        messages = [row["message"] for row in rows if row.get("message")]
        if messages:
            receipt["message"] = "\n".join(messages)
        atomic_write_json(path, receipt)
        record_tool_update(root, receipt)
        return receipt


def keep_tools_updated(backend, *, first_delay: float = 45, round_seconds: float = 3600) -> None:
    """Every round checks the current owner setting before starting network or child work."""
    if _updates_disabled():
        return
    time.sleep(first_delay)
    while True:
        tool_update_question.answered.clear()
        try:
            receipt = update_tools_when_due(backend.root, round_seconds=round_seconds)
            delay = receipt.get("retryAfter", min(300, round_seconds))
        except Exception as exc:
            print(f"Tool update round failed: {type(exc).__name__}", flush=True)
            delay = min(300, round_seconds)
        tool_update_question.answered.wait(delay)  # a yes in the bell need not wait for the next hour


def user_cli_update_receipt_path(root: Path) -> Path:
    return Path(root) / ".agent_control" / "user_cli_update.json"


def _installed_npm_version(package: str, prefix: Path) -> str | None:
    folder = npm_package_dir(package, prefix)
    try:
        manifest = json.loads((folder / "package.json").read_text(encoding="utf-8")) if folder else {}
        if isinstance(manifest, dict) and manifest.get("name") == package:
            return str(manifest.get("version") or "") or None
        return None
    except (OSError, ValueError):
        return None


def _owns_npm_launcher(package: str, prefix: Path) -> bool:
    """Do not overwrite npm links, custom shims, or another installer's command."""
    folder = npm_package_dir(package, prefix)
    if not folder or folder.is_symlink() or folder.is_junction() or not folder.resolve().is_relative_to(prefix.resolve()):
        return False
    launcher = _npm_bin(package, prefix)
    if launcher.is_symlink():
        return launcher.resolve().is_relative_to(folder.resolve())
    if not launcher.exists():
        return True  # an installed package with a missing shim can be repaired
    if os.name == "nt":
        try:
            shim = launcher.read_text(encoding="utf-8", errors="replace").replace("\\", "/").lower()
            return f"node_modules/{package}/" in shim
        except OSError:
            return False
    return False


def npm_update_release(package: str, lookup: Callable) -> dict[str, Any]:
    """Constrain Claude before the network lookup, including when a launcher needs repair."""
    settings = claude_updates.policy() if package == claude_updates.PACKAGE else {}
    if settings.get("paused"):
        return settings
    channel = settings.get("channel", "latest")
    release = lookup(package, channel=channel) if channel == "stable" else lookup(package)
    if release.get("version") and settings and not claude_updates.npm_version_allowed(settings, release["version"]):
        return {"paused": "claude_version_limit"}
    return {**release, "channel": channel}


def update_user_global_clis(
    root: Path,
    *,
    packages: dict[str, str | None] | None = None,
    in_use: Callable[[str, Path], bool] | None = None,
    release: Callable[[str], bool] | None = None,
    dry_run: bool = False,
    timeout_seconds: int = DEFAULT_UPDATE_TIMEOUT_SECONDS,
    prefix: Path | None = None,
    record: bool = True,
) -> dict[str, Any]:
    """Bring the person's own npm-installed agent CLIs to their newest release, one by one.

    Only packages already installed are touched; a busy one (a Claude Code session, the Codex
    app-server) is left for the next round unless ``release(app)`` frees it.
    """
    root = Path(root).resolve()
    admission = tool_update_admission(root)
    if not admission["allowed"]:
        return blocked_tool_update(root, admission)
    prefix = prefix or user_npm_prefix()
    rows: list[dict[str, Any]] = []
    for package, app in (USER_GLOBAL_AGENT_CLIS if packages is None else packages).items():
        admission = tool_update_admission(root)
        if not admission["allowed"]:
            rows.append({"package": package, "status": "blocked", "reason": admission["reason"]})
            break
        if prefix is None:
            break
        if package not in USER_GLOBAL_AGENT_CLIS or npm_package_dir(package, prefix) is None:
            continue
        installed = _installed_npm_version(package, prefix)
        binary = _npm_bin(package, prefix)
        runtime_id = app or _RUNTIME_IDS.get(package, binary.stem)
        row: dict[str, Any] = {"runtimeId": runtime_id, "package": package, "before": installed}
        if not installed or not _owns_npm_launcher(package, prefix):
            rows.append({**row, "status": "skipped", "reason": "unverified_npm_install"})
            continue
        target = npm_update_release(package, latest_npm_release)
        if target.get("paused"):
            rows.append({**row, "status": "skipped", "reason": target["paused"]})
            continue
        latest = str(target.get("version") or "")
        row.update(latest=latest or None, channel=target["channel"])
        if not latest:
            rows.append({**row, "status": "deferred", "reason": "latest_version_unknown"})
            continue
        # npm 12 leaves out a package's install step unless the package is named, and Claude Code and OpenCode are only a
        # placeholder without it. Older versions run it anyway and ignore the flag.
        flags = "--ignore-scripts " if runtime_id == "pi" else f"--allow-scripts={package} "
        command = f"npm install -g {flags}{package}@latest"
        install_command = command.removesuffix("@latest") + "@" + target["channel"]
        env = {key: value for key, value in os.environ.items() if key.upper() != "NPM_CONFIG_PREFIX"}
        env["NPM_CONFIG_PREFIX"] = str(prefix)
        if runtime_id == "opencode":  # it makes its data folder at every start: in the one that is already chosen
            env["XDG_DATA_HOME"] = str(opencode_data_home())
        fault = ""
        order = compare_npm_versions(installed, latest)
        if order >= 0:
            fault = _version_probe(root, str(binary), env, package=package, prefix=prefix, expected=installed)
            if not fault:
                rows.append({**row, "status": "skipped", "reason": "already_current"})
                continue
            if order > 0:
                rows.append({**row, "status": "failed", "reason": fault})
                continue
        node = _node_version(root) if target.get("nodeEngine") else ""
        blocked = _node_too_old(root, command, target, node=node)
        if blocked and not fault and package != claude_updates.PACKAGE and target["channel"] == "latest":
            from .runtime_updates import latest_compatible_npm_version
            compatible = latest_compatible_npm_version(package, installed, latest, node)
            if compatible:
                row.update(compatibleVersion=compatible, nodeVersion=node)
                latest = compatible
                install_command = command.removesuffix("@latest") + "@" + compatible
                blocked = ""
        if blocked:
            rows.append({**row, "status": "failed" if fault else "skipped", "reason": blocked,
                         **({"message": f"{package} cannot start. {fault} {blocked}"} if fault else {})})
            continue
        key = f"{package} in {prefix}"
        held = held_release(root, key)
        putting_back = bool(held and held.get("version") == latest and installed == latest and fault and held.get("before"))
        works = installed
        if held.get("before") and held.get("version") == installed and (fault or _version_probe(
                root, str(binary), env, package=package, prefix=prefix, expected=installed)):
            works = str(held["before"])  # what is installed did not start and could not be put back; this one did
        if putting_back:  # it could not be put back when this release failed, so that comes first
            latest = works
            install_command = _npm_command_for(install_command, package, latest)
        elif held and held.get("version") == latest and held["until"] > time.time():
            rows.append({**row, "status": "skipped", "reason": "release_did_not_start"})
            continue
        if not putting_back and tool_update_question.must_wait(runtime_id, prefix, installed, latest):
            rows.append({**row, **tool_update_question.WAITING})
            continue
        if dry_run:
            rows.append({**row, "status": "planned", "command": install_command})
            continue
        def ready():
            admission = tool_update_admission(root)
            if not admission["allowed"]:
                return {"status": "blocked", "reason": admission["reason"]}
            if not _owns_npm_launcher(package, prefix):
                return {"status": "deferred", "reason": "npm_install_changed"}
            if not _can_install(root, app, lambda: (in_use or runtime_in_use)(command, prefix), release):
                return {"status": "deferred", "reason": "in_use_retry_later"}

        def probe():
            version = _installed_npm_version(package, prefix)
            error = _version_probe(root, str(binary), env, package=package, prefix=prefix, expected=latest, fresh=True)
            if not error and (not version or compare_npm_versions(version, latest) < 0):
                return f"npm reports {version or 'no installed version'} for {package}. Expected {latest or installed}."
            return error

        before = works if works != latest else None
        result = _verified_install(install_command, Path.home(), env, timeout_seconds, probe=probe, ready=ready, package=package,
                                   before=before, put_back=_npm_put_back(
                                       install_command, package, before, prefix, root, Path.home(), env, timeout_seconds))
        after = _installed_npm_version(package, prefix)
        if putting_back and result["status"] == "updated":
            result = {**result, "status": "rolled_back", "reason": "earlier_version_put_back",
                      "message": f"{package} works again: Neyvia put version {latest} back."}
        elif result["status"] == "updated":
            forget_held_release(root, key)
        elif before and (result["status"] == "rolled_back" or after != installed):
            hold_release(root, key, latest, before)
        rows.append({**row, **result, "after": after})
        if result["status"] == "blocked":
            break
    receipt = {
        "schema": "neyvia.user_cli_update.v1",
        "completedAt": utc_now_iso(),
        "prefix": str(prefix) if prefix else None,
        "status": "blocked" if any(r["status"] == "blocked" for r in rows)
        else "failed" if any(r["status"] == "failed" for r in rows)
        else "rolled_back" if any(r["status"] == "rolled_back" for r in rows)
        else "planned" if any(r["status"] == "planned" for r in rows)
        else ("deferred" if any(r["status"] == "deferred" for r in rows) else "passed"),
        "updatedCount": sum(1 for r in rows if r["status"] == "updated"),
        "clis": rows,
    }
    if not dry_run:
        messages = [row["message"] for row in rows if row.get("message")]
        if messages:
            receipt["message"] = "\n".join(messages)
        if record:
            atomic_write_json(user_cli_update_receipt_path(root), receipt)
            record_tool_update(root, receipt)
    return receipt


def _update_needed(status: RuntimeInstallStatus, update_command: str) -> tuple[bool, str, str | None]:
    """(update?, reason, latest version) for one runtime.

    Runtimes that compare versions themselves report ``update_available``. For an npm-installed
    CLI that does not, the newest npm release is compared with the installed version.
    """
    if status.update_available:
        return True, "update_reported", status.latest_version
    package = npm_package_of(update_command)
    if package and status.version:
        latest = str(latest_npm_release(package).get("version") or "")
        if latest and compare_npm_versions(status.version, latest) < 0:
            return True, "newer_npm_release", latest
        return False, "already_current" if latest else "latest_version_unknown", latest or None
    return False, "already_current_or_update_not_reported", None


def runtime_auto_update_receipt_path(root: Path) -> Path:
    return root / ".agent_control" / "runtime_update_preflight.json"


def latest_runtime_auto_update_receipt(root: Path) -> dict[str, Any]:
    path = runtime_auto_update_receipt_path(root)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _managed_probe(root, runtime_id, binary, command, env, *, expected=None, fresh=False):
    package = npm_package_of(command)
    prefix = Path(env["NPM_CONFIG_PREFIX"]) if env.get("NPM_CONFIG_PREFIX") else None
    # npm writes into its configured prefix, even if a different shim currently wins on PATH.
    installed = package and prefix and npm_package_dir(package, prefix)
    if package and prefix and (installed or fresh):
        target = _npm_bin(package, prefix)
        fault = _version_probe(root, str(target), env, package=package, prefix=prefix, expected=expected, fresh=fresh)
        if fault or not binary or Path(binary) == target:
            return fault
    if not binary:
        return f"The {runtime_id} command is missing."
    own_prefix = Path(binary).parent if os.name == "nt" else Path(binary).parent.parent
    if package and npm_package_dir(package, own_prefix):
        return _version_probe(root, binary, env, package=package, prefix=own_prefix, expected=expected, fresh=fresh)
    return _version_probe(root, binary, env, expected=expected, fresh=fresh)


def ensure_runtime_auto_update(
    root: Path,
    *,
    runtime_ids: list[str] | tuple[str, ...] | None = None,
    force: bool = False,
    dry_run: bool = False,
    ttl_seconds: int = DEFAULT_UPDATE_TTL_SECONDS,
    timeout_seconds: int = DEFAULT_UPDATE_TIMEOUT_SECONDS,
    skip_missing: bool = False,
    automatic: bool = False,
    in_use: Callable[[str, str], bool] | None = None,
    release: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Update runtimes that have a newer version, and write a receipt.

    ``skip_missing`` reports runtimes that are not installed as skipped, not failed.
    ``in_use(runtime_id, update_command)`` says a runtime is busy: it is skipped this time and
    the receipt is marked ``deferred`` so the next round retries it. ``release(runtime_id)``
    may free a runtime Neyvia itself holds open (for example an idle Codex app-server) first.
    """
    root = Path(root).resolve()
    requested = runtime_ids or DEFAULT_RUNTIME_UPDATE_IDS
    if isinstance(requested, str):
        requested = (requested,)
    if any(_normalize_runtime_id(item) == ALL_RUNTIMES for item in requested):
        requested = tuple(runtime_adapter_map().keys())
    runtime_ids = tuple(
        _normalize_runtime_id(item)
        for item in requested
        if _normalize_runtime_id(item)
    )
    env = runtime_subprocess_env(root)
    if not force and not dry_run and ttl_seconds > 0:
        cached = latest_runtime_auto_update_receipt(root)
        cached_rows = cached.get("runtimes") or []
        if (_receipt_is_fresh(cached, ttl_seconds=ttl_seconds) and cached.get("runtimeIds") == list(runtime_ids)
                and cached_rows and all(automatic and row.get("reason") == "not_installed" or row.get("cliVerified") and not _managed_probe(
                    root, row["runtimeId"], (row.get("after") or row["before"]).get("command"),
                    row["command"], env, expected=row.get("expectedVersion")) for row in cached_rows)):
            cached = dict(cached)
            cached["cacheHit"] = True
            cached["skippedReason"] = "recent_successful_preflight"
            return cached

    started_at = utc_now_iso()
    started = time.monotonic()
    adapters = runtime_adapter_map()
    before_statuses = {} if automatic else {
        item.runtime_id: item
        for item in detect_runtime_statuses(root, force=True)
        if item.runtime_id in runtime_ids
    }
    after_status_objects = dict(before_statuses)
    rows: list[dict[str, Any]] = []
    for runtime_id in runtime_ids:
        adapter = adapters.get(runtime_id)
        before_status = before_statuses.get(runtime_id)
        if adapter is None:
            rows.append(
                _runtime_update_row(
                    runtime_id=runtime_id,
                    status="failed",
                    reason="unknown_runtime",
                    before=before_status,
                )
            )
            continue
        if before_status is None:
            try:
                before_status = adapter.doctor(root)
                after_status_objects[runtime_id] = before_status
            except Exception as exc:  # pragma: no cover - defensive runtime failure
                rows.append(
                    _runtime_update_row(
                        runtime_id=runtime_id,
                        status="failed",
                        reason=f"doctor_failed: {exc}",
                    )
                )
                continue
        update = adapter.update(root)
        command = str(update.get("command") or "").strip()
        package = npm_package_of(command)
        prefix = env.get("NPM_CONFIG_PREFIX")
        installed_npm = bool(package and prefix and npm_package_dir(package, prefix))
        if automatic and package and (runtime_id == "claude-code" or not installed_npm
                                     or not _installed_npm_version(package, Path(prefix))
                                     or not _owns_npm_launcher(package, Path(prefix))):
            # The background worker selects the actual package owner. Do not copy a PATH install here.
            rows.append(_runtime_update_row(runtime_id=runtime_id, status="skipped", reason="handled_by_tool_updater",
                                            before=before_status))
            continue
        if not before_status.detected and not installed_npm:
            rows.append(
                _runtime_update_row(
                    runtime_id=runtime_id,
                    status="skipped" if skip_missing else "failed",
                    reason="not_installed" if skip_missing else "runtime_not_detected",
                    before=before_status,
                )
            )
            continue
        needed, why, latest = _update_needed(before_status, command)
        fault = ""
        if not force and not needed:
            fault = _managed_probe(root, runtime_id, before_status.command, command, env,
                                   expected=latest if package else None)
        if not force and not needed and not fault:
            rows.append(
                _runtime_update_row(
                    runtime_id=runtime_id,
                    status="skipped",
                    reason=why,
                    before=before_status,
                    command=command,
                )
            )
            rows[-1].update(cliVerified=True, expectedVersion=latest if package else None)
            continue
        if automatic and not package and not needed:
            rows.append(_runtime_update_row(runtime_id=runtime_id, status="skipped",
                                            reason="no_update_reported", before=before_status))
            continue
        blocked = _node_too_old(root, command)
        if blocked:
            # npm would install it anyway and leave a CLI that cannot start; keep the working version.
            rows.append(
                _runtime_update_row(
                    runtime_id=runtime_id,
                    status="failed" if fault else "skipped",
                    reason=f"{fault} {blocked}" if fault else blocked,
                    before=before_status,
                    command=command,
                )
            )
            continue
        if not command:
            rows.append(
                _runtime_update_row(
                    runtime_id=runtime_id,
                    status="failed",
                    reason="missing_update_command",
                    before=before_status,
                )
            )
            continue
        if automatic and tool_update_question.must_wait(runtime_id, "runtime", before_status.version, latest):
            rows.append(_runtime_update_row(runtime_id=runtime_id, before=before_status, command=command, **tool_update_question.WAITING))
            continue
        if dry_run:
            rows.append(
                _runtime_update_row(
                    runtime_id=runtime_id,
                    status="planned",
                    reason="dry_run",
                    before=before_status,
                    command=command,
                    follow_up=str(update.get("follow_up") or ""),
                )
            )
            continue
        def ready():
            if automatic and not tool_update_admission(root)["allowed"]:
                return {"status": "deferred", "reason": "automatic_updates_paused"}

            def busy():
                if in_use:
                    return in_use(runtime_id, command)
                if package:
                    return runtime_in_use(command, prefix)
                if automatic:
                    binary = before_status.command
                    return not binary or binary.startswith("wsl:") or executable_in_use(Path(binary))
                return False

            if not _can_install(root, runtime_id, busy, release, automatic=automatic):
                return {"status": "deferred", "reason": "in_use_retry_later"}

        def probe():
            if package:
                from .runtime_updates import _CACHE
                _CACHE.pop(f"npm:{package}", None)
            try:
                after = adapter.doctor(root)
            except Exception as exc:
                return f"Could not check {before_status.label} after installation. {exc}"
            after_status_objects[runtime_id] = after
            fault = _managed_probe(root, runtime_id, after.command or before_status.command, command, env,
                                   expected=latest, fresh=True)
            if fault:
                return fault
            if not after.detected or not after.command:
                return f"Neyvia could not find {before_status.label} after installation."
            if _update_needed(after, command)[0]:
                return f"{before_status.label} still reports an update is available."
            return ""

        after_status_objects.pop(runtime_id, None)
        installed = _installed_npm_version(package, Path(prefix)) if installed_npm else None
        before = installed if installed != latest else None
        put_back = _npm_put_back(command, package, before, Path(prefix), root, root, env, timeout_seconds) if before else None
        result = _verified_install(command, root, env, timeout_seconds, ready=ready, probe=probe, package=package,
                                   before=before, put_back=put_back)
        row = _runtime_update_row(runtime_id=runtime_id, status=result["status"], reason=result["reason"],
                                  command=command, before=before_status, follow_up=str(update.get("follow_up") or ""))
        if result.get("attempts") and runtime_id in after_status_objects:
            row["after"] = asdict(after_status_objects[runtime_id])
        rows.append({**row, **result, "cliVerified": result["status"] == "updated", "expectedVersion": latest})

    invalidate_runtime_status_cache(root)
    after_statuses = {
        runtime_id: asdict(item)
        for runtime_id, item in after_status_objects.items()
    }
    failed = [row for row in rows if row.get("status") == "failed"]
    planned = [row for row in rows if row.get("status") == "planned"]
    executed = [row for row in rows if row.get("status") == "updated"]
    deferred = [row for row in rows if row.get("status") == "deferred"]
    put_back = [row for row in rows if row.get("status") == "rolled_back"]
    receipt = {
        "schema": "fluxio.runtime_auto_update.v1",
        "receiptId": f"runtime_update_{uuid.uuid4().hex[:10]}",
        "startedAt": started_at,
        "completedAt": utc_now_iso(),
        "root": str(root),
        "runtimeIds": list(runtime_ids),
        "force": bool(force),
        "dryRun": bool(dry_run),
        "status": (
            "failed"
            if failed
            else ("rolled_back" if put_back else "planned" if planned else ("deferred" if deferred else "passed"))
        ),
        "updatedCount": len(executed),
        "deferredCount": len(deferred),
        "failedCount": len(failed),
        "skippedCount": len([row for row in rows if row.get("status") == "skipped"]),
        "durationMs": int((time.monotonic() - started) * 1000),
        "runtimes": rows,
        "afterRuntimeStatuses": after_statuses,
    }
    if not dry_run:
        messages = [row["message"] for row in [*failed, *put_back] if row.get("message")]
        if messages:
            receipt["message"] = "\n".join(messages)
            from .ui_command_bus import bus_for
            bus_for(root).emit("notify", {"level": "warning", "message": receipt["message"]})
        atomic_write_json(runtime_auto_update_receipt_path(root), receipt)
    return receipt


def _node_version(root: Path) -> str:
    try:
        completed = subprocess.run(  # noqa: S603
            ["node", "--version"], cwd=str(root), env=runtime_subprocess_env(root), capture_output=True,
            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="console", timeout=15, check=False, **hidden_windows_subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout.strip() if not completed.returncode else ""


def _node_too_old(root: Path, update_command: str, target: dict | None = None, *, node: str | None = None) -> str:
    """A reason when the newest npm release needs a newer Node than this PC runs, else ""."""
    package = npm_package_of(update_command)
    engine = str((target or latest_npm_release(package)).get("nodeEngine") or "") if package else ""
    if not engine:
        return ""
    if node is None:
        node = _node_version(root)
    if not node or node_engine_satisfied(engine, node):
        return ""
    return f"needs_newer_node: {package} wants Node {engine}, this PC has {node}"


def _runtime_update_row(
    *,
    runtime_id: str,
    status: str,
    reason: str,
    before: RuntimeInstallStatus | None = None,
    command: str = "",
    follow_up: str = "",
    duration_ms: int = 0,
    stdout: str = "",
    stderr: str = "",
    exit_code: int | None = None,
) -> dict[str, Any]:
    return {
        "runtimeId": runtime_id,
        "status": status,
        "reason": reason,
        "command": command,
        "followUp": follow_up,
        "exitCode": exit_code,
        "durationMs": duration_ms,
        "stdoutPreview": stdout,
        "stderrPreview": stderr,
        "before": asdict(before) if before is not None else {},
    }


def _receipt_is_fresh(receipt: dict[str, Any], *, ttl_seconds: int) -> bool:
    if not receipt or receipt.get("status") != "passed":
        return False
    completed_at = str(receipt.get("completedAt") or "")
    if not completed_at:
        return False
    try:
        from datetime import datetime

        parsed = datetime.fromisoformat(completed_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    age_seconds = time.time() - parsed.timestamp()
    return 0 <= age_seconds <= ttl_seconds


def _normalize_runtime_id(value: object) -> str:
    normalized = str(value or "").strip().lower().replace("_", "-")
    aliases = {
        "open-code": "opencode",
        "opencode-native": "opencode",
        "openclaw-local": "openclaw",
    }
    return aliases.get(normalized, normalized)


def _preview(value: object, limit: int = 1200) -> str:
    if isinstance(value, bytes):
        text = value.decode("utf-8", errors="replace")
    else:
        text = str(value or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    from .cluster import _redact_provider_circuit_text
    return _redact_provider_circuit_text(text, limit=limit)
