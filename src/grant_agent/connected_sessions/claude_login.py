"""Claude Code's own sign-in, finished from any device.

``claude auth login`` prints a claude.com link and waits at "Paste code here". This keeps that
process running on the PC (one at a time, for up to 15 minutes), returns the link, and later
writes the code the user pasted to its input, exactly as a terminal would. The code is passed
through once and never logged or stored; tokens stay in Claude Code's own credential store.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..local_network_policy import LocalOnlyError
from ..person_windows import for_the_person
from ..subprocess_utils import hidden_windows_subprocess_kwargs
from .claude_stream import ClaudeSessionError
from ..proofs_a_providers import checked

LOGIN_TTL_SECONDS = 15 * 60
START_TIMEOUT_SECONDS = 25
FINISH_TIMEOUT_SECONDS = 45
PROMPT = "Paste code here"
_URL = re.compile(r"https://claude\.(?:com|ai)/\S*oauth\S*")
_CODE = re.compile(r"^[A-Za-z0-9._~#=-]{10,512}$")


# Refusals carry a code the broker turns into its error responses.
LoginError = ClaudeSessionError

# The one record of how Claude Code's command line was last seen signed in on this PC. Every
# ``claude auth status`` reading (the chat's, Connections', Agent apps') and every turn the CLI refused
# for its sign-in writes it; every surface shows the newest one, so a chat banner and a Settings card
# can never disagree. Kind and label only: never a token, an email or a credential path.
AUTH_KINDS = {"subscription", "api-key", "gateway", "signed-out", "unknown"}


def _seen_path(root: Path) -> Path:
    return Path(root) / ".agent_control" / "connected" / "claude-auth.json"


def remember_auth(root: Path | None, kind: str, label: str, source: str) -> None:
    """Record a fresh sign-in observation; ``unknown`` (no answer) never replaces a real one."""
    if root is None or kind not in AUTH_KINDS or kind == "unknown":
        return
    path, before = _seen_path(root), seen_auth(root)
    row = {"kind": kind, "label": str(label)[:120], "source": str(source)[:40],
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        temp.write_text(json.dumps(row), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        pass  # a missed record only leaves the previous observation in place
    from ..model_catalog import sign_ins_seen
    sign_ins_seen(root, {"claude-code": kind != "signed-out"}, {"claude-code": before["kind"] != "signed-out"} if before else None)


_CLI_LABELS = {"subscription": "your Claude account", "api-key": "an API key", "signed-out": "no sign-in"}


def remember_cli_answer(root: Path | None, kind: str, source: str) -> None:
    """Record what ``claude auth status`` itself answered for another screen (harness_auth_inventory's cliAuthKind)."""
    if kind in _CLI_LABELS:
        remember_auth(root, kind, _CLI_LABELS[kind], source)


def seen_auth(root: Path | None) -> dict[str, Any] | None:
    """The newest recorded observation ({kind, label, source, at}), or None."""
    if root is None:
        return None
    try:
        row = json.loads(_seen_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return row if isinstance(row, dict) and row.get("kind") in AUTH_KINDS and isinstance(row.get("at"), str) else None


class CliLogin:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._out: list[str] = []
        self._started = 0.0

    def _pump(self, proc: subprocess.Popen, out: list[str]) -> None:
        stream = proc.stdout
        while stream is not None:
            chunk = stream.read1(4096) if hasattr(stream, "read1") else stream.read(1)
            if not chunk:
                return
            out.append(chunk.decode("utf-8", "replace"))
            if sum(len(part) for part in out) > 64 * 1024:
                del out[:-8]

    def _stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.kill()
        self._proc = None

    def start(self, cli: list[str], cwd: Path, env: dict[str, str]) -> str:
        """Start a fresh sign-in and return its link."""
        with self._lock:
            self._stop()
            out: list[str] = []
            try:
                proc = for_the_person(subprocess.Popen(  # it opens the browser itself
                    [*cli, "auth", "login"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, cwd=str(cwd), env=env, **hidden_windows_subprocess_kwargs()))
            except LocalOnlyError as exc:
                raise LoginError("local_only", "Local-only is on. Turn it off in Settings to sign in to Claude Code.") from exc
            except OSError as exc:
                raise LoginError("sign_in_failed", "Claude Code's sign-in couldn't start.") from exc
            threading.Thread(target=self._pump, args=(proc, out), name="claude-login", daemon=True).start()
            deadline = time.monotonic() + START_TIMEOUT_SECONDS
            while time.monotonic() < deadline and proc.poll() is None:
                text = "".join(out)
                found = _URL.search(text)
                if found and PROMPT in text:
                    self._proc, self._out, self._started = proc, out, time.monotonic()
                    return found.group(0)
                time.sleep(0.1)
            if proc.poll() is None:
                proc.kill()
            raise LoginError("sign_in_failed", "Claude Code's sign-in didn't show a link. Try again.")

    @checked("providers.claude.login")
    def finish(self, code: Any) -> str:
        """Hand the pasted code to the waiting sign-in; returns Claude Code's short failure note, or ""."""
        value = str(code or "").strip()
        if not _CODE.fullmatch(value):
            raise LoginError("invalid_code", "That doesn't look like the code from Claude's page. Copy the whole code.")
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or time.monotonic() - self._started > LOGIN_TTL_SECONDS:
                self._stop()
                raise LoginError("sign_in_expired", "That sign-in has ended. Start it again.")
            mark = len("".join(self._out))
            try:
                assert proc.stdin is not None
                proc.stdin.write((value + "\r\n").encode("utf-8"))
                proc.stdin.flush()
            except OSError as exc:
                self._stop()
                raise LoginError("sign_in_expired", "That sign-in has ended. Start it again.") from exc
            try:
                proc.wait(FINISH_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            reply = "".join(self._out)[mark:]
            ok = proc.poll() == 0
            self._stop()
        if ok:
            return ""
        note = next((line.strip() for line in reply.splitlines() if "fail" in line.lower() or "error" in line.lower()), "")
        return note.replace(value, "")[:160]
