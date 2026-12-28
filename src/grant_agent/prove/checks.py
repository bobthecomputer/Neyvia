"""Running one check in many states of the project, and reading what it said.

The command is the caller's own: same shell, same folder (inside the copy), same limits and capture as terminal.exec
(``native_commands``), no window. Only three things differ. The project's folder is spelled as the copy's, the temp
folder is the copy's own, and variables that point at the live install are left out, so a check that writes state
writes it in the copy.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import unquote

from .. import native_commands
from ..caller_paths import on_other_server
from ..nightshift_resources import memory_reading
from ..resource_admission import CURRENT_LEASE, ResourceAdmission
from ..subprocess_utils import git_executable
from ..tool_discovery import command_env
from ..worker_wall import strip_live
from .copies import Copies, Copy, Project, ProveError, relocate, spellings
from .outside import NOWHERE, Leaves, Outside, Unwatched, Watch, keeps_in, live_ports, names_live

PROBE = Path(__file__).with_name("probe")
DEFAULT_LIMIT_S = 120.0
DEFAULT_S, MOST_S = 300.0, 540.0  # time for one question, and how far a slow check stretches it (agents' own tool calls end at 600 s)
MAX_COPIES = 6
UNASKED_BYTES = 500_000_000       # a copy nobody asked for is never bigger than this
NEARLY_GONE_GB = 1.5              # memory Windows can still hand out, RAM and pagefile together
PATIENCE_S = 10.0
# Parts that only shorten the output, or that hide the exit code: the check's own answer is what counts here.
TRIM = re.compile(r"""(?:(?<!\s)\s+)?(?:2>&1\s*)?\|\s*(?:tail|head|select(?:-object)?|out-string|out-host|less|more|cat|tee(?:-object)?)\b[^|;&"']*$"""
                  r"""|(?:(?<!\s)\s+)?\|\|\s*(?:true|:|exit\s+0|echo\b[^;&|]*)\s*$"""
                  r"""|(?:(?<!\s)\s+)?(?:;|&&)\s*(?:echo|write-(?:host|output))\b[^;&|]*(?:\$\?|\$\{?LASTEXITCODE|\$\{?PIPESTATUS)[^;&|]*$""", re.I)


@dataclass(frozen=True)
class Check:
    command: str
    folder: str = ""          # where it runs, relative to the project's root
    shell: str = "auto"
    limit_s: float = DEFAULT_LIMIT_S

    @classmethod
    def read(cls, project: Project, command: str, *, cwd: str = "", shell: str = "auto", limit_s: float | None = None) -> "Check":
        command = str(command or "").strip()
        if not command:
            raise ProveError("Say which check to run: check = the command, as you would type it in the project.")
        here = Path(cwd).expanduser() if cwd else project.folder
        here = here if here.is_absolute() else project.folder / here
        if on_other_server(here, lambda: (project.folder, project.root)):  # only looking at it signs in to that computer
            raise ProveError(f"The check runs in {here}, which is not inside {project.root}.")
        here = here.resolve()
        try:
            folder = here.relative_to(project.root).as_posix()
        except ValueError:
            raise ProveError(f"The check runs in {here}, which is not inside {project.root}.") from None
        shell = native_commands._select_shell(shell or "auto")
        for _ in range(4):
            shorter = TRIM.sub("", command)
            if shorter == command or not shorter.strip():
                break
            command = shorter
        return cls(command, "" if folder == "." else folder, shell, min(3600.0, float(limit_s or DEFAULT_LIMIT_S)))


@dataclass
class Run:
    ok: bool
    status: str               # passed | failed | stopped (limit, stall or memory)
    code: int | None
    out: str
    err: str
    ms: int
    peak_mb: int = 0
    wrote: dict[str, str] = field(default_factory=dict)
    content: dict[str, bytes | None] = field(default_factory=dict)  # files it wrote, when asked to keep them
    records: list[dict] = field(default_factory=list)
    outside: Outside = Outside()  # what it did, or with ``stay`` tried to do, outside its copy
    reused: bool = False

    def tail(self, lines: int = 12) -> str:
        text = "\n".join(part.rstrip() for part in (self.out, self.err) if part.strip())
        return "\n".join(text.splitlines()[-lines:])[-1500:]


