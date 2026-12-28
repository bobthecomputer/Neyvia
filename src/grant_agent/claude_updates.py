"""Claude Code update policy shared by Neyvia's staged and per-user installations."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from .runtime_updates import compare_version_tokens
from .subprocess_utils import capture_bounded_process, cli_error_line

PACKAGE = "@anthropic-ai/claude-code"
_OPT_OUT = ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC")


def _disabled(env) -> bool:
    return any(str(env.get(key, "")).strip().lower() in {"1", "true", "yes", "on"} for key in _OPT_OUT)


def policy() -> dict[str, Any]:
    """Read only update preferences. Never pass a project's settings to an unattended installer."""
    if _disabled(os.environ):
        return {"paused": "claude_updates_disabled"}
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    if os.name == "nt":
        managed = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ClaudeCode"
    else:
        managed = Path("/Library/Application Support/ClaudeCode" if sys.platform == "darwin" else "/etc/claude-code")
    result: dict[str, Any] = {"channel": "latest"}
    for path in (user / "settings.json", managed / "managed-settings.json",
                 *sorted((managed / "managed-settings.d").glob("*.json"))):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return {"paused": "claude_update_settings_unreadable"}
        if not isinstance(data, dict) or not isinstance(data.get("env", {}), dict):
            return {"paused": "claude_update_settings_unreadable"}
        if _disabled(data.get("env", {})):
            return {"paused": "claude_updates_disabled"}
        for key in ("autoUpdatesChannel", "minimumVersion", "requiredMinimumVersion", "requiredMaximumVersion"):
            if key in data:
                result["channel" if key == "autoUpdatesChannel" else key] = str(data[key])
    if result["channel"] not in {"stable", "latest"}:
        return {"paused": "unknown_claude_update_channel"}
    return result


def npm_version_allowed(settings: dict, version: str) -> bool:
    for key in ("minimumVersion", "requiredMinimumVersion", "requiredMaximumVersion"):
        if limit := settings.get(key):
            order = compare_version_tokens(version, limit)
            if (key == "requiredMaximumVersion" and order > 0) or (key != "requiredMaximumVersion" and order < 0):
                return False
    return True


def _native_versions() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "claude/versions"


def _native_launcher() -> Path | None:
    """Recognize the native installer. A PATH shim can belong to npm, a cask or WinGet."""
    home = Path.home()
    launcher = home / ".local/bin" / ("claude.exe" if os.name == "nt" else "claude")
    if not launcher.is_file():
        return None
    if os.name == "nt" and not launcher.is_symlink():
        return launcher
    return launcher if launcher.resolve().parent == _native_versions().resolve() else None


def update_native(root: Path, *, timeout: float = 300) -> dict[str, Any] | None:
    """Let the native installer enforce its release channel and version floor, then verify its own launcher."""
    from . import tool_update_question
    from .runtime_auto_update import _can_install, executable_in_use, held_release, hold_release, tool_update_admission
    from .runtime_updates import compare_npm_versions, latest_npm_release
    binary = _native_launcher()
    if not binary:
        return None
    row = {"runtimeId": "claude-code", "package": PACKAGE, "source": "native", "status": "skipped"}
    admission = tool_update_admission(root)
    if not admission["allowed"]:
        return {**row, "status": "blocked", "reason": admission["reason"]}
    if reason := policy().get("paused"):
        return {**row, "reason": reason}
    held = f"{PACKAGE} in {binary}"
    if held_release(root, held).get("until", 0) > time.time():
        return {**row, "reason": "release_did_not_start"}
    # The installer keeps earlier versions, one file each. The launcher points at one of them; on Windows it is a copy.
    working = os.readlink(binary) if binary.is_symlink() else ""
    failed = ""

    def put_back(error):
        if not row.get("before") or binary.is_symlink() and os.readlink(binary) == working:
            return None
        kept = binary.parent / working if working else _native_versions() / row["before"]
        if not kept.is_file():
            return None
        try:
            version()
            return None  # it starts: whatever went wrong, the person can work with it
        except (OSError, RuntimeError):
            pass
        spare = binary.with_name(binary.name + ".neyvia")
        spare.unlink(missing_ok=True)
        if working:
            spare.symlink_to(working)
        else:
            shutil.copy2(kept, spare)
        os.replace(spare, binary)
        row["after"] = version()
        hold_release(root, held, failed or None, row["before"])
        return {**row, "status": "rolled_back", "reason": str(error), "message":
                f"The update of Claude Code did not work, so Neyvia put version {row['before']} back. "
                f"{str(error).rstrip('.')}. Neyvia tries again later."}

    def run(arg, seconds):
        done = capture_bounded_process([str(binary), arg], cwd=Path.home(), env=dict(os.environ),
                                       input_text=None, timeout=seconds)
        if done["timedOut"]:
            raise RuntimeError(f"claude {arg} timed out.")
        if done["returncode"]:
            raise RuntimeError(cli_error_line(done["stderr"] or done["stdout"]) or f"claude {arg} failed.")
        return done["stdout"] or done["stderr"] or ""

    def version():
        match = re.search(r"\b(\d+\.\d+\.\d+)\b", run("--version", 30))
        if not match:
            raise RuntimeError("Claude Code did not report a version.")
        return match[1]

    try:
        if tool_update_question.looking():  # its own updater installs at once, so npm says which version there is
            settings = policy()
            latest = latest_npm_release(PACKAGE, channel=settings.get("channel", "latest")).get("version")
            if not latest:
                return {**row, "status": "deferred", "reason": "latest_version_unknown"}
            before = version()
            if compare_npm_versions(before, latest) >= 0 or not npm_version_allowed(settings, latest):
                return {**row, "before": before, "reason": "already_current"}
            if tool_update_question.must_wait("claude-code", binary, before, latest):
                return {**row, "before": before, "latest": latest, **tool_update_question.WAITING}
        if not _can_install(root, "claude-code", lambda: executable_in_use(binary), None):
            return {**row, "status": "deferred", "reason": "in_use_retry_later"}
        row["before"] = version()
        admission = tool_update_admission(root)
        if not admission["allowed"]:
            return {**row, "status": "blocked", "reason": admission["reason"]}
        if executable_in_use(binary):
            return {**row, "status": "deferred", "reason": "in_use_retry_later"}
        output = run("update", timeout)
        claimed = re.search(r"to version v?(\d+\.\d+\.\d+)", output, re.I)
        failed = claimed[1] if claimed else ""
        row["after"] = version()
        if claimed and claimed[1] != row["after"]:
            raise RuntimeError("Claude Code's launcher does not report the installed version.")
        if row["after"] == row["before"]:
            if not re.search(r"up[- ]to[- ]date|already (?:on |at )?(?:the )?latest", output, re.I):
                raise RuntimeError("Claude Code did not confirm an update or a current version.")
            return {**row, "reason": "already_current"}
        return {**row, "status": "updated", "reason": "cli_verified"}
    except (OSError, RuntimeError) as exc:
        try:
            if back := put_back(exc):
                return back
        except (OSError, RuntimeError):
            pass  # neither starts, or the file is held: the message below says that the update failed
        return {**row, "status": "failed", "reason": str(exc), "message": f"Claude Code update failed. {exc}"}
