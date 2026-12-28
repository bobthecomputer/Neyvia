"""The change itself: what the files held before, what they hold now, and the separate pieces in between.

A piece (``Unit``) is the smallest part of the change that can be taken out and still leave files a program can load.
``Change.state(off)`` gives the exact bytes of every changed file with some pieces taken out, so a copy can be put in
any state by writing those files. Line endings alone are never a change: a file rewritten with other line endings
keeps its new ones when a piece is taken out.
"""
from __future__ import annotations

import ast
import difflib
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .copies import Project, ProveError, git

TEXT_LIMIT = 2_000_000
FILE_LIMIT = 120
SPLIT_LINES = 4  # an added block longer than this is split where its top-level parts end
PYTHON = {".py", ".pyw"}
SCRIPT = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}
BRACES = SCRIPT | {".rs", ".go", ".java", ".kt", ".cs", ".c", ".h", ".cc", ".cpp", ".hpp", ".php", ".swift", ".scala", ".dart", ".css", ".scss", ".json"}
HASH = PYTHON | {".rb", ".sh", ".pl", ".pm", ".r", ".yaml", ".yml", ".toml", ".ps1", ".jl", ".ex", ".exs", ".gd"}
DOCS = re.compile(r"\.(?:md|mdx|markdown|txt|rst|adoc|png|jpe?g|gif|webp|ico|svg|pdf|mp[34]|wav|ogg|woff2?)$|(?:^|/)(?:LICENSE|NOTICE|AUTHORS|CHANGELOG)[^/]*$", re.I)
LOCKS = re.compile(r"(?:^|/)(?:package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|poetry\.lock|uv\.lock|Pipfile\.lock|Cargo\.lock|go\.sum|composer\.lock|Gemfile\.lock)$", re.I)
TESTS = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|e2e|cypress)/|(?:^|/)(?:test_[^/]+|[^/]+_test|[^/]+_spec|conftest|proofs?_[^/]+|[^/]+_contracts)\.\w+$|\.(?:test|spec)\.\w+$", re.I)
CHECK_NAME = re.compile(r"(?:^|[/_.-])(?:test|check|verify|proof|proofs|spec|smoke|contracts?)(?=[/_.-]|\d|$)", re.I)


@dataclass
class Unit:
    id: int
    path: str
    kind: str                 # edit | delete | rename | binary
    start: int = 0            # first line in the file as it is now; for removed lines, where they were
    end: int = -1
    before: list[str] = field(default_factory=list)
    after: list[str] = field(default_factory=list)
    role: str = "code"        # code | check | words | lock: only code is ever taken out to question a check
    owner: str = ""           # the function or class it sits in
    spans: list[tuple[int, int, int, int]] = field(default_factory=list)  # (before from, to, after from, to)

    def trim(self) -> None:
        """Point at the lines that say something, not at the blank ones around them."""
        while self.after and self.end > self.start and len(self.spans) == 1 and not self.after[-1].strip():
            self.after.pop()
            self.end -= 1
        while self.after and self.end > self.start and len(self.spans) == 1 and not self.after[0].strip():
            self.after.pop(0)
            self.start += 1

    @property
    def where(self) -> str:
        if self.kind == "delete":
            return f"{self.path} (deleted)"
        if self.kind == "rename":
            return f"{self.path} (renamed)"
        if self.kind == "binary":
            return f"{self.path} (not text)"
        if self.end < self.start:
            return f"{self.path} {self.start} (lines removed)"
        return f"{self.path} {self.start}" + (f"-{self.end}" if self.end > self.start else "")

    @property
    def size(self) -> int:
        return len(self.before) + len(self.after)


def _lines(data: bytes) -> list[bytes]:
    return data.splitlines(keepends=True) if b"\r" not in data.replace(b"\r\n", b"") else re.findall(rb"[^\n]*\n|[^\n]+$", data)


def _bare(line: bytes) -> bytes:
    return line.rstrip(b"\r\n")


