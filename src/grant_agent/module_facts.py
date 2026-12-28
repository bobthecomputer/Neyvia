"""What the module map takes from each file, kept so that only changed files are read again.

A full read of the tree parses 3,300 Python files twice and hashes 4,300 files twice: 5 to 10 minutes on a busy PC. Here
``Reader`` notices an unchanged file by its identity on disk (device, file id, size, time of the last write) and reuses
what was taken from those exact bytes before. Facts are kept by content, in one folder for the whole PC, so a second
checkout or a new release starts from them too. A file that is being written while it is read is read again.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import stat
import time

KEEP_DAYS = 14
_memory: dict[str, dict] = {}  # one copy of each cache file per process


def _folder() -> Path:
    from .runs_root import p22
    return p22() / "module-generator" / "facts"


class Reader:
    """Files of one tree, each read at most once. ``describe(name, text)`` turns a file's text into JSON facts; it must
    depend on nothing else. ``version`` names the code that does it: other code starts a new cache. ``fresh`` uses none."""

    def __init__(self, repo: Path, describe, version: str, *, guard=None, fresh: bool = False):
        self.repo, self.describe, self.guard, self.fresh = Path(repo), describe, guard, fresh
        self.path = _folder() / f"{version[:16]}.json"
        self.today = int(time.time() // 86400)
        self.seen: dict[str, str] = {}      # name -> identity on disk when this reader looked
        self.texts: dict[str, dict] = {}    # name -> {"sha": of the text with line feeds, "facts": ...}
        if fresh:
            self.cache = {"files": {}, "facts": {}}
        else:
            self.cache = _memory.get(str(self.path)) or self._load()
            _memory[str(self.path)] = self.cache
        self.added = False
        self.listed: list[str] | None = None  # the files the map covers, once module_map.inventory has listed them

    def _load(self) -> dict:
        try:
            value = json.loads(self.path.read_bytes())
            if isinstance(value.get("files"), dict) and isinstance(value.get("facts"), dict):
                return value
        except (OSError, ValueError, AttributeError):
            pass
        return {"files": {}, "facts": {}}

    def _identity(self, name: str) -> str | None:
        try:
            info = os.lstat(self.repo / name)
        except OSError:
            return None
        return f"{info.st_dev:x}:{info.st_ino:x}:{info.st_size:x}:{info.st_mtime_ns:x}" if stat.S_ISREG(info.st_mode) else None

    def look(self, names) -> list[str]:
        """The names that are real files now, in the given order."""
        names = list(dict.fromkeys(names))
        new = [name for name in names if name not in self.seen]
        with ThreadPoolExecutor(max_workers=16) as pool:
            self.seen.update((name, identity) for name, identity in zip(new, pool.map(self._identity, new)) if identity)
        return [name for name in names if name in self.seen]

    def read(self, names, *, facts: bool = True) -> None:
        """Have the digest (and the facts) of each file ready. Only files without them are opened."""
        names = [name for name in self.look(names) if name not in self.texts or facts and "facts" not in self.texts[name]]
        missing = []
        for name in names:
            row = self.cache["files"].get(self.seen[name])
            if row:
                row[1] = self.today
            known = self.cache["facts"].get(name + "|" + row[0]) if row and facts else None
            if not row or facts and known is None:
                missing.append(name)
                continue
            self.texts[name] = {"sha": row[0]} | ({"facts": known[0]} if facts else {})
            if known:
                known[1] = self.today
        with ThreadPoolExecutor(max_workers=16, thread_name_prefix="module-source-read") as pool:
            for name, data in zip(missing, pool.map(self._bytes, missing)):
                self._take(name, data, facts)

    def _bytes(self, name: str) -> bytes:
        if self.guard:
            self.guard(self.repo / name)
        for _ in range(20):
            before = self._identity(name)
            data = (self.repo / name).read_bytes()
            if before and before == self._identity(name):
                self.seen[name] = before
                return data
            time.sleep(0.05)  # someone is writing it right now
        raise OSError(f"{name} keeps being written; run this again when it settles")

    def _take(self, name: str, data: bytes, facts: bool) -> None:
        try:
            plain = data.decode("utf-8").replace("\r\n", "\n").encode("utf-8")
        except UnicodeDecodeError:
            plain = data
        digest = hashlib.sha256(plain).hexdigest()
        self.texts[name] = {"sha": digest}
        # A file written in the last two seconds can change again without a new time on it, so it is not remembered.
        if time.time_ns() - int(self.seen[name].rsplit(":", 1)[1], 16) > 2_000_000_000:
            self.cache["files"][self.seen[name]] = [digest, self.today]
            self.added = True
        if facts:
            key = name + "|" + digest
            known = None if self.fresh else self.cache["facts"].get(key)
            if known is None:
                text = data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                known = self.cache["facts"][key] = [self.describe(name, text), self.today]
                self.added = True
            self.texts[name]["facts"] = known[0]

    def digest(self, name: str) -> str | None:
        """SHA-256 of the file's text with line feeds; None when there is no such file."""
        if name not in self.texts:
            self.read([name], facts=False)
        return self.texts[name]["sha"] if name in self.texts else None

    def facts(self, name: str):
        if "facts" not in self.texts.get(name, {}):
            self.read([name])
        return self.texts[name]["facts"] if name in self.texts else None

    def kept(self, key: str):
        """A value kept under ``key``, which names by digest the files it was made from; None when there is none."""
        known = None if self.fresh else self.cache["facts"].get(key)
        if known:
            known[1] = self.today
            return known[0]
        return None

    def keep(self, key: str, value):
        self.cache["facts"][key] = [value, self.today]
        self.added = True
        return value

    def changed(self) -> list[str]:
        """Files that are not what they were when this reader read them."""
        names = list(self.seen)
        with ThreadPoolExecutor(max_workers=16) as pool:
            return [name for name, now in zip(names, pool.map(self._identity, names)) if now != self.seen[name]]

    def save(self) -> None:
        """Keep what was learned. A cache that cannot be written only costs time."""
        if self.fresh or not self.added:
            return
        from .durability import atomic_write_text
        oldest = self.today - KEEP_DAYS
        kept = {part: {key: row for key, row in self.cache[part].items() if row[1] >= oldest} for part in ("files", "facts")}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, json.dumps(kept, separators=(",", ":"), ensure_ascii=False))
            for other in self.path.parent.glob("*.json"):
                if time.time() - other.stat().st_mtime > KEEP_DAYS * 86400:
                    other.unlink(missing_ok=True)
        except OSError:
            pass
