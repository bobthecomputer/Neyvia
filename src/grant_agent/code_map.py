"""Fresh, worktree-aware function locations for task-memory briefings.

No module manifest or T1 import is needed. ``CodeMap(root)`` and the module-level
``find_symbols`` / ``where`` refresh on every lookup. Results include episode_ids
when T1's episode_files table exists. All worktrees share the common-dir database;
the symbols represent the worktree of the most recent caller, never a mixture.
Python uses AST; JS/TS uses a comment/string-masked declaration scanner (not a
type checker); CL indexes P procedures and A action declarations/call names.
"""
from __future__ import annotations

import ast
import copy
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat as stat_module
import subprocess
import time
import threading
from collections import OrderedDict

from .project_privacy import read_plain
from .subprocess_utils import git_probe
from .state_recovery import database_address, in_order, use_wal
from .task_memory import EPISODES_DAMAGED, make_missing_tables

SOURCE_SUFFIXES = {".py", ".pyw", ".pyi", ".ts", ".tsx", ".mts", ".cts",
                   ".js", ".jsx", ".mjs", ".cjs", ".cl"}
_PRIVATE_PARTS = {".git", ".agent_control", ".codex", ".claude", ".venv", "venv",
                  ".neyvia", ".neyvia-worktrees",
                  "node_modules", "__pycache__", "dist", "build", "target"}
_PRIVATE_NAME = re.compile(r"(?:credentials?|secrets?)(?:[._-]|$)", re.I)
_TOKEN = re.compile(r"(?i)\b(?:sk-[a-z0-9_-]{8,}|gh[pousr]_[a-z0-9_]{12,}|"
                    r"github_pat_[a-z0-9_]+|AKIA[A-Z0-9]{16}|eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+)\b")
_ASSIGN_SECRET = re.compile(r"(?i)((?<![\w.-])(?=[\w.-]*(?:api[_-]?key|token|password|passwd|secret|authorization))[\w.-]+"
                            r"[\"']?\s*[:=]\s*)(?:[\"'][^\"'\n]*[\"']|[^\s,;)]+)")


def _clean(value: str, limit: int = 1000) -> str:
    # A minified declaration or doc can span megabytes. Bound before regex work.
    value = value[:max(4096, limit * 2)]
    value = _TOKEN.sub("[REDACTED]", value)
    value = re.sub(r"(?i)\bbearer\s+[^\s\"',;)]+", "Bearer [REDACTED]", value)
    return _ASSIGN_SECRET.sub(r"\1[REDACTED]", value)[:limit]


def _git(root: Path, *args: str) -> str:
    result = git_probe(root, *args, cached=args[0] == "rev-parse", timeout=15)
    if result.returncode:
        raise RuntimeError("Code map could not inspect the git repository")
    return result.stdout.strip()


def repository_identity(root: str | Path) -> tuple[Path, str, Path]:
    """Return checkout root, sha256(resolved common dir), default database path."""
    root = Path(_git(Path(root).resolve(), "rev-parse", "--show-toplevel")).resolve()
    common = Path(_git(root, "rev-parse", "--git-common-dir"))
    common = (root / common).resolve() if not common.is_absolute() else common.resolve()
    repo_id = hashlib.sha256(str(common).encode("utf-8")).hexdigest()
    from .task_memory import storage_directory
    return root, repo_id, storage_directory() / f"{repo_id}.sqlite3"


def _symbol(name, kind, start, end, signature, doc="") -> dict:
    return {"name": name, "kind": kind, "line_start": start, "line_end": end,
            "signature": _clean(signature), "doc": _clean(doc, 400)}