def _is_text(data: bytes | None) -> bool:
    return data is None or (len(data) <= TEXT_LIMIT and b"\0" not in data[:8000])


_HASH_TOKENS = re.compile(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|#[^\n]*')
_SLASH_TOKENS = re.compile(r'/\*[\s\S]*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`')


def mask(text: str, suffix: str, *, strings: bool = True) -> str:
    """``text`` with comments (and strings) blanked: same length, same lines."""
    tokens = _HASH_TOKENS if suffix in HASH else _SLASH_TOKENS
    return tokens.sub(lambda m: re.sub(r"[^\n]", " ", m[0]) if strings or m[0][0] in "#/" else m[0], text)


def _unmatched(text: str) -> str:
    """The brackets of masked text that find no partner in it: "" for a balanced piece."""
    stack, pairs = [], {")": "(", "]": "[", "}": "{"}
    for char in re.findall(r"[()\[\]{}]", text):
        if char in pairs and stack and stack[-1] == pairs[char]:
            stack.pop()
        else:
            stack.append(char)
    return "".join(stack)


def loads(path: str, data: bytes | None) -> bool:
    """Whether the file can still be read by its language, as far as that is cheap to know."""
    suffix = Path(path).suffix.lower()
    if data is None or (suffix not in PYTHON and suffix not in BRACES):
        return True
    text = data.decode("utf-8", "replace")
    if suffix in PYTHON:
        try:
            ast.parse(text)
            return True
        except (SyntaxError, ValueError):
            return False
    return not _unmatched(mask(text, suffix))


class FileChange:
    def __init__(self, path: str, before: bytes | None, after: bytes | None, old_path: str | None = None):
        self.path, self.before, self.after = path, before, after
        self.old_path = old_path if old_path != path else None
        self.suffix = Path(path).suffix.lower()
        self.units: list[Unit] = []
        self.text = _is_text(before) and _is_text(after)
        self._before = _lines(before or b"") if self.text else []
        self._after = _lines(after or b"") if self.text else []
        # Lines put back take the file's present line ending.
        self._eol = b"\r\n" if (after or before or b"").count(b"\r\n") * 2 > (after or before or b"").count(b"\n") else b"\n"

    def spans(self) -> list[tuple[int, int, int, int]]:
        old, new = [_bare(x) for x in self._before], [_bare(x) for x in self._after]
        head = 0
        while head < min(len(old), len(new)) and old[head] == new[head]:
            head += 1
        tail = 0
        while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
            tail += 1
        middle_old, middle_new = old[head:len(old) - tail], new[head:len(new) - tail]
        if not middle_old and not middle_new:
            return []
        matcher = difflib.SequenceMatcher(None, middle_old, middle_new, autojunk=len(middle_old) * len(middle_new) > 4_000_000)
        return [(a + head, b + head, c + head, d + head) for tag, a, b, c, d in matcher.get_opcodes() if tag != "equal"]

    def content(self, off: set[int]) -> bytes | None:
        """This file's bytes with the units in ``off`` taken out (None: the file is not there)."""
        if not self.units:
            return self.after
        if self.units[0].kind in {"delete", "binary"}:
            return self.before if self.units[0].id in off else self.after
        edits = [unit for unit in self.units if unit.kind == "edit"]
        if self.before is None and all(unit.id in off for unit in edits):
            return None
        out, at = [], 0
        spans = sorted((span for unit in edits if unit.id in off for span in unit.spans), key=lambda span: (span[2], span[3]))
        for a, b, c, d in spans:
            out += self._after[at:c]
            out += [_bare(line) + self._eol for line in self._before[a:b]]
            at = d
        out += self._after[at:]
        return b"".join(out)

    def blocks(self, start: int, end: int) -> list[tuple[int, int]]:
        """Added lines ``start:end`` split where a top-level part ends, so one unneeded function is seen on its own."""
        if end - start <= SPLIT_LINES:
            return [(start, end)]
        text = mask(b"".join(self._after[:end]).decode("utf-8", "replace"), self.suffix).split("\n")
        depth = sum(line.count(c) for line in text[:start] for c in "([{") - sum(line.count(c) for line in text[:start] for c in ")]}")
        base = min((len(line) - len(line.lstrip()) for line in text[start:end] if line.strip()), default=0)
        cuts, floor, blank = [start], depth, False
        for index in range(start, end):
            line = text[index] if index < len(text) else ""
            if not line.strip() and not _bare(self._after[index]).strip():
                blank = True
                continue
            if blank and depth <= floor and len(line) - len(line.lstrip()) <= base and index > cuts[-1] and line.strip()[:1] not in {")", "]", "}"}:
                cuts.append(index)
            blank = False
            depth += sum(line.count(c) for c in "([{") - sum(line.count(c) for c in ")]}")
        return list(zip(cuts, cuts[1:] + [end]))


def _owners(text: str, suffix: str) -> list[tuple[int, int, str]]:
    """(first line, last line, name) of every function and class, outermost first. Lines count from 1."""
    if suffix in PYTHON:
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return []
        found = []

        def visit(node, prefix):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                    found.append((first, child.end_lineno or child.lineno, prefix + child.name))
                    visit(child, prefix + child.name + ("." if isinstance(child, ast.ClassDef) else ".<locals>."))
                else:
                    visit(child, prefix)
        visit(tree, "")
        return sorted(found, key=lambda row: (row[0], -row[1]))
    if suffix not in BRACES or suffix in {".css", ".scss", ".json"}:
        return []
    plain, found = mask(text, suffix), []
    heads = re.compile(r"^[ \t]*(?:(?:export|default|async|public|private|protected|static|pub(?:\([^)]*\))?|final|override|unsafe|const|virtual|inline)\s+)*"
                       r"(?:(?:function\s*\*?|class|fn|func|struct|impl|interface|trait|enum)\s+(?:\([^)]*\)\s*)?([\w$]+)"
                       r"|(?:const|let|var)\s+([\w$]+)\s*(?::[^=\n]+)?=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*(?::[^=\n]+)?=>|[\w$]+\s*=>)"
                       r"|(?!(?:if|for|while|switch|catch|return|else|do|match|loop)\b)(?:[\w$<>\[\],.*&:]+\s+)*\*?([\w$]+)\s*\([^;{}]*\)\s*(?::[^{;\n]+|->[^{;\n]+)?\{)", re.M)
    for head in heads.finditer(plain):
        name = head[1] or head[2] or head[3]
        opening = plain.find("{", head.end() - 1)
        first = plain.count("\n", 0, head.start()) + 1
        if opening < 0 or plain.count("\n", head.end(), opening) > 4:
            found.append((first, plain.count("\n", 0, head.end()) + 1, name))
            continue
        depth, at = 0, opening
        for at in range(opening, len(plain)):
            depth += (plain[at] == "{") - (plain[at] == "}")
            if not depth:
                break
        found.append((first, plain.count("\n", 0, at) + 1, name))
    return sorted(found, key=lambda row: (row[0], -row[1]))


def _part_check(file: FileChange):
    """A quick answer to "does the file still read with these neighbouring units taken out", from the part they sit in.
    Parsing a 5,000-line file once per piece would hold the service for seconds."""
    if file.suffix not in PYTHON:
        def fine(units):
            if file.suffix not in BRACES:
                return True
            sides = []
            for side, lines in ((0, file._before), (2, file._after)):
                text = "\n".join(_bare(line).decode("utf-8", "replace") for unit in units for span in unit.spans for line in lines[span[side]:span[side + 1]])
                sides.append(_unmatched(mask(text, file.suffix)))
            return sides[0] == sides[1] or loads(file.path, file.content({unit.id for unit in units}))
        return fine
    body = ast.parse((file.after or b"").decode("utf-8", "replace")).body
    parts = [min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))]) - 1 for node in body]

    def fine(units):
        spans = [span for unit in units for span in unit.spans]
        first = max([0, *(row for row in parts if row <= spans[0][2] and row < spans[0][3] + 1)])
        last = min([row for row in parts if row >= spans[-1][3] and row > first], default=len(file._after))
        out, at = [], first
        for a, b, c, d in spans:
            out += file._after[at:c] + [_bare(line) + b"\n" for line in file._before[a:b]]
            at = d
        return loads(file.path, b"".join(out + file._after[at:last]))
    return fine