_TIMES = re.compile(r"(?<![\w.])\d+(?:[.:,]\d+)*\s*(?:ns|µs|us|ms|milliseconds?|s|secs?|seconds?|m|min|minutes?)\b", re.I)
_CLOCK = re.compile(r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:[.,]\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?|\b\d\d:\d\d:\d\d(?:[.,]\d+)?")
_RANDOM = re.compile(r"\b0x[0-9a-fA-F]+\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\bpid[ =:]*\d+", re.I)


def plain(text: str) -> str:
    """What a check printed, without the parts that differ on every run (times, dates, addresses, ids)."""
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).replace("\r\n", "\n")
    for pattern, word in ((_CLOCK, "<time>"), (_TIMES, "<time>"), (_RANDOM, "<id>")):
        text = pattern.sub(word, text)
    return "\n".join(line.rstrip(" .=-") for line in text.splitlines()).strip()


_TEST_LINES = (
    re.compile(r"^(?:FAILED|ERROR)\s+(\S+(?:::[^\s]+)*)", re.M),                          # pytest
    re.compile(r"^(?:FAIL|ERROR):\s+(\S+ \([^)]*\)|\S+)", re.M),                          # unittest
    re.compile(r"^[^\S\n]*not ok\s+\d*\s*-?\s*(.+?)\s*(?:#.*)?$", re.M),                       # TAP, node --test
    re.compile(r"^[^\S\n]*(?:✖|✗|✘|×|✕|●)\s+(.+?)(?:\s+\(?<?[\d.]+\s*m?s>?\)?)?\s*$", re.M),    # jest, vitest, mocha, node spec
    re.compile(r"^--- FAIL: (\S+)", re.M),                                                  # go
    re.compile(r"^test (\S+) \.\.\. FAILED", re.M),                                         # cargo
)
_ERROR = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Exception|Warning|Failure|Panic))\b(?::\s*([^\n]{0,160}))?"
                    r"|^[^\S\n]*(?:error|fatal|panic)(?:\[\w+\])?[:\s]([^\n]{3,160})|\bpanicked at\b([^\n]{0,120})", re.M | re.I)
_LOAD = re.compile(r"\b(?:ImportError|ModuleNotFoundError|NameError|UnboundLocalError|SyntaxError|IndentationError|ReferenceError|ERR_MODULE_NOT_FOUND|"
                   r"has no attribute|cannot import name|is not defined|is not a function|does not provide an export|Cannot find module|"
                   r"cannot find (?:function|value|type|name)|undefined(?:: | reference)|undeclared|unresolved import|TS2\d{3})\b", re.I)


@dataclass(frozen=True)
class Failure:
    """Which failure this is, so "still broken" is told apart from "broken in another way"."""
    tests: frozenset[str]
    kinds: frozenset[str]
    words: frozenset[str]
    loading: bool             # it could not even find a name or a file: the state is not a working program

    def same(self, other: "Failure") -> bool:
        if self.tests and other.tests:
            return bool(self.tests & other.tests) and (not self.kinds or not other.kinds or bool(self.kinds & other.kinds))
        if self.words and other.words and self.words & other.words:
            return True
        if self.kinds or other.kinds:
            return bool(self.kinds & other.kinds) and not (other.loading and not self.loading)
        return True


def failure(run: Run) -> Failure:
    text = plain(run.out + "\n" + run.err)
    tests = {re.sub(r"\s+", " ", match)[:200] for pattern in _TEST_LINES for match in pattern.findall(text)}
    kinds, words = set(), set()
    for match in _ERROR.finditer(text):
        kind = match[1] or ""
        if kind and kind[0].isupper() and not kind.endswith("Warning"):
            kinds.add(kind)
        words.add(re.sub(r"\d+", "#", (kind + ":" + (match[2] or match[3] or match[4] or "")).strip())[:120])
    if run.status == "stopped":
        kinds.add("stopped at the time limit")
    return Failure(frozenset(tests), frozenset(kinds), frozenset(words - {":"}), bool(_LOAD.search(text)))


