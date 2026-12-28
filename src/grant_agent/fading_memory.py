"""Fading memory: an append-only log of one-line notes with a constant-size, age-faded wake packet.

Adapted from OptMem (Victor Taelin, github.com/VictorTaelin/OptMem, 2026) as a library:
- position is identity: records are fixed width, every lookup is one seek;
- summaries form a binary merge tree over the log (block [lo,hi) summarises [lo,mid) and [mid,hi));
- the wake packet tiles the log with aligned power-of-two blocks kept whole iff size <= alpha * age,
  so recent notes stay verbatim, old ones collapse, and the packet never exceeds its line budget;
- zoom opens a block into its halves, recall searches the raw log, forget drops a bad summary.

Two departures from the tool: a missing summary never blocks a wake. It is folded deterministically
on the spot (marked with a leading "~") and an agent or a model may replace it later through ``nap``.
Scopes live under ``<root>/.agent_control/fading_memory/<scope>``; Windows locking uses msvcrt.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import time

LOG_REC = 320
TREE_REC = 288
RAW_MAX = 16
DEFAULT_ENTRY_CHARS = 280
DEFAULT_WAKE_LINES = 96
FOLDED = "~"

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None


def stamp(when=None):
    when = when or datetime.now(timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M")


def scope_slug(scope):
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(scope or "project")).strip("-.")
    if not slug or slug in {".", ".."}:
        raise ValueError("A memory scope needs letters, digits, dots or hyphens.")
    if len(slug) > 120 or slug != str(scope or "project"):
        # Distinct scopes must never share a folder: keep a digest of the exact original when the slug lost information.
        return slug[:100] + "-" + hashlib.sha256(str(scope or "project").encode("utf-8")).hexdigest()[:12]
    return slug


def clip(text, limit=DEFAULT_ENTRY_CHARS):
    """One line of at most ``limit`` UTF-8 bytes; cut at a word when possible and mark the cut."""
    text = re.sub(r"\s+", " ", str(text)).strip().encode("utf-8", "replace").decode("utf-8")  # half an emoji becomes "?"
    if len(text.encode("utf-8")) <= limit:
        return text
    cut = text.encode("utf-8")[:max(1, limit - 3)].decode("utf-8", errors="ignore")
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip() + "…"


def _cover(count, alpha):
    root = 1
    while root < count:
        root *= 2
    out, stack = [], [(0, root)]
    while stack:
        lo, hi = stack.pop()
        if lo >= count:
            continue
        size = hi - lo
        if size > 1 and (hi > count or size > alpha * (count - lo)):
            mid = (lo + hi) // 2
            stack.append((mid, hi))
            stack.append((lo, mid))
        else:
            out.append((lo, hi))
    out.sort()
    return out


def cover(count, budget):
    """At most ``budget`` aligned power-of-two blocks tiling [0,count), finest near the present."""
    if count <= 0 or budget <= 0:
        return []
    if count <= budget:
        return [(i, i + 1) for i in range(count)]
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if len(_cover(count, mid)) > budget:
            lo = mid
        else:
            hi = mid
    out = _cover(count, hi)
    while len(out) < budget:
        index = max((i for i, block in enumerate(out) if block[1] - block[0] > 1), default=None)
        if index is None:
            break
        a, b = out[index]
        mid = (a + b) // 2
        out[index:index + 1] = [(a, mid), (mid, b)]
    return out


def fold(parts, limit):
    """Deterministic one-line summary of two halves (or raw lines): heads of each part, evenly budgeted."""
    parts = [re.sub(r"\s+", " ", p).strip().lstrip(FOLDED).strip() for p in parts if p and p.strip()]
    parts = [p for p in parts if p]
    if not parts:
        return FOLDED
    if len(parts) > 4:  # a raw block: keep its first, last and two evenly spaced notes
        parts = [parts[i] for i in sorted({0, len(parts) // 3, 2 * len(parts) // 3, len(parts) - 1})]
    joined = FOLDED + " | ".join(parts)
    if len(joined.encode("utf-8")) <= limit:
        return joined
    share = max(8, (limit - 1 - 3 * (len(parts) - 1)) // len(parts))
    return clip(FOLDED + " | ".join(clip(p, share) for p in parts), limit)


def _pad(text, rec):
    raw = text.encode("utf-8")
    if len(raw) > rec - 1:
        raise ValueError(f"Record too long: {len(raw)} bytes; the record holds {rec - 1}.")
    return raw + b" " * (rec - 1 - len(raw)) + b"\n"


def _parse(line):
    head, _, rest = line.partition(" ")
    when, _, text = rest.partition(" ")
    return int(head[1:]), when, text


def _read(raw, identity):
    """Note ``identity``: a damaged one hides only itself."""
    try:
        return _parse(raw.decode("utf-8").rstrip())
    except ValueError:
        return identity, "", "(this note could not be read)"


class FadingLedger:
    def __init__(self, directory, *, entry_chars=DEFAULT_ENTRY_CHARS, wake_lines=DEFAULT_WAKE_LINES):
        self.dir = Path(directory)
        self.entry_chars = max(16, min(int(entry_chars), min(TREE_REC - 8, LOG_REC - 40)))
        self.wake_lines = max(1, int(wake_lines))
        (self.dir / "TREE").mkdir(parents=True, exist_ok=True)
        self.log_path = self.dir / "LOG.txt"
        self.log_path.touch(exist_ok=True)

    # ------------------------------------------------------------------ store
    def _tree_path(self, size):
        return self.dir / "TREE" / str(size)

    @staticmethod
    def _count(path, rec):
        try:
            return os.path.getsize(path) // rec
        except FileNotFoundError:
            return 0

    @property
    def count(self):
        return self._count(self.log_path, LOG_REC)

    @staticmethod
    def _repair(path, rec):
        try:
            size = os.path.getsize(path)
        except FileNotFoundError:
            return
        if size % rec:
            with open(path, "r+b") as handle:
                handle.truncate(size - size % rec)

    class _Lock:
        def __init__(self, directory):
            self.handle = open(directory / ".lock", "a")

        def __enter__(self):
            if fcntl is not None:
                fcntl.flock(self.handle, fcntl.LOCK_EX)
            else:
                import msvcrt
                waited = 0.0
                while True:
                    try:
                        msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if waited > 30:
                            raise
                        time.sleep(min(0.01 + waited * 0.2, 0.25))
                        waited += 0.01
            return self

        def __exit__(self, *_):
            try:
                if fcntl is None:
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.handle.close()

    def lock(self):
        return self._Lock(self.dir)

    def records(self, lo, hi):
        """Notes [lo,hi) as (id, stamp, text)."""
        lo, hi = max(0, lo), min(hi, self.count)
        if hi <= lo:
            return []
        with open(self.log_path, "rb") as handle:
            handle.seek(lo * LOG_REC)
            buffer = handle.read((hi - lo) * LOG_REC)
        return [_read(buffer[i * LOG_REC:(i + 1) * LOG_REC], lo + i) for i in range(len(buffer) // LOG_REC)]

    def scan(self):
        first = 0
        with open(self.log_path, "rb") as handle:
            while True:
                buffer = handle.read(LOG_REC * 4096)
                if not buffer:
                    return
                for i in range(len(buffer) // LOG_REC):
                    yield _read(buffer[i * LOG_REC:(i + 1) * LOG_REC], first + i)
                first += len(buffer) // LOG_REC

    def summary(self, lo, hi):
        size = hi - lo
        try:
            with open(self._tree_path(size), "rb") as handle:
                handle.seek((lo // size) * TREE_REC)
                record = handle.read(TREE_REC)
        except FileNotFoundError:
            return None
        text = record.decode("utf-8", errors="replace").rstrip()
        return text or None

    # ---------------------------------------------------------------- writes
    def check(self, text):
        text = str(text).strip()
        if not text:
            raise ValueError("A note is one line of text.")
        if "\n" in text or "\r" in text:
            raise ValueError("A note is one line: merge the lines or note them separately.")
        if len(text.encode("utf-8")) > self.entry_chars:
            raise ValueError(f"Too long: {len(text.encode('utf-8'))} bytes, limit {self.entry_chars}. Compress it further.")
        return text

    def note(self, text, *, when=None, clip_text=False):
        text = clip(text, self.entry_chars) if clip_text else self.check(text)
        with self.lock():
            self._repair(self.log_path, LOG_REC)
            identity = self.count
            with open(self.log_path, "ab") as handle:
                handle.write(_pad(f"#{identity} {stamp(when) if not isinstance(when, str) else when} {text}", LOG_REC))
                handle.flush()
                os.fsync(handle.fileno())
        return identity

    def settle(self, lo, hi, text):
        """Write the summary of block [lo,hi); blocks are built in order so this appends one record."""
        self.block_id_check(lo, hi)
        text = self.check(text)
        size = hi - lo
        with self.lock():
            path = self._tree_path(size)
            self._repair(path, TREE_REC)
            have = self._count(path, TREE_REC)
            if have > lo // size:
                return False
            if have < lo // size and hi > self.count:
                return False
            with open(path, "ab") as handle:
                # Summaries of one size are stored in order; earlier blocks the agent never napped get their
                # deterministic fold so a later block can always be saved.
                for k in range(have, lo // size):
                    handle.write(_pad(self._fold_text(k * size, (k + 1) * size), TREE_REC))
                handle.write(_pad(text, TREE_REC))
                handle.flush()
                os.fsync(handle.fileno())
            return True

    def forget(self, lo, hi):
        """Drop block [lo,hi) and everything built from it; the next wake or nap rebuilds them."""
        self.block_id_check(lo, hi)
        gone, size = [], hi - lo
        with self.lock():
            total = self.count
            while size <= max(total, hi):
                path, k = self._tree_path(size), lo // size
                have = self._count(path, TREE_REC)
                if have > k:
                    gone += [(i * size, (i + 1) * size) for i in range(k, have)]
                    with open(path, "r+b") as handle:
                        handle.truncate(k * TREE_REC)
                size *= 2
        return gone

    def resettle(self, lo, hi, text):
        self.block_id_check(lo, hi)
        text = self.check(text)  # validate before anything is forgotten
        self.forget(lo, hi)
        return self.settle(lo, hi, text)

    @staticmethod
    def block_id_check(lo, hi):
        size = hi - lo
        if size < 2 or size & (size - 1) or lo % size:
            raise ValueError(f"{lo}-{hi - 1} is not a block: blocks are aligned power-of-two ranges like 16-31.")

    @staticmethod
    def parse_block(value, strict=True):
        match = re.fullmatch(r"\s*#?(\d+)-(\d+)\s*", str(value))
        if not match:
            raise ValueError(f"'{value}' is not a block id. Copy it from the wake packet, like 16-31.")
        lo, hi = int(match.group(1)), int(match.group(2)) + 1
        if strict:
            FadingLedger.block_id_check(lo, hi)
        elif not 0 <= lo < hi:
            raise ValueError(f"'{value}' is not a range of notes.")
        return lo, hi

    # ---------------------------------------------------------------- naps
    def pending(self, count=None, limit=None):
        count = self.count if count is None else count
        todo, size = [], 2
        while size <= count:
            have = self._count(self._tree_path(size), TREE_REC)
            for k in range(have, count // size):
                todo.append((k * size, (k + 1) * size))
                if limit and len(todo) >= limit:
                    return todo
            size *= 2
        return todo

    def material(self, lo, hi, *, fold_missing=True):
        """What a compression of [lo,hi) reads: raw notes for small blocks, else the two half summaries."""
        if hi - lo <= RAW_MAX:
            return [f"#{i} {when} {text}" for i, when, text in self.records(lo, hi)]
        mid, halves = (lo + hi) // 2, []
        for a, b in ((lo, mid), (mid, hi)):
            text = self.summary(a, b)
            if text is None and fold_missing:
                text = self._fold_block(a, b)
            halves.append(f"#{a}-{b - 1} {text or '(not compressed yet)'}")
        return halves

    def _fold_text(self, lo, hi):
        """Deterministic summary text for [lo,hi) (no writes). Marked with "~"."""
        if hi - lo <= RAW_MAX:
            parts = [text for _, _, text in self.records(lo, hi)]
        else:
            mid = (lo + hi) // 2
            parts = [self.summary(lo, mid) or self._fold_text(lo, mid), self.summary(mid, hi) or self._fold_text(mid, hi)]
        return fold(parts, self.entry_chars)

    def _fold_block(self, lo, hi):
        """Deterministic summary for [lo,hi), settled so the next wake is one seek."""
        text = self._fold_text(lo, hi)
        self.settle(lo, hi, text)
        return self.summary(lo, hi) or text

    def nap_prompt(self, lo, hi, left=0):
        body = "\n".join("  " + line for line in self.material(lo, hi))
        tail = "" if not left else f"\n{left} compression{'s' if left != 1 else ''} remain after this one."
        return (f"Compress memories #{lo}-{hi - 1} into one line of at most {self.entry_chars} bytes. "
                f"Keep what has lasting effect, drop what does not. Invent nothing.\n\n{body}\n{tail}")

    def nap(self, block, text):
        """Replace the summary of ``block`` (an id like 16-31) by an agent-written line."""
        lo, hi = self.parse_block(block)
        if hi > self.count:
            raise ValueError(f"Block {lo}-{hi - 1} is beyond the {self.count} notes recorded.")
        for a, b in ((lo, (lo + hi) // 2), ((lo + hi) // 2, hi)):
            if b - a >= 2 and self.summary(a, b) is None:
                self._fold_block(a, b)
        return self.resettle(lo, hi, text)

    def improvable(self, limit=8, lines=None):
        """Folded (machine) summaries in the current wake packet, oldest first: candidates for a model nap."""
        out = []
        for lo, hi in cover(self.count, self.wake_lines if lines is None else max(1, int(lines))):
            if hi - lo > 1 and (self.summary(lo, hi) or "").startswith(FOLDED):
                out.append((lo, hi))
                if len(out) >= limit:
                    break
        return out

    # ---------------------------------------------------------------- reads
    def wake(self, lines=None, *, count=None):
        """The memory packet: ``lines`` rows at most, oldest first, verbatim near the present."""
        budget = self.wake_lines if lines is None else max(1, int(lines))
        count = self.count if count is None else min(count, self.count)
        rows, folded = [], 0
        blocks = cover(count, budget)
        if len(blocks) > budget > 1:
            # A budget below the smallest aligned cover: the oldest blocks share one line (zoom expands them).
            head = blocks[:len(blocks) - budget + 1]
            blocks = blocks[len(head):]
            rows.append(f"#{head[0][0]}-{head[-1][1] - 1} {FOLDED} {head[-1][1] - head[0][0]} earlier notes (zoom {head[0][0]}-{head[-1][1] - 1} to expand)")
            folded += 1
        for lo, hi in blocks:
            if hi - lo == 1:
                rows += [f"#{identity} {when} {text}" for identity, when, text in self.records(lo, hi)]
            else:
                text = self.summary(lo, hi)
                if text is None:
                    text = self._fold_block(lo, hi)
                if text:
                    folded += text.startswith(FOLDED)
                    rows.append(f"#{lo}-{hi - 1} {text}")
        return {"lines": rows, "count": count, "budget": budget, "folded": folded, "pending": len(self.pending(count))}

    def zoom(self, block):
        lo, hi = self.parse_block(block, strict=False)
        if hi > self.count:
            raise ValueError(f"Block {lo}-{hi - 1} is beyond the {self.count} notes recorded.")
        size = hi - lo
        if size < 2 or size & (size - 1) or lo % size:
            # Not a tree block (for example the shared oldest line of a tight wake): show the notes themselves.
            return {"block": f"{lo}-{hi - 1}", "lines": [f"#{i} {when} {text}" for i, when, text in self.records(lo, min(hi, lo + 64))]}
        return {"block": f"{lo}-{hi - 1}", "lines": self.material(lo, hi)}

    def recall(self, pattern, *, limit_bytes=20000):
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Bad regex: {exc}") from None
        hits, out, size = 0, deque(), 0
        for identity, when, text in self.scan():
            line = f"#{identity} {when} {text}"
            if not regex.search(line):
                continue
            hits += 1
            out.append(line)
            size += len(line.encode("utf-8")) + 1
            while size > limit_bytes:
                size -= len(out.popleft().encode("utf-8")) + 1
        return {"matches": hits, "lines": list(out), "truncated": len(out) < hits}

    def status(self):
        return {"notes": self.count, "pending": len(self.pending()), "entryChars": self.entry_chars,
                "wakeLines": self.wake_lines, "directory": str(self.dir)}


def ledger_for(root, scope="project", **options):
    return FadingLedger(Path(root) / ".agent_control" / "fading_memory" / scope_slug(scope), **options)
