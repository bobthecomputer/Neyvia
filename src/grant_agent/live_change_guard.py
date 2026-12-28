"""Hash-bound preflight for worktree-to-live promotions. Never writes live state."""
import hashlib
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def annotate(entries, snapshots):
    for entry in entries:
        base, current, candidate = snapshots[entry["path"]]
        sha = lambda value: hashlib.sha256(value).hexdigest() if value is not None else None
        normalized = lambda value: value.replace(b"\r\n", b"\n") if value is not None else None
        entry.update(liveHash=sha(current), candidateHash=sha(candidate),
                     liveOnly=normalized(current) != normalized(base) and entry["action"] not in {"identical", "already-absent"})
    return entries

def protected(entries):
    return [row["path"] for row in entries if row.get("liveOnly")]


def stop_message(paths):
    return ("Stopped: these live files contain changes the worktree may replace:\n" +
            "\n".join("  " + path for path in paths) +
            "\nKeep them (merge first): resolve in the worktree, or retry apply --keep-live-changes for clean three-way merges." +
            "\nOverwrite anyway: retry apply --overwrite-live-changes to back up and replace them. Nothing written.")


def verify_unchanged(entries, live, candidate):
    changed = [row["path"] for row in entries
               if digest(Path(live) / row["path"]) != row["liveHash"]
               or digest(Path(candidate) / row["path"]) != row["candidateHash"]]
    if changed:
        raise ValueError("Files changed after the comparison; apply again before writing:\n" + "\n".join(changed))


PROMOTE = Path(__file__).resolve().parents[2] / "scripts/nx_promote.py"


def preview(worktree, live, paths=None):
    import importlib.util
    import subprocess
    import time
    from . import git_look
    from .reading_freshness import reading
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    spec = importlib.util.spec_from_file_location("neyvia_promotion_preview", PROMOTE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SANDBOX, module.MAIN = Path(worktree).resolve(), Path(live).resolve()
    module.PROMOTIONS = module.MAIN / ".agent_control/promotions"
    # This only looks, so no program that the folder's own Git settings name may start.
    module._git = lambda *args, check=True: git_look.run(module.SANDBOX, *args, capture_output=True, check=check)
    started = time.perf_counter()
    try:
        command, env = git_look.command(module.SANDBOX, "cat-file", "--batch")
        module._BASE_READER = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                               **hidden_windows_subprocess_kwargs())
        entries = module.plan(paths)
        paths = protected(entries)
        return {"ok": True, "blocked": bool(paths), "liveOnlyFiles": paths,
                "files": [{k: value for k, value in row.items() if k != "result"} for row in entries],
                "choices": ["Keep them (merge first)", "Overwrite anyway"] if paths else [],
                "message": stop_message(paths) if paths else "No live-only changes would be replaced.",
                "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
                "reading": reading(time.time(), "health")}
    except subprocess.CalledProcessError:
        raise ValueError(f"{module.SANDBOX} cannot be compared: it is not a copy that Git keeps, or its Git settings name a program.") from None
    finally:
        if module._BASE_READER is not None:
            module._BASE_READER.stdin.close()
            module._BASE_READER.wait(timeout=5)
