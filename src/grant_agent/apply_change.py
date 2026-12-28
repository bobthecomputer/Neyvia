"""Apply update for one change: a branch, some commits or a few files, laid over the RUNNING release and nothing else.

Several chats work in one checkout. It holds their unfinished edits and can lack code the app already runs, so building
a release from it ships half-done work and rolls the app back. Here the running release is the base:

1. ``freeze`` names the change exactly: per file, what it was before and what it is now, as git objects (so an edit made
   while the update runs is not picked up).
2. ``plan`` lays each file over the running copy with a three-way merge. Two changes to the same lines stop it, with both
   sides and their lines named. Generated files are never merged: they are made again from what they come from.
3. ``build`` links the running release into a new one, writes only the changed files, makes the generated files that the
   change touches again and bundles the screens only when a screen file changed.
4. ``neyvia_apply.run`` tries it on a spare port, switches and goes back by itself, as for every update.

``stop_if_running_only`` is the other half: a normal Apply stops when the running release holds code its checkout lacks.
"""
from __future__ import annotations

import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from . import neyvia_apply as update
from . import git_look
from .subprocess_utils import hidden_windows_subprocess_kwargs

# Made from other files by a script; a difference here is never a collision.
GENERATED = re.compile(r"config/(?:neyvia\.modules|fixcl_manual_cache)\.json|MODULES\.md|modules/[^/]+/README\.md|"
                       r"docs/architecture/component-[^/]+|manuals/[^/]+\.manual\.json|"
                       r"plugins/neyvia(?:-core)?/(?:case-)?skills/neyvia[^/]*/SKILL\.md|plugins/neyvia/core/.+|"
                       r"plugins/harness-mods/[^/]+/(?:INSTRUCTIONS\.md|parity\.json)")
BLOCK = re.compile(rb"# BEGIN GENERATED (\w+)\n.*?# END GENERATED \1", re.DOTALL)
MARK = 23  # conflict marker length: longer than any ruler a file draws with < = >
SKIP_FOLDERS = {"__pycache__", "node_modules", ".git", ".agent_control", ".neyvia"}
# What the interface bundle reads outside web/, whatever the imports say.
BUILD_FILES = ("vite.config.mjs", "package.json", "scripts/release-contracts.mjs", "scripts/build_interface.mjs")
SCREEN_CODE = (".js", ".jsx", ".mjs", ".ts", ".tsx")


class Refused(RuntimeError):
    """The change cannot be laid over the running app. The message is for the person; nothing was changed."""


def _git(tree: Path, *args: str, data: bytes | None = None, ok: bool = True) -> bytes:
    done = git_look.either(tree, *args, input=data, capture_output=True, timeout=300)
    if ok and done.returncode:
        raise Refused(f"git {args[0]} failed: " + done.stderr.decode("utf-8", "replace").strip()[:400])
    return done.stdout if not done.returncode else b""


def _lf(data: bytes | None) -> bytes | None:
    """Text with one kind of line ending; a binary file as it is."""
    return data if data is None or b"\0" in data[:8000] else data.replace(b"\r\n", b"\n")


def _blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def in_release(name: str) -> bool:
    """Whether a release carries this file (the packaging of neyvia_apply.build_service and the screen sources)."""
    if SKIP_FOLDERS.intersection(name.split("/")) or name.endswith(".pyc") or name.startswith("scripts/evidence/"):
        return False
    return (name.startswith(("scripts/", "web/src/", "web/public/")) or name in update.INTERFACE_FILES
            or name in update.RELEASE_PROOF_SUPPORT or any(name.startswith(part + "/") for part in update.BACKEND_PARTS))


# ---------------------------------------------------------------- the change

