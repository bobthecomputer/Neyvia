"""One way into tools: say what you want, get a short ranked list of the right tools (night 40, plan idea 25).

The old search counted how many query words appeared anywhere in a tool's text. A plain sentence such as "read a
file" or "find text in the code" then matched generic words ("file", "text", "code") in dozens of unrelated tools and
the everyday tools (workspace.read, workspace.search, terminal.exec) were not in the first five. This ranks by what
the words mean for the tool: its name and aliases weigh most, rare words weigh more than common ones, a phrase that
matches an alias is a strong signal, tools that are unavailable in this run are pushed down, and the everyday tools
get a small head start. Measured by scripts/tool_intent_bench.py against bench/tool-intents.json.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

STOP = {"a", "an", "the", "of", "to", "in", "on", "at", "for", "from", "with", "and", "or", "my", "me", "i", "it", "is",
        "are", "be", "this", "that", "these", "those", "some", "any", "all", "into", "by", "as", "do", "can", "you",
        "please", "want", "need", "how", "what", "which", "use", "using", "tool", "tools", "thing", "stuff", "now",
        "then", "so", "up", "out", "about", "over", "new", "show", "look", "see", "tell", "where", "i", "did"}
SYNONYMS = {"locate": "search", "grep": "search", "lookup": "search", "seek": "search", "execute": "run",
            "launch": "run", "invoke": "run", "modify": "edit", "change": "edit", "replace": "edit", "cat": "read",
            "make": "create", "generate": "create", "remind": "schedule", "later": "schedule", "grab": "screenshot",
            "delete": "trash", "remove": "trash", "busy": "running", "working": "running", "overnight": "nightshift",
            "view": "read", "display": "read", "print": "read", "folder": "directory", "dir": "directory",
            "ls": "list", "commit": "commit", "snapshot": "screenshot", "capture": "screenshot", "picture": "image",
            "photo": "image", "ask": "ask", "shell": "terminal", "powershell": "terminal", "command": "terminal",
            "cmd": "terminal", "script": "script", "diff": "changes", "changed": "changes", "tests": "test"}

# Words the everyday tools answer to, on top of the aliases the specs carry. Keyed by exact tool name.
EXTRA_ALIASES = {
    "workspace.read": ("read file", "open file", "view file", "show file", "file contents", "read source", "cat file",
                       "look at file"),
    "workspace.search": ("find text", "search code", "search text", "grep", "find in files", "find file by name",
                         "locate file", "find function", "find symbol", "search repo", "search files"),
    "workspace.write": ("write file", "create file", "new file", "save file", "overwrite file", "make a file"),
    "workspace.edit": ("edit file", "change line", "modify file", "edit by line", "replace lines", "change code"),
    "workspace.patch": ("patch file", "replace text in file", "apply change", "edit file text", "change text"),
    "terminal.exec": ("run command", "run tests", "run test", "run script", "run build", "execute command", "shell",
                      "powershell", "npm", "python script", "git command", "build project", "install packages"),
    "workspace.git.status": ("git status", "what changed", "changed files", "check what changed", "uncommitted"),
    "workspace.git.diff": ("git diff", "show diff", "changes in file", "what changed in"),
    "workspace.git.commit": ("git commit", "make a commit", "commit changes", "save changes to git"),
    "web.search": ("search the web", "web search", "google", "look up online", "find on the internet"),
    "web.read": ("read web page", "read url", "open url", "fetch page", "download page text"),
    "preview.screenshot": ("screenshot", "take screenshot", "capture page", "capture screen", "see the page"),
    "preview.inspect": ("inspect page", "page structure", "read page"),
    "python.kernel": ("run python", "python code", "python snippet", "calculate", "data script"),
    "neyvia.pdf.open": ("open pdf", "show pdf"),
    "neyvia.files.list": ("list files", "list folder", "list directory", "what is in the folder"),
    # 12 Dec: an agent asked to read hidden Excel's cells back got nativeapp.* first (which reads only documents opened
    # through nativeapp.open), then looked at the picture or wrote its own receipt instead of a recorded read.
    "neyvia.cua.verify": ("read excel cells", "read cells back", "read back cells", "check excel cells",
                          "check every cell", "read spreadsheet cells", "verify cells", "excel cell values"),
}
EVERYDAY = set(EXTRA_ALIASES) | {"neyvia.plan.update", "neyvia.pane.show", "neyvia.image.state", "context.search",
                                 "neyvia.files.stat"}


_MANUAL_TEXT: dict[str, tuple[str, str]] | None = None


def manual_text() -> dict[str, tuple[str, str]]:
    """Tool name -> (what its manual line says it does, the manual's one-line summary). The manuals already say in
    plain words what each tool is for; the search reads them instead of keeping a second list."""
    global _MANUAL_TEXT
    if _MANUAL_TEXT is not None:
        return _MANUAL_TEXT
    found: dict[str, tuple[str, str]] = {}
    folder = Path(__file__).resolve().parents[2] / "manuals" / "cl"
    pattern_a = re.compile(r"^A ([A-Za-z0-9_.-]+)\(.*?\)?.*? -- (.+)$")
    pattern_l = re.compile(r"^L \S+ v\d+ -- (.+)$")
    try:
        files = sorted(folder.glob("*.cl"))
    except OSError:
        files = []
    for path in files:
        summary = ""
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if line.startswith("L ") and not summary:
                match = pattern_l.match(line)
                summary = match.group(1) if match else ""
            elif line.startswith("A "):
                match = pattern_a.match(line)
                if match and match.group(1) not in found:
                    found[match.group(1)] = (match.group(2)[:400], summary)
    _MANUAL_TEXT = found
    return found


def stem(word: str) -> str:
    for suffix, minimum in (("ing", 5), ("ies", 5), ("es", 5), ("ed", 5), ("s", 4)):
        if word.endswith(suffix) and len(word) >= minimum and not word.endswith("ss"):
            word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
            break
    return word


def terms(text: str, *, drop_stop: bool = True) -> list[str]:
    words = re.findall(r"[a-z0-9]+", str(text or "").lower())
    out = []
    for word in words:
        word = SYNONYMS.get(word, word)
        if drop_stop and word in STOP:
            continue
        out.append(stem(word))
    return out


_PARTS: dict[tuple, tuple] = {}
_FREQUENCY: dict[tuple, dict[str, int]] = {}


class _Doc:
    __slots__ = ("row", "name", "alias_terms", "aliases", "desc", "category", "everyday", "manual", "summary")

    def __init__(self, row: dict[str, Any]):
        self.row = row
        name = str(row.get("name") or "")
        from .tool_map import aliases as mapped, everyday
        aliases = [str(item) for item in row.get("aliases", []) or []] + list(EXTRA_ALIASES.get(name, ())) + list(mapped(name))
        # Splitting a tool's text into terms is the slow part; a tool's text rarely changes, so keep the result.
        key = (name, tuple(aliases), str(row.get("description") or ""), str(row.get("category") or ""))
        parts = _PARTS.get(key)
        if parts is None:
            alias_terms = [terms(item) for item in aliases if terms(item)]
            described, summary = manual_text().get(name, ("", ""))
            parts = (set(terms(name.replace(".", " ").replace("_", " "))), alias_terms,
                     {word for alias in alias_terms for word in alias}, set(terms(row.get("description"))),
                     set(terms(row.get("category"))), set(terms(described)), set(terms(summary)))
            _PARTS[key] = parts
        self.name, self.aliases, self.alias_terms, self.desc, self.category, self.manual, self.summary = parts
        self.everyday = name in EVERYDAY or everyday(name)


def rank(rows: list[dict[str, Any]], query: str, limit: int = 5) -> list[dict[str, Any]]:
    """The rows that best fit what the query asks for, best first."""
    wanted = terms(query)
    # Doors are found through the exact tools behind them (tool_map.found); tools that only keep records, or copy
    # another one, are left out unless asked for by name (tool_map.left_out says why).
    from .tool_doors import door_of
    from .tool_map import listed
    asked = str(query or "").strip()
    rows = [row for row in rows if not door_of(str(row.get("name") or "")) and (
        listed(str(row.get("name") or "")) or row.get("name") in (asked, "neyvia." + asked))]
    if not wanted:
        return sorted(rows, key=lambda row: (not row.get("available", True), row["name"]))[:limit]
    lexical = _lexical(rows, wanted)
    bound = max(1, min(int(limit), 20))
    fused = _with_meaning(rows, query, lexical)
    if fused is None:
        return [row for _, _, row in lexical[:bound]]
    return fused[:bound]


def _lexical(rows: list[dict[str, Any]], wanted: list[str]) -> list[tuple[float, str, dict[str, Any]]]:
    """Word matching: every row that shares a meaningful word with the request, best first."""
    docs = [_Doc(row) for row in rows]
    count = len(docs)
    frequency_key = tuple(id(doc.alias_terms) for doc in docs)
    document_frequency = _FREQUENCY.get(frequency_key)
    if document_frequency is None:
        document_frequency = {}
        for doc in docs:
            for word in doc.name | doc.alias_terms | doc.desc | doc.category | doc.manual | doc.summary:
                document_frequency[word] = document_frequency.get(word, 0) + 1
        if len(_FREQUENCY) > 8:
            _FREQUENCY.clear()
        _FREQUENCY[frequency_key] = document_frequency
    wanted_set = set(wanted)
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for doc in docs:
        score = 0.0
        matched = 0
        for word in wanted_set:
            idf = math.log(1.0 + count / (1 + document_frequency.get(word, 0)))
            hit = 0.0
            if word in doc.name:
                hit = max(hit, 3.0)
            if word in doc.alias_terms:
                hit = max(hit, 2.5)
            if word in doc.manual:
                hit = max(hit, 1.6)
            if word in doc.desc:
                hit = max(hit, 1.0)
            if word in doc.summary:
                hit = max(hit, 0.8)
            if word in doc.category:
                hit = max(hit, 0.6)
            if hit:
                matched += 1
                score += idf * hit
        if not matched:
            continue
        # A whole alias said in the query is the strongest signal; most of an alias is still a good one.
        best_alias = 0.0
        for alias in doc.aliases:
            overlap = len(set(alias) & wanted_set) / len(set(alias))
            if overlap == 1.0:
                best_alias = max(best_alias, 8.0 + len(alias))
            elif overlap >= 0.66 and len(alias) >= 3:
                best_alias = max(best_alias, 4.0)
        score += best_alias
        score += 4.0 * matched / len(wanted_set)
        if doc.everyday:
            score += 2.5
        if doc.row.get("available") is False:
            score -= 4.0
        scored.append((score, doc.row["name"], doc.row))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


# --------------------------------------------------------------------------------------------------------------
# Meaning (plan 41, idea 25). Word matching alone found the right tool first for 9 of 20 new sentences: a model says
# "look at what config.json contains" or "is the working tree clean" with none of the tool's words. Two more signals
# are fused with the word ranking (reciprocal-rank fusion, so no score scale has to match):
#   * how close the request is in meaning to what the tool does (its name, manual line and aliases), with the pinned
#     MiniLM model run by small_encoder (numpy, no Torch);
#   * how close it is to example requests already known to need that tool: the shipped examples
#     (bench/tool-intents.json and config/tool-intent-examples.json) and the ones learned from use (a search followed
#     by a call of one of its results, see remember_example).
# Off switch: NEYVIA_TOOL_MEANING=0 (word matching only, exactly as before). While the tool vectors are still being
# worked out in the background (a few minutes, once per PC and per tool text) the word ranking is used alone.
# --------------------------------------------------------------------------------------------------------------

MEANING_SWITCH = "NEYVIA_TOOL_MEANING"
FUSION_K = 10.0
MEANING_WEIGHT = 0.5
EXAMPLE_WEIGHT = 0.3
EXAMPLE_FLOOR = 0.7
_ROOT = Path(__file__).resolve().parents[2]
_VECTORS: dict[str, Any] = {}
_QUERY_VECTORS: dict[str, Any] = {}
_FILL: dict[str, Any] = {"thread": None, "loaded": False, "error": None}
_FILL_LOCK = threading.Lock()


def meaning_enabled() -> bool:
    return os.environ.get(MEANING_SWITCH, "1") != "0"


def _state_root() -> Path:
    configured = os.environ.get("NEYVIA_UI_STATE_ROOT")
    return Path(configured) if configured else _ROOT


def _cache_path() -> Path:
    from . import small_encoder
    return _state_root() / ".neyvia" / "cache" / f"tool-meaning-{small_encoder.identity() or 'none'}.json"


def learned_examples_path() -> Path:
    return _state_root() / ".neyvia" / "learning" / "tool-examples.jsonl"


def tool_text(row: dict[str, Any]) -> str:
    """What a tool's meaning is compared against: its name in words, what its manual says it does, its aliases."""
    name = str(row.get("name") or "")
    words = name.replace("neyvia.", "").replace(".", " ").replace("_", " ")
    described = manual_text().get(name, ("", ""))[0] or str(row.get("description") or "")
    aliases = list(row.get("aliases") or [])[:6] + list(EXTRA_ALIASES.get(name, ()))[:6]
    return f"{words}. {described}. {', '.join(str(item) for item in aliases)}"


def examples() -> list[tuple[str, str, str]]:
    """(request, tool, where it came from): shipped examples, then the ones learned from use."""
    found: list[tuple[str, str, str]] = []
    for path, origin in ((_ROOT / "bench" / "tool-intents.json", "bench/tool-intents.json"),
                         (_ROOT / "config" / "tool-intent-examples.json", "config/tool-intent-examples.json")):
        try:
            for case in json.loads(path.read_text(encoding="utf-8")).get("cases", []):
                if case.get("say") and case.get("any"):
                    found.append((str(case["say"]), str(case["any"][0]), origin))
        except (OSError, ValueError, AttributeError):
            continue
    try:
        if os.environ.get("NEYVIA_LEARNING", "1") == "0":
            raise OSError("learning from use is off")  # NEYVIA_LEARNING=0 stops everything learned, examples too
        for line in learned_examples_path().read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("say") and row.get("tool") and not row.get("removed"):
                found.append((str(row["say"]), str(row["tool"]), "learned:" + str(row.get("source") or "use")))
    except OSError:
        pass
    return found


def remember_example(query: str, tool: str, *, source: str = "use") -> bool:
    """A model searched with `query` and then called `tool` from the results: keep it as an example for next time.
    Short requests only; the same pair is kept once."""
    query = " ".join(str(query or "").split())[:200]
    if not meaning_enabled() or os.environ.get("NEYVIA_LEARNING", "1") == "0" or not query or not tool or len(query.split()) > 16:
        return False
    if any(say == query and name == tool for say, name, _ in examples()):
        return False
    path = learned_examples_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": round(time.time(), 3), "say": query, "tool": tool, "source": source}) + "\n")
    except OSError:
        return False
    return True


def _load_cache() -> None:
    if _FILL["loaded"]:
        return
    _FILL["loaded"] = True
    try:
        import numpy as np
        stored = json.loads(_cache_path().read_text(encoding="utf-8"))
        for text, vector in stored.get("vectors", {}).items():
            _VECTORS[text] = np.asarray(vector, dtype=np.float32)
    except (OSError, ValueError, ImportError, AttributeError):
        pass


def _save_cache() -> None:
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"about": "Meaning vectors of tool texts and example requests (tool_intent.py); safe to delete.",
                   "vectors": {text: [round(float(x), 5) for x in vector] for text, vector in list(_VECTORS.items())}}
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass


