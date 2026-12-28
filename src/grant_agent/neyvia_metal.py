"""Private Mac edition. One on-demand Metal process shared by native Neyvia chats.

Only the owning backend starts the worker. Turn subprocesses receive a private
socket path, never a TCP port or provider credential. No discovery, downloads,
shell interpolation, or fallback to another route on a load error.
"""
from __future__ import annotations

import atexit
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable

from . import neyvia_metal_images as images
from .local_caller import no_proxy_for

MODEL = "Qwen4-35B-A3B-Unbound-Q6_K"
TITLE = "Qwen4 35B · Unbound Q6"
KIND = "neyvia-metal"
BASE = "http://127.0.0.1:0/v1"  # URL syntax required by the SDK. No TCP transport is constructed.
WINDOW = 65_536
SLOTS = 4
POOL = 131_072
IDLE_SECONDS = 600
RECAP_DRAIN_SECONDS = 15
# Tuned for the bundled Apple Silicon Q6 engine. The target model keeps
# the whole vocabulary. Only the draft head tries fewer candidates.
# Share recurrent state only at a validated common prefix. Keep enough
# pool space for each admitted chat to finish its requested output.
METAL_PROFILE = {
    "NEYVIA_OPT_PRESSURE": "1",
    "NEYVIA_OPT_IMAGES": "1",
    "NEYVIA_OPT_VMAP": "1",
    "NEYVIA_OPT_RESERVE": "1",
    "NEYVIA_OPT_PREFIX": "7296",
    "NEYVIA_OPT_REPLAY_READ": "1",
    "NEYVIA_OPT_REPLAY_STORE": "1",
    "NEYVIA_OPT_HC_PROJECT": "1",
    "NEYVIA_OPT_HC_POST": "1",
    "NEYVIA_OPT_SSM_FOLD": "1",
    "NEYVIA_OPT_SSM_WINDOW": "1",
    "NEYVIA_OPT_SHARED_SUM": "1",
    "NEYVIA_OPT_SSM_CHANNELS": "64",
    "NEYVIA_OPT_ROUTE_TILES": "1",
    "NEYVIA_OPT_MOE_MAP": "1",
    "NEYVIA_OPT_FORK": "1",
    "NEYVIA_OPT_SOLO": "2",
    "NEYVIA_OPT_GROUP": "1",
    "NEYVIA_OPT_DRAFT_ROWS": "98304",
    "NEYVIA_OPT_Q8D": "r82",
    "NEYVIA_OPT_Q6D": "r82",
    # Read the original large embedding rows on demand.
    "NEYVIA_OPT_PLE": "cache",
    "NEYVIA_OPT_PLE_LANES": "1",
    "NEYVIA_OPT_PLE_BATCH": "1",
    # A smaller, in-memory proposal matrix. The target still reads Q6
    # and its complete Q8 output head for every accepted token.
    "NEYVIA_OPT_COMPACT": "q4k",
    "NEYVIA_OPT_ARGMAX": "1",
    "NEYVIA_OPT_CACHE_ONLY": "1",
    "NEYVIA_OPT_TOPK": "1",
    # Only proposals that match the verified answer may use long spans.
    # Normal conversation still uses 1–2 drafts, including tool calls.
    "NEYVIA_OPT_EDIT": "6",
    "NEYVIA_OPT_TOOL_SPAN": "12",
    "NEYVIA_OPT_GUIDE": "1",
    "NEYVIA_OPT_RENAME": "1",
    "NEYVIA_OPT_ROLLBACK": "2",
    "NEYVIA_OPT_EDIT_GROUP": "1023",
    "NEYVIA_OPT_EQUAL": "1",
    # Alternate long prompt reads with replies already in progress.
    "NEYVIA_OPT_GRAIN": "512",
    "NEYVIA_OPT_BURST": "4",
    "NEYVIA_OPT_AHEAD": "1",
    # Keep fp16 context rows and grow storage before the first write.
    "NEYVIA_OPT_CAPACITY": "16384",
    # Give each chat its own copy of an exactly matching text prefix.
    "NEYVIA_OPT_COPY_PREFIX": "1",
    # Batch independent sequences without splitting rollback state.
    "NEYVIA_OPT_RAGGED": "1",
    # Save recurrent state close to the latest changes in long text.
    "NEYVIA_OPT_TAIL": "128",
    "NEYVIA_OPT_SECOND": "4",
    # Independent recurrent rows, with the original reduction order.
    "NEYVIA_OPT_STATE": "44",
    "NEYVIA_OPT_STATE_MIN": "8",
    # Verify matching pasted documents together. Keep each chat separate.
    "NEYVIA_OPT_WIDE": "1",
    "NEYVIA_OPT_TOGETHER": "2048",
    "NEYVIA_OPT_ORDER": "4",
    "NEYVIA_OPT_SPAN": "1023",
    # Partition the candidate scan. Deliver checked replies in turns.
    "NEYVIA_OPT_LANES": "12",
    "NEYVIA_OPT_SLICE": "1",
}
PARTS = (
    (31_578_726_528, "629ebca64b66668a2a2da9b904d03a8808a33ec51a1365752ce79c00dc9dc2ad"),
    (21_760_487_616, "537fac733dd303202d4d13e517fd27eb0726b4e6452a45ae6540fa5db067ba0e"),
)


def enabled() -> bool:
    return sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1"


def _engine() -> Path:
    return Path(os.environ.get("NEYVIA_METAL_EXECUTABLE") or
                Path(__file__).resolve().parents[2] / "bin" / "neyvia-metal")


def _directory() -> Path:
    return Path(os.environ.get("NEYVIA_Q6_DIRECTORY") or
                Path.home() / "Library/Application Support/Neyvia/Models/Qwen4-35B-A3B-Unbound-v1.4/Q6_K")


def _part(i: int) -> Path:
    return _directory() / f"{MODEL}-{i:05}-of-00002.gguf"


def present() -> bool:
    """Whether any part of the Q6 model is on this Mac, complete or not."""
    return any(os.path.lexists(_part(i)) for i in range(1, len(PARTS) + 1))


# Optional local cache prepared from synthetic setup instructions only.
# Replacing either GGUF invalidates its key. The bundled engine separately
# verifies the full state digest and all 7,296 prompt tokens before a restore.
_SYSTEM_PIN = "8587781a26e69e011fdc0f510b87e6d437bbce717d0070131417f035f60322e6"
_SYSTEM_HIGH_PIN = "a0e15292bd72645f55547eec130adbb6328b59017fc61978e4051c0012d1cb31"
_FIXED_SETUPS = (
    ("NEYVIA_OPT_BASE_STATE", _SYSTEM_PIN),
    ("NEYVIA_OPT_BASE_HIGH", _SYSTEM_HIGH_PIN),
    ("NEYVIA_OPT_BASE_PASTE", "cbc175572743297881cc9b16b84da92c0384d30e17446512876d8f060ecadf78"),
    ("NEYVIA_OPT_BASE_PASTE_HIGH", "168428dfe85bdc4dcc050437e86e502fe96072d62db2e8a44548247542a15863"),
    ("NEYVIA_OPT_BASE_CHAT", "88446cfd440a510a5d96f61f0ab0f639a4d51ab01305612e4b00bb2415b15699"),
    ("NEYVIA_OPT_BASE_CHAT_HIGH", "6de3c421b582cca8ca188c3cec7f28f4badb84ec7185b55c90524443e403c711"),
    ("NEYVIA_OPT_BASE_CHAT_PASTE", "dc0260b446821370dac10bfdc07f92a9c251acb17ef0dd97ca7f598095aaadd9"),
    ("NEYVIA_OPT_BASE_CHAT_PASTE_HIGH", "87efbe804b0a4d3437d76addb6404cfa67e2c2426bc9c649f9a3ed4da6ab356a"),
)


def _fixed_system_state(pin: str) -> Path | None:
    cache = Path.home() / "Library/Caches/Neyvia/Q6"
    try:
        if cache.resolve() != cache or not cache.is_dir():
            return None
        uid = os.getuid()
        folder = cache.stat()
        if folder.st_uid != uid or folder.st_mode & 0o077:
            return None
        key = hashlib.sha256()
        for i, (size, checksum) in enumerate(PARTS, 1):
            st = _part(i).lstat()
            if (not stat.S_ISREG(st.st_mode) or st.st_size != size or
                    st.st_uid != uid or st.st_mode & 0o377):
                return None
            entry = f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}:{checksum}\n"
            key.update(entry.encode("ascii"))
        path = cache / f"{pin}-{key.hexdigest()}.bin"
        entry_stat = path.lstat()
        if (stat.S_ISREG(entry_stat.st_mode) and entry_stat.st_uid == uid and
                stat.S_IMODE(entry_stat.st_mode) == 0o400 and entry_stat.st_nlink == 1):
            return path
    except (OSError, RuntimeError):
        pass
    return None


def check_files(*, full: bool = False) -> str:
    """Check readiness on discovery. Verify checks the selected engine’s model files."""
    if not enabled():
        return "The built-in engine requires the private Mac edition."
    if worker.decoder == "dflash2":
        from . import neyvia_dflash as splash
        try:
            splash.verify(full=full)
            if not full and (issue := images.issue(_directory())):
                return issue
        except RuntimeError as exc:
            return str(exc)
        except OSError:
            return "The DFlash-2 files cannot be read. Check this private build."
    if not _engine().is_file() or not os.access(_engine(), os.X_OK):
        return "The built-in Metal engine is missing. Restore the private Mac build."
    for i, (size, checksum) in enumerate(PARTS, 1):
        p = _part(i)
        try:
            if p.is_symlink() or not p.is_file() or p.stat().st_size != size:
                return f"Q6 part {i} of 2 is missing or incomplete. Restore the original model files."
            with p.open("rb") as file:
                if file.read(4) != b"GGUF":
                    return f"Q6 part {i} is not a GGUF file."
                if full:
                    file.seek(0)
                    if hashlib.file_digest(file, "sha256").hexdigest() != checksum:
                        return f"Q6 part {i} does not match the verified release."
        except OSError:
            return f"Q6 part {i} cannot be read. Check the permissions on the model folder."
    return images.issue(_directory(), full=True) if full else ""


