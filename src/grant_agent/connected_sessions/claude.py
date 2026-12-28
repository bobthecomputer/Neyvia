"""Claude Code adapter for connected sessions.

Reads the sessions Claude Code keeps under ``~/.claude/projects`` (made in the terminal CLI or the
Claude desktop app's Code tab) and continues the SAME session by driving the official, unmodified
``claude`` CLI over stream-json (see ``claude_stream``). Nothing here reads or relays credentials:
the CLI signs in with the user's own login, and Neyvia never sets an API key or token.
"""
from __future__ import annotations

import dataclasses
import hashlib
from collections import OrderedDict

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import connected_row_store as row_store, tool_discovery
from ..external_chat_inventory import _host
from ..model_catalog import incomplete_listing, model_listed
from ..project_privacy import read_plain
from ..subprocess_utils import hidden_windows_subprocess_kwargs
from ..proofs_a_providers import checked
from .claude_items import (
    collapse, folder_name, int_or_none, parse_identity, session_identity, session_origin, valid_session_id,
)
from .claude_stream import (
    _ERROR_TEXT, ClaudeRun, ClaudeSessionError, IDLE_TIMEOUT_SECONDS, INTERRUPT_GRACE_SECONDS, LINE_BYTES, PENDING_TIMEOUT_SECONDS, child_env,
    LOCAL_ONLY_MESSAGE, cli_permission_mode, cli_prefix, kill_process_tree, own_state_rules, start_process,
)
from .claude_login import CliLogin, remember_auth, seen_auth
from .claude_terminal import ClaudeTerminalRun, terminal_available
from .claude_transcript import StoreCache, SummaryIndex, config_dir, find_session_file, iter_session_files, note_odd_record
from .model import Capabilities, ContextUsage, Emit, ItemsPage, LiveOwner, SessionStatus, SessionSummary, TurnOptions, turn_stopped
from .claude_context import known_window, load_window, positive, save_window

__all__ = ["ClaudeAdapter", "ClaudeSessionError"]

AGENTS_TTL_SECONDS = 2.0
# Claude Code rewrites ``<config>/sessions/<pid>.json`` whenever a session's status
# changes and removes it on exit. While that folder is unchanged the last
# ``claude agents --json`` (~0.5 s of process start per call) still holds; it is
# re-run at least this often anyway, for a process that died without cleaning up.
AGENTS_MAX_AGE_SECONDS = 30.0
AGENTS_TIMEOUT_SECONDS = 8.0
_AGENTS_OBSERVATIONS = OrderedDict()
_AGENTS_OBSERVATION_LOCK = threading.RLock()
MODELS_TTL_SECONDS = 300.0
AUTH_TTL_SECONDS = 300.0
LISTING_TTL_SECONDS = 60.0
MAX_MESSAGE_CHARS = 1_000_000  # sent on stdin, so no command-line limit applies
_SESSION_LEAVING = ("/clear", "/reset", "/new", "/branch", "/fork", "/resume")
_TYPED_COMMAND = re.compile(r"/([A-Za-z][\w:-]*)(?=\s|$)")

_MODE_LABELS = {
    "manual": ("Ask before acting", "Ask before file edits and shell commands."),
    "acceptEdits": ("Accept edits", "Apply file edits without asking; still ask before shell commands."),
    "plan": ("Plan", "Explore and plan without changing files."),
    "auto": ("Auto", "A classifier approves or denies each prompt."),
    "dontAsk": ("Don't ask", "Deny anything that would need a prompt."),
    "bypassPermissions": ("Bypass permissions", "Run everything without asking. Only for a sandbox."),
}
_STATUS_OF_RUN = {"running": "working", "queued": "working", "waiting_approval": "waiting_approval", "waiting_input": "waiting_input"}


# Claude Code sessions started from a terminal or a script (not the desktop app) are grouped as CLI chats.
CLI_ENTRYPOINTS = frozenset({"cli", "sdk-cli", "sdk-py", "sdk-ts"})

class _ClaudeFiles:
    """Only methods that can use the transcript store without consulting a running agent."""
    app = "claude-code"

    def __init__(self, adapter):
        self._adapter = adapter
        self.read_media = adapter.read_media
        self.tool_output = adapter.tool_output

    def list_sessions(self, *, include_archived=False):
        return self._adapter.list_sessions(include_archived=include_archived, local_only=True)

    def read(self, session_id, **kwargs):
        return self._adapter.read(session_id, local_only=True, **kwargs)

    def read_recent(self, session_id, **kwargs):
        return self.read(session_id, defer_plan=True, **kwargs)

    def options(self, session_id):
        self._adapter._locate(session_id)
        return {"readOnly": True, "models": [], "permissionModes": [], "transports": [],
                "skills": [], "mcpServers": [], "plugins": [],
                "auth": {"kind": "unknown", "label": "Local-only is on"}}


