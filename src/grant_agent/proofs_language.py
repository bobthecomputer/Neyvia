"""Contracts for who Neyvia's words are for (manuals/cl/language.cl).

Neyvia speaks to whoever installed it. Text an agent reads says "the person", text on screen says "you", and nothing
names the owner of the PC Neyvia was built on. NAMES finds such a name in anything that ships; ALLOWED is every place
that may keep it, each with its reason. A row of ALLOWED that no longer matches anything fails too, so the list stays
true. Comments, docstrings, proofs' own scratch data and generated files are not read.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# The name in a sentence, inside a key (needsPaul), and as the folder of a Windows account.
NAMES = re.compile(r"\bPaul\b|[a-z]Paul(?![a-z])|\bpaul[A-Z]|[Uu]sers[\\/]+paul\b")
READS_OLD = "reads rows saved before the wording changed"
AUTHOR = "the author's name, as a licence or package needs it"
BENCH = "the private bench of the owner's own manual; the public tree leaves its cases out"
RECORD = "a recorded run or label file, kept as it was"
ALLOWED = [  # (path or folder, what may stand there, why)
    ("manuals/cl/working-with-paul.cl", r".", "the owner's own manual; scripts/public_export.py leaves it out of every public copy"),
    ("config/neyvia_manuals.json", r"Reading Paul's dictated requests", "the index row of that manual; the public copy drops it"),
    ("src/grant_agent/evolver_paul_intent.py", r".", BENCH),
    ("src/grant_agent/paul_intent_judge.py", r"needsPaul", BENCH),
    ("src/grant_agent/taste_labels.py", r"paulPick|paulReasons", RECORD),
    ("src/grant_agent/lesson_evolver.py", r"paulPickedArm", RECORD),
    ("src/grant_agent/neyvia_autopilot.py", r"^needsPaul$", READS_OLD),
    ("src/grant_agent/neyvia_workflows.py", r"^needsPaul$", READS_OLD),
    ("src/grant_agent/voice_reply.py", r"^Paul$", "the name of a Windows voice"),
    ("src/grant_agent/connected_sessions/titles.py", r"\(\?:Paul\|", READS_OLD),
    ("src/grant_agent/connected_sessions/codex_items.py", r"Cards: Paul removed", READS_OLD),
    ("src/grant_agent/memory_recall.py", r"Cards: Paul removed|Paul answers cards", READS_OLD),
    ("plugins/neyvia/.claude-plugin/plugin.json", r'"name": "Paul"', AUTHOR),
    (".claude-plugin/marketplace.json", r'"name": "Paul"', AUTHOR),
]
SKIP = re.compile(r"/third_party/|/vendor/|/node_modules/|\.test\.|/proofs?_[^/]*\.py$|_contracts\.py$|/edge_fixture|/fixtures/|/evidence/|/\.neyvia/|/target/|__pycache__|"
                  r"web/src/neyvia/next/nx(Dev|Proofs)|"                         # the dev page's sample rows and the web proofs
                  r"config/(neyvia\.modules|fixcl_manual_cache)\.json$|"         # made from the files read here
                  r"config/(paul_intent|evolver)/|"                              # the private bench; never in a public copy
                  r"config/neyvia_secret_broker\.json$|"                          # server versions; the checks' own guard refuses it
                  r"config/(inception|proofs/(test-inventory|proofs-e-models|frontend-models|release-outcomes))[^/]*\.json$")  # recorded runs and sample rows
FOLDERS = ("src/grant_agent", "src/neyvia_cl", "web/src", "src-tauri/src", "rust", "manuals/cl", "manuals/skills", "plugins", ".claude-plugin", "config", "apps", "templates", "sdk", "packages")
KINDS = (".py", ".js", ".jsx", ".mjs", ".rs", ".cl", ".md", ".json", ".toml")


def _strings(source: str):
    """Every string a Python file can say: its docstrings are for whoever reads the code."""
    tree = ast.parse(source)
    quiet = {id(node.body[0].value) for node in ast.walk(tree)
             if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
             and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in quiet:
            for offset, line in enumerate(node.value.split("\n")):
                yield node.lineno + offset, line


def _lines(source: str, kind: str):
    if kind in {".js", ".jsx", ".mjs", ".rs"}:
        source = re.sub(r"/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), source, flags=re.S)
        source = re.sub(r"(^|[\s;{})])//[^\n]*", r"\1", source)
    for number, line in enumerate(source.split("\n"), 1):
        if kind == ".cl" and line.startswith("--") and not line.startswith("-- @"):
            continue
        if kind == ".toml" and line.lstrip().startswith(("#", "authors")):
            continue
        yield number, line


def names(root: Path) -> tuple[list[dict], set[int]]:
    """Every line that ships and names the owner, and which rows of ALLOWED were needed."""
    paths = []
    for folder in FOLDERS:
        for base, folders, files in os.walk(root / folder):
            folders[:] = [name for name in folders if name not in {"node_modules", "target", "__pycache__", "third_party", "vendor"}]
            paths += [Path(base) / file for file in files if file.endswith(KINDS)]
    found, used = [], set()

    def read(path):
        name = path.relative_to(root).as_posix()
        data = b"" if SKIP.search(name) else path.read_bytes()
        return name, path.suffix, data.decode("utf-8-sig", errors="replace") if b"Paul" in data or b"paul" in data else ""
    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="names") as pool:
        texts = [row for row in pool.map(read, paths) if row[2]]
    for name, kind, source in texts:
        for number, line in (_strings(source) if kind == ".py" else _lines(source, kind)):
            for hit in NAMES.finditer(line):
                near = line[max(0, hit.start() - 60):hit.end() + 60]
                rows = [i for i, (where, what, _) in enumerate(ALLOWED)
                        if (name == where or where.endswith("/") and name.startswith(where)) and re.search(what, near)]
                used.update(rows)
                if not rows:
                    found.append({"file": name, "line": number, "text": near.strip()})
    return found, used


NEEDS = {"ask {who} a question in the UI": "ui:question-card", "open a page for {who} to act on": "ui:browser-pane",
         "show {who} the running result": "ui:what-the-person-sees", "show {who} the app": "ui:preview", "notify {who}": "tool:notify",
         "tell {who} when it finishes": "tool:notify", "give {who} the answer as a brief": "tool:atlas.brief"}
PLANTED = {  # one sentence per kind of text that reaches somebody, and the same name where nobody reads it
    "src/grant_agent/planted.py": ('"""Paul wrote this module."""\n# Paul asked for this\nREPLY = "Ask Paul before you send it"\nROW = {"needsPaul": True}\n', [3, 4]),
    "web/src/neyvia/next/NxPlanted.jsx": ('// Paul, 6 Nov: keep it calm\nexport const Line = () => <p>Waiting on Paul</p>; /* Paul */\n', [2]),
    "manuals/cl/planted.cl": ('CL 1\n-- Paul asked for this manual\nM planted "Tell Paul what changed." src:"authored manual" state:verified\n', [3]),
    "plugins/neyvia/skills/planted/SKILL.md": ("# Planted\n\nOpen C:/Users/user/Projects first.\n", [3]),
    "config/planted.json": ('{"description": "What Paul sees"}\n', [1]),
    "rust/planted/src/main.rs": ('// Paul\nconst SAYS: &str = "like the frames Paul praised";\n', [2]),
}


def _require(ok, identity, message):
    if not ok:
        raise AssertionError(identity + ": " + message)


def check_nobody(work: Path) -> dict:
    identity = "language.person.nobody-named"
    started = time.perf_counter()
    found, used = names(REPO)
    _require(not found, identity, f"{len(found)} shipped lines name the owner; say \"the person\" to an agent and \"you\" on screen: "
             + "; ".join(f"{row['file']}:{row['line']} {row['text'][:110]}" for row in found[:8]))
    gone = [where for i, (where, _, _) in enumerate(ALLOWED) if i not in used and (REPO / where).exists()]
    _require(not gone, identity, "ALLOWED keeps places that no longer need it: " + ", ".join(gone))
    return {"allowed": len(used), "seconds": round(time.perf_counter() - started, 1)}


def check_catches(work: Path) -> dict:
    identity = "language.person.catches"
    tree = work / "planted"
    for name, (text, _) in PLANTED.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(text, encoding="utf-8")
    found, _ = names(tree)
    seen = {name: sorted({row["line"] for row in found if row["file"] == name}) for name in PLANTED}
    _require(seen == {name: lines for name, (_, lines) in PLANTED.items()}, identity, f"planted names: {seen}")
    return {"planted": len(PLANTED)}


def check_same_rung(work: Path) -> dict:
    """"Ask Paul", "ask the user", "ask them" are one need: the wording never changes where an agent is sent."""
    identity = "language.person.same-need"
    from . import needs_ladder
    for need, rung in NEEDS.items():
        first = {}
        for who in ("the person", "the user", "them", "Paul"):  # the last one: somebody who still writes a name
            rows = needs_ladder.answer(need.replace("{who}", who), work)["needs"][0]["matches"]
            first[who] = rows[0]["id"] if rows else ""
        _require(set(first.values()) == {rung}, identity, f"{need!r} reached {first}, expected {rung}")
    return {"needs": len(NEEDS)}


def check_private_left_out(work: Path) -> dict:
    """A staged copy loses the owner's manual, its index row, its skill page and its list lines; the rest stays as it was."""
    identity = "language.person.private-left-out"
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import public_export
    finally:
        sys.path.pop(0)
    stage = work / "staged"
    files = {
        "manuals/working-with-paul.manual.json": "{}", "manuals/cl/working-with-paul.cl": "CL 1\n", "config/paul_intent/cases.json": "[]",
        "plugins/neyvia/skills/neyvia-working-with-paul/SKILL.md": "# Private\n",
        "manuals/cl/intent.cl": "CL 1\n", "src/grant_agent/kept.py": "ROOT = r'C:\\Users\\user\\Projects'\n",
        "plugins/neyvia/skills/neyvia/SKILL.md": "- intent: briefs\n- working-with-paul: private\n- memory: notes\n",
        "config/neyvia_manuals.json": json.dumps({"manuals": [{"id": "intent"}, {"id": "working-with-paul", "path": "manuals/working-with-paul.manual.json"}]}),
        "tools/laya/capabilities/router.json": json.dumps({"head": {"labels": ["intent", "working-with-paul"], "bias": [1, 2], "weights": {"ask": [3, 4]}}}),
    }
    for name, text in files.items():
        (stage / name).parent.mkdir(parents=True, exist_ok=True)
        (stage / name).write_text(text, encoding="utf-8")
    # Only the private checkout has the list of the owner's names. Everywhere else the other rules are checked without it.
    names = public_export.owner_names() if (REPO / public_export.IDENTIFIERS).is_file() else []
    made = public_export.make_public(stage, names)
    left = {p.relative_to(stage).as_posix(): p.read_text(encoding="utf-8") for p in stage.rglob("*") if p.is_file()}
    _require(set(files) - set(left) == {name for name in files if "/working-with-paul." in name or "paul_intent/" in name or "neyvia-working-with-paul" in name},
             identity, f"left out: {sorted(set(files) - set(left))}")
    _require(not [name for name, text in left.items() if "working-with-paul" in text or names and "Users\\paul" in text], identity, f"a kept file still names the owner: {made}")
    router = json.loads(left["tools/laya/capabilities/router.json"])["head"]
    _require(router == {"labels": ["intent"], "bias": [1], "weights": {"ask": [3]}}, identity, f"a trained head lost step with its labels: {router}")
    bundler = (REPO / "scripts/prepare_backend_bundle.mjs").read_text(encoding="utf-8")
    _require("if (!ownerPc) {" in bundler and "'--staged'" in bundler and "process.argv.includes('--owner-pc')" in bundler, identity,
             "the installer's bundle no longer takes the private files out unless --owner-pc asks for them")
    return {"leftOut": len(made["removed"]), "rewritten": len(made["rewritten"])}


CASES = [("language.person.nobody-named", check_nobody), ("language.person.catches", check_catches),
         ("language.person.same-need", check_same_rung), ("language.person.private-left-out", check_private_left_out)]


def self_check(root):
    started = time.perf_counter()
    work = Path(root) / "language"
    work.mkdir(parents=True, exist_ok=True)
    cases = []
    for identity, check in CASES:
        try:
            cases.append({"contracts": [identity], "ok": True, **check(work)})
        except Exception as error:  # the receipt names the failed outcome
            cases.append({"contracts": [identity], "ok": False, "error": f"{type(error).__name__}: {error}"})
    return {"ok": all(row["ok"] for row in cases), "cases": cases, "durationMs": round((time.perf_counter() - started) * 1000)}