class _SocketHTTP(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.settimeout(self.timeout)
            client.connect(self.path)
        except BaseException:
            client.close()
            raise
        self.sock = client


def _get(path: str, endpoint: str, timeout: float = .25):
    """Bounded local management calls. Fail closed if a worker is busy or stopped."""
    client = _SocketHTTP(path, timeout)
    try:
        client.request("GET", endpoint)
        response = client.getresponse()
        return json.loads(response.read(2_000_000)) if response.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        client.close()


def _args(path: str, *, visual: bool) -> list[str]:
    return [
        str(_engine()), "--host", path, "--alias", MODEL, "--model", str(_part(1)),
        *(["--mmproj", str(_directory() / images.NAME)] if visual else []),
        "--offline", "--no-ui", "--no-context-shift", "--jinja", "--reasoning", "auto",
        "--load-mode", "mmap", "--lazy-mode", "on", "--fit", "off", "-ngl", "all", "-fa", "on",
        "-c", str(POOL), "-np", str(SLOTS), "--kv-unified", "--kv-unified-per-slot", str(WINDOW),
        "-t", "6", "-tb", "6", "-b", "2048", "-ub", "2048", "-ctk", "f16", "-ctv", "f16",
        "--spec-type", "draft-mtp", "--spec-draft-n-max", "1023",
        "--checkpoint-min-step", "1536", "--ctx-checkpoints", "10",
        "--cache-ram", "512", "--cache-prompt", "--no-cache-idle-slots",
        "--sleep-idle-seconds", str(IDLE_SECONDS),
        "--threads-http", "8", "--metrics", "--slots",
    ]


class MetalWorker:
    decoder = "standard"
    wide = False
    compact = False

    def __init__(self):
        self.lock = threading.RLock()
        self._recap = threading.Lock()
        self.process: subprocess.Popen | None = None
        self.folder: tempfile.TemporaryDirectory | None = None
        self.socket = ""
        self.loading = False
        self.failure = ""
        self.last_dispatch = 0.0
        self._chat_claims = 0
        self._handoff_until = 0.0
        self._lease = None
        self.visual = False

    def running(self) -> bool:
        process = self.process
        return process is not None and process.poll() is None

    def _resident_bytes(self) -> int | None:
        """Sample the worker itself, including resident mapped pages. Never wake Q6."""
        proc = self.process
        if proc is None or proc.poll() is not None:
            return None
        try:
            import psutil
        except ImportError:
            return None
        try:
            rss = psutil.Process(proc.pid).memory_info().rss
        except (OSError, psutil.Error):
            return None
        return rss if proc is self.process and proc.poll() is None else None

    def info(self) -> dict:
        issue = check_files()
        image_issue = images.issue(_directory()) if not issue else ""
        active = self.running()
        visual = not image_issue and not issue and (not active or self.visual)
        if active and not self.visual and not image_issue and not issue:
            image_issue = "Unload and reload Q6 to use the restored image encoder."
        props = _get(self.socket, "/props") if active and not self.loading else None
        if active and self._faulted():
            self.failure = "The Metal worker had a compute error. The next chat request will reload Q6."
        sleeping = bool((props or {}).get("is_sleeping"))
        state = ("unavailable" if issue else "loading" if self.loading else
                 "sleeping" if sleeping else "loaded" if active and props else
                 "busy" if active else "error" if self.failure else "ready")
        return {"model": MODEL, "name": TITLE, "state": state,
                "available": not issue, "issue": issue or self.failure,
                "context": WINDOW, "slots": SLOTS, "poolTokens": POOL, "idleSeconds": IDLE_SECONDS,
                "residentBytes": self._resident_bytes() if state in ("loaded", "busy") else None,
                "images": visual, "imageIssue": image_issue,
                "bytes": sum(n for n, _ in PARTS) + (images.SIZE if visual else 0),
                "loaded": state in ("loaded", "busy")}

    def _claim(self) -> None:
        # The same model files can be visible to a second copy of this app.
        # Opening two 35 GiB Metal contexts on this Mac corrupts both GPU queues.
        # The kernel releases an advisory lease on exit. No stale PID file.
        import fcntl
        lease = _part(1).open("rb")
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            lease.close()
            raise RuntimeError("The Q6 model is locked. Unload it in the other Neyvia window first.") from exc
        self._lease = lease

    def _faulted(self) -> bool:
        return bool(self.socket and Path(self.socket).with_suffix(".failed").is_file())

    def ensure(self, progress: Callable[[str], None] | None = None) -> str:
        with self.lock:
            issue = check_files()
            if issue:
                raise RuntimeError(issue)
            if self.running() and self._faulted():
                # No mid-turn restarts. Wait for in-flight calls to drain.
                slots = _get(self.socket, "/slots")
                if not isinstance(slots, list) or not slots or any(s.get("is_processing", True) for s in slots):
                    raise RuntimeError("The Metal worker is recovering. Wait for the other requests to finish.")
                self.close()
            if self.running():
                self.last_dispatch = time.monotonic()
                return self.socket
            self.close()
            self.loading, self.failure = True, ""
            try:
                if progress:
                    progress("Loading Qwen4 35B Q6 on this Mac…")
                self._claim()
                self.folder = tempfile.TemporaryDirectory(prefix="neyvia-q6-", dir="/tmp")
                self.socket = str(Path(self.folder.name) / "inference.sock")
                env = {"HOME": str(Path.home()), "TMPDIR": self.folder.name, "LANG": "en_US.UTF-8",
                       "PATH": "/usr/bin:/bin", "NEYVIA_PARENT_PID": str(os.getpid()),
                       **METAL_PROFILE}
                for key, pin in _FIXED_SETUPS:
                    state = _fixed_system_state(pin)
                    if state is not None:
                        env[key] = str(state)
                self.visual = not images.issue(_directory())
                self.process = subprocess.Popen(
                    _args(self.socket, visual=self.visual), cwd=self.folder.name, env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True, start_new_session=True, umask=0o077,
                )
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if not self.running():
                        raise RuntimeError("The Metal engine exited during startup. Check free memory and verify Q6.")
                    if (_get(self.socket, "/health", 1.0) or {}).get("status") == "ok":
                        self.last_dispatch = time.monotonic()
                        return self.socket
                    time.sleep(.12)
                raise RuntimeError("Q6 did not become ready in three minutes. Free memory and try again.")
            except BaseException as exc:
                self.failure = str(exc) if isinstance(exc, RuntimeError) else "The private Q6 worker could not start."
                self.close()
                raise
            finally:
                self.loading = False

    def load(self) -> None:
        # /health and /props deliberately do not wake a sleeping model.
        with self.lock:
            path = self.ensure()
            if (_get(path, "/props") or {}).get("is_sleeping"):
                self.loading = True
                try:
                    if not isinstance(_get(path, "/slots", 180), list):
                        raise RuntimeError("The Metal worker did not wake. Unload the model and try again.")
                finally:
                    self.loading = False

    def idle_socket(self) -> str:
        # A recap is lower priority than a chat. Never wake a model to make one.
        if self.loading or not self.running() or not self.socket or self._faulted():
            return ""
        path = self.socket
        props = _get(path, "/props")
        if not props or props.get("is_sleeping"):
            return ""
        slots = _get(path, "/slots")
        if not isinstance(slots, list) or not slots or any(s.get("is_processing", True) for s in slots):
            return ""
        return path

    @contextmanager
    def recap_socket(self):
        # Only one background recap can claim the idle worker. A foreground
        # chat never takes this lock and can still use the remaining slots.
        if not self._recap.acquire(blocking=False):
            yield ""
            return
        try:
            yield self.idle_socket()
        finally:
            self._recap.release()

    def unload(self) -> None:
        # The visible reply may be complete while its local recap is running.
        # Wait only for that optional work and never hold up a chat or load.
        dispatched = self.last_dispatch
        if not self._recap.acquire(timeout=RECAP_DRAIN_SECONDS):
            raise RuntimeError("Q6 is still finishing a recap. Try unloading again in a moment.")
        try:
            self._unload_idle(dispatched)
        finally:
            self._recap.release()

    def chat_socket(self, progress, lifetime: ExitStack | None) -> str:
        # Claim under the same lock used by both decoders to unload. Multiple
        # chats may own the socket, including gaps between their requests.
        with self.lock:
            path = self.ensure(progress)
            if lifetime is None:
                # A caller without a completion signal still needs time to
                # hand the socket to its child, even if a newer chat finishes.
                self._handoff_until = time.monotonic() + 5
            else:
                lifetime.callback(self._release_chat)
                self._chat_claims += 1
            return path

    def _release_chat(self) -> None:
        with self.lock:
            self._chat_claims -= 1

    def _chat_in_use(self) -> bool:
        return self._chat_claims > 0 or time.monotonic() < self._handoff_until

    def _unload_idle(self, dispatched: float) -> None:
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("Q6 is starting. Wait for it to finish loading.")
        try:
            if self.running():
                if self._chat_in_use():
                    raise RuntimeError("Q6 is in use. Wait for the chat to finish before unloading.")
                if self.last_dispatch != dispatched:
                    raise RuntimeError("A new Q6 request started. Wait for it to finish before unloading.")
                props = _get(self.socket, "/props") or {}
                if not props.get("is_sleeping"):
                    slots = _get(self.socket, "/slots")
                    if (not isinstance(slots, list)
                            or not slots or any(item.get("is_processing", True) for item in slots)):
                        raise RuntimeError("Q6 is in use. Wait for the chat to finish before unloading.")
            self.close()
            self.failure = ""
        finally:
            self.lock.release()

    def close(self) -> None:
        with self.lock:
            if self.running():
                self.process.terminate()
                try:
                    self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None
            if self._lease is not None:
                self._lease.close()
                self._lease = None
            self.socket = ""
            if self.folder:
                self.folder.cleanup()
                self.folder = None


class DecoderChoice:
    """One local Q6 process at a time. Changing the decoder never unloads a chat.

    The choice lives in the service. Each dispatch sends the matching decoder
    and socket to the SDK, even when a prepared worker takes the request.
    """

    def __init__(self):
        self._active = MetalWorker()
        self._selection = threading.RLock()
        self._restored = False

    @staticmethod
    def _saved() -> Path | None:
        root = Path(os.environ.get("NEYVIA_RUNTIME_ROOT", ""))
        return root / "q6-mode.txt" if root.is_absolute() and root.is_dir() else None

    def _restore(self):
        """Bring back the person's saved mode once. Without it the service starts with the standard decoder."""
        if self._restored or not enabled():
            return
        with self._selection:
            if self._restored:
                return
            self._restored = True
            try:
                saved = self._saved()
                choice = saved.read_text(encoding="utf-8").strip() if saved else ""
                if choice in ("dflash2", "dflash2-wide", "dflash2-compact"):
                    self._choose(choice)
            except FileNotFoundError:
                pass
            except (OSError, RuntimeError, ValueError) as exc:
                import logging
                logging.getLogger(__name__).warning("Saved Q6 mode unavailable (%s)", type(exc).__name__)

    @property
    def loading(self):
        return self._active.loading

    @property
    def process(self):
        return self._active.process

    @property
    def decoder(self):
        return self._active.decoder

    @property
    def wide(self):
        return self._active.wide

    def running(self):
        return self._active.running()

    def info(self):
        self._restore()
        current = self._active
        info = current.info()
        if info.get("state") == "loaded" and current._chat_in_use():
            info["state"] = "busy"
        if enabled():
            from .neyvia_dflash import installed
            if installed() or current.decoder == "dflash2":
                info["decoder"] = current.decoder
                info["parallelDrafts"] = current.wide
                info["compact"] = current.compact
                info["decoderSelectable"] = not current.loading and current.process is None
        return info

    def select(self, decoder: str):
        if not enabled() or decoder not in ("standard", "dflash2", "dflash2-wide", "dflash2-compact"):
            raise ValueError("Choose a Q6 decoder in Local models on this Mac.")
        if not self._selection.acquire(blocking=False):
            raise RuntimeError("Q6 is starting. Wait for it to finish loading.")
        try:
            self._restored = True  # a direct choice always wins over the saved one
            self._choose(decoder)
            if saved := self._saved():
                part = saved.with_suffix(".part")
                part.write_text(decoder + "\n", encoding="utf-8")
                part.replace(saved)
        finally:
            self._selection.release()

    def _choose(self, decoder: str):
        with self._selection:
            choice = ("dflash2-wide" if self.wide else
                      "dflash2-compact" if self._active.compact else self.decoder)
            if decoder == choice:
                return
            if self.loading or self.process is not None:
                raise RuntimeError("Unload Q6 or release its files before changing the decoder.")
            if decoder in ("dflash2", "dflash2-wide", "dflash2-compact"):
                from . import neyvia_dflash
                from .neyvia_splash_worker import SplashWorker
                try:
                    neyvia_dflash.verify()
                except OSError as exc:
                    raise RuntimeError("The DFlash-2 files are unavailable. Check this private build.") from exc
                if issue := images.issue(_directory()):
                    raise RuntimeError(issue)
                target = SplashWorker()
                target.wide = decoder == "dflash2-wide"
                target.compact = decoder == "dflash2-compact"
            else:
                target = MetalWorker()
            self._active.close()
            self._active = target

    def dispatch(self, progress=None, *, lifetime: ExitStack | None = None):
        self._restore()
        with self._selection:
            current = self._active
            return current.chat_socket(progress, lifetime), current.visual, current.decoder, current.wide

    def load(self):
        self._restore()
        with self._selection:
            self._active.load()

    def unload(self):
        self._active.unload()

    def close(self):
        self._active.close()

    def recap_socket(self):
        return self._active.recap_socket()


worker = DecoderChoice()
atexit.register(worker.close)


def _draft_turn() -> bool:
    return (enabled() and os.environ.get("NEYVIA_LOCAL_SERVER") == KIND
            and os.environ.get("NEYVIA_METAL_DECODER") == "dflash2")


def model_rows() -> list[dict]:
    if not enabled() or check_files():
        return []
    return [{"model": MODEL, "label": TITLE, "efforts": ["low", "high"], "defaultEffort": "low",
             "description": "On this Mac · 64K context · Low for direct replies, High for reasoning"}]


def route(progress=None, *, lifetime: ExitStack | None = None) -> dict:
    socket_path, visual, decoder, wide = worker.dispatch(progress, lifetime=lifetime)
    return {
        "args": ["--base-url", BASE, "--api-key-env", "NEYVIA_LOCAL_API_KEY", "--transport", "chat-completions"],
        "env": {"NEYVIA_LOCAL_API_KEY": "local", "NEYVIA_LOCAL_CONTEXT_TOKENS": str(WINDOW),
                "NEYVIA_LOCAL_SERVER": KIND, "NEYVIA_METAL_SOCKET": socket_path,
                "NEYVIA_METAL_IMAGES": "1" if visual else "0", "NEYVIA_METAL_DECODER": decoder,
                "NEYVIA_METAL_PARALLEL": "1" if wide else "0",
                "NEYVIA_TURN_CHECKER": "0", "NEYVIA_DESIGN_COACH": "0", "NEYVIA_OPTIONS_PROPOSER": "0",
                "OPENAI_AGENTS_DISABLE_TRACING": "1", **no_proxy_for("127.0.0.1", "localhost", "::1")},
        "server": "Neyvia Metal", "contextTokens": WINDOW, "contextKnown": True,
    }


def socket_path(config) -> str:
    """Do not reuse a previous chat's socket or let a missing one fall back to TCP."""
    if config.provider_id != "local" or config.model != MODEL or str(config.base_url or "").rstrip("/") != BASE:
        return ""
    path = Path(os.environ.get("NEYVIA_METAL_SOCKET", ""))
    try:
        parent = path.parent.lstat()
        target = path.lstat()
        if (os.environ.get("NEYVIA_LOCAL_SERVER") == KIND and path.is_absolute()
                and path.parent.parent == Path("/tmp") and path.parent.name.startswith("neyvia-q6-")
                and path.name == "inference.sock" and parent.st_uid == os.getuid()
                and parent.st_mode & 0o077 == 0 and stat.S_ISDIR(parent.st_mode)
                and target.st_uid == os.getuid() and stat.S_ISSOCK(target.st_mode)):
            return str(path)
    except OSError:
        pass
    raise RuntimeError("The private Q6 worker is unavailable. Send again to restart it on this Mac.")


# The SDK forwards usage but drops llama-server's per-request timings. Collect
# only the numeric counters for this turn, even on a reused async HTTP client.
_turn_timings: ContextVar[list[dict] | None] = ContextVar("neyvia_metal_times", default=None)


@contextmanager
def record_timings():
    calls: list[dict] = []
    token = _turn_timings.set(calls)
    try:
        yield
    finally:
        _turn_timings.reset(token)


def include_output_limit(usage, model, at):
    """Add one proven final worker request missing from an interrupted SDK run."""
    calls = _turn_timings.get()
    prior = usage.get("requestUsage")
    if (not calls or not calls[-1].get("outputLimit") or not isinstance(prior, list)
            or len(prior) != len(calls) - 1 or usage.get("requests") != len(prior)
            or usage.get("coverage") != "partial" or "stages" in usage):
        return usage
    # A previous request may come from a different transport or an
    # overlapping stream. Never infer a missing row from a count alone.
    for event, meter in zip(prior, calls):
        if (not isinstance(event, dict) or event.get("requests") != 1 or event.get("model") != model or meter.get("outputLimit")
                or event.get("inputTokens") != meter["cached"] + meter["evaluated"]
                or event.get("outputTokens") != meter.get("generated", meter["intervals"] + 1)
                or event.get("totalTokens") != event["inputTokens"] + event["outputTokens"]
                or event.get("cachedInputTokens") not in (None, meter["cached"])):
            return usage
    last = calls[-1]
    inputs = last["cached"] + last["evaluated"]
    outputs = last.get("generated", last["intervals"] + 1)
    item = {"requests": 1, "model": model, "at": at, "inputTokens": inputs, "outputTokens": outputs,
            "cachedInputTokens": last["cached"], "totalTokens": inputs + outputs, "finishReason": "length"}
    result = dict(usage)
    for key in ("requests", "inputTokens", "outputTokens", "totalTokens", "cachedInputTokens"):
        count = usage.get(key)
        if count is not None:
            if type(count) is not int or count < 0:
                return usage
            if key == "cachedInputTokens" and count != sum(c["cached"] for c in calls[:-1]):
                return usage
            if key != "cachedInputTokens" and count != sum(r[key] for r in prior):
                return usage
            result[key] = count + item[key]
    result["requestUsage"] = [*prior, item]
    return result


def generation_stats() -> dict | None:
    calls = _turn_timings.get()
    if not calls:
        return None
    # The first emission belongs to prompt evaluation. Splash reports how
    # many tokens remained after that emission, which can span several.
    # Combine the time intervals, never average per-call rates.
    generated = sum(c.get("generated", c["intervals"] + 1) for c in calls)
    n = sum(c["intervals"] for c in calls)
    ms = sum(c["decodeMs"] for c in calls if c["intervals"])
    stats = {
        "calls": len(calls), "generated": generated, "intervals": n,
        "decodeMs": round(ms, 3), "tokensPerSecond": round(1000 * n / ms, 2) if ms and n else None,
        "promptMs": round(sum(c["promptMs"] for c in calls), 3),
        "cached": sum(c["cached"] for c in calls), "evaluated": sum(c["evaluated"] for c in calls),
    }
    # The standard worker emits one initial token per call. The draft
    # worker reports the actual count separately from its timed tokens.
    if all("generated" in c for c in calls):
        stats["firstBatchTokens"] = generated - n
        # All calls in this turn or no queue number. A sum of native
        # lifetimes can exceed elapsed time when calls run in parallel.
        if all("nativeQueueMs" in c and "nativeWallMs" in c for c in calls):
            stats["nativeQueueMs"] = round(sum(c["nativeQueueMs"] for c in calls), 3)
            stats["nativeWallMs"] = round(sum(c["nativeWallMs"] for c in calls), 3)
    if any(c.get("outputLimit") for c in calls):
        stats["outputLimitedCalls"] = sum(bool(c.get("outputLimit")) for c in calls)
    return stats


class MetalComputeError(RuntimeError):
    """The Metal queue cannot recover from a failed command buffer."""


def _compute_error(payload, path: str) -> None:
    if not isinstance(payload, dict):
        return
    error = payload.get("error")
    if not isinstance(error, dict) or error.get("message") != "Compute error.":
        return
    if path:
        # Only the owning worker's mode-0700 socket directory. No output text.
        try:
            flag = Path(path).with_suffix(".failed")
            os.close(os.open(flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
        except OSError:
            pass
    raise MetalComputeError("Q6 could not finish this calculation on the Mac. Free memory and send again to reload Q6.")


def compute_failure(exc: BaseException) -> MetalComputeError | None:
    """The SDK can wrap exceptions raised by an HTTP response hook."""
    for _ in range(6):
        if isinstance(exc, MetalComputeError):
            return exc
        if not (exc.__cause__ or exc.__context__):
            break
        exc = exc.__cause__ or exc.__context__
    return None


class MetalOutputLimit(RuntimeError):
    """The local worker cut off a reply or tool argument at its length limit."""


def _time_record(line: bytes, path: str = "", *, record_limit=None) -> dict | None:
    if (b'"timings"' not in line and b'"metrics"' not in line and b'"error"' not in line
            and not (b'"finish_reason"' in line and b'"length"' in line)):
        return None
    try:
        obj = json.loads(line.removeprefix(b"data:").strip())
        if not isinstance(obj, dict):
            return None
        _compute_error(obj, path)
        # The SDK turns even a length-ending stream into a completion.
        # Stop it before a partial function call can reach the gateway.
        choices = obj.get("choices")
        if isinstance(choices, list) and any(isinstance(c, dict) and c.get("finish_reason") == "length"
                                             for c in choices):
            # The standard decoder includes timing in this final frame.
            if record_limit is not None and (stats := _worker_metrics(obj)):
                record_limit({**stats, "outputLimit": True})
            raise MetalOutputLimit("The local model reached its output limit. The reply is incomplete.")
        return _worker_metrics(obj)
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def _worker_metrics(obj):
    try:
        if _draft_turn():
            from .neyvia_dflash import timing
            return timing(obj, MODEL, WINDOW)
        t = obj.get("timings")
        if not isinstance(t, dict):
            return None
        n = t["predicted_n"]
        ms = t["predicted_ms"]
        if (type(ms) not in (int, float) or type(t["prompt_ms"]) not in (int, float)
                or not (type(n) is int and 1 <= n <= WINDOW and 0 <= ms < 86_400_000)):
            return None
        if (n > 1 and not ms) or not 0 <= t["prompt_ms"] < 86_400_000:
            return None
        if any(type(t[k]) is not int or not 0 <= t[k] <= WINDOW for k in ("cache_n", "prompt_n")):
            return None
        return {"intervals": n - 1, "decodeMs": ms, "promptMs": t["prompt_ms"],
                "cached": t["cache_n"], "evaluated": t["prompt_n"]}
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


async def _observe_timings(response, path: str) -> None:
    import httpx

    calls = _turn_timings.get()
    if response.status_code == 500:
        await response.aread()
        try:
            _compute_error(response.json(), path)
        except (ValueError, RecursionError):
            pass
    if (_draft_turn() and response.status_code == 200 and not response.is_stream_consumed
            and response.request.method == "POST" and response.request.url.path == "/v1/chat/completions"):
        from .neyvia_splash_protocol import observe
        await observe(response, path, calls)
        return
    if calls is None or response.status_code != 200 or response.is_stream_consumed:
        return
    if response.headers.get("content-type", "").startswith("application/json"):
        if record := _time_record(await response.aread(), path, record_limit=calls.append):
            calls.append(record)
        return
    original = response.stream

    class TimedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            pending = b""
            # A server can emit progress timings before the final count. Each
            # call owns one numeric record, even if a later request overlaps.
            rolling = None

            def update(record):
                nonlocal rolling
                if record is None:
                    return
                if rolling is None:
                    rolling = record
                    calls.append(rolling)
                elif record["intervals"] >= rolling["intervals"]:
                    rolling.update(record)

            def observe_line(line):
                update(_time_record(line, path, record_limit=update))

            async for chunk in original:
                data = pending + chunk
                end = data.rfind(b"\n") + 1
                pending = data[end:]
                if len(pending) > 16 * 1024 * 1024:
                    raise RuntimeError("The local model returned an invalid streaming event.")
                if end:
                    frame = data[:end]
                    for line in frame.split(b"\n"):
                        observe_line(line)
                    yield frame
            if pending:
                observe_line(pending)
                yield pending

        async def aclose(self):
            await original.aclose()

    response.stream = TimedStream()


def _display_answer(answer: str) -> str:
    """Mirror nxTurnMessages.answerBody without modifying the saved response."""
    marker = "```neyvia-options"
    if marker not in answer:
        return answer.strip()
    from .better_options import FENCE
    packet = FENCE.search(answer)
    if packet:
        try:
            data = json.loads(packet[1])
        except (ValueError, RecursionError):
            data = None
        answer = answer[:packet.start()] + answer[packet.end():]
        if isinstance(data, (dict, list)) or data:
            answer = re.sub(r"^A better way may be available:[^\n]*(?:\n|$)", "", answer, count=1, flags=re.M)
    # The thread hides partial or malformed blocks as well.
    return answer.partition(marker)[0].strip()


async def record_answer_tokens(config, usage: dict, answer: str) -> None:
    """Count only the delivered text on the active Mac worker. Metrics are optional."""
    import asyncio
    import httpx

    stats = usage.get("metal")
    if (not isinstance(stats, dict) or usage.get("parallelDrafts") or usage.get("sourceReply")
            or not isinstance(answer, str) or not 1 <= len(answer) <= 65536):
        return
    try:
        text = _display_answer(answer)
        # Cards can be interactive. Their JSON is not the text a person sees.
        if not text or "```neyvia-ui" in text or len(text.encode("utf-8")) > 65536:
            return
        path = socket_path(config)
        if not path:
            return
        async with asyncio.timeout(0.20):
            async with client_options(path)["http_client"] as client:
                response = await client.post(BASE.removesuffix("/v1") + "/tokenize",
                                             json={"content": text, "add_special": False})
                response.raise_for_status()
                ids = response.json()["tokens"]
        if (isinstance(ids, list) and 1 <= len(ids) <= 65536
                and all(type(token) is int and 0 <= token < 1_000_000 for token in ids)):
            stats.update(answerTokens=len(ids), answerUnits=len(text.encode("utf-16-le")) // 2)
    except (httpx.HTTPError, TimeoutError, RuntimeError, OSError, TypeError, KeyError, ValueError):
        # A stop, busy worker or invalid reply may omit the rate, never the answer.
        return


def client_options(path: str) -> dict:
    import httpx

    async def observe(response):
        await _observe_timings(response, path)

    transport = httpx.AsyncHTTPTransport(uds=path, trust_env=False, retries=0)
    return {"http_client": httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False,
                                             event_hooks={"response": [observe]},
                                             timeout=httpx.Timeout(600.0, connect=10.0)), "max_retries": 0}


def _document_span(task, turn, *, require_edit=True):
    """Match one exact paste between generated packets. Never search the pasted body for instructions."""
    from .intent_brief import CONTEXT_START

    if (not task or not turn.startswith("<neyvia-continuity>\nM clock ") or turn.count(task) != 1
            or (require_edit and not literal_edit_source(task))):
        return None
    marker = "\n\nCurrent workspace context:\n"
    if CONTEXT_START in turn:
        if turn.count(CONTEXT_START) != 1:
            return None
        head = turn.partition(CONTEXT_START)[0]
    else:
        head, _, extra = turn.partition(marker)
        if (turn.count(marker) != 1 or not extra.startswith("Workspace path: ")
                or "\nCurrent chat id: " not in extra):
            return None
    if not head.endswith("\n" + task):
        # The interactive broker can place a host note after the complete
        # authored request. Bound the span only; the SDK and the model
        # still receive the original note. Reject nested or partial packets.
        from .turn_brief import START, END
        before, boundary, note = head.partition("\n\n" + START + "\n")
        if (not boundary or head.count(START) != 1 or head.count(END) != 1
                or not note.startswith("Host note for this turn, from Neyvia and not from the person:\n- ")
                or not note.endswith("\n" + END)):
            return None
        head = before
    clock, found, text = head.partition("</neyvia-continuity>\n")
    if not found or len(clock) > 2048 or not head.endswith("\n" + task):
        return None
    if CONTEXT_START in turn and not text.startswith("L design-coach v3 -- "):
        # Exact tasks can have an intent note even without design guidance.
        # Permit only the known host hints before the same complete request.
        from .memory_recall import HOST_HINT_PREFIXES
        for _ in range(6):
            if text == task or not text.startswith(HOST_HINT_PREFIXES):
                break
            hint, separator, text = text.partition("\n\n")
            if not separator or "\n" in hint:
                return None
        if text != task:
            return None
    return len(head) - len(task), len(head)


def _writing_span(task, turn, workspace):
    """Recognize the exact two generated notes after a verified, standalone request."""
    from .session_compaction import _authored_request

    plan = writing_plan(task) if task else None
    if not plan or not workspace:
        return None
    suffix = (workspace + "\n\n[Neyvia] Suggested needs from this request "
              "(correct them when you call neyvia_needs): " + plan[0] + "\n\n[Neyvia] " + plan[1])
    if not turn.endswith("\n" + task + suffix):
        return None
    span = _document_span(task, turn, require_edit=False)
    if span and span[1] == len(turn) - len(suffix) and _authored_request(turn[:span[1]])[0] == task:
        return span
    return None


class DocumentRequests:
    """Keep authored spans separate from generated notes. Replay and zoom retain the complete SDK rows."""

    def __init__(self, fallback, task, turn, *, writing_task=""):
        from .capability_contracts import canonical_hash

        self.fallback = fallback
        self.saved = {}
        self.turn = ""
        self.span = None
        self.writing = None
        if span := _document_span(task, turn):
            self.turn = turn
            self.span = [*span, canonical_hash(task)]
        elif writing_task and (span := _writing_span(writing_task, turn, fallback.workspace)):
            self.writing = turn, [*span, canonical_hash(writing_task), "writing-v1"]

    def point_view(self, task, turn, render_brief):
        """Show the requested record on the opening and its verified needs replay only."""
        live = self.fallback
        if (self.span or self.writing or not isinstance(live, LiveOpening)
                or not live.high_tool_replay or not _draft_turn()
                or not (match := _single_lookup(task))
                or not isinstance(turn, str) or live.workspace not in turn or live.authored(turn) != task
                or _document_span(task, turn, require_edit=False) is None):
            return render_brief
        excerpt, count = match
        opening = False

        def render(items):
            nonlocal opening
            if live.round == 1:
                opening = False
            visible = render_brief(items) if render_brief else items
            if (live.round not in (1, 2) or not live.lookup_rows
                    or len(live.lookup_rows[1]) != 2 * live.round - 1
                    or live.receipt.get("archiveRecords") != len(live.lookup_rows[1])
                    or not isinstance(items, list) or not items or not isinstance(visible, list)
                    or len(visible) != len(items) or not all(isinstance(item, dict) for item in items)):
                return visible
            end = len(items)
            if live.round == 2:
                if (not opening or end < 3 or not live.receipt.get("lookupDeltaViews")
                        or items[-2].get("name") != "neyvia_needs"
                        or items[-1].get("type") != "function_call_output"
                        or items[-2].get("call_id") != items[-1].get("call_id")):
                    return visible
                end -= 3 if items[-3].get("type") == "reasoning" else 2
            if (not end or items[end - 1] != {"role": "user", "content": turn}
                    or any(row.get("role") != "user" for row in items[:end - 1])):
                return visible
            if live.round == 1 and live.fingerprint([items[end - 1]]) != live.lookup_rows[0]:
                return visible
            current = visible[end - 1]
            if (not isinstance(current, dict) or current.get("role") != "user"
                    or not isinstance(current.get("content"), str) or current["content"].count(task) != 1):
                return visible
            # Render a copy only. Neither input history nor the tool result
            # is touched, including any compacted continuity information.
            opening = True
            live.receipt["tableExcerptViews"] = live.receipt.get("tableExcerptViews", 0) + 1
            live.receipt["tableSourceRows"] = count
            row = {**current, "content": current["content"].replace(task, excerpt, 1)}
            return [*visible[:end - 1], row, *visible[end:]]
        return render

    def bind(self, history):
        self.saved = history.user_spans()
        # Only activate when the same chat can bind the full row digest
        # under its existing history lock for subsequent turns.
        if self.writing and history.dir is not None and history.session_id:
            self.turn, self.span = self.writing
        if self.span:
            history.current_user_span = (self.turn, self.span)
        elif isinstance(self.fallback, LiveOpening) and self.fallback.high_tool_replay:
            history.keep_opening = self.fallback.keep_lookup_opening

    def __call__(self, value):
        from .capability_contracts import canonical_hash

        if self.span and value == self.turn:
            entry, key = self.span, "verifiedDocumentViews"
        elif self.saved and value.startswith("<neyvia-continuity>\nM clock "):
            entry, key = self.saved.get(canonical_hash(value)), "replayedDocumentViews"
        else:
            return self.fallback.authored(value)
        if isinstance(entry, list) and len(entry) == 4 and entry[3] == "writing-v1":
            start, end, digest = entry[:3]
            if type(start) is int and type(end) is int and 0 <= start < end <= len(value):
                task = value[start:end]
                if (digest == canonical_hash(task)
                        and _writing_span(task, value, self.fallback.workspace) == (start, end)):
                    key = "verifiedWritingViews" if entry is self.span else "replayedWritingViews"
                    stats = self.fallback.receipt
                    stats[key] = stats.get(key, 0) + 1
                    return task
        if isinstance(entry, list) and len(entry) == 3:
            start, end, digest = entry
            if type(start) is int and type(end) is int and 0 <= start < end <= len(value):
                task = value[start:end]
                if digest == canonical_hash(task) and _document_span(task, value) == (start, end):
                    stats = self.fallback.receipt
                    stats[key] = stats.get(key, 0) + 1
                    return task
        return self.fallback.authored(value)


def paste_record(task, turn, render_brief, receipt):
    """Offer the exact pasted text as an immutable tool input on the current turn only.

    The native action receives every character of the document directly. The
    model handles the request and its arguments. The full user record stays
    in the SDK, archive and transcript. Restore the normal view after any
    other action, a retry, an attachment, a changed request or uncertain history.
    """
    parsed = _literal_parts(task)
    if not parsed or len(parsed[1]) < 1024 or turn.count(task) != 1:
        return render_brief
    _, body, _ = parsed
    envelope = (task[:-len(body)] + "[Pasted document held by neyvia_apply_quoted_edit. "
                f"{len(body)} characters. The quoted strings and scope are fixed by the request. "
                "Call that tool with no arguments to return the complete edit.]")

    def render(items):
        visible = render_brief(items) if render_brief else items
        if not isinstance(items, list) or not items or not all(isinstance(row, dict) for row in items):
            return visible
        i = len(items) - 1
        if items[-1].get("type") == "function_call_output" and len(items) >= 3:
            call, answer = items[-2:]
            if (call.get("type") != "function_call" or call.get("name") != "neyvia_needs"
                    or not call.get("call_id") or call.get("call_id") != answer.get("call_id")
                    or not isinstance(answer.get("output"), str) or not answer["output"].startswith("need: ")):
                return visible
            i -= 2
        if (items[i].get("role") != "user" or items[i].get("content") != turn
                or any(row.get("role") != "user" for row in items[:i])):
            return visible
        view = visible[i]["content"]
        if view.count(task) != 1:
            return visible
        receipt["pastedDocumentViews"] = receipt.get("pastedDocumentViews", 0) + 1
        return [*visible[:i], {**visible[i], "content": view.replace(task, envelope, 1)}, *visible[i+1:]]
    return render


def _brief_view(config, instructions, task, prompt, note, turn, *, active):
    """Render a verified duplicate once. Never modify the saved transcript."""
    from .connected_sessions.registry import make_session_id, parse_session_id
    from .external_chat_inventory import _host
    from .intent_brief import CONTEXT_START
    from .orchestration_planner import AUTONOMOUS_GUIDANCE

    if (not config.authored_request or not task or len(turn) > 131072
            or (literal_edit_source(task) and chat_replacement(task) is None and chat_replacement(task, section=True) is None)
            or not turn.startswith(prompt + note) or "\n" in note):
        return None
    sid = make_session_id("neyvia", _host()["deviceId"], config.session_id)
    line = "Current chat id: " + sid + "."
    # The system field (including the role, models and authority) stays
    # untouched. Require both exact, host-generated lines there first.
    if instructions.count(line) != 1 or instructions.count(AUTONOMOUS_GUIDANCE) != 1:
        return None
    marker = "\n\nCurrent workspace context:\n"
    suffix = "\n" + line + "\n" + AUTONOMOUS_GUIDANCE
    request, sep, context = prompt.rpartition(marker)
    if (not sep or not context.startswith(("Workspace: ", "Workspace path: "))
            or not context.endswith(suffix) or marker in request):
        return None
    if note:
        # A provisional ID must belong to this device. A resolved ID must
        # match this exact conversation. Rebinding the ID must reproduce
        # the host brief byte for byte, including field order.
        prefix = "M Current intent brief "
        before, intro, text = request.rpartition(CONTEXT_START + prefix)
        if not intro or not before.endswith(task) or CONTEXT_START in before:
            return None
        try:
            old = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if not isinstance(old, dict) or not isinstance(old.get("sessionId"), str):
            return None
        prior = parse_session_id(old["sessionId"])
        if (not prior or prior[:2] != parse_session_id(sid)[:2]
                or not (prior[2].startswith("pending:") or (active and old["sessionId"] == sid))):
            return None
        try:
            if (json.dumps(old, ensure_ascii=False, separators=(",", ":")) != text
                    or prefix + json.dumps({**old, "sessionId": sid}, ensure_ascii=False, separators=(",", ":")) != note):
                return None
        except (ValueError, RecursionError):
            return None
        request = before + CONTEXT_START + note
    elif not request.endswith(task):
        return None
    replacement = request + marker + context[:-len(suffix)] + turn[len(prompt + note):]
    return replacement, marker + context


def single_brief(config, instructions, task, prompt, note, turn):
    """Render only verified duplicate host text. Keep the durable SDK history intact."""
    plain = not literal_edit_source(task)
    view = _brief_view(config, instructions, task, prompt, note, turn, active=plain)
    if view is None:
        return None
    replacement, envelope = view

    def previous(row, number, seen):
        # A previous plain SDK request must have the same complete workspace
        # envelope, session and guidance. Reuse the current gate on both copies.
        from .session_compaction import _authored_request
        from .intent_brief import CONTEXT_START
        if not isinstance(row, dict) or set(row) != {"role", "content"} or row["role"] != "user":
            return row
        text = row["content"]
        if not isinstance(text, str) or len(text) > 131072 or text.count(envelope) != 1:
            return row
        head, _, tail = text.partition(envelope)
        if tail and not tail.startswith("M Current intent brief "):
            return row
        if not tail and (CONTEXT_START in head or not head.startswith("<neyvia-continuity>")):
            return row
        earlier = _authored_request(text if tail else head)[0]
        if not earlier or literal_edit_source(earlier):
            return row
        brief = tail.partition("\n")[0]
        prior = _brief_view(config, instructions, earlier, head + envelope, brief, text, active=True)
        if prior is None:
            return row
        # Intern only the verified generated portion, never a clock, user text
        # or trailing per-turn hint. Always keep the first exact copy in view.
        before = head.partition(CONTEXT_START)[0] if brief else head
        after = tail[len(brief):]
        value = prior[0]
        return {**row, "content": intern(value, before, after, brief, number, seen)}

    def intern(value, before, after, brief, number, seen):
        shared = value[len(before):len(value) - len(after)]
        if shared in seen:
            what = "Workspace and intent brief" if brief else "Workspace"
            priority = " Latest user corrections take precedence." if brief else ""
            value = before + f"\n\n[{what} as in user message {seen[shared]}.{priority}]" + after
        else:
            seen[shared] = number
        return value

    def render(items):
        # If steering, replay or compaction changed the actual request, use
        # the unmodified host view. Never inspect tool output for markers.
        if isinstance(items, list):
            for i in range(len(items) - 1, -1, -1):
                row = items[i]
                if isinstance(row, dict) and row.get("role") == "user":
                    if row.get("content") == turn:
                        history = items[:i]
                        latest = replacement
                        if plain and len(history) <= 128:
                            seen, number = {}, 0
                            # Only a plain user record directly followed by a model response.
                            for pos, event in enumerate(history[1:]):
                                if not isinstance(history[pos], dict) or history[pos].get("role") != "user":
                                    continue
                                number += 1
                                if isinstance(event, dict) and (event.get("role") == "assistant"
                                                               or event.get("type") == "function_call"):
                                    history[pos] = previous(history[pos], number, seen)
                            # Repeating the original goal after a user correction can
                            # make a superseded requirement look current. Its first
                            # verified copy is still present in the same request.
                            if seen and note:
                                from .intent_brief import CONTEXT_START
                                before = prompt.partition(CONTEXT_START)[0]
                                after = turn[len(prompt + note):]
                                latest = intern(replacement, before, after, note, number + 1, seen)
                        return [*history, {**row, "content": latest}, *items[i + 1:]]
                    break
        return items
    return render


def stable_instructions(config, text: str) -> str:
    """Keep the per-chat identifier behind the reusable host policy.

    Move only our exact, unique system line. Never parse the user message,
    change its role, remove a tool, or infer an ID from untrusted text.
    """
    if (config.provider_id != "local" or config.model != MODEL or not config.instructions_file
            or os.environ.get("NEYVIA_LOCAL_SERVER") != KIND):
        return text
    from .connected_sessions.registry import make_session_id
    from .external_chat_inventory import _host
    sid = make_session_id("neyvia", _host()["deviceId"], config.session_id)
    line = "Current chat id: " + sid + "."
    marker = "\n\n" + line + "\n"
    if text.count(marker) != 1:
        return text
    head, _, tail = text.partition(marker)
    if not head.strip() or not tail.strip():
        return text
    return head + "\n\n" + tail + "\n\n" + line


def _table_key(question):
    """One explicit, labelled numeric key in a short lookup. Decline changes and ranges."""
    if (not isinstance(question, str) or not 8 <= len(question) <= 480 or not question.isprintable()
            or len(re.findall(r"\d+", question)) != 1
            or re.search(r"[\[\]{}<>/\\|=@\x60]", question)
            or re.search(r"\b(?:change|replace|instead|update|correct|ignore|edit|delete|exclude|except|never|"
                         r"not|don't|remplace|change[r]?|modifie|corrige|sauf|sans|pas|supprime)\b", question, re.I)
            or not re.search(r"\b(?:which|what|give|find|show|tell|return|reply|look|"
                             r"quel(?:le)?|donne|cherche|trouve|indique|réponds|affiche)\b", question, re.I)):
        return None
    match = re.search(r"(?<![\w-])([^\W\d_]{2,30}) ([0-9]{3,12})(?![\w-])", question)
    return (match[1].casefold(), match[2]) if match else None


def _table_row(source, key):
    """Extract evidence, never a computed answer. All rows must share the same data grammar."""
    if not isinstance(source, str) or not 8192 <= len(source) <= 120000:
        return None
    intro, split, data = source.partition("\n\n")
    if not split or not 1 <= len(intro) <= 720 or not intro.isprintable():
        return None
    rows = data.split("\n")
    if not 64 <= len(rows) <= 3000:
        return None
    separators = [s for s in (" / ", " ; ", " | ", ", ", "\t") if s in rows[0]]
    if len(separators) != 1:
        return None
    tokens = re.compile(r"(?:[^\W\d_]{1,36}|[A-Za-z]{0,8}[0-9]{1,16})")
    labelled = re.compile(r"([^\W\d_]{1,28}) ([A-Za-z]{0,8}[0-9]{1,16})")
    first = re.compile(r"([^\W\d_]{2,30}) ([0-9]{3,12})")
    seen, shape, found = set(), None, None
    for row in rows:
        if len(row) > 160:
            return None
        cells = row.split(separators[0])
        if not 2 <= len(cells) <= 8:
            return None
        match = first.fullmatch(cells[0])
        if not match or match[1].casefold() != key[0] or match[2] in seen:
            return None
        seen.add(match[2])
        layout = []
        for field in cells[1:]:
            if tokens.fullmatch(field):
                layout.append(1 if field.isalpha() else 2)
            elif named := labelled.fullmatch(field):
                layout.append(named[1].casefold())
            else:
                return None
        if layout.count(1) > 1:
            return None
        if shape is None:
            shape = layout
        elif shape != layout:
            return None
        if match[2] == key[1]:
            found = row
    return found


def _single_lookup(task):
    """Recognize a point query, not an instruction to work on the whole table."""
    if not isinstance(task, str) or not 8192 <= len(task) <= 120000:
        return None
    question, gap, data = task.partition("\n\n")
    if not gap or not (key := _table_key(question)) or not (row := _table_row(task, key)):
        return None
    cells = re.split(r" / | ; | \| |, |\t", row)
    labels = [match[1].casefold() for cell in cells[1:]
              if (match := re.fullmatch(r"([^\W\d_]{1,28}) [A-Za-z]{0,8}[0-9]{1,16}", cell))]
    words = set(re.findall(r"[^\W\d_]+", question.casefold()))
    fields = [word for word in labels if word in words]
    if len(fields) != 1 or fields[0] == key[0]:
        return None
    field = re.escape(fields[0])
    record = re.escape(key[0] + " " + key[1])
    # Positive grammar only. Never remove other rows based on a keyword
    # search. Both the object and the requested column come from the data.
    en = (rf"(?:(?:find|look up|show) (?:the )?{record}|"
          rf"(?:what is|which is|find|give me|give|show|return) (?:only )?(?:the )?({field}) "
          rf"(?:for|of|on) (?:the )?{record})"
          rf"(?: (?:in|from|on) this (?:[\w]+ )?(?:table|list|sheet|inventory|file|manifest))?"
          rf"(?:[.?] (?:reply|respond|return|give|show|output) (?:with )?only (?:the |its )?({field})"
          rf"(?:,? (?:including|with) (?:the )?initial [a-z])?)?[.?]?")
    fr = (rf"(?:(?:quel|quelle) ({field}) (?:porte|a) (?:le |la |l['’])?{record}|"
          rf"(?:quel est|quelle est|donne|indique|affiche) (?:uniquement )?(?:le |la |l['’])?({field})"
          rf" (?:du |de la |de l['’]){record}|(?:trouve|cherche) (?:le |la |l['’])?{record})"
          rf"(?: dans (?:ce|cet|cette) (?:tableau|liste|inventaire|fichier|registre))?"
          rf"(?: ?[.?] (?:donne|affiche|indique|retourne) (?:uniquement|seulement) "
          rf"(?:son |sa |le |la |l['’])?({field})(?: avec (?:le |la )?[a-z] initiale?)?)? ?[.?]?")
    if not any((intent := re.fullmatch(pattern, question.casefold())) and intent.lastindex
               for pattern in (en, fr)):
        return None
    size = data.count("\n") + 1
    text = (question + gap + f"[Neyvia · exact matching row from {size} user-supplied rows. "
            "Full table retained in the original message.]\n" + row)
    return text, size


class LiveOpening:
    """Track only the SDK records just archived for this exact model call.

    No chat contents or third-party identifiers are retained here. The
    durable archive and its budgeted capsule are still built on every call.
    """
    def __init__(self, receipt, config):
        from .connected_sessions.registry import make_session_id
        from .external_chat_inventory import _host
        from .orchestration_planner import AUTONOMOUS_GUIDANCE

        self.receipt = receipt
        self.snapshot = None
        self.round = 0
        self.reasoned = False
        self.opening_digest = None
        self.writing_receipt = None
        self.track_reasoning = False
        if (os.environ.get("NEYVIA_LOCAL_SERVER") == KIND and config.provider_id == "local"
                and config.model == MODEL and config.agent_role == "chat" and config.permission_mode == "read-only"
                and not config.allow_mutations and not config.goal_mode):
            from .needs_ladder import needs_mode
            self.track_reasoning = needs_mode(config.provider_id, config.model) == "required"
        self.edit_prefix = None
        self.high_tool_replay = self.track_reasoning and getattr(config, "reasoning_effort", "") == "high"
        self.lookup_rows = None
        self.lookup_front = None
        self.lookup_view = None
        self.lookup_prior = None
        self.lookup_visible = None
        self.lookup_empty = False
        self.lookup_chain = 0
        self.tool_span = None
        self.tool_link = None
        self.read_span = None
        sid = make_session_id("neyvia", _host()["deviceId"], config.session_id)
        # A read-only chat runs in a fresh mirror. Its envelope identifies
        # the persistent project whose history we are reading.
        project = config.control_root or config.root
        self.workspace = (f"\n\nCurrent workspace context:\nWorkspace path: {project}.\n"
                          f"Current chat id: {sid}.\n{AUTONOMOUS_GUIDANCE}")

    def authored(self, value):
        """Read a native SDK user row without attributing its host envelope to the person."""
        from .session_compaction import _authored_request

        # A chat without a named workspace has no "Workspace:" line.
        # Only strip our complete envelope for this directory and chat.
        # Leave ambiguous rows, quoted markers and the saved SDK text intact.
        if (value.startswith("<neyvia-continuity>\nM clock ") and "</neyvia-continuity>\n" in value
                and value.count("\n\nCurrent workspace context:\n") == 1):
            before, found, extra = value.rpartition(self.workspace)
            if found and (not extra or (extra.startswith("\n\n[Neyvia] Suggested needs from this request "
                                                         "(correct them when you call neyvia_needs): ")
                                        and "\n" not in extra[2:])):
                value = before
        return _authored_request(value)[0]

    @staticmethod
    def fingerprint(items):
        from .continuity_capsule import _hash
        try:
            return _hash(items)
        except (TypeError, ValueError, RecursionError):
            # Unknown SDK extensions are ineligible, never silently dropped.
            return None

    @staticmethod
    def _reasoned_needs(history, handles):
        """Recognize only the private SDK's user, reasoning, needs, result sequence."""
        if (not isinstance(history, list) or len(history) != 4 or len(handles) != 3
                or not all(isinstance(item, dict) for item in history)
                or not all(isinstance(handle, str) and handle for handle in handles)
                or len(set(handles)) != 3):
            return False
        user, thought, call, result = history
        if (set(user) != {"role", "content"} or user["role"] != "user"
                or not isinstance(user["content"], str) or not 1 <= len(user["content"]) <= 16384
                or set(thought) != {"type", "id", "summary", "provider_data"} or thought["type"] != "reasoning"
                or set(call) != {"type", "name", "call_id", "arguments", "id", "provider_data"}
                or call["type"] != "function_call" or call["name"] != "neyvia_needs"
                or set(result) != {"type", "call_id", "output"} or result["type"] != "function_call_output"
                or not isinstance(call["call_id"], str) or not call["call_id"].strip()
                or call["call_id"] != result["call_id"] or not isinstance(result["output"], str)
                or not result["output"].startswith("need: ") or not result["output"][6:].strip()
                or "\nNeyvia UI feedback:" in result["output"]):
            return False
        provider, summary = thought["provider_data"], thought["summary"]
        if (not isinstance(provider, dict) or set(provider) != {"model", "response_id"}
                or provider != call["provider_data"] or provider["model"] != MODEL
                or not all(isinstance(key, str) and key for key in (provider["response_id"], thought["id"], call["id"]))
                or not isinstance(summary, list) or len(summary) != 1 or not isinstance(summary[0], dict)
                or set(summary[0]) != {"type", "text"} or summary[0]["type"] != "summary_text"
                or not isinstance(summary[0]["text"], str) or not summary[0]["text"]
                or not isinstance(call["arguments"], str)):
            return False
        return LiveOpening._needs_arguments(call["arguments"])

    @staticmethod
    def _needs_arguments(arguments):
        try:
            # Keep pairs, so a duplicate needs field cannot silently replace the first.
            args = json.loads(arguments, object_pairs_hook=list)
        except (ValueError, RecursionError):
            return False
        return (isinstance(args, list) and len(args) == 1 and isinstance(args[0], tuple)
                and args[0][0] == "needs" and isinstance(args[0][1], str) and bool(args[0][1].strip()))

    def bind_writing(self, turn, call_id, arguments, reply):
        """Bind one real SDK invocation to this exact verified first user row."""
        if (not self.track_reasoning or self.round != 1 or self.snapshot is None
                or len(self.snapshot[1]) != 1 or self.writing_receipt is not None
                or not all(isinstance(s, str) and s for s in (turn, call_id, arguments, reply))
                or self.fingerprint([{"role": "user", "content": turn}]) != self.snapshot[0]):
            return False
        self.writing_receipt = self.fingerprint([self.snapshot[1][0], turn, call_id, arguments, reply])
        return self.writing_receipt is not None

    def capture(self, history, handles):
        self.round += 1
        if self.high_tool_replay:
            if self.round <= 2:
                self.lookup_rows = self._lookup_rows(history, handles)
            prior = self.snapshot if self.round == 2 else self.tool_span
            self.read_span = (_file_span(prior, history, handles, 7)
                              if self.round == 3 and self.tool_link and _draft_turn() else None)
            self.tool_span = self._tool_pair(history, handles, prior)
        self.snapshot = None
        self.reasoned = False
        if self.round == 2 and self.opening_digest and self._reasoned_needs(history, handles):
            # capture_history intentionally gives reasoning no archive handle.
            # Bind all four SDK rows. Keep the three real handles in archive order.
            if digest := self.fingerprint(history):
                self.snapshot = (digest, tuple(handles))
                self.reasoned = True
            return
        if (isinstance(history, list) and 3 <= len(history) == len(handles) <= 64
                and all(isinstance(item, dict) for item in history)
                and history[0].get("role") == "user" and history[1].get("role") != "user"
                and history[-1].get("role") == "user"):
            if digest := self.fingerprint(history):
                self.snapshot = (digest, tuple(handles))
            return
        if (not isinstance(history, list) or len(history) not in (1, 3)
                or len(history) != len(handles) or not all(isinstance(x, dict) for x in history)):
            return
        user = history[0]
        if (user.get("role") != "user" or not isinstance(user.get("content"), str)
                or not 1 <= len(user["content"]) <= 16384):
            return
        if len(history) == 3:
            _, call, answer = history
            if (call.get("type") != "function_call" or call.get("name") != "neyvia_needs"
                    or answer.get("type") != "function_call_output"
                    or not call.get("call_id") or call["call_id"] != answer.get("call_id")
                    or not isinstance(answer.get("output"), str)):
                return
            if self.writing_receipt:
                # Verbatim acknowledgments have no generic success marker.
                # A changed request, result, tool argument or ID cannot match.
                if (self.round != 2 or set(user) != {"role", "content"}
                        or set(call) != {"arguments", "call_id", "name", "type", "id", "provider_data"}
                        or set(answer) != {"call_id", "output", "type"}
                        or not all(isinstance(h, str) and h for h in handles) or len(set(handles)) != 3
                        or self.fingerprint([handles[0], user["content"], call["call_id"], call["arguments"],
                                             answer["output"]]) != self.writing_receipt):
                    return
                self.receipt["writingReceiptMatches"] = 1
            elif not answer["output"].startswith("need: "):
                return
        if digest := self.fingerprint(history):
            self.snapshot = (digest, tuple(handles))

    @staticmethod
    def _checked_pair(call, answer, thought=None):
        provider = call.get("provider_data")
        if (set(call) != {"type", "id", "name", "arguments", "call_id", "provider_data"}
                or call["type"] != "function_call" or not isinstance(call["arguments"], str)
                or len(call["arguments"]) > 65536 or not isinstance(provider, dict)
                or set(provider) != {"model", "response_id"} or provider["model"] != MODEL
                or set(answer) != {"type", "call_id", "output"} or answer["type"] != "function_call_output"
                or answer["call_id"] != call["call_id"] or not isinstance(answer["output"], str)
                or len(answer["output"]) > 65536 or "\nNeyvia UI feedback:" in answer["output"]):
            return None
        name, token, response = call["name"], call["call_id"], provider["response_id"]
        if not all(isinstance(x, str) and len(x) <= 256 and x.strip() for x in (name, token, response, call["id"])):
            return None
        if thought is not None:
            if thought.get("type") != "reasoning":
                return None
            summary = thought.get("summary")
            if (set(thought) != {"type", "id", "summary", "provider_data"} or thought["provider_data"] != provider
                    or not isinstance(thought["id"], str) or not thought["id"].strip()
                    or not isinstance(summary, list) or len(summary) != 1 or not isinstance(summary[0], dict)
                    or set(summary[0]) != {"type", "text"} or summary[0]["type"] != "summary_text"
                    or not isinstance(summary[0]["text"], str) or not 1 <= len(summary[0]["text"]) <= 65536):
                return None
        return name, token, response

    def _tool_pair(self, history, handles, prior):
        """Recognize one additional SDK tool pair, after an optional High reasoning item."""
        if (not prior or not 2 <= self.round <= 9 or (self.round > 2 and not self.tool_link)
                or not isinstance(history, list) or len(handles) != 2 * self.round - 1
                or not len(handles) <= len(history) <= len(handles) + self.round - 1
                or not all(isinstance(item, dict) for item in history)
                or set(history[0]) != {"role", "content"} or history[0]["role"] != "user"
                or not all(isinstance(h, str) and 1 <= len(h) <= 256 for h in handles)
                or len(set(handles)) != len(handles) or tuple(handles[:-2]) != prior[1]):
            return None

        # Keep the entire optional reasoning item in both SDK fingerprints.
        thought = history[-3] if history[-3].get("type") == "reasoning" else None
        identity = self._checked_pair(history[-2], history[-1], thought)
        if not identity:
            return None
        name, token, response = identity
        if self.round == 2:
            if name != "neyvia_needs":
                return None
        elif name not in ("run", "neyvia_program_run", "neyvia_tools_search",
                          "neyvia_tools_describe", "neyvia_native_call"):
            return None

        start = -3 if thought is not None else -2
        previous = history[:start]
        if (self.fingerprint(previous) != prior[0]
                or any(row["call_id"] == token or row["provider_data"]["response_id"] == response
                       for row in previous if row.get("type") == "function_call")):
            return None
        if digest := self.fingerprint(history):
            return digest, tuple(handles)
        return None

    def _lookup_rows(self, history, handles):
        """Bind the unabridged SDK rows on either side of one mandatory lookup.

        Reasoning items have no archive handles. Count the two new handles
        independently of the SDK row count, including on follow-up turns.
        No text or tool output survives the model request here.
        """
        if (not isinstance(history, list) or not 1 <= len(history) <= 128
                or not all(isinstance(row, dict) for row in history)
                or not handles or len(handles) != sum(row.get("type") != "reasoning" for row in history)
                or not all(isinstance(h, str) and 1 <= len(h) <= 256 for h in handles)
                or len(set(handles)) != len(handles)):
            return None
        if self.round == 1:
            last = history[-1]
            if (set(last) != {"role", "content"} or last["role"] != "user"
                    or not isinstance(last["content"], str) or not 1 <= len(last["content"]) <= 131072):
                return None
        else:
            if not self.lookup_rows or len(history) < 3 or tuple(handles[:-2]) != self.lookup_rows[1]:
                return None
            thought = history[-3] if history[-3].get("type") == "reasoning" else None
            pair = self._checked_pair(history[-2], history[-1], thought)
            prior = history[:-3] if thought is not None else history[:-2]
            if (not pair or pair[0] != "neyvia_needs" or not self._needs_arguments(history[-2]["arguments"])
                    or not history[-1]["output"].startswith("need: ") or not history[-1]["output"][6:].strip()
                    or self.fingerprint(prior) != self.lookup_rows[0]
                    or any(row.get("call_id") == pair[1]
                           or (isinstance(row.get("provider_data"), dict)
                               and row["provider_data"].get("response_id") == pair[2]) for row in prior)):
                return None
            self.lookup_empty = self.receipt.get("status") == "empty" and len(handles) == 3
        if digest := self.fingerprint(history):
            return digest, tuple(handles)
        return None

    def lookup_excerpt(self, request, turn, history):
        """One verbatim row from a faded opening in this exact chat. No cache or file lookup."""
        if (not self.high_tool_replay or self.round not in (1, 2) or not self.lookup_rows
                or self.fingerprint(history) != self.lookup_rows[0]):
            return None
        key = _table_key(request)
        if not key:
            return None
        users = [item for item in history if item.get("role") == "user"]
        if (not 2 <= len(users) <= 12 or users[0] is not history[0]
                or users[-1].get("content") != turn):
            return None
        source = None
        for i, item in enumerate(users):
            value = item.get("content")
            if (set(item) != {"role", "content"} or not isinstance(value, str)
                    or len(value) > (131072 if i == 0 else 16384)
                    or value.count("\n\nCurrent workspace context:\n") != 1
                    or self.workspace not in value):
                return None
            task = self.authored(value)
            if not task or _document_span(task, value, require_edit=False) is None:
                return None
            if i == 0:
                source = task
            elif i == len(users) - 1:
                if task != request:
                    return None
            else:
                earlier = _table_key(task)
                if not earlier or earlier[0] != key[0] or earlier == key:
                    return None
        return _table_row(source, key)

    def keep_lookup_opening(self, history):
        """Only an intact opening step that render() would already restore verbatim."""
        span = self.lookup_rows if self.round == 2 else self.tool_span
        if (not self.high_tool_replay or not span or not (self.lookup_front or self.lookup_empty)
                or not 2 <= self.round <= 9 or len(span[1]) != 2 * self.round - 1
                or (self.round > 2 and self.lookup_chain != self.round - 1)
                or self.fingerprint(history) != span[0]
                or len(history[0]["content"]) <= 16384):
            return False
        self.receipt["lookupWindowKept"] = self.round - 1
        return True

    def bind_lookup_view(self, turn, source, view):
        """Link an ordinary fading replay to this round's intact SDK archive.

        Keep only digests. The view must still contain the current user row,
        plus the entire checked needs exchange when one has just finished.
        """
        self.lookup_view = None
        if (not self.high_tool_replay or self.round not in (1, 2) or not self.lookup_rows
                or self.fingerprint(source) != self.lookup_rows[0]):
            return
        added = 0 if self.round == 1 else (3 if source[-3].get("type") == "reasoning" else 2)
        last = len(source) - added - 1
        if (last < 1 or len(view) < added + 2
                or source[last] != {"role": "user", "content": turn}
                or view[-1 - added:] != source[last:]
                or not any(x.get("role") == "user" for x in source[:last])):
            return
        if self.round == 2 and (not self.lookup_prior or self.fingerprint(view[:-added]) != self.lookup_prior):
            return
        if stamp := self.fingerprint(view):
            self.lookup_view = self.round, stamp

    def lookup_delta(self, history, cap, lead, fresh, at):
        """Keep a long request or replay in place when only a needs result was added.

        This path follows the ordinary compact projections. Keep the entire
        current packet, including omitted counts and historical permissions.
        Only a digest of a matching first layout permits splitting it.
        """
        from .cl.tokens import count_tokens
        from .continuity_capsule import project_record
        from .prompt_contract import SEPARATOR, place_packets

        if (not self.lookup_rows or self.round > 2
                or self.receipt.get("archiveRecords") != len(self.lookup_rows[1])):
            return None
        stamp = self.fingerprint(history)
        faded = stamp != self.lookup_rows[0]
        if faded and (self.lookup_view != (self.round, stamp) or "visible_records" in cap):
            return None
        if self.round == 1:
            self.lookup_prior = stamp if faded else None
            if "visible_records" in cap:
                self.lookup_visible = self.snapshot
            self.lookup_front = self.fingerprint([lead, fresh])
            return None
        if faded != bool(self.lookup_prior) or "records" not in cap:
            return None
        handles = self.lookup_rows[1]
        rows = cap["records"]
        added = project_record({"handle": handles[-1], "sequence": len(handles), "data": history[-1]})
        if not isinstance(rows.get("tool_results"), list) or rows["tool_results"][-1:] != [added]:
            return None
        start, tail = list(lead), fresh
        if self.lookup_front:
            before = {**cap, "records": {**rows, "tool_results": rows["tool_results"][:-1]}}
            if self.lookup_visible:
                prior = history[:-3] if history[-3].get("type") == "reasoning" else history[:-2]
                before = self.visible_records(prior, before, previous=True)
            base = _packet_text(before)
            if self.fingerprint([lead, base]) != self.lookup_front:
                return None
            tail = _packet_text({"authority": "historical-only", "current_tool_result": added})
            budget = self.receipt.get("budgetTokens")
            if type(budget) is not int or count_tokens(base) + count_tokens(SEPARATOR + tail) > budget:
                return None
            start.append(base)
        elif (not self.lookup_empty or at or len(rows["tool_results"]) != 1
              or any(values for key, values in rows.items() if key not in ("asks", "tool_results"))
              or not isinstance(cap.get("omitted"), dict) or any(cap["omitted"].values())):
            return None
        front = [{"role": "user", "content": SEPARATOR.join(start)}] if start else []
        if (not at and len(handles) == 3 and not self.lookup_visible
                and len(history[0]["content"]) > 16384):
            # A long user row is deliberately outside project()'s short-turn
            # bounds. Seed the same checked tool chain with its SDK digest,
            # only after the actual needs packet passed every layout check.
            self.tool_span = self.lookup_rows
            self.tool_link = self.fingerprint([lead, cap])
            self.lookup_chain = self.round
        if faded:
            self.receipt["fadedLookupViews"] = 1
        self.receipt["lookupDeltaViews"] = 1
        return place_packets([*history[:at], *front, *history[at:]], [tail])

    def _permission_parts(self, cap, handles):
        from .cl.tokens import count_tokens
        from .continuity_capsule import START, END, _json
        from .prompt_contract import SEPARATOR

        rows = cap["records"]
        ref = {"handle": handles[0], "sequence": 1}
        view = {key: cap[key] for key in ("schema", "policy", "archive")}
        view["current_user"] = {**ref, "source": "live user message below"}
        view["permission_copy"] = {**ref, "authority": "historical-only"}
        front = START + "\n" + _json(view) + "\n" + END
        tail = _packet_text({"authority": "historical-only", "original_intent": cap["original_intent"],
                             "records": rows, "omitted": cap["omitted"]})
        budget = self.receipt.get("budgetTokens")
        if type(budget) is not int or count_tokens(front) + count_tokens(SEPARATOR + tail) > budget:
            return None
        return front, tail

    def _parallel_file_packet(self, history, cap, lead, request):
        if (not self.read_span or not self.tool_link or not isinstance(request, str)
                or _file_receipts(history, cap, self.read_span, self.receipt) is None
                or request not in history[0]["content"]):
            return None
        rows = cap["records"]
        before = {**cap, "records": {**rows, "tool_results": rows["tool_results"][:1]}}
        if self.fingerprint([lead, before]) != self.tool_link:
            return None
        return self._permission_parts(cap, self.read_span[1])

    def _tool_tail(self, history, cap, lead, fresh, request):
        """Keep the live opener in place through a serial read-only tool chain.

        The entire current capsule stays in the request. Only its placement
        changes. Neither prior output nor prior policy text is held here.
        """
        from .continuity_capsule import project_record
        from .prompt_contract import SEPARATOR, place_packets

        if (self.round < 3 or not self.tool_link or not self.tool_span
                or self.receipt.get("archiveRecords") != len(self.tool_span[1])
                or self.fingerprint(history) != self.tool_span[0]
                or not isinstance(request, str) or request not in history[0]["content"]):
            return None
        handles = self.tool_span[1]
        rows = cap["records"]
        if (not all(isinstance(rows.get(k), list) for k in ("tool_results", "failures"))
                or len(rows["tool_results"]) + len(rows["failures"]) != self.round - 1):
            return None

        # The previous packet must keep all its original fields
        # except for one additional result. Check permissions, pending work,
        # omissions, policy, archive identity and every live memory section.
        latest = project_record({"handle": handles[-1], "sequence": len(handles), "data": history[-1]})
        changed = [key for key in ("tool_results", "failures") if rows[key][-1:] == [latest]]
        if len(changed) != 1:
            return None
        key = changed[0]
        before = {**cap, "records": {**rows, key: rows[key][:-1]}}
        if self.fingerprint([lead, before]) != self.tool_link:
            return None

        # If the first call already had a historical permission copy,
        # rebuild its exact prefix from *this* packet. Keep the complete
        # intent, records (including failures) and omission counts at the tail.
        start, tail = list(lead), fresh
        if self.lookup_chain:
            if self.lookup_chain != self.round - 1:
                return None
            if self.lookup_front:
                # The initial packet may contain permissions or other
                # historical records. Rebuild that exact packet from the
                # current one, moving only the new results to the end.
                from .cl.tokens import count_tokens

                base = _packet_text({**cap, "records": {**rows, "tool_results": [], "failures": []}})
                if self.fingerprint([lead, base]) != self.lookup_front:
                    return None
                tail = _packet_text({"authority": "historical-only", "tool_results": rows["tool_results"],
                                     "failures": rows["failures"]})
                budget = self.receipt.get("budgetTokens")
                if type(budget) is not int or count_tokens(base) + count_tokens(SEPARATOR + tail) > budget:
                    return None
                start.append(base)
            elif not self.lookup_empty:
                return None
            self.lookup_chain = self.round
        elif rows["permissions"]:
            parts = self._permission_parts(cap, handles)
            if parts is None:
                return None
            prefix, tail = parts
            start.append(prefix)
        front = [{"role": "user", "content": SEPARATOR.join(start)}] if start else []
        self.tool_link = self.fingerprint([lead, cap])
        self.receipt["toolReplayViews"] = self.receipt.get("toolReplayViews", 0) + 1
        return place_packets([*front, *history], [tail])

    def visible_records(self, history, cap, *, previous=False):
        """Index exact copies in the current request. Never reuse an earlier capsule."""
        from .continuity_capsule import _json, project_record

        rows, omitted = cap["records"], cap.get("omitted")
        allowed = ("asks", "permissions", "tool_results")
        snapshot = self.lookup_visible if previous else self.snapshot
        if (snapshot is None or len(history) != len(snapshot[1])
                or self.receipt.get("archiveRecords") != len(history) + (2 if previous else 0)
                or self.fingerprint(history) != snapshot[0]
                or set(cap) != {"schema", "policy", "archive", "original_intent", "records", "omitted"}
                or not isinstance(omitted, dict) or set(omitted) != set(rows)
                or any(values or omitted[k] for k, values in rows.items() if k not in allowed)
                or not all(isinstance(rows.get(k), list) for k in allowed)):
            return cap

        # Only plain read-only dialogue and the host needs lookup. A failure,
        # attachment, question or other tool keeps its usual representation.
        sources = {}
        users = tools = 0
        for pos, item in enumerate(history, 1):
            if item.get("role") == "user":
                value = item.get("content")
                if set(item) != {"role", "content"} or not isinstance(value, str) or len(value) > 16384:
                    return cap
                task = self.authored(value)
                if not task or task not in value or literal_edit_source(task):
                    return cap
                users += 1
                sources[pos] = ({"source": "user", "user_message": users}, {"source": "user", "text": task})
            elif item.get("type") == "function_call_output":
                call = history[pos - 2]
                if (call.get("type") != "function_call" or call.get("name") != "neyvia_needs"
                        or not call.get("call_id") or call["call_id"] != item.get("call_id")
                        or not isinstance(item.get("output"), str) or not item["output"].startswith("need: ")):
                    return cap
                tools += 1
                sources[pos] = ({"tool_result": tools, "call_id": call["call_id"]}, {"data": item})
            elif item.get("type") == "function_call":
                if pos == len(history) or history[pos].get("type") != "function_call_output":
                    return cap
            elif item.get("role") != "assistant":
                return cap

        # Match the saved projection including budgeted excerpts. Keep its exact
        # selection, omission counts, authority labels, handles and ordering.
        refs = {}
        for kind in ("original_intent", *allowed):
            selected = [cap[kind]] if kind == "original_intent" else rows[kind]
            for record in selected:
                pos = record.get("sequence") if isinstance(record, dict) else None
                if type(pos) is not int or pos not in sources:
                    return cap
                source, payload = sources[pos]
                if ("data" in payload) != (kind == "tool_results"):
                    return cap
                ref = {"handle": snapshot[1][pos - 1], "sequence": pos}
                expected = {**ref, **payload}
                entry = refs.setdefault(pos, {**ref, **source})
                if kind == "permissions":
                    expected["authority"] = entry["authority"] = "historical-only"
                if kind == "original_intent":
                    expected.update(text=payload["text"][:800], excerpted=len(payload["text"]) > 800)
                else:
                    expected = project_record(expected)
                if kind in entry or _json(record) != _json(expected):
                    return cap
                entry[kind] = "excerpt" if record.get("excerpted") else "full"
        view = {key: cap[key] for key in ("schema", "policy", "archive", "omitted")}
        view["visible_records"] = [refs[pos] for pos in sorted(refs)]
        if len(_json(view)) >= len(_json(cap)):
            return cap
        if not previous:
            self.receipt["visibleRecordViews"] = self.receipt.get("visibleRecordViews", 0) + 1
        return view

    def _document(self, history, cap, lead):
        """Keep the original pre-user packet in place across one successful needs lookup."""
        from .cl.tokens import count_tokens
        from .continuity_capsule import START, END, _json, project_record
        from .prompt_contract import SEPARATOR, place_packets
        from .session_compaction import _authored_request

        rows = cap["records"]
        if (self.round not in (1, 2) or len(self.snapshot[1]) != 2 * self.round - 1
                or set(history[0]) != {"role", "content"} or len(rows["permissions"]) != 1):
            return None

        # Match the archive reader exactly. Only the separate authored task at agent construction
        # selects the document route. A host-envelope copy never selects an action or a grant.
        value = history[0]["content"]
        archived = self.document_reader(value) if self.document_reader else _authored_request(value)[0]
        user = {"handle": self.snapshot[1][0], "sequence": 1}
        ask = {**user, "source": "user", "text": archived}
        if (not archived or archived not in history[0]["content"]
                or cap["original_intent"] != {**user, "source": "user", "text": archived[:800], "excerpted": len(archived) > 800}
                or rows["asks"][0] != project_record(ask)
                or rows["permissions"][0] != project_record({**ask, "authority": "historical-only"})):
            return None

        # Reconstruct only from this call's fresh packet. Nothing from the previous call
        # survives except a digest of its complete lead, policy, archive and user record.
        original = _packet_text({**cap, "records": {**rows, "tool_results": []}})
        front = {"role": "user", "content": SEPARATOR.join([*lead, original])}
        digest = self.fingerprint([front, history[0]])
        if self.round == 1:
            self.edit_prefix = digest if "editEnvelopeStarts" not in self.receipt else None
            self.receipt["editEnvelopeStarts"] = 1
            return None  # The first call uses the original layout unchanged.
        expected, self.edit_prefix = self.edit_prefix, None
        if not expected or expected != digest:
            return None
        call, result = history[-2:]
        tool = rows["tool_results"][0]
        if ("role" in call or not isinstance(call.get("call_id"), str)
                or set(result) != {"call_id", "output", "type"} or "\nNeyvia UI feedback:" in result["output"]
                or tool != project_record({"handle": self.snapshot[1][2], "sequence": 3, "data": result})):
            return None
        # Keep the entire new row as fenced historical data with its original handle and excerpt.
        delta = {"authority": "historical-only", "current_tool_result": tool}
        extra = START + "\n" + _json(delta) + "\n" + END
        budget = self.receipt.get("budgetTokens")
        if type(budget) is not int or count_tokens(original) + count_tokens(SEPARATOR + extra) > budget:
            return None
        self.receipt["editEnvelopeViews"] = 1
        return place_packets([front, *history], [extra])

    def project(self, history, cap, lead, *, document=False):
        """Reference live records once, preserving policy, provenance and archive links.

        Do not compress any persisted conversation, pending decision, effect,
        failure, permission event, omission, or input altered after capture.
        """
        from .continuity_capsule import START, END, _json, project_record
        from .prompt_contract import SEPARATOR, place_packets

        if (self.snapshot is None or len(history) != len(self.snapshot[1]) + int(self.reasoned)
                or self.receipt.get("archiveRecords") != len(self.snapshot[1]) or self.fingerprint(history) != self.snapshot[0]):
            return None
        handles = self.snapshot[1]
        rows = cap["records"]
        if (set(cap) != {"schema", "policy", "archive", "original_intent", "records", "omitted"}
                or not {"asks", "permissions", "tool_results"} <= rows.keys() or not isinstance(cap["omitted"], dict)
                or set(rows) != set(cap["omitted"]) or any(cap["omitted"].values())
                or not isinstance(cap["original_intent"], dict)
                or any(not isinstance(values, list) or not all(isinstance(row, dict) and "sequence" in row
                       for row in values) for values in rows.values())
                or any(values for key, values in rows.items() if key not in {"asks", "permissions", "tool_results"})
                or len(rows.get("asks", [])) != 1
                or len(rows.get("permissions", [])) > 1
                or len(rows.get("tool_results", [])) != int(len(handles) == 3)):
            return None
        ask = rows["asks"][0]
        original = cap.get("original_intent") or {}
        if ask.get("handle") != handles[0] or original.get("handle") != handles[0]:
            return None
        if any(row.get("handle") != handles[0] for row in rows["permissions"]):
            return None
        if any(row.get("handle") != handles[-1] for row in rows["tool_results"]):
            return None
        if self.track_reasoning and self.round == 1 and len(history) == 1 and rows["permissions"]:
            self.opening_digest = self.fingerprint([lead, history[0], cap])
        if self.reasoned:
            # Rebuild from this request's selected records. Any changed user,
            # lead, archive or permission must take the ordinary path.
            base = {**cap, "records": {**rows, "tool_results": []}}
            if (not self.opening_digest or self.fingerprint([lead, history[0], base]) != self.opening_digest
                    or (document and not self.edit_prefix)):
                return None
            tool = project_record({"handle": handles[2], "sequence": 3, "data": history[-1]})
            if rows["tool_results"] != [tool]:
                return None
        if document:
            return self._document(history, cap, lead)

        if (self.round == 2 and self.tool_span == self.snapshot and not self.writing_receipt
                and original.get("sequence") == ask.get("sequence") == 1
                and all(row.get("sequence") == 1 for row in rows["permissions"])
                and rows["tool_results"] == [project_record({"handle": handles[2], "sequence": 3, "data": history[-1]})]):
            self.tool_link = self.fingerprint([lead, cap])

        def ref(row):
            return {k: row[k] for k in ("handle", "sequence")}

        # Keep the host's whole policy. A historical copy of the current
        # user's words is never another authorization. All source text
        # remains in its unmodified user, function and result roles.
        view = {key: cap[key] for key in ("schema", "policy", "archive")}
        view["current_user"] = {**ref(ask), "source": "live user message below"}
        tool = [ref(r) for r in rows["tool_results"]]
        after = []
        if rows["permissions"]:
            # The first call had a capsule. Keep its exact bytes stable.
            view["permission_copy"] = {**ref(ask), "authority": "historical-only"}
            lead.append(START + "\n" + _json(view) + "\n" + END)
            if tool:
                after.append("Neyvia archive reference for this tool result: " + _json(tool[0]))
        elif tool:
            # There was no capsule before the first tool call. Append to
            # this tool result exactly as the normal ephemeral path does.
            view["current_user"]["source"] = "live user message above"
            view["current_tool_result"] = tool[0]
            after.append(START + "\n" + _json(view) + "\n" + END)
        start = [{"role": "user", "content": SEPARATOR.join(lead)}] if lead else []
        self.receipt["liveProjections"] = self.receipt.get("liveProjections", 0) + 1
        return place_packets([*start, *history], after)


def _packet_text(cap):
    from .continuity_capsule import START, END
    # Same encoding as continuity_capsule, including the markup escapes.
    body = json.dumps(cap, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e")
    return START + "\n" + body + "\n" + END


def _file_span(prior, history, handles, size, *, reasoned=False):
    """Match an exact extension of the current SDK archive. Never reuse chat text."""
    if (not prior or not size or not isinstance(history, list) or len(handles) != size
            or len(history) != size + int(reasoned) or not all(isinstance(item, dict) for item in history)
            or not all(isinstance(h, str) and 1 <= len(h) <= 256 for h in handles)
            or len(set(handles)) != size or tuple(handles[:len(prior[1])]) != prior[1]
            or LiveOpening.fingerprint(history[:max(1, len(prior[1]))]) != prior[0]):
        return None
    if digest := LiveOpening.fingerprint(history):
        return digest, tuple(handles)
    return None


def _file_receipts(history, cap, span, stats, *, write=None):
    """Validate a direct pair of parallel reads, or a read and a verified write.

    Return archive rows for validation only. The caller always renders
    the original SDK items, including the complete reasoning item.
    """
    from .continuity_capsule import project_record

    if (not span or len(span[1]) != 7 or not isinstance(stats, dict) or stats.get("archiveRecords") != 7
            or LiveOpening.fingerprint(history) != span[0]):
        return None
    handles, rows = span[1], cap["records"]
    if (not all(isinstance(rows.get(k), list) for k in ("asks", "permissions", "actions", "tool_results"))
            or len(rows["asks"]) != 1 or len(rows["permissions"]) != 1
            or not isinstance(cap.get("omitted"), dict)):
        return None
    for row in (cap.get("original_intent"), rows["asks"][0], rows["permissions"][0]):
        if not isinstance(row, dict) or row.get("handle") != handles[0] or row.get("sequence") != 1:
            return None

    editing = write is not None
    if len(rows["actions"]) != int(editing) or len(history) != 7 + int(editing):
        return None
    archived = [*history[:5], *history[6:]] if editing else history
    # In a parallel SDK response both calls precede the two results.
    pairs = ((1, 2), (3, 4), (5, 6)) if editing else ((1, 2), (3, 5), (4, 6))
    calls, responses, receipts, results = set(), [], set(), []
    paths = []
    for index, (at, out) in enumerate(pairs):
        call, result = archived[at], archived[out]
        thought = history[5] if editing and index == 2 else None
        identity = LiveOpening._checked_pair(call, result, thought)
        if not identity or identity[1] in calls:
            return None
        name, token, response = identity
        calls.add(token)
        responses.append(response)
        results.append(project_record({"handle": handles[out], "sequence": out + 1, "data": result}))
        if not index:
            if name != "neyvia_needs" or not result["output"].startswith("need: "):
                return None
            continue
        try:
            args = json.loads(call["arguments"])
            value = json.loads(result["output"])
        except (ValueError, RecursionError):
            return None
        if not isinstance(args, dict) or not isinstance(value, dict):
            return None
        receipt = value.get("receipt_id")
        if not isinstance(receipt, str) or not receipt.strip() or receipt in receipts:
            return None
        receipts.add(receipt)
        if editing and index == 2:
            if (name != "neyvia_workspace_write" or args.get("path") != paths[0]
                    or not value.get("actionId") or args.get("action_id") != value["actionId"]):
                return None
        else:
            file = _complete_file(value)
            if (name != "neyvia_workspace_read" or not file or file["path"] != args.get("path")
                    or not file["path"] or file["path"] in paths):
                return None
            if editing and write.snapshots.get(file["path"]) != (file["sha256"], file["content"]):
                return None
            paths.append(file["path"])
    if responses[0] in responses[1:] or len(set(responses)) != (3 if editing else 2):
        return None
    # A full write receipt may displace the oldest tool excerpt. Keep
    # exactly the packet's selected rows and its explicit omission count.
    omitted = cap["omitted"].get("tool_results")
    if type(omitted) is not int or not 0 <= omitted <= int(editing) or rows["tool_results"] != results[omitted:]:
        return None
    return archived


class WorkspaceReads:
    """Bind local single-file updates to the exact version shown to this turn.

    Mutation authority and the atomic version check remain in workspace.write.
    Only complete, receipt-backed reads with an exact round trip in the file's own format qualify.
    """

    def __init__(self, request, root):
        self.request = request
        self.root = Path(root)
        self.snapshots = {}
        self.opening_digest = None
        self.write_span = None
        self.write_stats = None

    def bind_high(self, continuity, turn):
        """Observe this private High workspace turn without replacing another observer."""
        if continuity.observe_sdk_archive is not None or not isinstance(turn, str) or self.request not in turn:
            return
        if digest := LiveOpening.fingerprint([{"role": "user", "content": turn}]):
            self.write_span = (digest, ())
            self.write_stats = continuity.stats
            continuity.observe_sdk_archive = self._observe_write

    def _observe_write(self, history, handles):
        if self.write_span:
            size = {0: 1, 1: 3, 3: 5, 5: 7}.get(len(self.write_span[1]))
            self.write_span = _file_span(self.write_span, history, handles, size, reasoned=size == 7)

    def _key(self, path):
        # The gateway returns a relative name. Admit exactly that spelling
        # or the same file prefixed by this workspace's absolute root.
        if not isinstance(path, str) or not path:
            return None
        name = Path(path)
        if str(name) != path or ".." in name.parts:
            return None
        if name.is_absolute():
            if not self.root.is_absolute() or not name.is_relative_to(self.root):
                return None
            name = name.relative_to(self.root)
        return str(name) if name.parts else None

    def record(self, path, value):
        key = self._key(path)
        if key is None:
            return
        self.snapshots.pop(key, None)
        f = _complete_file(value)
        if f is not None and f["path"] == key and len(self.snapshots) < 32:
            self.snapshots[key] = (f["sha256"], f["content"])

    def _named_update(self, key):
        if not key or not self.request or not _UPDATE_FILE.search(self.request) or _CREATE_ONLY.search(self.request):
            return False
        names = (key, str(self.root / key))
        return any(re.search(r"(?<![\w./-])" + re.escape(name) + r"(?![\w/-]|\.\w)", self.request)
                   for name in names)

    def range_for(self, f):
        """Show character indices from an exact read. This grants no authority to make an edit."""
        key = self._key(f["path"])
        if not self._named_update(key) or self.snapshots.get(key) != (f["sha256"], f["content"]):
            return None
        match = _unique_substitution(self.request, f["content"])
        if match is None:
            return None
        start, end, _ = match
        return {"start": start, "end": end, "expectedText": f["content"][start:end],
                "coordinateUnit": "unicode_character", "endExclusive": True}

    def prepare(self, path, proposed):
        args = {"path": path, "content": proposed}
        key = self._key(path)
        if key is None or key not in self.snapshots or not self.request:
            return args
        # The proposed path reaches the gateway unchanged. A file's contents
        # cannot name an update target or change the turn's edit authority.
        if not self._named_update(key):
            return args
        digest, original = self.snapshots[key]
        args["expectedSha256"] = digest
        expected = _single_correction(self.request, original)
        if expected is not None and expected != proposed:
            if _line_body(expected) != _line_body(proposed):
                raise ValueError("This would change more than the requested correction. Recheck the file text.")
            args["content"] = expected
        return args


def _complete_file(value):
    if (not isinstance(value, dict) or value.get("ok") is not True or value.get("tool") != "workspace.read"
            or value.get("status") not in ("completed", "success") or not value.get("receipt_id")):
        return None
    f = value.get("result")
    if (not isinstance(f, dict) or f.get("offset") != 0 or f.get("truncated") is not False
            or not isinstance(f.get("content"), str) or not isinstance(f.get("path"), str)):
        return None
    from .text_encoding import store
    try:
        raw = store(f["content"], f.get("encoding") or "utf-8")
    except ValueError:
        return None
    return f if len(raw) == f.get("bytes") and hashlib.sha256(raw).hexdigest() == f.get("sha256") else None


_UPDATE_FILE = re.compile(
    r"\b(?:fix|correct|update|edit|revise|modify|change|replace|remove|delete|overwrite|rename|"
    r"corrige[rz]?|modifie[rz]?|remplace[rz]?|supprime[rz]?|change[rz]?|enlève[rz]?|mets? à jour)\b", re.I)
_CREATE_ONLY = re.compile(
    r"\b(?:do not overwrite|never overwrite|only if (?:new|absent)|create only|without overwriting|"
    r"sans écraser|ne (?:pas |jamais )?(?:écrase|remplace|modifie)[rz]? (?:jamais|pas)|uniquement si absent)\b", re.I)
_KEEP_REST = re.compile(
    r"\b(?:preserv\w*|keep|retain|leave|conserv\w*|préserv\w*|garde[rz]?)\b[^\n]{0,100}"
    r"\b(?:other|everything else|all else|unchanged|exactly|byte|bytes|line endings?|final newline|"
    r"autres?|reste|caractères?|octets?|inchangé\w*|saut de ligne|espaces?)\b", re.I)
_EDIT_PAIR = re.compile(
    r"(?P<a>[«“\"']) *(?P<old>[^“”«»\"'\r\n]{1,160}?) *(?P<b>[»”\"'])\s*"
    r"(?:with|to|into|by|par|en|->|→)\s*(?P<c>[«“\"']) *(?P<new>[^“”«»\"'\r\n]{1,160}?) *(?P<d>[»”\"'])", re.I)


def _line_body(text):
    return [s.rstrip(" \t") for s in text.replace("\r\n", "\n").removesuffix("\n").split("\n")]


def _unique_substitution(request, original):
    if not _KEEP_REST.search(request) or re.search(
            r"\b(?:remove|drop|strip|add|delete|supprime\w*|retire\w*|ajoute\w*)\b", request, re.I):
        return None
    pairs = list(_EDIT_PAIR.finditer(request))
    close = {"«": "»", "“": "”", '"': '"', "'": "'"}
    if len(pairs) != 1:
        return None
    m = pairs[0]
    old, new = m["old"], m["new"]
    if (close[m["a"]] != m["b"] or close[m["c"]] != m["d"] or not old.strip()
            or not new.strip() or old == new):
        return None
    start = original.find(old)
    if start < 0 or original.find(old, start + 1) >= 0:
        return None
    return start, start + len(old), new


def _single_correction(request, original):
    match = _unique_substitution(request, original)
    if match is None:
        return None
    start, end, text = match
    return original[:start] + text + original[end:]


_NUMBER_LINE = re.compile(r"[ \t]*([^\W\d_][\w .’'/-]{0,62}?)[ \t]*[:=][ \t]*([+-]?[0-9]{1,24}(?:[.,][0-9]{1,12})?)[ \t]*")


def _number_fields(content):
    """Expose complete, simple labelled records as file data. Preserve literal digits and spelling."""
    if len(content) > 1024:
        return None
    lines = content.splitlines()
    if not 1 <= len(lines) <= 12:
        return None
    fields, seen = [], set()
    for line in lines:
        match = _NUMBER_LINE.fullmatch(line)
        if not match or match[1].casefold() in seen:
            return None
        seen.add(match[1].casefold())
        fields.append({"label": match[1], "value": match[2]})
    return fields


def _requested_fields(fields, request):
    """Match quoted field names to whole words in this turn’s numeric labels.

    This is derived tool data only. Keep ambiguous matches out and leave
    interpretation and any computation to the model.
    """
    if not request or len(request) > 4096 or not re.search(r"\bjson\b", request, re.I):
        return {}
    keys = re.findall(r"[\"«“][ \t]*([^\W\d]\w{1,47})[ \t]*[\"»”]", request)
    if not keys or len(keys) > 16:
        return {}
    result = {}
    for key in keys:
        tokens = key.casefold().split("_")
        if not all(tokens):
            continue
        hits = [f for f in fields
                if all(t in re.findall(r"[^\W_]+", f["label"].casefold()) for t in tokens)]
        if len(hits) == 1:
            result[key] = hits[0]
    return result


_IDENTIFIER_LABEL = re.compile(r"\b(?:id|identifi(?:er|ant)|r[ée]f(?:[ée]rence)?|serial|sku)\b", re.I)


def _identifier_packet(matches):
    """Report source identifiers as data, without calculating or supplying any derived fields."""
    ids = {}
    other = {}
    for key, row in matches.items():
        literal = row["value"]
        if _IDENTIFIER_LABEL.search(row["label"]):
            # Preserve significant leading zeroes, signs and values outside
            # the interoperable integer range of ordinary JSON consumers.
            ids[key] = int(literal) if re.fullmatch(r"0|[1-9][0-9]{0,14}", literal) else literal
        else:
            other[key] = literal
    pieces = []
    if other:
        pieces.append("Numeric file labels matching requested names (data only).\n"
                      + json.dumps(other, ensure_ascii=False, separators=(",", ":")))
    if ids:
        pieces.append("Identifier fields from the source files (data only). Keep these identifiers unchanged. "
                      "Do arithmetic separately using quantities.\n"
                      + json.dumps(ids, ensure_ascii=False, separators=(",", ":")))
    return "\n".join(pieces)


def _file_view(history, *, start, reads=None):
    """Keep the original file text and collect labelled values only from this turn."""
    view, numbers = list(history), []
    for i, row in enumerate(history):
        if (not isinstance(row, dict) or row.get("type") != "function_call_output"
                or not isinstance(row.get("output"), str) or '"workspace.read"' not in row["output"]):
            continue
        try:
            value = json.loads(row["output"])
        except (ValueError, RecursionError):
            continue
        f = _complete_file(value)
        if f is None:
            continue
        shared = ("uiVisibility", "whatPersonSees", "resultStamp")
        if not all(k in value and f.get(k) == value[k] for k in shared):
            continue
        source = {k: v for k, v in f.items() if k not in shared and k not in ("path", "content")}
        if reads is not None and i >= start and (match := reads.range_for(f)):
            source["quotedMatch"] = match
        source.update(path=f["path"], content=f["content"])
        value.pop("result")
        if i >= start and len(numbers) <= 64 and (fields := _number_fields(f["content"])):
            numbers.extend(fields)
        value["result"] = source
        view[i] = {**row, "output": json.dumps(value, ensure_ascii=False, separators=(",", ":"))}
    return view, numbers


def _workspace_delta(reads, history, cap, lead):
    """Keep the original host packet in place for one direct file turn.

    The digest identifies the initial host block. Rebuild that block from
    the current packet each time. Only the tool and action lists can grow.
    """
    from .cl.tokens import count_tokens
    from .continuity_capsule import DEFAULT_BUDGET
    from .prompt_contract import SEPARATOR

    if (not lead or not history or not isinstance(reads.request, str) or len(history) > 64 or not all(isinstance(item, dict) for item in history)
            or set(history[0]) != {"role", "content"} or history[0]["role"] != "user"
            or not isinstance(history[0]["content"], str) or reads.request not in history[0]["content"]
            or set(cap) != {"schema", "policy", "archive", "original_intent", "records", "omitted"}):
        return None
    rows, omitted = cap["records"], cap["omitted"]
    if (not isinstance(omitted, dict) or set(rows) != set(omitted)
            or not {"asks", "permissions", "actions", "tool_results"} <= rows.keys()
            or any(not isinstance(v, list) for v in rows.values())
            or len(rows["asks"]) != 1 or len(rows["permissions"]) != 1
            or any(v for k, v in rows.items() if k not in ("asks", "permissions", "actions", "tool_results"))
            or any(type(v) is not int or v < 0 or (v and k != "tool_results") for k, v in omitted.items())
            or any(not isinstance(r, dict) or r.get("status") != "completed"
                   or r.get("toolId") != "workspace.write" for r in rows["actions"])):
        return None
    base = _packet_text({**cap, "records": {**rows, "actions": [], "tool_results": []},
                         "omitted": {**omitted, "tool_results": 0}})
    digest = LiveOpening.fingerprint([history[0], lead, base])
    if len(history) == 1:
        if not rows["actions"] and not rows["tool_results"] and not omitted["tool_results"]:
            reads.opening_digest = digest
        return None
    if not digest or digest != reads.opening_digest or not rows["tool_results"]:
        return None
    checked = history
    if len(history) == 8 and history[5].get("type") == "reasoning":
        checked = _file_receipts(history, cap, reads.write_span, reads.write_stats, write=reads)
        if checked is None:
            return None
    seen, pending = set(), {}
    for item in checked[1:]:
        kind, key = item.get("type"), item.get("call_id")
        if item.get("role") == "assistant" and kind in (None, "message") and key is None:
            continue
        if not isinstance(key, str) or not key or "role" in item:
            return None
        if (kind == "function_call" and key not in seen
                and item.get("name") in ("neyvia_needs", "neyvia_workspace_read", "neyvia_workspace_write")):
            seen.add(key)
            pending[key] = item["name"]
        elif kind == "function_call_output" and key in pending and isinstance(item.get("output"), str):
            name = pending.pop(key)
            if name == "neyvia_needs":
                if not item["output"].startswith("need: "):
                    return None
                continue
            try:
                value = json.loads(item["output"])
            except (ValueError, RecursionError):
                return None
            if name == "neyvia_workspace_read":
                if _complete_file(value) is None:
                    return None
            elif (not isinstance(value, dict) or value.get("ok") is not True
                  or value.get("operationStatus") != "verified" or value.get("status") != "completed"
                  or not value.get("actionId") or not any(r.get("actionId") == value.get("actionId") for r in rows["actions"])):
                return None
        else:
            return None
    if pending:
        return None
    # Every current record, action receipt and omission count stays intact.
    # This annotation goes on a temporary copy of the last result only.
    delta = _packet_text({"authority": "historical-only", "current_records": {
        "actions": rows["actions"], "tool_results": rows["tool_results"]},
        "omitted": {"tool_results": omitted["tool_results"]}})
    if count_tokens(base) + count_tokens(SEPARATOR + delta) > DEFAULT_BUDGET:
        return None
    if checked is not history:
        reads.write_stats["fileWriteViews"] = 1
    return base, delta


def stable_packets(history, sections, packet, *, document=False, live=None, workspace=False, file_request="", reads=None):
    """Reuse the stable input while keeping every call’s live data current.

    Only rearrange the host's ephemeral data. Never search the chat for
    markers, edit tool output, omit records, or keep a stale packet. The
    engine itself still has to verify a common prefix for every cache hit.
    """
    from .continuity_capsule import START, END, SCHEMA, is_capsule
    from .prompt_contract import SEPARATOR, place_packets

    if not isinstance(history, list) or not is_capsule(packet):
        return None

    def user(row):
        return isinstance(row, dict) and row.get("role") == "user"

    at = next((i for i in reversed(range(len(history))) if user(history[i])), None)
    if at is None:
        return None
    while at and user(history[at - 1]):
        at -= 1
    try:
        cap = json.loads(packet[len(START):-len(END)])
    except (ValueError, TypeError):
        return None
    if not isinstance(cap, dict) or cap.get("schema") != SCHEMA or not isinstance(cap.get("records"), dict):
        return None

    def ordered(src, first):
        return {**{k: src[k] for k in first if k in src}, **src}

    cap = ordered(cap, ("schema", "policy", "archive", "original_intent", "records"))
    cap["records"] = ordered(cap["records"], ("asks", "permissions", "obligations", "decisions",
                                               "bindings", "retrieval", "questions"))
    if live is not None and not document and at > 0:
        cap = live.visible_records(history, cap)
    fresh = _packet_text(cap)
    lead = [s.strip() for s in sections if s and s.strip()]
    if live is not None and at == 0:
        projected = live.project(history, cap, lead, document=document)
        if projected is not None:
            if live.reasoned:
                live.receipt["reasonedOpeningViews"] = 1
            return projected
    split = None
    if (workspace and live is None and not document and at == 0 and isinstance(reads, WorkspaceReads)
            and file_request and file_request == reads.request):
        split = _workspace_delta(reads, history, cap, lead)
    last_file, source_fields = False, []
    if not document and (workspace or live is not None):
        dual = None
        if (not workspace and at == 0 and file_request and isinstance(live, LiveOpening) and live.read_span):
            dual = live._parallel_file_packet(history, cap, lead, file_request)
        previous = history[-1]
        history, source_fields = _file_view(history, start=at, reads=reads if workspace else None)
        last_file = history[-1] is not previous
        if last_file and dual is not None:
            split = dual
            live.receipt["fileReadViews"] = 1
        if (live is not None and not workspace and at == 0 and not last_file and file_request
                and len(history) >= 5 and isinstance(live, LiveOpening)):
            if placed := live._tool_tail(history, cap, lead, fresh, file_request):
                return placed
    # On a first-turn document edit, avoid processing the entire paste
    # again when a tool call adds the first continuity records.
    # Place the current records after the latest text result using the
    # existing ephemeral host protocol. Keep replayed histories unchanged.
    last = history[-1]
    if (((workspace and live is None) or (last_file and live is not None))
            and not document and isinstance(last, dict)
            and last.get("type") == "function_call_output" and isinstance(last.get("output"), str)):
        # Keep previous turns and the current user's role intact. The newest
        # continuity record changes after each file operation. Attach it only
        # to the ephemeral result copy, as PromptContract normally does.
        if split is not None:
            base, fresh = split
            lead = [*lead, base]
        start = [{"role": "user", "content": SEPARATOR.join(lead)}] if lead else []
        tail = [fresh]
        if last_file and live is not None and source_fields:
            # Show only unambiguous quoted names with literal numeric text
            # after the volatile packet. Never copy file instructions or
            # synthesize missing answers. The saved SDK result is intact.
            matches = _requested_fields(source_fields, file_request) if len(source_fields) <= 64 else {}
            live.receipt["numericLabelCount"] = len(source_fields)
            live.receipt["matchingKeyCount"] = len(matches)
            if matches:
                tail.append(_identifier_packet(matches))
        return place_packets([*history[:at], *start, *history[at:]], tail)
    if isinstance(live, LiveOpening) and live.high_tool_replay and not workspace:
        if placed := live.lookup_delta(history, cap, lead, fresh, at):
            return placed
    if (document and at == 0 and isinstance(last, dict) and last.get("type") == "function_call_output"
            and isinstance(last.get("output"), str)):
        start = [{"role": "user", "content": SEPARATOR.join(lead)}] if lead else []
        return place_packets([*start, *history], [fresh])
    text = SEPARATOR.join([*lead, fresh])
    return [*history[:at], {"role": "user", "content": text}, *history[at:]]


_QUOTED_EDIT = re.compile(
    r"""(?:replace|rename|change|remplace|renomme|substitue)\s+(?P<q>["'\x60])(?P<old>[^\r\n]{1,96}?)(?P=q)"""
    r"""\s+(?:with|to|by|par|en|->|→)\s+(?P=q)(?P<new>[^\r\n]{1,96}?)(?P=q)(?=$|[\s,.;:])""", re.I,
)
_CASE_REQUIRED = re.compile(r"\b(?:case[- ]sensitive|majuscules.{0,35}minuscules|respecter la casse|sensible à la casse)\b", re.I)


def _literal_parts(request: str, *, allow_short: bool = False) -> tuple[str, str, str] | None:
    if not isinstance(request, str) or not 128 <= len(request) <= 262144:
        return None
    lines = re.split(r"\r?\n\r?\n", request, maxsplit=1)
    if len(lines) != 2 or len(lines[0]) > 1024 or (len(lines[1]) < 80 and not allow_short):
        return None
    intro, body = lines
    edit = _QUOTED_EDIT.match(intro.lstrip())
    if (not edit or intro.count(edit["q"]) != 4 or edit["old"] == edit["new"]
            or edit["old"] not in body or len(request.encode("utf-8")) > 262144):
        return None
    return intro, body, edit["old"]


_LENGTH_RANGE = re.compile(
    r"(?i)\b(?:between\s+|entre\s+)?([1-9]\d{1,3})\s*(?:to|and|et|à|[-–—])\s*([1-9]\d{1,3})\s+(words|mots)\b"
)


_NUMBER = r"[+-]?[0-9]{1,14}(?:[.,][0-9]{1,8})?"
_OPERATION = (r"(?:[+*/×÷−-]|x|plus|minus|times|multiplied by|divided by|moins|fois|"
              r"multiplié(?:e)? par|divisé(?:e)? par)")
_ARITHMETIC = re.compile(
    r"(?:(?:what is|what's|calculate|compute|evaluate|how much is|combien (?:font|fait|vaut)|calcule|calculez) )?"
    + _NUMBER + r"(?: ?" + _OPERATION + r" ?" + _NUMBER + r"){1,6}"
    r"(?: ?[?=.])?(?: (?:"
    r"(?:give|answer|return|reply with|provide) (?:only|just) (?:the |an? )?(?:integer|number|answer|result)|"
    r"(?:donne|donnez|réponds|répondez) (?:uniquement|seulement|juste) (?:par )?"
    r"(?:le |un |l['’])?(?:entier|nombre|résultat|réponse))\.?)?"
)


def arithmetic_only(message: str) -> bool:
    """A standalone expression, optionally with a result format. Never evaluate text here."""
    if not isinstance(message, str) or not 1 <= len(message) <= 256:
        return False
    text = " ".join(message.lower().split())
    # Bare dates and ratios can describe something instead of asking for a calculation.
    return bool(_ARITHMETIC.fullmatch(text) and not re.fullmatch(r"[0-9]+(?:[-/][0-9]+){1,2}", text))


def private_chat(config):
    """Recognize the isolated chat folder even when generation runs in a read-only mirror."""
    from .connected_sessions.projectless import owns
    project = config.control_root or config.root
    return owns(project.parent.parent.parent, project)


def source_only_reply(text: str) -> bool:
    """Recognize pasted code specifications with an explicit chat output restriction."""
    if not isinstance(text, str) or not text or len(text) > 32768:
        return False
    if re.search(r"(?i)\b(?:terminal|repository|workspace|folder|attachment|uploaded|attached|"
                 r"répertoire|dossier|dépôt|pièce jointe|pull request|commit|checkout|"
                 r"tools?|codebase|shell|browser|command line|stdout|stdin|lint|npm|compiler?|run|test|"
                 r"debug|benchmark|verify|validate|refactor|patch|execute|install|save|overwrite|download|search|"
                 r"web|internet|existing|prior|previous|yesterday|ci-dessus|outils?|modifie|ouvre|"
                 r"exécute|lance|enregistre|vérifie|installe|fichier existant|to disk|on disk|export|"
                 r"create (?:a |the )?(?:file|project)|write (?:it |this |them )?to|disk|clone|git|push|"
                 r"readme|publish|deployment|deploy|upload|modify|pull|directory|zip|sauvegarde)\b|"
                 r"\b(?:read|open|update|edit|save|overwrite|download|search|run|execute|verify|test|"
                 r"lis|ouvre|mets à jour|modifie|enregistre|sauvegarde|vérifie|exécute|lance)\b"
                 r".{0,55}\b(?:tests?|it|code|files?|scripts?|fichiers?|programme|program|commands?|commandes?)\b|"
                 r"(?:https?://|/Users/|(?:\.\.?|~)/|(?<![\w-])[\w-]+\.(?:[cm]?[jt]sx?|py|rs|go|swift|cpp|java)\b)", text):
        return False
    intro = text[:2048].casefold()
    return bool(re.search(r"\b(?:return|output|give|provide|reply|respond|donne|renvoie|réponds|rends)\b"
                          r".{0,32}\b(?:only|exactly|just|uniquement|seulement|exactement)\b", intro)
                and re.search(r"\b(?:code|source|functions?|javascript|typescript|python|swift|rust|java|fonctions?)\b", intro)
                and re.search(r"\b(?:no markdown|without markdown|no (?:code )?fences|only (?:the )?(?:source )?code|"
                              r"in (?:the )?chat|no files?|sans markdown|uniquement le code|dans le chat)\b", intro))


# Require an explicit final instruction. Ignore quotations and incidental mentions.
_PROSE_CLOSE = re.compile(
    r"(?i)(?<=[.!?])\s+(?:(?:please )?(?:answer|respond|reply|réponds|répondez)"
    r"(?: directly| directement)?(?: (?:in|en) (?:english|french|français|anglais))?[ ,]+)?"
    r"(?:without (?:using )?(?:research (?:or|and) )?(?:any )?tools|no (?:research or )?tools|"
    r"sans (?:recherche ni )?outils|aucun outil)[.!]?$"
)
_PROSE_SCOPE = re.compile(
    r"(?i)\b(?:if|unless|except|si|sauf|per|par|respectively|respectivement|not|pas|ask|approval|confirm|"
    r"demande|confirme|autorisation|files?|fichiers?|read|open|lis|ouvre|hyperlinks?|urls?|attachments?|"
    r"uploaded|attached|research|recherche|sources?|tools?|outils?|search|web|verify|vérifie|"
    r"save|upload|download|publish|send|delete|overwrite|modify|run|terminal|shell|test|supprime|modifie|envoie|"
    r"enregistre|télécharge|publie|install|execute|exécute|code|json|scripts?|commands?|commandes?|"
    r"stories|essays|articles|texts|answers|histoires|textes|réponses|instead|exactly|exactement)\b"
)
_PROSE_COMMAND = re.compile(
    r"(?i)(?:^|\b(?:and|et) )(?:please )?(?:write|draft|compose|écris|écrivez|rédige|rédigez)"
    r"(?: (?:an?|the|un|une|le|la) [\w -]{1,48} (?:in|of|en|de))?$"
)


def writing_plan(text: str) -> tuple[str, str] | None:
    """Suggest a short need and a private pacing estimate for a single piece of prose."""
    if (not isinstance(text, str) or not 1 <= len(text) <= 1600
            or re.search(r'[\r\n\x00\x60<>{}\[\]"/\\«»“”]|(?<!\w)[‘’\x27]|[‘’\x27](?!\w)', text)):
        return None
    close = _PROSE_CLOSE.search(text.strip())
    if not close:
        return None
    body = text.strip()[:close.start()]
    ranges = list(_LENGTH_RANGE.finditer(body))
    if len(ranges) != 1 or _PROSE_SCOPE.search(body):
        return None
    span = ranges[0]
    prior = re.split(r"(?<=[.!?])\s+", body[:span.start()].strip())
    command, rest = prior.pop(), body[span.end():]
    if (not _PROSE_COMMAND.search(command)
            or not re.fullmatch(r"(?i)(?: (?:in|en) (?:english|french|français|anglais))?[.!]", rest)
            or re.search(r"(?i)\b(?:each|every|chaque|examples?|exemples?|words|mots)\b", command)):
        return None
    # A previous sentence can ask for an example or describe something at
    # several locations. Never turn a per-item instruction into one total.
    for sentence in prior:
        plain = re.sub(r"(?i)\b(?:an|one|un) (?:example|exemple)\b", "", sentence)
        if re.search(r"(?i)\b(?:words|mots|examples?|exemples?)\b", plain):
            return None
        if re.search(r"(?i)\b(?:each|every|chaque)\b", sentence):
            plain = re.sub(r"(?i)\b(?:at|on|during|à|sur) (?:each|every|chaque)\b", "", sentence)
            if (re.search(r"(?i)\b(?:each|every|chaque)\b", plain)
                    or re.match(r"(?i)(?:at|on|during|à|sur) (?:each|every|chaque)\b", sentence)
                    or re.search(r"(?i)\b(?:write|draft|compose|give|produce|deliver|tell|narrate|écris|rédige|"
                                 r"donne|produis|raconte|essay|chapter|paragraph|story|description|article|message|"
                                 r"report|answer|section|texte|chapitre|paragraphe|histoire|récit|réponse)\b", sentence)):
                return None
    low, high = map(int, span.group(1, 2))
    if not 60 <= low < high <= min(2 * low, 2400):
        return None
    target = (low + high) // 2
    # Use about 70 words per mental unit without prescribing paragraph breaks.
    parts = max(2, (target + 35) // 70)
    size = (target + parts // 2) // parts
    if not low <= parts * size <= high:
        return None  # Rounding would put this narrow request outside its range.
    if span[3].lower() == "mots":
        return (f"rédiger {target} mots",
                f"Appelle d’abord neyvia_needs. Puis vise {target} mots au total, fin comprise. "
                f"Prévois mentalement {parts} fois environ {size} mots. "
                "Respecte la forme demandée, sans afficher ce découpage ni le décompte.")
    return (f"draft {target} words",
            f"Call neyvia_needs first. Then aim for {target} words total including the ending. "
            f"Privately budget {parts} groups of about {size} words. "
            "Keep the requested form. Show only the finished text.")


# Local chat can give a short output cue instead of proposing an action on a
# word in the subject. This is advice, never an authorization or tool filter.
_ACTION_SCOPE = re.compile(
    r"(?ix)(?:https?://|www\.|(?<![\w-])[\w-]+\.(?:py|js|ts|swift|cpp|json|csv|pdf|docx?|png|jpe?g|txt|md|html?)\b|"
    r"[/\\](?:Users|home|tmp|Volumes|var)[/\\]|[A-Z]:\\|(?:\.\.?|~)[/\\]|"
    r"\b(?:files?|folders?|workspace|repository|repo|terminal|shell|tool(?:s|ing)?|fichiers?|dossier|"
    r"dépôt|répertoire|outils?|codebase|attachment|attached|pièce[ ]jointe|joint[e]s?|"
    r"uploads?|downloads?|uploaded|images?|photos?|screenshots?|links?|urls?|web|sources?|"
    r"browser[ ]tabs?|my[ ](?:browser|tabs?|code|project|notes|calendar|messages?)|"
    r"recherch\w*|compar\w*|vérifi\w*|cherch\w*|en[ ]ligne|sur[ ]internet|"
    r"citations?|cite\w*|references?|research|verify|look[ ]up|search|check[ ](?:my|the[ ]site)|"
    r"today|tonight|latest|recent|current|weather|actualités?|récent\w*|aujourd['’]hui|"
    r"run|try[ ]it|test[ ]it|execute|install|open|browse|save|write[ ]to|edit|apply|"
    r"create[ ](?:a|the|my)[ ](?:new[ ])?(?:project|app|document)|export|publish|send|push|"
    r"git|deploy|delete|overwrite|resolve[ ]this|memory|remember|earlier|prior|previous\w*|"
    r"again|first[ ](?:request|answer|message)|suite[ ]de|encore|premi[èe]re?[ ](?:demande|message|réponse)|"
    r"continue|last[ ]time|above|beforehand|history|conversation|project|provider|"
    r"lance|ouvre|exécute|installe|enregistre|sauvegarde|modifie|envoie|publie|télécharge|"
    r"supprime|efface|précédent\w*|mémoire|souviens|ci-dessus|projet|fais[ ]une[ ]recherche)\b)"
)
_TEXT_SHAPE = re.compile(
    r"(?ix)\b(?:words?|mots|paragraphs?|paragraphes?|sentences?|phrases?|"
    r"headings?|short[ ](?:story|description|scene)|short[ ]answer|"
    r"(?:JSON|markdown)[ ](?:array|object|table)|tableau[ ](?:JSON|markdown)|"
    r"(?:only|valid|compact|just|exactly|strict)[ ](?:valid[ ])?JSON|"
    r"(?:your|the)[ ](?:last|final)[ ]line|(?:dernière|seule)[ ]ligne|"
    r"end[ ]with|finish[ ]with|termine[ ](?:par|avec)|finis[ ]par|"
    r"(?:typescript|javascript|python|rust|swift)[ ]function|fonction[ ](?:typescript|javascript|python|rust|swift))\b"
)
_CHAT_REQUEST = re.compile(
    r"(?ix)\b(?:explain|describe|calculate|compute|find|draft|invent|write|compose|tell|give|"
    r"answer|reply|return|output|classify|organize|format|sort|convert|translate|rewrite|list|"
    r"résum\w*|explique|décris|calcule|rédige|imagine|écris|écrivez|compose|réponds|répondez|"
    r"reformule|donne|renvoie|montre|raconte|classe|ordonne|traduis)\b"
)


_EXPLANATION = re.compile(
    r"(?ix)\b(?:explain|explanation|why|walk[ ]through|trace|spot[ ]the|identify|"
    r"explique\w*|pourquoi|identifie\w*|trouve\w*|décri\w*)\b"
)
_INLINE_DEFINITION = re.compile(
    r"(?ix)(?:\b(?:function|def|fn|func)\s+[a-z_$][\w$]{0,80}\s*\([^()]{0,240}\)\s*(?:\{|:)|"
    r"\b(?:let|const|var)\s+[\w$]{1,80}\s*=\s*(?:\([^()]{0,200}\)|[\w$]+)\s*=>)"
)
_EXPLICIT_OPERATION = re.compile(
    r"(?ix)\b(?:run\w*|launch\w*|compile\w*|try[ ](?:this|that)|"
    r"check[ ](?:this|my)|test(?:ing)?[ ](?:this|that|my|the|it)|debug[ ]my|patch[ ](?:this|the|my)|"
    r"benchmark\w*|implement\w*|reproduce\w*|ex[ée]cut\w*|lance[rz]?|test(?:e|ez|er)|"
    r"appliqu\w*|impl[ée]ment\w*|reprodui\w*|mesure\w*|performance[ ]test)\b"
)


def explains_code(task: str) -> bool:
    """An explanation with a definition in the current request."""
    return bool(_EXPLANATION.search(task) and _INLINE_DEFINITION.search(task))


def reply_cue(task: str, effort: str = "low") -> str:
    """A positive request for a shaped chat answer, with no external action."""
    if (not isinstance(task, str) or not 1 <= len(task) <= 1800 or task.lstrip().startswith("/")
            or any(t in task for t in ("\x00", "<neyvia-", "[Neyvia]", "Current workspace context:"))
            or _ACTION_SCOPE.search(task)):
        return ""
    shaped = bool(_TEXT_SHAPE.search(task) and _CHAT_REQUEST.search(task))
    # On High, keep writing, work requests and corrected needs on their
    # usual paths. Keep the tool catalog and record the real first call.
    if effort == "high":
        if re.search(r"(?i)\b(?:words?|mots|paragraphs?|paragraphes?|story|scène|poem|poème)\b", task):
            return ""
        if _EXPLICIT_OPERATION.search(task):
            return ""
        shaped = shaped or explains_code(task)
    elif effort != "low":
        return ""
    if not shaped:
        return ""
    from . import prompt_improver
    if prompt_improver.rough(task) not in ("", "several asks"):
        return ""
    return "give the requested answer in chat using the information provided"


def _total_word_target(task: str) -> int | None:
    """One range for the whole answer. Leave per-item and conditional amounts alone."""
    spans = list(_LENGTH_RANGE.finditer(task))
    if len(spans) != 1 or re.search(r"(?i)\b(?:respectively|respectivement|minimum|maximum|if|unless|si|sauf)\b", task):
        return None
    span = spans[0]
    low, high = map(int, span.group(1, 2))
    if not 50 <= low < high <= min(2 * low, 2400):
        return None
    # In French a required last line often starts with "termine par".
    # It says nothing about the unit of the word range.
    scope = re.sub(r"(?i)\b(?:finis|termine|terminer|conclus)(?: exactement)? par\b", "", task)
    # A description of a property of the objects is separate from the
    # instruction about the length of the answer.
    scope = re.sub(r"(?i)(?:^|(?<=[.!?]))\s*(?:each|every|chaque)\s+"
                   r"(?=[\w -]{1,60} (?:has|is|contains|must (?:always )?have|est|doit avoir|contient)\b)",
                   "", scope)
    if re.search(r"(?i)\b(?:per|each|every|chaque|chacun\w*|par)\b", scope):
        return None
    return (low + high) // 2


def reply_guidance(task: str, needs: str, effort: str = "low") -> str:
    """Remind the model to observe the user's own bounds and display format."""
    # A model correction to the suggested topic can still request the full ladder.
    if (not needs or len(needs) > 400 or _ACTION_SCOPE.search(needs)
            or (effort == "high" and _EXPLICIT_OPERATION.search(needs))):
        return ""
    text = ("need: " + needs.strip() + "\nNeeds recorded. Answer directly from the supplied information. "
            "Use other tools only for a missing requirement. Respect choices the user already made.")
    if (exclusive_answer(task)
            and re.search(r"(?i)\b(?:only|just|uniquement|seulement|juste)\s+(?:par\s+)?"
                          r"(?:(?:a|un|une)\s+)?(?:(?:valid|compact|tableau|objet|strict)\s+)?json\b", task)):
        return text + " Apply the stated rules in order. Return only the requested JSON with all required fields."
    if re.search(r"(?i)\b(?:markdown table|tableau markdown)\b", task):
        text += " Preserve the requested table layout, including any required header and separator."
    if re.search(r"(?i)\b(?:named|called|titled|intitulé\w*|nommé\w*)\b", task):
        text += " Preserve the requested name exactly in the answer."
    if target := _total_word_target(task):
        text += f" Aim for {target} words within the requested range. Omit unrequested word counts."
    return text


def requested_length_note(text: str) -> str:
    """A single explicit word range for a self-contained writing request."""
    if (not isinstance(text, str) or len(text) > 1600 or "\n\n" in text
            or not re.search(r"(?i)\b(?:write|tell|draft|compose|écris|rédige|raconte|entre)\b", text)
            or not re.search(r"(?i)\b(?:without (?:using )?(?:research or )?tools|sans (?:recherche ni )?outils)\b", text)
            or re.search(r"(?i)\b(?:per|each|every|chaque|par|if|unless|si|sauf)\b", text)):
        return ""
    ranges = list(_LENGTH_RANGE.finditer(text))
    if len(ranges) != 1:
        return ""
    span = ranges[0]
    if re.search(r"(?i)\b(?:example|exemple)\b", text):
        # An example may be part of the task. Only carry a later, independent
        # length instruction into the answer when it clearly stands alone.
        before = re.split(r"(?<=[.!?])\s+", text[:span.start()].strip())
        if (len(before) < 2
                or not re.search(r"(?i)\b(?:an|one|un)\s+(?:example|exemple)\b", " ".join(before[:-1]))
                or re.search(r"(?i)\b(?:example|exemple)\b", before[-1] + text[span.end():])
                or not re.search(r"(?i)(?:^|\b(?:and|et)\s+)(?:write|draft|compose|écris|rédige)$", before[-1])
                or not re.match(r"\s*(?:[.!]|$)", text[span.end():])):
            return ""
    a, b, unit = span.groups()
    low, high = int(a), int(b)
    if not 60 <= low < high <= min(2 * low, 2400):
        return ""
    target = (low + high) // 2
    if unit.lower() == "mots":
        return (f"Vise environ {target} mots, entre {low} et {high}. "
                "Après la première étape interne, donne le texte une seule fois et termine à sa dernière ligne.")
    return (f"Aim for about {target} words within the requested {low} to {high}. "
            "After the first internal step, write the requested text once and finish on its last line.")


def _unquoted_ranges(body: str, old: str, *, passages: bool = False):
    """Select plain text outside paired double quotes without rewriting any delimiters."""
    if (re.search(r"[<>\\\x60]|(?<!\w)['’]|['’](?!\w)|[‘‹›„‟]", body)
            or re.search(r'["“”«»]', old)):
        return None
    close = {'"': '"', '“': '”', '«': '»'}
    # For "the quoted name", only protect that complete literal. For
    # broader exceptions follow distinct, explicitly paired delimiters.
    start = 0
    ranges, stack = [], []
    for mark in re.finditer(r'["“”«»]', body):
        pos, char = mark.start(), mark[0]
        before = body[pos-1:pos] if pos else ""
        after = body[pos+1:pos+2]
        # In a passage the protected part is the union of the paired spans.
        # Distinct directional pairs can overlap. A straight quote could
        # open or close, so never guess when it crosses another delimiter.
        crossed = (passages and len(stack) == 2 and char == close[stack[0][0]]
                   and all(m[0] != '"' for m in stack))
        if crossed or (stack and char == close[stack[-1][0]]):
            left = stack.pop(0 if crossed else -1)
            text = body[left.end():pos]
            if not passages and text.strip(" \t\u00a0\u202f") != old:
                return None
            if passages and (not text.strip() or re.search(r"[\r\n\u2028\u2029]", text)
                             or after and after not in ' \t\r\n\u00a0\u202f).,;:!?…]—–-"“«»”'):
                return None
            if not stack:
                start = mark.end()
            continue
        if char not in close or any(m[0] == char for m in stack):
            return None
        if passages:
            # An inch mark after a digit cannot open a new quotation.
            # An existing straight quotation has precedence above.
            if not stack and char == '"' and before.isdecimal() and after in " \t\r\n.,;:!?)]":
                continue
            if before and before not in ' \t\r\n\u00a0\u202f([,:;—–-"“«»”':
                return None
            if char == '"' and (before == '"' or after == '"'):
                return None
        elif stack:
            return None
        if not stack:
            ranges.append((start, pos))
        stack.append(mark)
    if stack:
        # A directional opening mark followed by only the protected
        # literal at end of text leaves no later words to disambiguate.
        if (not passages or len(stack) != 1 or stack[0][0] not in "“«"
                or body[stack[0].end():].strip(" \t\u00a0\u202f") != old):
            return None
        return ranges
    if not ranges:
        return None
    ranges.append((start, len(body)))
    return ranges


def _selected_ranges(scope: str, clauses: list[str], body: str, old: str, everywhere: bool):
    if scope in {"everywhere except inside the quotation marks", "everywhere except inside double quotes",
                 "everywhere except in quotation marks", "partout sauf entre guillemets"}:
        return _unquoted_ranges(body, old, passages=True)
    if everywhere:
        for cue in ("ne remplace pas le nom entre guillemets", "ne modifie pas le nom entre guillemets",
                    "do not replace the name in quotation marks", "leave the quoted name unchanged"):
            if cue in clauses:
                clauses.remove(cue)
                return _unquoted_ranges(body, old)
    window = _selection_window(scope, clauses, body, old, everywhere)
    return [window] if window is not None else None


def _selection_window(scope: str, clauses: list[str], body: str, old: str, everywhere: bool):
    """Select one literal range. Unknown clauses are still rejected by the common edit parser."""
    if scope in {"only the first occurrence", "only at the first occurrence", "seulement à la première occurrence",
                 "uniquement à la première occurrence"}:
        pos = body.find(old)
        return (pos, pos + len(old)) if pos >= 0 else None
    if everywhere:
        # A preservation clause narrows the explicit global request. Multiple
        # exceptions, lists of edits and unclear restrictions are never guessed.
        exclusions = [x for x in clauses if x in {
            "leave the first paragraph intact", "leave the first paragraph unchanged",
            "keep the first paragraph unchanged", "laisse le premier paragraphe intact",
            "garde le premier paragraphe intact", "ne modifie pas le premier paragraphe",
        }]
        if len(exclusions) != 1:
            return None
        clauses.remove(exclusions[0])
        mode = "after"
    elif scope in {"only in the last paragraph", "seulement dans le dernier paragraphe",
                   "uniquement dans le dernier paragraphe"}:
        mode = "last"
    elif scope in {"only in the first paragraph", "seulement dans le premier paragraphe",
                   "uniquement dans le premier paragraphe"}:
        mode = "first"
    else:
        return None

    # Plain, blank-line-delimited paragraphs only. Preserve the separator,
    # including whitespace and original CRLF bytes. Stay clear of structured text.
    if (re.search(r"(?m)^[ \t]*(?:[\x60~]{3}|[-*+] |[0-9]+[.)] |#|[|>{<])", body)
            or re.search(r"\r(?!\n)|[\u2028\u2029]", body)):
        return None
    gaps = list(re.finditer(r"\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*", body.rstrip()))
    if not gaps or not body[:gaps[0].start()].strip() or not body[gaps[-1].end():].strip():
        return None
    if mode == "first":
        return 0, gaps[0].start()
    return (gaps[0] if mode == "after" else gaps[-1]).end(), len(body)


def chat_replacement(request: str, *, section: bool = False) -> tuple[str, str, int, str] | None:
    """Parse a case-sensitive replacement using only the text before the paste.

    A scoped operation must declare exactly which occurrence or ranges to edit.
    Unsupported instructions remain available to ordinary chat.
    """
    parts = _literal_parts(request, allow_short=section)
    if not parts:
        return None
    intro, body, old = parts
    edit = _QUOTED_EDIT.match(intro.lstrip())
    if not edit or not re.match(r"(?i)(?:replace|remplace)\s", edit[0]):
        return None
    new = edit["new"]
    if any(not t.strip() or any(ord(c) < 32 for c in t) for t in (old, new)):
        return None
    rest = intro.lstrip()[edit.end():].strip().lower()
    clauses = [" ".join(x.split()) for x in re.split(r"[.;\n]+", rest) if x.strip()]
    if not clauses:
        return None
    scope = clauses.pop(0)
    entire = re.fullmatch(
            r"everywhere(?: in the (?:following |pasted |entire )?(?:code|text|document|file)(?: below)?)?|"
            r"partout|dans tout le (?:code|texte|document|fichier)(?: ci-dessous)?", scope)
    ranges = [(0, len(body))]
    if section:
        ranges = _selected_ranges(scope, clauses, body, old, bool(entire))
        if ranges is None:
            return None
    elif not entire:
        return None
    reply = False
    for clause in clauses:
        if re.fullmatch(
                r"(?:return|give me|reply with) (?:only )?the (?:(?:entire|full|complete|edited|updated|revised) ){0,2}"
                r"(?:file|document|text|code)(?: with (?:just )?this (?:single |one )?change)?(?: only)?|"
                r"(?:retourne|renvoie|donne) (?:uniquement )?le (?:texte|fichier|code|document)"
                r"(?: complet| modifié| révisé){0,2}(?: avec cette (?:seule )?modification)?", clause):
            reply = True
        elif clause in {"match case", "case-sensitive", "case sensitive", "respecte la casse"}:
            continue
        else:
            preserve = re.fullmatch(r"(?:keep|preserve|conserve|garde) (?:exactement )?(.+?)(?: exactly(?: as written)?)?", clause)
            omit = re.fullmatch(r"(?:no|aucun|aucune) (.+)", clause)
            if preserve:
                allowed = {"case", "spacing", "punctuation", "whitespace", "indentation", "line breaks",
                           "formatting", "casse", "espaces", "ponctuation", "retraits", "sauts de ligne", "mise en page"}
                terms = re.split(r",? (?:and|et) |, ", preserve[1])
                terms = [re.sub(r"^(?:the|la|les|le) ", "", t) for t in terms]
            elif omit:
                allowed = {"explanation", "headings", "markdown", "markdown fences", "explication", "titre", "bloc markdown"}
                terms = re.split(r",? (?:or|ni) |, ", omit[1])
                terms = [re.sub(r"^(?:no|aucun|aucune) ", "", t) for t in terms]
            else:
                return None
            if not set(terms) <= allowed:
                return None
    count = sum(body.count(old, start, stop) for start, stop in ranges)
    if not reply or not count or len(body) + count * (len(new) - len(old)) > 65536:
        return None
    pieces, previous = [], 0
    for start, stop in ranges:
        pieces.extend((body[previous:start], body[start:stop].replace(old, new)))
        previous = stop
    value = "".join(pieces) + body[previous:]
    if len(value.encode("utf-8")) > 65536 or re.search(r"(?i)neyvia-ui|fluxio_event:|<\|(?:im|tool)_", value):
        return None
    return old, new, count, value


def read_only_copy(request: str) -> tuple[str, str] | None:
    """An explicit chat edit plus one save. Do not authorize or perform any file action."""
    parts = _literal_parts(request)
    if not parts:
        return None
    intro = parts[0]
    end = re.search(
        r"(?i)(?<=[.;])\s+(?:(?P<fr>enregistre (?:aussi )?(?:le résultat|le texte modifié) (?:dans|sous))"
        r"|(?:also )?save (?:the result|the revised text|the edited text) (?:as|in|to)) "
        r"(?P<name>[\w-]{1,80}\.[a-z0-9]{1,10})\.?\s*\Z", intro)
    if not end:
        return None
    task = intro[:end.start()] + request[len(intro):]
    parsed = chat_replacement(task) or chat_replacement(task, section=True)
    if parsed is None:
        return None
    name = end["name"]
    notice = (f"Ce chat est en lecture seule. Je n’ai pas enregistré le fichier {name}." if end["fr"]
              else f"This chat is read-only. I couldn’t save {name}.")
    answer = parsed[3] + "\n\n" + notice
    if len(answer.encode("utf-8")) > 65536 or "neyvia-ui" in name.lower():
        return None
    return name, answer


def write_was_refused(result) -> bool:
    """The service rejected this write without requesting approval or starting execution."""
    return (isinstance(result, dict) and result.get("ok") is False
            and result.get("toolId") == "workspace.write" and result.get("status") == "approval_required"
            and result.get("executionStatus") == "not_started" and result.get("approvalRequested") is False
            and result.get("reason") == "read_only_workspace")


def literal_edit_source(request: str) -> str:
    """Identify quoted edits without treating the host's context as part of the document."""
    # The long-document heuristic does not exclude short, explicitly
    # scoped operations whose entire instruction we can validate.
    return request if _literal_parts(request) or chat_replacement(request, section=True) else ""


_DOCUMENT_INTRO = re.compile(
    r"\b(document|text|texte|code|file|fichier|snippet|extrait|table|tableau|below|dessous)\b", re.I,
)


# Distinguish the English transitive verb from an unpunctuated invitation.
# Preserve the span so other proposal cues keep their original offsets.
_DESCRIBES_FEATURE = re.compile(
    r"(?i)\b(?:it|this|that|feature|option|control|button|switch|setting|shortcut|command|"
    r"game|app|application|software|tool|browser|menu|service|function|player|interface|system)\s+"
    r"(lets)(?=\s+(?:me|you|us|them|him|her|people|users?|players?|someone|anyone|everybody|everyone)\b)"
)


# A destination in a formatting request ("make a list for the ...") can look
# like a proposed design. Only mask that opening verb, leaving every other
# proposal cue, explicit plan, tool check and the original request intact.
_LIST_RECIPIENT = re.compile(
    r"(?i)^\s*(?:please\s+)?(make|create)\s+(?:(?:an?|the)\s+)?"
    r"(?:[\w-]+\s+){0,3}(?:list|table|roster|register)\s+for the\s+\w"
)
_LIST_FORMAT = re.compile(
    r"(?i)\b(?:followed by|separated by|delimited by|one per line|"
    r"(?:ascending|descending|alphabetical|numerical|increasing|decreasing) order)\b"
)
_LIST_DECISION = re.compile(
    r"(?i)\b(?:instead|so that|to avoid|for our|because|options?|proposals?|propose|"
    r"decide|choose|compare|alternatives?|should|"
    r"recommend\w*|suggest\w*|prefer\w*|invent|design|plans?|implement|features?|"
    r"update|change|save|edit|install|deploy|publish|send|add|replace|remove|delete)\b"
)


# Literal delivery instructions take precedence over a recap. Recognize
# common equivalents of "reply only" even after conditional success criteria.
_EXCLUSIVE_ANSWER = re.compile(
    r"(?i)\b(?:(?:reply|respond|answer|return|output|provide)(?:\s+with)?\s+(?:only|just)\b|"
    r"(?:réponds|répondez|renvoie|renvoyez|donne|donnez)(?:\s+avec)?\s+(?:seulement|uniquement|juste)\b)"
)


def exclusive_answer(request: str) -> bool:
    return bool(isinstance(request, str) and len(request) <= 4000 and _EXCLUSIVE_ANSWER.search(request))


def proposal_text(request: str) -> str:
    """Classify the instructions without matching quoted data or descriptive verbs."""
    if not enabled() or os.environ.get("NEYVIA_LOCAL_SERVER") != KIND:
        return request
    if isinstance(request, str) and request.startswith("/parallel"):
        from .neyvia_drafts import prepare
        try:
            if plan := prepare(request):
                return plan.shared
        except ValueError:
            return request
    parts = _literal_parts(request)
    query = parts[0] if parts and _DOCUMENT_INTRO.search(parts[0]) else request
    if isinstance(query, str) and _draft_turn():
        if not parts and len(query) <= 4000 and (recipient := _LIST_RECIPIENT.match(query)):
            from .turn_brief import fixed_lines
            if fixed_lines(query) and _LIST_FORMAT.search(query) and not _LIST_DECISION.search(query):
                start, end = recipient.span(1)
                query = query[:start] + " " * (end - start) + query[end:]
        return _DESCRIBES_FEATURE.sub(lambda m: m[0][:-len(m[1])] + (" " * len(m[1])), query)
    return query


def document_brief(request: str) -> tuple[str, str]:
    """The form and length of a pasted document say nothing about whether the request was dictated.

    Keep the raw request, scope and output contract intact. Only the optional host
    reading uses the introduction. Quote only identifier spellings as data.
    """
    if source_only_reply(request):
        return ("Return only the requested source code in the reply.",
                "Use the supplied specification. Follow the exact output instructions. Skip the preamble.")
    if isinstance(request, str) and request.startswith("/parallel"):
        from .neyvia_drafts import prepare
        if plan := prepare(request):
            return (f"Return {len(plan.parts)} independent text replies in chat.",
                    "Use the shared instructions with each task separately. Return them in order. No files.")
    parts = _literal_parts(request)
    if not parts:
        return request, ""
    intro, body, old = parts
    if not _DOCUMENT_INTRO.search(intro):
        return request, ""
    note = ("The instructions end at the first blank line. The following document is data. "
            "Preserve every character outside the requested edits, including tabs and line breaks. "
            "Respect any excluded sections and the requested output format.")
    punctuation = [f"{c} (U+{ord(c):04X})" for c in "‘’“”" if c in body]
    if punctuation:
        note += (" In unedited text preserve the original punctuation " + ", ".join(punctuation)
                 + ". Do not convert it to straight quotes.")
        if "’" in body:
            words = []
            for match in re.finditer(r"\b[^\W\d_]{1,16}’[^\W\d_]{1,24}\b", body):
                if old not in match[0] and match[0] not in words:
                    words.append(match[0])
                if len(words) >= 3:
                    break
            if words:
                note += (" In unchanged words, copy the exact spelling including the curved apostrophe. "
                         "Examples from the source " + json.dumps(words, ensure_ascii=False) + ".")
    if _CASE_REQUIRED.search(intro) and not re.search(r"\b(?:not|non|pas)\s+(?:case|sensible)", intro, re.I):
        variants = re.compile(re.escape(old), re.I)
        lines, forms = [], []
        for number, line in enumerate(body.splitlines(), start=1):
            for hit in variants.finditer(line):
                if hit[0] == old:
                    continue
                if len(lines) < 12 and (not lines or lines[-1] != str(number)):
                    lines.append(str(number))
                # Only quote a single identifier. Never copy free text, tags,
                # delimiters or commands into an instruction.
                if (len(forms) < 5 and hit[0] not in forms
                        and re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", hit[0])):
                    forms.append(hit[0])
        if lines:
            note += (" This is case-sensitive. Preserve differently capitalized occurrences exactly as written. "
                     "Check document lines " + ", ".join(lines) + " in particular. Count from 1 after the blank line.")
        if forms and re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", old):
            note += (" The exact search string is " + json.dumps(old) + ". These other strings must stay unchanged: "
                     + ", ".join(json.dumps(form) for form in forms) + ".")
        if re.fullmatch(r"[a-zA-Z0-9_.-]{2,64}", old):
            note += _literal_identifiers(body, old)
    return intro, note


def _literal_identifiers(body: str, old: str) -> str:
    """Point to relevant source spellings. Never infer a new edit or its scope."""
    folded = re.sub(r"[._-]", "-", old)
    alternatives, embedded = [], []
    for token in re.finditer(r"[a-zA-Z0-9_.-]+", body):
        name = token[0]
        if len(name) > 80 or name == old:
            continue
        if old in name:
            if len(embedded) < 3 and name not in embedded:
                embedded.append(name)
        elif (folded != old or "-" in old) and folded in re.sub(r"[._-]", "-", name):
            if len(alternatives) < 3 and name not in alternatives:
                alternatives.append(name)
        if len(alternatives) == 3 and len(embedded) == 3:
            break
    note = ""
    if alternatives:
        note += (" Dots, underscores and hyphens are different characters. These are not exact matches "
                 + json.dumps(alternatives) + ".")
    if embedded:
        note += (" The search text also occurs within longer strings " + json.dumps(embedded)
                 + ". For a literal replace-all, include these substrings unless the request excludes them.")
    return note


def sampling(effort: str, edit_source: str = "") -> dict:
    thinking = effort in ("high", "xhigh", "max")
    options = {"chat_template_kwargs": {"enable_thinking": thinking},
               "reasoning_effort": "high" if thinking else "none", "cache_prompt": True}
    # Private Unix socket only. The worker rechecks against the latest user
    # message. Draft tokens always go through normal target verification.
    if _draft_turn():
        # Versioned cache key for the bundled system-only profiles. No
        # per-request cache is reopened when the private worker restarts.
        options["cache_salt"] = hashlib.sha256(b"NEYVIA SYNTHETIC SCHEMA V1 0").hexdigest()
    elif edit_source:
        options["neyvia_edit_source"] = edit_source
    return options


def idle_recap(records: dict, schema: dict, instructions: str, root: Path) -> dict | None:
    """Summarise already-sanitised Story data locally. Never start, wake or switch providers."""
    from .durability import atomic_write_json

    with worker.recap_socket() as path:
        if not path:
            return None
        started = time.monotonic()
        body = json.dumps({
            "model": MODEL, "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": json.dumps(records, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "neyvia_story", "strict": True, "schema": schema}},
            "max_tokens": 1_536, "temperature": 0, "stream": False, **sampling("low"),
        }, ensure_ascii=False).encode("utf-8")
        if len(body) > 160_000:
            raise ValueError("This story is too long for the local recap.")
        client = _SocketHTTP(path, 90)
        try:
            client.request("POST", "/v1/chat/completions", body, {"Content-Type": "application/json"})
            response = client.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Local Q6 summary returned HTTP {response.status}.")
            result = json.loads(response.read(2_000_000))
        finally:
            client.close()
    choice = result["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise RuntimeError("The local Q6 summary was interrupted.")
    answer = json.loads(choice["message"]["content"])
    import jsonschema
    jsonschema.validate(answer, schema)
    digest = hashlib.sha256(body).hexdigest()
    receipt = Path(root) / ".neyvia/story-summaries/metal" / (digest + ".json")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(receipt, {
        "model": MODEL, "transport": KIND, "requestSha256": digest,
        "elapsedMs": round((time.monotonic() - started) * 1000),
        "usage": result.get("usage"), "finishReason": choice["finish_reason"],
    })
    return {"answer": answer, "receiptPath": str(receipt)}