def owner_of(owners, start: int, end: int) -> str:
    """The innermost function holding these lines, or the first one they define."""
    inside = [row for row in owners if row[0] <= start and end <= row[1]]
    if inside:
        return inside[-1][2]
    return next((row[2] for row in owners if start <= row[0] <= end), "")


def _code_lines(data: bytes | None, suffix: str) -> set[int]:
    """The lines (from 0) that hold more than blank space, a comment, a docstring or a ``__future__`` line."""
    text = (data or b"").decode("utf-8", "replace").replace("\r\n", "\n")
    plain = mask(text, suffix, strings=False) if suffix in HASH | BRACES else text
    rows = {index for index, line in enumerate(plain.split("\n")) if line.strip()}
    if suffix in PYTHON:
        try:
            for node in ast.walk(ast.parse(text)):
                if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                        or isinstance(node, ast.ImportFrom) and node.module == "__future__"):
                    rows.difference_update(range(node.lineno - 1, node.end_lineno or node.lineno))
        except (SyntaxError, ValueError):
            pass
    return rows


class Change:
    """Every file the work touched, in pieces. ``since`` names what it is compared with, in plain words."""

    def __init__(self, project: Project, files: list[FileChange], since: str, command: str = ""):
        self.project, self.since = project, since
        self.files = [file for file in files if file.before != file.after or file.old_path]
        self.units: list[Unit] = []
        for file in self.files:
            self._split(file, command)
        self.files = [file for file in self.files if file.units]
        for number, unit in enumerate(self.units):
            unit.id = number

    def _split(self, file: FileChange, command: str) -> None:
        def add(**fields):
            unit = Unit(len(self.units), file.path, **fields)
            file.units.append(unit)
            self.units.append(unit)
            return unit
        if file.after is None:
            add(kind="delete", before=(file.before or b"").decode("utf-8", "replace").splitlines() if file.text else [])
        elif not file.text and not file.old_path:
            add(kind="binary")
        else:
            if file.old_path:
                add(kind="rename")
            rows = []
            for a, b, c, d in file.spans():
                first, *more = file.blocks(c, d)
                rows += [(a, b, *first), *((b, b, *block) for block in more)]
            for a, b, c, d in rows:
                add(kind="edit", start=c + 1, end=d, spans=[(a, b, c, d)],
                    before=[_bare(line).decode("utf-8", "replace") for line in file._before[a:b]],
                    after=[_bare(line).decode("utf-8", "replace") for line in file._after[c:d]])
            self._join(file)
        self._roles(file, command)

    def _join(self, file: FileChange) -> None:
        """Join neighbours until taking any piece out leaves a file its language can read (a `try:` and its `except`)."""
        if not loads(file.path, file.after):
            return
        fine = _part_check(file)
        index = 0
        while index < len(file.units) and len(file.units) > 1:
            if fine([file.units[index]]):
                index += 1
                continue
            window = None
            for width in range(2, len(file.units) + 1):
                for left in range(max(0, index - width + 1), min(index, len(file.units) - width) + 1):
                    if fine(file.units[left:left + width]):
                        window = (left, left + width)
                        break
                if window:
                    break
            left, right = window or (0, len(file.units))
            group = file.units[left:right]
            first = group[0]
            first.spans = [span for unit in group for span in unit.spans]
            first.end = max(unit.end for unit in group)
            first.before = [line for unit in group for line in unit.before]
            first.after = [line for unit in group for line in unit.after]
            file.units[left:right] = [first]
            gone = {unit.id for unit in group[1:]}
            self.units = [unit for unit in self.units if unit.id not in gone]
            index = left + 1
        # Ids follow the list order, so later files keep counting from here.
        for number, unit in enumerate(self.units):
            unit.id = number

    @staticmethod
    def _roles(file: FileChange, command: str) -> None:
        named = file.path.lower() in command.replace("\\", "/").lower() or Path(file.path).name.lower() in command.lower()
        if TESTS.search(file.path) or named and CHECK_NAME.search(file.path):
            role = "check"
        elif DOCS.search(file.path):
            role = "words"
        elif LOCKS.search(file.path):
            role = "lock"
        else:
            role = "code"
        for unit in file.units:
            unit.role = role
        if role != "code" or not file.text:
            return
        owners = _owners((file.after or b"").decode("utf-8", "replace"), file.suffix)
        now, old = _code_lines(file.after, file.suffix), _code_lines(file.before, file.suffix)
        for unit in file.units:
            if unit.kind != "edit":
                continue
            unit.trim()
            unit.owner = owner_of(owners, unit.start, max(unit.start, unit.end))
            if not any(old & set(range(a, b)) or now & set(range(c, d)) for a, b, c, d in unit.spans):
                unit.role = "words"

    @property
    def code(self) -> list[Unit]:
        return [unit for unit in self.units if unit.role == "code"]

    def state(self, off=(), replace: dict[str, bytes | None] | None = None) -> dict[str, bytes | None]:
        """Every changed file's content with the units in ``off`` taken out."""
        off = set(off)
        out: dict[str, bytes | None] = {}
        for file in self.files:
            content = file.content(off)
            if file.old_path:
                moved_back = file.units[0].id in off
                out[file.old_path], out[file.path] = (content, None) if moved_back else (None, content)
            else:
                out[file.path] = content
        out.update(replace or {})
        return out

    def readable(self, off) -> bool:
        """Whether every file can still be read with these pieces taken out. A state that cannot is never run."""
        off = set(off)
        return all(loads(file.path, file.content(off)) for file in self.files if off & {unit.id for unit in file.units})

    def paths(self) -> list[str]:
        return [file.path for file in self.files] + [file.old_path for file in self.files if file.old_path]

    def functions(self) -> dict[str, list[str]]:
        """{path: names} of the functions the change touched, in both the old and the new version."""
        out: dict[str, set[str]] = {}
        for file in self.files:
            if not file.text or file.suffix not in PYTHON | SCRIPT or file.units[0].role not in {"code", "words"}:
                continue
            names = out.setdefault(file.path, set())
            for data, side in ((file.after, 2), (file.before, 0)):
                if data is None:
                    continue
                owners = _owners(data.decode("utf-8", "replace"), file.suffix)
                spans = [span for unit in file.units if unit.role == "code" for span in unit.spans] or [(0, 10 ** 9, 0, 10 ** 9)]
                for span in spans:
                    first, last = span[side] + 1, max(span[side] + 1, span[side + 1])
                    inner = [row for row in owners if row[0] <= first and last <= row[1]]
                    names.update(row[2] for row in inner[-1:])
                    names.update(row[2] for row in owners if first <= row[0] <= last)
        return {path: sorted(names) for path, names in out.items() if names}


