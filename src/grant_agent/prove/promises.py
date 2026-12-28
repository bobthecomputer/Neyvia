"""promises: a done that stays done.

A promise is a claim in plain words, the check that proved it, and the lines it rests on: lines that check was seen to
need (``bite``), or lines the agent named. They are kept in the state folder, never in the project. Before an agent
edits such a line it is told once what rests on it. After a change that touched one, its check runs again in a copy
when that is cheap; a promise that no longer holds names the chat and the change that broke it.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from ..caller_paths import on_other_server
from ..resource_admission import host_lock
from ..state_recovery import read_saved
from ..task_memory import strip_secrets
from .change import _owners, owner_of
from .checks import Check, Run, Runner
from .copies import Copies, Project, ProveError

STATES = ("holds", "look", "broken")
KEEP = 300          # per project; the oldest retired or broken ones go first
CHEAP_MS = 15_000   # a check up to this long runs again by itself
LINES = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def day(stamp: str) -> str:
    try:
        at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return f"{at.day} {at:%b}"


class Promises:
    """The promises of every project, in one file of the state folder. Reads are cached by the file's time and size."""

    def __init__(self, state_root):
        self.path = Path(state_root) / ".agent_control" / "prove" / "promises.json"
        self._seen: tuple | None = None
        self._rows: list[dict] = []

    def _read(self) -> list[dict]:
        try:
            info = self.path.stat()
        except OSError:
            return []
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp != self._seen:
            saved = read_saved(self.path, self.path.parents[2], "The list of things that were proved to work in your projects could not be read, so "
                               "it starts empty.", instead={"version": 1, "promises": []},
                               whole=lambda saved: isinstance(saved.get("promises") or [], list)) or {}
            self._rows, self._seen = saved.get("promises") or [], stamp
        return json.loads(json.dumps(self._rows))

    @contextmanager
    def edit(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with host_lock(self.path.with_suffix(".lock"), timeout=10):
            rows = self._read()
            yield rows
            temp = self.path.with_name(f".{uuid.uuid4().hex[:8]}.tmp")
            temp.write_text(json.dumps({"version": 1, "promises": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temp, self.path)

    def of(self, project: Project | Path | str) -> list[dict]:
        root = os.path.normcase(str(project.root if isinstance(project, Project) else Path(project).resolve()))
        return [row for row in self._read() if os.path.normcase(row["project"]) == root]

    def projects(self) -> list[str]:
        return list(dict.fromkeys(row["project"] for row in self._read()))

    def set(self, number: str, **fields) -> dict | None:
        with self.edit() as rows:
            row = next((row for row in rows if row["id"] == number), None)
            if row is not None:
                row.update(fields)
        return row

    def keep(self, project: Project, claim: str, check: Check, rests: list[dict], *, chat: dict | None = None, ms: int = 0, how: str = "proved") -> dict:
        """Remember one promise. The same check on the same lines is one promise: the newer words replace the older."""
        claim = " ".join(strip_secrets(claim).split())[:160].rstrip(" .")
        if not claim:
            raise ProveError("Say the claim in plain words, for example: sign-in works on phones.")
        rests = [row for row in rests if row.get("lines") and all(strip_secrets(line) == line for line in row["lines"])]
        if not rests:
            raise ProveError("Name the lines the claim rests on: files = [\"src/auth.py:40-52\"].")
        row = {"id": uuid.uuid4().hex[:8], "project": str(project.root), "claim": claim,
               "check": {"command": strip_secrets(check.command), "folder": check.folder, "shell": check.shell}, "rests": rests,
               "chat": {key: str((chat or {}).get(key) or "")[:120] for key in ("id", "title")}, "at": _now(), "state": "holds", "checkedAt": _now(),
               "ms": int(ms), "how": how}
        if row["check"]["command"] != check.command:
            raise ProveError("That check has a secret in it, so it cannot be kept. Put the secret in a variable first.")
        places = {(part["path"], tuple(part["lines"])) for part in rests}
        with self.edit() as rows:
            for old in list(rows):
                if old["project"] == row["project"] and old["check"] == row["check"] and old["state"] != "retired" \
                        and {(part["path"], tuple(part["lines"])) for part in old["rests"]} <= places:
                    rows.remove(old)
            rows.append(row)
            mine = [one for one in rows if one["project"] == row["project"]]
            for old in sorted(mine, key=lambda one: (one["state"] == "holds", one["at"]))[:max(0, len(mine) - KEEP)]:
                rows.remove(old)
        return row


def anchor(path: str, text: str, start: int, end: int) -> dict:
    """Lines ``start`` to ``end`` of a file, remembered by what they say and the function they sit in."""
    lines = text.replace("\r\n", "\n").split("\n")
    start, end = max(1, start), min(len(lines), max(start, end), start + LINES - 1)
    return {"path": path, "in": owner_of(_owners(text, Path(path).suffix.lower()), start, end), "start": start, "end": end,
            "lines": [line.rstrip() for line in lines[start - 1:end]]}


def needed(work) -> list[dict]:
    """The changed lines bite saw the check need, as what a promise rests on."""
    text = {file.path: (file.after or b"").decode("utf-8", "replace") for file in work.change.files}
    return [anchor(unit.path, text[unit.path], unit.start, max(unit.start, unit.end)) for unit in work.noticed if unit.kind == "edit"]


def find(rest: dict, text: str | None) -> tuple[int, int] | None:
    """Where those lines are now (from 1), or None when they no longer say the same."""
    if text is None:
        return None
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    block = rest["lines"]
    hits = [index for index in range(len(lines) - len(block) + 1) if lines[index] == block[0] and lines[index:index + len(block)] == block]
    if not hits:
        return None
    at = min(hits, key=lambda index: abs(index + 1 - rest["start"]))
    return at + 1, at + len(block)


def _text(project_root, path: str) -> str | None:
    try:
        return (Path(project_root) / path).read_bytes().decode("utf-8", "replace")
    except OSError:
        return None


def resting_on(rows: list[dict], path: str, text: str | None, spans: list[tuple[int, int]]) -> list[dict]:
    """The promises that rest on any of these lines of this file."""
    out = []
    for row in rows:
        if row["state"] == "retired":
            continue
        for rest in row["rests"]:
            if rest["path"].lower() != path.lower():
                continue
            place = find(rest, text)
            if place and any(first <= place[1] and place[0] <= last for first, last in spans):
                out.append(row)
                break
    return out


def note(rows: list[dict]) -> str:
    """The one short note about lines an agent reads or changes."""
    plural = len(rows) > 1 or any(len(rest["lines"]) > 1 for rest in rows[0]["rests"])
    parts = []
    for row in rows[:2]:
        chat = row["chat"].get("title") or ""
        parts.append(f"'{row['claim']}' ({(chat + ', ') if chat else ''}{day(row['at'])}), check: {row['check']['command'][:120]}")
    more = f" and {len(rows) - 2} more" if len(rows) > 2 else ""
    return f"Neyvia: {'these lines hold' if plural else 'this line holds'} up " + "; ".join(parts) + more + ". Keep that true, or say that it changes."


def check_now(store: Promises, row: dict, *, by: dict | None = None, seconds: float = 120.0, cancelled=None, unasked: bool = False) -> dict:
    """Run a promise's check in a copy of the project as it is now, and set its state."""
    project = Project(row["project"])
    check = Check.read(project, row["check"]["command"], cwd=str(project.root / row["check"]["folder"]), shell=row["check"]["shell"], limit_s=seconds)
    paths = [rest["path"] for rest in row["rests"]]
    run: Run | None = None
    with Copies(project, near=paths, hint=check.command) as copies:
        runner = Runner(project, check, [], copies, seconds=seconds, cancelled=cancelled, unasked=unasked)
        run = runner.start({})
        if not run.ok and run.status == "failed":
            run = runner.one({}, fresh=True)  # one bad run can be chance
    if run.status == "stopped":
        return store.set(row["id"], state="look", why="its check did not finish in time") or row
    if run.ok:
        fields = {"state": "holds", "checkedAt": _now(), "ms": run.ms, "why": "", "rests": [_follow(project, rest) for rest in row["rests"]]}
        return store.set(row["id"], **fields) or row
    return store.set(row["id"], state="broken", checkedAt=_now(), why=strip_secrets(run.tail(3))[:400], **({"brokenBy": by} if by else {})) or row


def _follow(project: Project, rest: dict) -> dict:
    """The promise still holds after its lines changed: it now rests on what the same function says."""
    text = _text(project.root, rest["path"])
    place = find(rest, text)
    if place:
        return {**rest, "start": place[0], "end": place[1]}
    if text is None or not rest.get("in"):
        return rest
    owner = next((row for row in _owners(text, Path(rest["path"]).suffix.lower()) if row[2] == rest["in"]), None)
    return anchor(rest["path"], text, owner[0], owner[1]) if owner else rest


def shown(row: dict) -> dict:
    """One promise for the list: where its lines are now, and its state in plain words."""
    places = []
    for rest in row["rests"]:
        place = find(rest, _text(row["project"], rest["path"]))
        places.append(f"{rest['path']} {place[0]}" + (f"-{place[1]}" if place and place[1] > place[0] else "") if place else f"{rest['path']} (changed since)")
    state = row["state"]
    if state == "holds" and any(place.endswith("(changed since)") for place in places):
        state = "look"
    words = {"holds": f"Holds, checked {day(row['checkedAt'])}", "look": "Needs a look: " + (row.get("why") or "its lines changed since it was checked"),
             "broken": "Broken" + (f" by {_by(row['brokenBy'])}" if row.get("brokenBy") else ""), "retired": "Retired: " + (row.get("why") or "")}[state]
    says = next((line.strip() for rest in row["rests"] for line in rest["lines"] if line.strip()), "")
    return {"id": row["id"], "claim": row["claim"], "state": state, "words": words, "restsOn": places, "says": says[:160], "project": row["project"], "projectName": Path(row["project"]).name, "check": row["check"]["command"], "chat": row["chat"],
            "at": row["at"], **({"brokenBy": row["brokenBy"]} if state == "broken" and row.get("brokenBy") else {})}


def _by(by: dict) -> str:
    chat = by.get("title") or ""
    return ", ".join(part for part in (f"chat {chat}" if chat else "", by.get("change") or "", day(by.get("at") or "")) if part)


ORDER = {"broken": 0, "look": 1, "holds": 2, "retired": 3}


def listing(store: Promises, project=None) -> list[dict]:
    rows = store.of(project) if project is not None else [row for root in store.projects() for row in store.of(root)]
    return sorted((shown(row) for row in rows if row["state"] != "retired"), key=lambda row: (ORDER[row["state"]], _reverse(row["at"])))


def _reverse(stamp: str) -> float:
    try:
        return -datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def screen(root, project: str = "", action: dict | None = None) -> dict:
    """The person's list (NxStillHolds.jsx): read it, check one again, or say that it changed on purpose."""
    from ..ui_command_bus import state_root
    store = Promises(state_root(root))
    if action:
        row = next((row for one in store.projects() for row in store.of(one) if row["id"] == action.get("id")), None)
        if row is None:
            raise ValueError("That claim is no longer in the list.")
        if action.get("do") == "again":
            check_now(store, row)
        elif action.get("do") == "retire" and str(action.get("why") or "").strip():
            store.set(row["id"], state="retired", why=strip_secrets(str(action["why"]))[:200], retiredAt=_now(), retiredBy={"title": "you"})
        else:
            raise ValueError("Choose again, or retire with what is true now.")
    if on_other_server(project, store.projects):  # no claim is kept there, and only looking at it signs in to that computer
        return {"ok": True, "promises": []}
    return {"ok": True, "promises": listing(store, Path(project) if project else None)}


def promises(store: Promises, folder, arguments: dict, *, chat: dict | None = None) -> dict:
    """The tool's verb: list (default), keep, check again, or retire."""
    project = Project(folder)
    if arguments.get("claim"):
        check = Check.read(project, arguments.get("check") or "", cwd=arguments.get("cwd") or "", shell=arguments.get("shell") or "auto")
        rests = []
        for place in arguments.get("files") or []:
            name, _, span = str(place).rpartition(":")
            if not name or not span.replace("-", "").isdigit():
                name, span = str(place), ""
            path = project.folder / name
            if on_other_server(path, lambda: (project.folder, project.root)):  # only looking at it signs in to that computer
                raise ProveError(f"{name} is not a file of this project.")
            path = path.resolve()
            if not path.is_file() or not path.is_relative_to(project.root):
                raise ProveError(f"{name} is not a file of this project.")
            text = path.read_bytes().decode("utf-8", "replace")
            first, _, last = span.partition("-")
            rests.append(anchor(path.relative_to(project.root).as_posix(), text, int(first or 1), int(last or first or len(text.splitlines()))))
        row = store.keep(project, arguments["claim"], check, rests, chat=chat, how="asked")
        row = check_now(store, row)
        if row["state"] != "holds":
            store.set(row["id"], state="retired", why="its check did not pass when it was made")
            return {"ok": False, "verdict": "refused", "line": f"Not kept: the check does not pass now, so it proves nothing. {row.get('why') or ''}".strip()}
        return {"ok": True, "verdict": "kept", "line": f"Kept: {row['claim']}.", "promise": shown(row)}
    if arguments.get("retire"):
        row = next((row for row in store.of(project) if row["id"] == arguments["retire"]), None)
        if row is None:
            raise ProveError("There is no promise with that id in this project.")
        why = strip_secrets(str(arguments.get("why") or ""))[:200]
        if not why:
            raise ProveError("Say in why what changed, so the person can read why this promise was given up.")
        store.set(row["id"], state="retired", why=why, retiredAt=_now(), retiredBy=chat or {})
        return {"ok": True, "verdict": "retired", "line": f"Retired: {row['claim']}. {why}"}
    rows = store.of(project)
    if arguments.get("again"):
        wanted = arguments["again"]
        picked = [row for row in rows if row["state"] != "retired" and (wanted in ("all", True) or row["id"] == wanted)]
        if not picked:
            raise ProveError("There is nothing to check again here.")
        until = time.monotonic() + float(arguments.get("seconds") or 300)
        for row in picked:
            if time.monotonic() < until:
                check_now(store, row, seconds=max(1.0, until - time.monotonic()))
    listed = listing(store, project)
    count = {state: sum(row["state"] == state for row in listed) for state in STATES}
    if not listed:
        line = "No promises are kept for this project yet. One is kept when you give claim, check and files" + (
            ", or when a turn ends with a claim its check was seen to need." if os.name == "nt" else ".")  # no check runs unasked elsewhere
    else:
        parts = [f"{count['broken']} broken" if count["broken"] else "", f"{count['look']} {'needs' if count['look'] == 1 else 'need'} a look" if count["look"] else "",
                 f"{count['holds']} still hold{'s' * (count['holds'] == 1)}" if count["holds"] else ""]
        line = ", ".join(part for part in parts if part) + "."
    return {"ok": True, "verdict": "broken" if count["broken"] else "look" if count["look"] else "holds", "line": line, "promises": listed[:40]}


def contracts() -> dict[str, bool]:
    """Driven on a throwaway project: kept, noticed on edit, broken by name, followed, and refused when its check fails."""
    import tempfile
    from ..agent_cleanup import remove_tree
    from .contracts import PY, SHOP, make
    from .tool import call
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    try:
        project, _ = make(root, SHOP, {})
        store, shop = Promises(root / "state"), project / "shop.py"
        kept = promises(store, project, {"claim": "Shipping costs 5", "check": PY, "files": ["shop.py:12-13"]}, chat={"id": "a", "title": "Shipping"})
        text = shop.read_text()
        on_it = resting_on(store.of(project), "shop.py", text, [(13, 13)])
        beside = resting_on(store.of(project), "shop.py", text, [(9, 9)])
        shop.write_text("import os\n\n" + text.replace("return 5", "return 6"))
        looks = promises(store, project, {})["verdict"]
        broken = check_now(store, store.of(project)[0], by={"title": "Discounts", "change": "shop.py 15", "at": _now()})
        told = shown(broken)["words"]
        shop.write_text("import os\n\n" + text.replace("return 5", "return 10 // 2"))
        again = check_now(store, store.of(project)[0])
        refused = promises(store, project, {"claim": "Shipping is free", "check": "python -c \"raise SystemExit(1)\"", "files": ["shop.py:12-13"]})
        ask = {"do": "bite", "claim": "Shipping costs 7", "check": PY, "seconds": 120}
        half = call(ask, folder=project, state_root=root / "state")
        shop.write_text(text.replace("return 5", "return 7"))
        (project / "check.py").write_text("import shop\nassert shop.ship(1) == 7\n")
        whole = call(ask, folder=project, state_root=root / "state")
        return {"a promise is kept, and only an edit of its own lines raises it": bool(kept["ok"] and on_it and not beside and "Shipping costs 5" in note(on_it)),
                "a broken promise names the chat and the change": looks == "look" and broken["state"] == "broken" and "chat Discounts" in told and "shop.py 15" in told,
                "a promise follows its lines when the check still passes": again["state"] == "holds" and any("10 // 2" in line for rest in again["rests"] for line in rest["lines"]),
                "a claim whose check fails is not kept": refused["ok"] is False and len(listing(store, project)) == 2,
                "a claim given with bite is kept once the check needs every part of the change": half["verdict"] == "unproven" and "promise" not in half and whole["promise"]["claim"] == "Shipping costs 7"}
    finally:
        remove_tree(str(root))