def _python_symbols(text: str) -> list[dict]:
    tree = ast.parse(text)
    symbols = []

    def visit(node, parents=()):
        scope = parents
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = (*parents, node.name)
            if isinstance(node, ast.ClassDef):
                signature = f"class {node.name}({', '.join(ast.unparse(b) for b in node.bases)})"
                kind = "class"
            else:
                args = copy.copy(node.args)
                # Defaults may be credentials. Their values do not help locate a function.
                args.defaults = [ast.Constant(Ellipsis) for _ in args.defaults]
                args.kw_defaults = [ast.Constant(Ellipsis) if d is not None else None for d in args.kw_defaults]
                signature = ("async " if isinstance(node, ast.AsyncFunctionDef) else "")
                signature += f"def {node.name}({ast.unparse(args)})"
                if node.returns:
                    signature += " -> " + ast.unparse(node.returns)
                kind = "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function"
            doc = (ast.get_docstring(node) or "").splitlines()
            symbols.append(_symbol(".".join(scope), kind,
                                   min([node.lineno, *(d.lineno for d in node.decorator_list)]),
                                   node.end_lineno or node.lineno, signature, doc[0] if doc else ""))
        for child in ast.iter_child_nodes(node):
            # Expressions contain no named def/class declarations. Avoid walking
            # millions of calls/literals in the repository just to find statements.
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                visit(child, scope)

    visit(tree)
    return symbols


def _mask_js(text: str) -> str:
    """Hide comments, strings, template contents and regex literals, keeping offsets."""
    tokens = re.compile(r'''//[^\r\n]*|/\*[\s\S]*?(?:\*/|$)|"(?:\\[\s\S]|[^"\\])*(?:"|$)|'(?:\\[\s\S]|[^'\\])*(?:'|$)|`(?:\\[\s\S]|[^`\\])*(?:`|$)|/(?![/*])''')
    chunks = []
    cursor = consumed = 0
    previous = ""
    while match := tokens.search(text, consumed):
        start, end = match.span()
        between = text[consumed:start].rstrip()
        if between:
            previous = between[-1]
        token = match[0]
        if token[0] in "'\"`":
            previous = "x"
        elif token == "/":
            if previous and previous not in "=(:,[!&|?{};" and not re.search(
                    r"\b(?:return|throw|yield)\s*$", text[max(0, start-20):start]):
                previous, consumed = "/", end
                continue
            in_class = False
            while end < len(text) and text[end] != "\n":
                if text[end] == "\\":
                    end += 2
                    continue
                if text[end] == "[":
                    in_class = True
                elif text[end] == "]":
                    in_class = False
                elif text[end] == "/" and not in_class:
                    end += 1
                    break
                end += 1
            previous = "x"
        chunks.extend((text[cursor:start], re.sub(r"[^\r\n]", " ", text[start:end])))
        cursor = consumed = end
    chunks.append(text[cursor:])
    return "".join(chunks)


