from __future__ import annotations

import base64
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path, PureWindowsPath

try:
    from .text_encoding import shown
except ImportError:  # the search worker runs this file as a script
    from text_encoding import shown
if __package__:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
else:  # The bounded regex worker is also launched by this file's path.
    from subprocess_utils import hidden_windows_subprocess_kwargs


EXCLUDED_DIRS = {
    ".git",
    ".agent_control",
    ".agent_runs",
    ".agent_runs_test",
    "__pycache__",
    ".venv",
    "venv",
}
# Generated or downloaded trees are never entered: a Rust ``target`` folder or
# ``node_modules`` can hold gigabytes of build output and packages, and reading
# them made one search take many minutes while the agent waited on it.
GENERATED_DIRS = {
    "node_modules",
    "target",
    "site-packages",
    ".next",
    ".nuxt",
    ".turbo",
    ".gradle",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
}
MAX_FILE_BYTES = 4 * 1024 * 1024
DEFAULT_TIME_BUDGET_SECONDS = 30.0


@dataclass
class SearchMatch:
    path: str
    line: int
    snippet: str


def _glob_matches(relative: str, pattern: str) -> bool:
    """Path.glob semantics: only ** crosses directories; **/ can be empty."""
    parts, patterns = tuple(relative.split("/")), tuple(pattern.split("/"))

    @lru_cache(maxsize=None)
    def match(i: int, j: int) -> bool:
        if j == len(patterns):
            return i == len(parts)
        if patterns[j] == "**":
            return match(i, j + 1) or (i < len(parts) and match(i + 1, j))
        return i < len(parts) and fnmatch.fnmatch(parts[i], patterns[j]) and match(i + 1, j + 1)

    return match(0, 0)


def _linked(path: Path) -> bool:
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _rg_native(rg, root, query, glob, case_sensitive, max_results, report, expired, deadline, add, confined):
    """Walk and search in one ripgrep process. Returns None when it answered, else why the Python walk must answer.

    os.walk alone took 20 s on a 50,000-file workspace, so every search there ran out of its budget with no
    result (21 Oct: native lanes' searches timed out at 20-30 s); ripgrep walks it in parallel in 1-2 s. The policy
    is the walk's: hidden and ignored files are searched, links and junctions are not followed, excluded and
    generated folders, binary files and files over MAX_FILE_BYTES are skipped, and every match is checked against
    the exact include glob and the root before it is reported."""
    parts = glob.split("/")
    start = root
    depth = 0
    while depth < len(parts) - 1 and not any(char in parts[depth] for char in "*?["):
        start = start / parts[depth]
        if parts[depth] in EXCLUDED_DIRS or parts[depth] in GENERATED_DIRS or not start.is_dir() or _linked(start):
            report.update(engine="rg", walker="rg")
            return None  # the walk never enters it, so nothing can match
        depth += 1
    rest = parts[depth:]
    command = [rg, "--json", "--no-config", "--no-ignore", "--hidden", "--color=never",
               "--max-filesize", str(MAX_FILE_BYTES),
               # An empty query lists files: one row (the first line) per file whose path matches the glob.
               "--max-count", "1" if query == "" else str(max_results)]
    for name in sorted(EXCLUDED_DIRS | GENERATED_DIRS):
        command += ["--glob", "!" + name + "/"]
    if len(rest) == 2 and rest[0] == "**" and rest[1] != "**" and rest[1] != "*":
        command += ["--glob", rest[1]]  # a slash-free ripgrep glob matches the file name at any depth, as **/name does
    elif len(rest) == 1:
        command += ["--max-depth", "1", "--glob", rest[0]]
    if not case_sensitive:
        command.append("--ignore-case")
    # An explicit path: with none, ripgrep searches a piped stdin instead of the folder.
    command += ["--", query, start.relative_to(root).as_posix() if start != root else "."]
    report.update(engine="rg", walker="rg")
    try:
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, cwd=root,
                                       **hidden_windows_subprocess_kwargs())
            timer = None
            if deadline is not None:
                timer = threading.Timer(max(0, deadline - time.monotonic()), process.kill)
                timer.daemon = True
                timer.start()
            try:
                assert process.stdout is not None
                for raw in process.stdout:
                    if expired():
                        return None
                    event = json.loads(raw)
                    if event["type"] == "summary":
                        report["filesConsidered"] = int(event["data"].get("stats", {}).get("searches", 0))
                    if event["type"] != "match":
                        continue
                    data = event["data"]
                    text = data["path"].get("text")
                    if text is None:
                        continue
                    path = root / text
                    relative = path.relative_to(root)
                    if set(relative.parts[:-1]) & (EXCLUDED_DIRS | GENERATED_DIRS) or not _glob_matches(relative.as_posix(), glob) \
                            or not confined(path):
                        continue
                    line = data["lines"].get("text")
                    if line is None:
                        line = shown(base64.b64decode(data["lines"]["bytes"]))
                    if add(path, data["line_number"], line):
                        return None
                code = process.wait()
            finally:
                if timer:
                    timer.cancel()
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdout.close()
            if expired():
                return None
            errors.seek(0)
            detail = errors.read(2000).decode("utf-8", errors="replace").strip()
    except OSError as exc:
        return "ripgrep launch failed: " + str(exc)
    if code in (0, 1):
        return None
    if "regex" in detail.lower() or not report["matches"] and not report["filesConsidered"]:
        return "ripgrep rejected search: " + detail
    # Exit 2 with results: some files could not be read (locked or denied); the rest were searched.
    report["skipped"]["unreadable"] += max(1, detail.count("\n") + 1)
    return None


