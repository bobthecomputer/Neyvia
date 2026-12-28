"""Measured Claude Code use on this PC, for when Claude does not report a plan window (idea 17).

Claude Code only reports a window it is currently limiting on (on this PC, 2 Nov 2026: the weekly window from the
Neyvia mod, never the 5-hour one since 25 Oct). An unreported window used to hold every Claude task forever
("unknown = hold"). Instead Night Shift paces Claude work and shows what this PC actually used, read from Claude
Code's own transcripts (``~/.claude/projects/*/*.jsonl``): every assistant reply in the window, counted once per
message id (Claude writes one line per content block with the same usage), tokens split into new tokens (input,
output and cache writes) and cache reads (cheap, shown apart, not added).

Reads are incremental (per-file byte offsets) and cached for a minute, so the board can ask every minute. Nothing is
written to Claude's folder. Off: NEYVIA_MEASURED_USE=0 (then an unreported window is shown as unknown, still paced).
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

WINDOW_HOURS = {"five_hour": 5, "seven_day": 24 * 7}
CACHE_SECONDS = 60
_lock = threading.Lock()  # the cache: held only for a lookup or a store, so latest() never waits for a read
_read_lock = threading.Lock()  # the per-file offsets: one transcript read at a time (the first 7-day read can take a minute)
_files: dict[str, dict] = {}  # path -> {"offset", "replies": {msg id: (epoch, new tokens, cache reads, model)}}
_cache: dict[tuple, tuple[float, dict]] = {}


def enabled() -> bool:
    from .chat_work_team import switch
    return str(switch("NEYVIA_MEASURED_USE", "1")).strip().lower() not in {"0", "off", "false", "no"}


def claude_home() -> Path:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def _epoch(text) -> float | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _read_file(path: Path, size: int, since: float) -> None:
    state = _files.setdefault(str(path), {"offset": 0, "replies": {}})
    if size < state["offset"]:  # rewritten: read again from the start
        state.update(offset=0, replies={})
    if size == state["offset"]:
        return
    with open(path, "rb") as handle:
        handle.seek(state["offset"])
        data = handle.read(size - state["offset"])
    end = data.rfind(b"\n")
    if end < 0:
        return  # a half-written line: read it next time
    for line in data[:end].split(b"\n"):
        if b'"type":"assistant"' not in line or b'"usage"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        message = row.get("message") or {}
        usage = message.get("usage") or {}
        stamp = _epoch(row.get("timestamp"))
        identity = message.get("id")
        if not identity or stamp is None or stamp < since - 7 * 86400:
            continue
        new = sum(int(usage.get(key) or 0) for key in ("input_tokens", "output_tokens", "cache_creation_input_tokens"))
        state["replies"][identity] = (stamp, new, int(usage.get("cache_read_input_tokens") or 0), message.get("model"))
    state["offset"] += end + 1


def measured(window: str, *, now: float | None = None) -> dict | None:
    """Claude Code use on this PC in the last 5 hours or 7 days, or None when it cannot be read or is switched off."""
    if not enabled() or window not in WINDOW_HOURS:
        return None
    now = now or time.time()
    home = claude_home() / "projects"
    key = (str(home), window)
    with _lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    with _read_lock:
        since = now - WINDOW_HOURS[window] * 3600
        started = time.monotonic()
        seen = 0
        try:
            folders = list(os.scandir(home))
        except OSError:
            return None
        for folder in folders:
            if not folder.is_dir():
                continue
            try:
                entries = list(os.scandir(folder.path))
            except OSError:
                continue
            for entry in entries:
                if not entry.name.endswith(".jsonl"):
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                if stat.st_mtime < since:
                    continue
                seen += 1
                try:
                    _read_file(Path(entry.path), stat.st_size, since)
                except OSError:
                    continue
        inside = str(home) + os.sep
        replies = [reply for path, state in _files.items() if path.startswith(inside)
                   for reply in state["replies"].values() if reply[0] >= since]
        models: dict[str, int] = {}
        for _, new, _, model in replies:
            name = str(model or "unknown")
            models[name] = models.get(name, 0) + new
        result = {"app": "claude-code", "window": window, "hours": WINDOW_HOURS[window], "replies": len(replies),
                  "newTokens": sum(r[1] for r in replies), "cacheReadTokens": sum(r[2] for r in replies),
                  "byModel": dict(sorted(models.items(), key=lambda item: -item[1])), "transcripts": seen,
                  "source": "Claude Code transcripts on this PC (" + str(home) + ")",
                  "at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                  "readSeconds": round(time.monotonic() - started, 2)}
    with _lock:
        _cache[key] = (now, result)
    return result


_refreshing: set[str] = set()


def latest(window: str) -> dict | None:
    """The last measurement at once (never blocks admission); a stale or missing one is refreshed in the background."""
    if not enabled() or window not in WINDOW_HOURS:
        return None
    key = (str(claude_home() / "projects"), window)
    with _lock:
        hit = _cache.get(key)
        fresh = hit and time.time() - hit[0] < CACHE_SECONDS
        if not fresh and window not in _refreshing:
            _refreshing.add(window)
            def run():
                try:
                    measured(window)
                except Exception:  # noqa: BLE001 - a failed read stays "not measured"
                    pass
                finally:
                    with _lock:
                        _refreshing.discard(window)
            threading.Thread(target=run, name="claude-measured-use", daemon=True).start()
    return hit[1] if hit else None


def words(row: dict | None) -> str:
    """'1.2 M new tokens in 140 replies (plus 30 M cache reads)', or '' when nothing was measured."""
    if not row:
        return ""
    def short(value):
        return f"{value / 1e6:.1f} M" if value >= 1e6 else f"{value / 1e3:.0f} k" if value >= 1e3 else str(value)
    return (f"{short(row['newTokens'])} new tokens in {row['replies']} replies"
            + (f" (plus {short(row['cacheReadTokens'])} cache reads)" if row["cacheReadTokens"] else ""))


GPU_SECONDS = 30
_gpu: tuple[float, dict | None] = (0.0, None)


def gpu_reading() -> dict | None:
    """The GPU right now from nvidia-smi (name, memory used and total, busy %), or None when there is no reading."""
    global _gpu
    with _lock:
        if time.monotonic() - _gpu[0] < GPU_SECONDS:
            return _gpu[1]
    import shutil
    import subprocess
    tool = shutil.which("nvidia-smi")
    reading = None
    if tool:
        try:
            out = subprocess.run([tool, "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            first = (out.stdout or "").strip().splitlines()[0] if out.returncode == 0 and out.stdout.strip() else ""
            name, used, total, busy = [part.strip() for part in first.split(",")]
            reading = {"name": name, "memoryUsedGb": round(int(used) / 1024, 1), "memoryTotalGb": round(int(total) / 1024, 1),
                       "busyPercent": int(busy), "source": "nvidia-smi",
                       "at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            reading = None
    with _lock:
        _gpu = (time.monotonic(), reading)
    return reading