def home_of(tree: Path, port: int = update.PORT) -> Path:
    """The folder whose releases the app on this port runs; the main checkout when nothing runs there yet."""
    promote = update._promote(tree)
    pid = promote._port_owner(port)
    found = re.search(r'([A-Za-z]:[^"]*?)[\\/]\.agent_control[\\/]releases[\\/]', promote._command_line(pid) if pid else "")
    if found:
        return Path(found.group(1).rsplit(" ", 1)[-1] if not Path(found.group(1)).is_dir() else found.group(1)).resolve()
    return Path(_git(tree, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()).parent.resolve()


def freeze(tree: Path, *, branch: str = "", commits: str = "", files: list[str] | None = None, since: str = "",
           home: Path | None = None) -> dict:
    """The change as git objects: {tree, title, base, tip, entries: [{name, base, ours}]}; a missing side is None."""
    tree = tree.resolve()
    if sum(map(bool, (branch, commits, files))) != 1:
        raise Refused("Say what to ship with one of: a branch, a commit range, or files.")
    commit = lambda rev: _git(tree, "rev-parse", "--verify", rev + "^{commit}").decode().strip()  # noqa: E731
    if files:
        return _freeze_files(tree, files, commit(since or "HEAD"))
    if branch:
        tip = commit(branch)
        other = commit(since) if since else _git(home or tree, "rev-parse", "HEAD").decode().strip()
        base = _git(tree, "merge-base", tip, other, ok=False).decode().strip()
        title = branch
    else:
        first, dots, last = commits.partition("..")
        tip = commit((last.lstrip(".") or "HEAD") if dots else first)
        base = commit(first) if dots else _git(tree, "rev-parse", "--verify", tip + "^").decode().strip()
        if last.startswith("."):
            base = _git(tree, "merge-base", base, tip).decode().strip()
        here = _git(tree, "branch", "--show-current").decode().strip()
        def said(rev: str) -> str:  # this title is read weeks later in another release's plan, where HEAD says nothing
            return here or tip[:9] if rev in {"", "HEAD"} else rev[:9] if re.fullmatch(r"[0-9a-f]{10,40}", rev) else rev
        title = f"{said(first)}..{said(last.lstrip('.'))}" if dots else _git(tree, "log", "-1", "--format=%h %s", tip).decode("utf-8", "replace").strip()
    if not base:
        raise Refused(f"{title} has no commit in common with the checkout. Name where it starts with --since.")
    rows = _git(tree, "diff", "--raw", "-z", "--no-renames", "--abbrev=40", base, tip).decode("utf-8", "surrogateescape").split("\0")
    entries = []
    for info, name in zip(rows[::2], rows[1::2]):
        old_mode, new_mode, old, new, _ = info.lstrip(":").split(" ")
        if {old_mode, new_mode} & {"120000", "160000"}:
            raise Refused(f"{name} is a link or a submodule, which a release does not carry.")
        entries.append({"name": name, "base": None if set(old) == {"0"} else old, "ours": None if set(new) == {"0"} else new})
    if not entries:
        raise Refused(f"{title} changes nothing since {base[:9]}. Name where it starts with --since.")
    return {"id": uuid.uuid4().hex[:12], "tree": str(tree), "title": title, "base": base, "tip": tip, "entries": entries}


def _freeze_files(tree: Path, files: list[str], base: str) -> dict:
    names = []
    for given in files:
        path = Path(given) if Path(given).is_absolute() else tree / given
        try:
            name = path.resolve().relative_to(tree).as_posix()
        except ValueError:
            raise Refused(f"{given} is outside {tree}.") from None
        if path.is_dir():
            inside = _git(tree, "ls-files", "-co", "--exclude-standard", "-z", "--", name)
            names += [row for row in inside.decode("utf-8", "surrogateescape").split("\0") if row]
        else:
            names.append(name)
    names = sorted(set(names))
    before = _blobs_at(tree, base, names)
    here = [name for name in names if (tree / name).is_file()]
    written = _git(tree, "hash-object", "-w", "--stdin-paths", data="\n".join(here).encode()).decode().split() if here else []
    ours = dict(zip(here, written))
    unknown = [name for name in names if name not in ours and name not in before]
    if unknown:
        raise Refused("Not in this folder, and not in git before it: " + ", ".join(unknown[:10]))
    entries = [{"name": name, "base": before.get(name), "ours": ours.get(name)} for name in names]
    return {"id": uuid.uuid4().hex[:12], "tree": str(tree), "title": names[0] if len(names) == 1 else f"{len(names)} files from {tree.name}",
            "base": base, "tip": None, "entries": entries}


def _blobs_at(tree: Path, commit: str, names) -> dict[str, str]:
    """{name: git object} for those of the names that a commit has. The names never go on git's command line: Windows
    allows 32,767 characters there, which one large folder is past ("file name too long", WinError 206)."""
    wanted = set(names)
    rows = _git(tree, "ls-tree", "-r", "-z", commit).decode("utf-8", "surrogateescape").split("\0") if wanted else []
    return {name: info.split()[2] for info, _, name in (row.partition("\t") for row in rows if row) if name in wanted}


class _Blobs:
    """File contents of git objects, read in one call each way: as stored, and as a checkout writes them."""

    def __init__(self, tree: Path, wanted: list[tuple[str, str]]):
        self.stored = self._read(tree, wanted, "--batch={}")
        self.written = self._read(tree, wanted, "--filters", "--batch={}")

    @staticmethod
    def _read(tree, wanted, *flags):
        # With --filters git prints the stored size, not the size of what follows, so each header is a mark of our own.
        rows = sorted({row for row in wanted if row[0]})
        if not rows:
            return {}
        mark = uuid.uuid4().hex
        request = "".join(f"{blob} {name}\n" for blob, name in rows).encode("utf-8", "surrogateescape")
        flags = [flag.format("%(objectname) " + mark + " %(rest)") for flag in flags]
        output = _git(tree, "cat-file", *flags, data=request)
        head = re.compile(rb"([0-9a-f]{40}) " + mark.encode() + rb" ([^\n]*)\n")
        found = list(head.finditer(output))
        ends = [match.start() for match in found[1:]] + [len(output)]
        return {(match[1].decode(), match[2].decode("utf-8", "surrogateescape")): output[match.end():end - 1]
                for match, end in zip(found, ends)}


# ---------------------------------------------------------------- what runs now

class Running:
    """The bytes the app runs now: the service half of its release and the sources its screens were built from."""

    def __init__(self, home: Path, state: dict, tree: Path | None = None):
        releases = update.releases_dir(home)
        self.home, self.state = home, state
        self.code = update.read_json(releases / str(state["code"]) / "release.json")
        self.web = update.read_json(releases / str(state.get("web")) / "release.json")
        if state.get("pid", 1) is None:
            raise Refused("The app does not answer on its port right now, so it may be restarting for another update. Try again in a minute.")
        if not self.code or not self.web:
            raise Refused("The running app is not a release Neyvia knows (started from a source folder?). "
                          "Start it through its launcher first.")
        self.backend = Path(self.code["entry"]).parents[1]
        self.catalog = dict((self.code.get("payloadHashes") or {}).get("backend") or {})
        self.trees = [path for path in dict.fromkeys((home, tree)) if path]
        self._screens = None
        self.lost_screens: list[str] = []

    @property
    def stamp(self) -> str:
        return self.state["code"]

    def carried(self) -> dict:
        """Files that came from a shipped change, not from the checkout: {name: {sha, blob, title, tree}}."""
        return {**{name: row for name, row in (self.code.get("carried") or {}).items() if update.kind_of(name) != "interface"},
                **{name: row for name, row in (self.web.get("carried") or {}).items() if update.kind_of(name) == "interface"}}

    def screens(self) -> dict[str, Path]:
        """{name: file} for everything the running screens were built from.

        A release made here keeps that folder (screen-source). Another one, made by hand or by an older Apply, recorded
        only the hashes: its backend/web copy can lack files (15 Dec: eight untracked ones) and the folder it was built
        from can be gone, so each file is found by its hash. One that is nowhere on this PC is in ``lost_screens``."""
        if self._screens is None:
            part = update.releases_dir(self.home) / str((self.web.get("parts") or {}).get("interface") or self.web["stamp"])
            kept = part / "screen-source"
            if (kept / "web/index.html").is_file():
                self._screens = {name: kept / name for name in _walk(kept)}
            else:
                self._screens = self._found_by_hash(part)
        return self._screens

    def _found_by_hash(self, part: Path) -> dict[str, Path]:
        control = self.home / ".agent_control"
        releases = sorted((folder for folder in update.releases_dir(self.home).iterdir() if folder != part), reverse=True)
        roots = list(dict.fromkeys([part / "backend", self.backend, *sorted(control.glob("screen-source-*"), reverse=True),
                                    *sorted(control.glob("overlay-*/ship"), reverse=True), *self.trees,
                                    *(folder / inside for folder in releases for inside in ("screen-source", "backend"))]))
        recorded = {name: digest for name, digest in (self.web.get("sourceHashes") or {}).items()
                    if update.kind_of(name) in {"interface", "both"} and not SKIP_FOLDERS.intersection(name.split("/"))}

        def look(name: str) -> Path | None:
            for root in roots:
                try:
                    if _file_sha(root / name) == recorded[name]:
                        return root / name
                except OSError:
                    continue
            return None
        with ThreadPoolExecutor(max_workers=16) as pool:
            found = {name: path for name, path in zip(recorded, pool.map(look, recorded)) if path}
        found |= self._from_git({name: digest for name, digest in recorded.items() if name not in found})
        self.lost_screens = sorted(name for name in recorded if name not in found and ".test." not in name)
        return found | {name: self.backend / name for name in BUILD_FILES if name not in found and (self.backend / name).is_file()}

    def _from_git(self, wanted: dict[str, str]) -> dict[str, Path]:
        """Versions that are in no folder any more, from the commits of every branch."""
        if not wanted:
            return {}
        asked = "".join(f"{name}\n" for name in ["--", *wanted]).encode("utf-8", "surrogateescape")  # see _blobs_at
        log = _git(self.home, "log", "--all", "--format=", "--raw", "--no-renames", "--abbrev=40", "-z", "--stdin", data=asked, ok=False)
        fields = log.decode("utf-8", "surrogateescape").replace("\n", "").split("\0")
        versions = [(blob, name) for info, name in zip(fields[::2], fields[1::2]) for blob in info.lstrip(":").split(" ")[2:4] if set(blob) != {"0"}]
        blobs = _Blobs(self.home, versions)
        self._kept = tempfile.TemporaryDirectory(prefix="neyvia-screens-", ignore_cleanup_errors=True)
        found = {}
        for (blob, name), stored in blobs.stored.items():
            for data in (stored, blobs.written[(blob, name)], stored.replace(b"\n", b"\r\n")):
                if name not in found and update._sha(data) == wanted[name]:
                    found[name] = Path(self._kept.name, name)
                    found[name].parent.mkdir(parents=True, exist_ok=True)
                    found[name].write_bytes(data)
        return found

    def read(self, name: str) -> bytes | None:
        path = self.screens().get(name) if update.kind_of(name) == "interface" else None
        path = path or self.backend / name
        return path.read_bytes() if path.is_file() else None

    def older(self, name: str):
        """The versions of one file in the releases before this one, newest first."""
        for folder in sorted(update.releases_dir(self.home).iterdir(), reverse=True):
            if folder.name < self.stamp:
                for copy in (folder / "screen-source" / name, folder / "backend" / name):
                    if copy.is_file():
                        yield copy.read_bytes()
                        break


def _walk(root: Path) -> list[str]:
    names, folders = [], [("", root)]
    while folders:
        prefix, folder = folders.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP_FOLDERS and not entry.is_junction():
                        folders.append((prefix + entry.name + "/", Path(entry.path)))
                elif entry.is_file(follow_symlinks=False) and not entry.name.endswith(".pyc"):
                    names.append(prefix + entry.name)
    return sorted(names)


# ---------------------------------------------------------------- one file

def _merge(live: bytes, base: bytes, ours: bytes) -> tuple[bytes, list[dict]]:
    """git's three-way merge on line-feed text: (result, places both sides changed)."""
    with tempfile.TemporaryDirectory(prefix="neyvia-merge-") as folder:
        paths = [Path(folder, name) for name in ("running", "before", "yours")]
        for path, data in zip(paths, (live, base, ours)):
            path.write_bytes(data)
        done = subprocess.run(["git", "merge-file", "-p", "--diff3", f"--marker-size={MARK}", *map(str, paths)],
                              capture_output=True, timeout=120, **hidden_windows_subprocess_kwargs())
    if done.returncode == 0:
        return done.stdout, []
    if done.returncode < 0 or done.returncode > 127:
        return live, [{"running": [], "yours": [], "runningAt": None, "yoursAt": None}]
    places, part, hunk = [], None, {}
    for line in done.stdout.split(b"\n"):
        if line.startswith(b"<" * MARK):
            part, hunk = "running", {"running": [], "before": [], "yours": []}
        elif part and line.startswith(b"|" * MARK):
            part = "before"
        elif part and line.startswith(b"=" * MARK):
            part = "yours"
        elif part and line.startswith(b">" * MARK):
            places.append(hunk)
            part = None
        elif part:
            hunk[part].append(line)
    for side, whole in (("running", live.split(b"\n")), ("yours", ours.split(b"\n"))):
        cursor = 0
        for place in places:
            block = place[side]
            at = next((i for i in range(cursor, len(whole) - len(block) + 1) if whole[i:i + len(block)] == block), None) if block else None
            place[side + "At"] = at + 1 if at is not None else None
            cursor = at + len(block) if at is not None else cursor
            place[side] = [line.decode("utf-8", "replace") for line in block]
    return done.stdout, [{key: place[key] for key in ("running", "yours", "runningAt", "yoursAt")} for place in places]


def _merge_json(live, base, ours):
    """Two sets of edits to one JSON object, key by key. Raises ValueError when both changed the same value."""
    if live == ours or ours == base:
        return live
    if live == base:
        return ours
    if not all(isinstance(value, dict) for value in (live, base, ours)):
        raise ValueError("both changed")
    missing = object()
    merged = {}
    for key in dict.fromkeys([*live, *ours]):
        sides = [value.get(key, missing) for value in (live, base, ours)]
        value = _merge_json(*sides)
        if value is not missing:
            merged[key] = value
    return merged


def lay(name: str, live: bytes | None, base: bytes | None, ours: bytes | None) -> tuple[str, bytes | None, list[dict]]:
    """One file of the change over the running copy (line-feed text): how it goes in, the result, the collisions.

    how: same (already runs) | new | yours (the running copy is what the change started from) | merged | removed | collision"""
    if live == ours:
        return "same", ours, []
    if ours is None:
        return ("removed", None, []) if live == base else ("collision", live, [])
    if live is None:  # with a base: another shipped change removed it (``plan`` drops the base of a file the app never had)
        return ("new", ours, []) if base is None else ("collision", None, [])
    if live == base:
        return "yours", ours, []
    if b"\0" in live[:8000] + ours[:8000]:
        return "collision", live, []
    # The part of a file that a script writes is written again after the merge.
    blocks = {match[1]: match[0] for match in BLOCK.finditer(ours)}
    same = lambda data: BLOCK.sub(lambda match: blocks.get(match[1], match[0]), data)  # noqa: E731
    merged, places = _merge(same(live), same(base or b""), ours)
    if places and name.endswith(".json"):
        try:
            sides = [json.loads(data) if data else {} for data in (live, base, ours)]
            if (json.dumps(sides[0], indent=2, ensure_ascii=False) + "\n").encode() == live:
                return "merged", (json.dumps(_merge_json(*sides), indent=2, ensure_ascii=False) + "\n").encode(), []
        except ValueError:
            pass
    if places:
        return "collision", live, places
    # The running copy can already have every change of it, and the change can already have everything the running copy has.
    return ("same" if merged == live else "yours" if merged == ours else "merged"), merged, []


def _like(data: bytes, pattern: bytes | None) -> bytes:
    """``data`` (line-feed text) with the line endings of ``pattern``."""
    if pattern is None or b"\0" in data[:8000]:
        return data
    return data.replace(b"\n", b"\r\n") if pattern.count(b"\r\n") * 2 > pattern.count(b"\n") else data


# ---------------------------------------------------------------- the plan

def plan(home: Path, change: dict, state: dict) -> dict:
    """What laying ``change`` over the running release does, file by file. Reads only."""
    tree = Path(change["tree"])
    running = Running(home, state, tree)
    carried = running.carried()
    own = _own_ships(tree, change, carried)
    entries = [row for row in change["entries"] if in_release(row["name"])] + _taken_back(tree, change, carried, own)
    outside = sorted(row["name"] for row in change["entries"] if not in_release(row["name"]))
    lives = {row["name"]: running.read(row["name"]) for row in entries}
    bases = _earlier_versions(tree, change, entries, lives, running)
    absent = {row["name"] for row in entries if row["base"] and lives[row["name"]] is None
              and (row["name"] not in carried or carried[row["name"]].get("tip") in own)}
    bases |= dict.fromkeys(absent)
    blobs = _Blobs(tree, [(blob, row["name"]) for row in entries for blob in (bases[row["name"]], row["ours"])])
    rows, generated = [], []
    for row in entries:
        name, live = row["name"], lives[row["name"]]
        ours = _lf(blobs.stored.get((row["ours"], name)))
        if GENERATED.fullmatch(name):
            generated.append({"name": name, "ours": row["ours"], "same": _lf(live) == ours})
            continue
        base = _lf(blobs.stored.get((bases[name], name)))
        how, data, places = lay(name, _lf(live), base, ours)
        item = {"name": name, "how": how, "places": places, "blob": row["ours"], "base": bases[name],
                "gone": "you" if ours is None else "app" if live is None else None}
        if how in {"new", "yours"}:  # the bytes a checkout of this change holds
            item["data"] = blobs.written[(row["ours"], name)]
        elif how == "merged":
            item["data"] = _like(data, live)
        rows.append(item)
    live_rows = [row for row in rows if row["how"] not in {"same", "collision"}]
    merged = {row["name"]: row.get("data") for row in live_rows}
    changes_screens = lambda: any(update.kind_of(name) in {"interface", "both"} for name in merged)  # noqa: E731
    imports = {"outside": set(), "missing": {}}
    if merged and not any(row["how"] == "collision" for row in rows):
        imports = screen_imports(running, merged)
        while changes_screens() and (along := _taken_along(tree, change, imports["missing"], carried, own)):
            rows += along
            live_rows += along
            absent |= {row["name"] for row in along}
            merged |= {row["name"]: row["data"] for row in along}
            imports = screen_imports(running, merged)
    names = {row["name"] for row in live_rows}
    result = {"title": change["title"], "tree": change["tree"], "base": change["base"], "tip": change["tip"], "stamp": running.stamp,
              "web": state.get("web"), "rows": rows, "generated": generated, "outside": outside,
              "collisions": [row for row in rows if row["how"] == "collision"], "running": running}
    result["absent"] = sorted(absent & {row["name"] for row in live_rows})
    result["blocked"] = [f"{row['name']}: {_collision_words(result, row, carried)}" for row in result["collisions"]]
    screens = {name for name in names if update.kind_of(name) in {"interface", "both"}}
    if names and not result["blocked"]:
        screens |= names & imports["outside"]
        result["screenInputs"] = sorted(imports["outside"])
        result["blocked"] += [*_lost_words(running), *_missing_words(tree, imports["missing"])] if screens else []
        if names & {"config/neyvia_manuals.json", "manuals/cl/neyvia.cl"}:
            result["blocked"] += _unlinked_manuals(result)
        facts, broken = read_code(merged)
        result["blocked"] += broken or missing_names(running, merged, facts)
    groups = {"interface": sorted(screens), "checks": sorted(name for name in names if update.kind_of(name) == "checks"),
              "service": sorted(name for name in names if update.kind_of(name) in {"service", "both"}),
              "scripts": sorted(name for name in names if update.kind_of(name) == "tools")}
    result["groups"] = groups
    return result


def _lost_words(running: Running) -> list[str]:
    names = running.lost_screens
    if not names:
        return []
    return [f"{', '.join(names[:8])}{f' and {len(names) - 8} more' if len(names) > 8 else ''}: the running screens ({running.web['stamp']}) were built "
            "from a version that is nowhere on this PC any more, not in a release, a checkout or a commit. Building the screens again would put "
            "another version in. Commit the right version on any branch, then ship again"]


def _unlinked_manuals(plan: dict) -> list[str]:
    """The module map stops on a manual the Neyvia manual does not lead to, minutes into the build (15 Dec: two new ones)."""
    from .module_map import OWNERS_OWN
    entry = _current(plan, "manuals/cl/neyvia.cl") or b""
    ids = [row["id"] for row in json.loads(_current(plan, "config/neyvia_manuals.json") or b"{}").get("manuals", [])]
    names = [name for name in ids if name != OWNERS_OWN and f"id='{name}'".encode() not in entry]
    return [f"manuals/cl/neyvia.cl has no line that leads to the manual{'s' if len(names) > 1 else ''} {', '.join(names)}. Add one to its module-manuals chapter"] if names and entry else []


def _own_ships(tree: Path, change: dict, carried: dict) -> set:
    """The commits at which earlier versions of this same work were put in the app."""
    tips = {row["tip"] for row in carried.values() if row.get("tip")} - {change["tip"]} if change.get("tip") else ()
    return {tip for tip in tips if _git(tree, "merge-base", tip, change["tip"], ok=False).decode().strip() == tip}


def _taken_back(tree: Path, change: dict, carried: dict, own: set) -> list[dict]:
    """Files an earlier ship of this same work put in the app and that the work has since dropped or put back: against
    its starting point they look untouched, so the change itself does not list them."""
    listed = {row["name"] for row in change["entries"]}
    names = sorted(name for name, row in carried.items() if row.get("tip") in own and name not in listed)
    if not names:
        return []
    now = _blobs_at(tree, change["tip"], names)
    return [{"name": name, "base": carried[name].get("blob"), "ours": now.get(name)} for name in names if carried[name].get("blob") != now.get(name)]


def _earlier_versions(tree: Path, change: dict, entries: list[dict], lives: dict, running: Running) -> dict:
    """Per file, the version the change starts from as the running app knows it: the newest one both have had.

    Shipping the same branch a second time: the app already runs an earlier version of it, so the part shipped before
    is not a collision with itself. A branch that took over another chat's shipped file (15 Dec, the phone update) starts
    from the release it took it from, also when the app has had a newer version since."""
    carried = running.carried()
    bases = {row["name"]: row["base"] for row in entries}
    asked = [row["name"] for row in entries if lives[row["name"]] is not None and _blob_id(_lf(lives[row["name"]])) not in {row["base"], row["ours"]}]
    seen: dict[str, set] = {name: set() for name in asked}
    if asked and change.get("tip"):
        log = _git(tree, "log", "--format=", "--raw", "--no-renames", "--abbrev=40", "-z", f"{change['base']}..{change['tip']}")
        fields = log.decode("utf-8", "surrogateescape").lstrip("\n").split("\0")
        for info, name in zip(fields[::2], fields[1::2]):
            if name in seen:
                seen[name].update(info.strip().lstrip(":").split(" ")[2:4])
    # {what the version says: its git object}. Git holds some files with CRLF, so the object's own number does not tell.
    history: dict[str, dict] = {name: {} for name in asked}
    for (blob, name), data in _Blobs._read(tree, [(blob, name) for name in asked for blob in seen[name] if set(blob) != {"0"}], "--batch={}").items():
        history[name][_blob_id(_lf(data))] = blob
    for name in asked:
        earlier = carried.get(name) or {}
        running_id = _blob_id(_lf(lives[name]))
        if running_id in history[name]:
            bases[name] = history[name][running_id]
        elif earlier.get("blob") and (earlier["blob"] in seen[name] or not change.get("tip") and earlier.get("tree") == change["tree"]):
            bases[name] = earlier["blob"]
        elif history[name]:
            ids = (_blob_id(_lf(data)) for data in running.older(name))
            bases[name] = next((history[name][number] for number in ids if number in history[name]), bases[name])
    return bases


IMPORT = re.compile(r"""^[ \t]*(?:import|export)\b[^;'"]*?\bfrom\s*['"](\.[^'"\n]+)['"]|^[ \t]*import\s*['"](\.[^'"\n]+)['"]|"""
                    r"""\bimport\(\s*(?:/\*.*?\*/\s*)?['"](\.[^'"\n]+)['"]\s*\)|^[ \t]*@import\s+(?:url\()?['"](\.[^'"\n]+)['"]|"""
                    r"""new URL\(\s*['"](\.[^'"\n]+)['"]\s*,\s*import\.meta\.url""", re.MULTILINE)


def screen_imports(running: Running, merged: dict) -> dict:
    """Every relative import in the screens after the change: which files outside web/ they read, and which are nowhere.

    15 Dec: eight screen files lived only in the folder the screens had been built from. The bundle failed on them
    minutes later, with one name at a time."""
    screens = running.screens()
    files = {name for name in (set(screens) | set(merged)) if merged.get(name, b"") is not None or name not in merged}
    def text(name):
        data = merged[name] if name in merged else screens[name].read_bytes()
        return data.decode("utf-8", "replace")
    code = [name for name in files if name.startswith("web/src/") and name.endswith((*SCREEN_CODE, ".css")) and ".test." not in name]
    with ThreadPoolExecutor(max_workers=8) as pool:
        texts = dict(zip(code, pool.map(text, code)))
    outside, missing = set(), {}
    for name in sorted(code):
        for match in IMPORT.finditer(texts[name]):
            target = next(group for group in match.groups() if group).split("?", 1)[0].split("#", 1)[0]
            path = os.path.normpath(os.path.join(os.path.dirname(name), target)).replace("\\", "/")
            options = _spellings(path)
            hit = next((option for option in options if option in files), None)
            if hit is None and not path.startswith("web/"):
                hit = next((option for option in options if (running.backend / option).is_file() and merged.get(option, b"") is not None), None)
            if hit is None:
                missing.setdefault(path, []).append(name)
            elif not hit.startswith("web/"):
                outside.add(hit)
    return {"outside": outside, "missing": missing}


def _spellings(path: str) -> list[str]:
    return [path, *(path + suffix for suffix in (*SCREEN_CODE, ".css", ".json")), *(path + "/index" + suffix for suffix in SCREEN_CODE)]


def _taken_along(tree: Path, change: dict, missing: dict, carried: dict, own: set) -> list[dict]:
    """Screen files the change imports, that its branch has had since before its first commit and the app never had."""
    if not missing or not change.get("tip"):
        return []
    there = _blobs_at(tree, change["tip"], (name for path in missing for name in _spellings(path)))
    names = [next((name for name in _spellings(path) if name in there), None) for path in missing]
    names = [name for name in names if name and (name not in carried or carried[name].get("tip") in own)]
    written = _Blobs(tree, [(there[name], name) for name in names]).written
    return [{"name": name, "how": "new", "places": [], "blob": there[name], "base": None, "gone": None, "data": written[(there[name], name)]} for name in names]


def _missing_words(tree: Path, missing: dict) -> list[str]:
    lines = []
    for path, users in sorted(missing.items()):
        here = next((name for name in _spellings(path) if (tree / name).is_file()), None)
        lines.append(f"{path}: {', '.join(users[:3])} import{'s' if len(users) == 1 else ''} it, and neither the running app nor your change has it"
                     + (f". {here} is in {tree.name}: ship it too" if here else ""))
    return lines


# ---------------------------------------------------------------- in words

def _collision_words(plan: dict, row: dict, carried: dict) -> str:
    release = f"the running app ({plan['stamp']}{', ' + carried[row['name']]['title'] if row['name'] in carried else ''})"
    yours = plan["title"]
    tree = Path(plan["tree"])
    if plan["tip"]:
        last = _git(tree, "log", "-1", "--format=%h %s", f"{plan['base']}..{plan['tip']}", "--", row["name"], ok=False)
        yours = f"{plan['title']} ({last.decode('utf-8', 'replace').strip()[:90]})" if last.strip() else yours
    if row["gone"] == "you":
        return f"{yours} deletes it, but {release} has other changes in it"
    if row["gone"] == "app":
        return f"{release} removed this file, and {yours} edits it"
    if not row["places"]:
        return f"{release} and {yours} both changed it, and it cannot be merged by lines"
    def side(place, who):
        lines = [line for line in place[who] if line.strip()] or ["(lines removed)"]
        at = f"line {place[who + 'At']}" if place[who + "At"] else "here"
        return f"{at}: {lines[0].strip()[:110]}" + (f" (+{len(lines) - 1} more)" if len(lines) > 1 else "")
    shown = row["places"][:4]
    more = f"\n    and {len(row['places']) - 4} more places" if len(row["places"]) > 4 else ""
    return (f"both sides changed the same lines in {len(row['places'])} place{'s' if len(row['places']) > 1 else ''}"
            + "".join(f"\n    {release} {side(place, 'running')}\n    {yours} {side(place, 'yours')}" for place in shown) + more)


def words(plan: dict, files: int = 12) -> list[str]:
    """The plan in plain words, one line each."""
    rows = {how: [row["name"] for row in plan["rows"] if row["how"] == how] for how in ("new", "yours", "merged", "removed", "same")}
    going = rows["new"] + rows["yours"] + rows["merged"] + rows["removed"]
    some = lambda names: ", ".join(names[:files]) + (f" and {len(names) - files} more" if len(names) > files else "")  # noqa: E731
    count = lambda names, word: f"{len(names)} {word}{'' if len(names) == 1 else 's'}"  # noqa: E731
    lines = [f"Ship {plan['title']} over the running release {plan['stamp']}."]
    if rows["yours"]:
        lines.append(f"{count(rows['yours'], 'file')} changed by you only: {some(rows['yours'])}")
    if rows["merged"]:
        lines.append(f"{count(rows['merged'], 'file')} merged with other changes the app already runs: {some(rows['merged'])}")
    if rows["new"]:
        lines.append(f"{count(rows['new'], 'new file')}: {some(rows['new'])}")
    if plan["absent"]:
        lines.append(f"Of these, older than your change but not in the running app, so the whole file goes in: {some(plan['absent'])}")
    if rows["removed"]:
        lines.append(f"{count(rows['removed'], 'file')} removed: {some(rows['removed'])}")
    if rows["same"]:
        lines.append(f"{count(rows['same'], 'file')} already in the running app.")
    if plan["outside"]:
        desktop = [name for name in plan["outside"] if name.startswith(("src-tauri/", "rust/", "desktop-ui/"))]
        lines.append(f"{count(plan['outside'], 'file')} not part of the running app (docs, tests, notes), left out."
                     + (f" {len(desktop)} of them belong to the desktop window, which is built separately." if desktop else ""))
    if plan["blocked"]:
        return [*lines, f"Stopped: {count(plan['blocked'], 'problem')}. Nothing was changed.", *("  " + text for text in plan["blocked"])]
    if not going:
        return [*lines, "Nothing to do: the running app already has all of it."]
    groups = plan["groups"]
    lines.append(f"Screens: built again, {count(groups['interface'], 'screen file')} changed." if groups["interface"] else "Screens: kept as they are.")
    service = groups["service"] + groups["checks"] + groups["scripts"]
    if not service:
        lines.append("Service: kept as it is, so nothing restarts.")
    elif _needs_restart(groups["service"]):
        lines.append("Service: restarts. Working chats are paused for it and continue by themselves.")
    else:
        lines.append("Service: changed code is loaded in place if it can be; otherwise the service restarts and working chats continue by themselves.")
    made = _remakes(plan)
    if made:
        lines.append("Made again from the result: " + ", ".join(made) + ".")
    lines.append("Then: checks for what changed, a try on a spare port, the switch, and back to the running release if the new one fails.")
    return lines


def _needs_restart(service: list[str]) -> bool:
    return any(not name.endswith(".py") or "/web_backend" in name or name.endswith("/neyvia_apply.py") for name in service)


def _remakes(plan: dict) -> list[str]:
    service = plan["groups"]["service"] or plan["groups"]["checks"] or plan["groups"]["scripts"]
    manuals = any(name.startswith(("manuals/", "docs/manuals/")) or name == "config/neyvia_manuals.json" for name in plan["groups"]["service"])
    return (["manuals", "skill pages", "manual cache"] if manuals else []) + (["module map"] if service else [])


# ---------------------------------------------------------------- building the release

def build(home: Path, plan: dict, progress) -> Path:
    """A new release: the running one, shared by hard links, with the change laid over it. Nothing here writes into
    the running release; its files are only linked or read."""
    running: Running = plan["running"]
    groups = plan["groups"]
    folder = update._new_release_folder(update.releases_dir(home))
    service = groups["service"] or groups["checks"] or groups["scripts"]
    code, web, stamp = running.code, running.web, folder.name
    part = lambda manifest, name: (manifest.get("parts") or {}).get(name) or manifest["stamp"]  # noqa: E731
    manifest = {"stamp": stamp, "entry": code["entry"], "staticRoot": web["staticRoot"], "source": str(home),
                "version": json.loads(_current(plan, "package.json"))["version"], "by": "ship", "baseRelease": running.stamp,
                "parts": {"service": part(code, "service"), "interface": part(web, "interface")}}
    if code.get("browserEngine"):
        manifest["browserEngine"] = code["browserEngine"]
    try:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="neyvia-ship") as pool:
            made = pool.submit(_build_service, plan, folder, progress) if service else None
            drawn = pool.submit(_build_screens, plan, folder, progress) if groups["interface"] else None
            built, screens = made.result() if made else None, drawn.result() if drawn else None
        if built is not None:
            manifest["entry"], manifest["parts"]["service"] = str(folder / "backend/scripts/run_web_backend.py"), stamp
        if screens is not None:
            manifest["staticRoot"], manifest["parts"]["interface"] = str(folder / "web-release"), stamp
        manifest["builtAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        manifest["payloadHashes"] = update._payload_hashes(manifest, update._known_payloads(code, web))
        if built is not None:
            _unchanged_or_stop(running, plan, manifest["payloadHashes"]["backend"])
        _record(plan, manifest, screens)
        update.save(folder / "release.json", manifest)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def _current(plan: dict, name: str) -> bytes:
    """One file as it is after the change."""
    row = next((row for row in plan["rows"] if row["name"] == name and "data" in row), None)
    return row["data"] if row else plan["running"].read(name)


def _changes(plan: dict) -> dict:
    """{name: new bytes, or None when the change removes it}."""
    return {row["name"]: row.get("data") for row in plan["rows"] if row["how"] in {"new", "yours", "merged", "removed"}}


def _build_service(plan: dict, folder: Path, progress) -> dict:
    """The service half. Returns the hashes of its files."""
    running: Running = plan["running"]
    old, new = running.backend, folder / "backend"
    changed = {name: data for name, data in _changes(plan).items() if not name.startswith("web/public/") and name != "package-lock.json"}
    # The self-check's journeys read web/src beside the service. An update of the screens alone leaves that copy behind.
    for name, path in running.screens().items():
        if name.startswith("web/src/") and name not in changed and running.catalog.get(name) != _file_sha(path):
            changed[name] = path.read_bytes()
    changed |= _manual_artifacts(plan) | _generated_pages(plan)
    gone = {name for name, data in changed.items() if data is None}
    stale = {Path(importlib.util.cache_from_source(name)).as_posix() for name in changed if name.endswith(".py")}
    progress("building", f"Laying the change over the running release ({len(changed) - len(gone)} files written, {len(gone)} removed, the rest shared)")
    names = [name for name in (running.catalog or {name: 1 for name in _walk(old)}) if name not in changed and name not in stale]
    for parent in sorted({(new / name).parent for name in [*names, *(name for name in changed if name not in gone)]}):
        parent.mkdir(parents=True, exist_ok=True)

    def share(name: str) -> None:
        # A script writes these in place below; a shared copy would write into the running release.
        if name.startswith(("plugins/", "config/fixcl_manual_cache")) or GENERATED.fullmatch(name) and name.endswith(".manual.json"):
            shutil.copy2(old / name, new / name)
            return
        try:
            os.link(old / name, new / name)
        except OSError:
            if name.endswith(".pyc") and not (old / name).is_file():
                return
            shutil.copy2(old / name, new / name)
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(share, names))
    for name, data in changed.items():
        if data is not None:
            (new / name).write_bytes(data)
    listed = new / ".git-tracked-files"
    if listed.is_file():  # the module map counts only tracked files, and a release has no git to ask
        tracked = {name for name in listed.read_bytes().decode("utf-8", "surrogateescape").split("\0") if name}
        now = (tracked | {name for name, data in changed.items() if data is not None}) - gone
        if now != tracked:
            listed.unlink()
            listed.write_bytes(("\0".join(sorted(now)) + "\0").encode("utf-8", "surrogateescape"))
    _make_generated(plan, new, changed, progress)
    files = {name: digest for name, digest in update._payload_hashes(
        {"entry": str(new / "scripts/run_web_backend.py"), "staticRoot": str(new / "config/proofs")},
        _known(running, new))["backend"].items() if not name.endswith(".pyc")}
    progress("building", "Compiling the changed service code ahead and proving the release")
    update.prove_frozen(new, incremental=True, previous=old, files=files)
    return files


