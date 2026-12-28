"""The play card's "last run" strip: a few seconds of the most recent run of a chat's build, played back on the card.

Two sources, the newer wins:

* Neyvia's own recording: while the owner (or an agent's offer) has a build's live view open, the relay keeps its last
  ``live_view.RECORD_S`` seconds and writes them under ``.agent_control/playable/recent/<folder key>/run-<ms>/`` when it
  closes (live_view.save_recording);
* the agent's own run frames: the images in the folder that holds the newest frame among PLAYABLE.json's ``recent`` (a
  folder, scanned like ``frame``), the live folder's run folder, the run folder next to it, and ``frame``.

The strip is served as NXLF frames (the live protocol's frame header, always JPEG) from
GET /api/connected/live-stream?id=<chat id>&recent=1: the newest frame first, so the card has its poster at once, then
the rest oldest first. A full-size PNG becomes a JPEG at most ``THUMB_SIDE`` wide once, cached under
``.agent_control/playable/thumbs``.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .live_view import HEAD, JPEG, MAGIC

MAX_FRAMES = 48       # frames in a strip
GAP_S = 90.0          # a pause this long between two agent frames starts a new run: the strip shows the last one
THUMB_SIDE = 960
THUMB_QUALITY = 80
THUMBS_KEPT = 600
CACHE_S = 4.0         # how long a folder's scan is reused (the card polls every 4-20 s)

_cache: dict[str, tuple[float, dict | None]] = {}
_lock = threading.Lock()
_warming: set[str] = set()


def _key(folder: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(Path(folder).resolve())).encode()).hexdigest()[:16]


def recording_dir(root: Path, folder: Path) -> Path:
    return Path(root) / ".agent_control" / "playable" / "recent" / _key(folder)


def _thumb_dir(root: Path) -> Path:
    return Path(root) / ".agent_control" / "playable" / "thumbs"


# ---- where the most recent run is -----------------------------------------------------------------------------------

def _neyvia_run(root: Path, folder: Path, receipt: dict) -> dict | None:
    where = recording_dir(root, folder)
    try:
        runs = sorted((entry for entry in where.iterdir() if entry.is_dir() and entry.name.startswith("run-")), key=lambda entry: entry.name)
    except OSError:
        return None
    for run in reversed(runs):
        try:
            meta = json.loads((run / "recent.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        frames = [{"path": run / row["file"], "at": float(row["at"]), "jpeg": True} for row in meta.get("frames") or []]
        if frames:
            build = str(meta.get("build") or "")
            return {"source": "neyvia", "frames": frames, "title": meta.get("title") or "", "build": build,
                    "sameBuild": (build == str(receipt.get("build") or "")) if build else None}
    return None


def _agent_run(folder: Path, receipt: dict) -> dict | None:
    from .playable_build import IMAGE_EXT, _newest_image, _live
    candidates: list[str] = []
    if isinstance(receipt.get("recent"), str):
        candidates.append(receipt["recent"])
    live = _live(folder, receipt)
    if live is not None:
        run = live[0].parent
        for where in (run, run.parent):
            try:
                candidates.append(str(where.relative_to(folder)))
            except ValueError:
                pass
    if isinstance(receipt.get("frame"), str):
        candidates.append(receipt["frame"])
    newest: Path | None = None
    newest_at = -1.0
    for value in candidates:
        try:
            found = _newest_image(folder, value)
            at = found.stat().st_mtime if found is not None else -1.0
        except Exception:  # noqa: BLE001 - a folder outside the chat's folder, or gone
            continue
        if at > newest_at:
            newest, newest_at = found, at
    if newest is None:
        return None
    rows = []
    try:
        with os.scandir(newest.parent) as entries:
            for count, entry in enumerate(entries):
                if count >= 8000:
                    break
                if entry.is_file() and Path(entry.name).suffix.lower() in IMAGE_EXT:
                    rows.append((entry.stat().st_mtime, Path(entry.path)))
    except OSError:
        return None
    rows.sort()
    # Only the last run: stop at the first long pause, counting back from the newest frame.
    kept = [rows[-1]] if rows else []
    for at, path in reversed(rows[:-1]):
        if kept[0][0] - at > GAP_S or len(kept) >= MAX_FRAMES:
            break
        kept.insert(0, (at, path))
    frames = [{"path": path, "at": at, "jpeg": path.suffix.lower() in (".jpg", ".jpeg")} for at, path in kept]
    return {"source": "agent", "frames": frames, "title": "", **_run_build(newest.parent, receipt)}


def _run_build(where: Path, receipt: dict) -> dict:
    """Whether the run that made these frames ran this card's build: its profile names the executable's hash."""
    wanted = {str(row.get("sha256") or "").lower() for row in receipt.get("files") or [] if isinstance(row, dict)}
    for place in (where, where.parent, where.parent.parent):
        for name in ("profile.json", "controller.json"):
            try:
                info = json.loads((place / name).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            sha = str(info.get("executableSha256") or "").lower() if isinstance(info, dict) else ""
            if sha:
                switch = info.get("switch") if isinstance(info.get("switch"), dict) else {}
                return {"sameBuild": sha in wanted, "build": str(switch.get("build") or "")[:120]}
    return {"sameBuild": None, "build": ""}


def _pick(root: Path, folder: Path, receipt: dict) -> dict | None:
    runs = [run for run in (_neyvia_run(root, folder, receipt), _agent_run(folder, receipt)) if run]
    return max(runs, key=lambda run: run["frames"][-1]["at"]) if runs else None


def _scan(root: Path, folder: Path, receipt: dict) -> dict | None:
    key = os.path.normcase(str(folder))
    now = time.monotonic()
    with _lock:
        cached = _cache.get(key)
    if cached and now - cached[0] < CACHE_S:
        return cached[1]
    run = _pick(root, folder, receipt)
    with _lock:
        _cache[key] = (now, run)
    return run


def summary(root: Path, folder: Path, receipt: dict) -> dict | None:
    """What the card says about the strip: where it came from, how many frames over how long, and when it ended."""
    run = _scan(root, folder, receipt)
    if not run:
        return None
    frames = run["frames"]
    _warm(root, run)
    return {"source": run["source"], "count": len(frames), "startedAt": frames[0]["at"], "endedAt": frames[-1]["at"],
            "seconds": round(frames[-1]["at"] - frames[0]["at"], 1), "id": f"{run['source']}:{len(frames)}:{frames[-1]['at']:.3f}",
            "sameBuild": run.get("sameBuild"), "build": run.get("build") or ""}


# ---- frames as small JPEGs ------------------------------------------------------------------------------------------

def _thumb(root: Path, path: Path) -> tuple[bytes, int, int] | None:
    """A frame as JPEG bytes and its size: a recorded JPEG as it is, anything else shrunk once and cached."""
    try:
        stat = path.stat()
    except OSError:
        return None
    if path.suffix.lower() in (".jpg", ".jpeg") and stat.st_size < 400_000:
        data = path.read_bytes()
        return data, *_jpeg_size(data)
    name = hashlib.sha1(f"{os.path.normcase(str(path))}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()
    cached = _thumb_dir(root) / f"{name}.jpg"
    try:
        data = cached.read_bytes()
        return data, *_jpeg_size(data)
    except OSError:
        pass
    from PIL import Image
    try:
        with Image.open(path) as image:
            image.draft("RGB", (THUMB_SIDE, THUMB_SIDE))
            picture = image.convert("RGB")
    except Exception:  # noqa: BLE001 - a frame still being written, or not an image
        return None
    if picture.width > THUMB_SIDE:
        picture = picture.resize((THUMB_SIDE, round(picture.height * THUMB_SIDE / picture.width)), Image.BILINEAR)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=THUMB_QUALITY)
    data = out.getvalue()
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        temp = cached.with_name(f".{cached.name}.{os.getpid()}.tmp")
        temp.write_bytes(data)
        os.replace(temp, cached)
    except OSError:
        pass
    return data, picture.width, picture.height


def _jpeg_size(data: bytes) -> tuple[int, int]:
    """Width and height from a JPEG's start-of-frame marker (no decode)."""
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[index + 7:index + 9], "big"), int.from_bytes(data[index + 5:index + 7], "big")
        index += 2 + int.from_bytes(data[index + 2:index + 4], "big")
    return 0, 0