def search_workspace_detailed(
    root: Path,
    query: str,
    include_glob: str = "**/*",
    max_results: int = 25,
    case_sensitive: bool = False,
    time_budget: float | None = DEFAULT_TIME_BUDGET_SECONDS,
    *,
    engine: str = "auto",
) -> dict:
    """Bounded regex search with observable engine, limits, and fallback reason.

    The include glob is workspace-relative. Linked files/directories, generated
    trees, binary files and files over 4 MiB are excluded in both engines.
    Python validates regex syntax; rg-rejected expressions fall back to Python.
    Local-only mode uses an in-process engine before any child launch, with
    timed regex from the optional CL dependency or stdlib literal matching.
    Reaching the result limit conservatively reports incomplete coverage.
    """
    if engine not in {"auto", "rg", "python"}:
        raise ValueError("Search engine must be auto, rg or python.")
    if max_results < 1:
        raise ValueError("max_results must be positive.")
    max_results = min(max_results, 200)
    flags = 0 if case_sensitive else re.IGNORECASE
    re.compile(query, flags=flags)
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("Search root must be an existing directory.")
    glob = (include_glob or "**/*").replace("\\", "/")
    if PureWindowsPath(glob).drive or glob.startswith("/") or ".." in glob.split("/"):
        raise ValueError("Search includeGlob must stay inside the workspace root.")
    glob = "/".join(part for part in glob.split("/") if part and part != ".") or "**/*"
    deadline = time.monotonic() + max(0, time_budget) if time_budget is not None else None
    report = {"matches": [], "count": 0, "complete": True, "engine": "python",
              "truncated": False, "timedOut": False, "fallbackReason": None,
              "filesConsidered": 0, "skipped": {"links": 0, "oversized": 0, "binary": 0, "unreadable": 0}}
    from .local_network_policy import enabled
    local_only = enabled()

    def expired() -> bool:
        if deadline is not None and time.monotonic() >= deadline:
            report.update(complete=False, timedOut=True)
            return True
        return False

    enough = threading.Event()  # the worker has every match it was asked for

    def confined(path: Path) -> bool:
        return not _linked(path) and path.resolve().is_relative_to(root)

    def finish() -> dict:
        report["count"] = len(report["matches"])
        from .proofs_d_ui_planning import check_search
        check_search(root, report, glob, max_results)
        return report

    def add(path: Path, line: int, text: str) -> bool:
        report["matches"].append(asdict(SearchMatch(str(path.relative_to(root)), line, text.strip()[:2000])))
        if len(report["matches"]) >= max_results:
            report.update(complete=False, truncated=True)
            return True
        return False

    if engine != "python" and not local_only and (native := shutil.which("rg")):
        reason = _rg_native(native, root, query, glob, case_sensitive, max_results, report, expired, deadline, add, confined)
        if reason is None:
            return finish()
        # Unreadable regex or launch failure: the Python walk answers, as before.
        report.update(fallbackReason=reason, matches=[], complete=True, truncated=False, walker="python")
        engine = "python"

    def walk():
        """Files the glob names, one at a time while the folders are still being read, so whatever the time allows is
        searched. Listing everything first spent the whole budget of a big project and searched nothing.

        Start at root rather than the glob's fixed prefix: a fixed prefix can be a junction or traverse a generated tree
        before the walk has a chance to prune it. Links are never entered, so every file is inside the root."""
        folders = [""]
        while folders:
            folder = folders.pop()
            if enough.is_set() or expired():
                return
            try:
                with os.scandir(root / folder) as listing:
                    entries = sorted(listing, key=lambda entry: entry.name)
            except OSError:
                report["skipped"]["unreadable"] += 1
                continue
            inside = []
            for entry in entries:
                if enough.is_set() or expired():
                    return
                name = folder + entry.name
                linked = entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()
                try:
                    is_folder = entry.is_dir()
                except OSError:
                    is_folder = False
                if is_folder:
                    if entry.name in EXCLUDED_DIRS or entry.name in GENERATED_DIRS:
                        continue
                    if linked:
                        report["skipped"]["links"] += 1
                    else:
                        inside.append(name + "/")
                elif _glob_matches(name, glob):
                    if linked:
                        report["skipped"]["links"] += 1
                    elif entry.is_file(follow_symlinks=False):
                        yield root / name
                    else:
                        report["skipped"]["unreadable"] += 1  # a pipe or a socket: opening one may never return
            folders += reversed(inside)

    if local_only:
        # Choose the permitted path before rg or the isolated fallback can hit
        # the child-process guard. The existing CL dependency provides a real
        # regex timeout in this process; literal search needs no dependency.
        report.update(engine="python-inprocess", fallbackReason="Local-only mode uses in-process search")
        try:
            import regex
        except ImportError:
            if any(char in query for char in r".^$*+?{}[]\|()"):
                raise ValueError("Local-only regular-expression search requires the optional 'cl' dependency (regex); use a literal query meanwhile.")
            pattern = re.compile(query, flags)
            timed_regex = False
        else:
            pattern = regex.compile(query, flags | regex.VERSION0)
            timed_regex = True
        folders: dict[Path, bool] = {}
        for path in walk():
            raw = _searchable(path, root, report["skipped"], folders)
            if raw is None:
                continue
            report["filesConsidered"] += 1
            for number, line in enumerate(shown(raw).splitlines(), 1):
                if expired():
                    return finish()
                try:
                    # Never let a pathological expression hold the backend's
                    # GIL indefinitely, even with an unlimited traversal budget.
                    if timed_regex:
                        remaining = max(.001, deadline - time.monotonic()) if deadline else .05
                        matched = pattern.search(line, timeout=min(.05, remaining))
                    else:
                        matched = pattern.search(line)
                except TimeoutError:
                    report.update(complete=False, timedOut=True)
                    return finish()
                if matched and add(path, number, line):
                    return finish()
        return finish()
    if engine != "python":
        report["fallbackReason"] = "ripgrep executable unavailable"
    _search_in_worker(walk(), {"root": str(root), "query": query, "flags": flags, "maxResults": max_results}, report, enough, expired, deadline)
    return finish()