def _known(running: Running, new: Path) -> dict:
    """The running release's recorded hashes by file identity: a linked file is the same file, so it is not read again."""
    return {"backend": update._known_payloads(running.code)["backend"], "interface": {}}


def _file_sha(path: Path) -> str:
    return update._sha(path.read_bytes())


def _generated_pages(plan: dict) -> dict:
    """The plugin pages as the change has them. The script that makes them starts from these: it writes again what differs,
    and a page the change no longer has does not stay behind."""
    rows = [row for row in plan["generated"] if row["name"].startswith("plugins/") and not row["same"]]
    written = _Blobs(Path(plan["tree"]), [(row["ours"], row["name"]) for row in rows if row["ours"]]).written
    return {row["name"]: written[(row["ours"], row["name"])] if row["ours"] else None for row in rows}


def _manual_artifacts(plan: dict) -> dict:
    """The compiled manuals that came with the change and still fit: their source went in exactly as you have it."""
    rows = {row["name"]: row for row in plan["rows"]}
    result = {}
    for row in plan["generated"]:
        found = re.fullmatch(r"manuals/([^/]+)\.manual\.json", row["name"])
        if not found or row["same"]:
            continue
        source = rows.get(f"manuals/cl/{found[1]}.cl") or {"how": "same"}
        if row["ours"] is None:
            result[row["name"]] = None
        elif source["how"] in {"same", "new", "yours"}:
            result[row["name"]] = _Blobs(Path(plan["tree"]), [(row["ours"], row["name"])]).written[(row["ours"], row["name"])]
    return result