def _js_symbols(text: str) -> list[dict]:
    masked = _mask_js(text)
    # Pair delimiters once: avoids quadratic scans on large generated source files.
    stack, pairs, brace_parent, equals_scope = [], {}, {}, {}
    current_brace = None
    for offset, char in enumerate(masked):
        if char in "({[":
            if char == "{":
                brace_parent[offset] = current_brace
                current_brace = offset
            stack.append((char, offset))
        elif char in ")}]" and stack and stack[-1][0] == {")": "(", "}": "{", "]": "["}[char]:
            _, start = stack.pop()
            pairs[start] = offset
            if char == "}":
                current_brace = brace_parent[start]
        elif char == "=":
            equals_scope[offset] = current_brace
    newlines = [m.start() for m in re.finditer("\n", text)]
    from bisect import bisect_right
    line = lambda offset: bisect_right(newlines, offset) + 1
    found = []

    def add(name, kind, start, header_end, body=None):
        end = pairs.get(body, header_end) if body is not None else header_end
        signature = " ".join(masked[start:min(header_end, start + 2000)].split())
        before = text[max(0, start - 2000):start]
        doc_match = re.search(r"/\*\*([^*]*(?:\*(?!/)[^*]*)*)\*/\s*(?:(?:export|default|async|declare|abstract)\s+)*$", before)
        docs = [s.strip().lstrip("*").strip() for s in doc_match[1].splitlines()] if doc_match else []
        doc = next((s for s in docs if s), "")
        found.append(_symbol(name, kind, line(start), line(end), signature, doc))

    def function_body(after_params):
        """Find the implementation after an optional TS return type/object type."""
        pos = after_params
        previous = ""
        while pos < len(masked):
            char = masked[pos]
            if char in ";=":
                return None, pos
            if char == "{":
                if previous in {":", "<", "|", "&", ",", "("} and pos in pairs:
                    pos = pairs[pos] + 1
                    previous = "}"
                    continue
                return pos, pos
            if char in "([" and pos in pairs:
                pos = pairs[pos] + 1
                previous = ")"
                continue
            if not char.isspace():
                previous = char
            pos += 1
        return None, max(after_params, len(masked) - 1)

    # Named declarations, including async/generators, interfaces and type aliases.
    declaration = re.compile(r"\b(function\s*\*?|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)")
    classes = []
    for match in declaration.finditer(masked):
        kind, name = match.group(1).strip(), match.group(2)
        if kind.startswith("function"):
            paren = masked.find("(", match.end())
            if paren in pairs:
                body, end = function_body(pairs[paren] + 1)
                add(name, "function", match.start(), end, body)
            continue
        body = masked.find("{", match.end())
        semi = masked.find(";", match.end())
        if kind == "type" or body < 0 or (semi >= 0 and semi < body):
            end = semi if semi >= 0 else masked.find("\n", match.end())
            add(name, kind, match.start(), end if end >= 0 else len(masked))
            continue
        add(name, kind, match.start(), body, body)
        if kind in {"class", "interface"}:
            classes.append((body, pairs.get(body, body), name))

    # Multiline, generic and typed arrow functions / function expressions.
    variable = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=;\n]+)?=\s*")
    bindings = [(m, m[1]) for m in variable.finditer(masked)]
    field = re.compile(r"(?:^|[;{}\n])[ \t]*(?:(?:public|private|protected|static|readonly)\s+)*"
                       r"([A-Za-z_$][\w$]*)\s*(?::[^=;\n]+)?=\s*", re.M)
    for match in field.finditer(masked):
        equals = masked.rfind("=", match.start(), match.end())
        owner = next((c for c in classes if c[0] == equals_scope.get(equals)), None)
        if owner:
            bindings.append((match, f"{owner[2]}.{match[1]}"))
    for match, name in bindings:
        start = match.end()
        declaration_start = match.start(1) if name != match[1] else match.start()
        function = re.compile(r"(?:async\s+)?function\b").match(masked, start)
        if function:
            paren = masked.find("(", start)
            if paren in pairs:
                body, end = function_body(pairs[paren] + 1)
                add(name, "function", declaration_start, end, body)
            continue
        # Only a function-shaped initializer can declare an arrow. Scanning
        # arbitrary values could steal an arrow from the next declaration.
        if not re.compile(r"(?:async\s*)?(?:\(|<|[A-Za-z_$][\w$]*\s*=>)").match(masked, start):
            continue
        arrow = -1
        # Follow balanced parameter/type brackets; '=' inside defaults isn't an arrow.
        pos = start
        async_prefix = re.compile(r"async\s*(?=[(<])").match(masked, pos)
        if async_prefix:
            pos = async_prefix.end()
        if pos < len(masked) and masked[pos] == "<":
            depth = 1
            pos += 1
            while pos < len(masked) and depth and pos < start + 2500:
                if masked[pos] == "<":
                    depth += 1
                elif masked[pos] == ">":
                    depth -= 1
                pos = pairs.get(pos, pos) + 1
            while pos < len(masked) and masked[pos].isspace():
                pos += 1
            if depth or pos >= len(masked) or masked[pos] != "(":
                continue
        while pos < len(masked) and pos < start + 2500:
            if masked.startswith("=>", pos):
                arrow = pos
                break
            if masked[pos] in ";,":
                arrow = -1
                break
            if masked[pos] in "([{":
                pos = pairs.get(pos, pos) + 1
            else:
                pos += 1
        else:
            arrow = -1
        if arrow >= 0:
            body = arrow + 2
            while body < len(masked) and masked[body].isspace():
                body += 1
            if body < len(masked) and masked[body] == "{":
                add(name, "function", declaration_start, body, body)
            else:
                end = body
                while end < len(masked) and masked[end] not in ";\n":
                    end = pairs.get(end, end) + 1
                add(name, "function", declaration_start, end)

    method = re.compile(r"(?:^|[;{}\n])[ \t]*(?:(?:public|private|protected|static|async|abstract|override|readonly|get|set)\s+)*"
                        r"([A-Za-z_$][\w$]*)\s*(?:<[^;{}]*?>\s*)?\(", re.M)
    for match in method.finditer(masked):
        name = match.group(1)
        if name in {"if", "for", "while", "switch", "catch", "function", "with"}:
            continue
        paren = match.end() - 1
        if paren not in pairs:
            continue
        owner = next((c for c in reversed(classes) if c[0] < match.start(1) < c[1]), None)
        if owner is None:
            continue
        body_start, _ = function_body(pairs[paren] + 1)
        if body_start is None:
            continue
        if owner and brace_parent.get(body_start) == owner[0]:
            start = match.start(1)
            add(f"{owner[2]}.{name}", "method", start, body_start, body_start)
    return list({(s["name"], s["line_start"], s["kind"]): s for s in found}.values())


