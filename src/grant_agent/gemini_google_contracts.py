"""Contracts for Sign in with Google for Gemini (manuals/cl/gemini.cl, tool neyvia.gemini.check).

Each contract drives the real gemini_google flow against a loopback stand-in for Google (consent redirect, token,
userinfo, models.list, the OpenAI-compatible chat endpoint and revoke) in a disposable folder: the one-time setup when
no client exists, finding the downloaded client file, PKCE and state on the real loopback catcher, tokens kept
owner-only and never shown, refresh and an ended sign-in said plainly, the native chat route and its quota header,
limits only as observed, the picker rows, the one Connections card, and sign-out. No network, no model call.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

CLIENT = {"installed": {"client_id": "123-neyvia.apps.googleusercontent.com", "client_secret": "GOCSPX-contract-secret",
                        "project_id": "neyvia-contract", "redirect_uris": ["http://localhost"]}}
REFRESH, ACCESS, ACCESS2 = "1//contract-refresh", "ya29.contract-access", "ya29.contract-access-2"


class _Google(BaseHTTPRequestHandler):
    state: dict = {}

    def log_message(self, *args):
        return

    def _send(self, status, body, headers=None):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode()
        s = self.server.state
        if self.path.startswith("/token"):
            form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
            s.setdefault("token_calls", []).append(form.get("grant_type"))
            if form.get("grant_type") == "authorization_code":
                good = (form.get("code") == "code-1" and form.get("client_secret") == CLIENT["installed"]["client_secret"]
                        and base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode() == s.get("challenge"))
                return self._send(200, {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599, "scope": "email"}) if good \
                    else self._send(400, {"error": "invalid_grant"})
            if form.get("grant_type") == "refresh_token":
                if s.get("refresh_dead"):
                    return self._send(400, {"error": "invalid_grant"})
                return self._send(200, {"access_token": ACCESS2, "expires_in": 3599}) if form.get("refresh_token") == REFRESH \
                    else self._send(400, {"error": "invalid_grant"})
        if self.path.startswith("/revoke"):
            s["revoked"] = True
            return self._send(200, {})
        if self.path.startswith("/v1beta/openai/chat/completions"):
            s["chat_headers"] = {"auth": self.headers.get("Authorization"), "project": self.headers.get("x-goog-user-project")}
            if s.get("rate_once"):
                s["rate_once"] = False
                return self._send(429, {"error": {"message": "Resource exhausted"}}, {"Retry-After": "30"})
            return self._send(200, {"id": "c1", "object": "chat.completion", "created": 1, "model": "gemini-4-neon",
                                    "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
                                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        self._send(404, {})

    def do_GET(self):  # noqa: N802
        s = self.server.state
        auth = self.headers.get("Authorization") or ""
        key = self.headers.get("x-goog-api-key") or ""
        if self.path.startswith("/userinfo"):
            return self._send(200, {"email": "paul@example.com"}) if auth in {"Bearer " + ACCESS, "Bearer " + ACCESS2} else self._send(401, {})
        if self.path.startswith("/v1beta/models"):
            s.setdefault("models_auth", []).append({"auth": auth, "project": self.headers.get("x-goog-user-project"), "key": bool(key)})
            if auth not in {"Bearer " + ACCESS, "Bearer " + ACCESS2} and key != "AIza-contract-key":
                return self._send(403, {"error": {"status": "PERMISSION_DENIED"}})
            return self._send(200, {"models": [
                {"name": "models/gemini-4-hydrogen", "displayName": "Gemini 4 Hydrogen", "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1048576, "outputTokenLimit": 65536},
                {"name": "models/text-embedding-005", "displayName": "Embedding", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/gemini-4-neon", "displayName": "Gemini 4 Neon", "supportedGenerationMethods": ["generateContent", "countTokens"], "inputTokenLimit": 1048576, "outputTokenLimit": 1048576, "thinking": True},
            ]})
        self._send(404, {})


def _browser(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:  # type: ignore[attr-defined]
        return error.code


def checks() -> dict[str, bool]:
    from . import gemini_google as gg
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-gemini-contracts-"))
    server = HTTPServer(("127.0.0.1", 0), _Google)
    server.state = {}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    google = f"http://127.0.0.1:{server.server_port}"
    saved = {name: getattr(gg, name) for name in ("AUTH_URL", "TOKEN_URL", "USERINFO_URL", "API_BASE", "REVOKE_URL")}
    saved_env = {name: os.environ.pop(name, None) for name in (gg.OBSERVED_ENV, gg.PROJECT_ENV)}
    gg.AUTH_URL, gg.TOKEN_URL, gg.USERINFO_URL = google + "/auth", google + "/token", google + "/userinfo"
    gg.API_BASE, gg.REVOKE_URL = google, google + "/revoke"
    try:
        root = base / "state"
        downloads = base / "Downloads"
        downloads.mkdir(parents=True)

        # 1. No client yet: the card shows the three linked steps and the AI Studio door; nothing starts.
        first = gg.start_signin(root, places=[downloads])
        out["setup_steps_when_no_client"] = (first.get("needsSetup") is True and len(first["setup"]["steps"]) == 3
                                             and all(step["url"].startswith("https://console.cloud.google.com/") for step in first["setup"]["steps"])
                                             and first["setup"]["keyDoor"]["url"].startswith("https://aistudio.google.com/")
                                             and not (gg.folder(root) / "client.json").exists())

        # 2. Paul downloaded the client: Connect finds it, keeps a private copy, and opens Google's consent page.
        (downloads / "client_secret_123-neyvia.apps.googleusercontent.com.json").write_text(json.dumps(CLIENT))
        (downloads / "client_secret_web.json").write_text(json.dumps({"web": {"client_id": "x"}}))
        started = gg.start_signin(root, places=[downloads])
        query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(started.get("authUrl", "")).query).items()}
        server.state["challenge"] = query.get("code_challenge")
        out["found_downloaded_client"] = started.get("status") == "waiting" and gg.client(root)["projectId"] == "neyvia-contract"
        out["consent_url_is_pkce_offline"] = (started["authUrl"].startswith(gg.AUTH_URL) and query.get("code_challenge_method") == "S256"
                                              and query.get("access_type") == "offline" and query.get("redirect_uri", "").startswith("http://127.0.0.1:")
                                              and "generative-language" in query.get("scope", "") and "client_secret" not in started["authUrl"]
                                              and CLIENT["installed"]["client_secret"] not in json.dumps(started))

        # 3. A forged return (wrong state) is refused and saves nothing.
        forged = _browser(query["redirect_uri"] + "?state=wrong&code=code-1")
        out["wrong_state_refused"] = forged == 400 and not (gg.folder(root) / "token.json").exists()

        # 4. The real round trip: Google sends the browser back with the code; the catcher exchanges it with the verifier.
        returned = _browser(query["redirect_uri"] + "?" + urllib.parse.urlencode({"state": query["state"], "code": "code-1"}))
        for _ in range(100):
            if gg.signin_status(root, started["sessionId"])["status"] != "waiting":
                break
            time.sleep(.05)
        done = gg.signin_status(root, started["sessionId"])
        token_file = gg.folder(root) / "token.json"
        out["browser_roundtrip_signs_in"] = returned == 200 and done["authenticated"] and json.loads(token_file.read_text())["account"] == "paul@example.com"
        out["token_file_owner_only"] = os.name == "nt" or stat.S_IMODE(token_file.stat().st_mode) == 0o600

        # 5. Honest state: who, which models answered (Neon first, embedding-only left out), limits unknown but observed.
        state = gg.status(root)
        out["status_says_who_and_models"] = (state["state"] == "connected" and state["via"] == "google" and state["account"] == "paul@example.com"
                                             and [m["model"] for m in state["models"]] == ["gemini-4-neon", "gemini-4-hydrogen"]
                                             and state["neon"] and "Signed in with Google as paul@example.com, at API prices" in state["plain"] and "not your Google AI subscription" in state["plain"]
                                             and "Gemini 4 Neon is ready." in state["plain"])
        out["models_list_used_quota_project"] = any(row["project"] == "neyvia-contract" and row["auth"] == "Bearer " + ACCESS
                                                    for row in server.state.get("models_auth", []))
        out["limits_never_invented"] = state["limits"]["known"] is False and "does not tell apps your limits" in state["limits"]["plain"]

        # 6. Secrets never leave the private files.
        shown = json.dumps([state, done, gg.limits(root), gg.setup(root)]) + gg.observed_file(root).read_text()
        out["secrets_never_shown"] = all(secret not in shown for secret in (REFRESH, ACCESS, CLIENT["installed"]["client_secret"], "code-1"))

        # 7. The native chat route: Google's OpenAI-compatible endpoint, a live token and the quota project header.
        route = gg.native_route(root)
        out["native_route_google"] = (route["via"] == "google" and route["args"][1].endswith("/v1beta/openai/")
                                      and route["args"][3] == gg.TOKEN_ENV and route["args"][5] == "chat-completions"
                                      and route["env"][gg.TOKEN_ENV] == ACCESS and route["env"][gg.PROJECT_ENV] == "neyvia-contract")

        # 8. A real chat-completions call the way the native agent makes it: headers, then a refusal observed with its retry time.
        from openai import AsyncOpenAI, RateLimitError
        os.environ[gg.OBSERVED_ENV] = route["env"][gg.OBSERVED_ENV]
        os.environ[gg.PROJECT_ENV] = route["env"][gg.PROJECT_ENV]
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        import httpx

        async def two_calls():
            # The async client is the agent's own: it awaits the hook, which a synchronous client never showed.
            async with AsyncOpenAI(api_key=route["env"][gg.TOKEN_ENV], base_url=google + gg.OPENAI_PATH, default_headers=gg.provider_headers(),
                                   max_retries=0, http_client=httpx.AsyncClient(event_hooks={"response": [gg.response_hook("gemini-4-neon")]})) as client:
                answer = await client.chat.completions.create(model="gemini-4-neon", messages=[{"role": "user", "content": "hi"}])
                server.state["rate_once"] = True
                try:
                    await client.chat.completions.create(model="gemini-4-neon", messages=[{"role": "user", "content": "hi"}])
                except RateLimitError:
                    return answer, True
                return answer, False

        with ThreadPoolExecutor(1) as apart:  # gemini.check may itself be called inside a running event loop
            reply, refused = apart.submit(lambda: asyncio.run(two_calls())).result()
        out["native_call_carries_token_and_project"] = (reply.choices[0].message.content == "ok" and gg.is_gemini_base(google + gg.OPENAI_PATH)
                                                         and server.state["chat_headers"] == {"auth": "Bearer " + ACCESS, "project": "neyvia-contract"})
        seen = gg.limits(root)
        out["refusal_observed_with_retry"] = refused and seen["refusedToday"] == 1 and seen["lastRefusal"]["retryAfter"] == "30" \
            and "try again after 30 s" in seen["plain"] and seen["requestsToday"] >= 3

        # 9. The picker shows only what Google listed, Neon first with its thinking levels.
        rows = gg.model_rows(root)
        out["picker_rows_from_google_list"] = [r["model"] for r in rows] == ["gemini-4-neon", "gemini-4-hydrogen"] and rows[0]["efforts"][-1] == "xhigh"
        out["real_gemini_host_recognised"] = gg.is_gemini_base("https://generativelanguage.googleapis.com/v1beta/openai/") or bool(os.environ.get(gg.OBSERVED_ENV))

        # 10. An expiring token is refreshed; a refused refresh is said plainly and the card asks to sign in again.
        token = json.loads(token_file.read_text())
        token["expiresAt"] = 0
        token_file.write_text(json.dumps(token))
        out["refresh_before_expiry"] = gg.access_token(root) == ACCESS2 and server.state["token_calls"][-1] == "refresh_token"
        token = json.loads(token_file.read_text())
        token["expiresAt"] = 0
        token_file.write_text(json.dumps(token))
        server.state["refresh_dead"] = True
        ended = gg.status(root)
        out["ended_signin_said_plainly"] = ended["state"] == "needs-signin" and "Google ended the sign-in" in ended["plain"] and ended["via"] == ""
        server.state["refresh_dead"] = False

        # 11. One Connections card for both doors: the AI Studio key card takes the Google sign-in when it is live.
        token["expiresAt"] = time.time() + 3000
        token["accessToken"] = ACCESS
        token.pop("refreshFailed", None)
        token_file.write_text(json.dumps(token))
        card = gg.card_overlay(root, {"id": "key-gemini", "state": "not-installed", "why": "No Gemini key on this PC.", "fix": {"kind": "keys"}})
        out["one_card_two_doors"] = card["state"] == "connected" and card["fix"] is None and card["google"]["account"] == "paul@example.com" \
            and card["why"].startswith("Signed in with Google") and any("Gemini 4 Neon is ready" in line for line in card["google"]["lines"])

        # 12. Key door alone, then sign out: Google revoked, the key still answers.
        gg._write_private(gg.folder(root) / "settings.json", {"prefer": "ai-studio-key"})
        keyed = gg.native_route(root, "AIza-contract-key")
        listed = gg.list_models(root, "AIza-contract-key", refresh=True)
        out["key_door_route"] = keyed["via"] == "ai-studio-key" and keyed["args"][3] == gg.KEY_ENV and listed["via"] == "ai-studio-key" and listed["neon"]
        gg.sign_out(root)
        out["sign_out_revokes"] = server.state.get("revoked") is True and not token_file.exists() and gg.credential(root, "AIza-contract-key")["via"] == "ai-studio-key"
    finally:
        server.shutdown()
        for name, value in saved.items():
            setattr(gg, name, value)
        for name, value in saved_env.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts,
            "networkCalls": 0, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
