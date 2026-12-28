"""Provider-owned sign-in sessions, shared by Connections, onboarding and the mod.

Only fixed catalog commands run. Output is parsed in memory for an allowlisted
sign-in URL/device code; raw output and credentials are never published or saved.
The browser belongs to the UI, so remote clients and popup blockers work too.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from .person_windows import for_the_person
from .subprocess_utils import hidden_windows_subprocess_kwargs, stop_owned_process, windows_command_line

ACTIVE = frozenset({"starting", "waiting"})
TTL = 900
CODE_REFUSED = "Claude did not accept that code. Press Connect for a new page and copy the whole code."
_lock = threading.RLock()
_sessions: dict[tuple[str, str], "Signin"] = {}
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_URL = re.compile(r"https?://[^\s<>\"\x1b]+")
_CODE = re.compile(r"\b[A-Z0-9]{4,8}-[A-Z0-9]{4,8}\b")

# A new harness needs a descriptor here, never a new React branch. Key-only
# harnesses point to the same checked key field used by the provider card.
FLOWS: dict[str, dict[str, Any]] = {
    "claude-code": {"args": ["auth", "login"], "hosts": ["claude.com", "claude.ai", "anthropic.com"], "browserLink": True, "codeEntry": True},
    "codex": {"args": ["login", "--device-auth"], "hosts": ["auth.openai.com"]},
    "kimi-code": {"args": ["login", "--json"], "hosts": ["kimi.com", "moonshot.cn", "moonshot.ai"]},
    "grok-build": {"args": ["login", "--device-auth"], "hosts": ["x.ai", "x.com"]},
    "cursor": {"args": ["login"], "hosts": ["cursor.com", "cursor.sh", "cursorapi.com"]},
    "github": {"args": ["auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"], "hosts": ["github.com"], "enterPrompt": "Press Enter"},
    "opencode": {"args": ["auth", "login", "--provider", "openai", "--method", "ChatGPT Pro/Plus (headless)"], "hosts": ["auth.openai.com"]},
    "gptme": {"key": "openai"},
    "deepseek-harness": {"key": "deepseek"},
    "hermes": {"choices": [
        {"id": "chatgpt", "label": "ChatGPT", "args": ["auth", "add", "openai-codex", "--type", "oauth"], "hosts": ["auth.openai.com"]},
        {"id": "minimax", "label": "MiniMax", "args": ["auth", "add", "minimax-oauth", "--type", "oauth"], "hosts": ["minimax.io", "minimaxi.com"]},
    ]},
    "openclaw": {"choices": [
        {"id": "chatgpt", "label": "ChatGPT", "args": ["models", "auth", "login", "--provider", "openai-codex"], "hosts": ["auth.openai.com"]},
        {"id": "minimax", "label": "MiniMax", "args": ["models", "auth", "login", "--provider", "minimax-portal"], "hosts": ["minimax.io", "minimaxi.com"]},
    ]},
    "pi": {"key": "openai"},
    "key-openrouter": {"start": "start_openrouter_oauth_command", "poll": "get_openrouter_oauth_status_command", "hosts": ["openrouter.ai"]},
    # Gemini on the Google subscription: Google's own Antigravity agent signs in (antigravity_acp.py, ACP authenticate).
    "antigravity": {"start": "start_antigravity_signin_command", "poll": "get_antigravity_signin_status_command", "hosts": ["accounts.google.com"]},
    # Sign in with Google for Gemini (gemini_google.py): Paul's own Desktop OAuth client, consent in his own browser.
    "key-gemini": {"start": "start_google_gemini_oauth_command", "poll": "get_google_gemini_oauth_status_command", "hosts": ["accounts.google.com"]},
    "key-minimax": {"start": "start_minimax_openclaw_auth_command", "poll": "complete_minimax_openclaw_auth_command", "hosts": ["minimax.io", "minimaxi.com", "minimax.chat"]},
}


def safe_url(value: Any, hosts: list[str] | None = None) -> str:
    """Only a provider's HTTPS URL (or its loopback callback) may reach the UI."""
    text = str(value or "").rstrip(".,);\r\n")
    try:
        parsed = urlsplit(text)
        host = (parsed.hostname or "").lower()
        if parsed.username or parsed.password or not host or len(text) > 8192:
            return ""
        if parsed.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}:
            return text
        if parsed.scheme == "https" and (not hosts or any(host == item or host.endswith("." + item) for item in hosts)):
            return text
    except ValueError:
        pass
    return ""