class ClaudeAdapter:
    app = "claude-code"
    local_only_reason = LOCAL_ONLY_MESSAGE
    hands_over = True  # model.may_hand_over

    def __init__(self, *, state_root: str | Path | None = None, config_dir: str | Path | None = None, cli_path: str | Path | None = None,
                 host: dict[str, str] | None = None, extra_args: list[str] | None = None,
                 extra_env: dict[str, str] | None = None, idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 pending_timeout: float = PENDING_TIMEOUT_SECONDS, interrupt_grace: float = INTERRUPT_GRACE_SECONDS,
                 context_probe: bool = True, agents_ttl: float = AGENTS_TTL_SECONDS):
        self._config_dir = Path(config_dir).expanduser() if config_dir else None
        self.state_root = Path(state_root).resolve() if state_root is not None else None
        if self.state_root is not None:
            from .plan_limits import claude_limits
            claude_limits(self.state_root)  # Registry supplies the state root before any rate event arrives.
        # ``cli_path`` may be one executable or a command list such as [python, fake_cli.py] (tests, proof rigs).
        self._cli_override = cli_prefix(cli_path) if cli_path else None
        self._host = host or _host()
        self.extra_args, self.extra_env = list(extra_args or []), dict(extra_env or {})
        self.idle_timeout, self.pending_timeout, self.interrupt_grace = idle_timeout, pending_timeout, interrupt_grace
        self.context_probe, self.agents_ttl = context_probe, agents_ttl
        self._lock = threading.RLock()
        self._indexes: dict[str, SummaryIndex] = {}
        self._kept_facts: dict[str, dict] | None = None  # what earlier starts read, until the first list has used it
        self._stores = StoreCache()
        self._runs: dict[str, ClaudeRun] = {}
        self._active_sessions: set[str] = set()
        self._windows: dict[str, int] = {}
        self._live_media: dict[str, tuple[bytes, str]] = {}
        self._login = CliLogin()
        self._agents_cache: tuple[float, list[dict] | None] = (0.0, None)
        self._agents_signature: tuple | None = None
        self._agents_lock = threading.Lock()
        self._models_cache: tuple[float, list[dict]] | None = None
        self._models_from: list[str] | None = None  # the program that gave the list; another version names other models
        self._model_load = threading.Lock()
        self._help_cache: tuple[float, str] | None = None
        self._listing_cache: dict[str, tuple[float, Any]] = {}
        self._auth_cache: tuple[float, dict[str, Any]] | None = None
        self.terminal_spawn = None  # tests replace the hidden-terminal launcher
        self._files = _ClaudeFiles(self)

    # ------------------------------------------------------------------ paths and the CLI

    def _projects(self) -> Path:
        return (self._config_dir or config_dir()) / "projects"

    def history_reader(self, *, local_only=False):
        return self._files if local_only else self

    def has_local_history(self) -> bool:
        """A missing CLI prevents turns but does not prevent reading saved transcripts."""
        try:
            return self._projects().is_dir()
        except OSError:
            return False

    def _cli(self) -> list[str] | None:
        """Command that starts the CLI, or None when it is not installed."""
        if self._cli_override is not None:
            return self._cli_override if Path(self._cli_override[-1]).is_file() else None
        from ..connected_claude_chats import _cli_path  # resolves the real claude.exe behind npm's shim

        path = _cli_path()
        return [str(path)] if path else None

    def available(self) -> tuple[bool, str | None]:
        if self._cli() is None:
            found = shutil.which("claude") if self._cli_override is None else None
            launch = tool_discovery.launch_argv(found) if found else None
            if found and len(launch or []) != 1:  # only a batch file on Windows; elsewhere a script is started as it is
                options = bool(launch) and not launch[-1].lower().endswith((".js", ".cjs", ".mjs"))
                why = ("it adds options of its own to claude.exe" if options else "it starts an older Claude Code that runs in Node.js" if launch
                       else "it sets something up first, or starts Claude Code in a way Neyvia cannot follow")
                fix = "Put" if options else "Update Claude Code, or put"
                return False, (f"Neyvia found {found}, but chats cannot use it: {why}. "
                               f"{fix} the folder of claude.exe before it in your PATH.")
            return False, "Claude Code is not installed on this computer. Set it up in Settings, Connections."
        return True, None

    def _run_cli(self, args: list[str], timeout: float, cwd: str | None = None) -> subprocess.CompletedProcess | None:
        cli = self._cli()
        if cli is None:
            return None
        try:
            return subprocess.run([*cli, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout, cwd=cwd or str(Path.home()), env=child_env(self.extra_env), check=False,
                                  **hidden_windows_subprocess_kwargs())
        except (OSError, subprocess.TimeoutExpired):
            return None

    # ------------------------------------------------------------------ live sessions

    @checked("providers.claude.live")
    def _agents_entries(self, force: bool = False) -> list[dict] | None:
        """Share live probes across rebuilt adapters; send-time force remains fresh."""
        key = (str((self._config_dir or config_dir()).resolve()), tuple(self._cli() or []),
               hashlib.sha256(json.dumps(self.extra_env, sort_keys=True).encode()).digest())
        with _AGENTS_OBSERVATION_LOCK:
            shared = _AGENTS_OBSERVATIONS.get(key)
            if shared and shared[0][0] > self._agents_cache[0]:
                self._agents_cache, self._agents_signature = shared
            rows = self._agents_entries_observed(force)
            _AGENTS_OBSERVATIONS[key] = (self._agents_cache, self._agents_signature)
            _AGENTS_OBSERVATIONS.move_to_end(key)
            while len(_AGENTS_OBSERVATIONS) > 64:
                _AGENTS_OBSERVATIONS.popitem(last=False)
            return rows

    def _agents_entries_observed(self, force=False):
        with self._agents_lock:
            stamp, cached = self._agents_cache
            age = time.perf_counter() - stamp
            if not force and age < self.agents_ttl:
                return cached
            if not force and self.agents_ttl > 0 and cached is None and stamp and age < AGENTS_MAX_AGE_SECONDS:
                return None  # Failed discovery is unknown, not a reason to launch every two seconds.
            signature = self._sessions_signature()
            if (not force and self.agents_ttl > 0 and cached is not None and signature is not None
                    and signature == self._agents_signature and age < AGENTS_MAX_AGE_SECONDS):
                return cached
            done = self._run_cli(["agents", "--json"], AGENTS_TIMEOUT_SECONDS)
            rows: list[dict] | None = None
            if done is not None and done.returncode == 0:
                try:
                    value = json.loads(done.stdout)
                    rows = [row for row in value if isinstance(row, dict)] if isinstance(value, list) else None
                except ValueError:
                    rows = None
            # perf_counter: Windows moves monotonic() only every 16 ms, so two looks could carry the same stamp.
            self._agents_cache = (time.perf_counter(), rows)
            self._agents_signature = signature
            return rows

    def _sessions_signature(self) -> tuple | None:
        """Names, sizes and write times of Claude Code's live-session files; None when unreadable."""
        folder = (self._config_dir or config_dir()) / "sessions"
        try:
            with os.scandir(folder) as entries:
                rows = []
                for entry in entries:
                    if entry.name.endswith(".json"):
                        info = entry.stat()
                        rows.append((entry.name, info.st_mtime_ns, info.st_size))
        except FileNotFoundError:
            return ()  # No live writers; don't restart the CLI every two seconds.
        except OSError:
            return None
        return tuple(sorted(rows))

    def _own_pids(self) -> set[int]:
        with self._lock:
            return {run.pid for run in self._runs.values() if run.pid}

    def live_status(self) -> dict[str, tuple[SessionStatus, LiveOwner | None]]:
        return self._live_from_entries(self._agents_entries())

    def _recent_live_status(self) -> dict | None:
        # An opening read uses a recent observation or unknown. A CLI status probe
        # can take eight seconds; only send-time ownership checks may wait on it.
        stamp, cached = self._agents_cache
        age = time.perf_counter() - stamp
        with self._lock:
            start = age >= self.agents_ttl and not getattr(self, "_recent_live_refreshing", False)
            if start:
                self._recent_live_refreshing = True
        if start:
            threading.Thread(target=self._refresh_recent_live, name="claude-live-status", daemon=True).start()
        return self._live_from_entries(cached) if cached is not None and age < AGENTS_MAX_AGE_SECONDS else None

    def _refresh_recent_live(self) -> None:
        try:
            self._agents_entries()
        finally:
            with self._lock:
                self._recent_live_refreshing = False

    def _live_from_entries(self, entries) -> dict[str, tuple[SessionStatus, LiveOwner | None]]:
        result: dict[str, tuple[SessionStatus, LiveOwner | None]] = {}
        own = self._own_pids()
        for row in entries or []:
            session = str(row.get("sessionId") or "")
            if not session or row.get("pid") in own:
                continue
            try:
                identity = session_identity(valid_session_id(session), self._host)
            except ValueError:
                continue
            status: SessionStatus = "working" if row.get("status") == "busy" else "idle" if row.get("status") == "idle" else "unknown"
            result[identity] = (status, "cli" if row.get("kind") == "background" else "app")
        with self._lock:
            for run in self._runs.values():
                if run.session_id:
                    result[session_identity(run.session_id, self._host)] = (_STATUS_OF_RUN.get(run.state, "working"), "neyvia")  # type: ignore[assignment]
        return result

    def _foreign_owner(self, session_id: str) -> dict[str, Any] | None:
        """Who has this session open right now (per ``claude agents --json``), excluding Neyvia's own processes."""
        rows = self._agents_entries(force=True)
        if rows is None:
            raise ClaudeSessionError("live_check_unavailable", "Neyvia could not check whether this session is open in Claude Code, so it did not send. Try again in a moment.")
        own = self._own_pids()
        for row in rows:
            if row.get("sessionId") == session_id and row.get("pid") not in own:
                return row
        return None

    # ------------------------------------------------------------------ list

    def _index(self, path: Path) -> SummaryIndex:
        key = str(path)
        with self._lock:
            index = self._indexes.get(key)
            if index is None:
                if self._kept_facts is None:
                    self._kept_facts = row_store.transcript_facts(self.state_root)
                index = self._indexes[key] = SummaryIndex(path, path.stem, self._kept_facts.pop(key, None))
        index.refresh()
        return index

    @checked("providers.claude.capabilities")
    def _capabilities(self, owner: LiveOwner | None, status: SessionStatus | None = None, *, installed: bool | None = None) -> Capabilities:
        if not (self._cli() is not None if installed is None else installed):
            return Capabilities(setup_connection=True, reason="Claude Code is not installed on this computer. Set it up in Settings, Connections.")
        elsewhere = owner in ("app", "cli")
        # Open in the Claude app or a terminal but idle: Neyvia adds to the same chat. Only while
        # Claude is working there would two programs write one chat at once, so only then sending is refused.
        # A background session ("cli") is a headless agent that can resume by itself: never shared.
        busy = elsewhere and (status != "idle" or owner == "cli")
        return Capabilities(
            continue_session=not busy, new_session=True, stop=True, approvals=True, questions=True, images=True,
            compact=not busy, steer=not elsewhere, model_choice=True, effort_choice=True, permission_choice=True,
            billing="agent-sdk-credits", fork=elsewhere,
            reason=("A background Claude Code session is using this chat. Try again after that session ends." if owner == "cli"
                    else "Claude Code is working on this chat. Wait until it finishes, then try again.") if busy else None,
        )

    @checked("providers.claude.summary")
    def _summary(self, index: SummaryIndex, live: dict[str, tuple[SessionStatus, LiveOwner | None]] | None,
                 installed: bool | None = None, *, local_only=False) -> SessionSummary:
        identity = session_identity(index.session_id, self._host)
        status, owner = ("unknown", None) if live is None else live.get(identity, ("idle", None))
        return SessionSummary(
            id=identity, app="claude-code", title=index.title, updated_at=index.updated_iso(), created_at=index.created,
            last_user_at=index.last_user_at, last_assistant_at=index.last_assistant_at,
            cwd=index.cwd, project=folder_name(index.cwd), git_branch=index.git_branch, model=index.model, status=status,
            live_owner=owner, origin=session_origin(index.cwd), background=index.entrypoint in CLI_ENTRYPOINTS,
            host_device_id=self._host["deviceId"],  # type: ignore[arg-type]
            host_device_name=self._host["deviceName"], archived=False,
            capabilities=Capabilities(reason=self.local_only_reason) if local_only else self._capabilities(owner, status, installed=installed),
        )

    def list_sessions(self, *, include_archived: bool = False, local_only=False) -> list[SessionSummary]:
        rows_live = not local_only and self._agents_entries() is not None
        live = self.live_status() if rows_live else None
        installed = not local_only and self._cli() is not None  # one PATH lookup per listing, not one per chat
        summaries, unkept, settled = [], [], (time.time() - 60) * 1e9
        for path in iter_session_files(self._projects()):
            try:
                index = self._index(path)
                if index.has_content:
                    summaries.append(self._summary(index, live, installed, local_only=local_only))
            except OSError:
                continue
            except Exception as error:  # noqa: BLE001 - one unreadable chat never hides the others or blocks a new one
                note_odd_record(path, "left out of the chat list", error)
                continue
            if index.sig and index.sig != index.kept_sig and index.sig[1] < settled:
                unkept.append(index)
                if len(unkept) >= 200:  # the first list of a PC takes minutes: a start cut short keeps what it read
                    self._keep_facts(unkept)
        with self._lock:
            gone, self._kept_facts = list(self._kept_facts or ()), {}
        if unkept or gone:
            self._keep_facts(unkept, gone)
        from .seen import _epoch
        summaries.sort(key=lambda summary: _epoch(summary.updated_at) or 0, reverse=True)
        return summaries

    def _keep_facts(self, indexes: list[SummaryIndex], gone=()) -> None:
        facts = {str(index.path): index.facts() for index in indexes}
        if row_store.keep_transcript_facts(self.state_root, facts, gone):
            for index in indexes:
                index.kept_sig = tuple(facts[str(index.path)]["sig"])
        indexes.clear()

    # ------------------------------------------------------------------ read

    def _session_id(self, session_id: str) -> str:
        try:
            return parse_identity(session_id, self._host) if str(session_id).startswith("external:") else valid_session_id(str(session_id))
        except ValueError as exc:
            raise ClaudeSessionError("session_unavailable", "This Claude Code session is not available on this device.") from exc

    def has_history(self, session_id: str, *, fresh: bool = True) -> bool:
        """Whether Claude Code keeps a transcript for this session (a new chat whose first message never went in has none).
        fresh=False answers a miss from a project listing up to 10 s old (a chat list asks this per failed chat)."""
        try:
            return find_session_file(self._projects(), self._session_id(session_id), refresh_missing=fresh) is not None
        except (ValueError, ClaudeSessionError):
            return False

    def _locate(self, session_id: str) -> tuple[str, Path]:
        sid = self._session_id(session_id)
        path = find_session_file(self._projects(), sid, refresh_missing=True)
        if path is None:
            raise ClaudeSessionError("session_unavailable", "This Claude Code session is not available on this device.")
        return sid, path

    def change_marker(self, session_id: str) -> tuple:
        """What the chat's files look like now, without reading them: the chat's own transcript and its sub-agents'.
        The same answer as last time means nothing new was written."""
        sid, path = self._locate(session_id)
        own = path.stat()
        newest, total, count = 0, 0, 0
        try:
            with os.scandir(path.parent / sid / "subagents") as entries:
                for entry in entries:
                    if entry.name.endswith(".jsonl"):
                        # os.stat, not entry.stat: Windows updates a directory listing late for a file still open.
                        info = os.stat(entry.path)
                        newest, total, count = max(newest, info.st_mtime_ns), total + info.st_size, count + 1
        except OSError:
            pass
        return (own.st_mtime_ns, own.st_size, newest, total, count)

    def _settings(self) -> dict[str, Any]:
        """Only the few non-secret keys this adapter uses; the rest of settings.json (env, helpers) is never kept."""
        try:
            raw = json.loads(((self._config_dir or config_dir()) / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        permissions = raw.get("permissions") if isinstance(raw.get("permissions"), dict) else {}
        environment = raw.get("env") if isinstance(raw.get("env"), dict) else {}
        return {
            "model": raw["model"] if isinstance(raw.get("model"), str) else None,
            "defaultMode": permissions.get("defaultMode") if isinstance(permissions.get("defaultMode"), str) else None,
            "effortLevel": raw["effortLevel"] if isinstance(raw.get("effortLevel"), str) else None,
            "autoCompactWindow": int_or_none(raw.get("autoCompactWindow")),
            "disable1mContext": environment.get("CLAUDE_CODE_DISABLE_1M_CONTEXT") == "1",
        }

    @checked("providers.claude.context")
    def _context(self, index: SummaryIndex) -> ContextUsage:
        saved = load_window(self.state_root, index.session_id, index.model)
        settings = self._settings()
        threshold = settings.get("autoCompactWindow") or positive(saved.get("autoCompactTokens"))
        window = index.windows.get(index.model or "") or positive(saved.get("windowTokens"))
        from_model = window is None
        if from_model:
            window = known_window(index.model, disable_1m=settings.get("disable1mContext", False))
        return ContextUsage(
            used_tokens=index.used, window_tokens=window, auto_compact_tokens=threshold,
            source="claude-transcript" + ("+settings" if threshold else ""), updated_at=index.used_at,
            window_source="model-default" if from_model and window else None, parts=getattr(index, "used_parts", None),
        )

    def _remember_context(self, session_id: str, model: str | None, context: ContextUsage) -> None:
        save_window(self.state_root, session_id, model, context)

    @checked("providers.claude.page")
    def read(self, session_id: str, *, cursor: str | None = None, before_seq: int | None = None, limit: int = 200,
             defer_plan: bool = False, local_only=False) -> ItemsPage:
        # Older/delta pages do not own the current checklist. Keep them on the
        # same bounded reader as a live peek instead of rescanning a long plan.
        defer_plan = defer_plan or cursor is not None or before_seq is not None
        sid, path = self._locate(session_id)
        try:
            index = self._index(path)
            store = self._stores.get(path, sid, index.cwd)
            items, has_earlier, new_cursor = store.page(cursor=cursor, before_seq=before_seq, limit=limit)
            plan, plan_pending = store.recent_plan() if defer_plan else (store.plan(), False)
        except OSError as exc:
            raise ClaudeSessionError("session_unavailable", "This Claude Code session could not be read right now.") from exc
        live = None
        if not local_only:
            live = self._recent_live_status() if defer_plan else self.live_status() if self._agents_entries() is not None else None
        return ItemsPage(session=self._summary(index, live, local_only=local_only), items=items, context=self._context(index), cursor=new_cursor,
                         has_earlier=has_earlier, plan=plan, plan_pending=plan_pending)

    def read_recent(self, session_id: str, **kwargs) -> ItemsPage:
        return self.read(session_id, **kwargs, defer_plan=True)

    def tool_output(self, session_id: str, item_id: str) -> str | None:
        """Full output of a tool item (pages carry at most 8 KB)."""
        sid, path = self._locate(session_id)
        return self._stores.get(path, sid, None).tool_output(item_id)

    @checked("providers.claude.media")
    def read_media(self, session_id: str, media_ref: str) -> tuple[bytes, str, str] | None:
        """(bytes, mime, name) for the ``mediaRef`` of an attachment, or None."""
        if not re.fullmatch(r"[0-9a-f]{64}", str(media_ref)):
            return None
        with self._lock:
            live = self._live_media.get(media_ref)
        if live is not None:
            return live[0], live[1], "image"
        sid, path = self._locate(session_id)
        index = self._index(path)
        return self._stores.get(path, sid, index.cwd).read_media(media_ref)

    # ------------------------------------------------------------------ options

    def _help_text(self) -> str:
        with self._lock:
            if self._help_cache and time.monotonic() - self._help_cache[0] < 3600:
                return self._help_cache[1]
        done = self._run_cli(["--help"], 15)
        text = done.stdout if done is not None and done.returncode == 0 else ""
        with self._lock:
            self._help_cache = (time.monotonic(), text)
        return text

    def _help_choices(self, flag: str) -> list[str]:
        """Values ``claude --help`` lists for a flag: ``(choices: "a", "b")`` or a plain ``(a, b, c)``."""
        text = self._help_text()
        start = text.find(f"--{flag} ")
        if start < 0:
            return []
        block = re.split(r"\n\s{0,4}-", text[start + len(flag) + 2:], maxsplit=1)[0]
        flat = " ".join(block.split())
        quoted = re.search(r"choices: ((?:\"[^\"]+\",? ?)+)", flat)
        if quoted:
            return re.findall(r'"([^"]+)"', quoted.group(1))
        plain = re.search(r"\(([A-Za-z0-9_-]+(?:, [A-Za-z0-9_-]+)+)\)", flat)
        return [part.strip() for part in plain.group(1).split(",")] if plain else []

    def expire_models(self) -> None:
        with self._lock:
            self._help_cache = None
            if self._models_cache:
                self._models_cache = (float("-inf"), self._models_cache[1])

    def _remember_models(self, models: list) -> bool:
        seen: set[str] = set()
        offered = []
        if not isinstance(models, list) or not models:
            return False
        for entry in models:
            value = entry.get("value") if isinstance(entry, dict) else None
            if not isinstance(value, str) or not value.strip() or value in seen:
                return False
            seen.add(value)
            if not isinstance(entry.get("supportedEffortLevels") or [], list):
                return False
            if model_listed(entry):
                offered.append(entry)
        with self._lock:
            self._models_cache = (time.monotonic(), offered)
        return True

    def _probe_models(self, cwd: str | None) -> list[dict]:
        """Model list straight from the CLI (``initialize`` + ``list_models`` control requests; no model call, no credits)."""
        cli = self._cli()
        with self._model_load:
            with self._lock:
                if self._models_from is not None and self._models_from != cli:
                    self._help_cache = None
                elif self._models_cache and time.monotonic() - self._models_cache[0] < MODELS_TTL_SECONDS:
                    return self._models_cache[1]
            learned = self._remember_models(self._query_models(cwd))
            with self._lock:
                if learned:
                    self._models_from = cli
                return self._models_cache[1] if self._models_cache else []

    def _query_models(self, cwd: str | None) -> list[dict]:
        cli = self._cli()
        if cli is None:
            return []
        # The list needs nothing of the project, and nobody chose to start its hooks and helpers by opening the model picker.
        argv = [*cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--setting-sources", "user"]
        folder = cwd if cwd and os.path.isdir(cwd) else str(Path.home())
        try:
            process = start_process(argv + self.extra_args, folder, child_env(self.extra_env))
        except OSError:
            return []
        results: dict[str, Any] = {}

        def read() -> None:
            from .codex_host import MessageTooLong, whole_lines
            try:
                for raw in whole_lines(process.stdout):
                    try:
                        message = json.loads(raw.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    response = message.get("response") if isinstance(message, dict) else None
                    if isinstance(response, dict) and response.get("request_id") == "neyvia_models":
                        body = response.get("response")
                        if response.get("subtype") == "success" and isinstance(body, dict) and not incomplete_listing(body):
                            results["models"] = body.get("models")
                        return
            except (OSError, ValueError, MessageTooLong):
                return  # the program is stopped below, however this ended

        reader = threading.Thread(target=read, daemon=True, name="claude-models-probe")
        reader.start()
        threading.Thread(target=lambda: [process.stderr.read()], daemon=True).start()  # type: ignore[union-attr]
        try:
            for request_id, subtype in (("neyvia_init", "initialize"), ("neyvia_models", "list_models")):
                line = json.dumps({"type": "control_request", "request_id": request_id, "request": {"subtype": subtype}}) + "\n"
                process.stdin.write(line.encode())  # type: ignore[union-attr]
                process.stdin.flush()  # type: ignore[union-attr]
            reader.join(20)
        except (OSError, ValueError):
            pass
        finally:
            try:
                process.stdin.close()  # type: ignore[union-attr]
            except OSError:
                pass
            kill_process_tree(process)
        return results.get("models") or []

    @staticmethod
    def _model_options(reported: list[dict], settings: dict[str, Any]) -> list[dict[str, Any]]:
        options: list[dict[str, Any]] = []
        for entry in reported:
            efforts = list(entry.get("supportedEffortLevels") or []) if entry.get("supportsEffort") else []
            options.append({"id": entry["value"], "label": str(entry.get("displayName") or entry["value"]),
                            "efforts": efforts, "default": False, "resolvedModel": entry.get("resolvedModel"),
                            "description": collapse(entry.get("description") or "", 200) or None})
        chosen = settings.get("model")
        target = next((option for option in options if option["id"] == (chosen or "default")), None)
        if chosen and target is None:
            target = next((option for option in options if option["resolvedModel"] == chosen), None)
        if target:
            target["default"] = True
        for option in options:
            if not isinstance(option["resolvedModel"], str) or not re.fullmatch(
                    r"[a-zA-Z0-9][a-zA-Z0-9_./:+\[\]-]{0,159}", option["resolvedModel"]):
                option.pop("resolvedModel")
        return options

    def cached_model_options(self) -> list[dict[str, Any]] | None:
        with self._lock:
            hit = self._models_cache
        return self._model_options(hit[1], {}) if hit else None

    def model_options(self) -> list[dict[str, Any]]:
        return self._model_options(self._probe_models(None), self._settings())

    def _skills(self, cwd: str | None) -> list[dict[str, str]]:
        roots = [("user", (self._config_dir or config_dir()) / "skills")]
        if cwd:
            roots.append(("project", Path(cwd) / ".claude" / "skills"))
        found: list[dict[str, str]] = []
        for scope, root in roots:
            try:
                names = sorted(entry.name for entry in os.scandir(root) if entry.is_dir())
            except OSError:
                continue
            for name in names:
                skill = root / name / "SKILL.md"
                if skill.is_file():
                    found.append({"name": name, "scope": scope, "description": self._skill_description(skill)})
        return found

    @staticmethod
    def _skill_description(path: Path) -> str:
        try:
            head = read_plain(path, follow=True).decode("utf-8", "replace")[:4000]
        except OSError:
            return ""
        match = re.search(r"^description:\s*(.+)$", head, re.MULTILINE)
        return collapse(match.group(1).strip("\"' "), 200) if match else ""

    def _cached_listing(self, key: str, loader) -> Any:
        with self._lock:
            hit = self._listing_cache.get(key)
            if hit and time.monotonic() - hit[0] < LISTING_TTL_SECONDS:
                return hit[1]
        value = loader()
        with self._lock:
            self._listing_cache[key] = (time.monotonic(), value)
        return value

    def _mcp_servers(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            done = self._run_cli(["mcp", "list"], 12)
            if done is None or done.returncode != 0:
                return []
            servers = []
            for line in done.stdout.splitlines():
                match = re.match(r"^(?P<name>[^:\s][^:]*?):\s+(?P<target>.+?)\s+-\s+(?P<status>\S.*)$", line.strip())
                if not match:
                    continue
                status = match["status"].lower()
                state = "connected" if "connected" in status and "not" not in status else "needs_auth" if "auth" in status else "failed"
                entry = {"name": match["name"].strip(), "state": state}
                if state == "failed":
                    entry["error"] = collapse(match["status"], 200)
                servers.append(entry)
            return servers

        return self._cached_listing("mcp", load)

    def _plugins(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            done = self._run_cli(["plugin", "list", "--json"], 12)
            if done is None or done.returncode != 0:
                return []
            try:
                value = json.loads(done.stdout)
            except ValueError:
                return []
            plugins = []
            for entry in value if isinstance(value, list) else []:
                if isinstance(entry, dict) and (entry.get("id") or entry.get("name")):
                    name = str(entry.get("id") or entry.get("name"))
                    enabled = entry.get("enabled")
                    plugins.append({"id": name, "label": str(entry.get("name") or name),
                                    "state": entry.get("state") or ("enabled" if enabled is not False else "disabled")})
            return plugins

        return self._cached_listing("plugins", load)

    @checked("providers.claude.options")
    def options(self, session_id: str | None = None) -> dict[str, Any]:
        if session_id and not self._cli():
            return {"readOnly": True, "models": [], "permissionModes": [], "transports": [],
                    "skills": [], "mcpServers": [], "plugins": [],
                    "auth": {"kind": "unknown", "label": "Claude Code is not installed"}}
        cwd = current = None
        if session_id:
            try:
                _, path = self._locate(session_id)
                index = self._index(path)
                cwd, current = index.cwd, index.model
            except ClaudeSessionError:
                pass
        settings = self._settings()
        self._help_text()  # once, before the workers below read it
        with ThreadPoolExecutor(max_workers=4) as pool:
            models = pool.submit(self._probe_models, cwd)
            servers = pool.submit(self._mcp_servers)
            plugins = pool.submit(self._plugins)
            modes = self._help_choices("permission-mode")
            result: dict[str, Any] = {"models": self._model_options(models.result(), settings),
                                      "mcpServers": servers.result(), "plugins": plugins.result()}
        # A saved choice belongs to the chat, even if the provider no longer offers it to new chats.
        result["defaults"] = {"model": current or settings.get("model")}
        with self._lock:
            result["modelsComplete"] = bool(self._models_cache and time.monotonic() - self._models_cache[0] < MODELS_TTL_SECONDS)
        if not result["modelsComplete"]:
            result["errors"] = {"models": "Claude Code did not return a complete model list."}
        default_mode = settings.get("defaultMode") or "manual"
        if default_mode not in modes:  # one mode, under its name in newer and in older versions
            default_mode = {"default": "manual", "manual": "default"}.get(default_mode)
        result["permissionModes"] = [
            {"id": mode, "label": _MODE_LABELS.get(mode, (mode, ""))[0], "description": _MODE_LABELS.get(mode, (mode, ""))[1],
             "default": mode == default_mode}
            for mode in modes
        ]
        result["efforts"] = self._help_choices("effort")
        result["defaultEffort"] = settings.get("effortLevel")
        result["skills"] = self._skills(cwd)
        result["auth"] = self._auth()
        result["transports"] = self._transports(result["auth"])
        return result

    # ------------------------------------------------------------------ how turns run and are billed

    def auth(self, force: bool = False) -> dict[str, Any]:
        return self._auth(force)

    def sign_in(self) -> dict[str, Any]:
        """Start Claude Code's own sign-in (``claude auth login``) on this PC and return its claude.com link.

        The link works from any device: the user signs in on Anthropic's page, which shows a one-time
        code, and pastes it into ``finish_sign_in``; Neyvia hands it to the waiting CLI the way a
        terminal would. Neyvia never sees a password, and keeps neither the code nor any token.
        """
        current = self._auth(True)
        if current.get("kind") == "subscription":
            return {"state": "signed-in", "auth": current}
        cli = self._cli()
        if cli is None:
            raise ClaudeSessionError("cli_unavailable", "Claude Code is not installed on this computer. Set it up in Settings, Connections.")
        url = self._login.start(cli, Path.home(), child_env(self.extra_env))
        with self._lock:
            self._auth_cache = None
        return {"state": "paste", "verificationUrl": url, "auth": current,
                "message": "Open the link on any device and sign in with your Claude account, then paste the code it shows."}

    def finish_sign_in(self, code: Any) -> dict[str, Any]:
        """Give the waiting ``claude auth login`` the code from Anthropic's page."""
        detail = self._login.finish(code)
        with self._lock:
            self._auth_cache = None
            self._models_cache = None
        auth = self._auth(True)
        if auth.get("kind") == "subscription":
            return {"state": "signed-in", "auth": auth}
        raise ClaudeSessionError("sign_in_failed", "Claude Code didn't accept that code" + (f" ({detail})" if detail else "")
                                 + ". Start the sign-in again and copy the whole code.")

    @checked("providers.claude.auth")
    def _auth(self, force: bool = False) -> dict[str, Any]:
        """How the CLI signs in, from ``claude auth status`` (no secrets: it reports the method, never a token)."""
        with self._lock:
            cached = self._auth_cache if not force else None
        if cached and time.monotonic() - cached[0] < AUTH_TTL_SECONDS:
            seen = seen_auth(self.state_root)  # Connections may have signed in or out since
            if not seen or cached[1]["kind"] == "unknown" or (seen["kind"] == "signed-out") == (cached[1]["kind"] == "signed-out"):
                return cached[1]
        done = self._run_cli(["auth", "status"], 15)
        try:
            status = json.loads(done.stdout) if done is not None and done.stdout.strip() else {}
        except ValueError:
            status = {}
        status = status if isinstance(status, dict) else {}
        gateway = self._gateway_host()
        if status.get("apiKeySource") or gateway:
            kind = "gateway" if gateway else "api-key"
            label = f"a custom gateway ({gateway})" if gateway else "an API key"
        elif status.get("loggedIn") and status.get("authMethod") not in (None, "", "none"):
            kind, plan = "subscription", status.get("subscriptionType")
            label = f"your Claude {str(plan).capitalize()} plan" if isinstance(plan, str) and plan else "your Claude account"
        else:
            kind, label = ("signed-out", "no sign-in") if status else ("unknown", "an unknown setup")
        value = {"kind": kind, "label": label}
        with self._lock:
            self._auth_cache = (time.monotonic(), value)
        remember_auth(self.state_root, kind, label, "chat")
        return value

    def _gateway_host(self) -> str | None:
        """Host of a custom ``ANTHROPIC_BASE_URL`` (Claude Code settings or this process), or None."""
        url = None
        try:
            raw = json.loads(((self._config_dir or config_dir()) / "settings.json").read_text(encoding="utf-8"))
            env = raw.get("env") if isinstance(raw, dict) and isinstance(raw.get("env"), dict) else {}
            url = env.get("ANTHROPIC_BASE_URL")
        except (OSError, ValueError):
            pass
        url = url or self.extra_env.get("ANTHROPIC_BASE_URL") or os.environ.get("ANTHROPIC_BASE_URL")
        if not isinstance(url, str) or not url.strip():
            return None
        host = re.sub(r"^[a-z]+://", "", url.strip()).split("/")[0]
        return None if host.endswith("anthropic.com") else host[:80]

    @checked("providers.claude.transports")
    def _transports(self, auth: dict[str, Any]) -> list[dict[str, Any]]:
        usable, why = terminal_available()
        same_bill = auth.get("kind") != "subscription"
        note = (f"Claude Code on this PC is set up with {auth.get('label')}, so both ways are billed there and plan limits don't apply."
                if same_bill and auth.get("kind") not in ("unknown",) else None)
        return [
            {"id": "print", "label": "Agent SDK credit", "default": True, "available": True, "risk": None,
             "description": "Claude Code's print mode (claude -p). Anthropic bills it to your monthly Agent SDK credit, "
                            "separate from your plan's limits. This is the supported way for other apps to run Claude Code.",
             "note": note},
            {"id": "terminal", "label": "Plan limits", "default": False, "available": usable, "reason": why,
             "description": "Claude Code's normal interactive mode, run in a hidden terminal on this PC with your message as its "
                            "prompt. It uses your plan's usual limits instead of the Agent SDK credit.",
             "risk": "Anthropic's terms restrict automated access to Claude, and here a program starts Claude Code for you. "
                     "This could put your Claude account at risk. Use it at your own discretion.",
             "limits": ["Images are saved on the PC and opened by Claude", "Replies arrive step by step, not word by word",
                        "Folder trust is reviewed with Approve or Deny in this chat"],
             "note": note},
        ]

    def _claude_json(self) -> Path:
        if self._config_dir:
            return self._config_dir / ".claude.json"
        custom = os.environ.get("CLAUDE_CONFIG_DIR")
        return Path(custom) / ".claude.json" if custom else Path.home() / ".claude.json"

    def _folder_trusted(self, folder: str) -> bool | None:
        """True when Claude Code's trust prompt was accepted for this folder or a parent; None when unknown.

        Only the per-folder ``hasTrustDialogAccepted`` flags are read; nothing else in the file is kept. A false flag is
        not a refusal: Claude Code writes false for every folder it opens before the prompt is answered (17 Nov: false on
        C:/Users/user made every new chat in a folder under it fail at once, before the in-chat trust question could show).
        """
        try:
            data = json.loads(self._claude_json().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        projects = data.get("projects") if isinstance(data, dict) else None
        if not isinstance(projects, dict):
            return None
        decisions = {os.path.normcase(os.path.normpath(key)): True
                     for key, value in projects.items() if isinstance(value, dict)
                     and value.get("hasTrustDialogAccepted") is True}
        current = Path(folder)
        for candidate in (current, *current.parents):
            decision = decisions.get(os.path.normcase(os.path.normpath(str(candidate))))
            if decision is not None:
                return decision
        return None

    # ------------------------------------------------------------------ turns

    def preflight(self, session_id: str | None) -> None:
        """Raise ``ClaudeSessionError`` when a turn on this session must not start (the broker calls it on send)."""
        if self._cli() is None:
            raise ClaudeSessionError("cli_unavailable", "Claude Code is not installed on this computer, so this chat cannot go on here. Set it up in Settings, Connections.")
        if session_id is None:
            return
        sid = self._session_id(session_id)
        from ..claude_code_host import held
        if held(sid):
            raise ClaudeSessionError("session_held", "You opened this session in a terminal window. Neyvia sends nothing to it until it ends there.")
        with self._lock:
            if sid in self._active_sessions:
                raise ClaudeSessionError("session_busy", "A Neyvia turn is already running in this Claude Code session.")
        owner = self._foreign_owner(sid)
        if owner is not None and (owner.get("status") != "idle" or owner.get("kind") == "background"):
            raise ClaudeSessionError("session_live_elsewhere", self._owner_message(sid, owner), owner=self._owner_dict(owner))

    def _owner_dict(self, row: dict) -> dict[str, Any]:
        return {"kind": row.get("kind"), "owner": "cli" if row.get("kind") == "background" else "app",
                "pid": row.get("pid"), "status": row.get("status"), "name": row.get("name")}

    def _owner_message(self, session_id: str, row: dict) -> str:
        if row.get("kind") == "background":
            return "A background Claude Code session is using this chat. Your message was not sent. Try again after that session ends."
        return "Claude Code is working on this chat. Your message was not sent. Try again when it finishes."

    def own_command(self, message: str, options: TurnOptions, cwd: str | None) -> bool:
        """Whether this message is a command Claude Code runs itself (/review, a skill, /compact). It knows one only when
        nothing stands before it, so the broker then sends the words exactly as typed."""
        found = _TYPED_COMMAND.match(message)
        if not found:
            return False
        roots = [self._config_dir or config_dir(), *([Path(cwd) / ".claude"] if cwd else [])]
        if any((root / "skills" / found[1] / "SKILL.md").is_file()
               or (root / "commands" / (found[1].replace(":", "/") + ".md")).is_file() for root in roots):
            return True
        if os.path.exists("/" + found[1]):
            return False  # "/tmp is full" is about a folder
        # In plan-limits mode a command such as /config opens a screen of Claude Code's own that nobody can close from
        # the chat. Only the person's and the project's own commands and skills are sure to be ordinary turns there.
        return (options.transport or "print") != "terminal" or found[1].lower() == "compact"

    @staticmethod
    def _stays_in_chat(text: str) -> None:
        """Refuse a command that would leave this session, as a turn's own message and as one sent into a turn."""
        first = next(iter(text.split()), "").lower()
        if first in _SESSION_LEAVING:
            raise ClaudeSessionError("unsupported_command", f"{first} would leave this session, so it cannot be sent from here. Use Claude Code for it.")

    @checked("providers.claude.lifecycle")
    def start_turn(self, session_id: str | None, message: str, options: TurnOptions, *, cwd: str | None, run_id: str, emit: Emit) -> str:
        images = [image for image in (options.images or []) if isinstance(image, dict)]
        text = message if isinstance(message, str) else ""
        if not text.strip() and not images:
            raise ClaudeSessionError("empty_message", "Enter a message to send.")
        if len(text) > MAX_MESSAGE_CHARS:
            raise ClaudeSessionError("message_too_long", f"Messages are limited to {MAX_MESSAGE_CHARS:,} characters.")
        self._stays_in_chat(text)
        sid: str | None = None
        start_offset = 0
        folder = cwd
        if options.fork_from and not session_id:
            source, source_path = self._locate(options.fork_from)
            folder = folder or self._index(source_path).cwd
            options = dataclasses.replace(options, fork_from=source)
        if session_id:
            sid, path = self._locate(session_id)
            index = self._index(path)
            folder = folder or index.cwd
            start_offset = index.parsed_end
        if not folder or not os.path.isdir(folder):
            raise ClaudeSessionError("cwd_missing", "The folder for this session does not exist any more." if sid else "Choose an existing folder to start the session in.")
        if self.state_root:
            # Screen control reads this chat's saved mode and folder, never a model-supplied tool argument (cua_policy).
            from ..cua_policy import remember_chat
            remember_chat(self.state_root, session_identity(sid, self._host) if sid else run_id,
                          options.permission_mode, folder, run_id)
        # An untrusted folder is no refusal here: in plan-limits mode Claude Code shows its trust menu and the chat asks
        # Approve or Deny (claude_terminal._offer_folder_trust). Print mode does not ask, so programs that the project
        # itself names stay out until the person allows them (project_programs, below).
        if self.state_root:
            try:  # a folder the owner listed is marked trusted before Claude Code can ask (trusted_folders)
                from ..trusted_folders import cover
                cover(self.state_root, folder, self._claude_json() if self._config_dir else None)
            except Exception:  # noqa: BLE001 - the chat then asks, as it does for any other folder
                logging.getLogger("neyvia.claude").exception("trusted folders could not be applied to %s", folder)
        self.preflight(session_id)
        if (options.transport or "print") == "terminal":
            usable, why = terminal_available()
            if not usable and self.terminal_spawn is None:
                raise ClaudeSessionError("terminal_unavailable", why or "Plan-limits mode isn't available on this PC.")
        with self._lock:
            if run_id in self._runs:
                raise ClaudeSessionError("run_exists", "This run id is already in use.")
            if sid:
                if sid in self._active_sessions:
                    raise ClaudeSessionError("session_busy", "A Neyvia turn is already running in this Claude Code session.")
                self._active_sessions.add(sid)
        try:
            return self._run_turn(session_id, text, options, sid=sid, start_offset=start_offset, folder=folder, run_id=run_id, emit=emit)
        finally:  # also when the preparation fails: the chat is free for its next message
            if sid:
                with self._lock:
                    self._active_sessions.discard(sid)

    def _run_turn(self, session_id: str | None, text: str, options: TurnOptions, *, sid: str | None, start_offset: int,
                  folder: str, run_id: str, emit: Emit) -> str:
        grant: dict[str, Any] = {}

        def on_session(found: str, started: bool) -> None:
            from ..neyvia_cua import bind_chat
            identity = session_identity(found, self._host)
            if grant.get("path") is not None and not grant.get("issued"):
                # This turn's own grant (connected_binding), once the broker knows the chat.
                grant["issued"] = True
                from ..connected_binding import issue_when_ready
                issue_when_ready(self.state_root, run_id, grant["path"])
            bind_chat(run_id, identity)
            bind_chat(found, identity)
            mode = getattr(run, "permission_mode_receipt", None) or options.permission_mode
            if mode:
                emit({"type": "turn.access", "sessionId": identity, "runId": run_id, "mode": cli_permission_mode(mode)})
            if self.state_root:
                from ..cua_policy import remember_chat
                remember_chat(self.state_root, identity, mode, folder, run_id)
            if started:
                with self._lock:
                    self._active_sessions.add(found)
            try:
                path_now = find_session_file(self._projects(), found)
                if path_now is not None:
                    emit({"type": "session.updated", "session": self._summary(self._index(path_now), self.live_status()).public()})
            except (OSError, ValueError):
                pass

        def keep_media(token: str, data: bytes, mime: str) -> None:
            with self._lock:
                self._live_media[token] = (data, mime)
                while len(self._live_media) > 16:
                    self._live_media.pop(next(iter(self._live_media)))

        from ..neyvia_intent_plan import claude_turn_args
        from .. import claude_code_host as mod_host
        from ..claude_code_mods import mod_active
        # With the Neyvia mod loaded, everything that changes per turn (work board, intent note, memory recall) reaches the
        # model as mod context, so the system prompt stays byte-identical across turns and keeps its cache.
        plugin = mod_active()  # the same test run_env applies when the process starts: the plugin and its tools load
        via_mod = bool(self.state_root) and plugin and mod_host.mod_loaded(self.state_root, sid)
        from ..chat_work_team import planner_note
        # Only a top-level chat's substantial request gets the plan policy; small requests and workers get nothing extra.
        from ..chat_sharing import turn_begins  # it also tells of earlier plans: those this turn's model may read
        note_is_ready = turn_begins({"sessionId": session_identity(sid, self._host) if sid else "", "app": self.app}, options.model)
        try:
            planning = planner_note(text, folder, parent=options.parent_session_id) if plugin else ""
        finally:
            note_is_ready()
        # "ask the Reviewer to..." goes to that colleague (nightshift_colleagues), when the person wrote it and no other agent.
        if plugin and not options.parent_session_id and options.author == "person":
            from ..nightshift_colleagues import chat_note
            planning = "\n\n".join(part for part in (planning, chat_note(text, folder)) if part)
        if via_mod:
            from ..neyvia_intent_plan import CLAUDE_TASK_TOOLS, needs_checklist, turn_note
            turn_args = [*self.extra_args, "--allowedTools", CLAUDE_TASK_TOOLS]
            notes = [turn_note(
                "TaskCreate (one task per ask), then TaskUpdate as each one moves. They may be deferred: load them with "
                "ToolSearch query \"select:TaskCreate,TaskUpdate\". On older Claude Code use TodoWrite")] if needs_checklist(text) else []
            if notes or planning:
                mod_host.note_turn(run_id, "\n\n".join([*notes, *([planning] if planning else [])]))
        else:
            # Several asks in one message: tell this turn to publish its intent checklist (TodoWrite) first.
            turn_args = [*self.extra_args, *claude_turn_args(text, neyvia_tools=plugin)]
            from .work_board import turn_note as work_note
            awareness = "\n\n".join(part for part in (work_note(self.state_root, folder, session_id, app=self.app, model=options.model), planning) if part)
            if awareness:
                if "--append-system-prompt" in turn_args:
                    index = turn_args.index("--append-system-prompt") + 1
                    turn_args[index] += "\n\n" + awareness
                else:
                    turn_args += ["--append-system-prompt", awareness]
        from ..system_prompt_favourites import agent_addition, agent_addition_file
        chosen = agent_addition(self.state_root, runtime="claude-code")
        try:  # plan 41: the person's standing learned rules, as instructions rather than advisory memory (NEYVIA_LEARNING=0 off)
            from ..learned_rules import instructions
            chosen = "\n\n".join(part for part in (chosen, instructions(self.state_root, scope=folder)) if part) if self.state_root else chosen
        except Exception:  # noqa: BLE001 - a turn must start even when the learned rules can't be read
            pass
        try:  # wave 42 (idea 55): the preview feel the person chose for this project, on every turn, not only point-and-ask
            from ..project_preview import feel_prompt
            chosen = "\n\n".join(part for part in (chosen, feel_prompt(self.state_root, folder)) if part)
        except Exception:  # noqa: BLE001 - a turn must start even when the feel can't be read
            pass
        from ..project_programs import claude as without_programs
        own_text = without_programs(self.state_root, folder, session_identity(sid, self._host) if sid else "")
        if own_text is not None:
            turn_args += ["--setting-sources", "user"]
            if own_text and self.state_root:
                chosen = "\n\n".join(part for part in (chosen, own_text) if part)
            elif own_text:
                turn_args += ["--append-system-prompt", own_text]
        if chosen:
            # The owner's chosen Chat prompt (the prompt picker), added on top of Claude Code's own. It is the same text
            # every turn, so the mod path's byte-identical system prompt keeps its cache.
            turn_args += ["--append-system-prompt-file", str(agent_addition_file(self.state_root, chosen))]
        if plugin:
            # Claude Code asks before every MCP tool --allowedTools does not name; Neyvia would show a card per call.
            from ..claude_code_mods import allowed_tools
            from ..neyvia_intent_plan import CLAUDE_TASK_TOOLS
            index = next(i for i in range(len(turn_args) - 1)
                         if turn_args[i] == "--allowedTools" and turn_args[i + 1] == CLAUDE_TASK_TOOLS) + 1
            # A look-only turn gets only Neyvia's read tools, whatever its mode (dontAsk would otherwise allow them all).
            mode = "plan" if options.tool_scope else cli_permission_mode(options.permission_mode or "")
            turn_args[index] += "," + ",".join(allowed_tools(mode))
        if (options.tool_scope or {}).get("preserveModel"):
            # Pre-approve questions on both transports, including a chat without the add-on.
            for flag in range(len(turn_args) - 1):
                if turn_args[flag] == "--allowedTools":
                    turn_args[flag + 1] += ",AskUserQuestion"
                    break
            else:
                turn_args += ["--allowedTools", "AskUserQuestion"]
        if options.tool_scope:
            # A look-only delegated turn (tool_scope.py): edit, shell, web and sub-agent tools are switched off; the broker
            # answers whatever still asks.
            from .tool_scope import PROFILES
            turn_args += ["--disallowedTools", ",".join(PROFILES["claude-code"]["disallowedTools"])]
        deny = own_state_rules(options.permission_mode or self._settings().get("defaultMode"), folder, self.state_root)
        run: ClaudeRun | ClaudeTerminalRun
        # Its shell's children know this chat: an agent CLI it starts itself reports in linked under it (neyvia_helpers).
        from ..neyvia_helpers import lineage_env
        turn_env = {**self.extra_env, **lineage_env(run_id)}
        if self.state_root:
            # The chat's Neyvia tool server inherits this environment and sends the turn's credential from this file.
            from ..connected_binding import binding_file
            grant["path"] = binding_file(self.state_root, session_identity(sid, self._host) if sid else None, run_id)
            turn_env["NEYVIA_AGENT_BINDING_FILE"] = str(grant["path"])
        if (options.transport or "print") == "terminal":
            run = ClaudeTerminalRun(
                cli=self._cli(), run_id=run_id, session_id=sid, message=text, options=options, cwd=folder, emit=emit,
                projects=self._projects(), store_for=self._stores.get, context_for=lambda path: self._context(self._index(path)),
                extra_args=turn_args, extra_env=turn_env, idle_timeout=self.idle_timeout,
                pending_timeout=self.pending_timeout, spawn=self.terminal_spawn, on_session=on_session,
                on_context=self._remember_context, deny=deny,
            )
        else:
            run = ClaudeRun(
                cli=self._cli(), run_id=run_id, session_id=sid, message=text, options=options, cwd=folder, emit=emit,
                start_offset=start_offset, extra_args=turn_args, extra_env=turn_env, idle_timeout=self.idle_timeout,
                pending_timeout=self.pending_timeout, interrupt_grace=self.interrupt_grace, context_probe=self.context_probe,
                windows=self._windows, on_session=on_session, keep_media=keep_media,
                state_root=self.state_root,
                on_context=self._remember_context, deny=deny,
            )
        asks = cli_permission_mode(options.permission_mode or self._settings().get("defaultMode") or "manual") in ("manual", "acceptEdits")
        if asks and not sid and not options.tool_scope:
            from ..project_programs import claude_says
            run.first_words = claude_says(folder, "--setting-sources" not in turn_args)
        with self._lock:
            self._runs[run_id] = run
        if turn_stopped():
            run.interrupt()  # the Stop came during the preparation above, when there was no run to tell
        try:
            return run.run()
        finally:
            final = getattr(run, "_final", None)
            if isinstance(final, tuple) and len(final) == 3 and final[1] == _ERROR_TEXT["authentication_failed"][1]:
                # The CLI itself refused the turn for its sign-in: the freshest signed-out observation there is.
                with self._lock:
                    self._auth_cache = (time.monotonic(), {"kind": "signed-out", "label": "a rejected sign-in"})
                remember_auth(self.state_root, "signed-out", "a rejected sign-in", "turn")
            mod_host.forget_run(run_id)
            with self._lock:
                self._runs.pop(run_id, None)
                self._active_sessions.discard(run.session_id or "")

    def interrupt(self, run_id: str) -> None:
        with self._lock:
            run = self._runs.get(run_id)
        if run is not None:
            run.interrupt()

    def narrow_access(self, run_id: str, mode: str) -> bool:
        with self._lock:
            run = self._runs.get(run_id)
        narrow = getattr(run, "narrow_access", None)  # a turn in Claude Code's own terminal has no such request
        return bool(narrow(mode)) if callable(narrow) else False

    def turn_alive(self, run_id: str) -> bool:
        """True while this turn's Claude Code process runs. The broker asks before it stops a quiet turn; how long a
        running one may stay quiet is this adapter's own limit (ALIVE_IDLE_SECONDS, BACKGROUND_WAIT_SECONDS)."""
        with self._lock:
            run = self._runs.get(run_id)
        process = getattr(run, "process", None)
        return process is not None and process.poll() is None

    def steer_ready(self, run_id: str) -> bool:
        with self._lock:
            run = self._runs.get(run_id)
        return run is not None and run.steer_ready()

    def steer(self, run_id: str, message: str, images: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
        """Add a message to a running Neyvia turn (print or plan-limits mode)."""
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            raise ClaudeSessionError("run_not_active", "This run is not active any more. Send your message as a new one.")
        self._stays_in_chat(message if isinstance(message, str) else "")
        return run.steer(message, images)

    def answer(self, run_id: str, request_id: str, response: dict[str, Any]) -> None:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            raise ClaudeSessionError("run_not_active", "This run is not active any more. Refresh the session to see its current state.")
        run.answer(request_id, response)


def create_adapter(state_root=None, backend=None):
    """Honor the existing explicit Claude connection profile at the host launch boundary."""
    from ..harness_registry import harness_gateway_environment, resolve_harness_profile
    root = Path(state_root or backend.root) if state_root or backend is not None else None
    environment = backend._provider_env() if backend is not None else {}
    # Credentials are read through the host's protected connection store and
    # scoped to this adapter's child, never copied into the service environment.
    extra = harness_gateway_environment(root, 'claude-code', source_env=environment) if root is not None else {}
    profile = resolve_harness_profile(root, "claude-code") if root is not None else None
    if profile and profile.get("compatibilityMode") in {"anthropic-gateway", "enterprise-gateway", "cliproxy"}:
        # Custom models can lack Claude tool-search semantics. Keep the mod
        # progressive rather than filling their context with every tool schema.
        extra["NEYVIA_MCP_COMPACT"] = "1"
    return ClaudeAdapter(state_root=root, extra_env=extra)
