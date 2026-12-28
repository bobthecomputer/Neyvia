"""Image generation through the Codex CLI's own built-in image tool.

This is the official route available on a PC that is signed in to Codex with a
ChatGPT account: ``codex exec`` with the ``image_generation`` feature writes the
PNG under ``~/.codex/generated_images/<thread>/``. Nothing here reads or copies
credentials; the CLI uses its own login.

Every attempt leaves a small job record under ``.agent_control/image_jobs`` so
an abandoned "generating" job from a crashed or restarted backend is marked
failed instead of staying in that state forever.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .saved_keys import for_program
from .subprocess_utils import hidden_windows_subprocess_kwargs

GENERATION_TIMEOUT_SECONDS = 300
STALE_GRACE_SECONDS = 60
_IMAGE_SUFFIXES = {".png"}
# Up to PROVIDER_SLOTS generations at once (each is one `codex exec`), served first come first served. A second
# and later slot also waits while free memory is under PROVIDER_MIN_FREE_MB, so parallel jobs never page the PC.
PROVIDER_MIN_FREE_MB = int(os.environ.get("NEYVIA_IMAGE_MIN_FREE_MB") or 600)
_running: set[str] = set()   # request ids this process is generating now


def _memory_allows(running: int) -> bool:
    try:
        import psutil
        return psutil.virtual_memory().available >= PROVIDER_MIN_FREE_MB * 1024 * 1024
    except Exception:  # noqa: BLE001 - no reading: the slot bound alone applies
        return True


def _provider_pool():
    from .mod_call_lanes import FifoPool, _env_int
    global _pool
    if _pool is None:
        _pool = FifoPool(_env_int("NEYVIA_IMAGE_SLOTS", 3, 1, 8), "image provider", admit=_memory_allows)
    return _pool


_pool = None


def provider_state() -> dict[str, Any]:
    return {**_provider_pool().state(), "minFreeMb": PROVIDER_MIN_FREE_MB}


def prepare_edit_input(root: Path, request_id: str, snapshot: str) -> Path:
    """Turn the exact, bounded canvas PNG into an attachment; never infer an image."""
    from PIL import Image
    if not isinstance(snapshot, str) or not snapshot.startswith("data:image/png;base64,") or len(snapshot) > 24000000:
        raise ValueError("Image edits require a bounded PNG canvas snapshot")
    try:
        pixels = base64.b64decode(snapshot.split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(pixels)) as image:
            if image.format != "PNG" or image.width * image.height > 16777216:
                raise ValueError("Invalid canvas PNG dimensions")
            image.verify()
    except (OSError, ValueError) as error:
        raise ValueError("Image edits require a valid PNG canvas snapshot") from error
    if not request_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in request_id):
        raise ValueError("Invalid image request identifier")
    target = root / ".agent_control" / "image_jobs" / "_inputs" / (request_id + ".png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pixels)
    if target.read_bytes() != pixels:
        raise ValueError("Canvas attachment readback disagreed")
    return target.resolve()


def codex_arguments(cli: str, work_dir: Path, input_image: Path | None = None) -> list[str]:
    args = [cli, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-C", str(work_dir), "--json"]
    if input_image is not None:
        if not input_image.is_file():
            raise ValueError("Canvas attachment is missing")
        args += ["--image", str(input_image.resolve())]
    return [*args, "-"]


def prepare_edit_input(root: Path, request_id: str, snapshot: str) -> Path:
    """Turn the exact, bounded canvas PNG into an attachment; never infer an image."""
    from PIL import Image
    if not isinstance(snapshot, str) or not snapshot.startswith("data:image/png;base64,") or len(snapshot) > 24000000:
        raise ValueError("Image edits require a bounded PNG canvas snapshot")
    try:
        pixels = base64.b64decode(snapshot.split(",", 1)[1], validate=True)
        with Image.open(io.BytesIO(pixels)) as image:
            if image.format != "PNG" or image.width * image.height > 16777216:
                raise ValueError("Invalid canvas PNG dimensions")
            image.verify()
    except (OSError, ValueError) as error:
        raise ValueError("Image edits require a valid PNG canvas snapshot") from error
    if not request_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in request_id):
        raise ValueError("Invalid image request identifier")
    target = root / ".agent_control" / "image_jobs" / "_inputs" / (request_id + ".png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pixels)
    if target.read_bytes() != pixels:
        raise ValueError("Canvas attachment readback disagreed")
    return target.resolve()


def codex_arguments(cli: str, work_dir: Path, input_image: Path | None = None, references: list[Path] | None = None) -> list[str]:
    args = [cli, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-C", str(work_dir), "--json"]
    for image in ([input_image] if input_image is not None else []) + list(references or []):
        if not image.is_file():
            raise ValueError("Canvas attachment is missing")
        args += ["--image", str(image.resolve())]
    return [*args, "-"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def codex_cli_status(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Fast check that the Codex CLI exists and is signed in."""
    path = shutil.which("codex", path=(env or os.environ).get("PATH"))
    if not path:
        return {
            "ready": False,
            "reason": "codex_cli_missing",
            "message": "Pictures are made with your ChatGPT plan through Codex. Set up Codex in Settings, Connections, then try again.",
        }
    try:
        done = subprocess.run(  # noqa: S603
            [path, "login", "status"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            stdin=subprocess.DEVNULL,
            env={**os.environ, **for_program(env or {}, "codex")},
            **hidden_windows_subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ready": False,
            "reason": "codex_status_failed",
            "message": "Codex did not say whether it is signed in. Check it in Settings, Connections, then try again.",
            "path": path,
            "detail": str(exc)[-300:],
        }
    text = f"{done.stdout}\n{done.stderr}".strip()
    if done.returncode != 0 or "logged in" not in text.lower():
        return {
            "ready": False,
            "reason": "codex_auth_missing",
            "message": "Codex is not signed in. Sign in to it in Settings, Connections, then try again.",
            "path": path,
            "detail": text[-300:],
        }
    return {"ready": True, "path": path, "login": text.splitlines()[0] if text else ""}


def _jobs_dir(root: Path) -> Path:
    path = root / ".agent_control" / "image_jobs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_job(root: Path, request_id: str, **fields: Any) -> dict[str, Any]:
    path = _jobs_dir(root) / f"{request_id}.json"
    record: dict[str, Any] = {}
    if path.is_file():
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = {}
    record.update(fields)
    record["requestId"] = request_id
    record["updatedAt"] = _utc_now()
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def sweep_stale_jobs(root: Path) -> list[str]:
    """Mark running jobs from earlier backend sessions (or past deadline) failed."""
    swept: list[str] = []
    for path in list(_jobs_dir(root).glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("status") != "running":
            continue
        started = float(record.get("startedAtEpoch") or 0)
        expired = time.time() - started > GENERATION_TIMEOUT_SECONDS + STALE_GRACE_SECONDS
        if record.get("backendPid") == os.getpid() and path.stem in _running and not expired:
            continue
        _write_job(
            root,
            path.stem,
            status="failed",
            error="This generation was interrupted (the backend restarted or it ran past its deadline).",
            finishedAt=_utc_now(),
        )
        swept.append(path.stem)
    return swept


def list_jobs(root: Path, limit: int = 20) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    files = sorted(_jobs_dir(root).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files[:limit]:
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return rows


def _explain_failure(stdout: str, stderr: str, returncode: int) -> str:
    messages: list[str] = []
    for line in stdout.split("\n"):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") in {"error", "turn.failed"}:
            raw = event.get("message") or (event.get("error") or {}).get("message") or ""
            if raw:
                messages.append(str(raw))
    for line in stderr.splitlines():
        if " ERROR " in line and "websocket" not in line.lower():
            messages.append(line.split(" ERROR ", 1)[1].strip())
    text = " | ".join(dict.fromkeys(messages))[:400]
    return text or f"Codex exited with code {returncode} without producing an image."


def generated_artifact(candidate: Path, generated_root: Path, started_epoch: float) -> Path | None:
    """Only accept newly produced, decoded PNGs in Codex's own output area."""
    from PIL import Image
    try:
        path = candidate.resolve()
        if not path.is_relative_to(generated_root.resolve()) or path.suffix.lower() not in _IMAGE_SUFFIXES:
            return None
        # Two seconds accommodate filesystem timestamp precision, not an old-image fallback.
        if not path.is_file() or path.stat().st_mtime < started_epoch - 2:
            return None
        with Image.open(path) as image:
            if image.format != "PNG" or image.width * image.height > 16777216:
                return None
            image.load()
        return path
    except (OSError, ValueError):
        return None


def generate_image(
    *,
    root: Path,
    request_id: str,
    prompt_text: str,
    size: str,
    out_path: Path,
    input_image: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = GENERATION_TIMEOUT_SECONDS,
    queue_seconds: float = 0,
    cancelled=None,
    deadline: float | None = None,
    references: list[Path] | None = None,
) -> dict[str, Any]:
    """Generate exactly one image. ``references`` are attached pictures to look at (screenshots, styles), never edited. Never blocks past ``queue_seconds`` waiting for a provider slot plus ``timeout``
    generating; always returns. ``cancelled()`` turning true while queued gives up the place in the queue."""
    from .web_backend import _terminate_process_tree  # late import: avoid cycle

    from .chat_sharing import kept_here
    if held := kept_here():
        return {"ok": False, "reason": "kept_here", "message": held, "details": {}}
    sweep_stale_jobs(root)
    status = codex_cli_status(env)
    if not status.get("ready"):
        _write_job(root, request_id, status="failed", error=status["message"], finishedAt=_utc_now())
        return {"ok": False, "reason": status["reason"], "message": status["message"], "details": status}
    from .mod_call_lanes import CallerLeft
    pool = _provider_pool()
    queued_from = time.monotonic()
    try:
        admitted = pool.acquire(gone=cancelled, timeout=max(0.0, float(queue_seconds or 0)), label=request_id)
    except CallerLeft:
        return {"ok": False, "reason": "cancelled", "message": "Stopped while waiting for a free image slot", "details": {},
                "queuedSeconds": round(time.monotonic() - queued_from, 1)}
    # Seconds spent waiting for a slot: a caller whose budget pauses while queued extends it by this much.
    queued = round(time.monotonic() - queued_from, 1)
    if not admitted:
        running = next((j for j in list_jobs(root) if j.get("status") == "running"), {})
        since = str(running.get("startedAt") or "")[11:16]
        message = (
            "Another image is still generating"
            + (f" (started {since} UTC)" if since else "")
            + ". Wait for it to finish, then try again."
        )
        return {"queuedSeconds": queued, "ok": False, "reason": "generation_busy", "message": message, "details": {}}
    if deadline is not None:
        # Time spent queued comes out of the caller's budget (epoch ``deadline``), not on top of it.
        left = deadline - time.time()
        if left < 5:
            pool.release()
            return {"queuedSeconds": queued, "ok": False, "reason": "budget", "message": "The time budget was spent waiting for a free image slot", "details": {}}
        timeout = int(min(timeout, left))
    started = time.perf_counter()
    started_epoch = time.time()
    _running.add(request_id)
    try:
        _write_job(
            root,
            request_id,
            status="running",
            startedAt=_utc_now(),
            startedAtEpoch=started_epoch,
            backendPid=os.getpid(),
            route="codex exec (built-in image generation)",
            deadlineSeconds=timeout,
        )
        work_dir = root / ".agent_control" / "image_jobs" / "_work"
        work_dir.mkdir(parents=True, exist_ok=True)
        instruction = (
            ("Use your image generation tool to edit the attached image into exactly one image and nothing else. "
             if input_image else "Use your image generation tool to create exactly one image and nothing else. ") +
            (f"The {len(references)} attached picture(s) are references to study, not images to edit. " if references else "") +
            "Do not write code, run commands or edit files. "
            "Do not read credential files or the NAS runbook. "
            f"Preferred size {size or '1024x1024'}. Image request: {prompt_text}\n"
            "When done, reply with only the saved file path."
        )
        args = codex_arguments(status["path"], work_dir, input_image, references)
        if input_image is not None:
            _write_job(root, request_id, inputImagePath=str(input_image.resolve()),
                       inputImageSha256=hashlib.sha256(input_image.read_bytes()).hexdigest())
        if references:
            _write_job(root, request_id, references=[{"path": str(p.resolve()), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                                                     for p in references])
        # The instruction goes in on stdin: codex is an npm .cmd shim on Windows and a
        # command-line argument containing newlines would be cut at the first one.
        process = subprocess.Popen(  # noqa: S603
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **for_program(env or {}, "codex")},
            **hidden_windows_subprocess_kwargs(new_process_group=True),
        )
        try:
            stdout, stderr = process.communicate(input=instruction, timeout=timeout)
        except subprocess.TimeoutExpired:
            stopped = _terminate_process_tree(process)
            message = (
                f"Image generation took longer than {timeout} seconds and "
                + ("was stopped. " if stopped else "did not end when Neyvia stopped it, so Codex may still be working on it. ") +
                "Try again. If it keeps happening, check Codex in Settings, Connections."
            )
            _write_job(root, request_id, status="failed", error=message, finishedAt=_utc_now())
            return {"queuedSeconds": queued, "ok": False, "reason": "generation_timeout", "message": message, "details": {}}
        thread_id = ""
        agent_text = ""
        for line in stdout.split("\n"):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "thread.started":
                thread_id = str(event.get("thread_id") or "")
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                agent_text = str(item.get("text") or "")
        produced: Path | None = None
        codex_home = Path((env or {}).get("CODEX_HOME") or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        generated_root = codex_home / "generated_images"
        if thread_id and process.returncode == 0:
            folder = generated_root / thread_id
            if folder.is_dir():
                files = [accepted for p in folder.iterdir() if (accepted := generated_artifact(p, generated_root, started_epoch))]
                files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                produced = files[0] if files else None
        if produced is None and agent_text.strip() and process.returncode == 0:
            candidate = Path(agent_text.strip().strip("`\"'"))
            produced = generated_artifact(candidate, generated_root, started_epoch)
        if produced is None:
            message = _explain_failure(stdout, stderr, process.returncode)
            if agent_text.strip() and process.returncode == 0:
                message = f"Codex did not create an image. It said: {agent_text.strip()[:300]}"
            _write_job(root, request_id, status="failed", error=message, finishedAt=_utc_now())
            return {"queuedSeconds": queued, "ok": False, "reason": "generation_failed", "message": message, "details": {"threadId": thread_id}}
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(produced, out_path)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        _write_job(
            root, request_id, status="done", finishedAt=_utc_now(), elapsedMs=elapsed_ms,
            artifactPath=str(out_path), artifactSha256=hashlib.sha256(out_path.read_bytes()).hexdigest(), threadId=thread_id,
        )
        return {"queuedSeconds": queued, "ok": True, "elapsedMs": elapsed_ms, "threadId": thread_id, "source": str(produced)}
    except Exception as exc:  # noqa: BLE001 - the job must never stay "running"
        message = f"Image generation could not start: {exc}"
        _write_job(root, request_id, status="failed", error=message, finishedAt=_utc_now())
        return {"queuedSeconds": queued, "ok": False, "reason": "generation_error", "message": message, "details": {}}
    finally:
        _running.discard(request_id)
        pool.release()