def descriptor(ident: str) -> dict[str, Any]:
    return FLOWS.get(ident, {})


def offer(ident: str, label: str) -> dict[str, Any] | None:
    flow = descriptor(ident)
    if flow.get("key"):
        return {"kind": "keys", "provider": flow["key"], "label": "Connect a provider", "command": ""}
    if flow:
        return {"kind": "provider", "label": "Connect", "command": "", "providerId": ident}
    return None


class Signin:
    def __init__(self, service: Any, ident: str, flow: dict[str, Any], probe: Callable[[], dict[str, Any]],
                 publish: Callable[[dict[str, Any]], None]) -> None:
        self.service, self.ident, self.flow = service, ident, flow
        self.probe, self.publish = probe, publish
        self.process: subprocess.Popen | None = None
        self.cancelled = threading.Event()
        self._stop_lock = threading.Lock()
        self.started = time.monotonic()
        self.asked = self.started  # when the provider was really asked for its page
        self.confirmed = False
        self.entered = False
        self.code_given = 0.0  # when the person's code went to the waiting login
        self.link_dir: Path | None = None
        self.row: dict[str, Any] = {"sessionId": secrets.token_urlsafe(16), "state": "starting",
            "startedAt": datetime.now(timezone.utc).isoformat(),
            "expiresAt": datetime.fromtimestamp(time.time() + TTL, timezone.utc).isoformat(),
            "message": "Getting the provider's own sign-in page…"}

    def snapshot(self) -> dict[str, Any]:
        with _lock:
            return dict(self.row)

    def update(self, **values: Any) -> None:
        with _lock:
            if self.row["state"] not in ACTIVE:
                return
            self.row.update(values)
            # Store only a recoverable lifecycle receipt. Authorization URLs and
            # device codes are short-lived and stay in this process's memory.
            durable = {key: value for key, value in self.row.items() if key not in {"verificationUrl", "userCode"}}
            self.service.bus.put("connections.signin:" + self.ident, durable)

    def finish(self, state: str, message: str) -> None:
        self.update(state=state, message=message, verificationUrl=None, userCode=None)
        if state in {"cancelled", "expired", "failed"} and self.ident == "antigravity":
            from .antigravity_acp import cancel_signin
            cancel_signin(self.flow.get("remoteSessionId", ""))
        self.stop_login()

    def stop_login(self) -> None:
        # The UI and the worker can reach the same cleanup at the same time.
        with self._stop_lock:
            if self.process is not None and self.process.poll() is None:
                stop_owned_process(self.process)

    def capture(self, text: str) -> None:
        text = _ANSI.sub("", text)
        prompt = self.flow.get("enterPrompt")
        if prompt and prompt in text:
            if not self.entered and self.process and self.process.stdin:
                self.entered = True
                try:
                    self.process.stdin.write(b"\n")
                    self.process.stdin.flush()
                except OSError:
                    pass
        if re.search(r"(?:code|sign-in|authorization) (?:has )?expired", text, re.I):
            self.finish("expired", "This sign-in expired. Press Connect for a fresh sign-in page.")
            return
        # With a browser link the printed page is the fallback that ends in a code to paste, which no card can take.
        for candidate in [] if self.link_dir or self.code_given else _URL.findall(text):
            url = safe_url(candidate, self.flow.get("hosts"))
            if url:
                self.update(state="waiting", verificationUrl=url,
                            message="Finish on the provider's own page. This card updates automatically.")
                if self.flow.get("codeEntry"):
                    # This printed page can end in a code. The waiting login takes it (enter_code), as a chat's sign-in does.
                    self.update(acceptsCode=True, message="Finish on Claude's own page. If it ends with a code, open a new "
                                "Claude chat in Neyvia and press Sign in there: it takes the code.")
                break
        # Parse structured device-code events as well as the official CLIs' text.
        for line in text.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                if event.get("type") == "success":
                    self.confirmed = True
                url = safe_url(event.get("verification_uri_complete") or event.get("verification_url")
                               or event.get("verification_uri") or event.get("url"), self.flow.get("hosts"))
                if url:
                    self.update(state="waiting", verificationUrl=url)
                code = event.get("user_code") or event.get("userCode")
                if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9-]{4,32}", code):
                    self.update(userCode=code)
        code = _CODE.search(text)
        if code:
            self.update(userCode=code.group())

    def enter_code(self, value: Any) -> None:
        """Hand the code from the provider's page to its waiting login, as a terminal would. It is never kept or shown."""
        from .connected_sessions.claude_login import _CODE as code_shape
        code = str(value or "").strip()
        if not code_shape.fullmatch(code):
            raise ValueError("That doesn't look like the code from Claude's page. Copy the whole code.")
        row = self.snapshot()
        if not row.get("acceptsCode") or row["state"] != "waiting" or self.process is None or self.process.poll() is not None:
            raise ValueError("That sign-in has ended. Press Connect to start it again.")
        self.code_given = time.monotonic()
        try:
            self.process.stdin.write((code + "\r\n").encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, ValueError):
            raise ValueError("That sign-in has ended. Press Connect to start it again.") from None
        self.update(message="Checking the code with Claude…")

    def link_environment(self, env: dict[str, str] | None) -> dict[str, str]:
        """BROWSER as one private program (no arguments, no spaces) that saves the page the CLI wants to open."""
        self.link_dir = Path(tempfile.mkdtemp(prefix="neyvia-signin-"))  # owner-only, removed when the login ends
        helper, link = self.link_dir / "open-link", self.link_dir / "link"
        helper.write_text("#!/bin/sh\numask 077\nprintf '%s\\n' \"$1\" > '" + str(link) + ".part' && mv '"
                          + str(link) + ".part' '" + str(link) + "'\n", encoding="utf-8")
        helper.chmod(0o700)
        return {**(env or os.environ), "BROWSER": str(helper)}

    def read_link(self) -> None:
        if self.link_dir is None or self.snapshot().get("verificationUrl"):
            return
        try:
            url = safe_url((self.link_dir / "link").read_text(encoding="utf-8").strip(), self.flow.get("hosts"))
        except (OSError, ValueError):
            return
        if url:
            self.update(state="waiting", verificationUrl=url,
                        message="Finish on the provider's own page, in a browser on this computer. This card updates automatically.")

    def drain(self) -> None:
        assert self.process is not None
        stream = self.process.stdout
        tail = ""
        while stream is not None:
            chunk = stream.read1(2048) if hasattr(stream, "read1") else stream.read(1)
            if not chunk:
                break
            tail = (tail + chunk.decode("utf-8", "replace"))[-16384:]
            self.capture(tail)

    def run(self, argv: list[str] | None, env: dict[str, str] | None, backend: Any,
            callback_base: str) -> None:
        try:
            # An existing official login needs no new flow or browser tab.
            current = self.probe()
            if current.get("state") == "connected":
                self.complete()
                return
            if current.get("fromVariable"):  # GitHub's tool takes a variable instead and refuses to keep a sign-in
                self.finish("failed", str(current.get("why") or ""))
                return
            if self.ident == "key-gemini":
                self.publish(current)  # carries Google's one-time setup steps, which this sign-in may need first
            if self.cancelled.is_set():
                return
            if argv:
                actual: list[str] | str = argv
                if os.name == "nt" and Path(argv[0]).suffix.lower() in {".cmd", ".bat"}:
                    actual = windows_command_line(argv)
                if self.flow.get("browserLink") and os.name != "nt":
                    env = self.link_environment(env)
                # POSIX cleanup targets the process group named after this login's PID.
                self.process = for_the_person(subprocess.Popen(actual, cwd=str(self.service.bus.root), env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
                    **hidden_windows_subprocess_kwargs(new_process_group=True)))  # it opens the browser itself
                threading.Thread(target=self.drain, daemon=True, name="connection-signin-output").start()
            else:
                # The check above found no working sign-in, so a stored key that was refused must not count as one.
                flow = backend.dispatch(self.flow["start"], {"callbackBaseUrl": callback_base, "force": True})
                self.receive(flow)
            self.asked = time.monotonic()  # the check above can take long on a busy PC; it is not the provider's time
            self.watch(backend)
        except Exception:
            self.finish("failed", "The provider's sign-in could not finish. Try again, or check your connection.")
        finally:
            if self.cancelled.is_set() or self.snapshot()["state"] not in ACTIVE:
                self.stop_login()
            if self.link_dir is not None:
                shutil.rmtree(self.link_dir, ignore_errors=True)

    def receive(self, flow: dict[str, Any]) -> None:
        # MiniMax answers with a whole record under "status"; only a word says how this sign-in is going.
        status = flow["status"] if isinstance(flow.get("status"), str) else ""
        url = safe_url(flow.get("authUrl") or flow.get("verificationUrl"), self.flow.get("hosts"))
        if flow.get("sessionId"):
            self.flow["remoteSessionId"] = flow["sessionId"]
        if self.cancelled.is_set() or status == "cancelled":
            # The person can cancel before a provider returns its own session ID.
            self.finish("cancelled", "Sign-in cancelled. You can connect again whenever you are ready.")
            return
        if url:
            self.update(state="waiting", verificationUrl=url,
                        userCode=flow.get("userCode"), message="Finish on the provider's own page. This card updates automatically.")
        elif status == "waiting" and self.snapshot()["state"] == "starting":
            # The provider opened its own browser window without handing the page back (24 Nov: Antigravity's agent
            # opened Google's sign-in, the card still said "did not return a sign-in page" at 45 s, then gave up).
            self.update(state="waiting", message="Finish the sign-in in the browser window the provider opened. This card updates automatically.")
        # While OpenRouter's page is still open, "authenticated" is only the key stored before this sign-in.
        if flow.get("authenticated") and not flow.get("active"):
            self.confirmed = True
            self.complete()
        elif status in {"error", "failed", "expired"} or (flow.get("ok") is False and not url):
            # These answer in words written for the person: a missing one-time setup, or a sign-in only Codex can start.
            plain = self.ident in {"antigravity", "key-gemini"} or self.ident.startswith("connector:")
            why = str(flow.get("message") or "").strip() if plain and status != "expired" else ""
            if not why or re.search(r"https?://|secret|password|api_?key|token|=", why, re.I):
                why = "This sign-in ended. Connect again when you are ready."
            self.finish("expired" if status == "expired" else "failed", why[:240])

    def complete(self) -> bool:
        card = self.probe()
        if card.get("state") not in {"connected", "configured"}:
            return False
        if card["state"] == "configured" and not self.confirmed:
            return False
        expected = self.flow.get("expectedAccount")
        if expected and card.get("accountIdentity") != expected:
            self.finish("failed", "A different account signed in. Check the account on the provider's page and try again.")
            return False
        if not self.cancelled.is_set() and self.snapshot()["state"] in ACTIVE:
            self.publish(card)
            self.finish("connected", "Sign-in detected." if card["state"] == "connected" else "Provider setup detected. Test it to confirm replies work.")
            return True
        return False

    def watch(self, backend: Any) -> None:
        next_probe = time.monotonic() + 3
        while self.snapshot()["state"] in ACTIVE:
            if self.cancelled.wait(.2):
                self.finish("cancelled", "Sign-in cancelled. You can connect again whenever you are ready.")
                return
            self.read_link()
            elapsed = time.monotonic() - self.started
            if elapsed >= TTL:
                self.finish("expired", "This sign-in expired. Press Connect for a fresh sign-in page.")
                return
            exited = self.process is not None and self.process.poll() is not None
            if exited or time.monotonic() >= next_probe:
                if exited and self.process.returncode == 0:
                    self.confirmed = True
                    if self.ident == "kimi-code":
                        self.update(ok=True)
                if self.flow.get("poll"):
                    status = backend.dispatch(self.flow["poll"], {"sessionId": self.flow.get("remoteSessionId", "")})
                    self.receive(status)
                if self.snapshot()["state"] not in ACTIVE:
                    return
                # Only this provider is rechecked; opening Connections never
                # starts every provider's CLI or key check as a side effect.
                if self.complete():
                    return
                next_probe = time.monotonic() + 4
                if exited:
                    self.finish("failed", CODE_REFUSED if self.code_given else
                                "The provider did not confirm this sign-in. Check the account and try again.")
                    return
            if self.code_given and time.monotonic() - self.code_given > 45:  # it asked for the code again instead of ending
                self.finish("failed", CODE_REFUSED)
                return
            if time.monotonic() - self.asked > 45 and self.snapshot()["state"] == "starting":
                self.finish("failed", "The provider did not return a sign-in page. Try again, or use its API key if available.")
                return


