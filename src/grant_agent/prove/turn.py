"""The part that helps without being asked: one watcher per working chat.

It is told what the agent reads, edits and runs. From that it does three things, all in the background:
* after a quick check passes, ``bite`` asks whether the check would notice this turn's change; only a piece it would not
  notice is worth a line, and each line is said once;
* when an agent reads or edits a line a promise rests on, it says so, once;
* when a turn ends with a claim its check was seen to need, the claim is kept as a promise, and promises the turn
  touched are checked again.

Nothing here is waited for. A turn's answer goes to the person whether or not a background run has finished.
Who tells it: Neyvia's own model and Codex chats through turn_loop.py, Claude Code through the mod (``/mod/prove``),
Codex outside Neyvia through its PostToolUse hook (harness_mod_sessions).
"""
from __future__ import annotations

import difflib
import logging
import re
import threading
import time
from pathlib import Path

from .. import summary_meaning
from ..caller_paths import on_other_server
from ..change_history import parse_patch
from ..turn_completion import PROJECT_CHECK, SCRIPT_PATH, _inner
from ..ui_command_bus import state_root  # one folder for every chat of a service: a promise made in one is seen in the others
from .bite import bite
from .change import CHECK_NAME
from .checks import Check
from .copies import Project, ProveError
from .outside import Leaves
from .promises import CHEAP_MS, Promises, _now, check_now, find, needed, note, resting_on
from .session import session

_ONE = threading.Lock()  # nobody asked for these runs, so the whole service does one at a time
log = logging.getLogger(__name__)
HEAD = "Neyvia note (not from the person): "  # nxTurnControl.js shows such a message as a step, never as the person's words
UNKNOWN = object()
_LEAVES: dict[tuple[str, str], str] = {}  # checks that reach outside their copy, and what they do: not started again unasked
TRIED = "Neyvia tried your check without parts of your change."
# More check programs than the completion gate names: here only a command that is plainly a check runs a second time.
CHECKERS = re.compile(r"\b(?:jest|vitest|mocha|playwright\s+test|node\s+--test|deno\s+test|bun\s+test|tsc|mypy|ruff|eslint|pyright|ctest|rspec|phpunit|make\s+(?:test|check)|"
                      r"mvn\s+\S*\s*(?:test|verify)|gradlew?\s+\S*\s*(?:test|check))\b", re.I)
# A command that also does something outside the copy is the agent's own to run.
REACHES_OUT = re.compile(r"\bgit\s+(?:push|commit|fetch|pull|checkout|reset|clean|merge|rebase|stash)\b|\b(?:curl|wget|ssh|scp|rsync|docker|kubectl|npm\s+(?:publish|install|ci|i)|pip\s+install|"
                         r"gh|aws|gcloud|az|vercel|netlify|deploy|rm|del|rmdir|Remove-Item|Start-Process|Invoke-\w+|shutdown|taskkill|Stop-Process)\b", re.I)


def is_check(command: str) -> bool:
    text = _inner(str(command or ""))
    if REACHES_OUT.search(text):
        return False
    return bool(PROJECT_CHECK.search(text) or CHECKERS.search(text) or any(CHECK_NAME.search(path) for path in SCRIPT_PATH.findall(text)))