# Runs scripts one after the other in one process and writes down every file of the release they loaded.
LISTED = """import json, os, pathlib, runpy, sys
listing, scripts = sys.argv[1], sys.argv[2:]
sys.path[0] = os.path.dirname(scripts[0])
for script in scripts:
    sys.argv = [script]
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        if exc.code:
            raise
here = pathlib.Path.cwd()
files = {pathlib.Path(path) for module in list(sys.modules.values()) if (path := getattr(module, "__file__", None))} | set(map(pathlib.Path, scripts))
names = sorted(path.relative_to(here).as_posix() for path in files if path.is_relative_to(here))
pathlib.Path(listing).write_text(json.dumps({"files": names}), encoding="utf-8")
"""


def _make_generated(plan: dict, backend: Path, changed: dict, progress) -> None:
    """Make again, inside the new release, exactly the generated files the change touches."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("NEYVIA_", "FLUXIO_", "NX_"))} | {
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}

    def script(name: str, *args: str, python: tuple[str, ...] = ()) -> None:
        done = subprocess.run([sys.executable, "-B", *python, str(backend / "scripts" / name), *args], cwd=backend, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=1800, **hidden_windows_subprocess_kwargs())
        if done.returncode:
            raise RuntimeError(f"{name} failed on the new release:\n" + (done.stdout + done.stderr).strip()[-3000:])

    recompile = [row["name"] for row in plan["rows"] if re.fullmatch(r"manuals/cl/[^/]+\.cl", row["name"]) and row["how"] in {"new", "yours", "merged"}
                 and "-- @manual" in row["data"].decode("utf-8", "replace") and changed.get(f"manuals/{Path(row['name']).stem}.manual.json") is None]
    if recompile:
        progress("building", f"Compiling {len(recompile)} changed manual{'s' if len(recompile) > 1 else ''}")
        for name in recompile:
            script("cl_compile_manuals.py", "--source-file", str(backend / name))
    touched = set(changed) | {row["name"] for row in plan["generated"] if not row["same"]}
    running = plan["running"].backend
    # The skill pages come from the manuals and from the code those scripts load; the release keeps the list of those files.
    code = update.read_json(running.parent / "skill-code.json").get("files")
    if code and not any(name.startswith(("manuals/", "docs/manuals/", "plugins/", "config/")) or name in code
                        or name.endswith(".py") and (changed.get(name, b"") is None or not (running / name).is_file()) for name in touched):
        update.save(backend.parent / "skill-code.json", {"files": code})
    else:
        progress("building", "Making the skill pages and tool list again")
        script("build_claude_plugin_skills.py", str(backend / "scripts/build_harness_mods.py"),
               python=("-c", LISTED, str(backend.parent / "skill-code.json")))
    if _cache_is_stale(backend):
        progress("building", "Making the manual cache again")
        script("build_fixcl_manual_cache.py")
    progress("building", "Updating the module map")
    script("generate_module_map.py", "--receipt", str(backend.parent / "module-map.json"))


def _cache_is_stale(backend: Path) -> bool:
    """Whether a file the manual cache was made from has other bytes now."""
    cache = update.read_json(backend / "config/fixcl_manual_cache.json")
    made_from = dict(cache.get("compiler") or {}) | {"config/neyvia_manuals.json": cache.get("indexSourceSha256")}
    for row in (cache.get("manuals") or {}).values():
        made_from |= {row["source"]: row["sourceSha256"], row["artifact"]: row["artifactSha256"]}
    made_of = {path.relative_to(backend).as_posix() for path in (backend / "manuals").glob("*.manual.json")}
    skills = {_file_sha(path) for path in (backend / "manuals/cl").glob("*.cl")} - set(cache.get("proofDeclarations") or {})
    return (not cache.get("manuals") or bool(skills) or made_of != {row["artifact"] for row in cache["manuals"].values()}
            or any(not (backend / name).is_file() or _file_sha(backend / name) != digest for name, digest in made_from.items()))


def _build_screens(plan: dict, folder: Path, progress) -> dict:
    """Bundle the screens from the sources the running ones were built from, with the change on top. Those sources stay
    in the release, so the next change starts from them and not from a checkout."""
    running: Running = plan["running"]
    root = folder / "screen-source"
    changed = _changes(plan)
    releases = update.releases_dir(running.home).resolve()
    inputs = {name: path for name, path in running.screens().items() if changed.get(name, b"") is not None}
    for name in (*BUILD_FILES, *plan["screenInputs"]):
        inputs.setdefault(name, running.backend / name)
    extra = {name: data for name, data in changed.items() if data is not None and (name in inputs or update.kind_of(name) in {"interface", "both"}
                                                                                 or name.startswith("web/src/"))}
    for parent in {(root / name).parent for name in [*inputs, *extra]}:
        parent.mkdir(parents=True, exist_ok=True)

    def put(name: str) -> tuple[str, str]:
        target = root / name
        if name in extra:
            target.write_bytes(extra[name])
        else:
            try:
                if not inputs[name].resolve().is_relative_to(releases):
                    raise OSError  # an editable file: a link would let a later edit reach the sealed release
                os.link(inputs[name], target)
            except OSError:
                shutil.copy2(inputs[name], target)
        return name, _file_sha(target)
    with ThreadPoolExecutor(max_workers=16) as pool:
        hashes = dict(pool.map(put, sorted({*inputs, *extra})))
    # Packages resolve upwards, to the node_modules beside the releases; the build only asks that a folder is here.
    (root / "node_modules").mkdir(exist_ok=True)
    progress("building", "Building the screens")
    out = folder / "web-release"
    done = subprocess.run([shutil.which("node") or "node", str(root / "scripts/build_interface.mjs"), str(out)], cwd=root, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=900, **hidden_windows_subprocess_kwargs())
    shutil.rmtree(root / "node_modules", ignore_errors=True)
    if done.returncode or not (out / "index.html").is_file():
        raise RuntimeError(f"The screens do not build:\n{(done.stderr or done.stdout).strip()[-3000:]}")
    # The build only warns about a font or picture it cannot find and leaves its source path in the styles: on 16 Dec a
    # release went live with every screen in the system font.
    lost = sorted({found for sheet in out.rglob("*.css") for found in re.findall(r"url\([\"']?([^)\"']*node_modules/[^)\"']*)", sheet.read_text(encoding="utf-8"))})
    if lost:
        raise RuntimeError("The screens name files the build did not find: " + ", ".join(lost[:5]))
    return hashes


def _unchanged_or_stop(running: Running, plan: dict, now: dict) -> None:
    """Every file the change does not touch still has the bytes the running release was sealed with."""
    touched = set(_changes(plan))
    odd = [name for name, digest in running.catalog.items() if name not in touched and not name.endswith(".pyc") and now.get(name) != digest
           and not GENERATED.fullmatch(name) and not name.startswith(("plugins/", "web/src/")) and name != ".git-tracked-files"]
    if odd:
        raise RuntimeError("Files in the running release are not the ones it was built with: " + ", ".join(odd[:10]))


def _record(plan: dict, manifest: dict, screens: dict | None) -> None:
    """What the release is made of, and which files came from a shipped change instead of the checkout."""
    running: Running = plan["running"]
    backend = manifest["payloadHashes"]["backend"]
    changed = _changes(plan)
    hashes = {}
    for name, digest in (running.code.get("sourceHashes") or {}).items():
        if update.kind_of(name) != "interface" and changed.get(name, b"") is not None:
            hashes[name] = backend.get(name, digest)
    for name, digest in (running.web.get("sourceHashes") or {}).items():
        if update.kind_of(name) == "interface":
            hashes[name] = digest
    if screens is not None:
        hashes = {name: digest for name, digest in hashes.items() if update.kind_of(name) != "interface"} | {
            name: digest for name, digest in screens.items() if update.kind_of(name) in {"interface", "both"}}
    hashes |= {name: backend[name] for name, data in changed.items() if name in backend and (screens is None or name not in screens)}
    hashes |= {name: backend[name] for name in backend if GENERATED.fullmatch(name)}
    rows = {row["name"]: row for row in plan["rows"]}
    manifest["sourceHashes"] = dict(sorted(hashes.items()))
    manifest["checkoutHashes"] = running.code.get("checkoutHashes") or {}
    manifest["shipped"] = {key: plan[key] for key in ("title", "tree", "base", "tip")} | {
        "files": sorted(name for name, data in changed.items() if data is not None), "removed": sorted(name for name, data in changed.items() if data is None)}
    manifest["carried"] = dict(sorted((running.carried() | {
        name: {"sha": hashes.get(name) if data is not None else None, "blob": rows[name]["blob"], "title": plan["title"], "tree": plan["tree"], "tip": plan["tip"]}
        for name, data in changed.items()}).items()))
    if made_by_hand(running.code) or made_by_hand(running.web):
        manifest["unlisted"] = True  # an earlier release here was put together by hand: which files it carried is not written down


def made_by_hand(manifest: dict) -> bool:
    return bool(manifest.get("unlisted")) or manifest.get("by") not in {"apply", "ship", "installed", "started", "rollback"}


# ---------------------------------------------------------------- names the change needs

def _code_facts(package: list[str], tree: ast.Module) -> dict:
    """What one Python file offers to others and takes from other modules here, in one pass over it.

    names: what ``from module import name`` can find in it; None when the text does not tell.
    from: [[module, [names]]]; alias: {name here: [modules it can be]}; attrs: {name here: [what is taken from it]}.
    An import inside ``try`` has its own way out, so it is left out."""
    taken, alias, attrs, stored = [], {}, {}, set()
    work: list[tuple[ast.AST, bool]] = [(tree, False)]
    while work:
        node, guarded = work.pop()
        if isinstance(node, ast.ImportFrom) and not guarded:
            start = package[:len(package) - node.level + 1] if node.level else []
            target = ".".join([*start, *([node.module] if node.module else [])])
            if target.startswith("grant_agent"):
                taken.append([target, [item.name for item in node.names if item.name != "*"]])
                for item in node.names:
                    alias.setdefault(item.asname or item.name, set()).add(f"{target}.{item.name}")
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and not guarded:
            attrs.setdefault(node.value.id, set()).add(node.attr)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            stored.add(node.id)
        elif isinstance(node, ast.arg):
            stored.add(node.arg)
        inside = node.body if isinstance(node, ast.Try) else ()
        work.extend((child, guarded or any(child is item for item in inside)) for child in ast.iter_child_nodes(node))
    used = alias.keys() & attrs.keys() - stored
    names = _top_names(tree)
    return {"names": None if names is None else sorted(names), "from": taken, "alias": {name: sorted(alias[name]) for name in used},
            "attrs": {name: sorted(attrs[name]) for name in used}}


def _top_names(tree: ast.Module) -> set[str] | None:
    names = set()
    nodes = list(tree.body)
    while nodes:
        node = nodes.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == "__getattr__":
                return None
            names.add(node.name)
            if not isinstance(node, ast.ClassDef):
                names.update(name for inner in ast.walk(node) if isinstance(inner, ast.Global) for name in inner.names)
            continue
        if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
            return None
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Call | ast.Name | ast.Attribute) and "globals" in ast.dump(node.func):
            return None
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Attribute) and node.value.attr == "modules":
            return None  # sys.modules[__name__] = another module
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        nodes.extend(ast.iter_child_nodes(node))
    return names


def _package(name: str) -> list[str]:
    return name.removeprefix("src/").removesuffix(".py").split("/")[:-1]


def _is_service_code(name: str) -> bool:
    return name.startswith("src/grant_agent/") and name.endswith(".py")


def read_code(merged: dict) -> tuple[dict, list[str]]:
    """({file: its facts}, the files that do not parse after the merge)."""
    facts, broken = {}, []
    for name, data in merged.items():
        try:
            if data is not None and name.endswith(".py"):
                tree = ast.parse(data, name)
                compile(tree, name, "exec", dont_inherit=True)
                if _is_service_code(name):
                    facts[name] = _code_facts(_package(name), tree)
            elif data is not None and name.endswith(".json"):
                json.loads(data)
        except (SyntaxError, ValueError) as exc:
            broken.append(f"{name} does not parse after it is laid over the running app: {exc}")
    return facts, broken


def missing_names(running: Running, merged: dict, facts: dict) -> list[str]:
    """Names a changed Python file takes from another module that neither the running app nor the change has.

    A change written in a checkout can lean on someone else's unshipped function there. The import often sits inside a
    function, so the service starts and the first use fails. What the running files offer is kept between updates."""
    from .module_facts import Reader
    def describe(name: str, text: str) -> dict:
        try:
            return _code_facts(_package(name), ast.parse(text))
        except (SyntaxError, ValueError):
            return {"names": None, "from": [], "alias": {}, "attrs": {}}
    reader = Reader(running.backend, describe, _file_sha(Path(__file__)))

    def has_file(name: str, old: bool) -> bool:
        return merged[name] is not None if name in merged and not old else bool(reader.look([name]))

    def facts_of(name: str, old: bool) -> dict:
        return facts[name] if name in merged and not old else reader.facts(name)

    def module(dotted: str, old: bool) -> str | None:
        stem = "src/" + dotted.replace(".", "/")
        return next((name for name in (stem + ".py", stem + "/__init__.py") if has_file(name, old)), None)

    folders = {name.rpartition("/")[0] for name, data in merged.items() if data is not None}

    def folder(dotted: str, old: bool) -> bool:  # a package without __init__.py
        path = "src/" + dotted.replace(".", "/")
        return path in folders and not old or (running.backend / path).is_dir()

    def problems(name: str, old: bool) -> set[str]:
        if not has_file(name, old):
            return set()
        here, found = facts_of(name, old), set()
        def need(target: str, attribute: str) -> None:
            file = module(target, old)
            names = facts_of(file, old)["names"] if file else None
            if names is not None and attribute not in names and not attribute.startswith("__") and module(f"{target}.{attribute}", old) is None:
                found.add(f"{name} uses {attribute} from {file}")
        for target, names in here["from"]:
            if module(target, old) is None and not folder(target, old):
                found.add(f"{name} imports src/{target.replace('.', '/')}.py")
                continue
            for attribute in names:
                need(target, attribute)
        for word, targets in here["alias"].items():
            real = [target for target in targets if module(target, old)]
            if len(real) == 1:
                for attribute in here["attrs"][word]:
                    need(real[0], attribute)
        return found

    code = [name for name in merged if _is_service_code(name)]
    look = {name for name in code if merged[name] is not None}
    # A name the change takes away can still be used by a file it does not touch.
    dropped = []
    for name in code:
        if has_file(name, True):
            before = set(facts_of(name, True)["names"] or ())
            lost = before - set((facts[name]["names"] or before) if merged[name] is not None else ())
            if lost:
                dropped.append((Path(name).stem.encode(), [word.encode() for word in lost]))
    if dropped:
        files = [name for name in running.catalog if _is_service_code(name) and name not in merged]
        with ThreadPoolExecutor(max_workers=12) as pool:
            for name, data in zip(files, pool.map(lambda name: (running.backend / name).read_bytes(), files)):
                if any(stem in data and any(word in data for word in words) for stem, words in dropped):
                    look.add(name)
    missing = set()
    for name in sorted(look):
        if new := problems(name, False):
            missing |= new - problems(name, True)
    reader.save()
    return [text + ", and neither the running app nor your change has it" for text in sorted(missing)]


# ---------------------------------------------------------------- checks inside the new release

CHECK_WORKER = """import json, sys
sys.path.insert(0, sys.argv[1])
changed = set(json.load(sys.stdin))
from pathlib import Path
from grant_agent import contract_gate as gate
from grant_agent.proof_verifier import ADAPTERS
listed = Path(gate.REPO, ".git-tracked-files")
names = listed.read_bytes().decode("utf-8", "surrogateescape").split("\\0") if listed.is_file() else [
    path.relative_to(gate.REPO).as_posix() for path in (gate.REPO / "src").rglob("*.py")]
