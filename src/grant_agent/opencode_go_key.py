"""Is the OpenCode Go key still accepted? One free request; the key never leaves code.

OpenCode Go answers ``GET /zen/go/v1/models`` with 401 ``api_key_expired`` for an expired key and 401 "Invalid
credential" for a wrong one; a good key gets the model list. No tokens are spent.

Measured on OpenCode 1.19.3 (fake keys, scratch data folder, a loopback server standing in for OpenCode Go):

- the key OpenCode saved itself (``opencode auth login --provider opencode-go``) wins over ``OPENCODE_API_KEY`` in the
  environment, so a renewed key is not shadowed by an expired environment variable;
- a key saved for provider ``opencode`` (Zen) is not used for ``opencode-go/...`` models, and ``opencode auth login
  opencode`` reads its argument as a URL and fails, so renewing goes through ``--provider opencode-go``;
- ``opencode models`` never asks the provider, so it says nothing about the key.

Neyvia never reads OpenCode's own key store. To check the key OpenCode saved, OpenCode itself is started once with its
OpenCode Go address pointed at a loopback relay: the relay makes only the free check with the key OpenCode sends,
answers OpenCode with the verdict (so no generation runs), and the scratch session is deleted with OpenCode's own
``opencode session delete``.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .outgoing import why

UPSTREAM = "https://opencode.ai/zen/go/v1"
MODEL = "opencode-go/deepseek-v4.1-flash"
LOGIN = ["auth", "login", "--provider", "opencode-go"]
KEY_PAGE = "https://opencode.ai/console"
VERDICTS = frozenset({"ok", "expired", "refused", "missing", "unknown"})
_SESSION = re.compile(r'"sessionID"\s*:\s*"(ses_[A-Za-z0-9]+)"')


def provider_environment(env: dict[str, str], existing_config: str = "") -> dict[str, str]:
    """Explicit Neyvia Go keys outrank OpenCode's older key, without copying it.

    OpenCode resolves its supported config env reference inside the child. No
    credential value is put in JSON, argv, an instruction or a source file.
    """
    if not env.get("OPENCODE_API_KEY"):
        return env
    try:
        config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or existing_config or "{}")
    except ValueError:
        raise ValueError("OpenCode's inline configuration is invalid. Fix it before connecting a key.") from None
    config.setdefault("provider", {}).setdefault("opencode-go", {}).setdefault("options", {})["apiKey"] = "{env:OPENCODE_API_KEY}"
    return {**env, "OPENCODE_CONFIG_CONTENT": json.dumps(config)}


class OwnPort(ThreadingHTTPServer):
    """A loopback listener that refuses a port another listener holds. Windows lets a second SO_REUSEADDR socket
    share a port silently, which would hand the key-bearing request to whoever bound it first. Elsewhere that option
    lifts the half minute a closed port rests, so a restart keeps its relay; it would also take this address away from a
    program that listens on every address, so that one is looked for first."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        port = self.server_address[1]
        if port and os.name != "nt":
            import errno
            from .browser_obscura import loopback_port_free
            if not loopback_port_free(port):
                raise OSError(errno.EADDRINUSE, os.strerror(errno.EADDRINUSE))
        super().server_bind()


_KEY_TROUBLE = re.compile(r"\bkey\b[^.]{0,60}\b(?:invalid|not valid|incorrect|leaked|revoked|disabled|deleted|suspended)\b|"
                          r"\b(?:invalid|incorrect|leaked|revoked|disabled|deleted|suspended)\b[^.]{0,30}\bkey\b")


def verdict(status: int, body: str) -> str:
    """ok, expired (the provider said so), refused (a 401, or a 403 whose words are about the key) or unknown (anything else)."""
    if status == 200:
        return "ok"
    if status in (401, 403):
        text = body.lower()
        if "api_key_expired" in text or "has expired" in text:
            return "expired"
        # A 403 is also said to a good key: this region, this account, this model. Only words against the key count.
        return "refused" if status == 401 or _KEY_TROUBLE.search(text) else "unknown"
    return "unknown"


def _start(body: Any) -> str:
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body if isinstance(body, str) else ""
    return text.lstrip("\ufeff \t\r\n")[:1]


def json_answer(body: Any) -> bool:
    """An API answered. Only the first character counts: a long model list is read in part, so it need not parse."""
    return _start(body) in ("{", "[")


def web_page(body: Any) -> bool:
    """A page answered (a network's sign-in, a company's filter, a wrong address), so nothing was said about the key."""
    return _start(body) == "<"


def refusal_text(error: urllib.error.HTTPError) -> str | None:
    """What came with a refusal, or None when it broke off before it could be read."""
    try:
        return error.read(4000).decode("utf-8", "replace")
    except (OSError, http.client.HTTPException):
        return None