class Watcher:
    budget_s = 60.0  # how long a background look may take

    def __init__(self, folder, *, state_root, chat: dict | None = None, may_run=False):
        self.folder, self.store = Path(folder), Promises(state_root)
        self.chat = {"id": "", "title": "", **(chat or {})}
        self.may_run = may_run            # only where the agent's commands run without asking or a sandbox
        self.project: Project | None = None
        self.before: dict[str, bytes | None] = {}
        self.touched: dict[str, str] = {}  # promise id -> the change that touched it
        self.check: tuple[Check, int] | None = None
        self.result: dict | None = None
        self.noticed: list[dict] = []
        self.took = 0                     # how long the check took when it was asked
        self.claim = ""
        self._told: set = set()
        self._notes: list[str] = []
        self._turn = 0
        self._lock = threading.RLock()
        self._busy: threading.Thread | None = None

    # -- what the agent does ------------------------------------------------------------------------------------------

    def _path(self, path: str) -> str | None:
        """The file's name in the project, or None when it is outside it."""
        if not path:
            return None
        if self.project is None:
            self.project = Project(self.folder)
        full = Path(path) if Path(path).is_absolute() else self.folder / path
        if on_other_server(full, lambda: (self.folder, self.project.root)):
            return None  # only looking at it signs in to that computer
        try:
            return full.resolve().relative_to(self.project.root).as_posix()
        except (ValueError, OSError):
            return None

    def read(self, path: str, first: int = 1, last: int = 10 ** 9) -> None:
        """The agent reads lines it may be about to change."""
        name = self._path(path)
        rows = [row for row in self.store.of(self.project) if any(rest["path"].lower() == name.lower() for rest in row["rests"])] if name else []
        if rows:
            self._promised(resting_on(rows, name, _decode(_bytes(self.project.root / name)), [(first, last)]))

    def edit(self, path: str, *, was=UNKNOWN, pairs=()) -> None:
        """One file was just changed: ``was`` is what it held, or ``pairs`` the (old, new) blocks that were replaced."""
        name = self._path(path)
        if name is None:
            return
        now = _bytes(self.project.root / name)
        if was is UNKNOWN:
            was = _undone(now, pairs)
        with self._lock:
            self._turn += 1           # an answer about older files is no longer an answer
            self._notes = [row for row in self._notes if not row.startswith(TRIED)]
            self.result, self.noticed = None, []
            self.before.setdefault(name, was)
        rows = self.store.of(self.project)
        if was is None or not rows:
            return
        text = _decode(was)
        hit = resting_on(rows, name, text, changed_lines(text, _decode(now)))
        for row in hit:
            place = next(find(rest, text) for rest in row["rests"] if rest["path"].lower() == name.lower() and find(rest, text))
            self.touched[row["id"]] = f"{name} {place[0]}"
        self._promised(hit)

    def _promised(self, rows: list[dict]) -> None:
        with self._lock:
            fresh = [row for row in rows if row["id"] not in self._told and row["state"] != "broken"]
            self._told.update(row["id"] for row in fresh)
            if fresh:
                self._notes.append(note(fresh))

    def ran(self, command: str, *, ok: bool, ms: int, cwd: str = "", shell: str = "auto") -> None:
        """A command of the agent's finished. A quick check that passed is asked whether it would notice the change."""
        if not ok or not is_check(command):
            return
        with self._lock:
            if self.project is None:
                self.project = Project(self.folder)
            try:
                self.check = (Check.read(self.project, _inner(command), cwd=cwd, shell=shell, limit_s=60), int(ms))
            except (ProveError, OSError, ValueError, RuntimeError):
                return
            if not self.before or not self.may_run or ms > CHEAP_MS:
                return
            self._turn += 1
            turn, before = self._turn, dict(self.before)
            self._busy = threading.Thread(target=self._ask, args=(turn, self.check[0], before, ms), name="prove-turn", daemon=True)
            self._busy.start()

    def _ask(self, turn: int, check: Check, before: dict, ms: int) -> None:
        key = str(self.project.root), check.command
        try:
            if key in _LEAVES:
                raise Leaves(_LEAVES[key])
            with _ONE, session(self.folder, check.command, cwd=str(self.project.root / check.folder), shell=check.shell, before=before, limit_s=60,
                         seconds=min(self.budget_s, 10 + (ms or 2500) / 1000 * 12), cancelled=lambda: self._turn != turn, unasked=True) as work:
                if not work.change.code:
                    return
                answer = bite(work, small=0, twice=False)
                rests = needed(work)
        except Leaves as error:
            _LEAVES[key] = str(error)
            with self._lock:
                if key not in self._told:
                    self._told.add(key)
                    self._notes.append(f"{error} neyvia.prove bite does, if repeating it is fine.")
            return
        except (ProveError, OSError, ValueError, RuntimeError, TimeoutError) as error:
            log.info("The turn's check could not be questioned: %s", error)
            return
        with self._lock:
            if self._turn != turn:
                return
            self.result, self.noticed, self.took = answer, rests, int(answer.get("checkMs") or 0)
            said = [row for row in answer.get("unproven") or [] if (row["where"], check.command) not in self._told]
            self._told.update((row["where"], check.command) for row in said)
            if answer["verdict"] == "unproven" and said:
                self._notes.append(f"{TRIED} {answer['line']} {said[0]['instead']}")
            if self.claim:
                self._keep()

    # -- what comes back ----------------------------------------------------------------------------------------------

    def notes(self) -> list[str]:
        """Lines the agent has not been given yet. Never waits."""
        with self._lock:
            rows, self._notes = self._notes, []
        return rows

    def card(self) -> dict | None:
        """What is known now, for this turn's finish card. Given once."""
        with self._lock:
            result, self.result = self.result, None
        if not result or result["verdict"] not in {"unproven", "noticed"}:
            return None
        return {"verdict": result["verdict"], "line": result["line"], "unproven": [row["where"] for row in result["unproven"]][:6],
                "noticed": result["noticed"], "of": result["of"], "check": self.check[0].command[:200]}

    def ended(self, answer: str) -> None:
        """The turn is over: keep its claim, and look at the promises it touched. The next turn starts from these files."""
        with self._lock:
            if summary_meaning.claims_done(answer):
                self.claim = claim_of(answer)
                self._keep()
            touched, self.touched = self.touched, {}
            self.before = {}
        for number, where in touched.items():  # said at once, so a run that never comes leaves the truth behind
            self.store.set(number, state="look", why=f"{where} changed" + (f" in chat {self.chat['title']}" if self.chat["title"] else ""), changedBy=self._by(where))
        if touched and self.may_run:
            threading.Thread(target=self._again, args=(touched,), name="prove-promises", daemon=True).start()

    def _by(self, where: str) -> dict:
        return {**self.chat, "change": where, "at": _now()}

    def _keep(self) -> None:
        if self.claim and self.noticed and self.check:
            try:
                self.store.keep(self.project, self.claim, self.check[0], self.noticed, chat=self.chat, ms=self.check[1] or self.took)
            except ProveError as error:
                log.info("The claim was not kept: %s", error)
            self.claim = ""

    def _again(self, touched: dict[str, str]) -> None:
        for number, where in touched.items():
            row = next((row for row in self.store.of(self.project) if row["id"] == number), None)
            if row is None or row["state"] == "retired" or row["ms"] > CHEAP_MS:
                continue
            key = row["project"], row["check"]["command"]
            try:
                if key in _LEAVES:
                    raise Leaves(_LEAVES[key])
                with _ONE:
                    checked = check_now(self.store, row, by=self._by(where), seconds=60, unasked=True)
            except Leaves as error:
                _LEAVES[key] = str(error)
                self.store.set(number, why=f"{row.get('why') or where + ' changed'}. {error}")
                continue
            except (ProveError, OSError, ValueError, RuntimeError, TimeoutError) as error:
                log.info("A promise could not be checked again: %s", error)
                continue
            if checked["state"] == "broken":
                with self._lock:
                    self._notes.append(f"Neyvia: '{row['claim']}' no longer holds. Its check fails since your change to {where}: {row['check']['command'][:120]}")

    def wait(self, seconds: float) -> bool:
        """For the contracts only: let the background run finish."""
        until = time.monotonic() + seconds
        for thread in [self._busy, *(thread for thread in threading.enumerate() if thread.name == "prove-promises")]:
            if thread is not None:
                thread.join(max(0.0, until - time.monotonic()))
        return time.monotonic() < until