def _batch(project: Project, names: list[tuple[str, str]]) -> list[bytes | None]:
    """The stored content of (object id, path) pairs, in one git process. Line endings are the file's present ones
    wherever this content is used, so git's own conversion is not asked for (with --filters, --batch gives a wrong size)."""
    if not names:
        return []
    data = git(project.root, "cat-file", "--batch", text=False, stdin="".join(f"{sha}\n" for sha, _path in names).encode())
    out, at = [], 0
    for sha, path in names:
        line_end = data.find(b"\n", at)
        head = data[at:line_end].split(b" ")
        if line_end < 0 or len(head) != 3 or head[1] != b"blob":
            out.append(None)
            at = line_end + 1 if line_end >= 0 else len(data)
            continue
        size = int(head[2])
        content = data[line_end + 1:line_end + 1 + size]
        if content.startswith(b"version https://git-lfs"):
            content = git(project.root, "cat-file", "--filters", f"--path={path}", sha, text=False, check=False)
        out.append(content)
        at = line_end + 1 + size + 1
    return out


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


def wanted(paths, project: Project):
    """A test for "is this file in what the caller named": files or folders, relative to the project or absolute."""
    rows = []
    for item in paths or []:
        path = Path(item)
        path = path if path.is_absolute() else project.folder / path
        try:
            rows.append(path.resolve().relative_to(project.root).as_posix().lower())
        except ValueError:
            raise ProveError(f"{item} is not inside {project.root}") from None
    return lambda name: not rows or any(name.lower() == row or row == "." or name.lower().startswith(row + "/") for row in rows)


