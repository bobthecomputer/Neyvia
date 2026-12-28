"""Dictation: speech to prompt text with the local Phonon-2 engine, shared with the dictation service.

The engine (phonon2_engine.py in the dictation repo) is a small localhost process with its own Python
(the dictation venv has torch + CUDA). Neyvia starts it on demand, hidden; it stays warm while used and exits after 20 idle minutes. The PC
service owns streaming sessions and proxies audio for browsers, phones and the desktop bridge.

English prompts use Phonon-2; French/mixed utterances use the configured local multilingual
recognizer. Both paths pass through the same prompt cleanup/command policy.

The Neyvia app accepts prose only. Standalone tool clients can request "note", "math" or
"auto" (prose with formulas). In math/auto the final words pass through grant_agent.spoken_math.convert and the
answer keeps the raw words beside the LaTeX; spoken "math mode" / "text mode" / "normal mode" switch mid-dictation.
In "math" only, the engine's final decode is told mode=math (plan 46 T3 math-aware decoding; it hurts prose).
"""
from __future__ import annotations

import base64
import contextlib
import errno
import functools
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .local_caller import open_local
from .durability import atomic_write_json, atomic_write_text
from .state_recovery import read_quietly, read_saved
from .ui_command_bus import state_root
from . import neyvia_dictation_providers as providers
from .neyvia_prompt_dictation import BUILTIN_NAMES, agreed_prefix, frontier_text, process_prompt, revision_span

TEXT = {"type": "string"}
ENGINE_PORT = 48113
IDLE_EXIT_MINUTES = 20.0
QWEN_URL = "http://127.0.0.1:48114"
RATE = 16000
MAX_AUDIO_BYTES = 20 * 60 * RATE * 2  # 20 minutes of 16-bit mono: one live dictation, or one decode
MAX_RECORDING_BYTES = 3 * MAX_AUDIO_BYTES  # a whole recording sent afterwards is written out in parts, up to an hour
START_GRACE_S = 300.0  # observed cold imports + CUDA warm-up can exceed three minutes
START_RENEW_AFTER_S = 300.0  # an exhausted start budget renews on the next start request after this
NO_ENGINE = ("There is no speech engine on this PC yet. You can use an OpenAI API key instead (add it in Settings, "
             "Connections, then choose OpenAI in Settings, Speech), or your computer's own dictation.")

DEFINITIONS = [
    ("dictation.status", "Is the local speech engine (Phonon-2) ready? Returns state (off, starting, ready, error, "
                         "missing, disabled, browser), device (cuda/cpu), the engine URL and whether Qwen is reachable. "
                         "start=true starts an off engine; retry=true explicitly renews an exhausted start budget (not for polling).",
     {"start": {"type": "boolean"}, "retry": {"type": "boolean"}}, []),
    ("dictation.transcribe", "Turn an audio file (wav/flac/ogg, any rate) into text with the local engine. "
                             "Automatic English/French/mixed routing, prompt cleanup and spoken edit commands.",
     {"path": TEXT, "engine": {"type": "string", "enum": ["auto", "phonon2", "qwen"]}, "history": {"type": "array", "items": TEXT, "maxItems": 20}}, ["path"]),
    ("dictation.process", "Clean a final prompt utterance and parse spoken edits; returns editor actions, never sends. Live final=false text stays provisional.",
     {"text": TEXT, "history": {"type": "array", "items": TEXT, "maxItems": 20}, "final": {"type": "boolean"}}, ["text"]),
    ("dictation.names", "Read or extend prompt sound-alike aliases. Built-in aliases cannot be removed.",
     {"action": {"type": "string", "enum": ["list", "add", "remove"]}, "to": TEXT, "from": {"type": ["string", "array"], "items": TEXT}}, []),
    ("dictation.receipt", "Read what a file transcription heard: the audio file, its sha256 and size, the engine and the text. "
                          "Without id: the newest. Kept for the last 20 transcriptions in this workspace.",
     {"id": TEXT}, []),
    ("dictation.math", "Turn spoken math or physics words into LaTeX, the same converter as dictation's Math mode: "
                       "'the integral from zero to one of x squared d x' -> \\int_{0}^{1} x^{2}\\,dx. mode=math: the whole text is "
                       "one formula; mode=auto: prose with formulas, which come back as $...$. Returns ok, latex, text (the words), "
                       "segments [{kind math|text, words, latex}], confidence, unparsed (words it could not place, kept in the text), "
                       "asidesDropped (talk it left out, such as 'can you hear me'), hold and holdReason (check the answer first), "
                       "notes and inline (ready to paste). Pure: never records, sends or edits anything.",
     {"text": TEXT, "mode": {"type": "string", "enum": ["math", "auto"]}, "display": {"type": "boolean"}}, ["text"]),
]
MODES = ("note", "math", "auto")
RECORDING_TOO_LONG = "That recording is longer than an hour, the most Neyvia can write out at once."
DICTATION_TOO_LONG = "One dictation can last 20 minutes."
TRANSCRIPT_RECEIPTS = 20
COMMANDS = frozenset({"dictation_status_command", "dictation_transcribe_command", "dictation_settings_command",
                      "dictation_stream_command", "dictation_process_command", "dictation_names_command", "dictation_redecode_command"})

_start_lock = threading.RLock()
_engine_processes = {}  # owned children, keyed by state root and engine URL
_engine_launches = {}
_engine_loading_since = {}
_engine_start_errors = {}

# Run by a short-lived Python: start the engine hidden, print its pid, exit (the engine leaves the service's tree).
_DETACH = ("import json,subprocess,sys\ns=json.loads(sys.stdin.read())\nlog=open(s['log'],'ab')\n"
           "p=subprocess.Popen(s['command'],cwd=s['cwd'],stdin=subprocess.DEVNULL,stdout=log,stderr=log,env=s['env'],"
           "creationflags=s['flags'],close_fds=True)\nprint(p.pid)")


class _Detached:
    """The engine started outside the service's process tree, tracked by pid (Popen's poll/kill/wait)."""

    def __init__(self, pid: int, log: Path, log_start: int = 0):
        self.pid, self.log, self.returncode = pid, log, None
        self.log_start = log_start
        import psutil
        try:
            self.created_at = psutil.Process(pid).create_time()
        except psutil.NoSuchProcess:
            self.created_at = None

    def _process(self):
        import psutil
        from .process_tree import is_zombie
        try:
            process = psutil.Process(self.pid)
            return process if (self.created_at is not None and process.create_time() == self.created_at
                               and process.is_running() and not is_zombie(process)) else None
        except psutil.NoSuchProcess:
            return None

    def poll(self):
        if self.returncode is None and self._process() is None:
            try:
                with self.log.open("rb") as handle:
                    handle.seek(max(self.log_start, self.log.stat().st_size - 200))
                    tail = handle.read()
            except OSError:
                tail = b""
            self.returncode = 0 if b"idle, exiting" in tail else 1  # otherwise it crashed; the engine log says why
        return self.returncode

    def kill(self):
        process = self._process()
        if process is not None:
            process.kill()

    def wait(self, timeout=None):
        process = self._process()
        if process is not None:
            import psutil
            try:
                process.wait(timeout)
            except psutil.TimeoutExpired:
                raise subprocess.TimeoutExpired(str(self.pid), timeout) from None
        self.returncode = 0 if self.returncode is None else self.returncode
        return self.returncode
_qwen_seen = {}  # per configured URL; no probes of unrelated services
_sessions = {}
_sessions_lock = threading.Lock()
_policy_lock = threading.RLock()
_active_audio = {}


def _audio_operation(operation):
    @functools.wraps(operation)
    def guarded(root, *args, **kwargs):
        from .local_network_policy import transition
        key = str(state_root(Path(root)).resolve())
        with transition(False):
            _active_audio[key] = _active_audio.get(key, 0) + 1
        try:
            from .resource_admission import dictation_priority
            with dictation_priority(operation.__name__):
                return operation(root, *args, **kwargs)
        finally:
            with transition(False):
                _active_audio[key] -= 1
    return guarded


def _audio_busy(root):
    key = str(state_root(Path(root)).resolve())
    with _sessions_lock:
        return bool(_active_audio.get(key)) or any(k[0] == key and not session["finished"]
                                                 for k, session in _sessions.items())


def _abandon(session) -> None:
    """End a dictation whose page went away: its connection or Codex process with it. Waits for a step still being
    answered, and closing Codex can take seconds, so never call it with _sessions_lock held."""
    with session["lock"]:
        if not session["finished"]:
            session["finished"] = session["cancelled"] = True
        session["pcm"].clear()
        cloud, session["cloud"] = session.get("cloud"), None
    if cloud is not None:
        cloud.cancel()


def _expire_session(key, session) -> None:
    with _sessions_lock:
        if _sessions.get(key) is not session:
            return
        remaining = 180 - (time.monotonic() - session["touched"])
        if remaining <= 0:
            _sessions.pop(key, None)
    if remaining <= 0:
        _abandon(session)
        return
    timer = threading.Timer(remaining + .1, _expire_session, args=(key, session))
    timer.daemon = True
    timer.start()


def _policy_path(root, name: str) -> Path:
    return state_root(Path(root)) / ".neyvia" / ("dictation-" + name + ".json")


NAMES_DAMAGED = ("The names you taught dictation could not be read, so that list starts empty. The damaged file is kept. "
                 "Teach it your names again.")


def _read_policy(root, name: str, default):
    if name == "names":  # the person's own words; the other two are only what was heard lately
        return read_saved(_policy_path(root, name), root, NAMES_DAMAGED, whole=lambda value: all(isinstance(row, list) for row in value.values())) or default
    try:
        value = json.loads(_policy_path(root, name).read_text(encoding="utf-8"))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_policy(root, name: str, value) -> None:
    atomic_write_text(_policy_path(root, name), json.dumps(value, ensure_ascii=False))