def _bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", "replace").replace("\r\n", "\n")


def _undone(now: bytes | None, pairs) -> bytes | None:
    """The file before these blocks were replaced. A block that is not there (the edit did not land) changes nothing."""
    if now is None:
        return "".join(old for old, _new in pairs).encode("utf-8") or None
    text = _decode(now)
    for old, new in reversed([(old.replace("\r\n", "\n"), new.replace("\r\n", "\n")) for old, new in pairs]):
        if new and new in text:
            text = text.replace(new, old, 1)
    return (text.replace("\n", "\r\n") if now.count(b"\r\n") * 2 > now.count(b"\n") else text).encode("utf-8")


def changed_lines(old: str, new: str) -> list[tuple[int, int]]:
    """The lines of ``old`` (from 1) that an edit took out, replaced or wrote next to."""
    a, b = old.split("\n"), new.split("\n")
    top = next((index for index, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), min(len(a), len(b)))
    tail = next((index for index, pair in enumerate(zip(reversed(a[top:]), reversed(b[top:]))) if pair[0] != pair[1]), min(len(a), len(b)) - top)
    a, b = a[top:len(a) - tail], b[top:len(b) - tail]
    if not a:
        return []
    if len(a) + len(b) > 4000:
        return [(top + 1, top + len(a))]
    return [(top + i1 + 1, top + i2) for tag, i1, i2, _j1, _j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if tag in {"replace", "delete"}]


