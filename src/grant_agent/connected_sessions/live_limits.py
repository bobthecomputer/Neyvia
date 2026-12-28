"""Read quotas through the installed CLIs. No credential files or raw terminal receipts.

Claude's /usage runs in an owned hidden ConPTY; Codex uses its stdio API.
OpenCode's session statistics are explicitly not subscription quotas.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from .. import time_zones, tool_discovery
from .plan_limits import _now, _percent, codex_windows
from ..reading_freshness import WINDOWS, limit_rows, reading

APPS = ("claude-code", "codex", "opencode")
REFRESH_SECONDS, STALE_SECONDS = WINDOWS["limits"]
# Each reading starts that app's own CLI for seconds at a time. Nobody looking: one every half hour is enough, and the
# next look asks for a new one. An app whose reading keeps failing is asked half as often each time, up to an hour.
QUIET_SECONDS = 1800
RETRY_MAX_SECONDS = 3600


class LimitsUnavailable(RuntimeError):
    pass


class NoPlanWindows(LimitsUnavailable):
    """The app answered, and it has no plan windows to report, so no later reading will bring one. ``forget``: the
    sign-in itself has no plan (an API key), so windows saved from an earlier sign-in no longer say anything."""

    def __init__(self, message, *, forget=False):
        super().__init__(message)
        self.forget = forget


class NotInstalled(LimitsUnavailable):
    """The app is not on this computer, so there is nothing to read until it is installed."""


class SignedOut(LimitsUnavailable):
    """The app answered that nobody is signed in to it, so no later reading helps until somebody is."""


class NotAsked(LimitsUnavailable):
    """The app was not asked, so what is known of its sign-in still holds."""


def _reset(text, now):
    """Claude renders civil time with an explicit IANA timezone, not a UTC guess. None: no whole reset line on this
    screen."""
    match = re.search(r"Resets\s+(?:(\w{3})\s+(\d{1,2}),?\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*\(([^)]+)\)", text, re.I)
    if not match:
        return None
    month, day, hour, minute, meridian, zone = match.groups()
    try:
        try:
            local = now.astimezone(time_zones.zone(zone))
        except ZoneInfoNotFoundError:  # no list of time zones anywhere on this computer; Claude prints this computer's zone
            local = now.astimezone().replace(tzinfo=None)
        hour = int(hour) % 12 + (12 if meridian.lower() == "pm" else 0)
        when = local.replace(hour=hour, minute=int(minute or 0), second=0, microsecond=0)
        if month:
            number = datetime.strptime(month, "%b").month
            when = when.replace(month=number, day=int(day))
            if when < local - timedelta(days=1):
                when = when.replace(year=when.year + 1)
        elif when <= local:
            when += timedelta(days=1)
        return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except ValueError:
        return None


def parse_claude_usage(text, now=None):
    now = now or datetime.now(timezone.utc)
    # Match the aggregate weekly bucket specifically; never use Fable/Opus/Sonnet.
    headers = (("five_hour", "5-hour", r"Current\s+session"),
               ("seven_day", "Weekly", r"Current\s+week\s*\(all\s*models\)"))
    rows = []
    for key, label, header in headers:
        matches = list(re.finditer(header + r"(.*?)(?=Current\s+(?:session|week)|What's\s+contributing|Usage\s+credits|Esc\s+to\s+cancel|$)", text, re.I | re.S))
        for match in reversed(matches):
            section = match.group(1)
            percent = re.search(r"(?<!\d)(\d+(?:\.\d+)?)\s*%\s*used", section)
            if not percent:
                continue
            reset = _reset(section, now)
            if reset is None:
                continue  # Partial repaint is not a complete reading.
            rows.append({"app": "claude-code", "window": key, "label": label,
                         "usedPercent": _percent(float(percent.group(1)), fraction=False),
                         "resetsAt": reset or None, "at": _now(), "source": "claude-usage", "status": None})
            break
    return rows


def read_claude(root, *, timeout=35):
    from .claude_terminal import screen_text, spawn_terminal, terminal_available, _kill_tree
    from .claude_trust import trust_menu
    from ..connected_claude_chats import _cli_path
    cli = _cli_path()  # the program itself: a launcher cannot take the empty arguments below
    if not cli:
        raise LimitsUnavailable("Claude Code CLI is not installed")
    if not terminal_available()[0]:
        raise LimitsUnavailable("On this system plan use can be read only through the Neyvia add-on for Claude Code")
    folder = Path(root) / ".agent_control" / "limits-terminal"
    folder.mkdir(parents=True, exist_ok=True)
    # Host SDK routing/session markers can send /usage to a host proxy rather
    # than the CLI account. Strip by name only; never inspect their values.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("CLAUDE_", "CLAUDECODE", "ANTHROPIC_"))}
    env.update({"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})
    term = spawn_terminal([str(cli), "/usage", "--safe-mode", "--tools", "", "--setting-sources", "",
                           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}'], str(folder), env)
    chunks, lock = [], threading.Lock()
    stopped = threading.Event()
    def read():
        try:
            while not stopped.is_set() and term.isalive():
                chunk = term.read(16384)
                with lock:
                    chunks.append(chunk)
                    while sum(map(len, chunks)) > 128 * 1024:
                        chunks.pop(0)
        except (OSError, EOFError):
            pass
    reader = threading.Thread(target=read, name="claude-limits-terminal", daemon=True)
    reader.start()
    retried = False
    rows = []
    shown = None
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            time.sleep(.2)
            with lock:
                printed = "".join(chunks)
            if printed == shown:
                continue  # the screen is drawn again only when the CLI printed something
            shown = printed
            text = screen_text(printed)
            menu = trust_menu(text)
            if menu:
                # CLI trust is stored in its global configuration. This reader
                # never changes it; a new state root needs the owner's own CLI UI.
                raise LimitsUnavailable("Claude Code needs folder trust; open Claude in this state's .agent_control/limits-terminal once")
            rows = parse_claude_usage(text)
            if len(rows) == 2:
                return rows
            if "Failed to load usage data" in text and not retried:
                term.write("r")
                retried = True
        # A provider may expose just one complete window. Keep that real
        # reading; the absent window remains unknown, never zero or invented.
        if rows:
            return rows
        raise LimitsUnavailable("Claude /usage did not report a complete quota window; retry or check Claude Code sign-in")
    finally:
        stopped.set()
        _kill_tree(getattr(term, "pid", None))
        try:
            term.terminate(force=True)
        except (OSError, EOFError):
            pass
        reader.join(1)


def _codex_without_plan(conn):
    """True when Codex says its sign-in is not a ChatGPT plan: an API key, or a provider that needs no OpenAI account.
    SignedOut when it says that it needs an account and has none."""
    from .codex_rpc import CodexError
    try:
        reply = conn.request("account/read", {"refreshToken": False}, timeout=15)
    except CodexError:
        return False
    reply = reply if isinstance(reply, dict) else {}
    account = reply.get("account")
    if isinstance(account, dict):
        return account.get("type") not in (None, "chatgpt")
    if "account" in reply and reply.get("requiresOpenaiAuth") is True:
        raise SignedOut("Codex is not signed in on this computer")
    return reply.get("requiresOpenaiAuth") is False


NO_CODEX_PLAN = "Codex is signed in without a ChatGPT plan, so it has no plan limits to report"


def read_codex(root):
    from .codex_rpc import AppServerConnection, CodexError, RpcError, resolve_command
    # Reuse the production RPC transport and its bounded owned-process cleanup.
    conn = AppServerConnection(resolve_command, on_notification=lambda *_: None,
                               on_server_request=lambda *_: None, initialize_timeout=15)
    try:
        try:
            result = conn.request("account/rateLimits/read", {}, timeout=15)
        except RpcError:
            # Codex refuses this question when it is signed in with an API key.
            if _codex_without_plan(conn):
                raise NoPlanWindows(NO_CODEX_PLAN, forget=True) from None
            raise
        except CodexError as exc:
            if exc.code == "codex_unavailable":
                raise NotInstalled("Codex CLI is not installed") from None
            if exc.code == "local_only":
                raise NotAsked("Local-only is on, so Codex was not asked") from None
            raise
        limits = result.get("rateLimits") or {}
        reported = codex_windows(limits, _now())
        rows = [row for row in reported if row["usedPercent"] is not None and row["resetsAt"]]
        for row in rows:
            row["source"] = "codex-cli"
            if limits.get("ordinaryUsageAllowed") is False:
                row["status"] = "rejected"
        if not rows:
            if _codex_without_plan(conn):
                raise NoPlanWindows(NO_CODEX_PLAN, forget=True)
            if not reported and limits.get("ordinaryUsageAllowed") is not False and not limits.get("rateLimitReachedType"):
                raise NoPlanWindows("Codex answered, but this account has no plan windows")
            raise LimitsUnavailable("Codex CLI did not report subscription windows")
        return rows
    finally:
        conn.close()


def read_claude_preferring_mod(root, *, timeout=35):
    """Both Claude windows from the Neyvia mod when it reported them lately (free, exact); else ask /usage in a hidden terminal."""
    from .plan_limits import fresh_mod_rows
    rows = fresh_mod_rows(root, REFRESH_SECONDS + 60)
    if {row["window"] for row in rows} >= {"five_hour", "seven_day"}:
        return rows
    return read_claude(root, timeout=timeout)


def read_opencode(root):
    if not tool_discovery.which("opencode.exe", "opencode.cmd", "opencode"):
        raise LimitsUnavailable("OpenCode CLI is not installed")
    raise NoPlanWindows("Installed OpenCode CLI exposes session stats, not subscription quota windows")


def _not_here(root):
    raise LimitsUnavailable("This copy of Neyvia does not read plan limits")


FIXTURE_FILE = "limits-fixture.json"


def scratch_fixture(root, now):
    """A labelled stand-in for plan windows on a scratch service, so a limit and its reset can be shown without
    spending real quota: <state>/.neyvia/limits-fixture.json {"scratch": true, "label": ..., "rows": [{app, window,
    usedPercent, resetsAt, afterReset: {usedPercent, resetsAt}}]}. Every row it replaces carries source "fixture" and
    its label, everywhere it is shown. A file without scratch: true or a label is ignored. Delete the file to stop.

    The file alone never counts: the operator must also start the service with SCRATCH_LIMITS_FIXTURE naming exactly
    this file, and the state root must carry the scratch launcher's marker (.neyvia/scratch.pid). A file placed in an
    ordinary or live state root therefore cannot change budget admission."""
    path = Path(root) / ".neyvia" / FIXTURE_FILE
    enabled = os.environ.get("SCRATCH_LIMITS_FIXTURE") or ""
    try:
        if (not enabled or not Path(enabled).is_absolute() or Path(enabled).resolve() != path.resolve()
                or not (Path(root) / ".neyvia" / "scratch.pid").is_file()):
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("scratch") is not True or not str(data.get("label") or "").strip():
        return {}
    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    rows = {}
    for row in data.get("rows") or []:
        if not isinstance(row, dict) or row.get("app") not in APPS or row.get("window") not in {"five_hour", "seven_day"}:
            continue
        used, resets = row.get("usedPercent"), row.get("resetsAt")
        after = row.get("afterReset") if isinstance(row.get("afterReset"), dict) else None
        try:
            if after and resets and datetime.fromisoformat(str(resets).replace("Z", "+00:00")) <= now:
                used, resets = after.get("usedPercent"), after.get("resetsAt")  # the window reset: the fixture's next reading
        except ValueError:
            continue
        rows[(row["app"], row["window"])] = {"app": row["app"], "window": row["window"], "label": row.get("label") or row["window"],
                                             "usedPercent": used, "resetsAt": resets, "at": stamp, "source": "fixture",
                                             "status": None, "fixture": str(data["label"])[:120] + " (" + str(path) + ")",
                                             "availability": "ready"}
    return rows


def _clean_row(row):
    """Only the public limit contract can be saved or relayed."""
    return {key: row.get(key) for key in ("app", "window", "label", "usedPercent", "resetsAt", "at", "source", "status")}


class LiveLimits:
    def __init__(self, root, *, interval=REFRESH_SECONDS, readers=None):
        self.root = Path(root).resolve()
        self.path = self.root / ".neyvia" / "live-limits.json"
        self.interval = interval
        # A preview of an update and a scratch service start with NEYVIA_PLAN_LIMITS=0: they open no CLI on the owner's account.
        self.readers = readers or (dict.fromkeys(APPS, _not_here) if os.environ.get("NEYVIA_PLAN_LIMITS") == "0" else
                                   {"claude-code": read_claude_preferring_mod, "codex": read_codex, "opencode": read_opencode})
        self.lock = threading.RLock()
        self.gate = threading.Lock()
        self.closed, self.requested, self.completed = threading.Event(), threading.Event(), threading.Event()
        self.rows, self.providers, self.listeners = {}, {}, []
        self.tried = {}  # app -> (monotonic time of its last reading, failures in a row)
        self.looked = time.monotonic()  # the last time anybody asked for a reading
        self.refreshing = False
        self.persistence_error = None
        self.thread = None
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            for row in saved.get("limits", []):
                if isinstance(row, dict) and row.get("app") in APPS and row.get("window") and row.get("at"):
                    self.rows[(row["app"], row["window"])] = _clean_row(row)
            for provider in saved.get("providers", []):
                if isinstance(provider, dict) and provider.get("app") in APPS:
                    self.providers[provider["app"]] = {key: provider.get(key) for key in ("app", "status", "checkedAt", "error", "noPlan")}
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    def start(self):
        with self.lock:
            if self.thread is None and not self.closed.is_set():
                self.thread = threading.Thread(target=self._loop, name="live-plan-limits", daemon=True)
                self.requested.set()
                self.thread.start()
        return self

    def _loop(self):
        while not self.closed.is_set():
            self.requested.wait(self.interval)
            if self.closed.is_set():
                break
            self.requested.clear()
            self.collect(self._due())

    def _due(self):
        with self.lock:
            now = time.monotonic()
            quiet = now - self.looked > 2 * self.interval
            due = []
            for app in APPS:
                at, failures = self.tried.get(app, (None, 0))
                wait = min(RETRY_MAX_SECONDS, self.interval * 2 ** min(failures, 10))
                if at is None or now - at >= (max(wait, QUIET_SECONDS) if quiet else wait) - 1:
                    due.append(app)
            return due

    def refresh(self, *, wait=False):
        with self.lock:
            self.looked = time.monotonic()
            self.tried.clear()  # somebody asked: every app is read now, also one that was resting after failures
            if not self.refreshing and not self.requested.is_set():
                self.completed.clear()
                self.requested.set()
        self.start()
        if wait:
            self.completed.wait(55)
        return self.snapshot()

    def collect(self, apps=APPS):
        """Read these apps' windows, then tell the listeners (Night Shift uses the round as its heartbeat, so an empty
        round still calls them)."""
        if not self.gate.acquire(blocking=False):
            return
        try:
            with self.lock:
                self.refreshing = bool(apps)
                self.completed.clear()
            def read_one(app):
                rows, error, status, no_plan, forget, signed_out, missing = [], None, "ready", False, False, False, False
                try:
                    rows = self.readers[app](self.root)
                    if not rows:
                        raise LimitsUnavailable("CLI reported no quota windows")
                except LimitsUnavailable as exc:
                    error, status = str(exc), "unavailable"
                    no_plan, forget = isinstance(exc, NoPlanWindows), getattr(exc, "forget", False)
                    signed_out, missing = isinstance(exc, SignedOut), isinstance(exc, NotInstalled)
                    if isinstance(exc, NotAsked):
                        no_plan, signed_out = (bool(self.providers.get(app, {}).get(key)) for key in ("noPlan", "signedOut"))
                except Exception as exc:
                    # Never relay a raw exception (may contain CLI/account data).
                    error, status = "CLI limit refresh failed; retry in the CLI", "error"
                    # No answer (a slow moment) changes nothing about a sign-in without a plan; a refusal ("rpc_error") does.
                    no_plan = getattr(exc, "code", None) != "rpc_error" and bool(self.providers.get(app, {}).get("noPlan"))
                with self.lock:
                    if rows or forget:
                        self.rows = {key: value for key, value in self.rows.items() if key[0] != app}
                        self.rows.update({(app, row["window"]): _clean_row(row) for row in rows})
                    self.providers[app] = {"app": app, "status": status, "checkedAt": _now(), "error": error, "noPlan": no_plan,
                                           **({"signedOut": True} if signed_out else {}), **({"notInstalled": True} if missing else {})}
                    answered = status == "ready" or (no_plan and status == "unavailable")  # "no plan" is an answer, not a failure
                    self.tried[app] = (time.monotonic(), 0 if answered else self.tried.get(app, (0, 0))[1] + 1)
            workers = [threading.Thread(target=read_one, args=(app,), daemon=True) for app in apps]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()  # Production readers have their own strict deadlines.
            with self.lock:
                try:
                    if apps:
                        self._save()
                        self.persistence_error = None
                except OSError:
                    self.persistence_error = "Last-known limits could not be saved"
                self.refreshing = False
                listeners = list(self.listeners)
            for listener in listeners:
                try:
                    listener()
                except Exception:
                    pass
        finally:
            self.refreshing = False
            self.completed.set()
            self.gate.release()

    def adopt(self, rows):
        """Windows the Neyvia mod just read from Claude Code: shown at once, no hidden /usage terminal needed."""
        with self.lock:
            for row in rows:
                if row.get("app") == "claude-code" and row.get("window"):
                    self.rows[("claude-code", row["window"])] = _clean_row(row)
            self.providers["claude-code"] = {"app": "claude-code", "status": "ready", "checkedAt": _now(), "error": None}
            self.tried["claude-code"] = (time.monotonic(), 0)
            try:
                self._save()
            except OSError:
                pass
            listeners = list(self.listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                pass

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as handle:
                pending = Path(handle.name)
                json.dump({"limits": list(self.rows.values()), "providers": list(self.providers.values())}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            pending.replace(self.path)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)

    def snapshot(self):
        with self.lock:
            quiet, self.looked = time.monotonic() - self.looked > 2 * self.interval, time.monotonic()
            if quiet and self.thread is not None:
                self.requested.set()  # the rounds were far apart; bring the readings up to date for whoever came back
            current = datetime.now(timezone.utc)
            rows = []
            fixture = scratch_fixture(self.root, current)
            for row in self.rows.values():
                if (row["app"], row["window"]) in fixture:
                    continue
                provider = self.providers.get(row["app"], {})
                rows.extend(limit_rows([{**row, "availability": provider.get("status", "unavailable"),
                                          "error": provider.get("error")}], now=current.timestamp()))
            rows.extend(limit_rows(list(fixture.values()), now=current.timestamp()))
            busy = self.refreshing or self.requested.is_set()
            providers = [{"app": app, "status": "unavailable", "checkedAt": None, "error": None,
                          **self.providers.get(app, {}), "refreshing": busy} for app in APPS]
            providers = [{**p, **reading(p.get("checkedAt"), "limits", unavailable=p["status"] != "ready")} for p in providers]
            return {"limits": rows, "providers": providers, "refreshing": busy, "refreshSeconds": self.interval,
                    "persistenceError": self.persistence_error}

    def close(self):
        self.closed.set()
        self.requested.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(2)


_services, _lock = {}, threading.Lock()


def service_for(root):
    key = str(Path(root).resolve())
    with _lock:
        if key not in _services or _services[key].closed.is_set():
            _services[key] = LiveLimits(root).start()
            atexit.register(_services[key].close)
        return _services[key]


def existing_service(root):
    with _lock:
        return _services.get(str(Path(root).resolve())) if root is not None else None