class _Cache:
    """Answers already known: the same project state and the same command are never run twice."""

    def __init__(self, limit=600):
        self._rows: OrderedDict[str, Run] = OrderedDict()
        self._lock, self._limit = threading.Lock(), limit

    def get(self, key: str) -> Run | None:
        with self._lock:
            run = self._rows.get(key)
            if run is not None:
                self._rows.move_to_end(key)
            return run

    def put(self, key: str, run: Run) -> None:
        with self._lock:
            self._rows[key] = replace(run, out=run.out[-20_000:], err=run.err[-20_000:], reused=True)
            while len(self._rows) > self._limit:
                self._rows.popitem(last=False)


CACHE = _Cache()


def _bash() -> str | None:
    """Git's bash on Windows: the `bash` on PATH can be WSL's, which sees other paths."""
    if os.name != "nt":
        return None
    for parent in Path(shutil.which(git_executable()) or git_executable()).resolve().parents[:4]:
        if (parent / "bin" / "bash.exe").is_file():
            return str(parent / "bin" / "bash.exe")
    return None


def _direct(command: str) -> list[str] | None:
    """One plain program call is started as itself, as terminal.exec does: no PowerShell to wait for on every run."""
    from ..tool_fastpath import _Refuse, direct_executable, tokenize
    from ..tool_repair import _segments
    try:
        words = tokenize(command, escapes=True) if len(_segments(command)) == 1 else None
        executable = direct_executable(words[0]) if words else None
    except _Refuse:
        return None
    return [executable, *words[1:]] if executable else None


def _with_probe(command: str, shell: str) -> str:
    """A command that sets PYTHONPATH itself keeps its value, behind the probe's folder."""
    front = str(PROBE).replace("\\", "/") + os.pathsep
    if shell == "powershell":
        return re.sub(r"(\$env:PYTHONPATH\s*=\s*)", lambda m: m[1] + f"'{front}' + ", command, flags=re.I)
    if shell == "cmd":
        return re.sub(r"(\bset\s+\"?PYTHONPATH=)", lambda m: m[1] + front, command, flags=re.I)
    return re.sub(r"(?<![\w$])(PYTHONPATH=)", lambda m: m[1] + f"'{front}'", command)


def _start(check: Check, command: str, area: str, *, unasked: bool) -> tuple[str, list[str] | None]:
    """The command as its shell gets it, and the program to start where that is known. A run nobody asked for is refused
    here when Neyvia can't see what it does outside ``area``."""
    argv = None
    if check.shell == "bash":
        command = "set -o pipefail; " + command
        own = _bash()
        argv = native_commands._build_argv(check.shell, own, command) if own else None
    elif check.shell == "powershell":
        argv = _direct(command)
    if unasked and not (argv and keeps_in(argv[0], argv, area)):
        raise Unwatched(f"Neyvia can't see what this command does outside its copy: {check.command[:120]}")
    return command, argv


def node_ranges(copy: Copy, folder: Path, files: list[str]) -> list[dict]:
    """Which lines of the changed files ran, from Node's own coverage files. A file whose loaded text differs from the
    file on disk (a transformer ran) is left out, because its offsets would point at other lines."""
    wanted = {str(copy.path(name)).replace("\\", "/").lower(): name for name in files if re.search(r"\.[cm]?[jt]s$", name)}
    rows: dict[str, set[int]] = {}
    for report in folder.glob("*.json"):
        try:
            scripts = json.loads(report.read_text(encoding="utf-8"))["result"]
        except (OSError, ValueError, KeyError):
            continue
        for script in scripts:
            url = unquote(str(script.get("url") or "")).split("?")[0]
            name = wanted.get(re.sub(r"^file:///?(?=[A-Za-z]:)|^file://", "", url).lower())
            if not name or not script.get("functions"):
                continue
            text = copy.path(name).read_bytes().decode("utf-8", "replace")
            if script["functions"][0]["ranges"][0]["endOffset"] != len(text.encode("utf-16-le")) // 2:
                continue
            ran = bytearray(b"\1") * len(text)  # characters outside the basic plane shift offsets by one: close enough for lines
            for ranges in [row["ranges"] for row in script["functions"]]:
                for piece in ranges:
                    ran[piece["startOffset"]:piece["endOffset"]] = bytes([bool(piece["count"])]) * (min(piece["endOffset"], len(ran)) - piece["startOffset"])
            at = 0
            for number, line in enumerate(text.split("\n"), 1):
                body = at + len(line) - len(line.lstrip())
                inside = at + len(line.rstrip())
                if body < inside and any(ran[body:inside]) and not re.match(r"\s*(?:export\s+)?(?:async\s+)?(?:function|class|import)\b|\s*[})\];,]+\s*$", line):
                    rows.setdefault(name, set()).add(number)
                at += len(line) + 1
            rows.setdefault(name, set())
    return [{"k": "ranges", "f": name, "lines": sorted(lines)} for name, lines in rows.items()]