def _search_in_worker(paths, asked: dict, report: dict, enough: threading.Event, expired, deadline: float | None) -> None:
    """Python regex can catastrophically backtrack. Isolating the fallback makes its deadline enforceable even while the
    regex engine holds the GIL. The worker gets every path as soon as the walk finds it and answers each match at once,
    so what was found when the time ends is kept."""
    first = next(paths, None)
    if first is None:
        return
    command = [sys.executable, str(Path(__file__).resolve()), "--search-worker"]
    counts: dict = {}
    stopped = threading.Event()

    def stop() -> None:
        stopped.set()
        process.kill()

    def listen() -> None:
        for raw in process.stdout:
            try:
                row = json.loads(raw)
            except ValueError:
                return  # cut off when the worker was stopped
            if "path" in row:
                report["matches"].append(row)
            else:
                counts.update(row)
                if row["truncated"]:
                    enough.set()
                if row["done"]:
                    return

    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, **hidden_windows_subprocess_kwargs())
        reader = threading.Thread(target=listen, name="search-worker", daemon=True)
        reader.start()
        timer = None
        if deadline is not None:
            timer = threading.Timer(max(0, deadline - time.monotonic()), stop)
            timer.daemon = True
            timer.start()
        try:
            process.stdin.write(json.dumps(asked).encode() + b"\n" + json.dumps(str(first)).encode() + b"\n")
            process.stdin.flush()
            sent = time.monotonic()
            for path in paths:
                process.stdin.write(json.dumps(str(path)).encode() + b"\n")
                if time.monotonic() - sent > 0.1:
                    process.stdin.flush()
                    sent = time.monotonic()
        except OSError:
            pass  # the worker has every match it was asked for, or its time is over
        except BaseException:
            process.kill()
            raise
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            process.wait()
            if timer:
                timer.cancel()
            reader.join(10)
            if not reader.is_alive():
                process.stdout.close()
        report["filesConsidered"] = counts.get("searched", 0)
        for key, value in counts.get("skipped", {}).items():
            report["skipped"][key] += value
        if counts.get("done"):
            if counts["truncated"]:
                report.update(complete=False, truncated=True)
        elif stopped.is_set() or expired():
            report.update(complete=False, timedOut=True)
        else:
            errors.seek(0)
            raise subprocess.CalledProcessError(process.returncode, command, stderr=errors.read(2000).decode("utf-8", errors="replace"))