def extract_symbols(path: str | Path, text: str) -> list[dict]:
    """Extract bounded symbol metadata; syntax errors propagate for refresh receipts."""
    suffix = Path(path).suffix.lower()
    if suffix in {".py", ".pyw", ".pyi"}:
        return _python_symbols(text)
    if suffix == ".cl":
        result = []
        for number, value in enumerate(text.splitlines(), 1):
            match = re.match(r"\s*(P|A)\s+([\w.$/-]+)", value)
            if match:
                # Procedure bodies contain action arguments; retain just the header.
                header = value.split("):", 1)[0] + ")" if "):" in value else value.split(" --", 1)[0]
                result.append(_symbol(match[2], "procedure" if match[1] == "P" else "action",
                                      number, number, header))
        return result
    return _js_symbols(text)


_FTS_SCHEMA = """CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
    repo_id UNINDEXED, path, name, signature, doc, tokenize='unicode61'
)"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS symbols (
    repo_id TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
    line_start INTEGER NOT NULL, line_end INTEGER NOT NULL, signature TEXT NOT NULL,
    doc TEXT NOT NULL, head_commit TEXT NOT NULL,
    UNIQUE(repo_id, path, name, kind, line_start)
);
CREATE INDEX IF NOT EXISTS symbols_repo_name ON symbols(repo_id, name);
""" + _FTS_SCHEMA + ";" + """
CREATE TABLE IF NOT EXISTS code_map_files (
    repo_id TEXT NOT NULL, path TEXT NOT NULL, workspace TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL, ctime_ns INTEGER NOT NULL, size INTEGER NOT NULL,
    digest TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', PRIMARY KEY(repo_id, path)
);
CREATE TABLE IF NOT EXISTS code_map_state (
    repo_id TEXT PRIMARY KEY, head_commit TEXT NOT NULL, version INTEGER NOT NULL
);
"""


_PATH_OBSERVATIONS = OrderedDict()
_PATH_LOCK = threading.RLock()