class NoMemory(ProveError):
    """The PC is about to run out; the only thing that keeps a single run from starting."""


class Runner:
    """Runs one check on many states. A state names the content of every file in ``paths``; the rest is as on disk.

    One run at a time never waits for room: the caller would run this same check in its own terminal anyway, and a PC
    with little free memory is the normal case. Only further copies beside it ask the machine's ledger, and when there
    is no room for them the work goes on in the one.
    """

    def __init__(self, project: Project, check: Check, paths: list[str], copies: Copies, *, seconds: float | None = None, cancelled=None,
                 unasked: bool = False):
        self.project, self.check, self.copies = project, check, copies
        self.began, self.seconds, self.asked = time.monotonic(), float(seconds or DEFAULT_S), bool(seconds)
        self.cancelled = cancelled
        self.runs = self.reused = 0
        self.longest_ms = 0
        self.short = ""           # why runs ended before the time did
        self.limit_s = check.limit_s
        self.peak_mb = 0
        if port := names_live(check.command, live_ports()):
            raise ProveError(f"This check names port {port}, where the Neyvia that is open on this PC listens, and prove runs a check many times. Give it the address of a scratch one.")
        # Nobody asked for these runs: each is kept inside its copy, and the first that reaches outside is the last.
        self.unasked = self.stay = unasked
        if unasked:
            copies.most_bytes = UNASKED_BYTES
        self.outside, self.held = Outside(), Outside()  # what the runs did outside, and what some were kept from
        self._free: list[Copy] = []
        self._lock = threading.Lock()
        self._touched = set(paths)
        self._base = self._stamp()

    def _stamp(self) -> str:
        """The files every state shares, as one word."""
        digest = hashlib.blake2b(digest_size=16)
        for name, stamp in sorted(self.copies.stats.items()):
            if name not in self._touched:
                digest.update(f"{name}\0{stamp}\n".encode("utf-8", "surrogatepass"))
        return digest.hexdigest()

    def left(self) -> float:
        return self.began + self.seconds - time.monotonic()

    def stopped(self) -> bool:
        return self.left() <= 0 or bool(self.short) or bool(self.cancelled and self.cancelled())

    def fits(self, runs: int) -> bool:
        """Whether this many more runs, one after another, still fit in the time."""
        return self.left() > runs * self.longest_ms / 1000

    def _memory(self) -> None:
        """Wait a few seconds for memory that is almost gone to come back, then say what is left."""
        until = time.monotonic() + PATIENCE_S
        while (reading := memory_reading()) and (free := reading["commitFreeGb"]) < NEARLY_GONE_GB:
            if time.monotonic() >= until or self.stopped():
                used = f", and this check used {self.peak_mb / 1024:.1f} GB" if self.peak_mb else ""
                raise NoMemory(f"This PC has {free:.1f} GB of memory left, RAM and pagefile together{used}. "
                               f"Below {NEARLY_GONE_GB} GB no check is started, because Windows would start closing programs.")
            time.sleep(0.5)

    def _key(self, state: dict[str, bytes | None], ask: dict) -> str:
        digest = hashlib.blake2b(digest_size=16)
        digest.update(json.dumps([str(self.project.root), self._base, self.check.command, self.check.folder, self.check.shell, ask],
                                 sort_keys=True).encode())
        for name, data in sorted(state.items()):
            digest.update(name.encode() + (b"\0-" if data is None else b"\0" + hashlib.blake2b(data, digest_size=16).digest()))
        return digest.hexdigest()

    def env(self, copy: Copy, probe: dict | None) -> dict[str, str]:
        env = strip_live(command_env(), log=False)
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "PWD", "OLDPWD"):
            env.pop(name, None)
        env.update({name: str(copy.temp) for name in ("TEMP", "TMP", "TMPDIR")})
        env["NEYVIA_UI_BACKEND_URL"] = NOWHERE  # without an address Neyvia's own programs go to the one that is open
        env["CI"] = env.get("CI") or "1"  # a watch mode would wait for a person
        env.update(npm_config_logs_dir=str(copy.temp), npm_config_update_notifier="false")  # or every npm call writes in the home folder
        if self.stay:  # a proxy on this PC would make a connection that leaves it look local
            env = {name: value for name, value in env.items() if not name.lower().endswith("_proxy")}
        real, mine = self.project.root, copy.root
        for name in ("PYTHONPATH", "NODE_PATH"):
            if env.get(name):
                env[name] = relocate(env[name], real, mine)
        config = copy.temp.parent / "probe.json"
        config.write_text(json.dumps({**(probe or {}), "root": str(mine), "real": str(real), "out": str(copy.temp.parent / "seen"),
                                      "area": str(copy.temp.parent), "stay": self.stay, "live": sorted(live_ports())}), encoding="utf-8")
        env["NEYVIA_PROVE_PROBE"] = str(config)
        env["PYTHONPATH"] = os.pathsep.join(part for part in (str(PROBE), env.get("PYTHONPATH")) if part)
        env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + ' --require "' + str(PROBE / "node.cjs").replace("\\", "/") + '"').strip()
        if probe and probe.get("lines") and any(re.search(r"\.[cm]?[jt]s$", name) for name in probe.get("files") or []):
            env["NODE_V8_COVERAGE"] = str(copy.temp.parent / "seen" / "node")
        return env

    def run(self, copy: Copy, state: dict[str, bytes | None], *, probe: dict | None = None, keep: bool = False, fresh: bool = False) -> Run:
        key = self._key(state, {"probe": probe, "keep": keep})
        known = None if fresh else CACHE.get(key)
        if known is not None:
            self.reused += 1
            return self._told(known)
        copy.apply(state)
        seen = copy.temp.parent / "seen"
        (seen / "node").mkdir(parents=True, exist_ok=True)
        for old in [*seen.glob("*.*"), *seen.glob("node/*")]:
            old.unlink(missing_ok=True)
        command = _with_probe(relocate(self.check.command, self.project.root, copy.root), self.check.shell)
        shell = self.check.shell
        command, argv = _start(self.check, command, str(copy.temp.parent), unasked=self.unasked)
        limit = max(1.0, min(self.limit_s, max(1.0, self.left())))
        cwd = copy.root / self.check.folder
        if not cwd.is_dir():
            raise ProveError(f"The folder the check runs in, {self.check.folder}, is not part of the project's files.")
        watch = Watch(copy.temp.parent, stay=self.unasked)
        raw = native_commands._execute_local_command(
            {"command": command, "shell": shell, "timeoutMs": int(limit * 1000), "maxOutputChars": 200_000, "wideScan": True},
            default_cwd=cwd, argv=argv, env=self.env(copy, probe), end_tree=True, watch=watch)
        wrote = copy.settle()
        out, err = (self._home(raw[name], copy) for name in ("stdout", "stderr"))
        run = Run(bool(raw["ok"]), "passed" if raw["ok"] else "failed" if raw["status"] == "failed" else "stopped", raw["exitCode"],
                  out, err, raw["durationMs"], raw.get("peakMemoryMb") or 0, wrote, outside=watch.seen(seen))
        if keep:
            for name, how in list(wrote.items())[:200]:
                path = copy.path(name)
                run.content[name] = None if how == "deleted" or not path.is_file() or path.stat().st_size > 2_000_000 else path.read_bytes()
        if probe:
            for part in sorted(seen.glob("*.jsonl")):
                for line in part.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        run.records.append({**json.loads(line), "process": part.stem})
                    except ValueError:
                        continue
            if probe.get("lines"):
                run.records += node_ranges(copy, seen / "node", probe["files"])
        copy.restore(wrote)
        with self._lock:
            self.runs += 1
            self.longest_ms = max(self.longest_ms, run.ms)
            self.peak_mb = max(self.peak_mb, run.peak_mb)
        if run.status != "stopped" and not (self.stay and run.outside):  # a limit can be the machine's doing, and a run
            CACHE.put(key, run)  # that was held back did not finish what it was doing: neither is remembered
        return self._told(run)

    def _told(self, run: Run) -> Run:
        """Keep what a run did outside its copy for the answer; end the work when nobody asked for it."""
        if run.outside and self.unasked:
            raise Leaves(f"This check {run.outside.words()}, so Neyvia did not repeat it.")
        with self._lock:
            was = self.held if self.stay else self.outside
            both = Outside(*(tuple(dict.fromkeys(old + new)) for old, new in ((was.hosts, run.outside.hosts), (was.files, run.outside.files), ((), ()), (was.live, run.outside.live))))
            if self.stay:
                self.held = both
            else:
                self.outside = both
        return run

    def reached(self) -> list[str]:
        """What the answer says about it. A program Neyvia cannot see into is only a reason not to run by itself."""
        rows = []
        if live := self.outside.live or self.held.live:
            rows.append(f"This check {Outside(live=live).words()}. No run in a copy may, so give the check the address of a scratch one.")
        if self.outside.hosts or self.outside.files:
            rows.append(f"This check {replace(self.outside, live=()).words()}, and it ran {self.runs} time{'s' * (self.runs != 1)} for this answer.")
        if self.held.hosts or self.held.files:
            rows.append(f"With part of the change taken out the check {replace(self.held, live=()).words()}. Neyvia kept those runs from doing so, which may be why they failed.")
        return rows

    def _home(self, text: str, copy: Copy) -> str:
        """Paths in the output as the person knows them."""
        text = relocate(text, copy.root, self.project.root)
        for pattern in spellings(str(copy.temp)):
            text = pattern.sub("<temp>", text)
        return text

    def first(self) -> Copy:
        with self._lock:
            if self._free:
                return self._free.pop()
        if self.unasked:  # refused here, a check costs no copy; ``run`` asks again, about the copy it really runs in
            _start(self.check, _with_probe(self.check.command, self.check.shell), str(self.project.root), unasked=True)
        return self.copies.add()

    def give_back(self, copy: Copy) -> None:
        with self._lock:
            self._free.append(copy)

    def workers(self, count: int, *, all_at_once: bool = False) -> int:
        """How many copies to work in: enough to finish soonest, never more than the PC has room for."""
        import psutil
        seconds = max(0.05, self.longest_ms / 1000)
        # n runs of t seconds in w copies that cost c seconds each: n*t/w + c*w is smallest at sqrt(n*t/c).
        best = math.ceil(math.sqrt(count * seconds / max(0.05, self.copies.seconds)))
        busy = psutil.cpu_percent(interval=0.1) / 100
        # A race is somebody waiting for one answer: it gets a second copy even while other programs fill the processor.
        processors = max(1 + all_at_once, int((os.cpu_count() or 2) * (1 - busy) * 0.75))
        memory = max(1, int((psutil.virtual_memory().available / 1024 ** 2 - 2048) // (max(512, self.peak_mb) + 128)))
        have = len(self.copies.copies)
        if all_at_once:
            best = count
        return max(1, min(count, MAX_COPIES, processors, memory, max(best, have), have + self.copies.room()))

    def many(self, states: list[dict[str, bytes | None]], *, workers: int | None = None, until=None, probe: dict | None = None,
             fresh: bool = False, keep: bool = False) -> list[Run | None]:
        """Each state's run, in order. ``None`` where time ran out, or where ``until(index, run)`` said to stop."""
        answers: list[Run | None] = [None] * len(states)
        todo = []
        for index, state in enumerate(states):
            known = None if fresh else CACHE.get(self._key(state, {"probe": probe, "keep": keep}))
            if known is None:
                todo.append(index)
            else:
                self.reused += 1
                answers[index] = self._told(known)
        if not todo:
            return answers
        halt = threading.Event()
        if until and any(answers[index] is not None and until(index, answers[index]) for index in range(len(states))):
            return answers
        count = workers or self.workers(len(todo))
        queue = iter(todo)
        errors: list[BaseException] = []

        def beside():
            """One more copy next to the first, only while the machine has room for it."""
            lease = ResourceAdmission().lease(cpu=1, memory_mb=min(4096, max(512, self.peak_mb) + 128), label="neyvia.prove")
            try:
                lease.acquire(timeout=0, cancelled=self.cancelled)
            except (TimeoutError, InterruptedError, ValueError):
                return
            token = CURRENT_LEASE.set(lease)
            try:
                work()
            finally:
                CURRENT_LEASE.reset(token)
                lease.release()

        def work():
            copy = None
            try:
                while not halt.is_set() and not self.stopped():
                    self._memory()
                    with self._lock:
                        index = next(queue, None)
                    if index is None:
                        return
                    copy = copy or self.first()
                    run = answers[index] = self.run(copy, states[index], probe=probe, fresh=fresh, keep=keep)
                    if until and until(index, run):
                        halt.set()
            except NoMemory as error:
                self.short = str(error)  # what is known so far still goes out
            except BaseException as error:  # noqa: BLE001 - raised again in the caller's thread
                errors.append(error)
                halt.set()
            finally:
                if copy is not None:
                    self.give_back(copy)
        with ThreadPoolExecutor(max(1, count - 1)) as pool:
            for _ in range(count - 1):
                pool.submit(beside)
            work()
        if errors:
            raise errors[0]
        return answers

    def one(self, state: dict[str, bytes | None], **options) -> Run:
        run = self.many([state], workers=1, **options)[0]
        if run is None:
            raise ProveError(self.short or ("The work was stopped." if self.cancelled and self.cancelled() else
                             f"The {self.seconds:.0f} seconds were over before the check could run; give it more with seconds."))
        return run

    def fill(self, run: Run, *, every: bool) -> bool:
        """A check that failed may only miss files its copy does not hold. Bring in the folders its output names; with
        ``every`` the rest too, and then the small files git ignores. False when there is nothing more to bring."""
        if run.ok or run.status == "stopped" or self.stopped():
            return False
        added = self.copies.bring(run.out + run.err) or every and (self.copies.bring() or self.copies.widen())
        if added:
            self._base = self._stamp()
        return bool(added)

    def start(self, state: dict[str, bytes | None], *, probe: dict | None = None, keep: bool = False, runs: int = 0, passes: bool = False) -> Run:
        """The first run, on the change as it is. It sets the time limit for the rest. ``runs`` is how many more the
        question wants: a slow check stretches the time for them, unless the caller said how long this may take.
        ``passes``: the question needs a check that passes, so a failure is believed only in a complete copy."""
        run = self.one(state, probe=probe, keep=keep)
        while self.fill(run, every=passes):
            run = self.one(state, probe=probe, keep=keep)
        if run.ok:
            self.copies.remember()
        self.stay = self.unasked or not run.outside  # it keeps to its copy; a state that suddenly does not is held back
        self.limit_s = min(self.check.limit_s, max(10.0, run.ms / 1000 * 4 + 5))
        if not self.asked:
            self.seconds = min(MOST_S, max(DEFAULT_S, time.monotonic() - self.began + runs * run.ms / 1000 * 1.2))
        return run

    def late(self) -> str:
        """Why some runs never happened, for the answer."""
        return self.short or f"The check takes {self.longest_ms / 1000:.0f} s here now, and the {self.seconds:.0f} s for this question were over."

    def cost(self) -> dict:
        return {"runs": self.runs, "reused": self.reused, "copies": len(self.copies.copies), "files": len(self.copies.stats),
                "checkSeconds": round(self.longest_ms / 1000, 1),
                **({"timeGiven": f"{self.seconds:.0f} s instead of {DEFAULT_S:.0f}, because the check is slow here"} if not self.asked and self.seconds > DEFAULT_S else {}),
                **({"leftOut": {top: len(names) for top, names in self.copies.left_out.items()}} if self.copies.left_out else {})}