gate._PYTHON_SITES = gate.python_sites(names)
contracts, manifests = gate.inventory()
areas = {}
for row in contracts.values():
    bound = set().union(*(gate.sites(text) for text in row.get("checkedAt", []))) if row.get("checkedAt") else set()
    for area in row.get("areas", []):
        if area in ADAPTERS and "journey" not in area:
            areas.setdefault(area, set()).update((bound | {manifests[area]["_source"]}) & changed)
print(json.dumps(sorted((area for area, files in areas.items() if files), key=lambda area: -len(areas[area]))))
"""
AREA_WORKER = """import json, sys
sys.path.insert(0, sys.argv[1])
from grant_agent.change_checks import _area
print(json.dumps(_area(sys.argv[2], float(sys.argv[3]))))
"""


def _ask(backend: Path, worker: str, *args: str, data: str = "", timeout: float = 300):
    env = {key: value for key, value in os.environ.items() if not key.startswith(("NEYVIA_", "FLUXIO_", "NX_"))} | {
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    done = subprocess.run([sys.executable, "-B", "-c", worker, str(backend / "src"), *args], cwd=backend, env=env, input=data, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout, **hidden_windows_subprocess_kwargs())
    if done.returncode:
        raise RuntimeError((done.stderr or done.stdout).strip()[-1500:])
    return json.loads(done.stdout.strip().splitlines()[-1])


def check(plan: dict, backend: Path, progress, minutes: float, remembered: Path) -> dict:
    """The contracts that name a changed file, run inside the new release. One that fails there and passes on the
    running release stops the update; one that already fails on the running release is named and does not.
    ``remembered`` keeps each release's verdicts, so the next update on top of it need not run them there again, and how
    long each area took: the quick ones run first, and one slow area cannot use up everyone's time."""
    changed = sorted(_changes(plan))
    old = plan["running"].backend
    if backend == old or minutes <= 0:
        return {"areas": [], "line": "No service contracts to run." if backend == old else "Contracts not run, as asked."}
    areas = _ask(backend, CHECK_WORKER, data=json.dumps(changed))
    kept = update.read_json(remembered)
    verdicts, seconds = kept.get("verdicts") or {}, kept.get("seconds") or {}
    before = verdicts.setdefault(plan["stamp"], {})
    areas.sort(key=lambda area: (before.get(area) is False, seconds.get(area, 30)))  # a known failure says nothing about this change: last
    ends = time.monotonic() + minutes * 60
    passed, already, left, why = [], [], [], {}
    for area in areas:
        room = ends - time.monotonic()
        if room < 20:
            left.append(area)
            continue
        progress("checking", f"Checking {area} on the new release ({len(passed) + len(already) + len(left) + 1} of {len(areas)})")
        share, began = max(60.0, room / 4) if len(areas) > 1 else room, time.monotonic()
        result = _ask(backend, AREA_WORKER, area, str(min(share, room)), timeout=min(share, room) + 120)
        seconds[area] = round(time.monotonic() - began, 1)
        if result["ok"]:
            passed.append(area)
            continue
        late = lambda answer: "ran out of time" in str(answer.get("error"))  # noqa: E731
        if not late(result) and area not in before:
            there = _ask(old, AREA_WORKER, area, str(max(share, 2 * seconds[area])), timeout=1200)
            if late(there):  # no answer is not "it failed there too"
                why[area] = str(result.get("error"))[:600]
                result = there
            else:
                before[area] = there["ok"]
        if late(result):
            left.append(area)
            continue
        if not before[area]:
            why[area] = str(result.get("error"))[:600]
            already.append(area)
            continue
        again = _ask(backend, AREA_WORKER, area, "600", timeout=720)  # a busy PC can fail a timing once
        if not again["ok"]:
            raise RuntimeError(f"The change breaks {area}, which passes on the running app: {str(again.get('error'))[:1200]}")
        passed.append(area)
    verdicts[backend.parent.name] = dict.fromkeys(passed, True) | dict.fromkeys(already, False)
    update.save(remembered, {"verdicts": dict(list(verdicts.items())[-8:]), "seconds": seconds})
    line = f"{len(passed)} contract area{'' if len(passed) == 1 else 's'} passed" if areas else "No contract names the changed files"
    line += f"; already failing on the running app: {', '.join(already)}" if already else ""
    line += f"; no answer in time: {', '.join(left[:12])}{f' and {len(left) - 12} more' if len(left) > 12 else ''}" if left else ""
    return {"areas": areas, "passed": passed, "alreadyFailing": already, "why": why, "notRun": left, "line": line}