def _encode_many(texts: list[str]) -> None:
    from . import small_encoder
    for start in range(0, len(texts), 32):
        chunk = texts[start:start + 32]
        vectors = small_encoder.encode(chunk)
        if vectors is None:
            raise RuntimeError(small_encoder.unavailable_reason() or "no sentence model")
        for text, vector in zip(chunk, vectors):
            _VECTORS[text] = vector
        if start and start % 256 == 0:
            _save_cache()
    _save_cache()


def warm(rows: list[dict[str, Any]], *, wait: bool = False) -> bool:
    """Work out the missing tool and example vectors, in the background unless `wait`. True when all are ready."""
    if not meaning_enabled():
        return False
    with _FILL_LOCK:
        _load_cache()
        missing = list(dict.fromkeys(t for t in [tool_text(row) for row in rows] + [say for say, _, _ in examples()]
                                     if t not in _VECTORS))
        if not missing:
            return True
        thread = _FILL["thread"]
        if thread is None or not thread.is_alive():
            def fill():
                try:
                    _encode_many(missing)
                    _FILL["error"] = None
                except (OSError, ValueError, RuntimeError, ImportError, KeyError) as exc:
                    _FILL["error"] = f"{type(exc).__name__}: {exc}"
            thread = threading.Thread(target=fill, name="tool-meaning-warmup", daemon=True)
            _FILL["thread"] = thread
            thread.start()
    if wait:
        thread.join()
        return warm(rows) if _FILL["error"] is None else False
    return False