def diff_pairs(patch: str) -> list[tuple[str, str]]:
    """A unified diff of one file, as the (old, new) blocks it replaces."""
    text = patch if "\n+++ " in "\n" + patch else "--- a/x\n+++ b/x\n" + patch
    return [("\n".join(hunk.old), "\n".join(hunk.new)) for hunks in parse_patch(text).values() for hunk in hunks]


def codex_edits(patch: str) -> list[dict]:
    """Codex's apply_patch text as edits: [{path, pairs}] or [{path, was: None}] for a new file."""
    out: list[dict] = []
    for line in str(patch or "").replace("\r\n", "\n").split("\n"):
        head = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)", line)
        if head:
            out.append({"path": head[2].strip(), **({"was": None} if head[1] == "Add" else {}), "blocks": []})
        elif out and line.startswith("@@"):
            out[-1]["blocks"].append(([], []))
        elif out and line[:1] in (" ", "+", "-") and not line.startswith("*** "):
            blocks = out[-1]["blocks"] or out[-1]["blocks"].append(([], [])) or out[-1]["blocks"]
            if line[0] != "+":
                blocks[-1][0].append(line[1:])
            if line[0] != "-":
                blocks[-1][1].append(line[1:])
    return [{"path": row["path"], **({"was": None} if "was" in row else {"pairs": [("\n".join(old), "\n".join(new)) for old, new in row["blocks"]]})} for row in out]


def claim_of(answer: str) -> str:
    """The sentence of a report that says what now works."""
    text = summary_meaning.display_text(answer)
    sentences = [part.strip(" -:") for part in re.split(r"(?<=[.!?])\s+|\n+", text) if len(part.split()) >= 3]
    done = [part for part in sentences if summary_meaning.claims_done(part)]
    return re.sub(r"^(?:done|all done|fixed)[:.!]\s*", "", (done or sentences or [""])[0], flags=re.I)[:160]


def title_of(request: str) -> str:
    """What a chat is called in a note, when only its request is known."""
    line = next((line.strip(" #*-") for line in str(request or "").splitlines() if line.strip(" #*-")), "")
    return line if len(line) <= 60 else line[:57].rsplit(" ", 1)[0] + "..."


_WATCHERS: dict[str, tuple[float, Watcher]] = {}
_WATCHERS_LOCK = threading.Lock()


def known(key: str) -> Watcher | None:
    return _WATCHERS.get(key, (0, None))[1]


def watcher(key: str, folder, *, state_root, chat: dict, may_run: bool) -> Watcher:
    """The watcher of a session that is told over HTTP (Claude Code, Codex), by its session name. Forgotten after six quiet hours."""
    with _WATCHERS_LOCK:
        for old in [name for name, (at, _one) in _WATCHERS.items() if time.monotonic() - at > 6 * 3600]:
            del _WATCHERS[old]
        one = known(key)
        if one is None or one.folder != Path(folder):
            one = Watcher(folder, state_root=state_root, chat=chat, may_run=may_run)
        one.may_run, one.chat = may_run, {**one.chat, **{name: value for name, value in chat.items() if value}}
        _WATCHERS[key] = (time.monotonic(), one)
        return one


def told(key: str, body: dict, *, root, title: str = "") -> dict:
    """One report of an outside session: {kind: read|edit|ran|ended, folder, mayRun, ...}. Returns the lines for its agent."""
    folder, kind = Path(str(body.get("folder") or "")), body.get("kind")
    if kind == "ended":
        one = known(key)
        if one is not None:
            one.ended(str(body.get("answer") or ""))
        return {"notes": []}
    if not folder.is_absolute() or not folder.is_dir():
        return {"notes": []}
    one = watcher(key, folder, state_root=state_root(root), chat={"id": key, "title": title or title_of(body.get("title") or "")}, may_run=body.get("mayRun") is True)
    if kind == "read":
        one.read(str(body.get("path") or ""), int(body.get("first") or 1), int(body.get("last") or 10 ** 9))
    elif kind == "edit":
        for change in codex_edits(body["patch"]) if body.get("patch") else body.get("edits") or []:
            told_as = {"was": None} if change.get("created") or "was" in change else {"pairs": change.get("pairs") or diff_pairs(str(change.get("diff") or ""))}
            one.edit(str(change.get("path") or ""), **told_as)
    elif kind == "ran":
        one.ran(str(body.get("command") or ""), ok=body.get("ok") is True, ms=int(body.get("ms") or 0), cwd=str(body.get("cwd") or ""), shell=str(body.get("shell") or "auto"))
    return {"notes": one.notes()}