def search_workspace_bounded(
    root: Path, query: str, include_glob: str = "**/*", max_results: int = 25,
    case_sensitive: bool = False, time_budget: float | None = DEFAULT_TIME_BUDGET_SECONDS,
) -> tuple[list[dict], bool]:
    """Compatibility API; False now also means the result limit stopped coverage."""
    result = search_workspace_detailed(root, query, include_glob, max_results, case_sensitive, time_budget)
    return result["matches"], result["complete"]


def search_workspace(
    root: Path,
    query: str,
    include_glob: str = "**/*",
    max_results: int = 25,
    case_sensitive: bool = False,
    time_budget: float | None = DEFAULT_TIME_BUDGET_SECONDS,
) -> list[dict]:
    rows, _ = search_workspace_bounded(root, query, include_glob, max_results, case_sensitive, time_budget)
    return rows


def _searchable(path: Path, root: Path, skipped: dict[str, int], folders: dict[Path, bool]) -> bytes | None:
    """The bytes of a file to search, or None with the reason counted. ``folders`` remembers which folders are inside."""
    try:
        inside = folders.get(path.parent)
        if inside is None:
            inside = folders[path.parent] = path.parent.resolve().is_relative_to(root)
        info = path.lstat()
        if not inside or stat.S_ISLNK(info.st_mode):
            skipped["links"] += 1
            return None
        if info.st_size > MAX_FILE_BYTES:
            skipped["oversized"] += 1
            return None
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
    except OSError:
        skipped["unreadable"] += 1
        return None
    if len(raw) > MAX_FILE_BYTES or (b"\x00" in raw and not raw.startswith((b"\xff\xfe", b"\xfe\xff"))):  # UTF-16 text has NULs
        skipped["oversized" if len(raw) > MAX_FILE_BYTES else "binary"] += 1
        return None
    return raw


def _python_search_worker(lines, answer) -> None:
    """``lines``: what is asked, then one path after another. Answers each match, and how far it is a few times a second."""
    asked = json.loads(next(lines))
    root, pattern = Path(asked["root"]).resolve(), re.compile(asked["query"], asked["flags"])
    counts = {"done": False, "truncated": False, "searched": 0, "skipped": {"links": 0, "oversized": 0, "binary": 0, "unreadable": 0}}
    folders: dict[Path, bool] = {}
    found, told = 0, time.monotonic()
    for line in lines:
        path = Path(json.loads(line))
        raw = _searchable(path, root, counts["skipped"], folders)
        if raw is None:
            continue
        counts["searched"] += 1
        for number, text in enumerate(shown(raw).splitlines(), 1):
            if pattern.search(text):
                answer(asdict(SearchMatch(str(path.relative_to(root)), number, text.strip()[:2000])))
                found += 1
                if found >= asked["maxResults"]:
                    answer({**counts, "done": True, "truncated": True})
                    return
                if not asked["query"]:
                    break  # an empty query lists files: one row per file
        if time.monotonic() - told > 0.25:
            answer(counts)
            told = time.monotonic()
    answer({**counts, "done": True})


if __name__ == "__main__" and sys.argv[1:] == ["--search-worker"]:
    _python_search_worker(iter(sys.stdin.buffer), lambda row: print(json.dumps(row), flush=True))