def _query_vector(query: str):
    vector = _QUERY_VECTORS.get(query)
    if vector is None:
        from . import small_encoder
        encoded = small_encoder.encode([query])
        if encoded is None:
            return None
        vector = encoded[0]
        if len(_QUERY_VECTORS) > 256:
            _QUERY_VECTORS.pop(next(iter(_QUERY_VECTORS)))
        _QUERY_VECTORS[query] = vector
    return vector


def _with_meaning(rows: list[dict[str, Any]], query: str,
                  lexical: list[tuple[float, str, dict[str, Any]]]) -> list[dict[str, Any]] | None:
    """The word ranking fused with meaning and examples; None when meaning is off or not ready yet."""
    if not meaning_enabled():
        return None
    warm(rows)
    texts = [tool_text(row) for row in rows]
    ready = [index for index, text in enumerate(texts) if text in _VECTORS]
    # Until most tools have their vector the word ranking stays alone; a few new tools wait for the next fill.
    if len(ready) < 0.9 * len(rows):
        return None
    try:
        import numpy as np
        vector = _query_vector(" ".join(str(query).split())[:400])
        if vector is None:
            return None
        similarity = np.full(len(rows), -1.0, dtype=np.float32)
        similarity[ready] = np.stack([_VECTORS[texts[index]] for index in ready]) @ vector
    except (ImportError, ValueError, RuntimeError, OSError):
        return None
    by_name = {str(row.get("name")): row for row in rows}
    scores: dict[str, float] = {}
    for place, (_, name, _) in enumerate(lexical[:40]):
        scores[name] = scores.get(name, 0.0) + 1.0 / (FUSION_K + place)
    for place, index in enumerate(np.argsort(-similarity)[:40]):
        row = rows[int(index)]
        weight = MEANING_WEIGHT * (0.5 if row.get("available") is False else 1.0)
        scores[str(row["name"])] = scores.get(str(row["name"]), 0.0) + weight / (FUSION_K + place)
    closest: dict[str, float] = {}
    for say, tool, _ in examples():
        if tool in by_name and say in _VECTORS:
            closest[tool] = max(closest.get(tool, -1.0), float(_VECTORS[say] @ vector))
    for tool, value in closest.items():
        if value > EXAMPLE_FLOOR:
            scores[tool] = scores.get(tool, 0.0) + EXAMPLE_WEIGHT * (value - EXAMPLE_FLOOR)
    ordered = sorted(scores, key=lambda name: (-scores[name], name))
    return [by_name[name] for name in ordered if name in by_name]