def snapshot(service: Any, ident: str) -> dict[str, Any] | None:
    with _lock:
        session = _sessions.get((str(service.bus.root), ident))
    if session:
        return session.snapshot()
    saved = service.bus.get("connections.signin:" + ident, {}) or {}
    if saved.get("state") in ACTIVE | {"pending"}:
        return {"state": "failed", "message": "Neyvia restarted before sign-in finished. Press Connect to start again."}
    return saved or None


def cancel(service: Any, ident: str) -> dict[str, Any]:
    with _lock:
        session = _sessions.get((str(service.bus.root), ident))
    if session:
        session.cancelled.set()
        session.finish("cancelled", "Sign-in cancelled. Any access already approved with the provider stays there.")
    return {"ok": True, "id": ident, "signin": snapshot(service, ident)}


def enter_code(service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """The person pasted the code their provider's page showed; only the sign-in on screen (``sessionId``) may take it."""
    ident = str(args.get("id") or "")
    with _lock:
        session = _sessions.get((str(service.bus.root), ident))
    if args.get("fromClick") is not True or session is None or args.get("sessionId") != session.snapshot()["sessionId"]:
        raise ValueError("Paste the code on the card whose sign-in you started.")
    session.enter_code(args.get("code"))
    return {"ok": True, "id": ident, "signin": session.snapshot()}


def start(service: Any, ident: str, flow: dict[str, Any], probe: Callable, publish: Callable,
          *, argv: list[str] | None = None, env: dict[str, str] | None = None,
          backend: Any = None, callback_base: str = "") -> dict[str, Any]:
    key = (str(service.bus.root), ident)
    with _lock:
        current = _sessions.get(key)
        if current and current.snapshot()["state"] in ACTIVE:
            return {"ok": True, "id": ident, "launched": False, "signin": current.snapshot()}
        session = Signin(service, ident, dict(flow), probe, publish)
        _sessions[key] = session
        session.update(state="starting")
    threading.Thread(target=session.run, args=(argv, env, backend, callback_base),
                     daemon=True, name="connection-signin-" + ident).start()
    return {"ok": True, "id": ident, "launched": True, "signin": session.snapshot()}


def browser_environment(env: dict[str, str]) -> dict[str, str]:
    # CLIs that honor BROWSER/GH_BROWSER print the link through this hidden
    # helper. Device-auth routes do not invoke a browser in the first place.
    helper = subprocess.list2cmdline([sys.executable, str(Path(__file__).with_name("connections_browser.py"))])
    return {**env, "BROWSER": helper, "GH_BROWSER": helper, "NO_BROWSER": "1", "CI": "1",
            "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