NOT_THE_PROVIDER = "A web page answered instead of the provider. A network filter or a network sign-in page does this."
BROKE_OFF = "The answer broke off before it could be read. Try again in a moment."


def _message(body: str, key: str) -> str:
    try:
        error = (json.loads(body) or {}).get("error") or {}
        text = str(error.get("message") or "") if isinstance(error, dict) else str(error)
    except ValueError:
        text = ""
    text = " ".join(text.split())[:240]
    return text.replace(key, "[key]") if key and len(key) >= 8 else text


def check_key(key: str, *, upstream: str = UPSTREAM, timeout: float = 15.0) -> dict[str, Any]:
    """The free check for one key. Returns verdict, HTTP status and the provider's own words (never the key)."""
    if not key:
        return {"verdict": "missing", "status": 0, "message": "No OpenCode Go key."}
    request = urllib.request.Request(upstream.rstrip("/") + "/models", method="GET",
                                     headers={"authorization": "Bearer " + key, "user-agent": "neyvia-key-check"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https provider URL (or a proof's loopback)
            if json_answer(response.read(200_000)):
                return {"verdict": "ok", "status": response.status, "message": ""}
            return {"verdict": "unknown", "status": response.status, "message": NOT_THE_PROVIDER}
    except urllib.error.HTTPError as error:
        body = refusal_text(error)
        if body is None or web_page(body):
            return {"verdict": "unknown", "status": error.code, "message": NOT_THE_PROVIDER if body else BROKE_OFF}
        return {"verdict": verdict(error.code, body), "status": error.code, "message": _message(body, key)}
    except Exception as error:  # noqa: BLE001 - no answer says nothing about the key
        return {"verdict": "unknown", "status": 0, "message": why(error, upstream)}


def check_through_opencode(command: str, folder: Path, env: dict[str, str], run: Callable[..., Any], *,
                           upstream: str = UPSTREAM, port: int = 0, timeout: float = 90.0) -> dict[str, Any]:
    """Check the key OpenCode itself would send for OpenCode Go, without Neyvia ever reading OpenCode's store.

    ``run(argv, cwd, env, timeout)`` runs a program hidden and returns its CompletedProcess (connections_install.run_hidden).
    """
    folder.mkdir(parents=True, exist_ok=True)
    seen: dict[str, Any] = {}
    lock = threading.Lock()

    class Relay(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = min(int(self.headers.get("content-length") or 0), 4_000_000)
            self.rfile.read(length)
            header = self.headers.get("authorization") or ""
            key = header[7:].strip() if header.lower().startswith("bearer ") else ""
            with lock:
                if not seen:  # OpenCode retries; the first request decides
                    seen.update(check_key(key, upstream=upstream), path=self.path.split("?")[0])
                result = dict(seen)
            body = json.dumps({"error": {"type": "neyvia_key_check", "message": "Neyvia key check: " + result["verdict"]}}).encode()
            self.send_response(401 if result["verdict"] in {"expired", "refused", "missing"} else 400)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _answer

        def log_message(self, *_args: Any) -> None:  # the request carries a key: nothing is logged
            return

    server = OwnPort(("127.0.0.1", port), Relay)
    threading.Thread(target=server.serve_forever, name="opencode-go-key-relay", daemon=True).start()
    address = f"http://127.0.0.1:{server.server_address[1]}/v1"
    child = {**env, "OPENCODE_CONFIG_CONTENT": json.dumps({"provider": {"opencode-go": {"options": {"baseURL": address}}}}),
             "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_PROJECT_CONFIG": "1"}
    session = ""
    try:
        done = run([command, "run", "--pure", "--format", "json", "-m", MODEL, "Neyvia key check: reply ok"], folder, child, timeout)
        found = _SESSION.search(str(getattr(done, "stdout", "") or ""))
        session = found.group(1) if found else ""
    except Exception as error:  # noqa: BLE001 - OpenCode not starting is reported, never raised
        with lock:
            seen.setdefault("verdict", "unknown")
            seen.setdefault("message", f"OpenCode did not start ({type(error).__name__}).")
    finally:
        server.shutdown()
        server.server_close()
    if session:  # the scratch session OpenCode wrote for this check, removed with its own command
        try:
            run([command, "session", "delete", session], folder, child, 60)
        except Exception:  # noqa: BLE001
            pass
    with lock:
        result = dict(seen) or {"verdict": "unknown", "status": 0,
                                "message": "OpenCode sent no OpenCode Go request, so the key could not be checked."}
    return {**result, "through": "opencode", "sessionDeleted": bool(session)}
