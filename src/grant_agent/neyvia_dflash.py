"""Offline DFlash-2 for the private Mac build. Only Q6 and the signed local kit.

The backend reads a fixed bundle-relative directory. A dedicated supervisor
owns the private process group and retains the model lease until it exits.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time

PACKAGE = "splash"
TARGET = "local/qwen4-unbound-q6"
IDLE = 300
SHUTDOWN = 8
MANIFEST = "ea1717c7ef0ea3f5b79e303f8289582bc27190222cab2668387218855b414102"
COMPACT_SYSTEM = "splash/engine/system-high.q6static"
PROFILE = "2bfc480fc8115aac14ec07d19172fd5a"
BUNDLE = Path(__file__).resolve().parents[3] / "accelerator"
_INCOMPLETE = "The DFlash-2 files are incomplete. Choose Standard or reinstall this private build."


def installed() -> bool:
    return (sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1"
            and BUNDLE.is_dir() and not BUNDLE.is_symlink())


def settings():
    target = Path(os.environ.get("NEYVIA_Q6_DIRECTORY", ""))
    if not installed() or not target.is_absolute() or target.resolve(strict=True) != target:
        raise RuntimeError("DFlash-2 requires the private Mac edition and the original local Q6 folder.")
    return BUNDLE, target, True


def _owned(path: Path, kind):
    item = path.lstat()
    if not kind(item.st_mode) or item.st_uid != os.getuid() or item.st_mode & 0o022:
        raise RuntimeError(_INCOMPLETE)
    return item


def _verify_files(root: Path, *, include_profiles: bool):
    index = root / "manifest.json"
    if _owned(index, stat.S_ISREG).st_size > 4_000_000:
        raise RuntimeError(_INCOMPLETE)
    raw = index.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST:
        raise RuntimeError(_INCOMPLETE)
    entries = json.loads(raw)["files"]
    expected = {key: fields for key, *fields in entries}
    seen = set()
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in dirs:
            _owned(Path(folder) / name, stat.S_ISDIR)
        for name in files:
            path = Path(folder) / name
            if path == index:
                continue
            key = path.relative_to(root).as_posix()
            spec = expected.get(key)
            if not spec:
                raise RuntimeError(_INCOMPLETE)
            seen.add(key)
            if spec[0] == "link":
                if not path.is_symlink() or os.readlink(path) != spec[1]:
                    raise RuntimeError(_INCOMPLETE)
                continue
            item = _owned(path, stat.S_ISREG)
            if (item.st_nlink != 1 or item.st_size != spec[1]
                    or bool(item.st_mode & 0o111) != (spec[0] == "exec")):
                raise RuntimeError(_INCOMPLETE)
            # At startup each native engine hashes its own pinned system
            # data before publishing any page. Verify Files also hashes all
            # profiles directly, even when the model is unloaded.
            if not include_profiles and (key.startswith("system/") or key == COMPACT_SYSTEM):
                continue
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != spec[2]:
                    raise RuntimeError(_INCOMPLETE)
    if seen != expected.keys():
        raise RuntimeError(_INCOMPLETE)


def verify(*, full=False, starting=False):
    root, _, _ = settings()
    for folder in (root, root / PACKAGE, root / "draft", root / "system", root / "system" / PROFILE):
        _owned(folder, stat.S_ISDIR)
    for name in ("manifest.json", "splash/python/bin/python3.13", "splash/engine/splash",
                 "splash/engine/splash-compact", "splash/engine/first8.px", COMPACT_SYSTEM, "splash/install/paths.py",
                 "splash/install/launcher.py", "draft/model.safetensors", "draft/config.json"):
        _owned(root / name, stat.S_ISREG)
    if full or starting:
        _verify_files(root, include_profiles=full)


def command(path, alias, projector, profile="default"):
    if profile not in ("default", "wide", "compact"):
        raise RuntimeError("Unknown DFlash-2 profile.")
    wide = profile == "wide"
    compact = profile == "compact"
    root, target, _ = settings()
    package = root / PACKAGE
    sock = Path(path)
    if alias != "Qwen4-35B-A3B-Unbound-Q6_K" or projector != "mmproj-BF16.gguf":
        raise RuntimeError("Splash requires the original Neyvia Q6 model.")
    if (str(sock) != path or sock.parent.parent != Path("/tmp") or not sock.parent.name.startswith("neyvia-q6-")
            or sock.name != "inference.sock" or len(os.fsencode(sock)) > 102):
        raise RuntimeError("Splash needs the private Q6 Unix socket.")
    return [
        str(package / "python/bin/python3.13"), "-IB", str(package / "install/launcher.py"),
        "serve", "--offline", "--host", "unix:" + str(sock), "--no-webui",
        "--model", TARGET, "--model-dir", str(target / (alias + "-00001-of-00002.gguf")),
        "--served-model-name", alias, "--announce-served-name",
        "--draft-model", str(root / "draft"), "--weights", "original",
        "--max-context", "64K", "--max-concurrent-requests", "16" if wide else "4",
        "--max-cache-disk", "0" if compact else "2G", "--max-cache-disk-writes", "0" if compact else "2G",
        "--shutdown-timeout", f"{SHUTDOWN}s", "--request-timeout", "180s", "--idle-release", f"{IDLE}s",
        "--mmproj", str(target / projector),
        "--max-memory", "35G" if wide else "31G" if compact else "32G",
        "--expert-memory", "off" if wide or compact else "24G",
        "--verify-rows", "all", "--ple-memory", "64M", "--ple-file-cache", "off",
        "--state-format", "fp32", "--cached-states", "exact", "--kv-format", "bf16", "--activations", "bf16",
    ]


def _metadata_directory() -> Path:
    """Reusable local GGUF index. No prompt, response or persistent KV tier."""
    managed = Path(os.environ.get("NEYVIA_RUNTIME_ROOT", ""))
    if not managed.is_absolute() or managed.resolve(strict=True) != managed:
        raise RuntimeError("The private Mac cache folder is unavailable.")
    _owned(managed, stat.S_ISDIR)
    cache = managed / "Cache"
    data = cache / "Q6 Metadata"
    for folder in (cache, data):
        folder.mkdir(mode=0o700, exist_ok=True)
        item = _owned(folder, stat.S_ISDIR)
        if folder == data and (item.st_mode & 0o077):
            raise RuntimeError("Q6 metadata needs a private folder.")
    return data


def environment(directory, profile="default"):
    # The supervisor and its child use the same private path.
    compact = profile == "compact"
    return {
        "HOME": str(directory / "home"), "TMPDIR": str(directory), "LANG": "en_US.UTF-8",
        "PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HOME": str(directory / "hub"),
        "SPLASH_DATA_DIR": str(directory / "compact-data" if compact else _metadata_directory()),
        # Verify both Q6 shards in full. Read ahead and import local
        # dependencies concurrently. Keep streamed embedding data out
        # of the file cache while building the first index.
        "NEYVIA_OPT_SPLASH_DAWN": "sparse-imports",
        # Compact restores only its own fixed tool definitions, calculated
        # offline with this layout. Live conversation caches stay in RAM.
        **({
            "NEYVIA_PRIVATE_COMPACT": "1",
            "NEYVIA_OPT_PINION": "b32",
            "NEYVIA_OPT_PINION_DENSE": "steady",
            "NEYVIA_BOUGH_LAB": "off",
        } if compact else {
            "NEYVIA_OPT_SPLASH_PROFILE_CONTENT": "1",
            "NEYVIA_OPT_SPLASH_VERIFY_AHEAD": "1",
            "NEYVIA_OPT_SPLASH_FIXED_ROOT": str(BUNDLE / "system"),
        }),
        **({"NEYVIA_OPT_SPLASH_PLACE": "reuse", "NEYVIA_OPT_SPLASH_TOGETHER": "solo"}
           if profile == "default" else {}),
    }


def start(path, alias, projector, lease, *, profile="default"):
    verify(starting=True)
    directory = Path(path).parent
    for name in ("home", "hub"):
        (directory / name).mkdir(mode=0o700)
    executable = command(path, alias, projector, profile)[0]
    if profile == "compact":
        (directory / "compact-data").mkdir(mode=0o700)
    fd = lease.fileno()
    env = environment(directory, profile)
    for key in ("NEYVIA_PRIVATE_MAC", "NEYVIA_Q6_DIRECTORY", "NEYVIA_RUNTIME_ROOT"):
        env[key] = os.environ[key]
    return subprocess.Popen(
        [executable, "-IB", str(Path(__file__).resolve()), str(os.getpid()), str(fd), path, alias, projector, profile],
        cwd=directory, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        pass_fds=(fd,), start_new_session=True, umask=0o077,
    )


def _supervise(parent, lease_fd, path, alias, projector, profile):
    """The launcher execs its server, which keeps the Metal child in this group."""
    args = command(path, alias, projector, profile)
    directory = Path(path).parent
    if (lease_fd < 3 or not stat.S_ISDIR(directory.lstat().st_mode)
            or os.getpid() != os.getpgrp() or os.getppid() != parent or parent <= 1
            or Path.cwd() != directory.resolve() or directory.lstat().st_mode & 0o077
            or directory.lstat().st_uid != os.getuid()
            or not os.path.samestat(os.fstat(lease_fd), os.stat(args[args.index("--model-dir") + 1]))):
        raise RuntimeError("Splash lost its private process group, parent or model lease.")
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Retain the same flock in this monitor through front-end exit, including
    # owner loss. The server inherits a copy in case the monitor itself exits.
    child = subprocess.Popen(args, env=environment(directory, profile), pass_fds=(lease_fd,))
    try:
        while not stopping and os.getppid() == parent and child.poll() is None:
            time.sleep(.25)
        if child.poll() is None:
            child.terminate()
        if child.wait(timeout=SHUTDOWN + 6) == 0:
            return
    finally:
        if child.poll() != 0:
            # Failed or wedged frontend. This session contains only this monitor,
            # the specific launcher and its children. Never signal a stored PID.
            os.killpg(os.getpgrp(), signal.SIGKILL)


def timing(obj, model, window):
    """Use only the final usage frame. The first emission can contain several tokens."""
    if obj.get("model") != model or "metrics" not in obj or "usage" not in obj:
        return None
    try:
        usage, metrics = obj["usage"], obj["metrics"]
        n, p, total = usage["completion_tokens"], usage["prompt_tokens"], usage["total_tokens"]
        cached, matched = usage["prompt_tokens_details"]["cached_tokens"], metrics["cache"]["matched_tokens"]
        fresh, intervals = metrics["prefill"]["tokens"], metrics["decode"]["tokens"]
        latency = metrics["request_latency"]
        prompt, decode = latency["start_to_first_token_ms"], latency["first_token_to_done_ms"]
        if (any(type(x) is not int or not 0 <= x <= window for x in (n, p, cached, matched, fresh, intervals))
                or type(total) is not int or total != n + p or cached != matched or fresh + cached != p
                or intervals >= n or any(type(t) not in (int, float) or not 0 <= t < 86_400_000
                                          for t in (prompt, decode))
                or (intervals and not decode)):
            return None
        result = {"generated": n, "intervals": intervals, "decodeMs": decode, "promptMs": prompt,
                  "cached": cached, "evaluated": fresh}
        # Native arrival to lane start. Preserve the existing counters if
        # either optional value is absent or inconsistent. Zero is measured.
        queue, wall = latency.get("queue_to_start_ms"), latency.get("wall_ms")
        if (all(type(v) in (int, float) and 0 <= v < 86_400_000 for v in (queue, wall))
                and abs(wall - queue - prompt - decode) <= 0.001):
            result.update(nativeQueueMs=queue, nativeWallMs=wall)
        return result
    except (TypeError, KeyError):
        return None


if __name__ == "__main__":
    _supervise(int(sys.argv[1]), int(sys.argv[2]), *sys.argv[3:])