def contracts() -> dict[str, bool]:
    """A driven turn on a throwaway project: the note on edit, the line at the end, silence on a clean one. Where nothing
    can watch what a run does outside its copy (anywhere but Windows), no check is run unasked, and that is what is checked."""
    import os
    import tempfile
    from ..agent_cleanup import remove_tree
    from .contracts import PY, SHOP, make
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    try:
        project, _ = make(root, SHOP, {})
        shop, check = project / "shop.py", project / "check.py"

        def watch(title, state="state", may_run=True):
            one = Watcher(project, state_root=root / state, chat={"id": title.lower(), "title": title}, may_run=may_run)
            one.budget_s = 240.0  # what it says is checked here, not how busy this PC is
            return one

        def change(one, path, old, new):
            path.write_text(path.read_text().replace(old, new))
            one.edit(str(path), pairs=[(old, new)])
            return one.notes()
        one = watch("Shipping")
        quiet = change(one, shop, "    return 5\n", "    return 5 if weight < 10 else 9\n") + change(one, shop, "    return str(value)\n", "    return f'{value} EUR'\n") \
            + change(one, check, 'print("fine")\n', 'print("fine")\nassert shop.ship(20) == 9, "far"\n')
        one.ran(PY, ok=True, ms=15000)
        at_once = one.notes()
        one.wait(300)
        line, card = one.notes(), one.card()
        one.ended("Done: heavy parcels cost 9 to ship. I ran check.py and it passes.")
        kept = one.store.of(project)
        two = watch("Discounts")
        two.read(str(shop), 1, 5)
        away = two.notes()
        warned = change(two, shop, "weight < 10 else 9", "weight < 10 else 8")
        twice = change(two, shop, "else 8", "else 7")
        two.ended("Shipping is cheaper now.")
        looks = two.store.of(project)
        two.wait(300)
        broken, told = two.store.of(project), two.notes()
        three = watch("Clean", "state2")
        check.write_text("import shop\nassert shop.ship(20) == 6\n")
        change(three, shop, "else 7", "else 6")
        three.ran(PY, ok=True, ms=15000)
        three.wait(300)
        silent, fine = three.notes(), three.card()
        four = watch("Careful", "state2", may_run=False)
        change(four, shop, "else 6", "else 6  # far")
        four.ran(PY, ok=True, ms=15000)
        envelope = "*** Begin Patch\n*** Update File: a.py\n@@ def f():\n x = 1\n-y = 2\n+y = 3\n*** Add File: b.py\n+new\n*** End Patch"
        reads = {"Codex patches are read as edits": codex_edits(envelope) == [{"path": "a.py", "pairs": [("x = 1\ny = 2", "x = 1\ny = 3")]}, {"path": "b.py", "was": None}],
                 "only a plain check is run again": is_check("python -m pytest -q tests/x.py") and is_check("node --test") and not is_check("git push && npm test") and not is_check("python deploy.py")}
        if os.name != "nt":
            return {"no check runs unasked where nothing can watch it": not quiet and not at_once and line == [] and card is None and not kept and not silent and fine is None and not four.notes(), **reads}
        return {"a turn is told once what its check does not notice, and never waits for it": bool(
                    not quiet and not at_once and len(line) == 1 and "shop.py 9" in line[0] and "shop.py 13" not in line[0] and "isn't needed" in line[0] and card and card["unproven"] == ["shop.py 9"]),
                "a proven claim is kept with the lines it rests on": bool(
                    len(kept) == 1 and kept[0]["claim"] == "heavy parcels cost 9 to ship" and any("else 9" in text for rest in kept[0]["rests"] for text in rest["lines"])),
                "an agent is told once when it changes a line a promise rests on": bool(not away and len(warned) == 1 and "heavy parcels cost 9 to ship" in warned[0] and "Shipping" in warned[0] and not twice),
                "a touched promise needs a look until its check has run again": bool(looks and looks[0]["state"] in {"look", "broken"}),
                "a broken promise reaches the agent and the list": bool(broken and broken[0]["state"] == "broken" and broken[0]["brokenBy"]["title"] == "Discounts" and told and "no longer holds" in told[0]),
                "a clean turn and a chat that asks before commands stay silent": bool(not silent and fine and fine["verdict"] == "noticed" and not four.notes() and four._busy is None),
                **reads}
    finally:
        remove_tree(str(root))