class CodeMap:
    def __init__(self, root: str | Path | None = None, *, db_path: str | Path | None = None):
        self.root, self.repo_id, default = repository_identity(root or Path.cwd())
        self.db_path = Path(db_path) if db_path is not None else default
        git_dir = self.root / ".git"
        if git_dir.is_file():
            git_dir = (self.root / read_plain(git_dir, follow=True).decode("utf-8").strip().removeprefix("gitdir: ")).resolve()
        self._git_dir = git_dir
        common_link = git_dir / "commondir"
        self._common_dir = (git_dir / read_plain(common_link, follow=True).decode("utf-8").strip()).resolve() if common_link.is_file() else git_dir
        self._path_cache = None
        self._watch_paths = []
        self._watch_state = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            use_wal(db)
            db.executescript(_SCHEMA)

    @in_order(lambda self: (self.db_path, self.root), EPISODES_DAMAGED, fill=make_missing_tables,
              after=lambda self: self.__init__(self.root, db_path=self.db_path))  # one file with task_memory
    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _watch_signature(self):
        def stamp(path):
            try:
                info = path.stat()
                return info.st_mtime_ns, info.st_ctime_ns, info.st_size
            except OSError:
                return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            return tuple(pool.map(stamp, self._watch_paths))

    def _source_paths(self):
        # Instances are short lived, but their directory/index observations are not.
        # Keep the existing early invalidation, shared per checkout, not per object.
        with _PATH_LOCK:
            key = str(self.root)
            cached = _PATH_OBSERVATIONS.get(key)
            if cached is not None:
                self._path_cache, self._watch_paths, self._watch_state = cached
            result = self._source_paths_observed()
            _PATH_OBSERVATIONS[key] = (self._path_cache, self._watch_paths, self._watch_state)
            _PATH_OBSERVATIONS.move_to_end(key)
            while len(_PATH_OBSERVATIONS) > 64:
                _PATH_OBSERVATIONS.popitem(last=False)
            return result

    def _source_paths_observed(self):
        """Avoid git's untracked walk when directory/index/ignore state is unchanged.

        Watch even empty directories, so a first source file there invalidates the
        list. Source contents still get fresh per-file metadata on every call.
        """
        if self._path_cache is None:
            watch = {self._git_dir / "index", self._git_dir / "config.worktree",
                     self._common_dir / "config", self._common_dir / "info" / "exclude"}
            changed_dirs = [self.root]
        else:
            current = self._watch_signature()
            if current == self._watch_state:
                return self._path_cache
            watch = set(self._watch_paths)
            changed_dirs = [p for p, a, b in zip(self._watch_paths, self._watch_state, current)
                            if a != b and p.is_relative_to(self.root) and p.is_dir()]
        for changed in changed_dirs:
            # A generated receipt changing does not warrant walking the entire
            # repository again. Only discover new directories below changed ones.
            pending = [changed]
            while pending:
                parent = pending.pop()
                watch.add(parent)
                try:
                    with os.scandir(parent) as entries:
                        for entry in entries:
                            if entry.name == ".gitignore":
                                watch.add(Path(entry.path))
                            if entry.name not in _PRIVATE_PARTS and not entry.name.endswith(".egg-info"):
                                if entry.is_dir(follow_symlinks=False) and not getattr(entry, "is_junction", lambda: False)():
                                    pending.append(Path(entry.path))
                except OSError:
                    pass
        self._watch_paths = sorted(watch)
        # Snapshot before enumeration: a concurrent creation invalidates next call.
        self._watch_state = self._watch_signature()
        self._path_cache = _git(self.root, "ls-files", "--cached", "--others", "--exclude-standard", "-z").split("\0")
        return self._path_cache

    def refresh(self, *, force: bool = False) -> dict:
        """Stat all visible source files; read/parse only changes. No stale error rows."""
        return self._refresh(force=force)[0]

    def _refresh(self, *, force=False, lookup=None):
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=2) as pool:
            head_future = pool.submit(_git, self.root, "rev-parse", "--verify", "HEAD")
            paths = self._source_paths()
            head = head_future.result()
        git_seconds = time.perf_counter() - started
        candidates = sorted({p for p in paths if Path(p).suffix.lower() in SOURCE_SUFFIXES
                             and not set(Path(p).parts).intersection(_PRIVATE_PARTS)
                             and not _PRIVATE_NAME.match(Path(p).name)})
        stats = {"files": 0, "indexed": 0, "reused": 0, "deleted": 0, "errors": [], "head_commit": head,
                 "read_seconds": 0.0, "parse_seconds": 0.0, "slow_files": []}
        # Windows scandir carries FindFirstFile metadata. Statting each Path
        # separately discards that cache and costs thousands of extra opens.
        directories = {}
        for path in candidates:
            parent, _, name = path.rpartition("/")
            directories.setdefault(parent, set()).add(name)

        def directory_stats(item):
            parent, names = item
            found = {}
            try:
                with os.scandir(self.root / parent) as entries:
                    for entry in entries:
                        if entry.name in names:
                            try:
                                info = entry.stat(follow_symlinks=False)
                                if stat_module.S_ISREG(info.st_mode):
                                    found[f"{parent}/{entry.name}" if parent else entry.name] = info
                            except OSError:
                                pass
            except OSError:
                pass
            return found

        snapshots = {}
        with ThreadPoolExecutor(max_workers=16) as pool:
            for found in pool.map(directory_stats, directories.items()):
                snapshots.update(found)
        with self._connect() as db:
            # Serialize refreshes, including callers in other worktrees, before reading state.
            db.execute("BEGIN IMMEDIATE")
            old = {r["path"]: dict(r) for r in db.execute("SELECT * FROM code_map_files WHERE repo_id=?", (self.repo_id,))}
            state = db.execute("SELECT * FROM code_map_state WHERE repo_id=?", (self.repo_id,)).fetchone()
            force = force or state is None or state["version"] != 1
            if force:
                # Rebuild FTS in one pass instead of thousands of delete queries.
                if not db.execute("SELECT 1 FROM symbols WHERE repo_id<>? LIMIT 1", (self.repo_id,)).fetchone():
                    # One database per repo: discard old postings atomically.
                    # Deleting them row by row leaves costly FTS tombstones.
                    db.execute("DROP TABLE symbols_fts")
                    db.execute(_FTS_SCHEMA)
                else:
                    db.execute("DELETE FROM symbols_fts WHERE rowid IN (SELECT rowid FROM symbols WHERE repo_id=?)", (self.repo_id,))
                db.execute("DELETE FROM symbols WHERE repo_id=?", (self.repo_id,))
            next_rowid = db.execute("SELECT coalesce(max(rowid),0)+1 FROM symbols").fetchone()[0]
            present = set()

            def scan(path):
                source = self.root / path
                stat = snapshots.get(path)
                if stat is None:
                    return path, None
                previous = old.get(path)
                metadata = (str(self.root), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
                if not force and previous and metadata == tuple(previous[k] for k in ("workspace", "mtime_ns", "ctime_ns", "size")):
                    return path, ("unchanged", metadata, previous["digest"], [], previous["error"])
                error, digest, symbols = "", "", []
                read_seconds = 0.0
                try:
                    reading = time.perf_counter()
                    data = source.read_bytes()
                    digest = hashlib.sha256(data).hexdigest()
                    read_seconds = time.perf_counter() - reading
                    if not force and previous and digest == previous["digest"]:
                        return path, ("reused", metadata, digest, [], previous["error"])
                    return path, ("indexed", metadata, digest, data, "", read_seconds, 0.0)
                except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError) as exc:
                    # Exception messages can contain source literals. Persist only the type/location.
                    error = type(exc).__name__ + (f":line {exc.lineno}" if isinstance(exc, SyntaxError) else "")
                return path, ("indexed", metadata, digest, b"", error, read_seconds, 0.0)

            # Bound disk concurrency: cold Windows opens dominate serial full scans.
            # SQLite writes stay on this thread and in one atomic transaction.
            with ThreadPoolExecutor(max_workers=16, thread_name_prefix="code-map") as pool:
                def reads():
                    for start in range(0, len(candidates), 128):
                        # Finish each bounded read batch before CPU parsing so
                        # disk threads do not contend with the AST scanner's GIL.
                        yield from list(pool.map(scan, candidates[start:start + 128]))

                for path, scanned in reads():
                    if scanned is None:
                        continue
                    present.add(path)
                    stats["files"] += 1
                    status, metadata, digest, symbols, error = scanned[:5]
                    if status == "indexed" and not error:
                        parsing = time.perf_counter()
                        try:
                            symbols = extract_symbols(path, symbols.decode("utf-8-sig"))
                        except (UnicodeError, SyntaxError, ValueError, RecursionError) as exc:
                            symbols = []
                            error = type(exc).__name__ + (f":line {exc.lineno}" if isinstance(exc, SyntaxError) else "")
                        parse_seconds = time.perf_counter() - parsing
                        stats["parse_seconds"] += parse_seconds
                        if parse_seconds > 1:
                            stats["slow_files"].append({"path": path, "seconds": round(parse_seconds, 3)})
                    if len(scanned) > 5:
                        stats["read_seconds"] += scanned[5]
                        stats["parse_seconds"] += scanned[6]
                        if scanned[6] > 1:
                            stats["slow_files"].append({"path": path, "seconds": round(scanned[6], 3)})
                    if error:
                        stats["errors"].append({"path": path, "error": error})
                    if status == "unchanged":
                        continue
                    stats[status] += 1
                    if status == "reused":
                        db.execute("UPDATE code_map_files SET workspace=?,mtime_ns=?,ctime_ns=?,size=? WHERE repo_id=? AND path=?",
                                   (*metadata, self.repo_id, path))
                        continue
                    if not force and path in old:
                        self._remove(db, path)
                    rows = [(next_rowid + i, self.repo_id, path,
                             *(symbol[k] for k in ("name", "kind", "line_start", "line_end", "signature", "doc")), head)
                            for i, symbol in enumerate(symbols)]
                    db.executemany("INSERT INTO symbols(rowid,repo_id,path,name,kind,line_start,line_end,signature,doc,head_commit) VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
                    db.executemany("INSERT INTO symbols_fts(rowid,repo_id,path,name,signature,doc) VALUES(?,?,?,?,?,?)",
                                   [(r[0], self.repo_id, path, s["name"] + " " + re.sub(r"([a-z])([A-Z])", r"\1 \2", s["name"]), s["signature"], s["doc"])
                                    for r, s in zip(rows, symbols)])
                    next_rowid += len(rows)
                    db.execute("INSERT OR REPLACE INTO code_map_files VALUES(?,?,?,?,?,?,?,?)",
                               (self.repo_id, path, *metadata, digest, error))
            for path in old.keys() - present:
                self._remove(db, path)
                db.execute("DELETE FROM code_map_files WHERE repo_id=? AND path=?", (self.repo_id, path))
                stats["deleted"] += 1
            if not state or head != state["head_commit"]:
                db.execute("UPDATE symbols SET head_commit=? WHERE repo_id=?", (head, self.repo_id))
            db.execute("INSERT OR REPLACE INTO code_map_state VALUES(?,?,1)", (self.repo_id, head))
            stats["symbols"] = db.execute("SELECT count(*) FROM symbols WHERE repo_id=?", (self.repo_id,)).fetchone()[0]
            # Query before releasing the write transaction: another worktree
            # cannot replace this caller's locations between refresh and lookup.
            result = lookup(db) if lookup is not None else None
        stats["seconds"] = round(time.perf_counter() - started, 4)
        stats["git_seconds"] = round(git_seconds, 4)
        stats["read_seconds"] = round(stats["read_seconds"], 4)
        stats["parse_seconds"] = round(stats["parse_seconds"], 4)
        self.last_refresh = stats
        return stats, result

    def _remove(self, db, path):
        db.execute("DELETE FROM symbols_fts WHERE rowid IN (SELECT rowid FROM symbols WHERE repo_id=? AND path=?)", (self.repo_id, path))
        db.execute("DELETE FROM symbols WHERE repo_id=? AND path=?", (self.repo_id, path))

    def _results(self, db, rows) -> list[dict]:
        linked = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='episode_files'").fetchone()
        results = []
        for row in rows:
            result = dict(row)
            result["location"] = f'{result["path"]}:{result["line_start"]}'
            result["episode_ids"] = []
            if linked:
                leaf = result["name"].split(".")[-1]
                result["episode_ids"] = [r[0] for r in db.execute(
                    "SELECT DISTINCT episode_id FROM episode_files WHERE path=? AND "
                    "(symbols IS NULL OR symbols='' OR symbols='[]' OR EXISTS "
                    "(SELECT 1 FROM json_each(CASE WHEN json_valid(symbols) THEN symbols ELSE '[]' END) "
                    "WHERE value IN (?,?))) ORDER BY episode_id DESC LIMIT 20",
                    (result["path"], result["name"], leaf))]
            results.append(result)
        return results

    def find_symbols(self, query: str, limit: int = 20, *, refresh=True) -> list[dict]:
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.lower(), re.UNICODE)))[:24]
        if not terms or limit <= 0:
            if refresh:
                self.refresh()
            return []
        expression = " OR ".join('"' + t + '"*' for t in terms)

        def lookup(db):
            rows = db.execute(
                "SELECT s.*, bm25(symbols_fts,0,2,8,1,1) AS score FROM symbols_fts "
                "JOIN symbols s ON s.rowid=symbols_fts.rowid WHERE symbols_fts MATCH ? AND s.repo_id=? "
                "ORDER BY score, s.path, s.line_start LIMIT ?", (expression, self.repo_id, min(limit, 200))).fetchall()
            return self._results(db, rows)
        if refresh:
            return self._refresh(lookup=lookup)[1]
        with self._connect() as db:
            return lookup(db)

    def where(self, name: str, limit: int = 50) -> list[dict]:
        """Exact qualified name or leaf; return every matching location up to limit."""
        if not name or limit <= 0:
            self.refresh()
            return []

        def lookup(db):
            rows = db.execute("SELECT * FROM symbols WHERE repo_id=? AND (name=? OR name LIKE ? ESCAPE '\\') "
                              "ORDER BY path,line_start LIMIT ?",
                              (self.repo_id, name, "%." + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"), min(limit, 200))).fetchall()
            return self._results(db, rows)
        return self._refresh(lookup=lookup)[1]


@lru_cache(maxsize=8)
def _default_index(root: str) -> CodeMap:
    return CodeMap(root)


def find_symbols(query: str, limit: int = 20, *, root: str | Path | None = None, refresh=True) -> list[dict]:
    if refresh:
        return _default_index(str(Path(root or Path.cwd()).resolve())).find_symbols(query, limit)
    # The turn path must never create schemas, run git refreshes or walk the checkout.
    from contextlib import closing
    from .task_memory import database_path, repo_identity
    path = database_path(root)
    if not path.is_file():
        return []
    terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.lower())))[:24]
    if not terms or limit <= 0:
        return []
    expression = ' OR '.join('"' + term + '"*' for term in terms)
    try:
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=.05)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT s.*, bm25(symbols_fts,0,2,8,1,1) AS score FROM symbols_fts "
                              "JOIN symbols s ON s.rowid=symbols_fts.rowid WHERE symbols_fts MATCH ? AND s.repo_id=? "
                              "ORDER BY score,s.path,s.line_start LIMIT ?", (expression, repo_identity(root)[1], min(limit, 200)))
            return [{**dict(r), 'location': f"{r['path']}:{r['line_start']}"} for r in rows]
    except sqlite3.Error:
        return []


def where(name: str, *, root: str | Path | None = None, limit: int = 50) -> list[dict]:
    return _default_index(str(Path(root or Path.cwd()).resolve())).where(name, limit)