def language_history(root) -> list[str]:
    rows = _read_policy(root, "history", [])
    return [row["language"] for row in rows[-20:] if isinstance(row, dict) and row.get("language") in {"en", "fr", "mixed"}]


def _remember_language(root, language: str) -> None:
    """A hint for the next dictation. Words already heard are never held back because it couldn't be saved."""
    if language not in {"en", "fr", "mixed"}:
        return
    try:
        with _policy_lock:
            rows = _read_policy(root, "history", [])
            rows.append({"language": language, "at": time.time()})
            _write_policy(root, "history", rows[-20:])
    except OSError:
        pass


def names(root, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Name dictionary changes need a JSON object")
    action = payload.get("action") or "list"
    if action not in {"list", "add", "remove"}:
        raise ValueError("Unknown name dictionary action")
    with _policy_lock:
        from .proofs_dictation import before, after
        capture = before("dictation.names", payload, root)
        try:
            custom = _read_policy(root, "names", {})
        except OSError:  # cannot be read right now: dictation goes on with the built-in names, and nothing is saved over yours
            if action != "list":
                raise
            custom = {}
        if action != "list":
            canonical = str(payload.get("to") or "").strip()
            canonical = next((name for name in BUILTIN_NAMES if name.casefold() == canonical.casefold()), canonical)
            aliases = payload.get("from") or []
            aliases = [aliases] if isinstance(aliases, str) else aliases
            if not canonical or len(canonical) > 100 or not isinstance(aliases, list) or not aliases or len(aliases) > 30 or any(not isinstance(a, str) or not a.strip() or len(a) > 100 for a in aliases):
                raise ValueError("Supply a name and one or more short spoken aliases")
            aliases = [a.casefold().strip() for a in aliases]
            builtins = {a.casefold() for a in BUILTIN_NAMES.get(canonical, [])}
            if action == "remove" and any(a in builtins for a in aliases):
                raise ValueError("Built-in names can be extended, not removed")
            if action == "add":
                claimed = {a: name for source in (BUILTIN_NAMES, custom) for name, rows in source.items() for a in rows}
                if any(a in claimed and claimed[a] != canonical for a in aliases):
                    raise ValueError("That alias already belongs to another name")
                custom[canonical] = sorted(set(custom.get(canonical, [])) | set(aliases))
            elif canonical in custom:
                custom[canonical] = [a for a in custom[canonical] if a not in aliases]
                if not custom[canonical]:
                    custom.pop(canonical)
            _write_policy(root, "names", custom)
        result = {"names": [{"to": name, "from": sorted(set(BUILTIN_NAMES.get(name, [])) | set(custom.get(name, []))),
                            "builtin": name in BUILTIN_NAMES} for name in sorted(set(BUILTIN_NAMES) | set(custom))]}
        after("dictation.names", payload, result, root, capture)
        return result


def _audio_digest(path: Path) -> dict:
    import hashlib
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return {"sha256": digest.hexdigest(), "bytes": size}


def _record_transcript(root, source: Path, audio: dict, requested: str, result: dict) -> dict:
    """Durable receipt of one file transcription, so a check can read back what was heard from which bytes."""
    import uuid
    receipt = {"id": "tr-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6], "at": time.time(),
               "path": str(source.resolve()), "audioSha256": audio["sha256"], "audioBytes": audio["bytes"],
               "requestedEngine": requested, "engine": str(result.get("engine") or requested),
               "language": result.get("language"), "text": str(result.get("text") or "")}
    with _policy_lock:
        rows = _read_policy(root, "transcripts", [])
        rows.append(receipt)
        _write_policy(root, "transcripts", rows[-TRANSCRIPT_RECEIPTS:])
    return receipt


def transcript_receipt(root, receipt_id: str = "") -> dict:
    rows = [row for row in _read_policy(root, "transcripts", []) if isinstance(row, dict)]
    if receipt_id:
        rows = [row for row in rows if row.get("id") == receipt_id]
    if not rows:
        raise ValueError("No file transcription with that receipt in this workspace" if receipt_id else "Nothing has been transcribed from a file in this workspace yet")
    return {"ok": True, **rows[-1]}


def _name_map(root) -> dict:
    return {alias: row["to"] for row in names(root, {})["names"] for alias in row["from"]}


def _qwen_url(settings: dict) -> str:
    return _local_url(os.environ.get("NEYVIA_DICTATION_QWEN_URL", "").strip().rstrip("/") or str(settings.get("qwenUrl") or QWEN_URL).rstrip("/"))


def _local_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Prompt dictation engines must run locally on this PC")
    if os.environ.get('NEYVIA_PROOF_CREDENTIAL_GUARD') == '1':
        ports = json.loads(os.environ.get('NEYVIA_PROOF_ALLOWED_PORTS', '[]'))
        if parsed.port not in ports:
            raise ValueError('Isolated proof refuses a speech engine outside its explicit ports')
    return url


def _qwen_health(settings: dict) -> dict:
    url = _qwen_url(settings)
    checked, reachable = _qwen_seen.get(url, (0, {}))
    if time.time() - checked > 30:
        reachable = _get(url + "/health", timeout=0.4) or {}
        _qwen_seen[url] = (time.time(), reachable)
    return reachable


def _qwen_up(settings: dict) -> bool:
    health = _qwen_health(settings)
    return bool(health) and health.get("ok", True) is not False and health.get("state", "ready") == "ready"


def process(root, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Dictation processing needs a JSON object")
    mode = None if payload.get("mode") is None else dictation_mode(payload.get("mode"))  # None: plain words, no switches
    from .proofs_dictation import before, after
    capture = before("dictation.process", payload, root)
    final = payload.get("final", True) is not False
    answer = process_prompt(payload.get("text", ""), capture["history"], final, capture["aliases"])
    if final:
        _remember_language(root, answer["language"])
    warning = ""
    if answer["route"] == "qwen" and payload.get("engine") not in {"browser", "openai", "codex"} and not _qwen_up(read_settings(root)):
        warning = "That sounded French. The French engine isn't running, so check the text."
    result = {**answer, "final": final, "stable": answer["text"] if final else "", "provisional": "" if final else answer["text"],
              "revision": None, "engine": payload.get("engine") or "phonon2", "redecode": None, "route_note": warning, "timings": {}}
    after("dictation.process", payload, result, root, capture)
    if final and mode and (mode != "note" or _SWITCH.search(result["text"])):
        result = apply_math(result, mode, root)  # after the prompt-policy check, which is about the words as heard
    return result


# ---------------------------------------------------------------- settings and discovery

def _settings_path(root) -> Path:
    return state_root(Path(root)) / ".neyvia" / "dictation.json"


SETTINGS_DAMAGED = "The dictation settings could not be read, so they are back to the defaults. Check them in Settings."


def read_settings(root, *, change: bool = False) -> dict:
    """``change``: they are saved again after this, so a file that cannot be read right now raises."""
    saved = (read_saved if change else read_quietly)(_settings_path(root), state_root(Path(root)), SETTINGS_DAMAGED) or {}
    from .addon_runtime import active, venv_python
    installed = active("dictation")
    if installed:
        target = Path(installed["target"])
        defaults = {"engineDir": str(target / "engine"), "python": str(venv_python(target)),
                    "port": 48123, "device": "cpu", "provider": "local"}
        if saved.get("engineSource") != "external":
            # Installing the add-on replaces legacy checkout discovery. An explicitly
            # selected external engine remains available as a separate choice.
            saved.update({key: defaults[key] for key in ("engineDir", "python", "port")})
        for key in ("device", "provider"):
            saved.setdefault(key, defaults[key])
    return saved


def write_settings(root, patch: dict) -> dict:
    allowed = {"engineDir", "engineSource", "python", "port", "qwenFallback", "qwenUrl", "enabled", "names", "device", "provider", "openaiModel", "openaiUrl", "partialEveryS", "startupGraceSeconds", "idleExitMinutes", "cpuThreads"}
    current = read_settings(root, change=True)
    if {"engineDir", "python"}.intersection(patch or {}) and "engineSource" not in (patch or {}):
        current["engineSource"] = "external"
    current.update({key: value for key, value in (patch or {}).items() if key in allowed})
    if not 1 <= float(current.get("startupGraceSeconds", START_GRACE_S)) <= 3600:
        raise ValueError("Dictation startup grace must be between 1 and 3600 seconds")
    if type(current.get("cpuThreads", 4)) is not int or not 1 <= current.get("cpuThreads", 4) <= 16:
        raise ValueError("Dictation CPU threads must be between 1 and 16")
    if not 0 <= float(current.get("idleExitMinutes", IDLE_EXIT_MINUTES)) <= 1440:
        raise ValueError("Dictation idle exit must be between 0 and 1440 minutes (0 keeps it warm)")
    if str(current.get("provider") or "local") not in {"local", "openai", "codex", "browser"}:
        raise ValueError("Unknown dictation provider")
    _qwen_url(current)
    _engine_url(current)
    path = _settings_path(root)
    atomic_write_text(path, json.dumps(current, indent=1))
    return current


def _engine_url(settings: dict) -> str:
    override = os.environ.get("NEYVIA_DICTATION_ENGINE_URL", "").strip().rstrip("/")
    return _local_url(override or f"http://127.0.0.1:{int(settings.get('port') or ENGINE_PORT)}")


def _engine_dir(settings: dict) -> Path | None:
    candidates = [settings.get("engineDir"), os.environ.get("NEYVIA_DICTATION_ENGINE_DIR"),
                  str(Path.home() / "Projects" / "dictation-phonon2")]
    for candidate in candidates:
        if candidate and (Path(candidate) / "phonon2_engine.py").is_file():
            return Path(candidate)
    return None


def _engine_python(settings: dict, engine_dir: Path | None) -> Path | None:
    """The dictation venv's Python (torch + CUDA). Neyvia's own Python has no CUDA torch."""
    if settings.get("python") and Path(settings["python"]).is_file():
        return Path(settings["python"])
    if engine_dir is None:
        return None
    names = ["Scripts/python.exe", "bin/python"]
    for venv in [engine_dir / ".venv", *sorted(engine_dir.parent.glob("dictation-workbench*/.venv"))]:
        for name in names:
            if (venv / name).is_file():
                return venv / name
    return None


# ---------------------------------------------------------------- engine process

OTHER_ACCOUNT = ("Another account on this computer is using the place where the speech engine listens (port {port}), so nothing "
                 "you say is sent there. Stop the speech engine in that account, or restart the computer, then try again.")
_OWNER_KNOWN_S = 2.0
_port_owners = {}  # port -> (known until, held by another account)


def _held_by_another_account(url: str) -> bool:
    """Every account on this computer shares 127.0.0.1. An engine of this account is used however it was started; only
    a program known to belong to another person's account is refused."""
    port = urlsplit(url).port
    if not port:
        return False
    seen, asked = _port_owners.get(port), time.monotonic()
    if seen is None or asked > seen[0]:
        from .local_caller import OTHER, listener_account
        held, now = listener_account(port) == OTHER, time.monotonic()
        # Windows can take a second to say who runs an engine started as administrator: ask less often then, or every
        # other piece of sound would wait for it.
        seen = _port_owners[port] = (now + min(30.0, _OWNER_KNOWN_S + 20 * (now - asked)), held)
    return seen[1]


def _get(url: str, timeout: float = 0.8) -> dict | None:
    if _held_by_another_account(url):
        return None
    try:
        with open_local(url, timeout=timeout) as response:
            answer = json.loads(response.read())
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return answer if isinstance(answer, dict) else None  # another program on this port is not an engine


def _post(url: str, body: bytes, content_type: str = "application/octet-stream", timeout: float = 60.0) -> dict:
    if _held_by_another_account(url):
        raise DictationError(OTHER_ACCOUNT.format(port=urlsplit(url).port), code="engine_foreign")
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": content_type})
    try:
        with open_local(request, timeout=timeout) as response:
            answer = json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            answer = json.loads(error.read())
        except (OSError, ValueError, http.client.HTTPException):
            answer = {}
        reason = answer.get("error") if isinstance(answer, dict) else ""
        raise DictationError(reason or f"The speech engine answered {error.code}",
                             code="engine_busy" if error.code == 503 else "engine_error") from error
    except TimeoutError as error:  # it took the audio and is still working: not "off", and never asked twice
        raise DictationError("The speech engine is taking too long with this recording.", code="engine_slow") from error
    except (OSError, http.client.HTTPException) as error:
        raise DictationError("The speech engine isn't running.", code="engine_off") from error
    except ValueError as error:
        raise DictationError("The speech engine's answer couldn't be read.", code="engine_error") from error
    if not isinstance(answer, dict):
        raise DictationError("The speech engine's answer couldn't be read.", code="engine_error")
    return answer


def _decode_limit(audio_bytes: int, least: float = 120.0) -> float:
    """Seconds one decode may take: a slow processor gets at least as long as the recording lasts."""
    return max(least, audio_bytes / (2 * RATE))


class DictationError(RuntimeError):
    def __init__(self, message: str, code: str = "engine_error"):
        super().__init__(message)
        self.code = code


def _stamp_path(root) -> Path:
    return state_root(Path(root)) / ".neyvia" / "dictation-engine.start"


@contextlib.contextmanager
def _engine_lock(root):
    """One process at a time decides about the engine. In a folder nothing can be written to there is no shared note to
    protect, and words already spoken don't wait for one."""
    from .agent_prompt_library import _cross_process_lock
    shared = _cross_process_lock(_stamp_path(root))
    with _start_lock:
        try:
            shared.__enter__()
        except OSError as error:
            if error.errno not in {errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOSPC}:
                raise TimeoutError("the speech engine is just being started or stopped") from error  # Windows gives up after 10 s
            shared = None
        try:
            yield
        finally:
            if shared is not None:
                shared.__exit__(None, None, None)


def _save_engine_owner(root, key):
    process = _engine_processes.get(key)
    record = {"url": key[1], "pid": process.pid if process else None,
              "createdAt": getattr(process, "created_at", None), "logStart": getattr(process, "log_start", 0),
              "launches": _engine_launches.get(key, 0), "error": _engine_start_errors.get(key, "")}
    try:
        atomic_write_json(_stamp_path(root).with_suffix(".owner.json"), record)
    except OSError:
        pass  # a full disk costs this note about the engine, never the words it is about to write


def _restore_engine_owner(root, key):
    """A detached loader outlives a service or bridge call; retain its identity and retry budget."""
    try:
        record = json.loads(_stamp_path(root).with_suffix(".owner.json").read_text(encoding="utf-8"))
        if record.get("url") != key[1]:
            return
        if record.get("stopped"):
            _engine_processes.pop(key, None)
            _engine_launches[key] = 0
            _engine_start_errors.pop(key, None)
            return
        _engine_launches[key] = max(0, min(2, int(record.get("launches", 0))))
        if record.get("error"):
            _engine_start_errors[key] = str(record["error"])
        else:
            _engine_start_errors.pop(key, None)
        if record.get("pid") and record.get("createdAt"):
            known = _engine_processes.get(key)
            if known is not None and known.pid == int(record["pid"]) and getattr(known, "created_at", None) == float(record["createdAt"]):
                return
            process = _Detached(int(record["pid"]), _stamp_path(root).with_name("dictation-engine.log"), int(record.get("logStart", 0)))
            process.created_at = float(record["createdAt"])  # never adopt a reused PID
            _engine_processes[key] = process
            if process.poll() is None:
                threading.Thread(target=_watch_engine, args=(root, read_settings(root), process),
                                 name="dictation-engine-watch", daemon=True).start()
    except (OSError, ValueError, TypeError):
        pass


def _starting(root, settings):
    """An owned loader is alive, not necessarily ready. Its deadline is checked by status."""
    process = _engine_processes.get((str(state_root(Path(root))), _engine_url(settings)))
    if process is not None:
        return process.poll() is None
    observed = _engine_loading_since.get((str(state_root(Path(root))), _engine_url(settings)))
    if observed and time.time() - observed < float(settings.get("startupGraceSeconds", START_GRACE_S)):
        return True
    started_at = _read_stamp(root)
    return bool(started_at and time.time() - started_at < float(settings.get("startupGraceSeconds", START_GRACE_S)))


def _local_engine_state(root, settings, health, engine_dir, python, start):
    """Bound each load and allow one recovery, never an endless poll/relaunch loop."""
    key = (str(state_root(Path(root))), _engine_url(settings))
    grace = float(settings.get("startupGraceSeconds", START_GRACE_S))
    details = {key: value for key, value in (health or {}).items() if key != "ok"}
    with _engine_lock(root):
        if settings.get("enabled", True) is False:
            return {"state": "disabled", "error": "Dictation is turned off in voice settings."}
        if _held_by_another_account(key[1]):  # starting ours would fail too: the place is taken
            return {"state": "error" if engine_dir and python else "missing", "error": OTHER_ACCOUNT.format(port=urlsplit(key[1]).port)}
        _restore_engine_owner(root, key)
        process = _engine_processes.get(key)
        alive = process is not None and process.poll() is None
        state = str((health or {}).get("state") or "off")
        if health and state == "ready" and health.get("ok", True) is not False:
            changed = _engine_launches.get(key) != 1 or key in _engine_start_errors
            _engine_launches[key] = 1  # next outage gets exactly one automatic restart
            _engine_loading_since.pop(key, None)
            _engine_start_errors.pop(key, None)
            if process is not None:
                _stamp_path(root).unlink(missing_ok=True)
            if changed:
                _save_engine_owner(root, key)
            return {**details, "state": "ready", "error": ""}
        loading = state in {"starting", "loading", "warming"} or (not health and _starting(root, settings))
        if loading:
            began = time.time() - max(0, float(health.get("uptime_s") or 0)) if health else (_read_stamp(root) or time.time())
            since = _engine_loading_since.setdefault(key, began)
            if time.time() - since < grace:
                return {**details, "state": "starting", "startupGraceSeconds": grace,
                        "error": "", "pid": process.pid if alive else (health or {}).get("pid")}
        failed = bool(health) or loading or (process is not None and process.poll() not in (None, 0)) or key in _engine_start_errors
        error = ((health or {}).get("error") or _engine_start_errors.get(key) or
                 ("The speech model did not become ready before its startup deadline." if loading else
                  "The speech engine stopped. Inspect .neyvia/dictation-engine.log.")) if failed else ""
        if not engine_dir or not python:
            return {"state": "missing", "error": NO_ENGINE}
        # A clean idle exit begins a new cold start, not a failed recovery.
        if process is not None and process.poll() == 0 and not health and key not in _engine_start_errors:
            _engine_launches[key] = 0
        launches = _engine_launches.get(key, 1 if failed else 0)
        if (start or (failed and process is not None)) and launches < 2 and settings.get("provider") != "browser" and providers.choose(root, settings)[0] == "local":
            # Only stop our own failed loader. Never kill an engine merely discovered on a port.
            if alive:
                from .local_network_policy import stop_child
                if not stop_child(process):
                    return {"state": "error", "error": error or "The speech engine could not restart."}
            elif health:
                return {"state": "error", "error": error}
            _engine_launches[key] = launches + 1
            _stamp_path(root).unlink(missing_ok=True)
            try:
                _engine_loading_since.pop(key, None)
                _spawn(root, engine_dir, python, settings)
                _engine_loading_since[key] = time.time()
                _engine_start_errors.pop(key, None)
                return {"state": "starting", "error": "", "startupGraceSeconds": grace}
            except Exception as failure:
                _engine_start_errors[key] = str(failure)
                _stamp_path(root).unlink(missing_ok=True)
                _save_engine_owner(root, key)
                return {"state": "error", "error": str(failure)}
        if failed and launches >= 2 and alive:
            from .local_network_policy import stop_child
            if stop_child(process):
                _engine_start_errors[key] = error
                _stamp_path(root).unlink(missing_ok=True)
                _save_engine_owner(root, key)
        return {"state": "error" if failed else "off", "error": error, "startupGraceSeconds": grace}


def status(root, start: bool = False, probe: bool = False, retry: bool = False) -> dict:
    settings = read_settings(root)
    if start and not retry:
        # An exhausted start budget renews itself on the next start request once the failure is old, so one bad
        # moment (a release switch mid-launch) does not leave the voice button failed until someone clicks it.
        try:
            owner = _stamp_path(root).with_suffix(".owner.json")
            if (json.loads(owner.read_text(encoding="utf-8")).get("error")
                    and time.time() - owner.stat().st_mtime > START_RENEW_AFTER_S):
                retry = True
        except (OSError, ValueError, AttributeError):
            pass
    if retry:
        key = (str(state_root(Path(root))), _engine_url(settings))
        with _engine_lock(root):
            _restore_engine_owner(root, key)
            process = _engine_processes.get(key)
            if process is None or process.poll() is not None:
                _engine_launches[key] = 0
                _engine_start_errors.pop(key, None)
                _engine_loading_since.pop(key, None)
                _save_engine_owner(root, key)
        providers.note_success(str(settings.get("provider") or "local"))  # "Try again" asks the chosen provider again too
    if probe:
        providers.codex_probe(force=True)
    url = _engine_url(settings)
    health = _get(url + "/v1/health")
    engine_dir = _engine_dir(settings)
    python = _engine_python(settings, engine_dir)
    result = {"engine": "phonon2", "url": url, "enabled": settings.get("enabled", True) is not False,
              "engineDir": str(engine_dir) if engine_dir else None, "python": str(python) if python else None,
              "qwenFallback": settings.get("qwenFallback", True) is not False}
    result.update(_local_engine_state(root, settings, health, engine_dir, python, start))
    result.update(loadMs=(health or {}).get("load_ms"), served=(health or {}).get("served"))
    result["qwen"] = bool(result["qwenFallback"] and _qwen_up(settings))
    result["languages"] = ["en", "fr", "mixed"] if result["qwen"] else ["en"]
    result["partialStability"] = "committed-pieces"
    result["engines"] = {"phonon2": result.get("state"), "qwen": result["qwen"]}
    result["qwenPcm"] = bool(_qwen_health(settings).get("pcm16")) if result["qwen"] else False
    result["recentLanguage"] = (language_history(root) or [None])[-1]
    # A voice chat also reads the replies aloud; where this computer cannot, its start says so.
    from .voice_reply import for_status
    result["spokenReplies"] = for_status()
    # Voice in the desktop and browser always inserts prose, including on upgraded profiles.
    result["providers"] = providers.describe(root, settings, str(result.get("state") or ""))
    active, note = providers.choose(root, settings, str(result.get("state") or ""))
    result.update(provider=active, providerWanted=str(settings.get("provider") or "local"), providerNote=note, localState=result.get("state"))
    if not result["enabled"]:
        result.update(state="disabled", error="Dictation is turned off in voice settings.")
    elif result["providerWanted"] == "browser":
        result.update(state="browser", error="")  # only the browser can establish speech readiness
    elif note and result.get("state") == "missing":
        result["error"] = note  # the chosen provider's own reason: nothing on this PC can take over
    elif active != "local":
        result["state"] = "ready"  # the cloud provider streams; the local engine isn't needed (and isn't started)
        result["error"] = ""
        result["partialStability"] = "completed-segments"
    return result


def _read_stamp(root) -> float:
    try:
        return float(_stamp_path(root).read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return 0.0


WATCH_READY_SECONDS = 30  # a loaded engine is looked at this rarely; its crash wakes the watch at once


def _watch_engine(root, settings, process):
    """Observe owned starts/crashes without a page polling; a clean idle exit stays asleep."""
    import psutil
    key = (str(state_root(Path(root))), _engine_url(settings))
    observed = {"state": "starting"}
    while True:
        if observed["state"] == "ready":
            try:
                psutil.Process(process.pid).wait(WATCH_READY_SECONDS)
            except (psutil.TimeoutExpired, psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        time.sleep(3)
        if _engine_processes.get(key) is not process:
            return
        current = read_settings(root)
        if _engine_url(current) != key[1] or current.get("enabled", True) is False:
            return
        observed = _local_engine_state(root, current, _get(key[1] + "/v1/health"),
                                       _engine_dir(current), _engine_python(current, _engine_dir(current)), False)
        if observed["state"] not in {"ready", "starting"}:
            return


def _spawn(root, engine_dir: Path, python: Path, settings: dict):
    if os.environ.get('NEYVIA_PROOF_CREDENTIAL_GUARD') == '1' and not engine_dir.resolve().is_relative_to(Path(root).resolve()):
        raise DictationError('Isolated proof refuses a speech engine outside its disposable root', code='engine_scope')
    with _start_lock:
        if _get(_engine_url(settings) + "/v1/health"):
            return
        if _starting(root, settings):
            return
        stamp = _stamp_path(root)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(time.time()), encoding="utf-8")
        log = open(stamp.with_name("dictation-engine.log"), "ab")  # noqa: SIM115 - handed to the child
        log_start = log.tell()
        flags = 0
        if sys.platform == "win32":
            # DETACHED_PROCESS makes Windows ignore CREATE_NO_WINDOW. A venv
            # redirector can then start its Python child in a visible brokered
            # pseudo-console. Retain the hidden console and pipe transport.
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        env.pop("PYTHONPATH", None)  # Neyvia's path must not leak into the dictation venv
        # Words appear as they are spoken: refresh the live preview about every 0.4 s (the engine's own default is 0.7 s).
        env.setdefault("PHONON2_PARTIAL_EVERY_S", str(max(0.2, min(1.5, float(settings.get("partialEveryS") or 0.4)))))
        # CUDA still does CPU preprocessing/model setup. Do not let those
        # imports and BLAS kernels monopolize all cores while the UI waits.
        threads = str(max(1, min(16, int(settings.get("cpuThreads", 4)))))
        env["OMP_NUM_THREADS"] = threads
        env["MKL_NUM_THREADS"] = threads
        env.setdefault("TOKENIZERS_PARALLELISM", "false")
        # Free the GPU when nobody dictates for a while; the weight cache brings it back in about 2 s.
        idle_minutes = float(settings.get("idleExitMinutes", IDLE_EXIT_MINUTES))
        from .local_network_policy import register_idle_child, stop_child
        command = [str(python), str(engine_dir / "phonon2_engine.py"), "--port", str(int(settings.get("port") or ENGINE_PORT)),
                   "--device", str(settings.get("device") or "cpu"), "--idle-exit-minutes", str(idle_minutes)]
        if sys.platform == "win32":
            # Start it through a parent that exits at once: a release switch ends the service with taskkill /T,
            # which followed the engine too and cost a 2-3 minute reload (torch and transformers imports)
            # after every switch. Outside the service's tree the loaded engine is reused by the next service.
            log.close()
            spec = json.dumps({"command": command, "cwd": str(engine_dir), "log": str(stamp.with_name("dictation-engine.log")),
                               "env": env, "flags": flags})
            # A launcher ended from outside (a service switch ends the old tree) leaves no output; one more try
            # then says the exit code instead of an empty reason (21 Nov: "could not be started: " after an Apply).
            for attempt in range(2):
                launcher = subprocess.run([sys.executable, "-I", "-c", _DETACH], input=spec, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                          timeout=30, creationflags=flags)
                if not launcher.returncode and launcher.stdout.strip().isdigit():
                    break
                time.sleep(1)
            else:
                reason = (launcher.stderr or launcher.stdout).strip()[-300:] or f"its launcher ended with code {launcher.returncode} and no message"
                raise DictationError("The speech engine could not be started: " + reason, code="engine_start")
            process = _Detached(int(launcher.stdout.strip()), stamp.with_name("dictation-engine.log"), log_start)
        else:
            process = subprocess.Popen(command, cwd=str(engine_dir), stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env,
                                       creationflags=flags, close_fds=True)
            log.close()
            import psutil
            try:
                process.created_at = psutil.Process(process.pid).create_time()  # so the next service knows it is ours
            except psutil.Error:
                process.created_at = None
        _engine_processes[(str(state_root(Path(root))), _engine_url(settings))] = process
        _save_engine_owner(root, (str(state_root(Path(root))), _engine_url(settings)))
        def stop_owned():
            if _audio_busy(root):
                return False
            if _engine_url(read_settings(root)) == _engine_url(settings):
                # A privacy-policy stop is intentional too: do not let the crash
                # watcher immediately resurrect the child it just stopped.
                return stop(root)["ok"]
            stopped = stop_child(process)
            if stopped:
                _stamp_path(root).unlink(missing_ok=True)
            return stopped
        register_idle_child(process, kind="Dictation engine", busy=lambda: _audio_busy(root), stop=stop_owned)
        threading.Thread(target=_watch_engine, args=(root, settings, process), name="dictation-engine-watch", daemon=True).start()
        return process


def stop(root) -> dict:
    url = _engine_url(read_settings(root))
    key = (str(state_root(Path(root))), url)
    # An explicit stop must not be undone by the crash watcher or a later bridge call.
    with _engine_lock(root):
        _restore_engine_owner(root, key)
        owned = _engine_processes.pop(key, None)
        _engine_launches.pop(key, None)
        _engine_loading_since.pop(key, None)
        _engine_start_errors.pop(key, None)
        try:
            atomic_write_json(_stamp_path(root).with_suffix(".owner.json"), {"url": url, "stopped": True})
        except OSError:
            pass  # it is still stopped below, a full disk or not
    try:
        _post(url + "/v1/shutdown", b"", timeout=3)
    except DictationError:
        pass
    if owned is not None:
        from .local_network_policy import stop_child
        if not stop_child(owned):
            return {"ok": False, "error": "The owned speech engine could not be stopped."}
    try:
        _stamp_path(root).unlink()
    except OSError:
        pass
    return {"ok": True}


# ---------------------------------------------------------------- audio

def _wait_local_ready(root, settings):
    """File calls and cloud fallback share the same bounded start as the Speak button."""
    deadline = time.monotonic() + 2 * float(settings.get("startupGraceSeconds", START_GRACE_S)) + 5
    local = {**settings, "provider": "local"}
    while True:
        current = _local_engine_state(root, local, _get(_engine_url(local) + "/v1/health"),
                                      _engine_dir(local), _engine_python(local, _engine_dir(local)), True)
        if current["state"] == "ready":
            return
        if current["state"] not in {"starting", "off"} or time.monotonic() >= deadline:
            raise DictationError(current.get("error") or "The speech model could not become ready.", "engine_start")
        time.sleep(0.5)


def _no_local_engine(settings) -> bool:
    """Nothing on this PC can write speech: no engine is installed and none of this account answers at its address."""
    if _held_by_another_account(_engine_url(settings)):
        return True
    engine_dir = _engine_dir(settings)
    return not (engine_dir and _engine_python(settings, engine_dir)) and not _get(_engine_url(settings) + "/v1/health")


def _transcribe_local(root, body, content_type="application/octet-stream", timeout=120, query=""):
    settings = read_settings(root)
    for attempt in range(2):
        _wait_local_ready(root, settings)
        try:
            return _post(_engine_url(settings) + "/v1/transcribe" + query, body, content_type, timeout)
        except DictationError as error:
            if attempt or error.code not in {"engine_off", "engine_busy"}:
                raise


@_audio_operation
def stream(root, sid: str, op: str, seq: int, body: bytes, history=None, mode=None) -> dict:
    from .proofs_dictation import validate_stream
    validate_stream(op, sid, seq, body)
    wanted = None if mode is None else dictation_mode(mode)
    history = language_history(root) if history is None else history
    process_prompt("", history)  # validate before allocating session state
    settings = read_settings(root)
    key = (str(state_root(Path(root)).resolve()), sid)
    with _sessions_lock:
        now = time.monotonic()
        for expired in [k for k, s in _sessions.items() if now - s["touched"] > 180]:
            threading.Thread(target=_abandon, args=(_sessions.pop(expired),), name="dictation-abandon", daemon=True).start()
        if key not in _sessions:
            if sum(not s["finished"] for s in _sessions.values()) >= 16:
                raise ValueError("Too many open dictations")
            if len(_sessions) >= 32:
                oldest = min((k for k, s in _sessions.items() if s["finished"]), key=lambda k: _sessions[k]["touched"])
                _sessions.pop(oldest)["pcm"].clear()
            _sessions[key] = {"pcm": bytearray(), "seq": -1, "touched": now, "lock": threading.Lock(),
                              "partial": "", "stable": "", "rawStable": "", "hypothesis": None,
                              "history": list(history), "finished": False, "mode": wanted}
            timer = threading.Timer(180.1, _expire_session, args=(key, _sessions[key]))
            timer.daemon = True
            timer.start()
        session = _sessions[key]
    with session["lock"]:
        session["touched"] = time.monotonic()
        if wanted is not None and not session["finished"]:
            session["mode"] = wanted
        if op != "cancel" and "provider" not in session:
            _pick_provider(root, session, settings)
        if op == "cancel":
            session["finished"] = True
            session["cancelled"] = True
            session["pcm"].clear()
            if session.get("cloud"):
                session["cloud"].cancel()
                session["cloud"] = None
                session["last"] = {"ok": True, "cancelled": True}
                return session["last"]
            try:
                result = _post(f"{_engine_url(settings)}/v1/stream/{sid}/cancel", b"", timeout=3)
            except DictationError:
                result = {"ok": True, "cancelled": True}
            session["last"] = result
            return result
        if session["finished"]:
            if op == "finish" and not session.get("cancelled") and seq == session["seq"] and "last" in session:
                return {**session["last"], "duplicate": True}
            raise ValueError("This dictation already finished or was cancelled")
        duplicate = seq <= session["seq"]
        if not duplicate and seq != session["seq"] + 1:
            raise ValueError("Dictation audio arrived out of order")
        if not duplicate and len(session["pcm"]) + len(body) > MAX_AUDIO_BYTES:
            raise DictationError(DICTATION_TOO_LONG, "too_long")
        with _sessions_lock:
            if not duplicate and sum(len(s["pcm"]) for s in _sessions.values()) + len(body) > 128 * 1024 * 1024:
                raise ValueError("Dictation memory is full; finish or cancel another recording")
        if duplicate and op == "finish":
            raise ValueError("Finish needs the next audio sequence")
        result = _stream_step(root, session, sid, op, int(seq), body, settings, duplicate)
        if not duplicate:
            session["pcm"].extend(body)
            session["seq"] = seq
        if op == "finish":
            session["finished"] = True
            try:
                result = _finalize(root, result, bytes(session["pcm"]), session["history"], allow_redecode=True, mode=session["mode"])
                result.update(sid=sid, seq=seq, final=True, revision=revision_span(session["stable"], result["stable"]),
                              provider=session.get("provider", "local"))
                if session.get("providerNote") and not result.get("warning"):
                    result["warning"] = result["route_note"] = session["providerNote"]
                session["stable"] = result["stable"]
                session["last"] = result
                session["touched"] = time.monotonic()
            except Exception:
                session["pcm"].clear()
                raise
            return result
        partial = str(result.get("partial") or "")
        committed = str(result.get("stable") or result.get("committed_text") or "")
        hypothesis = result.get("hypothesis_seq")
        new_decode = hypothesis != session["hypothesis"] if hypothesis is not None else partial != session["partial"]
        agreed = agreed_prefix(session["partial"], partial) if new_decode and not duplicate else ""
        # An unchanged cached reply is not a second decode; only new hypotheses count.
        raw_stable, provisional = frontier_text(session["rawStable"], partial, committed, agreed, new_decode)
        cleaned = process_prompt(raw_stable, session["history"], final=False, names=_name_map(root), stable=True)
        stable = cleaned["text"]
        revision = revision_span(session["stable"], stable)
        if new_decode:
            session["partial"], session["hypothesis"] = partial, hypothesis
        session["stable"], session["rawStable"] = stable, raw_stable
        answer = {**result, **cleaned, "sid": sid, "seq": seq, "final": False, "partial": (stable + " " + provisional).strip(),
                  "stable": stable, "provisional": provisional, "revision": revision,
                  "provider": session.get("provider", "local"), "providerNote": session.get("providerNote", "")}
        if session["mode"] in {"math", "auto"}:
            answer.update(dictationMode=session["mode"], math=math_preview(answer["partial"], session["mode"], root))
        return answer


def _pick_provider(root, session: dict, settings: dict) -> None:
    """Choose where this dictation is decoded. A cloud provider that can't open falls back to the local engine; with no
    local engine here, its own reason is the answer (not "the engine isn't running")."""
    if settings.get("provider") == "codex" and not providers._local_only() and _no_local_engine(settings):
        providers.codex_probe()  # an old sign-in check is made again here: "checking" would refuse the recording
    wanted, note = providers.choose(root, settings)
    cloud = None
    if wanted != "local":
        try:
            cloud = providers.open_stream(root, wanted, settings)
        except providers.ProviderError as error:
            providers.note_failure(wanted, str(error))
            note = f"{providers.LABELS[wanted]} isn't available: {error}{providers.USING_LOCAL}"
    if note and _no_local_engine(settings):
        raise DictationError(note.removesuffix(providers.USING_LOCAL), "provider_off")
    session["provider"], session["cloud"], session["providerNote"] = wanted if cloud else "local", cloud, note


def _stream_step(root, session: dict, sid: str, op: str, seq: int, body: bytes, settings: dict, duplicate: bool) -> dict:
    """One audio piece to the chosen provider. The local engine numbers its pieces from 0 after a mid-dictation fallback."""
    cloud = session.get("cloud")
    if cloud is not None:
        try:
            if duplicate:
                return {"ok": True, "duplicate": True, **cloud.snapshot()}
            cloud.feed(body)
            if op == "finish":
                # A held recording arrives in one piece. Live, only the last words are still to come.
                whole = len(body) > 5 * 2 * RATE
                result = cloud.finish(timeout=_decode_limit(len(body), 30.0), whole=True) if whole else cloud.finish(timeout=providers.FINISH_WAIT_S)
                session["cloud"] = None
                return result
            return cloud.snapshot()
        except providers.ProviderError as error:
            # The cloud went away mid-dictation: the local engine takes over with everything heard so far.
            cloud.cancel()
            session["cloud"], session["provider"] = None, "local"
            session["providerNote"] = f"{providers.LABELS.get(cloud.provider, 'The cloud provider')} stopped ({error}). Finished with the local engine."
            session["engine_base"] = seq
            if _no_local_engine(settings):
                raise DictationError(f"{providers.LABELS.get(cloud.provider, 'The cloud provider')} stopped: {error}", "provider_off") from error
            body = bytes(session["pcm"]) + body
            _wait_local_ready(root, settings)
    local_seq = seq - int(session.get("engine_base", 0))
    # Only "math" asks the engine for math-aware decoding (plan 46 T3); "auto"/"note" never send it (it damages
    # prose). Sending it from the first append lets the engine decode committed pieces in math mode as they come, so a
    # long finish takes ~0.2 s instead of re-decoding everything. An engine without it ignores the field.
    math = "&mode=math" if op in {"append", "finish"} and session.get("mode") == "math" else ""
    return _post(f"{_engine_url(settings)}/v1/stream/{sid}/{op}?seq={local_seq}{math}", body, timeout=_decode_limit(len(session["pcm"]) + len(body)))


def _finalize(root, answer: dict, pcm: bytes | None = None, history=None, path: str = "", allow_redecode=False, mode: str | None = None) -> dict:
    history = language_history(root) if history is None else history
    parsed = process_prompt(answer.get("text") or "", history, names=_name_map(root))
    if (parsed["language"] == "unknown" or parsed["language_source"] == "history") and answer.get("language") in {"en", "fr"} and float(answer.get("language_confidence") or 0) >= .8:
        parsed.update(language=answer["language"], language_confidence=answer["language_confidence"], language_source="engine",
                      route="qwen" if answer["language"] == "fr" else "phonon2")
    settings = read_settings(root)
    warning = ""
    redecode_request = None
    route_started = time.perf_counter()
    if parsed["route"] == "qwen" and answer.get("engine") not in {"qwen", "openai", "codex"}:
        if settings.get("qwenFallback", True) is not False and _qwen_up(settings):
            try:
                if allow_redecode and parsed["language_confidence"] < .8:
                    redecode_request = {"engine": "qwen", "reason": "Recheck French/mixed speech with the local multilingual recognizer."}
                else:
                    again = _qwen_file(root, path) if path else _qwen_pcm(root, pcm or b"")
                    answer = {**answer, **again}
                    parsed = process_prompt(answer.get("text") or "", history, names=_name_map(root))
            except DictationError as error:
                warning = str(error)
        else:
            warning = "That sounded French. The French engine isn't running, so check the text."
    _remember_language(root, parsed["language"])
    route_available = not warning
    if re.fullmatch(r"(.{40,}?[.!?])(?:\s+\1)+", parsed["text"].strip(), flags=re.DOTALL):
        warning = " ".join(filter(None, [warning,
            "The speech engine repeated this entire passage. Check the preview; intentional repetitions have been kept."]))
    timings = {key: value for key, value in answer.items() if key.endswith("_ms")}
    timings["route_ms"] = round((time.perf_counter() - route_started) * 1000)
    final = {**answer, **parsed, "stable": parsed["text"], "provisional": "", "warning": warning, "route_note": warning,
             "redecode": redecode_request, "revision": None, "final": True,
             "timings": timings, "routeAvailable": route_available, "requiresPreview": True}
    # mode None (a caller without Math mode): plain words. "note": plain, but a spoken "math mode" switches.
    if mode and (mode != "note" or _SWITCH.search(parsed["text"])):
        started = time.perf_counter()
        final = apply_math(final, mode, root)
        timings["math_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return final


@_audio_operation
def redecode(root, sid: str) -> dict:
    key = (str(state_root(Path(root)).resolve()), sid)
    with _sessions_lock:
        session = _sessions.get(key)
    if not session or not session["finished"] or time.monotonic() - session["touched"] > 180 or not session.get("last", {}).get("redecode"):
        raise ValueError("No pending local re-decode; the audio may have expired")
    with session["lock"]:
        answer = _finalize(root, _qwen_pcm(root, bytes(session["pcm"])), history=session["history"])
        answer.update(sid=sid, seq=session["seq"], revision=revision_span(session["stable"], answer["stable"]))
        session["last"], session["stable"] = answer, answer["stable"]
        session["touched"] = time.monotonic()
        return answer


@_audio_operation
def transcribe_pcm(root, pcm: bytes, engine: str = "auto", language: str = "", history=None, mode=None) -> dict:
    mode = None if mode is None else dictation_mode(mode)
    if len(pcm) > MAX_RECORDING_BYTES:
        raise DictationError(RECORDING_TOO_LONG, "too_long")
    if len(pcm) % 2:
        raise ValueError("Audio must be signed 16-bit mono PCM")
    if engine not in {"auto", "phonon2", "qwen"}:
        raise ValueError("Unknown speech engine")
    if engine == "qwen":
        return _finalize(root, _qwen_pcm(root, pcm, language), history=history, mode=mode)
    answers = [_decode_recording(root, part, engine, "?mode=math" if mode == "math" else "") for part in _recording_parts(pcm)]
    whole = {**answers[-1], "text": " ".join(filter(None, (str(answer.get("text") or "").strip() for answer in answers)))}
    return _finalize(root, whole, pcm, history, mode=mode)


def _recording_parts(pcm: bytes) -> list[bytes]:
    """A long recording as pieces one decode can take, each cut in the quietest half second of its last 30 seconds."""
    parts = []
    while len(pcm) > MAX_AUDIO_BYTES:
        import numpy as np
        window, windows = RATE // 2, 60
        tail = MAX_AUDIO_BYTES - 2 * window * windows
        sound = np.frombuffer(pcm, dtype="<i2", count=window * windows, offset=tail).astype(np.float32).reshape(windows, window)
        cut = tail + 2 * window * int(np.abs(sound).mean(axis=1).argmin()) + 2 * (window // 2)
        parts.append(pcm[:cut])
        pcm = pcm[cut:]
    return [*parts, pcm]


def _decode_recording(root, pcm: bytes, engine: str, query: str) -> dict:
    """One whole recording ("Try again" and saved recordings come this way). The engine on this PC writes it; without
    one the chosen cloud provider does, and when it can't, its own reason is the answer."""
    settings, session = read_settings(root), {}
    if engine == "auto" and settings.get("provider") in {"openai", "codex"} and _no_local_engine(settings):
        _pick_provider(root, session, settings)
    cloud = session.get("cloud")
    if cloud is None:
        return _transcribe_local(root, pcm, timeout=_decode_limit(len(pcm)), query=query)
    try:
        for at in range(0, len(pcm), RATE):  # half a second at a time
            cloud.feed(pcm[at:at + RATE])
        return cloud.finish(timeout=_decode_limit(len(pcm), 30.0), whole=True)
    except providers.ProviderError as error:
        cloud.cancel()
        raise DictationError(f"{providers.LABELS[cloud.provider]} stopped: {error}", "provider_off") from error


def _qwen_pcm(root, pcm: bytes, language: str = "") -> dict:
    settings = read_settings(root)
    # The legacy Qwen service only accepts audio_path. Do not silently spill a
    # recorded prompt to disk to satisfy that older API. Require its PCM capability.
    if not _qwen_health(settings).get("pcm16"):
        raise DictationError("The French engine can't check this recording. Check the text.", "qwen_pcm_unavailable")
    answer = _post(_qwen_url(settings) + "/asr", json.dumps({"pcm": base64.b64encode(pcm).decode("ascii"),
                   "sample_rate": RATE, "mode": "note", "speech_language": language}).encode(), "application/json", timeout=180)
    return {**answer, "engine": "qwen", "text": answer.get("normalized") or answer.get("transcript") or answer.get("text") or ""}


def _qwen_file(root, path: str, language: str = "") -> dict:
    source = Path(path).expanduser()
    body = json.dumps({"audio_path": str(source.resolve()), "mode": "note",
                       **({"speech_language": language} if language else {})}).encode()
    try:
        answer = _post(_qwen_url(read_settings(root)) + "/asr", body, "application/json", timeout=180)
    except DictationError as error:
        if error.code == "engine_slow":
            raise
        raise DictationError("The French engine isn't running on this PC.", code="qwen_off") from error
    return {"ok": True, "engine": "qwen", "text": answer.get("normalized") or answer.get("transcript") or "",
            "decode_ms": round(answer.get("asr_latency_ms") or 0), "total_ms": round(answer.get("end_to_end_latency_ms") or 0)}


@_audio_operation
def transcribe_file(root, path: str, engine: str = "auto", language: str = "", history=None, mode=None) -> dict:
    mode = None if mode is None else dictation_mode(mode)
    source = Path(path).expanduser()
    if not source.is_file():
        raise ValueError(f"No audio file at {source}")
    if engine not in {"auto", "phonon2", "qwen"}:
        raise ValueError("Unknown speech engine")
    audio = _audio_digest(source)
    if engine == "qwen":
        result = _finalize(root, _qwen_file(root, path, language), history=history, mode=mode)
    else:
        settings = read_settings(root)
        if settings.get("provider") in {"openai", "codex"} and _no_local_engine(settings):
            raise DictationError("Audio files are written out by the speech engine on this PC, and there isn't one here. "
                                 "The voice button still works with your choice in Settings, Speech.", "engine_missing")
        request = {"audio_path": str(source.resolve()), **({"mode": "math"} if mode == "math" else {})}
        result = _finalize(root, _transcribe_local(root, json.dumps(request).encode(), "application/json",
                                                   timeout=_decode_limit(audio["bytes"], 300.0)),
                           history=history, path=path, mode=mode)
    try:
        result["receipt"] = _record_transcript(root, source, audio, engine, result)
    except OSError:
        result["receipt"] = None
        note = "The text is complete, but its receipt couldn't be saved: the disk may be full."
        result["warning"] = " ".join(filter(None, [result.get("warning"), note]))
    return result


# ---------------------------------------------------------------- math mode

# "math mode", "maths mode", "text mode", "normal mode" (optionally "switch to ..."). In note mode a switch counts only
# where a clause starts (utterance start or after punctuation), so prose that mentions "text mode" stays words.
_SWITCH = re.compile(r"(?i)(?<![\w'])(?:switch(?:ing)?\s+(?:to|back\s+to)\s+)?(maths?|text|normal)\s+mode(?![\w'])[\s.,;:!?]*")
_DISPLAY = re.compile(r"(?i)^\s*(?:display(?:\s+equation)?|equation)(?![\w'])[\s.,:;]*")


def dictation_mode(value) -> str:
    mode = str(value or "").strip().lower()
    if not mode:
        return "note"
    if mode not in MODES:
        raise ValueError("Dictation mode must be note, math or auto")
    return mode


def _spoken_form(text: str) -> str:
    """The words for the converter: no sentence-final mark, and no capital the engine added to start a sentence."""
    words = re.sub(r"[\s.!?;:,]+$", "", str(text or "")).strip()
    return re.sub(r"^([A-Z])(?=[a-z]|\s|$)", lambda m: m[1].lower(), words)


_RECENT_MATH: list[str] = []  # what math dictation wrote lately (the engine keeps a letter's case consistent with it)
_MATH_SEGMENT = re.compile(r"\$\$(.+?)\$\$|\$(.+?)\$", re.S)


def _engine_write(words: str, mode: str, display: bool, previous: str, root=None) -> dict | None:
    """The speech engine's /v1/write (plan 47: rule converter + Paul's trained writer, with a write/hold decision).
    None when the engine is off, too old to have it, or NEYVIA_MATH_ENGINE_WRITE=0; the in-process converter then runs."""
    if os.environ.get("NEYVIA_MATH_ENGINE_WRITE", "1") == "0" or not words:
        return None
    started = time.perf_counter()
    # repairs False: Neyvia applies "the other one" itself (NxDictation swapReading); the engine's spoken repairs
    # (replace instructions) are for clients that type into other apps.
    body = json.dumps({"heard": words, "mode": mode, "previous": previous[-400:], "client": "neyvia", "repairs": False}).encode("utf-8")
    try:
        raw = _post(_engine_url({} if root is None else read_settings(root)) + "/v1/write", body, "application/json", timeout=6.0)
    except Exception:  # noqa: BLE001 - any engine failure falls back to the in-process converter
        return None
    markdown = str(raw.get("markdown") or "").strip() if isinstance(raw, dict) and raw.get("ok") else ""
    if not markdown:
        return None
    hold = raw.get("decision") == "hold"
    reason = str(raw.get("reason") or "")
    if markdown.upper().startswith("EDIT:"):  # "replace the previous formula with ...": shown, never applied silently
        markdown, hold = markdown[5:].strip(), True
        reason = "You asked to change the previous formula; this is the new one. " + reason
    segments, cursor = [], 0
    for match in _MATH_SEGMENT.finditer(markdown):
        if markdown[cursor:match.start()].strip():
            segments.append({"kind": "text", "words": markdown[cursor:match.start()].strip(), "latex": ""})
        segments.append({"kind": "math", "words": "", "latex": (match[1] or match[2]).strip()})
        cursor = match.end()
    if markdown[cursor:].strip():
        segments.append({"kind": "text", "words": markdown[cursor:].strip(), "latex": ""})
    latex = " ".join(row["latex"] for row in segments if row["kind"] == "math")
    inline = markdown
    whole = mode == "math" and display and len(segments) == 1 and segments[0]["kind"] == "math"
    if whole:
        inline = f"$${latex}$$"
    # On a hold the engine lists the other readings it could not rule out ("a over b plus c": a/b + c or a/(b+c)).
    # Paul picks one with a click; the pick replaces what went in.
    choices, seen = [], {inline, markdown}
    for alternative in (raw.get("alternatives") or []) if hold else []:
        text = str(alternative or "").strip()
        text = text[5:].strip() if text.upper().startswith("EDIT:") else text
        if not text or text == "<nothing>":
            continue
        alt_latex = " ".join((m[1] or m[2]).strip() for m in _MATH_SEGMENT.finditer(text))
        alt_inline = f"$${alt_latex}$$" if whole and alt_latex else text
        if alt_inline in seen:
            continue
        seen.add(alt_inline)
        choices.append({"inline": alt_inline, "latex": alt_latex, "markdown": text})
        if len(choices) == 3:
            break
    return {"ok": bool(latex or mode == "auto"), "latex": latex, "text": words, "segments": segments,
            "confidence": 0.5 if hold else 1.0, "unparsed": [], "notes": [reason] if reason else [], "inline": inline,
            "mode": mode, "display": bool(display and mode == "math"), "converter": "engine:" + str(raw.get("engine") or "write"),
            "hold": hold, "holdReason": reason if hold else "", "alternatives": choices, "sources": raw.get("sources") or {},
            "convert_ms": round((time.perf_counter() - started) * 1000, 2)}


def math_convert(text: str, mode: str = "math", display: bool = False, previous: str | None = None, root=None) -> dict:
    """Words -> Markdown/LaTeX plus `inline` (what gets pasted). The speech engine's /v1/write decides first
    (converter + trained writer, write or hold); without it grant_agent.spoken_math.convert runs here. A converter
    fault never loses the words: they come back as text with ok False."""
    if not isinstance(text, str) or len(text) > 20_000:
        raise ValueError("Math text must be a string of at most 20000 characters")
    if mode not in {"math", "auto"}:
        raise ValueError("Math conversion mode must be math or auto")
    words = _spoken_form(text)
    written = _engine_write(words, mode, display, " ".join(_RECENT_MATH) if previous is None else previous, root)
    if written is not None:
        _RECENT_MATH[:] = (_RECENT_MATH + [written["inline"]])[-6:]
        return written
    started = time.perf_counter()
    try:
        from . import spoken_math
        raw = spoken_math.convert(words, mode=mode)
        # The stub (until plan 46 T2 merges) says so; with its proof-only source hook it runs T2's package.
        converter = "stub" if getattr(spoken_math, "STUB", False) and not getattr(spoken_math, "_real", None) else "spoken_math"
    except Exception as error:  # noqa: BLE001 - any converter failure keeps the words
        raw, converter = {"ok": False, "notes": [f"The math converter failed: {type(error).__name__}: {error}"]}, "error"
    raw = raw if isinstance(raw, dict) else {}
    latex = str(raw.get("latex") or "").strip()
    segments = [{"kind": "math" if row.get("kind") == "math" else "text", "words": str(row.get("words") or ""), "latex": str(row.get("latex") or "")}
                for row in raw.get("segments") or [] if isinstance(row, dict)]
    if not segments and words:
        segments = [{"kind": "math", "words": words, "latex": latex}] if latex else [{"kind": "text", "words": words, "latex": ""}]
    unparsed = [str(word) for word in raw.get("unparsed") or [] if str(word).strip()]
    try:
        confidence = max(0.0, min(1.0, float(raw.get("confidence") or 0.0)))
    except (TypeError, ValueError):
        confidence = 0.0
    # Words taken out as talk ("can you hear me") are named, and the answer is held: the guess may have been wrong.
    left_out = [str(words_out) for words_out in raw.get("asides_dropped") or [] if str(words_out).strip()]
    reasons = [str(raw.get("hold_reason") or "")] if raw.get("hold") else []
    if left_out:
        reasons.append("left out as talk: " + "; ".join(f'"{words_out}"' for words_out in left_out))
    if mode == "math":
        inline = (f"$${latex}$$" if display else f"${latex}$") if latex else words
    else:
        inline = " ".join(f"${row['latex']}$" if row["kind"] == "math" and row["latex"] else row["words"] for row in segments if row["words"] or row["latex"]).strip() or words
    return {"ok": bool(raw.get("ok")) and bool(latex or mode == "auto"), "latex": latex, "text": str(raw.get("text") or words),
            "segments": segments, "confidence": round(confidence, 3), "unparsed": unparsed,
            "notes": [str(note) for note in raw.get("notes") or []], "inline": inline, "mode": mode, "display": bool(display and mode == "math"),
            "converter": converter, "hold": bool(reasons), "holdReason": "; ".join(filter(None, reasons)), "asidesDropped": left_out,
            "convert_ms": round((time.perf_counter() - started) * 1000, 2)}


def apply_math(answer: dict, mode: str, root=None) -> dict:
    """Math/auto for one answer: spoken switches change the mode where they are said, and every text piece said in
    math or auto passes through the converter. Command segments (new line, send it...) are kept in order. The words as
    heard stay in `words`; the editor segments carry the LaTeX ($...$, or $$...$$ for a whole-utterance formula that
    starts with "display" or "equation"). `dictationMode` is the mode after the utterance."""
    mode = dictation_mode(mode)
    source = [row for row in answer.get("segments") or [] if isinstance(row, dict)]
    texts = [row for row in source if row.get("type") == "text"]
    if mode == "note" and not any(_switches(row.get("text") or "", "note") for row in texts):
        return answer  # plain dictation stays exactly as it was
    out, pieces, current = [], [], mode
    whole = len(texts) == 1

    def emit(words: str, piece_mode: str, alone: bool) -> None:
        if not words.strip(" \t\n.,;:!?"):
            return
        if piece_mode == "note":
            out.append({"type": "text", "text": words.strip()})
            return
        display, heard = False, words
        if piece_mode == "math" and alone and _DISPLAY.match(words):
            display, words = True, _DISPLAY.sub("", words, count=1)
        result = math_convert(words, piece_mode, display, root=root)
        if display and not result["latex"]:
            result["inline"] = _spoken_form(heard)  # nothing converted: "display" was a word after all
        pieces.append({**result, "words": words.strip()})
        out.append({"type": "text", "text": result["inline"], "math": piece_mode, "latex": result["latex"]})

    for row in source:
        if row.get("type") != "text":
            out.append(row)
            continue
        text, cursor = str(row.get("text") or ""), 0
        matches = _switches(text, current)
        for match in matches:
            emit(text[cursor:match.start()], current, False)
            current = "note" if match[1].lower() in {"text", "normal"} else "math"
            out.append({"type": "command", "op": "math_mode" if current == "math" else "text_mode", "said": match[0].strip(" .,;:!?"), "mode": current})
            cursor = match.end()
        emit(text[cursor:], current, whole and not matches)
    if not pieces and current == mode and not any(row.get("op") in {"math_mode", "text_mode"} for row in out):
        return {**answer, "dictationMode": mode}
    text = " ".join(row["text"] for row in out if row.get("type") == "text")
    math = {"mode": mode, "after": current, "latex": " ".join(piece["latex"] for piece in pieces if piece["latex"]),
            "segments": [segment for piece in pieces for segment in piece["segments"]],
            "unparsed": [word for piece in pieces for word in piece["unparsed"]],
            "confidence": min((piece["confidence"] for piece in pieces), default=0.0),
            "ok": bool(pieces) and all(piece["ok"] for piece in pieces), "display": any(piece["display"] for piece in pieces),
            "pieces": pieces, "converter": pieces[0]["converter"] if pieces else "",
            "hold": any(piece.get("hold") for piece in pieces),
            "holdReasons": [piece["holdReason"] for piece in pieces if piece.get("hold") and piece.get("holdReason")],
            "choices": [{"inserted": piece["inline"], "latex": piece["latex"], "options": piece["alternatives"]} for piece in pieces if piece.get("hold") and piece.get("alternatives")]}
    return {**answer, "words": answer.get("text") or "", "text": text, "stable": text if answer.get("final", True) else answer.get("stable", text),
            "segments": out, "commands": [{"op": row["op"]} for row in out if row.get("type") == "command"],
            "latex": math["latex"], "unparsed": math["unparsed"], "confidence": math["confidence"], "math": math, "dictationMode": current}


def _switches(text: str, mode: str) -> list:
    found = []
    for match in _SWITCH.finditer(text):
        lead = text[:match.start()].rstrip()
        # In note mode only at a clause start; in math/auto these words are never a formula, so anywhere.
        if mode == "note" and lead and lead[-1] not in ".,;:!?\n":
            continue
        found.append(match)
    return found


def math_preview(text: str, mode: str, root=None) -> dict | None:
    """Live words while talking in math/auto: what the formula looks like so far (nothing is inserted)."""
    if dictation_mode(mode) == "note" or not str(text or "").strip():
        return None
    answer = apply_math({"text": text, "segments": [{"type": "text", "text": text}], "final": False}, mode, root)
    return answer.get("math") and {**answer["math"], "pieces": None, "inline": answer["text"]}


# ---------------------------------------------------------------- entry points

def call(service, name: str, args: dict) -> dict:
    root = service.bus.root
    if name == "dictation.status":
        return status(root, start=bool(args.get("start")), retry=bool(args.get("retry")))
    if name == "dictation.transcribe":
        return transcribe_file(root, str(args.get("path") or ""), str(args.get("engine") or "auto"), history=args.get("history"), mode=args.get("mode"))
    if name == "dictation.math":
        if not str(args.get("text") or "").strip():
            raise ValueError("dictation.math needs the spoken words in text")
        return math_convert(str(args["text"]), str(args.get("mode") or "math"), bool(args.get("display")), root=root)
    if name == "dictation.process":
        return process(root, args)
    if name == "dictation.names":
        return names(root, args)
    if name == "dictation.receipt":
        return transcript_receipt(root, str(args.get("id") or ""))
    raise ValueError("Unknown dictation action")


def _app_prose(payload):
    """Old tabs may still send a mode. Omit it so spoken switches stay literal."""
    if not isinstance(payload, dict):
        raise ValueError("Dictation processing needs a JSON object")
    return {key: value for key, value in payload.items() if key not in {"mode", "mathMode"}}


def handle_command(root, command: str, payload: dict) -> dict:
    """Desktop bridge and /api/backend. Audio here is base64 PCM (the desktop's Qwen fallback, small files)."""
    payload = payload or {}
    if payload.get("_expectedStateRoot") and Path(payload["_expectedStateRoot"]).resolve() != state_root(Path(root)).resolve():
        raise DictationError("The desktop is connected to a different workspace's dictation service.", "state_root_mismatch")
    if command == "dictation_process_command":
        return process(root, _app_prose(payload))
    if command == "dictation_names_command":
        return names(root, payload)
    if command == "dictation_redecode_command":
        return redecode(root, str(payload.get("sid") or ""))
    if command == "dictation_stream_command":
        return stream(root, str(payload.get("sid") or ""), str(payload.get("op") or ""), int(payload.get("seq") or 0),
                      base64.b64decode(str(payload.get("pcm") or ""), validate=True), payload.get("history"))
    if command == "dictation_status_command":
        return status(root, start=bool(payload.get("start")), probe=bool(payload.get("probe")), retry=bool(payload.get("retry")))
    if command == "dictation_settings_command":
        if payload.get("stop"):
            return stop(root)
        saved = write_settings(root, payload.get("settings") or {})
        return {"settings": _app_prose(saved), "status": status(root)}
    if command == "dictation_transcribe_command":
        if payload.get("path"):
            return transcribe_file(root, str(payload["path"]), str(payload.get("engine") or "auto"), str(payload.get("language") or ""), payload.get("history"))
        pcm = base64.b64decode(str(payload.get("pcm") or ""), validate=True)
        return transcribe_pcm(root, pcm, str(payload.get("engine") or "auto"), str(payload.get("language") or ""), payload.get("history"))
    raise ValueError("Unknown dictation command")


def _storage_answer(handler, error: OSError) -> None:
    """A full disk or a folder Neyvia can't write to is said, instead of a dropped connection."""
    from .web_backend import _json_response
    if isinstance(error, ConnectionError):
        raise error  # the page went away: nobody is left to tell
    _json_response(handler, 503, {"ok": False, "error": f"Neyvia couldn't read or save a file it needs: {error.strerror or error}. "
                                  "Check that the disk isn't full and that Neyvia may use that folder, then try again.",
                                  "code": "storage_failed"})


def respond_command(handler, root, command, payload):
    """Keep desktop-command failures consistent with dictation HTTP routes."""
    from .web_backend import _json_response
    try:
        result = handle_command(root, command, payload)
    except DictationError as error:
        _json_response(handler, 503, {"ok": False, "error": str(error), "code": error.code})
    except (ValueError, TypeError) as error:
        _json_response(handler, 400, {"ok": False, "error": str(error)})
    except (TimeoutError, InterruptedError) as error:
        _json_response(handler, 503, {"ok": False, "error": f"Neyvia was busy: {error}", "code": "engine_busy"})
    except OSError as error:
        _storage_answer(handler, error)
    else:
        _json_response(handler, 200, {"ok": True, "data": result})


def serve_http(backend, handler, parsed, method: str) -> None:
    """/api/ui/dictation/... for browsers and phones: raw 16 kHz mono 16-bit PCM bodies, JSON answers."""
    from urllib.parse import parse_qs

    from .web_backend import _json_response

    parts = parsed.path.removeprefix("/api/ui/dictation/").strip("/").split("/")
    query = parse_qs(parsed.query)
    length = int(handler.headers.get("content-length") or 0)
    whole = parts == ["transcribe"]
    if length < 0 or length > (MAX_RECORDING_BYTES if whole else MAX_AUDIO_BYTES):
        _json_response(handler, 413, {"ok": False, "error": RECORDING_TOO_LONG if whole else DICTATION_TOO_LONG, "code": "too_long"})
        return
    body = handler.rfile.read(length) if method == "POST" and length else b""
    if method == "POST" and parts in (["settings"], ["names"]):
        # The settings name the program Neyvia starts for speech, so a page of another program on this PC can't set them.
        from .neyvia_browser import trusted_origin
        if not trusted_origin(handler):
            _json_response(handler, 403, {"ok": False, "error": "Dictation can only be set up from Neyvia itself."})
            return
    try:
        if parts == ["status"] and method == "GET":
            result = status(backend.root, start=(query.get("start") or ["0"])[0] == "1", probe=(query.get("probe") or ["0"])[0] == "1",
                            retry=(query.get("retry") or ["0"])[0] == "1")
        elif parts == ["microphone"] and method == "GET":
            from .default_microphone import name as microphone_name
            result = {"name": microphone_name()}
        elif parts == ["settings"] and method == "POST":
            patch = json.loads(body or b"{}")
            result = {"settings": _app_prose(write_settings(backend.root, patch.get("settings") or {})), "status": status(backend.root)}
        elif parts == ["process"] and method == "POST":
            result = process(backend.root, _app_prose(json.loads(body)))
        elif parts == ["names"] and method == "POST":
            result = names(backend.root, json.loads(body))
        elif parts == ["names"] and method == "GET":
            result = names(backend.root, {})
        elif len(parts) == 2 and parts[0] == "redecode" and method == "POST":
            result = redecode(backend.root, parts[1])
        elif len(parts) == 3 and parts[0] == "stream" and method == "POST":
            result = stream(backend.root, parts[1], parts[2], int((query.get("seq") or ["0"])[0]), body,
                            json.loads(query["history"][0]) if "history" in query else None)
        elif parts == ["transcribe"] and method == "POST":
            result = transcribe_pcm(backend.root, body, (query.get("engine") or ["auto"])[0], (query.get("language") or [""])[0],
                                   json.loads(query["history"][0]) if "history" in query else None)
        else:
            _json_response(handler, 404, {"ok": False, "error": "Unknown dictation path"})
            return
        _json_response(handler, 200, {"ok": True, "data": result})
    except DictationError as error:
        _json_response(handler, 503, {"ok": False, "error": str(error), "code": error.code})
    except (ValueError, TypeError) as error:
        _json_response(handler, 400, {"ok": False, "error": str(error)})
    except (TimeoutError, InterruptedError) as error:
        # A busy ledger or lock: answer (the client keeps the audio) instead of dropping the connection.
        _json_response(handler, 503, {"ok": False, "error": f"Neyvia was busy: {error}", "code": "engine_busy"})
    except OSError as error:
        _storage_answer(handler, error)