def _warm(root: Path, run: dict) -> None:
    """Make the agent frames' thumbnails in the background, so the first time the card plays them it doesn't wait."""
    todo = [frame["path"] for frame in run["frames"] if not frame["jpeg"]]
    if not todo:
        return
    key = str(todo[-1])
    with _lock:
        if key in _warming:
            return
        _warming.add(key)

    def work() -> None:
        try:
            for path in reversed(todo):  # newest first: the poster is ready soonest
                _thumb(root, path)
            _prune(root)
        finally:
            with _lock:
                _warming.discard(key)
    threading.Thread(target=work, name="play-recent-thumbs", daemon=True).start()


def _prune(root: Path) -> None:
    try:
        rows = sorted((entry.stat().st_mtime, entry.path) for entry in os.scandir(_thumb_dir(root)) if entry.name.endswith(".jpg"))
    except OSError:
        return
    for _, path in rows[:-THUMBS_KEPT]:
        try:
            os.remove(path)
        except OSError:
            pass


def stream(root: Path, folder: Path, receipt: dict, write: Callable[[bytes], None]) -> int:
    """Write the strip as NXLF frames: seq = the frame's place in the run, target ms = its time from the run's start."""
    run = _scan(root, folder, receipt)
    if not run:
        return 0
    frames = run["frames"]
    first = frames[0]["at"]
    order = [len(frames) - 1] + list(range(len(frames) - 1))
    sent = 0
    for index in order:
        made = _thumb(root, frames[index]["path"])
        if made is None:
            continue
        data, w, h = made
        offset = max(0, int((frames[index]["at"] - first) * 1000)) & 0xFFFFFFFF
        write(HEAD.pack(MAGIC, index, w, h, JPEG, offset, len(data)) + data)
        sent += 1
    return sent


def serve(backend: Any, session_id: str, write: Callable[[bytes], None]) -> int:
    from .connected_sessions.broker import broker_for
    from .playable_build import _folder_of, load
    broker = broker_for(Path(backend.root), backend)
    folder = _folder_of(broker, session_id)
    receipt = load(folder)
    return stream(Path(backend.root), folder, receipt, write) if receipt else 0