def prepare(home: Path, change: dict, state: dict, port: int, job: dict, progress, live) -> tuple[Path, dict] | None:
    """Plan, build, check and try the change. (release folder, the running state it was laid over), or None when the app
    already runs all of it. Someone else can ship meanwhile: then it is laid over what runs now, from the start."""
    for _ in range(3):
        progress("comparing", f"Laying {change['title']} over the running release {state['code']}")
        made = plan(home, change, state)
        job["plan"] = words(made)
        if made["blocked"]:
            raise Refused(f"{change['title']} cannot be laid over the running app.\n" + "\n".join(made["blocked"]))
        if not _changes(made):
            return None
        folder = build(home, made, progress)
        manifest = update.read_json(folder / "release.json")
        backend = Path(manifest["entry"]).parents[1]
        update._scripts_of["page"] = backend
        job["checks"] = check(made, backend, progress, float(change.get("checkMinutes", 10)),
                              update.state_dir(home, port) / "contract-areas.json")
        progress("checking", job["checks"]["line"])
        job["preview"] = update.preview_check(home, folder, manifest, port, [], progress)
        now = live()
        if (now["code"], now.get("web")) == (state["code"], state.get("web")):
            return folder, now
        progress("comparing", f"Release {now['code']} went live meanwhile, so the change is laid over that one")
        state = now
    raise RuntimeError("The running release changed three times while this was built. Try again when the other updates are done.")