def read_change(project: Project, *, since: str = "", paths=None, command: str = "", before: dict[str, bytes | None] | None = None) -> Change:
    """The change in the checkout: against ``before`` (exact earlier contents), a commit, or an earlier copy of the folder."""
    keep = wanted(paths, project)
    if before is not None:
        return Change(project, [FileChange(name, old, _read(project.root / name)) for name, old in sorted(before.items()) if keep(name)],
                      "the start of this turn", command)
    earlier = Path(since).expanduser() if since else None
    if earlier is not None and earlier.is_absolute() and earlier.is_dir():
        old_files, new_files = set(Project(earlier).files()), set(project.files())
        names = [name for name in sorted(old_files | new_files) if keep(name)]
        return Change(project, [FileChange(name, _read(earlier / name), _read(project.root / name)) for name in names],
                      str(earlier), command)
    if not project.git:
        raise ProveError("This folder has no git, so say what it looked like before: since = the folder that holds the earlier files.")
    if not project.head:
        return Change(project, [FileChange(name, None, _read(project.root / name)) for name in project.files() if keep(name)],
                      "an empty project", command)
    base = project.head if since in {"", "HEAD"} else git(project.root, "rev-parse", "--verify", "-q", since + "^{commit}", check=False).strip()
    if not base:
        raise ProveError(f"git does not know {since!r} as a commit, and it is not a folder.")
    with ThreadPoolExecutor(1) as pool:
        unknown = pool.submit(git, project.root, "ls-files", "-z", "-o", "--exclude-standard")
        rows = git(project.root, "diff", "--raw", "-z", "-M", "--no-abbrev", base).split("\0")
        new_files = [name for name in unknown.result().split("\0") if name and keep(name)]
    found, index = [], 0
    while index + 1 < len(rows) and rows[index].startswith(":"):
        mode, _, old_sha, _, status = rows[index][1:].split(" ")
        moved = status[0] in "RC"
        old, new = rows[index + 1], rows[index + 1 + moved]
        index += 2 + moved
        if mode != "160000":  # a submodule's content is another project
            found.append((status[0], old_sha, old, new))
    found = [row for row in found if keep(row[3]) or keep(row[2])]
    if len(found) + len(new_files) > FILE_LIMIT:
        raise ProveError(f"This change touches {len(found) + len(new_files)} files, too many to take apart. Name the files or "
                         "folders that matter in paths, or compare with a nearer commit in since.")
    old_content = dict(zip([row[2] for row in found if row[0] not in "AC"],
                           _batch(project, [(row[1], row[2]) for row in found if row[0] not in "AC"])))
    files = [FileChange(new, None if status in "AC" else old_content.get(old), _read(project.root / new), old if status == "R" else None)
             for status, _, old, new in found]
    known = {row[3] for row in found}
    files += [FileChange(name, None, _read(project.root / name)) for name in new_files if name not in known]
    label = "the last commit" if base == project.head else f"commit {base[:9]}"
    return Change(project, files, label, command)
