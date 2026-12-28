"""Shared runner for Neyvia's Rust asset tools (rust/<crate>): find the binary, run it hidden, read its one JSON line.

Every crate prints one JSON document on stdout and exits 0 (ok), 1 (a check failed or warned) or 2 (bad arguments).
A bundled bin/<exe> wins, then the release build (shared rust/target, then the crate's own), then debug.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def exe_name(crate: str) -> str:
    return crate + (".exe" if os.name == "nt" else "")


def _roots() -> list[Path]:
    """This tree, then, when it is a frozen release (releases/<stamp>/backend), the checkout it was built from:
    releases do not carry rust/, so the live service would otherwise report every crate as not built."""
    roots = [ROOT]
    manifest = ROOT.parent / "release.json"
    if ROOT.name == "backend" and manifest.is_file():
        try:
            source = json.loads(manifest.read_text(encoding="utf-8")).get("source")
        except (OSError, ValueError):
            source = None
        if isinstance(source, str) and Path(source).is_dir() and Path(source).resolve() != ROOT:
            roots.append(Path(source).resolve())
    return roots


def binary(crate: str) -> Path | None:
    name = exe_name(crate)
    # rust/target is the shared target dir the asset crates build into (their .cargo/config.toml); a crate's own
    # target/ is what an older build or a plain CARGO_TARGET_DIR-less checkout leaves.
    for root in _roots():
        for path in (root / "bin" / name, root / "rust/target/release" / name, root / "rust" / crate / "target/release" / name,
                     root / "rust/target/debug" / name, root / "rust" / crate / "target/debug" / name):
            if path.is_file():
                return path
    return None


def hidden(argv: list[str], timeout: float) -> subprocess.CompletedProcess:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=timeout, **flags)


def setup_hint(crate: str) -> list[str]:
    return [f"cargo build --release --manifest-path rust/{crate}/Cargo.toml"]


def run_json(crate: str, args: list[str], timeout: float) -> dict:
    """Run a crate's binary with args; the parsed JSON plus exit and seconds, or ok=False with the reason."""
    exe = binary(crate)
    if exe is None:
        return {"ok": False, "error": f"{crate} is not built", "setup": setup_hint(crate)}
    started = time.monotonic()
    try:
        done = hidden([str(exe), *args], timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{crate} took longer than {int(timeout)} s"}
    try:
        answer = json.loads((done.stdout or "").strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"ok": False, "exit": done.returncode, "error": (done.stderr or done.stdout or "no output").strip()[-2000:]}
    answer["exit"] = done.returncode
    answer["seconds"] = round(time.monotonic() - started, 3)
    return answer


def _caller_folder() -> Path | None:
    """The calling session's own working folder (outside-agent pack and mod calls set it), else None."""
    try:
        from .cl.host import ARTIFACT_SCOPE
        scope = ARTIFACT_SCOPE.get()
    except Exception:
        return None
    return Path(scope) if scope and Path(scope).is_dir() else None


def resolved(path) -> str:
    """An absolute path. A relative one is read from the calling session's folder when it is known, not from the
    service's folder (8 Dec: 84 art.judge calls with "86-takedown.png" looked in the Neyvia checkout and failed)."""
    p = Path(str(path)).expanduser()
    if not p.is_absolute():
        base = _caller_folder()
        if base is not None:
            p = base / p
    return str(p.resolve())


def missing(paths, what: str = "file") -> str | None:
    """A plain English refusal naming the first input that is not there, or None when all exist. The tools' own
    errors carry the OS's localized text ("Le fichier spécifié est introuvable"), which agents retried for an hour."""
    for raw in paths:
        if not raw:
            continue
        full = Path(resolved(raw))
        if not full.exists():
            hint = ""
            if not Path(str(raw)).expanduser().is_absolute():
                base = _caller_folder()
                hint = (f" (the relative path was read from {base}" if base else " (the relative path was read from the Neyvia service folder") + "; pass an absolute path)"
            parent = full.parent
            near = "" if parent.is_dir() else f"; its folder {parent} does not exist either"
            return f"No {what} at {full}{near}{hint}. Nothing was measured."
    return None