# ---------------------------------------------------------------- the normal Apply: never take running code out

def _nearest(live: bytes, versions: list[bytes]) -> bytes:
    """The version a running file was most likely changed from: the one with the fewest different lines."""
    lines = Counter(live.split(b"\n"))
    def apart(data: bytes) -> int:
        other = Counter(data.split(b"\n"))
        return sum((lines - other).values()) + sum((other - lines).values())
    return min(versions, key=apart)


def running_only(home: Path, state: dict, groups: dict) -> dict[str, str]:
    """{file: the part of it only the running app has}, for files that did not come from this checkout."""
    running = Running(home, state)
    carried = running.carried()
    # Screens and service can run from two releases. Each half is judged by its own: after one Apply over a release made by
    # hand, the file applied a minute ago counted as code this folder lacks, and the next edit of it was refused.
    service, screens = made_by_hand(running.code), made_by_hand(running.web)
    by_hand = {"interface": screens, "service": service, "checks": service}
    asked = sorted({name for part, hand in by_hand.items() for name in groups[part] if (hand or name in carried) and not GENERATED.fullmatch(name)})
    if not asked:
        return {}
    running.screens()
    with ThreadPoolExecutor(max_workers=16) as pool:  # often thousands of files that differ by line endings only
        lives = dict(zip(asked, pool.map(lambda name: _lf(running.read(name)), asked)))
        here = dict(zip(asked, pool.map(lambda name: _lf((home / name).read_bytes()) if (home / name).is_file() else None, asked)))
    asked = [name for name in asked if lives[name] != here[name]]
    if not asked:
        return {}
    history: dict[str, list[str]] = {name: [] for name in asked}
    log = _git(home, "log", "--format=", "--raw", "--no-renames", "--abbrev=40", "-z", "-n", "4000", "HEAD", "--", *asked) if len(asked) <= 200 else \
        _git(home, "log", "--format=", "--raw", "--no-renames", "--abbrev=40", "-z", "-n", "4000", "HEAD")
    fields = log.decode("utf-8", "surrogateescape").split("\0")
    for info, name in zip(fields[::2], fields[1::2]):
        if name in history:
            history[name] += [blob for blob in info.strip().lstrip(":").split(" ")[2:4] if set(blob) != {"0"}]
    result = {}
    unknown = []
    for name in asked:
        if lives[name] is None:
            if name in carried and here[name] is not None:
                result[name] = f"removed from the running app by {carried[name]['title']}"
        elif _blob_id(lives[name]) not in history[name]:
            unknown.append(name)
    wanted = [(blob, name) for name in unknown for blob in dict.fromkeys(history[name][:12])]
    stored = _Blobs._read(home, wanted, "--batch={}")
    for name in unknown:
        versions = [stored[(blob, name)] for blob in dict.fromkeys(history[name][:12]) if (blob, name) in stored]
        title = carried.get(name, {}).get("title")
        origin = f" (from {title})" if title else ""
        if here[name] is None:
            result[name] = "only the running app has this file" + origin
            continue
        if b"\0" in lives[name][:8000] or not versions:
            result[name] = "the running app has other content" + origin
            continue
        merged, places = _merge(here[name], _nearest(lives[name], versions), lives[name])
        if not places and merged == here[name]:
            continue  # the checkout has every change the running copy made
        added = Counter(line.strip() for line in lives[name].split(b"\n")) - Counter(line.strip() for line in here[name].split(b"\n"))
        lines = [line for line in (line.strip() for line in lives[name].split(b"\n")) if len(line) > 3 and line in added]
        first = lines[0].decode("utf-8", "replace")[:100] if lines else "lines the running app took out"
        result[name] = f"{len(lines)} line{'' if len(lines) == 1 else 's'} only the running app has{origin}, first: {first}"
    return result


def stop_if_running_only(home: Path, state: dict, groups: dict) -> None:
    if not state.get("code") or state.get("installed"):
        return
    only = running_only(home, state, groups)
    if not only:
        return
    shown = [f"  {name}: {what}" for name, what in list(only.items())[:25]]
    more = [f"  and {len(only) - 25} more"] if len(only) > 25 else []
    raise Refused(f"The running app has code that this folder lacks in {len(only)} file{'' if len(only) == 1 else 's'}. Applying the whole folder would take "
                  "it out of the app.\n" + "\n".join([*shown, *more]) + "\nShip only your change instead: python scripts/apply_update.py --branch <your "
                  "branch>, or --commits <from>..<to>, or --files <file> ... Or bring the running version into this folder first.")


def keep_screens(source: Path, folder: Path, names) -> None:
    """Keep the exact screen sources with a release built from a checkout, for the next change to start from."""
    for name in sorted({*names, *(name for name in BUILD_FILES if (source / name).is_file())}):
        target = folder / "screen-source" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, target)
